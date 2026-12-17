"""Polygon-with-holes triangulation for sector surfaces.

Ear clipping is used for simple loops. Hole loops are bridged into their
containing outer loop before clipping so highlights, picking triangles and
fallback renderers do not cover the sectors inside a hole.
"""

from __future__ import annotations

from typing import List, Optional, Sequence, Tuple

from .model import point_in_polygon

Point = Tuple[float, float]
Loop = List[Point]


def polygon_area(loop: Sequence[Point]) -> float:
    area = 0.0
    for index, (x1, y1) in enumerate(loop):
        x2, y2 = loop[(index + 1) % len(loop)]
        area += x1 * y2 - x2 * y1
    return area * 0.5


def _representative(loop: Sequence[Point]) -> Point:
    count = len(loop)
    for index in range(count):
        x1, y1 = loop[index]
        x2, y2 = loop[(index + 1) % count]
        if x1 != x2 or y1 != y2:
            return ((x1 + x2) / 2, (y1 + y2) / 2)
    return (loop[0][0], loop[0][1])


def classify_polygon_loops(
    loops: Sequence[Sequence[Point]],
) -> List[Tuple[Loop, List[Loop]]]:
    """Return (outer loop, hole loops) groups using even-odd nesting."""
    cleaned = [list(loop) for loop in loops if len(loop) >= 3]
    if not cleaned:
        return []
    depth: List[int] = []
    for index, loop in enumerate(cleaned):
        point = _representative(loop)
        count = 0
        for other_index, other in enumerate(cleaned):
            if other_index != index and point_in_polygon(point[0], point[1], other):
                count += 1
        depth.append(count)
    outers: List[Tuple[Loop, List[Loop]]] = [
        (loop, []) for loop, level in zip(cleaned, depth) if level % 2 == 0
    ]
    for loop, level in zip(cleaned, depth):
        if level % 2 == 0:
            continue
        point = _representative(loop)
        candidates = [
            (abs(polygon_area(outer)), position)
            for position, (outer, _holes) in enumerate(outers)
            if point_in_polygon(point[0], point[1], outer)
        ]
        if not candidates:
            continue
        _area, position = min(candidates, key=lambda entry: entry[0])
        outers[position][1].append(loop)
    return outers


def _cross(a: Point, b: Point, c: Point) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _point_in_triangle(p: Point, a: Point, b: Point, c: Point) -> bool:
    d1 = _cross(a, b, p)
    d2 = _cross(b, c, p)
    d3 = _cross(c, a, p)
    has_negative = d1 < -1e-9 or d2 < -1e-9 or d3 < -1e-9
    has_positive = d1 > 1e-9 or d2 > 1e-9 or d3 > 1e-9
    return not (has_negative and has_positive)


def _segments_intersect(
    a: Point, b: Point, c: Point, d: Point
) -> bool:
    d1 = _cross(c, d, a)
    d2 = _cross(c, d, b)
    d3 = _cross(a, b, c)
    d4 = _cross(a, b, d)
    return ((d1 > 1e-9) != (d2 > 1e-9)) and ((d3 > 1e-9) != (d4 > 1e-9))


def _edge_intersects_segment(
    p: Point, q: Point, edge_a: Point, edge_b: Point
) -> bool:
    if p == edge_a or p == edge_b or q == edge_a or q == edge_b:
        return False
    return _segments_intersect(p, q, edge_a, edge_b)


def _visible_bridge(
    merged: Loop,
    hole: Loop,
    all_loops: Sequence[Loop],
) -> Optional[Tuple[int, int, Loop]]:
    candidates = []
    for hole_index, hole_point in enumerate(hole):
        for outer_index, outer_point in enumerate(merged):
            midpoint = (
                (hole_point[0] + outer_point[0]) / 2,
                (hole_point[1] + outer_point[1]) / 2,
            )
            if not point_in_polygon(*midpoint, merged):
                continue
            if any(
                point_in_polygon(*midpoint, loop)
                for loop in all_loops
                if loop is not merged and loop is not hole
            ):
                continue
            blocked = False
            for loop in all_loops:
                for index in range(len(loop)):
                    a = loop[index]
                    b = loop[(index + 1) % len(loop)]
                    if _edge_intersects_segment(
                        hole_point, outer_point, a, b
                    ):
                        blocked = True
                        break
                if blocked:
                    break
            if blocked:
                continue
            length = (hole_point[0] - outer_point[0]) ** 2 + (
                hole_point[1] - outer_point[1]
            ) ** 2
            candidates.append((length, outer_index, hole_index))
    if not candidates:
        return None
    _length, outer_index, hole_index = min(candidates)
    rotated = hole[hole_index:] + hole[:hole_index]
    return outer_index, hole_index, rotated


