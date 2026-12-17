"""Import palette data from the formats SLADE's palette editor accepts.

Supported inputs:

- raw .pal / .lmp data (three bytes per colour, up to 256 colours)
- JASC-PAL text palettes
- GIMP .gpl palettes
- plain CSV-style RGB triplets
- palette grid images (square, divisible by 16, one cell per colour)

The functions always return exactly 256 RGB entries so the caller can put a
single palette into a PLAYPAL lump without changing the other palettes.
"""

from __future__ import annotations

import re
from io import BytesIO
from typing import List

from PIL import Image

from ..errors import GfxError
from .palette import RGB

_IMAGE_SIGNATURES = (
    b"\x89PNG\r\n\x1a\n",
    b"\xff\xd8\xff",
    b"GIF87a",
    b"GIF89a",
    b"BM",
    b"II*\x00",
    b"MM\x00*",
)

_INT_RE = re.compile(r"[-+]?\d+")


def _clamp(value: int) -> int:
    return max(0, min(255, int(value)))


def _empty_palette() -> List[RGB]:
    return [(0, 0, 0) for _ in range(256)]


def _looks_like_image(data: bytes) -> bool:
    if any(data.startswith(signature) for signature in _IMAGE_SIGNATURES):
        return True
    return data.startswith(b"RIFF") and data[8:12] == b"WEBP"


def _parse_jasc(text: str) -> List[RGB]:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if len(lines) < 3 or lines[0] != "JASC-PAL" or lines[1] != "0100":
        raise GfxError("Invalid JASC palette header")
    try:
        count = int(lines[2])
    except ValueError as exc:
        raise GfxError("Invalid JASC palette colour count") from exc
    if count <= 0 or count > 256:
        raise GfxError(f"Invalid JASC palette colour count {count}")
    colors = _empty_palette()
    entries = lines[3 : 3 + count]
    if len(entries) < count:
        raise GfxError("JASC palette data is truncated")
    for index, line in enumerate(entries):
        parts = line.split()
        if len(parts) < 3:
            raise GfxError(f"Invalid JASC palette row {index + 4}")
        try:
            colors[index] = tuple(_clamp(int(part)) for part in parts[:3])
        except ValueError as exc:
            raise GfxError(f"Invalid JASC palette row {index + 4}") from exc
    return colors


def _parse_gimp(text: str) -> List[RGB]:
    lines = [line.strip() for line in text.splitlines()]
    if not lines or lines[0] != "GIMP Palette":
        raise GfxError("Invalid GIMP palette header")
    colors = _empty_palette()
    index = 0
    for line in lines[1:]:
        if not line or line.startswith("#"):
            continue
        if line.startswith(("Name:", "Columns:")):
            continue
        parts = line.split()
        if len(parts) < 3:
            continue
        try:
            rgb = tuple(_clamp(int(part)) for part in parts[:3])
        except ValueError:
            continue
        if index >= 256:
            break
        colors[index] = rgb
        index += 1
    if index == 0:
        raise GfxError("GIMP palette contains no colours")
    return colors


def _parse_csv(text: str) -> List[RGB]:
    colors = _empty_palette()
    index = 0
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        values = [int(value) for value in _INT_RE.findall(line)]
        if len(values) < 3:
            continue
        if index >= 256:
            break
        colors[index] = (
            _clamp(values[0]),
            _clamp(values[1]),
            _clamp(values[2]),
        )
        index += 1
    if index == 0:
        raise GfxError("No RGB colour triples found in text palette")
    return colors


def _parse_raw(data: bytes) -> List[RGB]:
    if len(data) < 3:
        raise GfxError("Palette data is too small")
    colors = _empty_palette()
    count = min(256, len(data) // 3)
    for index in range(count):
        offset = index * 3
        colors[index] = (data[offset], data[offset + 1], data[offset + 2])
    return colors


def _parse_image(data: bytes) -> List[RGB]:
    try:
        image = Image.open(BytesIO(data))
        image.load()
    except Exception as exc:
        raise GfxError(f"Could not decode palette image: {exc}") from exc
    width, height = image.size
    if width != height or width == 0 or width % 16 != 0:
        raise GfxError(
            "Palette images must be square with a size divisible by 16"
        )
    rgba = image.convert("RGBA")
    cell = width // 16
    offset = 1 if cell > 3 else 0
    colors: List[RGB] = []
    pixels = rgba.load()
    for index in range(256):
        x = (index % 16) * cell + offset
        y = (index // 16) * cell + offset
        r, g, b, _alpha = pixels[x, y]
        colors.append((r, g, b))
    return colors


def load_palette_file(data: bytes) -> List[RGB]:
    """Parse one 256-colour palette from any supported palette file."""
    if not data:
        raise GfxError("Palette file is empty")
    if data.startswith(b"JASC-PAL"):
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise GfxError("JASC palette is not valid text") from exc
        return _parse_jasc(text)
    if data.startswith(b"GIMP Palette"):
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise GfxError("GIMP palette is not valid text") from exc
        return _parse_gimp(text)
    if _looks_like_image(data):
        return _parse_image(data)
    if b"\x00" not in data:
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            text = ""
        if text and _INT_RE.search(text):
            try:
                return _parse_csv(text)
            except GfxError:
                pass
    return _parse_raw(data)


def palette_to_jasc(colors: List[RGB]) -> str:
    lines = ["JASC-PAL", "0100", str(len(colors))]
    lines.extend(f"{r} {g} {b}" for r, g, b in colors)
    return "\n".join(lines) + "\n"


def palette_to_csv(colors: List[RGB]) -> str:
    return "".join(f"{r}, {g}, {b}\n" for r, g, b in colors)


def palette_to_gimp(colors: List[RGB], name: str = "fcDoomWadTools") -> str:
    lines = ["GIMP Palette", f"Name: {name}", "Columns: 16", "#"]
    lines.extend(f"{r:3d} {g:3d} {b:3d}" for r, g, b in colors)
    return "\n".join(lines) + "\n"


def palette_to_image_png(colors: List[RGB]) -> bytes:
    """Encode a 128x128 indexed palette image like SLADE's Export As image."""
    from io import BytesIO

    image = Image.new("P", (128, 128))
    flat: List[int] = []
    for index in range(256):
        r, g, b = colors[index] if index < len(colors) else (0, 0, 0)
        flat.extend((r, g, b))
    image.putpalette(flat)
    pix = image.load()
    for index in range(256):
        x0 = (index % 16) * 8
        y0 = (index // 16) * 8
        for y in range(8):
            for x in range(8):
                pix[x0 + x, y0 + y] = index
    output = BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


__all__ = [
    "load_palette_file",
    "palette_to_jasc",
    "palette_to_csv",
    "palette_to_gimp",
    "palette_to_image_png",
]
