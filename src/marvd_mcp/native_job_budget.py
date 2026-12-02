"""Durable accepted-parent native budget; only authenticated SDK receipts settle it.

Reservation and settlement are short SQLite transactions. No transaction encloses
transport or native work. An uncertain reservation is never submitted again.
"""

import math
import time
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

from .shared.codec import canonical_bytes, digest, loads
from .shared.native_call_budget import CONTRACT, validate_report
from .shared.protocol import signed, strict_uuid


def _wall_time():
    return time.time()


def _monotonic():
    return time.monotonic()


def _deadline_iso(value):
    # The signed wire format has microsecond precision. Round toward the
    # past when the nearest representable time exceeds the parent deadline.
    instant = datetime.fromtimestamp(value, UTC)
    if instant.timestamp() > value:
        instant -= timedelta(microseconds=1)
    return instant.isoformat()


def _seconds(value):
    if value is None:
        return None
    if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
        raise ValueError("NATIVE_JOB_TIME_BUDGET_SECONDS_INVALID")
    return float(value)


class NativeJobBudgetUncertain(ValueError):
    native_outcome_unknown = True
    reason_code = "NATIVE_JOB_BUDGET_OUTCOME_UNCERTAIN"

    def __init__(self):
        super().__init__(self.reason_code)


def _tables(database):
    with database.transaction() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS native_parent_budgets(
            job_id TEXT PRIMARY KEY, instance_json BLOB NOT NULL, parent_limit INTEGER NOT NULL,
            used_count INTEGER NOT NULL, sequence INTEGER NOT NULL, previous_receipt_sha256 TEXT,
            pending_json BLOB, state TEXT NOT NULL, config_sha256 TEXT NOT NULL,
            advertisement_sha256 TEXT NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS native_parent_budget_escapes(
            job_id TEXT PRIMARY KEY, instance_json BLOB NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS native_parent_budget_receipts(
            request_id TEXT PRIMARY KEY, job_id TEXT NOT NULL, receipt_json BLOB NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS native_parent_budget_contracts(
            job_id TEXT PRIMARY KEY, request_id TEXT NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS native_parent_budget_deadlines(
            job_id TEXT PRIMARY KEY, seconds REAL, started_at REAL NOT NULL, expires_at REAL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS native_parent_budget_unpublished(
            request_id TEXT PRIMARY KEY, job_id TEXT NOT NULL, request_json BLOB NOT NULL,
            refusal_json BLOB NOT NULL)""")


def _ledger_database(session, seconds=None):
    from .native_runtime import V4_DATABASE_BUSY_TIMEOUT_SECONDS
    from .state.db import StateDatabase

    # The kernel can still be committing the last receipt while the broker
    # reads the parent ledger. Only metadata waits; transport remains fail-fast.
    source = session.bridge.database
    wait = V4_DATABASE_BUSY_TIMEOUT_SECONDS
    if seconds is not None:
        wait = min(wait, seconds)
    if source.busy_timeout == wait:
        return source
    return StateDatabase(source.path, clock=source.clock, busy_timeout=wait)


def record_unbudgeted_dispatch(session):
    """Remember accepted job publication attempts so a later phase cannot reset scope."""
    job_id = (getattr(session.bridge, "job_context", None) or {}).get("job_id")
    if job_id is None:
        return
    strict_uuid(job_id)
    database = _ledger_database(session)
    _tables(database)
    with database.transaction() as db:
        if db.execute("SELECT 1 FROM native_parent_budgets WHERE job_id=?", (job_id,)).fetchone():
            raise ValueError("NATIVE_JOB_BUDGET_REQUIRED")
        db.execute(
            "INSERT OR IGNORE INTO native_parent_budget_escapes VALUES(?,?)",
            (job_id, canonical_bytes(session.instance.to_dict())),
        )


class NativeJobBudget:
    """Created only by NativeSession.native_job_budget before accepted native work."""

    def __init__(self, session, job_id, limit, *, seconds=None):
        strict_uuid(job_id)
        if type(limit) is not int or limit < 0:
            raise ValueError("NATIVE_JOB_BUDGET_LIMIT_INVALID")
        self.session, self._job_id, self._limit = session, job_id, limit
        self._seconds = _seconds(seconds)
        self._scope()
        advertisement = getattr(session, "_native_budget_advertisement", None)
        if (
            type(advertisement) is not dict
            or advertisement.get("contract") != CONTRACT
            or advertisement.get("scope_contract") != "native_session_parent_v1"
            or advertisement.get("manifest_sha256") != digest(session._runtime_snapshot)
            or advertisement.get("instance") != session.instance.to_dict()
        ):
            raise ValueError("NATIVE_JOB_BUDGET_CONTRACT_UNAVAILABLE")
        self._advertisement = self._advertisement_key(advertisement, session._runtime_snapshot)
        self._database = _ledger_database(session, self._seconds)
        _tables(self._database)
        with self._database.transaction() as db:
            if db.execute(
                "SELECT 1 FROM native_parent_budget_escapes WHERE job_id=?", (job_id,)
            ).fetchone():
                raise ValueError("NATIVE_JOB_BUDGET_STARTED_LATE")
            existing = db.execute(
                "SELECT * FROM native_parent_budgets WHERE job_id=?", (job_id,)
            ).fetchone()
            if existing is None:
                db.execute(
                    """INSERT INTO native_parent_budgets VALUES(?,?,?,0,0,NULL,NULL,'ready',?,?)""",
                    (
                        job_id,
                        canonical_bytes(session.instance.to_dict()),
                        limit,
                        session.bridge.config_sha256,
                        self._advertisement,
                    ),
                )
                db.execute(
                    "INSERT INTO native_parent_budget_contracts VALUES(?,?)",
                    (job_id, advertisement["request_id"]),
                )
            else:
                self._validate_row(existing)
            deadline = db.execute(
                "SELECT * FROM native_parent_budget_deadlines WHERE job_id=?", (job_id,)
            ).fetchone()
            if deadline is None:
                if existing is not None and self.seconds is not None:
                    raise ValueError("NATIVE_JOB_TIME_BUDGET_STARTED_LATE")
                started = _wall_time()
                expires = started + self.seconds if self.seconds is not None else None
                db.execute(
                    "INSERT INTO native_parent_budget_deadlines VALUES(?,?,?,?)",
                    (job_id, self.seconds, started, expires),
                )
                self._started_at, self._expires_at = started, expires
            else:
                self._validate_deadline(deadline)
                self._started_at, self._expires_at = deadline["started_at"], deadline["expires_at"]
        self._deadline_anchor = (
            _monotonic() + max(0.0, self._expires_at - _wall_time())
            if self._expires_at is not None
            else None
        )

    @property
    def job_id(self):
        return self._job_id

    @property
    def limit(self):
        return self._limit

    @property
    def seconds(self):
        return self._seconds

    def _validate_deadline(self, row):
        if (
            row["seconds"] != self.seconds
            or type(row["started_at"]) not in (int, float)
            or not math.isfinite(row["started_at"])
            or (self.seconds is None and row["expires_at"] is not None)
            or (
                self.seconds is not None
                and (
                    type(row["expires_at"]) not in (int, float)
                    or not math.isfinite(row["expires_at"])
                    or row["expires_at"] != row["started_at"] + self.seconds
                )
            )
        ):
            raise ValueError("NATIVE_JOB_TIME_BUDGET_IMMUTABLE_SCOPE_CHANGED")
        if hasattr(self, "_started_at") and (row["started_at"], row["expires_at"]) != (
            self._started_at,
            self._expires_at,
        ):
            raise ValueError("NATIVE_JOB_TIME_BUDGET_IMMUTABLE_SCOPE_CHANGED")

    def _remaining_time(self):
        if self._expires_at is None:
            return None
        return max(0.0, min(self._expires_at - _wall_time(), self._deadline_anchor - _monotonic()))

    @property
    def remaining_seconds(self):
        # A deadline never conceals a pending/uncertain dispatch.
        self._ready()
        with self._database.connection() as db:
            row = db.execute(
                "SELECT * FROM native_parent_budget_deadlines WHERE job_id=?", (self.job_id,)
            ).fetchone()
        if row is None:
            raise ValueError("NATIVE_JOB_TIME_BUDGET_LEDGER_MISSING")
        self._validate_deadline(row)
        return self._remaining_time()

    @property
    def deadline_monotonic(self):
        _ = self.remaining_seconds
        return self._deadline_anchor

    def require_time(self):
        remaining = self.remaining_seconds
        if remaining is not None and remaining <= 0:
            raise ValueError("NATIVE_JOB_TIME_BUDGET_EXHAUSTED")
        return remaining

    def clamp_timeout(self, timeout):
        from .shared.protocol import positive_seconds

        timeout = positive_seconds(timeout)
        remaining = self.require_time()
        return min(timeout, remaining) if remaining is not None else timeout

    @staticmethod
    def _advertisement_key(value, runtime):
        from .contracts import runtime_fingerprint

        fingerprint = runtime_fingerprint(runtime)
        if fingerprint is None:
            raise ValueError("NATIVE_JOB_BUDGET_RUNTIME_IDENTITY_UNAVAILABLE")
        # Discovery receipts and scene values change on a legitimate resume.
        # Installed SDK/schema/accounting implementation identity must not.
        return digest(
            {
                "instance": value.get("instance"),
                "runtime_fingerprint": fingerprint,
                "accounting": {
                    key: runtime.get(key)
                    for key in (
                        "native_call_budget_contract",
                        "native_call_budget_scope_contract",
                        "native_call_budget_unsupported_routes",
                        "native_call_budget_bounded_postcondition_adapters",
                        "native_call_budget_unsupported_mutation_routes",
                        "native_call_budget_entry_scope",
                    )
                },
            }
        )

    def _scope(self):
        from .native_runtime import NativeSession

        if type(self.session) is not NativeSession:
            raise ValueError("NATIVE_JOB_BUDGET_REAL_SESSION_REQUIRED")
        if (getattr(self.session.bridge, "job_context", None) or {}).get("job_id") != self.job_id:
            raise ValueError("NATIVE_JOB_BUDGET_PARENT_SCOPE_CHANGED")

    def _validate_row(self, row):
        if (
            row["parent_limit"] != self.limit
            or canonical_bytes(loads(bytes(row["instance_json"])))
            != canonical_bytes(self.session.instance.to_dict())
            or row["config_sha256"] != self.session.bridge.config_sha256
            or row["advertisement_sha256"] != self._advertisement
        ):
            raise ValueError("NATIVE_JOB_BUDGET_IMMUTABLE_SCOPE_CHANGED")
        if not 0 <= row["used_count"] <= self.limit:
            raise ValueError("NATIVE_JOB_BUDGET_LEDGER_INVALID")
        return row

    def _row(self):
        self._scope()
        with self._database.connection() as db:
            row = db.execute(
                "SELECT * FROM native_parent_budgets WHERE job_id=?", (self.job_id,)
            ).fetchone()
        if row is None:
            raise ValueError("NATIVE_JOB_BUDGET_LEDGER_MISSING")
        return self._validate_row(row)

    @property
    def state(self):
        return self._row()["state"]

    def _ready(self):
        row = self._row()
        if row["state"] != "ready" or row["pending_json"] is not None:
            raise NativeJobBudgetUncertain()
        return row

    @property
    def used(self):
        return self._ready()["used_count"]

    @property
    def remaining(self):
        return self.limit - self.used

    @classmethod
    def require_active(cls, session, *, job_id, limit, remaining=None, seconds=None):
        from .native_runtime import NativeSession

        if type(session) is not NativeSession or type(session.current_native_budget) is not cls:
            raise ValueError("NATIVE_JOB_BUDGET_REQUIRED")
        budget = session.current_native_budget
        if (
            budget.session is not session
            or budget.job_id != job_id
            or type(limit) is not int
            or budget.limit != limit
        ):
            raise ValueError("NATIVE_JOB_BUDGET_IMMUTABLE_SCOPE_CHANGED")
        budget._scope()
        if (
            type(session._native_budget_advertisement) is not dict
            or budget._advertisement
            != budget._advertisement_key(
                session._native_budget_advertisement, session._runtime_snapshot
            )
            or session._native_budget_advertisement.get("manifest_sha256")
            != digest(session._runtime_snapshot)
        ):
            raise ValueError("NATIVE_JOB_BUDGET_CONTRACT_CHANGED")
        actual_remaining = budget.remaining
        if seconds is not None and _seconds(seconds) != budget.seconds:
            raise ValueError("NATIVE_JOB_TIME_BUDGET_IMMUTABLE_SCOPE_CHANGED")
        if remaining is not None and (type(remaining) is not int or remaining != actual_remaining):
            raise ValueError("NATIVE_JOB_BUDGET_REMAINING_CHANGED")
        return budget

    def bind_request(self, request):
        self.require_active(self.session, job_id=self.job_id, limit=self.limit)
        self.require_time()
        if "native_call_budget" in request:
            raise ValueError("NATIVE_JOB_BUDGET_CALLER_SCOPE_FORBIDDEN")
        with self._database.transaction() as db:
            row = self._validate_row(
                db.execute(
                    "SELECT * FROM native_parent_budgets WHERE job_id=?", (self.job_id,)
                ).fetchone()
            )
            if row["state"] != "ready" or row["pending_json"] is not None:
                raise NativeJobBudgetUncertain()
            remaining_time = self._remaining_time()
            if remaining_time is not None:
                if remaining_time <= 0:
                    raise ValueError("NATIVE_JOB_TIME_BUDGET_EXHAUSTED")
                from .shared.protocol import timestamp

                request = {
                    **request,
                    "deadline_at": _deadline_iso(
                        min(
                            timestamp(request["deadline_at"]),
                            self._expires_at,
                            _wall_time() + remaining_time,
                        )
                    ),
                }
            scope = {
                "contract": CONTRACT,
                "parent_job_id": self.job_id,
                "parent_limit": self.limit,
                "sequence": row["sequence"],
                "limit": self.limit - row["used_count"],
                "previous_receipt_sha256": row["previous_receipt_sha256"],
            }
            bound = signed({**request, "native_call_budget": scope}, self.session.bridge.secret)
            db.execute(
                "UPDATE native_parent_budgets SET pending_json=?,state='pending' WHERE job_id=?",
                (canonical_bytes(bound), self.job_id),
            )
        return bound

    @contextmanager
    def _stage_before_publication(self, request):
        """Only NativeSession's pre-transport stage-binding control flow uses this.

        This is not receipt reconciliation. The exception occurs before the
        transport is called, and any transport journal entry forbids release.
        """
        try:
            yield
        except BaseException as error:
            from .shared.protocol import validate_request

            validate_request(request, self.session.bridge.secret, instance=self.session.instance)
            reason = str(getattr(error, "reason_code", str(error)))[:2048]
            refusal = signed(
                {
                    "contract": "native_unpublished_request_v1",
                    "job_id": self.job_id,
                    "request_sha256": digest(request),
                    "request_id": request["request_id"],
                    "publication_state": "not_attempted",
                    "native_started": False,
                    "effect_state": "none",
                    "reason_code": reason,
                    "source": "NativeSession._budget_before_request.stage_binding",
                },
                self.session.bridge.secret,
            )
            with self._database.transaction() as db:
                row = self._validate_row(
                    db.execute(
                        "SELECT * FROM native_parent_budgets WHERE job_id=?", (self.job_id,)
                    ).fetchone()
                )
                if (
                    row["state"] != "pending"
                    or row["pending_json"] is None
                    or bytes(row["pending_json"]) != canonical_bytes(request)
                ):
                    raise NativeJobBudgetUncertain() from error
                if (
                    db.execute(
                        "SELECT 1 FROM requests WHERE id=?", (request["request_id"],)
                    ).fetchone()
                    or db.execute(
                        "SELECT 1 FROM commands_v4 WHERE request_id=?", (request["request_id"],)
                    ).fetchone()
                ):
                    raise NativeJobBudgetUncertain() from error
                db.execute(
                    "INSERT INTO native_parent_budget_unpublished VALUES(?,?,?,?)",
                    (
                        request["request_id"],
                        self.job_id,
                        canonical_bytes(request),
                        canonical_bytes(refusal),
                    ),
                )
                from .native_garment_stages import record_stage_unpublished

                record_stage_unpublished(self.session, request, _transaction=db)
                db.execute(
                    "UPDATE native_parent_budgets SET pending_json=NULL,state='ready' WHERE "
                    'job_id=?',
                    (self.job_id,),
                )
            raise

    def mark_unknown(self):
        with self._database.transaction() as db:
            db.execute(
                "UPDATE native_parent_budgets SET state='unknown' WHERE job_id=?", (self.job_id,)
            )

    def finish(self, request, client, result, *, observe_only=False):
        """Authenticate the actual transport journal, never caller result flags."""
        from .ipc_v3 import DispatcherClientV3
        from .ipc_v4 import DispatcherClientV4

        if type(client) not in (DispatcherClientV3, DispatcherClientV4):
            self.mark_unknown()
            raise NativeJobBudgetUncertain()
        receipt = client.authenticated_receipt(request["request_id"], expected_request=request)
        if receipt is None:
            if not observe_only and result.get("transport_state") == "not_submitted":
                # Synchronous transport refusal before publication is a known
                # zero-call event. Reconciliation alone cannot make this claim.
                with self._database.transaction() as db:
                    row = self._validate_row(
                        db.execute(
                            "SELECT * FROM native_parent_budgets WHERE job_id=?", (self.job_id,)
                        ).fetchone()
                    )
                    if canonical_bytes(loads(bytes(row["pending_json"]))) != canonical_bytes(
                        request
                    ):
                        raise NativeJobBudgetUncertain()
                    db.execute(
                        "UPDATE native_parent_budgets SET pending_json=NULL,state='ready' "
                        'WHERE job_id=?',
                        (self.job_id,),
                    )
                return
            self.mark_unknown()
            return
        operation = receipt["operation_result"]
        report = operation.get("native_call_budget")
        validate_report(report, limit=request["native_call_budget"]["limit"])
        receipt_sha = digest(receipt)
        freeze = (
            observe_only
            or operation["api_outcome"] == "unknown"
            or operation["effect_state"] == "unknown"
        )
        with self._database.transaction() as db:
            row = self._validate_row(
                db.execute(
                    "SELECT * FROM native_parent_budgets WHERE job_id=?", (self.job_id,)
                ).fetchone()
            )
            existing = db.execute(
                "SELECT receipt_json FROM native_parent_budget_receipts WHERE request_id=?",
                (request["request_id"],),
            ).fetchone()
            if existing is not None:
                if bytes(existing[0]) != canonical_bytes(receipt):
                    raise ValueError("NATIVE_JOB_BUDGET_RECEIPT_CHANGED")
                return
            if row["pending_json"] is None or canonical_bytes(
                loads(bytes(row["pending_json"]))
            ) != canonical_bytes(request):
                raise ValueError("NATIVE_JOB_BUDGET_PENDING_REQUEST_CHANGED")
            scope = request["native_call_budget"]
            if (
                scope["sequence"] != row["sequence"]
                or scope["limit"] != self.limit - row["used_count"]
                or scope["previous_receipt_sha256"] != row["previous_receipt_sha256"]
            ):
                raise ValueError("NATIVE_JOB_BUDGET_RECEIPT_CHAIN_CHANGED")
            db.execute(
                "INSERT INTO native_parent_budget_receipts VALUES(?,?,?)",
                (request["request_id"], self.job_id, canonical_bytes(receipt)),
            )
            db.execute(
                """UPDATE native_parent_budgets SET used_count=?,sequence=sequence+1,
                previous_receipt_sha256=?,pending_json=NULL,state=? WHERE job_id=?""",
                (
                    row["used_count"] + report["used"],
                    receipt_sha,
                    "unknown" if freeze else "ready",
                    self.job_id,
                ),
            )

    def reconcile(self):
        """Late signed settlement is observation only; it never reopens native entry."""
        row = self._row()
        if row["pending_json"] is not None:
            request = loads(bytes(row["pending_json"]))
            client = self.session._native_budget_observer()
            if self.session.bridge.profile_version == 4:
                result = client.observe(request["request_id"])
            else:
                result = client.reconcile_request(request["request_id"])
            self.finish(request, client, result, observe_only=True)
        row = self._row()
        return {
            "contract": CONTRACT,
            "parent_job_id": self.job_id,
            "limit": self.limit,
            "used_confirmed": row["used_count"],
            "remaining_confirmed": self.limit - row["used_count"],
            "state": row["state"],
            "pending_request_id": loads(bytes(row["pending_json"]))["request_id"]
            if row["pending_json"] is not None
            else None,
        }
