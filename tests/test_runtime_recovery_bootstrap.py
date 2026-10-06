"""Offline tests for the bounded UI bootstrap worker protocol."""

from __future__ import annotations

import json
import subprocess

import psutil
import pytest

from marvd_mcp import ui_bootstrap
from marvd_mcp.ui_bootstrap import BootstrapError, invoke_dispatcher, require_matching_state_root


class _Child:
    def __init__(self, lines, *, returncode=0, hang=False, hang_after_kill=False):
        self.output = b"".join(
            json.dumps(line).encode() + b"\n" if isinstance(line, dict) else line for line in lines
        )
        self.returncode = returncode
        self.hang = hang
        self.hang_after_kill = hang_after_kill
        self.killed = False
        self.payloads = []

    def communicate(self, payload=None, timeout=None):
        self.payloads.append(payload)
        if self.hang and not self.killed:
            raise subprocess.TimeoutExpired("worker", timeout)
        if self.killed and self.hang_after_kill:
            raise subprocess.TimeoutExpired("worker", timeout)
        return self.output, None

    def kill(self):
        self.killed = True
        self.returncode = 1


@pytest.fixture
def spawn(monkeypatch):
    state = {}

    def popen(command, **kwargs):
        state["command"] = command
        return state["child"]

    monkeypatch.setattr(ui_bootstrap.subprocess, "Popen", popen)
    return state


def _event(stage, request_id="r1", **fields):
    return {"request_id": request_id, "stage": stage, **fields}


def test_completed_worker_returns(spawn):
    spawn["child"] = _Child([_event("dispatch_attempted"), _event("complete")])
    invoke_dispatcher(4242, "r1", timeout=5)
    payload = json.loads(spawn["child"].payloads[0])
    assert payload["pid"] == 4242 and payload["request_id"] == "r1"
    assert 0 < payload["timeout"] <= 5
    assert spawn["command"][-2:] == ["-m", "marvd_mcp.ui_bootstrap"]


def test_failure_before_click_is_known_undelivered(spawn):
    spawn["child"] = _Child([_event("failed", error="LookupError: dialog")], returncode=1)
    with pytest.raises(BootstrapError, match="dialog") as caught:
        invoke_dispatcher(4242, "r1", timeout=5)
    assert caught.value.delivery_uncertain is False


def test_failure_after_click_is_uncertain(spawn):
    spawn["child"] = _Child(
        [_event("dispatch_attempted"), _event("failed", error="x")], returncode=1
    )
    with pytest.raises(BootstrapError) as caught:
        invoke_dispatcher(4242, "r1", timeout=5)
    assert caught.value.delivery_uncertain is True


def test_timeout_kills_only_worker_and_reports_attempt(spawn):
    spawn["child"] = _Child([_event("dispatch_attempted")], hang=True)
    with pytest.raises(BootstrapError, match="timed out") as caught:
        invoke_dispatcher(4242, "r1", timeout=0.01)
    assert spawn["child"].killed is True
    assert caught.value.delivery_uncertain is True


def test_timeout_before_click_is_known_undelivered(spawn):
    spawn["child"] = _Child([], hang=True)
    with pytest.raises(BootstrapError) as caught:
        invoke_dispatcher(4242, "r1", timeout=0.01)
    assert caught.value.delivery_uncertain is False


def test_unkillable_worker_is_uncertain(spawn):
    spawn["child"] = _Child([], hang=True, hang_after_kill=True)
    with pytest.raises(BootstrapError, match="termination") as caught:
        invoke_dispatcher(4242, "r1", timeout=0.01)
    assert caught.value.delivery_uncertain is True


@pytest.mark.parametrize(
    "lines",
    [[_event("complete", request_id="other")], [b"not json\n"], [b"[1]\n"]],
)
def test_uncorrelated_or_corrupt_reply_is_uncertain(spawn, lines):
    spawn["child"] = _Child(lines)
    with pytest.raises(BootstrapError, match="Invalid") as caught:
        invoke_dispatcher(4242, "r1", timeout=5)
    assert caught.value.delivery_uncertain is True


def test_nonzero_exit_without_complete_is_failure(spawn):
    spawn["child"] = _Child([_event("complete")], returncode=3)
    with pytest.raises(BootstrapError):
        invoke_dispatcher(4242, "r1", timeout=5)


@pytest.mark.parametrize("timeout", [0, -1, float("nan"), float("inf"), True])
def test_invalid_deadline_never_spawns(spawn, timeout):
    with pytest.raises(BootstrapError) as caught:
        invoke_dispatcher(4242, "r1", timeout=timeout)
    assert caught.value.delivery_uncertain is False
    assert "command" not in spawn


def test_worker_start_failure_is_known_undelivered(monkeypatch):
    def popen(*args, **kwargs):
        raise OSError("no python")

    monkeypatch.setattr(ui_bootstrap.subprocess, "Popen", popen)
    with pytest.raises(BootstrapError) as caught:
        invoke_dispatcher(4242, "r1", timeout=5)
    assert caught.value.delivery_uncertain is False


class _Process:
    def __init__(self, environment=None, error=None):
        self.environment = environment
        self.error = error

    def __call__(self, pid):
        return self

    def environ(self):
        if self.error is not None:
            raise self.error
        return self.environment


def test_state_root_match_uses_md_environment(monkeypatch, tmp_path):
    root = tmp_path / "MarvD" / "MCP" / "v2"
    monkeypatch.setattr(psutil, "Process", _Process({"localappdata": str(tmp_path)}))
    require_matching_state_root(4242, root)
    monkeypatch.setattr(psutil, "Process", _Process({"MARVD_MCP_STATE": str(tmp_path / "x")}))
    require_matching_state_root(4242, tmp_path / "x")
    with pytest.raises(BootstrapError, match="mismatch") as caught:
        require_matching_state_root(4242, root)
    assert caught.value.delivery_uncertain is False


@pytest.mark.parametrize(
    "process",
    [_Process({}), _Process(error=psutil.AccessDenied(4242))],
)
def test_unknown_md_state_root_refuses_dispatch(monkeypatch, tmp_path, process):
    monkeypatch.setattr(psutil, "Process", process)
    with pytest.raises(BootstrapError) as caught:
        require_matching_state_root(4242, tmp_path)
    assert caught.value.delivery_uncertain is False


def test_timeout_names_the_stuck_uia_stage(spawn):
    spawn["child"] = _Child(
        [_event("lock_wait"), _event("connect"), _event("menu_lookup")], hang=True
    )
    with pytest.raises(
        BootstrapError, match="during menu_lookup.*Bring Marvelous Designer to the front"
    ):
        invoke_dispatcher(4242, "r1", timeout=0.01)


def test_timeout_kills_the_launched_interpreter_too(spawn, monkeypatch):
    """A venv python.exe launcher runs the interpreter as a child; both must die."""

    class _Descendant:
        killed = False

        def kill(self):
            self.killed = True

    descendant = _Descendant()

    class _Process:
        def __init__(self, pid):
            assert pid == 777

        def children(self, recursive=False):
            assert recursive is True
            return [descendant]

    monkeypatch.setattr(psutil, "Process", _Process)
    spawn["child"] = _Child([], hang=True)
    spawn["child"].pid = 777
    with pytest.raises(BootstrapError):
        invoke_dispatcher(4242, "r1", timeout=0.01)
    assert descendant.killed and spawn["child"].killed
