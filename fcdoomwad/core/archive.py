"""Minimal archive abstraction and ZIP/PK3 support."""

from __future__ import annotations

import os
import tempfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Iterable, Optional

from ..safe_fs import (
    move_to_trash,
    replace_file,
    trash_best_effort,
)
from ..undo import ListSnapshotCommand, UndoStack


@dataclass
class ArchiveEntry:
    path: str
    data: bytes = b""
    is_dir: bool = False
    metadata: dict = field(default_factory=dict)

    def clone(self) -> "ArchiveEntry":
        return ArchiveEntry(
            path=self.path,
            data=self.data,
            is_dir=self.is_dir,
            metadata=dict(self.metadata),
        )


class ArchiveError(Exception):
    pass


class ZipArchive:
    format = "zip"
    writable = True

    def __init__(
        self,
        path: Optional[Path] = None,
        entries: Optional[list[ArchiveEntry]] = None,
    ) -> None:
        self.path = Path(path) if path is not None else None
        self.entries = list(entries or [])
        self.undo = UndoStack()
        self.undo.mark_saved()

    @property
    def name(self) -> str:
        return self.path.name if self.path is not None else "Untitled.pk3"

    @property
    def is_modified(self) -> bool:
        return self.undo.is_modified

    @staticmethod
    def safe_path(raw: str) -> str:
        value = raw.replace("\\", "/").strip("/")
        if any(part == ".." for part in value.split("/")):
            raise ArchiveError("Archive entry path contains '..'")
        pure = PurePosixPath(value)
        parts = [
            part for part in pure.parts
            if part not in ("", ".", "..")
        ]
        if not parts:
            raise ArchiveError("Archive entry path is empty or unsafe")
        if any("\x00" in part for part in parts):
            raise ArchiveError("Archive entry path contains a NUL byte")
        return "/".join(parts)

    @classmethod
    def load(cls, path: str | Path) -> "ZipArchive":
        target = Path(path)
        try:
            with zipfile.ZipFile(target, "r") as zf:
                bad = zf.testzip()
                if bad is not None:
                    raise ArchiveError(f"Corrupt ZIP entry: {bad}")
                entries: list[ArchiveEntry] = []
                seen_paths: set[str] = set()
                for info in zf.infolist():
                    if info.flag_bits & 0x1:
                        raise ArchiveError(
                            f"Encrypted ZIP entries are unsupported: {info.filename}"
                        )
                    try:
                        safe = cls.safe_path(info.filename)
                    except ArchiveError as exc:
                        raise ArchiveError(
                            f"Unsafe ZIP entry {info.filename!r}: {exc}"
                        ) from exc
                    if safe in seen_paths:
                        raise ArchiveError(f"Duplicate ZIP entry path: {safe}")
                    if any(
                        existing.casefold() == safe.casefold()
                        for existing in seen_paths
                    ):
                        raise ArchiveError(f"Case-collision ZIP entry path: {safe}")
                    seen_paths.add(safe)
                    is_dir = info.is_dir() or info.filename.endswith("/")
                    if is_dir:
                        data = b""
                        safe = safe.rstrip("/") + "/"
                    else:
                        data = zf.read(info)
                    entries.append(
                        ArchiveEntry(
                            path=safe,
                            data=data,
                            is_dir=is_dir,
                            metadata={
                                "date_time": info.date_time,
                                "external_attr": info.external_attr,
                                "compress_type": info.compress_type,
                            },
                        )
                    )
        except zipfile.BadZipFile as exc:
            raise ArchiveError(f"Invalid ZIP archive: {exc}") from exc
        except OSError as exc:
            raise ArchiveError(f"Could not read ZIP archive: {exc}") from exc
        archive = cls(path=target, entries=entries)
        archive.undo.mark_saved()
        return archive

    def _apply(self, entries: list[ArchiveEntry], description: str) -> None:
        before = list(self.entries)
        after = list(entries)
        if before == after:
            return
        self.undo.push(
            ListSnapshotCommand(
                owner=self,
                attribute="entries",
                before=before,
                after=after,
                description=description,
            )
        )

    def insert(
        self,
        index: int,
        entries: Iterable[ArchiveEntry],
        description: str = "Insert archive entries",
    ) -> None:
        incoming = [entry.clone() for entry in entries]
        normalized: list[ArchiveEntry] = []
        existing = {entry.path for entry in self.entries}
        for entry in incoming:
            path = self.safe_path(entry.path)
            if entry.is_dir:
                path = path.rstrip("/") + "/"
            if path in existing:
                raise ArchiveError(f"Duplicate archive entry path: {path}")
            folded = path.casefold()
            if any(existing_path.casefold() == folded for existing_path in existing):
                raise ArchiveError(f"Case-collision archive entry path: {path}")
            existing.add(path)
            normalized.append(ArchiveEntry(path, entry.data, entry.is_dir, dict(entry.metadata)))
        index = max(0, min(int(index), len(self.entries)))
        self._apply(
            self.entries[:index] + normalized + self.entries[index:],
            description,
        )

    def remove(
        self,
        indices: Iterable[int],
        description: str = "Remove archive entries",
    ) -> None:
        selected = sorted(set(int(index) for index in indices))
        if any(index < 0 or index >= len(self.entries) for index in selected):
            raise IndexError("Archive entry index out of range")
        selected_set = set(selected)
        self._apply(
            [
                entry for index, entry in enumerate(self.entries)
                if index not in selected_set
            ],
            description,
        )

    def rename(
        self,
        index: int,
        path: str,
        description: str = "Rename archive entry",
    ) -> None:
        if index < 0 or index >= len(self.entries):
            raise IndexError("Archive entry index out of range")
        safe = self.safe_path(path)
        if any(
            entry.path == safe and entry_index != index
            for entry_index, entry in enumerate(self.entries)
        ):
            raise ArchiveError(f"Duplicate archive entry path: {safe}")
        if any(
            entry.path.casefold() == safe.casefold()
            and entry_index != index
            for entry_index, entry in enumerate(self.entries)
        ):
            raise ArchiveError(f"Case-collision archive entry path: {safe}")
        after = list(self.entries)
        after[index] = after[index].clone()
        after[index].path = safe
        self._apply(after, description)

    def replace_data(
        self,
        index: int,
        data: bytes,
        description: str = "Edit archive entry",
    ) -> None:
        if index < 0 or index >= len(self.entries):
            raise IndexError("Archive entry index out of range")
        after = list(self.entries)
        after[index] = after[index].clone()
        after[index].data = bytes(data)
        self._apply(after, description)

    def move(
        self,
        indices: Iterable[int],
        destination: int,
        description: str = "Move archive entries",
    ) -> None:
        selected = sorted(set(int(index) for index in indices))
        if not selected:
            return
        if any(index < 0 or index >= len(self.entries) for index in selected):
            raise IndexError("Archive entry index out of range")
        selected_set = set(selected)
        moved = [self.entries[index] for index in selected]
        remaining = [
            entry for index, entry in enumerate(self.entries)
            if index not in selected_set
        ]
        destination = max(0, min(int(destination), len(self.entries)))
        insert_pos = sum(
            1 for index in range(destination) if index not in selected_set
        )
        after = remaining[:insert_pos] + moved + remaining[insert_pos:]
        self._apply(after, description)

    def copy_entries(self, indices: Iterable[int]) -> list[ArchiveEntry]:
        selected = sorted(set(int(index) for index in indices))
        if any(index < 0 or index >= len(self.entries) for index in selected):
            raise IndexError("Archive entry index out of range")
        return [self.entries[index].clone() for index in selected]

    def save(self, path: Optional[str | Path] = None) -> Path:
        target = Path(path) if path is not None else self.path
        if target is None:
            raise ArchiveError("No archive path has been set")
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(
            prefix=target.name + ".", suffix=".tmp", dir=str(target.parent)
        )
        os.close(fd)
        temp = Path(temp_name)
        try:
            with zipfile.ZipFile(temp, "w", allowZip64=True) as zf:
                for entry in self.entries:
                    if entry.is_dir:
                        zf.writestr(entry.path.rstrip("/") + "/", b"")
                        continue
                    compress_type = entry.metadata.get(
                        "compress_type", zipfile.ZIP_DEFLATED
                    )
                    if compress_type not in (
                        zipfile.ZIP_STORED,
                        zipfile.ZIP_DEFLATED,
                        zipfile.ZIP_BZIP2,
                        zipfile.ZIP_LZMA,
                    ):
                        compress_type = zipfile.ZIP_DEFLATED
                    info = zipfile.ZipInfo(entry.path)
                    info.compress_type = compress_type
                    date_time = entry.metadata.get("date_time")
                    if (
                        isinstance(date_time, tuple)
                        and len(date_time) == 6
                        and 1980 <= date_time[0] <= 2107
                    ):
                        info.date_time = date_time
                    external_attr = entry.metadata.get("external_attr")
                    if isinstance(external_attr, int):
                        info.external_attr = external_attr
                    zf.writestr(info, entry.data)
            replace_file(temp, target)
        except (OSError, zipfile.BadZipFile, RuntimeError) as exc:
            trash_best_effort(temp)
            raise ArchiveError(f"Could not save ZIP archive: {exc}") from exc
        self.path = target
        self.undo.mark_saved()
        return target


