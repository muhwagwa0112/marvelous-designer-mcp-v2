"""Offline structural boundaries for the reviewed canvas gesture; no desktop execution."""

from __future__ import annotations

import builtins
import uuid

import pytest

from marvd_mcp import ui_worker

CONDITIONS = {
    "viewport": "3D View",
    "zoom": 1.25,
    "tool_mode": "Edit Pattern",
    "target": "pattern-0",
}


def _identity():
    return {
        "pid": 4123,
        "process_created_at": "2026-09-21T00:00:00+00:00",
        "executable_identity": "a" * 64,
        "plugin_session_nonce": str(uuid.uuid4()),
    }


def _gesture(kind="pointer_click", **overrides):
    gesture = {
        "kind": kind,
        "start": [0.25, 0.75],
        "button": "left",
        "conditions": dict(CONDITIONS),
    }
    if kind == "pointer_drag":
        gesture.update({"end": [0.5, 0.6], "duration": 0.25})
    gesture.update(overrides)
    return gesture


def _payload(**overrides):
    payload = {
        "action": "reviewed_pointer",
        "request_id": str(uuid.uuid4()),
        "instance": _identity(),
        "owner_hwnd": 123,
        "timeout": 8.0,
        "bootstrap": None,
        "reviewed_pointer": _gesture(),
    }
    payload.update(overrides)
    return payload


def test_validator_normalises_the_declared_gesture():
    result = ui_worker.validate_reviewed_pointer_gesture(_gesture())
    assert result["kind"] == "pointer_click" and result["button"] == "left"
    assert result["start"] == [0.25, 0.75]
    assert result["conditions"] == CONDITIONS
    drag = ui_worker.validate_reviewed_pointer_gesture(_gesture("pointer_drag"))
    assert drag["end"] == [0.5, 0.6] and drag["duration"] == 0.25
    assert (
        ui_worker.validate_reviewed_pointer_gesture(
            _gesture("pointer_drag", duration=None if False else 0.0)
        )["duration"]
        == 0.0
    )


INVALID_GESTURES = [
    None,
    [],
    "click",
    {"kind": "pointer_click"},
    _gesture(button="wheel"),
    _gesture(button="left", extra=1),
    _gesture(start=[1.2, 0.5]),
    _gesture(start=[-0.1, 0.5]),
    _gesture(start=[0.5]),
    _gesture(start=[0.5, 0.5, 0.5]),
    _gesture(start=["0.5", "0.5"]),
    _gesture(start=[True, False]),
    _gesture(start=[0.5, float("nan")]),
    _gesture(conditions={}),
    _gesture(conditions={"viewport": "3D"}),
    _gesture(conditions={**CONDITIONS, "zoom": 0.0}),
    _gesture(conditions={**CONDITIONS, "zoom": 1000.0}),
    _gesture(conditions={**CONDITIONS, "viewport": "  "}),
    _gesture(conditions={**CONDITIONS, "target": "x" * 257}),
    _gesture("pointer_drag", duration=2.5),
    _gesture("pointer_drag", duration=-0.1),
    _gesture("pointer_drag", end=[1.5, 0.5]),
    {**_gesture("pointer_drag"), "end": None},
    {**_gesture(), "end": [0.5, 0.5]},
]


@pytest.mark.parametrize("gesture", INVALID_GESTURES)
def test_validator_rejects_arbitrary_or_out_of_range_gestures(gesture):
    with pytest.raises(ValueError):
        ui_worker.validate_reviewed_pointer_gesture(gesture)


def test_mapping_is_a_normalized_fraction_of_the_reported_client_rect():
    assert ui_worker.map_pointer_point((100, 200, 11, 21), [0.0, 0.0]) == (100, 200)
    assert ui_worker.map_pointer_point((100, 200, 11, 21), [0.0, 1.0]) == (100, 220)
    assert ui_worker.map_pointer_point((100, 200, 11, 21), [1.0, 1.0]) == (110, 220)
    assert ui_worker.map_pointer_point((0, 0, 2, 2), [0.5, 0.5]) == (1, 1)
    assert ui_worker.map_pointer_point((100, 200, 11, 21), [0.5, 0.5]) == (106, 210)
    assert ui_worker.map_pointer_point((0, 0, 10, 10), [0.25, 0.75]) == (2, 8)
    with pytest.raises(ui_worker.UIWorkerError, match="UI_CLIENT_RECT_INVALID"):
        ui_worker.map_pointer_point((10, 10, 0, 5), [0.5, 0.5])


def test_envelope_accepts_the_pointer_action_and_rejects_overrides():
    ui_worker._validate_worker_payload(_payload())
    for override in (
        {"reviewed_menu": {"menu_path": [["File"]]}},
        {"coordinates": [1, 2]},
        {"args": {"code": "arbitrary"}},
        {"selector": {"automation_id": "x"}},
        {"reviewed_pointer": {"kind": "click"}},
    ):
        with pytest.raises(ValueError):
            ui_worker._validate_worker_payload(_payload(**override))
    for action in ("dispatcher", "bootstrap", "reviewed_menu", "reviewed_control"):
        payload = _payload(action=action)
        with pytest.raises(ValueError):
            ui_worker._validate_worker_payload(payload)


