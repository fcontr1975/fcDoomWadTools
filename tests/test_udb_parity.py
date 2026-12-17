from __future__ import annotations

import math
import time

import shutil
import tkinter as tk
from types import SimpleNamespace

import pytest

from fcdoomwad.prefs import Preferences
from fcdoomwad.ui.app import FCWadEditor
from fcdoomwad.ui.map_tab import MapTab, SELECTION_COLOR
from fcdoomwad.ui.map3d_tab import Map3DTab


@pytest.fixture(scope="module")
def root():
    try:
        window = tk.Tk()
    except tk.TclError:
        pytest.skip("No Tk display available")
    window.withdraw()
    yield window
    window.destroy()


def make_editor(root, tmp_path):
    return FCWadEditor(root, Preferences(tmp_path / "options.cfg"))


def collect(editor, cls):
    return [tab for tab in editor.tabs_by_id.values() if isinstance(tab, cls)]


def open_map(root, editor, tmp_path, fixture_dir, name="parity.wad"):
    source = tmp_path / name
    shutil.copy(fixture_dir / "minimal_pwad.wad", source)
    tab = editor.open_wad(source)
    editor.open_lump(tab, tab.wad.find_lump("MAP01"))
    root.update()
    return tab, collect(editor, MapTab)[0]


def event_at(map_tab, x, y, state=0):
    sx, sy = map_tab._world_to_screen(x, y)
    return SimpleNamespace(x=int(sx), y=int(sy), state=state, num=0, delta=0)


def key_event(keysym, state=0):
    return SimpleNamespace(keysym=keysym, state=state)


def line_midpoint(line):
    return ((line.v1.x + line.v2.x) / 2, (line.v1.y + line.v2.y) / 2)


def close_tabs(editor):
    for tab_id in list(editor.tabs_by_id):
        editor.close_tab(tab_id)


def test_udb_mode_shortcuts_and_highlight(root, tmp_path, fixture_dir) -> None:
    editor = make_editor(root, tmp_path)
    tab, map_tab = open_map(root, editor, tmp_path, fixture_dir)
    for keysym, expected in (
        ("v", "vertices"),
        ("l", "lines"),
        ("s", "sectors"),
        ("t", "things"),
        ("l", "lines"),
    ):
        map_tab._on_key(key_event(keysym))
        assert map_tab.mode == expected
    line = next(line for line in map_tab.map.linedefs if line.front is not None)
    x, y = line_midpoint(line)
    map_tab._on_motion(event_at(map_tab, x, y))
    assert map_tab.highlight is line
    map_tab._on_key(key_event("h"))
    assert map_tab.show_highlight is False
    map_tab._on_key(key_event("h"))
    assert map_tab.show_highlight is True
    tab.wad.undo.mark_saved()
    close_tabs(editor)


def test_udb_map_mode_shortcut_can_be_rebound(
    root, tmp_path, fixture_dir
) -> None:
    editor = make_editor(root, tmp_path)
    tab, map_tab = open_map(
        root, editor, tmp_path, fixture_dir, "rebound_mode.wad"
    )
    editor.prefs.set("keybinds", {"map2d.vertices": "i"})
    map_tab.mode = "things"
    map_tab.mode_var.set("things")
    map_tab._on_key(key_event("i"))
    assert map_tab.mode == "vertices"
    map_tab.mode = "things"
    map_tab.mode_var.set("things")
    map_tab._on_key(key_event("v"))
    assert map_tab.mode == "things"
    tab.wad.undo.mark_saved()
    close_tabs(editor)


def test_udb_click_mouse_selection(root, tmp_path, fixture_dir) -> None:
    editor = make_editor(root, tmp_path)
    tab, map_tab = open_map(root, editor, tmp_path, fixture_dir)
    map_tab._on_key(key_event("l"))
    line = next(line for line in map_tab.map.linedefs if line.front is not None)
    x, y = line_midpoint(line)
    event = event_at(map_tab, x, y)
    map_tab._on_left_press(event)
    map_tab._on_left_release(event)
    assert line in map_tab.selected
    map_tab._on_left_press(event)
    map_tab._on_left_release(event)
    assert line in map_tab.selected
    other_line = next(
        candidate
        for candidate in map_tab.map.linedefs
        if candidate is not line and candidate.front is not None
    )
    other_x, other_y = line_midpoint(other_line)
    other_event = event_at(map_tab, other_x, other_y)
    map_tab._on_left_press(other_event)
    map_tab._on_left_release(other_event)
    assert map_tab.selected == {other_line}
    empty_event = event_at(map_tab, -1024, -1024)
    map_tab._on_left_press(empty_event)
    map_tab._on_left_release(empty_event)
    assert not map_tab.selected
    map_tab._on_left_press(event_at(map_tab, x, y, state=0x0001))
    map_tab._on_left_release(event_at(map_tab, x, y, state=0x0001))
    assert line in map_tab.selected
    map_tab._on_left_press(event_at(map_tab, x, y, state=0x0004))
    map_tab._on_left_release(event_at(map_tab, x, y, state=0x0004))
    assert line not in map_tab.selected
    tab.wad.undo.mark_saved()
    close_tabs(editor)


def test_udb_marquee_selection_modifiers(root, tmp_path, fixture_dir) -> None:
    editor = make_editor(root, tmp_path)
    tab, map_tab = open_map(root, editor, tmp_path, fixture_dir)
    map_tab._on_key(key_event("t"))
    things = list(map_tab.map.things)
    thing = things[0]
    event = event_at(map_tab, thing.x, thing.y)
    map_tab._on_left_press(event)
    map_tab._on_left_release(event)
    assert thing in map_tab.selected
    # Replace selection with the same marquee, then flip to subtractive.
    start = event_at(map_tab, thing.x - 16, thing.y - 16)
    end = event_at(map_tab, thing.x + 16, thing.y + 16)
    map_tab._on_left_press(start)
    map_tab._on_left_motion(end)
    map_tab._on_left_release(end)
    assert thing in map_tab.selected
    map_tab._on_left_press(event_at(map_tab, thing.x - 16, thing.y - 16, state=0x0004))
    map_tab._on_left_motion(event_at(map_tab, thing.x + 16, thing.y + 16, state=0x0004))
    map_tab._on_left_release(event_at(map_tab, thing.x + 16, thing.y + 16, state=0x0004))
    assert thing not in map_tab.selected
    tab.wad.undo.mark_saved()
    close_tabs(editor)


def test_udb_right_drag_snap_and_undo(root, tmp_path, fixture_dir) -> None:
    editor = make_editor(root, tmp_path)
    tab, map_tab = open_map(root, editor, tmp_path, fixture_dir)
    map_tab._on_key(key_event("v"))
    vertex = map_tab.map.vertices[0]
    original = (vertex.x, vertex.y)
    map_tab.selected = {vertex}
    start = event_at(map_tab, vertex.x, vertex.y)
    map_tab._on_right_press(start)
    target = event_at(map_tab, vertex.x + 40, vertex.y + 12)
    map_tab._on_right_motion(target)
    map_tab._on_right_release(target)
    grid = map_tab.grid_size
    assert vertex.x % grid == 0
    assert vertex.y % grid == 0
    assert map_tab.map_undo.is_modified
    map_tab.undo()
    restored = map_tab.map.vertices[0]
    assert (restored.x, restored.y) == original
    tab.wad.undo.mark_saved()
    close_tabs(editor)


def test_udb_right_click_selects_without_opening_properties(
    root, tmp_path, fixture_dir
) -> None:
    editor = make_editor(root, tmp_path)
    tab, map_tab = open_map(
        root, editor, tmp_path, fixture_dir, "right_click_select.wad"
    )
    map_tab.mode = "lines"
    line = next(line for line in map_tab.map.linedefs if line.front is not None)
    x, y = line_midpoint(line)
    event = event_at(map_tab, x, y)
    map_tab._on_right_press(event)
    map_tab._on_right_release(event)
    assert map_tab.selected == {line}
    assert map_tab._props_dialog is None
    assert map_tab._prop_vars

    empty = event_at(map_tab, -1024, -1024)
    map_tab._on_right_press(empty)
    map_tab._on_right_release(empty)
    assert not map_tab.selected
    assert map_tab._props_dialog is None
    tab.wad.undo.mark_saved()
    close_tabs(editor)


def test_udb_sector_selection_color(root, tmp_path, fixture_dir) -> None:
    editor = make_editor(root, tmp_path)
    tab, map_tab = open_map(root, editor, tmp_path, fixture_dir)
    map_tab.mode = "sectors"
    sector = map_tab.map.sectors[0]
    map_tab.selected = {sector}
    map_tab.canvas.delete("all")
    map_tab._render_sector_fills(-1e9, -1e9, 1e9, 1e9)
    fills = [
        map_tab.canvas.itemcget(item, "fill")
        for item in map_tab.canvas.find_all()
        if map_tab.canvas.type(item) == "polygon"
    ]
    assert SELECTION_COLOR in fills
    tab.wad.undo.mark_saved()
    close_tabs(editor)


def test_udb_visual_pick_and_height_edit(root, tmp_path, fixture_dir) -> None:
    from fcdoomwad.ui.map3d_tab import MAP3D_AVAILABLE

    if not MAP3D_AVAILABLE:
        pytest.skip("3D backend is unavailable")
    editor = make_editor(root, tmp_path)
    tab, map_tab = open_map(root, editor, tmp_path, fixture_dir, "parity3d.wad")
    editor.open_map_3d(map_tab)
    root.update()
    view = collect(editor, Map3DTab)[0]
    sector = map_tab.map.sectors[0]
    polygons = map_tab.map.sector_polygons(sector)
    polygon = polygons[0]
    cx = sum(point[0] for point in polygon) / len(polygon)
    cy = sum(point[1] for point in polygon) / len(polygon)
    view.camera_x = float(cx)
    view.camera_y = float(cy)
    view.camera_z = float(sector.floor_height + 50)
    view.yaw = 0.0
    view.pitch = -1.5
    view._update_target()
    assert view.highlight_surface is not None
    assert view.highlight_surface.kind == "floor"
    before = map_tab.map.to_state()
    view._change_height(8)
    assert map_tab.map.sectors[0].floor_height == before["sectors"][0][1] + 8
    map_tab.undo()
    assert map_tab.map.sectors[0].floor_height == before["sectors"][0][1]
    tab.wad.undo.mark_saved()
    close_tabs(editor)


def test_udb_visual_fly_movement_follows_camera_pitch(
    root, tmp_path, fixture_dir
) -> None:
    import time

    from fcdoomwad.ui.map3d_tab import MAP3D_AVAILABLE

    if not MAP3D_AVAILABLE:
        pytest.skip("3D backend is unavailable")
    editor = make_editor(root, tmp_path)
    tab, map_tab = open_map(root, editor, tmp_path, fixture_dir, "flymove.wad")
    editor.open_map_3d(map_tab)
    root.update()
    view = collect(editor, Map3DTab)[0]
    view.camera_x = 0.0
    view.camera_y = 0.0
    view.camera_z = 100.0
    view.yaw = 0.0
    view.pitch = math.pi / 4
    view.move_speed = 600.0
    view.keys = {"w"}
    view._last_tick_time = time.monotonic() - 0.1
    view._update_movement()
    assert view.camera_x > 0.0
    assert view.camera_z > 100.0
    assert abs((view.camera_z - 100.0) - view.camera_x) < 0.01

    view.keys.clear()
    view.camera_z = -500.0
    view.pitch = 0.0
    view._last_tick_time = time.monotonic() - 0.1
    view._update_movement()
    assert view.camera_z == -500.0
    assert not hasattr(view, "gravity")
    map_tab.map_undo.mark_saved()
    tab.wad.undo.mark_saved()
    close_tabs(editor)


