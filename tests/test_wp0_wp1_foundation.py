"""Offline unit tests for WP-0, WP-1A, and WP-1B foundation deliverables."""

from __future__ import annotations

import enum
import json
from types import SimpleNamespace

import pytest

from marvd_mcp.broker.authoring import issue_v4_authoring_grant, validate_v4_authoring_grant
from marvd_mcp.broker.fixture_document import (
    FixtureDocumentRefused,
    require_ordinary_document,
    require_project_document,
)
from marvd_mcp.contracts import runtime_fingerprint
from marvd_mcp.contracts.binding import validate_type
from marvd_mcp.docs_api import parse_type
from marvd_mcp.modal_hazards import modal_hazard
from marvd_mcp.native_motion_profiles import (
    install_observed_settling_lifecycle_profile,
    validate_simulation_continuity_receipt,
)
from marvd_mcp.sdk_binding_builder import BindingSpec, build_verified_bindings
from marvd_mcp.shared.api_returns import evaluate_api_return
from marvd_mcp.shared.codec import (
    CodecError,
    NativeCodec,
    NativeEnum,
    NativeField,
    NativeType,
    digest,
)
from marvd_mcp.shared.graphic_catalog import GRAPHIC_FACE_MAPPINGS, graphic_face
from marvd_mcp.shared.native_dto import DTO_FIELDS, serialize
from marvd_mcp.tool_surface import (
    AUTHORING_TOOLS,
    QUALIFIED_AUTHORING_TOOLS,
    QUALIFIED_TOOLS,
    tool_visible,
)
from scripts.probe_263_sim_continuity import build_continuity_receipt, compute_obj_mesh_delta
from scripts.verify_authoring_workflows_263 import REQUIRED_AUTHORING_WORKFLOWS, verification_plan


def _sample_runtime():
    return {
        "md_build": "2026.1.263.59265",
        "python_abi": "cpython-311",
        "plugin_hash": "a" * 64,
        "option_types": [
            {"name": "VideoExportOption", "fields": [{"name": "fps"}, {"name": "width"}]}
        ],
        "modules": {
            "export_api": {
                "functions": [
                    {
                        "name": "ExportAnimationVideoW",
                        "signatures": [
                            "ExportAnimationVideoW(arg0: str, "
                            "arg1: Marvelous::VideoExportOption) -> str"
                        ],
                    }
                ]
            }
        },
    }


def test_wp0_continuity_delta_receipt_and_lifecycle_installation():
    obj_a = "v 0.0 0.0 0.0\nv 10.0 0.0 0.0\nv 0.0 10.0 0.0\nf 1 2 3\n"
    obj_b = "v 0.0 0.0 0.01\nv 10.0 0.0 0.0\nv 0.0 10.0 0.0\nf 1 2 3\n"
    comp = compute_obj_mesh_delta(obj_a, obj_b, tolerance_mm=0.05)
    assert comp["passed"] is True
    assert comp["same_vertex_count"] is True
    assert comp["same_face_topology"] is True
    assert comp["max_delta_mm"] == pytest.approx(0.01)

    comp_fail = compute_obj_mesh_delta(obj_a, obj_b, tolerance_mm=0.005)
    assert comp_fail["passed"] is False

    runtime = _sample_runtime()
    fp = runtime_fingerprint(runtime)
    receipt = build_continuity_receipt(
        runtime_fingerprint=fp,
        md_build="2026.1.263.59265",
        fixture_path="C:/fixtures/ref.zprj",
        fixture_sha256="b" * 64,
        comparison=comp,
    )
    validated = validate_simulation_continuity_receipt(receipt, runtime=runtime)
    assert validated["passed"] is True

    # Tampering fails closed
    tampered = {**receipt, "max_delta_mm": 0.0}
    with pytest.raises(ValueError, match="SIMULATION_CONTINUITY_RECEIPT_TAMPERED"):
        validate_simulation_continuity_receipt(tampered, runtime=runtime)

    # Wrong runtime fingerprint fails closed
    bad_rt = {**runtime, "md_build": "2026.1.149.58486"}
    with pytest.raises(ValueError, match="SIMULATION_CONTINUITY_RECEIPT_UNQUALIFIED"):
        validate_simulation_continuity_receipt(receipt, runtime=bad_rt)

    # Profile wiring installs observed_settling_lifecycle with collision_observer
    bindings = {
        "api.utility_api.Simulate": {},
        "api.utility_api.GetSimulationQuality": {},
        "api.utility_api.SetSimulationQuality": {},
        "api.export_api.ExportOBJW": {},
        "workflow.checkpoint": {},
    }
    profiles = {"export": {"obj_export": {}}, "simulation": {}}
    install_observed_settling_lifecycle_profile(runtime, bindings, profiles, receipt)
    installed = profiles["simulation"]["observed_settling_lifecycle"]
    assert installed["profile"]["mode"] == "observed_settling"
    assert installed["profile"]["continuity_verified"] is True
    assert installed["collision_observer"] == "signed_avatar_surface_and_self_collision"


