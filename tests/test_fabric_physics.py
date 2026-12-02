"""Fabric physics read/write on real MD presets (skipped when MD's library is not installed)."""

from __future__ import annotations

from pathlib import Path

import pytest

from marvd_mcp.bootstrap import create_offline_runtime
from marvd_mcp.engine import Engine
from marvd_mcp.fabric_physics import _positions, plan_edit, read_physics, write_physics

LIBRARY = Path("C:/Users/Public/Documents/MarvelousDesigner/New Assets/Fabric")
JERSEY = LIBRARY / "V2_Cut_Sew_Knit_Jersey_1.zfab"
host_library = pytest.mark.skipif(not JERSEY.is_file(), reason="MD fabric library not installed")


@host_library
def test_keys_followed_by_letter_bytes_are_found():
    # b'fBuK_v2' is followed by float bytes that start with an ASCII letter in this preset;
    # a "next byte is not a letter" matcher misses it.
    from marvd_mcp.fabric_physics import _fab

    _prefix, archive, fab = _fab(JERSEY)
    data = archive.read(fab)
    assert _positions(data, "fBuK_v2") and _positions(data, "fSuK")
    assert all(not data.startswith(b"fBuK_v2", p - 4) for p in _positions(data, "fBuK"))


@host_library
def test_read_reports_friendly_fields():
    fields = read_physics(JERSEY)["fields"]
    assert fields["thickness_mm"] == pytest.approx(0.5)
    assert fields["density_gsm"] == pytest.approx(200, rel=0.01)
    assert fields["buckling_ratio"] == pytest.approx(0.3)


@host_library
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


@host_library
def test_invalid_edits_are_refused():
    raw = read_physics(JERSEY)["raw"]
    with pytest.raises(ValueError):
        plan_edit(raw, {"buckling_ratio": 3}, None)
    with pytest.raises(ValueError):
        plan_edit(raw, {"colour": 1}, None)
    with pytest.raises(ValueError):
        plan_edit(raw, None, {"thickness_mm": 2})


@host_library
def test_engine_reads_and_writes_without_md(tmp_path):
    engine = Engine(create_offline_runtime(state_root=tmp_path))
    read = engine.fabric_physics(str(JERSEY))
    assert read["status"] == "ok" and "bending_weft" in read["result"]["fields"]
    written = engine.fabric_physics(str(JERSEY), scale={"stretch": 2})
    assert written["status"] == "ok"
    assert Path(written["result"]["target"]).parent == tmp_path / "fabrics"
    refused = engine.fabric_physics(str(JERSEY), set_values={"thickness_mm": 1}, load="replace")
    assert refused["status"] == "precondition_failed"


@pytest.mark.parametrize("value", [float("nan"), float("inf"), -1, True, 1e100, 1e-100])
def test_invalid_physical_value_or_float32_is_rejected(value):
    with pytest.raises(ValueError):
        plan_edit({"fBuK": [1.0]}, {"bending_weft": value}, None)


@pytest.mark.parametrize("factor", [float("nan"), float("inf"), -1, True, 1e100])
def test_invalid_scale_factor_never_produces_an_edit(factor):
    with pytest.raises(ValueError):
        plan_edit({"fBuK": [1.0]}, None, {"bending_weft": factor})


@pytest.mark.parametrize("source_value", [float("nan"), float("inf"), -1, 1e100])
def test_every_source_block_is_validated(source_value):
    with pytest.raises(ValueError):
        plan_edit({"fBuK": [1.0, source_value]}, {"bending_weft": 1.0}, None)


def test_fraction_bounds_do_not_limit_stiffness_or_density_to_one():
    assert plan_edit({"fBuK": [5.0]}, {"bending_weft": 20}, None) == {"fBuK": 20}
    assert plan_edit({"fDensity": [0.0002]}, {"density_gsm": 2000}, None) == {"fDensity": 0.002}
    with pytest.raises(ValueError, match="fraction"):
        plan_edit({"fBuLR": [0.3]}, {"buckling_ratio": 1.01}, None)


def synthetic_fabric(path, *, version=11):
    import struct
    import zipfile

    values = {
        "fBuK": 10,
        "fBvK": 10,
        "fSuK": 20,
        "fSvK": 20,
        "fHK": 20,
        "fThickness": 0.5,
        "fDensity": 0.0002,
        "fBuK_v2": 10,
        "fBvK_v2": 10,
    }
    payload = b"".join(key.encode() + struct.pack("<f", value) for key, value in values.items())
    with path.open("wb") as handle:
        handle.write(b" FAB        CLO " + struct.pack("<I", version))
        with zipfile.ZipFile(handle, "w") as archive:
            archive.writestr("test.fab", payload)
            archive.writestr("texture.png", b"preserved-texture")
    return path


def test_unknown_schema_and_in_place_asset_overwrite_are_refused(tmp_path):
    source = synthetic_fabric(tmp_path / "source.zfab", version=12)
    with pytest.raises(ValueError, match="SCHEMA_UNAVAILABLE"):
        write_physics(source, tmp_path / "variant.zfab", {"thickness_mm": 1})
    assert not (tmp_path / "variant.zfab").exists()
    with pytest.raises(ValueError, match="SOURCE_OVERWRITE_REFUSED"):
        write_physics(source, source, {"thickness_mm": 1})


def test_source_change_before_replace_preserves_destination(tmp_path, monkeypatch):
    import marvd_mcp.fabric_physics as physics

    source = synthetic_fabric(tmp_path / "source.zfab")
    target = tmp_path / "target.zfab"
    target.write_bytes(b"previous-output")
    fsync = physics.os.fsync

    def change_source(fd):
        fsync(fd)
        source.write_bytes(b"changed-by-user")

    monkeypatch.setattr(physics.os, "fsync", change_source)
    with pytest.raises(ValueError, match="SOURCE_CHANGED"):
        write_physics(source, target, {"thickness_mm": 1})
    assert target.read_bytes() == b"previous-output"
    assert not list(tmp_path.glob("*.tmp"))


def test_concurrent_target_writers_use_unique_temporaries_and_version_check(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    import marvd_mcp.fabric_physics as physics

    source = synthetic_fabric(tmp_path / "source.zfab")
    target = tmp_path / "variant.zfab"
    barrier = Barrier(2)
    original = physics._open_fab
    names = []
    make_temporary = physics.tempfile.NamedTemporaryFile

    def synchronize_snapshot(raw, label):
        result = original(raw, label)
        if Path(label) == source:
            barrier.wait(timeout=5)
        return result

    def record_temporary(**kwargs):
        handle = make_temporary(**kwargs)
        names.append(handle.name)
        return handle

    monkeypatch.setattr(physics, "_open_fab", synchronize_snapshot)
    monkeypatch.setattr(physics.tempfile, "NamedTemporaryFile", record_temporary)

    def run(thickness):
        try:
            return write_physics(source, target, {"thickness_mm": thickness})
        except ValueError as error:
            return str(error)

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(run, [1.0, 2.0]))
    assert sum(isinstance(result, dict) for result in results) == 1
    assert "FABRIC_TARGET_CHANGED" in results
    assert len(names) == 2 and len(set(names)) == 2
    assert not list(tmp_path.glob("*.tmp"))
    monkeypatch.setattr(physics, "_open_fab", original)
    assert read_physics(source)["fields"]["thickness_mm"] == 0.5
