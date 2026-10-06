"""Fabric physics read/write on real MD presets (skipped when MD's library is not installed)."""

from __future__ import annotations

from pathlib import Path

import pytest

from marvd_mcp.bootstrap import create_offline_runtime
from marvd_mcp.engine import Engine
from marvd_mcp.fabric_physics import _positions, plan_edit, read_physics, write_physics

LIBRARY = Path("C:/Users/Public/Documents/MarvelousDesigner/New Assets/Fabric")
JERSEY = LIBRARY / "V2_Cut_Sew_Knit_Jersey_1.zfab"
pytestmark = pytest.mark.skipif(not JERSEY.is_file(), reason="MD fabric library not installed")


def test_keys_followed_by_letter_bytes_are_found():
    # b'fBuK_v2' is followed by float bytes that start with an ASCII letter in this preset;
    # a "next byte is not a letter" matcher misses it.
    from marvd_mcp.fabric_physics import _fab

    _prefix, archive, fab = _fab(JERSEY)
    data = archive.read(fab)
    assert _positions(data, "fBuK_v2") and _positions(data, "fSuK")
    assert all(not data.startswith(b"fBuK_v2", p - 4) for p in _positions(data, "fBuK"))


def test_read_reports_friendly_fields():
    fields = read_physics(JERSEY)["fields"]
    assert fields["thickness_mm"] == pytest.approx(0.5)
    assert fields["density_gsm"] == pytest.approx(200, rel=0.01)
    assert fields["buckling_ratio"] == pytest.approx(0.3)


def test_write_scales_every_block_and_sets_values(tmp_path):
    target = tmp_path / "stiff.zfab"
    out = write_physics(
        JERSEY,
        target,
        set_values={"thickness_mm": 1.5, "buckling_ratio": 0.01},
        scale={"bending": 4},
    )
    assert out["after"]["thickness_mm"] == pytest.approx(1.5)
    assert out["after"]["buckling_ratio"] == pytest.approx(0.01)
    assert out["after"]["bending_warp"] == pytest.approx(
        out["before"]["bending_warp"] * 4, rel=1e-5
    )
    raw = read_physics(target)["raw"]
    assert all(v == pytest.approx(raw["fBuK_v2"][0]) for v in raw["fBuK_v2"])  # all blocks edited
    assert target.read_bytes()[:4] == JERSEY.read_bytes()[:4]  # header preserved


def test_invalid_edits_are_refused():
    raw = read_physics(JERSEY)["raw"]
    with pytest.raises(ValueError):
        plan_edit(raw, {"buckling_ratio": 3}, None)
    with pytest.raises(ValueError):
        plan_edit(raw, {"colour": 1}, None)
    with pytest.raises(ValueError):
        plan_edit(raw, None, {"thickness_mm": 2})


def test_engine_reads_and_writes_without_md(tmp_path):
    engine = Engine(create_offline_runtime(state_root=tmp_path))
    read = engine.fabric_physics(str(JERSEY))
    assert read["status"] == "ok" and "bending_weft" in read["result"]["fields"]
    written = engine.fabric_physics(str(JERSEY), scale={"stretch": 2})
    assert written["status"] == "ok"
    assert Path(written["result"]["target"]).parent == tmp_path / "fabrics"
    refused = engine.fabric_physics(str(JERSEY), set_values={"thickness_mm": 1}, load="replace")
    assert refused["status"] == "precondition_failed"
