"""WP14A: bounded UIA subprocess and dispatcher trigger, with no Windows import on load.

UIWorkerClient(pid) is a ui_factory-compatible construction seam. Bind the full
bootstrap identity before use. WP14B general actions deliberately require their
own reviewed adapter; this worker cannot confirm authentication dialogs.
"""

from __future__ import annotations

import contextlib
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import time
import uuid
from collections import deque
from collections.abc import Callable
from pathlib import Path
from typing import Any

PLUGIN_TITLE = "MarvD MCP Dispatcher v3"

MAX_DIAGNOSTIC_STDERR_BYTES = 16384
MAX_DIAGNOSTIC_FRAMES = 32
_DIAGNOSTIC_STAGES = frozenset(
    {
        "trace_armed",
        "trace_unavailable",
        "dependency_import",
        "identity_verification",
        "owner_resolution",
        "owner_wrapper",
        "input_lock",
        "focus",
        "menu_roots",
        "plugin_selector",
        "entry_selector",
        "nested_selector",
        "plugin_menu_input",
        "entry_input",
        "menu_popup_open",
        "menu_popup_absent",
        "worker_return",
    }
)
_diagnostic_active = False
_diagnostic_stage_count = 0
_diagnostic_context = None


def sanitize_transport_trace(value):
    """Bounded observations from one child clock; never native proof."""
    if type(value) is not dict or type(value.get('events')) is not list:
        return None
    try:
        request_id = str(uuid.UUID(value.get('request_id')))
    except (ValueError, TypeError, AttributeError):
        return None
    events = []
    truncated = value.get('truncated') is True or len(value['events']) > 64
    for row in value['events'][:64]:
        keys = ('monotonic_ns', 'elapsed_ms', 'remaining_budget_ms')
        if (
            type(row) is not dict
            or row.get('phase') not in _DIAGNOSTIC_STAGES
            or type(row.get('sequence')) is not int
            or row['sequence'] != len(events)
            or any(type(row.get(k)) is not int or not 0 <= row[k] < 2**63 for k in keys)
        ):
            truncated = True
            break
        if events and (
            row['monotonic_ns'] < events[-1]['monotonic_ns']
            or row['remaining_budget_ms'] > events[-1]['remaining_budget_ms']
        ):
            truncated = True
            break
        events.append({k: row[k] for k in ('sequence', 'phase', *keys)})
    return {
        'request_id': request_id,
        'authoritative': False,
        'events': events,
        'truncated': truncated,
        'sdk_entry': 'unknown',
        'top_menu_input_attempted': any(e['phase'] == 'plugin_menu_input' for e in events),
        'dispatcher_entry_input_attempted': any(e['phase'] == 'entry_input' for e in events),
        'menu_popup_opened': any(e['phase'] == 'menu_popup_open' for e in events),
        'menu_popup_absent': any(e['phase'] == 'menu_popup_absent' for e in events),
    }


def _diagnostic_stage(stage: str) -> None:
    global _diagnostic_stage_count
    try:
        if _diagnostic_active and stage in _DIAGNOSTIC_STAGES and _diagnostic_stage_count < 32:
            _diagnostic_stage_count += 1
            sys.stderr.write("MARVD_UI_STAGE " + stage + "\n")
            if _diagnostic_context is not None:
                now = time.monotonic_ns()
                event = {
                    'sequence': len(_diagnostic_context['events']),
                    'phase': stage,
                    'monotonic_ns': now,
                    'elapsed_ms': max(0, (now - _diagnostic_context['start_ns']) // 1000000),
                    'remaining_budget_ms': max(
                        0, (_diagnostic_context['deadline_ns'] - now) // 1000000
                    ),
                }
                _diagnostic_context['events'].append(event)
                sys.stderr.write(
                    'MARVD_UI_EVENT '
                    + json.dumps({'request_id': _diagnostic_context['request_id'], **event})
                    + '\n'
                )
            sys.stderr.flush()
        elif _diagnostic_context is not None and _diagnostic_stage_count >= 32:
            _diagnostic_context['truncated'] = True
    except Exception:
        pass  # Diagnostic availability never changes the UI action.


def _stderr_diagnostic(stderr: bytes | None) -> dict[str, Any]:
    """Retain only fixed stage names and bounded frame locations, never raw stderr text."""
    available = isinstance(stderr, bytes)
    raw = stderr if available else b""
    stages, frames, events = [], [], []
    trace_request = None
    in_dump = False
    for line in raw[-MAX_DIAGNOSTIC_STDERR_BYTES:].decode("utf-8", errors="replace").splitlines():
        if line.startswith("MARVD_UI_EVENT "):
            try:
                event = json.loads(line.removeprefix("MARVD_UI_EVENT "))
                rid = event.pop("request_id")
                if trace_request is None:
                    trace_request = rid
                if trace_request == rid:
                    events.append(event)
            except (ValueError, KeyError, TypeError):
                pass
        if line.startswith("MARVD_UI_STAGE "):
            stage = line.removeprefix("MARVD_UI_STAGE ")
            if stage in _DIAGNOSTIC_STAGES and len(stages) < 32:
                stages.append(stage)
        if re.fullmatch(r"Timeout \([0-9:.]+\)!", line):
            in_dump = True
        if not in_dump or len(frames) >= MAX_DIAGNOSTIC_FRAMES:
            continue
        match = re.fullmatch(
            r'  File "([^"\r\n]{1,1024})", line ([0-9]{1,9}) in '
            r'([A-Za-z_<>][A-Za-z0-9_.<>]{0,95})',
            line,
        )
        if match:
            filename = match[1].replace("\\", "/").rsplit("/", 1)[-1]
            if re.fullmatch(r"[A-Za-z0-9_.-]{1,96}", filename):
                frames.append({"file": filename, "line": int(match[2]), "function": match[3]})
    return {
        "kind": "unsigned_ui_worker_diagnostic",
        "authoritative": False,
        "stderr_available": available,
        "stderr_bytes": len(raw) if available else None,
        "stderr_truncated": len(raw) > MAX_DIAGNOSTIC_STDERR_BYTES,
        "stages": stages,
        "frames": frames,
        "stack_observed": bool(frames),
        "input_delivery": "unknown",
        "transport_trace": sanitize_transport_trace(
            {"request_id": trace_request, "events": events}
        ),
    }


_SAFE_EXCEPTION_FILES = frozenset(
    {
        "ui_worker.py",
        "uia_element_info.py",
        "uia_defines.py",
        "uiawrapper.py",
        "uia_controls.py",
        "base_wrapper.py",
        "findwindows.py",
        "application.py",
        "timings.py",
        "_comobject.py",
        "_memberspec.py",
        "_post_coinit.py",
    }
)


def sanitize_caught_exception(value):
    """Only exception class, integer HRESULT and approved code locations survive."""
    if type(value) is not dict or type(value.get("exceptions")) is not list:
        return None
    rows, frame_budget = [], MAX_DIAGNOSTIC_FRAMES
    truncated = value.get("truncated") is True or len(value["exceptions"]) > 4
    for row in value["exceptions"][:4]:
        if type(row) is not dict:
            continue
        kind = row.get("exception_type")
        if type(kind) is not str or re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,95}", kind) is None:
            continue
        safe = {"exception_type": kind, "frames": []}
        hresult = row.get("hresult")
        if type(hresult) is int and -(2**31) <= hresult < 2**32:
            safe["hresult"] = hresult
        frames = row.get("frames")
        for frame in frames[:MAX_DIAGNOSTIC_FRAMES] if type(frames) is list else []:
            if frame_budget <= 0:
                truncated = True
                break
            if type(frame) is not dict:
                continue
            file, line, function = frame.get("file"), frame.get("line"), frame.get("function")
            if (
                type(file) is not str
                or file not in _SAFE_EXCEPTION_FILES
                or type(line) is not int
                or not 0 <= line <= 999999999
                or type(function) is not str
                or re.fullmatch(r"[A-Za-z_<>][A-Za-z0-9_.<>]{0,95}", function) is None
            ):
                continue
            safe["frames"].append({"file": file, "line": line, "function": function})
            frame_budget -= 1
        if type(frames) is list and len(frames) > MAX_DIAGNOSTIC_FRAMES:
            truncated = True
        rows.append(safe)
    return {
        "kind": "unsigned_caught_ui_exception",
        "authoritative": False,
        "exceptions": rows,
        "truncated": truncated,
        "input_delivery": "unknown",
        "sdk_entry": "unknown",
    }


def _caught_exception(error):
    rows, seen, truncated = [], set(), False
    while error is not None and id(error) not in seen and len(rows) < 4:
        seen.add(id(error))
        row = {"exception_type": type(error).__name__, "frames": []}
        try:
            value = getattr(error, "hresult", None)
            if type(value) is int:
                row["hresult"] = value
        except Exception:
            pass
        trace = error.__traceback__
        for _ in range(MAX_DIAGNOSTIC_FRAMES):
            if trace is None:
                break
            code = trace.tb_frame.f_code
            filename = code.co_filename.replace("\\", "/").rsplit("/", 1)[-1]
            row["frames"].append(
                {"file": filename, "line": trace.tb_lineno, "function": code.co_name}
            )
            trace = trace.tb_next
        truncated = truncated or trace is not None
        rows.append(row)
        error = error.__cause__ or (None if error.__suppress_context__ else error.__context__)
    return sanitize_caught_exception(
        {"exceptions": rows, "truncated": truncated or error is not None}
    )


def _with_caught_exception(reply, error):
    try:
        caught = _caught_exception(error)
        if caught is not None:
            reply.setdefault(
                "ui_worker_diagnostic",
                {
                    "kind": "unsigned_ui_worker_diagnostic",
                    "authoritative": False,
                    "input_delivery": "unknown",
                },
            )["caught_exception"] = caught
    except Exception:
        pass
    try:
        current = error
        for _ in range(4):
            observation = sanitize_selector_observation(getattr(current, "observation", None))
            if observation is not None:
                reply["selector_observation"] = observation
                break
            current = current.__cause__ or current.__context__
            if current is None:
                break
    except Exception:
        pass
    return reply


def _with_diagnostic(reply: dict[str, Any], stderr: bytes | None) -> dict[str, Any]:
    try:
        previous = reply.get("ui_worker_diagnostic")
        diagnostic = _stderr_diagnostic(stderr)
        if type(previous) is dict:
            diagnostic["transport_trace"] = sanitize_transport_trace(
                previous.get("transport_trace")
            ) or diagnostic.get("transport_trace")
            caught = sanitize_caught_exception(previous.get("caught_exception"))
            if caught is not None:
                diagnostic["caught_exception"] = caught
        reply["ui_worker_diagnostic"] = diagnostic
    except Exception:
        pass
    return reply


def _arm_timeout_trace(budget: float) -> bool:
    try:
        import faulthandler

        # One dump only. The parent's communicate timeout remains the authoritative limit.
        faulthandler.dump_traceback_later(
            budget - min(1.0, budget / 2), repeat=False, file=sys.stderr, exit=False
        )
        _diagnostic_stage("trace_armed")
        return True
    except Exception:
        _diagnostic_stage("trace_unavailable")
        return False


