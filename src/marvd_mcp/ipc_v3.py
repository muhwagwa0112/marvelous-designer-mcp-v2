"""Opt-in v3 transport. Explicit paths/identity/secret/clocks; no native API imports.

The trigger runs in a daemon delivery thread with a bounded wait. It must only
deliver input to the reviewed UI worker, never execute MD native calls. A hung
trigger may outlive submit; ownership remains quarantined until reconciled.
"""

from __future__ import annotations

import os
import sqlite3
import threading
from collections.abc import Callable
from dataclasses import dataclass  # noqa: F401 - re-exported
from pathlib import Path
from typing import Any
from uuid import uuid4  # noqa: F401 - re-exported

from .ipc_files import QueuePaths, publish, quarantine, read_envelope, sync_directory
from .shared.codec import canonical_bytes, loads
from .shared.protocol import (
    InstanceIdentity,  # noqa: F401 - re-exported
    ProtocolError,
    make_marker,
    make_receipt,
    positive_seconds,
    sha256,
    strict_uuid,  # noqa: F401 - re-exported
    validate_marker,
    validate_receipt,
    validate_request,
)
from .state.coordinator import InstanceCoordinator
from .state.db import StateConflict
from .state.prepared import redact_result, require_secret_free


def _publish(path: Path, value: dict[str, Any], *, max_bytes: int = 4 * 1024 * 1024) -> None:
    publish(path, value, max_bytes=max_bytes)


def _read(path: Path, *, max_bytes: int = 4 * 1024 * 1024) -> dict[str, Any]:
    return read_envelope(path, max_bytes=max_bytes)


def _quarantine(paths: QueuePaths, path: Path) -> None:
    quarantine(paths.quarantine, path)


class DispatcherPortV3:
    """Plugin-side file/DB helpers; caller owns UI-thread/native/contract validation."""

    def __init__(
        self,
        paths: QueuePaths,
        coordinator: InstanceCoordinator,
        *,
        secret: bytes,
        clock: Callable[[], float],
        config_sha256: str,
        contract_sha256: str,
    ):
        if not isinstance(secret, bytes) or not secret:
            raise ValueError("An existing dedicated v3 key is required")
        self.paths, self.coordinator, self.secret, self.clock = paths, coordinator, secret, clock
        self.config_sha256, self.contract_sha256 = sha256(config_sha256), sha256(contract_sha256)
        paths.ensure()

    def _request(self, request_id: str) -> dict[str, Any]:
        row = self.coordinator.get_request(request_id)
        request = validate_request(row["payload"], self.secret, instance=self.paths.instance)
        if (
            request["config_sha256"] != self.config_sha256
            or request["contract_sha256"] != self.contract_sha256
        ):
            raise ProtocolError("Plugin configuration/contract mismatch")
        return request

    def claim_request(self, request_id: str) -> dict[str, Any] | None:
        """Claim only this exact instance's inbox. Never resume processing files."""
        source = self.paths.file("inbox", request_id)
        if not source.exists():
            return None
        try:
            request = validate_request(
                _read(source), self.secret, instance=self.paths.instance, now=self.clock()
            )
            if request["request_id"] != request_id:
                raise ProtocolError("Filename/request ID mismatch")
            journal_request = self._request(request_id)
            if canonical_bytes(request) != canonical_bytes(journal_request):
                raise ProtocolError("Queue/journal payload mismatch")
            if not self.coordinator.transition(
                request_id, instance=self.paths.instance, expected="dispatching", state="claimed"
            ):
                return None
            destination = self.paths.file("processing", request_id)
            os.link(source, destination)
            source.unlink()
            sync_directory(destination.parent)
            marker = make_marker(request, "claimed", self.clock(), self.secret)
            _publish(self.paths.file("markers", request_id, ".claimed.json"), marker)
            return request
        except (ValueError, TypeError, OSError, StateConflict, LookupError, sqlite3.Error):
            # A crash anywhere after CAS remains claimed/unknown; it is never retried.
            try:
                row = self.coordinator.get_request(request_id)
                if row["instance_key"] == self.paths.instance.key:
                    self.coordinator.mark_unknown(request_id, reason_code="CLAIM_REJECTED")
            except LookupError:
                pass
            _quarantine(self.paths, source)
            raise

    def mark_native_started(self, request_id: str) -> dict[str, Any]:
        """Call immediately before native on the UI thread; failure MUST abort native."""
        request = self._request(request_id)
        validate_request(request, self.secret, instance=self.paths.instance, now=self.clock())
        claimed = _read(self.paths.file("markers", request_id, ".claimed.json"))
        if validate_marker(claimed, request, self.secret)["stage"] != "claimed":
            raise ProtocolError("Missing claim marker")
        if not self.coordinator.transition(
            request_id, instance=self.paths.instance, expected="claimed", state="native_started"
        ):
            raise StateConflict("Request is not a new claim; native replay forbidden")
        marker = make_marker(request, "native_started", self.clock(), self.secret)
        try:
            _publish(self.paths.file("markers", request_id, ".native_started.json"), marker)
        except (OSError, ValueError):
            self.coordinator.mark_unknown(request_id, reason_code="START_MARKER_UNCERTAIN")
            raise
        return marker

    def write_result(self, request_id: str, result: dict[str, Any]) -> dict[str, Any]:
        """Write the final signed receipt before updating DB. Safe to repeat identical bytes."""
        request = self._request(request_id)
        row = self.coordinator.get_request(request_id)
        if row["state"] not in {"claimed", "native_started", "unknown", "responded"}:
            raise StateConflict("No claimed request for result")
        if bool(row["native_started"]) != result.get("native_started"):
            raise StateConflict("Result contradicts native-start journal")
        receipt = make_receipt(request, redact_result(result), self.secret)
        path = self.paths.file("responses", request_id)
        try:
            _publish(path, receipt)
        except FileExistsError as error:
            prior = _read(path)
            validate_receipt(prior, request, self.secret)
            if canonical_bytes(prior) != canonical_bytes(receipt):
                raise StateConflict("Final receipt is immutable") from error
        self.coordinator.reconcile_receipt(receipt, secret=self.secret)
        return receipt


