"""Exact destructive pattern routes at the actual signed v3/v4 kernel boundary."""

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
from marvd_mcp.shared.codec import NativeCodec, canonical_bytes, digest
from marvd_mcp.shared.config_codec import compute_config_digest
from marvd_mcp.shared.protocol import InstanceIdentity, iso_time, signed, validate_receipt
from marvd_mcp.state import InstanceCoordinator, PreparedActionStore, StateDatabase

REPO = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize('version', (3, 4))
@pytest.mark.parametrize('permitted,native_return', ((False, True), (True, True), (True, False)))
def test_pattern_scene_replacement_stale_effect_refused_and_entered_result_quarantined(
    tmp_path, monkeypatch, version, permitted, native_return
):
    spec = importlib.util.spec_from_file_location(
        "marvd_mcp._pattern_exchange_kernel_test", REPO / "plugin/marvd_mcp_v3.py"
    )
    plugin = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, plugin)
    spec.loader.exec_module(plugin)
    root = tmp_path / f"{version}-{permitted}-{native_return}"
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
    database = StateDatabase(state / "state-v3.sqlite3", clock=time.time)
    identity = InstanceIdentity(4124, "2026-09-22T00:00:00+00:00", "b" * 64, str(uuid.uuid4()))
    document, calls = str(root / "original.zprj"), []

    def convert(source, output):
        calls.append("converter")
        return native_return

    monkeypatch.setitem(
        sys.modules, "pattern_api", SimpleNamespace(ConvertPatternJSONToCPX=convert)
    )
    operation = {
        "kind": "api",
        "capability_id": "api.pattern_api.ConvertPatternJSONToCPX",
        "module": "pattern_api",
        "function": "ConvertPatternJSONToCPX",
        "workflow": None,
        "args": [str(root / "source.json"), str(root / "output.cpx")],
        "kwargs": {"__marvd_guard_v3": {"project_path": document}},
    }
    binding = {
        "profile_id": "core",
        **{k: operation[k] for k in ("kind", "module", "function", "workflow")},
        "effects": ["scene_write", "destructive"] if permitted else ["scene_write"],
        "return_rule": "BooleanSuccess",
        "required_postconditions": [],
        "signature": "ConvertPatternJSONToCPX(arg0: str, arg1: str) -> bool",
    }
    binding["contract_sha256"] = digest(binding)

    def scene():
        calls.append("native_guard_read")
        return {"project_path": document}

    helpers = {"_scene_snapshot": scene}
    plugin_session = {"document_binding": {"id": "fixture-document", "path": document}}

    # The shared kernel contract check applies to all three exact names.
    if not permitted:
        for name in ("ImportPatternJSON", "ImportPatternCPX", "ConvertPatternJSONToCPX"):
            stale = {**binding, "function": name}
            probe = {
                "operation": {**operation, "function": name},
                "contract_sha256": stale["contract_sha256"],
            }
            try:
                plugin._binding(probe, {operation["capability_id"]: stale}, "core")
            except ValueError as error:
                assert str(error) == "SCENE_REPLACEMENT_DESTRUCTIVE_EFFECT_REQUIRED"
            else:
                raise AssertionError("Stale scene-write-only replacement was accepted")
        assert calls == []

    if version == 3:
        coordinator, actions = InstanceCoordinator(database), PreparedActionStore(database)
        session_id = str(uuid.uuid4())
        owner = coordinator.claim_instance(identity, session_id, lease_seconds=60)
        action = actions.prepare_action(
            instance=identity,
            document_id="fixture-document",
            session_id=session_id,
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
        request = action.request(deadline_at=iso_time(time.time() + 30), secret=SECRET)
        assert coordinator.register_ready(request, owner)
        assert coordinator.transition(
            request["request_id"],
            instance=identity,
            expected="ready",
            state="dispatching",
            owner_token=owner,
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
                plugin_session=plugin_session,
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
        broker_id = str(uuid.uuid4())
        _leadership(deployment, identity, broker_id=broker_id)
        client = _client(deployment, identity, database, broker_id)
        fields = {
            "job_id": str(uuid.uuid4()),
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
    if version == 3:
        validate_receipt(receipt, request, SECRET)
    else:
        assert (
            client.authenticated_receipt(request["request_id"], expected_request=request) == receipt
        )
    result = receipt["operation_result"]
    if not permitted:
        assert calls == [] and result["native_started"] is False
        assert result["effect_state"] == "none"
        assert result["reason_code"] == "SCENE_REPLACEMENT_DESTRUCTIVE_EFFECT_REQUIRED"
    else:
        assert calls == ["native_guard_read", "converter"]
        assert result["native_started"] is True and result["effect_state"] == "unknown"
        assert result["postcondition_state"] == "unavailable"
        assert result["reason_code"] == "SCENE_REPLACEMENT_READBACK_UNAVAILABLE"
        decoded = NativeCodec().decode(result["result"])
        assert decoded["native_return"] is native_return
        assert decoded["postcondition"]["prior_document_identity_invalidated"] is True
        assert decoded["postcondition"]["scene_content_verified"] is False
        if version == 3:
            assert "document_binding" not in plugin_session
            assert (
                plugin_session["scene_replacement_quarantine"]["request_id"]
                == request["request_id"]
            )
    entered = list(calls)
    assert dispatch() is None and calls == entered
