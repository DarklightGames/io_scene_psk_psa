import sys

from bpy.props import BoolProperty, EnumProperty, FloatProperty, FloatVectorProperty, StringProperty
from bpy.types import PropertyGroup

from ..shared.bone_orientation import bone_length_mode_items, bone_orientation_items
from ..shared.types import trim_name_whitespace_property

mesh_triangle_types_items = (
    ('NORMAL', 'Normal', 'Normal one-sided', 0),
    ('NORMAL_TWO_SIDED', 'Normal Two-Sided', 'Normal but two-sided', 1),
    ('TRANSLUCENT', 'Translucent', 'Translucent two-sided', 2),
    ('MASKED', 'Masked', 'Masked two-sided', 3),
    ('MODULATE', 'Modulate', 'Modulation blended two-sided', 4),
    ('PLACEHOLDER', 'Placeholder', 'Placeholder triangle for positioning weapon. Invisible', 8),
)

mesh_triangle_bit_flags_items = (
    ('UNLIT', 'Unlit', 'Full brightness, no lighting', 16),
    ('FLAT', 'Flat', "Flat surface, don't do bMeshCurvy thing", 32),
    ('ENVIRONMENT', 'Environment', 'Environment mapped', 64),
    ('NO_SMOOTH', 'No Smooth', "No bilinear filtering on this poly's texture", 128),
)


class PSX_PG_material(PropertyGroup):
    mesh_triangle_type: EnumProperty(name='Triangle Type', items=mesh_triangle_types_items)
    mesh_triangle_bit_flags: EnumProperty(
        name='Triangle Bit Flags', items=mesh_triangle_bit_flags_items, options={'ENUM_FLAG'}
    )


class PSX_PG_bone(PropertyGroup):
    original_rotation: FloatVectorProperty(
        name='Original Rotation',
        size=4,
        subtype='QUATERNION',
        default=(0.0, 0.0, 0.0, 0.0),
        description='The orientation of this bone (in armature space) when it was imported, which is the orientation '
        'it has in PSK/PSA files.\n\n'
        'It is used when importing and exporting animations so that they remain compatible with the original '
        'skeleton, no matter how the bone is oriented in Blender. All zeros means that it has not been recorded, in '
        'which case the orientation of the bone is used as is',
    )
    original_head: FloatVectorProperty(
        name='Original Head',
        size=3,
        subtype='TRANSLATION',
        default=(0.0, 0.0, 0.0),
        description='The position of the head of this bone when it was imported, in armature space.\n\n'
        'Used to restore the bone to its original position',
    )


mesh_triangle_types_items_dict = {item[0]: item[3] for item in mesh_triangle_types_items}
mesh_triangle_bit_flags_items_dict = {item[0]: item[3] for item in mesh_triangle_bit_flags_items}


def triangle_type_and_bit_flags_to_poly_flags(mesh_triangle_type: str, mesh_triangle_bit_flags: set[str]) -> int:
    poly_flags = 0
    poly_flags |= mesh_triangle_types_items_dict.get(mesh_triangle_type, 0)
    for flag in mesh_triangle_bit_flags:
        poly_flags |= mesh_triangle_bit_flags_items_dict.get(flag, 0)
    return poly_flags


def poly_flags_to_triangle_type_and_bit_flags(poly_flags: int) -> tuple[str, set[str]]:
    try:
        triangle_type = next(item[0] for item in mesh_triangle_types_items if item[3] == (poly_flags & 15))
    except StopIteration:
        triangle_type = 'NORMAL'
    triangle_bit_flags = {item[0] for item in mesh_triangle_bit_flags_items if item[3] & poly_flags}
    return triangle_type, triangle_bit_flags


def should_import_mesh_get(self):
    return self.components in {'ALL', 'MESH'}


def should_import_skleton_get(self):
    return self.components in {'ALL', 'ARMATURE'}


vertex_color_space_items = (
    ('LINEAR', 'Linear', ''),
    ('SRGBA', 'sRGBA', ''),
)

psk_import_components_items = (
    ('ALL', 'Mesh & Armature', 'Import mesh and armature'),
    ('MESH', 'Mesh Only', 'Import mesh only'),
    ('ARMATURE', 'Armature Only', 'Import armature only'),
)


class PskImportMixin:
    should_import_vertex_colors: BoolProperty(
        default=True, options=set(), name='Import Vertex Colors', description='Import vertex colors, if available'
    )
    vertex_color_space: EnumProperty(
        name='Vertex Color Space',
        options=set(),
        description='The source vertex color space',
        default='SRGBA',
        items=vertex_color_space_items,
    )
    should_import_vertex_normals: BoolProperty(
        default=True,
        name='Import Vertex Normals',
        options=set(),
        description='Import vertex normals, if available.\n\nThis is only supported for PSKX files',
    )
    should_import_extra_uvs: BoolProperty(
        default=True, name='Import Extra UVs', options=set(), description='Import extra UV maps, if available'
    )
    components: EnumProperty(
        name='Components',
        options=set(),
        description='Which components to import',
        items=psk_import_components_items,
        default='ALL',
    )
    should_import_mesh: BoolProperty(
        name='Import Mesh',
        get=should_import_mesh_get,
    )
    should_import_materials: BoolProperty(
        default=True,
        name='Import Materials',
        options=set(),
    )
    should_import_armature: BoolProperty(
        name='Import Skeleton',
        get=should_import_skleton_get,
    )
    bone_length: FloatProperty(
        default=1.0,
        min=sys.float_info.epsilon,
        step=100,
        soft_min=1.0,
        name='Bone Length',
        options=set(),
        subtype='DISTANCE',
        description='Length of the bones that have no child to point at, or of all the bones when keeping the original orientation',
    )
    bone_orientation: EnumProperty(
        name='Bone Orientation',
        items=bone_orientation_items,
        default='ALIGN_TO_CHILDREN',
        options=set(),
        description='How the imported bones are oriented.\n\n'
        'The original orientation of the bones is stored in the bones, so animations can still be imported and '
        'exported against the original skeleton',
    )
    should_connect_bones: BoolProperty(
        name='Connect Bones',
        default=False,
        options=set(),
        description='Connect the bones whose heads are at the tail of their parent.\n\nBlender ignores the translation of connected bones, so animations that move those bones relative to their parents will not play back correctly',
    )
    bone_length_mode: EnumProperty(
        name='Leaf Bone Length',
        items=bone_length_mode_items,
        default='AUTOMATIC',
        options=set(),
        description='How long the bones that have no children are (e.g., fingertips, toes)',
    )
    should_import_shape_keys: BoolProperty(
        default=True,
        name='Import Shape Keys',
        options=set(),
        description='Import shape keys, if available.\n\nThis is only supported for PSKX files',
    )
    scale: FloatProperty(
        name='Scale',
        default=1.0,
        soft_min=0.0,
    )
    should_trim_name_whitespace: trim_name_whitespace_property('Remove leading and trailing whitespace from bone names')
    bdk_repository_id: StringProperty(
        name='BDK Repository ID',
        default='',
        options=set(),
        description='The ID of the BDK repository to use for loading materials',
    )


_classes = (
    PSX_PG_material,
    PSX_PG_bone,
)

from bpy.utils import register_classes_factory

register, unregister = register_classes_factory(_classes)
