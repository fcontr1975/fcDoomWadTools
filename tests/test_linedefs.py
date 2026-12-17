from __future__ import annotations

from fcdoomwad.core.config.linedefs import (
    LINEDEF_FLAGS,
    LINEDEF_SPECIALS,
    linedef_special_name,
)


def test_known_flags_and_specials() -> None:
    assert dict(LINEDEF_FLAGS)[1] == "Impassable"
    assert dict(LINEDEF_FLAGS)[4] == "Two Sided"
    assert LINEDEF_SPECIALS[1].startswith("DR Door Open")
    assert linedef_special_name(1) == LINEDEF_SPECIALS[1]


def test_unknown_special_falls_back() -> None:
    assert linedef_special_name(60000) == "Unknown"
