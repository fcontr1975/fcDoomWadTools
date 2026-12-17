from __future__ import annotations

import struct
from io import BytesIO

import pytest

from fcdoomwad.core.audio import (
    AudioError,
    doom_sound_info,
    doom_sound_to_wav,
    is_doom_sound,
    is_wav,
    wav_info,
    wav_to_doom_sound,
)


def _wav(
    samples: bytes,
    *,
    channels: int = 1,
    rate: int = 11025,
    sample_width: int = 1,
    format_tag: int = 1,
) -> bytes:
    block_align = channels * sample_width
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        36 + len(samples),
        b"WAVE",
        b"fmt ",
        16,
        format_tag,
        channels,
        rate,
        rate * block_align,
        block_align,
        sample_width * 8,
        b"data",
        len(samples),
    )
    return header + samples


def test_identify_wav_and_doom_sound() -> None:
    data = _wav(bytes(range(16)))
    assert is_wav(data)
    info = wav_info(data)
    assert info.channels == 1
    assert info.sample_rate == 11025
    doom = wav_to_doom_sound(data)
    assert is_doom_sound(doom)
    assert not is_wav(doom)


def test_wav_to_doom_sound_adds_dmx_padding() -> None:
    samples = bytes([10, 20, 30, 40, 50])
    data = wav_to_doom_sound(_wav(samples))
    info = doom_sound_info(data)
    assert info.sample_rate == 11025
    assert info.sample_count == len(samples) + 32
    payload = data[8:]
    assert payload[:16] == bytes([10]) * 16
    assert payload[-16:] == bytes([50]) * 16
    assert payload[16:-16] == samples


def test_doom_sound_to_wav_strips_dmx_padding() -> None:
    samples = bytes([1, 2, 3, 4, 5, 6])
    dmx = wav_to_doom_sound(_wav(samples))
    wav = doom_sound_to_wav(dmx)
    info = wav_info(wav)
    assert info.data_size == len(samples)
    payload = wav[44 : 44 + len(samples)]
    assert payload == samples


def test_doom_sound_without_padding_round_trips() -> None:
    samples = bytes(range(30))
    dmx = wav_to_doom_sound(_wav(samples), dmx_padding=False)
    assert doom_sound_info(dmx).sample_count == len(samples)
    wav = doom_sound_to_wav(dmx)
    assert wav[44:] == samples


def test_16_bit_stereo_wav_is_downmixed() -> None:
    frames = struct.pack(
        "<12h",
        0,
        0,
        32767,
        32767,
        -32768,
        -32768,
        16384,
        16384,
        100,
        300,
        -100,
        -300,
    )
    data = _wav(frames, channels=2, rate=22050, sample_width=2)
    dmx = wav_to_doom_sound(data, dmx_padding=False)
    info = doom_sound_info(dmx)
    assert info.sample_rate == 22050
    assert info.sample_count == 6
    samples = list(dmx[8:])
    assert samples[0] == 128
    assert samples[1] == 255
    assert samples[2] == 1
    assert samples[3] == 192


def test_unsupported_channel_count_is_rejected() -> None:
    data = _wav(bytes(12), channels=3, sample_width=1)
    with pytest.raises(AudioError):
        wav_to_doom_sound(data)


def test_mac_big_endian_doom_sound_rate() -> None:
    payload = bytes([1, 2, 3, 4, 5, 6, 7, 8])
    data = struct.pack("<H", 0x0300) + struct.pack(">H", 22050)
    data += struct.pack("<I", len(payload)) + payload
    info = doom_sound_info(data)
    assert info.big_endian is True
    assert info.sample_rate == 22050
    wav = doom_sound_to_wav(data)
    assert wav_info(wav).sample_rate == 22050


def test_doom_sound_bad_count_is_rejected() -> None:
    data = struct.pack("<HHI", 3, 11025, 9999) + bytes(8)
    with pytest.raises(AudioError):
        doom_sound_info(data)
    assert not is_doom_sound(data)