def test_client_validates_gesture_and_request_before_spawning(monkeypatch):
    calls = []

    def fake_run(self, action, request_id, timeout=None, **envelopes):
        calls.append((action, timeout, envelopes))
        return {"request_id": request_id}

    monkeypatch.setattr(ui_worker.UIWorkerClient, "_run", fake_run)
    client = ui_worker.UIWorkerClient(instance=_identity(), owner_hwnd=77)
    client.invoke_reviewed_pointer(str(uuid.uuid4()), gesture=_gesture())
    assert calls and calls[0][0] == "reviewed_pointer"
    assert calls[0][2]["reviewed_pointer"]["kind"] == "pointer_click"
    with pytest.raises(ValueError):
        client.invoke_reviewed_pointer("not-a-uuid", gesture=_gesture())
    with pytest.raises(ValueError):
        client.invoke_reviewed_pointer(str(uuid.uuid4()), gesture=_gesture(button="wheel"))
    with pytest.raises(ValueError):
        client.invoke_reviewed_pointer(str(uuid.uuid4()), gesture=_gesture(), timeout=31)


def test_pointer_validation_loads_no_windows_dependency(monkeypatch):
    original_import = builtins.__import__

    def guarded_import(name, *args, **kwargs):
        if name in {"ctypes", "pywinauto"}:
            pytest.fail("Gesture validation loaded a Windows dependency")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", guarded_import)
    ui_worker.validate_reviewed_pointer_gesture(_gesture())
    ui_worker._validate_worker_payload(_payload())


def _pointer_profile(**overrides):
    profile = {
        "name": "ui.canvas.pointer",
        "profile": "canvas-pointer-1",
        "route": "ui",
        "binding": {
            "contract_sha256": "a" * 64,
            "runtime_fingerprint": "b" * 64,
            "effects": ["scene_write"],
            "workflow": "ui.canvas.pointer",
        },
        "argument_types": {"x": "float", "y": "float"},
        "postcondition": "pointer_observed",
        "ui_action": "pointer_click",
        "selector": {"conditions": dict(CONDITIONS)},
        "ui_constants": {"button": "left"},
        "dialog_classification": "none",
    }
    profile.update(overrides)
    return {"contract": profile}


def test_gesture_comes_from_the_installed_contract_not_the_caller():
    from marvd_mcp.adapters.advanced import AdvancedContract
    from marvd_mcp.advanced_runtime import pointer_gesture

    contract = AdvancedContract(**_pointer_profile()["contract"])
    assert pointer_gesture(contract, {"x": 0.4, "y": 0.6}) == {
        "kind": "pointer_click",
        "start": [0.4, 0.6],
        "button": "left",
        "conditions": CONDITIONS,
    }
    with pytest.raises(ValueError):
        pointer_gesture(contract, {"x": 1.4, "y": 0.6})
    drag_profile = _pointer_profile(
        ui_action="pointer_drag",
        argument_types={"x": "float", "y": "float", "end_x": "float", "end_y": "float"},
        ui_constants={"button": "left", "duration": 0.3},
    )
    drag = AdvancedContract(**drag_profile["contract"])
    gesture = pointer_gesture(drag, {"x": 0.1, "y": 0.1, "end_x": 0.9, "end_y": 0.9})
    assert gesture["end"] == [0.9, 0.9] and gesture["duration"] == 0.3


@pytest.mark.parametrize(
    "overrides",
    [
        {"selector": {"conditions": {"viewport": "3D"}}},
        {"selector": {"conditions": {**CONDITIONS, "zoom": 0.0}}},
        {"argument_types": {"x": "float", "y": "float", "z": "float"}},
        {"argument_types": {"x": "int", "y": "float"}},
        {"ui_constants": {"button": "left", "color": "red"}},
        {"ui_action": "pointer_drag"},
    ],
)
def test_malformed_pointer_profile_is_refused_as_installer_owned(overrides):
    from marvd_mcp.advanced_runtime import build_advanced_handler

    with pytest.raises(ValueError) as error:
        build_advanced_handler(object(), "canvas-pointer-1", _pointer_profile(**overrides))
    # Both the installed-shape gate and the shared gesture validator fail closed here.
    assert "ADVANCED_UI_PROFILE_UNSUPPORTED" in str(
        error.value
    ) or "Invalid reviewed pointer conditions" in str(error.value)


def test_well_formed_pointer_profile_passes_the_installed_shape_check():
    from marvd_mcp.advanced_runtime import build_advanced_handler

    with pytest.raises(Exception) as error:
        build_advanced_handler(object(), "canvas-pointer-1", _pointer_profile())
    assert "ADVANCED_UI_PROFILE_UNSUPPORTED" not in str(error.value)


@pytest.mark.parametrize(
    "measurements",
    [
        {},
        {"pixel_changed": True},
        {"selector_present": True},
        {"pixel_changed": True, "selector_present": True, "screenshot": "x"},
    ],
)
def test_screenshot_or_selector_alone_is_not_action_evidence(measurements):
    from marvd_mcp.adapters.advanced import semantic_measurement_covers_target

    assert semantic_measurement_covers_target(measurements) is False


