"""Server-owned sealed plans with observed state advance and partial-effect retention."""

from __future__ import annotations

from collections.abc import Callable
from copy import deepcopy
from pathlib import Path
from typing import Any

from ..atomic import atomic_write_json, read_json
from ..lock import InterProcessLock
from ..scene.snapshots import ObservedSnapshot, resolve_ref, snapshot_hash
from ..shared.codec import digest, sign, verify
from ..shared.protocol import strict_uuid
from .planner import advance_expected_state, compile_edit_plan_v2


class WorkflowRunner:
    """Backend owns policy, writer, bound calls, real inspection and artifact observation."""

    def __init__(self, backend: Any, root: Path, secret: bytes):
        self.backend = backend
        self.root = Path(root)
        self.secret = secret

    def _path(self, plan_id: str) -> Path:
        return self.root / (strict_uuid(plan_id) + ".json")

    def _save(self, record: dict[str, Any]) -> None:
        record = {key: value for key, value in record.items() if key != "signature"}
        record["signature"] = sign(record, self.secret)
        atomic_write_json(self._path(record["id"]), record)

    def get(self, plan_id: str) -> dict[str, Any]:
        record = read_json(self._path(plan_id))
        if not isinstance(record, dict) or not verify(record, self.secret):
            raise ValueError("SEALED_PLAN_INVALID")
        return record

    def seal_plan(
        self, edits: list[dict[str, Any]], *, output_path: str | None = None
    ) -> dict[str, Any]:
        observed = self.backend.inspect()
        if not isinstance(observed, ObservedSnapshot) or observed.source is not self.backend:
            raise ValueError("LIVE_SNAPSHOT_REQUIRED")
        intent = compile_edit_plan_v2(observed.value, edits, output_path=output_path)
        if any(edit['kind'] == 'resize' for edit in edits):
            observations = self.backend.observe_plan_geometry(edits, observed.value)
            intent = compile_edit_plan_v2(
                observed.value, edits, output_path=output_path, dimension_observations=observations
            )
        blockers = intent["blockers"] + list(self.backend.plan_blockers(intent))
        if blockers:
            return {
                "status": "precondition_failed",
                "blockers": sorted(set(blockers)),
                "intent": intent,
            }
        scope = self.backend.approval_scope(intent, observed.value)
        record = {
            "id": self.backend.new_id(),
            "kind": "sealed_live_plan",
            "schema_version": 2,
            "status": "ready",
            "intent": intent,
            "snapshot": observed.value,
            "approval_scope": scope,
            "approval_sha256": digest(scope),
            "completed_steps": [],
            "effect_state": "none",
            "checkpoint": None,
            "result": None,
            "evidence_origin": self.backend.evidence_origin,
        }
        self._save(record)
        return {
            "status": "ready",
            "plan_id": record["id"],
            "intent": intent,
            "approval_sha256": record["approval_sha256"],
            "approval_scope": scope,
        }

    def _claim(self, plan_id: str) -> dict[str, Any]:
        with InterProcessLock("plans", directory=self.root / "locks"):
            record = self.get(plan_id)
            if record["status"] != "ready":
                raise ValueError("PLAN_ALREADY_CLAIMED: inspect existing outcome; never replay")
            record["status"] = "running"
            self._save(record)
            return record

    def apply_plan(
        self, plan_id: str, *, approval_sha256: str, cancel: Callable[[], bool] | None = None
    ) -> dict[str, Any]:
        """Run a sealed plan. ``cancel`` is sampled only at step boundaries, never mid-call."""
        planned = self.get(plan_id)
        if planned["approval_sha256"] != approval_sha256:
            raise ValueError("APPROVAL_STALE")
        # The digest echo does not grant authority. Backend checks trusted local/client policy.
        self.backend.authorize(planned["approval_scope"])
        record = self._claim(plan_id)
        if cancel is not None and cancel():
            # Nothing native has happened yet: the claim only wrote this plan record.
            record["status"] = "cancelled"
            record["reason_code"] = "CANCEL_BEFORE_NATIVE"
            self._save(record)
            return record
        try:
            with self.backend.writer(record):
                live = self.backend.inspect()
                if (
                    not isinstance(live, ObservedSnapshot)
                    or live.source is not self.backend
                    or snapshot_hash(live.value) != snapshot_hash(record["snapshot"])
                ):
                    raise ValueError("TARGET_STALE")
                current_scope = self.backend.approval_scope(record["intent"], live.value)
                if digest(current_scope) != record["approval_sha256"]:
                    raise ValueError("APPROVAL_STALE")
                for ref, geometry in record['intent'].get('dimension_observations', {}).items():
                    from ..dimension_plan import points_match

                    actual = self.backend.inspect_dimension_target(ref)
                    if not points_match(actual.get('dimension_points'), geometry['points']):
                        raise ValueError('DIMENSION_GEOMETRY_STALE')
                record["phase"] = "checkpoint_pending"
                record["effect_state"] = "unknown"
                self._save(record)
                checkpoint = self.backend.checkpoint(record)
                if not checkpoint.get("valid"):
                    effect = checkpoint.get("effect_state", "unknown")
                    record["effect_state"] = "partial" if effect == "applied" else effect
                    raise ValueError("CHECKPOINT_INVALID")
                record["checkpoint"] = checkpoint
                record["effect_state"] = (
                    "partial"
                    if checkpoint.get("effect_state") in {"applied", "partial"}
                    else checkpoint.get("effect_state", "unknown")
                )
                expected = deepcopy(record["snapshot"])
                for step in record["intent"]["steps"]:
                    if self._path(plan_id).with_suffix(".cancel").exists() or (
                        cancel is not None and cancel()
                    ):
                        record["status"] = "cancelled"
                        break
                    ref = step["action"]["pattern_ref"]
                    before = resolve_ref(expected, ref)
                    dimension_step = step['action']['kind'] == 'move_dimension_point'
                    actual = (
                        self.backend.inspect_dimension_target(ref)
                        if dimension_step
                        else self.backend.inspect_target(ref)
                    )
                    fields = {
                        item.rsplit("/", 1)[-1]
                        for item in step["read_set"]
                        if item.startswith(f"patterns/{ref}/")
                    }
                    if actual.get("index") != before["index"] or any(
                        actual.get(field) != before.get(field) for field in fields
                    ):
                        raise ValueError("TARGET_STALE")
                    if step["action"]["kind"] == "assign_fabric":
                        fabric_ref = step["action"]["fabric_ref"]
                        expected_fabric = resolve_ref(expected, fabric_ref, "fabrics")
                        current_fabric = self.backend.inspect_fabric(fabric_ref)
                        if any(
                            current_fabric.get(field) != expected_fabric.get(field)
                            for field in ("index", "name", "identity_epoch")
                        ):
                            raise ValueError("FABRIC_TARGET_STALE")
                    # Derive later preconditions from observed successful effects, not old names.
                    step = {
                        **step,
                        "expected_before": {field: before.get(field) for field in fields},
                    }
                    record["phase"] = "native_pending"
                    record["active_step"] = step["id"]
                    record["effect_state"] = "unknown"
                    self._save(record)
                    result = (
                        self.backend.execute_dimension_step(step, checkpoint, actual)
                        if dimension_step
                        else self.backend.execute_step(step, expected)
                    )
                    record["last_operation"] = result
                    if result.get("api_outcome") != "success":
                        record["effect_state"] = (
                            "partial"
                            if record["completed_steps"] and result.get("effect_state") == "none"
                            else result.get("effect_state", "unknown")
                        )
                        raise ValueError(result.get("reason_code") or "API_FAILED")
                    readback = (
                        self.backend.inspect_dimension_target(ref)
                        if dimension_step
                        else self.backend.inspect_target(ref)
                    )
                    expected = advance_expected_state(expected, step, readback)
                    record["completed_steps"].append(
                        {"id": step["id"], "result": result, "readback": readback}
                    )
                    record["observed_after"] = deepcopy(expected)
                    record["effect_state"] = "partial"
                    record["phase"] = "step_confirmed"
                    self._save(record)
                else:
                    output = record["intent"]["output_path"]
                    if output:
                        record["phase"] = "save_pending"
                        self._save(record)
                        saved = self.backend.save_copy(output)
                        record["save_result"] = saved
                        if not saved.get("valid"):
                            raise ValueError("ARTIFACT_MISSING_OR_INVALID")
                    record["status"] = "completed"
                    record["effect_state"] = "applied"
                    record["phase"] = "completed"
        except Exception as error:
            record["status"] = (
                "unknown_outcome" if record["effect_state"] == "unknown" else "failed"
            )
            record["reason_code"] = str(error)
            from ..read_failure_diagnostics import failure_fields

            record.update(failure_fields(error))
        self._save(record)
        return record

    def request_cancel(self, plan_id: str) -> dict[str, Any]:
        with InterProcessLock("plans", directory=self.root / "locks"):
            record = self.get(plan_id)
            if record["status"] == "ready":
                record["status"] = "cancelled"
            elif record["status"] == "running":
                record["cancel_requested"] = True
                # Independent marker cannot be lost to a concurrent step receipt write.
                marker = self._path(plan_id).with_suffix(".cancel")
                if not marker.exists():
                    marker.write_bytes(b"cancel_requested\n")
            else:
                raise ValueError("PLAN_TERMINAL")
            self._save(record)
            return record

    def request_rollback(self, plan_id: str) -> dict[str, Any]:
        record = self.get(plan_id)
        if record.get('restore_phase') is not None:
            raise ValueError('RESTORE_ALREADY_ATTEMPTED: inspect recovery; never replay')
        if not record.get("checkpoint") or not record.get("observed_after"):
            raise ValueError("ROLLBACK_STATE_UNOBSERVED")
        self.backend.authorize_restore(record)
        with self.backend.writer(record):
            live = self.backend.inspect()
            if snapshot_hash(live.value) != snapshot_hash(record["observed_after"]):
                raise ValueError("MANUAL_EDIT_CONFLICT")
            with InterProcessLock('plans', directory=self.root / 'locks'):
                current = self.get(plan_id)
                if digest(current) != digest(record):
                    raise ValueError('RESTORE_STATE_CHANGED')
                record['apply_status'] = record['status']
                record['status'] = 'restoring'
                record['restore_phase'] = 'native_pending'
                record['restore_effect_state'] = 'unknown'
                self._save(record)
            try:
                restored = self.backend.restore(record["checkpoint"])
                record['restore'] = restored
                record['restore_phase'] = 'native_returned'
                record['restore_effect_state'] = restored.get('result', {}).get(
                    'effect_state', 'unknown'
                )
                self._save(record)
                if not restored.get("valid"):
                    raise ValueError("RESTORE_POSTCONDITION_FAILED")
                after = self.backend.inspect()
                record['restore_observed_after'] = deepcopy(after.value)
                if restored.get('fabric_catalog') is not None:
                    from ..scene.restoration import compare_restored_snapshot

                    comparison = compare_restored_snapshot(
                        record['snapshot'],
                        after.value,
                        {
                            int(key): value
                            for key, value in restored['fabric_catalog']['index_map'].items()
                        },
                    )
                    comparison['pattern_index_map'] = {
                        str(key): value for key, value in comparison['pattern_index_map'].items()
                    }
                    record['restore_comparison'] = comparison
                    matched = comparison['matches']
                else:
                    matched = snapshot_hash(after.value) == snapshot_hash(record['snapshot'])
                if not matched:
                    raise ValueError("RESTORE_TARGET_MISMATCH")
                record['restore_phase'] = 'verified'
                record["status"] = "rolled_back"
                self._save(record)
                return record
            except Exception as error:
                record['status'] = 'restore_failed'
                record['restore_reason_code'] = str(error)
                self._save(record)
                raise
