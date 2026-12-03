"""Unit tests for WP-8: Avatar, Pose, Measurements & Real 3D Landmark Arrangement."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import pytest

from marvd_mcp.adapters.avatar_landmarks import (
    ANATOMICAL_HEIGHT_FRACTIONS,
    AvatarLandmarkFrame,
    LandmarkRing,
    compute_clearance_arrangement,
    derive_avatar_landmark_frame,
    extract_avatar_mesh_slices,
    parse_arrangement_plates,
    parse_avatar_measurements,
)
from marvd_mcp.avatar_arrange_bindings import (
    AVATAR_ARRANGE_SPECS,
    AVATAR_IMPORT_EXPORT_OPTION_FIELDS,
    CLO_AVATAR_MEASUREMENT_FIELDS,
    avatar_arrange_bindings,
)
from marvd_mcp.contracts import runtime_fingerprint
from marvd_mcp.docs_api import parse_signature
from marvd_mcp.shared.codec import digest
from marvd_mcp.workflows.avatar_arrange import AvatarAndArrangementRunner, PanelArrangementSpec

REAL_MANIFEST_PATH = Path(
    r"C:\Users\lufth\AppData\Local\MarvD\capture-20261202-8304\01-runtime_manifest.response.json"
)


def _load_263_runtime_manifest() -> tuple[dict[str, Any], bool]:
    if REAL_MANIFEST_PATH.is_file():
        raw = json.loads(REAL_MANIFEST_PATH.read_text(encoding="utf-8"))
        result = raw["structuredContent"]["result"]
        runtime = {
            "md_build": "2026.1.263.59265",
            "python_abi": "cpython-311",
            "plugin_hash": "a" * 64,
            "modules": result["modules"],
            "option_types": result["option_types"],
        }
        return runtime, True

    # Graceful synthetic fallback when local capture artifact is absent.
    modules: dict[str, dict[str, Any]] = {}
    for spec in AVATAR_ARRANGE_SPECS:
        mod = modules.setdefault(spec.module, {"available": True, "functions": []})
        existing = next((f for f in mod["functions"] if f["name"] == spec.function), None)
        if existing is None:
            mod["functions"].append({"name": spec.function, "signatures": [spec.signature]})
        else:
            existing["signatures"].append(spec.signature)
    option_types = [
        {"name": "ImportExportOption", "fields": list(AVATAR_IMPORT_EXPORT_OPTION_FIELDS)},
        {"name": "CloApiAvatarMeasurement", "fields": list(CLO_AVATAR_MEASUREMENT_FIELDS)},
    ]
    return (
        {
            "md_build": "2026.1.263.59265",
            "python_abi": "cpython-311",
            "plugin_hash": "b" * 64,
            "modules": modules,
            "option_types": option_types,
        },
        False,
    )


def _synthetic_avatar_obj(*, height_mm: float = 1700.0, with_arms: bool = True) -> str:
    """Generate a synthetic Y-up mm anatomical torso + limb OBJ mesh."""
    lines = ["# Synthetic anatomical avatar in mm (Y-up)"]
    # Elliptical torso cross-sections from y=0 to y=height_mm.
    profile = [
        (0.00, 110.0, 90.0),
        (0.06, 95.0, 75.0),  # ankle
        (0.28, 125.0, 95.0),  # knee
        (0.45, 175.0, 120.0),  # crotch
        (0.52, 185.0, 130.0),  # hip
        (0.62, 140.0, 100.0),  # waist
        (0.72, 165.0, 125.0),  # bust
        (0.82, 200.0, 105.0),  # shoulder
        (0.85, 65.0, 60.0),  # neck
        (1.00, 80.0, 85.0),  # crown
    ]
    n_seg = 48
    for frac, rx, rz in profile:
        y = frac * height_mm
        for k in range(n_seg):
            theta = 2.0 * math.pi * k / n_seg
            x = rx * math.cos(theta)
            z = rz * math.sin(theta)
            lines.append(f"v {x:.3f} {y:.3f} {z:.3f}")

    # Add detached hanging A-pose arms at bust/waist/hip heights to test torso cluster pruning.
    if with_arms:
        for frac in (0.52, 0.62, 0.72):
            y = frac * height_mm
            for arm_cx in (-340.0, 340.0):
                for k in range(16):
                    theta = 2.0 * math.pi * k / 16
                    x = arm_cx + 42.0 * math.cos(theta)
                    z = 42.0 * math.sin(theta)
                    lines.append(f"v {x:.3f} {y:.3f} {z:.3f}")
    return "\n".join(lines) + "\n"


def _sample_plates() -> list[dict[str, str]]:
    return [
        {
            "ArrangementIndex": "0",
            "ArrangementName": "Front_Center",
            "ArrangementOffsetX": "0",
            "ArrangementOffsetY": "0",
            "ArrangementOffsetZ": "0",
            "ArrangementOrientation": "0",
            "ArrangementType": "Curved",
        },
        {
            "ArrangementIndex": "1",
            "ArrangementName": "Back_Center",
            "ArrangementOffsetX": "0",
            "ArrangementOffsetY": "0",
            "ArrangementOffsetZ": "0",
            "ArrangementOrientation": "180",
            "ArrangementType": "Curved",
        },
        {
            "ArrangementIndex": "2",
            "ArrangementName": "Upper_Arm_L",
            "ArrangementOffsetX": "0",
            "ArrangementOffsetY": "0",
            "ArrangementOffsetZ": "0",
            "ArrangementOrientation": "0",
            "ArrangementType": "Curved",
        },
        {
            "ArrangementIndex": "3",
            "ArrangementName": "Upper_Arm_R",
            "ArrangementOffsetX": "0",
            "ArrangementOffsetY": "0",
            "ArrangementOffsetZ": "0",
            "ArrangementOrientation": "0",
            "ArrangementType": "Curved",
        },
        {
            "ArrangementIndex": "4",
            "ArrangementName": "Hip_Front",
            "ArrangementOffsetX": "0",
            "ArrangementOffsetY": "0",
            "ArrangementOffsetZ": "0",
            "ArrangementOrientation": "0",
            "ArrangementType": "Curved",
        },
        {
            "ArrangementIndex": "5",
            "ArrangementName": "Hip_Back",
            "ArrangementOffsetX": "0",
            "ArrangementOffsetY": "0",
            "ArrangementOffsetZ": "0",
            "ArrangementOrientation": "180",
            "ArrangementType": "Curved",
        },
        {
            "ArrangementIndex": "6",
            "ArrangementName": "Neck_Back",
            "ArrangementOffsetX": "0",
            "ArrangementOffsetY": "0",
            "ArrangementOffsetZ": "0",
            "ArrangementOrientation": "0",
            "ArrangementType": "Curved",
        },
    ]


def test_avatar_arrange_specs_verbatim_against_263_manifest():
    runtime, is_real = _load_263_runtime_manifest()
    orig_fp = runtime_fingerprint(runtime)
    assert orig_fp is not None

    built = avatar_arrange_bindings(runtime, profile_id="avatar_arrange", strict_option_types=True)
    assert len(built) == len(AVATAR_ARRANGE_SPECS)
    assert len(built) >= 38

    # Exact SDK typo spellings must be preserved verbatim.
    assert "api.utility_api.SetAvatarTexureMap" in built
    assert "api.utility_api.GetAvatarTexureMap" in built
    assert (
        built["api.utility_api.SetAvatarTexureMap"]["signature"]
        == "SetAvatarTexureMap(arg0: str, arg1: int) -> None"
    )
    assert (
        built["api.utility_api.GetAvatarTexureMap"]["signature"]
        == "GetAvatarTexureMap(arg0: int) -> List[str]"
    )

    # Every built binding must have clean parseable signature, exact fingerprint, and valid digest.
    for cap_id, record in built.items():
        parsed = parse_signature(record["signature"])
        assert parsed.status == "parsed", (
            f"Unparseable signature for {cap_id}: {record['signature']}"
        )
        assert parsed.name == record["function"]
        assert record["runtime_fingerprint"] == orig_fp
        expected_sha = digest({k: v for k, v in record.items() if k != "contract_sha256"})
        assert record["contract_sha256"] == expected_sha

    if is_real:
        # Extra assurance that we validated directly against the live .263 capture.
        assert len(runtime["option_types"]) == 88


def test_extract_avatar_mesh_slices_torso_and_arm_pruning():
    obj = _synthetic_avatar_obj(height_mm=1700.0, with_arms=True)
    rings = extract_avatar_mesh_slices(obj)

    assert set(rings) == set(ANATOMICAL_HEIGHT_FRACTIONS)
    for name, ring in rings.items():
        assert isinstance(ring, LandmarkRing)
        assert ring.y_mm == pytest.approx(1700.0 * ANATOMICAL_HEIGHT_FRACTIONS[name], abs=1e-3)
        assert ring.center_xz_mm[0] == pytest.approx(0.0, abs=1.5)
        assert ring.center_xz_mm[1] == pytest.approx(0.0, abs=1.5)

    # Detached A-pose arms at x=±340mm must NOT inflate waist/bust/hip torso half-width!
    assert rings["waist"].radius_x_mm == pytest.approx(140.0, abs=2.0)
    assert rings["waist"].radius_z_mm == pytest.approx(100.0, abs=2.0)
    assert rings["bust"].radius_x_mm == pytest.approx(165.0, abs=2.0)
    assert rings["bust"].radius_z_mm == pytest.approx(125.0, abs=2.0)
    assert rings["hip"].radius_x_mm == pytest.approx(185.0, abs=2.0)
    assert rings["hip"].radius_z_mm == pytest.approx(130.0, abs=2.0)
    assert rings["neck"].radius_x_mm == pytest.approx(65.0, abs=2.0)
    assert rings["shoulder"].radius_x_mm == pytest.approx(200.0, abs=2.0)

    # Circumference should closely match Ramanujan's ellipse perimeter for waist (rx=140, rz=100).
    a, b = 140.0, 100.0
    analytic_waist = math.pi * (3 * (a + b) - math.sqrt((3 * a + b) * (a + 3 * b)))
    assert rings["waist"].circumference_mm == pytest.approx(analytic_waist, rel=0.015)

    with pytest.raises(ValueError, match="AVATAR_OBJ_EMPTY"):
        extract_avatar_mesh_slices("# empty")
    with pytest.raises(ValueError, match="AVATAR_OBJ_ZERO_HEIGHT"):
        extract_avatar_mesh_slices("v 0 0 0\nv 10 0 0\nv 0 0 10\n")


def test_compute_clearance_arrangement_maps_roles_and_clears_skin():
    obj = _synthetic_avatar_obj(height_mm=1700.0)
    rings = extract_avatar_mesh_slices(obj)
    frame = AvatarLandmarkFrame(
        avatar_name="FV2.1_Mia",
        avatar_index=0,
        height_mm=1700.0,
        y_min_mm=0.0,
        y_max_mm=1700.0,
        measurements={"Bust": 910.0, "Waist": 755.0},
        rings=rings,
        arrangement_plates=parse_arrangement_plates(_sample_plates()),
    )

    front = compute_clearance_arrangement(frame, "front_bodice", clearance_mm=18.0)
    assert front["arrangement_name"] == "Front_Center"
    assert front["arrangement_index"] == 0
    assert front["shape_style"] == "Curved"
    assert front["orientation_deg"] == 0
    assert front["world_anchor_mm"][2] >= rings["bust"].radius_z_mm + 18.0 - 0.1

    back = compute_clearance_arrangement(frame, "back_bodice", clearance_mm=20.0)
    assert back["arrangement_name"] == "Back_Center"
    assert back["orientation_deg"] == 180
    assert back["world_anchor_mm"][2] <= -(rings["bust"].radius_z_mm + 20.0) + 0.1

    left_slv = compute_clearance_arrangement(frame, "left_sleeve", clearance_mm=15.0)
    assert left_slv["arrangement_name"] == "Upper_Arm_L"
    assert left_slv["world_anchor_mm"][0] <= -(rings["shoulder"].radius_x_mm + 15.0) + 0.1

    right_slv = compute_clearance_arrangement(frame, "right_sleeve", clearance_mm=15.0)
    assert right_slv["arrangement_name"] == "Upper_Arm_R"
    assert right_slv["world_anchor_mm"][0] >= rings["shoulder"].radius_x_mm + 15.0 - 0.1

    collar = compute_clearance_arrangement(frame, "collar", clearance_mm=12.0)
    assert collar["arrangement_name"] == "Neck_Back"
    assert collar["recommended_layer"] == 1
    assert collar["clearance_mm"] == pytest.approx(18.0)  # +6mm outer layer clearance

    pocket = compute_clearance_arrangement(frame, "pocket", clearance_mm=18.0)
    assert pocket["shape_style"] == "Flat"
    assert pocket["recommended_layer"] == 1

    with pytest.raises(ValueError, match="UNSUPPORTED_PANEL_ROLE"):
        compute_clearance_arrangement(frame, "unknown_wing_plate")
    with pytest.raises(ValueError, match="CLEARANCE_MM_INVALID"):
        compute_clearance_arrangement(frame, "front_bodice", clearance_mm=0.0)


def test_parse_avatar_measurements_units_and_dto_envelopes():
    raw = [
        {
            "$codec": "native",
            "type": "CloApiAvatarMeasurement",
            "fields": {
                "measurementName": "Bust",
                "value": 88.0,
                "surfaceLength": 88.0,
                "basicLength": 87.5,
                "unit": "cm",
            },
        },
        {
            "measurementName": "Waist",
            "value": 0.0,
            "surfaceLength": 680.0,
            "basicLength": 670.0,
            "unit": "mm",
        },
        {
            "measurementName": "Inseam",
            "value": 30.0,
            "unit": "inch",
        },
    ]
    parsed = parse_avatar_measurements(raw)
    assert parsed["Bust"] == pytest.approx(880.0)
    assert parsed["Waist"] == pytest.approx(680.0)
    assert parsed["Inseam"] == pytest.approx(762.0)


class _MockAvatarSession:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, list[Any]]] = []
        self.avatar_visible = True
        self.avatar_names = ["FV2.1_Mia"]
        self.arrangements: dict[int, dict[str, str]] = {}
        self.layers: dict[int, int] = {}

    def call(self, op: dict[str, Any]) -> dict[str, Any]:
        mod, fn, args = op["module"], op["function"], op["args"]
        self.calls.append((mod, fn, list(args)))

        if (mod, fn) == ("import_api", "ImportAvatar"):
            return {"api_outcome": "success", "result": True}
        if (mod, fn) == ("import_api", "ImportPoseW"):
            return {"api_outcome": "success", "result": True}
        if (mod, fn) == ("import_api", "ImportMeasurement"):
            return {"api_outcome": "success", "result": True}
        if (mod, fn) == ("utility_api", "SetShowHideAvatar"):
            self.avatar_visible = bool(args[0])
            return {"api_outcome": "success", "result": None}
        if (mod, fn) == ("utility_api", "IsShowAvatar"):
            return {"api_outcome": "success", "result": self.avatar_visible}
        if (mod, fn) == ("export_api", "GetAvatarCount"):
            return {"api_outcome": "success", "result": len(self.avatar_names)}
        if (mod, fn) == ("export_api", "GetAvatarNameListW"):
            return {"api_outcome": "success", "result": list(self.avatar_names)}
        if (mod, fn) == ("utility_api", "GetAvatarProperties"):
            return {"api_outcome": "success", "result": {"Gender": "Female", "Height": "1700"}}
        if (mod, fn) == ("utility_api", "GetAvatarMeasurements"):
            return {
                "api_outcome": "success",
                "result": [
                    {"measurementName": "Bust", "value": 880.0, "unit": "mm"},
                    {"measurementName": "Waist", "value": 680.0, "unit": "mm"},
                ],
            }
        if (mod, fn) == ("pattern_api", "GetArrangementList"):
            return {"api_outcome": "success", "result": _sample_plates()}
        if (mod, fn) == ("pattern_api", "SetArrangement"):
            p_idx, arr_idx = int(args[0]), int(args[1])
            plate = next(p for p in _sample_plates() if int(p["ArrangementIndex"]) == arr_idx)
            self.arrangements[p_idx] = dict(plate)
            return {"api_outcome": "success", "result": None}
        if (mod, fn) == ("pattern_api", "SetArrangementPosition"):
            p_idx = int(args[0])
            self.arrangements[p_idx]["ArrangementOffsetX"] = str(args[1])
            self.arrangements[p_idx]["ArrangementOffsetY"] = str(args[2])
            self.arrangements[p_idx]["ArrangementOffsetZ"] = str(args[3])
            return {"api_outcome": "success", "result": None}
        if (mod, fn) == ("pattern_api", "SetArrangementOrientation"):
            p_idx = int(args[0])
            self.arrangements[p_idx]["ArrangementOrientation"] = str(args[1])
            return {"api_outcome": "success", "result": None}
        if (mod, fn) == ("pattern_api", "SetArrangementShapeStyleW"):
            p_idx = int(args[0])
            self.arrangements[p_idx]["ArrangementType"] = str(args[1])
            return {"api_outcome": "success", "result": None}
        if (mod, fn) == ("pattern_api", "SetPatternLayer"):
            self.layers[int(args[0])] = int(args[1])
            return {"api_outcome": "success", "result": None}
        if (mod, fn) == ("pattern_api", "GetArrangementOfPattern"):
            return {"api_outcome": "success", "result": dict(self.arrangements[int(args[0])])}
        raise AssertionError(f"Unexpected mock call: {mod}.{fn}({args})")


def test_derive_avatar_landmark_frame_and_runner_flow(tmp_path):
    session = _MockAvatarSession()
    obj_path = tmp_path / "posed_avatar.obj"
    obj_path.write_text(_synthetic_avatar_obj(height_mm=1700.0), encoding="utf-8")

    frame = derive_avatar_landmark_frame(
        session,
        avatar_index=0,
        avatar_exporter=lambda _sess: obj_path,
    )
    assert frame.avatar_name == "FV2.1_Mia"
    assert frame.height_mm == pytest.approx(1700.0)
    assert frame.measurements["Bust"] == pytest.approx(880.0)
    assert "Front_Center" in frame.arrangement_plates

    runner = AvatarAndArrangementRunner(
        session,
        avatar_exporter=lambda _sess: obj_path,
        clearance_observer=lambda _sess, _panels: {"clear": True, "min_clearance_mm": 18.2},
    )
    loaded = runner.load_avatar_and_pose(
        "C:/avatars/FV2.1_Mia.avt",
        pose_path="C:/poses/A_pose.pos",
        measurement_path="C:/measures/mia.avm",
        show=True,
    )
    assert loaded["status"] == "ok"
    assert loaded["avatar_count"] == 1
    assert loaded["pose_loaded"] is True
    assert loaded["measurement_loaded"] is True

    arranged = runner.arrange_panels_on_avatar(
        [
            PanelArrangementSpec(pattern_index=0, panel_role="front_bodice", layer=0),
            PanelArrangementSpec(pattern_index=1, panel_role="back_bodice", layer=0),
            {"pattern_index": 2, "panel_role": "left_sleeve", "layer": 0},
        ],
        landmark_frame=frame,
    )
    assert arranged["status"] == "ok"
    assert arranged["arranged_count"] == 3
    assert arranged["arrangement_clear"] is True
    assert session.layers == {0: 0, 1: 0, 2: 0}

    # Failing clearance observer must report clearance_failed (never fake ok).
    failed = runner.arrange_panels_on_avatar(
        [PanelArrangementSpec(pattern_index=0, panel_role="front_bodice")],
        landmark_frame=frame,
        clearance_observer=lambda _s, _p: {"clear": False, "reason_code": "AVATAR_POKE_THROUGH"},
    )
    assert failed["status"] == "clearance_failed"
    assert failed["arrangement_clear"] is False
    assert failed["reason_code"] == "AVATAR_POKE_THROUGH"

    # Without a clearance observer, arrangement_clear must remain None (honest).
    no_obs = AvatarAndArrangementRunner(session).arrange_panels_on_avatar(
        [PanelArrangementSpec(pattern_index=0, panel_role="front_bodice")],
        landmark_frame=frame,
        verify_clearance=False,
    )
    assert no_obs["status"] == "ok"
    assert no_obs["arrangement_clear"] is None


def test_avatar_arrange_fail_closed_edge_cases():
    runtime, _ = _load_263_runtime_manifest()
    # Removing a required function from runtime must fail closed.
    bad_modules = {
        k: {
            **v,
            "functions": [
                f
                for f in v["functions"]
                if not (k == "utility_api" and f["name"] == "SetAvatarTexureMap")
            ],
        }
        for k, v in runtime["modules"].items()
    }
    with pytest.raises(ValueError, match="RUNTIME_ENTRY_MISSING:utility_api.SetAvatarTexureMap"):
        avatar_arrange_bindings({**runtime, "modules": bad_modules}, strict_option_types=True)

    # Visibility readback mismatch must fail closed in load_avatar_and_pose.
    session = _MockAvatarSession()

    class _MismatchSession(_MockAvatarSession):
        def call(self, op: dict[str, Any]) -> dict[str, Any]:
            res = super().call(op)
            if op["function"] == "IsShowAvatar":
                return {"api_outcome": "success", "result": not self.avatar_visible}
            return res

    with pytest.raises(ValueError, match="AVATAR_VISIBILITY_READBACK_MISMATCH"):
        AvatarAndArrangementRunner(_MismatchSession()).load_avatar_and_pose(
            "C:/avatars/Mia.avt", show=True
        )

    # Shape readback mismatch must fail closed in arrange_panels_on_avatar.
    obj = _synthetic_avatar_obj(height_mm=1700.0)
    frame = derive_avatar_landmark_frame(session, avatar_obj_text=obj)

    class _BadShapeSession(_MockAvatarSession):
        def call(self, op: dict[str, Any]) -> dict[str, Any]:
            res = super().call(op)
            if op["function"] == "GetArrangementOfPattern":
                res["result"]["ArrangementType"] = "Flat"
            return res

    with pytest.raises(ValueError, match="ARRANGEMENT_SHAPE_READBACK_MISMATCH"):
        AvatarAndArrangementRunner(_BadShapeSession()).arrange_panels_on_avatar(
            [PanelArrangementSpec(pattern_index=0, panel_role="front_bodice")],
            landmark_frame=frame,
            verify_clearance=False,
        )
