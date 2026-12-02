"""v4 transport: fenced command publication, guarded entry and signed receipts (N02 / 04.C-E).

The broker owns publication: it fixes the request/permit/job/step identity, records the immutable
command plus an ``issued`` permit in one short transaction, publishes the signed envelope to the
exact instance queue and wakes the candidate entry once. The kernel owns entry: it re-validates the
wire under the OS guard, performs the exact-binding CAS from ``issued`` to ``entered`` and only then
calls native. A client timeout is never a native failure - observation continues from the receipt.
"""

from __future__ import annotations

import hashlib
import sqlite3
import threading
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .ipc_files import compare_bytes, publish, quarantine, read_envelope
from .shared.codec import canonical_bytes
from .shared.command_v4 import (
    CANDIDATE_ACCEPTED_VERSIONS,
    COMMAND_VERSION,
    ParsedCommand,
    envelope_v4,
    make_receipt_v4,
    parse_command,
    parse_strict_json,
    validate_receipt_v4,
)
from .shared.fence import FenceAuthority, FenceUnavailable, FenceV4, InstanceGuard
from .shared.protocol import (
    InstanceIdentity,
    ProtocolError,
    positive_seconds,
    strict_uuid,
    timestamp,
)
from .state.db import StateConflict
from .state.execution import ExecutionStore


class ExecutionRefused(RuntimeError):
    """Kernel-side refusal with a machine reason code; native is never called afterwards."""

    def __init__(self, reason_code: str, detail: Mapping[str, Any] | None = None) -> None:
        super().__init__(reason_code)
        self.reason_code = reason_code
        self.detail = dict(detail or {})


@dataclass(frozen=True)
class CommandPaths:
    """v4 queue root. Separate directories from v3 so a legacy file can never be claimed here."""

    root: Path
    instance: InstanceIdentity

    def __post_init__(self) -> None:
        object.__setattr__(self, "root", Path(self.root).resolve())
        if not isinstance(self.instance, InstanceIdentity):
            raise ValueError("Full instance identity required")

    @property
    def base(self) -> Path:
        return self.root / self.instance.key

    @property
    def commands(self) -> Path:
        return self.base / "v4" / "commands"

    @property
    def receipts(self) -> Path:
        return self.base / "v4" / "receipts"

    @property
    def markers(self) -> Path:
        return self.base / "v4" / "markers"

    @property
    def quarantine(self) -> Path:
        return self.base / "v4" / "quarantine"

    def ensure(self) -> None:
        for directory in (self.commands, self.receipts, self.markers, self.quarantine):
            directory.mkdir(parents=True, exist_ok=True)
            if not directory.resolve().is_relative_to(self.root):
                raise ProtocolError("Queue directory escapes configured root")

    def file(self, area: str, request_id: str) -> Path:
        strict_uuid(request_id)
        suffixes = {
            "commands": ".json",
            "receipts": ".v4.json",
            "markers": ".entered.json",
            "quarantine": ".json",
        }
        if area not in suffixes:
            raise ProtocolError("Unknown v4 queue area")
        path = getattr(self, area) / (request_id + suffixes[area])
        if path.is_symlink() or not path.resolve().is_relative_to(self.root):
            raise ProtocolError("Queue path escapes configured root")
        return path


@dataclass(frozen=True)
class ClaimedCommand:
    parsed: ParsedCommand
    permit: Mapping[str, Any]
    marker: Mapping[str, Any]


