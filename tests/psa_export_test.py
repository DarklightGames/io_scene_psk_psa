"""
Pins the output of the PSA exporter, using the BroadSword sequences: they are imported, then exported again and
compared with the original file.
"""

import bpy
import numpy as np
import pytest
from mathutils import Quaternion, Vector
from psk_psa_py.psa.reader import PsaReader

from io_scene_psk_psa.psa import builder
from io_scene_psk_psa.psa.builder import PsaBuildOptions, PsaBuildSequence, build_psa
from io_scene_psk_psa.psa.export.operators import create_psa_export_options, update_actions_and_timeline_markers
from io_scene_psk_psa.shared.helpers import PsxBoneCollection, encode_psx_name

from .conftest import BROADSWORD_PSA_FILEPATH

SEQUENCE_FRAME_COUNT = 15


@pytest.fixture
def armature(broadsword_armature):
    # `PSA_OT_export.invoke` creates the animation data; without it, `build_psa` cannot assign the actions.
    broadsword_armature.animation_data_create()
    assert bpy.ops.psa.import_all(filepath=BROADSWORD_PSA_FILEPATH) == {'FINISHED'}
    return broadsword_armature


@pytest.fixture
def psa_reader():
    with PsaReader.from_path(BROADSWORD_PSA_FILEPATH) as reader:
        yield reader


def make_sequence(armature, action_name: str, fps: float = 30.0, reverse: bool = False, **kwargs):
    action = bpy.data.actions[action_name]
    sequence = PsaBuildSequence(armature, armature.animation_data)
    sequence.name = action_name
    sequence.nla_state.action = action
    frame_start, frame_end = int(action.frame_range[0]), int(action.frame_range[1])
    if reverse:
        frame_start, frame_end = frame_end, frame_start
    sequence.nla_state.frame_start = frame_start
    sequence.nla_state.frame_end = frame_end
    sequence.fps = fps
    for key, value in kwargs.items():
        setattr(sequence, key, value)
    return sequence


def export(armature, sequences, **kwargs):
    options = PsaBuildOptions()
    options.armature_objects = [armature]
    options.animation_data = armature.animation_data
    options.sequences = sequences
    for key, value in kwargs.items():
        setattr(options, key, value)
    return build_psa(bpy.context, options)


def keys_as_matrix(keys, bone_count: int) -> np.ndarray:
    """Returns the keys as an FxBx7 matrix of (Qw, Qx, Qy, Qz, Lx, Ly, Lz)."""
    data = [
        (k.rotation.w, k.rotation.x, k.rotation.y, k.rotation.z, k.location.x, k.location.y, k.location.z) for k in keys
    ]
    return np.array(data).reshape(-1, bone_count, 7)


def exported_keys(psa, sequence_name: str) -> np.ndarray:
    sequence = psa.sequences[sequence_name]
    start = sequence.frame_start_index * len(psa.bones)
    keys = psa.keys[start : start + sequence.frame_count * len(psa.bones)]
    return keys_as_matrix(keys, len(psa.bones))


def original_keys(psa_reader, sequence_name: str) -> np.ndarray:
    return np.array([list(k.data) for k in psa_reader.read_sequence_keys(sequence_name)]).reshape(
        -1, len(psa_reader.bones), 7
    )


def assert_keys_close(actual: np.ndarray, expected: np.ndarray):
    assert actual.shape == expected.shape
    # q and -q are the same rotation.
    rotation_error = np.minimum(
        np.abs(actual[..., :4] - expected[..., :4]).max(axis=-1),
        np.abs(actual[..., :4] + expected[..., :4]).max(axis=-1),
    )
    assert rotation_error.max() < 1e-4
    np.testing.assert_allclose(actual[..., 4:], expected[..., 4:], atol=1e-3)


@pytest.mark.parametrize(('sequence_name', 'fps'), [('BroadSword_Drop', 30.0), ('BroadSword_Equip', 75.0)])
def test_round_trip(armature, psa_reader, sequence_name, fps):
    psa = export(armature, [make_sequence(armature, sequence_name, fps=fps)])

    assert [x.name for x in psa.bones] == [x.name for x in psa_reader.bones]
    assert list(psa.sequences.keys()) == [sequence_name]
    sequence = psa.sequences[sequence_name]
    assert sequence.frame_count == SEQUENCE_FRAME_COUNT
    assert sequence.frame_start_index == 0
    assert sequence.bone_count == len(psa_reader.bones)
    assert sequence.fps == pytest.approx(fps)
    assert sequence.name == encode_psx_name(sequence_name)
    assert_keys_close(exported_keys(psa, sequence_name), original_keys(psa_reader, sequence_name))


