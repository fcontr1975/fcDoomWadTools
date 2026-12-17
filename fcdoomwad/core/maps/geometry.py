"""Geometry editing helpers shared by classic draw/drag/stitch operations."""

from __future__ import annotations

import math
from typing import Dict, Iterable, List, Optional, Set, Tuple

from .model import (
    MapLinedef,
    MapSector,
    MapSet,
    MapSidedef,
    MapVertex,
    apply_sidedef_flags,
    ensure_front_sidedef,
    point_in_polygon,
    polygon_loops_without_holes,
    remove_sidedef,
    set_sidedef_sector,
    sync_two_sided_flag,
)

Point = Tuple[float, float]


def repair_nested_sectors(
    mapset: MapSet, selected: Iterable[MapSector]
) -> int:
    """Rebuild sidedef ownership between selected and enclosed sectors.

    The operation expands selected sectors to their outermost enclosing
    sectors, then repairs every boundary shared by sectors in that region.
    Existing sidedef metadata is retained; missing sides are created with the
    available upper/lower textures and no middle texture. Returns the number
    of linedefs whose sector ownership changed.
    """
    selected_sectors = {sector for sector in selected if sector in mapset.sectors}
    if not selected_sectors:
        return 0

    polygons = {sector: mapset.sector_polygons(sector) for sector in mapset.sectors}
    outer_loops = {
        sector: polygon_loops_without_holes(loops)
        for sector, loops in polygons.items()
    }

    def area(sector: MapSector) -> float:
        return sum(
            abs(
                sum(
                    x1 * y2 - x2 * y1
                    for (x1, y1), (x2, y2)
                    in zip(loop, loop[1:] + loop[:1])
                )
            ) * 0.5
            for loop in outer_loops[sector]
        )

    areas = {sector: area(sector) for sector in mapset.sectors}
    bounds = {}
    samples = {}
    for sector, loops in outer_loops.items():
        points = [point for loop in loops for point in loop]
        if not points:
            continue
        bounds[sector] = (
            min(point[0] for point in points),
            min(point[1] for point in points),
            max(point[0] for point in points),
            max(point[1] for point in points),
        )
        samples[sector] = [
            sample
            for loop in loops
            for index, point in enumerate(loop)
            for sample in (
                point,
                (
                    (point[0] + loop[(index + 1) % len(loop)][0]) * 0.5,
                    (point[1] + loop[(index + 1) % len(loop)][1]) * 0.5,
                ),
            )
        ]

    def inside_outer(container: MapSector, x: float, y: float) -> bool:
        return any(
            point_in_polygon(x, y, loop) for loop in outer_loops[container]
        )

    def fully_contains(container: MapSector, child: MapSector) -> bool:
        container_bounds = bounds.get(container)
        child_bounds = bounds.get(child)
        if (
            container is child
            or container_bounds is None
            or child_bounds is None
            or areas[container] <= areas[child]
            or container_bounds[0] > child_bounds[0]
            or container_bounds[1] > child_bounds[1]
            or container_bounds[2] < child_bounds[2]
            or container_bounds[3] < child_bounds[3]
        ):
            return False
        return all(
            inside_outer(container, x, y) for x, y in samples[child]
        )

    roots = set()
    for sector in selected_sectors:
        ancestors = [
            candidate
            for candidate in mapset.sectors
            if fully_contains(candidate, sector)
        ]
        roots.add(
            max(
                [sector, *ancestors],
                key=lambda candidate: (
                    areas[candidate], candidate in selected_sectors
                ),
            )
        )

    affected = {
        sector
        for sector in mapset.sectors
        if sector in roots
        or any(fully_contains(root, sector) for root in roots)
    }

    def contains(sector: Optional[MapSector], x: float, y: float) -> bool:
        return bool(
            sector is not None
            and sum(
                point_in_polygon(x, y, loop) for loop in polygons[sector]
            ) % 2 == 1
        )

    def owner(
        x: float, y: float, preferred: Optional[MapSector]
    ) -> Optional[MapSector]:
        if preferred in affected and contains(preferred, x, y):
            return preferred
        matches = [
            sector
            for sector in affected
            if contains(sector, x, y)
        ]
        return (
            min(
                matches,
                key=lambda sector: (
                    areas[sector], 0 if sector in roots else 1
                ),
            )
            if matches
            else None
        )

    def new_side_from(source: Optional[MapSidedef], sector: MapSector) -> MapSidedef:
        return mapset.new_sidedef(
            offset_x=source.offset_x if source is not None else 0,
            offset_y=source.offset_y if source is not None else 0,
            upper=source.upper if source is not None else "-",
            lower=source.lower if source is not None else "-",
            middle="-",
            sector=sector,
        )

    candidates = {
        line
        for sector in affected
        for line in sector.lines
        if line in mapset.linedefs
    }
    repaired = 0
    for line in candidates:
        dx = line.v2.x - line.v1.x
        dy = line.v2.y - line.v1.y
        length = math.hypot(dx, dy)
        if length <= 1e-9:
            continue
        offset = max(0.01, min(0.5, length * 0.01))
        midpoint_x = (line.v1.x + line.v2.x) * 0.5
        midpoint_y = (line.v1.y + line.v2.y) * 0.5
        front_point = (
            midpoint_x + dy / length * offset,
            midpoint_y - dx / length * offset,
        )
        back_point = (
            midpoint_x - dy / length * offset,
            midpoint_y + dx / length * offset,
        )
        original_front = line.front
        original_back = line.back
        original_front_sector = (
            original_front.sector if original_front is not None else None
        )
        original_back_sector = (
            original_back.sector if original_back is not None else None
        )
        front_sector = owner(*front_point, original_front_sector)
        back_sector = owner(*back_point, original_back_sector)
        if (
            front_sector is None
            or back_sector is None
            or front_sector is back_sector
            or front_sector not in affected
            or back_sector not in affected
        ):
            continue

        if (
            original_front_sector is front_sector
            and original_back_sector is back_sector
        ):
            continue
        if (
            original_front is not None and original_front is original_back
        ):
            line.back = new_side_from(original_front, back_sector)
            line.back.line = line
        if line.front is None:
            line.front = new_side_from(line.back, front_sector)
            line.front.line = line
        if line.back is None:
            line.back = new_side_from(line.front, back_sector)
            line.back.line = line

        assert line.front is not None and line.back is not None
        for side, sector in ((line.front, front_sector), (line.back, back_sector)):
            if side.sector is not sector:
                set_sidedef_sector(mapset, side, sector)
            if side not in sector.sides:
                sector.sides.append(side)
            if line not in sector.lines:
                sector.lines.append(line)
        changed = (
            original_front is not line.front
            or original_back is not line.back
            or original_front_sector is not front_sector
            or original_back_sector is not back_sector
        )
        if changed:
            repaired += 1
            apply_sidedef_flags(line)
    return repaired


