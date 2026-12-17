"""In-memory Doom map model with stable object references.

The model deliberately keeps map elements as objects, mirroring the approach
used by SLADE and Ultimate Doom Builder. Indices are only computed when a map
is serialized, so edits cannot leave stale numeric references behind.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple


def texture_name(value: str | bytes) -> str:
    if isinstance(value, bytes):
        value = value.split(b"\x00", 1)[0].decode("latin-1", errors="replace")
    return value.split("\x00", 1)[0][:8]


@dataclass(eq=False)
class MapVertex:
    id: int
    x: int
    y: int
    groups: int = 0
    lines: List["MapLinedef"] = field(default_factory=list, repr=False)


@dataclass(eq=False)
class MapSector:
    id: int
    floor_height: int = 0
    ceiling_height: int = 128
    floor_texture: str = "-"
    ceiling_texture: str = "-"
    light: int = 160
    special: int = 0
    tag: int = 0
    groups: int = 0
    lines: List["MapLinedef"] = field(default_factory=list, repr=False)
    sides: List["MapSidedef"] = field(default_factory=list, repr=False)


@dataclass(eq=False)
class MapSidedef:
    id: int
    offset_x: int = 0
    offset_y: int = 0
    upper: str = "-"
    lower: str = "-"
    middle: str = "-"
    sector: Optional[MapSector] = None
    line: Optional["MapLinedef"] = None


@dataclass(eq=False)
class MapLinedef:
    id: int
    v1: MapVertex
    v2: MapVertex
    flags: int = 0
    special: int = 0
    tag: int = 0
    groups: int = 0
    front: Optional[MapSidedef] = None
    back: Optional[MapSidedef] = None


@dataclass(eq=False)
class MapThing:
    id: int
    x: int
    y: int
    angle: int = 0
    type: int = 1
    flags: int = 7
    groups: int = 0


LINEDEF_FLAG_IMPASSABLE = 0x0001
LINEDEF_FLAG_TWO_SIDED = 0x0004


def sync_two_sided_flag(line: MapLinedef) -> bool:
    """Keep Doom flag 4 in sync with front/back sidedef presence.

    Doom stores two-sidedness physically as the presence of a back sidedef;
    the flag is a serialized mirror. This only touches flag 4 so intentional
    Impassable flags on two-sided lines are preserved.
    """
    two_sided = line.front is not None and line.back is not None
    if two_sided:
        if line.flags & LINEDEF_FLAG_TWO_SIDED:
            return False
        line.flags |= LINEDEF_FLAG_TWO_SIDED
        return True
    if not (line.flags & LINEDEF_FLAG_TWO_SIDED):
        return False
    line.flags &= ~LINEDEF_FLAG_TWO_SIDED
    return True


def ensure_front_sidedef(line: MapLinedef) -> bool:
    """Flip a back-only line so the defined sidedef becomes its front side."""
    if line.front is None and line.back is not None:
        line.v1, line.v2 = line.v2, line.v1
        line.front, line.back = line.back, line.front
        return True
    return False


def apply_sidedef_flags(line: MapLinedef) -> bool:
    """Apply UDB-style single/double-sided flags after a topology change.

    UDB treats flag 1 (Impassable) as its single-sided flag for Doom maps:
    new single-sided lines become blocking, while two-sided lines clear it.
    """
    if line.front is not None and line.back is not None:
        new_flags = (line.flags | LINEDEF_FLAG_TWO_SIDED) & ~LINEDEF_FLAG_IMPASSABLE
    else:
        new_flags = (line.flags & ~LINEDEF_FLAG_TWO_SIDED) | LINEDEF_FLAG_IMPASSABLE
    if new_flags == line.flags:
        return False
    line.flags = new_flags
    return True


def sidedef_flag_mismatch(line: MapLinedef) -> Optional[str]:
    has_back = line.back is not None
    flag_set = bool(line.flags & LINEDEF_FLAG_TWO_SIDED)
    if has_back and not flag_set:
        return "has a back sidedef but the Two Sided flag is clear"
    if flag_set and not has_back:
        return "has the Two Sided flag set but no back sidedef"
    return None


class MapSet:
    def __init__(
        self,
        marker_name: str = "MAP01",
        map_format: str = "doom",
        config: object = None,
    ) -> None:
        self.marker_name = marker_name
        self.format = map_format
        self.config = config
        self.vertices: List[MapVertex] = []
        self.sectors: List[MapSector] = []
        self.sidedefs: List[MapSidedef] = []
        self.linedefs: List[MapLinedef] = []
        self.things: List[MapThing] = []
        self.next_id = 1

    def _new_id(self) -> int:
        value = self.next_id
        self.next_id += 1
        return value

    # --------------------------------------------------------------- creation

    def new_vertex(self, x: int, y: int) -> MapVertex:
        vertex = MapVertex(self._new_id(), int(x), int(y))
        self.vertices.append(vertex)
        return vertex

    def new_sector(
        self,
        floor_height: int = 0,
        ceiling_height: int = 128,
        floor_texture: str = "-",
        ceiling_texture: str = "-",
        light: int = 160,
        special: int = 0,
        tag: int = 0,
    ) -> MapSector:
        sector = MapSector(
            id=self._new_id(),
            floor_height=int(floor_height),
            ceiling_height=int(ceiling_height),
            floor_texture=texture_name(floor_texture),
            ceiling_texture=texture_name(ceiling_texture),
            light=int(light),
            special=int(special),
            tag=int(tag),
        )
        self.sectors.append(sector)
        return sector

    def new_sidedef(
        self,
        offset_x: int = 0,
        offset_y: int = 0,
        upper: str = "-",
        lower: str = "-",
        middle: str = "-",
        sector: Optional[MapSector] = None,
    ) -> MapSidedef:
        side = MapSidedef(
            id=self._new_id(),
            offset_x=int(offset_x),
            offset_y=int(offset_y),
            upper=texture_name(upper),
            lower=texture_name(lower),
            middle=texture_name(middle),
            sector=sector,
        )
        self.sidedefs.append(side)
        if sector is not None:
            sector.sides.append(side)
        return side

    def new_linedef(
        self,
        v1: MapVertex,
        v2: MapVertex,
        flags: int = 0,
        special: int = 0,
        tag: int = 0,
        front: Optional[MapSidedef] = None,
        back: Optional[MapSidedef] = None,
    ) -> MapLinedef:
        line = MapLinedef(
            id=self._new_id(),
            v1=v1,
            v2=v2,
            flags=int(flags),
            special=int(special),
            tag=int(tag),
            front=front,
            back=back,
        )
        self.linedefs.append(line)
        v1.lines.append(line)
        if v2 is not v1:
            v2.lines.append(line)
        if front is not None:
            front.line = line
            if front.sector is not None and line not in front.sector.lines:
                front.sector.lines.append(line)
        if back is not None:
            back.line = line
            if back.sector is not None and line not in back.sector.lines:
                back.sector.lines.append(line)
        return line

    def new_thing(
        self, x: int, y: int, angle: int = 0, thing_type: int = 1, flags: int = 7
    ) -> MapThing:
        thing = MapThing(
            id=self._new_id(),
            x=int(x),
            y=int(y),
            angle=int(angle),
            type=int(thing_type),
            flags=int(flags),
        )
        self.things.append(thing)
        return thing

    def attach_side(self, line: MapLinedef, side: MapSidedef, front: bool) -> None:
        if front:
            line.front = side
        else:
            line.back = side
        side.line = line
        if side.sector is not None and line not in side.sector.lines:
            side.sector.lines.append(line)
        if side.line is not None:
            for vertex in (line.v1, line.v2):
                if line not in vertex.lines:
                    vertex.lines.append(line)

    # --------------------------------------------------------------- deletion

    def remove_linedef(self, line: MapLinedef, remove_sides: bool = True) -> None:
        if line not in self.linedefs:
            return
        for vertex in (line.v1, line.v2):
            if line in vertex.lines:
                vertex.lines.remove(line)
        for side in (line.front, line.back):
            if side is not None:
                side.line = None
                if remove_sides:
                    if side.sector is not None and side in side.sector.sides:
                        side.sector.sides.remove(side)
                    if side in self.sidedefs:
                        self.sidedefs.remove(side)
                if side.sector is not None and line in side.sector.lines:
                    side.sector.lines.remove(line)
        self.linedefs.remove(line)

    def remove_sector(self, sector: MapSector) -> None:
        for line in list(self.linedefs):
            front_is_target = line.front is not None and line.front.sector is sector
            back_is_target = line.back is not None and line.back.sector is sector
            if not (front_is_target or back_is_target):
                continue
            if front_is_target and back_is_target:
                self.remove_linedef(line)
            elif front_is_target and line.back is not None:
                old_front = line.front
                line.v1, line.v2 = line.v2, line.v1
                line.front = line.back
                line.back = None
                line.front.line = line
                old_front.line = None
                if old_front in self.sidedefs:
                    self.sidedefs.remove(old_front)
            elif back_is_target and line.front is not None:
                old_back = line.back
                line.back = None
                old_back.line = None
                if old_back in self.sidedefs:
                    self.sidedefs.remove(old_back)
            else:
                self.remove_linedef(line)
        for side in list(self.sidedefs):
            if side.sector is sector:
                if side.line is not None:
                    if side.line.front is side:
                        side.line.front = None
                    if side.line.back is side:
                        side.line.back = None
                side.line = None
                side.sector = None
                self.sidedefs.remove(side)
        if sector in self.sectors:
            self.sectors.remove(sector)

    def remove_vertex(self, vertex: MapVertex) -> None:
        for line in list(vertex.lines):
            self.remove_linedef(line)
        if vertex in self.vertices:
            self.vertices.remove(vertex)

    def remove_thing(self, thing: MapThing) -> None:
        if thing in self.things:
            self.things.remove(thing)

    # ----------------------------------------------------------------- helpers

    def bounds(self) -> Tuple[int, int, int, int]:
        if not self.vertices:
            return (0, 0, 0, 0)
        xs = [vertex.x for vertex in self.vertices]
        ys = [vertex.y for vertex in self.vertices]
        return (min(xs), min(ys), max(xs), max(ys))

    def sector_polygons(self, sector: MapSector) -> List[List[Tuple[int, int]]]:
        edges: List[Tuple[Tuple[int, int], Tuple[int, int]]] = []
        seen_lines = set()
        for side in sector.sides:
            line = side.line
            if line is None or line in seen_lines:
                continue
            seen_lines.add(line)
            if line.front is side:
                edges.append(((line.v1.x, line.v1.y), (line.v2.x, line.v2.y)))
            else:
                edges.append(((line.v2.x, line.v2.y), (line.v1.x, line.v1.y)))
        adjacency: Dict[Tuple[int, int], List[int]] = {}
        for index, (start, _end) in enumerate(edges):
            adjacency.setdefault(start, []).append(index)
        used = [False] * len(edges)
        polygons: List[List[Tuple[int, int]]] = []
        for edge_index, (start, end) in enumerate(edges):
            if used[edge_index]:
                continue
            polygon: List[Tuple[int, int]] = [start]
            used[edge_index] = True
            current = end
            guard = 0
            while current != start and guard <= len(edges):
                guard += 1
                polygon.append(current)
                next_edge = None
                for candidate in adjacency.get(current, []):
                    if not used[candidate]:
                        next_edge = candidate
                        break
                if next_edge is None:
                    break
                used[next_edge] = True
                current = edges[next_edge][1]
            if current == start and len(polygon) >= 3:
                polygons.append(polygon)
        return polygons

    def sector_contains_point(self, sector: MapSector, x: float, y: float) -> bool:
        loops = self.sector_polygons(sector)
        if not loops:
            return False
        outer = polygon_loops_without_holes(loops)
        if not any(point_in_polygon(x, y, loop) for loop in outer):
            return False
        for loop in loops:
            if loop in outer:
                continue
            if point_in_polygon(x, y, loop):
                return False
        return True

    def sector_at(self, x: float, y: float) -> Optional[MapSector]:
        matches = [
            sector
            for sector in self.sectors
            if self.sector_contains_point(sector, x, y)
        ]
        if not matches:
            return None

        def loop_area(loop) -> float:
            area = 0.0
            for index, (x1, y1) in enumerate(loop):
                x2, y2 = loop[(index + 1) % len(loop)]
                area += x1 * y2 - x2 * y1
            return abs(area) * 0.5

        return min(
            matches,
            key=lambda sector: sum(
                loop_area(loop) for loop in self.sector_polygons(sector)
            ),
        )

    # ------------------------------------------------------------------- state

    def to_state(self) -> dict:
        return {
            "marker_name": self.marker_name,
            "format": self.format,
            "next_id": self.next_id,
            "vertices": [(v.id, v.x, v.y, v.groups) for v in self.vertices],
            "sectors": [
                (
                    s.id,
                    s.floor_height,
                    s.ceiling_height,
                    s.floor_texture,
                    s.ceiling_texture,
                    s.light,
                    s.special,
                    s.tag,
                    s.groups,
                )
                for s in self.sectors
            ],
            "sidedefs": [
                (
                    s.id,
                    s.offset_x,
                    s.offset_y,
                    s.upper,
                    s.lower,
                    s.middle,
                    s.sector.id if s.sector is not None else None,
                )
                for s in self.sidedefs
            ],
            "linedefs": [
                (
                    l.id,
                    l.v1.id,
                    l.v2.id,
                    l.flags,
                    l.special,
                    l.tag,
                    l.front.id if l.front is not None else None,
                    l.back.id if l.back is not None else None,
                    l.groups,
                )
                for l in self.linedefs
            ],
            "things": [(t.id, t.x, t.y, t.angle, t.type, t.flags, t.groups) for t in self.things],
        }

    @classmethod
    def from_state(cls, state: dict, config: object = None) -> "MapSet":
        mapset = cls(
            marker_name=state.get("marker_name", "MAP01"),
            map_format=state.get("format", "doom"),
            config=config,
        )
        mapset.next_id = int(state.get("next_id", 1))
        vertices: Dict[int, MapVertex] = {}
        sectors: Dict[int, MapSector] = {}
        sidedefs: Dict[int, MapSidedef] = {}
        for record in state.get("vertices", []):
            ident, x, y = record[:3]
            groups = int(record[3]) if len(record) > 3 else 0
            vertex = MapVertex(int(ident), int(x), int(y), groups)
            mapset.vertices.append(vertex)
            vertices[vertex.id] = vertex
        for record in state.get("sectors", []):
            ident, fh, ch, ft, ct, light, special, tag = record[:8]
            groups = int(record[8]) if len(record) > 8 else 0
            sector = MapSector(
                int(ident),
                int(fh),
                int(ch),
                texture_name(ft),
                texture_name(ct),
                int(light),
                int(special),
                int(tag),
                groups,
            )
            mapset.sectors.append(sector)
            sectors[sector.id] = sector
        for record in state.get("sidedefs", []):
            ident, ox, oy, upper, lower, middle, sector_id = record
            sector = sectors.get(int(sector_id)) if sector_id is not None else None
            side = MapSidedef(
                int(ident),
                int(ox),
                int(oy),
                texture_name(upper),
                texture_name(lower),
                texture_name(middle),
                sector,
            )
            mapset.sidedefs.append(side)
            sidedefs[side.id] = side
            if sector is not None:
                sector.sides.append(side)
        for record in state.get("linedefs", []):
            ident, v1_id, v2_id, flags, special, tag, front_id, back_id = record[:8]
            groups = int(record[8]) if len(record) > 8 else 0
            v1 = vertices[int(v1_id)]
            v2 = vertices[int(v2_id)]
            front = sidedefs.get(int(front_id)) if front_id is not None else None
            back = sidedefs.get(int(back_id)) if back_id is not None else None
            line = MapLinedef(
                int(ident),
                v1,
                v2,
                int(flags),
                int(special),
                int(tag),
                groups,
                front,
                back,
            )
            mapset.linedefs.append(line)
            v1.lines.append(line)
            if v2 is not v1:
                v2.lines.append(line)
            if front is not None:
                front.line = line
            if back is not None:
                back.line = line
        for record in state.get("things", []):
            ident, x, y, angle, thing_type, flags = record[:6]
            groups = int(record[6]) if len(record) > 6 else 0
            mapset.things.append(
                MapThing(
                    int(ident), int(x), int(y), int(angle),
                    int(thing_type), int(flags), groups,
                )
            )
        for sector in mapset.sectors:
            sector.lines = [
                line
                for line in mapset.linedefs
                if (line.front is not None and line.front.sector is sector)
                or (line.back is not None and line.back.sector is sector)
            ]
        return mapset

    def repair_references(self) -> int:
        """Repair stale sector/sidedef references before saving.

        Sidedefs are authoritative for two-sidedness, but sector membership
        lists are caches. If an operation leaves a sidedef pointing at a
        sector that was dropped from the sector list, reattach that sector
        object (or map it to the current sector with the same id), remove
        orphan sidedefs and rebuild all sector membership lists.
        """
        repairs = 0
        sector_by_id = {sector.id: sector for sector in self.sectors}
        for side in list(self.sidedefs):
            sector = side.sector
            if sector is None or sector in self.sectors:
                continue
            existing = sector_by_id.get(sector.id)
            if existing is not None and existing is not sector:
                side.sector = existing
            else:
                self.sectors.append(sector)
                sector_by_id[sector.id] = sector
            repairs += 1

        attached: Set[MapSidedef] = set()
        for line in self.linedefs:
            for is_front in (True, False):
                side = line.front if is_front else line.back
                if side is None:
                    continue
                if side not in self.sidedefs:
                    self.sidedefs.append(side)
                    repairs += 1
                if side.line is not line:
                    side.line = line
                    repairs += 1
                attached.add(side)

        for side in list(self.sidedefs):
            if side in attached:
                continue
            if side.line is not None:
                side.line = None
                repairs += 1
            side.sector = None
            self.sidedefs.remove(side)
            repairs += 1

        sector_set = set(self.sectors)
        before = {
            sector: (list(sector.sides), list(sector.lines))
            for sector in self.sectors
        }
        for sector in self.sectors:
            sector.sides.clear()
            sector.lines.clear()
        for side in self.sidedefs:
            sector = side.sector
            if sector is not None and sector in sector_set:
                sector.sides.append(side)
        for line in self.linedefs:
            for side in (line.front, line.back):
                sector = side.sector if side is not None else None
                if sector is not None and sector in sector_set:
                    if line not in sector.lines:
                        sector.lines.append(line)
        for sector, old_lists in before.items():
            if old_lists != (sector.sides, sector.lines):
                repairs += 1

        for line in self.linedefs:
            if ensure_front_sidedef(line):
                repairs += 1
            if sync_two_sided_flag(line):
                repairs += 1
        return repairs

    def clone(self) -> "MapSet":
        return MapSet.from_state(self.to_state(), self.config)

    def validate(self) -> List[str]:
        errors: List[str] = []
        if len(self.vertices) > 65535:
            errors.append("More than 65535 vertices")
        if len(self.sidedefs) > 65535:
            errors.append("More than 65535 sidedefs")
        if len(self.linedefs) > 65535:
            errors.append("More than 65535 linedefs")
        if len(self.sectors) > 65535:
            errors.append("More than 65535 sectors")
        for line in self.linedefs:
            if line.v1 not in self.vertices or line.v2 not in self.vertices:
                errors.append(f"Line {line.id} references a missing vertex")
            if line.front is not None and line.front.sector is None:
                errors.append(f"Line {line.id} has a sidedef without a sector")
        for side in self.sidedefs:
            if side.sector is None:
                errors.append(f"Sidedef {side.id} has no sector")
            elif side.sector not in self.sectors:
                errors.append(
                    f"Sidedef {side.id} references a sector that is not in the map"
                )
        return errors


def remove_sidedef(mapset: MapSet, side: MapSidedef) -> None:
    """Detach and delete a sidedef while keeping sector references consistent."""
    line = side.line
    if line is not None:
        if line.front is side:
            line.front = None
        if line.back is side:
            line.back = None
    sector = side.sector
    side.line = None
    side.sector = None
    if sector is not None:
        if side in sector.sides:
            sector.sides.remove(side)
        if line is not None and line in sector.lines:
            still_used = (
                line.front is not None and line.front.sector is sector
            ) or (
                line.back is not None and line.back.sector is sector
            )
            if not still_used:
                sector.lines.remove(line)
    if side in mapset.sidedefs:
        mapset.sidedefs.remove(side)


def set_sidedef_sector(
    mapset: MapSet, side: MapSidedef, sector: Optional[MapSector]
) -> None:
    """Move a sidedef to another sector, updating sides/lines lists."""
    if side.sector is sector:
        return
    old_sector = side.sector
    line = side.line
    if old_sector is not None:
        if side in old_sector.sides:
            old_sector.sides.remove(side)
        if line is not None and line in old_sector.lines:
            still_used = (
                line.front is not None
                and line.front is not side
                and line.front.sector is old_sector
            ) or (
                line.back is not None
                and line.back is not side
                and line.back.sector is old_sector
            )
            if not still_used:
                old_sector.lines.remove(line)
    side.sector = sector
    if sector is not None:
        if side not in sector.sides:
            sector.sides.append(side)
        if line is not None and line not in sector.lines:
            sector.lines.append(line)


def polygon_loops_without_holes(
    loops: Sequence[Sequence[Tuple[float, float]]],
) -> List[List[Tuple[float, float]]]:
    """Keep outer loops and drop hole loops using even-odd nesting depth.

    A sector can be bounded by several disjoint loops and by hole loops (for
    example the ring around an inner sector). Filling the hole loops paints
    over the sectors enclosed by them, so callers that need a visible fill must
    only use the outer loops. UDB triangulates the actual surface; this is the
    equivalent outer-loop selection for our CPU/Tk renderer.
    """
    if len(loops) <= 1:
        return [list(loop) for loop in loops]

    def representative(loop):
        count = len(loop)
        for index in range(count):
            x1, y1 = loop[index]
            x2, y2 = loop[(index + 1) % count]
            if x1 != x2 or y1 != y2:
                return ((x1 + x2) / 2, (y1 + y2) / 2)
        return (loop[0][0], loop[0][1])

    result: List[List[Tuple[float, float]]] = []
    for index, loop in enumerate(loops):
        point = representative(loop)
        depth = 0
        for other_index, other in enumerate(loops):
            if other_index == index:
                continue
            if point_in_polygon(point[0], point[1], other):
                depth += 1
        if depth % 2 == 0:
            result.append(list(loop))
    return result


def point_in_polygon(x: float, y: float, polygon: Sequence[Tuple[float, float]]) -> bool:
    inside = False
    count = len(polygon)
    if count < 3:
        return False
    j = count - 1
    for i in range(count):
        xi, yi = polygon[i]
        xj, yj = polygon[j]
        if ((yi > y) != (yj > y)) and (
            x < (xj - xi) * (y - yi) / ((yj - yi) or 1e-30) + xi
        ):
            inside = not inside
        j = i
    return inside
