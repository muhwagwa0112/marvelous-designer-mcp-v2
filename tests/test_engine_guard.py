from __future__ import annotations

import pytest

from marvd_mcp.bootstrap import create_offline_runtime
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
        readback = None
        if operation.workflow in {"open_project", "new_project"}:
            readback = {
                "status": "ok",
                "native_started": True,
                "changed": True,
                "effect_state": "applied",
                "postcondition_state": "passed",
                "success_scope": (
                    "opened_project_path_readback"
                    if operation.workflow == "open_project"
                    else "empty_scene_and_project_path_readback"
                ),
            }
        return {
            "status": "ok",
            "request_id": "fake",
            "capability_id": operation.capability_id,
            "route": "python_api",
            "changed": True,
            "result": readback,
            "artifacts": [],
            "evidence": [],
            "warnings": [],
            "duration_ms": 1,
            "scene_fingerprint": "after",
            "error": None,
        }


@pytest.mark.parametrize(
    ("route", "scope_change"),
    [
        ("workflow", None),
        ("api", None),
        ("api", "before_consume"),
        ("api", "before_authorize"),
        ("rollback", None),
    ],
)
def test_checkpoint_and_mutation_compile_into_one_authoring_intent(
    tmp_path, monkeypatch, route, scope_change
):
    from marvd_mcp.broker import authoring
    from marvd_mcp.broker.store import JobStore
    from marvd_mcp.ipc import DispatcherClient
    from marvd_mcp.shared.codec import digest

    engine = Engine(create_offline_runtime(state_root=tmp_path / "runtime"))
    engine.confirmations = ConfirmationStore(tmp_path / "confirmations.json", secret=b"a" * 32)
    engine.context.mode = "windows_legacy"
    dispatcher = DispatcherClient(
        lambda request: pytest.fail("native input forbidden"),
        secret=b"synthetic-authoring-secret-bytes!!",
        pid=4321,
        requests_dir=tmp_path / "native-requests",
        responses_dir=tmp_path / "native-responses",
    )
    monkeypatch.setattr(engine, "_dispatcher", lambda pid: dispatcher)
    monkeypatch.setattr(
        engine,
        "_automatic_checkpoint",
        lambda *a: pytest.fail("checkpoint must be in the same authoring plan"),
    )
    observed = {
        "instance": {"pid": 4321, "process_start_time": 1, "plugin_session_nonce": "synthetic"},
        "document_id": "doc",
        "document_epoch": 3,
        "plugin_generation": "synthetic",
        "scene": {"version": "synthetic"},
    }
    monkeypatch.setattr(authoring, "observe_authoring", lambda *a: observed)
    submissions = []

    class Broker:
        root = tmp_path / "broker"

        def request(self, op, arguments):
            assert op == "authoring_submit"
            submissions.append(arguments)
            value = JobStore(self.root).submit_intent(
                arguments["kind"],
                arguments["request"],
                intent_id=arguments["request"]["intent_id"],
                payload_sha256=arguments["payload_sha256"],
            )
            return {"status": "submitted", "job_id": value["job_id"]}

    monkeypatch.setattr("marvd_mcp.broker.client.BrokerClient", Broker)
    if route == "rollback":
        engine.transactions = TransactionStore(tmp_path / "transactions.json")
        checkpoint = tmp_path / "checkpoint.zprj"
        checkpoint.write_bytes(b"synthetic checkpoint")
        transaction = engine.transactions.begin(str(checkpoint), None, target_pid=4321)

        def invoke(**kw):
            return engine.transaction_rollback(
                transaction.id,
                pid=4321,
                **{key: value for key, value in kw.items() if key != "timeout"},
            )

        monkeypatch.setattr(
            engine,
            "_authoring_wait",
            lambda job, root, timeout, as_job: {"status": "submitted", "job_id": job["job_id"]},
        )
    else:
        invoke = (
            (lambda **kw: engine.workflow("new_project", **kw))
            if route == "workflow"
            else (lambda **kw: engine.api_invoke("pattern_api", "DeletePatternPiece", [0], **kw))
        )
    approval = invoke()
    assert approval["status"] == "input_required" and submissions == []
    assert approval["result"]["scope"] == {
        key: observed[key] for key in ("instance", "document_id", "document_epoch")
    }
    if scope_change == "before_consume":
        observed = {**observed, "document_id": "other-doc", "document_epoch": 4}
    elif scope_change == "before_authorize":
        original_consume = engine.confirmations.consume

        def switch_after_consume(*args, **kwargs):
            nonlocal observed
            consumed = original_consume(*args, **kwargs)
            if consumed:
                observed = {**observed, "document_id": "other-doc", "document_epoch": 4}
            return consumed

        monkeypatch.setattr(engine.confirmations, "consume", switch_after_consume)
    result = invoke(confirmation_token=approval["confirmation_token"], timeout=0)
    if scope_change:
        assert result["status"] == "precondition_failed" and submissions == []
        assert result["native_started"] is False and result["effect_state"] == "none"
        assert "SCOPE_CHANGED" in f"{result.get('error')} {result.get('reason_code')}"
        assert not (tmp_path / "authoring-approvals.json").exists()
        assert not dispatcher.requests_dir.exists()
        return
    assert result["status"] == "submitted" and len(submissions) == 1
    request = submissions[0]["request"]
    operations = request["plan"]["operations"]
    if route == "rollback":
        assert len(operations) == 1 and operations[0]["workflow"] == "open_project"
        assert request["approval_receipt"]["capability_id"] == "transaction.rollback"
        assert engine.transactions.get(transaction.id).status != "rolled_back"
    else:
        assert len(operations) == 2 and operations[0]["workflow"] == "checkpoint"
        assert operations[1]["capability_id"] == (
            "workflow.new_project" if route == "workflow" else "api.pattern_api.DeletePatternPiece"
        )
    assert request["approval_receipt"]["approval_basis"] == "consumed_exact_confirmation"
    assert request["approval_receipt"]["plan_sha256"] == digest(request["plan"])
    assert not dispatcher.requests_dir.exists()


