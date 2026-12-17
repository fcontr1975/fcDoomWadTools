"""SLADE-parity asset image import and conversion.

This module turns source artwork (PNG and other common image files, Doom
patches and Doom flats) into the entry payloads a WAD can store:

- Doom patch/sprite (picture format, with offsets and transparency posts)
- Doom flat (raw indexed pixels, resized to the requested dimensions)
- PNG, either indexed with a tRNS colour or truecolour RGBA, with SLADE's
  ``grAb`` offset chunk
- PNG alpha map (grayscale plus SLADE's ``alPh`` chunk)

The conversion honours SLADE's transparency sources: the image alpha channel
with a threshold, a colour key, or fully opaque output. PNG ``grAb`` offsets
are read and written so sprite imports keep their position.
"""

from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple

from PIL import Image

from ...errors import GfxError
from ..palette import PaletteSet, RGB
from .flat import Flat, decode_flat
from .patch import Patch, decode_patch

PATCH = "patch"
FLAT = "flat"
PNG = "png"
PNG_TRUECOLOUR = "png_rgba"
PNG_ALPHA = "png_alpha"
RAW = "raw"

TRANSPARENCY_ALPHA = "alpha"
TRANSPARENCY_COLOUR = "colour"
TRANSPARENCY_NONE = "none"

DITHER_NEAREST = "nearest"
DITHER_FLOYD = "floyd"

TARGET_LABELS = {
    PATCH: "Doom patch / sprite",
    FLAT: "Doom flat",
    PNG: "PNG (indexed)",
    PNG_TRUECOLOUR: "PNG (truecolour)",
    PNG_ALPHA: "PNG (alpha map)",
}

TRANSPARENCY_LABELS = {
    TRANSPARENCY_ALPHA: "Alpha threshold",
    TRANSPARENCY_COLOUR: "Colour key",
    TRANSPARENCY_NONE: "None (opaque)",
}

_IMAGE_SIGNATURES = (
    (b"\x89PNG\r\n\x1a\n", "png", "PNG"),
    (b"\xff\xd8\xff", "jpeg", "JPEG"),
    (b"GIF87a", "gif", "GIF"),
    (b"GIF89a", "gif", "GIF"),
    (b"BM", "bmp", "BMP"),
    (b"II*\x00", "tiff", "TIFF"),
    (b"MM\x00*", "tiff", "TIFF"),
    (b"RIFF", "webp", "WebP"),
    (b"\x00\x00\x01\x00", "ico", "ICO"),
)

_VALID_FLAT_SIZES = (
    (2, 2),
    (10, 12),
    (16, 16),
    (32, 32),
    (32, 64),
    (48, 48),
    (64, 64),
    (64, 65),
    (64, 128),
    (80, 50),
    (128, 128),
    (160, 100),
    (256, 34),
    (256, 66),
    (256, 200),
    (256, 256),
    (320, 200),
    (512, 512),
    (560, 200),
    (640, 400),
    (1024, 1024),
    (2048, 2048),
    (4096, 4096),
)


def _looks_like_patch(data: bytes) -> bool:
    if len(data) < 12:
        return False
    try:
        width, height, _left, _top = struct.unpack_from("<HHhh", data, 0)
    except struct.error:
        return False
    if width <= 0 or height <= 0 or width > 4096 or height > 4096:
        return False
    table_end = 8 + width * 4
    if table_end > len(data):
        return False
    for column in range(width):
        offset = struct.unpack_from("<I", data, 8 + column * 4)[0]
        if offset < table_end or offset >= len(data):
            return False
    return True


def _flat_dimensions(data: bytes) -> Optional[Tuple[int, int]]:
    size = len(data)
    if size <= 0:
        return None
    for width, height in _VALID_FLAT_SIZES:
        if width * height == size:
            return width, height
    return None


def detect_source_kind(data: bytes) -> Optional[str]:
    """Return a coarse source kind for *data*, or None when unknown."""
    for signature, kind, _label in _IMAGE_SIGNATURES:
        if data.startswith(signature):
            if kind == "webp" and data[8:12] != b"WEBP":
                continue
            return kind
    if (
        len(data) >= 128
        and data[0] == 0x0A
        and data[1] in (0, 2, 3, 5)
        and data[2] == 1
        and data[3] == 8
    ):
        return "pcx"
    if _looks_like_patch(data):
        return PATCH
    if _flat_dimensions(data) is not None:
        return FLAT
    return None


