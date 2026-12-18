"""Doom IWAD/PWAD reading, writing and lump management."""

from __future__ import annotations

import os
import shutil
import struct
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, List, Optional, Sequence

from ..errors import WadBoundsError, WadError, WadFormatError
from ..safe_fs import (
    copy_file_preserving,
    replace_file,
    trash_best_effort,
)
from ..undo import ListSnapshotCommand, UndoStack

WAD_HEADER = struct.Struct("<4sii")
WAD_ENTRY = struct.Struct("<ii8s")
WAD_NAME_LEN = 8

IWAD = "IWAD"
PWAD = "PWAD"


def decode_lump_name(raw: bytes) -> str:
    raw = raw.split(b"\x00", 1)[0]
    return raw.decode("latin-1", errors="replace")


def encode_lump_name(name: str | bytes, uppercase: bool = True) -> bytes:
    if isinstance(name, bytes):
        raw = name.split(b"\x00", 1)[0]
    else:
        raw = name.encode("latin-1", errors="replace").split(b"\x00", 1)[0]
    raw = raw[:WAD_NAME_LEN]
    if uppercase:
        raw = raw.upper()
    return raw.ljust(WAD_NAME_LEN, b"\x00")


def normalized_name(name: str) -> str:
    return name.split("\x00", 1)[0][:WAD_NAME_LEN].upper()


def lump_name_from_filename(filename: str) -> str:
    """Derive a WAD lump name from a file name the way SLADE does.

    WAD entries have no extensions: the base name is taken at the first dot,
    truncated to eight characters and uppercased. ``^`` is SLADE's path
    separator escape and is replaced before the name is sanitized.
    """
    name = Path(filename).name
    name = name.replace("^", "\\")
    name = name.split(".", 1)[0]
    raw = name.encode("latin-1", errors="replace").split(b"\x00", 1)[0]
    return decode_lump_name(raw[:WAD_NAME_LEN].upper())


@dataclass
class Lump:
    """One WAD directory entry plus its payload bytes."""

    name: str
    data: bytes = b""
    raw_name: Optional[bytes] = None
    original_offset: Optional[int] = None
    original_size: Optional[int] = None
    baseline_data: Optional[bytes] = None
    baseline_raw_name: Optional[bytes] = None

    @property
    def size(self) -> int:
        return len(self.data)

    @property
    def upper_name(self) -> str:
        return self.name.upper()

    def raw_name_bytes(self) -> bytes:
        if self.raw_name is not None:
            return self.raw_name[:WAD_NAME_LEN].ljust(WAD_NAME_LEN, b"\x00")
        return encode_lump_name(self.name, uppercase=True)

    def clone(self) -> "Lump":
        return Lump(
            name=self.name,
            data=self.data,
            raw_name=self.raw_name,
            original_offset=self.original_offset,
            original_size=self.original_size,
            baseline_data=self.baseline_data,
            baseline_raw_name=self.baseline_raw_name,
        )

    @classmethod
    def create(cls, name: str, data: bytes = b"", uppercase: bool = True) -> "Lump":
        raw = encode_lump_name(name, uppercase=uppercase)
        return cls(name=decode_lump_name(raw), data=bytes(data), raw_name=None)

    def with_name(self, name: str) -> "Lump":
        raw = encode_lump_name(name, uppercase=True)
        return Lump(
            name=decode_lump_name(raw),
            data=self.data,
            raw_name=None,
            original_offset=self.original_offset,
            original_size=self.original_size,
            baseline_data=self.baseline_data,
            baseline_raw_name=self.baseline_raw_name,
        )

    def with_data(self, data: bytes, name: Optional[str] = None) -> "Lump":
        if name is None:
            return Lump(
                name=self.name,
                data=bytes(data),
                raw_name=self.raw_name,
                original_offset=self.original_offset,
                original_size=self.original_size,
                baseline_data=self.baseline_data,
                baseline_raw_name=self.baseline_raw_name,
            )
        raw = encode_lump_name(name, uppercase=True)
        return Lump(
            name=decode_lump_name(raw),
            data=bytes(data),
            raw_name=None,
            original_offset=self.original_offset,
            original_size=self.original_size,
            baseline_data=self.baseline_data,
            baseline_raw_name=self.baseline_raw_name,
        )


