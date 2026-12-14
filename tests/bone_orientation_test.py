import math

import bpy
import pytest
from bpy.types import Armature
from mathutils import Quaternion, Vector
from psk_psa_py.psa.reader import PsaReader
from psk_psa_py.psk.reader import read_psk_from_file

from io_scene_psk_psa.psa.importer import PsaImportOptions, import_psa
from io_scene_psk_psa.psa.builder import PsaBuildOptions, PsaBuildSequence, build_psa
from io_scene_psk_psa.shared.bone_orientation import get_psx_bone_matrix_local, get_rotation_offset
from io_scene_psk_psa.shared.helpers import create_psx_bones
from psk_psa_py.psa.writer import write_psa_to_file

SHREK_PSK_FILEPATH = 'tests/data/Shrek.psk'
SHREK_PSA_FILEPATH = 'tests/data/Shrek.psa'

# Coordinates in the test data go up to ~50 units, and the transforms are stored as 32-bit floats.
LOCATION_TOLERANCE = 1e-2
ROTATION_TOLERANCE = 1e-3

ORIENTATIONS = ['ORIGINAL', 'ALIGN_TO_CHILDREN']

# A handful of sequences are enough to exercise the conversion.
SEQUENCE_COUNT = 3


@pytest.fixture(autouse=True)
def reset_scene():
    bpy.ops.wm.read_homefile(app_template='')
    yield


def import_armature(orientation: str, **kwargs):
    assert bpy.ops.psk.import_file(
        filepath=SHREK_PSK_FILEPATH, components='ARMATURE', bone_orientation=orientation, **kwargs
    ) == {'FINISHED'}
    armature_object = bpy.data.objects['Shrek']
    bpy.context.view_layer.objects.active = armature_object
    armature_object.select_set(True)
    return armature_object


def quaternion_distance(a: Quaternion, b: Quaternion) -> float:
    # q and -q are the same rotation.
    return min((a - b).magnitude, (a + b).magnitude)


def to_quaternion(psx_quaternion) -> Quaternion:
    return Quaternion((psx_quaternion.w, psx_quaternion.x, psx_quaternion.y, psx_quaternion.z))


def to_vector(psx_vector) -> Vector:
    return Vector((psx_vector.x, psx_vector.y, psx_vector.z))


@pytest.mark.parametrize('orientation', ORIENTATIONS)
def test_bones_round_trip(orientation):
    psk = read_psk_from_file(SHREK_PSK_FILEPATH)
    armature_object = import_armature(orientation)

    bones = create_psx_bones([armature_object], export_space='WORLD').bones

    assert len(bones) == len(psk.bones)
    for expected, result in zip(psk.bones, bones):
        assert result.psx_bone.parent_index == expected.parent_index
        assert (to_vector(result.psx_bone.location) - to_vector(expected.location)).length < LOCATION_TOLERANCE
        assert quaternion_distance(to_quaternion(result.psx_bone.rotation), to_quaternion(expected.rotation)) < (
            ROTATION_TOLERANCE
        )


def test_psk_orientation_has_no_offsets():
    armature_object = import_armature('ORIGINAL')
    armature_data: Armature = armature_object.data
    for bone in armature_data.bones:
        assert get_rotation_offset(bone).angle < 1e-4


def test_forward_orientation_points_at_children():
    armature_object = import_armature('ALIGN_TO_CHILDREN')
    armature_data: Armature = armature_object.data

    offset_count = 0
    for bone in armature_data.bones:
        if get_rotation_offset(bone).angle > 1e-3:
            offset_count += 1
        if len(bone.children) == 1:
            child = bone.children[0]
            if (child.head_local - bone.head_local).length > 1e-3:
                assert (bone.tail_local - child.head_local).length < 1e-3, f'{bone.name} does not point at its child'

    assert offset_count > 0, 'Expected at least some of the bones to be re-oriented'


def test_forward_orientation_keeps_bone_heads():
    psk_armature_object = import_armature('ORIGINAL')
    psk_heads = {bone.name: bone.head_local.copy() for bone in psk_armature_object.data.bones}
    bpy.data.objects.remove(psk_armature_object)

    armature_object = import_armature('ALIGN_TO_CHILDREN')
    for bone in armature_object.data.bones:
        assert (bone.head_local - psk_heads[bone.name]).length < LOCATION_TOLERANCE


