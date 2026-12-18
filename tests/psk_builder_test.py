"""
Pins the parts of the PSK exporter that decide what goes into the file beyond the geometry and the skeleton: vertex
weights, the winding of faces of mirrored objects, the `None` material, and objects in collection instances.
"""

import bpy
import pytest
from mathutils import Matrix, Vector

from io_scene_psk_psa.psk.builder import PskBuildOptions, build_psk
from io_scene_psk_psa.shared.dfs import dfs_view_layer_objects
from io_scene_psk_psa.shared.helpers import (
    PsxBoneCollection,
    _get_psk_input_objects,
    create_psx_bones,
    get_mesh_objects_for_context,
)

OBJECT_EVAL_STATES = ['EVALUATED', 'ORIGINAL']


@pytest.fixture(autouse=True)
def empty_scene():
    bpy.ops.wm.read_homefile(app_template='')
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj)


def make_armature(name: str, bones: list[tuple[str, tuple, tuple, str | None]]):
    armature_object = bpy.data.objects.new(name, bpy.data.armatures.new(name))
    bpy.context.scene.collection.objects.link(armature_object)
    bpy.context.view_layer.objects.active = armature_object
    bpy.ops.object.mode_set(mode='EDIT')
    edit_bones = armature_object.data.edit_bones
    for bone_name, head, tail, parent_name in bones:
        edit_bone = edit_bones.new(bone_name)
        edit_bone.head = head
        edit_bone.tail = tail
        if parent_name is not None:
            edit_bone.parent = edit_bones[parent_name]
    bpy.ops.object.mode_set(mode='OBJECT')
    return armature_object


def make_mesh(name: str, vertices, faces, collection=None):
    mesh_data = bpy.data.meshes.new(name)
    mesh_data.from_pydata(vertices, [], faces)
    mesh_object = bpy.data.objects.new(name, mesh_data)
    (collection or bpy.context.scene.collection).objects.link(mesh_object)
    return mesh_object


def make_triangle(name: str = 'Triangle', collection=None):
    """A triangle whose normal points up (+Z)."""
    return make_mesh(name, [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)], [(0, 1, 2)], collection)


def bind(mesh_object, armature_object):
    mesh_object.parent = armature_object
    mesh_object.modifiers.new('Armature', 'ARMATURE').object = armature_object


def build(dfs_objects=None, **options):
    if dfs_objects is None:
        dfs_objects = [x for x in dfs_view_layer_objects(bpy.context.view_layer) if x.obj.type == 'MESH']
    psk_options = PskBuildOptions()
    for key, value in options.items():
        setattr(psk_options, key, value)
    return build_psk(bpy.context, _get_psk_input_objects(dfs_objects), psk_options).psk


def get_point_weights(psk) -> dict[int, list[tuple[str, float]]]:
    """Returns the (bone name, weight) pairs of each point."""
    point_weights: dict[int, list[tuple[str, float]]] = {}
    for weight in psk.weights:
        bone_name = psk.bones[weight.bone_index].name.decode()
        point_weights.setdefault(weight.point_index, []).append((bone_name, round(weight.weight, 4)))
    return {k: sorted(v) for k, v in point_weights.items()}


def get_points(psk) -> list[Vector]:
    return [Vector((p.x, p.y, p.z)) for p in psk.points]


# Weights


@pytest.fixture
def weighted_quad():
    """
    An armature with the bones Root > Mid > Leaf, where Leaf is in the bone collection 'Detail' and the others in
    'Body', and a quad bound to it with one vertex in each of the vertex groups 'Leaf', 'Mid', 'NotABone', and one vertex
    in no group.
    """
    armature_object = make_armature(
        'Rig',
        [
            ('Root', (0, 0, 0), (0, 0, 1), None),
            ('Mid', (0, 0, 1), (0, 0, 2), 'Root'),
            ('Leaf', (0, 0, 2), (0, 0, 3), 'Mid'),
        ],
    )
    armature_data = armature_object.data
    body = armature_data.collections.new('Body')
    detail = armature_data.collections.new('Detail')
    body.assign(armature_data.bones['Root'])
    body.assign(armature_data.bones['Mid'])
    detail.assign(armature_data.bones['Leaf'])

    mesh_object = make_mesh('Quad', [(0, 0, 0), (1, 0, 0), (0, 1, 0), (1, 1, 0)], [(0, 1, 3, 2)])
    bind(mesh_object, armature_object)
    for vertex_index, group_name in enumerate(['Leaf', 'Mid', 'NotABone']):
        mesh_object.vertex_groups.new(name=group_name).add([vertex_index], 1.0, 'REPLACE')
    bpy.context.view_layer.update()
    return armature_object