def _distance_point_segment(
    px: float, py: float, x1: float, y1: float, x2: float, y2: float
) -> float:
    dx = x2 - x1
    dy = y2 - y1
    length_sq = dx * dx + dy * dy
    if length_sq <= 1e-12:
        return math.hypot(px - x1, py - y1)
    t = ((px - x1) * dx + (py - y1) * dy) / length_sq
    t = max(0.0, min(1.0, t))
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))


def _closest_parameters(line: MapLinedef, x: float, y: float) -> float:
    x1, y1 = line.v1.x, line.v1.y
    x2, y2 = line.v2.x, line.v2.y
    dx = x2 - x1
    dy = y2 - y1
    length_sq = dx * dx + dy * dy
    if length_sq <= 1e-12:
        return 0.0
    return ((x - x1) * dx + (y - y1) * dy) / length_sq


def _segment_intersection(
    a: MapLinedef, b: MapLinedef
) -> Optional[Tuple[float, float, float, float]]:
    x1, y1 = a.v1.x, a.v1.y
    x2, y2 = a.v2.x, a.v2.y
    x3, y3 = b.v1.x, b.v1.y
    x4, y4 = b.v2.x, b.v2.y
    denom = (x1 - x2) * (y3 - y4) - (y1 - y2) * (x3 - x4)
    if abs(denom) <= 1e-12:
        return None
    t = ((x1 - x3) * (y3 - y4) - (y1 - y3) * (x3 - x4)) / denom
    u = ((x1 - x3) * (y1 - y2) - (y1 - y3) * (x1 - x2)) / denom
    return t, u, x1 + t * (x2 - x1), y1 + t * (y2 - y1)


def vertex_at(mapset: MapSet, x: float, y: float) -> Optional[MapVertex]:
    for vertex in mapset.vertices:
        if vertex.x == x and vertex.y == y:
            return vertex
    return None


