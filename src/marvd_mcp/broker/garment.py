"""Ordinary native garment parent jobs; wire input selects no executable code."""

from pathlib import Path

from ..shared.codec import canonical_bytes, digest
from ..shared.protocol import positive_seconds
from ..workorder.native_garment_policy import issue_policy
from .store import JobStore

FIELDS = {
    "deployment",
    "runtime_root",
    "pid",
    "profile_id",
    "plan_id",
    "plan_sha256",
    "environment_sha256",
    "intent_id",
    "approval_receipt",
    "timeout",
}


def _open_source(request, store):
    from ..bootstrap import create_v3_runtime
    from ..garment_tools import GarmentPlanStore
    from ..native_garment import NativeGarmentAuthoringFactory

    if type(request) is not dict or set(request) != FIELDS:
        raise ValueError("NATIVE_GARMENT_REQUEST_INVALID")
    if (
        any(
            type(request[key]) is not str or not request[key]
            for key in FIELDS - {"pid", "approval_receipt", "timeout"}
        )
        or type(request["pid"]) is not int
        or request["pid"] <= 0
        or type(request["approval_receipt"]) is not dict
        or type(request["approval_receipt"].get("expires_at")) not in (int, float)
    ):
        raise ValueError("NATIVE_GARMENT_REQUEST_INVALID")
    positive_seconds(request["timeout"])
    if type(request["intent_id"]) is not str or not 0 < len(request["intent_id"]) <= 256:
        raise ValueError("NATIVE_GARMENT_INTENT_INVALID")
    runtime = create_v3_runtime(Path(request["deployment"]), allow_local_edits=False)
    try:
        bridge = runtime.bridge
        if bridge.profile_version not in (3, 4):
            raise ValueError("NATIVE_GARMENT_PROFILE_VERSION_UNSUPPORTED")
        if Path(bridge.authority_root).resolve() != store.root.resolve():
            raise ValueError("NATIVE_GARMENT_BROKER_ROOT_MISMATCH")
        if Path(request["runtime_root"]).resolve() != Path(runtime.state_root).resolve():
            raise ValueError("NATIVE_GARMENT_RUNTIME_ROOT_MISMATCH")
        plan, record = GarmentPlanStore(runtime.state_root).load(request["plan_id"])
        if (
            not plan.ready
            or record["diagnostics"]
            or not record["authoring_admitted"]
            or request["plan_sha256"] != plan.plan_sha256
            or digest(record["authoring"]) != request["environment_sha256"]
        ):
            raise ValueError("NATIVE_GARMENT_APPROVED_PLAN_CHANGED")
        factory = runtime.domain_factories.get("garment_authoring")
        if type(factory) is not NativeGarmentAuthoringFactory:
            raise ValueError("NATIVE_GARMENT_INSTALLED_FACTORY_REQUIRED")
        capability_ids = factory.approved_capabilities(plan, record, request["profile_id"])
        if (
            type(capability_ids) not in (tuple, list)
            or not capability_ids
            or any(
                type(value) is not str or value not in bridge.bindings for value in capability_ids
            )
            or len(set(capability_ids)) != len(capability_ids)
        ):
            raise ValueError("NATIVE_GARMENT_APPROVED_CAPABILITIES_UNAVAILABLE")
        return runtime, factory, plan, record, tuple(capability_ids)
    except BaseException:
        runtime.close()
        raise


def resolve_native_garment_policy(job, *, store):
    accepted = store.find_native_garment(job["request"].get("intent_id"))
    if (
        accepted is None
        or accepted["job_id"] != job["job_id"]
        or canonical_bytes(accepted["request"]) != canonical_bytes(job["request"])
    ):
        raise ValueError("NATIVE_GARMENT_DURABLE_INTENT_REQUIRED")
    runtime, _, plan, record, capabilities = _open_source(job["request"], store)
    try:
        return issue_policy(
            job, bridge=runtime.bridge, plan=plan, record=record, capability_ids=capabilities
        )
    finally:
        runtime.close()


def admit_native_garment_request(request, *, store):
    """Validate the exact signed plan before accepting, without SDK discovery."""
    runtime, _, plan, record, capabilities = _open_source(request, store)
    try:
        # Admission creates no grant; the worker binds the elected parent id.
        issue_policy(
            {"job_id": "00000000-0000-0000-0000-000000000000", "request": request},
            bridge=runtime.bridge,
            plan=plan,
            record=record,
            capability_ids=capabilities,
        )
        if plan.spec.execution_scope.mode == "generated_candidate":
            from ..generated_store import GeneratedCandidateStore

            return GeneratedCandidateStore(store, approval_root=runtime.bridge.root).submit_child(
                request, plan, record
            )
        return store.submit_native_garment(request)
    finally:
        runtime.close()


