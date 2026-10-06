"""Scripted runner integration only; never evidence of real MD success."""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
from copy import deepcopy
from uuid import uuid4

import pytest

from marvd_mcp.bootstrap import create_offline_runtime
from marvd_mcp.scene import ObservedSnapshot
from marvd_mcp.server import create_server
from marvd_mcp.shared.codec import digest
from marvd_mcp.workflows.runner import WorkflowRunner


class ScriptedRuntime:
    evidence_origin = "scripted"

    def __init__(self):
        self.document_id = str(uuid4())
        self.state = {
            "document_id": self.document_id,
            "topology_epoch": 0,
            "patterns": [
                {
                    "ref": "front",
                    "index": 0,
                    "name": "Front",
                    "fabric_index": 0,
                    "topology_epoch": 0,
                    "resolution": "resolved",
                    "field_errors": {},
                }
            ],
            "fabrics": [
                {
                    "ref": "silk",
                    "index": 1,
                    "name": "Silk",
                    "topology_epoch": 0,
                    "resolution": "resolved",
                }
            ],
        }
        self.checkpoints = 0
        self.calls = []
        self.fail_save = False
        self.fail_readback = False
        self.runner = None

    def new_id(self):
        return str(uuid4())

    def inspect(self):
        return ObservedSnapshot(deepcopy(self.state), self)

    def plan_blockers(self, intent):
        return []

    def approval_scope(self, intent, snapshot):
        return {
            "intent": intent["plan_sha256"],
            "snapshot": digest(snapshot),
            "document_id": self.document_id,
        }

    def authorize(self, scope):
        if scope["document_id"] != self.document_id:
            raise ValueError("APPROVAL_STALE")

    @contextmanager
    def writer(self, record):
        yield

    def checkpoint(self, record):
        self.checkpoints += 1
        return {"valid": True, "fixture_only": True}

    def inspect_target(self, reference):
        row = deepcopy(self.state["patterns"][0])
        if self.fail_readback and self.calls:
            row["name"] = "Different"
        return row

    def inspect_fabric(self, reference):
        return deepcopy(self.state["fabrics"][0])

    def execute_step(self, step, snapshot):
        self.calls.append(deepcopy(step))
        action = step["action"]
        if action["kind"] == "rename":
            self.state["patterns"][0]["name"] = action["name"]
        else:
            self.state["patterns"][0]["fabric_index"] = 1
        return {"api_outcome": "success", "effect_state": "applied", "evidence_origin": "scripted"}

    def save_copy(self, path):
        return {"valid": not self.fail_save, "fixture_only": True}


def edits():
    return [
        {"kind": "rename", "pattern_ref": "front", "name": "Bodice"},
        {
            "kind": "assign_fabric",
            "pattern_ref": "front",
            "fabric_ref": "silk",
            "scope": "current_colorway",
        },
    ]


def prepared(tmp_path):
    backend = ScriptedRuntime()
    runner = WorkflowRunner(backend, tmp_path / "plans", b"s" * 32)
    sealed = runner.seal_plan(edits(), output_path="D:/fixture/result.zprj")
    return backend, runner, sealed


def test_real_runner_advances_readback_before_fabric_and_keeps_one_checkpoint(tmp_path):
    backend, runner, sealed = prepared(tmp_path)
    result = runner.apply_plan(sealed["plan_id"], approval_sha256=sealed["approval_sha256"])
    assert result["status"] == "completed"
    assert result["evidence_origin"] == "scripted"
    assert backend.state["patterns"][0]["name"] == "Bodice"
    assert backend.state["patterns"][0]["fabric_index"] == 1
    assert backend.calls[1]["expected_before"]["name"] == "Bodice"
    assert backend.checkpoints == 1
    with pytest.raises(ValueError, match="ALREADY_CLAIMED"):
        runner.apply_plan(sealed["plan_id"], approval_sha256=sealed["approval_sha256"])
    assert len(backend.calls) == 2


def test_save_failure_preserves_completed_mutations(tmp_path):
    backend, runner, sealed = prepared(tmp_path)
    backend.fail_save = True
    result = runner.apply_plan(sealed["plan_id"], approval_sha256=sealed["approval_sha256"])
    assert result["status"] == "failed"
    assert result["effect_state"] == "partial"
    assert len(result["completed_steps"]) == 2
    assert backend.state["patterns"][0]["name"] == "Bodice"


