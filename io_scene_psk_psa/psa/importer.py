from collections.abc import Iterable
from typing import cast as typing_cast

import bpy
import numpy as np
from bpy.types import Armature, Bone, Context, FCurve, Object, PoseBone
from bpy_extras import anim_utils
from mathutils import Quaternion, Vector
from psk_psa_py.psa.reader import PsaReader
from psk_psa_py.shared.data import PsxBone

from ..shared.bone_orientation import (
    get_psx_relative_matrix_local,
    get_rotation_offset,
    is_head_displaced,
    is_identity_rotation,
)
from ..shared.helpers import decode_psx_name, get_psx_names, trim_name
from ..shared.types import PSX_PG_action_export
from .config import REMOVE_TRACK_LOCATION, REMOVE_TRACK_ROTATION, PsaConfig


class BoneMapping:
    def __init__(self, is_case_sensitive: bool = False):
        self.is_case_sensitive = is_case_sensitive


class PsaImportOptions:
    def __init__(
        self,
        action_name_prefix: str = '',
        bone_mapping: BoneMapping = BoneMapping(),
        fps_custom: float = 30.0,
        fps_source: str = 'SEQUENCE',
        psa_config: PsaConfig = PsaConfig(),
        sequence_names: list[str] | None = None,
        should_convert_to_samples: bool = False,
        should_overwrite: bool = False,
        should_stash: bool = False,
        should_use_config_file: bool = True,
        should_use_fake_user: bool = False,
        should_write_keyframes: bool = True,
        should_write_metadata: bool = True,
        should_write_scale_keys: bool = True,
        translation_scale: float = 1.0,
        should_trim_name_whitespace: bool = True,
    ):
        self.action_name_prefix = action_name_prefix
        self.bone_mapping = bone_mapping
        self.fps_custom = fps_custom
        self.fps_source = fps_source
        self.psa_config = psa_config
        self.sequence_names = sequence_names if sequence_names is not None else []
        self.should_convert_to_samples = should_convert_to_samples
        self.should_overwrite = should_overwrite
        self.should_stash = should_stash
        self.should_use_config_file = should_use_config_file
        self.should_use_fake_user = should_use_fake_user
        self.should_write_keyframes = should_write_keyframes
        self.should_write_metadata = should_write_metadata
        self.should_write_scale_keys = should_write_scale_keys
        self.translation_scale = translation_scale
        # Ancient PSK and PSA exporters would pad names with spaces instead of null bytes. When this is enabled,
        # leading and trailing whitespace is removed from sequence and bone names, and the armature's bone names are
        # also trimmed when matching them against the PSA's bone names.
        self.should_trim_name_whitespace = should_trim_name_whitespace


class ImportBone:
    def __init__(self, psa_bone: PsxBone):
        self.psa_bone: PsxBone = psa_bone
        self.parent: ImportBone | None = None
        self.armature_bone: Bone | None = None
        self.pose_bone: PoseBone | None = None
        self.original_location: Vector = Vector()
        self.original_rotation: Quaternion = Quaternion()
        self.post_rotation: Quaternion = Quaternion()
        # Rotation that takes the armature bone's frame to the PSK frame (identity unless the bones were re-oriented).
        self.rotation_offset: Quaternion = Quaternion()
        self.fcurves: list[FCurve] = []


def _quaternion_left_product_matrix(q: Quaternion) -> np.ndarray:
    """Returns the matrix M such that `q @ p` equals `M @ p`, with quaternions as (w, x, y, z) vectors."""
    w, x, y, z = q
    return np.array(((w, -x, -y, -z), (x, w, -z, y), (y, z, w, -x), (z, -y, x, w)))


def _quaternion_right_product_matrix(q: Quaternion) -> np.ndarray:
    """Returns the matrix M such that `p @ q` equals `M @ p`, with quaternions as (w, x, y, z) vectors."""
    w, x, y, z = q
    return np.array(((w, -x, -y, -z), (x, w, z, -y), (y, -z, w, x), (z, y, -x, w)))


_QUATERNION_CONJUGATE_MATRIX = np.diag((1.0, -1.0, -1.0, -1.0))


