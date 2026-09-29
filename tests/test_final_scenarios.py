"""Final scenario adapters use scripted native ports, not native qualification."""

from contextlib import contextmanager
from copy import deepcopy
from types import SimpleNamespace
from uuid import uuid4

import pytest

from marvd_mcp.shared.codec import NativeCodec, digest
from marvd_mcp.workflows.final_scenarios import FinalScenarioRunner


@pytest.fixture
def scenario_port(tmp_path, monkeypatch):
    from marvd_mcp.scene.snapshots import ObservedSnapshot

    class Session:
        def __init__(self):
            self.document_id = "doc"
            self.topology_epoch = 0
            self.document_generation = 1
            self.instance = SimpleNamespace(key="instance", to_dict=lambda: {"pid": 1})
            self.state = {"document_id": "doc", "topology_epoch": 0, "patterns": [], "fabrics": []}
            caps = [
                "import_api.ImportZpac",
                "pattern_api.GetArrangementList",
                "pattern_api.SetArrangement",
                "pattern_api.GetArrangementOfPattern",
                "fabric_api.GetFabricIndexForPattern",
                "export_api.GetAvatarCount",
            ]
            self.bridge = SimpleNamespace(
                bindings={"api." + c: {} for c in caps},
                domain_profiles={"recipe": {"observed": {}}},
                observation_adapters={},
                job_context={"policy_grant": {"mutation": True, "fixture_ref": "owned"}},
            )
            self.calls, self.placements, self.restores = [], {}, 0

        def inspect(self):
            return ObservedSnapshot(deepcopy(self.state), self)

        @contextmanager
        def writer(self):
            yield

        def checkpoint(self, record):
            self.original = deepcopy(self.state)
            return {"valid": True, "snapshot": deepcopy(self.state)}

        def read(self, workflow):
            assert workflow == "runtime_manifest"
            return {"fixture": "synthetic-runtime"}

        def call(self, operation, **kwargs):
            assert self.bridge.job_context["policy_grant"]["mutation"]
            # Each call declares exactly what its installed binding requires (r35, r39).
            required = {
                "GetFabricIndexForPattern": {"target_resolved"},
                "GetSeamlinePairGroupCount": {"scene_observed"},
                "GetSeamlinePairGroupName": {"target_resolved"},
                "GetArrangementList": {"scene_observed"},
                "SetArrangement": {"target_resolved", "arrangement_point_observed"},
            }
            assert required.get(operation["function"], set()) <= set(
                kwargs.get("observed_preconditions", ())
            )
            self.calls.append(operation)
            fn, args = operation["function"], operation["args"]
            if fn == "ImportZpac":
                self.state["patterns"] = [
                    {"index": i, "ref": str(i), "name": n, "resolution": "resolved"}
                    for i, n in enumerate(("front", "back"))
                ]
                value = True
            elif fn == "GetAvatarCount":
                value = 1
            elif fn == "GetFabricIndexForPattern":
                value = args[0]
            elif fn == "GetArrangementList":
                value = [
                    {
                        "ArrangementIndex": str(i),
                        "ArrangementName": n,
                        "ArrangementOffsetX": "0",
                        "ArrangementOffsetY": "0",
                        "ArrangementOffsetZ": "0",
                        "ArrangementOrientation": "0",
                        "ArrangementType": "Flat",
                    }
                    for i, n in enumerate(("Front", "Back"))
                ]
            elif fn == "SetArrangement":
                self.placements[args[0]] = ("Front", "Back")[args[1]]
                value = None
            elif fn == "GetArrangementOfPattern":
                value = {"ArrangementName": self.placements.get(args[0], "")}
            else:
                raise AssertionError(fn)
            return dict(
                request_id=str(uuid4()),
                transport_state="responded",
                api_outcome="success",
                postcondition_state="passed",
                effect_state="applied" if fn.startswith(("Set", "Import")) else "none",
                native_started=True,
                result=NativeCodec().encode({"native_return": value}),
                evidence_origin="scripted",
                artifacts=[],
            )

    session = Session()

    def geometry(actual, ref):
        assert actual is session
        return {
            "geometry": {
                "outline": {
                    "area_mm2": 15000.0,
                    "edges": [{"start_mm": p} for p in [[0, 0], [100, 0], [100, 150], [0, 150]]],
                }
            },
            "unit_binding": {"unit": "mm"},
            "native_receipts": [],
        }

    monkeypatch.setattr("marvd_mcp.workflows.final_scenarios.inspect_pattern_geometry", geometry)
    monkeypatch.setattr(
        "marvd_mcp.garment_import_probe.garment_import_binding",
        lambda *a, **k: ({}, {"typed-options": "fixture"}),
    )

    def restore(actual, checkpoint, expected):
        assert actual is session and expected == session.state
        session.state = deepcopy(checkpoint["snapshot"])
        session.restores += 1
        return {"valid": True}

    context = SimpleNamespace(state_root=tmp_path, domain_factories={})
    return session, context, restore


