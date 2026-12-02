"""Real queued verifier parent; reopening alone never yields FinalEvidence."""

import time
from abc import ABC, abstractmethod
from contextlib import closing
from pathlib import Path

from ..generated_candidates import EvidenceRejected, FinalEvidence
from ..generated_store import GeneratedCandidateStore, _deadline
from ..shared.codec import canonical_bytes, digest, loads
from ..workorder.generated_finalizer_policy import KIND, issue_policy

FIELDS = {
    "run_id",
    "finalize_action_id",
    "profile_id",
    "deployment",
    "runtime_root",
    "native_contract_request_id",
    "generated_output_plan",
    "generated_output_plan_sha256",
}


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
        """Return same-session current catalogue, semantic and quality readback."""

    @abstractmethod
    def prepare_outputs(self, session, selection): ...

    @abstractmethod
    def semantic_operations(self, session, selection): ...

    def observation_operations(self, session, selection):
        return ()

    @abstractmethod
    def delivery_adapters(self, session, selection, observed): ...

    @abstractmethod
    def authenticate_collected(self, session, selection, retained, stages_receipts): ...


def _prepared(session, selection, profile_id):
    from ..generated_delivery_completion import (
        bind_observation_operations,
        bind_semantic_reads,
        unavailable_outputs,
    )

    try:
        source = _source(session, profile_id, selection)
        prepared = source.prepare_outputs(session, selection)
        prepared = bind_semantic_reads(
            prepared, source.semantic_operations(session, selection), session.bridge.bindings
        )
        return bind_observation_operations(
            prepared, source.observation_operations(session, selection), session.bridge.bindings
        )
    except (ValueError, OSError, KeyError) as error:
        return unavailable_outputs(selection, str(error))


def _batch_store(jobs, run_id):
    # The original approval secret is independent of the fresh verifier root.
    with closing(jobs.connect()) as db:
        row = db.execute(
            "SELECT record_json FROM generated_batches WHERE run_id=?", (run_id,)
        ).fetchone()
    if row is None:
        raise EvidenceRejected("GENERATED_FINALIZER_APPROVED_BATCH_REQUIRED")
    root = loads(bytes(row["record_json"]))["approval_root"]
    store = GeneratedCandidateStore(jobs, approval_root=root)
    store.load_approved_batch(run_id)  # Authenticate the retained original record.
    return store


def _open(job, jobs):
    from ..bootstrap import create_v3_runtime
    from ..generated_project_reopen import selected_reopen_binding
    from ..native_runtime import NativeSession
    from ..shared.bootstrap import bootstrap_probe
    from ..shared.protocol import InstanceIdentity

    request = job["request"]
    if (
        type(request) is not dict
        or set(request) != FIELDS
        or any(type(v) is not str or not v for v in request.values())
    ):
        raise EvidenceRejected("GENERATED_FINALIZER_REQUEST_INVALID")
    store = _batch_store(jobs, request["run_id"])
    action = store.action(request["finalize_action_id"])
    child = store.child_job(action.action_id)
    if (
        child is None
        or child["job_id"] != job["job_id"]
        or child["kind"] != KIND
        or canonical_bytes(child["request"]) != canonical_bytes(request)
    ):
        raise EvidenceRejected("GENERATED_FINALIZER_DURABLE_CHILD_REQUIRED")
    selection = selected_reopen_binding(store, action)
    if any(
        request[k] != selection["native_runtime"][k]
        for k in ("deployment", "runtime_root", "native_contract_request_id")
    ):
        raise EvidenceRejected("GENERATED_FINALIZER_ACQUIRED_RUNTIME_CHANGED")
    runtime = create_v3_runtime(Path(request["deployment"]), allow_local_edits=False)
    try:
        bridge = runtime.bridge
        if (
            bridge.profile_version != 3
            or Path(bridge.authority_root).resolve() != jobs.root.resolve()
            or Path(request["runtime_root"]).resolve() != Path(bridge.root).resolve()
        ):
            raise EvidenceRejected("GENERATED_FINALIZER_RUNTIME_ROOT_CHANGED")
        identity = selection["worker_instance"]
        bootstrap = bootstrap_probe(
            bridge.deployment["sidecar_path"],
            pid=identity["pid"],
            wrapper_path=bridge.deployment["wrapper_path"],
            bundle_id=bridge.deployment["bundle_id"],
            expected_wrapper_sha256=bridge.deployment["wrapper_sha256"],
            expected_instance=identity,
        )
        session = NativeSession(
            bridge, InstanceIdentity.from_mapping(bootstrap["instance"]), bootstrap
        )
        bridge._sessions[identity["pid"]] = session
        session.authenticate_native_budget_contract(request["native_contract_request_id"])
        from ..contracts import runtime_fingerprint
        from ..generated_delivery_completion import validate_output_plan

        plan = validate_output_plan(
            request["generated_output_plan"],
            request["generated_output_plan_sha256"],
            selection,
            native_bindings=bridge.bindings,
            runtime_fingerprint=runtime_fingerprint(session._runtime_snapshot),
        )
        if (
            plan["status"] == "ready"
            and _prepared(session, selection, request["profile_id"]).plan_json
            != request["generated_output_plan"]
        ):
            raise EvidenceRejected("GENERATED_FINAL_OUTPUT_PLAN_INSTALLED_SOURCE_CHANGED")
        return runtime, session, store, action, selection
    except BaseException:
        runtime.close()
        raise


