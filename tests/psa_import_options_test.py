"""
Pins the effect of each PSA import option, through each of the three import operators, which build their options in
different ways.

BroadSword_ANIM.psa has two 15-frame sequences: BroadSword_Drop (30 FPS) and BroadSword_Equip (75 FPS).
"""

import shutil
from pathlib import Path

import bpy
import numpy as np
import pytest
from bpy_extras import anim_utils
from psk_psa_py.psa.data import Psa
from psk_psa_py.psa.reader import PsaReader, read_psa
from psk_psa_py.psa.writer import write_psa_to_file
from psk_psa_py.shared.data import Vector3

from io_scene_psk_psa.psa.import_.operators import load_psa_file
from io_scene_psk_psa.psa.importer import PsaImportOptions, PsaImportResult, import_psa
from io_scene_psk_psa.shared.bone_orientation import get_rotation_offset

from .conftest import BROADSWORD_PSA_FILEPATH, BROADSWORD_PSK_FILEPATH

SEQUENCE_NAMES = ['BroadSword_Drop', 'BroadSword_Equip']
ARMATURE_NAME = 'WEP_BroadSword_SKEL'
ANIMATED_BONE_NAME = 'C_Robo04_XT'  # PSA bone 5, which is translated in both sequences.
ROTATED_BONE_NAME = 'C_Robo01_XT'  # PSA bone 2.

# The defaults of `PsaImportMixin`, passed explicitly because operators remember their last-used properties.
DEFAULT_PROPERTIES = {
    'should_use_fake_user': True,
    'should_use_config_file': True,
    'should_stash': False,
    'should_use_action_name_prefix': False,
    'action_name_prefix': '',
    'should_overwrite': False,
    'should_write_keyframes': True,
    'should_write_metadata': True,
    'should_write_scale_keys': True,
    'should_convert_to_samples': False,
    'bone_mapping_is_case_sensitive': False,
    'should_trim_name_whitespace': True,
    'fps_source': 'SEQUENCE',
    'fps_custom': 30.0,
    'translation_scale': 1.0,
}

ENTRY_POINTS = ['import_all', 'import_file', 'drag_and_drop']


def run_import(entry_point: str, filepath: str = BROADSWORD_PSA_FILEPATH, **properties):
    properties = {**DEFAULT_PROPERTIES, **properties}
    match entry_point:
        case 'import_all':
            result = bpy.ops.psa.import_all(filepath=filepath, **properties)
        case 'import_file':
            # The file browser loads the sequence list when the file path changes; every sequence starts selected.
            load_psa_file(bpy.context, filepath)
            result = bpy.ops.psa.import_file(filepath=filepath, **properties)
        case 'drag_and_drop':
            path = Path(filepath)
            result = bpy.ops.psa.import_drag_and_drop(
                directory=str(path.parent), files=[{'name': path.name}], **properties
            )
        case _:
            assert False, entry_point
    assert result == {'FINISHED'}


def get_fcurve(action, data_path: str, index: int):
    slot = action.slots[f'OB{ARMATURE_NAME}']
    channelbag = anim_utils.action_get_channelbag_for_slot(action, slot)
    if channelbag is None:
        return None
    return channelbag.fcurves.find(data_path, index=index)


def get_location_values(action, bone_name: str) -> np.ndarray:
    """Returns the bone's location keys as an Fx3 matrix."""
    fcurves = [get_fcurve(action, f'pose.bones["{bone_name}"].location', i) for i in range(3)]
    assert all(x is not None for x in fcurves)
    return np.array([[x.co[1] for x in fcurve.keyframe_points] for fcurve in fcurves]).T


@pytest.fixture(autouse=True)
def armature(broadsword_armature):
    return broadsword_armature


