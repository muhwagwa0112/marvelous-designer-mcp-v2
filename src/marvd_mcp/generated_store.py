"""Broker-local generated batches, immutable actions, and cumulative reservations.

This store never infers a successful native or host effect. Its signed source
receipts retain pointers to the real producer journals for installed verifiers.
"""

from __future__ import annotations

import base64
import re
import uuid
from contextlib import closing
from dataclasses import asdict, is_dataclass
from datetime import datetime
from pathlib import Path

from .generated_candidates import (
    AbandonmentEvidence,
    Action,
    ActionKind,
    BatchPlan,
    CandidateEvidence,
    CandidatePlan,
    EvidenceRejected,
    FinalEvidence,
    RetirementEvidence,
    WorkerEvidence,
)
from .security import sign_mapping, verify_mapping
from .shared.codec import canonical_bytes, digest, loads
from .shared.protocol import strict_uuid

_EVIDENCE = {
    cls.__name__: cls
    for cls in (
        WorkerEvidence,
        CandidateEvidence,
        RetirementEvidence,
        AbandonmentEvidence,
        FinalEvidence,
    )
}
_KINDS = {
    ActionKind.ACQUIRE: WorkerEvidence,
    ActionKind.GENERATE: CandidateEvidence,
    ActionKind.RETIRE: RetirementEvidence,
    ActionKind.ABANDON: AbandonmentEvidence,
    ActionKind.FINALIZE: FinalEvidence,
}


def _require(value, reason):
    if not value:
        raise EvidenceRejected(reason)


def _encode(value):
    if is_dataclass(value):
        return _encode(asdict(value))
    if isinstance(value, bytes):
        return {"bytes_base64": base64.b64encode(value).decode("ascii")}
    if isinstance(value, (list, tuple)):
        return [_encode(item) for item in value]
    if isinstance(value, dict):
        return {key: _encode(item) for key, item in value.items()}
    return value


def _decode(value):
    if type(value) is dict:
        if set(value) == {"bytes_base64"}:
            return base64.b64decode(value["bytes_base64"], validate=True)
        return {key: _decode(item) for key, item in value.items()}
    if type(value) is list:
        return [_decode(item) for item in value]
    return value


def batch_record(plan):
    return _encode(plan)


def _batch(value):
    value = _decode(value)
    value["candidates"] = tuple(CandidatePlan(**item) for item in value["candidates"])
    value["requested_formats"] = tuple(value["requested_formats"])
    return BatchPlan(**value)


def _evidence(value):
    return _EVIDENCE[value["type"]](**_decode(value["value"]))


def _deadline(plan):
    parsed = datetime.fromisoformat(plan.deadline_utc.replace("Z", "+00:00"))
    _require(parsed.tzinfo is not None, "GENERATED_DEADLINE_TIMEZONE_REQUIRED")
    return parsed.timestamp()


