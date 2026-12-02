"""Actual NativeSession -> signed queue -> SDK wrapper -> signed receipt chain."""

import importlib.util
import json
import math
import sys
import threading
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

from marvd_mcp.bundle import install_plugin_bundle
from marvd_mcp.native_runtime import (
    NativeBridge,
    NativeJobBudget,
    NativeJobBudgetUncertain,
    NativeSession,
)
from marvd_mcp.shared.codec import canonical_bytes, digest
from marvd_mcp.shared.protocol import InstanceIdentity, make_receipt

REPO = Path(__file__).resolve().parents[1]


def make_native_budget_session(
    tmp_path,
    monkeypatch,
    *,
    md_build="offline-native-budget",
    owned_restore_contract=False,
    geometry_mutations=False,
    simulation_controls=False,
):
    """Fake SDK/UI delivery only; real session, preparation, journal and signatures."""
    calls = []
    state = {"path": str(tmp_path / "scene.zprj"), "withhold": False, "held": []}

    def native(name, function, signature):
        def invoke(*args):
            calls.append(name)
            return function(*args)

        invoke.__doc__ = signature
        return invoke

    modules = {
        "pattern_api": SimpleNamespace(
            GetPatternCount=native("patterns", lambda: 0, "GetPatternCount() -> int")
        ),
        "fabric_api": SimpleNamespace(
            GetFabricCount=native(
                "fabrics", lambda current=False: 0, "GetFabricCount(_bCurrentColorway: bool) -> int"
            )
        ),
        "utility_api": SimpleNamespace(
            GetProjectNameW=native("project", lambda: "scene", "GetProjectNameW() -> str"),
            GetProjectFilePathW=native(
                "path", lambda: state["path"], "GetProjectFilePathW() -> str"
            ),
            GetCLOVersion=native("version", lambda: md_build, "GetCLOVersion() -> str"),
        ),
        "ApiTypes": SimpleNamespace(),
    }
    if simulation_controls:

        def unexpected_solver_call(*args):
            raise AssertionError("Observation-only fixture entered solver control")

        for signature in (
            "Simulate(arg0: int) -> bool",
            "GetSimulationQuality() -> Tuple[int, int]",
            "SetSimulationQuality(arg0: int, arg1: int) -> None",
        ):
            name = signature.split("(")[0]
            setattr(modules["utility_api"], name, native(name, unexpected_solver_call, signature))
    if geometry_mutations:
        from copy import deepcopy

        from test_pattern_dimension import documents

        state.update(
            points=[[0.0, 0.0], [100.0, 0.0], [100.0, 150.0], [0.0, 150.0]],
            internal=None,
            throw_after_move=False,
            moved=False,
            metadata_shapes=1,
        )

        def geometry():
            raw = json.loads(documents(state["points"], index=0, name="Owned")[0])
            if state["internal"] is not None:
                points, closed = state["internal"]
                children = raw["Pattern InputInformation"][0]["Children Information"]
                children[0]["Children shape count"] = "3"
                children.append(
                    {
                        "Shape index": "1",
                        "Shape type": "Synthetic internal",
                        "PointList": [{"Point count": str(len(points))}]
                        + [
                            {
                                "Point index": str(i),
                                "Point positionX": p[0],
                                "Point positionY": p[1],
                            }
                            for i, p in enumerate(points)
                        ],
                        "LineList": [
                            {"Line count": str(len(points) if closed else len(points) - 1)}
                        ]
                        + [
                            {
                                "Line index": str(i),
                                "Line type": "Straight type",
                                "Line length": math.dist(
                                    points[i][:2], points[(i + 1) % len(points)][:2]
                                ),
                            }
                            for i in range(len(points) if closed else len(points) - 1)
                        ],
                    }
                )
            return json.dumps(raw)

        def input_information(i):
            if state["throw_after_move"] and state["moved"]:
                raise RuntimeError("Synthetic mandatory readback failure")
            return geometry() if i == 0 else "unchanged-existing-geometry"

        def move(i, point, x, y):
            state["points"][point] = [x, y]
            state["moved"] = True

        def create(i, points, closed):
            state["internal"] = (deepcopy(points), closed)
            return 0  # Creation ordinal is not promoted to an observed child address.

        class CloApiInternalShape:
            @property
            def name(self):
                calls.append("shape.name")
                return "Synthetic internal"

            @property
            def lines(self):
                calls.append("shape.lines")
                return []

        pattern = modules["pattern_api"]
        pattern.GetPatternCount = native("patterns", lambda: 2, "GetPatternCount() -> int")
        pattern.GetPatternPieceName = native(
            "pattern-name",
            lambda i: "Owned" if i == 0 else "Existing",
            "GetPatternPieceName(arg0: int) -> str",
        )
        pattern.GetPatternInputInformation = native(
            "input", input_information, "GetPatternInputInformation(arg0: int) -> str"
        )
        pattern.GetPatternLineInfo = native(
            "lines",
            lambda i: documents(state["points"], index=i, name="Owned")[1],
            "GetPatternLineInfo(arg0: int) -> str",
        )
        pattern.GetSeamlinePairGroupCount = native(
            "seam-count", lambda: 0, "GetSeamlinePairGroupCount() -> int"
        )
        pattern.GetSeamlinePairGroupListInPattern = native(
            "memberships", lambda i: [], "GetSeamlinePairGroupListInPattern(arg0: int) -> List[int]"
        )
        pattern.MovePatternPoint = native(
            "move", move, "MovePatternPoint(arg0: int, arg1: int, arg2: float, arg3: float) -> None"
        )
        pattern.CreateInternalShapeWithPoints = native(
            "create-internal",
            create,
            'CreateInternalShapeWithPoints(arg0: int, arg1: List[Tuple[float, float, '
            'int]], arg2: bool) -> int',
        )
        modules["fabric_api"].GetFabricIndexForPattern = native(
            "assignment", lambda i: 0, "GetFabricIndexForPattern(arg0: int) -> int"
        )
        modules["utility_api"].GetInternalShapeInformation = native(
            "internal-metadata",
            lambda i: [CloApiInternalShape() for _ in range(state["metadata_shapes"])],
            "GetInternalShapeInformation(arg0: int) -> List[CloApiInternalShape]",
        )
        state["geometry"] = geometry  # Pure fixture state renderer, no SDK entry.
    if owned_restore_contract:
        from marvd_mcp.adapters.project import ZPRJ_FIELDS

        class ImportZPRJOption:
            def __init__(self):
                for name, kind in ZPRJ_FIELDS.items():
                    setattr(self, name, False if kind == "bool" else 0.0)

        def forbidden_reopen(*args):
            raise AssertionError("Policy-only case must not execute a native reopen")

        modules["ApiTypes"].ImportZPRJOption = ImportZPRJOption
        modules["import_api"] = SimpleNamespace(
            ImportZprjW=native(
                "reopen",
                forbidden_reopen,
                "ImportZprjW(arg0: str, arg1: Marvelous::ImportZPRJOption) -> bool",
            )
        )
    for name, module in modules.items():
        monkeypatch.setitem(sys.modules, name, module)
    spec = importlib.util.spec_from_file_location(
        "marvd_mcp._native_session_budget_test", REPO / "plugin/marvd_mcp_v3.py"
    )
    plugin = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, plugin)
    spec.loader.exec_module(plugin)
    bindings = {}
    for workflow in ("list_patterns", "list_fabrics"):
        row = {
            "profile_id": "core",
            "kind": "workflow",
            "module": None,
            "function": None,
            "workflow": workflow,
            "effects": ["scene_read"],
            "return_rule": "GetterValue",
            "required_postconditions": [],
        }
        row["contract_sha256"] = digest(row)
        bindings["workflow." + workflow] = row
    row = {
        "profile_id": "core",
        "kind": "api",
        "module": "pattern_api",
        "function": "GetPatternCount",
        "workflow": None,
        "effects": ["scene_read"],
        "return_rule": "GetterValue",
        "signature": "GetPatternCount() -> int",
        "required_postconditions": [],
    }
    row["contract_sha256"] = digest(row)
    bindings["api.pattern_api.GetPatternCount"] = row
    if simulation_controls:
        solver = {
            "profile_id": "core",
            "kind": "api",
            "module": "utility_api",
            "function": "Simulate",
            "workflow": None,
            "effects": ["scene_write"],
            "return_rule": "BooleanSuccess",
            "signature": modules["utility_api"].Simulate.__doc__,
            "required_postconditions": ["fixed_steps_completed"],
            "postcondition_adapter": "fixed_steps_completed",
            "max_call_steps": 10,
        }
        solver["contract_sha256"] = digest(solver)
        bindings["api.utility_api.Simulate"] = solver
    if geometry_mutations:
        for function, adapter, rule in (
            ("MovePatternPoint", "pattern_point_absolute_moved", "VoidReadback"),
            ("CreateInternalShapeWithPoints", "internal_shape_geometry_delta", "NonNegativeIndex"),
        ):
            row = {
                "profile_id": "core",
                "kind": "api",
                "module": "pattern_api",
                "function": function,
                "workflow": None,
                "effects": ["scene_read", "scene_write"],
                "return_rule": rule,
                "signature": getattr(modules["pattern_api"], function).__doc__,
                "required_postconditions": [adapter],
                "postcondition_adapter": adapter,
            }
            row["contract_sha256"] = digest(row)
            bindings["api.pattern_api." + function] = row
    if owned_restore_contract:
        row = {
            "profile_id": "core",
            "kind": "api",
            "module": "import_api",
            "function": "ImportZprjW",
            "workflow": None,
            "effects": ["scene_read", "scene_write", "destructive"],
            "return_rule": "BoolSuccess",
            "signature": "ImportZprjW(arg0: str, arg1: Marvelous::ImportZPRJOption) -> bool",
            "required_postconditions": ["project_path_matches"],
            "postcondition_adapter": "project_path_matches",
        }
        row["contract_sha256"] = digest(row)
        bindings["api.import_api.ImportZprjW"] = row
        row = {
            "profile_id": "core",
            "kind": "workflow",
            "module": None,
            "function": None,
            "workflow": "scene_info",
            "effects": ["scene_read"],
            "return_rule": "GetterValue",
            "required_postconditions": [],
        }
        row["contract_sha256"] = digest(row)
        bindings["workflow.scene_info"] = row
    root = tmp_path / "state" / "v3"
    key = root / "secret-v3.bin"
    deployment = install_plugin_bundle(
        tmp_path / "bundles",
        sidecar_path=tmp_path / "bridge-v3.json",
        state_root=root,
        artifact_roots=[tmp_path / "artifacts"],
        secret_ref="file:" + str(key),
        source_root=REPO,
        native_bindings=bindings,
    )
    root.mkdir(parents=True, exist_ok=True)
    key.write_bytes(b"native-session-budget-test-secret")
    deployment_path = tmp_path / "deployment.json"
    deployment_path.write_bytes(canonical_bytes(deployment))
    bridge = NativeBridge(deployment_path, allow_local_edits=geometry_mutations)
    identity = InstanceIdentity(4124, "2026-09-22T00:00:00+00:00", "b" * 64, str(uuid.uuid4()))
    session = NativeSession(bridge, identity, {})
    from marvd_mcp.state import InstanceCoordinator, StateDatabase

    # Separate ports share durable state; host transport remains fail-fast.
    kernel_coordinator = InstanceCoordinator(
        StateDatabase(bridge.database.path, clock=time.time, busy_timeout=1)
    )
    helpers = plugin._legacy_helpers(REPO / "plugin/marvd_mcp_dispatcher.py", bridge.config)
    helpers["V3_MD_BUILD"] = plugin._bootstrap_build(
        {
            "pid": identity.pid,
            "process_created_at": identity.process_created_at,
            "executable_identity": identity.executable_identity,
        }
    )
    helpers["V3_PLUGIN_CODE_HASH"] = digest(
        {
            path: checksum
            for path, checksum in bridge.manifest["files"].items()
            if path.endswith(".py")
        }
    )
    # The transport wake is simulated input delivery. SDK dispatch still occurs
    # on this test's actual main thread, outside DispatcherClient's delivery thread.
    monkeypatch.setattr(session, "_require_background_pump", lambda timeout: {"state": "ready"})
    monkeypatch.setattr(session, "_pump_trigger", lambda request_id, timeout: None)
    original_write = plugin.DispatcherPortV3.write_result
    queue = plugin.QueuePaths(root / "queue", identity)

    def write_result(port, request_id, result):
        if state["withhold"]:
            receipt = make_receipt(port._request(request_id), result, port.secret)
            state["held"].append((port, request_id, result))
            return receipt
        return original_write(port, request_id, result)

    monkeypatch.setattr(plugin.DispatcherPortV3, "write_result", write_result)

    def invoke(callback):
        answer = {}

        def run():
            try:
                answer["result"] = callback()
            except BaseException as error:
                answer["error"] = error

        thread = threading.Thread(target=run)
        thread.start()
        deadline = time.monotonic() + 10
        while thread.is_alive() and time.monotonic() < deadline:
            if queue.inbox.exists() and any(queue.inbox.glob("*.json")):
                plugin.dispatch_one(
                    config=bridge.config,
                    instance=identity,
                    secret=bridge.secret,
                    bindings=bridge.bindings,
                    helpers=helpers,
                    coordinator=kernel_coordinator,
                )
            time.sleep(0.001)
        thread.join(0.1)
        assert not thread.is_alive(), "Fake SDK transport failed to finish"
        if "error" in answer:
            raise answer["error"]
        return answer["result"]

    manifest = invoke(lambda: session.read("runtime_manifest"))
    assert manifest["native_call_budget_contract"] == "actual_native_calls_v1"
    assert session._native_budget_advertisement["receipt_sha256"]
    if geometry_mutations or simulation_controls:
        from marvd_mcp.contracts import runtime_fingerprint

        # Bind the synthetic SDK signatures to its actual observed fixture
        # runtime. This is test installer policy, never a production calibration.
        for binding in bridge.bindings.values():
            if "scene_write" in binding["effects"]:
                binding["runtime_fingerprint"] = runtime_fingerprint(manifest)
                binding["contract_sha256"] = digest(
                    {key: value for key, value in binding.items() if key != "contract_sha256"}
                )
    calls.clear()  # Discovery happened before the accepted parent job.
    operation = {
        "kind": "api",
        "capability_id": "api.pattern_api.GetPatternCount",
        "module": "pattern_api",
        "function": "GetPatternCount",
        "workflow": None,
        "args": [],
        "kwargs": {},
    }
    return SimpleNamespace(
        session=session,
        bridge=bridge,
        invoke=invoke,
        calls=calls,
        state=state,
        operation=operation,
        release=lambda: original_write(*state["held"].pop(0)),
    )


