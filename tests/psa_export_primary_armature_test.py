import bpy
import pytest

from io_scene_psk_psa.psa.builder import build_psa
from io_scene_psk_psa.psa.export.operators import (
    create_psa_export_options,
    get_primary_armature,
    reload_sequences,
    update_actions_and_timeline_markers,
)


@pytest.fixture(autouse=True)
def run_before_and_after_tests():
    bpy.ops.wm.read_homefile(app_template='')
    yield


def create_armature(name: str, bone_name: str):
    armature_data = bpy.data.armatures.new(name)
    armature_object = bpy.data.objects.new(name, armature_data)
    bpy.context.scene.collection.objects.link(armature_object)
    bpy.context.view_layer.objects.active = armature_object
    bpy.ops.object.mode_set(mode='EDIT')
    edit_bone = armature_data.edit_bones.new(bone_name)
    edit_bone.head = (0.0, 0.0, 0.0)
    edit_bone.tail = (0.0, 0.0, 1.0)
    bpy.ops.object.mode_set(mode='OBJECT')
    armature_object.animation_data_create()
    return armature_object


def animate(armature_object, bone_name: str, action_name: str):
    """Gives the armature an action that moves the bone from frame 1 to frame 5."""
    pose_bone = armature_object.pose.bones[bone_name]
    pose_bone.location = (0.0, 0.0, 0.0)
    pose_bone.keyframe_insert('location', frame=1)
    pose_bone.location = (1.0, 0.0, 0.0)
    pose_bone.keyframe_insert('location', frame=5)
    armature_object.animation_data.action.name = action_name
    armature_object.animation_data.action = None


def create_armature_hierarchy():
    """
    Creates armature A with the bone `RootA` and armature B (parented to `RootA`, and offset from it) with the bone
    `RootB`. Returns both objects. Only armature A is animated.
    """
    armature_a = create_armature('A', 'RootA')
    armature_b = create_armature('B', 'RootB')
    armature_b.parent = armature_a
    armature_b.parent_type = 'BONE'
    armature_b.parent_bone = 'RootA'
    armature_b.location = (3.0, 4.0, 5.0)
    animate(armature_a, 'RootA', 'Walk')
    bpy.context.view_layer.update()
    return armature_a, armature_b


def select_walk_sequence(pg):
    assert len(pg.action_list) > 0
    for item in pg.action_list:
        item.is_selected = item.action_name == 'Walk'


def test_primary_armature_defaults_to_first_armature():
    armature_a, armature_b = create_armature_hierarchy()
    pg = bpy.context.scene.psa_export

    update_actions_and_timeline_markers(bpy.context, [armature_a, armature_b], pg)

    assert [x.name for x in pg.primary_armature_list] == ['A', 'B']
    assert pg.primary_armature_name == 'A'
    assert get_primary_armature(pg, [armature_a, armature_b]) == armature_a


def test_primary_armature_falls_back_when_it_is_no_longer_available():
    armature_a, armature_b = create_armature_hierarchy()
    pg = bpy.context.scene.psa_export
    update_actions_and_timeline_markers(bpy.context, [armature_a, armature_b], pg)
    pg.primary_armature_name = 'B'
    assert pg.primary_armature_name == 'B'

    update_actions_and_timeline_markers(bpy.context, [armature_a], pg)

    assert pg.primary_armature_name == 'A'


def test_primary_armature_must_be_one_of_the_exported_armatures():
    armature_a, armature_b = create_armature_hierarchy()
    pg = bpy.context.scene.psa_export
    update_actions_and_timeline_markers(bpy.context, [armature_a, armature_b], pg)
    pg.primary_armature_name = 'B'

    with pytest.raises(RuntimeError, match='not one of the armatures being exported'):
        get_primary_armature(pg, [armature_a])


def test_changing_primary_armature_keeps_selected_sequences():
    armature_a, armature_b = create_armature_hierarchy()
    pg = bpy.context.scene.psa_export
    update_actions_and_timeline_markers(bpy.context, [armature_a, armature_b], pg)
    select_walk_sequence(pg)

    # B has no markers or actions of its own, but the action applies to the hierarchy, so it stays listed.
    pg.primary_armature_name = 'B'

    assert any(x.is_selected and x.action_name == 'Walk' for x in pg.action_list)

    reload_sequences(bpy.context, [armature_a, armature_b], pg)
    assert any(x.is_selected and x.action_name == 'Walk' for x in pg.action_list)


def build_psa_for_primary_armature(primary_armature_name: str, export_space: str):
    armature_a = bpy.data.objects['A']
    armature_b = bpy.data.objects['B']
    pg = bpy.context.scene.psa_export
    update_actions_and_timeline_markers(bpy.context, [armature_a, armature_b], pg)
    pg.primary_armature_name = primary_armature_name
    pg.sequence_source = 'ACTIONS'
    pg.export_space = export_space
    select_walk_sequence(pg)
    options = create_psa_export_options(bpy.context, [armature_a, armature_b], pg)
    assert options.primary_armature_object == bpy.data.objects[primary_armature_name]
    return build_psa(bpy.context, options)


def test_psa_export_armature_space_is_relative_to_primary_armature():
    create_armature_hierarchy()

    psa_a = build_psa_for_primary_armature('A', 'ARMATURE')
    psa_b = build_psa_for_primary_armature('B', 'ARMATURE')

    # The bones are the same, but the root bone is expressed in the object space of the primary armature.
    assert [x.name for x in psa_a.bones] == [x.name for x in psa_b.bones] == [b'RootA', b'RootB']
    location_a = tuple(psa_a.bones[0].location)
    location_b = tuple(psa_b.bones[0].location)
    assert location_a != pytest.approx(location_b)

    # Relative to its own object space, the root bone of A is at the origin.
    assert location_a == pytest.approx((0.0, 0.0, 0.0), abs=1e-4)

    # Relative to B, the root bone of A is displaced by the inverse of B's world transform.
    armature_a, armature_b = bpy.data.objects['A'], bpy.data.objects['B']
    expected = (
        armature_b.matrix_world.inverted() @ armature_a.matrix_world @ armature_a.data.bones['RootA'].matrix_local
    ).to_translation()
    assert sorted(abs(x) for x in location_b) == pytest.approx(sorted(abs(x) for x in expected), abs=1e-4)


def test_psa_export_world_space_does_not_depend_on_primary_armature():
    create_armature_hierarchy()

    psa_a = build_psa_for_primary_armature('A', 'WORLD')
    psa_b = build_psa_for_primary_armature('B', 'WORLD')

    assert tuple(psa_a.bones[0].location) == pytest.approx(tuple(psa_b.bones[0].location))
