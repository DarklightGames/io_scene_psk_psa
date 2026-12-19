"""
Tests that each PSA sequence starts from the state the scene was in before the export, and that the scene is left as it
was found.

Assigning an action only sets the properties that the action animates. Without putting the others back, a property
that one action animates and another does not would keep the value that the previous sequence left it with.
"""

import bpy
import pytest
from psk_psa_py.psa.data import Psa

from io_scene_psk_psa.psa import builder
from io_scene_psk_psa.psa.builder import PsaBuildOptions, PsaBuildSequence, build_psa


@pytest.fixture
def rig():
    """
    An armature with the bones Root > Moved > Driven. Driven's location is driven by the custom property 'Height' of
    Moved, which only the action 'Raise' animates. 'Raise' also moves Moved; 'Wave' only rotates Root.
    """
    bpy.ops.wm.read_homefile(app_template='')
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj)
    armature_object = bpy.data.objects.new('Rig', bpy.data.armatures.new('Rig'))
    bpy.context.scene.collection.objects.link(armature_object)
    bpy.context.view_layer.objects.active = armature_object
    bpy.ops.object.mode_set(mode='EDIT')
    parent = None
    for name, z in [('Root', 0), ('Moved', 1), ('Driven', 2)]:
        edit_bone = armature_object.data.edit_bones.new(name)
        edit_bone.head = (0, 0, z)
        edit_bone.tail = (0, 0, z + 1)
        edit_bone.parent = parent
        parent = edit_bone
    bpy.ops.object.mode_set(mode='OBJECT')
    pose_bones = armature_object.pose.bones
    for pose_bone in pose_bones:
        pose_bone.rotation_mode = 'QUATERNION'
    pose_bones['Moved']['Height'] = 0.0

    driver = pose_bones['Driven'].driver_add('location', 0).driver
    driver.type = 'SUM'
    variable = driver.variables.new()
    variable.targets[0].id = armature_object
    variable.targets[0].data_path = 'pose.bones["Moved"]["Height"]'

    animation_data = armature_object.animation_data_create()

    animation_data.action = bpy.data.actions.new('Raise')
    pose_bones['Moved'].location = (0.0, 0.0, 0.0)
    pose_bones['Moved']['Height'] = 3.0
    pose_bones['Moved'].location.x = 2.0
    for frame in (1, 2):
        pose_bones['Moved'].keyframe_insert('location', index=0, frame=frame)
        pose_bones['Moved'].keyframe_insert('["Height"]', frame=frame)

    animation_data.action = bpy.data.actions.new('Wave')
    pose_bones['Root'].rotation_quaternion = (0.0, 0.0, 0.0, 1.0)
    for frame in (1, 2):
        pose_bones['Root'].keyframe_insert('rotation_quaternion', frame=frame)

    # The state before the export: no action, and the pose and property at rest.
    animation_data.action = None
    pose_bones['Moved'].location = (0.0, 0.0, 0.0)
    pose_bones['Moved']['Height'] = 0.0
    pose_bones['Root'].rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
    bpy.context.view_layer.update()

    return armature_object


def export(armature_object, action_names: list[str]) -> Psa:
    options = PsaBuildOptions()
    options.armature_objects = [armature_object]
    options.animation_data = armature_object.animation_data
    for action_name in action_names:
        sequence = PsaBuildSequence(armature_object, armature_object.animation_data)
        sequence.name = action_name
        sequence.nla_state.action = bpy.data.actions[action_name]
        sequence.nla_state.frame_start = 1
        sequence.nla_state.frame_end = 2
        options.sequences.append(sequence)
    return build_psa(bpy.context, options)


def get_locations(psa: Psa, sequence_name: str, bone_name: str) -> list[tuple[float, float, float]]:
    bone_index = [x.name.decode() for x in psa.bones].index(bone_name)
    sequence = psa.sequences[sequence_name]
    bone_count = len(psa.bones)
    keys = psa.keys[
        sequence.frame_start_index * bone_count : (sequence.frame_start_index + sequence.frame_count) * bone_count
    ]
    return [
        tuple(round(v, 4) for v in (k.location.x, k.location.y, k.location.z)) for k in keys[bone_index::bone_count]
    ]


def test_the_rig_works(rig):
    """The driver follows the property, and the actions animate what they are meant to."""
    rig.animation_data.action = bpy.data.actions['Raise']
    bpy.context.scene.frame_set(1)
    assert rig.pose.bones['Moved']['Height'] == pytest.approx(3.0)
    assert rig.pose.bones['Driven'].location.x == pytest.approx(3.0)
    assert rig.pose.bones['Moved'].location.x == pytest.approx(2.0)


@pytest.mark.parametrize('action_names', [['Raise', 'Wave'], ['Wave', 'Raise']], ids=['raise_first', 'wave_first'])
def test_sequences_do_not_depend_on_the_ones_exported_before_them(rig, action_names):
    psa = export(rig, action_names)
    alone = {name: export(rig, [name]) for name in action_names}

    for name in action_names:
        for bone_name in ['Moved', 'Driven']:
            assert get_locations(psa, name, bone_name) == get_locations(alone[name], name, bone_name)
    # 'Wave' does not animate the property or the location of Moved, so they keep their values from before the export.
    assert get_locations(psa, 'Wave', 'Moved')[0][0] == pytest.approx(0.0)
    assert get_locations(psa, 'Wave', 'Driven')[0][0] == pytest.approx(0.0)


def test_unanimated_properties_keep_the_values_they_had_before_the_export(rig):
    rig.pose.bones['Moved']['Height'] = 1.5
    bpy.context.view_layer.update()

    psa = export(rig, ['Raise', 'Wave'])

    assert get_locations(psa, 'Wave', 'Driven')[0][0] == pytest.approx(1.5)


def get_state(armature_object):
    pose_bones = armature_object.pose.bones
    return (
        armature_object.animation_data.action,
        bpy.context.scene.frame_current,
        pose_bones['Moved']['Height'],
        tuple(pose_bones['Moved'].location),
        tuple(pose_bones['Root'].rotation_quaternion),
    )


def test_the_scene_is_left_as_it_was(rig):
    rig.animation_data.action = bpy.data.actions['Wave']
    bpy.context.scene.frame_set(7)
    rig.pose.bones['Moved']['Height'] = 1.5
    before = get_state(rig)

    export(rig, ['Raise', 'Wave'])

    assert get_state(rig) == before


def test_the_scene_is_left_as_it_was_when_the_export_fails(rig, monkeypatch):
    before = get_state(rig)
    calls = []

    def fail_in_the_second_sequence(*args, **kwargs):
        calls.append(None)
        if len(calls) > 2 * len(rig.pose.bones):
            raise RuntimeError('Failed')
        return original(*args, **kwargs)

    original = builder._get_pose_bone_location_and_rotation
    monkeypatch.setattr(builder, '_get_pose_bone_location_and_rotation', fail_in_the_second_sequence)

    with pytest.raises(RuntimeError, match='Failed'):
        export(rig, ['Raise', 'Wave'])

    assert len(calls) > 2 * len(rig.pose.bones)
    assert get_state(rig) == before
