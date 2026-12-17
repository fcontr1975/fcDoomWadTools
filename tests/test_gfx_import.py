from __future__ import annotations

import struct
from io import BytesIO

import pytest
from PIL import Image

from fcdoomwad.core.gfx.flat import decode_flat
from fcdoomwad.core.gfx.importing import (
    DITHER_FLOYD,
    FLAT,
    PATCH,
    PNG,
    PNG_ALPHA,
    PNG_TRUECOLOUR,
    TRANSPARENCY_ALPHA,
    TRANSPARENCY_COLOUR,
    TRANSPARENCY_NONE,
    convert_source,
    detect_source_kind,
    encode_indexed_png,
    load_source_image,
    read_png_info,
)
from fcdoomwad.core.gfx.patch import decode_patch, encode_patch
from fcdoomwad.core.palette import PaletteSet
from fcdoomwad.core.wad import Lump, WadFile


def _palettes(fixture_dir) -> PaletteSet:
    return PaletteSet.from_playpal((fixture_dir / "playpal.lmp").read_bytes())


def _png(image: Image.Image) -> bytes:
    output = BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


def test_source_detection_distinguishes_patch_flat_and_images(fixture_dir) -> None:
    palettes = _palettes(fixture_dir)
    patch = decode_patch((fixture_dir / "gfx_patch.lmp").read_bytes())
    assert detect_source_kind(encode_patch(patch)) == PATCH
    assert detect_source_kind((fixture_dir / "gfx_flat.lmp").read_bytes()) == FLAT
    png = _png(Image.new("RGBA", (4, 4), (255, 0, 0, 255)))
    assert detect_source_kind(png) == "png"
    source = load_source_image(png, palettes)
    assert source.format_name == "PNG"


def test_png_offsets_are_read_and_written(fixture_dir) -> None:
    palettes = _palettes(fixture_dir)
    image = Image.new("RGBA", (8, 8), palettes.palette(0)[5] + (255,))
    data = convert_source(
        load_source_image(_png(image), palettes),
        PNG,
        palettes,
        transparency=TRANSPARENCY_NONE,
        offsets=(-4, 12),
    )
    assert read_png_info(data)[:2] == (-4, 12)
    source = load_source_image(data, palettes)
    assert (source.offset_x, source.offset_y) == (-4, 12)


def test_patch_conversion_preserves_alpha_and_offsets(fixture_dir) -> None:
    palettes = _palettes(fixture_dir)
    opaque = palettes.palette(0)[42]
    transparent = palettes.palette(0)[43]
    image = Image.new("RGBA", (6, 6), opaque + (255,))
    image.putpixel((0, 0), transparent + (0,))
    source = load_source_image(_png(image), palettes)
    data = convert_source(
        source,
        PATCH,
        palettes,
        transparency=TRANSPARENCY_ALPHA,
        alpha_threshold=128,
        offsets=(2, -3),
    )
    patch = decode_patch(data)
    assert (patch.width, patch.height) == (6, 6)
    assert (patch.left_offset, patch.top_offset) == (2, -3)
    assert patch.get_pixel(0, 0)[1] is False
    assert patch.get_pixel(3, 3)[1] is True
    assert patch.get_pixel(3, 3)[0] == 42


def test_patch_conversion_colour_key(fixture_dir) -> None:
    palettes = _palettes(fixture_dir)
    key = palettes.palette(0)[7]
    other = palettes.palette(0)[9]
    image = Image.new("RGBA", (4, 4), other + (255,))
    image.putpixel((1, 1), key + (255,))
    source = load_source_image(_png(image), palettes)
    data = convert_source(
        source,
        PATCH,
        palettes,
        transparency=TRANSPARENCY_COLOUR,
        colour_key=key,
    )
    patch = decode_patch(data)
    assert patch.get_pixel(1, 1)[1] is False
    assert patch.get_pixel(0, 0)[1] is True


def test_flat_conversion_resizes_and_quantizes(fixture_dir) -> None:
    palettes = _palettes(fixture_dir)
    color = palettes.palette(0)[17]
    image = Image.new("RGB", (10, 20), color)
    data = convert_source(
        load_source_image(_png(image.convert("RGBA")), palettes),
        FLAT,
        palettes,
        flat_size=(64, 64),
        dither=DITHER_FLOYD,
    )
    flat = decode_flat(data)
    assert (flat.width, flat.height) == (64, 64)
    assert set(flat.pixels) == {17}


def test_indexed_png_has_palette_and_transparency(fixture_dir) -> None:
    palettes = _palettes(fixture_dir)
    opaque = palettes.palette(0)[3]
    image = Image.new("RGBA", (4, 4), opaque + (255,))
    image.putpixel((0, 0), opaque + (0,))
    source = load_source_image(_png(image), palettes)
    data = convert_source(
        source, PNG, palettes, transparency=TRANSPARENCY_ALPHA
    )
    reopened = Image.open(BytesIO(data))
    assert reopened.mode == "P"
    assert reopened.size == (4, 4)
    assert "transparency" in reopened.info
    assert reopened.getpixel((1, 1)) == 3
    transparent_index = reopened.info["transparency"]
    assert reopened.getpixel((0, 0)) == transparent_index


def test_truecolour_png_keeps_alpha(fixture_dir) -> None:
    palettes = _palettes(fixture_dir)
    image = Image.new("RGBA", (5, 5), (10, 20, 30, 200))
    source = load_source_image(_png(image), palettes)
    data = convert_source(source, PNG_TRUECOLOUR, palettes, offsets=(7, 8))
    reopened = Image.open(BytesIO(data)).convert("RGBA")
    assert reopened.getpixel((2, 2)) == (10, 20, 30, 200)
    assert read_png_info(data)[:2] == (7, 8)


