"""Safe raw export naming for WAD lumps."""

from __future__ import annotations

from re import sub

from .detect import DetectionResult
from .wad import Lump


def raw_export_suffix(lump: Lump, detection: DetectionResult | None = None) -> str:
    """Return the matching raw-export suffix without converting payload bytes."""
    data = lump.data
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return ".gif"
    if data.startswith(b"BM"):
        return ".bmp"
    if detection is not None:
        if detection.lump_type.id == "text":
            return ".txt"
        if detection.lump_type.id == "palette":
            return ".pal"
    return ".lmp"


def safe_export_name(name: str, index: int) -> str:
    """Return a non-empty filename stem that cannot escape an export folder."""
    stem = sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip().rstrip(". ")
    return stem or f"lump_{index}"