def split_linedef(
    mapset: MapSet,
    line: MapLinedef,
    x: float,
    y: float,
    vertex: Optional[MapVertex] = None,
) -> Optional[Tuple[MapVertex, MapLinedef, MapLinedef]]:
    """Split a linedef at a point, preserving both sides and texture alignment."""
    if line not in mapset.linedefs:
        return None
    if math.hypot(line.v1.x - x, line.v1.y - y) <= 0.5:
        return (line.v1, line, line)
    if math.hypot(line.v2.x - x, line.v2.y - y) <= 0.5:
        return (line.v2, line, line)
    if vertex is None:
        vertex = vertex_at(mapset, x, y)
    if vertex is None:
        vertex = mapset.new_vertex(int(round(x)), int(round(y)))
    if vertex is line.v1 or vertex is line.v2:
        return (vertex, line, line)
    if vertex not in mapset.vertices:
        return None

    x1, y1 = line.v1.x, line.v1.y
    split_distance = math.hypot(vertex.x - x1, vertex.y - y1)
    front = line.front
    back = line.back
    flags, special, tag = line.flags, line.special, line.tag
    v1, v2 = line.v1, line.v2

    def clone_side(
        side: Optional[MapSidedef], offset_delta: int = 0
    ) -> Optional[MapSidedef]:
        if side is None:
            return None
        return mapset.new_sidedef(
            int(round(side.offset_x + offset_delta)),
            side.offset_y,
            side.upper,
            side.lower,
            side.middle,
            side.sector,
        )

    mapset.remove_linedef(line)
    first = mapset.new_linedef(
        v1,
        vertex,
        flags,
        special,
        tag,
        front=clone_side(front),
        back=clone_side(back),
    )
    second = mapset.new_linedef(
        vertex,
        v2,
        flags,
        special,
        tag,
        front=clone_side(front, split_distance),
        back=clone_side(back),
    )
    sync_two_sided_flag(first)
    sync_two_sided_flag(second)
    return (vertex, first, second)


def merge_vertices(mapset: MapSet, keep: MapVertex, remove: MapVertex) -> bool:
    if keep is remove or keep not in mapset.vertices or remove not in mapset.vertices:
        return False
    for line in list(remove.lines):
        if line.v1 is remove:
            line.v1 = keep
        if line.v2 is remove:
            line.v2 = keep
        if line not in keep.lines:
            keep.lines.append(line)
    for line in list(keep.lines):
        if line.v1 is line.v2:
            mapset.remove_linedef(line)
            if line in keep.lines:
                keep.lines.remove(line)
    if remove in mapset.vertices:
        mapset.vertices.remove(remove)
    return True


def merge_coincident_vertices(mapset: MapSet) -> int:
    groups: Dict[Tuple[int, int], List[MapVertex]] = {}
    for vertex in mapset.vertices:
        groups.setdefault((vertex.x, vertex.y), []).append(vertex)
    merged = 0
    for vertices in groups.values():
        if len(vertices) <= 1:
            continue
        keep = vertices[0]
        for remove in vertices[1:]:
            if merge_vertices(mapset, keep, remove):
                merged += 1
    return merged


def split_all_linedefs_at_point(
    mapset: MapSet,
    x: float,
    y: float,
    tolerance: float = 0.5,
) -> None:
    """Split every linedef passing through a point, not only the nearest one."""
    for line in list(mapset.linedefs):
        if line not in mapset.linedefs:
            continue
        if math.hypot(line.v1.x - x, line.v1.y - y) <= tolerance:
            continue
        if math.hypot(line.v2.x - x, line.v2.y - y) <= tolerance:
            continue
        distance = _distance_point_segment(
            x, y, line.v1.x, line.v1.y, line.v2.x, line.v2.y
        )
        if distance <= tolerance:
            split_linedef(mapset, line, x, y)


def split_linedef_at_point(
    mapset: MapSet,
    x: float,
    y: float,
    tolerance: float = 0.5,
    exclude: Optional[Set[MapLinedef]] = None,
) -> Optional[MapVertex]:
    """Split the nearest linedef passing through (x,y) and return the vertex."""
    best = None
    best_distance = tolerance
    for line in mapset.linedefs:
        if exclude and line in exclude:
            continue
        if math.hypot(line.v1.x - x, line.v1.y - y) <= tolerance:
            return line.v1
        if math.hypot(line.v2.x - x, line.v2.y - y) <= tolerance:
            return line.v2
        distance = _distance_point_segment(
            x, y, line.v1.x, line.v1.y, line.v2.x, line.v2.y
        )
        if distance <= best_distance:
            best_distance = distance
            best = line
    if best is None:
        return None
    result = split_linedef(mapset, best, x, y)
    return result[0] if result else None


