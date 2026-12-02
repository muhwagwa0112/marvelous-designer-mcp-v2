"""Runtime-pinned MovePatternPoint binding and the bounded F06 two-panel edit."""

from copy import deepcopy

from .contracts import runtime_fingerprint
from .docs_api import parse_signature
from .shared.codec import digest
from .shared.pattern_dimension import TOLERANCE, coordinate, point_geometry

CAPABILITY = "api.pattern_api.MovePatternPoint"
SIGNATURE = "MovePatternPoint(arg0: int, arg1: int, arg2: float, arg3: float) -> None"


def pattern_dimension_bindings(official, runtime, *, profile_id="final"):
    from .geometry_probe import geometry_probe_bindings

    geometry_probe_bindings(runtime, profile_id=profile_id, for_edit=True)
    rows = [
        r for r in runtime["modules"]["pattern_api"]["functions"] if r["name"] == "MovePatternPoint"
    ]
    if len(rows) != 1 or rows[0].get("signatures") != [SIGNATURE]:
        raise ValueError("DIMENSION_RUNTIME_SIGNATURE_CHANGED")
    docs = [
        r
        for r in official["modules"]["pattern_api"]["functions"]
        if r["name"] == "MovePatternPoint"
    ]
    if len(docs) != 1 or len(docs[0]["signatures"]) != 1:
        raise ValueError("DIMENSION_DOCUMENTED_SIGNATURE_REQUIRED")
    parsed = parse_signature(docs[0]["signatures"][0])
    if (
        parsed.status != "parsed"
        or tuple(p.type.name for p in parsed.parameters) != ("int", "int", "float", "float")
        or parsed.returns.name != "None"
    ):
        raise ValueError("DIMENSION_DOCUMENTED_SIGNATURE_CHANGED")
    binding = {
        "profile_id": profile_id,
        "kind": "api",
        "module": "pattern_api",
        "function": "MovePatternPoint",
        "workflow": None,
        "signature": SIGNATURE,
        "documented_signature": parsed.raw,
        "runtime_fingerprint": runtime_fingerprint(runtime),
        "effects": ["scene_read", "scene_write"],
        "return_rule": "VoidReadback",
        "paths": [],
        "preconditions": ["owned_fixture_checkpoint", "checkpoint_valid", "target_resolved"],
        "required_postconditions": ["pattern_point_absolute_moved"],
        "postcondition_adapter": "pattern_point_absolute_moved",
        "validators": [
            {"argument": "arg0", "minimum": 0, "maximum": 31},
            {"argument": "arg1", "minimum": 0, "maximum": 3},
            {"argument": "arg2", "minimum": -1e6, "maximum": 1e6},
            {"argument": "arg3", "minimum": -1e6, "maximum": 1e6},
        ],
        "argument_aliases": {p.name: f"arg{i}" for i, p in enumerate(parsed.parameters)},
        "scope": (
            "four-point straight convex outer outline; absolute pattern-space coordinates; <=20 "
            "native units per call"
        ),
    }
    binding["contract_sha256"] = digest(binding)
    return {CAPABILITY: binding}


def dimension_fixture_recipe(recipe):
    """Create undersized owned panels, preserving semantic edge IDs/seam intentions."""
    from .domain_services import parse_recipe

    parsed = parse_recipe(recipe)
    if len(parsed.patterns) != 2:
        raise ValueError("DIMENSION_TWO_PANEL_FIXTURE_REQUIRED")
    source = deepcopy(recipe)
    targets = {}
    for spec, raw in zip(parsed.patterns, source["patterns"], strict=False):
        if (
            spec.internal_shapes
            or spec.outline.unit != "mm"
            or len(spec.outline.segments) != 4
            or any(e.controls for e in spec.outline.segments)
        ):
            raise ValueError("DIMENSION_RECTANGLE_FIXTURE_REQUIRED")
        points = [(e.start.x, e.start.y) for e in spec.outline.segments]
        xs, ys = [p[0] for p in points], [p[1] for p in points]
        left, top = min(xs), min(ys)
        width, height = max(xs) - left, max(ys) - top
        if (
            abs(width - 100) > TOLERANCE
            or abs(height - 150) > TOLERANCE
            or set(points)
            != {
                (left, top),
                (left + width, top),
                (left + width, top + height),
                (left, top + height),
            }
        ):
            raise ValueError("DIMENSION_100_BY_150_RECTANGLE_REQUIRED")
        targets[spec.id] = {"width_mm": width, "height_mm": height}

        def shrink(p, *, left=left, top=top):
            return [
                coordinate(left + (p[0] - left) * 0.9),
                coordinate(top + (p[1] - top) * (140.0 / 150.0)),
            ]

        outline = raw["outline"]
        if "points" in outline:
            outline["points"] = [shrink(p) for p in outline["points"]]
        else:
            for edge in outline["segments"]:
                edge["start"], edge["end"] = shrink(edge["start"]), shrink(edge["end"])
    parse_recipe(source)
    return source, targets


