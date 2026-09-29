"""Timeout observability only: fake actions / one sleeping Python child, never MD or UI."""

import faulthandler
import io
import json
import subprocess
import sys
import uuid
from types import SimpleNamespace

import pytest

from marvd_mcp import ui_worker as worker
from marvd_mcp.shared.codec import canonical_bytes


def client(timeout=8):
    return worker.UIWorkerClient(
        instance={
            "pid": 4123,
            "process_created_at": "2026-09-21T00:00:00+00:00",
            "executable_identity": "a" * 64,
            "plugin_session_nonce": str(uuid.uuid4()),
        },
        timeout=timeout,
    )


TRACE = (
    b'MARVD_UI_STAGE menu_roots\nTimeout (0:00:07)!\n'
    b'Thread 0x123 (most recent call first):\n'
    b'  File "C:/private-user/token-material/pywinauto/uia_element_info.py", '
    b'line 269 in _get_elements\n'
    b'  File "C:/private-user/ui_worker.py", line 12 in _worker_main\n'
    b'ValueError: secret-payload\n  password = "secret-payload"\n'
)


def test_timeout_keeps_eight_second_budget_reaps_only_child_and_sanitizes(monkeypatch):
    calls, spawn = [], []

    class Child:
        killed = 0
        returncode = None

        def communicate(self, input=None, timeout=None):
            calls.append(timeout)
            if not self.killed:
                raise subprocess.TimeoutExpired("owned-child", timeout, stderr=TRACE[:30])
            self.returncode = 1
            return b"", TRACE

        def kill(self):
            self.killed += 1

    child = Child()

    def popen(argv, **kwargs):
        spawn.append((argv, kwargs))
        return child

    monkeypatch.setattr(worker.subprocess, "Popen", popen)
    reply = client().invoke_dispatcher(str(uuid.uuid4()))
    assert calls == [8, 1] and child.killed == 1 and len(spawn) == 1
    assert spawn[0][1]["stderr"] == subprocess.PIPE
    assert reply["reason_code"] == "UI_WORKER_TIMEOUT"
    assert reply["trigger_attempted"] is True and reply["transport_state"] == "uncertain"
    assert reply["action_verified"] is False and reply["effect_state"] == "unknown"
    diagnostic = reply["ui_worker_diagnostic"]
    assert diagnostic["authoritative"] is False and diagnostic["stack_observed"]
    assert diagnostic["frames"][0] == {
        "file": "uia_element_info.py",
        "line": 269,
        "function": "_get_elements",
    }
    serialized = json.dumps(diagnostic)
    for forbidden in ("secret-payload", "private-user", "token-material", "password", "ValueError"):
        assert forbidden not in serialized


def test_bounded_stderr_and_frames_never_copy_payload_or_arbitrary_stage():
    raw = (
        b"secret-payload" * 4000
        + b"MARVD_UI_STAGE secret-payload\n"
        + TRACE
        + b'  File "C:/private-user/ui_worker.py", line 99 in check_focus\n' * 100
    )
    diagnostic = worker._stderr_diagnostic(raw)
    assert diagnostic["stderr_bytes"] == len(raw) and diagnostic["stderr_truncated"]
    assert len(diagnostic["frames"]) == worker.MAX_DIAGNOSTIC_FRAMES
    assert diagnostic["stages"] == ["menu_roots"]
    assert len(canonical_bytes(diagnostic)) < worker.MAX_DIAGNOSTIC_STDERR_BYTES
    assert b"secret-payload" not in canonical_bytes(diagnostic)


@pytest.mark.parametrize(
    "exit_code,invalid,reason",
    [(0, False, None), (1, False, "UI_WORKER_FAILED"), (0, True, "UI_WORKER_REPLY_INVALID")],
)
def test_diagnostic_does_not_change_reply_classification(monkeypatch, exit_code, invalid, reason):
    request_id = str(uuid.uuid4())
    original = worker.collect_action_evidence(request_id, None, attempted=True)

    class Child:
        returncode = exit_code

        def communicate(self, input=None, timeout=None):
            assert timeout == 8
            return (b"secret-payload" if invalid else canonical_bytes(original)), TRACE

        def kill(self):
            pytest.fail("completed child must not be killed")

    monkeypatch.setattr(worker.subprocess, "Popen", lambda *a, **k: Child())
    reply = client().invoke_dispatcher(request_id)
    assert reply["reason_code"] == reason and not reply["action_verified"]
    if reason is None:
        assert {k: v for k, v in reply.items() if k != "ui_worker_diagnostic"} == original
    assert "secret-payload" not in json.dumps(reply)


@pytest.mark.parametrize("raw", [None, b"", b"secret-payload: exception only\n"])
def test_absent_trace_never_establishes_input_not_sent(raw):
    diagnostic = worker._stderr_diagnostic(raw)
    assert diagnostic["stack_observed"] is False
    assert diagnostic["input_delivery"] == "unknown" and diagnostic["authoritative"] is False
    assert diagnostic["frames"] == []


