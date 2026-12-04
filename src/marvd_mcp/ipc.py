from __future__ import annotations

import contextlib
import inspect
import json
import math
import os
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from .atomic import atomic_write_json, read_json
from .config import DEFAULT_TIMEOUT_SECONDS, MAX_REQUEST_BYTES, REQUESTS_DIR, RESPONSES_DIR
from .lock import InterProcessLock
from .models import DispatchOperation, DispatchRequest, Risk
from .security import load_or_create_secret, sign_mapping, verify_mapping

Trigger = Callable[[str], None]


@dataclass(frozen=True)
class PreparedDispatch:
    """Exact signed bytes, fixed before the broker commits its dispatch record."""

    envelope_bytes: bytes

    @property
    def envelope(self) -> dict[str, Any]:
        return json.loads(self.envelope_bytes)

    @property
    def request_id(self) -> str:
        return self.envelope["request_id"]


class DispatchPreparationError(RuntimeError):
    def __init__(self, result: dict[str, Any]):
        super().__init__(result["error"])
        self.result = result


_DIALOG_CACHE: dict[tuple[int, bool], tuple[float, list[dict[str, Any]]]] = {}
_DIALOG_CACHE_SECONDS = 5.0


def _dialogs_of(pid: int | None, *, detail: bool = False) -> list[dict[str, Any]]:
    """Read-only description of MD's open dialogs, cached briefly per process.

    Titles come from plain Win32 calls and are cheap; detail=True adds the dialog's text and
    button labels through UIA (bounded, at most one reader at a time) and is used only by
    explicit observations (md_request_status, md_status, a timed-out call), never by the
    queue scan that runs before every dispatch. Failures yield no description, never an error.
    """
    if not pid:
        return []
    now = time.monotonic()
    key = (pid, detail)
    cached = _DIALOG_CACHE.get(key)
    if cached and now - cached[0] < _DIALOG_CACHE_SECONDS:
        return cached[1]
    try:
        from .foreground import describe_dialogs

        dialogs = describe_dialogs(pid, detail=detail)
    except Exception:  # noqa: BLE001 - diagnostics only
        dialogs = []
    _DIALOG_CACHE[key] = (now, dialogs)
    return dialogs


def _modal_refusal(pid):
    dialogs = _dialogs_of(pid)
    titles = ", ".join(repr(row["title"]) for row in dialogs if row.get("title"))
    error = "MD_MODAL_DIALOG_OPEN: Marvelous Designer is showing a modal dialog"
    if titles:
        error += f" ({titles})"
    return {
        "error": error + ". Close the dialog in MD before submitting.",
        "transport_state": "modal_dialog",
        "reason_code": "MD_MODAL_DIALOG_OPEN",
        "dialogs": dialogs,
    }


def _dialog_action(dialogs: list[dict[str, Any]]) -> str:
    parts = []
    for dialog in dialogs:
        text = " ".join(dialog.get("texts") or [])[:300]
        buttons = ", ".join(dialog.get("buttons") or [])
        parts.append(
            repr(dialog.get("title", ""))
            + (f": {text}" if text else "")
            + (f" [buttons: {buttons}]" if buttons else "")
        )
    return (
        "MD is blocked by a dialog: " + " | ".join(parts) + ". Ask the user to resolve it in MD "
        "(the dialog text usually says whether the call failed), then use md_request_status with "
        "this request_id; do not repeat the operation."
    )


def _read_bounded_bytes(path: Path, max_bytes: int, *, retry_seconds: float = 1.0) -> bytes:
    """Read at most max_bytes from path, retrying brief Windows sharing violations."""
    deadline = time.monotonic() + max(0.0, retry_seconds)
    delay = 0.002
    while True:
        try:
            with path.open("rb") as stream:
                return stream.read(max_bytes)
        except PermissionError:
            if os.name != "nt" or time.monotonic() >= deadline:
                raise
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise
            time.sleep(min(delay, remaining))
            delay = min(delay * 2, 0.05)


