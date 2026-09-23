"""WP14A: bounded UIA subprocess and dispatcher trigger, with no Windows import on load.

UIWorkerClient(pid) is a ui_factory-compatible construction seam. Bind the full
bootstrap identity before use. WP14B general actions deliberately require their
own reviewed adapter; this worker cannot confirm authentication dialogs.
"""
from __future__ import annotations

import math
import os
import subprocess
import sys
import tempfile
import time
import uuid
from collections import deque
from pathlib import Path
from typing import Any

PLUGIN_TITLE = "MarvD MCP Dispatcher v3"


def supported_plugin_titles() -> tuple[str, ...]:
    """The plugin entry titles this reviewed seam may target.

    The legacy title belongs to the v3 dispatcher; the candidate title is the one the candidate
    bundle's own manifest declares (04.A). Anything else is refused: the entry a click can reach is
    decided by the installed registry, and the candidate title is only honoured for a bundle whose
    verified profile declares it (see _windows_action).
    """
    from .shared.bootstrap import CANDIDATE_PROFILE_TITLE

    return (PLUGIN_TITLE, CANDIDATE_PROFILE_TITLE)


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

    declared = plugin_title_for_profile(bundled_profile(manifest).get("title"))
    if requested != declared:
        raise UIWorkerError("UI_PLUGIN_TITLE_PROFILE_MISMATCH")
    return declared
MAX_NODES = 256
MAX_DEPTH = 6
MAX_REPLY_BYTES = 128 * 1024
MAX_MENU_TITLE = 256

# One per-user desktop input lock shared by every instance and config root. The disposable child
# owns it, so a dead parent cannot leave an unlocked child injecting input; the holder is
# serialised per user, not per process, which is what AC-084 measures.
DESKTOP_INPUT_LOCK_NAME = "desktop-input"
DESKTOP_INPUT_LOCK_DIRECTORY = Path(tempfile.gettempdir()) / "marvd-mcp-desktop-input"
DESKTOP_INPUT_LOCK_TIMEOUT_SECONDS = 2.0


def desktop_input_lock(timeout: float) -> Any:
    """Return the per-user input lock. The bounded action path must obtain it before clicking."""
    from .lock import InterProcessLock
    return InterProcessLock(DESKTOP_INPUT_LOCK_NAME,
                            timeout=min(DESKTOP_INPUT_LOCK_TIMEOUT_SECONDS, timeout),
                            directory=DESKTOP_INPUT_LOCK_DIRECTORY)

POINTER_BUTTONS = ("left", "right", "middle")
MAX_POINTER_DRAG_SECONDS = 2.0
POINTER_CONDITION_FIELDS = ("viewport", "zoom", "tool_mode", "target")
POINTER_ARGUMENTS = {"pointer_click": ("x", "y"),
                     "pointer_drag": ("x", "y", "end_x", "end_y")}
DIALOG_CONTROL_TYPES = ("Button", "CheckBox", "Hyperlink", "MenuItem")


def validate_reviewed_dialog(dialog: Any, confirm: Any) -> dict[str, Any]:
    """One exact installer-owned modal plus one exact control inside it.

    Only dialogs the installer classified as non-credential reach this seam; authentication,
    licence and CONNECT prompts stay user input and are refused upstream.
    """
    if type(dialog) is not dict or set(dialog) != {"title", "control_type"}:
        raise ValueError("Invalid reviewed dialog identity")
    title = dialog["title"]
    if (type(title) is not str or not title.strip() or len(title) > MAX_MENU_TITLE
            or any(ord(char) < 32 or 127 <= ord(char) <= 159 for char in title)):
        raise ValueError("Invalid reviewed dialog title")
    if dialog["control_type"] != "Window":
        raise ValueError("Invalid reviewed dialog control type")
    if type(confirm) is not dict or set(confirm) != {"automation_id", "control_type"}:
        raise ValueError("Invalid reviewed dialog confirm identity")
    automation_id = confirm["automation_id"]
    if (type(automation_id) is not str or not automation_id.strip()
            or len(automation_id) > MAX_MENU_TITLE
            or any(ord(char) < 32 for char in automation_id)):
        raise ValueError("Invalid reviewed dialog confirm automation id")
    if confirm["control_type"] not in DIALOG_CONTROL_TYPES:
        raise ValueError("Invalid reviewed dialog confirm control type")
    return {"dialog": {"title": title, "control_type": "Window"},
            "confirm": {"automation_id": automation_id, "control_type": confirm["control_type"]}}


