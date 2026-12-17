from __future__ import annotations

from collections import defaultdict
from types import SimpleNamespace

from fcdoomwad.prefs import Preferences
from fcdoomwad.ui.actions import (
    KEY_ACTIONS,
    KeyBindingManager,
    chord_from_event,
    event_from_chord,
    normalize_chord,
)


def test_default_action_chords_are_unique_within_context() -> None:
    by_context_and_chord = defaultdict(list)
    for action in KEY_ACTIONS:
        if action.default:
            by_context_and_chord[
                (action.context, normalize_chord(action.default))
            ].append(action.action_id)
    assert all(len(action_ids) == 1 for action_ids in by_context_and_chord.values())


def test_user_binding_translates_to_existing_action_event(tmp_path) -> None:
    prefs = Preferences(tmp_path / "options.cfg")
    prefs.set("keybinds", {"map2d.vertices": "Ctrl+Shift+K"})
    manager = KeyBindingManager(prefs)

    action, translated = manager.translate_event(
        SimpleNamespace(keysym="k", state=0x0005), "map2d"
    )
    assert action is not None and action.action_id == "map2d.vertices"
    assert translated.keysym == "v"
    assert translated.state == 0


def test_clear_user_binding_disables_action(tmp_path) -> None:
    prefs = Preferences(tmp_path / "options.cfg")
    prefs.set("keybinds", {"map2d.vertices": ""})
    manager = KeyBindingManager(prefs)
    action, translated = manager.translate_event(
        SimpleNamespace(keysym="v", state=0), "map2d"
    )
    assert action is None
    assert translated.keysym == "v"


def test_menu_only_action_can_receive_a_binding(tmp_path) -> None:
    prefs = Preferences(tmp_path / "options.cfg")
    prefs.set("keybinds", {"map2d.cleanup_geometry": "K"})
    action, translated = KeyBindingManager(prefs).translate_event(
        SimpleNamespace(keysym="k", state=0), "map2d"
    )
    assert action is not None
    assert action.handler == "cleanup_loose_geometry"
    assert translated is None


def test_udb_visual_movement_bindings_are_defaults() -> None:
    bindings = {action.action_id: action.default for action in KEY_ACTIONS}
    assert bindings["visual.forward"] == "E"
    assert bindings["visual.backward"] == "D"
    assert bindings["visual.strafe_left"] == "S"
    assert bindings["visual.strafe_right"] == "F"
    assert bindings["visual.capture_mouse"] == "W"


def test_user_wasd_profile_overrides_udb_defaults(tmp_path) -> None:
    prefs = Preferences(tmp_path / "options.cfg")
    prefs.set(
        "keybinds",
        {
            "visual.forward": "W",
            "visual.backward": "S",
            "visual.strafe_left": "A",
            "visual.strafe_right": "D",
            "visual.capture_mouse": "Escape",
            "visual.auto_x": "Q",
            "visual.auto_y": "Shift+Q",
            "visual.auto_xy": "Ctrl+Shift+Q",
            "visual.auto_x_ctrl": "Ctrl+Q",
        },
    )
    manager = KeyBindingManager(prefs)
    expected = {
        "visual.forward": "w",
        "visual.backward": "s",
        "visual.strafe_left": "a",
        "visual.strafe_right": "d",
        "visual.capture_mouse": "escape",
        "visual.auto_x_ctrl": "Ctrl+q",
    }
    for action_id, chord in expected.items():
        action = next(item for item in KEY_ACTIONS if item.action_id == action_id)
        assert manager.binding_for(action) == chord


def test_shift_remains_a_run_modifier_when_a_shifted_action_is_rebound(
    tmp_path,
) -> None:
    prefs = Preferences(tmp_path / "options.cfg")
    prefs.set(
        "keybinds",
        {"visual.strafe_left": "A", "visual.auto_y": "Shift+Q"},
    )
    manager = KeyBindingManager(prefs)
    action, translated = manager.translate_event(
        SimpleNamespace(keysym="A", state=0x0001), "visual3d"
    )
    assert action is not None and action.action_id == "visual.strafe_left"
    assert translated.keysym == "s"
    assert translated.state & 0x0001


def test_modifier_and_punctuation_chords_round_trip() -> None:
    for chord in ("Ctrl+Shift+G", "Shift+1", "Ctrl+F9", "bracketleft"):
        assert chord_from_event(event_from_chord(chord)) == normalize_chord(chord)


def test_remapped_visual_movement_press_and_release(tmp_path) -> None:
    from fcdoomwad.ui.map3d_tab import Map3DTab

    prefs = Preferences(tmp_path / "options.cfg")
    prefs.set(
        "keybinds",
        {"visual.forward": "I", "visual.capture_mouse": "Escape"},
    )
    manager = KeyBindingManager(prefs)
    view = object.__new__(Map3DTab)
    view.keys = set()
    view._bound_movement_keys = {}
    captures = []
    view._toggle_mouse_capture = lambda: captures.append(True)
    view.editor = SimpleNamespace(
        keybindings=manager,
        invoke_key_action=lambda action, _target: (
            view._toggle_mouse_capture()
            if action.action_id == "visual.capture_mouse"
            else None
        ),
    )

    view._on_key_press(SimpleNamespace(keysym="i", state=0))
    assert view.keys == {"w"}
    view._on_key_release(SimpleNamespace(keysym="i", state=0))
    assert view.keys == set()
    view._on_key_press(SimpleNamespace(keysym="w", state=0))
    assert view.keys == set()

    view._on_key_press(SimpleNamespace(keysym="Escape", state=0))
    assert captures == [True]

