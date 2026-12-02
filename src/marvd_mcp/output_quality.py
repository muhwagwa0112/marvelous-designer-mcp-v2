"""Bounded final-mesh quality, separate from solver strain and native call success.

Profiles and acquisition adapters are installation-owned. OBJ parsing supplies actual
file geometry; texture semantics, skinning and rest transfer need qualified observers.
"""

from __future__ import annotations

import contextlib
import math
from collections import defaultdict
from dataclasses import dataclass

from .shared.codec import canonical_bytes, loads

METRIC_UNITS = {
    "face_count": "count",
    "degenerate_faces": "count",
    "nonmanifold_faces": "count",
    "max_aspect_ratio": "ratio",
    "max_skew_degrees": "deg",
    "surface_deviation_mm": "mm",
    "silhouette_deviation_mm": "mm",
    "normal_deviation_degrees": "deg",
    "uv_density_min": "uv/mm",
    "uv_density_max": "uv/mm",
    "uv_padding_min": "uv",
    "uv_overlap_pairs": "count",
    "material_texture_errors": "count",
    "skin_weight_errors": "count",
    "skeleton_errors": "count",
    "deformation_errors": "count",
    "joint_edge_flow_errors": "count",
    "final_mesh_strain": "ratio",
}
CORE_METRICS = frozenset(METRIC_UNITS) - {
    "skin_weight_errors",
    "skeleton_errors",
    "deformation_errors",
    "joint_edge_flow_errors",
    "final_mesh_strain",
}
SKIN_METRICS = frozenset(
    {"skin_weight_errors", "skeleton_errors", "deformation_errors", "joint_edge_flow_errors"}
)


@dataclass(frozen=True)
class OutputQualityProfile:
    id: str
    metrics: dict[str, dict]
    skinned: bool = False
    # Exact exported object labels whose stacking is intentional; no blanket overlap waiver.
    intentional_uv_stacks: tuple[tuple[str, str], ...] = ()
    uv_domain: tuple[float, float, float, float] = (0.0, 0.0, 1.0, 1.0)
    material_slots: tuple[str, ...] = ()
    texture_requirements: tuple[dict, ...] = ()
    target_skeleton: str | None = None
    deformation_poses: tuple[str, ...] = ()
    # Render shell thickness never supplies simulation collision thickness.
    render_thickness_mm: float | None = None
    simulation_collision_thickness_mm: float | None = None

    def __post_init__(self):
        if not self.id or type(self.skinned) is not bool or not isinstance(self.metrics, dict):
            raise ValueError("OUTPUT_QUALITY_PROFILE_INVALID")
        required = CORE_METRICS | (SKIN_METRICS if self.skinned else frozenset())
        if not required <= set(self.metrics) or set(self.metrics) - set(METRIC_UNITS):
            raise ValueError("OUTPUT_QUALITY_METRICS_INCOMPLETE")
        if any(self.metrics[name].get("required") is not True for name in required):
            raise ValueError("OUTPUT_CORE_QUALITY_CANNOT_BE_OPTIONAL")
        for name, rule in self.metrics.items():
            if (
                not isinstance(rule, dict)
                or set(rule) - {"unit", "min", "max", "required"}
                or rule.get("unit") != METRIC_UNITS[name]
                or type(rule.get("required")) is not bool
                or not ({"min", "max"} & set(rule))
            ):
                raise ValueError("OUTPUT_QUALITY_THRESHOLD_INVALID")
            for key in ("min", "max"):
                if key in rule:
                    _number(rule[key])
            if rule.get("min", -math.inf) > rule.get("max", math.inf):
                raise ValueError("OUTPUT_QUALITY_THRESHOLD_INVALID")
        if self.skinned and (not self.target_skeleton or not self.deformation_poses):
            raise ValueError("SKINNED_OUTPUT_TARGET_AND_POSES_REQUIRED")
        if self.skinned and (
            type(self.target_skeleton) is not str
            or any(type(pose) is not str or not pose for pose in self.deformation_poses)
            or len(set(self.deformation_poses)) != len(self.deformation_poses)
        ):
            raise ValueError("SKINNED_OUTPUT_TARGET_AND_POSES_REQUIRED")
        if not self.skinned and (self.target_skeleton or self.deformation_poses):
            raise ValueError("STATIC_OUTPUT_RIG_SCOPE_INVALID")
        if not self.skinned and set(self.metrics) & SKIN_METRICS:
            raise ValueError("STATIC_OUTPUT_RIG_SCOPE_INVALID")
        if len(self.uv_domain) != 4 or any(not math.isfinite(_number(x)) for x in self.uv_domain):
            raise ValueError("OUTPUT_UV_DOMAIN_INVALID")
        if self.uv_domain[0] >= self.uv_domain[2] or self.uv_domain[1] >= self.uv_domain[3]:
            raise ValueError("OUTPUT_UV_DOMAIN_INVALID")
        for pair in self.intentional_uv_stacks:
            if (
                len(pair) != 2
                or any(type(x) is not str or not x for x in pair)
                or pair[0] == pair[1]
            ):
                raise ValueError("OUTPUT_UV_STACK_ALLOWLIST_INVALID")
        if any(type(slot) is not str or not slot for slot in self.material_slots) or len(
            set(self.material_slots)
        ) != len(self.material_slots):
            raise ValueError("OUTPUT_MATERIAL_SLOT_AMBIGUOUS")
        for req in self.texture_requirements:
            if (
                not isinstance(req, dict)
                or set(req) != {"slot", "channel", "color_space", "tangent_convention"}
                or req["slot"] not in self.material_slots
                or req["channel"] not in {"albedo", "roughness", "normal", "metalness", "opacity"}
                or req["color_space"] not in {"sRGB", "linear", "data"}
                or (req["channel"] == "normal" and not req["tangent_convention"])
                or (req["channel"] != "normal" and req["tangent_convention"] is not None)
            ):
                raise ValueError("OUTPUT_TEXTURE_SEMANTICS_INVALID")
            if (
                req["channel"] in {"roughness", "normal", "metalness"}
                and req["color_space"] != "data"
            ):
                raise ValueError("OUTPUT_DATA_TEXTURE_COLOR_SPACE_INVALID")
        for thickness in (self.render_thickness_mm, self.simulation_collision_thickness_mm):
            if thickness is not None and _number(thickness) < 0:
                raise ValueError("OUTPUT_THICKNESS_INVALID")
        object.__setattr__(self, "metrics", loads(canonical_bytes(self.metrics)))
        object.__setattr__(
            self,
            "texture_requirements",
            tuple(loads(canonical_bytes(list(self.texture_requirements)))),
        )


