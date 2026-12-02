"""Stdlib-only in-place pattern edits, run once on the dispatcher's native thread.

Garments used to be rebuilt from scratch for every tweak because nothing could edit or
remove an existing pattern reliably. These workflows close that gap:

morph_patterns: move every outline point of named patterns to new positions in one
  dispatch (same point count only), in collision-free substeps, then read back.
delete_patterns: delete patterns by unique name, re-verifying each name right before
  its delete and confirming the surviving catalog afterwards.
pattern_bounds_3d: named-group 3D bounds in unqualified native coordinates from
  a temporary garment-only OBJ export. OBJ names do not prove pattern identity.

execute(name, kwargs, load_module) returns a JSON-compatible result and never retries.
"""

import json
import math
import shutil
import tempfile
from pathlib import Path

_MAX_EDITS = 64
_MAX_POINTS = 4096
_MAX_STEP_MM = 40.0
_MAX_MOVE_CALLS = 81920


def _area(points):
    origin = points[0]
    return (
        sum(
            (a[0] - origin[0]) * (b[1] - origin[1]) - (b[0] - origin[0]) * (a[1] - origin[1])
            for a, b in zip(points, points[1:] + points[:1], strict=False)
        )
        / 2
    )


def _method(module, name):
    function = getattr(module, name, None)
    if not callable(function):
        raise ValueError("Required native method unavailable: " + name)
    return function


def _label(value, label):
    if not isinstance(value, str) or not value.strip() or "\0" in value:
        raise ValueError(label + " must be a nonempty string")
    return value


def _catalog(pattern_api):
    count = _method(pattern_api, "GetPatternCount")()
    if type(count) is not int or count < 0:
        raise ValueError("GetPatternCount returned an invalid count")
    getter = _method(pattern_api, "GetPatternPieceName")
    return [getter(index) for index in range(count)]


def _unique_index(catalog, name):
    if catalog.count(name) != 1:
        raise ValueError("pattern name must match exactly one pattern: " + name)
    return catalog.index(name)


def _outline(pattern_api, index):
    """Outline vertices as reported by GetPatternInputInformation (no curve controls)."""
    raw = _method(pattern_api, "GetPatternInputInformation")(index)
    info = json.loads(raw) if isinstance(raw, str) else raw
    shapes = info["Pattern InputInformation"]
    if len(shapes) != 1:
        raise ValueError(
            "In-place morph cannot preserve internal shapes without a semantic edit plan"
        )
    source = shapes[0]
    lines = source.get("LineList", [])
    if any(row.get("Line type") not in (None, "Straight type") for row in lines):
        raise ValueError("Curved morph requires a verified control-point edit adapter")
    rows = source["PointList"]
    points = [
        (float(row["Point positionX"]), float(row["Point positionY"]))
        for row in rows
        if isinstance(row, dict) and "Point index" in row
    ]
    if len(points) < 3:
        raise ValueError("Pattern outline readback has fewer than three points")
    if not all(math.isfinite(v) for point in points for v in point):
        raise ValueError("Pattern outline readback contains nonfinite coordinates")
    return points


def _segments_cross(a, b, c, d):
    def orient(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])

    d1, d2, d3, d4 = orient(c, d, a), orient(c, d, b), orient(a, b, c), orient(a, b, d)
    if d1 * d2 < 0 and d3 * d4 < 0:
        return True

    def on(p, q, r, cross):
        return abs(cross) <= 1e-9 and (
            min(p[0], q[0]) - 1e-9 <= r[0] <= max(p[0], q[0]) + 1e-9
            and min(p[1], q[1]) - 1e-9 <= r[1] <= max(p[1], q[1]) + 1e-9
        )

    return on(c, d, a, d1) or on(c, d, b, d2) or on(a, b, c, d3) or on(a, b, d, d4)


def _self_intersects(points):
    n = len(points)
    for i in range(n):
        a, b = points[i], points[(i + 1) % n]
        for j in range(i + 1, n):
            if abs(i - j) <= 1 or (i == 0 and j == n - 1):
                continue
            if _segments_cross(a, b, points[j], points[(j + 1) % n]):
                return True
    return False


