"""Candidate install profile: bundle build and the v4-only kernel entry (N02 / 04.F).

These cases build a real candidate bundle in a temporary deployment, publish one signed v4 command
and run the plugin's candidate entry against a scripted native call. No MD, no registration and no
user state are touched; the evidence origin stays scripted.
"""

from __future__ import annotations

import importlib.util
import sys
import time
import types
import uuid
from pathlib import Path

import pytest

from marvd_mcp.broker.ownership import OwnershipStore
from marvd_mcp.broker.store import JobStore
from marvd_mcp.bundle import (
    CANDIDATE_TITLE,
    PLUGIN_TITLE,
    compute_server_bundle_digest,
    install_plugin_bundle,
)
from marvd_mcp.ipc_v4 import CommandPaths, DispatcherClientV4
from marvd_mcp.shared.bootstrap import verify_bundle
from marvd_mcp.shared.codec import canonical_bytes, digest, loads
from marvd_mcp.shared.config_codec import compute_config_digest
from marvd_mcp.shared.protocol import InstanceIdentity, iso_time, signed
from marvd_mcp.state import StateDatabase

REPO = Path(__file__).resolve().parents[1]
SECRET = b"candidate-profile-test-secret-32b"
CANDIDATE_ACCEPTED_VERSIONS = (4,)
CAPABILITY = "api.pattern_api.SyntheticRead"


def _identity() -> dict:
    return {
        "pid": 4124,
        "process_created_at": "2026-09-22T00:00:00+00:00",
        "executable_identity": "b" * 64,
        "plugin_session_nonce": str(uuid.uuid4()),
    }


@pytest.fixture
def candidate(tmp_path):
    state = tmp_path / "state" / "v3"
    authority = tmp_path / "authority"
    result = install_plugin_bundle(
        tmp_path / "bundles",
        sidecar_path=tmp_path / "config" / "bridge-v3.json",
        state_root=state,
        artifact_roots=[tmp_path / "artifacts"],
        secret_ref="file:" + str(state / "secret-v3.bin"),
        source_root=REPO,
        profile_version=4,
        authority_root=authority,
    )
    assert result["profile_version"] == 4
    return result


@pytest.fixture
def plugin(monkeypatch):
    name = "marvd_mcp._candidate_profile_plugin_test"
    spec = importlib.util.spec_from_file_location(name, REPO / "plugin" / "marvd_mcp_v3.py")
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, name, module)
    spec.loader.exec_module(module)
    return module


def _sidecar_secret(deployment) -> Path:
    key = Path(deployment["config"]["secret_ref"][5:])
    key.parent.mkdir(parents=True, exist_ok=True)
    key.write_bytes(SECRET)
    return key


def _binding(*, contract_sha256: str | None = None) -> dict:
    binding = {
        "profile_id": "core",
        "kind": "api",
        "module": "pattern_api",
        "function": "SyntheticRead",
        "workflow": None,
        "effects": ["scene_read"],
        "return_rule": "GetterValue",
        "signature": "SyntheticRead () -> bool",
    }
    if contract_sha256 is None:
        binding["contract_sha256"] = digest(binding)
    else:
        binding["contract_sha256"] = contract_sha256
    return binding


def _request(identity: InstanceIdentity, config: dict, binding: dict) -> dict:
    return signed(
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
            "deadline_at": iso_time(time.time() + 600),
            "operation": {
                "kind": "api",
                "capability_id": CAPABILITY,
                "module": "pattern_api",
                "function": "SyntheticRead",
                "workflow": None,
                "args": [],
                "kwargs": {},
            },
        },
        SECRET,
    )


def _leadership(deployment, identity: InstanceIdentity, *, broker_id: str, epoch: int = 1) -> None:
    """Record the broker's elected leadership the kernel checks before entry (CD-022)."""
    OwnershipStore(JobStore(Path(deployment["authority_root"]))).claim_leadership(
        identity.key, broker_instance_id=broker_id, epoch=epoch
    )


