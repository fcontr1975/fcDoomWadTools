"""2D map editor tab (Doom binary format first)."""

from __future__ import annotations

import math
import os
import tempfile
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, simpledialog, ttk
from typing import Callable, Dict, List, Optional, Sequence, Set, Tuple

from ..core.maps.geometry import (
    apply_drag_stitch,
    clean_geometry,
    cleanup_loose_geometry as cleanup_map_geometry,
    merge_coincident_vertices,
    merge_vertices,
    repair_nested_sectors,
    split_all_linedefs_at_point,
    split_linedef,
    vertex_at,
)
from ..core.maps.io_doom import read_doom_map, write_doom_map
from ..core.maps.mapgroup import (
    MapGroup,
    create_map_group_lumps,
    replace_map_group,
)
from ..core.maps.nodebuilder import NODE_LUMP_NAMES, find_node_builder
from ..core.config.linedefs import LINEDEF_FLAGS, LINEDEF_SPECIALS
from ..core.config.things import (
    THING_FLAGS,
    load_thing_catalog,
    thing_info,
)
from ..core.gfx.imageio import flat_to_image, patch_to_image
from ..core.maps.model import (
    MapLinedef,
    MapSector,
    MapSet,
    MapSidedef,
    MapThing,
    MapVertex,
    LINEDEF_FLAG_TWO_SIDED,
    apply_sidedef_flags,
    ensure_front_sidedef,
    point_in_polygon,
    polygon_loops_without_holes,
    remove_sidedef,
    set_sidedef_sector,
    sidedef_flag_mismatch,
    sync_two_sided_flag,
    texture_name,
)
from ..core.maps.triangulate import (
    classify_polygon_loops,
    triangulate_with_holes,
)
from ..core.wad import Lump, PWAD, WadFile
from ..errors import MapError, MapFormatError
from ..launch import LaunchError, launch_game
from ..prefs import GRID_SIZES
from ..undo import UndoStack
from PIL import Image, ImageDraw, ImageEnhance, ImageTk

from .viewers import ViewerTab
from .widgets.texture_picker import TexturePickerWidget

DEFAULT_FLOOR = "FLOOR0_1"
DEFAULT_CEILING = "CEIL1_1"
DEFAULT_WALL = "STARTAN3"

MODE_LABELS = {
    "vertices": "Vertices",
    "lines": "Linedefs",
    "sectors": "Sectors",
    "things": "Things",
}

# Ultimate Doom Builder default colours (Renderer2D / ColorCollection).
HIGHLIGHT_COLOR = "#ffac00"
SELECTION_COLOR = "#ff4000"
VERTEX_COLOR = "#51a8ff"
GRID_COLOR = "#464646"
GRID_MAJOR_COLOR = "#39596f"
INFO_COLOR = "#c6c6ff"
INDICATION_COLOR = "#ffff80"

HIGHLIGHT_RANGE = 20.0
HIGHLIGHT_THINGS_RANGE = 10.0
STITCH_RANGE = 20.0
DRAG_THRESHOLD = 5.0
MARQUEE_THRESHOLD = 2.0

TK_SHIFT = 0x0001
TK_CONTROL = 0x0004
TK_ALT = 0x0008

LINEDEF_EDITOR_FLAGS = tuple(
    (bit, name)
    for bit, name in LINEDEF_FLAGS
    if bit != LINEDEF_FLAG_TWO_SIDED
)


def _snap(value: float, grid: int) -> int:
    if grid <= 1:
        return int(round(value))
    return int(round(value / grid) * grid)


def _signed_area(points: Sequence[Tuple[float, float]]) -> float:
    area = 0.0
    count = len(points)
    for index in range(count):
        x1, y1 = points[index]
        x2, y2 = points[(index + 1) % count]
        area += x1 * y2 - x2 * y1
    return area * 0.5


def _distance_to_segment(
    px: float, py: float, x1: float, y1: float, x2: float, y2: float
) -> float:
    dx = x2 - x1
    dy = y2 - y1
    if dx == 0 and dy == 0:
        return math.hypot(px - x1, py - y1)
    t = ((px - x1) * dx + (py - y1) * dy) / (dx * dx + dy * dy)
    t = max(0.0, min(1.0, t))
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))


def _segments_intersect(
    ax: float, ay: float, bx: float, by: float,
    cx: float, cy: float, dx: float, dy: float,
) -> bool:
    def cross(ox, oy, px, py, qx, qy):
        return (px - ox) * (qy - oy) - (py - oy) * (qx - ox)

    d1 = cross(cx, cy, dx, dy, ax, ay)
    d2 = cross(cx, cy, dx, dy, bx, by)
    d3 = cross(ax, ay, bx, by, cx, cy)
    d4 = cross(ax, ay, bx, by, dx, dy)
    return ((d1 > 0) != (d2 > 0)) and ((d3 > 0) != (d4 > 0))


GROUP_KEYSYMS = {
    "1": "1", "exclam": "1",
    "2": "2", "at": "2",
    "3": "3", "numbersign": "3",
    "4": "4", "dollar": "4",
    "5": "5", "percent": "5",
    "6": "6", "asciicircum": "6",
    "7": "7", "ampersand": "7",
    "8": "8", "asterisk": "8",
    "9": "9", "parenleft": "9",
    "0": "0", "parenright": "0",
}


def _group_bit(digit: str) -> int:
    value = int(digit)
    group = 10 if value == 0 else value
    return 1 << (group - 1)


_PROPERTY_TYPES = {
    "line": MapLinedef,
    "sector": MapSector,
    "thing": MapThing,
    "vertex": MapVertex,
}


def _thing_color(thing_type: int) -> str:
    if thing_type in (1, 2, 3, 4):
        return "#40ff40"
    if 3000 <= thing_type < 4000:
        return "#ff5050"
    if thing_type in (11, 12, 13, 14, 15):
        return "#50a0ff"
    if thing_type in (5, 6, 7, 8, 9, 10):
        return "#ffff60"
    return "#ffb040"


class MapStateCommand:
    description = "Map edit"

    def __init__(
        self, owner: "MapTab", before: dict, after: dict, description: str
    ) -> None:
        self.owner = owner
        self.before = before
        self.after = after
        self.description = description

    def do(self) -> None:
        self.owner._restore_map_state(self.after)

    def undo(self) -> None:
        self.owner._restore_map_state(self.before)