def test_restore_mismatch_retains_native_receipt_and_cannot_replay(tmp_path):
    backend, runner, sealed = prepared(tmp_path)
    applied = runner.apply_plan(sealed['plan_id'], approval_sha256=sealed['approval_sha256'])
    backend.authorize_restore = lambda record: None
    calls = []
    receipt = {'valid': True, 'result': {'effect_state': 'applied', 'evidence_origin': 'scripted'}}

    def restore(checkpoint):
        calls.append(checkpoint)
        backend.state['fabrics'] = []  # Deliberately reproduce missing catalog data.
        return receipt

    backend.restore = restore
    with pytest.raises(ValueError, match='RESTORE_TARGET_MISMATCH'):
        runner.request_rollback(sealed['plan_id'])
    record = runner.get(sealed['plan_id'])
    assert record['status'] == 'restore_failed'
    assert record['apply_status'] == applied['status'] == 'completed'
    assert record['restore'] == receipt
    assert record['restore_observed_after']['fabrics'] == []
    with pytest.raises(ValueError, match='RESTORE_ALREADY_ATTEMPTED'):
        runner.request_rollback(sealed['plan_id'])
    assert len(calls) == 1


def test_failed_readback_stops_next_mutation(tmp_path):
    backend, runner, sealed = prepared(tmp_path)
    backend.fail_readback = True
    result = runner.apply_plan(sealed["plan_id"], approval_sha256=sealed["approval_sha256"])
    assert result["status"] != "completed"
    assert len(backend.calls) == 1
    assert result["completed_steps"] == []
    assert backend.state["patterns"][0]["fabric_index"] == 0


def test_supplied_snapshot_cannot_be_sealed_and_broad_colorway_is_blocked(tmp_path):
    backend, runner, _ = prepared(tmp_path)
    broad = edits()
    broad[1]["scope"] = "all_linked"
    assert runner.seal_plan(broad)["status"] == "precondition_failed"
    backend.inspect = lambda: ObservedSnapshot(backend.state, object())
    with pytest.raises(ValueError, match="LIVE_SNAPSHOT_REQUIRED"):
        runner.seal_plan(edits())
    assert backend.calls == []


def test_manual_edit_after_sealing_prevents_checkpoint(tmp_path):
    backend, runner, sealed = prepared(tmp_path)
    backend.state["patterns"][0]["name"] = "Manual"
    result = runner.apply_plan(sealed["plan_id"], approval_sha256=sealed["approval_sha256"])
    assert result["reason_code"] == "TARGET_STALE"
    assert backend.checkpoints == 0
    assert backend.calls == []


def test_fabric_replaced_after_rename_stops_before_assignment(tmp_path):
    backend, runner, sealed = prepared(tmp_path)
    original_execute = backend.execute_step

    def execute(step, snapshot):
        result = original_execute(step, snapshot)
        backend.state["fabrics"][0]["name"] = "Different material at reused index"
        return result

    backend.execute_step = execute
    result = runner.apply_plan(sealed["plan_id"], approval_sha256=sealed["approval_sha256"])
    assert result["status"] == "failed"
    assert result["reason_code"] == "FABRIC_TARGET_STALE"
    assert len(backend.calls) == 1
    assert backend.state["patterns"][0]["fabric_index"] == 0


def test_checkpoint_exception_after_file_write_is_unknown_not_none(tmp_path):
    backend, runner, sealed = prepared(tmp_path)
    output = tmp_path / "checkpoint-created.zprj"

    def checkpoint(record):
        output.write_bytes(b"scripted-project")
        raise OSError("scripted stat failure after native export")

    backend.checkpoint = checkpoint
    result = runner.apply_plan(sealed["plan_id"], approval_sha256=sealed["approval_sha256"])
    assert output.is_file()
    assert result["effect_state"] == "unknown"
    assert result["status"] == "unknown_outcome"
    assert backend.calls == []


def test_factory_registers_old_and_new_tools_without_creating_state(tmp_path):
    root = tmp_path / "state-does-not-exist"
    # Old and new tools together form the compat surface; core mode hides them offline.
    server = create_server(create_offline_runtime(root), tool_mode="compat")
    try:
        names = {tool.name for tool in asyncio.run(server.list_tools())}
        assert {
            "md_edit_plan",
            "md_api_invoke",
            "md_pattern_from_image",
            "md_scene_inspect",
            "md_plan_seal",
            "md_plan_apply",
            "md_plan_restore",
        } <= names
        assert not root.exists()
    finally:
        server.close()


def test_verified_readback_advances_opaque_information_for_next_guard(tmp_path):
    backend = ScriptedRuntime()
    backend.state["patterns"][0]["information"] = {"synthetic_derived_label": "Front"}
    runner = WorkflowRunner(backend, tmp_path / "plans", b"s" * 32)
    sealed = runner.seal_plan(edits())
    execute = backend.execute_step

    def native_step(step, snapshot):
        if step["action"]["kind"] == "assign_fabric":
            assert (
                snapshot["patterns"][0]["information"]
                == backend.state["patterns"][0]["information"]
            )
        value = execute(step, snapshot)
        backend.state["patterns"][0]["information"] = {
            "synthetic_derived_label": backend.state["patterns"][0]["name"]
        }
        return value

    backend.execute_step = native_step
    value = runner.apply_plan(sealed["plan_id"], approval_sha256=sealed["approval_sha256"])
    assert value["status"] == "completed"
    assert len(backend.calls) == 2
