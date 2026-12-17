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