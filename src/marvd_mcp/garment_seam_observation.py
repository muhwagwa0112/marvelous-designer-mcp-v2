"""Acquire native seam relations and join them to qualified actual mesh chains.

No wire receipt list admits a relation. The installed concrete source performs
fresh native JSON/addressing/length reads through its existing parent's journal.
Current host support still depends on a separately qualified rest/mesh mapping.
"""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from uuid import uuid4

from .adapters.pattern import compile_pattern
from .adapters.sewing import NativeSeamEnd
from .atomic import sha256_file
from .garment_rest import GarmentPlanarRestObserver, RestCaptureUnavailable, _hash
from .geometry.binding import bind_native_edges
from .geometry.model import GeometryError
from .geometry.outline_observer import OutlinePatternObserver
from .geometry.seam_inventory import SeamInventoryObserver
from .presets.export_profiles import ExportError
from .scene.snapshots import ObservedSnapshot
from .shared.codec import canonical_bytes
from .shared.native_pattern_json import MAX_BYTES
from .shared.protocol import ProtocolError
from .shared.seam_relations import EVIDENCE_ID
from .workflows.recipes import StageExecutionContext


def _require(condition, reason):
    if not condition:
        raise RestCaptureUnavailable(reason)


class _NativeSeamCalls:
    """Borrow the already-held parent; retain actual receipts before validating them."""

    def __init__(self, session, context):
        self.original, self.context = session, context
        self.id, self.records, self.artifacts = str(uuid4()), [], []

    def __getattr__(self, name):
        return getattr(self.original, name)

    def inspect(self):
        self.context.require(self.original)
        observed = self.original.inspect()
        _require(
            isinstance(observed, ObservedSnapshot) and observed.source is self.original,
            "SEAM_NATIVE_SNAPSHOT_SOURCE_REQUIRED",
        )
        return ObservedSnapshot(deepcopy(observed.value), self)

    def call(self, operation, **options):
        self.context.require(self.original)
        _require(
            operation.get("module") == "pattern_api"
            and operation.get("function")
            in {
                "GetPatternInputInformation",
                "GetLineLength",
                "GetSeamlinePairGroupCount",
                "ExportPatternJSON",
            },
            "SEAM_OBSERVATION_READ_ROUTE_REQUIRED",
        )
        key = (
            self.context.stages.execution_id,
            "SAVED",
            "seam_observation",
            self.id,
            len(self.records),
        )
        record = {"stage_key": list(key), "operation": deepcopy(operation), "receipt": None}
        self.records.append(record)
        receipt = self.context.stages.call(key, operation, **options)
        record["receipt"] = deepcopy(receipt)
        _require(
            type(receipt) is dict
            and receipt.get("transport_state") == "responded"
            and receipt.get("api_outcome") == "success"
            and receipt.get("native_started") is True
            and receipt.get("postcondition_state") in {"passed", "not_applicable"}
            and receipt.get("effect_state") in {"none", "applied"},
            "SEAM_NATIVE_READ_UNSETTLED",
        )
        if operation["function"] == "ExportPatternJSON":
            path = Path(operation["args"][0])
            _require(
                path.is_file() and 0 < path.stat().st_size <= MAX_BYTES,
                "SEAM_NATIVE_ARTIFACT_UNAVAILABLE_OR_OVERSIZED",
            )
            self.artifacts.append({"path": str(path), "sha256": sha256_file(path)})
        return receipt

    def validate_artifacts(self):
        _require(
            all(
                Path(row["path"]).is_file() and sha256_file(Path(row["path"])) == row["sha256"]
                for row in self.artifacts
            ),
            "SEAM_NATIVE_ARTIFACT_CHANGED",
        )

    def effect_state(self):
        if any(
            type(row["receipt"]) is not dict
            or row["receipt"].get("effect_state") == "unknown"
            or row["receipt"].get("transport_state") not in {"responded", "not_submitted"}
            for row in self.records
        ):
            return "unknown"
        return (
            "applied"
            if any(row["receipt"].get("effect_state") == "applied" for row in self.records)
            else "none"
        )


def _expected_end(target, binding):
    edge = binding.edge(target.shape_id, target.edge_id)
    interval = target.normalized_arc_interval
    if not edge.native_forward:
        interval = (1 - interval[1], 1 - interval[0])
    return NativeSeamEnd(
        binding.pattern_index,
        edge.child_index,
        edge.segment_index,
        edge.native_forward != target.reverse,
        tuple(interval),
        "observed",
    )


def _same_end(expected, actual):
    return (
        expected.address == actual.address
        and expected.forward is actual.forward
        and actual.interval_availability == "observed"
        and actual.normalized_arc_interval is not None
        and actual.raw_shape_interval is not None
        and type(actual.raw_traversal_forward) is bool
        and all(
            abs(a - b) <= 1e-6
            for a, b in zip(
                expected.normalized_arc_interval, actual.normalized_arc_interval, strict=False
            )
        )
    )


