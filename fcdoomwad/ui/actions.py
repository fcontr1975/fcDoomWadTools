"""Shared keyboard action catalog and key chord helpers."""

from __future__ import annotations

from dataclasses import dataclass, replace
from types import SimpleNamespace
from typing import Dict, Optional, Tuple

CONTROL = 0x0004
SHIFT = 0x0001
ALT = 0x0008
MODIFIER_MASKS = {"Ctrl": CONTROL, "Alt": ALT, "Shift": SHIFT}


@dataclass(frozen=True)
class KeyAction:
    action_id: str
    label: str
    context: str
    default: Optional[str] = None
    handler: Optional[str] = None
    args: Tuple[object, ...] = ()
    target: Optional[str] = None
    group: Optional[str] = None


def _a(action_id, label, context, default=None, handler=None, args=(), target=None):
    return KeyAction(action_id, label, context, default, handler, args, target)


_ACTIONS = [
    _a("app.new_wad", "New empty WAD", "global", "Ctrl+N", "new_wad"),
    _a("app.open_wad", "Open WAD", "global", "Ctrl+O", "open_wad_dialog"),
    _a("app.save", "Save active document", "global", "Ctrl+S", "save_active"),
    _a("app.save_as", "Save As", "global", "Ctrl+Shift+S", "save_active_as"),
    _a("app.close", "Close active tab", "global", "Ctrl+W", "close_active_tab"),
    _a("app.quit", "Quit", "global", "Ctrl+Q", "on_closing"),
    _a("app.preferences", "Open Preferences", "global", "Ctrl+comma", "show_preferences"),
    _a("app.undo", "Undo", "global", "Ctrl+Z", "undo"),
    _a("app.redo", "Redo", "global", "Ctrl+Y", "redo"),
    _a("app.redo_alt", "Redo (alternate)", "global", "Ctrl+Shift+Z", "redo"),
    _a("app.copy", "Copy selection", "global", "Ctrl+C", "copy"),
    _a("app.cut", "Cut selection", "global", "Ctrl+X", "cut"),
    _a("app.paste", "Paste", "global", "Ctrl+V", "paste"),
    _a("app.delete", "Delete selection", "global", "Delete", "delete"),
    _a("app.rename", "Rename lump", "global", "F2", "rename"),
    _a("app.select_all", "Select all", "global", "Ctrl+A", "select_all"),
    _a("app.find", "Find / filter", "global", "Ctrl+F", "focus_find"),
    _a("app.grid_larger", "Increase map grid", "global", "bracketleft", "grid_larger"),
    _a("app.grid_smaller", "Decrease map grid", "global", "bracketright", "grid_smaller"),
    _a("app.next_tab", "Next tab", "global", "Ctrl+Tab", "next_tab"),
    _a("app.previous_tab", "Previous tab", "global", "Ctrl+Shift+Tab", "previous_tab"),
    _a("app.texture_browser", "Browse textures", "global", handler="open_browser"),
    _a("app.new_map", "New map", "global", handler="new_map"),
    _a("app.add_lump", "Add lump", "global", handler="add_lump"),
    _a("app.import_files", "Import files", "global", handler="import_files"),
    _a("app.import_from_wad", "Import lumps from WAD", "global", handler="import_from_wad"),
    _a("app.export_selected", "Export selected", "global", handler="export_selected"),
    _a("app.validate_wad", "Validate WAD", "global", handler="validate_wad"),
    _a("app.reload_resources", "Reload base resources", "global", handler="reload_resources"),
    _a("app.about", "About", "global", handler="show_about"),

    _a("map2d.vertices", "Vertices mode", "map2d", "V"),
    _a("map2d.linedefs", "Linedefs mode", "map2d", "L"),
    _a("map2d.sectors", "Sectors mode", "map2d", "S"),
    _a("map2d.things", "Things mode", "map2d", "T"),
    _a("map2d.open_3d", "Open 3D visual mode", "map2d", "W"),
    _a("map2d.open_3d_sync", "Open 3D with selection sync", "map2d", "Shift+W"),
    _a("map2d.clear_selection", "Clear selection", "map2d", "C"),
    _a("map2d.highlight", "Toggle highlight", "map2d", "H"),
    _a("map2d.full_brightness", "Toggle full brightness", "map2d", "B"),
    _a("map2d.dissolve", "Dissolve / remove draw point", "map2d", "BackSpace"),
    _a("map2d.remove_first_draw_point", "Remove first draw point", "map2d", "Ctrl+BackSpace"),
    _a("map2d.insert", "Insert map element", "map2d", "Insert"),
    _a("map2d.fit", "Fit map to view", "map2d", "Home"),
    _a("map2d.scroll_left", "Scroll map left", "map2d", "Left"),
    _a("map2d.scroll_right", "Scroll map right", "map2d", "Right"),
    _a("map2d.scroll_up", "Scroll map up", "map2d", "Up"),
    _a("map2d.scroll_down", "Scroll map down", "map2d", "Down"),
    _a("map2d.accept", "Accept / finish operation", "map2d", "Return"),
    _a("map2d.cancel", "Cancel operation", "map2d", "Escape"),
    _a("map2d.grow_grid", "Increase grid size", "map2d", "bracketleft"),
    _a("map2d.shrink_grid", "Decrease grid size", "map2d", "bracketright"),
    _a("map2d.grid", "Toggle grid display", "map2d", "Alt+G"),
    _a("map2d.dynamic_grid", "Toggle dynamic grid", "map2d", "Ctrl+Alt+G"),
    _a("map2d.coordinates", "Go to coordinates", "map2d", "Ctrl+Shift+G"),
    _a("map2d.make_sector", "Make Sector", "map2d", "M"),
    _a("map2d.edit_selection", "Edit Selection", "map2d", "E"),
    _a("map2d.draw_lines", "Draw Lines", "map2d", "Ctrl+D"),
    _a("map2d.draw_rectangle", "Draw Rectangle", "map2d", "Ctrl+Shift+D"),
    _a("map2d.draw_ellipse", "Draw Ellipse", "map2d", "Shift+Alt+D"),
    _a("map2d.draw_curve", "Draw Curve", "map2d", "Ctrl+Alt+D"),
    _a("map2d.draw_curve_alt", "Draw Curve (alternate)", "map2d", "Ctrl+Shift+Alt+D", target="Ctrl+Alt+D"),
    _a("map2d.flip", "Flip linedefs / sector boundaries", "map2d", "F"),
    _a("map2d.flip_sides", "Flip sidedefs", "map2d", "Shift+F"),
    _a("map2d.join_sectors", "Join sectors", "map2d", "J"),
    _a("map2d.merge_sectors", "Merge sectors", "map2d", "Shift+J"),
    _a("map2d.brightness_gradient", "Brightness gradient", "map2d", "G"),
    _a("map2d.floor_gradient", "Floor-height gradient", "map2d", "Ctrl+G"),
    _a("map2d.ceiling_gradient", "Ceiling-height gradient", "map2d", "Shift+G"),
    _a("map2d.sync_things", "Toggle synchronized things", "map2d", "Shift+T"),
    _a("map2d.point_things", "Point things at cursor", "map2d", "Shift+L"),
    _a("map2d.point_things_away", "Point things away from cursor", "map2d", "Ctrl+Shift+L", "point_things_at_cursor", (True,)),
    _a("map2d.align_things", "Align things to linedefs", "map2d", "Ctrl+Shift+A"),
    _a("map2d.single_sided", "Keep single-sided linedefs", "map2d", "Shift+1"),
    _a("map2d.double_sided", "Keep double-sided linedefs", "map2d", "Shift+2"),
    _a("map2d.run_wad", "Run current WAD", "map2d", "F9"),
    _a("map2d.test_position", "Test from position", "map2d", "Ctrl+F9"),
    _a("map2d.find_replace", "Find and Replace", "map2d", "F3"),
    _a("map2d.analysis", "Map Analysis", "map2d", "F4"),
    _a("map2d.copy_properties", "Copy properties", "map2d", "Ctrl+Shift+C"),
    _a("map2d.paste_properties", "Paste properties", "map2d", "Ctrl+Alt+V"),
    _a("map2d.paste_properties_alt", "Paste properties (alternate)", "map2d", "Ctrl+Shift+V", target="Ctrl+Alt+V"),
    _a("map2d.repair_sectors", "Repair Sectors", "map2d", handler="show_repair_sectors"),
    _a("map2d.cleanup_geometry", "Cleanup Loose Geometry", "map2d", handler="cleanup_loose_geometry"),
    _a("map2d.split_lines", "Split Linedefs", "map2d", handler="split_selected_linedefs"),
    _a("map2d.align_lines", "Align Linedefs", "map2d", handler="align_linedefs"),
    _a("map2d.make_sector_mode", "Make Sector Mode", "map2d", handler="toggle_make_sector_mode"),
    _a("map2d.draw_grid", "Draw Grid", "map2d", handler="begin_draw_grid"),
    _a("map2d.shape_radial", "Toggle radial shape drawing", "map2d", handler="toggle_shape_radial"),
    _a("map2d.things_at_vertices", "Toggle things at shape vertices", "map2d", handler="toggle_place_things_at_vertices"),
    _a("map2d.continuous_drawing", "Toggle continuous drawing", "map2d", handler="toggle_continuous_drawing"),
    _a("map2d.auto_close", "Toggle auto-close drawing", "map2d", handler="toggle_auto_close_drawing"),
    _a("map2d.select_similar", "Select Similar", "map2d", handler="select_similar"),
    _a("map2d.thing_filters", "Thing Filters", "map2d", handler="show_thing_filters"),
    _a("map2d.change_index", "Change Map Element Index", "map2d", handler="change_map_element_index"),
    _a("map2d.curve_lines", "Curve Linedefs", "map2d", "Shift+C"),
    _a("map2d.make_door", "Make Door", "map2d", "Shift+D"),
    _a("map2d.flip_h", "Flip Selection Horizontally", "map2d", handler="flip_edit_selection", args=(True,)),
    _a("map2d.flip_v", "Flip Selection Vertically", "map2d", handler="flip_edit_selection", args=(False,)),
    _a("map2d.add_vertex", "Add Vertex", "map2d", handler="add_vertex"),
    _a("map2d.add_thing", "Add Thing", "map2d", handler="add_thing"),
    _a("map2d.delete_selected", "Delete map selection", "map2d", handler="delete_selected"),
    _a("map2d.undo", "Undo map edit", "map2d", handler="undo"),
    _a("map2d.redo", "Redo map edit", "map2d", handler="redo"),
    _a("map2d.save", "Save map into WAD", "map2d", handler="save"),
    _a("map2d.build_nodes", "Build nodes and save", "map2d", handler="save_with_nodes"),
    _a("map2d.draw_toggle", "Toggle Draw Lines tool", "map2d", handler="toggle_draw_action"),
    _a("map2d.toggle_grid", "Toggle grid", "map2d", handler="toggle_grid_action"),
    _a("map2d.toggle_snap", "Toggle snap to grid", "map2d", handler="toggle_snap_action"),
    _a("map2d.toggle_snap_geometry", "Toggle snap to geometry", "map2d", handler="toggle_snap_geometry_action"),
    _a("map2d.toggle_sync_things", "Toggle synchronized things", "map2d", handler="_toggle_sync_things"),
    _a("map2d.toggle_always_show_vertices", "Toggle Always Show Vertices", "map2d", handler="toggle_always_show_vertices"),
    _a("map2d.toggle_fixed_things_scale", "Toggle Fixed Things Scale", "map2d", handler="toggle_fixed_things_scale"),
    _a("map2d.zoom_in", "Zoom in", "map2d", handler="zoom_in"),
    _a("map2d.zoom_out", "Zoom out", "map2d", handler="zoom_out"),
    _a("map2d.set_view_normal", "Set Normal view", "map2d", handler="set_view_mode", args=("normal",)),
    _a("map2d.set_view_brightness", "Set Brightness view", "map2d", handler="set_view_mode", args=("brightness",)),
    _a("map2d.set_view_floors", "Set Floor Textures view", "map2d", handler="set_view_mode", args=("floors",)),
    _a("map2d.set_view_ceilings", "Set Ceiling Textures view", "map2d", handler="set_view_mode", args=("ceilings",)),

    _a("visual.return_2d", "Return to 2D Map", "visual3d", handler="_return_to_2d"),
    _a("visual.refresh", "Refresh 3D view", "visual3d", handler="refresh"),
    _a("visual.reset_camera", "Reset 3D camera", "visual3d", handler="reset_camera"),
    _a("visual.forward", "Move forward", "visual3d", "E"),
    _a("visual.backward", "Move backward", "visual3d", "D"),
    _a("visual.strafe_left", "Strafe left", "visual3d", "S"),
    _a("visual.strafe_right", "Strafe right", "visual3d", "F"),
    _a("visual.move_up", "Move camera up", "visual3d"),
    _a("visual.move_down", "Move camera down", "visual3d"),
    _a("visual.orbit", "Orbit around cursor target", "visual3d"),
    _a("visual.move_camera_to_cursor", "Move camera to cursor", "visual3d", handler="move_camera_to_cursor"),
    _a("visual.test_map", "Test map from Player 1 start", "visual3d", "F9", handler="test_map"),
    _a("visual.capture_mouse", "Capture / release mouse", "visual3d", "W", "_toggle_mouse_capture"),
    _a("visual.delete", "Delete target", "visual3d", "Delete"),
    _a("visual.insert_thing", "Insert thing", "visual3d", "Insert"),
    _a("visual.raise", "Raise to next level", "visual3d", "Prior"),
    _a("visual.lower", "Lower to next level", "visual3d", "Next"),
    _a("visual.align_up", "Align selected height upward", "visual3d", "Ctrl+Prior"),
    _a("visual.align_down", "Align selected height downward", "visual3d", "Ctrl+Next"),
    _a("visual.clear_selection", "Clear selection", "visual3d", "C"),
    _a("visual.copy_texture", "Copy texture / things", "visual3d", "Ctrl+C"),
    _a("visual.copy_offsets", "Copy texture offsets", "visual3d", "Shift+C"),
    _a("visual.paste_offsets", "Paste texture offsets", "visual3d", "Shift+V"),
    _a("visual.copy_properties", "Copy properties", "visual3d", "Ctrl+Shift+C"),
    _a("visual.paste_properties", "Paste properties", "visual3d", "Ctrl+Alt+V"),
    _a("visual.paste_properties_alt", "Paste properties (alternate)", "visual3d", "Ctrl+Shift+V"),
    _a("visual.auto_x", "Auto-align texture X", "visual3d", "A"),
    _a("visual.auto_y", "Auto-align texture Y", "visual3d", "Shift+A"),
    _a("visual.auto_xy", "Auto-align texture X and Y", "visual3d", "Ctrl+Shift+A"),
    _a("visual.auto_x_ctrl", "Auto-align texture X (Ctrl)", "visual3d", "Ctrl+A"),
    _a("visual.thing_visibility", "Cycle thing visibility", "visual3d", "T"),
    _a("visual.highlight", "Toggle highlight", "visual3d", "H"),
    _a("visual.full_brightness", "Toggle full brightness", "visual3d", "B"),
    _a("visual.upper_unpegged", "Toggle upper unpegged", "visual3d", "U"),
    _a("visual.lower_unpegged", "Toggle lower unpegged", "visual3d", "L"),
    _a("visual.look_through_thing", "Look through selected thing", "visual3d", "Y"),
    _a("visual.reset_offsets", "Reset texture offsets", "visual3d", "Shift+R"),
    _a("visual.cut_things", "Cut selected things", "visual3d", "Ctrl+X"),
    _a("visual.paste_things", "Paste things at crosshair", "visual3d", "Ctrl+V"),
    _a("visual.test_position", "Test from camera position", "visual3d", "Ctrl+F9"),
    _a("visual.go_to_coordinates", "Move camera to coordinates", "visual3d", "Ctrl+Shift+G"),
    _a("visual.undo", "Undo map edit", "visual3d", "Ctrl+Z"),
    _a("visual.redo", "Redo map edit", "visual3d", "Ctrl+Y"),
    _a("visual.offset_left", "Offset texture / move things left", "visual3d", "Left"),
    _a("visual.offset_right", "Offset texture / move things right", "visual3d", "Right"),
    _a("visual.offset_up", "Offset texture / move things up", "visual3d", "Up"),
    _a("visual.offset_down", "Offset texture / move things down", "visual3d", "Down"),
    _a("visual.offset_left_8", "Offset texture left 8 px", "visual3d", "Shift+Left"),
    _a("visual.offset_right_8", "Offset texture right 8 px", "visual3d", "Shift+Right"),
    _a("visual.offset_up_8", "Offset texture up 8 px", "visual3d", "Shift+Up"),
    _a("visual.offset_down_8", "Offset texture down 8 px", "visual3d", "Shift+Down"),
    _a("visual.offset_left_grid", "Offset texture left by grid", "visual3d", "Ctrl+Left"),
    _a("visual.offset_right_grid", "Offset texture right by grid", "visual3d", "Ctrl+Right"),
    _a("visual.offset_up_grid", "Offset texture up by grid", "visual3d", "Ctrl+Up"),
    _a("visual.offset_down_grid", "Offset texture down by grid", "visual3d", "Ctrl+Down"),
    _a("visual.split_linedef", "Split target linedef", "visual3d", handler="split_linedef_visual"),
    _a("visual.select_opposite", "Select opposite surfaces", "visual3d", handler="select_opposite_surfaces"),
]