def test_effective_rest_matrices_are_the_psk_matrices():
    psk_armature_object = import_armature('ORIGINAL')
    expected = {bone.name: bone.matrix_local.copy() for bone in psk_armature_object.data.bones}
    bpy.data.objects.remove(psk_armature_object)

    armature_object = import_armature('ALIGN_TO_CHILDREN')
    for bone in armature_object.data.bones:
        matrix = get_psx_bone_matrix_local(bone)
        assert (matrix.translation - expected[bone.name].translation).length < LOCATION_TOLERANCE
        assert quaternion_distance(matrix.to_quaternion(), expected[bone.name].to_quaternion()) < ROTATION_TOLERANCE


@pytest.mark.parametrize('orientation', ORIENTATIONS)
def test_psa_round_trip(orientation):
    armature_object = import_armature(orientation)

    assert bpy.ops.psa.import_all(filepath=SHREK_PSA_FILEPATH) == {'FINISHED'}

    with open(SHREK_PSA_FILEPATH, 'rb') as fp:
        psa_reader = PsaReader(fp)
        assert_psa_matches(armature_object, psa_reader)


def build_psa_from_actions(armature_object, psa_reader: PsaReader, sequence_names: list[str]):
    options = PsaBuildOptions()
    options.armature_objects = [armature_object]
    options.sequence_source = 'ACTIONS'
    for sequence_name in sequence_names:
        action = bpy.data.actions[sequence_name]
        sequence = PsaBuildSequence(armature_object, armature_object.animation_data_create())
        sequence.name = sequence_name
        sequence.nla_state.action = action
        sequence.nla_state.frame_start = int(action.frame_range[0])
        sequence.nla_state.frame_end = int(action.frame_range[1])
        sequence.fps = psa_reader.sequences[sequence_name].fps
        options.sequences.append(sequence)

    return build_psa(bpy.context, options)


def assert_psa_matches(armature_object, psa_reader: PsaReader):
    sequence_names = [x for x in psa_reader.sequences.keys()][:SEQUENCE_COUNT]
    psa = build_psa_from_actions(armature_object, psa_reader, sequence_names)
    bone_count = len(psa.bones)
    assert bone_count == len(psa_reader.bones)

    # Bones that are missing from the armature, or whose parent is missing from the PSA, can't be compared.
    psa_bone_names = {x.name for x in psa_reader.bones}
    comparable_bone_names = set()
    for psa_bone in psa_reader.bones:
        name = psa_bone.name.decode('windows-1252').rstrip('\0 ')
        bone = armature_object.data.bones.get(name)
        if bone is not None and (bone.parent is None or bone.parent.name.encode('windows-1252') in psa_bone_names):
            comparable_bone_names.add(psa_bone.name)

    for sequence_name in sequence_names:
        expected_keys = list(psa_reader.read_sequence_keys(sequence_name))
        sequence = psa.sequences[sequence_name]
        assert sequence.frame_count == psa_reader.sequences[sequence_name].frame_count
        start = sequence.frame_start_index * bone_count
        keys = psa.keys[start : start + len(expected_keys)]
        assert len(keys) == len(expected_keys)
        for key_index, (key, expected_key) in enumerate(zip(keys, expected_keys)):
            bone_name = psa_reader.bones[key_index % bone_count].name
            if bone_name not in comparable_bone_names:
                continue
            assert (to_vector(key.location) - to_vector(expected_key.location)).length < LOCATION_TOLERANCE, (
                f'{sequence_name} key {key_index} ({bone_name}) location'
            )
            assert quaternion_distance(to_quaternion(key.rotation), to_quaternion(expected_key.rotation)) < (
                ROTATION_TOLERANCE
            ), f'{sequence_name} key {key_index} ({bone_name}) rotation'


def _mean_non_leaf_length(armature_data: Armature) -> float:
    lengths = [x.length for x in armature_data.bones if len(x.children) > 0]
    return sum(lengths) / len(lengths)


def test_automatic_bone_length_is_a_tenth_of_the_mean_non_leaf_length():
    armature_object = import_armature('ALIGN_TO_CHILDREN', bone_length=5.0)
    armature_data: Armature = armature_object.data
    expected = 0.1 * _mean_non_leaf_length(armature_data)
    leaf_bones = [x for x in armature_data.bones if len(x.children) == 0]
    assert len(leaf_bones) > 0
    for bone in leaf_bones:
        assert abs(bone.length - expected) < 1e-3, f'{bone.name} has length {bone.length}, expected {expected}'