def profile_from_mapping(value):
    if not isinstance(value, dict):
        raise ValueError("OUTPUT_QUALITY_PROFILE_INVALID")
    value = loads(canonical_bytes(value))
    for name in (
        "intentional_uv_stacks",
        "material_slots",
        "texture_requirements",
        "deformation_poses",
        "uv_domain",
    ):
        if name in value:
            value[name] = (
                tuple(tuple(x) for x in value[name])
                if name == "intentional_uv_stacks"
                else tuple(value[name])
            )
    return OutputQualityProfile(**value)


def _number(value):
    try:
        finite = type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        finite = False
    if not finite:
        raise ValueError("OUTPUT_NUMBER_NONFINITE")
    return value


def _sub(a, b):
    return tuple(x - y for x, y in zip(a, b, strict=False))


def _dot(a, b):
    return math.fsum(x * y for x, y in zip(a, b, strict=False))


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _length(a):
    return math.sqrt(_number(_dot(a, a)))


def _triangles(mesh):
    """Only exact triangles and convex planar quads; arbitrary n-gons stay unavailable."""
    vertices = mesh["vertices"]
    for point in vertices:
        if len(point) != 3:
            raise ValueError("OUTPUT_VERTEX_INVALID")
        for value in point:
            _number(value)
    result = []
    for face_id, face in enumerate(mesh["faces"]):
        if any(type(i) is not int or not 0 <= i < len(vertices) for i in face):
            raise ValueError("OUTPUT_FACE_INVALID")
        if len(face) not in (3, 4):
            raise ValueError("OUTPUT_POLYGON_TRIANGULATION_UNAVAILABLE")
        points = [vertices[i] for i in face]
        normal = _cross(_sub(points[1], points[0]), _sub(points[2], points[0]))
        length = _length(normal)
        if length <= 1e-15:
            raise ValueError("OUTPUT_FACE_DEGENERATE")
        if len(face) == 4:
            if abs(_dot(normal, _sub(points[3], points[0]))) > length * 1e-8:
                raise ValueError("OUTPUT_NONPLANAR_QUAD_UNAVAILABLE")
            for j in range(4):
                turn = _cross(
                    _sub(points[(j + 1) % 4], points[j]),
                    _sub(points[(j + 2) % 4], points[(j + 1) % 4]),
                )
                if _dot(turn, normal) <= 0:
                    raise ValueError("OUTPUT_CONCAVE_QUAD_UNAVAILABLE")
        for j in range(1, len(face) - 1):
            result.append((face_id, (face[0], face[j], face[j + 1])))
    return result


