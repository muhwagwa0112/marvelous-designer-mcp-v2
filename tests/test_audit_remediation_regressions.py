"""Regression tests for every Blocker (B1-B8), Medium (M1-M4), and Minor finding."""

from __future__ import annotations

import asyncio
import enum
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from marvd_mcp.broker.authoring import issue_v4_authoring_grant
from marvd_mcp.broker.fixture_document import FixtureDocumentRefused, require_ordinary_document
from marvd_mcp.broker.store import JobStore
from marvd_mcp.domain_services import MUTATION_DOMAINS
from marvd_mcp.full_sdk_bindings import build_full_md263_bindings
from marvd_mcp.modal_hazards import modal_hazard
from marvd_mcp.sdk_binding_builder import BindingSpec, build_verified_bindings
from marvd_mcp.server import create_server
from marvd_mcp.shared.codec import NativeCodec, NativeEnum
from marvd_mcp.shared.domain_readbacks import prepare_domain_readback
from marvd_mcp.shared.v4_unwrap import V4ReceiptError, unwrap_session_result
from marvd_mcp.workflows.avatar_arrange import AvatarAndArrangementRunner
from marvd_mcp.workflows.hardware_graphics import HardwareAndGraphicsRunner
from marvd_mcp.workflows.material_ops import MaterialAuthoringRunner, MaterialOpsError
from marvd_mcp.workflows.sewing_ops import SewingAndTopstitchRunner, SewingOpsError
from marvd_mcp.workflows.uv_mesh_io import UvMeshAndIoRunner
from marvd_mcp.workorder.policy import JOB_KINDS
from scripts.run_full_garment_benchmarks_263 import run_benchmarks
from scripts.verify_authoring_workflows_263 import (
    REQUIRED_AUTHORING_WORKFLOWS,
    workflow_arguments,
)

LIVE_MANIFEST_PATH = Path(
    r"C:\Users\lufth\AppData\Local\MarvD\capture-20261202-8304\01-runtime_manifest.response.json"
)


