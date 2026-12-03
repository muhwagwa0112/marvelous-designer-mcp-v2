"""WP-6 standalone opt-in GPU [0, 1] simulation qualification probe for MD 2026.1.263.

Compares N repeated GPU ``SetSimulationQuality(0, 1)`` runs against a verified CPU
``SetSimulationQuality(0, 0)`` baseline for crash-freedom, topology preservation,
repeatability, and numerical vertex parity. CPU ``[0, 0]`` remains the default unless
this probe passes with zero faults.

Pure parity comparison helpers (``compare_cpu_gpu_parity``, ``build_gpu_parity_receipt``)
can be exercised offline without Marvelous Designer.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from marvd_mcp.shared.codec import canonical_bytes, digest  # noqa: E402

GPU_PARITY_CONTRACT = "simulation_gpu_cpu_parity_v1"
CPU_QUALITY_PAIR: tuple[int, int] = (0, 0)
GPU_QUALITY_PAIR: tuple[int, int] = (0, 1)


def _parse_obj_mesh(
    obj_text: str,
) -> tuple[list[tuple[float, float, float]], list[tuple[int, ...]]]:
    vertices: list[tuple[float, float, float]] = []
    faces: list[tuple[int, ...]] = []
    for raw in obj_text.splitlines():
        line = raw.strip()
        if line.startswith("v "):
            parts = line.split()
            if len(parts) >= 4:
                x, y, z = float(parts[1]), float(parts[2]), float(parts[3])
                if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
                    raise ValueError("NON_FINITE_OBJ_VERTEX")
                vertices.append((x, y, z))
        elif line.startswith("f "):
            parts = line.split()[1:]
            faces.append(tuple(int(tok.split("/")[0]) for tok in parts))
    return vertices, faces


def _mesh_delta(
    verts_a: list[tuple[float, float, float]],
    faces_a: list[tuple[int, ...]],
    verts_b: list[tuple[float, float, float]],
    faces_b: list[tuple[int, ...]],
) -> dict[str, Any]:
    same_vertex_count = len(verts_a) == len(verts_b) and len(verts_a) > 0
    topo_a = hashlib.sha256(canonical_bytes([list(f) for f in faces_a])).hexdigest()
    topo_b = hashlib.sha256(canonical_bytes([list(f) for f in faces_b])).hexdigest()
    same_face_topology = topo_a == topo_b and len(faces_a) > 0
    if not same_vertex_count:
        return {
            "same_vertex_count": False,
            "same_face_topology": same_face_topology,
            "vertex_count_a": len(verts_a),
            "vertex_count_b": len(verts_b),
            "topology_sha256_a": topo_a,
            "topology_sha256_b": topo_b,
            "max_delta_mm": None,
            "rms_delta_mm": None,
        }
    max_delta = 0.0
    sq_sum = 0.0
    for (ax, ay, az), (bx, by, bz) in zip(verts_a, verts_b, strict=True):
        dist = math.sqrt((ax - bx) ** 2 + (ay - by) ** 2 + (az - bz) ** 2)
        if not math.isfinite(dist):
            raise ValueError("NON_FINITE_PARITY_DELTA")
        if dist > max_delta:
            max_delta = dist
        sq_sum += dist * dist
    rms = math.sqrt(sq_sum / len(verts_a))
    return {
        "same_vertex_count": True,
        "same_face_topology": same_face_topology,
        "vertex_count_a": len(verts_a),
        "vertex_count_b": len(verts_b),
        "topology_sha256_a": topo_a,
        "topology_sha256_b": topo_b,
        "max_delta_mm": max_delta,
        "rms_delta_mm": rms,
    }


def compare_cpu_gpu_parity(
    cpu_obj_text: str,
    gpu_obj_texts: Sequence[str | None],
    *,
    tolerance_mm: float = 0.5,
    gpu_run_errors: Sequence[str | None] | None = None,
) -> dict[str, Any]:
    """Compare CPU [0, 0] mesh against repeated GPU [0, 1] OBJ meshes offline."""
    if (
        type(tolerance_mm) not in (int, float)
        or not math.isfinite(tolerance_mm)
        or tolerance_mm < 0
    ):
        raise ValueError("GPU_PARITY_TOLERANCE_INVALID")
    if not gpu_obj_texts:
        raise ValueError("GPU_PARITY_RUNS_REQUIRED")
    errors = list(gpu_run_errors) if gpu_run_errors is not None else [None] * len(gpu_obj_texts)
    if len(errors) != len(gpu_obj_texts):
        raise ValueError("GPU_PARITY_ERROR_LENGTH_MISMATCH")

    cpu_verts, cpu_faces = _parse_obj_mesh(cpu_obj_text)
    if not cpu_verts or not cpu_faces:
        raise ValueError("CPU_BASELINE_MESH_EMPTY")

    per_run: list[dict[str, Any]] = []
    parsed_gpu_runs: list[tuple[list[tuple[float, float, float]], list[tuple[int, ...]]]] = []
    fault_count = 0
    worst_max_delta: float | None = None
    worst_rms_delta: float | None = None

    for idx, (gpu_text, err) in enumerate(zip(gpu_obj_texts, errors, strict=True)):
        if err is not None or gpu_text is None:
            fault_count += 1
            per_run.append(
                {
                    "run_index": idx,
                    "completed": False,
                    "error": err or "GPU_RUN_OUTPUT_MISSING",
                    "passed": False,
                }
            )
            continue
        try:
            gpu_verts, gpu_faces = _parse_obj_mesh(gpu_text)
            delta = _mesh_delta(cpu_verts, cpu_faces, gpu_verts, gpu_faces)
        except ValueError as exc:
            fault_count += 1
            per_run.append(
                {
                    "run_index": idx,
                    "completed": False,
                    "error": str(exc),
                    "passed": False,
                }
            )
            continue
        parsed_gpu_runs.append((gpu_verts, gpu_faces))
        run_max = delta["max_delta_mm"]
        run_rms = delta["rms_delta_mm"]
        if run_max is not None:
            worst_max_delta = run_max if worst_max_delta is None else max(worst_max_delta, run_max)
        if run_rms is not None:
            worst_rms_delta = run_rms if worst_rms_delta is None else max(worst_rms_delta, run_rms)
        run_passed = (
            delta["same_vertex_count"]
            and delta["same_face_topology"]
            and run_max is not None
            and run_max <= tolerance_mm
        )
        per_run.append(
            {
                "run_index": idx,
                "completed": True,
                "error": None,
                **delta,
                "passed": run_passed,
            }
        )

    gpu_self_max_delta: float | None = None
    if len(parsed_gpu_runs) >= 2:
        ref_v, ref_f = parsed_gpu_runs[0]
        for other_v, other_f in parsed_gpu_runs[1:]:
            self_delta = _mesh_delta(ref_v, ref_f, other_v, other_f)
            d = self_delta["max_delta_mm"]
            if d is not None:
                gpu_self_max_delta = d if gpu_self_max_delta is None else max(gpu_self_max_delta, d)

    runs_completed = sum(1 for r in per_run if r["completed"])
    all_passed = (
        runs_completed == len(gpu_obj_texts)
        and fault_count == 0
        and all(r["passed"] for r in per_run)
    )
    return {
        "cpu_quality_pair": list(CPU_QUALITY_PAIR),
        "gpu_quality_pair": list(GPU_QUALITY_PAIR),
        "runs_requested": len(gpu_obj_texts),
        "runs_completed": runs_completed,
        "fault_count": fault_count,
        "cpu_vertex_count": len(cpu_verts),
        "cpu_face_count": len(cpu_faces),
        "tolerance_mm": float(tolerance_mm),
        "worst_max_delta_mm": worst_max_delta,
        "worst_rms_delta_mm": worst_rms_delta,
        "gpu_self_max_delta_mm": gpu_self_max_delta,
        "per_run": per_run,
        "passed": all_passed,
        "recommendation": "gpu_qualified" if all_passed else "keep_cpu_0_0_default",
    }


def build_gpu_parity_receipt(
    *,
    runtime_fingerprint: str,
    md_build: str,
    fixture_path: str,
    fixture_sha256: str,
    steps: int,
    comparison: dict[str, Any],
) -> dict[str, Any]:
    """Assemble a canonical digest-signed GPU vs CPU parity receipt."""
    body = {
        "contract": GPU_PARITY_CONTRACT,
        "runtime_fingerprint": runtime_fingerprint,
        "md_build": md_build,
        "fixture_path": str(fixture_path),
        "fixture_sha256": fixture_sha256,
        "steps": int(steps),
        **comparison,
    }
    return {**body, "receipt_sha256": digest(body)}


def run_live_gpu_probe(
    deployment_path: Path,
    fixture_zprj: Path,
    output_dir: Path,
    *,
    runs: int = 5,
    steps: int = 10,
    pid: int | None = None,
    tolerance_mm: float = 0.5,
    timeout: float = 120.0,
    allow_local_edits: bool = True,
) -> dict[str, Any]:
    """Execute opt-in CPU [0, 0] baseline + N GPU [0, 1] parity runs on an isolated deployment."""
    from marvd_mcp.bootstrap import create_v3_runtime
    from marvd_mcp.contracts import runtime_fingerprint

    if runs < 1:
        raise ValueError("GPU_PROBE_RUNS_POSITIVE_REQUIRED")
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

        def execute_run(tag: str, quality_pair: tuple[int, int]) -> Path:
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
            session.call(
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
            session.call(
                {
                    "kind": "api",
                    "capability_id": "api.utility_api.SetSimulationQuality",
                    "module": "utility_api",
                    "function": "SetSimulationQuality",
                    "workflow": None,
                    "args": [int(quality_pair[0]), int(quality_pair[1])],
                    "kwargs": {},
                },
                timeout=timeout,
            )
            session.call(
                {
                    "kind": "api",
                    "capability_id": "api.utility_api.Simulate",
                    "module": "utility_api",
                    "function": "Simulate",
                    "workflow": None,
                    "args": [int(steps)],
                    "kwargs": {},
                },
                timeout=timeout,
            )
            obj_path = output_dir / f"{tag}.obj"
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
            session.call(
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
            return obj_path

        cpu_path = execute_run("cpu_0_0_baseline", CPU_QUALITY_PAIR)
        cpu_text = cpu_path.read_text(encoding="utf-8", errors="replace")

        gpu_texts: list[str | None] = []
        gpu_errors: list[str | None] = []
        for run_idx in range(runs):
            try:
                gpu_path = execute_run(f"gpu_0_1_run_{run_idx}", GPU_QUALITY_PAIR)
                gpu_texts.append(gpu_path.read_text(encoding="utf-8", errors="replace"))
                gpu_errors.append(None)
            except Exception as exc:  # noqa: BLE001
                gpu_texts.append(None)
                gpu_errors.append(f"{type(exc).__name__}:{exc}")

        comparison = compare_cpu_gpu_parity(
            cpu_text,
            gpu_texts,
            tolerance_mm=tolerance_mm,
            gpu_run_errors=gpu_errors,
        )
        receipt = build_gpu_parity_receipt(
            runtime_fingerprint=fp,
            md_build=md_build,
            fixture_path=str(fixture_zprj),
            fixture_sha256=fixture_sha,
            steps=steps,
            comparison=comparison,
        )
        out_path = output_dir / "gpu_parity_receipt.json"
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
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--steps", type=int, default=10)
    parser.add_argument("--pid", type=int, default=None)
    parser.add_argument("--tolerance-mm", type=float, default=0.5)
    parser.add_argument("--timeout", type=float, default=120.0)
    args = parser.parse_args(argv)
    receipt = run_live_gpu_probe(
        args.deployment,
        args.fixture,
        args.output_dir,
        runs=args.runs,
        steps=args.steps,
        pid=args.pid,
        tolerance_mm=args.tolerance_mm,
        timeout=args.timeout,
    )
    print(json.dumps(receipt, ensure_ascii=False, indent=2))
    return 0 if receipt.get("passed") else 1


if __name__ == "__main__":
    raise SystemExit(main())
