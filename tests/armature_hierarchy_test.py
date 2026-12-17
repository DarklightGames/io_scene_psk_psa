"""
Tests the export of armatures that are parented to bones of other armatures, with transforms on the armature objects.

The tests check invariants rather than known values:
- A PSK that is exported and imported again has its bones where they were (in the export space).
- A PSA exported from the rest pose has the same bone transforms as the PSK's bind pose.
- The world-space pose of each bone, rebuilt from the PSA keys, is the pose of the bone in Blender.

The parent armature has bones P_Root > P_Arm, and the child armature has bones C_Root > C_Tip. The child armature is
parented to P_Arm. Each armature has a mesh bound to it.
"""

import math

import bpy
import pytest
from bpy.types import Object
from mathutils import Euler, Matrix, Quaternion, Vector
from psk_psa_py.psa.writer import write_psa_to_file
from psk_psa_py.psk.writer import write_psk_to_path

from io_scene_psk_psa.psa.builder import PsaBuildOptions, PsaBuildSequence, build_psa
from io_scene_psk_psa.psk.builder import PskBuildOptions, build_psk
from io_scene_psk_psa.shared.bone_orientation import get_psx_pose_matrix, get_rotation_offset, is_identity_rotation
from io_scene_psk_psa.shared.dfs import dfs_view_layer_objects
from io_scene_psk_psa.shared.helpers import (
    PsxBoneCollection,
    _get_psk_input_objects,
    create_psx_bones,
    get_coordinate_system_transform,
)

LOCATION_TOLERANCE = 1e-3
# Passed explicitly, because operators remember their last-used properties.
PSA_IMPORT_PROPERTIES = {
    'should_use_config_file': False,
    'should_overwrite': False,
    'should_use_action_name_prefix': False,
    'should_write_keyframes': True,
    'should_convert_to_samples': False,
    'fps_source': 'SEQUENCE',
    'translation_scale': 1.0,
}
ANGLE_TOLERANCE = 1e-2  # Degrees.

BONE_NAMES = ['P_Root', 'P_Arm', 'C_Root', 'C_Tip']

TRANSFORMS = {
    'identity': {},
    'parent_moved': {'parent_matrix': Matrix.Translation((3.0, -2.0, 1.0))},
    'parent_rotated': {'parent_matrix': Euler((0.3, -0.5, 1.1)).to_matrix().to_4x4()},
    'parent_scaled': {'parent_matrix': Matrix.Scale(2.0, 4)},
    'child_moved': {'child_basis': Matrix.Translation((0.5, 0.2, -0.3))},
    'child_rotated': {'child_basis': Euler((0.4, 0.2, -0.7)).to_matrix().to_4x4()},
    'child_scaled': {'child_basis': Matrix.Scale(0.5, 4)},
    'all': {
        'parent_matrix': Matrix.LocRotScale((3.0, -2.0, 1.0), Euler((0.3, -0.5, 1.1)), (2.0, 2.0, 2.0)),
        'child_basis': Matrix.LocRotScale((0.5, 0.2, -0.3), Euler((0.4, 0.2, -0.7)), (0.5, 0.5, 0.5)),
    },
}

OPTIONS = {
    'default': {},
    'scaled': {'scale': 2.0},
    'axes': {'forward_axis': 'Y', 'up_axis': 'Z'},
    'armature_space': {'export_space': 'ARMATURE'},
}


def make_armature(name: str, bones: list[tuple[str, tuple, tuple, str | None, float]]):
    armature_object = bpy.data.objects.new(name, bpy.data.armatures.new(name))
    bpy.context.scene.collection.objects.link(armature_object)
    bpy.context.view_layer.objects.active = armature_object
    bpy.ops.object.mode_set(mode='EDIT')
    edit_bones = armature_object.data.edit_bones
    for bone_name, head, tail, parent_name, roll in bones:
        edit_bone = edit_bones.new(bone_name)
        edit_bone.head = head
        edit_bone.tail = tail
        edit_bone.roll = roll
        if parent_name is not None:
            edit_bone.parent = edit_bones[parent_name]
    bpy.ops.object.mode_set(mode='OBJECT')
    for pose_bone in armature_object.pose.bones:
        pose_bone.rotation_mode = 'QUATERNION'
    return armature_object


def make_mesh(name: str, armature_object, bone_name: str):
    mesh_data = bpy.data.meshes.new(name)
    mesh_data.from_pydata([(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)], [], [(0, 1, 2)])
    mesh_object = bpy.data.objects.new(name, mesh_data)
    bpy.context.scene.collection.objects.link(mesh_object)
    mesh_object.parent = armature_object
    mesh_object.modifiers.new('Armature', 'ARMATURE').object = armature_object
    mesh_object.vertex_groups.new(name=bone_name).add([0, 1, 2], 1.0, 'REPLACE')
    return mesh_object


