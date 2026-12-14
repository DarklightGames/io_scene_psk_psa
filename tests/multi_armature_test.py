import tempfile
from pathlib import Path

import bpy
import pytest
from psk_psa_py.psk.reader import read_psk_from_file

from io_scene_psk_psa.shared.helpers import PsxBoneCollection, create_psx_bones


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
    return armature_object


def create_mesh(name: str, armature_object):
    mesh_data = bpy.data.meshes.new(name)
    mesh_data.from_pydata([(0, 0, 0), (1, 0, 0), (0, 0, 1)], [], [(0, 1, 2)])
    mesh_object = bpy.data.objects.new(name, mesh_data)
    bpy.context.scene.collection.objects.link(mesh_object)
    mesh_object.parent = armature_object
    modifier = mesh_object.modifiers.new('Armature', 'ARMATURE')
    modifier.object = armature_object
    return mesh_object


def test_multiple_root_armatures_are_rejected():
    armature_a = create_armature('A', 'BoneA')
    armature_b = create_armature('B', 'BoneB')

    with pytest.raises(RuntimeError, match='Multiple root armature objects'):
        create_psx_bones([armature_a, armature_b])


def test_armatures_without_exported_bones_do_not_need_a_hierarchy():
    armature_a = create_armature('A', 'BoneA')
    armature_b = create_armature('B', 'BoneB')

    # Only the unassigned bones of armature A are exported, so armature B contributes nothing.
    result = create_psx_bones(
        [armature_a, armature_b],
        bone_filter_mode='BONE_COLLECTIONS',
        bone_collection_indices=[PsxBoneCollection('A', 'A', -1)],
    )

    assert [x.psx_bone.name for x in result.bones] == [b'BoneA']
    assert set(result.armature_object_root_bone_indices) == {armature_a}


def test_psk_export_mesh_weighted_to_armature_without_exported_bones():
    armature_a = create_armature('A', 'BoneA')
    armature_b = create_armature('B', 'BoneB')
    mesh_a = create_mesh('MeshA', armature_a)
    mesh_b = create_mesh('MeshB', armature_b)

    bpy.ops.object.select_all(action='DESELECT')
    for obj in (armature_a, armature_b, mesh_a, mesh_b):
        obj.select_set(True)
    bpy.context.view_layer.objects.active = mesh_a

    pg = bpy.context.scene.psk_export
    pg.bone_filter_mode = 'BONE_COLLECTIONS'
    pg.bone_collection_list.clear()
    item = pg.bone_collection_list.add()
    item.armature_object_name = 'A'
    item.armature_data_name = 'A'
    item.index = -1
    item.is_selected = True

    filepath = Path(tempfile.gettempdir()) / 'multi_armature.psk'
    with pytest.raises(RuntimeError, match='none of its bones are being exported'):
        bpy.ops.psk.export(filepath=str(filepath))

    # Exporting only the meshes that belong to the armature with exported bones works.
    mesh_b.select_set(False)
    armature_b.select_set(False)
    assert bpy.ops.psk.export(filepath=str(filepath)) == {'FINISHED'}
    psk = read_psk_from_file(str(filepath))
    assert [x.name for x in psk.bones] == [b'BoneA']
