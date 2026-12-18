"""External node builder integration (ZDBSP/ZenNode style)."""

from __future__ import annotations

import shlex
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence

from ...errors import MapError
from ...safe_fs import trash_best_effort
from ..wad import Lump, WadFile

NODE_LUMP_NAMES = (
    "SEGS",
    "SSECTORS",
    "NODES",
    "REJECT",
    "BLOCKMAP",
    "GL_VERT",
    "GL_SEGS",
    "GL_SSECT",
    "GL_NODES",
    "GL_PVS",
)


def default_command_template(executable: str) -> List[str]:
    name = Path(executable).name.lower()
    if "zennode" in name:
        return ["{exe}", "{input}", "-o", "{output}"]
    return ["{exe}", "-o", "{output}", "{input}"]


@dataclass
class NodeBuildResult:
    node_lumps: Dict[str, bytes]
    command: List[str]
    stdout: str = ""
    stderr: str = ""


class NodeBuilder:
    def __init__(
        self,
        executable: str | Path,
        command_template: Optional[str | Sequence[str]] = None,
        timeout: int = 60,
    ) -> None:
        self.executable = str(executable)
        if command_template is None:
            self.command_template = default_command_template(self.executable)
        elif isinstance(command_template, str):
            self.command_template = shlex.split(command_template)
        else:
            self.command_template = list(command_template)
        self.timeout = timeout

    @property
    def available(self) -> bool:
        return Path(self.executable).is_file()

    def _command(self, input_path: Path, output_path: Path) -> List[str]:
        return [
            part.format(
                exe=self.executable,
                input=str(input_path),
                output=str(output_path),
            )
            for part in self.command_template
        ]

    def build_node_lumps(
        self,
        marker_name: str,
        element_lumps: Dict[str, bytes],
        existing_node_lumps: Optional[Dict[str, bytes]] = None,
    ) -> NodeBuildResult:
        if not self.available:
            raise MapError(f"Node builder executable not found: {self.executable}")
        temp_dir = Path(tempfile.mkdtemp(prefix="fcdoomwad-nodes-"))
        try:
            input_path = temp_dir / "input.wad"
            output_path = temp_dir / "output.wad"
            lumps: List[Lump] = [Lump.create(marker_name)]
            order = (
                "THINGS",
                "LINEDEFS",
                "SIDEDEFS",
                "VERTEXES",
                "SECTORS",
            )
            for name in order:
                data = element_lumps.get(name)
                if data is not None:
                    lumps.append(Lump.create(name, data))
            if existing_node_lumps:
                for name, data in existing_node_lumps.items():
                    if name.upper() in {lump.upper_name for lump in lumps}:
                        continue
                    lumps.append(Lump.create(name, data))
            input_wad = WadFile(kind="PWAD", lumps=lumps)
            input_wad.save(input_path, create_backup=False)
            command = self._command(input_path, output_path)
            try:
                completed = subprocess.run(
                    command,
                    cwd=str(temp_dir),
                    capture_output=True,
                    text=True,
                    timeout=self.timeout,
                )
            except (OSError, subprocess.TimeoutExpired) as exc:
                raise MapError(f"Could not run node builder: {exc}") from exc
            if completed.returncode != 0:
                message = (completed.stderr or completed.stdout or "").strip()
                raise MapError(
                    f"Node builder failed with exit code {completed.returncode}: "
                    + (message[-2000:] if message else "(no output)")
                )
            if not output_path.is_file():
                raise MapError(
                    "Node builder did not produce the expected output WAD"
                )
            output_wad = WadFile.load(output_path)
            groups = output_wad.map_groups()
            if not groups:
                raise MapError("Node builder output contains no map")
            group = groups[0]
            node_lumps: Dict[str, bytes] = {}
            for name in NODE_LUMP_NAMES:
                index = group.lump_index(name)
                if index is not None:
                    node_lumps[name] = output_wad.lumps[index].data
            if not node_lumps:
                raise MapError("Node builder produced no node lumps")
            return NodeBuildResult(
                node_lumps=node_lumps,
                command=command,
                stdout=completed.stdout,
                stderr=completed.stderr,
            )
        finally:
            trash_best_effort(temp_dir)


def find_node_builder(prefs) -> Optional[NodeBuilder]:
    template = (prefs.get("node_builder_command", "") or "").strip() or None
    explicit = (prefs.get("node_builder_path", "") or "").strip()
    if explicit:
        path = Path(explicit)
        if path.is_file():
            return NodeBuilder(path, template)
        return None
    for candidate in ("zdbsp", "zennode", "bsp", "nodebuilder"):
        found = shutil.which(candidate)
        if found:
            return NodeBuilder(found, template)
    return None
