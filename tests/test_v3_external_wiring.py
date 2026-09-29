"""Configured external-route tests. Synthetic native objects; no MD/network/DPAPI IO."""

from __future__ import annotations

import enum
import time
from contextlib import contextmanager
from types import SimpleNamespace
from uuid import uuid4

import pytest

from marvd_mcp.external_actions import action_scope
from marvd_mcp.external_plugin import dispatch_external_callback, make_callback_adapter
from marvd_mcp.external_runtime import (
    LocalApprovalGrants,
    _GrantBoundClient,
    _write_operator_grant,
    create_external_service,
    main,
)
from marvd_mcp.ipc_v3 import DispatcherClientV3, DispatcherPortV3, QueuePaths, _publish
from marvd_mcp.shared.codec import NativeCodec, canonical_bytes, loads
from marvd_mcp.shared.protocol import InstanceIdentity, iso_time, sign, timestamp
from marvd_mcp.state import InstanceCoordinator, StateConflict, StateDatabase

SECRET = b"synthetic-wiring-signing-key-32-bytes"
ENDPOINT = "https://service.example.invalid/approved"
CAPABILITY = "workflow.external.single"


def binding():
    return {
        "kind": "workflow",
        "module": None,
        "function": None,
        "workflow": "external_single",
        "callback_mode": "single",
        "contract_sha256": "c" * 64,
        "effects": ["external"],
        "runtime_fingerprint": "d" * 64,
        "preconditions": ["destination_approved", "project_guard_observed"],
        "destinations": [ENDPOINT],
        "paths": [],
        "callback_contract": {
            "schema_version": 1,
            "native_function": "CallbackRestRequest",
            "request_type": "ApiRestRequest",
            "response_type": "ApiRestResponse",
            "__fields__": {
                "request": {"url": "str", "method": "method_enum", "headers": "dict[str,str]"},
                "response": {"status_code": "int", "request_id": "str"},
            },
            "required_request_fields": ["url", "method"],
            "request_argument": "request",
            "destination_field": "url",
            "method_field": "method",
            "method_enum": {"type": "ObservedMethod", "members": {"POST": "Post"}},
            "secret_fields": ["headers"],
            "secret_only_fields": ["headers"],
            "response_status_field": "status_code",
            "response_identity_field": "request_id",
            "success_http_statuses": [200, 201],
            "submission_return": "bool",
            "evidence_id": "synthetic-observed-fields",
        },
    }


class ObservedMethod(enum.Enum):
    Post = 7  # A fixture enum, not a claim about any MD enum numeric value.


class ApiRestRequest:
    __fields__ = {"url": "str", "method": "method_enum", "headers": "dict[str,str]"}
    constructions = 0

    def __init__(self):
        type(self).constructions += 1
        self.url = None
        self.method = None
        self.headers = None


class ApiRestResponse:
    __fields__ = {"status_code": "int", "request_id": "str"}

    def __init__(self, status=200):
        self.status_code, self.request_id = status, "synthetic-response"


NATIVE_TYPES = SimpleNamespace(
    ApiRestRequest=ApiRestRequest, ApiRestResponse=ApiRestResponse, ObservedMethod=ObservedMethod
)