def _client(
    deployment, identity: InstanceIdentity, database: StateDatabase, broker_id: str
) -> DispatcherClientV4:
    from marvd_mcp.state.execution import ExecutionStore

    paths = CommandPaths(Path(deployment["config"]["state_root"]) / "queue", identity)
    return DispatcherClientV4(
        paths,
        ExecutionStore(database, clock=time.time),
        secret=SECRET,
        broker_id=broker_id,
        authority_root=deployment["authority_root"],
        epoch=1,
        trigger=lambda request_id, budget: None,
        clock=time.time,
        monotonic=time.monotonic,
        sleep=time.sleep,
    )


def _fence_fields() -> dict:
    return {
        "job_id": str(uuid.uuid4()),
        "step_id": CAPABILITY,
        "permit_id": str(uuid.uuid4()),
        "document_generation": 1,
    }


def test_candidate_bundle_carries_the_v4_wire_and_declares_its_profile(candidate):
    manifest = verify_bundle(candidate["bundle_root"], candidate["bundle_id"])
    assert {
        "ipc_v4.py",
        "ipc_files.py",
        "shared/command_v4.py",
        "shared/fence.py",
        "state/execution.py",
    } <= set(manifest["files"])
    assert manifest["profile"] == {
        "version": 4,
        "accepted_command_versions": [4],
        "authority_root": candidate["authority_root"],
        "title": CANDIDATE_TITLE,
    }
    assert candidate["plugin_title"] == CANDIDATE_TITLE
    assert candidate["registration_performed"] is False


def test_candidate_bundle_modules_import_from_the_bundle_tree(candidate):
    root = Path(candidate["bundle_root"])
    name = "_marvd_candidate_" + candidate["bundle_id"][:12]
    spec = importlib.util.spec_from_file_location(
        name, root / "__init__.py", submodule_search_locations=[str(root)]
    )
    package = importlib.util.module_from_spec(spec)
    sys.modules[name] = package
    try:
        spec.loader.exec_module(package)
        fence = importlib.import_module(name + ".shared.fence")
        command = importlib.import_module(name + ".shared.command_v4")
        transport = importlib.import_module(name + ".ipc_v4")
        execution = importlib.import_module(name + ".state.execution")
        assert callable(fence.InstanceGuard) and callable(fence.execution_guard_name)
        assert callable(command.make_receipt_v4) and callable(command.validate_receipt_v4)
        assert callable(transport.DispatcherPortV4) and callable(transport.DispatcherClientV4)
        assert callable(execution.ExecutionStore)
    finally:
        for module_name in [item for item in sys.modules if item.startswith(name)]:
            sys.modules.pop(module_name, None)


def test_legacy_bundle_is_unchanged_and_declares_no_profile(tmp_path):
    state = tmp_path / "state" / "v3"
    result = install_plugin_bundle(
        tmp_path / "bundles",
        sidecar_path=tmp_path / "config" / "bridge-v3.json",
        state_root=state,
        artifact_roots=[tmp_path / "artifacts"],
        secret_ref="file:" + str(state / "secret-v3.bin"),
        source_root=REPO,
    )
    manifest = verify_bundle(result["bundle_root"], result["bundle_id"])
    assert "profile" not in manifest and "ipc_v4.py" not in manifest["files"]
    assert result["plugin_title"] == PLUGIN_TITLE and result["profile_version"] == 3
    assert manifest["server_bundle_sha256"] == compute_server_bundle_digest(REPO)
    with pytest.raises(ValueError, match="candidate-profile field"):
        install_plugin_bundle(
            tmp_path / "other",
            sidecar_path=tmp_path / "other" / "bridge-v3.json",
            state_root=state,
            artifact_roots=[tmp_path / "artifacts"],
            secret_ref="file:" + str(state / "secret-v3.bin"),
            source_root=REPO,
            authority_root=tmp_path / "authority",
        )


