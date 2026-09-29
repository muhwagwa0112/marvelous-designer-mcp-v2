"""Offline structural boundaries only; no desktop or subprocess execution."""

from __future__ import annotations

import builtins
import uuid

import pytest

from marvd_mcp import ui_worker


def _identity():
    return {
        "pid": 4123,
        "process_created_at": "2026-09-21T00:00:00+00:00",
        "executable_identity": "a" * 64,
        "plugin_session_nonce": str(uuid.uuid4()),
    }


def _payload():
    return {
        "action": "reviewed_menu",
        "request_id": str(uuid.uuid4()),
        "instance": _identity(),
        "owner_hwnd": 123,
        "timeout": 8.0,
        "bootstrap": None,
        "reviewed_menu": {"menu_path": [["File"], ["Export", "내보내기"]]},
    }


INVALID_PATHS = [
    None,
    "File",
    [],
    (),
    [["File"]] * 7,
    ["File"],
    [()],
    [[]],
    [["A", "B", "C", "D", "E"]],
    [[""]],
    [["   "]],
    [[None]],
    [[1]],
    [[True]],
    [["x" * 257]],
    [["File\n"]],
    [["File\x00"]],
    [["File\x7f"]],
    [[{"title": "File"}]],
]


@pytest.mark.parametrize("path", INVALID_PATHS)
def test_public_validator_rejects_invalid_paths(path):
    with pytest.raises(ValueError):
        ui_worker.validate_reviewed_menu_path(path)


def test_public_validator_preserves_exact_titles_and_returns_detached_path():
    path = [[" File ", "파일"], ["Export"]]
    result = ui_worker.validate_reviewed_menu_path(menu_path=path)
    assert result == path
    assert result is not path
    assert all(left is not right for left, right in zip(result, path, strict=False))


@pytest.mark.parametrize("path", INVALID_PATHS)
def test_method_rejects_invalid_path_before_child(monkeypatch, path):
    def forbidden(*args, **kwargs):
        pytest.fail("Invalid structure reached the worker")

    monkeypatch.setattr(ui_worker.UIWorkerClient, "_run", forbidden)
    with pytest.raises(ValueError):
        ui_worker.UIWorkerClient().invoke_reviewed_menu(str(uuid.uuid4()), menu_path=path)


@pytest.mark.parametrize("path", [[["File"]], [["x" * 256, "B", "C", "D"]] * 6])
def test_method_copies_bounded_exact_path_for_trusted_executor(monkeypatch, path):
    captured = {}
    request_id = str(uuid.uuid4())

    def capture(self, action, correlated_id, timeout, **kwargs):
        captured.update(action=action, request_id=correlated_id, timeout=timeout, **kwargs)
        return ui_worker.collect_action_evidence(correlated_id, None, attempted=True)

    monkeypatch.setattr(ui_worker.UIWorkerClient, "_run", capture)
    result = ui_worker.UIWorkerClient(instance=_identity()).invoke_reviewed_menu(
        request_id, menu_path=path, timeout=2
    )
    assert captured == {
        "action": "reviewed_menu",
        "request_id": request_id,
        "timeout": 2,
        "reviewed_menu": {"menu_path": path},
    }
    assert captured["reviewed_menu"]["menu_path"] is not path
    assert all(
        left is not right
        for left, right in zip(captured["reviewed_menu"]["menu_path"], path, strict=False)
    )
    assert result["transport_state"] == "uncertain"
    assert result["api_outcome"] == result["effect_state"] == "unknown"
    assert result["action_verified"] is False


@pytest.mark.parametrize("timeout", [True, False, 0, -1, 31, float("nan"), float("inf"), "2"])
def test_method_rejects_invalid_budget(monkeypatch, timeout):
    def forbidden(*args, **kwargs):
        pytest.fail("Invalid budget reached the worker")

    monkeypatch.setattr(ui_worker.UIWorkerClient, "_run", forbidden)
    with pytest.raises(ValueError):
        ui_worker.UIWorkerClient().invoke_reviewed_menu(
            str(uuid.uuid4()), menu_path=[["File"]], timeout=timeout
        )


