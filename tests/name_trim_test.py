import tempfile
from pathlib import Path

import bpy
import pytest
from psk_psa_py.psk.reader import read_psk_from_file

from io_scene_psk_psa.shared.helpers import encode_psx_name, get_psx_names, raise_if_duplicate_names, trim_name


@pytest.fixture(autouse=True)
def run_before_and_after_tests():
    bpy.ops.wm.read_homefile(app_template='')
    yield


def test_trim_name():
    assert trim_name('  Spine \t', True) == 'Spine'
    assert trim_name('  Spine ', False) == '  Spine '


def test_get_psx_names_trims_whitespace():
    raw_names = [encode_psx_name(x) for x in ('Root', 'Spine ', ' Head')]
    assert get_psx_names(raw_names, True, 'bone') == ['Root', 'Spine', 'Head']
    assert get_psx_names(raw_names, False, 'bone') == ['Root', 'Spine ', ' Head']


def test_get_psx_names_rejects_names_that_only_clash_after_trimming():
    raw_names = [encode_psx_name(x) for x in ('Spine', 'Spine ')]
    with pytest.raises(RuntimeError, match='Trim Whitespace'):
        get_psx_names(raw_names, True, 'bone')
    assert get_psx_names(raw_names, False, 'bone') == ['Spine', 'Spine ']


def test_get_psx_names_allows_names_that_were_already_identical():
    # Trimming is not what caused the clash, so it should not be blamed for it.
    raw_names = [encode_psx_name('Spine ')] * 2
    assert get_psx_names(raw_names, True, 'bone') == ['Spine', 'Spine']


def test_raise_if_duplicate_names():
    raise_if_duplicate_names(['A', 'B'], 'sequence', False)
    with pytest.raises(RuntimeError, match='Found duplicate sequence names: "A"'):
        raise_if_duplicate_names(['A', 'B', 'A'], 'sequence', False)


def create_armature_and_mesh(bone_names: list[str]):
    """Creates a chain of bones with the given names, and a triangle mesh weighted to the armature."""
    armature_data = bpy.data.armatures.new('Armature')
    armature_object = bpy.data.objects.new('Armature', armature_data)
    bpy.context.scene.collection.objects.link(armature_object)
    bpy.context.view_layer.objects.active = armature_object
    bpy.ops.object.mode_set(mode='EDIT')
    parent = None
    for index, bone_name in enumerate(bone_names):
        edit_bone = armature_data.edit_bones.new(bone_name)
        edit_bone.head = (0.0, 0.0, float(index))
        edit_bone.tail = (0.0, 0.0, float(index) + 1.0)
        edit_bone.parent = parent
        parent = edit_bone
    bpy.ops.object.mode_set(mode='OBJECT')

    mesh_data = bpy.data.meshes.new('Mesh')
    mesh_data.from_pydata([(0, 0, 0), (1, 0, 0), (0, 0, 1)], [], [(0, 1, 2)])
    mesh_object = bpy.data.objects.new('Mesh', mesh_data)
    bpy.context.scene.collection.objects.link(mesh_object)
    mesh_object.parent = armature_object
    modifier = mesh_object.modifiers.new('Armature', 'ARMATURE')
    modifier.object = armature_object

    bpy.ops.object.select_all(action='DESELECT')
    armature_object.select_set(True)
    mesh_object.select_set(True)
    bpy.context.view_layer.objects.active = mesh_object


def export_psk(should_trim_name_whitespace: bool, name: str):
    bpy.context.scene.psk_export.should_trim_name_whitespace = should_trim_name_whitespace
    filepath = Path(tempfile.gettempdir()) / f'{name}.psk'
    assert bpy.ops.psk.export(filepath=str(filepath)) == {'FINISHED'}
    return filepath


def test_psk_export_trims_bone_names():
    create_armature_and_mesh(['Root', 'Spine '])
    psk = read_psk_from_file(str(export_psk(True, 'trim_export_on')))
    assert [x.name for x in psk.bones] == [b'Root', b'Spine']


def test_psk_export_keeps_bone_names_when_not_trimming():
    create_armature_and_mesh(['Root', 'Spine '])
    psk = read_psk_from_file(str(export_psk(False, 'trim_export_off')))
    assert [x.name for x in psk.bones] == [b'Root', b'Spine ']


def test_psk_export_reports_bone_names_that_clash_after_trimming():
    create_armature_and_mesh(['Spine', 'Spine '])
    with pytest.raises(RuntimeError, match='Trim Whitespace'):
        export_psk(True, 'trim_export_clash')
    # The same bones are fine when whitespace is left alone.
    psk = read_psk_from_file(str(export_psk(False, 'trim_export_clash_off')))
    assert [x.name for x in psk.bones] == [b'Spine', b'Spine ']


def test_psk_import_trims_bone_names():
    create_armature_and_mesh(['Root', 'Spine '])
    filepath = export_psk(False, 'trim_import')

    assert bpy.ops.psk.import_file(filepath=str(filepath), components='ALL', should_trim_name_whitespace=True) == {
        'FINISHED'
    }
    imported = bpy.data.objects['trim_import']
    assert sorted(x.name for x in imported.data.bones) == ['Root', 'Spine']


def test_psk_import_keeps_bone_names_when_not_trimming():
    create_armature_and_mesh(['Root', 'Spine '])
    filepath = export_psk(False, 'trim_import_off')

    assert bpy.ops.psk.import_file(filepath=str(filepath), components='ALL', should_trim_name_whitespace=False) == {
        'FINISHED'
    }
    imported = bpy.data.objects['trim_import_off']
    assert sorted(x.name for x in imported.data.bones) == ['Root', 'Spine ']


def test_psa_import_bone_matching():
    from io_scene_psk_psa.psa.importer import BoneMapping, _get_armature_bone_index_for_psa_bone

    armature_bone_names = ['Root', 'Spine ', 'Head']

    def match(psa_bone_name: str, is_case_sensitive: bool, should_trim: bool):
        return _get_armature_bone_index_for_psa_bone(
            psa_bone_name, armature_bone_names, BoneMapping(is_case_sensitive=is_case_sensitive), should_trim
        )

    # Whitespace is ignored on both sides when trimming.
    assert match('Spine', False, True) == 1
    assert match(' Head ', False, True) == 2
    # Otherwise the names must match exactly.
    assert match('Spine', False, False) is None
    assert match('Spine ', False, False) == 1
    # Case sensitivity is independent of trimming.
    assert match('head', False, True) == 2
    assert match('head', True, True) is None
    # Characters that are special in regular expressions are matched literally.
    assert _get_armature_bone_index_for_psa_bone('Arm.L', ['ArmXL'], BoneMapping(), True) is None
