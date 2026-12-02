"""Once-only disposition of authenticated disposable generated workers.

Broker revocation and runtime fencing precede process termination. Neither
fence settles a native request, releases an unknown writer, or refunds calls.
"""

import os
import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

from .generated_candidates import (
    AbandonmentEvidence,
    AbandonmentPermit,
    ActionKind,
    CandidateEvidence,
    EvidenceRejected,
    RetirementEvidence,
    WorkerEvidence,
)
from .security import sign_mapping, verify_mapping
from .shared.codec import NativeCodec, canonical_bytes, digest, loads
from .shared.protocol import InstanceIdentity, validate_receipt, validate_request


def _require(value, reason):
    if not value:
        raise EvidenceRejected(reason)


def _physical(instance):
    from .shared.generated_worker_fence import physical_key

    return physical_key(instance)


def _ordinary_creation(instance):
    _require(
        type(instance) is dict
        and set(instance) == {"pid", "process_start_time", "plugin_session_nonce"}
        and type(instance["pid"]) is int
        and instance["pid"] > 0
        and type(instance["process_start_time"]) is int
        and 0 < instance["process_start_time"] < 2**64
        and type(instance["plugin_session_nonce"]) is str
        and bool(instance["plugin_session_nonce"]),
        "GENERATED_ORDINARY_PROCESS_IDENTITY_INVALID",
    )
    try:
        return datetime(1601, 1, 1, tzinfo=UTC) + timedelta(
            microseconds=instance["process_start_time"] // 10
        )
    except (ValueError, OverflowError) as error:
        raise EvidenceRejected("GENERATED_ORDINARY_PROCESS_IDENTITY_INVALID") from error


def _same_process(instance, expected):
    if type(instance) is dict and "process_start_time" in instance:
        created = _ordinary_creation(instance)
        actual = InstanceIdentity.from_mapping(expected).to_dict()
        return instance["pid"] == actual["pid"] and created == datetime.fromisoformat(
            actual["process_created_at"].replace("Z", "+00:00")
        )
    return _physical(instance) == _physical(expected)


def require_worker_not_fenced(authority_root, *, instance, worker_id=None, db=None):
    """Read-only admission check; an existing caller transaction may be supplied."""
    if db is None:
        path = Path(authority_root).resolve() / "jobs.sqlite3"
        if not path.is_file():
            return
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as connection:
            return require_worker_not_fenced(
                authority_root, instance=instance, worker_id=worker_id, db=connection
            )
    exists = db.execute(
        "SELECT type FROM sqlite_master WHERE name='generated_worker_fences'"
    ).fetchone()
    if exists:
        _require(exists[0] == "table", "GENERATED_BROKER_FENCE_SCHEMA_INVALID")
        columns = {row[1] for row in db.execute("PRAGMA table_info(generated_worker_fences)")}
        _require(
            {"physical_key", "worker_id", "run_id", "action_id", "instance_json", "record_json"}
            <= columns,
            "GENERATED_BROKER_FENCE_SCHEMA_INVALID",
        )
        if type(instance) is dict and "process_start_time" in instance:
            _ordinary_creation(instance)
            rows = db.execute(
                "SELECT instance_json,worker_id FROM generated_worker_fences"
            ).fetchall()
            _require(
                not any(
                    (worker_id is not None and row[1] == worker_id)
                    or _same_process(instance, loads(bytes(row[0])))
                    for row in rows
                ),
                "GENERATED_WORKER_FENCED",
            )
        else:
            row = db.execute(
                "SELECT 1 FROM generated_worker_fences WHERE physical_key=? OR worker_id=?",
                (_physical(instance), worker_id),
            ).fetchone()
            _require(row is None, "GENERATED_WORKER_FENCED")