class LocalSpaceTransform:
    """
    Converts the keys of a bone from the PSA's space to the local space of the armature bone. Each part of the
    conversion is linear in the key data, so it is done with matrices that apply to all the frames of a sequence at once.
    """

    def __init__(self, import_bone: ImportBone):
        offset = import_bone.rotation_offset
        post_rotation = import_bone.post_rotation
        # The rotation is `post_rotation⁻¹ @ key' @ original_rotation @ post_rotation`, where `key'` is the conjugate
        # of the key's rotation, except for root bones, where it is the key's rotation.
        self.rotation_matrix = _quaternion_left_product_matrix(
            post_rotation.conjugated()
        ) @ _quaternion_right_product_matrix(import_bone.original_rotation @ post_rotation)
        if import_bone.parent is not None:
            self.rotation_matrix = self.rotation_matrix @ _QUATERNION_CONJUGATE_MATRIX
        # The location is rotated by `post_rotation⁻¹`.
        self.original_location = np.array(import_bone.original_location)
        self.location_matrix = np.array(post_rotation.conjugated().to_matrix())
        # The values so far are relative to the PSK frame of the bone. If the bone was re-oriented, they are taken to
        # its frame in Blender: the rotation becomes `offset @ r @ offset⁻¹`, and the location is rotated by `offset`.
        self.offset_matrix: np.ndarray | None = None
        self.scale_matrix: np.ndarray | None = None
        if not is_identity_rotation(offset):
            self.offset_matrix = _quaternion_left_product_matrix(offset) @ _quaternion_right_product_matrix(
                offset.conjugated()
            )
            offset_rotation_matrix = np.array(offset.to_matrix())
            self.location_matrix = offset_rotation_matrix @ self.location_matrix
            # Scale has no direction, so non-uniform scale is mapped onto the axes of the bone by the absolute values of
            # the offset's rotation matrix. This is only exact when the offset permutes the axes (multiples of 90°).
            self.scale_matrix = np.abs(offset_rotation_matrix)

    def apply(self, data: np.ndarray):
        """
        Converts the key data of the bone in place.

        @param data: An Fx10 matrix of the bone's keys, where F is the number of frames.
        """
        rotation = data[:, 0:4] @ self.rotation_matrix.T
        # Keep the scalar part non-negative. The keys of a PSA often flip sign between frames, so this avoids
        # interpolating the long way around between them (it matches the sign that `mathutils` used to produce here).
        rotation[rotation[:, 0] < 0.0] *= -1.0
        if self.offset_matrix is not None:
            rotation = rotation @ self.offset_matrix.T
        data[:, 0:4] = rotation
        data[:, 4:7] = (data[:, 4:7] - self.original_location) @ self.location_matrix.T
        if self.scale_matrix is not None:
            scale = data[:, 7:10]
            is_non_uniform = (scale[:, 0] != scale[:, 1]) | (scale[:, 1] != scale[:, 2])
            scale[is_non_uniform] = scale[is_non_uniform] @ self.scale_matrix.T


# Translations smaller than this are not considered to be translations.
CONNECTED_BONE_TRANSLATION_TOLERANCE = 1e-3


class PsaImportResult:
    def __init__(self):
        self.warnings: list[str] = []


def _get_armature_bone_index_for_psa_bone(
    psa_bone_name: str, armature_bone_names: list[str], bone_mapping: BoneMapping, should_trim_whitespace: bool
) -> int | None:
    """
    @param psa_bone_name: The name of the PSA bone.
    @param armature_bone_names: The names of the bones in the armature.
    @param bone_mapping: Bone mapping information.
    @param should_trim_whitespace: Whether to ignore leading and trailing whitespace when comparing names.
    @return: The index of the armature bone that corresponds to the given PSA bone, or None if no such bone exists.
    """

    def normalize(name: str) -> str:
        name = trim_name(name, should_trim_whitespace)
        return name if bone_mapping.is_case_sensitive else name.casefold()

    normalized_psa_bone_name = normalize(psa_bone_name)
    for armature_bone_index, armature_bone_name in enumerate(armature_bone_names):
        if normalize(armature_bone_name) == normalized_psa_bone_name:
            return armature_bone_index

    return None