def test_garment_import_calls_typed_native_and_restores_owned_checkpoint(scenario_port, tmp_path):
    from marvd_mcp.atomic import sha256_file

    session, context, restore = scenario_port
    source = tmp_path / "owned.zpac"
    source.write_bytes(b"synthetic-zpac")
    runner = FinalScenarioRunner(context, session, restore)
    result = runner.run(
        "final.garment",
        {
            "source": {"path": str(source), "sha256": sha256_file(source)},
            "recipe_profile": "observed",
        },
        lambda: False,
    )
    assert result["status"] == "completed"
    assert session.calls[0]["function"] == "ImportZpac"
    assert result["observations"]["final"]["panels"][0]["width_mm"] == 100
    assert session.restores == 1 and session.state["patterns"] == []


def test_arrangement_resolves_real_catalog_indices_and_reads_back(scenario_port):
    session, context, restore = scenario_port
    session.state["patterns"] = [
        {"index": i, "ref": str(i), "name": n, "resolution": "resolved"}
        for i, n in enumerate(("front", "back"))
    ]
    result = FinalScenarioRunner(context, session, restore).run(
        "final.arrangement",
        {
            "recipe_profile": "observed",
            "placements": [
                {"pattern_name": "front", "arrangement_name": "Front"},
                {"pattern_name": "back", "arrangement_name": "Back"},
            ],
        },
        lambda: False,
    )
    assert [r["args"] for r in session.calls if r["function"] == "SetArrangement"] == [
        [0, 0],
        [1, 1],
    ]
    assert [p["arrangement"] for p in result["surface_observations"]["panels"]] == ["Front", "Back"]
    assert session.restores == 1


def test_unknown_native_import_does_not_restore_or_retry(scenario_port, tmp_path):
    from marvd_mcp.atomic import sha256_file

    session, context, restore = scenario_port
    source = tmp_path / "owned.zpac"
    source.write_bytes(b"fixture")
    calls = []

    def uncertain(operation, **kwargs):
        calls.append(operation)
        raise TimeoutError("REQUEST_UNCERTAIN")

    session.call = uncertain
    with pytest.raises(TimeoutError):
        FinalScenarioRunner(context, session, restore).run(
            "final.garment",
            {
                "source": {"path": str(source), "sha256": sha256_file(source)},
                "recipe_profile": "observed",
            },
            lambda: False,
        )
    assert len(calls) == 1 and session.restores == 0


def test_missing_advanced_identity_contract_never_returns_success(scenario_port):
    session, context, restore = scenario_port
    with pytest.raises(ValueError, match="FINAL_REVIEWED_RETOPOLOGY_OBSERVER_UNAVAILABLE"):
        FinalScenarioRunner(context, session, restore).run(
            "final.advanced", {"domain": "retopology"}, lambda: False
        )
    assert session.calls == [] and session.restores == 0


