import tempfile
from pathlib import Path

import bpy
import pytest
from psk_psa_py.psa.data import Psa
from psk_psa_py.psa.writer import write_psa_to_file
from psk_psa_py.shared.data import PsxBone, Quaternion, Vector3

from io_scene_psk_psa.shared.helpers import encode_psx_name


@pytest.fixture(autouse=True)
def run_before_and_after_tests():
    bpy.ops.wm.read_homefile(app_template='')
    yield


def create_armature(bone_names: list[str]):
    armature_data = bpy.data.armatures.new('Armature')
    armature_object = bpy.data.objects.new('Armature', armature_data)
    bpy.context.scene.collection.objects.link(armature_object)
    bpy.context.view_layer.objects.active = armature_object
    armature_object.select_set(True)
    bpy.ops.object.mode_set(mode='EDIT')
    parent = None
    for index, bone_name in enumerate(bone_names):
        edit_bone = armature_data.edit_bones.new(bone_name)
        edit_bone.head = (0.0, 0.0, float(index))
        edit_bone.tail = (0.0, 0.0, float(index) + 1.0)
        edit_bone.parent = parent
        parent = edit_bone
    bpy.ops.object.mode_set(mode='OBJECT')
    return armature_object


def create_mesh(armature_object):
    mesh_data = bpy.data.meshes.new('Mesh')
    mesh_data.from_pydata([(0, 0, 0), (1, 0, 0), (0, 0, 1)], [], [(0, 1, 2)])
    mesh_object = bpy.data.objects.new('Mesh', mesh_data)
    bpy.context.scene.collection.objects.link(mesh_object)
    mesh_object.parent = armature_object
    mesh_object.modifiers.new('Armature', 'ARMATURE').object = armature_object
    return mesh_object


def write_psa_with_sequences(path: Path, sequence_names: list[str]):
    psa = Psa()
    bone = PsxBone()
    bone.name = encode_psx_name('Root')
    bone.parent_index = -1
    psa.bones.append(bone)

    for index, sequence_name in enumerate(sequence_names):
        sequence = Psa.Sequence()
        sequence.name = encode_psx_name(sequence_name)
        sequence.bone_count = 1
        sequence.fps = 30.0
        sequence.frame_start_index = index
        sequence.frame_count = 1
        psa.sequences[sequence_name] = sequence

        key = Psa.Key()
        key.location = Vector3(0.0, 0.0, 0.0)
        key.rotation = Quaternion(0.0, 0.0, 0.0, 1.0)
        key.time = 1.0
        psa.keys.append(key)

    write_psa_to_file(psa, str(path))


def test_psk_import_reports_name_clashes_as_an_error():
    armature_object = create_armature(['Spine', 'Spine '])
    mesh_object = create_mesh(armature_object)
    bpy.ops.object.select_all(action='DESELECT')
    armature_object.select_set(True)
    mesh_object.select_set(True)
    bpy.context.view_layer.objects.active = mesh_object
    bpy.context.scene.psk_export.should_trim_name_whitespace = False
    filepath = Path(tempfile.gettempdir()) / 'import_error_reporting.psk'
    assert bpy.ops.psk.export(filepath=str(filepath)) == {'FINISHED'}

    with pytest.raises(RuntimeError, match='Failed to import'):
        bpy.ops.psk.import_file(filepath=str(filepath), components='ALL', should_trim_name_whitespace=True)

    # The same file imports fine when the names are left alone.
    assert bpy.ops.psk.import_file(filepath=str(filepath), components='ALL', should_trim_name_whitespace=False) == {
        'FINISHED'
    }


def test_psa_import_reports_name_clashes_as_an_error():
    create_armature(['Root'])
    filepath = Path(tempfile.gettempdir()) / 'import_error_reporting.psa'
    write_psa_with_sequences(filepath, ['Walk', 'Walk '])

    with pytest.raises(RuntimeError, match='Failed to import'):
        bpy.ops.psa.import_all(filepath=str(filepath), should_trim_name_whitespace=True)

    assert bpy.ops.psa.import_all(filepath=str(filepath), should_trim_name_whitespace=False) == {'FINISHED'}