class Rig:
    def __init__(self, parent_matrix=None, child_basis=None, child_created_first=False):
        bpy.ops.wm.read_homefile(app_template='')
        for obj in list(bpy.data.objects):
            bpy.data.objects.remove(obj)

        def make_parent():
            return make_armature(
                'Parent',
                [('P_Root', (0, 0, 0), (0, 0, 1), None, 0.3), ('P_Arm', (0, 0, 1), (1, 0, 1.5), 'P_Root', 0.7)],
            )

        def make_child():
            return make_armature(
                'Child',
                [('C_Root', (0, 0, 0), (0, 1, 0), None, 0.2), ('C_Tip', (0, 1, 0), (0.3, 1, 1), 'C_Root', -0.4)],
            )

        if child_created_first:
            self.child = make_child()
            self.parent = make_parent()
        else:
            self.parent = make_parent()
            self.child = make_child()
        self.parent.matrix_world = parent_matrix or Matrix()
        self.child.parent = self.parent
        self.child.parent_type = 'BONE'
        self.child.parent_bone = 'P_Arm'
        self.child.matrix_basis = child_basis or Matrix()
        self.parent_mesh = make_mesh('ParentMesh', self.parent, 'P_Arm')
        self.child_mesh = make_mesh('ChildMesh', self.child, 'C_Tip')
        for armature_object in (self.parent, self.child):
            armature_object.animation_data_create()
        bpy.context.view_layer.update()

    @property
    def armatures(self):
        return [self.parent, self.child]

    def get_armature(self, bone_name: str):
        return self.parent if bone_name.startswith('P_') else self.child


def build_psk_for_meshes(mesh_objects, **options):
    input_objects = _get_psk_input_objects(
        [x for x in dfs_view_layer_objects(bpy.context.view_layer) if x.obj in mesh_objects]
    )
    psk_options = PskBuildOptions()
    for key, value in options.items():
        setattr(psk_options, key, value)
    return build_psk(bpy.context, input_objects, psk_options).psk


def build_psa_at_current_pose(armature_objects, **options):
    """Exports a one-frame sequence of the current pose (no action is assigned)."""
    sequence = PsaBuildSequence(armature_objects[0], armature_objects[0].animation_data)
    sequence.name = 'Pose'
    sequence.nla_state.frame_start = 1
    sequence.nla_state.frame_end = 1
    psa_options = PsaBuildOptions()
    psa_options.armature_objects = list(armature_objects)
    psa_options.animation_data = armature_objects[0].animation_data
    psa_options.sequences = [sequence]
    for key, value in options.items():
        setattr(psa_options, key, value)
    return build_psa(bpy.context, psa_options)


def get_export_space_matrix(root_armature, forward_axis='X', up_axis='Z', export_space='WORLD', scale=1.0):
    """Returns the matrix that takes world space to the export space (without the scale)."""
    matrix = get_coordinate_system_transform(forward_axis, up_axis).inverted()
    if export_space == 'ARMATURE':
        location, rotation, _ = root_armature.matrix_world.decompose()
        matrix = matrix @ (Matrix.Translation(location) @ rotation.to_matrix().to_4x4()).inverted()
    return matrix


def to_quaternion(psx_quaternion) -> Quaternion:
    return Quaternion((psx_quaternion.w, psx_quaternion.x, psx_quaternion.y, psx_quaternion.z))


def to_vector(psx_vector) -> Vector:
    return Vector((psx_vector.x, psx_vector.y, psx_vector.z))


def angle_between(a: Quaternion, b: Quaternion) -> float:
    return math.degrees(min(a.rotation_difference(b).angle, a.rotation_difference(-b).angle))


def assert_transforms_close(actual: dict, expected: dict):
    """Each dict maps a bone name to a (location, rotation) tuple."""
    assert actual.keys() == expected.keys()
    errors = {
        name: ((actual[name][0] - expected[name][0]).length, angle_between(actual[name][1], expected[name][1]))
        for name in actual
    }
    bad = {name: error for name, error in errors.items() if error[0] > LOCATION_TOLERANCE or error[1] > ANGLE_TOLERANCE}
    assert bad == {}, f'(location error, angle error in degrees) by bone: {bad}'


