from __future__ import annotations

import pytest

from fcdoomwad.core.gfx.flat import Flat, decode_flat, encode_flat, infer_flat_size
from fcdoomwad.errors import GfxError


def test_fixture_flat_decodes(fixture_dir) -> None:
    flat = decode_flat((fixture_dir / "gfx_flat.lmp").read_bytes())
    assert (flat.width, flat.height) == (64, 64)
    assert len(flat.pixels) == 4096


def test_infer_and_round_trip_flat() -> None:
    assert infer_flat_size(bytes(4096)) == (64, 64)
    assert infer_flat_size(bytes(16)) == (4, 4)
    flat = Flat(4, 4, bytearray(range(16)))
    decoded = decode_flat(encode_flat(flat))
    assert decoded.pixels == flat.pixels


def test_flat_size_mismatch_rejected() -> None:
    with pytest.raises(GfxError):
        decode_flat(b"\x00" * 7, 2, 4)
