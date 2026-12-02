"""Durable generated journey over the installed acquisition and delivery sources.

Only code-owned registration is accepted. This module does not import or launch
the host on import; advance/run are explicit actions under an approved batch.
"""

import time
from contextlib import closing
from copy import deepcopy
from dataclasses import replace

from .generated_candidates import ActionKind, EvidenceRejected, Progress
from .generated_store import GeneratedCandidateStore
from .lock import InterProcessLock
from .shared.codec import canonical_bytes, digest, loads


def _require(value, reason):
    if not value:
        raise EvidenceRejected(reason)


class InstalledGeneratedDeliveryDriver:
    """Actual existing broker finalizer; no independent consumer retry path."""

    def __init__(self, bridge, profile_id):
        self.bridge, self.profile_id = bridge, profile_id

    def preflight(self, plan, store):
        from .broker.generated_finalizer import GeneratedFinalizerSource

        source = self.bridge.observation_adapters.get("generated_finalizer_sources_v1", {}).get(
            self.profile_id
        )
        _require(
            isinstance(source, GeneratedFinalizerSource),
            "GENERATED_INSTALLED_FINALIZER_PROVIDER_REQUIRED",
        )
        route = self.bridge.observation_adapters["native_garment_routes_v1"][self.profile_id]
        manifest = store.approval_manifest(plan.run_id)
        _require(
            manifest.get("production_profile_id") == self.profile_id,
            "GENERATED_APPROVED_PRODUCTION_PROFILE_CHANGED",
        )
        _require(
            route.output_profile_ids and route.quality_profile_ids,
            "GENERATED_FINALIZER_PROFILE_BINDING_REQUIRED",
        )
        # Exact output format/consumer compatibility is compiled by the installed
        # finalizer before its child is queued; source_unavailable is not success.

    def finalize(self, action, store):
        from .broker.generated_finalizer import submit_generated_finalizer

        return submit_generated_finalizer(action, store, self.profile_id)

    def observe(self, action, store):
        return store.child_job(action.action_id)

    def authenticate(self, action, raw, store):
        from .broker.generated_finalizer import authenticate_generated_finalizer

        return authenticate_generated_finalizer(store, action, raw)

    def recheck_cached(self, action, evidence, store):
        _require(
            self.authenticate(action, self.observe(action, store), store) == evidence,
            "GENERATED_FINALIZER_SOURCE_CHANGED",
        )


def install_generated_journey(bridge, *, installed_bundle):
    """Register routes after the installed finalizer sources are available."""
    from .generated_acquisition import InstalledGeneratedAcquisitionSource
    from .native_generated_candidates import (
        InstalledGeneratedCandidateRoute,
        RetainedGeneratedCandidateRequestFactory,
    )
    from .production_route import build_production_routes

    native = build_production_routes(bridge, installed_bundle=installed_bundle)
    _require(
        set(native) == set(installed_bundle.PRODUCTION_ROUTES),
        "GENERATED_INSTALLED_ROUTE_KEYS_CHANGED",
    )
    previous = bridge.observation_adapters.get("native_generated_candidate_routes_v1")
    _require(previous in (None, {}), "GENERATED_ROUTE_ALREADY_INSTALLED")
    acquisition = InstalledGeneratedAcquisitionSource(bridge, installed_bundle)
    routes = {
        key: InstalledGeneratedCandidateRoute(
            profile_id=key,
            candidate_request_factory=RetainedGeneratedCandidateRequestFactory(),
            lifecycle=acquisition,
            delivery=InstalledGeneratedDeliveryDriver(bridge, key),
        )
        for key in native
    }
    _require(
        all(not value.source_gaps() for value in routes.values()),
        "GENERATED_INSTALLED_ROUTE_INCOMPLETE",
    )
    bridge.observation_adapters["native_garment_routes_v1"] = native
    bridge.observation_adapters["generated_acquisition_source_v1"] = acquisition
    bridge.observation_adapters["native_generated_candidate_routes_v1"] = routes
    return tuple(sorted(routes))