def test_wp1a_unified_tool_surface_exposes_authoring_and_visual_in_v4():
    for name in QUALIFIED_AUTHORING_TOOLS | QUALIFIED_TOOLS | {"md_visual_capture"}:
        assert tool_visible(name, mode="core", runtime="v4", qualified=True) is True
    for legacy_only in AUTHORING_TOOLS - QUALIFIED_AUTHORING_TOOLS:
        assert tool_visible(legacy_only, mode="core", runtime="v4", qualified=True) is False
        assert (
            tool_visible(legacy_only, mode="core", runtime="windows_legacy", qualified=False)
            is True
        )
        assert tool_visible(legacy_only, mode="compat", runtime="v4", qualified=True) is True
    assert tool_visible("md_visual_capture", mode="core", runtime="windows_legacy", qualified=False)


def test_wp1a_modal_hazards_cover_v2_and_v4_envelopes():
    assert "MODAL_HAZARD_UI_DIALOG_FORBIDDEN" in modal_hazard(
        "utility_api", "DisplayMessageBoxW", ["hi"], {}
    )
    assert "MODAL_HAZARD_EMPTY_EXPORT_PATH" in modal_hazard(
        "export_api", "ExportSnapshot3DW", [], {}
    )
    assert "MODAL_HAZARD_EMPTY_EXPORT_PATH" in modal_hazard(
        "export_api", "ExportSnapshot3DW", [""], {}
    )
    assert modal_hazard("export_api", "ExportSnapshot3DW", ["C:/out/s.png"], {}) is None

    assert modal_hazard("export_api", "ExportTurntableImages", [8], {}) is None
    assert "MODAL_HAZARD_MISSING_TURNTABLE_PATH" in modal_hazard(
        "export_api", "ExportTurntableImages", [], {}
    )
    assert "MODAL_HAZARD_MISSING_TURNTABLE_PATH" in modal_hazard(
        "export_api", "ExportTurntableImages", ["", 8], {}
    )
    assert "MODAL_HAZARD_MISSING_TURNTABLE_PATH" in modal_hazard(
        "export_api", "ExportTurntableImagesW", ["", 8], {}
    )
    assert "MODAL_HAZARD_MISSING_USD_OPTIONS" in modal_hazard(
        "export_api", "ExportUSDW", ["C:/out/a.usd", {"$type": "ImportExportOption"}], {}
    )
    v4_ie = {"$codec": "native", "type": "ImportExportOption", "fields": {}}
    v4_usd = {"$codec": "native", "type": "ExportUSDOption", "fields": {}}
    assert modal_hazard("export_api", "ExportUSDW", ["C:/out/a.usd", v4_ie, v4_usd], {}) is None
    assert "MODAL_HAZARD_MISSING_IMPORT_OPTION_OR_PATH" in modal_hazard(
        "import_api", "ImportOBJW", ["C:/in/a.obj"], {}
    )
    assert modal_hazard("import_api", "ImportOBJW", ["C:/in/a.obj", v4_ie], {}) is None
    assert "MODAL_HAZARD_SELF_OR_INVALID_PARTIAL_SEW" in modal_hazard(
        "pattern_api",
        "AddSeamlinePairGroupPartial",
        [0, 1, 0.8, 0.2, True, 1, 2, 0.0, 1.0, False],
        {},
    )
    tech_opt = {"$type": "ExportTechpackOption", "fields": {"m_bShowModalProgressBar": True}}
    assert "MODAL_HAZARD_PROGRESS_BAR_FLAG" in modal_hazard(
        "export_api", "ExportTechpack", [tech_opt], {}
    )


