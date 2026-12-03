"""Unit tests for WP-4: Partial Sewing, Connectivity, Seamtaping & Topstitching."""

from __future__ import annotations

import enum
import json
from pathlib import Path
from typing import Any

import pytest

from marvd_mcp.adapters.sewing_ops import (
    SEAMLINE_RESULT_NAMES,
    SewingOpsError,
    build_topstitch_line_payload,
    decode_seamline_result,
    parse_connectivity_json,
    validate_partial_seam_request,
    validate_seamtaping_request,
)
from marvd_mcp.contracts import runtime_fingerprint, validate_type
from marvd_mcp.docs_api import parse_signature, parse_type
from marvd_mcp.sdk_binding_builder import BindingSpec, build_verified_bindings
from marvd_mcp.sewing_ops_bindings import (
    CLO_API_ANCHOR_POINT_ENUM,
    SEAMLINE_PAIR_GROUP_RESULT_ENUM,
    SEWING_OPS_SPECS,
    sewing_ops_bindings,
)
from marvd_mcp.shared.codec import NativeCodec, NativeEnum, NativeField, NativeType, digest
from marvd_mcp.workflows.sewing_ops import SewingAndTopstitchRunner

MANIFEST_CACHE_PATH = Path(
    r"C:\Users\lufth\AppData\Local\MarvD\capture-20261202-8304\01-runtime_manifest.response.json"
)


def _synthetic_263_runtime_from_specs(specs: tuple[BindingSpec, ...]) -> dict[str, Any]:
    """Build a realistic pybind11-formatted runtime manifest fallback for CI."""
    grouped: dict[str, dict[str, list[str]]] = {}
    for spec in specs:
        grouped.setdefault(spec.module, {}).setdefault(spec.function, []).append(spec.signature)
    modules: dict[str, Any] = {}
    for mod_name, fn_map in grouped.items():
        funcs = []
        for fn_name, sigs in fn_map.items():
            if len(sigs) > 1:
                formatted = [f"{fn_name}(*args, **kwargs)"] + [
                    f"{i + 1}. {sig}" for i, sig in enumerate(sigs)
                ]
            else:
                formatted = list(sigs)
            funcs.append({"name": fn_name, "signatures": formatted})
        modules[mod_name] = {"available": True, "functions": funcs}
    option_types = [
        {"name": "CloApiPoint", "fields": ["x", "y"]},
        {"name": "CloApiLine", "fields": ["end", "lineNumber", "start"]},
        {"name": "CloApiRgba", "fields": ["A", "B", "G", "R"]},
        {
            "name": "CloApiAnchorPoint",
            "fields": [*CLO_API_ANCHOR_POINT_ENUM, "name", "value"],
        },
        {
            "name": "SeamlinePairGroupResult",
            "fields": [*SEAMLINE_PAIR_GROUP_RESULT_ENUM, "name", "value"],
        },
    ]
    return {
        "md_build": "2026.1.263.59265",
        "python_abi": "cpython-311",
        "plugin_hash": "a" * 64,
        "modules": modules,
        "option_types": option_types,
    }


def _load_263_runtime() -> tuple[dict[str, Any], bool]:
    if MANIFEST_CACHE_PATH.is_file():
        raw = json.loads(MANIFEST_CACHE_PATH.read_text(encoding="utf-8"))
        rt = dict(raw["structuredContent"]["result"])
        rt.setdefault("md_build", "2026.1.263.59265")
        rt.setdefault("python_abi", "cpython-311")
        rt.setdefault("plugin_hash", "a" * 64)
        return rt, True
    return _synthetic_263_runtime_from_specs(SEWING_OPS_SPECS), False