def map_pointer_point(client_rect: tuple[int, int, int, int], point: list[float]) -> tuple[int, int]:
    """Map one normalized canvas coordinate onto absolute screen pixels.

    The gesture is expressed as a fraction of the owner window's client area, so the worker
    reports the rectangle it used instead of pretending the position is a precise garment
    coordinate. Pure arithmetic, importable without Windows.
    """
    left, top, width, height = client_rect
    if width <= 0 or height <= 0:
        raise UIWorkerError("UI_CLIENT_RECT_INVALID")
    x, y = (float(point[0]), float(point[1]))
    return (left + min(width - 1, max(0, int(round(x * width)))),
            top + min(height - 1, max(0, int(round(y * height)))))


def _pointer_point(value: Any, label: str) -> list[float]:
    if (type(value) is not list or len(value) != 2
            or any(type(item) not in (int, float) or isinstance(item, bool)
                   or not math.isfinite(item) or not 0.0 <= float(item) <= 1.0 for item in value)):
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
    required = {"kind", "start", "button", "conditions"} | ({"end"} if kind == "pointer_drag" else set())
    if not required <= set(gesture) or set(gesture) - required - {"duration"}:
        raise ValueError("Invalid reviewed pointer envelope")
    button = gesture["button"]
    if button not in POINTER_BUTTONS:
        raise ValueError("Invalid reviewed pointer button")
    conditions = gesture["conditions"]
    if (type(conditions) is not dict or set(conditions) != set(POINTER_CONDITION_FIELDS)
            or type(conditions["zoom"]) not in (int, float) or isinstance(conditions["zoom"], bool)
            or not math.isfinite(conditions["zoom"]) or not 0.01 <= float(conditions["zoom"]) <= 100.0):
        raise ValueError("Invalid reviewed pointer conditions")
    labels = {}
    for name in ("viewport", "tool_mode", "target"):
        text = conditions[name]
        if type(text) is not str or not text.strip() or len(text) > MAX_MENU_TITLE:
            raise ValueError("Invalid reviewed pointer conditions")
        labels[name] = text.strip()
    result = {"kind": kind, "start": _pointer_point(gesture["start"], "start"), "button": button,
              "conditions": {"viewport": labels["viewport"], "zoom": float(conditions["zoom"]),
                             "tool_mode": labels["tool_mode"], "target": labels["target"]}}
    if kind == "pointer_drag":
        result["end"] = _pointer_point(gesture["end"], "end")
        duration = gesture.get("duration", 0.0)
        if (type(duration) not in (int, float) or isinstance(duration, bool)
                or not math.isfinite(duration) or not 0.0 <= float(duration) <= MAX_POINTER_DRAG_SECONDS):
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
            if (type(title) is not str or not title.strip() or len(title) > MAX_MENU_TITLE
                    or any(ord(char) < 32 or 127 <= ord(char) <= 159 for char in title)):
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
    if (type(payload) is not dict or not required <= set(payload)
            or set(payload) - required - {"reviewed_menu", "reviewed_control", "reviewed_pointer",
                                          "reviewed_dialog", "reviewed_confirm", "plugin_title"}):
        raise ValueError("Invalid worker envelope")
    # The entry title is optional in the envelope (an envelope without one is the legacy entry) and
    # is always checked against the titles this seam may target.
    if (payload.get("plugin_title") or PLUGIN_TITLE) not in supported_plugin_titles():
        raise ValueError("UI_PLUGIN_TITLE_UNSUPPORTED")
    action = payload["action"]
    if type(action) is not str or action not in {"bootstrap", "dispatcher", "catalog",
                                                 "reviewed_menu", "reviewed_control",
                                                 "reviewed_pointer", "reviewed_dialog"}:
        raise ValueError("Invalid worker action")
    if type(payload["request_id"]) is not str or str(uuid.UUID(payload["request_id"])) != payload["request_id"]:
        raise ValueError("Request ID must be a canonical UUID")
    budget = payload["timeout"]
    if type(budget) not in (int, float) or not math.isfinite(budget) or not 0 < budget <= 30:
        raise ValueError("Invalid trigger budget")
    owner = payload["owner_hwnd"]
    if owner is not None and (type(owner) is not int or owner <= 0):
        raise ValueError("Invalid owner window")
    if action == "reviewed_menu":
        reviewed = payload.get("reviewed_menu")
        if payload["bootstrap"] is not None or type(reviewed) is not dict or set(reviewed) != {"menu_path"}:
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
    envelopes = {"reviewed_menu": {"reviewed_menu"}, "reviewed_control": {"reviewed_control"},
                 "reviewed_pointer": {"reviewed_pointer"},
                 "reviewed_dialog": {"reviewed_dialog", "reviewed_confirm"}}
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


