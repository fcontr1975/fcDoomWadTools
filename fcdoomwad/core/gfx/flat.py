"""Raw Doom flat codec."""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from ...errors import GfxError
from ..palette import PaletteSet


@dataclass
class Flat:
    width: int
    height: int
    pixels: bytearray = field(default_factory=bytearray)

    def __post_init__(self) -> None:
        expected = self.width * self.height
        if len(self.pixels) != expected:
            self.pixels = bytearray(self.pixels[:expected]).ljust(expected, b"\x00")

    def to_rgba(self, palettes: PaletteSet, palette_index: int = 0) -> bytes:
        return palettes.to_rgba(self.pixels, None, palette_index)

    def to_rgb(self, palettes: PaletteSet, palette_index: int = 0) -> bytes:
        return palettes.to_rgb(self.pixels, palette_index)


def infer_flat_size(data: bytes) -> tuple[int, int]:
    size = len(data)
    if size <= 0:
        raise GfxError("Flat is empty")
    if size == 64 * 64:
        return 64, 64
    root = math.isqrt(size)
    if root * root == size:
        return root, root
    if size % 64 == 0:
        return 64, size // 64
    if size % 128 == 0:
        return 128, size // 128
    if size % 256 == 0:
        return 256, size // 256
    return size, 1


def decode_flat(data: bytes, width: int | None = None, height: int | None = None) -> Flat:
    if width is None or height is None:
        width, height = infer_flat_size(data)
    if width <= 0 or height <= 0 or width * height != len(data):
        raise GfxError(
            f"Flat size {len(data)} does not match {width}x{height} dimensions"
        )
    return Flat(width, height, bytearray(data))


def encode_flat(flat: Flat) -> bytes:
    if flat.width <= 0 or flat.height <= 0:
        raise GfxError("Cannot encode an empty flat")
    expected = flat.width * flat.height
    if len(flat.pixels) != expected:
        raise GfxError("Flat pixel buffer does not match its dimensions")
    return bytes(flat.pixels)