def _point_triangle(p, a, b, c):
    # Closest point on a closed convex triangle (Ericson's Voronoi regions).
    ab, ac, ap = _sub(b, a), _sub(c, a), _sub(p, a)
    d1, d2 = _dot(ab, ap), _dot(ac, ap)
    if d1 <= 0 and d2 <= 0:
        return _length(ap)
    bp = _sub(p, b)
    d3, d4 = _dot(ab, bp), _dot(ac, bp)
    if d3 >= 0 and d4 <= d3:
        return _length(bp)
    vc = d1 * d4 - d3 * d2
    if vc <= 0 and d1 >= 0 and d3 <= 0:
        v = d1 / (d1 - d3)
        return _length(_sub(p, tuple(a[i] + v * ab[i] for i in range(3))))
    cp = _sub(p, c)
    d5, d6 = _dot(ab, cp), _dot(ac, cp)
    if d6 >= 0 and d5 <= d6:
        return _length(cp)
    vb = d5 * d2 - d1 * d6
    if vb <= 0 and d2 >= 0 and d6 <= 0:
        w = d2 / (d2 - d6)
        return _length(_sub(p, tuple(a[i] + w * ac[i] for i in range(3))))
    va = d3 * d6 - d5 * d4
    if va <= 0 and d4 - d3 >= 0 and d5 - d6 >= 0:
        w = (d4 - d3) / ((d4 - d3) + (d5 - d6))
        return _length(_sub(p, tuple(b[i] + w * (c[i] - b[i]) for i in range(3))))
    normal = _cross(ab, ac)
    return abs(_dot(ap, normal)) / _length(normal)


def surface_deviation_bounds(mesh, reference, *, max_work=1_000_000):
    """Same conservative bound; finite actual AABB candidates replace size squared."""
    from .generated_surface_bounds import surface_deviation_bounds as indexed_bounds

    return indexed_bounds(mesh, reference, max_work=max_work)


def surface_deviation_bound(mesh, reference, *, max_work=1_000_000):
    return surface_deviation_bounds(mesh, reference, max_work=max_work)["upper"]