def test_udb_visual_selection_and_thing_delete(root, tmp_path, fixture_dir) -> None:
    from fcdoomwad.ui.map3d_tab import MAP3D_AVAILABLE

    if not MAP3D_AVAILABLE:
        pytest.skip("3D backend is unavailable")
    editor = make_editor(root, tmp_path)
    tab, map_tab = open_map(root, editor, tmp_path, fixture_dir, "parity3d2.wad")
    if not map_tab.map.things:
        pytest.skip("fixture has no things")
    editor.open_map_3d(map_tab)
    root.update()
    view = collect(editor, Map3DTab)[0]
    thing = map_tab.map.things[0]
    view._rebuild_pick_scene()
    surface = view.pick_scene.by_key.get(("thing", thing.id))
    assert surface is not None
    view.highlight_surface = surface
    view._select_surface(surface, 0)
    assert surface in view.selected_surfaces
    view._delete_visual()
    assert thing not in map_tab.map.things
    map_tab.undo()
    assert any(item.id == thing.id for item in map_tab.map.things)
    tab.wad.undo.mark_saved()
    close_tabs(editor)


def test_udb_visual_split_and_select_opposite(
    root, tmp_path, fixture_dir
) -> None:
    from fcdoomwad.ui.map3d_tab import MAP3D_AVAILABLE

    if not MAP3D_AVAILABLE:
        pytest.skip("3D backend is unavailable")
    editor = make_editor(root, tmp_path)
    tab, map_tab = open_map(root, editor, tmp_path, fixture_dir, "visual_ops.wad")
    editor.open_map_3d(map_tab)
    root.update()
    view = collect(editor, Map3DTab)[0]
    sector = map_tab.map.sectors[0]
    view.camera_x = 128.0
    view.camera_y = 128.0
    view.camera_z = float(sector.floor_height + 50)
    view.yaw = 0.0
    view.pitch = 0.0
    lines_before = len(map_tab.map.linedefs)
    view.split_linedef_visual()
    assert len(map_tab.map.linedefs) == lines_before + 1
    assert any(
        vertex.x == 256 and vertex.y == 128
        for vertex in map_tab.map.vertices
    )
    map_tab.undo()
    assert len(map_tab.map.linedefs) == lines_before

    floor = view.pick_scene.by_key.get(("floor", sector.id))
    ceiling = view.pick_scene.by_key.get(("ceiling", sector.id))
    assert floor is not None and ceiling is not None
    view.selected_surfaces = {floor}
    view.selected_keys = {floor.key}
    view.select_opposite_surfaces()
    assert ceiling in view.selected_surfaces
    map_tab.map_undo.mark_saved()
    tab.wad.undo.mark_saved()
    close_tabs(editor)


def test_udb_visual_bvh_pick_and_selection_edges(
    root, tmp_path, fixture_dir
) -> None:
    from fcdoomwad.core.maps.model import MapSet
    from fcdoomwad.ui.map3d_tab import MAP3D_AVAILABLE

    if not MAP3D_AVAILABLE:
        pytest.skip("3D backend is unavailable")
    editor = make_editor(root, tmp_path)
    tab, map_tab = open_map(root, editor, tmp_path, fixture_dir, "visual_bvh.wad")
    map_tab.map = MapSet("GRID")
    map_tab.grid_slices_h = 12
    map_tab.grid_slices_v = 12
    map_tab._start_draw(0, 0, "grid")
    map_tab._handle_draw_click(1536, 1536)
    assert len(map_tab.map.sectors) == 144
    for index, sector in enumerate(map_tab.map.sectors):
        sector.floor_height = (index % 12) * 4
    map_tab._invalidate()
    map_tab._render()
    editor.open_map_3d(map_tab)
    root.update()
    view = collect(editor, Map3DTab)[0]
    scene = view.pick_scene
    result = scene.pick((64.0, 64.0, 64.0), (1.0, 0.0, 0.0), 4096.0)
    assert result.surface is not None
    assert result.surface.kind in ("middle", "upper", "lower")
    assert result.tested_surfaces < len(scene.surfaces) // 2

    floors = [surface for surface in scene.surfaces if surface.kind == "floor"]
    chosen = [floors[0], floors[1]]
    assert chosen[0].sector is not chosen[1].sector
    expected = max(surface.sector.floor_height for surface in chosen)
    original = [surface.sector.floor_height for surface in chosen]
    view.selected_surfaces = set(chosen)
    view.selected_keys = {surface.key for surface in chosen}
    view._on_key_press(key_event("Prior", state=0x0004))
    assert all(
        surface.sector.floor_height == expected for surface in chosen
    )
    map_tab.undo()
    assert [
        sector.floor_height for sector in map_tab.map.sectors[:2]
    ] == original
    map_tab.map_undo.mark_saved()
    tab.wad.undo.mark_saved()
    close_tabs(editor)


def test_udb_rectangle_ellipse_curve_drawing(root, tmp_path, fixture_dir) -> None:
    from fcdoomwad.core.maps.model import (
        LINEDEF_FLAG_IMPASSABLE,
        LINEDEF_FLAG_TWO_SIDED,
    )

    editor = make_editor(root, tmp_path)
    tab, map_tab = open_map(root, editor, tmp_path, fixture_dir, "shapes.wad")
    sectors_before = len(map_tab.map.sectors)
    lines_before_rectangle = set(map_tab.map.linedefs)
    map_tab._start_draw(512, 512, "rectangle")
    map_tab._handle_draw_click(576, 576)
    assert len(map_tab.map.sectors) == sectors_before + 1
    assert not map_tab.draw_mode
    rectangle_lines = [
        line for line in map_tab.map.linedefs
        if line not in lines_before_rectangle
    ]
    assert len(rectangle_lines) == 4
    for line in rectangle_lines:
        assert line.back is None
        assert line.flags & LINEDEF_FLAG_IMPASSABLE
        assert not (line.flags & LINEDEF_FLAG_TWO_SIDED)
        assert line.front.middle == "STARTAN3"

    map_tab._start_draw(128, 128, "ellipse")
    map_tab._handle_draw_click(192, 192)
    assert len(map_tab.map.sectors) == sectors_before + 2
    assert not map_tab.draw_mode

    lines_before = len(map_tab.map.linedefs)
    map_tab._start_draw(256, 0, "curve")
    map_tab._handle_draw_click(320, 64)
    map_tab._handle_draw_click(384, 0)
    map_tab._finish_draw(closed=False)
    assert len(map_tab.map.linedefs) > lines_before + 4
    assert not map_tab.draw_mode
    for state, expected in (
        (0x0004, "lines"),
        (0x0005, "rectangle"),
        (0x0009, "ellipse"),
        (0x000C, "curve"),
    ):
        map_tab._on_key(key_event("d", state=state))
        assert map_tab.draw_mode
        assert map_tab.shape_mode == expected
        map_tab._cancel_draw()
    map_tab.map_undo.mark_saved()
    tab.wad.undo.mark_saved()
    close_tabs(editor)


def test_udb_ctrl_right_click_vertex_starts_draw(
    root, tmp_path, fixture_dir
) -> None:
    editor = make_editor(root, tmp_path)
    tab, map_tab = open_map(root, editor, tmp_path, fixture_dir, "vertexdraw.wad")
    map_tab.mode = "vertices"
    map_tab.mode_var.set("vertices")
    vertex = next(
        item for item in map_tab.map.vertices if (item.x, item.y) == (0, 0)
    )
    map_tab._on_motion(event_at(map_tab, vertex.x, vertex.y))
    assert map_tab.highlight is vertex
    map_tab._on_right_press(
        event_at(map_tab, vertex.x, vertex.y, state=0x0004)
    )
    assert map_tab.draw_mode
    assert map_tab.shape_mode == "lines"
    assert map_tab.draw_points
    assert map_tab.draw_points[0][:2] == (vertex.x, vertex.y)
    assert map_tab.draw_points[0][2] is vertex
    lines_before = len(map_tab.map.linedefs)
    vertices_before = len(map_tab.map.vertices)
    map_tab._handle_draw_click(64, 64)
    map_tab._finish_draw(closed=False)
    assert not map_tab.draw_mode
    assert len(map_tab.map.linedefs) == lines_before + 1
    assert len(map_tab.map.vertices) == vertices_before + 1
    assert vertex in map_tab.map.vertices
    new_vertex = next(
        item for item in map_tab.map.vertices if (item.x, item.y) == (64, 64)
    )
    new_line = next(
        line
        for line in map_tab.map.linedefs
        if {line.v1, line.v2} == {vertex, new_vertex}
    )
    assert new_line.front is not None
    assert new_line.back is not None
    map_tab.map_undo.mark_saved()
    tab.wad.undo.mark_saved()
    close_tabs(editor)


def test_udb_ctrl_right_click_vertex_closed_sector_merges(
    root, tmp_path, fixture_dir
) -> None:
    editor = make_editor(root, tmp_path)
    tab, map_tab = open_map(root, editor, tmp_path, fixture_dir, "vertexsector.wad")
    map_tab.mode = "vertices"
    map_tab.mode_var.set("vertices")
    vertex = next(
        item for item in map_tab.map.vertices if (item.x, item.y) == (0, 0)
    )
    map_tab._on_motion(event_at(map_tab, vertex.x, vertex.y))
    map_tab._on_right_press(
        event_at(map_tab, vertex.x, vertex.y, state=0x0004)
    )
    assert map_tab.draw_mode
    sectors_before = len(map_tab.map.sectors)
    vertices_before = len(map_tab.map.vertices)
    map_tab._handle_draw_click(128, 64)
    map_tab._handle_draw_click(64, 128)
    map_tab._handle_draw_click(vertex.x, vertex.y)
    assert not map_tab.draw_mode
    assert len(map_tab.map.sectors) == sectors_before + 1
    assert len(map_tab.map.vertices) == vertices_before + 2
    assert vertex in map_tab.map.vertices
    sectors_with_vertex = [
        sector
        for sector in map_tab.map.sectors
        if any(line.v1 is vertex or line.v2 is vertex for line in sector.lines)
    ]
    assert len(sectors_with_vertex) == sectors_before + 1
    map_tab.map_undo.mark_saved()
    tab.wad.undo.mark_saved()
    close_tabs(editor)


def test_udb_back_side_toggle_updates_flags_and_textures(
    root, tmp_path, fixture_dir, monkeypatch
) -> None:
    from fcdoomwad.core.maps.model import (
        LINEDEF_FLAG_IMPASSABLE,
        LINEDEF_FLAG_TWO_SIDED,
    )

    editor = make_editor(root, tmp_path)
    tab, map_tab = open_map(root, editor, tmp_path, fixture_dir, "backside.wad")
    map_tab.mode = "lines"
    map_tab.mode_var.set("lines")
    line = next(item for item in map_tab.map.linedefs if item.back is None)
    assert line.flags & LINEDEF_FLAG_IMPASSABLE
    assert not (line.flags & LINEDEF_FLAG_TWO_SIDED)
    map_tab.selected = {line}
    map_tab._populate_properties()
    sidedefs_before = len(map_tab.map.sidedefs)

    map_tab._toggle_back_side(tk.BooleanVar(master=root, value=True))
    assert line.back is not None
    assert line.back.sector is line.front.sector
    assert line.flags & LINEDEF_FLAG_TWO_SIDED
    assert not (line.flags & LINEDEF_FLAG_IMPASSABLE)
    assert len(map_tab.map.sidedefs) == sidedefs_before + 1
    map_tab._populate_properties()
    assert "back_sector" in map_tab._prop_vars
    assert map_tab._prop_vars["back_sector"].get() == "1"
    line.back.upper = "STARTAN3"
    monkeypatch.setattr(
        "fcdoomwad.ui.map_tab.messagebox.askyesno",
        lambda *_args, **_kwargs: True,
    )

    map_tab._toggle_back_side(tk.BooleanVar(master=root, value=False))
    assert line.back is None
    assert line.flags & LINEDEF_FLAG_IMPASSABLE
    assert not (line.flags & LINEDEF_FLAG_TWO_SIDED)
    assert len(map_tab.map.sidedefs) == sidedefs_before

    map_tab.undo()
    restored = next(item for item in map_tab.map.linedefs if item.id == line.id)
    assert restored.back is not None
    assert restored.back.upper == "STARTAN3"
    assert restored.flags & LINEDEF_FLAG_TWO_SIDED
    map_tab.map_undo.mark_saved()
    tab.wad.undo.mark_saved()
    close_tabs(editor)


