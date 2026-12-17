"""Audio asset conversion matching SLADE's Doom sound helpers.

SLADE stores Doom sound effects as the 8-bit unsigned mono "DMX" format:
a little-endian header (format ``3``, sample rate, sample count) followed by
samples. The original tools appended 16 leading and 16 trailing padding bytes
that are included in the header count; SLADE adds those by default and strips
them when converting back to WAV.

This module provides that conversion in both directions. It deliberately
fails closed on unsupported WAV layouts instead of writing a corrupt lump.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import List, Optional, Tuple

from ..errors import FCError


class AudioError(FCError):
    """Audio data could not be decoded or converted."""


DOOM_SOUND_FORMAT = 3
DMX_PADDING = 16

WAV_PCM = 1
WAV_ALAW = 6
WAV_ULAW = 7

_SIGN_BIT = 0x80
_QUANT_MASK = 0x0F
_SEG_SHIFT = 4
_SEG_MASK = 0x70
_BIAS = 0x84


@dataclass
class WavInfo:
    format_tag: int
    channels: int
    sample_rate: int
    bits_per_sample: int
    data_size: int
    duration: float

    @property
    def is_supported(self) -> bool:
        return (
            self.channels in (1, 2)
            and self.bits_per_sample % 8 == 0
            and 0 < self.bits_per_sample <= 32
            and self.format_tag in (WAV_PCM, WAV_ALAW, WAV_ULAW)
        )


@dataclass
class DoomSoundInfo:
    sample_rate: int
    sample_count: int
    big_endian: bool = False

    @property
    def has_dmx_padding(self) -> bool:
        return self.sample_count > 33


def is_wav(data: bytes) -> bool:
    return (
        len(data) >= 12
        and data[0:4] == b"RIFF"
        and data[8:12] == b"WAVE"
    )


def is_doom_sound(data: bytes) -> bool:
    try:
        doom_sound_info(data)
    except AudioError:
        return False
    return True


def _find_wav_chunks(data: bytes):
    if not is_wav(data):
        raise AudioError("Not a RIFF/WAVE file")
    offset = 12
    while offset + 8 <= len(data):
        chunk_id = data[offset : offset + 4]
        size = struct.unpack_from("<I", data, offset + 4)[0]
        start = offset + 8
        end = start + size
        if end > len(data):
            raise AudioError(f"WAV chunk {chunk_id!r} is truncated")
        yield chunk_id, data[start:end]
        offset = end + (size & 1)


def wav_info(data: bytes) -> WavInfo:
    fmt: Optional[Tuple[int, int, int, int]] = None
    data_size = 0
    for chunk_id, payload in _find_wav_chunks(data):
        if chunk_id == b"fmt ":
            if len(payload) < 16:
                raise AudioError("WAV fmt chunk is too small")
            tag, channels, rate, _datarate, _block, bps = struct.unpack_from(
                "<HHIIHH", payload, 0
            )
            if tag == 0xFFFE and len(payload) >= 26:
                tag = struct.unpack_from("<H", payload, 24)[0]
            fmt = (tag, channels, rate, bps)
        elif chunk_id == b"data":
            data_size = len(payload)
            if fmt is not None:
                break
    if fmt is None:
        raise AudioError("WAV file has no fmt chunk")
    if not data_size:
        raise AudioError("WAV file has no data chunk")
    tag, channels, rate, bps = fmt
    if channels <= 0:
        raise AudioError("WAV file has no channels")
    duration = data_size / max(1, rate * channels * max(1, bps // 8))
    return WavInfo(tag, channels, rate, bps, data_size, duration)


def doom_sound_info(data: bytes) -> DoomSoundInfo:
    if len(data) < 8:
        raise AudioError("Doom sound lump is too small for a header")
    raw_format, raw_rate, sample_count = struct.unpack_from("<HHI", data, 0)
    big_endian = False
    if raw_format == 0x0300:
        raw_format = 3
        raw_rate = struct.unpack_from(">H", data, 2)[0]
        big_endian = True
    if raw_format != DOOM_SOUND_FORMAT:
        raise AudioError(
            f"Not a Doom sound (format marker {raw_format}, expected 3)"
        )
    if raw_rate <= 0:
        raise AudioError("Doom sound has an invalid sample rate")
    if sample_count <= 4:
        raise AudioError("Doom sound has too few samples")
    if sample_count > len(data) - 8:
        raise AudioError("Doom sound sample count exceeds the lump size")
    return DoomSoundInfo(raw_rate, sample_count, big_endian)


def _pcm16_to_8bits(value: int) -> int:
    value = struct.unpack("<h", struct.pack("<H", value & 0xFFFF))[0]
    result = 128 + (value >> 8)
    if (value & 0x80FF) > 127 and result < 255:
        result += 1
    elif (value & 0x80FF) < -128 and result > 0:
        result -= 1
    return result


def _pcm24_to_8bits(value: int) -> int:
    value = struct.unpack("<i", struct.pack("<I", value & 0xFFFFFF))[0]
    result = value >> 8
    return _pcm16_to_8bits(result)


def _pcm32_to_8bits(value: int) -> int:
    value = struct.unpack("<i", struct.pack("<I", value & 0xFFFFFFFF))[0]
    result = value >> 8
    masked = value & 0x800000FF
    if masked & 0x80000000:
        masked -= 0x100000000
    if masked > 127 and result < 255:
        result += 1
    elif masked < -128 and result > 0:
        result -= 1
    result = struct.unpack("<h", struct.pack("<H", (result >> 8) & 0xFFFF))[0]
    return _pcm16_to_8bits(result)


def _alaw_to_linear(value: int) -> int:
    value ^= 0x55
    result = (value & _QUANT_MASK) << 4
    segment = (value & _SEG_MASK) >> _SEG_SHIFT
    if segment == 0:
        result += 8
    elif segment == 1:
        result += 0x108
    else:
        result += 0x108
        result <<= segment - 1
    return result if (value & _SIGN_BIT) else -result


def _ulaw_to_linear(value: int) -> int:
    value = ~value & 0xFF
    result = ((value & _QUANT_MASK) << 3) + _BIAS
    result <<= (value & _SEG_MASK) >> _SEG_SHIFT
    return (_BIAS - result) if (value & _SIGN_BIT) else (result - _BIAS)


def _wav_samples(data: bytes, info: WavInfo) -> List[int]:
    payload = b""
    found = False
    for chunk_id, chunk in _find_wav_chunks(data):
        if chunk_id == b"data":
            payload = chunk
            found = True
            break
    if not found:
        raise AudioError("WAV file has no data chunk")
    bytes_per_sample = info.bits_per_sample // 8
    sample_count = len(payload) // bytes_per_sample
    payload = payload[: sample_count * bytes_per_sample]
    if info.bits_per_sample == 8:
        samples = list(payload)
    elif info.bits_per_sample == 16:
        samples = [
            _pcm16_to_8bits(value)
            for value in struct.unpack(f"<{sample_count}h", payload)
        ]
    elif info.bits_per_sample == 24:
        samples = []
        for index in range(sample_count):
            offset = index * 3
            value = (
                payload[offset]
                | (payload[offset + 1] << 8)
                | (payload[offset + 2] << 16)
            )
            samples.append(_pcm24_to_8bits(value))
    elif info.bits_per_sample == 32:
        samples = [
            _pcm32_to_8bits(value)
            for value in struct.unpack(f"<{sample_count}i", payload)
        ]
    else:
        raise AudioError(
            f"Unsupported WAV sample size {info.bits_per_sample} bits"
        )
    if info.format_tag == WAV_ALAW:
        samples = [
            _pcm16_to_8bits(_alaw_to_linear(value)) for value in payload
        ]
    elif info.format_tag == WAV_ULAW:
        samples = [
            _pcm16_to_8bits(_ulaw_to_linear(value)) for value in payload
        ]
    return samples


def wav_to_doom_sound(data: bytes, dmx_padding: bool = True) -> bytes:
    """Convert RIFF/WAVE data to a Doom DMX sound lump."""
    info = wav_info(data)
    if not info.is_supported:
        raise AudioError(
            "Only 8/16/24/32-bit PCM, A-law or mu-law mono/stereo WAV files "
            "can be converted to Doom sounds"
        )
    if info.sample_rate > 0xFFFF:
        raise AudioError(
            f"WAV sample rate {info.sample_rate} does not fit the Doom "
            "sound header"
        )
    samples = _wav_samples(data, info)
    if info.channels == 2:
        if len(samples) < 2:
            raise AudioError("Stereo WAV file has no complete samples")
        mono = []
        for index in range(0, len(samples) - 1, 2):
            mono.append((samples[index] + samples[index + 1]) // 2)
        samples = mono
    if not samples:
        raise AudioError("WAV file contains no samples")
    if len(samples) > 0xFFFFFFFF:
        raise AudioError("WAV file is too long for a Doom sound lump")

    count = len(samples)
    payload = bytes(samples)
    if dmx_padding:
        count += DMX_PADDING * 2
        payload = (
            bytes([samples[0]]) * DMX_PADDING
            + payload
            + bytes([samples[-1]]) * DMX_PADDING
        )
    return struct.pack("<HHI", DOOM_SOUND_FORMAT, info.sample_rate, count) + payload


def doom_sound_to_wav(data: bytes, strip_dmx_padding: bool = True) -> bytes:
    """Convert a Doom DMX sound lump to a mono 8-bit PCM WAV file."""
    info = doom_sound_info(data)
    samples = data[8 : 8 + info.sample_count]
    if strip_dmx_padding and info.sample_count > 33:
        end = info.sample_count - DMX_PADDING
        padded = True
        for index in range(DMX_PADDING):
            if samples[index] != samples[DMX_PADDING]:
                padded = False
                break
            if samples[end + index] != samples[end - 1]:
                padded = False
                break
        if padded:
            samples = samples[DMX_PADDING:end]
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        36 + len(samples) + (len(samples) & 1),
        b"WAVE",
        b"fmt ",
        16,
        WAV_PCM,
        1,
        info.sample_rate,
        info.sample_rate,
        1,
        8,
        b"data",
        len(samples),
    )
    output = header + samples
    if len(samples) & 1:
        output += b"\x00"
    return output


__all__ = [
    "AudioError",
    "WavInfo",
    "DoomSoundInfo",
    "is_wav",
    "is_doom_sound",
    "wav_info",
    "doom_sound_info",
    "wav_to_doom_sound",
    "doom_sound_to_wav",
]
