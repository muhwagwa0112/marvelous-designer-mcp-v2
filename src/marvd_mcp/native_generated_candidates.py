"""Installed batch entry and real broker child generation for disposable workers.

Fresh-document acquisition, fencing/revocation and editable semantic reopening
are installed host sources. Missing sources fail before the first batch action.
"""

from dataclasses import dataclass
from pathlib import Path

from .generated_candidates import (
    ActionKind,
    CandidateEvidence,
    EvidenceRejected,
    Progress,
    advance_generated_batch,
)
from .generated_store import GeneratedCandidateStore
from .shared.codec import canonical_bytes, digest, loads


def _require(value, reason):
    if not value:
        raise EvidenceRejected(reason)


class RetainedGeneratedCandidateRequestFactory:
    """Read the acquisition producer's already prepared immutable request.

    Preparation/discovery belongs to the acquired worker action's reservation.
    Generating a child performs no extra SDK discovery outside its own counter.
    """

    def __call__(self, action, store):
        args = loads(action.arguments_json)
        acquired_id = store.action_identity(
            action.run_id, "candidate/" + args["candidate_id"] + "/acquire"
        )
        acquired = store.verified_result(acquired_id)
        receipt = store.source_receipt(acquired_id)
        _require(
            acquired is not None
            and acquired.worker_id == args["worker_id"]
            and acquired.scope_sha256 == args["worker_scope_sha256"]
            and receipt is not None,
            "GENERATED_ACQUISITION_PREPARED_PLAN_REQUIRED",
        )
        request = receipt["source"].get("native_garment_request")
        _require(
            type(request) is dict and request.get("intent_id") == action.intent_id,
            "GENERATED_ACQUISITION_PREPARED_REQUEST_UNAVAILABLE",
        )
        return request


@dataclass(frozen=True)
class InstalledGeneratedCandidateRoute:
    profile_id: str
    candidate_request_factory: object = None
    lifecycle: object = None
    delivery: object = None

    def source_gaps(self):
        gaps = []
        if type(self.candidate_request_factory) is not RetainedGeneratedCandidateRequestFactory:
            gaps.append("GENERATED_CANDIDATE_REQUEST_SOURCE_UNAVAILABLE")
        for source, required, reason in (
            (
                self.lifecycle,
                ("preflight", "acquire", "observe", "authenticate", "recheck_cached"),
                "GENERATED_FRESH_DOCUMENT_ACQUISITION_SOURCE_UNAVAILABLE",
            ),
            (
                self.delivery,
                ("preflight", "finalize", "observe", "authenticate", "recheck_cached"),
                "GENERATED_SELECTED_PROJECT_SEMANTIC_REOPEN_SOURCE_UNAVAILABLE",
            ),
        ):
            if source is None or any(
                not callable(getattr(source, name, None)) for name in required
            ):
                gaps.append(reason)
        return gaps


class NativeGeneratedCandidatePorts:
    def __init__(self, store, route):
        _require(
            type(store) is GeneratedCandidateStore
            and type(route) is InstalledGeneratedCandidateRoute,
            "GENERATED_INSTALLED_ROUTE_REQUIRED",
        )
        self.store, self.route = store, route

    def acquire(self, action):
        self.route.lifecycle.acquire(action, self.store)

    def retire(self, action):
        from .generated_worker_lifecycle import GeneratedWorkerDisposition

        GeneratedWorkerDisposition(self.store).dispatch(action)

    def abandon(self, action):
        from .generated_worker_lifecycle import GeneratedWorkerDisposition

        GeneratedWorkerDisposition(self.store).dispatch(action)

    def finalize(self, action):
        from .broker.generated_finalizer import submit_generated_finalizer

        submit_generated_finalizer(action, self.store, profile_id=self.route.profile_id)

    def generate(self, action):
        from .broker.garment import admit_native_garment_request

        # The installed factory observes/prepares the real worker plan and uses
        # the ordinary approval machinery. It cannot replace broker admission.
        request = self.route.candidate_request_factory(action, self.store)
        _require(
            type(request) is dict and request.get("intent_id") == action.intent_id,
            "GENERATED_CANDIDATE_REQUEST_SOURCE_CHANGED",
        )
        admitted = admit_native_garment_request(request, store=self.store.jobs)
        child = self.store.child_job(action.action_id)
        _require(
            child is not None and admitted["job_id"] == child["job_id"],
            "GENERATED_CANDIDATE_CHILD_BINDING_MISSING",
        )

    def observe(self, action):
        if action.kind in {ActionKind.GENERATE, ActionKind.FINALIZE}:
            return self.store.child_job(action.action_id)
        if action.kind in {ActionKind.RETIRE, ActionKind.ABANDON}:
            from .generated_worker_lifecycle import GeneratedWorkerDisposition

            return GeneratedWorkerDisposition(self.store).observe(action)
        source = self.route.delivery if action.kind is ActionKind.FINALIZE else self.route.lifecycle
        return source.observe(action, self.store)


