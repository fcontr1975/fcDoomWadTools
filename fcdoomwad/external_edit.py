"""Entry-specific temporary files for external editors."""

from __future__ import annotations

import os
import shlex
import subprocess
import tempfile
from pathlib import Path

from .safe_fs import trash_best_effort


class ExternalEditSession:
    def __init__(self, lump_name: str, data: bytes, suffix: str = ".lmp") -> None:
        safe_name = "".join(
            char if char.isalnum() or char in "._-" else "_"
            for char in lump_name
        ).strip("._") or "lump"
        self.directory = Path(
            tempfile.mkdtemp(prefix="fcdoomwad-external-")
        )
        self.path = self.directory / f"{safe_name}{suffix}"
        self.path.write_bytes(data)
        self.last_signature = self.signature()

    def signature(self) -> tuple[int, int] | None:
        try:
            stat = self.path.stat()
            return stat.st_mtime_ns, stat.st_size
        except OSError:
            return None

    def read_if_changed(self) -> tuple[bytes, bool]:
        signature = self.signature()
        if signature is None or signature == self.last_signature:
            return b"", False
        try:
            data = self.path.read_bytes()
        except OSError:
            return b"", False
        self.last_signature = signature
        return data, True

    def launch(self, command: str) -> subprocess.Popen:
        command = command.strip()
        if not command:
            raise ValueError("No external editor is configured")
        rendered = command.replace("{file}", str(self.path))
        executable = shlex.split(rendered)
        if not executable:
            raise ValueError("External editor command is empty")
        try:
            return subprocess.Popen(executable, cwd=self.path.parent)
        except OSError as exc:
            raise RuntimeError(f"Could not start external editor: {exc}") from exc

    def close(self) -> None:
        if self.directory is not None:
            trash_best_effort(self.directory)
            self.directory = None
