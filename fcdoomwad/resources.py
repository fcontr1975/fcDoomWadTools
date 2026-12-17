"""Resource lookup across the current WAD and configured base resources."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from .core.gfx.flat import Flat, decode_flat, infer_flat_size
from .core.gfx.patch import Patch, decode_patch
from .core.gfx.texturex import (
    PatchTable,
    TextureDef,
    parse_texture_definitions,
)
from .core.config.things import thing_sprite_candidates
from .core.namespaces import compute_namespaces, split_marker
from .core.palette import Colormap, PaletteSet
from .core.wad import Lump, WadFile
from .errors import GfxError, WadError
from .prefs import Preferences


@dataclass
class ResolvedPatchRef:
    origin_x: int
    origin_y: int
    patch_name: Optional[str]


@dataclass
class TextureInfo:
    name: str
    width: int
    height: int
    patches: List[ResolvedPatchRef] = field(default_factory=list)


@dataclass
class TextureCatalog:
    textures: Dict[str, TextureInfo] = field(default_factory=dict)

    def names(self) -> List[str]:
        return sorted(self.textures)

    def get(self, name: str) -> Optional[TextureInfo]:
        return self.textures.get(name.upper())


def _resolve_textures(wad: WadFile) -> Dict[str, TextureInfo]:
    pnames_lump = wad.find_lump("PNAMES")
    if pnames_lump < 0:
        return {}
    try:
        patch_table = PatchTable.from_bytes(wad.lumps[pnames_lump].data)
    except GfxError:
        return {}
    definitions: List[TextureDef] = []
    for name in ("TEXTURE1", "TEXTURE2"):
        index = wad.find_lump(name)
        if index < 0:
            continue
        try:
            definitions.extend(parse_texture_definitions(wad.lumps[index].data))
        except GfxError:
            continue
    result: Dict[str, TextureInfo] = {}
    for definition in definitions:
        patches: List[ResolvedPatchRef] = []
        for patch_ref in definition.patches:
            patch_name: Optional[str] = None
            if 0 <= patch_ref.patch_index < len(patch_table.names):
                patch_name = patch_table.names[patch_ref.patch_index]
            patches.append(
                ResolvedPatchRef(patch_ref.origin_x, patch_ref.origin_y, patch_name)
            )
        result[definition.name.upper()] = TextureInfo(
            name=definition.name,
            width=definition.width,
            height=definition.height,
            patches=patches,
        )
    return result


class ResourceManager:
    def __init__(self, prefs: Preferences) -> None:
        self.prefs = prefs
        self._base_wads: List[WadFile] = []
        self._base_loaded = False
        self.base_errors: List[str] = []
        self._patch_cache: Dict[Tuple[int, str], Optional[Patch]] = {}
        self._flat_cache: Dict[Tuple[int, str], Optional[Flat]] = {}
        self._texture_cache: Dict[Tuple[int, str], Optional[Patch]] = {}
        self._sprite_cache: Dict[Tuple[int, str], Optional[Patch]] = {}
        self._catalog_cache: Dict[int, TextureCatalog] = {}
        self._palette_cache: Dict[bytes, PaletteSet] = {}
        self._colormap_cache: Dict[bytes, Colormap] = {}
        self._invalidate_listeners: List[
            Callable[[Optional[WadFile]], None]
        ] = []

    # ---------------------------------------------------------------- base data

    @property
    def base_wads(self) -> List[WadFile]:
        if not self._base_loaded:
            self.reload_base()
        return self._base_wads

    def reload_base(self) -> None:
        self._base_loaded = True
        self._base_wads = []
        self.base_errors = []
        paths: List[Path] = []
        base = self.prefs.get("base_iwad", "")
        if base:
            paths.append(Path(base))
        for entry in self.prefs.get("resource_wads", []):
            if entry:
                paths.append(Path(entry))
        for path in paths:
            if not path.is_file():
                self.base_errors.append(f"Resource not found: {path}")
                continue
            try:
                self._base_wads.append(WadFile.load(path))
            except (WadError, OSError) as exc:
                self.base_errors.append(f"Could not load {path}: {exc}")
        self.invalidate_all()

    def base_wad_paths(self) -> List[Path]:
        result: List[Path] = []
        base = self.prefs.get("base_iwad", "")
        if base:
            result.append(Path(base))
        result.extend(Path(entry) for entry in self.prefs.get("resource_wads", []))
        return result

    def _wads_for(self, wad: Optional[WadFile]) -> List[WadFile]:
        result: List[WadFile] = []
        base = self.base_wads
        result.extend(base)
        if wad is not None and not any(wad is entry for entry in result):
            result.append(wad)
        return result

    def find_lump(self, wad: Optional[WadFile], name: str) -> Optional[Lump]:
        if wad is not None:
            index = wad.find_lump(name)
            if index >= 0:
                return wad.lumps[index]
        for base in reversed(self.base_wads):
            index = base.find_lump(name)
            if index >= 0:
                return base.lumps[index]
        return None

    # ------------------------------------------------------------------ palette

    def palette_set(self, wad: Optional[WadFile] = None) -> PaletteSet:
        lump = self.find_lump(wad, "PLAYPAL")
        if lump is None:
            return PaletteSet.fallback()
        key = lump.data
        cached = self._palette_cache.get(key)
        if cached is not None:
            return cached
        try:
            palette = PaletteSet.from_playpal(lump.data)
        except GfxError:
            palette = PaletteSet.fallback()
        self._palette_cache[key] = palette
        return palette

    def colormap(self, wad: Optional[WadFile] = None) -> Optional[Colormap]:
        lump = self.find_lump(wad, "COLORMAP")
        if lump is None:
            return None
        cached = self._colormap_cache.get(lump.data)
        if cached is not None:
            return cached
        try:
            colormap = Colormap.from_bytes(lump.data)
        except GfxError:
            return None
        self._colormap_cache[lump.data] = colormap
        return colormap

    # ----------------------------------------------------------------- textures

    def texture_catalog(self, wad: Optional[WadFile]) -> TextureCatalog:
        if wad is None:
            return TextureCatalog()
        cached = self._catalog_cache.get(id(wad))
        if cached is not None:
            return cached
        merged: Dict[str, TextureInfo] = {}
        for source in self._wads_for(wad):
            merged.update(_resolve_textures(source))
        catalog = TextureCatalog(merged)
        self._catalog_cache[id(wad)] = catalog
        return catalog

    def texture_names(self, wad: Optional[WadFile]) -> List[str]:
        return self.texture_catalog(wad).names()

    def texture_info(self, wad: Optional[WadFile], name: str) -> Optional[TextureInfo]:
        return self.texture_catalog(wad).get(name)

    def patch_image(self, wad: Optional[WadFile], name: str) -> Optional[Patch]:
        if not name:
            return None
        key = (id(wad) if wad is not None else 0, name.upper())
        if key in self._patch_cache:
            return self._patch_cache[key]
        lump = self.find_lump(wad, name)
        patch: Optional[Patch] = None
        if lump is not None:
            try:
                patch = decode_patch(lump.data)
            except GfxError:
                patch = None
        self._patch_cache[key] = patch
        return patch

    def composite_texture(self, wad: Optional[WadFile], name: str) -> Optional[Patch]:
        if wad is None:
            return None
        key = (id(wad), name.upper())
        if key in self._texture_cache:
            return self._texture_cache[key]
        info = self.texture_info(wad, name)
        if info is None:
            self._texture_cache[key] = None
            return None
        result = Patch(
            info.width,
            info.height,
            pixels=bytearray(info.width * info.height),
            mask=bytearray(info.width * info.height),
        )
        for patch_ref in info.patches:
            if not patch_ref.patch_name:
                continue
            patch = self.patch_image(wad, patch_ref.patch_name)
            if patch is None:
                continue
            for source_y in range(patch.height):
                dest_y = patch_ref.origin_y + source_y
                if dest_y < 0 or dest_y >= result.height:
                    continue
                for source_x in range(patch.width):
                    source = source_y * patch.width + source_x
                    if not patch.mask[source]:
                        continue
                    dest_x = patch_ref.origin_x + source_x
                    if dest_x < 0 or dest_x >= result.width:
                        continue
                    dest = dest_y * result.width + dest_x
                    result.pixels[dest] = patch.pixels[source]
                    result.mask[dest] = 1
        self._texture_cache[key] = result
        return result

    def sprite_image(self, wad: Optional[WadFile], sprite_spec: str) -> Optional[Patch]:
        key = (id(wad) if wad is not None else 0, (sprite_spec or "").upper())
        if key in self._sprite_cache:
            return self._sprite_cache[key]
        patch: Optional[Patch] = None
        for candidate in thing_sprite_candidates(sprite_spec):
            lump = self.find_lump(wad, candidate)
            if lump is not None:
                try:
                    patch = decode_patch(lump.data)
                except GfxError:
                    patch = None
                if patch is not None:
                    break
        if patch is None and sprite_spec:
            base = sprite_spec[:4].upper()
            for source in self._wads_for(wad):
                for lump in source.lumps:
                    name = lump.upper_name
                    if len(name) >= 6 and name.startswith(base):
                        try:
                            patch = decode_patch(lump.data)
                        except GfxError:
                            patch = None
                        if patch is not None:
                            break
                if patch is not None:
                    break
        self._sprite_cache[key] = patch
        return patch

    def flat_image(self, wad: Optional[WadFile], name: str) -> Optional[Flat]:
        if not name:
            return None
        key = (id(wad) if wad is not None else 0, name.upper())
        if key in self._flat_cache:
            return self._flat_cache[key]
        lump = self.find_lump(wad, name)
        flat: Optional[Flat] = None
        if lump is not None:
            try:
                flat = decode_flat(lump.data, *infer_flat_size(lump.data))
            except GfxError:
                flat = None
        self._flat_cache[key] = flat
        return flat

    def _names_in_namespace(
        self, wad: Optional[WadFile], namespace: str
    ) -> List[str]:
        names: Dict[str, str] = {}
        for source in self._wads_for(wad):
            namespaces = compute_namespaces(source.lumps)
            for lump, effective in zip(source.lumps, namespaces):
                if effective != namespace:
                    continue
                if split_marker(lump.name):
                    continue
                names[lump.upper_name] = lump.name
        return sorted(names.values(), key=str.upper)

    def flat_names(self, wad: Optional[WadFile]) -> List[str]:
        return self._names_in_namespace(wad, "flats")

    def sprite_names(self, wad: Optional[WadFile]) -> List[str]:
        return self._names_in_namespace(wad, "sprites")

    def patch_names(self, wad: Optional[WadFile]) -> List[str]:
        return self._names_in_namespace(wad, "patches")

    # -------------------------------------------------------------------- cache

    def add_invalidate_listener(
        self, listener: Callable[[Optional[WadFile]], None]
    ) -> None:
        if listener not in self._invalidate_listeners:
            self._invalidate_listeners.append(listener)

    def _notify_invalidated(self, wad: Optional[WadFile]) -> None:
        for listener in list(self._invalidate_listeners):
            try:
                listener(wad)
            except Exception:
                pass

    def invalidate(self, wad: Optional[WadFile] = None) -> None:
        if wad is None:
            self.invalidate_all()
            return
        key = id(wad)
        for cache in (
            self._patch_cache,
            self._flat_cache,
            self._texture_cache,
            self._sprite_cache,
        ):
            for cache_key in [entry for entry in cache if entry[0] == key]:
                del cache[cache_key]
        self._catalog_cache.pop(key, None)
        self._notify_invalidated(wad)

    def invalidate_all(self) -> None:
        self._patch_cache.clear()
        self._flat_cache.clear()
        self._texture_cache.clear()
        self._sprite_cache.clear()
        self._catalog_cache.clear()
        self._palette_cache.clear()
        self._colormap_cache.clear()
        self._notify_invalidated(None)
