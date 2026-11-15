"""Signed ordinary admission reaches the real parent, without fixture authority."""
import pytest

from marvd_mcp.bootstrap import create_v3_runtime
from marvd_mcp.broker.client import BrokerClient
from marvd_mcp.broker.service import BrokerService
from marvd_mcp.broker.worker import classify_job_result
from marvd_mcp.engine import Engine
from marvd_mcp.garment_specs import GarmentSpecV1
from marvd_mcp.garment_tools import prepare_garment, run_garment
from marvd_mcp.native_garment import InstalledNativeGarmentRoute
from marvd_mcp.native_runtime import NativeBridge, NativeSession
from marvd_mcp.scene.snapshots import ObservedSnapshot
from marvd_mcp.shared.bootstrap import write_bootstrap_receipt
from marvd_mcp.workflows.garment import compile_garment_spec
from marvd_mcp.workorder.native_garment_policy import native_scope
from test_garment_compiler import specimen, observations
from test_native_job_budget import make_native_budget_session


def test_ordinary_signed_garment_parent_counts_inspection_and_refuses_missing_recipe_before_checkpoint(tmp_path, monkeypatch):
    monkeypatch.setenv("MARVD_BROKER_ROOT", str(tmp_path / "broker"))
    fixture = make_native_budget_session(tmp_path / "native", monkeypatch)
    bridge, session = fixture.bridge, fixture.session
    process = session.instance.to_dict()
    monkeypatch.setattr("marvd_mcp.shared.bootstrap.observe_process_identity", lambda pid: process)
    monkeypatch.setattr("marvd_mcp.process.select_instance", lambda pid: {"pid": process["pid"]})
    monkeypatch.setattr(NativeSession, "_require_background_pump", lambda self, timeout: {"state": "ready"})
    monkeypatch.setattr(NativeSession, "_pump_trigger", lambda self, request_id, timeout: None)
    write_bootstrap_receipt(bridge.deployment["sidecar_path"], config=bridge.config,
        instance=process, wrapper_path=bridge.deployment["wrapper_path"], bundle_id=bridge.deployment["bundle_id"],
        md_build="offline-native-budget", secret=bridge.secret)
    capabilities, avatar = observations()
    spec = GarmentSpecV1.model_validate(specimen())
    template = compile_garment_spec(spec, capabilities, avatar)
    assert template.ready

    def environment(native_session, spec, snapshot):
        # Installed source qualification fixture only; the real parent must stop
        # at its absent recipe adapter, before checkpoint or garment mutation.
        return ObservedSnapshot({"contract": "native_garment_environment_v1",
            "scope": native_scope(native_session, snapshot.value), "evidence_id": "negative-parent-route",
            "validation_receipts": [{"test_ceiling": "ordinary admission and actual SDK read accounting"}],
            "capabilities": capabilities, "avatar_observation": avatar}, native_session)

    route = InstalledNativeGarmentRoute("negative-parent", "intentionally-not-installed",
        tuple(sorted(bridge.bindings)), template.phases, environment, lambda parent, plan, context: {})
    original_init = NativeBridge.__init__
    def installed_init(value, *args, **kwargs):
        original_init(value, *args, **kwargs)
        value.observation_adapters["native_garment_routes_v1"] = {route.profile_id: route}
    monkeypatch.setattr(NativeBridge, "__init__", installed_init)
    runtime = create_v3_runtime(bridge.deployment_path, allow_local_edits=False)
    engine = Engine(runtime)
    prepared = fixture.invoke(lambda: prepare_garment(engine, specimen(), pid=process["pid"]))
    assert prepared["execution_ready"] is True
    service = BrokerService(tmp_path / "broker")
    service.descriptor = {"nonce": "in-process-control-transport"}
    def control(client, op, args=None, **kwargs):
        return service.handle({"op": op, "nonce": service.descriptor["nonce"], "args": args or {}})
    monkeypatch.setattr(BrokerClient, "request", control)
    approval = fixture.invoke(lambda: run_garment(engine, prepared["plan_id"], "ordinary-parent", pid=process["pid"]))
    assert approval["status"] == "input_required"
    assert approval["scope"]["scope_contract"] == "native_document_generation_v1"
    assert "document_epoch" not in approval["scope"]
    submitted = fixture.invoke(lambda: run_garment(engine, prepared["plan_id"], "ordinary-parent",
        pid=process["pid"], confirmation_token=approval["confirmation_token"]))
    assert submitted["status"] == "submitted"
    accepted = service.store.status(submitted["job_id"])
    assert accepted["kind"] == "domain.garment" and accepted["request"]["approval_receipt"]["signature"]
    assert accepted["request"]["approval_receipt"]["approval_basis"] == "consumed_exact_confirmation"
    assert "owned_fixture_ref" not in accepted["request"]
    entered = len(fixture.calls)
    settled = fixture.invoke(service.worker.run_once)
    result = settled["result"]
    assert result["effect_state"] == "none"
    assert result["reason_code"] == "DOMAIN_PROFILE_NOT_INSTALLED"
    report = result["native_call_budget"]
    assert report["used"] == len(fixture.calls) - entered > 0
    assert report["remaining"] == spec.budget.native_calls - report["used"]
    assert report["prepare_discovery_included"] is False
    with bridge.database.connection() as connection:
        deadline = connection.execute("SELECT * FROM native_parent_budget_deadlines WHERE job_id=?",
                                      (submitted["job_id"],)).fetchone()
    assert deadline["seconds"] == spec.budget.seconds
    assert deadline["expires_at"] == deadline["started_at"] + spec.budget.seconds
    assert not (bridge.root / "checkpoints").exists()
    recovered = run_garment(engine, prepared["plan_id"], "ordinary-parent", pid=process["pid"])
    assert recovered["job_id"] == submitted["job_id"] and recovered["job_state"] == settled["state"]
    assert len(fixture.calls) - entered == report["used"]  # Recovery is MD-free.
    changed = {**accepted["request"], "environment_sha256": "0" * 64}
    with pytest.raises(ValueError, match="INTENT_SCOPE_CONFLICT"):
        service.store.submit_native_garment(changed)
    # Reusing the signed approval via the generic submit port cannot elect a
    # second parent outside the immutable native intent binding.
    service.store.submit("domain.garment", accepted["request"])
    rejected = service.worker.run_once()
    assert rejected["state"] == "failed"
    assert rejected["result"]["reason_code"] == "NATIVE_GARMENT_DURABLE_INTENT_REQUIRED"
    assert len(fixture.calls) - entered == report["used"]
    for status in ("interrupted", "quality_failed", "unverified"):
        for effect in ("none", "partial", "applied", "unknown"):
            classified = classify_job_result({"status": status, "effect_state": effect}, mutation=True)
            assert classified["effect_state"] == effect
            assert classified["state"] == ("unknown" if status == "unverified" or effect == "unknown" else "failed")
    engine.close()
