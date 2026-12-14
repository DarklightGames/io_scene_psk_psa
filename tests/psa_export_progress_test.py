import pytest

from io_scene_psk_psa.psa.builder import PsaBuildSequence, _get_sequence_frame_count


def make_sequence(frame_start: int, frame_end: int, compression_ratio: float = 1.0, key_quota: int = 0):
    sequence = PsaBuildSequence(None, None)  # type: ignore[arg-type]
    sequence.nla_state.frame_start = frame_start
    sequence.nla_state.frame_end = frame_end
    sequence.compression_ratio = compression_ratio
    sequence.key_quota = key_quota
    return sequence


@pytest.mark.parametrize(
    ('frame_start', 'frame_end', 'compression_ratio', 'key_quota', 'expected'),
    [
        (1, 10, 1.0, 0, 10),  # Every frame is sampled.
        (10, 1, 1.0, 0, 10),  # Reversed sequences have the same length.
        (1, 10, 0.5, 0, 5),  # Compression reduces the number of frames...
        (1, 10, 0.5, 8, 8),  # ...but never below the key quota.
        (1, 1, 1.0, 0, 1),  # A single frame.
        (1, 3, 0.0, 0, 1),  # There is always at least one frame.
    ],
)
def test_sequence_frame_count(frame_start, frame_end, compression_ratio, key_quota, expected):
    sequence = make_sequence(frame_start, frame_end, compression_ratio, key_quota)
    assert _get_sequence_frame_count(sequence) == expected