def test_alpha_map_png_writes_alph_chunk(fixture_dir) -> None:
    palettes = _palettes(fixture_dir)
    image = Image.new("RGBA", (4, 4), (255, 255, 255, 255))
    image.putpixel((0, 0), (255, 255, 255, 0))
    source = load_source_image(_png(image), palettes)
    data = convert_source(source, PNG_ALPHA, palettes)
    assert read_png_info(data)[2] is True
    reopened = Image.open(BytesIO(data)).convert("L")
    assert reopened.getpixel((0, 0)) == 0
    assert reopened.getpixel((1, 1)) == 255


def test_patch_source_keeps_dimensions_when_converted(fixture_dir) -> None:
    palettes = _palettes(fixture_dir)
    original = decode_patch((fixture_dir / "gfx_patch.lmp").read_bytes())
    source = load_source_image(encode_patch(original), palettes)
    assert (source.offset_x, source.offset_y) == (
        original.left_offset,
        original.top_offset,
    )
    converted = decode_patch(
        convert_source(source, PATCH, palettes, transparency=TRANSPARENCY_ALPHA)
    )
    assert (converted.width, converted.height) == (
        original.width,
        original.height,
    )
    assert (converted.left_offset, converted.top_offset) == (
        original.left_offset,
        original.top_offset,
    )


@pytest.mark.parametrize("image_format", ["BMP", "GIF", "TGA", "TIFF", "PCX"])
def test_common_image_formats_are_ingested(fixture_dir, image_format) -> None:
    palettes = _palettes(fixture_dir)
    color = palettes.palette(0)[33]
    image = Image.new("RGB", (8, 8), color)
    output = BytesIO()
    image.save(output, format=image_format)
    source = load_source_image(output.getvalue(), palettes)
    assert (source.width, source.height) == (8, 8)
    patch = decode_patch(
        convert_source(
            source,
            PATCH,
            palettes,
            transparency=TRANSPARENCY_NONE,
        )
    )
    assert patch.get_pixel(4, 4) == (33, True)


def test_converted_graphic_survives_wad_save_and_reload(
    fixture_dir, tmp_path
) -> None:
    palettes = _palettes(fixture_dir)
    color = palettes.palette(0)[60]
    image = Image.new("RGBA", (16, 16), color + (255,))
    source = load_source_image(_png(image), palettes)
    patch_data = convert_source(
        source, PATCH, palettes, offsets=(1, 2), transparency=TRANSPARENCY_NONE
    )
    wad = WadFile()
    wad.insert_lumps(0, [Lump.create("NEWGFX", patch_data)], "test")
    target = tmp_path / "assets.wad"
    wad.save(target, create_backup=False)
    reloaded = WadFile.load(target)
    assert reloaded.lumps[0].name == "NEWGFX"
    patch = decode_patch(reloaded.lumps[0].data)
    assert (patch.left_offset, patch.top_offset) == (1, 2)
    assert patch.get_pixel(8, 8) == (60, True)


def test_encode_indexed_png_rejects_bad_buffers() -> None:
    with pytest.raises(Exception):
        encode_indexed_png([1, 2, 3], 4, 4, [(0, 0, 0)])


def test_read_and_write_offsets_for_patch_and_png(fixture_dir) -> None:
    from fcdoomwad.core.gfx.importing import read_offsets, write_offsets

    palettes = _palettes(fixture_dir)
    original = decode_patch((fixture_dir / "gfx_patch.lmp").read_bytes())
    patch_data = encode_patch(original)
    patched = write_offsets(patch_data, (9, -7))
    assert patched is not None
    assert read_offsets(patched) == (9, -7)

    image = Image.new("RGBA", (4, 4), (1, 2, 3, 255))
    png = _png(image)
    with_offsets = write_offsets(png, (3, 4))
    assert with_offsets is not None
    assert read_offsets(with_offsets) == (3, 4)
    cleared = write_offsets(with_offsets, (0, 0))
    assert cleared is not None
    assert read_offsets(cleared) == (0, 0)

    assert read_offsets(b"not an image") is None
    assert write_offsets(b"not an image", (1, 2)) is None


def test_indexed_png_without_spare_palette_index_is_opaque(fixture_dir) -> None:
    palettes = _palettes(fixture_dir)
    palette = palettes.palette(0)
    image = Image.new("RGBA", (16, 16))
    for index in range(256):
        color = palette[index]
        alpha = 0 if index == 0 else 255
        image.putpixel((index % 16, index // 16), color + (alpha,))
    source = load_source_image(_png(image), palettes)
    data = convert_source(source, PNG, palettes, transparency=TRANSPARENCY_ALPHA)
    reopened = Image.open(BytesIO(data))
    assert "transparency" not in reopened.info


def test_raw_export_suffix_tracks_imported_asset_formats() -> None:
    from fcdoomwad.core.lump_export import raw_export_suffix

    samples = bytes(range(32))
    wav = (
        b"RIFF"
        + struct.pack("<I", 36 + len(samples))
        + b"WAVE"
        + b"fmt "
        + struct.pack("<IHHIIHH", 16, 1, 1, 11025, 11025, 1, 8)
        + b"data"
        + struct.pack("<I", len(samples))
        + samples
    )
    assert raw_export_suffix(Lump.create("SOUND", wav)) == ".wav"
    assert (
        raw_export_suffix(Lump.create("WEBP", b"RIFF" + struct.pack("<I", 4) + b"WEBPVP8 "))
        == ".webp"
    )
    assert raw_export_suffix(Lump.create("MUSIC", b"MUS\x1a" + bytes(16))) == ".mus"
