from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from fcdoomwad.core.wad import WadFile
from fcdoomwad.launch import LaunchError, build_game_command
from fcdoomwad.prefs import Preferences


def test_requires_executable(tmp_path, fixture_dir) -> None:
    wad = WadFile.load(fixture_dir / "minimal_pwad.wad")
    with pytest.raises(LaunchError):
        build_game_command(Preferences(tmp_path / "options.cfg"), wad)


def test_command_has_iwad_resources_and_current_wad(tmp_path, fixture_dir) -> None:
    target = tmp_path / "mymod.wad"
    shutil.copy(fixture_dir / "minimal_pwad.wad", target)
    wad = WadFile.load(target)
    prefs = Preferences(tmp_path / "options.cfg")
    prefs.set("game_executable", "/games/gzdoom")
    prefs.set("game_arguments", "-skill 3")
    prefs.set("base_iwad", str(tmp_path / "doom2.wad"))
    prefs.set("resource_wads", [str(target), str(tmp_path / "extra.wad")])
    spec = build_game_command(prefs, wad)
    assert spec.command[0] == "/games/gzdoom"
    assert spec.command[1:3] == ["-skill", "3"]
    assert "-iwad" in spec.command
    assert str((tmp_path / "doom2.wad").resolve()) in spec.command
    files_index = spec.command.index("-file")
    files = spec.command[files_index + 1 :]
    assert files == [
        str((tmp_path / "extra.wad").resolve()),
        str(target.resolve()),
    ]


def test_invalid_arguments_raise(tmp_path, fixture_dir) -> None:
    wad = WadFile.load(fixture_dir / "minimal_pwad.wad")
    prefs = Preferences(tmp_path / "options.cfg")
    prefs.set("game_executable", "/games/gzdoom")
    prefs.set("game_arguments", '"unterminated')
    with pytest.raises(LaunchError):
        build_game_command(prefs, wad)
