"""Doom picture (patch/sprite) format codec."""

from __future__ import annotations

import struct
from dataclasses import dataclass, field
from typing import List

from ...errors import GfxError
from ..palette import PaletteSet


@dataclass
class Patch:
    width: int
    height: int
    left_offset: int = 0
    top_offset: int = 0
    pixels: bytearray = field(default_factory=bytearray)
    mask: bytearray = field(default_factory=bytearray)

    def __post_init__(self) -> None:
        expected = self.width * self.height
        if len(self.pixels) != expected:
            self.pixels = bytearray(self.pixels[:expected]).ljust(expected, b"\x00")
        if not self.mask:
            self.mask = bytearray(b"\x01") * expected
        elif len(self.mask) != expected:
            self.mask = bytearray(self.mask[:expected]).ljust(expected, b"\x00")

    def get_pixel(self, x: int, y: int) -> tuple[int, bool]:
        if x < 0 or y < 0 or x >= self.width or y >= self.height:
            return 0, False
        position = y * self.width + x
        return self.pixels[position], bool(self.mask[position])

    def to_rgba(self, palettes: PaletteSet, palette_index: int = 0) -> bytes:
        return palettes.to_rgba(self.pixels, self.mask, palette_index)

    def to_rgb(self, palettes: PaletteSet, palette_index: int = 0) -> bytes:
        return palettes.to_rgb(self.pixels, palette_index)

    def trimmed(self) -> "Patch":
        min_x, min_y = self.width, self.height
        max_x, max_y = -1, -1
        for y in range(self.height):
            row = y * self.width
            for x in range(self.width):
                if self.mask[row + x]:
                    if x < min_x:
                        min_x = x
                    if x > max_x:
                        max_x = x
                    if y < min_y:
                        min_y = y
                    if y > max_y:
                        max_y = y
        if max_x < min_x or max_y < min_y:
            return Patch(1, 1, self.left_offset, self.top_offset)
        new_width = max_x - min_x + 1
        new_height = max_y - min_y + 1
        pixels = bytearray(new_width * new_height)
        mask = bytearray(new_width * new_height)
        for y in range(new_height):
            src = (min_y + y) * self.width + min_x
            dst = y * new_width
            pixels[dst : dst + new_width] = self.pixels[src : src + new_width]
            mask[dst : dst + new_width] = self.mask[src : src + new_width]
        return Patch(
            width=new_width,
            height=new_height,
            left_offset=self.left_offset + min_x,
            top_offset=self.top_offset + min_y,
            pixels=pixels,
            mask=mask,
        )


def decode_patch(data: bytes, strict: bool = True) -> Patch:
    if len(data) < 8:
        raise GfxError("Patch is too small for a header")
    width, height, left, top = struct.unpack_from("<HHhh", data, 0)
    if width <= 0 or height <= 0:
        raise GfxError(f"Invalid patch dimensions {width}x{height}")
    table_size = 8 + width * 4
    if table_size > len(data):
        raise GfxError("Patch column table is truncated")
    pixels = bytearray(width * height)
    mask = bytearray(width * height)
    for column in range(width):
        column_offset = struct.unpack_from("<I", data, 8 + column * 4)[0]
        if column_offset < table_size or column_offset >= len(data):
            if strict:
                raise GfxError(
                    f"Patch column {column} offset {column_offset} is invalid"
                )
            continue
        position = column_offset
        decoder_top = -1
        guard = 0
        while True:
            guard += 1
            if guard > height + 1024:
                raise GfxError(f"Patch column {column} has an invalid post chain")
            if position >= len(data):
                if strict:
                    raise GfxError(f"Patch column {column} runs past the data")
                break
            row = data[position]
            position += 1
            if row == 0xFF:
                break
            if position + 2 > len(data):
                if strict:
                    raise GfxError(f"Patch column {column} post header is truncated")
                break
            length = data[position]
            position += 1
            position += 1  # unused byte before pixels
            if position + length > len(data):
                if strict:
                    raise GfxError(f"Patch column {column} post pixels are truncated")
                break
            if row <= decoder_top:
                decoder_top += row
            else:
                decoder_top = row
            for offset in range(length):
                y = decoder_top + offset
                if 0 <= y < height:
                    index = y * width + column
                    mask[index] = 1
                    pixels[index] = data[position + offset]
            position += length
            if position >= len(data):
                if strict:
                    raise GfxError(f"Patch column {column} post trailer is truncated")
                break
            position += 1  # unused byte after pixels
    return Patch(width, height, left, top, pixels, mask)


def encode_patch(patch: Patch) -> bytes:
    if patch.width <= 0 or patch.height <= 0:
        raise GfxError("Cannot encode an empty patch")
    if patch.width > 0xFFFF or patch.height > 0xFFFF:
        raise GfxError("Patch dimensions exceed the format limits")

    columns: List[bytes] = []
    for x in range(patch.width):
        column = bytearray()
        decoder_top = -1
        y = 0
        while y < patch.height:
            if not patch.mask[y * patch.width + x]:
                y += 1
                continue
            run_start = y
            while y < patch.height and patch.mask[y * patch.width + x]:
                y += 1
            run_pixels = bytes(
                patch.pixels[run_start * patch.width + x : y * patch.width + x : patch.width]
            )
            if not run_pixels:
                continue

            chunk_offset = 0
            while chunk_offset < len(run_pixels):
                chunk_start = run_start + chunk_offset
                chunk = run_pixels[chunk_offset : chunk_offset + 255]
                chunk_offset += len(chunk)

                while True:
                    if chunk_start <= decoder_top:
                        row = chunk_start - decoder_top
                        if 0 <= row <= 254:
                            break
                    else:
                        difference = chunk_start - decoder_top
                        if chunk_start <= 254:
                            row = chunk_start
                            break
                        if difference <= decoder_top and difference <= 254:
                            row = difference
                            break
                    # Tall-patch support: advance the decoder's row with an
                    # empty post. Row byte 0xFF is the column terminator, so
                    # tall offsets are always expressed relative to a dummy.
                    column.extend((254, 0, 0, 0))
                    if 254 <= decoder_top:
                        decoder_top += 254
                    else:
                        decoder_top = 254

                if row < 0 or row > 254:
                    raise GfxError("Could not encode a patch post offset")

                if row <= decoder_top:
                    decoder_top += row
                else:
                    decoder_top = row
                if decoder_top < 0:
                    decoder_top = 0

                column.append(row)
                column.append(len(chunk))
                column.append(0)
                column.extend(chunk)
                column.append(0)
        column.append(0xFF)
        columns.append(bytes(column))

    header = struct.pack("<HHhh", patch.width, patch.height, patch.left_offset, patch.top_offset)
    data_offset = 8 + patch.width * 4
    offsets = []
    position = data_offset
    payload = bytearray()
    for column in columns:
        offsets.append(position)
        payload.extend(column)
        position += len(column)
    return header + struct.pack(f"<{patch.width}I", *offsets) + bytes(payload)