def submit_generated_finalizer(action, store, profile_id):
    from ..generated_project_reopen import selected_reopen_binding

    store._same_action(action)
    existing = store.child_job(action.action_id)
    if existing is not None:
        if existing["kind"] != KIND or existing["request"]["profile_id"] != profile_id:
            raise EvidenceRejected("GENERATED_FINALIZER_CHILD_IDENTITY_CONFLICT")
        return existing  # No mutable configuration regeneration on resume.
    selection = selected_reopen_binding(store, action)
    from ..bootstrap import create_v3_runtime
    from ..native_runtime import NativeSession
    from ..shared.bootstrap import bootstrap_probe
    from ..shared.protocol import InstanceIdentity

    runtime = create_v3_runtime(
        Path(selection["native_runtime"]["deployment"]), allow_local_edits=False
    )
    try:
        bridge, identity = runtime.bridge, selection["worker_instance"]
        if (
            Path(bridge.root).resolve()
            != Path(selection["native_runtime"]["runtime_root"]).resolve()
            or Path(bridge.authority_root).resolve() != store.jobs.root.resolve()
        ):
            raise EvidenceRejected("GENERATED_FINALIZER_RUNTIME_ROOT_CHANGED")
        bootstrap = bootstrap_probe(
            bridge.deployment["sidecar_path"],
            pid=identity["pid"],
            wrapper_path=bridge.deployment["wrapper_path"],
            bundle_id=bridge.deployment["bundle_id"],
            expected_wrapper_sha256=bridge.deployment["wrapper_sha256"],
            expected_instance=identity,
        )
        session = NativeSession(bridge, InstanceIdentity.from_mapping(identity), bootstrap)
        session.authenticate_native_budget_contract(
            selection["native_runtime"]["native_contract_request_id"]
        )
        prepared = _prepared(session, selection, profile_id)
        return store.submit_finalizer(
            action,
            {
                "run_id": action.run_id,
                "finalize_action_id": action.action_id,
                "profile_id": profile_id,
                **selection["native_runtime"],
                "generated_output_plan": prepared.plan_json,
                "generated_output_plan_sha256": digest(prepared.plan()),
            },
        )
    finally:
        runtime.close()