def compose_world_transforms(bones, keys) -> dict:
    """
    Composes the world-space transforms of the bones the way the PSK importer does: the root bone has its rotation, and
    every other bone has the conjugate of its rotation relative to its parent.
    """
    transforms = []
    for index, (bone, key) in enumerate(zip(bones, keys, strict=True)):
        location, rotation = to_vector(key.location), to_quaternion(key.rotation)
        if index == 0:
            transforms.append((location, rotation))
        else:
            parent_location, parent_rotation = transforms[bone.parent_index]
            transforms.append((parent_location + parent_rotation @ location, parent_rotation @ rotation.conjugated()))
    return {bone.name.decode(): transform for bone, transform in zip(bones, transforms, strict=True)}


@pytest.mark.parametrize('options', OPTIONS.values(), ids=OPTIONS.keys())
@pytest.mark.parametrize('transforms', TRANSFORMS.values(), ids=TRANSFORMS.keys())
def test_psk_round_trip(transforms, options, tmp_path):
    rig = Rig(**transforms)
    psk = build_psk_for_meshes([rig.parent_mesh, rig.child_mesh], **options)
    assert [x.name.decode() for x in psk.bones] == BONE_NAMES
    assert [x.parent_index for x in psk.bones] == [0, 0, 1, 2]

    filepath = tmp_path / 'rig.psk'
    write_psk_to_path(psk, str(filepath), False)
    assert bpy.ops.psk.import_file(filepath=str(filepath), components='ARMATURE', bone_orientation='ORIGINAL') == {
        'FINISHED'
    }
    imported = bpy.data.objects['rig']

    scale = options.get('scale', 1.0)
    space = get_export_space_matrix(rig.parent, **options)
    expected = {}
    actual = {}
    for name in BONE_NAMES:
        armature_object = rig.get_armature(name)
        location, rotation, _ = (
            space @ armature_object.matrix_world @ armature_object.data.bones[name].matrix_local
        ).decompose()
        expected[name] = (location * scale, rotation)
        location, rotation, _ = (imported.matrix_world @ imported.data.bones[name].matrix_local).decompose()
        actual[name] = (location, rotation)
    assert_transforms_close(actual, expected)


@pytest.mark.parametrize('options', OPTIONS.values(), ids=OPTIONS.keys())
@pytest.mark.parametrize('transforms', TRANSFORMS.values(), ids=TRANSFORMS.keys())
def test_psk_mesh_points(transforms, options):
    rig = Rig(**transforms)
    psk = build_psk_for_meshes([rig.parent_mesh, rig.child_mesh], **options)

    scale = options.get('scale', 1.0)
    space = get_export_space_matrix(rig.parent, **options)
    expected = [
        scale * (space @ mesh.matrix_world @ v.co)
        for mesh in (rig.parent_mesh, rig.child_mesh)
        for v in mesh.data.vertices
    ]
    points = [to_vector(x) for x in psk.points]
    for point in expected:
        assert min((point - x).length for x in points) < LOCATION_TOLERANCE, f'No point was exported at {point}.'


@pytest.mark.parametrize('options', OPTIONS.values(), ids=OPTIONS.keys())
@pytest.mark.parametrize('transforms', TRANSFORMS.values(), ids=TRANSFORMS.keys())
@pytest.mark.parametrize('child_only', [False, True], ids=['both', 'child_only'])
def test_psa_rest_pose_matches_psk_bind_pose(transforms, options, child_only):
    rig = Rig(**transforms)
    # When only the child armature is exported, its root bone is the root of the skeleton.
    meshes = [rig.child_mesh] if child_only else [rig.parent_mesh, rig.child_mesh]
    armatures = [rig.child] if child_only else rig.armatures
    psk = build_psk_for_meshes(meshes, **options)
    psa = build_psa_at_current_pose(armatures, **options)

    assert [x.name for x in psa.bones] == [x.name for x in psk.bones]
    assert [x.parent_index for x in psa.bones] == [x.parent_index for x in psk.bones]
    assert_transforms_close(
        {x.name.decode(): (to_vector(k.location), to_quaternion(k.rotation)) for x, k in zip(psa.bones, psa.keys)},
        {x.name.decode(): (to_vector(x.location), to_quaternion(x.rotation)) for x in psk.bones},
    )