def test_read_seal_preserves_actual_plan_id_and_broker_plan_storage(tmp_path, monkeypatch):
    from test_broker_plan_job import ScriptedBackend

    from marvd_mcp.broker.worker import plan_runner, read_runner
    from marvd_mcp.workflows.runner import WorkflowRunner

    backend = ScriptedBackend()
    entered = []

    @contextmanager
    def job(binding):
        entered.append(binding)
        yield

    bridge = SimpleNamespace(root=tmp_path, secret=b"s" * 32, job=job, session=lambda pid: backend)
    monkeypatch.setattr(
        "marvd_mcp.bootstrap.create_v3_runtime",
        lambda *a, **k: SimpleNamespace(bridge=bridge, close=lambda: None),
    )
    sealed = read_runner(
        {
            "kind": "domain.read",
            "job_id": "seal",
            "request": {
                "deployment": "D:/candidate.json",
                "pid": 1,
                "payload": {
                    "inspection": "seal",
                    "edits": [{"kind": "rename", "pattern_ref": "front", "name": "F06"}],
                    "output_path": None,
                },
            },
        }
    )
    assert sealed["plan_status"] == "ready" and sealed["status"] == "ok"
    plan = WorkflowRunner(backend, tmp_path / "plans", bridge.secret).get(sealed["plan_id"])
    assert plan["snapshot"] == backend.state
    applied = plan_runner(
        {
            "kind": "domain.plan",
            "job_id": "apply",
            "request": {
                "deployment": "D:/candidate.json",
                "pid": 1,
                "plan_id": sealed["plan_id"],
                "approval_sha256": sealed["approval_sha256"],
            },
        }
    )
    assert applied["plan_id"] == sealed["plan_id"] and applied["status"] == "ok"
    assert backend.state["patterns"][0]["name"] == "F06" and [r["job_id"] for r in entered] == [
        "seal",
        "apply",
    ]


def test_restore_service_issues_and_verifies_existing_exact_checkpoint_grant(tmp_path):
    from marvd_mcp.broker.restore_grant import verify_restore_grant
    from marvd_mcp.broker.worker import JobExecutionContext, restore_final_checkpoint

    snapshot = {
        "instance": {"pid": 1},
        "document_id": "doc",
        "document_observation": {"document_generation": 1},
        "patterns": [],
        "fabrics": [],
    }
    checkpoint = {
        "snapshot": snapshot,
        "path": str(tmp_path / "checkpoint.zprj"),
        "sha256": "a" * 64,
        "document_id": "doc",
    }
    bridge = SimpleNamespace(job_context={"job_id": "job"}, restore_grant=None, secret=b"s" * 32)
    instance = SimpleNamespace(
        key=digest(snapshot["instance"]), to_dict=lambda: snapshot["instance"]
    )
    session = SimpleNamespace(
        bridge=bridge,
        instance=instance,
        document_id="doc",
        inspect=lambda: SimpleNamespace(value=snapshot),
    )
    checked = []

    def authorize(record):
        checked.append(
            verify_restore_grant(
                bridge.restore_grant,
                secret=bridge.secret,
                instance_key=instance.key,
                document_id="doc",
                document_generation=1,
                checkpoint=record["checkpoint"],
            )
        )

    session.authorize_restore = authorize
    session.restore = lambda cp: {"valid": True}
    policy = {"mutation": True, "fixture_ref": "owned", "allowed_output_roots": [str(tmp_path)]}
    job = {
        "job_id": "job",
        "policy": policy,
        "context": JobExecutionContext("job", "domain.recipe", None, 1, "broker", policy, True),
    }
    assert restore_final_checkpoint(job, session, checkpoint, snapshot)["valid"]
    assert checked[0]["fixture_ref"] == "owned" and bridge.restore_grant is None