def test_wp1a_v4_ordinary_authoring_grant_and_protected_original(tmp_path):
    secret = b"0123456789abcdef0123456789abcdef"
    (tmp_path / "secret.bin").write_bytes(secret)
    instance_dict = {"pid": 1234, "process_start_time": 100, "plugin_session_nonce": "nonce-1"}
    runtime = _sample_runtime()
    bridge = SimpleNamespace(
        root=tmp_path,
        config_sha256="c" * 64,
        bindings={"api.pattern_api.GetPatternCount": {}},
        output_roots=(tmp_path / "out",),
    )
    snapshot_val = {
        "instance": instance_dict,
        "document_id": "doc-1",
        "document_observation": {
            "document_generation": 2,
            "active_path": str(tmp_path / "user.zprj"),
        },
    }
    session = SimpleNamespace(
        bridge=bridge,
        instance=SimpleNamespace(to_dict=lambda: instance_dict),
        _runtime_snapshot=runtime,
        inspect=lambda: SimpleNamespace(value=snapshot_val),
    )
    grant = issue_v4_authoring_grant(
        bridge,
        intent_id="intent-abc",
        plan={"steps": ["edit"]},
        checkpoint_root=tmp_path / "ckpt",
        session=session,
        protected_original=tmp_path / "user.zprj",
        allow_in_place_overwrite=False,
    )
    validated = validate_v4_authoring_grant(
        grant,
        bridge=bridge,
        intent_id="intent-abc",
        plan={"steps": ["edit"]},
        observed_document_id="doc-1",
        observed_generation=2,
    )
    assert validated["policy_type"] == "ordinary_authoring_v1"

    # Protected original path blocks in-place overwrite
    with pytest.raises(FixtureDocumentRefused, match="PROTECTED_ORIGINAL_OVERWRITE_REFUSED"):
        require_project_document({"policy": grant}, bridge, session=session)

    # Editing a non-protected copy succeeds without fixture_ref
    snapshot_val["document_observation"]["active_path"] = str(tmp_path / "working_copy.zprj")
    observed = require_ordinary_document({"policy": grant}, bridge, session=session)
    assert observed["document_id"] == "doc-1"


def test_wp1a_md263_face_mapping_and_17_workflow_manifest(tmp_path):
    assert "MD2026.1.263" in GRAPHIC_FACE_MAPPINGS
    assert graphic_face("both", "MD2026.1.263") == 0
    assert graphic_face("front", "MD2026.1.263") == 1
    assert graphic_face("back", "MD2026.1.263") == 2
    plan = verification_plan(tmp_path)
    assert plan["workflow_count"] == 17
    assert len(REQUIRED_AUTHORING_WORKFLOWS) == 17


