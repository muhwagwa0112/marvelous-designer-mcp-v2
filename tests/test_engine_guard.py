from __future__ import annotations

from marvd_mcp.bootstrap import create_offline_runtime
from marvd_mcp.engine import Engine
from marvd_mcp.security import ConfirmationStore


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
    # The UI seam lives on the runtime context (``marvd_mcp.ui.UIAutomation`` is created by the
    # Windows runtime); the guard must short-circuit before that factory is ever used.
    context = create_offline_runtime()
    context.dependencies = lambda: {"zbrush_goz": {"available": True, "operational": True}}
    context.ui_factory = lambda pid: (_ for _ in ()).throw(AssertionError("UI must not be reached"))
    engine = Engine(context)
    engine.confirmations = ConfirmationStore(
        path=tmp_path / "confirmations.json",
        secret=b"e" * 32,
    )
    result = engine.ui_invoke("ui.goz", "click")
    assert result["status"] == "input_required"
    assert result["confirmation_token"]


def test_goz_runtime_license_precondition_blocks_ui(monkeypatch):
    context = create_offline_runtime()
    context.dependencies = lambda: {
            "zbrush_goz": {
                "available": None,
                "operational": False,
                "status": "input_required",
                "reason": "Active Maxon license required",
                "required": "Select the license in Maxon App",
            }
        }
    context.ui_factory = lambda pid: (_ for _ in ()).throw(AssertionError("UI must not be reached"))
    engine = Engine(context)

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
