import pytest

from io_scene_psk_psa.shared.helpers import decode_psx_name, encode_psx_name


def test_encode_psx_name_ascii():
    assert encode_psx_name('Bone_01') == b'Bone_01'


def test_psx_name_round_trip_latin1_characters():
    assert decode_psx_name(encode_psx_name('Café_Ñandú')) == 'Café_Ñandú'


def test_decode_psx_name_uses_latin1():
    assert decode_psx_name(b'\xe9') == 'é'


def test_encode_psx_name_rejects_characters_outside_latin1():
    with pytest.raises(RuntimeError, match='Latin-1'):
        encode_psx_name('Bone€')
