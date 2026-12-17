"""Tiny generic helpers shared by the core and UI."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Iterable, List, Sequence, TypeVar

T = TypeVar("T")


def clamp(value: T, low: T, high: T) -> T:
    return max(low, min(high, value))


def chunked(seq: Sequence[T], size: int) -> Iterable[Sequence[T]]:
    for start in range(0, len(seq), size):
        yield seq[start : start + size]


def unique_preserve_order(values: Iterable[T]) -> List[T]:
    seen = set()
    result: List[T] = []
    for value in values:
        if value not in seen:
            seen.add(value)
            result.append(value)
    return result


def ensure_unique_path(path: Path) -> Path:
    if not path.exists():
        return path
    stem, suffix = path.stem, path.suffix
    index = 1
    while True:
        candidate = path.with_name(f"{stem}-{index}{suffix}")
        if not candidate.exists():
            return candidate
        index += 1


def temporary_sibling(path: Path, suffix: str = ".tmp") -> Path:
    return path.with_name(path.name + suffix)


def is_probably_text(data: bytes, threshold: float = 0.90) -> bool:
    if not data:
        return False
    if b"\x00" in data:
        return False
    printable = 0
    for byte in data:
        if byte in (9, 10, 13) or 32 <= byte <= 126 or byte >= 128:
            printable += 1
    return (printable / len(data)) >= threshold


def format_size(size: int) -> str:
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KiB"
    return f"{size / (1024 * 1024):.2f} MiB"


def safe_relative_name(name: str) -> str:
    name = name.replace("\\", "/").strip("/")
    parts = [part for part in name.split("/") if part and part not in (".", "..")]
    return "/".join(parts)


def open_in_file_manager(path: Path) -> None:
    if os.name == "nt":
        os.startfile(str(path))  # type: ignore[attr-defined]
    elif os.name == "posix":
        import subprocess

        subprocess.Popen(["xdg-open", str(path)])