class DispatcherClientV3:
    def __init__(
        self,
        paths: QueuePaths,
        coordinator: InstanceCoordinator,
        *,
        secret: bytes,
        trigger: Callable[[str, float], None],
        clock: Callable[[], float],
        monotonic: Callable[[], float],
        sleep: Callable[[float], None],
    ):
        if not isinstance(secret, bytes) or not secret:
            raise ValueError("An existing dedicated v3 key is required")
        if coordinator.database.busy_timeout != 0:
            raise ValueError(
                "Transport requires fail-fast SQLite (busy_timeout=0) for its outer budget"
            )
        self.paths, self.coordinator, self.secret = paths, coordinator, secret
        self.trigger, self.clock, self.monotonic, self.sleep = trigger, clock, monotonic, sleep

    @staticmethod
    def _outcome(
        request_id: str, *, submitted: bool, reason: str, native_started: bool = False
    ) -> dict[str, Any]:
        return {
            "protocol_version": 3,
            "request_id": request_id,
            "transport_state": "uncertain" if submitted else "not_submitted",
            "api_outcome": "unknown" if submitted else "not_called",
            "postcondition_state": "not_checked",
            "effect_state": "unknown" if submitted else "none",
            "native_started": native_started,
            "reason_code": reason,
            "result": None,
            "evidence_origin": "host_observation",
            "artifacts": [],
        }

    def submit_v3(
        self, request: dict[str, Any], owner_token: str, *, timeout: float
    ) -> dict[str, Any]:
        started = self.monotonic()
        deadline = started + positive_seconds(timeout)
        # Detach from mutable caller dictionaries before signing/correlation/journaling.
        request = loads(canonical_bytes(request))
        validate_request(request, self.secret, instance=self.paths.instance, now=self.clock())
        require_secret_free(request)
        if len(canonical_bytes(request)) > 4 * 1024 * 1024:
            raise ProtocolError("Request exceeds size limit")
        request_id = request["request_id"]
        registered = False
        dispatching = False

        def metadata_write(callback):
            # These transactions precede queue publication. SQLite rolls back
            # a failed transaction, so waiting for its writer does not repeat
            # a native submission. Keep all waits inside the caller's budget.
            while True:
                try:
                    return callback()
                except sqlite3.OperationalError as error:
                    remaining = deadline - self.monotonic()
                    if (getattr(error, "sqlite_errorcode", 0) or 0) & 0xFF not in {
                        sqlite3.SQLITE_BUSY,
                        sqlite3.SQLITE_LOCKED,
                    } or remaining <= 0:
                        raise
                    self.sleep(min(0.01, remaining))

        try:
            self.paths.ensure()
            if self.monotonic() >= deadline:
                return self._outcome(request_id, submitted=False, reason="DEADLINE_EXPIRED")
            registered = metadata_write(
                lambda: self.coordinator.register_ready(request, owner_token)
            )
            if not registered:
                return self.reconcile_request(request_id)  # Observation only, never trigger again.
            if self.monotonic() >= deadline:
                self.coordinator.cancel_ready(request_id, owner_token)
                return self._outcome(request_id, submitted=False, reason="DEADLINE_EXPIRED")
            if not metadata_write(
                lambda: self.coordinator.transition(
                    request_id,
                    instance=self.paths.instance,
                    expected="ready",
                    state="dispatching",
                    owner_token=owner_token,
                )
            ):
                raise StateConflict("Dispatch CAS lost")
            dispatching = True  # Includes the queue publication crash window.
            if self.monotonic() >= deadline:
                return self._uncertain(request_id, "DEADLINE_EXPIRED")
            _publish(self.paths.file("inbox", request_id), request)
            remaining = deadline - self.monotonic()
            if remaining <= 0:
                return self._uncertain(request_id, "DEADLINE_EXPIRED")
            done = threading.Event()
            delivery_failed = threading.Event()

            def deliver() -> None:
                try:
                    budget = deadline - self.monotonic()
                    if budget <= 0:
                        delivery_failed.set()
                    else:
                        self.trigger(request_id, budget)
                except Exception:
                    # Exception text can contain secrets; store only a reason code.
                    delivery_failed.set()
                finally:
                    done.set()

            threading.Thread(target=deliver, name="marvd-v3-delivery", daemon=True).start()
            while self.monotonic() < deadline:
                # Receipt wins over a delivery error: a trigger can deliver then raise.
                if self.paths.file("responses", request_id).exists():
                    try:
                        return self.reconcile_request(request_id)
                    except sqlite3.OperationalError as error:
                        # SQLite exposes extended codes too (observed 261,
                        # SQLITE_BUSY_RECOVERY, during concurrent WAL opens).
                        if (getattr(error, "sqlite_errorcode", 0) or 0) & 0xFF not in {
                            sqlite3.SQLITE_BUSY,
                            sqlite3.SQLITE_LOCKED,
                        }:
                            raise
                        # Observe the same immutable receipt after a short DB CAS
                        # collision. No queue publication or UI/native retry.
                        self.sleep(min(0.01, max(0.0, deadline - self.monotonic())))
                        continue
                if done.is_set() and delivery_failed.is_set():
                    return self._uncertain(request_id, "TRIGGER_UNCERTAIN")
                self.sleep(min(0.01, max(0.0, deadline - self.monotonic())))
            return self._uncertain(request_id, "REQUEST_UNCERTAIN")
        except (OSError, ValueError, StateConflict, sqlite3.Error):
            if dispatching:
                return self._uncertain(request_id, "DISPATCH_UNCERTAIN")
            if registered:
                self.coordinator.cancel_ready(request_id, owner_token)
            raise  # No fabricated response for pre-dispatch policy/ownership failures.

    def _uncertain(self, request_id: str, reason: str) -> dict[str, Any]:
        try:
            self.coordinator.mark_unknown(request_id, reason_code=reason)
            row = self.coordinator.get_request(request_id)
        except sqlite3.Error:
            # The already committed dispatching/claimed/started row still blocks
            # another request and owner. Do not wait past the outer budget on DB IO.
            return self._outcome(request_id, submitted=True, reason="JOURNAL_UNAVAILABLE")
        if row["receipt"] is not None:
            validate_receipt(row["receipt"], row["payload"], self.secret)
            return row["receipt"]["operation_result"]
        return self._outcome(
            request_id, submitted=True, reason=reason, native_started=bool(row["native_started"])
        )

    def authenticated_request(self, request_id):
        """Read the original signed request without publishing or native work."""
        return validate_request(
            self.coordinator.get_request(request_id)["payload"],
            self.secret,
            instance=self.paths.instance,
        )

    def authenticated_receipt(self, request_id, *, expected_request=None):
        """Return only the signed correlated journal receipt, with no native wake."""
        try:
            row = self.coordinator.get_request(request_id)
        except LookupError:
            return None
        request = validate_request(row["payload"], self.secret, instance=self.paths.instance)
        if expected_request is not None and canonical_bytes(request) != canonical_bytes(
            expected_request
        ):
            raise ProtocolError("NATIVE_JOB_BUDGET_REQUEST_CORRELATION_CHANGED")
        if row["receipt"] is None:
            self.reconcile_request(request_id)
            row = self.coordinator.get_request(request_id)
        if row["receipt"] is None:
            return None
        return validate_receipt(row["receipt"], request, self.secret)

    def reconcile_request(self, request_id: str) -> dict[str, Any]:
        """Observe persisted receipt/markers. Never publish, trigger, claim, or call native."""
        row = self.coordinator.get_request(request_id)
        request = validate_request(row["payload"], self.secret, instance=self.paths.instance)
        path = self.paths.file("responses", request_id)
        if row["receipt"] is not None:
            validate_receipt(row["receipt"], request, self.secret)
            return row["receipt"]["operation_result"]
        if path.exists():
            try:
                receipt = validate_receipt(_read(path), request, self.secret)
                return self.coordinator.reconcile_receipt(receipt, secret=self.secret)
            except (ValueError, TypeError, OSError, StateConflict):
                _quarantine(self.paths, path)
                return self._uncertain(request_id, "RECEIPT_REJECTED")
        if row["state"] in {"ready", "cancelled"}:
            return self._outcome(request_id, submitted=False, reason="NOT_PUBLISHED")
        for stage in ("claimed", "native_started"):
            marker_path = self.paths.file("markers", request_id, "." + stage + ".json")
            if marker_path.exists():
                try:
                    marker = validate_marker(_read(marker_path), request, self.secret)
                    if marker["stage"] != stage:
                        raise ProtocolError("Marker filename/stage mismatch")
                except (ValueError, TypeError, OSError):
                    _quarantine(self.paths, marker_path)
                    return self._uncertain(request_id, "MARKER_REJECTED")
        return self._uncertain(request_id, "RECOVERY_REQUIRED")