@pytest.mark.parametrize('options', OPTIONS.values(), ids=OPTIONS.keys())
@pytest.mark.parametrize('transforms', TRANSFORMS.values(), ids=TRANSFORMS.keys())
def test_psa_pose(transforms, options):
    rig = Rig(**transforms)
    rig.parent.pose.bones['P_Arm'].rotation_quaternion = Euler((0.5, -0.3, 0.9)).to_quaternion()
    rig.parent.pose.bones['P_Arm'].location = (0.2, 0.1, -0.1)
    rig.child.pose.bones['C_Root'].rotation_quaternion = Euler((-0.2, 0.6, 0.1)).to_quaternion()
    rig.child.pose.bones['C_Root'].location = (0.1, -0.3, 0.2)
    rig.child.pose.bones['C_Tip'].rotation_quaternion = Euler((0.3, 0.3, -0.4)).to_quaternion()
    bpy.context.view_layer.update()

    psa = build_psa_at_current_pose(rig.armatures, **options)

    scale = options.get('scale', 1.0)
    space = get_export_space_matrix(rig.parent, **options)
    expected = {}
    for name in BONE_NAMES:
        armature_object = rig.get_armature(name)
        location, rotation, _ = (
            space @ armature_object.matrix_world @ armature_object.pose.bones[name].matrix
        ).decompose()
        expected[name] = (location * scale, rotation)
    assert_transforms_close(compose_world_transforms(psa.bones, psa.keys), expected)


def test_bone_order_does_not_depend_on_armature_order():
    rig = Rig(child_created_first=True)
    for armature_objects in ([rig.parent, rig.child], [rig.child, rig.parent]):
        result = create_psx_bones(armature_objects)
        assert [x.psx_bone.name.decode() for x in result.bones] == BONE_NAMES
        assert [x.psx_bone.parent_index for x in result.bones] == [0, 0, 1, 2]


def test_psa_bone_order_does_not_depend_on_armature_order():
    # `PSA_OT_export` passes the selected armatures in the order of the view layer, not in hierarchy order.
    rig = Rig(child_created_first=True)
    psa = build_psa_at_current_pose([rig.child, rig.parent])
    assert [x.name.decode() for x in psa.bones] == BONE_NAMES
    assert [x.parent_index for x in psa.bones] == [0, 0, 1, 2]


@pytest.mark.parametrize('export_space', ['WORLD', 'ARMATURE', 'ROOT'])
def test_reoriented_skeleton_psa_rest_pose_matches_psk_bind_pose(broadsword_armature, export_space):
    # The imported bones are re-oriented, so their PSK frames differ from their Blender frames.
    broadsword_armature.matrix_world = Matrix.LocRotScale((1.0, 2.0, 3.0), Euler((0.2, 0.4, -0.3)), (2.0, 2.0, 2.0))
    broadsword_armature.animation_data_create()
    bpy.context.view_layer.update()
    meshes = [x for x in bpy.data.objects if x.type == 'MESH']

    psk = build_psk_for_meshes(meshes, export_space=export_space)
    psa = build_psa_at_current_pose([broadsword_armature], export_space=export_space)

    assert_transforms_close(
        {x.name.decode(): (to_vector(k.location), to_quaternion(k.rotation)) for x, k in zip(psa.bones, psa.keys)},
        {x.name.decode(): (to_vector(x.location), to_quaternion(x.rotation)) for x in psk.bones},
    )


def test_reoriented_skeleton_round_trip(broadsword_armature, tmp_path):
    broadsword_armature.matrix_world = Matrix.LocRotScale((1.0, 2.0, 3.0), Euler((0.2, 0.4, -0.3)), (2.0, 2.0, 2.0))
    bpy.context.view_layer.update()
    meshes = [x for x in bpy.data.objects if x.type == 'MESH']
    psk = build_psk_for_meshes(meshes)
    filepath = tmp_path / 'reexported.psk'
    write_psk_to_path(psk, str(filepath), False)

    assert bpy.ops.psk.import_file(filepath=str(filepath), components='ARMATURE') == {'FINISHED'}
    imported = bpy.data.objects['reexported']
    for bone in broadsword_armature.data.bones:
        expected = broadsword_armature.matrix_world @ bone.head_local
        actual = imported.matrix_world @ imported.data.bones[bone.name].head_local
        assert (actual - expected).length < LOCATION_TOLERANCE, bone.name