def test_fixed_bone_length_uses_the_bone_length():
    armature_object = import_armature('ALIGN_TO_CHILDREN', bone_length=3.0, bone_length_mode='FIXED')
    for bone in armature_object.data.bones:
        if len(bone.children) == 0:
            assert abs(bone.length - 3.0) < 1e-3


def test_parent_length_applies_to_chain_ends_only():
    armature_object = import_armature('ALIGN_TO_CHILDREN', bone_length_mode='PARENT', bone_length=3.0)
    expected_leaf_length = 0.1 * _mean_non_leaf_length(armature_object.data)
    chain_ends = 0
    attached_leaves = 0
    for bone in armature_object.data.bones:
        if len(bone.children) > 0 or bone.parent is None:
            continue
        if len(bone.parent.children) == 1:
            chain_ends += 1
            assert abs(bone.length - bone.parent.length) < 1e-3, f'{bone.name} should match the length of its parent'
        else:
            attached_leaves += 1
            assert abs(bone.length - expected_leaf_length) < 1e-3, f'{bone.name} is attached to a branching bone'
    assert chain_ends > 0 and attached_leaves > 0


def test_parent_length_mode_falls_back_to_bone_length_without_parent():
    # Suzanne has a single bone, which has no parent (and there are no other bones to base an automatic length on).
    assert bpy.ops.psk.import_file(
        filepath='tests/data/Suzanne.psk',
        components='ARMATURE',
        bone_length_mode='PARENT',
        bone_length=2.0,
    ) == {'FINISHED'}
    bone = bpy.data.objects['Suzanne'].data.bones[0]
    assert abs(bone.length - 2.0) < 1e-3


# For each rig, the bones that branch or have helper children, and the bone each of them should point at. These are the
# places where picking the wrong child is visible in the rig (the spine pointing at a clavicle, a clavicle at a helper
# bone, and so on).
SARGE_PSK_FILEPATH = 'tests/data/CS_Sarge_S0_Skelmesh.pskx'
UE5_PSK_FILEPATH = 'tests/data/SK_1033_1033001.pskx'

EXPECTED_TARGETS = {
    SHREK_PSK_FILEPATH: {
        'body_root_joint': 'body_waist_joint',
        'body_spine4_joint': 'body_neck_joint',
    },
    SARGE_PSK_FILEPATH: {
        'Root': 'Splitter',
        'Splitter': 'Spine1',
        'Spine1': 'Spine2',
        'Spine2': 'Spine3',
        'Spine3': 'Spine4',
        'Spine4': 'Neck',
        'Neck': 'Head',
        'L_Clavicle': 'L_Shoulder',
        'R_Clavicle': 'R_Shoulder',
        'L_Shoulder': 'L_Elbow',
        'R_Shoulder': 'R_Elbow',
        'L_Elbow': 'L_Hand',
        'R_Elbow': 'R_Hand',
        'L_Hip': 'L_Knee',
        'R_Hip': 'R_Knee',
        'L_Knee': 'L_Foot',
        'R_Knee': 'R_Foot',
    },
    UE5_PSK_FILEPATH: {
        'root': 'pelvis',
        'pelvis': 'spine_01',
        'spine_04': 'spine_05',
        'spine_05': 'neck_01',
        **{
            name: target
            for side in ('l', 'r')
            for name, target in {
                f'clavicle_{side}': f'upperarm_{side}',
                f'upperarm_{side}': f'lowerarm_{side}',
                f'lowerarm_{side}': f'hand_{side}',
                f'thigh_{side}': f'calf_{side}',
                f'calf_{side}': f'foot_{side}',
                f'foot_{side}': f'ball_{side}',
            }.items()
        },
    },
}

# Bones whose chosen target is allowed to be a little short of the expected child (see the known exceptions below).
KNOWN_SHORT_BONES = {'Spine4'}


