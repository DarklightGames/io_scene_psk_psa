from collections.abc import Iterable
from typing import Any

import bpy
from bpy.types import Action, AnimData, Context, Object, PoseBone
from mathutils import Matrix, Quaternion, Vector
from psk_psa_py.psa.data import Psa

from ..shared.bone_orientation import get_psx_pose_matrix, get_psx_relative_pose_matrix
from ..shared.helpers import (
    PsxBoneCollection,
    convert_bpy_quaternion_to_psx_quaternion,
    convert_vector_to_vector3,
    create_psx_bones,
    encode_psx_name,
    get_coordinate_system_transform,
    raise_if_duplicate_names,
    trim_name,
)


class PsaBuildSequence:
    class NlaState:
        def __init__(self):
            self.action: Action | None = None
            self.frame_start: int = 0
            self.frame_end: int = 0

    def __init__(self, armature_object: Object, anim_data: AnimData):
        self.armature_object = armature_object
        self.anim_data = anim_data
        self.name: str = ''
        self.nla_state: PsaBuildSequence.NlaState = PsaBuildSequence.NlaState()
        self.compression_ratio: float = 1.0
        self.key_quota: int = 0
        self.fps: float = 30.0
        self.group: str | None = None


class PsaBuildOptions:
    def __init__(self):
        self.armature_objects: list[Object] = []
        self.animation_data: AnimData | None = None
        self.sequences: list[PsaBuildSequence] = []
        self.bone_filter_mode: str = 'ALL'
        self.bone_collection_indices: list[PsxBoneCollection] = []
        self.sequence_name_prefix: str = ''
        self.sequence_name_suffix: str = ''
        self.scale = 1.0
        self.sampling_mode: str = 'INTERPOLATED'  # One of ('INTERPOLATED', 'SUBFRAME')
        self.export_space = 'WORLD'
        self.forward_axis = 'X'
        self.up_axis = 'Z'
        self.sequence_source = 'ACTIONS'  # One of ('ACTIONS', 'TIMELINE_MARKERS', 'NLA_STRIPS')
        self.should_trim_name_whitespace = True

    @property
    def bone_collection_primary_key(self) -> str:
        return 'DATA' if self.sequence_source == 'ACTIVE_ACTION' else 'OBJECT'


class PsaExportBone:
    def __init__(
        self,
        pose_bone: PoseBone | None,
        armature_object: Object | None,
        scale: Vector,
        attached_to: tuple[Object, PoseBone] | None = None,
    ):
        self.pose_bone = pose_bone
        self.armature_object = armature_object
        # The scale applied to the locations of the bones relative to their parents (the armature object's world scale
        # multiplied by the export scale).
        self.scale = scale
        # For the root bone of an armature that is parented to a bone of another exported armature, that armature and
        # bone. The root bone is exported as a child of that bone, as it is in the PSK (see `create_psx_bones`).
        self.attached_to = attached_to


def _get_attached_to(armature_object: Object, armature_objects: Iterable[Object]) -> tuple[Object, PoseBone] | None:
    """
    Returns the armature object and pose bone that the armature object's root bone is attached to, if the armature is
    parented to a bone of another armature that is being exported.
    """
    parent = armature_object.parent
    if armature_object.parent_type != 'BONE' or parent is None or parent not in armature_objects:
        return None
    assert parent.pose is not None
    parent_pose_bone = parent.pose.bones.get(armature_object.parent_bone)
    if parent_pose_bone is None:
        return None
    return parent, parent_pose_bone


