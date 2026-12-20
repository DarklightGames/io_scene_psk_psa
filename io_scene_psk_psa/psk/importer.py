from typing import cast as typing_cast

import bmesh
import bpy
import numpy as np
from bpy.types import (
    Armature,
    ArmatureModifier,
    Context,
    FloatColorAttribute,
    Object,
    VertexGroup,
)
from mathutils import Matrix, Quaternion, Vector
from psk_psa_py.psk.data import Psk
from psk_psa_py.shared.data import PsxBone

from ..shared.bone_orientation import (
    capture_psk_rotations,
    reorient_edit_bones,
    store_original_transforms,
)
from ..shared.helpers import decode_psx_name, get_psx_names, is_bdk_addon_loaded
from .properties import poly_flags_to_triangle_type_and_bit_flags


class PskImportOptions:
    def __init__(self):
        self.should_import_mesh = True
        self.should_reuse_materials = True
        self.should_import_vertex_colors = True
        self.vertex_color_space = 'SRGB'
        self.should_import_vertex_normals = True
        self.should_import_extra_uvs = True
        self.should_import_armature = True
        self.should_import_shape_keys = True
        self.bone_length = 1.0
        self.bone_orientation = 'ALIGN_TO_CHILDREN'
        self.should_connect_bones = False
        self.bone_length_mode = 'AUTOMATIC'
        self.should_import_materials = True
        self.scale = 1.0
        self.bdk_repository_id: str | None = None
        self.should_import_smoothing_groups = True
        self.should_trim_name_whitespace = True


class ImportBone:
    """
    Intermediate bone type for the purpose of construction.
    """

    def __init__(self, index: int, psk_bone: PsxBone):
        self.index: int = index
        self.psk_bone: PsxBone = psk_bone
        self.parent: ImportBone | None = None
        self.local_rotation: Quaternion = Quaternion()
        self.local_translation: Vector = Vector()
        self.world_rotation_matrix: Matrix = Matrix()
        self.world_matrix: Matrix = Matrix()
        self.original_rotation: Quaternion = Quaternion()
        self.original_location: Vector = Vector()
        self.post_rotation: Quaternion = Quaternion()


class PskImportResult:
    def __init__(self):
        self.warnings: list[str] = []
        self.armature_object: Object | None = None
        self.mesh_object: Object | None = None

    @property
    def root_object(self) -> Object:
        return self.armature_object if self.armature_object is not None else self.mesh_object


