"""Concrete generated-project semantic and measurement source.

This is a generated-document verifier, not an
OwnedProjectStateSource or authorization to alter an existing user document.
"""

from __future__ import annotations

import json
from collections import Counter
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import asdict
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from marvd_mcp.artifacts.paths import InspectionLimits, checked_path, file_record
from marvd_mcp.generated_candidates import EvidenceRejected
from marvd_mcp.generated_finalizer_source import GeneratedFinalizerObservationSource
from marvd_mcp.scene.snapshots import ObservedSnapshot
from marvd_mcp.shared.codec import NativeCodec, canonical_bytes, digest, loads
from marvd_mcp.workflows.export import _json_value

SOURCE_ID = "generated_native_semantics_v1"
BASELINE_CONTRACT = "generated_feature_baseline_v1"
MAX_PANELS = 32
MAX_MATCHINGS = 4096
MAX_NATIVE_CALLS = 1024


def _require(value, reason):
    if not value:
        raise EvidenceRejected(reason)


def feature_requirements(plan):
    """Shared lowering for phase producers; includes measurement-adjusted geometry."""
    spec = plan.spec.model_dump(mode="json")
    patterns = [_json_value(asdict(p)) for p in plan.recipe.patterns]
    return {
        "patterns": patterns,
        "seams": [_json_value(asdict(s)) for s in plan.recipe.seams],
        "materials": spec["materials"],
        "arrangement": spec["arrangement"],
        "grain": [
            {"panel_id": p["id"], "grainline": p["grainline"]}
            for p in spec["panels"]
            if p.get("grainline") is not None
        ],
        "notches": [
            {"panel_id": p["id"], "notches": p["notches"]}
            for p in spec["panels"]
            if p.get("notches")
        ],
        "folds": spec["folds"],
    }


def operation(module, function, args=(), *, capability=None):
    return {
        "kind": "api",
        "capability_id": capability or f"api.{module}.{function}",
        "module": module,
        "function": function,
        "workflow": None,
        "args": list(args),
        "kwargs": {},
    }


def _value(receipt):
    _require(
        receipt.get("transport_state") == "responded"
        and receipt.get("api_outcome") == "success"
        and receipt.get("native_started") is True
        and receipt.get("effect_state") in {"none", "applied"}
        and receipt.get("postcondition_state") in {"passed", "not_applicable"}
        and receipt.get("request_id"),
        "GENERATED_OBSERVATION_UNSETTLED_OBSERVE_ONLY",
    )
    value = NativeCodec().decode(receipt["result"])
    return value["native_return"] if type(value) is dict and "native_return" in value else value


class _ParentReads:
    """Borrow a real session, actual writer and existing NativeGarmentStages.

    NativeSession.inspect/read run through this port, so their implicit calls
    enter the same native parent budget/journal. The port grants no ownership.
    """

    def __init__(self, session, stages, prefix, *, export_id=None):
        from marvd_mcp.native_garment_stages import NativeGarmentStages
        from marvd_mcp.native_runtime import NativeSession

        _require(
            type(session) is NativeSession
            and type(stages) is NativeGarmentStages
            and stages.session is session
            and stages.budget is session.current_native_budget,
            "GENERATED_OBSERVER_REAL_PARENT_REQUIRED",
        )
        active = session.bridge._owner.get()
        _require(
            active is not None and active[0] == session.instance,
            "GENERATED_OBSERVER_EXISTING_WRITER_REQUIRED",
        )
        object.__setattr__(self, "original", session)
        object.__setattr__(self, "stages", stages)
        object.__setattr__(self, "prefix", tuple(prefix))
        object.__setattr__(self, "lease", active[1])
        object.__setattr__(self, "export_id", export_id)
        object.__setattr__(self, "records", [])
        object.__setattr__(self, "snapshots", [])

    def __getattr__(self, name):
        return getattr(self.original, name)

    def __setattr__(self, name, value):
        setattr(self.original, name, value)

    def _active(self):
        self.stages._require_parent()
        _require(
            self.original.bridge._owner.get() == (self.original.instance, self.lease),
            "GENERATED_OBSERVER_WRITER_CHANGED",
        )

    def call(self, op, **options):
        self._active()
        _require(len(self.records) < MAX_NATIVE_CALLS, "GENERATED_OBSERVER_CALL_LIMIT")
        binding = self.original.binding(op)
        required = set(binding.get("preconditions", ()))
        proven = set(options.get("observed_preconditions", ()))
        snapshot = self.snapshots[-1]["value"] if self.snapshots else None
        if snapshot is not None:
            _require(
                snapshot["document_id"] == self.original.document_id
                and snapshot["instance"] == self.original.instance.to_dict(),
                "GENERATED_OBSERVER_PRECONDITION_DOCUMENT_CHANGED",
            )
            proven.add("scene_observed")
            module, function, args = op.get("module"), op.get("function"), op.get("args", [])
            pattern_reads = {
                "GetPatternPieceName",
                "GetPatternInputInformation",
                "GetPatternLayer",
                "GetPatternPieceGrainDirection",
                "GetArrangementOfPattern",
                "GetLineLength",
            }
            pattern_target = (module == "pattern_api" and function in pattern_reads) or (
                module == "fabric_api" and function == "GetFabricIndexForPattern"
            )
            if pattern_target and args and type(args[0]) is int:
                rows = [
                    row
                    for row in snapshot["patterns"]
                    if row.get("index") == args[0] and row.get("resolution") == "resolved"
                ]
                _require(len(rows) == 1, "GENERATED_OBSERVER_PATTERN_TARGET_UNRESOLVED")
                proven.add("target_resolved")
                if "target_preconditions" not in options:
                    options["target_preconditions"] = self.original.target_guard(rows[0], snapshot)
            elif module == "fabric_api" and function in {"GetFabricNameW", "GetFabricInfo"}:
                rows = [row for row in snapshot["fabrics"] if args and row.get("index") == args[0]]
                _require(len(rows) == 1, "GENERATED_OBSERVER_FABRIC_TARGET_UNRESOLVED")
                proven.add("target_resolved")
                if "target_preconditions" not in options:
                    options["target_preconditions"] = self.original.target_guard(
                        {}, snapshot, fabric=rows[0]
                    )
            elif module == "utility_api" and function == "GetAvatarProperties":
                counts = [
                    row
                    for row in self.records
                    if row["operation"].get("function") == "GetAvatarCount"
                ]
                names = [
                    row
                    for row in self.records
                    if row["operation"].get("function") == "GetAvatarNameList"
                ]
                _require(counts and names, "GENERATED_OBSERVER_AVATAR_CATALOGUE_REQUIRED")
                count, catalog = (
                    _value(counts[-1]["native_result"]),
                    _value(names[-1]["native_result"]),
                )
                _require(
                    type(count) is int
                    and type(catalog) is list
                    and len(catalog) == count
                    and args
                    and type(args[0]) is int
                    and 0 <= args[0] < count,
                    "GENERATED_OBSERVER_AVATAR_TARGET_UNRESOLVED",
                )
                proven.add("target_resolved")
        if (op.get("module"), op.get("function")) in {
            ("pattern_api", "ExportPatternJSON"),
            ("export_api", "ExportOBJW"),
        }:
            path = checked_path(
                Path(op["args"][0]), tuple(self.original.bridge.output_roots), must_exist=False
            )
            _require(
                path.parent.is_dir() and not path.exists(),
                "GENERATED_OBSERVER_FRESH_OUTPUT_REQUIRED",
            )
            proven.add("fresh_output_approved")
        # Unknown conditions are not copied from a binding. Existing callers
        # may supply independently observed export-option conditions above.
        _require(
            required <= proven,
            "GENERATED_OBSERVER_PRECONDITION_SOURCE_REQUIRED:"
            + ",".join(sorted(required - proven)),
        )
        options["observed_preconditions"] = tuple(sorted(proven))
        key = (*self.prefix, len(self.records))
        receipt = self.stages.call(key, op, **options)
        self.records.append(
            {"stage_key": list(key), "operation": deepcopy(op), "native_result": deepcopy(receipt)}
        )
        _value(receipt)
        return receipt

    def read(self, workflow, kwargs=None):
        from marvd_mcp.native_runtime import NativeSession

        return NativeSession.read(self, workflow, kwargs)

    def inspect(self):
        from marvd_mcp.native_runtime import NativeSession

        start = len(self.records)
        observed = NativeSession.inspect(self)
        self.snapshots.append(
            {"start": start, "end": len(self.records), "value": deepcopy(observed.value)}
        )
        return observed

    @contextmanager
    def writer(self):
        self._active()
        yield self.lease
        self._active()

    def new_id(self):
        _require(self.export_id is not None, "GENERATED_OBSERVER_FROZEN_EXPORT_ID_REQUIRED")
        return self.export_id


