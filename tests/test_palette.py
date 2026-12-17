from __future__ import annotations

import pytest

from fcdoomwad.core.palette import Colormap, PaletteSet
from fcdoomwad.errors import GfxError


def test_playpal_round_trip(fixture_dir) -> None:
    data = (fixture_dir / "playpal.lmp").read_bytes()
    palettes = PaletteSet.from_playpal(data)
    assert palettes.palette_count() == 14
    assert len(palettes.base) == 256
    assert palettes.to_playpal_bytes() == data


def test_palette_indexing_and_conversion(fixture_dir) -> None:
    palettes = PaletteSet.from_playpal((fixture_dir / "playpal.lmp").read_bytes())
    rgba = palettes.to_rgba(bytes([0, 1, 2, 3]), None)
    assert len(rgba) == 16
    assert palettes.nearest_color(palettes.base[7]) == 7


def test_fallback_palette_is_usable() -> None:
    palettes = PaletteSet.fallback()
    assert palettes.palette_count() >= 1
    assert len(palettes.palette(0)) == 256


def test_colormap_remap(fixture_dir) -> None:
    colormap = Colormap.from_bytes(bytes(range(256)) * 34)
    assert len(colormap.maps) == 34
    remapped = colormap.remap(bytes([0, 1, 2, 3]), level=0)
    assert len(remapped) == 4


def test_bad_palette_size_rejected() -> None:
    with pytest.raises(GfxError):
        PaletteSet.from_playpal(b"\x00" * 10)