@pytest.mark.parametrize("budget,delay", [(8.0, 7.0), (0.1, 0.05)])
def test_dump_scheduled_before_existing_budget_once(budget, delay, monkeypatch):
    scheduled = []
    monkeypatch.setattr(
        faulthandler, "dump_traceback_later", lambda *a, **k: scheduled.append((a, k))
    )
    assert worker._arm_timeout_trace(budget)
    assert scheduled == [((delay,), {"repeat": False, "file": sys.stderr, "exit": False})]
    assert 0 < delay < budget


@pytest.mark.parametrize("fails", [False, True])
@pytest.mark.parametrize("budget", [8, 25, 30])
def test_worker_cancels_trace_after_single_action_on_return_or_error(monkeypatch, fails, budget):
    request_id = str(uuid.uuid4())
    payload = {
        "action": "dispatcher",
        "request_id": request_id,
        "instance": client().instance,
        "owner_hwnd": None,
        "timeout": budget,
        "bootstrap": None,
    }
    output = io.BytesIO()
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(buffer=io.BytesIO(canonical_bytes(payload))))
    monkeypatch.setattr(sys, "stdout", SimpleNamespace(buffer=output))
    scheduled, cancelled, invoked = [], [], []
    monkeypatch.setattr(faulthandler, "dump_traceback_later", lambda *a, **k: scheduled.append(a))
    monkeypatch.setattr(faulthandler, "cancel_dump_traceback_later", lambda: cancelled.append(True))

    def action(value):
        invoked.append(value)
        context = worker._diagnostic_context
        assert context['deadline_ns'] - context['start_ns'] == budget * 1_000_000_000
        if fails:
            raise ValueError("secret-payload")
        return worker.collect_action_evidence(request_id, None, attempted=True)

    monkeypatch.setattr(worker, "invoke_bounded_action", action)
    worker._worker_main()
    assert len(invoked) == 1 and scheduled == [(budget - 1.0,)] and cancelled == [True]
    assert worker._diagnostic_active is False
    assert b"secret-payload" not in output.getvalue()
    reply = json.loads(output.getvalue())
    assert reply["action_verified"] is False
    assert reply["reason_code"] == ("UI_WORKER_UNCERTAIN" if fails else None)


def test_reap_uncertainty_preserves_exception_and_partial_trace(monkeypatch):
    class Child:
        killed = 0

        def communicate(self, input=None, timeout=None):
            raise subprocess.TimeoutExpired("owned-child", timeout, stderr=TRACE)

        def kill(self):
            self.killed += 1

    child = Child()
    monkeypatch.setattr(worker.subprocess, "Popen", lambda *a, **k: child)
    with pytest.raises(worker.UIWorkerError, match="UI_WORKER_REAP_UNCERTAIN") as caught:
        client().invoke_dispatcher(str(uuid.uuid4()))
    assert child.killed == 1 and caught.value.delivery_uncertain is True
    assert caught.value.observation["ui_worker_diagnostic"]["stack_observed"]


def test_trace_failure_cannot_change_action_and_stage_output_is_bounded(monkeypatch, capsys):
    def unavailable(*a, **k):
        raise OSError("secret-payload")

    monkeypatch.setattr(faulthandler, "dump_traceback_later", unavailable)
    monkeypatch.setattr(worker, "_diagnostic_active", True)
    monkeypatch.setattr(worker, "_diagnostic_stage_count", 0)
    assert worker._arm_timeout_trace(8) is False
    for _ in range(100):
        worker._diagnostic_stage("focus")
    worker._diagnostic_stage("secret-payload")
    captured = capsys.readouterr().err
    assert len(captured.splitlines()) == 32 and "secret-payload" not in captured


def test_real_python_child_dump_and_pipe_drain_without_windows_action(monkeypatch):
    real_popen = subprocess.Popen
    children = []
    code = '''import sys,time
from marvd_mcp import ui_worker as w
def blocked(payload):
    sys.stderr.write("secret-payload"*10000); sys.stderr.flush()
    w._diagnostic_stage("menu_roots")
    time.sleep(30)
w.invoke_bounded_action=blocked
w._worker_main()
'''

    def spawn(argv, **kwargs):
        child = real_popen([sys.executable, "-B", "-c", code], **kwargs)
        children.append(child)
        return child

    monkeypatch.setattr(worker.subprocess, "Popen", spawn)
    reply = client(timeout=2).invoke_dispatcher(str(uuid.uuid4()))
    assert len(children) == 1 and children[0].poll() is not None
    assert reply["reason_code"] == "UI_WORKER_TIMEOUT" and not reply["action_verified"]
    diagnostic = reply["ui_worker_diagnostic"]
    assert diagnostic["stderr_truncated"] and diagnostic["stack_observed"]
    assert any(
        frame["file"] == "ui_worker.py" and frame["function"] == "_worker_main"
        for frame in diagnostic["frames"]
    )
    assert b"secret-payload" not in canonical_bytes(diagnostic)
