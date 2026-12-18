"""Application preferences stored in options.cfg (JSON)."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional

from .safe_fs import replace_file, trash_best_effort

DEFAULT_UNDO_LIMIT = 500
DEFAULT_ICON_SIZE = 128
DEFAULT_GRID_SIZE = 16
GRID_SIZES = (1, 2, 4, 8, 16, 32, 64, 128, 256, 512, 1024)
MAX_RECENT_FILES = 10


def normalize_grid_size(value: int) -> int:
    value = max(GRID_SIZES[0], min(GRID_SIZES[-1], int(value)))
    return min(GRID_SIZES, key=lambda candidate: abs(candidate - value))


def default_options_path() -> Path:
    env_path = os.environ.get("FCDOOM_OPTIONS")
    if env_path:
        return Path(env_path)
    return Path(__file__).resolve().parents[1] / "options.cfg"


DEFAULTS: Dict[str, Any] = {
    "schema_version": 1,
    "window_geometry": "",
    "last_folder": "",
    "recent_files": [],
    "base_iwad": "",
    "resource_wads": [],
    "game_executable": "",
    "game_arguments": "",
    "image_zoom": 1.0,
    "thumbnail_size": DEFAULT_ICON_SIZE,
    "grid_size": DEFAULT_GRID_SIZE,
    "backup_on_save": True,
    "undo_limit": DEFAULT_UNDO_LIMIT,
    "auto_fit_images": True,
    "external_editor": "",
    "lump_bookmarks": [],
    "keybinds": {},
    "map_show_grid": True,
    "map_snap_to_grid": True,
    "map_snap_to_geometry": True,
    "map_show_things": True,
    "map_show_highlight": True,
    "map_full_brightness": False,
    "map_dynamic_grid": True,
    "map_auto_clear_selection": True,
    "map_select_touching": False,
    "map_sync_things": True,
    "map_auto_draw_on_edit": True,
    "map_additive_select": False,
    "map_show_selection_numbers": True,
    "map_fixed_things_scale": False,
    "map_always_show_vertices": True,
    "map_view_mode": "floors",
    "map_thing_filter": [],
    "map_edit_new_thing": True,
    "property_dialog_positions": {},
    "map_shape_radial": False,
    "map_place_things_at_vertices": False,
    "map_continuous_drawing": False,
    "map_auto_close_drawing": False,
    "texture_chooser_used_first": False,
    "visual_show_highlight": True,
    "visual_full_brightness": False,
    "visual_auto_clear_selection": False,
    "visual_sync_cameras": True,
    "visual_sync_selection": False,
    "visual_highlight_color": "#ffac00",
    "visual_highlight_alpha": 0.42,
    "visual_selection_color": "#ff4000",
    "visual_selection_alpha": 0.32,
    "visual_thing_visibility": 2,
    "visual_invert_y": False,
    "visual_mouse_speed": 500,
    "visual_mouse_sens_x": 4,
    "visual_mouse_sens_y": 4,
    "visual_move_speed": 600,
    "visual_view_distance": 3000,
    "node_builder_path": "",
    "node_builder_command": "",
    "renderer_3d": "offscreen",
}


class Preferences:
    def __init__(self, path: Optional[str | Path] = None) -> None:
        self.path = Path(path) if path is not None else default_options_path()
        self.data: Dict[str, Any] = dict(DEFAULTS)
        self.load()

    def load(self) -> None:
        if not self.path.exists():
            self.data = dict(DEFAULTS)
            return
        try:
            loaded = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(loaded, dict):
                raise ValueError("options.cfg root is not an object")
            self.data = self._normalize(loaded)
        except (OSError, ValueError, TypeError):
            self.data = dict(DEFAULTS)

    def save(self) -> None:
        self.data = self._normalize(self.data)
        temp_name = ""
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, temp_name = tempfile.mkstemp(
                prefix=self.path.name + ".", suffix=".tmp", dir=str(self.path.parent)
            )
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(
                    json.dumps(self.data, indent=2, sort_keys=True) + "\n"
                )
                handle.flush()
                os.fsync(handle.fileno())
            replace_file(temp_name, self.path)
            temp_name = ""
        except OSError:
            # Preferences are not critical; never delete the previous file.
            if temp_name:
                trash_best_effort(temp_name)

    def _normalize(self, data: Dict[str, Any]) -> Dict[str, Any]:
        result = dict(DEFAULTS)
        result.update({key: value for key, value in data.items() if key in DEFAULTS})
        result["schema_version"] = 1

        geometry = result.get("window_geometry")
        result["window_geometry"] = geometry if isinstance(geometry, str) else ""

        last_folder = result.get("last_folder")
        result["last_folder"] = last_folder if isinstance(last_folder, str) else ""

        recent = result.get("recent_files")
        if not isinstance(recent, list):
            recent = []
        cleaned: List[str] = []
        for entry in recent:
            if isinstance(entry, str) and entry and entry not in cleaned:
                cleaned.append(entry)
        result["recent_files"] = cleaned[:MAX_RECENT_FILES]

        for key in (
            "base_iwad",
            "game_executable",
            "game_arguments",
            "node_builder_path",
            "node_builder_command",
            "external_editor",
        ):
            value = result.get(key)
            result[key] = value if isinstance(value, str) else ""

        bookmarks = result.get("lump_bookmarks")
        if not isinstance(bookmarks, list):
            bookmarks = []
        result["lump_bookmarks"] = [
            entry for entry in bookmarks if isinstance(entry, dict)
        ][-100:]

        positions = result.get("property_dialog_positions")
        cleaned_positions: Dict[str, List[int]] = {}
        if isinstance(positions, dict):
            for key, value in positions.items():
                if not isinstance(key, str):
                    continue
                if not isinstance(value, (list, tuple)) or len(value) != 2:
                    continue
                try:
                    x = int(value[0])
                    y = int(value[1])
                except (TypeError, ValueError):
                    continue
                cleaned_positions[key] = [x, y]
        result["property_dialog_positions"] = cleaned_positions

        resources = result.get("resource_wads")
        if not isinstance(resources, list):
            resources = []
        result["resource_wads"] = [entry for entry in resources if isinstance(entry, str)]

        keybinds = result.get("keybinds")
        if not isinstance(keybinds, dict):
            keybinds = {}
        result["keybinds"] = {
            action: binding[:80]
            for action, binding in keybinds.items()
            if isinstance(action, str)
            and action
            and isinstance(binding, str)
        }

        for key in ("visual_highlight_color", "visual_selection_color"):
            value = result.get(key)
            if (
                not isinstance(value, str)
                or len(value) != 7
                or value[0] != "#"
                or any(char not in "0123456789abcdefABCDEF" for char in value[1:])
            ):
                result[key] = DEFAULTS[key]
            else:
                result[key] = value.lower()
        for key, default in (
            ("visual_highlight_alpha", 0.42),
            ("visual_selection_alpha", 0.32),
        ):
            try:
                value = float(result.get(key, default))
            except (TypeError, ValueError):
                value = default
            result[key] = max(0.0, min(1.0, value))

        try:
            zoom = float(result.get("image_zoom", 1.0))
        except (TypeError, ValueError):
            zoom = 1.0
        result["image_zoom"] = max(0.1, min(16.0, zoom))

        try:
            size = int(result.get("thumbnail_size", DEFAULT_ICON_SIZE))
        except (TypeError, ValueError):
            size = DEFAULT_ICON_SIZE
        result["thumbnail_size"] = max(32, min(512, size))

        try:
            grid = int(result.get("grid_size", DEFAULT_GRID_SIZE))
        except (TypeError, ValueError):
            grid = DEFAULT_GRID_SIZE
        result["grid_size"] = normalize_grid_size(grid)

        try:
            undo_limit = int(result.get("undo_limit", DEFAULT_UNDO_LIMIT))
        except (TypeError, ValueError):
            undo_limit = DEFAULT_UNDO_LIMIT
        result["undo_limit"] = max(10, min(10000, undo_limit))

        for key in (
            "backup_on_save",
            "auto_fit_images",
            "map_show_grid",
            "map_snap_to_grid",
            "map_snap_to_geometry",
            "map_show_things",
            "map_show_highlight",
            "map_full_brightness",
            "map_dynamic_grid",
            "map_auto_clear_selection",
            "map_select_touching",
            "map_sync_things",
            "map_auto_draw_on_edit",
            "map_additive_select",
            "map_show_selection_numbers",
            "map_fixed_things_scale",
            "map_always_show_vertices",
            "map_edit_new_thing",
            "map_shape_radial",
            "map_place_things_at_vertices",
            "map_continuous_drawing",
            "map_auto_close_drawing",
            "texture_chooser_used_first",
            "visual_show_highlight",
            "visual_full_brightness",
            "visual_auto_clear_selection",
            "visual_sync_cameras",
            "visual_sync_selection",
            "visual_invert_y",
        ):
            result[key] = bool(result.get(key, DEFAULTS[key]))
        for key, default, minimum, maximum in (
            ("visual_mouse_speed", 500, 1, 5000),
            ("visual_mouse_sens_x", 4, 1, 100),
            ("visual_mouse_sens_y", 4, 1, 100),
            ("visual_move_speed", 600, 1, 10000),
            ("visual_view_distance", 3000, 100, 100000),
        ):
            try:
                value = int(result.get(key, default))
            except (TypeError, ValueError):
                value = default
            result[key] = max(minimum, min(maximum, value))
        try:
            visibility = int(result.get("visual_thing_visibility", 2))
        except (TypeError, ValueError):
            visibility = 2
        result["visual_thing_visibility"] = max(0, min(2, visibility))

        thing_filter = result.get("map_thing_filter")
        if not isinstance(thing_filter, list):
            thing_filter = []
        result["map_thing_filter"] = [
            entry for entry in thing_filter if isinstance(entry, str) and entry
        ]

        view_mode = result.get("map_view_mode")
        result["map_view_mode"] = (
            view_mode
            if view_mode in ("normal", "brightness", "floors", "ceilings")
            else "floors"
        )

        renderer = result.get("renderer_3d")
        result["renderer_3d"] = renderer if renderer in ("offscreen", "embedded") else "offscreen"
        return result

    def get(self, key: str, default: Any = None) -> Any:
        return self.data.get(key, DEFAULTS.get(key, default))

    def set(self, key: str, value: Any) -> None:
        self.data[key] = value

    def add_recent_file(self, filepath: str | Path) -> None:
        path = str(Path(filepath).resolve())
        recent = [entry for entry in self.get("recent_files", []) if entry != path]
        recent.insert(0, path)
        self.set("recent_files", recent[:MAX_RECENT_FILES])

    def last_folder_path(self) -> Path:
        folder = self.get("last_folder", "")
        if folder and Path(folder).is_dir():
            return Path(folder)
        return Path.home()

    def update_last_folder(self, path: str | Path) -> None:
        candidate = Path(path)
        folder = candidate if candidate.is_dir() else candidate.parent
        if folder.is_dir():
            self.set("last_folder", str(folder))
