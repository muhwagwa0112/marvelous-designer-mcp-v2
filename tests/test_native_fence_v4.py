"""N03: physical execution guard, v4 entry authority and typed trust proofs (CD-021..CD-029).

The v4 cases run against real files and the real state DB with a scripted native call; the guard
cases use the real Windows named mutex of this session. No MD process is contacted.
"""

from __future__ import annotations

import subprocess
import sys
import textwrap
import threading
import time
import uuid
from pathlib import Path

import pytest

from marvd_mcp.broker.ownership import (
    OwnershipConflict,
    OwnershipStore,
    VerifiedResolutionProof,
    validate_policy_grant,
)
from marvd_mcp.broker.store import JobStore
from marvd_mcp.ipc_v4 import CommandPaths, DispatcherClientV4, DispatcherPortV4, ExecutionRefused
from marvd_mcp.shared.codec import digest
from marvd_mcp.shared.fence import (
    FenceAuthority,
    InstanceGuard,
    execution_guard_name,
    physical_instance_key,
)
from marvd_mcp.shared.protocol import InstanceIdentity, iso_time, signed
from marvd_mcp.state import StateDatabase
from marvd_mcp.state.execution import ExecutionStore

REPO = Path(__file__).resolve().parents[1]
SECRET = b"native-fence-v4-test-secret-32b"
CAPABILITY = "api.pattern_api.SyntheticRead"
CONFIG_SHA = "f" * 64
SID = "S-1-5-21-0000-0000-0000-0001"
SESSION = 1


def _identity(*, pid: int = 5123, nonce: str | None = None) -> InstanceIdentity:
    return InstanceIdentity(pid, "2026-09-22T00:00:00+00:00", "c" * 64, nonce or str(uuid.uuid4()))