def test_final_garment_dispatch_runs_in_actual_worker_job_context(
    scenario_port, tmp_path, monkeypatch, grant_mutation
):
    from marvd_mcp.atomic import sha256_file
    from marvd_mcp.broker.store import JobStore
    from marvd_mcp.broker.worker import JobWorker

    session, context, restore = scenario_port
    bridge = session.bridge
    bridge.job_context = None
    bound = []

    @contextmanager
    def job(binding):
        bound.append(binding)
        bridge.job_context = binding
        try:
            yield
        finally:
            bridge.job_context = None

    bridge.job = job

    def native_session(pid):
        assert bridge.job_context is not None
        return session

    bridge.session = native_session
    context.bridge = bridge
    context.close = lambda: None
    monkeypatch.setattr("marvd_mcp.bootstrap.create_v3_runtime", lambda *a, **k: context)
    monkeypatch.setattr(
        "marvd_mcp.broker.worker.restore_final_checkpoint", lambda job, s, cp, e: restore(s, cp, e)
    )
    source = tmp_path / "owned.zpac"
    source.write_bytes(b"fixture")
    store = JobStore(tmp_path / "broker")
    request = grant_mutation(
        store,
        {
            "deployment": str(tmp_path / "deployment.json"),
            "domain": "recipe",
            "profile_id": "final.garment",
            "pid": 1,
            "payload": {
                "source": {"path": str(source), "sha256": sha256_file(source)},
                "recipe_profile": "observed",
            },
        },
    )
    submitted = store.submit("domain.recipe", request)
    completed = JobWorker(store).run_once()
    assert completed["state"] == "completed", completed
    assert (
        bound[0]["job_id"] == submitted["job_id"] and bound[0]["policy_grant"]["mutation"] is True
    )
    assert bridge.job_context is None and session.restores == 1


def test_candidate_image_and_plan_seal_submit_without_direct_session(tmp_path, monkeypatch):
    import asyncio

    from mcp.shared.memory import create_connected_server_and_client_session

    from marvd_mcp.runtime_context import RuntimeContext
    from marvd_mcp.server import create_server

    def forbidden(*a, **k):
        pytest.fail("candidate tool called direct native session")

    bridge = SimpleNamespace(
        profile_version=4, deployment_path=tmp_path / "deployment.json", session=forbidden
    )
    server = create_server(RuntimeContext(state_root=tmp_path, bridge=bridge))
    server.marvd_engine.pattern_drafts = SimpleNamespace(
        load_scaled=lambda d: {"panels": []}, record=lambda d: {"scaled_sha256": "a" * 64}
    )
    submitted = []

    def submit(**kwargs):
        submitted.append(kwargs)
        return {"status": "submitted", "job_id": "job"}

    monkeypatch.setattr("marvd_mcp.domain_services.submit_domain_job", submit)

    async def exercise():
        async with create_connected_server_and_client_session(server) as client:
            commit = await client.call_tool(
                "md_pattern_from_image",
                {
                    "action": "commit",
                    "pid": 1,
                    "execution_policy_id": "policy",
                    "owned_fixture_ref": "owned",
                    "payload": {
                        "draft_id": "draft",
                        "recipe_profile": "outline_recipe",
                        "length_policy": {
                            "intent": "match",
                            "max_mismatch_ratio": 0.01,
                            "duplicate_policy": "reject",
                        },
                    },
                },
            )
            assert commit.structuredContent["status"] == "submitted"
            sealed = await client.call_tool("md_plan_seal", {"edits": [], "pid": 1})
            assert sealed.structuredContent["status"] == "submitted"

    try:
        asyncio.run(exercise())
    finally:
        server.close()
    assert (
        submitted[0]["kind"] == "domain.recipe"
        and submitted[0]["request"]["profile_id"] == "final.image"
    )
    assert submitted[0]["request"]["payload"]["scaled_sha256"] == "a" * 64
    assert (
        submitted[1]["kind"] == "domain.read"
        and submitted[1]["request"]["payload"]["inspection"] == "seal"
    )