def test_wp1b_nested_apitypes_and_enum_codec_and_return_rules():
    class EdgeOrigin(enum.IntEnum):
        TOP = 0
        BOTTOM = 1

    class InnerOpts:
        def __init__(self):
            self.origin = EdgeOrigin.TOP
            self.width = 12.0

    class OuterOpts:
        def __init__(self):
            self.inner = InnerOpts()
            self.enabled = True

    enum_reg = NativeEnum("ButtonPairEdgeOrigin", EdgeOrigin, dict(EdgeOrigin.__members__))
    inner_reg = NativeType(
        "InnerOpts",
        InnerOpts,
        (
            NativeField(
                "origin",
                lambda o: o.origin,
                lambda v: (
                    None
                    if (
                        isinstance(v, EdgeOrigin)
                        or (isinstance(v, dict) and v.get("$codec") == "enum")
                    )
                    else (_ for _ in ()).throw(ValueError("bad"))
                ),
                lambda o, v: setattr(o, "origin", v),
            ),
            NativeField(
                "width",
                lambda o: o.width,
                lambda v: None if type(v) is float else (_ for _ in ()).throw(ValueError("bad")),
                lambda o, v: setattr(o, "width", v),
            ),
        ),
        InnerOpts,
    )
    outer_reg = NativeType(
        "OuterOpts",
        OuterOpts,
        (
            NativeField(
                "inner",
                lambda o: o.inner,
                lambda v: (
                    None
                    if (
                        isinstance(v, InnerOpts)
                        or (isinstance(v, dict) and v.get("$codec") == "native")
                    )
                    else (_ for _ in ()).throw(ValueError("bad"))
                ),
                lambda o, v: setattr(o, "inner", v),
            ),
            NativeField(
                "enabled",
                lambda o: o.enabled,
                lambda v: None if type(v) is bool else (_ for _ in ()).throw(ValueError("bad")),
                lambda o, v: setattr(o, "enabled", v),
            ),
        ),
        OuterOpts,
    )
    codec = NativeCodec((inner_reg, outer_reg), (enum_reg,))
    wire = {
        "$codec": "native",
        "type": "OuterOpts",
        "fields": {
            "enabled": False,
            "inner": {
                "$codec": "native",
                "type": "InnerOpts",
                "fields": {
                    "origin": {
                        "$codec": "enum",
                        "type": "ButtonPairEdgeOrigin",
                        "name": "BOTTOM",
                    },
                    "width": 15.5,
                },
            },
        },
    }
    decoded = codec.decode(wire)
    assert isinstance(decoded, OuterOpts)
    assert decoded.enabled is False
    assert isinstance(decoded.inner, InnerOpts)
    assert decoded.inner.origin is EdgeOrigin.BOTTOM
    assert decoded.inner.width == 15.5

    encoded = codec.encode(decoded)
    assert encoded["fields"]["inner"]["fields"]["origin"] == {
        "$codec": "enum",
        "type": "ButtonPairEdgeOrigin",
        "name": "BOTTOM",
        "value": 1,
    }

    # Unknown enum member rejected before construction
    bad_enum = {
        "$codec": "enum",
        "type": "ButtonPairEdgeOrigin",
        "name": "UNKNOWN",
    }
    with pytest.raises(CodecError, match="Unknown native enum member"):
        codec.decode(bad_enum)

    # validate_type strips Marvelous:: and accepts both native and enum codecs
    validate_type(
        {"$codec": "native", "type": "VideoExportOption", "fields": {"fps": 30}},
        parse_type("Marvelous::VideoExportOption"),
        ("VideoExportOption",),
    )
    validate_type(
        {"$codec": "enum", "type": "CloApiAnchorPoint", "name": "CLOAPI_ANCHOR_CENTER"},
        parse_type("Marvelous::CloApiAnchorPoint"),
        ("CloApiAnchorPoint",),
    )

    # Return rules
    assert evaluate_api_return(0, "SeamlineResultCode") == {
        "api_outcome": "success",
        "reason_code": None,
    }
    assert evaluate_api_return(5, "SeamlineResultCode") == {
        "api_outcome": "failed",
        "reason_code": "SEAMLINE_PAIR_ERROR_RATIO_OUT_OF_RANGE",
    }
    assert evaluate_api_return([["C:/a.png", "C:/b.png"]], "NestedPathList") == {
        "api_outcome": "success",
        "reason_code": None,
    }
    assert evaluate_api_return(json.dumps({"placed": 5}), "JsonSuccessPayload") == {
        "api_outcome": "success",
        "reason_code": None,
    }
    assert evaluate_api_return(json.dumps({"success": False}), "JsonSuccessPayload") == {
        "api_outcome": "failed",
        "reason_code": "API_REPORTED_FAILURE",
    }

    # DTO_FIELDS coverage
    for expected_type in (
        "MaterialPropertyOptions",
        "RenderPropertyOptions",
        "RenderImageVideoOptions",
        "VideoExportOption",
        "WindControllerOptions",
        "ButtonPairPlacementOption",
        "ObjRegisterOptions",
        "TransformOptions",
    ):
        assert expected_type in DTO_FIELDS
    assert serialize({"ok": True}) == {"ok": True}


def test_sdk_binding_builder_strict_verbatim_signature_enforcement():
    runtime = _sample_runtime()
    specs = (
        BindingSpec(
            module="export_api",
            function="ExportAnimationVideoW",
            signature="ExportAnimationVideoW(arg0: str, arg1: Marvelous::VideoExportOption) -> str",
            effects=("scene_read", "file_write"),
            return_rule="NonEmptyPath",
            option_fields={"VideoExportOption": {"fps": "int", "width": "int"}},
        ),
    )
    built = build_verified_bindings(runtime, specs, profile_id="visual", strict_option_types=True)
    rec = built["api.export_api.ExportAnimationVideoW"]
    assert rec["contract_sha256"] == digest(
        {k: v for k, v in rec.items() if k != "contract_sha256"}
    )

    bad_spec = (
        BindingSpec(
            module="export_api",
            function="ExportAnimationVideoW",
            signature="ExportAnimationVideoW(arg0: int) -> str",
            effects=("scene_read",),
            return_rule="NonEmptyPath",
        ),
    )
    with pytest.raises(ValueError, match="RUNTIME_SIGNATURE_UNRESOLVED"):
        build_verified_bindings(runtime, bad_spec, profile_id="visual")
