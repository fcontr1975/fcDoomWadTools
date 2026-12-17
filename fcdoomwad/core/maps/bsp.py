"""Doom BSP node, seg and subsector data for the 3D renderer."""

from __future__ import annotations

import struct
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

from ...errors import MapFormatError
from ..wad import WadFile
from .mapgroup import MapGroup
from .model import MapLinedef, MapSector, MapSet, MapSidedef, MapVertex

SEG = struct.Struct("<HHhHHh")
SUBSECTOR = struct.Struct("<HH")
NODE = struct.Struct("<hhhhhhhhhhhhHH")


@dataclass
class BspSeg:
    v1: MapVertex
    v2: MapVertex
    line: MapLinedef
    side: MapSidedef
    front: bool
    offset: int

    @property
    def sector(self) -> Optional[MapSector]:
        return self.side.sector

    @property
    def back_sector(self) -> Optional[MapSector]:
        line = self.line
        if self.front:
            return line.back.sector if line.back is not None else None
        return line.front.sector if line.front is not None else None


@dataclass
class BspSubsector:
    index: int
    segs: List[BspSeg]
    sector: MapSector
    polygon: List[Tuple[float, float]] = field(default_factory=list)


@dataclass
class BspNode:
    x: int
    y: int
    dx: int
    dy: int
    bbox_front: Tuple[int, int, int, int]
    bbox_back: Tuple[int, int, int, int]
    front: int
    back: int

    def point_side(self, x: float, y: float) -> int:
        if self.dx == 0:
            if x <= self.x:
                return 1 if self.dy > 0 else 0
            return 1 if self.dy < 0 else 0
        if self.dy == 0:
            if y <= self.y:
                return 1 if self.dx < 0 else 0
            return 1 if self.dx > 0 else 0
        dx = x - self.x
        dy = y - self.y
        left = self.dx * dy
        right = self.dy * dx
        if right < left:
            return 0
        if left < right:
            return 1
        if self.dx > 0:
            return 1 if dy >= 0 else 0
        return 1 if dy < 0 else 0


@dataclass
class BspMap:
    nodes: List[BspNode]
    subsectors: List[BspSubsector]

    @property
    def root(self) -> Optional[int]:
        if self.nodes:
            return len(self.nodes) - 1
        if self.subsectors:
            return -1
        return None

    def child_node(self, value: int) -> int:
        if value & 0x8000:
            return -1 - (value & 0x7FFF)
        return value

    def child_subsector(self, value: int) -> Optional[BspSubsector]:
        index = value & 0x7FFF
        if 0 <= index < len(self.subsectors):
            return self.subsectors[index]
        return None


def _lump_data(wad: WadFile, group: MapGroup, name: str) -> Optional[bytes]:
    index = group.lump_index(name)
    if index is None:
        return None
    return wad.lumps[index].data


def _records(data: bytes, record: struct.Struct, name: str):
    if len(data) % record.size != 0:
        raise MapFormatError(
            f"{name} size {len(data)} is not a multiple of {record.size}"
        )
    return [
        record.unpack_from(data, offset)
        for offset in range(0, len(data), record.size)
    ]


def _convex_hull(points: List[Tuple[int, int]]) -> List[Tuple[int, int]]:
    unique = sorted(set(points))
    if len(unique) <= 2:
        return unique

    def cross(origin, a, b):
        return (a[0] - origin[0]) * (b[1] - origin[1]) - (
            a[1] - origin[1]
        ) * (b[0] - origin[0])

    lower: List[Tuple[int, int]] = []
    for point in unique:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], point) <= 0:
            lower.pop()
        lower.append(point)
    upper: List[Tuple[int, int]] = []
    for point in reversed(unique):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], point) <= 0:
            upper.pop()
        upper.append(point)
    return lower[:-1] + upper[:-1]



def _clip_half_plane(
    polygon: List[Tuple[float, float]],
    node: "BspNode",
    side: int,
) -> List[Tuple[float, float]]:
    if not polygon:
        return []
    result: List[Tuple[float, float]] = []

    def value(point: Tuple[float, float]) -> float:
        x, y = point
        return (y - node.y) * node.dx + (node.x - x) * node.dy

    count = len(polygon)
    for index in range(count):
        current = polygon[index]
        following = polygon[(index + 1) % count]
        current_value = value(current)
        following_value = value(following)
        current_inside = current_value >= 0 if side == 0 else current_value <= 0
        following_inside = (
            following_value >= 0 if side == 0 else following_value <= 0
        )
        if current_inside:
            result.append(current)
        if current_inside != following_inside:
            denominator = current_value - following_value
            if abs(denominator) > 1e-12:
                t = current_value / denominator
                result.append(
                    (
                        current[0] + (following[0] - current[0]) * t,
                        current[1] + (following[1] - current[1]) * t,
                    )
                )
    return result


