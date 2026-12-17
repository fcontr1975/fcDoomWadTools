"""Cheap, conservative lump data detection.

Detection is intentionally structural rather than trying to fully decode
images. Full decoders report their own errors when a viewer is opened.
"""

from __future__ import annotations

import re
import struct
from typing import Optional

from ..util import is_probably_text
from .lump_types import (
    AUDIO,
    BINARY,
    COLORMAP,
    DEMO,
    EMPTY,
    ENDOOM,
    FLAT,
    IMAGE_FILE,
    MAP_ELEMENT,
    MAP_MARKER,
    PALETTE,
    PATCH,
    PNAMES,
    SPRITE,
    TEXT,
    TEXTUREX,
    TEXTURES_TEXT,
    DetectionResult,
    LumpType,
)
from .wad import Lump

_MAP_MARKER_RE = re.compile(r"^(?:E\dM\d|MAP\d\d)$", re.IGNORECASE)

_KNOWN_FLAT_SIZES = {
    2 * 2,
    10 * 12,
    16 * 16,
    32 * 32,
    32 * 64,
    48 * 48,
    64 * 64,
    64 * 65,
    64 * 128,
    80 * 50,
    128 * 128,
    160 * 100,
    256 * 34,
    256 * 66,
    256 * 200,
    256 * 256,
    320 * 200,
    512 * 512,
    560 * 200,
    640 * 400,
    1024 * 1024,
    2048 * 2048,
    4096 * 4096,
}

_TEXT_NAMES = {
    "DEHACKED",
    "MAPINFO",
    "UMAPINFO",
    "EMAPINFO",
    "DECORATE",
    "ZSCRIPT",
    "ACS",
    "SCRIPTS",
    "LANGUAGE",
    "SBARINFO",
    "MENUDEF",
    "KEYCONF",
    "GLDEFS",
    "ANIMDEFS",
    "SNDINFO",
    "SNDSEQ",
    "TERRAIN",
    "TEXTURES",
    "READ",
    "README",
    "LICENSE",
    "CREDITS",
    "HELP",
    "INFO",
    "COMPLETE",
}

_IMAGE_SIGNATURES = (
    (b"\x89PNG\r\n\x1a\n", "PNG"),
    (b"\xff\xd8\xff", "JPEG"),
    (b"GIF87a", "GIF"),
    (b"GIF89a", "GIF"),
    (b"BM", "BMP"),
    (b"II*\x00", "TIFF"),
    (b"MM\x00*", "TIFF"),
)

_AUDIO_SIGNATURES = (
    (b"MThd", "MIDI"),
    (b"MUS\x1a", "MUS"),
    (b"OggS", "OGG"),
    (b"fLaC", "FLAC"),
)


def _looks_like_patch(data: bytes) -> bool:
    if len(data) < 12:
        return False
    try:
        width, height, _left, _top = struct.unpack_from("<HHhh", data, 0)
    except struct.error:
        return False
    if width <= 0 or height <= 0 or width > 4096 or height > 4096:
        return False
    table_end = 8 + width * 4
    if table_end > len(data):
        return False
    for column in range(width):
        offset = struct.unpack_from("<I", data, 8 + column * 4)[0]
        if offset < table_end or offset >= len(data):
            return False
    return True


def _patch_details(data: bytes) -> str:
    try:
        width, height, left, top = struct.unpack_from("<HHhh", data, 0)
        return f"{width}x{height}, offsets {left},{top}"
    except struct.error:
        return ""


def _flat_details(data: bytes) -> str:
    from .gfx.flat import infer_flat_size

    try:
        width, height = infer_flat_size(data)
        return f"{width}x{height} flat"
    except Exception:
        return f"{len(data)} bytes"


def _valid_control_name(field: bytes) -> bool:
    nul = field.find(b"\x00")
    if nul >= 0:
        name = field[:nul]
        if any(field[nul:]):
            return False
    else:
        name = field
    if not name:
        return False
    return all(32 <= byte <= 126 for byte in name)


def _looks_like_boom_animated(data: bytes) -> bool:
    if len(data) <= 23:
        return False
    if (len(data) - 1) % 23 != 0:
        return False
    stop_offset = len(data) - 1
    if data[stop_offset] != 255:
        return False
    for offset in range(0, stop_offset, 23):
        if data[offset] not in (0, 1, 2, 3):
            return False
        if not _valid_control_name(data[offset + 1 : offset + 10]):
            return False
        if not _valid_control_name(data[offset + 10 : offset + 19]):
            return False
    return True


def _looks_like_boom_switches(data: bytes) -> bool:
    if len(data) <= 20:
        return False
    if len(data) % 20 == 0:
        stop_offset = len(data) - 20
        stop_record = data[stop_offset:]
        if stop_record[:18] != b"\x00" * 18:
            return False
        switch_type = struct.unpack_from("<H", stop_record, 18)[0]
        if switch_type != 0:
            return False
        complete_end = stop_offset
    elif len(data) % 20 == 2:
        stop_offset = len(data) - 2
        if data[stop_offset : stop_offset + 2] != b"\x00\x00":
            return False
        complete_end = stop_offset
    else:
        return False
    for offset in range(0, complete_end, 20):
        switch_type = struct.unpack_from("<H", data, offset + 18)[0]
        if switch_type not in (1, 2, 3, 4):
            return False
        if not _valid_control_name(data[offset : offset + 9]):
            return False
        if not _valid_control_name(data[offset + 9 : offset + 18]):
            return False
    return True


