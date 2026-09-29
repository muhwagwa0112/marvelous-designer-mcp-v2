"""Stdlib plugin callback lifetime/correlation adapter. No native/network imports."""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Callable

from .results import evaluate_result
from .shared.codec import NativeCodec, canonical_bytes, digest, loads
from .shared.protocol import validate_request
from .state.db import StateConflict
from .state.prepared import (
    PreparedActionStore,
    redact_result,
    require_secret_free,  # noqa: F401 - re-exported
    resolve_secret_handle,
)


def _safe_response(value: dict) -> dict:
    """Typed ordinary JSON only; headers/cookies/body credentials are never archived."""
    if type(value) is not dict:
        raise ValueError("TYPED_CALLBACK_RESPONSE_REQUIRED")

    def clean(item):
        if isinstance(item, list):
            return [clean(child) for child in item]
        if isinstance(item, dict):
            if "$codec" in item:
                raise ValueError("CALLBACK_SERIALIZER_MUST_RETURN_NAMED_JSON_FIELDS")
            return {
                key: "[REDACTED]"
                if key.lower() in {"headers", "cookies", "query", "raw_body"}
                else clean(child)
                for key, child in item.items()
            }
        return item

    return redact_result(clean(value))


class CallbackAdapter:
    """Retain this adapter for the plugin session's lifetime.

    native_submit(decoded, on_response, on_finished) is an installed reviewed
    function; request decoder and typed serializer are equally trusted adapters.
    submit is main-thread only; callbacks may arrive on native threads. Terminal
    writes are serialized per action and use fixed PreparedActionStore identities.
    """

    def __init__(
        self,
        store: PreparedActionStore,
        *,
        bindings: dict,
        native_submit: Callable,
        decode_request: Callable,
        serialize_response: Callable,
        evaluate_submission: Callable,
        evaluate_http: Callable,
        secret_resolver: Callable[[str], bytes],
        live_context: Callable,
        response_count: Callable | None = None,
        response_identity: Callable | None = None,
        max_actions: int = 128,
        max_responses: int = 128,
    ):
        if (
            type(max_actions) is not int
            or max_actions < 1
            or type(max_responses) is not int
            or max_responses < 1
        ):
            raise ValueError("CALLBACK_LIMIT_INVALID")
        self.store, self.bindings = store, loads(canonical_bytes(bindings))
        self.native_submit, self.decode_request = native_submit, decode_request
        self.serialize_response, self.evaluate_submission, self.evaluate_http = (
            serialize_response,
            evaluate_submission,
            evaluate_http,
        )
        self.secret_resolver, self.live_context = secret_resolver, live_context
        self.response_count, self.response_identity = response_count, response_identity
        self.max_actions, self.max_responses = max_actions, max_responses
        self._retained, self._lock = {}, threading.RLock()
        # A durable extra CAS is necessary if an adapter is reconstructed while a
        # journal request is native_started. It NEVER permits replay after a crash.
        with store.database.transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS external_callback_submissions (
                action_id TEXT PRIMARY KEY, request_id TEXT UNIQUE NOT NULL,
                request_sha256 TEXT NOT NULL, phase TEXT NOT NULL)""")

    def _terminal(self, record: dict, reason: str | None = None) -> None:
        action = record["action"]
        responses = record["responses"]
        outcomes = [item["http_outcome"] for item in responses]
        outcome = (
            "failed"
            if "failed" in outcomes
            else "success"
            if outcomes and all(item == "success" for item in outcomes)
            else "unknown"
        )
        if reason is not None or len(responses) != record["expected_responses"]:
            outcome = "failed" if "failed" in outcomes else "unknown"
            reason = reason or "CALLBACK_RESPONSE_SET_INCOMPLETE"
        value = {
            "prepared_action_id": action.id,
            "request_id": action.request_id,
            "callback_id": action.callback_id,
            "job_id": action.job_id,
            "monitor_id": action.monitor_id,
            "native_submission": "response_observed" if responses else record["submission"],
            "http_outcome": outcome,
            "responses": responses,
            "callback_terminal": True,
            "reason_code": reason,
            "external_request_cancelled": False,
        }
        record["pending_terminal"] = value
        self._flush(record)

    def _flush(self, record: dict) -> bool:
        action = record["action"]
        value = record["pending_terminal"]
        if value is None or record["terminal_persisted"]:
            return record["terminal_persisted"]
        try:
            written = self.store.record_observation(
                action.id,
                callback_id=action.callback_id,
                job_id=action.job_id,
                monitor_id=action.monitor_id,
                result=value,
            )
            if not written and self.store.get(action.id).state != "observed":
                record["write_error"] = True
                return False
            with self.store.database.transaction() as db:
                db.execute(
                    "UPDATE external_callback_submissions SET phase='terminal' WHERE action_id=? "
                    "AND request_id=?",
                    (action.id, action.request_id),
                )
            record["terminal_persisted"], record["write_error"] = True, False
            return True
        except (sqlite3.Error, StateConflict, ValueError):
            record["write_error"] = True
            return False

    def flush_observation(self, action_id: str) -> bool:
        """One bounded persistence attempt. Never re-submit native/HTTP work."""
        record = self._retained[action_id]
        with record["lock"]:
            return self._flush(record)

    def submit(self, request: dict, port) -> dict:
        if threading.current_thread() is not threading.main_thread():
            raise RuntimeError("MD_NATIVE_MAIN_THREAD_REQUIRED")
        if self.store.database.path != port.coordinator.database.path:
            raise StateConflict("CALLBACK_DATABASE_MISMATCH")
        validate_request(
            request, port.secret, instance=port.paths.instance, now=self.store.database.clock()
        )
        action = self.store.get(request["prepared_action_id"])
        payload = action.payload
        actual, document = self.live_context()
        if (
            actual != port.paths.instance
            or document != request["document_id"]
            or action.request_id != request["request_id"]
            or action.state != "submitting"
            or any(
                payload[key] != request[key]
                for key in (
                    "instance",
                    "session_id",
                    "document_id",
                    "transaction_id",
                    "operation",
                    "plan_sha256",
                    "config_sha256",
                    "contract_sha256",
                )
            )
        ):
            raise StateConflict("CALLBACK_PREPARED_SCOPE_MISMATCH")
        binding = self.bindings.get(request["operation"]["capability_id"])
        if (
            not binding
            or "external" not in binding.get("effects", ())
            or binding["contract_sha256"] != request["contract_sha256"]
            or any(
                binding.get(key) != request["operation"][key]
                for key in ("kind", "module", "function", "workflow")
            )
        ):
            raise StateConflict("CALLBACK_BINDING_UNRESOLVED")
        mode = binding.get("callback_mode")
        if mode not in {"single", "multi"}:
            raise StateConflict("CALLBACK_LIFECYCLE_UNRESOLVED")
        if mode == "multi" and (self.response_count is None or self.response_identity is None):
            raise StateConflict("MULTI_CALLBACK_CORRELATION_ADAPTER_REQUIRED")
        expected_count = 1 if mode == "single" else self.response_count(payload)
        if type(expected_count) is not int or not 1 <= expected_count <= self.max_responses:
            raise StateConflict("CALLBACK_EXPECTED_COUNT_INVALID")
        with self._lock:
            if action.id in self._retained or len(self._retained) >= self.max_actions:
                raise StateConflict("CALLBACK_ALREADY_RETAINED_OR_CAPACITY_EXCEEDED")
            with self.store.database.transaction() as db:
                try:
                    db.execute(
                        "INSERT INTO external_callback_submissions VALUES(?,?,?,'preparing')",
                        (action.id, action.request_id, digest(request)),
                    )
                except sqlite3.IntegrityError:
                    raise StateConflict("NATIVE_EXTERNAL_REPLAY_FORBIDDEN") from None
            record = {
                "action": action,
                "lock": threading.RLock(),
                "responses": [],
                "submission": "not_submitted",
                "pending_terminal": None,
                "terminal_persisted": False,
                "write_error": False,
                "native_returned": False,
                "native_request": None,
                "callbacks": None,
                "expected_responses": expected_count,
                "response_ids": set(),
            }
            self._retained[action.id] = record

        def on_response(response):
            with record["lock"]:
                if record["pending_terminal"] is not None:
                    return  # Duplicate/late callback is confined to this old action.
                try:
                    if len(record["responses"]) >= self.max_responses:
                        raise ValueError("CALLBACK_RESPONSE_LIMIT")
                    typed = _safe_response(self.serialize_response(response))
                    if mode == "multi":
                        response_id = self.response_identity(typed)
                        if (
                            type(response_id) is not str
                            or not response_id
                            or response_id in record["response_ids"]
                        ):
                            raise ValueError("CALLBACK_RESPONSE_ID_DUPLICATE_OR_INVALID")
                        record["response_ids"].add(response_id)
                    status = self.evaluate_http(typed)
                    if status not in {"success", "failed", "unknown"}:
                        raise ValueError("HTTP_OUTCOME_INVALID")
                    item = {"http_outcome": status, "response": typed}
                    if len(canonical_bytes([*record["responses"], item])) > 1024 * 1024:
                        raise ValueError("CALLBACK_RESPONSE_LIMIT")
                    record["responses"].append(item)
                    if mode == "single":
                        self._terminal(record)
                except Exception:
                    self._terminal(record, "CALLBACK_SERIALIZATION_OR_OBSERVATION_FAILED")

        def on_finished():
            with record["lock"]:
                if record["pending_terminal"] is None:
                    self._terminal(record)

        record["callbacks"] = (on_response, on_finished)
        started, accepted, error = False, None, None
        try:
            secrets = {
                reference["handle"]: resolve_secret_handle(
                    reference["handle"],
                    expires_at=reference["expires_at"],
                    resolver=self.secret_resolver,
                    clock=self.store.database.clock,
                )
                for reference in payload["secret_handles"]
            }
            # Decoder receives private execution data; only opaque references exist in state.
            record["native_request"] = self.decode_request(payload, secrets)
            secrets.clear()
            fresh_instance, fresh_document = self.live_context()
            if fresh_instance != port.paths.instance or fresh_document != request["document_id"]:
                raise StateConflict("CALLBACK_CONTEXT_CHANGED_BEFORE_NATIVE")
            if any(
                reference["expires_at"] <= self.store.database.clock()
                for reference in payload["secret_handles"]
            ):
                raise StateConflict("SECRET_EXPIRED_BEFORE_NATIVE")
            port.mark_native_started(request["request_id"])
            started = True
            with self.store.database.transaction() as db:
                db.execute(
                    "UPDATE external_callback_submissions SET phase='calling' WHERE action_id=?",
                    (action.id,),
                )
            native_result = self.native_submit(record["native_request"], on_response, on_finished)
            accepted = self.evaluate_submission(native_result)
            if accepted is not None and type(accepted) is not bool:
                raise ValueError("NATIVE_SUBMISSION_OUTCOME_INVALID")
        except Exception as exc:
            error = exc
            # mark_native_started may have committed before its marker IO failed.
            # Preserve that durable uncertainty rather than contradicting the DB.
            if not started:
                started = bool(
                    port.coordinator.get_request(request["request_id"])["native_started"]
                )
        with record["lock"]:
            record["native_returned"] = True
            if accepted is None and error is None and record["responses"]:
                accepted = True  # Actual callback proves delivery, not remote HTTP success.
            record["submission"] = (
                "accepted"
                if accepted is True
                else "failed"
                if accepted is False
                else "unknown"
                if started
                else "not_submitted"
            )
            if not started and error is not None and record["pending_terminal"] is None:
                self._terminal(record, "NATIVE_EXTERNAL_NOT_SUBMITTED")
            summary = {
                "prepared_action_id": action.id,
                "callback_id": action.callback_id,
                "job_id": action.job_id,
                "monitor_id": action.monitor_id,
                "native_submission": record["submission"],
                "http_outcome": "not_observed",
                "observation_cancelled": self.store.get(action.id).observation_cancelled,
                "external_request_cancelled": False,
            }
            if record["pending_terminal"] is not None:
                summary["http_outcome"] = record["pending_terminal"]["http_outcome"]
            result = evaluate_result(
                request_id=request["request_id"],
                rule="BooleanSuccess",
                value=accepted,
                effects=frozenset(binding["effects"]),
                required_postconditions=("native_submission_accepted",),
                observations={"native_submission_accepted": accepted},
                native_started=started,
                exception=error,
                evidence_origin="md_native" if started else "host_observation",
            ).to_dict()
            result["result"] = NativeCodec().encode(summary)
        return port.write_result(request["request_id"], result)

    def retire(self, action_id: str, *, native_callbacks_released: bool) -> None:
        """Explicit host lifetime boundary.

        A terminal receipt alone does not free native callbacks.
        """
        with self._lock:
            record = self._retained[action_id]
            with record["lock"]:
                if (
                    native_callbacks_released is not True
                    or not record["native_returned"]
                    or not record["terminal_persisted"]
                ):
                    raise StateConflict("NATIVE_CALLBACK_LIFETIME_UNCONFIRMED")
                del self._retained[action_id]
