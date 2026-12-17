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

from io_scene_psk_psa.psa.import_.operators import load_psa_file

from .conftest import BROADSWORD_PSA_FILEPATH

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


def entry_points_with_known_bug(failing_entry_points: list[str], reason: str) -> list:
    """The entry points, with the ones that have a known bug marked as expected failures."""
    return [
        pytest.param(x, marks=pytest.mark.xfail(strict=True, reason=reason)) if x in failing_entry_points else x
        for x in ENTRY_POINTS
    ]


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


@pytest.mark.parametrize(
    'entry_point',
    entry_points_with_known_bug(['import_all'], 'Import All applies the prefix even when it is disabled.'),
)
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


@pytest.mark.xfail(strict=True, reason='The overwritten action has no slot for the armature.')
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


@pytest.mark.xfail(strict=True, reason='Only the original frame count is converted to samples.')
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


@pytest.mark.parametrize(
    'entry_point',
    entry_points_with_known_bug(
        ['import_file', 'drag_and_drop'], '`should_use_config_file` is not mapped onto the import options.'
    ),
)
def test_config_file_is_ignored_when_disabled(entry_point, psa_with_config):
    run_import(entry_point, filepath=psa_with_config, should_use_config_file=False)

    drop = bpy.data.actions['BroadSword_Drop']
    assert has_tracks(drop, ANIMATED_BONE_NAME) == (True, True)
    assert has_tracks(drop, ROTATED_BONE_NAME) == (True, True)