def test_psk_bind_pose_ignores_the_pose_of_the_parent_bone(tmp_path):
    rig = Rig(**TRANSFORMS['all'])
    # The child armature is moved by the pose of P_Arm, but the bind pose (and the mesh) must use the rest position.
    rest = {}
    for name in BONE_NAMES:
        armature_object = rig.get_armature(name)
        location, rotation, _ = (
            armature_object.matrix_world @ armature_object.data.bones[name].matrix_local
        ).decompose()
        rest[name] = (location, rotation)
    rest_points = [rig.child_mesh.matrix_world @ v.co for v in rig.child_mesh.data.vertices]
    rig.parent.pose.bones['P_Arm'].rotation_quaternion = Euler((0.5, -0.3, 0.9)).to_quaternion()
    rig.parent.pose.bones['P_Arm'].location = (0.2, 0.1, -0.1)
    bpy.context.view_layer.update()

    psk = build_psk_for_meshes([rig.parent_mesh, rig.child_mesh])

    # The pose positions are restored afterwards.
    assert all(x.data.pose_position == 'POSE' for x in rig.armatures)
    points = [to_vector(x) for x in psk.points]
    for point in rest_points:
        assert min((point - x).length for x in points) < LOCATION_TOLERANCE
    filepath = tmp_path / 'rig.psk'
    write_psk_to_path(psk, str(filepath), False)
    bpy.ops.psk.import_file(filepath=str(filepath), components='ARMATURE', bone_orientation='ORIGINAL')
    imported = bpy.data.objects['rig']
    actual = {}
    for name in BONE_NAMES:
        location, rotation, _ = (imported.matrix_world @ imported.data.bones[name].matrix_local).decompose()
        actual[name] = (location, rotation)
    assert_transforms_close(actual, rest)


def add_helmet(rig):
    """Adds an armature that is not attached to the rig, like the helmets in a scene with a weapon rig."""
    helmet = make_armature('Helmet', [('H_Root', (0, 0, 0), (0, 0, 1), None, 0.0)])
    helmet.location = (5.0, 0.0, 0.0)
    bpy.context.view_layer.update()
    return helmet


def get_rig_only_bone_filter(rig):
    """A bone collection filter that exports the (unassigned) bones of the rig's armatures, but none of the helmet's."""
    return {
        'bone_filter_mode': 'BONE_COLLECTIONS',
        'bone_collection_indices': [PsxBoneCollection(x.name, x.data.name, -1) for x in rig.armatures],
    }


def test_armatures_with_no_exported_bones_are_not_roots():
    rig = Rig(**TRANSFORMS['all'])
    helmet = add_helmet(rig)

    result = create_psx_bones([helmet, *rig.armatures], **get_rig_only_bone_filter(rig))

    assert [x.psx_bone.name.decode() for x in result.bones] == BONE_NAMES
    assert [x.psx_bone.parent_index for x in result.bones] == [0, 0, 1, 2]
    assert helmet not in result.armature_object_root_bone_indices


def test_armatures_with_exported_bones_are_still_roots():
    rig = Rig()
    helmet = add_helmet(rig)
    with pytest.raises(RuntimeError, match='Multiple root armature objects'):
        create_psx_bones([helmet, *rig.armatures])


@pytest.mark.parametrize('options', OPTIONS.values(), ids=OPTIONS.keys())
def test_psa_with_an_armature_that_exports_no_bones(options):
    rig = Rig(**TRANSFORMS['all'])
    helmet = add_helmet(rig)
    rig.parent.pose.bones['P_Arm'].rotation_quaternion = Euler((0.5, -0.3, 0.9)).to_quaternion()
    rig.child.pose.bones['C_Root'].location = (0.1, -0.3, 0.2)
    bpy.context.view_layer.update()

    psa = build_psa_at_current_pose([helmet, *rig.armatures], **get_rig_only_bone_filter(rig), **options)

    assert [x.name.decode() for x in psa.bones] == BONE_NAMES
    scale = options.get('scale', 1.0)
    space = get_export_space_matrix(rig.parent, **options)
    expected = {}
    for name in BONE_NAMES:
        armature_object = rig.get_armature(name)
        location, rotation, _ = (
            space @ armature_object.matrix_world @ armature_object.pose.bones[name].matrix
        ).decompose()
        expected[name] = (location * scale, rotation)
    assert_transforms_close(compose_world_transforms(psa.bones, psa.keys), expected)


@pytest.mark.parametrize('options', OPTIONS.values(), ids=OPTIONS.keys())
def test_psk_with_a_mesh_on_an_armature_that_exports_no_bones(options):
    rig = Rig(**TRANSFORMS['all'])
    helmet = add_helmet(rig)
    helmet_mesh = make_mesh('HelmetMesh', helmet, 'H_Root')

    with pytest.raises(RuntimeError, match="'HelmetMesh' is deformed by armature object 'Helmet'"):
        build_psk_for_meshes([helmet_mesh, rig.parent_mesh, rig.child_mesh], **get_rig_only_bone_filter(rig), **options)


