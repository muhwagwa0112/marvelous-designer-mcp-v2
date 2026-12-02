"""Actual .263 CPX from the independently reopened test garment."""

import struct
import zlib
from pathlib import Path

import pytest

from marvd_mcp.geometry.seam_json import parse_seams, parse_shapes
from marvd_mcp.shared.seam_cpx import decode_cpx

RAW = Path(__file__).parent / "fixtures" / "sewn_263.cpx"


def test_seam_cpx_maps_native_endpoints_to_measured_full_straight_edges():
    payload = decode_cpx(RAW.read_bytes())
    shapes = {shape.identifier: shape for shape in parse_shapes(payload)}
    (seam,) = parse_seams(payload)
    first, second = seam.first, seam.second
    assert seam.name == "Sewing_5995" and seam.pair_count == 1
    for side, name, index, forward, start, end in (
        (first, "ShippingPanelA", 1, True, 0.2, 0.5),
        (second, "ShippingPanelB", 3, False, 1.0, 0.7),
    ):
        shape = shapes[side.shape_id]
        assert (shape.name, shape.base_lines[index].identifier) == (name, side.line_id)
        assert side.direction is forward
        assert (side.start_ratio, side.end_ratio) == pytest.approx((start, end))


def test_seam_cpx_refuses_wrong_version_and_changed_payload():
    raw = RAW.read_bytes()
    for bad in (raw[:5], raw[:4] + b"\x62" + raw[5:], raw[:-1] + bytes([raw[-1] ^ 1])):
        with pytest.raises(ValueError, match="SEAM_CPX"):
            decode_cpx(bad)


def test_partial_edge_stays_unqualified_even_with_a_valid_file_checksum():
    raw = bytearray(RAW.read_bytes())
    # First seam side, cumulative perimeter coordinates (0.2, 0.5), forward.
    span = b"\x15" + struct.pack("<f", 0.2) + b"\x1d" + struct.pack("<f", 0.5) + b"\x20\x01"
    assert raw.count(span) == 1
    struct.pack_into("<f", raw, raw.index(span) + 1, 0.3)
    struct.pack_into("<I", raw, 20, zlib.crc32(raw[24:]))
    with pytest.raises(ValueError, match="SEAM_CPX"):
        decode_cpx(raw)