def body_only(armature_object) -> dict:
    index = list(armature_object.data.collections_all).index(armature_object.data.collections['Body'])
    return {
        'bone_filter_mode': 'BONE_COLLECTIONS',
        'bone_collection_indices': [PsxBoneCollection(armature_object.name, armature_object.data.name, index)],
    }


@pytest.mark.parametrize('object_eval_state', OBJECT_EVAL_STATES)
def test_vertex_groups_map_to_their_bones(weighted_quad, object_eval_state):
    psk = build(object_eval_state=object_eval_state)

    assert get_point_weights(psk) == {
        0: [('Leaf', 1.0)],
        1: [('Mid', 1.0)],
        # A vertex group without a bone is ignored, which leaves the vertex unweighted.
        2: [('Root', 1.0)],
        # Unweighted vertices are weighted to the root bone of the armature.
        3: [('Root', 1.0)],
    }


@pytest.mark.parametrize('object_eval_state', OBJECT_EVAL_STATES)
def test_vertex_groups_of_bones_that_are_not_exported_map_to_the_nearest_exported_ancestor(
    weighted_quad, object_eval_state
):
    psk = build(object_eval_state=object_eval_state, **body_only(weighted_quad))

    assert [x.name for x in psk.bones] == [b'Root', b'Mid']
    assert get_point_weights(psk)[0] == [('Mid', 1.0)]


def test_weights_of_one_vertex_are_normalized(weighted_quad):
    mesh_object = bpy.data.objects['Quad']
    mesh_object.vertex_groups['Mid'].add([0], 3.0 / 7.0, 'REPLACE')
    mesh_object.vertex_groups['Leaf'].add([0], 1.0 / 7.0, 'REPLACE')

    # With Leaf left out, both of the vertex's weights go to Mid, as two weights.
    assert get_point_weights(build())[0] == [('Leaf', 0.25), ('Mid', 0.75)]
    assert get_point_weights(build(**body_only(weighted_quad)))[0] == [('Mid', 0.25), ('Mid', 0.75)]


def test_unweighted_vertices_are_weighted_to_the_root_bone_of_their_own_armature():
    parent = make_armature(
        'Parent', [('P_Root', (0, 0, 0), (0, 0, 1), None), ('P_Arm', (0, 0, 1), (0, 0, 2), 'P_Root')]
    )
    child = make_armature('Child', [('C_Root', (0, 0, 0), (0, 0, 1), None)])
    child.parent = parent
    child.parent_type = 'BONE'
    child.parent_bone = 'P_Arm'
    parent_mesh = make_triangle('ParentMesh')
    child_mesh = make_triangle('ChildMesh')
    bind(parent_mesh, parent)
    bind(child_mesh, child)
    bpy.context.view_layer.update()

    psk = build()

    assert [x.name for x in psk.bones] == [b'P_Root', b'P_Arm', b'C_Root']
    point_weights = sorted(get_point_weights(psk).values())
    assert point_weights == [[('C_Root', 1.0)]] * 3 + [[('P_Root', 1.0)]] * 3


def test_meshes_without_an_armature_have_no_weights():
    make_triangle()
    psk = build()
    assert [x.name for x in psk.bones] == [b'ROOT']
    assert len(psk.weights) == 0


# Faces of mirrored objects


def get_face_normal(psk, face) -> Vector:
    a, b, c = (get_points(psk)[psk.wedges[i].point_index] for i in face.wedge_indices)
    return (b - a).cross(c - a).normalized()


MIRRORED_SCALES = [(-1, 1, 1), (1, -1, 1), (-1, -1, -1), (2, -3, 0.5)]
UNMIRRORED_SCALES = [(1, 1, 1), (-1, -1, 1)]


