from __future__ import annotations

from fcdoomwad.core.maps.mapgroup import (
    create_map_group_lumps,
    detect_map_groups,
    group_for_lump,
    is_map_lump_name,
    is_map_marker,
)
from fcdoomwad.core.wad import WadFile


def test_map_marker_and_lump_names() -> None:
    assert is_map_marker("MAP01")
    assert is_map_marker("E1M1")
    assert not is_map_marker("MAP100")
    assert is_map_lump_name("THINGS")
    assert is_map_lump_name("TEXTMAP")
    assert not is_map_lump_name("PLAYPAL")


def test_detect_groups_and_lookup(fixture_dir) -> None:
    wad = WadFile.load(fixture_dir / "minimal_pwad.wad")
    groups = detect_map_groups(wad.lumps)
    assert [group.marker_name for group in groups] == ["MAP01"]
    group = groups[0]
    assert group.is_complete()
    assert group.format == "doom"
    assert group_for_lump(groups, group.marker_index) is group
    assert group_for_lump(groups, group.end_index) is group
    assert group_for_lump(groups, 0) is None


def test_multi_map_fixture(fixture_dir) -> None:
    wad = WadFile.load(fixture_dir / "multi_map.wad")
    groups = detect_map_groups(wad.lumps)
    assert len(groups) == 2
    assert all(group.is_complete() for group in groups)


def test_create_map_group_lumps() -> None:
    lumps = create_map_group_lumps(
        "MAP07", {"THINGS": b"", "SECTORS": b""}
    )
    names = [lump.name for lump in lumps]
    assert names[0] == "MAP07"
    assert "THINGS" in names
    assert "SECTORS" in names
    assert names.index("THINGS") < names.index("SECTORS")