def _safe_polygon(points, orientation):
    if not all(math.isfinite(v) for point in points for v in point):
        return False
    if orientation * _area(points) <= 1e-6:
        return False
    for i, point in enumerate(points):
        if any(math.dist(point, other) <= 1e-6 for other in points[i + 1 :]):
            return False
        previous, following = points[i - 1], points[(i + 1) % len(points)]
        u = (previous[0] - point[0], previous[1] - point[1])
        v = (following[0] - point[0], following[1] - point[1])
        if abs(u[0] * v[1] - u[1] * v[0]) <= 1e-9 and u[0] * v[0] + u[1] * v[1] > 0:
            return False
    return not _self_intersects(points)


def plan_safe_point_moves(before, target, constraints=None, budget=_MAX_MOVE_CALLS):
    """Plan every actual intermediate polygon before permitting any native mutation.

    Increasing subdivision only makes moves smaller. It never relaxes max_step or the
    total call budget. Greedy safe ordering is conservative: inability to find a path
    rejects the edit rather than claiming that a geometrically valid target is safe.
    """
    constraints = constraints or {}
    max_step = constraints.get("max_step_mm", _MAX_STEP_MM)
    if type(budget) is not int or budget <= 0 or not math.isfinite(max_step) or max_step <= 0:
        raise ValueError("Invalid point move budget or max step")
    if len(before) != len(target) or len(before) < 3:
        raise ValueError("Point move topology differs")
    orientation = 1 if _area(before) > 0 else -1
    if not _safe_polygon(before, orientation) or not _safe_polygon(target, orientation):
        raise ValueError("Morph outline is degenerate, reversed or self-intersecting")
    largest = max(math.dist(a, b) for a, b in zip(before, target, strict=True))
    subdivisions = max(1, math.ceil(largest / max_step))
    moving = sum(math.dist(a, b) > 1e-9 for a, b in zip(before, target, strict=True))
    if not moving:
        return [], subdivisions
    while subdivisions * moving <= budget:
        current, moves, blocked = list(before), [], False
        for k in range(1, subdivisions + 1):
            frame = [
                (a[0] + (b[0] - a[0]) * k / subdivisions, a[1] + (b[1] - a[1]) * k / subdivisions)
                for a, b in zip(before, target, strict=True)
            ]
            pending = [i for i in range(len(current)) if math.dist(current[i], frame[i]) > 1e-9]
            while pending:
                for index in pending:
                    candidate = list(current)
                    candidate[index] = frame[index]
                    if _safe_polygon(candidate, orientation):
                        current = candidate
                        moves.append((index, frame[index]))
                        pending.remove(index)
                        break
                else:
                    blocked = True
                    break
            if blocked:
                break
        if not blocked:
            return moves, subdivisions
        subdivisions *= 2
    raise ValueError("No safe sequential morph within the native call budget")


