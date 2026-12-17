from __future__ import annotations

import pytest

from fcdoomwad.core.gfx.patch import Patch, decode_patch, encode_patch
from fcdoomwad.errors import GfxError


def test_fixture_patch_decodes(fixture_dir) -> None:
    patch = decode_patch((fixture_dir / "gfx_patch.lmp").read_bytes())
    assert patch.width == 16
    assert patch.height == 16
    assert patch.get_pixel(8, 8)[1] is True
    assert patch.get_pixel(0, 0)[1] is False


def test_patch_round_trip() -> None:
    pixels = bytearray([1, 2, 3, 4, 5, 6])
    mask = bytearray([1, 1, 1, 1, 1, 1])
    patch = Patch(3, 2, 2, -1, pixels, mask)
    decoded = decode_patch(encode_patch(patch))
    assert (decoded.width, decoded.height) == (3, 2)
    assert (decoded.left_offset, decoded.top_offset) == (2, -1)
    assert decoded.pixels == pixels
    assert decoded.mask == mask


def test_truncated_patch_rejected() -> None:
    with pytest.raises(GfxError):
        decode_patch(b"\x10\x00")
