"""Launching the configured Doom executable with the current WAD."""

from __future__ import annotations

import os
import shlex
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

from .core.wad import WadFile
from .errors import FCError
from .prefs import Preferences


class LaunchError(FCError):
    """The Doom game could not be launched."""


@dataclass
class GameCommand:
    command: List[str]
    cwd: Optional[str] = None


def _path_key(path: Path) -> str:
    return os.path.normcase(str(path.expanduser().resolve()))


def _split_arguments(arguments: str) -> List[str]:
    if os.name != "nt":
        return shlex.split(arguments)
    return [
        token[1:-1]
        if len(token) >= 2 and token[0] == token[-1] == '"'
        else token
        for token in shlex.split(arguments, posix=False)
    ]


def build_game_command(prefs: Preferences, wad: WadFile) -> GameCommand:
    executable = str(prefs.get("game_executable", "") or "").strip()
    if not executable:
        raise LaunchError(
            "Set the Doom game executable in File > Preferences first."
        )
    if wad.path is None:
        raise LaunchError("Save this WAD to disk before running it.")

    current = Path(wad.path)
    base_iwad_text = str(prefs.get("base_iwad", "") or "").strip()
    base_iwad = Path(base_iwad_text) if base_iwad_text else None
    iwad = current if wad.is_iwad else base_iwad

    command = [executable]
    arguments = str(prefs.get("game_arguments", "") or "").strip()
    if arguments:
        try:
            command.extend(_split_arguments(arguments))
        except ValueError as exc:
            raise LaunchError(
                f"Invalid command line arguments: {exc}"
            ) from exc
    if iwad is not None:
        command.extend(("-iwad", str(iwad.expanduser().resolve())))

    files: List[str] = []
    seen = {_path_key(current)}
    if iwad is not None:
        seen.add(_path_key(iwad))
    for entry in prefs.get("resource_wads", []):
        if not entry:
            continue
        resource = Path(entry)
        key = _path_key(resource)
        if key in seen:
            continue
        seen.add(key)
        files.append(str(resource.expanduser().resolve()))
    if not wad.is_iwad:
        files.append(str(current.expanduser().resolve()))
    if files:
        command.extend(("-file", *files))

    cwd: Optional[str] = None
    executable_path = Path(executable).expanduser()
    if (
        executable_path.parent not in (Path(""), Path("."))
        and executable_path.parent.is_dir()
    ):
        cwd = str(executable_path.parent)
    return GameCommand(command=command, cwd=cwd)


def launch_game(prefs: Preferences, wad: WadFile) -> subprocess.Popen:
    spec = build_game_command(prefs, wad)
    kwargs = {}
    if os.name == "posix":
        kwargs["start_new_session"] = True
    try:
        return subprocess.Popen(spec.command, cwd=spec.cwd, **kwargs)
    except OSError as exc:
        raise LaunchError(f"Could not start the game: {exc}") from exc