def test_shared_clear_selection_binding_applies_to_both_map_modes(tmp_path) -> None:
    prefs = Preferences(tmp_path / "options.cfg")
    prefs.set("keybinds", {"map2d.clear_selection": "Q"})
    manager = KeyBindingManager(prefs)
    map_action = next(
        action for action in KEY_ACTIONS if action.action_id == "map2d.clear_selection"
    )
    visual_action = next(
        action for action in KEY_ACTIONS if action.action_id == "visual.clear_selection"
    )
    assert manager.binding_for(map_action) == "q"
    assert manager.binding_for(visual_action) == "q"
    assert (
        manager.action_for_event(SimpleNamespace(keysym="q", state=0), "map2d").action_id
        == "map2d.clear_selection"
    )
    assert (
        manager.action_for_event(SimpleNamespace(keysym="q", state=0), "visual3d").action_id
        == "visual.clear_selection"
    )
    assert manager.action_for_event(SimpleNamespace(keysym="c", state=0), "visual3d") is None
    assert manager.is_unbound_default(SimpleNamespace(keysym="c", state=0), "visual3d")


def test_shared_binding_prefers_shared_action_over_mode_specific_conflict(
    tmp_path,
) -> None:
    prefs = Preferences(tmp_path / "options.cfg")
    prefs.set(
        "keybinds",
        {"map2d.clear_selection": "Q", "visual.auto_x": "Q"},
    )
    action = KeyBindingManager(prefs).action_for_event(
        SimpleNamespace(keysym="q", state=0), "visual3d"
    )
    assert action is not None
    assert action.action_id == "visual.clear_selection"


def test_legacy_visual_binding_migrates_into_shared_group(tmp_path) -> None:
    prefs = Preferences(tmp_path / "options.cfg")
    prefs.set("keybinds", {"visual.clear_selection": "R"})
    manager = KeyBindingManager(prefs)
    map_action = next(
        action for action in KEY_ACTIONS if action.action_id == "map2d.clear_selection"
    )
    assert manager.binding_for(map_action) == "r"


def test_shared_clear_binding_drives_3d_key_handler(tmp_path) -> None:
    from fcdoomwad.ui.map3d_tab import Map3DTab

    prefs = Preferences(tmp_path / "options.cfg")
    prefs.set("keybinds", {"map2d.clear_selection": "Q"})
    manager = KeyBindingManager(prefs)
    view = object.__new__(Map3DTab)
    view.keys = set()
    view._bound_movement_keys = {}
    cleared = []
    view._clear_visual_selection = lambda: cleared.append(True)
    view.editor = SimpleNamespace(
        keybindings=manager,
        invoke_key_action=lambda *_args: None,
    )

    assert view._on_key_press(SimpleNamespace(keysym="c", state=0)) == "break"
    assert cleared == []
    assert view._on_key_press(SimpleNamespace(keysym="q", state=0)) == "break"
    assert cleared == [True]


def test_shared_action_groups_resolve_one_default() -> None:
    from fcdoomwad.ui.actions import GROUP_DEFAULT, GROUP_MEMBERS

    assert set(GROUP_DEFAULT) == set(GROUP_MEMBERS)
    for group, members in GROUP_MEMBERS.items():
        assert any(action.default for action in members)
        assert GROUP_DEFAULT[group]


def test_shared_undo_default_remains_ctrl_z_in_both_modes(tmp_path) -> None:
    prefs = Preferences(tmp_path / "options.cfg")
    manager = KeyBindingManager(prefs)
    map_undo = next(
        action for action in KEY_ACTIONS if action.action_id == "map2d.undo"
    )
    visual_undo = next(
        action for action in KEY_ACTIONS if action.action_id == "visual.undo"
    )
    assert manager.binding_for(map_undo) == "Ctrl+z"
    assert manager.binding_for(visual_undo) == "Ctrl+z"
    assert (
        manager.action_for_event(SimpleNamespace(keysym="z", state=0x0004), "map2d").action_id
        == "map2d.undo"
    )
    assert (
        manager.action_for_event(SimpleNamespace(keysym="z", state=0x0004), "visual3d").action_id
        == "visual.undo"
    )


def test_rebound_map_undo_blocks_old_default_in_both_modes(tmp_path) -> None:
    prefs = Preferences(tmp_path / "options.cfg")
    prefs.set("keybinds", {"map2d.undo": "K"})
    manager = KeyBindingManager(prefs)
    assert (
        manager.action_for_event(SimpleNamespace(keysym="k", state=0), "map2d").action_id
        == "map2d.undo"
    )
    assert (
        manager.action_for_event(SimpleNamespace(keysym="k", state=0), "visual3d").action_id
        == "visual.undo"
    )
    for context in ("map2d", "visual3d"):
        chord = SimpleNamespace(keysym="z", state=0x0004)
        assert manager.action_for_event(chord, context) is None
        assert manager.is_unbound_default(chord, context)


def test_rebound_shared_undo_drives_3d_handler_and_blocks_old_key(tmp_path) -> None:
    from fcdoomwad.ui.map3d_tab import Map3DTab

    prefs = Preferences(tmp_path / "options.cfg")
    prefs.set("keybinds", {"map2d.undo": "K"})
    manager = KeyBindingManager(prefs)
    view = object.__new__(Map3DTab)
    view.keys = set()
    view._bound_movement_keys = {}
    calls = []
    view.map_tab = SimpleNamespace(
        undo=lambda: calls.append("undo"),
        redo=lambda: calls.append("redo"),
    )
    view.editor = SimpleNamespace(
        keybindings=manager,
        invoke_key_action=lambda *_args: None,
    )

    assert view._on_key_press(SimpleNamespace(keysym="z", state=0x0004)) == "break"
    assert calls == []
    assert view._on_key_press(SimpleNamespace(keysym="k", state=0)) == "break"
    assert calls == ["undo"]