def test_udb_vertex_merge_keeps_sector_membership(
    root, tmp_path, fixture_dir
) -> None:
    editor = make_editor(root, tmp_path)
    tab, map_tab = open_map(root, editor, tmp_path, fixture_dir, "vertexmerge.wad")
    map_tab.mode = "vertices"
    map_tab.mode_var.set("vertices")
    vertex = next(
        item for item in map_tab.map.vertices if (item.x, item.y) == (0, 0)
    )
    map_tab.selected = {vertex}
    map_tab.delete_selected()
    sector = map_tab.map.sectors[0]
    assert len(map_tab.map.linedefs) == 3
    for side in sector.sides:
        assert side in map_tab.map.sidedefs
        assert side.sector is sector
    for line in sector.lines:
        assert line in map_tab.map.linedefs
        for side in (line.front, line.back):
            if side is not None:
                assert side.sector in map_tab.map.sectors
    assert map_tab.map.validate() == []
    map_tab._warned_nodes = True
    assert map_tab.save()
    map_tab.map_undo.mark_saved()
    tab.wad.undo.mark_saved()
    close_tabs(editor)


def test_udb_save_repairs_stale_sector_reference(
    root, tmp_path, fixture_dir
) -> None:
    editor = make_editor(root, tmp_path)
    tab, map_tab = open_map(root, editor, tmp_path, fixture_dir, "stalesector.wad")
    line = next(item for item in map_tab.map.linedefs if item.front is not None)
    sector = line.front.sector
    map_tab.map.sectors.remove(sector)
    assert any(
        side.sector is not None and side.sector not in map_tab.map.sectors
        for side in map_tab.map.sidedefs
    )
    map_tab._warned_nodes = True
    assert map_tab.save()
    assert sector in map_tab.map.sectors
    assert map_tab.map.validate() == []
    tab.wad.undo.mark_saved()
    close_tabs(editor)


def test_udb_sidedef_flag_mismatch_fix_action(
    root, tmp_path, fixture_dir
) -> None:
    from fcdoomwad.core.maps.model import (
        LINEDEF_FLAG_IMPASSABLE,
        LINEDEF_FLAG_TWO_SIDED,
        sidedef_flag_mismatch,
    )

    editor = make_editor(root, tmp_path)
    tab, map_tab = open_map(root, editor, tmp_path, fixture_dir, "flagfix.wad")
    line = next(item for item in map_tab.map.linedefs if item.back is None)
    line.flags |= LINEDEF_FLAG_TWO_SIDED
    assert sidedef_flag_mismatch(line) is not None
    assert map_tab.fix_sidedef_flag_mismatches() == 1
    assert not (line.flags & LINEDEF_FLAG_TWO_SIDED)
    assert line.flags & LINEDEF_FLAG_IMPASSABLE
    assert sidedef_flag_mismatch(line) is None
    map_tab.map_undo.mark_saved()
    tab.wad.undo.mark_saved()
    close_tabs(editor)


def test_udb_geometry_edits_save_and_reload(root, tmp_path, fixture_dir) -> None:
    from fcdoomwad.core.maps.geometry import split_linedef
    from fcdoomwad.core.maps.io_doom import read_doom_map
    from fcdoomwad.core.maps.model import LINEDEF_FLAG_TWO_SIDED
    from fcdoomwad.core.wad import WadFile

    editor = make_editor(root, tmp_path)
    tab, map_tab = open_map(root, editor, tmp_path, fixture_dir, "roundtrip.wad")
    line = next(line for line in map_tab.map.linedefs if line.front is not None)
    split_linedef(
        map_tab.map,
        line,
        (line.v1.x + line.v2.x) / 2,
        (line.v1.y + line.v2.y) / 2,
    )
    sector = map_tab.map.sectors[0]
    sector.floor_height = 32
    sector.ceiling_height = 192
    sector.floor_texture = "FLOOR1"
    sector.ceiling_texture = "FLOOR1"
    sector.light = 128
    sector.tag = 7
    map_tab.map.new_thing(32, 32, 45, 2, 7)
    expected = {
        "vertices": len(map_tab.map.vertices),
        "linedefs": len(map_tab.map.linedefs),
        "sidedefs": len(map_tab.map.sidedefs),
        "sectors": len(map_tab.map.sectors),
        "things": len(map_tab.map.things),
    }
    map_tab._warned_nodes = True
    assert map_tab.save()
    wad = WadFile.load(tab.wad.path)
    group = next(
        group for group in wad.map_groups()
        if group.marker_name.upper() == "MAP01"
    )
    reloaded = read_doom_map(wad, group)
    assert len(reloaded.vertices) == expected["vertices"]
    assert len(reloaded.linedefs) == expected["linedefs"]
    assert len(reloaded.sidedefs) == expected["sidedefs"]
    assert len(reloaded.sectors) == expected["sectors"]
    assert len(reloaded.things) == expected["things"]
    reloaded_sector = reloaded.sectors[0]
    assert reloaded_sector.floor_height == 32
    assert reloaded_sector.ceiling_height == 192
    assert reloaded_sector.light == 128
    assert reloaded_sector.tag == 7
    assert reloaded.things[-1].angle == 45
    assert reloaded.things[-1].type == 2
    for line in reloaded.linedefs:
        assert bool(line.flags & LINEDEF_FLAG_TWO_SIDED) == (
            line.back is not None
        )
    tab.wad.undo.mark_saved()
    close_tabs(editor)


def test_udb_drawn_sector_flags_save_and_reload(
    root, tmp_path, fixture_dir
) -> None:
    from fcdoomwad.core.maps.io_doom import read_doom_map
    from fcdoomwad.core.maps.model import (
        LINEDEF_FLAG_IMPASSABLE,
        LINEDEF_FLAG_TWO_SIDED,
        MapSet,
    )
    from fcdoomwad.core.wad import WadFile

    editor = make_editor(root, tmp_path)
    tab, map_tab = open_map(root, editor, tmp_path, fixture_dir, "drawnflags.wad")
    map_tab.map = MapSet("MAP01")
    map_tab.grid_slices_h = 2
    map_tab.grid_slices_v = 1
    map_tab._start_draw(0, 0, "grid")
    map_tab._handle_draw_click(128, 64)
    assert len(map_tab.map.sectors) == 2
    shared = [
        line for line in map_tab.map.linedefs
        if line.front is not None and line.back is not None
    ]
    assert len(shared) == 1
    assert shared[0].flags & LINEDEF_FLAG_TWO_SIDED
    outer = [line for line in map_tab.map.linedefs if line.back is None]
    assert len(outer) == 6
    assert all(line.flags & LINEDEF_FLAG_IMPASSABLE for line in outer)
    map_tab._warned_nodes = True
    assert map_tab.save()
    wad = WadFile.load(tab.wad.path)
    group = next(
        group for group in wad.map_groups()
        if group.marker_name.upper() == "MAP01"
    )
    reloaded = read_doom_map(wad, group)
    assert len(reloaded.sectors) == 2
    for line in reloaded.linedefs:
        assert bool(line.flags & LINEDEF_FLAG_TWO_SIDED) == (
            line.back is not None
        )
        if line.back is None:
            assert line.flags & LINEDEF_FLAG_IMPASSABLE
    tab.wad.undo.mark_saved()
    close_tabs(editor)


def test_udb_map_copy_and_paste(root, tmp_path, fixture_dir) -> None:
    editor = make_editor(root, tmp_path)
    tab, map_tab = open_map(root, editor, tmp_path, fixture_dir, "clipboard.wad")
    map_tab.mode = "lines"
    line = next(line for line in map_tab.map.linedefs if line.front is not None)
    map_tab.selected = {line}
    lines_before = len(map_tab.map.linedefs)
    vertices_before = len(map_tab.map.vertices)
    map_tab.copy_selection()
    assert map_tab.map_clipboard is not None
    map_tab._last_world = (512.0, 512.0)
    map_tab.paste_selection()
    assert len(map_tab.map.linedefs) == lines_before + 1
    assert len(map_tab.map.vertices) == vertices_before + 2
    assert map_tab.selected
    # UDB paste enters Edit Selection and defers the undo entry until accept.
    assert map_tab.edit_selection_mode
    assert map_tab.is_modified
    pasted_vertices = len(map_tab.map.vertices)
    map_tab._move_edit_selection(map_tab.grid_size, 0)
    map_tab._cancel_edit_selection()
    assert not map_tab.edit_selection_mode
    assert len(map_tab.map.linedefs) == lines_before
    assert len(map_tab.map.vertices) == vertices_before
    assert not map_tab.map_undo.is_modified

    map_tab.paste_selection()
    assert map_tab.edit_selection_mode
    map_tab._move_edit_selection(map_tab.grid_size, 0)
    map_tab._accept_edit_selection()
    assert not map_tab.edit_selection_mode
    assert len(map_tab.map.vertices) == pasted_vertices
    assert map_tab.map_undo.is_modified
    map_tab.undo()
    assert len(map_tab.map.linedefs) == lines_before
    assert len(map_tab.map.vertices) == vertices_before
    map_tab.redo()
    assert len(map_tab.map.linedefs) == lines_before + 1
    assert len(map_tab.map.vertices) == pasted_vertices
    map_tab.map_undo.mark_saved()
    tab.wad.undo.mark_saved()
    close_tabs(editor)


def test_udb_sector_holes_do_not_steal_selection() -> None:
    from fcdoomwad.core.maps.model import MapSet, polygon_loops_without_holes

    mapset = MapSet("DONUT")
    outer = mapset.new_sector(0, 128, "FLOOR1", "FLOOR1", 160, 0, 0)
    inner = mapset.new_sector(0, 128, "FLOOR1", "FLOOR1", 160, 0, 0)
    outer_points = [(0, 0), (0, 10), (10, 10), (10, 0)]
    inner_points = [(3, 3), (3, 7), (7, 7), (7, 3)]
    outer_vertices = [mapset.new_vertex(x, y) for x, y in outer_points]
    inner_vertices = [mapset.new_vertex(x, y) for x, y in inner_points]
    for index in range(4):
        side = mapset.new_sidedef(middle="STARTAN3", sector=outer)
        mapset.new_linedef(
            outer_vertices[index],
            outer_vertices[(index + 1) % 4],
            front=side,
        )
        inner_side = mapset.new_sidedef(middle="STARTAN3", sector=inner)
        outer_side = mapset.new_sidedef(middle="STARTAN3", sector=outer)
        mapset.new_linedef(
            inner_vertices[index],
            inner_vertices[(index + 1) % 4],
            front=inner_side,
            back=outer_side,
        )
    loops = mapset.sector_polygons(outer)
    assert len(loops) == 2
    fill_loops = polygon_loops_without_holes(loops)
    assert len(fill_loops) == 1
    assert mapset.sector_at(1, 1) is outer
    assert mapset.sector_at(5, 5) is inner
    assert mapset.sector_contains_point(outer, 1, 1)
    assert not mapset.sector_contains_point(outer, 5, 5)


def test_udb_property_dialog_edits_selection(root, tmp_path, fixture_dir) -> None:
    editor = make_editor(root, tmp_path)
    tab, map_tab = open_map(root, editor, tmp_path, fixture_dir, "dialog.wad")
    map_tab.mode = "lines"
    line = next(line for line in map_tab.map.linedefs if line.front is not None)
    map_tab.selected = {line}
    map_tab._open_properties()
    root.update()
    dialog = map_tab._props_dialog
    assert dialog is not None and dialog.winfo_exists()
    assert "Linedef" in dialog.title()
    map_tab._prop_vars["tag"].set("7")
    map_tab._commit_properties()
    assert line.tag == 7
    map_tab.close_property_dialog()
    root.update()
    assert map_tab._props_dialog is None
    assert map_tab._props_host_frame is map_tab.props_frame
    map_tab.map_undo.mark_saved()
    tab.wad.undo.mark_saved()
    close_tabs(editor)


