from __future__ import annotations

import shutil

import pytest

from fcdoomwad.core.gfx.patch import decode_patch, encode_patch
from fcdoomwad.core.gfx.texture_edit import (
    add_patches_to_pnames,
    create_wall_textures,
)
from fcdoomwad.core.gfx.texturex import (
    PatchRef,
    PatchTable,
    TextureDef,
    build_texture_definitions,
    parse_texture_definitions,
)
from fcdoomwad.core.wad import Lump, WadFile


def _wad_with_patch(fixture_dir, tmp_path, names=("WT-01",)) -> WadFile:
    source = tmp_path / "textures.wad"
    shutil.copy(fixture_dir / "minimal_pwad.wad", source)
    wad = WadFile.load(source)
    patch = decode_patch((fixture_dir / "gfx_patch.lmp").read_bytes())
    for name in names:
        wad.insert_lumps(len(wad.lumps), [Lump.create(name, encode_patch(patch))])
    return wad


def test_create_wall_texture_registers_patch_and_texture(
    fixture_dir, tmp_path
) -> None:
    wad = _wad_with_patch(fixture_dir, tmp_path)
    result = create_wall_textures(wad, ["WT-01"])
    assert result.errors == []
    assert result.created_textures == ["WT-01"]
    assert "WT-01" in result.added_patches

    pnames_index = wad.find_lump("PNAMES")
    texture_index = wad.find_lump("TEXTURE1")
    assert pnames_index >= 0
    assert texture_index >= 0
    table = PatchTable.from_bytes(wad.lumps[pnames_index].data)
    assert table.names == ["PATCH1", "WT-01"]
    definitions = parse_texture_definitions(wad.lumps[texture_index].data)
    assert [definition.name for definition in definitions] == [
        "TESTWALL",
        "WT-01",
    ]
    definition = definitions[-1]
    assert (definition.width, definition.height) == (16, 16)
    assert definition.patches == [PatchRef(0, 0, 1)]


def test_create_wall_texture_preserves_existing_fields_and_definitions(
    fixture_dir, tmp_path
) -> None:
    wad = _wad_with_patch(fixture_dir, tmp_path)
    existing = TextureDef(
        name="EXISTING",
        width=64,
        height=64,
        patches=[PatchRef(0, 0, 0)],
        masked=2,
        column_dir=0x1234,
    )
    pnames_index = wad.find_lump("PNAMES")
    texture_index = wad.find_lump("TEXTURE1")
    wad.replace_lump_data(
        pnames_index,
        PatchTable(["EXISTING", "WT-01"]).to_bytes(),
        description="test setup",
    )
    wad.replace_lump_data(
        texture_index,
        build_texture_definitions([existing]),
        description="test setup",
    )
    result = create_wall_textures(wad, ["WT-01"])
    assert result.created_textures == ["WT-01"]
    assert result.added_patches == []

    # PNAMES already contained WT-01; only one entry must exist.
    table = PatchTable.from_bytes(wad.lumps[wad.find_lump("PNAMES")].data)
    assert table.names == ["EXISTING", "WT-01"]
    definitions = parse_texture_definitions(
        wad.lumps[wad.find_lump("TEXTURE1")].data
    )
    assert [definition.name for definition in definitions] == [
        "EXISTING",
        "WT-01",
    ]
    assert definitions[0].masked == 2
    assert definitions[0].column_dir == 0x1234
    assert definitions[0].patches == [PatchRef(0, 0, 0)]
    assert definitions[1].patches == [PatchRef(0, 0, 1)]


def test_create_wall_texture_is_one_undo_step(fixture_dir, tmp_path) -> None:
    wad = WadFile(kind="PWAD")
    patch = decode_patch((fixture_dir / "gfx_patch.lmp").read_bytes())
    wad.insert_lumps(0, [Lump.create("WT-01", encode_patch(patch))])
    before = list(wad.lumps)
    result = create_wall_textures(wad, ["WT-01"])
    assert result.changed
    assert len(wad.lumps) == len(before) + 2
    assert wad.undo.undo_description == "Create wall textures"
    wad.undo.undo()
    assert [id(lump) for lump in wad.lumps] == [id(lump) for lump in before]
    wad.undo.redo()
    assert wad.find_lump("PNAMES") >= 0
    assert wad.find_lump("TEXTURE1") >= 0


def test_create_wall_texture_skips_existing_and_reports_bad_input(
    fixture_dir, tmp_path
) -> None:
    wad = _wad_with_patch(fixture_dir, tmp_path, names=("WT-01", "BADPATCH"))
    bad_index = wad.find_lump("BADPATCH")
    wad.replace_lump_data(bad_index, b"not a patch", description="test")
    first = create_wall_textures(wad, ["WT-01"])
    assert first.changed
    second = create_wall_textures(wad, ["WT-01", "BADPATCH"])
    assert second.created_textures == []
    assert second.skipped == ["WT-01: texture already defined"]
    assert second.errors == ["BADPATCH: not a readable Doom patch"]


def test_add_patches_to_pnames_deduplicates(fixture_dir, tmp_path) -> None:
    wad = WadFile(kind="PWAD")
    patch = decode_patch((fixture_dir / "gfx_patch.lmp").read_bytes())
    wad.insert_lumps(0, [Lump.create("WT-01", encode_patch(patch))])
    result = add_patches_to_pnames(wad, ["WT-01", "WT-01"])
    assert result.added_patches == ["WT-01"]
    table = PatchTable.from_bytes(wad.lumps[wad.find_lump("PNAMES")].data)
    assert table.names == ["WT-01"]
    again = add_patches_to_pnames(wad, ["WT-01"])
    assert again.added_patches == []
    assert again.skipped == ["WT-01: already in PNAMES"]


def test_add_patches_to_pnames_requires_readable_patches(
    fixture_dir, tmp_path
) -> None:
    wad = WadFile(kind="PWAD")
    result = add_patches_to_pnames(wad, ["MISSING"])
    assert result.errors == ["MISSING: not a readable Doom patch"]
    assert wad.find_lump("PNAMES") < 0
    assert not wad.is_modified
