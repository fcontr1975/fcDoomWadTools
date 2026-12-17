from __future__ import annotations

from fcdoomwad.core.maps.model import (
    LINEDEF_FLAG_IMPASSABLE,
    LINEDEF_FLAG_TWO_SIDED,
    MapSet,
    apply_sidedef_flags,
    point_in_polygon,
    sync_two_sided_flag,
)


def build_square() -> tuple[MapSet, object, list]:
    mapset = MapSet("TEST")
    sector = mapset.new_sector(0, 128, "FLOOR1", "CEIL1", 160, 0, 1)
    points = [(0, 0), (64, 0), (64, 64), (0, 64)]
    vertices = [mapset.new_vertex(x, y) for x, y in points]
    lines = []
    for index in range(4):
        lines.append(
            mapset.new_linedef(
                vertices[index],
                vertices[(index + 1) % 4],
                front=mapset.new_sidedef(middle="STARTAN3", sector=sector),
            )
        )
    return mapset, sector, lines


def test_element_creation_and_references() -> None:
    mapset, sector, lines = build_square()
    assert len(mapset.vertices) == 4
    assert len(mapset.linedefs) == 4
    assert len(mapset.sidedefs) == 4
    assert set(sector.lines) == set(lines)
    assert mapset.validate() == []
    assert mapset.sector_at(32, 32) is sector
    assert len(mapset.sector_polygons(sector)) == 1


def test_clone_and_state_round_trip() -> None:
    mapset, sector, lines = build_square()
    clone = mapset.clone()
    assert clone.validate() == []
    assert len(clone.linedefs) == len(lines)
    restored = MapSet.from_state(mapset.to_state())
    assert restored.validate() == []
    assert len(restored.sectors) == 1


def test_sidedef_flag_sync() -> None:
    mapset, _sector, lines = build_square()
    line = lines[0]
    assert apply_sidedef_flags(line) is True
    assert line.flags & LINEDEF_FLAG_IMPASSABLE
    line.back = mapset.new_sidedef(sector=mapset.sectors[0])
    assert sync_two_sided_flag(line) is True
    assert line.flags & LINEDEF_FLAG_TWO_SIDED
    assert apply_sidedef_flags(line) is True
    assert not (line.flags & LINEDEF_FLAG_IMPASSABLE)


def test_removal_cleans_references() -> None:
    mapset, sector, lines = build_square()
    mapset.remove_linedef(lines[0])
    assert mapset.validate() == []
    mapset.remove_sector(sector)
    assert mapset.validate() == []


def test_point_in_polygon() -> None:
    square = [(0, 0), (10, 0), (10, 10), (0, 10)]
    assert point_in_polygon(5, 5, square)
    assert not point_in_polygon(15, 5, square)