def collect_action_evidence(request_id: str, reason_code: str | None,
                            *, attempted: bool) -> dict[str, Any]:
    # UI success is never a native API receipt or evidence of a completed edit.
    return {"request_id": request_id, "transport_state": "uncertain" if attempted else "not_submitted",
            "api_outcome": "unknown" if attempted else "not_called",
            "effect_state": "unknown" if attempted else "none", "reason_code": reason_code,
            "trigger_attempted": attempted, "action_verified": False,
            "evidence_origin": "host_observation"}


class UIWorkerClient:
    def __init__(self, pid: int | None = None, *, instance: dict[str, Any] | None = None,
                 owner_hwnd: int | None = None, plugin_title: str = PLUGIN_TITLE,
                 timeout: float = 8.0):
        if isinstance(timeout, bool) or not math.isfinite(timeout) or not 0 < timeout <= 30:
            raise ValueError("UI worker timeout must be in (0, 30] seconds")
        if plugin_title not in supported_plugin_titles():
            raise ValueError("UI_PLUGIN_TITLE_UNSUPPORTED")
        if pid is not None and (type(pid) is not int or pid <= 0):
            raise ValueError("Invalid PID")
        self.pid, self.instance, self.owner_hwnd = pid, None, owner_hwnd
        # The target entry title belongs to the verified bundle/profile this client came from.
        self.plugin_title = plugin_title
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

    def bootstrap_dispatcher(self, *, sidecar_path: str | Path, wrapper_path: str | Path,
                             bundle_id: str, expected_wrapper_sha256: str,
                             registration_path: str | Path) -> dict[str, Any]:
        """Explicit bootstrap-only trigger using kernel identity, without a session nonce.

        Then call bootstrap_probe(expected_challenge=reply['bootstrap_challenge'])
        and bind the authenticated returned instance. No automatic retry is made.
        """
        from .shared.bootstrap import (observe_process_identity, prepare_bootstrap_trigger,
                                       retire_expired_bootstrap_intent)
        if self.pid is None:
            raise UIWorkerError("BOOTSTRAP_PID_REQUIRED")
        # A receipt older than the freshness bound makes the runtime re-bootstrap; the single
        # publication path refuses to overwrite a pending intent, so an intent that has already
        # expired is archived through the reviewed helper first. A live one is never touched.
        from .shared.config_codec import load_bridge_config, read_secret
        retire_expired_bootstrap_intent(sidecar_path, pid=self.pid,
                                        secret=read_secret(load_bridge_config(sidecar_path)))
        process = observe_process_identity(self.pid)
        ticket = prepare_bootstrap_trigger(
            sidecar_path, process=process, wrapper_path=wrapper_path, bundle_id=bundle_id,
            expected_wrapper_sha256=expected_wrapper_sha256, registration_path=registration_path,
            lifetime_seconds=min(60, self.timeout + 15),
        )
        context = {"sidecar_path": str(Path(sidecar_path).resolve()),
                   "wrapper_path": str(Path(wrapper_path).resolve()), "bundle_id": bundle_id,
                   "wrapper_sha256": expected_wrapper_sha256,
                   "registration_path": str(Path(registration_path).resolve()),
                   "process": ticket["process"], "challenge": ticket["challenge"],
                   "plugin_title": self.plugin_title}
        reply = self._run("bootstrap", ticket["challenge"], bootstrap=context)
        reply["bootstrap_challenge"] = ticket["challenge"]
        return reply

    def _run(self, action: str, request_id: str, timeout: float | None = None,
             bootstrap: dict[str, Any] | None = None,
             reviewed_menu: dict[str, Any] | None = None,
             reviewed_control: dict[str, Any] | None = None,
             reviewed_pointer: dict[str, Any] | None = None,
             reviewed_dialog: dict[str, Any] | None = None,
             reviewed_confirm: dict[str, Any] | None = None) -> dict[str, Any]:
        from .shared.codec import canonical_bytes, loads
        if self.instance is None and bootstrap is None:
            raise UIWorkerError("BOOTSTRAP_REQUIRED")
        budget = self.timeout if timeout is None else min(self.timeout, timeout)
        if isinstance(budget, bool) or not math.isfinite(budget) or budget <= 0:
            raise ValueError("Invalid trigger budget")
        payload = {"action": action, "request_id": request_id,
                   "instance": self.instance if bootstrap is None else bootstrap["process"],
                   "owner_hwnd": self.owner_hwnd, "timeout": budget, "bootstrap": bootstrap,
                   "plugin_title": self.plugin_title}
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
        _validate_worker_payload(payload)
        kwargs: dict[str, Any] = {"stdin": subprocess.PIPE, "stdout": subprocess.PIPE,
                                  "stderr": subprocess.DEVNULL}
        if os.name == "nt":
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        try:
            child = subprocess.Popen([sys.executable, "-m", "marvd_mcp.ui_worker", "--worker"], **kwargs)
        except OSError as error:
            raise UIWorkerError("UI_WORKER_START_FAILED") from error
        try:
            output, _ = child.communicate(canonical_bytes(payload), timeout=budget)
        except subprocess.TimeoutExpired:
            # Only this Popen child is terminated. Never enumerate/kill MD.
            child.kill()
            try:
                child.communicate(timeout=1)
            except subprocess.TimeoutExpired:
                raise UIWorkerError("UI_WORKER_REAP_UNCERTAIN", delivery_uncertain=True) from None
            return collect_action_evidence(request_id, "UI_WORKER_TIMEOUT", attempted=True)
        if child.returncode != 0 or len(output) > MAX_REPLY_BYTES:
            return collect_action_evidence(request_id, "UI_WORKER_FAILED", attempted=True)
        try:
            reply = loads(output)
            if not isinstance(reply, dict) or reply.get("request_id") != request_id:
                raise ValueError("Worker correlation mismatch")
        except (ValueError, TypeError, UnicodeError):
            return collect_action_evidence(request_id, "UI_WORKER_REPLY_INVALID", attempted=True)
        return reply

    def invoke_dispatcher(self, request_id: str, timeout: float | None = None) -> dict[str, Any]:
        if str(uuid.UUID(request_id)) != request_id:
            raise ValueError("Request ID must be a canonical UUID")
        return self._run("dispatcher", request_id, timeout)

    def invoke_reviewed_menu(self, request_id: str, *, menu_path: list[list[str]],
                             timeout: float | None = None) -> dict[str, Any]:
        """Execute an INSTALLER-owned path supplied by the trusted executor.

        The caller must enforce approval and installation binding. This seam
        accepts no action arguments and never confirms dialogs or semantic success.
        """
        if type(request_id) is not str or str(uuid.UUID(request_id)) != request_id:
            raise ValueError("Request ID must be a canonical UUID")
        path = validate_reviewed_menu_path(menu_path)
        if timeout is not None and (type(timeout) not in (int, float)
                or not math.isfinite(timeout) or not 0 < timeout <= 30):
            raise ValueError("Invalid trigger budget")
        return self._run("reviewed_menu", request_id, timeout, reviewed_menu={"menu_path": path})

    def catalog(self, include_menus: bool = False) -> list[dict[str, Any]]:
        if include_menus:
            raise UIWorkerError("WP14B_MENU_ENUMERATION_NOT_APPROVED")
        reply = self._run("catalog", str(uuid.uuid4()))
        if reply.get("reason_code"):
            raise UIWorkerError(reply["reason_code"], delivery_uncertain=reply.get("trigger_attempted", False))
        return reply["controls"]

    def invoke_reviewed_control(self, request_id: str, *, selector: dict[str, Any],
                                timeout: float | None = None) -> dict[str, Any]:
        """Click one INSTALLER-owned control. The caller enforces approval and binding.

        Same seam as the reviewed menu: exact identity, no arguments, no dialog handling and
        no claim about semantic success.
        """
        if type(request_id) is not str or str(uuid.UUID(request_id)) != request_id:
            raise ValueError("Request ID must be a canonical UUID")
        identity = validate_reviewed_control_selector(selector)
        if timeout is not None and (type(timeout) not in (int, float)
                or not math.isfinite(timeout) or not 0 < timeout <= 30):
            raise ValueError("Invalid trigger budget")
        return self._run("reviewed_control", request_id, timeout, reviewed_control=identity)

    def invoke_reviewed_pointer(self, request_id: str, *, gesture: dict[str, Any],
                                timeout: float | None = None) -> dict[str, Any]:
        """Perform one installer-reviewed normalized canvas gesture.

        The caller owns approval plus the declared viewport/zoom/tool-mode/target conditions.
        The worker maps the position inside the observed client rectangle and returns a pointer
        observation with the rectangle it used, so the receipt is never a geometric-precision
        claim about the resulting edit.
        """
        if type(request_id) is not str or str(uuid.UUID(request_id)) != request_id:
            raise ValueError("Request ID must be a canonical UUID")
        identity = validate_reviewed_pointer_gesture(gesture)
        if timeout is not None and (type(timeout) not in (int, float)
                or not math.isfinite(timeout) or not 0 < timeout <= 30):
            raise ValueError("Invalid trigger budget")
        return self._run("reviewed_pointer", request_id, timeout, reviewed_pointer=identity)

    def invoke_reviewed_dialog(self, request_id: str, *, dialog: dict[str, Any],
                               confirm: dict[str, Any],
                               timeout: float | None = None) -> dict[str, Any]:
        """Confirm one installer-reviewed non-credential modal through the bounded worker.

        Any other owned modal, an ambiguous match or a disabled dialog fails closed, and the
        reply is a dialog observation with action_verified=false.
        """
        if type(request_id) is not str or str(uuid.UUID(request_id)) != request_id:
            raise ValueError("Request ID must be a canonical UUID")
        identity = validate_reviewed_dialog(dialog, confirm)
        if timeout is not None and (type(timeout) not in (int, float)
                or not math.isfinite(timeout) or not 0 < timeout <= 30):
            raise ValueError("Invalid trigger budget")
        return self._run("reviewed_dialog", request_id, timeout,
                         reviewed_dialog=identity["dialog"], reviewed_confirm=identity["confirm"])

    def invoke(self, action: str, selector: dict[str, Any], arguments: dict[str, Any]) -> dict[str, Any]:
        if action != "invoke_dispatcher" or selector or set(arguments) != {"request_id"}:
            raise UIWorkerError("WP14B_ACTION_NOT_APPROVED")
        return self.invoke_dispatcher(arguments["request_id"])