@pytest.mark.parametrize(
    "measurements",
    [
        {"panel_present": True},
        {"trim_count": 12},
        {"pixel_changed": True, "cache_frames": [0, 1]},
    ],
)
def test_named_target_measurement_is_required_and_sufficient(measurements):
    from marvd_mcp.adapters.advanced import semantic_measurement_covers_target

    assert semantic_measurement_covers_target(measurements) is True


DIALOG = {"title": "Trim Library", "control_type": "Window"}
CONFIRM = {"automation_id": "ControlPanel.okButton", "control_type": "Button"}


def test_dialog_validator_accepts_one_reviewed_modal_and_confirm():
    assert ui_worker.validate_reviewed_dialog(DIALOG, CONFIRM) == {
        "dialog": DIALOG,
        "confirm": CONFIRM,
    }


INVALID_DIALOGS = [
    (None, CONFIRM),
    (DIALOG, None),
    ({}, CONFIRM),
    (DIALOG, {}),
    ({"title": "Trim Library"}, CONFIRM),
    ({"title": "Trim Library", "control_type": "Button"}, CONFIRM),
    ({"title": "  ", "control_type": "Window"}, CONFIRM),
    ({"title": "Trim Library", "control_type": "Window"}, {"automation_id": "x"}),
    (
        {"title": "Trim Library", "control_type": "Window"},
        {"automation_id": "x", "control_type": "Edit"},
    ),
    (
        {"title": "Trim Library", "control_type": "Window"},
        {"automation_id": " ", "control_type": "Button"},
    ),
    ({"title": "Trim Library", "control_type": "Window", "extra": 1}, CONFIRM),
]


@pytest.mark.parametrize("dialog,confirm", INVALID_DIALOGS)
def test_dialog_validator_refuses_arbitrary_or_credential_shaped_input(dialog, confirm):
    with pytest.raises(ValueError):
        ui_worker.validate_reviewed_dialog(dialog, confirm)


def test_dialog_envelope_is_action_scoped():
    payload = _payload(action="reviewed_dialog", reviewed_dialog=DIALOG, reviewed_confirm=CONFIRM)
    payload.pop("reviewed_pointer")
    ui_worker._validate_worker_payload(payload)
    for override in (
        {"reviewed_pointer": _gesture()},
        {"reviewed_menu": {"menu_path": [["File"]]}},
    ):
        broken = dict(payload)
        broken.update(override)
        with pytest.raises(ValueError):
            ui_worker._validate_worker_payload(broken)
    for action in ("dispatcher", "reviewed_pointer"):
        with pytest.raises(ValueError):
            ui_worker._validate_worker_payload(
                _payload(action=action, reviewed_dialog=DIALOG, reviewed_confirm=CONFIRM)
            )


def test_dialog_client_validates_before_spawning(monkeypatch):
    calls = []

    def fake_run(self, action, request_id, timeout=None, **envelopes):
        calls.append((action, envelopes))
        return {"request_id": request_id}

    monkeypatch.setattr(ui_worker.UIWorkerClient, "_run", fake_run)
    client = ui_worker.UIWorkerClient(instance=_identity(), owner_hwnd=77)
    client.invoke_reviewed_dialog(str(uuid.uuid4()), dialog=DIALOG, confirm=CONFIRM)
    assert calls[0][0] == "reviewed_dialog"
    assert calls[0][1]["reviewed_dialog"] == DIALOG and calls[0][1]["reviewed_confirm"] == CONFIRM
    with pytest.raises(ValueError):
        client.invoke_reviewed_dialog("bad-uuid", dialog=DIALOG, confirm=CONFIRM)
    with pytest.raises(ValueError):
        client.invoke_reviewed_dialog(
            str(uuid.uuid4()), dialog=DIALOG, confirm={"automation_id": "x", "control_type": "Edit"}
        )


def test_dialog_confirm_profile_requires_the_reviewed_classification():
    from marvd_mcp.adapters.advanced import AdvancedContract
    from marvd_mcp.advanced_runtime import build_advanced_handler

    profile = _pointer_profile(
        ui_action="dialog_confirm",
        selector={"dialog_confirm": dict(DIALOG), "confirm": dict(CONFIRM)},
        argument_types={},
        ui_constants={},
        dialog_classification="reviewed_noncredential",
    )["contract"]
    with pytest.raises(Exception) as error:
        build_advanced_handler(object(), "canvas-pointer-1", {"contract": profile})
    assert "ADVANCED_UI_PROFILE_UNSUPPORTED" not in str(error.value)
    profile["dialog_classification"] = "authentication"
    with pytest.raises(ValueError, match="DIALOG_CONFIRM_CLASSIFICATION_REQUIRED"):
        AdvancedContract(**profile)
    profile["dialog_classification"] = "reviewed_noncredential"
    profile["selector"] = {"confirm": dict(CONFIRM)}
    with pytest.raises(Exception) as error:
        build_advanced_handler(object(), "canvas-pointer-1", {"contract": profile})
    assert "ADVANCED_UI_PROFILE_UNSUPPORTED" in str(error.value)
