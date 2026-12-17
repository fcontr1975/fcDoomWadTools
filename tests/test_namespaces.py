from __future__ import annotations

from fcdoomwad.core.namespaces import (
    compute_namespaces,
    namespace_label,
    split_marker,
)
from fcdoomwad.core.wad import Lump


def test_split_marker() -> None:
    assert split_marker("F_START") == ("F", "start")
    assert split_marker("ss_end") == ("SS", "end")
    assert split_marker("PLAYPAL") is None


def test_flat_namespace_and_marker_aliases() -> None:
    lumps = [
        Lump.create("F_START"),
        Lump.create("FLOOR1"),
        Lump.create("FLOOR2"),
        Lump.create("FF_END"),
        Lump.create("OUTSIDE"),
    ]
    namespaces = compute_namespaces(lumps)
    assert namespaces == ["flats", "flats", "flats", "flats", None]
    assert namespace_label("flats") == "Flats"


def test_sprite_namespace_nesting_and_end_markers() -> None:
    lumps = [
        Lump.create("P_START"),
        Lump.create("PATCH1"),
        Lump.create("S_START"),
        Lump.create("TROOA1"),
        Lump.create("S_END"),
        Lump.create("P_END"),
    ]
    assert compute_namespaces(lumps) == [
        "patches",
        "patches",
        "sprites",
        "sprites",
        "sprites",
        "patches",
    ]


def test_unclosed_namespace_extends_to_end() -> None:
    lumps = [Lump.create("TX_START"), Lump.create("TEXTURE")]
    assert compute_namespaces(lumps) == ["textures", "textures"]