class Harness:
    """One candidate-shaped deployment: authority store, state DB, v4 queue and scripted native."""

    def __init__(
        self, tmp_path, *, identity: InstanceIdentity | None = None, nonce: str | None = None
    ):
        self.tmp_path = tmp_path
        self.identity = identity or _identity(nonce=nonce)
        self.authority_root = tmp_path / "authority"
        self.state_root = tmp_path / "state" / "v3"
        self.broker_id = str(uuid.uuid4())
        self.epoch = 1
        self.store = JobStore(self.authority_root)
        self.ownership = OwnershipStore(self.store)
        self.ownership.claim_leadership(
            self.identity.key, broker_instance_id=self.broker_id, epoch=self.epoch
        )
        self.database = StateDatabase(self.state_root / "state-v3.sqlite3", clock=time.time)
        self.execution = ExecutionStore(self.database, clock=time.time)
        self.paths = CommandPaths(self.state_root / "queue", self.identity)
        self.config = {"profile_id": "core"}
        self.secret = SECRET
        self.native_calls: list[str] = []

    # -- broker side ---------------------------------------------------------
    def client(self, *, epoch: int | None = None) -> DispatcherClientV4:
        return DispatcherClientV4(
            self.paths,
            self.execution,
            secret=self.secret,
            broker_id=self.broker_id,
            authority_root=str(self.authority_root),
            epoch=self.epoch if epoch is None else epoch,
            trigger=lambda request_id, budget: None,
            clock=time.time,
            monotonic=time.monotonic,
            sleep=time.sleep,
        )

    def binding(self) -> dict:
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
        binding["contract_sha256"] = digest(binding)
        return binding

    def policy_grant(self, *, mutation: bool = False) -> dict:
        return {
            "policy_id": "cdwo-candidate-default",
            "job_kind": "domain.read",
            "profile": "candidate",
            "mutation": mutation,
            "fixture_ref": None,
            "fixture_manifest_sha256": None,
            "document_session_ref": None,
            "allowed_output_roots": [],
        }

    def request(self, *, binding: dict, request_id: str | None = None) -> dict:
        return signed(
            {
                "protocol_version": 3,
                "request_id": request_id or str(uuid.uuid4()),
                "session_id": str(uuid.uuid4()),
                "instance": self.identity.to_dict(),
                "document_id": "fixture-document",
                "transaction_id": str(uuid.uuid4()),
                "prepared_action_id": str(uuid.uuid4()),
                "plan_sha256": "b" * 64,
                "config_sha256": CONFIG_SHA,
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
            self.secret,
        )

    def publish(
        self,
        *,
        binding: dict | None = None,
        grant: dict | None = None,
        epoch: int | None = None,
        timeout: float = 0.2,
    ) -> dict:
        binding = binding or self.binding()
        grant = grant or self.policy_grant()
        request = self.request(binding=binding)
        fields = {
            "job_id": str(uuid.uuid4()),
            "step_id": CAPABILITY,
            "permit_id": str(uuid.uuid4()),
            "document_generation": 1,
        }
        outcome = self.client(epoch=epoch).publish(
            request,
            fence_fields=fields,
            policy_hash=validate_policy_grant(grant),
            document_id="fixture-document",
            document_generation=fields["document_generation"],
            instance_process_key=self.identity.key,
            plugin_nonce=self.identity.plugin_session_nonce,
            job_id=fields["job_id"],
            step_id=fields["step_id"],
            permit_id=fields["permit_id"],
            timeout=timeout,
        )
        self.request_ = request
        self.fields = fields
        return outcome

    def port(
        self, *, authority_root: Path | str | None = None, authority: FenceAuthority | None = None
    ) -> DispatcherPortV4:
        binding = self.binding()
        return DispatcherPortV4(
            self.paths,
            self.execution,
            secret=self.secret,
            authority_root=str(authority_root or self.authority_root),
            config_sha256=CONFIG_SHA,
            contract_sha256=binding["contract_sha256"],
            instance_process_key=self.identity.key,
            clock=time.time,
            guard_timeout_ms=0,
            authority=authority,
        )

    def scripted_entry(self, port: DispatcherPortV4, *, write_receipt: bool = True):
        """Kernel side of one command: guard, entry CAS, one scripted native call, receipt."""
        with port.claim(self.request_["request_id"]) as claimed:
            self.native_calls.append(self.request_["request_id"])
            result = {
                "protocol_version": 3,
                "request_id": self.request_["request_id"],
                "transport_state": "responded",
                "api_outcome": "success",
                "postcondition_state": "passed",
                "effect_state": "none",
                "native_started": True,
                "reason_code": None,
                "result": True,
                "evidence_origin": "scripted",
                "artifacts": [],
            }
            if write_receipt:
                return port.write_receipt(claimed, result)
        return None


@pytest.fixture
def harness(tmp_path):
    return Harness(tmp_path)


def test_cd021_the_same_md_process_shares_one_execution_mutex():
    first, second = _identity(nonce=str(uuid.uuid4())), _identity(nonce=str(uuid.uuid4()))
    assert first.pid == second.pid and first.plugin_session_nonce != second.plugin_session_nonce
    assert physical_instance_key(first, sid=SID, session_id=SESSION) == physical_instance_key(
        second, sid=SID, session_id=SESSION
    )
    held = InstanceGuard.for_instance(first, timeout_ms=0, sid=SID, session_id=SESSION)
    other = InstanceGuard.for_instance(second, timeout_ms=0, sid=SID, session_id=SESSION)
    assert held.name == other.name
    assert held.acquire().acquired
    contender: list[object] = []
    worker = threading.Thread(
        target=lambda: contender.append(InstanceGuard("", timeout_ms=0, name=held.name).acquire())
    )
    worker.start()
    worker.join(timeout=30)
    try:
        assert contender and contender[0].acquired is False  # one mutex per physical process
        assert contender[0].reason_code == "guard_timeout"
    finally:
        held.release()
    moved = _identity(pid=first.pid + 1, nonce=first.plugin_session_nonce)
    assert physical_instance_key(moved, sid=SID, session_id=SESSION) != physical_instance_key(
        first, sid=SID, session_id=SESSION
    )


def test_cd021_guard_name_does_not_depend_on_the_plugin_nonce():
    first = _identity(nonce=str(uuid.uuid4()))
    second = _identity(nonce=str(uuid.uuid4()))
    key = physical_instance_key(first, sid=SID, session_id=SESSION)
    assert execution_guard_name(sid=SID, process_key=key) == execution_guard_name(
        sid=SID, process_key=physical_instance_key(second, sid=SID, session_id=SESSION)
    )


def test_cd026_shared_modules_import_and_guard_without_pywin32(tmp_path):
    blocker = tmp_path / "no_pywin32.py"
    blocker.write_text(
        textwrap.dedent("""
        import sys

        class Blocker:
            def find_module(self, name, path=None):
                return self if name.split(".")[0].startswith("win32") else None
            def find_spec(self, name, path=None, target=None):
                if name.split(".")[0].startswith("win32") or name == "pythoncom":
                    raise ImportError("pywin32 blocked for this check")
                return None

        sys.meta_path.insert(0, Blocker())
        """),
        encoding="utf-8",
    )
    script = tmp_path / "run.py"
    script.write_text(
        textwrap.dedent("""
        import sys
        sys.path.insert(0, r"%s")
        sys.path.insert(0, r"%s")
        import no_pywin32                                     # noqa: F401 - installs the blocker
        from marvd_mcp.shared.fence import InstanceGuard, current_sid_string
        from marvd_mcp.shared.command_v4 import make_receipt_v4  # noqa: F401
        from marvd_mcp.ipc_v4 import DispatcherPortV4          # noqa: F401
        guard = InstanceGuard("cd026-shared-modules", timeout_ms=0)
        assert guard.acquire().acquired
        guard.release()
        assert current_sid_string() is None or current_sid_string().startswith("S-")
        print("PYWIN32_FREE_OK")
        """)
        % (REPO / "src", blocker.parent),
        encoding="utf-8",
    )
    completed = subprocess.run(
        [sys.executable, str(script)], capture_output=True, text=True, timeout=120
    )
    assert completed.returncode == 0, completed.stderr
    assert "PYWIN32_FREE_OK" in completed.stdout


def test_cd022_a_stale_epoch_never_reaches_native(harness):
    harness.publish()
    # The broker is re-elected: the published command carries the previous epoch.
    harness.ownership.claim_leadership(
        harness.identity.key, broker_instance_id=str(uuid.uuid4()), epoch=2
    )
    port = harness.port(authority=FenceAuthority(harness.authority_root))
    with pytest.raises(ExecutionRefused) as refusal, port.claim(harness.request_["request_id"]):
        harness.native_calls.append(harness.request_["request_id"])
    assert refusal.value.reason_code == "FENCE_EPOCH_STALE"
    assert harness.native_calls == []
    assert harness.execution.command(harness.request_["request_id"])["state"] == "issued"


def test_cd022_an_unreadable_authority_is_refused_not_guessed(harness, tmp_path):
    harness.publish()
    port = harness.port(authority=FenceAuthority(tmp_path / "absent-authority"))
    with pytest.raises(ExecutionRefused) as refusal, port.claim(harness.request_["request_id"]):
        harness.native_calls.append(harness.request_["request_id"])
    assert refusal.value.reason_code == "FENCE_AUTHORITY_UNAVAILABLE"
    assert harness.native_calls == []


def test_cd047_a_redelivered_wake_cannot_enter_the_same_command_twice(harness):
    """The reviewed click can be repeated after a refusal; the entry CAS still calls native once."""
    harness.publish()
    request_id = harness.request_["request_id"]
    harness.scripted_entry(harness.port())
    assert harness.native_calls == [request_id]
    assert harness.execution.command(request_id)["state"] == "receipted"
    with pytest.raises(ExecutionRefused) as refusal:
        harness.scripted_entry(harness.port())
    assert refusal.value.reason_code == "COMMAND_TERMINAL"
    assert harness.native_calls == [request_id]


def test_cd048_an_entered_command_refuses_the_next_click_before_native(harness):
    """A second dispatcher run for an entered command is refused before the native call."""
    harness.publish()
    request_id = harness.request_["request_id"]
    command = harness.execution.command(request_id)
    entered = harness.execution.enter_native(
        request_id=request_id,
        command_sha256=command["command_sha256"],
        permit_id=harness.fields["permit_id"],
        instance_process_key=harness.identity.key,
        plugin_nonce=harness.identity.plugin_session_nonce,
        broker_id=command["broker_id"],
        epoch=harness.epoch,
        job_id=harness.fields["job_id"],
        step_id=harness.fields["step_id"],
        document_generation=harness.fields["document_generation"],
        grant_hash=validate_policy_grant(harness.policy_grant()),
    )
    assert entered["entered"] is True
    with pytest.raises(ExecutionRefused) as refusal:
        harness.scripted_entry(harness.port())
    assert refusal.value.reason_code == "COMMAND_ALREADY_ENTERED"
    assert harness.native_calls == []


def test_cd023_another_requests_permit_cannot_enter(harness):
    harness.publish()
    first_request, first_fields = harness.request_, dict(harness.fields)
    harness.publish()  # second command, second permit
    other_permit = first_fields["permit_id"]
    entered = harness.execution.enter_native(
        request_id=harness.request_["request_id"],
        command_sha256=harness.execution.command(harness.request_["request_id"])["command_sha256"],
        permit_id=other_permit,
        instance_process_key=harness.identity.key,
        plugin_nonce=harness.identity.plugin_session_nonce,
        broker_id=harness.execution.command(harness.request_["request_id"])["broker_id"],
        epoch=1,
        job_id=first_fields["job_id"],
        step_id=first_fields["step_id"],
        document_generation=1,
        grant_hash="e" * 64,
    )
    assert entered["entered"] is False and entered["reason_code"] == "PERMIT_NOT_FOUND"
    assert harness.execution.command(harness.request_["request_id"])["state"] == "issued"
    assert harness.native_calls == []
    assert harness.execution.receipt(first_request["request_id"]) is None


def test_cd024_published_without_entry_is_uncertain_and_not_an_effect(harness):
    outcome = harness.publish()
    request_id = harness.request_["request_id"]
    assert outcome["transport_state"] == "uncertain"
    assert outcome["reason_code"] == "REQUEST_UNCERTAIN"
    assert harness.execution.command(request_id)["state"] == "issued"
    assert harness.execution.permit(request_id)["state"] == "issued"
    assert [row["kind"] for row in harness.execution.events(request_id)] == ["issued", "unknown"]
    assert harness.execution.receipt(request_id) is None
    observed = harness.client().observe(request_id)
    assert observed["native_entry_state"] == "not_entered"
    assert observed["effect_state"] != "applied"
    assert observed["reason_code"] == "RECOVERY_REQUIRED"


def test_cd025_entry_committed_without_receipt_keeps_unknown(harness):
    harness.publish()
    request_id = harness.request_["request_id"]
    port = harness.port(authority=FenceAuthority(harness.authority_root))
    harness.scripted_entry(port, write_receipt=False)  # crash between CAS and receipt
    assert harness.native_calls == [request_id]
    assert harness.execution.command(request_id)["state"] == "entering"
    assert harness.execution.permit(request_id)["state"] == "entered"
    assert harness.execution.receipt(request_id) is None
    observed = harness.client().observe(request_id)
    assert observed["native_entry_state"] == "entry_committed"
    assert observed["effect_state"] == "unknown"
    assert observed["reason_code"] == "RECOVERY_REQUIRED"
    assert observed["api_outcome"] != "success"


def _kernel32_ctypes():
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    return kernel32


def abandon_mutex(name: str):
    """Keep the mutex object alive here while a child acquires it and dies without releasing."""
    kernel32 = _kernel32_ctypes()
    probe = kernel32.CreateMutexW(None, False, name)
    assert probe
    holder = subprocess.Popen(
        [
            sys.executable,
            "-c",
            textwrap.dedent("""
        import ctypes, os
        from ctypes import wintypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
        kernel32.CreateMutexW.restype = wintypes.HANDLE
        handle = kernel32.CreateMutexW(None, False, r"%s")
        assert handle and kernel32.WaitForSingleObject(handle, 0) == 0
        print("HELD", flush=True)
        os._exit(0)                      # dies while owning the mutex: it becomes abandoned
        """)
            % name,
        ],
        stdout=subprocess.PIPE,
        text=True,
    )
    assert holder.stdout.readline().strip() == "HELD"
    assert holder.wait(timeout=60) == 0
    return kernel32, probe


def release_mutex(kernel32, probe) -> None:
    kernel32.CloseHandle(probe)


def test_cd027_an_abandoned_guard_is_never_trusted(harness):
    name = InstanceGuard.for_instance(harness.identity).name
    kernel32, probe = abandon_mutex(name)
    try:
        guard = InstanceGuard("", timeout_ms=0, name=name)
        result = guard.acquire()
        assert result.acquired and result.abandoned
        guard.release()
    finally:
        release_mutex(kernel32, probe)


def test_cd027_the_port_refuses_an_abandoned_execution_guard(tmp_path, harness):
    name = InstanceGuard.for_instance(harness.identity).name
    kernel32, probe = abandon_mutex(name)
    try:
        harness.publish()
        port = harness.port(authority=FenceAuthority(harness.authority_root))
        with pytest.raises(ExecutionRefused) as refusal, port.claim(harness.request_["request_id"]):
            harness.native_calls.append(harness.request_["request_id"])
        assert refusal.value.reason_code == "CONSISTENCY_UNPROVEN"
        assert harness.native_calls == []
        assert harness.execution.command(harness.request_["request_id"])["state"] == "issued"
    finally:
        release_mutex(kernel32, probe)


def test_cd028_control_reads_answer_while_native_is_inside(harness):
    harness.publish()
    request_id = harness.request_["request_id"]
    port = harness.port(authority=FenceAuthority(harness.authority_root))
    inside: list[dict] = []

    def native():
        # Separate connections must answer while the kernel holds the guard (no open tx).
        inside.append(harness.execution.command(request_id))
        inside.append(harness.ownership.state(harness.identity.key))

    with port.claim(request_id) as claimed:
        harness.native_calls.append(request_id)
        native()
        assert inside[0]["state"] == "entering"
        assert inside[1]["native_state"] == "idle"  # entry is the broker's later observation
        result = {
            "protocol_version": 3,
            "request_id": request_id,
            "transport_state": "responded",
            "api_outcome": "success",
            "postcondition_state": "passed",
            "effect_state": "none",
            "native_started": True,
            "reason_code": None,
            "result": True,
            "evidence_origin": "scripted",
            "artifacts": [],
        }
        port.write_receipt(claimed, result)
    assert harness.execution.command(request_id)["state"] == "receipted"


def test_cd029_a_nonempty_dict_is_not_a_trust_proof(tmp_path):
    store = JobStore(tmp_path)
    ownership = OwnershipStore(store)
    ownership.claim_leadership("instance-a", broker_instance_id=str(uuid.uuid4()), epoch=1)
    with pytest.raises(OwnershipConflict) as fake:
        ownership.set_document_trust(
            "instance-a", "trusted", reason="because", evidence={"basis": "fixture"}
        )
    assert str(fake.value).startswith("TRUST_PROOF_INVALID")
    unknown = VerifiedResolutionProof(
        resolution_id=str(uuid.uuid4()), classification="no_native_permit"
    )
    with pytest.raises(OwnershipConflict) as missing:
        ownership.set_document_trust("instance-a", "trusted", reason="because", evidence=unknown)
    assert str(missing.value) == "TRUST_PROOF_UNKNOWN_RESOLUTION"
    abandoned = VerifiedResolutionProof(
        resolution_id=str(uuid.uuid4()), classification="no_native_permit", guard_abandoned=True
    )
    with pytest.raises(OwnershipConflict):
        ownership.set_document_trust("instance-a", "trusted", reason="because", evidence=abandoned)
    resolution = ownership.record_resolution(
        "instance-a",
        "orphan_adopted",
        detail={
            "classification": "no_native_permit",
            "guard_abandoned": False,
            "unsettled_before": [],
        },
    )
    proof = VerifiedResolutionProof(
        resolution_id=resolution["resolution_id"], classification="no_native_permit"
    )
    state = ownership.set_document_trust(
        "instance-a", "trusted", reason="orphan_adopted", evidence=proof
    )
    assert state["document_trust"] == "trusted"
    typed = ownership.events("instance-a")[-1]["detail"]["evidence"]
    assert typed["resolution_id"] == resolution["resolution_id"]
    assert (
        ownership.set_document_trust(
            "instance-a", "recovery_required", reason="later native unknown"
        )["document_trust"]
        == "recovery_required"
    )
    with pytest.raises(OwnershipConflict):
        ownership.set_document_trust("instance-a", "trusted", reason="stale proof", evidence=proof)


def test_n03_enter_native_v4_records_entry_without_consuming_the_return_slot(tmp_path):
    store = JobStore(tmp_path)
    ownership = OwnershipStore(store)
    ownership.claim_leadership("instance-a", broker_instance_id=str(uuid.uuid4()), epoch=1)
    job_id, permit_id = str(uuid.uuid4()), str(uuid.uuid4())
    state = ownership.enter_native_v4(
        "instance-a",
        permit_id=permit_id,
        job_id=job_id,
        step_id=CAPABILITY,
        command_sha256="d" * 64,
        entered_at=time.time(),
        evidence="execution_event_entered",
    )
    assert state["native_state"] == "executing" and state["native_job_id"] == job_id
    kinds = [row["kind"] for row in ownership.events("instance-a")]
    assert kinds[-1] == "native_enter_v4"
    with pytest.raises(OwnershipConflict) as conflict:
        ownership.enter_native_v4(
            "instance-a",
            permit_id=permit_id,
            job_id=str(uuid.uuid4()),
            step_id=CAPABILITY,
            command_sha256="d" * 64,
            entered_at=time.time(),
        )
    assert str(conflict.value) == "NATIVE_IN_PROGRESS"
    finished = ownership.finish_native("instance-a", outcome="completed")
    assert finished["native_state"] == "idle"
    with pytest.raises(ValueError):
        ownership.enter_native_v4(
            "instance-a",
            permit_id="not-a-uuid",
            job_id=job_id,
            step_id=CAPABILITY,
            command_sha256="d" * 64,
            entered_at=time.time(),
        )


def test_the_broker_binds_the_job_context_for_the_candidate_wire():
    """NativeBridge.job binds one broker-owned job context and refuses a nested binding (04.F)."""
    import types

    from marvd_mcp.native_runtime import NativeBridge, NativeSession

    bridge = object.__new__(NativeBridge)
    bridge.job_context = None
    assert bridge.job_context is None
    with bridge.job({"job_id": "job-1", "policy_grant": {"policy_id": "p"}}):
        assert bridge.job_context["job_id"] == "job-1"
        with (
            pytest.raises(ValueError, match="JOB_CONTEXT_ALREADY_BOUND"),
            bridge.job({"job_id": "job-2"}),
        ):
            pass
    assert bridge.job_context is None
    session = object.__new__(NativeSession)
    session.bridge = types.SimpleNamespace(profile_version=4, job_context=None)
    with pytest.raises(ValueError, match="JOB_CONTEXT_REQUIRED"):
        NativeSession._call_v4(
            session,
            {"capability_id": CAPABILITY},
            binding={},
            outputs=[],
            effects=frozenset(),
            timeout=5,
            target_preconditions=None,
            job_context={},
        )
    for broken in (
        {"job_id": "not-a-uuid", "policy_grant": {"policy_id": "p"}},
        {"job_id": str(uuid.uuid4())},
    ):
        with pytest.raises(ValueError, match="JOB_CONTEXT_REQUIRED"):
            NativeSession._call_v4(
                session,
                {"capability_id": CAPABILITY},
                binding={},
                outputs=[],
                effects=frozenset(),
                timeout=5,
                target_preconditions=None,
                job_context=broken,
            )
