"""WP-0 live probe: measure MD .263 CPU [0, 0] split-call Simulate continuity.

Compares Branch A (ImportZprjW clean reset -> SetSimulationQuality(0, 0) -> Simulate(2))
against Branch B (ImportZprjW clean reset -> SetSimulationQuality(0, 0) -> Simulate(1) x 2)
and emits a signed ``simulation_split_call_continuity_v1`` evidence receipt consumable by
``scripts/prepare_final_policy.py --simulation-continuity-receipt``.

Never runs against an active interactive MD session unless explicitly pointed at an
isolated candidate deployment. Pure comparison helpers can be exercised offline.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from marvd_mcp.shared.codec import canonical_bytes, digest  # noqa: E402

CONTINUITY_CONTRACT = "simulation_split_call_continuity_v1"


def _parse_obj_vertices_and_faces(
    obj_text: str,
) -> tuple[list[tuple[float, float, float]], list[tuple[int, ...]]]:
    vertices: list[tuple[float, float, float]] = []
    faces: list[tuple[int, ...]] = []
    for raw in obj_text.splitlines():
        line = raw.strip()
        if line.startswith("v "):
            parts = line.split()
            if len(parts) >= 4:
                vertices.append((float(parts[1]), float(parts[2]), float(parts[3])))
        elif line.startswith("f "):
            parts = line.split()[1:]
            idx = tuple(int(tok.split("/")[0]) for tok in parts)
            faces.append(idx)
    return vertices, faces


def compute_obj_mesh_delta(
    obj_a_text: str, obj_b_text: str, *, tolerance_mm: float = 0.05
) -> dict[str, Any]:
    """Compare two thin garment OBJ meshes vertex-by-vertex and topology-by-topology."""
    if not math.isfinite(tolerance_mm) or tolerance_mm < 0:
        raise ValueError("CONTINUITY_TOLERANCE_INVALID")
    va, fa = _parse_obj_vertices_and_faces(obj_a_text)
    vb, fb = _parse_obj_vertices_and_faces(obj_b_text)
    same_vertex_count = len(va) == len(vb) and len(va) > 0
    topology_a = hashlib.sha256(canonical_bytes([list(f) for f in fa])).hexdigest()
    topology_b = hashlib.sha256(canonical_bytes([list(f) for f in fb])).hexdigest()
    same_face_topology = topology_a == topology_b and len(fa) > 0
    if not same_vertex_count:
        return {
            "vertex_count_a": len(va),
            "vertex_count_b": len(vb),
            "face_count_a": len(fa),
            "face_count_b": len(fb),
            "same_vertex_count": False,
            "same_face_topology": same_face_topology,
            "topology_sha256_a": topology_a,
            "topology_sha256_b": topology_b,
            "max_delta_mm": None,
            "rms_delta_mm": None,
            "tolerance_mm": float(tolerance_mm),
            "passed": False,
        }
    sq_sum = 0.0
    max_delta = 0.0
    for (ax, ay, az), (bx, by, bz) in zip(va, vb, strict=True):
        d = math.sqrt((ax - bx) ** 2 + (ay - by) ** 2 + (az - bz) ** 2)
        if not math.isfinite(d):
            raise ValueError("NON_FINITE_MESH_DELTA")
        if d > max_delta:
            max_delta = d
        sq_sum += d * d
    rms = math.sqrt(sq_sum / len(va))
    passed = same_vertex_count and same_face_topology and max_delta <= tolerance_mm
    return {
        "vertex_count_a": len(va),
        "vertex_count_b": len(vb),
        "face_count_a": len(fa),
        "face_count_b": len(fb),
        "same_vertex_count": True,
        "same_face_topology": same_face_topology,
        "topology_sha256_a": topology_a,
        "topology_sha256_b": topology_b,
        "max_delta_mm": max_delta,
        "rms_delta_mm": rms,
        "tolerance_mm": float(tolerance_mm),
        "passed": passed,
    }


def build_continuity_receipt(
    *,
    runtime_fingerprint: str,
    md_build: str,
    fixture_path: str,
    fixture_sha256: str,
    comparison: dict[str, Any],
    quality_pair: tuple[int, int] = (0, 0),
    branch_a_steps: tuple[int, ...] = (2,),
    branch_b_steps: tuple[int, ...] = (1, 1),
    branch_a_request_ids: tuple[str, ...] = (),
    branch_b_request_ids: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Assemble canonical signed continuity receipt consumed by prepare_final_policy.py."""
    body = {
        "contract": CONTINUITY_CONTRACT,
        "runtime_fingerprint": runtime_fingerprint,
        "md_build": md_build,
        "quality_pair": [int(quality_pair[0]), int(quality_pair[1])],
        "fixture_path": str(fixture_path),
        "fixture_sha256": fixture_sha256,
        "branch_a_steps": [int(s) for s in branch_a_steps],
        "branch_b_steps": [int(s) for s in branch_b_steps],
        "branch_a_request_ids": list(branch_a_request_ids),
        "branch_b_request_ids": list(branch_b_request_ids),
        "same_vertex_count": bool(comparison["same_vertex_count"]),
        "same_face_topology": bool(comparison["same_face_topology"]),
        "vertex_count": comparison.get("vertex_count_a"),
        "face_count": comparison.get("face_count_a"),
        "topology_sha256": comparison.get("topology_sha256_a"),
        "max_delta_mm": comparison.get("max_delta_mm"),
        "rms_delta_mm": comparison.get("rms_delta_mm"),
        "tolerance_mm": float(comparison["tolerance_mm"]),
        "passed": bool(comparison["passed"]),
    }
    return {**body, "receipt_sha256": digest(body)}