@pytest.mark.parametrize(
    ('scale', 'object_eval_state'),
    [
        *((scale, object_eval_state) for scale in UNMIRRORED_SCALES for object_eval_state in OBJECT_EVAL_STATES),
        *((scale, 'EVALUATED') for scale in MIRRORED_SCALES),
        *(
            pytest.param(
                scale,
                'ORIGINAL',
                marks=pytest.mark.xfail(
                    strict=True,
                    reason='The ORIGINAL object evaluation state does not flip the faces of mirrored objects',
                ),
            )
            for scale in MIRRORED_SCALES
        ),
    ],
    ids=lambda x: 'x'.join(map(str, x)) if isinstance(x, tuple) else x,
)
def test_faces_of_mirrored_objects_keep_their_facing(scale, object_eval_state):
    """
    An object with an odd number of negative scale axes is mirrored, which turns its faces inside out once the scale is
    applied to the vertices. The faces are flipped back, so that they face where they face in Blender.
    """
    triangle = make_triangle()
    bpy.context.view_layer.update()
    # The exported faces are wound the other way round to Blender's (Unreal's convention), so the unscaled triangle,
    # which faces up, tells us which way the normal of an exported face points.
    reference = build(object_eval_state=object_eval_state)
    reference_sign = get_face_normal(reference, reference.faces[0]).z
    assert abs(reference_sign) == pytest.approx(1.0)

    triangle.scale = scale
    bpy.context.view_layer.update()
    psk = build(object_eval_state=object_eval_state)

    # The normal in Blender is transformed by the inverse transpose of the object's matrix.
    blender_normal = (triangle.matrix_world.to_3x3().inverted().transposed() @ Vector((0, 0, 1))).normalized()
    assert get_face_normal(psk, psk.faces[0]).dot(blender_normal) == pytest.approx(reference_sign)


# Materials


def get_material_names(psk) -> list[str]:
    return [x.name.decode() for x in psk.materials]


def get_face_material_names(psk) -> list[str]:
    material_names = get_material_names(psk)
    return [material_names[x.material_index] for x in psk.faces]


def add_material(mesh_object, material_name: str | None):
    mesh_object.data.materials.append(bpy.data.materials.get(material_name) or bpy.data.materials.new(material_name))


def test_a_mesh_without_materials_gets_the_none_material():
    make_triangle()
    psk = build()
    assert get_material_names(psk) == ['None']
    assert get_face_material_names(psk) == ['None']


def test_meshes_without_materials_share_the_none_material_which_comes_last():
    add_material(make_triangle('A'), 'Metal')
    make_triangle('B')
    psk = build()
    assert get_material_names(psk) == ['Metal', 'None']
    assert get_face_material_names(psk) == ['Metal', 'None']


def test_empty_material_slots_get_the_none_material():
    triangle = make_triangle()
    triangle.data.materials.append(None)
    psk = build()
    assert get_material_names(psk) == ['None']
    assert get_face_material_names(psk) == ['None']


def manual(*material_names: str) -> dict:
    return {'material_order_mode': 'MANUAL', 'material_name_list': [(x, '') for x in material_names]}


def test_manual_material_order():
    add_material(make_triangle('A'), 'Metal')
    add_material(make_triangle('B'), 'Wood')
    psk = build(**manual('Wood', 'Metal'))
    assert get_material_names(psk) == ['Wood', 'Metal']
    assert get_face_material_names(psk) == ['Metal', 'Wood']


@pytest.mark.parametrize('empty_slot', [False, True])
def test_manual_material_order_adds_the_none_material_when_a_mesh_needs_it(empty_slot):
    add_material(make_triangle('A'), 'Metal')
    b = make_triangle('B')
    if empty_slot:
        b.data.materials.append(None)
    psk = build(**manual('Metal'))
    assert get_material_names(psk) == ['Metal', 'None']
    assert get_face_material_names(psk) == ['Metal', 'None']


def test_manual_material_order_does_not_add_the_none_material_twice():
    add_material(make_triangle('A'), 'Metal')
    make_triangle('B')
    psk = build(**manual('None', 'Metal'))
    assert get_material_names(psk) == ['None', 'Metal']
    assert get_face_material_names(psk) == ['Metal', 'None']