@dataclass
class WadFile:
    """A mutable Doom WAD.

    All edits go through the undo stack. Data payloads are immutable; edits
    replace Lump objects so list snapshots remain valid.
    """

    path: Optional[Path] = None
    kind: str = PWAD
    lumps: List[Lump] = field(default_factory=list)
    undo: UndoStack = field(default_factory=UndoStack)

    def __post_init__(self) -> None:
        if self.kind not in (IWAD, PWAD):
            raise WadError(f"Unsupported WAD type {self.kind!r}")
        if self.path is not None:
            self.path = Path(self.path)

    @property
    def is_iwad(self) -> bool:
        return self.kind == IWAD

    @property
    def is_modified(self) -> bool:
        return self.undo.is_modified

    @property
    def name(self) -> str:
        if self.path is not None:
            return self.path.name
        return "Untitled.wad"

    def __len__(self) -> int:
        return len(self.lumps)

    def __iter__(self):
        return iter(self.lumps)

    @classmethod
    def load(cls, path: str | Path, undo_limit: int = 500) -> "WadFile":
        path = Path(path)
        try:
            data = path.read_bytes()
        except OSError as exc:
            raise WadError(f"Could not read {path}: {exc}") from exc
        wad = cls.from_bytes(data, path=path, undo_limit=undo_limit)
        return wad

    @classmethod
    def from_bytes(
        cls,
        data: bytes,
        path: Optional[str | Path] = None,
        undo_limit: int = 500,
    ) -> "WadFile":
        if len(data) < WAD_HEADER.size:
            raise WadFormatError("File is too small to be a WAD")
        magic, numlumps, infotableofs = WAD_HEADER.unpack_from(data, 0)
        if magic == b"WAD2" or magic == b"WAD3":
            raise WadFormatError(
                "This is a Quake WAD (WAD2/WAD3), not a Doom IWAD/PWAD"
            )
        if magic not in (b"IWAD", b"PWAD"):
            raise WadFormatError(f"Unknown WAD magic {magic!r}")
        if numlumps < 0:
            raise WadFormatError(f"Negative lump count: {numlumps}")
        table_size = numlumps * WAD_ENTRY.size
        if infotableofs < 0 or infotableofs > len(data):
            raise WadBoundsError(
                f"Lump directory offset {infotableofs} is outside the file"
            )
        if infotableofs + table_size > len(data):
            raise WadBoundsError(
                f"Lump directory ({numlumps} entries at {infotableofs}) is truncated"
            )

        lumps: List[Lump] = []
        for index in range(numlumps):
            entry_offset = infotableofs + index * WAD_ENTRY.size
            filepos, size, raw_name = WAD_ENTRY.unpack_from(data, entry_offset)
            if filepos < 0 or size < 0:
                raise WadBoundsError(
                    f"Lump {index} has negative offset/size ({filepos}, {size})"
                )
            if filepos > len(data) or size > len(data) - filepos:
                raise WadBoundsError(
                    f"Lump {index} ({decode_lump_name(raw_name)!r}) "
                    f"at {filepos} size {size} is outside the file"
                )
            payload = data[filepos : filepos + size]
            lumps.append(
                Lump(
                    name=decode_lump_name(raw_name),
                    data=payload,
                    raw_name=raw_name,
                    original_offset=filepos,
                    original_size=size,
                    baseline_data=payload,
                    baseline_raw_name=raw_name,
                )
            )

        kind = IWAD if magic == b"IWAD" else PWAD
        wad = cls(path=Path(path) if path is not None else None, kind=kind, lumps=lumps)
        wad.undo = UndoStack(limit=undo_limit)
        wad.undo.mark_saved()
        return wad

    def to_bytes(self) -> bytes:
        total_data = sum(len(lump.data) for lump in self.lumps)
        directory_offset = 12 + total_data
        if directory_offset > 0x7FFFFFFF:
            raise WadError("WAD is too large for a 32-bit directory offset")

        payload = bytearray()
        entries = bytearray()
        offset = 12
        for lump in self.lumps:
            data = lump.data
            payload += data
            entries += WAD_ENTRY.pack(offset, len(data), lump.raw_name_bytes())
            offset += len(data)
        header = WAD_HEADER.pack(
            self.kind.encode("ascii"), len(self.lumps), directory_offset
        )
        return bytes(header + payload + entries)

    def save(
        self,
        path: Optional[str | Path] = None,
        create_backup: bool = True,
    ) -> Path:
        target = Path(path) if path is not None else self.path
        if target is None:
            raise WadError("No file path has been set for this WAD")
        if not target.parent.exists():
            raise WadError(f"Destination folder does not exist: {target.parent}")
        blob = self.to_bytes()
        existed = target.exists()
        backup_path = target.with_name(target.name + ".bak")
        if create_backup and existed:
            try:
                copy_file_preserving(target, backup_path)
            except OSError as exc:
                raise WadError(f"Could not create backup {backup_path}: {exc}") from exc

        fd = -1
        temp_name = ""
        try:
            fd, temp_name = tempfile.mkstemp(
                prefix=target.name + ".", suffix=".tmp", dir=str(target.parent)
            )
            with os.fdopen(fd, "wb") as handle:
                fd = -1
                handle.write(blob)
                handle.flush()
                os.fsync(handle.fileno())
            if existed:
                try:
                    shutil.copymode(target, temp_name)
                except OSError:
                    pass
            else:
                try:
                    os.chmod(temp_name, 0o644)
                except OSError:
                    pass
            replace_file(
                temp_name,
                target,
                preserve=not (create_backup and existed),
            )
            temp_name = ""
        except OSError as exc:
            raise WadError(f"Could not save {target}: {exc}") from exc
        finally:
            if fd >= 0:
                try:
                    os.close(fd)
                except OSError:
                    pass
            if temp_name:
                trash_best_effort(temp_name)

        self.path = target
        offset = 12
        for lump in self.lumps:
            lump.original_offset = offset
            lump.original_size = len(lump.data)
            lump.baseline_data = lump.data
            lump.baseline_raw_name = lump.raw_name_bytes()
            offset += len(lump.data)
        self.undo.mark_saved()
        return target

    # ------------------------------------------------------------------ editing

    def _apply_lumps(self, new_lumps: Sequence[Lump], description: str) -> None:
        before = list(self.lumps)
        after = list(new_lumps)
        if _same_identity(before, after):
            return
        self.undo.push(
            ListSnapshotCommand(
                owner=self,
                attribute="lumps",
                before=before,
                after=after,
                description=description,
            )
        )

    def apply_lump_edit(
        self, new_lumps: Sequence[Lump], description: str = "Edit lumps"
    ) -> None:
        """Replace the ordered lump list as one undoable transaction."""
        self._apply_lumps(list(new_lumps), description)

    def insert_lumps(
        self, index: int, lumps: Iterable[Lump], description: str = "Insert lumps"
    ) -> int:
        new_lumps = list(lumps)
        if not new_lumps:
            return max(0, min(index, len(self.lumps)))
        index = max(0, min(index, len(self.lumps)))
        after = list(self.lumps[:index]) + new_lumps + list(self.lumps[index:])
        self._apply_lumps(after, description)
        return index

    def remove_lumps(
        self, indices: Iterable[int], description: str = "Delete lumps"
    ) -> List[Lump]:
        unique = sorted(set(int(i) for i in indices))
        if not unique:
            return []
        for index in unique:
            if index < 0 or index >= len(self.lumps):
                raise IndexError(f"Lump index out of range: {index}")
        removed = [self.lumps[index] for index in unique]
        remove_set = set(unique)
        after = [lump for index, lump in enumerate(self.lumps) if index not in remove_set]
        self._apply_lumps(after, description)
        return removed

    def replace_range(
        self,
        start: int,
        count: int,
        new_lumps: Iterable[Lump],
        description: str = "Replace lumps",
    ) -> None:
        if start < 0 or count < 0 or start + count > len(self.lumps):
            raise IndexError("Lump range is out of bounds")
        replacement = list(new_lumps)
        after = (
            list(self.lumps[:start])
            + replacement
            + list(self.lumps[start + count :])
        )
        self._apply_lumps(after, description)

    def replace_lumps(
        self,
        indices: Iterable[int],
        replacements: Iterable[Lump],
        description: str = "Replace lumps",
    ) -> None:
        unique = sorted(set(int(i) for i in indices))
        replacement_list = list(replacements)
        if len(unique) != len(replacement_list):
            raise ValueError("Replacement count does not match index count")
        if not unique:
            return
        after = list(self.lumps)
        for index, lump in zip(unique, replacement_list):
            if index < 0 or index >= len(after):
                raise IndexError(f"Lump index out of range: {index}")
            after[index] = lump
        self._apply_lumps(after, description)

    def move_lumps(
        self,
        indices: Iterable[int],
        target_index: int,
        description: str = "Move lumps",
    ) -> None:
        """Move selected rows before target_index in original-list coordinates."""
        selected = sorted(set(int(i) for i in indices))
        if not selected:
            return
        for index in selected:
            if index < 0 or index >= len(self.lumps):
                raise IndexError(f"Lump index out of range: {index}")
        selected_set = set(selected)
        moved = [self.lumps[index] for index in selected]
        remaining = [
            lump for index, lump in enumerate(self.lumps) if index not in selected_set
        ]
        target_index = max(0, min(int(target_index), len(self.lumps)))
        insert_pos = sum(
            1 for index in range(target_index) if index not in selected_set
        )
        after = remaining[:insert_pos] + moved + remaining[insert_pos:]
        self._apply_lumps(after, description)

    def move_lumps_by(
        self,
        indices: Iterable[int],
        delta: int,
        description: str = "Move lumps",
    ) -> bool:
        selected = sorted(set(int(i) for i in indices))
        if not selected or not delta:
            return False
        for index in selected:
            if index < 0 or index >= len(self.lumps):
                raise IndexError(f"Lump index out of range: {index}")
        if delta < 0:
            target = max(0, selected[0] + delta)
        else:
            target = min(len(self.lumps), selected[-1] + 1 + delta)
        before_positions = tuple((lump.name, lump.data) for lump in self.lumps)
        self.move_lumps(selected, target, description)
        after_positions = tuple((lump.name, lump.data) for lump in self.lumps)
        return before_positions != after_positions

    def sort_lumps(
        self,
        indices: Iterable[int],
        description: str = "Sort lumps",
    ) -> bool:
        selected = sorted(set(int(i) for i in indices))
        if len(selected) < 2:
            return False
        if any(index < 0 or index >= len(self.lumps) for index in selected):
            raise IndexError("Lump index out of range")
        blocks = {}
        replacement = [self.lumps[index] for index in selected]
        replacement.sort(key=lambda lump: lump.upper_name)
        after = list(self.lumps)
        for index, lump in zip(selected, replacement):
            after[index] = lump
        before_names = tuple(lump.raw_name_bytes() for lump in self.lumps)
        self._apply_lumps(after, description)
        after_names = tuple(lump.raw_name_bytes() for lump in self.lumps)
        return before_names != after_names

    def revert_lumps(
        self,
        indices: Iterable[int],
        description: str = "Revert lumps",
    ) -> List[int]:
        selected = sorted(set(int(i) for i in indices))
        if not selected:
            return []
        for index in selected:
            if index < 0 or index >= len(self.lumps):
                raise IndexError(f"Lump index out of range: {index}")
        after = list(self.lumps)
        removed = []
        for index in reversed(selected):
            lump = after[index]
            if lump.baseline_data is None:
                removed.append(index)
                del after[index]
                continue
            raw_name = lump.baseline_raw_name or lump.raw_name_bytes()
            reverted = Lump(
                name=decode_lump_name(raw_name),
                data=lump.baseline_data,
                raw_name=raw_name,
                original_offset=lump.original_offset,
                original_size=len(lump.baseline_data),
                baseline_data=lump.baseline_data,
                baseline_raw_name=raw_name,
            )
            after[index] = reverted
        self._apply_lumps(after, description)
        return removed

    def rename_lump(
        self, index: int, new_name: str, description: str = "Rename lump"
    ) -> None:
        if index < 0 or index >= len(self.lumps):
            raise IndexError(f"Lump index out of range: {index}")
        new_lump = self.lumps[index].with_name(new_name)
        after = list(self.lumps)
        after[index] = new_lump
        self._apply_lumps(after, description)

    def replace_lump_data(
        self,
        index: int,
        data: bytes,
        name: Optional[str] = None,
        description: str = "Edit lump",
    ) -> None:
        if index < 0 or index >= len(self.lumps):
            raise IndexError(f"Lump index out of range: {index}")
        new_lump = self.lumps[index].with_data(data, name=name)
        after = list(self.lumps)
        after[index] = new_lump
        self._apply_lumps(after, description)

    def copy_lumps(self, indices: Iterable[int]) -> List[Lump]:
        return [self.lumps[int(index)].clone() for index in indices]

    def find_lump(self, name: str, start: int = 0) -> int:
        wanted = normalized_name(name)
        for index in range(start, len(self.lumps)):
            if self.lumps[index].upper_name == wanted:
                return index
        return -1

    def map_groups(self):
        from .maps.mapgroup import detect_map_groups

        return detect_map_groups(self.lumps)

    def validate(self) -> List[str]:
        warnings: List[str] = []
        from .namespaces import compute_namespaces, split_marker

        namespaces = compute_namespaces(self.lumps)
        stack = []
        for index, lump in enumerate(self.lumps):
            marker = split_marker(lump.name)
            if not marker:
                continue
            stem, kind = marker
            if kind == "start":
                stack.append((stem, index))
            else:
                if stack:
                    stack.pop()
                else:
                    warnings.append(
                        f"Lump {index} ({lump.name!r}) ends a namespace that was not started"
                    )
        for stem, index in stack:
            warnings.append(
                f"Namespace {stem}_START at lump {index} is never closed"
            )
        del namespaces

        groups = self.map_groups()
        seen = set()
        for group in groups:
            key = group.marker_name.upper()
            if key in seen:
                warnings.append(f"Duplicate map marker {group.marker_name!r}")
            seen.add(key)
            missing = group.required_missing
            if missing:
                warnings.append(
                    f"Map {group.marker_name!r} is missing required lumps: "
                    + ", ".join(missing)
                )
        return warnings


def _same_identity(left: Sequence[object], right: Sequence[object]) -> bool:
    return len(left) == len(right) and all(a is b for a, b in zip(left, right))
