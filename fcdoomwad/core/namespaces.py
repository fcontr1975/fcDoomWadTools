"""Doom WAD namespace detection (*_START / *_END marker regions)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, List, Optional

from .wad import Lump


_ALIASES = {
    "S": "sprites",
    "SS": "sprites",
    "F": "flats",
    "FF": "flats",
    "F1": "flats",
    "F2": "flats",
    "F3": "flats",
    "P": "patches",
    "PP": "patches",
    "P1": "patches",
    "P2": "patches",
    "P3": "patches",
    "TX": "textures",
    "HI": "hires",
}

_NAMESPACE_DISPLAY = {
    "sprites": "Sprites",
    "flats": "Flats",
    "patches": "Patches",
    "textures": "Textures",
    "hires": "Hi-res",
}


@dataclass
class NamespaceFrame:
    stem: str
    namespace: str


def split_marker(name: str) -> Optional[tuple[str, str]]:
    """Return (stem, 'start'|'end') for a namespace marker name."""
    upper = name.upper()
    if upper.endswith("_START"):
        return upper[: -len("_START")], "start"
    if upper.endswith("_END"):
        return upper[: -len("_END")], "end"
    return None


def _namespace_for_stem(stem: str) -> str:
    return _ALIASES.get(stem, stem.lower() or "other")


def _stem_matches(start_stem: str, end_stem: str) -> bool:
    if start_stem == end_stem:
        return True
    return (_ALIASES.get(start_stem) is not None and _ALIASES.get(start_stem) == _ALIASES.get(end_stem))


def compute_namespaces(lumps: Iterable[Lump]) -> List[Optional[str]]:
    """Return the effective namespace for each lump, aligned by index.

    Marker lumps themselves are assigned to the namespace they open/close so
    the UI can explain them. Unclosed namespaces stay active to the end of the
    WAD and are reported separately by validation.
    """
    result: List[Optional[str]] = []
    stack: List[NamespaceFrame] = []
    for lump in lumps:
        marker = split_marker(lump.name)
        if marker is None:
            result.append(stack[-1].namespace if stack else None)
            continue

        stem, kind = marker
        if kind == "start":
            namespace = _namespace_for_stem(stem)
            stack.append(NamespaceFrame(stem, namespace))
            result.append(namespace)
        else:
            namespace: Optional[str] = None
            if stack:
                for position in range(len(stack) - 1, -1, -1):
                    if _stem_matches(stack[position].stem, stem):
                        namespace = stack[position].namespace
                        del stack[position:]
                        break
            if namespace is None:
                namespace = _namespace_for_stem(stem)
            result.append(namespace)
    return result


def namespace_label(namespace: Optional[str]) -> str:
    if not namespace:
        return ""
    return _NAMESPACE_DISPLAY.get(namespace, namespace.replace("_", " ").title())