def _morph_patterns(kwargs, load_module, result):
    edits = kwargs.get("edits")
    if not isinstance(edits, list) or not 1 <= len(edits) <= _MAX_EDITS:
        raise ValueError(f"edits must contain 1 to {_MAX_EDITS} pattern edits")
    tolerance = kwargs.get("tolerance", 0.05)
    if type(tolerance) not in (int, float) or not 0 < tolerance <= 5:
        raise ValueError("tolerance must be between 0 and 5 mm")
    pattern_api = load_module("pattern_api")
    move = _method(pattern_api, "MovePatternPoint")
    catalog = _catalog(pattern_api)
    plans = []
    seen = set()
    for edit in edits:
        if not isinstance(edit, dict) or set(edit) != {"pattern_name", "points"}:
            raise ValueError("Each edit requires exactly pattern_name and points")
        name = _label(edit["pattern_name"], "pattern_name")
        if name in seen:
            raise ValueError("A pattern may appear only once per morph: " + name)
        seen.add(name)
        index = _unique_index(catalog, name)
        seams = _method(pattern_api, "GetSeamlinePairGroupListInPattern")(index)
        if not isinstance(seams, (list, tuple)):
            raise ValueError(f"{name}: seam membership is unobserved")
        if seams:
            raise ValueError(f"{name}: sewn morph requires a semantic seam constraint edit plan")
        current = _outline(pattern_api, index)
        goal = edit["points"]
        if not isinstance(goal, list) or len(goal) != len(current) or len(goal) > _MAX_POINTS:
            raise ValueError(
                f"{name}: points must list all {len(current)} outline points in native order; "
                "topology changes need a rebuild"
            )
        target = []
        for point in goal:
            if (
                not isinstance(point, (list, tuple))
                or len(point) != 2
                or not all(type(v) in (int, float) and math.isfinite(v) for v in point)
            ):
                raise ValueError(f"{name}: each point must be [x, y] finite millimetres")
            target.append((float(point[0]), float(point[1])))
        largest = max(math.dist(a, b) for a, b in zip(current, target, strict=True))
        moves, substeps = plan_safe_point_moves(current, target)
        plans.append(
            {
                "name": name,
                "index": index,
                "current": current,
                "target": target,
                "moves": moves,
                "substeps": substeps,
                "largest": largest,
            }
        )
    result["edits"] = []
    for plan in plans:
        report = {
            "pattern_name": plan["name"],
            "pattern_index": plan["index"],
            "substeps": plan["substeps"],
            "max_displacement_mm": round(plan["largest"], 4),
            "moved_points": sum(
                1
                for a, b in zip(plan["current"], plan["target"], strict=True)
                if math.dist(a, b) > 1e-6
            ),
        }
        result["edits"].append(report)
        expected = list(plan["current"])
        for point_index, new in plan["moves"]:
            if _catalog(pattern_api) != catalog:
                raise ValueError("The pattern catalog changed before a point move")
            observed = _outline(pattern_api, plan["index"])
            if len(observed) != len(expected) or any(
                math.dist(a, b) > tolerance for a, b in zip(observed, expected, strict=True)
            ):
                raise ValueError("Morph readback changed; remaining point moves discarded")
            result.update(
                native_started=True, effect_state="unknown", mutation_state="possible", changed=True
            )
            move(plan["index"], point_index, new[0], new[1])
            expected[point_index] = new
            observed = _outline(pattern_api, plan["index"])
            if len(observed) != len(expected) or any(
                math.dist(a, b) > tolerance for a, b in zip(observed, expected, strict=True)
            ):
                raise ValueError("Morph readback mismatch; remaining point moves discarded")
        observed = _outline(pattern_api, plan["index"])
        error = max(math.dist(a, b) for a, b in zip(observed, plan["target"], strict=True))
        report["readback_max_error_mm"] = round(error, 6)
        report["verified"] = error <= tolerance
    if _catalog(pattern_api) != catalog:
        result.update(
            status="unknown_outcome",
            reason_code="PATTERN_CATALOG_CHANGED",
            error="The pattern catalog changed during the morph",
        )
        return
    verified = all(edit["verified"] for edit in result["edits"])
    result.update(
        status="ok" if verified else "unknown_outcome",
        effect_state="applied" if verified else "unknown",
        mutation_state="observed",
        evidence="outline_point_readback",
    )
    if not verified:
        result.update(
            reason_code="MORPH_READBACK_MISMATCH",
            error="Outline readback differs from the requested points",
        )


def _delete_patterns(kwargs, load_module, result):
    names = kwargs.get("names")
    if not isinstance(names, list) or not 1 <= len(names) <= 512:
        raise ValueError("names must list 1 to 512 pattern names")
    names = [_label(name, "pattern name") for name in names]
    if len(set(names)) != len(names):
        raise ValueError("names must be unique")
    pattern_api = load_module("pattern_api")
    delete = _method(pattern_api, "DeletePatternPiece")
    getter = _method(pattern_api, "GetPatternPieceName")
    before = _catalog(pattern_api)
    targets = sorted(((_unique_index(before, name), name) for name in names), reverse=True)
    expected = [name for name in before if name not in set(names)]
    result.update(count_before=len(before), deleted=[])
    # Highest index first, so earlier targets keep their indices.
    for index, name in targets:
        if getter(index) != name:
            raise ValueError(f"pattern identity changed before delete: {name}")
        result.update(
            native_started=True, effect_state="unknown", mutation_state="possible", changed=True
        )
        delete(index)
        result["deleted"].append(name)
    after = _catalog(pattern_api)
    result.update(count_after=len(after), mutation_state="observed")
    if after == expected:
        result.update(status="ok", effect_state="applied", evidence="catalog_readback")
    else:
        result.update(
            status="unknown_outcome",
            reason_code="DELETE_READBACK_MISMATCH",
            error="The surviving pattern catalog differs from the expected catalog",
            missing=[name for name in expected if name not in after],
            unexpected=[name for name in after if name not in expected],
        )