def run_native_garment_job(job):
    from .worker import job_binding

    runtime, factory, plan, record, capabilities = _open_source(job["request"], job["_store"])
    try:
        expected = issue_policy(
            job, bridge=runtime.bridge, plan=plan, record=record, capability_ids=capabilities
        ).as_dict()
        if canonical_bytes(expected) != canonical_bytes(job["policy"]):
            raise ValueError("NATIVE_GARMENT_POLICY_CHANGED_BEFORE_ENTRY")
        bridge = runtime.bridge
        bridge.allow_local_edits = True  # The separate signed ordinary policy was just verified.
        bridge.record_job_progress = lambda phase, payload: job["_store"].record_progress(
            job["job_id"], phase, payload
        )
        with bridge.job(job_binding(job)):
            # Accepted parents may not bootstrap a new SDK session outside the
            # approved counter. Reuse only the still-valid installed receipt.
            from ..native_runtime import NativeSession
            from ..shared.bootstrap import bootstrap_probe
            from ..shared.protocol import InstanceIdentity

            identity = expected["scope"]["instance"]
            if job["request"]["pid"] != identity["pid"]:
                raise ValueError("NATIVE_GARMENT_TARGET_PID_CHANGED")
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
            session.authenticate_native_budget_contract(
                record["authoring"]["native_contract_request_id"]
            )
            with session.native_job_budget(
                job["job_id"], plan.spec.budget.native_calls, seconds=plan.spec.budget.seconds
            ) as budget:
                result = factory.run_parent(
                    runtime,
                    session,
                    job=job,
                    plan=plan,
                    cancel=job.get("cancel") or (lambda: False),
                )
                if type(result) is not dict:
                    raise ValueError("NATIVE_GARMENT_PARENT_RESULT_INVALID")
                accounting = budget.reconcile()
                if accounting["state"] == "ready":
                    accounting.update(
                        enforced=True,
                        used=accounting["used_confirmed"],
                        remaining=accounting["remaining_confirmed"],
                    )
                return {
                    **result,
                    "native_call_budget": {
                        **accounting,
                        "scope": "native_parent_job",
                        "prepare_discovery_included": False,
                    },
                }
    finally:
        runtime.close()


def _ack(value, intent_id):
    return {
        "status": "submitted",
        "backend": "broker",
        "job_id": value["job_id"],
        "intent_id": intent_id,
        "survives_disconnect": True,
        "result_state": "pending",
        "payload_sha256": value.get("payload_sha256"),
        "poll_tool": "md_garment_status",
    }


def submit_native_garment(
    engine,
    plan,
    *,
    environment,
    intent_id,
    pid=None,
    confirmation_token=None,
    timeout=600,
    profile_id="native",
):
    from ..models import Capability, Risk, Route
    from ..security import authorize_intent
    from .client import BrokerClient

    bridge = engine.context.bridge
    factory = engine.context.domain_factories["garment_authoring"]
    from ..garment_tools import GarmentPlanStore

    retained, record = GarmentPlanStore(engine.context.state_root).load(plan.plan_id)
    if retained.plan_sha256 != plan.plan_sha256 or canonical_bytes(
        record["authoring"]
    ) != canonical_bytes(environment.authoring):
        raise ValueError("NATIVE_GARMENT_PREPARED_SCOPE_CHANGED")
    capabilities = tuple(factory.approved_capabilities(plan, record, profile_id))
    approved = {
        "plan_id": plan.plan_id,
        "plan_sha256": plan.plan_sha256,
        "environment_sha256": digest(environment.authoring),
        "profile_id": profile_id,
        "capability_ids": list(capabilities),
    }
    capability = Capability(
        id="workflow.garment_authoring",
        title="Create the prepared garment",
        domain="garment",
        route=Route.WORKFLOW,
        risk=Risk.MUTATING,
    )
    receipt = authorize_intent(
        intent_id=intent_id,
        plan=approved,
        capability=capability,
        scope=environment.authoring["scope"],
        confirmations=engine.confirmations,
        confirmation_token=confirmation_token,
        local_edits_allowed=bridge.allow_local_edits,
    )
    if receipt.get("status") == "input_required":
        return receipt
    request = {
        "deployment": str(bridge.deployment_path),
        "runtime_root": str(bridge.root),
        "pid": pid or environment.authoring["scope"]["instance"]["pid"],
        "profile_id": profile_id,
        "plan_id": plan.plan_id,
        "plan_sha256": plan.plan_sha256,
        "environment_sha256": digest(environment.authoring),
        "intent_id": intent_id,
        "approval_receipt": receipt,
        "timeout": timeout,
    }
    response = BrokerClient(bridge.authority_root).request(
        "native_garment_submit", {"request": request}
    )
    if not response.get("job_id"):
        if response.get("status") in {"rejected", "precondition_failed"}:
            return {
                **response,
                "status": "precondition_failed",
                "effect_state": "none",
                "native_started": False,
                "requested_operation_state": "not_submitted",
            }
        raise ValueError(response.get("reason_code", "NATIVE_GARMENT_BROKER_ACK_INVALID"))
    return _ack(response, intent_id)


def recover_native_garment(engine, plan, record, intent_id):
    store = JobStore(engine.context.bridge.authority_root)
    value = store.find_native_garment(intent_id)
    if value is None:
        return None
    request = value["request"]
    if (
        request["plan_id"] != plan.plan_id
        or request["plan_sha256"] != plan.plan_sha256
        or request["environment_sha256"] != digest(record["authoring"])
    ):
        raise ValueError("NATIVE_GARMENT_INTENT_SCOPE_CONFLICT")
    return {
        "status": "ok",
        "backend": "broker",
        "job_id": value["job_id"],
        "intent_id": intent_id,
        "survives_disconnect": True,
        "job_state": value["state"],
        "result": value.get("result"),
        "poll_tool": "md_garment_status",
    }