def test_multiple_sequences_are_laid_out_consecutively(armature, psa_reader):
    psa = export(armature, [make_sequence(armature, 'BroadSword_Drop'), make_sequence(armature, 'BroadSword_Equip')])

    assert [x.frame_start_index for x in psa.sequences.values()] == [0, SEQUENCE_FRAME_COUNT]
    assert len(psa.keys) == 2 * SEQUENCE_FRAME_COUNT * len(psa.bones)
    assert_keys_close(exported_keys(psa, 'BroadSword_Equip'), original_keys(psa_reader, 'BroadSword_Equip'))


@pytest.mark.parametrize('sampling_mode', ['INTERPOLATED', 'SUBFRAME'])
def test_reversed_sequence(armature, sampling_mode):
    forward = exported_keys(
        export(armature, [make_sequence(armature, 'BroadSword_Drop')], sampling_mode=sampling_mode), 'BroadSword_Drop'
    )
    backward = exported_keys(
        export(armature, [make_sequence(armature, 'BroadSword_Drop', reverse=True)], sampling_mode=sampling_mode),
        'BroadSword_Drop',
    )
    assert_keys_close(backward, forward[::-1])


@pytest.mark.parametrize(
    ('compression_ratio', 'key_quota', 'expected_frame_count'),
    [
        (1.0, 0, 15),
        (0.5, 0, 7),
        (0.1, 0, 1),
        (0.1, 10, 10),  # The key quota is the minimum.
    ],
)
def test_compression(armature, psa_reader, compression_ratio, key_quota, expected_frame_count):
    sequence = make_sequence(armature, 'BroadSword_Drop', compression_ratio=compression_ratio, key_quota=key_quota)
    psa = export(armature, [sequence])

    psa_sequence = psa.sequences['BroadSword_Drop']
    assert psa_sequence.frame_count == expected_frame_count
    assert psa_sequence.track_time == expected_frame_count
    # The duration is kept, so the frame rate drops with the number of frames.
    assert psa_sequence.fps == pytest.approx(expected_frame_count / (SEQUENCE_FRAME_COUNT / 30.0))
    assert len(psa.keys) == expected_frame_count * len(psa.bones)

    keys = exported_keys(psa, 'BroadSword_Drop')
    original = original_keys(psa_reader, 'BroadSword_Drop')
    # The first frame is always sampled, and so is the last one when there is more than one frame.
    assert_keys_close(keys[:1], original[:1])
    if expected_frame_count > 1:
        assert_keys_close(keys[-1:], original[-1:])


def test_interpolated_sampling_matches_subframe_sampling_on_whole_frames(armature):
    interpolated = export(armature, [make_sequence(armature, 'BroadSword_Drop')], sampling_mode='INTERPOLATED')
    subframe = export(armature, [make_sequence(armature, 'BroadSword_Drop')], sampling_mode='SUBFRAME')
    assert_keys_close(exported_keys(interpolated, 'BroadSword_Drop'), exported_keys(subframe, 'BroadSword_Drop'))


def test_interpolated_sampling_between_frames(armature, psa_reader):
    # A key quota of 29 over 15 frames samples every half frame, so the odd samples are between two frames.
    sequence = make_sequence(armature, 'BroadSword_Drop', key_quota=29)
    keys = exported_keys(export(armature, [sequence], sampling_mode='INTERPOLATED'), 'BroadSword_Drop')

    assert keys.shape[0] == 29
    assert_keys_close(keys[0::2], original_keys(psa_reader, 'BroadSword_Drop'))
    before, between, after = keys[0:-2:2], keys[1::2], keys[2::2]
    # Locations are interpolated linearly...
    np.testing.assert_allclose(between[..., 4:], (before[..., 4:] + after[..., 4:]) / 2, atol=1e-3)
    # ...and rotations spherically, which puts the halfway rotation on the normalized sum of the two rotations.
    signs = np.where(np.sum(before[..., :4] * after[..., :4], axis=-1, keepdims=True) < 0, -1.0, 1.0)
    halfway = before[..., :4] + signs * after[..., :4]
    halfway /= np.linalg.norm(halfway, axis=-1, keepdims=True)
    assert_keys_close(
        np.concatenate([between[..., :4], between[..., 4:]], axis=-1),
        np.concatenate([halfway, between[..., 4:]], axis=-1),
    )


