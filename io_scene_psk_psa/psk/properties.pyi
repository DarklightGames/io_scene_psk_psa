class PSX_PG_material:
    mesh_triangle_type: str
    mesh_triangle_bit_flags: set[str]

class PSX_PG_bone:
    original_rotation: tuple[float, float, float, float]
    original_head: tuple[float, float, float]

class PskImportMixin:
    should_import_vertex_colors: bool
    vertex_color_space: str
    should_import_vertex_normals: bool
    should_import_extra_uvs: bool
    components: str
    should_import_mesh: bool
    should_import_materials: bool
    should_import_armature: bool
    bone_length: float
    bone_orientation: str
    should_connect_bones: bool
    bone_length_mode: str
    should_import_shape_keys: bool
    scale: float
    should_trim_name_whitespace: bool
    bdk_repository_id: str

def triangle_type_and_bit_flags_to_poly_flags(mesh_triangle_type: str, mesh_triangle_bit_flags: set[str]) -> int: ...
def poly_flags_to_triangle_type_and_bit_flags(poly_flags: int) -> tuple[str, set[str]]: ...
