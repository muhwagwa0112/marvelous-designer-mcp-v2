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
"""
from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ..atomic import sha256_file
from ..shared.codec import NativeCodec, digest

CREATE = "create"
REOPEN = "reopen"
ZPRJ_SUFFIX = ".zprj"
CREATED_PATTERN_INDEX = "created_pattern_index_observed"


def declared_patterns(config: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The two patterns this fixture declares: name, size in mm and the fabric to assign."""
    rows = list(config.get("patterns") or ())
    if len(rows) != 2:
        raise ValueError("FIXTURE_PROFILE_PATTERNS_INVALID")
    declared = []
    for row in rows:
        if not isinstance(row, Mapping) or set(row) != {"id", "name", "width_mm", "height_mm",
                                                       "fabric_index"}:
            raise ValueError("FIXTURE_PROFILE_PATTERN_FIELDS_INVALID")
        declared.append({"id": str(row["id"]), "name": str(row["name"]),
                         "width_mm": float(row["width_mm"]), "height_mm": float(row["height_mm"]),
                         "fabric_index": int(row["fabric_index"])})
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

    # -- entry points ------------------------------------------------------------
    def handler(self):
        def execute(payload, *, cancel=lambda: False):
            action = (payload or {}).get("action")
            if action == CREATE:
                return self.create(payload, cancel=cancel)
            if action == REOPEN:
                return self.reopen(payload, cancel=cancel)
            return {"status": "precondition_failed", "reason_code": "FIXTURE_ACTION_UNSUPPORTED",
                    "effect_state": "none"}

        return execute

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
        if not any(resolved == Path(root).resolve() or resolved.is_relative_to(Path(root).resolve())
                   for root in self._grant_roots()):
            raise ValueError("FIXTURE_PATH_OUTSIDE_GRANT")
        if must_exist and not resolved.is_file():
            raise ValueError("FIXTURE_ARTIFACT_MISSING")
        return resolved

    def _api(self, module: str, function: str, args: list[Any]) -> dict[str, Any]:
        return {"kind": "api", "capability_id": f"api.{module}.{function}", "module": module,
                "function": function, "workflow": None, "args": args, "kwargs": {}}

    def _call(self, operation: dict[str, Any], *, preconditions: tuple[str, ...] = (),
              guard: dict[str, Any] | None = None, timeout: float | None = None,
              reason_code: str = "FIXTURE_NATIVE_OUTCOME_UNCONFIRMED") -> Any:
        """One reviewed native call; the decoded return is returned, a non-success raises."""
        result = self.session.call(operation, timeout=timeout or self.timeout,
                                   observed_preconditions=preconditions,
                                   target_preconditions=guard)
        self.operations.append({"capability_id": operation["capability_id"], "result": result})
        if (result.get("transport_state") != "responded" or result.get("api_outcome") != "success"
                or result.get("postcondition_state") not in {"passed", "not_applicable"}
                or result.get("effect_state") not in {"none", "applied"}):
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
        if len(assets) != len(self.fabrics) or any(not asset.is_absolute() or not asset.is_file()
                                                  for asset in assets):
            raise ValueError("FIXTURE_FABRIC_ASSETS_INVALID")
        record: dict[str, Any] = {"action": CREATE, "fixture_ref": ref,
                                  "staging_root": str(Path(payload["staging_root"])),
                                  "filename": filename, "target": str(staging),
                                  "fabric_assets": [{"path": str(asset.resolve()),
                                                     "sha256": sha256_file(asset)}
                                                    for asset in assets]}
        if cancel():
            return {"status": "cancelled", "reason_code": "CANCEL_BEFORE_NATIVE",
                    "effect_state": "none", "job": record}
        with self.session.writer():
            before = self.session.inspect().value
            checkpoint = self.session.checkpoint({"purpose": "owned_fixture_preparation"})
            if checkpoint.get("valid") is not True:
                raise ValueError("FIXTURE_CHECKPOINT_INVALID")
            record["checkpoint"] = {key: checkpoint[key] for key in
                                    ("path", "sha256", "document_id", "effect_state")}
            record["document_before"] = {"document_id": self.session.document_id,
                                         "pattern_count": len(before["patterns"]),
                                         "fabric_count": len(before["fabrics"])}
            added = []
            for asset, declared in zip(assets, self.fabrics):
                index = self._call(self._api("fabric_api", "AddFabric", [str(asset.resolve())]),
                                   preconditions=("owned_fixture_checkpoint",))
                # The kernel checks the exact fabric row (and the catalog digest it was read from)
                # before it renames it: the call is a fabric target, so that is the capsule it gets.
                snapshot = self.session.inspect().value
                material = self._fabric_row(snapshot, index)
                self._call(self._api("fabric_api", "SetFabricNameW", [index, declared["name"]]),
                           preconditions=("target_resolved",),
                           guard=self.session.target_guard({}, snapshot, material),
                           reason_code="FIXTURE_FABRIC_NOT_NAMED")
                added.append({"declared_index": declared["index"], "native_index": index,
                              "name": declared["name"]})
            record["fabrics"] = added
            created = []
            for declared in self.patterns:
                index = self._call(self._creation_operation(declared),
                                   preconditions=("owned_fixture_checkpoint",),
                                   reason_code="FIXTURE_PATTERN_NOT_CREATED")
                snapshot = self.session.inspect().value
                row = self._pattern_row(snapshot, index, reason="FIXTURE_PATTERN_UNRESOLVED")
                self._call(self._api("pattern_api", "SetPatternPieceName", [index, declared["name"]]),
                           preconditions=("target_resolved",),
                           guard=self.session.target_guard(row, snapshot))
                created.append({"declared": declared, "native_index": index})
            record["patterns"] = [{**entry["declared"], "native_index": entry["native_index"]}
                                  for entry in created]
            for entry in created:
                fabric = added[entry["declared"]["fabric_index"]]
                snapshot = self.session.inspect().value
                row = self._pattern_row(snapshot, entry["native_index"],
                                        reason="FIXTURE_PATTERN_UNRESOLVED")
                material = self._fabric_row(snapshot, fabric["native_index"])
                self._call(self._api("fabric_api", "AssignFabricToPattern",
                                     [fabric["native_index"], entry["native_index"], 1]),
                           preconditions=("target_resolved", "colorway_scope_resolved"),
                           guard=self.session.target_guard(row, snapshot, material),
                           reason_code="FIXTURE_FABRIC_NOT_ASSIGNED")
            saved = self.session.save_copy(str(staging))
            if not saved.get("valid"):
                raise ValueError("ARTIFACT_MISSING_OR_INVALID")
            return self._finish_create(record, staging, cancel=cancel)

    def _finish_create(self, record: dict[str, Any], staging: Path, *,
                       cancel=lambda: False) -> dict[str, Any]:
        """Save identity, reopen of the saved artifact and the readback comparison."""
        saved_sha256 = sha256_file(staging)
        record["artifact"] = {"path": str(staging), "sha256": saved_sha256,
                              "size": staging.stat().st_size}
        reopened = self._reopen(staging, operation_context="fixture_reopen")
        record["reopen"] = reopened
        readback = self.session.inspect().value
        record["readback"] = self._readback_facts(readback)
        record["source_sha256_after_reopen"] = sha256_file(staging)
        checks = self._checks(record, expect=None)
        record["checks"] = checks
        failed = sorted(name for name, value in checks.items() if value is not True)
        status = "ok" if not failed else "failed"
        return {"status": status, "reason_code": None if not failed else "FIXTURE_READBACK_FAILED",
                "effect_state": "applied", "postcondition_state": "passed" if not failed else "failed",
                "mutations": len(self.operations), "phase": "verified_targets",
                "job_id": None, "fixture": record, "failed_checks": failed,
                "steps": self._step_facts(), "operations": self.operations,
                "native_started": bool(self.operations)}

    # -- reopen readback ---------------------------------------------------------
    def reopen(self, payload: Mapping[str, Any], *, cancel=lambda: False) -> dict[str, Any]:
        fields = {"action", "fixture_ref", "path", "expect"}
        if set(payload) != fields:
            raise ValueError("FIXTURE_PAYLOAD_FIELDS_INVALID")
        from ..policy.fixture_refs import validate_fixture_ref

        ref = validate_fixture_ref(payload["fixture_ref"])
        path = self._owned_target(payload["path"], must_exist=True)
        expect = payload["expect"]
        if (not isinstance(expect, Mapping) or set(expect) != {"patterns", "unassigned_fabrics"}
                or not isinstance(expect["patterns"], list)
                or not isinstance(expect["unassigned_fabrics"], list)):
            raise ValueError("FIXTURE_EXPECTATION_FIELDS_INVALID")
        for row in expect["patterns"]:
            if not isinstance(row, Mapping) or set(row) != {"name", "fabric_name"}:
                raise ValueError("FIXTURE_EXPECTATION_FIELDS_INVALID")
        record: dict[str, Any] = {"action": REOPEN, "fixture_ref": ref, "path": str(path),
                                  "expect": json.loads(json.dumps(expect)),
                                  "sha256": sha256_file(path)}
        if cancel():
            return {"status": "cancelled", "reason_code": "CANCEL_BEFORE_NATIVE",
                    "effect_state": "none", "job": record}
        with self.session.writer():
            record["reopen"] = self._reopen(path, operation_context="readback_reopen")
            readback = self.session.inspect().value
            record["readback"] = self._readback_facts(readback)
            record["sha256_after_reopen"] = sha256_file(path)
        checks = self._checks(record, expect=dict(expect))
        record["checks"] = checks
        failed = sorted(name for name, value in checks.items() if value is not True)
        return {"status": "ok" if not failed else "failed",
                "reason_code": None if not failed else "FIXTURE_READBACK_FAILED",
                "effect_state": "applied", "postcondition_state": "passed" if not failed else "failed",
                "mutations": len(self.operations), "phase": "verified_targets",
                "job_id": None, "fixture": record, "failed_checks": failed,
                "steps": self._step_facts(), "operations": self.operations,
                "native_started": bool(self.operations)}

    def _reopen(self, path: Path, *, operation_context: str) -> dict[str, Any]:
        """Import one owned .zprj under the broker's own restore grant and read it back."""
        from ..adapters.project import compile_open_project
        from ..broker.worker import issue_job_restore_grant

        # Observe once, then capture the document identity from that same observation: inspecting
        # the scene can re-bind the document session (a saved copy is a new artifact), and a
        # checkpoint built from the identity before the observation then no longer matches the
        # observation the grant is bound to - which refused this reopen with
        # RESTORE_GRANT_DOCUMENT_MISMATCH (measured 2026-09-23).
        self.session.inspect()
        document_id = self.session.document_id
        document_generation = int(self.session.document_generation)
        checkpoint = {"path": str(path), "sha256": sha256_file(path),
                      "document_id": document_id,
                      "instance": self.session.instance.to_dict()}
        context = getattr(self.session.bridge, "job_context", None) or {}
        self.session.bridge.restore_grant = issue_job_restore_grant(
            {"checkpoint": checkpoint,
             "snapshot": {"document_id": document_id,
                          "instance": self.session.instance.to_dict(),
                          "document_observation": {"document_generation": document_generation}}},
            binding=context, bridge=self.session.bridge)
        scope = self.session.approval_scope(
            {"plan_sha256": digest({"operation": operation_context, "path": str(path)}),
             "output_path": None}, self.session.inspect().value)
        self.session.authorize_restore({"checkpoint": checkpoint, "approval_scope": scope})
        result = self.session.call(compile_open_project(str(path)), internal_restore=True,
                                   observed_preconditions=("project_load_semantics_explicit",
                                                           "checkpoint_valid",
                                                           "import_zprj_codec_registered"))
        self.operations.append({"capability_id": "api.import_api.ImportZprjW", "result": result})
        if (result.get("transport_state") != "responded" or result.get("api_outcome") != "success"
                or result.get("postcondition_state") != "passed"):
            raise ValueError(result.get("reason_code") or "FIXTURE_REOPEN_FAILED")
        self.session._accept_native_project_path(result)
        transition = self.session.record_document_transition("reopen_confirmed",
                                                            observed_path=str(path))
        return {"valid": True, "path": str(path), "sha256": checkpoint["sha256"],
                "grant_id": self.session.bridge.restore_grant["grant_id"],
                "native_return": returned(result), "document_transition": transition}

    # -- observation -------------------------------------------------------------
    def _pattern_row(self, snapshot: Mapping[str, Any], index: int, *, reason: str) -> dict[str, Any]:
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
        patterns = [{"index": row.get("index"), "name": row.get("name"),
                     "fabric_index": row.get("fabric_index")} for row in snapshot["patterns"]]
        fabrics = [{"index": row.get("index"), "name": row.get("name")}
                   for row in snapshot["fabrics"]]
        assigned = {index for row in patterns for index in [row.get("fabric_index")]
                    if isinstance(index, int)}
        return {"document_id": snapshot.get("document_id"),
                "topology_epoch": snapshot.get("topology_epoch"),
                "patterns": patterns, "pattern_count": len(patterns),
                "fabrics": fabrics, "fabric_count": len(fabrics),
                "assigned_fabric_indices": sorted(assigned),
                "unassigned_fabric_indices": sorted(row["index"] for row in fabrics
                                                     if row["index"] not in assigned)}

    def _checks(self, record: Mapping[str, Any], *,
                expect: Mapping[str, Any] | None) -> dict[str, Any]:
        """Measured comparisons; a check is True/False about the readback, never an assumption."""
        readback = record["readback"]
        names = [row["name"] for row in readback["patterns"]]
        fabric_names = [row["name"] for row in readback["fabrics"]]
        checks: dict[str, Any] = {}
        wanted_patterns = ([str(row["name"]) for row in expect["patterns"]] if expect is not None
                           else [entry["name"] for entry in self.patterns])
        checks["declared_patterns_present"] = all(names.count(name) == 1 for name in wanted_patterns)
        wanted_unused = ([str(name) for name in expect["unassigned_fabrics"]] if expect is not None
                         else [self.unused_name])
        checks["declared_fabrics_present"] = all(name in fabric_names for name in wanted_unused)
        before = record.get("sha256") or (record.get("artifact") or {}).get("sha256")
        after = record.get("sha256_after_reopen") or record.get("source_sha256_after_reopen")
        checks["source_unchanged"] = bool(before) and before == after
        if expect is None:
            assigned = [row["fabric_index"] for row in readback["patterns"]]
            # Declared indices are the fixture's own numbering; the native catalog may already hold
            # entries (MD keeps a default fabric), so every comparison uses the native indices this
            # job observed when it added each declared fabric.
            native = {entry["declared_index"]: entry["native_index"] for entry in record["fabrics"]}
            wanted = {native[entry["fabric_index"]] for entry in self.patterns}
            checks["two_distinct_fabrics_assigned"] = (len(assigned) == 2
                                                        and len(set(assigned)) == 2
                                                        and set(assigned) == wanted)
            unused_index = native[self.unused["index"]]
            checks["unused_fabric_unassigned"] = (unused_index in readback["unassigned_fabric_indices"]
                                                   and unused_index not in assigned)
            checks["declared_fabric_catalog_complete"] = all(
                str(entry["name"]) in fabric_names for entry in self.fabrics)
        else:
            expected_pairs = [(str(row["name"]), str(row["fabric_name"])) for row
                              in expect["patterns"]]
            observed = {str(row["name"]): row["fabric_index"] for row in readback["patterns"]}
            by_index = {row["index"]: str(row["name"]) for row in readback["fabrics"]}
            checks["expected_fabric_assignments"] = all(
                observed.get(name) is not None and by_index.get(observed[name]) == fabric_name
                for name, fabric_name in expected_pairs)
        return checks

    def _step_facts(self) -> list[dict[str, Any]]:
        return [{"capability_id": call["capability_id"],
                 "api_outcome": call["result"].get("api_outcome"),
                 "postcondition_state": call["result"].get("postcondition_state"),
                 "effect_state": call["result"].get("effect_state"),
                 "request_id": call["result"].get("request_id"),
                 "native_started": call["result"].get("native_started")}
                for call in self.operations]

    def _creation_operation(self, declared: Mapping[str, Any]) -> dict[str, Any]:
        """The compiled pattern spec's own creation call: 100x150 mm in the native unit."""
        from ..adapters.pattern import PatternSpec, compile_pattern
        from ..geometry.model import contour_from_points

        width, height = declared["width_mm"], declared["height_mm"]
        contour = contour_from_points([(0.0, 0.0), (width, 0.0), (width, height), (0.0, height)],
                                      unit=self.native_unit, closed=True)
        spec = PatternSpec(declared["id"], declared["name"], contour, ())
        compiled = compile_pattern(spec, native_unit=self.native_unit)
        return compiled.creation_operation()


def _snapshot_for_grant(session) -> dict[str, Any]:
    """The document observation a restore grant is bound to (generation, instance, document)."""
    observed = session.inspect().value
    return {"document_id": session.document_id, "instance": session.instance.to_dict(),
            "document_observation": {"document_generation": int(session.document_generation)}}


def returned(result: Mapping[str, Any]) -> Any:
    """The decoded native return of one settled call (never the raw transport envelope)."""
    raw = result.get("result")
    if isinstance(raw, dict) and "$codec" in raw:
        raw = NativeCodec().decode(raw)
    if isinstance(raw, dict) and "native_return" in raw:
        return raw["native_return"]
    return raw