def resolve_generated_finalizer_policy(job, *, store):
    runtime, session, generated, action, selection = _open(job, store)
    try:
        return issue_policy(
            job,
            session=session,
            selection=selection,
            approval=generated.approval_receipt(action.run_id),
        )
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
    from ..fabric_checkpoint import returned
    from ..generated_delivery_completion import (
        execute_delivery,
        finish_delivery_files,
        update_parent,
    )
    from ..generated_project_reopen import reopen_selected_project
    from ..native_garment_stages import NativeGarmentStages
    from ..security import sign_mapping
    from .worker import job_binding

    runtime, session, store, action, selection = _open(job, job["_store"])
    try:
        grant = issue_policy(
            job,
            session=session,
            selection=selection,
            approval=store.approval_receipt(action.run_id),
        ).as_dict()
        if canonical_bytes(grant) != canonical_bytes(job["policy"]):
            raise EvidenceRejected("GENERATED_FINALIZER_POLICY_CHANGED")
        bridge = session.bridge
        with (
            bridge.job(job_binding(job)),
            session.native_job_budget(
                job["job_id"],
                action.native_reservation,
                seconds=max(
                    0.001, _deadline(store.load_approved_batch(action.run_id)) - time.time()
                ),
            ) as budget,
        ):
            _parent_table(bridge.database)
            with bridge.database.transaction() as db:
                prior = db.execute(
                    "SELECT 1 FROM generated_finalizer_parents WHERE job_id=?", (job["job_id"],)
                ).fetchone()
                if prior:
                    raise EvidenceRejected("GENERATED_FINALIZER_PARENT_OBSERVE_ONLY")
                initial = {
                    "contract": "generated_finalizer_parent_v1",
                    "job_id": job["job_id"],
                    "selection": selection,
                    "grant_sha256": digest(grant),
                    "state": "running",
                    "policy_grant": grant,
                    "bootstrap": session.bootstrap,
                    "output_plan_sha256": grant["generated_output_plan_sha256"],
                }
                db.execute(
                    "INSERT INTO generated_finalizer_parents VALUES(?,?,'running',?,?)",
                    (
                        job["job_id"],
                        digest(selection),
                        canonical_bytes(initial),
                        sign_mapping(initial, bridge.secret),
                    ),
                )
            result, reopened = None, None
            try:
                # No SDK call, file copy, or import before installed source admission.
                source = _source(session, job["request"]["profile_id"], selection)
                if grant["generated_output_plan"]["status"] != "ready":
                    raise EvidenceRejected("GENERATED_FINALIZER_OUTPUT_SOURCE_UNAVAILABLE")
                prepared = _prepared(session, selection, job["request"]["profile_id"])
                if prepared.plan_json != job["request"]["generated_output_plan"]:
                    raise EvidenceRejected("GENERATED_FINAL_OUTPUT_PLAN_INSTALLED_SOURCE_CHANGED")
                from ..generated_project_reopen import require_reopen_contract

                require_reopen_contract(session)
                stages = NativeGarmentStages(
                    session,
                    job_id=job["job_id"],
                    plan_sha256=digest(selection),
                    record={},
                    cancel=job.get("cancel") or (lambda: False),
                )
                with session.writer({}) as lease:
                    scene = returned(
                        stages.call(("finalizer", "fresh_scene"), session.operation("scene_info"))
                    )
                    if (
                        type(scene) is not dict
                        or type(scene.get("project_path")) is not str
                        or type(scene.get("pattern_count")) is not int
                        or scene["pattern_count"] != 0
                    ):
                        raise EvidenceRejected(
                            "GENERATED_FINALIZER_CURRENT_FRESH_DOCUMENT_UNOBSERVED"
                        )
                    session.bind_document_path(scene["project_path"])
                    if selection["initial_document"] != {
                        "document_id": session.document_id,
                        "generation": session.document_generation,
                    }:
                        raise EvidenceRejected("GENERATED_FINALIZER_CURRENT_DOCUMENT_CHANGED")
                    reopened = reopen_selected_project(session, stages, lease, selection, grant)
                    observed = source.collect(session, stages, selection, reopened)
                    from ..scene.snapshots import ObservedSnapshot

                    if type(observed) is not ObservedSnapshot or observed.source is not session:
                        raise EvidenceRejected(
                            "GENERATED_FINALIZER_FULL_SEMANTIC_READBACK_REQUIRED"
                        )
                    delivery = execute_delivery(
                        session,
                        stages,
                        lease,
                        selection,
                        prepared,
                        observed,
                        source=source,
                        grant=grant,
                        timeout=budget.remaining_seconds,
                    )
                    delivery = finish_delivery_files(selection, prepared, delivery, reopened)
                    result = {
                        "status": "completed" if delivery["outcome"] == "verified" else "blocked",
                        "effect_state": "applied",
                        "postcondition_state": "passed",
                        "native_started": True,
                        "reason_code": None
                        if delivery["outcome"] == "verified"
                        else "GENERATED_FINAL_QUALITY_FAILED"
                        if delivery["outcome"] == "quality_failed"
                        else "GENERATED_FINALIZER_FULL_SEMANTIC_READBACK_REQUIRED",
                        "semantic_source_sha256": digest(observed.value),
                        "reopen": reopened,
                        "generated_delivery": delivery,
                    }
            except Exception as error:
                with bridge.database.connection() as db:
                    opened = (
                        db.execute(
                            "SELECT state FROM generated_selected_reopens WHERE job_id=?",
                            (job["job_id"],),
                        ).fetchone()
                        if _has_table(bridge.database, "generated_selected_reopens")
                        else None
                    )
                unknown = bool(getattr(error, "native_outcome_unknown", False)) or (
                    opened is not None and opened[0] in {"unknown", "admitted"}
                )
                applied = opened is not None and opened[0] == "reopened_pending_semantics"
                result = {
                    "status": "unknown_outcome"
                    if unknown
                    else "unverified"
                    if applied
                    else "precondition_failed",
                    "effect_state": "unknown" if unknown else "applied" if applied else "none",
                    "reason_code": str(error),
                }
                if reopened is not None:
                    result["reopen"] = reopened
            accounting = budget.reconcile()
            result["native_call_budget"] = accounting

            def finish(payload):
                delivery = payload.get("delivery", {})
                external_unknown = delivery.get("external_outcome") == "unknown" or any(
                    row.get("state") in {"entering", "unknown"}
                    or row.get("consumer", {}).get("state") in {"entering", "unknown"}
                    for row in delivery.get("outputs", {}).values()
                )
                if external_unknown:
                    result.update(
                        status="unknown_outcome",
                        effect_state="unknown",
                        reason_code="GENERATED_FINAL_EXPORT_OR_CONSUMER_UNKNOWN_OBSERVE_ONLY",
                    )
                payload.update(state="settled", result=result)

            update_parent(session, grant, finish)  # Preserve committed export/consumer progress.
            return result
    finally:
        runtime.close()