def test_screen_centered_position_uses_monitor_center() -> None:
    from fcdoomwad.ui.map_tab import _screen_centered_position

    class FakeDialog:
        def winfo_screenwidth(self):
            return 1920

        def winfo_screenheight(self):
            return 1080

    assert _screen_centered_position(FakeDialog(), 400, 600) == (760, 240)
    assert _screen_centered_position(FakeDialog(), 2000, 1200) == (0, 0)


def test_property_dialog_centering_is_opt_in(
    root, tmp_path, fixture_dir, monkeypatch
) -> None:
    import fcdoomwad.ui.map_tab as map_tab_module

    editor = make_editor(root, tmp_path)
    tab, map_tab = open_map(root, editor, tmp_path, fixture_dir, "centerdialog.wad")
    map_tab.mode = "lines"
    line = next(line for line in map_tab.map.linedefs if line.front is not None)
    map_tab.selected = {line}
    calls = []
    monkeypatch.setattr(
        map_tab_module,
        "_screen_centered_position",
        lambda dialog, width, height: (
            calls.append((width, height)) or (10, 20)
        ),
    )
    map_tab.open_property_dialog()
    root.update()
    assert calls == []
    map_tab.close_property_dialog()
    map_tab.open_property_dialog(center_on_screen=True)
    root.update()
    assert calls
    assert map_tab._props_dialog is not None
    map_tab.close_property_dialog()
    map_tab.map_undo.mark_saved()
    tab.wad.undo.mark_saved()
    close_tabs(editor)


def test_moved_property_dialog_position_persists_across_modes(
    root, tmp_path, fixture_dir, monkeypatch
) -> None:
    import fcdoomwad.ui.map_tab as map_tab_module
    from fcdoomwad.prefs import Preferences

    editor = make_editor(root, tmp_path)
    tab, map_tab = open_map(
        root, editor, tmp_path, fixture_dir, "persistdialog.wad"
    )
    map_tab.mode = "lines"
    map_tab.mode_var.set("lines")
    line = next(line for line in map_tab.map.linedefs if line.front is not None)
    map_tab.selected = {line}
    map_tab.open_property_dialog()
    root.update()
    dialog = map_tab._props_dialog
    assert dialog is not None
    deadline = time.monotonic() + 1.0
    while time.monotonic() < deadline:
        root.update()
        time.sleep(0.01)
    start_x = dialog.winfo_x()
    start_y = dialog.winfo_y()
    moved_x = start_x + 120
    moved_y = start_y + 80
    dialog.geometry(f"+{moved_x}+{moved_y}")
    root.update()
    assert dialog.winfo_x() == moved_x
    assert dialog.winfo_y() == moved_y
    map_tab.close_property_dialog()
    root.update()
    stored = Preferences(editor.prefs.path).get("property_dialog_positions")
    assert stored.get("lines") == [moved_x, moved_y]

    centering_calls = []
    restored_calls = []
    monkeypatch.setattr(
        map_tab_module,
        "_screen_centered_position",
        lambda *args: centering_calls.append(args) or (1, 1),
    )
    monkeypatch.setattr(
        map_tab_module,
        "_clamp_dialog_position",
        lambda dialog, x, y, width, height: (
            restored_calls.append((x, y)) or (x, y)
        ),
    )
    map_tab.open_property_dialog(center_on_screen=True)
    root.update()
    assert restored_calls == [(moved_x, moved_y)]
    assert centering_calls == []
    map_tab.close_property_dialog()
    map_tab.map_undo.mark_saved()
    tab.wad.undo.mark_saved()
    close_tabs(editor)


def test_property_dialog_type_follows_selected_element(
    root, tmp_path, fixture_dir
) -> None:
    editor = make_editor(root, tmp_path)
    tab, map_tab = open_map(root, editor, tmp_path, fixture_dir, "kinddialog.wad")
    map_tab.mode = "lines"
    map_tab.mode_var.set("lines")
    sector = map_tab.map.sectors[0]
    map_tab.selected = {sector}
    map_tab.open_property_dialog(center_on_screen=True)
    root.update()
    dialog = map_tab._props_dialog
    assert dialog is not None
    assert "Sector" in dialog.title()
    assert map_tab._property_kind == "sectors"
    map_tab.close_property_dialog()
    map_tab.map_undo.mark_saved()
    tab.wad.undo.mark_saved()
    close_tabs(editor)


def test_udb_mixed_property_values_are_preserved(
    root, tmp_path, fixture_dir
) -> None:
    from fcdoomwad.core.maps.model import MapSet

    editor = make_editor(root, tmp_path)
    tab, map_tab = open_map(root, editor, tmp_path, fixture_dir, "mixed_props.wad")
    map_tab.map = MapSet("MIXED")
    map_tab.grid_slices_h = 2
    map_tab.grid_slices_v = 1
    map_tab._start_draw(0, 0, "grid")
    map_tab._handle_draw_click(256, 128)
    sectors = map_tab.map.sectors
    assert len(sectors) == 2
    sectors[0].floor_height = 8
    sectors[1].floor_height = 24
    map_tab.mode = "sectors"
    map_tab.selected = set(sectors)
    map_tab._populate_properties()
    assert map_tab._prop_vars["floor_height"].get() == ""

    map_tab._prop_vars["light"].set("144")
    map_tab._apply_properties()
    assert [sector.floor_height for sector in sectors] == [8, 24]
    assert [sector.light for sector in sectors] == [144, 144]
    map_tab.map_undo.mark_saved()
    tab.wad.undo.mark_saved()
    close_tabs(editor)


def test_udb_geometry_split_merge_and_intersections() -> None:
    from fcdoomwad.core.maps.geometry import (
        merge_coincident_vertices,
        split_intersections_with_new,
        split_linedef,
    )
    from fcdoomwad.core.maps.model import MapSet

    mapset = MapSet("GEOM")
    sector = mapset.new_sector(0, 128, "FLOOR1", "FLOOR1", 160, 0, 0)
    v1 = mapset.new_vertex(0, 0)
    v2 = mapset.new_vertex(64, 0)
    front = mapset.new_sidedef(middle="STARTAN3", sector=sector)
    back = mapset.new_sidedef(middle="STARTAN3", sector=sector)
    line = mapset.new_linedef(v1, v2, front=front, back=back)
    result = split_linedef(mapset, line, 32, 0)
    assert result is not None
    split_vertex, first, second = result
    assert split_vertex in mapset.vertices
    assert len(mapset.linedefs) == 2
    assert first.front is not None and second.front is not None
    assert second.front.offset_x == 32
    assert first.back is not None and second.back.offset_x == 0
    assert first.v2 is split_vertex and second.v1 is split_vertex

    dupe = mapset.new_vertex(32, 0)
    assert merge_coincident_vertices(mapset) >= 1
    assert dupe not in mapset.vertices
    assert len(mapset.vertices) == 3

    # Crossing lines: both sides are split at one shared vertex.
    mapset = MapSet("CROSS")
    sector = mapset.new_sector(0, 128, "FLOOR1", "FLOOR1", 160, 0, 0)
    a1 = mapset.new_vertex(0, 0)
    a2 = mapset.new_vertex(64, 0)
    b1 = mapset.new_vertex(32, -32)
    b2 = mapset.new_vertex(32, 32)
    mapset.new_linedef(
        a1, a2, front=mapset.new_sidedef(sector=sector)
    )
    line_b = mapset.new_linedef(
        b1, b2, front=mapset.new_sidedef(sector=sector)
    )
    split_intersections_with_new(mapset, [line_b])
    assert len(mapset.linedefs) == 4
    crossing_vertices = [v for v in mapset.vertices if (v.x, v.y) == (32, 0)]
    assert len(crossing_vertices) == 1
    assert len(crossing_vertices[0].lines) == 4


def test_udb_selection_groups(root, tmp_path, fixture_dir) -> None:
    editor = make_editor(root, tmp_path)
    tab, map_tab = open_map(root, editor, tmp_path, fixture_dir, "groups.wad")
    map_tab.mode = "lines"
    line = next(line for line in map_tab.map.linedefs if line.front is not None)
    map_tab.selected = {line}
    map_tab._on_key(key_event("1", state=0x0004))
    assert line.groups & 1
    map_tab._clear_selection()
    map_tab._on_key(key_event("1", state=0))
    assert line in map_tab.selected
    map_tab._on_key(key_event("exclam", state=0x0004 | 0x0001))
    assert not (line.groups & 1)
    map_tab.map_undo.mark_saved()
    tab.wad.undo.mark_saved()
    close_tabs(editor)


def test_udb_make_sector_from_closed_lines(root, tmp_path, fixture_dir) -> None:
    from fcdoomwad.core.maps.model import MapSet

    editor = make_editor(root, tmp_path)
    tab, map_tab = open_map(root, editor, tmp_path, fixture_dir, "makesector.wad")
    mapset = MapSet("MAKE")
    vertices = [
        mapset.new_vertex(x, y)
        for x, y in ((0, 0), (32, 0), (32, 32), (0, 32))
    ]
    for index in range(4):
        mapset.new_linedef(vertices[index], vertices[(index + 1) % 4])
    map_tab.map = mapset
    map_tab._make_sector_at(16, 16)
    assert len(map_tab.map.sectors) == 1
    assert len(map_tab.map.sidedefs) == 4
    assert map_tab.map.sectors[0] in map_tab.selected
    map_tab.map_undo.mark_saved()
    tab.wad.undo.mark_saved()
    close_tabs(editor)


def test_udb_edit_selection_move_accept_cancel(root, tmp_path, fixture_dir) -> None:
    editor = make_editor(root, tmp_path)
    tab, map_tab = open_map(root, editor, tmp_path, fixture_dir, "editselection.wad")
    map_tab.mode = "lines"
    line = next(line for line in map_tab.map.linedefs if line.front is not None)
    original = (line.v1.x, line.v1.y, line.v2.x, line.v2.y)
    map_tab.selected = {line}
    map_tab._begin_edit_selection()
    assert map_tab.edit_selection_mode
    map_tab._move_edit_selection(map_tab.grid_size, 0)
    map_tab._accept_edit_selection()
    assert not map_tab.edit_selection_mode
    moved = (line.v1.x, line.v1.y, line.v2.x, line.v2.y)
    assert moved == (original[0] + map_tab.grid_size, original[1], original[2] + map_tab.grid_size, original[3])
    map_tab.undo()
    restored_line = next(
        item for item in map_tab.map.linedefs if item.id == line.id
    )
    assert (restored_line.v1.x, restored_line.v1.y) == (original[0], original[1])

    # Cancel restores the positions without creating an undo entry.
    map_tab.selected = {restored_line}
    map_tab._begin_edit_selection()
    map_tab._move_edit_selection(64, 0)
    map_tab._cancel_edit_selection()
    assert restored_line.v1.x == original[0]
    map_tab.map_undo.mark_saved()
    tab.wad.undo.mark_saved()
    close_tabs(editor)


def test_udb_visual_texture_offsets_and_thing_paste(
    root, tmp_path, fixture_dir
) -> None:
    from fcdoomwad.ui.map3d_tab import MAP3D_AVAILABLE

    if not MAP3D_AVAILABLE:
        pytest.skip("3D backend is unavailable")
    editor = make_editor(root, tmp_path)
    tab, map_tab = open_map(root, editor, tmp_path, fixture_dir, "visual_edit.wad")
    editor.open_map_3d(map_tab)
    root.update()
    view = collect(editor, Map3DTab)[0]
    wall = next(
        surface for surface in view.pick_scene.surfaces if surface.side is not None
    )
    view.selected_surfaces = {wall}
    view.selected_keys = {wall.key}
    original = (wall.side.offset_x, wall.side.offset_y)
    view._move_texture(8, -8)
    assert (wall.side.offset_x, wall.side.offset_y) == (
        original[0] + 8,
        original[1] - 8,
    )
    map_tab.undo()
    restored_wall = view.pick_scene.by_key[wall.key]
    assert (
        restored_wall.side.offset_x,
        restored_wall.side.offset_y,
    ) == original

    thing = map_tab.map.things[0]
    thing_surface = view.pick_scene.by_key.get(("thing", thing.id))
    assert thing_surface is not None
    view.selected_surfaces = {thing_surface}
    view.selected_keys = {thing_surface.key}
    view._copy_things()
    sector = map_tab.map.sectors[0]
    polygon = map_tab.map.sector_polygons(sector)[0]
    cx = sum(point[0] for point in polygon) / len(polygon)
    cy = sum(point[1] for point in polygon) / len(polygon)
    view.camera_x = float(cx)
    view.camera_y = float(cy)
    view.camera_z = float(sector.floor_height + 50)
    view.yaw = 0.0
    view.pitch = -1.5
    things_before = len(map_tab.map.things)
    view._paste_things()
    assert len(map_tab.map.things) == things_before + 1
    map_tab.map_undo.mark_saved()
    tab.wad.undo.mark_saved()
    close_tabs(editor)


