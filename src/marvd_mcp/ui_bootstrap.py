"""Bounded authoring bootstrap, isolated from potentially blocking UIA providers."""

from __future__ import annotations

import json
import math
import os
import subprocess
import sys
import time
from pathlib import Path


class BootstrapError(RuntimeError):
    def __init__(self, message: str, *, delivery_uncertain: bool) -> None:
        super().__init__(message)
        self.delivery_uncertain = delivery_uncertain


def require_matching_state_root(pid: int, root: Path) -> None:
    """The already running MD process does not inherit the MCP server's overrides."""
    import psutil

    try:
        environment = psutil.Process(pid).environ()
    except (psutil.Error, OSError) as error:
        raise BootstrapError(
            "Cannot determine MD's dispatcher state root; reconnect with a readable process "
            "environment",
            delivery_uncertain=False,
        ) from error
    # Windows environment keys are case insensitive.
    environment = {key.upper(): value for key, value in environment.items()}
    configured = environment.get("MARVD_MCP_STATE")
    local = environment.get("LOCALAPPDATA")
    if not configured and not local:
        raise BootstrapError("MD dispatcher state root is unavailable", delivery_uncertain=False)
    actual = Path(configured) if configured else Path(local) / "MarvD" / "MCP" / "v2"
    if actual.resolve() != root.resolve():
        raise BootstrapError(
            f"MD dispatcher state root mismatch: MD uses {actual}, MCP uses {root}. "
            "Select the same root or restart MD with MARVD_MCP_STATE set to the requested root.",
            delivery_uncertain=False,
        )


def invoke_dispatcher(pid: int, request_id: str, *, timeout: float) -> None:
    if isinstance(timeout, bool) or not math.isfinite(timeout) or timeout <= 0:
        raise BootstrapError("Bootstrap deadline expired", delivery_uncertain=False)
    deadline = time.monotonic() + timeout
    kwargs = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    try:
        child = subprocess.Popen(
            [sys.executable, "-m", "marvd_mcp.ui_bootstrap"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            **kwargs,
        )
    except OSError as error:
        raise BootstrapError(
            "UI bootstrap worker could not start", delivery_uncertain=False
        ) from error
    payload = json.dumps({"pid": pid, "request_id": request_id, "timeout": timeout}).encode()
    timed_out = False
    try:
        output, _ = child.communicate(payload, timeout=max(0.0, deadline - time.monotonic()))
    except subprocess.TimeoutExpired:
        timed_out = True
        child.kill()  # Terminate only our UIA worker, never MD.
        try:
            output, _ = child.communicate(timeout=1.0)
        except subprocess.TimeoutExpired as error:
            raise BootstrapError(
                "UI bootstrap worker termination is uncertain", delivery_uncertain=True
            ) from error
    try:
        events = [json.loads(line) for line in output.splitlines()]
        if any(
            type(event) is not dict or event.get("request_id") != request_id for event in events
        ):
            raise ValueError("Invalid worker correlation")
    except (ValueError, UnicodeError) as error:
        raise BootstrapError(
            "Invalid UI bootstrap worker reply", delivery_uncertain=True
        ) from error
    attempted = any(event.get("stage") == "dispatch_attempted" for event in events)
    if not timed_out and child.returncode == 0 and events and events[-1].get("stage") == "complete":
        return
    message = "UI bootstrap timed out" if timed_out else "UI bootstrap failed"
    if events and events[-1].get("stage") == "failed":
        message += ": " + str(events[-1].get("error", "unknown error"))
    raise BootstrapError(message, delivery_uncertain=attempted)


def _main() -> None:
    payload = json.loads(sys.stdin.buffer.read())
    request_id = payload["request_id"]

    def emit(stage: str, **fields) -> None:
        print(json.dumps({"request_id": request_id, "stage": stage, **fields}), flush=True)

    try:
        from .ui import UIAutomation
        from .ui_worker import desktop_input_lock

        with desktop_input_lock(payload["timeout"]):
            UIAutomation(payload["pid"]).invoke_dispatcher(
                request_id, before_dispatch=lambda: emit("dispatch_attempted")
            )
        emit("complete")
    except Exception as error:
        emit("failed", error=f"{type(error).__name__}: {error}")
        raise SystemExit(1) from None


if __name__ == "__main__":
    _main()