def _has_table(database, name):
    with database.connection() as db:
        return (
            db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
            ).fetchone()
            is not None
        )


def authenticate_finalizer_terminal(store, action, raw):
    """Reauthenticate terminal parent and SDK counter; not full delivery evidence."""
    from ..native_generated_candidates import _native_terminal
    from ..security import verify_mapping

    child = store.child_job(action.action_id)
    if (
        child is None
        or canonical_bytes(child) != canonical_bytes(raw)
        or child["state"] not in {"completed", "failed", "unknown"}
    ):
        raise EvidenceRejected("GENERATED_FINALIZER_TERMINAL_CHILD_REQUIRED")
    from ..bootstrap import create_v3_runtime
    from ..generated_project_reopen import selected_reopen_binding

    selection = selected_reopen_binding(store, action)
    if (
        child["kind"] != KIND
        or child["request"]["run_id"] != action.run_id
        or child["request"]["finalize_action_id"] != action.action_id
        or any(
            child["request"][key] != selection["native_runtime"][key]
            for key in ("deployment", "runtime_root", "native_contract_request_id")
        )
    ):
        raise EvidenceRejected("GENERATED_FINALIZER_DURABLE_CHILD_CHANGED")
    # Terminal reauthentication also works after the disposable process exits.
    # It never bootstraps a new SDK session or requires a live launch marker.
    runtime = create_v3_runtime(Path(child["request"]["deployment"]), allow_local_edits=False)
    try:
        bridge = runtime.bridge
        if (
            Path(bridge.root).resolve()
            != Path(selection["native_runtime"]["runtime_root"]).resolve()
            or Path(bridge.authority_root).resolve() != store.jobs.root.resolve()
        ):
            raise EvidenceRejected("GENERATED_FINALIZER_TERMINAL_RUNTIME_CHANGED")
        with bridge.database.connection() as db:
            row = db.execute(
                "SELECT * FROM generated_finalizer_parents WHERE job_id=?", (child["job_id"],)
            ).fetchone()
        payload = loads(bytes(row["payload_json"])) if row else None
        if (
            row is None
            or row["state"] != "settled"
            or not verify_mapping({**payload, "signature": row["signature"]}, bridge.secret)
            or canonical_bytes(payload["selection"]) != canonical_bytes(selection)
            or canonical_bytes(payload["result"]) != canonical_bytes(child.get("result"))
        ):
            raise EvidenceRejected("GENERATED_FINALIZER_TERMINAL_JOURNAL_CHANGED")
        terminal = _native_terminal(
            bridge, child["job_id"], selection["worker_instance"], action.native_reservation
        )
        source = {
            "producer": "run_generated_finalizer_job",
            "job_id": child["job_id"],
            "native_runtime": selection["native_runtime"],
            "generated_scope": selection["worker_scope"],
            "native_terminal": terminal,
            "terminal_ref": "native-parent:" + child["job_id"] + ":" + digest(terminal),
            "selection_sha256": digest(selection),
            "result": payload["result"],
            "parent_record": payload,
        }
        if payload["result"].get("effect_state") == "applied":
            with bridge.database.connection() as db:
                reopened = db.execute(
                    "SELECT * FROM generated_selected_reopens WHERE job_id=? AND action_id=?",
                    (child["job_id"], action.action_id),
                ).fetchone()
            if (
                reopened is None
                or reopened["state"] != "reopened_pending_semantics"
                or loads(bytes(reopened["payload_json"]))["selection"] != selection
                or canonical_bytes(loads(bytes(reopened["result_json"])))
                != canonical_bytes(payload["result"].get("reopen"))
            ):
                raise EvidenceRejected("GENERATED_FINALIZER_REOPEN_TERMINAL_UNCONFIRMED")
            source["reopened_project_receipt_ref"] = (
                "generated-selected-reopen:"
                + action.action_id
                + ":"
                + digest(loads(bytes(reopened["result_json"])))
            )
        return source
    finally:
        runtime.close()