@pytest.mark.parametrize('entry_point', ENTRY_POINTS)
def test_defaults(entry_point):
    run_import(entry_point)

    assert sorted(bpy.data.actions.keys()) == SEQUENCE_NAMES
    for action in bpy.data.actions:
        assert action.use_fake_user
        assert len(get_location_values(action, ANIMATED_BONE_NAME)) == 15
    # Metadata records each sequence's frame rate.
    assert bpy.data.actions['BroadSword_Drop'].psa_export.fps == 30.0
    assert bpy.data.actions['BroadSword_Equip'].psa_export.fps == 75.0


@pytest.mark.parametrize('entry_point', ENTRY_POINTS)
def test_action_name_prefix(entry_point):
    run_import(entry_point, should_use_action_name_prefix=True, action_name_prefix='P_')
    assert sorted(bpy.data.actions.keys()) == ['P_' + x for x in SEQUENCE_NAMES]


@pytest.mark.parametrize('entry_point', ENTRY_POINTS)
def test_action_name_prefix_is_ignored_when_disabled(entry_point):
    run_import(entry_point, should_use_action_name_prefix=False, action_name_prefix='P_')
    assert sorted(bpy.data.actions.keys()) == SEQUENCE_NAMES


@pytest.mark.parametrize('entry_point', ENTRY_POINTS)
@pytest.mark.parametrize('should_overwrite', [True, False])
def test_overwrite(entry_point, should_overwrite):
    run_import(entry_point)
    original_action = bpy.data.actions['BroadSword_Drop']
    run_import(entry_point, should_overwrite=should_overwrite)

    if should_overwrite:
        assert sorted(bpy.data.actions.keys()) == SEQUENCE_NAMES
        assert bpy.data.actions['BroadSword_Drop'] == original_action
        # The keyframes are replaced, not appended.
        assert len(get_location_values(original_action, ANIMATED_BONE_NAME)) == 15
    else:
        assert sorted(bpy.data.actions.keys()) == sorted(SEQUENCE_NAMES + [x + '.001' for x in SEQUENCE_NAMES])


@pytest.mark.parametrize('entry_point', ENTRY_POINTS)
def test_overwrite_an_action_made_for_another_armature(entry_point, armature):
    run_import(entry_point)
    original_action = bpy.data.actions['BroadSword_Drop']
    # Import the same sequences onto a copy of the armature, overwriting the actions made for the first one.
    other = armature.copy()
    other.data = armature.data.copy()
    other.name = 'Other'
    bpy.context.scene.collection.objects.link(other)
    for obj in bpy.context.view_layer.objects:
        obj.select_set(obj == other)
    bpy.context.view_layer.objects.active = other

    run_import(entry_point, should_overwrite=True)

    assert bpy.data.actions['BroadSword_Drop'] == original_action
    assert sorted(x.identifier for x in original_action.slots) == ['OBOther', f'OB{ARMATURE_NAME}']
    slot = original_action.slots['OBOther']
    channelbag = anim_utils.action_get_channelbag_for_slot(original_action, slot)
    assert channelbag is not None and len(channelbag.fcurves) > 0


@pytest.mark.parametrize('entry_point', ENTRY_POINTS)
def test_no_fake_user(entry_point):
    run_import(entry_point, should_use_fake_user=False)
    assert not any(x.use_fake_user for x in bpy.data.actions)


@pytest.mark.parametrize('entry_point', ENTRY_POINTS)
def test_stash(entry_point, armature):
    run_import(entry_point, should_stash=True)

    tracks = armature.animation_data.nla_tracks
    assert sorted(x.name for x in tracks) == SEQUENCE_NAMES
    for track in tracks:
        assert track.mute
        assert [x.action.name for x in track.strips] == [track.name]


@pytest.mark.parametrize('entry_point', ENTRY_POINTS)
def test_no_keyframes(entry_point):
    run_import(entry_point, should_write_keyframes=False)

    for action in bpy.data.actions:
        assert get_fcurve(action, f'pose.bones["{ANIMATED_BONE_NAME}"].location', 0) is None
    # Metadata is still written.
    assert bpy.data.actions['BroadSword_Equip'].psa_export.fps == 75.0