def test_scene_replacement_confirms_before_checkpoint_and_dispatch(tmp_path, monkeypatch):
    engine = Engine(create_offline_runtime(state_root=tmp_path))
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
    assert not checkpoints and dispatcher.calls == 0
    result = engine.workflow("new_project", confirmation_token=planned["confirmation_token"])
    assert result["status"] == "ok"
    assert checkpoints == [None] and dispatcher.calls == 1


def test_rollback_uses_its_confirmation_without_a_second_checkpoint(tmp_path, monkeypatch):
    engine = Engine(create_offline_runtime(state_root=tmp_path))
    engine.transactions = TransactionStore(tmp_path / "transactions.json")
    checkpoint = tmp_path / "checkpoint.zprj"
    checkpoint.write_bytes(b"fixture")
    transaction = engine.transactions.begin(str(checkpoint), None)
    dispatcher = FakeDispatcher()
    monkeypatch.setattr(engine, "_dispatcher", lambda pid: dispatcher)

    def unexpected_checkpoint(*args):
        raise AssertionError("Rollback must not create a new checkpoint")

    monkeypatch.setattr(engine, "_automatic_checkpoint", unexpected_checkpoint)
    planned = engine.transaction_rollback(transaction.id)
    assert planned["status"] == "input_required"
    result = engine.transaction_rollback(
        transaction.id, confirmation_token=planned["confirmation_token"]
    )
    assert result["status"] == "ok"
    assert dispatcher.calls == 1 and dispatcher.last_operation.workflow == "open_project"
    assert engine.transactions.get(transaction.id).status == "rolled_back"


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


def test_external_ui_action_without_an_owned_adapter_refuses_before_any_ui_call(tmp_path):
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
    assert result["status"] == "precondition_failed"
    assert result["reason_code"] == "UI_AUTHORING_OWNERSHIP_ADAPTER_UNAVAILABLE"
    assert result["native_started"] is False and result["effect_state"] == "none"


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