@pytest.mark.parametrize('filepath', list(EXPECTED_TARGETS.keys()))
def test_best_continuation_points_bones_along_the_expected_chain(filepath):
    assert bpy.ops.psk.import_file(filepath=filepath, components='ARMATURE', bone_orientation='ORIGINAL') == {
        'FINISHED'
    }
    heads = {bone.name: bone.head_local.copy() for bone in bpy.context.view_layer.objects.active.data.bones}
    bpy.ops.wm.read_homefile(app_template='')
    assert bpy.ops.psk.import_file(filepath=filepath, components='ARMATURE', bone_orientation='ALIGN_TO_CHILDREN') == {
        'FINISHED'
    }
    bones = bpy.context.view_layer.objects.active.data.bones

    for name, target_name in EXPECTED_TARGETS[filepath].items():
        bone = bones[name]
        wanted = heads[target_name] - heads[name]
        actual = bone.tail_local - bone.head_local
        assert math.degrees(wanted.angle(actual)) < 10.0, f'{name} should point at {target_name}'
        if name not in KNOWN_SHORT_BONES:
            assert actual.length > 0.85 * wanted.length, f'{name} should reach {target_name}'
            assert actual.length < 1.15 * wanted.length, f'{name} overshoots {target_name}'


def test_best_continuation_ignores_distant_helper_bones():
    # The weapon point of the hand is at the origin, 120 units away, and must not pull the hand towards it.
    assert bpy.ops.psk.import_file(filepath=SARGE_PSK_FILEPATH, components='ARMATURE') == {'FINISHED'}
    hand = bpy.context.view_layer.objects.active.data.bones['L_Hand']
    assert hand.length < 30.0


def test_bones_are_not_connected_by_default():
    armature_object = import_armature('ALIGN_TO_CHILDREN')
    assert not any(bone.use_connect for bone in armature_object.data.bones)


def test_connect_bones_connects_the_bones_at_the_tail_of_their_parent():
    armature_object = import_armature('ALIGN_TO_CHILDREN', should_connect_bones=True)
    connected_count = 0
    unconnected_count = 0
    for bone in armature_object.data.bones:
        if bone.parent is None:
            assert not bone.use_connect
            continue
        at_parent_tail = (bone.head_local - bone.parent.tail_local).length <= 1e-3
        assert bone.use_connect == at_parent_tail, f'{bone.name} is connected incorrectly'
        if bone.use_connect:
            connected_count += 1
        else:
            unconnected_count += 1
    # The spine, limbs and fingers are single chains, while the face is a fan of bones around one parent.
    assert connected_count > 20
    assert unconnected_count > 0


def test_connect_bones_keeps_the_heads_where_they_were():
    original = import_armature('ORIGINAL')
    heads = {bone.name: bone.head_local.copy() for bone in original.data.bones}
    bpy.data.objects.remove(original)
    armature_object = import_armature('ALIGN_TO_CHILDREN', should_connect_bones=True)
    for bone in armature_object.data.bones:
        assert (bone.head_local - heads[bone.name]).length < LOCATION_TOLERANCE


def test_connect_bones_round_trip():
    psk = read_psk_from_file(SHREK_PSK_FILEPATH)
    armature_object = import_armature('ALIGN_TO_CHILDREN', should_connect_bones=True)
    bones = create_psx_bones([armature_object], export_space='WORLD').bones
    for expected, result in zip(psk.bones, bones):
        assert (to_vector(result.psx_bone.location) - to_vector(expected.location)).length < LOCATION_TOLERANCE
        assert quaternion_distance(to_quaternion(result.psx_bone.rotation), to_quaternion(expected.rotation)) < (
            ROTATION_TOLERANCE
        )


def import_sequences_and_get_warnings(armature_object) -> list[str]:
    with open(SHREK_PSA_FILEPATH, 'rb') as fp:
        psa_reader = PsaReader(fp)
        options = PsaImportOptions(sequence_names=list(psa_reader.sequences.keys())[:3])
        return import_psa(bpy.context, psa_reader, armature_object, options).warnings


def test_psa_import_warns_about_translated_connected_bones():
    # Blender ignores the translation of connected bones, and the animations of this rig do translate them.
    armature_object = import_armature('ALIGN_TO_CHILDREN', should_connect_bones=True)
    warnings = import_sequences_and_get_warnings(armature_object)
    assert any('connected' in warning for warning in warnings)


def test_psa_import_does_not_warn_without_connected_bones():
    armature_object = import_armature('ALIGN_TO_CHILDREN')
    warnings = import_sequences_and_get_warnings(armature_object)
    assert not any('connected' in warning for warning in warnings)


# ---------------------------------------------------------------------------------------------------------------------
# Restoring the original orientation


def _snapshot_bones(armature_object):
    return {
        bone.name: (bone.matrix_local.copy(), bone.length, get_psx_bone_matrix_local(bone))
        for bone in armature_object.data.bones
    }