def authenticate_generated_finalizer(store, action, raw):
    child = store.child_job(action.action_id)
    if child is None or child["state"] in {"queued", "running", "submitting"}:
        return None
    if canonical_bytes(child) != canonical_bytes(raw):
        if (
            type(raw) is dict
            and child.get("job_id") == raw.get("job_id")
            and child.get("kind") == raw.get("kind")
            and canonical_bytes(child.get("request")) == canonical_bytes(raw.get("request"))
        ):
            return None  # Same immutable child advanced after the caller observed it.
        raise EvidenceRejected("GENERATED_FINALIZER_DURABLE_CHILD_CHANGED")
    if child["state"] == "unknown":
        from ..generated_finalizer_resume import recover_known_finalizer

        if recover_known_finalizer(store, action, child):
            child = store.child_job(action.action_id)
            raw = child
        else:
            return None
    if (child.get("result") or {}).get("effect_state") == "unknown":
        return None
    source = authenticate_finalizer_terminal(store, action, raw)
    if source["result"].get("generated_delivery") is not None:
        from ..generated_delivery_completion import (
            authenticate_delivery,
            failed_delivery_evidence,
            project_verified_delivery,
        )
        from ..generated_project_reopen import selected_reopen_binding

        selection = selected_reopen_binding(store, action)
        delivery = authenticate_delivery(store, action, source)
        projected = {
            **delivery,
            "selection_sha256": digest(selection),
            "finalize_action_id": action.action_id,
            "parent_job_id": source["job_id"],
            "terminal_ref": source["terminal_ref"],
            "selected_project_sha256": selection["selected_project_sha256"],
            "reopened_project_receipt_ref": source["reopened_project_receipt_ref"],
            "expected_features_sha256": source["parent_record"]["delivery"]["collected"][
                "expected_features_sha256"
            ],
        }
        evidence = (
            project_verified_delivery(action, selection, source, authenticated_delivery=projected)
            if delivery["outcome"] == "verified"
            else failed_delivery_evidence(action, selection, source, delivery)
        )
    else:
        evidence = _source_unavailable_evidence(action, source)
    if (
        type(evidence) is not FinalEvidence
        or evidence.terminal_settlement_ref != source["terminal_ref"]
    ):
        raise EvidenceRejected("GENERATED_FINALIZER_FULL_SEMANTIC_READBACK_REQUIRED")
    store.seal_source_receipt(action, evidence, source)
    return evidence


def _source_unavailable_evidence(action, source):
    """Project only an already authenticated, known terminal source gap."""
    result = source["result"]
    gaps = {
        "GENERATED_FINALIZER_SEMANTIC_SOURCE_UNAVAILABLE",
        "GENERATED_FINALIZER_SEMANTIC_SOURCE_UNQUALIFIED",
        "GENERATED_FINALIZER_REOPEN_READBACK_CONTRACT_UNAVAILABLE",
        "GENERATED_FINALIZER_FULL_SEMANTIC_READBACK_REQUIRED",
        "GENERATED_FINALIZER_OUTPUT_SOURCE_UNAVAILABLE",
        "GENERATED_FINALIZER_REQUESTED_FORMAT_DELIVERY_UNAVAILABLE",
    }
    if (
        result.get("reason_code") not in gaps
        or (result.get("status"), result.get("effect_state"))
        not in {("precondition_failed", "none"), ("unverified", "applied"), ("blocked", "applied")}
        or (
            result.get("effect_state") == "applied"
            and not source.get("reopened_project_receipt_ref")
        )
    ):
        raise EvidenceRejected("GENERATED_FINALIZER_FULL_SEMANTIC_READBACK_REQUIRED")
    args = loads(action.arguments_json)
    return FinalEvidence(
        worker_id=args["worker_id"],
        selected_candidate_id=args["candidate_id"],
        selected_project_sha256=args["project_sha256"],
        reopened_project_receipt_ref=source.get("reopened_project_receipt_ref", ""),
        generated_semantics_receipt_ref="",
        final_garment_quality_passed=False,
        final_output_quality_passed=False,
        final_quality_manifest_ref="",
        delivery_manifests={},
        consumer_comparison_refs={},
        terminal_settlement_ref=source["terminal_ref"],
        outcome="source_unavailable",
    )
