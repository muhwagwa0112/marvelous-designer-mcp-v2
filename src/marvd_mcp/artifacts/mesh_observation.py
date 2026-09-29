"""Bounded local observations of polygon OBJ exports; no MD or native operations.

Public entry points: observe_obj(path, ...) and compare_obj(before, after, ...).
Both return JSON primitives and raise ExportError for invalid/unsupported input
or exhausted parsing limits. Paths must already be authorized by the caller.
Files must remain stable during inspection; stat checks detect ordinary edits,
but are not an atomic snapshot or protection against adversarial replacement.

Coordinates remain in native export units and basis. Components are sets of
vertices joined by faces, not pattern identities: seams may split a pattern,
and welded vertices may join patterns. Coincident positions are not welded.
Unreferenced vertices are reported as zero-face components. UVs, normals and
materials are syntax-checked by inspect_obj, but do not define connectivity.
"""

from __future__ import annotations

import hashlib
import math
import re
import stat
from dataclasses import dataclass
from pathlib import Path

from ..presets.export_profiles import ExportError
from .formats import _tokens, inspect_obj
from .paths import InspectionLimits, text_lines

__all__ = ["observe_obj", "compare_obj", "read_obj_geometry"]

_LIMITATIONS = [
    "Native export coordinates only; physical units and basis are uninterpreted.",
    "Components describe shared vertex indices, not garment or pattern identity.",
    "Centroid means mean vertex position, not area or volume centroid.",
    "Strict AABB separation is sufficient for separation of the exported polygons only.",
    "Touching or overlapping AABBs leave polygon separation unverified.",
    "No avatar collision, thickness, self-intersection or simulation validity proof.",
    "No external materials or textures are opened or certified.",
]


@dataclass
class _Mesh:
    vertices: list[tuple[float, float, float]]
    faces: list[tuple[int, ...]]


def _positive_limit(value: int) -> None:
    if type(value) is not int or value <= 0:
        raise ExportError("MESH_OBSERVATION_LIMIT_INVALID")


def _identity(path: Path, limits: InspectionLimits) -> tuple:
    info = path.stat()
    if not stat.S_ISREG(info.st_mode):
        raise ExportError("ARTIFACT_NOT_REGULAR_FILE")
    if info.st_size > min(limits.max_file_bytes, limits.max_text_bytes, limits.max_total_bytes):
        raise ExportError("ARTIFACT_SIZE_LIMIT")
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _read(
    path: Path, limits: InspectionLimits, max_vertices: int, max_faces: int, max_face_corners: int
) -> _Mesh:
    for value in (
        max_vertices,
        max_faces,
        max_face_corners,
        limits.max_file_bytes,
        limits.max_text_bytes,
        limits.max_total_bytes,
        limits.max_files,
        limits.max_records,
        limits.max_line_bytes,
    ):
        _positive_limit(value)
    before = _identity(path, limits)
    vertices, faces = [], []
    corner_count = text_bytes = 0
    # Enforce geometry caps before the more general format inspection pass.
    for line in text_lines(path, limits):
        text_bytes += len(line.encode("utf-8"))
        if text_bytes > min(limits.max_file_bytes, limits.max_text_bytes, limits.max_total_bytes):
            raise ExportError("ARTIFACT_TEXT_LIMIT")
        parts = _tokens(line)
        if not parts:
            continue
        command, values = parts[0], parts[1:]
        if command == "v":
            # Even w=1 or optional RGB are deliberately outside this contract.
            if len(values) != 3:
                raise ExportError("OBJ_VERTEX_SEMANTICS_UNSUPPORTED")
            if len(vertices) >= max_vertices:
                raise ExportError("MESH_OBSERVATION_VERTEX_LIMIT")
            try:
                vertex = tuple(float(value) for value in values)
            except ValueError as exc:
                raise ExportError("MESH_NUMBER_INVALID") from exc
            if not all(math.isfinite(value) for value in vertex):
                raise ExportError("MESH_NUMBER_NONFINITE")
            vertices.append(vertex)
        elif command == "f":
            if len(faces) >= max_faces:
                raise ExportError("MESH_OBSERVATION_FACE_LIMIT")
            corner_count += len(values)
            if corner_count > max_face_corners:
                raise ExportError("MESH_OBSERVATION_CORNER_LIMIT")
            if len(values) < 3:
                raise ExportError("OBJ_FACE_ARITY_INVALID")
            face = []
            for corner in values:
                index_text = corner.split("/", 1)[0]
                if not re.fullmatch(r"-?[0-9]+", index_text):
                    raise ExportError("OBJ_FACE_INDEX_INVALID")
                try:
                    index = int(index_text)
                except ValueError as exc:
                    raise ExportError("OBJ_FACE_INDEX_INVALID") from exc
                resolved = index - 1 if index > 0 else len(vertices) + index
                if index == 0 or not 0 <= resolved < len(vertices):
                    raise ExportError("OBJ_FACE_INDEX_OUT_OF_RANGE")
                face.append(resolved)
            if len(set(face)) < 3:
                raise ExportError("OBJ_FACE_DEGENERATE_INDICES")
            faces.append(tuple(face))
    # Reuse the existing record whitelist and complete v/vt/vn face validation.
    inspect_obj(path, limits)
    if before != _identity(path, limits):
        raise ExportError("ARTIFACT_CHANGED_DURING_INSPECTION")
    return _Mesh(vertices, faces)


