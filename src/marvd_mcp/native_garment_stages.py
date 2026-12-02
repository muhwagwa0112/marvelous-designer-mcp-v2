"""Durable stage identity over actual parent-session signed native requests.

The request hook runs after budget reservation and before transport publication.
It captures nested session reads too; no session method or SDK import is patched.
An unfinished stage is observation-only, even if a late receipt becomes available.
"""

from contextlib import nullcontext
from contextvars import ContextVar

from .shared.codec import canonical_bytes, digest, loads

_ACTIVE = ContextVar("native_garment_stage", default=None)


def _json_value(value):
    if type(value) in (tuple, list):
        return [_json_value(child) for child in value]
    if type(value) is dict:
        return {key: _json_value(child) for key, child in value.items()}
    return value


class NativeGarmentStageStopped(RuntimeError):
    def __init__(self, reason, *, result=None, stage=None, native_outcome_known_none=False):
        super().__init__(reason)
        self.reason_code, self.result, self.stage = reason, result, stage
        self.native_outcome_unknown = reason == "NATIVE_GARMENT_STAGE_OBSERVE_ONLY"
        self.native_outcome_known_none = native_outcome_known_none


def bind_stage_request(session, request):
    """Source-owned NativeSession hook; inactive sessions retain their behavior."""
    active = _ACTIVE.get()
    if active is not None:
        owner, stage_id = active
        if type(owner) is not NativeGarmentStages or owner.session is not session:
            raise ValueError("NATIVE_GARMENT_STAGE_SESSION_CHANGED")
        owner._bind_request(stage_id, request)
    return request


def record_stage_unpublished(session, request, *, _transaction):
    """Share the exact budget refusal transaction, before any transport call."""
    active = _ACTIVE.get()
    if active is not None:
        owner, stage_id = active
        if type(owner) is not NativeGarmentStages or owner.session is not session:
            raise ValueError("NATIVE_GARMENT_STAGE_SESSION_CHANGED")
        owner._record_unpublished(stage_id, request, _transaction=_transaction)


def _settled(result):
    return (
        type(result) is dict
        and result.get("transport_state") == "responded"
        and result.get("api_outcome") in {"success", "failed", "not_called"}
        and result.get("effect_state") in {"none", "applied", "partial"}
    )