def _match_relations(recipe, bindings, inventory):
    """Pure exact partner/interval/direction comparison, never native receipt admission."""
    matched, used = {}, set()
    for seam in recipe.seams:
        first = _expected_end(seam.first, bindings[seam.first.pattern_id])
        second = _expected_end(seam.second, bindings[seam.second.pattern_id])
        matches = [
            row
            for row in inventory.seams
            if (_same_end(first, row.first) and _same_end(second, row.second))
            or (_same_end(first, row.second) and _same_end(second, row.first))
        ]
        _require(
            len(matches) == 1 and matches[0].id not in used,
            "SEAM_NATIVE_EXACT_RELATION_UNOBSERVED_OR_AMBIGUOUS",
        )
        matched[seam.id] = matches[0]
        used.add(matches[0].id)
    managed = {binding.pattern_index for binding in bindings.values()}
    _require(
        all(
            row.id in used or not ({row.first.pattern_index, row.second.pattern_index} & managed)
            for row in inventory.seams
        ),
        "SEAM_NATIVE_UNEXPECTED_MANAGED_RELATION",
    )
    return matched


class GarmentSeamMeasurementObserver:
    """Concrete same-session native reader + qualified planar boundary-chain source."""

    def __init__(self, session, measurement, rest_source):
        from .garment_observation import GarmentMeasurementObserver

        _require(
            isinstance(measurement, GarmentMeasurementObserver)
            and measurement.session is session
            and isinstance(rest_source, GarmentPlanarRestObserver)
            and rest_source.session is session
            and rest_source.measurement is measurement,
            "SEAM_TRUSTED_MEASUREMENT_AND_REST_SOURCE_REQUIRED",
        )
        self.session, self.measurement, self.rest_source = session, measurement, rest_source
        self.records = []

    def _relations(self, context, plan, observation, calls):
        _require(isinstance(context, StageExecutionContext), "PARENT_STAGE_CONTEXT_REQUIRED")
        context.require(self.session)
        _require(self.measurement.admits(observation), "SEAM_MEASUREMENT_NOT_ADMITTED")
        runtime = getattr(self.session, "_runtime_snapshot", None) or {}
        _require(
            runtime.get("md_build") == "2026.1.149.58486"
            and runtime.get("python_abi") == "cpython-311",
            "SEAM_NATIVE_READ_SCHEMA_BUILD_UNQUALIFIED",
        )
        required = {
            "api.pattern_api." + name
            for name in (
                "GetPatternInputInformation",
                "GetLineLength.internal",
                "GetSeamlinePairGroupCount",
                "ExportPatternJSON",
            )
        }
        _require(
            required <= getattr(self.session.bridge, "bindings", {}).keys(),
            "SEAM_NATIVE_BINDINGS_UNAVAILABLE",
        )
        _, scope = self.measurement._snapshot(context)
        _require(
            canonical_bytes(scope) == canonical_bytes(observation.get("scope")),
            "SEAM_MEASUREMENT_SCOPE_STALE",
        )
        snapshot = calls.inspect()
        bindings = {}
        outline = OutlinePatternObserver()
        for pattern in plan.recipe.patterns:
            # This concrete native addressing reader is straight-only. Cubic rest
            # chains remain available to future independently qualified native readers.
            _require(
                not any(
                    edge.controls
                    for path in [
                        pattern.outline,
                        *(shape.contour for shape in pattern.internal_shapes),
                    ]
                    for edge in path.segments
                ),
                "SEAM_NATIVE_CURVE_ADDRESSING_UNQUALIFIED",
            )
            index = context.indices.get(pattern.id)
            _require(type(index) is int and index >= 0, "SEAM_NATIVE_CREATED_TARGET_REQUIRED")
            observed = outline.observe_pattern(calls, snapshot, index)
            compiled = compile_pattern(pattern, native_unit="mm")
            bindings[pattern.id] = bind_native_edges(
                compiled,
                observed,
                session=calls,
                reference_id=pattern.id,
                instance_key=context.identity[0],
                document_id=context.identity[1],
                topology_epoch=snapshot.value["topology_epoch"],
                tolerance_mm=0.001,
            )
        reader = SeamInventoryObserver()
        inventories = [reader.observe_seams(calls, calls.inspect()) for _ in range(2)]
        for inventory in inventories:
            inventory.require(
                calls, context.identity[0], context.identity[1], snapshot.value["topology_epoch"]
            )

        def projection(inventory):
            return [
                {"id": row.id, "first": vars(row.first), "second": vars(row.second)}
                for row in inventory.seams
            ]

        _require(
            projection(inventories[0]) == projection(inventories[1]),
            "SEAM_NATIVE_RELATIONS_CHANGED_DURING_READ",
        )
        calls.validate_artifacts()
        _require(
            canonical_bytes(self.measurement._snapshot(context)[1]) == canonical_bytes(scope),
            "SEAM_NATIVE_SCOPE_CHANGED_DURING_READ",
        )
        return _match_relations(plan.recipe, bindings, inventories[-1]), inventories[-1]

    def attach(self, observation, *, context, plan, base=None):
        result = deepcopy(observation if base is None else base)
        result["expected_seams"] = [seam.id for seam in plan.recipe.seams]
        result["seam_correspondence"] = None
        calls = _NativeSeamCalls(self.session, context)
        try:
            _require(self.measurement.admits(observation), "SEAM_MEASUREMENT_NOT_ADMITTED")
            if base is not None:

                def geometry(value):
                    projection = {
                        key: entry
                        for key, entry in value.items()
                        if key
                        not in {
                            "garments",
                            "rest_correspondence",
                            "seam_correspondence",
                            "remaining",
                            "expected_seams",
                            "seam_observation",
                        }
                    }
                    projection["garments"] = {
                        name: {key: entry for key, entry in mesh.items() if key != "grainline"}
                        for name, mesh in value.get("garments", {}).items()
                    }
                    return projection

                unchanged = _hash(geometry(base)) == _hash(geometry(observation))
                if not unchanged:
                    result = deepcopy(observation)
                    result["expected_seams"] = [seam.id for seam in plan.recipe.seams]
                    result["seam_correspondence"] = None
                _require(unchanged, "SEAM_BASE_MEASUREMENT_CHANGED")
            # Qualify the mesh/rest route before exporting any native seam JSON.
            chains = self.rest_source.boundary_chains(observation, context=context, plan=plan)
            # Rest/grain authority comes from the concrete source, never base flags.
            result["rest_correspondence"] = chains["rest_correspondence"]
            for name, mesh in result["garments"].items():
                grain = chains["rest_correspondence"]["panels"][name]["grainline"]
                if grain is not None:
                    mesh["grainline"] = list(grain)
                else:
                    mesh.pop("grainline", None)
            matches, inventory = self._relations(context, plan, observation, calls)
            records = []
            export_receipts = [
                deepcopy(row["receipt"])
                for row in calls.records
                if row["operation"]["function"] == "ExportPatternJSON"
            ]
            for seam in plan.recipe.seams:
                row = {
                    "id": seam.id,
                    "native_relation_id": matches[seam.id].id,
                    "native_relation_receipts": export_receipts,
                }
                for side in ("first", "second"):
                    target = getattr(seam, side)
                    end = (
                        chains["panels"]
                        .get(target.pattern_id, {})
                        .get(target.shape_id, {})
                        .get(target.edge_id)
                    )
                    _require(end is not None, "SEAM_NATIVE_MESH_BOUNDARY_MAPPING_UNAVAILABLE")
                    row[side] = {
                        **deepcopy(end),
                        "normalized_arc_interval": list(target.normalized_arc_interval),
                        "reverse": target.reverse,
                    }
                records.append(row)
            result["seam_correspondence"] = {
                "route": "semantic_mesh_boundary_rest_arc_v1",
                "source_semantics_verified": True,
                "validation_receipts": [
                    *deepcopy(chains["validation_receipts"]),
                    {
                        "native_inventory_request_id": inventory.observation_id,
                        "artifacts": deepcopy(calls.artifacts),
                    },
                ],
                "seams": records,
                "native_relation_observation": {
                    "native_calls": deepcopy(calls.records),
                    "evidence_id": EVIDENCE_ID,
                    "artifacts": deepcopy(calls.artifacts),
                },
                **{
                    key: observation[key]
                    for key in ("document_id", "document_epoch", "mesh_epoch", "build_key")
                },
            }
            result["remaining"] = [
                reason
                for reason in result.get("remaining", [])
                if reason
                not in {"SEAM_BOUNDARY_REST_MAPPING_UNAVAILABLE", "REST_CORRESPONDENCE_UNAVAILABLE"}
            ]
            if (
                chains["rest_correspondence"]["observation_scope"] == "boundary_rest_arc_only"
                and "MATERIAL_GRAINLINE_UNOBSERVED" not in result["remaining"]
            ):
                result["remaining"].append("MATERIAL_GRAINLINE_UNOBSERVED")
            result["seam_observation"] = {"status": "ok", "effect_state": calls.effect_state()}
        except (
            RestCaptureUnavailable,
            GeometryError,
            ExportError,
            ProtocolError,
            OSError,
        ) as error:
            reason = getattr(error, "reason_code", str(error))
            result.setdefault("remaining", []).append(reason)
            result["seam_observation"] = {
                "status": "unavailable",
                "reason_code": reason,
                "effect_state": calls.effect_state(),
                "native_calls": deepcopy(calls.records),
            }
        finally:
            self.records.extend(calls.records)
        return result
