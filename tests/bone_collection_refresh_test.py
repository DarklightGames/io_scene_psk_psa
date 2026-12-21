"""
Tests that the bone collection list is brought up to date when exporting. The list of a collection exporter is only
updated when its refresh button is pressed, so it can be out of date when an armature has been renamed or its bone
collections changed since.
"""

import bpy
import pytest
from psk_psa_py.psk.reader import read_psk_from_file

from io_scene_psk_psa.shared.helpers import populate_bone_collection_list

from .conftest import BROADSWORD_PSA_FILEPATH


def make_rig():
    """
    An armature with the bones Root > Mid > Leaf, where Root and Mid are in the bone collection 'Body' and Leaf is in
    'Detail', and a triangle bound to it. Both are in the collection 'Export'.
    """
    bpy.ops.wm.read_homefile(app_template='')
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj)
    collection = bpy.data.collections.new('Export')
    bpy.context.scene.collection.children.link(collection)

    armature_object = bpy.data.objects.new('Rig', bpy.data.armatures.new('Rig'))
    collection.objects.link(armature_object)
    bpy.context.view_layer.objects.active = armature_object
    bpy.ops.object.mode_set(mode='EDIT')
    edit_bones = armature_object.data.edit_bones
    parent = None
    for name, z in [('Root', 0), ('Mid', 1), ('Leaf', 2)]:
        edit_bone = edit_bones.new(name)
        edit_bone.head = (0, 0, z)
        edit_bone.tail = (0, 0, z + 1)
        edit_bone.parent = parent
        parent = edit_bone
    bpy.ops.object.mode_set(mode='OBJECT')
    armature_data = armature_object.data
    armature_data.collections.new('Body').assign(armature_data.bones['Root'])
    armature_data.collections['Body'].assign(armature_data.bones['Mid'])
    armature_data.collections.new('Detail').assign(armature_data.bones['Leaf'])

    mesh_data = bpy.data.meshes.new('Triangle')
    mesh_data.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
    mesh_object = bpy.data.objects.new('Triangle', mesh_data)
    collection.objects.link(mesh_object)
    mesh_object.parent = armature_object
    mesh_object.modifiers.new('Armature', 'ARMATURE').object = armature_object
    mesh_object.vertex_groups.new(name='Leaf').add([0, 1, 2], 1.0, 'REPLACE')
    bpy.context.view_layer.update()
    return collection, armature_object


def add_exporter(collection, file_handler: str, filepath: str):
    view_layer = bpy.context.view_layer
    view_layer.active_layer_collection = view_layer.layer_collection.children[collection.name]
    assert bpy.ops.collection.exporter_add(name=file_handler) == {'FINISHED'}
    exporter = collection.exporters[-1]
    exporter.filepath = filepath
    return exporter


def select_body_only(export_properties, armature_object):
    """Exports only the bone collection 'Body', like the list shows it after pressing its refresh button."""
    export_properties.bone_filter_mode = 'BONE_COLLECTIONS'
    populate_bone_collection_list(export_properties.bone_collection_list, [armature_object])
    for item in export_properties.bone_collection_list:
        item.is_selected = item.name == 'Body'


def export_psk_bone_names(exporter) -> list[str]:
    assert bpy.ops.collection.exporter_export() == {'FINISHED'}
    return [x.name.decode() for x in read_psk_from_file(exporter.filepath).bones]


def rename_armature_object(armature_object):
    armature_object.name = 'RenamedRig'


def rename_armature_object_and_data(armature_object):
    armature_object.name = 'RenamedRig'
    armature_object.data.name = 'RenamedRigData'


def move_detail_first(armature_object):
    armature_object.data.collections['Detail'].child_number = 0


def add_collection_first(armature_object):
    armature_object.data.collections.new('New').child_number = 0