def _resample_sequence_data_matrix(sequence_data_matrix: np.ndarray, frame_step: float = 1.0) -> np.ndarray:
    """
    Resamples the sequence data matrix to the target frame count.

    @param sequence_data_matrix: FxBx7 matrix where F is the number of frames, B is the number of bones, and X is the
    number of data elements per bone.
    @param frame_step: The step between frames in the resampled sequence.
    @return: The resampled sequence data matrix, or sequence_data_matrix if no resampling is necessary.
    """

    def _get_sample_frame_times(source_frame_count: int, frame_step: float) -> Iterable[float]:
        # TODO: for correctness, we should also emit the target frame time as well (because the last frame can be a
        #  fractional frame).
        assert frame_step > 0.0, 'Frame step must be greater than 0'
        time = 0.0
        while time < source_frame_count - 1:
            yield time
            time += frame_step
        yield source_frame_count - 1

    if frame_step == 1.0:
        # No resampling is necessary.
        return sequence_data_matrix

    source_frame_count, bone_count = sequence_data_matrix.shape[:2]
    sample_frame_times = list(_get_sample_frame_times(source_frame_count, frame_step))
    target_frame_count = len(sample_frame_times)
    resampled_sequence_data_matrix = np.zeros((target_frame_count, bone_count, 10), dtype=float)

    for sample_frame_index, sample_frame_time in enumerate(sample_frame_times):
        frame_index = int(sample_frame_time)
        if sample_frame_time % 1.0 == 0.0:
            # Sample time has no fractional part, so just copy the frame.
            resampled_sequence_data_matrix[sample_frame_index, :, :] = sequence_data_matrix[frame_index, :, :]
        else:
            # Sample time has a fractional part, so interpolate between two frames.
            next_frame_index = frame_index + 1
            for bone_index in range(bone_count):
                source_frame_1_data = sequence_data_matrix[frame_index, bone_index, :]
                source_frame_2_data = sequence_data_matrix[next_frame_index, bone_index, :]
                factor = sample_frame_time - frame_index
                q = Quaternion(source_frame_1_data[:4]).slerp(Quaternion(source_frame_2_data[:4]), factor)
                q.normalize()
                l = Vector(source_frame_1_data[4:7]).lerp(Vector(source_frame_2_data[4:7]), factor)
                s = Vector(source_frame_1_data[7:]).lerp(Vector(source_frame_2_data[7:]), factor)
                resampled_sequence_data_matrix[sample_frame_index, bone_index, :] = (
                    q.w,
                    q.x,
                    q.y,
                    q.z,
                    l.x,
                    l.y,
                    l.z,
                    s.x,
                    s.y,
                    s.z,
                )

    return resampled_sequence_data_matrix


def _read_sequence_data_matrix(psa_reader: PsaReader, sequence_name: str) -> np.ndarray:
    """
    Reads and returns the data matrix for the given sequence.
    The order of the data in the third axis is Qw, Qx, Qy, Qz, Lx, Ly, Lz, Sx, Sy, Sz

    @param sequence_name: The name of the sequence.
    @return: An FxBx10 matrix where F is the number of frames, B is the number of bones.
    """
    sequence = psa_reader.sequences[sequence_name]
    bone_count = len(psa_reader.bones)
    matrix = np.ones((sequence.frame_count, bone_count, 10))
    # The keys are laid out as (Lx, Ly, Lz, Qx, Qy, Qz, Qw, time), so they can be read straight from their bytes.
    keys = psa_reader.read_sequence_keys(sequence_name)
    keys = np.frombuffer(b''.join(keys), dtype=np.float32).reshape(sequence.frame_count, bone_count, 8)
    matrix[:, :, 0] = keys[:, :, 6]
    matrix[:, :, 1:4] = keys[:, :, 3:6]
    matrix[:, :, 4:7] = keys[:, :, 0:3]
    # Populate scale data, if it exists. The scale keys are laid out as (Sx, Sy, Sz, time).
    scale_keys = psa_reader.read_sequence_scale_keys(sequence_name)
    if len(scale_keys) > 0:
        scale_keys = np.frombuffer(b''.join(scale_keys), dtype=np.float32)
        matrix[:, :, 7:] = scale_keys.reshape(sequence.frame_count, bone_count, 4)[:, :, 0:3]
    return matrix