def approve_generated_batch(engine, plan, manifest, *, confirmation_token=None):
    """Use the existing exact destructive confirmation, with the immutable input.

    manifest includes the actually captured preparation_anchor, worker root and
    asset hashes, fixed acquisition/lifecycle policies, formats and consumer.
    An input_required result never registers or starts a partial batch.
    """
    from .broker.store import JobStore
    from .models import Capability, Risk, Route
    from .security import authorize_intent

    bridge = engine.context.bridge
    _require(
        bridge is not None and bridge.profile_version == 3, "GENERATED_WORKER_RUNTIME3_REQUIRED"
    )
    from .generated_preparation import require_anchor_manifest

    require_anchor_manifest(bridge, manifest)
    _require(digest(manifest) == plan.approved_manifest_sha256, "GENERATED_FROZEN_MANIFEST_CHANGED")
    receipt = authorize_intent(
        intent_id=plan.run_id,
        plan=manifest,
        capability=Capability(
            id="workflow.generated_candidates",
            title="Run the fixed generated garment batch",
            domain="garment",
            route=Route.WORKFLOW,
            risk=Risk.DESTRUCTIVE,
        ),
        scope=manifest["original_scope"],
        confirmations=engine.confirmations,
        confirmation_token=confirmation_token,
        local_edits_allowed=False,
    )
    if receipt.get("status") == "input_required":
        return receipt
    store = GeneratedCandidateStore(JobStore(bridge.authority_root), approval_root=bridge.root)
    store.register_approved(plan, manifest, receipt)
    return {
        "status": "approved",
        "run_id": plan.run_id,
        "manifest_sha256": digest(manifest),
        "deadline_utc": plan.deadline_utc,
        "native_started": False,
    }


def freeze_generated_batch(
    bridge,
    plan,
    *,
    anchor,
    profile_id,
    candidate_specs,
    worker_roots,
    avatar_assets,
    design_sources=None,
    allow_unknown_disposal=False,
    wait_ms=1000,
):
    """Pure exact manifest assembly; callers still choose real design/budget inputs."""
    from .generated_store import batch_record

    source = bridge.observation_adapters["generated_acquisition_source_v1"]
    _require(
        type(allow_unknown_disposal) is bool and type(wait_ms) is int and 1 <= wait_ms <= 10000,
        "GENERATED_LIFECYCLE_APPROVAL_ARGUMENT_INVALID",
    )
    _require(
        profile_id in bridge.observation_adapters["native_generated_candidate_routes_v1"],
        "GENERATED_INSTALLED_PROFILE_ID_INVALID",
    )
    expected_keys = {
        "candidate/" + candidate.candidate_id + suffix
        for candidate in plan.candidates
        for suffix in ("/acquire", "/final/acquire")
    }
    _require(
        set(candidate_specs) == {c.candidate_id for c in plan.candidates}
        and set(worker_roots) == expected_keys
        and all(digest(candidate_specs[c.candidate_id]) == c.spec_sha256 for c in plan.candidates),
        "GENERATED_FROZEN_SPEC_OR_WORKER_KEYS_CHANGED",
    )
    batch = batch_record(plan)
    batch.pop("approved_manifest_sha256")
    manifest = {
        "batch": batch,
        "original_scope": deepcopy(anchor["original_scope"]),
        "preparation_anchor": deepcopy(anchor),
        "preparation_policy": {
            "contract": "generated_preparation_retire_v1",
            "anchor_sha256": digest(anchor),
            "terminate_owned_disposable_anchor": True,
            "wait_ms": wait_ms,
        },
        "production_profile_id": profile_id,
        "candidate_specs": deepcopy(candidate_specs),
        "worker_roots": deepcopy(worker_roots),
        "avatar_assets": deepcopy(avatar_assets),
        "design_sources": deepcopy(design_sources or {}),
        "acquisition_policy": {
            "source_id": source.source_id,
            "source_sha256": source.source_sha256,
            "bundle_id": source.bundle.BUNDLE_ID,
            "allow_prepared_local_edits": True,
            "bootstrap_contract_reads_per_worker": 1,
        },
        "worker_lifecycle_policy": {
            "contract": "generated_worker_lifecycle_v1",
            "allowed_actions": [ActionKind.RETIRE.value]
            + ([ActionKind.ABANDON.value] if allow_unknown_disposal else []),
            "original_scope_sha256": digest(anchor["original_scope"]),
            "wait_ms": wait_ms,
        },
    }
    from .generated_preparation import require_anchor_manifest

    require_anchor_manifest(bridge, manifest)
    return replace(plan, approved_manifest_sha256=digest(manifest)), manifest