def _get_pose_bone_location_and_rotation(
    export_bone: PsaExportBone,
    export_space: str,
    export_scale: float,
    coordinate_system_transform: Matrix,
) -> tuple[Vector, Quaternion]:
    """
    Returns the location and rotation of the bone in the current pose, using the same conventions as the bones of the
    PSK (see `create_psx_bones`): the root bone has its location and rotation in the export space, and every other bone
    has its location relative to its parent and the conjugate of its rotation relative to its parent.
    """
    pose_bone = export_bone.pose_bone
    armature_object = export_bone.armature_object
    assert pose_bone is not None and armature_object is not None

    if pose_bone.parent is not None:
        pose_bone_matrix = get_psx_relative_pose_matrix(pose_bone)
        location = pose_bone_matrix.to_translation()
        location *= export_bone.scale
        rotation = pose_bone_matrix.to_quaternion().normalized().conjugated()
    elif export_bone.attached_to is not None:
        # The root bone of an attached armature is a child of the bone it is attached to. The relative location is
        # measured in world units (so neither armature's scale is divided out), like it is in the PSK.
        parent_armature_object, parent_pose_bone = export_bone.attached_to
        parent_location, parent_rotation, _ = (
            parent_armature_object.matrix_world @ get_psx_pose_matrix(parent_pose_bone)
        ).decompose()
        world_location, world_rotation, _ = (armature_object.matrix_world @ get_psx_pose_matrix(pose_bone)).decompose()
        parent_rotation_inverse = parent_rotation.inverted()
        location = (parent_rotation_inverse @ (world_location - parent_location)) * export_scale
        rotation = (parent_rotation_inverse @ world_rotation).normalized().conjugated()
    else:
        match export_space:
            case 'ARMATURE':
                # Relative to the location and rotation of the armature object, but not its scale, which is kept, like
                # it is for the bones of the PSK.
                armature_location, armature_rotation, _ = armature_object.matrix_world.decompose()
                armature_space_matrix = Matrix.Translation(armature_location) @ armature_rotation.to_matrix().to_4x4()
                pose_bone_matrix = (
                    armature_space_matrix.inverted() @ armature_object.matrix_world @ get_psx_pose_matrix(pose_bone)
                )
            case 'WORLD':
                pose_bone_matrix = armature_object.matrix_world @ get_psx_pose_matrix(pose_bone)
            case 'ROOT':
                # In the space of the root bone, the root bone is always at the origin, so its own motion is dropped.
                pose_bone_matrix = Matrix.Identity(4)
            case _:
                assert False, f'Invalid export space: {export_space}'
        # The root bone is the only bone that is transformed by the coordinate system transform, since all the other
        # bones are relative to their parents.
        pose_bone_matrix = coordinate_system_transform @ pose_bone_matrix
        location = pose_bone_matrix.to_translation() * export_scale
        rotation = pose_bone_matrix.to_quaternion().normalized()

    return location, rotation


def _get_sequence_frame_count(export_sequence: PsaBuildSequence) -> int:
    """Returns the number of frames that will be sampled for the sequence, taking the compression ratio into account."""
    frame_count_raw = abs(export_sequence.nla_state.frame_end - export_sequence.nla_state.frame_start) + 1
    return max(1, max(export_sequence.key_quota, int(frame_count_raw * export_sequence.compression_ratio)))


def get_export_sequence_name(name: str, prefix: str, suffix: str, should_trim_whitespace: bool) -> str:
    """Returns the name that a sequence will be exported with."""
    return trim_name(f'{prefix}{name}{suffix}', should_trim_whitespace)


class _AnimatedPropertySnapshot:
    """
    The values of the properties of armature objects that any of the given actions animate, so that they can be put
    back.

    Assigning an action only sets the properties that the action animates; every other property keeps its value. Without
    putting the values back before each sequence, a property that one action animates and another does not would keep
    the value that the previous sequence left it with, so the output would depend on the order of the sequences.
    """

    def __init__(self, armature_objects: Iterable[Object], actions: Iterable[Action]):
        data_paths = sorted({x for action in actions for x in _get_action_data_paths(action)})
        # (owner, name, is_custom_property, value)
        self.values: list[tuple[Any, str, bool, Any]] = []
        for armature_object in armature_objects:
            for data_path in data_paths:
                value = _read_property(armature_object, data_path)
                if value is not None:
                    self.values.append(value)

    def restore(self):
        for owner, name, is_custom_property, value in self.values:
            try:
                if is_custom_property:
                    owner[name] = value
                else:
                    setattr(owner, name, value)
            except (AttributeError, KeyError, TypeError, ValueError):
                # The property cannot be set (e.g., it is read-only, or it was removed by a driver or a handler).
                pass


