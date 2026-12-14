from collections.abc import Iterable
from pathlib import Path
from typing import cast as typing_cast

import bpy
from bpy.props import StringProperty
from bpy.types import Context, Depsgraph, Material, Object, Operator, Scene
from bpy_extras.io_utils import ExportHelper
from psk_psa_py.psk.writer import write_psk_to_path

from ...shared.helpers import (
    PsxBoneCollection,
    get_collection_export_operator_from_context,
    get_psk_input_objects_for_collection,
    get_psk_input_objects_for_context,
    populate_bone_collection_list,
)
from ...shared.operators import PSK_OT_bone_collection_list_populate, PSK_OT_bone_collection_list_select_all
from ...shared.ui import draw_advanced_panel, draw_bone_filter_mode
from ..builder import (
    PskBuildOptions,
    build_psk,
    get_materials_for_mesh_objects,
)
from .properties import PSK_PG_export, PskExportMixin


def populate_material_name_list(depsgraph: Depsgraph, mesh_objects: Iterable[Object], material_list):
    materials = list(get_materials_for_mesh_objects(depsgraph, mesh_objects))

    # Order the mesh object materials by the order any existing entries in the material list.
    # This way, if the user has already set up the material list, we don't change the order.
    material_names = [x.material_name for x in material_list]
    materials = get_sorted_materials_by_names(materials, material_names)

    # Likewise, keep any export names that the user has already set.
    export_names = {x.material_name: x.export_name for x in material_list if x.export_name}

    material_list.clear()
    for index, material in enumerate(materials):
        m = material_list.add()
        m.material_name = material.name if material is not None else 'None'
        m.export_name = export_names.get(m.material_name, m.material_name)
        m.index = index


class PSK_OT_populate_material_name_list(Operator):
    bl_idname = 'psk.export_populate_material_name_list'
    bl_label = 'Populate Material Name List'
    bl_description = 'Populate the material name list from the objects that will be used in this export'
    bl_options = {'INTERNAL'}

    def execute(self, context):
        export_operator = get_collection_export_operator_from_context(context)
        if export_operator is None:
            self.report({'ERROR_INVALID_CONTEXT'}, 'No valid export operator found in context')
            return {'CANCELLED'}
        export_operator = typing_cast(PskExportMixin, export_operator)
        depsgraph = context.evaluated_depsgraph_get()
        assert context.collection
        input_objects = get_psk_input_objects_for_collection(context.collection)
        try:
            populate_material_name_list(
                depsgraph, [x.obj for x in input_objects.mesh_dfs_objects], export_operator.material_name_list
            )
        except RuntimeError as e:
            self.report({'ERROR_INVALID_CONTEXT'}, str(e))
            return {'CANCELLED'}
        return {'FINISHED'}


def material_list_names_search_cb(self, context: Context, edit_text: str):
    for material in bpy.data.materials:
        yield material.name


class PSK_OT_material_list_name_add(Operator):
    bl_idname = 'psk.export_material_name_list_item_add'
    bl_label = 'Add Material'
    bl_description = 'Add a material to the material name list (useful if you want to add a material slot that is not actually used in the mesh)'
    bl_options = {'INTERNAL'}

    name: StringProperty(search=material_list_names_search_cb, name='Material Name', default='None')

    def invoke(self, context, event):
        assert context.window_manager
        return context.window_manager.invoke_props_dialog(self)

    def execute(self, context):
        export_operator = get_collection_export_operator_from_context(context)
        if export_operator is None:
            self.report({'ERROR_INVALID_CONTEXT'}, 'No valid export operator found in context')
            return {'CANCELLED'}
        export_operator = typing_cast(PskExportMixin, export_operator)
        m = export_operator.material_name_list.add()
        m.material_name = self.name
        m.export_name = self.name
        m.index = len(export_operator.material_name_list) - 1
        return {'FINISHED'}