def source_label(kind: Optional[str]) -> str:
    for _signature, image_kind, label in _IMAGE_SIGNATURES:
        if kind == image_kind:
            return label
    if kind == "pcx":
        return "PCX"
    if kind == PATCH:
        return "Doom patch"
    if kind == FLAT:
        return "Doom flat"
    if kind == "tga":
        return "TGA"
    return "Data"


def _png_chunks(data: bytes):
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        return
    offset = 8
    while offset + 8 <= len(data):
        length = struct.unpack_from(">I", data, offset)[0]
        name = data[offset + 4 : offset + 8]
        start = offset + 8
        end = start + length
        if end + 4 > len(data):
            return
        yield name, data[start:end], offset
        offset = end + 4
        if name == b"IEND":
            return


def read_png_info(data: bytes) -> Tuple[int, int, bool]:
    """Return (offset_x, offset_y, has_alPh) from PNG chunks."""
    offset_x = 0
    offset_y = 0
    has_alph = False
    for name, chunk, _position in _png_chunks(data):
        if name == b"grAb" and len(chunk) >= 8:
            offset_x, offset_y = struct.unpack_from(">ii", chunk, 0)
        elif name == b"alPh":
            has_alph = True
        elif name == b"IDAT":
            break
    return offset_x, offset_y, has_alph


def _insert_png_chunk(data: bytes, name: bytes, payload: bytes) -> bytes:
    """Insert an ancillary chunk directly after IHDR."""
    if not data.startswith(b"\x89PNG\r\n\x1a\n") or len(data) < 33:
        raise GfxError("Cannot add a chunk to invalid PNG data")
    chunk = (
        struct.pack(">I", len(payload))
        + name
        + payload
        + struct.pack(">I", zlib.crc32(name + payload) & 0xFFFFFFFF)
    )
    return data[:33] + chunk + data[33:]


def _remove_png_chunks(data: bytes, name: bytes) -> bytes:
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        return data
    output = bytearray(data[:8])
    offset = 8
    while offset + 8 <= len(data):
        length = struct.unpack_from(">I", data, offset)[0]
        end = offset + 12 + length
        if end > len(data):
            output.extend(data[offset:])
            break
        if data[offset + 4 : offset + 8] != name:
            output.extend(data[offset:end])
        offset = end
    return bytes(output)