def _finite(value: float) -> float:
    if not math.isfinite(value):
        raise ExportError("MESH_OBSERVATION_DERIVED_NUMBER_NONFINITE")
    return value


def _mean(values: list[float]) -> float:
    # Scaling avoids intermediate overflow for finite, very large coordinates.
    scale = max(abs(value) for value in values)
    if scale == 0:
        return 0.0
    return _finite((math.fsum(value / scale for value in values) / len(values)) * scale)


def _hash(mesh: _Mesh, face_indices: list[int], vertex_count: int) -> str:
    digest = hashlib.sha256()
    digest.update(f"obj-ordered-vertex-connectivity-v1\nv {vertex_count}\n".encode("ascii"))
    for index in face_indices:
        digest.update(("f " + " ".join(str(v) for v in mesh.faces[index]) + "\n").encode("ascii"))
    return digest.hexdigest()


def _components(mesh: _Mesh) -> list[dict]:
    parent = list(range(len(mesh.vertices)))
    sizes = [1] * len(parent)

    def root(vertex: int) -> int:
        while parent[vertex] != vertex:
            parent[vertex] = parent[parent[vertex]]
            vertex = parent[vertex]
        return vertex

    for face in mesh.faces:
        for vertex in face[1:]:
            left, right = root(face[0]), root(vertex)
            if left != right:
                if sizes[left] < sizes[right]:
                    left, right = right, left
                parent[right] = left
                sizes[left] += sizes[right]
    groups: dict[int, dict] = {}
    for vertex in range(len(parent)):
        group = groups.setdefault(root(vertex), {"vertex_indices": [], "face_indices": []})
        group["vertex_indices"].append(vertex)
    for index, face in enumerate(mesh.faces):
        groups[root(face[0])]["face_indices"].append(index)
    # Insertion order follows first source vertex, strictly as a report locator.
    components = []
    for group in groups.values():
        indices = group["vertex_indices"]
        axes = [[mesh.vertices[index][axis] for index in indices] for axis in range(3)]
        components.append(
            {
                **group,
                "vertex_count": len(indices),
                "face_count": len(group["face_indices"]),
                "connectivity_sha256": _hash(mesh, group["face_indices"], len(indices)),
                "bounds": {
                    "min": [min(axis) for axis in axes],
                    "max": [max(axis) for axis in axes],
                },
                "centroid": {
                    "definition": "mean_vertex_position",
                    "position": [_mean(axis) for axis in axes],
                },
            }
        )
    return components