def test_manual_material_order_keeps_materials_that_no_mesh_uses():
    add_material(make_triangle(), 'Metal')
    bpy.data.materials.new('Unused')
    psk = build(**manual('Unused', 'Metal', 'Missing'))
    # A name without a material becomes the `None` material.
    assert get_material_names(psk) == ['Unused', 'Metal', 'None']
    assert get_face_material_names(psk) == ['Metal']


def test_manual_material_order_maps_materials_missing_from_the_list_to_the_first_material():
    add_material(make_triangle('A'), 'Metal')
    add_material(make_triangle('B'), 'Wood')
    psk = build(**manual('Metal'))
    assert get_material_names(psk) == ['Metal']
    assert get_face_material_names(psk) == ['Metal', 'Metal']


# Collection instances


@pytest.fixture
def instanced_triangle():
    """A triangle in a collection that is not in the scene, instanced by an empty, with an instance offset."""
    collection = bpy.data.collections.new('Prop')
    collection.instance_offset = (1.0, 2.0, 0.0)
    triangle = make_triangle(collection=collection)
    triangle.location = (0.0, 0.0, 3.0)
    empty = bpy.data.objects.new('Instance', None)
    empty.instance_type = 'COLLECTION'
    empty.instance_collection = collection
    empty.matrix_world = Matrix.LocRotScale((10.0, 0.0, 0.0), Matrix.Rotation(0.5, 3, 'Z'), (2.0, 2.0, 2.0))
    bpy.context.scene.collection.objects.link(empty)
    bpy.context.view_layer.update()
    return empty


def get_instanced_world_points(empty) -> list[Vector]:
    triangle = bpy.data.objects['Triangle']
    matrix = empty.matrix_world @ Matrix.Translation(-empty.instance_collection.instance_offset) @ triangle.matrix_world
    return [matrix @ v.co for v in triangle.data.vertices]


@pytest.mark.parametrize(
    'object_eval_state',
    [
        'EVALUATED',
        pytest.param(
            'ORIGINAL',
            marks=pytest.mark.xfail(
                strict=True, reason='The ORIGINAL object evaluation state ignores the transform of collection instances'
            ),
        ),
    ],
)
def test_objects_in_collection_instances_are_placed_by_the_instance(instanced_triangle, object_eval_state):
    [dfs_object] = [x for x in dfs_view_layer_objects(bpy.context.view_layer) if x.obj.type == 'MESH']
    assert dfs_object.instance_objects == [instanced_triangle]

    psk = build(object_eval_state=object_eval_state)

    for actual, expected in zip(get_points(psk), get_instanced_world_points(instanced_triangle), strict=True):
        assert (actual - expected).length < 1e-4


def test_objects_in_collection_instances_are_selected_and_visible_with_the_instance(instanced_triangle):
    triangle = bpy.data.objects['Triangle']
    [dfs_object] = [x for x in dfs_view_layer_objects(bpy.context.view_layer) if x.obj == triangle]

    instanced_triangle.select_set(False)
    assert not dfs_object.is_selected
    assert list(get_mesh_objects_for_context(bpy.context)) == []

    instanced_triangle.select_set(True)
    assert dfs_object.is_selected
    assert [x.obj for x in get_mesh_objects_for_context(bpy.context)] == [triangle]

    assert dfs_object.is_visible
    instanced_triangle.hide_set(True)
    assert not dfs_object.is_visible


# Armatures parented to armatures


@pytest.mark.parametrize(
    ('parent_type', 'parent_bone', 'message'),
    [
        ('BONE', '', 'is parented to a bone but no parent bone name is specified'),
        ('BONE', 'Missing', "Bone 'Missing' could not be found in armature 'Parent'"),
        # Only bone parenting is supported between armatures.
        ('OBJECT', '', r'Unhandled parent type \(OBJECT\) for object Child'),
    ],
)
def test_armatures_parented_to_armatures_without_a_bone_are_an_error(parent_type, parent_bone, message):
    parent = make_armature('Parent', [('P_Root', (0, 0, 0), (0, 0, 1), None)])
    child = make_armature('Child', [('C_Root', (0, 0, 0), (0, 0, 1), None)])
    child.parent = parent
    child.parent_type = parent_type
    child.parent_bone = parent_bone
    bpy.context.view_layer.update()

    with pytest.raises(RuntimeError, match=message):
        create_psx_bones([parent, child])
