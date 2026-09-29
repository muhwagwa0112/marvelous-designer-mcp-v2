"""Evidence-based orphan adoption and result reconciliation (R2).

Recovery never deletes a writer, request, journal or receipt row, never expires a lease by TTL and
never re-calls native to "finish" work. It classifies the surviving evidence, and only then - under
the same OS guard the kernel uses - bumps the leadership epoch, records a Resolution and retires
the orphaned identity so the same MD process can continue.

Classifications (``RecoveryPlan.classification``):

``no_action``
    nothing unsettled and no quarantined writer to adopt.
``native_in_progress``
    the guard is still held or ownership says ``executing``: recovery waits, it does not take over.
``empty_orphan``
    writer quarantined, every request settled: adopt and resume.
``no_native_permit``
    unsettled requests that never consumed a fenced permit: fenced evidence says native was not
    entered, so they are settled as ``cancelled`` with a Resolution (never as success).
``late_receipt``
    a final receipt exists for a request whose projection was never adopted: reconcile it with no
    native re-call, and record the settled outcome in the job record the receipt belongs to.
``effect_unresolved``
    native started (permit consumed) with no receipt: blocked until an MD-side observation resolves
    it; the document keeps ``recovery_required``.
``legacy_effect_unknown``
    unsettled work from the unfenced protocol: marker absence is not evidence, so this needs an
    operator decision recorded as a Resolution.
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from typing import Any

from ..shared.fence import InstanceGuard
from .ownership import OwnershipStore, VerifiedResolutionProof
from .store import JobStore

ADOPTABLE = {"empty_orphan", "no_native_permit", "late_receipt"}
BLOCKED_FOR_MD = {"effect_unresolved"}
SETTLED_STATES = {"responded", "cancelled"}


@dataclass(frozen=True)
class RecoveryPlan:
    instance_key: str
    classification: str
    reason_codes: tuple[str, ...]
    epoch_before: int
    epoch_next: int
    writer_present: bool
    writer_recovery_required: bool
    unsettled: tuple[str, ...]
    settled: tuple[str, ...]
    native_started: tuple[str, ...]
    late_receipts: tuple[str, ...]
    unconsumed_permits: tuple[str, ...]
    guard_free: bool
    guard_abandoned: bool
    adoptable: bool
    actions: tuple[str, ...]
    evidence: tuple[dict[str, Any], ...] = ()
    stale_executing: bool = False
    no_effect: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "instance_key": self.instance_key,
            "classification": self.classification,
            "reason_codes": list(self.reason_codes),
            "epoch_before": self.epoch_before,
            "epoch_next": self.epoch_next,
            "writer_present": self.writer_present,
            "writer_recovery_required": self.writer_recovery_required,
            "unsettled": list(self.unsettled),
            "settled": list(self.settled),
            "native_started": list(self.native_started),
            "late_receipts": list(self.late_receipts),
            "unconsumed_permits": list(self.unconsumed_permits),
            "guard_free": self.guard_free,
            "guard_abandoned": self.guard_abandoned,
            "adoptable": self.adoptable,
            "actions": list(self.actions),
            "stale_executing": self.stale_executing,
            "no_effect": list(self.no_effect),
            "evidence": [dict(row) for row in self.evidence],
        }


def instance_identity(coordinator, instance_key: str) -> dict[str, Any] | None:
    """The recorded process identity of one instance (the mutex both sides must share)."""
    for row in coordinator.inventory()["writers"]:
        if row["instance_key"] == instance_key:
            identity = row.get("identity")
            if isinstance(identity, dict) and identity:
                return dict(identity)
    return None


def _guard_probe(identity: dict[str, Any], timeout_ms: int) -> tuple[bool, bool]:
    guard = InstanceGuard.for_instance(identity, timeout_ms=timeout_ms)
    result = guard.acquire()
    if result.acquired:
        abandoned = bool(result.abandoned)
        guard.release()
        return True, abandoned
    return False, False


@dataclass(frozen=True)
class RequestEvidence:
    """Per-request recovery evidence: one request, its own permit/receipt/marker join (CD-030/031).

    A past completed native call must never make a different unsettled request look started, and a
    permit of another request must never settle this one. Only evidence joined to the exact
    request_id (or the v4 permit row whose request_id is that request) is used.

    ``v4_settled`` is the settlement verdict of the v4 tables for this exact request: the command
    reached its terminal ``receipted`` state and its own final signed receipt is recorded for that
    command hash, with no conflicting terminal. Those tables are the authority for v4 work - a
    v4-only command has no v3 journal row at all, so the journal's silence says nothing about it.
    """

    request_id: str
    state: str
    native_started: bool
    receipt: str  # present | conflicting | absent
    marker: bool
    v4_command: str | None  # issued | entering | receipted | unknown | revoked
    v4_permit: str | None  # issued | entered | revoked
    classification: str  # settled | no_effect | unknown_effect | reconciled
    # | legacy_unknown
    reason_code: str
    v4_settled: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "request_id": self.request_id,
            "state": self.state,
            "native_started": self.native_started,
            "receipt": self.receipt,
            "marker": self.marker,
            "v4_command": self.v4_command,
            "v4_permit": self.v4_permit,
            "v4_settled": self.v4_settled,
            "classification": self.classification,
            "reason_code": self.reason_code,
        }


def classify_request_evidence(
    *,
    request_id: str,
    state: str,
    native_started: bool = False,
    receipt: bool = False,
    conflicting_receipt: bool = False,
    marker: bool = False,
    v4_command: str | None = None,
    v4_permit: str | None = None,
    v4_settled: bool = False,
    settled_states: frozenset[str] | set[str] | None = None,
) -> RequestEvidence:
    """Classify exactly one request from evidence that belongs to that request alone.

    settled          the journal already holds a terminal state (history, never re-opened).
    reconciled       a final receipt exists: the projection is re-adjusted, native is not re-called.
    unknown_effect   entry may have happened (entered CAS, marker or native_started): no completion
                     claim and no effect claim of none.
    no_effect        a v4 permit for this exact request is still unconsumed: the fenced entry CAS
                     never happened, so a permit revoke under the same guard may settle it.
    legacy_unknown   no per-request entry evidence exists at all (unfenced legacy work): it stays
                     preserved and sealed; absence of a marker is not proof of non-execution.

    ``v4_settled`` is carried through, never re-derived here: the caller read it from the v4
    tables, and it is what keeps a receipted v4 command out of the unsettled set (CD-033).
    """
    settled = frozenset(settled_states if settled_states is not None else SETTLED_STATES)

    def row(
        classification: str, reason_code: str, receipt_state: str = "absent"
    ) -> RequestEvidence:
        return RequestEvidence(
            request_id,
            state,
            native_started,
            receipt_state,
            marker,
            v4_command,
            v4_permit,
            classification,
            reason_code,
            v4_settled,
        )

    if conflicting_receipt:
        return row("unknown_effect", "CONFLICTING_TERMINAL", "conflicting")
    if receipt:
        return row("reconciled", "FINAL_RECEIPT_PRESENT", "present")
    if state in settled:
        return row("settled", "ALREADY_SETTLED")
    if native_started or marker or v4_permit == "entered" or v4_command in {"entering", "unknown"}:
        reason = (
            "NATIVE_STARTED_WITHOUT_RECEIPT"
            if native_started or marker
            else "V4_ENTRY_COMMITTED_WITHOUT_RECEIPT"
        )
        return row("unknown_effect", reason)
    if v4_permit == "issued" and v4_command in {"issued", "unknown"}:
        return row("no_effect", "FENCED_PERMIT_UNCONSUMED")
    if v4_permit == "revoked" or v4_command == "revoked":
        return row("no_effect", "FENCED_PERMIT_REVOKED")
    return row("legacy_unknown", "UNFENCED_UNSETTLED_REQUESTS")


def _v4_rows(database, request_id: str) -> dict[str, Any]:
    """The v4 evidence of one request, plus its settlement verdict (CD-033).

    A v4 command is settled work only when the authenticated evidence says so: the command is
    ``receipted`` *and* the final receipt row of that exact command hash is recorded *and* nothing
    about the terminal conflicts. ``receipted`` without its own receipt row is not a completion,
    a conflicting terminal is not one either, and issued/entering/unknown/revoked are never read as
    settled - those are exactly the shapes recovery has to keep unsettled.
    """
    import sqlite3

    from ..state.execution import ExecutionStore

    empty = {
        "command": None,
        "permit": None,
        "receipt": False,
        "conflicting": False,
        "settled": False,
    }
    execution = ExecutionStore(database)
    try:
        command = execution.command(request_id) or {}
        permit = execution.permit(request_id) or {}
        receipt = execution.receipt(request_id)
    except sqlite3.Error:
        return empty
    conflicting = bool(receipt and receipt.get("conflicting"))
    settled = bool(
        command.get("state") == "receipted"
        and receipt is not None
        and not conflicting
        and receipt.get("command_sha256") == command.get("command_sha256")
    )
    return {
        "command": command.get("state"),
        "permit": permit.get("state"),
        "receipt": receipt is not None,
        "conflicting": conflicting,
        "settled": settled,
    }


def v4_request_ids(database, instance_key: str) -> list[str]:
    """Request ids the v4 tables know for one physical instance, in issue order (M03 D-M03.1)."""
    import sqlite3

    try:
        with database.connection() as db:
            rows = db.execute(
                "SELECT request_id FROM commands_v4 WHERE instance_process_key=? "
                "ORDER BY created_at, rowid",
                (instance_key,),
            ).fetchall()
    except sqlite3.Error:
        return []
    return [str(row["request_id"]) for row in rows]


def _marker_present(paths, request_id: str) -> bool:
    """Entry marker under either queue API: v3 markers carry a suffix, v4 ones do not."""
    if paths is None:
        return False
    for suffix in (".native_started.json", ".entered.json"):
        try:
            candidate = paths.file("markers", request_id, suffix)
        except TypeError:
            try:
                candidate = paths.file("markers", request_id)
            except (ValueError, OSError):
                return False
        except (ValueError, OSError):
            continue
        try:
            if candidate.exists():
                return True
        except OSError:
            continue
    return False


def _receipt_file_present(paths, request_id: str) -> bool:
    """A final receipt file under either queue API (v4 receipts, legacy v3 responses)."""
    if paths is None:
        return False
    for area in ("receipts", "responses"):
        try:
            candidate = paths.file(area, request_id)
        except (ValueError, TypeError, OSError):
            continue
        try:
            if candidate.exists():
                return True
        except OSError:
            continue
    return False


def collect_request_evidence(
    *, coordinator, ownership: OwnershipStore, instance_key: str, paths=None
) -> tuple[RequestEvidence, ...]:
    """Join the surviving evidence per request for one instance (observation only).

    The v3 request journal and the v4 command tables are two records of one history, so the
    inventory is their union: a v4-only command with no v3 writer row still appears, and a request
    that both wires know is reported as a dual-wire conflict rather than being read from whichever
    side happens to look better (M03 D-M03.1, RW-022).

    Each row also carries the v4 settlement verdict of that exact request (``v4_settled``): the
    v3 journal is history, so it can neither settle nor unsettle work only the v4 tables know.
    """
    rows: list[RequestEvidence] = []
    journal = {
        str(row["id"]): row
        for row in coordinator.inventory()["requests"]
        if row["instance_key"] == instance_key
    }
    v4_ids = v4_request_ids(coordinator.database, instance_key)
    for request_id in [*journal, *(item for item in v4_ids if item not in journal)]:
        request = journal.get(request_id)
        if request is None:
            # A v4-only command: the v3 journal has no row, so nothing about it is assumed beyond
            # what the authenticated v4 tables and its own receipt say.
            state, native_started, dual_wire = "unknown", False, False
        else:
            state, native_started = str(request["state"]), bool(request["native_started"])
            dual_wire = request_id in set(v4_ids)
        try:
            detail = coordinator.get_request(request_id)
        except LookupError:
            detail = {}
        v4 = _v4_rows(coordinator.database, request_id)
        command_state, permit_state = v4["command"], v4["permit"]
        marker = _marker_present(paths, request_id)
        receipt_file = _receipt_file_present(paths, request_id)
        stored = detail.get("receipt") if isinstance(detail, dict) else None
        if (
            dual_wire
            and state in SETTLED_STATES
            and command_state in {"issued", "entering", "unknown"}
        ):
            # One wire says the request is finished while the other still holds an unsettled entry
            # right for it. Report the conflict; never pick the convenient side silently.
            rows.append(
                RequestEvidence(
                    request_id,
                    state,
                    native_started,
                    "conflicting",
                    marker,
                    command_state,
                    permit_state,
                    "unknown_effect",
                    "DUAL_WIRE_RECORD_CONFLICT",
                    v4["settled"],
                )
            )
            continue
        rows.append(
            classify_request_evidence(
                request_id=request_id,
                state=state,
                native_started=native_started,
                receipt=bool(v4["receipt"] or receipt_file or stored),
                conflicting_receipt=v4["conflicting"],
                marker=marker,
                v4_command=command_state,
                v4_permit=permit_state,
                v4_settled=v4["settled"],
            )
        )
    return tuple(rows)


def plan_recovery(
    instance_key: str,
    *,
    coordinator,
    store: JobStore,
    ownership: OwnershipStore,
    paths=None,
    guard_timeout_ms: int = 0,
    guard_held: bool = False,
    guard_abandoned: bool = False,
) -> RecoveryPlan:
    """Classify the surviving evidence for one instance. Observation only; no native call."""
    inventory = coordinator.inventory()
    writers = [row for row in inventory["writers"] if row["instance_key"] == instance_key]
    evidence = collect_request_evidence(
        coordinator=coordinator, ownership=ownership, instance_key=instance_key, paths=paths
    )
    # settled is the journal view, and only that: a terminal row is history and is never
    # re-adopted. Work the v4 tables alone call settled is finished work whose projection is still
    # pending, so it is reported through late_receipts rather than claimed as journal history.
    settled = tuple(row.request_id for row in evidence if row.state in SETTLED_STATES)
    # Two questions, two sets (CD-033): is this request work whose outcome is established, and has
    # that outcome been adopted yet? A request is settled work when its journal row is terminal or
    # when the v4 tables say the command reached its own final receipt (``v4_settled``); a receipt
    # that no projection has adopted yet is *not* unsettled work - it is the reconciliation job.
    # Asking the v3 journal about a v4-only command was what made 629 receipted commands of one
    # instance look unsettled (measured 2026-09-24, RW-052).
    settled_evidence = {
        row.request_id for row in evidence if row.state in SETTLED_STATES or row.v4_settled
    }
    unsettled = tuple(row.request_id for row in evidence if row.request_id not in settled_evidence)
    # started belongs to the unsettled intersection: history never re-opens a later request.
    started = tuple(
        row.request_id
        for row in evidence
        if row.request_id in unsettled and row.classification == "unknown_effect"
    )
    # A receipt that no projection adopted yet is the reconciliation job, and it is named even
    # when the v4 tables already call its command settled: the adoption is what is missing there.
    reconciled = tuple(
        row.request_id
        for row in evidence
        if row.state not in SETTLED_STATES and row.classification == "reconciled"
    )
    legacy = tuple(
        row.request_id
        for row in evidence
        if row.request_id in unsettled and row.classification == "legacy_unknown"
    )
    no_effect = tuple(
        row.request_id
        for row in evidence
        if row.request_id in unsettled and row.classification == "no_effect"
    )
    permits = (
        tuple(row["permit_id"] for row in ownership.pending_permits(instance_key))
        if ownership.recorded(instance_key)
        else ()
    )
    recorded = ownership.state(instance_key) if ownership.recorded(instance_key) else None
    epoch_before = store.leader_epoch()
    if guard_held:
        # The caller already owns the physical guard for this exact process.
        guard_free, abandoned = True, bool(guard_abandoned)
    else:
        identity = instance_identity(coordinator, instance_key)
        if identity is None:
            guard_free, abandoned = False, False
        else:
            guard_free, abandoned = _guard_probe(identity, guard_timeout_ms)
    process_alive = _instance_process_alive(writers)
    reasons: list[str] = []
    actions: list[str] = []
    stale_executing = False
    # late_receipts names every request whose final receipt still has to be adopted into its job
    # record. It is not the unsettled set: those receipts are authenticated evidence of finished
    # native work, and the projection (not the outcome) is what is missing.
    late_receipts = reconciled
    if recorded is not None and recorded["native_state"] == "executing":
        if not guard_free:
            classification = "native_in_progress"
            reasons.append("OWNERSHIP_NATIVE_EXECUTING")
        else:
            # A stale executing row is only recovered with evidence that the old process ended
            # (abandoned mutex or a dead recorded process) plus a receipt for its own request.
            stale_executing = True
            reasons.append("STALE_EXECUTING_ROW")
            stale_receipt = _stale_executing_receipt(coordinator, recorded.get("native_job_id"))
            if not process_alive:
                if stale_receipt is not None:
                    classification = "late_receipt"
                    reasons.append("OLD_PROCESS_ENDED_WITH_FINAL_RECEIPT")
                    late = tuple(dict.fromkeys((*reconciled, stale_receipt)))
                    late_receipts = late
                    actions.extend("reconcile:" + identifier for identifier in late)
                else:
                    classification = "effect_unresolved"
                    reasons.append("STALE_EXECUTING_WITHOUT_RECEIPT")
            else:
                classification = "native_in_progress"
                reasons.append("OLD_PROCESS_NOT_PROVEN_ENDED")
    elif not guard_free:
        classification = "native_in_progress"
        reasons.append("GUARD_HELD")
    elif reconciled:
        classification = "late_receipt"
        reasons.append("FINAL_RECEIPT_PRESENT")
        actions.extend("reconcile:" + identifier for identifier in reconciled)
    elif started:
        classification = "effect_unresolved"
        reasons.append("NATIVE_STARTED_WITHOUT_RECEIPT")
    elif legacy:
        classification = "legacy_effect_unknown"
        reasons.append("UNFENCED_UNSETTLED_REQUESTS")
    elif no_effect and len(no_effect) == len(unsettled):
        classification = "no_native_permit"
        reasons.append("FENCED_PERMIT_UNCONSUMED")
        actions.extend("settle_without_effect:" + identifier for identifier in no_effect)
    elif unsettled:
        classification = "legacy_effect_unknown"
        reasons.append("UNPROVEN_UNSETTLED_REQUESTS")
    elif writers and writers[0]["recovery_required"]:
        classification = "empty_orphan"
        reasons.append("WRITER_QUARANTINED_WITH_SETTLED_JOURNAL")
    else:
        classification = "no_action"
        reasons.append("LIVE_WRITER" if writers else "NOTHING_TO_ADOPT")
    if classification in ADOPTABLE:
        actions.append("adopt:under_guard")
    if abandoned:
        reasons.append("GUARD_ABANDONED")
    return RecoveryPlan(
        instance_key=instance_key,
        classification=classification,
        reason_codes=tuple(reasons),
        epoch_before=epoch_before,
        epoch_next=epoch_before + 1,
        writer_present=bool(writers),
        writer_recovery_required=bool(writers and writers[0]["recovery_required"]),
        unsettled=unsettled,
        settled=settled,
        native_started=started,
        late_receipts=late_receipts,
        unconsumed_permits=permits,
        guard_free=guard_free,
        guard_abandoned=abandoned,
        adoptable=classification in ADOPTABLE,
        actions=tuple(actions),
        evidence=tuple(row.as_dict() for row in evidence),
        stale_executing=stale_executing,
        no_effect=no_effect,
    )


def _stale_executing_receipt(coordinator, job_id: Any) -> str | None:
    """The request of this exact job that already holds a final v4 receipt (stale row evidence)."""
    import sqlite3

    if not isinstance(job_id, str) or not job_id:
        return None
    try:
        with coordinator.database.connection() as db:
            db.execute("BEGIN")
            row = db.execute(
                "SELECT c.request_id AS request_id FROM commands_v4 c "
                "JOIN receipts_v4 r ON r.request_id = c.request_id WHERE c.job_id=?",
                (job_id,),
            ).fetchone()
    except sqlite3.Error:
        return None
    return None if row is None else str(row["request_id"])


def _instance_process_alive(writers: list[dict[str, Any]]) -> bool:
    """True when a recorded instance process is still running (no takeover without this check)."""
    from ..shared.bootstrap import observe_process_identity

    for writer in writers:
        identity = writer.get("identity") or {}
        pid = identity.get("pid")
        if type(pid) is not int or pid <= 0:
            continue
        try:
            observed = observe_process_identity(pid)
        except (OSError, ValueError):
            continue
        if observed.get("process_created_at") == identity.get("process_created_at"):
            return True
    return False


class RecoveryBlocked(RuntimeError):
    """Recovery cannot proceed from the surviving evidence alone."""

    def __init__(self, reason_code: str, detail: dict | None = None) -> None:
        super().__init__(reason_code)
        self.reason_code = reason_code
        self.detail = detail or {}


def release_settled_driver_orphan(
    *, coordinator, ownership, identity, launch, publisher, paths, process_alive
):
    """Release only the exact reaped driver publisher's settled scoped union.

    The process handle cleanup receipt and durable job/epoch ownership are required inputs;
    a caller-created UUID alone is never an acknowledgement of safe recovery.
    """
    if (
        identity.pid != launch.get("pid")
        or identity.process_created_at != launch.get("creation_time")
        or identity.executable_identity != launch.get("md_exe_sha256")
    ):
        raise RecoveryBlocked("INSTANCE_IDENTITY_MISMATCH")
    if (
        publisher.get("reaped") is not True
        or publisher.get("returncode") is None
        or not publisher.get("pid")
        or process_alive(publisher["pid"])
    ):
        raise RecoveryBlocked("OWNER_NOT_PROVEN_DEAD")
    guard = InstanceGuard.for_instance(identity.to_dict(), timeout_ms=0)
    acquired = guard.acquire()
    if not acquired.acquired:
        raise RecoveryBlocked("NATIVE_IN_PROGRESS")
    try:
        writers = [
            w for w in coordinator.inventory()["writers"] if w["instance_key"] == identity.key
        ]
        if len(writers) != 1 or writers[0]["identity"] != identity.to_dict():
            raise RecoveryBlocked("WRITER_SCOPE_MISMATCH")
        state = ownership.state(identity.key)
        if state["native_state"] in {"executing", "unknown"}:
            raise RecoveryBlocked("NATIVE_IN_PROGRESS")
        if state["broker_instance_id"] != publisher.get("publisher_instance_id"):
            raise RecoveryBlocked("BROKER_SCOPE_MISMATCH")
        with coordinator.database.connection() as db:
            commands = db.execute(
                "SELECT broker_id, epoch, instance_process_key, plugin_nonce "
                "FROM commands_v4 WHERE job_id=?",
                (publisher.get("job_id"),),
            ).fetchall()
        if not commands or any(
            row["broker_id"] != state["broker_instance_id"]
            or row["epoch"] != state["leadership_epoch"]
            or row["instance_process_key"] != identity.key
            or row["plugin_nonce"] != identity.plugin_session_nonce
            for row in commands
        ):
            raise RecoveryBlocked("JOB_EPOCH_SCOPE_MISMATCH")
        evidence = collect_request_evidence(
            coordinator=coordinator, ownership=ownership, instance_key=identity.key, paths=paths
        )
        if any(
            row.receipt == "conflicting" or not (row.v4_settled or row.classification == "settled")
            for row in evidence
        ):
            raise RecoveryBlocked(
                "SCOPED_UNION_UNSETTLED", {"evidence": [row.as_dict() for row in evidence]}
            )
        resolution = ownership.record_resolution(
            identity.key,
            "driver_settled_orphan",
            detail={
                "publisher_job_id": publisher["job_id"],
                "broker_instance_id": state["broker_instance_id"],
                "epoch": state["leadership_epoch"],
                "publisher_pid": publisher["pid"],
                "evidence": [row.as_dict() for row in evidence],
            },
        )
        # Reuse the coordinator's token-matching release instead of retiring the MD identity.
        with coordinator.database.connection() as db:
            row = db.execute(
                "SELECT owner_token, session_id FROM writers WHERE instance_key=?", (identity.key,)
            ).fetchone()
        if row is None or row["session_id"] != writers[0]["session_id"]:
            raise RecoveryBlocked("WRITER_CHANGED_UNDER_GUARD")
        coordinator.release_instance(
            identity, row["owner_token"], recovery_acknowledgement=resolution["resolution_id"]
        )
        return {
            "status": "released",
            "resolution_id": resolution["resolution_id"],
            "instance_key": identity.key,
            "native_calls": 0,
        }
    finally:
        guard.release()


def receipt_projection(
    *,
    request_id: str,
    outcome: dict | None,
    reason_code: str,
    observed_by: str | None = None,
    issued_by: str | None = None,
) -> dict[str, Any]:
    """The outcome axes of one authenticated receipt, as its publisher would have projected them.

    The reconciler answer is the same projection the publisher would have written for the request
    it published (``DispatcherClientV4.outcome``): the request id, the receipt hash and where it is
    stored, the transport/entry/effect/postcondition axes and the receipt own reason code where it
    carries one. The recovery own reason code is only used when the receipt has none - so nothing
    here invents a value the receipt did not state.
    """
    answer = outcome if isinstance(outcome, dict) else {}
    reference = answer.get("receipt_ref") if isinstance(answer.get("receipt_ref"), dict) else {}
    return {
        "request_id": request_id,
        "receipt_hash": reference.get("receipt_hash"),
        "receipt_stored": reference.get("stored"),
        "transport_state": answer.get("transport_state"),
        "native_entry_state": answer.get("native_entry_state"),
        "native_started": answer.get("native_started"),
        "api_outcome": answer.get("api_outcome"),
        "postcondition_state": answer.get("postcondition_state"),
        "effect_state": answer.get("effect_state"),
        "command_state": answer.get("command_state"),
        "reason_code": answer.get("reason_code") or reason_code,
        "classification": "late_receipt",
        "observed_by": observed_by,
        "issued_by": issued_by,
    }


def settle_driver_publisher(
    *, coordinator, ownership, identity, publisher, request_id, reconcile, process_alive
):
    """Close an exact stale executing slot using a reaped publisher and authenticated receipt.

    MD remaining alive is expected here: it is the publisher that was interrupted. Never use
    the MD process's liveness as proof that a dead publisher still owns the projection.
    """
    from ..state.execution import ExecutionStore

    if (
        publisher.get("reaped") is not True
        or publisher.get("returncode") is None
        or process_alive(publisher["pid"])
    ):
        raise RecoveryBlocked("OWNER_NOT_PROVEN_DEAD")
    guard = InstanceGuard.for_instance(identity.to_dict(), timeout_ms=0)
    if not guard.acquire().acquired:
        raise RecoveryBlocked("NATIVE_IN_PROGRESS")
    try:
        command = ExecutionStore(coordinator.database).command(request_id) or {}
        state = ownership.state(identity.key)
        if (
            command.get("job_id") != publisher.get("job_id")
            or command.get("broker_id") != publisher.get("publisher_instance_id")
            or command.get("instance_process_key") != identity.key
            or command.get("plugin_nonce") != identity.plugin_session_nonce
            or state["broker_instance_id"] != command.get("broker_id")
            or state["leadership_epoch"] != command.get("epoch")
            or state["native_job_id"] != command.get("job_id")
        ):
            raise RecoveryBlocked("PUBLISHER_SCOPE_MISMATCH")
        answer = reconcile(request_id)
        if (
            not answer.get("receipt_ref")
            or answer.get("native_entry_state") != "returned"
            or answer.get("transport_state") != "responded"
        ):
            raise RecoveryBlocked("FINAL_AUTHENTICATED_RECEIPT_REQUIRED")
        ownership.finish_native(
            identity.key,
            outcome="completed",
            evidence={"request_id": request_id, "receipt_ref": answer["receipt_ref"]},
        )
        return answer
    finally:
        guard.release()


def project_adopted_receipts(
    *,
    coordinator,
    store: JobStore,
    observed,
    broker_instance_id: str,
    reason_code: str = "LATE_RECEIPT_SETTLED",
) -> list[dict[str, Any]]:
    """Record the adopted outcome of each reconciled request in its own job record (CD-033).

    The publisher that would have projected these results is gone, so the restart projects them -
    but only from the outcome the reconciliation authenticated, and only once per receipt hash.
    A job row that another broker instance issued (its v4 command names that broker) is never
    overwritten: the projection is recorded as this broker own observation of it, and the job row
    keeps the verdict its own broker wrote. Nothing here changes a command, permit or receipt row.
    """
    from ..state.execution import ExecutionStore

    execution = ExecutionStore(coordinator.database)
    projections: list[dict[str, Any]] = []
    for request_id, outcome in observed:
        command = execution.command(request_id) or {}
        issued_by = command.get("broker_id")
        projection = receipt_projection(
            request_id=request_id,
            outcome=outcome,
            reason_code=reason_code,
            observed_by=broker_instance_id,
            issued_by=issued_by,
        )
        job_id = command.get("job_id")
        if not isinstance(job_id, str) or not job_id:
            projections.append(
                {
                    **projection,
                    "job_id": None,
                    "recorded": False,
                    "record_reason": "JOB_ID_UNRECORDED_FOR_REQUEST",
                }
            )
            continue
        origin = (
            "own_job_row"
            if str(issued_by or "") == str(broker_instance_id)
            else "observation_of_another_broker_instance"
        )
        try:
            recorded = store.record_receipt_outcome(
                job_id,
                request_id=request_id,
                projection=projection,
                origin=origin,
                observed_by=broker_instance_id,
            )
        except LookupError:
            projections.append(
                {
                    **projection,
                    "job_id": job_id,
                    "recorded": False,
                    "record_reason": "JOB_NOT_RECORDED",
                }
            )
            continue
        projections.append(
            {
                **projection,
                "job_id": job_id,
                "recorded": True,
                "record_origin": origin,
                "duplicate": bool(recorded.get("duplicate")),
                "job_state": recorded.get("state"),
            }
        )
    return projections


def apply_recovery(
    plan: RecoveryPlan,
    *,
    coordinator,
    store: JobStore,
    ownership: OwnershipStore,
    broker_instance_id: str,
    paths=None,
    reconcile: Callable[[str], dict] | None = None,
    operator_decision: dict | None = None,
    guard_timeout_ms: int = 5000,
) -> dict[str, Any]:
    """Adopt an orphan or reconcile late results. Raises RecoveryBlocked when evidence is thin."""
    plan_dict = plan.as_dict()
    if plan.classification == "no_action":
        return {"status": "no_action", "plan": plan_dict}
    if plan.classification in BLOCKED_FOR_MD and operator_decision is None:
        raise RecoveryBlocked(
            "EFFECT_UNRESOLVED", {"plan": plan_dict, "required": "md_side_observation"}
        )
    if plan.classification == "legacy_effect_unknown" and operator_decision is None:
        raise RecoveryBlocked(
            "LEGACY_EFFECT_UNKNOWN", {"plan": plan_dict, "required": "operator_decision"}
        )
    identity = instance_identity(coordinator, plan.instance_key)
    if identity is None:
        raise RecoveryBlocked("INSTANCE_IDENTITY_REQUIRED", {"plan": plan_dict})
    guard = InstanceGuard.for_instance(
        identity, timeout_ms=0 if plan.guard_abandoned else guard_timeout_ms
    )
    result = guard.acquire()
    if not result.acquired:
        raise RecoveryBlocked(
            "NATIVE_IN_PROGRESS", {"plan": plan_dict, "reason_code": result.reason_code}
        )
    try:
        # What this adoption projected into the job records; empty unless a late receipt was
        # authenticated and admitted here.
        projections: list[dict[str, Any]] = []
        if plan.classification == "late_receipt":
            if reconcile is None:
                raise RecoveryBlocked("RECONCILER_MISSING", {"plan": plan_dict})
            reconciled = [reconcile(identifier) for identifier in plan.late_receipts]
            fresh = plan_recovery(
                plan.instance_key,
                coordinator=coordinator,
                store=store,
                ownership=ownership,
                paths=paths,
                guard_held=True,
                guard_abandoned=result.abandoned,
            )
            if fresh.unsettled:
                raise RecoveryBlocked(
                    "UNSETTLED_AFTER_RECONCILE", {"plan": fresh.as_dict(), "reconciled": reconciled}
                )
            # Authenticated and admitted: the settled outcome now belongs in the job record the
            # receipt was published for. The projection never re-calls native and never reopens a
            # terminal row - it records what the reconciliation actually observed.
            projections = project_adopted_receipts(
                coordinator=coordinator,
                store=store,
                observed=tuple(zip(plan.late_receipts, reconciled, strict=True)),
                broker_instance_id=broker_instance_id,
            )
            plan = fresh
        else:
            # The plan is observation only: under the guard the surviving evidence is re-read so a
            # request that started (or settled) since the plan cannot be settled from stale data.
            fresh = plan_recovery(
                plan.instance_key,
                coordinator=coordinator,
                store=store,
                ownership=ownership,
                paths=paths,
                guard_held=True,
                guard_abandoned=result.abandoned,
            )
            if fresh.classification != plan.classification or fresh.unsettled != plan.unsettled:
                raise RecoveryBlocked(
                    "EVIDENCE_CHANGED_UNDER_GUARD", {"plan": plan_dict, "fresh": fresh.as_dict()}
                )
            plan = fresh
        if plan.classification == "effect_unresolved":
            # The originals stay exactly as they are: one Resolution says what is unknown, and the
            # document keeps recovery_required so ordinary mutations stay blocked.
            ownership.claim_leadership(
                plan.instance_key,
                broker_instance_id=broker_instance_id,
                epoch=store.claim_epoch(),
                recovery={"classification": "effect_unresolved"},
            )
            resolution = ownership.record_resolution(
                plan.instance_key,
                "effect_unresolved_kept",
                detail={
                    "native_started": list(plan.native_started),
                    "unsettled": list(plan.unsettled),
                    "required": "md_side_observation",
                    "operator_decision": operator_decision,
                },
            )
            if ownership.recorded(plan.instance_key):
                ownership.mark_native_unknown(
                    plan.instance_key,
                    reason_code="EFFECT_UNRESOLVED",
                    evidence={"resolution_id": resolution["resolution_id"]},
                )
            return {
                "status": "blocked",
                "reason_code": "EFFECT_UNRESOLVED",
                "resolution_id": resolution["resolution_id"],
                "writer_retired": False,
                "native_calls": 0,
                "plan": plan.as_dict(),
            }
        epoch = store.claim_epoch()
        ownership.claim_leadership(
            plan.instance_key,
            broker_instance_id=broker_instance_id,
            epoch=epoch,
            recovery={"classification": plan.classification},
        )
        resolution = ownership.record_resolution(
            plan.instance_key,
            "orphan_adopted",
            detail={
                "classification": plan.classification,
                "epoch": epoch,
                "reason_codes": list(plan.reason_codes),
                "guard_abandoned": result.abandoned,
                "operator_decision": operator_decision,
                "unsettled_before": list(plan.unsettled),
            },
        )
        settled_here: list[str] = []
        if plan.classification == "no_native_permit":
            # Only the requests whose own unconsumed v4 permit is revoked here are settled; a
            # permit of another request never proves this one was not executed (CD-031).
            from ..state.execution import ExecutionStore

            execution = ExecutionStore(coordinator.database)
            for request_id in plan.no_effect:
                revoked = execution.revoke_issued(
                    request_id, reason_code="RECOVERY_NO_NATIVE_PERMIT"
                )
                if not revoked.get("revoked"):
                    raise RecoveryBlocked(
                        "PERMIT_REVOKE_NOT_CONFIRMED", {"request_id": request_id, "result": revoked}
                    )
                if coordinator.settle_without_effect(
                    request_id,
                    resolution_id=resolution["resolution_id"],
                    reason_code="NATIVE_NOT_ENTERED_UNDER_FENCE",
                ):
                    settled_here.append(request_id)
        elif plan.classification == "legacy_effect_unknown":
            # Legacy sealing (CD-035): unfenced unknowns are preserved exactly as they are. An
            # operator decision seals the instance and retires the orphan identity; it never
            # promotes a request to cancelled/no-effect and never becomes qualification evidence.
            settled_here = []
        if plan.classification == "legacy_effect_unknown":
            # Sealed, not adopted: the unsettled rows stay exactly as they are (so nothing becomes
            # qualification evidence), the writer identity is NOT released while the effect is
            # unknown, and the document keeps recovery_required (CD-035).
            sealed = ownership.set_document_trust(
                plan.instance_key,
                "recovery_required",
                reason="legacy_effect_unknown_sealed",
                evidence=None,
            )
            return {
                "status": "sealed",
                "classification": plan.classification,
                "resolution_id": resolution["resolution_id"],
                "epoch": epoch,
                "settled_without_effect": [],
                "retirement": None,
                "document_trust": sealed["document_trust"],
                "promotion": "none",
                "native_calls": 0,
                "plan": plan.as_dict(),
            }
        if plan.stale_executing:
            # Evidence-based closure of a stale executing row: the receipt for its own request is
            # the evidence; the row is closed before adoption, never left claiming execution.
            with suppress(Exception):
                # Already closed is not a new failure.
                ownership.finish_native(
                    plan.instance_key,
                    outcome="completed",
                    evidence={"classification": plan.classification, "stale_executing": True},
                )
        retirement = coordinator.retire_orphan(
            plan.instance_key,
            resolution_id=resolution["resolution_id"],
            reason_code=plan.classification,
        )
        trust = "trusted"
        proof = VerifiedResolutionProof(
            resolution_id=resolution["resolution_id"],
            classification=plan.classification,
            settled_requests=tuple(settled_here),
            native_started_requests=tuple(plan.native_started),
            guard_abandoned=bool(result.abandoned),
        )
        state = ownership.set_document_trust(
            plan.instance_key, trust, reason=plan.classification, evidence=proof
        )
        leadership = ownership.state(plan.instance_key)
        return {
            "status": "adopted",
            "classification": plan.classification,
            "resolution_id": resolution["resolution_id"],
            "epoch": epoch,
            "settled_without_effect": settled_here,
            "retirement": retirement,
            "document_trust": state["document_trust"],
            "leadership": leadership,
            "projections": projections,
            "guard_abandoned": result.abandoned,
            "native_calls": 0,
            "plan": plan.as_dict(),
        }
    finally:
        guard.release()


def classify_outcome(result: dict, *, zero_effect_reviewed: bool) -> dict[str, Any]:
    """Separate a value failure from a document-trust failure (LR07/LR08).

    A reviewed zero-effect getter whose return could not be decoded is a value failure: the
    document is still trusted and the native slot is idle. A mutation whose postcondition failed
    is a document problem: execution is over, but the document keeps ``recovery_required``.
    """
    if not isinstance(result, dict):
        raise ValueError("RESULT_INVALID")
    if not result.get("native_started"):
        return {"classification": "no_effect", "document_trust": None, "native_slot": "idle"}
    if result.get("postcondition_state") == "failed":
        return {
            "classification": "mutation_postcondition_failed",
            "document_trust": "recovery_required",
            "native_slot": "idle",
            "reason_code": result.get("reason_code"),
        }
    if result.get("effect_state") == "unknown" or result.get("api_outcome") == "unknown":
        return {
            "classification": "effect_unknown",
            "document_trust": "recovery_required",
            "native_slot": "unknown",
            "reason_code": result.get("reason_code"),
        }
    decoded = result.get("result")
    if zero_effect_reviewed and decoded is None and result.get("api_outcome") == "success":
        return {
            "classification": "value_failure",
            "document_trust": None,
            "native_slot": "idle",
            "reason_code": "VALUE_DECODE_FAILED",
        }
    return {"classification": "applied", "document_trust": None, "native_slot": "idle"}
