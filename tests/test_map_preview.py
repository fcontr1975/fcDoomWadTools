from __future__ import annotations

from fcdoomwad.core.maps.mapgroup import detect_map_groups
from fcdoomwad.core.wad import WadFile
from fcdoomwad.ui.map_preview import render_empty_preview, render_map_preview


def test_map_preview_renders_fixture(fixture_dir) -> None:
    wad = WadFile.load(fixture_dir / "minimal_pwad.wad")
    group = detect_map_groups(wad.lumps)[0]
    image = render_map_preview(wad, group, (320, 220))
    assert image.size == (320, 220)
    colors = image.convert("RGB").getcolors(maxcolors=100000)
    assert colors is not None
    assert len(colors) > 3


def test_map_preview_reports_missing_geometry(fixture_dir) -> None:
    wad = WadFile.load(fixture_dir / "minimal_pwad.wad")
    group = detect_map_groups(wad.lumps)[0]
    index = group.lump_index("VERTEXES")
    wad.lumps[index] = wad.lumps[index].with_data(b"")
    image = render_map_preview(wad, group, (320, 220))
    assert image.size == (320, 220)


def test_empty_preview_renders() -> None:
    image = render_empty_preview("Nothing selected", (200, 60))
    assert image.size == (200, 60)