def _select_bones(armature_object, names):
    for pose_bone in armature_object.pose.bones:
        pose_bone.select = pose_bone.name in names


@pytest.mark.parametrize('orientation', ORIENTATIONS)
def test_original_heads_are_stored_on_import(orientation):
    armature_object = import_armature(orientation)
    for bone in armature_object.data.bones:
        assert (Vector(bone.psk.original_head) - bone.head_local).length < 1e-4


def test_restore_all_bones_returns_them_to_their_psk_frame():
    armature_object = import_armature('ALIGN_TO_CHILDREN')
    before = _snapshot_bones(armature_object)
    assert bpy.ops.psk.reorient_bones(scope='ALL', length_mode='KEEP') == {'FINISHED'}
    for bone in armature_object.data.bones:
        rest, length, psk_rest = before[bone.name]
        assert get_rotation_offset(bone).angle < 1e-4, f'{bone.name} should have no offset left'
        # The Blender frame is now the PSK frame, and the head and the length are untouched.
        assert quaternion_distance(bone.matrix_local.to_quaternion(), psk_rest.to_quaternion()) < ROTATION_TOLERANCE
        assert (bone.head_local - rest.translation).length < 1e-4
        assert abs(bone.length - length) < 1e-4


def test_restore_selected_bones_only_touches_the_selected_bones():
    armature_object = import_armature('ALIGN_TO_CHILDREN')
    before = _snapshot_bones(armature_object)
    restored = {x.name for x in armature_object.data.bones if len(x.children) == 1}
    assert len(restored) > 0
    _select_bones(armature_object, restored)
    assert bpy.ops.psk.reorient_bones(scope='SELECTED') == {'FINISHED'}
    for bone in armature_object.data.bones:
        rest, _, psk_rest = before[bone.name]
        if bone.name in restored:
            assert get_rotation_offset(bone).angle < 1e-4
            assert quaternion_distance(bone.matrix_local.to_quaternion(), psk_rest.to_quaternion()) < ROTATION_TOLERANCE
        else:
            assert quaternion_distance(bone.matrix_local.to_quaternion(), rest.to_quaternion()) < 1e-5
            assert quaternion_distance(get_psx_bone_matrix_local(bone).to_quaternion(), psk_rest.to_quaternion()) < 1e-5


def test_restore_active_bone_only_touches_the_active_bone():
    armature_object = import_armature('ALIGN_TO_CHILDREN')
    armature_data: Armature = armature_object.data
    target_name = next(x.name for x in armature_data.bones if len(x.children) == 1)
    armature_data.bones.active = armature_data.bones[target_name]
    before = _snapshot_bones(armature_object)
    assert bpy.ops.psk.reorient_bones(scope='ACTIVE') == {'FINISHED'}
    for bone in armature_data.bones:
        changed = quaternion_distance(bone.matrix_local.to_quaternion(), before[bone.name][0].to_quaternion()) > 1e-4
        assert changed == (bone.name == target_name)


def test_restore_does_not_change_the_export():
    armature_object = import_armature('ALIGN_TO_CHILDREN')
    expected = create_psx_bones([armature_object], export_space='WORLD').bones
    assert bpy.ops.psk.reorient_bones(scope='ALL') == {'FINISHED'}
    bones = create_psx_bones([armature_object], export_space='WORLD').bones
    for expected_bone, bone in zip(expected, bones):
        assert (
            to_vector(bone.psx_bone.location) - to_vector(expected_bone.psx_bone.location)
        ).length < LOCATION_TOLERANCE
        assert (
            quaternion_distance(to_quaternion(bone.psx_bone.rotation), to_quaternion(expected_bone.psx_bone.rotation))
            < ROTATION_TOLERANCE
        )


def test_restore_with_fixed_length():
    armature_object = import_armature('ALIGN_TO_CHILDREN')
    assert bpy.ops.psk.reorient_bones(scope='ALL', length_mode='FIXED', bone_length=2.5) == {'FINISHED'}
    for bone in armature_object.data.bones:
        assert abs(bone.length - 2.5) < 1e-3


def _move_head(armature_object, name: str, delta: Vector):
    bpy.ops.object.mode_set(mode='EDIT')
    armature_object.data.edit_bones[name].head += delta
    bpy.ops.object.mode_set(mode='OBJECT')