def _read_graph(port, json_path, *, expected_count):
    """Real getters plus the host's complete pattern JSON; no full-scene claim."""
    # Public MD2026.1 documents this exporter as deprecated/False. Only the
    # already installed exact executable/build/ABI/signature trial can select
    # the historical JSON source; generic current getters cannot infer seams.
    from marvd_mcp.geometry.seam_inventory import SeamInventoryObserver

    SeamInventoryObserver()._backend(port)
    snapshot = port.inspect().value
    panels, fabrics = snapshot["patterns"], snapshot["fabrics"]
    _require(
        len(panels) == expected_count <= MAX_PANELS
        and {p["index"] for p in panels} == set(range(expected_count)),
        "GENERATED_REOPEN_PATTERN_INVENTORY_CHANGED",
    )

    def read(m, f, a=(), **k):
        return _value(port.call(operation(m, f, a, **k), timeout=60))

    values = []
    for row in panels:
        i = row["index"]
        name = read("pattern_api", "GetPatternPieceName", [i])
        raw = read("pattern_api", "GetPatternInputInformation", [i])
        values.append(
            {
                "index": i,
                "name": name,
                "information": raw,
                "fabric_index": read("fabric_api", "GetFabricIndexForPattern", [i]),
                "layer": read("pattern_api", "GetPatternLayer", [i]),
                "grain": read("pattern_api", "GetPatternPieceGrainDirection", [i]),
                "arrangement": read("pattern_api", "GetArrangementOfPattern", [i]),
            }
        )
        _require(
            name == row["name"] and raw == row["information"],
            "GENERATED_PATTERN_CHANGED_DURING_OBSERVATION",
        )
    materials = [
        {
            "index": f["index"],
            "name": read("fabric_api", "GetFabricNameW", [f["index"]]),
            "information": read("fabric_api", "GetFabricInfo", [f["index"]]),
        }
        for f in fabrics
    ]
    _require(
        read("fabric_api", "GetFabricCount", [False]) == len(materials),
        "GENERATED_FABRIC_INVENTORY_CHANGED",
    )
    seam_count = read("pattern_api", "GetSeamlinePairGroupCount")
    avatar_count = read("export_api", "GetAvatarCount")
    avatar_names = read("export_api", "GetAvatarNameList")
    _require(
        type(avatar_count) is int
        and 0 <= avatar_count <= 8
        and type(avatar_names) is list
        and len(avatar_names) == avatar_count,
        "GENERATED_AVATAR_INVENTORY_CHANGED",
    )
    avatars = [
        {
            "index": i,
            "name": avatar_names[i],
            "properties": read("utility_api", "GetAvatarProperties", [i]),
        }
        for i in range(avatar_count)
    ]
    path = checked_path(Path(json_path), tuple(port.bridge.output_roots), must_exist=False)
    path.parent.mkdir(parents=True, exist_ok=True)
    _require(not path.exists(), "GENERATED_PATTERN_JSON_PATH_ALREADY_USED_OBSERVE_ONLY")
    receipt = port.call(operation("pattern_api", "ExportPatternJSON", [str(path)]), timeout=120)
    _require(_value(receipt) is True, "GENERATED_PATTERN_JSON_EXPORT_REJECTED")
    record = file_record(path, InspectionLimits())
    payload = json.loads(path.read_bytes())
    from marvd_mcp.geometry.seam_json import parse_seams, parse_shapes

    shapes, seams = parse_shapes(payload), parse_seams(payload)
    _require(
        payload.get("Unit") == "mm"
        and len(shapes) == expected_count
        and type(seam_count) is int
        and seam_count == len(seams),
        "GENERATED_PATTERN_JSON_COUNT_OR_UNIT_CHANGED",
    )
    current = port.inspect().value
    _require(
        _catalog_projection(current) == _catalog_projection(snapshot),
        "GENERATED_SCENE_CHANGED_DURING_OBSERVATION",
    )
    return {
        "catalogue": deepcopy(current),
        "panels": values,
        "materials": materials,
        "avatars": avatars,
        "pattern_json": payload,
        "pattern_json_artifact": record,
        "pattern_json_request_id": receipt["request_id"],
    }


def _catalog_projection(value):
    return {
        k: deepcopy(value[k])
        for k in (
            "document_id",
            "instance",
            "runtime_fingerprint",
            "topology_epoch",
            "patterns",
            "fabrics",
            "document_observation",
        )
    }


def _raw_shape(value):
    """Only documented native ordinal/name metadata is removed, not unknown fields."""
    if isinstance(value, str):
        value = json.loads(value)
    result = deepcopy(value)
    if type(result) is dict:
        for key in ("PatternIndex", "PatternName", "patternIndex", "patternName"):
            result.pop(key, None)
    return result


def _panel_key(row, fabrics):
    from marvd_mcp.shared.fabric_readback import material_properties

    material = fabrics[row["fabric_index"]]
    return {
        "name": row["name"],
        "information": _raw_shape(row["information"]),
        "fabric": {
            "name": material["name"],
            "properties": material_properties(material["information"]),
        },
        "layer": row["layer"],
        "grain": row["grain"],
        "arrangement": row["arrangement"],
    }


def _perfect_matchings(candidates, *, limit=MAX_MATCHINGS):
    """Bounded complete enumeration; exhausting the bound never selects a prefix."""
    order = sorted(candidates, key=lambda key: (len(candidates[key]), key))
    found, work = [], 0

    def visit(position, selected, used):
        nonlocal work
        work += 1
        _require(work <= limit, "GENERATED_AMBIGUOUS_MAPPING_BUDGET_EXHAUSTED")
        if position == len(order):
            found.append(dict(selected))
            return
        key = order[position]
        for value in sorted(candidates[key]):
            if value not in used:
                selected[key] = value
                visit(position + 1, selected, used | {value})
                del selected[key]

    visit(0, {}, set())
    _require(found, "GENERATED_SEMANTIC_MAPPING_NOT_FOUND")
    return found


