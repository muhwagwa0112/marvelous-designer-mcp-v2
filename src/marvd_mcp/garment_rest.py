"""Source-qualified planar rest capture; no build or exporter is qualified here.

Contour anchors and export vertex-order retention must be independently observed
by installed native code. Neither a matching topology hash, UV coordinates, nor
GarmentSpec values establish that correspondence. The math below fits a rigid
unit-scale plane only after those observations have been admitted.
"""

from __future__ import annotations

import hashlib
import heapq
import json
import math
from collections import Counter
from copy import deepcopy

from .garment_quality import topology_digest
from .geometry.model import GeometryError, Point, Segment
from .presets.export_profiles import ExportError
from .scene.snapshots import ObservedSnapshot
from .shared.codec import canonical_bytes, digest
from .shared.protocol import ProtocolError
from .workflows.recipes import StageExecutionContext


class RestCaptureUnavailable(ValueError):
    def __init__(self, reason_code):
        self.reason_code = reason_code
        super().__init__(reason_code)


def _require(condition, reason):
    if not condition:
        raise RestCaptureUnavailable(reason)


def _hash(value):
    result = hashlib.sha256()
    for chunk in json.JSONEncoder(
        sort_keys=True, separators=(",", ":"), allow_nan=False
    ).iterencode(value):
        result.update(chunk.encode("utf-8"))
    return result.hexdigest()


def _receipts(value):
    return type(value) is list and bool(value) and all(type(row) is dict and row for row in value)


def _vector(value, count):
    _require(
        type(value) in (list, tuple)
        and len(value) == count
        and all(type(x) in (int, float) and math.isfinite(x) for x in value),
        "REST_FINITE_VECTOR_REQUIRED",
    )
    return tuple(float(x) for x in value)


def _sub(a, b):
    return tuple(x - y for x, y in zip(a, b, strict=False))


def _dot(a, b):
    return math.fsum(x * y for x, y in zip(a, b, strict=False))


def _norm(a):
    return math.sqrt(_dot(a, a))


def _unit(a):
    length = _norm(a)
    _require(length > 1e-12, "REST_NONCOLLINEAR_ANCHORS_REQUIRED")
    return tuple(x / length for x in a)


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _point(edge, t):
    rows = [(p.x, p.y) for p in (edge.start, *edge.controls, edge.end)]
    while len(rows) > 1:
        rows = [
            tuple((1 - t) * a + t * b for a, b in zip(first, second, strict=False))
            for first, second in zip(rows, rows[1:], strict=False)
        ]
    return rows[0]


def _prefix(edge, t):
    rows = [(p.x, p.y) for p in (edge.start, *edge.controls, edge.end)]
    starts = [rows[0]]
    while len(rows) > 1:
        rows = [
            tuple((1 - t) * a + t * b for a, b in zip(first, second, strict=False))
            for first, second in zip(rows, rows[1:], strict=False)
        ]
        starts.append(rows[0])
    return Segment(
        edge.id,
        Point(*starts[0]),
        Point(*starts[-1]),
        tuple(Point(*point) for point in starts[1:-1]),
    )


def _rest_arc_length(edge, *, tolerance_mm=1e-6):
    """Global chord/control-polygon bounds for analytic line/quadratic/cubic arcs.

    Refine the largest remaining error rather than assigning the same parameter
    budget to unequal-curvature subarcs. The result is returned only when the
    complete arc's upper/lower bound gap meets the absolute error budget.
    """
    polygon = [(p.x, p.y) for p in (edge.start, *edge.controls, edge.end)]

    def bounds(points):
        low = math.dist(points[0], points[-1])
        high = math.fsum(math.dist(a, b) for a, b in zip(points, points[1:], strict=False))
        return low, max(low, high)

    low, high = bounds(polygon)
    heap, sequence = [(-(high - low), 0, polygon, low, high)], 0
    error = high - low
    lower = low
    while error > tolerance_mm:
        _require(len(heap) < 16_384, "REST_ANALYTIC_ARC_BUDGET_EXCEEDED")
        _, _, points, old_low, old_high = heapq.heappop(heap)
        levels = [points]
        while len(levels[-1]) > 1:
            levels.append(
                [
                    tuple((x + y) / 2 for x, y in zip(a, b, strict=False))
                    for a, b in zip(levels[-1], levels[-1][1:], strict=False)
                ]
            )
        children = ([level[0] for level in levels], [level[-1] for level in reversed(levels)])
        child_bounds = []
        for child in children:
            lo, hi = bounds(child)
            sequence += 1
            heapq.heappush(heap, (-(hi - lo), sequence, child, lo, hi))
            child_bounds.append((lo, hi))
        lower = math.fsum((lower, -old_low, *(row[0] for row in child_bounds)))
        error = max(
            0.0, math.fsum((error, -(old_high - old_low), *(hi - lo for lo, hi in child_bounds)))
        )
    return lower + error / 2


