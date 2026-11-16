"""Real queued verifier parent; reopening alone never yields FinalEvidence."""
from abc import ABC, abstractmethod
from contextlib import closing
from pathlib import Path
import time

from ..generated_candidates import EvidenceRejected, FinalEvidence
from ..generated_store import GeneratedCandidateStore, _deadline
from ..shared.codec import canonical_bytes, digest, loads
from ..workorder.generated_finalizer_policy import KIND, issue_policy

FIELDS = {"run_id", "finalize_action_id", "profile_id", "deployment", "runtime_root", "native_contract_request_id"}


class GeneratedFinalizerSource(ABC):
    """Installed semantic/delivery implementation, never supplied over the wire.

    Preflight is SDK-free. Collection uses the same budgeted stages and writer;
    implementations must acquire actual editable semantics and requested delivery.
    """
    @abstractmethod
    def preflight(self, session, selection):
        """Return an ObservedSnapshot sourced by this exact session, or refuse."""

    @abstractmethod
    def collect(self, session, stages, selection, reopened):
        """Return same-session ObservedSnapshot from semantic readback.

        This grant has no export authority. Requested-format delivery needs a
        separate immutable output-plan extension and is deliberately unavailable.
        """


def _batch_store(jobs, run_id):
    # The original approval secret is independent of the fresh verifier root.
    with closing(jobs.connect()) as db:
        row = db.execute("SELECT record_json FROM generated_batches WHERE run_id=?", (run_id,)).fetchone()
    if row is None:
        raise EvidenceRejected("GENERATED_FINALIZER_APPROVED_BATCH_REQUIRED")
    root = loads(bytes(row["record_json"]))["approval_root"]
    store = GeneratedCandidateStore(jobs, approval_root=root)
    store.load_approved_batch(run_id)  # Authenticate the retained original record.
    return store


def _open(job, jobs):
    from ..bootstrap import create_v3_runtime
    from ..native_runtime import NativeSession
    from ..shared.bootstrap import bootstrap_probe
    from ..shared.protocol import InstanceIdentity
    from ..generated_project_reopen import selected_reopen_binding
    request = job["request"]
    if type(request) is not dict or set(request) != FIELDS or any(type(v) is not str or not v for v in request.values()):
        raise EvidenceRejected("GENERATED_FINALIZER_REQUEST_INVALID")
    store = _batch_store(jobs, request["run_id"])
    action = store.action(request["finalize_action_id"])
    child = store.child_job(action.action_id)
    if (child is None or child["job_id"] != job["job_id"] or child["kind"] != KIND
            or canonical_bytes(child["request"]) != canonical_bytes(request)):
        raise EvidenceRejected("GENERATED_FINALIZER_DURABLE_CHILD_REQUIRED")
    selection = selected_reopen_binding(store, action)
    if any(request[k] != selection["native_runtime"][k] for k in ("deployment", "runtime_root", "native_contract_request_id")):
        raise EvidenceRejected("GENERATED_FINALIZER_ACQUIRED_RUNTIME_CHANGED")
    runtime = create_v3_runtime(Path(request["deployment"]), allow_local_edits=False)
    try:
        bridge = runtime.bridge
        if (bridge.profile_version != 3 or Path(bridge.authority_root).resolve() != jobs.root.resolve()
                or Path(request["runtime_root"]).resolve() != Path(bridge.root).resolve()):
            raise EvidenceRejected("GENERATED_FINALIZER_RUNTIME_ROOT_CHANGED")
        identity = selection["worker_instance"]
        bootstrap = bootstrap_probe(bridge.deployment["sidecar_path"], pid=identity["pid"],
            wrapper_path=bridge.deployment["wrapper_path"], bundle_id=bridge.deployment["bundle_id"],
            expected_wrapper_sha256=bridge.deployment["wrapper_sha256"], expected_instance=identity)
        session = NativeSession(bridge, InstanceIdentity.from_mapping(bootstrap["instance"]), bootstrap)
        bridge._sessions[identity["pid"]] = session
        session.authenticate_native_budget_contract(request["native_contract_request_id"])
        return runtime, session, store, action, selection
    except BaseException:
        runtime.close()
        raise