def test_reviewed_menu_requires_bound_instance():
    with pytest.raises(ui_worker.UIWorkerError, match="BOOTSTRAP_REQUIRED"):
        ui_worker.UIWorkerClient(4123).invoke_reviewed_menu(str(uuid.uuid4()), menu_path=[["File"]])


@pytest.mark.parametrize("path", INVALID_PATHS)
def test_child_rejects_invalid_path_before_windows_or_dependencies(monkeypatch, path):
    payload = _payload()
    payload["reviewed_menu"]["menu_path"] = path
    original_import = builtins.__import__

    def guarded_import(name, *args, **kwargs):
        if name in {"ctypes", "pywinauto"}:
            pytest.fail("Invalid structure loaded a Windows dependency")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", guarded_import)
    with pytest.raises(ValueError):
        ui_worker.invoke_bounded_action(payload)


@pytest.mark.parametrize(
    "field,value",
    [
        ("bootstrap", {}),
        ("args", {"code": "arbitrary"}),
        ("arguments", {"path": "arbitrary"}),
        ("selector", {"title": "OK"}),
        ("coordinates", [1, 2]),
        ("hotkey", "enter"),
        ("request_id", "invalid"),
        ("owner_hwnd", True),
        ("timeout", False),
        ("timeout", 31),
        ("instance", None),
        ("action", "click"),
    ],
)
def test_child_rejects_envelope_overrides(field, value):
    payload = _payload()
    payload[field] = value
    with pytest.raises(ValueError):
        ui_worker.invoke_bounded_action(payload)


@pytest.mark.parametrize(
    "reviewed",
    [
        None,
        [],
        {},
        {"menu_path": [["File"]], "args": {}},
        {"menu_path": [["File"]], "args": {"confirm": True}},
        {"menu_path": [["File"]], "code": "arbitrary"},
    ],
)
def test_child_rejects_reviewed_payload_extras(reviewed):
    payload = _payload()
    payload["reviewed_menu"] = reviewed
    with pytest.raises(ValueError):
        ui_worker.invoke_bounded_action(payload)


def test_child_requires_reviewed_payload_and_rejects_it_on_other_routes():
    payload = _payload()
    del payload["reviewed_menu"]
    with pytest.raises(ValueError):
        ui_worker.invoke_bounded_action(payload)
    for action in ("bootstrap", "dispatcher", "catalog"):
        payload = _payload()
        payload["action"] = action
        with pytest.raises(ValueError):
            ui_worker.invoke_bounded_action(payload)


def test_schema_accepts_reviewed_and_existing_envelopes_without_ui():
    ui_worker._validate_worker_payload(_payload())
    for action in ("dispatcher", "catalog", "bootstrap"):
        payload = _payload()
        del payload["reviewed_menu"]
        payload["action"] = action
        if action == "bootstrap":
            del payload["instance"]["plugin_session_nonce"]
            payload["bootstrap"] = {
                "process": payload["instance"],
                "challenge": payload["request_id"],
            }
        ui_worker._validate_worker_payload(payload)


@pytest.mark.parametrize(
    "action,selector,arguments",
    [
        ("reviewed_menu", {}, {"menu_path": [["File"]]}),
        ("invoke_reviewed_menu", {}, {"menu_path": [["File"]]}),
        ("click", {"title": "OK"}, {}),
        ("hotkey", {}, {"keys": "enter"}),
        ("invoke_dispatcher", {"menu_path": [["File"]]}, {}),
        ("invoke_dispatcher", {}, {"menu_path": [["File"]]}),
    ],
)
def test_general_invoke_still_rejects_caller_override(action, selector, arguments):
    arguments = {"request_id": str(uuid.uuid4()), **arguments}
    with pytest.raises(ui_worker.UIWorkerError, match="WP14B_ACTION_NOT_APPROVED"):
        ui_worker.UIWorkerClient(instance=_identity()).invoke(action, selector, arguments)


@pytest.mark.parametrize(
    "override", ["args", "arguments", "bootstrap", "selector", "code", "path", "hotkeys"]
)
def test_method_has_no_arbitrary_override_parameters(override):
    with pytest.raises(TypeError):
        ui_worker.UIWorkerClient().invoke_reviewed_menu(
            str(uuid.uuid4()), menu_path=[["File"]], **{override: {"confirm": True}}
        )
