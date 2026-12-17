"""Small 2D map thumbnails for the WAD lump list."""

from __future__ import annotations

import math
from typing import Optional, Tuple

from PIL import Image, ImageDraw, ImageFont

from ..core.config.things import thing_info
from ..core.maps.io_doom import read_doom_map
from ..core.maps.mapgroup import MapGroup
from ..core.maps.model import MapSet
from ..core.wad import WadFile
from ..errors import MapError

BACKGROUND = (28, 30, 38, 255)
BORDER = (70, 74, 88, 255)
ONE_SIDED = (200, 200, 200, 255)
TWO_SIDED = (80, 170, 100, 255)
TEXT = (225, 225, 230, 255)
THING_FALLBACK = (255, 176, 64, 255)


def render_map_preview(
    wad: WadFile,
    group: MapGroup,
    max_size: Tuple[int, int] = (380, 260),
) -> Image.Image:
    width, height = max_size
    image = Image.new("RGBA", (width, height), BACKGROUND)
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default()

    if group.format != "doom":
        draw.rectangle((0, 0, width - 1, height - 1), outline=BORDER)
        draw.text((10, 10), f"{group.marker_name} ({group.format})", fill=TEXT, font=font)
        draw.text(
            (10, 28),
            "Preview is available for Doom binary maps.",
            fill=(170, 170, 180, 255),
            font=font,
        )
        return image

    try:
        mapset = read_doom_map(wad, group)
    except MapError as exc:
        draw.rectangle((0, 0, width - 1, height - 1), outline=BORDER)
        draw.text((10, 10), f"{group.marker_name}", fill=TEXT, font=font)
        draw.text((10, 28), f"Could not load map: {exc}", fill=(220, 100, 100, 255), font=font)
        return image

    min_x, min_y, max_x, max_y = mapset.bounds()
    if not mapset.vertices:
        draw.rectangle((0, 0, width - 1, height - 1), outline=BORDER)
        draw.text((10, 10), f"{group.marker_name} (empty map)", fill=TEXT, font=font)
        return image

    margin = 18
    span_x = max(1, max_x - min_x)
    span_y = max(1, max_y - min_y)
    scale = min((width - margin * 2) / span_x, (height - margin * 2) / span_y)
    offset_x = margin + ((width - margin * 2) - span_x * scale) / 2
    offset_y = margin + ((height - margin * 2) - span_y * scale) / 2

    def screen(x: float, y: float) -> Tuple[float, float]:
        return (
            offset_x + (x - min_x) * scale,
            offset_y + (max_y - y) * scale,
        )

    for sector in mapset.sectors:
        shade = 28 + int(max(0, min(255, sector.light)) / 255 * 28)
        fill = (shade, shade, min(255, shade + 10), 255)
        for polygon in mapset.sector_polygons(sector):
            if len(polygon) >= 3:
                draw.polygon([screen(x, y) for x, y in polygon], fill=fill)

    for line in mapset.linedefs:
        points = [screen(line.v1.x, line.v1.y), screen(line.v2.x, line.v2.y)]
        color = TWO_SIDED if line.back is not None else ONE_SIDED
        draw.line(points, fill=color, width=1)

    for thing in mapset.things:
        x, y = screen(thing.x, thing.y)
        info = thing_info(thing.type)
        color = info.color or THING_FALLBACK
        radius = 3 if thing.type < 100 else 2
        draw.ellipse(
            (x - radius, y - radius, x + radius, y + radius),
            fill=(color[0], color[1], color[2], 255),
            outline=(20, 20, 20, 255),
        )

    draw.rectangle((0, 0, width - 1, height - 1), outline=BORDER)
    label = (
        f"{group.marker_name}  {len(mapset.vertices)}v "
        f"{len(mapset.linedefs)}l {len(mapset.sectors)}s {len(mapset.things)}t"
    )
    draw.rectangle((0, 0, width - 1, 17), fill=(18, 18, 24, 220))
    draw.text((6, 3), label, fill=TEXT, font=font)
    return image


def render_empty_preview(text: str, max_size: Tuple[int, int] = (380, 90)) -> Image.Image:
    width, height = max_size
    image = Image.new("RGBA", (width, height), BACKGROUND)
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default()
    draw.rectangle((0, 0, width - 1, height - 1), outline=BORDER)
    draw.text((8, 8), text, fill=(170, 170, 180, 255), font=font)
    return image