class NativeGeneratedReceiptVerifier:
    def __init__(self, store, route):
        self.store, self.route = store, route

    def require_approved_batch(self, plan):
        _require(
            self.store.load_approved_batch(plan.run_id) == plan, "GENERATED_APPROVED_BATCH_CHANGED"
        )

    def authenticate(self, action, raw):
        if action.kind is ActionKind.GENERATE:
            return authenticate_generated_child(self.store, action, raw)
        if action.kind is ActionKind.FINALIZE:
            from .broker.generated_finalizer import authenticate_generated_finalizer

            return authenticate_generated_finalizer(self.store, action, raw)
        if action.kind in {ActionKind.RETIRE, ActionKind.ABANDON}:
            from .generated_worker_lifecycle import GeneratedWorkerDisposition

            return GeneratedWorkerDisposition(self.store).authenticate(action, raw)
        source = self.route.delivery if action.kind is ActionKind.FINALIZE else self.route.lifecycle
        return source.authenticate(action, raw, self.store)

    def recheck_cached(self, action, evidence):
        if action.kind is ActionKind.GENERATE:
            current = authenticate_generated_child(
                self.store, action, self.store.child_job(action.action_id)
            )
            _require(current == evidence, "GENERATED_CACHED_NATIVE_CHILD_CHANGED")
            return
        if action.kind is ActionKind.FINALIZE:
            from .broker.generated_finalizer import authenticate_generated_finalizer

            current = authenticate_generated_finalizer(
                self.store, action, self.store.child_job(action.action_id)
            )
            _require(current == evidence, "GENERATED_CACHED_FINALIZER_CHANGED")
            return
        if action.kind in {ActionKind.RETIRE, ActionKind.ABANDON}:
            from .generated_worker_lifecycle import GeneratedWorkerDisposition

            disposition = GeneratedWorkerDisposition(self.store)
            _require(
                disposition.authenticate(action, disposition.observe(action)) == evidence,
                "GENERATED_CACHED_DISPOSITION_CHANGED",
            )
            return
        source = self.route.delivery if action.kind is ActionKind.FINALIZE else self.route.lifecycle
        source.recheck_cached(action, evidence, self.store)

    def unknown_action_observed(self, action, raw):
        if action.kind in {ActionKind.GENERATE, ActionKind.FINALIZE}:
            return type(raw) is dict and (
                raw.get("state") == "unknown"
                or (raw.get("result") or {}).get("effect_state") == "unknown"
            )
        # Only an actual installed source observation can authorize disposal.
        # A thrown exception by itself is not observed native uncertainty.
        method = getattr(self.route.lifecycle, "unknown_action_observed", None)
        return bool(method(action, raw, self.store)) if callable(method) else False

    def permit_unknown_disposal(self, plan, worker, unresolved_action_id):
        from .generated_worker_lifecycle import GeneratedWorkerDisposition

        return GeneratedWorkerDisposition(self.store).permit_unknown_disposal(
            plan, worker, unresolved_action_id
        )