def run_live_probe(
    deployment_path: Path,
    fixture_zprj: Path,
    output_dir: Path,
    *,
    pid: int | None = None,
    tolerance_mm: float = 0.05,
    timeout: float = 120.0,
    allow_local_edits: bool = True,
) -> dict[str, Any]:
    """Execute Branch A vs Branch B against an isolated V4 candidate deployment."""
    from marvd_mcp.bootstrap import create_v3_runtime
    from marvd_mcp.contracts import runtime_fingerprint

    output_dir.mkdir(parents=True, exist_ok=True)
    fixture_zprj = fixture_zprj.resolve(strict=True)
    fixture_sha = hashlib.sha256(fixture_zprj.read_bytes()).hexdigest()
    runtime = create_v3_runtime(deployment_path, allow_local_edits=allow_local_edits)
    try:
        session = runtime.bridge.session(pid)
        manifest = session.read("runtime_manifest")
        fp = runtime_fingerprint(manifest)
        if not fp:
            raise RuntimeError("RUNTIME_FINGERPRINT_UNRESOLVED")
        md_build = str(manifest.get("md_build") or "")

        def reset_and_run(tag: str, steps: tuple[int, ...]) -> tuple[Path, list[str]]:
            req_ids: list[str] = []
            load_opt = {
                "$codec": "native",
                "type": "ImportZPRJOption",
                "fields": {
                    "bAppend": False,
                    "bLoadGarment": True,
                    "bLoadAvatar": True,
                    "bLoadSceneAndProps": False,
                    "bLoadRenderProperties": False,
                    "bLoadCustomView": False,
                    "translationValueX": 0.0,
                    "translationValueY": 0.0,
                    "translationValueZ": 0.0,
                },
            }
            res_load = session.call(
                {
                    "kind": "api",
                    "capability_id": "api.import_api.ImportZprjW",
                    "module": "import_api",
                    "function": "ImportZprjW",
                    "workflow": None,
                    "args": [str(fixture_zprj), load_opt],
                    "kwargs": {},
                },
                timeout=timeout,
            )
            req_ids.append(str(res_load.get("request_id") or ""))
            res_q = session.call(
                {
                    "kind": "api",
                    "capability_id": "api.utility_api.SetSimulationQuality",
                    "module": "utility_api",
                    "function": "SetSimulationQuality",
                    "workflow": None,
                    "args": [0, 0],
                    "kwargs": {},
                },
                timeout=timeout,
            )
            req_ids.append(str(res_q.get("request_id") or ""))
            for step_count in steps:
                res_s = session.call(
                    {
                        "kind": "api",
                        "capability_id": "api.utility_api.Simulate",
                        "module": "utility_api",
                        "function": "Simulate",
                        "workflow": None,
                        "args": [int(step_count)],
                        "kwargs": {},
                    },
                    timeout=timeout,
                )
                req_ids.append(str(res_s.get("request_id") or ""))
            obj_path = output_dir / f"branch_{tag}.obj"
            export_opt = {
                "$codec": "native",
                "type": "ImportExportOption",
                "fields": {
                    "bExportGarment": True,
                    "bExportAvatar": False,
                    "bThin": True,
                    "bSingleObject": False,
                    "bSaveInZip": False,
                    "scale": 1.0,
                    "axisX": 0,
                    "axisY": 1,
                    "axisZ": 2,
                },
            }
            res_e = session.call(
                {
                    "kind": "api",
                    "capability_id": "api.export_api.ExportOBJW",
                    "module": "export_api",
                    "function": "ExportOBJW",
                    "workflow": None,
                    "args": [str(obj_path), export_opt],
                    "kwargs": {},
                },
                timeout=timeout,
            )
            req_ids.append(str(res_e.get("request_id") or ""))
            return obj_path, req_ids

        obj_a, reqs_a = reset_and_run("a_single_2", (2,))
        obj_b, reqs_b = reset_and_run("b_split_1_1", (1, 1))
        comparison = compute_obj_mesh_delta(
            obj_a.read_text(encoding="utf-8", errors="replace"),
            obj_b.read_text(encoding="utf-8", errors="replace"),
            tolerance_mm=tolerance_mm,
        )
        receipt = build_continuity_receipt(
            runtime_fingerprint=fp,
            md_build=md_build,
            fixture_path=str(fixture_zprj),
            fixture_sha256=fixture_sha,
            comparison=comparison,
            branch_a_request_ids=tuple(reqs_a),
            branch_b_request_ids=tuple(reqs_b),
        )
        out_path = output_dir / "continuity_receipt.json"
        out_path.write_text(
            json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        return receipt
    finally:
        runtime.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deployment", type=Path, required=True)
    parser.add_argument("--fixture", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--pid", type=int, default=None)
    parser.add_argument("--tolerance-mm", type=float, default=0.05)
    parser.add_argument("--timeout", type=float, default=120.0)
    args = parser.parse_args(argv)
    receipt = run_live_probe(
        args.deployment,
        args.fixture,
        args.output_dir,
        pid=args.pid,
        tolerance_mm=args.tolerance_mm,
        timeout=args.timeout,
    )
    print(json.dumps(receipt, ensure_ascii=False, indent=2))
    return 0 if receipt.get("passed") else 1


if __name__ == "__main__":
    raise SystemExit(main())