def _cancel_timeout_trace() -> None:
    try:
        import faulthandler

        faulthandler.cancel_dump_traceback_later()
    except Exception:
        pass


def supported_plugin_titles() -> tuple[str, ...]:
    """The plugin entry titles this reviewed seam may target.

    The legacy title belongs to the v3 dispatcher; the candidate title is the one the candidate
    bundle's own manifest declares (04.A). Anything else is refused: the entry a click can reach is
    decided by the installed registry, and the candidate title is only honoured for a bundle whose
    verified profile declares it (see _windows_action).
    """
    from .shared.bootstrap import CANDIDATE_PROFILE_TITLE, FINAL_CANDIDATE_PROFILE_TITLE

    return (PLUGIN_TITLE, CANDIDATE_PROFILE_TITLE, FINAL_CANDIDATE_PROFILE_TITLE)


def plugin_title_for_profile(profile_title: str | None) -> str:
    """The title one verified bundle profile declares; a profile without one is the legacy title."""
    if profile_title is None:
        return PLUGIN_TITLE
    if profile_title not in supported_plugin_titles():
        raise ValueError("UI_PLUGIN_TITLE_UNSUPPORTED")
    return profile_title


def declared_entry_title(manifest: dict[str, Any], requested: str | None) -> str:
    """The entry title a *verified* bundle may be clicked through, or an explicit refusal.

    The title is not a caller choice: it comes from the profile record of the bundle manifest whose
    digest, files and wrapper hash were just verified, so a candidate bundle is reached through its
    own title and a title that does not belong to this bundle refuses before any click.
    """
    from .shared.bootstrap import bundled_profile

    declared = bundled_profile(manifest).get("title") or PLUGIN_TITLE
    if (
        type(declared) is not str
        or not declared.strip()
        or len(declared) > 120
        or any(ord(char) < 32 for char in declared)
    ):
        raise UIWorkerError("UI_PLUGIN_TITLE_UNSUPPORTED")
    if requested != declared:
        raise UIWorkerError("UI_PLUGIN_TITLE_PROFILE_MISMATCH")
    return declared


def _verify_installation_title(installation: Any, title: str) -> None:
    """A custom entry is bound to installed wrapper bytes, never a free-form UI selector."""
    from .shared.bootstrap import verify_bundle, verify_registered_wrapper

    if type(installation) is not dict or set(installation) != {
        "wrapper_path",
        "wrapper_sha256",
        "bundle_id",
        "registration_path",
    }:
        raise ValueError("UI_PLUGIN_TITLE_UNSUPPORTED")
    wrapper = Path(installation["wrapper_path"])
    manifest = verify_bundle(wrapper.parent, installation["bundle_id"])
    declared_entry_title(manifest, title)
    verify_registered_wrapper(
        installation["registration_path"],
        wrapper,
        installation["wrapper_sha256"],
        plugin_title=title,
    )


MAX_NODES = 256
MAX_DEPTH = 6
MAX_REPLY_BYTES = 128 * 1024
MAX_MENU_TITLE = 256
#: Foreground acquisition budget for one reviewed action: three verified rounds, each waiting
#: ~0.8s, all of it inside the caller's own timeout. Bounded so a window that will not come
#: forward is reported instead of retried forever.
FOREGROUND_ROUNDS = 3
FOREGROUND_ACQUIRE_SECONDS = 2.5
#: MD shows a start-up window and an empty main frame for its first seconds; the reviewed click
#: needs the window that actually carries the menu, so that window is waited for, not guessed.
OWNER_HOST_WAIT_SECONDS = 12.0
OWNER_HOST_POLL_SECONDS = 0.25

# One per-user desktop input lock shared by every instance and config root. The disposable child
# owns it, so a dead parent cannot leave an unlocked child injecting input; the holder is
# serialised per user, not per process, which is what AC-084 measures.
DESKTOP_INPUT_LOCK_NAME = "desktop-input"
DESKTOP_INPUT_LOCK_DIRECTORY = Path(tempfile.gettempdir()) / "marvd-mcp-desktop-input"
DESKTOP_INPUT_LOCK_TIMEOUT_SECONDS = 2.0


def desktop_input_lock(timeout: float) -> Any:
    """Return the per-user input lock. The bounded action path must obtain it before clicking."""
    from .lock import InterProcessLock

    return InterProcessLock(
        DESKTOP_INPUT_LOCK_NAME,
        timeout=min(DESKTOP_INPUT_LOCK_TIMEOUT_SECONDS, timeout),
        directory=DESKTOP_INPUT_LOCK_DIRECTORY,
    )


POINTER_BUTTONS = ("left", "right", "middle")
MAX_POINTER_DRAG_SECONDS = 2.0
POINTER_CONDITION_FIELDS = ("viewport", "zoom", "tool_mode", "target")
POINTER_ARGUMENTS = {"pointer_click": ("x", "y"), "pointer_drag": ("x", "y", "end_x", "end_y")}
DIALOG_CONTROL_TYPES = ("Button", "CheckBox", "Hyperlink", "MenuItem")


def validate_reviewed_dialog(dialog: Any, confirm: Any) -> dict[str, Any]:
    """One exact installer-owned modal plus one exact control inside it.

    Only dialogs the installer classified as non-credential reach this seam; authentication,
    licence and CONNECT prompts stay user input and are refused upstream.
    """
    if type(dialog) is not dict or set(dialog) != {"title", "control_type"}:
        raise ValueError("Invalid reviewed dialog identity")
    title = dialog["title"]
    if (
        type(title) is not str
        or not title.strip()
        or len(title) > MAX_MENU_TITLE
        or any(ord(char) < 32 or 127 <= ord(char) <= 159 for char in title)
    ):
        raise ValueError("Invalid reviewed dialog title")
    if dialog["control_type"] != "Window":
        raise ValueError("Invalid reviewed dialog control type")
    if type(confirm) is not dict or set(confirm) != {"automation_id", "control_type"}:
        raise ValueError("Invalid reviewed dialog confirm identity")
    automation_id = confirm["automation_id"]
    if (
        type(automation_id) is not str
        or not automation_id.strip()
        or len(automation_id) > MAX_MENU_TITLE
        or any(ord(char) < 32 for char in automation_id)
    ):
        raise ValueError("Invalid reviewed dialog confirm automation id")
    if confirm["control_type"] not in DIALOG_CONTROL_TYPES:
        raise ValueError("Invalid reviewed dialog confirm control type")
    return {
        "dialog": {"title": title, "control_type": "Window"},
        "confirm": {"automation_id": automation_id, "control_type": confirm["control_type"]},
    }


FORM_OPERATIONS = {
    "Edit": {"set_text"},
    "CheckBox": {"set_toggle"},
    "RadioButton": {"select"},
    "ComboBox": {"select"},
}
MAX_FORM_STEPS = 16


def _plain_text(value, limit):
    return (
        type(value) is str
        and 0 < len(value) <= limit
        and not any(ord(char) < 32 or 127 <= ord(char) <= 159 for char in value)
    )


def validate_reviewed_form(form: Any) -> dict[str, Any]:
    """One exact owned modal and a bounded list of exact-control value steps (no confirm)."""
    if type(form) is not dict or set(form) != {"dialog", "steps"}:
        raise ValueError("Invalid reviewed form")
    dialog = form["dialog"]
    if (
        type(dialog) is not dict
        or set(dialog) != {"title", "control_type"}
        or dialog["control_type"] != "Window"
        or not _plain_text(dialog["title"], MAX_MENU_TITLE)
        or not dialog["title"].strip()
    ):
        raise ValueError("Invalid reviewed form dialog")
    steps = form["steps"]
    if type(steps) is not list or not 1 <= len(steps) <= MAX_FORM_STEPS:
        raise ValueError("Invalid reviewed form steps")
    for step in steps:
        if type(step) is not dict or set(step) != {
            "automation_id",
            "control_type",
            "operation",
            "value",
        }:
            raise ValueError("Invalid reviewed form step")
        if not _plain_text(step["automation_id"], MAX_MENU_TITLE):
            raise ValueError("Invalid reviewed form automation id")
        if step["operation"] not in FORM_OPERATIONS.get(step["control_type"], ()):
            raise ValueError("Invalid reviewed form operation")
        value = step["value"]
        if step["operation"] == "set_toggle" and (type(value) is not int or value not in (0, 1)):
            raise ValueError("Invalid reviewed form toggle state")
        if step["control_type"] == "RadioButton" and value is not True:
            raise ValueError("Invalid reviewed form radio selection")
        if (
            step["operation"] == "set_text" or step["control_type"] == "ComboBox"
        ) and not _plain_text(value, 1024):
            raise ValueError("Invalid reviewed form text")
    return {"dialog": dict(dialog), "steps": [dict(step) for step in steps]}


def apply_form_step(control: Any, step: dict[str, Any]) -> dict[str, Any]:
    """Set one exact control through its UIA pattern and read the value back (no keystrokes)."""
    kind, value = step["control_type"], step["value"]
    if kind == "Edit":
        before = control.get_value()
        control.set_edit_text(value)
        after = control.get_value()
        return {"before": before, "after": after, "matched": after == value}
    if kind == "CheckBox":
        before = control.get_toggle_state()
        if before != value:
            control.toggle()
        after = control.get_toggle_state()
        return {"before": before, "after": after, "matched": after == value}
    if kind == "RadioButton":
        before = bool(control.is_selected())
        if not before:
            control.select()
        after = bool(control.is_selected())
        return {"before": before, "after": after, "matched": after is True}
    before = control.selected_text()
    control.select(value)
    after = control.selected_text()
    return {"before": before, "after": after, "matched": after == value}


def map_pointer_point(
    client_rect: tuple[int, int, int, int], point: list[float]
) -> tuple[int, int]:
    """Map one normalized canvas coordinate onto absolute screen pixels.

    The gesture is expressed as a fraction of the owner window's client area, so the worker
    reports the rectangle it used instead of pretending the position is a precise garment
    coordinate. Pure arithmetic, importable without Windows.
    """
    left, top, width, height = client_rect
    if width <= 0 or height <= 0:
        raise UIWorkerError("UI_CLIENT_RECT_INVALID")
    x, y = (float(point[0]), float(point[1]))
    return (
        left + min(width - 1, max(0, int(round(x * width)))),
        top + min(height - 1, max(0, int(round(y * height)))),
    )


def _pointer_point(value: Any, label: str) -> list[float]:
    if (
        type(value) is not list
        or len(value) != 2
        or any(
            type(item) not in (int, float)
            or isinstance(item, bool)
            or not math.isfinite(item)
            or not 0.0 <= float(item) <= 1.0
            for item in value
        )
    ):
        raise ValueError("Invalid reviewed pointer " + label + " coordinate")
    return [float(value[0]), float(value[1])]


