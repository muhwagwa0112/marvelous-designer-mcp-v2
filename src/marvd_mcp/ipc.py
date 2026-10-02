from __future__ import annotations

import json
import math
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from .atomic import atomic_write_json, read_json
from .config import DEFAULT_TIMEOUT_SECONDS, MAX_REQUEST_BYTES, REQUESTS_DIR, RESPONSES_DIR
from .lock import InterProcessLock
from .models import DispatchOperation, DispatchRequest, Risk
from .security import load_or_create_secret, sign_mapping, verify_mapping

Trigger = Callable[[str], None]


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
        bootstrap: Trigger | None = None,
    ) -> None:
        if pid is not None and (type(pid) is not int or pid < 1):
            raise ValueError("A positive target PID is required")
        if trigger is None and pid is None:
            raise ValueError("Resident dispatch requires a target PID")
        self.trigger = trigger
        self.pid = pid
        self.bootstrap = bootstrap
        self.session_id = session_id or str(uuid.uuid4())
        self.secret = secret if secret is not None else load_or_create_secret()
        self.requests_dir = requests_dir
        self.responses_dir = responses_dir

    def _read_pump(self) -> dict[str, Any] | None:
        from .shared.pump_protocol import pump_path, process_start_time, read_pump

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

    def _ensure_pump(self, request_id: str, deadline: float) -> dict[str, Any]:
        info = self._read_pump()
        if info is not None:
            return info
        from .shared.pump_protocol import pump_path, process_start_time

        try:
            previous = read_json(pump_path(self.requests_dir.parent, self.pid))
        except (OSError, ValueError, TypeError):
            previous = None
        if (
            isinstance(previous, dict)
            and verify_mapping(previous, self.secret)
            and previous.get("instance", {}).get("process_start_time")
            == process_start_time(self.pid)
        ):
            raise RuntimeError("BACKGROUND_PUMP_UNAVAILABLE; reconnect the bridge explicitly")
        if self.bootstrap is None:
            raise RuntimeError("Resident dispatcher pump is absent and no bootstrap is configured")
        start_path = pump_path(self.requests_dir.parent, self.pid).with_suffix(".startup.json")
        physical = {"pid": self.pid, "process_start_time": process_start_time(self.pid)}
        try:
            attempted = read_json(start_path)
        except (OSError, ValueError):
            attempted = None
        if (
            isinstance(attempted, dict) and verify_mapping(attempted, self.secret)
            and attempted.get("instance") == physical
        ):
            raise RuntimeError("BACKGROUND_PUMP_STARTUP_UNCERTAIN; not automatically repeated")
        attempted = {"instance": physical, "request_id": request_id}
        attempted["signature"] = sign_mapping(attempted, self.secret)
        atomic_write_json(start_path, attempted)
        self.bootstrap(request_id)
        while time.monotonic() < deadline:
            info = self._read_pump()
            if info is not None:
                return info
            time.sleep(min(0.05, max(0.0, deadline - time.monotonic())))
        raise TimeoutError("Resident dispatcher pump bootstrap timed out")

    def submit(
        self,
        operation: DispatchOperation,
        risk: Risk,
        *,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        confirmation_token: str | None = None,
        expected_scene_fingerprint: str | None = None,
    ) -> dict[str, Any]:
        if isinstance(timeout, bool) or not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("Timeout must be positive and finite")
        started = time.monotonic()
        deadline = started + timeout
        request_id = str(uuid.uuid4())
        route = "python_api" if operation.kind == "api" else "workflow"

        def outcome(error: str, submitted: bool) -> dict[str, Any]:
            changed = submitted and risk != Risk.READ_ONLY
            return {
                "status": "unknown_outcome" if submitted else "precondition_failed",
                "request_id": request_id,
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

        request = DispatchRequest(
            request_id=request_id,
            session_id=self.session_id,
            target_pid=self.pid,
            deadline_at=datetime.now(UTC) + timedelta(seconds=timeout),
            operation=operation,
            risk=risk,
            confirmation_token=confirmation_token,
            expected_scene_fingerprint=expected_scene_fingerprint,
        )
        payload = request.model_dump(mode="json")
        payload.pop("target_instance", None)
        if self.pid is None:
            payload.pop("target_pid", None)
        # Reject non-finite values before signing rather than changing v2 signing bytes.
        json.dumps(payload, allow_nan=False)
        payload["signature"] = sign_mapping(payload, self.secret)
        if len(json.dumps(payload, ensure_ascii=False).encode("utf-8")) > MAX_REQUEST_BYTES:
            return outcome("Request exceeds dispatcher size limit", False)
        self.requests_dir.mkdir(parents=True, exist_ok=True)
        self.responses_dir.mkdir(parents=True, exist_ok=True)
        request_path = self.requests_dir / f"{request_id}.json"
        response_path = self.responses_dir / f"{request_id}.json"
        submitted = False
        try:
            with InterProcessLock(
                name=f"dispatcher-{self.pid}" if self.trigger is None else "dispatcher",
                timeout=max(0.0, deadline - time.monotonic()),
                directory=self.requests_dir.parent / "locks",
            ):
                if time.monotonic() >= deadline:
                    return outcome("Deadline expired before submission", False)
                pump = None
                if self.trigger is None:
                    try:
                        pump = self._ensure_pump(request_id, deadline)
                    except Exception as error:
                        return outcome(
                            f"Pump bootstrap failed: {type(error).__name__}: {error}", False
                        )
                    if time.monotonic() >= deadline:
                        return outcome("Deadline expired before submission", False)
                    payload["target_instance"] = pump["instance"]
                    payload["signature"] = sign_mapping(payload, self.secret)
                atomic_write_json(request_path, payload)
                submitted = True  # A trigger can deliver an input and then raise.
                try:
                    if self.trigger is not None:
                        self.trigger(request_id)
                    else:
                        from .shared.pump_protocol import wake_pump

                        wake_pump(pump)  # The resident timer also services this same request.
                except Exception as error:
                    return outcome(f"Trigger delivery uncertain: {type(error).__name__}", True)
                while time.monotonic() < deadline:
                    if response_path.exists():
                        try:
                            if response_path.stat().st_size > 16 * 1024 * 1024:
                                raise ValueError("Response too large")
                            response = read_json(response_path)
                            if not isinstance(response, dict) or not verify_mapping(
                                response, self.secret
                            ):
                                raise ValueError("Response signature rejected")
                            if (
                                response.get("request_id") != request_id
                                or response.get("capability_id") != operation.capability_id
                                or response.get("route") != route
                            ):
                                raise ValueError("Response identity mismatch")
                            if (
                                "session_id" in response
                                and response["session_id"] != self.session_id
                            ):
                                raise ValueError("Response session mismatch")
                            if (
                                "protocol_version" in response
                                and response["protocol_version"] != request.protocol_version
                            ):
                                raise ValueError("Response protocol mismatch")
                            if self.pid is not None and (
                                type(response.get("target_pid")) is not int
                                or response["target_pid"] != self.pid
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
                        except (ValueError, TypeError, OSError) as error:
                            quarantine = self.responses_dir / "quarantine"
                            quarantine.mkdir(exist_ok=True)
                            if response_path.exists():
                                response_path.replace(quarantine / response_path.name)
                            return outcome(f"Response rejected: {error}", True)
                        response_path.unlink()
                        response.pop("signature", None)
                        return response
                    time.sleep(min(0.05, max(0.0, deadline - time.monotonic())))
        except TimeoutError:
            return outcome("Deadline expired while waiting for dispatch lock", submitted)
        return outcome("Dispatcher response timed out; inspect late receipts before mutation", True)
