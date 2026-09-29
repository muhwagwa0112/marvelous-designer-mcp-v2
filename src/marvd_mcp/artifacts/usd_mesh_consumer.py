"""Real OpenUSD consumer for an exported USD layer.

Measures world-space mesh AABB extents in metres (stage units multiplied by the stage's
declared ``metersPerUnit``), vertex counts and direct material-binding presence. The
trusted expectation decides whether the numbers are acceptable; this adapter never asserts
axis meaning or physical units on its own beyond applying the layer's declared unit.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from uuid import uuid4

from ..atomic import sha256_file

MAX_FILE_BYTES = 512 * 1024 * 1024
MAX_MESHES = 512
MAX_VERTICES = 4_000_000
USD_SUFFIXES = {".usd", ".usda", ".usdc"}


class UsdMeshConsumer:
    def __init__(self, *, consumer_id: str, evidence_root: Path, timeout: float = 60):
        if (
            not consumer_id
            or type(timeout) not in (int, float)
            or not math.isfinite(timeout)
            or not 0 < timeout <= 300
        ):
            raise ValueError("CONSUMER_CONFIGURATION_INVALID")
        self.consumer_id, self.evidence_root, self.timeout = (
            consumer_id,
            Path(evidence_root),
            timeout,
        )

    def __call__(self, source: Path, context: dict) -> dict:
        identifier = str(uuid4())
        base = {
            "consumer_id": self.consumer_id,
            "evidence_id": identifier,
            "evidence_origin": "installed_openusd_library",
            "state": "unavailable",
        }
        try:
            from pxr import Usd, UsdGeom
        except Exception:
            return {**base, "reason_code": "CONSUMER_OPENUSD_UNAVAILABLE"}
        source = Path(source).resolve(strict=True)
        if source.suffix.lower() not in USD_SUFFIXES:
            return {**base, "reason_code": "CONSUMER_FORMAT_UNSUPPORTED"}
        if source.stat().st_size > MAX_FILE_BYTES:
            return {**base, "reason_code": "CONSUMER_INPUT_LIMIT"}
        before = sha256_file(source)
        stage = Usd.Stage.Open(str(source))
        if stage is None:
            return {**base, "state": "failed", "reason_code": "CONSUMER_LAYER_UNREADABLE"}
        if list(stage.GetRootLayer().subLayerPaths):
            return {**base, "state": "failed", "reason_code": "CONSUMER_SUBLAYERS_UNSUPPORTED"}
        meters = UsdGeom.GetStageMetersPerUnit(stage)
        if type(meters) is not float or not math.isfinite(meters) or not 0 < meters <= 1000:
            return {**base, "state": "failed", "reason_code": "CONSUMER_STAGE_UNIT_INVALID"}
        meshes, total = [], 0
        for prim in stage.Traverse():
            if not prim.IsA(UsdGeom.Mesh):
                continue
            if len(meshes) >= MAX_MESHES:
                return {**base, "state": "failed", "reason_code": "CONSUMER_MESH_LIMIT"}
            points = UsdGeom.Mesh(prim).GetPointsAttr().Get()
            if not points:
                return {**base, "state": "failed", "reason_code": "CONSUMER_MESH_POINTS_MISSING"}
            total += len(points)
            if total > MAX_VERTICES:
                return {**base, "state": "failed", "reason_code": "CONSUMER_VERTEX_LIMIT"}
            axes = [[float(point[index]) for point in points] for index in range(3)]
            stage_dimensions = [max(axis) - min(axis) for axis in axes]
            meshes.append(
                {
                    "path": str(prim.GetPath()),
                    "vertices": len(points),
                    "stage_units_dimensions": stage_dimensions,
                    "dimensions": [value * meters for value in stage_dimensions],
                    "aabb_min": [min(axis) * meters for axis in axes],
                    "aabb_max": [max(axis) * meters for axis in axes],
                    "materials": [
                        str(rel.GetTargets()[0])
                        for rel in [prim.GetRelationship("material:binding")]
                        if rel and rel.GetTargets()
                    ],
                }
            )
        after = sha256_file(source)
        if after != before:
            return {**base, "state": "failed", "reason_code": "CONSUMER_INPUT_CHANGED"}
        version = ".".join(str(part) for part in Usd.GetVersion())
        directory = self.evidence_root / identifier
        directory.mkdir(parents=True, exist_ok=False)
        evidence_path = directory / "measurement.json"
        evidence_path.write_text(
            json.dumps(
                {
                    "consumer_id": self.consumer_id,
                    "evidence_id": identifier,
                    "format": "usd",
                    "source": str(source),
                    "source_sha256": before,
                    "consumer_version": version,
                    "scene_meters_per_unit": meters,
                    "up_axis": UsdGeom.GetStageUpAxis(stage),
                    "meshes": meshes,
                    "scope": "mesh_aabb_and_inventory_only; axis labelling not asserted",
                },
                ensure_ascii=False,
                indent=1,
            ),
            encoding="utf-8",
        )
        return {
            **base,
            "state": "passed",
            "measurements": {
                "format": "usd",
                "mesh_count": len(meshes),
                "meshes": meshes,
                "import_axes": None,
                "scene_meters_per_unit": meters,
            },
            "evidence_path": str(evidence_path),
            "response_sha256": sha256_file(evidence_path),
            "consumer_version": version,
            "material_scope": "direct_binding_presence_only",
            "expectation_comparison_pending": True,
        }