def import_psk_and_psa(psk, psa, directory) -> Object:
    """
    Imports the PSK with the bones in their PSK frames, then imports the PSA onto it and returns the posed armature.
    This goes through the add-on's importers, rather than composing the keys in the test.
    """
    psk_path, psa_path = directory / 'roundtrip.psk', directory / 'roundtrip.psa'
    write_psk_to_path(psk, str(psk_path), False)
    write_psa_to_file(psa, str(psa_path))
    assert bpy.ops.psk.import_file(filepath=str(psk_path), components='ARMATURE', bone_orientation='ORIGINAL') == {
        'FINISHED'
    }
    imported = bpy.data.objects['roundtrip']
    for obj in bpy.context.view_layer.objects:
        obj.select_set(obj == imported)
    bpy.context.view_layer.objects.active = imported
    assert bpy.ops.psa.import_all(filepath=str(psa_path), **PSA_IMPORT_PROPERTIES) == {'FINISHED'}
    action = bpy.data.actions['Pose']
    imported.animation_data_create()
    imported.animation_data.action = action
    imported.animation_data.action_slot = action.slots[0]
    bpy.context.scene.frame_set(int(action.frame_range[0]))
    return imported


def get_imported_pose(imported) -> dict:
    transforms = {}
    for pose_bone in imported.pose.bones:
        location, rotation, _ = (imported.matrix_world @ pose_bone.matrix).decompose()
        transforms[pose_bone.name] = (location, rotation)
    return transforms


def pose_rig(rig):
    rig.parent.pose.bones['P_Root'].rotation_quaternion = Euler((0.1, 0.2, -0.3)).to_quaternion()
    rig.parent.pose.bones['P_Root'].location = (0.3, -0.2, 0.1)
    rig.parent.pose.bones['P_Arm'].rotation_quaternion = Euler((0.5, -0.3, 0.9)).to_quaternion()
    rig.parent.pose.bones['P_Arm'].location = (0.2, 0.1, -0.1)
    rig.child.pose.bones['C_Root'].rotation_quaternion = Euler((-0.2, 0.6, 0.1)).to_quaternion()
    rig.child.pose.bones['C_Root'].location = (0.1, -0.3, 0.2)
    rig.child.pose.bones['C_Tip'].rotation_quaternion = Euler((0.3, 0.3, -0.4)).to_quaternion()
    bpy.context.view_layer.update()


@pytest.mark.parametrize('options', OPTIONS.values(), ids=OPTIONS.keys())
@pytest.mark.parametrize('transforms', TRANSFORMS.values(), ids=TRANSFORMS.keys())
def test_psa_pose_round_trips_through_the_importers(transforms, options, tmp_path):
    rig = Rig(**transforms)
    pose_rig(rig)
    scale = options.get('scale', 1.0)
    space = get_export_space_matrix(rig.parent, **options)
    expected = {}
    for name in BONE_NAMES:
        armature_object = rig.get_armature(name)
        location, rotation, _ = (
            space @ armature_object.matrix_world @ armature_object.pose.bones[name].matrix
        ).decompose()
        expected[name] = (location * scale, rotation)
    # The PSK is exported in the rest position, whatever the current pose is.
    psk = build_psk_for_meshes([rig.parent_mesh, rig.child_mesh], **options)
    psa = build_psa_at_current_pose(rig.armatures, **options)

    imported = import_psk_and_psa(psk, psa, tmp_path)

    assert_transforms_close(get_imported_pose(imported), expected)


@pytest.mark.parametrize('export_space', ['WORLD', 'ARMATURE', 'ROOT'])
def test_reoriented_skeleton_pose_round_trips_through_the_importers(broadsword_armature, export_space, tmp_path):
    # The imported bones are re-oriented, so their PSK frames differ from their Blender frames.
    armature_object = broadsword_armature
    armature_object.matrix_world = Matrix.LocRotScale((1.0, 2.0, 3.0), Euler((0.2, 0.4, -0.3)), (2.0, 2.0, 2.0))
    armature_object.animation_data_create()
    for index, pose_bone in enumerate(armature_object.pose.bones):
        pose_bone.rotation_mode = 'QUATERNION'
        pose_bone.rotation_quaternion = Euler((0.1 * index, -0.2, 0.15 * index)).to_quaternion()
        pose_bone.location = (0.05 * index, 0.1, -0.05)
    bpy.context.view_layer.update()
    meshes = [x for x in bpy.data.objects if x.type == 'MESH']
    space = get_export_space_matrix(
        armature_object, export_space='ARMATURE' if export_space == 'ROOT' else export_space
    )
    if export_space == 'ROOT':
        # The space of the root bone follows the root bone, so the root bone stays at the origin in every frame.
        root_matrix = space @ armature_object.matrix_world @ get_psx_pose_matrix(armature_object.pose.bones[0])
        location, rotation, _ = root_matrix.decompose()
        space = (Matrix.Translation(location) @ rotation.to_matrix().to_4x4()).inverted() @ space
    expected = {}
    for pose_bone in armature_object.pose.bones:
        location, rotation, _ = (space @ armature_object.matrix_world @ get_psx_pose_matrix(pose_bone)).decompose()
        expected[pose_bone.name] = (location, rotation)
    psk = build_psk_for_meshes(meshes, export_space=export_space)
    psa = build_psa_at_current_pose([armature_object], export_space=export_space)

    imported = import_psk_and_psa(psk, psa, tmp_path)

    assert_transforms_close(get_imported_pose(imported), expected)


