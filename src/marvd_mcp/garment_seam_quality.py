"""Distances between observed semantic seam partners, never nearest boundaries.

An installed observation adapter supplies a complete, epoch-bound relation table
and rest-arc parameters for each explicitly mapped mesh boundary. Packed UVs and
current 3D chord lengths cannot stand in for those design arc parameters.
"""

from __future__ import annotations

import bisect
import math
from collections import Counter

MAX_SEAMS = 256
MAX_POINTS = 250_000


def _number(value):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError("SEAM_GAP_FINITE_VALUE_REQUIRED")
    return float(value)


def _boundary(mesh):
    vertices, faces = mesh.get("vertices"), mesh.get("faces")
    if (
        type(vertices) is not list
        or type(faces) is not list
        or not vertices
        or not faces
        or len(vertices) > MAX_POINTS
        or len(faces) > MAX_POINTS
    ):
        raise ValueError("SEAM_GAP_MESH_INVALID_OR_OVERSIZED")
    edges = Counter()
    for face in faces:
        if (
            type(face) is not list
            or len(face) != 3
            or len(set(face)) != 3
            or any(type(i) is not int or not 0 <= i < len(vertices) for i in face)
        ):
            raise ValueError("SEAM_GAP_TRIANGLE_INDEX_INVALID")
        for a, b in zip(face, face[1:] + face[:1], strict=False):
            edges[tuple(sorted((a, b)))] += 1
    return {edge for edge, count in edges.items() if count == 1}


def _endpoint(end, observation, boundaries):
    from .garment_quality import topology_digest

    if type(end) is not dict:
        raise ValueError("SEAM_GAP_ENDPOINT_INVALID")
    panel = end.get("panel_id")
    mesh = observation["garments"].get(panel)
    if type(mesh) is not dict or end.get("topology_sha256") != topology_digest(mesh):
        raise ValueError("SEAM_GAP_PANEL_TOPOLOGY_CHANGED")
    if panel not in boundaries:
        boundaries[panel] = _boundary(mesh)
    indices, parameters = end.get("vertex_indices"), end.get("rest_arc_parameters")
    if (
        type(indices) is not list
        or type(parameters) is not list
        or len(indices) != len(parameters)
        or not 2 <= len(indices) <= MAX_POINTS
        or len(set(indices)) != len(indices)
        or any(type(i) is not int or not 0 <= i < len(mesh["vertices"]) for i in indices)
    ):
        raise ValueError("SEAM_GAP_BOUNDARY_MAPPING_INVALID")
    if any(
        tuple(sorted((a, b))) not in boundaries[panel]
        for a, b in zip(indices, indices[1:], strict=False)
    ):
        raise ValueError("SEAM_GAP_MAPPED_CHAIN_IS_NOT_MESH_BOUNDARY")
    parameters = [_number(p) for p in parameters]
    if (
        parameters[0] != 0
        or parameters[-1] != 1
        or any(a >= b for a, b in zip(parameters, parameters[1:], strict=False))
    ):
        raise ValueError("SEAM_GAP_REST_ARC_PARAMETERS_INVALID")
    interval = end.get("normalized_arc_interval")
    if type(interval) is not list or len(interval) != 2:
        raise ValueError("SEAM_GAP_INTERVAL_UNOBSERVED")
    low, high = map(_number, interval)
    if not 0 <= low < high <= 1 or type(end.get("reverse")) is not bool:
        raise ValueError("SEAM_GAP_INTERVAL_OR_DIRECTION_INVALID")
    rest_length = _number(end.get("rest_length_mm"))
    if rest_length <= 0:
        raise ValueError("SEAM_GAP_REST_LENGTH_INVALID")
    points = []
    for i in indices:
        point = mesh["vertices"][i]
        if type(point) not in (list, tuple) or len(point) != 3:
            raise ValueError("SEAM_GAP_VERTEX_INVALID")
        points.append(tuple(_number(v) for v in point))

    # Parameter u follows this relationship's traversal, not native raw ordering.
    knots = [0.0, 1.0]
    for p in parameters[1:-1]:
        if low < p < high:
            u = (p - low) / (high - low)
            knots.append(1 - u if end["reverse"] else u)

    def at(u):
        p = low + (high - low) * (1 - u if end["reverse"] else u)
        index = min(len(parameters) - 2, max(0, bisect.bisect_right(parameters, p) - 1))
        t = (p - parameters[index]) / (parameters[index + 1] - parameters[index])
        return tuple(
            (1 - t) * a + t * b for a, b in zip(points[index], points[index + 1], strict=False)
        )

    return at, knots, rest_length * (high - low)


