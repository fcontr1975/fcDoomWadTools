"""Map group detection and structural editing inside a WAD."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence

from ..wad import Lump, WadFile

_MAP_MARKER_RE = re.compile(r"^(?:E\dM\d|MAP\d\d)$", re.IGNORECASE)

DOOM_MAP_LUMPS: tuple[str, ...] = (
    "THINGS",
    "LINEDEFS",
    "SIDEDEFS",
    "VERTEXES",
    "SEGS",
    "SSECTORS",
    "NODES",
    "SECTORS",
    "REJECT",
    "BLOCKMAP",
)

DOOM_REQUIRED = ("THINGS", "LINEDEFS", "SIDEDEFS", "VERTEXES", "SECTORS")

EXTRA_MAP_LUMPS = (
    "BEHAVIOR",
    "ZNODES",
    "SCRIPTS",
    "TEXTMAP",
    "ENDMAP",
    "GL_VERT",
    "GL_SEGS",
    "GL_SSECT",
    "GL_NODES",
    "GL_PVS",
    "GL_PVS2",
)

_MAP_LUMP_NAMES = set(DOOM_MAP_LUMPS) | set(EXTRA_MAP_LUMPS)


def is_map_marker(name: str) -> bool:
    return bool(_MAP_MARKER_RE.match(name.split("\x00", 1)[0]))


def is_map_lump_name(name: str) -> bool:
    upper = name.upper()
    return upper in _MAP_LUMP_NAMES or upper.startswith("GL_")


@dataclass
class MapGroup:
    marker_index: int
    marker_name: str
    indices: List[int]
    format: str = "doom"
    lumps: Dict[str, int] = field(default_factory=dict)

    @property
    def marker_lump_index(self) -> int:
        return self.marker_index

    @property
    def end_index(self) -> int:
        return self.indices[-1] if self.indices else self.marker_index

    @property
    def span(self) -> int:
        return len(self.indices)

    @property
    def element_lump_indices(self) -> List[int]:
        return self.indices[1:]

    @property
    def required_lumps(self) -> Sequence[str]:
        if self.format == "udmf":
            return ("TEXTMAP",)
        return DOOM_REQUIRED

    @property
    def required_missing(self) -> List[str]:
        present = {name.upper() for name in self.lumps}
        return [name for name in self.required_lumps if name not in present]

    def has_lump(self, name: str) -> bool:
        return name.upper() in self.lumps

    def is_complete(self) -> bool:
        return not self.required_missing

    def lump_index(self, name: str) -> Optional[int]:
        index = self.lumps.get(name.upper())
        return index


def detect_map_groups(lumps: Sequence[Lump]) -> List[MapGroup]:
    groups: List[MapGroup] = []
    index = 0
    count = len(lumps)
    while index < count:
        if not is_map_marker(lumps[index].name):
            index += 1
            continue
        marker_index = index
        marker_name = lumps[index].name
        indices = [marker_index]
        lump_map: Dict[str, int] = {}
        cursor = index + 1
        while cursor < count and is_map_lump_name(lumps[cursor].name):
            name = lumps[cursor].name.upper()
            if name in lump_map:
                break
            lump_map[name] = cursor
            indices.append(cursor)
            cursor += 1
        map_format = "doom"
        if "TEXTMAP" in lump_map:
            map_format = "udmf"
        elif "BEHAVIOR" in lump_map or "ZNODES" in lump_map or "SCRIPTS" in lump_map:
            map_format = "hexen"
        groups.append(
            MapGroup(
                marker_index=marker_index,
                marker_name=marker_name,
                indices=indices,
                format=map_format,
                lumps=lump_map,
            )
        )
        index = cursor
    return groups


def group_for_lump(groups: Iterable[MapGroup], lump_index: int) -> Optional[MapGroup]:
    for group in groups:
        if group.marker_index <= lump_index <= group.end_index:
            return group
    return None


def group_for_marker(groups: Iterable[MapGroup], marker_index: int) -> Optional[MapGroup]:
    for group in groups:
        if group.marker_index == marker_index:
            return group
    return None


def build_map_group_lumps(
    wad: WadFile,
    group: MapGroup,
    element_lumps: Dict[str, bytes],
    marker_name: Optional[str] = None,
) -> List[Lump]:
    """Build replacement lumps for a map group.

    Existing optional lumps are preserved. Generated element lumps replace the
    existing same-named lumps and missing required lumps are inserted in
    canonical order. Unknown map-group lumps remain after the standard ones.
    """
    marker_lump = wad.lumps[group.marker_index]
    if marker_name is not None and marker_name != group.marker_name:
        marker = marker_lump.with_name(marker_name)
    else:
        marker = marker_lump.clone()

    replacements = {name.upper(): data for name, data in element_lumps.items()}
    result: List[Lump] = [marker]
    used_original: set[int] = {group.marker_index}
    used_replacements: set[str] = set()

    if group.format == "udmf":
        order = ("TEXTMAP", "ENDMAP", "ZNODES", "BEHAVIOR", "SCRIPTS")
    else:
        order = (
            "THINGS",
            "LINEDEFS",
            "SIDEDEFS",
            "VERTEXES",
            "SEGS",
            "SSECTORS",
            "NODES",
            "SECTORS",
            "REJECT",
            "BLOCKMAP",
        )

    for name in order:
        upper = name.upper()
        original_index = group.lumps.get(upper)
        if upper in replacements:
            result.append(Lump.create(upper, replacements[upper]))
            used_replacements.add(upper)
            if original_index is not None:
                used_original.add(original_index)
        elif original_index is not None:
            result.append(wad.lumps[original_index].clone())
            used_original.add(original_index)

    for lump_index in group.indices:
        if lump_index not in used_original:
            lump = wad.lumps[lump_index]
            upper = lump.upper_name
            if upper in replacements and upper not in used_replacements:
                result.append(Lump.create(upper, replacements[upper]))
                used_replacements.add(upper)
            else:
                result.append(lump.clone())
            used_original.add(lump_index)

    for name, data in replacements.items():
        if name not in used_replacements:
            result.append(Lump.create(name, data))
            used_replacements.add(name)
    return result


def replace_map_group(
    wad: WadFile,
    group: MapGroup,
    element_lumps: Dict[str, bytes],
    marker_name: Optional[str] = None,
    description: str = "Save map",
) -> None:
    new_lumps = build_map_group_lumps(wad, group, element_lumps, marker_name)
    wad.replace_range(group.marker_index, len(group.indices), new_lumps, description)


def create_map_group_lumps(
    marker_name: str,
    element_lumps: Dict[str, bytes],
    format: str = "doom",
    extra_lumps: Optional[Sequence[Lump]] = None,
) -> List[Lump]:
    result: List[Lump] = [Lump.create(marker_name)]
    if format == "udmf":
        order = ("TEXTMAP", "ENDMAP")
    else:
        order = DOOM_MAP_LUMPS
    for name in order:
        data = element_lumps.get(name.upper())
        if data is not None:
            result.append(Lump.create(name, data))
    for name, data in element_lumps.items():
        if name.upper() not in {lump.upper_name for lump in result}:
            result.append(Lump.create(name, data))
    if extra_lumps:
        for lump in extra_lumps:
            if lump.upper_name not in {entry.upper_name for entry in result}:
                result.append(lump.clone())
    return result