def test_interpolated_sampling_with_several_samples_between_frames(armature, psa_reader):
    # A key quota of 57 over 15 frames samples every quarter of a frame, so three samples lie between each two frames,
    # and the samples of the next frame are reused for each of them.
    sequence = make_sequence(armature, 'BroadSword_Drop', key_quota=57)
    keys = exported_keys(export(armature, [sequence], sampling_mode='INTERPOLATED'), 'BroadSword_Drop')

    assert keys.shape[0] == 57
    assert_keys_close(keys[0::4], original_keys(psa_reader, 'BroadSword_Drop'))
    before, after = keys[0:-4:4], keys[4::4]
    for step in range(1, 4):
        factor = step / 4
        between = keys[step::4]
        np.testing.assert_allclose(
            between[..., 4:], before[..., 4:] * (1 - factor) + after[..., 4:] * factor, atol=1e-3
        )
        expected_rotations = np.array(
            [
                [list(Quaternion(a).slerp(Quaternion(b), factor)) for a, b in zip(frame_a, frame_b, strict=True)]
                for frame_a, frame_b in zip(before[..., :4], after[..., :4], strict=True)
            ]
        )
        assert_keys_close(
            np.concatenate([between[..., :4], between[..., 4:]], axis=-1),
            np.concatenate([expected_rotations, between[..., 4:]], axis=-1),
        )


def test_names(armature):
    sequences = [
        make_sequence(armature, 'BroadSword_Drop', name=' Drop '),
        make_sequence(armature, 'BroadSword_Equip', name='Equip'),
    ]
    psa = export(armature, sequences, sequence_name_prefix='Pre_', sequence_name_suffix='_Suf ')
    # The whole name is trimmed after the prefix and suffix are added.
    assert list(psa.sequences.keys()) == ['Pre_ Drop _Suf', 'Pre_Equip_Suf']


def test_names_without_trimming(armature):
    sequences = [make_sequence(armature, 'BroadSword_Drop', name=' Drop ')]
    psa = export(armature, sequences, sequence_name_suffix=' ', should_trim_name_whitespace=False)
    assert list(psa.sequences.keys()) == [' Drop  ']


def test_duplicate_names_are_rejected(armature):
    sequences = [
        make_sequence(armature, 'BroadSword_Drop', name='Same'),
        make_sequence(armature, 'BroadSword_Equip', name='Same '),
    ]
    with pytest.raises(RuntimeError):
        export(armature, sequences)


def test_group(armature):
    sequences = [
        make_sequence(armature, 'BroadSword_Drop', group='Weapons'),
        make_sequence(armature, 'BroadSword_Equip'),
    ]
    psa = export(armature, sequences)
    assert psa.sequences['BroadSword_Drop'].group == encode_psx_name('Weapons')
    assert psa.sequences['BroadSword_Equip'].group == b''


def test_scene_state_is_restored(armature):
    other_action = bpy.data.actions.new('Other')
    armature.animation_data.action = other_action
    bpy.context.scene.frame_set(7)

    export(armature, [make_sequence(armature, 'BroadSword_Drop'), make_sequence(armature, 'BroadSword_Equip')])

    assert armature.animation_data.action == other_action
    assert bpy.context.scene.frame_current == 7


def test_scene_state_is_restored_when_the_export_fails(armature, monkeypatch):
    other_action = bpy.data.actions.new('Other')
    armature.animation_data.action = other_action
    bpy.context.scene.frame_set(7)

    calls = []
    original = builder._get_pose_bone_location_and_rotation

    def fail_in_the_second_sequence(*args, **kwargs):
        calls.append(None)
        if len(calls) > SEQUENCE_FRAME_COUNT * len(armature.pose.bones):
            raise RuntimeError('Failed')
        return original(*args, **kwargs)

    monkeypatch.setattr(builder, '_get_pose_bone_location_and_rotation', fail_in_the_second_sequence)

    with pytest.raises(RuntimeError, match='Failed'):
        export(armature, [make_sequence(armature, 'BroadSword_Drop'), make_sequence(armature, 'BroadSword_Equip')])

    # The second sequence had started, so its action was assigned.
    assert len(calls) > SEQUENCE_FRAME_COUNT * len(armature.pose.bones)
    assert armature.animation_data.action == other_action
    assert bpy.context.scene.frame_current == 7