@pytest.mark.parametrize('entry_point', ENTRY_POINTS)
def test_no_metadata(entry_point):
    run_import(entry_point, should_write_metadata=False)
    # The property keeps its default rather than the sequence's 75 FPS.
    assert bpy.data.actions['BroadSword_Equip'].psa_export.fps == 30.0


@pytest.mark.parametrize('entry_point', ENTRY_POINTS)
def test_custom_fps_resamples(entry_point):
    run_import(entry_point, fps_source='CUSTOM', fps_custom=60.0)

    # Frames are sampled every `source FPS / target FPS` frames, and the last source frame is always included.
    # 30 to 60 FPS: frames 0, 0.5, ..., 14, which is 29 frames.
    assert len(get_location_values(bpy.data.actions['BroadSword_Drop'], ANIMATED_BONE_NAME)) == 29
    # 75 to 60 FPS: frames 0, 1.25, ..., 13.75, then 14, which is 13 frames.
    assert len(get_location_values(bpy.data.actions['BroadSword_Equip'], ANIMATED_BONE_NAME)) == 13
    for action in bpy.data.actions:
        assert action.psa_export.fps == 60.0


@pytest.mark.parametrize('entry_point', ENTRY_POINTS)
def test_scene_fps_resamples(entry_point):
    bpy.context.scene.render.fps = 15
    bpy.context.scene.render.fps_base = 1.0
    run_import(entry_point, fps_source='SCENE')

    assert len(get_location_values(bpy.data.actions['BroadSword_Drop'], ANIMATED_BONE_NAME)) == 8
    assert bpy.data.actions['BroadSword_Drop'].psa_export.fps == 15.0


@pytest.mark.parametrize('entry_point', ENTRY_POINTS)
def test_convert_to_samples(entry_point):
    run_import(entry_point, should_convert_to_samples=True)

    fcurve = get_fcurve(bpy.data.actions['BroadSword_Drop'], f'pose.bones["{ANIMATED_BONE_NAME}"].location', 0)
    assert len(fcurve.keyframe_points) == 0
    assert len(fcurve.sampled_points) == 15


def test_convert_to_samples_after_resampling():
    run_import('import_all', should_convert_to_samples=True, fps_source='CUSTOM', fps_custom=60.0)

    fcurve = get_fcurve(bpy.data.actions['BroadSword_Drop'], f'pose.bones["{ANIMATED_BONE_NAME}"].location', 0)
    assert len(fcurve.sampled_points) == 29


@pytest.mark.parametrize('entry_point', ENTRY_POINTS)
def test_translation_scale(entry_point):
    run_import(entry_point)
    unscaled = get_location_values(bpy.data.actions['BroadSword_Drop'], ANIMATED_BONE_NAME)
    for action in list(bpy.data.actions):
        bpy.data.actions.remove(action)

    run_import(entry_point, translation_scale=2.0)
    scaled = get_location_values(bpy.data.actions['BroadSword_Drop'], ANIMATED_BONE_NAME)

    # The bind pose is subtracted after scaling, so it is the motion relative to the first frame that doubles.
    assert np.ptp(unscaled, axis=0).max() > 1.0
    np.testing.assert_allclose(scaled - scaled[0], 2.0 * (unscaled - unscaled[0]), atol=1e-3)


@pytest.mark.parametrize('entry_point', ENTRY_POINTS)
@pytest.mark.parametrize('is_case_sensitive', [True, False])
def test_bone_mapping_case_sensitivity(entry_point, armature, is_case_sensitive):
    armature.data.bones[ANIMATED_BONE_NAME].name = ANIMATED_BONE_NAME.lower()
    run_import(entry_point, bone_mapping_is_case_sensitive=is_case_sensitive)

    fcurve = get_fcurve(bpy.data.actions['BroadSword_Drop'], f'pose.bones["{ANIMATED_BONE_NAME.lower()}"].location', 0)
    assert (fcurve is None) == is_case_sensitive


