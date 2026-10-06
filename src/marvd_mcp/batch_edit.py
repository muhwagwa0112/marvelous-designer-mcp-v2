"""Bounded authoring setters with durable, never-replayed execution intent."""

from __future__ import annotations

import hashlib
import math
import re
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote

from .atomic import atomic_write_json, canonical_json_bytes, read_json
from .lock import InterProcessLock
from .models import Capability, DispatchOperation, ResultStatus, Risk, Route
from .shared.protocol import positive_seconds
from .shared.pump_protocol import process_start_time

# Positional, single-target, void-returning setters only. No topology changes,
# scene replacement, imports, exports, scripts, selection-wide edits or simulation.
BATCH_EDIT_APIS = {
    ("pattern_api", "SetPatternPieceName"): "name",
    ("pattern_api", "SetPatternLayer"): "layer",
    ("pattern_api", "SetParticleDistanceOfPattern"): "distance",
    # Per-pattern simulation switches used when staging drapes garment by garment.
    ("pattern_api", "SetPatternFreeze"): "flag",
    ("pattern_api", "SetPatternHide3D"): "flag",
    ("pattern_api", "SetPatternStrengthen"): "flag",
    ("fabric_api", "SetFabricName"): "name",
    ("fabric_api", "SetFabricNameW"): "name",
}


def _text(value: Any, label: str, limit: int = 256) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > limit or "\0" in value:
        raise ValueError(f"{label} must be nonempty text of at most {limit} characters")
    return value


def _record_path(engine, batch_id):
    batch_id = _text(batch_id, "batch_id", 128)
    return engine.context.state_root / "batches" / (hashlib.sha256(batch_id.encode()).hexdigest() + ".json")


def _steps(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list) or not 1 <= len(value) <= 64:
        raise ValueError("steps must contain 1 to 64 API edits")
    result = []
    ids = set()
    names = {}
    fields = {"step_id", "module", "function", "args", "expected_name"}
    for step in value:
        if not isinstance(step, dict) or set(step) != fields:
            raise ValueError("Each step requires exactly step_id, module, function, args, expected_name")
        step_id = _text(step["step_id"], "step_id", 64)
        if step_id in ids:
            raise ValueError(f"Duplicate step_id: {step_id}")
        ids.add(step_id)
        module = _text(step["module"], "module", 32)
        function = _text(step["function"], "function", 64)
        kind = BATCH_EDIT_APIS.get((module, function))
        if kind is None:
            raise ValueError(f"API is not permitted in a batch: {module}.{function}")
        args = step["args"]
        if not isinstance(args, list) or len(args) != 2 or type(args[0]) is not int or args[0] < 0:
            raise ValueError(f"{step_id}: args must be [nonnegative index, value]")
        new_value = args[1]
        if kind == "name":
            _text(new_value, f"{step_id} name")
        elif kind == "layer":
            if type(new_value) is not int or not -50 <= new_value <= 50:
                raise ValueError(f"{step_id}: layer must be an integer between -50 and 50")
        elif kind == "flag":
            if type(new_value) is not bool:
                raise ValueError(f"{step_id}: value must be true or false")
        elif type(new_value) not in (int, float) or not 1 <= new_value <= 100 or not math.isfinite(new_value):
            raise ValueError(f"{step_id}: particle distance must be finite and between 1 and 100 mm")
        expected = _text(step["expected_name"], f"{step_id} expected_name")
        target = (module, args[0])
        if target in names and names[target] != expected:
            raise ValueError("Repeated targets must use the same initial expected_name, even after rename")
        names[target] = expected
        result.append({**step, "args": list(args)})
    return result


class _Precondition(Exception):
    pass


