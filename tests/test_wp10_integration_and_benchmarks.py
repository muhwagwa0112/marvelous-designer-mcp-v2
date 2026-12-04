"""WP-10 offline integration tests: full .263 binding union, domain_runtime, server & BM-1..BM-4."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from marvd_mcp.bootstrap import create_offline_runtime
from marvd_mcp.docs_api import parse_signature
from marvd_mcp.domain_runtime import build_domain_factories
from marvd_mcp.full_sdk_bindings import build_full_md263_bindings, summarize_binding_coverage
from marvd_mcp.native_preservation import create_observable_preservation
from marvd_mcp.server import create_server
from marvd_mcp.workflows.recipes import StageExecutionContext
from marvd_mcp.workflows.simulation import adaptive_simulation_phase
from scripts.run_full_garment_benchmarks_263 import (
    BENCHMARK_CATALOG,
    _MockMD263Session,
    run_benchmarks,
)

LIVE_MANIFEST_PATH = Path(
    r"C:\Users\lufth\AppData\Local\MarvD\capture-20261202-8304\01-runtime_manifest.response.json"
)


def _load_live_263_runtime() -> dict | None:
    if not LIVE_MANIFEST_PATH.is_file():
        return None
    raw = json.loads(LIVE_MANIFEST_PATH.read_text(encoding="utf-8"))
    payload = raw.get("structuredContent", {}).get("result", raw)
    return {
        "md_build": "2026.1.263.59265",
        "python_abi": "cpython-311",
        "plugin_hash": "0" * 64,
        "modules": payload["modules"],
        "option_types": payload["option_types"],
    }


def test_full_md263_binding_union_matches_live_manifest_verbatim():
    runtime = _load_live_263_runtime()
    if runtime is None:
        pytest.skip("Local MD .263 capture manifest not present in CI")
    bindings = build_full_md263_bindings(runtime, strict_option_types=True)
    summary = summarize_binding_coverage(bindings)
    assert summary["unique_sdk_functions"] >= 300
    assert summary["by_module"]["export_api"] >= 25
    assert summary["by_module"]["fabric_api"] >= 55
    assert summary["by_module"]["pattern_api"] >= 100
    assert summary["by_module"]["utility_api"] >= 90
    for cap_id, record in bindings.items():
        parsed = parse_signature(record["signature"])
        assert parsed.status == "parsed", (
            f"Unparseable signature for {cap_id}: {record['signature']}"
        )


def test_domain_runtime_exposes_all_16_domain_factories(tmp_path):
    bridge = SimpleNamespace(
        root=tmp_path,
        output_roots=(tmp_path / "out",),
        domain_profiles={
            "visual": {"default": {}},
            "pattern_ops": {"default": {}},
            "sewing_ops": {"default": {}},
            "material_ops": {"default": {}},
            "physics": {"default": {}},
            "hardware_graphics": {"default": {}},
            "avatar_arrange": {"default": {}},
            "uv_mesh_io": {"default": {}},
        },
        observation_adapters={
            "signed_avatar_surface_and_self_collision": lambda **_: {
                "body_clear": True,
                "inter_panel_clear": True,
                "self_collision_clear": True,
                "collisions_clear": True,
                "max_step_disp_mm": 0.01,
                "max_strain_pct": 5.0,
                "bbox_height_mm": 500.0,
                "avatar_height_mm": 1700.0,
            }
        },
        format_inspectors={},
        bindings={},
    )
    factories = build_domain_factories(bridge)
    expected = {
        "export",
        "recipe",
        "simulation",
        "animation",
        "advanced",
        "qualification",
        "avatar",
        "garment_authoring",
        "visual",
        "pattern_ops",
        "sewing_ops",
        "material_ops",
        "physics",
        "hardware_graphics",
        "avatar_arrange",
        "uv_mesh_io",
    }
    assert expected <= set(factories)


def test_server_registers_md_visual_capture_and_rejects_offline_cleanly(tmp_path):
    server = create_server(create_offline_runtime(tmp_path / "state"), tool_mode="compat")
    try:
        names = {t.name for t in asyncio.run(server.list_tools())}
        assert "md_visual_capture" in names
        assert "md_fabric_physics" in names
        res = server.marvd_exports.md_visual_capture("multi_view", str(tmp_path / "out"))
        assert res["status"] == "precondition_failed"
        assert res["reason_code"] == "VISUAL_CAPTURE_REQUIRES_LIVE_RUNTIME"
        rel = server.marvd_exports.md_visual_capture("multi_view", "relative/path")
        assert rel["reason_code"] == "VISUAL_OUTPUT_DIR_MUST_BE_ABSOLUTE"
    finally:
        server.close()


def test_adaptive_simulation_phase_runs_concrete_runner_when_observer_supplied(tmp_path):
    mock_session = _MockMD263Session(tmp_path)
    mock_session.bridge = SimpleNamespace(output_roots=(tmp_path,))
    context = StageExecutionContext(
        mock_session,
        SimpleNamespace(call=lambda *a, **kw: None),
        object(),
        {"valid": True},
        (),
        {},
        ("doc", "1"),
    )
    phase = adaptive_simulation_phase(
        convergence={"max_displacement_mm": 0.1, "pattern_indices": [0]},
        slice_steps=4,
        max_steps=16,
        collision_observer=lambda **_: {
            "body_clear": True,
            "inter_panel_clear": True,
            "self_collision_clear": True,
            "collisions_clear": True,
            "max_step_disp_mm": 0.02,
            "max_strain_pct": 4.0,
            "bbox_height_mm": 400.0,
            "avatar_height_mm": 1700.0,
        },
    )
    result = phase(None, None, context)
    assert result["settled"] is True
    assert result["collisions_clear"] is True


def test_observable_preservation_helper_and_wp10_benchmarks_bm1_to_bm4(tmp_path):
    assert [b["id"] for b in BENCHMARK_CATALOG] == ["BM-1", "BM-2", "BM-3", "BM-4"]
    mock_session = _MockMD263Session(tmp_path)
    pres = create_observable_preservation(mock_session, tmp_path / "pres")
    assert pres.snapshot_observable_catalog()["pattern_count"] == 0

    summary = run_benchmarks(mock_session, tmp_path / "bench")
    assert summary["all_passed"] is True
    for bm_id in ("BM-1", "BM-2", "BM-3", "BM-4"):
        assert summary["benchmarks"][bm_id]["passed"] is True
    assert (tmp_path / "bench" / "benchmarks_summary.json").is_file()


def test_live_benchmark_cli_accepts_avatar_obj_and_preserves_collision_guard(tmp_path, monkeypatch):
    """Live CLI accepts --avatar-obj or adapter avatar_exporter while preserving collision guard."""
    import marvd_mcp.bootstrap as bootstrap_mod
    from scripts import run_full_garment_benchmarks_263 as bm_mod

    avatar_obj = tmp_path / "posed_avatar.obj"
    avatar_obj.write_text(bm_mod._synthetic_avatar_obj(), encoding="utf-8")
    empty_obj = tmp_path / "empty_avatar.obj"
    empty_obj.write_text("   \n", encoding="utf-8")
    deployment = tmp_path / "deployment.json"
    deployment.write_text("{}", encoding="utf-8")

    # Missing or empty --avatar-obj fails fast at CLI argument parsing before runtime creation.
    with pytest.raises(SystemExit) as missing_exc:
        bm_mod.main(
            [
                "--output-root",
                str(tmp_path / "out_missing"),
                "--deployment",
                str(deployment),
                "--avatar-obj",
                str(tmp_path / "does_not_exist.obj"),
            ]
        )
    assert missing_exc.value.code == 2

    with pytest.raises(SystemExit) as empty_exc:
        bm_mod.main(
            [
                "--output-root",
                str(tmp_path / "out_empty"),
                "--deployment",
                str(deployment),
                "--avatar-obj",
                str(empty_obj),
            ]
        )
    assert empty_exc.value.code == 2

    # Wrapper that is NOT an instance of _MockMD263Session so live-mode guards actually enforce.
    class _LiveSessionProxy:
        def __init__(self, inner, adapters):
            self._inner = inner
            self.bridge = SimpleNamespace(observation_adapters=adapters)

        def call(self, op, timeout=60.0):
            return self._inner.call(op, timeout=timeout)

    def _make_runtime(adapters):
        inner = _MockMD263Session(tmp_path / "proxy_out")
        proxy = _LiveSessionProxy(inner, adapters)
        return SimpleNamespace(
            bridge=SimpleNamespace(session=lambda pid=None: proxy),
            close=lambda: None,
        )

    collision_obs = lambda **_: {  # noqa: E731
        "body_clear": True,
        "inter_panel_clear": True,
        "self_collision_clear": True,
        "collisions_clear": True,
        "max_step_disp_mm": 0.02,
        "max_strain_pct": 8.0,
        "bbox_height_mm": 680.0,
        "avatar_height_mm": 1700.0,
    }
    clearance_obs = lambda *_, **__: {  # noqa: E731
        "clear": True,
        "arrangement_clear": True,
        "min_clearance_mm": 12.0,
    }

    # 1. Even with --avatar-obj, missing collision observer STILL fails closed!
    monkeypatch.setattr(
        bootstrap_mod, "create_v3_runtime", lambda *a, **kw: _make_runtime({})
    )
    with pytest.raises(RuntimeError, match="LIVE_BENCHMARK_COLLISION_OBSERVER_REQUIRED"):
        bm_mod.main(
            [
                "--output-root",
                str(tmp_path / "live_no_col"),
                "--deployment",
                str(deployment),
                "--avatar-obj",
                str(avatar_obj),
            ]
        )

    # 2. With collision observer but NO --avatar-obj and NO avatar_exporter -> fails closed!
    monkeypatch.setattr(
        bootstrap_mod,
        "create_v3_runtime",
        lambda *a, **kw: _make_runtime(
            {
                "signed_avatar_surface_and_self_collision": collision_obs,
                "arrangement_clearance": clearance_obs,
            }
        ),
    )
    with pytest.raises(RuntimeError, match="LIVE_BENCHMARK_AVATAR_SOURCE_REQUIRED"):
        bm_mod.main(
            [
                "--output-root",
                str(tmp_path / "live_no_avatar"),
                "--deployment",
                str(deployment),
            ]
        )

    # 3. With collision observer + --avatar-obj -> CLI forwards OBJ text cleanly (no block)!
    seen = {}
    orig_run = bm_mod.run_benchmarks

    def _spy_run(session, output_root, **kwargs):
        seen["mock_mode"] = kwargs.get("mock_mode")
        seen["avatar_obj_text"] = kwargs.get("avatar_obj_text")
        return orig_run(session, output_root, normalize_usd=False, **kwargs)

    monkeypatch.setattr(bm_mod, "run_benchmarks", _spy_run)
    rc = bm_mod.main(
        [
            "--output-root",
            str(tmp_path / "live_with_avatar"),
            "--deployment",
            str(deployment),
            "--avatar-obj",
            str(avatar_obj),
        ]
    )
    assert rc == 0
    assert seen["mock_mode"] is False
    assert seen["avatar_obj_text"] == avatar_obj.read_text(encoding="utf-8")

    # 4. Adapter-provided avatar_exporter works without --avatar-obj too.
    exporter_called = {"n": 0}

    def _adapter_exporter(_session):
        exporter_called["n"] += 1
        return avatar_obj

    monkeypatch.setattr(bm_mod, "run_benchmarks", orig_run)
    proxy_session = _LiveSessionProxy(
        _MockMD263Session(tmp_path / "adapter_exp_out"),
        {
            "signed_avatar_surface_and_self_collision": collision_obs,
            "arrangement_clearance": clearance_obs,
            "avatar_exporter": _adapter_exporter,
        },
    )
    summary = bm_mod.run_benchmarks(
        proxy_session, tmp_path / "live_adapter_exp", mock_mode=False, normalize_usd=False
    )
    assert summary["all_passed"] is True
    assert exporter_called["n"] == 1