class HeldWindowsProcess:
    """Identity and termination use the same held Windows process object."""

    def __init__(self, expected, owner, *, terminate=False):
        _require(os.name == "nt", "GENERATED_PROCESS_WINDOWS_REQUIRED")
        _require(
            type(expected.get("pid")) is int
            and expected["pid"] > 0
            and expected["pid"] != os.getpid(),
            "GENERATED_PROCESS_TARGET_INVALID",
        )
        import ctypes
        from ctypes import wintypes

        import win32security

        self.ctypes, self.wintypes = ctypes, wintypes
        kernel = self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel.GetProcessTimes.argtypes = [wintypes.HANDLE] + [
            ctypes.POINTER(wintypes.FILETIME)
        ] * 4
        kernel.GetProcessTimes.restype = wintypes.BOOL
        kernel.QueryFullProcessImageNameW.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            wintypes.LPWSTR,
            ctypes.POINTER(wintypes.DWORD),
        ]
        kernel.QueryFullProcessImageNameW.restype = wintypes.BOOL
        kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel.WaitForSingleObject.restype = wintypes.DWORD
        kernel.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
        kernel.TerminateProcess.restype = wintypes.BOOL
        self.handle = kernel.OpenProcess(
            0x1000 | 0x100000 | (0x0001 if terminate else 0), False, expected["pid"]
        )
        if not self.handle:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            creation, exit_time, kernel_time, user_time = [wintypes.FILETIME() for _ in range(4)]
            if not kernel.GetProcessTimes(
                self.handle,
                *[ctypes.byref(value) for value in (creation, exit_time, kernel_time, user_time)],
            ):
                raise ctypes.WinError(ctypes.get_last_error())
            ticks = (creation.dwHighDateTime << 32) | creation.dwLowDateTime
            created = datetime(1601, 1, 1, tzinfo=UTC) + timedelta(microseconds=ticks // 10)
            self.created = created.isoformat()
            _require(
                self.created == expected["process_created_at"], "GENERATED_PROCESS_CREATION_CHANGED"
            )
            length = wintypes.DWORD(32768)
            buffer = ctypes.create_unicode_buffer(length.value)
            if not kernel.QueryFullProcessImageNameW(self.handle, 0, buffer, ctypes.byref(length)):
                raise ctypes.WinError(ctypes.get_last_error())
            from .atomic import sha256_file

            path = Path(buffer.value).resolve()
            _require(
                path == Path(expected["executable_path"]).resolve()
                and sha256_file(path) == expected["executable_identity"],
                "GENERATED_PROCESS_EXECUTABLE_CHANGED",
            )
            token = win32security.OpenProcessToken(int(self.handle), 0x0008)
            try:
                sid = win32security.ConvertSidToStringSid(
                    win32security.GetTokenInformation(token, win32security.TokenUser)[0]
                )
                session = int(
                    win32security.GetTokenInformation(token, win32security.TokenSessionId)
                )
            finally:
                token.Close()
            _require(
                {"sid": sid, "session_id": session} == owner,
                "GENERATED_PROCESS_WINDOWS_OWNER_CHANGED",
            )
            from .broker.named_pipe import current_identity

            caller = current_identity()
            _require(
                caller.sid == sid and caller.session_id == session,
                "GENERATED_PROCESS_CALLER_OWNER_CHANGED",
            )
            self.identity = {
                "pid": expected["pid"],
                "process_created_at": self.created,
                "executable_identity": expected["executable_identity"],
                "executable_path": str(path),
            }
            self.owner, self.can_terminate = owner, terminate
        except BaseException:
            self.close()
            raise

    def exited(self, wait_ms=0):
        waited = self.kernel.WaitForSingleObject(self.handle, wait_ms)
        if waited == 0xFFFFFFFF:
            raise self.ctypes.WinError(self.ctypes.get_last_error())
        _require(waited in {0, 0x102}, "GENERATED_PROCESS_WAIT_INVALID")
        return waited == 0

    def terminate_and_wait(self, wait_ms):
        _require(self.can_terminate, "GENERATED_PROCESS_TERMINATE_HANDLE_REQUIRED")
        if not self.exited() and not self.kernel.TerminateProcess(self.handle, 0x4D445247):
            raise self.ctypes.WinError(self.ctypes.get_last_error())
        return self.exited(wait_ms)

    def close(self):
        if self.handle:
            self.kernel.CloseHandle(self.handle)
            self.handle = None

    def __enter__(self):
        return self

    def __exit__(self, *unused):
        self.close()


class GeneratedWorkerDisposition:
    def __init__(self, store):
        self.store = store
        with closing(store.jobs.connect()) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS generated_worker_fences(
                  physical_key TEXT PRIMARY KEY, worker_id TEXT NOT NULL, run_id TEXT NOT NULL,
                  action_id TEXT NOT NULL, instance_json BLOB NOT NULL, record_json BLOB NOT NULL);
                CREATE TABLE IF NOT EXISTS generated_dispositions(
                  action_id TEXT PRIMARY KEY, state TEXT NOT NULL, record_json BLOB NOT NULL,
                  result_json BLOB);
                CREATE TABLE IF NOT EXISTS generated_disposal_permits(
                  unresolved_action_id TEXT PRIMARY KEY, worker_id TEXT NOT NULL,
                  record_json BLOB NOT NULL);
                CREATE TABLE IF NOT EXISTS generated_artifact_exclusions(
                  run_id TEXT NOT NULL, worker_id TEXT NOT NULL, action_id TEXT NOT NULL,
                  record_json BLOB NOT NULL, PRIMARY KEY(run_id,worker_id));
            """)

    def _signed(self, value):
        return {**value, "signature": sign_mapping(value, self.store.secret)}

    def policy(self, plan):
        manifest = self.store.approval_manifest(plan.run_id)
        policy = manifest.get("worker_lifecycle_policy")
        _require(
            type(policy) is dict
            and policy.get("contract") == "generated_worker_lifecycle_v1"
            and type(policy.get("allowed_actions")) is list
            and ActionKind.RETIRE.value in policy["allowed_actions"]
            and set(policy["allowed_actions"])
            <= {ActionKind.RETIRE.value, ActionKind.ABANDON.value}
            and policy.get("original_scope_sha256") == digest(manifest["original_scope"])
            and type(policy.get("wait_ms")) is int
            and 1 <= policy["wait_ms"] <= 10000,
            "GENERATED_APPROVED_WORKER_LIFECYCLE_POLICY_REQUIRED",
        )
        return policy

    def _acquisition(self, run_id, worker_id, scope_sha256):
        with closing(self.store.jobs.connect()) as db:
            rows = db.execute(
                'SELECT action_id FROM generated_actions WHERE run_id=? AND kind=? AND '
                "state='verified'",
                (run_id, ActionKind.ACQUIRE.value),
            ).fetchall()
        matches = []
        for row in rows:
            value = self.store.verified_result(row["action_id"])
            if (
                type(value) is WorkerEvidence
                and value.worker_id == worker_id
                and value.scope_sha256 == scope_sha256
            ):
                receipt = self.store.source_receipt(row["action_id"])
                _require(
                    receipt is not None and self.store.source_evidence(row["action_id"]) == value,
                    "GENERATED_WORKER_ACQUISITION_SOURCE_REQUIRED",
                )
                matches.append((self.store.action(row["action_id"]), value, receipt))
        _require(len(matches) == 1, "GENERATED_WORKER_ACQUISITION_SOURCE_REQUIRED")
        return matches[0]

    def _scope(self, plan, worker, receipt, policy):
        source = receipt["source"]
        scope, process, owner = (
            source.get("generated_scope"),
            source.get("process_identity"),
            source.get("windows_owner"),
        )
        _require(
            type(scope) is dict
            and type(process) is dict
            and type(owner) is dict
            and set(owner) == {"sid", "session_id"}
            and type(owner["sid"]) is str
            and type(owner["session_id"]) is int
            and source.get("lifecycle_policy_sha256") == digest(policy)
            and scope.get("run_id") == plan.run_id
            and scope.get("worker_id") == worker.worker_id
            and scope.get("lifecycle_scope_sha256") == worker.scope_sha256,
            "GENERATED_WORKER_LIFECYCLE_SOURCE_REQUIRED",
        )
        identity = InstanceIdentity.from_mapping(scope["instance"])
        original = InstanceIdentity.from_mapping(scope["original"]["instance"])
        approved_original = self.store.approval_manifest(plan.run_id)["original_scope"]
        _require(
            original.to_dict() == approved_original.get("instance")
            and approved_original.get("scope_contract") == "native_document_generation_v1"
            and scope["original"].get("document")
            == {
                "document_id": approved_original.get("document_id"),
                "generation": approved_original.get("document_generation"),
            }
            and original.pid != identity.pid
            and _physical(original) != _physical(identity)
            and all(
                process.get(key) == scope["instance"][key]
                for key in ("pid", "process_created_at", "executable_identity")
            )
            and type(process.get("executable_path")) is str,
            "GENERATED_ORIGINAL_PROCESS_PROTECTED",
        )
        from .garment_execution_scope import _overlap, _root

        outputs = [_root(value) for value in scope["output_roots"]]
        protected = [_root(value) for value in scope["original"]["protected_roots"]]
        approved_roots = approved_original.get("output_roots")
        _require(
            type(approved_roots) is list and approved_roots, "GENERATED_ORIGINAL_ROOTS_UNOBSERVED"
        )
        approved_roots = [_root(value) for value in approved_roots]
        _require(
            outputs
            and protected
            and _root(worker.output_root) in outputs
            and all(
                any(root == prior or prior in root.parents for prior in protected)
                for root in approved_roots
            )
            and not any(_overlap(a, b) for a in outputs for b in (*protected, *approved_roots)),
            "GENERATED_ORIGINAL_ROOTS_PROTECTED",
        )
        return scope, process, owner

    def _runtime(self, source):
        from .broker.garment import _open_source

        request = source.get("native_garment_request")
        if type(request) is dict:
            return _open_source(request, self.store.jobs)
        native = source.get("native_runtime")
        _require(
            type(native) is dict
            and all(
                type(native.get(key)) is str and native[key]
                for key in ("deployment", "runtime_root", "native_contract_request_id")
            ),
            "GENERATED_WORKER_RUNTIME_SOURCE_REQUIRED",
        )
        from .bootstrap import create_v3_runtime

        runtime = create_v3_runtime(Path(native["deployment"]), allow_local_edits=False)
        try:
            _require(
                runtime.bridge.profile_version == 3
                and Path(runtime.bridge.authority_root).resolve() == self.store.jobs.root.resolve()
                and Path(runtime.state_root).resolve() == Path(native["runtime_root"]).resolve(),
                "GENERATED_WORKER_RUNTIME_SOURCE_CHANGED",
            )
            return (
                runtime,
                None,
                None,
                {"authoring": {"native_contract_request_id": native["native_contract_request_id"]}},
                (),
            )
        except BaseException:
            runtime.close()
            raise

    @staticmethod
    def require_bundle(bridge):
        from .atomic import sha256_file

        package = Path(__file__).parent
        for name in ("shared/generated_worker_fence.py", "state/coordinator.py"):
            _require(
                bridge.manifest.get("files", {}).get(name) == sha256_file(package / name),
                "GENERATED_RUNTIME_FENCE_BUNDLE_UNAVAILABLE:" + name,
            )

    @staticmethod
    def _qualified_fence(bridge, record, instance):
        GeneratedWorkerDisposition.require_bundle(bridge)
        from .state.coordinator import InstanceCoordinator

        request_id = record.get("authoring", {}).get("native_contract_request_id")
        _require(type(request_id) is str, "GENERATED_RUNTIME_FENCE_LOADED_SOURCE_REQUIRED")
        journal = InstanceCoordinator(bridge.database).get_request(request_id)
        request = validate_request(
            journal["payload"], bridge.secret, instance=InstanceIdentity.from_mapping(instance)
        )
        receipt = validate_receipt(journal["receipt"], request, bridge.secret)
        result = receipt["operation_result"]
        manifest = NativeCodec().decode(result.get("result"))
        _require(
            request["operation"].get("workflow") == "runtime_manifest"
            and result.get("api_outcome") == "success"
            and type(manifest) is dict
            and manifest.get("plugin_hash")
            == digest(
                {
                    key: value
                    for key, value in bridge.manifest["files"].items()
                    if key.endswith(".py")
                }
            ),
            "GENERATED_RUNTIME_FENCE_LOADED_SOURCE_REQUIRED",
        )

    @staticmethod
    def _actual_launch(scope, process, owner):
        from .config import LOCAL_APP_DATA, MD_EXE

        marker = loads(
            (
                LOCAL_APP_DATA / "MarvD" / "MCP" / "application-launch" / "md-wmi-launch.json"
            ).read_bytes()
        )
        actual = (marker.get("record") or {}).get("process_identity") or {}
        _require(
            marker.get("state") == "created"
            and marker.get("attempt_id") == scope["launch_attempt_id"]
            and marker.get("sid") == owner["sid"]
            and marker.get("session_id") == owner["session_id"]
            and all(
                actual.get(key) == process.get(key)
                for key in ("pid", "process_created_at", "executable_identity", "executable_path")
            )
            and Path(process["executable_path"]).resolve() == Path(MD_EXE).resolve(),
            "GENERATED_ACTUAL_WMI_LAUNCH_REQUIRED",
        )
        return marker

    def _execution(self, acquired, scope):
        purpose = loads(acquired.arguments_json).get("purpose")
        if purpose == "generate":
            key, kind = "candidate/" + scope["candidate_id"] + "/execute", ActionKind.GENERATE
        else:
            _require(
                purpose == "verify_selected" and acquired.key.endswith("/acquire"),
                "GENERATED_WORKER_EXECUTION_SCOPE_CHANGED",
            )
            key, kind = acquired.key.rpartition("/")[0] + "/verify", ActionKind.FINALIZE
        identifier = self.store.action_identity(acquired.run_id, key)
        action = self.store.action(identifier)
        args = loads(action.arguments_json)
        _require(
            action.kind is kind
            and args.get("worker_id") == scope["worker_id"]
            and args.get("worker_scope_sha256") == scope["lifecycle_scope_sha256"],
            "GENERATED_WORKER_EXECUTION_SCOPE_CHANGED",
        )
        child = self.store.child_job(identifier)
        _require(
            child is not None and child["state"] not in {"queued", "running"},
            "GENERATED_WORKER_LIVE_JOB_DISPOSITION_REFUSED",
        )
        return action, child

    def _unknown(self, execution, child, bridge, plan, instance):
        _require(
            child["state"] == "unknown" or (child["result"] or {}).get("effect_state") == "unknown",
            "GENERATED_WORKER_ACTUAL_UNKNOWN_REQUIRED",
        )
        # This runtime has no durable host-consumer entry journal. It cannot prove
        # that an unknown requested consumer did not already cause an effect.
        _require(
            not plan.require_consumer and plan.consumer_id is None,
            "GENERATED_UNKNOWN_CONSUMER_DISPOSITION_UNAVAILABLE",
        )
        from .state.coordinator import InstanceCoordinator

        coordinator = InstanceCoordinator(bridge.database)
        with bridge.database.connection() as db:
            rows = db.execute(
                "SELECT * FROM requests WHERE instance_key=?",
                (InstanceIdentity.from_mapping(instance).key,),
            ).fetchall()
            budget = db.execute(
                "SELECT * FROM native_parent_budgets WHERE job_id=?", (child["job_id"],)
            ).fetchone()
        _require(
            budget is not None
            and budget["parent_limit"] == execution.native_reservation
            and loads(bytes(budget["instance_json"])) == instance
            and (budget["state"] == "unknown" or budget["pending_json"] is not None),
            "GENERATED_UNKNOWN_NATIVE_COUNTER_SOURCE_REQUIRED",
        )
        uncertain = []
        for row in rows:
            journal = coordinator.get_request(row["id"])
            request = validate_request(journal["payload"], bridge.secret)
            if row["state"] in {"responded", "cancelled"}:
                if journal["receipt"] is not None:
                    result = validate_receipt(journal["receipt"], request, bridge.secret)[
                        "operation_result"
                    ]
                    if (
                        result.get("effect_state") != "unknown"
                        and result.get("api_outcome") != "unknown"
                    ):
                        continue
                elif row["state"] == "cancelled" and not row["native_started"]:
                    continue
            binding = bridge.bindings.get(request["operation"]["capability_id"])
            _require(
                type(binding) is dict
                and type(binding.get("effects")) is list
                and not set(binding["effects"]) & {"external"},
                "GENERATED_UNKNOWN_EXTERNAL_DISPOSITION_REFUSED",
            )
            _require(
                request.get("native_call_budget", {}).get("parent_job_id") == child["job_id"],
                "GENERATED_UNRELATED_UNKNOWN_DISPOSITION_REFUSED",
            )
            uncertain.append(
                {
                    "request_id": row["id"],
                    "request_sha256": digest(request),
                    "state": row["state"],
                    "native_started": row["native_started"],
                }
            )
        _require(uncertain, "GENERATED_WORKER_ACTUAL_UNKNOWN_REQUIRED")
        return {
            "requests": uncertain,
            "native_budget": {
                key: loads(bytes(budget[key])) if isinstance(budget[key], bytes) else budget[key]
                for key in budget
            },
        }

    def permit_unknown_disposal(self, plan, worker, unresolved_action_id):
        policy = self.policy(plan)
        _require(
            ActionKind.ABANDON.value in policy["allowed_actions"], "GENERATED_ABANDON_NOT_APPROVED"
        )
        acquired, actual, receipt = self._acquisition(
            plan.run_id, worker.worker_id, worker.scope_sha256
        )
        _require(actual == worker, "GENERATED_WORKER_SCOPE_CHANGED")
        scope, process, owner = self._scope(plan, worker, receipt, policy)
        execution, child = self._execution(acquired, scope)
        _require(execution.action_id == unresolved_action_id, "GENERATED_UNRESOLVED_ACTION_CHANGED")
        runtime, _, _, record, _ = self._runtime(receipt["source"])
        try:
            self._qualified_fence(runtime.bridge, record, scope["instance"])
            unknown = self._unknown(execution, child, runtime.bridge, plan, scope["instance"])
            self._actual_launch(scope, process, owner)
            with HeldWindowsProcess(process, owner):
                pass
            value = self._signed(
                {
                    "contract": "generated_disposal_permit_v1",
                    "run_id": plan.run_id,
                    "worker_id": worker.worker_id,
                    "scope_sha256": worker.scope_sha256,
                    "unresolved_action_id": unresolved_action_id,
                    "lifecycle_policy_sha256": digest(policy),
                    "acquisition_receipt_sha256": digest(receipt),
                    "unknown_native_source": unknown,
                }
            )
            with closing(self.store.jobs.connect()) as db:
                db.execute(
                    "INSERT OR IGNORE INTO generated_disposal_permits VALUES(?,?,?)",
                    (unresolved_action_id, worker.worker_id, canonical_bytes(value)),
                )
                row = db.execute(
                    'SELECT record_json FROM generated_disposal_permits WHERE '
                    'unresolved_action_id=?',
                    (unresolved_action_id,),
                ).fetchone()
            retained = loads(bytes(row[0]))
            _require(
                verify_mapping(retained, self.store.secret)
                and retained["worker_id"] == worker.worker_id
                and retained["acquisition_receipt_sha256"] == digest(receipt)
                and retained["lifecycle_policy_sha256"] == digest(policy),
                "GENERATED_DISPOSAL_PERMIT_CHANGED",
            )
            return AbandonmentPermit(
                worker.worker_id,
                unresolved_action_id,
                digest(policy),
                "generated-disposal-permit:" + digest(retained),
            )
        finally:
            runtime.close()

    def _row(self, action):
        self.store._same_action(action)
        with closing(self.store.jobs.connect()) as db:
            row = db.execute(
                "SELECT * FROM generated_dispositions WHERE action_id=?", (action.action_id,)
            ).fetchone()
        if row:
            value = loads(bytes(row["record_json"]))
            _require(
                verify_mapping(value, self.store.secret)
                and value.get("action_id") == action.action_id
                and value.get("arguments_sha256") == digest(loads(action.arguments_json)),
                "GENERATED_DISPOSITION_JOURNAL_CHANGED",
            )
        return row

    def _job_instance(self, db, identifier, request):
        instance = request.get("approval_receipt", {}).get("scope", {}).get("instance")
        if type(instance) is dict:
            return instance
        if request.get("grant_id"):
            row = db.execute(
                "SELECT grant_json FROM authoring_sessions WHERE grant_id=?", (request["grant_id"],)
            ).fetchone()
            if row:
                grant = loads(row[0])
                instance = grant.get("scope", {}).get("instance") or grant.get("instance")
                if type(instance) is dict:
                    return instance
        row = db.execute(
            "SELECT * FROM generated_actions WHERE child_job_id=?", (identifier,)
        ).fetchone()
        if row and row["kind"] == ActionKind.FINALIZE.value:
            args = loads(bytes(row["arguments_json"]))
            _, _, receipt = self._acquisition(
                row["run_id"], args["worker_id"], args["worker_scope_sha256"]
            )
            scope = receipt["source"].get("generated_scope")
            _require(
                type(scope) is dict and type(scope.get("instance")) is dict,
                "GENERATED_FINALIZER_ACQUISITION_SOURCE_REQUIRED",
            )
            return scope["instance"]
        return None

    def _broker_fence(self, action, scope, record):
        identity, physical = (
            InstanceIdentity.from_mapping(scope["instance"]),
            _physical(scope["instance"]),
        )
        with closing(self.store.jobs.connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                prior = db.execute(
                    "SELECT action_id FROM generated_dispositions WHERE action_id=?",
                    (action.action_id,),
                ).fetchone()
                _require(prior is None, "GENERATED_DISPOSITION_OBSERVE_ONLY")
                for row in db.execute(
                    "SELECT id,request_json FROM jobs WHERE state='running'"
                ).fetchall():
                    request = loads(row["request_json"])
                    target = self._job_instance(db, row["id"], request)
                    if type(target) is dict and target.get("pid") == identity.pid:
                        _require(
                            not _same_process(target, scope["instance"]),
                            "GENERATED_WORKER_LIVE_JOB_DISPOSITION_REFUSED",
                        )
                    elif target is None and request.get("pid") == identity.pid:
                        raise EvidenceRejected("GENERATED_WORKER_LIVE_JOB_DISPOSITION_REFUSED")
                for row in db.execute(
                    "SELECT id,request_json FROM jobs WHERE state='unknown' AND id<>?",
                    (record["child_job_id"],),
                ).fetchall():
                    request = loads(row["request_json"])
                    target = self._job_instance(db, row["id"], request)
                    if type(target) is dict and target.get("pid") == identity.pid:
                        _require(
                            not _same_process(target, scope["instance"]),
                            "GENERATED_UNRELATED_UNKNOWN_DISPOSITION_REFUSED",
                        )
                    elif target is None and request.get("pid") == identity.pid:
                        raise EvidenceRejected("GENERATED_UNRELATED_UNKNOWN_DISPOSITION_REFUSED")
                # Preserve all running/unknown job, request, counter and writer rows.
                grants, queued = [], []
                for row in db.execute(
                    "SELECT grant_id,grant_json FROM authoring_sessions WHERE revoked=0"
                ).fetchall():
                    grant = loads(row["grant_json"])
                    instance = grant.get("scope", {}).get("instance") or grant.get("instance")
                    if (
                        type(instance) is dict
                        and instance.get("pid") == identity.pid
                        and _same_process(instance, scope["instance"])
                    ):
                        grants.append(row["grant_id"])
                        db.execute(
                            "UPDATE authoring_sessions SET revoked=1 WHERE grant_id=?",
                            (row["grant_id"],),
                        )
                for row in db.execute(
                    "SELECT id,request_json FROM jobs WHERE state='queued'"
                ).fetchall():
                    request = loads(row["request_json"])
                    instance = self._job_instance(db, row["id"], request)
                    if (
                        type(instance) is dict
                        and instance.get("pid") == identity.pid
                        and _same_process(instance, scope["instance"])
                    ):
                        db.execute(
                            'UPDATE jobs SET '
                            "state='cancelled',cancel_requested=1,updated_at=? WHERE id=? "
                            "AND state='queued'",
                            (self.store.jobs.clock(), row["id"]),
                        )
                        self.store.jobs._event(
                            db,
                            row["id"],
                            "generated_worker_fenced_before_dispatch",
                            {"action_id": action.action_id},
                        )
                        queued.append(row["id"])
                permits = [
                    row[0]
                    for row in db.execute(
                        'SELECT permit_id FROM permits WHERE instance_key=? AND consumed_at '
                        'IS NULL AND refused_at IS NULL',
                        (identity.key,),
                    )
                ]
                db.execute(
                    "UPDATE permits SET refused_at=?,refuse_reason='GENERATED_WORKER_FENCED'"
                    ' WHERE instance_key=? AND consumed_at IS NULL AND refused_at IS NULL',
                    (self.store.jobs.clock(), identity.key),
                )
                record = self._signed(
                    {
                        **record,
                        "revoked_grants": grants,
                        "cancelled_queued_jobs": queued,
                        "refused_unconsumed_permits": permits,
                    }
                )
                if action.kind is ActionKind.ABANDON:
                    exclusion = self._signed(
                        {
                            "contract": "generated_artifact_exclusion_v1",
                            "run_id": action.run_id,
                            "worker_id": scope["worker_id"],
                            "action_id": action.action_id,
                            "candidate_id": scope["candidate_id"],
                            "output_roots": scope["output_roots"],
                            "reason": "unknown_disposable_worker",
                            "native_outcome": "unchanged",
                        }
                    )
                    db.execute(
                        "INSERT INTO generated_artifact_exclusions VALUES(?,?,?,?)",
                        (
                            action.run_id,
                            scope["worker_id"],
                            action.action_id,
                            canonical_bytes(exclusion),
                        ),
                    )
                    record = self._signed({**record, "artifact_exclusion": exclusion})
                db.execute(
                    "INSERT INTO generated_worker_fences VALUES(?,?,?,?,?,?)",
                    (
                        physical,
                        scope["worker_id"],
                        action.run_id,
                        action.action_id,
                        canonical_bytes(scope["instance"]),
                        canonical_bytes(record),
                    ),
                )
                db.execute(
                    "INSERT INTO generated_dispositions VALUES(?,'broker_fenced',?,NULL)",
                    (action.action_id, canonical_bytes(record)),
                )
                db.execute("COMMIT")
            except BaseException:
                db.execute("ROLLBACK")
                raise
        return record

    def dispatch(self, action):
        _require(
            action.kind in {ActionKind.RETIRE, ActionKind.ABANDON},
            "GENERATED_DISPOSITION_KIND_INVALID",
        )
        if self._row(action) is not None:
            return self.observe(action)
        self.store._validate_record(self.store._record(action.run_id), require_live=True)
        plan, args = self.store.load_approved_batch(action.run_id), loads(action.arguments_json)
        policy = self.policy(plan)
        _require(
            action.kind.value in policy["allowed_actions"], "GENERATED_DISPOSITION_NOT_APPROVED"
        )
        acquired, worker, receipt = self._acquisition(
            action.run_id, args["worker_id"], args["worker_scope_sha256"]
        )
        scope, process, owner = self._scope(plan, worker, receipt, policy)
        execution, child = self._execution(acquired, scope)
        runtime, _, _, retained, _ = self._runtime(receipt["source"])
        try:
            bridge = runtime.bridge
            self._qualified_fence(bridge, retained, scope["instance"])
            launch = self._actual_launch(scope, process, owner)
            writer_release = None
            if action.kind is ActionKind.RETIRE:
                if execution.kind is ActionKind.GENERATE:
                    from .native_generated_candidates import authenticate_generated_child

                    candidate = authenticate_generated_child(self.store, execution, child)
                    _require(
                        type(candidate) is CandidateEvidence
                        and candidate.terminal_settlement_ref == args.get("terminal_settlement_ref")
                        and candidate.project_manifest_ref == args.get("preserve_project_manifest")
                        and candidate.artifact_manifest_ref
                        == args.get("preserve_artifact_manifest"),
                        "GENERATED_RETIRE_TERMINAL_SOURCE_CHANGED",
                    )
                    terminal_source = self.store.source_receipt(execution.action_id)["source"]
                    writer_release = {
                        "instance": scope["instance"],
                        "terminal_settlement_ref": candidate.terminal_settlement_ref,
                        "native_terminal": terminal_source["native_terminal"],
                        "producer": "native_generated_child",
                    }
                else:
                    from .broker.generated_finalizer import authenticate_finalizer_terminal

                    terminal_source = authenticate_finalizer_terminal(self.store, execution, child)
                    retained_final = self.store.verified_result(execution.action_id)
                    delivery = args.get("preserve_delivery_manifests", {})
                    _require(
                        type(terminal_source) is dict
                        and terminal_source.get("terminal_ref")
                        == args.get("terminal_settlement_ref")
                        and (
                            not delivery
                            or retained_final is not None
                            and dict(retained_final.delivery_manifests) == delivery
                        ),
                        "GENERATED_RETIRE_TERMINAL_SOURCE_CHANGED",
                    )
                    writer_release = {
                        "instance": scope["instance"],
                        "terminal_settlement_ref": terminal_source["terminal_ref"],
                        "terminal_source": terminal_source,
                        "producer": "native_generated_finalizer",
                    }
            else:
                permit = self.permit_unknown_disposal(plan, worker, execution.action_id)
                _require(
                    args.get("unresolved_action_id") == execution.action_id
                    and args.get("lifecycle_policy_sha256") == permit.lifecycle_policy_sha256
                    and args.get("permit_receipt_ref") == permit.permit_receipt_ref,
                    "GENERATED_DISPOSAL_PERMIT_CHANGED",
                )
            with HeldWindowsProcess(process, owner, terminate=True) as held:
                record = {
                    "contract": "generated_worker_disposition_v1",
                    "action_id": action.action_id,
                    "run_id": action.run_id,
                    "worker_id": worker.worker_id,
                    "kind": action.kind.value,
                    "arguments_sha256": digest(args),
                    "acquisition_receipt_sha256": digest(receipt),
                    "lifecycle_policy_sha256": digest(policy),
                    "instance": scope["instance"],
                    "process_identity": process,
                    "windows_owner": owner,
                    "runtime_database": str(bridge.database.path),
                    "writer_release": writer_release,
                    "execution_action_id": execution.action_id,
                    "child_job_id": child["job_id"],
                    "wmi_launch_receipt": launch,
                }
                record = self._broker_fence(action, scope, record)
                from .shared.generated_worker_fence import RUNTIME_CONTRACT

                fence = {
                    "contract": RUNTIME_CONTRACT,
                    "action_id": action.action_id,
                    "worker_id": worker.worker_id,
                    "instance": scope["instance"],
                    "broker_fence_sha256": digest(record),
                }
                fence["signature"] = sign_mapping(fence, bridge.secret)
                identity = InstanceIdentity.from_mapping(scope["instance"])
                with bridge.database.transaction() as db:
                    if action.kind is ActionKind.RETIRE:
                        _require(
                            db.execute(
                                "SELECT 1 FROM writers WHERE instance_key=?", (identity.key,)
                            ).fetchone()
                            is None
                            and db.execute(
                                'SELECT 1 FROM requests WHERE instance_key=? AND state NOT '
                                "IN ('responded','cancelled')",
                                (identity.key,),
                            ).fetchone()
                            is None,
                            "GENERATED_RETIRE_WRITER_NOT_RELEASED",
                        )
                    db.execute("""CREATE TABLE IF NOT EXISTS generated_runtime_fences(
                        physical_key TEXT PRIMARY KEY, action_id TEXT NOT NULL,
                        worker_id TEXT NOT NULL, instance_json BLOB NOT NULL,
                        record_json BLOB NOT NULL)""")
                    db.execute(
                        "INSERT INTO generated_runtime_fences VALUES(?,?,?,?,?)",
                        (
                            _physical(scope["instance"]),
                            action.action_id,
                            worker.worker_id,
                            canonical_bytes(scope["instance"]),
                            canonical_bytes(fence),
                        ),
                    )
                entering = self._signed(
                    {
                        **record,
                        "runtime_fence": fence,
                        "runtime_fence_sha256": digest(fence),
                        "held_process_identity": held.identity,
                    }
                )
                with closing(self.store.jobs.connect()) as db:
                    changed = db.execute(
                        "UPDATE generated_dispositions SET state='entering',record_json=? "
                        "WHERE action_id=? AND state='broker_fenced'",
                        (canonical_bytes(entering), action.action_id),
                    ).rowcount
                    _require(changed == 1, "GENERATED_DISPOSITION_OBSERVE_ONLY")
                # The durable entering row exists before the only TerminateProcess call.
                if held.terminate_and_wait(policy["wait_ms"]):
                    self._finish(
                        action,
                        entering,
                        {"source": "same_held_windows_process_handle", "exited": True},
                    )
        finally:
            runtime.close()
        return self.observe(action)

    def _finish(self, action, record, observation):
        value = self._signed(
            {
                "contract": "generated_worker_exit_v1",
                "action_id": action.action_id,
                "worker_id": record["worker_id"],
                "instance": record["instance"],
                "disposition_sha256": digest(record),
                "observation": observation,
            }
        )
        with closing(self.store.jobs.connect()) as db:
            db.execute(
                "UPDATE generated_dispositions SET state='exited',result_json=? WHERE "
                "action_id=? AND state='entering' AND result_json IS NULL",
                (canonical_bytes(value), action.action_id),
            )

    def observe(self, action):
        row = self._row(action)
        if row is None:
            return None
        record = loads(bytes(row["record_json"]))
        if row["state"] == "entering":
            try:
                with HeldWindowsProcess(
                    record["process_identity"], record["windows_owner"]
                ) as held:
                    if held.exited():
                        self._finish(
                            action,
                            record,
                            {"source": "observed_same_windows_process_object", "exited": True},
                        )
            except OSError as error:
                if getattr(error, "winerror", None) in {87, 1168}:
                    self._finish(
                        action,
                        record,
                        {"source": "windows_process_definitely_absent", "exited": True},
                    )
                else:
                    raise
            except EvidenceRejected as error:
                if str(error) == "GENERATED_PROCESS_CREATION_CHANGED":
                    self._finish(
                        action,
                        record,
                        {"source": "windows_pid_reused_after_recorded_creation", "exited": True},
                    )
                else:
                    raise
            row = self._row(action)
        return {
            "state": row["state"],
            "record": record,
            "exit_receipt": loads(bytes(row["result_json"]))
            if row["result_json"] is not None
            else None,
        }

    def authenticate(self, action, raw):
        observed = self.observe(action)
        _require(raw == observed, "GENERATED_DISPOSITION_OBSERVATION_CHANGED")
        if observed is None or observed["state"] != "exited":
            return None
        record, exit_receipt = observed["record"], observed["exit_receipt"]
        _require(
            verify_mapping(exit_receipt, self.store.secret)
            and exit_receipt.get("action_id") == action.action_id
            and exit_receipt.get("disposition_sha256") == digest(record)
            and exit_receipt.get("observation", {}).get("exited") is True,
            "GENERATED_PROCESS_EXIT_RECEIPT_CHANGED",
        )
        sources = self._authenticate_fences(action, record)
        fence_ref = "generated-runtime-fence:" + record["runtime_fence_sha256"]
        exit_ref = "generated-worker-exit:" + digest(exit_receipt)
        if action.kind is ActionKind.RETIRE:
            evidence = RetirementEvidence(
                record["worker_id"],
                record["writer_release"]["terminal_settlement_ref"],
                "generated-writer-release:" + digest(record["writer_release"]),
                exit_ref,
                fence_ref,
            )
        else:
            evidence = AbandonmentEvidence(
                record["worker_id"],
                loads(action.arguments_json)["unresolved_action_id"],
                fence_ref,
                "generated-broker-revocation:" + digest(record),
                exit_ref,
                "generated-artifact-exclusion:" + digest(record["artifact_exclusion"]),
            )
        self.store.seal_source_receipt(
            action,
            evidence,
            {
                "producer": "GeneratedWorkerDisposition",
                "disposition": record,
                "process_exit_receipt": exit_receipt,
                **sources,
            },
        )
        return evidence

    def _authenticate_fences(self, action, record):
        plan, args = self.store.load_approved_batch(action.run_id), loads(action.arguments_json)
        policy = self.policy(plan)
        acquired, worker, receipt = self._acquisition(
            action.run_id, args["worker_id"], args["worker_scope_sha256"]
        )
        scope, process, owner = self._scope(plan, worker, receipt, policy)
        _require(
            record.get("run_id") == action.run_id
            and record.get("kind") == action.kind.value
            and record.get("instance") == scope["instance"]
            and record.get("process_identity") == process
            and record.get("windows_owner") == owner
            and record.get("worker_id") == worker.worker_id
            and record.get("acquisition_receipt_sha256") == digest(receipt)
            and record.get("lifecycle_policy_sha256") == digest(policy)
            and action.kind.value in policy["allowed_actions"],
            "GENERATED_DISPOSITION_SCOPE_CHANGED",
        )
        with closing(self.store.jobs.connect()) as db:
            broker = db.execute(
                'SELECT record_json FROM generated_worker_fences WHERE physical_key=? AND '
                'action_id=?',
                (_physical(scope["instance"]), action.action_id),
            ).fetchone()
            exclusion = db.execute(
                'SELECT record_json FROM generated_artifact_exclusions WHERE run_id=? AND '
                'worker_id=?',
                (action.run_id, worker.worker_id),
            ).fetchone()
            permit = db.execute(
                "SELECT record_json FROM generated_disposal_permits WHERE unresolved_action_id=?",
                (args.get("unresolved_action_id"),),
            ).fetchone()
        _require(broker is not None, "GENERATED_BROKER_FENCE_RECEIPT_REQUIRED")
        broker = loads(bytes(broker[0]))
        fence = record.get("runtime_fence")
        _require(
            verify_mapping(broker, self.store.secret)
            and type(fence) is dict
            and fence.get("broker_fence_sha256") == digest(broker)
            and digest(fence) == record.get("runtime_fence_sha256"),
            "GENERATED_BROKER_FENCE_RECEIPT_CHANGED",
        )
        expected_broker = {
            key: value
            for key, value in record.items()
            if key
            not in {"runtime_fence", "runtime_fence_sha256", "held_process_identity", "signature"}
        }
        _require(self._signed(expected_broker) == broker, "GENERATED_BROKER_FENCE_RECEIPT_CHANGED")
        runtime, _, _, _, _ = self._runtime(receipt["source"])
        try:
            bridge = runtime.bridge
            _require(
                str(bridge.database.path) == record.get("runtime_database")
                and verify_mapping(fence, bridge.secret)
                and fence.get("action_id") == action.action_id
                and fence.get("instance") == scope["instance"],
                "GENERATED_RUNTIME_FENCE_RECEIPT_CHANGED",
            )
            with bridge.database.connection() as db:
                retained = db.execute(
                    'SELECT record_json FROM generated_runtime_fences WHERE physical_key=? '
                    'AND action_id=?',
                    (_physical(scope["instance"]), action.action_id),
                ).fetchone()
                if action.kind is ActionKind.RETIRE:
                    _require(
                        db.execute(
                            "SELECT 1 FROM writers WHERE instance_key=?",
                            (InstanceIdentity.from_mapping(scope["instance"]).key,),
                        ).fetchone()
                        is None,
                        "GENERATED_RETIRE_WRITER_NOT_RELEASED",
                    )
            _require(
                retained is not None and bytes(retained[0]) == canonical_bytes(fence),
                "GENERATED_RUNTIME_FENCE_RECEIPT_CHANGED",
            )
            if action.kind is ActionKind.RETIRE:
                execution = self.store.action(record["execution_action_id"])
                if execution.kind is ActionKind.GENERATE:
                    from .native_generated_candidates import _native_terminal

                    terminal = _native_terminal(
                        bridge,
                        record["child_job_id"],
                        scope["instance"],
                        execution.native_reservation,
                    )
                    _require(
                        record["writer_release"]["native_terminal"] == terminal
                        and record["writer_release"]["terminal_settlement_ref"]
                        == args["terminal_settlement_ref"]
                        == "native-parent:" + record["child_job_id"] + ":" + digest(terminal),
                        "GENERATED_RETIRE_TERMINAL_SOURCE_CHANGED",
                    )
                else:
                    from .broker.generated_finalizer import authenticate_finalizer_terminal

                    terminal = authenticate_finalizer_terminal(
                        self.store, execution, self.store.child_job(execution.action_id)
                    )
                    _require(
                        record["writer_release"]["terminal_source"] == terminal
                        and terminal["terminal_ref"] == args["terminal_settlement_ref"],
                        "GENERATED_RETIRE_TERMINAL_SOURCE_CHANGED",
                    )
        finally:
            runtime.close()
        if action.kind is ActionKind.ABANDON:
            _require(
                exclusion is not None
                and loads(bytes(exclusion[0])) == record.get("artifact_exclusion")
                and verify_mapping(record["artifact_exclusion"], self.store.secret)
                and permit is not None,
                "GENERATED_ARTIFACT_EXCLUSION_SOURCE_CHANGED",
            )
            permit = loads(bytes(permit[0]))
            _require(
                verify_mapping(permit, self.store.secret)
                and permit["worker_id"] == worker.worker_id
                and args["permit_receipt_ref"] == "generated-disposal-permit:" + digest(permit)
                and permit["unresolved_action_id"] == args["unresolved_action_id"],
                "GENERATED_DISPOSAL_PERMIT_CHANGED",
            )
        return {
            "broker_fence_receipt": broker,
            "runtime_fence_receipt": fence,
            "native_terminal_source": terminal if action.kind is ActionKind.RETIRE else permit,
        }
