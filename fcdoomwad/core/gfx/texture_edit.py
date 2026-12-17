"""Create classic PNAMES/TEXTURE1 entries from imported patch lumps.

This mirrors SLADE's "Add to PNAMES" and "Create texture from patch" actions
for a Doom WAD. A bare Doom patch lump is not usable as a wall texture until
it is registered in PNAMES and given a TEXTURE1/TEXTURE2 definition; this
module performs that registration as one undoable WAD edit.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

from ...errors import GfxError
from ..wad import Lump, WadFile
from .patch import decode_patch
from .texturex import (
    PatchRef,
    PatchTable,
    TextureDef,
    build_texture_definitions,
    parse_texture_definitions,
)

TEXTURE_LUMP_NAMES = ("TEXTURE1", "TEXTURE2")


@dataclass
class TextureRegistrationResult:
    created_textures: List[str] = field(default_factory=list)
    added_patches: List[str] = field(default_factory=list)
    skipped: List[str] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)

    @property
    def changed(self) -> bool:
        return bool(self.created_textures or self.added_patches)


def _patch_size(wad: WadFile, name: str) -> Optional[Tuple[int, int]]:
    index = wad.find_lump(name)
    if index < 0:
        return None
    try:
        patch = decode_patch(wad.lumps[index].data)
    except GfxError:
        return None
    if patch.width <= 0 or patch.height <= 0:
        return None
    if patch.width > 0xFFFF or patch.height > 0xFFFF:
        return None
    return patch.width, patch.height


def _find_pnames(wad: WadFile) -> int:
    return wad.find_lump("PNAMES")


def _find_texture_lump(wad: WadFile) -> Tuple[int, str]:
    index = wad.find_lump("TEXTURE1")
    if index >= 0:
        return index, "TEXTURE1"
    index = wad.find_lump("TEXTURE2")
    if index >= 0:
        return index, "TEXTURE2"
    return -1, "TEXTURE1"


def _load_pnames(wad: WadFile, index: int) -> PatchTable:
    return PatchTable.from_bytes(wad.lumps[index].data)


def _insert_new_pnames(
    lumps: List[Lump], table: PatchTable
) -> Tuple[List[Lump], int]:
    data = table.to_bytes()
    if len(lumps) == 0:
        return [Lump.create("PNAMES", data)], 0
    texture_indices = [
        index
        for index, lump in enumerate(lumps)
        if lump.upper_name in TEXTURE_LUMP_NAMES
    ]
    position = texture_indices[0] if texture_indices else len(lumps)
    result = list(lumps)
    result.insert(position, Lump.create("PNAMES", data))
    return result, position


def _insert_new_texture_lump(
    lumps: List[Lump], data: bytes
) -> Tuple[List[Lump], int]:
    if len(lumps) == 0:
        return [Lump.create("TEXTURE1", data)], 0
    resource_indices = [
        index
        for index, lump in enumerate(lumps)
        if lump.upper_name in ("PNAMES",) + TEXTURE_LUMP_NAMES
    ]
    position = resource_indices[-1] + 1 if resource_indices else len(lumps)
    result = list(lumps)
    result.insert(position, Lump.create("TEXTURE1", data))
    return result, position


def add_patches_to_pnames(
    wad: WadFile, patch_names: Sequence[str]
) -> TextureRegistrationResult:
    """Register patch lumps in PNAMES, creating the lump when necessary."""
    result = TextureRegistrationResult()
    names: List[str] = []
    seen = set()
    for name in patch_names:
        upper = name.upper()
        if not upper or upper in seen:
            continue
        seen.add(upper)
        if _patch_size(wad, upper) is None:
            result.errors.append(f"{upper}: not a readable Doom patch")
            continue
        names.append(upper)
    if not names:
        return result

    pnames_index = _find_pnames(wad)
    if pnames_index >= 0:
        try:
            table = _load_pnames(wad, pnames_index)
        except GfxError as exc:
            result.errors.append(f"Existing PNAMES is invalid: {exc}")
            return result
    else:
        table = PatchTable([])

    for name in names:
        if table.index_of(name) >= 0:
            result.skipped.append(f"{name}: already in PNAMES")
            continue
        table.names.append(name)
        result.added_patches.append(name)

    if not result.added_patches:
        return result

    if pnames_index >= 0:
        before = list(wad.lumps)
        after = list(before)
        after[pnames_index] = before[pnames_index].with_data(table.to_bytes())
        wad.apply_lump_edit(after, "Add patches to PNAMES")
    else:
        after, new_index = _insert_new_pnames(list(wad.lumps), table)
        wad.apply_lump_edit(after, "Add patches to PNAMES")
        del new_index
    return result


def create_wall_textures(
    wad: WadFile, patch_names: Sequence[str]
) -> TextureRegistrationResult:
    """Create one-patch classic wall textures for the given patch lumps."""
    result = TextureRegistrationResult()
    texture_lump_index, texture_lump_name = _find_texture_lump(wad)
    existing_defs: List[TextureDef] = []
    if texture_lump_index >= 0:
        try:
            existing_defs = parse_texture_definitions(
                wad.lumps[texture_lump_index].data
            )
        except GfxError as exc:
            result.errors.append(f"Existing {texture_lump_name} is invalid: {exc}")
            return result

    existing_names: Dict[str, bool] = {
        definition.name.upper(): True for definition in existing_defs
    }

    candidates: List[Tuple[str, int, int]] = []
    seen = set()
    for name in patch_names:
        upper = name.upper()
        if not upper or upper in seen:
            continue
        seen.add(upper)
        if upper in existing_names:
            result.skipped.append(f"{upper}: texture already defined")
            continue
        size = _patch_size(wad, upper)
        if size is None:
            result.errors.append(f"{upper}: not a readable Doom patch")
            continue
        candidates.append((upper, size[0], size[1]))
    if not candidates:
        return result

    pnames_index = _find_pnames(wad)
    if pnames_index >= 0:
        try:
            table = _load_pnames(wad, pnames_index)
        except GfxError as exc:
            result.errors.append(f"Existing PNAMES is invalid: {exc}")
            return result
    else:
        table = PatchTable([])

    new_definitions: List[TextureDef] = []
    for name, width, height in candidates:
        patch_index = table.index_of(name)
        if patch_index < 0:
            patch_index = len(table.names)
            table.names.append(name)
            result.added_patches.append(name)
        new_definitions.append(
            TextureDef(
                name=name,
                width=width,
                height=height,
                patches=[PatchRef(0, 0, patch_index)],
            )
        )
        result.created_textures.append(name)

    if not new_definitions:
        return result

    all_definitions = list(existing_defs) + new_definitions
    texture_data = build_texture_definitions(all_definitions)

    lumps = list(wad.lumps)
    if texture_lump_index >= 0:
        lumps[texture_lump_index] = lumps[texture_lump_index].with_data(texture_data)
    else:
        lumps, new_index = _insert_new_texture_lump(lumps, texture_data)
        del new_index

    if pnames_index >= 0:
        # Re-find the PNAMES lump: inserting TEXTURE1 may have shifted it.
        current = next(
            (
                index
                for index, lump in enumerate(lumps)
                if lump.upper_name == "PNAMES"
            ),
            -1,
        )
        if current < 0:
            result.errors.append("PNAMES disappeared while creating textures")
            return result
        lumps[current] = lumps[current].with_data(table.to_bytes())
    else:
        lumps, new_index = _insert_new_pnames(lumps, table)
        del new_index

    wad.apply_lump_edit(lumps, "Create wall textures")
    return result


__all__ = [
    "TextureRegistrationResult",
    "add_patches_to_pnames",
    "create_wall_textures",
]
