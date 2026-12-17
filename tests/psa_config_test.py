"""Pins the parsing of the `.config` files that UEViewer writes next to the PSA files it exports."""

import pytest

from io_scene_psk_psa.psa.config import REMOVE_TRACK_LOCATION, REMOVE_TRACK_ROTATION, read_psa_config


def write_config(tmp_path, contents: str) -> str:
    path = tmp_path / 'anims.config'
    path.write_text(contents)
    return str(path)


def test_remove_tracks_flags(tmp_path):
    path = write_config(
        tmp_path,
        '[RemoveTracks]\nWalk.0=trans\nWalk.1=rot\nWalk.2=all\nWalk.3=something_else\n',
    )
    config = read_psa_config(['Walk'], path)
    assert config.sequence_bone_flags == {
        'Walk': {
            0: REMOVE_TRACK_LOCATION,
            1: REMOVE_TRACK_ROTATION,
            2: REMOVE_TRACK_LOCATION | REMOVE_TRACK_ROTATION,
            3: 0,
        }
    }


def test_keys_without_values_are_accepted(tmp_path):
    # UEViewer writes keys with no `=`, which `ConfigParser` would reject without the workaround in `config.py`.
    path = write_config(tmp_path, '[Unrelated]\nSomeKey\nAnotherKey\n\n[RemoveTracks]\nWalk.0=trans\n')
    config = read_psa_config(['Walk'], path)
    assert config.sequence_bone_flags == {'Walk': {0: REMOVE_TRACK_LOCATION}}


def test_sequence_names_are_matched_case_insensitively(tmp_path):
    # `ConfigParser` lowercases keys, so the original casing is recovered from the PSA's sequence names.
    path = write_config(tmp_path, '[RemoveTracks]\nRUN_Fast.4=rot\n')
    config = read_psa_config(['Idle', 'Run_Fast'], path)
    assert config.sequence_bone_flags == {'Run_Fast': {4: REMOVE_TRACK_ROTATION}}


def test_sequence_names_with_dots(tmp_path):
    # Only the last `.N` is the bone index.
    path = write_config(tmp_path, '[RemoveTracks]\nAttack.Heavy.12=all\n')
    config = read_psa_config(['Attack.Heavy'], path)
    assert config.sequence_bone_flags == {'Attack.Heavy': {12: REMOVE_TRACK_LOCATION | REMOVE_TRACK_ROTATION}}


@pytest.mark.parametrize(
    'contents',
    [
        '[RemoveTracks]\nUnknownSequence.0=all\n',  # The sequence is not in the PSA.
        '[RemoveTracks]\nWalk=all\n',  # No bone index.
        '[RemoveTracks]\nWalk.x=all\n',  # The bone index is not a number.
        '[SomethingElse]\nWalk.0=all\n',  # Not in the `RemoveTracks` section.
        '',
    ],
)
def test_ignored_entries(tmp_path, contents):
    config = read_psa_config(['Walk'], write_config(tmp_path, contents))
    assert config.sequence_bone_flags == {}
