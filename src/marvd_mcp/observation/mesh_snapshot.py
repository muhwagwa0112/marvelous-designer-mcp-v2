"""Observe a mesh through its exported file, without claiming solver quality (R6).

When no 3D getter exists, the reviewed fallback is to read an export the host actually produced and
report what the file says: vertex count, face count, bounding box and a content digest. That is a
*snapshot*, not a physics observation - collision accuracy, convergence and fit quality stay
explicitly unclaimed (``quality_claim: none``), and unsupported formats return the prerequisite
instead of an invented result.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

MAX_BYTES = 64 * 1024 * 1024
SUPPORTED = {".obj": "wavefront_obj", ".json": "mesh_json"}


@dataclass(frozen=True)
class MeshSnapshot:
    value: dict[str, Any]

    def as_dict(self) -> dict[str, Any]:
        return json.loads(json.dumps(self.value))


def _digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(65536):
            digest.update(block)
    return digest.hexdigest()


def _parse_obj(text: str) -> dict[str, Any]:
    vertices: list[tuple[float, float, float]] = []
    faces = 0
    for line in text.splitlines():
        if line.startswith("v "):
            parts = line.split()
            if len(parts) < 4:
                raise ValueError("MESH_OBJ_VERTEX_INVALID")
            try:
                vertices.append((float(parts[1]), float(parts[2]), float(parts[3])))
            except ValueError as error:
                raise ValueError("MESH_OBJ_VERTEX_INVALID") from error
        elif line.startswith("f "):
            faces += 1
    if not vertices:
        raise ValueError("MESH_OBJ_EMPTY")
    axes = list(zip(*vertices))
    extents = {name: {"min": min(axis), "max": max(axis),
                      "size": max(axis) - min(axis)} for name, axis in zip("xyz", axes)}
    return {"vertices": len(vertices), "faces": faces, "extents": extents,
            "center": [round(sum(axis) / len(axis), 6) for axis in axes]}


def _parse_mesh_json(text: str) -> dict[str, Any]:
    payload = json.loads(text)
    if not isinstance(payload, dict) or "points" not in payload:
        raise ValueError("MESH_JSON_INVALID")
    points = payload["points"]
    if not isinstance(points, list) or not points:
        raise ValueError("MESH_JSON_EMPTY")
    coordinates = []
    for row in points:
        if isinstance(row, dict):
            try:
                coordinates.append((float(row["x"]), float(row["y"]), float(row["z"])))
            except (KeyError, TypeError, ValueError) as error:
                raise ValueError("MESH_JSON_POINT_INVALID") from error
        elif isinstance(row, (list, tuple)) and len(row) >= 3:
            coordinates.append((float(row[0]), float(row[1]), float(row[2])))
        else:
            raise ValueError("MESH_JSON_POINT_INVALID")
    axes = list(zip(*coordinates))
    extents = {name: {"min": min(axis), "max": max(axis),
                      "size": max(axis) - min(axis)} for name, axis in zip("xyz", axes)}
    return {"vertices": len(coordinates), "faces": payload.get("faces"), "extents": extents,
            "center": [round(sum(axis) / len(axis), 6) for axis in axes]}


def observe_mesh(path: str | Path, *, max_bytes: int = MAX_BYTES) -> MeshSnapshot:
    """Read one exported mesh and report file-level geometry. Never a solver-quality claim."""
    source = Path(path)
    if not source.is_file():
        raise FileNotFoundError("MESH_FILE_MISSING")
    size = source.stat().st_size
    if size > max_bytes:
        raise ValueError("MESH_FILE_TOO_LARGE")
    kind = SUPPORTED.get(source.suffix.lower())
    base = {"schema_version": 1, "source": str(source), "format": kind or "unsupported",
            "bytes": size, "sha256": _digest(source), "quality_claim": "none",
            "limitation": ("export-based snapshot: extents and counts only; collision, "
                           "convergence and fit quality are not observed here")}
    if kind is None:
        base["field_errors"] = {"format": "UNSUPPORTED_FORMAT"}
        base["prerequisite"] = "export OBJ or reviewed mesh JSON"
        return MeshSnapshot(base)
    text = source.read_text(encoding="utf-8", errors="strict")
    geometry = _parse_obj(text) if kind == "wavefront_obj" else _parse_mesh_json(text)
    base.update(geometry)
    base["field_errors"] = {}
    return MeshSnapshot(base)