@pytest.fixture
def psa_with_config(tmp_path):
    psa_path = tmp_path / 'WEP_BroadSword_ANIM.psa'
    shutil.copy(BROADSWORD_PSA_FILEPATH, psa_path)
    # The sequence name's case differs on purpose; UEViewer's config files are matched case-insensitively.
    psa_path.with_suffix('.config').write_text('[RemoveTracks]\nbroadsword_drop.5=trans\nBroadSword_Drop.2=rot\n')
    return str(psa_path)


def has_tracks(action, bone_name: str) -> tuple[bool, bool]:
    """Returns whether the bone has (location, rotation) f-curves in the action."""
    return (
        get_fcurve(action, f'pose.bones["{bone_name}"].location', 0) is not None,
        get_fcurve(action, f'pose.bones["{bone_name}"].rotation_quaternion', 0) is not None,
    )


@pytest.mark.parametrize('entry_point', ENTRY_POINTS)
def test_config_file_removes_tracks(entry_point, psa_with_config):
    run_import(entry_point, filepath=psa_with_config, should_use_config_file=True)

    drop = bpy.data.actions['BroadSword_Drop']
    assert has_tracks(drop, ANIMATED_BONE_NAME) == (False, True)
    assert has_tracks(drop, ROTATED_BONE_NAME) == (True, False)
    # Other sequences are unaffected.
    equip = bpy.data.actions['BroadSword_Equip']
    assert has_tracks(equip, ANIMATED_BONE_NAME) == (True, True)
    assert has_tracks(equip, ROTATED_BONE_NAME) == (True, True)


@pytest.mark.parametrize('entry_point', ENTRY_POINTS)
def test_config_file_is_ignored_when_disabled(entry_point, psa_with_config):
    run_import(entry_point, filepath=psa_with_config, should_use_config_file=False)

    drop = bpy.data.actions['BroadSword_Drop']
    assert has_tracks(drop, ANIMATED_BONE_NAME) == (True, True)
    assert has_tracks(drop, ROTATED_BONE_NAME) == (True, True)


def write_modified_psa(path, modify) -> str:
    with open(BROADSWORD_PSA_FILEPATH, 'rb') as fp:
        psa = read_psa(fp)
    modify(psa)
    write_psa_to_file(psa, str(path), write_scale_keys=len(psa.scale_keys) > 0)
    return str(path)


def import_directly(filepath: str, **options) -> PsaImportResult:
    with PsaReader.from_path(filepath) as psa_reader:
        options = PsaImportOptions(sequence_names=['BroadSword_Drop'], **options)
        return import_psa(bpy.context, psa_reader, bpy.data.objects[ARMATURE_NAME], options)


def get_scale_values(action, bone_name: str) -> np.ndarray | None:
    """Returns the bone's scale keys as an Fx3 matrix, or None if it has none."""
    fcurves = [get_fcurve(action, f'pose.bones["{bone_name}"].scale', i) for i in range(3)]
    if all(x is None for x in fcurves):
        return None
    return np.array([[x.co[1] for x in fcurve.keyframe_points] for fcurve in fcurves]).T


@pytest.fixture
def psa_with_scale_keys(tmp_path):
    """The BroadSword PSA, with a scale key for every key: (frame + 1, 2, 3) for PSA bone 5, and 1 for the others."""

    def add_scale_keys(psa):
        bone_count = len(psa.bones)
        for key_index in range(len(psa.keys)):
            frame_index, bone_index = divmod(key_index, bone_count)
            scale_key = Psa.ScaleKey()
            if bone_index == 5:
                scale_key.scale = Vector3(float(frame_index % 15) + 1.0, 2.0, 3.0)
            else:
                scale_key.scale = Vector3(1.0, 1.0, 1.0)
            psa.scale_keys.append(scale_key)

    return write_modified_psa(tmp_path / 'scaled.psa', add_scale_keys)


