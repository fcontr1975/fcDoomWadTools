"""Read-only first-person 3D preview.

The primary path renders full-window OpenGL directly into the Tk canvas via a
GLX context. If OpenGL/GLX is unavailable, a pygame software fallback draws an
image into the same canvas. The Tk main loop remains in control and rendering
pauses when the tab is not mapped.
"""

from __future__ import annotations

import math
import time
import tkinter as tk
from tkinter import simpledialog, ttk
from typing import Dict, List, Optional, Set, Tuple

from PIL import Image, ImageTk

from .actions import ACTION_BY_ID, display_chord
from ..core.gfx.flat import Flat
from ..core.gfx.patch import Patch
from ..core.maps.geometry import split_linedef
from ..core.maps.model import MapLinedef, MapSector, MapSet, MapThing, texture_name
from ..core.maps.triangulate import classify_polygon_loops, triangulate_with_holes
from ..core.palette import PaletteSet
from ..resources import ResourceManager
from .map3d_pick import VisualPickScene, VisualSurface
from .mouse_capture import MouseCapture
from .viewers import ViewerTab

try:
    import pygame  # type: ignore
except Exception:  # pragma: no cover - optional dependency
    pygame = None  # type: ignore

try:
    from .map3d_renderer import DoomRenderer  # type: ignore
except Exception:  # pragma: no cover - optional dependency
    DoomRenderer = None  # type: ignore

try:
    from .map3d_gl import (  # type: ignore
        GLMapRenderer,
        GLXContext,
        OPENGL_AVAILABLE,
        clear_texture_cache,
    )
except Exception:  # pragma: no cover - optional dependency
    GLMapRenderer = None  # type: ignore
    GLXContext = None  # type: ignore
    OPENGL_AVAILABLE = False
    clear_texture_cache = None  # type: ignore

PYGAME_AVAILABLE = pygame is not None
MAP3D_AVAILABLE = PYGAME_AVAILABLE or OPENGL_AVAILABLE

RGB = Tuple[int, int, int]
NEAR = 0.5
EYE_HEIGHT = 41
VIEW_DISTANCE = 4096
HIGHLIGHT_RGB = (1.0, 0.67, 0.0)
SELECTION_RGB = (1.0, 0.25, 0.0)
PITCH_LIMIT = 1.5533430342749532  # 89 degrees
MOUSE_LOOK_SCALE = 0.002
MOVE_CAMERA_RATIO = 0.25
VISUAL_HOLD_ACTIONS = {
    "visual.forward": "w",
    "visual.backward": "s",
    "visual.strafe_left": "a",
    "visual.strafe_right": "d",
    "visual.move_up": "moveup",
    "visual.move_down": "movedown",
    "visual.orbit": "orbit",
}


def _snap_int(value: int, grid: int) -> int:
    if grid <= 1:
        return int(value)
    return int(round(value / grid) * grid)


def _rgb_from_hex(value: str) -> Tuple[float, float, float]:
    try:
        color = value.lstrip("#")
        if len(color) != 6:
            raise ValueError
        return tuple(int(color[index:index + 2], 16) / 255.0 for index in (0, 2, 4))
    except (TypeError, ValueError):
        return HIGHLIGHT_RGB


class WallPiece:
    __slots__ = ("points", "color", "distance")

    def __init__(self, points: List[Tuple[float, float, float]], color: RGB, distance: float):
        self.points = points
        self.color = color
        self.distance = distance


class FlatSurface:
    __slots__ = ("polygon", "z", "color", "distance", "ceiling")

    def __init__(self, polygon, z, color: RGB, distance: float, ceiling: bool):
        self.polygon = polygon
        self.z = z
        self.color = color
        self.distance = distance
        self.ceiling = ceiling