def compose_like_the_engine(bones, keys) -> dict:
    """
    Composes the bone transforms the way Unreal Engine 2 does (UT2004 v3369), as a reference for the conventions:

    - `UEditorEngine` mirrors every bone and key into Unreal's handedness on import (`W = -W; Y = -Y` for rotations and
      `Y = -Y` for locations; see `UnMeshEd.cpp`).
    - `FQuaternionCoords(Q)` makes the axes (rows) of the rotation matrix of `Q` (`UnMath.h`).
    - `USkeletalMeshInstance` chains the bones with `ApplyPivot`, for every bone but the root (`UnSkeletalMesh.cpp`):
      `Origin = Parent.Origin + Origin.TransformVectorBy(Parent)` and `Axis = Parent.Axis.TransformVectorBy(this)`,
      where `V.TransformVectorBy(C) = (V | C.XAxis, V | C.YAxis, V | C.ZAxis)`.

    The result is mirrored back, to compare it with the transforms in Blender.
    """
    mirror = Matrix.Diagonal((1.0, -1.0, 1.0))
    axes, origins = [], []
    for index, (bone, key) in enumerate(zip(bones, keys, strict=True)):
        q = key.rotation
        # The editor's mirror on import.
        rotation = Quaternion((-q.w, q.x, -q.y, q.z))
        origin = Vector((key.location.x, -key.location.y, key.location.z))
        rows = rotation.to_matrix()  # `FQuaternionCoords`: XAxis, YAxis and ZAxis are the rows.
        if index > 0:
            parent_rows, parent_origin = axes[bone.parent_index], origins[bone.parent_index]
            origin = parent_origin + parent_rows @ origin
            rows = Matrix([rows @ parent_rows[i] for i in range(3)])
        axes.append(rows)
        origins.append(origin)
    transforms = {}
    for bone, rows, origin in zip(bones, axes, origins, strict=True):
        # `TransformVectorBy` multiplies by the matrix of rows, so it is the matrix that takes the bone's frame to the
        # mesh, as the child origins show. Mirror it back.
        frame = mirror @ rows @ mirror
        transforms[bone.name.decode()] = (mirror @ origin, frame.to_quaternion())
    return transforms


@pytest.mark.parametrize('options', OPTIONS.values(), ids=OPTIONS.keys())
@pytest.mark.parametrize('transforms', TRANSFORMS.values(), ids=TRANSFORMS.keys())
def test_psa_pose_composed_like_the_engine(transforms, options):
    rig = Rig(**transforms)
    pose_rig(rig)
    scale = options.get('scale', 1.0)
    space = get_export_space_matrix(rig.parent, **options)
    expected = {}
    for name in BONE_NAMES:
        armature_object = rig.get_armature(name)
        location, rotation, _ = (
            space @ armature_object.matrix_world @ armature_object.pose.bones[name].matrix
        ).decompose()
        expected[name] = (location * scale, rotation)

    psa = build_psa_at_current_pose(rig.armatures, **options)
    psk = build_psk_for_meshes([rig.parent_mesh, rig.child_mesh], **options)

    assert_transforms_close(compose_like_the_engine(psa.bones, psa.keys), expected)
    # The importers compose the bones the same way.
    assert_transforms_close(compose_world_transforms(psa.bones, psa.keys), expected)
    assert_transforms_close(
        compose_like_the_engine(psk.bones, psk.bones), compose_world_transforms(psk.bones, psk.bones)
    )


