"""Doom binary map format reader/writer."""

from __future__ import annotations

import struct
from typing import Dict, List, Optional, Tuple

from ...errors import MapFormatError
from ..wad import WadFile, decode_lump_name, encode_lump_name
from .mapgroup import MapGroup
from .model import MapSet, texture_name

VERTEX = struct.Struct("<hh")
LINEDEF = struct.Struct("<HHHHHHH")
SIDEDEF = struct.Struct("<hh8s8s8sH")
SECTOR = struct.Struct("<hh8s8shhh")
THING = struct.Struct("<hhHHH")

REQUIRED_LUMPS = ("THINGS", "LINEDEFS", "SIDEDEFS", "VERTEXES", "SECTORS")


def _lump_data(wad: WadFile, group: MapGroup, name: str) -> bytes:
    index = group.lump_index(name)
    if index is None:
        raise MapFormatError(f"Map {group.marker_name} is missing {name}")
    return wad.lumps[index].data


def _records(data: bytes, record: struct.Struct, name: str, expected: Optional[int] = None):
    if len(data) % record.size != 0:
        raise MapFormatError(
            f"{name} size {len(data)} is not a multiple of {record.size}"
        )
    count = len(data) // record.size
    if expected is not None and count != expected:
        raise MapFormatError(f"{name} has {count} records, expected {expected}")
    return [record.unpack_from(data, offset) for offset in range(0, len(data), record.size)]


def read_doom_map(wad: WadFile, group: MapGroup) -> MapSet:
    for name in REQUIRED_LUMPS:
        if not group.has_lump(name):
            raise MapFormatError(f"Map {group.marker_name} is missing {name}")
    vertex_records = _records(_lump_data(wad, group, "VERTEXES"), VERTEX, "VERTEXES")
    sector_records = _records(_lump_data(wad, group, "SECTORS"), SECTOR, "SECTORS")
    side_records = _records(_lump_data(wad, group, "SIDEDEFS"), SIDEDEF, "SIDEDEFS")
    line_records = _records(_lump_data(wad, group, "LINEDEFS"), LINEDEF, "LINEDEFS")
    thing_records = _records(_lump_data(wad, group, "THINGS"), THING, "THINGS")

    mapset = MapSet(marker_name=group.marker_name, map_format="doom")
    vertices = [mapset.new_vertex(x, y) for x, y in vertex_records]
    sectors = [
        mapset.new_sector(fh, ch, decode_lump_name(ft), decode_lump_name(ct), light, special, tag)
        for fh, ch, ft, ct, light, special, tag in sector_records
    ]

    sides = []
    for offset_x, offset_y, upper, lower, middle, sector_index in side_records:
        if sector_index >= len(sectors):
            raise MapFormatError(
                f"SIDEDEFS references sector {sector_index}, but only {len(sectors)} exist"
            )
        sides.append(
            mapset.new_sidedef(
                offset_x,
                offset_y,
                decode_lump_name(upper),
                decode_lump_name(lower),
                decode_lump_name(middle),
                sectors[sector_index],
            )
        )

    for v1_index, v2_index, flags, special, tag, front_index, back_index in line_records:
        if v1_index >= len(vertices) or v2_index >= len(vertices):
            raise MapFormatError("LINEDEFS references a vertex outside VERTEXES")
        front = None
        back = None
        if front_index != 0xFFFF:
            if front_index >= len(sides):
                raise MapFormatError(
                    "LINEDEFS references a front sidedef outside SIDEDEFS"
                )
            front = sides[front_index]
        if back_index != 0xFFFF:
            if back_index >= len(sides):
                raise MapFormatError(
                    "LINEDEFS references a back sidedef outside SIDEDEFS"
                )
            back = sides[back_index]
        mapset.new_linedef(
            vertices[v1_index],
            vertices[v2_index],
            flags,
            special,
            tag,
            front,
            back,
        )

    for x, y, angle, thing_type, flags in thing_records:
        mapset.new_thing(x, y, angle, thing_type, flags)

    return mapset


def _check_int16(value: int, label: str) -> int:
    if not -32768 <= value <= 32767:
        raise MapFormatError(f"{label} {value} is outside the signed 16-bit range")
    return value


def _check_uint16(value: int, label: str) -> int:
    if not 0 <= value <= 65535:
        raise MapFormatError(f"{label} {value} is outside the unsigned 16-bit range")
    return value


def write_doom_map(mapset: MapSet) -> Dict[str, bytes]:
    errors = mapset.validate()
    if errors:
        raise MapFormatError("; ".join(errors[:10]))
    if len(mapset.vertices) > 65535:
        raise MapFormatError("Too many vertices for the Doom map format")
    if len(mapset.sidedefs) > 65535:
        raise MapFormatError("Too many sidedefs for the Doom map format")
    if len(mapset.linedefs) > 65535:
        raise MapFormatError("Too many linedefs for the Doom map format")
    if len(mapset.sectors) > 65535:
        raise MapFormatError("Too many sectors for the Doom map format")

    vertex_index = {vertex: index for index, vertex in enumerate(mapset.vertices)}
    side_index = {side: index for index, side in enumerate(mapset.sidedefs)}
    sector_index = {sector: index for index, sector in enumerate(mapset.sectors)}

    vertex_data = b"".join(
        VERTEX.pack(_check_int16(v.x, "Vertex X"), _check_int16(v.y, "Vertex Y"))
        for v in mapset.vertices
    )

    side_data = b"".join(
        SIDEDEF.pack(
            _check_int16(side.offset_x, "Side X offset"),
            _check_int16(side.offset_y, "Side Y offset"),
            encode_lump_name(side.upper),
            encode_lump_name(side.lower),
            encode_lump_name(side.middle),
            sector_index[side.sector] if side.sector is not None else 0xFFFF,
        )
        for side in mapset.sidedefs
    )

    line_data = b"".join(
        LINEDEF.pack(
            vertex_index[line.v1],
            vertex_index[line.v2],
            _check_uint16(line.flags, "Line flags"),
            _check_uint16(line.special, "Line special"),
            _check_uint16(line.tag, "Line tag"),
            side_index[line.front] if line.front is not None else 0xFFFF,
            side_index[line.back] if line.back is not None else 0xFFFF,
        )
        for line in mapset.linedefs
    )

    sector_data = b"".join(
        SECTOR.pack(
            _check_int16(sector.floor_height, "Sector floor height"),
            _check_int16(sector.ceiling_height, "Sector ceiling height"),
            encode_lump_name(sector.floor_texture),
            encode_lump_name(sector.ceiling_texture),
            _check_int16(sector.light, "Sector light"),
            _check_int16(sector.special, "Sector special"),
            _check_int16(sector.tag, "Sector tag"),
        )
        for sector in mapset.sectors
    )

    thing_data = b"".join(
        THING.pack(
            _check_int16(thing.x, "Thing X"),
            _check_int16(thing.y, "Thing Y"),
            _check_uint16(thing.angle, "Thing angle"),
            _check_uint16(thing.type, "Thing type"),
            _check_uint16(thing.flags, "Thing flags"),
        )
        for thing in mapset.things
    )

    return {
        "THINGS": thing_data,
        "LINEDEFS": line_data,
        "SIDEDEFS": side_data,
        "VERTEXES": vertex_data,
        "SECTORS": sector_data,
    }