def advance_native_generated_batch(bridge, run_id, *, profile_id):
    """Internal installed entry; a JSON profile cannot install executable ports."""
    from .broker.store import JobStore

    routes = bridge.observation_adapters.get("native_generated_candidate_routes_v1", {})
    if type(routes) is not dict or any(
        type(v) is not InstalledGeneratedCandidateRoute or k != v.profile_id
        for k, v in routes.items()
    ):
        return Progress("blocked", "GENERATED_INSTALLED_ROUTE_REGISTRY_INVALID")
    if type(profile_id) is not str or not profile_id:
        return Progress("blocked", "GENERATED_INSTALLED_PROFILE_ID_INVALID")
    route = routes.get(profile_id)
    if route is None:
        return Progress("blocked", "GENERATED_INSTALLED_BATCH_ROUTE_UNAVAILABLE")
    try:
        gaps = route.source_gaps()
        if gaps:
            return Progress("blocked", ";".join(gaps))
        from .shared.protocol import strict_uuid

        strict_uuid(run_id)
        store = GeneratedCandidateStore(JobStore(bridge.authority_root), approval_root=bridge.root)
        plan = store.load_approved_batch(run_id)
        from .generated_worker_lifecycle import GeneratedWorkerDisposition

        GeneratedWorkerDisposition.require_bundle(bridge)
        GeneratedWorkerDisposition(store).policy(plan)
        # These inspect installed authority/producer contracts before reserving
        # or dispatching any effect. They do not claim an acquired worker.
        route.lifecycle.preflight(plan, store)
        route.delivery.preflight(plan, store)
    except (ValueError, RuntimeError, OSError) as error:
        return Progress("blocked", str(error))
    except (TypeError, LookupError) as error:
        return Progress("blocked", "GENERATED_BATCH_PREFLIGHT_INVALID:" + type(error).__name__)
    try:
        return advance_generated_batch(
            run_id,
            store=store,
            ports=NativeGeneratedCandidatePorts(store, route),
            verifier=NativeGeneratedReceiptVerifier(store, route),
        )
    except EvidenceRejected as error:
        # Approval is reauthenticated by the coordinator on every resume too.
        return Progress("blocked", str(error))


def authorize_generated_child(session, job, plan):
    from .generated_scope import require_generated_worker
    from .workorder.native_garment_policy import _validated_session_grant

    store = GeneratedCandidateStore(job["_store"], approval_root=session.bridge.root)
    grant = _validated_session_grant(session)
    _require(
        type(grant) is dict and type(grant.get("generated_candidate")) is dict,
        "GENERATED_SIGNED_CHILD_SCOPE_REQUIRED",
    )
    binding = grant["generated_candidate"]
    value = binding["observation"]
    action = store.action(value["batch_action_id"])
    child = store.child_job(action.action_id)
    args = loads(action.arguments_json)
    _require(
        action.kind is ActionKind.GENERATE
        and child is not None
        and child["job_id"] == job["job_id"]
        and child["kind"] == "domain.garment"
        and canonical_bytes(child["request"]) == canonical_bytes(job["request"])
        and action.run_id == value["run_id"]
        and args["worker_id"] == value["worker_id"]
        and args["worker_scope_sha256"] == value["lifecycle_scope_sha256"]
        and args["spec_sha256"] == digest(plan.spec.model_dump(mode="json"))
        and action.native_reservation == plan.spec.budget.native_calls,
        "GENERATED_SIGNED_CHILD_ACTION_CHANGED",
    )
    store.require_acquired_worker(action, value)
    require_generated_worker(session, binding)
    return action


