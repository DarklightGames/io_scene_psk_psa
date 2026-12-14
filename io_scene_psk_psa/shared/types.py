from collections.abc import Iterable, Sized
from typing import Generic, TypeVar

import bpy
from bpy.props import BoolProperty, CollectionProperty, EnumProperty, FloatProperty, IntProperty, StringProperty
from bpy.types import AnyType, Context, Panel, PropertyGroup, UILayout, UIList

T = TypeVar('T')


# Don't actually use this, this is just for typing.
class BpyCollectionProperty(Generic[T], Iterable[T], Sized):
    def add(self) -> T:
        return T()  # type: ignore

    def clear(self) -> None:
        pass

    def move(self, src_index: int, dst_index: int):
        pass

    def remove(self, index: int):
        pass


class PSX_UL_bone_collection_list(UIList):
    def draw_item(
        self,
        context: Context,
        layout: UILayout,
        data: AnyType,
        item: AnyType,
        icon: int,
        active_data: AnyType,
        active_property: str,
        index: int = 0,
        flt_flag: int = 0,
    ):
        row = layout.row()

        row.prop(item, 'is_selected', text=item.name)
        row.label(text=str(item.count), icon='BONE_DATA')

        armature_object = bpy.data.objects.get(item.armature_object_name, None)
        if armature_object is None:
            row.label(icon='ERROR')
        else:
            row.label(text=armature_object.name, icon='ARMATURE_DATA')


class PSX_PG_bone_collection_list_item(PropertyGroup):
    armature_object_name: StringProperty()
    armature_data_name: StringProperty()
    name: StringProperty()
    index: IntProperty()
    count: IntProperty()
    is_selected: BoolProperty(default=False)

    def __hash__(self) -> int:
        return hash(f'{self.name}/{self.armature_object_name}/{self.armature_data_name}')


class PSX_PG_action_export(PropertyGroup):
    group: StringProperty(name='Group', description='The group of the sequence', maxlen=64)
    compression_ratio: FloatProperty(
        name='Compression Ratio',
        default=1.0,
        min=0.0,
        max=1.0,
        subtype='FACTOR',
        description='The key sampling ratio of the exported sequence.\n\nA compression ratio of 1.0 will export all frames, while a compression ratio of 0.5 will export half of the frames',
    )
    key_quota: IntProperty(
        name='Key Quota', default=0, min=1, description='The minimum number of frames to be exported'
    )
    fps: FloatProperty(name='FPS', default=30.0, min=0.0, description='The frame rate of the exported sequence')


class PSX_PT_action(Panel):
    bl_idname = 'PSX_PT_action'
    bl_label = 'PSA Export'
    bl_space_type = 'DOPESHEET_EDITOR'
    bl_region_type = 'UI'
    bl_context = 'action'
    bl_category = 'Action'

    @classmethod
    def poll(cls, context: 'Context'):
        return (
            context.active_object is not None
            and context.active_object.type == 'ARMATURE'
            and context.active_action is not None
        )

    def draw(self, context: 'Context'):
        action = context.active_action
        layout = self.layout
        assert layout is not None
        flow = layout.grid_flow(columns=1)
        flow.use_property_split = True
        flow.use_property_decorate = False
        psa_export = action.psa_export
        assert psa_export
        flow.prop(psa_export, 'compression_ratio')
        flow.prop(psa_export, 'key_quota')
        flow.prop(psa_export, 'fps')
        flow.prop(psa_export, 'group', placeholder='Group')


bone_filter_mode_items = (
    ('ALL', 'All', 'All bones will be exported'),
    (
        'BONE_COLLECTIONS',
        'Bone Collections',
        'Only bones belonging to the selected bone collections and their ancestors will be exported',
    ),
)

axis_identifiers = ('X', 'Y', 'Z', '-X', '-Y', '-Z')
forward_items = (
    ('X', 'X Forward', ''),
    ('Y', 'Y Forward', ''),
    ('Z', 'Z Forward', ''),
    ('-X', '-X Forward', ''),
    ('-Y', '-Y Forward', ''),
    ('-Z', '-Z Forward', ''),
)

up_items = (
    ('X', 'X Up', ''),
    ('Y', 'Y Up', ''),
    ('Z', 'Z Up', ''),
    ('-X', '-X Up', ''),
    ('-Y', '-Y Up', ''),
    ('-Z', '-Z Up', ''),
)


def forward_axis_update(self, context):
    if self.forward_axis == self.up_axis:
        # Automatically set the up axis to the next available axis
        self.up_axis = next((axis for axis in axis_identifiers if axis != self.forward_axis), 'Z')


def up_axis_update(self, context):
    if self.up_axis == self.forward_axis:
        # Automatically set the forward axis to the next available axis
        self.forward_axis = next((axis for axis in axis_identifiers if axis != self.up_axis), 'X')


class AxisMixin:
    forward_axis: EnumProperty(name='Forward', items=forward_items, default='X', update=forward_axis_update)
    up_axis: EnumProperty(name='Up', items=up_items, default='Z', update=up_axis_update)


class TransformMixin(AxisMixin):
    scale: FloatProperty(
        name='Scale',
        default=1.0,
        description='Scale factor to apply to all location data',
        soft_min=0.0,
        soft_max=100.0,
    )


export_space_items = [
    ('WORLD', 'World', 'Export in world space'),
    (
        'ARMATURE',
        'Armature',
        'Export in the object space of the armature.\n\nWhen exporting animations, this is the selected Armature. Otherwise, it is the root armature',
    ),
    ('ROOT', 'Root', 'Export in the space of the root bone'),
]


def trim_name_whitespace_property(description: str):
    """
    Creates the property that controls whether leading and trailing whitespace is trimmed from names.
    Each operator supplies its own description, since the kinds of names involved differ (e.g., PSK has no sequences).
    """
    return BoolProperty(
        name='Trim Whitespace',
        default=True,
        options=set(),
        description=description,
    )


class ExportSpaceMixin:
    export_space: EnumProperty(name='Export Space', items=export_space_items, default='WORLD')


transform_source_items = (
    ('SCENE', 'Scene', 'Use the scene transform settings'),
    ('CUSTOM', 'Custom', 'Use custom transform settings'),
)


class TransformSourceMixin:
    transform_source: EnumProperty(items=transform_source_items, name='Transform Source', default='SCENE')


class PsxBoneExportMixin:
    bone_filter_mode: EnumProperty(
        name='Bone Filter',
        options=set(),
        description='',
        items=bone_filter_mode_items,
    )
    bone_collection_list: CollectionProperty(type=PSX_PG_bone_collection_list_item)
    bone_collection_list_index: IntProperty(default=0, name='', description='')


class PSX_PG_scene_export(PropertyGroup, TransformMixin):
    pass


_classes = (
    PSX_PG_scene_export,
    PSX_PG_action_export,
    PSX_PG_bone_collection_list_item,
    PSX_UL_bone_collection_list,
    PSX_PT_action,
)

from bpy.utils import register_classes_factory

register, unregister = register_classes_factory(_classes)