class DirectoryArchive:
    format = "directory"
    writable = True

    def __init__(
        self,
        path: Optional[Path] = None,
        entries: Optional[list[ArchiveEntry]] = None,
    ) -> None:
        self.path = Path(path) if path is not None else None
        self.entries = list(entries or [])
        self.undo = UndoStack()
        self.undo.mark_saved()

    @property
    def name(self) -> str:
        return self.path.name if self.path is not None else "Untitled directory"

    @property
    def is_modified(self) -> bool:
        return self.undo.is_modified

    @classmethod
    def load(cls, path: str | Path) -> "DirectoryArchive":
        root = Path(path)
        if not root.is_dir():
            raise ArchiveError(f"Not a directory: {root}")
        entries: list[ArchiveEntry] = []
        seen: dict[str, Path] = {}
        for current in sorted(root.rglob("*"), key=lambda item: str(item)):
            relative = current.relative_to(root)
            if current.is_symlink():
                raise ArchiveError(
                    f"Symbolic links are unsupported in directory archives: {relative}"
                )
            safe = relative.as_posix()
            folded = safe.casefold()
            if folded in seen:
                raise ArchiveError(f"Case-collision directory entry: {safe}")
            seen[folded] = current
            if current.is_dir():
                entries.append(
                    ArchiveEntry(path=safe + "/", data=b"", is_dir=True)
                )
            elif current.is_file():
                try:
                    data = current.read_bytes()
                except OSError as exc:
                    raise ArchiveError(
                        f"Could not read directory entry {safe}: {exc}"
                    ) from exc
                entries.append(ArchiveEntry(path=safe, data=data))
        archive = cls(path=root, entries=entries)
        archive.undo.mark_saved()
        return archive

    def replace_data(
        self,
        index: int,
        data: bytes,
        description: str = "Edit directory entry",
    ) -> None:
        if index < 0 or index >= len(self.entries):
            raise IndexError("Directory entry index out of range")
        after = list(self.entries)
        after[index] = after[index].clone()
        after[index].data = bytes(data)
        self.undo.push(
            ListSnapshotCommand(
                owner=self,
                attribute="entries",
                before=list(self.entries),
                after=after,
                description=description,
            )
        )

    def save(self, path: Optional[str | Path] = None) -> Path:
        root = Path(path) if path is not None else self.path
        if root is None:
            raise ArchiveError("No directory path has been set")
        root = root.resolve()
        cwd = Path.cwd().resolve()
        protected = {Path(root.anchor).resolve()}
        try:
            protected.add(Path.home().resolve())
        except (OSError, RuntimeError):
            pass
        if root in protected:
            raise ArchiveError(
                f"Refusing to save a directory archive over {root}"
            )
        if root == cwd or cwd.is_relative_to(root):
            raise ArchiveError(
                "Refusing to save a directory archive over the current "
                "working directory"
            )
        if root.exists() and not root.is_dir():
            raise ArchiveError(f"Cannot replace non-directory: {root}")
        root.parent.mkdir(parents=True, exist_ok=True)
        staging: Optional[Path] = Path(
            tempfile.mkdtemp(prefix=root.name + ".", dir=str(root.parent))
        )
        old_in_trash: Optional[Path] = None
        try:
            for entry in self.entries:
                safe = ZipArchive.safe_path(entry.path)
                if entry.is_dir:
                    (staging / safe).mkdir(parents=True, exist_ok=True)
                    continue
                target = staging / safe
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(entry.data)

            if root.exists():
                old_in_trash = move_to_trash(root, require_move=True)
                if old_in_trash is None:
                    raise ArchiveError(
                        "Could not move the old directory to trash"
                    )
            if root.exists():
                raise ArchiveError(
                    "The target directory appeared while saving; it was left "
                    "untouched"
                )
            try:
                os.replace(staging, root)
            except OSError as exc:
                if old_in_trash is not None and not root.exists():
                    try:
                        os.replace(old_in_trash, root)
                        old_in_trash = None
                    except OSError:
                        raise ArchiveError(
                            "Could not install the new directory and the old "
                            f"content is preserved in trash at {old_in_trash}"
                        ) from exc
                raise ArchiveError(
                    f"Could not install the new directory: {exc}"
                ) from exc
            staging = None
        except (OSError, ArchiveError) as exc:
            if old_in_trash is not None and not root.exists():
                try:
                    os.replace(old_in_trash, root)
                    old_in_trash = None
                except OSError:
                    pass
            raise ArchiveError(
                f"Could not save directory archive: {exc}"
            ) from exc
        finally:
            if staging is not None:
                trash_best_effort(staging)

        self.path = root
        self.undo.mark_saved()
        return root
