"""TEXTURE1/TEXTURE2 and PNAMES parsing/building."""

from __future__ import annotations

import struct
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence

from ...errors import GfxError
from ..wad import decode_lump_name, encode_lump_name
from .patch import Patch


@dataclass
class PatchRef:
    origin_x: int
    origin_y: int
    patch_index: int
    stepdir: int = 0
    colormap: int = 0


@dataclass
class TextureDef:
    name: str
    width: int
    height: int
    patches: List[PatchRef] = field(default_factory=list)
    masked: int = 0
    column_dir: int = 0


@dataclass
class PatchTable:
    names: List[str]

    @classmethod
    def from_bytes(cls, data: bytes) -> "PatchTable":
        if len(data) < 4:
            raise GfxError("PNAMES is too small")
        count = struct.unpack_from("<i", data, 0)[0]
        if count < 0:
            raise GfxError("PNAMES has a negative patch count")
        expected = 4 + count * 8
        if expected > len(data):
            raise GfxError("PNAMES is truncated")
        names: List[str] = []
        for index in range(count):
            raw = data[4 + index * 8 : 12 + index * 8]
            names.append(decode_lump_name(raw))
        return cls(names)

    def to_bytes(self) -> bytes:
        result = bytearray(struct.pack("<i", len(self.names)))
        for name in self.names:
            result.extend(encode_lump_name(name))
        return bytes(result)

    def index_of(self, name: str) -> int:
        wanted = name.upper()
        for index, entry in enumerate(self.names):
            if entry.upper() == wanted:
                return index
        return -1


def parse_texture_definitions(data: bytes) -> List[TextureDef]:
    if len(data) < 4:
        raise GfxError("TEXTURE1/2 is too small")
    count = struct.unpack_from("<i", data, 0)[0]
    if count < 0:
        raise GfxError("TEXTURE1/2 has a negative texture count")
    table_end = 4 + count * 4
    if table_end > len(data):
        raise GfxError("TEXTURE1/2 offset table is truncated")
    textures: List[TextureDef] = []
    for texture_index in range(count):
        offset = struct.unpack_from("<i", data, 4 + texture_index * 4)[0]
        if offset < 0 or offset + 22 > len(data):
            raise GfxError(f"Texture {texture_index} header is out of bounds")
        raw_name, masked, width, height, column_dir, patch_count = struct.unpack_from(
            "<8sIHHIH", data, offset
        )
        patches_offset = offset + 22
        expected_end = patches_offset + patch_count * 10
        if expected_end > len(data):
            raise GfxError(f"Texture {texture_index} patch list is truncated")
        patches: List[PatchRef] = []
        for patch_position in range(patch_count):
            origin_x, origin_y, patch_index, stepdir, colormap = struct.unpack_from(
                "<hhHhh", data, patches_offset + patch_position * 10
            )
            patches.append(
                PatchRef(origin_x, origin_y, patch_index, stepdir, colormap)
            )
        textures.append(
            TextureDef(
                name=decode_lump_name(raw_name),
                width=width,
                height=height,
                patches=patches,
                masked=masked,
                column_dir=column_dir,
            )
        )
    return textures


def build_texture_definitions(textures: Sequence[TextureDef]) -> bytes:
    header_size = 4 + len(textures) * 4
    texture_blobs: List[bytes] = []
    for texture in textures:
        patches = b"".join(
            struct.pack(
                "<hhHhh",
                patch.origin_x,
                patch.origin_y,
                patch.patch_index,
                patch.stepdir,
                patch.colormap,
            )
            for patch in texture.patches
        )
        texture_blobs.append(
            struct.pack(
                "<8sIHHIH",
                encode_lump_name(texture.name),
                texture.masked,
                texture.width,
                texture.height,
                texture.column_dir,
                len(texture.patches),
            )
            + patches
        )
    offsets: List[int] = []
    position = header_size
    for blob in texture_blobs:
        offsets.append(position)
        position += len(blob)
    result = bytearray(struct.pack("<i", len(textures)))
    for offset in offsets:
        result.extend(struct.pack("<i", offset))
    for blob in texture_blobs:
        result.extend(blob)
    return bytes(result)


def compose_texture(
    texture: TextureDef,
    patch_lookup: Dict[int, Patch] | Sequence[Optional[Patch]],
) -> Patch:
    result = Patch(
        texture.width,
        texture.height,
        pixels=bytearray(texture.width * texture.height),
        mask=bytearray(texture.width * texture.height),
    )
    for patch_ref in texture.patches:
        try:
            if isinstance(patch_lookup, dict):
                patch = patch_lookup.get(patch_ref.patch_index)
            else:
                patch = (
                    patch_lookup[patch_ref.patch_index]
                    if 0 <= patch_ref.patch_index < len(patch_lookup)
                    else None
                )
        except (IndexError, KeyError):
            patch = None
        if patch is None:
            continue
        for source_y in range(patch.height):
            dest_y = patch_ref.origin_y + source_y
            if dest_y < 0 or dest_y >= texture.height:
                continue
            for source_x in range(patch.width):
                if not patch.mask[source_y * patch.width + source_x]:
                    continue
                dest_x = patch_ref.origin_x + source_x
                if dest_x < 0 or dest_x >= texture.width:
                    continue
                dest = dest_y * texture.width + dest_x
                source = source_y * patch.width + source_x
                result.pixels[dest] = patch.pixels[source]
                result.mask[dest] = 1
    return result


def texture_defs_by_name(textures: Iterable[TextureDef]) -> Dict[str, TextureDef]:
    return {texture.name.upper(): texture for texture in textures}