def test_final_readback_recomputed_from_native_not_summary():
    from test_md2026_geometry import responses

    from marvd_mcp.workflows.final_scenarios import derive_surface_fields

    source, lines = responses()
    commands, receipts = {}, {}

    def record(rid, function, value, args, module="pattern_api"):
        commands[rid] = SimpleNamespace(
            request_view={
                "operation": {
                    "capability_id": f"api.{module}.{function}",
                    "function": function,
                    "args": args,
                }
            }
        )
        receipts[rid] = {
            "operation_result": {
                "api_outcome": "success",
                "native_started": True,
                "result": NativeCodec().encode({"native_return": value}),
            }
        }

    record("input", "GetPatternInputInformation", source, [1])
    record("lines", "GetPatternLineInfo", lines, [1])
    record("fabric", "GetFabricIndexForPattern", 2, [1], "fabric_api")
    record("avatar", "GetAvatarCount", 0, [], "export_api")
    raw = {
        "panels": [{"index": 1, "fabric_request_id": "fabric", "width_mm": 9999}],
        "avatar_request_id": "avatar",
        "geometry": [
            {
                "geometry": {"pattern_index": 1, "name": "Back"},
                "native_receipts": [{"request_id": "input"}, {"request_id": "lines"}],
            }
        ],
    }
    actual = derive_surface_fields(
        {"observations": {"final": raw}, "surface_observations": {"panels": [{"width_mm": 9999}]}},
        commands,
        receipts,
        lambda a: None,
    )
    assert actual["panels"][0]["width_mm"] == 10 and actual["panels"][0]["height_mm"] == 20
    assert actual["panels"][0]["fabric_index"] == 2 and actual["avatar_count"] == 0
    commands["fabric"].request_view["operation"]["args"] = [8]
    with pytest.raises(ValueError, match="COMMAND_MISMATCH"):
        derive_surface_fields({"observations": {"final": raw}}, commands, receipts, lambda a: None)


def test_image_commit_uses_typed_recipe_and_preserves_applied_geometry(scenario_port, monkeypatch):
    from marvd_mcp.workflows.recipes import Recipe

    session, context, restore = scenario_port
    session.bridge.sewing_contracts = {}
    session.bridge.domain_profiles["recipe"]["observed"] = {
        "native_unit": "mm",
        "mapping_tolerance_mm": 0.1,
    }
    scaled = {
        "panels": [
            {
                "id": "panel",
                "name": "Image panel",
                "width_mm": 100,
                "height_mm": 150,
                "points": [[0, 0, 0], [100, 0, 0], [100, 150, 0], [0, 150, 0]],
                "internal_lines": [],
            }
        ],
        "seams": [],
    }
    monkeypatch.setattr(
        "marvd_mcp.pattern_drafts.PatternDraftStore.load_scaled", lambda self, key: scaled
    )
    monkeypatch.setattr(
        "marvd_mcp.pattern_drafts.PatternDraftStore.record",
        lambda self, key: {"scaled_sha256": "a" * 64},
    )
    commits = []
    monkeypatch.setattr(
        "marvd_mcp.pattern_drafts.PatternDraftStore.mark_committed",
        lambda self, key, result: commits.append((key, result)),
    )

    class TypedRecipePort:
        def __init__(self, actual, **kwargs):
            assert actual is session and kwargs["native_unit"] == "mm"

        def run(self, recipe):
            assert isinstance(recipe, Recipe) and recipe.patterns[0].name == "Image panel"
            session.state["patterns"] = [
                {"index": 0, "ref": "0", "name": "Image panel", "resolution": "resolved"}
            ]
            return {"status": "completed", "created": [{"native_index": 0}]}

    monkeypatch.setattr("marvd_mcp.workflows.recipes.RecipeRunner", TypedRecipePort)
    result = FinalScenarioRunner(context, session, restore).run(
        "final.image",
        {
            "draft_id": "draft",
            "scaled_sha256": "a" * 64,
            "recipe_profile": "observed",
            "length_policy": {
                "intent": "match",
                "max_mismatch_ratio": 0.01,
                "duplicate_policy": "reject",
            },
        },
        lambda: False,
    )
    assert result["status"] == "completed" and commits and session.state["patterns"]
    assert session.restores == 0 and "restore" not in result


