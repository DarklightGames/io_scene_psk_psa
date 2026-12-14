from bpy.props import (
    BoolProperty,
    CollectionProperty,
    EnumProperty,
    IntProperty,
    StringProperty,
)
from bpy.types import PropertyGroup

from ...shared.types import (
    ExportSpaceMixin,
    PsxBoneExportMixin,
    TransformMixin,
    TransformSourceMixin,
    trim_name_whitespace_property,
)

object_eval_state_items = (
    ('EVALUATED', 'Evaluated', 'Use data from fully evaluated object'),
    ('ORIGINAL', 'Original', 'Use data from original object with no modifiers applied'),
)

material_order_mode_items = (
    ('AUTOMATIC', 'Automatic', 'Automatically order materials'),
    ('MANUAL', 'Manual', 'Manually arrange and rename materials'),
)


class PSK_PG_material_name_list_item(PropertyGroup):
    material_name: StringProperty()
    export_name: StringProperty(
        name='Export Name',
        description='The name of the material in the exported file. If empty, the material name is used',
    )
    index: IntProperty()


def _update_extended_data_property(self, context):
    # Update the file extension shown in the file browser so that the user can see the change in real-time.
    # The active operator is reached via the file browser space, since `context.active_operator` is not reliable here.
    space_data = getattr(context, 'space_data', None)
    if space_data is None or space_data.type != 'FILE_BROWSER':
        return
    operator = space_data.active_operator
    if operator is None or not hasattr(operator, 'filename_ext'):
        return
    operator.filename_ext = '.pskx' if self.should_export_vertex_normals else '.psk'


class PskExportMixin(ExportSpaceMixin, TransformMixin, PsxBoneExportMixin, TransformSourceMixin):
    object_eval_state: EnumProperty(items=object_eval_state_items, name='Object Evaluation State', default='EVALUATED')
    material_order_mode: EnumProperty(
        name='Material Order',
        description='The order in which to export the materials',
        items=material_order_mode_items,
        default='AUTOMATIC',
    )
    material_name_list: CollectionProperty(type=PSK_PG_material_name_list_item)
    material_name_list_index: IntProperty(default=0)
    should_export_vertex_normals: BoolProperty(
        name='Export Vertex Normals',
        default=False,
        description='Export the VTXNORMS section. The file will be exported as a PSKX file',
        update=_update_extended_data_property,
    )
    should_trim_name_whitespace: trim_name_whitespace_property('Remove leading and trailing whitespace from bone names')


class PSK_PG_export(PropertyGroup, PskExportMixin):
    pass


_classes = (
    PSK_PG_material_name_list_item,
    PSK_PG_export,
)

from bpy.utils import register_classes_factory

register, unregister = register_classes_factory(_classes)
