"""CPU-side visual mode picking for the 3D map editor.

The scene mirrors the geometry that the renderers draw and keeps stable keys so
selection can survive a MapSet rebuild (undo/redo, texture reload) without
storing renderer objects.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Set, Tuple

from ..core.config.things import thing_info
from ..core.maps.model import MapLinedef, MapSector, MapSet, MapSidedef, MapThing, texture_name
from ..core.maps.triangulate import classify_polygon_loops, triangulate_with_holes

Point = Tuple[float, float, float]
Triangle = Tuple[Point, Point, Point]


@dataclass(eq=False)
class VisualSurface:
    kind: str
    sector: Optional[MapSector] = None
    line: Optional[MapLinedef] = None
    side: Optional[MapSidedef] = None
    thing: Optional[MapThing] = None
    part: str = ""
    side_is_front: bool = True
    texture: str = ""
    light: int = 160
    plane: float = 0.0
    bottom: float = 0.0
    top: float = 0.0
    triangles: List[Triangle] = field(default_factory=list)
    key: Tuple = ()

    def contains_point(self, x: float, y: float) -> bool:
        for a, b, c in self.triangles:
            if _point_in_triangle_xy(x, y, a, b, c):
                return True
        return False


@dataclass
class PickResult:
    surface: Optional[VisualSurface] = None
    distance: float = float("inf")
    point: Point = (0.0, 0.0, 0.0)
    tested_surfaces: int = 0


class _PickNode:
    __slots__ = ("bounds_min", "bounds_max", "left", "right", "surfaces")

    def __init__(
        self,
        bounds_min: Point,
        bounds_max: Point,
        left: Optional["_PickNode"] = None,
        right: Optional["_PickNode"] = None,
        surfaces: Optional[List[VisualSurface]] = None,
    ) -> None:
        self.bounds_min = bounds_min
        self.bounds_max = bounds_max
        self.left = left
        self.right = right
        self.surfaces = surfaces


def _surface_bounds(surface: VisualSurface) -> Tuple[Point, Point]:
    xs: List[float] = []
    ys: List[float] = []
    zs: List[float] = []
    for triangle in surface.triangles:
        for point in triangle:
            xs.append(point[0])
            ys.append(point[1])
            zs.append(point[2])
    return (
        (min(xs), min(ys), min(zs)),
        (max(xs), max(ys), max(zs)),
    )


def _merge_bounds(
    a: Tuple[Point, Point], b: Tuple[Point, Point]
) -> Tuple[Point, Point]:
    return (
        (
            min(a[0][0], b[0][0]),
            min(a[0][1], b[0][1]),
            min(a[0][2], b[0][2]),
        ),
        (
            max(a[1][0], b[1][0]),
            max(a[1][1], b[1][1]),
            max(a[1][2], b[1][2]),
        ),
    )


def _ray_aabb_entry(
    origin: Point,
    direction: Point,
    bounds_min: Point,
    bounds_max: Point,
) -> Optional[float]:
    entry = 0.0
    exit_distance = float("inf")
    for axis in range(3):
        axis_direction = direction[axis]
        if abs(axis_direction) < 1e-9:
            if origin[axis] < bounds_min[axis] or origin[axis] > bounds_max[axis]:
                return None
            continue
        inverse = 1.0 / axis_direction
        near = (bounds_min[axis] - origin[axis]) * inverse
        far = (bounds_max[axis] - origin[axis]) * inverse
        if near > far:
            near, far = far, near
        if near > entry:
            entry = near
        if far < exit_distance:
            exit_distance = far
        if entry > exit_distance:
            return None
    return entry


def _sub(a: Point, b: Point) -> Point:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _cross(a: Point, b: Point) -> Point:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _dot(a: Point, b: Point) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _normalize(vector: Point) -> Point:
    length = math.sqrt(_dot(vector, vector))
    if length <= 1e-9:
        return (1.0, 0.0, 0.0)
    return (vector[0] / length, vector[1] / length, vector[2] / length)


def _point_in_triangle_xy(x: float, y: float, a: Point, b: Point, c: Point) -> bool:
    def cross(px, py, qx, qy, rx, ry):
        return (qx - px) * (ry - py) - (qy - py) * (rx - px)

    d1 = cross(a[0], a[1], b[0], b[1], x, y)
    d2 = cross(b[0], b[1], c[0], c[1], x, y)
    d3 = cross(c[0], c[1], a[0], a[1], x, y)
    return (d1 >= 0 and d2 >= 0 and d3 >= 0) or (d1 <= 0 and d2 <= 0 and d3 <= 0)


def _ray_triangle(
    origin: Point, direction: Point, a: Point, b: Point, c: Point
) -> Optional[float]:
    edge1 = _sub(b, a)
    edge2 = _sub(c, a)
    h = _cross(direction, edge2)
    det = _dot(edge1, h)
    if abs(det) < 1e-9:
        return None
    inv = 1.0 / det
    s = _sub(origin, a)
    u = _dot(s, h) * inv
    if u < 0.0 or u > 1.0:
        return None
    q = _cross(s, edge1)
    v = _dot(direction, q) * inv
    if v < 0.0 or u + v > 1.0:
        return None
    t = _dot(edge2, q) * inv
    if t <= 1e-6:
        return None
    return t


class VisualPickScene:
    MAX_LEAF_SURFACES = 8

    def __init__(self, mapset: MapSet) -> None:
        self.map = mapset
        self.surfaces: List[VisualSurface] = []
        self.by_key: Dict[Tuple, VisualSurface] = {}
        self.sector_polygons: Dict[MapSector, List[List[Tuple[float, float]]]] = {}
        self._root: Optional[_PickNode] = None
        self._build()

    def _add(self, surface: VisualSurface) -> None:
        if not surface.triangles:
            return
        self.surfaces.append(surface)
        self.by_key[surface.key] = surface

    def _build(self) -> None:
        self.surfaces.clear()
        self.by_key.clear()
        self.sector_polygons.clear()
        for sector in self.map.sectors:
            polygons = self.map.sector_polygons(sector)
            if polygons:
                self.sector_polygons[sector] = polygons
            floor_z = float(sector.floor_height)
            ceiling_z = float(sector.ceiling_height)
            floor_tris: List[Triangle] = []
            ceiling_tris: List[Triangle] = []
            for outer, holes in classify_polygon_loops(polygons):
                for a, b, c in triangulate_with_holes(outer, holes):
                    floor_tris.append(
                        (
                            (a[0], a[1], floor_z),
                            (b[0], b[1], floor_z),
                            (c[0], c[1], floor_z),
                        )
                    )
                    ceiling_tris.append(
                        (
                            (a[0], a[1], ceiling_z),
                            (b[0], b[1], ceiling_z),
                            (c[0], c[1], ceiling_z),
                        )
                    )
            if texture_name(sector.floor_texture) not in ("", "-") and floor_tris:
                self._add(
                    VisualSurface(
                        kind="floor",
                        sector=sector,
                        texture=texture_name(sector.floor_texture),
                        light=int(sector.light),
                        plane=floor_z,
                        bottom=floor_z,
                        top=floor_z,
                        triangles=floor_tris,
                        key=("floor", sector.id),
                    )
                )
            if texture_name(sector.ceiling_texture) not in ("", "-") and ceiling_tris:
                self._add(
                    VisualSurface(
                        kind="ceiling",
                        sector=sector,
                        texture=texture_name(sector.ceiling_texture),
                        light=int(sector.light),
                        plane=ceiling_z,
                        bottom=ceiling_z,
                        top=ceiling_z,
                        triangles=ceiling_tris,
                        key=("ceiling", sector.id),
                    )
                )
        for line in self.map.linedefs:
            self._build_line_surfaces(line)
        for thing in self.map.things:
            self._build_thing_surface(thing)
        entries = [
            (surface, _surface_bounds(surface)) for surface in self.surfaces
        ]
        self._root = self._build_bvh(entries)

    def _build_bvh(
        self, entries: List[Tuple[VisualSurface, Tuple[Point, Point]]]
    ) -> Optional[_PickNode]:
        if not entries:
            return None
        bounds = entries[0][1]
        for _surface, entry_bounds in entries[1:]:
            bounds = _merge_bounds(bounds, entry_bounds)
        if len(entries) <= self.MAX_LEAF_SURFACES:
            return _PickNode(
                bounds[0],
                bounds[1],
                surfaces=[surface for surface, _bounds in entries],
            )
        centers = [
            (
                (entry_bounds[0][0] + entry_bounds[1][0]) / 2.0,
                (entry_bounds[0][1] + entry_bounds[1][1]) / 2.0,
                (entry_bounds[0][2] + entry_bounds[1][2]) / 2.0,
            )
            for _surface, entry_bounds in entries
        ]
        extents = (
            max(center[0] for center in centers)
            - min(center[0] for center in centers),
            max(center[1] for center in centers)
            - min(center[1] for center in centers),
            max(center[2] for center in centers)
            - min(center[2] for center in centers),
        )
        axis = max(range(3), key=lambda index: extents[index])
        entries.sort(key=lambda entry: entry[1][1][axis] + entry[1][0][axis])
        midpoint = len(entries) // 2
        left = self._build_bvh(entries[:midpoint])
        right = self._build_bvh(entries[midpoint:])
        return _PickNode(bounds[0], bounds[1], left=left, right=right)

    def _wall_quad(
        self, line: MapLinedef, side: MapSidedef, front: MapSector,
        back: Optional[MapSector], part: str, texture: str,
        bottom: float, top: float, side_is_front: bool,
    ) -> Optional[VisualSurface]:
        if top <= bottom:
            return None
        x1, y1 = line.v1.x, line.v1.y
        x2, y2 = line.v2.x, line.v2.y
        points = (
            (float(x1), float(y1), float(bottom)),
            (float(x2), float(y2), float(bottom)),
            (float(x2), float(y2), float(top)),
            (float(x1), float(y1), float(top)),
        )
        triangles = [
            (points[0], points[1], points[2]),
            (points[0], points[2], points[3]),
        ]
        return VisualSurface(
            kind=part,
            sector=front,
            line=line,
            side=side,
            part=part,
            side_is_front=side_is_front,
            texture=texture_name(texture),
            light=int(front.light),
            plane=float(bottom),
            bottom=float(bottom),
            top=float(top),
            triangles=triangles,
            key=(part, line.id, side_is_front),
        )

    def _build_line_surfaces(self, line: MapLinedef) -> None:
        if line.front is not None and line.front.sector is not None:
            front = line.front.sector
            back = line.back.sector if line.back is not None else None
            side = line.front
            if back is None:
                surface = self._wall_quad(
                    line, side, front, back, "middle", side.middle,
                    float(front.floor_height), float(front.ceiling_height), True,
                )
                if surface:
                    self._add(surface)
            else:
                if front.ceiling_height > back.ceiling_height:
                    surface = self._wall_quad(
                        line, side, front, back, "upper", side.upper,
                        float(back.ceiling_height), float(front.ceiling_height), True,
                    )
                    if surface:
                        self._add(surface)
                if front.floor_height < back.floor_height:
                    surface = self._wall_quad(
                        line, side, front, back, "lower", side.lower,
                        float(front.floor_height), float(back.floor_height), True,
                    )
                    if surface:
                        self._add(surface)
                if texture_name(side.middle) not in ("", "-"):
                    surface = self._wall_quad(
                        line, side, front, back, "middle", side.middle,
                        float(front.floor_height), float(front.ceiling_height), True,
                    )
                    if surface:
                        self._add(surface)
        if line.back is not None and line.back.sector is not None:
            near = line.back.sector
            other = line.front.sector if line.front is not None else None
            side = line.back
            if other is None:
                surface = self._wall_quad(
                    line, side, near, other, "middle", side.middle,
                    float(near.floor_height), float(near.ceiling_height), False,
                )
                if surface:
                    self._add(surface)
            else:
                if near.ceiling_height > other.ceiling_height:
                    surface = self._wall_quad(
                        line, side, near, other, "upper", side.upper,
                        float(other.ceiling_height), float(near.ceiling_height), False,
                    )
                    if surface:
                        self._add(surface)
                if near.floor_height < other.floor_height:
                    surface = self._wall_quad(
                        line, side, near, other, "lower", side.lower,
                        float(near.floor_height), float(other.floor_height), False,
                    )
                    if surface:
                        self._add(surface)
                if texture_name(side.middle) not in ("", "-"):
                    surface = self._wall_quad(
                        line, side, near, other, "middle", side.middle,
                        float(near.floor_height), float(near.ceiling_height), False,
                    )
                    if surface:
                        self._add(surface)

    def _build_thing_surface(self, thing: MapThing) -> None:
        info = thing_info(thing.type)
        sector = self._sector_for_thing(thing)
        base_z = float(sector.floor_height) if sector is not None else 0.0
        height = float(max(4, info.height))
        radius = float(max(4, info.display_radius))
        center = (float(thing.x), float(thing.y), base_z + height * 0.5)
        z0 = base_z
        z1 = base_z + height
        tris: List[Triangle] = []
        corners = (
            (center[0] - radius, center[1] - radius),
            (center[0] + radius, center[1] - radius),
            (center[0] + radius, center[1] + radius),
            (center[0] - radius, center[1] + radius),
        )
        for z in (z0, z1):
            a = (corners[0][0], corners[0][1], z)
            b = (corners[1][0], corners[1][1], z)
            c = (corners[2][0], corners[2][1], z)
            d = (corners[3][0], corners[3][1], z)
            tris.extend(((a, b, c), (a, c, d)))
        for index in range(4):
            ax, ay = corners[index]
            bx, by = corners[(index + 1) % 4]
            a = (ax, ay, z0)
            b = (bx, by, z0)
            c = (bx, by, z1)
            d = (ax, ay, z1)
            tris.extend(((a, b, c), (a, c, d)))
        self._add(
            VisualSurface(
                kind="thing",
                sector=sector,
                thing=thing,
                texture="",
                light=int(sector.light) if sector is not None else 160,
                plane=base_z,
                bottom=z0,
                top=z1,
                triangles=tris,
                key=("thing", thing.id),
            )
        )

    def _sector_for_thing(self, thing: MapThing) -> Optional[MapSector]:
        return self.map.sector_at(thing.x, thing.y)

    def pick(
        self,
        origin: Point,
        direction: Point,
        max_distance: float = 2940.0,
        allowed_kinds: Optional[Set[str]] = None,
    ) -> PickResult:
        direction = _normalize(direction)
        result = PickResult()
        if self._root is None:
            return result
        pending: List[Tuple[float, _PickNode]] = [(0.0, self._root)]
        while pending:
            entry, node = pending.pop()
            if entry > max_distance or entry > result.distance:
                continue
            if node.surfaces is not None:
                for surface in node.surfaces:
                    if (
                        allowed_kinds is not None
                        and surface.kind not in allowed_kinds
                    ):
                        continue
                    result.tested_surfaces += 1
                    # Floors are only pickable from above and ceilings from below.
                    for a, b, c in surface.triangles:
                        t = _ray_triangle(origin, direction, a, b, c)
                        if t is None:
                            continue
                        point = (
                            origin[0] + direction[0] * t,
                            origin[1] + direction[1] * t,
                            origin[2] + direction[2] * t,
                        )
                        if surface.kind == "floor" and origin[2] < point[2] - 0.01:
                            continue
                        if surface.kind == "ceiling" and origin[2] > point[2] + 0.01:
                            continue
                        if t > max_distance:
                            continue
                        better = t < result.distance - 1e-6
                        if not better and abs(t - result.distance) <= 1e-6:
                            # A thing resting on a floor shares its hit plane;
                            # prefer the structural surface when aiming down or
                            # up at it.
                            if (
                                result.surface is not None
                                and result.surface.kind == "thing"
                                and surface.kind != "thing"
                            ):
                                better = True
                        if better:
                            result.surface = surface
                            result.distance = t
                            result.point = point
                continue
            children = []
            for child in (node.left, node.right):
                if child is None:
                    continue
                child_entry = _ray_aabb_entry(
                    origin, direction, child.bounds_min, child.bounds_max
                )
                if (
                    child_entry is not None
                    and child_entry <= max_distance
                    and child_entry <= result.distance
                ):
                    children.append((child_entry, child))
            children.sort(key=lambda item: item[0], reverse=True)
            pending.extend(children)
        return result

    def surfaces_near_point(self, x: float, y: float) -> List[VisualSurface]:
        result = []
        if self._root is None:
            return result
        pending = [self._root]
        while pending:
            node = pending.pop()
            if (
                x < node.bounds_min[0]
                or x > node.bounds_max[0]
                or y < node.bounds_min[1]
                or y > node.bounds_max[1]
            ):
                continue
            if node.surfaces is not None:
                for surface in node.surfaces:
                    if surface.contains_point(x, y):
                        result.append(surface)
                continue
            if node.left is not None:
                pending.append(node.left)
            if node.right is not None:
                pending.append(node.right)
        return result

    def flood_select(
        self,
        seed: VisualSurface,
        match_texture: bool,
        match_height: bool,
        stop_at_selected: Set[VisualSurface],
    ) -> List[VisualSurface]:
        """Connected surface flood, approximating UDB's Shift/Ctrl selection."""
        if seed.kind == "thing":
            return [seed]
        selected: List[VisualSurface] = []
        pending: List[VisualSurface] = [seed]
        seen: Set[Tuple] = set()
        while pending:
            surface = pending.pop()
            if surface.key in seen:
                continue
            seen.add(surface.key)
            if surface in stop_at_selected and surface is not seed:
                continue
            selected.append(surface)
            for neighbor in self._neighbours(surface):
                if neighbor.key in seen:
                    continue
                if match_texture and neighbor.texture.upper() != seed.texture.upper():
                    continue
                if match_height and not self._same_height(seed, neighbor):
                    continue
                pending.append(neighbor)
        return selected

    def _same_height(self, a: VisualSurface, b: VisualSurface) -> bool:
        if a.kind in ("floor", "ceiling"):
            return abs(a.plane - b.plane) <= 0.5
        return (
            abs(a.bottom - b.bottom) <= 0.5
            and abs(a.top - b.top) <= 0.5
            and a.kind == b.kind
        )

    def _neighbours(self, surface: VisualSurface) -> Iterable[VisualSurface]:
        keys: List[Tuple] = []
        if surface.kind in ("floor", "ceiling") and surface.sector is not None:
            prefix = surface.kind
            for line in surface.sector.lines:
                for side in (line.front, line.back):
                    if side is not None and side.sector is not None and side.sector is not surface.sector:
                        keys.append((prefix, side.sector.id))
        elif surface.line is not None and surface.side is not None:
            for vertex in (surface.line.v1, surface.line.v2):
                for line in vertex.lines:
                    if line is surface.line:
                        continue
                    for side_is_front, side in ((True, line.front), (False, line.back)):
                        if side is None or side.sector is None:
                            continue
                        if side.sector is not surface.sector:
                            continue
                        keys.append((surface.kind, line.id, side_is_front))
        for key in keys:
            neighbor = self.by_key.get(key)
            if neighbor is not None:
                yield neighbor

    def geometry_for_overlay(
        self, surfaces: Iterable[VisualSurface]
    ) -> List[Triangle]:
        triangles: List[Triangle] = []
        for surface in surfaces:
            triangles.extend(surface.triangles)
        return triangles