def split_lines_at_intersections(
    mapset: MapSet,
    lines: Iterable[MapLinedef],
    others: Optional[Iterable[MapLinedef]] = None,
) -> None:
    """Split every line at its proper intersections with the other lines."""
    candidates = [line for line in lines if line in mapset.linedefs]
    if not candidates:
        return
    if others is None:
        other_lines = list(mapset.linedefs)
    else:
        other_lines = [line for line in others if line in mapset.linedefs]
    seen: Set[Tuple[int, int]] = set()
    points: Dict[MapLinedef, List[Tuple[float, float, float]]] = {}
    for first in candidates:
        for second in other_lines:
            if first is second:
                continue
            key = (min(first.id, second.id), max(first.id, second.id))
            if key in seen:
                continue
            seen.add(key)
            if (
                first.v1 is second.v1
                or first.v1 is second.v2
                or first.v2 is second.v1
                or first.v2 is second.v2
            ):
                continue
            intersection = _segment_intersection(first, second)
            if intersection is None:
                continue
            t, u, x, y = intersection
            epsilon = 1e-7
            if not (epsilon < t < 1.0 - epsilon):
                continue
            if not (epsilon < u < 1.0 - epsilon):
                continue
            points.setdefault(first, []).append((t, x, y))
            points.setdefault(second, []).append((u, x, y))
    for line, hits in points.items():
        if line not in mapset.linedefs:
            continue
        hits.sort(key=lambda hit: hit[0])
        current = line
        last_coords = None
        for _t, x, y in hits:
            if last_coords == (x, y):
                continue
            last_coords = (x, y)
            result = split_linedef(mapset, current, x, y)
            if result is None:
                break
            vertex, _first, second = result
            if second is current:
                break
            current = second


def split_intersections_with_new(
    mapset: MapSet, new_lines: Iterable[MapLinedef]
) -> None:
    new_set = [line for line in new_lines if line in mapset.linedefs]
    if not new_set:
        return
    others = [line for line in mapset.linedefs if line not in new_set]
    split_lines_at_intersections(mapset, new_set, others)
    split_lines_at_intersections(mapset, new_set, new_set)


def apply_drag_stitch(mapset: MapSet, moved_vertices: Iterable[MapVertex]) -> None:
    """Merge moved vertices that land on other vertices or lines."""
    moved = [vertex for vertex in moved_vertices if vertex in mapset.vertices]
    if not moved:
        return
    merge_coincident_vertices(mapset)
    for vertex in list(moved):
        if vertex not in mapset.vertices:
            continue
        for line in list(mapset.linedefs):
            if line.v1 is vertex or line.v2 is vertex:
                continue
            distance = _distance_point_segment(
                vertex.x,
                vertex.y,
                line.v1.x,
                line.v1.y,
                line.v2.x,
                line.v2.y,
            )
            if distance > 0.5:
                continue
            result = split_linedef(mapset, line, vertex.x, vertex.y, vertex)
            if result is not None:
                break
    clean_geometry(mapset)


def split_lines_at_vertices(mapset: MapSet, tolerance: float = 0.5) -> None:
    """Split any line that passes through an existing vertex interior."""
    changed = True
    guard = 0
    while changed and guard < len(mapset.linedefs) * 4:
        changed = False
        guard += 1
        for line in list(mapset.linedefs):
            if line not in mapset.linedefs:
                continue
            length = math.hypot(line.v2.x - line.v1.x, line.v2.y - line.v1.y)
            if length <= 0.0:
                continue
            for vertex in mapset.vertices:
                if vertex is line.v1 or vertex is line.v2:
                    continue
                distance = _distance_point_segment(
                    vertex.x, vertex.y,
                    line.v1.x, line.v1.y, line.v2.x, line.v2.y,
                )
                if distance > tolerance:
                    continue
                t = _closest_parameters(line, vertex.x, vertex.y)
                if not (0.001 < t < 0.999):
                    continue
                result = split_linedef(mapset, line, vertex.x, vertex.y, vertex)
                if result is not None:
                    changed = True
                    break
            if changed:
                break