def measure_seam_gaps(observation, *, region=None):
    if (observation.get("seam_correspondence") or {}).get(
        "route"
    ) == "artifact_material_seam_curves_v2":
        from .generated_finalizer_seams import measure_artifact_seam_gaps

        return measure_artifact_seam_gaps(observation, region=region)
    """Exact maxima and integrated RMS for piecewise-linear paired boundaries.

    Completeness is against the compiler's expected seam IDs, including relations
    outside an optionally requested region. A malformed or stale pair makes the
    whole requested metric unknown; it cannot disappear from the denominator.
    Distances are between thin surfaces, without a solver/render thickness claim.
    """
    result = {
        "available": False,
        "max_mm": None,
        "rms_mm": None,
        "sample_count": 0,
        "coverage": 0,
        "seams": [],
        "region": region,
        "scope": "paired_thin_mesh_boundaries_in_design_arc_traversal",
        "reason_code": None,
    }
    try:
        binding = observation.get("seam_correspondence")
        if type(binding) is not dict:
            raise ValueError("SEAM_GAP_CORRESPONDENCE_UNAVAILABLE")
        if (
            binding.get("route") != "semantic_mesh_boundary_rest_arc_v1"
            or binding.get("source_semantics_verified") is not True
            or not binding.get("validation_receipts")
            or not observation.get("source_receipts")
        ):
            raise ValueError("SEAM_GAP_ROUTE_UNQUALIFIED")
        for key in ("document_id", "document_epoch", "mesh_epoch", "build_key"):
            if observation.get(key) is None or binding.get(key) != observation[key]:
                raise ValueError("SEAM_GAP_CORRESPONDENCE_STALE")
        expected, seams = observation.get("expected_seams"), binding.get("seams")
        if (
            type(expected) is not list
            or not 1 <= len(expected) <= MAX_SEAMS
            or any(type(i) is not str or not i for i in expected)
            or len(set(expected)) != len(expected)
            or type(seams) is not list
            or len(seams) != len(expected)
            or any(type(row) is not dict or type(row.get("id")) is not str for row in seams)
            or len({row["id"] for row in seams}) != len(seams)
            or {row["id"] for row in seams} != set(expected)
        ):
            raise ValueError("SEAM_GAP_EXPECTED_RELATION_COVERAGE_INCOMPLETE")
        if type(observation.get("garments")) is not dict or any(
            type(row.get(end)) is not dict for row in seams for end in ("first", "second")
        ):
            raise ValueError("SEAM_GAP_ENDPOINT_INVALID")
        if (
            sum(
                len(row.get(end, {}).get("vertex_indices", []))
                for row in seams
                for end in ("first", "second")
            )
            > MAX_POINTS
        ):
            raise ValueError("SEAM_GAP_POINT_BUDGET_EXCEEDED")
        boundaries, weighted_squared, lengths = {}, [], []
        for row in seams:
            if not row.get("native_relation_receipts"):
                raise ValueError("SEAM_GAP_NATIVE_RELATION_UNOBSERVED")
            first, ka, la = _endpoint(row.get("first"), observation, boundaries)
            second, kb, lb = _endpoint(row.get("second"), observation, boundaries)
            if row["first"]["panel_id"] == row["second"]["panel_id"]:
                chains = [end["vertex_indices"] for end in (row["first"], row["second"])]
                edge_sets = [
                    {tuple(sorted(pair)) for pair in zip(chain, chain[1:], strict=False)}
                    for chain in chains
                ]
                if edge_sets[0] & edge_sets[1]:
                    raise ValueError("SEAM_GAP_SELF_PARTNER_INVALID")
            if region is not None and row.get("region") != region:
                continue
            knots = sorted(set(ka + kb))
            differences = [
                tuple(a - b for a, b in zip(first(u), second(u), strict=False)) for u in knots
            ]
            maximum = max(math.hypot(*p) for p in differences)
            squared = math.fsum(
                (knots[i + 1] - knots[i])
                * math.fsum(
                    a * a + a * b + b * b
                    for a, b in zip(differences[i], differences[i + 1], strict=False)
                )
                / 3
                for i in range(len(knots) - 1)
            )
            length = (la + lb) / 2
            if not all(math.isfinite(v) for v in (maximum, squared, length)) or squared < 0:
                raise ValueError("SEAM_GAP_DERIVED_NUMBER_INVALID")
            result["seams"].append(
                {
                    "id": row["id"],
                    "max_mm": maximum,
                    "rms_mm": math.sqrt(squared),
                    "rest_pair_length_mm": length,
                    "sample_count": len(knots),
                }
            )
            weighted_squared.append(squared)
            lengths.append(length)
        if not lengths:
            raise ValueError("SEAM_GAP_REGION_UNOBSERVED")
        scale = max(lengths)
        weights = [length / scale for length in lengths]
        rms = math.sqrt(
            math.fsum(sq * w for sq, w in zip(weighted_squared, weights, strict=False))
            / math.fsum(weights)
        )
        if not math.isfinite(rms):
            raise ValueError("SEAM_GAP_DERIVED_NUMBER_INVALID")
        result.update(
            available=True,
            max_mm=max(row["max_mm"] for row in result["seams"]),
            rms_mm=rms,
            sample_count=sum(row["sample_count"] for row in result["seams"]),
            coverage=1,
        )
    except (ValueError, TypeError, KeyError, IndexError, ArithmeticError) as error:
        result.update(
            available=False,
            max_mm=None,
            rms_mm=None,
            sample_count=0,
            coverage=0,
            reason_code=str(error) or "SEAM_GAP_OBSERVATION_INVALID",
        )
    return result
