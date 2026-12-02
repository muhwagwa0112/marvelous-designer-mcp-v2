"""Observed full straight outer-edge seams on the measured MD build.

The existing seam JSON relation parser is shared with geometry/seam_json. Its
cumulative-to-local interval transformation follows SeamInventoryObserver; only
the independently measured full-edge BooleanSuccess native route is enabled.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from uuid import uuid4

from . import build_qualification as builds
from . import native_call_budget as call_budget
from . import native_pattern_binding as binding
from .codec import digest
from .native_dto import serialize
from .native_pattern_json import MAX_BYTES, validate_native_pattern_json
from .seam_cpx import decode_cpx
from .seam_relations import EVIDENCE_ID, parse_seams

CONTRACT = "straight_outer_sewing_v1"
MAX_PATTERNS = 64
MAX_SEAMS = 256
MAX_EDGES = binding.MAX_EDGES
SIGNATURES = {
    "ExportPatternJSON": {"ExportPatternJSON(arg0: str) -> bool"},
    "GetSeamlinePairGroupCount": {"GetSeamlinePairGroupCount() -> int"},
    "AddSeamlinePairGroup": {
        "AddSeamlinePairGroup(*args, **kwargs)",
        *(
            "AddSeamlinePairGroup("
            + ", ".join(f"arg{i}: {'int' if i < count else 'bool'}" for i in range(count + 2))
            + ") -> bool"
            for count in (4, 5, 6)
        ),
    },
}


def relation_signatures(executable_sha256, md_build, python_abi):
    for row, _ in builds.feature_calibrations("seam_relation_pattern_cpx"):
        if (row.executable_sha256, row.md_build, row.python_abi) == (
            executable_sha256,
            md_build,
            python_abi,
        ):
            return {
                **builds.PATTERN_SIGNATURES,
                "ExportPatternCPX": {"ExportPatternCPX(arg0: str) -> bool"},
                "GetSeamlinePairGroupCount": {"GetSeamlinePairGroupCount() -> int"},
            }
    return builds.SEAM_JSON_SIGNATURES


def inventory_backend(*, executable_sha256, md_build, python_abi, signatures, source=None):
    methods = relation_signatures(executable_sha256, md_build, python_abi)
    cpx = "ExportPatternCPX" in methods
    feature = "seam_relation_pattern_cpx" if cpx else "seam_relation_pattern_json"
    try:
        selected = builds.select_build_contract(
            feature,
            executable_sha256=executable_sha256,
            md_build=md_build,
            python_abi=python_abi,
            signatures=signatures,
            source=source,
        )
    except ValueError as error:
        raise ValueError("SEAM_RELATION_BACKEND_UNAVAILABLE:" + str(error)) from error
    expected = {
        "backend": "pattern_cpx_99_5" if cpx else "pattern_json_md149_v1",
        "schema": "straight_full_edge_cpx_99_5" if cpx else "SeamLinePairGroupList_md149_v1",
        "endpoints": True,
        "intervals": True,
        "directions": True,
    }
    if selected["calibration"] != expected or (not cpx and selected["evidence_id"] != EVIDENCE_ID):
        raise ValueError("SEAM_RELATION_BACKEND_UNSUPPORTED")
    return {
        **expected,
        "evidence_id": selected["evidence_id"],
        "build_qualification": selected["binding"],
    }


def _backend(api, pattern_contract):
    unit = pattern_contract.get("unit_binding", {}) if type(pattern_contract) is dict else {}
    # Reflection checks execute no SDK calls. The independent source selector
    # must run even when another build has acquired a valid 2D unit calibration.
    methods = relation_signatures(
        unit.get("executable_sha256"), unit.get("md_build"), unit.get("python_abi")
    )
    backend = inventory_backend(
        executable_sha256=unit.get("executable_sha256"),
        md_build=unit.get("md_build"),
        python_abi=unit.get("python_abi"),
        signatures={("pattern_api", name): docs for name, docs in methods.items()},
        source=(unit.get("build_qualification") or {}).get("source"),
    )
    binding._signatures(api, methods)
    binding._unit(pattern_contract)
    return backend


def qualify(api, pattern_contract):
    result = {
        "contract": CONTRACT,
        "available": False,
        "effect_verified": False,
        "partial_available": False,
        "partial_reason_code": "PARTIAL_SEWING_NATIVE_EFFECT_UNQUALIFIED",
        "evidence_id": EVIDENCE_ID,
        "max_patterns": MAX_PATTERNS,
        "max_seams": MAX_SEAMS,
        "max_edges": MAX_EDGES,
        "required_methods": sorted({**binding.SIGNATURES, **SIGNATURES}),
        "relation_observation": {
            "available": False,
            "endpoints": False,
            "intervals": False,
            "directions": False,
        },
    }
    try:
        backend = _backend(api, pattern_contract)
        result["relation_observation"] = {**backend, "available": True}
        unit = binding._unit(pattern_contract)
        binding._signatures(api, {"AddSeamlinePairGroup": SIGNATURES["AddSeamlinePairGroup"]})
        result["evidence_id"] = backend["evidence_id"]
        method_names = relation_signatures(
            unit["executable_sha256"], unit["md_build"], unit["python_abi"]
        )
        result["required_methods"] = sorted({*method_names, "AddSeamlinePairGroup"})
        result.update(available=True, reason_code=None, unit_binding=unit)
    except (ValueError, TypeError, AttributeError) as error:
        result["reason_code"] = str(error)
    return result


def _paths(shape):
    """Only observed straight exported spans; no UV, label-prefix or curve inference."""
    lines = shape["ShapeInfo"]["LineList"]
    if not 3 <= len(lines) <= MAX_EDGES:
        raise ValueError("SEMANTIC_SEWING_OUTLINE_EDGE_LIMIT")
    edges = []
    for line in lines:
        points = line["PointList"]
        if len(points) != 2 or any(point["PointType"] != "Straight" for point in points):
            raise ValueError("SEMANTIC_SEWING_STRAIGHT_OUTLINE_ONLY")
        edges.append(
            {
                "id": line["ID"],
                "start_mm": [points[0]["Position"][axis] for axis in ("x", "y")],
                "end_mm": [points[1]["Position"][axis] for axis in ("x", "y")],
            }
        )
    return [{"id": "outline", "closed": True, "edges": edges}]


def _interval(end, edge, path_edges):
    # Export LengthParam is cumulative on its exported shape. Keep both raw
    # ratios and traversal, then transform to the native segment orientation.
    raw = (end.start_ratio, end.end_ratio)
    if any(value is None for value in raw):
        raise ValueError("SEWING_RELATION_INTERVAL_UNOBSERVED")
    keys = list(path_edges)
    at = keys.index(end.line_id)
    lengths = [path_edges[key]["length_mm"] for key in keys]
    total = sum(lengths)
    low, high = sum(lengths[:at]) / total, sum(lengths[: at + 1]) / total
    if not high > low or not all(low - 1e-7 <= value <= high + 1e-7 for value in raw):
        raise ValueError("SEMANTIC_SEWING_EXPORTED_INTERVAL_INVALID")
    local = [(value - low) / (high - low) for value in raw]
    local = [
        0.0 if abs(value) <= 1e-6 else 1.0 if abs(value - 1) <= 1e-6 else value for value in local
    ]
    traversal = local[1] > local[0]
    if local[0] == local[1] or traversal != end.direction:
        raise ValueError("SEMANTIC_SEWING_EXPORTED_DIRECTION_INVALID")
    interval = [min(local), max(local)]
    if not edge["native_forward"]:
        interval = [1 - interval[1], 1 - interval[0]]
    return interval, list(raw), traversal


def _artifact_bytes(path):
    with path.open("rb") as stream:
        raw = stream.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("SEAM_INVENTORY_ARTIFACT_LIMIT")
    return raw


def _inventory(api, pattern_contract, source, artifact_root, *, expected_layout=None):
    backend = _backend(api, pattern_contract)
    return _pattern_json_inventory(
        api,
        pattern_contract,
        source,
        artifact_root,
        backend=backend,
        expected_layout=expected_layout,
    )


def _pattern_json_inventory(
    api, pattern_contract, source, artifact_root, *, backend, expected_layout=None
):
    before = binding._identity(source())
    catalog = binding._catalog(
        api,
        expected_count=(len(expected_layout["catalog"]) if expected_layout is not None else None),
    )
    if expected_layout is not None and catalog != expected_layout["catalog"]:
        raise ValueError("SEAM_INVENTORY_PATTERN_CHANGED")
    if not 0 < len(catalog) <= MAX_PATTERNS or len(set(catalog)) != len(catalog):
        raise ValueError("SEMANTIC_SEWING_CATALOG_UNRESOLVED_OR_LIMITED")
    count = api.GetSeamlinePairGroupCount()
    if type(count) is not int or not 0 <= count <= MAX_SEAMS:
        raise ValueError("SEAM_INVENTORY_COUNT_UNOBSERVED")
    root = Path(artifact_root)
    root.mkdir(parents=True, exist_ok=True)
    cpx = backend["backend"] == "pattern_cpx_99_5"
    path = root / (str(uuid4()) + (".cpx" if cpx else ".json"))
    if path.exists():
        raise ValueError("SEAM_INVENTORY_PATH_COLLISION")
    returned = api.ExportPatternCPX(str(path)) if cpx else api.ExportPatternJSON(str(path))
    if returned is not True:
        raise ValueError("SEAM_INVENTORY_EXPORT_UNCONFIRMED")
    raw = _artifact_bytes(path)
    if cpx:
        payload = decode_cpx(raw)
    else:
        validate_native_pattern_json(raw)
        payload = json.loads(raw.decode("utf-8-sig"))
    if payload.get("Unit") != "mm":
        raise ValueError("SEMANTIC_SEWING_EXPORT_UNIT_UNQUALIFIED")
    shapes = payload["PatternList"]
    if len(shapes) != len(catalog):
        raise ValueError("SEAM_INVENTORY_PATTERN_UNRESOLVED")
    paths = [_paths(shape) for shape in shapes]
    layout = {
        "catalog": catalog,
        "patterns": [
            {"id": shape["ID"], "name": shape.get("Name"), "paths": design}
            for shape, design in zip(shapes, paths, strict=False)
        ],
    }
    # Reject changed geometry before nested reads can exceed the tail reserved
    # from the complete pre-mutation inventory.
    if expected_layout is not None and digest(layout) != digest(expected_layout):
        raise ValueError("SEAM_INVENTORY_PATTERN_CHANGED")
    mapped = {}
    for shape, design in zip(shapes, paths, strict=False):
        name = shape.get("Name")
        if type(name) is not str or catalog.count(name) != 1:
            raise ValueError("SEAM_INVENTORY_PATTERN_UNRESOLVED")
        observed = binding.observe(
            {
                "pattern_index": catalog.index(name),
                "panel_id": shape["ID"],
                "name": name,
                "paths": design,
            },
            api,
            contract=pattern_contract,
            source=source,
            expected_catalog=catalog,
        )
        if observed["status"] != "ok":
            raise ValueError(observed.get("reason_code") or "SEAM_INVENTORY_PATTERN_UNRESOLVED")
        if shape["ID"] in mapped:
            raise ValueError("SEAM_INVENTORY_PATTERN_UNRESOLVED")
        mapped[shape["ID"]] = observed["binding"]
    seams = parse_seams(payload)
    if len(seams) != count or any(seam.pair_count != 1 for seam in seams):
        raise ValueError("SEAM_INVENTORY_COUNT_OR_MULTIPAIR_UNSUPPORTED")
    records = []
    for seam in seams:
        ends = []
        for end in (seam.first, seam.second):
            target = mapped.get(end.shape_id)
            if target is None:
                raise ValueError("SEMANTIC_SEWING_INTERNAL_RELATION_UNQUALIFIED")
            edges = target["paths"]["outline"]["edges"]
            edge = edges.get(end.line_id)
            if edge is None:
                raise ValueError("SEMANTIC_SEWING_INTERNAL_RELATION_UNQUALIFIED")
            interval, raw_interval, traversal = _interval(end, edge, edges)
            ends.append(
                {
                    "pattern_index": target["pattern_index"],
                    "child_index": None,
                    "segment_index": edge["segment_index"],
                    "forward": end.direction if edge["native_forward"] else not end.direction,
                    "normalized_arc_interval": interval,
                    "interval_availability": "observed",
                    "raw_shape_interval": raw_interval,
                    "raw_traversal_forward": traversal,
                }
            )
        records.append(
            {"id": seam.name, "first": ends[0], "second": ends[1], "turned": seam.turned}
        )
    checksum = hashlib.sha256(raw).hexdigest()
    if (
        binding._catalog(api, expected_count=len(catalog)) != catalog
        or api.GetSeamlinePairGroupCount() != count
        or binding._identity(source()) != before
        or hashlib.sha256(_artifact_bytes(path)).hexdigest() != checksum
    ):
        raise ValueError("SEAM_INVENTORY_SOURCE_CHANGED_DURING_OBSERVATION")
    inventory = {
        "source": before,
        "seams": records,
        "complete": True,
        "evidence_id": backend["evidence_id"],
        "backend": backend,
        "native_readback_layout": layout,
        "artifact": {"path": str(path), "sha256": checksum, "bytes": len(raw)},
    }
    inventory["observation_sha256"] = digest(inventory)
    return inventory


def _same_end(left, right, *, directions=True):
    return (
        all(left[key] == right[key] for key in ("pattern_index", "child_index", "segment_index"))
        and (not directions or left["forward"] == right["forward"])
        and all(
            abs(a - b) <= 1e-6
            for a, b in zip(
                left["normalized_arc_interval"], right["normalized_arc_interval"], strict=False
            )
        )
    )


def _same_pair(row, first, second, *, directions=True):
    return (
        _same_end(row["first"], first, directions=directions)
        and _same_end(row["second"], second, directions=directions)
    ) or (
        _same_end(row["first"], second, directions=directions)
        and _same_end(row["second"], first, directions=directions)
    )


def _target(raw, bindings, api, pattern_contract, source):
    if (
        type(raw) is not dict
        or set(raw) != {"pattern_id", "shape_id", "edge_id", "reverse", "normalized_arc_interval"}
        or raw["shape_id"] != "outline"
        or type(raw["reverse"]) is not bool
    ):
        raise ValueError("SEMANTIC_SEWING_TARGET_INVALID")
    interval = raw["normalized_arc_interval"]
    if (
        type(interval) is not list
        or len(interval) != 2
        or not 0 <= binding._number(interval[0]) < binding._number(interval[1]) <= 1
    ):
        raise ValueError("SEWING_INTERVAL_INVALID")
    if interval != [0.0, 1.0]:
        raise ValueError("PARTIAL_SEWING_NATIVE_EFFECT_UNQUALIFIED")
    matches = list(
        {
            digest(item): item
            for item in bindings
            if type(item) is dict and item.get("panel_id") == raw["pattern_id"]
        }.values()
    )
    if len(matches) != 1:
        raise ValueError("SEMANTIC_SEWING_BINDING_UNRESOLVED")
    previous = matches[0]
    if binding._identity(previous) != binding._identity(source()) or previous.get(
        "observation_sha256"
    ) != digest({key: value for key, value in previous.items() if key != "observation_sha256"}):
        raise ValueError("SEMANTIC_SEWING_BINDING_STALE")
    paths = previous.get("design_paths")
    observed = binding.observe(
        {
            "pattern_index": previous.get("pattern_index"),
            "panel_id": previous.get("panel_id"),
            "name": previous.get("name"),
            "paths": paths,
        },
        api,
        contract=pattern_contract,
        source=source,
    )
    if observed["status"] != "ok":
        raise ValueError(observed.get("reason_code") or "SEMANTIC_SEWING_BINDING_STALE")
    current = observed["binding"]
    if current["paths"] != previous.get("paths"):
        raise ValueError("SEMANTIC_SEWING_BINDING_STALE")
    edge = current["paths"]["outline"]["edges"].get(raw["edge_id"])
    if edge is None:
        raise ValueError("SEMANTIC_SEWING_EDGE_UNRESOLVED")
    return {
        "pattern_index": current["pattern_index"],
        "child_index": None,
        "segment_index": edge["segment_index"],
        "forward": edge["native_forward"] != raw["reverse"],
        "normalized_arc_interval": interval,
        "interval_availability": "observed",
    }, edge["length_mm"]


def inventory_calls(layout):
    count = len(layout["catalog"])
    return (
        2 * count
        + 5
        + sum(
            binding.observation_calls(count, len(row["paths"][0]["edges"]))
            for row in layout["patterns"]
        )
    )


def execute(kwargs, api, *, pattern_contract, source, artifact_root, budget=None):
    calls, mutation_entered = [], False
    counter = None
    result = {
        "status": "precondition_failed",
        "effect_state": "none",
        "changed": False,
        "postcondition_state": "unavailable",
        "success_scope": "not_confirmed",
        "native_started": False,
        "native_calls": calls,
        "cleanup": "not_attempted",
        "automatic_retry_allowed": False,
    }

    class RecordedApi:
        @property
        def _marvd_native_call_budget(self):
            return counter

        def __getattr__(self, name):
            native = getattr(api, name)

            def call(*args):
                nonlocal mutation_entered
                counter.ensure(1)
                row = {"function": name, "args": serialize(list(args)), "state": "entered"}
                calls.append(row)
                result["native_started"] = True
                if name == "AddSeamlinePairGroup":
                    mutation_entered = True
                try:
                    value = native(*args)
                    row.update(state="returned", value=serialize(value))
                    return value
                except Exception as error:
                    row.update(
                        state="raised", error_type=type(error).__name__, error=str(error)[:240]
                    )
                    raise

            call.__doc__ = getattr(native, "__doc__", None)
            return call

    try:
        kwargs, api, counter = call_budget.prepare(kwargs, api, budget=budget)
        if type(kwargs) is not dict or set(kwargs) != {"seam", "bindings"}:
            raise ValueError("SEMANTIC_SEWING_INPUT_INVALID")
        seam, bindings = kwargs["seam"], kwargs["bindings"]
        if (
            type(seam) is not dict
            or set(seam) != {"id", "first", "second", "policy"}
            or type(seam["id"]) is not str
            or not seam["id"]
            or type(bindings) is not list
            or not 1 <= len(bindings) <= 2
        ):
            raise ValueError("SEMANTIC_SEWING_INPUT_INVALID")
        policy = seam["policy"]
        if (
            type(policy) is not dict
            or set(policy) != {"intent", "max_mismatch_ratio", "duplicate_policy"}
            or policy["intent"] not in {"match", "ease", "gather"}
            or policy["duplicate_policy"] not in {"reject", "reuse_identical", "allow_parallel"}
            or not 0 <= binding._number(policy["max_mismatch_ratio"]) < 1
        ):
            raise ValueError("SEMANTIC_SEWING_POLICY_INVALID")
        contract = qualify(api, pattern_contract)
        if not contract["available"]:
            raise ValueError(contract["reason_code"])
        recorded = RecordedApi()
        fence = binding._identity(source())
        first, length_first = _target(seam["first"], bindings, recorded, pattern_contract, source)
        second, length_second = _target(
            seam["second"], bindings, recorded, pattern_contract, source
        )
        if all(
            first[key] == second[key] for key in ("pattern_index", "child_index", "segment_index")
        ):
            raise ValueError("SELF_SEWING_EDGE_REJECTED")
        mismatch = abs(length_first - length_second) / max(length_first, length_second)
        if mismatch > policy["max_mismatch_ratio"]:
            raise ValueError("SEWING_LENGTH_RATIO_EXCEEDED")
        before = _inventory(recorded, pattern_contract, source, artifact_root)
        result["before_inventory"] = before

        def address(end):
            return tuple(end[key] for key in ("pattern_index", "child_index", "segment_index"))

        for row in before["seams"]:
            old = (row["first"], row["second"])
            if tuple(map(address, old)) == (address(second), address(first)):
                old = tuple(reversed(old))
            if tuple(map(address, old)) != (address(first), address(second)):
                continue
            overlaps = all(
                min(previous["normalized_arc_interval"][1], current["normalized_arc_interval"][1])
                > max(previous["normalized_arc_interval"][0], current["normalized_arc_interval"][0])
                + 1e-6
                for previous, current in zip(old, (first, second), strict=False)
            )
            if overlaps and not _same_pair(row, first, second, directions=False):
                raise ValueError("DUPLICATE_SEAM_INTERVAL_CONFLICT")
        duplicates = [
            row for row in before["seams"] if _same_pair(row, first, second, directions=False)
        ]
        reused = None
        if duplicates:
            if policy["duplicate_policy"] == "reject":
                raise ValueError("DUPLICATE_SEAM")
            if policy["duplicate_policy"] == "allow_parallel":
                raise ValueError("PARALLEL_SEWING_NATIVE_EFFECT_UNQUALIFIED")
            if (
                len(duplicates) != 1
                or duplicates[0]["turned"]
                or not _same_pair(duplicates[0], first, second)
            ):
                raise ValueError("DUPLICATE_SEAM_DIRECTION_OR_MULTIPLICITY_CONFLICT")
            reused = duplicates[0]
        if binding._identity(source()) != fence:
            raise ValueError("SEMANTIC_SEWING_SOURCE_CHANGED")
        layout = before["native_readback_layout"]
        counter.ensure((1 if reused is None else 0) + inventory_calls(layout))
        if reused is None:
            if len(before["seams"]) >= MAX_SEAMS:
                raise ValueError("SEMANTIC_SEWING_SEAM_LIMIT_REACHED")
            returned = recorded.AddSeamlinePairGroup(
                first["pattern_index"],
                first["segment_index"],
                second["pattern_index"],
                second["segment_index"],
                first["forward"],
                second["forward"],
            )
            if returned is not True:
                raise ValueError("SEMANTIC_SEWING_NATIVE_RETURN_UNCONFIRMED")
        after = _inventory(
            recorded, pattern_contract, source, artifact_root, expected_layout=layout
        )
        result["after_inventory"] = after
        old, current = (
            {row["id"]: row for row in inventory["seams"]} for inventory in (before, after)
        )
        if any(current.get(identifier) != row for identifier, row in old.items()):
            raise ValueError("EXISTING_SEAM_CHANGED")
        added = [row for row in after["seams"] if row["id"] not in old]
        matched = reused if reused is not None else added[0] if len(added) == 1 else None
        if (
            matched is None
            or matched["turned"]
            or not _same_pair(matched, first, second)
            or (reused is not None and added)
            or binding._identity(source()) != fence
        ):
            raise ValueError("SEWING_TARGET_OR_DIRECTION_MISMATCH")
        result.update(
            status="ok",
            effect_state="none" if reused else "applied",
            changed=reused is None,
            postcondition_state="passed",
            success_scope="semantic_seam_relation_readback",
            seam_id=matched["id"],
            requested_seam_id=seam["id"],
            reused=reused is not None,
            mismatch_ratio=mismatch,
        )
    except Exception as error:
        result.update(
            status="unknown_outcome" if mutation_entered else "precondition_failed",
            effect_state="unknown" if mutation_entered else "none",
            changed=mutation_entered,
            reason_code=getattr(error, "reason_code", str(error))
            if isinstance(error, ValueError)
            else "SEMANTIC_SEWING_NATIVE_READ_FAILED",
            error=str(error)[:240],
        )
    finally:
        if counter is not None:
            result[call_budget.RESULT] = counter.to_dict()
    return result