def submit_generated_finalizer(action, store, profile_id):
    from ..generated_project_reopen import selected_reopen_binding
    selection = selected_reopen_binding(store, action)
    return store.submit_finalizer(action, {"run_id": action.run_id, "finalize_action_id": action.action_id,
        "profile_id": profile_id, **selection["native_runtime"]})


def resolve_generated_finalizer_policy(job, *, store):
    runtime, session, generated, action, selection = _open(job, store)
    try:
        return issue_policy(job, session=session, selection=selection, approval=generated.approval_receipt(action.run_id))
    finally:
        runtime.close()


def _parent_table(database):
    with database.transaction() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS generated_finalizer_parents(
            job_id TEXT PRIMARY KEY, scope_sha256 TEXT NOT NULL, state TEXT NOT NULL,
            payload_json BLOB NOT NULL, signature TEXT NOT NULL)""")


def _source(session, profile_id, selection):
    from ..scene.snapshots import ObservedSnapshot
    sources = session.bridge.observation_adapters.get("generated_finalizer_sources_v1", {})
    source = sources.get(profile_id) if type(sources) is dict else None
    if not isinstance(source, GeneratedFinalizerSource):
        raise EvidenceRejected("GENERATED_FINALIZER_SEMANTIC_SOURCE_UNAVAILABLE")
    observed = source.preflight(session, selection)
    if type(observed) is not ObservedSnapshot or observed.source is not session:
        raise EvidenceRejected("GENERATED_FINALIZER_SEMANTIC_SOURCE_UNQUALIFIED")
    return source


def run_generated_finalizer_job(job):
    from .worker import job_binding
    from ..native_garment_stages import NativeGarmentStages
    from ..generated_project_reopen import reopen_selected_project
    from ..fabric_checkpoint import returned
    from ..security import sign_mapping
    runtime, session, store, action, selection = _open(job, job["_store"])
    try:
        grant = issue_policy(job, session=session, selection=selection,
            approval=store.approval_receipt(action.run_id)).as_dict()
        if canonical_bytes(grant) != canonical_bytes(job["policy"]):
            raise EvidenceRejected("GENERATED_FINALIZER_POLICY_CHANGED")
        bridge = session.bridge
        with bridge.job(job_binding(job)):
            with session.native_job_budget(job["job_id"], action.native_reservation,
                    seconds=max(.001, _deadline(store.load_approved_batch(action.run_id))-time.time())) as budget:
                _parent_table(bridge.database)
                with bridge.database.transaction() as db:
                    prior = db.execute("SELECT 1 FROM generated_finalizer_parents WHERE job_id=?", (job["job_id"],)).fetchone()
                    if prior:
                        raise EvidenceRejected("GENERATED_FINALIZER_PARENT_OBSERVE_ONLY")
                    initial = {"contract": "generated_finalizer_parent_v1", "job_id": job["job_id"],
                        "selection": selection, "grant_sha256": digest(grant), "state": "running"}
                    db.execute("INSERT INTO generated_finalizer_parents VALUES(?,?,'running',?,?)",
                        (job["job_id"], digest(selection), canonical_bytes(initial), sign_mapping(initial, bridge.secret)))
                result, reopened = None, None
                try:
                    # No SDK call, file copy, or import before installed source admission.
                    source = _source(session, job["request"]["profile_id"], selection)
                    from ..generated_project_reopen import require_reopen_contract
                    require_reopen_contract(session)
                    stages = NativeGarmentStages(session, job_id=job["job_id"],
                        plan_sha256=digest(selection), record={}, cancel=job.get("cancel") or (lambda: False))
                    with session.writer({}) as lease:
                        scene = returned(stages.call(("finalizer", "fresh_scene"), session.operation("scene_info")))
                        if (type(scene) is not dict or type(scene.get("project_path")) is not str
                                or type(scene.get("pattern_count")) is not int or scene["pattern_count"] != 0):
                            raise EvidenceRejected("GENERATED_FINALIZER_CURRENT_FRESH_DOCUMENT_UNOBSERVED")
                        session.bind_document_path(scene["project_path"])
                        if selection["initial_document"] != {"document_id": session.document_id, "generation": session.document_generation}:
                            raise EvidenceRejected("GENERATED_FINALIZER_CURRENT_DOCUMENT_CHANGED")
                        reopened = reopen_selected_project(session, stages, lease, selection, grant)
                        observed = source.collect(session, stages, selection, reopened)
                        from ..scene.snapshots import ObservedSnapshot
                        if type(observed) is not ObservedSnapshot or observed.source is not session:
                            raise EvidenceRejected("GENERATED_FINALIZER_FULL_SEMANTIC_READBACK_REQUIRED")
                        result = {"status": "unverified", "effect_state": "applied",
                            "reason_code": "GENERATED_FINALIZER_REQUESTED_FORMAT_DELIVERY_UNAVAILABLE",
                            "semantic_source_sha256": digest(observed.value), "reopen": reopened}
                except Exception as error:
                    with bridge.database.connection() as db:
                        opened = db.execute("SELECT state FROM generated_selected_reopens WHERE job_id=?", (job["job_id"],)).fetchone() if _has_table(bridge.database, "generated_selected_reopens") else None
                    unknown = bool(getattr(error, "native_outcome_unknown", False)) or (opened is not None and opened[0] in {"unknown", "admitted"})
                    applied = opened is not None and opened[0] == "reopened_pending_semantics"
                    result = {"status": "unknown_outcome" if unknown else "unverified" if applied else "precondition_failed",
                        "effect_state": "unknown" if unknown else "applied" if applied else "none", "reason_code": str(error)}
                    if reopened is not None:
                        result["reopen"] = reopened
                accounting = budget.reconcile()
                result["native_call_budget"] = accounting
                payload = {**initial, "state": "settled", "result": result}
                with bridge.database.transaction() as db:
                    db.execute("UPDATE generated_finalizer_parents SET state='settled',payload_json=?,signature=? WHERE job_id=? AND state='running'",
                        (canonical_bytes(payload), sign_mapping(payload, bridge.secret), job["job_id"]))
                return result
    finally:
        runtime.close()


def _has_table(database, name):
    with database.connection() as db:
        return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def authenticate_finalizer_terminal(store, action, raw):
    """Reauthenticate terminal parent and SDK counter; not full delivery evidence."""
    from ..security import verify_mapping
    from ..native_generated_candidates import _native_terminal
    child = store.child_job(action.action_id)
    if child is None or canonical_bytes(child) != canonical_bytes(raw) or child["state"] not in {"completed", "failed", "unknown"}:
        raise EvidenceRejected("GENERATED_FINALIZER_TERMINAL_CHILD_REQUIRED")
    from ..bootstrap import create_v3_runtime
    from ..generated_project_reopen import selected_reopen_binding
    selection = selected_reopen_binding(store, action)
    if (child["kind"] != KIND or child["request"]["run_id"] != action.run_id
            or child["request"]["finalize_action_id"] != action.action_id
            or any(child["request"][key] != selection["native_runtime"][key]
                for key in ("deployment", "runtime_root", "native_contract_request_id"))):
        raise EvidenceRejected("GENERATED_FINALIZER_DURABLE_CHILD_CHANGED")
    # Terminal reauthentication also works after the disposable process exits.
    # It never bootstraps a new SDK session or requires a live launch marker.
    runtime = create_v3_runtime(Path(child["request"]["deployment"]), allow_local_edits=False)
    try:
        bridge = runtime.bridge
        if Path(bridge.root).resolve() != Path(selection["native_runtime"]["runtime_root"]).resolve() or Path(bridge.authority_root).resolve() != store.jobs.root.resolve():
            raise EvidenceRejected("GENERATED_FINALIZER_TERMINAL_RUNTIME_CHANGED")
        with bridge.database.connection() as db:
            row = db.execute("SELECT * FROM generated_finalizer_parents WHERE job_id=?", (child["job_id"],)).fetchone()
        payload = loads(bytes(row["payload_json"])) if row else None
        if (row is None or row["state"] != "settled" or not verify_mapping({**payload, "signature": row["signature"]}, bridge.secret)
                or canonical_bytes(payload["selection"]) != canonical_bytes(selection)
                or canonical_bytes(payload["result"]) != canonical_bytes(child.get("result"))):
            raise EvidenceRejected("GENERATED_FINALIZER_TERMINAL_JOURNAL_CHANGED")
        terminal = _native_terminal(bridge, child["job_id"], selection["worker_instance"], action.native_reservation)
        source = {"producer": "run_generated_finalizer_job", "job_id": child["job_id"],
            "native_runtime": selection["native_runtime"], "generated_scope": selection["worker_scope"],
            "native_terminal": terminal, "terminal_ref": "native-parent:"+child["job_id"]+":"+digest(terminal),
            "selection_sha256": digest(selection), "result": payload["result"]}
        if payload["result"].get("effect_state") == "applied":
            with bridge.database.connection() as db:
                reopened = db.execute("SELECT * FROM generated_selected_reopens WHERE job_id=? AND action_id=?",
                    (child["job_id"], action.action_id)).fetchone()
            if (reopened is None or reopened["state"] != "reopened_pending_semantics"
                    or loads(bytes(reopened["payload_json"]))["selection"] != selection
                    or canonical_bytes(loads(bytes(reopened["result_json"]))) != canonical_bytes(payload["result"].get("reopen"))):
                raise EvidenceRejected("GENERATED_FINALIZER_REOPEN_TERMINAL_UNCONFIRMED")
            source["reopened_project_receipt_ref"] = "generated-selected-reopen:"+action.action_id+":"+digest(loads(bytes(reopened["result_json"])))
        return source
    finally:
        runtime.close()


def authenticate_generated_finalizer(store, action, raw):
    source = authenticate_finalizer_terminal(store, action, raw)
    from ..generated_store import _decode
    encoded = source["result"].get("final_evidence")
    if not encoded:
        evidence = _source_unavailable_evidence(action, source)
    else:
        evidence = FinalEvidence(**_decode(encoded))
    if type(evidence) is not FinalEvidence or evidence.terminal_settlement_ref != source["terminal_ref"]:
        raise EvidenceRejected("GENERATED_FINALIZER_FULL_SEMANTIC_READBACK_REQUIRED")
    store.seal_source_receipt(action, evidence, source)
    return evidence


def _source_unavailable_evidence(action, source):
    """Project only an already authenticated, known terminal source gap."""
    result = source["result"]
    gaps = {"GENERATED_FINALIZER_SEMANTIC_SOURCE_UNAVAILABLE",
        "GENERATED_FINALIZER_SEMANTIC_SOURCE_UNQUALIFIED",
        "GENERATED_FINALIZER_REOPEN_READBACK_CONTRACT_UNAVAILABLE",
        "GENERATED_FINALIZER_FULL_SEMANTIC_READBACK_REQUIRED",
        "GENERATED_FINALIZER_REQUESTED_FORMAT_DELIVERY_UNAVAILABLE"}
    if (result.get("reason_code") not in gaps
            or (result.get("status"), result.get("effect_state")) not in {
                ("precondition_failed", "none"), ("unverified", "applied")}
            or (result.get("effect_state") == "applied" and not source.get("reopened_project_receipt_ref"))):
        raise EvidenceRejected("GENERATED_FINALIZER_FULL_SEMANTIC_READBACK_REQUIRED")
    args = loads(action.arguments_json)
    return FinalEvidence(worker_id=args["worker_id"], selected_candidate_id=args["candidate_id"],
        selected_project_sha256=args["project_sha256"],
        reopened_project_receipt_ref=source.get("reopened_project_receipt_ref", ""),
        generated_semantics_receipt_ref="", final_garment_quality_passed=False,
        final_output_quality_passed=False, final_quality_manifest_ref="",
        delivery_manifests={}, consumer_comparison_refs={},
        terminal_settlement_ref=source["terminal_ref"], outcome="source_unavailable")