def test_bundle_profile_branch_is_explicit(plugin, candidate):
    manifest = verify_bundle(candidate["bundle_root"], candidate["bundle_id"])
    profile = plugin.bundle_profile(manifest)
    assert profile == {
        "version": 4,
        "accepted_versions": (4,),
        "authority_root": candidate["authority_root"],
        "title": CANDIDATE_TITLE,
    }
    legacy = plugin.bundle_profile({"schema_version": 1, "protocol_version": 3, "files": {}})
    assert legacy["version"] == 3 and legacy["accepted_versions"] == (3,)
    for broken in (
        {"profile": {"version": 4}},
        {
            "profile": {
                "version": 4,
                "accepted_command_versions": [4],
                "authority_root": None,
                "title": CANDIDATE_TITLE,
            }
        },
        {
            "profile": {
                "version": 4,
                "accepted_command_versions": [3],
                "authority_root": "C:/authority",
                "title": CANDIDATE_TITLE,
            }
        },
        {
            "profile": {
                "version": 5,
                "accepted_command_versions": [5],
                "authority_root": "C:/authority",
                "title": CANDIDATE_TITLE,
            }
        },
    ):
        with pytest.raises(ValueError):
            plugin.bundle_profile(broken)


def test_candidate_entry_runs_native_once_and_writes_one_receipt(plugin, candidate, monkeypatch):
    config = candidate["config"]
    identity = InstanceIdentity.from_mapping(_identity())
    binding = _binding()
    database_path = Path(config["state_root"]) / "state-v3.sqlite3"
    database = StateDatabase(database_path, clock=time.time)
    request = _request(identity, config, binding)
    broker_id = str(uuid.uuid4())
    _leadership(candidate, identity, broker_id=broker_id)
    client = _client(candidate, identity, database, broker_id)
    fields = _fence_fields()
    dispatch_args = dict(
        config=config,
        instance=identity,
        secret=SECRET,
        bindings={CAPABILITY: binding},
        helpers={},
        database=database,
        authority_root=candidate["authority_root"],
        accepted_versions=(4,),
    )
    wire = sys.modules[type(client).__module__]
    publish_file = wire.publish

    def publish_during_pump(path, envelope):
        if path.parent != client.paths.commands:
            return publish_file(path, envelope)
        # The permit already exists while the filesystem publication is still pending.
        assert plugin.dispatch_one_v4(**dispatch_args) is None
        assert client.execution.permit(request["request_id"])["state"] == "issued"
        publish_file(path, envelope)
        # A different tick may have sampled its issued-row list before this publication.
        execution_type = sys.modules[plugin.__package__ + ".state.execution"].ExecutionStore
        with monkeypatch.context() as patch:
            patch.setattr(execution_type, "issued_commands", lambda self, **kwargs: [])
            assert plugin.dispatch_one_v4(**dispatch_args) is None
        assert path.is_file()

    monkeypatch.setattr(wire, "publish", publish_during_pump)
    published = client.publish(
        request,
        fence_fields=fields,
        policy_hash="e" * 64,
        document_id="fixture-document",
        document_generation=fields["document_generation"],
        instance_process_key=identity.key,
        plugin_nonce=identity.plugin_session_nonce,
        job_id=fields["job_id"],
        step_id=fields["step_id"],
        permit_id=fields["permit_id"],
        timeout=0.2,
    )
    assert published["transport_state"] == "uncertain"  # the wakeup never ran the kernel
    calls = []
    monkeypatch.setitem(
        sys.modules,
        "pattern_api",
        types.SimpleNamespace(SyntheticRead=lambda: calls.append("read") or True),
    )
    receipt = plugin.dispatch_one_v4(
        config=config,
        instance=identity,
        secret=SECRET,
        bindings={CAPABILITY: binding},
        helpers={},
        database=database,
        authority_root=candidate["authority_root"],
        accepted_versions=(4,),
    )
    assert calls == ["read"]
    assert receipt["native_entry_state"] == "returned"
    observed = client.observe(request["request_id"])
    assert observed["transport_state"] == "responded"
    # M02 D-M02.1: the caller sees the native payload in result and the axes beside it, not a
    # second copy of the whole operation result.
    assert observed["api_outcome"] == "success"
    assert observed["result"] is True
    assert observed["evidence_origin"] == "md_native"
    assert observed["native_entry_state"] == "returned"
    assert observed["transport_meta"]["physical_instance_key"] == identity.key
    # A second wakeup never re-runs native and never re-writes the terminal receipt.
    monkeypatch.setitem(
        sys.modules,
        "pattern_api",
        types.SimpleNamespace(SyntheticRead=lambda: calls.append("again") or True),
    )
    assert (
        plugin.dispatch_one_v4(
            config=config,
            instance=identity,
            secret=SECRET,
            bindings={CAPABILITY: binding},
            helpers={},
            database=database,
            authority_root=candidate["authority_root"],
            accepted_versions=(4,),
        )
        is None
    )
    assert calls == ["read"]