def test_native_parent_budget_signed_counts_persist_and_unknown_only_observes(
    tmp_path, monkeypatch
):
    fixture = make_native_budget_session(tmp_path, monkeypatch)
    session, bridge, invoke = fixture.session, fixture.bridge, fixture.invoke
    parent = str(uuid.uuid4())
    with bridge.job({"job_id": parent}):
        with session.native_job_budget(parent, 7) as budget:
            assert NativeJobBudget.require_active(session, job_id=parent, limit=7) is budget
            invoke(lambda: session.read("scene_info"))
            invoke(lambda: session.call(fixture.operation))
            assert budget.used == len(fixture.calls) == 6 and budget.remaining == 1
        with session.native_job_budget(parent, 7) as budget:
            assert budget.used == 6
            invoke(lambda: session.call(fixture.operation))
            assert budget.used == len(fixture.calls) == 7 and budget.remaining == 0
            no_budget = invoke(lambda: session.call(fixture.operation))
            assert (
                no_budget["api_outcome"] == "not_called"
                and no_budget["native_call_budget"]["used"] == 0
            )
            assert len(fixture.calls) == 7
        with (
            pytest.raises(ValueError, match='IMMUTABLE_SCOPE_CHANGED'),
            session.native_job_budget(parent, 8),
        ):
            pass
        # A new host session reauthenticates the original signed discovery;
        # it performs zero free SDK probes after parent acceptance.
        restored = NativeSession(bridge, session.instance, {})
        entered = len(fixture.calls)
        with restored.native_job_budget(parent, 7) as same:
            assert same.used == 7 and same.remaining == 0
            assert restored._native_budget_advertisement["receipt_sha256"]
            assert len(fixture.calls) == entered

    late_parent = str(uuid.uuid4())
    with bridge.job({"job_id": late_parent}):
        invoke(lambda: session.call(fixture.operation))
        with (
            pytest.raises(ValueError, match='STARTED_LATE'),
            session.native_job_budget(late_parent, 4),
        ):
            pass
    unknown_parent = str(uuid.uuid4())
    with bridge.job({"job_id": unknown_parent}):
        with session.native_job_budget(unknown_parent, 2) as budget:
            invoke(lambda: session.call(fixture.operation))
            assert budget.used == 1
            fixture.state["withhold"] = True
            uncertain = invoke(lambda: session.call(fixture.operation, timeout=0.5))
            assert uncertain["transport_state"] == "uncertain" and budget.state == "unknown"
            entered = len(fixture.calls)
            with pytest.raises(NativeJobBudgetUncertain):
                invoke(lambda: session.call(fixture.operation))
            assert len(fixture.calls) == entered
            fixture.state["withhold"] = False
            fixture.release()  # The real delayed signed SDK receipt, not a canned result.
            settled = budget.reconcile()
            assert settled["used_confirmed"] == 2 and settled["remaining_confirmed"] == 0
            assert settled["state"] == "unknown" and settled["pending_request_id"] is None
            with pytest.raises(NativeJobBudgetUncertain):
                NativeJobBudget.require_active(session, job_id=unknown_parent, limit=2)
            assert len(fixture.calls) == entered
        with (
            session.native_job_budget(unknown_parent, 2),
            pytest.raises(NativeJobBudgetUncertain),
        ):
            NativeJobBudget.require_active(session, job_id=unknown_parent, limit=2)