class PSK_OT_material_list_name_remove(Operator):
    bl_idname = 'psk.export_material_name_list_item_remove'
    bl_label = 'Remove Material'
    bl_description = 'Remove the selected material from the material name list'
    bl_options = {'INTERNAL'}

    @classmethod
    def poll(cls, context):
        export_operator = get_collection_export_operator_from_context(context)
        if export_operator is None:
            return False
        export_operator = typing_cast(PskExportMixin, export_operator)
        return 0 <= export_operator.material_name_list_index < len(export_operator.material_name_list)

    def execute(self, context):
        export_operator = get_collection_export_operator_from_context(context)
        if export_operator is None:
            self.report({'ERROR_INVALID_CONTEXT'}, 'No valid export operator found in context')
            return {'CANCELLED'}
        export_operator = typing_cast(PskExportMixin, export_operator)
        export_operator.material_name_list.remove(export_operator.material_name_list_index)
        export_operator.material_name_list_index = min(
            export_operator.material_name_list_index, max(len(export_operator.material_name_list) - 1, 0)
        )
        return {'FINISHED'}


class PSK_OT_material_list_move_up(Operator):
    bl_idname = 'psk.export_material_list_item_move_up'
    bl_label = 'Move Up'
    bl_options = {'INTERNAL'}
    bl_description = 'Move the selected material up one slot'

    @classmethod
    def poll(cls, context):
        pg = typing_cast(PSK_PG_export, context.scene.psk_export)
        return pg.material_name_list_index > 0

    def execute(self, context):
        pg = typing_cast(PSK_PG_export, context.scene.psk_export)
        pg.material_name_list.move(pg.material_name_list_index, pg.material_name_list_index - 1)
        pg.material_name_list_index -= 1
        return {'FINISHED'}


class PSK_OT_material_list_move_down(Operator):
    bl_idname = 'psk.export_material_list_item_move_down'
    bl_label = 'Move Down'
    bl_options = {'INTERNAL'}
    bl_description = 'Move the selected material down one slot'

    @classmethod
    def poll(cls, context):
        pg = typing_cast(PSK_PG_export, context.scene.psk_export)
        return pg.material_name_list_index < len(pg.material_name_list) - 1

    def execute(self, context):
        pg = typing_cast(PSK_PG_export, context.scene.psk_export)
        pg.material_name_list.move(pg.material_name_list_index, pg.material_name_list_index + 1)
        pg.material_name_list_index += 1
        return {'FINISHED'}


class PSK_OT_material_list_name_move_up(Operator):
    bl_idname = 'psk.export_material_name_list_item_move_up'
    bl_label = 'Move Up'
    bl_options = {'INTERNAL'}
    bl_description = 'Move the selected material name up one slot'

    @classmethod
    def poll(cls, context):
        export_operator = get_collection_export_operator_from_context(context)
        if export_operator is None:
            return False
        export_operator = typing_cast(PskExportMixin, export_operator)
        return export_operator.material_name_list_index > 0

    def execute(self, context):
        export_operator = get_collection_export_operator_from_context(context)
        if export_operator is None:
            self.report({'ERROR_INVALID_CONTEXT'}, 'No valid export operator found in context')
            return {'CANCELLED'}
        export_operator = typing_cast(PskExportMixin, export_operator)
        export_operator.material_name_list.move(
            export_operator.material_name_list_index, export_operator.material_name_list_index - 1
        )
        export_operator.material_name_list_index -= 1
        return {'FINISHED'}