@pytest.mark.parametrize('should_write_scale_keys', [True, False])
def test_scale_keys(psa_with_scale_keys, should_write_scale_keys):
    import_directly(psa_with_scale_keys, should_write_scale_keys=should_write_scale_keys)
    action = bpy.data.actions['BroadSword_Drop']

    scale = get_scale_values(action, ANIMATED_BONE_NAME)
    if not should_write_scale_keys:
        assert scale is None
        return
    # The bones were re-oriented when the PSK was imported. Scale has no direction, so the scale along each axis of the
    # PSK's frame of the bone goes to the axis of the bone in Blender that it was turned into.
    offset = get_rotation_offset(bpy.data.objects[ARMATURE_NAME].data.bones[ANIMATED_BONE_NAME])
    axis_map = np.abs(np.array(offset.to_matrix()))
    np.testing.assert_allclose(axis_map @ axis_map.T, np.eye(3), atol=1e-5)  # The axes are only permuted.
    expected = np.array([[frame + 1.0, 2.0, 3.0] for frame in range(15)]) @ axis_map.T
    np.testing.assert_allclose(scale, expected, atol=1e-5)
    np.testing.assert_allclose(get_scale_values(action, ROTATED_BONE_NAME), np.ones((15, 3)), atol=1e-5)


def test_scale_keys_of_bones_in_their_original_orientation(psa_with_scale_keys):
    bpy.data.objects.remove(bpy.data.objects[ARMATURE_NAME])
    assert bpy.ops.psk.import_file(filepath=BROADSWORD_PSK_FILEPATH, components='ALL', bone_orientation='ORIGINAL') == {
        'FINISHED'
    }
    import_directly(psa_with_scale_keys)

    scale = get_scale_values(bpy.data.actions['BroadSword_Drop'], ANIMATED_BONE_NAME)
    np.testing.assert_allclose(scale, np.array([[frame + 1.0, 2.0, 3.0] for frame in range(15)]), atol=1e-5)


def test_psa_without_scale_keys_writes_no_scale(armature):
    import_directly(BROADSWORD_PSA_FILEPATH)
    assert get_scale_values(bpy.data.actions['BroadSword_Drop'], ANIMATED_BONE_NAME) is None


def get_bone_keys(action, bone_name: str) -> np.ndarray:
    """Returns the bone's location and rotation keys as an Fx7 matrix."""
    fcurves = [get_fcurve(action, f'pose.bones["{bone_name}"].location', i) for i in range(3)]
    fcurves += [get_fcurve(action, f'pose.bones["{bone_name}"].rotation_quaternion', i) for i in range(4)]
    return np.array([[x.co[1] for x in fcurve.keyframe_points] for fcurve in fcurves]).T


def test_psa_bones_that_map_to_the_same_armature_bone(tmp_path):
    import_directly(BROADSWORD_PSA_FILEPATH)
    expected = get_bone_keys(bpy.data.actions['BroadSword_Drop'], ROTATED_BONE_NAME)
    bpy.data.actions.remove(bpy.data.actions['BroadSword_Drop'])

    # PSA bone 5 is renamed to the name of PSA bone 2 in another case, so both map to the same armature bone when the
    # case is ignored.
    def rename(psa):
        psa.bones[5].name = ROTATED_BONE_NAME.upper().encode()

    result = import_directly(write_modified_psa(tmp_path / 'duplicate.psa', rename))

    assert any(
        x.startswith(f'PSA bone 5 ({ROTATED_BONE_NAME}) could not be mapped to armature bone ')
        and x.endswith(f'because the armature bone is already mapped to PSA bone 2 ({ROTATED_BONE_NAME})')
        for x in result.warnings
    ), result.warnings
    # The first PSA bone keeps the armature bone.
    np.testing.assert_allclose(get_bone_keys(bpy.data.actions['BroadSword_Drop'], ROTATED_BONE_NAME), expected)