def _orient2(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _intersection_area(a, b):
    """Convex triangle clipping; edge touching has zero area."""
    polygon = list(a)
    sign = 1 if _orient2(*b) > 0 else -1
    for i in range(3):
        start, end = b[i], b[(i + 1) % 3]
        output = []
        for j, p in enumerate(polygon):
            q = polygon[j - 1]
            dp, dq = sign * _orient2(start, end, p), sign * _orient2(start, end, q)
            if (dp >= 0) != (dq >= 0):
                t = dq / (dq - dp)
                output.append(tuple(q[k] + t * (p[k] - q[k]) for k in range(2)))
            if dp >= 0:
                output.append(p)
        polygon = output
        if not polygon:
            return 0.0
    return (
        abs(
            math.fsum(
                polygon[i - 1][0] * p[1] - p[0] * polygon[i - 1][1] for i, p in enumerate(polygon)
            )
        )
        / 2
    )


def _segment_distance(a, b, c, d):
    if _orient2(a, b, c) * _orient2(a, b, d) < 0 and _orient2(c, d, a) * _orient2(c, d, b) < 0:
        return 0.0

    def point(p, x, y):
        delta = _sub(y, x)
        norm = _dot(delta, delta)
        t = min(1, max(0, _dot(_sub(p, x), delta) / norm)) if norm else 0
        return _length(_sub(p, tuple(x[k] + t * delta[k] for k in range(2))))

    return min(point(a, c, d), point(b, c, d), point(c, a, b), point(d, a, b))


def mesh_metrics(mesh, profile, *, max_work=1_000_000):
    vertices, faces = mesh["vertices"], mesh["faces"]
    if not vertices or not faces or len(faces) > 500_000:
        raise ValueError("OUTPUT_MESH_EMPTY_OR_LIMIT")
    for point in vertices:
        if len(point) != 3:
            raise ValueError("OUTPUT_VERTEX_INVALID")
        for x in point:
            _number(x)
    edges, incident, vertex_edges = defaultdict(list), defaultdict(list), defaultdict(set)
    degenerate, aspects, skew, normals = set(), [], [], []
    for fi, face in enumerate(faces):
        if len(face) < 3 or any(type(i) is not int or i < 0 or i >= len(vertices) for i in face):
            raise ValueError("OUTPUT_FACE_INVALID")
        points = [vertices[i] for i in face]
        lengths = [_length(_sub(points[(i + 1) % len(face)], p)) for i, p in enumerate(points)]
        local = [_sub(point, points[0]) for point in points]
        normal = tuple(
            math.fsum(_cross(local[i], local[(i + 1) % len(face)])[k] for i in range(len(face)))
            for k in range(3)
        )
        if len(set(face)) != len(face) or min(lengths) == 0 or _length(normal) == 0:
            degenerate.add(fi)
        else:
            aspects.append(
                max(lengths) ** 2 / _length(normal)
                if len(face) == 3
                else max(lengths) / min(lengths)
            )
            ideal = 180 * (len(face) - 2) / len(face)
            for i, p in enumerate(points):
                u, v = _sub(points[i - 1], p), _sub(points[(i + 1) % len(face)], p)
                angle = math.degrees(
                    math.acos(min(1, max(-1, _dot(u, v) / (_length(u) * _length(v)))))
                )
                skew.append(abs(angle - ideal))
        for i, v in enumerate(face):
            incident[v].append(fi)
            edge = tuple(sorted((v, face[(i + 1) % len(face)])))
            edges[edge].append(fi)
            vertex_edges[edge[0]].add(edge)
            vertex_edges[edge[1]].add(edge)
        corners = mesh.get("face_corners", [])
        if fi >= len(corners) or len(corners[fi]) != len(face):
            normals.append(None)
        elif _length(normal) > 0:
            for corner in corners[fi]:
                ni = corner[2]
                if ni is None:
                    normals.append(None)
                else:
                    n = mesh["normals"][ni]
                    den = _length(n) * _length(normal)
                    normals.append(
                        math.degrees(math.acos(min(1, max(-1, _dot(n, normal) / den))))
                        if den
                        else None
                    )
    bad = set()
    for linked in edges.values():
        if len(linked) > 2:
            bad.update(linked)
    for vertex, linked in incident.items():
        if any(len(edges[edge]) > 2 for edge in vertex_edges[vertex]):
            bad.update(linked)
            continue
        adjacency = {fi: set() for fi in linked}
        boundary = 0
        for edge in vertex_edges[vertex]:
            attached = edges[edge]
            boundary += len(attached) == 1
            for fi in attached:
                adjacency[fi].update(set(attached) - {fi})
        remaining, pending = set(linked), [linked[0]]
        while pending:
            fi = pending.pop()
            if fi in remaining:
                remaining.remove(fi)
                pending.extend(adjacency[fi])
        if remaining or boundary not in (0, 2):
            bad.update(linked)
    values = {
        "face_count": len(faces),
        "degenerate_faces": len(degenerate),
        "nonmanifold_faces": len(bad),
        "max_aspect_ratio": max(aspects) if aspects else None,
        "max_skew_degrees": max(skew) if skew else None,
        "normal_deviation_degrees": max(normals) if normals and None not in normals else None,
    }
    # UV areas/overlap require preserved face-corner layout, never infer from vertex ids.
    try:
        triangles = _triangles(mesh)
        if type(max_work) is not int or max_work <= 0:
            raise ValueError("OUTPUT_UV_WORK_LIMIT")
        uv = mesh["texture_coordinates"]
        corners = mesh["face_corners"]
        densities, uvtris, charts = [], [], list(range(len(faces)))
        uv_edges = defaultdict(list)
        for fi, face in enumerate(faces):
            ids = [c[1] for c in corners[fi]]
            if len(ids) != len(face) or any(i is None for i in ids):
                raise ValueError("OUTPUT_UV_MISSING")
            for j, vi in enumerate(face):
                key = tuple(
                    sorted(((vi, ids[j]), (face[(j + 1) % len(face)], ids[(j + 1) % len(face)])))
                )
                uv_edges[key].append(fi)

        def find(x):
            while charts[x] != x:
                charts[x] = charts[charts[x]]
                x = charts[x]
            return x

        for linked in uv_edges.values():
            for fi in linked[1:]:
                charts[find(fi)] = find(linked[0])
        for fi, indices in triangles:
            face = faces[fi]
            uvp = [tuple(uv[corners[fi][face.index(i)][1]][:2]) for i in indices]
            for p in uvp:
                for x in p:
                    _number(x)
            area = (
                _length(
                    _cross(
                        _sub(vertices[indices[1]], vertices[indices[0]]),
                        _sub(vertices[indices[2]], vertices[indices[0]]),
                    )
                )
                / 2
            )
            uva = abs(_orient2(*uvp)) / 2
            if area <= 0 or uva <= 0:
                raise ValueError("OUTPUT_UV_DEGENERATE")
            densities.append(math.sqrt(uva / area))
            uvtris.append((fi, uvp))
        lower_x, lower_y, upper_x, upper_y = profile.uv_domain
        padding = min(
            min(p[0] - lower_x, p[1] - lower_y, upper_x - p[0], upper_y - p[1])
            for _, tri in uvtris
            for p in tri
        )
        overlaps = set()
        allow = {frozenset(pair) for pair in profile.intentional_uv_stacks}
        scopes = mesh.get("face_scopes", [])
        # Reuse the existing bounded UV AABB tree, preserving the exact
        # predicates and face/stack exclusions below. Triangle count alone is
        # not pair work. The index separately bounds visits and total faces.
        from .garment_uv_rest import _TriangleIndex

        spatial = _TriangleIndex([triangle for _, triangle in uvtris])
        multiple_charts = len({find(fi) for fi, _ in uvtris}) > 1
        pair_work = 0
        for i, (fa, a) in enumerate(uvtris):
            box = spatial.boxes[i]
            # The current padding is already an upper bound (UV-domain edge
            # or an earlier inter-chart pair). A closer pair must intersect
            # this expanded AABB. With nonpositive padding, only overlap can
            # still change a reported metric. A single chart needs no gap pass.
            radius = max(0.0, padding) if multiple_charts else 0.0
            bounds = (box[0] - radius, box[1] - radius, box[2] + radius, box[3] + radius)
            for candidate in spatial.query(bounds):
                if candidate <= i:
                    continue
                fb, b = uvtris[candidate]
                if fa == fb:
                    continue
                names = (
                    frozenset((scopes[fa].get("object"), scopes[fb].get("object")))
                    if scopes
                    else frozenset()
                )
                if names in allow:
                    continue
                other = spatial.boxes[candidate]
                boxes_overlap = (
                    box[0] <= other[2]
                    and other[0] <= box[2]
                    and box[1] <= other[3]
                    and other[1] <= box[3]
                )
                separate_charts = find(fa) != find(fb)
                if not boxes_overlap and not separate_charts:
                    continue
                pair_work += 1
                if pair_work > max_work:
                    raise ValueError("OUTPUT_UV_WORK_LIMIT")
                overlap = _intersection_area(a, b) > 0 if boxes_overlap else False
                if overlap:
                    overlaps.add(tuple(sorted((fa, fb))))
                if separate_charts:
                    distance = (
                        0
                        if overlap
                        else min(
                            _segment_distance(a[j], a[(j + 1) % 3], b[k], b[(k + 1) % 3])
                            for j in range(3)
                            for k in range(3)
                        )
                    )
                    padding = min(padding, distance)
        values.update(
            uv_density_min=min(densities),
            uv_density_max=max(densities),
            uv_padding_min=padding,
            uv_overlap_pairs=len(overlaps),
        )
    except (ValueError, KeyError, IndexError, TypeError, OverflowError) as exc:
        values["_unavailable_reasons"] = {
            name: str(exc)
            for name in ("uv_density_min", "uv_density_max", "uv_padding_min", "uv_overlap_pairs")
        }
    return values


def evaluate_output(
    mesh, profile: OutputQualityProfile | None, *, observation=None, verification=None
):
    """Only the runner supplies observation from a trusted acquisition adapter."""
    if profile is None:
        return {
            "state": "unverified",
            "complete": False,
            "production_ready": False,
            "reason_code": "OUTPUT_QUALITY_PROFILE_REQUIRED",
            "metrics": {},
            "scope": "final_output_mesh_not_simulation_strain",
        }
    observation, verification = observation or {}, verification or {}
    values, reasons, bounds = {}, {}, {}
    try:
        values = mesh_metrics(mesh, profile)
        reasons.update(values.pop("_unavailable_reasons", {}))
    except (ValueError, KeyError, IndexError, TypeError, OverflowError) as exc:
        reasons.update({name: str(exc) for name in CORE_METRICS})
    reference = observation.get("reference_geometry")
    if (
        reference
        and observation.get("reference_receipts")
        and observation.get("coordinate_space") == "canonical_mm"
        and mesh.get("coordinate_space") == "canonical_mm"
    ):
        try:
            bounds["surface_deviation_mm"] = surface_deviation_bounds(mesh, reference)
            values["surface_deviation_mm"] = bounds["surface_deviation_mm"]["upper"]
            # Orthographic projection is nonexpansive, so the same bound conservatively
            # bounds projected filled surfaces. It does not certify hidden silhouette curves.
            reasons["silhouette_deviation_mm"] = "OUTPUT_SILHOUETTE_VIEW_OBSERVATION_REQUIRED"
        except (ValueError, KeyError, IndexError, TypeError, OverflowError) as exc:
            reasons["surface_deviation_mm"] = str(exc)
    artifact_sha = mesh.get("artifact", {}).get("sha256")
    if not isinstance(artifact_sha, str) or len(artifact_sha) != 64:
        values = {}
        reasons.update({name: "OUTPUT_ARTIFACT_IDENTITY_REQUIRED" for name in profile.metrics})
    if not artifact_sha or observation.get("artifact_sha256") != artifact_sha:
        observation = {}
        values.pop("surface_deviation_mm", None)
        bounds.pop("surface_deviation_mm", None)
        reasons["surface_deviation_mm"] = "OUTPUT_OBSERVATION_ARTIFACT_MISMATCH"
    if mesh.get("coordinate_space") != "canonical_mm":
        for name in ("uv_density_min", "uv_density_max"):
            values.pop(name, None)
            reasons[name] = "OUTPUT_QUALITY_COORDINATES_REQUIRED"
    for name in ("silhouette_deviation_mm", "final_mesh_strain", *SKIN_METRICS):
        row = observation.get("metrics", {}).get(name)
        if (
            isinstance(row, dict)
            and row.get("source_receipts")
            and row.get("method")
            and row.get("coverage") == 1
            and row.get("unit") == METRIC_UNITS[name]
        ):
            if name in SKIN_METRICS and (
                observation.get("target_skeleton") != profile.target_skeleton
                or set(observation.get("deformation_poses", [])) != set(profile.deformation_poses)
            ):
                continue
            if name == "final_mesh_strain" and not row.get("verified_rest_transfer_receipts"):
                reasons[name] = "FINAL_MESH_REST_MAPPING_UNAVAILABLE"
                continue
            artifact_rest = (
                name == "final_mesh_strain"
                and row.get("rest_transfer_contract") == "serialized_final_file_rest_transfer_v1"
            )
            if artifact_rest:
                from .garment_sample_identity import validate_artifact_sample

                try:
                    sample = validate_artifact_sample(observation["sample_identity"])
                    proof = observation["final_garment_report"]["final_rest_transfer"]
                    valid = (
                        row["final_sample_id"] == proof["sample_id"] == sample["sample_id"]
                        and row["final_artifact_sha256"]
                        == proof["final_artifact_sha256"]
                        == artifact_sha
                        and sample["artifact"] == mesh["artifact"]
                        and row["final_topology_sha256"]
                        == proof["final_topology_sha256"]
                        == mesh["topology_sha256"]
                        and row["source_topology_sha256"] == proof["source_topology_sha256"]
                        and row["rest_correspondence_sha256"] == proof["rest_correspondence_sha256"]
                        and row["verified_rest_transfer_receipts"] == proof["validation_receipts"]
                        and row["live_revision_verified"] is False
                        and proof["live_revision_verified"] is False
                    )
                except (KeyError, TypeError, ValueError):
                    valid = False
                if not valid:
                    reasons[name] = "FINAL_FILE_REST_MAPPING_CHANGED"
                    continue
            if (
                name == "final_mesh_strain"
                and not artifact_rest
                and (
                    row.get("final_topology_sha256") != mesh.get("topology_sha256")
                    or not mesh.get("topology_sha256")
                    or not row.get("source_topology_sha256")
                    or type(observation.get("mesh_epoch")) is not int
                    or type(observation.get("document_epoch")) is not int
                    or row.get("mesh_epoch") != observation["mesh_epoch"]
                )
            ):
                reasons[name] = "FINAL_MESH_REST_MAPPING_STALE"
                continue
            with contextlib.suppress(KeyError, ValueError):
                values[name] = _number(row["value"])
    slots, textures = observation.get("material_slots"), observation.get("textures")
    if (
        isinstance(slots, list)
        and isinstance(textures, list)
        and observation.get("material_receipts")
    ):
        errors = len(set(profile.material_slots) - set(slots))
        files = {r.get("path"): r for r in verification.get("files", [])}
        for expected in profile.texture_requirements:
            matches = [row for row in textures if all(row.get(k) == v for k, v in expected.items())]
            if len(matches) != 1:
                errors += 1
                continue
            row = matches[0]
            actual = files.get(row.get("path"), {})
            if not actual.get("sha256") or row.get("sha256") != actual.get("sha256"):
                errors += 1
        values["material_texture_errors"] = errors
    result = {}
    for name, rule in profile.metrics.items():
        value = values.get(name)
        available = type(value) in (int, float) and math.isfinite(value)
        verdict = "unknown"
        if available:
            verdict = (
                "pass"
                if rule.get("min", -math.inf) <= value <= rule.get("max", math.inf)
                else "fail"
            )
        if name in bounds and available:
            lower, upper = bounds[name]["lower"], bounds[name]["upper"]
            minimum, maximum = rule.get("min", -math.inf), rule.get("max", math.inf)
            verdict = (
                "pass"
                if minimum <= lower and upper <= maximum
                else "fail"
                if upper < minimum or lower > maximum
                else "unknown"
            )
            if verdict == "unknown":
                reasons[name] = "OUTPUT_SURFACE_BOUND_INCONCLUSIVE"
        result[name] = {
            "name": name,
            "value": value if available else None,
            "unit": METRIC_UNITS[name],
            "availability": "observed" if available else "unavailable",
            "verdict": verdict,
            "threshold": rule,
            "method": "bidirectional_triangle_distance_bounds"
            if name in bounds
            else "complete_export_mesh"
            if name in values
            else "unavailable",
            "bounds": bounds.get(name),
            "sample_count": len(mesh.get("faces", [])) if available else 0,
            "coverage": 1 if available else 0,
            "source_receipts": [mesh.get("artifact", {})] if available else [],
            "document_epoch": observation.get("document_epoch"),
            "mesh_epoch": observation.get("mesh_epoch"),
            "reason_code": reasons.get(name) if verdict == "unknown" else None,
        }
        if not available:
            result[name]["reason_code"] = reasons.get(name, "OUTPUT_METRIC_UNAVAILABLE")
    failed = any(row["verdict"] == "fail" for row in result.values())
    complete = not failed and all(
        row["verdict"] == "pass"
        for name, row in result.items()
        if profile.metrics[name]["required"]
    )
    if not any(rule["required"] for rule in profile.metrics.values()):
        complete = False
    return {
        "state": "fail" if failed else "pass" if complete else "unverified",
        "complete": complete,
        "production_ready": complete,
        "profile_id": profile.id,
        "metrics": result,
        "scope": "final_output_mesh_not_simulation_strain",
        "simulation_strain_transferred": result.get("final_mesh_strain", {}).get("verdict")
        == "pass",
        "render_thickness_mm": profile.render_thickness_mm,
        "simulation_collision_thickness_mm": profile.simulation_collision_thickness_mm,
    }