def _native_terminal(bridge, job_id, instance, reservation):
    """Reauthenticate the existing native counter chain, without an SDK call."""
    from .shared.native_call_budget import validate_report
    from .shared.protocol import InstanceIdentity, validate_receipt, validate_request
    from .state.coordinator import InstanceCoordinator

    with bridge.database.connection() as db:
        budget = db.execute(
            "SELECT * FROM native_parent_budgets WHERE job_id=?", (job_id,)
        ).fetchone()
        receipts = db.execute(
            "SELECT * FROM native_parent_budget_receipts WHERE job_id=?", (job_id,)
        ).fetchall()
        escape = db.execute(
            "SELECT 1 FROM native_parent_budget_escapes WHERE job_id=?", (job_id,)
        ).fetchone()
    _require(
        budget is not None
        and budget["state"] == "ready"
        and budget["pending_json"] is None
        and escape is None
        and loads(bytes(budget["instance_json"])) == instance
        and budget["parent_limit"] == reservation
        and budget["config_sha256"] == bridge.config_sha256,
        "GENERATED_NATIVE_TERMINAL_SETTLEMENT_UNAVAILABLE",
    )
    coordinator, identity = (
        InstanceCoordinator(bridge.database),
        InstanceIdentity.from_mapping(instance),
    )
    chain = []
    for row in receipts:
        journal = coordinator.get_request(row["request_id"])
        request = validate_request(journal["payload"], bridge.secret, instance=identity)
        receipt = validate_receipt(loads(bytes(row["receipt_json"])), request, bridge.secret)
        _require(
            journal["receipt"] == receipt and request["config_sha256"] == bridge.config_sha256,
            "GENERATED_NATIVE_JOURNAL_CHANGED",
        )
        chain.append((request, receipt))
    chain.sort(key=lambda pair: pair[0]["native_call_budget"]["sequence"])
    used, previous = 0, None
    for sequence, (request, receipt) in enumerate(chain):
        bound, result = request["native_call_budget"], receipt["operation_result"]
        _require(
            bound["parent_job_id"] == job_id
            and bound["parent_limit"] == reservation
            and bound["sequence"] == sequence
            and bound["previous_receipt_sha256"] == previous
            and bound["limit"] == reservation - used
            and result["api_outcome"] != "unknown"
            and result["effect_state"] != "unknown",
            "GENERATED_NATIVE_COUNTER_CHAIN_CHANGED",
        )
        validate_report(result["native_call_budget"], limit=bound["limit"])
        used += result["native_call_budget"]["used"]
        previous = digest(receipt)
    _require(
        used == budget["used_count"]
        and len(chain) == budget["sequence"]
        and previous == budget["previous_receipt_sha256"]
        and used <= reservation,
        "GENERATED_NATIVE_COUNTER_TOTAL_CHANGED",
    )
    return {
        "job_id": job_id,
        "used": used,
        "reservation": reservation,
        "receipt_chain_sha256": digest([receipt for _, receipt in chain]),
        "request_ids": [request["request_id"] for request, _ in chain],
    }


def _rehash_exports(exports, signed_artifacts, roots):
    from .artifacts.paths import InspectionLimits, checked_path, file_record

    limits = InspectionLimits()
    manifests = {}
    for format, exported in exports.items():
        _require(
            exported.get("complete") is True and exported.get("completion_manifest"),
            "GENERATED_CANDIDATE_ARTIFACT_UNSEALED",
        )
        staging = checked_path(Path(exported["staging_path"]), roots)
        verification = exported["verification"]
        for row in verification["files"]:
            path = checked_path(Path(row["path"]), (staging, *roots))
            current = file_record(path, limits)
            _require(
                all(current[key] == row[key] for key in ("sha256", "bytes", "mtime_ns")),
                "GENERATED_CANDIDATE_ARTIFACT_BYTES_CHANGED",
            )
        manifest = checked_path(Path(exported["completion_manifest"]), (staging,))
        _require(
            manifest.stat().st_size <= limits.max_file_bytes,
            "GENERATED_CANDIDATE_MANIFEST_TOO_LARGE",
        )
        value = loads(manifest.read_bytes())
        _require(
            value.get("complete") is True
            and value.get("export_id") == exported["export_id"]
            and value.get("verification") == verification,
            "GENERATED_CANDIDATE_MANIFEST_CHANGED",
        )
        manifests[format] = str(manifest)
    project = exports.get("zprj", {})
    files = project.get("verification", {}).get("files", [])
    projects = [row for row in files if Path(row["path"]).suffix.lower() == ".zprj"]
    _require(
        len(projects) == 1
        and any(
            Path(row["path"]) == Path(projects[0]["path"])
            and row.get("sha256") == projects[0]["sha256"]
            for row in signed_artifacts
        ),
        "GENERATED_PROJECT_SIGNED_ARTIFACT_REQUIRED",
    )
    return projects[0]["sha256"], manifests