class PSK_OT_material_list_name_move_down(Operator):
    bl_idname = 'psk.export_material_name_list_item_move_down'
    bl_label = 'Move Down'
    bl_options = {'INTERNAL'}
    bl_description = 'Move the selected material name down one slot'

    @classmethod
    def poll(cls, context):
        export_operator = get_collection_export_operator_from_context(context)
        if export_operator is None:
            return False
        export_operator = typing_cast(PskExportMixin, export_operator)
        return export_operator.material_name_list_index < len(export_operator.material_name_list) - 1

    def execute(self, context):
        export_operator = get_collection_export_operator_from_context(context)
        if export_operator is None:
            self.report({'ERROR_INVALID_CONTEXT'}, 'No valid export operator found in context')
            return {'CANCELLED'}
        export_operator = typing_cast(PskExportMixin, export_operator)
        export_operator.material_name_list.move(
            export_operator.material_name_list_index, export_operator.material_name_list_index + 1
        )
        export_operator.material_name_list_index += 1
        return {'FINISHED'}


def get_sorted_materials_by_names(
    materials: Iterable[Material | None], material_names: list[str]
) -> list[Material | None]:
    """
    Sorts the materials by the order of the material names list. Any materials not in the list will be appended to the
    end of the list in the order they are found. None materials (representing empty material slots) are always
    appended at the very end.

    @param materials: A list of materials to sort (can include None)
    @param material_names: A list of material names to sort by
    @return: A sorted list of materials (with None at the end if present)
    """
    materials = list(materials)
    has_none = None in materials
    materials = [m for m in materials if m is not None]

    materials_in_collection = [m for m in materials if m.name in material_names]
    materials_not_in_collection = [m for m in materials if m.name not in material_names]
    materials_in_collection = sorted(materials_in_collection, key=lambda x: material_names.index(x.name))

    result: list[Material | None] = []
    result.extend(materials_in_collection)
    result.extend(materials_not_in_collection)

    if has_none:
        result.append(None)

    return result


def get_psk_build_options_from_property_group(scene: Scene, pg: PskExportMixin) -> PskBuildOptions:
    options = PskBuildOptions()
    options.object_eval_state = pg.object_eval_state
    options.export_space = pg.export_space
    options.bone_filter_mode = pg.bone_filter_mode
    options.bone_collection_indices = [
        PsxBoneCollection(x.armature_object_name, x.armature_data_name, x.index)
        for x in pg.bone_collection_list
        if x.is_selected
    ]
    options.material_order_mode = pg.material_order_mode
    options.material_name_list = [(x.material_name, x.export_name) for x in pg.material_name_list]

    match pg.transform_source:
        case 'SCENE':
            transform_source = scene.psx_export
        case 'CUSTOM':
            transform_source = pg
        case _:
            assert False, f'Invalid transform source: {pg.transform_source}'

    options.scale = transform_source.scale
    options.forward_axis = transform_source.forward_axis
    options.up_axis = transform_source.up_axis
    options.should_export_vertex_normals = pg.should_export_vertex_normals
    options.should_trim_name_whitespace = pg.should_trim_name_whitespace

    return options


def get_psk_export_filepath(filepath: str, options: PskBuildOptions) -> str:
    """Returns the file path with the extension matching the format (`.pskx` if any extended data is exported)."""
    extension = '.pskx' if options.should_export_vertex_normals else '.psk'
    path = Path(filepath)
    if path.suffix.lower() in ('.psk', '.pskx') and path.suffix != extension:
        path = path.with_suffix(extension)
    elif path.suffix.lower() not in ('.psk', '.pskx'):
        path = path.with_name(path.name + extension)
    return str(path)