def read_offsets(data: bytes) -> Optional[Tuple[int, int]]:
    """Return image offsets when the source format can store them."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        offset_x, offset_y, _has_alph = read_png_info(data)
        return offset_x, offset_y
    if _looks_like_patch(data):
        _width, _height, left, top = struct.unpack_from("<HHhh", data, 0)
        return left, top
    return None


def write_offsets(data: bytes, offsets: Tuple[int, int]) -> Optional[bytes]:
    """Store offsets in a patch or PNG payload; None for other formats."""
    offset_x, offset_y = int(offsets[0]), int(offsets[1])
    if _looks_like_patch(data):
        if len(data) < 8:
            return None
        result = bytearray(data)
        struct.pack_into("<hh", result, 4, offset_x, offset_y)
        return bytes(result)
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        result = _remove_png_chunks(data, b"grAb")
        if offset_x or offset_y:
            result = _insert_png_chunk(
                result, b"grAb", struct.pack(">ii", offset_x, offset_y)
            )
        return result
    return None


@dataclass
class GfxSource:
    """Decoded source artwork ready for conversion."""

    width: int
    height: int
    rgba: bytes
    offset_x: int = 0
    offset_y: int = 0
    kind: str = "image"
    format_name: str = "Image"
    source_mask: Optional[bytes] = None
    source_pixels: Optional[bytearray] = None
    source_palette: Optional[List[RGB]] = None

    def __post_init__(self) -> None:
        if self.width <= 0 or self.height <= 0:
            raise GfxError(f"Invalid image dimensions {self.width}x{self.height}")
        expected = self.width * self.height * 4
        if len(self.rgba) != expected:
            raise GfxError(
                f"Image buffer is {len(self.rgba)} bytes, expected {expected}"
            )

    @property
    def size(self) -> Tuple[int, int]:
        return self.width, self.height

    def to_image(self) -> Image.Image:
        return Image.frombytes("RGBA", (self.width, self.height), self.rgba)


def load_source_image(
    data: bytes,
    palettes: Optional[PaletteSet] = None,
    palette_index: int = 0,
    kind_hint: Optional[str] = None,
) -> GfxSource:
    """Decode any supported asset image into a :class:`GfxSource`."""
    kind = kind_hint or detect_source_kind(data)
    if kind == PATCH:
        patch = decode_patch(data)
        palettes = palettes or PaletteSet.fallback()
        rgba = patch.to_rgba(palettes, palette_index)
        return GfxSource(
            width=patch.width,
            height=patch.height,
            rgba=bytes(rgba),
            offset_x=patch.left_offset,
            offset_y=patch.top_offset,
            kind=PATCH,
            format_name="Doom patch",
            source_mask=bytes(patch.mask),
            source_pixels=bytearray(patch.pixels),
            source_palette=palettes.palette(palette_index),
        )
    if kind == FLAT:
        flat = decode_flat(data)
        palettes = palettes or PaletteSet.fallback()
        rgba = flat.to_rgba(palettes, palette_index)
        return GfxSource(
            width=flat.width,
            height=flat.height,
            rgba=bytes(rgba),
            kind=FLAT,
            format_name="Doom flat",
            source_pixels=bytearray(flat.pixels),
            source_palette=palettes.palette(palette_index),
        )

    try:
        image = Image.open(__import__("io").BytesIO(data))
        image.load()
    except Exception as exc:
        raise GfxError(f"Could not decode image: {exc}") from exc
    rgba = image.convert("RGBA").tobytes()
    offset_x = 0
    offset_y = 0
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        offset_x, offset_y, _has_alph = read_png_info(data)
    for _signature, image_kind, label in _IMAGE_SIGNATURES:
        if kind == image_kind:
            format_name = label
            break
    else:
        format_name = getattr(image, "format", None) or "Image"
    return GfxSource(
        width=image.width,
        height=image.height,
        rgba=rgba,
        offset_x=offset_x,
        offset_y=offset_y,
        kind=kind or "image",
        format_name=format_name,
    )


def _nearest_index(palette: Sequence[RGB], r: int, g: int, b: int) -> int:
    """Closest palette entry using SLADE's default squared-RGB distance."""
    best_index = 0
    best_distance = 1 << 30
    for index, (pr, pg, pb) in enumerate(palette):
        dr = r - pr
        dg = g - pg
        db = b - pb
        distance = dr * dr + dg * dg + db * db
        if distance < best_distance:
            best_distance = distance
            best_index = index
    return best_index


def _nearest_cached(palette: Sequence[RGB]):
    cache: dict = {}

    def nearest(r: int, g: int, b: int) -> int:
        key = (r, g, b)
        value = cache.get(key)
        if value is None:
            value = _nearest_index(palette, r, g, b)
            cache[key] = value
        return value

    return nearest


def _mask_from_rgba(
    rgba: bytes,
    width: int,
    height: int,
    transparency: str,
    alpha_threshold: int,
    colour_key: RGB,
) -> bytearray:
    mask = bytearray(width * height)
    if transparency == TRANSPARENCY_NONE:
        mask[:] = b"\x01" * (width * height)
        return mask
    key_r, key_g, key_b = colour_key
    for index in range(width * height):
        offset = index * 4
        if transparency == TRANSPARENCY_COLOUR:
            opaque = not (
                rgba[offset] == key_r
                and rgba[offset + 1] == key_g
                and rgba[offset + 2] == key_b
            )
        else:
            opaque = rgba[offset + 3] >= alpha_threshold
        if opaque:
            mask[index] = 1
    return mask


