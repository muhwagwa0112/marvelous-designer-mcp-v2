"""Broker-owned native fixture preparation and document reopen readback (M07).

The owned fixture is never a file a caller hands over: this job builds it inside the broker-owned
instance through the same reviewed native bindings every other domain uses - pattern creation from
the compiled pattern spec, fabric addition and naming, fabric assignment, project save and project
import - and the only write authority it has is the broker job grant it is running under. The saved
artifact must land inside the fixture staging root the grant names; the reopen of that artifact
needs the broker's own restore grant, exactly like a plan rollback.

The declared fixture (two 100x150 mm patterns, two different fabrics and one fabric nobody assigns)
comes from ``qualification.fixtures``, the generator module, so the offline declaration and the
native build cannot drift apart. Every claim in the result is a measured statement about the
readback the job observed, never a promise that the edit was supposed to have happened.

Measured host behaviour this workflow has to describe exactly: a ZPRJ import delivers the fabrics
the patterns reference and drops an unreferenced catalog entry (2026-09-22: 3 -> 1; 2026-09-23:
4 -> 2 for this fixture), and neither ImportZPRJOption nor ExportZPrjW has a field that carries it
(ExportZPrjW's only option is the thumbnail bool). The declared catalog therefore survives as the
recorded .zfab assets of the declared fabrics, and after the import this job re-adds exactly the
declared entries the import dropped - the same supplement the checkpoint restore uses - before it
reads the catalog back and compares it. The receipt keeps both observations:
``catalog_after_reopen``
is what the file itself delivered, ``supplemented_fabrics`` says which declared entries were put
back from which asset, and ``readback``/``checks`` describe the document that exists afterwards.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from copy import deepcopy
from pathlib import Path
from typing import Any

from ..atomic import sha256_file
from ..fabric_checkpoint import FabricCatalogCheckpoint
from ..shared.codec import NativeCodec, digest
from .fixture_observation import dimensions_from_geometry, dimensions_match

CREATE = "create"
REOPEN = "reopen"
ZPRJ_SUFFIX = ".zprj"
CREATED_PATTERN_INDEX = "created_pattern_index_observed"
#: A declared 100x150 mm pattern measures 15000 mm2 in the reopened document. Native float32 noise
#: is a few thousandths of a mm2 (measured 2026-09-22: 15000.00390625), so this tolerance only
#: distinguishes a unit or geometry error from that noise.
AREA_RELATIVE_TOLERANCE = 0.001
AREA_ABSOLUTE_TOLERANCE_MM2 = 0.5


def declared_patterns(config: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The two patterns this fixture declares: name, size in mm and the fabric to assign."""
    rows = list(config.get("patterns") or ())
    if len(rows) != 2:
        raise ValueError("FIXTURE_PROFILE_PATTERNS_INVALID")
    declared = []
    for row in rows:
        if not isinstance(row, Mapping) or set(row) != {
            "id",
            "name",
            "width_mm",
            "height_mm",
            "fabric_index",
        }:
            raise ValueError("FIXTURE_PROFILE_PATTERN_FIELDS_INVALID")
        declared.append(
            {
                "id": str(row["id"]),
                "name": str(row["name"]),
                "width_mm": float(row["width_mm"]),
                "height_mm": float(row["height_mm"]),
                "fabric_index": int(row["fabric_index"]),
            }
        )
    return declared


