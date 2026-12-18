import bpy  # noqa: F401, I001 -- Must be imported first; it puts Blender's bundled modules on `sys.path`.
import addon_utils
import pytest


@pytest.fixture(scope='session', autouse=True)
def enable_addon():
    assert addon_utils.enable('io_scene_psk_psa', default_set=True, handle_error=None) is not None


BROADSWORD_PSK_FILEPATH = 'tests/data/WEP_BroadSword_SKEL.psk'
BROADSWORD_PSA_FILEPATH = 'tests/data/WEP_BroadSword_ANIM.psa'


@pytest.fixture
def broadsword_armature():
    """A fresh scene with the BroadSword skeleton imported and active. The PSA's sequences are not imported."""
    bpy.ops.wm.read_homefile(app_template='')
    assert bpy.ops.psk.import_file(filepath=BROADSWORD_PSK_FILEPATH, components='ALL') == {'FINISHED'}
    armature_object = bpy.data.objects['WEP_BroadSword_SKEL']
    bpy.context.view_layer.objects.active = armature_object
    armature_object.select_set(True)
    return armature_object