for _digit, _number in zip("1234567890", range(1, 11)):
    _ACTIONS.append(_a(f"map2d.select_group_{_number}", f"Select group {_number}", "map2d", _digit))
    _ACTIONS.append(_a(f"map2d.assign_group_{_number}", f"Assign group {_number}", "map2d", f"Ctrl+{_digit}"))
    _ACTIONS.append(_a(f"map2d.clear_group_{_number}", f"Clear group {_number}", "map2d", f"Ctrl+Shift+{_digit}"))

# Actions that mean the same thing in the 2D and 3D map views share a single
# binding. This prevents one mode from keeping a stale default after the other
# mode's key was changed.
_GROUP_ASSIGNMENTS = {
    "map2d.clear_selection": "clear_selection",
    "visual.clear_selection": "clear_selection",
    "map2d.highlight": "highlight",
    "visual.highlight": "highlight",
    "map2d.full_brightness": "full_brightness",
    "visual.full_brightness": "full_brightness",
    "map2d.undo": "map_undo",
    "visual.undo": "map_undo",
    "map2d.redo": "map_redo",
    "visual.redo": "map_redo",
    "map2d.copy_properties": "copy_properties",
    "visual.copy_properties": "copy_properties",
    "map2d.paste_properties": "paste_properties",
    "visual.paste_properties": "paste_properties",
    "map2d.coordinates": "go_to_coordinates",
    "visual.go_to_coordinates": "go_to_coordinates",
    "map2d.test_position": "test_position",
    "visual.test_position": "test_position",
}
_ACTIONS = [
    replace(action, group=_GROUP_ASSIGNMENTS[action.action_id])
    if action.action_id in _GROUP_ASSIGNMENTS
    else action
    for action in _ACTIONS
]

