from __future__ import annotations

import pytest

from fcdoomwad.resources import ResourceManager
from fcdoomwad.core.wad import WadFile
from fcdoomwad.prefs import Preferences


def test_resource_lookup_and_catalog(fixture_dir, tmp_path) -> None:
    wad = WadFile.load(fixture_dir / "minimal_pwad.wad")
    resources = ResourceManager(Preferences(tmp_path / "options.cfg"))
    assert resources.palette_set(wad).palette_count() == 14
    assert resources.colormap(wad) is not None
    catalog = resources.texture_catalog(wad)
    assert "TESTWALL" in catalog.names()
    assert resources.texture_info(wad, "TESTWALL").width == 16
    assert resources.composite_texture(wad, "TESTWALL").width == 16
    assert resources.flat_image(wad, "FLOOR1").width == 64
    assert resources.sprite_image(wad, "TROOA1").height == 16
    assert "FLOOR1" in resources.flat_names(wad)
    assert "TROOA1" in resources.sprite_names(wad)


def test_missing_resources_are_none(fixture_dir, tmp_path) -> None:
    wad = WadFile.load(fixture_dir / "minimal_pwad.wad")
    resources = ResourceManager(Preferences(tmp_path / "options.cfg"))
    assert resources.composite_texture(wad, "NOT_A_TEXTURE") is None
    assert resources.flat_image(wad, "NOT_A_FLAT") is None
    assert resources.find_lump(wad, "MISSING") is None


def test_base_resource_preference_errors_are_reported(tmp_path) -> None:
    prefs = Preferences(tmp_path / "options.cfg")
    prefs.set("base_iwad", str(tmp_path / "missing.wad"))
    resources = ResourceManager(prefs)
    resources.reload_base()
    assert resources.base_wads == []
    assert resources.base_errors