def test_udb_draw_grid_creates_shared_cells(root, tmp_path, fixture_dir) -> None:
    from fcdoomwad.core.maps.model import (
        LINEDEF_FLAG_IMPASSABLE,
        LINEDEF_FLAG_TWO_SIDED,
        MapSet,
    )

    editor = make_editor(root, tmp_path)
    tab, map_tab = open_map(root, editor, tmp_path, fixture_dir, "griddraw.wad")
    map_tab.map = MapSet("GRID")
    map_tab._start_draw(0, 0, "grid")
    map_tab._handle_draw_click(96, 96)
    assert len(map_tab.map.sectors) == 9
    assert len(map_tab.map.linedefs) == 24
    assert len(map_tab.map.sidedefs) == 36
    assert all(len(sector.sides) == 4 for sector in map_tab.map.sectors)
    assert all(
        len([side for side in (line.front, line.back) if side]) in (1, 2)
        for line in map_tab.map.linedefs
    )
    assert all(line.front is not None for line in map_tab.map.linedefs)
    for line in map_tab.map.linedefs:
        if line.back is None:
            assert line.flags & LINEDEF_FLAG_IMPASSABLE
            assert not (line.flags & LINEDEF_FLAG_TWO_SIDED)
        else:
            assert line.flags & LINEDEF_FLAG_TWO_SIDED
            assert not (line.flags & LINEDEF_FLAG_IMPASSABLE)
    map_tab.map_undo.mark_saved()
    tab.wad.undo.mark_saved()
    close_tabs(editor)


def test_udb_3d_camera_matches_doom_map_handedness() -> None:
    import numpy as np

    from fcdoomwad.ui.map3d_gl import _view_matrix
    from fcdoomwad.ui.map3d_tab import Map3DTab

    eye = np.array([0.0, 0.0, 0.0], dtype=np.float64)
    view, forward = _view_matrix(eye, 0.0, 0.0)
    assert tuple(round(value, 6) for value in forward) == (1.0, 0.0, 0.0)
    north = view @ np.array([0.0, 1.0, 0.0, 1.0])
    assert north[0] < 0.0  # North is left when facing east.
    south = view @ np.array([0.0, -1.0, 0.0, 1.0])
    assert south[0] > 0.0

    view_north, forward_north = _view_matrix(eye, math.pi / 2.0, 0.0)
    assert tuple(round(value, 6) for value in forward_north) == (0.0, 1.0, 0.0)
    east = view_north @ np.array([1.0, 0.0, 0.0, 1.0])
    assert east[0] > 0.0  # East is right when facing north.

    class Dummy:
        camera_x = 0.0
        camera_y = 0.0
        camera_z = 0.0
        yaw = 0.0
        pitch = 0.0

    forward_cam, right_cam, up_cam = Map3DTab._camera_space(
        Dummy(), (0.0, 1.0, 0.0)
    )
    assert right_cam < 0.0


def test_udb_view_modes_and_labels(root, tmp_path, fixture_dir) -> None:
    editor = make_editor(root, tmp_path)
    tab, map_tab = open_map(root, editor, tmp_path, fixture_dir, "viewmodes.wad")
    map_tab.selected.clear()
    map_tab.highlight = None

    def fills():
        map_tab.canvas.delete("all")
        map_tab._texture_fill_cache = None
        map_tab._render_sector_fills(-1e9, -1e9, 1e9, 1e9)
        polygons = [
            map_tab.canvas.itemcget(item, "fill")
            for item in map_tab.canvas.find_all()
            if map_tab.canvas.type(item) == "polygon"
        ]
        images = [
            item for item in map_tab.canvas.find_all()
            if map_tab.canvas.type(item) == "image"
        ]
        return polygons, images

    map_tab.view_mode = "normal"
    polygons, images = fills()
    assert polygons == [] and images == []
    map_tab.view_mode = "brightness"
    polygons, images = fills()
    assert polygons and not images
    map_tab.view_mode = "floors"
    polygons, images = fills()
    assert polygons or images
    map_tab.view_mode = "ceilings"
    polygons, images = fills()
    assert polygons or images
    tab.wad.undo.mark_saved()
    close_tabs(editor)


def test_udb_radial_and_place_things_shape_options(
    root, tmp_path, fixture_dir
) -> None:
    from fcdoomwad.core.maps.model import MapSet

    editor = make_editor(root, tmp_path)
    tab, map_tab = open_map(root, editor, tmp_path, fixture_dir, "shapeopts.wad")
    map_tab.map = MapSet("SHAPE")
    map_tab.snap_to_grid = False
    map_tab.shape_radial = True
    map_tab._start_draw(50, 50, "rectangle")
    map_tab._handle_draw_click(70, 60)
    coords = {(v.x, v.y) for v in map_tab.map.vertices}
    assert {(30, 40), (70, 40), (70, 60), (30, 60)} <= coords
    map_tab.map_undo.mark_saved()

    map_tab.map = MapSet("THINGS")
    map_tab.snap_to_grid = False
    map_tab.shape_radial = False
    map_tab.place_things_at_vertices = True
    map_tab._start_draw(0, 0, "rectangle")
    map_tab._handle_draw_click(32, 32)
    assert len(map_tab.map.things) == 4
    assert len(map_tab.map.linedefs) == 0
    map_tab.map_undo.mark_saved()
    tab.wad.undo.mark_saved()
    close_tabs(editor)


def test_udb_donut_triangulation_has_no_hole_triangles() -> None:
    from fcdoomwad.core.maps.model import MapSet
    from fcdoomwad.core.maps.triangulate import (
        classify_polygon_loops,
        polygon_area,
        triangulate_with_holes,
    )

    mapset = MapSet("DONUT")
    outer = mapset.new_sector(0, 128, "FLOOR1", "FLOOR1", 160, 0, 0)
    inner = mapset.new_sector(0, 128, "FLOOR1", "FLOOR1", 160, 0, 0)
    outer_points = [(0, 0), (0, 10), (10, 10), (10, 0)]
    inner_points = [(3, 3), (3, 7), (7, 7), (7, 3)]
    outer_vertices = [mapset.new_vertex(x, y) for x, y in outer_points]
    inner_vertices = [mapset.new_vertex(x, y) for x, y in inner_points]
    for index in range(4):
        mapset.new_linedef(
            outer_vertices[index],
            outer_vertices[(index + 1) % 4],
            front=mapset.new_sidedef(middle="STARTAN3", sector=outer),
        )
        mapset.new_linedef(
            inner_vertices[index],
            inner_vertices[(index + 1) % 4],
            front=mapset.new_sidedef(middle="STARTAN3", sector=inner),
            back=mapset.new_sidedef(middle="STARTAN3", sector=outer),
        )
    groups = classify_polygon_loops(mapset.sector_polygons(outer))
    assert len(groups) == 1
    outer_loop, holes = groups[0]
    assert len(holes) == 1
    triangles = triangulate_with_holes(outer_loop, holes)
    assert abs(
        sum(abs(polygon_area(list(triangle))) for triangle in triangles) - 84.0
    ) < 1e-6
    for triangle in triangles:
        cx = sum(point[0] for point in triangle) / 3
        cy = sum(point[1] for point in triangle) / 3
        assert not (3 < cx < 7 and 3 < cy < 7)


def test_udb_geometry_cleanup_removes_stacked_linedefs() -> None:
    from fcdoomwad.core.maps.geometry import clean_geometry
    from fcdoomwad.core.maps.model import MapSet

    mapset = MapSet("CLEAN")
    sector = mapset.new_sector(0, 128, "FLOOR1", "FLOOR1", 160, 0, 0)
    a = mapset.new_vertex(0, 0)
    mid = mapset.new_vertex(5, 0)
    b = mapset.new_vertex(10, 0)
    mapset.new_linedef(
        a, b, front=mapset.new_sidedef(middle="STARTAN3", sector=sector)
    )
    mapset.new_linedef(
        a, mid, front=mapset.new_sidedef(middle="STARTAN3", sector=sector)
    )
    clean_geometry(mapset)
    keys = [tuple(sorted((line.v1.id, line.v2.id))) for line in mapset.linedefs]
    assert len(keys) == len(set(keys))
    assert len(mapset.linedefs) == 2
    assert {(line.v1.x, line.v1.y, line.v2.x, line.v2.y) for line in mapset.linedefs} == {
        (0, 0, 5, 0),
        (5, 0, 10, 0),
    }


def test_udb_cleanup_loose_geometry_removes_duplicates_and_orphans() -> None:
    from fcdoomwad.core.maps.geometry import cleanup_loose_geometry
    from fcdoomwad.core.maps.model import MapSet

    mapset = MapSet("CLEANUP")
    sector = mapset.new_sector(0, 128, "FLOOR1", "CEIL1", 160, 0, 0)
    first_a = mapset.new_vertex(0, 0)
    first_b = mapset.new_vertex(64, 0)
    duplicate_a = mapset.new_vertex(0, 0)
    duplicate_b = mapset.new_vertex(64, 0)
    unused = mapset.new_vertex(128, 128)
    mapset.new_linedef(
        first_a,
        first_b,
        front=mapset.new_sidedef(middle="STARTAN3", sector=sector),
    )
    mapset.new_linedef(
        duplicate_a,
        duplicate_b,
        front=mapset.new_sidedef(middle="STARTAN3", sector=sector),
    )

    report = cleanup_loose_geometry(mapset)
    assert report["vertices_removed"] == 3
    assert report["linedefs_removed"] == 1
    assert report["sidedefs_removed"] == 1
    assert isinstance(report["references_repaired"], int)
    assert len(mapset.vertices) == 2
    assert len(mapset.linedefs) == 1
    assert len(mapset.sidedefs) == 1
    assert unused not in mapset.vertices
    assert mapset.validate() == []


def test_udb_duplicate_linedef_cleanup_preserves_reversed_sides() -> None:
    from fcdoomwad.core.maps.geometry import clean_geometry
    from fcdoomwad.core.maps.model import MapSet, LINEDEF_FLAG_TWO_SIDED

    mapset = MapSet("REVERSED_DUPLICATE")
    front_sector = mapset.new_sector(0, 128, "FLOOR1", "CEIL1", 160, 0, 1)
    back_sector = mapset.new_sector(16, 112, "FLOOR2", "CEIL2", 144, 0, 2)
    first = mapset.new_vertex(0, 0)
    second = mapset.new_vertex(64, 0)
    mapset.new_linedef(
        first,
        second,
        front=mapset.new_sidedef(middle="STARTAN3", sector=front_sector),
    )
    mapset.new_linedef(
        second,
        first,
        front=mapset.new_sidedef(middle="STONE1", sector=back_sector),
    )

    clean_geometry(mapset)
    assert len(mapset.linedefs) == 1
    line = mapset.linedefs[0]
    assert line.front is not None and line.back is not None
    assert line.front.sector is front_sector
    assert line.back.sector is back_sector
    assert line.flags & LINEDEF_FLAG_TWO_SIDED
    assert line.front.middle == "STARTAN3"
    assert line.back.middle == "STONE1"
    assert mapset.validate() == []