KEY_ACTIONS: Tuple[KeyAction, ...] = tuple(_ACTIONS)
ACTION_BY_ID: Dict[str, KeyAction] = {action.action_id: action for action in KEY_ACTIONS}

_GROUP_MEMBER_LISTS: Dict[str, list] = {}
for _action in KEY_ACTIONS:
    if _action.group:
        _GROUP_MEMBER_LISTS.setdefault(_action.group, []).append(_action)
GROUP_MEMBERS: Dict[str, Tuple[KeyAction, ...]] = {
    group: tuple(members) for group, members in _GROUP_MEMBER_LISTS.items()
}
GROUP_CANONICAL: Dict[str, KeyAction] = {
    group: members[0] for group, members in GROUP_MEMBERS.items()
}
GROUP_DEFAULT: Dict[str, str] = {}


def resolve_binding(action: KeyAction, stored: dict) -> str:
    """Resolve the effective chord for an action from stored overrides."""
    if action.group:
        canonical = GROUP_CANONICAL[action.group]
        value = stored.get(canonical.action_id)
        if isinstance(value, str):
            return normalize_chord(value)
        for member in GROUP_MEMBERS[action.group]:
            value = stored.get(member.action_id)
            if isinstance(value, str):
                return normalize_chord(value)
        return GROUP_DEFAULT[action.group]
    value = stored.get(action.action_id, action.default or "")
    return normalize_chord(value) if isinstance(value, str) else ""