def _canonical_pattern_json(payload):
    """Retain every serialized field; rewrite only parsed shape/line identities.

    This conservative comparison intentionally refuses undocumented identifier
    drift. It never ignores an unknown fold/notch/material field to get a pass.
    Export order and opaque IDs alone do not establish panel semantics.
    """
    from marvd_mcp.geometry.seam_json import parse_shapes

    shapes = parse_shapes(payload)
    candidates = {}
    for shape in shapes:
        geometry = {
            "name": shape.name,
            "base": [
                [list(p) if isinstance(p, tuple) else [p.x, p.y] for p in line.points]
                for line in shape.base_lines
            ],
            "types": [list(line.point_types) for line in shape.base_lines],
            "internal": [
                [[p.x, p.y] for p in line.points]
                for group in shape.internal_lines
                for line in group
            ],
        }
        key = digest(geometry)
        candidates.setdefault(key, []).append(shape)
    # Keep distinct vertices even for coincident identical panels. Collapsing
    # them to one shape class would lose sewing topology (two edges to the same
    # panel versus edges to two identical panels). Enumerate the finite graph
    # isomorphisms instead, and refuse an exhausted search.
    from itertools import permutations

    groups = sorted(candidates.items())
    assignments, work = [], 0

    def assign(position, identifiers):
        nonlocal work
        work += 1
        _require(work <= MAX_MATCHINGS, "GENERATED_JSON_GRAPH_MAPPING_BUDGET_EXHAUSTED")
        if position == len(groups):
            assignments.append(identifiers)
            return
        key, group = groups[position]
        for ordered in permutations(group):
            mapping = dict(identifiers)
            for slot, shape in enumerate(ordered):
                symbol = f"shape:{key}:{slot}"
                mapping[shape.identifier] = symbol
                for line in shape.base_lines:
                    mapping[line.identifier] = symbol + ":base:" + str(line.index)
                for child, lines in enumerate(shape.internal_lines):
                    for line in lines:
                        mapping[line.identifier] = f"{symbol}:inner:{child}:{line.index}"
            assign(position + 1, mapping)

    assign(0, {})

    def rewrite(value, identifiers):
        if type(value) is str:
            return identifiers.get(value, value)
        if type(value) is list:
            return [rewrite(v, identifiers) for v in value]
        if type(value) is dict:
            return {k: rewrite(v, identifiers) for k, v in value.items()}
        return value

    outputs = []
    for identifiers in assignments:
        output = rewrite(payload, identifiers)
        for key in ("PatternList", "SeamLinePairGroupList"):
            if key in output:
                output[key] = sorted(output[key], key=canonical_bytes)
        outputs.append(canonical_bytes(output))
    return min(outputs)


def _feature_rows(plan, record):
    required, rows = feature_requirements(plan), record.get("generated_feature_receipts")
    _require(
        type(rows) is dict and set(rows) == set(required),
        "GENERATED_FEATURE_EXECUTION_COVERAGE_REQUIRED",
    )
    for feature, requirement in required.items():
        row = rows[feature]
        _require(
            row["requirements_sha256"] == digest(requirement)
            and row["state"] == ("verified" if requirement else "not_requested")
            and (not requirement or (row["source_request_ids"] and row["observed_projection"])),
            "GENERATED_FEATURE_EXECUTION_UNVERIFIED:" + feature,
        )
    return deepcopy(rows)


def capture_generated_feature_baseline(context, plan, *, measurement):
    """Called by the generating parent immediately before its actual ZPRJ save."""
    from marvd_mcp.garment_observation import GarmentMeasurementObserver
    from marvd_mcp.installed_measurement_provider import _export_joint

    context.require(context.session)
    _require(
        type(measurement) is GarmentMeasurementObserver and measurement.session is context.session,
        "GENERATED_BASELINE_REAL_MEASUREMENT_REQUIRED",
    )
    selection = deepcopy(measurement._journey_state["selection"])
    _require(
        selection is not None and set(context.indices) == {p.id for p in plan.recipe.patterns},
        "GENERATED_BASELINE_TARGET_BINDINGS_REQUIRED",
    )
    root = Path(measurement.configs["joint"]["output_root"])
    path = root / "generated-baselines" / context.stages.job_id / "patterns.json"
    port = _ParentReads(
        context.session, context.stages, ("generated_baseline", context.stages.job_id)
    )
    graph = _read_graph(port, path, expected_count=len(plan.recipe.patterns))
    _record_pattern_and_seam_proof(context, plan, port, graph)
    for feature, requirement in feature_requirements(plan).items():
        if not requirement:
            context.record.setdefault("generated_feature_receipts", {}).setdefault(
                feature,
                {
                    "requirements_sha256": digest(requirement),
                    "source_request_ids": [],
                    "observed_projection": [],
                    "state": "not_requested",
                },
            )
    rows = _feature_rows(plan, context.record)
    sample = _export_joint(
        measurement, context, ("generated_baseline", context.stages.job_id, "joint")
    )
    # Feature/native request integrity is checked now, while the actual parent
    # still exists, and again through its signed source receipt after sealing.
    ids = {request for row in rows.values() for request in row["source_request_ids"]}
    _authenticate_request_ids(context.session, ids, job_id=context.stages.job_id)
    value = {
        "contract": BASELINE_CONTRACT,
        "plan_id": plan.plan_id,
        "plan_sha256": plan.plan_sha256,
        "spec_sha256": digest(plan.spec.model_dump(mode="json")),
        "requirements": feature_requirements(plan),
        "features": rows,
        "feature_programs": deepcopy(context.record.get("generated_feature_programs", {})),
        "indices": deepcopy(context.indices),
        "graph": graph,
        "native_tape": deepcopy(port.records),
        "snapshots": deepcopy(port.snapshots),
        "selection_evidence": selection,
        "joint_sample": sample,
        "claim_scope": "generated_required_features_and_serialized_artifact_geometry",
    }
    context.record["generated_semantic_baseline"] = deepcopy(value)
    return value


def _authenticate_request_ids(session, ids, *, job_id):
    from marvd_mcp.shared.protocol import validate_receipt, validate_request
    from marvd_mcp.state.coordinator import InstanceCoordinator

    pairs = {}
    for request_id in ids:
        journal = InstanceCoordinator(session.bridge.database).get_request(request_id)
        request = validate_request(
            journal["payload"], session.bridge.secret, instance=session.instance
        )
        _require(
            journal["state"] == "responded" and journal["receipt"] is not None,
            "GENERATED_FEATURE_NATIVE_REQUEST_UNSETTLED",
        )
        receipt = validate_receipt(journal["receipt"], request, session.bridge.secret)
        with session.bridge.database.connection() as db:
            owned = db.execute(
                "SELECT job_id FROM native_garment_stage_requests WHERE request_id=?", (request_id,)
            ).fetchone()
        _require(
            owned is not None and owned["job_id"] == job_id,
            "GENERATED_FEATURE_NATIVE_PARENT_CHANGED",
        )
        _value(receipt["operation_result"])
        pairs[request_id] = {"request": request, "receipt": receipt}
    return pairs


