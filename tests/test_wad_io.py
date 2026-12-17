from __future__ import annotations

import shutil

import pytest

from fcdoomwad.core.wad import Lump, WadFile, decode_lump_name, encode_lump_name
from fcdoomwad.errors import WadBoundsError, WadFormatError


def test_fixture_loads_and_round_trips_byte_for_byte(fixture_dir) -> None:
    path = fixture_dir / "minimal_pwad.wad"
    wad = WadFile.load(path)
    assert wad.kind == "PWAD"
    assert len(wad) == 27
    assert wad.lumps[wad.find_lump("README")].name == "README"
    assert wad.to_bytes() == path.read_bytes()


def test_lump_name_helpers() -> None:
    assert decode_lump_name(b"MAP01\x00\x00\x00") == "MAP01"
    assert encode_lump_name("readme") == b"README\x00\x00"
    assert Lump.create("mixed", b"abc").upper_name == "MIXED"


def test_edit_undo_redo_and_dirty_tracking(fixture_dir) -> None:
    wad = WadFile.load(fixture_dir / "minimal_pwad.wad")
    assert not wad.is_modified
    index = wad.find_lump("README")
    wad.rename_lump(index, "READMEx")
    assert wad.is_modified
    assert wad.find_lump("READMEx") == index
    wad.undo.undo()
    assert wad.find_lump("README") == index
    assert not wad.is_modified
    wad.undo.redo()
    assert wad.find_lump("READMEx") == index
    wad.undo.mark_saved()
    assert not wad.is_modified


def test_insert_remove_move_and_revert(fixture_dir) -> None:
    wad = WadFile.load(fixture_dir / "minimal_pwad.wad")
    count = len(wad)
    wad.insert_lumps(3, [Lump.create("NEWLUMP", b"payload")])
    assert len(wad) == count + 1
    assert wad.lumps[3].name == "NEWLUMP"
    wad.move_lumps([3], len(wad))
    assert wad.find_lump("NEWLUMP") == count
    removed = wad.remove_lumps([count])
    assert removed[0].data == b"payload"
    assert len(wad) == count
    wad.undo.undo()
    assert len(wad) == count + 1
    wad.revert_lumps(range(len(wad)))
    assert len(wad) == count
    wad.undo.mark_saved()
    assert not wad.is_modified


def test_save_creates_backup_and_reloads(tmp_path, fixture_dir) -> None:
    target = tmp_path / "edited.wad"
    shutil.copy(fixture_dir / "minimal_pwad.wad", target)
    wad = WadFile.load(target)
    wad.rename_lump(wad.find_lump("README"), "README2")
    wad.save()
    assert (tmp_path / "edited.wad.bak").exists()
    reloaded = WadFile.load(target)
    assert reloaded.find_lump("README2") >= 0
    assert not reloaded.is_modified
    assert not list(tmp_path.glob("*.tmp"))


def test_malformed_fixtures_raise_wad_errors(fixture_dir) -> None:
    with pytest.raises(WadFormatError):
        WadFile.load(fixture_dir / "malformed_magic.wad")
    with pytest.raises(WadBoundsError):
        WadFile.load(fixture_dir / "malformed_truncated.wad")
    with pytest.raises(WadBoundsError):
        WadFile.load(fixture_dir / "malformed_bad_offset.wad")


def test_validate_reports_namespace_and_map_problems(fixture_dir) -> None:
    wad = WadFile.load(fixture_dir / "minimal_pwad.wad")
    assert wad.validate() == []
    wad.insert_lumps(0, [Lump.create("F_START")])
    warnings = wad.validate()
    assert any("namespace" in warning.lower() or "marker" in warning.lower() for warning in warnings)