def remove_duplicate_linedefs(mapset: MapSet) -> int:
    """Remove linedefs sharing the same pair of endpoints, merging sides."""
    groups: Dict[Tuple[int, int], List[MapLinedef]] = {}
    for line in mapset.linedefs:
        key = tuple(sorted((line.v1.id, line.v2.id)))
        groups.setdefault(key, []).append(line)
    removed = 0
    for lines in groups.values():
        if len(lines) <= 1:
            continue
        target = lines[0]
        for duplicate in lines[1:]:
            same_direction = (
                target.v1 is duplicate.v1 and target.v2 is duplicate.v2
            )
            if (
                target.special != duplicate.special
                or target.tag != duplicate.tag
                or (target.flags & ~0x0004) != (duplicate.flags & ~0x0004)
            ):
                continue
            side_pairs = []
            compatible = True
            for duplicate_front in (True, False):
                side = duplicate.front if duplicate_front else duplicate.back
                if side is None:
                    continue
                target_front = duplicate_front if same_direction else not duplicate_front
                existing = target.front if target_front else target.back
                if existing is not None:
                    if existing.sector is not side.sector:
                        compatible = False
                        break
                    for attr in ("upper", "lower", "middle"):
                        if (
                            getattr(existing, attr) not in ("", "-")
                            and getattr(side, attr) not in ("", "-")
                            and getattr(existing, attr) != getattr(side, attr)
                        ):
                            compatible = False
                            break
                    if (
                        existing.offset_x != 0
                        and side.offset_x != 0
                        and existing.offset_x != side.offset_x
                    ) or (
                        existing.offset_y != 0
                        and side.offset_y != 0
                        and existing.offset_y != side.offset_y
                    ):
                        compatible = False
                    if not compatible:
                        break
                side_pairs.append((side, target_front, existing))
            if not compatible:
                continue

            for side, target_front, existing in side_pairs:
                if existing is None:
                    mapset.attach_side(target, side, front=target_front)
                    if side is duplicate.front:
                        duplicate.front = None
                    if side is duplicate.back:
                        duplicate.back = None
                    continue
                for attr in ("upper", "lower", "middle"):
                    if getattr(existing, attr) in ("", "-"):
                        value = getattr(side, attr)
                        if value not in ("", "-"):
                            setattr(existing, attr, value)
                if existing.offset_x == 0:
                    existing.offset_x = side.offset_x
                if existing.offset_y == 0:
                    existing.offset_y = side.offset_y
                remove_sidedef(mapset, side)

            mapset.remove_linedef(duplicate, remove_sides=True)
            apply_sidedef_flags(target)
            removed += 1
    return removed


def clean_geometry(mapset: MapSet) -> None:
    """Merge coincident vertices and eliminate stacked/overlapping duplicates."""
    merge_coincident_vertices(mapset)
    split_lines_at_vertices(mapset)
    merge_coincident_vertices(mapset)
    split_lines_at_intersections(mapset, mapset.linedefs)
    merge_coincident_vertices(mapset)
    remove_duplicate_linedefs(mapset)
    for line in list(mapset.linedefs):
        if line.v1 is line.v2:
            mapset.remove_linedef(line)
    for line in mapset.linedefs:
        ensure_front_sidedef(line)
        sync_two_sided_flag(line)


def cleanup_loose_geometry(mapset: MapSet) -> Dict[str, int]:
    """Remove duplicate/intersecting linedef geometry and unreferenced records.

    Existing non-duplicate sector and sidedef properties are preserved. The
    caller owns the undo snapshot because cleanup is a map-wide edit.
    """
    before_vertices = len(mapset.vertices)
    before_lines = len(mapset.linedefs)
    before_sides = len(mapset.sidedefs)

    clean_geometry(mapset)
    repairs = mapset.repair_references()

    referenced_vertices = {
        vertex
        for line in mapset.linedefs
        for vertex in (line.v1, line.v2)
    }
    unused_vertices = [
        vertex for vertex in mapset.vertices if vertex not in referenced_vertices
    ]
    for vertex in unused_vertices:
        vertex.lines.clear()
        mapset.vertices.remove(vertex)

    return {
        "vertices_removed": before_vertices - len(mapset.vertices),
        "linedefs_removed": before_lines - len(mapset.linedefs),
        "sidedefs_removed": before_sides - len(mapset.sidedefs),
        "references_repaired": repairs,
    }