class _Batch:
    def __init__(self, engine, path: Path, record: dict, timeout: float, confirmation_token):
        self.engine = engine
        self.path = path
        self.record = record
        self.deadline = time.monotonic() + timeout
        self.confirmation_token = confirmation_token
        self.pid = None
        self.started = None
        self.fingerprint = None
        self.catalogs: dict[str, dict[int, str]] = {}

    def save(self):
        atomic_write_json(self.path, self.record)

    def remaining(self):
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise _Precondition("Batch time budget expired; remaining edits were not dispatched")
        return remaining

    def identity(self):
        if process_start_time(self.pid) != self.started:
            raise _Precondition("Target process identity changed")

    def read(self, workflow):
        self.identity()
        capability = self.engine._workflow_capability(workflow, Risk.READ_ONLY)
        if capability.risk != Risk.READ_ONLY:
            raise _Precondition(f"Preflight workflow is not read-only: {workflow}")
        response = self.engine._dispatch_operation(
            capability,
            DispatchOperation(kind="workflow", capability_id=capability.id, workflow=workflow),
            pid=self.pid, confirmation_token=None, timeout=self.remaining(),
            expected_scene_fingerprint=self.fingerprint,
        )
        if response.get("status") != "ok" or response.get("authenticated_response") is not True:
            raise _Precondition(response.get("error") or f"Authenticated {workflow} read required")
        identity = response.get("target_instance")
        if (not isinstance(identity, dict) or identity.get("pid") != self.pid
                or identity.get("process_start_time") != self.started
                or not identity.get("plugin_session_nonce")):
            raise _Precondition("Authenticated native instance identity is unavailable")
        if self.record.get("target_instance", identity) != identity:
            raise _Precondition("Native plug-in session changed during batch")
        self.record["target_instance"] = identity
        fingerprint = response.get("scene_fingerprint")
        if not isinstance(fingerprint, str) or re.fullmatch(r"[0-9a-f]{64}", fingerprint) is None:
            raise _Precondition("Native scene fingerprint is unavailable")
        if self.fingerprint is not None and self.fingerprint != fingerprint:
            raise _Precondition("Scene changed during batch preflight")
        self.fingerprint = fingerprint
        return response.get("result")

    def catalog(self, module):
        rows = self.read("list_patterns" if module == "pattern_api" else "list_fabrics")
        if not isinstance(rows, list):
            raise _Precondition("Invalid native target catalog")
        catalog = {}
        for row in rows:
            if not isinstance(row, dict) or type(row.get("index")) is not int or row["index"] < 0:
                raise _Precondition("Invalid native target index")
            if row["index"] in catalog:
                raise _Precondition("Ambiguous native target index")
            catalog[row["index"]] = row.get("name")
        return catalog

    def prepare(self):
        steps = self.record["request"]["steps"]
        capabilities = []
        for step in steps:
            capability = self.engine.registry.get(f"api.{step['module']}.{step['function']}")
            if (capability.route != Route.PYTHON_API or capability.risk != Risk.MUTATING
                    or capability.state.value == "unavailable_dependency"
                    or capability.runtime_presence == "absent"
                    or capability.support.value == "unavailable_dependency"):
                raise _Precondition(f"Batch API is not available as a local edit: {capability.id}")
            capabilities.append(capability)
        self.pid = self.engine._dispatcher(self.record["request"]["pid"]).pid
        self.started = process_start_time(self.pid)
        self.record["target_pid"] = self.pid
        self.record["process_start_time"] = self.started
        transaction = self.engine.active_transaction()
        if transaction and (transaction.target_pid != self.pid or transaction.process_start_time != self.started):
            raise _Precondition("Active transaction belongs to a different or unidentified instance")
        self.record["transaction_id"] = transaction.id if transaction else None
        # Probe directly: Engine.workflow(runtime_manifest) also creates a full
        # coverage report, which is unrelated to preparing this batch.
        runtime = self.read("runtime_manifest")
        if not isinstance(runtime, dict) or not isinstance(runtime.get("modules"), dict):
            raise _Precondition("Native API inventory is unavailable")
        for step in steps:
            module = runtime["modules"].get(step["module"], {})
            functions = {item.get("name") for item in module.get("functions", []) if isinstance(item, dict)}
            if module.get("available") is not True or step["function"] not in functions:
                raise _Precondition(f"Native API is absent: {step['module']}.{step['function']}")
        for module in sorted({step["module"] for step in steps}):
            self.catalogs[module] = self.catalog(module)
        for step in steps:
            if self.catalogs[step["module"]].get(step["args"][0]) != step["expected_name"]:
                raise _Precondition(f"{step['step_id']}: target index/name no longer matches")
        guard = self.engine._guard(
            Capability(id="authoring.batch_edit", title="Apply authoring batch", domain="project",
                       route=Route.WORKFLOW, risk=Risk.MUTATING),
            self.record["request"], self.confirmation_token,
        )
        if guard:
            raise _Precondition(guard.get("error") or "Batch guard did not permit execution")
        return capabilities

    def finish(self, state, error=None):
        self.record["state"] = state
        self.record["error"] = error
        if self.record.get("owns_transaction"):
            try:
                transaction = self.engine.transactions.get(self.record["transaction_id"])
                if transaction.status == "active":
                    self.engine.transactions.set_status(
                        transaction.id, "committed" if state == "completed" else "interrupted"
                    )
            except (OSError, ValueError, LookupError, RuntimeError) as problem:
                self.record["transaction_error"] = str(problem)
        self.save()
        return _summary(self.engine, self.record)

    def run(self):
        capabilities = self.prepare()
        self.identity()
        budget = self.remaining()
        self.record["state"] = "checkpoint_started"
        self.save()  # A crash from here must never issue another checkpoint.
        checkpoint = self.engine._automatic_checkpoint(self.pid, budget)
        self.record["checkpoint"] = checkpoint
        if checkpoint.get("status") != "ok" or checkpoint.get("authenticated_response") is not True:
            known_none = checkpoint.get("changed") is False and checkpoint.get("effect_state") == "none"
            return self.finish("failed" if known_none else "unknown", checkpoint.get("error") or "Checkpoint did not complete")
        if checkpoint.get("target_instance") != self.record["target_instance"]:
            return self.finish("unknown", "Native plug-in session changed while checkpointing")
        checkpoint_body = checkpoint.get("result")
        if not isinstance(checkpoint_body, dict) or not checkpoint_body.get("path"):
            return self.finish("unknown", "Checkpoint path is unavailable; no edits dispatched")
        # Saving can change the project's path and hence its fingerprint. Catalogs
        # are still required to match the fully prevalidated identities below.
        fingerprint = checkpoint.get("scene_fingerprint")
        if not isinstance(fingerprint, str) or re.fullmatch(r"[0-9a-f]{64}", fingerprint) is None:
            return self.finish("unknown", "Checkpoint scene fingerprint is unavailable")
        self.fingerprint = fingerprint
        self.record["state"] = "running"
        self.save()
        self.identity()
        active = self.engine.active_transaction()
        if (active.id if active else None) != self.record["transaction_id"]:
            return self.finish("failed", "Active transaction changed while checkpointing")
        if active is None:
            transaction = self.engine.transactions.begin(
                checkpoint_path=checkpoint_body["path"], scene_fingerprint=self.fingerprint,
                target_pid=self.pid, process_start_time=self.started,
            )
            self.record.update(transaction_id=transaction.id, owns_transaction=True)
            self.save()
        for index, (step, capability) in enumerate(zip(self.record["request"]["steps"], capabilities)):
            progress = self.record["steps"][index]
            # Recheck every participating catalog after checkpoint and between
            # edits. Own renames update the expected catalog after their receipt.
            try:
                for module, expected in self.catalogs.items():
                    if self.catalog(module) != expected:
                        raise _Precondition("Target catalog changed after prevalidation")
                active = self.engine.active_transaction()
                if active is None or active.id != self.record["transaction_id"]:
                    raise _Precondition("Active transaction changed during batch")
                self.identity()
                budget = self.remaining()
            except (OSError, ValueError, RuntimeError, LookupError, _Precondition) as error:
                progress.update(state="failed", error=str(error), native_dispatched=False)
                return self.finish("failed", str(error))
            progress["state"] = "executing"
            self.save()  # Write-ahead marker: an interrupted step becomes unknown.
            response = self.engine._dispatch_operation(
                capability,
                DispatchOperation(kind="api", capability_id=capability.id,
                                  module=step["module"], function=step["function"], args=step["args"]),
                pid=self.pid, confirmation_token=self.confirmation_token, timeout=budget,
                expected_scene_fingerprint=self.fingerprint,
            )
            progress["response"] = response
            if (response.get("status") == "ok" and response.get("authenticated_response") is True
                    and response.get("target_instance") == self.record["target_instance"]
                    and response.get("result") is None):
                progress["state"] = "applied"
                progress["success_scope"] = "native_call_returned"
                # The dispatcher computes this in its finally block, after the
                # native call, and signs it with the response. Advance the fence
                # only from that authenticated, same-instance receipt.
                fingerprint = response.get("scene_fingerprint")
                if not isinstance(fingerprint, str) or re.fullmatch(r"[0-9a-f]{64}", fingerprint) is None:
                    progress["error"] = "Setter returned, but its post-operation scene fingerprint is unavailable"
                    return self.finish("failed", progress["error"])
                self.fingerprint = fingerprint
                if BATCH_EDIT_APIS[(step["module"], step["function"])] == "name":
                    self.catalogs[step["module"]][step["args"][0]] = step["args"][1]
                self.save()
            else:
                known_none = response.get("changed") is False and response.get("effect_state") == "none"
                progress["state"] = "failed" if known_none else "unknown"
                progress["error"] = response.get("error") or "Setter did not return an authenticated void result"
                return self.finish(progress["state"], progress["error"])
        return self.finish("completed")