def test_action_slot_is_restored(armature):
    action = bpy.data.actions['BroadSword_Drop']
    other_slot = action.slots.new('OBJECT', 'Other')
    armature.animation_data.action = action
    armature.animation_data.action_slot = other_slot

    export(armature, [make_sequence(armature, 'BroadSword_Equip')])

    assert armature.animation_data.action == action
    assert armature.animation_data.action_slot == other_slot


def test_export_space(armature):
    def root_keys(**kwargs):
        return exported_keys(
            export(armature, [make_sequence(armature, 'BroadSword_Drop')], **kwargs), 'BroadSword_Drop'
        )[:, 0]

    armature.location = Vector((10.0, 20.0, 30.0))
    bpy.context.view_layer.update()

    world = root_keys(export_space='WORLD')
    local = root_keys(export_space='ARMATURE')
    np.testing.assert_allclose(world[:, 4:] - local[:, 4:], np.tile((10.0, 20.0, 30.0), (len(world), 1)), atol=1e-3)

    # The root bone does not move in its own space.
    root = root_keys(export_space='ROOT')
    np.testing.assert_allclose(np.abs(root[:, 0]), 1.0, atol=1e-6)
    np.testing.assert_allclose(root[:, 1:], 0.0, atol=1e-6)


def test_scale(armature):
    # Move the armature so that the root bone's location is not zero.
    armature.location = Vector((10.0, 20.0, 30.0))
    bpy.context.view_layer.update()

    unscaled = exported_keys(export(armature, [make_sequence(armature, 'BroadSword_Drop')]), 'BroadSword_Drop')
    scaled = exported_keys(export(armature, [make_sequence(armature, 'BroadSword_Drop')], scale=2.0), 'BroadSword_Drop')

    # Every location is scaled, including the root bone's, like in PSK export.
    assert np.abs(unscaled[:, 0, 4:]).max() > 1.0
    np.testing.assert_allclose(scaled[..., 4:], 2.0 * unscaled[..., 4:], atol=1e-3)
    np.testing.assert_allclose(scaled[..., :4], unscaled[..., :4], atol=1e-6)


def test_axes_rotate_the_root_bone_only(armature):
    default = exported_keys(export(armature, [make_sequence(armature, 'BroadSword_Drop')]), 'BroadSword_Drop')
    rotated = exported_keys(
        export(armature, [make_sequence(armature, 'BroadSword_Drop')], forward_axis='Y', up_axis='Z'),
        'BroadSword_Drop',
    )
    assert_keys_close(rotated[:, 1:], default[:, 1:])
    assert not np.allclose(rotated[:, 0, :4], default[:, 0, :4], atol=1e-3)


def test_no_bones_is_an_error(armature):
    armature.data.collections.new('Empty')
    with pytest.raises(RuntimeError, match='No bones'):
        export(armature, [make_sequence(armature, 'BroadSword_Drop')], bone_filter_mode='BONE_COLLECTIONS')


def populate(armature):
    pg = bpy.context.scene.psa_export
    update_actions_and_timeline_markers(bpy.context, [armature], pg)
    return pg


def test_action_list_population(armature):
    bpy.data.actions.new('NotForThisArmature')  # Has no f-curves for the armature's bones.
    armature.animation_data.action = bpy.data.actions['BroadSword_Equip']
    pg = populate(armature)

    assert [(x.name, x.action_name, x.frame_start, x.frame_end) for x in pg.action_list] == [
        ('BroadSword_Drop', 'BroadSword_Drop', 0, 14),
        ('BroadSword_Equip', 'BroadSword_Equip', 0, 14),
    ]
    assert [(x.name, x.armature_object_name, x.is_selected) for x in pg.active_action_list] == [
        ('BroadSword_Equip', armature.name, True)
    ]


@pytest.mark.parametrize(
    ('fps_source', 'compression_ratio_source', 'group_source', 'expected'),
    [
        ('SCENE', 'CUSTOM', 'CUSTOM', (24.0, 0.25, 'CustomGroup')),
        ('CUSTOM', 'CUSTOM', 'CUSTOM', (12.0, 0.25, 'CustomGroup')),
        ('ACTION_METADATA', 'ACTION_METADATA', 'ACTIONS', (75.0, 0.5, 'Weapons')),
    ],
)
def test_sequence_settings_sources(armature, fps_source, compression_ratio_source, group_source, expected):
    bpy.context.scene.render.fps = 24
    action = bpy.data.actions['BroadSword_Equip']
    action.psa_export.compression_ratio = 0.5
    action.psa_export.key_quota = 3
    action.psa_export.group = 'Weapons'

    pg = populate(armature)
    for item in pg.action_list:
        item.is_selected = item.action_name == 'BroadSword_Equip'
    pg.fps_source = fps_source
    pg.fps_custom = 12.0
    pg.compression_ratio_source = compression_ratio_source
    pg.compression_ratio_custom = 0.25
    pg.group_source = group_source
    pg.group_custom = 'CustomGroup'

    options = create_psa_export_options(bpy.context, [armature], pg)

    [sequence] = options.sequences
    assert (sequence.fps, sequence.compression_ratio, sequence.group) == expected
    assert (sequence.name, sequence.nla_state.frame_start, sequence.nla_state.frame_end) == ('BroadSword_Equip', 0, 14)
    assert sequence.nla_state.action == action
    # The key quota always comes from the action.
    assert sequence.key_quota == 3