def _separation(components: list[dict], max_pairs: int) -> dict:
    # Only components with polygon faces participate in mesh separation claims.
    indices = [i for i, component in enumerate(components) if component["face_count"]]
    pair_count = len(indices) * (len(indices) - 1) // 2
    result = {
        "method": "strict_aabb_separation_sufficient_only",
        "required_pair_count": pair_count,
        "pairs": [],
        "all_mesh_pairs_sufficiently_separated": None,
    }
    if pair_count > max_pairs:
        return {**result, "status": "unverified_pair_limit"}
    if not pair_count:
        return {**result, "status": "not_applicable"}
    for offset, left in enumerate(indices):
        for right in indices[offset + 1 :]:
            a, b = components[left]["bounds"], components[right]["bounds"]
            axes = [
                axis
                for axis in range(3)
                if a["max"][axis] < b["min"][axis] or b["max"][axis] < a["min"][axis]
            ]
            result["pairs"].append(
                {
                    "component_indices": [left, right],
                    "strictly_separating_axes": axes,
                    "status": "sufficiently_separated" if axes else "separation_unverified",
                }
            )
    result["all_mesh_pairs_sufficiently_separated"] = all(
        pair["status"] == "sufficiently_separated" for pair in result["pairs"]
    )
    result["status"] = "observed"
    return result


def _report(mesh: _Mesh, max_component_pairs: int) -> dict:
    components = _components(mesh)
    return {
        "vertex_count": len(mesh.vertices),
        "face_count": len(mesh.faces),
        "connectivity_sha256": _hash(mesh, list(range(len(mesh.faces))), len(mesh.vertices)),
        "connectivity_hash_definition": (
            "SHA256 of ordered resolved vertex-index faces and vertex count"
        ),
        "index_convention": "zero_based_source_indices_and_report_component_indices_not_object_ids",
        "coordinate_space": "native_export_units_and_basis_uninterpreted",
        "component_count": len(components),
        "components": components,
        "aabb_separation": _separation(components, max_component_pairs),
        "limitations": list(_LIMITATIONS),
    }


def observe_obj(
    path: str | Path,
    *,
    limits: InspectionLimits | None = None,
    max_vertices: int = 250_000,
    max_faces: int = 500_000,
    max_face_corners: int = 2_000_000,
    max_component_pairs: int = 10_000,
) -> dict:
    """Observe a stable OBJ. Pair-cap exhaustion returns explicitly unverified separation.

    Parsing caps raise ExportError; no partial mesh is passed off as complete.
    All limits are positive integers. Only three-coordinate v records are accepted.
    Positive indices must reference already declared records, as in inspect_obj;
    negative indices resolve relative to declarations at the face's location.
    """
    _positive_limit(max_component_pairs)
    mesh = _read(
        Path(path), limits or InspectionLimits(), max_vertices, max_faces, max_face_corners
    )
    return _report(mesh, max_component_pairs)


def compare_obj(
    before: str | Path,
    after: str | Path,
    *,
    limits: InspectionLimits | None = None,
    max_vertices: int = 250_000,
    max_faces: int = 500_000,
    max_face_corners: int = 2_000_000,
    max_component_pairs: int = 10_000,
) -> dict:
    """Compare source-index geometry only when ordered vertex topology is identical.

    Equality checks actual face tuples, not just hashes. UV/normal/material order
    is irrelevant to this geometric contract. Topologically indistinguishable
    reorderings cannot be detected: matching never establishes physical vertex,
    garment or pattern identity. A caller must supply comparable export settings;
    no units, basis, registration or rigid-motion normalization is inferred.
    Geometry caps apply per file; max_total_bytes applies to both files together.
    """
    _positive_limit(max_component_pairs)
    limits = limits or InspectionLimits()
    paths = [Path(before), Path(after)]
    identities = [_identity(path, limits) for path in paths]
    if limits.max_files < 2 or sum(identity[2] for identity in identities) > limits.max_total_bytes:
        raise ExportError("MESH_OBSERVATION_COMPARISON_LIMIT")
    meshes = [_read(path, limits, max_vertices, max_faces, max_face_corners) for path in paths]
    if identities != [_identity(path, limits) for path in paths]:
        raise ExportError("ARTIFACT_CHANGED_DURING_INSPECTION")
    reports = [_report(mesh, max_component_pairs) for mesh in meshes]
    matched = (
        len(meshes[0].vertices) == len(meshes[1].vertices) and meshes[0].faces == meshes[1].faces
    )
    result = {
        "before": reports[0],
        "after": reports[1],
        "correspondence": {
            "status": "verified_source_index_topology" if matched else "unverified",
            "criterion": "equal_vertex_count_and_exact_ordered_resolved_face_vertex_indices",
            "pattern_identity": "unverified",
            "physical_vertex_identity": "unverified",
            "reason": None if matched else "vertex_count_or_ordered_face_topology_mismatch",
        },
        "component_changes": [],
        "comparison_scope": "raw_source_index_coordinates_no_unit_basis_or_registration_inference",
    }
    if not matched:
        return result
    for index, (a, b) in enumerate(
        zip(reports[0]["components"], reports[1]["components"], strict=False)
    ):
        delta = [
            _finite(b["centroid"]["position"][axis] - a["centroid"]["position"][axis])
            for axis in range(3)
        ]
        result["component_changes"].append(
            {
                "component_index": index,
                "mean_vertex_position_delta": delta,
                "bounds_delta": {
                    side: [
                        _finite(b["bounds"][side][axis] - a["bounds"][side][axis])
                        for axis in range(3)
                    ]
                    for side in ("min", "max")
                },
                "changed_vertex_count": sum(
                    meshes[0].vertices[v] != meshes[1].vertices[v] for v in a["vertex_indices"]
                ),
            }
        )
    return result


