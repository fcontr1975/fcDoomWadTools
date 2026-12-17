"""Thumbnail renderers for graphics lumps shown in the lump details pane."""

from __future__ import annotations

from typing import Tuple

from PIL import Image, ImageDraw, ImageFont

from ..core.palette import Colormap, PaletteSet

# VGA text-mode colors used by ENDOOM.
VGA_COLORS = (
    (0, 0, 0),
    (0, 0, 170),
    (0, 170, 0),
    (0, 170, 170),
    (170, 0, 0),
    (170, 0, 170),
    (170, 85, 0),
    (170, 170, 170),
    (85, 85, 85),
    (85, 85, 255),
    (85, 255, 85),
    (85, 255, 255),
    (255, 85, 85),
    (255, 85, 255),
    (255, 255, 85),
    (255, 255, 255),
)


def _fit(image: Image.Image, max_size: Tuple[int, int]) -> Image.Image:
    width, height = image.size
    max_width, max_height = max_size
    if width <= 0 or height <= 0:
        return image
    scale = min(max_width / width, max_height / height)
    if scale >= 1.0:
        return image
    return image.resize(
        (max(1, int(width * scale)), max(1, int(height * scale))),
        Image.Resampling.NEAREST,
    )


def render_palette_preview(
    data: bytes, max_size: Tuple[int, int] = (260, 180)
) -> Image.Image:
    palettes = PaletteSet.from_playpal(data)
    palette = palettes.palette(0)
    cell = 12
    image = Image.new("RGB", (16 * cell, 16 * cell), (24, 24, 24))
    draw = ImageDraw.Draw(image)
    for index, (r, g, b) in enumerate(palette[:256]):
        x = (index % 16) * cell
        y = (index // 16) * cell
        draw.rectangle((x, y, x + cell - 1, y + cell - 1), fill=(r, g, b))
    return _fit(image, max_size)


def render_colormap_preview(
    data: bytes, palettes: PaletteSet, max_size: Tuple[int, int] = (260, 180)
) -> Image.Image:
    colormap = Colormap.from_bytes(data)
    palette = palettes.palette(0)
    row_height = 4
    image = Image.new("RGB", (256, len(colormap.maps) * row_height))
    pixels = image.load()
    for row, table in enumerate(colormap.maps):
        for column, value in enumerate(table):
            color = palette[value & 0xFF]
            for offset in range(row_height):
                pixels[column, row * row_height + offset] = color
    return _fit(image, max_size)


def render_endoom_preview(data: bytes) -> Image.Image:
    image = Image.new("RGB", (80 * 8, 25 * 16), (0, 0, 0))
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default()
    for cell in range(80 * 25):
        offset = cell * 2
        char = data[offset] if offset < len(data) else 32
        attribute = data[offset + 1] if offset + 1 < len(data) else 0x07
        foreground = VGA_COLORS[attribute & 0x0F]
        background = VGA_COLORS[(attribute >> 4) & 0x07]
        x = (cell % 80) * 8
        y = (cell // 80) * 16
        draw.rectangle((x, y, x + 7, y + 15), fill=background)
        if 32 <= char < 127:
            draw.text((x, y + 3), chr(char), fill=foreground, font=font)
        elif char >= 127:
            text = bytes([char]).decode("cp437", errors="replace")
            draw.text((x, y + 3), text, fill=foreground, font=font)
    return image
