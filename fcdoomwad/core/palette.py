"""Doom palette and colormap handling."""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Sequence, Tuple

from ..errors import GfxError

RGB = Tuple[int, int, int]
PLAYPAL_SIZE = 14 * 256 * 3
COLORMAP_SIZE = 34 * 256


def _build_fallback_palette() -> List[RGB]:
    """A deterministic fallback used when no PLAYPAL is available.

    It is deliberately simple: a grayscale ramp plus saturated colors, useful
    for shape recognition when editing a PWAD without a base IWAD.
    """
    colors: List[RGB] = []
    for i in range(224):
        v = (i * 255) // 223
        colors.append((v, v, v))
    interesting = [
        (255, 0, 0),
        (0, 255, 0),
        (0, 0, 255),
        (255, 255, 0),
        (255, 0, 255),
        (0, 255, 255),
        (255, 128, 0),
        (128, 0, 255),
        (0, 255, 128),
        (255, 255, 255),
        (128, 0, 0),
        (0, 128, 0),
        (0, 0, 128),
        (128, 128, 0),
        (128, 0, 128),
        (0, 128, 128),
        (64, 64, 64),
        (128, 128, 128),
        (192, 192, 192),
        (32, 32, 32),
        (255, 192, 128),
        (128, 192, 255),
        (192, 255, 128),
        (192, 128, 255),
        (255, 128, 192),
        (128, 255, 192),
        (80, 40, 20),
        (20, 80, 40),
        (40, 20, 80),
        (200, 160, 80),
        (80, 160, 200),
        (160, 200, 80),
        (255, 255, 255),
    ]
    for color in interesting[: 256 - len(colors)]:
        colors.append(color)
    return colors


FALLBACK_PALETTE: List[RGB] = _build_fallback_palette()


@dataclass
class PaletteSet:
    palettes: List[List[RGB]]

    @classmethod
    def from_playpal(cls, data: bytes) -> "PaletteSet":
        if not data or len(data) % 768 != 0:
            raise GfxError(
                f"PLAYPAL size {len(data)} is not a multiple of a 768-byte palette"
            )
        palettes: List[List[RGB]] = []
        for palette_index in range(len(data) // 768):
            base = palette_index * 768
            entries: List[RGB] = []
            for entry in range(256):
                offset = base + entry * 3
                entries.append(
                    (data[offset], data[offset + 1], data[offset + 2])
                )
            palettes.append(entries)
        return cls(palettes)

    @classmethod
    def fallback(cls) -> "PaletteSet":
        return cls([list(FALLBACK_PALETTE)])

    @property
    def base(self) -> List[RGB]:
        return self.palettes[0] if self.palettes else list(FALLBACK_PALETTE)

    def palette(self, index: int = 0) -> List[RGB]:
        if not self.palettes:
            return list(FALLBACK_PALETTE)
        return self.palettes[index % len(self.palettes)]

    def palette_count(self) -> int:
        return len(self.palettes)

    def to_playpal_bytes(self) -> bytes:
        data = bytearray()
        for palette in self.palettes:
            for entry in palette[:256]:
                data.extend(entry)
        return bytes(data)

    def to_rgba(
        self,
        indices: bytes | bytearray | Sequence[int],
        mask: bytes | bytearray | None = None,
        palette_index: int = 0,
    ) -> bytes:
        palette = self.palette(palette_index)
        out = bytearray(len(indices) * 4)
        for position, entry_index in enumerate(indices):
            if mask is not None and not mask[position]:
                # Fully transparent.
                continue
            r, g, b = palette[entry_index & 0xFF]
            offset = position * 4
            out[offset] = r
            out[offset + 1] = g
            out[offset + 2] = b
            out[offset + 3] = 255
        return bytes(out)

    def to_rgb(
        self,
        indices: bytes | bytearray | Sequence[int],
        palette_index: int = 0,
    ) -> bytes:
        palette = self.palette(palette_index)
        out = bytearray(len(indices) * 3)
        for position, entry_index in enumerate(indices):
            r, g, b = palette[entry_index & 0xFF]
            offset = position * 3
            out[offset] = r
            out[offset + 1] = g
            out[offset + 2] = b
        return bytes(out)

    def nearest_color(self, rgb: RGB, palette_index: int = 0) -> int:
        palette = self.palette(palette_index)
        r, g, b = rgb
        best_index = 0
        best_distance = 1 << 30
        for index, (pr, pg, pb) in enumerate(palette):
            dr = r - pr
            dg = g - pg
            db = b - pb
            distance = dr * dr * 3 + dg * dg * 6 + db * db
            if distance < best_distance:
                best_distance = distance
                best_index = index
        return best_index


@dataclass
class Colormap:
    maps: List[bytes]

    @classmethod
    def from_bytes(cls, data: bytes) -> "Colormap":
        if not data or len(data) % 256 != 0:
            raise GfxError(
                f"COLORMAP size {len(data)} is not a multiple of 256 bytes"
            )
        return cls([data[offset : offset + 256] for offset in range(0, len(data), 256)])

    def remap(self, indices: bytes, level: int = 0) -> bytes:
        if not self.maps:
            return bytes(indices)
        table = self.maps[level % len(self.maps)]
        return bytes(table[value] for value in indices)
