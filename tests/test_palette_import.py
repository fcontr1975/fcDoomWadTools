from __future__ import annotations

from io import BytesIO

import pytest
from PIL import Image

from fcdoomwad.core.palette import PaletteSet
from fcdoomwad.core.palette_io import load_palette_file, palette_to_gimp, palette_to_jasc


def _colors() -> list[tuple[int, int, int]]:
    return [((i * 7) % 256, (i * 11) % 256, (i * 13) % 256) for i in range(256)]


def test_raw_palette_import() -> None:
    colors = _colors()
    data = bytes(channel for color in colors for channel in color)
    loaded = load_palette_file(data)
    assert loaded == colors


def test_jasc_palette_import_round_trip() -> None:
    colors = _colors()[:64]
    text = palette_to_jasc(colors).encode("utf-8")
    loaded = load_palette_file(text)
    assert loaded[:64] == colors
    assert loaded[64:] == [(0, 0, 0)] * 192


def test_gimp_palette_import_round_trip() -> None:
    colors = _colors()[:16]
    text = palette_to_gimp(colors).encode("utf-8")
    loaded = load_palette_file(text)
    assert loaded[:16] == colors


def test_csv_palette_import() -> None:
    text = b"# comment\n255, 0, 0\n0, 255, 0\n0,0,255\n"
    loaded = load_palette_file(text)
    assert loaded[0] == (255, 0, 0)
    assert loaded[1] == (0, 255, 0)
    assert loaded[2] == (0, 0, 255)
    assert loaded[3] == (0, 0, 0)


def test_palette_image_import() -> None:
    colors = _colors()
    image = Image.new("RGB", (16, 16))
    image.putdata(colors)
    output = BytesIO()
    image.save(output, format="PNG")
    loaded = load_palette_file(output.getvalue())
    assert loaded == colors


def test_palette_image_must_be_square_grid() -> None:
    image = Image.new("RGB", (20, 20), (0, 0, 0))
    output = BytesIO()
    image.save(output, format="PNG")
    with pytest.raises(Exception):
        load_palette_file(output.getvalue())


def test_imported_palette_into_playpal_preserves_other_palettes() -> None:
    original = PaletteSet.from_playpal(bytes(14 * 768))
    imported = [(1, 2, 3)] * 256
    original.palettes[3] = imported
    data = original.to_playpal_bytes()
    reloaded = PaletteSet.from_playpal(data)
    assert reloaded.palette_count() == 14
    assert reloaded.palette(3) == imported
    assert reloaded.palette(0) == [(0, 0, 0)] * 256


def test_palette_exports_round_trip() -> None:
    from fcdoomwad.core.palette_io import (
        palette_to_csv,
        palette_to_image_png,
        palette_to_jasc,
    )

    colors = _colors()
    assert load_palette_file(palette_to_csv(colors).encode()) == colors
    assert load_palette_file(palette_to_jasc(colors).encode()) == colors
    image_palette = load_palette_file(palette_to_image_png(colors))
    assert image_palette == colors