def prepare_candidate_designs(specs, *, curve_assets, approved_source_roots):
    """Before hashing/approval only: materialize declared source polylines."""
    from .sampled_design_input import lower_sampled_design

    prepared, sources = {}, {}
    for candidate_id, original in specs.items():
        resolved, evidence = lower_sampled_design(
            original, curve_assets=curve_assets, approved_source_roots=approved_source_roots
        )
        prepared[candidate_id] = resolved.model_dump(mode="json")
        sources[candidate_id] = {
            "original_spec": original.model_dump(mode="json"),
            "lowering": evidence,
        }
    return prepared, sources


def _resume_unpublished_child(store, route, action):
    """Prove non-publication using the authoritative atomic queue invariant.

    Existing submit_child/submit_finalizer insert the child AND bind child_job_id
    in one transaction; an SDK runner requires that bound child. No deletion or
    pruning of those records is supported by this recovery contract. A missing
    table or an inconsistent orphan is a refusal, never proof of absence.
    """
    from .native_generated_candidates import NativeGeneratedCandidatePorts

    _require(
        action.kind in {ActionKind.GENERATE, ActionKind.FINALIZE},
        "GENERATED_CHILD_RECOVERY_KIND_INVALID",
    )
    store._same_action(action)
    store._validate_record(store._record(action.run_id), require_live=True)
    with closing(store.jobs.connect()) as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            row = db.execute(
                "SELECT * FROM generated_actions WHERE action_id=?", (action.action_id,)
            ).fetchone()
            _require(
                row is not None
                and row["run_id"] == action.run_id
                and row["intent_id"] == action.intent_id
                and bytes(row["arguments_json"]) == action.arguments_json,
                "GENERATED_UNPUBLISHED_ACTION_CHANGED",
            )
            if row["child_job_id"] is not None:
                db.execute("COMMIT")
                return False  # Existing accepted job is observation-only.
            _require(
                row["state"] in {"reserved", "unknown"}
                and row["source_json"] is None
                and row["evidence_json"] is None,
                "GENERATED_UNPUBLISHED_ACTION_NOT_PROVED",
            )
            # Require the real table, not a caller declaration or error string.
            _require(
                db.execute(
                    "SELECT 1 FROM native_garment_intents WHERE intent_id=?", (action.intent_id,)
                ).fetchone()
                is None,
                "GENERATED_ORPHAN_NATIVE_INTENT_OBSERVE_ONLY",
            )
            for child in db.execute(
                "SELECT id,kind,request_json FROM jobs WHERE kind IN "
                "('domain.garment','domain.garment.generated_finalize')"
            ).fetchall():
                request = loads(child["request_json"])
                _require(
                    request.get("intent_id") != action.intent_id
                    and request.get("finalize_action_id") != action.action_id,
                    "GENERATED_ORPHAN_CHILD_OBSERVE_ONLY",
                )
            proof = {
                "contract": "generated_child_not_published_v1",
                "action_id": action.action_id,
                "intent_id": action.intent_id,
                "old_state": row["state"],
                "previous_error_type": row["error_type"],
                "args_sha256": digest(loads(action.arguments_json)),
                "approval_sha256": digest(store.approval_receipt(action.run_id)),
            }
            # The signed reason is retained separately; existing error_type is not
            # erased or used as admission authority. No accepted child is reset.
            from .security import sign_mapping

            proof["signature"] = sign_mapping(proof, store.secret)
            db.execute(
                "CREATE TABLE IF NOT EXISTS generated_unpublished_recoveries("
                "action_id TEXT PRIMARY KEY, proof_json BLOB NOT NULL)"
            )
            prior = db.execute(
                "SELECT proof_json FROM generated_unpublished_recoveries WHERE action_id=?",
                (action.action_id,),
            ).fetchone()
            if prior is None:
                db.execute(
                    "INSERT INTO generated_unpublished_recoveries VALUES(?,?)",
                    (action.action_id, canonical_bytes(proof)),
                )
            if row["state"] == "unknown":
                changed = db.execute(
                    "UPDATE generated_actions SET state='reserved' WHERE action_id=? "
                    "AND state='unknown' AND child_job_id IS NULL AND source_json IS NULL "
                    'AND evidence_json IS NULL',
                    (action.action_id,),
                ).rowcount
                _require(changed == 1, "GENERATED_UNPUBLISHED_RECOVERY_CAS_CONFLICT")
            db.execute("COMMIT")
        except BaseException:
            db.execute("ROLLBACK")
            raise
    # No SDK work occurs before existing submit_* atomically publishes and binds
    # this SAME intent. Concurrent same-intent submission is deduplicated there.
    ports = NativeGeneratedCandidatePorts(store, route)
    if action.kind is ActionKind.GENERATE:
        ports.generate(action)
    else:
        ports.finalize(action)
    return True