def test_candidate_entry_waits_for_a_transient_database_lock(plugin, candidate, monkeypatch):
    """Regression (measured 2026-09-23): the kernel used to open the state database fail-fast.

    Opening it is a write transaction, and the broker reads the same file while a v4 command is in
    flight, so busy_timeout=0 turned that transient lock into a silently skipped command: no
    marker, no quarantine, no receipt, the command left issued and the job settled
    REQUEST_UNCERTAIN. The candidate path waits; the legacy path keeps the fail-fast value ipc_v3
    requires for its own outer budget.
    """
    # This is an installed entry with a test-owned sidecar, not a development
    # override session. The outer suite may isolate legacy state with these
    # variables; production correctly refuses them without explicit opt-in.
    monkeypatch.delenv("MARVD_MCP_STATE", raising=False)
    monkeypatch.delenv("MARVD_MCP_V3_STATE", raising=False)
    config = candidate["config"]
    database_path = Path(config["state_root"]) / "state-v3.sqlite3"
    StateDatabase(database_path, clock=time.time)
    key = Path(config["secret_ref"][5:])
    key.parent.mkdir(parents=True, exist_ok=True)
    key.write_bytes(SECRET)
    seen = []
    real = plugin.StateDatabase

    def recording(path, *, clock, busy_timeout=0.0):
        seen.append(busy_timeout)
        return real(path, clock=clock, busy_timeout=busy_timeout)

    monkeypatch.setattr(plugin, "StateDatabase", recording)
    monkeypatch.setitem(
        sys.modules, "utility_api", types.SimpleNamespace(GetCLOVersion=lambda: "test")
    )
    # main() resolves the bundle it runs from its own file location, as the installed kernel does.
    monkeypatch.setattr(plugin, "__file__", str(Path(candidate["bundle_root"]) / "marvd_mcp_v3.py"))
    plugin.main(candidate["sidecar_path"], candidate["bundle_id"], candidate["wrapper_path"])
    assert seen == [plugin.V4_DATABASE_BUSY_TIMEOUT_SECONDS] == [5.0]


def test_candidate_entry_refuses_a_legacy_v3_command_and_never_reads_the_v3_inbox(
    plugin, candidate, monkeypatch
):
    config = candidate["config"]
    identity = InstanceIdentity.from_mapping(_identity())
    binding = _binding()
    database = StateDatabase(Path(config["state_root"]) / "state-v3.sqlite3", clock=time.time)
    paths = CommandPaths(Path(config["state_root"]) / "queue", identity)
    paths.ensure()
    legacy = _request(identity, config, binding)  # a v3-signed command
    legacy_path = paths.file("commands", legacy["request_id"])
    legacy_path.write_bytes(canonical_bytes(legacy))
    # A legacy v3 inbox file under the same queue root must stay untouched as well.
    inbox = paths.base / "inbox"
    inbox.mkdir(parents=True, exist_ok=True)
    queued = inbox / (legacy["request_id"] + ".json")
    queued.write_bytes(canonical_bytes(legacy))
    calls = []
    monkeypatch.setitem(
        sys.modules,
        "pattern_api",
        types.SimpleNamespace(SyntheticRead=lambda: calls.append("read") or True),
    )
    assert (
        plugin.dispatch_one_v4(
            config=config,
            instance=identity,
            secret=SECRET,
            bindings={CAPABILITY: binding},
            helpers={},
            database=database,
            authority_root=candidate["authority_root"],
            accepted_versions=(4,),
        )
        is None
    )
    assert calls == []
    assert legacy_path.exists() is False
    quarantined = list(paths.quarantine.glob("*.rejected"))
    assert len(quarantined) == 1
    assert loads(quarantined[0].read_bytes()) == legacy  # original bytes preserved
    assert queued.exists() and not paths.file("receipts", legacy["request_id"]).exists()


