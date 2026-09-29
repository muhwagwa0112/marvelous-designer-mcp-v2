"""Separate ownership states for the resident broker (R2).

Four things that used to be conflated are recorded separately, because they fail differently:

``leadership``
    which broker instance holds the current epoch.
``native_execution``
    ``idle`` | ``executing`` | ``unknown`` for the guarded native slot, with job/step identity.
``document_trust``
    ``trusted`` | ``recovery_required`` | ``unknown`` for the MD document itself.
``workflow``
    which single job currently owns the workflow slot.

Everything is append-only or explicitly-versioned: taking leadership never erases an
``executing``/``unknown`` observation, ``document_trust`` only becomes ``trusted`` with evidence,
and every change writes an ``ownership_events`` row. Nothing here calls MD, and no row is deleted.
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from ..policy.fixture_refs import RESOLVED, manifest_digest, validate_fixture_ref
from ..policy.paths import is_within
from ..shared.codec import digest
from ..shared.fence import Fence
from .store import JobStore

NATIVE_STATES = ("idle", "executing", "unknown")
DOCUMENT_STATES = ("trusted", "recovery_required", "unknown")
POLICY_GRANT_FIELDS = frozenset(
    {
        "policy_id",
        "job_kind",
        "profile",
        "mutation",
        "fixture_ref",
        "fixture_manifest_sha256",
        "document_session_ref",
        "allowed_output_roots",
    }
)
# Only the recovery classifications that end with every request settled may promote trust.
TRUST_PROOF_KINDS = ("empty_orphan", "no_native_permit", "legacy_effect_unknown", "late_receipt")
TRUST_RESOLUTION_KINDS = frozenset(
    {"orphan_adopted", "no_native_permit", "legacy_effect_unknown", "late_receipt"}
)
NATIVE_ENTRY_EVIDENCE = ("execution_event_entered", "entered_marker")
_EVIDENCE_INVALIDATING_KINDS = (
    "native_begin",
    "native_unknown",
    "native_enter_v4",
    "document_untrusted",
)


def _session_identity(ref: Any) -> str:
    """Session identity of a grant or observation ref, so "id" and "id:0" are one session."""
    document_id, _, generation = str(ref).strip().partition(":")
    if not document_id:
        raise ValueError("POLICY_GRANT_SESSION_INVALID")
    try:
        observed_generation = int(generation or 0)
    except ValueError:
        raise ValueError("POLICY_GRANT_SESSION_INVALID") from None
    return f"{document_id.casefold()}:{observed_generation}"


def _check_grant_admission(
    grant: Mapping[str, Any],
    *,
    installation_policy: Mapping[str, Any],
    fixture_manifest: Mapping[str, Any] | None,
    fixture_source: Mapping[str, Any] | None,
    observed_session_ref: str | None,
) -> None:
    """Admission check of one grant against the state the broker observes now (M04 / 04.4).

    A grant is a claim about an owned fixture and a document session, so every value used here comes
    from the installed policy or from live observation, never from the request: the same policy id
    must still be installed, the job kind must still be allowlisted (an empty allowlist denies all),
    the recorded grant must name the currently registered fixture and its exact roots, the manifest
    on disk must still be the recorded one, and the document session must be the current one.
    """
    if not isinstance(installation_policy, Mapping):
        raise ValueError("POLICY_GRANT_POLICY_INVALID")
    policy_id = installation_policy.get("policy_id")
    if not isinstance(policy_id, str) or not policy_id:
        raise ValueError("POLICY_GRANT_POLICY_INVALID:policy_id")
    if grant["policy_id"] != policy_id:
        raise ValueError("POLICY_GRANT_POLICY_STALE")
    kinds = installation_policy.get("allowed_job_kinds")
    if (
        not isinstance(kinds, (list, tuple))
        or not kinds
        or any(not isinstance(kind, str) or not kind for kind in kinds)
    ):
        # Only a declared allowlist admits a job; an empty list is deny-all, not "all kinds".
        raise ValueError("POLICY_GRANT_JOB_KIND_NOT_ALLOWED")
    if grant["job_kind"] not in kinds:
        raise ValueError("POLICY_GRANT_JOB_KIND_NOT_ALLOWED")
    installed_roots = installation_policy.get("allowed_output_roots")
    if not isinstance(installed_roots, (list, tuple)) or any(
        not isinstance(root, str) or not root for root in installed_roots
    ):
        raise ValueError("POLICY_GRANT_POLICY_INVALID:allowed_output_roots")
    if not grant["mutation"]:
        return
    fixtures = installation_policy.get("fixtures") or {}
    entry = fixtures.get(grant["fixture_ref"]) if isinstance(fixtures, Mapping) else None
    if not isinstance(entry, Mapping):
        raise ValueError("POLICY_GRANT_FIXTURE_NOT_OWNED")
    staging_root = entry.get("staging_root")
    if not isinstance(staging_root, str) or not staging_root:
        raise ValueError("POLICY_GRANT_FIXTURE_NOT_OWNED:staging_root")
    if list(grant["allowed_output_roots"]) != [staging_root, *installed_roots]:
        raise ValueError("POLICY_GRANT_ROOTS_MISMATCH")
    if fixture_manifest is not None:
        manifest = dict(fixture_manifest)
        for key in ("work_order_id", "owner", "canonical_path", "sha256", "staging_root"):
            if manifest.get(key) != entry.get(key):
                raise ValueError("POLICY_GRANT_MANIFEST_MISMATCH:" + key)
        if manifest.get("owner") != "cdwo":
            raise ValueError("POLICY_GRANT_FIXTURE_NOT_OWNED")
        if not is_within(str(manifest.get("canonical_path")), staging_root):
            raise ValueError("POLICY_GRANT_SOURCE_ESCAPE")
        if manifest_digest(manifest) != str(grant["fixture_manifest_sha256"]):
            raise ValueError("POLICY_GRANT_MANIFEST_STALE")
    if fixture_source is not None and (
        not isinstance(fixture_source, Mapping) or fixture_source.get("status") != RESOLVED
    ):
        raise ValueError("POLICY_GRANT_SOURCE_NOT_VERIFIED")
    if observed_session_ref is not None and (
        _session_identity(grant["document_session_ref"]) != _session_identity(observed_session_ref)
    ):
        raise ValueError("POLICY_GRANT_SESSION_MISMATCH")


def validate_policy_grant(
    grant: Mapping[str, Any] | Any,
    *,
    mutation: bool | None = None,
    installation_policy: Mapping[str, Any] | None = None,
    fixture_manifest: Mapping[str, Any] | None = None,
    fixture_source: Mapping[str, Any] | None = None,
    observed_session_ref: str | None = None,
    require_context: bool = False,
) -> str:
    """Validate a broker-owned execution grant and return the hash a v4 fence must pin.

    The grant comes from the installation policy resolver (03.5); a request can neither add
    fields, widen output roots, nor declare a mutation without an owned fixture whose manifest
    digest was recorded. The same canonical hash is written into permits_v4.grant_hash, so a
    forged or stale grant can never enter native (CD-022, 04.C.2).

    Shape alone is not an admission: the caller supplies the installation policy, the manifest, the
    verified fixture source and the observed document session, and every value that is supplied is
    enforced (M04 / 04.4). require_context makes that complete context mandatory for a mutation, so
    an admission path can never silently fall back to the shape-only check.
    """
    if not isinstance(grant, Mapping) or set(grant) != POLICY_GRANT_FIELDS:
        raise ValueError("POLICY_GRANT_FIELDS_INVALID")
    if not isinstance(grant["policy_id"], str) or not grant["policy_id"]:
        raise ValueError("POLICY_GRANT_POLICY_REQUIRED")
    if not isinstance(grant["job_kind"], str) or not grant["job_kind"]:
        raise ValueError("POLICY_GRANT_JOB_KIND_REQUIRED")
    if not isinstance(grant["profile"], str) or not grant["profile"]:
        raise ValueError("POLICY_GRANT_PROFILE_REQUIRED")
    if type(grant["mutation"]) is not bool:
        raise ValueError("POLICY_GRANT_TYPE_INVALID:mutation")
    if mutation is not None and grant["mutation"] is not mutation:
        raise ValueError("POLICY_GRANT_SCOPE_MISMATCH")
    roots = grant["allowed_output_roots"]
    if not isinstance(roots, list) or any(not isinstance(root, str) or not root for root in roots):
        raise ValueError("POLICY_GRANT_ROOTS_INVALID")
    session_ref = grant["document_session_ref"]
    if session_ref is not None and (not isinstance(session_ref, str) or not session_ref):
        raise ValueError("POLICY_GRANT_SESSION_INVALID")
    if grant["mutation"]:
        if not isinstance(grant["fixture_ref"], str) or not grant["fixture_ref"]:
            raise ValueError("POLICY_GRANT_FIXTURE_REQUIRED")
        try:
            validate_fixture_ref(grant["fixture_ref"])
        except ValueError:
            raise ValueError("POLICY_GRANT_FIXTURE_REF_INVALID") from None
        if not re.fullmatch(r"[0-9a-f]{64}", str(grant["fixture_manifest_sha256"] or "")):
            raise ValueError("POLICY_GRANT_MANIFEST_REQUIRED")
        if not roots:
            raise ValueError("POLICY_GRANT_ROOTS_REQUIRED")
    elif grant["fixture_ref"] is not None or grant["fixture_manifest_sha256"] is not None:
        raise ValueError("POLICY_GRANT_READ_MUST_NOT_BIND_A_FIXTURE")
    if require_context and (
        installation_policy is None
        or (grant["mutation"] and (fixture_manifest is None or observed_session_ref is None))
    ):
        raise ValueError("POLICY_GRANT_ADMISSION_CONTEXT_REQUIRED")
    if installation_policy is not None:
        _check_grant_admission(
            grant,
            installation_policy=installation_policy,
            fixture_manifest=fixture_manifest,
            fixture_source=fixture_source,
            observed_session_ref=observed_session_ref,
        )
    return digest({name: grant[name] for name in sorted(POLICY_GRANT_FIELDS)})


@dataclass(frozen=True)
class VerifiedResolutionProof:
    """Typed proof for a trusted promotion; a nonempty dict is not evidence (CD-029)."""

    resolution_id: str
    classification: str
    settled_requests: tuple[str, ...] = ()
    native_started_requests: tuple[str, ...] = ()
    guard_abandoned: bool = False

    def __post_init__(self) -> None:
        if str(uuid.UUID(self.resolution_id)) != self.resolution_id:
            raise ValueError("TRUST_PROOF_RESOLUTION_INVALID")
        if self.classification not in TRUST_PROOF_KINDS:
            raise ValueError("TRUST_PROOF_KIND_UNSUPPORTED")
        if type(self.guard_abandoned) is not bool:
            raise ValueError("TRUST_PROOF_GUARD_INVALID")
        for name, value in (
            ("settled_requests", self.settled_requests),
            ("native_started_requests", self.native_started_requests),
        ):
            if not isinstance(value, tuple) or any(
                str(uuid.UUID(str(item))) != str(item) for item in value
            ):
                raise ValueError("TRUST_PROOF_REQUEST_INVALID:" + name)

    def as_dict(self) -> dict[str, Any]:
        return {
            "resolution_id": self.resolution_id,
            "classification": self.classification,
            "settled_requests": list(self.settled_requests),
            "native_started_requests": list(self.native_started_requests),
            "guard_abandoned": self.guard_abandoned,
        }

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> VerifiedResolutionProof:
        if not isinstance(value, Mapping) or set(value) != {
            "resolution_id",
            "classification",
            "settled_requests",
            "native_started_requests",
            "guard_abandoned",
        }:
            raise ValueError("TRUST_PROOF_FIELDS_INVALID")
        return cls(
            resolution_id=str(value["resolution_id"]),
            classification=str(value["classification"]),
            settled_requests=tuple(value["settled_requests"] or ()),
            native_started_requests=tuple(value["native_started_requests"] or ()),
            guard_abandoned=bool(value["guard_abandoned"]),
        )


class OwnershipConflict(RuntimeError):
    """Refused transition; the message is a machine reason code such as NATIVE_IN_PROGRESS."""


class OwnershipStore:
    def __init__(self, store: JobStore) -> None:
        self.store = store
        self.clock = store.clock

    # -- helpers ----------------------------------------------------------------
    def _event(self, db, instance_key: str, kind: str, detail: dict | None = None) -> None:
        db.execute(
            "INSERT INTO ownership_events(instance_key, at, kind, detail_json) VALUES(?,?,?,?)",
            (
                instance_key,
                self.clock(),
                kind,
                json.dumps(detail, sort_keys=True) if detail is not None else None,
            ),
        )

    @staticmethod
    def _dict(row) -> dict[str, Any]:
        return {
            "instance_key": row["instance_key"],
            "leadership_epoch": row["leadership_epoch"],
            "broker_instance_id": row["broker_instance_id"],
            "native_state": row["native_state"],
            "native_job_id": row["native_job_id"],
            "native_step_id": row["native_step_id"],
            "document_trust": row["document_trust"],
            "document_reason": row["document_reason"],
            "workflow_job_id": row["workflow_job_id"],
            "updated_at": row["updated_at"],
        }

    def _row(self, db, instance_key: str):
        row = db.execute("SELECT * FROM ownership WHERE instance_key=?", (instance_key,)).fetchone()
        if row is None:
            raise LookupError("OWNERSHIP_NOT_RECORDED")
        return row

    def state(self, instance_key: str) -> dict[str, Any]:
        with self.store.connect() as db:
            return self._dict(self._row(db, instance_key))

    def recorded(self, instance_key: str) -> bool:
        with self.store.connect() as db:
            return (
                db.execute(
                    "SELECT 1 FROM ownership WHERE instance_key=?", (instance_key,)
                ).fetchone()
                is not None
            )

    # -- leadership -------------------------------------------------------------
    def claim_leadership(
        self,
        instance_key: str,
        *,
        broker_instance_id: str,
        epoch: int,
        recovery: dict | None = None,
    ) -> dict[str, Any]:
        """Take (or refresh) leadership. Refuses while a native call may be inside the kernel."""
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                row = db.execute(
                    "SELECT * FROM ownership WHERE instance_key=?", (instance_key,)
                ).fetchone()
                if row is not None and row["native_state"] == "executing" and recovery is None:
                    raise OwnershipConflict("NATIVE_IN_PROGRESS")
                if row is None:
                    db.execute(
                        "INSERT INTO ownership(instance_key, leadership_epoch, broker_instance_id, "
                        "native_state, document_trust, updated_at) "
                        "VALUES(?,?,?,'idle','unknown',?)",
                        (instance_key, epoch, broker_instance_id, self.clock()),
                    )
                else:
                    db.execute(
                        "UPDATE ownership SET leadership_epoch=?, broker_instance_id=?, "
                        "updated_at=? "
                        "WHERE instance_key=?",
                        (epoch, broker_instance_id, self.clock(), instance_key),
                    )
                self._event(
                    db,
                    instance_key,
                    "leadership_claimed",
                    {
                        "epoch": epoch,
                        "broker_instance_id": broker_instance_id,
                        "recovery": recovery,
                    },
                )
                db.execute("COMMIT")
            except BaseException:
                db.execute("ROLLBACK")
                raise
        return self.state(instance_key)

    # -- workflow reservation ----------------------------------------------------
    def reserve_workflow(self, instance_key: str, job_id: str) -> dict[str, Any]:
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                row = self._row(db, instance_key)
                holder = row["workflow_job_id"]
                if holder is not None and holder != job_id:
                    raise OwnershipConflict("WORKFLOW_RESERVED")
                db.execute(
                    "UPDATE ownership SET workflow_job_id=?, updated_at=? WHERE instance_key=?",
                    (job_id, self.clock(), instance_key),
                )
                self._event(db, instance_key, "workflow_reserved", {"job_id": job_id})
                db.execute("COMMIT")
            except BaseException:
                db.execute("ROLLBACK")
                raise
        return self.state(instance_key)

    def release_workflow(self, instance_key: str, job_id: str) -> dict[str, Any]:
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                row = self._row(db, instance_key)
                if row["workflow_job_id"] not in (None, job_id):
                    raise OwnershipConflict("WORKFLOW_HELD_BY_OTHER_JOB")
                db.execute(
                    "UPDATE ownership SET workflow_job_id=NULL, updated_at=? WHERE instance_key=?",
                    (self.clock(), instance_key),
                )
                self._event(db, instance_key, "workflow_released", {"job_id": job_id})
                db.execute("COMMIT")
            except BaseException:
                db.execute("ROLLBACK")
                raise
        return self.state(instance_key)

    # -- native execution --------------------------------------------------------
    def issue_permit(
        self, instance_key: str, *, job_id: str | None = None, step_id: str | None = None
    ) -> dict[str, Any]:
        """Issue one native permit for the current leadership epoch."""
        permit_id = str(uuid.uuid4())
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                row = self._row(db, instance_key)
                if row["native_state"] == "executing":
                    raise OwnershipConflict("NATIVE_IN_PROGRESS")
                if row["document_trust"] != "trusted":
                    raise OwnershipConflict("DOCUMENT_TRUST_UNRESOLVED")
                if job_id is not None and row["workflow_job_id"] not in (None, job_id):
                    raise OwnershipConflict("WORKFLOW_RESERVED")
                db.execute(
                    "INSERT INTO permits(permit_id, instance_key, leadership_epoch, "
                    "broker_instance_id, job_id, step_id, issued_at) VALUES(?,?,?,?,?,?,?)",
                    (
                        permit_id,
                        instance_key,
                        row["leadership_epoch"],
                        row["broker_instance_id"],
                        job_id,
                        step_id,
                        self.clock(),
                    ),
                )
                self._event(
                    db,
                    instance_key,
                    "permit_issued",
                    {"permit_id": permit_id, "job_id": job_id, "step_id": step_id},
                )
                db.execute("COMMIT")
            except BaseException:
                db.execute("ROLLBACK")
                raise
        return self.permit(permit_id)

    def permit(self, permit_id: str) -> dict[str, Any]:
        with self.store.connect() as db:
            row = db.execute("SELECT * FROM permits WHERE permit_id=?", (permit_id,)).fetchone()
        if row is None:
            raise LookupError("PERMIT_NOT_FOUND")
        return dict(row)

    def begin_native(
        self,
        instance_key: str,
        fence: Fence,
        *,
        job_id: str | None = None,
        step_id: str | None = None,
    ) -> dict[str, Any]:
        """Under the caller's OS guard: validate epoch/permit, then mark native as executing."""
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                row = self._row(db, instance_key)
                if fence.epoch != row["leadership_epoch"]:
                    raise OwnershipConflict("FENCE_EPOCH_STALE")
                if fence.broker_instance_id != row["broker_instance_id"]:
                    raise OwnershipConflict("FENCE_BROKER_MISMATCH")
                if row["native_state"] == "executing":
                    raise OwnershipConflict("NATIVE_IN_PROGRESS")
                permit = db.execute(
                    "SELECT * FROM permits WHERE permit_id=?", (fence.permit_id,)
                ).fetchone()
                if permit is None or permit["instance_key"] != instance_key:
                    raise OwnershipConflict("PERMIT_UNKNOWN")
                if permit["consumed_at"] is not None:
                    raise OwnershipConflict("PERMIT_ALREADY_CONSUMED")
                if permit["refused_at"] is not None:
                    raise OwnershipConflict("PERMIT_REFUSED")
                if (
                    permit["leadership_epoch"] != row["leadership_epoch"]
                    or permit["broker_instance_id"] != row["broker_instance_id"]
                ):
                    raise OwnershipConflict("PERMIT_STALE")
                db.execute(
                    "UPDATE permits SET consumed_at=? WHERE permit_id=?",
                    (self.clock(), fence.permit_id),
                )
                db.execute(
                    "UPDATE ownership SET native_state='executing', native_job_id=?, "
                    "native_step_id=?, updated_at=? WHERE instance_key=?",
                    (job_id or fence.job_id, step_id or fence.step_id, self.clock(), instance_key),
                )
                self._event(
                    db,
                    instance_key,
                    "native_begin",
                    {
                        "permit_id": fence.permit_id,
                        "job_id": job_id or fence.job_id,
                        "step_id": step_id or fence.step_id,
                    },
                )
                db.execute("COMMIT")
            except BaseException:
                db.execute("ROLLBACK")
                raise
        return self.state(instance_key)

    def enter_native_v4(
        self,
        instance_key: str,
        *,
        permit_id: str,
        job_id: str,
        step_id: str,
        command_sha256: str,
        entered_at: float,
        evidence: str = "execution_event_entered",
    ) -> dict[str, Any]:
        """Record an observed v4 native entry; entry never implies a return (04.C.4/D).

        The broker calls this only after the kernel committed the issued->entered CAS, so the
        permit is not spent at submission time and a client timeout cannot consume the entry right.
        The return is recorded separately by finish_native once a receipt arrives.
        """
        if str(uuid.UUID(permit_id)) != permit_id or str(uuid.UUID(job_id)) != job_id:
            raise ValueError("NATIVE_ENTRY_IDENTITY_INVALID")
        if not isinstance(step_id, str) or not step_id:
            raise ValueError("NATIVE_ENTRY_STEP_INVALID")
        if not re.fullmatch(r"[0-9a-f]{64}", str(command_sha256)):
            raise ValueError("NATIVE_ENTRY_COMMAND_INVALID")
        if type(entered_at) is bool or not isinstance(entered_at, (int, float)) or entered_at <= 0:
            raise ValueError("NATIVE_ENTRY_TIME_INVALID")
        if evidence not in NATIVE_ENTRY_EVIDENCE:
            raise ValueError("NATIVE_ENTRY_EVIDENCE_INVALID")
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                row = self._row(db, instance_key)
                if row["native_state"] == "executing" and row["native_job_id"] not in (
                    None,
                    job_id,
                ):
                    raise OwnershipConflict("NATIVE_IN_PROGRESS")
                db.execute(
                    "UPDATE ownership SET native_state='executing', native_job_id=?, "
                    "native_step_id=?, updated_at=? WHERE instance_key=?",
                    (job_id, step_id, self.clock(), instance_key),
                )
                self._event(
                    db,
                    instance_key,
                    "native_enter_v4",
                    {
                        "permit_id": permit_id,
                        "job_id": job_id,
                        "step_id": step_id,
                        "command_sha256": command_sha256,
                        "entered_at": entered_at,
                        "evidence": evidence,
                    },
                )
                db.execute("COMMIT")
            except BaseException:
                db.execute("ROLLBACK")
                raise
        return self.state(instance_key)

    def finish_native(
        self, instance_key: str, *, outcome: str, evidence: dict | None = None
    ) -> dict:
        """Close the native slot. ``unknown`` also marks the document untrusted; never deletes."""
        if outcome not in ("completed", "unknown"):
            raise ValueError("NATIVE_OUTCOME_INVALID")
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                row = self._row(db, instance_key)
                if row["native_state"] != "executing":
                    raise OwnershipConflict("NATIVE_NOT_EXECUTING")
                trust = row["document_trust"]
                reason = row["document_reason"]
                if outcome == "unknown":
                    trust, reason = "recovery_required", "NATIVE_OUTCOME_UNKNOWN"
                db.execute(
                    "UPDATE ownership SET native_state=?, native_job_id=NULL, "
                    "native_step_id=NULL, document_trust=?, document_reason=?, "
                    "updated_at=? WHERE instance_key=?",
                    (
                        "idle" if outcome == "completed" else "unknown",
                        trust,
                        reason,
                        self.clock(),
                        instance_key,
                    ),
                )
                self._event(
                    db,
                    instance_key,
                    "native_end",
                    {"outcome": outcome, "document_trust": trust, "evidence": evidence},
                )
                db.execute("COMMIT")
            except BaseException:
                db.execute("ROLLBACK")
                raise
        return self.state(instance_key)

    def mark_native_unknown(
        self, instance_key: str, *, reason_code: str, evidence: dict | None = None
    ) -> dict[str, Any]:
        """Record that a native call may still be in flight or its effect is unproven."""
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                self._row(db, instance_key)
                db.execute(
                    "UPDATE ownership SET native_state='unknown', "
                    "document_trust='recovery_required', document_reason=?, updated_at=? "
                    "WHERE instance_key=?",
                    (reason_code, self.clock(), instance_key),
                )
                self._event(
                    db,
                    instance_key,
                    "native_unknown",
                    {"reason_code": reason_code, "evidence": evidence},
                )
                db.execute("COMMIT")
            except BaseException:
                db.execute("ROLLBACK")
                raise
        return self.state(instance_key)

    # -- document trust ----------------------------------------------------------
    def set_document_trust(
        self,
        instance_key: str,
        trust: str,
        *,
        reason: str | None = None,
        evidence: VerifiedResolutionProof | Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """A trusted promotion requires a typed proof, never a nonempty dict (CD-029, LR18).

        The proof is checked against the recorded resolution for this instance: same kind, same
        detail classification, no abandoned guard, only requests that resolution already declared
        unsettled, and a resolution recorded after the newest native event.
        """
        if trust not in DOCUMENT_STATES:
            raise ValueError("DOCUMENT_TRUST_INVALID")
        proof: VerifiedResolutionProof | None = None
        if trust == "trusted":
            if evidence is None:
                raise OwnershipConflict("TRUST_EVIDENCE_REQUIRED")
            if isinstance(evidence, VerifiedResolutionProof):
                proof = evidence
            else:
                try:
                    proof = VerifiedResolutionProof.from_mapping(evidence)
                except (ValueError, TypeError):
                    raise OwnershipConflict("TRUST_PROOF_INVALID") from None
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                self._row(db, instance_key)
                recorded = None
                if proof is not None:
                    recorded = self._verified_proof_row(db, instance_key, proof)
                db.execute(
                    "UPDATE ownership SET document_trust=?, document_reason=?, "
                    "updated_at=? WHERE instance_key=?",
                    (trust, reason, self.clock(), instance_key),
                )
                self._event(
                    db,
                    instance_key,
                    "document_trust",
                    {
                        "trust": trust,
                        "reason": reason,
                        "evidence": proof.as_dict() if proof else None,
                        "verified_resolution": recorded,
                    },
                )
                if trust != "trusted":
                    # A later promotion needs a resolution newer than this refusal.
                    self._event(
                        db, instance_key, "document_untrusted", {"trust": trust, "reason": reason}
                    )
                db.execute("COMMIT")
            except BaseException:
                db.execute("ROLLBACK")
                raise
        return self.state(instance_key)

    def validate_resolution_proof(
        self, instance_key: str, proof: VerifiedResolutionProof | Mapping[str, Any] | None
    ) -> dict[str, Any]:
        """Read-only verification of one trust proof against recorded state (CD-029, N04).

        Raises OwnershipConflict with a machine reason code when the proof is missing, malformed,
        unknown, stale or internally inconsistent with the resolution it names.
        """
        if proof is None:
            raise OwnershipConflict("TRUST_EVIDENCE_REQUIRED")
        resolved = proof
        if not isinstance(resolved, VerifiedResolutionProof):
            try:
                resolved = VerifiedResolutionProof.from_mapping(resolved)
            except (ValueError, TypeError):
                raise OwnershipConflict("TRUST_PROOF_INVALID") from None
        with self.store.connect() as db:
            db.execute("BEGIN")
            try:
                return self._verified_proof_row(db, instance_key, resolved)
            finally:
                db.execute("ROLLBACK")

    def _verified_proof_row(
        self, db, instance_key: str, proof: VerifiedResolutionProof
    ) -> dict[str, Any]:
        row = db.execute(
            "SELECT * FROM resolutions WHERE resolution_id=? AND instance_key=?",
            (proof.resolution_id, instance_key),
        ).fetchone()
        if row is None:
            raise OwnershipConflict("TRUST_PROOF_UNKNOWN_RESOLUTION")
        if str(row["kind"]) not in TRUST_RESOLUTION_KINDS:
            raise OwnershipConflict("TRUST_PROOF_KIND_MISMATCH")
        detail = json.loads(row["detail_json"] or "{}")
        if detail.get("classification") != proof.classification:
            raise OwnershipConflict("TRUST_PROOF_DETAIL_MISMATCH")
        if bool(detail.get("guard_abandoned")) != proof.guard_abandoned:
            raise OwnershipConflict("TRUST_PROOF_GUARD_MISMATCH")
        if proof.guard_abandoned:
            raise OwnershipConflict("TRUST_PROOF_GUARD_ABANDONED")
        unsettled = {str(item) for item in detail.get("unsettled_before") or ()}
        if not set(proof.settled_requests) <= unsettled:
            raise OwnershipConflict("TRUST_PROOF_SETTLEMENT_MISMATCH")
        latest = self.store.latest_ownership_event_at(instance_key, _EVIDENCE_INVALIDATING_KINDS)
        if latest is not None and float(row["recorded_at"]) < float(latest):
            raise OwnershipConflict("TRUST_PROOF_STALE")
        return {
            "resolution_id": row["resolution_id"],
            "kind": row["kind"],
            "recorded_at": row["recorded_at"],
        }

    # -- resolutions -------------------------------------------------------------
    def record_resolution(
        self,
        instance_key: str,
        kind: str,
        *,
        request_id: str | None = None,
        detail: dict | None = None,
    ) -> dict[str, Any]:
        """Append-only management decision. Never rewrites a request row or a receipt."""
        if not isinstance(kind, str) or not kind:
            raise ValueError("RESOLUTION_KIND_INVALID")
        resolution_id = str(uuid.uuid4())
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                db.execute(
                    "INSERT INTO resolutions(resolution_id, instance_key, request_id, kind, "
                    "detail_json, recorded_at) VALUES(?,?,?,?,?,?)",
                    (
                        resolution_id,
                        instance_key,
                        request_id,
                        kind,
                        json.dumps(detail or {}, sort_keys=True),
                        self.clock(),
                    ),
                )
                self._event(
                    db,
                    instance_key,
                    "resolution_recorded",
                    {
                        "resolution_id": resolution_id,
                        "kind": kind,
                        "request_id": request_id,
                        "detail": detail or {},
                    },
                )
                db.execute("COMMIT")
            except BaseException:
                db.execute("ROLLBACK")
                raise
        return self.resolution(resolution_id)

    def resolution(self, resolution_id: str) -> dict[str, Any]:
        with self.store.connect() as db:
            row = db.execute(
                "SELECT * FROM resolutions WHERE resolution_id=?", (resolution_id,)
            ).fetchone()
        if row is None:
            raise LookupError("RESOLUTION_NOT_FOUND")
        return {**dict(row), "detail": json.loads(row["detail_json"])}

    def resolutions(self, instance_key: str) -> list[dict[str, Any]]:
        with self.store.connect() as db:
            # Append order is the insertion order: a coarse clock gives two rows the same
            # recorded_at, so the implicit rowid is the only stable tiebreak (N11 flake fix).
            rows = db.execute(
                "SELECT * FROM resolutions WHERE instance_key=? ORDER BY recorded_at, rowid",
                (instance_key,),
            ).fetchall()
        return [{**dict(row), "detail": json.loads(row["detail_json"])} for row in rows]

    def events(self, instance_key: str, *, after: int = 0) -> list[dict[str, Any]]:
        with self.store.connect() as db:
            rows = db.execute(
                "SELECT seq, at, kind, detail_json FROM ownership_events "
                "WHERE instance_key=? AND seq>? ORDER BY seq",
                (instance_key, int(after)),
            ).fetchall()
        return [
            {
                "seq": row["seq"],
                "at": row["at"],
                "kind": row["kind"],
                "detail": json.loads(row["detail_json"]) if row["detail_json"] else None,
            }
            for row in rows
        ]

    def pending_permits(self, instance_key: str) -> list[dict[str, Any]]:
        """Permits issued but never consumed: evidence that native was not entered (fenced only)."""
        with self.store.connect() as db:
            rows = db.execute(
                "SELECT * FROM permits WHERE instance_key=? AND consumed_at IS NULL "
                "AND refused_at IS NULL ORDER BY issued_at",
                (instance_key,),
            ).fetchall()
        return [dict(row) for row in rows]