class DispatcherClientV4:
    """Broker/CLI side: publish once, wake once, then observe the receipt."""

    def __init__(
        self,
        paths: CommandPaths,
        execution: ExecutionStore,
        *,
        secret: bytes,
        broker_id: str,
        authority_root: str,
        epoch: int,
        trigger: Callable[[str, float], None],
        clock: Callable[[], float],
        monotonic: Callable[[], float],
        sleep: Callable[[float], None],
        accepted_versions: tuple[int, ...] = CANDIDATE_ACCEPTED_VERSIONS,
    ) -> None:
        if not isinstance(secret, bytes) or not secret:
            raise ValueError("An existing dedicated key is required")
        strict_uuid(broker_id)
        self.paths, self.execution, self.secret = paths, execution, secret
        self.broker_id, self.authority_root, self.epoch = broker_id, authority_root, epoch
        self.trigger, self.clock, self.monotonic, self.sleep = trigger, clock, monotonic, sleep
        self.accepted_versions = accepted_versions

    # -- outcome helpers ---------------------------------------------------------
    @staticmethod
    def outcome(
        request_id: str,
        *,
        submitted: bool,
        reason: str | None,
        native_entry_state: str = "not_entered",
        responded: bool = False,
        result: Mapping[str, Any] | None = None,
        receipt_ref: Mapping[str, Any] | None = None,
        command_state: str | None = None,
        transport_meta: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Project a receipt's operation_result onto the caller's contract (M02 D-M02.1).

        The encoded native payload stays in result, the receipt's own artifact list stays in
        artifacts, and the signed receipt itself is referenced beside them instead of being nested
        inside result. A payload that is legitimately zero, false or an empty list keeps that
        value: nothing here turns "the document really has no fabrics" into a missing result.
        """
        operation = dict(result or {})
        observed = bool(operation)
        submitted_state = "uncertain" if submitted else "not_submitted"
        return {
            **(
                {"native_call_budget": operation["native_call_budget"]}
                if "native_call_budget" in operation
                else {}
            ),
            "protocol_version": COMMAND_VERSION,
            "request_id": request_id,
            "transport_state": "responded" if responded else submitted_state,
            "api_outcome": (
                operation.get("api_outcome")
                if observed
                else "unknown"
                if submitted
                else "not_called"
            ),
            "postcondition_state": (
                operation.get("postcondition_state") if observed else "not_checked"
            ),
            "effect_state": (
                operation.get("effect_state") if observed else "unknown" if submitted else "none"
            ),
            "native_started": bool(operation.get("native_started"))
            if observed
            else native_entry_state in {"entry_committed", "returned", "async_pending"},
            "native_entry_state": native_entry_state,
            "reason_code": reason if reason is not None else operation.get("reason_code"),
            "evidence_origin": (
                operation.get("evidence_origin") if observed else "host_observation"
            ),
            "result": operation.get("result") if observed else None,
            "artifacts": list(operation.get("artifacts") or []) if observed else [],
            "receipt_ref": dict(receipt_ref) if receipt_ref else None,
            "command_state": command_state,
            "transport_meta": dict(transport_meta) if transport_meta else None,
        }

    # -- publication -------------------------------------------------------------
    def publish(
        self,
        request: Mapping[str, Any],
        *,
        fence_fields: Mapping[str, Any],
        policy_hash: str,
        document_id: str,
        document_generation: int,
        instance_process_key: str,
        plugin_nonce: str,
        job_id: str,
        step_id: str,
        permit_id: str,
        timeout: float,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        """Record, publish and wake once; identical re-publication is idempotent (CD-020)."""
        request_id = str(request.get("request_id") if request_id is None else request_id)
        fence = FenceV4(
            epoch=self.epoch,
            broker_instance_id=self.broker_id,
            permit_id=permit_id,
            job_id=job_id,
            step_id=step_id,
            request_id=request_id,
            document_generation=int(document_generation),
            policy_grant_sha256=str(policy_hash),
        )
        encoded = envelope_v4(
            request, fence=fence, broker_root=self.authority_root, secret=self.secret
        )
        command_hash = hashlib.sha256(
            canonical_bytes({key: value for key, value in encoded.items() if key != "signature"})
        ).hexdigest()
        # The signed request deadline bounds the permit: the caller's wakeup budget is not the
        # native entry deadline, and a late receipt is reconciled from the file, never re-sent.
        expires_at = timestamp(str(request["deadline_at"]))
        if expires_at <= self.clock():
            raise ProtocolError("REQUEST_DEADLINE_EXPIRED")
        self.execution.record_command(
            request_id=request_id,
            command_sha256=command_hash,
            raw_bytes=canonical_bytes(encoded),
            instance_process_key=instance_process_key,
            plugin_nonce=plugin_nonce,
            job_id=job_id,
            step_id=step_id,
            broker_id=self.broker_id,
            epoch=self.epoch,
            permit_id=permit_id,
            policy_hash=policy_hash,
            document_id=document_id,
            document_generation=int(document_generation),
            expires_at=expires_at,
        )
        self.paths.ensure()
        command_path = self.paths.file("commands", request_id)
        already_published = command_path.exists()
        if already_published and not compare_bytes(command_path, encoded):
            raise ProtocolError("COMMAND_FILE_CONFLICT")
        # One overall budget for publication, wakeup and waiting: the wakeup consumes part of it
        # and the wait continues with the rest (M02 D-M02.6, RW-019).
        deadline = self.monotonic() + positive_seconds(timeout)
        if not already_published:
            publish(command_path, encoded)
            remaining = deadline - self.monotonic()
            if remaining > 0:
                self._wake(request_id, remaining)
        return self._wait(request_id, max(0.0, deadline - self.monotonic()))

    def _wake(self, request_id: str, timeout: float) -> None:
        deadline = self.monotonic() + positive_seconds(timeout)
        done = threading.Event()

        def deliver() -> None:
            try:
                budget = deadline - self.monotonic()
                if budget > 0:
                    self.trigger(request_id, budget)
            except Exception:  # noqa: BLE001 - the receipt decides, not the trigger
                pass
            finally:
                done.set()

        threading.Thread(target=deliver, name="marvd-v4-wakeup", daemon=True).start()
        done.wait(timeout=positive_seconds(timeout))

    def _wait(self, request_id: str, budget: float) -> dict[str, Any]:
        deadline = self.monotonic() + max(0.0, float(budget))
        while True:
            # Delivery may consume the budget after the kernel has already
            # published its receipt. Sample that receipt once before declaring
            # uncertainty; this never grants another wake or native entry.
            observed = self.observe(request_id)
            if observed["transport_state"] == "responded":
                return observed
            remaining = deadline - self.monotonic()
            if remaining <= 0:
                break
            self.sleep(min(0.01, remaining))
        self.execution.mark_unknown(request_id, reason_code="REQUEST_UNCERTAIN")
        return self.outcome(
            request_id,
            submitted=True,
            reason="REQUEST_UNCERTAIN",
            native_entry_state=self._entry_state(request_id),
        )

    def _entry_state(self, request_id: str) -> str:
        command = self.execution.command(request_id) or {}
        return {
            "issued": "not_entered",
            "revoked": "not_entered",
            "entering": "entry_committed",
            "unknown": "entry_committed",
            "receipted": "returned",
        }.get(str(command.get("state")), "not_entered")

    # -- observation -------------------------------------------------------------
    def authenticated_request(self, request_id):
        """Read the original authenticated command view, without native work."""
        return dict(self._parse_published(request_id).request_view)

    def authenticated_receipt(self, request_id, *, expected_request=None):
        """Return the actual signed command-correlated receipt; never wake native."""
        try:
            parsed = self._parse_published(request_id)
        except LookupError:
            return None
        if expected_request is not None:
            expected_core = {
                key: value
                for key, value in expected_request.items()
                if key not in {"signature", "protocol_version"}
            }
            if canonical_bytes(expected_core) != canonical_bytes(dict(parsed.request_view)):
                raise ProtocolError("NATIVE_JOB_BUDGET_REQUEST_CORRELATION_CHANGED")
        stored = self.execution.receipt(request_id)
        if stored is None:
            self.observe(request_id)
            stored = self.execution.receipt(request_id)
        if stored is None:
            return None
        return validate_receipt_v4(
            stored["receipt"], parsed, secret=self.secret, **self._receipt_scope()
        )

    def observe(self, request_id: str) -> dict[str, Any]:
        """Observe stored state only: never publish, wake, claim or call native."""
        parsed = self._parse_published(request_id)
        stored = self.execution.receipt(request_id)
        if stored is not None:
            scope = self._receipt_scope()
            validate_receipt_v4(stored["receipt"], parsed, secret=self.secret, **scope)
            return self.outcome(
                request_id,
                submitted=True,
                reason=None,
                responded=True,
                native_entry_state=stored["native_entry_state"],
                result=stored["receipt"]["operation_result"],
                receipt_ref={
                    "stored": "db",
                    "receipt_hash": stored["receipt_hash"],
                    "request_id": request_id,
                },
                command_state=self._command_state(request_id),
                transport_meta=self._transport_meta(stored["receipt"]),
            )
        receipt_path = self.paths.file("receipts", request_id)
        if receipt_path.exists():
            try:
                receipt = validate_receipt_v4(
                    read_envelope(receipt_path), parsed, secret=self.secret, **self._receipt_scope()
                )
                receipt_hash = hashlib.sha256(canonical_bytes(receipt)).hexdigest()
                self.execution.finalize_receipt(receipt, receipt_hash=receipt_hash)
                return self.outcome(
                    request_id,
                    submitted=True,
                    reason=None,
                    responded=True,
                    native_entry_state=receipt["native_entry_state"],
                    result=receipt["operation_result"],
                    receipt_ref={
                        "stored": "file",
                        "receipt_hash": receipt_hash,
                        "request_id": request_id,
                        "path": str(receipt_path),
                    },
                    command_state=self._command_state(request_id),
                    transport_meta=self._transport_meta(receipt),
                )
            except (ValueError, TypeError, OSError, StateConflict):
                quarantine(self.paths.quarantine, receipt_path)
                return self.outcome(
                    request_id,
                    submitted=True,
                    reason="RECEIPT_REJECTED",
                    native_entry_state=self._entry_state(request_id),
                    command_state=self._command_state(request_id),
                )
        return self.outcome(
            request_id,
            submitted=True,
            reason="RECOVERY_REQUIRED",
            native_entry_state=self._entry_state(request_id),
            command_state=self._command_state(request_id),
        )

    def _command_state(self, request_id: str) -> str:
        return str((self.execution.command(request_id) or {}).get("state") or "")

    @staticmethod
    def _transport_meta(receipt: Mapping[str, Any]) -> dict[str, Any]:
        """Outer receipt facts stay outside the projected result (M02 D-M02.1)."""
        return {
            key: receipt.get(key)
            for key in (
                "native_entry_state",
                "return_kind",
                "physical_instance_key",
                "plugin_nonce",
                "document_id",
                "document_generation",
                "job_id",
                "step_id",
                "permit_id",
            )
        }

    def _receipt_scope(self) -> dict[str, str]:
        """The exact process identity a receipt has to name to belong to this command."""
        return {
            "physical_instance_key": self.paths.instance.key,
            "plugin_nonce": str(self.paths.instance.plugin_session_nonce),
        }

    def _parse_published(self, request_id: str) -> ParsedCommand:
        path = self.paths.file("commands", request_id)
        stored_receipt = None
        try:
            envelope = read_envelope(path)
        except FileNotFoundError:
            # The kernel can archive a completed command on its next queue scan.
            # An issued database row alone does not prove publication or entry.
            command = self.execution.command(request_id)
            stored_receipt = self.execution.receipt(request_id)
            if (
                not command
                or command["state"] != "receipted"
                or not stored_receipt
                or stored_receipt["conflicting"]
            ):
                raise LookupError("V4_COMMAND_NOT_PUBLISHED") from None
            envelope = parse_strict_json(bytes(command["raw_bytes"]))
        # Observation authenticates the stored command; it never re-judges its entry deadline,
        # because a late authentic receipt must still be settlable (M02 D-M02.2).
        parsed = parse_command(
            envelope,
            self.secret,
            instance=self.paths.instance,
            now=self.clock(),
            authority_root=self.authority_root,
            authorize_entry=False,
            accepted_versions=self.accepted_versions,
        )
        if parsed.request_id != request_id:
            raise ProtocolError("COMMAND_ID_MISMATCH")
        if stored_receipt is not None:
            validate_receipt_v4(
                stored_receipt["receipt"], parsed, secret=self.secret, **self._receipt_scope()
            )
        return parsed

    def cancel_queued(
        self, request_id: str, *, reason_code: str = "CANCEL_QUEUED"
    ) -> dict[str, Any]:
        return self.execution.revoke_issued(request_id, reason_code=reason_code)


class DispatcherPortV4:
    """Kernel side: strict claim under the OS guard, then one native call, then the receipt."""

    def __init__(
        self,
        paths: CommandPaths,
        execution: ExecutionStore,
        *,
        secret: bytes,
        authority_root: str,
        config_sha256: str,
        contract_sha256: str,
        instance_process_key: str,
        clock: Callable[[], float] = None,
        guard_timeout_ms: int = 0,
        authority: FenceAuthority | None = None,
        accepted_versions: tuple[int, ...] = CANDIDATE_ACCEPTED_VERSIONS,
    ) -> None:
        if not isinstance(secret, bytes) or not secret:
            raise ValueError("An existing dedicated key is required")
        import time as _time

        self.paths, self.execution, self.secret = paths, execution, secret
        self.authority_root = str(authority_root)
        self.config_sha256 = str(config_sha256)
        self.contract_sha256 = str(contract_sha256)
        self.instance_process_key = str(instance_process_key)
        self.clock = clock or _time.time
        self.guard_timeout_ms = int(guard_timeout_ms)
        self.accepted_versions = accepted_versions
        # The recorded broker leadership (jobs.sqlite3) is separate from the v4 execution tables;
        # a stale epoch must be refused before the entry CAS (CD-022).
        self.authority = authority

    def _load(self, request_id: str) -> ParsedCommand:
        path = self.paths.file("commands", request_id)
        if not path.exists():
            raise ExecutionRefused("COMMAND_NOT_FOUND")
        try:
            parsed = parse_command(
                read_envelope(path),
                self.secret,
                instance=self.paths.instance,
                now=self.clock(),
                authority_root=self.authority_root,
                accepted_versions=self.accepted_versions,
            )
        except ProtocolError as error:
            if str(error) == "REQUEST_DEADLINE_EXPIRED":
                # An issued-but-unentered command past its deadline is revoked, never executed, and
                # its authentic bytes stay in place for the recovery inventory (04.3).
                self.execution.revoke_issued(request_id, reason_code="REQUEST_DEADLINE_EXPIRED")
                raise ExecutionRefused("REQUEST_DEADLINE_EXPIRED") from None
            quarantine(self.paths.quarantine, path)
            raise ExecutionRefused(str(error)) from None
        if (
            parsed.request_view["config_sha256"] != self.config_sha256
            or parsed.request_view["contract_sha256"] != self.contract_sha256
        ):
            raise ExecutionRefused("CONFIG_OR_CONTRACT_MISMATCH")
        return parsed

    @contextmanager
    def claim(self, request_id: str) -> Iterator[ClaimedCommand]:
        """Hold the execution guard across the caller's native call and receipt write."""
        parsed = self._load(request_id)
        fence = parsed.fence
        if fence is None:  # pragma: no cover - parse_command already guarantees a fence
            raise ExecutionRefused("FENCE_MISSING")
        # The guard is the physical MD process, never a plugin session nonce (03.4, CD-021).
        guard = InstanceGuard.for_instance(self.paths.instance, timeout_ms=self.guard_timeout_ms)
        acquired = guard.acquire()
        if not acquired.acquired:
            raise ExecutionRefused(acquired.reason_code or "NATIVE_GUARD_HELD")
        if acquired.abandoned:
            guard.release()
            raise ExecutionRefused("CONSISTENCY_UNPROVEN", {"abandoned": True})
        try:
            if self.authority is not None:
                try:
                    refusal = self.authority.check_v4(self.paths.instance.key, fence)
                except FenceUnavailable as error:
                    raise ExecutionRefused(str(error)) from None
                if refusal is not None:
                    raise ExecutionRefused(refusal)
            entered = self.execution.enter_native(
                request_id=request_id,
                command_sha256=parsed.command_sha256,
                permit_id=fence.permit_id,
                instance_process_key=self.instance_process_key,
                plugin_nonce=str(self.paths.instance.plugin_session_nonce),
                broker_id=fence.broker_instance_id,
                epoch=fence.epoch,
                job_id=fence.job_id,
                step_id=fence.step_id,
                document_generation=fence.document_generation,
                grant_hash=fence.policy_grant_sha256,
            )
            if not entered["entered"]:
                raise ExecutionRefused(str(entered["reason_code"]), entered)
            marker = {
                "protocol_version": COMMAND_VERSION,
                "request_id": request_id,
                "command_sha256": parsed.command_sha256,
                "permit_id": fence.permit_id,
                "stage": "entered",
                "at": self.clock(),
            }
            marker_path = self.paths.file("markers", request_id)
            if not marker_path.exists():
                publish(marker_path, marker)
            yield ClaimedCommand(
                parsed=parsed, permit=self.execution.permit(request_id) or {}, marker=marker
            )
        finally:
            guard.release()

    def write_receipt(
        self,
        claimed: ClaimedCommand,
        result: Mapping[str, Any],
        *,
        native_entry_state: str = "returned",
        return_kind: str = "synchronous",
    ) -> dict[str, Any]:
        """Receipt file first, then the DB reflection; identical repeats are idempotent."""
        parsed = claimed.parsed
        receipt = make_receipt_v4(
            parsed,
            result,
            secret=self.secret,
            native_entry_state=native_entry_state,
            physical_instance_key=self.instance_process_key,
            plugin_nonce=str(self.paths.instance.plugin_session_nonce),
            document_id=str(parsed.request_view["document_id"]),
            return_kind=return_kind,
        )
        path = self.paths.file("receipts", parsed.request_id)
        receipt_hash = hashlib.sha256(canonical_bytes(receipt)).hexdigest()
        try:
            publish(path, receipt)
        except FileExistsError:
            current = read_envelope(path)
            validate_receipt_v4(
                current,
                parsed,
                secret=self.secret,
                physical_instance_key=self.instance_process_key,
                plugin_nonce=str(self.paths.instance.plugin_session_nonce),
            )
            if canonical_bytes(current) != canonical_bytes(receipt):
                raise StateConflict("CONFLICTING_TERMINAL") from None
        with suppress(sqlite3.Error):
            # The signed file is authoritative; the broker reconciles the projection later.
            self.execution.finalize_receipt(receipt, receipt_hash=receipt_hash)
        return receipt