def _get_action_data_paths(action: Action) -> Iterable[str]:
    for layer in action.layers:
        for strip in layer.strips:
            for channelbag in strip.channelbags:
                for fcurve in channelbag.fcurves:
                    yield fcurve.data_path


def _read_property(obj: Object, data_path: str) -> tuple[Any, str, bool, Any] | None:
    """
    Returns the owner, the name and the value of the property at the data path, or None if the object has no such
    property. Custom properties (e.g., `pose.bones["Bone"]["prop"]`) are told apart from the other properties.
    """
    is_custom_property = data_path.endswith('"]')
    if is_custom_property:
        index = data_path.rfind('["')
        owner_path, name = data_path[:index], bpy.utils.unescape_identifier(data_path[index + 2 : -2])
    else:
        owner_path, _, name = data_path.rpartition('.')
    try:
        owner = obj.path_resolve(owner_path) if owner_path else obj
        value = owner[name] if is_custom_property else getattr(owner, name)
    except (AttributeError, KeyError, TypeError, ValueError):
        return None
    # Copy the value, since arrays and vectors are references to the property.
    if hasattr(value, 'to_list'):
        value = value.to_list()
    elif hasattr(value, '__len__') and not isinstance(value, str):
        value = tuple(value)
    elif not isinstance(value, (bool, int, float, str)):
        return None
    return owner, name, is_custom_property, value


def _get_actions_used_by_sequences(options: PsaBuildOptions) -> set[Action]:
    """The actions that the sequences assign, and those of the NLA strips, which play in the NLA and marker sequences."""
    actions = {x.nla_state.action for x in options.sequences if x.nla_state.action is not None}
    for armature_object in options.armature_objects:
        animation_data = armature_object.animation_data
        if animation_data is None:
            continue
        if animation_data.action is not None:
            actions.add(animation_data.action)
        for nla_track in animation_data.nla_tracks:
            for strip in nla_track.strips:
                if strip.action is not None:
                    actions.add(strip.action)
    return actions


def build_psa(context: Context, options: PsaBuildOptions) -> Psa:
    """
    Builds the PSA by playing each sequence and sampling the poses of the bones. The scene is left as it was found: the
    actions, the current frame and the values of the animated properties are put back afterwards, even if the build
    fails.
    """
    assert context.scene

    # Save each armature object's current action and frame so that we can restore the state once we are done.
    saved_armature_object_actions = {
        o: (o.animation_data.action, o.animation_data.action_slot)
        for o in options.armature_objects
        if o.animation_data is not None
    }
    saved_frame_current = context.scene.frame_current
    snapshot = _AnimatedPropertySnapshot(options.armature_objects, _get_actions_used_by_sequences(options))

    try:
        return _build_psa(context, options, snapshot)
    finally:
        snapshot.restore()
        for armature_object, (action, action_slot) in saved_armature_object_actions.items():
            armature_object.animation_data.action = action
            if action is not None and action_slot is not None and action_slot in list(action.slots):
                armature_object.animation_data.action_slot = action_slot
        context.scene.frame_set(saved_frame_current)


