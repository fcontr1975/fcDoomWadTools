from __future__ import annotations

import struct
from io import BytesIO

from PIL import Image

import fcdoomwadtool
from fcdoomwad.core.audio import is_doom_sound
from fcdoomwad.core.gfx.patch import decode_patch
from fcdoomwad.core.wad import WadFile


def _png(path, color=(200, 40, 10, 255)) -> None:
    image = Image.new("RGBA", (8, 8), color)
    output = BytesIO()
    image.save(output, format="PNG")
    path.write_bytes(output.getvalue())


def _wav(path) -> None:
    samples = bytes(range(64))
    block_align = 1
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        36 + len(samples),
        b"WAVE",
        b"fmt ",
        16,
        1,
        1,
        11025,
        11025 * block_align,
        block_align,
        8,
        b"data",
        len(samples),
    )
    path.write_bytes(header + samples)


def test_cli_add_converts_image_to_patch(tmp_path, capsys) -> None:
    wad_path = tmp_path / "out.wad"
    assert fcdoomwadtool.main(["create", str(wad_path)]) == 0
    image_path = tmp_path / "averylongname.png"
    _png(image_path)
    assert (
        fcdoomwadtool.main(
            [
                "add",
                str(wad_path),
                str(image_path),
                "--convert",
                "patch",
                "--offset",
                "3",
                "-2",
                "--transparency",
                "none",
            ]
        )
        == 0
    )
    wad = WadFile.load(wad_path)
    assert wad.lumps[-1].name == "AVERYLON"
    patch = decode_patch(wad.lumps[-1].data)
    assert (patch.width, patch.height) == (8, 8)
    assert (patch.left_offset, patch.top_offset) == (3, -2)


def test_cli_add_converts_wav_to_doom_sound(tmp_path) -> None:
    wad_path = tmp_path / "sound.wad"
    assert fcdoomwadtool.main(["create", str(wad_path)]) == 0
    wav_path = tmp_path / "PISTOL.wav"
    _wav(wav_path)
    assert (
        fcdoomwadtool.main(
            ["add", str(wad_path), str(wav_path), "--convert", "doom-sound"]
        )
        == 0
    )
    wad = WadFile.load(wad_path)
    assert wad.lumps[-1].name == "PISTOL"
    assert is_doom_sound(wad.lumps[-1].data)


def test_cli_add_reports_conversion_failure(tmp_path) -> None:
    wad_path = tmp_path / "bad.wad"
    assert fcdoomwadtool.main(["create", str(wad_path)]) == 0
    bad = tmp_path / "bad.png"
    bad.write_bytes(b"not an image")
    assert (
        fcdoomwadtool.main(
            ["add", str(wad_path), str(bad), "--convert", "patch"]
        )
        == 2
    )
    wad = WadFile.load(wad_path)
    assert len(wad) == 0