def test_udb_cleanup_loose_geometry_is_undoable(
    root, tmp_path, fixture_dir
) -> None:
    from fcdoomwad.core.maps.model import MapSet

    editor = make_editor(root, tmp_path)
    tab, map_tab = open_map(
        root, editor, tmp_path, fixture_dir, "cleanup_undo.wad"
    )
    mapset = MapSet("CLEANUP")
    sector = mapset.new_sector(0, 128, "FLOOR1", "CEIL1", 160, 0, 0)
    first_a = mapset.new_vertex(0, 0)
    first_b = mapset.new_vertex(64, 0)
    second_a = mapset.new_vertex(0, 0)
    second_b = mapset.new_vertex(64, 0)
    for start, end in ((first_a, first_b), (second_a, second_b)):
        mapset.new_linedef(
            start,
            end,
            front=mapset.new_sidedef(middle="STARTAN3", sector=sector),
        )
    map_tab.map = mapset
    map_tab.cleanup_loose_geometry()
    assert len(map_tab.map.linedefs) == 1
    assert map_tab.map_undo.is_modified
    map_tab.undo()
    assert len(map_tab.map.linedefs) == 2
    assert len(map_tab.map.vertices) == 4
    map_tab.map_undo.mark_saved()
    tab.wad.undo.mark_saved()
    close_tabs(editor)


def test_udb_draw_adjacent_sector_reuses_shared_wall(
    root, tmp_path, fixture_dir
) -> None:
    from fcdoomwad.core.maps.model import (
        LINEDEF_FLAG_IMPASSABLE,
        LINEDEF_FLAG_TWO_SIDED,
        MapSet,
    )

    editor = make_editor(root, tmp_path)
    tab, map_tab = open_map(root, editor, tmp_path, fixture_dir, "sharedwall.wad")
    mapset = MapSet("SHARED")
    sector = mapset.new_sector(0, 128, "FLOOR1", "FLOOR1", 160, 0, 0)
    points = [(0, 0), (0, 10), (10, 10), (10, 0)]
    vertices = [mapset.new_vertex(x, y) for x, y in points]
    for index in range(4):
        mapset.new_linedef(
            vertices[index],
            vertices[(index + 1) % 4],
            flags=LINEDEF_FLAG_IMPASSABLE,
            front=mapset.new_sidedef(middle="STARTAN3", sector=sector),
        )
    map_tab.map = mapset
    map_tab.scale = 4.0
    map_tab.snap_to_grid = False
    map_tab.snap_to_geometry = False
    map_tab._start_draw(10, 0, "lines")
    map_tab._handle_draw_click(20, 0)
    map_tab._handle_draw_click(20, 10)
    map_tab._handle_draw_click(10, 10)
    map_tab._handle_draw_click(10, 0)
    assert not map_tab.draw_mode
    assert len(map_tab.map.sectors) == 2
    assert len(map_tab.map.linedefs) == 7
    shared = [
        line for line in map_tab.map.linedefs
        if {line.v1.x, line.v2.x} == {10} and {line.v1.y, line.v2.y} == {0, 10}
    ]
    assert len(shared) == 1
    assert shared[0].front is not None and shared[0].back is not None
    assert shared[0].front.middle == "-"
    assert shared[0].back.middle == "-"
    assert shared[0].flags & LINEDEF_FLAG_TWO_SIDED
    assert not (shared[0].flags & LINEDEF_FLAG_IMPASSABLE)
    for line in map_tab.map.linedefs:
        if line.back is None:
            assert line.flags & LINEDEF_FLAG_IMPASSABLE
            assert not (line.flags & LINEDEF_FLAG_TWO_SIDED)
        else:
            assert line.flags & LINEDEF_FLAG_TWO_SIDED
    keys = [tuple(sorted((line.v1.id, line.v2.id))) for line in map_tab.map.linedefs]
    assert len(keys) == len(set(keys))
    map_tab.map_undo.mark_saved()
    tab.wad.undo.mark_saved()
    close_tabs(editor)


def test_udb_make_sector_from_selected_lines(root, tmp_path, fixture_dir) -> None:
    from fcdoomwad.core.maps.model import (
        LINEDEF_FLAG_IMPASSABLE,
        LINEDEF_FLAG_TWO_SIDED,
        MapSet,
    )

    editor = make_editor(root, tmp_path)
    tab, map_tab = open_map(root, editor, tmp_path, fixture_dir, "makefromlines.wad")
    mapset = MapSet("MAKE")
    points = [(0, 0), (0, 32), (32, 32), (32, 0)]
    vertices = [mapset.new_vertex(x, y) for x, y in points]
    lines = [
        mapset.new_linedef(
            vertices[index], vertices[(index + 1) % 4]
        )
        for index in range(4)
    ]
    map_tab.map = mapset
    map_tab.mode = "lines"
    map_tab.mode_var.set("lines")
    map_tab.selected = set(lines)
    map_tab.selection_order = list(lines)
    map_tab._invalidate()
    map_tab._render()
    map_tab._on_key(key_event("m"))
    assert len(map_tab.map.sectors) == 1
    sector = map_tab.map.sectors[0]
    assert map_tab.mode == "lines"
    assert map_tab.selected == set(map_tab.map.linedefs)
    for line in map_tab.map.linedefs:
        assert line.front is not None
        assert line.back is None
        assert line.front.sector is sector
        assert line.flags & LINEDEF_FLAG_IMPASSABLE
        assert not (line.flags & LINEDEF_FLAG_TWO_SIDED)
    assert set(sector.lines) == set(map_tab.map.linedefs)
    map_tab.undo()
    assert len(map_tab.map.sectors) == 0
    assert len(map_tab.map.linedefs) == 4
    assert all(line.front is None and line.back is None for line in map_tab.map.linedefs)
    map_tab.map_undo.mark_saved()
    tab.wad.undo.mark_saved()
    close_tabs(editor)


def test_udb_make_sector_from_existing_boundary(root, tmp_path, fixture_dir) -> None:
    editor = make_editor(root, tmp_path)
    tab, map_tab = open_map(root, editor, tmp_path, fixture_dir, "makefromboundary.wad")
    old_sector = map_tab.map.sectors[0]
    expected = (
        old_sector.floor_height,
        old_sector.ceiling_height,
        old_sector.floor_texture,
        old_sector.ceiling_texture,
        old_sector.light,
        old_sector.special,
        old_sector.tag,
    )
    lines = list(map_tab.map.linedefs)
    map_tab.mode = "lines"
    map_tab.mode_var.set("lines")
    map_tab.selected = set(lines)
    map_tab.selection_order = lines
    map_tab.make_sector_from_selection()
    assert len(map_tab.map.sectors) == 1
    new_sector = map_tab.map.sectors[0]
    assert new_sector is not old_sector
    assert (
        new_sector.floor_height,
        new_sector.ceiling_height,
        new_sector.floor_texture,
        new_sector.ceiling_texture,
        new_sector.light,
        new_sector.special,
        new_sector.tag,
    ) == expected
    assert len(map_tab.map.linedefs) == 4
    for line in map_tab.map.linedefs:
        assert line.front is not None
        assert line.back is None
        assert line.front.sector is new_sector
    map_tab.undo()
    assert len(map_tab.map.sectors) == 1
    restored = map_tab.map.sectors[0]
    assert restored.id == old_sector.id
    for line in map_tab.map.linedefs:
        assert line.front is not None
        assert line.front.sector is restored
    map_tab.map_undo.mark_saved()
    tab.wad.undo.mark_saved()
    close_tabs(editor)


def test_udb_make_sector_rejects_open_selection(
    root, tmp_path, fixture_dir, monkeypatch
) -> None:
    errors = []
    monkeypatch.setattr(
        "fcdoomwad.ui.map_tab.messagebox.showerror",
        lambda title, message, **_kwargs: errors.append((title, message)),
    )
    editor = make_editor(root, tmp_path)
    tab, map_tab = open_map(root, editor, tmp_path, fixture_dir, "openlines.wad")
    before = map_tab.map.to_state()
    lines = list(map_tab.map.linedefs)[:3]
    map_tab.mode = "lines"
    map_tab.mode_var.set("lines")
    map_tab.selected = set(lines)
    map_tab.selection_order = lines
    map_tab.make_sector_from_selection()
    assert errors == [
        ("Make Sector", "A sector needs to be a fully closed polygon")
    ]
    assert map_tab.map.to_state() == before
    assert not map_tab.map_undo.is_modified
    map_tab.map_undo.mark_saved()
    tab.wad.undo.mark_saved()
    close_tabs(editor)


def test_udb_make_sector_merges_coincident_edges(
    root, tmp_path, fixture_dir
) -> None:
    from fcdoomwad.core.maps.model import (
        LINEDEF_FLAG_IMPASSABLE,
        LINEDEF_FLAG_TWO_SIDED,
        MapSet,
    )

    editor = make_editor(root, tmp_path)
    tab, map_tab = open_map(root, editor, tmp_path, fixture_dir, "coincident.wad")
    mapset = MapSet("COINCIDENT")
    old_sector = mapset.new_sector(0, 128, "FLOOR1", "FLOOR1", 160, 0, 1)
    other_sector = mapset.new_sector(0, 128, "FLOOR1", "FLOOR1", 160, 0, 2)
    v0 = mapset.new_vertex(0, 0)
    v1 = mapset.new_vertex(64, 0)
    v2 = mapset.new_vertex(0, 64)
    first = mapset.new_linedef(
        v0,
        v1,
        front=mapset.new_sidedef(middle="STARTAN3", sector=old_sector),
    )
    duplicate = mapset.new_linedef(
        v1,
        v0,
        front=mapset.new_sidedef(middle="STARTAN3", sector=other_sector),
    )
    third = mapset.new_linedef(v1, v2)
    fourth = mapset.new_linedef(v2, v0)
    selected = {first, duplicate, third, fourth}
    map_tab.map = mapset
    map_tab.mode = "lines"
    map_tab.mode_var.set("lines")
    map_tab.selected = set(selected)
    map_tab.selection_order = list(selected)
    map_tab._invalidate()
    map_tab._render()
    map_tab.make_sector_from_selection()
    assert duplicate not in map_tab.map.linedefs
    assert first in map_tab.map.linedefs
    assert first.front is not None
    assert first.back is not None
    assert first.front.sector is old_sector
    new_sector = next(
        sector for sector in map_tab.map.sectors
        if sector is not old_sector and sector is not other_sector
    )
    assert first.back.sector is new_sector
    assert first.flags & LINEDEF_FLAG_TWO_SIDED
    assert first.front.middle == "-"
    assert first.back.middle == "-"
    assert other_sector not in map_tab.map.sectors
    for line in (third, fourth):
        assert line.front is not None
        assert line.front.sector is new_sector
        assert line.flags & LINEDEF_FLAG_IMPASSABLE
    map_tab.map_undo.mark_saved()
    tab.wad.undo.mark_saved()
    close_tabs(editor)


