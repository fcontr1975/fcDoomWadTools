from __future__ import annotations

import pytest

pytest.importorskip("numpy")

from fcdoomwad.core.maps.io_doom import read_doom_map  # noqa: E402
from fcdoomwad.core.maps.mapgroup import detect_map_groups  # noqa: E402
from fcdoomwad.core.wad import WadFile  # noqa: E402
from fcdoomwad.prefs import Preferences  # noqa: E402
from fcdoomwad.resources import ResourceManager  # noqa: E402
from fcdoomwad.ui.map3d_renderer import DoomRenderer  # noqa: E402


def test_textured_bsp_render(fixture_dir, tmp_path) -> None:
    wad = WadFile.load(fixture_dir / "minimal_pwad.wad")
    group = next(
        group for group in detect_map_groups(wad.lumps) if group.marker_name == "MAP01"
    )
    mapset = read_doom_map(wad, group)
    mapset.new_thing(200, 128, 270, 3001, 7)
    resources = ResourceManager(Preferences(tmp_path / "options.cfg"))
    palettes = resources.palette_set(wad)
    renderer = DoomRenderer(wad, group, mapset, resources, palettes)
    assert renderer.valid
    image = renderer.render(160, 100, 128, 128, 41, 0, 0)
    assert image.size == (160, 100)
    colors = image.getcolors(160 * 100)
    assert colors is not None
    assert len(colors) > 4
    assert renderer.stats["walls"] > 0
    assert renderer.stats["flats"] > 0
    assert renderer.stats["things"] > 0
    one_sided = [
        line
        for line in mapset.linedefs
        if line.front is not None and line.back is None
    ]
    assert one_sided
    for line in one_sided:
        line.front.middle = "-"
    missing_wall_image = renderer.render(160, 100, 128, 128, 41, 0, 0)
    missing_wall_colors = {
        color: count
        for count, color in (missing_wall_image.getcolors(160 * 100) or [])
    }
    assert missing_wall_colors.get((255, 0, 255), 0) > 0
    assert missing_wall_colors.get((0, 0, 0), 0) > 0
    renderer.close()
    assert not renderer.valid


def test_gl_sky_mapping_matches_camera_right_direction() -> None:
    from fcdoomwad.ui.map3d_gl import SKY_FRAGMENT_SHADER

    assert (
        "u_yaw * 0.6366197723675814 + (0.5 - v_uv.x) * u_span"
        in SKY_FRAGMENT_SHADER
    )


