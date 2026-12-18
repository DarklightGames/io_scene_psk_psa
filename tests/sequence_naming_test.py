"""
Pins how sequences are derived from names, actions, pose markers and timeline markers, and how the sequence lists are
filtered in the PSA import and export dialogs.
"""

from types import SimpleNamespace

import bpy
import pytest

from io_scene_psk_psa.psa.export.operators import (
    get_sequences_from_action,
    get_sequences_from_action_pose_markers,
    get_timeline_marker_sequence_frame_ranges,
)
from io_scene_psk_psa.psa.export.properties import filter_sequences as filter_export_sequences
from io_scene_psk_psa.psa.export.properties import get_sequences_from_name_and_frame_range
from io_scene_psk_psa.psa.import_.properties import filter_sequences as filter_import_sequences
from io_scene_psk_psa.psk.builder import PskBuildOptions
from io_scene_psk_psa.psk.export.operators import get_psk_export_filepath

VISIBLE = 1 << 30


@pytest.fixture(autouse=True)
def reset_scene():
    bpy.ops.wm.read_homefile(app_template='')
    yield


@pytest.mark.parametrize(
    ('name', 'frame_start', 'frame_end', 'expected'),
    [
        ('Walk', 1, 10, [('Walk', 1, 10)]),
        # A `/` in the name exports the range forwards and backwards.
        ('Open/Close', 1, 10, [('Open', 1, 10), ('Close', 10, 1)]),
        # `@N:` splits the range into N-frame loops; leftover frames are dropped.
        ('@4:Idle{index}', 1, 10, [('Idle0', 1, 4), ('Idle1', 5, 8)]),
        ('@5:Idle{index}', 1, 10, [('Idle0', 1, 5)]),
        ('@20:Idle{index}', 1, 10, []),
        # A loop of zero frames is treated as a loop of one frame.
        ('@0:F{index}', 1, 3, [('F0', 1, 1), ('F1', 2, 2)]),
        # Loops and reversal can be combined.
        ('@3:Up{index}/Down{index}', 0, 6, [('Up0', 0, 2), ('Down0', 2, 0), ('Up1', 3, 5), ('Down1', 5, 3)]),
    ],
)
def test_sequences_from_name_and_frame_range(name, frame_start, frame_end, expected):
    assert list(get_sequences_from_name_and_frame_range(name, frame_start, frame_end)) == expected


def make_action(name: str, frame_start: int, frame_end: int):
    action = bpy.data.actions.new(name)
    action.use_frame_range = True
    action.frame_start = frame_start
    action.frame_end = frame_end
    return action


@pytest.mark.parametrize(
    ('name', 'expected'),
    [
        ('Walk', [('Walk', 2, 12)]),
        # `!` exports only the first frame.
        ('!Pose', [('Pose', 2, 2)]),
        # `#` hides the action.
        ('#Hidden', []),
        ('Open/Close', [('Open', 2, 12), ('Close', 12, 2)]),
    ],
)
def test_sequences_from_action(name, expected):
    assert list(get_sequences_from_action(make_action(name, 2, 12))) == expected


def test_sequences_from_action_pose_markers():
    action = make_action('Action', 0, 30)
    for name, frame in [('Second', 10), ('First', 0), ('!Single', 20), ('#Hidden', 25), ('Last', 27)]:
        marker = action.pose_markers.new(name)
        marker.frame = frame
    pose_markers = sorted(action.pose_markers, key=lambda x: x.frame)

    sequences = [
        list(get_sequences_from_action_pose_markers(action, pose_markers, marker, index))
        for index, marker in enumerate(pose_markers)
    ]
    # Each marker runs to the next marker (inclusive), and the last one runs to the end of the action.
    assert sequences == [
        [('First', 0, 10)],
        [('Second', 10, 20)],
        [('Single', 20, 20)],
        [],
        [('Last', 27, 30)],
    ]


def test_timeline_marker_frame_ranges():
    scene = bpy.context.scene
    armature_object = bpy.data.objects.new('Armature', bpy.data.armatures.new('Armature'))
    scene.collection.objects.link(armature_object)
    animation_data = armature_object.animation_data_create()

    track = animation_data.nla_tracks.new()
    track.strips.new('A', 10, make_action('A', 0, 10))  # Frames 10-20.
    track.strips.new('B', 40, make_action('B', 0, 5))  # Frames 40-45.
    muted_track = animation_data.nla_tracks.new()
    muted_track.mute = True
    muted_track.strips.new('Muted', 100, make_action('Muted', 0, 50))  # Frames 100-150.

    for name, frame in [('Start', 5), ('Gap', 25), ('Second', 38), ('Last', 42)]:
        scene.timeline_markers.new(name, frame=frame)

    ranges = get_timeline_marker_sequence_frame_ranges(animation_data, scene, [x.name for x in scene.timeline_markers])
    assert ranges == {
        # Clamped to the extent of the strips between this marker and the next.
        'Start': (10, 20),
        # No strips before the next marker, so it is a single frame.
        'Gap': (25, 25),
        # Clamped to the strip's end, not the next marker.
        'Second': (40, 42),
        # The last marker runs to the end of the last unmuted strip.
        'Last': (42, 45),
    }


