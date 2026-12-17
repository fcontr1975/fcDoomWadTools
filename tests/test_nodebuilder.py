from __future__ import annotations

import sys
from pathlib import Path

import pytest

from fcdoomwad.core.maps.nodebuilder import (
    NodeBuilder,
    default_command_template,
    find_node_builder,
)
from fcdoomwad.errors import MapError
from fcdoomwad.prefs import Preferences


def test_default_command_templates() -> None:
    assert default_command_template("/usr/bin/zdbsp") == [
        "{exe}", "-o", "{output}", "{input}",
    ]
    assert default_command_template("/usr/bin/zennode") == [
        "{exe}", "{input}", "-o", "{output}",
    ]


def test_command_substitution(tmp_path) -> None:
    builder = NodeBuilder(
        "/bin/true", command_template="{exe} -o {output} {input}"
    )
    command = builder._command(Path("in.wad"), Path("out.wad"))
    assert command == ["/bin/true", "-o", "out.wad", "in.wad"]


def test_unavailable_builder_raises(tmp_path) -> None:
    builder = NodeBuilder(tmp_path / "does-not-exist")
    assert not builder.available
    with pytest.raises(MapError):
        builder.build_node_lumps("MAP01", {})


def test_find_node_builder_from_preferences(tmp_path, monkeypatch) -> None:
    import fcdoomwad.core.maps.nodebuilder as nodebuilder

    monkeypatch.setattr(nodebuilder.shutil, "which", lambda _name: None)
    executable = tmp_path / "zdbsp"
    executable.write_text("#!/bin/sh\n", encoding="utf-8")
    prefs = Preferences(tmp_path / "options.cfg")
    assert find_node_builder(prefs) is None
    prefs.set("node_builder_path", str(executable))
    builder = find_node_builder(prefs)
    assert builder is not None
    assert builder.executable == str(executable)


def test_fake_builder_produces_node_lumps(tmp_path) -> None:
    script = tmp_path / "fake_builder.py"
    script.write_text(
        "import shutil, sys\n"
        "args = sys.argv[1:]\n"
        "output = args[args.index('-o') + 1]\n"
        "shutil.copyfile(args[-1], output)\n",
        encoding="utf-8",
    )
    builder = NodeBuilder(
        sys.executable,
        command_template=[sys.executable, str(script), "-o", "{output}", "{input}"],
    )
    result = builder.build_node_lumps(
        "MAP01",
        {"THINGS": b"", "LINEDEFS": b"", "SIDEDEFS": b"", "VERTEXES": b"", "SECTORS": b""},
        {"SEGS": b"", "SSECTORS": b"", "NODES": b"", "REJECT": b"", "BLOCKMAP": b""},
    )
    assert set(result.node_lumps) == {
        "SEGS", "SSECTORS", "NODES", "REJECT", "BLOCKMAP",
    }
