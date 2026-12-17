from __future__ import annotations

import struct

from fcdoomwad.core.detect import detect_lump
from fcdoomwad.core.lump_types import BINARY, FLAT, IMAGE_FILE, MAP_MARKER, PALETTE, PATCH, SPRITE, TEXT
from fcdoomwad.core.wad import Lump


def fixture_lump(fixture_dir, name):
    from fcdoomwad.core.wad import WadFile

    wad = WadFile.load(fixture_dir / "minimal_pwad.wad")
    return wad.lumps[wad.find_lump(name)]


def test_known_lump_names(fixture_dir) -> None:
    assert detect_lump(fixture_lump(fixture_dir, "PLAYPAL")).lump_type == PALETTE
    assert detect_lump(fixture_lump(fixture_dir, "README")).lump_type == TEXT
    assert detect_lump(fixture_lump(fixture_dir, "MAP01"), map_role="marker").lump_type == MAP_MARKER


def test_namespace_driven_graphics(fixture_dir) -> None:
    patch = fixture_lump(fixture_dir, "PATCH1")
    flat = fixture_lump(fixture_dir, "FLOOR1")
    sprite = fixture_lump(fixture_dir, "TROOA1")
    assert detect_lump(patch, "patches").lump_type in (PATCH, BINARY)
    assert detect_lump(flat, "flats").lump_type == FLAT
    assert detect_lump(sprite, "sprites").lump_type == SPRITE


def test_image_signature_detection() -> None:
    png = Lump.create("PHOTO", b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)
    assert detect_lump(png).lump_type == IMAGE_FILE


def test_switches_binary_and_text_are_distinguished() -> None:
    binary = b"".join(struct.pack("<9s9sH", b"SW1EXIT", b"SW2EXIT", 0) for _ in range(2))
    text = b"switch SW1EXIT on sound 1\n"
    assert detect_lump(Lump.create("SWITCHES", binary)).lump_type == BINARY
    assert detect_lump(Lump.create("SWITCHES", text)).lump_type == TEXT


def test_container_signatures_do_not_confuse_wav_webp_or_pcx() -> None:
    from fcdoomwad.core.lump_types import AUDIO

    wav = Lump.create("SOUND", b"RIFF" + struct.pack("<I", 0) + b"WAVEfmt " + b"\x00" * 32)
    assert detect_lump(wav).lump_type == AUDIO
    assert detect_lump(wav).details == "WAV"
    webp = Lump.create(
        "PHOTO", b"RIFF" + struct.pack("<I", 0) + b"WEBPVP8 " + b"\x00" * 32
    )
    assert detect_lump(webp).lump_type == IMAGE_FILE
    assert detect_lump(webp).details == "WebP"
    pcx = Lump.create(
        "PHOTO",
        bytes([0x0A, 5, 1, 8]) + b"\x00" * 124,
    )
    assert detect_lump(pcx).lump_type == IMAGE_FILE
    assert detect_lump(pcx).details == "PCX"
    fake_pcx = Lump.create("DATA", bytes([0x0A, 9, 1, 8]) + b"\x00" * 124)
    assert detect_lump(fake_pcx).lump_type != IMAGE_FILE


def test_doom_sound_detection_requires_a_sane_header() -> None:
    from fcdoomwad.core.lump_types import AUDIO

    sound = struct.pack("<HHI", 3, 11025, 100) + bytes(range(100))
    result = detect_lump(Lump.create("PISTOL", sound))
    assert result.lump_type == AUDIO
    assert result.details == "Doom sound"
    mac = (
        struct.pack("<H", 0x0300)
        + struct.pack(">H", 22050)
        + struct.pack("<I", 100)
        + bytes(range(100))
    )
    assert detect_lump(Lump.create("PISTOL", mac)).details == "Doom sound"
    bad = struct.pack("<HHI", 3, 100, 100) + bytes(range(100))
    assert detect_lump(Lump.create("PISTOL", bad)).lump_type != AUDIO