def make_items(*names, **kwargs):
    defaults = {'action': None, 'is_pose_marker': False, 'is_reversed': False, 'is_selected': True}
    return [SimpleNamespace(**{**defaults, 'name': name, 'action_name': name, **kwargs}) for name in names]


def visible_names(flags, items):
    return [item.name for flag, item in zip(flags, items) if flag & VISIBLE]


def make_export_filter(**kwargs):
    defaults = {
        'sequence_filter_name': '',
        'sequence_use_filter_invert': False,
        'sequence_filter_asset': False,
        'sequence_filter_pose_marker': True,
        'sequence_filter_reversed': True,
    }
    return SimpleNamespace(**{**defaults, **kwargs})


def test_export_filter_by_name():
    items = make_items('Walk', 'Run', 'Walk_Fast')
    assert visible_names(filter_export_sequences(make_export_filter(), items), items) == ['Walk', 'Run', 'Walk_Fast']
    pg = make_export_filter(sequence_filter_name='Walk')
    assert visible_names(filter_export_sequences(pg, items), items) == ['Walk', 'Walk_Fast']
    pg = make_export_filter(sequence_filter_name='Walk', sequence_use_filter_invert=True)
    assert visible_names(filter_export_sequences(pg, items), items) == ['Run']


def test_export_filter_invert_without_name_does_nothing():
    # Unlike the import filter, inverting only applies when there is a name to filter by.
    items = make_items('Walk', 'Run')
    pg = make_export_filter(sequence_use_filter_invert=True)
    assert visible_names(filter_export_sequences(pg, items), items) == ['Walk', 'Run']


def test_export_filter_pose_markers_and_reversed():
    items = make_items('Plain') + make_items('Marker', is_pose_marker=True) + make_items('Back', is_reversed=True)
    pg = make_export_filter(sequence_filter_pose_marker=False)
    assert visible_names(filter_export_sequences(pg, items), items) == ['Plain', 'Back']
    pg = make_export_filter(sequence_filter_reversed=False)
    assert visible_names(filter_export_sequences(pg, items), items) == ['Plain', 'Marker']


def test_export_filter_assets():
    asset_action = make_action('AssetAction', 0, 1)
    asset_action.asset_mark()
    items = make_items('Plain') + make_items('Asset', action=asset_action)
    assert visible_names(filter_export_sequences(make_export_filter(), items), items) == ['Plain']
    pg = make_export_filter(sequence_filter_asset=True)
    assert visible_names(filter_export_sequences(pg, items), items) == ['Plain', 'Asset']


def make_import_filter(**kwargs):
    defaults = {
        'sequence_filter_name': '',
        'sequence_use_filter_regex': False,
        'sequence_filter_is_selected': False,
        'sequence_use_filter_invert': False,
    }
    return SimpleNamespace(**{**defaults, **kwargs})


@pytest.mark.parametrize(
    ('filter_kwargs', 'expected'),
    [
        ({}, ['Walk', 'Run', 'walk_back']),
        ({'sequence_filter_name': 'Walk'}, ['Walk']),
        ({'sequence_filter_name': 'W?lk'}, ['Walk']),
        ({'sequence_filter_name': '^[Ww]alk', 'sequence_use_filter_regex': True}, ['Walk', 'walk_back']),
        # An invalid regular expression shows everything.
        ({'sequence_filter_name': '[', 'sequence_use_filter_regex': True}, ['Walk', 'Run', 'walk_back']),
        ({'sequence_filter_is_selected': True}, ['Walk', 'walk_back']),
        # Unlike the export filter, inverting applies even without a name.
        ({'sequence_use_filter_invert': True}, []),
        ({'sequence_filter_name': 'Walk', 'sequence_use_filter_invert': True}, ['Run', 'walk_back']),
    ],
)
def test_import_filter(filter_kwargs, expected):
    items = make_items('Walk') + make_items('Run', is_selected=False) + make_items('walk_back')
    assert visible_names(filter_import_sequences(make_import_filter(**filter_kwargs), items), items) == expected


@pytest.mark.parametrize(
    ('filepath', 'should_export_vertex_normals', 'expected'),
    [
        ('out.psk', False, 'out.psk'),
        ('out.psk', True, 'out.pskx'),
        ('out.pskx', False, 'out.psk'),
        ('out.pskx', True, 'out.pskx'),
        ('out.PSK', False, 'out.psk'),  # The extension's case is normalized.
        ('out.PSK', True, 'out.pskx'),
        ('out', False, 'out.psk'),
        ('out.v2', True, 'out.v2.pskx'),
    ],
)
def test_psk_export_filepath(filepath, should_export_vertex_normals, expected):
    options = PskBuildOptions()
    options.should_export_vertex_normals = should_export_vertex_normals
    assert get_psk_export_filepath(filepath, options) == expected
