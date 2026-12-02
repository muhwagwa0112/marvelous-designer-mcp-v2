"""same-artifact material-space seam curves and exact gap integration.

Unlike the legacy vertex-boundary route, internal sewn lines may cross triangle
interiors. Every UV triangle crossing is a knot, so the 3D image of a straight
material edge is represented exactly on this serialized piecewise-linear mesh.
No native mesh epoch, persistent vertex identity or live repair claim is made.
"""

from __future__ import annotations

import bisect
import math
from copy import deepcopy

from marvd_mcp.garment_quality import topology_digest
from marvd_mcp.garment_sample_identity import validate_artifact_sample
from marvd_mcp.garment_uv_rest import material_positions

MAX_WORK = 1_000_000


def require(value, reason):
    if not value:
        raise ValueError(reason)


def _cross(a, b):
    return a[0] * b[1] - a[1] * b[0]


def _edge_knots(edge, rest, work):
    require(not edge.controls, "FINALIZER_CURVE_REQUIRES_APPROVED_LINEAR_EXECUTION_BOUND")
    a, b = (edge.start.x, edge.start.y), (edge.end.x, edge.end.y)
    d = (b[0] - a[0], b[1] - a[1])
    length2 = d[0] * d[0] + d[1] * d[1]
    require(length2 > 0, "FINALIZER_SEAM_ZERO_LENGTH")
    values = {0.0, 1.0}
    for triangle in rest["face_rest2d"]:
        for p, q in zip(triangle, triangle[1:] + triangle[:1], strict=False):
            work[0] += 1
            require(work[0] <= MAX_WORK, "FINALIZER_SEAM_INTERSECTION_BUDGET")
            e = (q[0] - p[0], q[1] - p[1])
            delta = (p[0] - a[0], p[1] - a[1])
            denominator = _cross(d, e)
            if abs(denominator) > 1e-12:
                t, u = _cross(delta, e) / denominator, _cross(delta, d) / denominator
                if 0 < t < 1 and -1e-10 <= u <= 1 + 1e-10:
                    values.add(t)
            elif abs(_cross(delta, d)) <= 1e-10 * math.sqrt(length2):
                for point in (p, q):
                    t = ((point[0] - a[0]) * d[0] + (point[1] - a[1]) * d[1]) / length2
                    if 0 < t < 1:
                        values.add(t)
    knots = sorted(values)
    points = [[a[0] + t * d[0], a[1] + t * d[1]] for t in knots]
    return knots, points, math.sqrt(length2)


def attach_artifact_seams(observation, recipe, *, native_relation_receipts):
    result = deepcopy(observation)
    result["expected_seams"] = [seam.id for seam in recipe.seams]
    if not recipe.seams:
        return result
    require(
        native_relation_receipts and result.get("rest_correspondence"),
        "FINALIZER_NATIVE_SEAM_AND_REST_SOURCES_REQUIRED",
    )
    rest = result["rest_correspondence"]
    sample = validate_artifact_sample(result["sample_identities"]["garment"])
    require(
        rest["sample_id"] == sample["sample_id"]
        and rest["source_artifact_sha256"] == sample["artifact"]["sha256"],
        "FINALIZER_SEAM_REST_SAMPLE_CHANGED",
    )
    patterns, work, records = {p.id: p for p in recipe.patterns}, [0], []
    for seam in recipe.seams:
        row = {"id": seam.id, "native_relation_receipts": deepcopy(native_relation_receipts)}
        for side in ("first", "second"):
            target = getattr(seam, side)
            pattern = patterns[target.pattern_id]
            paths = {
                "outline": pattern.outline,
                **{shape.id: shape.contour for shape in pattern.internal_shapes},
            }
            edges = [edge for edge in paths[target.shape_id].segments if edge.id == target.edge_id]
            require(len(edges) == 1, "FINALIZER_SEAM_DESIGN_EDGE_UNRESOLVED")
            mesh, panel_rest = (
                result["garments"][target.pattern_id],
                rest["panels"][target.pattern_id],
            )
            knots, points, length = _edge_knots(edges[0], panel_rest, work)
            positions = material_positions(mesh, panel_rest, points)
            row[side] = {
                "panel_id": target.pattern_id,
                "shape_id": target.shape_id,
                "edge_id": target.edge_id,
                "topology_sha256": topology_digest(mesh),
                "points_mm": positions,
                "rest_arc_parameters": knots,
                "rest_length_mm": length,
                "normalized_arc_interval": list(target.normalized_arc_interval),
                "reverse": target.reverse,
                "source_artifact_sha256": mesh["source_artifact"]["sha256"],
            }
        records.append(row)
    result["seam_correspondence"] = {
        "route": "artifact_material_seam_curves_v2",
        "claim_scope": "serialized_artifact_geometry",
        "live_repair_authority": False,
        "sample_id": sample["sample_id"],
        "document_instance": deepcopy(sample["document_instance"]),
        "source_artifact_sha256": sample["artifact"]["sha256"],
        "seams": records,
        "validation_receipts": [
            *deepcopy(rest["validation_receipts"]),
            *deepcopy(native_relation_receipts),
        ],
    }
    result["remaining"] = [
        x for x in result.get("remaining", []) if x != "FINALIZER_SEAM_ATTACHMENT_REQUIRED"
    ]
    return result