def _bounded_controls(root: Any, *, deadline: float, max_depth: int = MAX_DEPTH,
                      max_nodes: int = MAX_NODES) -> list[Any]:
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


def resolve_scoped_selector(roots: list[Any], *, titles: set[str], deadline: float,
                            excluded_runtime_id: tuple | None = None,
                            exact_titles: bool = False) -> Any:
    """Internal menu-only selector. No global Desktop descendants or caller overrides."""
    matches = []
    seen = set()
    for root in roots:
        for item in _bounded_controls(root, deadline=deadline):
            if item.element_info.control_type != "MenuItem":
                continue
            title = item.window_text()
            if (title if exact_titles else title.strip()) in titles:
                if item.is_visible() and item.is_enabled():
                    identity = tuple(item.element_info.runtime_id or ())
                    if identity == excluded_runtime_id or (identity and identity in seen):
                        continue
                    if identity:
                        seen.add(identity)
                    matches.append(item)
    if len(matches) != 1:
        raise UIWorkerError("UI_TARGET_AMBIGUOUS" if matches else "UI_TARGET_NOT_FOUND")
    return matches[0]


def _menu_bars(window: Any, *, deadline: float) -> list[Any]:
    bars = window.children(control_type="MenuBar")
    if not bars:
        # Observed MD 2026 title-frame host: menus live in the title-bar subtree,
        # not directly under the top-level window. Never walk the garment canvas.
        title_roots = [child for child in window.children(control_type="Group")
                       if str(child.element_info.automation_id or "").endswith(".MVTitleBar")]
        if len(title_roots) != 1:
            raise UIWorkerError("UI_MENU_ROOT_REQUIRED")
        bars = [node for node in _bounded_controls(title_roots[0], deadline=deadline)
                if node.element_info.control_type == "MenuBar"]
    if not bars or len(bars) > 8:
        raise UIWorkerError("UI_MENU_ROOT_REQUIRED")
    return bars