def _merge_holes(outer: Loop, holes: Sequence[Loop]) -> Loop:
    merged = list(outer)
    all_loops = [merged] + list(holes)
    for hole in holes:
        candidate = _visible_bridge(merged, hole, all_loops)
        if candidate is None:
            continue
        outer_index, _hole_index, rotated = candidate
        merged = (
            merged[: outer_index + 1]
            + rotated
            + [rotated[0], merged[outer_index]]
            + merged[outer_index + 1 :]
        )
        all_loops = [merged] + list(holes)
    return merged


def triangulate_polygon(polygon: Sequence[Point]) -> List[Tuple[Point, Point, Point]]:
    points = [tuple(point) for point in polygon]
    if len(points) < 3:
        return []
    if polygon_area(points) < 0:
        points.reverse()
    indices = list(range(len(points)))

    def cross(a: Point, b: Point, c: Point) -> float:
        return _cross(a, b, c)

    result: List[Tuple[Point, Point, Point]] = []
    guard = 0
    while len(indices) > 3 and guard < len(points) * len(points) + 16:
        guard += 1
        found = False
        for position in range(len(indices)):
            previous = indices[position - 1]
            current = indices[position]
            following = indices[(position + 1) % len(indices)]
            a = points[previous]
            b = points[current]
            c = points[following]
            if abs(_cross(a, b, c)) <= 1e-9:
                indices.pop(position)
                found = True
                break
            if _cross(a, b, c) <= 0:
                continue
            contains = False
            for point_index in indices:
                if point_index in (previous, current, following):
                    continue
                if _point_in_triangle(points[point_index], a, b, c):
                    contains = True
                    break
            if contains:
                continue
            result.append((a, b, c))
            indices.pop(position)
            found = True
            break
        if not found:
            break
    if len(indices) == 3:
        result.append(
            (points[indices[0]], points[indices[1]], points[indices[2]])
        )
    elif not result:
        first = points[0]
        for index in range(1, len(points) - 1):
            result.append((first, points[index], points[index + 1]))
    return result


def _x_at_y(a: Point, b: Point, y: float) -> float:
    dy = b[1] - a[1]
    if abs(dy) <= 1e-12:
        return a[0]
    return a[0] + (y - a[1]) * (b[0] - a[0]) / dy


def _strip_triangulate(loops: Sequence[Sequence[Point]]) -> List[Tuple[Point, Point, Point]]:
    """Even-odd horizontal-strip triangulation, robust for polygons with holes."""
    edges: List[Tuple[Point, Point]] = []
    ys: set[float] = set()
    for loop in loops:
        if len(loop) < 3:
            continue
        count = len(loop)
        for index in range(count):
            a = tuple(loop[index])
            b = tuple(loop[(index + 1) % count])
            if abs(a[1] - b[1]) > 1e-9:
                edges.append((a, b))
                ys.add(a[1])
                ys.add(b[1])
    levels = sorted(ys)
    triangles: List[Tuple[Point, Point, Point]] = []
    for low, high in zip(levels, levels[1:]):
        if high - low <= 1e-9:
            continue
        mid = (low + high) / 2.0
        crossings: List[Tuple[float, Point, Point]] = []
        for a, b in edges:
            if (a[1] > mid) != (b[1] > mid):
                crossings.append((_x_at_y(a, b, mid), a, b))
        crossings.sort(key=lambda entry: entry[0])
        for index in range(0, len(crossings) - 1, 2):
            _x0, left_a, left_b = crossings[index]
            _x1, right_a, right_b = crossings[index + 1]
            left_bottom = (_x_at_y(left_a, left_b, low), low)
            right_bottom = (_x_at_y(right_a, right_b, low), low)
            right_top = (_x_at_y(right_a, right_b, high), high)
            left_top = (_x_at_y(left_a, left_b, high), high)
            if abs(right_bottom[0] - left_bottom[0]) <= 1e-9 and abs(right_top[0] - left_top[0]) <= 1e-9:
                continue
            triangles.append((left_bottom, right_bottom, right_top))
            triangles.append((left_bottom, right_top, left_top))
    return triangles


def triangulate_with_holes(
    outer: Sequence[Point], holes: Sequence[Sequence[Point]]
) -> List[Tuple[Point, Point, Point]]:
    outer_loop = list(outer)
    if polygon_area(outer_loop) < 0:
        outer_loop.reverse()
    hole_loops: List[Loop] = []
    for hole in holes:
        loop = list(hole)
        if len(loop) < 3:
            continue
        if polygon_area(loop) > 0:
            loop.reverse()
        hole_loops.append(loop)
    if not hole_loops:
        return triangulate_polygon(outer_loop)
    return _strip_triangulate([outer_loop] + hole_loops)