def measure_artifact_seam_gaps(observation, *, region=None):
    """New v2 branch in garment_seam_quality; its legacy epoch checks remain."""
    answer = {
        "available": False,
        "max_mm": None,
        "rms_mm": None,
        "sample_count": 0,
        "coverage": 0,
        "seams": [],
        "region": region,
        "scope": "same_serialized_artifact_material_seam_curves",
        "reason_code": None,
    }
    try:
        binding = observation["seam_correspondence"]
        sample = validate_artifact_sample(observation["sample_identities"]["garment"])
        require(
            binding["route"] == "artifact_material_seam_curves_v2"
            and binding["sample_id"] == sample["sample_id"]
            and binding["document_instance"] == sample["document_instance"]
            and binding["source_artifact_sha256"] == sample["artifact"]["sha256"]
            and binding["validation_receipts"]
            and observation["source_receipts"],
            "FINALIZER_SEAM_SAMPLE_PROVENANCE_CHANGED",
        )
        rows = binding["seams"]
        require(
            len(rows) == len(observation["expected_seams"])
            and {r["id"] for r in rows} == set(observation["expected_seams"]),
            "FINALIZER_SEAM_COVERAGE_CHANGED",
        )

        def endpoint(end):
            mesh = observation["garments"][end["panel_id"]]
            require(
                end["topology_sha256"] == topology_digest(mesh)
                and end["source_artifact_sha256"] == mesh["source_artifact"]["sha256"],
                "FINALIZER_SEAM_TOPOLOGY_CHANGED",
            )
            knots, points = end["rest_arc_parameters"], end["points_mm"]
            require(
                len(knots) == len(points) >= 2
                and knots[0] == 0
                and knots[-1] == 1
                and all(a < b for a, b in zip(knots, knots[1:], strict=False)),
                "FINALIZER_SEAM_KNOTS_CHANGED",
            )
            low, high = end["normalized_arc_interval"]
            require(
                0 <= low < high <= 1 and type(end["reverse"]) is bool,
                "FINALIZER_SEAM_INTERVAL_CHANGED",
            )

            def at(u):
                t = low + (high - low) * (1 - u if end["reverse"] else u)
                i = min(len(knots) - 2, max(0, bisect.bisect_right(knots, t) - 1))
                ratio = (t - knots[i]) / (knots[i + 1] - knots[i])
                return [
                    (1 - ratio) * a + ratio * b
                    for a, b in zip(points[i], points[i + 1], strict=True)
                ]

            fractions = [((t - low) / (high - low)) for t in knots if low < t < high]
            return (
                at,
                [0.0, 1.0, *[1 - t if end["reverse"] else t for t in fractions]],
                end["rest_length_mm"] * (high - low),
            )

        squared, lengths = [], []
        for row in rows:
            require(row["native_relation_receipts"], "FINALIZER_NATIVE_SEAM_RELATION_UNOBSERVED")
            if region is not None and row.get("region") != region:
                continue
            first, ka, la = endpoint(row["first"])
            second, kb, lb = endpoint(row["second"])
            knots = sorted(set(ka + kb))
            differences = [[a - b for a, b in zip(first(t), second(t), strict=True)] for t in knots]
            integral = math.fsum(
                (knots[i + 1] - knots[i])
                * math.fsum(
                    a * a + a * b + b * b
                    for a, b in zip(differences[i], differences[i + 1], strict=True)
                )
                / 3
                for i in range(len(knots) - 1)
            )
            maximum, length = max(math.hypot(*v) for v in differences), (la + lb) / 2
            require(
                math.isfinite(integral) and integral >= 0 and length > 0,
                "FINALIZER_SEAM_NUMBER_INVALID",
            )
            answer["seams"].append(
                {
                    "id": row["id"],
                    "max_mm": maximum,
                    "rms_mm": math.sqrt(integral),
                    "rest_pair_length_mm": length,
                    "sample_count": len(knots),
                }
            )
            squared.append(integral)
            lengths.append(length)
        require(lengths, "FINALIZER_SEAM_REGION_UNOBSERVED")
        answer.update(
            available=True,
            coverage=1,
            max_mm=max(row["max_mm"] for row in answer["seams"]),
            rms_mm=math.sqrt(
                math.fsum(a * b for a, b in zip(squared, lengths, strict=True)) / math.fsum(lengths)
            ),
            sample_count=sum(row["sample_count"] for row in answer["seams"]),
        )
    except (ValueError, KeyError, TypeError, IndexError, ArithmeticError) as error:
        answer.update(
            available=False,
            coverage=0,
            max_mm=None,
            rms_mm=None,
            sample_count=0,
            reason_code=str(error),
        )
    return answer