def _looks_like_doom_sound(data: bytes) -> bool:
    if len(data) <= 8:
        return False
    try:
        head, samplerate, samples = struct.unpack_from("<HHI", data, 0)
    except struct.error:
        return False
    if head == 0x0300:
        try:
            samplerate = struct.unpack_from(">H", data, 2)[0]
        except struct.error:
            return False
        head = 3
    return (
        head == 3
        and samplerate >= 8000
        and 4 < samples <= len(data) - 8
    )


def _looks_like_control_text(data: bytes) -> bool:
    if b"\x00" in data:
        return False
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        try:
            data.decode("latin-1")
        except UnicodeDecodeError:
            return False
    return is_probably_text(data)


def detect_lump(
    lump: Lump,
    namespace: Optional[str] = None,
    map_role: Optional[str] = None,
) -> DetectionResult:
    """Detect a lump's type.

    map_role is "marker" or "element" when the lump belongs to a detected map
    group. Namespaces are advisory hints (sprites/flats/patches/textures).
    """
    name = lump.upper_name
    data = lump.data
    size = len(data)

    if map_role == "marker":
        return DetectionResult(MAP_MARKER, namespace, "Map marker")
    if map_role == "element":
        if name == "TEXTMAP":
            return DetectionResult(MAP_ELEMENT, namespace, "UDMF text map")
        if name == "ENDMAP":
            return DetectionResult(MAP_ELEMENT, namespace, "UDMF terminator")
        return DetectionResult(MAP_ELEMENT, namespace, "Map lump")

    if size == 0:
        return DetectionResult(EMPTY, namespace, "Empty lump")

    if name == "PLAYPAL":
        return DetectionResult(PALETTE, namespace, f"{size} bytes")
    if name == "COLORMAP":
        return DetectionResult(COLORMAP, namespace, f"{size} bytes")
    if name in ("TEXTURE1", "TEXTURE2"):
        return DetectionResult(TEXTUREX, namespace, f"{size} bytes")
    if name == "PNAMES":
        return DetectionResult(PNAMES, namespace, f"{size} bytes")
    if name == "ENDOOM":
        return DetectionResult(ENDOOM, namespace, f"{size} bytes")
    if name.startswith("DEMO"):
        return DetectionResult(DEMO, namespace, f"{size} bytes")

    if name == "ANIMATED":
        if _looks_like_boom_animated(data):
            return DetectionResult(BINARY, namespace, "Boom binary ANIMATED control lump")
        if _looks_like_control_text(data):
            return DetectionResult(TEXT, namespace, "ANIMATED text definition")
        return DetectionResult(BINARY, namespace, "Uncertain ANIMATED control data")

    if name == "SWITCHES":
        if _looks_like_boom_switches(data):
            return DetectionResult(BINARY, namespace, "Boom binary SWITCHES control lump")
        if _looks_like_control_text(data):
            return DetectionResult(TEXT, namespace, "SWITCHES text definition")
        return DetectionResult(BINARY, namespace, "Uncertain SWITCHES control data")

    if name == "TEXTURES":
        return DetectionResult(TEXTURES_TEXT, namespace, "ZDoom TEXTURES")
    if name in _TEXT_NAMES:
        return DetectionResult(TEXT, namespace, "Named text lump")

    for signature, label in _IMAGE_SIGNATURES:
        if data.startswith(signature):
            return DetectionResult(IMAGE_FILE, namespace, label)

    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return DetectionResult(IMAGE_FILE, namespace, "WebP")
    if data.startswith(b"RIFF") and data[8:12] == b"WAVE":
        return DetectionResult(AUDIO, namespace, "WAV")
    if data.startswith(b"FORM") and data[8:12] in (b"AIFF", b"AIFC"):
        return DetectionResult(AUDIO, namespace, "AIFF")
    if (
        len(data) >= 128
        and data[0] == 0x0A
        and data[1] in (0, 2, 3, 5)
        and data[2] == 1
        and data[3] == 8
    ):
        return DetectionResult(IMAGE_FILE, namespace, "PCX")
    if len(data) >= 18 and data[-18:-14] == b"TRUE":
        return DetectionResult(IMAGE_FILE, namespace, "TGA")

    for signature, label in _AUDIO_SIGNATURES:
        if data.startswith(signature):
            return DetectionResult(AUDIO, namespace, label)

    if name.startswith("D_") and size > 8:
        return DetectionResult(AUDIO, namespace, "Doom sound")
    if _looks_like_doom_sound(data) and size not in _KNOWN_FLAT_SIZES:
        return DetectionResult(AUDIO, namespace, "Doom sound")

    if (size == 768 or size == 14 * 768) and ("PAL" in name or name == "PLAYPAL"):
        return DetectionResult(PALETTE, namespace, f"{size} bytes")

    if namespace == "flats":
        return DetectionResult(FLAT, namespace, _flat_details(data))
    if namespace in ("patches", "sprites"):
        if _looks_like_patch(data):
            lump_type = SPRITE if namespace == "sprites" else PATCH
            return DetectionResult(lump_type, namespace, _patch_details(data))
        return DetectionResult(BINARY, namespace, f"{size} bytes")

    if _looks_like_patch(data):
        return DetectionResult(PATCH, namespace, _patch_details(data))

    if size == 4096 or size == 16384:
        return DetectionResult(FLAT, namespace, _flat_details(data), confidence=0.7)

    if SIZE_IS_FLAT(size):
        return DetectionResult(FLAT, namespace, _flat_details(data), confidence=0.55)

    if is_probably_text(data):
        return DetectionResult(TEXT, namespace, "Text")

    return DetectionResult(BINARY, namespace, f"{size} bytes")


def SIZE_IS_FLAT(size: int) -> bool:
    if size <= 0:
        return False
    root = int(size**0.5)
    return root * root == size and 1 <= root <= 1024


__all__ = ["detect_lump", "DetectionResult", "LumpType"]