def _arc_point(edge, ratio):
    if ratio in (0, 1) or not edge.controls:
        return _point(edge, ratio)
    length = _rest_arc_length(edge)
    low, high = 0.0, 1.0
    for _ in range(48):
        t = (low + high) / 2
        measured = _rest_arc_length(_prefix(edge, t))
        if measured < ratio * length:
            low = t
        else:
            high = t
    return _point(edge, (low + high) / 2)


def _paths(pattern):
    return {
        "outline": pattern.outline.millimetres(),
        **{shape.id: shape.contour.millimetres() for shape in pattern.internal_shapes},
    }


def _source_paths(pattern):
    return {
        name: {
            "closed": path.closed,
            "edges": [
                {
                    "id": edge.id,
                    "start_mm": [edge.start.x, edge.start.y],
                    "end_mm": [edge.end.x, edge.end.y],
                    "controls_mm": [[p.x, p.y] for p in edge.controls],
                }
                for edge in path.segments
            ],
        }
        for name, path in _paths(pattern).items()
    }


def _expected_anchors(pattern, seams):
    points, edges = {}, {}
    for shape_id, path in _paths(pattern).items():
        for edge in path.segments:
            edges[(shape_id, edge.id)] = edge
            for endpoint, point in (("start", edge.start), ("end", edge.end)):
                points[("contour", shape_id, edge.id, endpoint)] = (point.x, point.y)
    for seam in seams:
        for side in ("first", "second"):
            target = getattr(seam, side)
            if target.pattern_id != pattern.id:
                continue
            edge = edges[(target.shape_id, target.edge_id)]
            ratios = target.normalized_arc_interval
            if target.reverse:
                ratios = tuple(reversed(ratios))
            for endpoint, ratio in zip(("start", "end"), ratios, strict=False):
                points[("seam", seam.id, side, endpoint)] = _arc_point(edge, ratio)
    return points, edges


