"""Signed ordinary admission reaches the real parent, without fixture authority."""

import uuid

import pytest
from test_garment_compiler import observations, specimen
from test_native_job_budget import make_native_budget_session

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


@pytest.mark.parametrize(
    "owned_project", [False, True], ids=["missing_recipe", "owned_source_missing"]
)
def test_signed_garment_parent_counts_inspection_and_refuses_missing_recipe_before_checkpoint(
    tmp_path, monkeypatch, owned_project
):
    monkeypatch.setenv("MARVD_BROKER_ROOT", str(tmp_path / "broker"))
    fixture = make_native_budget_session(
        tmp_path / "native", monkeypatch, owned_restore_contract=owned_project
    )
    bridge, session = fixture.bridge, fixture.session
    process = session.instance.to_dict()
    monkeypatch.setattr("marvd_mcp.shared.bootstrap.observe_process_identity", lambda pid: process)
    monkeypatch.setattr("marvd_mcp.process.select_instance", lambda pid: {"pid": process["pid"]})
    monkeypatch.setattr(
        NativeSession, "_require_background_pump", lambda self, timeout: {"state": "ready"}
    )
    monkeypatch.setattr(NativeSession, "_pump_trigger", lambda self, request_id, timeout: None)
    write_bootstrap_receipt(
        bridge.deployment["sidecar_path"],
        config=bridge.config,
        instance=process,
        wrapper_path=bridge.deployment["wrapper_path"],
        bundle_id=bridge.deployment["bundle_id"],
        md_build="offline-native-budget",
        secret=bridge.secret,
    )
    capabilities, avatar = observations()
    requested = specimen()
    if owned_project:
        from marvd_mcp.garment_execution_scope import OWNED_PRESERVATION, REQUIRED_OWNED_STATES

        initial = fixture.invoke(session.inspect).value
        evidence = {"test_ceiling": "owned source absence before save; not physical qualification"}
        observed_scope = {
            "mode": "owned_project",
            "lifecycle_id": str(uuid.uuid4()),
            "instance": process,
            "document": {
                "document_id": initial["document_id"],
                "generation": session.document_generation,
            },
            "project_root": str(bridge.output_roots[0] / "owned-project"),
            "output_roots": [str(root) for root in bridge.output_roots],
            "original": {
                "instance": {
                    **process,
                    "pid": process["pid"] + 1,
                    "plugin_session_nonce": str(uuid.uuid4()),
                },
                "document": {"document_id": str(uuid.uuid4()), "generation": 0},
                "protected_roots": [str(tmp_path / "protected-original")],
            },
            **{
                name: [evidence]
                for name in (
                    "dedicated_process_receipts",
                    "document_ownership_receipts",
                    "original_protection_receipts",
                    "output_ownership_receipts",
                )
            },
        }
        capabilities["authoring.execution_scope"] = {
            "contract": "garment_execution_scope_v1",
            "observation": observed_scope,
        }
        capabilities["authoring.preserve.owned_project"] = {
            **capabilities.pop("authoring.preserve"),
            "preservation_scope": OWNED_PRESERVATION,
            "roundtrip_receipts": [evidence],
            "states": {
                name: {"state": "verified_absent", "source_receipts": [evidence]}
                for name in REQUIRED_OWNED_STATES
            },
        }
        requested["execution_scope"] = {
            "mode": "owned_project",
            "output_root": str(bridge.output_roots[0]),
        }
    spec = GarmentSpecV1.model_validate(requested)
    template = compile_garment_spec(spec, capabilities, avatar)
    assert template.ready

    def environment(native_session, spec, snapshot):
        # Installed source qualification fixture only; the real parent must stop
        # at its absent recipe adapter, before checkpoint or garment mutation.
        return ObservedSnapshot(
            {
                "contract": "native_garment_environment_v1",
                "scope": native_scope(native_session, snapshot.value),
                "evidence_id": "negative-parent-route",
                "validation_receipts": [
                    {"test_ceiling": "ordinary admission and actual SDK read accounting"}
                ],
                "capabilities": capabilities,
                "avatar_observation": avatar,
            },
            native_session,
        )

    route = InstalledNativeGarmentRoute(
        "negative-parent",
        "intentionally-not-installed",
        tuple(sorted(bridge.bindings)),
        template.phases,
        environment,
        lambda parent, plan, context: {},
    )
    original_init = NativeBridge.__init__

    def installed_init(value, *args, **kwargs):
        original_init(value, *args, **kwargs)
        value.observation_adapters["native_garment_routes_v1"] = {route.profile_id: route}
        if owned_project:

            def unused_pattern_observer(*args):
                raise AssertionError("Missing owned source must stop before pattern observation")

            value.observation_adapters["negative-pattern-observer"] = unused_pattern_observer
            value.domain_profiles["recipe"] = {
                route.recipe_profile_id: {
                    "native_unit": "mm",
                    "pattern_observer": "negative-pattern-observer",
                    "mapping_tolerance_mm": 0.001,
                }
            }

    monkeypatch.setattr(NativeBridge, "__init__", installed_init)
    runtime = create_v3_runtime(bridge.deployment_path, allow_local_edits=False)
    engine = Engine(runtime)
    prepared = fixture.invoke(lambda: prepare_garment(engine, requested, pid=process["pid"]))
    assert prepared["execution_ready"] is True
    service = BrokerService(tmp_path / "broker")
    service.descriptor = {"nonce": "in-process-control-transport"}

    def control(client, op, args=None, **kwargs):
        return service.handle({"op": op, "nonce": service.descriptor["nonce"], "args": args or {}})

    monkeypatch.setattr(BrokerClient, "request", control)
    approval = fixture.invoke(
        lambda: run_garment(engine, prepared["plan_id"], "ordinary-parent", pid=process["pid"])
    )
    assert approval["status"] == "input_required"
    assert approval["scope"]["scope_contract"] == "native_document_generation_v1"
    assert "document_epoch" not in approval["scope"]
    submitted = fixture.invoke(
        lambda: run_garment(
            engine,
            prepared["plan_id"],
            "ordinary-parent",
            pid=process["pid"],
            confirmation_token=approval["confirmation_token"],
        )
    )
    assert submitted["status"] == "submitted"
    accepted = service.store.status(submitted["job_id"])
    assert (
        accepted["kind"] == "domain.garment"
        and accepted["request"]["approval_receipt"]["signature"]
    )
    assert (
        accepted["request"]["approval_receipt"]["approval_basis"] == "consumed_exact_confirmation"
    )
    assert "owned_fixture_ref" not in accepted["request"]
    entered = len(fixture.calls)
    settled = fixture.invoke(service.worker.run_once)
    result = settled["result"]
    assert result["effect_state"] == "none"
    assert result["reason_code"] == (
        "OWNED_PROJECT_FULL_SEMANTIC_SOURCE_UNAVAILABLE"
        if owned_project
        else "DOMAIN_PROFILE_NOT_INSTALLED"
    )
    report = result["native_call_budget"]
    assert report["used"] == len(fixture.calls) - entered > 0
    assert report["remaining"] == spec.budget.native_calls - report["used"]
    assert report["prepare_discovery_included"] is False
    with bridge.database.connection() as connection:
        deadline = connection.execute(
            "SELECT * FROM native_parent_budget_deadlines WHERE job_id=?", (submitted["job_id"],)
        ).fetchone()
    assert deadline["seconds"] == spec.budget.seconds
    assert deadline["expires_at"] == deadline["started_at"] + spec.budget.seconds
    assert not (bridge.root / "checkpoints").exists()
    if owned_project:
        assert not (bridge.output_roots[0] / "owned-project" / "checkpoints").exists()
        assert set(fixture.calls[entered:]) <= {"patterns", "fabrics", "project", "path", "version"}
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
    if owned_project:
        # Exact signed ordinary policy + real durable budget. This boundary
        # consumes an immutable reopen intent once; it does not claim a full
        # scene source or execute any SDK import/save.
        from marvd_mcp.adapters.project import compile_open_project
        from marvd_mcp.atomic import sha256_file
        from marvd_mcp.garment_tools import GarmentPlanStore
        from marvd_mcp.owned_project_restore import (
            OwnedProjectRestoreUnknown,
            _tables,
            admit_owned_restore_operation,
            require_settled_owned_project_history,
            validated_owned_restore_transition,
        )
        from marvd_mcp.reimport_preservation import PreservationUnavailable
        from marvd_mcp.shared.codec import canonical_bytes, digest
        from marvd_mcp.workorder.native_garment_policy import (
            admit_native_garment_scope,
            issue_policy,
        )

        retained, record = GarmentPlanStore(engine.context.state_root).load(prepared["plan_id"])
        grant = issue_policy(
            accepted,
            bridge=bridge,
            plan=retained,
            record=record,
            capability_ids=tuple(sorted(bridge.bindings)),
        ).as_dict()
        with (
            bridge.job({'job_id': submitted['job_id'], 'policy_grant': grant}),
            session.native_job_budget(
                submitted['job_id'], spec.budget.native_calls, seconds=spec.budget.seconds
            ),
        ):
            admit_native_garment_scope(session, grant, initial)
            _tables(bridge.database)
            point_id, attempt = str(uuid.uuid4()), str(uuid.uuid4())
            path = bridge.output_roots[0] / "owned-project" / "policy-only.zprj"
            path.parent.mkdir(parents=True)
            path.write_bytes(b"immutable local policy fixture; not a native project roundtrip")
            saved = {"path": str(path), "project_sha256": sha256_file(path)}
            intent = {
                **saved,
                "grant_sha256": digest(grant),
                "lifecycle_id": observed_scope["lifecycle_id"],
                "prior_document": observed_scope["document"],
            }
            with bridge.database.transaction() as connection:
                connection.execute(
                    "INSERT INTO owned_project_checkpoints VALUES(?,?,?,'captured',?)",
                    (submitted["job_id"], point_id, digest(grant), canonical_bytes(saved)),
                )
                connection.execute(
                    "INSERT INTO owned_project_restores VALUES(?,?,?,'prepared',?,NULL)",
                    (attempt, submitted["job_id"], point_id, canonical_bytes(intent)),
                )
            operation = compile_open_project(str(path))
            baseline = len(fixture.calls)
            changed = compile_open_project(str(path.parent / "another.zprj"))
            with pytest.raises(PreservationUnavailable, match="INTENT_CHANGED"):
                admit_owned_restore_operation(
                    session, changed, bridge.bindings[operation["capability_id"]], grant
                )
            assert admit_owned_restore_operation(
                session, operation, bridge.bindings[operation["capability_id"]], grant
            )
            with pytest.raises(PreservationUnavailable, match="INTENT_REQUIRED"):
                admit_owned_restore_operation(
                    session, operation, bridge.bindings[operation["capability_id"]], grant
                )
            with bridge.database.transaction() as connection:
                connection.execute(
                    "UPDATE owned_project_restores SET state='unknown' WHERE attempt_id=?",
                    (attempt,),
                )
            with pytest.raises(PreservationUnavailable, match="VERIFIED_TRANSITION_UNAVAILABLE"):
                validated_owned_restore_transition(
                    session, grant["owned_project"]["observation_sha256"]
                )
            # Same durable history check used before adapter capture/restore,
            # without inventing a qualified full-scene observer for its ctor.
            with pytest.raises(OwnedProjectRestoreUnknown, match="OBSERVE_ONLY"):
                require_settled_owned_project_history(bridge.database, submitted["job_id"])
            with bridge.database.transaction() as connection:
                connection.execute(
                    "DELETE FROM owned_project_restores WHERE attempt_id=?", (attempt,)
                )
                connection.execute(
                    "UPDATE owned_project_checkpoints SET state='unknown' WHERE checkpoint_id=?",
                    (point_id,),
                )
            with pytest.raises(OwnedProjectRestoreUnknown, match="OBSERVE_ONLY"):
                require_settled_owned_project_history(bridge.database, submitted["job_id"])
            assert len(fixture.calls) == baseline  # Pure authority/journal operations.
    for status in ("interrupted", "quality_failed", "unverified"):
        for effect in ("none", "partial", "applied", "unknown"):
            classified = classify_job_result(
                {"status": status, "effect_state": effect}, mutation=True
            )
            assert classified["effect_state"] == effect
            assert classified["state"] == (
                "unknown" if status == "unverified" or effect == "unknown" else "failed"
            )
    engine.close()