def _build_psa(context: Context, options: PsaBuildOptions, snapshot: _AnimatedPropertySnapshot) -> Psa:

    assert context.scene
    assert context.window_manager

    psa = Psa()

    armature_objects_for_bones = options.armature_objects
    if options.sequence_source == 'ACTIVE_ACTION' and len(options.armature_objects) >= 2:
        # Make sure that the data-block for all the selected armature objects is the same.
        if any(map(lambda o: o.data != options.armature_objects[0].data, options.armature_objects[1:])):
            raise RuntimeError(
                'All armature objects must share the same data-block when exporting from the active action'
            )
        armature_objects_for_bones = [options.armature_objects[0]]

    psx_bone_create_result = create_psx_bones(
        armature_objects=armature_objects_for_bones,
        export_space=options.export_space,
        forward_axis=options.forward_axis,
        up_axis=options.up_axis,
        scale=options.scale,
        bone_filter_mode=options.bone_filter_mode,
        bone_collection_indices=options.bone_collection_indices,
        bone_collection_primary_key=options.bone_collection_primary_key,
        should_trim_whitespace=options.should_trim_name_whitespace,
    )

    # Build list of PSA bones.
    # Note that the PSA bones are just here to validate the hierarchy.
    # The bind pose information is not used by the engine.
    psa.bones = [bone.psx_bone for bone in psx_bone_create_result.bones]

    # No bones are going to be exported.
    if len(psa.bones) == 0:
        raise RuntimeError('No bones available for export')

    # The armatures that have bones to export. The others are not part of the skeleton.
    exported_armature_objects = {x.armature_object for x in psx_bone_create_result.bones}

    # Add prefixes and suffixes to the names of the export sequences and, optionally, trim whitespace.
    for export_sequence in options.sequences:
        export_sequence.name = get_export_sequence_name(
            export_sequence.name,
            options.sequence_name_prefix,
            options.sequence_name_suffix,
            options.should_trim_name_whitespace,
        )

    # Sequence names must be unique, otherwise sequences would overwrite one another.
    raise_if_duplicate_names((x.name for x in options.sequences), 'sequence', options.should_trim_name_whitespace)

    # Now build the PSA sequences.
    # We actually alter the timeline frame and simply record the resultant pose bone matrices.
    frame_start_index = 0

    # Progress is tracked by the number of frames sampled, since sequences can vary greatly in length.
    total_frame_count = sum(_get_sequence_frame_count(x) for x in options.sequences)
    context.window_manager.progress_begin(0, total_frame_count)

    # The PSK applies the inverse of this transform to its root bone and meshes (see `create_psx_bones`), so the
    # animations must too.
    coordinate_system_transform = get_coordinate_system_transform(options.forward_axis, options.up_axis).inverted()

    for export_sequence in options.sequences:
        frame_start = export_sequence.nla_state.frame_start
        frame_end = export_sequence.nla_state.frame_end

        # Calculate the frame step based on the compression factor.
        frame_extents = abs(frame_end - frame_start)
        frame_count_raw = frame_extents + 1
        frame_count = _get_sequence_frame_count(export_sequence)
        frame_step = frame_extents / (frame_count - 1) if frame_count > 1 else 0.0

        # If this is a reverse sequence, we need to reverse the frame step.
        if frame_start > frame_end:
            frame_step = -frame_step

        sequence_duration = frame_count_raw / export_sequence.fps

        psa_sequence = Psa.Sequence()

        psa_sequence.name = encode_psx_name(export_sequence.name)

        if export_sequence.group is not None:
            psa_sequence.group = encode_psx_name(export_sequence.group)

        psa_sequence.frame_count = frame_count
        psa_sequence.frame_start_index = frame_start_index
        psa_sequence.fps = frame_count / sequence_duration
        psa_sequence.bone_count = len(psa.bones)
        psa_sequence.track_time = frame_count
        psa_sequence.key_reduction = 1.0

        frame = float(frame_start)

        # Start each sequence from the state the scene was in before the export, so that the properties that this
        # sequence does not animate do not keep the values that the previous sequence left them with.
        snapshot.restore()

        # Link the action to the animation data and update view layer.
        for armature_object in options.armature_objects:
            if armature_object.animation_data:
                armature_object.animation_data.action = export_sequence.nla_state.action

        assert context.view_layer
        context.view_layer.update()

        def add_key(location: Vector, rotation: Quaternion):
            key = Psa.Key()
            key.location = convert_vector_to_vector3(location)
            key.rotation = convert_bpy_quaternion_to_psx_quaternion(rotation)
            key.time = 1.0 / psa_sequence.fps
            psa.keys.append(key)

        armature_scales: dict[Object, Vector] = {}

        # Extract the scale from the world matrix of the evaluated armature object.
        for armature_object in options.armature_objects:
            evaluated_armature_object = armature_object.evaluated_get(context.evaluated_depsgraph_get())
            _, _, scale = evaluated_armature_object.matrix_world.decompose()
            scale *= options.scale
            armature_scales[armature_object] = scale

        # Create a list of export pose bones, in the same order as the bones as they appear in the armature.
        # The object contains the pose bone, the armature object, and a pre-calculated scaling value to apply to the
        # locations.
        export_bones: list[PsaExportBone] = []

        for bone in psx_bone_create_result.bones:
            if bone.armature_object is None:
                export_bone = PsaExportBone(None, None, Vector((1.0, 1.0, 1.0)))
                export_bones.append(export_bone)
                continue

            assert bone.armature_object.pose
            assert bone.bone_name is not None
            pose_bone = bone.armature_object.pose.bones[bone.bone_name]

            attached_to = (
                _get_attached_to(bone.armature_object, exported_armature_objects) if pose_bone.parent is None else None
            )
            export_bones.append(
                PsaExportBone(pose_bone, bone.armature_object, armature_scales[bone.armature_object], attached_to)
            )

        match options.sampling_mode:
            case 'INTERPOLATED':
                # Used as a store for the last frame's pose bone locations and rotations.
                last_frame: int | None = None
                last_frame_bone_poses: list[tuple[Vector, Quaternion]] = []

                next_frame: int | None = None
                next_frame_bone_poses: list[tuple[Vector, Quaternion]] = []

                for frame_index in range(frame_count):
                    if last_frame is None or last_frame != int(frame):
                        # Populate the bone poses for frame A.
                        last_frame = int(frame)

                        # TODO: simplify this code and make it easier to follow!
                        if next_frame == last_frame:
                            # Simply transfer the data from next_frame to the last_frame so that we don't need to
                            # resample anything.
                            last_frame_bone_poses = next_frame_bone_poses.copy()
                        else:
                            last_frame_bone_poses.clear()
                            context.scene.frame_set(frame=last_frame)
                            for export_bone in export_bones:
                                location, rotation = _get_pose_bone_location_and_rotation(
                                    export_bone, options.export_space, options.scale, coordinate_system_transform
                                )
                                last_frame_bone_poses.append((location, rotation))

                        next_frame = None
                        next_frame_bone_poses.clear()

                    # If this is not a subframe, just use the last frame's bone poses.
                    if frame % 1.0 == 0:
                        for i in range(len(export_bones)):
                            add_key(*last_frame_bone_poses[i])
                    else:
                        # Otherwise, this is a subframe, so we need to interpolate the pose between the next frame and the last frame.
                        if next_frame is None:
                            next_frame = last_frame + 1
                            context.scene.frame_set(frame=next_frame)
                            for export_bone in export_bones:
                                location, rotation = _get_pose_bone_location_and_rotation(
                                    export_bone, options.export_space, options.scale, coordinate_system_transform
                                )
                                next_frame_bone_poses.append((location, rotation))

                        factor = frame % 1.0

                        for i in range(len(export_bones)):
                            last_location, last_rotation = last_frame_bone_poses[i]
                            next_location, next_rotation = next_frame_bone_poses[i]

                            location = last_location.lerp(next_location, factor)
                            rotation = last_rotation.slerp(next_rotation, factor)

                            add_key(location, rotation)

                    frame += frame_step
                    context.window_manager.progress_update(frame_start_index + frame_index + 1)
            case 'SUBFRAME':
                for frame_index in range(frame_count):
                    context.scene.frame_set(frame=int(frame), subframe=frame % 1.0)

                    for export_bone in export_bones:
                        location, rotation = _get_pose_bone_location_and_rotation(
                            export_bone, options.export_space, options.scale, coordinate_system_transform
                        )
                        add_key(location, rotation)

                    frame += frame_step
                    context.window_manager.progress_update(frame_start_index + frame_index + 1)

        frame_start_index += frame_count

        psa.sequences[export_sequence.name] = psa_sequence

    context.window_manager.progress_end()

    return psa
