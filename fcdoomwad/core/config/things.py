"""Doom/Doom II thing type metadata.

The metadata is intentionally a local data file so the editor can show useful
thing names without requiring Ultimate Doom Builder or SLADE at runtime.
Unknown types fall back to a generic entry with the numeric type.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Dict, List, Optional, Tuple


@dataclass(frozen=True)
class ThingInfo:
    type: int
    name: str
    class_name: str = ""
    sprite: str = ""
    radius: int = 20
    display_radius: int = 16
    height: int = 16
    color: Optional[Tuple[int, int, int]] = None
    group: str = ""
    decoration: bool = False
    angle: bool = True


_DATA_PATH = Path(__file__).resolve().parent / "data" / "doom_things.json"

THING_FLAGS = (
    (1, "Easy Skill"),
    (2, "Medium Skill"),
    (4, "Hard Skill"),
    (8, "Ambush (Deaf)"),
    (16, "Multiplayer Only"),
)


@lru_cache(maxsize=1)
def load_thing_catalog() -> Dict[int, ThingInfo]:
    result: Dict[int, ThingInfo] = {}
    try:
        raw = json.loads(_DATA_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return result
    entries = raw.get("things", {})
    if not isinstance(entries, dict):
        return result
    for key, value in entries.items():
        try:
            thing_type = int(key)
        except (TypeError, ValueError):
            continue
        color_value = value.get("color")
        color: Optional[Tuple[int, int, int]] = None
        if isinstance(color_value, list) and len(color_value) == 3:
            try:
                color = tuple(int(channel) for channel in color_value)  # type: ignore[assignment]
            except (TypeError, ValueError):
                color = None
        result[thing_type] = ThingInfo(
            type=thing_type,
            name=str(value.get("name") or f"Thing {thing_type}"),
            class_name=str(value.get("class_name") or ""),
            sprite=str(value.get("sprite") or ""),
            radius=int(value.get("radius", 20)),
            display_radius=int(value.get("display_radius", value.get("radius", 20))),
            height=int(value.get("height", 16)),
            color=color,
            group=str(value.get("group") or ""),
            decoration=bool(value.get("decoration", False)),
            angle=bool(value.get("angle", True)),
        )
    return result


def thing_info(thing_type: int) -> ThingInfo:
    return load_thing_catalog().get(
        int(thing_type),
        ThingInfo(
            type=int(thing_type),
            name=f"Thing {thing_type}",
            group="Unknown",
            color=(255, 176, 64),
        ),
    )


def thing_sprite_candidates(sprite_spec: str) -> List[str]:
    """Return likely lump names for a sprite preview (e.g. TROOA? -> TROOA1)."""
    spec = (sprite_spec or "").upper()
    if not spec:
        return []
    base = spec[:4]
    frame = spec[4] if len(spec) > 4 and spec[4] not in "?*" else "A"
    candidates = []
    for rotation in "1023456789":
        candidates.append(base + frame + rotation)
    for rotation in "1023456789":
        for fallback_frame in "ABCDEFGHIJKLMNOPQRSTUVWXYZ[]\\":
            candidates.append(base + fallback_frame + rotation)
    return candidates