def _load_generation(session, selection):
    """Existing signed action source -> original runtime parent -> signed plan."""
    from marvd_mcp.broker.garment import _open_source
    from marvd_mcp.broker.store import JobStore
    from marvd_mcp.generated_store import GeneratedCandidateStore

    store = GeneratedCandidateStore(JobStore(session.bridge.authority_root))
    action_id = selection["selected_candidate_action_id"]
    signed = store.source_receipt(action_id)
    _require(
        signed is not None and digest(signed) == selection["selected_candidate_source_sha256"],
        "GENERATED_BASELINE_SOURCE_RECEIPT_CHANGED",
    )
    source, child = signed["source"], store.child_job(action_id)
    runtime, _, plan, _, _ = _open_source(child["request"], store.jobs)
    try:
        with runtime.bridge.database.connection() as db:
            row = db.execute(
                "SELECT * FROM native_garment_parents WHERE job_id=?", (source["job_id"],)
            ).fetchone()
        _require(
            row is not None and row["state"] == "settled", "GENERATED_BASELINE_PARENT_UNSETTLED"
        )
        record = loads(bytes(row["record_json"]))
        _require(
            digest(record) == source["parent_record_sha256"]
            and plan.plan_sha256 == source["plan_sha256"],
            "GENERATED_BASELINE_PARENT_CHANGED",
        )
        baseline = record["generated_semantic_baseline"]
        _require(
            baseline["contract"] == BASELINE_CONTRACT
            and baseline["requirements"] == feature_requirements(plan)
            and baseline["features"] == _feature_rows(plan, record)
            and baseline["spec_sha256"] == digest(plan.spec.model_dump(mode="json")),
            "GENERATED_BASELINE_REQUIREMENTS_CHANGED",
        )
        # The generation authenticator already binds all original request ids,
        # plan and ZPRJ. This reader additionally rehashes retained native files.
        for artifact in (
            baseline["graph"]["pattern_json_artifact"],
            baseline["joint_sample"]["mesh"]["artifact"],
        ):
            path = checked_path(Path(artifact["path"]), tuple(runtime.bridge.output_roots))
            _require(
                file_record(path, InspectionLimits()) == artifact,
                "GENERATED_BASELINE_ARTIFACT_CHANGED",
            )
        return plan, deepcopy(baseline)
    finally:
        runtime.close()


def _authenticate_tape(session, tape, pairs):
    from marvd_mcp.shared.call_binding import normalize_call

    by_id = {p["request"]["request_id"]: p for p in pairs}
    for row in tape:
        result = row["native_result"]
        pair = by_id.get(result["request_id"])
        _require(pair is not None, "GENERATED_OBSERVER_ORIGINAL_REQUEST_REQUIRED")
        actual = deepcopy(pair["request"]["operation"])
        actual["kwargs"].pop("__marvd_guard_v3", None)
        binding = session.bridge.bindings[row["operation"]["capability_id"]]
        _require(
            actual == normalize_call(row["operation"], binding),
            "GENERATED_OBSERVER_ORIGINAL_OPERATION_CHANGED",
        )
        from marvd_mcp.generated_delivery_completion import _require_native_projection

        _require_native_projection(result, pair["receipt"]["operation_result"])
        _value(result)


def _graph_from_tape(retained):
    """Rebuild every semantic value from authenticated native returns/files."""
    graph = deepcopy(retained["graph"])
    tape = retained["native_tape"]

    def read(module, function, args):
        matches = [
            r
            for r in tape
            if r["operation"].get("module") == module
            and r["operation"].get("function") == function
            and r["operation"]["args"] == args
        ]
        _require(matches, "GENERATED_OBSERVER_RECORDED_GETTER_MISSING:" + function)
        values = [_value(r["native_result"]) for r in matches]
        _require(
            all(v == values[0] for v in values), "GENERATED_OBSERVER_GETTER_CHANGED_DURING_READ"
        )
        return values[0]

    for row in graph["panels"]:
        i = row["index"]
        row.update(
            name=read("pattern_api", "GetPatternPieceName", [i]),
            information=read("pattern_api", "GetPatternInputInformation", [i]),
            fabric_index=read("fabric_api", "GetFabricIndexForPattern", [i]),
            layer=read("pattern_api", "GetPatternLayer", [i]),
            grain=read("pattern_api", "GetPatternPieceGrainDirection", [i]),
            arrangement=read("pattern_api", "GetArrangementOfPattern", [i]),
        )
    for row in graph["materials"]:
        row.update(
            name=read("fabric_api", "GetFabricNameW", [row["index"]]),
            information=read("fabric_api", "GetFabricInfo", [row["index"]]),
        )
    names = read("export_api", "GetAvatarNameList", [])
    _require(
        read("export_api", "GetAvatarCount", []) == len(names), "GENERATED_AVATAR_COUNT_CHANGED"
    )
    graph["avatars"] = [
        {"index": i, "name": name, "properties": read("utility_api", "GetAvatarProperties", [i])}
        for i, name in enumerate(names)
    ]
    artifact = graph["pattern_json_artifact"]
    path = Path(artifact["path"])
    _require(
        file_record(path, InspectionLimits()) == artifact, "GENERATED_PATTERN_JSON_ORIGINAL_CHANGED"
    )
    graph["pattern_json"] = json.loads(path.read_bytes())
    from marvd_mcp.geometry.seam_json import parse_seams

    _require(
        read("pattern_api", "GetSeamlinePairGroupCount", [])
        == len(parse_seams(graph["pattern_json"])),
        "GENERATED_SEAM_COUNT_CHANGED",
    )
    # Catalogue measurements are tied to the actual list workflow responses.
    for kind in ("patterns", "fabrics"):
        candidates = [r for r in tape if r["operation"].get("workflow") == "list_" + kind]
        _require(candidates, "GENERATED_CATALOGUE_NATIVE_SOURCE_REQUIRED")
        raw = _value(candidates[-1]["native_result"])
        rows = graph["catalogue"][kind]
        _require(
            len(raw) == len(rows)
            and all(
                all(row.get(k) == v for k, v in native.items())
                for native, row in zip(raw, rows, strict=True)
            ),
            "GENERATED_CATALOGUE_ORIGINAL_CHANGED",
        )
    _require(graph == retained["graph"], "GENERATED_RECONSTRUCTED_SEMANTIC_GRAPH_CHANGED")
    return graph