def read_obj_geometry(
    path: str | Path,
    *,
    limits: InspectionLimits | None = None,
    max_vertices: int = 250_000,
    max_faces: int = 500_000,
    max_face_corners: int = 2_000_000,
    max_texcoords: int = 500_000,
    max_normals: int = 500_000,
    require_uv: bool = False,
) -> dict:
    """Complete bounded source-index geometry; no physical correspondence or units.

    No sampling/decimation. Connectivity equality does not establish physical
    vertex identity across exports. File authorization belongs to the caller.
    """
    from .paths import file_record

    source, limits = Path(path), limits or InspectionLimits()
    for value in (
        limits.max_file_bytes,
        limits.max_text_bytes,
        limits.max_total_bytes,
        limits.max_files,
        limits.max_records,
        limits.max_line_bytes,
    ):
        _positive_limit(value)
    before = file_record(source, limits)
    _identity(source, limits)  # Preserve total/text/file limits before retention.
    if type(require_uv) is not bool:
        raise ExportError("OBJ_UV_REQUIREMENT_INVALID")
    parsed = inspect_obj(
        source,
        limits,
        retain_geometry=True,
        max_vertices=max_vertices,
        max_faces=max_faces,
        max_face_corners=max_face_corners,
        max_texcoords=max_texcoords,
        max_normals=max_normals,
    )
    raw = parsed.details["raw_geometry"]
    if require_uv and not parsed.details["all_faces_have_uv"]:
        raise ExportError("OBJ_REQUIRED_UV_MISSING")
    mesh = _Mesh(raw["vertices"], raw["faces"])
    if not mesh.vertices or not mesh.faces:
        raise ExportError("MESH_GEOMETRY_EMPTY")
    axes = list(zip(*mesh.vertices, strict=False))
    minimum = [min(axis) for axis in axes]
    maximum = [max(axis) for axis in axes]
    result = {
        "artifact": before,
        "vertices": [list(v) for v in mesh.vertices],
        "faces": [list(f) for f in mesh.faces],
        "vertex_count": len(mesh.vertices),
        "face_count": len(mesh.faces),
        "finite": True,
        "topology_sha256": _hash(mesh, list(range(len(mesh.faces))), len(mesh.vertices)),
        "aabb_min": minimum,
        "aabb_max": maximum,
        "extents": [_finite(b - a) for a, b in zip(minimum, maximum, strict=False)],
        "coordinate_space": "native_export_units_and_basis_uninterpreted",
        "index_scope": "zero_based_OBJ_source_indices_not_physical_vertex_ids",
        "texture_coordinates": raw["texture_coordinates"],
        "normals": raw["normals"],
        "face_corners": raw["face_corners"],
        "face_scopes": raw["face_scopes"],
        "scope_records": raw["scope_records"],
        "material_libraries": list(parsed.references),
        "all_faces_have_uv": parsed.details["all_faces_have_uv"],
        "corner_index_scope": "zero_based_v_vt_vn_resolved_at_face_record_null_when_absent",
        "uv_semantics_qualified": False,
        "native_pattern_binding_verified": False,
        "label_scope": "raw_OBJ_object_group_material_labels_not_native_IDs",
    }
    if file_record(source, limits) != before:
        raise ExportError("ARTIFACT_CHANGED_DURING_INSPECTION")
    return result