class Map3DTab(ViewerTab):
    INTERNAL_SIZE = (320, 200)

    def __init__(self, parent, editor, wad_tab, map_tab) -> None:
        super().__init__(parent, editor, wad_tab, f"{map_tab.marker_name} (3D)")
        self.map_tab = map_tab
        self.resources: ResourceManager = editor.resources
        self.palettes = self.resources.palette_set(wad_tab.wad)
        self.map: MapSet = map_tab.map
        self.pick_scene: Optional[VisualPickScene] = None
        self.highlight_surface: Optional[VisualSurface] = None
        self.selected_surfaces: Set[VisualSurface] = set()
        self.selected_keys: Set[Tuple] = set()
        self.camera_x = 0.0
        self.camera_y = 0.0
        self.camera_z = 64.0
        self.yaw = 0.0
        self.pitch = 0.0
        self.sync_cameras = bool(editor.prefs.get("visual_sync_cameras", True))
        pending_sync = bool(
            getattr(map_tab, "_pending_visual_sync", False)
        )
        self.sync_selection = bool(
            editor.prefs.get("visual_sync_selection", False)
        ) ^ pending_sync
        try:
            map_tab._pending_visual_sync = False
        except Exception:
            pass
        self.invert_y = bool(editor.prefs.get("visual_invert_y", False))
        self.mouse_speed = float(editor.prefs.get("visual_mouse_speed", 500))
        self.mouse_sens_x = float(editor.prefs.get("visual_mouse_sens_x", 4))
        self.mouse_sens_y = float(editor.prefs.get("visual_mouse_sens_y", 4))
        self.move_speed = float(editor.prefs.get("visual_move_speed", 600))
        self.view_distance = float(editor.prefs.get("visual_view_distance", 3000))
        self.show_highlight = bool(editor.prefs.get("visual_show_highlight", True))
        self.highlight_rgb = _rgb_from_hex(
            editor.prefs.get("visual_highlight_color", "#ffac00")
        )
        self.highlight_alpha = float(
            editor.prefs.get("visual_highlight_alpha", 0.42)
        )
        self.selection_rgb = _rgb_from_hex(
            editor.prefs.get("visual_selection_color", "#ff4000")
        )
        self.selection_alpha = float(
            editor.prefs.get("visual_selection_alpha", 0.32)
        )
        self.show_things = int(editor.prefs.get("visual_thing_visibility", 2))
        self.full_brightness = bool(editor.prefs.get("visual_full_brightness", False))
        self.auto_clear_selection = bool(
            editor.prefs.get("visual_auto_clear_selection", False)
        )
        self.keys = set()
        self._bound_movement_keys: Dict[str, str] = {}
        self._last_mouse: Optional[Tuple[int, int]] = None
        self._orbit_center: Optional[Tuple[float, float, float]] = None
        self._orbit_radius = 0.0
        self.mouse_capture = MouseCapture()
        self._capture_active = False
        self._capture_desired = True
        self._pointer_inside = True
        self._last_tick_time = time.monotonic()
        self._copied_texture: Optional[str] = None
        self._copied_offsets: Optional[Tuple[int, int]] = None
        self._thing_clipboard: Optional[List[Tuple[int, int, int, int, int]]] = None
        self._property_clipboard: Optional[dict] = None
        self._left_down = False
        self._left_surface: Optional[VisualSurface] = None
        self._left_start: Optional[Tuple[int, int]] = None
        self._left_drag_active = False
        self._left_drag_before: Optional[dict] = None
        self._left_initial_offsets: Dict[Tuple, Tuple[int, int]] = {}
        self._after_id: Optional[str] = None
        self._photo: Optional[ImageTk.PhotoImage] = None
        self._render_surface = None
        self._render_image = None
        self._renderer = None
        self._gl_context = None
        self._gl_renderer = None
        self._gl_texture_cache = {}
        self._gl_attempted = False
        self._image_item = None
        self._sector_polygons: Dict[MapSector, List[List[Tuple[int, int]]]] = {}
        self._wall_front: Dict[int, List[WallPiece]] = {}
        self._wall_back: Dict[int, List[WallPiece]] = {}
        self._flats: List[FlatSurface] = []
        self._color_cache: Dict[Tuple[str, str], RGB] = {}
        self._texture_width_cache: Dict[str, int] = {}
        self._running = True
        self._status = ""
        self._info = ""

        self._build_ui()
        self._create_renderer()
        self._prepare_geometry()
        self._rebuild_pick_scene()
        self._sync_selection_from_map()
        self._spawn_camera()
        map_tab.add_map_listener(self._on_map_changed)
        self.bind("<Map>", self._on_tab_shown)
        self.bind("<Unmap>", lambda _event: self._release_mouse())
        try:
            self.winfo_toplevel().bind(
                "<Deactivate>", lambda _event: self._release_mouse(), add="+"
            )
            self.winfo_toplevel().bind(
                "<Activate>", lambda _event: self.after(50, self._try_capture), add="+"
            )
        except Exception:
            pass
        self.after_idle(self._tick)
        self.after(50, self._try_capture)

    def auto_capture_mouse(self) -> None:
        """Request fly-mode mouse capture for this 3D tab."""
        if not self._running or not self.winfo_exists():
            return
        self._capture_desired = True
        self.after(30, self._try_capture)

    def _on_tab_shown(self, _event=None) -> None:
        """Auto-capture the mouse whenever this 3D tab becomes visible."""
        self.auto_capture_mouse()

    def _create_renderer(self) -> None:
        if self._renderer is not None:
            self._renderer.close()
        self._renderer = None
        if DoomRenderer is None or self.map_tab.node_data_stale:
            return
        group = self.map_tab._find_group()
        if group is None:
            return
        try:
            renderer = DoomRenderer(
                self.wad_tab.wad,
                group,
                self.map,
                self.resources,
                self.palettes,
            )
        except Exception:
            return
        if renderer.valid:
            self._renderer = renderer
        else:
            renderer.close()

    def _setup_gl(self) -> None:
        if self._gl_attempted:
            return
        if not self.canvas.winfo_ismapped():
            return
        self._gl_attempted = True
        if (
            not OPENGL_AVAILABLE
            or GLMapRenderer is None
            or GLXContext is None
        ):
            return
        try:
            context = GLXContext(self.canvas)
        except Exception:
            return
        self._gl_context = context
        self._rebuild_gl_renderer()
        if self._gl_renderer is None:
            try:
                context.close()
            except Exception:
                pass
            self._gl_context = None
            return
        self._render_surface = None
        self._render_image = None
        self._photo = None
        if self._image_item is not None:
            self.canvas.itemconfigure(self._image_item, image="")
        self.editor.set_status("OpenGL 3D view ready")

    def _rebuild_gl_renderer(self) -> None:
        if self._gl_context is None:
            return
        group = self.map_tab._find_group()
        if group is None:
            self._gl_renderer = None
            self._clear_gl_texture_cache()
            try:
                self._gl_context.close()
            except Exception:
                pass
            self._gl_context = None
            self._gl_attempted = True
            return
        try:
            self._gl_context.make_current()
            if self._gl_renderer is not None:
                self._gl_renderer.close()
                self._gl_renderer = None
            self._gl_renderer = GLMapRenderer(
                self.wad_tab.wad,
                group,
                self.map,
                self.resources,
                self.palettes,
                use_bsp=not self.map_tab.node_data_stale,
                texture_cache=self._gl_texture_cache,
            )
        except Exception:
            self._gl_renderer = None
            self._clear_gl_texture_cache()
            try:
                self._gl_context.close()
            except Exception:
                pass
            self._gl_context = None
            self._gl_attempted = True

    def _clear_gl_texture_cache(self) -> None:
        if not self._gl_texture_cache:
            return
        if self._gl_context is not None:
            try:
                self._gl_context.make_current()
            except Exception:
                pass
        if clear_texture_cache is not None:
            try:
                clear_texture_cache(self._gl_texture_cache)
            except Exception:
                pass
        self._gl_texture_cache.clear()

    def _rebuild_pick_scene(self) -> None:
        try:
            self.pick_scene = VisualPickScene(self.map)
        except Exception:
            self.pick_scene = None
            self.selected_surfaces = set()
            self.highlight_surface = None
            return
        selected: Set[VisualSurface] = set()
        for key in self.selected_keys:
            surface = self.pick_scene.by_key.get(key)
            if surface is not None:
                selected.add(surface)
        self.selected_surfaces = selected
        if self.highlight_surface is not None:
            self.highlight_surface = self.pick_scene.by_key.get(
                self.highlight_surface.key
            )

    def reload_preferences(self) -> None:
        prefs = self.editor.prefs
        self.sync_cameras = bool(prefs.get("visual_sync_cameras", True))
        self.sync_selection = bool(prefs.get("visual_sync_selection", False))
        self.invert_y = bool(prefs.get("visual_invert_y", False))
        self.show_highlight = bool(prefs.get("visual_show_highlight", True))
        self.highlight_rgb = _rgb_from_hex(
            prefs.get("visual_highlight_color", "#ffac00")
        )
        self.highlight_alpha = float(prefs.get("visual_highlight_alpha", 0.42))
        self.selection_rgb = _rgb_from_hex(
            prefs.get("visual_selection_color", "#ff4000")
        )
        self.selection_alpha = float(prefs.get("visual_selection_alpha", 0.32))
        self.auto_clear_selection = bool(
            prefs.get("visual_auto_clear_selection", False)
        )
        self.mouse_speed = float(prefs.get("visual_mouse_speed", 500))
        self.mouse_sens_x = float(prefs.get("visual_mouse_sens_x", 4))
        self.mouse_sens_y = float(prefs.get("visual_mouse_sens_y", 4))
        self.move_speed = float(prefs.get("visual_move_speed", 600))
        self.view_distance = float(prefs.get("visual_view_distance", 3000))
        self._refresh_key_hints()

    def _refresh_key_hints(self) -> None:
        actions = self.editor.keybindings
        def binding(action_id: str) -> str:
            return display_chord(actions.binding_for(ACTION_BY_ID[action_id]))

        self.key_hint_label.configure(
            text=(
                f"{binding('visual.forward')}/{binding('visual.strafe_left')}/"
                f"{binding('visual.backward')}/{binding('visual.strafe_right')} move  "
                f"{binding('visual.capture_mouse')} capture/release  Shift run  "
                f"T things  H highlight  B fullbright  C clear  wheel raise"
            )
        )

    def _on_map_changed(self, mapset) -> None:
        self.map = mapset
        self.palettes = self.resources.palette_set(self.wad_tab.wad)
        if self._gl_context is not None:
            self._prepare_sector_polygons()
            self._rebuild_gl_renderer()
        else:
            self._prepare_geometry()
            self._gl_attempted = False
        if self._gl_renderer is None:
            if self._gl_context is None:
                self._prepare_geometry()
            self._create_renderer()
        self._rebuild_pick_scene()
        self.editor.set_status(
            f"3D view synced with {self.map.marker_name} map"
        )

    def _overlay_layers(self):
        if not self.show_highlight or self.pick_scene is None:
            return []
        layers = []
        selected = [
            surface for surface in self.selected_surfaces if surface is not None
        ]
        if selected:
            triangles = self.pick_scene.geometry_for_overlay(selected)
            if triangles:
                layers.append((triangles, self.selection_rgb, self.selection_alpha))
        highlight = self.highlight_surface
        if highlight is not None and highlight not in self.selected_surfaces:
            layers.append((highlight.triangles, self.highlight_rgb, self.highlight_alpha))
        return layers

    def _render_gl(self) -> None:
        if self._gl_renderer is None or self._gl_context is None:
            return
        width = max(1, self.canvas.winfo_width())
        height = max(1, self.canvas.winfo_height())
        if width < 2 or height < 2:
            return
        try:
            self._gl_context.make_current()
            self._gl_renderer.render(
                width,
                height,
                self.camera_x,
                self.camera_y,
                self.camera_z,
                self.yaw,
                self.pitch,
                fullbright=self.full_brightness,
            )
            try:
                self._gl_renderer.draw_overlays(
                    width,
                    height,
                    self.camera_x,
                    self.camera_y,
                    self.camera_z,
                    self.yaw,
                    self.pitch,
                    self._overlay_layers(),
                )
            except Exception:
                pass
            try:
                self._gl_renderer.draw_crosshair(width, height)
            except Exception:
                pass
            self._gl_context.swap()
        except Exception:
            try:
                self._gl_renderer.close()
            except Exception:
                pass
            self._clear_gl_texture_cache()
            try:
                self._gl_context.close()
            except Exception:
                pass
            self._gl_renderer = None
            self._gl_context = None
            self._render_image = None
            self._render_surface = None
            self._prepare_geometry()
            self._create_renderer()
            return
        mode = "fly"
        self.status_label.configure(
            text=(
                f"{mode} | OpenGL {width}x{height} | {self._status} | "
                f"{self._info} | {self._selection_info()} | "
                f"yaw {math.degrees(self.yaw):.0f} "
                f"pitch {math.degrees(self.pitch):.0f}"
            )
        )

    def _build_ui(self) -> None:
        toolbar = ttk.Frame(self)
        toolbar.pack(side=tk.TOP, fill=tk.X, padx=4, pady=3)
        self.key_hint_label = ttk.Label(
            toolbar,
            text="",
        )
        self.key_hint_label.pack(side=tk.LEFT)
        self._refresh_key_hints()
        ttk.Button(toolbar, text="2D Map", command=self._return_to_2d).pack(
            side=tk.RIGHT, padx=2
        )
        ttk.Button(toolbar, text="Refresh", command=self.refresh).pack(
            side=tk.RIGHT, padx=2
        )
        ttk.Button(toolbar, text="Reset View", command=self.reset_camera).pack(
            side=tk.RIGHT, padx=2
        )
        self.canvas = tk.Canvas(
            self,
            background="#000000",
            highlightthickness=0,
            takefocus=True,
        )
        self.canvas.pack(fill=tk.BOTH, expand=True)
        self._image_item = self.canvas.create_image(0, 0, anchor=tk.NW)
        self.status_label = ttk.Label(
            self, text="", anchor=tk.W, relief=tk.SUNKEN, padding=(6, 2)
        )
        self.status_label.pack(side=tk.BOTTOM, fill=tk.X)

        self.canvas.bind("<Configure>", lambda _event: self._present())
        self.canvas.bind("<KeyPress>", self._on_key_press)
        self.canvas.bind("<KeyRelease>", self._on_key_release)
        self.canvas.bind("<Motion>", self._on_mouse_look)
        self.canvas.bind("<Enter>", self._on_pointer_enter)
        self.canvas.bind("<Leave>", self._on_pointer_leave)
        self.canvas.bind("<ButtonPress-1>", self._on_left_press)
        self.canvas.bind("<B1-Motion>", self._on_left_motion)
        self.canvas.bind("<ButtonRelease-1>", self._on_left_release)
        self.canvas.bind("<ButtonPress-3>", self._on_right_press)
        self.canvas.bind("<ButtonPress-2>", self._on_middle_press)
        self.canvas.bind("<MouseWheel>", self._on_wheel)
        self.canvas.bind("<Button-4>", self._on_wheel)
        self.canvas.bind("<Button-5>", self._on_wheel)
        self.canvas.bind("<FocusOut>", lambda _event: self.keys.clear())

    # ------------------------------------------------------------- geometry

    def _average_patch_color(self, patch: Optional[Patch], palette: PaletteSet) -> RGB:
        if patch is None or patch.width <= 0 or patch.height <= 0:
            return (128, 128, 128)
        colors = palette.palette(0)
        total_r = total_g = total_b = count = 0
        for index, opaque in enumerate(patch.mask):
            if not opaque:
                continue
            r, g, b = colors[patch.pixels[index] & 0xFF]
            total_r += r
            total_g += g
            total_b += b
            count += 1
        if count == 0:
            return (128, 128, 128)
        return (total_r // count, total_g // count, total_b // count)

    def _average_flat_color(self, flat: Optional[Flat], palette: PaletteSet) -> RGB:
        if flat is None or not flat.pixels:
            return (128, 128, 128)
        colors = palette.palette(0)
        total_r = total_g = total_b = 0
        for index in flat.pixels:
            r, g, b = colors[index & 0xFF]
            total_r += r
            total_g += g
            total_b += b
        count = len(flat.pixels)
        return (total_r // count, total_g // count, total_b // count)

    def _apply_light(self, color: RGB, light: int) -> RGB:
        shade = max(0.2, min(1.35, (light + 32) / 224))
        return (
            max(0, min(255, int(color[0] * shade))),
            max(0, min(255, int(color[1] * shade))),
            max(0, min(255, int(color[2] * shade))),
        )

    def _wall_color(self, texture: str, light: int, kind: str = "texture") -> RGB:
        if not texture or texture == "-":
            return (255, 0, 255)
        if texture.upper() == "F_SKY1":
            return (46, 78, 130)
        key = (kind, texture.upper())
        base = self._color_cache.get(key)
        if base is None:
            if kind == "flat":
                flat = self.resources.flat_image(self.wad_tab.wad, texture)
                base = self._average_flat_color(flat, self.palettes)
            else:
                patch = self.resources.composite_texture(self.wad_tab.wad, texture)
                if patch is None:
                    return (255, 0, 255)
                base = self._average_patch_color(patch, self.palettes)
            self._color_cache[key] = base
        return self._apply_light(base, light)

    def _pieces_for_side(
        self, line: MapLinedef, side, near_sector: MapSector, other_sector: Optional[MapSector]
    ) -> List[WallPiece]:
        if side is None or near_sector is None:
            return []
        x1, y1 = line.v1.x, line.v1.y
        x2, y2 = line.v2.x, line.v2.y
        near_floor = near_sector.floor_height
        near_ceil = near_sector.ceiling_height
        pieces: List[WallPiece] = []
        distance = math.hypot((x1 + x2) / 2 - self.camera_x, (y1 + y2) / 2 - self.camera_y)
        if other_sector is None:
            color = self._wall_color(
                side.middle,
                near_sector.light,
            )
            if near_ceil > near_floor:
                pieces.append(
                    WallPiece(
                        [(x1, y1, near_floor), (x2, y2, near_floor), (x2, y2, near_ceil), (x1, y1, near_ceil)],
                        color,
                        distance,
                    )
                )
            return pieces
        if other_sector.floor_height > near_floor:
            color = self._wall_color(side.lower, near_sector.light)
            pieces.append(
                WallPiece(
                    [
                        (x1, y1, near_floor),
                        (x2, y2, near_floor),
                        (x2, y2, other_sector.floor_height),
                        (x1, y1, other_sector.floor_height),
                    ],
                    color,
                    distance,
                )
            )
        if other_sector.ceiling_height < near_ceil:
            color = self._wall_color(side.upper, near_sector.light)
            pieces.append(
                WallPiece(
                    [
                        (x1, y1, other_sector.ceiling_height),
                        (x2, y2, other_sector.ceiling_height),
                        (x2, y2, near_ceil),
                        (x1, y1, near_ceil),
                    ],
                    color,
                    distance,
                )
            )
        if side.middle not in ("", "-"):
            color = self._wall_color(side.middle, near_sector.light)
            pieces.append(
                WallPiece(
                    [
                        (x1, y1, near_floor),
                        (x2, y2, near_floor),
                        (x2, y2, near_ceil),
                        (x1, y1, near_ceil),
                    ],
                    color,
                    distance,
                )
            )
        return pieces

    def _prepare_sector_polygons(self) -> None:
        self._sector_polygons.clear()
        for sector in self.map.sectors:
            polygons = self.map.sector_polygons(sector)
            if polygons:
                self._sector_polygons[sector] = polygons

    def _prepare_geometry(self) -> None:
        self._sector_polygons.clear()
        self._wall_front.clear()
        self._wall_back.clear()
        self._flats.clear()
        self._color_cache.clear()
        for sector in self.map.sectors:
            polygons = self.map.sector_polygons(sector)
            if polygons:
                self._sector_polygons[sector] = polygons
                floor_color = self._wall_color(
                    sector.floor_texture, sector.light, "flat"
                )
                ceiling_color = self._wall_color(
                    sector.ceiling_texture, sector.light, "flat"
                )
                for outer, holes in classify_polygon_loops(polygons):
                    for polygon in triangulate_with_holes(outer, holes):
                        cx = sum(point[0] for point in polygon) / len(polygon)
                        cy = sum(point[1] for point in polygon) / len(polygon)
                        distance = math.hypot(
                            cx - self.camera_x, cy - self.camera_y
                        )
                        self._flats.append(
                            FlatSurface(
                                list(polygon), sector.floor_height,
                                floor_color, distance, False,
                            )
                        )
                        self._flats.append(
                            FlatSurface(
                                list(polygon), sector.ceiling_height,
                                ceiling_color, distance, True,
                            )
                        )
        for line in self.map.linedefs:
            if line.front is not None and line.front.sector is not None:
                other = line.back.sector if line.back is not None else None
                self._wall_front[line.id] = self._pieces_for_side(
                    line, line.front, line.front.sector, other
                )
            if line.back is not None and line.back.sector is not None:
                other = line.front.sector if line.front is not None else None
                self._wall_back[line.id] = self._pieces_for_side(
                    line, line.back, line.back.sector, other
                )

    def _spawn_camera(self) -> None:
        """UDB camera sync: start at the 2D cursor/view centre, not the player."""
        if not self.map.sectors:
            self.camera_x = self.camera_y = 0.0
            self.camera_z = EYE_HEIGHT
            return
        self._sync_selection_to_map()
        if not self.sync_cameras:
            start = next(
                (thing for thing in self.map.things if thing.type == 32000),
                None,
            )
            if start is not None:
                sector = self._sector_at(start.x, start.y)
                floor = float(sector.floor_height) if sector is not None else 0.0
                self.camera_x = float(start.x)
                self.camera_y = float(start.y)
                self.camera_z = floor + EYE_HEIGHT
                self.yaw = math.radians(start.angle) + math.pi
                self.pitch = 0.0
                self._status = (
                    f"3D camera thing | x {self.camera_x:.0f} "
                    f"y {self.camera_y:.0f} z {self.camera_z:.0f}"
                )
                return
        min_x, min_y, max_x, max_y = self.map.bounds()
        center_x = (min_x + max_x) / 2.0
        center_y = (min_y + max_y) / 2.0
        point = getattr(self.map_tab, "_last_world", None)
        if point is None:
            point = (center_x, center_y)
        point_x, point_y = point
        sector = self._sector_at(point_x, point_y)
        if sector is None:
            # Pick the sector on the correct side of the nearest linedef.
            nearest = None
            nearest_distance = float("inf")
            for line in self.map.linedefs:
                dx = line.v2.x - line.v1.x
                dy = line.v2.y - line.v1.y
                length_sq = dx * dx + dy * dy
                if length_sq <= 0:
                    continue
                t = ((point_x - line.v1.x) * dx + (point_y - line.v1.y) * dy) / length_sq
                t = max(0.0, min(1.0, t))
                px = line.v1.x + t * dx
                py = line.v1.y + t * dy
                distance = math.hypot(px - point_x, py - point_y)
                if distance < nearest_distance:
                    nearest_distance = distance
                    nearest = line
            if nearest is not None:
                side = (nearest.v2.x - nearest.v1.x) * (point_y - nearest.v1.y) - \
                    (nearest.v2.y - nearest.v1.y) * (point_x - nearest.v1.x)
                sidedef = nearest.front if side < 0 else nearest.back
                if sidedef is not None:
                    sector = sidedef.sector
        if sector is None:
            sector = self.map.sectors[0]
            polygons = self._sector_polygons.get(sector)
            if polygons and polygons[0]:
                polygon = polygons[0]
                point_x = sum(point[0] for point in polygon) / len(polygon)
                point_y = sum(point[1] for point in polygon) / len(polygon)
        height = sector.ceiling_height - sector.floor_height
        if height < EYE_HEIGHT:
            camera_z = sector.floor_height + max(16.0, height / 2.0)
        else:
            camera_z = sector.floor_height + EYE_HEIGHT
        camera_z = min(camera_z, sector.ceiling_height - 4)
        self.camera_x = float(point_x)
        self.camera_y = float(point_y)
        self.camera_z = float(camera_z)
        self.pitch = 0.0
        self._status = (
            f"x {self.camera_x:.0f} y {self.camera_y:.0f} z {self.camera_z:.0f}"
        )

    def _sector_at(self, x: float, y: float) -> Optional[MapSector]:
        return self.map.sector_at(x, y)

    def refresh(self) -> None:
        if self._renderer is not None:
            self._renderer.close()
            self._renderer = None
        self.map = self.map_tab.map
        self.palettes = self.resources.palette_set(self.wad_tab.wad)
        if self._gl_context is not None:
            self._prepare_sector_polygons()
            self._clear_gl_texture_cache()
            self._rebuild_gl_renderer()
        else:
            self._prepare_geometry()
            self._gl_attempted = False
        if self._gl_renderer is None:
            if self._gl_context is None:
                self._prepare_geometry()
            self._create_renderer()
        self._rebuild_pick_scene()
        self._spawn_camera()
        self.editor.set_status(f"3D view refreshed for {self.map.marker_name}")

    def reset_camera(self) -> None:
        self._spawn_camera()

    # ------------------------------------------------------------ projection

    def _camera_space(self, point: Tuple[float, float, float]):
        x, y, z = point
        dx = x - self.camera_x
        dy = y - self.camera_y
        dz = z - self.camera_z
        cy = math.cos(self.yaw)
        sy = math.sin(self.yaw)
        rx = dx * cy + dy * sy
        ry = dx * sy - dy * cy
        cp = math.cos(self.pitch)
        sp = math.sin(self.pitch)
        forward = rx * cp + dz * sp
        right = ry
        up = -rx * sp + dz * cp
        return forward, right, up

    def _clip_near(self, space_points):
        if not space_points:
            return []
        result = []
        count = len(space_points)
        for index in range(count):
            current = space_points[index]
            following = space_points[(index + 1) % count]
            current_inside = current[0] >= NEAR
            following_inside = following[0] >= NEAR
            if current_inside:
                result.append(current)
            if current_inside != following_inside:
                t = (NEAR - current[0]) / (following[0] - current[0])
                result.append(
                    (
                        NEAR,
                        current[1] + (following[1] - current[1]) * t,
                        current[2] + (following[2] - current[2]) * t,
                    )
                )
        return result

    def _project(self, points_world, width: int, height: int):
        space = [self._camera_space(point) for point in points_world]
        clipped = self._clip_near(space)
        if len(clipped) < 3:
            return None
        focal = width / 2
        projected = []
        for forward, right, up in clipped:
            if forward <= 0:
                continue
            x = width / 2 + (right / forward) * focal
            y = height / 2 - (up / forward) * focal
            projected.append((x, y))
        if len(projected) < 3:
            return None
        return projected

    # ---------------------------------------------------------------- render

    def _tick(self) -> None:
        if not self._running:
            return
        try:
            if self.winfo_ismapped():
                self._update_movement()
                if (
                    self._gl_renderer is None
                    and not self._gl_attempted
                    and self.canvas.winfo_ismapped()
                ):
                    self._setup_gl()
                if self._gl_renderer is not None:
                    self._render_gl()
                else:
                    self._render_frame()
                    self._present()
        finally:
            delay = 8 if self._gl_renderer is not None and self.winfo_ismapped() else 20
            self._after_id = self.after(delay, self._tick)

    def _camera_direction(self) -> Tuple[float, float, float]:
        cp = math.cos(self.pitch)
        return (math.cos(self.yaw) * cp, math.sin(self.yaw) * cp, math.sin(self.pitch))

    def _pointer_direction(self, x: int, y: int) -> Tuple[float, float, float]:
        width = max(1, self.canvas.winfo_width())
        height = max(1, self.canvas.winfo_height())
        focal_x = max(1.0, height * (2.0 / 3.0))
        focal_y = max(1.0, height * 0.8)
        dx = (x - width / 2.0) / focal_x
        dy = (height / 2.0 - y) / focal_y
        forward = self._camera_direction()
        right = (math.sin(self.yaw), -math.cos(self.yaw), 0.0)
        up = (
            right[1] * forward[2] - right[2] * forward[1],
            right[2] * forward[0] - right[0] * forward[2],
            right[0] * forward[1] - right[1] * forward[0],
        )
        direction = (
            forward[0] + right[0] * dx + up[0] * dy,
            forward[1] + right[1] * dx + up[1] * dy,
            forward[2] + right[2] * dx + up[2] * dy,
        )
        length = math.sqrt(direction[0] ** 2 + direction[1] ** 2 + direction[2] ** 2)
        if length <= 1e-9:
            return self._camera_direction()
        return (direction[0] / length, direction[1] / length, direction[2] / length)

    def _aim_direction(self) -> Tuple[float, float, float]:
        if (
            not self._capture_active
            and self._last_mouse is not None
            and self._pointer_inside
        ):
            return self._pointer_direction(*self._last_mouse)
        return self._camera_direction()

    def _update_target(self) -> None:
        if self.pick_scene is None:
            self.highlight_surface = None
            return
        direction = self._aim_direction()
        allowed = None if self.show_things else {"floor", "ceiling", "upper", "lower", "middle"}
        result = self.pick_scene.pick(
            (self.camera_x, self.camera_y, self.camera_z),
            direction,
            self.view_distance * 0.98,
            allowed,
        )
        if (
            result.surface is not None
            and result.surface.kind == "thing"
            and result.surface.thing is not None
            and not self.map_tab._thing_visible(result.surface.thing)
        ):
            result.surface = None
        self.highlight_surface = result.surface
        if result.surface is None:
            self._info = ""
            return
        surface = result.surface
        target_sector = surface.sector
        if surface.kind == "thing":
            info = surface.thing
            target_sector = (
                self.map.sector_at(info.x, info.y) if info is not None else None
            )
            self._info = f"Thing {info.type if info is not None else '?'}"
        elif surface.kind in ("floor", "ceiling"):
            sector = surface.sector
            self._info = f"{surface.kind} | {surface.texture} | light {sector.light}"
        else:
            line = surface.line
            index = self.map.linedefs.index(line) if line in self.map.linedefs else -1
            self._info = (
                f"Linedef {index} {surface.part} | {surface.texture} | "
                f"light {surface.light}"
            )
        sector_label = (
            f"Sector {self.map.sectors.index(target_sector)} | "
            if target_sector in self.map.sectors
            else ""
        )
        self._info = f"{sector_label}{self._info}"

    def _update_movement(self) -> None:
        now = time.monotonic()
        delta = max(0.0, min(0.1, now - self._last_tick_time))
        self._last_tick_time = now
        speed = self.move_speed * delta
        if "Shift_L" in self.keys or "Shift_R" in self.keys:
            speed *= 2.0
        forward = 0.0
        strafe = 0.0
        vertical = 0.0
        if "w" in self.keys:
            forward += 1.0
        if "s" in self.keys:
            forward -= 1.0
        if "d" in self.keys:
            strafe += 1.0
        if "a" in self.keys:
            strafe -= 1.0
        if "moveup" in self.keys:
            vertical += 1.0
        if "movedown" in self.keys:
            vertical -= 1.0
        direction = self._camera_direction()
        right = (math.sin(self.yaw), -math.cos(self.yaw), 0.0)
        dx = (direction[0] * forward + right[0] * strafe) * speed
        dy = (direction[1] * forward + right[1] * strafe) * speed
        dz = (direction[2] * forward + vertical) * speed
        if dx or dy or dz:
            self.camera_x += dx
            self.camera_y += dy
            self.camera_z += dz
        self._status = (
            f"x {self.camera_x:.0f} y {self.camera_y:.0f} z {self.camera_z:.0f}"
        )
        if not self._left_down:
            self._update_target()

    def _render_frame(self) -> None:
        if pygame is None:
            return
        width, height = self.INTERNAL_SIZE
        if self._renderer is not None:
            try:
                self._render_image = self._renderer.render(
                    width,
                    height,
                    self.camera_x,
                    self.camera_y,
                    self.camera_z,
                    self.yaw,
                    self.pitch,
                )
                self._render_surface = None
                return
            except Exception:
                self._renderer.close()
                self._renderer = None
                self._render_image = None
                self._prepare_geometry()
        self._render_image = None
        surface = pygame.Surface((width, height))
        surface.fill((20, 24, 34))
        surfaces: List[Tuple[float, List[Tuple[float, float]], RGB, str]] = []

        for flat_surface in self._flats:
            cx = sum(point[0] for point in flat_surface.polygon) / len(flat_surface.polygon)
            cy = sum(point[1] for point in flat_surface.polygon) / len(flat_surface.polygon)
            distance = math.hypot(cx - self.camera_x, cy - self.camera_y)
            if distance > VIEW_DISTANCE:
                continue
            points = [(x, y, flat_surface.z) for x, y in flat_surface.polygon]
            projected = self._project(points, width, height)
            if projected is None:
                continue
            surfaces.append((distance, projected, flat_surface.color, "flat"))

        for line in self.map.linedefs:
            x1, y1 = line.v1.x, line.v1.y
            x2, y2 = line.v2.x, line.v2.y
            cross = (x2 - x1) * (self.camera_y - y1) - (y2 - y1) * (self.camera_x - x1)
            if abs(cross) < 0.001:
                continue
            pieces = self._wall_front.get(line.id) if cross < 0 else self._wall_back.get(line.id)
            if not pieces:
                continue
            for piece in pieces:
                cx = sum(point[0] for point in piece.points) / 4
                cy = sum(point[1] for point in piece.points) / 4
                distance = math.hypot(cx - self.camera_x, cy - self.camera_y)
                if distance > VIEW_DISTANCE:
                    continue
                projected = self._project(piece.points, width, height)
                if projected is None:
                    continue
                screen_bbox = (
                    min(point[0] for point in projected),
                    min(point[1] for point in projected),
                    max(point[0] for point in projected),
                    max(point[1] for point in projected),
                )
                if (
                    screen_bbox[2] < 0
                    or screen_bbox[0] > width
                    or screen_bbox[3] < 0
                    or screen_bbox[1] > height
                ):
                    continue
                surfaces.append((distance, projected, piece.color, "wall"))

        surfaces.sort(key=lambda item: item[0], reverse=True)
        flats = [entry for entry in surfaces if entry[3] == "flat"]
        walls = [entry for entry in surfaces if entry[3] == "wall"]
        for _distance, points, color, _kind in flats:
            if len(points) < 3:
                continue
            try:
                pygame.draw.polygon(surface, color, points)
            except Exception:
                continue
        for _distance, points, color, _kind in walls:
            if len(points) < 3:
                continue
            try:
                pygame.draw.polygon(surface, color, points)
                if color == (255, 0, 255):
                    pygame.draw.polygon(surface, (0, 0, 0), points, width=1)
            except Exception:
                continue

        pygame.draw.line(surface, (220, 220, 220), (width // 2 - 5, height // 2), (width // 2 + 5, height // 2))
        pygame.draw.line(surface, (220, 220, 220), (width // 2, height // 2 - 5), (width // 2, height // 2 + 5))
        self._render_surface = surface

    def _present(self) -> None:
        if pygame is None:
            return
        if self._render_image is not None:
            image = self._render_image
        elif self._render_surface is not None:
            width, height = self._render_surface.get_size()
            data = pygame.image.tostring(self._render_surface, "RGB")
            image = Image.frombytes("RGB", (width, height), data)
        else:
            return
        canvas_width = max(1, self.canvas.winfo_width())
        canvas_height = max(1, self.canvas.winfo_height())
        if canvas_width > 1 and canvas_height > 1:
            image = image.resize((canvas_width, canvas_height), Image.Resampling.BILINEAR)
        self._photo = ImageTk.PhotoImage(image)
        self.canvas.itemconfigure(self._image_item, image=self._photo)
        mode = "fly"
        renderer = "textured BSP" if self._renderer is not None else "solid fallback"
        self.status_label.configure(
            text=f"{mode} | {renderer} | {self._status} | {self._info} | "
                 f"{self._selection_info()} | "
                 f"yaw {math.degrees(self.yaw):.0f} pitch {math.degrees(self.pitch):.0f}"
        )

    # ----------------------------------------------------------------- input

    @staticmethod
    def _mods(event) -> int:
        return int(getattr(event, "state", 0))

    def _place_things_at_cursor(self) -> None:
        things = self._selected_thing_objects()
        if not things or self.pick_scene is None:
            self.editor.set_status("Select or target one or more things first")
            return
        result = self.pick_scene.pick(
            (self.camera_x, self.camera_y, self.camera_z),
            self._aim_direction(),
            self.view_distance * 0.98,
        )
        if result.surface is None:
            self.editor.set_status("Cannot place things: no surface targeted")
            return
        anchor = things[0]
        dx = int(round(result.point[0] - anchor.x))
        dy = int(round(result.point[1] - anchor.y))
        before = self.map.to_state()
        for thing in things:
            thing.x += dx
            thing.y += dy
        self._apply_visual_edit("Place thing(s) at cursor", before)

    def _sync_selection_from_map(self) -> None:
        if not self.sync_selection or self.pick_scene is None:
            return
        keys: Set[Tuple] = set()
        view_mode = getattr(self.map_tab, "view_mode", "normal")
        for item in self.map_tab.selected:
            if isinstance(item, MapSector):
                if view_mode == "ceilings":
                    keys.add(("ceiling", item.id))
                elif view_mode == "floors":
                    keys.add(("floor", item.id))
                else:
                    keys.add(("floor", item.id))
                    keys.add(("ceiling", item.id))
            elif isinstance(item, MapLinedef):
                for side_is_front in (True, False):
                    for part in ("upper", "middle", "lower"):
                        keys.add((part, item.id, side_is_front))
            elif isinstance(item, MapThing):
                keys.add(("thing", item.id))
        selected = {
            self.pick_scene.by_key[key]
            for key in keys
            if key in self.pick_scene.by_key
        }
        self.selected_surfaces = selected
        self.selected_keys = {surface.key for surface in selected}

    def _sync_selection_to_map(self) -> None:
        if not self.sync_selection:
            return
        selected: Set[object] = set()
        for surface in self.selected_surfaces:
            if surface.thing is not None:
                selected.add(surface.thing)
            elif surface.kind in ("floor", "ceiling") and surface.sector is not None:
                selected.add(surface.sector)
            elif surface.line is not None:
                selected.add(surface.line)
        self.map_tab.selected = selected
        self.map_tab.selection_order = list(selected)
        for sector in [item for item in selected if isinstance(item, MapSector)]:
            self.map_tab._sync_sector_boundary_selection([sector])
        self.map_tab._populate_properties()
        self.map_tab._render()

    def _selection_info(self) -> str:
        if not self.selected_surfaces:
            return ""
        sidedefs = 0
        floors = 0
        ceilings = 0
        things = 0
        for surface in self.selected_surfaces:
            if surface.kind == "floor":
                floors += 1
            elif surface.kind == "ceiling":
                ceilings += 1
            elif surface.kind == "thing":
                things += 1
            elif surface.side is not None:
                sidedefs += 1
        parts = []
        if sidedefs:
            parts.append(f"{sidedefs} sidedefs")
        if floors:
            parts.append(f"{floors} floor" + ("s" if floors != 1 else ""))
        if ceilings:
            parts.append(
                f"{ceilings} ceiling" + ("s" if ceilings != 1 else "")
            )
        if things:
            parts.append(f"{things} thing" + ("s" if things != 1 else ""))
        return ", ".join(parts) + " selected" if parts else ""

    def _surface_targets(self) -> List[VisualSurface]:
        targets = [surface for surface in self.selected_surfaces if surface is not None]
        if not targets and self.highlight_surface is not None:
            targets = [self.highlight_surface]
        return targets

    def _clear_visual_selection(self) -> None:
        self.selected_surfaces.clear()
        self.selected_keys.clear()

    def _select_surface(self, surface: Optional[VisualSurface], mods: int) -> None:
        if surface is None:
            return
        shift = bool(mods & 0x0001)
        control = bool(mods & 0x0004)
        alt = bool(mods & 0x0008)
        if (
            self.auto_clear_selection
            and not shift
            and not control
            and surface not in self.selected_surfaces
        ):
            self._clear_visual_selection()
        if (shift or control) and self.pick_scene is not None:
            found = self.pick_scene.flood_select(
                surface, shift, control, self.selected_surfaces if alt else set()
            )
        else:
            found = [surface]
        for item in found:
            if item in self.selected_surfaces:
                self.selected_surfaces.remove(item)
                self.selected_keys.discard(item.key)
            else:
                self.selected_surfaces.add(item)
                self.selected_keys.add(item.key)

    def _apply_visual_edit(self, description: str, before: dict) -> None:
        # The edits have already happened in place; push the undo snapshot and
        # let MapTab rebuild/rerender and notify this tab.
        self.map_tab._after_edit(description, before)

    def _change_height(self, delta: int) -> None:
        targets = self._surface_targets()
        if not targets:
            return
        before = self.map.to_state()
        changed = False
        floors = {
            surface.sector
            for surface in targets
            if surface.kind == "floor" and surface.sector is not None
        }
        ceilings = {
            surface.sector
            for surface in targets
            if surface.kind == "ceiling" and surface.sector is not None
        }
        for sector in floors:
            sector.floor_height = max(
                -32768, min(sector.ceiling_height, sector.floor_height + delta)
            )
            changed = True
        for sector in ceilings:
            sector.ceiling_height = max(
                sector.floor_height, min(32767, sector.ceiling_height + delta)
            )
            changed = True
        # Doom binary things have no Z coordinate; UDB ignores height actions
        # for non-UDMF things.
        if changed:
            self.map_tab.node_data_stale = True
            self._apply_visual_edit("Change surface height", before)

    def _change_brightness(self, up: bool) -> None:
        targets = self._surface_targets()
        if not targets:
            return
        before = self.map.to_state()
        levels = [0, 8, 16, 24, 32, 40, 48, 56, 64, 72, 80, 88, 96, 104, 112,
                  120, 128, 136, 144, 152, 160, 168, 176, 184, 192, 200, 208,
                  216, 224, 232, 240, 248, 255]
        changed = False
        sectors = {
            surface.sector
            for surface in targets
            if surface.sector is not None
        }
        for sector in sectors:
            if up:
                candidates = [value for value in levels if value > sector.light]
                sector.light = candidates[0] if candidates else 255
            else:
                candidates = [value for value in levels if value < sector.light]
                sector.light = candidates[-1] if candidates else 0
            changed = True
        if changed:
            self._apply_visual_edit("Change brightness", before)

    def _change_to_nearest(
        self, up: bool, within_selection: bool = False
    ) -> None:
        targets = self._surface_targets()
        before = self.map.to_state()
        changed = False
        if within_selection:
            for kind in ("floor", "ceiling"):
                matching = [
                    surface for surface in targets
                    if surface.kind == kind and surface.sector is not None
                ]
                if len(matching) < 2:
                    continue
                values = [
                    (
                        surface.sector.floor_height
                        if kind == "floor"
                        else surface.sector.ceiling_height
                    )
                    for surface in matching
                ]
                target = max(values) if up else min(values)
                for surface in matching:
                    sector = surface.sector
                    if kind == "floor":
                        sector.floor_height = min(target, sector.ceiling_height)
                    else:
                        sector.ceiling_height = max(target, sector.floor_height)
                changed = True
            if changed:
                self.map_tab.node_data_stale = True
                self._apply_visual_edit("Change height to selection edge", before)
            return
        seen: Set[Tuple[str, int]] = set()
        for surface in targets:
            sector = surface.sector
            if sector is None:
                continue
            if surface.kind not in ("floor", "ceiling"):
                continue
            seen_key = (surface.kind, sector.id)
            if seen_key in seen:
                continue
            seen.add(seen_key)
            candidates = []
            for line in sector.lines:
                for side in (line.front, line.back):
                    if side is None or side.sector is None or side.sector is sector:
                        continue
                    other = side.sector
                    value = other.floor_height if surface.kind == "floor" else other.ceiling_height
                    candidates.append(value)
            if not candidates:
                continue
            if up:
                higher = [value for value in candidates if value > surface.plane + 0.5]
                if higher:
                    target = min(higher)
                    if surface.kind == "floor":
                        sector.floor_height = min(target, sector.ceiling_height)
                    else:
                        sector.ceiling_height = max(target, sector.floor_height)
                    changed = True
            else:
                lower = [value for value in candidates if value < surface.plane - 0.5]
                if lower:
                    target = max(lower)
                    if surface.kind == "floor":
                        sector.floor_height = min(target, sector.ceiling_height)
                    else:
                        sector.ceiling_height = max(target, sector.floor_height)
                    changed = True
        if changed:
            self.map_tab.node_data_stale = True
            self._apply_visual_edit("Change height to nearest", before)

    def _delete_visual(self) -> None:
        targets = self._surface_targets()
        if not targets:
            return
        before = self.map.to_state()
        changed = False
        for surface in list(targets):
            if surface.kind == "thing" and surface.thing is not None:
                self.map.remove_thing(surface.thing)
                changed = True
            elif surface.kind == "floor" and surface.sector is not None:
                surface.sector.floor_texture = "-"
                changed = True
            elif surface.kind == "ceiling" and surface.sector is not None:
                surface.sector.ceiling_texture = "-"
                changed = True
            elif surface.side is not None:
                if surface.part == "upper":
                    surface.side.upper = "-"
                elif surface.part == "lower":
                    surface.side.lower = "-"
                elif surface.part == "middle":
                    surface.side.middle = "-"
                changed = True
        if changed:
            self._clear_visual_selection()
            self.map_tab.node_data_stale = True
            self._apply_visual_edit("Delete visual elements", before)

    def _insert_thing(self) -> None:
        hit = None
        if self.highlight_surface is not None and self.pick_scene is not None:
            result = self.pick_scene.pick(
                (self.camera_x, self.camera_y, self.camera_z),
                self._aim_direction(),
                self.view_distance * 0.98,
            )
            if result.surface is not None:
                hit = result.point
        if hit is None:
            self.editor.set_status("Cannot insert a thing: no surface targeted")
            return
        grid = int(self.map_tab.grid_size)
        x = int(round(hit[0]))
        y = int(round(hit[1]))
        if self.map_tab.snap_to_grid:
            x = _snap_int(x, grid)
            y = _snap_int(y, grid)
        before = self.map.to_state()
        thing = self.map.new_thing(x, y, 0, 1, 7)
        self.map_tab._after_edit("Insert thing", before)
        self.selected_surfaces = {
            surface for surface in self.selected_surfaces if surface.kind != "thing"
        }
        self.selected_keys = {surface.key for surface in self.selected_surfaces}
        self.highlight_surface = None
        self.editor.set_status(f"Inserted thing {thing.type} at ({x}, {y})")
        if bool(self.editor.prefs.get("map_edit_new_thing", True)):
            self._capture_desired = False
            self._release_mouse()
            self.map_tab.selected = {thing}
            self.map_tab.selection_order = [thing]
            self.map_tab._populate_properties()
            self.map_tab.open_property_dialog(center_on_screen=True)

    def split_linedef_visual(self) -> None:
        if self.pick_scene is None:
            return
        result = self.pick_scene.pick(
            (self.camera_x, self.camera_y, self.camera_z),
            self._aim_direction(),
            self.view_distance * 0.98,
            {"upper", "middle", "lower"},
        )
        surface = result.surface
        if surface is None or surface.line is None:
            self.editor.set_status("Must be pointing at a wall to split a linedef")
            return
        line = surface.line
        x1, y1 = line.v1.x, line.v1.y
        x2, y2 = line.v2.x, line.v2.y
        dx = x2 - x1
        dy = y2 - y1
        length_sq = dx * dx + dy * dy
        if length_sq <= 1e-9:
            self.editor.set_status("Cannot split a zero-length linedef")
            return
        t = (
            (result.point[0] - x1) * dx + (result.point[1] - y1) * dy
        ) / length_sq
        t = max(0.0, min(1.0, t))
        split_x = int(round(x1 + t * dx))
        split_y = int(round(y1 + t * dy))
        if (split_x, split_y) in (
            (line.v1.x, line.v1.y),
            (line.v2.x, line.v2.y),
        ):
            self.editor.set_status(
                "Cannot split linedef: there is already a vertex here"
            )
            return
        before = self.map.to_state()
        result_split = split_linedef(self.map, line, split_x, split_y)
        if result_split is None:
            self.editor.set_status("Cannot split linedef")
            return
        self.map_tab.node_data_stale = True
        self.map_tab._after_edit("Split linedef (visual mode)", before)
        self.editor.set_status(
            f"Split linedef at ({split_x}, {split_y})"
        )

    def select_opposite_surfaces(self) -> None:
        if self.pick_scene is None:
            return
        targets = self._surface_targets()
        if not targets:
            self.editor.set_status("No target surface to select the opposite of")
            return
        keys: List[Tuple] = []
        for surface in targets:
            if surface.kind == "floor" and surface.sector is not None:
                keys.append(("ceiling", surface.sector.id))
            elif surface.kind == "ceiling" and surface.sector is not None:
                keys.append(("floor", surface.sector.id))
            elif (
                surface.kind == "middle"
                and surface.line is not None
                and surface.line.front is not None
                and surface.line.back is not None
            ):
                keys.append(
                    ("middle", surface.line.id, not surface.side_is_front)
                )
        added = 0
        for key in keys:
            opposite = self.pick_scene.by_key.get(key)
            if opposite is None or opposite in self.selected_surfaces:
                continue
            self.selected_surfaces.add(opposite)
            self.selected_keys.add(opposite.key)
            added += 1
        if added:
            self._sync_selection_to_map()
            self.editor.set_status(f"Selected {added} opposite surface(s)")
        else:
            self.editor.set_status("No opposite surfaces to select")

    def _move_things(self, forward: int, strafe: int, step: int) -> None:
        things = [
            surface.thing
            for surface in self._surface_targets()
            if surface.kind == "thing" and surface.thing is not None
        ]
        if not things:
            return
        # Camera-relative grid movement, like UDB's thing arrow actions.
        cy = math.cos(self.yaw)
        sy = math.sin(self.yaw)
        dx = (cy * forward + sy * strafe) * step
        dy = (sy * forward - cy * strafe) * step
        before = self.map.to_state()
        for thing in things:
            thing.x += int(round(dx))
            thing.y += int(round(dy))
        self._apply_visual_edit("Move thing(s)", before)

    def _move_texture(self, dx: int, dy: int) -> None:
        targets = self._surface_targets()
        if not targets:
            return
        before = self.map.to_state()
        changed = False
        sides = {surface.side for surface in targets if surface.side is not None}
        for side in sides:
            side.offset_x += dx
            side.offset_y += dy
            changed = True
        if changed:
            self._apply_visual_edit("Move texture offsets", before)

    def _reset_textures(self) -> None:
        targets = self._surface_targets()
        if not targets:
            return
        before = self.map.to_state()
        changed = False
        for surface in targets:
            if surface.side is not None:
                surface.side.offset_x = 0
                surface.side.offset_y = 0
                changed = True
            elif surface.kind in ("floor", "ceiling"):
                pass
        if changed:
            self._apply_visual_edit("Reset texture offsets", before)

    def _toggle_unpegged(self, bit: int) -> None:
        targets = self._surface_targets()
        lines = {surface.line for surface in targets if surface.line is not None}
        if not lines:
            return
        before = self.map.to_state()
        for line in lines:
            line.flags ^= bit
        self.map_tab.node_data_stale = True
        self._apply_visual_edit("Toggle unpegged flag", before)

    def _look_through_thing(self) -> None:
        things = [
            surface.thing
            for surface in self._surface_targets()
            if surface.kind == "thing" and surface.thing is not None
        ]
        if len(things) != 1:
            self.editor.set_status("Select exactly one thing to look through it")
            return
        thing = things[0]
        sector = self._sector_at(thing.x, thing.y)
        floor = float(sector.floor_height) if sector is not None else 0.0
        self.camera_x = float(thing.x)
        self.camera_y = float(thing.y)
        self.camera_z = floor + max(41.0, 41.0)
        self.yaw = math.radians(thing.angle)
        self.pitch = 0.0

    def _open_properties(self) -> None:
        targets = self._surface_targets()
        if not targets:
            return
        selected: set = set()
        for surface in targets:
            if surface.thing is not None:
                selected.add(surface.thing)
            elif surface.sector is not None and surface.kind in ("floor", "ceiling"):
                selected.add(surface.sector)
            elif surface.line is not None:
                selected.add(surface.line)
        if selected:
            was_fly = self._capture_desired or self._capture_active
            self._capture_desired = False
            self._release_mouse()
            self.map_tab.selected = selected
            self.map_tab.selection_order = list(selected)
            self.map_tab._populate_properties()
            keep_resume = was_fly or (
                self.map_tab._props_dialog is not None
                and self.map_tab.on_property_dialog_closed is not None
            )
            self.map_tab.on_property_dialog_closed = (
                self._resume_fly_after_properties if keep_resume else None
            )
            self.map_tab.open_property_dialog(center_on_screen=True)

    def _resume_fly_after_properties(self) -> None:
        if not self.winfo_exists():
            return
        self._capture_desired = True
        self.after(100, self._try_capture)

    def _texture_width(self, name: str) -> int:
        key = texture_name(name).upper()
        cached = self._texture_width_cache.get(key)
        if cached is not None:
            return cached
        width = 64
        try:
            patch = self.resources.composite_texture(self.wad_tab.wad, key)
            if patch is not None and patch.width > 0:
                width = int(patch.width)
        except Exception:
            pass
        self._texture_width_cache[key] = width
        return width

    def _wall_neighbours(self, surface: VisualSurface) -> List[VisualSurface]:
        if self.pick_scene is None or surface.line is None or surface.side is None:
            return []
        result: List[VisualSurface] = []
        for vertex in (surface.line.v1, surface.line.v2):
            for line in vertex.lines:
                if line is surface.line:
                    continue
                for side_is_front, side in ((True, line.front), (False, line.back)):
                    if side is None:
                        continue
                    candidate = self.pick_scene.by_key.get(
                        (surface.part, line.id, side_is_front)
                    )
                    if candidate is None:
                        continue
                    if candidate.texture.upper() != surface.texture.upper():
                        continue
                    if candidate.sector is not surface.sector and candidate.sector is not None:
                        # Keep neighbouring walls in the same sector chain.
                        continue
                    if candidate not in result:
                        result.append(candidate)
        return result

    def _auto_align(self, kind: str) -> None:
        targets = [
            surface
            for surface in self._surface_targets()
            if surface.line is not None and surface.side is not None
        ]
        if not targets:
            return
        before = self.map.to_state()
        if kind in ("y", "both"):
            for surface in targets:
                surface.side.offset_y = 0
        if kind in ("x", "both"):
            visited: Set[Tuple] = set()
            for seed in targets:
                if seed.key in visited:
                    continue
                queue = [seed]
                visited.add(seed.key)
                while queue:
                    current = queue.pop(0)
                    if current.side is None or current.line is None:
                        continue
                    for neighbour in self._wall_neighbours(current):
                        if neighbour.key in visited:
                            continue
                        visited.add(neighbour.key)
                        queue.append(neighbour)
                        shared = None
                        for vertex in (current.line.v1, current.line.v2):
                            if vertex is neighbour.line.v1 or vertex is neighbour.line.v2:
                                shared = vertex
                                break
                        if shared is None or current.side is None or neighbour.side is None:
                            continue
                        # Base texture coordinate of both surfaces at the
                        # shared vertex, ignoring offsets.
                        def base_at(surface: VisualSurface) -> float:
                            length = math.hypot(
                                surface.line.v2.x - surface.line.v1.x,
                                surface.line.v2.y - surface.line.v1.y,
                            )
                            at_end = shared in (surface.line.v1, surface.line.v2) and (
                                (surface.line.v2 is shared and surface.side_is_front)
                                or (surface.line.v1 is shared and not surface.side_is_front)
                            )
                            return length if at_end else 0.0

                        def coord_at(surface: VisualSurface) -> float:
                            return base_at(surface) + surface.side.offset_x

                        reference = coord_at(current)
                        neighbour.side.offset_x = int(
                            round(reference - base_at(neighbour))
                        )
        self.map_tab.node_data_stale = True
        self._apply_visual_edit("Auto-align textures", before)

    def _copy_properties(self) -> None:
        targets = self._surface_targets()
        if not targets:
            return
        surface = targets[0]
        if surface.side is not None:
            side = surface.side
            line = surface.line
            self._property_clipboard = {
                "kind": "wall",
                "upper": side.upper,
                "lower": side.lower,
                "middle": side.middle,
                "offset_x": side.offset_x,
                "offset_y": side.offset_y,
                "flags": line.flags if line is not None else 0,
                "special": line.special if line is not None else 0,
                "tag": line.tag if line is not None else 0,
            }
        elif surface.sector is not None:
            sector = surface.sector
            self._property_clipboard = {
                "kind": "sector",
                "floor_height": sector.floor_height,
                "ceiling_height": sector.ceiling_height,
                "floor_texture": sector.floor_texture,
                "ceiling_texture": sector.ceiling_texture,
                "light": sector.light,
                "special": sector.special,
                "tag": sector.tag,
            }
        elif surface.thing is not None:
            thing = surface.thing
            self._property_clipboard = {
                "kind": "thing",
                "angle": thing.angle,
                "type": thing.type,
                "flags": thing.flags,
            }
        if self._property_clipboard:
            self.editor.set_status("Copied properties")

    def _paste_properties(self) -> None:
        clipboard = self._property_clipboard
        if not clipboard:
            return
        targets = self._surface_targets()
        if not targets:
            return
        before = self.map.to_state()
        changed = False
        kind = clipboard.get("kind")
        for surface in targets:
            if kind == "wall" and surface.side is not None:
                side = surface.side
                side.upper = clipboard["upper"]
                side.lower = clipboard["lower"]
                side.middle = clipboard["middle"]
                side.offset_x = clipboard["offset_x"]
                side.offset_y = clipboard["offset_y"]
                if surface.line is not None:
                    surface.line.flags = clipboard["flags"]
                    surface.line.special = clipboard["special"]
                    surface.line.tag = clipboard["tag"]
                changed = True
            elif kind == "sector" and surface.sector is not None:
                sector = surface.sector
                sector.floor_height = clipboard["floor_height"]
                sector.ceiling_height = clipboard["ceiling_height"]
                sector.floor_texture = clipboard["floor_texture"]
                sector.ceiling_texture = clipboard["ceiling_texture"]
                sector.light = clipboard["light"]
                sector.special = clipboard["special"]
                sector.tag = clipboard["tag"]
                changed = True
            elif kind == "thing" and surface.thing is not None:
                surface.thing.angle = clipboard["angle"]
                surface.thing.type = clipboard["type"]
                surface.thing.flags = clipboard["flags"]
                changed = True
        if changed:
            self.map_tab.node_data_stale = True
            self._apply_visual_edit("Paste properties", before)

    def _selected_thing_objects(self) -> List:
        return [
            surface.thing
            for surface in self._surface_targets()
            if surface.kind == "thing" and surface.thing is not None
        ]

    def _copy_things(self) -> None:
        things = self._selected_thing_objects()
        if not things:
            return
        self._thing_clipboard = [
            (thing.x, thing.y, thing.angle, thing.type, thing.flags)
            for thing in things
        ]
        self.editor.set_status(f"Copied {len(things)} thing(s)")

    def _cut_things(self) -> None:
        things = self._selected_thing_objects()
        if not things:
            return
        self._copy_things()
        before = self.map.to_state()
        for thing in things:
            self.map.remove_thing(thing)
        self._clear_visual_selection()
        self._apply_visual_edit("Cut thing(s)", before)

    def _paste_things(self) -> None:
        clipboard = self._thing_clipboard
        if not clipboard:
            return
        if self.pick_scene is None:
            return
        result = self.pick_scene.pick(
            (self.camera_x, self.camera_y, self.camera_z),
            self._aim_direction(),
            self.view_distance * 0.98,
        )
        if result.surface is None:
            self.editor.set_status("Cannot paste things: no surface targeted")
            return
        cx = sum(record[0] for record in clipboard) / len(clipboard)
        cy = sum(record[1] for record in clipboard) / len(clipboard)
        dx = int(round(result.point[0] - cx))
        dy = int(round(result.point[1] - cy))
        before = self.map.to_state()
        created = []
        for x, y, angle, thing_type, flags in clipboard:
            created.append(
                self.map.new_thing(x + dx, y + dy, angle, thing_type, flags)
            )
        self.selected_surfaces.clear()
        self.selected_keys = {("thing", thing.id) for thing in created}
        self._apply_visual_edit("Paste thing(s)", before)
        self.editor.set_status(f"Pasted {len(created)} thing(s)")

    def _on_key_press(self, event) -> Optional[str]:
        original_key = str(event.keysym).lower()
        action, translated = self.editor.keybindings.translate_event(
            event, "visual3d"
        )
        if action is None:
            if self.editor.keybindings.is_unbound_default(event, "visual3d"):
                return "break"
            global_action = self.editor.keybindings.action_for_event(
                event, "global"
            )
            if global_action is not None:
                self.editor.invoke_key_action(global_action)
                return "break"
        elif action.handler is not None:
            self.editor.invoke_key_action(action, self)
            return "break"
        elif translated is not None:
            event = translated
        key = event.keysym
        mods = self._mods(event)
        ctrl = bool(mods & 0x0004)
        shift = bool(mods & 0x0001)
        alt = bool(mods & 0x0008)
        lowered = key.lower()
        if key == "Delete":
            self._delete_visual()
            return "break"
        if key == "Insert":
            self._insert_thing()
            return "break"
        if key in ("Page_Up", "Prior"):
            self._change_to_nearest(True, within_selection=ctrl)
            return "break"
        if key in ("Page_Down", "Next"):
            self._change_to_nearest(False, within_selection=ctrl)
            return "break"
        if key == "c" and not ctrl and not shift and not alt:
            self._clear_visual_selection()
            return "break"
        if key == "c" and ctrl and not shift and not alt:
            targets = self._surface_targets()
            if targets:
                surface = targets[0]
                if surface.side is not None:
                    if surface.part == "upper":
                        self._copied_texture = surface.side.upper
                    elif surface.part == "lower":
                        self._copied_texture = surface.side.lower
                    else:
                        self._copied_texture = surface.side.middle
                elif surface.kind == "floor" and surface.sector is not None:
                    self._copied_texture = surface.sector.floor_texture
                elif surface.kind == "ceiling" and surface.sector is not None:
                    self._copied_texture = surface.sector.ceiling_texture
                if self._copied_texture:
                    self.editor.set_status(
                        f"Copied texture {self._copied_texture}"
                    )
            self._copy_things()
            return "break"
        if key == "c" and shift and not ctrl and not alt:
            targets = self._surface_targets()
            if targets and targets[0].side is not None:
                side = targets[0].side
                self._copied_offsets = (side.offset_x, side.offset_y)
                self.editor.set_status(
                    f"Copied texture offsets {side.offset_x}, {side.offset_y}"
                )
            return "break"
        if key == "v" and shift and not ctrl and not alt:
            if self._copied_offsets is None:
                self.editor.set_status("No copied texture offsets")
                return "break"
            targets = self._surface_targets()
            sides = {
                surface.side for surface in targets if surface.side is not None
            }
            if not sides:
                return "break"
            before = self.map.to_state()
            for side in sides:
                side.offset_x, side.offset_y = self._copied_offsets
            self._apply_visual_edit("Paste texture offsets", before)
            return "break"
        if key == "a" and ctrl and shift and not alt:
            self._copy_properties()
            return "break"
        if key == "v" and ctrl and alt:
            self._paste_properties()
            return "break"
        if key == "v" and ctrl and shift and not alt:
            self._paste_properties()
            return "break"
        if key == "a" and ctrl and shift and not alt:
            self._auto_align("both")
            return "break"
        if key == "a" and ctrl and not shift and not alt:
            self._auto_align("x")
            return "break"
        if key == "a" and shift and not ctrl and not alt:
            self._auto_align("y")
            return "break"
        if key == "a" and not ctrl and not shift and not alt:
            self._auto_align("x")
            return "break"
        if key == "t" and not ctrl and not shift and not alt:
            self.show_things = (self.show_things + 1) % 3
            self.editor.prefs.set("visual_thing_visibility", self.show_things)
            labels = {0: "OFF", 1: "SPRITE ONLY", 2: "ON"}
            self.editor.set_status(
                f"Thing visibility is now {labels[self.show_things]}"
            )
            return "break"
        if key == "h" and not ctrl and not shift and not alt:
            self.show_highlight = not self.show_highlight
            self.editor.prefs.set("visual_show_highlight", self.show_highlight)
            self.editor.set_status(
                f"Highlight is now {'ON' if self.show_highlight else 'OFF'}"
            )
            return "break"
        if key == "b" and not ctrl and not shift and not alt:
            self.full_brightness = not self.full_brightness
            self.editor.prefs.set("visual_full_brightness", self.full_brightness)
            self.editor.set_status(
                f"Full brightness is now {'ON' if self.full_brightness else 'OFF'}"
            )
            return "break"
        if key == "u" and not ctrl and not shift and not alt:
            self._toggle_unpegged(8)
            return "break"
        if key == "l" and not ctrl and not shift and not alt:
            self._toggle_unpegged(16)
            return "break"
        if key == "y" and not ctrl and not shift and not alt:
            self._look_through_thing()
            return "break"
        if key == "r" and not ctrl and shift and not alt:
            self._reset_textures()
            return "break"
        if key == "x" and ctrl and not shift and not alt:
            self._cut_things()
            return "break"
        if key == "v" and ctrl and not shift and not alt:
            self._paste_things()
            return "break"
        if key == "F9" and ctrl:
            self._capture_desired = False
            self._release_mouse()
            self.map_tab.test_map_from_position(
                self.camera_x,
                self.camera_y,
                int(round(math.degrees(self.yaw))) % 360,
            )
            return "break"
        if key == "g" and ctrl and shift and not alt:
            self._capture_desired = False
            self._release_mouse()
            text = simpledialog.askstring(
                "Go To Coordinates",
                "Enter X,Y map coordinates:",
                parent=self,
            )
            if text:
                try:
                    parts = [
                        part
                        for part in text.replace(";", ",").replace(" ", ",").split(",")
                        if part.strip()
                    ]
                    x = float(parts[0])
                    y = float(parts[1])
                except (ValueError, IndexError):
                    self.editor.set_status("Invalid coordinates")
                else:
                    self.camera_x = x
                    self.camera_y = y
                    sector = self._sector_at(x, y)
                    self.camera_z = (
                        float(sector.floor_height + 54)
                        if sector is not None
                        else self.camera_z
                    )
            return "break"
        if key == "z" and ctrl:
            self.map_tab.undo()
            return "break"
        if key == "y" and ctrl:
            self.map_tab.redo()
            return "break"
        if key in ("Left", "Right", "Up", "Down"):
            step = 1
            if shift:
                step = 8
            elif ctrl:
                step = int(self.map_tab.grid_size)
            if key == "Left":
                self._move_texture(-step, 0)
                self._move_things(0, -1, int(self.map_tab.grid_size))
            elif key == "Right":
                self._move_texture(step, 0)
                self._move_things(0, 1, int(self.map_tab.grid_size))
            elif key == "Up":
                self._move_texture(0, step)
                self._move_things(1, 0, int(self.map_tab.grid_size))
            else:
                self._move_texture(0, -step)
                self._move_things(-1, 0, int(self.map_tab.grid_size))
            return "break"
        physical_key = key.lower() if len(key) == 1 else key
        stored_key = (
            VISUAL_HOLD_ACTIONS.get(action.action_id, physical_key)
            if action is not None
            else physical_key
        )
        self.keys.add(stored_key)
        if action is not None and action.action_id in VISUAL_HOLD_ACTIONS:
            self._bound_movement_keys[original_key] = stored_key
        return "break"

    def _on_key_release(self, event) -> Optional[str]:
        original_key = str(event.keysym).lower()
        mapped_key = self._bound_movement_keys.pop(original_key, None)
        if mapped_key is None:
            action, translated = self.editor.keybindings.translate_event(
                event, "visual3d"
            )
            if action is not None and action.action_id in VISUAL_HOLD_ACTIONS:
                mapped_key = VISUAL_HOLD_ACTIONS[action.action_id]
            else:
                key = translated.keysym if translated is not None else event.keysym
                mapped_key = key.lower() if len(key) == 1 else key
        self.keys.discard(mapped_key)
        if mapped_key == "orbit":
            self._orbit_center = None
            self._orbit_radius = 0.0
        return "break"

    def _aim_pick_point(self) -> Optional[Tuple[float, float, float]]:
        if self.pick_scene is None:
            return None
        allowed = (
            None
            if self.show_things
            else {"floor", "ceiling", "upper", "lower", "middle"}
        )
        result = self.pick_scene.pick(
            (self.camera_x, self.camera_y, self.camera_z),
            self._aim_direction(),
            self.view_distance * 0.98,
            allowed,
        )
        if result.surface is None:
            return None
        if (
            result.surface.kind == "thing"
            and result.surface.thing is not None
            and not self.map_tab._thing_visible(result.surface.thing)
        ):
            return None
        return result.point

    def move_camera_to_cursor(self) -> None:
        point = self._aim_pick_point()
        if point is None:
            self.editor.set_status("Move camera to cursor: no target")
            return
        dx = self.camera_x - point[0]
        dy = self.camera_y - point[1]
        dz = self.camera_z - point[2]
        self.camera_x = point[0] + dx * MOVE_CAMERA_RATIO
        self.camera_y = point[1] + dy * MOVE_CAMERA_RATIO
        self.camera_z = point[2] + dz * MOVE_CAMERA_RATIO
        self._update_target()
        self.editor.set_status(
            "Moved camera near "
            f"({self.camera_x:.0f}, {self.camera_y:.0f}, {self.camera_z:.0f})"
        )

    def test_map(self) -> None:
        self._capture_desired = False
        self._release_mouse()
        start = next(
            (thing for thing in self.map.things if thing.type == 1),
            None,
        )
        if start is not None:
            self.map_tab.test_map_from_position(
                start.x, start.y, start.angle
            )
        else:
            self.map_tab.test_map_from_position(
                self.camera_x,
                self.camera_y,
                int(round(math.degrees(self.yaw))) % 360,
            )

    def _apply_look_delta(self, dx: float, dy: float) -> None:
        scale = 0.0001 * self.mouse_sens_x * self.mouse_speed * 0.01
        scale_y = 0.0001 * self.mouse_sens_y * self.mouse_speed * 0.01
        self.yaw -= dx * scale
        pitch_delta = dy * scale_y
        if self.invert_y:
            pitch_delta = -pitch_delta
        self.pitch = max(
            -PITCH_LIMIT, min(PITCH_LIMIT, self.pitch - pitch_delta)
        )

    def _on_mouse_look(self, event) -> str:
        self._pointer_inside = True
        self._last_mouse = (event.x, event.y)
        if self._capture_active:
            width = max(1, self.canvas.winfo_width())
            height = max(1, self.canvas.winfo_height())
            cx = width / 2.0
            cy = height / 2.0
            dx = event.x - cx
            dy = event.y - cy
            if abs(dx) > 0.01 or abs(dy) > 0.01:
                if "orbit" in self.keys:
                    if self._orbit_center is None:
                        self._orbit_center = self._aim_pick_point()
                        if self._orbit_center is not None:
                            self._orbit_radius = math.sqrt(
                                (self.camera_x - self._orbit_center[0]) ** 2
                                + (self.camera_y - self._orbit_center[1]) ** 2
                                + (self.camera_z - self._orbit_center[2]) ** 2
                            )
                    if self._orbit_center is not None:
                        self._apply_look_delta(dx, dy)
                        direction = self._camera_direction()
                        self.camera_x = (
                            self._orbit_center[0]
                            - direction[0] * self._orbit_radius
                        )
                        self.camera_y = (
                            self._orbit_center[1]
                            - direction[1] * self._orbit_radius
                        )
                        self.camera_z = (
                            self._orbit_center[2]
                            - direction[2] * self._orbit_radius
                        )
                else:
                    self._apply_look_delta(dx, dy)
                self.mouse_capture.warp_to_center(width, height)
            self._last_mouse = (int(cx), int(cy))
        return "break"

    def _on_pointer_enter(self, event) -> str:
        self._pointer_inside = True
        self._last_mouse = (event.x, event.y)
        return "break"

    def _on_pointer_leave(self, _event) -> str:
        self._pointer_inside = False
        self._last_mouse = None
        return "break"

    def _try_capture(self) -> None:
        if not self._capture_desired or self._capture_active:
            return
        if not self.winfo_ismapped() or not self.canvas.winfo_ismapped():
            return
        width = max(1, self.canvas.winfo_width())
        height = max(1, self.canvas.winfo_height())
        grabbed = False
        try:
            self.canvas.grab_set()
            grabbed = True
        except tk.TclError:
            grabbed = False
        if not grabbed:
            self.editor.set_status(
                "Could not capture the mouse: another grab is active."
            )
            return
        if self.mouse_capture.capture(self.canvas.winfo_id(), width, height):
            self._capture_active = True
            self._last_mouse = (width // 2, height // 2)
            self._pointer_inside = True
            self.canvas.focus_set()
            self.editor.set_status(
                "Mouse captured. Press W to release the cursor."
            )
        else:
            try:
                self.canvas.grab_release()
            except tk.TclError:
                pass
            self.editor.set_status(
                "Could not capture the mouse (X11 unavailable)."
            )

    def _release_mouse(self) -> None:
        if self._capture_active:
            self.mouse_capture.release()
            self._capture_active = False
            self._pointer_inside = True
        self._orbit_center = None
        self._orbit_radius = 0.0
        try:
            if self.grab_current() is self.canvas:
                self.canvas.grab_release()
        except Exception:
            pass
        try:
            self.canvas.configure(cursor="")
        except Exception:
            pass

    def _toggle_mouse_capture(self) -> None:
        if self._capture_active:
            self._capture_desired = False
            self._release_mouse()
            self.editor.set_status(
                "Mouse released. Press W to capture it again."
            )
        else:
            self._capture_desired = True
            self._try_capture()
            if self._capture_active:
                self.canvas.focus_set()

    def _return_to_2d(self) -> None:
        self._capture_desired = False
        self._release_mouse()
        self._sync_selection_to_map()
        if not self.sync_cameras:
            start = next(
                (thing for thing in self.map.things if thing.type == 32000),
                None,
            )
            if start is not None:
                before = self.map.to_state()
                start.x = int(round(self.camera_x))
                start.y = int(round(self.camera_y))
                start.angle = int(
                    round(math.degrees(self.yaw - math.pi))
                ) % 360
                self.map_tab._after_edit("Update 3D camera thing", before)
        try:
            self.map_tab.center_x = self.camera_x
            self.map_tab.center_y = self.camera_y
            self.map_tab._update_highlight(self.camera_x, self.camera_y)
            self.map_tab._render()
            self.editor.notebook.select(str(self.map_tab))
        except Exception:
            pass

    def _on_left_press(self, event) -> str:
        self.canvas.focus_set()
        self._last_mouse = (event.x, event.y)
        self._pointer_inside = True
        self._update_target()
        self._left_down = True
        self._left_start = (event.x, event.y)
        self._left_surface = self.highlight_surface
        self._left_drag_active = False
        self._left_initial_offsets = {}
        self._left_drag_before = None
        if (
            self._left_surface is not None
            and self._left_surface.side is not None
            and self._left_surface not in self.selected_surfaces
        ):
            targets = [self._left_surface]
        elif self._left_surface is not None and self._left_surface.side is not None:
            targets = self._surface_targets()
        else:
            targets = []
        sides = {
            surface.side
            for surface in targets
            if surface.side is not None
            and surface.kind in ("upper", "middle", "lower")
        }
        if sides:
            self._left_initial_offsets = {
                side: (side.offset_x, side.offset_y) for side in sides
            }
            self._left_drag_before = self.map.to_state()
        return "break"

    def _on_left_motion(self, event) -> str:
        if not self._left_down or self._left_start is None:
            return "break"
        dx = event.x - self._left_start[0]
        dy = event.y - self._left_start[1]
        if (
            abs(dx) > 5
            or abs(dy) > 5
        ):
            self._left_drag_active = True
        if self._left_drag_active and self._left_initial_offsets:
            mods = self._mods(event)
            ctrl = bool(mods & 0x0004)
            shift = bool(mods & 0x0001)
            allow_x = not ctrl
            allow_y = not shift
            if ctrl and shift:
                allow_x = allow_y = True
            move_x = -dx if allow_x else 0
            move_y = dy if allow_y else 0
            grid = max(1, int(self.map_tab.grid_size))
            if ctrl and shift:
                move_x = int(round(move_x / grid)) * grid
                move_y = int(round(move_y / grid)) * grid
            for side, (initial_x, initial_y) in self._left_initial_offsets.items():
                side.offset_x = initial_x + move_x
                side.offset_y = initial_y + move_y
            self._status = (
                f"Texture offsets {move_x:+d}, {move_y:+d} "
                f"(release to apply)"
            )
        self._last_mouse = (event.x, event.y)
        return "break"

    def _on_left_release(self, event) -> str:
        self._left_down = False
        self._left_start = None
        target = self._left_surface if self._left_surface is not None else self.highlight_surface
        if self._left_drag_active and self._left_drag_before is not None:
            self._left_drag_active = False
            self._left_initial_offsets = {}
            before = self._left_drag_before
            self._left_drag_before = None
            self._apply_visual_edit("Change texture offsets", before)
            self._status = ""
            return "break"
        self._left_drag_active = False
        self._left_initial_offsets = {}
        self._left_drag_before = None
        self._select_surface(target, self._mods(event))
        self._left_surface = None
        return "break"

    def _on_right_press(self, event) -> str:
        self.canvas.focus_set()
        self._last_mouse = (event.x, event.y)
        self._pointer_inside = True
        self._update_target()
        if self._mods(event) & 0x0004:
            self._choose_texture()
            return "break"
        self._open_properties()
        return "break"

    def _choose_texture(self) -> None:
        targets = self._surface_targets()
        if not targets:
            self.editor.set_status("No target surface for texture selection")
            return
        self._capture_desired = False
        self._release_mouse()
        surface = targets[0]
        if surface.kind in ("floor", "ceiling"):
            kind = "flat"
            if surface.kind == "floor" and surface.sector is not None:
                current = surface.sector.floor_texture
            elif surface.sector is not None:
                current = surface.sector.ceiling_texture
            else:
                current = "-"
        else:
            kind = "wall"
            if surface.side is None:
                return
            if surface.part == "upper":
                current = surface.side.upper
            elif surface.part == "lower":
                current = surface.side.lower
            else:
                current = surface.side.middle
        try:
            from .dialogs.texture_chooser import TextureChooserDialog

            dialog = TextureChooserDialog(
                self,
                self.editor,
                self.wad_tab,
                kind,
                current,
                used_texture_provider=self.map_tab.used_texture_names,
            )
            self.wait_window(dialog)
            chosen = dialog.result
        except Exception as exc:
            self.editor.set_status(f"Texture chooser failed: {exc}")
            return
        if not chosen:
            return
        before = self.map.to_state()
        changed = False
        for target in targets:
            if target.kind == "floor" and target.sector is not None:
                target.sector.floor_texture = chosen
                changed = True
            elif target.kind == "ceiling" and target.sector is not None:
                target.sector.ceiling_texture = chosen
                changed = True
            elif target.side is not None:
                if target.part == "upper":
                    target.side.upper = chosen
                elif target.part == "lower":
                    target.side.lower = chosen
                else:
                    target.side.middle = chosen
                changed = True
        if changed:
            self._apply_visual_edit("Select texture", before)
            self.editor.set_status(f"Selected texture {chosen}")

    def _on_middle_press(self, event) -> str:
        mods = self._mods(event)
        if mods & 0x0004:
            self._place_things_at_cursor()
            return "break"
        if self._copied_texture is None:
            self.editor.set_status("No copied texture or flat")
            return "break"
        targets = self._surface_targets()
        if mods & 0x0001 and targets and self.pick_scene is not None:
            seed = targets[0]
            targets = self.pick_scene.flood_select(
                seed, True, False, set()
            )
        before = self.map.to_state()
        changed = False
        for surface in targets:
            if surface.kind == "floor" and surface.sector is not None:
                surface.sector.floor_texture = self._copied_texture
                changed = True
            elif surface.kind == "ceiling" and surface.sector is not None:
                surface.sector.ceiling_texture = self._copied_texture
                changed = True
            elif surface.side is not None:
                if surface.part == "upper":
                    surface.side.upper = self._copied_texture
                elif surface.part == "lower":
                    surface.side.lower = self._copied_texture
                elif surface.part == "middle":
                    surface.side.middle = self._copied_texture
                changed = True
        if changed:
            self._apply_visual_edit("Paste texture", before)
        return "break"

    def _on_wheel(self, event) -> str:
        up = event.num == 4 or getattr(event, "delta", 0) > 0
        mods = self._mods(event)
        shift = bool(mods & 0x0001)
        ctrl = bool(mods & 0x0004)
        if ctrl and not shift:
            self._change_brightness(up)
            return "break"
        if shift and not ctrl:
            self._change_height(1 if up else -1)
            return "break"
        if ctrl and shift:
            # Rotate things/flats is format dependent; rotate Doom things.
            before = self.map.to_state()
            changed = False
            for surface in self._surface_targets():
                if surface.thing is not None:
                    surface.thing.angle = (
                        surface.thing.angle + (45 if up else -45)
                    ) % 360
                    changed = True
            if changed:
                self._apply_visual_edit("Rotate thing(s)", before)
            return "break"
        self._change_height(8 if up else -8)
        return "break"

    def destroy(self) -> None:
        self._running = False
        try:
            self._release_mouse()
            self.mouse_capture.close()
        except Exception:
            pass
        try:
            self.map_tab.remove_map_listener(self._on_map_changed)
        except Exception:
            pass
        if self._after_id is not None:
            try:
                self.after_cancel(self._after_id)
            except tk.TclError:
                pass
            self._after_id = None
        self._render_surface = None
        self._render_image = None
        if self._gl_renderer is not None:
            try:
                if self._gl_context is not None:
                    self._gl_context.make_current()
                self._gl_renderer.close()
            except Exception:
                pass
            self._gl_renderer = None
        if self._gl_context is not None:
            self._clear_gl_texture_cache()
            try:
                self._gl_context.close()
            except Exception:
                pass
            self._gl_context = None
        if self._renderer is not None:
            self._renderer.close()
            self._renderer = None
        self._photo = None
        super().destroy()
