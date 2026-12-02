"""Same-export UV material coordinates, admitted by an installed native source.

OBJ indices locate this artifact only. The affine UV transform must come from
build calibration plus fresh native panel observations, never packed-UV bounds.
This source supplies neither native revision authority nor seam observations.
"""

import math
from copy import deepcopy

from .garment_quality import topology_digest
from .garment_rest import RestCaptureUnavailable, _source_paths
from .presets.export_profiles import ExportError
from .scene.snapshots import ObservedSnapshot
from .shared.codec import digest
from .shared.protocol import ProtocolError

MAX_COMPARISONS = 1_000_000


def _require(value, reason):
    if not value:
        raise RestCaptureUnavailable(reason)


def _vector(value, size):
    _require(
        type(value) in (list, tuple)
        and len(value) == size
        and all(type(x) in (int, float) and math.isfinite(x) and abs(x) <= 1e9 for x in value),
        "UV_REST_NONFINITE_COORDINATES",
    )
    return list(value)


def _proof(value):
    return type(value) is list and bool(value) and all(type(row) is dict and row for row in value)


def _cross(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _area(points):
    return (
        math.fsum(
            a[0] * b[1] - b[0] * a[1] for a, b in zip(points, points[1:] + points[:1], strict=False)
        )
        / 2
    )


def _distance(point, a, b):
    length = math.dist(a, b) ** 2
    t = (
        min(1, max(0, sum((point[i] - a[i]) * (b[i] - a[i]) for i in range(2)) / length))
        if length
        else 0
    )
    return math.dist(point, [a[i] + t * (b[i] - a[i]) for i in range(2)])


def _inside(point, contour, tolerance):
    inside = False
    for a, b in zip(contour, contour[1:] + contour[:1], strict=False):
        if _distance(point, a, b) <= tolerance:
            return True
        if (a[1] > point[1]) != (b[1] > point[1]):
            x = a[0] + (point[1] - a[1]) * (b[0] - a[0]) / (b[1] - a[1])
            if point[0] < x:
                inside = not inside
    return inside


def _intersection_area(subject, triangle):
    """Convex clipping counts positive-area overlap, not shared edges."""
    polygon = list(subject)
    direction = 1 if _area(triangle) > 0 else -1
    for a, b in zip(triangle, triangle[1:] + triangle[:1], strict=False):
        output = []
        for p, q in zip(polygon, polygon[1:] + polygon[:1], strict=False):
            dp, dq = direction * _cross(a, b, p), direction * _cross(a, b, q)
            if dp >= 0:
                output.append(p)
            if (dp < 0) != (dq < 0):
                t = dp / (dp - dq)
                output.append([p[i] + t * (q[i] - p[i]) for i in range(2)])
        polygon = output
        if len(polygon) < 3:
            return 0.0
    return abs(_area(polygon))


class _TriangleIndex:
    """Bounded 2D AABB lookup; keep every face and every material sample."""

    def __init__(self, triangles):
        self.boxes = [
            (min(p[0] for p in t), min(p[1] for p in t), max(p[0] for p in t), max(p[1] for p in t))
            for t in triangles
        ]
        _require(0 < len(triangles) <= 250000, "UV_REST_FACE_BUDGET_EXCEEDED")
        self.comparisons = 0

        def build(indices):
            bounds = tuple(
                (min if i < 2 else max)(self.boxes[j][i] for j in indices) for i in range(4)
            )
            if len(indices) <= 8:
                return bounds, indices, None
            axis = 0 if bounds[2] - bounds[0] >= bounds[3] - bounds[1] else 1
            indices.sort(key=lambda j: self.boxes[j][axis] + self.boxes[j][axis + 2])
            middle = len(indices) // 2
            return bounds, build(indices[:middle]), build(indices[middle:])

        self.root = build(list(range(len(triangles))))

    def query(self, bounds):
        def overlap(a, b):
            return a[0] <= b[2] and b[0] <= a[2] and a[1] <= b[3] and b[1] <= a[3]

        stack = [self.root]
        while stack:
            box, left, right = stack.pop()
            self.comparisons += 1
            _require(self.comparisons <= MAX_COMPARISONS, "UV_REST_COMPARISON_BUDGET_EXCEEDED")
            if not overlap(box, bounds):
                continue
            if right is None:
                for index in left:
                    self.comparisons += 1
                    _require(
                        self.comparisons <= MAX_COMPARISONS, "UV_REST_COMPARISON_BUDGET_EXCEEDED"
                    )
                    if overlap(self.boxes[index], bounds):
                        yield index
            else:
                stack.extend((left, right))


def map_uv_panel(mesh, qualification):
    """Validate full coverage of one observed simple native contour in mm.

    Holes/multiple contours need their own explicit source; this route rejects
    them. Mirrored transforms are supported only when independently calibrated.
    Native contour/transform proof admission belongs to the concrete observer.
    """
    matrix = qualification.get("uv_to_pattern_mm")
    _require(type(matrix) is list and len(matrix) == 2, "UV_REST_AFFINE_TRANSFORM_REQUIRED")
    matrix = [_vector(row, 3) for row in matrix]
    determinant = matrix[0][0] * matrix[1][1] - matrix[0][1] * matrix[1][0]
    _require(
        abs(determinant) > 1e-12
        and qualification.get("orientation") == ("preserved" if determinant > 0 else "mirrored"),
        "UV_REST_ORIENTATION_UNQUALIFIED",
    )
    tolerance = qualification.get("tolerance_mm")
    _require(
        type(tolerance) in (int, float) and math.isfinite(tolerance) and 0 < tolerance <= 0.1,
        "UV_REST_TOLERANCE_REQUIRED",
    )
    contours = qualification.get("native_contours_mm")
    _require(
        type(contours) is list
        and len(contours) == 1
        and type(contours[0]) is list
        and 3 <= len(contours[0]) <= 4096,
        "UV_REST_SINGLE_NATIVE_CONTOUR_REQUIRED",
    )
    contour = [_vector(point, 2) for point in contours[0]]
    if contour[0] == contour[-1]:
        contour.pop()
    _require(
        len(contour) >= 3 and len({tuple(p) for p in contour}) == len(contour),
        "UV_REST_NATIVE_CONTOUR_DEGENERATE",
    )
    _require(abs(_area(contour)) > tolerance * tolerance, "UV_REST_NATIVE_CONTOUR_DEGENERATE")
    edges = list(zip(contour, contour[1:] + contour[:1], strict=False))
    contour_index = _TriangleIndex(edges)
    for i, (a, b) in enumerate(edges):
        box = contour_index.boxes[i]
        for j in contour_index.query(
            (box[0] - tolerance, box[1] - tolerance, box[2] + tolerance, box[3] + tolerance)
        ):
            if j >= i or j == i - 1 or i == len(edges) - 1 and j == 0:
                continue
            c, d = edges[j]
            ab, cd = (_cross(a, b, c), _cross(a, b, d)), (_cross(c, d, a), _cross(c, d, b))
            _require(
                not (min(ab) < 0 < max(ab) and min(cd) < 0 < max(cd))
                and min(
                    _distance(p, *edge)
                    for p, edge in ((a, (c, d)), (b, (c, d)), (c, (a, b)), (d, (a, b)))
                )
                > tolerance,
                "UV_REST_NATIVE_CONTOUR_SELF_INTERSECTION",
            )
    faces, corners, texcoords = (
        mesh.get("faces"),
        mesh.get("face_corners"),
        mesh.get("texture_coordinates"),
    )
    _require(
        type(faces) is list
        and faces
        and type(corners) is list
        and len(corners) == len(faces)
        and type(texcoords) is list
        and texcoords,
        "UV_REST_FACE_CORNERS_REQUIRED",
    )
    _require(len(faces) * len(contour) * 3 <= MAX_COMPARISONS, "UV_REST_COMPARISON_BUDGET_EXCEEDED")
    triangles = []
    comparisons = 0
    for face, bindings in zip(faces, corners, strict=True):
        _require(
            type(bindings) is list and len(bindings) == len(face) == 3, "UV_REST_TRIANGLES_REQUIRED"
        )
        triangle = []
        for index, corner in zip(face, bindings, strict=True):
            _require(
                type(corner) is list
                and len(corner) == 3
                and corner[0] == index
                and type(corner[1]) is int
                and 0 <= corner[1] < len(texcoords),
                "UV_REST_CORNER_INDEX_INVALID",
            )
            uv = _vector(texcoords[corner[1]], 2)
            triangle.append([math.fsum((row[0] * uv[0], row[1] * uv[1], row[2])) for row in matrix])
        _require(abs(_area(triangle)) > tolerance * tolerance, "UV_REST_DEGENERATE_FACE")
        for point in triangle:
            _require(_inside(point, contour, tolerance), "UV_REST_OUTSIDE_NATIVE_CONTOUR")
        # A triangle chord must not cross a concave native boundary.
        for a, b in zip(triangle, triangle[1:] + triangle[:1], strict=False):
            _require(
                _inside([(a[i] + b[i]) / 2 for i in range(2)], contour, tolerance),
                "UV_REST_OUTSIDE_NATIVE_CONTOUR",
            )
            for c, d in zip(contour, contour[1:] + contour[:1], strict=False):
                comparisons += 1
                _require(comparisons <= MAX_COMPARISONS, "UV_REST_COMPARISON_BUDGET_EXCEEDED")
                eps = tolerance * max(math.dist(a, b), math.dist(c, d), 1)
                ab, cd = (_cross(a, b, c), _cross(a, b, d)), (_cross(c, d, a), _cross(c, d, b))
                _require(
                    not ((min(ab) < -eps and max(ab) > eps) and (min(cd) < -eps and max(cd) > eps)),
                    "UV_REST_NATIVE_BOUNDARY_CROSSED",
                )
        triangles.append(triangle)
    indexer = _TriangleIndex(triangles)
    for index, triangle in enumerate(triangles):
        for prior in indexer.query(indexer.boxes[index]):
            if prior >= index:
                continue
            a, b = triangle, triangles[prior]
            if max(p[1] for p in a) <= min(p[1] for p in b) or max(p[1] for p in b) <= min(
                p[1] for p in a
            ):
                continue
            comparisons += 1
            _require(comparisons <= MAX_COMPARISONS, "UV_REST_COMPARISON_BUDGET_EXCEEDED")
            _require(_intersection_area(a, b) <= tolerance * tolerance, "UV_REST_OVERLAPPING_FACES")
    perimeter = sum(
        math.dist(a, b) for a, b in zip(contour, contour[1:] + contour[:1], strict=False)
    )
    _require(
        abs(sum(abs(_area(t)) for t in triangles) - abs(_area(contour))) <= tolerance * perimeter,
        "UV_REST_NATIVE_CONTOUR_COVERAGE_INCOMPLETE",
    )
    return {
        "face_rest2d": triangles,
        "topology_sha256": topology_digest(mesh),
        "coverage": 1.0,
        "source_paths_sha256": qualification["source_paths_sha256"],
        "source_artifact_sha256": mesh["source_artifact"]["sha256"],
        "grainline": deepcopy((qualification.get("grainline") or {}).get("vector_rest2d")),
    }


def material_positions(mesh, rest, points, *, tolerance_mm=0.001):
    """Map fixed material positions to this mesh; no persistent vertex IDs."""
    _require(type(points) is list and points, "MATERIAL_SAMPLE_POINTS_REQUIRED")
    _require(
        len(points) <= 250000 and len(rest["face_rest2d"]) == len(mesh["faces"]),
        "MATERIAL_SAMPLE_GEOMETRY_BUDGET_EXCEEDED",
    )
    indexer = _TriangleIndex(rest["face_rest2d"])
    output = []
    for point in points:
        point, matches = _vector(point, 2), []
        # Barycentric acceptance below permits a tiny negative weight. Expand
        # the search consistently so boundary-adjacent alternatives are checked.
        span = max(
            indexer.root[0][2] - indexer.root[0][0], indexer.root[0][3] - indexer.root[0][1], 1
        )
        pad = span * 1e-9
        for index in indexer.query(
            (point[0] - pad, point[1] - pad, point[0] + pad, point[1] + pad)
        ):
            face, triangle = mesh["faces"][index], rest["face_rest2d"][index]
            denominator = _cross(*triangle)
            _require(abs(denominator) > 1e-12, "MATERIAL_SAMPLE_DEGENERATE_TRIANGLE")
            weights = [
                _cross(triangle[1], triangle[2], point) / denominator,
                _cross(triangle[2], triangle[0], point) / denominator,
                _cross(triangle[0], triangle[1], point) / denominator,
            ]
            if min(weights) >= -1e-9:
                matches.append(
                    [
                        math.fsum(
                            w * mesh["vertices"][v][i] for w, v in zip(weights, face, strict=True)
                        )
                        for i in range(3)
                    ]
                )
        _require(matches, "MATERIAL_SAMPLE_OUTSIDE_REST_COVERAGE")
        _require(
            all(math.dist(matches[0], row) <= tolerance_mm for row in matches),
            "MATERIAL_SAMPLE_AMBIGUOUS_SURFACE",
        )
        output.append(matches[0])
    return output


class GarmentUVRestObserver:
    """Installed same-session source, renewed by native observations per artifact.

    qualification_observer is installation code, not a wire callback. It returns
    ObservedSnapshot(source=session), contract=same_export_uv_rest_v1 with an
    exact scope/profiles, build calibration evidence, and observed panel geometry.
    For a current sample it additionally binds the actual garment artifact hash.
    """

    def __init__(self, session, measurement, *, qualification_observer):
        from .garment_observation import GarmentMeasurementObserver

        _require(
            type(measurement) is GarmentMeasurementObserver
            and measurement.session is session
            and callable(qualification_observer),
            "UV_REST_INSTALLED_SOURCE_REQUIRED",
        )
        self.session, self.measurement = session, measurement
        self.qualification_observer = qualification_observer
        self._capture, self._points = None, None

    def _qualify(self, context, *, capture, observation=None):
        context.require(self.session)
        proof = self.qualification_observer(context, observation)
        _require(
            isinstance(proof, ObservedSnapshot) and proof.source is self.session,
            "UV_REST_NATIVE_QUALIFICATION_REQUIRED",
        )
        value = deepcopy(proof.value)
        _, scope = self.measurement.current_scope(context)
        profiles = {role: digest(config) for role, config in self.measurement.configs.items()}
        artifact_scope = self.measurement._artifact_scope()
        _require(
            value.get("contract")
            == ("same_export_uv_rest_v2" if artifact_scope else "same_export_uv_rest_v1")
            and value.get("scope") == scope
            and value.get("profiles") == profiles
            and _proof(value.get("validation_receipts"))
            and _proof(value.get("transform_validation_receipts"))
            and value.get("calibration_id"),
            "UV_REST_SOURCE_UNQUALIFIED_OR_STALE",
        )
        if not capture:
            _require(self._capture is not None, "REST_CAPTURE_REQUIRED")
            _require(
                value["calibration_id"] == self._capture["calibration_id"]
                and scope["document_id"] == self._capture["document_id"]
                and scope["instance"] == self._capture["instance"]
                and (
                    scope.get("document_instance") == self._capture.get("document_instance")
                    if artifact_scope
                    else scope["document_epoch"] == self._capture["document_epoch"]
                )
                and scope["runtime_fingerprint"] == self._capture["build_key"],
                "UV_REST_SOURCE_OR_DOCUMENT_CHANGED",
            )
        if observation is not None:
            _require(
                self.measurement.admits(observation)
                and observation.get("scope") == scope
                and value.get("sample_artifact_sha256")
                == observation["artifacts"]["garment"]["sha256"],
                "UV_REST_SAMPLE_BINDING_REQUIRED",
            )
            if artifact_scope:
                _require(
                    value.get("sample_id")
                    == observation["sample_identities"]["garment"]["sample_id"],
                    "UV_REST_ACQUISITION_BINDING_REQUIRED",
                )
        return value, scope, profiles

    def capture(self, context, plan):
        self._capture, self._points = None, None
        proof, scope, _ = self._qualify(context, capture=True)
        self._capture = {
            "plan_id": plan.plan_id,
            "calibration_id": proof["calibration_id"],
            "document_id": scope["document_id"],
            "instance": deepcopy(scope["instance"]),
            "document_epoch": scope["document_epoch"],
            "build_key": scope["runtime_fingerprint"],
            "document_instance": deepcopy(scope.get("document_instance")),
            "paths": {p.id: digest(_source_paths(p)) for p in plan.recipe.patterns},
        }
        return {
            "route": "qualified_unpacked_uv",
            "capture_state": "source_bound_each_export",
            "validation_receipts": proof["validation_receipts"],
        }

    def current(self, observation, *, context):
        proof, _, _ = self._qualify(context, capture=False, observation=observation)
        panels = proof.get("panels")
        _require(
            type(panels) is dict
            and set(panels) == set(observation["garments"]) == set(self._capture["paths"]),
            "UV_REST_NATIVE_PANEL_SET_CHANGED",
        )
        result = {}
        for name, mesh in observation["garments"].items():
            row = panels[name]
            _require(
                type(row) is dict
                and _proof(row.get("validation_receipts"))
                and row.get("native_target") == mesh.get("native_target")
                and row.get("source_paths_sha256") == self._capture["paths"][name]
                and mesh.get("source_artifact") == observation["artifacts"]["garment"],
                "UV_REST_NATIVE_PANEL_OR_ARTIFACT_CHANGED",
            )
            grain = row.get("grainline")
            if grain is not None:
                vector = _vector(grain.get("vector_rest2d"), 2)
                _require(
                    math.hypot(*vector) > 0 and _proof(grain.get("validation_receipts")),
                    "REST_NATIVE_GRAINLINE_UNQUALIFIED",
                )
            result[name] = map_uv_panel(mesh, row)
        result = {
            "route": "qualified_unpacked_uv",
            "source_semantics_verified": True,
            "observation_scope": "material_rest2d",
            "panels": result,
            "claim_scope": "serialized_artifact_geometry",
            "source_artifact_sha256": observation["artifacts"]["garment"]["sha256"],
            "live_revision_verified": False,
            "validation_receipts": deepcopy(proof["validation_receipts"]),
            "transform_validation_receipts": deepcopy(proof["transform_validation_receipts"]),
            **{
                key: observation[key]
                for key in ("document_id", "document_epoch", "mesh_epoch", "build_key")
            },
        }
        if self.measurement._artifact_scope():
            result.update(
                observation_contract="garment_artifact_rest_v2",
                sample_id=observation["sample_identities"]["garment"]["sample_id"],
                document_instance=deepcopy(observation["document_instance"]),
            )
        return result

    def attach(self, observation, *, context):
        result = deepcopy(observation)
        for mesh in result.get("garments", {}).values():
            mesh.pop("grainline", None)
        try:
            rest = self.current(observation, context=context)
        except RestCaptureUnavailable as error:
            result["rest_correspondence"] = None
            result.setdefault("remaining", []).append(error.reason_code)
            return result
        result["rest_correspondence"] = rest
        for name, mesh in result["garments"].items():
            grain = rest["panels"][name]["grainline"]
            if grain is not None:
                mesh["grainline"] = grain
        result["remaining"] = [
            r for r in result.get("remaining", []) if r != "REST_CORRESPONDENCE_UNAVAILABLE"
        ]
        return result

    def temporal_positions(self, observation, rest):
        if self._points is None:
            self._points = {
                name: [
                    list(point)
                    for point in sorted(
                        {
                            tuple(math.fsum(p[i] for p in triangle) / 3 for i in range(2))
                            for triangle in panel["face_rest2d"]
                        }
                    )
                ]
                for name, panel in rest["panels"].items()
            }
        positions = []
        for name in sorted(self._points):
            positions.extend(
                material_positions(
                    observation["garments"][name],
                    rest["panels"][name],
                    [list(p) for p in self._points[name]],
                )
            )
        return positions, digest(
            {
                "material_points": self._points,
                "paths": self._capture["paths"],
                "calibration_id": self._capture["calibration_id"],
            }
        )

    def phase_handler(self, job_context, plan, context):
        _require(
            getattr(job_context, "garment_observer", None) is self.measurement,
            "REST_PARENT_MEASUREMENT_REQUIRED",
        )
        try:
            # This phase precedes quality acquisition. Select and qualify the
            # measurement contract without requiring a previous export.
            self.measurement._preflight(
                context, [p.id for p in plan.spec.panels], plan.spec.avatar_ref
            )
            bound = self.capture(context, plan)
            return {
                "status": "ok",
                "postcondition_state": "passed",
                "effect_state": "none",
                "rest_source_binding": bound,
            }
        except (RestCaptureUnavailable, ExportError, ProtocolError) as error:
            uncertain = (
                isinstance(error, ProtocolError)
                or getattr(error, "native_outcome_unknown", False) is True
            )
            return {
                "status": "unknown_outcome" if uncertain else "precondition_failed",
                "postcondition_state": "unavailable",
                "effect_state": "unknown" if uncertain else "none",
                "reason_code": getattr(error, "reason_code", str(error)),
            }
