from __future__ import annotations

from PIL import Image

from fcdoomwad.core.gfx.flat import decode_flat
from fcdoomwad.core.gfx.imageio import (
    convert_image_to_flat,
    convert_image_to_patch,
    flat_to_image,
    load_image,
    patch_to_image,
)
from fcdoomwad.core.gfx.patch import decode_patch
from fcdoomwad.core.palette import PaletteSet


def test_png_round_trip() -> None:
    source = Image.new("RGBA", (4, 4), (255, 0, 0, 255))
    png = __import__("io").BytesIO()
    source.save(png, format="PNG")
    loaded = load_image(png.getvalue())
    assert loaded.size == (4, 4)


def test_convert_rgba_to_patch_and_back(fixture_dir) -> None:
    palettes = PaletteSet.from_playpal((fixture_dir / "playpal.lmp").read_bytes())
    image = Image.new("RGBA", (8, 8), (255, 0, 0, 255))
    image.putpixel((0, 0), (0, 0, 0, 0))
    patch = convert_image_to_patch(image, palettes, alpha_threshold=128)
    assert patch.get_pixel(0, 0)[1] is False
    assert patch.get_pixel(4, 4)[1] is True
    rendered = patch_to_image(patch, palettes)
    assert rendered.size == (8, 8)


def test_convert_to_flat_and_decode(fixture_dir) -> None:
    palettes = PaletteSet.from_playpal((fixture_dir / "playpal.lmp").read_bytes())
    image = Image.new("RGB", (16, 16), (0, 255, 0))
    flat = convert_image_to_flat(image, palettes, size=(64, 64))
    assert (flat.width, flat.height) == (64, 64)
    decoded = decode_flat(bytes(flat.pixels))
    assert decoded.pixels == flat.pixels
    flat_image = flat_to_image(flat, palettes)
    assert flat_image.size == (64, 64)


def test_fixture_patch_and_flat_to_images(fixture_dir) -> None:
    palettes = PaletteSet.from_playpal((fixture_dir / "playpal.lmp").read_bytes())
    patch = decode_patch((fixture_dir / "gfx_patch.lmp").read_bytes())
    flat = decode_flat((fixture_dir / "gfx_flat.lmp").read_bytes())
    assert patch_to_image(patch, palettes).size == (16, 16)
    assert flat_to_image(flat, palettes).size == (64, 64)