def _summary(engine, record, *, replayed=False):
    state = record["state"]
    steps = []
    for step in record["steps"]:
        response = step.get("response") or {}
        steps.append({
            "step_id": step["step_id"], "state": step["state"],
            "request_id": response.get("request_id"), "error": step.get("error"),
        })
    unknown = state in {"unknown", "checkpoint_started"} or any(
        step["state"] in {"unknown", "executing"} for step in steps
    )
    result = engine._result(
        status=ResultStatus.UNKNOWN_OUTCOME if unknown else ResultStatus.ERROR if state == "failed" else ResultStatus.OK,
        capability_id="authoring.batch_edit", route=Route.WORKFLOW,
        changed=any(step["state"] == "applied" for step in steps), error=record.get("error"),
        result={
            "batch_id": record["batch_id"], "state": state, "steps": steps,
            "applied_count": sum(step["state"] == "applied" for step in steps),
            "failed_count": sum(step["state"] == "failed" for step in steps),
            "not_run_count": sum(step["state"] == "not_run" for step in steps),
            "unknown_count": sum(step["state"] in {"executing", "unknown"} for step in steps),
            "target_pid": record.get("target_pid"), "transaction_id": record.get("transaction_id"),
            "checkpoint": (record.get("checkpoint") or {}).get("result"),
            "checkpoint_request_id": (record.get("checkpoint") or {}).get("request_id"),
            "replayed": replayed,
            "success_scope": "native_calls_returned" if state == "completed" else "progress_observation",
            "record_resource": f"md://batches/{quote(record['batch_id'], safe='')}",
        },
        warnings=[record["transaction_error"]] if record.get("transaction_error") else [],
    )
    result["automatic_retry_allowed"] = False
    result["poll_tool"] = "md_batch_get"
    if unknown:
        result["changed"] = None
    return result