def test_restore_position_moves_the_head_back():
    armature_object = import_armature('ALIGN_TO_CHILDREN')
    leaf_name = next(x.name for x in armature_object.data.bones if len(x.children) == 0)
    original_head = armature_object.data.bones[leaf_name].head_local.copy()
    _move_head(armature_object, leaf_name, Vector((1.0, 2.0, 3.0)))
    assert (armature_object.data.bones[leaf_name].head_local - original_head).length > 1.0

    _select_bones(armature_object, {leaf_name})
    assert bpy.ops.psk.reorient_bones(scope='SELECTED', should_restore_position=True) == {'FINISHED'}
    assert (armature_object.data.bones[leaf_name].head_local - original_head).length < 1e-3


def test_restore_without_position_keeps_the_head():
    armature_object = import_armature('ALIGN_TO_CHILDREN')
    leaf_name = next(x.name for x in armature_object.data.bones if len(x.children) == 0)
    original_head = armature_object.data.bones[leaf_name].head_local.copy()
    _move_head(armature_object, leaf_name, Vector((1.0, 2.0, 3.0)))
    moved_head = armature_object.data.bones[leaf_name].head_local.copy()

    _select_bones(armature_object, {leaf_name})
    assert bpy.ops.psk.reorient_bones(scope='SELECTED', should_restore_position=False) == {'FINISHED'}
    head = armature_object.data.bones[leaf_name].head_local
    assert (head - moved_head).length < 1e-4
    assert (head - original_head).length > 1.0


def test_restore_keeps_the_heads_of_connected_bones():
    armature_object = import_armature('ALIGN_TO_CHILDREN', should_connect_bones=True)
    bones = armature_object.data.bones
    connected_parents = {x.parent.name for x in bones if x.use_connect}
    assert len(connected_parents) > 0
    heads = {x.name: x.head_local.copy() for x in bones}
    _select_bones(armature_object, connected_parents)
    assert bpy.ops.psk.reorient_bones(scope='SELECTED') == {'FINISHED'}
    for bone in armature_object.data.bones:
        assert (bone.head_local - heads[bone.name]).length < 1e-3, f'{bone.name} moved'
    for name in connected_parents:
        assert not any(x.use_connect for x in armature_object.data.bones[name].children)


def test_restore_with_nothing_selected_is_cancelled():
    armature_object = import_armature('ALIGN_TO_CHILDREN')
    _select_bones(armature_object, set())
    assert bpy.ops.psk.reorient_bones(scope='SELECTED') == {'CANCELLED'}


def test_restore_detects_animation_data():
    from io_scene_psk_psa.shared.operators import _has_animation_data

    armature_object = import_armature('ALIGN_TO_CHILDREN')
    assert not _has_animation_data(armature_object)
    armature_object.animation_data_create()
    armature_object.animation_data.action = bpy.data.actions.new('Action')
    assert _has_animation_data(armature_object)


def test_original_rotation_is_stored_for_every_bone():
    armature_object = import_armature('ALIGN_TO_CHILDREN')
    psk = read_psk_from_file(SHREK_PSK_FILEPATH)
    assert len(armature_object.data.bones) == len(psk.bones)
    for bone in armature_object.data.bones:
        assert Quaternion(tuple(bone.psk.original_rotation)).magnitude > 0.99


def test_rotating_a_bone_afterwards_keeps_the_export():
    # The original rotation is stored (rather than the difference to the bone's rotation), so it stays correct when the
    # bone is rotated by hand.
    psk = read_psk_from_file(SHREK_PSK_FILEPATH)
    armature_object = import_armature('ALIGN_TO_CHILDREN')
    bpy.ops.object.mode_set(mode='EDIT')
    for edit_bone in armature_object.data.edit_bones:
        edit_bone.roll += 0.7
    bpy.ops.object.mode_set(mode='OBJECT')
    bones = create_psx_bones([armature_object], export_space='WORLD').bones
    for expected, result in zip(psk.bones, bones):
        assert (to_vector(result.psx_bone.location) - to_vector(expected.location)).length < LOCATION_TOLERANCE
        assert quaternion_distance(to_quaternion(result.psx_bone.rotation), to_quaternion(expected.rotation)) < (
            ROTATION_TOLERANCE
        )