@pytest.fixture
def wired(tmp_path, monkeypatch):
    root = tmp_path / "state" / "v3"
    instance = InstanceIdentity(101, "2026-09-21T00:00:00+00:00", "a" * 64, str(uuid4()))
    database = StateDatabase(root / "state-v3.sqlite3", clock=time.time)
    coordinator = InstanceCoordinator(database)
    project = str(tmp_path / "approved.zprj")
    native_binding = binding()
    bridge = SimpleNamespace(
        root=root,
        database=database,
        secret=SECRET,
        bindings={CAPABILITY: native_binding},
        session_id=str(uuid4()),
        config_sha256="b" * 64,
        observation_adapters={},
        bundle_root=tmp_path / "bundle",
        deployment_path=tmp_path / "config" / "deployment.json",
        output_roots=(tmp_path / "outputs",),
        deployment={
            "sidecar_path": str(tmp_path / "sidecar"),
            "wrapper_path": str(tmp_path / "wrapper"),
            "bundle_id": "e" * 64,
            "wrapper_sha256": "f" * 64,
        },
    )
    state = {"project_path": project, "instance": instance.to_dict()}

    class Session:
        document_id = str(uuid4())
        _path_observed = True
        _active_path = project
        ui = SimpleNamespace(invoke_dispatcher=lambda *args, **kwargs: None)

        def read(self, workflow):
            assert workflow == "scene_info"
            return {"project_path": state["project_path"]}

        @contextmanager
        def writer(self):
            owner = coordinator.claim_instance(instance, bridge.session_id, lease_seconds=120)
            try:
                yield owner
            finally:
                coordinator.release_instance(instance, owner)

        def checkpoint(self, record):
            raise AssertionError(
                "External-only operation must not fabricate a checkpoint requirement"
            )

    session = Session()
    session.bridge, session.instance = bridge, instance
    monkeypatch.setattr(
        "marvd_mcp.external_runtime.bootstrap_probe",
        lambda *args, **kwargs: {"instance": state["instance"]},
    )
    service = create_external_service(session)
    operation = {
        "kind": "workflow",
        "capability_id": CAPABILITY,
        "module": None,
        "function": None,
        "workflow": "external_single",
        "args": [],
        "kwargs": {"request": {"__fields__": {"url": ENDPOINT, "method": "POST"}}},
    }
    return SimpleNamespace(**locals())


def prepare(wired):
    record = wired.service.prepare_action(wired.operation)
    return wired.service.store.get(record["prepared_action_id"])


def issue(wired, action, *, ttl=60):
    grants = LocalApprovalGrants(wired.root / "external-approvals", SECRET)
    _write_operator_grant(grants, action_scope(action), ttl=ttl, restrict=lambda path: None)
    wired.service.authorize_action(action.id)
    return wired.service.store.get(action.id), grants


def plugin_claim(wired, action):
    store, coordinator = wired.service.store, wired.coordinator
    owner = coordinator.claim_instance(wired.instance, wired.bridge.session_id, lease_seconds=120)
    assert store.claim_action(
        action.id,
        action_hash=action.action_hash,
        approval_id=action.approval_id,
        instance=wired.instance,
        document_id=wired.session.document_id,
    )
    request = action.request(deadline_at=iso_time(time.time() + 30), secret=SECRET)
    assert coordinator.register_ready(request, owner)
    assert coordinator.transition(
        action.request_id,
        instance=wired.instance,
        expected="ready",
        state="dispatching",
        owner_token=owner,
    )
    paths = QueuePaths(wired.root / "queue", wired.instance)
    paths.ensure()
    _publish(paths.file("inbox", action.request_id), request)
    port = DispatcherPortV3(
        paths,
        coordinator,
        secret=SECRET,
        clock=time.time,
        config_sha256=wired.bridge.config_sha256,
        contract_sha256=action.payload["contract_sha256"],
    )
    assert port.claim_request(action.request_id) == request
    return request, port


def test_factory_pins_real_observed_project_and_has_no_grant_issuer(wired):
    action = prepare(wired)
    assert action.payload["operation"]["kwargs"]["__marvd_guard_v3"] == {
        "project_path": wired.project
    }
    assert action.payload["destination"] == ENDPOINT
    assert not hasattr(wired.service, "issue_grant")
    with pytest.raises(FileNotFoundError):
        wired.service.authorize_action(action.id)
    with pytest.raises(StateConflict, match="TOKEN_ECHO"):
        wired.service.authorize_action(action.id, action.action_hash)