def test_udb_make_sector_preserves_internal_geometry(
    root, tmp_path, fixture_dir
) -> None:
    from fcdoomwad.core.maps.model import MapSet

    editor = make_editor(root, tmp_path)
    tab, map_tab = open_map(root, editor, tmp_path, fixture_dir, "makeinternal.wad")
    mapset = MapSet("INTERNAL")
    outer = mapset.new_sector(0, 128, "FLOOR1", "FLOOR1", 160, 0, 1)
    inner = mapset.new_sector(0, 128, "FLOOR1", "FLOOR1", 160, 0, 2)
    outer_points = [(0, 0), (0, 100), (100, 100), (100, 0)]
    inner_points = [(25, 25), (25, 75), (75, 75), (75, 25)]
    outer_vertices = [mapset.new_vertex(x, y) for x, y in outer_points]
    inner_vertices = [mapset.new_vertex(x, y) for x, y in inner_points]
    outer_lines = []
    for index in range(4):
        outer_lines.append(
            mapset.new_linedef(
                outer_vertices[index],
                outer_vertices[(index + 1) % 4],
                front=mapset.new_sidedef(middle="STARTAN3", sector=outer),
            )
        )
    inner_lines = []
    for index in range(4):
        inner_lines.append(
            mapset.new_linedef(
                inner_vertices[index],
                inner_vertices[(index + 1) % 4],
                front=mapset.new_sidedef(middle="STARTAN3", sector=inner),
                back=mapset.new_sidedef(middle="STARTAN3", sector=outer),
            )
        )
    inner_state = [
        (
            line.flags,
            line.front.sector,
            line.back.sector,
            line.front.middle,
            line.back.middle,
        )
        for line in inner_lines
    ]
    map_tab.map = mapset
    map_tab.mode = "lines"
    map_tab.mode_var.set("lines")
    map_tab.selected = set(outer_lines)
    map_tab.selection_order = outer_lines
    map_tab._invalidate()
    map_tab._render()
    map_tab.make_sector_from_selection()
    assert inner in map_tab.map.sectors
    assert outer in map_tab.map.sectors
    new_sector = next(
        sector for sector in map_tab.map.sectors
        if sector not in (outer, inner)
    )
    for line, expected in zip(inner_lines, inner_state):
        assert line.front.sector is inner
        assert line.back.sector is new_sector
        assert line.flags & 0x0004
        assert line.front.middle == expected[3]
        assert line.back.middle == expected[4]
    assert map_tab.map.validate() == []
    for line in outer_lines:
        assert line.front is not None
        assert line.front.sector is new_sector
    map_tab.map_undo.mark_saved()
    tab.wad.undo.mark_saved()
    close_tabs(editor)


def test_udb_make_sector_splits_existing_sector(root, tmp_path, fixture_dir) -> None:
    from fcdoomwad.core.maps.model import MapSet

    editor = make_editor(root, tmp_path)
    tab, map_tab = open_map(root, editor, tmp_path, fixture_dir, "splitsector.wad")
    mapset = MapSet("SPLIT")
    outer = mapset.new_sector(0, 128, "FLOOR1", "FLOOR1", 160, 0, 0)
    outer_points = [(0, 0), (0, 10), (10, 10), (10, 0)]
    outer_vertices = [mapset.new_vertex(x, y) for x, y in outer_points]
    for index in range(4):
        mapset.new_linedef(
            outer_vertices[index],
            outer_vertices[(index + 1) % 4],
            front=mapset.new_sidedef(middle="STARTAN3", sector=outer),
        )
    inner_points = [(3, 3), (3, 7), (7, 7), (7, 3)]
    inner_vertices = [mapset.new_vertex(x, y) for x, y in inner_points]
    for index in range(4):
        mapset.new_linedef(
            inner_vertices[index], inner_vertices[(index + 1) % 4]
        )
    map_tab.map = mapset
    map_tab._make_sector_at(5, 5)
    assert len(map_tab.map.sectors) == 2
    new_sector = next(sector for sector in map_tab.map.sectors if sector is not outer)
    assert new_sector in map_tab.selected
    assert len(new_sector.sides) == 4
    assert len(outer.sides) == 8
    assert all(line.front is not None or line.back is not None for line in map_tab.map.linedefs)
    map_tab.map_undo.mark_saved()
    tab.wad.undo.mark_saved()
    close_tabs(editor)


def test_udb_continuous_drawing_stays_active(root, tmp_path, fixture_dir) -> None:
    from fcdoomwad.core.maps.model import MapSet

    editor = make_editor(root, tmp_path)
    tab, map_tab = open_map(root, editor, tmp_path, fixture_dir, "continuous.wad")
    map_tab.map = MapSet("CONT")
    map_tab.snap_to_grid = False
    map_tab.snap_to_geometry = False
    map_tab.continuous_drawing = True
    map_tab.scale = 4.0
    map_tab._start_draw(0, 0, "lines")
    map_tab._handle_draw_click(64, 0)
    map_tab._finish_draw(closed=False)
    assert map_tab.draw_mode is True
    assert not map_tab.draw_points
    map_tab.continuous_drawing = False
    map_tab._cancel_draw()
    map_tab.map_undo.mark_saved()
    tab.wad.undo.mark_saved()
    close_tabs(editor)


def test_udb_selected_sector_hole_is_not_filled(root, tmp_path, fixture_dir) -> None:
    from fcdoomwad.core.maps.model import MapSet
    from fcdoomwad.ui.map_tab import SELECTION_COLOR

    editor = make_editor(root, tmp_path)
    tab, map_tab = open_map(root, editor, tmp_path, fixture_dir, "donutfills.wad")
    mapset = MapSet("DONUTFILL")
    outer = mapset.new_sector(0, 128, "FLOOR1", "FLOOR1", 160, 0, 0)
    inner = mapset.new_sector(0, 128, "FLOOR1", "FLOOR1", 160, 0, 0)
    outer_points = [(0, 0), (0, 10), (10, 10), (10, 0)]
    inner_points = [(3, 3), (3, 7), (7, 7), (7, 3)]
    outer_vertices = [mapset.new_vertex(x, y) for x, y in outer_points]
    inner_vertices = [mapset.new_vertex(x, y) for x, y in inner_points]
    for index in range(4):
        mapset.new_linedef(
            outer_vertices[index], outer_vertices[(index + 1) % 4],
            front=mapset.new_sidedef(middle="STARTAN3", sector=outer),
        )
        mapset.new_linedef(
            inner_vertices[index], inner_vertices[(index + 1) % 4],
            front=mapset.new_sidedef(middle="STARTAN3", sector=inner),
            back=mapset.new_sidedef(middle="STARTAN3", sector=outer),
        )
    map_tab.map = mapset
    map_tab.mode = "sectors"
    map_tab.view_mode = "normal"
    map_tab.selected = {outer}

    def fills_at(x, y):
        map_tab.canvas.delete("all")
        map_tab._render_sector_fills(-1e9, -1e9, 1e9, 1e9)
        sx, sy = map_tab._world_to_screen(x, y)
        result = []
        for item in map_tab.canvas.find_all():
            if map_tab.canvas.type(item) != "polygon":
                continue
            coords = map_tab.canvas.coords(item)
            points = list(zip(coords[0::2], coords[1::2]))
            inside = False
            previous = len(points) - 1
            for index, (px, py) in enumerate(points):
                qx, qy = points[previous]
                if ((py > sy) != (qy > sy)) and (
                    sx < (qx - px) * (sy - py) / ((qy - py) or 1e-30) + px
                ):
                    inside = not inside
                previous = index
            if inside:
                result.append(map_tab.canvas.itemcget(item, "fill"))
        return result

    assert SELECTION_COLOR in fills_at(1, 1)
    assert SELECTION_COLOR not in fills_at(5, 5)
    map_tab.map_undo.mark_saved()
    tab.wad.undo.mark_saved()
    close_tabs(editor)


def test_udb_selected_containing_sector_respects_nested_sectors(
    root, tmp_path, fixture_dir
) -> None:
    from fcdoomwad.core.maps.model import MapSet, point_in_polygon
    from fcdoomwad.core.maps.triangulate import (
        classify_polygon_loops,
        triangulate_with_holes,
    )

    editor = make_editor(root, tmp_path)
    tab, map_tab = open_map(
        root, editor, tmp_path, fixture_dir, "nested_highlight.wad"
    )
    root.update()
    mapset = MapSet("NESTED")
    parent = mapset.new_sector(0, 128, "FLOOR1", "CEIL1", 160, 0, 1)
    inner = mapset.new_sector(16, 112, "FLOOR2", "CEIL2", 144, 0, 2)
    for sector, points, self_referencing in (
        (parent, [(0, 0), (0, 100), (100, 100), (100, 0)], False),
        (inner, [(20, 20), (20, 80), (80, 80), (80, 20)], True),
    ):
        vertices = [mapset.new_vertex(x, y) for x, y in points]
        for index, vertex in enumerate(vertices):
            next_vertex = vertices[(index + 1) % 4]
            front = mapset.new_sidedef(sector=sector)
            back = (
                mapset.new_sidedef(sector=sector)
                if self_referencing
                else None
            )
            mapset.new_linedef(vertex, next_vertex, front=front, back=back)
    map_tab.map = mapset
    map_tab._invalidate()
    loop = map_tab.map.sector_polygons(inner)[0]
    point = (
        sum(x for x, _y in loop) / len(loop),
        sum(y for _x, y in loop) / len(loop),
    )
    assert map_tab.map.sector_contains_point(inner, *point)

    highlight_loops = map_tab._sector_highlight_loops(parent)
    triangles = [
        triangle
        for outer, holes in classify_polygon_loops(highlight_loops)
        for triangle in triangulate_with_holes(outer, holes)
    ]
    assert not any(point_in_polygon(*point, triangle) for triangle in triangles)
    close_tabs(editor)


def test_udb_repair_sectors_dialog_is_undoable(
    root, tmp_path, fixture_dir
) -> None:
    from tkinter import ttk
    from fcdoomwad.core.maps.model import MapSet

    editor = make_editor(root, tmp_path)
    tab, map_tab = open_map(
        root, editor, tmp_path, fixture_dir, "repair_sectors.wad"
    )
    root.update()
    mapset = MapSet("REPAIR")
    parent = mapset.new_sector(0, 128, "FLOOR1", "CEIL1", 160, 0, 1)
    child = mapset.new_sector(32, 96, "FLOOR2", "CEIL2", 144, 0, 2)
    loops = (
        (parent, [(0, 0), (0, 100), (100, 100), (100, 0)], False),
        (child, [(20, 20), (20, 80), (80, 80), (80, 20)], True),
    )
    for sector, points, self_referencing in loops:
        vertices = [mapset.new_vertex(x, y) for x, y in points]
        for index, vertex in enumerate(vertices):
            next_vertex = vertices[(index + 1) % len(vertices)]
            front = mapset.new_sidedef(
                upper="STONE1", lower="STONE2", sector=sector
            )
            back = (
                mapset.new_sidedef(
                    upper="STONE1", lower="STONE2", sector=sector
                )
                if self_referencing
                else None
            )
            mapset.new_linedef(vertex, next_vertex, front=front, back=back)
    map_tab.map = mapset
    map_tab.selected = {parent}

    map_tab.show_repair_sectors()
    root.update()
    def descendants(widget):
        for child in widget.winfo_children():
            yield child
            yield from descendants(child)

    dialogs = [
        widget
        for widget in descendants(root)
        if isinstance(widget, tk.Toplevel)
    ]
    assert dialogs
    dialog = dialogs[-1]
    listing = next(
        widget for widget in descendants(dialog) if isinstance(widget, tk.Listbox)
    )
    listing.selection_clear(0, tk.END)
    listing.selection_set(0)
    repair_button = next(
        widget
        for widget in descendants(dialog)
        if isinstance(widget, ttk.Button) and widget.cget("text") == "Repair"
    )
    repair_button.invoke()
    root.update()

    assert len(map_tab.map.sector_polygons(map_tab.map.sectors[0])) == 2
    assert all(
        line.front is not None
        and line.back is not None
        and line.front.sector is not line.back.sector
        for line in map_tab.map.sectors[1].lines
    )
    assert map_tab.map_undo.is_modified
    map_tab.undo()
    assert len(map_tab.map.sector_polygons(map_tab.map.sectors[0])) == 1
    assert all(
        line.front is not None
        and line.back is not None
        and line.front.sector is line.back.sector
        for line in map_tab.map.sectors[1].lines
    )
    map_tab.map_undo.mark_saved()
    tab.wad.undo.mark_saved()
    close_tabs(editor)