# The root bone of the rig is at the origin of its armature, which hides how the root bone's location is transformed.
OFFSET_ROOT_OPTIONS = {
    'armature_space': {'export_space': 'ARMATURE'},
    'armature_space_scaled_axes': {'export_space': 'ARMATURE', 'scale': 2.0, 'forward_axis': 'Y', 'up_axis': 'Z'},
    'world_scaled_axes': {'export_space': 'WORLD', 'scale': 2.0, 'forward_axis': 'Y', 'up_axis': 'Z'},
}
OFFSET_ROOT_TRANSFORMS = ['identity', 'parent_scaled', 'all']


def offset_root_bone(rig):
    """Moves and rotates the root bone of the parent armature away from the armature's origin."""
    bpy.context.view_layer.objects.active = rig.parent
    bpy.ops.object.mode_set(mode='EDIT')
    root = rig.parent.data.edit_bones['P_Root']
    root.head = (0.4, -0.3, 0.2)
    root.tail = (0.6, -0.1, 1.0)
    root.roll = 0.5
    bpy.ops.object.mode_set(mode='OBJECT')
    bpy.context.view_layer.update()


@pytest.mark.parametrize('options', OFFSET_ROOT_OPTIONS.values(), ids=OFFSET_ROOT_OPTIONS.keys())
@pytest.mark.parametrize('transforms', OFFSET_ROOT_TRANSFORMS)
def test_psk_bind_pose_with_an_offset_root_bone(transforms, options):
    rig = Rig(**TRANSFORMS[transforms])
    offset_root_bone(rig)
    scale = options.get('scale', 1.0)
    space = get_export_space_matrix(rig.parent, **options)
    expected = {}
    for name in BONE_NAMES:
        armature_object = rig.get_armature(name)
        location, rotation, _ = (
            space @ armature_object.matrix_world @ armature_object.data.bones[name].matrix_local
        ).decompose()
        expected[name] = (location * scale, rotation)

    psk = build_psk_for_meshes([rig.parent_mesh, rig.child_mesh], **options)

    assert_transforms_close(compose_world_transforms(psk.bones, psk.bones), expected)


@pytest.mark.parametrize('options', OFFSET_ROOT_OPTIONS.values(), ids=OFFSET_ROOT_OPTIONS.keys())
@pytest.mark.parametrize('transforms', OFFSET_ROOT_TRANSFORMS)
def test_psa_pose_with_an_offset_root_bone_round_trips_through_the_importers(transforms, options, tmp_path):
    rig = Rig(**TRANSFORMS[transforms])
    offset_root_bone(rig)
    pose_rig(rig)
    scale = options.get('scale', 1.0)
    space = get_export_space_matrix(rig.parent, **options)
    expected = {}
    for name in BONE_NAMES:
        armature_object = rig.get_armature(name)
        location, rotation, _ = (
            space @ armature_object.matrix_world @ armature_object.pose.bones[name].matrix
        ).decompose()
        expected[name] = (location * scale, rotation)
    psk = build_psk_for_meshes([rig.parent_mesh, rig.child_mesh], **options)
    psa = build_psa_at_current_pose(rig.armatures, **options)

    imported = import_psk_and_psa(psk, psa, tmp_path)

    assert_transforms_close(get_imported_pose(imported), expected)


@pytest.mark.parametrize('export_space', ['WORLD', 'ARMATURE', 'ROOT'])
def test_reoriented_root_bone_psa_rest_pose_matches_psk_bind_pose(export_space, tmp_path):
    # Import a PSK of a skeleton whose root bone doesn't point at its child, so that importing it re-orients the root.
    rig = Rig()
    offset_root_bone(rig)
    filepath = tmp_path / 'reoriented.psk'
    write_psk_to_path(build_psk_for_meshes([rig.parent_mesh]), str(filepath), False)
    assert bpy.ops.psk.import_file(filepath=str(filepath), bone_orientation='ALIGN_TO_CHILDREN') == {'FINISHED'}
    imported = bpy.data.objects['reoriented']
    assert not is_identity_rotation(get_rotation_offset(imported.data.bones['P_Root']))
    imported.matrix_world = Matrix.LocRotScale((1.0, 2.0, 3.0), Euler((0.2, 0.4, -0.3)), (2.0, 2.0, 2.0))
    imported.animation_data_create()
    bpy.context.view_layer.update()
    meshes = [x for x in imported.children if x.type == 'MESH']

    psk = build_psk_for_meshes(meshes, export_space=export_space)
    psa = build_psa_at_current_pose([imported], export_space=export_space)

    assert_transforms_close(
        {x.name.decode(): (to_vector(k.location), to_quaternion(k.rotation)) for x, k in zip(psa.bones, psa.keys)},
        {x.name.decode(): (to_vector(x.location), to_quaternion(x.rotation)) for x in psk.bones},
    )