class NativeGarmentStages:
    def __init__(self, session, *, job_id, plan_sha256, record, cancel):
        from .native_runtime import NativeJobBudget, NativeSession
        from .shared.protocol import sha256, strict_uuid

        if type(session) is not NativeSession or type(record) is not dict or not callable(cancel):
            raise ValueError("NATIVE_GARMENT_STAGE_REAL_PARENT_REQUIRED")
        strict_uuid(job_id)
        sha256(plan_sha256)
        self.session, self.job_id, self.plan_sha256 = session, job_id, plan_sha256
        self.record, self.cancel, self.database = record, cancel, session.bridge.database
        active = session.current_native_budget
        if type(active) is not NativeJobBudget or active.job_id != job_id:
            raise ValueError("NATIVE_GARMENT_STAGE_PARENT_BUDGET_REQUIRED")
        self.budget = active
        self._scope = {
            "instance": session.instance.to_dict(),
            "config_sha256": session.bridge.config_sha256,
            "plan_sha256": plan_sha256,
        }
        with self.database.transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS native_garment_stage_owners(
                job_id TEXT PRIMARY KEY, scope_json BLOB NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS native_garment_stages(
                job_id TEXT NOT NULL, stage_id TEXT NOT NULL, call_json BLOB NOT NULL,
                document_json BLOB NOT NULL, state TEXT NOT NULL, result_json BLOB,
                error_json BLOB, PRIMARY KEY(job_id,stage_id))""")
            db.execute("""CREATE TABLE IF NOT EXISTS native_garment_stage_requests(
                request_id TEXT PRIMARY KEY, job_id TEXT NOT NULL, stage_id TEXT NOT NULL,
                ordinal INTEGER NOT NULL, request_json BLOB NOT NULL, receipt_json BLOB,
                UNIQUE(job_id,stage_id,ordinal))""")
            row = db.execute(
                "SELECT scope_json FROM native_garment_stage_owners WHERE job_id=?", (job_id,)
            ).fetchone()
            if row is None:
                db.execute(
                    "INSERT INTO native_garment_stage_owners VALUES(?,?)",
                    (job_id, canonical_bytes(self._scope)),
                )
            elif bytes(row[0]) != canonical_bytes(self._scope):
                raise ValueError("NATIVE_GARMENT_STAGE_PARENT_CHANGED")

    def _require_parent(self):
        if (
            self.session.current_native_budget is not self.budget
            or (self.session.bridge.job_context or {}).get("job_id") != self.job_id
            or self._scope
            != {
                "instance": self.session.instance.to_dict(),
                "config_sha256": self.session.bridge.config_sha256,
                "plan_sha256": self.plan_sha256,
            }
        ):
            raise ValueError("NATIVE_GARMENT_STAGE_PARENT_CHANGED")

    def _row(self, stage_id):
        with self.database.connection() as db:
            return db.execute(
                "SELECT * FROM native_garment_stages WHERE job_id=? AND stage_id=?",
                (self.job_id, stage_id),
            ).fetchone()

    def _requests(self, stage_id):
        with self.database.connection() as db:
            return db.execute(
                """SELECT * FROM native_garment_stage_requests
                WHERE job_id=? AND stage_id=? ORDER BY ordinal""",
                (self.job_id, stage_id),
            ).fetchall()

    def _same_operation(self, actual, expected):
        from .shared.call_binding import normalize_call

        expected = normalize_call(expected, self.session.binding(expected))
        actual = loads(canonical_bytes(actual))
        actual["kwargs"].pop("__marvd_guard_v3", None)
        return canonical_bytes(actual) == canonical_bytes(expected)

    def _unpublished(self, request, *, _transaction=None):
        from .shared.codec import verify
        from .shared.protocol import validate_request

        with (
            nullcontext(_transaction) if _transaction is not None else self.database.connection()
        ) as db:
            row = db.execute(
                "SELECT * FROM native_parent_budget_unpublished WHERE request_id=?",
                (request["request_id"],),
            ).fetchone()
        if row is None:
            return None
        validate_request(request, self.session.bridge.secret, instance=self.session.instance)
        refusal = loads(bytes(row["refusal_json"]))
        if (
            row["job_id"] != self.job_id
            or bytes(row["request_json"]) != canonical_bytes(request)
            or not verify(refusal, self.session.bridge.secret)
            or refusal.get("contract") != "native_unpublished_request_v1"
            or refusal.get("job_id") != self.job_id
            or refusal.get("request_id") != request["request_id"]
            or refusal.get("request_sha256") != digest(request)
            or refusal.get("publication_state") != "not_attempted"
            or refusal.get("native_started") is not False
            or refusal.get("effect_state") != "none"
            or refusal.get("source") != "NativeSession._budget_before_request.stage_binding"
        ):
            raise ValueError("NATIVE_GARMENT_STAGE_UNPUBLISHED_PROOF_CHANGED")
        return refusal

    def _record_unpublished(self, stage_id, request, *, _transaction):
        self._require_parent()
        if self._unpublished(request, _transaction=_transaction) is None:
            raise ValueError("NATIVE_GARMENT_STAGE_UNPUBLISHED_PROOF_REQUIRED")
        with nullcontext(_transaction) as db:
            row = db.execute(
                "SELECT state FROM native_garment_stages WHERE job_id=? AND stage_id=?",
                (self.job_id, stage_id),
            ).fetchone()
            if row is None or row["state"] != "prepared":
                raise ValueError("NATIVE_GARMENT_STAGE_SETTLEMENT_CHANGED")
            prior = db.execute(
                "SELECT request_json FROM native_garment_stage_requests WHERE request_id=?",
                (request["request_id"],),
            ).fetchone()
            if prior is not None:
                if bytes(prior[0]) != canonical_bytes(request):
                    raise ValueError("NATIVE_GARMENT_STAGE_REQUEST_CHANGED")
                return
            ordinal = db.execute(
                """SELECT COUNT(*) FROM native_garment_stage_requests
                WHERE job_id=? AND stage_id=?""",
                (self.job_id, stage_id),
            ).fetchone()[0]
            db.execute(
                "INSERT INTO native_garment_stage_requests VALUES(?,?,?,?,?,NULL)",
                (request["request_id"], self.job_id, stage_id, ordinal, canonical_bytes(request)),
            )

    def _known_none(self, stage_id, operation, receipts):
        """No primary entry; all nested entries are authenticated no-effect reads."""
        refused = False
        for row in self._requests(stage_id):
            request = loads(bytes(row["request_json"]))
            if self._unpublished(request) is not None:
                refused = True
                continue
            pair = receipts.get(row["request_id"])
            if pair is None or self._same_operation(request["operation"], operation):
                return False
            result = pair[1]["operation_result"]
            if (
                self.session.binding(request["operation"]).get("effects") != ["scene_read"]
                or not _settled(result)
                or result.get("effect_state") != "none"
            ):
                return False
        return refused

    def _bind_request(self, stage_id, request):
        from .shared.native_budget_reservation import validate_parent_budget_reservation
        from .shared.protocol import validate_request

        self._require_parent()
        validate_request(request, self.session.bridge.secret, instance=self.session.instance)
        if (
            request["config_sha256"] != self._scope["config_sha256"]
            or request.get("native_call_budget", {}).get("parent_job_id") != self.job_id
        ):
            raise ValueError("NATIVE_GARMENT_STAGE_REQUEST_SCOPE_CHANGED")
        validate_parent_budget_reservation(self.database.path, request)
        if self.cancel():
            raise NativeGarmentStageStopped("NATIVE_GARMENT_CANCELLED_AT_BOUNDARY")
        with self.database.transaction() as db:
            row = db.execute(
                "SELECT * FROM native_garment_stages WHERE job_id=? AND stage_id=?",
                (self.job_id, stage_id),
            ).fetchone()
            document = loads(bytes(row["document_json"])) if row is not None else None
            if (
                row is None
                or row["state"] != "prepared"
                or request["document_id"] != document["document_id"]
            ):
                raise ValueError("NATIVE_GARMENT_STAGE_REQUEST_DOCUMENT_CHANGED")
            approved = loads(bytes(row["call_json"]))["operation"]
            actual = request["operation"]
            # These are the exact nested NativeSession.call preflight reads.
            # Other operations require their own immutable stage, especially writes.
            if not self._same_operation(actual, approved) and (
                actual
                not in [
                    self.session.operation('scene_info'),
                    self.session.operation('runtime_manifest'),
                ]
                or self.session.binding(actual).get('effects') != ['scene_read']
            ):
                raise ValueError("NATIVE_GARMENT_STAGE_UNAPPROVED_NESTED_OPERATION")
            if request["contract_sha256"] != self.session.binding(actual)["contract_sha256"]:
                raise ValueError("NATIVE_GARMENT_STAGE_REQUEST_CONTRACT_CHANGED")
            ordinal = db.execute(
                """SELECT COUNT(*) FROM native_garment_stage_requests
                WHERE job_id=? AND stage_id=?""",
                (self.job_id, stage_id),
            ).fetchone()[0]
            db.execute(
                "INSERT INTO native_garment_stage_requests VALUES(?,?,?,?,?,NULL)",
                (request["request_id"], self.job_id, stage_id, ordinal, canonical_bytes(request)),
            )

    def _authenticate(self, stage_id):
        from .ipc_v3 import DispatcherClientV3
        from .ipc_v4 import DispatcherClientV4

        client = self.session._native_budget_observer()
        if type(client) not in (DispatcherClientV3, DispatcherClientV4):
            raise ValueError("NATIVE_GARMENT_STAGE_REAL_OBSERVER_REQUIRED")
        complete, receipts = True, {}
        for row in self._requests(stage_id):
            request = loads(bytes(row["request_json"]))
            if self._unpublished(request) is not None:
                continue
            receipt = client.authenticated_receipt(row["request_id"], expected_request=request)
            if receipt is None:
                complete = False
                continue
            encoded = canonical_bytes(receipt)
            if row["receipt_json"] is not None and bytes(row["receipt_json"]) != encoded:
                raise ValueError("NATIVE_GARMENT_STAGE_RECEIPT_CHANGED")
            with self.database.transaction() as db:
                db.execute(
                    """UPDATE native_garment_stage_requests SET receipt_json=?
                    WHERE request_id=? AND (receipt_json IS NULL OR receipt_json=?)""",
                    (encoded, row["request_id"], encoded),
                )
            result = receipt["operation_result"]
            complete = complete and _settled(result)
            receipts[row["request_id"]] = (request, receipt)
        return complete, receipts

    def _primary_result(self, result, operation, receipts):
        """Authenticate native payload/axes, retaining transport projection metadata."""
        if type(result) is not dict or result.get("request_id") not in receipts:
            return False
        request, receipt = receipts[result["request_id"]]
        if not self._same_operation(request["operation"], operation):
            raise ValueError("NATIVE_GARMENT_STAGE_PRIMARY_CHANGED")
        native = receipt["operation_result"]
        for field in (
            "request_id",
            "transport_state",
            "api_outcome",
            "postcondition_state",
            "effect_state",
            "native_started",
            "evidence_origin",
            "result",
            "artifacts",
            "native_call_budget",
        ):
            if canonical_bytes(result.get(field)) != canonical_bytes(native.get(field)):
                raise ValueError("NATIVE_GARMENT_STAGE_RESULT_NOT_AUTHENTICATED")
        return True

    def _finish(self, stage_id, operation, result, error=None):
        complete, receipts = self._authenticate(stage_id)
        primary = self._primary_result(result, operation, receipts) if result is not None else False
        state = (
            "settled"
            if complete and primary and _settled(result)
            else ("failed" if complete and error is not None else "unknown")
        )
        known_none = (
            complete and error is not None and self._known_none(stage_id, operation, receipts)
        )
        if error is not None:
            error = {**error, "native_outcome_known_none": known_none}
        with self.database.transaction() as db:
            updated = db.execute(
                """UPDATE native_garment_stages SET state=?,result_json=?,error_json=?
                WHERE job_id=? AND stage_id=? AND state='prepared'""",
                (
                    state,
                    canonical_bytes(result) if result is not None else None,
                    canonical_bytes(error) if error is not None else None,
                    self.job_id,
                    stage_id,
                ),
            )
            if updated.rowcount != 1:
                raise ValueError("NATIVE_GARMENT_STAGE_SETTLEMENT_CHANGED")
        self.record["native_stages"] = self.snapshot()
        return state, known_none

    def call(self, key, operation, **options):
        from .native_runtime import NativeJobBudget

        self._require_parent()
        if _ACTIVE.get() is not None:
            raise ValueError("NATIVE_GARMENT_STAGE_NESTING_FORBIDDEN")
        call = loads(
            canonical_bytes(_json_value({"key": key, "operation": operation, "options": options}))
        )
        operation, options = call["operation"], call["options"]
        stage_id = digest(call["key"])
        existing = self._row(stage_id)
        if existing is not None:
            if bytes(existing["call_json"]) != canonical_bytes(call):
                raise ValueError("NATIVE_GARMENT_STAGE_OPERATION_CHANGED")
            complete, receipts = self._authenticate(stage_id)
            result = (
                loads(bytes(existing["result_json"]))
                if existing["result_json"] is not None
                else None
            )
            if (
                existing["state"] == "settled"
                and complete
                and self._primary_result(result, operation, receipts)
                and _settled(result)
            ):
                return result
            raise NativeGarmentStageStopped(
                "NATIVE_GARMENT_STAGE_SETTLED_FAILURE"
                if existing["state"] == "failed"
                else "NATIVE_GARMENT_STAGE_OBSERVE_ONLY",
                result=result,
                stage=self.snapshot(),
                native_outcome_known_none=(
                    existing["state"] == "failed"
                    and complete
                    and self._known_none(stage_id, operation, receipts)
                ),
            )
        if self.cancel():
            raise NativeGarmentStageStopped(
                "NATIVE_GARMENT_CANCELLED_AT_BOUNDARY", native_outcome_known_none=True
            )
        NativeJobBudget.require_active(self.session, job_id=self.job_id, limit=self.budget.limit)
        document = {
            "document_id": self.session.document_id,
            "document_generation": self.session.document_generation,
        }
        with self.database.transaction() as db:
            db.execute(
                "INSERT INTO native_garment_stages VALUES(?,?,?,?,'prepared',NULL,NULL)",
                (self.job_id, stage_id, canonical_bytes(call), canonical_bytes(document)),
            )
        token = _ACTIVE.set((self, stage_id))
        try:
            try:
                result = self.session.call(operation, **options)
            except BaseException as error:
                _, known_none = self._finish(
                    stage_id,
                    operation,
                    None,
                    {
                        "type": type(error).__name__,
                        "message": str(error),
                        "reason_code": str(getattr(error, "reason_code", str(error))),
                    },
                )
                if known_none:
                    raise NativeGarmentStageStopped(
                        str(getattr(error, "reason_code", str(error))),
                        stage=self.snapshot(),
                        native_outcome_known_none=True,
                    ) from error
                raise
            state, _ = self._finish(stage_id, operation, result)
            if state != "settled":
                raise NativeGarmentStageStopped(
                    "NATIVE_GARMENT_STAGE_OBSERVE_ONLY", result=result, stage=self.snapshot()
                )
            return result
        finally:
            _ACTIVE.reset(token)

    def snapshot(self):
        """Runtime diagnostic projection, including every immutable request locator."""
        with self.database.connection() as db:
            stages = db.execute(
                "SELECT * FROM native_garment_stages WHERE job_id=? ORDER BY rowid", (self.job_id,)
            ).fetchall()
        return [
            {
                "stage_id": row["stage_id"],
                "key": loads(bytes(row["call_json"]))["key"],
                "state": row["state"],
                "requests": [
                    {
                        "request_id": request["request_id"],
                        "ordinal": request["ordinal"],
                        "request_sha256": digest(loads(bytes(request["request_json"]))),
                        "receipt_sha256": digest(loads(bytes(request["receipt_json"])))
                        if request["receipt_json"] is not None
                        else None,
                        "publication_state": "rejected_before_publication"
                        if self._unpublished(loads(bytes(request["request_json"]))) is not None
                        else None,
                    }
                    for request in self._requests(row["stage_id"])
                ],
            }
            for row in stages
        ]
