"""Pillow-backed image conversion helpers for Doom graphics."""

from __future__ import annotations

from io import BytesIO
from typing import List, Optional, Sequence, Tuple

from PIL import Image, ImageFile

from ...errors import GfxError
from ..palette import PaletteSet, RGB
from .flat import Flat
from .patch import Patch

DITHER_MODES = ("nearest", "floyd")


def patch_to_image(
    patch: Patch, palettes: PaletteSet, palette_index: int = 0
) -> Image.Image:
    rgba = patch.to_rgba(palettes, palette_index)
    return Image.frombytes("RGBA", (patch.width, patch.height), rgba)


def flat_to_image(
    flat: Flat, palettes: PaletteSet, palette_index: int = 0
) -> Image.Image:
    rgb = flat.to_rgb(palettes, palette_index)
    return Image.frombytes("RGB", (flat.width, flat.height), rgb)


def _decode_image(data: bytes) -> Image.Image:
    image = Image.open(BytesIO(data))
    image.load()
    return image


def load_image(data: bytes) -> Image.Image:
    try:
        return _decode_image(data)
    except Exception as first_error:
        # Some WADs contain PNGs with bad CRCs on ancillary chunks (for
        # example the "grAb" chunk written by some editing tools). Pillow
        # rejects those outright unless truncated-image loading is enabled,
        # which skips the ancillary chunk checks.
        previous = ImageFile.LOAD_TRUNCATED_IMAGES
        ImageFile.LOAD_TRUNCATED_IMAGES = True
        try:
            return _decode_image(data)
        except Exception as exc:
            raise GfxError(f"Could not decode image: {exc}") from first_error
        finally:
            ImageFile.LOAD_TRUNCATED_IMAGES = previous


def image_to_png_bytes(image: Image.Image) -> bytes:
    output = BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


def _nearest_cache_factory(palette: Sequence[RGB]):
    cache = {}

    def nearest(rgb: Tuple[int, int, int]) -> int:
        result = cache.get(rgb)
        if result is not None:
            return result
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
        cache[rgb] = best_index
        return best_index

    return nearest


def _image_pixels_rgba(image: Image.Image) -> List[Tuple[int, int, int, int]]:
    converted = image.convert("RGBA")
    try:
        return list(converted.get_flattened_data())
    except AttributeError:  # Pillow < 12
        return list(converted.getdata())


def convert_image_to_patch(
    image: Image.Image,
    palettes: PaletteSet,
    palette_index: int = 0,
    dither: str = "nearest",
    alpha_threshold: int = 128,
    offsets: Tuple[int, int] = (0, 0),
    resize: Optional[Tuple[int, int]] = None,
) -> Patch:
    if resize is not None:
        image = image.resize(resize, Image.Resampling.NEAREST)
    image = image.convert("RGBA")
    width, height = image.size
    palette = palettes.palette(palette_index)
    nearest = _nearest_cache_factory(palette)
    source = _image_pixels_rgba(image)
    pixels = bytearray(width * height)
    mask = bytearray(width * height)
    if dither == "floyd":
        working = [[float(channel) for channel in pixel[:3]] for pixel in source]
        for y in range(height):
            for x in range(width):
                index = y * width + x
                alpha = source[index][3]
                if alpha < alpha_threshold:
                    continue
                current = tuple(max(0, min(255, int(round(c)))) for c in working[index])
                palette_index_value = nearest(current)  # type: ignore[arg-type]
                pixels[index] = palette_index_value
                mask[index] = 1
                error = [working[index][c] - palette[palette_index_value][c] for c in range(3)]
                neighbors = (
                    (x + 1, y, 7 / 16),
                    (x - 1, y + 1, 3 / 16),
                    (x, y + 1, 5 / 16),
                    (x + 1, y + 1, 1 / 16),
                )
                for nx, ny, weight in neighbors:
                    if 0 <= nx < width and 0 <= ny < height:
                        target = ny * width + nx
                        for channel in range(3):
                            working[target][channel] += error[channel] * weight
    else:
        for index, (r, g, b, alpha) in enumerate(source):
            if alpha < alpha_threshold:
                continue
            pixels[index] = nearest((r, g, b))
            mask[index] = 1
    return Patch(width, height, offsets[0], offsets[1], pixels, mask)


def convert_image_to_flat(
    image: Image.Image,
    palettes: PaletteSet,
    palette_index: int = 0,
    dither: str = "nearest",
    size: Tuple[int, int] = (64, 64),
) -> Flat:
    image = image.convert("RGB").resize(size, Image.Resampling.NEAREST)
    rgba = image.convert("RGBA")
    width, height = rgba.size
    palette = palettes.palette(palette_index)
    nearest = _nearest_cache_factory(palette)
    try:
        sources = list(rgba.get_flattened_data())
    except AttributeError:  # Pillow < 12
        sources = list(rgba.getdata())
    pixels = bytearray(width * height)
    if dither == "floyd":
        working = [[float(channel) for channel in pixel[:3]] for pixel in sources]
        for y in range(height):
            for x in range(width):
                index = y * width + x
                current = tuple(max(0, min(255, int(round(c)))) for c in working[index])
                palette_index_value = nearest(current)  # type: ignore[arg-type]
                pixels[index] = palette_index_value
                error = [working[index][c] - palette[palette_index_value][c] for c in range(3)]
                for nx, ny, weight in (
                    (x + 1, y, 7 / 16),
                    (x - 1, y + 1, 3 / 16),
                    (x, y + 1, 5 / 16),
                    (x + 1, y + 1, 1 / 16),
                ):
                    if 0 <= nx < width and 0 <= ny < height:
                        target = ny * width + nx
                        for channel in range(3):
                            working[target][channel] += error[channel] * weight
    else:
        for index, (r, g, b, _alpha) in enumerate(sources):
            pixels[index] = nearest((r, g, b))
    return Flat(width, height, pixels)


def resize_image_to_fit(image: Image.Image, max_size: Tuple[int, int]) -> Image.Image:
    width, height = image.size
    max_width, max_height = max_size
    if width <= 0 or height <= 0:
        return image
    scale = min(max_width / width, max_height / height, 1.0)
    if scale >= 1.0:
        return image
    return image.resize(
        (max(1, int(width * scale)), max(1, int(height * scale))),
        Image.Resampling.LANCZOS,
    )