def test_rw_018_a_completed_backlog_never_starves_a_pending_command(plugin, candidate, monkeypatch):
    """The kernel entry picks issued rows from the database, not the first files in the queue."""
    config = candidate["config"]
    identity = InstanceIdentity.from_mapping(_identity())
    binding = _binding()
    database = StateDatabase(Path(config["state_root"]) / "state-v3.sqlite3", clock=time.time)
    from marvd_mcp.state.execution import ExecutionStore

    execution = ExecutionStore(database, clock=time.time)
    paths = CommandPaths(Path(config["state_root"]) / "queue", identity)
    paths.ensure()
    terminal = []
    for index in range(130):
        request = _request(identity, config, binding)
        request_id = request["request_id"]
        execution.record_command(
            request_id=request_id,
            command_sha256=f"{index:064d}",
            raw_bytes=canonical_bytes({"terminal": index}),
            instance_process_key=identity.key,
            plugin_nonce=str(identity.plugin_session_nonce),
            job_id=str(uuid.uuid4()),
            step_id=CAPABILITY,
            broker_id=str(uuid.uuid4()),
            epoch=1,
            permit_id=str(uuid.uuid4()),
            policy_hash="e" * 64,
            document_id="fixture-document",
            document_generation=1,
            expires_at=time.time() + 600,
        )
        execution.enter_native(
            request_id=request_id,
            command_sha256=f"{index:064d}",
            permit_id=execution.permit(request_id)["permit_id"],
            instance_process_key=identity.key,
            plugin_nonce=str(identity.plugin_session_nonce),
            broker_id=str(uuid.uuid4()),
            epoch=1,
            job_id=str(uuid.uuid4()),
            step_id=CAPABILITY,
            document_generation=1,
            grant_hash="e" * 64,
        )
        execution.finalize_receipt(
            {
                "request_id": request_id,
                "command_sha256": f"{index:064d}",
                "native_entry_state": "returned",
                "transport_state": "responded",
                "api_outcome": "success",
                "effect_state": "applied",
                "return_kind": "synchronous",
                "operation_result": {},
            },
            receipt_hash=f"{index:064d}",
        )
        # Each completed command also left its now-terminal file in the queue directory.
        leftover = paths.file("commands", request_id)
        leftover.write_bytes(canonical_bytes({"terminal": index}))
        terminal.append(leftover)
    broker_id = str(uuid.uuid4())
    _leadership(candidate, identity, broker_id=broker_id)
    client = _client(candidate, identity, database, broker_id)
    pending = _request(identity, config, binding)
    fields = _fence_fields()
    published = client.publish(
        pending,
        fence_fields=fields,
        policy_hash="e" * 64,
        document_id="fixture-document",
        document_generation=fields["document_generation"],
        instance_process_key=identity.key,
        plugin_nonce=str(identity.plugin_session_nonce),
        job_id=fields["job_id"],
        step_id=fields["step_id"],
        permit_id=fields["permit_id"],
        timeout=0.05,
    )
    assert published["transport_state"] == "uncertain"
    calls = []
    monkeypatch.setitem(
        sys.modules,
        "pattern_api",
        types.SimpleNamespace(SyntheticRead=lambda: calls.append("read") or True),
    )
    receipt = plugin.dispatch_one_v4(
        config=config,
        instance=identity,
        secret=SECRET,
        bindings={CAPABILITY: binding},
        helpers={},
        database=database,
        authority_root=candidate["authority_root"],
        accepted_versions=(4,),
    )
    # The pending command was selected even though 130 terminal files precede it on disk.
    assert receipt is not None and receipt["request_id"] == pending["request_id"]
    assert calls == ["read"]
    assert execution.command(pending["request_id"])["state"] == "receipted"
    # A second pass has no eligible command left: no replay, no scan of the terminal backlog.
    monkeypatch.setitem(
        sys.modules,
        "pattern_api",
        types.SimpleNamespace(SyntheticRead=lambda: calls.append("again") or True),
    )
    assert (
        plugin.dispatch_one_v4(
            config=config,
            instance=identity,
            secret=SECRET,
            bindings={CAPABILITY: binding},
            helpers={},
            database=database,
            authority_root=candidate["authority_root"],
            accepted_versions=(4,),
        )
        is None
    )
    assert calls == ["read"]