def _record_pattern_and_seam_proof(context, plan, port, graph):
    """Authenticate RecipeRunner's real bindings and re-read exact seam partners."""
    from marvd_mcp.garment_seam_observation import _match_relations
    from marvd_mcp.geometry.binding import bind_native_edges
    from marvd_mcp.geometry.outline_observer import OutlinePatternObserver
    from marvd_mcp.geometry.seam_inventory import SeamInventoryObserver

    requirements = feature_requirements(plan)
    _require(
        set(context.bindings) == {p.id for p in plan.recipe.patterns}
        and all(context.bindings[k].pattern_index == context.indices[k] for k in context.bindings),
        "GENERATED_ACTUAL_RECIPE_BINDINGS_REQUIRED",
    )
    bindings = {}
    snapshot = ObservedSnapshot(graph["catalogue"], port)
    for compiled in context.compiled_recipe:
        observed = OutlinePatternObserver().observe_pattern(
            port, snapshot, context.indices[compiled.id]
        )
        bindings[compiled.id] = bind_native_edges(
            compiled,
            observed,
            session=port,
            reference_id=compiled.id,
            instance_key=digest(context.session.instance.to_dict()),
            document_id=context.session.document_id,
            topology_epoch=snapshot.value["topology_epoch"],
            tolerance_mm=0.001,
        )
    requests = [binding.observation_id for binding in bindings.values()]
    _authenticate_request_ids(context.session, requests, job_id=context.stages.job_id)
    state = context.record.setdefault("generated_feature_receipts", {})
    prior = state.get("patterns", {})
    state["patterns"] = {
        "requirements_sha256": digest(requirements["patterns"]),
        "state": "verified",
        "source_request_ids": list(
            dict.fromkeys([*prior.get("source_request_ids", []), *requests])
        ),
        "observed_projection": {
            "native_bindings": {k: asdict(v) for k, v in bindings.items()},
            "detail_readback": deepcopy(prior.get("observed_projection", [])),
        },
    }
    if not plan.recipe.seams:
        return
    export = next(
        row["native_result"]
        for row in port.records
        if row["native_result"]["request_id"] == graph["pattern_json_request_id"]
    )

    class RetainedJsonInventory(SeamInventoryObserver):
        def _fresh_path(self, session):
            return Path(graph["pattern_json_artifact"]["path"])

        def _export(self, session, path):
            _require(
                file_record(path, InspectionLimits()) == graph["pattern_json_artifact"],
                "GENERATED_BASELINE_SEAM_JSON_CHANGED",
            )
            return {"receipt": deepcopy(export), "payload": deepcopy(graph["pattern_json"])}

    inventory = RetainedJsonInventory().observe_seams(
        port, ObservedSnapshot(graph["catalogue"], port)
    )
    matches = _match_relations(plan.recipe, bindings, inventory)
    state["seams"] = {
        "requirements_sha256": digest(requirements["seams"]),
        "state": "verified",
        "source_request_ids": [row["native_result"]["request_id"] for row in port.records],
        "observed_projection": {
            key: {"id": row.id, "first": asdict(row.first), "second": asdict(row.second)}
            for key, row in matches.items()
        },
    }


def _input_children(information):
    value = json.loads(information) if isinstance(information, str) else information
    rows = value["Pattern InputInformation"]
    _require(type(rows) is list and len(rows) == 1, "GENERATED_INPUT_SCHEMA_CHANGED")
    children = rows[0]["Children Information"]
    _require(
        type(children) is list and children[0]["Children shape count"] == len(children) - 1,
        "GENERATED_INPUT_CHILDREN_CHANGED",
    )
    return children[1:]


def _line_count(child):
    rows = child["LineList"]
    _require(
        type(rows) is list and rows[0]["Line count"] == len(rows) - 1,
        "GENERATED_INPUT_LINES_CHANGED",
    )
    return len(rows) - 1


def _raw_native_rest(port, graph):
    output = {}
    for panel in graph["panels"]:
        index = panel["index"]
        bases = [c for c in _input_children(panel["information"]) if c["Shape type"] == "Base Line"]
        _require(len(bases) == 1, "GENERATED_NATIVE_BASE_CONTOUR_UNRESOLVED")
        base = bases[0]
        child_index = base["Shape index"]
        line_values, child_values, ids = [], [], []
        for edge in range(_line_count(base)):
            for internal, values in ((False, line_values), (True, child_values)):
                args = [index, child_index, edge] if internal else [index, edge]
                op = operation(
                    "pattern_api",
                    "GetLineLength",
                    args,
                    capability="api.pattern_api.GetLineLength.internal" if internal else None,
                )
                answer = port.call(op, timeout=60)
                values.append(_value(answer))
                ids.append(answer["request_id"])
        output[str(index)] = {
            "native_name": panel["name"],
            "raw_pattern_input": panel["information"],
            "raw_line_lengths": line_values,
            "raw_child_line_lengths": child_values,
            "raw_grain_angle": panel["grain"],
            "source_receipts": [{"request_id": rid} for rid in ids],
        }
    return output


def _scope_faces(mesh):
    groups = {}
    for index, row in enumerate(mesh["face_scopes"]):
        token = canonical_bytes({"object": row["object"], "groups": row["groups"]})
        groups.setdefault(token, []).append(index)
    return groups


def _face_soup(mesh, indices):
    """No vertex-index or OBJ-label assumption across separately signed exports."""
    result = Counter()
    for index in indices:
        values = []
        for vertex, uv, normal in mesh["face_corners"][index]:
            values.append(
                [
                    mesh["vertices"][vertex],
                    None if uv is None else mesh["texture_coordinates"][uv],
                    None if normal is None else mesh["normals"][normal],
                ]
            )
        rotations = [canonical_bytes(values[i:] + values[:i]) for i in range(len(values))]
        result[min(rotations)] += 1
    return result


def _rebound_selections(baseline, graph, sample, indices):
    """Use original causal labels, current native semantics AND exact face/UV soup."""
    original = baseline["selection_evidence"]
    before = baseline["joint_sample"]["mesh"]
    after = sample["mesh"]
    old_groups, new_groups = _scope_faces(before), _scope_faces(after)
    require_groups = {}
    for panel, old_index in baseline["indices"].items():
        scope = original["pattern_scopes"].get(
            old_index, original["pattern_scopes"].get(str(old_index))
        )
        _require(scope is not None, "GENERATED_ORIGINAL_CAUSAL_MAPPING_REQUIRED")
        require_groups[panel] = canonical_bytes(scope["obj_scope"])
    require_groups["@avatar"] = canonical_bytes(original["avatar_scope"])
    _require(
        set(require_groups.values()) == set(old_groups), "GENERATED_ORIGINAL_SCOPE_COVERAGE_CHANGED"
    )
    candidates = {
        name: [
            token.hex()
            for token, faces in new_groups.items()
            if _face_soup(before, old_groups[old_token]) == _face_soup(after, faces)
        ]
        for name, old_token in require_groups.items()
    }
    matches = _perfect_matchings(candidates)
    rows = {row["index"]: row for row in graph["panels"]}
    catalog = deepcopy(graph["catalogue"])
    from uuid import UUID

    catalog["avatars"] = [
        {
            **row,
            "ref": str(uuid5(UUID(catalog["document_id"]), "avatar:" + str(row["index"]))),
            "resolution": "resolved",
        }
        for row in graph["avatars"]
    ]
    _require(len(catalog["avatars"]) == 1, "GENERATED_FINALIZER_SINGLE_QUALIFIED_AVATAR_REQUIRED")
    result = []
    for match in matches:
        rebound = deepcopy(original)
        rebound["pattern_scopes"] = {
            str(index): {
                "native_index": index,
                "native_name": rows[index]["name"],
                "obj_scope": loads(bytes.fromhex(match[panel])),
            }
            for panel, index in indices.items()
        }
        rebound["avatar_scope"] = loads(bytes.fromhex(match["@avatar"]))
        rebound["catalogue_names"] = {
            "patterns": [[p["index"], p["name"]] for p in catalog["patterns"]],
            "avatars": [[p["index"], p["name"]] for p in catalog["avatars"]],
        }
        rebound["document_instance"] = deepcopy(sample["scope"]["document_instance"])
        rebound["source_receipts"] = [
            *deepcopy(original["source_receipts"]),
            deepcopy(sample["export_request"]),
            {
                "pattern_json_request_id": graph["pattern_json_request_id"],
                "route": "complete_original_and_reopened_face_corner_multiset",
                "original_sample_id": baseline["joint_sample"]["sample_identity"]["sample_id"],
                "current_sample_id": sample["sample_identity"]["sample_id"],
            },
        ]
        result.append((rebound, catalog))
    return result


def _unit_binding(record):
    return {
        **deepcopy(record["calibration"]),
        **{k: record["binding"][k] for k in ("executable_sha256", "md_build", "python_abi")},
        "evidence_id": record["evidence_id"],
        "build_qualification": deepcopy(record["binding"]),
    }