def import_psk(psk: Psk, context: Context, name: str, options: PskImportOptions) -> PskImportResult:
    result = PskImportResult()
    armature_object = None
    mesh_object = None

    assert context.scene
    assert bpy.context.view_layer

    # Decode the bone names up-front so that both the bones and the vertex groups use the same names, and so that any
    # name clashes are reported before anything is created.
    bone_names = get_psx_names((x.name for x in psk.bones), options.should_trim_name_whitespace, 'bone')

    if options.should_import_armature:
        # Armature
        armature_data = bpy.data.armatures.new(name)
        armature_object = bpy.data.objects.new(name, armature_data)
        armature_object.show_in_front = True

        context.scene.collection.objects.link(armature_object)

        try:
            bpy.ops.object.mode_set(mode='OBJECT')
        except:
            pass

        armature_object.select_set(state=True)
        bpy.context.view_layer.objects.active = armature_object

        bpy.ops.object.mode_set(mode='EDIT')

        import_bones: list[ImportBone] = []

        for bone_index, psk_bone in enumerate(psk.bones):
            import_bone = ImportBone(bone_index, psk_bone)
            psk_bone.parent_index = max(0, psk_bone.parent_index)
            import_bone.local_rotation = Quaternion(tuple(psk_bone.rotation))
            import_bone.local_translation = Vector(tuple(psk_bone.location))
            if psk_bone.parent_index == 0 and bone_index == 0:
                import_bone.world_rotation_matrix = import_bone.local_rotation.to_matrix()
                import_bone.world_matrix = Matrix.Translation(import_bone.local_translation)
            import_bones.append(import_bone)

        for bone_index, bone in enumerate(import_bones):
            if bone.psk_bone.parent_index == 0 and bone_index == 0:
                continue
            parent = import_bones[bone.psk_bone.parent_index]
            bone.parent = parent
            bone.world_matrix = parent.world_rotation_matrix.to_4x4()
            translation = bone.local_translation.copy()
            translation.rotate(parent.world_rotation_matrix)
            bone.world_matrix.translation = parent.world_matrix.translation + translation
            bone.world_rotation_matrix = bone.local_rotation.conjugated().to_matrix()
            bone.world_rotation_matrix.rotate(parent.world_rotation_matrix)

        # Create all the bones up-front.
        # This allows us to set up the parent-child relationships properly even if the parent bone comes after the child bone in the PSK file.
        for import_bone in import_bones:
            armature_data.edit_bones.new(bone_names[import_bone.index])

        for import_bone in import_bones:
            edit_bone = armature_data.edit_bones[import_bone.index]

            if import_bone.parent is not None:
                edit_bone.parent = armature_data.edit_bones[import_bone.psk_bone.parent_index]
            else:
                import_bone.local_rotation.conjugate()

            edit_bone.tail = Vector((0.0, options.bone_length, 0.0))
            edit_bone_matrix = import_bone.local_rotation.conjugated()
            edit_bone_matrix.rotate(import_bone.world_matrix)
            edit_bone_matrix = edit_bone_matrix.to_matrix().to_4x4()
            edit_bone_matrix.translation = import_bone.world_matrix.translation
            edit_bone.matrix = edit_bone_matrix

        # Bones that don't point at a child look nothing like a regular rig, so (unless told otherwise) point them at their
        # children. The original orientation is remembered so that animations remain compatible with the PSK.
        psk_rotations = capture_psk_rotations(armature_data)
        if options.bone_orientation == 'ALIGN_TO_CHILDREN':
            reorient_edit_bones(
                armature_data,
                psk_rotations,
                options.bone_length,
                options.bone_length_mode,
                options.should_connect_bones,
            )

    # Mesh
    if options.should_import_mesh:
        mesh_data = bpy.data.meshes.new(name)
        mesh_object = bpy.data.objects.new(name, mesh_data)

        # Materials
        if options.should_import_materials:
            for material_index, psk_material in enumerate(psk.materials):
                material_name = decode_psx_name(psk_material.name)
                material = None

                if options.should_reuse_materials and material_name in bpy.data.materials:
                    # Material already exists, just re-use it.
                    material = bpy.data.materials[material_name]
                elif is_bdk_addon_loaded() and psk.has_material_references:
                    # Material does not yet exist, and we have the BDK addon installed.
                    # Attempt to load it using BDK addon's operator.
                    material_reference = psk.material_references[material_index]
                    repository_id = options.bdk_repository_id if options.bdk_repository_id is not None else ''
                    if material_reference and bpy.ops.bdk.link_material(
                        reference=material_reference, repository_id=repository_id
                    ) == {'FINISHED'}:
                        material = bpy.data.materials[material_name]

                if material is None:
                    # Material was unable to be loaded, so just create a blank material.
                    material = bpy.data.materials.new(material_name)
                    mesh_triangle_type, mesh_triangle_bit_flags = poly_flags_to_triangle_type_and_bit_flags(
                        psk_material.poly_flags
                    )
                    material.psk.mesh_triangle_type = mesh_triangle_type
                    material.psk.mesh_triangle_bit_flags = mesh_triangle_bit_flags

                mesh_data.materials.append(material)

        # Vertices
        mesh_data.vertices.add(len(psk.points))
        mesh_data.vertices.foreach_set('co', np.frombuffer(b''.join(psk.points), dtype=np.float32))
        bm = bmesh.new()
        bm.from_mesh(mesh_data)
        bm.verts.ensure_lookup_table()
        bm_verts = bm.verts

        # The wedge indices of each face's corners, in the order that the corners are added to the mesh.
        face_corner_wedge_indices = np.array([face.wedge_indices for face in psk.faces], dtype=np.int64).reshape(-1, 3)[
            :, ::-1
        ]
        wedge_point_indices = np.array([wedge.point_index for wedge in psk.wedges], dtype=np.int64)
        face_point_indices = wedge_point_indices[face_corner_wedge_indices].tolist()

        # Faces
        # NOTE: We discard faces if they are not able to be added to the mesh for a variety of reasons.
        # We want to create a copy of *only* the valid faces and operate on those further downstream.
        valid_face_indices: list[int] = []
        invalid_face_count = 0
        for face_index, (face, (a, b, c)) in enumerate(zip(psk.faces, face_point_indices)):
            try:
                bm_face = bm.faces.new((bm_verts[a], bm_verts[b], bm_verts[c]))
            except ValueError:
                # This happens for two reasons:
                # 1. Two or more of the face's points are the same. (i.e, point indices of [0, 0, 1])
                # 2. The face is a duplicate of another face. (i.e., point indices of [0, 1, 2] and [0, 1, 2])
                # TODO: if we can pre-prune this list, that would be much cheaper.
                invalid_face_count += 1
                continue

            bm_face.material_index = face.material_index
            valid_face_indices.append(face_index)

        # The wedge index of each face corner of the mesh.
        corner_wedge_indices = face_corner_wedge_indices[valid_face_indices].ravel()

        if invalid_face_count > 0:
            result.warnings.append(f'Discarded {invalid_face_count} invalid face(s).')

        bm.to_mesh(mesh_data)

        # Texture Coordinates
        uv_layer_data = np.array([(wedge.u, wedge.v) for wedge in psk.wedges], dtype=np.float32).reshape(-1, 2)
        uv_layer_data = uv_layer_data[corner_wedge_indices]
        uv_layer_data[:, 1] = 1.0 - uv_layer_data[:, 1]
        uv_layer = mesh_data.uv_layers.new(name='UVMap')
        uv_layer.uv.foreach_set('vector', uv_layer_data.ravel())

        # Extra UVs
        if psk.has_extra_uvs and options.should_import_extra_uvs:
            for extra_uv_index, extra_uvs in enumerate(psk.extra_uvs):
                uv_layer_data = np.frombuffer(b''.join(extra_uvs), dtype=np.float32).reshape(-1, 2)
                uv_layer_data = uv_layer_data[corner_wedge_indices]
                uv_layer_data[:, 1] = 1.0 - uv_layer_data[:, 1]
                uv_layer = mesh_data.uv_layers.new(name=f'EXTRAUV{extra_uv_index}')
                uv_layer.uv.foreach_set('vector', uv_layer_data.ravel())

        # Vertex Colors
        if psk.has_vertex_colors and options.should_import_vertex_colors:
            psk_vertex_colors = np.frombuffer(b''.join(psk.vertex_colors), dtype=np.uint8).reshape(-1, 4) / 255.0

            # Convert vertex colors to sRGB if necessary.
            if options.vertex_color_space == 'SRGBA':
                rgb = psk_vertex_colors[:, :3]
                psk_vertex_colors[:, :3] = np.where(
                    rgb > 0.0031308, 1.055 * np.power(rgb, 1.0 / 2.4) - 0.055, 12.92 * rgb
                )

            # Map the PSK vertex colors to the face corners.
            face_corner_colors = psk_vertex_colors[corner_wedge_indices]

            # Create the vertex color attribute.
            face_corner_color_attribute = mesh_data.attributes.new(
                name='VERTEXCOLOR', type='FLOAT_COLOR', domain='CORNER'
            )
            face_corner_color_attribute = typing_cast(FloatColorAttribute, face_corner_color_attribute)
            face_corner_color_attribute.data.foreach_set('color', face_corner_colors.ravel())

        # Vertex Normals
        if psk.has_vertex_normals and options.should_import_vertex_normals:
            mesh_data.polygons.foreach_set('use_smooth', [True] * len(mesh_data.polygons))
            normals = np.frombuffer(b''.join(psk.vertex_normals), dtype=np.float32).reshape(-1, 3)
            mesh_data.normals_split_custom_set_from_vertices(normals.tolist())
        else:
            mesh_data.shade_smooth()

        bm.normal_update()
        bm.free()

        # Weights
        weights = np.frombuffer(
            b''.join(psk.weights), dtype=[('weight', '<f4'), ('point_index', '<i4'), ('bone_index', '<i4')]
        )
        vertex_groups: list[VertexGroup | None] = [None] * len(psk.bones)
        for bone_index in np.unique(weights['bone_index']).tolist():
            vertex_groups[bone_index] = mesh_object.vertex_groups.new(name=bone_names[bone_index])

        # Add the weights in runs that share a bone and a weight, since adding them one at a time is slow.
        weights = weights[np.lexsort((weights['weight'], weights['bone_index']))]
        run_starts = np.flatnonzero((np.diff(weights['bone_index']) != 0) | (np.diff(weights['weight']) != 0)) + 1
        for run in np.split(weights, run_starts) if len(weights) > 0 else []:
            vertex_groups[run['bone_index'][0]].add(run['point_index'].tolist(), float(run['weight'][0]), 'ADD')

        # Morphs (Shape Keys)
        if options.should_import_shape_keys:
            morph_data_iterator = iter(psk.morph_data)

            if psk.has_morph_data:
                mesh_object.shape_key_add(name='MORPH_BASE', from_mix=False)

            for morph_info in psk.morph_infos:
                shape_key = mesh_object.shape_key_add(name=decode_psx_name(morph_info.name), from_mix=False)
                shape_key.value = 0.0

                for _ in range(morph_info.vertex_count):
                    morph_data = next(morph_data_iterator)
                    x, y, z = morph_data.position_delta
                    shape_key.data[morph_data.point_index].co += Vector((x, -y, z))

        context.scene.collection.objects.link(mesh_object)

        # Add armature modifier to our mesh object.
        if options.should_import_armature:
            armature_modifier = mesh_object.modifiers.new(name='Armature', type='ARMATURE')
            armature_modifier = typing_cast(ArmatureModifier, armature_modifier)
            armature_modifier.object = armature_object
            mesh_object.parent = armature_object

    root_object = armature_object if options.should_import_armature else mesh_object
    assert root_object
    root_object.scale = (options.scale, options.scale, options.scale)

    try:
        bpy.ops.object.mode_set(mode='OBJECT')
    except:
        pass

    if armature_object is not None:
        armature_data = typing_cast(Armature, armature_object.data)
        store_original_transforms(armature_data, psk_rotations)

    result.armature_object = armature_object
    result.mesh_object = mesh_object

    return result