def _split_chord(chord: str) -> Optional[Tuple[Tuple[str, ...], str]]:
    parts = [part.strip() for part in chord.split("+") if part.strip()]
    modifiers = set()
    key = None
    for part in parts:
        normalized = part.lower()
        if normalized in ("ctrl", "control", "ctl"):
            modifiers.add("Ctrl")
        elif normalized == "shift":
            modifiers.add("Shift")
        elif normalized in ("alt", "option"):
            modifiers.add("Alt")
        else:
            key = normalized
    if key is None:
        return None
    return tuple(mod for mod in ("Ctrl", "Alt", "Shift") if mod in modifiers), key


def normalize_chord(chord: str) -> str:
    parsed = _split_chord(chord)
    if parsed is None:
        return ""
    modifiers, key = parsed
    return "+".join((*modifiers, key))


for _group, _members in GROUP_MEMBERS.items():
    for _member in _members:
        if _member.default:
            GROUP_DEFAULT[_group] = normalize_chord(_member.default)
            break
    else:
        GROUP_DEFAULT[_group] = ""


def chord_from_event(event) -> str:
    key = str(getattr(event, "keysym", ""))
    if not key or key.lower() in {
        "shift_l", "shift_r", "control_l", "control_r", "alt_l",
        "alt_r", "meta_l", "meta_r", "super_l", "super_r",
    }:
        return ""
    state = int(getattr(event, "state", 0))
    modifiers = []
    if state & CONTROL:
        modifiers.append("Ctrl")
    if state & ALT:
        modifiers.append("Alt")
    if state & SHIFT:
        modifiers.append("Shift")
    normalized_key = key.lower()
    if "Shift" in modifiers:
        normalized_key = {
            "exclam": "1", "at": "2", "numbersign": "3", "dollar": "4",
            "percent": "5", "asciicircum": "6", "ampersand": "7",
            "asterisk": "8", "parenleft": "9", "parenright": "0",
        }.get(normalized_key, normalized_key)
    return normalize_chord("+".join((*modifiers, normalized_key)))