def validate_reviewed_pointer_gesture(gesture: Any) -> dict[str, Any]:
    """Installer-owned canvas gesture. Caller positions are normalized, never pixels.

    The declared viewport/zoom/tool-mode/target conditions travel with the gesture so the
    receipt states what the coordinate means; nothing here claims a geometric edit.
    """
    if type(gesture) is not dict:
        raise ValueError("Invalid reviewed pointer envelope")
    kind = gesture.get("kind")
    if kind not in POINTER_ARGUMENTS:
        raise ValueError("Invalid reviewed pointer kind")
    required = {"kind", "start", "button", "conditions"} | (
        {"end"} if kind == "pointer_drag" else set()
    )
    if not required <= set(gesture) or set(gesture) - required - {"duration"}:
        raise ValueError("Invalid reviewed pointer envelope")
    button = gesture["button"]
    if button not in POINTER_BUTTONS:
        raise ValueError("Invalid reviewed pointer button")
    conditions = gesture["conditions"]
    if (
        type(conditions) is not dict
        or set(conditions) != set(POINTER_CONDITION_FIELDS)
        or type(conditions["zoom"]) not in (int, float)
        or isinstance(conditions["zoom"], bool)
        or not math.isfinite(conditions["zoom"])
        or not 0.01 <= float(conditions["zoom"]) <= 100.0
    ):
        raise ValueError("Invalid reviewed pointer conditions")
    labels = {}
    for name in ("viewport", "tool_mode", "target"):
        text = conditions[name]
        if type(text) is not str or not text.strip() or len(text) > MAX_MENU_TITLE:
            raise ValueError("Invalid reviewed pointer conditions")
        labels[name] = text.strip()
    result = {
        "kind": kind,
        "start": _pointer_point(gesture["start"], "start"),
        "button": button,
        "conditions": {
            "viewport": labels["viewport"],
            "zoom": float(conditions["zoom"]),
            "tool_mode": labels["tool_mode"],
            "target": labels["target"],
        },
    }
    if kind == "pointer_drag":
        result["end"] = _pointer_point(gesture["end"], "end")
        duration = gesture.get("duration", 0.0)
        if (
            type(duration) not in (int, float)
            or isinstance(duration, bool)
            or not math.isfinite(duration)
            or not 0.0 <= float(duration) <= MAX_POINTER_DRAG_SECONDS
        ):
            raise ValueError("Invalid reviewed pointer duration")
        result["duration"] = float(duration)
    return result


def validate_reviewed_menu_path(menu_path: Any) -> list[list[str]]:
    """Copy installer-owned exact title alternatives; this is not authorization."""
    if type(menu_path) is not list or not 1 <= len(menu_path) <= 6:
        raise ValueError("Reviewed menu requires 1..6 components")
    result = []
    for component in menu_path:
        if type(component) is not list or not 1 <= len(component) <= 4:
            raise ValueError("Reviewed menu requires 1..4 titles per component")
        for title in component:
            if (
                type(title) is not str
                or not title.strip()
                or len(title) > MAX_MENU_TITLE
                or any(ord(char) < 32 or 127 <= ord(char) <= 159 for char in title)
            ):
                raise ValueError("Invalid reviewed menu exact title")
        result.append(list(component))
    return result


def validate_reviewed_control_selector(selector: Any) -> dict:
    """Installer-owned exact control identity; this is not authorization."""
    if type(selector) is not dict or set(selector) != {"automation_id", "control_type"}:
        raise ValueError("Reviewed control requires exactly automation_id and control_type")
    for key in ("automation_id", "control_type"):
        value = selector[key]
        if type(value) is not str or not value.strip() or len(value) > MAX_MENU_TITLE:
            raise ValueError("Invalid reviewed control identity")
    return dict(selector)


def _validate_worker_payload(payload: Any) -> None:
    required = {"action", "request_id", "instance", "owner_hwnd", "timeout", "bootstrap"}
    if (
        type(payload) is not dict
        or not required <= set(payload)
        or set(payload)
        - required
        - {
            "reviewed_menu",
            "reviewed_control",
            "reviewed_pointer",
            "reviewed_dialog",
            "reviewed_confirm",
            "reviewed_form",
            "plugin_title",
            "installation",
        }
    ):
        raise ValueError("Invalid worker envelope")
    # The entry title is optional in the envelope (an envelope without one is the legacy entry) and
    # is always checked against the titles this seam may target.
    if (payload.get("plugin_title") or PLUGIN_TITLE) not in supported_plugin_titles():
        _verify_installation_title(payload.get("installation"), payload["plugin_title"])
    action = payload["action"]
    if type(action) is not str or action not in {
        "bootstrap",
        "dispatcher",
        "catalog",
        "reviewed_menu",
        "reviewed_control",
        "reviewed_pointer",
        "reviewed_dialog",
        "reviewed_form",
    }:
        raise ValueError("Invalid worker action")
    if (
        type(payload["request_id"]) is not str
        or str(uuid.UUID(payload["request_id"])) != payload["request_id"]
    ):
        raise ValueError("Request ID must be a canonical UUID")
    budget = payload["timeout"]
    if type(budget) not in (int, float) or not math.isfinite(budget) or not 0 < budget <= 30:
        raise ValueError("Invalid trigger budget")
    owner = payload["owner_hwnd"]
    if owner is not None and (type(owner) is not int or owner <= 0):
        raise ValueError("Invalid owner window")
    if action == "reviewed_menu":
        reviewed = payload.get("reviewed_menu")
        if (
            payload["bootstrap"] is not None
            or type(reviewed) is not dict
            or set(reviewed) != {"menu_path"}
        ):
            raise ValueError("Invalid reviewed menu envelope")
        validate_reviewed_menu_path(reviewed["menu_path"])
    elif action == "reviewed_control":
        reviewed = payload.get("reviewed_control")
        if payload["bootstrap"] is not None:
            raise ValueError("Invalid reviewed control envelope")
        validate_reviewed_control_selector(reviewed)
    elif action == "reviewed_pointer":
        if payload["bootstrap"] is not None:
            raise ValueError("Invalid reviewed pointer envelope")
        validate_reviewed_pointer_gesture(payload.get("reviewed_pointer"))
    elif action == "reviewed_dialog":
        if payload["bootstrap"] is not None:
            raise ValueError("Invalid reviewed dialog envelope")
        validate_reviewed_dialog(payload.get("reviewed_dialog"), payload.get("reviewed_confirm"))
    elif action == "reviewed_form":
        if payload["bootstrap"] is not None:
            raise ValueError("Invalid reviewed form envelope")
        validate_reviewed_form(payload.get("reviewed_form"))
    envelopes = {
        "reviewed_menu": {"reviewed_menu"},
        "reviewed_control": {"reviewed_control"},
        "reviewed_pointer": {"reviewed_pointer"},
        "reviewed_dialog": {"reviewed_dialog", "reviewed_confirm"},
        "reviewed_form": {"reviewed_form"},
    }
    present = set(envelopes) | {"reviewed_confirm"}
    present = {key for key in present if key in payload}
    if present != envelopes.get(action, set()):
        raise ValueError("Reviewed envelopes are only valid for their own action")
    if action != "bootstrap":
        if payload["bootstrap"] is not None:
            raise ValueError("Bootstrap context is only valid for bootstrap action")
        from .shared.bootstrap import validate_instance

        validate_instance(payload["instance"])
    elif type(payload["bootstrap"]) is not dict or type(payload["instance"]) is not dict:
        raise ValueError("Invalid bootstrap context")


class UIWorkerError(RuntimeError):
    def __init__(self, reason_code: str, *, delivery_uncertain: bool = False):
        super().__init__(reason_code)
        self.reason_code = reason_code
        self.delivery_uncertain = delivery_uncertain


def collect_action_evidence(
    request_id: str, reason_code: str | None, *, attempted: bool
) -> dict[str, Any]:
    # UI success is never a native API receipt or evidence of a completed edit.
    return {
        "request_id": request_id,
        "transport_state": "uncertain" if attempted else "not_submitted",
        "api_outcome": "unknown" if attempted else "not_called",
        "effect_state": "unknown" if attempted else "none",
        "reason_code": reason_code,
        "trigger_attempted": attempted,
        "action_verified": False,
        "evidence_origin": "host_observation",
    }