def created_pattern_reference(session, item):
    """Resolve a scene ref without confusing it with a recipe's geometry ref."""
    identity = item.get('native_identity_sha256')
    if identity is None:
        # The geometry inspector retains its original validation responsibility
        # for callers already supplying a scene reference.
        return item['ref']
    snapshot = session.inspect().value
    rows = [row for row in snapshot['patterns'] if row['index'] == item['native_index']]
    if (
        snapshot['document_id'] != item.get('document_id')
        or len(rows) != 1
        or rows[0].get('resolution') != 'resolved'
        or rows[0].get('information') is None
        or digest({'name': rows[0]['name'], 'information': rows[0]['information']}) != identity
    ):
        raise ValueError('DIMENSION_CREATED_TARGET_CHANGED')
    return rows[0]['ref']


def edit_owned_dimensions(session, created, targets, checkpoint, *, cancel=lambda: False):
    """Operate only on newly created recipe indices using the existing guarded route."""
    from .fabric_checkpoint import returned
    from .geometry_inspection import inspect_pattern_geometry

    if CAPABILITY not in session.bridge.bindings:
        raise ValueError("DIMENSION_REVIEWED_BINDING_UNAVAILABLE")
    if (
        len(created) != 2
        or len({p["native_index"] for p in created}) != 2
        or {p["pattern_id"] for p in created} != set(targets)
    ):
        raise ValueError("DIMENSION_CREATED_TARGETS_INVALID")
    if any(
        p["native_index"] in {r["index"] for r in checkpoint["snapshot"]["patterns"]}
        for p in created
    ):
        raise ValueError("DIMENSION_EXISTING_PATTERN_REFUSED")
    observations, moves = [], []
    for item in created:
        observed = inspect_pattern_geometry(session, created_pattern_reference(session, item))
        if observed["unit_binding"]["unit"] != "mm":
            raise ValueError("DIMENSION_NATIVE_UNIT_UNQUALIFIED")
        geometry = point_geometry(
            observed["raw_responses"]["input_information"],
            observed["raw_responses"]["line_information"],
            item["native_index"],
            observed["geometry"]["name"],
        )
        observations.extend(observed["native_receipts"])
        xs, ys = [p[0] for p in geometry["points"]], [p[1] for p in geometry["points"]]
        target = targets[item["pattern_id"]]
        for point, (x, y) in enumerate(geometry["points"]):
            nx = min(xs) + (x - min(xs)) * target["width_mm"] / (max(xs) - min(xs))
            ny = min(ys) + (y - min(ys)) * target["height_mm"] / (max(ys) - min(ys))
            if abs(nx - x) <= TOLERANCE and abs(ny - y) <= TOLERANCE:
                continue
            if cancel():
                raise ValueError("DIMENSION_CANCEL_AT_BOUNDARY")
            operation = {
                "kind": "api",
                "capability_id": CAPABILITY,
                "module": "pattern_api",
                "function": "MovePatternPoint",
                "workflow": None,
                "args": [item["native_index"], point, nx, ny],
                "kwargs": {},
            }
            result = session.call_recipe_operation(operation, checkpoint=checkpoint, timeout=120)
            moves.append(result)
            returned(result)
            if (
                result.get("postcondition_state") != "passed"
                or result.get("effect_state") != "applied"
            ):
                raise ValueError("DIMENSION_EDIT_UNCONFIRMED_NO_REPLAY")
    return {"moves": moves, "before_geometry_receipts": observations}