def event_from_chord(chord: str):
    parsed = _split_chord(chord)
    if parsed is None:
        return None
    modifiers, key = parsed
    state = sum(MODIFIER_MASKS[modifier] for modifier in modifiers)
    keysym = {
        "backspace": "BackSpace", "delete": "Delete", "insert": "Insert",
        "escape": "Escape", "return": "Return", "home": "Home",
        "end": "End", "prior": "Prior", "next": "Next",
        "page_up": "Page_Up", "page_down": "Page_Down",
        "left": "Left", "right": "Right", "up": "Up", "down": "Down",
        "tab": "Tab", "space": "space", "bracketleft": "bracketleft",
        "bracketright": "bracketright", "comma": "comma",
    }.get(key, key.upper() if key.startswith("f") and key[1:].isdigit() else key)
    return SimpleNamespace(keysym=keysym, state=state)


def display_chord(chord: Optional[str]) -> str:
    if not chord:
        return "Unbound"
    parsed = _split_chord(chord)
    if parsed is None:
        return "Unbound"
    modifiers, key = parsed
    labels = {
        "backspace": "Backspace", "delete": "Delete", "insert": "Insert",
        "escape": "Escape", "return": "Enter", "home": "Home",
        "end": "End", "prior": "Page Up", "next": "Page Down",
        "page_up": "Page Up", "page_down": "Page Down", "left": "Left",
        "right": "Right", "up": "Up", "down": "Down", "space": "Space",
        "bracketleft": "[", "bracketright": "]", "comma": ",",
    }
    shown = labels.get(key, key.upper() if len(key) == 1 or key.startswith("f") else key)
    return "+".join((*modifiers, shown))