class UIWorkerClient:
    def __init__(
        self,
        pid: int | None = None,
        *,
        instance: dict[str, Any] | None = None,
        owner_hwnd: int | None = None,
        plugin_title: str = PLUGIN_TITLE,
        installation: dict[str, Any] | None = None,
        timeout: float = 8.0,
    ):
        if isinstance(timeout, bool) or not math.isfinite(timeout) or not 0 < timeout <= 30:
            raise ValueError("UI worker timeout must be in (0, 30] seconds")
        if plugin_title not in supported_plugin_titles():
            _verify_installation_title(installation, plugin_title)
        if pid is not None and (type(pid) is not int or pid <= 0):
            raise ValueError("Invalid PID")
        self.pid, self.instance, self.owner_hwnd = pid, None, owner_hwnd
        # The target entry title belongs to the verified bundle/profile this client came from.
        self.plugin_title = plugin_title
        self.installation = dict(installation) if installation is not None else None
        self.timeout = float(timeout)
        if instance is not None:
            self.bind(instance, owner_hwnd=owner_hwnd)

    def bind(self, instance: dict[str, Any], *, owner_hwnd: int | None = None) -> UIWorkerClient:
        from .shared.bootstrap import validate_instance

        identity = validate_instance(instance)
        if self.pid is not None and self.pid != identity["pid"]:
            raise ValueError("UI factory PID differs from bootstrap identity")
        if self.instance is not None and self.instance != identity:
            raise ValueError("A new plugin session requires a new UIWorkerClient")
        if owner_hwnd is not None and (type(owner_hwnd) is not int or owner_hwnd <= 0):
            raise ValueError("Invalid owner window")
        self.pid, self.instance, self.owner_hwnd = identity["pid"], identity, owner_hwnd
        return self

    def bootstrap_dispatcher(
        self,
        *,
        sidecar_path: str | Path,
        wrapper_path: str | Path,
        bundle_id: str,
        expected_wrapper_sha256: str,
        registration_path: str | Path,
        reuse_pending: bool = False,
    ) -> dict[str, Any]:
        """Explicit bootstrap-only trigger using kernel identity, without a session nonce.

        Then call bootstrap_probe(expected_challenge=reply['bootstrap_challenge'])
        and bind the authenticated returned instance. No automatic retry is made.

        'reuse_pending' re-delivers the signed intent this caller already published when nothing
        has consumed it (a click that was refused before it landed). It never publishes a second
        intent and never replaces the live one, so the re-delivered click carries exactly the same
        single-use challenge, still bounded by its original lifetime.
        """
        from .shared.bootstrap import observe_process_identity

        if self.pid is None:
            raise UIWorkerError("BOOTSTRAP_PID_REQUIRED")
        process = observe_process_identity(self.pid)
        from .atomic import atomic_write_json, read_json
        from .shared.codec import sign, verify
        from .shared.config_codec import load_bridge_config, read_secret
        from .shared.pump_protocol import pump_path

        config = load_bridge_config(sidecar_path)
        secret = read_secret(config)
        physical = {
            key: process[key] for key in ("pid", "process_created_at", "executable_identity")
        }
        start_path = pump_path(Path(config["state_root"]), self.pid).with_suffix(".startup.json")
        try:
            attempted = read_json(start_path)
        except (OSError, ValueError):
            attempted = None
        if (
            isinstance(attempted, dict)
            and verify(attempted, secret)
            and attempted.get("instance") == physical
        ):
            raise UIWorkerError("BACKGROUND_PUMP_STARTUP_UNCERTAIN", delivery_uncertain=True)
        challenge, reused = self._bootstrap_challenge(
            sidecar_path=sidecar_path,
            process=process,
            wrapper_path=wrapper_path,
            bundle_id=bundle_id,
            expected_wrapper_sha256=expected_wrapper_sha256,
            registration_path=registration_path,
            reuse_pending=reuse_pending,
        )
        context = {
            "sidecar_path": str(Path(sidecar_path).resolve()),
            "wrapper_path": str(Path(wrapper_path).resolve()),
            "bundle_id": bundle_id,
            "wrapper_sha256": expected_wrapper_sha256,
            "registration_path": str(Path(registration_path).resolve()),
            "process": {
                key: process[key] for key in ("pid", "process_created_at", "executable_identity")
            },
            "challenge": challenge,
            "plugin_title": self.plugin_title,
        }
        reply = self._run("bootstrap", challenge, bootstrap=context)
        if reply.get("trigger_attempted"):
            attempted = {"instance": physical, "challenge": challenge}
            attempted["signature"] = sign(attempted, secret)
            atomic_write_json(start_path, attempted)
        reply["bootstrap_challenge"] = challenge
        reply["bootstrap_intent_reused"] = reused
        return reply

    def _bootstrap_challenge(
        self,
        *,
        sidecar_path: str | Path,
        process: dict[str, Any],
        wrapper_path: str | Path,
        bundle_id: str,
        expected_wrapper_sha256: str,
        registration_path: str | Path,
        reuse_pending: bool,
    ) -> tuple[str, bool]:
        """Publish one signed bootstrap challenge, or re-read the live one this caller published.

        A receipt older than the freshness bound makes the runtime re-bootstrap; the single
        publication path refuses to overwrite a pending intent, so an intent that has already
        expired is archived through the reviewed helper first. A live one is never touched - when
        the caller asks to re-deliver it, the same signed file is read back through
        read_bootstrap_trigger, which re-checks the signature, the bundle, the config digest, the
        wrapper bytes, the process identity and the intent's own expiry before the challenge is
        reused. Nothing new is authorised by doing that.
        """
        from .shared.bootstrap import (
            BootstrapMismatch,
            prepare_bootstrap_trigger,
            read_bootstrap_trigger,
            retire_expired_bootstrap_intent,
        )
        from .shared.config_codec import load_bridge_config, read_secret

        config = load_bridge_config(sidecar_path)
        secret = read_secret(config)

        def pending_challenge() -> str | None:
            ticket = read_bootstrap_trigger(
                sidecar_path,
                config=config,
                process=process,
                wrapper_path=wrapper_path,
                bundle_id=bundle_id,
                secret=secret,
            )
            return None if ticket is None else str(ticket["challenge"])

        def reuse(error: BootstrapMismatch) -> tuple[str, bool]:
            challenge = pending_challenge() if reuse_pending else None
            if challenge is None:
                raise error
            return challenge, True

        try:
            retire_expired_bootstrap_intent(sidecar_path, pid=self.pid, secret=secret)
        except BootstrapMismatch as error:
            if error.reason_code != "BOOTSTRAP_INTENT_STILL_PENDING":
                raise
            return reuse(error)
        try:
            ticket = prepare_bootstrap_trigger(
                sidecar_path,
                process=process,
                wrapper_path=wrapper_path,
                bundle_id=bundle_id,
                expected_wrapper_sha256=expected_wrapper_sha256,
                registration_path=registration_path,
                lifetime_seconds=min(60, self.timeout + 15),
            )
        except BootstrapMismatch as error:
            if error.reason_code != "BOOTSTRAP_INTENT_STILL_PENDING":
                raise
            return reuse(error)
        return str(ticket["challenge"]), False

    def _run(
        self,
        action: str,
        request_id: str,
        timeout: float | None = None,
        bootstrap: dict[str, Any] | None = None,
        reviewed_menu: dict[str, Any] | None = None,
        reviewed_control: dict[str, Any] | None = None,
        reviewed_pointer: dict[str, Any] | None = None,
        reviewed_dialog: dict[str, Any] | None = None,
        reviewed_confirm: dict[str, Any] | None = None,
        reviewed_form: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        from .shared.codec import canonical_bytes, loads

        if self.instance is None and bootstrap is None:
            raise UIWorkerError("BOOTSTRAP_REQUIRED")
        budget = self.timeout if timeout is None else min(self.timeout, timeout)
        if isinstance(budget, bool) or not math.isfinite(budget) or budget <= 0:
            raise ValueError("Invalid trigger budget")
        payload = {
            "action": action,
            "request_id": request_id,
            "instance": self.instance if bootstrap is None else bootstrap["process"],
            "owner_hwnd": self.owner_hwnd,
            "timeout": budget,
            "bootstrap": bootstrap,
            "plugin_title": self.plugin_title,
        }
        if self.installation is not None:
            payload["installation"] = self.installation
        if reviewed_menu is not None:
            payload["reviewed_menu"] = reviewed_menu
        if reviewed_control is not None:
            payload["reviewed_control"] = reviewed_control
        if reviewed_pointer is not None:
            payload["reviewed_pointer"] = reviewed_pointer
        if reviewed_dialog is not None:
            payload["reviewed_dialog"] = reviewed_dialog
        if reviewed_confirm is not None:
            payload["reviewed_confirm"] = reviewed_confirm
        if reviewed_form is not None:
            payload["reviewed_form"] = reviewed_form
        _validate_worker_payload(payload)
        kwargs: dict[str, Any] = {
            "stdin": subprocess.PIPE,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
        }
        if os.name == "nt":
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        try:
            child = subprocess.Popen(
                [sys.executable, "-m", "marvd_mcp.ui_worker", "--worker"], **kwargs
            )
        except OSError as error:
            raise UIWorkerError("UI_WORKER_START_FAILED") from error
        try:
            output, stderr = child.communicate(canonical_bytes(payload), timeout=budget)
        except subprocess.TimeoutExpired as expired:
            # Only this Popen child is terminated. Never enumerate/kill MD.
            child.kill()
            try:
                _, stderr = child.communicate(timeout=1)
            except subprocess.TimeoutExpired as reaping:
                error = UIWorkerError("UI_WORKER_REAP_UNCERTAIN", delivery_uncertain=True)
                error.observation = _with_diagnostic(
                    {}, reaping.stderr if reaping.stderr is not None else expired.stderr
                )
                raise error from None
            return _with_diagnostic(
                collect_action_evidence(request_id, "UI_WORKER_TIMEOUT", attempted=True),
                stderr if stderr is not None else expired.stderr,
            )
        if child.returncode != 0 or len(output) > MAX_REPLY_BYTES:
            return _with_diagnostic(
                collect_action_evidence(request_id, "UI_WORKER_FAILED", attempted=True), stderr
            )
        try:
            reply = loads(output)
            if not isinstance(reply, dict) or reply.get("request_id") != request_id:
                raise ValueError("Worker correlation mismatch")
        except (ValueError, TypeError, UnicodeError):
            return _with_diagnostic(
                collect_action_evidence(request_id, "UI_WORKER_REPLY_INVALID", attempted=True),
                stderr,
            )
        return _with_diagnostic(reply, stderr)

    def invoke_dispatcher(self, request_id: str, timeout: float | None = None) -> dict[str, Any]:
        if str(uuid.UUID(request_id)) != request_id:
            raise ValueError("Request ID must be a canonical UUID")
        return self._run("dispatcher", request_id, timeout)

    def invoke_reviewed_menu(
        self, request_id: str, *, menu_path: list[list[str]], timeout: float | None = None
    ) -> dict[str, Any]:
        """Execute an INSTALLER-owned path supplied by the trusted executor.

        The caller must enforce approval and installation binding. This seam
        accepts no action arguments and never confirms dialogs or semantic success.
        """
        if type(request_id) is not str or str(uuid.UUID(request_id)) != request_id:
            raise ValueError("Request ID must be a canonical UUID")
        path = validate_reviewed_menu_path(menu_path)
        if timeout is not None and (
            type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= 30
        ):
            raise ValueError("Invalid trigger budget")
        return self._run("reviewed_menu", request_id, timeout, reviewed_menu={"menu_path": path})

    def catalog(self, include_menus: bool = False) -> list[dict[str, Any]]:
        if include_menus:
            raise UIWorkerError("WP14B_MENU_ENUMERATION_NOT_APPROVED")
        reply = self._run("catalog", str(uuid.uuid4()))
        if reply.get("reason_code"):
            raise UIWorkerError(
                reply["reason_code"], delivery_uncertain=reply.get("trigger_attempted", False)
            )
        return reply["controls"]

    def invoke_reviewed_control(
        self, request_id: str, *, selector: dict[str, Any], timeout: float | None = None
    ) -> dict[str, Any]:
        """Click one INSTALLER-owned control. The caller enforces approval and binding.

        Same seam as the reviewed menu: exact identity, no arguments, no dialog handling and
        no claim about semantic success.
        """
        if type(request_id) is not str or str(uuid.UUID(request_id)) != request_id:
            raise ValueError("Request ID must be a canonical UUID")
        identity = validate_reviewed_control_selector(selector)
        if timeout is not None and (
            type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= 30
        ):
            raise ValueError("Invalid trigger budget")
        return self._run("reviewed_control", request_id, timeout, reviewed_control=identity)

    def invoke_reviewed_pointer(
        self, request_id: str, *, gesture: dict[str, Any], timeout: float | None = None
    ) -> dict[str, Any]:
        """Perform one installer-reviewed normalized canvas gesture.

        The caller owns approval plus the declared viewport/zoom/tool-mode/target conditions.
        The worker maps the position inside the observed client rectangle and returns a pointer
        observation with the rectangle it used, so the receipt is never a geometric-precision
        claim about the resulting edit.
        """
        if type(request_id) is not str or str(uuid.UUID(request_id)) != request_id:
            raise ValueError("Request ID must be a canonical UUID")
        identity = validate_reviewed_pointer_gesture(gesture)
        if timeout is not None and (
            type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= 30
        ):
            raise ValueError("Invalid trigger budget")
        return self._run("reviewed_pointer", request_id, timeout, reviewed_pointer=identity)

    def invoke_reviewed_dialog(
        self,
        request_id: str,
        *,
        dialog: dict[str, Any],
        confirm: dict[str, Any],
        timeout: float | None = None,
    ) -> dict[str, Any]:
        """Confirm one installer-reviewed non-credential modal through the bounded worker.

        Any other owned modal, an ambiguous match or a disabled dialog fails closed, and the
        reply is a dialog observation with action_verified=false.
        """
        if type(request_id) is not str or str(uuid.UUID(request_id)) != request_id:
            raise ValueError("Request ID must be a canonical UUID")
        identity = validate_reviewed_dialog(dialog, confirm)
        if timeout is not None and (
            type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= 30
        ):
            raise ValueError("Invalid trigger budget")
        return self._run(
            "reviewed_dialog",
            request_id,
            timeout,
            reviewed_dialog=identity["dialog"],
            reviewed_confirm=identity["confirm"],
        )

    def invoke_reviewed_form(
        self,
        request_id: str,
        *,
        form: dict[str, Any],
        path_roots: tuple,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        """Set exact controls of one owned modal and read them back; never confirms it.

        Any Edit value that names a filesystem path must resolve inside one of ``path_roots`` (the
        broker's approved output roots); nothing else may be typed into a dialog.
        """
        if type(request_id) is not str or str(uuid.UUID(request_id)) != request_id:
            raise ValueError("Request ID must be a canonical UUID")
        identity = validate_reviewed_form(form)
        roots = tuple(Path(root).resolve() for root in path_roots)
        for step in identity["steps"]:
            if step["control_type"] == "Edit":
                candidate = Path(step["value"])
                if (
                    not candidate.is_absolute()
                    or not roots
                    or not any(candidate.resolve().is_relative_to(root) for root in roots)
                ):
                    raise ValueError("UI_FORM_PATH_OUTSIDE_APPROVED_ROOTS")
        if timeout is not None and (
            type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= 30
        ):
            raise ValueError("Invalid trigger budget")
        return self._run("reviewed_form", request_id, timeout, reviewed_form=identity)

    def invoke(
        self, action: str, selector: dict[str, Any], arguments: dict[str, Any]
    ) -> dict[str, Any]:
        if action != "invoke_dispatcher" or selector or set(arguments) != {"request_id"}:
            raise UIWorkerError("WP14B_ACTION_NOT_APPROVED")
        return self.invoke_dispatcher(arguments["request_id"])


def _bounded_controls(
    root: Any, *, deadline: float, max_depth: int = MAX_DEPTH, max_nodes: int = MAX_NODES
) -> list[Any]:
    pending = deque([(root, 0)])
    controls = []
    while pending:
        if time.monotonic() >= deadline:
            raise UIWorkerError("UI_SEARCH_TIMEOUT")
        control, depth = pending.popleft()
        controls.append(control)
        if len(controls) >= max_nodes:
            raise UIWorkerError("UI_SEARCH_LIMIT")
        if depth < max_depth:
            children = control.children()
            if len(children) + len(pending) + len(controls) > max_nodes:
                raise UIWorkerError("UI_SEARCH_LIMIT")
            pending.extend((item, depth + 1) for item in children)
    return controls


MENU_PUBLICATION_WAIT_SECONDS = 0.6
MENU_PUBLICATION_POLL_SECONDS = 0.03


def sanitize_selector_observation(value):
    if type(value) is not dict or value.get("kind") != "unsigned_owned_menu_selector":
        return None
    allowed = {"Plugin", "Plugins", "플러그인", *supported_plugin_titles()}
    rows = value.get("candidates")
    result = []
    for row in rows[:16] if type(rows) is list else []:
        if type(row) is not dict:
            continue
        result.append(
            {
                "label": row.get("label") if row.get("label") in allowed else "<other_menu_label>",
                "control_type": "MenuItem",
                "visible": row.get("visible") if type(row.get("visible")) is bool else None,
                "enabled": row.get("enabled") if type(row.get("enabled")) is bool else None,
            }
        )
    return {
        "kind": "unsigned_owned_menu_selector",
        "authoritative": False,
        "candidates": result,
        "truncated": value.get("truncated") is True or (type(rows) is list and len(rows) > 16),
        "substep": value.get("substep")
        if value.get("substep")
        in {
            "element_info",
            "control_type",
            "window_text",
            "visible",
            "enabled",
            "runtime_id",
            "complete",
        }
        else None,
        "selector_phase": value.get("selector_phase")
        if value.get("selector_phase") in {"entry", "nested"}
        else None,
        "input_delivery": "unknown",
        "sdk_entry": "unknown",
    }


def _passive_menu_selector(resolve, check_scope, *, deadline):
    """Re-read only the existing owned scope; missing is the only retryable result."""
    stop = min(deadline, time.monotonic() + MENU_PUBLICATION_WAIT_SECONDS)
    last = None
    for _ in range(32):
        if time.monotonic() >= deadline:
            raise UIWorkerError("UI_SEARCH_TIMEOUT")
        check_scope()
        try:
            target = resolve()
        except UIWorkerError as error:
            if error.reason_code != "UI_TARGET_NOT_FOUND":
                raise
            last = error
        else:
            if time.monotonic() >= deadline:
                raise UIWorkerError("UI_SEARCH_TIMEOUT")
            return target
        remaining = stop - time.monotonic()
        if remaining <= 0:
            if time.monotonic() >= deadline:
                raise UIWorkerError("UI_SEARCH_TIMEOUT")
            raise last
        time.sleep(min(MENU_PUBLICATION_POLL_SECONDS, remaining))
    raise last or UIWorkerError("UI_TARGET_NOT_FOUND")


def resolve_scoped_selector(
    roots: list[Any],
    *,
    titles: set[str],
    deadline: float,
    excluded_runtime_id: tuple | None = None,
    exact_titles: bool = False,
    diagnostic: str | None = None,
) -> Any:
    """Internal menu-only selector. No global Desktop descendants or caller overrides."""
    matches, candidates = [], []
    seen = set()
    truncated = False
    substep = "element_info"
    try:
        for root in roots:
            for item in _bounded_controls(root, deadline=deadline):
                substep = "element_info"
                info = item.element_info
                substep = "control_type"
                if info.control_type != "MenuItem":
                    continue
                row = {"label": "<other_menu_label>", "visible": None, "enabled": None}
                if diagnostic:
                    if len(candidates) < 16:
                        candidates.append(row)
                    else:
                        truncated = True
                substep = "window_text"
                title = item.window_text()
                row["label"] = title.strip()
                substep = "visible"
                visible = item.is_visible()
                row["visible"] = visible
                substep = "enabled"
                enabled = item.is_enabled()
                row["enabled"] = enabled
                if (title if exact_titles else title.strip()) in titles and visible and enabled:
                    substep = "runtime_id"
                    identity = tuple(info.runtime_id or ())
                    if identity == excluded_runtime_id or (identity and identity in seen):
                        continue
                    if identity:
                        seen.add(identity)
                    matches.append(item)
                substep = "complete"
        if len(matches) != 1:
            raise UIWorkerError("UI_TARGET_AMBIGUOUS" if matches else "UI_TARGET_NOT_FOUND")
    except Exception as error:
        if diagnostic:
            with contextlib.suppress(Exception):
                error.observation = sanitize_selector_observation(
                    {
                        "kind": "unsigned_owned_menu_selector",
                        "candidates": candidates,
                        "truncated": truncated,
                        "selector_phase": diagnostic,
                        "substep": substep,
                    }
                )
        raise
    return matches[0]


def _menu_bars(window: Any, *, deadline: float, wait_for_publication: bool = False) -> list[Any]:
    if wait_for_publication:
        while True:
            try:
                return _menu_bars(window, deadline=deadline)
            except UIWorkerError as error:
                remaining = deadline - time.monotonic()
                if error.reason_code != "UI_MENU_ROOT_REQUIRED" or remaining <= 0:
                    raise
                # No input has been sent; wait only inside the original
                # bootstrap budget for Qt to publish its title/menu tree.
                time.sleep(min(0.1, remaining))
    bars = window.children(control_type="MenuBar")
    if not bars:
        # Observed MD 2026 title-frame host: menus live in the title-bar subtree,
        # not directly under the top-level window. Never walk the garment canvas.
        title_roots = [
            child
            for child in window.children(control_type="Group")
            if str(child.element_info.automation_id or "").endswith(".MVTitleBar")
        ]
        if len(title_roots) != 1:
            raise UIWorkerError("UI_MENU_ROOT_REQUIRED")
        bars = [
            node
            for node in _bounded_controls(title_roots[0], deadline=deadline)
            if node.element_info.control_type == "MenuBar"
        ]
    if not bars or len(bars) > 8:
        raise UIWorkerError("UI_MENU_ROOT_REQUIRED")
    return bars


def _owned_menu_popup_matches(element: Any, window: Any) -> bool:
    """Existing UIA ownership rule, after the caller has checked the HWND PID."""
    if element.element_info.control_type not in {"Menu", "MenuItem", "ToolTip"}:
        return False
    popup_id = str(element.element_info.automation_id or "")
    owner_id = str(window.element_info.automation_id or "")
    return bool(owner_id) and popup_id.startswith(owner_id + ".")


def _owned_window_blocks_input(native_class: str, *, foreground: bool) -> bool:
    # MD exposes its passive Qt toolbar tooltip as a UIA Window.
    return foreground or re.fullmatch(r"Qt[0-9]+QWindowToolTipSaveBits", native_class) is None


def _menu_roots(
    window: Any,
    *,
    owner: int,
    pid: int,
    handles: list[int],
    pid_of: Callable[[int], int],
    root_owner: Callable[[int], int],
    wrap_window: Callable[[int], Any],
    owned_menu_popup: Callable[[int], bool],
    deadline: float,
) -> list[Any]:
    """Collect only menu roots, including the separated Qt Menu accepted by focus."""
    candidates = _menu_bars(window, deadline=deadline) + window.children(control_type="Menu")
    for hwnd in handles:
        if hwnd == owner or pid_of(hwnd) != pid:
            continue
        if root_owner(hwnd) != owner and not owned_menu_popup(hwnd):
            continue
        popup = wrap_window(hwnd)
        if popup.element_info.control_type == "Menu":
            candidates.append(popup)
    result, seen = [], set()
    for root in candidates:
        runtime_id = tuple(root.element_info.runtime_id or ())
        if runtime_id:
            key = ("runtime_id", runtime_id)
        else:
            handle = root.element_info.handle
            if not handle:
                raise UIWorkerError("UI_MENU_ROOT_IDENTITY_REQUIRED")
            key = ("hwnd", handle)
        if key not in seen:
            seen.add(key)
            result.append(root)
    if len(result) > 16:
        raise UIWorkerError("UI_MENU_ROOT_LIMIT")
    return result


def _windows_action(payload: dict[str, Any]) -> dict[str, Any]:
    _validate_worker_payload(payload)
    deadline = (
        _diagnostic_context["deadline_ns"] / 1e9
        if _diagnostic_context is not None
        else time.monotonic() + float(payload["timeout"])
    )
    if os.name != "nt":
        raise UIWorkerError("WINDOWS_HOST_REQUIRED")
    # All UIA/Windows dependencies load inside the disposable child only.
    import ctypes
    from ctypes import wintypes

    _diagnostic_stage("dependency_import")
    from pywinauto import Desktop

    from .shared.bootstrap import (
        observe_process_identity,
        read_bootstrap_trigger,
        validate_instance,
        verify_bundle,
        verify_registered_wrapper,
    )

    _diagnostic_stage("identity_verification")
    identity = (
        payload["instance"]
        if payload["action"] == "bootstrap"
        else validate_instance(payload["instance"])
    )
    observed = observe_process_identity(identity["pid"])
    if any(
        observed[key] != identity[key]
        for key in ("pid", "process_created_at", "executable_identity")
    ):
        raise UIWorkerError("UI_PROCESS_IDENTITY_MISMATCH")
    if payload["action"] == "bootstrap":
        from .shared.config_codec import load_bridge_config, read_secret

        context = payload["bootstrap"]
        config = load_bridge_config(context["sidecar_path"])
        manifest = verify_bundle(Path(context["wrapper_path"]).parent, context["bundle_id"])
        # The entry title is decided by the verified bundle's own profile record, never by the
        # caller: a candidate bundle is clicked through its candidate title, and a title that does
        # not match the bundle this wrapper/bundle id names is refused before any click.
        declared_entry_title(manifest, context.get("plugin_title"))
        verify_registered_wrapper(
            context["registration_path"], context["wrapper_path"], context["wrapper_sha256"]
        )
        ticket = read_bootstrap_trigger(
            context["sidecar_path"],
            config=config,
            process=observed,
            wrapper_path=context["wrapper_path"],
            bundle_id=context["bundle_id"],
            secret=read_secret(config),
        )
        if ticket is None or ticket["challenge"] != payload["request_id"]:
            raise UIWorkerError("BOOTSTRAP_INTENT_MISMATCH")
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetWindow.restype = wintypes.HWND
    user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetAncestor.restype = wintypes.HWND
    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetClassNameW.restype = ctypes.c_int
    for name in ("IsWindow", "IsWindowVisible", "IsWindowEnabled", "SetForegroundWindow"):
        getattr(user32, name).argtypes = [wintypes.HWND]
        getattr(user32, name).restype = wintypes.BOOL
    enum_callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows.argtypes = [enum_callback, wintypes.LPARAM]
    user32.EnumWindows.restype = wintypes.BOOL
    # Raising the owned window is a thread-level operation: a background process cannot take the
    # foreground by itself, so the call is made with input attached to the thread that currently
    # owns the foreground (and to the target's own thread). Nothing is ever clicked on the strength
    # of the request - every round is verified through GetForegroundWindow before the click.
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetCurrentThreadId.restype = wintypes.DWORD
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.ShowWindow.restype = wintypes.BOOL
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.IsIconic.restype = wintypes.BOOL
    user32.BringWindowToTop.argtypes = [wintypes.HWND]
    user32.BringWindowToTop.restype = wintypes.BOOL
    user32.SetActiveWindow.argtypes = [wintypes.HWND]
    user32.SetActiveWindow.restype = wintypes.HWND
    user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
    user32.AttachThreadInput.restype = wintypes.BOOL

    def pid_of(hwnd: int) -> int:
        value = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(value))
        return value.value

    def foreground_owner(hwnd: int) -> dict[str, Any]:
        """Which program holds the foreground: image name and window class, never a title."""
        owner_pid = pid_of(hwnd) if hwnd else 0
        image = None
        if owner_pid:
            try:
                import psutil

                image = psutil.Process(owner_pid).name()
            except Exception:  # noqa: BLE001 - an unreadable process stays unnamed
                image = None
        buffer = ctypes.create_unicode_buffer(128)
        length = user32.GetClassNameW(hwnd, buffer, 128) if hwnd else 0
        return {
            "foreground_null": not hwnd,
            "foreground_image": image,
            "foreground_class": buffer.value[:length] if length else None,
            "foreground_same_process": bool(owner_pid) and owner_pid == identity["pid"],
        }

    def windows() -> list[int]:
        found = []

        @enum_callback
        def collect(hwnd: int, unused: int) -> bool:
            if pid_of(hwnd) == identity["pid"] and user32.IsWindowVisible(hwnd):
                found.append(hwnd)
            return len(found) < 32

        user32.EnumWindows(collect, 0)
        if len(found) >= 32:
            raise UIWorkerError("UI_WINDOW_LIMIT")
        return found

    desktop = Desktop(backend="uia")

    def menu_bar_host(hwnd: int) -> bool:
        """Whether this top-level window is a host the reviewed click could actually walk."""
        try:
            window_probe = desktop.window(handle=hwnd).wrapper_object()
            _menu_bars(window_probe, deadline=deadline)
        except UIWorkerError:
            return False
        except Exception:  # noqa: BLE001 - an unreadable window is not a candidate host
            return False
        return True

    _diagnostic_stage("owner_resolution")
    owner = payload.get("owner_hwnd")
    owner_evidence: dict[str, Any] | None = None
    if owner is None:
        candidates = [hwnd for hwnd in windows() if not user32.GetWindow(hwnd, 4)]
        if not candidates:
            raise UIWorkerError("UI_OWNER_WINDOW_REQUIRED")
        if payload.get("action") == "bootstrap":
            # MD's Qt main frame has a distinct native window class. Resolve
            # that exact process-owned frame before asking UIA for descendants:
            # cold accessibility enumeration of every candidate can block
            # inside Qt before our menu search starts. Actual menu selectors
            # and focus/identity checks still approve the input below.
            native_hosts = []
            for hwnd in candidates:
                native_class = ctypes.create_unicode_buffer(128)
                user32.GetClassNameW(hwnd, native_class, len(native_class))
                if re.fullmatch(r"Qt[0-9]+QWindowIcon", native_class.value):
                    native_hosts.append(hwnd)
            if len(native_hosts) == 1:
                owner = native_hosts[0]
                owner_evidence = {
                    "owner_candidates": candidates,
                    "menu_bar_hosts": [],
                    "selection": "unique_md_qt_main_frame",
                    "host_wait_seconds": 0,
                }
        # The owner is decided by evidence - the window that carries the menu the reviewed click
        # walks - never by the count of visible windows. A start-up window or a main frame whose
        # title bar is still being built is waited out inside the caller's own budget instead of
        # being taken as the click target, and a tie is refused rather than guessed at.
        host_started = time.monotonic()
        host_deadline = min(deadline, host_started + OWNER_HOST_WAIT_SECONDS)
        while owner is None:
            hosts = [hwnd for hwnd in candidates if menu_bar_host(hwnd)]
            waited = round(time.monotonic() - host_started, 3)
            owner_evidence = {
                "owner_candidates": candidates,
                "menu_bar_hosts": hosts,
                "selection": "unique_menu_bar_host" if len(hosts) == 1 else None,
                "host_wait_seconds": waited,
            }
            if len(hosts) == 1:
                owner = hosts[0]
                break
            if len(hosts) > 1:
                refusal = UIWorkerError("UI_OWNER_WINDOW_AMBIGUOUS")
                refusal.observation = owner_evidence
                raise refusal
            remaining = host_deadline - time.monotonic()
            if remaining <= 0:
                refusal = UIWorkerError("UI_OWNER_WINDOW_REQUIRED")
                refusal.observation = owner_evidence
                raise refusal
            time.sleep(min(OWNER_HOST_POLL_SECONDS, remaining))
            candidates = [hwnd for hwnd in windows() if not user32.GetWindow(hwnd, 4)]
            if not candidates:
                raise UIWorkerError("UI_OWNER_WINDOW_REQUIRED")
    if not user32.IsWindow(owner) or pid_of(owner) != identity["pid"]:
        raise UIWorkerError("UI_OWNER_MISMATCH")
    _diagnostic_stage("owner_wrapper")
    window = desktop.window(handle=owner).wrapper_object()
    generation = (owner, tuple(window.element_info.runtime_id or ()))

    def owned_menu_popup(hwnd: int) -> bool:
        """Whether a window is *this* MD window's own menu popup, and not another application.

        MD's menus are separate top-level Qt windows (a click on the menu bar opens one and it is
        not rooted at the main window), so a reviewed click that opens a menu would otherwise find
        its own menu in the foreground and refuse every following step. The popup is accepted only
        when it belongs to the same process, sits under the owned window's own UIA identity and is
        a menu element - a foreign window, a dialog or anything else still refuses.
        """
        if pid_of(hwnd) != identity["pid"]:
            return False
        try:
            element = desktop.window(handle=hwnd).wrapper_object()
            return _owned_menu_popup_matches(element, window)
        except Exception:  # noqa: BLE001 - an unreadable window is not an accepted popup
            return False

    def check_owned_modals() -> None:
        if not user32.IsWindowEnabled(owner):
            raise UIWorkerError("USER_INPUT_REQUIRED")
        for hwnd in windows():
            if hwnd == owner or user32.GetAncestor(hwnd, 3) != owner:
                continue
            popup = desktop.window(handle=hwnd).wrapper_object()
            if popup.element_info.control_type == "Window":
                native_class = ctypes.create_unicode_buffer(128)
                user32.GetClassNameW(hwnd, native_class, len(native_class))
                if _owned_window_blocks_input(
                    native_class.value, foreground=hwnd == user32.GetForegroundWindow()
                ):
                    raise UIWorkerError("USER_INPUT_REQUIRED")

    def check_focus(*, allow_owned_popup: bool = False) -> None:
        check_owned_modals()
        foreground = user32.GetForegroundWindow()
        rooted = (
            pid_of(foreground) == identity["pid"] and user32.GetAncestor(foreground, 3) == owner
        )
        if not rooted and not (allow_owned_popup and owned_menu_popup(foreground)):
            error = UIWorkerError("UI_FOCUS_MISMATCH")
            error.observation = {
                "kind": "unsigned_focus_observation",
                "expected_owner": owner,
                "foreground_hwnd": foreground,
                "foreground_pid": pid_of(foreground),
                "foreground_root_owner": user32.GetAncestor(foreground, 3),
                "allow_owned_popup": allow_owned_popup,
                **foreground_owner(foreground),
            }
            raise error
        current = desktop.window(handle=owner).wrapper_object()
        if (owner, tuple(current.element_info.runtime_id or ())) != generation:
            raise UIWorkerError("UI_WINDOW_GENERATION_CHANGED")

    def roots() -> list[Any]:
        # Search menu subtrees, never the entire MD canvas/property tree.
        current = desktop.window(handle=owner).wrapper_object()
        return _menu_roots(
            current,
            owner=owner,
            pid=identity["pid"],
            handles=windows(),
            pid_of=pid_of,
            root_owner=lambda hwnd: user32.GetAncestor(hwnd, 3),
            wrap_window=lambda hwnd: desktop.window(handle=hwnd).wrapper_object(),
            owned_menu_popup=owned_menu_popup,
            deadline=deadline,
        )

    def foreground_ready(*, allow_owned_popup: bool = False) -> bool:
        foreground = user32.GetForegroundWindow()
        if pid_of(foreground) == identity["pid"] and user32.GetAncestor(foreground, 3) == owner:
            return True
        return bool(allow_owned_popup) and owned_menu_popup(foreground)

    def focus_evidence(rounds: int, attached: list[int]) -> dict[str, Any]:
        foreground = user32.GetForegroundWindow()
        return {
            "expected_owner": owner,
            "foreground_hwnd": foreground,
            "foreground_pid": pid_of(foreground),
            "foreground_root_owner": user32.GetAncestor(foreground, 3),
            "raised_rounds": rounds,
            "attached_threads": list(attached),
            "owner_iconic": bool(user32.IsIconic(owner)),
            "owner_enabled": bool(user32.IsWindowEnabled(owner)),
            "owner_candidates": (owner_evidence or {}).get("owner_candidates"),
        }

    def acquire_foreground(
        *, budget: float, rounds: int = 3, allow_owned_popup: bool = False
    ) -> None:
        """Raise exactly this owned window, verify it, and refuse with the measured state.

        Windows gives the foreground to the foreground process; a broker-side worker is not it, so
        the request is made with input attached to the thread that owns the foreground and to the
        target's own thread. The window is restored if it is minimized, never activated blindly:
        GetForegroundWindow decides, and a window that stays behind another one is a refusal - not
        an uncertain delivery and never a click into whatever happens to be in front.
        """
        if user32.IsIconic(owner):
            # SW_RESTORE only. No dialog, prompt or credential is ever answered here.
            user32.ShowWindow(owner, 9)
        attached: list[int] = []
        stop = time.monotonic() + max(0.0, budget)
        attempt = 0
        while attempt < max(1, rounds):
            attempt += 1
            if foreground_ready(allow_owned_popup=allow_owned_popup):
                return
            current_thread = kernel32.GetCurrentThreadId()
            threads = {
                user32.GetWindowThreadProcessId(user32.GetForegroundWindow(), None),
                user32.GetWindowThreadProcessId(owner, None),
            }
            attached = []
            for thread in sorted(threads):
                if (
                    thread
                    and thread != current_thread
                    and user32.AttachThreadInput(thread, current_thread, True)
                ):
                    attached.append(int(thread))
            try:
                user32.BringWindowToTop(owner)
                user32.SetForegroundWindow(owner)
                user32.SetActiveWindow(owner)
            finally:
                for thread in attached:
                    user32.AttachThreadInput(thread, current_thread, False)
            round_deadline = min(stop, time.monotonic() + 0.8)
            while time.monotonic() < round_deadline:
                if foreground_ready(allow_owned_popup=allow_owned_popup):
                    return
                time.sleep(min(0.03, max(0.0, round_deadline - time.monotonic())))
            if time.monotonic() >= stop:
                break
        refusal = UIWorkerError("UI_FOCUS_MISMATCH")
        refusal.observation = focus_evidence(attempt, attached)
        raise refusal

    if payload["action"] == "catalog":
        items = _bounded_controls(window, deadline=deadline)
        return {
            "request_id": payload["request_id"],
            "reason_code": None,
            "controls": [
                {
                    "title": item.window_text()[:256],
                    "automation_id": str(item.element_info.automation_id or "")[:256],
                    "control_type": item.element_info.control_type,
                    "owner_hwnd": owner,
                }
                for item in items
            ],
        }
    if payload["action"] not in {
        "dispatcher",
        "bootstrap",
        "reviewed_menu",
        "reviewed_control",
        "reviewed_pointer",
    }:
        raise UIWorkerError("UI_ACTION_NOT_APPROVED")
    # Only the reviewed menu paths may act while this MD window's own menu popup holds the
    # foreground: they click exact-titled menu items resolved inside that popup. The control and
    # pointer paths keep the strict rule that the main window itself is in front.
    menu_action = payload["action"] in {"dispatcher", "bootstrap", "reviewed_menu"}
    _diagnostic_stage("input_lock")
    with desktop_input_lock(payload["timeout"]):
        if payload["action"] in {"reviewed_menu", "reviewed_control", "reviewed_pointer"}:
            # Refuse modal interaction even before attempting foreground focus.
            check_owned_modals()
        try:
            _diagnostic_stage("focus")
            window.set_focus()
        except Exception:  # noqa: BLE001 - the verified acquisition below is what gates the click
            pass

        def reviewed_dialog_window(dialog_identity):
            """The one enabled owned modal with this exact title, brought to the foreground."""
            owned = [
                hwnd
                for hwnd in windows()
                if hwnd != owner
                and user32.GetAncestor(hwnd, 3) == owner
                and desktop.window(handle=hwnd).wrapper_object().element_info.control_type
                == "Window"
            ]
            reviewed = [
                hwnd
                for hwnd in owned
                if str(desktop.window(handle=hwnd).wrapper_object().window_text() or "").strip()
                == dialog_identity["title"]
            ]
            if len(reviewed) > 1:
                raise UIWorkerError("UI_DIALOG_AMBIGUOUS")
            if not reviewed and owned:
                raise UIWorkerError("UI_DIALOG_NOT_REVIEWED")
            if not reviewed:
                raise UIWorkerError("UI_DIALOG_NOT_PRESENT")
            dialog_hwnd = reviewed[0]
            if not user32.IsWindowEnabled(dialog_hwnd):
                raise UIWorkerError("UI_DIALOG_NOT_READY")
            user32.SetForegroundWindow(dialog_hwnd)
            dialog_deadline = min(deadline, time.monotonic() + 1.0)
            while time.monotonic() < dialog_deadline:
                if user32.GetForegroundWindow() == dialog_hwnd:
                    break
                time.sleep(min(0.03, max(0.0, dialog_deadline - time.monotonic())))
            if user32.GetForegroundWindow() != dialog_hwnd:
                error = UIWorkerError("UI_FOCUS_MISMATCH")
                error.observation = {
                    "expected_dialog": dialog_hwnd,
                    "foreground_hwnd": user32.GetForegroundWindow(),
                }
                raise error
            return dialog_hwnd, desktop.window(handle=dialog_hwnd).wrapper_object()

        def exact_control(dialog, automation_id, control_type):
            matches = [
                item
                for item in _bounded_controls(dialog, deadline=deadline, max_depth=8, max_nodes=512)
                if str(item.element_info.automation_id or "") == automation_id
                and item.element_info.control_type == control_type
            ]
            if len(matches) != 1:
                raise UIWorkerError("UI_CONTROL_UNRESOLVED")
            return matches[0]

        if payload["action"] == "reviewed_form":
            form = payload["reviewed_form"]
            dialog_hwnd, dialog = reviewed_dialog_window(form["dialog"])
            fresh = observe_process_identity(identity["pid"])
            if any(
                fresh[key] != identity[key]
                for key in ("pid", "process_created_at", "executable_identity")
            ):
                raise UIWorkerError("UI_PROCESS_IDENTITY_MISMATCH")
            observed, attempted = [], False
            for step in form["steps"]:
                control = exact_control(dialog, step["automation_id"], step["control_type"])
                try:
                    attempted = True
                    readback = apply_form_step(control, step)
                except Exception as error:
                    raise UIWorkerError(
                        "UI_FORM_STEP_UNCERTAIN", delivery_uncertain=attempted
                    ) from error
                observed.append(
                    {
                        "automation_id": step["automation_id"],
                        "operation": step["operation"],
                        **readback,
                    }
                )
                if not readback["matched"]:
                    error = UIWorkerError("UI_FORM_READBACK_MISMATCH")
                    error.observation = {"kind": "unsigned_form_observation", "steps": observed}
                    raise error
            # Setting fields is not confirming the dialog; the reviewed confirm is a separate step.
            reply = collect_action_evidence(payload["request_id"], None, attempted=True)
            reply["form_observation"] = {
                "dialog_hwnd": dialog_hwnd,
                "dialog_title": form["dialog"]["title"],
                "steps": observed,
                "confirmed": False,
            }
            return reply
        if payload["action"] == "reviewed_dialog":
            dialog_identity = payload["reviewed_dialog"]
            confirm_identity = payload["reviewed_confirm"]
            dialog_hwnd, dialog = reviewed_dialog_window(dialog_identity)
            matches = [
                exact_control(
                    dialog, confirm_identity["automation_id"], confirm_identity["control_type"]
                )
            ]
            fresh = observe_process_identity(identity["pid"])
            if any(
                fresh[key] != identity[key]
                for key in ("pid", "process_created_at", "executable_identity")
            ):
                raise UIWorkerError("UI_PROCESS_IDENTITY_MISMATCH")
            attempted = False
            try:
                attempted = True
                matches[0].click_input()
            except Exception as error:
                raise UIWorkerError("UI_TRIGGER_UNCERTAIN", delivery_uncertain=attempted) from error
            # A confirmed dialog is an observation with action_verified=false: the semantic
            # observer still has to measure whatever the dialog was supposed to change.
            reply = collect_action_evidence(payload["request_id"], None, attempted=True)
            reply["dialog_observation"] = {
                "dialog_hwnd": dialog_hwnd,
                "dialog_title": dialog_identity["title"],
                "confirm": dict(confirm_identity),
            }
            return reply
        acquire_foreground(
            budget=min(FOREGROUND_ACQUIRE_SECONDS, deadline - time.monotonic()),
            rounds=FOREGROUND_ROUNDS,
            allow_owned_popup=menu_action,
        )
        check_focus(allow_owned_popup=menu_action)
        if payload["action"] == "reviewed_pointer":
            gesture = payload["reviewed_pointer"]
            user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
            user32.GetClientRect.restype = wintypes.BOOL
            user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
            user32.ClientToScreen.restype = wintypes.BOOL
            rect = wintypes.RECT()
            if not user32.GetClientRect(owner, ctypes.byref(rect)):
                raise UIWorkerError("UI_CLIENT_RECT_UNAVAILABLE")
            origin = wintypes.POINT(rect.left, rect.top)
            if not user32.ClientToScreen(owner, ctypes.byref(origin)):
                raise UIWorkerError("UI_CLIENT_RECT_UNAVAILABLE")
            client_rect = (origin.x, origin.y, rect.right - rect.left, rect.bottom - rect.top)
            start = map_pointer_point(client_rect, gesture["start"])
            observation = {
                "kind": gesture["kind"],
                "button": gesture["button"],
                "conditions": gesture["conditions"],
                "client_rect": list(client_rect),
                "start": list(start),
                "window_generation": [generation[0], list(generation[1])],
            }
            attempted = False
            try:
                from pywinauto import mouse

                check_focus()
                attempted = True
                if gesture["kind"] == "pointer_click":
                    mouse.click(coords=start, button=gesture["button"])
                else:
                    end = map_pointer_point(client_rect, gesture["end"])
                    observation["end"] = list(end)
                    mouse.move(coords=start)
                    mouse.press(button=gesture["button"], coords=start)
                    mouse.move(coords=end, duration=gesture["duration"])
                    mouse.release(button=gesture["button"], coords=end)
            except UIWorkerError:
                raise
            except Exception as error:
                raise UIWorkerError("UI_TRIGGER_UNCERTAIN", delivery_uncertain=attempted) from error
            # A delivered gesture is an observation with declared conditions. It never claims
            # action_verified, and the semantic observer still has to measure the effect.
            reply = collect_action_evidence(payload["request_id"], None, attempted=True)
            reply["pointer_observation"] = observation
            return reply
        if payload["action"] == "reviewed_menu":
            attempted = False
            previous_id = None
            try:
                for index, titles in enumerate(payload["reviewed_menu"]["menu_path"]):
                    check_focus()
                    current = desktop.window(handle=owner).wrapper_object()
                    menu_roots = _menu_bars(current, deadline=deadline) if index == 0 else roots()
                    if len(menu_roots) > 16:
                        raise UIWorkerError("UI_MENU_ROOT_LIMIT")
                    target = resolve_scoped_selector(
                        menu_roots,
                        titles=set(titles),
                        deadline=deadline,
                        excluded_runtime_id=previous_id,
                        exact_titles=True,
                    )
                    previous_id = tuple(target.element_info.runtime_id or ())
                    fresh = observe_process_identity(identity["pid"])
                    if any(
                        fresh[key] != identity[key]
                        for key in ("pid", "process_created_at", "executable_identity")
                    ):
                        raise UIWorkerError("UI_PROCESS_IDENTITY_MISMATCH")
                    check_focus()
                    if time.monotonic() >= deadline:
                        raise UIWorkerError("UI_SEARCH_TIMEOUT")
                    attempted = True
                    target.click_input()
                    if index + 1 < len(payload["reviewed_menu"]["menu_path"]):
                        time.sleep(min(0.15, max(0.0, deadline - time.monotonic())))
            except UIWorkerError as error:
                error.delivery_uncertain = error.delivery_uncertain or attempted
                raise
            except Exception as error:
                raise UIWorkerError("UI_TRIGGER_UNCERTAIN", delivery_uncertain=attempted) from error
            return collect_action_evidence(payload["request_id"], None, attempted=True)
        if payload["action"] == "reviewed_control":
            selector = payload["reviewed_control"]
            attempted = False
            try:
                check_focus()
                # A reviewed exact identity may sit deeper than the catalog walk bound (the
                # Animation Editor record toggle does), so this action uses a deeper but
                # still bounded walk. The selector is installer-owned and exact.
                matches = [
                    item
                    for item in _bounded_controls(
                        window, deadline=deadline, max_depth=14, max_nodes=2048
                    )
                    if str(item.element_info.automation_id or "") == selector["automation_id"]
                    and item.element_info.control_type == selector["control_type"]
                ]
                if len(matches) != 1:
                    raise UIWorkerError("UI_CONTROL_UNRESOLVED")
                fresh = observe_process_identity(identity["pid"])
                if any(
                    fresh[key] != identity[key]
                    for key in ("pid", "process_created_at", "executable_identity")
                ):
                    raise UIWorkerError("UI_PROCESS_IDENTITY_MISMATCH")
                if time.monotonic() >= deadline:
                    raise UIWorkerError("UI_SEARCH_TIMEOUT")
                check_focus()
                attempted = True
                matches[0].click_input()
            except UIWorkerError as error:
                error.delivery_uncertain = error.delivery_uncertain or attempted
                raise
            except Exception as error:
                raise UIWorkerError("UI_TRIGGER_UNCERTAIN", delivery_uncertain=attempted) from error
            return collect_action_evidence(payload["request_id"], None, attempted=True)
        # Once the top-level Plugin menu is open, the window is no longer in the pristine state
        # this attempt started from: a later refusal inside this block is reported as an uncertain
        # delivery, so a caller can never read it as "nothing happened, click again".
        menu_opened = False
        try:
            _diagnostic_stage("menu_roots")
            top_roots = _menu_bars(
                window, deadline=deadline, wait_for_publication=payload.get("action") == "bootstrap"
            )
            _diagnostic_stage("plugin_selector")
            top = resolve_scoped_selector(
                top_roots, titles={"Plugin", "Plugins", "플러그인"}, deadline=deadline
            )
            entry_titles = {payload.get("plugin_title") or PLUGIN_TITLE}
            nested_titles = {"Plugin", "Plugins", "플러그인"}
            top_identity = tuple(top.element_info.runtime_id or ())

            def resolve_entry() -> Any:
                # Reacquire every control from the live tree; no pre-menu selector is ever reused.
                return resolve_scoped_selector(
                    roots(), titles=entry_titles, deadline=deadline, diagnostic="entry"
                )

            def resolve_nested() -> Any:
                _diagnostic_stage("nested_selector")
                return resolve_scoped_selector(
                    roots(),
                    titles=nested_titles,
                    deadline=deadline,
                    excluded_runtime_id=top_identity,
                    diagnostic="nested",
                )

            def check_menu_scope():
                if time.monotonic() >= deadline:
                    raise UIWorkerError("UI_SEARCH_TIMEOUT")
                check_focus(allow_owned_popup=True)
                fresh = observe_process_identity(identity["pid"])
                if any(
                    fresh[key] != identity[key]
                    for key in ("pid", "process_created_at", "executable_identity")
                ):
                    raise UIWorkerError("UI_PROCESS_IDENTITY_MISMATCH")
                if time.monotonic() >= deadline:
                    raise UIWorkerError("UI_SEARCH_TIMEOUT")

            def acquire_entry():
                _diagnostic_stage("entry_selector")
                return _passive_menu_selector(resolve_entry, check_menu_scope, deadline=deadline)

            def menu_popup_open() -> bool:
                """Whether this window's own menu popup is open right now (menu roots only).

                The dispatcher entry exists only inside that popup, so a reviewed click that
                left no popup open delivered no entry input: a refusal after it is recorded as
                one that happened before the entry click instead of one that may have landed.
                """
                try:
                    if owned_menu_popup(user32.GetForegroundWindow()):
                        return True
                    return any(node.element_info.control_type == "Menu" for node in roots())
                except Exception:  # noqa: BLE001 - an unreadable menu is not an opened menu
                    return False

            def observe_menu_popup() -> bool:
                opened = menu_popup_open()
                _diagnostic_stage("menu_popup_open" if opened else "menu_popup_absent")
                return opened

            menu_opened = owned_menu_popup(user32.GetForegroundWindow())
            target = None
            if menu_opened:
                # This window already has a menu open: the entry (or the entry's own submenu) is
                # used as it is. Clicking the top-level title again would toggle the menu closed.
                try:
                    target = acquire_entry()
                except UIWorkerError as missing:
                    if missing.reason_code != "UI_TARGET_NOT_FOUND":
                        raise
                if target is None:
                    try:
                        nested_open = resolve_nested()
                    except UIWorkerError as missing:
                        if missing.reason_code != "UI_TARGET_NOT_FOUND":
                            raise
                        refusal = UIWorkerError("UI_MENU_STATE_UNEXPECTED")
                        if hasattr(missing, "observation"):
                            refusal.observation = missing.observation
                        raise refusal from missing
                    check_menu_scope()
                    nested_open.click_input()
                    check_menu_scope()
                    menu_opened = observe_menu_popup() or menu_opened
                    target = acquire_entry()  # live submenu leaf, or refuse without toggling top
            if target is None:
                check_menu_scope()
                _diagnostic_stage("plugin_menu_input")
                top.click_input()
                # The top-level click only opens the menu; the entry inside it is the reviewed
                # trigger. What that click actually produced decides the delivery flag.
                menu_opened = observe_menu_popup() or menu_opened
                for depth in range(2):
                    check_menu_scope()
                    try:
                        target = acquire_entry()
                        break
                    except UIWorkerError as error:
                        if error.reason_code != "UI_TARGET_NOT_FOUND" or depth:
                            raise
                        nested_open = resolve_nested()
                        check_menu_scope()
                        nested_open.click_input()
                        menu_opened = observe_menu_popup() or menu_opened
                if target is None:
                    raise UIWorkerError("UI_TARGET_NOT_FOUND")
            check_menu_scope()
            # Revalidate kernel creation time immediately before the potentially
            # mutating trigger; no automatic retry after this point.
            fresh = observe_process_identity(identity["pid"])
            if any(
                fresh[key] != identity[key]
                for key in ("pid", "process_created_at", "executable_identity")
            ):
                raise UIWorkerError("UI_PROCESS_IDENTITY_MISMATCH")
            check_focus(allow_owned_popup=True)
            if time.monotonic() >= deadline:
                raise UIWorkerError("UI_SEARCH_TIMEOUT", delivery_uncertain=menu_opened)
            try:
                _diagnostic_stage("entry_input")
                target.click_input()
            except Exception as error:
                raise UIWorkerError("UI_TRIGGER_UNCERTAIN", delivery_uncertain=True) from error
        except UIWorkerError as error:
            error.delivery_uncertain = error.delivery_uncertain or menu_opened
            raise
        except Exception as error:
            raise UIWorkerError("UI_TRIGGER_UNCERTAIN", delivery_uncertain=menu_opened) from error
    reply = collect_action_evidence(payload["request_id"], None, attempted=True)
    # Which window the reviewed click was delivered to, and where the foreground actually was.
    # Recorded on the success path too: "the click landed on the owned window" is then a measured
    # fact in the caller's receipt instead of an assumption about the environment.
    reply["window_evidence"] = {
        "owner_hwnd": owner,
        "owner_selection": (owner_evidence or {}).get("selection"),
        "owner_candidates": (owner_evidence or {}).get("owner_candidates"),
        "menu_bar_hosts": (owner_evidence or {}).get("menu_bar_hosts"),
        "foreground_hwnd": user32.GetForegroundWindow(),
        "plugin_title": payload.get("plugin_title") or PLUGIN_TITLE,
        "action": payload["action"],
    }
    return reply


def invoke_bounded_action(payload: dict[str, Any]) -> dict[str, Any]:
    """Child entry seam. Caller-visible inputs are restricted by UIWorkerClient."""
    return _windows_action(payload)


def _worker_main() -> None:
    global _diagnostic_active, _diagnostic_stage_count, _diagnostic_context
    if os.name == "nt":
        # This disposable client owns no GUI windows. UI Automation requires
        # its COM caller to use MTA; choose it before importing pywinauto or
        # comtypes instead of inheriting an accidental STA initialization.
        sys.coinit_flags = 0
    from .shared.codec import canonical_bytes, loads

    payload = loads(sys.stdin.buffer.read(64 * 1024 + 1))
    _validate_worker_payload(payload)
    _diagnostic_active, _diagnostic_stage_count = True, 0
    start = time.monotonic_ns()
    _diagnostic_context = {
        "request_id": payload["request_id"],
        "start_ns": start,
        "deadline_ns": start + int(float(payload["timeout"]) * 1e9),
        "events": [],
    }
    trace_armed = _arm_timeout_trace(float(payload["timeout"]))
    try:
        reply = invoke_bounded_action(payload)
    except UIWorkerError as error:
        reply = collect_action_evidence(
            payload["request_id"], error.reason_code, attempted=error.delivery_uncertain
        )
        if hasattr(error, "observation"):
            reply["observation"] = error.observation
        _with_caught_exception(reply, error)
    except Exception as error:
        # Unexpected worker failures may follow input delivery. Do not emit raw
        # exception text, native objects, window contents or credentials.
        reply = collect_action_evidence(
            payload["request_id"], "UI_WORKER_UNCERTAIN", attempted=True
        )
        _with_caught_exception(reply, error)
    finally:
        if trace_armed:
            _cancel_timeout_trace()
        _diagnostic_stage("worker_return")
        _diagnostic_active = False
    reply.setdefault("ui_worker_diagnostic", {})["transport_trace"] = sanitize_transport_trace(
        _diagnostic_context
    )
    _diagnostic_context = None
    raw = canonical_bytes(reply)
    if len(raw) > MAX_REPLY_BYTES:
        raise ValueError("Worker response too large")
    sys.stdout.buffer.write(raw)
    sys.stdout.buffer.flush()


if __name__ == "__main__" and sys.argv[1:] == ["--worker"]:
    _worker_main()