def _screen_centered_position(widget, width: int, height: int) -> Tuple[int, int]:
    screen_width = int(widget.winfo_screenwidth())
    screen_height = int(widget.winfo_screenheight())
    return (
        max(0, (screen_width - width) // 2),
        max(0, (screen_height - height) // 2),
    )


def _clamp_dialog_position(
    widget, x: int, y: int, width: int, height: int
) -> Tuple[int, int]:
    screen_width = int(widget.winfo_screenwidth())
    screen_height = int(widget.winfo_screenheight())
    return (
        max(0, min(int(x), max(0, screen_width - width))),
        max(0, min(int(y), max(0, screen_height - height))),
    )


class MapTab(ViewerTab):
    def __init__(
        self,
        parent,
        editor,
        wad_tab,
        group: MapGroup,
        wad,
    ) -> None:
        super().__init__(parent, editor, wad_tab, f"{group.marker_name} (map)")
        self.wad_tab = wad_tab
        self.marker_name = group.marker_name
        self.map: MapSet = read_doom_map(wad, group)
        self.map_undo = UndoStack(limit=int(editor.prefs.get("undo_limit", 500)))
        self.map_undo.mark_saved()
        self.mode = "lines"
        self.selected: Set[object] = set()
        self.selection_order: List[object] = []
        self.highlight: Optional[object] = None
        self.scale = 1.0
        self.center_x = 0.0
        self.center_y = 0.0
        self.grid_size = int(editor.prefs.get("grid_size", 16))
        self.snap_to_grid = bool(editor.prefs.get("map_snap_to_grid", True))
        self.snap_to_geometry = bool(editor.prefs.get("map_snap_to_geometry", True))
        self.show_grid = bool(editor.prefs.get("map_show_grid", True))
        self.show_things = bool(editor.prefs.get("map_show_things", True))
        self.show_highlight = bool(editor.prefs.get("map_show_highlight", True))
        self.full_brightness = bool(editor.prefs.get("map_full_brightness", False))
        self.dynamic_grid = bool(editor.prefs.get("map_dynamic_grid", True))
        self.auto_clear_selection = bool(
            editor.prefs.get("map_auto_clear_selection", False)
        )
        self.select_touching = bool(editor.prefs.get("map_select_touching", False))
        self.sync_things = bool(editor.prefs.get("map_sync_things", True))
        self.auto_draw_on_edit = bool(editor.prefs.get("map_auto_draw_on_edit", True))
        self.show_selection_numbers = bool(
            editor.prefs.get("map_show_selection_numbers", True)
        )
        self.fixed_things_scale = bool(
            editor.prefs.get("map_fixed_things_scale", False)
        )
        self.always_show_vertices = bool(
            editor.prefs.get("map_always_show_vertices", True)
        )
        self.view_mode = str(editor.prefs.get("map_view_mode", "normal"))
        self._flat_color_cache: Dict[Tuple[str, int, bool], str] = {}
        self._flat_tile_cache: Dict[Tuple, Image.Image] = {}
        self._texture_fill_cache: Optional[Tuple[Tuple, Image.Image, ImageTk.PhotoImage]] = None
        self._fill_photo = None
        self.thing_filter_groups: Set[str] = set(
            editor.prefs.get("map_thing_filter", [])
        )
        self.draw_mode = False
        self.make_sector_mode = False
        self.edit_selection_mode = False
        self._edit_sel_before: Optional[dict] = None
        self._edit_sel_vertices: Set[MapVertex] = set()
        self._edit_sel_things: Set[MapThing] = set()
        self._edit_sel_initial: Dict[object, Tuple[int, int]] = {}
        self._edit_sel_center = (0.0, 0.0)
        self._edit_sel_start: Optional[Tuple[float, float]] = None
        self._edit_sel_drag = ""
        self._edit_sel_dragging = False
        self._edit_sel_pasting = False
        self.shape_mode = "lines"
        self.shape_anchor: Optional[Tuple[int, int]] = None
        self.shape_subdiv = 8
        self.shape_bevel = 0
        self.shape_angle = 0
        self.shape_segment_length = 32
        self.grid_slices_h = 3
        self.grid_slices_v = 3
        self.shape_radial = bool(editor.prefs.get("map_shape_radial", False))
        self.place_things_at_vertices = bool(
            editor.prefs.get("map_place_things_at_vertices", False)
        )
        self.continuous_drawing = bool(
            editor.prefs.get("map_continuous_drawing", False)
        )
        self.auto_close_drawing = bool(
            editor.prefs.get("map_auto_close_drawing", False)
        )
        self.draw_points: List[Tuple[int, int, Optional[MapVertex]]] = []
        self._draw_before: Optional[dict] = None
        self._polygon_cache: Dict[MapSector, List[List[Tuple[int, int]]]] = {}
        self._drag_start: Optional[Tuple[int, int]] = None
        self._drag_initial: Dict[object, Tuple[int, int]] = {}
        self._drag_before: Optional[dict] = None
        self._drag_active = False
        self._drag_include_things = False
        self._drag_kind = ""
        self._drag_controller = None
        self._marquee_start: Optional[Tuple[float, float]] = None
        self._marquee_screen: Optional[Tuple[int, int]] = None
        self._marquee_active = False
        self._marquee_modifiers = 0
        self._paint_active = False
        self._last_world = (0.0, 0.0)
        self._panning = False
        self._pan_last: Optional[Tuple[float, float]] = None
        self._space_down = False
        self._warned_nodes = False
        self.node_builder = find_node_builder(editor.prefs)
        self._prop_vars: Dict[str, tk.StringVar] = {}
        self._property_candidates: List[object] = []
        self._mixed_prop_keys: Set[str] = set()
        self._flag_checks: Dict[str, List[Tuple[int, tk.BooleanVar]]] = {}
        self._two_sided_var: Optional[tk.BooleanVar] = None
        self._props_generation = 0
        self._props_host_frame = None
        self._props_dialog = None
        self._property_kind = "default"
        self.on_property_dialog_closed: Optional[Callable[[], None]] = None
        self._thing_preview_photo = None
        self._thing_preview_cache: Dict[int, Image.Image] = {}
        self._map_listeners: List[Callable[[MapSet], None]] = []
        self.map_clipboard: Optional[dict] = None
        self.property_clipboard: Optional[dict] = None
        self.node_data_stale = False
        self._first_fit = True

        self._build_ui()
        self._bind_events()
        self._update_status()
        self._populate_properties()
        self.after_idle(self.fit_map)

    # --------------------------------------------------------------------- UI

    def _build_ui(self) -> None:
        toolbar = ttk.Frame(self)
        toolbar.pack(side=tk.TOP, fill=tk.X, padx=4, pady=3)

        self.mode_var = tk.StringVar(value=self.mode)
        for mode in ("vertices", "lines", "sectors", "things"):
            ttk.Radiobutton(
                toolbar,
                text=MODE_LABELS[mode],
                value=mode,
                variable=self.mode_var,
                command=self._mode_changed,
            ).pack(side=tk.LEFT, padx=1)

        ttk.Separator(toolbar, orient=tk.VERTICAL).pack(
            side=tk.LEFT, fill=tk.Y, padx=6
        )
        self.draw_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            toolbar,
            text="Draw Lines",
            variable=self.draw_var,
            command=self._toggle_draw,
        ).pack(side=tk.LEFT, padx=2)
        ttk.Button(toolbar, text="Add Vertex", command=self.add_vertex).pack(
            side=tk.LEFT, padx=2
        )
        ttk.Button(toolbar, text="Add Thing", command=self.add_thing).pack(
            side=tk.LEFT, padx=2
        )
        ttk.Button(toolbar, text="Delete", command=self.delete_selected).pack(
            side=tk.LEFT, padx=2
        )
        ttk.Separator(toolbar, orient=tk.VERTICAL).pack(
            side=tk.LEFT, fill=tk.Y, padx=6
        )
        ttk.Button(toolbar, text="Undo", command=self.undo).pack(side=tk.LEFT, padx=2)
        ttk.Button(toolbar, text="Redo", command=self.redo).pack(side=tk.LEFT, padx=2)
        ttk.Button(toolbar, text="Save Map", command=self.save).pack(
            side=tk.LEFT, padx=6
        )
        self.node_button = ttk.Button(
            toolbar,
            text="Build Nodes",
            command=self.save_with_nodes,
            state=tk.NORMAL if self.node_builder is not None else tk.DISABLED,
        )
        self.node_button.pack(side=tk.LEFT, padx=2)
        self.view_var = tk.StringVar(
            value={
                "normal": "Normal",
                "brightness": "Brightness",
                "floors": "Floor Textures",
                "ceilings": "Ceiling Textures",
            }.get(self.view_mode, "Normal")
        )
        self.view_combo = ttk.Combobox(
            toolbar,
            textvariable=self.view_var,
            values=["Normal", "Brightness", "Floor Textures", "Ceiling Textures"],
            state="readonly",
            width=15,
        )
        self.view_combo.pack(side=tk.LEFT, padx=2)
        self.view_combo.bind("<<ComboboxSelected>>", self._view_mode_changed)
        self.grid_var = tk.BooleanVar(value=self.show_grid)
        ttk.Checkbutton(
            toolbar, text="Grid", variable=self.grid_var, command=self._toggle_grid
        ).pack(side=tk.LEFT, padx=2)
        self.snap_var = tk.BooleanVar(value=self.snap_to_grid)
        ttk.Checkbutton(
            toolbar, text="Snap", variable=self.snap_var, command=self._toggle_snap
        ).pack(side=tk.LEFT, padx=2)
        self.snap_geom_var = tk.BooleanVar(value=self.snap_to_geometry)
        ttk.Checkbutton(
            toolbar,
            text="Snap Geom",
            variable=self.snap_geom_var,
            command=self._toggle_snap_geometry,
        ).pack(side=tk.LEFT, padx=2)
        self.sync_var = tk.BooleanVar(value=self.sync_things)
        ttk.Checkbutton(
            toolbar,
            text="Sync Things",
            variable=self.sync_var,
            command=self._sync_from_var,
        ).pack(side=tk.LEFT, padx=2)
        ttk.Button(
            toolbar, text="3D View", command=lambda: self.editor.open_map_3d(self)
        ).pack(side=tk.LEFT, padx=2)
        ttk.Button(toolbar, text="Fit", command=self.fit_map).pack(
            side=tk.RIGHT, padx=2
        )
        ttk.Button(toolbar, text="+", width=3, command=self.zoom_in).pack(
            side=tk.RIGHT, padx=1
        )
        ttk.Button(toolbar, text="-", width=3, command=self.zoom_out).pack(
            side=tk.RIGHT, padx=1
        )
        self.zoom_label = ttk.Label(toolbar, text="100%")
        self.zoom_label.pack(side=tk.RIGHT, padx=4)

        body = ttk.Panedwindow(self, orient=tk.HORIZONTAL)
        body.pack(fill=tk.BOTH, expand=True, padx=4, pady=(0, 4))
        canvas_frame = ttk.Frame(body)
        self.canvas = tk.Canvas(
            canvas_frame,
            background="#181820",
            highlightthickness=1,
            highlightbackground="#404048",
            takefocus=True,
        )
        self.canvas.pack(fill=tk.BOTH, expand=True)
        props_outer = ttk.Frame(body)
        props_outer.columnconfigure(0, weight=1)
        props_outer.rowconfigure(0, weight=1)
        props_box = ttk.LabelFrame(props_outer, text="Properties", padding=2)
        props_box.grid(row=0, column=0, sticky="nsew", padx=(4, 0))
        props_box.columnconfigure(0, weight=1)
        props_box.rowconfigure(0, weight=1)
        self.props_canvas = tk.Canvas(props_box, highlightthickness=0)
        props_scroll = ttk.Scrollbar(
            props_box, orient=tk.VERTICAL, command=self.props_canvas.yview
        )
        self.props_canvas.configure(yscrollcommand=props_scroll.set)
        self.props_canvas.grid(row=0, column=0, sticky="nsew")
        props_scroll.grid(row=0, column=1, sticky="ns")
        self.props_frame = ttk.Frame(self.props_canvas, padding=4)
        self._props_host_frame = self.props_frame
        self._props_window = self.props_canvas.create_window(
            0, 0, anchor=tk.NW, window=self.props_frame
        )
        self.props_frame.bind(
            "<Configure>",
            lambda _event: self.props_canvas.configure(
                scrollregion=self.props_canvas.bbox("all")
            ),
        )
        self.props_canvas.bind(
            "<Configure>",
            lambda event: self.props_canvas.itemconfigure(
                self._props_window, width=event.width
            ),
        )
        self.stats_label = ttk.Label(
            props_outer, text="", justify=tk.LEFT, padding=(6, 6)
        )
        self.stats_label.grid(row=1, column=0, sticky="ew")
        body.add(canvas_frame, weight=4)
        body.add(props_outer, weight=1)

        self.status_label = ttk.Label(
            self, text="", anchor=tk.W, relief=tk.SUNKEN, padding=(6, 2)
        )
        self.status_label.pack(side=tk.BOTTOM, fill=tk.X)

    def _bind_events(self) -> None:
        self.canvas.bind("<Configure>", self._on_configure)
        self.canvas.bind("<ButtonPress-1>", self._on_left_press)
        self.canvas.bind("<B1-Motion>", self._on_left_motion)
        self.canvas.bind("<ButtonRelease-1>", self._on_left_release)
        self.canvas.bind("<ButtonPress-2>", self._on_middle_press)
        self.canvas.bind("<B2-Motion>", self._on_middle_motion)
        self.canvas.bind("<ButtonRelease-2>", self._on_middle_release)
        self.canvas.bind("<ButtonPress-3>", self._on_right_press)
        self.canvas.bind("<B3-Motion>", self._on_right_motion)
        self.canvas.bind("<ButtonRelease-3>", self._on_right_release)
        self.canvas.bind("<MouseWheel>", self._on_wheel)
        self.canvas.bind("<Button-4>", self._on_wheel)
        self.canvas.bind("<Button-5>", self._on_wheel)
        self.canvas.bind("<Motion>", self._on_motion)
        self.canvas.bind("<Double-Button-1>", self._on_double)
        self.canvas.bind("<KeyPress>", self._on_key)
        self.canvas.bind("<KeyPress-space>", lambda _event: self._set_space(True))
        self.canvas.bind("<KeyRelease-space>", lambda _event: self._set_space(False))
        self.canvas.bind("<FocusOut>", lambda _event: self._set_space(False))

    # ------------------------------------------------------------------- state

    @property
    def is_modified(self) -> bool:
        return self.map_undo.is_modified or (
            self.edit_selection_mode and self._edit_sel_pasting
        )

    def tab_title(self) -> str:
        return f"{self.marker_name} (map)"

    @staticmethod
    def _element_key(element) -> Optional[Tuple[str, int]]:
        if isinstance(element, MapVertex):
            return ("vertex", element.id)
        if isinstance(element, MapSector):
            return ("sector", element.id)
        if isinstance(element, MapSidedef):
            return ("sidedef", element.id)
        if isinstance(element, MapLinedef):
            return ("linedef", element.id)
        if isinstance(element, MapThing):
            return ("thing", element.id)
        return None

    def _remap_selection(self, keys: Set[Tuple[str, int]]) -> Set[object]:
        result: Set[object] = set()
        lookup = {
            "vertex": self.map.vertices,
            "sector": self.map.sectors,
            "sidedef": self.map.sidedefs,
            "linedef": self.map.linedefs,
            "thing": self.map.things,
        }
        for kind, ident in keys:
            for element in lookup.get(kind, []):
                if element.id == ident:
                    result.add(element)
                    break
        return result

    def _restore_map_state(self, state: dict) -> None:
        selected_keys = {
            key for key in (self._element_key(item) for item in self.selected) if key
        }
        order_keys = [
            key for key in (self._element_key(item) for item in self.selection_order) if key
        ]
        highlight_key = self._element_key(self.highlight)
        self.map = MapSet.from_state(state, self.map.config)
        self.node_data_stale = True
        self.selected = self._remap_selection(selected_keys)
        self.selection_order = [
            element
            for key in order_keys
            for element in self._remap_selection({key})
        ]
        self.highlight = (
            next(iter(self._remap_selection({highlight_key})))
            if highlight_key is not None
            else None
        )
        self._invalidate()
        self._populate_properties()
        self._render()
        self.editor.refresh_tab_title(self)
        self._notify_map_changed()

    def _after_edit(self, description: str, before: Optional[dict] = None) -> None:
        if before is not None:
            after = self.map.to_state()
            if after != before:
                self.map_undo.push_applied(
                    MapStateCommand(self, before, after, description)
                )
        self._invalidate()
        self._thing_preview_cache.clear()
        self._render()
        self.editor.refresh_tab_title(self)
        self.editor.set_status(description)
        self._update_status()
        self._notify_map_changed()

    def undo(self) -> None:
        if self.edit_selection_mode:
            self._cancel_edit_selection()
            return
        if self.map_undo.undo():
            self._invalidate()
            self._render()
            self.editor.refresh_tab_title(self)

    def redo(self) -> None:
        if self.edit_selection_mode:
            self._cancel_edit_selection()
            return
        if self.map_undo.redo():
            self._invalidate()
            self._render()
            self.editor.refresh_tab_title(self)

    def _invalidate(self) -> None:
        self._polygon_cache.clear()
        self._flat_tile_cache.clear()
        self._texture_fill_cache = None

    def reload_preferences(self) -> None:
        self.grid_size = int(self.editor.prefs.get("grid_size", 16))
        self.snap_to_grid = bool(self.editor.prefs.get("map_snap_to_grid", True))
        self.snap_to_geometry = bool(
            self.editor.prefs.get("map_snap_to_geometry", True)
        )
        self.show_highlight = bool(
            self.editor.prefs.get("map_show_highlight", True)
        )
        self.dynamic_grid = bool(self.editor.prefs.get("map_dynamic_grid", True))
        self.sync_things = bool(self.editor.prefs.get("map_sync_things", True))
        self.node_builder = find_node_builder(self.editor.prefs)
        self._thing_preview_cache.clear()
        self._flat_tile_cache.clear()
        self._texture_fill_cache = None
        if hasattr(self, "node_button"):
            self.node_button.configure(
                state=tk.NORMAL if self.node_builder is not None else tk.DISABLED
            )
        self._render()

    def add_map_listener(self, listener: Callable[[MapSet], None]) -> None:
        if listener not in self._map_listeners:
            self._map_listeners.append(listener)

    def remove_map_listener(self, listener: Callable[[MapSet], None]) -> None:
        if listener in self._map_listeners:
            self._map_listeners.remove(listener)

    def _notify_map_changed(self) -> None:
        for listener in list(self._map_listeners):
            try:
                listener(self.map)
            except Exception:
                pass

    def _find_group(self) -> Optional[MapGroup]:
        for group in self.wad_tab.wad.map_groups():
            if group.marker_name.upper() == self.marker_name.upper():
                return group
        return None

    # ------------------------------------------------------------------ coords

    def _canvas_size(self) -> Tuple[int, int]:
        return (
            max(1, self.canvas.winfo_width()),
            max(1, self.canvas.winfo_height()),
        )

    def _world_to_screen(self, x: float, y: float) -> Tuple[float, float]:
        width, height = self._canvas_size()
        return (
            width / 2 + (x - self.center_x) * self.scale,
            height / 2 - (y - self.center_y) * self.scale,
        )

    def _screen_to_world(self, x: float, y: float) -> Tuple[float, float]:
        width, height = self._canvas_size()
        return (
            self.center_x + (x - width / 2) / self.scale,
            self.center_y - (y - height / 2) / self.scale,
        )

    def _snap_point(self, x: float, y: float) -> Tuple[int, int, Optional[MapVertex]]:
        return self._snap_draw_point(x, y, 0)

    def _nearest_line_point(
        self, x: float, y: float, pixels: float
    ) -> Optional[Tuple[float, float, MapLinedef]]:
        best: Optional[Tuple[float, float, MapLinedef]] = None
        best_distance = self._world_pixels(pixels)
        for line in self.map.linedefs:
            x1, y1 = line.v1.x, line.v1.y
            x2, y2 = line.v2.x, line.v2.y
            dx = x2 - x1
            dy = y2 - y1
            length_sq = dx * dx + dy * dy
            if length_sq <= 0:
                continue
            t = ((x - x1) * dx + (y - y1) * dy) / length_sq
            if t < 0.0 or t > 1.0:
                continue
            px = x1 + t * dx
            py = y1 + t * dy
            distance = math.hypot(px - x, py - y)
            if distance <= best_distance:
                best_distance = distance
                best = (px, py, line)
        return best

    def _grid_intersection_on_line(
        self, line: MapLinedef, x: float, y: float
    ) -> Tuple[float, float]:
        grid = max(1, self.grid_size)
        x1, y1 = line.v1.x, line.v1.y
        x2, y2 = line.v2.x, line.v2.y
        dx = x2 - x1
        dy = y2 - y1
        candidates: List[Tuple[float, float]] = []
        if abs(dx) > 1e-9:
            gx = round(x / grid) * grid
            t = (gx - x1) / dx
            if 0.0 <= t <= 1.0:
                candidates.append((gx, y1 + t * dy))
        if abs(dy) > 1e-9:
            gy = round(y / grid) * grid
            t = (gy - y1) / dy
            if 0.0 <= t <= 1.0:
                candidates.append((x1 + t * dx, gy))
        if not candidates:
            return (x, y)
        return min(candidates, key=lambda point: math.hypot(point[0] - x, point[1] - y))

    def _snap_draw_point(
        self, world_x: float, world_y: float, mods: int
    ) -> Tuple[int, int, Optional[MapVertex]]:
        grid_snap = self.snap_to_grid
        geometry_snap = self.snap_to_geometry
        if mods & TK_SHIFT:
            grid_snap = not grid_snap
        if mods & TK_CONTROL:
            geometry_snap = not geometry_snap
        stitch = self._world_pixels(STITCH_RANGE)

        # Snap to an existing draw point first (also makes the first-point
        # auto-close work exactly like UDB).
        for x, y, vertex in self.draw_points:
            if math.hypot(x - world_x, y - world_y) <= stitch:
                return x, y, vertex
        if self.draw_points:
            first_x, first_y, first_vertex = self.draw_points[0]
            if math.hypot(first_x - world_x, first_y - world_y) <= stitch:
                return first_x, first_y, first_vertex

        existing = self._vertex_near_screen(world_x, world_y, STITCH_RANGE) if geometry_snap else None
        if existing is not None:
            return existing.x, existing.y, existing

        if geometry_snap:
            nearest = self._nearest_line_point(world_x, world_y, STITCH_RANGE)
            if nearest is not None:
                px, py, line = nearest
                if grid_snap:
                    px, py = self._grid_intersection_on_line(line, px, py)
                return int(round(px)), int(round(py)), None

        if grid_snap:
            return _snap(world_x, self.grid_size), _snap(world_y, self.grid_size), None
        return int(round(world_x)), int(round(world_y)), None

    def _vertex_near_screen(self, x: float, y: float, pixels: float) -> Optional[MapVertex]:
        sx, sy = self._world_to_screen(x, y)
        best: Optional[MapVertex] = None
        best_distance = pixels
        for vertex in self.map.vertices:
            vx, vy = self._world_to_screen(vertex.x, vertex.y)
            distance = math.hypot(vx - sx, vy - sy)
            if distance <= best_distance:
                best_distance = distance
                best = vertex
        return best

    def fit_map(self) -> None:
        width, height = self._canvas_size()
        if width < 50 or height < 50:
            self._first_fit = True
            return
        if not self.map.vertices:
            self.center_x = 0.0
            self.center_y = 0.0
            self.scale = 1.0
            self._render()
            return
        min_x, min_y, max_x, max_y = self.map.bounds()
        span_x = max(1, max_x - min_x)
        span_y = max(1, max_y - min_y)
        self.scale = max(
            0.01,
            min((width - 50) / span_x, (height - 50) / span_y),
        )
        self.scale = min(self.scale, 8.0)
        self.center_x = (min_x + max_x) / 2
        self.center_y = (min_y + max_y) / 2
        self._first_fit = False
        self._match_grid_size_to_view()
        self._render()

    def zoom_in(self) -> None:
        self.scale *= 1.3
        self._match_grid_size_to_view()
        self._render()

    def zoom_out(self) -> None:
        self.scale /= 1.3
        self._match_grid_size_to_view()
        self._render()

    def _match_grid_size_to_view(self) -> None:
        """UDB dynamic grid sizing: aim for roughly 32 cells on screen."""
        if not self.dynamic_grid:
            return
        width, height = self._canvas_size()
        if width < 2 or height < 2:
            return
        span = min(width, height) / max(self.scale, 0.01)
        target = max(1.0, span / 32.0)
        exponent = int(math.floor(math.log2(target)))
        size = 1 << max(0, min(10, exponent))
        size = max(1, min(1024, size))
        if size != self.grid_size:
            self.grid_size = size
            self.editor.prefs.set("grid_size", self.grid_size)

    # -------------------------------------------------------------------- draw

    def _on_configure(self, event) -> None:
        if self._first_fit:
            self.fit_map()
        else:
            self._render()

    def _grid_step(self) -> int:
        step = max(1, self.grid_size)
        while step * self.scale < 8:
            step *= 2
        return step

    def _render(self) -> None:
        if not self.canvas.winfo_exists():
            return
        self.canvas.delete("all")
        width, height = self._canvas_size()
        view_min_x, view_min_y = self._screen_to_world(0, height)
        view_max_x, view_max_y = self._screen_to_world(width, 0)
        self._render_sector_fills(view_min_x, view_min_y, view_max_x, view_max_y)
        self._render_map_boundary()
        if self.show_grid:
            self._render_grid(view_min_x, view_min_y, view_max_x, view_max_y)
        self._render_linedefs(view_min_x, view_min_y, view_max_x, view_max_y)
        if self.show_things:
            self._render_things(view_min_x, view_min_y, view_max_x, view_max_y)
        if self.always_show_vertices or self.mode == "vertices":
            self._render_vertices(view_min_x, view_min_y, view_max_x, view_max_y)
        self._render_selection_labels()
        self._render_edit_selection_overlay()
        self._render_drag_controller()
        self._render_draw_preview()
        if self._marquee_active and self._marquee_start is not None:
            start_x, start_y = self._world_to_screen(*self._marquee_start)
            last_x, last_y = self._last_world
            current_x, current_y = self._world_to_screen(last_x, last_y)
            self.canvas.create_rectangle(
                start_x,
                start_y,
                current_x,
                current_y,
                outline="#80c0ff",
                dash=(4, 2),
            )
        self._update_status()

    def _polygons(self, sector: MapSector) -> List[List[Tuple[int, int]]]:
        cached = self._polygon_cache.get(sector)
        if cached is None:
            cached = self.map.sector_polygons(sector)
            self._polygon_cache[sector] = cached
        return cached

    def _flat_texture_color(self, texture: str, light: int) -> Optional[str]:
        name = texture_name(texture).upper()
        if not name or name == "-":
            return None
        if name.upper() in ("F_SKY1", "F_SKY2", "F_SKY3"):
            return "#2e4e82"
        shaded = 255 if self.full_brightness else max(0, min(255, int(light)))
        key = (name, shaded, self.full_brightness)
        cached = self._flat_color_cache.get(key)
        if cached is not None:
            return cached
        try:
            flat = self.editor.resources.flat_image(self.wad_tab.wad, name)
            palettes = self.editor.resources.palette_set(self.wad_tab.wad)
        except Exception:
            flat = None
            palettes = None
        if flat is None or not flat.pixels or palettes is None:
            return None
        colors = palettes.palette(0)
        total_r = total_g = total_b = count = 0
        for index in flat.pixels:
            r, g, b = colors[index & 0xFF]
            total_r += r
            total_g += g
            total_b += b
            count += 1
        if count == 0:
            return None
        shade = max(0.2, min(1.35, (shaded + 32) / 224))
        fill = "#{:02x}{:02x}{:02x}".format(
            max(0, min(255, int(total_r / count * shade))),
            max(0, min(255, int(total_g / count * shade))),
            max(0, min(255, int(total_b / count * shade))),
        )
        self._flat_color_cache[key] = fill
        return fill

    def _sector_fill_area(self, sector: MapSector) -> float:
        loops = polygon_loops_without_holes(self._polygons(sector))
        area = 0.0
        for loop in loops:
            for index, (x1, y1) in enumerate(loop):
                x2, y2 = loop[(index + 1) % len(loop)]
                area += x1 * y2 - x2 * y1
        return abs(area) * 0.5

    def _sector_highlight_loops(
        self, sector: MapSector
    ) -> List[List[Tuple[int, int]]]:
        loops = self._polygons(sector)
        sector_area = self._sector_fill_area(sector)
        contained = []
        for candidate in self.map.sectors:
            if candidate is sector:
                continue
            outer = polygon_loops_without_holes(self._polygons(candidate))
            candidate_area = self._sector_fill_area(candidate)
            if not outer or candidate_area >= sector_area:
                continue
            samples = []
            for loop in outer:
                for index, point in enumerate(loop):
                    following = loop[(index + 1) % len(loop)]
                    samples.extend(
                        (
                            point,
                            (
                                (point[0] + following[0]) * 0.5,
                                (point[1] + following[1]) * 0.5,
                            ),
                        )
                    )
            if samples and all(
                self.map.sector_contains_point(sector, x, y)
                for x, y in samples
            ):
                contained.append((outer, samples, candidate_area))

        for index, (outer, samples, candidate_area) in enumerate(contained):
            nested_in_other = any(
                other_area > candidate_area
                and all(
                    any(point_in_polygon(x, y, loop) for loop in other_outer)
                    for x, y in samples
                )
                for other_index, (other_outer, _other_samples, other_area)
                in enumerate(contained)
                if other_index != index
            )
            if not nested_in_other:
                loops.extend(outer)
        return loops

    def _flat_tile(self, texture: str, light: int) -> Image.Image:
        name = texture_name(texture).upper()
        try:
            flat = (
                self.editor.resources.flat_image(self.wad_tab.wad, name)
                if name and name != "-"
                else None
            )
            palettes = self.editor.resources.palette_set(self.wad_tab.wad)
        except Exception:
            flat = None
            palettes = None
        base_w = flat.width if flat is not None else 64
        base_h = flat.height if flat is not None else 64
        tile_w = max(1, int(round(base_w * self.scale)))
        tile_h = max(1, int(round(base_h * self.scale)))
        shaded = 255 if self.full_brightness else max(0, min(255, int(light)))
        key = (name, shaded, self.full_brightness, tile_w, tile_h, id(self.wad_tab.wad))
        cached = self._flat_tile_cache.get(key)
        if cached is not None:
            return cached
        if flat is not None and palettes is not None:
            try:
                image = flat_to_image(flat, palettes)
            except Exception:
                image = None
        else:
            image = None
        if image is None:
            if name in ("F_SKY1", "F_SKY2", "F_SKY3"):
                image = Image.new("RGB", (tile_w, tile_h), (46, 78, 130))
            else:
                shade = max(0.2, min(1.35, (shaded + 32) / 224))
                color = (
                    int(40 + 60 * shade),
                    int(40 + 60 * shade),
                    int(48 + 60 * shade),
                )
                image = Image.new("RGB", (tile_w, tile_h), color)
        else:
            image = image.resize((tile_w, tile_h), Image.Resampling.NEAREST)
            if not self.full_brightness:
                shade = max(0.2, min(1.35, (shaded + 32) / 224))
                image = ImageEnhance.Brightness(image).enhance(shade)
        self._flat_tile_cache[key] = image
        return image

    def _render_texture_fills(self, width: int, height: int) -> None:
        key = (
            int(round(self.center_x * 1000)),
            int(round(self.center_y * 1000)),
            int(round(self.scale * 100000)),
            width,
            height,
            self.view_mode,
            self.full_brightness,
            id(self.map),
        )
        cached = self._texture_fill_cache
        if cached is not None and cached[0] == key:
            image, photo = cached[1], cached[2]
            self._fill_photo = photo
            self.canvas.create_image(0, 0, anchor=tk.NW, image=photo)
            return
        image = Image.new("RGB", (width, height), (24, 24, 32))
        origin_x = width / 2.0 - self.center_x * self.scale
        origin_y = height / 2.0 + self.center_y * self.scale
        ordered = sorted(
            self.map.sectors, key=self._sector_fill_area, reverse=True
        )
        for sector in ordered:
            loops = polygon_loops_without_holes(self._polygons(sector))
            if not loops:
                continue
            screen_loops = []
            min_sx = width
            min_sy = height
            max_sx = -width
            max_sy = -height
            for loop in loops:
                screen_loop = []
                for x, y in loop:
                    sx, sy = self._world_to_screen(x, y)
                    screen_loop.append((sx, sy))
                    min_sx = min(min_sx, sx)
                    min_sy = min(min_sy, sy)
                    max_sx = max(max_sx, sx)
                    max_sy = max(max_sy, sy)
                screen_loops.append(screen_loop)
            crop_x = max(0, int(math.floor(min_sx)))
            crop_y = max(0, int(math.floor(min_sy)))
            crop_w = min(width, int(math.ceil(max_sx)) + 1) - crop_x
            crop_h = min(height, int(math.ceil(max_sy)) + 1) - crop_y
            if crop_w <= 0 or crop_h <= 0:
                continue
            mask = Image.new("1", (crop_w, crop_h), 0)
            draw = ImageDraw.Draw(mask)
            for screen_loop in screen_loops:
                points = [
                    (sx - crop_x, sy - crop_y) for sx, sy in screen_loop
                ]
                if len(points) >= 3:
                    draw.polygon(points, fill=1)
            texture = (
                sector.floor_texture
                if self.view_mode == "floors"
                else sector.ceiling_texture
            )
            tile = self._flat_tile(texture, sector.light)
            pattern = Image.new("RGB", (crop_w, crop_h))
            tile_w, tile_h = tile.size
            start_ix = int(math.floor((crop_x - origin_x) / tile_w))
            start_iy = int(math.floor((crop_y - origin_y) / tile_h))
            end_ix = int(math.ceil((crop_x + crop_w - origin_x) / tile_w))
            end_iy = int(math.ceil((crop_y + crop_h - origin_y) / tile_h))
            for iy in range(start_iy, end_iy + 1):
                py = int(round(origin_y + iy * tile_h - crop_y))
                if py >= crop_h or py + tile_h <= 0:
                    continue
                for ix in range(start_ix, end_ix + 1):
                    px = int(round(origin_x + ix * tile_w - crop_x))
                    if px >= crop_w or px + tile_w <= 0:
                        continue
                    pattern.paste(tile, (px, py))
            image.paste(pattern, (crop_x, crop_y), mask)
        photo = ImageTk.PhotoImage(image)
        self._texture_fill_cache = (key, image, photo)
        self._fill_photo = photo
        self.canvas.create_image(0, 0, anchor=tk.NW, image=photo)

    def _render_sector_fills(
        self, min_x: float, min_y: float, max_x: float, max_y: float
    ) -> None:
        selected_sectors = {
            element for element in self.selected if isinstance(element, MapSector)
        }
        highlighted = (
            self.highlight
            if self.show_highlight and isinstance(self.highlight, MapSector)
            else None
        )
        width, height = self._canvas_size()
        if self.view_mode in ("floors", "ceilings") and width > 8 and height > 8:
            self._render_texture_fills(width, height)
            for sector in self.map.sectors:
                if sector not in selected_sectors and sector is not highlighted:
                    continue
                if not self.show_highlight:
                    continue
                color = (
                    SELECTION_COLOR
                    if sector in selected_sectors
                    else HIGHLIGHT_COLOR
                )
                loops = self._sector_highlight_loops(sector)
                triangles = [
                    triangle
                    for outer, holes in classify_polygon_loops(loops)
                    for triangle in triangulate_with_holes(outer, holes)
                ]
                for triangle in triangles:
                    points = []
                    for x, y in triangle:
                        sx, sy = self._world_to_screen(x, y)
                        points.extend((sx, sy))
                    if len(points) >= 6:
                        self.canvas.create_polygon(
                            points, fill=color, outline="", stipple="gray50"
                        )
            return
        # Draw containing sectors before contained sectors so a hole in an
        # outer sector is covered by the inner sectors' own fills. Without
        # this, a selected outer sector would paint over the inner sectors.
        ordered_sectors = sorted(
            self.map.sectors, key=self._sector_fill_area, reverse=True
        )
        for sector in ordered_sectors:
            polygons = self._polygons(sector)
            if not polygons:
                continue
            if sector in selected_sectors and self.show_highlight:
                fill = SELECTION_COLOR
            elif sector is highlighted:
                fill = HIGHLIGHT_COLOR
            elif self.view_mode == "normal":
                # UDB "Wireframe" has no sector fill.
                fill = None
            else:
                fill = None
                if self.view_mode == "floors":
                    fill = self._flat_texture_color(
                        sector.floor_texture, sector.light
                    )
                elif self.view_mode == "ceilings":
                    fill = self._flat_texture_color(
                        sector.ceiling_texture, sector.light
                    )
                if fill is None:
                    light = 255 if self.full_brightness else max(0, min(255, sector.light))
                    shade = int(20 + (light / 255) * 34)
                    fill = f"#{shade:02x}{shade:02x}{min(255, shade + 8):02x}"
            if fill is None:
                continue
            if sector in selected_sectors or sector is highlighted:
                draw_polygons = [
                    triangle
                    for outer, holes in classify_polygon_loops(
                        self._sector_highlight_loops(sector)
                    )
                    for triangle in triangulate_with_holes(outer, holes)
                ]
            else:
                draw_polygons = polygon_loops_without_holes(polygons)
            for polygon in draw_polygons:
                poly_min_x = min(point[0] for point in polygon)
                poly_max_x = max(point[0] for point in polygon)
                poly_min_y = min(point[1] for point in polygon)
                poly_max_y = max(point[1] for point in polygon)
                if (
                    poly_max_x < min_x
                    or poly_min_x > max_x
                    or poly_max_y < min_y
                    or poly_min_y > max_y
                ):
                    continue
                points = []
                for x, y in polygon:
                    sx, sy = self._world_to_screen(x, y)
                    points.extend((sx, sy))
                if len(points) >= 6:
                    self.canvas.create_polygon(points, fill=fill, outline="")

    def _render_grid(self, min_x: float, min_y: float, max_x: float, max_y: float) -> None:
        width, height = self._canvas_size()
        step = self._grid_step()
        major = 64
        start_x = math.floor(min_x / step) * step
        x = start_x
        count = 0
        while x <= max_x and count < 4000:
            sx, _ = self._world_to_screen(x, 0)
            color = GRID_MAJOR_COLOR if int(x) % major == 0 else GRID_COLOR
            self.canvas.create_line(sx, 0, sx, height, fill=color)
            x += step
            count += 1
        start_y = math.floor(min_y / step) * step
        y = start_y
        count = 0
        while y <= max_y and count < 4000:
            _, sy = self._world_to_screen(0, y)
            color = GRID_MAJOR_COLOR if int(y) % major == 0 else GRID_COLOR
            self.canvas.create_line(0, sy, width, sy, fill=color)
            y += step
            count += 1

    def _render_linedefs(
        self, min_x: float, min_y: float, max_x: float, max_y: float
    ) -> None:
        tick = self.scale >= 2.0
        selected_sectors = {
            element for element in self.selected if isinstance(element, MapSector)
        }
        for line in self.map.linedefs:
            x1, y1 = line.v1.x, line.v1.y
            x2, y2 = line.v2.x, line.v2.y
            if (
                max(x1, x2) < min_x
                or min(x1, x2) > max_x
                or max(y1, y2) < min_y
                or min(y1, y2) > max_y
            ):
                continue
            selected = line in self.selected
            if not selected and selected_sectors:
                selected = (
                    line.front is not None
                    and line.front.sector in selected_sectors
                ) or (
                    line.back is not None
                    and line.back.sector in selected_sectors
                )
            highlighted = self.highlight is line and self.show_highlight
            if highlighted:
                color = HIGHLIGHT_COLOR
                line_width = 3
            elif selected:
                color = SELECTION_COLOR
                line_width = 3
            elif line.back is not None:
                color = "#3c5c3c"
                line_width = 1
            else:
                color = "#d8d8d8"
                line_width = 1
            sx1, sy1 = self._world_to_screen(x1, y1)
            sx2, sy2 = self._world_to_screen(x2, y2)
            self.canvas.create_line(sx1, sy1, sx2, sy2, fill=color, width=line_width)
            if tick:
                dx = x2 - x1
                dy = y2 - y1
                length = math.hypot(dx, dy)
                if length > 0:
                    nx = dy / length
                    ny = -dx / length
                    mx = (x1 + x2) / 2
                    my = (y1 + y2) / 2
                    tx = mx + nx * max(4, 8 / self.scale)
                    ty = my + ny * max(4, 8 / self.scale)
                    tsx, tsy = self._world_to_screen(tx, ty)
                    self.canvas.create_line(
                        *self._world_to_screen(mx, my),
                        tsx,
                        tsy,
                        fill=color,
                        width=line_width,
                    )

    def _render_vertices(
        self, min_x: float, min_y: float, max_x: float, max_y: float
    ) -> None:
        for vertex in self.map.vertices:
            if not (min_x - 16 <= vertex.x <= max_x + 16 and min_y - 16 <= vertex.y <= max_y + 16):
                continue
            sx, sy = self._world_to_screen(vertex.x, vertex.y)
            selected = vertex in self.selected
            highlighted = vertex is self.highlight and self.show_highlight
            size = 4 if selected or highlighted else 3
            if highlighted:
                color = HIGHLIGHT_COLOR
            elif selected:
                color = SELECTION_COLOR
            else:
                color = VERTEX_COLOR
            self.canvas.create_rectangle(
                sx - size, sy - size, sx + size, sy + size, fill=color, outline=""
            )

    def _render_things(
        self, min_x: float, min_y: float, max_x: float, max_y: float
    ) -> None:
        for thing in self.map.things:
            if not self._thing_visible(thing):
                continue
            if not (min_x - 32 <= thing.x <= max_x + 32 and min_y - 32 <= thing.y <= max_y + 32):
                continue
            sx, sy = self._world_to_screen(thing.x, thing.y)
            selected = thing in self.selected
            highlighted = thing is self.highlight and self.show_highlight
            info = thing_info(thing.type)
            if self.fixed_things_scale:
                radius = 8 if selected or highlighted else 6
            else:
                world_radius = max(4.0, float(info.display_radius))
                radius = max(1.5, min(64.0, world_radius * self.scale))
                if selected or highlighted:
                    radius += 2.0
            if highlighted:
                color = HIGHLIGHT_COLOR
            elif selected:
                color = SELECTION_COLOR
            elif info.color is not None:
                color = "#{:02x}{:02x}{:02x}".format(*info.color)
            else:
                color = _thing_color(thing.type)
            self.canvas.create_oval(
                sx - radius,
                sy - radius,
                sx + radius,
                sy + radius,
                outline=color,
                width=2 if selected or highlighted else 1,
            )
            angle = math.radians(thing.angle)
            ax = sx + math.cos(angle) * (radius + 6)
            ay = sy - math.sin(angle) * (radius + 6)
            self.canvas.create_line(sx, sy, ax, ay, fill=color)

    def _render_map_boundary(self) -> None:
        if not self.map.vertices:
            return
        min_x, min_y, max_x, max_y = self.map.bounds()
        x1, y1 = self._world_to_screen(min_x, min_y)
        x2, y2 = self._world_to_screen(max_x, max_y)
        self.canvas.create_rectangle(
            min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2),
            outline=GRID_MAJOR_COLOR,
        )
        cx = (min_x + max_x) / 2.0
        cy = (min_y + max_y) / 2.0
        sx, sy = self._world_to_screen(cx, cy)
        self.canvas.create_line(sx - 6, sy, sx + 6, sy, fill=GRID_MAJOR_COLOR)
        self.canvas.create_line(sx, sy - 6, sx, sy + 6, fill=GRID_MAJOR_COLOR)

    def _render_selection_labels(self) -> None:
        if not self.show_selection_numbers:
            return
        if self.mode not in ("lines", "sectors", "things"):
            return
        labels = [
            item for item in self.selection_order if item in self.selected
        ][:256]
        for index, item in enumerate(labels, start=1):
            if isinstance(item, MapLinedef) and self.mode == "lines":
                x = (item.v1.x + item.v2.x) / 2.0
                y = (item.v1.y + item.v2.y) / 2.0
            elif isinstance(item, MapSector) and self.mode == "sectors":
                loops = polygon_loops_without_holes(self._polygons(item))
                if not loops:
                    continue
                points = loops[0]
                x = sum(point[0] for point in points) / len(points)
                y = sum(point[1] for point in points) / len(points)
            elif isinstance(item, MapThing) and self.mode == "things":
                x, y = item.x, item.y
            else:
                continue
            sx, sy = self._world_to_screen(x, y)
            for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                self.canvas.create_text(
                    sx + dx, sy + dy, text=str(index), fill="#000000",
                    font=("TkDefaultFont", 8, "bold"),
                )
            self.canvas.create_text(
                sx, sy, text=str(index), fill="#ffffff",
                font=("TkDefaultFont", 8, "bold"),
            )

    def _render_draw_preview(self) -> None:
        if not self.draw_mode or not self.draw_points:
            return
        points = list(self.draw_points)
        if self._last_world:
            x, y, _ = self._snap_point(*self._last_world)
            points.append((x, y, None))
        for x, y, _vertex in points:
            sx, sy = self._world_to_screen(x, y)
            self.canvas.create_oval(
                sx - 3, sy - 3, sx + 3, sy + 3, outline="#60ff60", fill=""
            )
        if self.shape_anchor is not None and self.shape_mode in (
            "rectangle", "ellipse", "grid"
        ):
            cx, cy, _ = self._snap_draw_point(*self._last_world, 0)
            if self.shape_mode == "rectangle":
                preview_points = self._rectangle_points(
                    self.shape_anchor, (cx, cy)
                )
            elif self.shape_mode == "ellipse":
                preview_points = self._ellipse_points(
                    self.shape_anchor, (cx, cy)
                )
            else:
                ax, ay = self.shape_anchor
                if self.grid_slices_h and self.grid_slices_v:
                    x0, x1 = sorted((ax, cx))
                    y0, y1 = sorted((ay, cy))
                    preview_points = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
                else:
                    preview_points = []
            if preview_points:
                screen_points: List[float] = []
                for x, y in preview_points:
                    sx, sy = self._world_to_screen(x, y)
                    screen_points.extend((sx, sy))
                if len(screen_points) >= 6:
                    self.canvas.create_polygon(
                        screen_points, outline="#60ff60", fill="",
                        dash=(4, 2),
                    )
                if self.shape_mode == "grid" and preview_points:
                    x0, x1 = sorted((preview_points[0][0], preview_points[1][0]))
                    y0, y1 = sorted((preview_points[0][1], preview_points[3][1]))
                    for index in range(1, self.grid_slices_h):
                        x = int(round(x0 + (x1 - x0) * index / self.grid_slices_h))
                        sx1, sy1 = self._world_to_screen(x, y0)
                        sx2, sy2 = self._world_to_screen(x, y1)
                        self.canvas.create_line(sx1, sy1, sx2, sy2, fill="#60ff60", dash=(4, 2))
                    for index in range(1, self.grid_slices_v):
                        y = int(round(y0 + (y1 - y0) * index / self.grid_slices_v))
                        sx1, sy1 = self._world_to_screen(x0, y)
                        sx2, sy2 = self._world_to_screen(x1, y)
                        self.canvas.create_line(sx1, sy1, sx2, sy2, fill="#60ff60", dash=(4, 2))
        elif self.shape_mode == "curve" and len(points) >= 2:
            sampled = self._catmull_rom([(x, y) for x, y, _ in points])
            screen_points: List[float] = []
            for x, y in sampled:
                sx, sy = self._world_to_screen(x, y)
                screen_points.extend((sx, sy))
            if len(screen_points) >= 4:
                self.canvas.create_line(*screen_points, fill="#60ff60", dash=(4, 2))
        else:
            sampled = [(x, y) for x, y, _ in points]
            screen_points: List[float] = []
            for x, y in sampled:
                sx, sy = self._world_to_screen(x, y)
                screen_points.extend((sx, sy))
            if len(screen_points) >= 4:
                self.canvas.create_line(*screen_points, fill="#60ff60", dash=(4, 2))
        first_x, first_y, _ = self.draw_points[0]
        fx, fy = self._world_to_screen(first_x, first_y)
        self.canvas.create_oval(
            fx - 6, fy - 6, fx + 6, fy + 6, outline="#ffff60", width=2
        )

    # ------------------------------------------------------------------ status

    def _update_status(self) -> None:
        wx, wy = self._last_world
        selected = len(self._selected_of_mode())
        highlight = self.highlight
        info = ""
        if highlight is not None:
            if isinstance(highlight, MapSector):
                info = f"Sector {self.map.sectors.index(highlight) if highlight in self.map.sectors else '?'}"
            elif isinstance(highlight, MapLinedef):
                info = f"Linedef {self.map.linedefs.index(highlight) if highlight in self.map.linedefs else '?'}"
            elif isinstance(highlight, MapVertex):
                info = f"Vertex {self.map.vertices.index(highlight) if highlight in self.map.vertices else '?'}"
            elif isinstance(highlight, MapThing):
                info = thing_info(highlight.type).name
        text = (
            f"{MODE_LABELS.get(self.mode, self.mode):9}  "
            f"X {int(round(wx)):6d}  Y {int(round(wy)):6d}  "
            f"zoom {self.scale * 100:6.1f}%  grid {self.grid_size}  "
            f"selected {selected}"
        )
        if info:
            text += f"  |  {info}"
        if self.draw_mode:
            text += "  [drawing: click points, Enter to finish, Esc to cancel]"
        self.status_label.configure(text=text)
        self.stats_label.configure(
            text=(
                f"{len(self.map.vertices)} vertices\n"
                f"{len(self.map.linedefs)} lines\n"
                f"{len(self.map.sectors)} sectors\n"
                f"{len(self.map.things)} things\n"
                f"{len(self.map.sidedefs)} sides"
            )
        )
        self.zoom_label.configure(text=f"{self.scale * 100:.0f}%")

    # --------------------------------------------------------------- selection

    def _world_pixels(self, pixels: float) -> float:
        return pixels / max(self.scale, 0.001)

    def _hit_test(self, world_x: float, world_y: float):
        if self.mode == "vertices":
            best = None
            best_distance = self._world_pixels(HIGHLIGHT_RANGE)
            for vertex in self.map.vertices:
                distance = math.hypot(vertex.x - world_x, vertex.y - world_y)
                if distance <= best_distance:
                    best_distance = distance
                    best = vertex
            return best
        if self.mode == "lines":
            best = None
            best_distance = self._world_pixels(HIGHLIGHT_RANGE)
            for line in self.map.linedefs:
                distance = _distance_to_segment(
                    world_x,
                    world_y,
                    line.v1.x,
                    line.v1.y,
                    line.v2.x,
                    line.v2.y,
                )
                if distance <= best_distance:
                    best_distance = distance
                    best = line
            return best
        if self.mode == "sectors":
            # UDB highlights the sector on the cursor side of the nearest
            # linedef, not by point-in-polygon tests.
            nearest = None
            nearest_distance = float("inf")
            for line in self.map.linedefs:
                distance = _distance_to_segment(
                    world_x,
                    world_y,
                    line.v1.x,
                    line.v1.y,
                    line.v2.x,
                    line.v2.y,
                )
                if distance < nearest_distance:
                    nearest_distance = distance
                    nearest = line
            if nearest is None:
                return None
            dx = nearest.v2.x - nearest.v1.x
            dy = nearest.v2.y - nearest.v1.y
            side = dx * (world_y - nearest.v1.y) - dy * (world_x - nearest.v1.x)
            side = nearest.front if side < 0 else nearest.back
            return side.sector if side is not None else None
        best = None
        best_distance = self._world_pixels(HIGHLIGHT_THINGS_RANGE)
        for thing in self.map.things:
            if not self._thing_visible(thing):
                continue
            distance = math.hypot(thing.x - world_x, thing.y - world_y)
            if distance <= best_distance:
                best_distance = distance
                best = thing
        return best

    def _update_highlight(self, world_x: float, world_y: float) -> None:
        previous = self.highlight
        self.highlight = self._hit_test(world_x, world_y)
        if previous is not self.highlight:
            self._render()

    def _selected_of_mode(self) -> Set[object]:
        if self.mode == "vertices":
            return {item for item in self.selected if isinstance(item, MapVertex)}
        if self.mode == "lines":
            return {item for item in self.selected if isinstance(item, MapLinedef)}
        if self.mode == "sectors":
            return {item for item in self.selected if isinstance(item, MapSector)}
        return {item for item in self.selected if isinstance(item, MapThing)}

    def _clear_selection(self) -> None:
        self.selected.clear()
        self.selection_order.clear()
        self._populate_properties()
        self._render()

    def _thing_visible(self, thing: MapThing) -> bool:
        if not self.thing_filter_groups:
            return True
        return thing_info(thing.type).group in self.thing_filter_groups

    def _things_in_sector(self, sector: MapSector) -> Set[MapThing]:
        result: Set[MapThing] = set()
        for thing in self.map.things:
            if not self._thing_visible(thing):
                continue
            if self.map.sector_contains_point(sector, thing.x, thing.y):
                result.add(thing)
        return result

    def _sync_sector_boundary_selection(self, sectors: Sequence[MapSector]) -> None:
        """Mirror UDB SelectSector: a boundary line is selected when either of
        its sidedefs points at a selected sector."""
        for sector in sectors:
            for line in sector.lines:
                front_selected = (
                    line.front is not None
                    and line.front.sector is not None
                    and line.front.sector in self.selected
                )
                back_selected = (
                    line.back is not None
                    and line.back.sector is not None
                    and line.back.sector in self.selected
                )
                should_select = front_selected or back_selected
                if should_select:
                    if line not in self.selected:
                        self.selected.add(line)
                    if line not in self.selection_order:
                        self.selection_order.append(line)
                elif line in self.selected:
                    self.selected.discard(line)
                    if line in self.selection_order:
                        self.selection_order.remove(line)

    def _toggle_selection(self, element, include_things: bool = True) -> None:
        if element is None:
            return
        if element not in self.selected:
            self.selected = {element}
            self.selection_order = [element]
        if isinstance(element, MapSector):
            self._sync_sector_boundary_selection([element])
            if include_things and self.sync_things:
                for thing in self._things_in_sector(element):
                    self.selected.add(thing)
                    if thing not in self.selection_order:
                        self.selection_order.append(thing)
        self._populate_properties()
        self._render()

    def _marquee_rect(
        self, x1: float, y1: float, x2: float, y2: float
    ) -> Set[object]:
        return self._elements_in_rect(x1, y1, x2, y2)

    def _apply_marquee_selection(
        self,
        found: Set[object],
        modifiers: int,
        start_world: Tuple[float, float],
        include_things: bool,
    ) -> None:
        shift = bool(modifiers & TK_SHIFT)
        ctrl = bool(modifiers & TK_CONTROL)
        additive_pref = bool(self.editor.prefs.get("map_additive_select", False))
        if ctrl and shift:
            mode = "intersect"
        elif ctrl:
            mode = "subtract"
        elif shift != additive_pref:
            mode = "add"
        else:
            mode = "select"
        previous_sectors = (
            {item for item in self.selected if isinstance(item, MapSector)}
            if self.mode == "sectors"
            else set()
        )
        if include_things and self.mode == "lines":
            min_x, max_x = sorted((start_world[0], self._last_world[0]))
            min_y, max_y = sorted((start_world[1], self._last_world[1]))
            for thing in self.map.things:
                if min_x <= thing.x <= max_x and min_y <= thing.y <= max_y:
                    found.add(thing)
        if mode == "select":
            self.selected = set(found)
        elif mode == "add":
            self.selected |= found
        elif mode == "subtract":
            self.selected -= found
        else:
            self.selected &= found
        ordered = sorted(
            (item for item in found if item in self.selected),
            key=lambda item: math.hypot(
                self._selection_anchor(item)[0] - start_world[0],
                self._selection_anchor(item)[1] - start_world[1],
            ),
        )
        if mode in ("select", "add"):
            self.selection_order = ordered
        elif mode == "intersect":
            self.selection_order = [
                item for item in self.selection_order if item in self.selected
            ]
        else:
            self.selection_order = [
                item for item in self.selection_order if item in self.selected
            ]
        if self.mode == "sectors":
            affected = list(
                previous_sectors
                | {item for item in found if isinstance(item, MapSector)}
            )
            self._sync_sector_boundary_selection(affected)
            if include_things:
                for sector in affected:
                    for thing in self._things_in_sector(sector):
                        if mode == "subtract":
                            self.selected.discard(thing)
                        else:
                            self.selected.add(thing)
                        if mode in ("select", "add") and thing not in self.selection_order:
                            self.selection_order.append(thing)
        self._populate_properties()
        self._render()

    def _select(self, element, additive: bool, toggle: bool) -> None:
        if element is None:
            if not additive and not toggle:
                self.selected.clear()
                self.selection_order.clear()
        elif toggle:
            if element in self.selected:
                self.selected.remove(element)
                if element in self.selection_order:
                    self.selection_order.remove(element)
            else:
                self.selected.add(element)
                self.selection_order.append(element)
        elif additive:
            self.selected.add(element)
            if element not in self.selection_order:
                self.selection_order.append(element)
        elif element in self.selected:
            pass
        else:
            self.selected = {element}
            self.selection_order = [element]
        self._populate_properties()
        self._render()

    def _elements_in_rect(
        self, x1: float, y1: float, x2: float, y2: float
    ) -> Set[object]:
        min_x, max_x = sorted((x1, x2))
        min_y, max_y = sorted((y1, y2))
        result: Set[object] = set()
        if self.mode == "vertices":
            for vertex in self.map.vertices:
                if min_x <= vertex.x <= max_x and min_y <= vertex.y <= max_y:
                    result.add(vertex)
        elif self.mode == "things":
            for thing in self.map.things:
                if not self._thing_visible(thing):
                    continue
                if min_x <= thing.x <= max_x and min_y <= thing.y <= max_y:
                    result.add(thing)
        elif self.mode == "lines":
            for line in self.map.linedefs:
                inside1 = (
                    min_x <= line.v1.x <= max_x and min_y <= line.v1.y <= max_y
                )
                inside2 = (
                    min_x <= line.v2.x <= max_x and min_y <= line.v2.y <= max_y
                )
                if self.select_touching:
                    # UDB "select touching": either endpoint inside or the
                    # segment intersects the marquee outline.
                    if inside1 or inside2 or self._segment_intersects_rect(
                        line.v1.x, line.v1.y, line.v2.x, line.v2.y,
                        min_x, min_y, max_x, max_y,
                    ):
                        result.add(line)
                elif inside1 and inside2:
                    result.add(line)
        elif self.mode == "sectors":
            for sector in self.map.sectors:
                polygons = self._polygons(sector)
                if not polygons:
                    continue
                points = [point for polygon in polygons for point in polygon]
                if not points:
                    continue
                points_min_x = min(point[0] for point in points)
                points_max_x = max(point[0] for point in points)
                points_min_y = min(point[1] for point in points)
                points_max_y = max(point[1] for point in points)
                if self.select_touching:
                    if (
                        points_max_x >= min_x
                        and points_min_x <= max_x
                        and points_max_y >= min_y
                        and points_min_y <= max_y
                    ):
                        result.add(sector)
                elif (
                    min_x <= points_min_x
                    and points_max_x <= max_x
                    and min_y <= points_min_y
                    and points_max_y <= max_y
                ):
                    result.add(sector)
        return result

    @staticmethod
    def _segment_intersects_rect(
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        min_x: float,
        min_y: float,
        max_x: float,
        max_y: float,
    ) -> bool:
        edges = (
            (min_x, min_y, max_x, min_y),
            (max_x, min_y, max_x, max_y),
            (max_x, max_y, min_x, max_y),
            (min_x, max_y, min_x, min_y),
        )
        for ax, ay, bx, by in edges:
            if _segments_intersect(x1, y1, x2, y2, ax, ay, bx, by):
                return True
        return False

    def _selection_anchor(self, item) -> Tuple[float, float]:
        if isinstance(item, (MapVertex, MapThing)):
            return (item.x, item.y)
        if isinstance(item, MapLinedef):
            return (item.v1.x, item.v1.y)
        if isinstance(item, MapSector):
            polygons = self._polygons(item)
            if polygons and polygons[0]:
                point = polygons[0][0]
                return (point[0], point[1])
        return (0.0, 0.0)

    def _mode_changed(self) -> None:
        self.mode = self.mode_var.get()
        self._cancel_draw()
        self._update_highlight(*self._last_world)
        self._populate_properties()
        self._render()

    def select_all(self) -> None:
        if self.mode == "vertices":
            self.selected = set(self.map.vertices)
        elif self.mode == "lines":
            self.selected = set(self.map.linedefs)
        elif self.mode == "sectors":
            self.selected = set(self.map.sectors)
        else:
            self.selected = set(self.map.things)
        self.selection_order = list(self.selected)
        self._populate_properties()
        self._render()

    def _toggle_grid(self) -> None:
        self.show_grid = bool(self.grid_var.get())
        self.editor.prefs.set("map_show_grid", self.show_grid)
        self._render()

    def _toggle_snap(self) -> None:
        self.snap_to_grid = bool(self.snap_var.get())
        self.editor.prefs.set("map_snap_to_grid", self.snap_to_grid)
        self._render()

    def _toggle_snap_geometry(self) -> None:
        self.snap_to_geometry = bool(self.snap_geom_var.get())
        self.editor.prefs.set("map_snap_to_geometry", self.snap_to_geometry)
        self._render()

    def _view_mode_changed(self, _event=None) -> None:
        mapping = {
            "Normal": "normal",
            "Brightness": "brightness",
            "Floor Textures": "floors",
            "Ceiling Textures": "ceilings",
        }
        self.view_mode = mapping.get(self.view_var.get(), "normal")
        self.editor.prefs.set("map_view_mode", self.view_mode)
        self._render()

    def set_view_mode(self, mode: str) -> None:
        labels = {
            "normal": "Normal",
            "brightness": "Brightness",
            "floors": "Floor Textures",
            "ceilings": "Ceiling Textures",
        }
        if mode not in labels:
            return
        self.view_var.set(labels[mode])
        self._view_mode_changed()

    def toggle_draw_action(self) -> None:
        self.draw_var.set(not self.draw_var.get())
        self._toggle_draw()

    def toggle_grid_action(self) -> None:
        self.grid_var.set(not self.grid_var.get())
        self._toggle_grid()

    def toggle_snap_action(self) -> None:
        self.snap_var.set(not self.snap_var.get())
        self._toggle_snap()

    def toggle_snap_geometry_action(self) -> None:
        self.snap_geom_var.set(not self.snap_geom_var.get())
        self._toggle_snap_geometry()

    def toggle_always_show_vertices(self) -> None:
        self.always_show_vertices = not self.always_show_vertices
        self.editor.prefs.set(
            "map_always_show_vertices", self.always_show_vertices
        )
        self.editor.set_status(
            "Always show vertices is "
            f"{'ON' if self.always_show_vertices else 'OFF'}"
        )
        self._render()

    def toggle_fixed_things_scale(self) -> None:
        self.fixed_things_scale = not self.fixed_things_scale
        self.editor.prefs.set(
            "map_fixed_things_scale", self.fixed_things_scale
        )
        self.editor.set_status(
            "Fixed things scale is "
            f"{'ON' if self.fixed_things_scale else 'OFF'}"
        )
        self._render()

    @staticmethod
    def _clear_two_sided_middles(line: MapLinedef) -> None:
        if line.front is not None and line.back is not None:
            line.front.middle = "-"
            line.back.middle = "-"

    def _toggle_highlight(self) -> None:
        self.show_highlight = not self.show_highlight
        self.editor.prefs.set("map_show_highlight", self.show_highlight)
        self.editor.set_status(
            f"Highlight is now {'ON' if self.show_highlight else 'OFF'}"
        )
        self._render()

    def _toggle_full_brightness(self) -> None:
        self.full_brightness = not self.full_brightness
        self.editor.prefs.set("map_full_brightness", self.full_brightness)
        self.editor.set_status(
            f"Full brightness is now {'ON' if self.full_brightness else 'OFF'}"
        )
        self._render()

    def _toggle_dynamic_grid(self) -> None:
        self.dynamic_grid = not self.dynamic_grid
        self.editor.prefs.set("map_dynamic_grid", self.dynamic_grid)
        self.editor.set_status(
            f"Dynamic grid size is now {'ON' if self.dynamic_grid else 'OFF'}"
        )
        if self.dynamic_grid:
            self._match_grid_size_to_view()
        self._render()

    def _sync_from_var(self) -> None:
        self.sync_things = bool(self.sync_var.get())
        self.editor.prefs.set("map_sync_things", self.sync_things)
        self.editor.set_status(
            f"Synchronized things editing is now "
            f"{'ON' if self.sync_things else 'OFF'}"
        )
        self._render()

    def _toggle_sync_things(self) -> None:
        self.sync_things = not self.sync_things
        self.sync_var.set(self.sync_things)
        self.editor.prefs.set("map_sync_things", self.sync_things)
        self.editor.set_status(
            f"Synchronized things editing is now "
            f"{'ON' if self.sync_things else 'OFF'}"
        )
        self._render()

    # ------------------------------------------------------------------ events

    @staticmethod
    def _mods(event) -> int:
        return int(getattr(event, "state", 0))

    def _include_things_for_selection(self, mods: int) -> bool:
        return bool(mods & TK_ALT) ^ self.sync_things

    def _on_motion(self, event) -> None:
        world_x, world_y = self._screen_to_world(event.x, event.y)
        if self._panning:
            if self._pan_last is None:
                self._pan_last = (event.x, event.y)
                self._last_world = (world_x, world_y)
                return
            last_x, last_y = self._pan_last
            self.center_x -= (event.x - last_x) / max(self.scale, 0.001)
            self.center_y += (event.y - last_y) / max(self.scale, 0.001)
            self._pan_last = (event.x, event.y)
            self._last_world = self._screen_to_world(event.x, event.y)
            self._render()
            return
        self._last_world = (world_x, world_y)
        if self.draw_mode:
            self._render()
            self._update_status()
            return
        if not self._drag_start and not self._marquee_start and not self._paint_active:
            self._update_highlight(world_x, world_y)
        self._update_status()

    def _on_left_press(self, event) -> str:
        self.canvas.focus_set()
        world_x, world_y = self._screen_to_world(event.x, event.y)
        self._last_world = (world_x, world_y)
        if self.edit_selection_mode:
            self._begin_edit_selection_drag(world_x, world_y, self._mods(event))
            return "break"
        if self.draw_mode:
            self._handle_draw_click(world_x, world_y, self._mods(event))
            return "break"
        if self.make_sector_mode:
            self._make_sector_at(world_x, world_y)
            return "break"
        if self._panning:
            return "break"
        self._marquee_start = (world_x, world_y)
        self._marquee_screen = (event.x, event.y)
        self._marquee_modifiers = self._mods(event)
        self._marquee_active = False
        return "break"

    def _on_left_motion(self, event) -> str:
        world_x, world_y = self._screen_to_world(event.x, event.y)
        self._last_world = (world_x, world_y)
        if self.edit_selection_mode and self._edit_sel_start is not None:
            self._update_edit_selection_drag(world_x, world_y, self._mods(event))
            return "break"
        if self._marquee_start is not None and self._marquee_screen is not None:
            if (
                abs(event.x - self._marquee_screen[0]) > MARQUEE_THRESHOLD
                or abs(event.y - self._marquee_screen[1]) > MARQUEE_THRESHOLD
            ):
                self._marquee_active = True
            self._render()
            return "break"
        self._update_status()
        return "break"

    def _on_left_release(self, event) -> str:
        if self.edit_selection_mode and self._edit_sel_start is not None:
            self._edit_sel_start = None
            self._edit_sel_dragging = False
            self._render()
            return "break"
        if self._marquee_start is not None:
            world_x, world_y = self._screen_to_world(event.x, event.y)
            if self._marquee_active:
                found = self._elements_in_rect(
                    self._marquee_start[0],
                    self._marquee_start[1],
                    world_x,
                    world_y,
                )
                include_things = self._include_things_for_selection(
                    self._marquee_modifiers
                )
                self._apply_marquee_selection(
                    found,
                    self._marquee_modifiers,
                    self._marquee_start,
                    include_things,
                )
            else:
                self._click_select(world_x, world_y, self._marquee_modifiers)
            self._marquee_start = None
            self._marquee_screen = None
            self._marquee_active = False
            self._render()
        return "break"

    def _click_select(self, world_x: float, world_y: float, mods: int) -> None:
        hit = self._hit_test(world_x, world_y)
        self.highlight = hit
        if hit is None:
            if self.auto_clear_selection and not (mods & (TK_SHIFT | TK_CONTROL)):
                self.selected.clear()
                self.selection_order.clear()
                self._populate_properties()
            return
        if bool(mods & TK_SHIFT):
            self.selected.add(hit)
            if hit not in self.selection_order:
                self.selection_order.append(hit)
            if isinstance(hit, MapSector):
                self._sync_sector_boundary_selection([hit])
        elif bool(mods & TK_CONTROL):
            self.selected.discard(hit)
            if hit in self.selection_order:
                self.selection_order.remove(hit)
            if isinstance(hit, MapSector):
                self._sync_sector_boundary_selection([hit])
        else:
            self._toggle_selection(
                hit, include_things=self._include_things_for_selection(mods)
            )
        self._populate_properties()

    def _on_right_press(self, event) -> str:
        self.canvas.focus_set()
        world_x, world_y = self._screen_to_world(event.x, event.y)
        self._last_world = (world_x, world_y)
        if self.draw_mode:
            self._finish_draw(closed=False)
            return "break"
        hit = self._hit_test(world_x, world_y)
        self.highlight = hit
        mods = self._mods(event)
        if (
            isinstance(hit, MapVertex)
            and bool(mods & TK_CONTROL)
            and not (mods & TK_ALT)
        ):
            self._start_draw_from_vertex(hit)
            return "break"
        if hit is None:
            if self.auto_draw_on_edit:
                if self.mode == "things":
                    self.add_thing_at(world_x, world_y)
                else:
                    self._start_draw(world_x, world_y)
            else:
                self.selected.clear()
                self.selection_order.clear()
                self._populate_properties()
                self._render()
            return "break"
        if hit not in self.selected:
            self.selected = {
                item
                for item in self.selected
                if not isinstance(item, type(hit))
            }
            self.selected.add(hit)
            if isinstance(hit, MapSector) and self.sync_things and not (
                event.state & TK_ALT
            ):
                self.selected |= self._things_in_sector(hit)
            self._populate_properties()
        if self.mode == "things" and (mods & TK_SHIFT):
            before = self.map.to_state()
            clones: Set[MapThing] = set()
            for item in list(self.selected):
                if isinstance(item, MapThing):
                    clone = self.map.new_thing(
                        item.x, item.y, item.angle, item.type, item.flags
                    )
                    clones.add(clone)
            if clones:
                self.selected = {
                    item for item in self.selected if not isinstance(item, MapThing)
                }
                self.selected |= clones
                self.selection_order.extend(clones)
                self._drag_before = before
                self._drag_initial = {}
                self._drag_start = (event.x, event.y)
                for clone in clones:
                    self._drag_initial[clone] = (clone.x, clone.y)
                self._drag_active = False
                self._drag_kind = self.mode
                self._populate_properties()
                return "break"
        self._begin_drag(hit, (event.x, event.y), world_x, world_y, mods)
        return "break"

    def _begin_drag(
        self, hit, screen: Tuple[int, int], world_x: float, world_y: float, mods: int
    ) -> None:
        moving_vertices: Set[MapVertex] = set()
        moving_things: Set[MapThing] = set()
        if self.mode == "vertices":
            for item in self.selected:
                if isinstance(item, MapVertex):
                    moving_vertices.add(item)
        elif self.mode == "lines":
            for item in self.selected:
                if isinstance(item, MapLinedef):
                    moving_vertices.add(item.v1)
                    moving_vertices.add(item.v2)
        elif self.mode == "sectors":
            for item in self.selected:
                if isinstance(item, MapSector):
                    for line in item.lines:
                        moving_vertices.add(line.v1)
                        moving_vertices.add(line.v2)
            if self.sync_things and not (mods & TK_ALT):
                for thing in self.map.things:
                    if thing in self.selected:
                        moving_things.add(thing)
        elif self.mode == "things":
            for item in self.selected:
                if isinstance(item, MapThing):
                    moving_things.add(item)
        if self.sync_things and self.mode in ("vertices", "lines", "sectors"):
            for item in self.selected:
                if isinstance(item, MapThing):
                    moving_things.add(item)
        if not moving_vertices and not moving_things:
            return
        self._drag_start = screen
        self._drag_initial = {}
        for vertex in moving_vertices:
            self._drag_initial[vertex] = (vertex.x, vertex.y)
        for thing in moving_things:
            self._drag_initial[thing] = (thing.x, thing.y)
        self._drag_before = self.map.to_state()
        self._drag_active = False
        self._drag_include_things = bool(moving_things)
        self._drag_kind = self.mode
        self._drag_controller = (
            min(moving_vertices, key=lambda item: item.id)
            if moving_vertices
            else min(moving_things, key=lambda item: item.id)
            if moving_things
            else None
        )

    def _snap_drag_offset(
        self,
        dx: float,
        dy: float,
        mods: int,
        controller: Optional[Tuple[float, float]],
    ) -> Tuple[float, float]:
        grid_snap = self.snap_to_grid
        geometry_snap = self.snap_to_geometry
        if mods & TK_SHIFT:
            grid_snap = not grid_snap
        if mods & TK_CONTROL:
            geometry_snap = not geometry_snap
        cardinal = bool(mods & TK_SHIFT) and bool(mods & TK_ALT)
        grid_increment = bool(mods & TK_ALT) and not cardinal
        if cardinal:
            if abs(dx) >= abs(dy):
                dy = 0.0
            else:
                dx = 0.0
        if geometry_snap and controller is not None and not grid_increment:
            target = (controller[0] + dx, controller[1] + dy)
            best_distance = self._world_pixels(STITCH_RANGE)
            best_vertex: Optional[object] = None
            candidates = (
                self.map.things
                if self.mode == "things"
                else self.map.vertices
            )
            for candidate in candidates:
                if candidate in self._drag_initial:
                    continue
                distance = math.hypot(
                    candidate.x - target[0], candidate.y - target[1]
                )
                if distance <= best_distance:
                    best_distance = distance
                    best_vertex = candidate
            if best_vertex is not None:
                dx = best_vertex.x - controller[0]
                dy = best_vertex.y - controller[1]
        if grid_snap and not grid_increment:
            if controller is not None:
                dx = _snap(controller[0] + dx, self.grid_size) - controller[0]
                dy = _snap(controller[1] + dy, self.grid_size) - controller[1]
        return dx, dy

    def _on_right_motion(self, event) -> str:
        world_x, world_y = self._screen_to_world(event.x, event.y)
        self._last_world = (world_x, world_y)
        if self._drag_start is None or not self._drag_initial:
            return "break"
        if (
            abs(event.x - self._drag_start[0]) > DRAG_THRESHOLD
            or abs(event.y - self._drag_start[1]) > DRAG_THRESHOLD
            or self._drag_active
        ):
            self._drag_active = True
        if not self._drag_active:
            return "break"
        origin_world = self._screen_to_world(*self._drag_start)
        dx = world_x - origin_world[0]
        dy = world_y - origin_world[1]
        controller: Optional[Tuple[float, float]] = None
        for element, (initial_x, initial_y) in self._drag_initial.items():
            if isinstance(element, MapVertex):
                controller = (initial_x, initial_y)
                break
        if controller is None:
            for element, (initial_x, initial_y) in self._drag_initial.items():
                if isinstance(element, MapThing):
                    controller = (initial_x, initial_y)
                    break
        dx, dy = self._snap_drag_offset(dx, dy, self._mods(event), controller)
        for element, (initial_x, initial_y) in self._drag_initial.items():
            element.x = int(round(initial_x + dx))
            element.y = int(round(initial_y + dy))
        self._invalidate()
        self._render()
        return "break"

    def _stitch_moved_vertices(self, moved: Set[MapVertex]) -> None:
        if not moved:
            return
        stationary = [
            vertex for vertex in self.map.vertices if vertex not in moved
        ]
        for vertex in list(moved):
            if vertex not in self.map.vertices:
                continue
            target = None
            for candidate in stationary:
                if candidate in self.map.vertices and (
                    candidate.x == vertex.x and candidate.y == vertex.y
                ):
                    target = candidate
                    break
            if target is None or target is vertex:
                continue
            for line in list(vertex.lines):
                if line.v1 is vertex:
                    line.v1 = target
                if line.v2 is vertex:
                    line.v2 = target
                if line not in target.lines:
                    target.lines.append(line)
                if line in vertex.lines:
                    vertex.lines.remove(line)
            if vertex in self.map.vertices:
                self.map.vertices.remove(vertex)

    def _on_right_release(self, event) -> str:
        if self._drag_start is not None:
            if self._drag_active and self._drag_before is not None:
                moved = {
                    item
                    for item in self._drag_initial
                    if isinstance(item, MapVertex)
                }
                if moved:
                    self.node_data_stale = True
                    geometry_snap = self.snap_to_geometry
                    if event.state & TK_CONTROL:
                        geometry_snap = not geometry_snap
                    if geometry_snap:
                        apply_drag_stitch(self.map, moved)
                label = {
                    "vertices": "Drag vertex/vertices",
                    "lines": "Drag linedef(s)",
                    "sectors": "Drag sector(s)",
                    "things": "Drag thing(s)",
                }.get(self._drag_kind, "Drag geometry")
                self._after_edit(label, self._drag_before)
            self._drag_start = None
            self._drag_initial.clear()
            self._drag_before = None
            self._drag_active = False
            self._drag_controller = None
            return "break"
        return "break"

    def _on_middle_press(self, event) -> str:
        self.canvas.focus_set()
        world_x, world_y = self._screen_to_world(event.x, event.y)
        self._last_world = (world_x, world_y)
        self._paint_active = True
        self._apply_paint(world_x, world_y, self._mods(event))
        return "break"

    def _apply_paint(self, world_x: float, world_y: float, mods: int) -> None:
        hit = self._hit_test(world_x, world_y)
        if hit is None:
            return
        self.highlight = hit
        if mods & TK_CONTROL:
            self.selected.discard(hit)
        elif mods & TK_SHIFT:
            self.selected.add(hit)
            if hit not in self.selection_order:
                self.selection_order.append(hit)
        else:
            if hit in self.selected:
                self.selected.remove(hit)
            else:
                self.selected.add(hit)
                if hit not in self.selection_order:
                    self.selection_order.append(hit)
        if isinstance(hit, MapSector):
            self._sync_sector_boundary_selection([hit])
            if self.sync_things:
                for thing in self._things_in_sector(hit):
                    if hit in self.selected:
                        self.selected.add(thing)
                    else:
                        self.selected.discard(thing)
        self._populate_properties()
        self._render()

    def _on_middle_motion(self, event) -> str:
        world_x, world_y = self._screen_to_world(event.x, event.y)
        self._last_world = (world_x, world_y)
        self._apply_paint(world_x, world_y, self._mods(event))
        return "break"

    def _on_middle_release(self, _event) -> str:
        self._paint_active = False
        return "break"

    def _set_space(self, value: bool) -> None:
        self._space_down = value
        self._panning = value
        self._pan_last = None
        if value:
            self._pan_last = None
        else:
            self._update_highlight(*self._last_world)

    def _on_wheel(self, event) -> str:
        up = event.num == 4 or getattr(event, "delta", 0) > 0
        mods = self._mods(event)
        shift = mods & TK_SHIFT
        ctrl = mods & TK_CONTROL
        alt = mods & TK_ALT
        if self.edit_selection_mode and ctrl and shift:
            self._rotate_edit_selection(5 if up else -5)
            return "break"
        if self.draw_mode and self.shape_mode in ("rectangle", "ellipse"):
            if ctrl and shift and self.shape_mode == "ellipse":
                self.shape_angle = (self.shape_angle + (5 if up else -5)) % 360
                self.editor.set_status(f"Shape angle {self.shape_angle} degrees")
            elif ctrl:
                self.shape_bevel += 1 if up else -1
                self.editor.set_status(f"Shape bevel {self.shape_bevel}")
            elif shift:
                self.shape_subdiv = max(3, min(512, self.shape_subdiv + (2 if up else -2)))
                self.editor.set_status(f"Shape subdivisions {self.shape_subdiv}")
            self._render()
            return "break"
        if self.draw_mode and self.shape_mode == "grid":
            if ctrl:
                self.grid_slices_h = max(1, min(32, self.grid_slices_h + (1 if up else -1)))
            elif shift:
                self.grid_slices_v = max(1, min(32, self.grid_slices_v + (1 if up else -1)))
            self._render()
            return "break"
        if self.draw_mode and self.shape_mode == "curve" and shift:
            self.shape_segment_length = max(
                16, min(4096, self.shape_segment_length * (2 if up else 0.5))
            )
            self._render()
            return "break"
        if ctrl and shift:
            if self.mode == "things":
                self.rotate_things(clockwise=up)
                return "break"
            return "break"
        if ctrl and alt:
            if self.mode == "sectors":
                self.change_sector_heights(floor_delta=8 if up else -8)
                return "break"
            return "break"
        if ctrl:
            if self.mode == "sectors":
                self.change_sector_brightness(up)
                return "break"
            return "break"
        if shift:
            if self.mode == "sectors":
                self.change_sector_heights(ceiling_delta=8 if up else -8)
                return "break"
            return "break"
        factor = 1.3 if up else 1 / 1.3
        self._zoom_at(event.x, event.y, factor)
        return "break"

    def _zoom_at(self, screen_x: int, screen_y: int, factor: float) -> None:
        world_x, world_y = self._screen_to_world(screen_x, screen_y)
        self.scale = max(0.01, min(90.0, self.scale * factor))
        width, height = self._canvas_size()
        self.center_x = world_x - (screen_x - width / 2) / self.scale
        self.center_y = world_y + (screen_y - height / 2) / self.scale
        self._match_grid_size_to_view()
        self._update_highlight(world_x, world_y)
        self._render()

    def _open_properties(self) -> None:
        self.open_property_dialog()

    def _on_double(self, event) -> str:
        if self.draw_mode:
            return "break"
        world_x, world_y = self._screen_to_world(event.x, event.y)
        hit = self._hit_test(world_x, world_y)
        self.highlight = hit
        if hit is None:
            if self.auto_draw_on_edit:
                if self.mode == "things":
                    self.add_thing_at(world_x, world_y)
                else:
                    self._start_draw(world_x, world_y)
            return "break"
        if hit not in self.selected:
            self.selected = {
                item for item in self.selected if not isinstance(item, type(hit))
            }
            self.selected.add(hit)
            self.selection_order.append(hit)
        self._open_properties()
        return "break"

    def _scroll_view(self, dx: int, dy: int) -> None:
        self.center_x += dx / max(self.scale, 0.001)
        self.center_y += dy / max(self.scale, 0.001)
        self._update_highlight(*self._last_world)
        self._render()

    def _select_mode(self, mode: str) -> None:
        self.mode_var.set(mode)
        self._mode_changed()

    def _on_key(self, event):
        action, translated = self.editor.keybindings.translate_event(
            event, "map2d"
        )
        if action is None:
            if self.editor.keybindings.is_unbound_default(event, "map2d"):
                return "break"
            global_action = self.editor.keybindings.action_for_event(
                event, "global"
            )
            if global_action is not None:
                self.editor.invoke_key_action(global_action)
                return "break"
        elif action.handler is not None:
            handler = getattr(self, action.handler, None)
            if handler is not None:
                handler(*action.args)
                return "break"
        elif translated is not None:
            event = translated
        key = event.keysym.lower()
        mods = self._mods(event)
        ctrl = bool(mods & TK_CONTROL)
        shift = bool(mods & TK_SHIFT)
        alt = bool(mods & TK_ALT)
        if key in ("v", "l", "s", "t") and not ctrl and not alt and not shift:
            self._select_mode(
                {"v": "vertices", "l": "lines", "s": "sectors", "t": "things"}[key]
            )
            return "break"
        digit = GROUP_KEYSYMS.get(key)
        if digit is not None and not alt:
            if ctrl and shift:
                self._clear_group(digit)
                return "break"
            if ctrl and not shift:
                self._assign_group(digit)
                return "break"
            if not ctrl and not shift:
                self._select_group(digit)
                return "break"
        if key == "c" and ctrl and shift and not alt:
            self.copy_properties()
            return "break"
        if key == "c" and shift and not ctrl and not alt:
            if self.mode == "lines":
                self.show_curve_linedefs()
            return "break"
        if key == "v" and ctrl and alt:
            self.paste_properties()
            return "break"
        if key == "v" and ctrl and shift and not alt:
            self.paste_properties()
            return "break"
        if key == "w" and not ctrl and not alt:
            self._pending_visual_sync = shift
            self.editor.open_map_3d(self)
            return "break"
        if key == "c" and not ctrl and not shift and not alt:
            self._clear_selection()
            return "break"
        if key == "h" and not ctrl and not alt:
            self._toggle_highlight()
            return "break"
        if key == "b" and not ctrl and not shift and not alt:
            self._toggle_full_brightness()
            return "break"
        if key == "delete":
            self.delete_selected()
            return "break"
        if key == "backspace":
            if self.draw_mode:
                self._remove_draw_point(first=ctrl)
            elif ctrl:
                self.dissolve_selected()
            else:
                self.dissolve_selected()
            return "break"
        if key == "insert":
            self.insert_item()
            return "break"
        if key == "home":
            self.fit_map()
            return "break"
        if key == "left":
            if self.edit_selection_mode:
                self._move_edit_selection(-self.grid_size, 0)
            else:
                self._scroll_view(-100, 0)
            return "break"
        if key == "right":
            if self.edit_selection_mode:
                self._move_edit_selection(self.grid_size, 0)
            else:
                self._scroll_view(100, 0)
            return "break"
        if key == "up":
            if self.edit_selection_mode:
                self._move_edit_selection(0, self.grid_size)
            else:
                self._scroll_view(0, 100)
            return "break"
        if key == "down":
            if self.edit_selection_mode:
                self._move_edit_selection(0, -self.grid_size)
            else:
                self._scroll_view(0, -100)
            return "break"
        if key == "escape":
            if self.edit_selection_mode:
                self._cancel_edit_selection()
                return "break"
            if self._drag_start is not None:
                for element, (initial_x, initial_y) in self._drag_initial.items():
                    element.x = initial_x
                    element.y = initial_y
                self._drag_start = None
                self._drag_initial.clear()
                self._drag_before = None
                self._drag_active = False
                self._drag_controller = None
                self._invalidate()
                self._render()
                return "break"
            if self.draw_mode:
                self._cancel_draw()
            if self.make_sector_mode:
                self.make_sector_mode = False
                self.editor.set_status("Make Sector mode cancelled")
            return "break"
        if key == "return":
            if self.edit_selection_mode:
                self._accept_edit_selection()
            elif self.draw_mode:
                self._finish_draw(closed=False)
            return "break"
        if key == "bracketleft":
            self.grow_grid()
            return "break"
        if key == "bracketright":
            self.shrink_grid()
            return "break"
        if key == "g" and ctrl and shift and not alt:
            self.show_center_on_coordinates()
            return "break"
        if key == "g" and alt:
            if ctrl:
                self._toggle_dynamic_grid()
            else:
                self.grid_var.set(not self.grid_var.get())
                self._toggle_grid()
            return "break"
        if key == "d" and ctrl:
            if shift and alt:
                self._start_draw(*self._last_world, "curve")
            elif shift:
                self._start_draw(*self._last_world, "rectangle")
            elif alt:
                self._start_draw(*self._last_world, "curve")
            else:
                self._start_draw(*self._last_world, "lines")
            return "break"
        if key == "d" and shift and alt:
            self._start_draw(*self._last_world, "ellipse")
            return "break"
        if key == "d" and shift and not ctrl and not alt:
            self.show_make_door()
            return "break"
        if key == "g" and not alt:
            if self.mode in ("lines", "sectors"):
                if shift and self.mode == "sectors":
                    self._height_gradient("ceiling")
                elif ctrl and self.mode == "sectors":
                    self._height_gradient("floor")
                else:
                    self._brightness_gradient()
            return "break"
        if key == "f" and not ctrl and not alt:
            if self.mode == "lines":
                if shift:
                    self.flip_sidedefs()
                else:
                    self.flip_linedefs()
            elif self.mode == "sectors":
                self.flip_sector_lines()
            return "break"
        if key == "j" and not ctrl and not alt:
            if shift:
                self.merge_sectors()
            else:
                self.join_sectors()
            return "break"
        if key == "t" and shift and not ctrl and not alt:
            self._toggle_sync_things()
            return "break"
        if key in ("1", "exclam") and shift and self.mode == "lines":
            self.selected = {
                item
                for item in self.selected
                if isinstance(item, MapLinedef) and item.back is None
            }
            self._populate_properties()
            self._render()
            return "break"
        if key in ("2", "at") and shift and self.mode == "lines":
            self.selected = {
                item
                for item in self.selected
                if isinstance(item, MapLinedef) and item.back is not None
            }
            self._populate_properties()
            self._render()
            return "break"
        if key == "l" and shift and not ctrl and not alt:
            self.point_things_at_cursor(away=ctrl)
            return "break"
        if key == "a" and ctrl and shift and not alt:
            self.align_things_to_lines()
            return "break"
        if key == "m" and not ctrl and not alt:
            selected_lines = [
                item for item in self.selected if isinstance(item, MapLinedef)
            ]
            if self.mode == "lines" and len(selected_lines) >= 3:
                self.make_sector_from_selection()
            else:
                self.make_sector_mode = not self.make_sector_mode
                if self.make_sector_mode:
                    self.editor.set_status(
                        "Make Sector mode: click inside a closed region."
                    )
                else:
                    self.editor.set_status("Make Sector mode cancelled")
            return "break"
        if key == "e" and not ctrl and not alt:
            if self.edit_selection_mode:
                self._accept_edit_selection()
            elif self.selected:
                self._begin_edit_selection()
            return "break"
        if key == "f9" and ctrl:
            x, y = self._last_world
            self.test_map_from_position(x, y)
            return "break"
        if key == "f9":
            wad_tab = self.wad_tab
            if hasattr(wad_tab, "run_wad"):
                wad_tab.run_wad()
            return "break"
        if key == "f3":
            self.show_find_replace()
            return "break"
        if key == "f4":
            self.show_map_analysis()
            return "break"
        return None

    def shrink_grid(self) -> None:
        """Decrease grid size (halve), UDB action gridinc."""
        smaller = [size for size in GRID_SIZES if size < self.grid_size]
        self.dynamic_grid = False
        self.editor.prefs.set("map_dynamic_grid", False)
        self._set_grid_size(smaller[-1] if smaller else GRID_SIZES[0])

    def grow_grid(self) -> None:
        """Increase grid size (double), UDB action griddec."""
        larger = [size for size in GRID_SIZES if size > self.grid_size]
        self.dynamic_grid = False
        self.editor.prefs.set("map_dynamic_grid", False)
        self._set_grid_size(larger[0] if larger else GRID_SIZES[-1])

    def _set_grid_size(self, new_size: int) -> None:
        self.grid_size = max(1, min(1024, int(new_size)))
        self.editor.prefs.set("grid_size", self.grid_size)
        self._render()

    # ------------------------------------------------------------- UDB actions

    def _ordered_selection(self, kind: type) -> List[object]:
        ordered = [item for item in self.selection_order if isinstance(item, kind)]
        if not ordered:
            ordered = [item for item in self.selected if isinstance(item, kind)]
        return ordered

    def _targets(self, kind: type) -> List[object]:
        items = [item for item in self.selected if isinstance(item, kind)]
        if not items and isinstance(self.highlight, kind):
            items = [self.highlight]
        return items

    def _assign_group(self, digit: str) -> None:
        bit = _group_bit(digit)
        for item in self.selected:
            if hasattr(item, "groups"):
                item.groups |= bit
        self.editor.set_status(f"Assigned selection to group {digit}")
        self._render()

    def _clear_group(self, digit: str) -> None:
        bit = _group_bit(digit)
        for collection in (
            self.map.vertices,
            self.map.linedefs,
            self.map.sectors,
            self.map.things,
        ):
            for item in collection:
                item.groups &= ~bit
        self.editor.set_status(f"Cleared group {digit}")
        self._render()

    def _select_group(self, digit: str) -> None:
        bit = _group_bit(digit)
        selected: Set[object] = set()
        for collection in (
            self.map.vertices,
            self.map.linedefs,
            self.map.sectors,
            self.map.things,
        ):
            for item in collection:
                if item.groups & bit:
                    selected.add(item)
        self.selected = selected
        self.selection_order = [
            item for item in self.selection_order if item in selected
        ]
        for item in selected:
            if item not in self.selection_order:
                self.selection_order.append(item)
        self._populate_properties()
        self._render()
        self.editor.set_status(f"Selected group {digit}")

    def copy_properties(self) -> None:
        candidates = list(self._selected_of_mode())
        element = candidates[0] if candidates else self.highlight
        if element is None:
            return
        if isinstance(element, MapLinedef):
            front = element.front
            back = element.back
            self.property_clipboard = {
                "kind": "line",
                "flags": element.flags,
                "special": element.special,
                "tag": element.tag,
                "front": None if front is None else (
                    front.upper, front.middle, front.lower,
                    front.offset_x, front.offset_y,
                ),
                "back": None if back is None else (
                    back.upper, back.middle, back.lower,
                    back.offset_x, back.offset_y,
                ),
            }
        elif isinstance(element, MapSector):
            self.property_clipboard = {
                "kind": "sector",
                "floor_height": element.floor_height,
                "ceiling_height": element.ceiling_height,
                "floor_texture": element.floor_texture,
                "ceiling_texture": element.ceiling_texture,
                "light": element.light,
                "special": element.special,
                "tag": element.tag,
            }
        elif isinstance(element, MapThing):
            self.property_clipboard = {
                "kind": "thing",
                "angle": element.angle,
                "type": element.type,
                "flags": element.flags,
            }
        elif isinstance(element, MapVertex):
            self.property_clipboard = {
                "kind": "vertex",
                "x": element.x,
                "y": element.y,
            }
        if self.property_clipboard:
            self.editor.set_status("Copied properties")

    def paste_properties(self) -> None:
        clipboard = self.property_clipboard
        if not clipboard:
            return
        targets = list(self._selected_of_mode())
        if not targets and self.highlight is not None:
            targets = [self.highlight]
        targets = [
            item for item in targets
            if isinstance(item, _PROPERTY_TYPES.get(clipboard.get("kind")))
        ]
        if not targets:
            return
        before = self.map.to_state()
        for element in targets:
            if clipboard["kind"] == "line":
                element.flags = clipboard["flags"]
                element.special = clipboard["special"]
                element.tag = clipboard["tag"]
                for side, key in ((element.front, "front"), (element.back, "back")):
                    record = clipboard.get(key)
                    if side is None or record is None:
                        continue
                    upper, middle, lower, ox, oy = record
                    side.upper = upper
                    side.middle = middle
                    side.lower = lower
                    side.offset_x = ox
                    side.offset_y = oy
            elif clipboard["kind"] == "sector":
                element.floor_height = clipboard["floor_height"]
                element.ceiling_height = clipboard["ceiling_height"]
                element.floor_texture = clipboard["floor_texture"]
                element.ceiling_texture = clipboard["ceiling_texture"]
                element.light = clipboard["light"]
                element.special = clipboard["special"]
                element.tag = clipboard["tag"]
            elif clipboard["kind"] == "thing":
                element.angle = clipboard["angle"]
                element.type = clipboard["type"]
                element.flags = clipboard["flags"]
            elif clipboard["kind"] == "vertex":
                element.x = clipboard["x"]
                element.y = clipboard["y"]
        self.node_data_stale = True
        self._after_edit("Paste properties", before)
        self._populate_properties()

    def insert_item(self) -> None:
        world_x, world_y = self._last_world
        if self.mode == "things":
            self.add_thing_at(world_x, world_y)
            return
        self._start_draw(world_x, world_y)

    def dissolve_selected(self) -> None:
        if self.mode == "things":
            return
        if self.mode in ("vertices", "sectors"):
            self.delete_selected()
            return
        targets = [item for item in self._targets(MapLinedef)]
        if not targets:
            return
        before = self.map.to_state()
        for line in targets:
            if line not in self.map.linedefs:
                continue
            front = line.front.sector if line.front is not None else None
            back = line.back.sector if line.back is not None else None
            self.map.remove_linedef(line)
            if front is not None and back is not None and front is not back:
                self._join_sector_objects(front, back)
        self.selected.clear()
        self.selection_order.clear()
        self.node_data_stale = True
        self._after_edit("Dissolve linedef(s)", before)
        self._populate_properties()

    def _join_sector_objects(self, base: MapSector, other: MapSector) -> None:
        if other is base or base not in self.map.sectors or other not in self.map.sectors:
            return
        sides = list(self.map.sidedefs)
        seen = set(sides)
        for line in self.map.linedefs:
            for side in (line.front, line.back):
                if side is not None and side not in seen:
                    sides.append(side)
                    seen.add(side)
        for side in sides:
            if side.sector is not other:
                continue
            side.sector = base
            if side not in base.sides:
                base.sides.append(side)
        for line in self.map.linedefs:
            if (
                line.front is not None and line.front.sector is base
            ) or (
                line.back is not None and line.back.sector is base
            ):
                if line not in base.lines:
                    base.lines.append(line)
        self.map.sectors.remove(other)

    def flip_linedefs(self) -> None:
        targets = [item for item in self._targets(MapLinedef)]
        if not targets:
            return
        before = self.map.to_state()
        for line in targets:
            if line not in self.map.linedefs:
                continue
            line.v1, line.v2 = line.v2, line.v1
            line.front, line.back = line.back, line.front
            self.node_data_stale = True
        self._after_edit("Flip linedef(s)", before)
        self._render()

    def flip_sidedefs(self) -> None:
        targets = [item for item in self._targets(MapLinedef)]
        targets = [line for line in targets if line.front is not None and line.back is not None]
        if not targets:
            return
        before = self.map.to_state()
        for line in targets:
            line.front, line.back = line.back, line.front
            if line.front is not None:
                line.front.line = line
            if line.back is not None:
                line.back.line = line
            self.node_data_stale = True
        self._after_edit("Flip sidedefs", before)
        self._render()

    def select_similar(self) -> None:
        candidates = list(self._selected_of_mode())
        element = candidates[0] if candidates else self.highlight
        if element is None:
            return
        if isinstance(element, MapLinedef):
            def signature(item):
                return (
                    item.flags,
                    item.special,
                    item.tag,
                    item.front.upper if item.front else None,
                    item.front.middle if item.front else None,
                    item.front.lower if item.front else None,
                    item.back.upper if item.back else None,
                    item.back.middle if item.back else None,
                    item.back.lower if item.back else None,
                )
            pool = self.map.linedefs
        elif isinstance(element, MapSector):
            def signature(item):
                return (
                    item.floor_height,
                    item.ceiling_height,
                    item.floor_texture,
                    item.ceiling_texture,
                    item.light,
                    item.special,
                    item.tag,
                )
            pool = self.map.sectors
        elif isinstance(element, MapThing):
            def signature(item):
                return (item.type, item.angle, item.flags)
            pool = self.map.things
        elif isinstance(element, MapVertex):
            def signature(item):
                return (item.x, item.y)
            pool = self.map.vertices
        else:
            return
        target = signature(element)
        selected = {item for item in pool if signature(item) == target}
        self.selected = selected
        self.selection_order = list(selected)
        self._populate_properties()
        self._render()
        self.editor.set_status(f"Selected {len(selected)} similar elements")

    def change_map_element_index(self) -> None:
        collections = {
            "vertices": self.map.vertices,
            "lines": self.map.linedefs,
            "sectors": self.map.sectors,
            "things": self.map.things,
        }
        collection = collections.get(self.mode)
        if collection is None:
            return
        selected = [item for item in self.selected if item in collection]
        if len(selected) != 1:
            self.editor.set_status("Select exactly one element to change its index")
            return
        element = selected[0]
        try:
            current = collection.index(element) + 1
        except ValueError:
            return
        new_index = simpledialog.askinteger(
            "Change Map Element Index",
            f"Current index: {current}\nNew index (1-{len(collection)}):",
            parent=self,
            initialvalue=current,
            minvalue=1,
            maxvalue=len(collection),
        )
        if new_index is None or new_index == current:
            return
        before = self.map.to_state()
        collection.remove(element)
        collection.insert(new_index - 1, element)
        self.node_data_stale = True
        self._after_edit("Change map element index", before)
        self._populate_properties()

    def align_linedefs(self) -> None:
        if self.mode != "lines":
            self.editor.set_status("Align Linedefs is only available in Linedefs mode")
            return
        lines = list(self._targets(MapLinedef))
        if not lines:
            self.editor.set_status("Select or highlight linedefs to align")
            return
        reference = None
        for line in (
            [self.highlight]
            if isinstance(self.highlight, MapLinedef)
            else lines
        ):
            if line is None:
                continue
            if line.front is not None and line.front.sector is not None:
                reference = line.front.sector
                break
            if line.back is not None and line.back.sector is not None:
                reference = line.back.sector
                break
        if reference is None:
            self.editor.set_status("Align Linedefs: no reference sector found")
            return
        before = self.map.to_state()
        flipped = 0
        for line in lines:
            front_sector = line.front.sector if line.front is not None else None
            back_sector = line.back.sector if line.back is not None else None
            if front_sector is reference:
                continue
            if back_sector is reference:
                line.v1, line.v2 = line.v2, line.v1
                line.front, line.back = line.back, line.front
                flipped += 1
        if flipped == 0:
            self.editor.set_status(
                "Align Linedefs: selected lines already face the reference sector"
            )
            return
        self.node_data_stale = True
        self._after_edit("Align linedefs", before)
        self._populate_properties()
        self.editor.set_status(f"Aligned {flipped} linedef(s)")

    def split_selected_linedefs(self) -> None:
        if self.mode != "lines":
            return
        targets = list(self._targets(MapLinedef))
        if not targets:
            return
        before = self.map.to_state()
        for line in targets:
            if line not in self.map.linedefs:
                continue
            if line is self.highlight:
                x, y = self._last_world
                x1, y1 = line.v1.x, line.v1.y
                x2, y2 = line.v2.x, line.v2.y
                dx = x2 - x1
                dy = y2 - y1
                length_sq = dx * dx + dy * dy
                t = 0.5
                if length_sq > 0:
                    t = max(0.0, min(1.0, ((x - x1) * dx + (y - y1) * dy) / length_sq))
                split_x = x1 + t * dx
                split_y = y1 + t * dy
            else:
                split_x = (line.v1.x + line.v2.x) / 2.0
                split_y = (line.v1.y + line.v2.y) / 2.0
            split_linedef(self.map, line, split_x, split_y)
        merge_coincident_vertices(self.map)
        self.node_data_stale = True
        self._after_edit("Split linedefs", before)
        self._populate_properties()

    def begin_edit_selection(self) -> None:
        if not self.selected:
            self.editor.set_status("Select geometry to edit first")
            return
        self._begin_edit_selection()

    def toggle_make_sector_mode(self) -> None:
        self.make_sector_mode = not self.make_sector_mode
        self.editor.set_status(
            "Make Sector mode: click inside a closed region."
            if self.make_sector_mode
            else "Make Sector mode cancelled"
        )

    def make_sector_from_selection(self) -> None:
        error_message = "A sector needs to be a fully closed polygon"
        selected = {
            item for item in self.selected if isinstance(item, MapLinedef)
        }
        if not selected and isinstance(self.highlight, MapLinedef):
            selected = {self.highlight}
        if len(selected) < 3:
            messagebox.showerror(
                "Make Sector", error_message, parent=self
            )
            return
        before = self.map.to_state()
        self._merge_selected_coincident_vertices(selected)
        selected = {
            line for line in selected if line in self.map.linedefs
        }
        selected, merged_lines = self._merge_selected_coincident_edges(
            selected
        )
        loop = self._selected_closed_loop(selected)
        if loop is None:
            self._restore_map_state(before)
            messagebox.showerror(
                "Make Sector", error_message, parent=self
            )
            return
        loop_vertices, loop_edges = loop
        points = [(vertex.x, vertex.y) for vertex in loop_vertices]
        area = _signed_area(points)
        if abs(area) < 1.0:
            self._restore_map_state(before)
            messagebox.showerror(
                "Make Sector", error_message, parent=self
            )
            return

        edge_info = []
        source_sector = None
        for index, line in enumerate(loop_edges):
            start = loop_vertices[index]
            end = loop_vertices[(index + 1) % len(loop_vertices)]
            interior_front = self._loop_interior_is_front(
                line, start, end, area
            )
            edge_info.append((line, interior_front))
            if source_sector is None:
                side = line.front if interior_front else line.back
                if side is not None and side.sector is not None:
                    source_sector = side.sector
        if source_sector is None:
            for line in loop_edges:
                for side in (line.front, line.back):
                    if side is not None and side.sector is not None:
                        source_sector = side.sector
                        break
                if source_sector is not None:
                    break
        if source_sector is None:
            line, interior_front = edge_info[0]
            start = loop_vertices[0]
            end = loop_vertices[1]
            point = self._interior_point_for_line(
                line, start, end, interior_front
            )
            if point is not None:
                source_sector = self.map.sector_at(point[0], point[1])

        if source_sector is not None:
            new_sector = self.map.new_sector(
                source_sector.floor_height,
                source_sector.ceiling_height,
                source_sector.floor_texture,
                source_sector.ceiling_texture,
                source_sector.light,
                source_sector.special,
                source_sector.tag,
            )
        else:
            new_sector = self.map.new_sector(
                0, 128, DEFAULT_FLOOR, DEFAULT_CEILING, 160, 0, 0
            )

        old_interior_sectors: Set[MapSector] = set()
        for line, interior_front in edge_info:
            had_any_side = line.front is not None or line.back is not None
            had_both_sides = (
                line.front is not None and line.back is not None
            )
            side = line.front if interior_front else line.back
            if side is not None:
                if side.sector is not None and side.sector is not new_sector:
                    old_interior_sectors.add(side.sector)
                set_sidedef_sector(self.map, side, new_sector)
            else:
                side = self.map.new_sidedef(
                    middle=DEFAULT_WALL if not had_any_side else "-",
                    sector=new_sector,
                )
                self.map.attach_side(
                    line, side, front=interior_front
                )
            has_any_side = line.front is not None or line.back is not None
            has_both_sides = (
                line.front is not None and line.back is not None
            )
            if (
                had_any_side != has_any_side
                or had_both_sides != has_both_sides
            ):
                apply_sidedef_flags(line)
            else:
                sync_two_sided_flag(line)
            ensure_front_sidedef(line)

        new_polygon = [(vertex.x, vertex.y) for vertex in loop_vertices]
        loop_edge_set = set(loop_edges)
        for side in list(self.map.sidedefs):
            if side.sector not in old_interior_sectors:
                continue
            line = side.line
            if line is None or line in loop_edge_set:
                continue
            if line not in self.map.linedefs:
                continue
            midpoint_x = (line.v1.x + line.v2.x) * 0.5
            midpoint_y = (line.v1.y + line.v2.y) * 0.5
            if not point_in_polygon(midpoint_x, midpoint_y, new_polygon):
                continue
            set_sidedef_sector(self.map, side, new_sector)
            sync_two_sided_flag(line)
            if line not in new_sector.lines:
                new_sector.lines.append(line)

        def enclosed_survivor(sector: MapSector) -> bool:
            for other in self.map.sectors:
                if other is sector or other is new_sector:
                    continue
                if not other.sides:
                    continue
                for loop in self.map.sector_polygons(other):
                    if not loop:
                        continue
                    x = sum(point[0] for point in loop) / len(loop)
                    y = sum(point[1] for point in loop) / len(loop)
                    if point_in_polygon(x, y, new_polygon):
                        return True
            return False

        for line in merged_lines:
            if line not in self.map.linedefs:
                continue
            if line.front is not None:
                line.front.middle = "-"
            if line.back is not None:
                line.back.middle = "-"

        for sector in old_interior_sectors:
            if sector not in self.map.sectors:
                continue
            if any(
                side.sector is sector for side in self.map.sidedefs
            ):
                continue
            if enclosed_survivor(sector):
                continue
            sector.sides.clear()
            sector.lines.clear()
            self.map.sectors.remove(sector)

        self.node_data_stale = True
        boundary_lines = [
            line for line in loop_edges if line in self.map.linedefs
        ]
        self.selected = set(boundary_lines)
        self.selection_order = list(boundary_lines)
        self._after_edit("Make sector from selected lines", before)
        self._populate_properties()
        self.editor.set_status(
            f"Created a sector from {len(loop_edges)} linedefs"
        )

    def cleanup_loose_geometry(self) -> None:
        before = self.map.to_state()
        stats = cleanup_map_geometry(self.map)
        self.node_data_stale = True
        self.selected = {
            item for item in self.selected if self._element_in_map(item)
        }
        self.selection_order = [
            item for item in self.selection_order if item in self.selected
        ]
        if self.highlight is not None and not self._element_in_map(self.highlight):
            self.highlight = None
        changed = any(stats.values())
        if changed:
            self._after_edit("Cleanup loose geometry", before)
        else:
            self._invalidate()
            self._render()
        self._populate_properties()
        self.editor.set_status(
            "Cleanup complete: "
            f"{stats['vertices_removed']} vertices, "
            f"{stats['linedefs_removed']} linedefs and "
            f"{stats['sidedefs_removed']} sidedefs removed; "
            f"{stats['references_repaired']} references repaired"
        )

    def _element_in_map(self, element) -> bool:
        if isinstance(element, MapVertex):
            return element in self.map.vertices
        if isinstance(element, MapLinedef):
            return element in self.map.linedefs
        if isinstance(element, MapSidedef):
            return element in self.map.sidedefs
        if isinstance(element, MapSector):
            return element in self.map.sectors
        if isinstance(element, MapThing):
            return element in self.map.things
        return False

    def show_repair_sectors(self) -> None:
        sectors = list(self.map.sectors)
        if not sectors:
            messagebox.showinfo(
                "Repair Sectors", "This map has no sectors to repair.",
                parent=self,
            )
            return
        dialog = tk.Toplevel(self)
        dialog.title("Repair Sectors")
        dialog.transient(self)
        frame = ttk.Frame(dialog, padding=10)
        frame.pack(fill=tk.BOTH, expand=True)
        ttk.Label(
            frame,
            text=(
                "Select the sectors to repair. Fully enclosed child sectors "
                "are re-sectored together with the outermost selected sector."
            ),
            wraplength=360,
            justify=tk.LEFT,
        ).pack(anchor=tk.W, pady=(0, 6))
        listing = tk.Listbox(
            frame, selectmode=tk.EXTENDED, exportselection=False, height=12,
            width=46,
        )
        listing.pack(fill=tk.BOTH, expand=True)
        for sector in sectors:
            polygons = self.map.sector_polygons(sector)
            listing.insert(
                tk.END,
                f"Sector {sector.id}  tag {sector.tag}  "
                f"({len(polygons)} loop{'s' if len(polygons) != 1 else ''})",
            )
            if sector in self.selected:
                listing.selection_set(tk.END)
        if not listing.curselection():
            for index in range(len(sectors)):
                listing.selection_set(index)

        def accept() -> None:
            chosen = [sectors[index] for index in listing.curselection()]
            if not chosen:
                messagebox.showerror(
                    "Repair Sectors", "Select at least one sector.",
                    parent=dialog,
                )
                return
            before = self.map.to_state()
            repaired = repair_nested_sectors(self.map, chosen)
            self.node_data_stale = True
            if repaired:
                self._after_edit(
                    f"Repair sectors ({repaired} linedefs repaired)", before
                )
            self._populate_properties()
            self._render()
            self.editor.set_status(
                f"Repair sectors complete: {repaired} linedefs repaired"
            )
            dialog.destroy()

        buttons = ttk.Frame(frame)
        buttons.pack(fill=tk.X, pady=(8, 0))
        ttk.Button(buttons, text="Repair", command=accept).pack(
            side=tk.RIGHT, padx=2
        )
        ttk.Button(buttons, text="Cancel", command=dialog.destroy).pack(
            side=tk.RIGHT, padx=2
        )
        dialog.bind("<Escape>", lambda _event: dialog.destroy())
        dialog.bind("<Return>", lambda _event: accept())

    def _merge_selected_coincident_vertices(
        self, selected: Set[MapLinedef]
    ) -> None:
        endpoint_coords = {
            (vertex.x, vertex.y)
            for line in selected
            for vertex in (line.v1, line.v2)
        }
        groups: Dict[Tuple[int, int], List[MapVertex]] = {}
        for vertex in self.map.vertices:
            coords = (vertex.x, vertex.y)
            if coords in endpoint_coords:
                groups.setdefault(coords, []).append(vertex)
        for vertices in groups.values():
            if len(vertices) <= 1:
                continue
            keep = min(vertices, key=lambda vertex: vertex.id)
            for other in sorted(vertices, key=lambda vertex: vertex.id):
                if other is keep or other not in self.map.vertices:
                    continue
                merge_vertices(self.map, keep, other)

    def _merge_selected_coincident_edges(
        self, selected: Set[MapLinedef]
    ) -> Tuple[Set[MapLinedef], Set[MapLinedef]]:
        groups: Dict[frozenset, List[MapLinedef]] = {}
        for line in self.map.linedefs:
            key = frozenset((line.v1, line.v2))
            groups.setdefault(key, []).append(line)
        merged_targets: Set[MapLinedef] = set()
        for lines in groups.values():
            if len(lines) <= 1:
                continue
            if not any(line in selected for line in lines):
                continue
            target = min(lines, key=lambda line: line.id)
            for duplicate in sorted(lines, key=lambda line: line.id):
                if duplicate is target:
                    continue
                if duplicate not in self.map.linedefs:
                    continue
                self._merge_coincident_edge(target, duplicate)
                selected.discard(duplicate)
                selected.add(target)
                merged_targets.add(target)
        return {
            line for line in selected if line in self.map.linedefs
        }, merged_targets

    def _merge_coincident_edge(
        self, target: MapLinedef, duplicate: MapLinedef
    ) -> None:
        same_direction = (
            target.v1 is duplicate.v1 and target.v2 is duplicate.v2
        )
        had_any_side = target.front is not None or target.back is not None
        had_both_sides = (
            target.front is not None and target.back is not None
        )
        for side, target_is_front in (
            (duplicate.front, same_direction),
            (duplicate.back, not same_direction),
        ):
            if side is None:
                continue
            existing = target.front if target_is_front else target.back
            if existing is not None:
                remove_sidedef(self.map, side)
                continue
            if target_is_front:
                target.front = side
            else:
                target.back = side
            side.line = target
            if (
                side.sector is not None
                and target not in side.sector.lines
            ):
                side.sector.lines.append(target)
            if target_is_front:
                if duplicate.front is side:
                    duplicate.front = None
            else:
                if duplicate.back is side:
                    duplicate.back = None
        self.map.remove_linedef(duplicate)
        if target.front is not None and target.back is not None:
            target.front.middle = "-"
            target.back.middle = "-"
        has_any_side = target.front is not None or target.back is not None
        has_both_sides = (
            target.front is not None and target.back is not None
        )
        if (
            had_any_side != has_any_side
            or had_both_sides != has_both_sides
        ):
            apply_sidedef_flags(target)
        else:
            sync_two_sided_flag(target)
        ensure_front_sidedef(target)

    def _selected_closed_loop(
        self, selected: Set[MapLinedef]
    ) -> Optional[Tuple[List[MapVertex], List[MapLinedef]]]:
        if len(selected) < 3:
            return None
        adjacency: Dict[MapVertex, List[MapLinedef]] = {}
        for line in selected:
            adjacency.setdefault(line.v1, []).append(line)
            adjacency.setdefault(line.v2, []).append(line)
        if any(len(lines) != 2 for lines in adjacency.values()):
            return None
        if len(adjacency) != len(selected):
            return None
        start = next(iter(adjacency))
        current = start
        previous_line: Optional[MapLinedef] = None
        loop_vertices: List[MapVertex] = []
        loop_edges: List[MapLinedef] = []
        for _index in range(len(selected) + 1):
            loop_vertices.append(current)
            options = adjacency.get(current, [])
            if len(options) != 2:
                return None
            line = (
                options[0] if options[0] is not previous_line else options[1]
            )
            if line is previous_line:
                return None
            loop_edges.append(line)
            next_vertex = (
                line.v2 if line.v1 is current else line.v1
            )
            previous_line = line
            current = next_vertex
            if current is start:
                break
        if current is not start or len(loop_edges) != len(selected):
            return None
        return loop_vertices, loop_edges

    @staticmethod
    def _loop_interior_is_front(
        line: MapLinedef,
        start: MapVertex,
        end: MapVertex,
        area: float,
    ) -> bool:
        same_direction = line.v1 is start and line.v2 is end
        if area > 0.0:
            return not same_direction
        return same_direction

    @staticmethod
    def _interior_point_for_line(
        line: MapLinedef,
        start: MapVertex,
        end: MapVertex,
        interior_front: bool,
    ) -> Optional[Tuple[float, float]]:
        dx = line.v2.x - line.v1.x
        dy = line.v2.y - line.v1.y
        length = math.hypot(dx, dy)
        if length <= 0.0:
            return None
        if interior_front:
            nx, ny = dy / length, -dx / length
        else:
            nx, ny = -dy / length, dx / length
        return (
            (start.x + end.x) / 2.0 + nx * 2.0,
            (start.y + end.y) / 2.0 + ny * 2.0,
        )

    def toggle_shape_radial(self) -> None:
        self.shape_radial = not self.shape_radial
        self.editor.prefs.set("map_shape_radial", self.shape_radial)
        self.editor.set_status(
            f"Radial shape drawing is {'ON' if self.shape_radial else 'OFF'}"
        )

    def toggle_place_things_at_vertices(self) -> None:
        self.place_things_at_vertices = not self.place_things_at_vertices
        self.editor.prefs.set(
            "map_place_things_at_vertices", self.place_things_at_vertices
        )
        self.editor.set_status(
            f"Place things at shape vertices is "
            f"{'ON' if self.place_things_at_vertices else 'OFF'}"
        )

    def toggle_continuous_drawing(self) -> None:
        self.continuous_drawing = not self.continuous_drawing
        self.editor.prefs.set("map_continuous_drawing", self.continuous_drawing)
        self.editor.set_status(
            f"Continuous drawing is {'ON' if self.continuous_drawing else 'OFF'}"
        )

    def toggle_auto_close_drawing(self) -> None:
        self.auto_close_drawing = not self.auto_close_drawing
        self.editor.prefs.set("map_auto_close_drawing", self.auto_close_drawing)
        self.editor.set_status(
            f"Auto-close drawing is {'ON' if self.auto_close_drawing else 'OFF'}"
        )

    def _drawing_can_autoclose(self) -> bool:
        if len(self.draw_points) < 3:
            return False
        first = (self.draw_points[0][0], self.draw_points[0][1])
        last = (self.draw_points[-1][0], self.draw_points[-1][1])
        start = vertex_at(self.map, *first)
        end = vertex_at(self.map, *last)
        if start is None or end is None or start is end:
            return False
        seen = {start}
        pending = [start]
        while pending:
            vertex = pending.pop()
            for line in vertex.lines:
                other = line.v2 if line.v1 is vertex else line.v1
                if other is end:
                    return True
                if other not in seen:
                    seen.add(other)
                    pending.append(other)
        return False

    def begin_draw_grid(self) -> None:
        self._start_draw(*self._last_world, "grid")
        self.editor.set_status(
            "Draw Grid: click the opposite corner. Ctrl+wheel horizontal "
            "slices, Shift+wheel vertical slices."
        )

    def flip_sector_lines(self) -> None:
        sectors = self._targets(MapSector)
        lines: Set[MapLinedef] = set()
        for sector in sectors:
            for line in sector.lines:
                lines.add(line)
        lines = {
            line for line in lines if line.front is None or line.back is not None
        }
        if not lines:
            return
        before = self.map.to_state()
        for line in lines:
            line.v1, line.v2 = line.v2, line.v1
            line.front, line.back = line.back, line.front
        self.node_data_stale = True
        self._after_edit("Flip sector linedefs", before)
        self._render()

    def join_sectors(self) -> None:
        sectors = [
            item
            for item in self._ordered_selection(MapSector)
            if item in self.map.sectors
        ]
        if len(sectors) < 2:
            return
        before = self.map.to_state()
        base = sectors[0]
        for other in sectors[1:]:
            self._join_sector_objects(base, other)
        self.selected = {item for item in self.selected if isinstance(item, MapSector)}
        self.selected.add(base)
        self.node_data_stale = True
        self._after_edit("Join sectors", before)
        self._populate_properties()

    def merge_sectors(self) -> None:
        sectors = [
            item
            for item in self._ordered_selection(MapSector)
            if item in self.map.sectors
        ]
        if len(sectors) < 2:
            return
        before = self.map.to_state()
        selected_sectors = set(sectors)
        for line in list(self.map.linedefs):
            front = line.front.sector if line.front is not None else None
            back = line.back.sector if line.back is not None else None
            if front in selected_sectors and back in selected_sectors and front is not back:
                self.map.remove_linedef(line)
        base = sectors[0]
        for other in sectors[1:]:
            if other in self.map.sectors:
                self._join_sector_objects(base, other)
        self.selected = {base}
        self.selection_order = [base]
        self.node_data_stale = True
        self._after_edit("Merge sectors", before)
        self._populate_properties()

    def change_sector_heights(
        self, floor_delta: int = 0, ceiling_delta: int = 0
    ) -> None:
        sectors = self._targets(MapSector)
        if not sectors:
            return
        before = self.map.to_state()
        for sector in sectors:
            if floor_delta:
                sector.floor_height = max(-32768, min(32767, sector.floor_height + floor_delta))
            if ceiling_delta:
                sector.ceiling_height = max(-32768, min(32767, sector.ceiling_height + ceiling_delta))
            if sector.ceiling_height < sector.floor_height:
                if floor_delta:
                    sector.floor_height = sector.ceiling_height
                else:
                    sector.ceiling_height = sector.floor_height
        self.node_data_stale = True
        self._after_edit("Change sector heights", before)
        self._populate_properties()

    def change_sector_brightness(self, up: bool) -> None:
        sectors = self._targets(MapSector)
        if not sectors:
            return
        before = self.map.to_state()
        levels = [0, 8, 16, 24, 32, 40, 48, 56, 64, 72, 80, 88, 96, 104, 112,
                  120, 128, 136, 144, 152, 160, 168, 176, 184, 192, 200, 208,
                  216, 224, 232, 240, 248, 255]
        for sector in sectors:
            if up:
                candidates = [value for value in levels if value > sector.light]
                sector.light = candidates[0] if candidates else 255
            else:
                candidates = [value for value in levels if value < sector.light]
                sector.light = candidates[-1] if candidates else 0
        self._after_edit("Change sector brightness", before)
        self._populate_properties()

    def point_things_at_cursor(self, away: bool = False) -> None:
        things = self._targets(MapThing)
        if not things:
            return
        x, y = self._last_world
        before = self.map.to_state()
        for thing in things:
            if thing.x == x and thing.y == y:
                continue
            angle = math.degrees(math.atan2(y - thing.y, x - thing.x))
            if away:
                angle += 180.0
            thing.angle = int(round(angle)) % 360
        self._after_edit("Point thing(s) at cursor", before)
        self._populate_properties()

    def align_things_to_lines(self) -> None:
        things = self._targets(MapThing)
        if not things or not self.map.linedefs:
            return
        before = self.map.to_state()
        for thing in things:
            best_line = None
            best_distance = float("inf")
            best_point = (thing.x, thing.y)
            for line in self.map.linedefs:
                x1, y1 = line.v1.x, line.v1.y
                x2, y2 = line.v2.x, line.v2.y
                dx = x2 - x1
                dy = y2 - y1
                length_sq = dx * dx + dy * dy
                if length_sq <= 0:
                    continue
                t = ((thing.x - x1) * dx + (thing.y - y1) * dy) / length_sq
                t = max(0.0, min(1.0, t))
                px = x1 + t * dx
                py = y1 + t * dy
                distance = math.hypot(px - thing.x, py - thing.y)
                if distance < best_distance:
                    best_distance = distance
                    best_line = line
                    best_point = (px, py)
            if best_line is not None:
                thing.x = int(round(best_point[0]))
                thing.y = int(round(best_point[1]))
        self._after_edit("Align things to linedefs", before)
        self._populate_properties()

    def rotate_things(self, clockwise: bool = True) -> None:
        things = self._targets(MapThing)
        if not things:
            return
        before = self.map.to_state()
        step = 45 if self._thing_rotation_is_doom() else 5
        for thing in things:
            thing.angle = (thing.angle + (step if clockwise else -step)) % 360
        self._after_edit("Rotate thing(s)", before)
        self._populate_properties()

    def _thing_rotation_is_doom(self) -> bool:
        return True

    def _brightness_gradient(self) -> None:
        if self.mode != "sectors":
            return
        sectors = self._ordered_selection(MapSector)
        if len(sectors) < 3:
            self.editor.set_status("Select at least 3 sectors for a gradient")
            return
        before = self.map.to_state()
        first = sectors[0].light
        last = sectors[-1].light
        for index, sector in enumerate(sectors):
            if index == 0 or index == len(sectors) - 1:
                continue
            t = index / (len(sectors) - 1)
            sector.light = int(round(first + (last - first) * t))
        self._after_edit("Brightness gradient", before)
        self._populate_properties()

    def _height_gradient(self, kind: str) -> None:
        if self.mode != "sectors":
            return
        sectors = self._ordered_selection(MapSector)
        if len(sectors) < 3:
            self.editor.set_status("Select at least 3 sectors for a gradient")
            return
        before = self.map.to_state()
        if kind == "floor":
            first = sectors[0].floor_height
            last = sectors[-1].floor_height
            for index, sector in enumerate(sectors):
                if index == 0 or index == len(sectors) - 1:
                    continue
                t = index / (len(sectors) - 1)
                sector.floor_height = int(round(first + (last - first) * t))
        else:
            first = sectors[0].ceiling_height
            last = sectors[-1].ceiling_height
            for index, sector in enumerate(sectors):
                if index == 0 or index == len(sectors) - 1:
                    continue
                t = index / (len(sectors) - 1)
                sector.ceiling_height = int(round(first + (last - first) * t))
        self.node_data_stale = True
        self._after_edit(f"{kind.title()} height gradient", before)
        self._populate_properties()

    def _remove_draw_point(self, first: bool = False) -> None:
        if not self.draw_points:
            return
        if first:
            self.draw_points.pop(0)
        else:
            self.draw_points.pop()
        self._render()

    def _start_draw(
        self, world_x: float, world_y: float, shape_mode: str = "lines"
    ) -> None:
        if self._space_down:
            return
        self.draw_mode = True
        self.shape_mode = shape_mode
        self.shape_anchor = None
        self.draw_var.set(True)
        self.draw_points.clear()
        self._draw_before = None
        self.selected.clear()
        self.selection_order.clear()
        self._populate_properties()
        self._handle_draw_click(world_x, world_y)
        self._render()

    def _start_draw_from_vertex(self, vertex: MapVertex) -> None:
        """Ctrl+RMB on a highlighted vertex: continue drawing from it."""
        if self._space_down:
            return
        self.draw_mode = True
        self.shape_mode = "lines"
        self.shape_anchor = None
        self.draw_var.set(True)
        self.draw_points = [(vertex.x, vertex.y, vertex)]
        self._draw_before = self.map.to_state()
        self.selected.clear()
        self.selection_order.clear()
        self._populate_properties()
        self.editor.set_status(
            f"Drawing from vertex ({vertex.x}, {vertex.y}): click to add "
            "points, Enter to finish, Esc to cancel"
        )
        self._render()


    # -------------------------------------------------------------------- draw

    def _toggle_draw(self) -> None:
        if self.draw_var.get():
            self._start_draw(*self._last_world)
        else:
            self._cancel_draw()
            self.draw_mode = False
            self.draw_var.set(False)

    def _rectangle_points(
        self, anchor: Tuple[int, int], end: Tuple[int, int]
    ) -> List[Tuple[int, int]]:
        ax, ay = anchor
        bx, by = end
        if self.shape_radial:
            dx = abs(bx - ax)
            dy = abs(by - ay)
            x0, x1 = ax - dx, ax + dx
            y0, y1 = ay - dy, ay + dy
        else:
            if ax == bx or ay == by:
                return [(ax, ay), (bx, by)]
            x0, x1 = sorted((ax, bx))
            y0, y1 = sorted((ay, by))
        if self.shape_bevel == 0:
            return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
        radius = abs(self.shape_bevel) * self.grid_size
        radius = min(radius, abs(x1 - x0) / 2.0, abs(y1 - y0) / 2.0)
        if radius <= 0.5:
            return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
        steps = max(1, min(32, int(self.shape_subdiv)))
        points: List[Tuple[int, int]] = []

        def arc(cx: float, cy: float, start_deg: float, end_deg: float) -> None:
            for step in range(steps + 1):
                angle = math.radians(
                    start_deg + (end_deg - start_deg) * step / steps
                )
                points.append(
                    (
                        int(round(cx + math.cos(angle) * radius)),
                        int(round(cy + math.sin(angle) * radius)),
                    )
                )

        arc(x0 + radius, y0 + radius, 180, 270)
        arc(x1 - radius, y0 + radius, 270, 360)
        arc(x1 - radius, y1 - radius, 0, 90)
        arc(x0 + radius, y1 - radius, 90, 180)
        return points

    def _ellipse_points(
        self, anchor: Tuple[int, int], end: Tuple[int, int]
    ) -> List[Tuple[int, int]]:
        ax, ay = anchor
        bx, by = end
        if self.shape_radial:
            cx, cy = ax, ay
            rx = abs(bx - ax)
            ry = abs(by - ay)
        else:
            cx = (ax + bx) / 2.0
            cy = (ay + by) / 2.0
            rx = abs(bx - ax) / 2.0
            ry = abs(by - ay) / 2.0
        steps = max(12, min(256, int(self.shape_subdiv) * 4))
        start = math.radians(self.shape_angle)
        points: List[Tuple[int, int]] = []
        for index in range(steps):
            angle = start + (index / steps) * math.tau
            spike = 1.0
            if self.shape_bevel:
                spike = 1.0 + (self.shape_bevel / 100.0) * (1.0 if index % 2 else -1.0)
            points.append(
                (
                    int(round(cx + math.cos(angle) * rx * spike)),
                    int(round(cy + math.sin(angle) * ry * spike)),
                )
            )
        return points

    @staticmethod
    def _catmull_rom(
        points: Sequence[Tuple[int, int]], samples: int = 12
    ) -> List[Tuple[int, int]]:
        if len(points) < 2:
            return list(points)
        if len(points) == 2:
            return list(points)
        padded = [points[0]] + list(points) + [points[-1]]
        result: List[Tuple[int, int]] = []
        for index in range(1, len(padded) - 2):
            p0 = padded[index - 1]
            p1 = padded[index]
            p2 = padded[index + 1]
            p3 = padded[index + 2]
            for step in range(samples):
                t = step / samples
                t2 = t * t
                t3 = t2 * t
                x = 0.5 * (
                    (2 * p1[0])
                    + (-p0[0] + p2[0]) * t
                    + (2 * p0[0] - 5 * p1[0] + 4 * p2[0] - p3[0]) * t2
                    + (-p0[0] + 3 * p1[0] - 3 * p2[0] + p3[0]) * t3
                )
                y = 0.5 * (
                    (2 * p1[1])
                    + (-p0[1] + p2[1]) * t
                    + (2 * p0[1] - 5 * p1[1] + 4 * p2[1] - p3[1]) * t2
                    + (-p0[1] + 3 * p1[1] - 3 * p2[1] + p3[1]) * t3
                )
                result.append((int(round(x)), int(round(y))))
        result.append(tuple(points[-1]))
        return result

    def _handle_draw_click(
        self, world_x: float, world_y: float, mods: int = 0
    ) -> None:
        x, y, existing = self._snap_draw_point(world_x, world_y, mods)
        if self.shape_mode == "grid":
            if self.shape_anchor is None:
                self.shape_anchor = (x, y)
                self._draw_before = self.map.to_state()
                self.draw_points = [(x, y, None)]
                self._render()
                return
            anchor = self.shape_anchor
            if (x, y) == anchor:
                self._cancel_draw()
                return
            self._finish_grid(anchor, (x, y))
            return
        if self.shape_mode in ("rectangle", "ellipse"):
            if self.shape_anchor is None:
                self.shape_anchor = (x, y)
                self._draw_before = self.map.to_state()
                self.draw_points = [(x, y, None)]
                self._render()
                return
            anchor = self.shape_anchor
            if (x, y) == anchor:
                self._cancel_draw()
                return
            if self.shape_mode == "rectangle":
                points = self._rectangle_points(anchor, (x, y))
            else:
                points = self._ellipse_points(anchor, (x, y))
            self.shape_anchor = None
            if self.place_things_at_vertices:
                before = self._draw_before
                for px, py in points:
                    self.map.new_thing(px, py, 0, 1, 7)
                self.draw_points.clear()
                self.draw_mode = False
                self.draw_var.set(False)
                self._draw_before = None
                self.node_data_stale = True
                self._after_edit("Place things at shape vertices", before)
                self._populate_properties()
                return
            self.draw_points = [(px, py, None) for px, py in points]
            closed = len(points) >= 3
            self._finish_draw(closed=closed)
            return
        if self.draw_points:
            first_x, first_y, _ = self.draw_points[0]
            if (x, y) == (first_x, first_y) and len(self.draw_points) >= 2:
                if len(self.draw_points) >= 3:
                    self._finish_draw(closed=True)
                else:
                    self._cancel_draw()
                return
            last_x, last_y, _ = self.draw_points[-1]
            if last_x == x and last_y == y:
                return
        if not self.draw_points:
            self._draw_before = self.map.to_state()
        self.draw_points.append((x, y, existing))
        self._render()
        if (
            self.auto_close_drawing
            and self.shape_mode in ("lines", "curve")
            and self._drawing_can_autoclose()
        ):
            self._finish_draw(closed=True)

    def _create_vertex(self, x: int, y: int) -> MapVertex:
        for vertex in self.map.vertices:
            if vertex.x == x and vertex.y == y:
                return vertex
        return self.map.new_vertex(x, y)

    def _line_between_vertices(
        self, a: MapVertex, b: MapVertex
    ) -> Optional[MapLinedef]:
        for line in self.map.linedefs:
            if {line.v1, line.v2} == {a, b}:
                return line
        return None

    def _finish_grid(
        self, anchor: Tuple[int, int], end: Tuple[int, int]
    ) -> None:
        ax, ay = anchor
        bx, by = end
        if ax == bx or ay == by:
            self._cancel_draw()
            return
        x0, x1 = sorted((ax, bx))
        y0, y1 = sorted((ay, by))
        old_vertex_ids = {vertex.id for vertex in self.map.vertices}
        old_line_ids = {line.id for line in self.map.linedefs}
        self._draw_before = self.map.to_state()
        columns = max(1, int(self.grid_slices_h))
        rows = max(1, int(self.grid_slices_v))
        xs = [
            int(round(x0 + (x1 - x0) * index / columns))
            for index in range(columns + 1)
        ]
        ys = [
            int(round(y0 + (y1 - y0) * index / rows))
            for index in range(rows + 1)
        ]
        vertices = {}
        for ix, x in enumerate(xs):
            for iy, y in enumerate(ys):
                vertices[(ix, iy)] = self._create_vertex(x, y)
        horizontal: Dict[Tuple[int, int], MapLinedef] = {}
        vertical: Dict[Tuple[int, int], MapLinedef] = {}
        for iy in range(rows + 1):
            for ix in range(columns):
                horizontal[(ix, iy)] = self.map.new_linedef(
                    vertices[(ix, iy)], vertices[(ix + 1, iy)]
                )
        for ix in range(columns + 1):
            for iy in range(rows):
                vertical[(ix, iy)] = self.map.new_linedef(
                    vertices[(ix, iy)], vertices[(ix, iy + 1)]
                )
        created_sectors: Set[MapSector] = set()
        for ix in range(columns):
            for iy in range(rows):
                cx = (xs[ix] + xs[ix + 1]) / 2.0
                cy = (ys[iy] + ys[iy + 1]) / 2.0
                sector = self.map.new_sector(
                    0, 128, DEFAULT_FLOOR, DEFAULT_CEILING, 160, 0, 0
                )
                created_sectors.add(sector)
                edges = (
                    horizontal[(ix, iy)],
                    vertical[(ix + 1, iy)],
                    horizontal[(ix, iy + 1)],
                    vertical[(ix, iy)],
                )
                for line in edges:
                    cross = (line.v2.x - line.v1.x) * (cy - line.v1.y) - (
                        line.v2.y - line.v1.y
                    ) * (cx - line.v1.x)
                    front_faces_cell = cross < 0
                    if (line.front if front_faces_cell else line.back) is not None:
                        continue
                    side = self.map.new_sidedef(
                        middle=DEFAULT_WALL, sector=sector
                    )
                    if front_faces_cell:
                        line.front = side
                    else:
                        line.back = side
                    side.line = line
                    if line not in sector.lines:
                        sector.lines.append(line)
        for line in set(horizontal.values()) | set(vertical.values()):
            if line.front is not None and line.back is not None:
                line.front.middle = "-"
                line.back.middle = "-"
            ensure_front_sidedef(line)
            apply_sidedef_flags(line)
        self.draw_points.clear()
        self.shape_anchor = None
        self.draw_mode = False
        self.draw_var.set(False)
        self.node_data_stale = True
        created: Set[object] = set(created_sectors)
        created |= {
            vertex for vertex in self.map.vertices if vertex.id not in old_vertex_ids
        }
        created |= {
            line for line in self.map.linedefs if line.id not in old_line_ids
        }
        self.selected = created
        self.selection_order = list(created)
        before = self._draw_before
        self._draw_before = None
        self._after_edit("Grid draw", before)
        self._populate_properties()

    def _create_sector_for_loop(
        self, loop: List[MapVertex]
    ) -> Optional[MapSector]:
        points = [(vertex.x, vertex.y) for vertex in loop]
        if len(loop) < 3:
            return None
        if _signed_area(points) > 0:
            loop = list(reversed(loop))
        sector = self.map.new_sector(
            0, 128, DEFAULT_FLOOR, DEFAULT_CEILING, 160, 0, 0
        )
        for index, start in enumerate(loop):
            end = loop[(index + 1) % len(loop)]
            line = next(
                (
                    candidate
                    for candidate in self.map.linedefs
                    if candidate in start.lines
                    and candidate in end.lines
                    and {candidate.v1, candidate.v2} == {start, end}
                ),
                None,
            )
            if line is None:
                continue
            if line.front is not None and line.back is not None:
                continue
            if line.v1 is start and line.v2 is end:
                goes_front = line.front is None
            else:
                goes_front = line.back is None
            opposite = line.back if goes_front else line.front
            side = self.map.new_sidedef(
                middle="-" if opposite is not None else DEFAULT_WALL,
                sector=sector,
            )
            if goes_front:
                line.front = side
            else:
                line.back = side
            side.line = line
            self._clear_two_sided_middles(line)
            if line not in sector.lines:
                sector.lines.append(line)
            ensure_front_sidedef(line)
            apply_sidedef_flags(line)
        return sector

    def _finish_draw(self, closed: bool) -> None:
        description = {
            "rectangle": "Rectangle draw",
            "ellipse": "Ellipse draw",
            "curve": "Curve draw",
            "lines": "Line draw",
        }.get(self.shape_mode, "Draw geometry")
        if self.shape_mode == "curve" and len(self.draw_points) > 2:
            controls = [(x, y) for x, y, _existing in self.draw_points]
            sampled = self._catmull_rom(controls)
            if sampled and sampled[0] == sampled[-1]:
                sampled.pop()
                closed = True
            self.draw_points = [(x, y, None) for x, y in sampled]
        if len(self.draw_points) < 2:
            self._cancel_draw()
            self.draw_mode = False
            self.draw_var.set(False)
            return
        points = [(x, y) for x, y, _existing in self.draw_points]
        old_vertex_ids = {vertex.id for vertex in self.map.vertices}
        old_line_ids = {line.id for line in self.map.linedefs}
        old_sector_ids = {sector.id for sector in self.map.sectors}
        # If a drawn point lands on an existing line, split that line so the
        # new geometry shares its vertex (UDB's stitching behaviour).
        for x, y in points:
            split_all_linedefs_at_point(self.map, x, y, tolerance=0.6)
        new_lines: List[MapLinedef] = []
        wall_texture = DEFAULT_WALL
        if closed:
            if len(points) < 3:
                self._cancel_draw()
                self.draw_mode = False
                self.draw_var.set(False)
                return
            if _signed_area(points) > 0:
                points.reverse()
            centroid_x = sum(point[0] for point in points) / len(points)
            centroid_y = sum(point[1] for point in points) / len(points)
            enclosing = self.map.sector_at(centroid_x, centroid_y)
            inside_enclosing = (
                enclosing is not None
                and all(
                    self.map.sector_contains_point(enclosing, x, y)
                    for x, y in points
                )
            )
            vertices = [self._create_vertex(x, y) for x, y in points]
            if enclosing is not None:
                sector = self.map.new_sector(
                    enclosing.floor_height,
                    enclosing.ceiling_height,
                    enclosing.floor_texture,
                    enclosing.ceiling_texture,
                    enclosing.light,
                    enclosing.special,
                    enclosing.tag,
                )
                wall_texture = DEFAULT_WALL
                for neighbor_side in enclosing.sides:
                    if neighbor_side.middle not in ("", "-"):
                        wall_texture = neighbor_side.middle
                        break
            else:
                sector = self.map.new_sector(
                    0, 128, DEFAULT_FLOOR, DEFAULT_CEILING, 160, 0, 0
                )
                wall_texture = DEFAULT_WALL
            for index, vertex in enumerate(vertices):
                next_vertex = vertices[(index + 1) % len(vertices)]
                existing_line = self._line_between_vertices(vertex, next_vertex)
                if existing_line is not None:
                    interior_is_front = (
                        existing_line.v1 is vertex
                        and existing_line.v2 is next_vertex
                    )
                    if interior_is_front:
                        target_side = existing_line.front
                    else:
                        target_side = existing_line.back
                    if target_side is None:
                        opposite = (
                            existing_line.back
                            if interior_is_front
                            else existing_line.front
                        )
                        side = self.map.new_sidedef(
                            middle=(
                                "-" if opposite is not None else wall_texture
                            ),
                            sector=sector,
                        )
                        if interior_is_front:
                            existing_line.front = side
                        else:
                            existing_line.back = side
                        side.line = existing_line
                        self._clear_two_sided_middles(existing_line)
                        if existing_line not in sector.lines:
                            sector.lines.append(existing_line)
                        apply_sidedef_flags(existing_line)
                    continue
                side = self.map.new_sidedef(middle=wall_texture, sector=sector)
                midpoint_x = (vertex.x + next_vertex.x) / 2.0
                midpoint_y = (vertex.y + next_vertex.y) / 2.0
                back = None
                if (
                    enclosing is not None
                    and (
                        inside_enclosing
                        or self.map.sector_contains_point(
                            enclosing, midpoint_x, midpoint_y
                        )
                    )
                ):
                    back = self.map.new_sidedef(
                        middle=wall_texture, sector=enclosing
                    )
                line = self.map.new_linedef(
                    vertex, next_vertex, front=side, back=back
                )
                apply_sidedef_flags(line)
                new_lines.append(line)
        else:
            vertices = [self._create_vertex(x, y) for x, y in points]
            for index in range(len(vertices) - 1):
                if self._line_between_vertices(
                    vertices[index], vertices[index + 1]
                ) is not None:
                    continue
                new_lines.append(
                    self.map.new_linedef(vertices[index], vertices[index + 1])
                )
            for line in new_lines:
                midpoint_x = (line.v1.x + line.v2.x) / 2.0
                midpoint_y = (line.v1.y + line.v2.y) / 2.0
                enclosing_sector = self.map.sector_at(
                    midpoint_x, midpoint_y
                )
                if enclosing_sector is not None:
                    front = self.map.new_sidedef(
                        middle="-", sector=enclosing_sector
                    )
                    back = self.map.new_sidedef(
                        middle="-", sector=enclosing_sector
                    )
                    line.front = front
                    line.back = back
                    front.line = line
                    back.line = line
                    if line not in enclosing_sector.lines:
                        enclosing_sector.lines.append(line)
                apply_sidedef_flags(line)
        for line in new_lines:
            if line.front is not None and line.back is not None:
                line.front.middle = "-"
                line.back.middle = "-"
        clean_geometry(self.map)
        for line in self.map.linedefs:
            sync_two_sided_flag(line)
        created: Set[object] = {
            vertex
            for vertex in self.map.vertices
            if vertex.id not in old_vertex_ids
        }
        created |= {
            line for line in self.map.linedefs if line.id not in old_line_ids
        }
        created |= {
            sector
            for sector in self.map.sectors
            if sector.id not in old_sector_ids
        }
        before = self._draw_before
        self.draw_points.clear()
        self._draw_before = None
        self.draw_mode = False
        self.shape_anchor = None
        self.draw_var.set(False)
        self.selected = created
        self.selection_order = list(created)
        self.node_data_stale = True
        self._after_edit(description, before)
        self._populate_properties()
        if self.continuous_drawing and self.shape_mode == "lines":
            self.draw_mode = True
            self.draw_var.set(True)
            self._render()

    def _cancel_draw(self) -> None:
        self.draw_points.clear()
        self._draw_before = None
        self.draw_mode = False
        self.shape_anchor = None
        self.draw_var.set(False)
        self._render()

    def show_curve_linedefs(self) -> None:
        lines = list(self._targets(MapLinedef))
        if not lines:
            messagebox.showinfo(
                "Curve Linedefs",
                "Select or highlight one or more linedefs first.",
                parent=self,
            )
            return
        dialog = tk.Toplevel(self)
        dialog.title("Curve Linedefs")
        dialog.transient(self)
        frame = ttk.Frame(dialog, padding=10)
        frame.pack(fill=tk.BOTH, expand=True)
        frame.columnconfigure(1, weight=1)
        count_var = tk.StringVar(value="8")
        distance_var = tk.StringVar(value="32")
        ttk.Label(frame, text="Vertices:").grid(row=0, column=0, sticky="w", pady=2)
        ttk.Entry(frame, textvariable=count_var).grid(
            row=0, column=1, sticky="ew", pady=2
        )
        ttk.Label(frame, text="Distance:").grid(row=1, column=0, sticky="w", pady=2)
        ttk.Entry(frame, textvariable=distance_var).grid(
            row=1, column=1, sticky="ew", pady=2
        )

        def accept() -> None:
            try:
                count = max(1, min(64, int(count_var.get())))
                distance = float(distance_var.get())
            except ValueError:
                messagebox.showerror(
                    "Curve Linedefs",
                    "Vertices must be an integer and distance a number.",
                    parent=dialog,
                )
                return
            before = self.map.to_state()
            for line in lines:
                if line not in self.map.linedefs:
                    continue
                x1, y1 = line.v1.x, line.v1.y
                x2, y2 = line.v2.x, line.v2.y
                dx = x2 - x1
                dy = y2 - y1
                length = math.hypot(dx, dy)
                if length <= 0:
                    continue
                nx = dy / length
                ny = -dx / length
                cx = (x1 + x2) / 2 + nx * distance
                cy = (y1 + y2) / 2 + ny * distance
                points = []
                for index in range(count + 1):
                    t = index / count
                    # Quadratic Bezier from v1 through the midpoint control
                    # point to v2.
                    bx = (1 - t) ** 2 * x1 + 2 * (1 - t) * t * cx + t * t * x2
                    by = (1 - t) ** 2 * y1 + 2 * (1 - t) * t * cy + t * t * y2
                    points.append((int(round(bx)), int(round(by))))
                front = line.front
                back = line.back
                flags, special, tag = line.flags, line.special, line.tag
                v1 = line.v1
                v2 = line.v2
                mapset = self.map
                mapset.remove_linedef(line)
                vertices = [v1]
                for index in range(1, count):
                    vertices.append(mapset.new_vertex(*points[index]))
                vertices.append(v2)
                cumulative = 0.0
                for index in range(count):
                    a = vertices[index]
                    b = vertices[index + 1]
                    segment_length = math.hypot(b.x - a.x, b.y - a.y)
                    new_front = None
                    new_back = None
                    if front is not None:
                        new_front = mapset.new_sidedef(
                            front.offset_x + int(round(cumulative)),
                            front.offset_y,
                            front.upper,
                            front.lower,
                            front.middle,
                            front.sector,
                        )
                    if back is not None:
                        new_back = mapset.new_sidedef(
                            back.offset_x,
                            back.offset_y,
                            back.upper,
                            back.lower,
                            back.middle,
                            back.sector,
                        )
                    segment = mapset.new_linedef(
                        a, b, flags, special, tag, new_front, new_back
                    )
                    sync_two_sided_flag(segment)
                    cumulative += segment_length
            self.node_data_stale = True
            self._after_edit("Curve linedefs", before)
            self._populate_properties()
            dialog.destroy()

        buttons = ttk.Frame(frame)
        buttons.grid(row=2, column=0, columnspan=2, pady=(10, 0), sticky="e")
        ttk.Button(buttons, text="OK", command=accept).pack(side=tk.RIGHT, padx=2)
        ttk.Button(buttons, text="Cancel", command=dialog.destroy).pack(
            side=tk.RIGHT, padx=2
        )
        dialog.bind("<Escape>", lambda _event: dialog.destroy())
        dialog.bind("<Return>", lambda _event: accept())

    def show_make_door(self) -> None:
        sectors = list(self._targets(MapSector))
        if not sectors:
            messagebox.showinfo(
                "Make Door",
                "Select or highlight one or more sectors first.",
                parent=self,
            )
            return
        used_tags = {sector.tag for sector in self.map.sectors if sector.tag}
        next_tag = 1
        while next_tag in used_tags:
            next_tag += 1
        dialog = tk.Toplevel(self)
        dialog.title("Make Door")
        dialog.transient(self)
        frame = ttk.Frame(dialog, padding=10)
        frame.pack(fill=tk.BOTH, expand=True)
        frame.columnconfigure(1, weight=1)
        tag_var = tk.StringVar(value=str(next_tag))
        action_var = tk.StringVar(value="1")
        door_var = tk.StringVar(value="BIGDOOR1")
        track_var = tk.StringVar(value="DOORTRAK")
        rows = [
            ("Sector tag:", tag_var),
            ("Door action:", action_var),
            ("Door texture:", door_var),
            ("Track texture:", track_var),
        ]
        for row, (label, variable) in enumerate(rows):
            ttk.Label(frame, text=label).grid(row=row, column=0, sticky="w", pady=2)
            ttk.Entry(frame, textvariable=variable).grid(
                row=row, column=1, sticky="ew", pady=2
            )

        def accept() -> None:
            try:
                tag = int(tag_var.get(), 0)
                action = int(action_var.get(), 0)
            except ValueError:
                messagebox.showerror(
                    "Make Door", "Tag and action must be integers.", parent=dialog
                )
                return
            door_texture = texture_name(door_var.get().strip() or "-")
            track_texture = texture_name(track_var.get().strip() or "-")
            before = self.map.to_state()
            selected = set(sectors)
            for sector in sectors:
                sector.tag = tag
                sector.ceiling_height = sector.floor_height
                for line in sector.lines:
                    both_selected = (
                        line.front is not None
                        and line.front.sector in selected
                        and line.back is not None
                        and line.back.sector in selected
                    )
                    if both_selected:
                        continue
                    line.special = action
                    line.tag = tag
                    for side in (line.front, line.back):
                        if side is None:
                            continue
                        if side.upper in ("", "-"):
                            side.upper = track_texture
                        if side.middle in ("", "-"):
                            side.middle = door_texture
            self.node_data_stale = True
            self._after_edit("Make door", before)
            self._populate_properties()
            self.editor.set_status(
                f"Created door in {len(sectors)} sector(s), tag {tag}"
            )
            dialog.destroy()

        buttons = ttk.Frame(frame)
        buttons.grid(row=len(rows), column=0, columnspan=2, pady=(10, 0), sticky="e")
        ttk.Button(buttons, text="OK", command=accept).pack(side=tk.RIGHT, padx=2)
        ttk.Button(buttons, text="Cancel", command=dialog.destroy).pack(
            side=tk.RIGHT, padx=2
        )
        dialog.bind("<Escape>", lambda _event: dialog.destroy())
        dialog.bind("<Return>", lambda _event: accept())

    def show_find_replace(self) -> None:
        dialog = tk.Toplevel(self)
        dialog.title("Find and Replace")
        dialog.transient(self)
        dialog.geometry("380x220")
        frame = ttk.Frame(dialog, padding=10)
        frame.pack(fill=tk.BOTH, expand=True)
        frame.columnconfigure(1, weight=1)

        ttk.Label(frame, text="Element type:").grid(row=0, column=0, sticky="w")
        element_var = tk.StringVar(value="Things")
        element_combo = ttk.Combobox(
            frame,
            textvariable=element_var,
            values=["Things", "Linedefs", "Sectors", "Vertices"],
            state="readonly",
        )
        element_combo.grid(row=0, column=1, sticky="ew", pady=2)

        ttk.Label(frame, text="Property:").grid(row=1, column=0, sticky="w")
        property_var = tk.StringVar(value="type")
        property_combo = ttk.Combobox(frame, textvariable=property_var, state="readonly")
        property_combo.grid(row=1, column=1, sticky="ew", pady=2)

        ttk.Label(frame, text="Find value:").grid(row=2, column=0, sticky="w")
        find_var = tk.StringVar()
        ttk.Entry(frame, textvariable=find_var).grid(
            row=2, column=1, sticky="ew", pady=2
        )

        ttk.Label(frame, text="Replace with:").grid(row=3, column=0, sticky="w")
        replace_var = tk.StringVar()
        ttk.Entry(frame, textvariable=replace_var).grid(
            row=3, column=1, sticky="ew", pady=2
        )

        elements = {
            "Things": (self.map.things, "things", MapThing, ["type", "angle", "flags"]),
            "Linedefs": (
                self.map.linedefs,
                "lines",
                MapLinedef,
                ["special", "tag", "flags"],
            ),
            "Sectors": (
                self.map.sectors,
                "sectors",
                MapSector,
                ["tag", "special", "light", "floor_height", "ceiling_height"],
            ),
            "Vertices": (
                self.map.vertices,
                "vertices",
                MapVertex,
                ["x", "y"],
            ),
        }

        def update_properties(_event=None) -> None:
            properties = elements[element_var.get()][3]
            property_combo.configure(values=properties)
            if property_var.get() not in properties:
                property_var.set(properties[0])

        element_combo.bind("<<ComboboxSelected>>", update_properties)
        update_properties()

        def matches(close: bool = False) -> List[object]:
            collection, _mode, _cls, _props = elements[element_var.get()]
            try:
                value = int(find_var.get(), 0)
            except ValueError:
                self.editor.set_status("Find value must be an integer")
                return []
            prop = property_var.get()
            return [item for item in collection if int(getattr(item, prop)) == value]

        def do_find() -> None:
            results = matches()
            _collection, mode, cls, _props = elements[element_var.get()]
            self._select_mode(mode)
            self.selected = set(results)
            self.selection_order = list(results)
            self._populate_properties()
            self._render()
            self.editor.set_status(f"Found {len(results)} {element_var.get().lower()}")

        def do_replace() -> None:
            results = matches()
            if not results:
                return
            try:
                value = int(replace_var.get(), 0)
            except ValueError:
                self.editor.set_status("Replace value must be an integer")
                return
            prop = property_var.get()
            before = self.map.to_state()
            for item in results:
                setattr(item, prop, value)
            self.node_data_stale = True
            self._after_edit("Find and replace", before)
            self._populate_properties()
            self.editor.set_status(f"Replaced {len(results)} values")

        buttons = ttk.Frame(frame)
        buttons.grid(row=4, column=0, columnspan=2, pady=(12, 0), sticky="e")
        ttk.Button(buttons, text="Find", command=do_find).pack(side=tk.RIGHT, padx=2)
        ttk.Button(buttons, text="Replace", command=do_replace).pack(
            side=tk.RIGHT, padx=2
        )
        ttk.Button(buttons, text="Close", command=dialog.destroy).pack(
            side=tk.RIGHT, padx=2
        )
        dialog.bind("<Escape>", lambda _event: dialog.destroy())

    def show_center_on_coordinates(self) -> None:
        text = simpledialog.askstring(
            "Go To Coordinates",
            "Enter X,Y map coordinates:",
            parent=self,
        )
        if not text:
            return
        try:
            parts = text.replace(";", ",").replace(" ", ",").split(",")
            values = [part for part in parts if part.strip()]
            x = float(values[0])
            y = float(values[1])
        except (ValueError, IndexError):
            messagebox.showerror(
                "Go To Coordinates", "Enter two numbers separated by a comma.",
                parent=self,
            )
            return
        self.center_x = x
        self.center_y = y
        self._last_world = (x, y)
        self._update_highlight(x, y)
        self._render()

    def test_map_from_position(
        self, x: float, y: float, angle: Optional[int] = None
    ) -> None:
        group = self._find_group()
        if group is None:
            return
        starts = [thing for thing in self.map.things if thing.type == 1]
        if not starts:
            messagebox.showwarning(
                "Test From Here",
                "Cannot test from this position: no Player 1 start found.",
                parent=self,
            )
            return
        sector = self.map.sector_at(x, y)
        if sector is None:
            messagebox.showwarning(
                "Test From Here",
                "Cannot test from this position: cursor is not inside a sector.",
                parent=self,
            )
            return
        if sector.ceiling_height - sector.floor_height < 41:
            messagebox.showwarning(
                "Test From Here",
                "Cannot test from this position: sector is too low.",
                parent=self,
            )
            return
        start = starts[0]
        old_position = (start.x, start.y, start.angle)
        start.x = int(round(x))
        start.y = int(round(y))
        if angle is not None:
            start.angle = int(round(angle)) % 360
        try:
            try:
                element_lumps = write_doom_map(self.map)
            except MapFormatError as exc:
                messagebox.showerror("Test From Here", str(exc), parent=self)
                return
            fd, temporary = tempfile.mkstemp(
                prefix=f"{self.marker_name}-test-", suffix=".wad"
            )
            os.close(fd)
            temp_wad = WadFile(
                path=Path(temporary),
                kind=PWAD,
                lumps=[lump.clone() for lump in self.wad_tab.wad.lumps],
            )
            temp_group = next(
                (
                    candidate
                    for candidate in temp_wad.map_groups()
                    if candidate.marker_name.upper()
                    == self.marker_name.upper()
                ),
                None,
            )
            if temp_group is not None:
                replace_map_group(
                    temp_wad,
                    temp_group,
                    element_lumps,
                    marker_name=self.marker_name,
                    description="Test map",
                )
            else:
                node_lumps = [
                    Lump.create(name, data)
                    for name, data in self._existing_node_lumps(group).items()
                ]
                temp_wad.lumps.extend(
                    create_map_group_lumps(
                        self.marker_name, element_lumps, "doom", node_lumps
                    )
                )
            try:
                temp_wad.save(create_backup=False)
            except Exception as exc:
                try:
                    Path(temporary).unlink(missing_ok=True)
                except OSError:
                    pass
                messagebox.showerror("Test From Here", str(exc), parent=self)
                return
            try:
                process = launch_game(self.editor.prefs, temp_wad)
            except LaunchError as exc:
                try:
                    Path(temporary).unlink(missing_ok=True)
                except OSError:
                    pass
                messagebox.showerror("Test From Here", str(exc), parent=self)
                return
            process._temp_wad_path = temporary  # type: ignore[attr-defined]
            self.wad_tab._game_processes.append(process)
            self.wad_tab._schedule_game_reap()
            self.editor.set_status(
                f"Launched test map from {int(round(x))}, {int(round(y))}"
            )
        finally:
            start.x, start.y, start.angle = old_position

    def show_thing_filters(self) -> None:
        groups = sorted(
            {
                info.group
                for info in load_thing_catalog().values()
                if info.group
            }
        )
        if not groups:
            return
        dialog = tk.Toplevel(self)
        dialog.title("Thing Filters")
        dialog.transient(self)
        frame = ttk.Frame(dialog, padding=10)
        frame.pack(fill=tk.BOTH, expand=True)
        ttk.Label(
            frame,
            text="Show only things in the checked categories "
                 "(none checked = show all):",
        ).pack(anchor="w", pady=(0, 6))
        variables: Dict[str, tk.BooleanVar] = {}
        for group in groups:
            variable = tk.BooleanVar(value=group in self.thing_filter_groups)
            variables[group] = variable
            ttk.Checkbutton(frame, text=group, variable=variable).pack(
                anchor="w"
            )

        def apply() -> None:
            selected = {
                group for group, variable in variables.items() if variable.get()
            }
            self.thing_filter_groups = selected
            self.editor.prefs.set("map_thing_filter", sorted(selected))
            self._render()
            self.editor.set_status(
                f"Thing filter: {len(selected)} group(s)" if selected else "Thing filter cleared"
            )
            dialog.destroy()

        buttons = ttk.Frame(frame)
        buttons.pack(fill=tk.X, pady=(8, 0))
        ttk.Button(buttons, text="OK", command=apply).pack(side=tk.RIGHT, padx=2)
        ttk.Button(buttons, text="Cancel", command=dialog.destroy).pack(
            side=tk.RIGHT, padx=2
        )
        dialog.bind("<Escape>", lambda _event: dialog.destroy())

    def show_map_analysis(self) -> None:
        problems: List[str] = []
        problems.extend(self.map.validate())
        grid = max(1, self.grid_size)
        off_grid = [
            vertex
            for vertex in self.map.vertices
            if vertex.x % grid != 0 or vertex.y % grid != 0
        ]
        if off_grid:
            problems.append(
                f"{len(off_grid)} vertices are off the current grid "
                f"({grid} mp)"
            )
        short_lines = [
            line
            for line in self.map.linedefs
            if math.hypot(
                line.v2.x - line.v1.x, line.v2.y - line.v1.y
            ) < 1.0
        ]
        if short_lines:
            problems.append(f"{len(short_lines)} zero-length or very short linedefs")
        missing_textures = 0
        for sector in self.map.sectors:
            if sector.floor_texture in ("", "-") or sector.ceiling_texture in ("", "-"):
                missing_textures += 1
        if missing_textures:
            problems.append(f"{missing_textures} sectors have missing floor/ceiling textures")
        missing_sides = [
            line
            for line in self.map.linedefs
            if line.front is None and line.back is None
        ]
        if missing_sides:
            problems.append(f"{len(missing_sides)} linedefs have no sidedefs")
        outside = [
            thing for thing in self.map.things
            if self.map.sector_at(thing.x, thing.y) is None
        ]
        if outside:
            problems.append(f"{len(outside)} things are outside every sector")
        duplicates = len(self.map.vertices) - len(
            {(vertex.x, vertex.y) for vertex in self.map.vertices}
        )
        if duplicates:
            problems.append(f"{duplicates} duplicate/overlapping vertices")
        flag_mismatches = [
            line
            for line in self.map.linedefs
            if sidedef_flag_mismatch(line) is not None
        ]
        if flag_mismatches:
            problems.append(
                f"{len(flag_mismatches)} linedefs have a Two Sided flag/"
                "sidedef mismatch"
            )
        stale_sector_refs = [
            side
            for side in self.map.sidedefs
            if side.sector is not None
            and side.sector not in self.map.sectors
        ]
        if stale_sector_refs:
            problems.append(
                f"{len(stale_sector_refs)} sidedefs reference a sector that "
                "is not in the map"
            )
        if not problems:
            problems = ["No problems found."]

        dialog = tk.Toplevel(self)
        dialog.title("Map Analysis")
        dialog.transient(self)
        dialog.geometry("640x420")
        frame = ttk.Frame(dialog, padding=8)
        frame.pack(fill=tk.BOTH, expand=True)
        text = tk.Text(frame, wrap="word", height=18)
        scroll = ttk.Scrollbar(frame, orient=tk.VERTICAL, command=text.yview)
        text.configure(yscrollcommand=scroll.set)
        text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)
        text.insert("1.0", "\n".join(f"- {problem}" for problem in problems))
        text.configure(state=tk.DISABLED)
        buttons = ttk.Frame(dialog)
        buttons.pack(side=tk.BOTTOM, pady=(0, 8))

        def fix_sided_flags() -> None:
            self.fix_sidedef_flag_mismatches()
            dialog.destroy()

        def repair_references() -> None:
            self.repair_map_references()
            dialog.destroy()

        if flag_mismatches:
            ttk.Button(
                buttons,
                text="Fix Sided Flags",
                command=fix_sided_flags,
            ).pack(side=tk.LEFT, padx=(0, 6))
        if stale_sector_refs:
            ttk.Button(
                buttons,
                text="Repair References",
                command=repair_references,
            ).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(buttons, text="Close", command=dialog.destroy).pack(
            side=tk.RIGHT
        )
        dialog.bind("<Escape>", lambda _event: dialog.destroy())
        self.editor.set_status(
            f"Map analysis: {len(problems)} issue(s)" if problems != ["No problems found."] else "Map analysis: no problems found"
        )

    def repair_map_references(self) -> int:
        before = self.map.to_state()
        repairs = self.map.repair_references()
        if repairs:
            self._invalidate()
            self._thing_preview_cache.clear()
            self._populate_properties()
            if self.map.to_state() != before:
                self._after_edit("Repair map references", before)
            else:
                self._render()
                self._notify_map_changed()
            self.editor.set_status(
                f"Repaired {repairs} stale map reference(s)"
            )
        else:
            self.editor.set_status("No stale map references found")
        return repairs

    def fix_sidedef_flag_mismatches(self) -> int:
        before = self.map.to_state()
        fixed = 0
        for line in self.map.linedefs:
            if sidedef_flag_mismatch(line) is None:
                continue
            if apply_sidedef_flags(line):
                fixed += 1
        if fixed:
            self._after_edit("Fix sidedef flags", before)
            self._populate_properties()
            self.editor.set_status(
                f"Fixed sidedef flags on {fixed} linedef(s)"
            )
        else:
            self.editor.set_status("No sidedef flag mismatches to fix")
        return fixed

    def _face_loops(self) -> List[List[MapVertex]]:
        adjacency: Dict[MapVertex, List[Tuple[float, MapVertex, MapLinedef]]] = {}
        for line in self.map.linedefs:
            for start, end in ((line.v1, line.v2), (line.v2, line.v1)):
                angle = math.atan2(end.y - start.y, end.x - start.x)
                adjacency.setdefault(start, []).append((angle, end, line))
        for entries in adjacency.values():
            entries.sort(key=lambda entry: entry[0])
        visited: Set[Tuple[int, int]] = set()
        loops: List[List[MapVertex]] = []
        for start, entries in adjacency.items():
            for angle, end, line in entries:
                key = (line.id, start.id)
                if key in visited:
                    continue
                loop: List[MapVertex] = []
                current_start = start
                current_end = end
                current_line = line
                guard = 0
                while guard <= len(self.map.linedefs) * 4:
                    guard += 1
                    edge_key = (current_line.id, current_start.id)
                    if edge_key in visited:
                        break
                    visited.add(edge_key)
                    loop.append(current_start)
                    reverse_angle = math.atan2(
                        current_start.y - current_end.y,
                        current_start.x - current_end.x,
                    )
                    options = adjacency.get(current_end, [])
                    if not options:
                        break
                    candidates = [
                        entry for entry in options
                        if entry[2] is not current_line
                    ] or options
                    next_entry = None
                    for entry_angle, entry_end, entry_line in candidates:
                        if entry_angle < reverse_angle:
                            next_entry = (entry_angle, entry_end, entry_line)
                        else:
                            break
                    if next_entry is None:
                        next_entry = candidates[-1]
                    _next_angle, next_end, next_line = next_entry
                    current_start, current_end, current_line = (
                        current_end, next_end, next_line
                    )
                    if current_start is start and current_line is line:
                        break
                if len(loop) >= 3:
                    area = _signed_area([(v.x, v.y) for v in loop])
                    if abs(area) > 1.0:
                        loops.append(loop)
        return loops

    def _assign_loop_to_sector(
        self,
        loop: List[MapVertex],
        sector: MapSector,
        replace_sector: Optional[MapSector] = None,
    ) -> None:
        points = [(vertex.x, vertex.y) for vertex in loop]
        if _signed_area(points) > 0:
            loop = list(reversed(loop))
        for index, start in enumerate(loop):
            end = loop[(index + 1) % len(loop)]
            line = next(
                (
                    candidate
                    for candidate in self.map.linedefs
                    if candidate in start.lines
                    and candidate in end.lines
                    and {candidate.v1, candidate.v2} == {start, end}
                ),
                None,
            )
            if line is None:
                continue
            interior_is_front = line.v1 is start and line.v2 is end
            interior_side = line.front if interior_is_front else line.back
            exterior_side = line.back if interior_is_front else line.front
            topology_changed = False
            if interior_side is None:
                interior_side = self.map.new_sidedef(
                    middle="-" if exterior_side is not None else DEFAULT_WALL,
                    sector=sector,
                )
                if interior_is_front:
                    line.front = interior_side
                else:
                    line.back = interior_side
                interior_side.line = line
                topology_changed = True
            elif replace_sector is not None and interior_side.sector is replace_sector:
                set_sidedef_sector(self.map, interior_side, sector)
            if line not in sector.lines:
                sector.lines.append(line)
            if replace_sector is not None and exterior_side is None:
                exterior_side = self.map.new_sidedef(
                    middle="-", sector=replace_sector
                )
                if interior_is_front:
                    line.back = exterior_side
                else:
                    line.front = exterior_side
                exterior_side.line = line
                if line not in replace_sector.lines:
                    replace_sector.lines.append(line)
                topology_changed = True
            if topology_changed:
                self._clear_two_sided_middles(line)
                ensure_front_sidedef(line)
                apply_sidedef_flags(line)

    def _make_sector_at(self, x: float, y: float) -> None:
        existing = self.map.sector_at(x, y)
        loops = self._face_loops()
        containing = []
        for loop in loops:
            points = [(vertex.x, vertex.y) for vertex in loop]
            if point_in_polygon(x, y, points):
                area = abs(_signed_area(points))
                containing.append((area, loop))
        if existing is not None:
            if not containing:
                self.selected = {existing}
                self.selection_order = [existing]
                self._sync_sector_boundary_selection([existing])
                self._populate_properties()
                self._render()
                self.editor.set_status("A sector already exists here")
                return
            chosen_area, chosen_loop = min(containing, key=lambda entry: entry[0])
            existing_loops = [
                loop
                for loop in self._polygons(existing)
                if point_in_polygon(x, y, loop)
            ]
            existing_area = (
                min(abs(_signed_area(loop)) for loop in existing_loops)
                if existing_loops
                else float("inf")
            )
            if chosen_area >= existing_area - 1.0:
                self.selected = {existing}
                self.selection_order = [existing]
                self._sync_sector_boundary_selection([existing])
                self._populate_properties()
                self._render()
                self.editor.set_status("A sector already exists here")
                return
            before = self.map.to_state()
            sector = self.map.new_sector(
                existing.floor_height,
                existing.ceiling_height,
                existing.floor_texture,
                existing.ceiling_texture,
                existing.light,
                existing.special,
                existing.tag,
            )
            self._assign_loop_to_sector(chosen_loop, sector, existing)
            self.node_data_stale = True
            self.selected = {sector}
            self.selection_order = [sector]
            self._after_edit("Make sector", before)
            self._populate_properties()
            self.editor.set_status("Created a sector inside the existing sector")
            return
        if not containing:
            self.editor.set_status("No closed region found at the cursor")
            return
        _area, loop = min(containing, key=lambda entry: entry[0])
        points = [(vertex.x, vertex.y) for vertex in loop]
        if _signed_area(points) > 0:
            loop = list(reversed(loop))
        before = self.map.to_state()
        sector = self._create_sector_for_loop(loop)
        if sector is None:
            return
        self.node_data_stale = True
        self.selected = {sector}
        self.selection_order = [sector]
        self._after_edit("Make sector", before)
        self._populate_properties()
        self.editor.set_status("Created a sector")

    def _edit_selection_affected(self) -> Tuple[Set[MapVertex], Set[MapThing]]:
        vertices: Set[MapVertex] = set()
        things: Set[MapThing] = set()
        for item in self.selected:
            if isinstance(item, MapVertex):
                vertices.add(item)
            elif isinstance(item, MapLinedef):
                vertices.add(item.v1)
                vertices.add(item.v2)
            elif isinstance(item, MapSector):
                for line in item.lines:
                    vertices.add(line.v1)
                    vertices.add(line.v2)
            elif isinstance(item, MapThing):
                things.add(item)
        return vertices, things

    def _begin_edit_selection(
        self,
        before: Optional[dict] = None,
        pasting: bool = False,
    ) -> None:
        vertices, things = self._edit_selection_affected()
        if not vertices and not things:
            return
        self.edit_selection_mode = True
        self._edit_sel_pasting = pasting
        self._edit_sel_vertices = vertices
        self._edit_sel_things = things
        self._edit_sel_before = (
            before if before is not None else self.map.to_state()
        )
        self._edit_sel_initial = {}
        for vertex in vertices:
            self._edit_sel_initial[vertex] = (vertex.x, vertex.y)
        for thing in things:
            self._edit_sel_initial[thing] = (thing.x, thing.y)
        xs = [position[0] for position in self._edit_sel_initial.values()]
        ys = [position[1] for position in self._edit_sel_initial.values()]
        self._edit_sel_center = (
            (min(xs) + max(xs)) / 2.0,
            (min(ys) + max(ys)) / 2.0,
        )
        self._edit_sel_start = None
        if pasting:
            self.editor.set_status(
                "Pasted geometry: drag to place it, Enter to accept, "
                "Esc to cancel the paste"
            )
        else:
            self.editor.set_status(
                "Edit Selection: drag to move, Shift+drag to scale, "
                "Ctrl+drag to rotate, Enter to accept, Esc to cancel"
            )
        self._render()

    def _begin_edit_selection_drag(
        self, world_x: float, world_y: float, mods: int
    ) -> None:
        self._edit_sel_start = (world_x, world_y)
        self._edit_sel_dragging = False
        if mods & TK_SHIFT:
            self._edit_sel_drag = "scale"
        elif mods & TK_CONTROL:
            self._edit_sel_drag = "rotate"
        else:
            self._edit_sel_drag = "move"

    def _update_edit_selection_drag(
        self, world_x: float, world_y: float, mods: int
    ) -> None:
        if self._edit_sel_start is None:
            return
        start_x, start_y = self._edit_sel_start
        self._edit_sel_dragging = True
        center_x, center_y = self._edit_sel_center
        if self._edit_sel_drag == "move":
            dx = world_x - start_x
            dy = world_y - start_y
            if self.snap_to_grid:
                dx = _snap(dx, self.grid_size)
                dy = _snap(dy, self.grid_size)
            for item, (initial_x, initial_y) in self._edit_sel_initial.items():
                item.x = int(round(initial_x + dx))
                item.y = int(round(initial_y + dy))
        elif self._edit_sel_drag == "scale":
            start_distance = math.hypot(start_x - center_x, start_y - center_y)
            current_distance = math.hypot(world_x - center_x, world_y - center_y)
            if start_distance <= 1e-6:
                factor = 1.0
            else:
                factor = max(0.05, min(20.0, current_distance / start_distance))
            for item, (initial_x, initial_y) in self._edit_sel_initial.items():
                item.x = int(round(center_x + (initial_x - center_x) * factor))
                item.y = int(round(center_y + (initial_y - center_y) * factor))
        else:
            start_angle = math.atan2(start_y - center_y, start_x - center_x)
            current_angle = math.atan2(world_y - center_y, world_x - center_x)
            delta = current_angle - start_angle
            cos_a = math.cos(delta)
            sin_a = math.sin(delta)
            for item, (initial_x, initial_y) in self._edit_sel_initial.items():
                dx = initial_x - center_x
                dy = initial_y - center_y
                item.x = int(round(center_x + dx * cos_a - dy * sin_a))
                item.y = int(round(center_y + dx * sin_a + dy * cos_a))
        self._invalidate()
        self._render()

    def _finish_edit_selection(self) -> None:
        self.edit_selection_mode = False
        self._edit_sel_pasting = False
        self._edit_sel_start = None
        self._edit_sel_dragging = False
        self._edit_sel_vertices = set()
        self._edit_sel_things = set()
        self._edit_sel_initial = {}
        self._edit_sel_before = None

    def _accept_edit_selection(self) -> None:
        before = self._edit_sel_before
        pasting = self._edit_sel_pasting
        description = "Paste geometry" if pasting else "Edit selection"
        self._finish_edit_selection()
        if before is not None and self.map.to_state() != before:
            self.node_data_stale = True
            self._after_edit(description, before)
        else:
            self._render()

    def _cancel_edit_selection(self) -> None:
        pasting = self._edit_sel_pasting
        before = self._edit_sel_before
        initial = dict(self._edit_sel_initial)
        self._finish_edit_selection()
        if pasting and before is not None:
            self._restore_map_state(before)
            self.editor.set_status("Paste cancelled")
            return
        for item, (initial_x, initial_y) in initial.items():
            item.x = initial_x
            item.y = initial_y
        self._invalidate()
        self._render()
        self.editor.set_status("Edit Selection cancelled")

    def flip_edit_selection(self, horizontal: bool) -> None:
        if not self.edit_selection_mode or not self._edit_sel_initial:
            return
        xs = [item.x for item in self._edit_sel_initial]
        ys = [item.y for item in self._edit_sel_initial]
        if horizontal:
            center = (min(xs) + max(xs)) / 2
            for item in self._edit_sel_initial:
                item.x = int(round(2 * center - item.x))
        else:
            center = (min(ys) + max(ys)) / 2
            for item in self._edit_sel_initial:
                item.y = int(round(2 * center - item.y))
        self._invalidate()
        self._render()

    def _move_edit_selection(self, dx: int, dy: int) -> None:
        for item in self._edit_sel_initial:
            item.x += dx
            item.y += dy
        self._invalidate()
        self._render()

    def _rotate_edit_selection(self, degrees: float) -> None:
        cx, cy = self._edit_sel_center
        angle = math.radians(degrees)
        cos_a = math.cos(angle)
        sin_a = math.sin(angle)
        for item in self._edit_sel_initial:
            dx = item.x - cx
            dy = item.y - cy
            item.x = int(round(cx + dx * cos_a - dy * sin_a))
            item.y = int(round(cy + dx * sin_a + dy * cos_a))
        self._invalidate()
        self._render()

    def _render_drag_controller(self) -> None:
        if self._drag_controller is None:
            return
        sx, sy = self._world_to_screen(
            self._drag_controller.x, self._drag_controller.y
        )
        self.canvas.create_oval(
            sx - 7, sy - 7, sx + 7, sy + 7,
            outline=INDICATION_COLOR, width=2,
        )

    def _render_edit_selection_overlay(self) -> None:
        if not self.edit_selection_mode or not self._edit_sel_initial:
            return
        xs = [item.x for item in self._edit_sel_initial]
        ys = [item.y for item in self._edit_sel_initial]
        x1, y1 = self._world_to_screen(min(xs), min(ys))
        x2, y2 = self._world_to_screen(max(xs), max(ys))
        self.canvas.create_rectangle(
            min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2),
            outline=INDICATION_COLOR, dash=(4, 2), width=2,
        )
        cx = (min(xs) + max(xs)) / 2
        cy = (min(ys) + max(ys)) / 2
        sx, sy = self._world_to_screen(cx, cy)
        self.canvas.create_line(sx - 8, sy, sx + 8, sy, fill=INDICATION_COLOR)
        self.canvas.create_line(sx, sy - 8, sx, sy + 8, fill=INDICATION_COLOR)

    # --------------------------------------------------------- map clipboard

    def copy_selection(self) -> None:
        selected = set(self.selected)
        if not selected and self.highlight is not None:
            selected = {self.highlight}
        if not selected:
            return
        vertices: Dict[int, MapVertex] = {}
        sectors: Dict[int, MapSector] = {}
        sidedefs: Dict[int, MapSidedef] = {}
        linedefs: Dict[int, MapLinedef] = {}
        things: Dict[int, MapThing] = {}

        def add_vertex(vertex: MapVertex) -> None:
            vertices[vertex.id] = vertex

        def add_sector(sector: MapSector) -> None:
            sectors[sector.id] = sector

        def add_side(side: MapSidedef) -> None:
            sidedefs[side.id] = side
            if side.sector is not None:
                add_sector(side.sector)

        def add_line(line: MapLinedef) -> None:
            linedefs[line.id] = line
            add_vertex(line.v1)
            add_vertex(line.v2)
            if line.front is not None:
                add_side(line.front)
            if line.back is not None:
                add_side(line.back)

        for element in selected:
            if isinstance(element, MapSector):
                add_sector(element)
                for line in element.lines:
                    add_line(line)
            elif isinstance(element, MapLinedef):
                add_line(element)
            elif isinstance(element, MapVertex):
                add_vertex(element)
            elif isinstance(element, MapThing):
                things[element.id] = element
        if not vertices and not things:
            return
        self.map_clipboard = {
            "vertices": {
                ident: (vertex.x, vertex.y, vertex.groups)
                for ident, vertex in vertices.items()
            },
            "sectors": {
                ident: (
                    sector.floor_height,
                    sector.ceiling_height,
                    sector.floor_texture,
                    sector.ceiling_texture,
                    sector.light,
                    sector.special,
                    sector.tag,
                    sector.groups,
                )
                for ident, sector in sectors.items()
            },
            "sidedefs": {
                ident: (
                    side.offset_x,
                    side.offset_y,
                    side.upper,
                    side.lower,
                    side.middle,
                    side.sector.id if side.sector is not None else None,
                )
                for ident, side in sidedefs.items()
            },
            "linedefs": {
                ident: (
                    line.v1.id,
                    line.v2.id,
                    line.flags,
                    line.special,
                    line.tag,
                    line.front.id if line.front is not None else None,
                    line.back.id if line.back is not None else None,
                    line.groups,
                )
                for ident, line in linedefs.items()
            },
            "things": {
                ident: (
                    thing.x,
                    thing.y,
                    thing.angle,
                    thing.type,
                    thing.flags,
                    thing.groups,
                )
                for ident, thing in things.items()
            },
        }
        self.editor.set_status(
            f"Copied {len(vertices)} vertices, {len(linedefs)} lines, "
            f"{len(sectors)} sectors and {len(things)} things"
        )

    def cut_selection(self) -> None:
        if not self.selected and self.highlight is None:
            return
        self.copy_selection()
        self.delete_selected()

    def paste_selection(self) -> None:
        clipboard = self.map_clipboard
        if not clipboard:
            self.editor.set_status("Map clipboard is empty")
            return
        vertices_data = clipboard.get("vertices", {})
        things_data = clipboard.get("things", {})
        points = [
            (record[0], record[1]) for record in vertices_data.values()
        ] + [(record[0], record[1]) for record in things_data.values()]
        if not points:
            return
        min_x = min(point[0] for point in points)
        max_x = max(point[0] for point in points)
        min_y = min(point[1] for point in points)
        max_y = max(point[1] for point in points)
        center_x = (min_x + max_x) / 2
        center_y = (min_y + max_y) / 2
        target_x, target_y = self._last_world
        if self.snap_to_grid:
            target_x = _snap(target_x, self.grid_size)
            target_y = _snap(target_y, self.grid_size)
        dx = int(round(target_x - center_x))
        dy = int(round(target_y - center_y))
        before = self.map.to_state()
        new_sectors: Dict[int, MapSector] = {}
        for ident, record in clipboard.get("sectors", {}).items():
            fh, ch, ft, ct, light, special, tag = record[:7]
            groups = int(record[7]) if len(record) > 7 else 0
            sector = self.map.new_sector(fh, ch, ft, ct, light, special, tag)
            sector.groups = groups
            new_sectors[int(ident)] = sector
        new_vertices: Dict[int, MapVertex] = {}
        for ident, record in vertices_data.items():
            x, y = record[:2]
            groups = int(record[2]) if len(record) > 2 else 0
            vertex = self.map.new_vertex(x + dx, y + dy)
            vertex.groups = groups
            new_vertices[int(ident)] = vertex
        new_sides: Dict[int, MapSidedef] = {}
        for ident, record in clipboard.get("sidedefs", {}).items():
            ox, oy, upper, lower, middle, sector_id = record
            sector = (
                new_sectors.get(int(sector_id)) if sector_id is not None else None
            )
            new_sides[int(ident)] = self.map.new_sidedef(
                ox, oy, upper, lower, middle, sector
            )
        created: Set[object] = set(new_sectors.values())
        for ident, record in clipboard.get("linedefs", {}).items():
            v1_id, v2_id, flags, special, tag, front_id, back_id = record[:7]
            groups = int(record[7]) if len(record) > 7 else 0
            v1 = new_vertices.get(int(v1_id))
            v2 = new_vertices.get(int(v2_id))
            if v1 is None or v2 is None:
                continue
            front = new_sides.get(int(front_id)) if front_id is not None else None
            back = new_sides.get(int(back_id)) if back_id is not None else None
            line = self.map.new_linedef(
                v1, v2, flags, special, tag, front, back
            )
            line.groups = groups
            sync_two_sided_flag(line)
            created.add(line)
        for ident, record in things_data.items():
            x, y, angle, thing_type, flags = record[:5]
            groups = int(record[5]) if len(record) > 5 else 0
            thing = self.map.new_thing(x + dx, y + dy, angle, thing_type, flags)
            thing.groups = groups
            created.add(thing)
        created.update(new_vertices.values())
        self.selected = created
        self.selection_order = list(created)
        self.node_data_stale = True
        self._invalidate()
        self._thing_preview_cache.clear()
        self._populate_properties()
        self._notify_map_changed()
        self._begin_edit_selection(before=before, pasting=True)
        self.editor.refresh_tab_title(self)

    # ------------------------------------------------------------------ edits

    def _view_center(self) -> Tuple[int, int]:
        x, y = self._screen_to_world(*[value / 2 for value in self._canvas_size()])
        if self.snap_to_grid:
            return _snap(x, self.grid_size), _snap(y, self.grid_size)
        return int(round(x)), int(round(y))

    def add_vertex(self) -> None:
        x, y = self._view_center()
        self.add_vertex_at(x, y)

    def add_vertex_at(self, world_x: float, world_y: float) -> None:
        x, y, _ = self._snap_point(world_x, world_y)
        before = self.map.to_state()
        vertex = self.map.new_vertex(x, y)
        self.selected = {vertex}
        self.mode_var.set("vertices")
        self.mode = "vertices"
        self._after_edit("Add vertex", before)
        self._populate_properties()

    def add_thing(self) -> None:
        x, y = self._view_center()
        self.add_thing_at(x, y)

    def add_thing_at(self, world_x: float, world_y: float) -> None:
        x, y, _ = self._snap_point(world_x, world_y)
        before = self.map.to_state()
        thing = self.map.new_thing(x, y, 0, 1, 7)
        self.selected = {thing}
        self.mode_var.set("things")
        self.mode = "things"
        self._after_edit("Add thing", before)
        self._populate_properties()
        if bool(self.editor.prefs.get("map_edit_new_thing", True)):
            self.open_property_dialog()

    def delete_selected(self) -> None:
        # UDB delete actions only operate on the element type of the active
        # mode. This matters because selecting a sector also selects its
        # boundary lines for display; deleting in Sectors mode must not delete
        # those shared walls as if they were explicitly selected.
        mode_type = {
            "vertices": MapVertex,
            "lines": MapLinedef,
            "sectors": MapSector,
            "things": MapThing,
        }.get(self.mode, MapLinedef)
        targets: Set[object] = {
            item for item in self.selected if isinstance(item, mode_type)
        }
        if not targets and isinstance(self.highlight, mode_type):
            targets = {self.highlight}
        if self.mode == "sectors" and self.sync_things:
            for sector in [item for item in targets if isinstance(item, MapSector)]:
                for thing in self._things_in_sector(sector):
                    targets.add(thing)
        if not targets:
            return
        before = self.map.to_state()
        topology_before = {
            line: (line.front is not None, line.back is not None)
            for line in self.map.linedefs
        }
        geometry_removed = False
        for element in list(targets):
            if isinstance(element, MapThing):
                self.map.remove_thing(element)
            elif isinstance(element, MapSector):
                geometry_removed = True
                self.map.remove_sector(element)
            elif isinstance(element, MapLinedef):
                geometry_removed = True
                self.map.remove_linedef(element)
            elif isinstance(element, MapVertex):
                geometry_removed = True
                if len(element.lines) == 2:
                    self._merge_vertex_lines(element)
                else:
                    self.map.remove_vertex(element)
        for line, topology in topology_before.items():
            if line not in self.map.linedefs:
                continue
            if (line.front is not None, line.back is not None) != topology:
                apply_sidedef_flags(line)
        if geometry_removed:
            self.node_data_stale = True
        if self.mode == "sectors":
            self.selected = {
                item
                for item in self.selected
                if not isinstance(item, (MapSector, MapThing, MapLinedef))
            }
        else:
            self.selected = {
                item for item in self.selected if not isinstance(item, mode_type)
            }
        self.selection_order = [
            item for item in self.selection_order if item in self.selected
        ]
        self._after_edit("Delete map elements", before)
        self._populate_properties()

    def _merge_vertex_lines(self, vertex: MapVertex) -> None:
        lines = list(vertex.lines)
        if len(lines) != 2 or vertex not in self.map.vertices:
            self.map.remove_vertex(vertex)
            return
        first, second = lines
        a = first.v2 if first.v1 is vertex else first.v1
        b = second.v2 if second.v1 is vertex else second.v1
        if a is b:
            self.map.remove_vertex(vertex)
            return
        new_front = second.front if second.front is not None else first.back
        new_back = second.back if second.back is not None else first.front
        sides = [first.front, first.back, second.front, second.back]
        flags = second.flags
        special = second.special
        tag = second.tag
        self.map.remove_linedef(first, remove_sides=False)
        self.map.remove_linedef(second, remove_sides=False)
        if vertex in self.map.vertices:
            self.map.vertices.remove(vertex)
        merged = self.map.new_linedef(
            a, b, flags=flags, special=special, tag=tag,
            front=new_front, back=new_back,
        )
        for side in sides:
            if side is None or side is merged.front or side is merged.back:
                continue
            remove_sidedef(self.map, side)
        apply_sidedef_flags(merged)
        self.node_data_stale = True

    # --------------------------------------------------------------- properties

    def _clear_properties(self) -> None:
        self._props_generation += 1
        frame = self._props_host_frame
        try:
            if frame is not None and frame.winfo_exists():
                for child in frame.winfo_children():
                    child.destroy()
        except tk.TclError:
            pass
        self._prop_vars.clear()
        self._property_candidates = []
        self._mixed_prop_keys.clear()
        self._flag_checks.clear()
        self._two_sided_var = None

    def used_texture_names(self, kind: str) -> Set[str]:
        names: Set[str] = set()
        if kind == "flat":
            for sector in self.map.sectors:
                for texture in (
                    sector.floor_texture,
                    sector.ceiling_texture,
                ):
                    name = texture_name(texture).upper()
                    if name not in ("", "-"):
                        names.add(name)
        elif kind == "wall":
            for line in self.map.linedefs:
                for side in (line.front, line.back):
                    if side is None:
                        continue
                    for texture in (side.upper, side.middle, side.lower):
                        name = texture_name(texture).upper()
                        if name not in ("", "-"):
                            names.add(name)
        return names

    def _add_prop_row(
        self,
        row: int,
        label: str,
        key: str,
        value,
        choices: Optional[List[str]] = None,
        texture_kind: Optional[str] = None,
    ) -> None:
        ttk.Label(self._props_host_frame, text=label).grid(
            row=row, column=0, sticky="w", padx=(0, 4), pady=1
        )
        variable = tk.StringVar(value=self._display_property_value(key, value))
        if texture_kind is not None:
            widget = TexturePickerWidget(
                self._props_host_frame,
                self.editor,
                self.wad_tab,
                texture_kind,
                variable,
                on_change=lambda: self._apply_properties(rebuild=False),
                used_texture_provider=self.used_texture_names,
            )
        elif choices:
            widget = ttk.Combobox(
                self._props_host_frame,
                textvariable=variable,
                values=choices,
                width=14,
            )
            widget.bind(
                "<<ComboboxSelected>>",
                lambda _event: self._apply_properties(rebuild=key == "type"),
            )
            self._bind_auto_apply(widget, key)
        else:
            widget = ttk.Entry(self._props_host_frame, textvariable=variable, width=14)
            self._bind_auto_apply(widget, key)
        widget.grid(row=row, column=1, sticky="ew", pady=1)
        self._prop_vars[key] = variable

    def _bind_auto_apply(self, widget, key: str) -> None:
        rebuild = key == "type"
        widget.bind("<Return>", lambda _event: self._commit_properties(rebuild))
        widget.bind("<KP_Enter>", lambda _event: self._commit_properties(rebuild))
        generation = self._props_generation
        widget.bind(
            "<FocusOut>",
            lambda _event, gen=generation, target=widget: self._focus_out_apply(
                gen, target
            ),
        )

    def _element_property_value(self, element, key: str, default):
        if isinstance(element, MapLinedef) and key == "back_sector":
            sector = element.back.sector if element.back is not None else None
            return self.map.sectors.index(sector) + 1 if sector in self.map.sectors else 0
        if isinstance(element, MapLinedef) and key.startswith(("front_", "back_")):
            side_name, field_name = key.split("_", 1)
            side = getattr(element, side_name)
            field_name = {
                "off_x": "offset_x",
                "off_y": "offset_y",
            }.get(field_name, field_name)
            return getattr(side, field_name, default) if side is not None else None
        return getattr(element, key, default)

    def _display_property_value(self, key: str, default) -> str:
        if not self._property_candidates:
            return str(default)
        values = [
            self._element_property_value(element, key, default)
            for element in self._property_candidates
        ]
        if any(value != values[0] for value in values[1:]):
            self._mixed_prop_keys.add(key)
            return ""
        return str(values[0])

    def _commit_properties(self, rebuild: bool = False) -> str:
        self._apply_properties(rebuild=rebuild)
        return "break"

    def _focus_out_apply(self, generation: int, widget) -> None:
        if generation != self._props_generation:
            return
        if not widget.winfo_exists():
            return
        self._apply_properties(rebuild=False, show_errors=False)

    def _add_flag_row(
        self,
        row: int,
        title: str,
        key: str,
        flags: int,
        flag_defs: Sequence[Tuple[int, str]],
    ) -> None:
        group = ttk.LabelFrame(self._props_host_frame, text=title, padding=2)
        group.grid(row=row, column=0, columnspan=2, sticky="ew", pady=(0, 2))
        variable = tk.StringVar(value=self._display_property_value(key, flags))
        self._prop_vars[key] = variable
        checks: List[Tuple[int, tk.BooleanVar]] = []
        for index, (bit, name) in enumerate(flag_defs):
            check_var = tk.BooleanVar(value=bool(flags & bit))
            ttk.Checkbutton(
                group,
                text=name,
                variable=check_var,
                command=lambda value=bit, var=check_var, flag_key=key: self._toggle_flag(
                    flag_key, value, var
                ),
            ).grid(row=index // 2, column=index % 2, sticky="w", padx=(0, 8))
            checks.append((bit, check_var))
        value_row = (len(flag_defs) + 1) // 2
        ttk.Label(group, text="Raw value").grid(
            row=value_row, column=0, sticky="w", pady=(4, 0)
        )
        entry = ttk.Entry(group, textvariable=variable, width=10)
        entry.grid(row=value_row, column=1, sticky="w", pady=(4, 0))
        self._bind_auto_apply(entry, key)
        self._flag_checks[key] = checks
        variable.trace_add(
            "write",
            lambda *_args, var=variable, items=checks: self._sync_flag_checks(
                var, items
            ),
        )

    def _toggle_flag(
        self, key: str, bit: int, checked: tk.BooleanVar
    ) -> None:
        variable = self._prop_vars.get(key)
        if variable is None:
            return
        if key in self._mixed_prop_keys:
            before = self.map.to_state()
            for element in self._property_candidates:
                flags = getattr(element, key, 0)
                setattr(element, key, flags | bit if checked.get() else flags & ~bit)
            self._after_edit("Edit properties", before)
            self._populate_properties()
            return
        try:
            value = int(variable.get(), 0)
        except ValueError:
            value = 0
        if checked.get():
            value |= bit
        else:
            value &= ~bit
        variable.set(str(value))
        self._apply_properties(rebuild=False)

    def _sync_flag_checks(
        self, variable: tk.StringVar, checks: List[Tuple[int, tk.BooleanVar]]
    ) -> None:
        try:
            value = int(variable.get(), 0)
        except ValueError:
            return
        for bit, check_var in checks:
            expected = bool(value & bit)
            if check_var.get() != expected:
                check_var.set(expected)

    def _add_linedef_sides_row(self, row: int, element: MapLinedef) -> None:
        group = ttk.LabelFrame(self._props_host_frame, text="Sides", padding=2)
        group.grid(row=row, column=0, columnspan=2, sticky="ew", pady=(0, 2))
        front_var = tk.BooleanVar(value=element.front is not None)
        back_var = tk.BooleanVar(value=element.back is not None)
        two_sided_var = tk.BooleanVar(
            value=element.front is not None and element.back is not None
        )
        self._two_sided_var = two_sided_var
        ttk.Checkbutton(
            group,
            text="Front side",
            variable=front_var,
            state="disabled",
        ).grid(row=0, column=0, sticky="w", padx=(0, 8))
        ttk.Checkbutton(
            group,
            text="Back side",
            variable=back_var,
            command=lambda var=back_var: self._toggle_back_side(var),
        ).grid(row=0, column=1, sticky="w", padx=(0, 8))
        ttk.Checkbutton(
            group,
            text="Two Sided flag (derived)",
            variable=two_sided_var,
            state="disabled",
        ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(2, 0))

    def _toggle_back_side(self, checked: tk.BooleanVar) -> None:
        lines = [item for item in self.selected if isinstance(item, MapLinedef)]
        if not lines:
            self._populate_properties()
            return
        desired = bool(checked.get())
        before = self.map.to_state()
        changed = 0
        if desired:
            for line in lines:
                if line.back is not None:
                    continue
                sector = line.front.sector if line.front is not None else None
                if sector is None:
                    self.editor.set_status(
                        "Cannot add a back sidedef: the line has no front sector"
                    )
                    continue
                side = self.map.new_sidedef(sector=sector)
                self.map.attach_side(line, side, front=False)
                apply_sidedef_flags(line)
                changed += 1
            if changed:
                suffix = (
                    "; set Back sector to choose its sector"
                    if len(lines) == 1
                    else ""
                )
                self.editor.set_status(
                    f"Added back sidedef to {changed} linedef(s){suffix}"
                )
        else:
            targets = [line for line in lines if line.back is not None]
            textured = [
                line
                for line in targets
                if line.back is not None
                and (
                    texture_name(line.back.upper) not in ("", "-")
                    or texture_name(line.back.lower) not in ("", "-")
                    or texture_name(line.back.middle) not in ("", "-")
                    or line.back.offset_x != 0
                    or line.back.offset_y != 0
                )
            ]
            if textured and not messagebox.askyesno(
                "Remove Back Side",
                f"{len(textured)} linedef(s) have back textures or offsets. "
                "Remove the back sidedefs and their back textures?",
                parent=self,
            ):
                self._populate_properties()
                return
            for line in targets:
                side = line.back
                if side is None:
                    continue
                remove_sidedef(self.map, side)
                apply_sidedef_flags(line)
                changed += 1
            if changed:
                self.editor.set_status(
                    f"Removed back sidedef from {changed} linedef(s)"
                )
        if changed == 0:
            self._populate_properties()
            return
        self._after_edit(
            "Add back sidedefs" if desired else "Remove back sidedefs",
            before,
        )
        self._populate_properties()

    def _add_named_int_row(
        self,
        row: int,
        label: str,
        key: str,
        value: int,
        choices: List[Tuple[int, str]],
        rebuild_on_apply: bool = False,
    ) -> None:
        ttk.Label(self._props_host_frame, text=label).grid(
            row=row, column=0, sticky="w", padx=(0, 4), pady=1
        )
        frame = ttk.Frame(self._props_host_frame)
        frame.grid(row=row, column=1, sticky="ew", pady=1)
        frame.columnconfigure(0, weight=1)
        labels = {number: f"{number} - {name}" for number, name in choices}
        display = tk.StringVar()
        raw = tk.StringVar(value=self._display_property_value(key, value))
        combo = ttk.Combobox(
            frame,
            textvariable=display,
            values=[labels[number] for number, _name in choices],
            state="readonly",
            width=18,
        )
        combo.grid(row=0, column=0, sticky="ew")
        entry = ttk.Entry(frame, textvariable=raw, width=6)
        entry.grid(row=0, column=1, sticky="w", padx=(4, 0))
        self._prop_vars[key] = raw
        self._bind_auto_apply(entry, key)

        def refresh_display(*_args) -> None:
            try:
                current = int(raw.get(), 0)
            except ValueError:
                display.set("")
                return
            display.set(labels.get(current, f"{current} - Unknown"))

        def apply_choice(_event=None) -> None:
            selected = display.get().split(" - ", 1)[0]
            try:
                new_value = int(selected, 0)
            except ValueError:
                return
            if raw.get() == str(new_value):
                return
            raw.set(str(new_value))
            self._apply_properties(rebuild=rebuild_on_apply)

        combo.bind("<<ComboboxSelected>>", apply_choice)
        combo.bind(
            "<Return>", lambda _event: self._commit_properties(rebuild_on_apply)
        )
        raw.trace_add("write", refresh_display)
        refresh_display()

    def _tag_choices(self, current: int) -> List[Tuple[int, str]]:
        counts: Dict[int, int] = {}
        for sector in self.map.sectors:
            counts[sector.tag] = counts.get(sector.tag, 0) + 1
        choices: List[Tuple[int, str]] = [(0, "None")]
        for tag in sorted(counts):
            if tag == 0:
                continue
            count = counts[tag]
            choices.append(
                (tag, f"{count} sector" + ("s" if count != 1 else ""))
            )
        if current != 0 and current not in counts:
            choices.append((current, "no matching sectors"))
        return choices

    def _thing_type_choices(self, current: int) -> List[Tuple[int, str]]:
        catalog = load_thing_catalog()
        choices = [
            (thing_type, info.name)
            for thing_type, info in sorted(catalog.items())
        ]
        if current not in catalog:
            choices.append((current, f"Thing {current}"))
        return choices

    def _populate_properties(self) -> None:
        self._clear_properties()
        self._property_kind = "default"
        if not self.selected:
            ttk.Label(
                self._props_host_frame,
                text="No selection.\n\nSelect elements in the map view.\n"
                "Drag vertices or things to move them.\n"
                "Use Draw Lines to create geometry.",
                justify=tk.LEFT,
            ).grid(row=0, column=0, columnspan=2, sticky="w")
            return
        preferred_type = {
            "vertices": MapVertex,
            "lines": MapLinedef,
            "sectors": MapSector,
            "things": MapThing,
        }.get(self.mode)
        candidates = (
            [item for item in self.selected if isinstance(item, preferred_type)]
            if preferred_type is not None
            else list(self.selected)
        )
        if not candidates:
            candidates = list(self.selected)
        self._property_candidates = candidates
        element = sorted(
            candidates,
            key=lambda item: getattr(item, "id", 0),
        )[0]
        self._property_kind = {
            MapVertex: "vertices",
            MapLinedef: "lines",
            MapSector: "sectors",
            MapThing: "things",
        }.get(type(element), "default")
        self._props_host_frame.columnconfigure(1, weight=1)
        ttk.Label(
            self._props_host_frame,
            text=f"{len(candidates)} selected",
            font=("TkDefaultFont", 9, "bold"),
        ).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 4))
        row = 1
        if isinstance(element, MapVertex):
            self._add_prop_row(row, "X", "x", element.x); row += 1
            self._add_prop_row(row, "Y", "y", element.y); row += 1
        elif isinstance(element, MapThing):
            info = thing_info(element.type)
            ttk.Label(
                self._props_host_frame,
                text=info.name,
                font=("TkDefaultFont", 10, "bold"),
            ).grid(row=row, column=0, columnspan=2, sticky="w", pady=(0, 2))
            row += 1
            preview = self._thing_preview(element.type)
            if preview is not None:
                self._thing_preview_photo = ImageTk.PhotoImage(preview)
                ttk.Label(self._props_host_frame, image=self._thing_preview_photo).grid(
                    row=row, column=0, columnspan=2, pady=(0, 4)
                )
                row += 1
            detail = info.group
            if info.class_name:
                detail = f"{detail} / {info.class_name}" if detail else info.class_name
            if detail:
                ttk.Label(
                    self._props_host_frame,
                    text=detail,
                    foreground="#606060",
                ).grid(row=row, column=0, columnspan=2, sticky="w", pady=(0, 4))
                row += 1
            self._add_prop_row(row, "X", "x", element.x); row += 1
            self._add_prop_row(row, "Y", "y", element.y); row += 1
            self._add_prop_row(row, "Angle", "angle", element.angle); row += 1
            self._add_named_int_row(
                row, "Type", "type", element.type,
                self._thing_type_choices(element.type), rebuild_on_apply=True,
            ); row += 1
            self._add_flag_row(
                row, "Flags", "flags", element.flags, THING_FLAGS
            ); row += 1
        elif isinstance(element, MapSector):
            self._add_prop_row(row, "Floor height", "floor_height", element.floor_height); row += 1
            self._add_prop_row(row, "Ceiling height", "ceiling_height", element.ceiling_height); row += 1
            self._add_prop_row(row, "Floor flat", "floor_texture", element.floor_texture, texture_kind="flat"); row += 1
            self._add_prop_row(row, "Ceiling flat", "ceiling_texture", element.ceiling_texture, texture_kind="flat"); row += 1
            self._add_prop_row(row, "Light", "light", element.light); row += 1
            self._add_prop_row(row, "Special", "special", element.special); row += 1
            self._add_prop_row(row, "Tag", "tag", element.tag); row += 1
        elif isinstance(element, MapLinedef):
            self._add_flag_row(
                row, "Flags", "flags", element.flags, LINEDEF_EDITOR_FLAGS
            ); row += 1
            self._add_linedef_sides_row(row, element); row += 1
            if element.back is not None and len(candidates) == 1:
                sector = element.back.sector
                sector_index = (
                    self.map.sectors.index(sector) + 1
                    if sector in self.map.sectors
                    else 0
                )
                self._add_prop_row(
                    row, "Back sector", "back_sector", sector_index
                ); row += 1
            self._add_named_int_row(
                row, "Special", "special", element.special,
                sorted(LINEDEF_SPECIALS.items()),
            ); row += 1
            self._add_named_int_row(
                row, "Tag", "tag", element.tag, self._tag_choices(element.tag)
            ); row += 1
            if element.front is not None:
                self._add_prop_row(row, "Front upper", "front_upper", element.front.upper, texture_kind="wall"); row += 1
                self._add_prop_row(row, "Front middle", "front_middle", element.front.middle, texture_kind="wall"); row += 1
                self._add_prop_row(row, "Front lower", "front_lower", element.front.lower, texture_kind="wall"); row += 1
                self._add_prop_row(row, "Front off X", "front_offset_x", element.front.offset_x); row += 1
                self._add_prop_row(row, "Front off Y", "front_offset_y", element.front.offset_y); row += 1
            if element.back is not None:
                self._add_prop_row(row, "Back upper", "back_upper", element.back.upper, texture_kind="wall"); row += 1
                self._add_prop_row(row, "Back middle", "back_middle", element.back.middle, texture_kind="wall"); row += 1
                self._add_prop_row(row, "Back lower", "back_lower", element.back.lower, texture_kind="wall"); row += 1
                self._add_prop_row(row, "Back off X", "back_offset_x", element.back.offset_x); row += 1
                self._add_prop_row(row, "Back off Y", "back_offset_y", element.back.offset_y); row += 1

    def _int_value(self, key: str, default: int = 0) -> int:
        variable = self._prop_vars.get(key)
        if variable is None:
            return default
        if not variable.get().strip():
            return default
        try:
            return int(variable.get(), 0)
        except ValueError as exc:
            raise ValueError(f"{key} must be an integer") from exc

    def _texture_value(self, key: str, default: str = "-") -> str:
        variable = self._prop_vars.get(key)
        if variable is None:
            return default
        value = variable.get().strip()
        return default if not value else texture_name(value)

    def _thing_preview(self, thing_type: int) -> Optional[Image.Image]:
        cached = self._thing_preview_cache.get(thing_type)
        if cached is not None:
            return cached
        info = thing_info(thing_type)
        image = None
        if info.sprite:
            patch = self.editor.resources.sprite_image(self.wad_tab.wad, info.sprite)
            if patch is not None:
                palettes = self.editor.resources.palette_set(self.wad_tab.wad)
                source = patch_to_image(patch, palettes)
                background = Image.new("RGBA", source.size, (36, 36, 36, 255))
                draw = ImageDraw.Draw(background)
                cell = max(4, min(source.width, source.height) // 8)
                for y in range(0, source.height, cell):
                    for x in range(0, source.width, cell):
                        if (x // cell + y // cell) % 2 == 0:
                            draw.rectangle(
                                (
                                    x,
                                    y,
                                    min(source.width - 1, x + cell - 1),
                                    min(source.height - 1, y + cell - 1),
                                ),
                                fill=(52, 52, 52, 255),
                            )
                background.alpha_composite(source)
                image = background
        if image is None:
            color = info.color or (200, 120, 60)
            image = Image.new("RGBA", (96, 96), (36, 36, 36, 255))
            draw = ImageDraw.Draw(image)
            draw.ellipse(
                (24, 24, 72, 72),
                fill=(color[0], color[1], color[2], 255),
                outline=(220, 220, 220, 255),
                width=2,
            )
        image.thumbnail((128, 128), Image.Resampling.NEAREST)
        if image.width and image.height:
            upscale = max(1.0, min(3.0, 96 / max(image.width, image.height)))
            if upscale > 1.05:
                image = image.resize(
                    (
                        max(1, int(round(image.width * upscale))),
                        max(1, int(round(image.height * upscale))),
                    ),
                    Image.Resampling.NEAREST,
                )
        self._thing_preview_cache[thing_type] = image
        return image

    def _apply_properties(
        self, rebuild: bool = True, show_errors: bool = True
    ) -> None:
        if not self.selected:
            return
        try:
            before = self.map.to_state()
            if any(isinstance(element, MapVertex) for element in self.selected):
                self.node_data_stale = True
            for element in self.selected:
                if isinstance(element, MapVertex):
                    element.x = self._int_value("x", element.x)
                    element.y = self._int_value("y", element.y)
                elif isinstance(element, MapThing):
                    element.x = self._int_value("x", element.x)
                    element.y = self._int_value("y", element.y)
                    element.angle = self._int_value("angle", element.angle)
                    element.type = self._int_value("type", element.type)
                    element.flags = self._int_value("flags", element.flags)
                elif isinstance(element, MapSector):
                    element.floor_height = self._int_value("floor_height", element.floor_height)
                    element.ceiling_height = self._int_value("ceiling_height", element.ceiling_height)
                    element.floor_texture = self._texture_value("floor_texture", element.floor_texture)
                    element.ceiling_texture = self._texture_value("ceiling_texture", element.ceiling_texture)
                    element.light = self._int_value("light", element.light)
                    element.special = self._int_value("special", element.special)
                    element.tag = self._int_value("tag", element.tag)
                elif isinstance(element, MapLinedef):
                    element.flags = self._int_value("flags", element.flags)
                    sync_two_sided_flag(element)
                    element.special = self._int_value("special", element.special)
                    element.tag = self._int_value("tag", element.tag)
                    for side, prefix in ((element.front, "front"), (element.back, "back")):
                        if side is None:
                            continue
                        if f"{prefix}_upper" in self._prop_vars:
                            side.upper = self._texture_value(f"{prefix}_upper", side.upper)
                            side.middle = self._texture_value(f"{prefix}_middle", side.middle)
                            side.lower = self._texture_value(f"{prefix}_lower", side.lower)
                            side.offset_x = self._int_value(f"{prefix}_offset_x", side.offset_x)
                            side.offset_y = self._int_value(f"{prefix}_offset_y", side.offset_y)
                    if (
                        element.back is not None
                        and "back_sector" in self._prop_vars
                    ):
                        sector_index = self._int_value("back_sector", 0)
                        if not 1 <= sector_index <= len(self.map.sectors):
                            raise ValueError(
                                "Back sector must be between 1 and "
                                f"{len(self.map.sectors)}"
                            )
                        set_sidedef_sector(
                            self.map,
                            element.back,
                            self.map.sectors[sector_index - 1],
                        )
            linedefs = [
                item for item in self.selected if isinstance(item, MapLinedef)
            ]
            if len(linedefs) == 1:
                flags_var = self._prop_vars.get("flags")
                if (
                    flags_var is not None
                    and flags_var.get() != str(linedefs[0].flags)
                ):
                    flags_var.set(str(linedefs[0].flags))
                if self._two_sided_var is not None:
                    self._two_sided_var.set(
                        linedefs[0].front is not None
                        and linedefs[0].back is not None
                    )
        except ValueError as exc:
            if show_errors:
                messagebox.showerror("Properties", str(exc), parent=self)
            else:
                self.editor.set_status(f"Properties: {exc}")
            return
        if self.map.to_state() == before:
            return
        self._invalidate()
        self._after_edit("Edit properties", before)
        if rebuild:
            self._populate_properties()

    def close_property_dialog(self) -> None:
        dialog = self._props_dialog
        self._props_dialog = None
        self._props_host_frame = self.props_frame
        if dialog is not None:
            try:
                if dialog.winfo_exists():
                    dialog.destroy()
            except tk.TclError:
                pass
        if self.winfo_exists():
            self._populate_properties()
        callback = self.on_property_dialog_closed
        self.on_property_dialog_closed = None
        if callback is not None:
            callback()

    def open_property_dialog(self, center_on_screen: bool = False) -> None:
        if not self.selected:
            self._populate_properties()
            return
        if self._props_dialog is not None:
            try:
                self._props_dialog.destroy()
            except Exception:
                pass
            self._props_dialog = None
        dialog = tk.Toplevel(self)
        dialog.title("Map Element Properties")
        dialog.transient(self)
        dialog.minsize(320, 240)
        frame = ttk.Frame(dialog, padding=8)
        frame.pack(fill=tk.BOTH, expand=True)
        footer = ttk.Frame(dialog, padding=(8, 0, 8, 8))
        footer.pack(fill=tk.X)
        self._props_dialog = dialog
        self._props_host_frame = frame
        self._populate_properties()
        position_key = self._property_kind
        dialog.title(
            {
                "vertices": "Vertex Properties",
                "lines": "Linedef Properties",
                "sectors": "Sector Properties",
                "things": "Thing Properties",
            }.get(position_key, "Map Element Properties")
        )
        dialog.update_idletasks()
        width = max(340, dialog.winfo_reqwidth())
        height = max(280, min(760, dialog.winfo_reqheight()))
        positions = self.editor.prefs.get("property_dialog_positions", {})
        saved_position = (
            positions.get(position_key) if isinstance(positions, dict) else None
        )
        x = y = None
        if (
            isinstance(saved_position, (list, tuple))
            and len(saved_position) == 2
        ):
            try:
                x = int(saved_position[0])
                y = int(saved_position[1])
            except (TypeError, ValueError):
                x = y = None
        try:
            if x is not None and y is not None:
                x, y = _clamp_dialog_position(dialog, x, y, width, height)
            elif center_on_screen:
                x, y = _screen_centered_position(dialog, width, height)
            else:
                x = self.winfo_rootx() + 80
                y = self.winfo_rooty() + 80
            dialog.geometry(f"{width}x{height}+{x}+{y}")
        except Exception:
            x = y = None

        position_state = {
            "baseline": None,
            "last": (x, y) if x is not None and y is not None else None,
            "moved": False,
        }

        def on_configure(event) -> None:
            if event.widget is not dialog:
                return
            try:
                position = (dialog.winfo_x(), dialog.winfo_y())
            except tk.TclError:
                return
            position_state["last"] = position
            baseline = position_state["baseline"]
            if baseline is None:
                return
            if (
                abs(position[0] - baseline[0]) > 3
                or abs(position[1] - baseline[1]) > 3
            ):
                position_state["moved"] = True

        def capture_position_baseline() -> None:
            if not dialog.winfo_exists():
                return
            try:
                baseline = (dialog.winfo_x(), dialog.winfo_y())
            except tk.TclError:
                return
            position_state["baseline"] = baseline
            position_state["last"] = baseline

        def remember_position() -> None:
            if not position_state["moved"] or position_state["last"] is None:
                return
            current = (
                self.editor.prefs.get("property_dialog_positions", {})
            )
            if not isinstance(current, dict):
                current = {}
            current[position_key] = [
                int(position_state["last"][0]),
                int(position_state["last"][1]),
            ]
            self.editor.prefs.set("property_dialog_positions", current)
            self.editor.prefs.save()

        def on_destroy(event) -> None:
            if event.widget is not dialog:
                return
            remember_position()
            if self._props_dialog is dialog:
                self._props_dialog = None
                self._props_host_frame = self.props_frame

        ttk.Button(
            footer, text="Close", command=self.close_property_dialog
        ).pack(side=tk.RIGHT)
        dialog.protocol("WM_DELETE_WINDOW", self.close_property_dialog)
        dialog.bind("<Escape>", lambda _event: self.close_property_dialog())
        dialog.bind("<Configure>", on_configure, add="+")
        dialog.bind("<Destroy>", on_destroy)
        dialog.after(150, capture_position_baseline)
        dialog.focus_set()


    # ------------------------------------------------------------------- save

    def _existing_node_lumps(self, group: MapGroup) -> Dict[str, bytes]:
        result: Dict[str, bytes] = {}
        for name in NODE_LUMP_NAMES:
            index = group.lump_index(name)
            if index is not None:
                result[name] = self.wad_tab.wad.lumps[index].data
        return result

    def save_map(self, build_nodes: bool = False) -> bool:
        group = self._find_group()
        if group is None:
            messagebox.showerror(
                "Save Map",
                f"Map marker {self.marker_name} no longer exists in the WAD.",
                parent=self,
            )
            return False
        repairs = self.map.repair_references()
        if repairs:
            self._invalidate()
            self._render()
            self._notify_map_changed()
            self.editor.set_status(
                f"Repaired {repairs} stale map reference(s) before saving"
            )
        try:
            element_lumps = write_doom_map(self.map)
        except MapFormatError as exc:
            messagebox.showerror("Save Map", str(exc), parent=self)
            return False
        if build_nodes:
            if self.node_builder is None:
                messagebox.showerror(
                    "Build Nodes",
                    "No node builder is configured or found on PATH. "
                    "Set one in options.cfg (node_builder_path).",
                    parent=self,
                )
                return False
            self.editor.set_status("Building nodes...")
            self.update_idletasks()
            try:
                result = self.node_builder.build_node_lumps(
                    self.marker_name,
                    element_lumps,
                    self._existing_node_lumps(group),
                )
            except MapError as exc:
                messagebox.showerror("Build Nodes", str(exc), parent=self)
                self.editor.set_status("Node building failed")
                return False
            element_lumps.update(result.node_lumps)
            self._warned_nodes = True
        geometry_changed = self.map_undo.is_modified
        if (
            not build_nodes
            and geometry_changed
            and not self._warned_nodes
            and (
                group.has_lump("NODES")
                or group.has_lump("SSECTORS")
                or group.has_lump("SEGS")
                or group.has_lump("BLOCKMAP")
            )
        ):
            self._warned_nodes = True
            messagebox.showwarning(
                "Save Map",
                "The map geometry has changed, but node lumps were kept as-is.\n\n"
                "The map may not render correctly in a source port until you "
                "rebuild nodes with an external node builder (Build Nodes).",
                parent=self,
            )
        try:
            replace_map_group(
                self.wad_tab.wad,
                group,
                element_lumps,
                marker_name=self.marker_name,
                description=f"Save map {self.marker_name}",
            )
        except (MapError, ValueError, IndexError) as exc:
            messagebox.showerror("Save Map", str(exc), parent=self)
            return False
        self.map_undo.mark_saved()
        if build_nodes:
            self.node_data_stale = False
        self.wad_tab.refresh()
        self.wad_tab._after_edit(
            f"Saved map {self.marker_name} into the WAD",
            invalidate_resources=False,
        )
        self.editor.refresh_tab_title(self)
        if build_nodes:
            self._notify_map_changed()
        return True

    def save_with_nodes(self) -> bool:
        if not self.save_map(build_nodes=True):
            return False
        return self.wad_tab.save()

    def save(self) -> bool:
        if not self.save_map(build_nodes=False):
            return False
        return self.wad_tab.save()

    def save_as(self) -> bool:
        if not self.save_map(build_nodes=False):
            return False
        return self.wad_tab.save_as()

    def request_close(self) -> bool:
        if not self.map_undo.is_modified:
            return True
        answer = messagebox.askyesnocancel(
            "Unsaved Map",
            f"Apply changes to map {self.marker_name} into the WAD before closing?",
            parent=self,
        )
        if answer is None:
            return False
        if answer:
            return self.save_map()
        return True
