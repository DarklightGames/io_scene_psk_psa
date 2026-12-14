from math import degrees

from bpy.types import Panel
from mathutils import Quaternion

from ..shared.operators import PSK_OT_reorient_bones


class PSK_PT_material(Panel):
    bl_label = 'PSK Material'
    bl_idname = 'PSK_PT_material'
    bl_space_type = 'PROPERTIES'
    bl_region_type = 'WINDOW'
    bl_context = 'material'
    bl_options = {'DEFAULT_CLOSED'}

    @classmethod
    def poll(cls, context):
        return context.material is not None

    def draw(self, context):
        layout = self.layout
        assert layout is not None
        layout.use_property_split = True
        layout.use_property_decorate = False
        material = context.material
        layout.prop(material.psk, 'mesh_triangle_type')
        col = layout.column()
        col.prop(material.psk, 'mesh_triangle_bit_flags', expand=True, text='Flags')


class PSK_PT_bone(Panel):
    bl_label = 'PSK Bone'
    bl_idname = 'PSK_PT_bone'
    bl_space_type = 'PROPERTIES'
    bl_region_type = 'WINDOW'
    bl_context = 'bone'
    bl_options = {'DEFAULT_CLOSED'}

    @classmethod
    def poll(cls, context):
        return context.bone is not None

    def draw(self, context):
        layout = self.layout
        assert layout is not None
        layout.use_property_split = True
        layout.use_property_decorate = False
        bone = context.bone
        layout.prop(bone.psk, 'rotation_offset')
        # The offset is stored as a quaternion, which isn't very readable, so also show it as Euler angles.
        euler = Quaternion(tuple(bone.psk.rotation_offset)).normalized().to_euler()
        col = layout.column()
        col.enabled = False
        col.label(text='Euler: ' + ', '.join(f'{degrees(angle):.2f}°' for angle in euler))
        layout.prop(bone.psk, 'original_head')
        operator = layout.operator(PSK_OT_reorient_bones.bl_idname, text='Restore Original', icon='LOOP_BACK')
        operator.scope = 'ACTIVE'


class PSK_PT_armature(Panel):
    bl_label = 'PSK Armature'
    bl_idname = 'PSK_PT_armature'
    bl_space_type = 'PROPERTIES'
    bl_region_type = 'WINDOW'
    bl_context = 'data'
    bl_options = {'DEFAULT_CLOSED'}

    @classmethod
    def poll(cls, context):
        return context.armature is not None

    def draw(self, context):
        layout = self.layout
        assert layout is not None
        layout.operator(PSK_OT_reorient_bones.bl_idname, text='Restore Original Orientation', icon='LOOP_BACK')


_classes = (
    PSK_PT_material,
    PSK_PT_bone,
    PSK_PT_armature,
)

from bpy.utils import register_classes_factory

register, unregister = register_classes_factory(_classes)