class PSK_OT_export_collection(Operator, ExportHelper, PskExportMixin):
    bl_idname = 'psk.export_collection'
    bl_label = 'Export'
    bl_options = {'INTERNAL'}
    filename_ext = '.psk'
    filter_glob: StringProperty(default='*.psk;*.pskx', options={'HIDDEN'})
    filepath: StringProperty(
        name='File Path',
        description='File path used for exporting the PSK file',
        maxlen=1024,
        default='',
        subtype='FILE_PATH',
    )
    collection: StringProperty(options={'HIDDEN'})

    def execute(self, context):
        collection = bpy.data.collections.get(self.collection, None)

        assert collection is not None
        assert context.scene is not None

        try:
            input_objects = get_psk_input_objects_for_collection(collection)
        except RuntimeError as e:
            self.report({'ERROR_INVALID_CONTEXT'}, str(e))
            return {'CANCELLED'}

        options = get_psk_build_options_from_property_group(context.scene, self)
        filepath = get_psk_export_filepath(str(Path(self.filepath).resolve()), options)

        try:
            result = build_psk(context, input_objects, options)
            for warning in result.warnings:
                self.report({'WARNING'}, warning)
            write_psk_to_path(result.psk, filepath, options.should_export_vertex_normals)
            if len(result.warnings) > 0:
                self.report({'WARNING'}, f'PSK export successful with {len(result.warnings)} warnings')
            else:
                self.report({'INFO'}, 'PSK export successful')
        except OSError as e:
            self.report({'ERROR'}, f'Failed to write PSK file ({filepath}): {e}')
            return {'CANCELLED'}
        except RuntimeError as e:
            self.report({'ERROR_INVALID_CONTEXT'}, str(e))
            return {'CANCELLED'}

        return {'FINISHED'}

    def draw(self, context: Context):
        layout = self.layout

        assert layout is not None

        flow = layout.grid_flow(row_major=True)
        flow.use_property_split = True
        flow.use_property_decorate = False

        # Mesh
        mesh_header, mesh_panel = layout.panel('Mesh', default_closed=False)
        mesh_header.label(text='Mesh', icon='MESH_DATA')
        if mesh_panel:
            flow = mesh_panel.grid_flow(row_major=True)
            flow.use_property_split = True
            flow.use_property_decorate = False
            flow.prop(self, 'object_eval_state', text='Data')

        # Bones
        bones_header, bones_panel = layout.panel('Bones', default_closed=False)
        bones_header.label(text='Bones', icon='BONE_DATA')
        if bones_panel:
            draw_bone_filter_mode(bones_panel, self, True)

            if self.bone_filter_mode == 'BONE_COLLECTIONS':
                row = bones_panel.row()
                rows = max(3, min(len(self.bone_collection_list), 10))
                row.template_list(
                    'PSX_UL_bone_collection_list',
                    '',
                    self,
                    'bone_collection_list',
                    self,
                    'bone_collection_list_index',
                    rows=rows,
                )
                col = row.column(align=True)
                col.operator(PSK_OT_bone_collection_list_populate.bl_idname, text='', icon='FILE_REFRESH')
                col.separator()
                op = col.operator(PSK_OT_bone_collection_list_select_all.bl_idname, text='', icon='CHECKBOX_HLT')
                op.is_selected = True
                op = col.operator(PSK_OT_bone_collection_list_select_all.bl_idname, text='', icon='CHECKBOX_DEHLT')
                op.is_selected = False

        # Materials
        materials_header, materials_panel = layout.panel('Materials', default_closed=False)
        materials_header.label(text='Materials', icon='MATERIAL')

        if materials_panel:
            flow = materials_panel.grid_flow(row_major=True)
            flow.use_property_split = True
            flow.use_property_decorate = False
            flow.prop(self, 'material_order_mode', text='Material Order')

            if self.material_order_mode == 'MANUAL':
                rows = max(3, min(len(self.material_name_list), 10))
                row = materials_panel.row()
                row.template_list(
                    'PSK_UL_material_names', '', self, 'material_name_list', self, 'material_name_list_index', rows=rows
                )
                col = row.column(align=True)
                col.operator(PSK_OT_populate_material_name_list.bl_idname, text='', icon='FILE_REFRESH')
                col.separator()
                col.operator(PSK_OT_material_list_name_move_up.bl_idname, text='', icon='TRIA_UP')
                col.operator(PSK_OT_material_list_name_move_down.bl_idname, text='', icon='TRIA_DOWN')
                col.separator()
                col.operator(PSK_OT_material_list_name_add.bl_idname, text='', icon='ADD')
                col.operator(PSK_OT_material_list_name_remove.bl_idname, text='', icon='REMOVE')

        # Transform
        transform_header, transform_panel = layout.panel('Transform', default_closed=False)
        transform_header.label(text='Transform', icon='DRIVER_TRANSFORM')
        if transform_panel:
            flow = transform_panel.grid_flow(row_major=True)
            flow.use_property_split = True
            flow.use_property_decorate = False
            flow.prop(self, 'export_space')
            flow.prop(self, 'transform_source')

            flow = transform_panel.grid_flow(row_major=True)
            flow.use_property_split = True
            flow.use_property_decorate = False

            match self.transform_source:
                case 'SCENE':
                    transform_source = context.scene.psx_export
                    flow.enabled = False
                case 'CUSTOM':
                    transform_source = self
                case _:
                    assert False, f'Invalid transform source: {self.transform_source}'

            flow.prop(transform_source, 'scale')
            flow.prop(transform_source, 'forward_axis')
            flow.prop(transform_source, 'up_axis')

        # Extended Format
        extended_format_header, extended_format_panel = layout.panel('Extended Format', default_closed=False)
        extended_format_header.label(text='Extended Format')
        if extended_format_panel:
            flow = extended_format_panel.grid_flow(row_major=True)
            flow.use_property_split = True
            flow.use_property_decorate = False
            flow.prop(self, 'should_export_vertex_normals', text='Vertex Normals')

        draw_advanced_panel(layout, self)