def test_active_action_source(armature):
    armature.animation_data.action = bpy.data.actions['BroadSword_Drop']
    pg = populate(armature)
    pg.sequence_source = 'ACTIVE_ACTION'

    [sequence] = create_psa_export_options(bpy.context, [armature], pg).sequences
    assert sequence.name == 'BroadSword_Drop'
    assert sequence.armature_object == armature


def add_armature_object(armature, data=None):
    """Adds another armature object, with the same data-block as the armature unless another one is given."""
    other = bpy.data.objects.new('Other', data or armature.data)
    bpy.context.scene.collection.objects.link(other)
    other.animation_data_create()
    bpy.context.view_layer.update()
    return other


def test_active_action_from_armatures_with_different_data_is_an_error(armature):
    other = add_armature_object(armature, armature.data.copy())
    with pytest.raises(RuntimeError, match='must share the same data-block'):
        export(
            armature,
            [make_sequence(armature, 'BroadSword_Drop')],
            armature_objects=[armature, other],
            sequence_source='ACTIVE_ACTION',
        )


def test_active_action_from_armatures_that_share_data_exports_the_bones_once(armature, psa_reader):
    other = add_armature_object(armature)
    psa = export(
        armature,
        [make_sequence(armature, 'BroadSword_Drop')],
        armature_objects=[armature, other],
        sequence_source='ACTIVE_ACTION',
    )
    assert [x.name for x in psa.bones] == [x.name for x in psa_reader.bones]
    assert_keys_close(exported_keys(psa, 'BroadSword_Drop'), original_keys(psa_reader, 'BroadSword_Drop'))


@pytest.mark.parametrize(('sequence_source', 'is_exported'), [('ACTIVE_ACTION', True), ('ACTIONS', False)])
def test_bone_collections_of_the_active_action_are_matched_by_data_block(armature, sequence_source, is_exported):
    """
    When the active action is exported, the bone collection list is shared by the armatures that share a data-block,
    so its entries are matched by the name of the data-block rather than of the armature object.
    """
    # -1 stands for the bones that are not in any bone collection, which is all of them.
    bone_collections = [PsxBoneCollection('AnotherArmatureObject', armature.data.name, -1)]
    options = {
        'bone_filter_mode': 'BONE_COLLECTIONS',
        'bone_collection_indices': bone_collections,
        'sequence_source': sequence_source,
    }
    if is_exported:
        psa = export(armature, [make_sequence(armature, 'BroadSword_Drop')], **options)
        assert len(psa.bones) == len(armature.data.bones)
    else:
        with pytest.raises(RuntimeError, match='No bones'):
            export(armature, [make_sequence(armature, 'BroadSword_Drop')], **options)


def test_collection_exporter(armature, tmp_path):
    collection = bpy.data.collections.new('Export')
    bpy.context.scene.collection.children.link(collection)
    for obj in [armature, *armature.children]:
        for user_collection in list(obj.users_collection):
            user_collection.objects.unlink(obj)
        collection.objects.link(obj)
    view_layer = bpy.context.view_layer
    view_layer.active_layer_collection = view_layer.layer_collection.children[collection.name]
    assert bpy.ops.collection.exporter_add(name='PSA_FH_file_handler') == {'FINISHED'}

    exporter = collection.exporters[0]
    export_properties = exporter.export_properties
    update_actions_and_timeline_markers(bpy.context, [armature], export_properties)
    for item in export_properties.action_list:
        item.is_selected = True
    exporter.filepath = str(tmp_path / 'out.psa')

    assert bpy.ops.collection.exporter_export() == {'FINISHED'}
    with PsaReader.from_path(exporter.filepath) as reader:
        assert sorted(reader.sequences.keys()) == ['BroadSword_Drop', 'BroadSword_Equip']
