import bpy
import pytest

from io_scene_psk_psa.shared.helpers import populate_bone_collection_list


@pytest.fixture(autouse=True)
def run_before_and_after_tests():
    bpy.ops.wm.read_homefile(app_template='')
    yield


def create_armature(name: str, collection_names: list[str], shared_data_name: str | None = None):
    armature_data = bpy.data.armatures.new(shared_data_name or name)
    armature_object = bpy.data.objects.new(name, armature_data)
    bpy.context.scene.collection.objects.link(armature_object)
    bpy.context.view_layer.objects.active = armature_object
    bpy.ops.object.mode_set(mode='EDIT')
    edit_bone = armature_data.edit_bones.new('Bone')
    edit_bone.head = (0.0, 0.0, 0.0)
    edit_bone.tail = (0.0, 0.0, 1.0)
    bpy.ops.object.mode_set(mode='OBJECT')
    for collection_name in collection_names:
        collection = armature_data.collections.new(collection_name)
        collection.assign(armature_data.bones['Bone'])
    return armature_object


def get_selection(bone_collection_list) -> dict[tuple[str, str], bool]:
    return {(x.armature_object_name, x.name): x.is_selected for x in bone_collection_list}


def set_selected(bone_collection_list, armature_object_name: str, name: str, is_selected: bool):
    for item in bone_collection_list:
        if item.armature_object_name == armature_object_name and item.name == name:
            item.is_selected = is_selected
            return
    assert False, f'Bone collection "{name}" not found for "{armature_object_name}".'


def test_everything_is_selected_by_default():
    armature_a = create_armature('A', ['Shared', 'OnlyA'])
    bone_collection_list = bpy.context.scene.psk_export.bone_collection_list

    populate_bone_collection_list(bone_collection_list, [armature_a])

    assert all(x.is_selected for x in bone_collection_list)


def test_selection_is_tracked_per_armature():
    armature_a = create_armature('A', ['Shared', 'OnlyA'])
    armature_b = create_armature('B', ['Shared'])
    bone_collection_list = bpy.context.scene.psk_export.bone_collection_list
    populate_bone_collection_list(bone_collection_list, [armature_a, armature_b])

    # Deselect the collection in A that has the same name as one in B.
    set_selected(bone_collection_list, 'A', 'Shared', False)
    populate_bone_collection_list(bone_collection_list, [armature_a, armature_b])

    selection = get_selection(bone_collection_list)
    assert selection[('A', 'Shared')] is False
    assert selection[('B', 'Shared')] is True
    assert selection[('A', 'OnlyA')] is True


def test_selection_is_preserved_when_the_primary_key_changes():
    armature_a = create_armature('A', ['Shared', 'OnlyA'])
    armature_b = create_armature('B', ['Shared'])
    bone_collection_list = bpy.context.scene.psk_export.bone_collection_list
    populate_bone_collection_list(bone_collection_list, [armature_a, armature_b], 'OBJECT')
    set_selected(bone_collection_list, 'A', 'OnlyA', False)

    populate_bone_collection_list(bone_collection_list, [armature_a, armature_b], 'DATA')
    assert get_selection(bone_collection_list)[('A', 'OnlyA')] is False

    populate_bone_collection_list(bone_collection_list, [armature_a, armature_b], 'OBJECT')
    selection = get_selection(bone_collection_list)
    assert selection[('A', 'OnlyA')] is False
    assert selection[('A', 'Shared')] is True


def test_new_armatures_start_out_unselected():
    armature_a = create_armature('A', ['Shared'])
    bone_collection_list = bpy.context.scene.psk_export.bone_collection_list
    populate_bone_collection_list(bone_collection_list, [armature_a])

    armature_b = create_armature('B', ['Shared'])
    populate_bone_collection_list(bone_collection_list, [armature_a, armature_b])

    selection = get_selection(bone_collection_list)
    assert selection[('A', 'Shared')] is True
    assert selection[('B', 'Shared')] is False


def test_unassigned_collection_selection_is_preserved():
    # A bone that is not in any collection puts the armature in the "unassigned" collection.
    armature_a = create_armature('A', ['Shared'])
    bpy.context.view_layer.objects.active = armature_a
    bpy.ops.object.mode_set(mode='EDIT')
    edit_bone = armature_a.data.edit_bones.new('Loose')
    edit_bone.head = (1.0, 0.0, 0.0)
    edit_bone.tail = (1.0, 0.0, 1.0)
    bpy.ops.object.mode_set(mode='OBJECT')
    bone_collection_list = bpy.context.scene.psk_export.bone_collection_list
    populate_bone_collection_list(bone_collection_list, [armature_a])
    unassigned = [x for x in bone_collection_list if x.index == -1]
    assert len(unassigned) == 1
    unassigned[0].is_selected = False

    populate_bone_collection_list(bone_collection_list, [armature_a])

    selection = {x.index: x.is_selected for x in bone_collection_list}
    assert selection[-1] is False
    assert selection[0] is True