def test_signed_grant_scope_identity_expiry_and_tamper(wired):
    action = prepare(wired)
    scope = action_scope(action)
    now = [time.time()]
    grants = LocalApprovalGrants(wired.root / "external-approvals", SECRET, clock=lambda: now[0])
    path = _write_operator_grant(grants, scope, ttl=10, restrict=lambda path: None)
    assert grants.verify(scope).approved is True
    altered = loads(canonical_bytes(scope))
    altered["payload"]["document_id"] = "different"
    with pytest.raises(StateConflict, match="SCOPE_STALE"):
        grants.verify(altered)
    now[0] += 11
    with pytest.raises(StateConflict, match="EXPIRED"):
        grants.verify(scope)
    now[0] -= 11
    value = loads(path.read_bytes())
    value["approval_id"] = str(uuid4())
    path.write_bytes(canonical_bytes(value))
    with pytest.raises(StateConflict, match="SIGNATURE_INVALID"):
        grants.verify(scope)


def test_project_switch_and_unapproved_destination_block_preparation(wired):
    changed = loads(canonical_bytes(wired.operation))
    changed["kwargs"]["request"]["__fields__"]["url"] = "https://different.example.invalid/upload"
    with pytest.raises(StateConflict, match="DESTINATION_NOT_APPROVED"):
        wired.service.prepare_action(changed)
    wired.state["project_path"] = str(wired.tmp_path / "other.zprj")
    with pytest.raises(StateConflict, match="GUARD_STALE"):
        wired.service.prepare_action(wired.operation)


def test_grant_bound_client_tightens_signed_deadline_before_common_transport(wired, monkeypatch):
    action, grants = issue(wired, prepare(wired), ttl=10)
    request = action.request(deadline_at=iso_time(time.time() + 60), secret=SECRET)
    captured = []
    monkeypatch.setattr(
        DispatcherClientV3,
        "submit_v3",
        lambda self, value, owner, timeout: captured.append((value, timeout)) or {},
    )
    client = wired.service.client
    assert isinstance(client, _GrantBoundClient)
    client.submit_v3(request, str(uuid4()), timeout=60)
    bounded, budget = captured[0]
    grant = grants.read_verified(action_scope(action))
    assert timestamp(bounded["deadline_at"]) <= grant["expires_at"]
    assert bounded["signature"] == sign(bounded, SECRET) and budget <= 10
    assert timestamp(request["deadline_at"]) > timestamp(bounded["deadline_at"])


def test_missing_observed_enum_blocks_without_constructing_native_request(wired):
    before = ApiRestRequest.constructions
    with pytest.raises(StateConflict, match="METHOD_ENUM_MISSING"):
        make_callback_adapter(
            store=wired.service.store,
            binding=wired.native_binding,
            capability_id=CAPABILITY,
            secret_store=SimpleNamespace(resolve=lambda handle: b"unused"),
            live_context=lambda: (wired.instance, wired.session.document_id),
            api_types=SimpleNamespace(
                ApiRestRequest=ApiRestRequest, ApiRestResponse=ApiRestResponse
            ),
            rest_api=SimpleNamespace(CallbackRestRequest=lambda *args: True),
        )
    assert ApiRestRequest.constructions == before


def test_configured_decoder_resolves_secret_only_in_native_memory(wired):
    handle = "secret://marvd-v3/" + str(uuid4())
    operation = loads(canonical_bytes(wired.operation))
    operation["kwargs"]["request"]["__fields__"]["headers"] = {"secret_ref": handle}
    reference = {"handle": handle, "expires_at": time.time() + 120}
    wired.service.secret_metadata = lambda candidate: reference
    prepared = wired.service.prepare_action(operation, secret_handles=[reference])
    action, _ = issue(wired, wired.service.store.get(prepared["prepared_action_id"]))
    request, port = plugin_claim(wired, action)
    submitted = []

    def native(value, response):
        submitted.append(value)
        response(ApiRestResponse(201))
        return True

    adapter = make_callback_adapter(
        store=wired.service.store,
        binding=wired.native_binding,
        capability_id=CAPABILITY,
        secret_store=SimpleNamespace(
            resolve=lambda candidate: b'{"Authorization":"Bearer SYNTHETIC-PRIVATE"}'
        ),
        live_context=lambda: (wired.instance, wired.session.document_id),
        api_types=NATIVE_TYPES,
        rest_api=SimpleNamespace(CallbackRestRequest=native),
    )
    receipt = adapter.submit(request, port)
    assert submitted[0].headers == {"Authorization": "Bearer SYNTHETIC-PRIVATE"}
    assert submitted[0].method is ObservedMethod.Post
    assert receipt["operation_result"]["api_outcome"] == "success"
    state = wired.service.store.resume_observation(action.id)
    assert state["result"]["http_outcome"] == "success"
    assert "SYNTHETIC-PRIVATE" not in canonical_bytes(state).decode()
    assert "SYNTHETIC-PRIVATE" not in canonical_bytes(action.payload).decode()