def _equivalent_semantics(baseline, graph):
    old, current = baseline["graph"], graph
    old_f = {p["index"]: p for p in old["materials"]}
    new_f = {p["index"]: p for p in current["materials"]}
    old_p, new_p = (
        {p["index"]: p for p in old["panels"]},
        {p["index"]: p for p in current["panels"]},
    )
    _require(
        _canonical_pattern_json(old["pattern_json"])
        == _canonical_pattern_json(current["pattern_json"]),
        "GENERATED_EDITABLE_PATTERN_OR_SEAM_GRAPH_CHANGED",
    )
    _require(old["avatars"] == current["avatars"], "GENERATED_AVATAR_SERIALIZED_STATE_CHANGED")
    candidates = {
        name: [
            index
            for index, row in new_p.items()
            if _panel_key(old_p[old_index], old_f) == _panel_key(row, new_f)
        ]
        for name, old_index in baseline["indices"].items()
    }
    return _perfect_matchings(candidates)


class _TapeReads:
    """Pure parser input. It is not a NativeSession or an ownership source."""

    def __init__(self, bridge, records):
        self.bridge, self.records = bridge, records

    def call(self, op, **options):
        found = [
            row["native_result"]
            for row in self.records
            if canonical_bytes(row["operation"]) == canonical_bytes(op)
        ]
        _require(found, "GENERATED_ORIGINAL_READBACK_OPERATION_MISSING")
        values = [_value(row) for row in found]
        _require(all(value == values[0] for value in values), "GENERATED_ORIGINAL_READBACK_CHANGED")
        return deepcopy(found[0])


class _MemoReads:
    """One actual read per exact feature-tail operation within this writer."""

    def __init__(self, port):
        self.port, self.cache = port, {}
        self.bridge = port.bridge

    def has_original(self, op):
        return canonical_bytes(op) in self.cache

    def call(self, op, **options):
        key = canonical_bytes(op)
        if key not in self.cache:
            self.cache[key] = self.port.call(op, **options)
        return deepcopy(self.cache[key])