def authenticate_generated_child(store, action, raw):
    """Project real terminal parent/phase/native journals to candidate evidence."""
    from contextlib import closing

    from .broker.garment import _open_source
    from .garment_repair import _quality_values

    args = loads(action.arguments_json)
    with closing(store.jobs.connect()) as db:
        exists = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND "
            "name='generated_artifact_exclusions'"
        ).fetchone()
        if exists:
            _require(
                db.execute(
                    "SELECT 1 FROM generated_artifact_exclusions WHERE run_id=? AND worker_id=?",
                    (action.run_id, args["worker_id"]),
                ).fetchone()
                is None,
                "GENERATED_CANDIDATE_OUTPUT_EXCLUDED",
            )
    child = store.child_job(action.action_id)
    if child is None or child["state"] in {"queued", "running", "unknown"}:
        return None
    _require(
        type(raw) is dict and canonical_bytes(raw) == canonical_bytes(child),
        "GENERATED_CHILD_OBSERVATION_CHANGED",
    )
    result = child.get("result") or {}
    if result.get("effect_state") == "unknown":
        return None
    runtime, _, plan, record, _ = _open_source(child["request"], store.jobs)
    try:
        value = loads(plan.execution_scope_json)["observation"]
        args = loads(action.arguments_json)
        store.require_acquired_worker(action, value)
        _require(
            digest(plan.spec.model_dump(mode="json")) == args["spec_sha256"]
            and value["worker_id"] == args["worker_id"]
            and value["batch_action_id"] == action.action_id,
            "GENERATED_CHILD_RETAINED_PLAN_CHANGED",
        )
        with runtime.bridge.database.connection() as db:
            parent = db.execute(
                "SELECT * FROM native_garment_parents WHERE job_id=?", (child["job_id"],)
            ).fetchone()
            has_saved = db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='generated_initial_saves'"
            ).fetchone()
            saved = (
                db.execute(
                    "SELECT * FROM generated_initial_saves WHERE job_id=?", (child["job_id"],)
                ).fetchone()
                if has_saved
                else None
            )
        _require(
            parent is not None
            and parent["state"] == "settled"
            and parent["plan_sha256"] == plan.plan_sha256
            and parent["result_json"] is not None,
            "GENERATED_PARENT_TERMINAL_JOURNAL_REQUIRED",
        )
        execution, actual_result = (
            loads(bytes(parent["record_json"])),
            loads(bytes(parent["result_json"])),
        )
        _require(
            all(
                result.get(key) == actual_result.get(key)
                for key in ("status", "effect_state", "phases", "quality_state", "delivery_state")
            ),
            "GENERATED_PARENT_RESULT_CHANGED",
        )
        terminal = _native_terminal(
            runtime.bridge, child["job_id"], value["instance"], action.native_reservation
        )
        terminal_ref = "native-parent:" + child["job_id"] + ":" + digest(terminal)
        phases = {row["phase"]: row["receipt"] for row in execution.get("phase_receipts", [])}
        quality = phases.get("simulation_quality", {}).get("quality") or {}
        profile = plan.spec.quality_profile.model_dump(mode="json")
        batch = store.load_approved_batch(action.run_id)
        _require(
            loads(batch.quality_profile_json) == profile
            and digest(plan.spec.output_profile.model_dump(mode="json"))
            == batch.output_profile_sha256,
            "GENERATED_LOCKED_REQUIREMENTS_CHANGED",
        )
        observed = _quality_values(quality, profile) is not None
        candidate_only = actual_result.get("status") == "generated_candidate_sealed"
        if candidate_only:
            seal = phases.get("candidate_seal", {})
            baseline = execution.get("generated_semantic_baseline")
            simulation = execution.get("generated_simulation", {})
            _require(
                actual_result.get("success_scope") == "generated_candidate_only"
                and actual_result.get("candidate_state") == "sealed"
                and actual_result.get("delivery_state") == "pending"
                and actual_result.get("production_ready") is False
                and actual_result.get("editable_project_verified") is False
                and seal.get("candidate_state") == "sealed"
                and baseline
                and seal.get("semantic_baseline_sha256") == digest(baseline)
                and simulation.get("state") == "settled"
                and simulation.get("converged") is True
                and simulation.get("quality_profile_sha256") == digest(profile),
                "GENERATED_CANDIDATE_SEAL_EVIDENCE_REQUIRED",
            )
            passed = (
                observed
                and phases.get("simulation_quality", {}).get("quality_state") == "pass"
                and phases.get("candidate_quality", {}).get("quality_state") == "pass"
            )
        else:
            passed = (
                actual_result.get("status") == "completed"
                and observed
                and phases.get("final_quality", {}).get("quality_state") == "pass"
            )
        checkpoint_ref, project_sha, project_ref, artifact_ref = "", "", "", ""
        if saved is not None and saved["state"] == "verified":
            checkpoint = loads(bytes(saved["result_json"]))["checkpoint"]
            from .atomic import sha256_file

            _require(
                sha256_file(Path(checkpoint["path"])) == checkpoint["sha256"],
                "GENERATED_INITIAL_CHECKPOINT_CHANGED",
            )
            from .state.coordinator import InstanceCoordinator

            checkpoint_id = checkpoint["result"]["request_id"]
            _require(
                checkpoint_id in terminal["request_ids"],
                "GENERATED_CHECKPOINT_COUNTER_BINDING_CHANGED",
            )
            checkpoint_receipt = InstanceCoordinator(runtime.bridge.database).get_request(
                checkpoint_id
            )["receipt"]
            _require(
                all(
                    checkpoint_receipt["operation_result"].get(key) == checkpoint["result"].get(key)
                    for key in (
                        "api_outcome",
                        "postcondition_state",
                        "effect_state",
                        "native_started",
                        "artifacts",
                        "result",
                        "native_call_budget",
                    )
                ),
                "GENERATED_CHECKPOINT_RECEIPT_CHANGED",
            )
            checkpoint_ref = "generated-initial-save:" + child["job_id"] + ":" + digest(checkpoint)
        exports = (
            phases.get("candidate_seal" if candidate_only else "export", {}).get("exports") or {}
        )
        if passed:
            expected_exports = {"zprj"} if candidate_only else {"zprj", *batch.requested_formats}
            _require(
                checkpoint_ref and set(exports) == expected_exports,
                "GENERATED_REQUIRED_EXPORTS_MISSING",
            )
            from .state.coordinator import InstanceCoordinator

            coordinator = InstanceCoordinator(runtime.bridge.database)
            artifacts = [
                artifact
                for request_id in terminal["request_ids"]
                for artifact in coordinator.get_request(request_id)["receipt"][
                    "operation_result"
                ].get("artifacts", [])
            ]
            project_sha, manifests = _rehash_exports(
                exports, artifacts, tuple(Path(root).resolve() for root in value["output_roots"])
            )
            project_ref, artifact_ref = manifests["zprj"], "generated-action:" + action.action_id
        reason = str(actual_result.get("reason_code", ""))
        outcome = (
            "sealed"
            if passed
            else "source_unavailable"
            if "UNAVAILABLE" in reason or "SOURCE_REQUIRED" in reason
            else "quality_failed"
            if actual_result.get("status") == "quality_failed"
            else "known_execution_failed"
        )
        evidence = CandidateEvidence(
            args["candidate_id"],
            args["worker_id"],
            args["spec_sha256"],
            checkpoint_ref,
            terminal_ref,
            canonical_bytes(quality),
            observed,
            passed,
            project_sha,
            project_ref,
            artifact_ref,
            outcome,
        )
        store.seal_source_receipt(
            action,
            evidence,
            {
                "producer": "NativeGarmentAuthoringFactory.run_parent",
                "job_id": child["job_id"],
                "plan_id": plan.plan_id,
                "plan_sha256": plan.plan_sha256,
                "runtime_root": str(runtime.state_root),
                "instance": value["instance"],
                "native_terminal": terminal,
                "parent_record_sha256": digest(execution),
                "parent_result_sha256": digest(actual_result),
                "project_exports": exports,
            },
        )
        return evidence
    finally:
        runtime.close()
