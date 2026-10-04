from __future__ import annotations

import pytest

from marvd_mcp.engine import Engine
from marvd_mcp.security import ConfirmationStore
from marvd_mcp.transactions import TransactionStore


class FakeDispatcher:
    def __init__(self):
        self.calls = 0
        self.last_operation = None

    def submit(self, operation, risk, **kwargs):
        self.calls += 1
        self.last_operation = operation
        return {
            "status": "ok",
            "request_id": "fake",
            "capability_id": operation.capability_id,
            "route": "python_api",
            "changed": True,
            "result": None,
            "artifacts": [],
            "evidence": [],
            "warnings": [],
            "duration_ms": 1,
            "scene_fingerprint": "after",
            "error": None,
        }


def test_destructive_confirmation_is_consumed_once_before_dispatch(tmp_path, monkeypatch):
    engine = Engine()
    engine.confirmations = ConfirmationStore(
        path=tmp_path / "confirmations.json",
        secret=b"g" * 32,
    )
    dispatcher = FakeDispatcher()
    monkeypatch.setattr(engine, "_dispatcher", lambda pid: dispatcher)
    monkeypatch.setattr(engine, "_automatic_checkpoint", lambda pid, timeout: {"status": "ok"})

    planned = engine.api_invoke("pattern_api", "DeletePatternPiece", [0], checkpoint=True)
    assert planned["status"] == "input_required"

    executed = engine.api_invoke(
        "pattern_api",
        "DeletePatternPiece",
        [0],
        confirmation_token=planned["confirmation_token"],
        checkpoint=True,
    )
    assert executed["status"] == "ok"
    assert dispatcher.calls == 1


def test_external_ui_action_requires_confirmation_before_any_ui_call(tmp_path, monkeypatch):
    engine = Engine()
    engine.confirmations = ConfirmationStore(
        path=tmp_path / "confirmations.json",
        secret=b"e" * 32,
    )
    monkeypatch.setattr(
        "marvd_mcp.engine.UIAutomation",
        lambda pid: (_ for _ in ()).throw(AssertionError("UI must not be reached")),
    )
    monkeypatch.setattr(
        "marvd_mcp.engine.dependency_status",
        lambda: {"zbrush_goz": {"available": True, "operational": True}},
    )
    result = engine.ui_invoke("ui.goz", "click")
    assert result["status"] == "input_required"
    assert result["confirmation_token"]


def test_goz_runtime_license_precondition_blocks_ui(monkeypatch):
    engine = Engine()
    monkeypatch.setattr(
        "marvd_mcp.engine.UIAutomation",
        lambda pid: (_ for _ in ()).throw(AssertionError("UI must not be reached")),
    )
    monkeypatch.setattr(
        "marvd_mcp.engine.dependency_status",
        lambda: {
            "zbrush_goz": {
                "available": None,
                "operational": False,
                "status": "input_required",
                "reason": "Active Maxon license required",
                "required": "Select the license in Maxon App",
            }
        },
    )

    result = engine.ui_invoke("ui.goz", "click")

    assert result["status"] == "input_required"
    assert result["confirmation_token"] is None
    assert result["confirmation_summary"] == "Select the license in Maxon App"


def test_goz_targets_export_action():
    capability = Engine().registry.get("ui.goz")
    assert capability.selector == {
        "automation_id": "actionExportGoZToZBrush",
        "control_type": "MenuItem",
        "menu_path": ["GoZ"],
        "dialog_confirm": {
            "automation_id": "MVSingleApplication.ExportOBJ.frameDialogButtons.okButton",
            "control_type": "Button",
        },
    }


def test_export_outside_guarded_roots_requires_confirmation(tmp_path):
    engine = Engine()
    engine.confirmations = ConfirmationStore(
        path=tmp_path / "confirmations.json",
        secret=b"p" * 32,
    )
    output = tmp_path / "outside.zprj"
    result = engine.api_invoke(
        "export_api",
        "ExportZPrjW",
        [str(output), False],
        checkpoint=False,
    )
    assert result["status"] == "input_required"
    assert "outside guarded roots" in result["result"]["arguments"]["path_policy_reason"]


def test_relative_export_path_is_rejected_before_dispatch():
    engine = Engine()
    result = engine.api_invoke(
        "export_api",
        "ExportZPrjW",
        ["relative.zprj", False],
        checkpoint=False,
    )
    assert result["status"] == "precondition_failed"
    assert result["error"] == "Output paths must be absolute"


