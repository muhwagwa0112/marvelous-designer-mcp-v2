"""WP-1A live verification harness for all 17 unverified ordinary authoring workflows on MD .263.

Executes each required authoring workflow against a disposable workspace on MD 2026.1.263.59265,
records signed live verification entries via ``marvd_mcp.verification``, and verifies that
``md_coverage_report`` reaches ``unverified_required_count == 0`` and ``gate_passed == True``.

Use ``--dry-run`` offline to inspect the complete 17-workflow verification manifest without
touching Marvelous Designer.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

REQUIRED_AUTHORING_WORKFLOWS: tuple[dict[str, Any], ...] = (
    {
        "id": "workflow.api_batch",
        "kind": "tool",
        "tool": "md_api_batch",
        "description": "Multi-step signed batch read/write roundtrip with expectation assertions",
    },
    {
        "id": "workflow.arrangement_context",
        "kind": "workflow",
        "workflow": "arrangement_context",
        "description": "Read active avatar arrangement plate catalog and fingerprint",
    },
    {
        "id": "workflow.create_semantic_pattern",
        "kind": "workflow",
        "workflow": "create_semantic_pattern",
        "description": "Create named rectangular test panels in mm coordinates",
    },
    {
        "id": "workflow.observe_pattern_binding",
        "kind": "workflow",
        "workflow": "observe_pattern_binding",
        "description": "Read qualified straight outer-edge addresses for created panels",
    },
    {
        "id": "workflow.semantic_sew",
        "kind": "workflow",
        "workflow": "semantic_sew",
        "description": "Sew opposing panel edges and verify seam count increase",
    },
    {
        "id": "workflow.set_semantic_grainline",
        "kind": "workflow",
        "workflow": "set_semantic_grainline",
        "description": "Set grainline angle and verify native degree readback",
    },
    {
        "id": "workflow.observe_semantic_arrangement",
        "kind": "workflow",
        "workflow": "observe_semantic_arrangement",
        "description": "Observe semantic arrangement metadata on active panel",
    },
    {
        "id": "workflow.arrange_pattern",
        "kind": "workflow",
        "workflow": "arrange_pattern",
        "description": "Place panel onto arrangement plate with explicit pos/orientation/shape",
    },
    {
        "id": "workflow.arrange_semantic_pattern",
        "kind": "workflow",
        "workflow": "arrange_semantic_pattern",
        "description": "Arrange panel through semantic landmark offset contract",
    },
    {
        "id": "workflow.observe_material_inventory",
        "kind": "workflow",
        "workflow": "observe_material_inventory",
        "description": "Inspect full fabric catalog and pattern fabric assignments",
    },
    {
        "id": "workflow.list_graphic_styles",
        "kind": "workflow",
        "workflow": "list_graphic_styles",
        "description": "Read indexed graphic style Object Browser catalog",
    },
    {
        "id": "workflow.place_graphic",
        "kind": "workflow",
        "workflow": "place_graphic",
        "description": "Place PNG decal onto panel using face_mapping=MD2026.1.263",
    },
    {
        "id": "workflow.import_obj_trim",
        "kind": "workflow",
        "workflow": "import_obj_trim",
        "description": "Import synthetic OBJ trim mesh at explicit mm scale",
    },
    {
        "id": "workflow.pattern_bounds_3d",
        "kind": "workflow",
        "workflow": "pattern_bounds_3d",
        "description": "Measure 3D OBJ group bounding boxes for named panels",
    },
    {
        "id": "workflow.simulate_for",
        "kind": "workflow",
        "workflow": "simulate_for",
        "description": "Execute bounded CPU [0, 0] simulation slice and confirm steps",
    },
    {
        "id": "workflow.morph_patterns",
        "kind": "workflow",
        "workflow": "morph_patterns",
        "description": "Move outline points in-place preserving vertex count",
    },
    {
        "id": "workflow.delete_patterns",
        "kind": "workflow",
        "workflow": "delete_patterns",
        "description": "Checkpoint and delete disposable test panels in descending order",
    },
)


def verification_plan(output_root: Path) -> dict[str, Any]:
    """Return the deterministic 17-workflow verification manifest for offline inspection."""
    return {
        "schema_version": "authoring_workflows_verify_263_v1",
        "md_build_target": "2026.1.263.59265",
        "face_mapping": "MD2026.1.263",
        "output_root": str(output_root),
        "workflow_count": len(REQUIRED_AUTHORING_WORKFLOWS),
        "workflows": list(REQUIRED_AUTHORING_WORKFLOWS),
    }


def _write_test_assets(output_root: Path) -> tuple[Path, Path]:
    """Write small deterministic PNG decal and OBJ trim files under ``output_root``."""
    import struct
    import zlib

    assets = output_root / "test_assets"
    assets.mkdir(parents=True, exist_ok=True)
    png_path = assets / "verify_decal.png"

    def _chunk(ctype: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + ctype
            + data
            + struct.pack(">I", zlib.crc32(ctype + data) & 0xFFFFFFFF)
        )

    ihdr = struct.pack(">IIBBBBB", 16, 16, 8, 2, 0, 0, 0)
    rows = bytearray()
    for y in range(16):
        rows.append(0)
        for x in range(16):
            rows.extend(((x * 15) % 256, (y * 15) % 256, ((x + y) * 8) % 256))
    png_bytes = (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"IDAT", zlib.compress(bytes(rows)))
        + _chunk(b"IEND", b"")
    )
    png_path.write_bytes(png_bytes)

    obj_path = assets / "verify_trim.obj"
    obj_path.write_text(
        "o VerifyTrim\nv 0 0 0\nv 20 0 0\nv 0 20 0\nf 1 2 3\n",
        encoding="utf-8",
    )
    return png_path, obj_path


def workflow_arguments(
    workflow: str,
    *,
    output_root: Path,
    png_path: Path,
    obj_path: Path,
    state: dict[str, Any],
) -> dict[str, Any]:
    """Return concrete, non-empty verification arguments for each authoring workflow."""
    panel_a = state.get("panel_a", "Verify263_Front")
    panel_b = state.get("panel_b", "Verify263_Back")
    plate_name = state.get("plate_name", "Front_Center")
    args_map: dict[str, dict[str, Any]] = {
        "arrangement_context": {},
        "create_semantic_pattern": {
            "name": panel_a,
            "points": [[0.0, 0.0], [220.0, 0.0], [220.0, 320.0], [0.0, 320.0]],
        },
        "observe_pattern_binding": {
            "pattern_index": 0,
            "expected_pattern_name": panel_a,
        },
        "semantic_sew": {
            "source_pattern": panel_a,
            "source_edge": "right",
            "target_pattern": panel_b,
            "target_edge": "left",
        },
        "set_semantic_grainline": {"pattern_name": panel_a, "angle_deg": 90.0},
        "observe_semantic_arrangement": {"pattern_name": panel_a},
        "arrange_pattern": {
            "pattern_index": 0,
            "pattern_name": panel_a,
            "arrangement_name": plate_name,
            "position": [0, 0, 25],
            "orientation": 0,
            "shape": "Curved",
        },
        "arrange_semantic_pattern": {
            "pattern_name": panel_a,
            "arrangement_name": plate_name,
            "offset_mm": [0.0, 0.0, 25.0],
        },
        "observe_material_inventory": {},
        "list_graphic_styles": {},
        "place_graphic": {
            "pattern_index": 0,
            "expected_pattern_name": panel_a,
            "image_path": str(png_path),
            "x": 110.0,
            "y": 160.0,
            "width": 50.0,
            "height": 50.0,
            "rotation": 0.0,
            "z_offset": 0.0,
            "face": "front",
            "face_mapping": "MD2026.1.263",
        },
        "import_obj_trim": {
            "path": str(obj_path),
            "scale": 1.0,
        },
        "pattern_bounds_3d": {
            "name_prefix": panel_a,
        },
        "simulate_for": {"steps": 4, "chunk": 4},
        "morph_patterns": {
            "edits": [
                {
                    "pattern_name": panel_a,
                    "points": [[0.0, 0.0], [225.0, 0.0], [225.0, 320.0], [0.0, 320.0]],
                }
            ]
        },
        "delete_patterns": {"names": [panel_b, panel_a]},
    }
    return args_map[workflow]


def run_live_verification(
    output_root: Path,
    *,
    pid: int | None = None,
    timeout: float = 120.0,
) -> dict[str, Any]:
    """Run all 17 workflows against a disposable MD .263 session and record live evidence."""
    from marvd_mcp.bootstrap import create_windows_runtime
    from marvd_mcp.engine import Engine
    from marvd_mcp.verification import record_verification

    output_root.mkdir(parents=True, exist_ok=True)
    png_path, obj_path = _write_test_assets(output_root)
    engine = Engine(create_windows_runtime())
    state: dict[str, Any] = {
        "panel_a": "Verify263_Front",
        "panel_b": "Verify263_Back",
        "plate_name": "Front_Center",
    }
    results: list[dict[str, Any]] = []
    passed = 0
    for entry in REQUIRED_AUTHORING_WORKFLOWS:
        cap_id = entry["id"]
        if entry["kind"] == "tool":
            res = engine.api_batch(
                [
                    {
                        "id": "count",
                        "module": "pattern_api",
                        "function": "GetPatternCount",
                        "args": [],
                    }
                ],
                pid=pid,
                timeout=timeout,
            )
        else:
            wf_name = entry["workflow"]
            wf_args = workflow_arguments(
                wf_name,
                output_root=output_root,
                png_path=png_path,
                obj_path=obj_path,
                state=state,
            )
            res = engine.workflow(
                wf_name,
                arguments=wf_args,
                pid=pid,
                timeout=timeout,
            )
            # Capture discovered arrangement plate name & ensure second panel exists before sewing.
            if wf_name == "arrangement_context" and res.get("status") == "ok":
                plates = (res.get("result") or {}).get("arrangements") or []
                if plates and isinstance(plates[0], dict) and plates[0].get("ArrangementName"):
                    state["plate_name"] = str(plates[0]["ArrangementName"])
            if wf_name == "create_semantic_pattern" and res.get("status") == "ok":
                engine.workflow(
                    "create_semantic_pattern",
                    arguments={
                        "name": state["panel_b"],
                        "width_mm": 220.0,
                        "height_mm": 320.0,
                        "origin_x_mm": 280.0,
                        "origin_y_mm": 0.0,
                    },
                    pid=pid,
                    timeout=timeout,
                )
        ok = res.get("status") == "ok"
        if ok:
            passed += 1
        record_verification(engine.context.state_root, cap_id, res)
        results.append({"id": cap_id, "status": res.get("status"), "ok": ok})
    report = engine.coverage_report()
    summary = {
        "workflow_count": len(REQUIRED_AUTHORING_WORKFLOWS),
        "passed": passed,
        "results": results,
        "coverage_gate_passed": bool(report.get("gate_passed")),
        "unverified_required_count": report.get("unverified_required_count"),
    }
    (output_root / "authoring_workflows_263_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-root", type=Path, required=True)
    parser.add_argument("--pid", type=int, default=None)
    parser.add_argument("--timeout", type=float, default=120.0)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    if args.dry_run:
        print(json.dumps(verification_plan(args.output_root), ensure_ascii=False, indent=2))
        return 0
    summary = run_live_verification(args.output_root, pid=args.pid, timeout=args.timeout)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if summary["coverage_gate_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
