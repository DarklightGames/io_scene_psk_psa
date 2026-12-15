from typing import cast as typing_cast

import sys

from bpy.props import BoolProperty, EnumProperty, FloatProperty
from bpy.types import Operator

from .bone_orientation import get_selected_bone_names, restore_armature

from .helpers import (
    get_collection_export_operator_from_context,
    get_psk_input_objects_for_collection,
    populate_bone_collection_list,
)
from .types import PsxBoneExportMixin


class PSK_OT_bone_collection_list_populate(Operator):
    bl_idname = 'psk.bone_collection_list_populate'
    bl_label = 'Populate Bone Collection List'
    bl_description = 'Populate the bone collection list from the armature that will be used in this collection export'
    bl_options = {'INTERNAL'}

    def execute(self, context):
        export_operator = get_collection_export_operator_from_context(context)
        if export_operator is None:
            self.report({'ERROR_INVALID_CONTEXT'}, 'No valid export operator found in context')
            return {'CANCELLED'}
        if context.collection is None:
            self.report({'ERROR_INVALID_CONTEXT'}, 'No active collection')
            return {'CANCELLED'}
        try:
            input_objects = get_psk_input_objects_for_collection(context.collection)
        except RuntimeError as e:
            self.report({'ERROR_INVALID_CONTEXT'}, str(e))
            return {'CANCELLED'}
        if not input_objects.armature_objects:
            self.report({'ERROR_INVALID_CONTEXT'}, 'No armature modifiers found on mesh objects')
            return {'CANCELLED'}
        export_operator = typing_cast(PsxBoneExportMixin, export_operator)

        # Save and restore the selected status of the bones collections.
        selected_status: dict[int, bool] = dict()
        for bone_collection in export_operator.bone_collection_list:
            selected_status[hash(bone_collection)] = bone_collection.is_selected

        populate_bone_collection_list(export_operator.bone_collection_list, input_objects.armature_objects)

        for bone_collection in export_operator.bone_collection_list:
            bone_collection.is_selected = selected_status.get(hash(bone_collection), False)

        return {'FINISHED'}


class PSK_OT_bone_collection_list_select_all(Operator):
    bl_idname = 'psk.bone_collection_list_select_all'
    bl_label = 'Select All'
    bl_description = 'Select all bone collections'
    bl_options = {'INTERNAL'}

    is_selected: BoolProperty(default=True)

    def execute(self, context):
        export_operator = get_collection_export_operator_from_context(context)
        if export_operator is None:
            self.report({'ERROR_INVALID_CONTEXT'}, 'No valid export operator found in context')
            return {'CANCELLED'}
        export_operator = typing_cast(PsxBoneExportMixin, export_operator)
        for item in export_operator.bone_collection_list:
            item.is_selected = self.is_selected
        return {'FINISHED'}


def _has_animation_data(armature_object) -> bool:
    animation_data = armature_object.animation_data
    return animation_data is not None and (animation_data.action is not None or len(animation_data.nla_tracks) > 0)


class PSK_OT_restore_original_transform(Operator):
    bl_idname = 'psk.restore_original_transform'
    bl_label = 'Restore Original Transform'
    bl_description = (
        'Restore the bones to the orientation (and, optionally, the position) that they had when they were imported.\n\n'
        'Exports are unaffected, since the original orientation is what is exported'
    )
    bl_options = {'REGISTER', 'UNDO'}

    scope: EnumProperty(
        name='Bones',
        items=(
            ('SELECTED', 'Selected', 'Restore the selected bones'),
            ('ACTIVE', 'Active', 'Restore the active bone'),
            ('ALL', 'All', 'Restore all the bones'),
        ),
        default='SELECTED',
    )
    should_restore_position: BoolProperty(
        name='Restore Position',
        default=True,
        description='Also move the heads of the bones back to where they were when they were imported',
    )
    length_mode: EnumProperty(
        name='Length',
        items=(
            ('FIXED', 'Fixed', 'The bones are given the bone length set below'),
            ('KEEP', 'Keep Current', 'The bones keep the length that they have'),
        ),
        default='FIXED',
    )
    bone_length: FloatProperty(
        default=1.0,
        min=sys.float_info.epsilon,
        step=100,
        soft_min=1.0,
        name='Bone Length',
        subtype='DISTANCE',
    )

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return obj is not None and obj.type == 'ARMATURE' and obj.data is not None and len(obj.data.bones) > 0

    def _get_names(self, armature_object) -> list[str]:
        match self.scope:
            case 'ALL':
                return [x.name for x in armature_object.data.bones]
            case 'ACTIVE':
                active_bone = armature_object.data.bones.active
                return [] if active_bone is None else [active_bone.name]
            case _:
                return get_selected_bone_names(armature_object)

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self)

    def draw(self, context):
        layout = self.layout
        assert layout
        layout.use_property_split = True
        layout.use_property_decorate = False
        layout.prop(self, 'scope')
        layout.prop(self, 'should_restore_position')
        layout.prop(self, 'length_mode')
        if self.length_mode == 'FIXED':
            layout.prop(self, 'bone_length')
        armature_object = context.active_object
        if armature_object is not None and _has_animation_data(armature_object):
            layout.label(text='Animations may play back differently.', icon='ERROR')

    def execute(self, context):
        armature_object = context.active_object
        assert armature_object
        names = self._get_names(armature_object)
        if len(names) == 0:
            self.report({'WARNING'}, 'No bones to restore')
            return {'CANCELLED'}
        restored_count = restore_armature(
            armature_object,
            names,
            self.should_restore_position,
            self.bone_length if self.length_mode == 'FIXED' else None,
        )
        if restored_count == 0:
            self.report({'WARNING'}, 'None of the bones have a recorded original orientation')
            return {'CANCELLED'}
        if _has_animation_data(armature_object):
            self.report(
                {'WARNING'},
                'The armature has animation data. The keys were made for the previous orientation of the bones, so '
                'the animations may play back differently',
            )
        return {'FINISHED'}


_classes = (
    PSK_OT_restore_original_transform,
    PSK_OT_bone_collection_list_populate,
    PSK_OT_bone_collection_list_select_all,
)
from bpy.utils import register_classes_factory

register, unregister = register_classes_factory(_classes)