def _build_subsector_cells(
    mapset: MapSet,
    nodes: List["BspNode"],
    subsectors: List["BspSubsector"],
) -> None:
    if not nodes or not mapset.vertices:
        return
    xs = [vertex.x for vertex in mapset.vertices]
    ys = [vertex.y for vertex in mapset.vertices]
    margin = 1024.0
    min_x, max_x = min(xs) - margin, max(xs) + margin
    min_y, max_y = min(ys) - margin, max(ys) + margin
    root_polygon = [
        (min_x, min_y),
        (max_x, min_y),
        (max_x, max_y),
        (min_x, max_y),
    ]

    def walk(node_index: int, polygon: List[Tuple[float, float]]) -> None:
        if node_index < 0 or node_index >= len(nodes) or len(polygon) < 3:
            return
        node = nodes[node_index]
        front_polygon = _clip_half_plane(polygon, node, 0)
        back_polygon = _clip_half_plane(polygon, node, 1)
        for child, child_polygon in (
            (node.front, front_polygon),
            (node.back, back_polygon),
        ):
            if len(child_polygon) < 3:
                continue
            if child & 0x8000:
                sub_index = child & 0x7FFF
                if sub_index < len(subsectors):
                    subsectors[sub_index].polygon = child_polygon
            else:
                walk(child, child_polygon)

    walk(len(nodes) - 1, root_polygon)

def read_bsp_map(
    wad: WadFile, group: MapGroup, mapset: MapSet
) -> Optional[BspMap]:
    """Read Doom BSP data for a map, or return None if it is missing/stale."""
    segs_data = _lump_data(wad, group, "SEGS")
    subsectors_data = _lump_data(wad, group, "SSECTORS")
    nodes_data = _lump_data(wad, group, "NODES")
    if not segs_data or not subsectors_data:
        return None
    try:
        seg_records = _records(segs_data, SEG, "SEGS")
        subsector_records = _records(subsectors_data, SUBSECTOR, "SSECTORS")
        node_records = _records(nodes_data, NODE, "NODES") if nodes_data else []
    except MapFormatError:
        return None
    if not subsector_records:
        return None

    vertices = mapset.vertices
    linedefs = mapset.linedefs
    segs: List[Optional[BspSeg]] = []
    for v1_index, v2_index, angle, line_index, side_flag, offset in seg_records:
        if (
            v1_index >= len(vertices)
            or v2_index >= len(vertices)
            or line_index >= len(linedefs)
            or side_flag not in (0, 1)
        ):
            return None
        v1 = vertices[v1_index]
        v2 = vertices[v2_index]
        line = linedefs[line_index]
        side = line.front if side_flag == 0 else line.back
        if side is None or side.sector is None:
            return None
        segs.append(
            BspSeg(
                v1=MapVertex(v1.id, v1.x, v1.y),
                v2=MapVertex(v2.id, v2.x, v2.y),
                line=line,
                side=side,
                front=side_flag == 0,
                offset=offset,
            )
        )

    subsectors: List[BspSubsector] = []
    for index, (numsegs, firstseg) in enumerate(subsector_records):
        if firstseg + numsegs > len(segs) or numsegs <= 0:
            return None
        sub_segs = [segs[i] for i in range(firstseg, firstseg + numsegs)]
        if any(seg is None for seg in sub_segs):
            return None
        typed_segs = [seg for seg in sub_segs if seg is not None]
        sector = typed_segs[0].sector
        if sector is None:
            return None
        polygon: List[Tuple[int, int]] = []
        for seg in typed_segs:
            polygon.append((seg.v1.x, seg.v1.y))
            polygon.append((seg.v2.x, seg.v2.y))
        polygon = _convex_hull(polygon)
        subsectors.append(
            BspSubsector(index=index, segs=typed_segs, sector=sector, polygon=polygon)
        )

    nodes: List[BspNode] = []
    for (
        x,
        y,
        dx,
        dy,
        bbox0_top,
        bbox0_bottom,
        bbox0_left,
        bbox0_right,
        bbox1_top,
        bbox1_bottom,
        bbox1_left,
        bbox1_right,
        child0,
        child1,
    ) in node_records:
        front = (child0 & 0x8000) == 0
        back = (child1 & 0x8000) == 0
        if front and child0 >= len(node_records):
            return None
        if back and child1 >= len(node_records):
            return None
        if not front and (child0 & 0x7FFF) >= len(subsectors):
            return None
        if not back and (child1 & 0x7FFF) >= len(subsectors):
            return None
        nodes.append(
            BspNode(
                x=x,
                y=y,
                dx=dx,
                dy=dy,
                bbox_front=(
                    bbox0_left,
                    bbox0_bottom,
                    bbox0_right,
                    bbox0_top,
                ),
                bbox_back=(
                    bbox1_left,
                    bbox1_bottom,
                    bbox1_right,
                    bbox1_top,
                ),
                front=child0,
                back=child1,
            )
        )

    if not nodes:
        # A single-subsector map may use an empty NODES lump.
        return BspMap(nodes=[], subsectors=subsectors[:1])
    _build_subsector_cells(mapset, nodes, subsectors)
    return BspMap(nodes=nodes, subsectors=subsectors)