def test_udb_open_line_inside_sector_is_two_sided(root, tmp_path, fixture_dir) -> None:
    from fcdoomwad.core.maps.model import MapSet

    editor = make_editor(root, tmp_path)
    tab, map_tab = open_map(root, editor, tmp_path, fixture_dir, "openline.wad")
    mapset = MapSet("OPEN")
    sector = mapset.new_sector(0, 128, "FLOOR1", "FLOOR1", 160, 0, 0)
    points = [(0, 0), (0, 10), (10, 10), (10, 0)]
    vertices = [mapset.new_vertex(x, y) for x, y in points]
    for index in range(4):
        mapset.new_linedef(
            vertices[index], vertices[(index + 1) % 4],
            front=mapset.new_sidedef(middle="STARTAN3", sector=sector),
        )
    map_tab.map = mapset
    map_tab.scale = 4.0
    map_tab.snap_to_grid = False
    map_tab.snap_to_geometry = False
    map_tab._start_draw(2, 5, "lines")
    map_tab._handle_draw_click(8, 5)
    map_tab._finish_draw(closed=False)
    new_line = next(
        line for line in map_tab.map.linedefs
        if {line.v1.x, line.v2.x} == {2, 8} and {line.v1.y, line.v2.y} == {5}
    )
    assert new_line.front is not None and new_line.back is not None
    assert new_line.front.sector is sector
    assert new_line.back.sector is sector
    assert new_line.front.middle == "-"
    assert new_line.back.middle == "-"
    map_tab.map_undo.mark_saved()
    tab.wad.undo.mark_saved()
    close_tabs(editor)


def test_udb_3d_pick_floor_uses_ring_triangles() -> None:
    from fcdoomwad.core.maps.model import MapSet
    from fcdoomwad.core.maps.triangulate import polygon_area
    from fcdoomwad.ui.map3d_pick import VisualPickScene

    mapset = MapSet("DONUT3D")
    outer = mapset.new_sector(0, 128, "FLOOR1", "FLOOR1", 160, 0, 0)
    inner = mapset.new_sector(0, 128, "FLOOR1", "FLOOR1", 160, 0, 0)
    outer_points = [(0, 0), (0, 10), (10, 10), (10, 0)]
    inner_points = [(3, 3), (3, 7), (7, 7), (7, 3)]
    outer_vertices = [mapset.new_vertex(x, y) for x, y in outer_points]
    inner_vertices = [mapset.new_vertex(x, y) for x, y in inner_points]
    for index in range(4):
        mapset.new_linedef(
            outer_vertices[index], outer_vertices[(index + 1) % 4],
            front=mapset.new_sidedef(middle="STARTAN3", sector=outer),
        )
        mapset.new_linedef(
            inner_vertices[index], inner_vertices[(index + 1) % 4],
            front=mapset.new_sidedef(middle="STARTAN3", sector=inner),
            back=mapset.new_sidedef(middle="STARTAN3", sector=outer),
        )
    scene = VisualPickScene(mapset)
    floor = scene.by_key[("floor", outer.id)]
    area = 0.0
    for triangle in floor.triangles:
        area += abs(
            polygon_area(
                [
                    (triangle[0][0], triangle[0][1]),
                    (triangle[1][0], triangle[1][1]),
                    (triangle[2][0], triangle[2][1]),
                ]
            )
        )
        cx = sum(point[0] for point in triangle) / 3
        cy = sum(point[1] for point in triangle) / 3
        assert not (3 < cx < 7 and 3 < cy < 7)
    assert abs(area - 84.0) < 1e-6


def test_udb_test_from_position_builds_full_temp_wad(
    root, tmp_path, fixture_dir, monkeypatch
) -> None:
    import fcdoomwad.ui.map_tab as map_tab_module
    from fcdoomwad.core.wad import WadFile
    from pathlib import Path

    editor = make_editor(root, tmp_path)
    tab, map_tab = open_map(root, editor, tmp_path, fixture_dir, "testfrompos.wad")
    captured = {}

    class FakeProcess:
        def poll(self):
            return None

    def fake_launch(prefs, wad):
        captured["path"] = wad.path
        return FakeProcess()

    monkeypatch.setattr(map_tab_module, "launch_game", fake_launch)
    monkeypatch.setattr(tab, "_schedule_game_reap", lambda: None)
    map_tab.test_map_from_position(128, 128)
    path = captured.get("path")
    assert path is not None and Path(path).exists()
    temp = WadFile.load(path)
    assert temp.find_lump("MAP01") >= 0
    assert temp.find_lump("FLOOR1") >= 0
    assert temp.find_lump("PATCH1") >= 0
    Path(path).unlink(missing_ok=True)
    map_tab.map_undo.mark_saved()
    tab.wad.undo.mark_saved()
    close_tabs(editor)


def test_udb_visual_flood_selection(root, tmp_path, fixture_dir) -> None:
    from fcdoomwad.ui.map3d_tab import MAP3D_AVAILABLE

    if not MAP3D_AVAILABLE:
        pytest.skip("3D backend is unavailable")
    editor = make_editor(root, tmp_path)
    tab, map_tab = open_map(root, editor, tmp_path, fixture_dir, "floodselect.wad")
    editor.open_map_3d(map_tab)
    root.update()
    view = collect(editor, Map3DTab)[0]
    walls = [surface for surface in view.pick_scene.surfaces if surface.side is not None]
    assert walls
    view._select_surface(walls[0], 0x0001)
    assert len(view.selected_surfaces) >= 1
    if len(walls) > 1:
        assert len(view.selected_surfaces) >= 2
    view._clear_visual_selection()
    view._select_surface(walls[0], 0x0004)
    assert len(view.selected_surfaces) >= 1
    map_tab.map_undo.mark_saved()
    tab.wad.undo.mark_saved()
    close_tabs(editor)


def test_udb_visual_vertical_fly_actions(root, tmp_path, fixture_dir) -> None:
    from fcdoomwad.ui.map3d_tab import MAP3D_AVAILABLE

    if not MAP3D_AVAILABLE:
        pytest.skip("3D backend is unavailable")
    editor = make_editor(root, tmp_path)
    tab, map_tab = open_map(root, editor, tmp_path, fixture_dir, "verticalfly.wad")
    editor.open_map_3d(map_tab)
    root.update()
    view = collect(editor, Map3DTab)[0]
    editor.prefs.set(
        "keybinds",
        {"visual.move_up": "r", "visual.move_down": "v"},
    )
    view.camera_x = 128.0
    view.camera_y = 128.0
    view.camera_z = 64.0
    view.yaw = 0.0
    view.pitch = 0.0
    view.move_speed = 600.0
    view._on_key_press(key_event("r"))
    assert "moveup" in view.keys
    view._last_tick_time = time.monotonic() - 0.1
    before = view.camera_z
    view._update_movement()
    assert view.camera_z > before
    view._on_key_release(key_event("r"))
    assert "moveup" not in view.keys
    view._on_key_press(key_event("v"))
    assert "movedown" in view.keys
    view._last_tick_time = time.monotonic() - 0.1
    raised = view.camera_z
    view._update_movement()
    assert view.camera_z < raised
    view._on_key_release(key_event("v"))
    map_tab.map_undo.mark_saved()
    tab.wad.undo.mark_saved()
    close_tabs(editor)


def test_udb_visual_orbit_and_move_camera_to_cursor(
    root, tmp_path, fixture_dir
) -> None:
    from fcdoomwad.ui.map3d_tab import MAP3D_AVAILABLE

    if not MAP3D_AVAILABLE:
        pytest.skip("3D backend is unavailable")
    editor = make_editor(root, tmp_path)
    tab, map_tab = open_map(root, editor, tmp_path, fixture_dir, "orbit.wad")
    editor.open_map_3d(map_tab)
    root.update()
    view = collect(editor, Map3DTab)[0]

    view.camera_x = 128.0
    view.camera_y = 128.0
    view.camera_z = 64.0
    view.yaw = 0.0
    view.pitch = 0.0
    view._orbit_center = None
    view._orbit_radius = 0.0
    view._capture_active = True
    view._aim_pick_point = lambda: (200.0, 128.0, 64.0)
    view.mouse_capture = SimpleNamespace(
        warp_to_center=lambda _width, _height: None
    )
    view.canvas = SimpleNamespace(
        winfo_width=lambda: 400,
        winfo_height=lambda: 200,
    )
    view.keys = {"orbit"}
    view._last_mouse = (200, 100)
    before = (view.camera_x, view.camera_y, view.camera_z)
    view._on_mouse_look(SimpleNamespace(x=280, y=100))
    distance = math.sqrt(
        (view.camera_x - 200.0) ** 2
        + (view.camera_y - 128.0) ** 2
        + (view.camera_z - 64.0) ** 2
    )
    assert abs(distance - 72.0) < 0.1
    assert (view.camera_x, view.camera_y) != before[:2]
    assert view.yaw != 0.0

    view.camera_x = 128.0
    view.camera_y = 128.0
    view.camera_z = 64.0
    view._aim_pick_point = lambda: (100.0, 100.0, 0.0)
    view.move_camera_to_cursor()
    assert abs(view.camera_x - 107.0) < 0.01
    assert abs(view.camera_y - 107.0) < 0.01
    assert abs(view.camera_z - 16.0) < 0.01
    map_tab.map_undo.mark_saved()
    tab.wad.undo.mark_saved()
    close_tabs(editor)


def test_udb_visual_f9_tests_from_player_start(root, tmp_path, fixture_dir) -> None:
    from fcdoomwad.ui.map3d_tab import MAP3D_AVAILABLE

    if not MAP3D_AVAILABLE:
        pytest.skip("3D backend is unavailable")
    editor = make_editor(root, tmp_path)
    tab, map_tab = open_map(root, editor, tmp_path, fixture_dir, "testmapf9.wad")
    editor.open_map_3d(map_tab)
    root.update()
    view = collect(editor, Map3DTab)[0]
    captured = {}
    view.test_map = lambda: captured.setdefault("called", True)
    view._on_key_press(key_event("F9"))
    assert captured.get("called") is True

    calls = []
    start = map_tab.map.things[0]
    view.test_map = lambda: calls.append(True)
    map_tab.test_map_from_position = lambda x, y, angle=None: (
        calls.append((x, y, angle))
    )
    view.test_map()
    view.test_map = Map3DTab.test_map.__get__(view, Map3DTab)
    view.test_map()
    assert calls[-1] == (start.x, start.y, start.angle)
    map_tab.map_undo.mark_saved()
    tab.wad.undo.mark_saved()
    close_tabs(editor)


def test_udb_view_toggle_actions(root, tmp_path, fixture_dir) -> None:
    editor = make_editor(root, tmp_path)
    tab, map_tab = open_map(root, editor, tmp_path, fixture_dir, "viewtoggles.wad")
    assert map_tab.always_show_vertices is True
    map_tab.toggle_always_show_vertices()
    assert map_tab.always_show_vertices is False
    assert editor.prefs.get("map_always_show_vertices") is False
    map_tab.toggle_always_show_vertices()
    assert map_tab.always_show_vertices is True

    assert map_tab.fixed_things_scale is False
    map_tab.toggle_fixed_things_scale()
    assert map_tab.fixed_things_scale is True
    assert editor.prefs.get("map_fixed_things_scale") is True
    map_tab.toggle_fixed_things_scale()
    assert map_tab.fixed_things_scale is False
    map_tab.map_undo.mark_saved()
    tab.wad.undo.mark_saved()
    close_tabs(editor)


def test_udb_new_two_sided_draws_have_no_middle_textures(
    root, tmp_path, fixture_dir
) -> None:
    editor = make_editor(root, tmp_path)
    tab, map_tab = open_map(root, editor, tmp_path, fixture_dir, "cleanhalls.wad")
    before = set(map_tab.map.linedefs)

    map_tab._start_draw(64, 64, "rectangle")
    map_tab._handle_draw_click(128, 128)
    inner_lines = [line for line in map_tab.map.linedefs if line not in before]
    assert inner_lines
    for line in inner_lines:
        assert line.back is not None
        assert line.front.middle == "-"
        assert line.back.middle == "-"

    before = set(map_tab.map.linedefs)
    map_tab._start_draw(80, 80, "grid")
    map_tab._handle_draw_click(144, 144)
    grid_lines = [line for line in map_tab.map.linedefs if line not in before]
    assert grid_lines
    for line in grid_lines:
        if line.back is not None:
            assert line.front.middle == "-"
            assert line.back.middle == "-"
        else:
            assert line.front.middle == "STARTAN3"
    map_tab.map_undo.mark_saved()
    tab.wad.undo.mark_saved()
    close_tabs(editor)
