"""Conservative, bounded observations of two already-exported triangle OBJs.

Call observe_clearance(cloth_obj, avatar_obj, clearance=..., same_coordinate_frame=True).
No transforms, unit conversion, exporters, native calls or third-party packages.
Parsing/argument errors raise ExportError (filesystem errors propagate); unsupported
geometry, ambiguous rays and exhausted geometry budgets return an unverified result.
The caller authorizes the paths, supplies stable files, and attests their common frame.
Arithmetic is exact for the finite binary floats produced by mesh_observation._read,
NOT for the original decimal strings or the physical/simulated garment.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from ..presets.export_profiles import ExportError
from .mesh_observation import _identity, _positive_limit, _read
from .paths import InspectionLimits

__all__ = ["observe_clearance"]

_LIMITATIONS = [
    "The caller attests a common coordinate frame; registration is not independently verified.",
    "Export units, basis, skin thickness and simulation validity are uninterpreted.",
    "Exact arithmetic applies to parsed binary floats, not original decimal coordinates.",
    "Exact coordinate welding uses parsed coordinate equality, with no distance tolerance.",
    "Triangle AABB distance greater than clearance is sufficient, not necessary, separation.",
    "Candidate AABBs do not demonstrate contact or triangle intersection.",
    "Containment means odd-even parity per closed edge-manifold shell, not a solid union.",
    "No avatar or cloth self-intersection certification, physical identity or watertight export "
    "provenance.",
    "Zero-area triangles remain in surface-distance checks, but contribute no volume to "
    "closed-shell parity.",
    "Unreferenced vertices are unsupported; components and shells are geometric locators only.",
    "File stat checks detect ordinary changes, not adversarial replacement or atomic snapshots.",
]


class _Unverified(Exception):
    pass


@dataclass
class _Budget:
    maximum: int
    used: int = 0

    def spend(self, count: int = 1) -> None:
        if count > self.maximum - self.used:
            raise _Unverified("geometry_work_limit")
        self.used += count


def _sub(a, b):
    return tuple(x - y for x, y in zip(a, b, strict=False))


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b, strict=False))


def _rational(value: float, max_bits: int) -> Fraction:
    result = Fraction(value)
    if max(abs(result.numerator).bit_length(), result.denominator.bit_length()) > max_bits:
        raise _Unverified("coordinate_or_clearance_rational_bit_limit")
    return result


def _prepare(mesh, label: str, max_bits: int, budget: _Budget):
    """Keep zero-area primitives for distance checks; separate volume-bearing faces."""
    if not mesh.faces:
        raise _Unverified(f"{label}_empty_surface")
    positions, vertices, mapping = {}, [], []
    for position in mesh.vertices:
        budget.spend()
        if position not in positions:
            positions[position] = len(vertices)
            vertices.append(tuple(_rational(v, max_bits) for v in position))
        mapping.append(positions[position])
    faces, seen, used_source, degenerate = [], set(), set(), []
    for source in mesh.faces:
        budget.spend()
        if len(source) != 3:
            raise _Unverified(f"{label}_nontriangular_surface")
        face = tuple(mapping[v] for v in source)
        key = tuple(sorted(face))
        a, b, c = (vertices[v] for v in face)
        if not any(_cross(_sub(b, a), _sub(c, a))):
            degenerate.append(len(faces))
        else:
            if key in seen:
                raise _Unverified(f"{label}_duplicate_face_after_exact_weld")
            seen.add(key)
        faces.append(face)
        used_source.update(source)
    if len(used_source) != len(mesh.vertices):
        raise _Unverified(f"{label}_unreferenced_vertices")
    if len(degenerate) == len(faces):
        raise _Unverified(f"{label}_empty_area_surface")
    return vertices, faces, degenerate


def _components(vertices, faces, budget: _Budget):
    parent = list(range(len(vertices)))
    sizes = [1] * len(parent)

    def root(v):
        while parent[v] != v:
            parent[v] = parent[parent[v]]
            v = parent[v]
        return v

    for face in faces:
        budget.spend()
        for v in face[1:]:
            a, b = root(face[0]), root(v)
            if a != b:
                if sizes[a] < sizes[b]:
                    a, b = b, a
                parent[b] = a
                sizes[a] += sizes[b]
    groups = {}
    for index, face in enumerate(faces):
        budget.spend()
        groups.setdefault(root(face[0]), []).append(index)
    return list(groups.values())


def _closed_avatar(faces, budget: _Budget) -> None:
    # Exactly two incident faces per undirected edge. At each vertex the link
    # must be one cycle, excluding shells pinched together at a welded point.
    edges, links = {}, {}
    for a, b, c in faces:
        budget.spend()
        for u, v in ((a, b), (b, c), (c, a)):
            edge = (min(u, v), max(u, v))
            edges[edge] = edges.get(edge, 0) + 1
        for center, u, v in ((a, b, c), (b, c, a), (c, a, b)):
            link = links.setdefault(center, {})
            link.setdefault(u, []).append(v)
            link.setdefault(v, []).append(u)
    if any(count != 2 for count in edges.values()):
        raise _Unverified("avatar_not_closed_two_face_edge_incidence_after_exact_weld")
    for link in links.values():
        budget.spend(len(link))
        if any(len(neighbors) != 2 for neighbors in link.values()):
            raise _Unverified("avatar_nonmanifold_vertex_link")
        visited, pending = set(), [next(iter(link))]
        while pending:
            vertex = pending.pop()
            if vertex not in visited:
                visited.add(vertex)
                pending.extend(v for v in link[vertex] if v not in visited)
        if len(visited) != len(link):
            raise _Unverified("avatar_disconnected_vertex_link_after_exact_weld")


def _face_box(vertices, face):
    return (
        tuple(min(vertices[v][i] for v in face) for i in range(3)),
        tuple(max(vertices[v][i] for v in face) for i in range(3)),
    )


@dataclass
class _Node:
    box: tuple
    count: int
    face: int | None = None
    left: _Node | None = None
    right: _Node | None = None


def _bvh(boxes, indices, budget: _Budget):
    budget.spend(len(indices))
    box = (
        tuple(min(boxes[f][0][i] for f in indices) for i in range(3)),
        tuple(max(boxes[f][1][i] for f in indices) for i in range(3)),
    )
    if len(indices) == 1:
        return _Node(box, 1, face=indices[0])
    axis = max(range(3), key=lambda i: box[1][i] - box[0][i])
    # Account conservatively for sorting as well as box construction. Balanced
    # median subdivision bounds recursion independently of geometry quality.
    budget.spend(len(indices) * len(indices).bit_length())
    indices = sorted(indices, key=lambda f: boxes[f][0][axis] + boxes[f][1][axis])
    middle = len(indices) // 2
    return _Node(
        box,
        len(indices),
        left=_bvh(boxes, indices[:middle], budget),
        right=_bvh(boxes, indices[middle:], budget),
    )


def _boxes_separated(a, b, squared_clearance):
    gaps = [max(0, a[0][i] - b[1][i], b[0][i] - a[1][i]) for i in range(3)]
    return sum(gap * gap for gap in gaps) > squared_clearance


def _surface_separation(cloth, avatar, epsilon, budget: _Budget):
    pending = [(cloth, avatar)]
    visits = 0
    while pending:
        budget.spend()
        visits += 1
        a, b = pending.pop()
        if _boxes_separated(a.box, b.box, epsilon * epsilon):
            continue
        if a.face is not None and b.face is not None:
            return {
                "status": "unverified",
                "sufficiently_separated": None,
                "reason": "triangle_aabb_distance_not_strictly_greater_than_clearance",
                "candidate_face_indices": [a.face, b.face],
                "node_pair_visits": visits,
            }
        if a.face is None and (b.face is not None or a.count >= b.count):
            pending.extend(((a.left, b), (a.right, b)))
        else:
            pending.extend(((a, b.left), (a, b.right)))
    return {
        "status": "observed",
        "sufficiently_separated": True,
        "reason": "all_triangle_pair_aabb_distances_strictly_exceed_clearance",
        "node_pair_visits": visits,
    }


_DIRECTIONS = ((1, 2, 3), (-3, 5, 7), (11, -13, 17))


def _parity(anchor, direction, vertices, faces, shell, budget: _Budget):
    """Exact Moller-Trumbore signs; never perturb or count a boundary hit."""
    hits = set()
    for index in shell:
        budget.spend()
        a, b, c = (vertices[v] for v in faces[index])
        e1, e2, offset = _sub(b, a), _sub(c, a), _sub(anchor, a)
        p = _cross(direction, e2)
        determinant = _dot(e1, p)
        if determinant == 0:
            if _dot(offset, _cross(e1, e2)) == 0:
                return None, "ray_coplanar_with_triangle_plane"
            continue
        u = _dot(offset, p)
        q = _cross(offset, e1)
        v, t = _dot(direction, q), _dot(e2, q)
        if determinant < 0:
            determinant, u, v, t = -determinant, -u, -v, -t
        if t < 0 or u < 0 or v < 0 or u + v > determinant:
            continue
        if t == 0 or u == 0 or v == 0 or u + v == determinant:
            return None, "ray_origin_or_edge_or_vertex_hit"
        distance_parameter = t / determinant
        if distance_parameter in hits:
            return None, "coincident_ray_surface_hits"
        hits.add(distance_parameter)
    return bool(len(hits) % 2), None


def observe_clearance(
    cloth_obj: str | Path,
    avatar_obj: str | Path,
    *,
    clearance: float,
    same_coordinate_frame: bool,
    limits: InspectionLimits | None = None,
    max_vertices: int = 50_000,
    max_faces: int = 100_000,
    max_face_corners: int = 300_000,
    max_work: int = 5_000_000,
    max_component_shell_pairs: int = 10_000,
    max_rational_bits: int = 256,
) -> dict:
    """Return JSON primitives; True only for separation AND outside every shell.

    clearance is a positive finite number in the caller's uninterpreted export
    coordinates. No default is guessed. same_coordinate_frame must be an actual
    bool; False returns unverified without reading files. Geometry limits apply
    per mesh; InspectionLimits.max_total_bytes applies to the two files together.
    max_work bounds preprocessing, BVH building/traversal and ray-triangle work;
    max_rational_bits bounds each exact input numerator/denominator (derived
    fixed-degree arithmetic may be larger). No wall-time deadline is promised.

    False means a whole connected cloth component has demonstrated odd-even
    containment in a closed avatar shell, with global surface separation already
    established. None means unavailable/ambiguous, never demonstrated collision.
    All three nondegenerate fixed ray directions must agree for every pair.
    A single ambiguous pair prevents either True or False, even if other pairs
    yielded containment. Reports use zero-based source face indices; component
    and shell ordinals follow first face occurrence after exact coordinate weld.
    """
    for cap in (
        max_vertices,
        max_faces,
        max_face_corners,
        max_work,
        max_component_shell_pairs,
        max_rational_bits,
    ):
        _positive_limit(cap)
    if type(clearance) not in (int, float) or clearance <= 0:
        raise ExportError("CLEARANCE_MUST_BE_POSITIVE_FINITE_NUMBER")
    try:
        epsilon_float = float(clearance)
    except OverflowError as exc:
        raise ExportError("CLEARANCE_MUST_BE_POSITIVE_FINITE_NUMBER") from exc
    if not math.isfinite(epsilon_float):
        raise ExportError("CLEARANCE_MUST_BE_POSITIVE_FINITE_NUMBER")
    if type(same_coordinate_frame) is not bool:
        raise ExportError("CLEARANCE_FRAME_ATTESTATION_MUST_BE_BOOLEAN")
    limits = limits or InspectionLimits()
    budget = _Budget(max_work)
    result = {
        "collision_clear": None,
        "status": "unverified",
        "reason": None,
        "clearance": clearance,
        "coordinate_space": "caller_attested_common_uninterpreted_export_frame",
        "same_coordinate_frame_attested": same_coordinate_frame,
        "surface_separation": {"status": "not_evaluated", "sufficiently_separated": None},
        "containment": {"status": "not_evaluated", "pairs": []},
        "resource_limits": {
            "max_vertices_per_mesh": max_vertices,
            "max_faces_per_mesh": max_faces,
            "max_face_corners_per_mesh": max_face_corners,
            "max_work": max_work,
            "max_component_shell_pairs": max_component_shell_pairs,
            "max_rational_bits": max_rational_bits,
            "max_file_bytes": limits.max_file_bytes,
            "max_text_bytes": limits.max_text_bytes,
            "max_total_bytes": limits.max_total_bytes,
            "max_files": limits.max_files,
            "max_records": limits.max_records,
            "max_line_bytes": limits.max_line_bytes,
        },
        "work_used": 0,
        "limitations": list(_LIMITATIONS),
    }
    if not same_coordinate_frame:
        result["reason"] = "common_coordinate_frame_not_attested"
        return result
    paths = [Path(cloth_obj), Path(avatar_obj)]
    identities = [_identity(path, limits) for path in paths]
    if paths[0].resolve() == paths[1].resolve() or identities[0][:2] == identities[1][:2]:
        raise ExportError("CLEARANCE_REQUIRES_SEPARATE_FILES")
    if limits.max_files < 2 or sum(item[2] for item in identities) > limits.max_total_bytes:
        raise ExportError("CLEARANCE_COMBINED_FILE_LIMIT")
    meshes = [_read(path, limits, max_vertices, max_faces, max_face_corners) for path in paths]
    if identities != [_identity(path, limits) for path in paths]:
        raise ExportError("ARTIFACT_CHANGED_DURING_INSPECTION")
    result["inputs"] = [
        {
            "role": role,
            "path": str(path),
            "bytes": identity[2],
            "mtime_ns": identity[3],
            "vertex_count": len(mesh.vertices),
            "face_count": len(mesh.faces),
        }
        for role, path, identity, mesh in zip(
            ("cloth", "avatar"), paths, identities, meshes, strict=False
        )
    ]
    try:
        epsilon = _rational(clearance, max_rational_bits)
        cv, cf, cd = _prepare(meshes[0], "cloth", max_rational_bits, budget)
        av, af, ad = _prepare(meshes[1], "avatar", max_rational_bits, budget)
        result['zero_area_primitives'] = {
            'cloth_source_face_indices': cd,
            'avatar_source_face_indices': ad,
            'surface_distance_check': 'all source faces retained',
            'volume_rule': 'exactly zero-area faces contribute no closed-shell volume',
        }
        omitted = set(ad)
        volume_faces = [face for index, face in enumerate(af) if index not in omitted]
        components = _components(cv, cf, budget)
        shells = _components(av, volume_faces, budget)
        result["cloth_component_count"] = len(components)
        result["avatar_shell_count"] = len(shells)
        _closed_avatar(volume_faces, budget)
        result["avatar_topology"] = (
            "nonzero_area_faces_exact_weld_two_face_edges_and_single_cycle_vertex_links"
        )
        trees = []
        for vertices, faces in ((cv, cf), (av, af)):
            budget.spend(len(faces))
            boxes = [_face_box(vertices, face) for face in faces]
            trees.append(_bvh(boxes, list(range(len(faces))), budget))
        result["surface_separation"] = _surface_separation(*trees, epsilon, budget)
        if result["surface_separation"]["sufficiently_separated"] is not True:
            raise _Unverified("surface_clearance_unresolved_candidate_boxes")
        pairs = result["containment"]["pairs"]
        required = len(components) * len(shells)
        result["containment"]["required_pair_count"] = required
        if required > max_component_shell_pairs:
            raise _Unverified("component_shell_pair_limit")
        any_inside = False
        for ci, component in enumerate(components):
            anchor = cv[cf[component[0]][0]]
            for si, shell in enumerate(shells):
                pair = {
                    "cloth_component_index": ci,
                    "avatar_shell_index": si,
                    "anchor_source_face_index": component[0],
                    "anchor_corner": 0,
                    "inside": None,
                    "rays": [],
                }
                pairs.append(pair)
                votes = []
                for direction in _DIRECTIONS:
                    inside, ambiguity = _parity(anchor, direction, av, volume_faces, shell, budget)
                    pair["rays"].append(
                        {"direction": list(direction), "inside": inside, "ambiguity": ambiguity}
                    )
                    if ambiguity:
                        raise _Unverified(ambiguity)
                    votes.append(inside)
                if len(set(votes)) != 1:
                    raise _Unverified("ray_parities_disagree")
                pair["inside"] = votes[0]
                any_inside = any_inside or votes[0]
        result["containment"]["status"] = "observed"
        result["collision_clear"] = not any_inside
        result["status"] = "observed"
        result["reason"] = (
            "demonstrated_component_containment"
            if any_inside
            else "sufficient_surface_clearance_and_all_components_outside_each_shell"
        )
    except _Unverified as exc:
        result["reason"] = str(exc)
        if result["surface_separation"]["sufficiently_separated"] is True:
            result["containment"]["status"] = "unverified"
    finally:
        result["work_used"] = budget.used
    if identities != [_identity(path, limits) for path in paths]:
        raise ExportError("ARTIFACT_CHANGED_DURING_INSPECTION")
    return result