class ConcreteGeneratedObservationSource(GeneratedFinalizerObservationSource):
    source_id = SOURCE_ID

    def __init__(self, bridge, installed_bundle, config=None):
        self.bridge, self.bundle, self.config = bridge, installed_bundle, deepcopy(config)

    def _settings(self, selection):
        configs = (
            [self.config]
            if self.config is not None
            else list(self.bridge.domain_profiles.get("generated_finalizer", {}).values())
        )
        matches = [
            c
            for c in configs
            if c.get("source_id") == SOURCE_ID
            and digest(c["output_profile"]) == selection["output_profile_sha256"]
        ]
        _require(len(matches) == 1, "GENERATED_FINALIZER_PROFILE_NOT_UNIQUE")
        return matches[0]

    def _installed(self, session):
        from marvd_mcp.installed_measurement_provider import load_installed_calibration
        from marvd_mcp.semantic_phase_handlers import _feature
        from marvd_mcp.shared import build_qualification as builds
        from marvd_mcp.shared.native_grainline import SIGNATURES

        result = load_installed_calibration(session, self.bundle.MEASUREMENT_CONFIGS, self.bundle)
        result["grain_record"] = _feature(
            session,
            "native_grainline_angle",
            [("pattern_api", name) for name in {**builds.PATTERN_SIGNATURES, **SIGNATURES}],
        )
        return result

    def _locations(self, selection):
        config = self._settings(selection)
        root = checked_path(
            Path(config["output_root"]),
            tuple(Path(p) for p in selection["worker_scope"]["output_roots"]),
        )
        directory = root / "generated-observations" / selection["finalize_action_id"]
        export_id = str(
            uuid5(NAMESPACE_URL, "marvd:generated-observation:" + selection["finalize_action_id"])
        )
        return root, directory, export_id

    def preflight(self, session, selection):
        plan, baseline = _load_generation(session, selection)
        installed = self._installed(session)
        from marvd_mcp.geometry.seam_inventory import SeamInventoryObserver

        SeamInventoryObserver()._backend(session)
        _require(
            self.bridge is session.bridge and len(plan.recipe.patterns) <= MAX_PANELS,
            "GENERATED_FINALIZER_INSTALLED_SCOPE_CHANGED",
        )
        self._settings(selection)
        self._locations(selection)
        from marvd_mcp.generated_readback_programs import compile_read_tail

        for state in baseline["feature_programs"].values():
            compile_read_tail(session, self.bundle, state)
        return ObservedSnapshot(
            {
                "source_id": SOURCE_ID,
                "bundle_id": self.bundle.BUNDLE_ID,
                "expected_features_sha256": digest(baseline["requirements"]),
                "generation_source_sha256": selection["selected_candidate_source_sha256"],
                "unit_evidence_id": installed["unit_record"]["evidence_id"],
                "claim_scope": "installed_prerequisites_only_no_native_observation",
            },
            session,
        )

    def _basic_operations(self, baseline):
        graph = baseline["graph"]
        operations = [
            operation("fabric_api", "GetFabricCount", [False]),
            operation("pattern_api", "GetSeamlinePairGroupCount"),
            operation("export_api", "GetAvatarCount"),
            operation("export_api", "GetAvatarNameList"),
        ]
        bases = [
            c
            for row in graph["panels"]
            for c in _input_children(row["information"])
            if c["Shape type"] == "Base Line"
        ]
        length_count = max(_line_count(c) for c in bases)
        child_indices = {c["Shape index"] for c in bases}
        for index in range(len(graph["panels"])):
            operations.extend(
                operation("pattern_api", f, [index])
                for f in (
                    "GetPatternPieceName",
                    "GetPatternInputInformation",
                    "GetPatternLayer",
                    "GetPatternPieceGrainDirection",
                    "GetArrangementOfPattern",
                )
            )
            operations.append(operation("fabric_api", "GetFabricIndexForPattern", [index]))
            for edge in range(length_count):
                operations.append(operation("pattern_api", "GetLineLength", [index, edge]))
                operations.extend(
                    operation(
                        "pattern_api",
                        "GetLineLength",
                        [index, child, edge],
                        capability="api.pattern_api.GetLineLength.internal",
                    )
                    for child in child_indices
                )
        for row in graph["materials"]:
            operations.extend(
                operation("fabric_api", name, [row["index"]])
                for name in ("GetFabricNameW", "GetFabricInfo")
            )
        operations.extend(
            operation("utility_api", "GetAvatarProperties", [row["index"]])
            for row in graph["avatars"]
        )
        return operations

    def _program_plans(self, session, selection, baseline, indices):
        from marvd_mcp.generated_readback_programs import (
            compile_read_tail,
            plan_read_tail,
            rebound_inputs,
        )

        root, directory, _ = self._locations(selection)
        catalogue = deepcopy(baseline["graph"]["catalogue"])
        {row["index"]: row for row in catalogue["patterns"]}
        # References are parser locators only. No mutation/target grant is issued
        # from this pre-reopen catalogue; exact operations are separately frozen.
        result = {}
        for key, state in baseline["feature_programs"].items():
            tail = compile_read_tail(session, self.bundle, state)
            inputs = rebound_inputs(
                state, indices=indices, catalogue=catalogue, output_root=directory
            )
            planned = plan_read_tail(tail, inputs, root=directory, key=digest(key))
            result[key] = {"tail": tail, "inputs": inputs, "planned": planned}
        return result

    def semantic_operations(self, session, selection):
        _, baseline = _load_generation(session, selection)
        from itertools import permutations
        from math import perm

        from marvd_mcp.generated_readback_programs import (
            compile_read_tail,
            plan_read_tail,
            rebound_inputs,
        )

        names = tuple(baseline["indices"])
        domain = tuple(sorted(row["index"] for row in baseline["graph"]["panels"]))
        _require(
            len(domain) == len(names) and set(baseline["indices"].values()) == set(domain),
            "GENERATED_FEATURE_TARGET_DOMAIN_CHANGED",
        )
        unique = {}

        def add(op):
            encoded = canonical_bytes(op)
            _require(
                encoded in unique or len(unique) < MAX_NATIVE_CALLS,
                "GENERATED_FINALIZER_READ_PLAN_TOO_LARGE",
            )
            unique[encoded] = op

        for op in self._basic_operations(baseline):
            add(op)

        def index_dependencies(value):
            if type(value) is dict and set(value) == {"$value"}:
                path = value["$value"]
                if path[0] != "input":
                    return set()  # plan_read_tail separately refuses dynamic addresses.
                if len(path) == 1:
                    return set(names)
                if path[1] not in {"native_indices", "native_refs"}:
                    return set()  # rebound_inputs leaves other input fields unchanged.
                if len(path) == 2:
                    return set(names)
                _require(
                    type(path[2]) is str and path[2] in baseline["indices"],
                    "GENERATED_FEATURE_TARGET_REFERENCE_CHANGED",
                )
                return {path[2]}
            if type(value) is dict:
                return set().union(*(index_dependencies(child) for child in value.values()))
            if type(value) is list:
                return set().union(*(index_dependencies(child) for child in value))
            return set()

        _, directory, _ = self._locations(selection)
        catalogue = baseline["graph"]["catalogue"]
        work = 0
        for key, state in baseline["feature_programs"].items():
            tail = compile_read_tail(session, self.bundle, state)
            for ordinal, step in tail["steps"]:
                if step["kind"] != "api" or step["operation"]["function"] == "ExportPatternJSON":
                    continue
                used = tuple(sorted(index_dependencies(step["operation"])))
                combinations = perm(len(domain), len(used))
                _require(
                    work + combinations <= MAX_MATCHINGS,
                    "GENERATED_FEATURE_READ_LOWERING_BUDGET_EXHAUSTED",
                )
                work += combinations
                single_tail = {**tail, "steps": [(ordinal, step)]}
                # An operation touching one panel needs N exact addresses, not
                # N! complete scene permutations. Whole-map references honestly
                # require their full domain and are refused before over-budget work.
                for values in permutations(domain, len(used)):
                    indices = dict(zip(used, values, strict=True))
                    occupied = set(values)
                    indices.update(
                        {
                            name: baseline["indices"][name]
                            for name in names
                            if name not in indices and baseline["indices"][name] not in occupied
                        }
                    )
                    remaining = iter(
                        value for value in domain if value not in set(indices.values())
                    )
                    for name in names:
                        if name not in indices:
                            indices[name] = next(remaining)
                    inputs = rebound_inputs(
                        state, indices=indices, catalogue=catalogue, output_root=directory
                    )
                    planned = plan_read_tail(single_tail, inputs, root=directory, key=digest(key))
                    for row in planned:
                        add(row["operation"])
        return tuple(unique[key] for key in sorted(unique))

    def observation_operations(self, session, selection):
        """New companion hook: exact file writes, never scene_read relabeling."""
        from marvd_mcp.adapters.export import compile_export_options, export_operation
        from marvd_mcp.presets.export_profiles import ReviewedExportBinding, profile_from_mapping

        _, baseline = _load_generation(session, selection)
        root, directory, export_id = self._locations(selection)
        config = self.bundle.MEASUREMENT_CONFIGS["joint"]
        profile = profile_from_mapping(config["profile"])
        values = deepcopy(config["binding"])
        for key in ("inactive_fields", "unavailable_fields"):
            values[key] = frozenset(values.get(key, ()))
        binding = ReviewedExportBinding(**values)
        options = compile_export_options(
            profile, binding, runtime_fingerprint=binding.runtime_fingerprint
        )
        operations = [
            operation("pattern_api", "ExportPatternJSON", [str(directory / "patterns.json")]),
            export_operation(
                profile, root / ("export-" + export_id) / profile.expected_files[0], options
            ),
        ]
        for row in self._program_plans(session, selection, baseline, baseline["indices"]).values():
            operations.extend(
                p["operation"]
                for p in row["planned"]
                if p["operation"]["function"] == "ExportPatternJSON"
            )
        unique = {canonical_bytes(op): op for op in operations}
        return tuple(unique[key] for key in sorted(unique))

    def _sample(self, session, port, selection):
        from marvd_mcp.presets.export_profiles import ReviewedExportBinding, profile_from_mapping
        from marvd_mcp.simulation_geometry import NativeObjGeometryObserver
        from marvd_mcp.workflows.export import ExportRunner

        config = self.bundle.MEASUREMENT_CONFIGS["joint"]
        profile = profile_from_mapping(config["profile"])
        values = deepcopy(config["binding"])
        for key in ("inactive_fields", "unavailable_fields"):
            values[key] = frozenset(values.get(key, ()))
        binding = ReviewedExportBinding(**values)
        root, _, _ = self._locations(selection)
        _require(
            profile.quality is None
            and profile.required_level == "dependency_closure"
            and profile.consumer_id is None,
            "GENERATED_MEASUREMENT_ONLY_EXPORT_PROFILE_REQUIRED",
        )
        runner = ExportRunner(
            port, output_root=root, binding=binding, runtime_fingerprint=binding.runtime_fingerprint
        )
        observer = NativeObjGeometryObserver(
            port,
            lambda _: runner.run(profile, filename=profile.expected_files[0], timeout=120),
            profile_config=config,
            target_kind="joint",
        )
        evidence = deepcopy(observer(None).evidence)
        evidence["export_bundle"] = deepcopy(observer.records[-1]["export"])
        return evidence

    def _rebuild(
        self, session, selection, baseline, graph, sample, native_rest, *, port, original=False
    ):
        from marvd_mcp.garment_quality import evaluate
        from marvd_mcp.garment_rest import _source_paths
        from marvd_mcp.generated_finalizer_seams import attach_artifact_seams
        from marvd_mcp.generated_readback_programs import read_tail
        from marvd_mcp.installed_measurement_provider import (
            attach_finalizer_uv_rest,
            rebuild_finalizer_measurement,
        )

        plan, _ = _load_generation(session, selection)
        installed = self._installed(session)
        results = []
        feature_port = _MemoReads(port)
        for indices in _equivalent_semantics(baseline, graph):
            program_results = {}
            for key, row in self._program_plans(session, selection, baseline, indices).items():
                program_results[key] = read_tail(
                    feature_port, row["tail"], row["inputs"], row["planned"], read_original=original
                )
            for rebound, catalog in _rebound_selections(baseline, graph, sample, indices):
                raw = rebuild_finalizer_measurement(
                    sample_evidence=sample,
                    selection_evidence=rebound,
                    current_catalog=catalog,
                    coordinates=installed["coordinates"],
                    indices=indices,
                    expected_panels=[p.id for p in plan.recipe.patterns],
                    avatar_ref=plan.spec.avatar_ref,
                    source_receipts=[
                        sample["export_request"],
                        {"request_id": graph["pattern_json_request_id"]},
                    ],
                )
                raw = attach_finalizer_uv_rest(
                    raw,
                    native_readbacks={
                        name: native_rest[str(index)] for name, index in indices.items()
                    },
                    expected_paths={p.id: _source_paths(p) for p in plan.recipe.patterns},
                    unit_binding=_unit_binding(installed["unit_record"]),
                    uv_calibration=installed["uv_record"]["calibration"],
                    grain_calibration=installed["grain_record"]["calibration"],
                )
                raw = attach_artifact_seams(
                    raw,
                    plan.recipe,
                    native_relation_receipts=[
                        {
                            "request_id": graph["pattern_json_request_id"],
                            "artifact": graph["pattern_json_artifact"],
                            "original_seam_proof_sha256": digest(baseline["features"]["seams"]),
                        }
                    ],
                )
                quality = evaluate(raw, plan.spec.quality_profile.model_dump(mode="json"))
                results.append(
                    {
                        "indices": indices,
                        "selection": rebound,
                        "feature_readback": program_results,
                        "quality_input": raw,
                        "garment_quality": quality,
                    }
                )
        _require(results, "GENERATED_REOPEN_EQUIVALENCE_UNRESOLVED")
        projections = [
            canonical_bytes(
                {
                    "quality": r["garment_quality"],
                    "feature_readback": {
                        key: value["observed_projection"]
                        for key, value in r["feature_readback"].items()
                    },
                    "panel_geometry": {
                        name: {k: mesh[k] for k in ("vertices", "faces")}
                        for name, mesh in r["quality_input"]["garments"].items()
                    },
                }
            )
            for r in results
        ]
        _require(
            all(p == projections[0] for p in projections),
            "GENERATED_AMBIGUOUS_MAPPING_CHANGES_FEATURES_OR_QUALITY",
        )
        chosen = results[0]  # Only after complete finite equivalence, never first-match admission.
        expected = digest(baseline["requirements"])
        receipt = {
            "source_id": SOURCE_ID,
            "generation_source_sha256": selection["selected_candidate_source_sha256"],
            "baseline_sha256": digest(baseline),
            "current_graph_sha256": digest(graph),
            "equivalent_mapping_count": len(results),
            "expected_features_sha256": expected,
        }
        return {
            **chosen,
            "semantics": {
                "state": "passed",
                "expected_features_sha256": expected,
                "receipt_ref": "generated-semantics:" + digest(receipt),
                "receipt": receipt,
            },
            "expected_features_sha256": expected,
        }

    def collect(self, session, stages, selection, reopened):
        plan, baseline = _load_generation(session, selection)
        _, directory, export_id = self._locations(selection)
        port = _ParentReads(
            session, stages, ("generated_finalizer", "observation"), export_id=export_id
        )
        graph = _read_graph(
            port, directory / "patterns.json", expected_count=len(plan.recipe.patterns)
        )
        native_rest = _raw_native_rest(port, graph)
        sample = self._sample(session, port, selection)
        from marvd_mcp.generated_delivery_completion import _require_selected_reopen
        from marvd_mcp.workorder.generated_finalizer_policy import validated_grant

        _require_selected_reopen(
            session,
            validated_grant(session),
            catalogue=ObservedSnapshot(graph["catalogue"], session),
        )
        rebuilt = self._rebuild(session, selection, baseline, graph, sample, native_rest, port=port)
        value = {
            **rebuilt,
            "catalogue": graph["catalogue"],
            "graph": graph,
            "joint_sample": sample,
            "native_rest": native_rest,
            "native_tape": deepcopy(port.records),
            "snapshots": deepcopy(port.snapshots),
            "bundle_id": self.bundle.BUNDLE_ID,
            "source_id": SOURCE_ID,
        }
        return ObservedSnapshot(value, session)

    def delivery_adapters(self, session, selection, observed):
        from marvd_mcp.generated_output_sources import build_delivery_adapters

        return build_delivery_adapters(
            session, selection, observed, self.bundle, self._settings(selection)
        )

    def authenticate_collected(self, session, selection, retained, stages_receipts):
        from marvd_mcp.artifacts.mesh_observation import read_obj_geometry
        from marvd_mcp.garment_sample_identity import validate_artifact_sample
        from marvd_mcp.generated_output_sources import authenticate_delivery_observers
        from marvd_mcp.simulation_geometry import NativeObjGeometryObserver

        value = deepcopy(retained)
        progress = value.pop("_generated_delivery")
        _, baseline = _load_generation(session, selection)
        _authenticate_tape(session, value["native_tape"], stages_receipts)
        graph = _graph_from_tape(value)
        sample = value["joint_sample"]
        observer = NativeObjGeometryObserver(
            session,
            None,
            profile_config=self.bundle.MEASUREMENT_CONFIGS["joint"],
            target_kind="joint",
        )
        command, receipt, reference = observer._authenticated(
            sample["export_request"]["request_id"], "api.export_api.ExportOBJW", sample["scope"]
        )
        _require(reference == sample["export_request"], "GENERATED_FINAL_SAMPLE_RECEIPT_CHANGED")
        bundle = sample["export_bundle"]
        from marvd_mcp.generated_delivery_completion import _require_native_projection

        _require_native_projection(bundle["native_result"], receipt["operation_result"])
        manifest_path = checked_path(
            Path(bundle["completion_manifest"]), tuple(session.bridge.output_roots)
        )
        _require(
            manifest_path.stat().st_size <= InspectionLimits().max_text_bytes,
            "GENERATED_FINAL_SAMPLE_MANIFEST_LIMIT",
        )
        manifest = loads(manifest_path.read_bytes())
        _require(
            manifest["complete"] is True
            and manifest["verification"] == bundle["verification"]
            and manifest["metadata"]["native_request_id"] == sample["export_request"]["request_id"],
            "GENERATED_FINAL_SAMPLE_EXPORT_BUNDLE_CHANGED",
        )
        mesh = read_obj_geometry(
            Path(sample["mesh"]["artifact"]["path"]), require_uv=observer.profile.require_uv
        )
        identity = validate_artifact_sample(sample["sample_identity"])
        _require(
            mesh == sample["mesh"]
            and identity["artifact"] == mesh["artifact"]
            and identity["approved_operation_sha256"] == digest(command.request_view["operation"])
            and identity["export_request"]["receipt_sha256"] == digest(receipt),
            "GENERATED_FINAL_SAMPLE_ORIGINAL_CHANGED",
        )
        tape = _TapeReads(session.bridge, value["native_tape"])
        rest = _raw_native_rest(tape, graph)
        rebuilt = self._rebuild(
            session, selection, baseline, graph, sample, rest, port=tape, original=True
        )
        for key, actual in rebuilt.items():
            _require(
                canonical_bytes(actual) == canonical_bytes(value[key]),
                "GENERATED_FINAL_REBUILT_OBSERVATION_CHANGED:" + key,
            )
        _require(
            canonical_bytes(rest) == canonical_bytes(value["native_rest"]),
            "GENERATED_FINAL_NATIVE_REST_CHANGED",
        )
        authenticate_delivery_observers(
            session, selection, value, progress, self.bundle, self._settings(selection)
        )
        return ObservedSnapshot(value, session)


def build_generated_observation_provider(bridge, config=None, *, installed_bundle):
    return ConcreteGeneratedObservationSource(bridge, installed_bundle, config)