def _bounded_session(scenario_port, monkeypatch):
    session, context, restore = scenario_port
    session.state["patterns"] = [
        {"index": i, "ref": str(i), "name": n, "resolution": "resolved"}
        for i, n in enumerate(("front", "back"))
    ]
    session.placements = {0: "Front", 1: "Back"}
    session.bridge.bindings["api.utility_api.Simulate"] = {
        "max_call_steps": 16,
        "postcondition_adapter": "fixed_steps_completed",
    }
    session.bridge.bindings["api.export_api.ExportOBJW"] = {}
    resting = [[0.0, 0.0, 0.0], [0.1, 0.0, 0.0], [0.0, 0.15, 0.0]]
    samples = []

    def sampler(observer):
        def sample(simulation_request_id):
            samples.append(simulation_request_id)
            return {
                "positions": resting,
                "faces": [[0, 1, 2]],
                "topology_sha256": "t",
                "vertex_count": 3,
                "quantum": 0.5e-6,
                "evidence_id": "e",
                "request_id": str(uuid4()),
                "simulation_request_id": simulation_request_id,
            }

        return sample

    monkeypatch.setattr("marvd_mcp.settling_observation.obj_sampler", sampler)
    monkeypatch.setattr(
        FinalScenarioRunner, "settling_observer", lambda self: SimpleNamespace(records=[])
    )
    original = session.call

    def call(operation, **kwargs):
        if operation["function"] != "Simulate":
            return original(operation, **kwargs)
        session.calls.append(operation)
        return dict(
            request_id=str(uuid4()),
            transport_state="responded",
            api_outcome="success",
            postcondition_state="passed",
            effect_state="applied",
            native_started=True,
            result=NativeCodec().encode(
                {
                    "native_return": True,
                    "postcondition": {
                        "adapter": "fixed_steps_completed",
                        "observation_level": "native_completion_contract",
                        "completed_steps": operation["args"][0],
                    },
                }
            ),
        )

    session.call = call
    return session, context, restore, samples


def test_bounded_simulation_uses_native_completion_contract_without_inventing_settling(
    scenario_port, monkeypatch
):
    session, context, restore, samples = _bounded_session(scenario_port, monkeypatch)
    result = FinalScenarioRunner(context, session, restore).run(
        "final.simulation",
        {"profile_id": "bounded_native", "payload": {"steps": 3}, "recipe_profile": "observed"},
        lambda: False,
    )
    assert result["completed_steps"] == 3 and session.restores == 1
    assert len([c for c in session.calls if c["function"] == "Simulate"]) == 3
    assert samples[:2] == [None, None] and all(samples[2:]) and len(samples) == 5
    settling = result["settling_observations"]
    # A cloth that never moves can never be reported as settled, however many steps ran.
    assert len(settling) == 1 and settling[0]["array_changed"] is False
    assert [c["difference"]["linf"] for c in settling[0]["chunks"]] == [0.0, 0.0, 0.0]
    calibration = result["settling_calibration"]
    assert calibration["settling_verified"] is False
    assert "SETTLING_NO_MOTION_BEYOND_RESOLUTION" in calibration["limits"]
    assert "SIMULATION_SETTLING_NOT_OBSERVED" in result["unavailable_contracts"]


