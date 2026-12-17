from __future__ import annotations

from fcdoomwad.core.maps.model import (
    LINEDEF_FLAG_IMPASSABLE,
    LINEDEF_FLAG_TWO_SIDED,
    MapSet,
    apply_sidedef_flags,
    sidedef_flag_mismatch,
    sync_two_sided_flag,
)


def make_line() -> tuple[MapSet, object]:
    mapset = MapSet("FLAGS")
    sector = mapset.new_sector(0, 128, "FLOOR1", "CEIL1", 160, 0, 0)
    v1 = mapset.new_vertex(0, 0)
    v2 = mapset.new_vertex(64, 0)
    line = mapset.new_linedef(
        v1, v2, front=mapset.new_sidedef(sector=sector)
    )
    return mapset, line


def test_flag_helpers_report_mismatches() -> None:
    mapset, line = make_line()
    assert sidedef_flag_mismatch(line) is None
    line.flags |= LINEDEF_FLAG_TWO_SIDED
    assert "no back sidedef" in sidedef_flag_mismatch(line)
    assert sync_two_sided_flag(line) is True
    assert not (line.flags & LINEDEF_FLAG_TWO_SIDED)


def test_back_sidedef_enables_two_sided_and_clears_impassable() -> None:
    mapset, line = make_line()
    apply_sidedef_flags(line)
    assert line.flags & LINEDEF_FLAG_IMPASSABLE
    line.back = mapset.new_sidedef(sector=mapset.sectors[0])
    assert apply_sidedef_flags(line) is True
    assert line.flags & LINEDEF_FLAG_TWO_SIDED
    assert not (line.flags & LINEDEF_FLAG_IMPASSABLE)
    assert sidedef_flag_mismatch(line) is None