class _FakeSewingSession:
    """Deterministic fake session tracking calls and simulating MD sewing/topstitch state."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.seam_count = 0
        self.seam_names: list[str] = []
        self.pattern_seams: dict[int, list[int]] = {0: [], 1: [], 2: []}
        self.line_lengths: dict[tuple[int, int | None, int], float] = {
            (0, None, 1): 200.0,
            (1, None, 2): 216.0,  # 1.08 ease ratio
            (2, 0, 0): 120.0,
            (0, None, 3): 120.0,
            (1, 0, 1): 125.0,
            (0, None, 0): 400.0,  # extreme mismatch vs 120mm (3.33x)
        }
        self.partial_return_code = 0
        self.connectivity_payload: dict[str, Any] = {
            "groups": [
                {
                    "groupId": "G0",
                    "patterns": [
                        {"patternIndex": 0, "patternName": "Front"},
                        {"patternIndex": 1, "patternName": "Sleeve"},
                    ],
                    "seamGroups": ["Seam_0"],
                },
                {
                    "groupId": "G1",
                    "patterns": [{"patternIndex": 2, "patternName": "Pocket"}],
                },
            ]
        }
        self.topstitch_lines = 1
        self.topstitch_distance = 0.0
        self.topstitch_width = 0.0
        self.topstitch_offset_index = 0
        self.topstitch_offset_value = 3.0
        self.topstitch_opacity = 100
        self.topstitch_z_offset = 0.0
        self.fail_readback_field: str | None = None

    def call(self, operation: dict[str, Any], *, timeout: float = 60.0) -> dict[str, Any]:
        self.calls.append(operation)
        fn = operation["function"]
        args = operation["args"]

        if fn == "GetLineLength":
            if len(args) == 2:
                return {"status": "ok", "value": self.line_lengths[(args[0], None, args[1])]}
            return {"status": "ok", "value": self.line_lengths[(args[0], args[1], args[2])]}
        if fn == "GetSeamlinePairGroupCount":
            return {"status": "ok", "value": self.seam_count}
        if fn == "GetSeamlinePairGroupNameW":
            return {"status": "ok", "value": self.seam_names[args[0]]}
        if fn == "GetSeamlinePairGroupListInPattern":
            return {"status": "ok", "value": list(self.pattern_seams.get(args[0], []))}
        if fn == "GetPatternGroupsBySeamlineConnectivity":
            return {"status": "ok", "value": json.dumps(self.connectivity_payload)}
        if fn == "AddSeamlinePairGroupPartial":
            if self.partial_return_code == 0:
                idx = self.seam_count
                self.seam_count += 1
                self.seam_names.append(f"Seam_{idx}")
                p_a = args[0]
                p_b = args[5] if len(args) in (10, 11) else args[6]
                self.pattern_seams.setdefault(p_a, []).append(idx)
                self.pattern_seams.setdefault(p_b, []).append(idx)
            return {"status": "ok", "value": self.partial_return_code}
        if fn == "AddSeamlinePairGroup":
            idx = self.seam_count
            self.seam_count += 1
            self.seam_names.append(f"Seam_{idx}")
            p_a = args[0]
            p_b = args[2] if len(args) in (6, 7) else args[3]
            self.pattern_seams.setdefault(p_a, []).append(idx)
            self.pattern_seams.setdefault(p_b, []).append(idx)
            return {"status": "ok", "value": True}
        if fn == "ExportPatternCPX":
            Path(args[0]).write_bytes(b"CPX_PLACEHOLDER")
            return {"status": "ok", "value": True}
        if fn in ("SetPatternPieceSeamtaping", "SetPatternPieceSametapingWidth"):
            return {"status": "ok", "value": None}
        if fn in ("AddSegmentTopstitch", "AddSeamlineTopstitch", "PlaceTopstitchOnInternalLine"):
            return {"status": "ok", "value": True}
        if fn == "SetTopStitchNumberOfLines":
            self.topstitch_lines = args[2]
            return {"status": "ok", "value": None}
        if fn == "GetTopStitchNumberOfLines":
            val = 99 if self.fail_readback_field == "number_of_lines" else self.topstitch_lines
            return {"status": "ok", "value": val}
        if fn == "SetTopStitchDistanceValue":
            self.topstitch_distance = args[2]
            return {"status": "ok", "value": None}
        if fn == "GetTopStitchDistanceValue":
            return {"status": "ok", "value": self.topstitch_distance}
        if fn == "SetTopStitchWidthValue":
            self.topstitch_width = args[2]
            return {"status": "ok", "value": None}
        if fn == "GetTopStitchWidthValue":
            return {"status": "ok", "value": self.topstitch_width}
        if fn == "SetTopStitchOffsetIndex":
            self.topstitch_offset_index = args[1]
            return {"status": "ok", "value": None}
        if fn == "GetTopStitchOffsetIndex":
            return {"status": "ok", "value": self.topstitch_offset_index}
        if fn == "GetTopStitchOffsetValue":
            return {"status": "ok", "value": self.topstitch_offset_value}
        if fn == "SetTopStitchOpacity":
            self.topstitch_opacity = args[2]
            return {"status": "ok", "value": None}
        if fn == "GetTopStitchOpacity":
            return {"status": "ok", "value": self.topstitch_opacity}
        if fn == "SetTopStitchColor":
            return {"status": "ok", "value": None if len(args) == 6 else True}
        if fn == "GetTopStitchColor":
            return {
                "status": "ok",
                "value": {"$type": "CloApiRgba", "fields": {"R": 255, "G": 200, "B": 0, "A": 255}},
            }
        if fn == "SetTopStitchName":
            return {"status": "ok", "value": None}
        if fn == "SetTopstitchStyleModelType":
            return {"status": "ok", "value": True}
        if fn == "SetPatternAssignedTopstitchZOffset":
            self.topstitch_z_offset = args[2]
            return {"status": "ok", "value": None}
        if fn == "GetPatternAssignedTopstitchZOffset":
            return {"status": "ok", "value": self.topstitch_z_offset}
        if fn == "GetPatternAssignedTopstitch":
            return {"status": "ok", "value": [{"styleIndex": "0", "segmentIndex": "1"}]}
        return {"status": "ok", "value": None}


def test_sewing_ops_bindings_match_263_runtime_manifest_strict():
    runtime, from_cache = _load_263_runtime()
    built = sewing_ops_bindings(runtime, profile_id="sewing_ops", strict_option_types=True)
    expected_fp = runtime_fingerprint(runtime)
    assert expected_fp is not None
    assert len(built) == len(SEWING_OPS_SPECS)

    # Verify unique API count (all WP-4 APIs + GetLineLength + CPX/topstitch getters)
    unique_fns = {(rec["module"], rec["function"]) for rec in built.values()}
    assert len(unique_fns) == 56

    for cap_id, rec in built.items():
        parsed = parse_signature(rec["signature"])
        assert parsed.status == "parsed", f"Unparsed signature for {cap_id}: {rec['signature']}"
        assert parsed.name == rec["function"]
        assert rec["runtime_fingerprint"] == expected_fp
        expected_sha = digest({k: v for k, v in rec.items() if k != "contract_sha256"})
        assert rec["contract_sha256"] == expected_sha

    # Verify all 3 overloads of AddSeamlinePairGroup & AddSeamlinePairGroupPartial
    for suffix in ("outline_outline", "outline_internal", "internal_internal"):
        full_rec = built[f"api.pattern_api.AddSeamlinePairGroup.{suffix}"]
        assert full_rec["return_rule"] == "BooleanSuccess"
        partial_rec = built[f"api.pattern_api.AddSeamlinePairGroupPartial.{suffix}"]
        assert partial_rec["return_rule"] == "SeamlineResultCode"
        assert "SeamlinePairGroupResult" in partial_rec["enum_types"]

    # Verify exact SDK typo Sametaping
    assert "api.pattern_api.SetPatternPieceSeamtaping" in built
    assert "api.pattern_api.SetPatternPieceSametapingWidth" in built
    assert "api.pattern_api.SetPatternPieceSeamtapingWidth" not in built

    # Verify PlaceTopstitchOnInternalLine DTO/enum schemas
    place_rec = built["api.utility_api.PlaceTopstitchOnInternalLine"]
    assert set(place_rec["option_fields"]) == {"CloApiPoint", "CloApiLine"}
    assert "CloApiAnchorPoint" in place_rec["enum_types"]

    # Fail-closed check: bad option field is rejected under strict_option_types=True
    bad_spec = (
        BindingSpec(
            module="utility_api",
            function="PlaceTopstitchOnInternalLine",
            signature=place_rec["signature"],
            effects=("scene_read", "scene_write"),
            return_rule="BooleanSuccess",
            option_fields={"CloApiPoint": {"x": "float", "bogus_field": "float"}},
        ),
    )
    with pytest.raises(ValueError, match="RUNTIME_OPTION_FIELDS_UNKNOWN"):
        build_verified_bindings(
            runtime, bad_spec, profile_id="sewing_ops", strict_option_types=True
        )

    # Confirm cache was used on this workstation when present
    if MANIFEST_CACHE_PATH.is_file():
        assert from_cache is True


def test_seamline_result_code_mapping_zero_success_and_error_enums():
    ok = decode_seamline_result(0)
    assert ok == {
        "ok": True,
        "code": 0,
        "enum_name": "SEAMLINE_PAIR_SUCCESS",
        "reason_code": None,
    }
    for code in range(1, 8):
        res = decode_seamline_result(code)
        assert res["ok"] is False
        assert res["code"] == code
        assert res["enum_name"] == SEAMLINE_RESULT_NAMES[code]
        assert res["reason_code"] == SEAMLINE_RESULT_NAMES[code]

    # Critical: Python bool False == 0 MUST NOT be accepted as SEAMLINE_PAIR_SUCCESS!
    bool_res = decode_seamline_result(False)
    assert bool_res["ok"] is False
    assert bool_res["reason_code"] == "RETURN_TYPE_MISMATCH"


def test_validate_partial_seam_guards_self_sew_intervals_and_ease_ratio():
    # Self-sew outline refused
    with pytest.raises(SewingOpsError) as exc_info:
        validate_partial_seam_request(0, 2, (0.0, 0.5), False, 0, 2, (0.5, 1.0), False)
    assert exc_info.value.reason_code == "MODAL_HAZARD_SELF_SEW"

    # Self-sew internal line refused
    with pytest.raises(SewingOpsError) as exc_info:
        validate_partial_seam_request(
            1, 0, (0.0, 1.0), False, 1, 0, (0.0, 1.0), True, internal_a=2, internal_b=2
        )
    assert exc_info.value.reason_code == "MODAL_HAZARD_SELF_SEW"

    # Invalid intervals refused
    for bad_iv in ((-0.1, 0.5), (0.2, 1.1), (0.5, 0.5), (0.8, 0.2)):
        with pytest.raises(SewingOpsError) as exc_info:
            validate_partial_seam_request(0, 1, bad_iv, False, 1, 2, (0.0, 1.0), False)
        assert exc_info.value.reason_code == "INVALID_PARTIAL_INTERVAL"

    # Arc-length ratio check: 200*0.5=100 vs 200*0.2=40 -> 2.5 > 1.35 refused unless gather_or_ease
    with pytest.raises(SewingOpsError) as exc_info:
        validate_partial_seam_request(
            0,
            1,
            (0.0, 0.5),
            False,
            1,
            2,
            (0.0, 0.2),
            False,
            length_a_mm=200.0,
            length_b_mm=200.0,
            allow_length_mismatch_ratio=1.35,
            gather_or_ease=False,
        )
    assert exc_info.value.reason_code == "SEAM_ARC_LENGTH_RATIO_EXCEEDED"

    # Same ratio allowed with gather_or_ease=True (emits warning)
    gathered = validate_partial_seam_request(
        0,
        1,
        (0.0, 0.5),
        False,
        1,
        2,
        (0.0, 0.2),
        False,
        length_a_mm=200.0,
        length_b_mm=200.0,
        allow_length_mismatch_ratio=1.35,
        gather_or_ease=True,
    )
    assert gathered["arc_length_ratio"] == pytest.approx(2.5)
    assert gathered["warnings"]

    # Side-swap canonicalization when only internal_a is specified -> outline_internal (11 args)
    swapped = validate_partial_seam_request(
        2, 0, (0.1, 0.9), True, 0, 3, (0.0, 1.0), False, internal_a=1, internal_b=None
    )
    assert swapped["overload"] == "outline_internal"
    assert swapped["swapped"] is True
    assert len(swapped["partial_args"]) == 11
    assert swapped["partial_args"][:5] == [0, 3, 0.0, 1.0, False]
    assert swapped["partial_args"][5:] == [2, 1, 0, 0.1, 0.9, True]


def test_parse_connectivity_json_and_topstitch_line_codec():
    raw_json = json.dumps(
        {
            "groups": [
                {
                    "groupId": "torso",
                    "patterns": [
                        {"patternIndex": 0, "patternName": "Front"},
                        {"patternIndex": 1, "patternName": "Back"},
                    ],
                    "seamGroups": ["Shoulder_R", "Side_R"],
                },
                {
                    "groupId": "loose",
                    "patterns": [{"patternIndex": 2, "patternName": "Belt"}],
                },
            ]
        }
    )
    parsed = parse_connectivity_json(raw_json)
    assert parsed["component_count"] == 2
    assert parsed["isolated_count"] == 1
    assert parsed["isolated_panels"] == [{"pattern_index": 2, "pattern_name": "Belt"}]
    assert parsed["seam_groups"] == ["Shoulder_R", "Side_R"]
    assert parsed["total_patterns_observed"] == 3

    with pytest.raises(SewingOpsError) as exc_info:
        parse_connectivity_json("{not valid json")
    assert exc_info.value.reason_code == "CONNECTIVITY_JSON_INVALID"

    # Build CloApiLine + CloApiAnchorPoint and verify against NativeCodec + validate_type
    payload = build_topstitch_line_payload(3, (10.0, 20.0), (110.0, 20.0), "CLOAPI_ANCHOR_UP")
    validate_type(payload["line"], parse_type("Marvelous::CloApiLine"), ("CloApiLine",))
    validate_type(
        payload["anchor"], parse_type("Marvelous::CloApiAnchorPoint"), ("CloApiAnchorPoint",)
    )

    class AnchorEnum(enum.IntEnum):
        CLOAPI_ANCHOR_UP = 1
        CLOAPI_ANCHOR_CENTER = 0

    class FakePoint:
        def __init__(self) -> None:
            self.x = 0.0
            self.y = 0.0

    class FakeLine:
        def __init__(self) -> None:
            self.lineNumber = 0
            self.start = FakePoint()
            self.end = FakePoint()

    codec = NativeCodec(
        (
            NativeType(
                "CloApiPoint",
                FakePoint,
                (
                    NativeField(
                        "x", lambda o: o.x, lambda v: None, lambda o, v: setattr(o, "x", v)
                    ),
                    NativeField(
                        "y", lambda o: o.y, lambda v: None, lambda o, v: setattr(o, "y", v)
                    ),
                ),
                FakePoint,
            ),
            NativeType(
                "CloApiLine",
                FakeLine,
                (
                    NativeField(
                        "lineNumber",
                        lambda o: o.lineNumber,
                        lambda v: None,
                        lambda o, v: setattr(o, "lineNumber", v),
                    ),
                    NativeField(
                        "start",
                        lambda o: o.start,
                        lambda v: None,
                        lambda o, v: setattr(o, "start", v),
                    ),
                    NativeField(
                        "end",
                        lambda o: o.end,
                        lambda v: None,
                        lambda o, v: setattr(o, "end", v),
                    ),
                ),
                FakeLine,
            ),
        ),
        (NativeEnum("CloApiAnchorPoint", AnchorEnum, dict(AnchorEnum.__members__)),),
    )
    decoded_line = codec.decode(payload["line"])
    decoded_anchor = codec.decode(payload["anchor"])
    assert decoded_line.lineNumber == 3
    assert (decoded_line.start.x, decoded_line.start.y) == (10.0, 20.0)
    assert (decoded_line.end.x, decoded_line.end.y) == (110.0, 20.0)
    assert decoded_anchor is AnchorEnum.CLOAPI_ANCHOR_UP

    with pytest.raises(SewingOpsError) as exc_info:
        build_topstitch_line_payload(0, (0.0, 0.0), (10.0, 0.0), "NOT_AN_ANCHOR")
    assert exc_info.value.reason_code == "INVALID_ANCHOR_POINT"

    with pytest.raises(SewingOpsError) as exc_info:
        build_topstitch_line_payload(0, (5.0, 5.0), (5.0, 5.0), "CLOAPI_ANCHOR_CENTER")
    assert exc_info.value.reason_code == "DEGENERATE_TOPSTITCH_LINE"


def test_sewing_and_topstitch_runner_end_to_end_workflows(tmp_path):
    session = _FakeSewingSession()
    runner = SewingAndTopstitchRunner(session)

    # 1. Partial outline-outline seam (sleeve cap ease 1.08x)
    res_oo = runner.sew_partial(
        0, 1, (0.0, 0.5), False, pattern_b=1, line_b=2, interval_b=(0.0, 0.5), rev_b=True
    )
    assert res_oo["status"] == "ok"
    assert res_oo["overload"] == "outline_outline"
    assert res_oo["result_code"] == 0
    assert res_oo["result_enum"] == "SEAMLINE_PAIR_SUCCESS"
    assert res_oo["delta"] == 1
    assert res_oo["shared_seam_groups"] == [0]

    # 2. Partial outline-internal seam (pocket to front internal line)
    res_oi = runner.sew_partial(
        0,
        3,
        (0.1, 0.9),
        False,
        pattern_b=2,
        line_b=0,
        interval_b=(0.1, 0.9),
        rev_b=False,
        internal_b=0,
    )
    assert res_oi["overload"] == "outline_internal"
    assert res_oi["after_count"] == 2

    # 3. Partial internal-internal seam
    res_ii = runner.sew_partial(
        2,
        0,
        (0.0, 1.0),
        False,
        pattern_b=1,
        line_b=1,
        interval_b=(0.0, 1.0),
        rev_b=False,
        internal_a=0,
        internal_b=0,
    )
    assert res_ii["overload"] == "internal_internal"
    assert res_ii["after_count"] == 3

    # 4. Partial seam error code propagation (5 == RATIO_OUT_OF_RANGE)
    session.partial_return_code = 5
    with pytest.raises(SewingOpsError) as exc_info:
        runner.sew_partial(0, 1, (0.0, 0.5), False, pattern_b=1, line_b=2, interval_b=(0.0, 0.5))
    assert exc_info.value.reason_code == "SEAMLINE_PAIR_ERROR_RATIO_OUT_OF_RANGE"
    session.partial_return_code = 0

    # 5. Full seam
    res_full = runner.sew_full(0, 1, False, pattern_b=1, line_b=2, rev_b=False)
    assert res_full["mode"] == "full"
    assert res_full["delta"] == 1

    # 6. Connectivity inspection without ExportPatternJSON (with CPX export)
    cpx_path = tmp_path / "topology.cpx"
    topo = runner.inspect_seam_topology(cpx_export_path=cpx_path)
    assert topo["uses_deprecated_pattern_json"] is False
    assert topo["seam_group_count"] == 4
    assert topo["cpx_exported"] is True
    assert cpx_path.is_file()
    assert not any(c["function"] == "ExportPatternJSON" for c in session.calls)

    # 7. Seamtaping with exact SDK Sametaping spelling
    tape = runner.apply_seamtaping(0, 1, enabled=True, width_mm=12.0)
    assert tape["width_api"] == "SetPatternPieceSametapingWidth"
    assert any(c["function"] == "SetPatternPieceSametapingWidth" for c in session.calls)
    with pytest.raises(SewingOpsError):
        validate_seamtaping_request(0, 1, enabled=True, width_mm=-1.0)

    # 8. Topstitch on segment, seamline, and internal_line
    ts_seg = runner.configure_and_apply_topstitch(
        0,
        target="segment",
        pattern_index=0,
        line_index=1,
        name="Twin Contrast",
        color_rgba=(255, 200, 0, 255),
        number_of_lines=2,
        distance_mm=3.0,
        width_mm=0.5,
        offset_index=1,
        opacity=95,
        segment_stitch_index=0,
        z_offset_mm=0.2,
    )
    assert ts_seg["status"] == "ok"
    assert ts_seg["readback"]["number_of_lines"] == 2
    assert ts_seg["readback"]["offset_value_mm"] == 3.0

    ts_seam = runner.configure_and_apply_topstitch(
        0, target="seamline", seamline_group_index=0, start_ratio=0.1, end_ratio=0.9
    )
    assert ts_seam["target"] == "seamline"

    ts_int = runner.configure_and_apply_topstitch(
        0,
        target="internal_line",
        pattern_index=0,
        internal_line_number=2,
        internal_start_xy=(0.0, 0.0),
        internal_end_xy=(150.0, 0.0),
        anchor_name="CLOAPI_ANCHOR_LEFT",
    )
    assert ts_int["target"] == "internal_line"

    # 9. Topstitch readback mismatch detection
    session.fail_readback_field = "number_of_lines"
    with pytest.raises(SewingOpsError) as exc_info:
        runner.configure_and_apply_topstitch(
            0, target="segment", pattern_index=0, line_index=1, number_of_lines=2
        )
    assert exc_info.value.reason_code == "TOPSTITCH_READBACK_MISMATCH"


def test_sewing_ops_synthetic_fallback_and_additional_edge_cases():
    # Synthetic CI fallback runtime compiles all WP-4 specs with strict_option_types=True
    synth_rt = _synthetic_263_runtime_from_specs(SEWING_OPS_SPECS)
    built = sewing_ops_bindings(synth_rt, strict_option_types=True)
    assert len(built) == len(SEWING_OPS_SPECS)

    # Symmetric arc-length guard catches side B much longer than side A too
    with pytest.raises(SewingOpsError) as exc_info:
        validate_partial_seam_request(
            0,
            1,
            (0.0, 1.0),
            False,
            1,
            2,
            (0.0, 1.0),
            False,
            length_a_mm=100.0,
            length_b_mm=180.0,
            allow_length_mismatch_ratio=1.35,
        )
    assert exc_info.value.reason_code == "SEAM_ARC_LENGTH_RATIO_EXCEEDED"

    # Connectivity parser handles list-of-lists and dict-map JSON shapes
    as_list = parse_connectivity_json(json.dumps([[0, 1], [2]]))
    assert as_list["component_count"] == 2
    assert as_list["isolated_count"] == 1
    assert as_list["isolated_panels"][0]["pattern_index"] == 2

    as_map = parse_connectivity_json(json.dumps({"compA": ["Front", "Back"], "compB": ["Collar"]}))
    assert as_map["component_count"] == 2
    assert as_map["isolated_panels"] == [{"pattern_index": None, "pattern_name": "Collar"}]

    # Color name & curved/extend topstitch modifiers work cleanly
    session = _FakeSewingSession()
    runner = SewingAndTopstitchRunner(session)
    res = runner.configure_and_apply_topstitch(
        0,
        target="segment",
        pattern_index=0,
        line_index=1,
        color_name="#FFAA00",
        segment_stitch_index=0,
        curved=True,
        curved_length=15,
        curved_right_angled=False,
        extend_start=True,
        extend_end=True,
    )
    assert res["status"] == "ok"
    called_fns = {c["function"] for c in session.calls}
    assert {
        "SetTopStitchColor",
        "SetPatternAssignedTopstitchCurved",
        "SetPatternAssignedTopstitchCurvedLength",
        "SetPatternAssignedTopstitchCurvedRightAngled",
        "SetPatternAssignedTopstitchExtendStart",
        "SetPatternAssignedTopstitchExtendEnd",
    } <= called_fns