def fit_planar_panel(
    mesh, *, pattern, seams, requested_grainline, qualification, tolerance_mm=0.001
):
    """Pure rigid geometry validation; this function grants no native provenance.

    Anchors use exact keys [contour,shape,edge,start|end] or
    [seam,seam_id,first|second,start|end]. Boundary samples use analytic Bezier
    parameter t with independently observed vertex indexes, never nearest points.
    requested_grainline=None calculates boundary/rest geometry only; the concrete
    source permits that only for a locked seam profile without required strain.
    """
    _require(
        type(tolerance_mm) in (int, float)
        and math.isfinite(tolerance_mm)
        and 0 < tolerance_mm <= 0.001,
        "REST_TOLERANCE_INVALID",
    )
    vertices = [_vector(row, 3) for row in mesh["vertices"]]
    faces = mesh["faces"]
    _require(
        vertices
        and type(faces) is list
        and faces
        and all(
            type(face) is list
            and len(face) == 3
            and len(set(face)) == 3
            and all(type(i) is int and 0 <= i < len(vertices) for i in face)
            for face in faces
        ),
        "REST_TRIANGLE_TOPOLOGY_INVALID",
    )
    expected, edges = _expected_anchors(pattern, seams)
    _require(
        qualification.get("source_paths_sha256") == digest(_source_paths(pattern)),
        "REST_NATIVE_CONTOUR_READBACK_CHANGED",
    )
    rows = qualification.get("anchors")
    _require(
        type(rows) is list and len(rows) == len(expected), "REST_COMPLETE_SEMANTIC_ANCHORS_REQUIRED"
    )
    anchors, seen = [], set()
    for row in rows:
        _require(
            type(row) is dict
            and type(row.get("key")) is list
            and all(type(key) is str for key in row["key"]),
            "REST_ANCHOR_SCHEMA_INVALID",
        )
        key, index = tuple(row["key"]), row.get("vertex_index")
        _require(
            key in expected
            and key not in seen
            and type(index) is int
            and 0 <= index < len(vertices)
            and _receipts(row.get("validation_receipts")),
            "REST_SEMANTIC_ANCHOR_UNQUALIFIED",
        )
        point = _vector(row.get("point_mm"), 2)
        _require(math.dist(point, expected[key]) <= tolerance_mm, "REST_SOURCE_ANCHOR_CHANGED")
        seen.add(key)
        anchors.append((point, vertices[index]))
    origin2, origin3 = anchors[0]
    second = next((row for row in anchors if math.dist(row[0], origin2) > tolerance_mm), None)
    _require(second is not None, "REST_NONCOLLINEAR_ANCHORS_REQUIRED")
    x2 = _unit(_sub(second[0], origin2))
    y2 = (-x2[1], x2[0])
    third = next(
        (row for row in anchors if abs(_dot(_sub(row[0], origin2), y2)) > tolerance_mm), None
    )
    _require(third is not None, "REST_NONCOLLINEAR_ANCHORS_REQUIRED")
    x3 = _unit(_sub(second[1], origin3))
    d3 = _sub(third[1], origin3)
    off3 = tuple(d3[i] - _dot(d3, x3) * x3[i] for i in range(3))
    sign = 1 if _dot(_sub(third[0], origin2), y2) > 0 else -1
    y3 = tuple(sign * x for x in _unit(off3))
    normal = _cross(x3, y3)
    actual_normal = _unit(_vector(qualification.get("normal_world3d"), 3))
    _require(
        _dot(normal, actual_normal) > 1 - 1e-8
        and _receipts(qualification.get("normal_validation_receipts")),
        "REST_PANEL_DIRECTION_UNQUALIFIED",
    )

    def world(point):
        delta = _sub(point, origin2)
        return tuple(
            origin3[i] + _dot(delta, x2) * x3[i] + _dot(delta, y2) * y3[i] for i in range(3)
        )

    for point, observed in anchors:
        _require(
            math.dist(world(point), observed) <= tolerance_mm, "REST_RIGID_SCALE_OR_ANCHOR_MISMATCH"
        )
    rest_vertices = []
    for vertex in vertices:
        delta = _sub(vertex, origin3)
        _require(abs(_dot(delta, normal)) <= tolerance_mm, "REST_MESH_NOT_PLANAR")
        rest_vertices.append(
            [origin2[i] + _dot(delta, x3) * x2[i] + _dot(delta, y3) * y2[i] for i in range(2)]
        )
    incidence = Counter(
        tuple(sorted((face[i], face[(i + 1) % 3]))) for face in faces for i in range(3)
    )
    _require(all(count <= 2 for count in incidence.values()), "REST_NONMANIFOLD_SURFACE")
    boundary = {index for edge, count in incidence.items() if count == 1 for index in edge}
    samples = qualification.get("boundary_samples")
    _require(
        type(samples) is list
        and samples
        and _receipts(qualification.get("boundary_validation_receipts")),
        "REST_COMPLETE_CONTOUR_MAPPING_REQUIRED",
    )
    mapped_boundary = set()
    for sample in samples:
        key = sample.get("shape_id"), sample.get("edge_id")
        index, t = sample.get("vertex_index"), sample.get("t")
        _require(
            key in edges
            and type(index) is int
            and 0 <= index < len(vertices)
            and type(t) in (int, float)
            and math.isfinite(t)
            and 0 <= t <= 1,
            "REST_BOUNDARY_PARAMETER_UNQUALIFIED",
        )
        point = _point(edges[key], t)
        _require(
            math.dist(world(point), vertices[index]) <= tolerance_mm,
            "REST_BOUNDARY_GEOMETRY_MISMATCH",
        )
        if key[0] == "outline":
            mapped_boundary.add(index)
    _require(mapped_boundary == boundary, "REST_BOUNDARY_MAPPING_INCOMPLETE")
    actual_grain = None
    if requested_grainline is not None:
        grain = qualification.get("grainline") or {}
        actual_grain = _vector(grain.get("vector_rest2d"), 2)
        requested = _unit(_vector(requested_grainline, 2))
        direction = _unit(actual_grain)
        _require(
            _dot(direction, requested) > 1 - 1e-8 and _receipts(grain.get("validation_receipts")),
            "REST_NATIVE_GRAINLINE_UNQUALIFIED",
        )
        world_grain = _unit(_vector(grain.get("vector_world3d"), 3))
        mapped = _unit(
            tuple(_dot(actual_grain, x2) * x3[i] + _dot(actual_grain, y2) * y3[i] for i in range(3))
        )
        _require(_dot(mapped, world_grain) > 1 - 1e-8, "REST_NATIVE_GRAINLINE_DIRECTION_MISMATCH")
    corners = [[rest_vertices[index] for index in face] for face in faces]
    for face, rest in zip(faces, corners, strict=False):
        current = [vertices[index] for index in face]
        _require(
            _dot(_cross(_sub(current[1], current[0]), _sub(current[2], current[0])), normal)
            > 1e-12,
            "REST_TRIANGLE_DIRECTION_INVALID",
        )
        first, second = _sub(rest[1], rest[0]), _sub(rest[2], rest[0])
        determinant = first[0] * second[1] - first[1] * second[0]
        scale = max(*(abs(x) for x in (*first, *second)), 1e-12)
        _require(
            math.isfinite(determinant) and abs(determinant) > scale * scale * 1e-12,
            "REST_TRIANGLE_SINGULAR",
        )
    return {
        "topology_sha256": topology_digest(mesh),
        "face_rest2d": corners,
        "grainline": list(actual_grain) if actual_grain is not None else None,
        "source_paths_sha256": qualification["source_paths_sha256"],
        "rigid_planar_transform": {
            "origin_rest2d_mm": list(origin2),
            "origin_world3d_mm": list(origin3),
            "x_rest2d": list(x2),
            "y_rest2d": list(y2),
            "x_world3d": list(x3),
            "y_world3d": list(y3),
            "normal_world3d": list(normal),
            "residual_tolerance_mm": tolerance_mm,
        },
    }