def test_void_submit_without_callback_is_not_fabricated_acceptance(wired):
    wired.native_binding["callback_contract"]["submission_return"] = "void"
    # The fixture was copied into the service on construction; the plugin fixture
    # itself is installed trusted configuration in this test, not a wire override.
    action, _ = issue(wired, prepare(wired))
    request, port = plugin_claim(wired, action)
    adapter = make_callback_adapter(
        store=wired.service.store,
        binding=wired.native_binding,
        capability_id=CAPABILITY,
        secret_store=SimpleNamespace(resolve=lambda handle: b"unused"),
        live_context=lambda: (wired.instance, wired.session.document_id),
        api_types=NATIVE_TYPES,
        rest_api=SimpleNamespace(CallbackRestRequest=lambda request, response: None),
    )
    result = adapter.submit(request, port)["operation_result"]
    assert result["api_outcome"] == "unknown" and result["effect_state"] == "unknown"
    assert NativeCodec().decode(result["result"])["native_submission"] == "unknown"


def test_dispatch_helper_requires_real_document_provider_not_request_echo(wired):
    action, _ = issue(wired, prepare(wired))
    request, port = plugin_claim(wired, action)
    with pytest.raises(StateConflict, match="DOCUMENT_BINDING_MISMATCH"):
        dispatch_external_callback(
            request,
            port,
            plugin_session={},
            bindings=wired.bridge.bindings,
            live_context=lambda: (wired.instance, "different-observed-document"),
        )
    assert wired.coordinator.get_request(request["request_id"])["native_started"] == 0


def test_dispatch_helper_retains_action_adapter_and_owns_marker_receipt(wired, monkeypatch):
    action, _ = issue(wired, prepare(wired))
    request, port = plugin_claim(wired, action)
    calls = []

    def native(value, response):
        row = wired.coordinator.get_request(request["request_id"])
        assert row["state"] == "native_started"
        assert port.paths.file("markers", action.request_id, ".native_started.json").is_file()
        calls.append(value)
        response(ApiRestResponse())
        return True

    import sys

    monkeypatch.setitem(sys.modules, "ApiTypes", NATIVE_TYPES)
    monkeypatch.setitem(sys.modules, "rest_api", SimpleNamespace(CallbackRestRequest=native))
    plugin_session = {}
    receipt = dispatch_external_callback(
        request,
        port,
        plugin_session=plugin_session,
        bindings=wired.bridge.bindings,
        live_context=lambda: (wired.instance, wired.session.document_id),
    )
    assert receipt["operation_result"]["api_outcome"] == "success"
    assert action.id in plugin_session["external_callback_adapters"] and len(calls) == 1
    with pytest.raises(StateConflict, match="CLAIM_REQUIRED"):
        dispatch_external_callback(
            request,
            port,
            plugin_session=plugin_session,
            bindings=wired.bridge.bindings,
            live_context=lambda: (wired.instance, wired.session.document_id),
        )
    assert len(calls) == 1


def test_operator_cli_refuses_piped_or_mcp_approval_before_file_access(monkeypatch):
    monkeypatch.setattr(
        "marvd_mcp.external_runtime.sys.stdin", SimpleNamespace(isatty=lambda: False)
    )
    with pytest.raises(SystemExit, match="operator terminal"):
        main(["grant", "--deployment", "missing.json", "--action-id", str(uuid4())])
