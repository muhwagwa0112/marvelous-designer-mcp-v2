from __future__ import annotations

import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from .atomic import atomic_write_json, read_json
from .config import (
    DEFAULT_TIMEOUT_SECONDS,
    REQUESTS_DIR,
    RESPONSES_DIR,
    ensure_state_dirs,
)
from .lock import InterProcessLock
from .models import DispatchOperation, DispatchRequest, Risk
from .security import load_or_create_secret, sign_mapping, verify_mapping

Trigger = Callable[[str], None]


class DispatcherClient:
    def __init__(
        self,
        trigger: Trigger,
        session_id: str | None = None,
        *,
        secret: bytes | None = None,
        requests_dir: Path = REQUESTS_DIR,
        responses_dir: Path = RESPONSES_DIR,
    ) -> None:
        self.trigger = trigger
        self.session_id = session_id or str(uuid.uuid4())
        self.secret = secret or load_or_create_secret()
        self.requests_dir = requests_dir
        self.responses_dir = responses_dir

    def submit(
        self,
        operation: DispatchOperation,
        risk: Risk,
        *,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        confirmation_token: str | None = None,
        expected_scene_fingerprint: str | None = None,
    ) -> dict[str, Any]:
        ensure_state_dirs()
        request_id = str(uuid.uuid4())
        request = DispatchRequest(
            request_id=request_id,
            session_id=self.session_id,
            deadline_at=datetime.now(UTC) + timedelta(seconds=timeout),
            operation=operation,
            risk=risk,
            confirmation_token=confirmation_token,
            expected_scene_fingerprint=expected_scene_fingerprint,
        )
        payload = request.model_dump(mode="json")
        payload["signature"] = sign_mapping(payload, self.secret)
        request_path = self.requests_dir / f"{request_id}.json"
        response_path = self.responses_dir / f"{request_id}.json"

        with InterProcessLock(timeout=max(30.0, timeout)):
            atomic_write_json(request_path, payload)
            try:
                self.trigger(request_id)
            except Exception:
                request_path.unlink(missing_ok=True)
                raise
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                if response_path.exists():
                    response = read_json(response_path)
                    response_path.unlink(missing_ok=True)
                    if not isinstance(response, dict) or not verify_mapping(response, self.secret):
                        raise PermissionError("Dispatcher response signature verification failed")
                    response.pop("signature", None)
                    return response
                time.sleep(0.05)
        return {
            "status": "unknown_outcome",
            "request_id": request_id,
            "capability_id": operation.capability_id,
            "route": "python_api" if operation.kind == "api" else "workflow",
            "changed": risk != Risk.READ_ONLY,
            "result": None,
            "artifacts": [],
            "evidence": [],
            "warnings": ["No signed dispatcher response arrived before the deadline; not retried"],
            "duration_ms": int(timeout * 1000),
            "scene_fingerprint": None,
            "error": "Dispatcher response timed out",
        }