class GarmentPlanarRestObserver:
    """Concrete parent phase + attachment; only source qualifications admit exports.

    The installed qualification is an ObservedSnapshot for the native session:
    contract=verified_planar_rest_v1, exact measurement scope/profiles, independent
    validation_receipts, pristine_state=undeformed_before_arrangement with receipts,
    and vertex_order_retention (independently_verified_export_vertex_order_v1,
    through_simulation, build_key, garment_profile_sha256, validation_receipts).
    Each panels[id] contains source_paths_sha256 of the actual native analytic
    contours, exact native_target, anchors and boundary_samples as documented by
    fit_planar_panel, observed world normal and actual 2D/3D grainline readback.
    Grainline, normal, boundary and every semantic anchor retain validation receipts.
    A locked seam-only profile can capture boundary_rest_arc_only with grain=None;
    normal/contour/pristine/order/anchor proofs and nonsingular faces still apply.
    Installed code must renew the qualification when the measurement scope changes;
    a matching topology digest never supplies export vertex-order authority.
    """

    def __init__(self, session, measurement, *, qualification=None):
        from .garment_observation import GarmentMeasurementObserver

        _require(
            isinstance(measurement, GarmentMeasurementObserver) and measurement.session is session,
            "REST_MEASUREMENT_SOURCE_REQUIRED",
        )
        self.session, self.measurement, self.qualification = session, measurement, qualification
        self._capture = None

    @staticmethod
    def _boundary_only(plan):
        """Only the locked profile can omit material-grain observation, never a request flag."""
        profile = getattr(plan.spec, "quality_profile", None)
        if not callable(getattr(profile, "model_dump", None)):
            return False
        metrics = profile.model_dump(mode="json").get("metrics", {})
        required = [
            name
            for name, rule in metrics.items()
            if type(rule) is dict and rule.get("required", True) is True
        ]
        return any(name.startswith("seam_gap_") for name in required) and not any(
            name.startswith(("warp_strain", "weft_strain", "shear_deg")) for name in required
        )

    def capture_diagnostics(self):
        captured = self._capture
        scope = captured["rest"]["observation_scope"] if captured is not None else "unavailable"
        return {
            "route": "verified_planar_capture",
            "captured": captured is not None,
            "observation_scope": scope,
            "material_grainline_observed": scope == "material_rest2d",
            "remaining": ["MATERIAL_GRAINLINE_UNOBSERVED"]
            if scope == "boundary_rest_arc_only"
            else ["REST_CAPTURE_REQUIRED"]
            if captured is None
            else [],
        }

    def _qualify(self, context, *, capture):
        _require(isinstance(context, StageExecutionContext), "PARENT_STAGE_CONTEXT_REQUIRED")
        context.require(self.session)
        _require(
            getattr(self.session, "evidence_origin", None) == "md_native",
            "REST_NATIVE_SESSION_REQUIRED",
        )
        value = self.qualification
        _require(
            isinstance(value, ObservedSnapshot) and value.source is self.session,
            "REST_SOURCE_QUALIFICATION_REQUIRED",
        )
        value = deepcopy(value.value)
        _require(
            value.get("contract") == "verified_planar_rest_v1"
            and _receipts(value.get("validation_receipts")),
            "REST_ROUTE_UNQUALIFIED",
        )
        _, scope = self.measurement._snapshot(context)
        profiles = {role: digest(config) for role, config in self.measurement.configs.items()}
        _require(value.get("profiles") == profiles, "REST_EXPORT_PROFILE_CHANGED")
        _require(
            canonical_bytes(value.get("scope")) == canonical_bytes(scope),
            "REST_QUALIFICATION_STALE",
        )
        if capture:
            pristine = value.get("pristine_state") or {}
            _require(
                pristine.get("state") == "undeformed_before_arrangement"
                and _receipts(pristine.get("validation_receipts")),
                "REST_PRISTINE_STATE_UNQUALIFIED",
            )
        else:
            _require(self._capture is not None, "REST_CAPTURE_REQUIRED")
            for key in (
                "session_id",
                "document_id",
                "document_generation",
                "instance",
                "runtime_fingerprint",
                "document_epoch",
                "mesh_epoch",
            ):
                _require(
                    canonical_bytes(scope.get(key))
                    == canonical_bytes(self._capture["scope"].get(key)),
                    "REST_CORRESPONDENCE_STALE",
                )
        order = value.get("vertex_order_retention") or {}
        _require(
            order.get("contract") == "independently_verified_export_vertex_order_v1"
            and order.get("through_simulation") is True
            and order.get("build_key") == scope["runtime_fingerprint"]
            and order.get("garment_profile_sha256") == profiles["garment"]
            and _receipts(order.get("validation_receipts")),
            "REST_VERTEX_ORDER_RETENTION_UNQUALIFIED",
        )
        return value, scope, profiles

    def capture(self, context, plan):
        # This entire source/effect qualification precedes the first export.
        self._capture = None
        qualification, scope, profiles = self._qualify(context, capture=True)
        patterns = {pattern.id: pattern for pattern in plan.recipe.patterns}
        panel_qualifications = qualification.get("panels")
        _require(
            type(panel_qualifications) is dict
            and set(panel_qualifications) == set(patterns)
            and all(
                type(row) is dict and _receipts(row.get("validation_receipts"))
                for row in panel_qualifications.values()
            ),
            "REST_NATIVE_PANEL_MAPPING_UNQUALIFIED",
        )
        grains = {panel.id: [panel.grainline.x, panel.grainline.y] for panel in plan.spec.panels}
        boundary_only = self._boundary_only(plan)
        # Reject missing semantic/grain observability before creating any export.
        for name, pattern in patterns.items():
            row = panel_qualifications[name]
            expected, _ = _expected_anchors(pattern, plan.recipe.seams)
            anchors = row.get("anchors")
            _require(
                row.get("source_paths_sha256") == digest(_source_paths(pattern))
                and type(anchors) is list
                and len(anchors) == len(expected)
                and all(
                    type(anchor) is dict
                    and type(anchor.get("key")) is list
                    and all(type(part) is str for part in anchor["key"])
                    and _receipts(anchor.get("validation_receipts"))
                    for anchor in anchors
                )
                and {tuple(anchor["key"]) for anchor in anchors} == set(expected),
                "REST_COMPLETE_SEMANTIC_ANCHORS_REQUIRED",
            )
            _require(
                type(row.get("native_target")) is dict and row["native_target"],
                "REST_NATIVE_PANEL_TARGET_REQUIRED",
            )
            for anchor in anchors:
                _require(
                    type(anchor.get("vertex_index")) is int
                    and anchor["vertex_index"] >= 0
                    and math.dist(
                        _vector(anchor.get("point_mm"), 2), expected[tuple(anchor["key"])]
                    )
                    <= 0.001,
                    "REST_SOURCE_ANCHOR_CHANGED",
                )
            if not boundary_only:
                grain = row.get("grainline") or {}
                actual = _unit(_vector(grain.get("vector_rest2d"), 2))
                requested = _unit(_vector(grains[name], 2))
                _require(
                    _dot(actual, requested) > 1 - 1e-8
                    and _receipts(grain.get("validation_receipts")),
                    "REST_NATIVE_GRAINLINE_UNQUALIFIED",
                )
                _unit(_vector(grain.get("vector_world3d"), 3))
            _unit(_vector(row.get("normal_world3d"), 3))
            _require(
                _receipts(row.get("normal_validation_receipts"))
                and type(row.get("boundary_samples")) is list
                and row["boundary_samples"]
                and _receipts(row.get("boundary_validation_receipts")),
                "REST_COMPLETE_CONTOUR_MAPPING_REQUIRED",
            )
        observation = self.measurement.observe(
            context,
            expected_panels=list(patterns),
            avatar_ref=plan.spec.avatar_ref,
            phase_key=(plan.plan_id, "rest_capture"),
        )
        _require(self.measurement.admits(observation), "REST_MEASUREMENT_NOT_ADMITTED")
        _require(
            observation.get("scope") == scope
            and observation.get("measurement_profiles") == profiles,
            "REST_ACQUISITION_SCOPE_CHANGED",
        )
        panels, lineage = {}, {}
        for name, mesh in observation["garments"].items():
            row = panel_qualifications[name]
            _require(
                canonical_bytes(row.get("native_target"))
                == canonical_bytes(mesh.get("native_target")),
                "REST_NATIVE_PANEL_TARGET_CHANGED",
            )
            panels[name] = fit_planar_panel(
                mesh,
                pattern=patterns[name],
                seams=plan.recipe.seams,
                requested_grainline=None if boundary_only else grains[name],
                qualification=row,
            )
            lineage[name] = self._lineage(mesh)
        receipts = [
            *qualification["validation_receipts"],
            *qualification["pristine_state"]["validation_receipts"],
            *qualification["vertex_order_retention"]["validation_receipts"],
            *observation["source_receipts"],
            *(
                receipt
                for row in panel_qualifications.values()
                for receipt in row["validation_receipts"]
            ),
            *(
                receipt
                for row in panel_qualifications.values()
                for receipt in ([] if boundary_only else row["grainline"]["validation_receipts"])
            ),
            *(
                receipt
                for row in panel_qualifications.values()
                for receipt in row["normal_validation_receipts"]
            ),
            *(
                receipt
                for row in panel_qualifications.values()
                for receipt in row["boundary_validation_receipts"]
            ),
            *(
                receipt
                for row in panel_qualifications.values()
                for anchor in row["anchors"]
                for receipt in anchor["validation_receipts"]
            ),
        ]
        rest = {
            "route": "verified_planar_capture",
            "source_semantics_verified": True,
            "observation_scope": "boundary_rest_arc_only" if boundary_only else "material_rest2d",
            "vertex_order_retention_verified": True,
            "validation_receipts": receipts,
            "panels": panels,
            **{
                key: observation[key]
                for key in ("document_id", "document_epoch", "mesh_epoch", "build_key")
            },
        }
        self._capture = deepcopy(
            {
                "scope": scope,
                "profiles": profiles,
                "lineage": lineage,
                "rest": rest,
                "plan_id": plan.plan_id,
                "qualification": qualification,
            }
        )
        return deepcopy(rest)

    @staticmethod
    def _lineage(mesh):
        _require(
            type(mesh.get("source_vertex_indices")) is list
            and len(mesh["source_vertex_indices"]) == len(mesh["vertices"])
            and all(type(i) is int and i >= 0 for i in mesh["source_vertex_indices"])
            and len(set(mesh["source_vertex_indices"])) == len(mesh["vertices"])
            and type(mesh.get("source_face_indices")) is list
            and len(mesh["source_face_indices"]) == len(mesh["faces"])
            and all(type(i) is int and i >= 0 for i in mesh["source_face_indices"])
            and len(set(mesh["source_face_indices"])) == len(mesh["faces"])
            and type(mesh.get("index_scope")) is str
            and bool(mesh["index_scope"])
            and type(mesh.get("native_target")) is dict
            and mesh["native_target"],
            "REST_EXPLICIT_EXPORT_INDEX_LINEAGE_REQUIRED",
        )
        return _hash(
            {
                key: mesh.get(key)
                for key in (
                    "source_vertex_indices",
                    "source_face_indices",
                    "native_target",
                    "faces",
                    "index_scope",
                )
            }
        )

    def current(self, observation, *, context):
        qualification, scope, _ = self._qualify(context, capture=False)
        _require(self.measurement.admits(observation), "REST_MEASUREMENT_NOT_ADMITTED")
        capture = self._capture
        _require(
            observation.get("measurement_profiles") == capture["profiles"]
            and observation.get("scope") == scope
            and set(observation["garments"]) == set(capture["lineage"]),
            "REST_EXPORT_PROFILE_OR_TARGET_CHANGED",
        )
        rest = capture["rest"]
        for key in ("document_id", "document_epoch", "mesh_epoch", "build_key"):
            _require(observation.get(key) == rest[key], "REST_CORRESPONDENCE_STALE")
        for name, mesh in observation["garments"].items():
            row = qualification.get("panels", {}).get(name) or {}
            current_grain = row.get("grainline") or {}
            captured_grain = rest["panels"][name]["grainline"]
            _require(
                row.get("source_paths_sha256") == rest["panels"][name]["source_paths_sha256"],
                "REST_NATIVE_CONTOUR_CHANGED",
            )
            if captured_grain is not None:
                _require(
                    _receipts(current_grain.get("validation_receipts"))
                    and _dot(
                        _unit(_vector(current_grain.get("vector_rest2d"), 2)), _unit(captured_grain)
                    )
                    > 1 - 1e-8,
                    "REST_NATIVE_GRAINLINE_CHANGED",
                )
            _require(
                self._lineage(mesh) == capture["lineage"][name]
                and topology_digest(mesh) == rest["panels"][name]["topology_sha256"],
                "REST_VERTEX_ORDER_OR_CONNECTIVITY_CHANGED",
            )
        return deepcopy(rest)

    def attach(self, observation, *, context):
        result = deepcopy(observation)
        for mesh in result.get("garments", {}).values():
            mesh.pop("grainline", None)
        try:
            rest = self.current(observation, context=context)
        except (RestCaptureUnavailable, ExportError) as error:
            result["rest_correspondence"] = None
            result.setdefault("remaining", []).append(getattr(error, "reason_code", str(error)))
            return result
        result["rest_correspondence"] = rest
        for name, mesh in result["garments"].items():
            grain = rest["panels"][name]["grainline"]
            if grain is not None:
                mesh["grainline"] = grain
        if rest["observation_scope"] == "boundary_rest_arc_only":
            result.setdefault("remaining", []).append("MATERIAL_GRAINLINE_UNOBSERVED")
        result["remaining"] = [
            reason
            for reason in result.get("remaining", [])
            if reason != "REST_CORRESPONDENCE_UNAVAILABLE"
        ]
        return result

    def boundary_chains(self, observation, *, context, plan):
        """Actual full mesh boundary chains in logical forward rest-arc order.

        Analytic t is converted with Bezier arc integration, never current 3D
        chord lengths. Consecutive samples must be actual mesh boundary edges;
        skipping an intermediate vertex or choosing between duplicate copies fails.
        """
        rest = self.current(observation, context=context)
        _require(self._capture["plan_id"] == plan.plan_id, "SEAM_REST_PLAN_CHANGED")
        patterns = {pattern.id: pattern for pattern in plan.recipe.patterns}
        _require(set(patterns) == set(rest["panels"]), "SEAM_REST_PANEL_SET_CHANGED")
        panels = {}
        for name, pattern in patterns.items():
            row = self._capture["qualification"]["panels"][name]
            _require(
                digest(_source_paths(pattern)) == row["source_paths_sha256"],
                "SEAM_REST_ANALYTIC_CONTOUR_CHANGED",
            )
            panels[name] = _boundary_chains(observation["garments"][name], pattern, row)
        return {
            "panels": panels,
            "validation_receipts": deepcopy(rest["validation_receipts"]),
            "rest_correspondence": rest,
        }

    def phase_handler(self, job_context, plan, context):
        _require(
            getattr(job_context, "garment_observer", None) is self.measurement,
            "REST_PARENT_MEASUREMENT_REQUIRED",
        )
        start = len(self.measurement.records)
        try:
            rest = self.capture(context, plan)
            return {
                "status": "ok",
                "postcondition_state": "passed",
                "effect_state": "applied",
                "rest_correspondence": rest,
            }
        except (
            RestCaptureUnavailable,
            GeometryError,
            ExportError,
            ProtocolError,
            OSError,
        ) as error:
            records = self.measurement.records[start:]
            exports = [record["export"] for record in records]
            unknown = any(row.get("effect_state") == "unknown" for row in exports) or (
                bool(exports) and isinstance(error, ProtocolError)
            )
            effect = (
                "unknown"
                if unknown
                else "applied"
                if any(row.get("effect_state") == "applied" for row in exports)
                else "none"
            )
            return {
                "status": "unknown_outcome"
                if unknown
                else "precondition_failed"
                if effect == "none"
                else "unverified",
                "effect_state": effect,
                "postcondition_state": "unavailable",
                "reason_code": getattr(error, "reason_code", str(error)),
                "exports": deepcopy(records),
            }


