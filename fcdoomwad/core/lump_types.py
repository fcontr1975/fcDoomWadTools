"""Lump type definitions used by detection and the UI."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from ..core.namespaces import namespace_label


@dataclass(frozen=True)
class LumpType:
    id: str
    label: str
    category: str = "Data"
    viewer: str = "hex"


EMPTY = LumpType("empty", "Empty", "Data", "hex")
BINARY = LumpType("binary", "Binary", "Data", "hex")
TEXT = LumpType("text", "Text", "Text", "text")
PALETTE = LumpType("palette", "Palette", "Graphics", "palette")
COLORMAP = LumpType("colormap", "Colormap", "Graphics", "hex")
TEXTUREX = LumpType("texturex", "Texture Definitions", "Graphics", "hex")
PNAMES = LumpType("pnames", "Patch Names", "Graphics", "hex")
TEXTURES_TEXT = LumpType("textures_text", "TEXTURES Definition", "Graphics", "text")
PATCH = LumpType("patch", "Patch", "Graphics", "image")
FLAT = LumpType("flat", "Flat", "Graphics", "image")
SPRITE = LumpType("sprite", "Sprite", "Graphics", "image")
IMAGE_FILE = LumpType("image_file", "Image", "Graphics", "image")
AUDIO = LumpType("audio", "Audio", "Audio", "hex")
MAP_MARKER = LumpType("map_marker", "Map", "Maps", "map")
MAP_ELEMENT = LumpType("map_element", "Map Data", "Maps", "map")
DEMO = LumpType("demo", "Demo", "Data", "hex")
ENDOOM = LumpType("endoom", "ENDOOM", "Data", "hex")


@dataclass
class DetectionResult:
    lump_type: LumpType
    namespace: Optional[str] = None
    details: str = ""
    confidence: float = 1.0

    @property
    def viewer(self) -> str:
        return self.lump_type.viewer

    @property
    def type_label(self) -> str:
        return self.lump_type.label

    @property
    def namespace_label(self) -> str:
        return namespace_label(self.namespace)

    @property
    def category(self) -> str:
        return self.lump_type.category