def import_psa(
    context: Context, psa_reader: PsaReader, armature_object: Object, options: PsaImportOptions
) -> PsaImportResult:

    assert context.window_manager

    result = PsaImportResult()
    sequences = [psa_reader.sequences[x] for x in options.sequence_names]
    armature_data = typing_cast(Armature, armature_object.data)

    # Decode the names up-front so that any name clashes are reported before anything is created.
    sequence_names = get_psx_names((x.name for x in sequences), options.should_trim_name_whitespace, 'sequence')
    psa_bone_names_from_file = get_psx_names(
        (x.name for x in psa_reader.bones), options.should_trim_name_whitespace, 'bone'
    )

    # Create an index mapping from bones in the PSA to bones in the target armature.
    psa_to_armature_bone_indices = {}
    armature_to_psa_bone_indices = {}
    armature_bone_names = [x.name for x in armature_data.bones]
    psa_bone_names = []
    duplicate_mappings = []

    for psa_bone_index, psa_bone_name in enumerate(psa_bone_names_from_file):
        armature_bone_index = _get_armature_bone_index_for_psa_bone(
            psa_bone_name, armature_bone_names, options.bone_mapping, options.should_trim_name_whitespace
        )
        if armature_bone_index is not None:
            # Ensure that no other PSA bone has been mapped to this armature bone yet.
            if armature_bone_index not in armature_to_psa_bone_indices:
                psa_to_armature_bone_indices[psa_bone_index] = armature_bone_index
                armature_to_psa_bone_indices[armature_bone_index] = psa_bone_index
            else:
                # This armature bone has already been mapped to a PSA bone.
                duplicate_mappings.append(
                    (psa_bone_index, armature_bone_index, armature_to_psa_bone_indices[armature_bone_index])
                )
            psa_bone_names.append(armature_bone_names[armature_bone_index])
        else:
            psa_bone_names.append(psa_bone_name)

    # Warn about duplicate bone mappings.
    if len(duplicate_mappings) > 0:
        for psa_bone_index, armature_bone_index, mapped_psa_bone_index in duplicate_mappings:
            psa_bone_name = psa_bone_names[psa_bone_index]
            armature_bone_name = armature_bone_names[armature_bone_index]
            mapped_psa_bone_name = psa_bone_names[mapped_psa_bone_index]
            result.warnings.append(
                f'PSA bone {psa_bone_index} ({psa_bone_name}) could not be mapped to armature bone {armature_bone_index} ({armature_bone_name}) because the armature bone is already mapped to PSA bone {mapped_psa_bone_index} ({mapped_psa_bone_name})'
            )

    # Report if there are missing bones in the target armature.
    missing_bone_names = set(psa_bone_names).difference(set(armature_bone_names))
    if len(missing_bone_names) > 0:
        result.warnings.append(
            f"The armature '{armature_object.name}' is missing {len(missing_bone_names)} bones that exist in "
            'the PSA:\n' + str(sorted(missing_bone_names))
        )
    del armature_bone_names

    assert armature_object.pose

    # Create intermediate bone data for import operations.
    import_bones = []
    psa_bone_names_to_import_bones = dict()

    for (psa_bone_index, psa_bone), psa_bone_name in zip(enumerate(psa_reader.bones), psa_bone_names):
        if psa_bone_index not in psa_to_armature_bone_indices:
            # PSA bone does not map to armature bone, skip it and leave an empty bone in its place.
            import_bones.append(None)
            continue
        import_bone = ImportBone(psa_bone)
        import_bone.armature_bone = armature_data.bones[psa_bone_name]
        import_bone.pose_bone = armature_object.pose.bones[psa_bone_name]
        psa_bone_names_to_import_bones[psa_bone_name] = import_bone
        import_bones.append(import_bone)

    bones_with_missing_parents = []

    for import_bone in filter(lambda x: x is not None, import_bones):
        armature_bone = import_bone.armature_bone
        has_parent = armature_bone.parent is not None
        if has_parent:
            if armature_bone.parent.name in psa_bone_names:
                import_bone.parent = psa_bone_names_to_import_bones[armature_bone.parent.name]
            else:
                # Add a warning if the parent bone is not in the PSA.
                bones_with_missing_parents.append(armature_bone)
        # Calculate the original location & rotation of each bone, relative to its parent (in the PSK frame).
        relative_matrix = get_psx_relative_matrix_local(armature_bone)
        import_bone.original_location = relative_matrix.to_translation()
        import_bone.original_rotation = relative_matrix.to_quaternion().conjugated()

        import_bone.post_rotation = import_bone.original_rotation.conjugated()
        import_bone.rotation_offset = get_rotation_offset(armature_bone)

    local_space_transforms = [LocalSpaceTransform(x) if x is not None else None for x in import_bones]

    # The keys of a PSA are relative to the original (imported) positions of the bones.
    displaced_bone_names = [
        x.armature_bone.name for x in import_bones if x is not None and is_head_displaced(x.armature_bone)
    ]
    if len(displaced_bone_names) > 0:
        result.warnings.append(
            f'{len(displaced_bone_names)} bone(s) have been moved since they were imported, so the animations will not '
            'deform the mesh correctly. Use `Restore Original Transform` with `Restore Position` on these bones '
            '(or move them back) before importing the animations:\n' + str(displaced_bone_names)
        )

    # Warn about bones with missing parents.
    if len(bones_with_missing_parents) > 0:
        count = len(bones_with_missing_parents)
        message = f'{count} bone(s) have parents that are not present in the PSA:\n' + str(
            [x.name for x in bones_with_missing_parents]
        )
        result.warnings.append(message)

    linear_interpolation = bpy.types.Keyframe.bl_rna.properties['interpolation'].enum_items['LINEAR'].value

    context.window_manager.progress_begin(0, len(sequences))

    # Create and populate the data for new sequences.
    actions = []
    translated_connected_bone_names: set[str] = set()
    for sequence_index, (sequence_key, sequence, sequence_name) in enumerate(
        zip(options.sequence_names, sequences, sequence_names, strict=True)
    ):
        # Add the action.
        action_name = options.action_name_prefix + sequence_name

        # Get the bone track flags for this sequence, or an empty dictionary if none exist.
        # The config file and the PSA reader identify sequences by their key, which is their untrimmed name.
        sequence_bone_track_flags = dict()
        if sequence_key in options.psa_config.sequence_bone_flags.keys():
            sequence_bone_track_flags = options.psa_config.sequence_bone_flags[sequence_key]

        if options.should_overwrite and action_name in bpy.data.actions:
            action = bpy.data.actions[action_name]
        else:
            action = bpy.data.actions.new(name=action_name)

        # An action that is being overwritten may have been made for another object, so it may not have a slot for this
        # armature object yet.
        action_slot = action.slots.get(f'OB{armature_object.name}', None)
        if action_slot is None:
            action_slot = action.slots.new('OBJECT', armature_object.name)

        assert action_slot

        # Calculate the target FPS.
        match options.fps_source:
            case 'CUSTOM':
                target_fps = options.fps_custom
            case 'SCENE':
                assert context.scene
                target_fps = context.scene.render.fps
            case 'SEQUENCE':
                target_fps = sequence.fps
            case _:
                assert False, f'Invalid FPS source: {options.fps_source}'

        if options.should_write_keyframes:
            channelbag = anim_utils.action_ensure_channelbag_for_slot(action, action_slot)

            # Create f-curves for the rotation and location of each bone.
            for psa_bone_index, armature_bone_index in psa_to_armature_bone_indices.items():
                bone_track_flags = sequence_bone_track_flags.get(psa_bone_index, 0)
                import_bone = import_bones[psa_bone_index]
                pose_bone = import_bone.pose_bone
                rotation_data_path = pose_bone.path_from_id('rotation_quaternion')
                location_data_path = pose_bone.path_from_id('location')
                scale_data_path = pose_bone.path_from_id('scale')
                add_rotation_fcurves = (bone_track_flags & REMOVE_TRACK_ROTATION) == 0
                add_location_fcurves = (bone_track_flags & REMOVE_TRACK_LOCATION) == 0
                add_scale_fcurves = psa_reader.has_scale_keys and options.should_write_scale_keys
                import_bone.fcurves = [
                    channelbag.fcurves.ensure(rotation_data_path, index=0, group_name=pose_bone.name)
                    if add_rotation_fcurves
                    else None,  # Qw
                    channelbag.fcurves.ensure(rotation_data_path, index=1, group_name=pose_bone.name)
                    if add_rotation_fcurves
                    else None,  # Qx
                    channelbag.fcurves.ensure(rotation_data_path, index=2, group_name=pose_bone.name)
                    if add_rotation_fcurves
                    else None,  # Qy
                    channelbag.fcurves.ensure(rotation_data_path, index=3, group_name=pose_bone.name)
                    if add_rotation_fcurves
                    else None,  # Qz
                    channelbag.fcurves.ensure(location_data_path, index=0, group_name=pose_bone.name)
                    if add_location_fcurves
                    else None,  # Lx
                    channelbag.fcurves.ensure(location_data_path, index=1, group_name=pose_bone.name)
                    if add_location_fcurves
                    else None,  # Ly
                    channelbag.fcurves.ensure(location_data_path, index=2, group_name=pose_bone.name)
                    if add_location_fcurves
                    else None,  # Lz
                    channelbag.fcurves.ensure(scale_data_path, index=0, group_name=pose_bone.name)
                    if add_scale_fcurves
                    else None,  # Sx
                    channelbag.fcurves.ensure(scale_data_path, index=1, group_name=pose_bone.name)
                    if add_scale_fcurves
                    else None,  # Sy
                    channelbag.fcurves.ensure(scale_data_path, index=2, group_name=pose_bone.name)
                    if add_scale_fcurves
                    else None,  # Sz
                ]

            # Read the sequence data matrix from the PSA.
            sequence_data_matrix = _read_sequence_data_matrix(psa_reader, sequence_key)

            if options.translation_scale != 1.0:
                # Scale the translation data.
                sequence_data_matrix[:, :, 4:7] *= options.translation_scale

            # Convert the sequence's data from world-space to local-space.
            for bone_index, import_bone in enumerate(import_bones):
                if import_bone is None:
                    continue
                local_space_transforms[bone_index].apply(sequence_data_matrix[:, bone_index])

                # Blender ignores the location of connected bones, so any translation that is written for them is lost.
                bone_track_flags = sequence_bone_track_flags.get(bone_index, 0)
                if (
                    import_bone.armature_bone is not None
                    and import_bone.armature_bone.use_connect
                    and (bone_track_flags & REMOVE_TRACK_LOCATION) == 0
                    and np.abs(sequence_data_matrix[:, bone_index, 4:7]).max() > CONNECTED_BONE_TRANSLATION_TOLERANCE
                ):
                    translated_connected_bone_names.add(import_bone.armature_bone.name)

            # Resample the sequence data to the target FPS.
            # If the target frame count is the same as the source frame count, this will be a no-op.
            resampled_sequence_data_matrix = _resample_sequence_data_matrix(
                sequence_data_matrix, frame_step=sequence.fps / target_fps
            )

            # Write the keyframes out.
            # Note that the f-curve data consists of alternating time and value data.
            target_frame_count = resampled_sequence_data_matrix.shape[0]
            fcurve_data = np.zeros(2 * target_frame_count, dtype=float)
            fcurve_data[0::2] = range(target_frame_count)
            interpolation_data = np.full(target_frame_count, linear_interpolation, dtype=np.int32)

            for bone_index, import_bone in enumerate(import_bones):
                if import_bone is None:
                    continue
                for fcurve_index, fcurve in enumerate(import_bone.fcurves):
                    if fcurve is None:
                        continue
                    fcurve.keyframe_points.clear()
                    fcurve_data[1::2] = resampled_sequence_data_matrix[:, bone_index, fcurve_index]
                    fcurve.keyframe_points.add(target_frame_count)
                    fcurve.keyframe_points.foreach_set('co', fcurve_data)
                    fcurve.keyframe_points.foreach_set('interpolation', interpolation_data)
                    fcurve.update()

            if options.should_convert_to_samples:
                # Bake the curve to samples.
                for fcurve in channelbag.fcurves:
                    fcurve.convert_to_samples(start=0, end=target_frame_count)

        # Write meta-data.
        if options.should_write_metadata:
            pg = typing_cast(PSX_PG_action_export, action.psa_export)
            pg.fps = target_fps
            pg.group = decode_psx_name(sequence.group)

        action.use_fake_user = options.should_use_fake_user

        actions.append(action)

        context.window_manager.progress_update(sequence_index)

    # If the user specifies, store the new animations as strips on a non-contributing NLA track.
    if options.should_stash:
        animation_data = armature_object.animation_data
        if animation_data is None:
            animation_data = armature_object.animation_data_create()
        for action in actions:
            nla_track = animation_data.nla_tracks.new()
            nla_track.name = action.name
            nla_track.mute = True
            nla_track.strips.new(name=action.name, start=0, action=action)

    if len(translated_connected_bone_names) > 0:
        result.warnings.append(
            f'{len(translated_connected_bone_names)} bone(s) are connected to their parents, but the PSA translates '
            'them. Blender ignores the translation of connected bones, so these animations will not play back '
            'correctly. Disconnect the bones (or import the PSK without `Connect Bones`) to fix this:\n'
            + str(sorted(translated_connected_bone_names))
        )

    context.window_manager.progress_end()

    return result