def test_bones_without_an_original_rotation_are_used_as_is():
    armature_object = import_armature('ALIGN_TO_CHILDREN')
    bpy.ops.object.mode_set(mode='EDIT')
    edit_bone = armature_object.data.edit_bones.new('New')
    edit_bone.head, edit_bone.tail = (0.0, 0.0, 0.0), (0.0, 1.0, 0.0)
    bpy.ops.object.mode_set(mode='OBJECT')
    bone = armature_object.data.bones['New']
    assert get_rotation_offset(bone).angle < 1e-6
    assert (get_psx_bone_matrix_local(bone).to_quaternion() - bone.matrix_local.to_quaternion()).magnitude < 1e-6

    # There is nothing to restore it to.
    _select_bones(armature_object, {'New'})
    assert bpy.ops.psk.reorient_bones(scope='SELECTED') == {'CANCELLED'}


def test_psa_import_warns_about_moved_bones():
    armature_object = import_armature('ALIGN_TO_CHILDREN')
    assert not any('moved' in warning for warning in import_sequences_and_get_warnings(armature_object))

    leaf_name = next(x.name for x in armature_object.data.bones if len(x.children) == 0)
    _move_head(armature_object, leaf_name, Vector((1.0, 2.0, 3.0)))
    warnings = import_sequences_and_get_warnings(armature_object)
    assert any('moved' in warning and leaf_name in warning for warning in warnings)

    # Restoring the position gets rid of the warning.
    _select_bones(armature_object, {leaf_name})
    assert bpy.ops.psk.reorient_bones(scope='SELECTED') == {'FINISHED'}
    assert not any('moved' in warning for warning in import_sequences_and_get_warnings(armature_object))


def _snapshot_actions(sequence_names: list[str]) -> dict[tuple[str, str, int], list[float]]:
    """The values of every F-curve key of the named actions."""
    snapshot = {}
    for sequence_name in sequence_names:
        action = bpy.data.actions[sequence_name]
        channelbags = [
            channelbag for layer in action.layers for strip in layer.strips for channelbag in strip.channelbags
        ]
        for fcurve in (fcurve for channelbag in channelbags for fcurve in channelbag.fcurves):
            snapshot[(sequence_name, fcurve.data_path, fcurve.array_index)] = [
                point.co[1] for point in fcurve.keyframe_points
            ]
    return snapshot


@pytest.mark.parametrize('orientation', ORIENTATIONS)
def test_psa_export_and_reimport_round_trip(orientation, tmp_path):
    # Import the PSK and its animations, export the animations, then import the exported PSA onto a fresh import of the
    # PSK. The two armatures must end up with the same animations (apart from float drift).
    armature_object = import_armature(orientation)
    assert bpy.ops.psa.import_all(filepath=SHREK_PSA_FILEPATH) == {'FINISHED'}
    with open(SHREK_PSA_FILEPATH, 'rb') as fp:
        psa_reader = PsaReader(fp)
        sequence_names = [x for x in psa_reader.sequences.keys()][:SEQUENCE_COUNT]
        psa = build_psa_from_actions(armature_object, psa_reader, sequence_names)
    expected = _snapshot_actions(sequence_names)
    assert len(expected) > 0

    exported_filepath = str(tmp_path / 'exported.psa')
    write_psa_to_file(psa, exported_filepath)

    bpy.ops.wm.read_homefile(app_template='')
    import_armature(orientation)
    assert bpy.ops.psa.import_all(filepath=exported_filepath) == {'FINISHED'}
    result = _snapshot_actions(sequence_names)

    assert expected.keys() <= result.keys()
    # The export contains every bone of the armature, including the ones that the source PSA doesn't animate. Those must
    # be left at their rest pose.
    for key in result.keys() - expected.keys():
        rest_value = 1.0 if key[1].endswith('rotation_quaternion') and key[2] == 0 else 0.0
        assert all(abs(value - rest_value) < ROTATION_TOLERANCE for value in result[key]), f'{key} is not at rest'

    worst_location, worst_rotation = 0.0, 0.0
    for key, expected_values in expected.items():
        values = result[key]
        assert len(values) == len(expected_values), f'{key} has a different number of keys'
        worst = max((abs(a - b) for a, b in zip(values, expected_values)), default=0.0)
        if 'location' in key[1]:
            worst_location = max(worst_location, worst)
        else:
            worst_rotation = max(worst_rotation, worst)
    # Only float drift is expected (measured: ~4e-5 for locations, which go up to ~50 units, and ~1e-6 for rotations).
    assert worst_location < 1e-3, f'locations differ by {worst_location}'
    assert worst_rotation < 1e-5, f'rotations differ by {worst_rotation}'