def test_bounded_simulation_without_an_installed_obj_profile_refuses_before_any_solver_call(
    scenario_port,
):
    session, context, restore = scenario_port
    session.state["patterns"] = [
        {"index": i, "ref": str(i), "name": n, "resolution": "resolved"}
        for i, n in enumerate(("front", "back"))
    ]
    session.placements = {0: "Front", 1: "Back"}
    session.bridge.bindings["api.utility_api.Simulate"] = {
        "max_call_steps": 16,
        "postcondition_adapter": "fixed_steps_completed",
    }
    session.bridge.bindings["api.export_api.ExportOBJW"] = {}
    with pytest.raises(ValueError, match="SETTLING_OBJ_EXPORT_PROFILE_UNAVAILABLE"):
        FinalScenarioRunner(context, session, restore).run(
            "final.simulation",
            {"profile_id": "bounded_native", "payload": {"steps": 3}, "recipe_profile": "observed"},
            lambda: False,
        )
    assert not [c for c in session.calls if c["function"] == "Simulate"] and session.restores == 0


def test_bounded_simulation_cancel_keeps_completed_chunks_without_restore(
    scenario_port, monkeypatch
):
    session, context, restore, samples = _bounded_session(scenario_port, monkeypatch)
    polls = iter([False] + [False] * 2 + [True] * 8)
    result = FinalScenarioRunner(context, session, restore).run(
        "final.simulation",
        {"profile_id": "bounded_native", "payload": {"steps": 8}, "recipe_profile": "observed"},
        lambda: next(polls),
    )
    assert result["status"] == "cancelled" and result["effect_state"] == "applied"
    assert result["completed_steps"] == 4 and len(result["simulation_native_chunks"]) == 2
    assert session.restores == 0 and "restore" not in result


def test_lifecycle_exports_run_before_the_checkpoint_restore(scenario_port, monkeypatch):
    """R03: a cache/export of the simulated state is taken before the scenario restores
    its checkpoint.
    """
    session, context, restore, samples = _bounded_session(scenario_port, monkeypatch)
    order = []
    original_restore = restore

    def recording_restore(*args, **kwargs):
        order.append("restore")
        return original_restore(*args, **kwargs)

    session.bridge.domain_profiles["export"] = {"usd_export": {}}
    context.domain_factories["export"] = lambda s, profile: (
        lambda payload, cancel=lambda: False: (
            order.append("export:" + profile) or {"status": "completed"}
        )
    )
    result = FinalScenarioRunner(context, session, recording_restore).run(
        "final.simulation",
        {
            "profile_id": "bounded_native",
            "payload": {"steps": 3},
            "recipe_profile": "observed",
            "exports": ["usd_export"],
        },
        lambda: False,
    )
    assert order == ["export:usd_export", "restore"]
    assert result["lifecycle_exports"][0]["state"] == "after_lifecycle_before_restore"


def _arranged(session):
    session.state["patterns"] = [
        {"index": i, "ref": str(i), "name": n, "resolution": "resolved"}
        for i, n in enumerate(("front", "back"))
    ]
    return {
        "placements": [
            {"pattern_name": "front", "arrangement_name": "Front"},
            {"pattern_name": "back", "arrangement_name": "Back"},
        ],
        "recipe_profile": "observed",
        "verify_persistence": True,
    }


def test_persistence_is_a_native_save_reopen_and_the_same_readback(scenario_port):
    """R04: the applied placements read back unchanged from the saved-and-reopened file."""
    session, context, restore = scenario_port
    result = FinalScenarioRunner(context, session, restore).run(
        "final.arrangement", _arranged(session), lambda: False
    )
    assert result["persistence"]["verified"] is True and result["persistence"]["mismatches"] == []
    assert (
        session.restores == 2
    )  # the persistence reopen, then the scenario's own checkpoint restore


def test_a_reopen_that_loses_the_applied_state_is_refused(scenario_port):
    session, context, restore = scenario_port

    def lossy(actual, checkpoint, expected):
        result = restore(actual, checkpoint, expected)
        session.placements = {}  # the saved file did not carry the placements
        return result

    with pytest.raises(ValueError, match="FINAL_PERSISTENCE_MISMATCH:PANELS"):
        FinalScenarioRunner(context, session, lossy).run(
            "final.arrangement", _arranged(session), lambda: False
        )