def quantize(
    source: GfxSource,
    palette: Sequence[RGB],
    *,
    transparency: str = TRANSPARENCY_ALPHA,
    alpha_threshold: int = 128,
    colour_key: RGB = (0, 255, 0),
    dither: str = DITHER_NEAREST,
    resize: Optional[Tuple[int, int]] = None,
) -> Tuple[bytearray, bytearray]:
    """Quantize a source image to indices and an opacity mask."""
    if not palette:
        raise GfxError("Cannot convert an image without a palette")
    image = source.to_image()
    if resize is not None:
        image = image.resize(resize, Image.Resampling.NEAREST)
    width, height = image.size
    rgba = image.tobytes()
    mask = _mask_from_rgba(
        rgba, width, height, transparency, alpha_threshold, colour_key
    )
    nearest = _nearest_cached(palette)
    pixels = bytearray(width * height)
    if dither == DITHER_FLOYD:
        working = [[float(rgba[index * 4 + channel]) for channel in range(3)] for index in range(width * height)]
        for y in range(height):
            for x in range(width):
                index = y * width + x
                if not mask[index]:
                    continue
                current = tuple(
                    max(0, min(255, int(round(c)))) for c in working[index]
                )
                palette_index = nearest(*current)
                pixels[index] = palette_index
                pr, pg, pb = palette[palette_index]
                error = [
                    working[index][0] - pr,
                    working[index][1] - pg,
                    working[index][2] - pb,
                ]
                for nx, ny, weight in (
                    (x + 1, y, 7 / 16),
                    (x - 1, y + 1, 3 / 16),
                    (x, y + 1, 5 / 16),
                    (x + 1, y + 1, 1 / 16),
                ):
                    if 0 <= nx < width and 0 <= ny < height:
                        target = ny * width + nx
                        if not mask[target]:
                            continue
                        for channel in range(3):
                            working[target][channel] += error[channel] * weight
    else:
        for index in range(width * height):
            if not mask[index]:
                continue
            offset = index * 4
            pixels[index] = nearest(
                rgba[offset], rgba[offset + 1], rgba[offset + 2]
            )
    return pixels, mask


def convert_source(
    source: GfxSource,
    target: str,
    palettes: Optional[PaletteSet] = None,
    *,
    palette_index: int = 0,
    transparency: str = TRANSPARENCY_ALPHA,
    alpha_threshold: int = 128,
    colour_key: RGB = (0, 255, 0),
    dither: str = DITHER_NEAREST,
    offsets: Optional[Tuple[int, int]] = None,
    flat_size: Tuple[int, int] = (64, 64),
    resize: Optional[Tuple[int, int]] = None,
    alpha_source: str = "alpha",
) -> bytes:
    """Convert *source* to the requested WAD asset target format."""
    palettes = palettes or PaletteSet.fallback()
    palette = palettes.palette(palette_index)
    offset_x, offset_y = source.offset_x, source.offset_y
    if offsets is not None:
        offset_x, offset_y = offsets

    if target == RAW:
        if source.source_pixels is not None:
            return bytes(source.source_pixels)
        return source.to_image().tobytes()

    if target == PATCH:
        pixels, mask = quantize(
            source,
            palette,
            transparency=transparency,
            alpha_threshold=alpha_threshold,
            colour_key=colour_key,
            dither=dither,
            resize=resize,
        )
        width, height = resize or source.size
        patch = Patch(
            width,
            height,
            int(offset_x),
            int(offset_y),
            pixels,
            mask,
        )
        from .patch import encode_patch

        return encode_patch(patch)

    if target == FLAT:
        pixels, _mask = quantize(
            source,
            palette,
            transparency=TRANSPARENCY_NONE,
            dither=dither,
            resize=flat_size,
        )
        from .flat import encode_flat

        return encode_flat(Flat(flat_size[0], flat_size[1], pixels))

    if target == PNG:
        pixels, mask = quantize(
            source,
            palette,
            transparency=transparency,
            alpha_threshold=alpha_threshold,
            colour_key=colour_key,
            dither=dither,
            resize=resize,
        )
        width, height = resize or source.size
        return encode_indexed_png(
            pixels,
            width,
            height,
            palette,
            mask,
            (int(offset_x), int(offset_y)),
        )

    if target == PNG_TRUECOLOUR:
        image = source.to_image()
        if resize is not None:
            image = image.resize(resize, Image.Resampling.NEAREST)
        image_data = _png_from_image(image)
        if offset_x or offset_y:
            image_data = _insert_png_chunk(
                image_data, b"grAb", struct.pack(">ii", int(offset_x), int(offset_y))
            )
        return image_data

    if target == PNG_ALPHA:
        mask = _alpha_values(
            source,
            transparency=transparency,
            alpha_threshold=alpha_threshold,
            colour_key=colour_key,
            alpha_source=alpha_source,
        )
        image = Image.frombytes("L", (source.width, source.height), bytes(mask))
        image_data = _png_from_image(image)
        image_data = _insert_png_chunk(image_data, b"alPh", b"")
        if offset_x or offset_y:
            image_data = _insert_png_chunk(
                image_data, b"grAb", struct.pack(">ii", int(offset_x), int(offset_y))
            )
        return image_data

    raise GfxError(f"Unknown graphic import target {target!r}")