def _obj_bounds(path):
    vertices = []
    groups = {}
    current = None
    with open(path, encoding="utf-8", errors="replace") as handle:
        for line in handle:
            if line.startswith("v "):
                parts = line.split()
                if len(parts) != 4 or len(vertices) >= 250000:
                    raise ValueError("OBJ vertex shape or observation limit exceeded")
                point = tuple(float(value) for value in parts[1:])
                if not all(math.isfinite(value) for value in point):
                    raise ValueError("OBJ vertex coordinates must be finite")
                vertices.append(point)
            elif line.startswith(("g ", "o ")):
                current = line[2:].strip()
                groups.setdefault(current, set())
            elif line.startswith("f ") and current is not None:
                for token in line.split()[1:]:
                    index = int(token.split("/")[0])
                    resolved = index - 1 if index > 0 else len(vertices) + index
                    if index == 0 or not 0 <= resolved < len(vertices):
                        raise ValueError("OBJ face vertex index out of range")
                    groups[current].add(resolved)
    bounds = {}
    for name, indices in groups.items():
        if not indices:
            continue
        points = [vertices[i] for i in indices]
        low = [min(p[axis] for p in points) for axis in range(3)]
        high = [max(p[axis] for p in points) for axis in range(3)]
        bounds[name] = {"min": low, "max": high}
    if not bounds:
        raise ValueError("OBJ export has no named face groups")
    return bounds


def _pattern_bounds_3d(kwargs, load_module, result):
    prefix = kwargs.get("name_prefix", "")
    if not isinstance(prefix, str):
        raise ValueError("name_prefix must be a string")
    export_api = load_module("export_api")
    option = load_module("ApiTypes").ImportExportOption()
    required = {"bExportGarment": True, "bExportAvatar": False, "scale": 1.0}
    optional = {"bSingleObject": False, "bThin": True, "axisX": 0, "axisY": 1, "axisZ": 2}
    applied_options = {}
    for field, value in {**required, **optional}.items():
        if field in dir(option):
            setattr(option, field, value)
            applied_options[field] = getattr(option, field)
        elif field in required:
            raise ValueError("ImportExportOption field unavailable: " + field)
    folder = Path(tempfile.mkdtemp(prefix="marvd-bounds-"))
    try:
        path = folder / "garment.obj"
        export = getattr(export_api, "ExportOBJW", None) or _method(export_api, "ExportOBJ")
        result["native_started"] = True
        export(str(path), option)
        if not path.is_file():
            raise ValueError("Garment OBJ export produced no file")
        bounds = _obj_bounds(path)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    result.update(
        status="ok",
        units=None,
        axes=None,
        coordinate_provenance={
            "availability": "unqualified",
            "reason_code": "NATIVE_3D_UNITS_AND_BASIS_UNQUALIFIED",
            "applied_export_options": applied_options,
        },
        group_identity="exported_obj_name_not_native_pattern_binding",
        patterns={name: value for name, value in sorted(bounds.items()) if name.startswith(prefix)},
        evidence="temporary_obj_export",
        effect_state="none",
    )


_ALLOWED = {
    "morph_patterns": {"edits", "tolerance"},
    "delete_patterns": {"names"},
    "pattern_bounds_3d": {"name_prefix"},
}


def execute(name, kwargs, load_module):
    result = {
        "operation": name,
        "status": "precondition_failed",
        "changed": False,
        "effect_state": "none",
        "native_started": False,
        "mutation_state": "not_attempted",
        "retry_safe": False,
    }
    try:
        if not isinstance(kwargs, dict):
            raise ValueError("workflow kwargs must be an object")
        if name not in _ALLOWED:
            raise ValueError("Unknown authoring edit: " + str(name))
        unknown = set(kwargs) - _ALLOWED[name]
        if unknown:
            raise ValueError("Unknown workflow arguments: " + ", ".join(sorted(map(str, unknown))))
        {
            "morph_patterns": _morph_patterns,
            "delete_patterns": _delete_patterns,
            "pattern_bounds_3d": _pattern_bounds_3d,
        }[name](kwargs, load_module, result)
    except Exception as error:
        mutated = result["native_started"] and name != "pattern_bounds_3d"
        result["status"] = "unknown_outcome" if mutated else "precondition_failed"
        result["reason_code"] = (
            "NATIVE_EFFECT_UNKNOWN" if mutated else "AUTHORING_PRECONDITION_FAILED"
        )
        result["error"] = str(error)
        result["error_type"] = type(error).__name__
        result["retry_safe"] = not mutated
    result["success_scope"] = (
        result.get("evidence", "not_confirmed") if result["status"] == "ok" else "not_confirmed"
    )
    return result
