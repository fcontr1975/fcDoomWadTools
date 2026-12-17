from __future__ import annotations

import pytest

from fcdoomwad.core.maps.io_doom import read_doom_map, write_doom_map
from fcdoomwad.core.maps.mapgroup import detect_map_groups
from fcdoomwad.core.wad import WadFile
from fcdoomwad.errors import MapFormatError


def minimal_map(fixture_dir):
    wad = WadFile.load(fixture_dir / "minimal_pwad.wad")
    group = next(
        group for group in detect_map_groups(wad.lumps)
        if group.marker_name == "MAP01"
    )
    return wad, group, read_doom_map(wad, group)


def test_read_fixture_map(fixture_dir) -> None:
    _wad, _group, mapset = minimal_map(fixture_dir)
    assert len(mapset.vertices) == 4
    assert len(mapset.linedefs) == 4
    assert len(mapset.sidedefs) == 4
    assert len(mapset.sectors) == 1
    assert len(mapset.things) == 1
    assert mapset.sectors[0].floor_texture == "FLOOR1"
    assert mapset.validate() == []


def test_write_map_round_trip(fixture_dir) -> None:
    wad, group, mapset = minimal_map(fixture_dir)
    original = {name: wad.lumps[index].data for name, index in group.lumps.items()}
    written = write_doom_map(mapset)
    for name in ("THINGS", "LINEDEFS", "SIDEDEFS", "VERTEXES", "SECTORS"):
        assert written[name] == original[name]
    assert set(written) >= {
        "THINGS", "LINEDEFS", "SIDEDEFS", "VERTEXES", "SECTORS",
    }


def test_malformed_element_count_rejected(fixture_dir) -> None:
    wad, group, _mapset = minimal_map(fixture_dir)
    data = bytearray(wad.lumps[group.lumps["LINEDEFS"]].data)
    wad.lumps[group.lumps["LINEDEFS"]] = wad.lumps[group.lumps["LINEDEFS"]].with_data(
        bytes(data[:-1])
    )
    with pytest.raises(MapFormatError):
        read_doom_map(wad, group)