class PSK_OT_export(Operator, ExportHelper):
    bl_idname = 'psk.export'
    bl_label = 'Export'
    bl_options = {'INTERNAL', 'UNDO'}
    bl_description = 'Export selected meshes to PSK/PSKX'
    filename_ext = '.psk'
    filter_glob: StringProperty(default='*.psk;*.pskx', options={'HIDDEN'})
    filepath: StringProperty(
        name='File Path', description='File path used for exporting the PSK file', maxlen=1024, default=''
    )

    def invoke(self, context, event):
        try:
            input_objects = get_psk_input_objects_for_context(context)
        except RuntimeError as e:
            self.report({'ERROR_INVALID_CONTEXT'}, str(e))
            return {'CANCELLED'}

        pg = typing_cast(PSK_PG_export, context.scene.psk_export)

        populate_bone_collection_list(pg.bone_collection_list, input_objects.armature_objects)

        depsgraph = context.evaluated_depsgraph_get()

        try:
            populate_material_name_list(
                depsgraph, [x.obj for x in input_objects.mesh_dfs_objects], pg.material_name_list
            )
        except RuntimeError as e:
            self.report({'ERROR_INVALID_CONTEXT'}, str(e))
            return {'CANCELLED'}

        assert context.window_manager
        context.window_manager.fileselect_add(self)

        return {'RUNNING_MODAL'}

    def draw(self, context):
        layout = self.layout

        assert layout

        pg = typing_cast(PSK_PG_export, context.scene.psk_export)

        # Mesh
        mesh_header, mesh_panel = layout.panel('Mesh', default_closed=False)
        mesh_header.label(text='Mesh', icon='MESH_DATA')
        if mesh_panel:
            flow = mesh_panel.grid_flow(row_major=True)
            flow.use_property_split = True
            flow.use_property_decorate = False
            flow.prop(pg, 'object_eval_state', text='Data')

        # Bones
        bones_header, bones_panel = layout.panel('Bones', default_closed=False)
        bones_header.label(text='Bones', icon='BONE_DATA')
        if bones_panel:
            draw_bone_filter_mode(bones_panel, pg)
            if pg.bone_filter_mode == 'BONE_COLLECTIONS':
                row = bones_panel.row()
                rows = max(3, min(len(pg.bone_collection_list), 10))
                row.template_list(
                    'PSX_UL_bone_collection_list',
                    '',
                    pg,
                    'bone_collection_list',
                    pg,
                    'bone_collection_list_index',
                    rows=rows,
                )

        # Materials
        materials_header, materials_panel = layout.panel('Materials', default_closed=False)
        materials_header.label(text='Materials', icon='MATERIAL')
        if materials_panel:
            flow = materials_panel.grid_flow(row_major=True)
            flow.use_property_split = True
            flow.use_property_decorate = False
            flow.prop(pg, 'material_order_mode', text='Material Order')

            if pg.material_order_mode == 'MANUAL':
                row = materials_panel.row()
                rows = max(3, min(len(pg.bone_collection_list), 10))
                row.template_list(
                    'PSK_UL_material_names', '', pg, 'material_name_list', pg, 'material_name_list_index', rows=rows
                )
                col = row.column(align=True)
                col.operator(PSK_OT_material_list_move_up.bl_idname, text='', icon='TRIA_UP')
                col.operator(PSK_OT_material_list_move_down.bl_idname, text='', icon='TRIA_DOWN')

        # Transform
        transform_header, transform_panel = layout.panel('Transform', default_closed=False)
        transform_header.label(text='Transform')
        if transform_panel:
            flow = transform_panel.grid_flow(row_major=True)
            flow.use_property_split = True
            flow.use_property_decorate = False
            flow.prop(pg, 'export_space')
            flow.prop(pg, 'transform_source')

            flow = transform_panel.grid_flow(row_major=True)
            flow.use_property_split = True
            flow.use_property_decorate = False

            match pg.transform_source:
                case 'SCENE':
                    transform_source = context.scene.psx_export
                    flow.enabled = False
                case 'CUSTOM':
                    transform_source = pg
                case _:
                    assert False, f'Invalid transform source: {pg.transform_source}'

            flow.prop(transform_source, 'scale')
            flow.prop(transform_source, 'forward_axis')
            flow.prop(transform_source, 'up_axis')

        # Extended Format
        extended_format_header, extended_format_panel = layout.panel('Extended Format', default_closed=False)
        extended_format_header.label(text='Extended Format')
        if extended_format_panel:
            flow = extended_format_panel.grid_flow(row_major=True)
            flow.use_property_split = True
            flow.use_property_decorate = False
            flow.prop(pg, 'should_export_vertex_normals', text='Vertex Normals')

        draw_advanced_panel(layout, pg)

    def execute(self, context):
        pg = context.scene.psk_export

        assert context.scene

        input_objects = get_psk_input_objects_for_context(context)
        options = get_psk_build_options_from_property_group(context.scene, pg)

        filepath = get_psk_export_filepath(self.filepath, options)

        try:
            result = build_psk(context, input_objects, options)
            for warning in result.warnings:
                self.report({'WARNING'}, warning)
            write_psk_to_path(result.psk, filepath, options.should_export_vertex_normals)
            if len(result.warnings) > 0:
                self.report({'WARNING'}, f'PSK export successful with {len(result.warnings)} warnings')
            else:
                self.report({'INFO'}, 'PSK export successful')
        except OSError as e:
            self.report({'ERROR'}, f'Failed to write PSK file ({filepath}): {e}')
            return {'CANCELLED'}
        except RuntimeError as e:
            self.report({'ERROR_INVALID_CONTEXT'}, str(e))
            return {'CANCELLED'}

        return {'FINISHED'}


_classes = (
    PSK_OT_material_list_move_up,
    PSK_OT_material_list_move_down,
    PSK_OT_export,
    PSK_OT_export_collection,
    PSK_OT_populate_material_name_list,
    PSK_OT_material_list_name_move_up,
    PSK_OT_material_list_name_move_down,
    PSK_OT_material_list_name_add,
    PSK_OT_material_list_name_remove,
)

from bpy.utils import register_classes_factory

register, unregister = register_classes_factory(_classes)