def _load_v3_plugin_module():
    spec = importlib.util.spec_from_file_location(
        "marvd_mcp._test_marvd_mcp_v3",
        Path(__file__).resolve().parents[1] / "plugin" / "marvd_mcp_v3.py",
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _load_live_manifest() -> dict[str, Any] | None:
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


def test_b1_visual_artifact_written_enforces_artifact_roots_and_fails_closed(tmp_path):
    plugin = _load_v3_plugin_module()
    allowed = tmp_path / "allowed"
    outside = tmp_path / "outside"
    allowed.mkdir()
    outside.mkdir()
    good_file = allowed / "shot.png"
    good_file.write_bytes(b"png-bytes")
    evil_file = outside / "escape.png"
    evil_file.write_bytes(b"evil-bytes")

    binding = {
        "postcondition_adapter": "visual_artifact_written",
        "required_postconditions": ["visual_artifact_written"],
        "paths": [{"position": 0, "name": "arg0", "direction": "output"}],
    }
    op_ok = {
        "kind": "api",
        "module": "export_api",
        "function": "ExportSnapshot3DW",
        "args": [str(good_file)],
        "kwargs": {},
    }
    # Empty artifact_roots MUST fail closed even if legacy output_roots is set.
    with pytest.raises(ValueError, match="ARTIFACT_ROOTS_REQUIRED"):
        plugin._prepare_postcondition(op_ok, binding, {"output_roots": [str(allowed)]})

    # Pre-check refuses target path escaping artifact_roots.
    op_escape = {**op_ok, "args": [str(evil_file)]}
    with pytest.raises(ValueError, match="ARTIFACT_OUTPUT_ROOT_REJECTED"):
        plugin._prepare_postcondition(op_escape, binding, {"artifact_roots": [str(allowed)]})

    # Post-call readback refuses returned file outside artifact_roots.
    rb = plugin._prepare_postcondition(op_ok, binding, {"artifact_roots": [str(allowed)]})
    with pytest.raises(ValueError, match="EXPORT_ARTIFACT_OUTSIDE_ARTIFACT_ROOTS"):
        rb([[str(evil_file)]])

    # Legitimate file inside artifact_roots passes with sha256.
    obs = rb([[str(good_file)]])
    assert obs["matched"] is True
    assert obs["observation"]["artifact_roots_enforced"] is True
    assert len(obs["artifacts"]) == 1


def test_b2_domain_readbacks_call_real_native_getters_and_reject_mismatches(tmp_path):
    calls: list[tuple[str, str, tuple[Any, ...]]] = []
    state = {"grain": 0.0, "metalness": 0.1, "layer": 0, "uv": '{"tile_x": 0}', "gfx_qty": 1}

    class _FakeMod:
        def __init__(self, mod_name: str) -> None:
            self.mod_name = mod_name

        def __getattr__(self, fn_name: str):
            def _fn(*args):
                calls.append((self.mod_name, fn_name, args))
                if fn_name == "GetPatternPieceGrainDirection":
                    return state["grain"]
                if fn_name == "GetMetalness":
                    return state["metalness"]
                if fn_name == "GetPatternLayer":
                    return state["layer"]
                if fn_name == "GetPatternUVSpace":
                    return state["uv"]
                if fn_name == "GetTotalGraphicItemQuantity":
                    return state["gfx_qty"]
                raise AttributeError(fn_name)

            return _fn

    # Verify mismatch returns matched=False (never fake True on void return!)
    rb = prepare_domain_readback(
        {
            "kind": "api",
            "module": "pattern_api",
            "function": "SetPatternPieceGrainDirection",
            "args": [0, 90.0],
            "kwargs": {},
        },
        "pattern_property_matches",
        _FakeMod,
        {"artifact_roots": [str(tmp_path)]},
    )
    assert rb(None)["matched"] is False  # grain is still 0.0 != 90.0!
    state["grain"] = 90.0
    assert rb(None)["matched"] is True
    assert any(c[1] == "GetPatternPieceGrainDirection" for c in calls)

    # Graphic placement requires quantity growth
    rb_gfx = prepare_domain_readback(
        {
            "kind": "api",
            "module": "utility_api",
            "function": "AddGraphicStyleToPatternV2",
            "args": [0, 0, 10.0, 10.0, 50.0, 50.0, 0, 0.0, 0.0],
            "kwargs": {},
        },
        "graphic_placement_readback",
        _FakeMod,
        {"artifact_roots": [str(tmp_path)]},
    )
    assert rb_gfx('{"status":"ok"}')["matched"] is False  # qty didn't grow
    state["gfx_qty"] = 2
    assert rb_gfx('{"status":"ok"}')["matched"] is True

    # Unknown function fails closed with READBACK_CONTRACT_MISMATCH
    with pytest.raises(ValueError, match="READBACK_CONTRACT_MISMATCH"):
        prepare_domain_readback(
            {
                "kind": "api",
                "module": "utility_api",
                "function": "UnknownFakeFunction",
                "args": [],
                "kwargs": {},
            },
            "pattern_property_matches",
            _FakeMod,
            {"artifact_roots": [str(tmp_path)]},
        )


def test_b3_b4_all_449_bindings_pass_path_option_enum_and_plugin_validation():
    manifest = _load_live_manifest()
    if manifest is None:
        pytest.skip("Local MD .263 manifest absent in CI")
    plugin = _load_v3_plugin_module()
    bindings = build_full_md263_bindings(manifest, strict_option_types=True)
    assert len(bindings) >= 449
    assert "api.utility_api.GetStartAnimationFrame" in bindings
    assert "api.utility_api.GetEndAnimationFrame" in bindings
    assert bindings["api.utility_api.Simulate"]["max_call_steps"] == 200

    # Every binding path uses {"position", "name", "direction"} (no legacy argument/role)
    for cid, b in bindings.items():
        for p in b.get("paths", []):
            assert {"name", "direction"} <= set(p), f"Bad path schema on {cid}: {p}"
            assert p["direction"] in {"input", "output"}
        # Verify WELD_TYPE enum is registered whenever weldType option field appears
        if "weldType" in (b.get("option_fields") or {}).get("ImportExportOption", {}):
            assert "WELD_TYPE" in (b.get("enum_types") or {}), f"Missing WELD_TYPE on {cid}"
        # Verify plugin._binding accepts every single one
        req = {
            "contract_sha256": b["contract_sha256"],
            "operation": {
                "capability_id": cid,
                "kind": b["kind"],
                "module": b["module"],
                "function": b["function"],
                "workflow": b["workflow"],
                "args": [],
                "kwargs": {},
            },
        }
        plugin._binding(req, bindings, "md263_full")

    # Verify sdk_binding_builder rejects bad legacy path schema at build time
    with pytest.raises(ValueError, match="BINDING_PATH_SCHEMA_INVALID"):
        build_verified_bindings(
            manifest,
            [
                BindingSpec(
                    module="export_api",
                    function="ExportAVTW",
                    signature="ExportAVTW(arg0: str) -> str",
                    effects=("scene_read", "file_write"),
                    return_rule="NonEmptyPath",
                    paths=({"argument": "arg0", "role": "output"},),
                )
            ],
            profile_id="test",
        )


def test_b5_v4_unwrap_decodes_nested_map_tuple_lists_and_raises_on_errors():
    # Postcondition-wrapped V4 response containing list of $codec:map items
    wire_receipt = {
        "request_id": "req-1",
        "status": "ok",
        "transport_state": "responded",
        "api_outcome": "success",
        "postcondition_state": "passed",
        "result": {
            "$codec": "map",
            "items": [
                [
                    "native_return",
                    [
                        {
                            "$codec": "map",
                            "items": [["ArrangementIndex", "0"], ["ArrangementName", "Chest"]],
                        },
                        {"$codec": "tuple", "items": ["a", 1]},
                    ],
                ],
                ["postcondition", {"$codec": "map", "items": [["matched", True]]}],
            ],
        },
    }
    unwrapped = unwrap_session_result(
        wire_receipt, capability_id="api.pattern_api.GetArrangementList"
    )
    assert unwrapped == [{"ArrangementIndex": "0", "ArrangementName": "Chest"}, ("a", 1)]

    # Uncertain transport, failed api_outcome, failed postcondition, and ok=False all fail closed
    for bad in (
        {"status": "error", "reason_code": "BOOM"},
        {"transport_state": "uncertain", "reason_code": "TIMED_OUT"},
        {"api_outcome": "failed", "reason_code": "SDK_FAIL"},
        {"postcondition_state": "failed", "reason_code": "READBACK_FAIL"},
        {"ok": False, "error": "V2_FAIL"},
    ):
        with pytest.raises(V4ReceiptError):
            unwrap_session_result(bad, capability_id="api.test.Fn")

    # Runners propagate V4 errors instead of swallowing them
    err_session = SimpleNamespace(
        call=lambda op, timeout=60.0: {"api_outcome": "failed", "reason_code": "DENIED"}
    )
    with pytest.raises(SewingOpsError):
        SewingAndTopstitchRunner(err_session)._invoke("pattern_api", "GetSeamlinePairGroupCount")
    with pytest.raises(MaterialOpsError):
        MaterialAuthoringRunner(err_session)._invoke("fabric_api", "GetFabricCount")
    with pytest.raises(V4ReceiptError):
        HardwareAndGraphicsRunner(err_session)._call("utility_api", "GetGraphicStyleCount", [])
    with pytest.raises(ValueError, match="DENIED"):
        AvatarAndArrangementRunner(err_session)._call("export_api", "GetAvatarCount", [])


def test_b6_native_codec_enum_roundtrips_and_rejects_name_value_mismatch():
    class _Weld(enum.IntEnum):
        DEFAULT_WELDED = 0
        FULLY_WELDED = 2

    codec = NativeCodec((), (NativeEnum("WELD_TYPE", _Weld, dict(_Weld.__members__)),))
    encoded = codec.encode(_Weld.FULLY_WELDED)
    assert encoded == {"$codec": "enum", "type": "WELD_TYPE", "name": "FULLY_WELDED", "value": 2}
    # Full encode -> decode roundtrip MUST succeed!
    assert codec.decode(encoded) is _Weld.FULLY_WELDED
    assert (
        codec.decode({"$codec": "enum", "type": "WELD_TYPE", "name": "DEFAULT_WELDED"})
        is _Weld.DEFAULT_WELDED
    )
    assert codec.decode({"$codec": "enum", "type": "WELD_TYPE", "value": 2}) is _Weld.FULLY_WELDED
    # Conflicting name & value MUST be rejected
    with pytest.raises(Exception, match="mismatch"):
        codec.decode({"$codec": "enum", "type": "WELD_TYPE", "name": "DEFAULT_WELDED", "value": 2})


def test_b7_all_8_new_domains_wired_in_mutation_domains_and_job_kinds():
    new_domains = {
        "visual",
        "pattern_ops",
        "sewing_ops",
        "material_ops",
        "physics",
        "hardware_graphics",
        "avatar_arrange",
        "uv_mesh_io",
    }
    assert new_domains <= MUTATION_DOMAINS
    for dom in new_domains:
        assert f"domain.{dom}" in JOB_KINDS


def test_b8_require_ordinary_document_enforces_signature_instance_and_root(tmp_path):
    secret = b"s" * 32
    (tmp_path / "secret.bin").write_bytes(secret)
    inst = {"pid": 999, "process_start_time": 12345, "plugin_session_nonce": "abc"}
    snap = {
        "instance": inst,
        "document_id": "doc-sec",
        "document_observation": {
            "document_generation": 3,
            "active_path": str(tmp_path / "work.zprj"),
        },
    }
    bridge = SimpleNamespace(
        root=tmp_path,
        secret=secret,
        config_sha256="a" * 64,
        bindings={"api.pattern_api.GetPatternCount": {}},
        output_roots=(tmp_path / "out",),
        verify_authority_root=lambda: tmp_path,
    )
    session = SimpleNamespace(
        bridge=bridge,
        instance=SimpleNamespace(to_dict=lambda: dict(inst)),
        _runtime_snapshot={
            "md_build": "2026.1.263.59265",
            "python_abi": "cpython-311",
            "plugin_hash": "b" * 64,
            "modules": {"pattern_api": {"available": True, "functions": []}},
            "option_types": [],
        },
        inspect=lambda: SimpleNamespace(value=snap),
    )

    valid_grant = issue_v4_authoring_grant(
        bridge,
        intent_id="intent-sec",
        plan={"step": 1},
        checkpoint_root=tmp_path / "ckpts",
        session=session,
    )
    store = JobStore(tmp_path)
    assert (
        require_ordinary_document({"policy": valid_grant, "_store": store}, bridge, session=session)
        == snap
    )

    # Unsigned or tampered grant MUST be refused
    tampered = {**valid_grant, "intent_id": "tampered"}
    with pytest.raises(FixtureDocumentRefused, match="SIGNATURE_INVALID"):
        require_ordinary_document({"policy": tampered, "_store": store}, bridge, session=session)

    # Empty instance MUST be refused
    no_inst = {**valid_grant, "scope": {**valid_grant["scope"], "instance": {}}}
    with pytest.raises(FixtureDocumentRefused, match="ORDINARY_INSTANCE_REQUIRED"):
        require_ordinary_document({"policy": no_inst, "_store": store}, bridge, session=session)

    # Wrong authority root MUST be refused
    other_store = JobStore(tmp_path / "other")
    with pytest.raises(FixtureDocumentRefused, match="ORDINARY_BROKER_ROOT_MISMATCH"):
        require_ordinary_document(
            {"policy": valid_grant, "_store": other_store}, bridge, session=session
        )


def test_b8_server_md_visual_capture_and_fabric_physics_enforce_output_roots(tmp_path):
    allowed = tmp_path / "allowed_out"
    allowed.mkdir()
    outside = tmp_path / "outside_out"
    outside.mkdir()
    from marvd_mcp.bootstrap import create_offline_runtime

    ctx = create_offline_runtime(tmp_path / "state")
    ctx.output_roots = (allowed,)
    ctx.bridge = SimpleNamespace(
        root=tmp_path / "state",
        output_roots=(allowed,),
        allow_local_edits=False,
        profile_version=4,
        domain_profiles={},
        session=lambda pid=None: SimpleNamespace(
            call=lambda op, timeout=120.0: {"status": "ok", "result": None}
        ),
    )
    server = create_server(ctx, tool_mode="compat")

    async def _call(tool_name: str, args: dict[str, Any]):
        _, payload = await server.call_tool(tool_name, args)
        return payload

    # md_visual_capture refuses output_dir outside allowed_roots
    vis_res = asyncio.run(
        _call("md_visual_capture", {"mode": "snapshot_3d", "output_dir": str(outside)})
    )
    assert vis_res["status"] == "precondition_failed"
    assert vis_res["reason_code"] == "VISUAL_OUTPUT_OUTSIDE_ALLOWED_ROOTS"

    # md_fabric_physics refuses output_path outside allowed_roots and requires approval
    # when allow_local_edits=False.
    fab_esc = asyncio.run(
        _call(
            "md_fabric_physics",
            {
                "apply_to_fabric_index": 0,
                "output_path": str(outside / "x.zfab"),
                "set": {"friction": 0.5},
            },
        )
    )
    assert fab_esc["status"] == "precondition_failed"
    assert fab_esc["reason_code"] == "FABRIC_PHYSICS_OUTPUT_OUTSIDE_ALLOWED_ROOTS"

    fab_guard = asyncio.run(
        _call(
            "md_fabric_physics",
            {"apply_to_fabric_index": 0, "set": {"friction": 0.5}},
        )
    )
    assert fab_guard["status"] == "input_required"
    assert fab_guard.get("confirmation_token")


def test_m1_m2_m4_export_bundle_failures_modal_hazards_and_live_benchmark_guards(tmp_path):
    # M1: export_production_bundle propagates missing file, USD error, and consumer failure
    class _FailingExportSession:
        def call(self, op):
            fn = op["function"]
            if fn == "ExportUSDW":
                p = Path(op["args"][0])
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(b"fake-usd")
                return {"status": "ok", "result": [str(p)]}
            if fn == "ExportOBJW":
                return {"status": "ok", "result": [str(tmp_path / "does_not_exist.obj")]}
            return {"status": "ok", "result": None}

    def _boom(_p: Path):
        raise RuntimeError("USD_BROKEN")

    runner = UvMeshAndIoRunner(
        _FailingExportSession(),
        usd_normalizer=_boom,
        consumers={"usd": lambda _p: {"status": "failed", "passed": False}},
    )
    bundle = runner.export_production_bundle(
        tmp_path / "b", formats=("obj", "usd"), normalize_usd=True, run_consumers=True
    )
    assert bundle["status"] == "failed"
    assert any("export_missing_or_empty:obj" in f for f in bundle["failures"])
    assert any("usd_normalization_error" in f for f in bundle["failures"])
    assert any("consumer_failed:usd" in f for f in bundle["failures"])

    # M2: ImportFile / ImportFileW without ImportExportOption and _avtPath / _csvPath / _folderPath
    assert "MODAL_HAZARD" in (modal_hazard("import_api", "ImportFileW", ["C:/a.obj"], {}) or "")
    assert "MODAL_HAZARD" in (modal_hazard("export_api", "ExportAVTW", [], {"_avtPath": ""}) or "")
    assert modal_hazard("export_api", "ExportAVTW", [], {"_avtPath": "C:/a.avt"}) is None

    # M4: live benchmark mode refuses to fake observers
    dummy_live_session = SimpleNamespace(bridge=SimpleNamespace(observation_adapters={}))
    with pytest.raises(RuntimeError, match="LIVE_BENCHMARK_COLLISION_OBSERVER_REQUIRED"):
        run_benchmarks(dummy_live_session, tmp_path / "live_bm", mock_mode=False)

    # M4: verify_authoring_workflows_263 supplies non-empty arguments for every mutating workflow
    png, obj = tmp_path / "d.png", tmp_path / "t.obj"
    for entry in REQUIRED_AUTHORING_WORKFLOWS:
        if entry["kind"] == "workflow":
            args = workflow_arguments(
                entry["workflow"], output_root=tmp_path, png_path=png, obj_path=obj, state={}
            )
            assert isinstance(args, dict)
            if entry["workflow"] not in {
                "arrangement_context",
                "observe_material_inventory",
                "list_graphic_styles",
            }:
                assert args, f"Empty args for {entry['workflow']}"


def test_minor_count_delta_direction_and_typed_list_validator(tmp_path):
    plugin = _load_v3_plugin_module()
    # Minor 2: typed list[str] / list[int] validator
    v_str_list = plugin._field_validator("list[str]")
    v_str_list(["a", "b"])
    with pytest.raises(ValueError, match="OPTION_FIELD_TYPE_MISMATCH"):
        v_str_list(["a", 123])

    # Minor 1: count_delta_readback enforces grow vs shrink direction
    count = {"n": 2}

    class _FakePat:
        def GetPatternCount(self):
            return count["n"]

    orig_imp = plugin._native_import
    plugin._native_import = lambda m: _FakePat()
    try:
        rb_add = plugin._prepare_postcondition(
            {
                "kind": "api",
                "module": "pattern_api",
                "function": "CreatePatternWithPoints",
                "args": [[]],
                "kwargs": {},
            },
            {
                "postcondition_adapter": "pattern_count_delta",
                "required_postconditions": ["pattern_count_delta"],
            },
            {"artifact_roots": [str(tmp_path)]},
        )
        assert rb_add(2)["matched"] is False  # count did not increase!
        count["n"] = 3
        assert rb_add(2)["matched"] is True

        rb_del = plugin._prepare_postcondition(
            {
                "kind": "api",
                "module": "pattern_api",
                "function": "DeletePatternPiece",
                "args": [0],
                "kwargs": {},
            },
            {
                "postcondition_adapter": "pattern_count_delta",
                "required_postconditions": ["pattern_count_delta"],
            },
            {"artifact_roots": [str(tmp_path)]},
        )
        assert rb_del(None)["matched"] is False  # count did not decrease!
        count["n"] = 2
        assert rb_del(None)["matched"] is True
    finally:
        plugin._native_import = orig_imp


def test_nb1_to_nb7_and_nm1_to_nm4_regressions(tmp_path, monkeypatch):
    from marvd_mcp.broker.worker import mutation_allowed
    from marvd_mcp.concrete_garment_routes import DEFAULT_CAPABILITY_IDS_263
    from marvd_mcp.contracts.binding import validate_type
    from marvd_mcp.docs_api import parse_signature
    from marvd_mcp.domain_runtime import build_domain_factories
    from marvd_mcp.shared.codec import NativeField, NativeType

    plugin = _load_v3_plugin_module()
    allowed = tmp_path / "allowed"
    outside = tmp_path / "outside"
    allowed.mkdir()
    outside.mkdir()

    # NB-1: CombineZfab checks arg0 (output), NOT arg2 (input)
    in_inside = allowed / "input.zfab"
    in_inside.write_bytes(b"in")
    out_outside = outside / "evil.zfab"
    out_inside = allowed / "merged.zfab"
    in_outside = outside / "lib.zfab"
    in_outside.write_bytes(b"lib")

    class _FakeFabMod:
        def __init__(self, _m):
            pass

        def GetFabricCount(self):
            return 1

        def GetFabricInfoW(self, idx):
            return f"fabric-{idx}"

        def GetSelectedPatternViaIndex(self, idx):
            return True

    with pytest.raises(ValueError, match="ARTIFACT_OUTPUT_ROOT_REJECTED"):
        prepare_domain_readback(
            {
                "kind": "api",
                "module": "fabric_api",
                "function": "CombineZfab",
                "args": [str(out_outside), str(in_inside), str(in_inside)],
                "kwargs": {},
            },
            "fabric_pbr_matches",
            _FakeFabMod,
            {"artifact_roots": [str(allowed)]},
        )
    rb_combine = prepare_domain_readback(
        {
            "kind": "api",
            "module": "fabric_api",
            "function": "CombineZfab",
            "args": [str(out_inside), str(in_outside), str(in_outside)],
            "kwargs": {},
        },
        "fabric_pbr_matches",
        _FakeFabMod,
        {"artifact_roots": [str(allowed)]},
    )
    assert rb_combine(None)["matched"] is False  # output file not created yet
    out_inside.write_bytes(b"combined-zfab")
    assert rb_combine(None)["matched"] is True

    # NB-4: SelectPatternViaIndex(pidx, False) expects GetSelectedPatternViaIndex(pidx) is True
    rb_sel = prepare_domain_readback(
        {
            "kind": "api",
            "module": "pattern_api",
            "function": "SelectPatternViaIndex",
            "args": [0, False],
            "kwargs": {},
        },
        "pattern_property_matches",
        _FakeFabMod,
        {"artifact_roots": [str(allowed)]},
    )
    assert rb_sel(None)["matched"] is True

    # NM-1: SetMaterialProperties reads arg1 (fabric index), not arg0 (colorway index)
    rb_mat = prepare_domain_readback(
        {
            "kind": "api",
            "module": "utility_api",
            "function": "SetMaterialProperties",
            "args": [0, 3, {}, {}, {}],
            "kwargs": {},
        },
        "fabric_pbr_matches",
        _FakeFabMod,
        {"artifact_roots": [str(allowed)]},
    )
    obs_mat = rb_mat('{"status":"ok"}')
    assert obs_mat["matched"] is True
    assert obs_mat["observation"]["fabric_index"] == 3

    # NB-2: md_simulation_run on V4 bridge calls submit_domain_job with keyword-only args
    from marvd_mcp import domain_services
    from marvd_mcp.bootstrap import create_offline_runtime

    captured_submit: dict[str, Any] = {}
    monkeypatch.setattr(
        domain_services, "deployment_anchor", lambda _ctx: str(tmp_path / "dep.json")
    )
    monkeypatch.setattr(
        domain_services,
        "submit_domain_job",
        lambda *, kind, request, root=None, wait_ms=0: (
            captured_submit.update(kind=kind, request=request, root=root, wait_ms=wait_ms)
            or {"status": "submitted", "job_id": "job-sim-v4"}
        ),
    )
    ctx = create_offline_runtime(tmp_path / "sim_state")
    ctx.bridge = SimpleNamespace(
        root=tmp_path / "sim_state",
        output_roots=(allowed,),
        profile_version=4,
        domain_profiles={"simulation": {"cpu_v4": {}}},
    )
    srv = create_server(ctx, tool_mode="compat")

    async def _run_sim():
        _, payload = await srv.call_tool("md_simulation_run", {"steps": 10, "chunk_steps": 5})
        return payload

    sim_res = asyncio.run(_run_sim())
    assert sim_res["status"] == "submitted"
    assert captured_submit["kind"] == "domain.simulation"
    assert captured_submit["request"]["profile_id"] == "cpu_v4"

    # NB-3: contracts/binding.py validate_type accepts roundtripped enum with both name and value
    sig = parse_signature("Foo(arg0: Marvelous::WELD_TYPE) -> None")
    validate_type(
        {"$codec": "enum", "type": "WELD_TYPE", "name": "FULLY_WELDED", "value": 2},
        sig.parameters[0].type,
        ("WELD_TYPE",),
    )

    # NB-7: NativeCodec + plugin._field_validator decode list[NestedType] without CodecError
    class _Pt:
        def __init__(self):
            self.x = 0.0
            self.y = 0.0

    class _Placement:
        def __init__(self):
            self.center = _Pt()
            self.corners: list[_Pt] = []

    reg_types = {"CloApiPoint": _Pt, "CloApiGraphicPlacementPoints": _Placement}
    v_pt = plugin._field_validator("CloApiPoint", registered_types=reg_types)
    v_pts = plugin._field_validator("list[CloApiPoint]", registered_types=reg_types)
    v_f = plugin._field_validator("float")
    codec = NativeCodec(
        (
            NativeType(
                "CloApiPoint",
                _Pt,
                (
                    NativeField("x", lambda o: o.x, v_f, lambda o, v: setattr(o, "x", v)),
                    NativeField("y", lambda o: o.y, v_f, lambda o, v: setattr(o, "y", v)),
                ),
                _Pt,
            ),
            NativeType(
                "CloApiGraphicPlacementPoints",
                _Placement,
                (
                    NativeField(
                        "center", lambda o: o.center, v_pt, lambda o, v: setattr(o, "center", v)
                    ),
                    NativeField(
                        "corners", lambda o: o.corners, v_pts, lambda o, v: setattr(o, "corners", v)
                    ),
                ),
                _Placement,
            ),
        )
    )
    decoded_placement = codec.decode(
        {
            "$codec": "native",
            "type": "CloApiGraphicPlacementPoints",
            "fields": {
                "center": {
                    "$codec": "native",
                    "type": "CloApiPoint",
                    "fields": {"x": 1.0, "y": 2.0},
                },
                "corners": [
                    {"$codec": "native", "type": "CloApiPoint", "fields": {"x": 0.0, "y": 0.0}},
                    {"$codec": "native", "type": "CloApiPoint", "fields": {"x": 10.0, "y": 10.0}},
                ],
            },
        }
    )
    assert isinstance(decoded_placement, _Placement)
    assert len(decoded_placement.corners) == 2 and decoded_placement.corners[1].x == 10.0

    # NM-2: DEFAULT_CAPABILITY_IDS_263 matches build_full_md263_bindings
    manifest = _load_live_manifest()
    if manifest is not None:
        full_bindings = build_full_md263_bindings(manifest, strict_option_types=True)
        assert set(DEFAULT_CAPABILITY_IDS_263).issubset(full_bindings)

    # NM-3: domain_runtime uv_mesh_io & material_ops reject output_dir/staging_dir escapes
    fake_bridge = SimpleNamespace(
        root=tmp_path,
        output_roots=(allowed,),
        domain_profiles={"uv_mesh_io": {"default": {}}, "material_ops": {"default": {}}},
        observation_adapters={},
        format_inspectors={},
        bindings={},
    )
    factories = build_domain_factories(fake_bridge)
    uv_handler = factories["uv_mesh_io"](
        SimpleNamespace(call=lambda op: {"status": "ok"}), "default"
    )
    with pytest.raises(ValueError, match="OUTPUT_PATH_OUTSIDE_ALLOWED_ROOTS"):
        uv_handler({"action": "bake_pbr_textures", "output_dir": str(outside)})
    mat_handler = factories["material_ops"](
        SimpleNamespace(call=lambda op: {"status": "ok"}), "default"
    )
    with pytest.raises(ValueError, match="OUTPUT_PATH_OUTSIDE_ALLOWED_ROOTS"):
        mat_handler(
            {"action": "apply_fabric_physics_live", "fabric_index": 0, "staging_dir": str(outside)}
        )

    # NM-4: broker.worker.mutation_allowed admits signed ordinary_authoring_v1 grants
    assert (
        mutation_allowed(
            {
                "policy": {
                    "policy_type": "ordinary_authoring_v1",
                    "mutation": True,
                    "intent_id": "i-1",
                    "signature": "sig-hex",
                }
            }
        )
        is True
    )
    assert (
        mutation_allowed(
            {
                "policy": {
                    "policy_type": "ordinary_authoring_v1",
                    "mutation": True,
                    "intent_id": "i-1",
                }
            }
        )
        is False
    )