def _windows_action(payload: dict[str, Any]) -> dict[str, Any]:
    _validate_worker_payload(payload)
    if os.name != "nt":
        raise UIWorkerError("WINDOWS_HOST_REQUIRED")
    # All UIA/Windows dependencies load inside the disposable child only.
    import ctypes
    from ctypes import wintypes
    from pywinauto import Desktop
    from .shared.bootstrap import (
        observe_process_identity, read_bootstrap_trigger, validate_instance, verify_bundle,
        verify_registered_wrapper,
    )
    identity = payload["instance"] if payload["action"] == "bootstrap" else validate_instance(payload["instance"])
    observed = observe_process_identity(identity["pid"])
    if any(observed[key] != identity[key] for key in ("pid", "process_created_at", "executable_identity")):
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
        verify_registered_wrapper(context["registration_path"], context["wrapper_path"], context["wrapper_sha256"])
        ticket = read_bootstrap_trigger(context["sidecar_path"], config=config, process=observed,
                                        wrapper_path=context["wrapper_path"], bundle_id=context["bundle_id"],
                                        secret=read_secret(config))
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
    for name in ("IsWindow", "IsWindowVisible", "IsWindowEnabled", "SetForegroundWindow"):
        getattr(user32, name).argtypes = [wintypes.HWND]
        getattr(user32, name).restype = wintypes.BOOL
    enum_callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows.argtypes = [enum_callback, wintypes.LPARAM]
    user32.EnumWindows.restype = wintypes.BOOL

    def pid_of(hwnd: int) -> int:
        value = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(value))
        return value.value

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

    owner = payload.get("owner_hwnd")
    if owner is None:
        candidates = [hwnd for hwnd in windows() if not user32.GetWindow(hwnd, 4)]
        if len(candidates) != 1:
            raise UIWorkerError("UI_OWNER_WINDOW_REQUIRED")
        owner = candidates[0]
    if not user32.IsWindow(owner) or pid_of(owner) != identity["pid"]:
        raise UIWorkerError("UI_OWNER_MISMATCH")
    deadline = time.monotonic() + float(payload["timeout"])
    desktop = Desktop(backend="uia")
    window = desktop.window(handle=owner).wrapper_object()
    generation = (owner, tuple(window.element_info.runtime_id or ()))

    def check_focus() -> None:
        if not user32.IsWindowEnabled(owner):
            raise UIWorkerError("USER_INPUT_REQUIRED")
        foreground = user32.GetForegroundWindow()
        if pid_of(foreground) != identity["pid"] or user32.GetAncestor(foreground, 3) != owner:
            error = UIWorkerError("UI_FOCUS_MISMATCH")
            error.observation = {"expected_owner": owner, "foreground_hwnd": foreground,
                                 "foreground_pid": pid_of(foreground),
                                 "foreground_root_owner": user32.GetAncestor(foreground, 3)}
            raise error
        current = desktop.window(handle=owner).wrapper_object()
        if (owner, tuple(current.element_info.runtime_id or ())) != generation:
            raise UIWorkerError("UI_WINDOW_GENERATION_CHANGED")
        # Owned modal windows are never auto-confirmed or navigated through.
        for hwnd in windows():
            if hwnd != owner and user32.GetAncestor(hwnd, 3) == owner:
                popup = desktop.window(handle=hwnd).wrapper_object()
                if popup.element_info.control_type == "Window":
                    raise UIWorkerError("USER_INPUT_REQUIRED")

    def roots() -> list[Any]:
        # Search menu subtrees, never the entire MD canvas/property tree.
        current = desktop.window(handle=owner).wrapper_object()
        result = _menu_bars(current, deadline=deadline) + current.children(control_type="Menu")
        if len(result) > 16:
            raise UIWorkerError("UI_MENU_ROOT_LIMIT")
        for hwnd in windows():
            if hwnd != owner and user32.GetAncestor(hwnd, 3) == owner:
                popup = desktop.window(handle=hwnd).wrapper_object()
                if popup.element_info.control_type == "Menu":
                    result.append(popup)
        return result

    if payload["action"] == "catalog":
        items = _bounded_controls(window, deadline=deadline)
        return {"request_id": payload["request_id"], "reason_code": None,
                "controls": [{"title": item.window_text()[:256],
                              "automation_id": str(item.element_info.automation_id or "")[:256],
                              "control_type": item.element_info.control_type,
                              "owner_hwnd": owner} for item in items]}
    if payload["action"] not in {"dispatcher", "bootstrap", "reviewed_menu", "reviewed_control",
                                 "reviewed_pointer"}:
        raise UIWorkerError("UI_ACTION_NOT_APPROVED")
    with desktop_input_lock(payload["timeout"]):
        if payload["action"] in {"reviewed_menu", "reviewed_control", "reviewed_pointer"}:
            # Refuse modal interaction even before attempting foreground focus.
            if not user32.IsWindowEnabled(owner):
                raise UIWorkerError("USER_INPUT_REQUIRED")
            for hwnd in windows():
                if hwnd != owner and user32.GetAncestor(hwnd, 3) == owner:
                    if desktop.window(handle=hwnd).wrapper_object().element_info.control_type == "Window":
                        raise UIWorkerError("USER_INPUT_REQUIRED")
        window.set_focus()
        if payload["action"] == "reviewed_dialog":
            dialog_identity = payload["reviewed_dialog"]
            confirm_identity = payload["reviewed_confirm"]
            owned = [hwnd for hwnd in windows()
                     if hwnd != owner and user32.GetAncestor(hwnd, 3) == owner
                     and desktop.window(handle=hwnd).wrapper_object().element_info.control_type == "Window"]
            reviewed = [hwnd for hwnd in owned
                        if str(desktop.window(handle=hwnd).wrapper_object().window_text() or "").strip()
                        == dialog_identity["title"]]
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
                error.observation = {"expected_dialog": dialog_hwnd,
                                     "foreground_hwnd": user32.GetForegroundWindow()}
                raise error
            dialog = desktop.window(handle=dialog_hwnd).wrapper_object()
            matches = [item for item in _bounded_controls(dialog, deadline=deadline, max_depth=8,
                                                         max_nodes=512)
                       if str(item.element_info.automation_id or "") == confirm_identity["automation_id"]
                       and item.element_info.control_type == confirm_identity["control_type"]]
            if len(matches) != 1:
                raise UIWorkerError("UI_CONTROL_UNRESOLVED")
            fresh = observe_process_identity(identity["pid"])
            if any(fresh[key] != identity[key] for key in
                   ("pid", "process_created_at", "executable_identity")):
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
            reply["dialog_observation"] = {"dialog_hwnd": dialog_hwnd,
                                           "dialog_title": dialog_identity["title"],
                                           "confirm": dict(confirm_identity)}
            return reply
        user32.SetForegroundWindow(owner)
        focus_deadline = min(deadline, time.monotonic() + 1.0)
        while time.monotonic() < focus_deadline:
            foreground = user32.GetForegroundWindow()
            if pid_of(foreground) == identity["pid"] and user32.GetAncestor(foreground, 3) == owner:
                break
            time.sleep(min(0.03, max(0.0, focus_deadline - time.monotonic())))
        check_focus()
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
            observation = {"kind": gesture["kind"], "button": gesture["button"],
                           "conditions": gesture["conditions"], "client_rect": list(client_rect),
                           "start": list(start),
                           "window_generation": [generation[0], list(generation[1])]}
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
                        menu_roots, titles=set(titles), deadline=deadline,
                        excluded_runtime_id=previous_id, exact_titles=True)
                    previous_id = tuple(target.element_info.runtime_id or ())
                    fresh = observe_process_identity(identity["pid"])
                    if any(fresh[key] != identity[key] for key in
                           ("pid", "process_created_at", "executable_identity")):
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
                matches = [item for item in _bounded_controls(window, deadline=deadline,
                                                             max_depth=14, max_nodes=2048)
                           if str(item.element_info.automation_id or "") == selector["automation_id"]
                           and item.element_info.control_type == selector["control_type"]]
                if len(matches) != 1:
                    raise UIWorkerError("UI_CONTROL_UNRESOLVED")
                fresh = observe_process_identity(identity["pid"])
                if any(fresh[key] != identity[key] for key in
                       ("pid", "process_created_at", "executable_identity")):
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
        top_roots = _menu_bars(window, deadline=deadline)
        top = resolve_scoped_selector(top_roots, titles={"Plugin", "Plugins", "플러그인"}, deadline=deadline)
        check_focus()
        top.click_input()
        time.sleep(min(0.15, max(0.0, deadline - time.monotonic())))
        # Reacquire every control; never reuse a pre-menu cached selector.
        target = None
        for depth in range(2):
            check_focus()
            try:
                target = resolve_scoped_selector(
                    roots(), titles={payload.get("plugin_title") or PLUGIN_TITLE},
                    deadline=deadline)
                break
            except UIWorkerError as error:
                if error.reason_code != "UI_TARGET_NOT_FOUND" or depth:
                    raise
                nested = resolve_scoped_selector(roots(), titles={"Plugin", "Plugins", "플러그인"},
                    deadline=deadline, excluded_runtime_id=tuple(top.element_info.runtime_id or ()))
                check_focus()
                nested.click_input()
                time.sleep(min(0.15, max(0.0, deadline - time.monotonic())))
        check_focus()
        # Revalidate kernel creation time immediately before the potentially
        # mutating trigger; no automatic retry after this point.
        fresh = observe_process_identity(identity["pid"])
        if any(fresh[key] != identity[key] for key in ("pid", "process_created_at", "executable_identity")):
            raise UIWorkerError("UI_PROCESS_IDENTITY_MISMATCH")
        check_focus()
        try:
            target.click_input()
        except Exception as error:
            raise UIWorkerError("UI_TRIGGER_UNCERTAIN", delivery_uncertain=True) from error
    return collect_action_evidence(payload["request_id"], None, attempted=True)


def invoke_bounded_action(payload: dict[str, Any]) -> dict[str, Any]:
    """Child entry seam. Caller-visible inputs are restricted by UIWorkerClient."""
    return _windows_action(payload)


def _worker_main() -> None:
    from .shared.codec import canonical_bytes, loads
    payload = loads(sys.stdin.buffer.read(64 * 1024 + 1))
    _validate_worker_payload(payload)
    try:
        reply = invoke_bounded_action(payload)
    except UIWorkerError as error:
        reply = collect_action_evidence(payload["request_id"], error.reason_code,
                                        attempted=error.delivery_uncertain)
        if hasattr(error, "observation"):
            reply["observation"] = error.observation
    except Exception:
        # Unexpected worker failures may follow input delivery. Do not emit raw
        # exception text, native objects, window contents or credentials.
        reply = collect_action_evidence(payload["request_id"], "UI_WORKER_UNCERTAIN", attempted=True)
    raw = canonical_bytes(reply)
    if len(raw) > MAX_REPLY_BYTES:
        raise ValueError("Worker response too large")
    sys.stdout.buffer.write(raw)
    sys.stdout.buffer.flush()


if __name__ == "__main__" and sys.argv[1:] == ["--worker"]:
    _worker_main()
