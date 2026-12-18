"""Non-destructive filesystem helpers.

Project policy: never delete user data. Destructive operations are replaced by
moving items into a recoverable trash directory. If an item cannot be moved
safely, the operation fails and the original is left untouched.

Trash location (created on demand):

- ``$FCDOOMWAD_TRASH_DIR`` when set
- otherwise ``$XDG_DATA_HOME/fcDoomWadTools/trash``
- otherwise ``~/.local/share/fcDoomWadTools/trash``

For operations that must free a path on another filesystem (for example the
old directory of a directory archive), a hidden ``.fcdoomwad-trash`` directory
next to the item is used so an atomic rename remains possible.
"""

from __future__ import annotations

import errno
import os
import shutil
import tempfile
import time
from pathlib import Path
from typing import Optional


class SafeFSError(OSError):
    """A non-destructive filesystem operation could not be completed."""


def _trash_root() -> Path:
    override = os.environ.get("FCDOOMWAD_TRASH_DIR", "").strip()
    if override:
        return Path(override).expanduser()
    data_home = os.environ.get("XDG_DATA_HOME", "").strip()
    if data_home:
        base = Path(data_home).expanduser()
    else:
        try:
            base = Path.home() / ".local" / "share"
        except (OSError, RuntimeError):
            base = Path(tempfile.gettempdir()) / "fcDoomWadTools-data"
    return base / "fcDoomWadTools" / "trash"


def _sibling_trash_root(path: Path) -> Path:
    return path.parent / ".fcdoomwad-trash"


def _unique_destination(root: Path, name: str) -> Path:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    safe_name = name.strip().strip(".") or "item"
    candidate = root / f"{stamp}-{os.getpid()}-{safe_name}"
    counter = 1
    while candidate.exists() or candidate.is_symlink():
        candidate = root / f"{stamp}-{os.getpid()}-{counter}-{safe_name}"
        counter += 1
    return candidate


def _ensure_directory(path: Path) -> None:
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise SafeFSError(f"Could not create trash directory {path}: {exc}") from exc


def _copy_to(path: Path, destination: Path) -> None:
    try:
        if path.is_dir() and not path.is_symlink():
            shutil.copytree(path, destination, symlinks=True)
        else:
            shutil.copy2(path, destination, follow_symlinks=False)
    except OSError as exc:
        raise SafeFSError(
            f"Could not preserve {path} in trash {destination}: {exc}"
        ) from exc


def _move_without_delete(
    path: Path, root: Path, *, require_move: bool
) -> Optional[Path]:
    """Move *path* into *root*, falling back to a copy without deleting."""
    _ensure_directory(root)
    destination = _unique_destination(root, path.name)
    try:
        os.replace(path, destination)
        return destination
    except OSError as exc:
        if exc.errno != errno.EXDEV:
            raise SafeFSError(f"Could not move {path} to trash: {exc}") from exc
    if require_move:
        return None
    _copy_to(path, destination)
    return destination


def move_to_trash(path: str | Path, require_move: bool = False) -> Optional[Path]:
    """Move an item into recoverable trash.

    Returns the trash destination. If the item could not be moved and
    ``require_move`` is false, it is copied instead and the original is left in
    place (never deleted). With ``require_move`` true, a cross-filesystem move
    uses a sibling trash directory; failure raises SafeFSError.
    """
    source = Path(path)
    if not source.exists() and not source.is_symlink():
        return None
    absolute = source.absolute()
    cwd = Path.cwd().absolute()
    if absolute == cwd or cwd.is_relative_to(absolute):
        raise SafeFSError(
            f"Refusing to move the current working directory to trash: {source}"
        )
    try:
        destination = _move_without_delete(
            source, _trash_root(), require_move=require_move
        )
    except SafeFSError:
        if not require_move:
            raise
        destination = None
    if destination is not None:
        return destination
    try:
        sibling = _sibling_trash_root(source)
        _ensure_directory(sibling)
        destination = _unique_destination(sibling, source.name)
        os.replace(source, destination)
        return destination
    except OSError as exc:
        raise SafeFSError(
            f"Could not move {source} to trash without deleting it: {exc}"
        ) from exc


def copy_to_trash(path: str | Path) -> Optional[Path]:
    """Copy an item into trash, leaving the original in place."""
    source = Path(path)
    if not source.exists() and not source.is_symlink():
        return None
    try:
        root = _trash_root()
        _ensure_directory(root)
        destination = _unique_destination(root, source.name)
        _copy_to(source, destination)
        return destination
    except SafeFSError:
        root = _sibling_trash_root(source)
        _ensure_directory(root)
        destination = _unique_destination(root, source.name)
        _copy_to(source, destination)
        return destination


def trash_best_effort(path: str | Path) -> bool:
    """Try to move a temporary item to trash; never delete and never raise."""
    try:
        return move_to_trash(path, require_move=False) is not None
    except Exception:
        return False


def replace_file(
    temporary: str | Path, target: str | Path, *, preserve: bool = True
) -> None:
    """Atomically replace *target* after preserving its old contents.

    The old target is copied to trash before the atomic replace. If that copy
    fails, the replace is not attempted and the target remains unchanged.
    """
    source = Path(temporary)
    destination = Path(target)
    if preserve and (destination.exists() or destination.is_symlink()):
        copy_to_trash(destination)
    try:
        os.replace(source, destination)
    except OSError as exc:
        raise SafeFSError(
            f"Could not replace {destination}: {exc}"
        ) from exc


def copy_file_preserving(source: str | Path, destination: str | Path) -> None:
    """Copy a file, moving an existing destination out of the way first."""
    src = Path(source)
    dst = Path(destination)
    if dst.exists() or dst.is_symlink():
        move_to_trash(dst, require_move=False)
    try:
        shutil.copy2(src, dst)
    except OSError as exc:
        raise SafeFSError(f"Could not copy {src} to {dst}: {exc}") from exc


def write_bytes_preserving(path: str | Path, data: bytes) -> None:
    """Write bytes via a temporary file, preserving any existing target."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(
        prefix=target.name + ".", suffix=".tmp", dir=str(target.parent)
    )
    temp = Path(temp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        replace_file(temp, target)
    except Exception:
        trash_best_effort(temp)
        raise


def save_image_preserving(path: str | Path, image, image_format: str) -> None:
    """Save a Pillow image via a temporary file, preserving any existing file."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(
        prefix=target.name + ".", suffix=".tmp", dir=str(target.parent)
    )
    os.close(fd)
    temp = Path(temp_name)
    try:
        image.save(temp, format=image_format)
        replace_file(temp, target)
    except Exception:
        trash_best_effort(temp)
        raise


__all__ = [
    "SafeFSError",
    "move_to_trash",
    "copy_to_trash",
    "trash_best_effort",
    "replace_file",
    "copy_file_preserving",
    "write_bytes_preserving",
    "save_image_preserving",
]