def _boundary_chains(mesh, pattern, qualification):
    """Pure chain validation after source admission; this helper grants no authority."""
    incidence = Counter(
        tuple(sorted((face[i], face[(i + 1) % 3]))) for face in mesh["faces"] for i in range(3)
    )
    _require(all(count <= 2 for count in incidence.values()), "SEAM_REST_NONMANIFOLD_BOUNDARY")
    boundary = {edge for edge, count in incidence.items() if count == 1}
    paths = {}
    for shape_id, contour in _paths(pattern).items():
        bound = {}
        for edge in contour.segments:
            if shape_id != "outline":
                # Internal drawing lines are not thin-surface mesh boundaries.
                continue
            samples = []
            for anchor in qualification["anchors"]:
                key = anchor["key"]
                if key[:3] == ["contour", shape_id, edge.id]:
                    samples.append((0.0 if key[3] == "start" else 1.0, anchor["vertex_index"]))
            seen_samples = set()
            for sample in qualification["boundary_samples"]:
                if (sample["shape_id"], sample["edge_id"]) == (shape_id, edge.id):
                    pair = sample["t"], sample["vertex_index"]
                    _require(pair not in seen_samples, "SEAM_REST_DUPLICATE_BOUNDARY_SAMPLE")
                    seen_samples.add(pair)
                    samples.append(pair)
            # Anchor and analytic sample may independently prove the same endpoint.
            samples = sorted(set(samples))
            parameters = [sample[0] for sample in samples]
            indices = [sample[1] for sample in samples]
            _require(
                len(samples) >= 2
                and parameters[0] == 0
                and parameters[-1] == 1
                and len(set(indices)) == len(indices)
                and all(a < b for a, b in zip(parameters, parameters[1:], strict=False)),
                "SEAM_REST_BOUNDARY_INDEX_OR_PARAMETER_AMBIGUOUS",
            )
            _require(
                all(
                    tuple(sorted((a, b))) in boundary
                    for a, b in zip(indices, indices[1:], strict=False)
                ),
                "SEAM_REST_WHOLE_BOUNDARY_CHAIN_INCOMPLETE",
            )
            length = _rest_arc_length(edge)
            _require(length > 0, "SEAM_REST_ZERO_LENGTH_EDGE")
            arcs = [
                0.0 if t == 0 else 1.0 if t == 1 else _rest_arc_length(_prefix(edge, t)) / length
                for t in parameters
            ]
            _require(
                all(a < b for a, b in zip(arcs, arcs[1:], strict=False)),
                "SEAM_REST_ARC_PARAMETERS_AMBIGUOUS",
            )
            bound[edge.id] = {
                "panel_id": pattern.id,
                "topology_sha256": topology_digest(mesh),
                "vertex_indices": indices,
                "rest_arc_parameters": arcs,
                "rest_length_mm": length,
            }
        paths[shape_id] = bound
    return paths