def test_geometry_mutation_reserves_actual_mandatory_tail_and_counts_optional_dto(
    tmp_path, monkeypatch
):
    from marvd_mcp.shared.codec import NativeCodec

    fixture = make_native_budget_session(tmp_path, monkeypatch, geometry_mutations=True)
    session, bridge, state = fixture.session, fixture.bridge, fixture.state
    advertised = session._runtime_snapshot["native_call_budget_bounded_postcondition_adapters"]
    assert {"pattern_point_absolute_moved", "internal_shape_geometry_delta"} <= set(advertised)

    def operation(function, args):
        return {
            "kind": "api",
            "capability_id": "api.pattern_api." + function,
            "module": "pattern_api",
            "function": function,
            "workflow": None,
            "args": args,
            "kwargs": {},
        }

    def run(op, limit):
        fixture.calls.clear()
        parent = str(uuid.uuid4())
        guard = {
            "pattern": {"index": 0, "name": "Owned"},
            "pattern_input_sha256": digest(state["geometry"]()),
        }
        with bridge.job({"job_id": parent}), session.native_job_budget(parent, limit) as budget:
            result = fixture.invoke(lambda: session.call(op, target_preconditions=guard))
            if budget.state == "unknown":
                with pytest.raises(NativeJobBudgetUncertain):
                    _ = budget.used
                used = budget.reconcile()["used_confirmed"]
                with pytest.raises(NativeJobBudgetUncertain):
                    fixture.invoke(lambda: session.call(op, target_preconditions=guard))
            else:
                used = budget.used
            assert used == len(fixture.calls)
            assert (
                result["native_call_budget"]["used"] == len(fixture.calls) - 5
            )  # Signed scene_info pre-read.
            return result, used

    move = operation("MovePatternPoint", [0, 1, 110.0, 0.0])
    result, move_cost = run(move, 1000)
    assert result["effect_state"] == "applied" and result["postcondition_state"] == "passed", result
    assert fixture.calls.count("move") == 1 and fixture.calls.count("lines") == 2
    assert move_cost == 40
    assert move_cost < 132  # n=2 reserves its exact 12-call primary/readback, not the n=32 maximum.
    state["points"][1], state["moved"] = [100.0, 0.0], False
    refused, refused_cost = run(move, move_cost - 1)
    assert refused["reason_code"] == "NATIVE_CALL_BUDGET_INSUFFICIENT"
    assert refused["effect_state"] == "none" and refused["native_started"] is True
    assert "move" not in fixture.calls and state["points"][1] == [100.0, 0.0]
    assert refused_cost < move_cost - 1

    internal = operation(
        "CreateInternalShapeWithPoints",
        [0, [[20.0, 30.0, 0], [80.0, 30.0, 0], [80.0, 90.0, 0]], False],
    )
    created, internal_cost = run(internal, 1000)
    assert created["effect_state"] == "applied" and created["postcondition_state"] == "passed", (
        created
    )
    assert fixture.calls.count("create-internal") == fixture.calls.count("internal-metadata") == 1
    assert fixture.calls.count("shape.name") == fixture.calls.count("shape.lines") == 1
    assert internal_cost == 22
    state["internal"] = None
    refused, _ = run(internal, internal_cost - 3)
    assert (
        refused["reason_code"] == "NATIVE_CALL_BUDGET_INSUFFICIENT"
        and refused["effect_state"] == "none"
    )
    assert "create-internal" not in fixture.calls and state["internal"] is None
    # Optional metadata descriptors cannot consume the mandatory geometry tail.
    # A larger returned list cannot start descriptors without its whole optional
    # allowance. Two leftover calls cannot cover four shapes' eight properties.
    state["metadata_shapes"] = 4
    limited, limited_cost = run(internal, internal_cost)
    assert limited["effect_state"] == "applied" and limited["postcondition_state"] == "passed", (
        limited
    )
    observed = NativeCodec().decode(limited["result"])["postcondition"]
    assert observed["native_child_address_verified"] is False
    assert (
        observed["internal_line_schema"]["reason_code"]
        == "OPTIONAL_INTERNAL_METADATA_BUDGET_UNAVAILABLE"
    )
    assert "shape.name" not in fixture.calls and "shape.lines" not in fixture.calls
    assert limited_cost == 20 and limited["native_call_budget"]["remaining"] == 2
    state["internal"], state["throw_after_move"], state["moved"] = None, True, False
    unknown, unknown_cost = run(move, 1000)
    assert unknown["effect_state"] == "unknown" and unknown["postcondition_state"] == "unavailable"
    assert (
        fixture.calls.count("move") == 1
    )  # Mandatory getter failure never retries the entered setter.
    assert unknown_cost == 30  # The failing mandatory SDK getter is still an entered call.