@pytest.mark.parametrize(
    'change', [rename_armature_object, move_detail_first, add_collection_first], ids=lambda x: x.__name__
)
def test_psk_collection_exporter_with_an_out_of_date_bone_collection_list(change, tmp_path):
    collection, armature_object = make_rig()
    exporter = add_exporter(collection, 'PSK_FH_import', str(tmp_path / 'out.psk'))
    select_body_only(exporter.export_properties, armature_object)
    assert export_psk_bone_names(exporter) == ['Root', 'Mid']

    change(armature_object)

    assert export_psk_bone_names(exporter) == ['Root', 'Mid']


def test_selection_is_lost_when_the_armature_object_and_data_are_renamed(tmp_path):
    """Nothing is left to match the selection by, so nothing is selected; it does not fall back to every bone."""
    collection, armature_object = make_rig()
    exporter = add_exporter(collection, 'PSK_FH_import', str(tmp_path / 'out.psk'))
    select_body_only(exporter.export_properties, armature_object)

    rename_armature_object_and_data(armature_object)

    # With no bones to export, the PSK gets a placeholder root bone.
    assert export_psk_bone_names(exporter) == ['ROOT']


def test_nothing_selected_stays_nothing_selected(tmp_path):
    collection, armature_object = make_rig()
    exporter = add_exporter(collection, 'PSK_FH_import', str(tmp_path / 'out.psk'))
    select_body_only(exporter.export_properties, armature_object)
    for item in exporter.export_properties.bone_collection_list:
        item.is_selected = False

    assert export_psk_bone_names(exporter) == ['ROOT']


def test_psk_export_operator_with_an_out_of_date_bone_collection_list(tmp_path):
    _, armature_object = make_rig()
    pg = bpy.context.scene.psk_export
    select_body_only(pg, armature_object)
    for obj in bpy.data.objects:
        obj.select_set(obj.type == 'MESH')

    rename_armature_object(armature_object)

    filepath = str(tmp_path / 'out.psk')
    assert bpy.ops.psk.export(filepath=filepath) == {'FINISHED'}
    assert [x.name.decode() for x in read_psk_from_file(filepath).bones] == ['Root', 'Mid']


def test_psa_collection_exporter_with_an_out_of_date_bone_collection_list(tmp_path, broadsword_armature):
    from psk_psa_py.psa.reader import PsaReader

    from io_scene_psk_psa.psa.export.operators import update_actions_and_timeline_markers

    armature_object = broadsword_armature
    armature_object.animation_data_create()
    assert bpy.ops.psa.import_all(filepath=BROADSWORD_PSA_FILEPATH) == {'FINISHED'}
    armature_data = armature_object.data
    # The first two bones (the root and its child) are the only ones in the bone collection 'Body'.
    body = armature_data.collections.new('Body')
    body.assign(armature_data.bones[0])
    body.assign(armature_data.bones[1])
    armature_data.collections.new('Rest')
    for bone in list(armature_data.bones)[2:]:
        armature_data.collections['Rest'].assign(bone)
    expected_bone_names = [armature_data.bones[0].name, armature_data.bones[1].name]

    collection = bpy.data.collections.new('Export')
    bpy.context.scene.collection.children.link(collection)
    for obj in [armature_object, *armature_object.children]:
        for user_collection in list(obj.users_collection):
            user_collection.objects.unlink(obj)
        collection.objects.link(obj)
    exporter = add_exporter(collection, 'PSA_FH_file_handler', str(tmp_path / 'out.psa'))
    export_properties = exporter.export_properties
    update_actions_and_timeline_markers(bpy.context, [armature_object], export_properties)
    for item in export_properties.action_list:
        item.is_selected = item.name == 'BroadSword_Drop'
    select_body_only(export_properties, armature_object)

    rename_armature_object(armature_object)

    assert bpy.ops.collection.exporter_export() == {'FINISHED'}
    with PsaReader.from_path(exporter.filepath) as reader:
        assert [x.name.decode() for x in reader.bones] == expected_bone_names