def declared_fabrics(config: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Every fabric the fixture declares; one of them stays unassigned by construction."""
    rows = list(config.get("fabrics") or ())
    if len(rows) < 3:
        raise ValueError("FIXTURE_PROFILE_FABRICS_INVALID")
    declared = []
    for row in rows:
        if not isinstance(row, Mapping) or set(row) != {"index", "name"}:
            raise ValueError("FIXTURE_PROFILE_FABRIC_FIELDS_INVALID")
        declared.append({"index": int(row["index"]), "name": str(row["name"])})
    return declared


class FixtureRunner:
    """One broker job that builds the owned fixture, or reopens an owned artifact to read it."""

    def __init__(self, session: Any, config: Mapping[str, Any]) -> None:
        self.session = session
        self.config = dict(config)
        self.patterns = declared_patterns(self.config)
        self.fabrics = declared_fabrics(self.config)
        self.assigned = {entry["fabric_index"] for entry in self.patterns}
        unassigned = [entry for entry in self.fabrics if entry["index"] not in self.assigned]
        if len(unassigned) != 1 or len(self.assigned) != 2:
            raise ValueError("FIXTURE_PROFILE_ASSIGNMENT_INVALID")
        self.unused = unassigned[0]
        self.unused_name = str(self.config.get("unused_fabric_name") or self.unused["name"])
        self.native_unit = str(self.config.get("native_unit") or "mm")
        self.timeout = float(self.config.get("timeout_per_call") or 120.0)
        self.operations: list[dict[str, Any]] = []
        self.stages = None
        self.stage_parent = None

    # -- entry points ------------------------------------------------------------
    def handler(self):
        def execute(payload, *, cancel=lambda: False):
            action = (payload or {}).get("action")
            if action == "resume_stages":
                fields = {"action", "fixture_execution_id", "previous_stage_ref"}
                if set(payload) != fields:
                    raise ValueError("FIXTURE_STAGE_FIELDS_INVALID")
                parent = payload['previous_stage_ref']
                from .fixture_stages import ACTIONS, FixtureStages

                stages = FixtureStages(self.session, self.config, payload['fixture_execution_id'])
                boundary = stages.load(parent)
                if boundary['stage_ordinal'] == 3:
                    return self._phase_result('VERIFIED', parent, boundary['record'])
                for phase in ACTIONS[boundary['stage_ordinal'] + 1 :]:
                    result = self.run_stage(
                        {
                            'action': 'run_stage',
                            'stage': phase,
                            'fixture_execution_id': payload['fixture_execution_id'],
                            'previous_stage_ref': parent,
                        },
                        cancel=cancel,
                    )
                    if result.get('status') != 'ok':
                        return result
                    parent = result['next_stage_ref']
                return result
            if action == "run_stage":
                return self.run_stage(payload, cancel=cancel)
            if action == CREATE:
                return self.create(payload, cancel=cancel)
            if action == REOPEN:
                return self.reopen(payload, cancel=cancel)
            return {
                "status": "precondition_failed",
                "reason_code": "FIXTURE_ACTION_UNSUPPORTED",
                "effect_state": "none",
            }

        return execute

    def _phase_result(self, stage, ref, record):
        return {
            "status": "ok",
            "phase_completed": stage,
            "fixture_complete": stage == "VERIFIED",
            "next_stage_ref": ref,
            "fixture": record,
            "effect_state": "applied",
            "postcondition_state": "passed",
            "native_started": bool(self.operations),
            "evidence_origin": "stored_stage_receipt",
            "operations": self.operations,
            "steps": self._step_facts()
            or [
                {"status": "verified", "stage_ref": ref, "evidence_origin": "stored_stage_receipt"}
            ],
        }

    def run_stage(self, payload, *, cancel=lambda: False):
        from .fixture_stages import ACTIONS, STAGES, FixtureStages

        common = {"action", "fixture_execution_id", "stage", "previous_stage_ref"}
        if type(payload) is not dict or set(payload) not in (common, common | {"create_payload"}):
            raise ValueError("FIXTURE_STAGE_FIELDS_INVALID")
        action = payload["stage"]
        if action not in ACTIONS:
            raise ValueError("FIXTURE_STAGE_UNKNOWN")
        ordinal = ACTIONS.index(action)
        if (ordinal == 0) != ("create_payload" in payload) or (ordinal == 0) != (
            payload['previous_stage_ref'] is None
        ):
            raise ValueError("FIXTURE_STAGE_INPUT_INVALID")
        self.stages = FixtureStages(self.session, self.config, payload["fixture_execution_id"])
        self.operations = []
        existing = self.stages.existing(STAGES[ordinal])
        if existing is not None:
            value = self.stages.load(existing)
            if value['parent_stage_ref'] != payload['previous_stage_ref']:
                raise ValueError("STAGE_PARENT_CHANGED")
            return self._phase_result(STAGES[ordinal], existing, value['record'])
        if ordinal == 0:
            started = self.stages.substep('creation_started')
            if started is not None:
                if started['payload_sha256'] != digest(payload['create_payload']):
                    raise ValueError('STAGE_CREATION_INPUT_CHANGED')
                prepared = self.stages.substep('save_prepared')
                if prepared is None:
                    raise ValueError('STAGE_CREATION_INTERRUPTED_NO_REPLAY')
                record = deepcopy(prepared['record'])
                staging = self._owned_target(record['target'], must_exist=True)
                operation = self.session.operation('save_project', {'path': str(staging)})
                with self.stages.primitive(
                    (self.stages.execution_id, 'SAVED', 'save'), operation
                ) as cached:
                    if cached is None:
                        raise ValueError('STAGE_SAVE_REQUEST_UNAVAILABLE')
                    record['save_result'] = {'valid': True, 'result': cached}
                record['artifact'] = {
                    'path': str(staging),
                    'sha256': sha256_file(staging),
                    'size': staging.stat().st_size,
                }
                self.stages.rebind_saved_document(record)
                ref = self.stages.complete('SAVED', record, operations=prepared['operations'])
                return self._phase_result('SAVED', ref, record)
            self.stages.substep(
                'creation_started', {'payload_sha256': digest(payload['create_payload'])}
            )
            return self.create(payload['create_payload'], cancel=cancel)
        parent = self.stages.load(payload['previous_stage_ref'], expected=STAGES[ordinal - 1])
        self.stages.admit(parent)
        record = deepcopy(parent['record'])
        staging = self._owned_target(record['artifact']['path'], must_exist=True)
        with self.session.writer():
            if ordinal == 1:
                self.raw_observe(record, staging)
            elif ordinal == 2:
                self.restore_catalog(record, staging)
            else:
                result = self.verify(record)
                if result['status'] != 'ok':
                    return result
            ref = self.stages.complete(
                STAGES[ordinal],
                record,
                parent=payload['previous_stage_ref'],
                operations=self.operations,
            )
        result = self._phase_result(STAGES[ordinal], ref, record)
        if ordinal == 3:
            result = {**self.verify(record), **result}
        return result

    # -- guards ------------------------------------------------------------------
    def _grant_roots(self) -> tuple[str, ...]:
        """The output roots the broker granted this job; a job without roots may not write."""
        context = getattr(self.session.bridge, "job_context", None) or {}
        grant = context.get("policy_grant") or {}
        roots = grant.get("allowed_output_roots")
        if not isinstance(roots, list) or not roots:
            raise ValueError("FIXTURE_GRANT_ROOTS_REQUIRED")
        return tuple(str(root) for root in roots)

    def _owned_target(self, path: str | Path, *, must_exist: bool) -> Path:
        """One output inside the granted fixture staging root; nothing else is writable here."""
        candidate = Path(path)
        if not candidate.is_absolute():
            raise ValueError("FIXTURE_PATH_NOT_ABSOLUTE")
        resolved = candidate.resolve()
        if not any(
            resolved == Path(root).resolve() or resolved.is_relative_to(Path(root).resolve())
            for root in self._grant_roots()
        ):
            raise ValueError("FIXTURE_PATH_OUTSIDE_GRANT")
        if must_exist and not resolved.is_file():
            raise ValueError("FIXTURE_ARTIFACT_MISSING")
        return resolved

    def _api(self, module: str, function: str, args: list[Any]) -> dict[str, Any]:
        return {
            "kind": "api",
            "capability_id": f"api.{module}.{function}",
            "module": module,
            "function": function,
            "workflow": None,
            "args": args,
            "kwargs": {},
        }

    def _call(
        self,
        operation: dict[str, Any],
        *,
        preconditions: tuple[str, ...] = (),
        guard: dict[str, Any] | None = None,
        timeout: float | None = None,
        reason_code: str = "FIXTURE_NATIVE_OUTCOME_UNCONFIRMED",
    ) -> Any:
        """One reviewed native call; the decoded return is returned, a non-success raises."""
        caller = self.session.call
        if self.stages is not None:

            def caller(op, **options):
                return self.stages.call(
                    (self.stages.execution_id, 'SAVED', 'create', len(self.operations), digest(op)),
                    op,
                    **options,
                )

        result = caller(
            operation,
            timeout=timeout or self.timeout,
            observed_preconditions=preconditions,
            target_preconditions=guard,
        )
        self.operations.append({"capability_id": operation["capability_id"], "result": result})
        if (
            result.get("transport_state") != "responded"
            or result.get("api_outcome") != "success"
            or result.get("postcondition_state") not in {"passed", "not_applicable"}
            or result.get("effect_state") not in {"none", "applied"}
        ):
            raise ValueError(result.get("reason_code") or reason_code)
        return returned(result)

    # -- fixture construction ----------------------------------------------------
    def create(self, payload: Mapping[str, Any], *, cancel=lambda: False) -> dict[str, Any]:
        fields = {"action", "fixture_ref", "staging_root", "filename", "fabric_assets"}
        if set(payload) != fields:
            raise ValueError("FIXTURE_PAYLOAD_FIELDS_INVALID")
        from ..policy.fixture_refs import validate_fixture_ref

        ref = validate_fixture_ref(payload["fixture_ref"])
        filename = str(payload["filename"])
        if Path(filename).name != filename or not filename.lower().endswith(ZPRJ_SUFFIX):
            raise ValueError("FIXTURE_FILENAME_INVALID")
        staging = self._owned_target(Path(payload["staging_root"]) / filename, must_exist=False)
        assets = [Path(item) for item in payload["fabric_assets"]]
        if len(assets) != len(self.fabrics) or any(
            not asset.is_absolute() or not asset.is_file() for asset in assets
        ):
            raise ValueError("FIXTURE_FABRIC_ASSETS_INVALID")
        if len({sha256_file(asset) for asset in assets}) != len(assets):
            raise ValueError("FIXTURE_FABRIC_ASSETS_NOT_DISTINCT")
        expected_source = self.config.get('first_fabric_source')
        if self.config.get('require_declared_fabric_source') and expected_source is None:
            raise ValueError('FIXTURE_DECLARED_SOURCE_REQUIRED')
        if expected_source is not None:
            from ..shared.fabric_readback import validate_source_expectation

            expected_source = validate_source_expectation(expected_source, assets[0])
        record: dict[str, Any] = {
            "action": CREATE,
            "fixture_ref": ref,
            "staging_root": str(Path(payload["staging_root"])),
            "filename": filename,
            "target": str(staging),
            "declared": {
                "patterns": [dict(entry) for entry in self.patterns],
                "fabrics": [dict(entry) for entry in self.fabrics],
                "native_unit": self.native_unit,
            },
            "unused_fabric": {"index": int(self.unused["index"]), "name": self.unused_name},
            "fabric_assets": [
                {"path": str(asset.resolve()), "sha256": sha256_file(asset)} for asset in assets
            ],
        }
        if cancel():
            return {
                "status": "cancelled",
                "reason_code": "CANCEL_BEFORE_NATIVE",
                "effect_state": "none",
                "job": record,
            }
        with self.session.writer():
            before = self.session.inspect().value
            from ..fabric_checkpoint import checked_catalog

            initial_catalog = checked_catalog(before["fabrics"])
            if before["patterns"] != [] or len(initial_catalog) > 1:
                raise ValueError("FIXTURE_EMPTY_DOCUMENT_WITH_ZERO_OR_ONE_FABRIC_REQUIRED")
            checkpoint = self.session.checkpoint({"purpose": "owned_fixture_preparation"})
            if checkpoint.get("valid") is not True:
                raise ValueError("FIXTURE_CHECKPOINT_INVALID")
            from ..broker.checkpoint_authority import register_fixture_checkpoint

            record["checkpoint_registration"] = register_fixture_checkpoint(
                self.session, checkpoint
            )
            record["checkpoint"] = checkpoint
            record["document_before"] = {
                "document_id": self.session.document_id,
                "pattern_count": len(before["patterns"]),
                "fabric_count": len(before["fabrics"]),
            }
            created = []
            for declared in self.patterns:
                index = self._call(
                    self._creation_operation(declared),
                    preconditions=("owned_fixture_checkpoint",),
                    reason_code="FIXTURE_PATTERN_NOT_CREATED",
                )
                snapshot = self.session.inspect().value
                catalog = checked_catalog(snapshot["fabrics"])
                if len(catalog) > 1 or (
                    initial_catalog
                    and [(r['index'], r['name']) for r in catalog]
                    != [(r['index'], r['name']) for r in initial_catalog]
                ):
                    raise ValueError("FIXTURE_UNEXPECTED_INITIAL_CATALOG_CHANGE")
                row = self._pattern_row(snapshot, index, reason="FIXTURE_PATTERN_UNRESOLVED")
                self._call(
                    self._api("pattern_api", "SetPatternPieceName", [index, declared["name"]]),
                    preconditions=("target_resolved",),
                    guard=self.session.target_guard(row, snapshot),
                )
                created.append({"declared": declared, "native_index": index})
            record["patterns"] = [
                {**entry["declared"], "native_index": entry["native_index"]} for entry in created
            ]
            # CreatePattern may or may not create a default fabric. Branch only on
            # the catalog observed after construction, never on the initial count.
            current = self.session.inspect().value
            catalog = checked_catalog(current["fabrics"])
            if len(catalog) > 1 or [(r['index'], r['name']) for r in catalog] != [
                (r['index'], r['name']) for r in snapshot['fabrics']
            ]:
                raise ValueError("FIXTURE_UNEXPECTED_INITIAL_CATALOG_CHANGE")
            record['catalog_after_pattern_creation'] = [
                {'index': r['index'], 'name': r['name']} for r in catalog
            ]
            first_added_index = None
            if catalog:
                default_index = catalog[0]['index']
            else:
                if expected_source is None:
                    raise ValueError('FIXTURE_DECLARED_SOURCE_REQUIRED_FOR_FIRST_ADD')
                from ..shared.fabric_readback import (
                    material_properties,
                    validate_source_expectation,
                )

                expected_source = validate_source_expectation(expected_source, assets[0])
                first_added_index = self._call(
                    self._api('fabric_api', 'AddFabric', [str(assets[0].resolve())]),
                    preconditions=('owned_fixture_checkpoint',),
                )
                if type(first_added_index) is not int or first_added_index < 0:
                    raise ValueError('FIXTURE_FIRST_FABRIC_INDEX_INVALID')
                current = self.session.inspect().value
                catalog = current['fabrics']
                if (
                    len(catalog) != 1
                    or catalog[0].get('index') != first_added_index
                    or catalog[0].get('field_errors')
                ):
                    raise ValueError('FIXTURE_FIRST_FABRIC_CATALOG_MISMATCH')
                information = self._call(
                    self._api('fabric_api', 'GetFabricInfo', [first_added_index])
                )
                properties = material_properties(information)
                expected_source = validate_source_expectation(expected_source, assets[0])
                if properties != expected_source['properties']:
                    raise ValueError('FIXTURE_FIRST_FABRIC_SOURCE_MISMATCH')
                record['first_fabric_add_readback'] = {
                    'native_index': first_added_index,
                    'source_sha256': expected_source['asset_sha256'],
                    'capture_ref': expected_source['capture_ref'],
                    'properties': properties,
                    'information_receipt': self.operations[-1]['result'],
                    'verification_scope': 'declared_GetFabricInfo_projection',
                    'hidden_properties_verified': False,
                }
                default_index = first_added_index
            # Populate the current colorway before replacing an observed default.
            for entry in created:
                snapshot = self.session.inspect().value
                row = self._pattern_row(
                    snapshot, entry["native_index"], reason="FIXTURE_PATTERN_UNRESOLVED"
                )
                material = self._fabric_row(snapshot, default_index)
                self._call(
                    self._api(
                        "fabric_api",
                        "AssignFabricToPattern",
                        [default_index, entry["native_index"], 1],
                    ),
                    preconditions=("target_resolved", "colorway_scope_resolved"),
                    guard=self.session.target_guard(row, snapshot, material),
                    reason_code="FIXTURE_FABRIC_NOT_ASSIGNED",
                )
            observed = self.session.inspect().value
            if len(observed["patterns"]) != len(created) or len(
                {entry["native_index"] for entry in created}
            ) != len(created):
                raise ValueError("FIXTURE_PRE_REPLACE_PATTERN_COUNT_MISMATCH")
            for entry in created:
                row = self._pattern_row(
                    observed, entry["native_index"], reason="FIXTURE_PATTERN_UNRESOLVED"
                )
                if (
                    row.get("name") != entry["declared"]["name"]
                    or row.get("fabric_index") != default_index
                ):
                    raise ValueError("FIXTURE_PRE_REPLACE_ASSIGNMENT_UNCONFIRMED")
            record["pre_replace_patterns"] = [
                {"index": row["index"], "name": row["name"], "fabric_index": row["fabric_index"]}
                for row in observed["patterns"]
            ]
            added = []
            for position, (asset, declared) in enumerate(zip(assets, self.fabrics, strict=False)):
                if position == 0:
                    # Reuse the owned empty document's default slot so the declared
                    # three fabrics really are three, not three plus a hidden fourth.
                    current = self.session.inspect().value
                    catalog = (
                        checked_catalog(current['fabrics'])
                        if first_added_index is None
                        else current['fabrics']
                    )
                    if (
                        len(catalog) != 1
                        or catalog[0].get('index') != default_index
                        or catalog[0].get('field_errors')
                    ):
                        raise ValueError('FIXTURE_FIRST_FABRIC_CATALOG_MISMATCH')
                    default = catalog[0]
                    index = default["index"]
                    replace_guard = self.session.target_guard({}, current, default)
                    replace_guard['fabric_source_sha256'] = record['fabric_assets'][position][
                        'sha256'
                    ]
                    if expected_source is not None:
                        replace_guard['fabric_source_expectation'] = expected_source
                    if first_added_index is None:
                        replaced = self._call(
                            self._api("fabric_api", "ReplaceFabric", [index, str(asset.resolve())]),
                            preconditions=("owned_fixture_checkpoint",),
                            guard=replace_guard,
                        )
                        if replaced is not True:
                            raise ValueError("FIXTURE_DEFAULT_FABRIC_REPLACEMENT_UNCONFIRMED")
                else:
                    index = self._call(
                        self._api("fabric_api", "AddFabric", [str(asset.resolve())]),
                        preconditions=("owned_fixture_checkpoint",),
                    )
                if (
                    type(index) is not int
                    or index < 0
                    or any(e['native_index'] == index for e in added)
                ):
                    raise ValueError('FIXTURE_FABRIC_INDEX_INVALID_OR_DUPLICATE')
                # The kernel checks the exact fabric row (and the catalog digest it was read from)
                # before it renames it: the call is a fabric target, so that is the capsule it gets.
                snapshot = self.session.inspect().value
                indices = [r.get('index') for r in snapshot['fabrics']]
                if (
                    len(indices) != position + 1
                    or len(set(indices)) != len(indices)
                    or any(type(i) is not int or i < 0 for i in indices)
                ):
                    raise ValueError('FIXTURE_FABRIC_CATALOG_COUNT_MISMATCH')
                material = self._fabric_row(snapshot, index)
                self._call(
                    self._api("fabric_api", "SetFabricNameW", [index, declared["name"]]),
                    preconditions=("target_resolved",),
                    guard=self.session.target_guard({}, snapshot, material),
                    reason_code="FIXTURE_FABRIC_NOT_NAMED",
                )
                checked_catalog(self.session.inspect().value['fabrics'])
                added.append(
                    {
                        "declared_index": declared["index"],
                        "native_index": index,
                        "name": declared["name"],
                    }
                )
            record["fabrics"] = added
            for entry in created:
                fabric = added[entry["declared"]["fabric_index"]]
                snapshot = self.session.inspect().value
                row = self._pattern_row(
                    snapshot, entry["native_index"], reason="FIXTURE_PATTERN_UNRESOLVED"
                )
                material = self._fabric_row(snapshot, fabric["native_index"])
                self._call(
                    self._api(
                        "fabric_api",
                        "AssignFabricToPattern",
                        [fabric["native_index"], entry["native_index"], 1],
                    ),
                    preconditions=("target_resolved", "colorway_scope_resolved"),
                    guard=self.session.target_guard(row, snapshot, material),
                    reason_code="FIXTURE_FABRIC_NOT_ASSIGNED",
                )
            # Capture the actual catalog, including unused entries, before native export.
            record["fabric_checkpoint"] = FabricCatalogCheckpoint(self.session).capture(
                self.session.inspect().value, self.session.new_id(), stages=self.stages
            )
            if self.stages is not None:
                self.stages.substep(
                    'save_prepared', {'record': record, 'operations': self.operations}
                )
            if self.stages is None:
                saved = self.session.save_copy(str(staging))
            else:
                operation = self.session.operation("save_project", {"path": str(staging)})
                with self.stages.primitive(
                    (self.stages.execution_id, "SAVED", "save"), operation
                ) as cached:
                    if cached is not None:
                        raise ValueError("STAGE_SAVE_RECONSTRUCTION_REQUIRED")
                    saved = self.session.save_copy(str(staging))
            if not saved.get("valid"):
                raise ValueError("ARTIFACT_MISSING_OR_INVALID")
            record["save_result"] = saved
            record["artifact"] = {
                "path": str(staging),
                "sha256": sha256_file(staging),
                "size": staging.stat().st_size,
            }
            if self.stages is not None:
                ref = self.stages.complete("SAVED", record, operations=self.operations)
                return self._phase_result("SAVED", ref, record)
            return self._finish_create(record, staging, cancel=cancel)

    def _finish_create(
        self, record: dict[str, Any], staging: Path, *, cancel=lambda: False
    ) -> dict[str, Any]:
        """Save identity, reopen of the saved artifact and the readback comparison."""
        saved_sha256 = sha256_file(staging)
        record["artifact"] = {
            "path": str(staging),
            "sha256": saved_sha256,
            "size": staging.stat().st_size,
        }
        self.raw_observe(record, staging)
        self.restore_catalog(record, staging)
        return self.verify(record)

    def raw_observe(self, record, staging):
        imported = self.stages.substep('import_receipted') if self.stages is not None else None
        if imported is None:
            imported = self._reopen(staging, operation_context="fixture_reopen")
            if self.stages is not None:
                self.stages.substep('import_receipted', imported)
        record["reopen"] = imported
        after_import = self.session.inspect().value
        record["catalog_after_reopen"] = self._readback_facts(after_import)
        record["raw_reopen_observation"] = record["catalog_after_reopen"]
        record["raw_snapshot"] = after_import
        record["source_sha256_after_raw_reopen"] = sha256_file(staging)

    def restore_catalog(self, record, staging):
        catalog = FabricCatalogCheckpoint(self.session)
        record["supplemented_fabrics"] = (
            catalog.restore_missing(record["fabric_checkpoint"])
            if self.stages is None
            else catalog.restore_missing(record["fabric_checkpoint"], stages=self.stages)
        )
        readback = self.session.inspect().value
        record["readback"] = self._readback_facts(readback)
        record["restored_reopen_observation"] = record["readback"]
        record["source_sha256_after_reopen"] = sha256_file(staging)

    def verify(self, record):
        checks = self._checks(record, expect=None)
        record["checks"] = checks
        self._separate_checks(record, expect=None)
        failed = sorted(name for name, value in checks.items() if value is not True)
        status = "ok" if not failed else "failed"
        return {
            "status": status,
            "reason_code": None if not failed else "FIXTURE_READBACK_FAILED",
            "effect_state": "applied",
            "postcondition_state": "passed" if not failed else "failed",
            "mutations": len(self.operations),
            "phase": "verified_targets",
            "job_id": None,
            "fixture": record,
            "failed_checks": failed,
            "steps": self._step_facts(),
            "operations": self.operations,
            "native_started": bool(self.operations),
        }

    # -- reopen readback ---------------------------------------------------------
    def reopen(self, payload: Mapping[str, Any], *, cancel=lambda: False) -> dict[str, Any]:
        fields = {"action", "fixture_ref", "path", "expect", "fabric_assets"}
        if set(payload) != fields | {"fabric_checkpoint"}:
            raise ValueError("FIXTURE_PAYLOAD_FIELDS_INVALID")
        from ..policy.fixture_refs import validate_fixture_ref

        ref = validate_fixture_ref(payload["fixture_ref"])
        path = self._owned_target(payload["path"], must_exist=True)
        expect = payload["expect"]
        if (
            not isinstance(expect, Mapping)
            or set(expect) != {"patterns", "unassigned_fabrics"}
            or not isinstance(expect["patterns"], list)
            or not isinstance(expect["unassigned_fabrics"], list)
        ):
            raise ValueError("FIXTURE_EXPECTATION_FIELDS_INVALID")
        for row in expect["patterns"]:
            if not isinstance(row, Mapping) or set(row) != {"name", "fabric_name"}:
                raise ValueError("FIXTURE_EXPECTATION_FIELDS_INVALID")
        assets = [Path(item) for item in payload["fabric_assets"]]
        if len(assets) != len(self.fabrics) or any(
            not asset.is_absolute() or not asset.is_file() for asset in assets
        ):
            raise ValueError("FIXTURE_FABRIC_ASSETS_INVALID")
        record: dict[str, Any] = {
            "action": REOPEN,
            "fixture_ref": ref,
            "path": str(path),
            "expect": json.loads(json.dumps(expect)),
            "sha256": sha256_file(path),
            "fabric_assets": [
                {"path": str(asset.resolve()), "sha256": sha256_file(asset)} for asset in assets
            ],
        }
        record["fabric_checkpoint"] = payload["fabric_checkpoint"]
        # Validate the entire sidecar before even importing the requested document.
        FabricCatalogCheckpoint(self.session).validate(record["fabric_checkpoint"])
        if cancel():
            return {
                "status": "cancelled",
                "reason_code": "CANCEL_BEFORE_NATIVE",
                "effect_state": "none",
                "job": record,
            }
        with self.session.writer():
            record["reopen"] = self._reopen(path, operation_context="readback_reopen")
            after_import = self.session.inspect().value
            record["catalog_after_reopen"] = self._readback_facts(after_import)
            record["raw_reopen_observation"] = record["catalog_after_reopen"]
            record["raw_snapshot"] = after_import
            record["source_sha256_after_raw_reopen"] = sha256_file(path)
            record["supplemented_fabrics"] = FabricCatalogCheckpoint(self.session).restore_missing(
                record["fabric_checkpoint"]
            )
            readback = self.session.inspect().value
            record["readback"] = self._readback_facts(readback)
            record["restored_reopen_observation"] = record["readback"]
            record["sha256_after_reopen"] = sha256_file(path)
        checks = self._checks(record, expect=dict(expect))
        record["checks"] = checks
        self._separate_checks(record, expect=dict(expect))
        failed = sorted(name for name, value in checks.items() if value is not True)
        return {
            "status": "ok" if not failed else "failed",
            "reason_code": None if not failed else "FIXTURE_READBACK_FAILED",
            "effect_state": "applied",
            "postcondition_state": "passed" if not failed else "failed",
            "mutations": len(self.operations),
            "phase": "verified_targets",
            "job_id": None,
            "fixture": record,
            "failed_checks": failed,
            "steps": self._step_facts(),
            "operations": self.operations,
            "native_started": bool(self.operations),
        }

    def _reopen(self, path: Path, *, operation_context: str) -> dict[str, Any]:
        """Import one owned .zprj under the broker's own restore grant and read it back."""
        from ..adapters.project import compile_open_project
        from ..broker.worker import issue_job_restore_grant

        if self.stages is not None:
            key = (self.stages.execution_id, "RAW_OBSERVED", "import")
            if self.stages.primitive_ref(key) is not None:
                prepared = self.stages.substep('import_prepared')
                if prepared is None or self.session.document_id != prepared['document_id']:
                    raise ValueError('STAGE_IMPORT_TRANSITION_UNCONFIRMED')
                with self.stages.primitive(key, compile_open_project(str(path))) as result:
                    if result is None:
                        raise ValueError('STAGE_IMPORT_REQUEST_UNAVAILABLE')
                generation = prepared['document_generation']
                if self.session.document_generation not in {generation, generation + 1}:
                    raise ValueError('STAGE_DOCUMENT_CHANGED')
                self.session._accept_native_project_path(result)
                transition = (
                    self.session.record_document_transition(
                        'reopen_confirmed', observed_path=str(path)
                    )
                    if self.session.document_generation == generation
                    else {
                        'generation': generation + 1,
                        'document_id': self.session.document_id,
                        'reconstructed_from_original_receipt': result['request_id'],
                    }
                )
                self.operations.append(
                    {'capability_id': 'api.import_api.ImportZprjW', 'result': result}
                )
                return {
                    'valid': True,
                    'path': str(path),
                    'sha256': sha256_file(path),
                    'grant_id': prepared['grant_id'],
                    'native_return': returned(result),
                    'document_transition': transition,
                }
        # Observe once, then capture the document identity from that same observation: inspecting
        # the scene can re-bind the document session (a saved copy is a new artifact), and a
        # checkpoint built from the identity before the observation then no longer matches the
        # observation the grant is bound to - which refused this reopen with
        # RESTORE_GRANT_DOCUMENT_MISMATCH (measured 2026-09-23).
        self.session.inspect()
        document_id = self.session.document_id
        document_generation = int(self.session.document_generation)
        checkpoint = {
            "path": str(path),
            "sha256": sha256_file(path),
            "document_id": document_id,
            "instance": self.session.instance.to_dict(),
        }
        context = getattr(self.session.bridge, "job_context", None) or {}
        self.session.bridge.restore_grant = issue_job_restore_grant(
            {
                "checkpoint": checkpoint,
                "snapshot": {
                    "document_id": document_id,
                    "instance": self.session.instance.to_dict(),
                    "document_observation": {"document_generation": document_generation},
                },
            },
            binding=context,
            bridge=self.session.bridge,
        )
        scope = self.session.approval_scope(
            {
                "plan_sha256": digest({"operation": operation_context, "path": str(path)}),
                "output_path": None,
            },
            self.session.inspect().value,
        )
        self.session.authorize_restore({"checkpoint": checkpoint, "approval_scope": scope})
        if self.stages is not None:
            self.stages.substep(
                'import_prepared',
                {
                    'document_id': document_id,
                    'document_generation': document_generation,
                    'grant_id': self.session.bridge.restore_grant['grant_id'],
                },
            )
        caller = (
            self.session.call
            if self.stages is None
            else lambda operation, **options: self.stages.call(
                (self.stages.execution_id, "RAW_OBSERVED", "import"), operation, **options
            )
        )
        result = caller(
            compile_open_project(str(path)),
            internal_restore=True,
            observed_preconditions=(
                "project_load_semantics_explicit",
                "checkpoint_valid",
                "import_zprj_codec_registered",
            ),
        )
        self.operations.append({"capability_id": "api.import_api.ImportZprjW", "result": result})
        if (
            result.get("transport_state") != "responded"
            or result.get("api_outcome") != "success"
            or result.get("postcondition_state") != "passed"
        ):
            raise ValueError(result.get("reason_code") or "FIXTURE_REOPEN_FAILED")
        self.session._accept_native_project_path(result)
        transition = self.session.record_document_transition(
            "reopen_confirmed", observed_path=str(path)
        )
        return {
            "valid": True,
            "path": str(path),
            "sha256": checkpoint["sha256"],
            "grant_id": self.session.bridge.restore_grant["grant_id"],
            "native_return": returned(result),
            "document_transition": transition,
        }

    def _materialise_declared_fabrics(
        self, assets: list[dict[str, Any]], snapshot: Mapping[str, Any]
    ) -> dict[str, Any]:
        """Put the declared fabric entries a ZPRJ import dropped back into the document.

        The import carries the fabrics the patterns reference; an unreferenced catalog entry is not
        in the delivered document (measured 2026-09-22, and again on this fixture), and no reviewed
        option field changes that. So the declared catalog survives as the recorded asset bytes of
        each declared fabric, and exactly the entries the import dropped are re-added from the asset
        the declaration recorded - with their own reviewed AddFabric (and, when the host names the
        new entry differently, SetFabricNameW) receipts. Nothing is invented and nothing else is
        touched: an entry that is already present is left alone.
        """
        # Validate every dependency before the first mutation, never one at a time.
        if len(assets) != len(self.fabrics) or any(
            not Path(asset["path"]).is_file() or sha256_file(Path(asset["path"])) != asset["sha256"]
            for asset in assets
        ):
            raise ValueError("FIXTURE_FABRIC_ASSET_CHANGED")
        present = [str(row.get("name")) for row in snapshot["fabrics"]]
        added: list[dict[str, Any]] = []
        for asset, declared in zip(assets, self.fabrics, strict=False):
            if declared["name"] in present:
                continue
            index = self._call(
                self._api("fabric_api", "AddFabric", [asset["path"]]),
                preconditions=("owned_fixture_checkpoint",),
                reason_code="FIXTURE_DECLARED_FABRIC_NOT_RESTORED",
            )
            observed = self.session.inspect().value
            row = self._fabric_row(observed, index)
            renamed = False
            if row.get("name") != declared["name"]:
                self._call(
                    self._api("fabric_api", "SetFabricNameW", [index, declared["name"]]),
                    preconditions=("target_resolved",),
                    guard=self.session.target_guard({}, observed, row),
                    reason_code="FIXTURE_FABRIC_NOT_NAMED",
                )
                renamed = True
            added.append(
                {
                    "declared_index": declared["index"],
                    "name": declared["name"],
                    "asset_path": asset["path"],
                    "asset_sha256": asset["sha256"],
                    "native_index": index,
                    "renamed": renamed,
                }
            )
        return {
            "present_after_import": present,
            "added": added,
            "asset_order": "declared_fabric_index",
            "scope": (
                "only declared entries missing from the imported catalog; an entry that "
                "is already present is never re-added or renamed"
            ),
        }

    # -- observation -------------------------------------------------------------
    def _pattern_row(
        self, snapshot: Mapping[str, Any], index: int, *, reason: str
    ) -> dict[str, Any]:
        matches = [row for row in snapshot["patterns"] if row.get("index") == index]
        if len(matches) != 1:
            raise ValueError(reason)
        return matches[0]

    def _fabric_row(self, snapshot: Mapping[str, Any], index: int) -> dict[str, Any]:
        matches = [row for row in snapshot["fabrics"] if row.get("index") == index]
        if len(matches) != 1:
            raise ValueError("FIXTURE_FABRIC_UNRESOLVED")
        return matches[0]

    def _readback_facts(self, snapshot: Mapping[str, Any]) -> dict[str, Any]:
        # Native area is the measured geometry of a pattern on the reopened document: the declared
        # 100x150 mm pattern has to measure its declared area here, not only in the request.
        patterns = [
            {
                "index": row.get("index"),
                "name": row.get("name"),
                "fabric_index": row.get("fabric_index"),
                "area": row.get("area"),
            }
            for row in snapshot["patterns"]
        ]
        from ..geometry_inspection import inspect_pattern_geometry

        for row, observed in zip(patterns, snapshot["patterns"], strict=False):
            geometry = inspect_pattern_geometry(self.session, observed["ref"])
            row["dimensions"] = dimensions_from_geometry(geometry)
        fabrics = [
            {"index": row.get("index"), "name": row.get("name")} for row in snapshot["fabrics"]
        ]
        assigned = {
            index
            for row in patterns
            for index in [row.get("fabric_index")]
            if isinstance(index, int)
        }
        return {
            "document_id": snapshot.get("document_id"),
            "instance": snapshot.get("instance"),
            "runtime_fingerprint": snapshot.get("runtime_fingerprint"),
            "document_observation": snapshot.get("document_observation"),
            "topology_epoch": snapshot.get("topology_epoch"),
            "patterns": patterns,
            "pattern_count": len(patterns),
            "fabrics": fabrics,
            "fabric_count": len(fabrics),
            "assigned_fabric_indices": sorted(assigned),
            "unassigned_fabric_indices": sorted(
                row["index"] for row in fabrics if row["index"] not in assigned
            ),
        }

    def _checks(
        self, record: Mapping[str, Any], *, expect: Mapping[str, Any] | None
    ) -> dict[str, Any]:
        """Measured comparisons; a check is True/False about the readback, never an assumption."""
        readback = record["readback"]
        names = [row["name"] for row in readback["patterns"]]
        fabric_names = [row["name"] for row in readback["fabrics"]]
        checks: dict[str, Any] = {}
        wanted_patterns = (
            [str(row["name"]) for row in expect["patterns"]]
            if expect is not None
            else [entry["name"] for entry in self.patterns]
        )
        # Exactly the declared patterns, by name, plus the declared size measured on the reopened
        # document rather than assumed from the call that created them.
        checks["declared_patterns_present"] = sorted(names) == sorted(wanted_patterns)
        declared_areas = [
            float(entry["width_mm"]) * float(entry["height_mm"]) for entry in self.patterns
        ]
        measured_areas = [
            row.get("area") for row in readback["patterns"] if row["name"] in wanted_patterns
        ]
        checks["declared_pattern_area"] = bool(measured_areas) and all(
            isinstance(area, (int, float))
            and not isinstance(area, bool)
            and any(
                abs(float(area) - expected)
                <= max(AREA_ABSOLUTE_TOLERANCE_MM2, AREA_RELATIVE_TOLERANCE * expected)
                for expected in declared_areas
            )
            for area in measured_areas
        )
        by_name = {row["name"]: row for row in readback["patterns"]}
        checks["declared_pattern_dimensions"] = len(wanted_patterns) == len(self.patterns) and all(
            dimensions_match(by_name.get(name, {}).get("dimensions", {}), declared)
            for name, declared in zip(wanted_patterns, self.patterns, strict=False)
        )
        wanted_unused = (
            [str(name) for name in expect["unassigned_fabrics"]]
            if expect is not None
            else [self.unused_name]
        )
        checks["declared_fabrics_present"] = all(name in fabric_names for name in wanted_unused)
        checks["exact_declared_catalog_size"] = readback["fabric_count"] == len(self.fabrics)
        before = record.get("sha256") or (record.get("artifact") or {}).get("sha256")
        after = record.get("sha256_after_reopen") or record.get("source_sha256_after_reopen")
        checks["source_unchanged"] = bool(before) and before == after
        if expect is None:
            # Declared indices are the fixture numbering, and the import renumbers the catalog, so
            # every assignment comparison anchors on the declared fabric NAME and on the index the
            # readback actually reports for that name - never on an index an earlier step observed.
            catalog_by_name = {str(row["name"]): row["index"] for row in readback["fabrics"]}
            declared_names = {entry["index"]: str(entry["name"]) for entry in self.fabrics}
            pattern_rows = {str(row["name"]): row for row in readback["patterns"]}
            checks["declared_fabric_catalog_complete"] = all(
                name in catalog_by_name for name in declared_names.values()
            )
            per_pattern: list[bool] = []
            assigned: list[Any] = []
            for entry in self.patterns:
                row = pattern_rows.get(entry["name"]) or {}
                observed = row.get("fabric_index")
                expected = catalog_by_name.get(declared_names[entry["fabric_index"]])
                assigned.append(observed)
                per_pattern.append(observed is not None and observed == expected)
            checks["two_distinct_fabrics_assigned"] = (
                bool(per_pattern) and all(per_pattern) and len(set(assigned)) == len(self.patterns)
            )
            unused_index = catalog_by_name.get(self.unused_name)
            checks["unused_fabric_unassigned"] = (
                unused_index is not None
                and unused_index not in set(assigned)
                and unused_index in readback["unassigned_fabric_indices"]
            )
        else:
            expected_pairs = [
                (str(row["name"]), str(row["fabric_name"])) for row in expect["patterns"]
            ]
            observed = {str(row["name"]): row["fabric_index"] for row in readback["patterns"]}
            by_index = {row["index"]: str(row["name"]) for row in readback["fabrics"]}
            checks["expected_fabric_assignments"] = all(
                observed.get(name) is not None and by_index.get(observed[name]) == fabric_name
                for name, fabric_name in expected_pairs
            )
        return checks

    def _separate_checks(self, record, *, expect):
        raw = self._checks({**record, "readback": record["raw_reopen_observation"]}, expect=expect)
        catalog_checks = {
            "declared_fabrics_present",
            "declared_fabric_catalog_complete",
            "exact_declared_catalog_size",
            "unused_fabric_unassigned",
        }
        record["raw_checks"] = {k: v for k, v in raw.items() if k not in catalog_checks}
        record["raw_catalog_checks"] = {k: v for k, v in raw.items() if k in catalog_checks}
        record["restored_checks"] = dict(record["checks"])
        raw = record["raw_reopen_observation"]
        restored = record["restored_reopen_observation"]
        record["restored_checks"]["document_identity_preserved"] = bool(
            raw.get("document_id")
        ) and raw["document_id"] == restored.get("document_id")
        record["restored_checks"]["instance_identity_preserved"] = bool(
            raw.get("instance")
        ) and raw["instance"] == restored.get("instance")
        record["checks"].update(record["restored_checks"])
        record["observation_order"] = [
            "native_reopen",
            "raw_reopen_observation",
            "validated_catalog_restore",
            "restored_reopen_observation",
        ]
        record["raw_receipt_ids"] = [
            receipt.get("request_id")
            for row in raw["patterns"]
            for receipt in row["dimensions"]["native_receipts"]
        ]
        record["supplement_receipt_ids"] = [
            receipt.get("request_id") for receipt in record["supplemented_fabrics"]["receipts"]
        ]
        record["full_fidelity_format"] = "ZPRJ+hash_bound_fabric_checkpoint"

    def _step_facts(self) -> list[dict[str, Any]]:
        return [
            {
                "capability_id": call["capability_id"],
                "api_outcome": call["result"].get("api_outcome"),
                "postcondition_state": call["result"].get("postcondition_state"),
                "effect_state": call["result"].get("effect_state"),
                "request_id": call["result"].get("request_id"),
                "native_started": call["result"].get("native_started"),
            }
            for call in self.operations
        ]

    def _creation_operation(self, declared: Mapping[str, Any]) -> dict[str, Any]:
        """The compiled pattern spec's own creation call: 100x150 mm in the native unit."""
        from ..adapters.pattern import PatternSpec, compile_pattern
        from ..geometry.model import contour_from_points

        width, height = declared["width_mm"], declared["height_mm"]
        contour = contour_from_points(
            [(0.0, 0.0), (width, 0.0), (width, height), (0.0, height)],
            unit=self.native_unit,
            closed=True,
        )
        spec = PatternSpec(declared["id"], declared["name"], contour, ())
        compiled = compile_pattern(spec, native_unit=self.native_unit)
        return compiled.creation_operation()


def _snapshot_for_grant(session) -> dict[str, Any]:
    """The document observation a restore grant is bound to (generation, instance, document)."""
    session.inspect()
    return {
        "document_id": session.document_id,
        "instance": session.instance.to_dict(),
        "document_observation": {"document_generation": int(session.document_generation)},
    }


def returned(result: Mapping[str, Any]) -> Any:
    """The decoded native return of one settled call (never the raw transport envelope)."""
    raw = result.get("result")
    if isinstance(raw, dict) and "$codec" in raw:
        raw = NativeCodec().decode(raw)
    if isinstance(raw, dict) and "native_return" in raw:
        return raw["native_return"]
    return raw
