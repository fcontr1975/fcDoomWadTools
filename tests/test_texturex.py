from __future__ import annotations

import pytest

from fcdoomwad.core.gfx.patch import decode_patch
from fcdoomwad.core.gfx.texturex import (
    PatchRef,
    PatchTable,
    TextureDef,
    build_texture_definitions,
    compose_texture,
    parse_texture_definitions,
    texture_defs_by_name,
)
from fcdoomwad.core.wad import WadFile
from fcdoomwad.errors import GfxError


def test_fixture_pnames_and_texture1(fixture_dir) -> None:
    wad = WadFile.load(fixture_dir / "minimal_pwad.wad")
    pnames = PatchTable.from_bytes(wad.lumps[wad.find_lump("PNAMES")].data)
    textures = parse_texture_definitions(wad.lumps[wad.find_lump("TEXTURE1")].data)
    assert pnames.names == ["PATCH1"]
    assert [texture.name for texture in textures] == ["TESTWALL"]
    assert textures[0].width == 16
    assert textures[0].height == 16


def test_definition_round_trip() -> None:
    textures = [
        TextureDef("WALL", 32, 64, [PatchRef(0, 0, 0), PatchRef(16, 0, 1)]),
    ]
    decoded = parse_texture_definitions(build_texture_definitions(textures))
    assert decoded == textures


def test_compose_texture_uses_patch_origins(fixture_dir) -> None:
    wad = WadFile.load(fixture_dir / "minimal_pwad.wad")
    texture = parse_texture_definitions(
        wad.lumps[wad.find_lump("TEXTURE1")].data
    )[0]
    patch = decode_patch(wad.lumps[wad.find_lump("PATCH1")].data)
    composed = compose_texture(texture, {0: patch})
    assert (composed.width, composed.height) == (16, 16)
    assert any(composed.mask)
    assert texture_defs_by_name([texture])["TESTWALL"] is texture


def test_bad_texture_header_rejected() -> None:
    with pytest.raises(GfxError):
        parse_texture_definitions(b"\xff\xff\xff\xff")
    with pytest.raises(GfxError):
        PatchTable.from_bytes(b"\x01\x00\x00\x00")
