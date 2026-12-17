from __future__ import annotations

from fcdoomwad.core.config.things import (
    THING_FLAGS,
    load_thing_catalog,
    thing_info,
    thing_sprite_candidates,
)


def test_catalog_contains_doom_thing_metadata() -> None:
    catalog = load_thing_catalog()
    assert len(catalog) >= 100
    assert catalog[1].name == "Player 1 Start"
    assert catalog[1].group == "Player Starts"
    assert catalog[3001].name == "Imp"
    assert catalog[3001].sprite.startswith("TROO")
    assert catalog[3001].height > 0


def test_unknown_thing_falls_back() -> None:
    info = thing_info(9999)
    assert info.name == "Thing 9999"
    assert info.group == "Unknown"


def test_thing_flags_and_sprite_candidates() -> None:
    assert dict(THING_FLAGS)[1] == "Easy Skill"
    candidates = thing_sprite_candidates("TROOA2A8")
    assert candidates[0] == "TROOA1"
    assert "TROOA1" in candidates
    assert thing_sprite_candidates("") == []