class DispatcherClient:
    def __init__(
        self,
        trigger: Trigger | None = None,
        session_id: str | None = None,
        *,
        secret: bytes | None = None,
        requests_dir: Path = REQUESTS_DIR,
        responses_dir: Path = RESPONSES_DIR,
        pid: int | None = None,
        bootstrap: Callable[..., None] | None = None,
        read_only: bool = False,
    ) -> None:
        if pid is not None and (type(pid) is not int or pid < 1):
            raise ValueError("A positive target PID is required")
        if trigger is None and pid is None and not read_only:
            raise ValueError("Resident dispatch requires a target PID")
        if read_only and (secret is None or trigger is not None or bootstrap is not None):
            raise ValueError("Observation requires an existing secret and no delivery callbacks")
        self.trigger = trigger
        self.pid = pid
        self.bootstrap = bootstrap
        self.session_id = session_id or str(uuid.uuid4())
        self.secret = secret if secret is not None else load_or_create_secret()
        self.requests_dir = requests_dir
        self.responses_dir = responses_dir
        self.history_dir = requests_dir.parent / "transport_requests"
        self.pending_dir = requests_dir.parent / "transport_pending"
        self.publication_dir = requests_dir.parent / "transport_publication"
        self.read_only = read_only

    @classmethod
    def observer(
        cls,
        state_root: Path,
        *,
        pid: int | None = None,
        secret: bytes | None = None,
    ) -> DispatcherClient:
        """Open existing transport state without discovering MD or creating a secret.

        None observes any recorded PID, including exited processes. All observation
        methods on this client leave runtime files unchanged; submit is disabled.
        """
        root = Path(state_root)
        existing_secret = secret if secret is not None else (root / "secret.bin").read_bytes()
        if len(existing_secret) < 32:
            raise ValueError("Existing dispatcher secret is too short")
        return cls(
            pid=pid,
            secret=existing_secret,
            requests_dir=root / "requests",
            responses_dir=root / "responses",
            read_only=True,
        )

    def _write_phase(self, request: dict[str, Any], phase: str) -> None:
        marker = {
            "request_id": request["request_id"],
            "request_signature": request["signature"],
            "phase": phase,
        }
        marker["signature"] = sign_mapping(marker, self.secret)
        directory = self.publication_dir if phase == "not_submitted" else self.pending_dir
        atomic_write_json(directory / self._request_name(request["request_id"]), marker)

    def _read_phase(self, directory: Path, request: dict[str, Any]) -> str | None:
        path = directory / self._request_name(request["request_id"])
        try:
            raw = _read_bounded_bytes(path, 4097)
        except FileNotFoundError:
            return None
        if len(raw) > 4096:
            raise ValueError("Publication record too large")
        value = json.loads(raw)
        if not isinstance(value, dict) or not verify_mapping(value, self.secret):
            raise ValueError("Publication record signature rejected")
        if (
            value.get("request_id") != request["request_id"]
            or value.get("request_signature") != request["signature"]
        ):
            raise ValueError("Publication record identity mismatch")
        phase = value.get("phase")
        if phase not in {"publishing", "published", "not_submitted"}:
            raise ValueError("Unknown publication phase")
        return phase

    def _retire_pending(self, request_id: str) -> None:
        if not self.read_only:
            # A cleanup failure cannot invalidate an authenticated native response.
            with contextlib.suppress(OSError):
                (self.pending_dir / self._request_name(request_id)).unlink(missing_ok=True)

    @staticmethod
    def _request_name(request_id: str) -> str:
        if not isinstance(request_id, str) or str(uuid.UUID(request_id)) != request_id:
            raise ValueError("Request id must be a canonical UUID")
        return f"{request_id}.json"

    @staticmethod
    def _process_state(pid: int | None, instance: dict[str, Any] | None) -> str:
        """A missing heartbeat is not evidence of process exit or native completion."""
        if pid is None or os.name != "nt":
            return "unknown"
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel32.WaitForSingleObject.restype = wintypes.DWORD
        kernel32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [
            ctypes.POINTER(wintypes.FILETIME)
        ] * 4
        handle = kernel32.OpenProcess(0x100000 | 0x1000, False, pid)
        if not handle:
            return "exited" if ctypes.get_last_error() == 87 else "unknown"
        try:
            wait = kernel32.WaitForSingleObject(handle, 0)
            if wait == 0:
                return "exited"
            if wait != 258:
                return "unknown"
            if instance and instance.get("process_start_time") is not None:
                created, exited, kernel, user = (wintypes.FILETIME() for _ in range(4))
                if not kernel32.GetProcessTimes(
                    handle,
                    ctypes.byref(created),
                    ctypes.byref(exited),
                    ctypes.byref(kernel),
                    ctypes.byref(user),
                ):
                    return "unknown"
                started = (created.dwHighDateTime << 32) | created.dwLowDateTime
                if started != instance["process_start_time"]:
                    return "replaced"
            return "alive"
        finally:
            kernel32.CloseHandle(handle)

    def _read_request(self, request_id: str) -> dict[str, Any]:
        name = self._request_name(request_id)
        for directory in (
            self.history_dir,
            self.requests_dir.parent / "processing",
            self.requests_dir,
            self.requests_dir.parent / "failed",
        ):
            path = directory / name
            try:
                raw = _read_bounded_bytes(path, MAX_REQUEST_BYTES + 1)
            except FileNotFoundError:
                continue
            if len(raw) > MAX_REQUEST_BYTES:
                raise ValueError("Request exceeds dispatcher size limit")
            request = json.loads(raw)
            if not isinstance(request, dict) or not verify_mapping(request, self.secret):
                raise ValueError("Request signature rejected")
            if request.get("request_id") != request_id:
                raise ValueError("Request identity mismatch")
            DispatchRequest.model_validate(request)
            if self.pid is not None and request.get("target_pid") != self.pid:
                raise ValueError("Request target PID mismatch")
            if directory != self.history_dir and not self.read_only:
                atomic_write_json(self.history_dir / name, request)
            return request
        raise LookupError(f"No authenticated request available: {request_id}")

    def _read_response(
        self, request: dict[str, Any], *, retry_seconds: float = 1.0
    ) -> dict[str, Any] | None:
        path = self.responses_dir / self._request_name(request["request_id"])
        try:
            raw = _read_bounded_bytes(path, 16 * 1024 * 1024 + 1, retry_seconds=retry_seconds)
        except FileNotFoundError:
            return None
        if len(raw) > 16 * 1024 * 1024:
            raise ValueError("Response too large")
        response = json.loads(raw)
        if not isinstance(response, dict) or not verify_mapping(response, self.secret):
            raise ValueError("Response signature rejected")
        operation = request["operation"]
        route = "python_api" if operation["kind"] == "api" else "workflow"
        for key, expected in (
            ("request_id", request["request_id"]),
            ("capability_id", operation["capability_id"]),
            ("route", route),
        ):
            if response.get(key) != expected:
                raise ValueError(f"Response {key} mismatch")
        for key in ("session_id", "protocol_version", "target_instance"):
            if key in response and response[key] != request.get(key):
                raise ValueError(f"Response {key} mismatch")
        if request.get("authoring_context") is not None:
            for key in ("authoring_context_version", "authoring_context"):
                if response.get(key) != request.get(key):
                    raise ValueError(f"Response {key} mismatch")
        if request.get("target_pid") is not None and (
            type(response.get("target_pid")) is not int
            or response["target_pid"] != request["target_pid"]
        ):
            raise ValueError("Response target PID mismatch")
        if response.get("status") not in {
            "ok",
            "input_required",
            "unavailable_dependency",
            "precondition_failed",
            "unknown_outcome",
            "cancel_requested",
            "error",
        }:
            raise ValueError("Unknown response status")
        response.pop("signature", None)
        response["authenticated_response"] = True
        response["transport_state"] = "responded"
        response["request_provenance"] = {
            key: request.get(key)
            for key in (
                "request_id",
                "session_id",
                "protocol_version",
                "target_pid",
                "target_instance",
            )
        }
        self._retire_pending(request["request_id"])
        return response

    def observe(self, request_id: str) -> dict[str, Any]:
        """Observe an authenticated request without invoking, replaying or deleting it.

        Observation remains available across client sessions and process restarts.
        A final response settles transport only; its native effect semantics are preserved.
        """
        request = self._read_request(request_id)
        return self._observe_request(request, describe=True)

    def _observe_request(
        self, request: dict[str, Any], *, describe: bool = False
    ) -> dict[str, Any]:
        rejection = None
        try:
            response = self._read_response(request)
            if response is not None:
                return response
        except (OSError, ValueError, TypeError) as error:
            rejection = f"Response rejected: {error}"
        process = self._process_state(request.get("target_pid"), request.get("target_instance"))
        not_submitted = False
        try:
            not_submitted = self._read_phase(self.publication_dir, request) == "not_submitted"
        except (OSError, ValueError, TypeError) as error:
            rejection = rejection or f"Publication record rejected: {error}"
        changed = not not_submitted and request["risk"] != Risk.READ_ONLY
        state = "native_busy" if changed else "pending"
        if process in {"exited", "replaced"}:
            state = "target_exited" if process == "exited" else "target_replaced"
            self._retire_pending(request["request_id"])
        if not_submitted:
            state = "not_submitted"
            self._retire_pending(request["request_id"])
        operation = request["operation"]
        pump = None
        if not not_submitted and process == "alive" and request.get("target_instance"):
            from .shared.pump_protocol import pump_path, read_pump

            pump = read_pump(
                pump_path(self.requests_dir.parent, request["target_pid"]),
                secret=self.secret,
                identity=request["target_instance"],
                bundle_id="v2",
            )
        diagnostic = None
        if pump is not None:
            age = max(0.0, time.time() - pump["heartbeat"])
            diagnostic = {
                "heartbeat_age_seconds": age,
                "busy_at_heartbeat": bool(pump.get("busy")),
                "modal_at_heartbeat": bool(pump.get("modal")),
                "current_modal_state_verified": False,
            }
            if diagnostic["modal_at_heartbeat"]:
                dialogs = _dialogs_of(request["target_pid"], detail=describe)
                if dialogs:
                    diagnostic["dialogs"] = dialogs
                    diagnostic["current_modal_state_verified"] = True
        return {
            "status": "precondition_failed" if not_submitted else "unknown_outcome",
            "request_id": request["request_id"],
            "capability_id": operation["capability_id"],
            "route": "python_api" if operation["kind"] == "api" else "workflow",
            "target_pid": request.get("target_pid"),
            "target_instance": request.get("target_instance"),
            "changed": changed,
            "effect_state": "unknown" if changed else "none",
            "result": None,
            "artifacts": [],
            "evidence": [],
            "warnings": ["Not submitted"]
            if not_submitted
            else ["No authenticated final response; not automatically retried"],
            "duration_ms": 0,
            "scene_fingerprint": None,
            "error": rejection
            or (
                "Request was not published to the native queue"
                if not_submitted
                else "Target process ended before an authenticated response was observed"
                if process in {"exited", "replaced"}
                else "Native request is unsettled; completion and effects remain unknown"
            ),
            "authenticated_response": False,
            "transport_state": state,
            "process_state": process,
            "pump_observation": diagnostic,
            "automatic_retry_allowed": False,
            "next_action": (
                _dialog_action(diagnostic["dialogs"])
                if diagnostic and diagnostic.get("dialogs")
                else "Inspect MD for a dialog and resolve it explicitly, then use "
                "md_request_status with this request_id; do not repeat the operation."
                if diagnostic and diagnostic["modal_at_heartbeat"]
                else "Use md_request_status with this request_id. A native call may be running or "
                "waiting for a dialog; no dialog was confirmed by this observation."
            )
            if not not_submitted
            else "Correct the submission precondition before issuing a new request.",
        }

    def pending(self) -> list[dict[str, Any]]:
        """Unsettled requests for this process, including pre-upgrade processing files.

        Dead/reused PIDs are returned for inspection but do not block a new instance.
        Only incomplete markers and active queue/processing files are scanned.
        History and responses remain individually inspectable without an ever-growing scan.
        """
        active_ids = {
            path.stem
            for directory in (self.requests_dir, self.requests_dir.parent / "processing")
            for path in directory.glob("*.json")
        }
        ids = active_ids | {path.stem for path in self.pending_dir.glob("*.json")}
        result = []
        for request_id in sorted(ids):
            try:
                request = self._read_request(request_id)
                if request_id not in active_ids and self._read_phase(
                    self.pending_dir, request
                ) not in {
                    "publishing",
                    "published",
                }:
                    continue
            except (LookupError, OSError, ValueError, TypeError):
                continue  # Foreign or unauthenticated records cannot assert native activity.
            observed = self._observe_request(request)
            if (
                not observed["authenticated_response"]
                and observed["transport_state"] != "not_submitted"
            ):
                result.append(observed)
        return result

    def _read_pump(self) -> dict[str, Any] | None:
        from .shared.pump_protocol import process_start_time, pump_path, read_pump

        path = pump_path(self.requests_dir.parent, self.pid)
        try:
            value = read_json(path)
            identity = value["instance"]
            if (
                identity.get("pid") != self.pid
                or identity.get("process_start_time") != process_start_time(self.pid)
                or not identity.get("plugin_session_nonce")
            ):
                return None
        except (OSError, ValueError, TypeError, KeyError):
            return None

        return read_pump(
            path,
            secret=self.secret,
            identity=identity,
            bundle_id="v2",
        )

    def _wait_not_busy(self, pump: dict[str, Any], budget: float) -> dict[str, Any]:
        end = time.monotonic() + max(0.0, budget)
        while pump.get("busy") and time.monotonic() < end:
            time.sleep(0.01)
            pump = self._read_pump() or pump
        return pump

    def _ensure_pump(self, request_id: str, deadline: float) -> dict[str, Any]:
        info = self._read_pump()
        if info is not None:
            return info
        from .shared.pump_protocol import process_start_time, pump_path, refresh_pump

        path = pump_path(self.requests_dir.parent, self.pid)
        try:
            previous = read_json(path)
        except (OSError, ValueError, TypeError):
            previous = None
        if (
            isinstance(previous, dict)
            and verify_mapping(previous, self.secret)
            and previous.get("instance", {}).get("process_start_time")
            == process_start_time(self.pid)
        ):
            # The resident pump exists but its heartbeat is old: MD's UI thread is usually just
            # busy (loading, its own simulation). Ask for a fresh heartbeat before giving up.
            budget = min(2.0, deadline - time.monotonic())
            if budget > 0.05:
                with contextlib.suppress(OSError, ValueError, TypeError, KeyError):
                    info = refresh_pump(
                        path,
                        secret=self.secret,
                        identity=previous["instance"],
                        bundle_id="v2",
                        timeout=budget,
                    )
                if info is not None:
                    return info
            age = time.time() - float(previous.get("heartbeat") or 0)
            from .shared.desktop import is_isolated_desktop
            from .shared.pump_protocol import FRESH_SECONDS, _window_matches

            isolated, desktop_name = is_isolated_desktop()
            if isolated and age <= FRESH_SECONDS and not _window_matches(previous):
                raise RuntimeError(
                    f"DESKTOP_ISOLATED:{desktop_name}: resident pump heartbeat is fresh "
                    f"({age:.1f} s old), but caller runs on isolated desktop {desktop_name!r} "
                    "and cannot inspect/wake MD's pump HWND on WinSta0\\Default. "
                    "Run from the interactive desktop or through the MCP server on Default."
                )
            raise RuntimeError(
                f"NATIVE_BUSY: MD's UI thread has not serviced the resident pump for {age:.0f} s "
                "(a long MD operation, loading or simulation is running); nothing was sent. "
                "Retry when MD responds again; restart MD only if it stays frozen."
            )
        if self.bootstrap is None:
            raise RuntimeError("Resident dispatcher pump is absent and no bootstrap is configured")
        # Select the calling convention before entering the callable. A TypeError
        # from a delivered bootstrap must never cause a second invocation.
        signature = inspect.signature(self.bootstrap)
        try:
            signature.bind(request_id, timeout=max(0.0, deadline - time.monotonic()))
            accepts_timeout = True
        except TypeError:
            signature.bind(request_id)
            accepts_timeout = False
        start_path = pump_path(self.requests_dir.parent, self.pid).with_suffix(".startup.json")
        physical = {"pid": self.pid, "process_start_time": process_start_time(self.pid)}
        try:
            attempted = read_json(start_path)
        except (OSError, ValueError):
            attempted = None
        if (
            isinstance(attempted, dict)
            and verify_mapping(attempted, self.secret)
            and attempted.get("instance") == physical
        ):
            raise RuntimeError("BACKGROUND_PUMP_STARTUP_UNCERTAIN; not automatically repeated")
        attempted = {"instance": physical, "request_id": request_id}
        attempted["signature"] = sign_mapping(attempted, self.secret)
        atomic_write_json(start_path, attempted)
        try:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                from .ui_bootstrap import BootstrapError

                raise BootstrapError("Bootstrap deadline expired", delivery_uncertain=False)
            if accepts_timeout:
                self.bootstrap(request_id, timeout=remaining)
            else:
                self.bootstrap(request_id)
        except Exception as error:
            if getattr(error, "delivery_uncertain", None) is False:
                start_path.unlink(missing_ok=True)
            raise
        while time.monotonic() < deadline:
            info = self._read_pump()
            if info is not None:
                return info
            if self._process_state(self.pid, physical) in {"exited", "replaced"}:
                raise RuntimeError("TARGET_EXITED: MD ended during dispatcher bootstrap")
            time.sleep(min(0.05, max(0.0, deadline - time.monotonic())))
        raise TimeoutError("Resident dispatcher pump bootstrap timed out")

    def prepare_request(
        self,
        operation: DispatchOperation,
        risk: Risk,
        *,
        ownership_context=None,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        confirmation_token=None,
        expected_scene_fingerprint=None,
    ) -> PreparedDispatch:
        """Resolve the physical pump and sign once; never publish native work."""
        if self.read_only:
            raise RuntimeError("Observation-only dispatcher cannot prepare native work")
        if isinstance(timeout, bool) or not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("Timeout must be positive and finite")
        request_id = str(uuid.uuid4())
        started = time.monotonic()
        deadline = started + timeout

        def refuse(error, **fields):
            raise DispatchPreparationError(
                {
                    "status": "precondition_failed",
                    "request_id": request_id,
                    "capability_id": operation.capability_id,
                    "route": "python_api" if operation.kind == "api" else "workflow",
                    "changed": False,
                    "native_started": False,
                    "effect_state": "none",
                    "result": None,
                    "duration_ms": int((time.monotonic() - started) * 1000),
                    "error": error,
                    **fields,
                }
            )

        pending = [
            row
            for row in self.pending()
            if row["transport_state"] not in {"target_exited", "target_replaced"}
        ]
        if pending:
            refuse(
                "NATIVE_BUSY: observe unsettled requests before fresh dispatch",
                transport_state="native_busy",
                pending_request_ids=[r["request_id"] for r in pending],
            )
        if self._process_state(self.pid, None) == "exited":
            refuse(
                "TARGET_EXITED: target process is no longer running",
                transport_state="target_exited",
            )
        request = DispatchRequest(
            request_id=request_id,
            session_id=self.session_id,
            target_pid=self.pid,
            deadline_at=datetime.now(UTC) + timedelta(seconds=timeout),
            operation=operation,
            risk=risk,
            confirmation_token=confirmation_token,
            expected_scene_fingerprint=expected_scene_fingerprint,
            **(
                {"authoring_context_version": 1, "authoring_context": ownership_context}
                if ownership_context is not None
                else {}
            ),
        )
        payload = request.model_dump(mode="json", exclude_none=False)
        if ownership_context is None:
            payload.pop("authoring_context_version", None)
            payload.pop("authoring_context", None)
        payload.pop("target_instance", None)
        if self.pid is None:
            payload.pop("target_pid", None)
        if self.trigger is None:
            try:
                pump = self._ensure_pump(request_id, deadline)
                if pump.get("busy"):
                    pump = self._wait_not_busy(pump, min(0.5, max(0, deadline - time.monotonic())))
            except Exception as error:
                refuse(f"Pump bootstrap failed: {type(error).__name__}: {error}")
            if pump.get("busy"):
                refuse(
                    "NATIVE_BUSY: the authenticated dispatcher is executing",
                    transport_state="native_busy",
                )
            if pump.get("modal"):
                refuse(**_modal_refusal(self.pid))
            payload["target_instance"] = pump["instance"]
        if time.monotonic() >= deadline:
            refuse("Deadline expired before preparation")
        json.dumps(payload, allow_nan=False)
        payload["signature"] = sign_mapping(payload, self.secret)
        from .atomic import canonical_json_bytes

        encoded = canonical_json_bytes(payload)
        if len(encoded) > MAX_REQUEST_BYTES:
            refuse("Request exceeds dispatcher size limit")
        return PreparedDispatch(encoded)

    def submit(
        self,
        operation: DispatchOperation,
        risk: Risk,
        *,
        timeout=DEFAULT_TIMEOUT_SECONDS,
        confirmation_token=None,
        expected_scene_fingerprint=None,
        ownership_context=None,
        journal_dispatch_id=None,
    ) -> dict[str, Any]:
        try:
            prepared = self.prepare_request(
                operation,
                risk,
                timeout=timeout,
                confirmation_token=confirmation_token,
                expected_scene_fingerprint=expected_scene_fingerprint,
                ownership_context=ownership_context,
            )
        except DispatchPreparationError as error:
            return error.result
        return self.submit_prepared(prepared, journal_dispatch_id=journal_dispatch_id)

    def submit_prepared(
        self,
        prepared: PreparedDispatch,
        *,
        journal_dispatch_id: str | None = None,
    ) -> dict[str, Any]:
        if self.read_only:
            raise RuntimeError("Observation-only dispatcher cannot submit native work")
        if not isinstance(prepared, PreparedDispatch):
            raise TypeError("PREPARED_DISPATCH_REQUIRED")
        payload = prepared.envelope
        if not verify_mapping(payload, self.secret):
            raise ValueError("PREPARED_SIGNATURE_INVALID")
        request = DispatchRequest.model_validate(payload)
        if request.session_id != self.session_id or request.target_pid != self.pid:
            raise ValueError("PREPARED_TARGET_MISMATCH")
        operation, risk = request.operation, request.risk
        timeout = (request.deadline_at - datetime.now(UTC)).total_seconds()
        started = time.monotonic()
        deadline = started + max(0, timeout)
        request_id = request.request_id
        route = "python_api" if operation.kind == "api" else "workflow"

        def outcome(error: str, submitted: bool) -> dict[str, Any]:
            changed = submitted and risk != Risk.READ_ONLY
            return {
                "status": "unknown_outcome" if submitted else "precondition_failed",
                "request_id": request_id,
                "target_pid": self.pid,
                "capability_id": operation.capability_id,
                "route": route,
                "changed": changed,
                "effect_state": "unknown" if changed else "none",
                "result": None,
                "artifacts": [],
                "evidence": [],
                "warnings": ["Not automatically retried"],
                "duration_ms": int((time.monotonic() - started) * 1000),
                "scene_fingerprint": None,
                "error": error,
            }

        def busy_outcome() -> dict[str, Any] | None:
            unsettled = [
                item
                for item in self.pending()
                if item["transport_state"] not in {"target_exited", "target_replaced"}
            ]
            if not unsettled:
                return None
            result = outcome("NATIVE_BUSY: observe unsettled requests before fresh dispatch", False)
            result["transport_state"] = "native_busy"
            result["pending_request_ids"] = [item["request_id"] for item in unsettled]
            result["result"] = {"pending": unsettled}
            return result

        busy = busy_outcome()
        if busy is not None:
            return busy
        if self._process_state(self.pid, None) == "exited":
            result = outcome("TARGET_EXITED: target process is no longer running", False)
            result["transport_state"] = "target_exited"
            return result

        journal = None
        if request.authoring_context is not None:
            if not journal_dispatch_id:
                return outcome("AUTHORING_JOURNAL_REQUIRED", False)
            from .broker.store import JobStore
            from .shared.codec import digest

            journal = JobStore()
            with journal.connect() as connection:
                row = connection.execute(
                    "SELECT * FROM authoring_dispatches WHERE id=?", (journal_dispatch_id,)
                ).fetchone()
            if (
                row is None
                or row["state"] != "prepared"
                or row["request_id"] != request_id
                or row["request_sha256"] != digest(payload)
            ):
                return outcome("AUTHORING_JOURNAL_MISMATCH", False)
        elif journal_dispatch_id is not None:
            return outcome("AUTHORING_CONTEXT_REQUIRED", False)
        self.requests_dir.mkdir(parents=True, exist_ok=True)
        self.responses_dir.mkdir(parents=True, exist_ok=True)
        request_path = self.requests_dir / f"{request_id}.json"
        submitted = False
        try:
            with InterProcessLock(
                name=f"dispatcher-{self.pid}" if self.trigger is None else "dispatcher",
                timeout=0.0,
                directory=self.requests_dir.parent / "locks",
            ):
                if time.monotonic() >= deadline:
                    return outcome("Deadline expired before submission", False)
                # Publication is single use, including a crash after the signed history commit.
                if (self.history_dir / request_path.name).exists():
                    return outcome("REQUEST_ALREADY_PREPARED: observe the original request", True)
                busy = busy_outcome()
                if busy is not None:
                    return busy
                pump = None
                if self.trigger is None:
                    try:
                        pump = self._read_pump()
                        if pump is None or pump.get("instance") != payload.get("target_instance"):
                            return outcome("PREPARED_INSTANCE_CHANGED", False)
                    except Exception as error:
                        return outcome(
                            f"Pump bootstrap failed: {type(error).__name__}: {error}", False
                        )
                    if time.monotonic() >= deadline:
                        return outcome("Deadline expired before submission", False)
                    if pump.get("busy"):
                        # The pump writes its response before its busy=False heartbeat, so a
                        # fast follow-up call can see a stale busy flag: give it a moment.
                        pump = self._wait_not_busy(pump, min(0.5, deadline - time.monotonic()))
                    if pump.get("busy"):
                        result = outcome(
                            "NATIVE_BUSY: the authenticated dispatcher is executing", False
                        )
                        result["transport_state"] = "native_busy"
                        return result
                    if pump.get("modal"):
                        # MD drains nothing while a modal dialog is open; publishing now would
                        # only wait out the whole timeout and leave an unsettled request.
                        fields = _modal_refusal(self.pid)
                        result = outcome(fields["error"], False)
                        result.update(fields)
                        return result
                if len(json.dumps(payload, ensure_ascii=False).encode("utf-8")) > MAX_REQUEST_BYTES:
                    return outcome("Request exceeds dispatcher size limit", False)
                # Keep signed provenance independently of the incomplete-request index.
                try:
                    atomic_write_json(self.history_dir / request_path.name, payload)
                except OSError as error:
                    return outcome(f"Request provenance could not be persisted: {error}", False)
                staged_path = self.requests_dir / f".{request_id}.unpublished"
                try:
                    atomic_write_json(staged_path, payload)
                    if journal is not None:
                        journal.mark_dispatch(
                            journal_dispatch_id, "publishing", expected_version=row["version"]
                        )
                    self._write_phase(payload, "publishing")
                    # No fallible cleanup follows this commit inside the try. If replace
                    # raises, this request was never made visible to the native queue.
                    os.replace(staged_path, request_path)
                except Exception as error:
                    # Preserve conservative uncertainty if even state persistence fails.
                    with contextlib.suppress(OSError):
                        self._write_phase(payload, "not_submitted")
                    self._retire_pending(request_id)
                    with contextlib.suppress(OSError):
                        staged_path.unlink(missing_ok=True)
                    result = outcome(f"Request was not published: {error}", False)
                    result["transport_state"] = "not_submitted"
                    return result
                submitted = True  # A trigger can deliver an input and then raise.
                # The signed publishing marker already protects this submitted request.
                with contextlib.suppress(OSError):
                    self._write_phase(payload, "published")
                if journal is not None:
                    # If this write fails the signed publishing marker remains uncertain;
                    # never re-publish to try to repair the journal.
                    try:
                        journal.mark_dispatch(
                            journal_dispatch_id, "published", expected_version=row["version"] + 1
                        )
                    except Exception as error:
                        return outcome(
                            f"Publication journal uncertain: {type(error).__name__}", True
                        )
                try:
                    if self.trigger is not None:
                        self.trigger(request_id)
                    else:
                        from .shared.pump_protocol import wake_pump

                        wake_pump(pump)  # The resident timer also services this same request.
                except Exception as error:
                    return outcome(f"Trigger delivery uncertain: {type(error).__name__}", True)
                poll = 0.001
                while time.monotonic() < deadline:
                    try:
                        response = self._read_response(
                            payload,
                            retry_seconds=min(1.0, max(0.0, deadline - time.monotonic())),
                        )
                    except (ValueError, TypeError, OSError) as error:
                        return outcome(f"Response rejected: {error}", True)
                    if response is not None:
                        return response
                    if self._process_state(self.pid, payload.get("target_instance")) in {
                        "exited",
                        "replaced",
                    }:
                        result = self._observe_request(payload)
                        result["duration_ms"] = int((time.monotonic() - started) * 1000)
                        return result
                    # Most calls answer within a few ms of the wake message: back off
                    # 1, 2, 4 ... 50 ms instead of a flat 50 ms that always missed the first one.
                    time.sleep(min(poll, max(0.0, deadline - time.monotonic())))
                    poll = min(0.05, poll * 2)
        except TimeoutError:
            result = outcome("DISPATCH_PENDING: another client owns the dispatch lock", submitted)
            result["transport_state"] = "pending"
            return result
        result = self._observe_request(payload, describe=True)
        result["duration_ms"] = int((time.monotonic() - started) * 1000)
        if not result["authenticated_response"]:
            result["error"] = "Dispatcher response timed out; observe this request before mutation"
        return result