def test_nested_self_referencing_sides_find_the_enclosing_sector() -> None:
    from fcdoomwad.core.maps.geometry import repair_nested_sectors
    from fcdoomwad.core.maps.io_doom import write_doom_map
    from fcdoomwad.core.maps.model import MapSet
    from fcdoomwad.ui.map3d_pick import VisualPickScene

    mapset = MapSet("NESTED")
    parent = mapset.new_sector(0, 128, "FLOOR1", "CEIL1", 160, 0, 1)
    children = [
        mapset.new_sector(32, 96, "FLOOR2", "CEIL2", 144, 0, tag)
        for tag in (2, 3)
    ]
    loops = (
        (parent, [(0, 0), (0, 100), (100, 100), (100, 0)], False),
        (children[0], [(10, 10), (10, 40), (40, 40), (40, 10)], True),
        (children[1], [(60, 10), (60, 40), (90, 40), (90, 10)], True),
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

    metadata = [
        (
            sector.floor_height,
            sector.ceiling_height,
            sector.floor_texture,
            sector.ceiling_texture,
            sector.light,
            sector.special,
            sector.tag,
        )
        for sector in [parent, *children]
    ]
    assert repair_nested_sectors(mapset, {parent}) == 8
    assert len(mapset.sector_polygons(parent)) == 3
    assert mapset.validate() == []
    assert set(write_doom_map(mapset)) == {
        "THINGS",
        "LINEDEFS",
        "SIDEDEFS",
        "VERTEXES",
        "SECTORS",
    }
    assert metadata == [
        (
            sector.floor_height,
            sector.ceiling_height,
            sector.floor_texture,
            sector.ceiling_texture,
            sector.light,
            sector.special,
            sector.tag,
        )
        for sector in [parent, *children]
    ]
    pick_scene = VisualPickScene(mapset)
    for inner in children:
        lines = [
            line
            for line in inner.lines
            if line.front is not None
            and line.back is not None
            and (
                line.front.sector is inner
                and line.back.sector is parent
                or line.front.sector is parent
                and line.back.sector is inner
            )
        ]
        assert len(lines) == 4
        assert all(
            line.front.sector is inner and line.back.sector is parent
            for line in lines
        )
        for line in lines:
            for kind in ("upper", "lower"):
                surfaces = [
                    surface
                    for surface in pick_scene.surfaces
                    if surface.line is line and surface.kind == kind
                ]
                assert len(surfaces) == 1
                assert surfaces[0].sector is parent
    assert repair_nested_sectors(mapset, {parent}) == 0


def test_3d_status_reports_target_sector_not_camera_sector() -> None:
    from types import SimpleNamespace

    from fcdoomwad.core.maps.model import MapSet
    from fcdoomwad.ui.map3d_pick import PickResult, VisualSurface
    from fcdoomwad.ui.map3d_pick import VisualSurface
    from fcdoomwad.ui.map3d_tab import Map3DTab

    mapset = MapSet("STATUS")
    camera_sector = mapset.new_sector(0, 128, "FLOOR1", "CEIL1", 160, 0, 0)
    target_sector = mapset.new_sector(16, 112, "FLOOR1", "CEIL1", 160, 0, 0)
    vertex1 = mapset.new_vertex(0, 0)
    vertex2 = mapset.new_vertex(64, 0)
    side = mapset.new_sidedef(sector=target_sector)
    line = mapset.new_linedef(vertex1, vertex2, front=side)
    surface = VisualSurface(
        kind="upper", sector=target_sector, line=line, part="upper"
    )
    view = object.__new__(Map3DTab)
    view.pick_scene = SimpleNamespace(
        pick=lambda *_args: PickResult(surface=surface)
    )
    view._aim_direction = lambda: (1.0, 0.0, 0.0)
    view.show_things = True
    view.camera_x = view.camera_y = view.camera_z = 0.0
    view.view_distance = 3000.0
    view.map = mapset
    view.map_tab = SimpleNamespace(_thing_visible=lambda _thing: True)
    view.highlight_surface = None
    view._info = ""

    assert mapset.sectors.index(camera_sector) == 0
    view._update_target()
    assert view._info.startswith("Sector 1 | Linedef 0 upper")


def test_visual_overlays_use_configured_colors_and_alpha() -> None:
    from types import SimpleNamespace

    from fcdoomwad.ui.map3d_pick import VisualSurface
    from fcdoomwad.ui.map3d_tab import Map3DTab

    triangle = ((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0))
    selected = VisualSurface(kind="floor", triangles=[triangle], key=("selected",))
    highlighted = VisualSurface(kind="floor", triangles=[triangle], key=("highlight",))
    view = object.__new__(Map3DTab)
    view.show_highlight = True
    view.pick_scene = SimpleNamespace(
        geometry_for_overlay=lambda _surfaces: [triangle]
    )
    view.selected_surfaces = {selected}
    view.highlight_surface = highlighted
    view.selection_rgb = (0.1, 0.2, 0.3)
    view.selection_alpha = 0.25
    view.highlight_rgb = (0.7, 0.6, 0.5)
    view.highlight_alpha = 0.75

    layers = view._overlay_layers()
    assert layers == [
        ([triangle], (0.1, 0.2, 0.3), 0.25),
        ([triangle], (0.7, 0.6, 0.5), 0.75),
    ]


def test_textureless_wall_polygons_remain_pickable() -> None:
    from fcdoomwad.core.maps.model import MapSet
    from fcdoomwad.ui.map3d_gl import GLMapRenderer
    from fcdoomwad.ui.map3d_pick import VisualPickScene
    from fcdoomwad.ui.map3d_tab import Map3DTab

    mapset = MapSet("MISSINGWALL")
    outside = mapset.new_sector(0, 128, "FLOOR1", "CEIL1", 160, 0, 0)
    inside = mapset.new_sector(32, 96, "FLOOR2", "CEIL2", 160, 0, 0)
    first = mapset.new_linedef(
        mapset.new_vertex(0, 0),
        mapset.new_vertex(64, 0),
        front=mapset.new_sidedef(middle="-", sector=inside),
    )
    second = mapset.new_linedef(
        mapset.new_vertex(0, 64),
        mapset.new_vertex(64, 64),
        front=mapset.new_sidedef(upper="-", lower="-", sector=inside),
        back=mapset.new_sidedef(upper="-", lower="-", sector=outside),
    )
    scene = VisualPickScene(mapset)
    first_surfaces = [surface for surface in scene.surfaces if surface.line is first]
    second_surfaces = [surface for surface in scene.surfaces if surface.line is second]
    assert [(surface.kind, surface.texture) for surface in first_surfaces] == [
        ("middle", "-")
    ]
    assert {surface.kind for surface in second_surfaces} == {"upper", "lower"}
    assert all(surface.texture == "-" for surface in second_surfaces)

    gl_renderer = object.__new__(GLMapRenderer)
    assert gl_renderer._wall_pieces_for(
        first.front, inside, None
    ) == [("middle", "-", 96, 32)]
    assert {
        piece[0]
        for piece in gl_renderer._wall_pieces_for(
            second.back, outside, inside
        )
    } == {"top", "bottom"}

    fallback = object.__new__(Map3DTab)
    fallback.camera_x = fallback.camera_y = 0.0
    assert fallback._wall_color("-", inside.light) == (255, 0, 255)
    fallback_pieces = fallback._pieces_for_side(
        first, first.front, inside, None
    )
    assert len(fallback_pieces) == 1
    assert fallback_pieces[0].color == (255, 0, 255)


def test_gl_textureless_wall_emits_solid_quad_and_outline() -> None:
    from fcdoomwad.core.maps.model import MapSet
    from fcdoomwad.ui.map3d_gl import GLMapRenderer

    mapset = MapSet("GLMISSING")
    sector = mapset.new_sector(0, 128, "FLOOR1", "CEIL1", 160, 0, 0)
    side = mapset.new_sidedef(middle="-", sector=sector)
    line = mapset.new_linedef(
        mapset.new_vertex(0, 0),
        mapset.new_vertex(64, 0),
        front=side,
    )
    renderer = object.__new__(GLMapRenderer)
    renderer._textures = {}
    renderer._vertex_batches = {}
    renderer._untextured_wall_edges = []
    renderer._wall_texture = lambda _name: None

    renderer._build_wall_side(
        line, side, 0, 0, 64, 0, sector, None, True
    )
    assert len(renderer._vertex_batches[("wall_solid", "FF00FF")]) == 54
    assert len(renderer._untextured_wall_edges) == 24


def test_gl_mapset_fallback_does_not_fill_sector_holes() -> None:
    from fcdoomwad.core.maps.model import MapSet, point_in_polygon
    from fcdoomwad.core.maps.triangulate import polygon_area
    from fcdoomwad.ui.map3d_gl import GLMapRenderer

    mapset = MapSet("DONUT")
    outer = mapset.new_sector(0, 128, "OUTER", "CEIL1", 160, 0, 0)
    inner = mapset.new_sector(0, 128, "INNER", "CEIL1", 160, 0, 0)
    loops = (
        (outer, [(0, 0), (0, 10), (10, 10), (10, 0)], False),
        (inner, [(3, 3), (3, 7), (7, 7), (7, 3)], True),
    )
    for sector, points, has_back in loops:
        vertices = [mapset.new_vertex(x, y) for x, y in points]
        for index, vertex in enumerate(vertices):
            next_vertex = vertices[(index + 1) % 4]
            front = mapset.new_sidedef(sector=sector)
            back = mapset.new_sidedef(sector=outer) if has_back else None
            mapset.new_linedef(vertex, next_vertex, front=front, back=back)

    renderer = object.__new__(GLMapRenderer)
    renderer.map = mapset
    renderer._sector_polygons = {}
    emitted = []
    renderer._add_flat_polygon = lambda polygon, z, texture, light: emitted.append(
        (texture, z, polygon)
    )
    renderer._build_wall_side = lambda *_args: None

    renderer._build_mapset_geometry()
    parent_floor = [
        polygon for texture, z, polygon in emitted
        if texture == "OUTER" and z == outer.floor_height
    ]
    assert parent_floor
    area = sum(abs(polygon_area(polygon)) for polygon in parent_floor)
    assert abs(area - 84.0) < 1e-6
    assert not any(
        point_in_polygon(
            sum(point[0] for point in triangle) / 3,
            sum(point[1] for point in triangle) / 3,
            [(3, 3), (3, 7), (7, 7), (7, 3)],
        )
        for triangle in parent_floor
    )


def test_gl_sprite_draw_rebinds_main_program(monkeypatch) -> None:
    from fcdoomwad.ui import map3d_gl

    calls = []

    class FakeGL:
        GL_ARRAY_BUFFER = 1
        GL_DYNAMIC_DRAW = 2
        GL_TEXTURE_2D = 3
        GL_TRIANGLES = 4

        @staticmethod
        def glUseProgram(program):
            calls.append(("program", program))

        @staticmethod
        def glBindVertexArray(_vao):
            pass

        @staticmethod
        def glBindBuffer(_target, _buffer):
            pass

        @staticmethod
        def glBufferData(_target, _size, _data, _usage):
            pass

        @staticmethod
        def glBindTexture(_target, _texture):
            pass

        @staticmethod
        def glDrawArrays(_mode, _first, _count):
            pass

    monkeypatch.setattr(map3d_gl, "GL", FakeGL)
    renderer = object.__new__(map3d_gl.GLMapRenderer)
    renderer._sprite_entries = [(0.0, 0.0, 0.0, 160.0, map3d_gl.GLTexture(1, 16, 32), 32.0)]
    renderer._dynamic_vao = 2
    renderer._dynamic_vbo = 3
    renderer._main_program = 42

    renderer._draw_sprites(0.0)
    assert calls[0] == ("program", 42)
