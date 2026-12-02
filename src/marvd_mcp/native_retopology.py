"""Apply MD's native retopology dialog and observe its actual exported surface.

Targets are explicit snapshot handles. Complete OBJ object/group scopes must map
uniquely to observed native pattern names in the current document; they are not
persistent native IDs. The files come from the installed ExportRunner factory,
with identical thin, unmerged, garment-only options. Dialog completion is only
route evidence; changed connectivity and preserved surface data are separate
requirements. No retry, restoration, synthetic mesh or boundary-triangle waiver.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections import Counter, deque
from copy import deepcopy
from pathlib import Path

from .artifacts.mesh_observation import read_obj_geometry
from .artifacts.paths import InspectionLimits, checked_path, file_record
from .presets.export_profiles import ExportError, profile_from_mapping
from .scene.snapshots import ObservedSnapshot, resolve_ref, snapshot_hash
from .shared.codec import NativeCodec, digest

CAPABILITY = "workflow.qt_retopology"
_UV_TOLERANCE = 1e-6  # Relative to max(1, exported UV extent), in OBJ UV units.


class _Refusal(ValueError):
    def __init__(self, reason_code, detail=None):
        self.reason_code = reason_code
        self.detail = detail
        super().__init__(reason_code)


def _require(condition, reason, detail=None):
    if not condition:
        raise _Refusal(reason, detail)


def _rows_hash(rows):
    """Stream complete observations instead of exceeding the wire codec node cap."""
    checksum = hashlib.sha256()
    for row in rows:
        checksum.update(json.dumps(row, separators=(",", ":"), allow_nan=False).encode("utf-8"))
        checksum.update(b"\n")
    return checksum.hexdigest()


def _receipt_value(receipt):
    value = NativeCodec().decode(receipt["result"])
    return value["native_return"] if type(value) is dict and "native_return" in value else value


def _native_success(receipt):
    return (
        type(receipt) is dict
        and receipt.get("evidence_origin") == "md_native"
        and receipt.get("native_started") is True
        and receipt.get("transport_state") == "responded"
        and receipt.get("api_outcome") == "success"
        and receipt.get("postcondition_state") == "passed"
        and receipt.get("effect_state") == "applied"
    )


def _connectivity_hash(mesh, edges):
    """Index-independent cell-incidence refinement: inequality proves a change.

    Equal fingerprints can hide a change, so equality is refused. Positions, UV,
    labels, face order and export index numbering never enter this fingerprint.
    Vertices, undirected edges and faces form the observed cell complex.
    """
    nv, nf = mesh["vertex_count"], mesh["face_count"]
    graph = [[] for _ in range(nv + len(edges) + nf)]
    face_base = nv + len(edges)
    for offset, ((a, b), uses) in enumerate(edges.items()):
        node = nv + offset
        for neighbour in (a, b, *(face_base + use[0] for use in uses)):
            graph[node].append(neighbour)
            graph[neighbour].append(node)
    colors = [
        hashlib.sha256(kind).digest()
        for kind in ([b"vertex"] * nv + [b"edge"] * len(edges) + [b"face"] * nf)
    ]
    for _ in range(6):
        colors = [
            hashlib.sha256(colors[i] + b"".join(sorted(colors[j] for j in adjacent))).digest()
            for i, adjacent in enumerate(graph)
        ]
    checksum = hashlib.sha256(b"obj-cell-incidence-refinement-v1\n")
    for block in (colors[:nv], colors[nv:face_base], colors[face_base:]):
        checksum.update(str(len(block)).encode("ascii") + b"\n")
        for color in sorted(block):
            checksum.update(color)
    return checksum.hexdigest()


def _cross(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _simplify_loop(points, tolerance, position_tolerance):
    """Remove only straight subdivisions in both UV and 3D boundary coordinates."""
    count = len(points)
    previous = [(i - 1) % count for i in range(count)]
    following = [(i + 1) % count for i in range(count)]
    alive = [True] * count
    pending = deque(range(count))
    remaining = count
    while pending and remaining > 3:
        i = pending.popleft()
        if not alive[i]:
            continue
        left, right = previous[i], following[i]
        a, b, c = (points[j][:2] for j in (left, i, right))
        length = math.dist(a, c)
        if length <= tolerance or abs(_cross(a, c, b)) > tolerance * length:
            continue
        projection = sum((b[k] - a[k]) * (c[k] - a[k]) for k in range(2))
        if not 0 <= projection <= length * length:
            continue
        pa, pb, pc = (points[j][2:] for j in (left, i, right))
        segment = tuple(pc[k] - pa[k] for k in range(3))
        squared = math.fsum(x * x for x in segment)
        if squared <= position_tolerance * position_tolerance:
            continue
        parameter = math.fsum((pb[k] - pa[k]) * segment[k] for k in range(3)) / squared
        if (
            not 0 <= parameter <= 1
            or math.dist(pb, tuple(pa[k] + parameter * segment[k] for k in range(3)))
            > position_tolerance
        ):
            continue
        uv_parameter = projection / (length * length)
        # UV and XYZ have independent export precision and units. Project in
        # UV, then require the *same* interpolation to match XYZ in its own
        # tolerance. Inverting rounded XYZ back into UV amplified OBJ's 1e-6
        # coordinate rounding and retained arbitrary straight subdivisions.
        if (
            math.dist(pb, tuple(pa[k] + uv_parameter * segment[k] for k in range(3)))
            > position_tolerance
        ):
            continue
        alive[i] = False
        remaining -= 1
        following[left], previous[right] = right, left
        pending.extend((left, right))
    start = min((i for i in range(count) if alive[i]), key=lambda i: points[i])
    result, cursor = [], start
    while not result or cursor != start:
        result.append(points[cursor])
        cursor = following[cursor]
    return result


def _uv_domain(loops, winding, tolerance):
    """Admit simple planar domains, so matching boundaries proves region coverage."""
    _require(
        sum(map(len, loops)) <= 4096,
        "RETOPOLOGY_UV_DOMAIN_BOUNDARY_COMPLEXITY_UNSUPPORTED",
        {"boundary_corner_count": sum(map(len, loops)), "maximum_corners": 4096},
    )
    segments, areas = [], []
    for li, loop in enumerate(loops):
        points = [p[:2] for p in loop]
        area = (
            math.fsum(
                _cross(points[0], points[i], points[i + 1]) for i in range(1, len(points) - 1)
            )
            / 2
        )
        _require(
            math.isfinite(area) and abs(area) > tolerance * tolerance,
            "RETOPOLOGY_UV_DOMAIN_BOUNDARY_DEGENERATE",
        )
        areas.append(area)
        for i, a in enumerate(points):
            b, c = points[(i + 1) % len(points)], points[(i + 2) % len(points)]
            _require(math.dist(a, b) > tolerance, "RETOPOLOGY_UV_DOMAIN_BOUNDARY_DEGENERATE")
            _require(
                abs(_cross(a, b, c)) > tolerance * (math.dist(a, b) + math.dist(b, c))
                or sum((a[k] - b[k]) * (c[k] - b[k]) for k in range(2)) < 0,
                "RETOPOLOGY_UV_DOMAIN_BOUNDARY_SELF_OVERLAP",
            )
            segments.append(
                (min(a[0], b[0]), max(a[0], b[0]), min(a[1], b[1]), max(a[1], b[1]), li, i, a, b)
            )

    def on_segment(a, b, point):
        return all(
            min(a[k], b[k]) - tolerance <= point[k] <= max(a[k], b[k]) + tolerance for k in range(2)
        ) and abs(_cross(a, b, point)) <= tolerance * math.dist(a, b)

    active, comparisons = [], 0
    for segment in sorted(segments):
        active = [other for other in active if other[1] + tolerance >= segment[0]]
        for other in active:
            comparisons += 1
            _require(
                comparisons <= 2_000_000, "RETOPOLOGY_UV_DOMAIN_INTERSECTION_CORRELATION_LIMIT"
            )
            if other[3] + tolerance < segment[2] or segment[3] + tolerance < other[2]:
                continue
            if other[4] == segment[4] and (other[5] - segment[5]) % len(loops[segment[4]]) in (
                1,
                len(loops[segment[4]]) - 1,
            ):
                continue  # The shared adjacent corner was checked for backtracking above.
            a, b, c, d = other[6], other[7], segment[6], segment[7]
            intersects = (
                on_segment(a, b, c)
                or on_segment(a, b, d)
                or on_segment(c, d, a)
                or on_segment(c, d, b)
                or (
                    (_cross(a, b, c) > 0) != (_cross(a, b, d) > 0)
                    and (_cross(c, d, a) > 0) != (_cross(c, d, b) > 0)
                )
            )
            _require(not intersects, "RETOPOLOGY_UV_DOMAIN_BOUNDARIES_INTERSECT_OR_TOUCH")
        active.append(segment)

    outer = [i for i, area in enumerate(areas) if area * winding > 0]
    _require(len(outer) == 1, "RETOPOLOGY_UV_DOMAIN_OUTER_BOUNDARY_AMBIGUOUS")

    def inside(point, loop):
        x, y = point[:2]
        contained = False
        for i, a in enumerate(loop):
            b = loop[(i + 1) % len(loop)]
            if (a[1] > y) != (b[1] > y):
                crossing = a[0] + (y - a[1]) * (b[0] - a[0]) / (b[1] - a[1])
                if x < crossing:
                    contained = not contained
        return contained

    holes = [loop for i, loop in enumerate(loops) if i != outer[0]]
    for i, hole in enumerate(holes):
        _require(
            inside(hole[0], loops[outer[0]])
            and not any(inside(hole[0], other) or inside(other[0], hole) for other in holes[:i]),
            "RETOPOLOGY_UV_DOMAIN_HOLE_LAYOUT_UNSUPPORTED",
        )
    area = math.fsum(areas) * winding
    _require(math.isfinite(area) and area > 0, "RETOPOLOGY_UV_DOMAIN_AREA_INVALID")
    return area


def _mesh_subset(mesh, face_indices):
    """Retain complete faces with local first-use indices, never native vertex IDs."""
    maps = [{}, {}, {}]
    arrays = [[], [], []]
    source_arrays = [mesh["vertices"], mesh["texture_coordinates"], mesh["normals"]]

    def local(kind, index):
        if index is None:
            return None
        if index not in maps[kind]:
            maps[kind][index] = len(arrays[kind])
            arrays[kind].append(source_arrays[kind][index])
        return maps[kind][index]

    faces, corners, scopes, smoothing = [], [], [], []
    for index in face_indices:
        faces.append([local(0, vertex) for vertex in mesh["faces"][index]])
        corners.append(
            [
                [local(kind, value) for kind, value in enumerate(corner)]
                for corner in mesh["face_corners"][index]
            ]
        )
        scopes.append(mesh["face_scopes"][index])
        if "face_smoothing" in mesh:
            smoothing.append(mesh["face_smoothing"][index])
    vertices, texcoords, normals = arrays
    extents = [max(v[k] for v in vertices) - min(v[k] for v in vertices) for k in range(3)]
    _require(all(math.isfinite(v) for v in extents), "RETOPOLOGY_EXPORT_EXTENT_NONFINITE")
    result = {
        "vertices": vertices,
        "texture_coordinates": texcoords,
        "normals": normals,
        "faces": faces,
        "face_corners": corners,
        "face_scopes": scopes,
        "face_smoothing": smoothing,
        "vertex_count": len(vertices),
        "face_count": len(faces),
        "extents": extents,
        "all_faces_have_uv": mesh["all_faces_have_uv"],
        "topology_sha256": _rows_hash([[len(vertices)], *faces]),
    }
    result["content_sha256"] = _rows_hash(
        [kind, row]
        for kind in (
            "vertices",
            "texture_coordinates",
            "normals",
            "faces",
            "face_corners",
            "face_scopes",
            "face_smoothing",
        )
        for row in result[kind]
    )
    return result


def _partition_mesh(mesh, snapshot):
    """Map every exported face by exact, unique observed names and actual o/g scopes."""
    patterns = snapshot["patterns"]
    names = [row.get("name") for row in patterns]
    _require(
        all(type(name) is str and bool(name.strip()) for name in names)
        and len(set(names)) == len(names)
        and all(row.get("resolution") == "resolved" for row in patterns),
        "RETOPOLOGY_NATIVE_PATTERN_NAMES_AMBIGUOUS_OR_UNRESOLVED",
    )
    faces, corners, scopes = mesh["faces"], mesh["face_corners"], mesh["face_scopes"]
    _require(
        len(faces) == len(corners) == len(scopes) == mesh["face_count"],
        "RETOPOLOGY_FACE_DATA_INCOMPLETE",
    )
    partitions = {name: [] for name in names}
    observed_names = set(names)
    owners = {}
    for index, (face, scope) in enumerate(zip(faces, scopes, strict=False)):
        matches = observed_names.intersection([scope["object"], *scope["groups"]])
        _require(
            len(matches) == 1,
            "RETOPOLOGY_OBJ_PATTERN_SCOPE_AMBIGUOUS"
            if matches
            else "RETOPOLOGY_OBJ_PATTERN_SCOPE_UNMAPPED",
            {
                "face_index": index,
                "observed_scope": scope,
                "matching_native_names": sorted(matches),
            },
        )
        name = next(iter(matches))
        partitions[name].append(index)
        for vertex in face:
            _require(
                vertex not in owners or owners[vertex] == name,
                "RETOPOLOGY_EXPORT_PATTERNS_SHARE_VERTICES",
                {"pattern_name": name, "other_pattern_name": owners.get(vertex)},
            )
            owners[vertex] = name
    _require(len(owners) == mesh["vertex_count"], "RETOPOLOGY_EXPORT_ORPHAN_VERTICES")
    missing = [name for name, indices in partitions.items() if not indices]
    _require(not missing, "RETOPOLOGY_NATIVE_PATTERN_EXPORT_MISSING", {"pattern_names": missing})
    # The real schema retains s records separately from face scopes. Include each
    # effective smoothing setting in unchanged-partition content observations.
    smoothing, cursor, active = [], 0, None
    records = mesh["scope_records"]
    for index in range(len(faces)):
        while cursor < len(records) and records[cursor]["face_offset"] <= index:
            if records[cursor]["record"] == "s":
                active = records[cursor]["values"]
            cursor += 1
        smoothing.append(active)
    mesh["face_smoothing"] = smoothing
    return {name: _mesh_subset(mesh, indices) for name, indices in partitions.items()}


def _region_surface(mesh):
    """Complete connected manifold UV/material region, including spatial boundaries."""
    faces, corners, scopes = mesh["faces"], mesh["face_corners"], mesh["face_scopes"]
    _require(len(faces) == len(corners) == len(scopes), "RETOPOLOGY_FACE_DATA_INCOMPLETE")
    _require(mesh["all_faces_have_uv"], "RETOPOLOGY_PER_FACE_UV_REQUIRED")
    scope_keys = set()
    uv_by_vertex, uv_index_by_vertex, edges, used_vertices, areas, winding = (
        {},
        {},
        {},
        set(),
        [],
        None,
    )
    parent = list(range(mesh["vertex_count"]))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for fi, (face, face_corners, scope) in enumerate(zip(faces, corners, scopes, strict=False)):
        _require(
            len(face) in (3, 4) and len(set(face)) == len(face),
            "RETOPOLOGY_FACE_STRUCTURE_UNSUPPORTED",
        )
        _require(len(face_corners) == len(face), "RETOPOLOGY_FACE_DATA_INCOMPLETE")
        groups, material = scope["groups"], scope["material"]
        _require(
            type(material) is str and bool(material.strip()),
            "RETOPOLOGY_PER_FACE_MATERIAL_REQUIRED",
        )
        _require(bool(groups) or bool(scope["object"]), "RETOPOLOGY_EXPORT_SCOPE_UNOBSERVED")
        scope_keys.add((scope["object"], tuple(groups), material))
        points = []
        for vertex, corner in zip(face, face_corners, strict=False):
            _require(
                corner[0] == vertex and corner[1] is not None, "RETOPOLOGY_PER_FACE_UV_REQUIRED"
            )
            uv = mesh["texture_coordinates"][corner[1]]
            _require(len(uv) == 2, "RETOPOLOGY_UV_DIMENSION_UNSUPPORTED")
            point = tuple(uv)
            _require(
                vertex not in uv_by_vertex or uv_by_vertex[vertex] == point,
                "RETOPOLOGY_UV_SEAM_CORRESPONDENCE_UNAVAILABLE",
            )
            _require(
                vertex not in uv_index_by_vertex or uv_index_by_vertex[vertex] == corner[1],
                "RETOPOLOGY_UV_SEAM_CORRESPONDENCE_UNAVAILABLE",
            )
            uv_by_vertex[vertex] = point
            uv_index_by_vertex[vertex] = corner[1]
            points.append(point)
            used_vertices.add(vertex)
            parent[root(vertex)] = root(face[0])
        turns = [
            _cross(points[i - 1], points[i], points[(i + 1) % len(points)])
            for i in range(len(points))
        ]
        _require(
            all(x > 0 for x in turns) or all(x < 0 for x in turns),
            "RETOPOLOGY_DEGENERATE_OR_NONCONVEX_UV_FACE",
        )
        direction = 1 if turns[0] > 0 else -1
        _require(winding is None or direction == winding, "RETOPOLOGY_UV_WINDING_INCONSISTENT")
        winding = direction
        area = (
            abs(
                math.fsum(
                    _cross(points[0], points[i], points[i + 1]) for i in range(1, len(points) - 1)
                )
            )
            / 2
        )
        _require(math.isfinite(area) and area > 0, "RETOPOLOGY_UV_AREA_INVALID")
        areas.append(area)
        # An index quad with collapsed exported positions is not a usable native
        # quad. Both triangles of its source-order tessellation must have area.
        positions = [mesh["vertices"][v] for v in face]
        for i in range(1, len(positions) - 1):
            a = [positions[i][k] - positions[0][k] for k in range(3)]
            b = [positions[i + 1][k] - positions[0][k] for k in range(3)]
            cross = [
                a[1] * b[2] - a[2] * b[1],
                a[2] * b[0] - a[0] * b[2],
                a[0] * b[1] - a[1] * b[0],
            ]
            _require(
                all(math.isfinite(x) for x in cross) and any(x != 0 for x in cross),
                "RETOPOLOGY_DEGENERATE_EXPORTED_FACE",
            )
        for i, a in enumerate(face):
            b = face[(i + 1) % len(face)]
            edges.setdefault(tuple(sorted((a, b))), []).append((fi, a, b))
    _require(len(scope_keys) == 1, "RETOPOLOGY_MATERIAL_OR_GROUP_REGIONS_UNSUPPORTED")
    _require(len(used_vertices) == mesh["vertex_count"], "RETOPOLOGY_EXPORT_ORPHAN_VERTICES")
    _require(
        len({root(v) for v in used_vertices}) == 1,
        "RETOPOLOGY_SINGLE_PATTERN_MESH_CORRESPONDENCE_UNAVAILABLE",
    )
    boundary = {}
    incoming = Counter()
    for uses in edges.values():
        _require(len(uses) in (1, 2), "RETOPOLOGY_NONMANIFOLD_EDGES")
        if len(uses) == 2:
            _require(
                uses[0][1:] == (uses[1][2], uses[1][1]), "RETOPOLOGY_FACE_ORIENTATION_INCONSISTENT"
            )
        else:
            _, a, b = uses[0]
            _require(a not in boundary, "RETOPOLOGY_NONMANIFOLD_BOUNDARY")
            boundary[a] = b
            incoming[b] += 1
    _require(
        boundary and set(boundary) == set(incoming) and all(v == 1 for v in incoming.values()),
        "RETOPOLOGY_BOUNDARY_CORRESPONDENCE_UNAVAILABLE",
    )
    uv_points = list(uv_by_vertex.values())
    uv_bounds = [
        [min(p[k] for p in uv_points) for k in range(2)],
        [max(p[k] for p in uv_points) for k in range(2)],
    ]
    tolerance = _UV_TOLERANCE * max(1.0, *(uv_bounds[1][k] - uv_bounds[0][k] for k in range(2)))
    position_tolerance = _UV_TOLERANCE * max(1.0, *mesh["extents"])
    loops, remaining = [], set(boundary)
    while remaining:
        start, current, points = min(remaining), min(remaining), []
        while current in remaining:
            remaining.remove(current)
            points.append((*uv_by_vertex[current], *mesh["vertices"][current]))
            current = boundary[current]
        _require(current == start and len(points) >= 3, "RETOPOLOGY_BOUNDARY_LOOP_INVALID")
        loops.append(_simplify_loop(points, tolerance, position_tolerance))
    loops.sort(key=lambda loop: (len(loop), loop[0]))
    domain_area = _uv_domain(loops, winding, tolerance)
    _require(
        math.isclose(
            math.fsum(areas), domain_area, rel_tol=_UV_TOLERANCE, abs_tol=tolerance * tolerance
        ),
        "RETOPOLOGY_UV_DOMAIN_FACE_COVERAGE_UNPROVEN",
    )
    euler = mesh["vertex_count"] - len(edges) + mesh["face_count"]
    _require(euler == 2 - len(loops), "RETOPOLOGY_UV_SURFACE_TOPOLOGY_UNSUPPORTED")
    scope = next(iter(scope_keys))
    summary = {
        "vertex_count": mesh["vertex_count"],
        "face_count": mesh["face_count"],
        "face_arity_histogram": {str(k): v for k, v in sorted(Counter(map(len, faces)).items())},
        "source_index_connectivity_sha256": mesh["topology_sha256"],
        "connectivity_sha256": _connectivity_hash(mesh, edges),
        "connectivity_hash_definition": "index_independent_cell_incidence_refinement_v1_6_rounds",
        "per_face_uv_material_sha256": _rows_hash(
            [[mesh["texture_coordinates"][c[1]] for c in fc], fs]
            for fc, fs in zip(corners, scopes, strict=False)
        ),
        "all_faces_have_uv": True,
        "all_faces_have_material": True,
        "scope": {"object": scope[0], "groups": list(scope[1]), "material": scope[2]},
        "connected_components": 1,
        "uv_chart_count": 1,
        "uv_winding": winding,
        "uv_bounds": uv_bounds,
        "uv_area": math.fsum(areas),
        "uv_domain_proof": "simple_oriented_boundary_domain_disjoint_holes_and_complete_face_area",
        "boundary_edge_count": len(boundary),
        "boundary_loop_count": len(loops),
        "boundary_sha256": _rows_hash(loops),
        "euler_characteristic": euler,
        "boundary_uv_tolerance": tolerance,
        "boundary_position_tolerance": position_tolerance,
        "boundary_hash_scope": "ordered_loops_of_UV_XYZ_boundary_correspondence",
    }
    return summary, loops


def _compare_region(before, after, before_loops, after_loops):
    _require(before["scope"] == after["scope"], "RETOPOLOGY_FACE_MATERIAL_SCOPE_CHANGED")
    _require(before["uv_winding"] == after["uv_winding"], "RETOPOLOGY_UV_WINDING_CHANGED")
    _require(
        before["euler_characteristic"] == after["euler_characteristic"]
        and len(before_loops) == len(after_loops),
        "RETOPOLOGY_BOUNDARY_TOPOLOGY_CHANGED",
    )
    tolerance = max(before["boundary_uv_tolerance"], after["boundary_uv_tolerance"])
    position_tolerance = max(
        before["boundary_position_tolerance"], after["boundary_position_tolerance"]
    )
    used = set()
    for a in before_loops:
        uv_matches = [i for i, b in enumerate(after_loops) if _loop_matches(a, b, tolerance, None)]
        _require(bool(uv_matches), "RETOPOLOGY_BOUNDARY_UV_CHANGED")
        matches = [
            i for i in uv_matches if _loop_matches(a, after_loops[i], tolerance, position_tolerance)
        ]
        _require(bool(matches), "RETOPOLOGY_BOUNDARY_POSITION_CHANGED")
        _require(
            len(matches) == 1 and matches[0] not in used,
            "RETOPOLOGY_BOUNDARY_LOOP_CORRESPONDENCE_AMBIGUOUS",
        )
        used.add(matches[0])
    _require(
        math.isclose(
            before["uv_area"],
            after["uv_area"],
            rel_tol=_UV_TOLERANCE,
            abs_tol=tolerance * tolerance,
        ),
        "RETOPOLOGY_UV_COVERAGE_CHANGED",
    )


def _loop_matches(a, b, tolerance, position_tolerance):
    """Match oriented cycles independently of OBJ numbering and starting corner."""
    if len(a) != len(b):
        return False
    for offset, start in enumerate(b):
        if math.dist(a[0][:2], start[:2]) > tolerance:
            continue
        if all(
            math.dist(point[:2], b[(i + offset) % len(b)][:2]) <= tolerance
            and (
                position_tolerance is None
                or math.dist(point[2:], b[(i + offset) % len(b)][2:]) <= position_tolerance
            )
            for i, point in enumerate(a)
        ):
            return True
    return False


def _region_matches(before, after):
    try:
        _compare_region(before[0], after[0], before[1], after[1])
    except _Refusal:
        return False
    return True


def _surface(mesh):
    """Separate actual continuous UV/material/scope regions, not material-name sets.

    Chart cuts use actual OBJ corner UV-index incidence on physical edges. Each
    supported region must have a manifold planar UV domain with observable
    UV/XYZ boundaries. Closed charts, internal seam cuts that cannot be separated,
    and spatially indistinguishable regions are refused before native Apply.
    """
    faces, corners, scopes = mesh["faces"], mesh["face_corners"], mesh["face_scopes"]
    edges = {}
    parents = [list(range(len(faces))) for _ in range(3)]

    def root(parent, i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for fi, (face, face_corners) in enumerate(zip(faces, corners, strict=False)):
        _require(
            len(face) in (3, 4) and len(set(face)) == len(face),
            "RETOPOLOGY_FACE_STRUCTURE_UNSUPPORTED",
        )
        _require(len(face_corners) == len(face), "RETOPOLOGY_FACE_DATA_INCOMPLETE")
        for i, a in enumerate(face):
            b = face[(i + 1) % len(face)]
            edges.setdefault(tuple(sorted((a, b))), []).append((fi, a, b, i))
    boundary, incoming = {}, Counter()
    for uses in edges.values():
        _require(len(uses) in (1, 2), "RETOPOLOGY_NONMANIFOLD_EDGES")
        if len(uses) == 1:
            _, a, b, _ = uses[0]
            _require(a not in boundary, "RETOPOLOGY_NONMANIFOLD_BOUNDARY")
            boundary[a] = b
            incoming[b] += 1
            continue
        left, a, b, li = uses[0]
        right, rb, ra, ri = uses[1]
        _require((a, b) == (ra, rb), "RETOPOLOGY_FACE_ORIENTATION_INCONSISTENT")
        parents[0][root(parents[0], right)] = root(parents[0], left)
        left_uv = [corners[left][i][1] for i in (li, (li + 1) % len(faces[left]))]
        right_uv = [corners[right][i][1] for i in ((ri + 1) % len(faces[right]), ri)]
        if left_uv == right_uv:
            parents[1][root(parents[1], right)] = root(parents[1], left)
            if scopes[left] == scopes[right]:
                parents[2][root(parents[2], right)] = root(parents[2], left)
    _require(
        set(boundary) == set(incoming) and all(n == 1 for n in incoming.values()),
        "RETOPOLOGY_NONMANIFOLD_BOUNDARY",
    )
    remaining, loop_count = set(boundary), 0
    while remaining:
        start = current = min(remaining)
        length = 0
        while current in remaining:
            remaining.remove(current)
            current = boundary[current]
            length += 1
        _require(current == start and length >= 3, "RETOPOLOGY_BOUNDARY_LOOP_INVALID")
        loop_count += 1
    groups = {}
    for fi in range(len(faces)):
        groups.setdefault(root(parents[2], fi), []).append(fi)
    _require(
        len(groups) <= 256,
        "RETOPOLOGY_UV_MATERIAL_REGION_CORRELATION_LIMIT",
        {"observed_region_count": len(groups), "maximum_regions": 256},
    )
    regions = [_region_surface(_mesh_subset(mesh, indices)) for indices in groups.values()]
    for i, region in enumerate(regions):
        _compare_region(region[0], region[0], region[1], region[1])
        _require(
            not any(_region_matches(region, other) for other in regions[:i]),
            "RETOPOLOGY_UV_MATERIAL_REGIONS_SPATIALLY_AMBIGUOUS",
            {"region_index": i, "scope": region[0]["scope"]},
        )
    summary = {
        "vertex_count": mesh["vertex_count"],
        "face_count": mesh["face_count"],
        "face_arity_histogram": {str(k): v for k, v in sorted(Counter(map(len, faces)).items())},
        "source_index_connectivity_sha256": mesh["topology_sha256"],
        "connectivity_sha256": _connectivity_hash(mesh, edges),
        "connectivity_hash_definition": "index_independent_cell_incidence_refinement_v1_6_rounds",
        "complete_export_content_sha256": mesh["content_sha256"],
        "content_hash_scope": "complete_first_use_local_v_vt_vn_faces_corners_scopes_smoothing",
        "all_faces_have_uv": True,
        "all_faces_have_material": True,
        "connected_components": len({root(parents[0], fi) for fi in range(len(faces))}),
        "uv_chart_count": len({root(parents[1], fi) for fi in range(len(faces))}),
        "uv_chart_definition": "physical_edge_adjacency_with_shared_exported_corner_UV_indices",
        "uv_material_scope_region_count": len(regions),
        "uv_material_scope_regions": [region[0] for region in regions],
        "boundary_edge_count": len(boundary),
        "boundary_loop_count": loop_count,
        "euler_characteristic": mesh["vertex_count"] - len(edges) + len(faces),
        "region_correspondence": "unique_oriented_UV_XYZ_boundaries_scope_winding_area_topology",
    }
    return summary, regions


def _compare_surface(before, after, before_regions, after_regions):
    _require(
        before["connectivity_sha256"] != after["connectivity_sha256"],
        "RETOPOLOGY_CONNECTIVITY_CHANGE_UNPROVEN",
    )
    _require(
        after["face_arity_histogram"] == {"4": after["face_count"]},
        "RETOPOLOGY_NONQUAD_FACES_OBSERVED",
    )
    _require(
        all(
            before[key] == after[key]
            for key in (
                "euler_characteristic",
                "connected_components",
                "uv_chart_count",
                "boundary_loop_count",
            )
        ),
        "RETOPOLOGY_BOUNDARY_OR_CHART_TOPOLOGY_CHANGED",
    )
    _require(
        len(before_regions) == len(after_regions), "RETOPOLOGY_UV_MATERIAL_REGION_COUNT_CHANGED"
    )
    used = set()
    for i, region in enumerate(before_regions):
        matches = [j for j, other in enumerate(after_regions) if _region_matches(region, other)]
        _require(
            len(matches) == 1 and matches[0] not in used,
            "RETOPOLOGY_UV_MATERIAL_REGION_CORRESPONDENCE_CHANGED",
            {"before_region_index": i, "matching_after_region_indices": matches},
        )
        used.add(matches[0])


def _target_information_observed(target, runtime):
    errors = target.get("field_errors")
    if not errors:
        return target.get("information") is not None
    if (
        runtime.get("md_build") != "2026.1.263.59265"
        or runtime.get("python_abi") != "cpython-311"
        or errors != {"category": ["unavailable"]}
    ):
        return False
    # This build omits the optional category getter. Conversion correlates the
    # actual pattern name, fabric assignment and complete GetPatternInformation.
    info = target.get("information")
    if type(info) is not dict or info.get("name") != target.get("name"):
        return False
    native_id = info.get("uuid")
    return (
        type(native_id) is str
        and 1 <= len(native_id) <= 256
        and native_id == native_id.strip()
        and all(ord(char) >= 32 for char in native_id)
        and native_id not in {"0", "00000000-0000-0000-0000-000000000000"}
    )


def _pattern_catalog(snapshot):
    """Observed current-document native handles; no cross-document identity claim."""
    rows = snapshot["patterns"]
    _require(
        all(
            type(row.get("index")) is int
            and row["index"] >= 0
            and type(row.get("name")) is str
            and bool(row["name"].strip())
            and type(row.get("fabric_index")) is int
            and row["fabric_index"] >= 0
            and row.get("resolution") == "resolved"
            for row in rows
        )
        and len({row["name"] for row in rows}) == len(rows)
        and len({row["index"] for row in rows}) == len(rows),
        "RETOPOLOGY_NATIVE_PATTERN_NAMES_AMBIGUOUS_OR_UNRESOLVED",
    )
    return sorted((row["index"], row["name"], row["fabric_index"]) for row in rows)


def _file_observations_unchanged(summary):
    for row in [summary["artifact"], *summary["material_artifacts"]]:
        current = file_record(Path(row["path"]), InspectionLimits())
        _require(
            all(current[key] == row[key] for key in ("sha256", "bytes", "mtime_ns")),
            "RETOPOLOGY_EXPORT_EVIDENCE_CHANGED",
        )


class NativeRetopologyRunner:
    """Domain adapter for kind=native_retopology; the lead owns factory wiring.

    NativeRetopologyRunner(session, config, export_factory=export_factory).run
    accepts one selector: pattern_ref, pattern_index, pattern_refs, or
    pattern_indices, with polygon_count and optional timeout. Lists are explicit,
    nonempty, duplicate-free selections; omission never selects all patterns.
    Config is installation-owned {kind, export_profile_id}; the export factory has
    the existing signature (session, profile_id) -> handler(payload, cancel=...).
    """

    def __init__(
        self,
        session,
        config=None,
        *,
        export_factory,
        export_profile_id=None,
        quality_profile=None,
        quality_observer=None,
    ):
        if config is not None:
            _require(
                type(config) is dict
                and {"kind", "export_profile_id"} <= set(config)
                and not set(config) - {"kind", "export_profile_id", "quality", "quality_observer"}
                and config["kind"] == "native_retopology",
                "RETOPOLOGY_PROFILE_FIELDS_INVALID",
            )
            _require(export_profile_id is None, "RETOPOLOGY_EXPORT_PROFILE_AMBIGUOUS")
            export_profile_id = config["export_profile_id"]
            if config.get("quality") is not None:
                from .output_quality import profile_from_mapping

                _require(quality_profile is None, "RETOPOLOGY_QUALITY_PROFILE_AMBIGUOUS")
                quality_profile = profile_from_mapping(config["quality"])
            if config.get("quality_observer") is not None:
                _require(quality_observer is None, "RETOPOLOGY_QUALITY_OBSERVER_AMBIGUOUS")
                source = session.bridge.observation_adapters.get(config["quality_observer"])
                _require(callable(source), "RETOPOLOGY_QUALITY_OBSERVER_UNAVAILABLE")

                def quality_observer(mesh, report):
                    return source(session, mesh, report)

        _require(
            type(export_profile_id) is str
            and bool(export_profile_id.strip())
            and callable(export_factory),
            "RETOPOLOGY_EXPORT_FACTORY_REQUIRED",
        )
        self.session, self.export_factory = session, export_factory
        self.export_profile_id = export_profile_id
        from .output_quality import OutputQualityProfile

        _require(
            quality_profile is None or isinstance(quality_profile, OutputQualityProfile),
            "RETOPOLOGY_QUALITY_PROFILE_INVALID",
        )
        _require(
            quality_observer is None or callable(quality_observer),
            "RETOPOLOGY_QUALITY_OBSERVER_INVALID",
        )
        self.quality_profile = quality_profile
        self.quality_observer = quality_observer

    def handler(self):
        return self.run

    def _snapshot(self, references=None, *, pattern_indices=None):
        session = self.session
        observed = session.inspect()
        _require(
            isinstance(observed, ObservedSnapshot) and observed.source is session,
            "RETOPOLOGY_SNAPSHOT_SOURCE_MISMATCH",
        )
        snapshot = observed.value
        _require(
            snapshot.get("document_id") == session.document_id
            and snapshot.get("instance") == session.instance.to_dict(),
            "RETOPOLOGY_TARGET_DOCUMENT_MISMATCH",
        )
        patterns = snapshot.get("patterns", [])
        _require(
            type(patterns) is list
            and bool(patterns)
            and type(snapshot.get("patterns_count")) is int
            and snapshot["patterns_count"] == len(patterns),
            "RETOPOLOGY_NATIVE_PATTERN_CATALOG_INCOMPLETE",
        )
        _require(
            (references is None) != (pattern_indices is None),
            "RETOPOLOGY_EXPLICIT_TARGET_SELECTION_REQUIRED",
        )
        if pattern_indices is not None:
            references = []
            for index in pattern_indices:
                matches = [row for row in patterns if row.get("index") == index]
                _require(
                    len(matches) == 1,
                    "RETOPOLOGY_PATTERN_INDEX_UNRESOLVED",
                    {"pattern_index": index},
                )
                references.append(matches[0]["ref"])
        _require(bool(references), "RETOPOLOGY_EXPLICIT_TARGET_SELECTION_REQUIRED")
        targets = [resolve_ref(snapshot, reference) for reference in references]
        _require(
            len({row["index"] for row in targets}) == len(targets),
            "RETOPOLOGY_DUPLICATE_TARGET_SELECTION",
        )
        for target in targets:
            _require(
                type(target.get("index")) is int
                and target["index"] >= 0
                and type(target.get("fabric_index")) is int
                and target["fabric_index"] >= 0
                and _target_information_observed(target, session._runtime_snapshot),
                "RETOPOLOGY_NATIVE_TARGET_INFORMATION_REQUIRED",
                {"pattern_ref": target.get("ref"), "pattern_name": target.get("name")},
            )
        document = snapshot.get("document_observation") or {}
        _require(
            type(document.get("active_path")) is str
            and bool(document["active_path"])
            and document.get("document_generation") == session.document_generation,
            "RETOPOLOGY_NATIVE_DOCUMENT_PATH_REQUIRED",
        )
        return (
            snapshot,
            targets,
            (
                session.document_id,
                session.document_generation,
                deepcopy(session.instance.to_dict()),
                document["active_path"],
            ),
        )

    def _prerequisites(self, snapshot):
        session = self.session
        _require(session.evidence_origin == "md_native", "RETOPOLOGY_NATIVE_SESSION_REQUIRED")
        binding = session.bridge.bindings.get(CAPABILITY)
        _require(type(binding) is dict, "RETOPOLOGY_QT_BINDING_REQUIRED")
        _require(
            binding.get("kind") == "workflow"
            and binding.get("workflow") == "qt_retopology"
            and binding.get("module") is None
            and binding.get("function") is None
            and "scene_write" in binding.get("effects", [])
            and "qt_route_completed" in binding.get("required_postconditions", [])
            and binding.get("runtime_fingerprint") == snapshot.get("runtime_fingerprint")
            and bool(snapshot.get("runtime_fingerprint")),
            "RETOPOLOGY_QT_BINDING_CHANGED",
        )
        contract = binding.get("qt_dialog_contract")
        _require(
            type(contract) is dict
            and set(contract) == {"dialog", "polygon_count", "apply"}
            and all(
                type(row) is dict
                and set(row) == {"object_name", "class_name"}
                and all(type(v) is str and bool(v) for v in row.values())
                for row in contract.values()
            ),
            "QT_RETOPOLOGY_DIALOG_CAPTURE_REQUIRED",
        )
        config = session.bridge.domain_profiles.get("export", {}).get(self.export_profile_id)
        _require(
            type(config) is dict and type(config.get("profile")) is dict,
            "RETOPOLOGY_NATIVE_OBJ_EXPORT_PROFILE_REQUIRED",
        )
        profile = profile_from_mapping(config["profile"])
        _require(
            profile.format == "obj"
            and profile.required_level in {"dependency_closure", "consumer"}
            and profile.require_uv
            and profile.require_materials
            and config.get("normalize_identical_mtl", False) is False,
            "RETOPOLOGY_NATIVE_OBJ_EXPORT_PROFILE_REQUIRED",
        )
        required = {
            "bExportGarment": True,
            "bExportAvatar": False,
            "bThin": True,
            "bSingleObject": False,
            "bIncludeInnerShape": False,
            "bUseInifinteSeams": False,
            "bUnifiedUVCoordinates": False,
            "bCreateUnifiedTexture": False,
            "bExportFabric": True,
            "bSaveInZip": False,
            "bSaveColorWays": False,
            "bSaveColorWaysSingleFile": False,
        }
        _require(
            all(profile.options.get(k) is v for k, v in required.items()),
            "RETOPOLOGY_THIN_UNMERGED_GARMENT_EXPORT_REQUIRED",
        )
        if "bExportAnimation" in profile.options:
            _require(
                profile.options["bExportAnimation"] is False, "RETOPOLOGY_STATIC_EXPORT_REQUIRED"
            )
        _require(
            set(binding.get("preconditions", []))
            <= {
                "target_resolved",
                "scene_observed",
                "single_pattern_document",
                "native_retopology_target_and_topology_observed",
            },
            "RETOPOLOGY_QT_PRECONDITION_UNSUPPORTED",
        )
        _require(
            "single_pattern_document" not in binding.get("preconditions", [])
            or snapshot["patterns_count"] == 1,
            "RETOPOLOGY_INSTALLED_QT_CONTRACT_REQUIRES_SINGLE_PATTERN",
        )
        return deepcopy(contract), deepcopy(config), profile

    def _export_mesh(self, record, profile, snapshot, targets, *, scope_names=None):
        _require(type(record) is dict, "RETOPOLOGY_NATIVE_EXPORT_UNCONFIRMED")
        _require(
            record.get("complete") is True
            and record.get("status") == "completed"
            and record.get("evidence_origin") == "md_native"
            and _native_success(record.get("native_result")),
            record.get("reason_code") or "RETOPOLOGY_NATIVE_EXPORT_UNCONFIRMED",
        )
        verification = record.get("verification") or {}
        _require(
            verification.get("complete") is True
            and verification.get("levels", {}).get("dependency_closure") == "passed",
            "RETOPOLOGY_EXPORT_DEPENDENCY_CLOSURE_REQUIRED",
        )
        root = Path(record["staging_path"])
        primary = checked_path(root / profile.expected_files[0], (root,))
        records = verification.get("files", [])
        matches = [row for row in records if row.get("path") == str(primary)]
        _require(len(matches) == 1, "RETOPOLOGY_EXPORT_ARTIFACT_IDENTITY_REQUIRED")
        _require(
            sum(Path(row["path"]).suffix.lower() == ".obj" for row in records) == 1,
            "RETOPOLOGY_EXPORT_MESH_MAPPING_AMBIGUOUS",
        )
        mesh = read_obj_geometry(primary, require_uv=True)
        _require(
            all(mesh["artifact"][k] == matches[0].get(k) for k in ("sha256", "bytes", "mtime_ns")),
            "RETOPOLOGY_EXPORT_ARTIFACT_CHANGED",
        )
        # ExportRunner checked actual MTL declarations/dependency closure. Retain
        # their byte identities as well, rather than equating material-name sets.
        materials = []
        for row in records:
            if Path(row["path"]).suffix.lower() == ".mtl":
                path = checked_path(
                    Path(row["path"]),
                    (root, *(Path(p) for p in verification.get("approved_source_roots", []))),
                )
                current = file_record(path, InspectionLimits())
                _require(
                    all(current[k] == row.get(k) for k in ("sha256", "bytes", "mtime_ns")),
                    "RETOPOLOGY_EXPORT_MATERIAL_CHANGED",
                )
                materials.append(current)
        _require(bool(materials), "RETOPOLOGY_EXPORT_MATERIAL_LIBRARY_REQUIRED")
        partitions = _partition_mesh(mesh, snapshot)
        selected = {row["name"] for row in targets}
        observations = {}
        for target in snapshot["patterns"]:
            name = target["name"]
            partition = partitions[name]
            if scope_names and name in scope_names:
                # Only the observed replacement pattern label is correlated.
                # Material names and every other exported scope remain exact.
                partition = deepcopy(partition)
                for scope in partition['face_scopes']:
                    if scope['object'] == name:
                        scope['object'] = scope_names[name]
                    scope['groups'] = [
                        scope_names[name] if label == name else label for label in scope['groups']
                    ]
            if name in selected:
                try:
                    summary, regions = _surface(partition)
                except _Refusal as error:
                    error.detail = {
                        "pattern_ref": target["ref"],
                        "pattern_index": target["index"],
                        "pattern_name": name,
                        **(error.detail or {}),
                    }
                    raise
            else:
                summary, regions = (
                    {
                        "vertex_count": partition["vertex_count"],
                        "face_count": partition["face_count"],
                        "source_index_connectivity_sha256": partition["topology_sha256"],
                        "complete_export_content_sha256": partition["content_sha256"],
                        "content_hash_scope": "complete_first_use_local_v_vt_vn_faces_corners_"
                        "scopes_smoothing",
                    },
                    None,
                )
            summary.update(
                pattern_ref=target["ref"],
                pattern_index=target["index"],
                pattern_name=name,
                fabric_index=target["fabric_index"],
                selected=name in selected,
            )
            observations[name] = (summary, regions)
        summary = {
            "artifact": mesh["artifact"],
            "material_artifacts": materials,
            "vertex_count": mesh["vertex_count"],
            "face_count": mesh["face_count"],
            "pattern_partitions": [row[0] for row in observations.values()],
            "pattern_correspondence": "current_document_unique_native_names_to_exact_OBJ_object_"
            "group_scopes",
            "index_scope": "partition_local_first_use_OBJ_indices_not_persistent_native_vertex_IDs",
            "native_persistent_ids_verified": False,
        }
        return summary, observations

    def _qt_applied(self, receipt, contract, targets, count):
        value = _receipt_value(receipt)
        native_reason = value.get('reason_code') if type(value) is dict else None
        _require(
            _native_success(receipt),
            native_reason or receipt.get("reason_code") or "RETOPOLOGY_QT_ROUTE_UNCONFIRMED",
        )
        _require(
            type(value) is dict
            and value.get("applied") is True
            and value.get("apply_started") is True
            and value.get("inspect_only") is False
            and value.get("dialog_observed") is True
            and (
                value.get("document_patterns_unchanged") is True
                or value.get("finalization_requested") is True
            )
            and value.get("source") == "in_process_md_qt"
            and value.get("action") == "actionAuto_Retopology"
            and type(value.get("pattern_indices")) is list
            and all(type(index) is int for index in value["pattern_indices"])
            and value["pattern_indices"] == [target["index"] for target in targets]
            and type(value.get("pattern_names")) is list
            and value["pattern_names"] == [target["name"] for target in targets]
            and value.get("selected_only") is True
            and type(value.get("polygon_count")) is int
            and value["polygon_count"] == count
            and type(value.get("parameter_readback")) in (int, float)
            and value["parameter_readback"] == count
            and value.get("reason_code") is None
            and value.get("dialog") == contract["dialog"],
            "RETOPOLOGY_NATIVE_DIALOG_APPLY_UNCONFIRMED",
        )
        controls = value.get("controls")
        _require(type(controls) is list and bool(controls), "RETOPOLOGY_DIALOG_CONTROLS_REQUIRED")
        for name in ("polygon_count", "apply"):
            matches = [
                row
                for row in controls
                if type(row) is dict and all(row.get(k) == v for k, v in contract[name].items())
            ]
            _require(
                len(matches) == 1 and matches[0].get("widget", {}).get("enabled") is True,
                "RETOPOLOGY_DIALOG_CONTROL_IDENTITY_CHANGED",
            )
            if name == "polygon_count":
                number = matches[0].get("number") or {}
                _require(
                    type(number.get("minimum")) in (int, float)
                    and type(number.get("maximum")) in (int, float)
                    and number["minimum"] <= count <= number["maximum"],
                    "RETOPOLOGY_DIALOG_PARAMETER_RANGE_UNOBSERVED",
                )
        return value

    def _replacement_targets(self, value, before_snapshot, targets):
        """Correlate signed final catalog rows with a fresh native snapshot."""
        whole_document = (
            value.get('whole_document_finalization') is True
            and value.get('nonselected_scope') == 'not_applicable_whole_document'
            and {row['index'] for row in targets}
            == {row['index'] for row in before_snapshot['patterns']}
        )
        _require(
            value.get('finalize_action') == 'actionTopologyReplacePattern'
            and value.get('conversion_completed') is True
            and (whole_document or value.get('nonselected_metadata_unchanged') is True),
            'RETOPOLOGY_NATIVE_CONVERSION_UNCONFIRMED',
        )
        mappings = value.get('pattern_mapping')
        _require(
            type(mappings) is list and len(mappings) == len(targets),
            'RETOPOLOGY_CONVERSION_MAPPING_REQUIRED',
        )
        for mapping, target in zip(mappings, targets, strict=False):
            _require(
                type(mapping) is dict
                and type(mapping.get('before')) is dict
                and type(mapping.get('after')) is dict
                and all(
                    mapping['before'].get(key) == target.get(key)
                    for key in ('index', 'name', 'fabric_index', 'information')
                ),
                'RETOPOLOGY_CONVERSION_SOURCE_CHANGED',
            )
        indices = [mapping['after'].get('index') for mapping in mappings]
        snapshot, replacements, identity = self._snapshot(pattern_indices=indices)
        catalog = value.get('catalog_after')
        _require(
            type(catalog) is list
            and len(catalog) == len(snapshot['patterns'])
            and all(
                all(
                    native.get(key) == fresh.get(key)
                    for key in ('index', 'name', 'fabric_index', 'information')
                )
                for native, fresh in zip(catalog, snapshot['patterns'], strict=False)
            ),
            'RETOPOLOGY_CONVERSION_CATALOG_CHANGED',
        )
        for mapping, replacement in zip(mappings, replacements, strict=False):
            _require(
                all(
                    mapping['after'].get(key) == replacement.get(key)
                    for key in ('index', 'name', 'fabric_index', 'information')
                )
                and mapping['before']['fabric_index'] == replacement['fabric_index'],
                'RETOPOLOGY_CONVERSION_TARGET_CHANGED',
            )
        selected = {target['index'] for target in targets}
        untouched = [row for row in before_snapshot['patterns'] if row['index'] not in selected]
        for row in untouched:
            matches = [
                fresh
                for fresh in snapshot['patterns']
                if all(
                    fresh.get(key) == row.get(key)
                    for key in ('name', 'fabric_index', 'information')
                )
            ]
            _require(len(matches) == 1, 'RETOPOLOGY_NONSELECTED_PATTERN_CHANGED')
        return snapshot, replacements, identity

    def run(self, payload, *, cancel=lambda: False):
        report = {
            "status": "precondition_failed",
            "reason_code": None,
            "effect_state": "none",
            "native_started": False,
            "native_retopology_applied_verified": False,
            "retopology_applied_verified": False,
            "qt_applied": False,
            "native_result": None,
            "before_export": None,
            "after_export": None,
            "before": None,
            "after": None,
            "automatic_restore_attempted": False,
            "retopology_effect_state": "none",
            "retry_attempted": False,
            "production_ready": False,
            "final_mesh_strain_verified": False,
            "output_quality": None,
            "scope": "explicit_document_patterns_thin_unmerged_native_OBJ_complete_partitions_and_"
            "regions",
            "selected_only": False,
            "native_persistent_ids_verified": False,
        }
        attempted = False
        try:
            selectors = {"pattern_ref", "pattern_index", "pattern_refs", "pattern_indices"}
            _require(
                type(payload) is dict
                and "polygon_count" in payload
                and len(set(payload) & selectors) == 1
                and not set(payload) - (selectors | {"polygon_count", "timeout"}),
                "RETOPOLOGY_PAYLOAD_FIELDS_INVALID",
            )
            selector = next(iter(set(payload) & selectors))
            selection = payload[selector]
            selection = [selection] if selector in {"pattern_ref", "pattern_index"} else selection
            _require(
                type(selection) is list and 1 <= len(selection) <= 16384,
                "RETOPOLOGY_EXPLICIT_TARGET_LIST_REQUIRED",
            )
            references, indices = None, None
            count, timeout = payload["polygon_count"], payload.get("timeout", 120)
            if selector in {"pattern_ref", "pattern_refs"}:
                _require(
                    all(type(ref) is str and bool(ref) for ref in selection),
                    "RETOPOLOGY_PATTERN_REF_REQUIRED",
                )
                references = list(selection)
            else:
                _require(
                    all(type(index) is int and index >= 0 for index in selection),
                    "RETOPOLOGY_PATTERN_INDEX_INVALID",
                )
                indices = list(selection)
            _require(len(set(selection)) == len(selection), "RETOPOLOGY_DUPLICATE_TARGET_SELECTION")
            _require(
                type(count) is int and 1 <= count <= 100000, "RETOPOLOGY_POLYGON_COUNT_INVALID"
            )
            _require(
                type(timeout) in (int, float) and math.isfinite(timeout) and timeout > 0,
                "RETOPOLOGY_TIMEOUT_INVALID",
            )
            with self.session.writer():
                if cancel():
                    report["status"] = "cancelled"
                    return report
                before_snapshot, targets, identity = self._snapshot(
                    references, pattern_indices=indices
                )
                catalog = _pattern_catalog(before_snapshot)
                references = [target["ref"] for target in targets]
                indices = [target["index"] for target in targets]
                names = [target["name"] for target in targets]
                report.update(
                    pattern_indices=indices,
                    pattern_names=names,
                    pattern_refs=references,
                    pattern_index=indices[0],
                    pattern_name=names[0],
                )
                contract, export_config, profile = self._prerequisites(before_snapshot)
                from .retopology_scope import require_conversion_scope

                require_conversion_scope(
                    self.session.bridge.bindings[CAPABILITY],
                    indices,
                    before_snapshot['patterns_count'],
                )
                checkpoint = self.session.checkpoint({'purpose': 'native_retopology'})
                report['checkpoint'] = checkpoint
                _require(checkpoint.get('valid') is True, 'RETOPOLOGY_CHECKPOINT_INVALID')
                checkpoint_snapshot, checkpoint_targets, checkpoint_identity = self._snapshot(
                    references
                )
                _require(
                    identity[:3] == checkpoint_identity[:3]
                    and targets == checkpoint_targets
                    and catalog == _pattern_catalog(checkpoint_snapshot),
                    "RETOPOLOGY_SOURCE_CHANGED_DURING_CHECKPOINT",
                )
                before_snapshot, targets, identity = (
                    checkpoint_snapshot,
                    checkpoint_targets,
                    checkpoint_identity,
                )
                report["target"] = {
                    "document_id": identity[0],
                    "document_generation": identity[1],
                    "instance": identity[2],
                    "active_path": identity[3],
                    "patterns": [
                        {
                            "pattern_ref": target["ref"],
                            "pattern_index": target["index"],
                            "pattern_name": target["name"],
                            "fabric_index": target["fabric_index"],
                            "information_sha256": digest(target["information"]),
                        }
                        for target in targets
                    ],
                    "snapshot_sha256": snapshot_hash(before_snapshot),
                }
                if len(targets) == 1:
                    report["target"].update(report["target"]["patterns"][0])
                exporter = self.export_factory(self.session, self.export_profile_id)
                _require(callable(exporter), "RETOPOLOGY_EXPORT_FACTORY_REQUIRED")
                if cancel():
                    report["status"] = "cancelled"
                    return report
                report["before_export"] = exporter({"timeout": timeout}, cancel=cancel)
                if report["before_export"].get("status") == "cancelled":
                    report["status"] = "cancelled"
                    return report
                before, before_partitions = self._export_mesh(
                    report["before_export"], profile, before_snapshot, targets
                )
                report["before"] = before
                _file_observations_unchanged(before)
                current, current_targets, current_identity = self._snapshot(references)
                _require(
                    identity == current_identity
                    and snapshot_hash(current) == snapshot_hash(before_snapshot)
                    and current_targets == targets,
                    "RETOPOLOGY_SOURCE_CHANGED_DURING_EXPORT",
                )
                current_contract, current_export_config, _ = self._prerequisites(current)
                _require(
                    contract == current_contract and export_config == current_export_config,
                    "RETOPOLOGY_INSTALLED_PROFILE_CHANGED",
                )
                if cancel():
                    report["status"] = "cancelled"
                    return report
                operation = {
                    "kind": "workflow",
                    "capability_id": CAPABILITY,
                    "module": None,
                    "function": None,
                    "workflow": "qt_retopology",
                    "args": [],
                    "kwargs": {
                        "pattern_indices": indices,
                        "polygon_count": count,
                        "inspect_only": False,
                    },
                }
                # NativeSession adds its document path and the kernel re-reads this
                # exact name/fabric/information capsule on MD's main thread.
                capsules = []
                for target in current_targets:
                    capsule = self.session.target_guard(target, current).get("pattern")
                    _require(
                        capsule
                        == {
                            "index": target["index"],
                            "name": target["name"],
                            "fabric_index": target["fabric_index"],
                            "information_sha256": digest(target["information"]),
                        },
                        "RETOPOLOGY_STRICT_TARGET_GUARD_REQUIRED",
                    )
                    capsules.append(capsule)
                guard = {"patterns": capsules}
                preconditions = (
                    "target_resolved",
                    "scene_observed",
                    "native_retopology_target_and_topology_observed",
                )
                if current["patterns_count"] == 1:
                    preconditions += ("single_pattern_document",)
                attempted = True
                receipt = self.session.call(
                    operation,
                    timeout=timeout,
                    observed_preconditions=preconditions,
                    target_preconditions=guard,
                )
                report["native_result"] = receipt
                if type(receipt) is not dict:
                    report.update(
                        native_started=None,
                        effect_state="unknown",
                        retopology_effect_state="unknown",
                    )
                    raise _Refusal("RETOPOLOGY_NATIVE_RECEIPT_REQUIRED")
                report["native_started"] = receipt.get("native_started")
                report["effect_state"] = receipt.get("effect_state", "unknown")
                report["retopology_effect_state"] = report["effect_state"]
                # Preserve observed partial conversion details even when the
                # signed postcondition refuses completion. Never replay it.
                report['qt_operation'] = _receipt_value(receipt)
                qt_value = report['qt_operation']
                conversions = qt_value.get('conversions') if isinstance(qt_value, dict) else None
                report['native_dialog_messages'] = list(
                    dict.fromkeys(
                        row['message'][:4096]
                        for conversion in (conversions if isinstance(conversions, list) else [])
                        if isinstance(conversion, dict)
                        and isinstance(conversion.get('refused_dialog_controls'), list)
                        for controls in conversion['refused_dialog_controls']
                        if isinstance(controls, list)
                        for row in controls
                        if isinstance(row, dict)
                        and isinstance(row.get('message'), str)
                        and row['message'].strip()
                    )
                )[:16]
                report["qt_operation"] = self._qt_applied(receipt, contract, targets, count)
                report["qt_applied"] = True
                report["selected_only"] = True
                report["polygon_count"] = count
                if cancel():
                    report.update(
                        status="cancelled", reason_code="RETOPOLOGY_CANCELLED_AFTER_NATIVE_APPLY"
                    )
                    return report
                converted = report['qt_operation'].get('finalization_requested') is True
                if converted:
                    after_snapshot, after_targets, after_identity = self._replacement_targets(
                        report['qt_operation'], before_snapshot, targets
                    )
                    report['pattern_mapping'] = deepcopy(report['qt_operation']['pattern_mapping'])
                    report['selected_pattern_sewing_preserved'] = False
                else:
                    after_snapshot, after_targets, after_identity = self._snapshot(
                        pattern_indices=indices
                    )
                _require(
                    identity == after_identity
                    and (converted or catalog == _pattern_catalog(after_snapshot)),
                    "RETOPOLOGY_DOCUMENT_TARGET_CHANGED",
                )
                after_indices = [target['index'] for target in after_targets]
                names_after = {
                    before['name']: after['name']
                    for before, after in zip(targets, after_targets, strict=False)
                }
                _, after_config, _ = self._prerequisites(after_snapshot)
                _require(
                    after_config == export_config, "RETOPOLOGY_INSTALLED_EXPORT_PROFILE_CHANGED"
                )
                report["after_export"] = exporter({"timeout": timeout}, cancel=cancel)
                if report["after_export"].get("status") == "cancelled":
                    report.update(
                        status="cancelled", reason_code="RETOPOLOGY_CANCELLED_AFTER_NATIVE_APPLY"
                    )
                    return report
                after, after_partitions = self._export_mesh(
                    report["after_export"],
                    profile,
                    after_snapshot,
                    after_targets,
                    scope_names={after: before for before, after in names_after.items()},
                )
                report["after"] = after
                final_snapshot, final_targets, final_identity = self._snapshot(
                    pattern_indices=after_indices
                )
                _require(
                    identity == final_identity
                    and after_targets == final_targets
                    and snapshot_hash(after_snapshot) == snapshot_hash(final_snapshot),
                    "RETOPOLOGY_SOURCE_CHANGED_DURING_EXPORT",
                )
                _require(
                    before["artifact"]["path"] != after["artifact"]["path"],
                    "RETOPOLOGY_EXPORT_ARTIFACT_REUSED",
                )
                _file_observations_unchanged(before)
                _file_observations_unchanged(after)
                _require(
                    sorted(r["sha256"] for r in before["material_artifacts"])
                    == sorted(r["sha256"] for r in after["material_artifacts"]),
                    "RETOPOLOGY_MATERIAL_LIBRARY_CHANGED",
                )
                _require(
                    {names_after.get(name, name) for name in before_partitions}
                    == set(after_partitions),
                    "RETOPOLOGY_DOCUMENT_PATTERN_PARTITIONS_CHANGED",
                )
                selected = set(names)
                for name, (before_partition, before_regions) in before_partitions.items():
                    after_partition, after_regions = after_partitions[names_after.get(name, name)]
                    try:
                        if name in selected:
                            _compare_surface(
                                before_partition, after_partition, before_regions, after_regions
                            )
                        else:
                            _require(
                                before_partition["complete_export_content_sha256"]
                                == after_partition["complete_export_content_sha256"],
                                "RETOPOLOGY_NONSELECTED_PATTERN_EXPORTED_CONTENT_CHANGED",
                            )
                    except _Refusal as error:
                        error.detail = {"pattern_name": name, **(error.detail or {})}
                        raise
                report.update(
                    status="completed",
                    effect_state="applied",
                    postcondition_state="passed",
                    native_retopology_applied_verified=True,
                    retopology_applied_verified=True,
                    after_pattern_refs=[target["ref"] for target in after_targets],
                    after_pattern_ref=after_targets[0]["ref"],
                    connectivity_changed=True,
                    selected_only=True,
                    nonselected_partitions_unchanged=True,
                    current_document_correspondence_verified=True,
                    correspondence_scope="snapshot_ref_index_name_fabric_and_complete_native_OBJ_scopes",
                    all_faces_quads=True,
                    boundary_triangles_admitted=False,
                    uv_material_boundary_preserved=True,
                    polygon_count_scope="native_dialog_target_not_exact_export_face_count",
                    success_scope="native_retopology_applied",
                )
                # Retopology's native connectivity/UV/boundary postcondition is separate
                # from final profile quality and simulation rest correspondence.
                from .output_quality import evaluate_output

                output_mesh = (
                    read_obj_geometry(after["artifact"]["path"], require_uv=True)
                    if self.quality_profile
                    else {"vertices": []}
                )
                reference_mesh = (
                    read_obj_geometry(before["artifact"]["path"], require_uv=True)
                    if self.quality_profile
                    else {"vertices": []}
                )
                if self.quality_profile:
                    _require(
                        output_mesh["artifact"]["sha256"] == after["artifact"]["sha256"]
                        and reference_mesh["artifact"]["sha256"] == before["artifact"]["sha256"],
                        "RETOPOLOGY_QUALITY_ARTIFACT_CHANGED",
                    )
                for mesh in (output_mesh, reference_mesh):
                    mesh["vertices"] = [
                        [x * profile.coordinates.meters_per_unit * 1000 for x in p]
                        for p in mesh["vertices"]
                    ]
                    mesh["coordinate_space"] = "canonical_mm"
                observation = {
                    "artifact_sha256": after["artifact"]["sha256"],
                    "reference_geometry": reference_mesh,
                    "reference_receipts": [report["before_export"]["native_result"]],
                    "coordinate_space": "canonical_mm",
                }
                if self.quality_observer is not None:
                    observation.update(self.quality_observer(output_mesh, report))
                report["output_quality"] = evaluate_output(
                    output_mesh,
                    self.quality_profile,
                    observation=observation,
                    verification=report["after_export"].get("verification"),
                )
                _file_observations_unchanged(before)
                _file_observations_unchanged(after)
                report["production_ready"] = report["output_quality"]["complete"]
                report["final_mesh_strain_verified"] = report["output_quality"].get(
                    "simulation_strain_transferred", False
                )
                if self.quality_profile is not None and not report["output_quality"]["complete"]:
                    report.update(
                        status="failed",
                        reason_code="RETOPOLOGY_OUTPUT_QUALITY_UNVERIFIED"
                        if report["output_quality"]["state"] == "unverified"
                        else "RETOPOLOGY_OUTPUT_QUALITY_FAILED",
                    )
        except Exception as error:
            reason = error.reason_code if isinstance(error, (ExportError, _Refusal)) else str(error)
            report["reason_code"] = reason or "RETOPOLOGY_EXECUTION_FAILED"
            if isinstance(error, _Refusal) and error.detail is not None:
                report["refusal_detail"] = error.detail
            if attempted:
                if report["native_result"] is None:
                    report["native_started"] = None
                    report["effect_state"] = "unknown"
                    report["retopology_effect_state"] = "unknown"
                report["status"] = (
                    "unknown_outcome"
                    if report["effect_state"] in {"unknown", "partial"}
                    else "failed"
                )
                report["postcondition_state"] = "failed" if report["qt_applied"] else "unavailable"
            exports = [
                report[k] for k in ("before_export", "after_export") if type(report[k]) is dict
            ]
            if any(r.get("effect_state") in {"unknown", "partial"} for r in exports):
                report.update(status="unknown_outcome", effect_state="unknown")
        return report