def _alpha_values(
    source: GfxSource,
    *,
    transparency: str,
    alpha_threshold: int,
    colour_key: RGB,
    alpha_source: str,
) -> bytearray:
    rgba = source.rgba
    count = source.width * source.height
    values = bytearray(count)
    key_r, key_g, key_b = colour_key
    use_brightness = alpha_source == "brightness"
    for index in range(count):
        offset = index * 4
        r, g, b, a = (
            rgba[offset],
            rgba[offset + 1],
            rgba[offset + 2],
            rgba[offset + 3],
        )
        if transparency == TRANSPARENCY_NONE:
            values[index] = 255
        elif transparency == TRANSPARENCY_COLOUR:
            values[index] = (
                0 if (r == key_r and g == key_g and b == key_b) else 255
            )
        elif use_brightness:
            values[index] = max(r, g, b)
        else:
            values[index] = 255 if a >= alpha_threshold else 0
    return values


def _png_from_image(image: Image.Image) -> bytes:
    from io import BytesIO

    output = BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


def encode_indexed_png(
    pixels: Sequence[int],
    width: int,
    height: int,
    palette: Sequence[RGB],
    mask: Optional[Sequence[int]],
    offsets: Tuple[int, int] = (0, 0),
) -> bytes:
    """Encode an indexed PNG with a tRNS index for transparent pixels."""
    if width <= 0 or height <= 0:
        raise GfxError("Cannot encode an empty PNG")
    if len(pixels) != width * height:
        raise GfxError("Pixel buffer does not match the PNG dimensions")
    transparent_index: Optional[int] = None
    used = bytearray(256)
    for value in pixels:
        used[value & 0xFF] = 1
    if mask is not None and not all(mask):
        for index in range(256):
            if not used[index]:
                transparent_index = index
                break
    data = bytearray(width * height)
    for index, value in enumerate(pixels):
        if transparent_index is not None and not mask[index]:
            data[index] = transparent_index
        else:
            data[index] = value & 0xFF
    image = Image.frombytes("P", (width, height), bytes(data))
    flat_palette: List[int] = []
    for index in range(256):
        if index < len(palette):
            r, g, b = palette[index]
        else:
            r = g = b = 0
        flat_palette.extend((r, g, b))
    image.putpalette(flat_palette)
    from io import BytesIO

    output = BytesIO()
    info = {}
    if transparent_index is not None:
        info["transparency"] = transparent_index
    image.save(output, format="PNG", **info)
    result = output.getvalue()
    if offsets[0] or offsets[1]:
        result = _insert_png_chunk(
            result, b"grAb", struct.pack(">ii", int(offsets[0]), int(offsets[1]))
        )
    return result


__all__ = [
    "GfxSource",
    "load_source_image",
    "detect_source_kind",
    "source_label",
    "read_png_info",
    "read_offsets",
    "write_offsets",
    "quantize",
    "convert_source",
    "encode_indexed_png",
    "PATCH",
    "FLAT",
    "PNG",
    "PNG_TRUECOLOUR",
    "PNG_ALPHA",
    "RAW",
    "TRANSPARENCY_ALPHA",
    "TRANSPARENCY_COLOUR",
    "TRANSPARENCY_NONE",
    "DITHER_NEAREST",
    "DITHER_FLOYD",
    "TARGET_LABELS",
    "TRANSPARENCY_LABELS",
]