def test_save_workflow_uses_same_output_path_guard(tmp_path):
    engine = Engine()
    engine.confirmations = ConfirmationStore(
        path=tmp_path / "confirmations.json",
        secret=b"w" * 32,
    )
    result = engine.workflow("save_project", {"path": str(tmp_path / "project.zprj")})
    assert result["status"] == "input_required"


def test_deprecated_pattern_size_uses_non_modal_adapter(monkeypatch):
    engine = Engine()
    dispatcher = FakeDispatcher()
    monkeypatch.setattr(engine, "_dispatcher", lambda pid: dispatcher)
    result = engine.api_invoke(
        "pattern_api",
        "GetPatternSize",
        [],
        checkpoint=False,
    )
    assert result["status"] == "ok"
    assert dispatcher.calls == 1
    assert dispatcher.last_operation.function == "GetPatternCount"


def _ui_must_not_be_reached(pid):
    raise AssertionError("UI must not be reached")


def test_snapshot_capability_rejects_input_actions(monkeypatch):
    engine = Engine()
    monkeypatch.setattr("marvd_mcp.engine.UIAutomation", _ui_must_not_be_reached)
    result = engine.ui_invoke("ui.snapshot", "hotkey", arguments={"keys": "^n"})
    assert result["status"] == "precondition_failed"


@pytest.mark.parametrize(
    ("capability_id", "action", "selector"),
    [
        ("ui.canvas.pointer", "pointer_click", None),
        ("ui.toolbar.sculpt", "hotkey", None),
        ("ui.toolbar.sculpt", "click", {"automation_id": "actionDelete", "control_type": "Button"}),
    ],
)
def test_ui_actions_that_can_reach_other_controls_require_confirmation(
    tmp_path, monkeypatch, capability_id, action, selector
):
    engine = Engine()
    engine.confirmations = ConfirmationStore(
        path=tmp_path / "confirmations.json",
        secret=b"u" * 32,
    )
    monkeypatch.setattr("marvd_mcp.engine.UIAutomation", _ui_must_not_be_reached)
    result = engine.ui_invoke(capability_id, action, selector, {"keys": "^n", "x": 0.5, "y": 0.5})
    assert result["status"] == "input_required"
    assert result["result"]["arguments"]["risk_escalation"]


def test_scene_replacing_workflow_requires_confirmation_then_checkpoints(tmp_path, monkeypatch):
    engine = Engine()
    engine.confirmations = ConfirmationStore(
        path=tmp_path / "confirmations.json",
        secret=b"n" * 32,
    )
    engine.transactions = TransactionStore(tmp_path / "transactions.json")
    dispatcher = FakeDispatcher()
    checkpoints = []
    monkeypatch.setattr(engine, "_dispatcher", lambda pid: dispatcher)
    monkeypatch.setattr(
        engine,
        "_automatic_checkpoint",
        lambda pid, timeout: checkpoints.append(pid) or {"status": "ok"},
    )

    planned = engine.workflow("new_project")
    assert planned["status"] == "input_required"
    assert dispatcher.calls == 0

    executed = engine.workflow("new_project", confirmation_token=planned["confirmation_token"])
    assert executed["status"] == "ok"
    assert len(checkpoints) == 1
    assert dispatcher.last_operation.workflow == "new_project"


def test_transaction_rollback_reloads_checkpoint_with_its_own_confirmation(tmp_path, monkeypatch):
    engine = Engine()
    engine.confirmations = ConfirmationStore(
        path=tmp_path / "confirmations.json",
        secret=b"r" * 32,
    )
    engine.transactions = TransactionStore(tmp_path / "transactions.json")
    checkpoint = tmp_path / "checkpoint.zprj"
    checkpoint.write_bytes(b"zprj")
    transaction = engine.transactions.begin(str(checkpoint), None)
    dispatcher = FakeDispatcher()
    monkeypatch.setattr(engine, "_dispatcher", lambda pid: dispatcher)
    monkeypatch.setattr(
        engine,
        "_automatic_checkpoint",
        lambda pid, timeout: pytest.fail("rollback must not checkpoint"),
    )

    planned = engine.transaction_rollback(transaction.id)
    assert planned["status"] == "input_required"

    rolled_back = engine.transaction_rollback(
        transaction.id, confirmation_token=planned["confirmation_token"]
    )
    assert rolled_back["status"] == "ok"
    assert dispatcher.last_operation.workflow == "open_project"
    assert engine.transactions.get(transaction.id).status == "rolled_back"
