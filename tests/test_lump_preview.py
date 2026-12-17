from __future__ import annotations

from fcdoomwad.core.palette import Colormap, PaletteSet
from fcdoomwad.ui.lump_preview import (
    render_colormap_preview,
    render_endoom_preview,
    render_palette_preview,
)


def test_palette_preview_renders(fixture_dir) -> None:
    image = render_palette_preview((fixture_dir / "playpal.lmp").read_bytes(), (120, 80))
    assert image.size[0] <= 120
    assert image.size[1] <= 80
    assert image.getcolors(maxcolors=100000)


def test_colormap_preview_renders() -> None:
    palettes = PaletteSet.fallback()
    colormap = Colormap.from_bytes(bytes(range(256)) * 34)
    data = b"".join(colormap.maps)
    image = render_colormap_preview(data, palettes, (120, 120))
    assert image.size[0] <= 120
    assert image.getcolors(maxcolors=100000)


def test_endoom_preview_renders() -> None:
    data = bytes([65, 0x1F] * (80 * 25))
    image = render_endoom_preview(data)
    assert image.size == (640, 400)
    assert len(image.getcolors(maxcolors=100000)) > 1
