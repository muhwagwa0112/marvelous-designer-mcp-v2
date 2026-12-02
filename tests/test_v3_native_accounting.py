"""One signed native boundary case, including legacy guard and postcondition reads."""

import importlib.util
import sys
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_candidate_profile_v4 import SECRET, _client, _leadership

from marvd_mcp.bundle import install_plugin_bundle
from marvd_mcp.ipc_v3 import QueuePaths
from marvd_mcp.native_runtime import NativeSession
from marvd_mcp.shared.codec import canonical_bytes, digest
from marvd_mcp.shared.config_codec import compute_config_digest
from marvd_mcp.shared.protocol import InstanceIdentity, iso_time, signed, validate_receipt
from marvd_mcp.state import InstanceCoordinator, PreparedActionStore, StateDatabase

REPO = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize(
    'version,limit,post_throws',
    (
        (3, 10, False),
        (3, 9, False),
        (3, 0, False),
        (3, 10, True),
        (4, 10, False),
    ),
)
def test_signed_v3_v4_count_legacy_guard_primary_and_postread_without_replay(
    tmp_path, monkeypatch, version, limit, post_throws
):
    spec = importlib.util.spec_from_file_location(
        "marvd_mcp._accounted_native_test", REPO / "plugin/marvd_mcp_v3.py"
    )
    plugin = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, plugin)
    spec.loader.exec_module(plugin)
    root = tmp_path / (str(version) + "-" + str(limit) + "-" + str(post_throws))
    state = root / "state" / "v3"
    deployment = install_plugin_bundle(
        root / "bundles",
        sidecar_path=root / "bridge-v3.json",
        state_root=state,
        artifact_roots=[root / "artifacts"],
        secret_ref="file:" + str(state / "secret-v3.bin"),
        source_root=REPO,
        profile_version=version,
        **({"authority_root": root / "authority"} if version == 4 else {}),
    )
    config = deployment["config"]
    state.mkdir(parents=True, exist_ok=True)
    (state / "secret-v3.bin").write_bytes(SECRET)
    identity = InstanceIdentity(4124, "2026-09-22T00:00:00+00:00", "b" * 64, str(uuid.uuid4()))
    database = StateDatabase(state / "state-v3.sqlite3", clock=time.time)
    document = str(root / "scene.zprj")
    operation = {
        "kind": "api",
        "capability_id": "api.pattern_api.SetPatternPieceName",
        "module": "pattern_api",
        "function": "SetPatternPieceName",
        "workflow": None,
        "args": [0, "new"],
        "kwargs": {
            "__marvd_guard_v3": {
                "project_path": document,
                "pattern": {"index": 0, "name": "old", "fabric_index": 0},
            }
        },
    }
    binding = {
        "profile_id": "core",
        **{k: operation[k] for k in ("kind", "module", "function", "workflow")},
        "effects": ["scene_write"],
        "return_rule": "VoidReadback",
        "contract_sha256": "c" * 64,
        "signature": "SetPatternPieceName(_patternIndex: int, _patternName: str) -> None",
        "required_postconditions": ["pattern_name_matches"],
        "postcondition_adapter": "pattern_name_matches",
    }
    budget = {
        "contract": "actual_native_calls_v1",
        "parent_job_id": str(uuid.uuid4()),
        "parent_limit": limit,
        "sequence": 0,
        "limit": limit,
        "previous_receipt_sha256": None,
    }
    calls, names = [], ["old"]

    def native(name, callback):
        def invoke(*args):
            calls.append(name)
            return callback(*args)

        return invoke

    def name_read(index):
        if post_throws and names[index] == "new":
            raise RuntimeError("synthetic native postread failure after entry")
        return names[index]

    pattern = SimpleNamespace(
        GetPatternCount=native("count", lambda: 1),
        GetPatternPieceName=native("name", name_read),
        SetPatternPieceName=native("set", lambda i, value: names.__setitem__(i, value)),
    )
    fabric = SimpleNamespace(
        GetFabricCount=native("fabrics", lambda current=False: 1),
        GetFabricIndexForPattern=native("assignment", lambda i: 0),
    )
    utility = SimpleNamespace(
        GetProjectNameW=native("project", lambda: "scene"),
        GetProjectFilePathW=native("path", lambda: document),
        GetCLOVersion=native("version", lambda: "synthetic"),
    )
    for name, module in (
        ("pattern_api", pattern),
        ("fabric_api", fabric),
        ("utility_api", utility),
    ):
        monkeypatch.setitem(sys.modules, name, module)
    helpers = plugin._legacy_helpers(REPO / "plugin/marvd_mcp_dispatcher.py", config)

    def reserve(original):
        # Trusted host fixture only: this case proves SDK counting and the
        # real durable reservation, not production manifest negotiation.
        bridge = SimpleNamespace(
            profile={},
            job_context={"job_id": budget["parent_job_id"]},
            database=database,
            config_sha256=compute_config_digest(config),
            secret=SECRET,
        )
        session = NativeSession(bridge, identity, {})
        session._runtime_snapshot = {
            "native_call_budget_contract": "actual_native_calls_v1",
            "native_call_budget_scope_contract": "native_session_parent_v1",
            "md_build": "synthetic",
            "python_abi": "synthetic",
            "plugin_hash": "a" * 64,
            "modules": {},
            "option_types": [],
        }
        session._native_budget_advertisement = {
            "contract": "actual_native_calls_v1",
            "scope_contract": "native_session_parent_v1",
            "manifest_sha256": digest(session._runtime_snapshot),
            "instance": identity.to_dict(),
            "receipt_sha256": "f" * 64,
            "request_id": str(uuid.uuid4()),
        }
        with session.native_job_budget(budget["parent_job_id"], limit) as actual:
            return actual.bind_request(original)

    if version == 3:
        coordinator = InstanceCoordinator(database)
        actions = PreparedActionStore(database)
        session = str(uuid.uuid4())
        token = coordinator.claim_instance(identity, session, lease_seconds=60)
        action = actions.prepare_action(
            instance=identity,
            document_id="fixture-document",
            session_id=session,
            transaction_id=str(uuid.uuid4()),
            operation=operation,
            outputs=[],
            destination=None,
            plan_sha256="b" * 64,
            config_sha256=compute_config_digest(config),
            contract_sha256=binding["contract_sha256"],
            ttl=60,
        )
        approval = str(uuid.uuid4())
        actions.authorize_action(
            action.id,
            action_hash=action.action_hash,
            instance=identity,
            document_id="fixture-document",
            approval_id=approval,
            approval_basis="local_policy",
        )
        assert actions.claim_action(
            action.id,
            action_hash=action.action_hash,
            approval_id=approval,
            instance=identity,
            document_id="fixture-document",
        )
        request = reserve(action.request(deadline_at=iso_time(time.time() + 30), secret=SECRET))
        assert coordinator.register_ready(request, token)
        assert coordinator.transition(
            request["request_id"],
            instance=identity,
            expected="ready",
            state="dispatching",
            owner_token=token,
        )
        paths = QueuePaths(state / "queue", identity)
        paths.ensure()
        paths.file("inbox", request["request_id"]).write_bytes(canonical_bytes(request))

        def dispatch():
            return plugin.dispatch_one(
                config=config,
                instance=identity,
                secret=SECRET,
                bindings={operation["capability_id"]: binding},
                helpers=helpers,
                coordinator=coordinator,
            )
    else:
        request = signed(
            {
                "protocol_version": 3,
                "request_id": str(uuid.uuid4()),
                "session_id": str(uuid.uuid4()),
                "instance": identity.to_dict(),
                "document_id": "fixture-document",
                "transaction_id": str(uuid.uuid4()),
                "prepared_action_id": str(uuid.uuid4()),
                "plan_sha256": "b" * 64,
                "config_sha256": compute_config_digest(config),
                "contract_sha256": binding["contract_sha256"],
                "deadline_at": iso_time(time.time() + 30),
                "operation": operation,
            },
            SECRET,
        )
        request = reserve(request)
        broker_id = str(uuid.uuid4())
        _leadership(deployment, identity, broker_id=broker_id)
        client = _client(deployment, identity, database, broker_id)
        fields = {
            "job_id": budget["parent_job_id"],
            "step_id": operation["capability_id"],
            "permit_id": str(uuid.uuid4()),
            "document_generation": 1,
        }
        client.publish(
            request,
            fence_fields=fields,
            policy_hash="e" * 64,
            document_id="fixture-document",
            document_generation=1,
            instance_process_key=identity.key,
            plugin_nonce=identity.plugin_session_nonce,
            job_id=fields["job_id"],
            step_id=fields["step_id"],
            permit_id=fields["permit_id"],
            timeout=0.02,
        )

        def dispatch():
            return plugin.dispatch_one_v4(
                config=config,
                instance=identity,
                secret=SECRET,
                bindings={operation["capability_id"]: binding},
                helpers=helpers,
                database=database,
                authority_root=deployment["authority_root"],
                accepted_versions=(4,),
            )

    receipt = dispatch()
    assert receipt is not None
    result = receipt["operation_result"]
    if version == 3:
        validate_receipt(receipt, request, SECRET)
    else:
        assert (
            client.observe(request["request_id"])["native_call_budget"]
            == result["native_call_budget"]
        )
    used = 0 if limit == 0 else 8 if limit == 9 else 10
    assert result["native_call_budget"] == {
        "contract": "actual_native_calls_v1",
        "enforced": True,
        "limit": limit,
        "used": used,
        "remaining": limit - used,
    }
    assert len(calls) == used
    assert calls[:5] == ([] if limit == 0 else ["project", "path", "version", "count", "fabrics"])
    if limit == 10 and not post_throws:
        assert calls[-2:] == ["set", "name"]
        assert result["api_outcome"] == "success" and result["postcondition_state"] == "passed"
        assert calls.count("set") == 1 and names == ["new"]
    elif post_throws:
        assert calls[-2:] == ["set", "name"] and calls.count("set") == 1 and names == ["new"]
        assert result["effect_state"] == "unknown" and result["postcondition_state"] != "passed"
    else:
        assert calls.count("set") == 0 and names == ["old"]
        assert result["reason_code"] == "NATIVE_CALL_BUDGET_INSUFFICIENT"
        assert result["native_started"] is (limit > 0)
        assert result["api_outcome"] == ("failed" if limit else "not_called")
        assert result["effect_state"] == "none"  # Native reads entered; setter did not.
    assert dispatch() is None and len(calls) == used
    assert sys.modules["pattern_api"] is pattern  # No process-global SDK wrapping.
