from __future__ import annotations

from fcdoomwad.core.maps.bsp import read_bsp_map
from fcdoomwad.core.maps.io_doom import read_doom_map
from fcdoomwad.core.maps.mapgroup import detect_map_groups
from fcdoomwad.core.wad import WadFile


def test_read_fixture_bsp(fixture_dir) -> None:
    wad = WadFile.load(fixture_dir / "minimal_pwad.wad")
    group = detect_map_groups(wad.lumps)[0]
    mapset = read_doom_map(wad, group)
    bsp = read_bsp_map(wad, group, mapset)
    assert bsp is not None
    assert bsp.nodes == []
    assert len(bsp.subsectors) == 1
    assert bsp.subsectors[0].sector is mapset.sectors[0]
    assert bsp.subsectors[0].polygon
    assert len(bsp.subsectors[0].segs) == 4


def test_missing_bsp_lumps_returns_none(fixture_dir) -> None:
    wad = WadFile.load(fixture_dir / "minimal_pwad.wad")
    group = detect_map_groups(wad.lumps)[0]
    mapset = read_doom_map(wad, group)
    for name in ("SEGS", "SSECTORS"):
        index = group.lump_index(name)
        wad.lumps[index] = wad.lumps[index].with_data(b"")
    assert read_bsp_map(wad, group, mapset) is None