class KeyBindingManager:
    def __init__(self, prefs) -> None:
        self.prefs = prefs

    def _stored(self) -> dict:
        stored = self.prefs.get("keybinds", {})
        return stored if isinstance(stored, dict) else {}

    def binding_for(self, action: KeyAction) -> str:
        return resolve_binding(action, self._stored())

    def action_for_event(self, event, context: str) -> Optional[KeyAction]:
        chord = chord_from_event(event)
        if not chord:
            return None
        # Shared 2D/3D actions take precedence over mode-specific actions so a
        # binding made in one map view is honoured in the other.
        for action in KEY_ACTIONS:
            if action.context == context and action.group:
                if self.binding_for(action) == chord:
                    return action
        for action in KEY_ACTIONS:
            if action.context == context and self.binding_for(action) == chord:
                return action
        if context == "visual3d" and chord.startswith("Shift+"):
            movement_ids = {
                "visual.forward",
                "visual.backward",
                "visual.strafe_left",
                "visual.strafe_right",
            }
            unshifted = chord[len("Shift+") :]
            for action in KEY_ACTIONS:
                if (
                    action.action_id in movement_ids
                    and self.binding_for(action) == unshifted
                ):
                    return action
        return None

    def is_unbound_default(self, event, context: str) -> bool:
        chord = chord_from_event(event)
        if not chord:
            return False
        for action in KEY_ACTIONS:
            if action.context != context:
                continue
            if action.group:
                default = GROUP_DEFAULT[action.group]
            else:
                default = normalize_chord(action.default or "")
            if default and default == chord and self.binding_for(action) != chord:
                return True
        return False

    def translate_event(self, event, context: str):
        action = self.action_for_event(event, context)
        if action is None:
            return None, event
        if action.default is None:
            return action, None
        translated = event_from_chord(action.target or action.default)
        if (
            translated is not None
            and action.action_id in {
                "visual.forward",
                "visual.backward",
                "visual.strafe_left",
                "visual.strafe_right",
            }
            and int(getattr(event, "state", 0)) & SHIFT
        ):
            translated.state |= SHIFT
        return action, translated


def default_bindings() -> Dict[str, str]:
    return {
        action.action_id: normalize_chord(action.default or "")
        for action in KEY_ACTIONS
        if action.default
    }