def advance_generated_journey(bridge, run_id, *, profile_id):
    """One durable turn; any uncertain accepted effect remains observation-only."""
    from .broker.client import BrokerClient
    from .broker.store import JobStore
    from .generated_preparation import require_preparation_retired
    from .native_generated_candidates import advance_native_generated_batch

    store = GeneratedCandidateStore(JobStore(bridge.authority_root), approval_root=bridge.root)
    with InterProcessLock(
        "generated-journey-" + run_id, directory=store.jobs.root / "locks", timeout=0
    ):
        require_preparation_retired(bridge, store, run_id)
        # Real resident service runs queued native children. Merely constructing
        # an in-process port would otherwise leave the new job queued forever.
        BrokerClient(store.jobs.root).ensure(autostart=True)
        progress = advance_native_generated_batch(bridge, run_id, profile_id=profile_id)
        if progress.state != "observe_only" or progress.action_id is None:
            return progress
        action = store.action(progress.action_id)
        route = bridge.observation_adapters["native_generated_candidate_routes_v1"][profile_id]
        try:
            if action.kind in {ActionKind.GENERATE, ActionKind.FINALIZE}:
                changed = _resume_unpublished_child(store, route, action)
                if not changed:
                    return progress
            elif action.kind is ActionKind.ACQUIRE:
                # The source's durable substage journal returns known receipts;
                # entering launch/bootstrap/native work is never blindly repeated.
                route.lifecycle.acquire(action, store)
            else:
                return progress  # Existing disposition observe/fence recovery owns it.
        except (ValueError, RuntimeError, OSError, KeyError) as error:
            return Progress("observe_only", str(error), action.action_id)
        return advance_native_generated_batch(bridge, run_id, profile_id=profile_id)


def run_generated_journey(bridge, run_id, *, profile_id, max_wait_seconds=60):
    """Bounded event-driven runner. A later invocation resumes the same run_id.

    It waits only for an already accepted queued/running broker child. It never
    polls unknown native/consumer work into a new attempt and never extends the
    frozen batch or native deadline. No unbounded daemon/service is introduced.
    """
    _require(
        type(max_wait_seconds) in (int, float) and 0 <= max_wait_seconds <= 3600,
        "GENERATED_RUNNER_WAIT_INVALID",
    )
    return run_generated_journey_until(
        bridge, run_id, profile_id=profile_id, end=time.monotonic() + max_wait_seconds
    )


def run_generated_journey_until(bridge, run_id, *, profile_id, end):
    """Wait on original children until the caller's monotonic deadline."""
    from .broker.client import BrokerClient
    from .broker.store import JobStore

    store = GeneratedCandidateStore(JobStore(bridge.authority_root), approval_root=bridge.root)
    client = BrokerClient(store.jobs.root)
    last_terminal = None
    while True:
        progress = advance_generated_journey(bridge, run_id, profile_id=profile_id)
        if progress.state != "observe_only" or progress.action_id is None:
            return progress
        child = store.child_job(progress.action_id)
        if child is None:
            return progress
        if child["state"] in {"completed", "failed", "cancelled"}:
            # It may have settled between coordinator observation and this read.
            # Reconcile this exact version once, even on a zero-wait turn.
            terminal = (progress.action_id, child["job_id"], child["version"])
            if terminal == last_terminal:
                return progress
            last_terminal = terminal
            continue
        if child["state"] not in {"queued", "running"}:
            return progress
        remaining = end - time.monotonic()
        if remaining <= 0:
            return progress
        client.status(
            child["job_id"],
            wait_ms=min(1000, max(1, int(remaining * 1000))),
            after_version=child.get("version"),
        )