class GeneratedCandidateStore:
    def __init__(self, jobs, *, approval_root=None):
        from .broker.store import JobStore

        _require(type(jobs) is JobStore, "GENERATED_BROKER_STORE_REQUIRED")
        self.jobs = jobs
        self.approval_root = Path(approval_root or jobs.root).resolve()
        self.secret = (self.approval_root / "secret.bin").read_bytes()
        _require(len(self.secret) >= 32, "GENERATED_APPROVAL_SECRET_INVALID")
        with closing(jobs.connect()) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS generated_batches(
                  run_id TEXT PRIMARY KEY, record_json BLOB NOT NULL, record_sha256 TEXT NOT NULL,
                  reserved INTEGER NOT NULL DEFAULT 0, state TEXT NOT NULL DEFAULT 'approved',
                  result_json BLOB);
                CREATE TABLE IF NOT EXISTS generated_actions(
                  action_id TEXT PRIMARY KEY, run_id TEXT NOT NULL, action_key TEXT NOT NULL,
                  kind TEXT NOT NULL, intent_id TEXT NOT NULL UNIQUE, arguments_json BLOB NOT NULL,
                  reservation INTEGER NOT NULL, state TEXT NOT NULL, error_type TEXT,
                  evidence_json BLOB, source_json BLOB, child_job_id TEXT UNIQUE,
                  UNIQUE(run_id,action_key));
                CREATE TABLE IF NOT EXISTS generated_candidates(
                  run_id TEXT NOT NULL, candidate_id TEXT NOT NULL, result_json BLOB NOT NULL,
                  PRIMARY KEY(run_id,candidate_id));
            """)

    def register_approved(self, plan, manifest, approval_receipt):
        """Retain an exact existing confirmation receipt, never issue authority."""
        _require(type(plan) is BatchPlan, "GENERATED_BATCH_PLAN_REQUIRED")
        strict_uuid(plan.run_id)
        from .garment_quality import validate_profile

        validate_profile(loads(plan.quality_profile_json))
        _require(
            plan.selection_policy == "first_full_delivery_pass_v1"
            and plan.candidates
            and len({c.candidate_id for c in plan.candidates}) == len(plan.candidates),
            "GENERATED_BATCH_CANDIDATES_INVALID",
        )
        for candidate in plan.candidates:
            _require(
                type(candidate.candidate_id) is str
                and candidate.candidate_id
                and re.fullmatch(r"[0-9a-f]{64}", candidate.spec_sha256),
                "GENERATED_CANDIDATE_INVALID",
            )
        _require(
            all(
                type(n) is int and n >= 0
                for n in (
                    plan.total_native_limit,
                    plan.worker_acquire_native_limit,
                    plan.worker_retire_native_limit,
                    plan.final_native_limit,
                    *(c.native_limit for c in plan.candidates),
                )
            )
            and plan.total_native_limit > 0,
            "GENERATED_BATCH_BUDGET_INVALID",
        )
        _require(
            type(plan.require_consumer) is bool
            and len(set(plan.requested_formats)) == len(plan.requested_formats)
            and all(type(v) is str and v and v != "zprj" for v in plan.requested_formats),
            "GENERATED_OUTPUT_PROFILE_INVALID",
        )
        record = {
            "contract": "generated_candidate_batch_v1",
            "batch": batch_record(plan),
            "manifest": manifest,
            "approval_receipt": approval_receipt,
            "broker_root": str(self.jobs.root.resolve()),
            "approval_root": str(self.approval_root),
        }
        record["signature"] = sign_mapping(record, self.secret)
        self._validate_record(record, require_live=True)
        payload = canonical_bytes(record)
        with closing(self.jobs.connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                prior = db.execute(
                    "SELECT record_sha256 FROM generated_batches WHERE run_id=?", (plan.run_id,)
                ).fetchone()
                if prior:
                    _require(
                        prior["record_sha256"] == digest(record),
                        "GENERATED_BATCH_IDENTITY_CONFLICT",
                    )
                else:
                    db.execute(
                        'INSERT INTO generated_batches(run_id,record_json,record_sha256) '
                        'VALUES(?,?,?)',
                        (plan.run_id, payload, digest(record)),
                    )
                db.execute("COMMIT")
            except BaseException:
                db.execute("ROLLBACK")
                raise
        return plan.run_id

    def _validate_record(self, record, *, require_live=False):
        _require(
            record.get("contract") == "generated_candidate_batch_v1"
            and record.get("broker_root") == str(self.jobs.root.resolve())
            and record.get("approval_root") == str(self.approval_root)
            and verify_mapping(record, self.secret),
            "GENERATED_BATCH_SIGNATURE_INVALID",
        )
        plan = _batch(record["batch"])
        manifest, receipt = record["manifest"], record["approval_receipt"]
        expected = batch_record(plan)
        expected.pop("approved_manifest_sha256")
        _require(
            type(manifest) is dict
            and manifest.get("batch") == expected
            and digest(manifest) == plan.approved_manifest_sha256,
            "GENERATED_APPROVED_MANIFEST_CHANGED",
        )
        _require(
            verify_mapping(receipt, self.secret)
            and receipt.get("policy_id") == "local_authoring_v1"
            and receipt.get("capability_id") == "workflow.generated_candidates"
            and receipt.get("risk") == "destructive"
            and receipt.get("approval_basis") == "consumed_exact_confirmation"
            and receipt.get("intent_id") == plan.run_id
            and receipt.get("plan_sha256") == digest(manifest),
            "GENERATED_BATCH_APPROVAL_REJECTED",
        )
        scope = receipt.get("scope")
        from .security import authoring_confirmation_scope

        _require(
            type(scope) is dict
            and receipt.get("confirmation_scope") == authoring_confirmation_scope(scope)
            and manifest.get("original_scope") == scope,
            "GENERATED_BATCH_ORIGINAL_SCOPE_CHANGED",
        )
        _require(_deadline(plan) <= receipt["expires_at"], "GENERATED_DEADLINE_EXCEEDS_APPROVAL")
        if require_live:
            _require(
                min(_deadline(plan), receipt["expires_at"]) > self.jobs.clock(),
                "GENERATED_BATCH_DEADLINE_EXPIRED",
            )
        return plan

    def _record(self, run_id):
        with closing(self.jobs.connect()) as db:
            row = db.execute("SELECT * FROM generated_batches WHERE run_id=?", (run_id,)).fetchone()
        _require(row is not None, "GENERATED_APPROVED_BATCH_REQUIRED")
        value = loads(bytes(row["record_json"]))
        _require(digest(value) == row["record_sha256"], "GENERATED_BATCH_CONTENT_CHANGED")
        self._validate_record(value)
        return value

    def load_approved_batch(self, run_id):
        return self._validate_record(self._record(run_id))

    def approval_manifest(self, run_id):
        return self._record(run_id)["manifest"]

    def approval_receipt(self, run_id):
        return self._record(run_id)["approval_receipt"]

    @staticmethod
    def action_identity(run_id, key):
        return str(uuid.uuid5(uuid.UUID(strict_uuid(run_id)), "generated-action/" + key))

    @staticmethod
    def _action(row, *, is_new=False):
        return Action(
            row["action_id"],
            row["run_id"],
            row["action_key"],
            ActionKind(row["kind"]),
            row["intent_id"],
            bytes(row["arguments_json"]),
            row["reservation"],
            is_new,
        )

    def action(self, action_id):
        with closing(self.jobs.connect()) as db:
            row = db.execute(
                "SELECT * FROM generated_actions WHERE action_id=?", (action_id,)
            ).fetchone()
        _require(row is not None, "GENERATED_RESERVED_ACTION_REQUIRED")
        self.load_approved_batch(row["run_id"])
        return self._action(row)

    def retained_abandonment(self, plan, candidate_id):
        """Read the original disposition, without reserving or issuing authority.

        A finalizer disposition also retains the signed, previously verified
        generation report for comparison replay only. The caller must separately
        authenticate the disposition before using either return value.
        """
        _require(self.load_approved_batch(plan.run_id) == plan, "GENERATED_BATCH_PLAN_CHANGED")
        candidate = next(
            (item for item in plan.candidates if item.candidate_id == candidate_id), None
        )
        _require(candidate is not None, "GENERATED_CANDIDATE_UNKNOWN")
        prefix = "candidate/" + candidate_id
        stages = {
            prefix + "/abandon": (prefix + "/execute", ActionKind.GENERATE, candidate.native_limit),
            prefix + "/final/abandon": (
                prefix + "/final/verify",
                ActionKind.FINALIZE,
                plan.final_native_limit,
            ),
        }
        with closing(self.jobs.connect()) as db:
            rows = db.execute(
                "SELECT * FROM generated_actions WHERE run_id=? AND action_key IN (?,?)",
                (plan.run_id, *stages),
            ).fetchall()
        _require(len(rows) <= 1, "GENERATED_CANDIDATE_ABANDONMENT_CONFLICT")
        if not rows:
            return None
        row = rows[0]
        _require(
            row["kind"] == ActionKind.ABANDON.value, "GENERATED_RETAINED_ABANDONMENT_KIND_CHANGED"
        )
        action = self._action(row)
        args = loads(action.arguments_json)
        execution_key, execution_kind, execution_limit = stages[action.key]
        execution_id = self.action_identity(plan.run_id, execution_key)
        _require(
            action.action_id == action.intent_id == self.action_identity(plan.run_id, action.key)
            and action.native_reservation == 0
            and type(args) is dict
            and set(args)
            == {
                "worker_id",
                "worker_scope_sha256",
                "unresolved_action_id",
                "permit_receipt_ref",
                "lifecycle_policy_sha256",
            }
            and args["unresolved_action_id"] == execution_id,
            "GENERATED_RETAINED_ABANDONMENT_IDENTITY_CHANGED",
        )
        execution = self.action(execution_id)
        execution_args = loads(execution.arguments_json)
        _require(
            execution.run_id == plan.run_id
            and execution.key == execution_key
            and execution.kind is execution_kind
            and execution.intent_id == execution_id
            and execution.native_reservation == execution_limit
            and type(execution_args) is dict
            and execution_args.get("candidate_id") == candidate_id
            and execution_args.get("worker_id") == args["worker_id"]
            and execution_args.get("worker_scope_sha256") == args["worker_scope_sha256"]
            and execution_args.get("output_profile_sha256") == plan.output_profile_sha256,
            "GENERATED_RETAINED_ABANDONMENT_EXECUTION_CHANGED",
        )
        measurement = None
        if execution_kind is ActionKind.FINALIZE:
            generation = self.action(self.action_identity(plan.run_id, prefix + "/execute"))
            generation_args = loads(generation.arguments_json)
            measurement = self.source_evidence(generation.action_id)
            _require(
                generation.run_id == plan.run_id
                and generation.key == prefix + "/execute"
                and generation.kind is ActionKind.GENERATE
                and generation.intent_id == generation.action_id
                and generation.native_reservation == candidate.native_limit
                and type(generation_args) is dict
                and generation_args.get("candidate_id") == candidate_id
                and generation_args.get("spec_sha256") == candidate.spec_sha256
                and type(measurement) is CandidateEvidence
                and measurement == self.verified_result(generation.action_id)
                and measurement.candidate_id == candidate_id
                and measurement.spec_sha256 == candidate.spec_sha256
                and measurement.worker_id == generation_args.get("worker_id")
                and measurement.project_sha256 == execution_args.get("project_sha256")
                and measurement.project_manifest_ref == execution_args.get("project_manifest_ref"),
                "GENERATED_RETAINED_COMPARISON_SOURCE_CHANGED",
            )
        return action, measurement

    def reserve(self, plan, key, kind, arguments, native_reservation):
        _require(
            type(key) is str
            and key
            and isinstance(kind, ActionKind)
            and type(native_reservation) is int
            and native_reservation >= 0,
            "GENERATED_ACTION_INVALID",
        )
        _require(self.load_approved_batch(plan.run_id) == plan, "GENERATED_BATCH_PLAN_CHANGED")
        payload = canonical_bytes(arguments)
        identifier = self.action_identity(plan.run_id, key)
        with closing(self.jobs.connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                row = db.execute(
                    "SELECT * FROM generated_actions WHERE run_id=? AND action_key=?",
                    (plan.run_id, key),
                ).fetchone()
                is_new = row is None
                if row:
                    _require(
                        row["kind"] == kind.value
                        and bytes(row["arguments_json"]) == payload
                        and row["reservation"] == native_reservation,
                        "GENERATED_ACTION_IDENTITY_CONFLICT",
                    )
                else:
                    self._validate_record(self._record(plan.run_id), require_live=True)
                    required = native_reservation
                    if kind is ActionKind.ACQUIRE and arguments.get("purpose") == "generate":
                        candidate = next(
                            (
                                item
                                for item in plan.candidates
                                if item.candidate_id == arguments.get("candidate_id")
                            ),
                            None,
                        )
                        _require(
                            candidate is not None
                            and key == "candidate/" + candidate.candidate_id + "/acquire"
                            and native_reservation == plan.worker_acquire_native_limit,
                            "GENERATED_CANDIDATE_ACQUIRE_BINDING_INVALID",
                        )
                        # Hold room for a complete delivery attempt before starting
                        # a candidate; only this action's calls are reserved now.
                        required += (
                            candidate.native_limit
                            + 2 * plan.worker_retire_native_limit
                            + plan.worker_acquire_native_limit
                            + plan.final_native_limit
                        )
                    changed = db.execute(
                        'UPDATE generated_batches SET reserved=reserved+? WHERE run_id=? AND'
                        " state='approved' AND reserved+?<=?",
                        (native_reservation, plan.run_id, required, plan.total_native_limit),
                    ).rowcount
                    _require(changed == 1, "GENERATED_CUMULATIVE_BUDGET_EXHAUSTED")
                    db.execute(
                        'INSERT INTO '
                        'generated_actions(action_id,run_id,action_key,kind,intent_id,arguments_json,reservation,state)'
                        " VALUES(?,?,?,?,?,?,?,'reserved')",
                        (
                            identifier,
                            plan.run_id,
                            key,
                            kind.value,
                            identifier,
                            payload,
                            native_reservation,
                        ),
                    )
                    row = db.execute(
                        "SELECT * FROM generated_actions WHERE action_id=?", (identifier,)
                    ).fetchone()
                db.execute("COMMIT")
            except BaseException:
                db.execute("ROLLBACK")
                raise
        return self._action(row, is_new=is_new)

    def verified_result(self, action_id):
        with closing(self.jobs.connect()) as db:
            row = db.execute(
                'SELECT evidence_json FROM generated_actions WHERE action_id=? AND '
                "state='verified'",
                (action_id,),
            ).fetchone()
        return _evidence(loads(bytes(row["evidence_json"]))) if row else None

    def _same_action(self, action):
        _require(
            self.action(action.action_id) == Action(**{**asdict(action), "is_new": False}),
            "GENERATED_RESERVED_ACTION_CHANGED",
        )

    def record_verified(self, action, evidence):
        self._same_action(action)
        _require(type(evidence) is _KINDS[action.kind], "GENERATED_ACTION_EVIDENCE_KIND_CHANGED")
        _require(
            self.source_receipt(action.action_id) is not None,
            "GENERATED_AUTHENTICATED_SOURCE_RECEIPT_REQUIRED",
        )
        payload = canonical_bytes({"type": type(evidence).__name__, "value": _encode(evidence)})
        with closing(self.jobs.connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                row = db.execute(
                    "SELECT evidence_json FROM generated_actions WHERE action_id=?",
                    (action.action_id,),
                ).fetchone()
                _require(
                    row["evidence_json"] is None or bytes(row["evidence_json"]) == payload,
                    "GENERATED_VERIFIED_RESULT_CONFLICT",
                )
                db.execute(
                    "UPDATE generated_actions SET state='verified',evidence_json=? WHERE "
                    'action_id=?',
                    (payload, action.action_id),
                )
                db.execute("COMMIT")
            except BaseException:
                db.execute("ROLLBACK")
                raise

    def record_unknown(self, action, error_type):
        self._same_action(action)
        with closing(self.jobs.connect()) as db:
            db.execute(
                "UPDATE generated_actions SET state='unknown',error_type=? WHERE action_id=?"
                " AND state!='verified'",
                (error_type, action.action_id),
            )

    def seal_source_receipt(self, action, evidence, source):
        self._same_action(action)
        _require(
            type(evidence) is _KINDS[action.kind] and type(source) is dict and source,
            "GENERATED_PRODUCER_SOURCE_REQUIRED",
        )
        value = {
            "contract": "generated_action_source_v1",
            "action_id": action.action_id,
            "run_id": action.run_id,
            "kind": action.kind.value,
            "arguments_sha256": digest(loads(action.arguments_json)),
            "evidence": {"type": type(evidence).__name__, "value": _encode(evidence)},
            "source": source,
        }
        value["signature"] = sign_mapping(value, self.secret)
        payload = canonical_bytes(value)
        with closing(self.jobs.connect()) as db:
            changed = db.execute(
                'UPDATE generated_actions SET source_json=? WHERE action_id=? AND '
                'source_json IS NULL',
                (payload, action.action_id),
            ).rowcount
            if not changed:
                row = db.execute(
                    "SELECT source_json FROM generated_actions WHERE action_id=?",
                    (action.action_id,),
                ).fetchone()
                _require(bytes(row["source_json"]) == payload, "GENERATED_PRODUCER_SOURCE_CONFLICT")
        return value

    def source_receipt(self, action_id):
        action = self.action(action_id)
        with closing(self.jobs.connect()) as db:
            row = db.execute(
                "SELECT source_json FROM generated_actions WHERE action_id=?", (action_id,)
            ).fetchone()
        if row["source_json"] is None:
            return None
        value = loads(bytes(row["source_json"]))
        _require(
            verify_mapping(value, self.secret)
            and value.get("action_id") == action_id
            and value.get("run_id") == action.run_id
            and value.get("kind") == action.kind.value
            and value.get("arguments_sha256") == digest(loads(action.arguments_json)),
            "GENERATED_SOURCE_SIGNATURE_INVALID",
        )
        return value

    def source_evidence(self, action_id):
        receipt = self.source_receipt(action_id)
        return _evidence(receipt["evidence"]) if receipt else None

    def _remember(self, plan, candidate_id, value):
        _require(self.load_approved_batch(plan.run_id) == plan, "GENERATED_BATCH_PLAN_CHANGED")
        payload = canonical_bytes(value)
        with closing(self.jobs.connect()) as db:
            row = db.execute(
                "SELECT result_json FROM generated_candidates WHERE run_id=? AND candidate_id=?",
                (plan.run_id, candidate_id),
            ).fetchone()
            if row:
                _require(
                    bytes(row["result_json"]) == payload, "GENERATED_CANDIDATE_RESULT_CONFLICT"
                )
            else:
                db.execute(
                    "INSERT INTO generated_candidates VALUES(?,?,?)",
                    (plan.run_id, candidate_id, payload),
                )

    def remember_candidate(self, plan, value, comparison):
        self._remember(
            plan, value.candidate_id, {"candidate": _encode(value), "comparison": comparison}
        )

    def exclude_abandoned_candidate(self, plan, candidate_id, value):
        # A known candidate can later be excluded by an unknown verifier. Keep
        # both records; exclusion does not rewrite its native terminal outcome.
        self._remember(
            plan,
            candidate_id + "/excluded/" + value.unresolved_action_id,
            {"excluded": _encode(value)},
        )

    def complete(self, plan, final, retired):
        payload = canonical_bytes({"final": _encode(final), "retired": _encode(retired)})
        with closing(self.jobs.connect()) as db:
            row = db.execute(
                "SELECT result_json FROM generated_batches WHERE run_id=?", (plan.run_id,)
            ).fetchone()
            _require(
                row is not None
                and (row["result_json"] is None or bytes(row["result_json"]) == payload),
                "GENERATED_BATCH_RESULT_CONFLICT",
            )
            db.execute(
                "UPDATE generated_batches SET state='completed',result_json=? WHERE run_id=?",
                (payload, plan.run_id),
            )

    def require_acquired_worker(self, action, binding):
        args = loads(action.arguments_json)
        acquired_id = self.action_identity(
            action.run_id, "candidate/" + args["candidate_id"] + "/acquire"
        )
        acquired_action = self.action(acquired_id)
        acquired = self.verified_result(acquired_id)
        receipt = self.source_receipt(acquired_id)
        _require(
            acquired_action.kind is ActionKind.ACQUIRE
            and loads(acquired_action.arguments_json).get("purpose") == "generate"
            and type(acquired) is WorkerEvidence
            and acquired.worker_id == args["worker_id"]
            and acquired.scope_sha256 == args["worker_scope_sha256"]
            and Path(acquired.output_root).resolve()
            in [Path(root).resolve() for root in binding["output_roots"]]
            and Path(binding["project_root"])
            .resolve()
            .is_relative_to(Path(acquired.output_root).resolve())
            and receipt is not None
            and canonical_bytes(receipt["source"].get("generated_scope"))
            == canonical_bytes(binding),
            "GENERATED_ACQUIRED_WORKER_RECEIPT_REQUIRED",
        )
        return acquired

    def submit_child(self, request, plan, record):
        """Bind the reserved generation and queue insertion in ONE transaction."""
        from .broker.store import _immutable_json

        binding = loads(plan.execution_scope_json)["observation"]
        action = self.action(binding["batch_action_id"])
        args = loads(action.arguments_json)
        approved = self.load_approved_batch(action.run_id)
        self.require_acquired_worker(action, binding)
        _require(
            action.kind is ActionKind.GENERATE
            and action.run_id == binding["run_id"]
            and request["intent_id"] == action.intent_id
            and args["candidate_id"] == binding["candidate_id"]
            and args["worker_id"] == binding["worker_id"]
            and args["worker_scope_sha256"] == binding["lifecycle_scope_sha256"]
            and args["spec_sha256"] == digest(plan.spec.model_dump(mode="json"))
            and plan.spec.budget.native_calls == action.native_reservation
            and any(
                c.candidate_id == args["candidate_id"] and c.spec_sha256 == args["spec_sha256"]
                for c in approved.candidates
            ),
            "GENERATED_CHILD_APPROVED_ACTION_CHANGED",
        )
        payload, computed = _immutable_json(request)
        with closing(self.jobs.connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                from .generated_worker_lifecycle import require_worker_not_fenced

                row = db.execute(
                    "SELECT * FROM generated_actions WHERE action_id=?", (action.action_id,)
                ).fetchone()
                previous = db.execute(
                    "SELECT * FROM native_garment_intents WHERE intent_id=?", (action.intent_id,)
                ).fetchone()
                if previous:
                    _require(
                        previous["payload_sha256"] == computed
                        and row["child_job_id"] == previous["job_id"],
                        "GENERATED_CHILD_IDENTITY_CONFLICT",
                    )
                    identifier = previous["job_id"]
                else:
                    self._validate_record(self._record(action.run_id), require_live=True)
                    require_worker_not_fenced(
                        self.jobs.root,
                        instance=binding["instance"],
                        worker_id=binding["worker_id"],
                        db=db,
                    )
                    _require(
                        row["state"] == "reserved" and row["child_job_id"] is None,
                        "GENERATED_CHILD_OBSERVE_ONLY",
                    )
                    identifier, now = str(uuid.uuid4()), self.jobs.clock()
                    db.execute(
                        'INSERT INTO jobs(id,kind,request_json,state,created_at,updated_at) '
                        "VALUES(?,? ,?,'queued',?,?)",
                        (identifier, "domain.garment", payload, now, now),
                    )
                    db.execute(
                        "INSERT INTO native_garment_intents VALUES(?,?,?)",
                        (action.intent_id, computed, identifier),
                    )
                    changed = db.execute(
                        "UPDATE generated_actions SET child_job_id=?,state='submitted' WHERE"
                        " action_id=? AND state='reserved' AND child_job_id IS NULL",
                        (identifier, action.action_id),
                    ).rowcount
                    _require(changed == 1, "GENERATED_CHILD_CAS_CONFLICT")
                    self.jobs._event(
                        db,
                        identifier,
                        "submitted",
                        {
                            "kind": "domain.garment",
                            "intent_id": action.intent_id,
                            "payload_sha256": computed,
                            "generated_action_id": action.action_id,
                        },
                    )
                db.execute("COMMIT")
            except BaseException:
                db.execute("ROLLBACK")
                raise
        return dict(
            self.jobs.status(identifier), intent_id=action.intent_id, payload_sha256=computed
        )

    def submit_finalizer(self, action, request):
        """Bind one reserved FINALIZE action and its real broker child atomically."""
        from .broker.store import _immutable_json
        from .generated_worker_lifecycle import require_worker_not_fenced

        self._same_action(action)
        fields = {
            "run_id",
            "finalize_action_id",
            "profile_id",
            "deployment",
            "runtime_root",
            "native_contract_request_id",
            "generated_output_plan",
            "generated_output_plan_sha256",
        }
        _require(
            action.kind is ActionKind.FINALIZE
            and type(request) is dict
            and set(request) == fields
            and all(type(value) is str and value for value in request.values())
            and request["run_id"] == action.run_id
            and request["finalize_action_id"] == action.action_id == action.intent_id,
            "GENERATED_FINALIZER_REQUEST_INVALID",
        )
        output_plan = loads(request["generated_output_plan"])
        _require(
            type(output_plan) is dict
            and canonical_bytes(output_plan).decode("utf-8") == request["generated_output_plan"]
            and digest(output_plan) == request["generated_output_plan_sha256"]
            and output_plan.get("contract") == "generated_final_output_plan_v1"
            and output_plan.get("finalize_action_id") == action.action_id,
            "GENERATED_FINALIZER_OUTPUT_PLAN_CHANGED",
        )
        args = loads(action.arguments_json)
        approved = self.load_approved_batch(action.run_id)
        _require(
            output_plan.get("status") in {"ready", "source_unavailable"}
            and output_plan.get("selected_project_sha256") == args.get("project_sha256")
            and output_plan.get("worker_scope_sha256") == args.get("worker_scope_sha256")
            and output_plan.get("output_profile_sha256")
            == args.get("output_profile_sha256")
            == approved.output_profile_sha256
            and output_plan.get("quality_profile_sha256")
            == digest(loads(approved.quality_profile_json))
            and output_plan.get("requested_formats") == list(approved.requested_formats)
            and output_plan.get("require_consumer") is approved.require_consumer
            and output_plan.get("consumer_id") == approved.consumer_id,
            "GENERATED_FINALIZER_OUTPUT_REQUIREMENTS_CHANGED",
        )
        prefix, separator, phase = action.key.rpartition("/")
        _require(separator and phase == "verify", "GENERATED_FINALIZER_ACTION_KEY_INVALID")
        acquired_id = self.action_identity(action.run_id, prefix + "/acquire")
        acquired_action = self.action(acquired_id)
        worker, source = self.verified_result(acquired_id), self.source_receipt(acquired_id)
        _require(
            acquired_action.kind is ActionKind.ACQUIRE
            and loads(acquired_action.arguments_json).get("purpose") == "verify_selected"
            and type(worker) is WorkerEvidence
            and worker.worker_id == args.get("worker_id")
            and worker.scope_sha256 == args.get("worker_scope_sha256")
            and source is not None
            and self.source_evidence(acquired_id) == worker,
            "GENERATED_FINALIZER_ACQUISITION_SOURCE_REQUIRED",
        )
        native = source["source"].get("native_runtime")
        scope = source["source"].get("generated_scope")
        _require(
            type(native) is dict
            and type(scope) is dict
            and scope.get("worker_id") == worker.worker_id
            and scope.get("run_id") == action.run_id
            and scope.get("lifecycle_scope_sha256") == worker.scope_sha256
            and all(
                native.get(key) == request[key]
                for key in ("deployment", "runtime_root", "native_contract_request_id")
            ),
            "GENERATED_FINALIZER_RUNTIME_SOURCE_CHANGED",
        )
        payload, computed = _immutable_json(request)
        with closing(self.jobs.connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                row = db.execute(
                    "SELECT * FROM generated_actions WHERE action_id=?", (action.action_id,)
                ).fetchone()
                if row["child_job_id"]:
                    child = db.execute(
                        "SELECT kind,request_json FROM jobs WHERE id=?", (row["child_job_id"],)
                    ).fetchone()
                    _require(
                        child is not None
                        and child["kind"] == "domain.garment.generated_finalize"
                        and canonical_bytes(loads(child["request_json"]))
                        == canonical_bytes(request),
                        "GENERATED_FINALIZER_CHILD_IDENTITY_CONFLICT",
                    )
                    identifier = row["child_job_id"]
                else:
                    self._validate_record(self._record(action.run_id), require_live=True)
                    require_worker_not_fenced(
                        self.jobs.root,
                        instance=scope["instance"],
                        worker_id=worker.worker_id,
                        db=db,
                    )
                    _require(row["state"] == "reserved", "GENERATED_FINALIZER_CHILD_OBSERVE_ONLY")
                    identifier, now = str(uuid.uuid4()), self.jobs.clock()
                    db.execute(
                        'INSERT INTO jobs(id,kind,request_json,state,created_at,updated_at) '
                        "VALUES(?,? ,?,'queued',?,?)",
                        (identifier, "domain.garment.generated_finalize", payload, now, now),
                    )
                    changed = db.execute(
                        "UPDATE generated_actions SET child_job_id=?,state='submitted' WHERE"
                        " action_id=? AND state='reserved' AND child_job_id IS NULL",
                        (identifier, action.action_id),
                    ).rowcount
                    _require(changed == 1, "GENERATED_FINALIZER_CHILD_CAS_CONFLICT")
                    self.jobs._event(
                        db,
                        identifier,
                        "submitted",
                        {
                            "kind": "domain.garment.generated_finalize",
                            "intent_id": action.intent_id,
                            "payload_sha256": computed,
                            "generated_action_id": action.action_id,
                        },
                    )
                db.execute("COMMIT")
            except BaseException:
                db.execute("ROLLBACK")
                raise
        return dict(
            self.jobs.status(identifier), intent_id=action.intent_id, payload_sha256=computed
        )

    def child_job(self, action_id):
        self.action(action_id)
        with closing(self.jobs.connect()) as db:
            row = db.execute(
                "SELECT child_job_id FROM generated_actions WHERE action_id=?", (action_id,)
            ).fetchone()
        return self.jobs.status(row["child_job_id"]) if row["child_job_id"] else None