def observe_batch(engine, batch_id, *, details=False):
    """Read only; even an interrupted write-ahead intent is never resumed here."""
    try:
        record = read_json(_record_path(engine, batch_id))
        if not isinstance(record, dict) or record.get("batch_id") != batch_id:
            raise LookupError(f"Unknown authoring batch: {batch_id}")
        response = _summary(engine, record)
        response["capability_id"] = "authoring.batch_get"
        response["observation_only"] = True
        if details:
            response["result"] = record
        return response
    except (OSError, ValueError, LookupError) as error:
        return engine._result(
            status=ResultStatus.PRECONDITION_FAILED,
            capability_id="authoring.batch_get", error=str(error),
        )


def execute_batch(engine, steps, *, batch_id, pid=None, timeout=120.0, confirmation_token=None):
    record = None
    try:
        batch_id = _text(batch_id, "batch_id", 128)
        timeout = positive_seconds(timeout)
        if pid is not None and (type(pid) is not int or pid <= 0):
            raise ValueError("pid must be a positive integer")
        request = {"steps": _steps(steps), "pid": pid}
        digest = hashlib.sha256(canonical_json_bytes(request)).hexdigest()
        path = _record_path(engine, batch_id)
        # Cross-process serialization covers prevalidation, checkpoint and edits.
        # A retry never races another batch owner or reclaims a live step.
        with InterProcessLock("authoring-batch-edit", timeout=0.0, directory=engine.context.state_root / "locks"):
            previous = read_json(path)
            if path.exists():
                if not isinstance(previous, dict):
                    raise ValueError("Invalid persisted batch record; execution is blocked")
                if previous.get("request_hash") != digest or previous.get("batch_id") != batch_id:
                    raise ValueError("BATCH_ID_REUSED: batch_id is already bound to different steps or pid")
                record = previous
                if previous["state"] not in {"completed", "failed", "unknown"}:
                    for step in previous["steps"]:
                        if step["state"] == "executing":
                            step.update(state="unknown", error="Execution interrupted; do not replay")
                    batch = _Batch(engine, path, previous, timeout, confirmation_token)
                    batch.finish("unknown", "Batch owner interrupted; persisted intent will not be replayed")
                return _summary(engine, previous, replayed=True)
            record = {
                "batch_id": batch_id, "request_hash": digest, "request": request,
                "state": "preparing", "steps": [{"step_id": step["step_id"], "state": "not_run"} for step in request["steps"]],
            }
            batch = _Batch(engine, path, record, timeout, confirmation_token)
            batch.save()
            try:
                return batch.run()
            except Exception as error:
                uncertain = record["state"] == "checkpoint_started"
                for step in record["steps"]:
                    if step["state"] == "executing":
                        uncertain = True
                        step.update(state="unknown", error=str(error))
                return batch.finish("unknown" if uncertain else "failed", f"{type(error).__name__}: {error}")
    except (OSError, ValueError, RuntimeError, LookupError) as error:
        if record is not None and (
            record.get("checkpoint") or record["state"] in {"checkpoint_started", "unknown"}
            or any(step["state"] in {"executing", "applied", "unknown"} for step in record["steps"])
        ):
            record.update(state="unknown", error=f"Batch persistence/recovery failed: {error}")
            for step in record["steps"]:
                if step["state"] == "executing":
                    step["state"] = "unknown"
            return _summary(engine, record)
        result = engine._result(
            status=ResultStatus.PRECONDITION_FAILED, capability_id="authoring.batch_edit", error=str(error),
        )
        result["automatic_retry_allowed"] = False
        return result
