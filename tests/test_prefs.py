from __future__ import annotations

from fcdoomwad.prefs import GRID_SIZES, Preferences, normalize_grid_size


def test_grid_sizes_are_powers_of_two() -> None:
    assert GRID_SIZES == (1, 2, 4, 8, 16, 32, 64, 128, 256, 512, 1024)


def test_normalize_grid_size() -> None:
    assert normalize_grid_size(0) == 1
    assert normalize_grid_size(20) == 16
    assert normalize_grid_size(36) == 32
    assert normalize_grid_size(2000) == 1024


def test_preferences_normalize_loaded_grid_size(tmp_path) -> None:
    path = tmp_path / "options.cfg"
    path.write_text('{"grid_size": 54}', encoding="utf-8")
    prefs = Preferences(path)
    assert prefs.get("grid_size") == 64


def test_visual_overlay_color_and_alpha_preferences_normalize(tmp_path) -> None:
    path = tmp_path / "options.cfg"
    path.write_text(
        '{"visual_highlight_color":"not-a-color",'
        '"visual_highlight_alpha":2.0,'
        '"visual_selection_color":"#123ABC",'
        '"visual_selection_alpha":-0.5}',
        encoding="utf-8",
    )
    prefs = Preferences(path)
    assert prefs.get("visual_highlight_color") == "#ffac00"
    assert prefs.get("visual_highlight_alpha") == 1.0
    assert prefs.get("visual_selection_color") == "#123abc"
    assert prefs.get("visual_selection_alpha") == 0.0


def test_property_dialog_positions_normalize(tmp_path) -> None:
    path = tmp_path / "options.cfg"
    path.write_text(
        '{"property_dialog_positions":{'
        '"lines":[10,20],'
        '"sectors":["30","40"],'
        '"things":[1],'
        '"vertices":"bad",'
        '"bad-key":null}}',
        encoding="utf-8",
    )
    prefs = Preferences(path)
    assert prefs.get("property_dialog_positions") == {
        "lines": [10, 20],
        "sectors": [30, 40],
    }
