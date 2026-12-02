"""Dispose only the separately approved disposable preparation host.

The original document/output scope is retained without shrinking it. Therefore
the preparation deployment and worker deployment must use disjoint output roots.
The existing no-second-MD-instance launcher guard is unchanged.
"""

import time
from contextlib import closing
from pathlib import Path

from .atomic import atomic_write_json
from .generated_candidates import EvidenceRejected
from .lock import InterProcessLock
from .security import sign_mapping, verify_mapping
from .shared.codec import digest, loads


def _require(value, reason):
    if not value:
        raise EvidenceRejected(reason)


def _path(bridge, run_id):
    from .shared.protocol import strict_uuid

    strict_uuid(run_id)
    return Path(bridge.authority_root) / "generated-preparation" / (run_id + ".json")


def _signed(bridge, value):
    return {**value, "signature": sign_mapping(value, bridge.secret)}


def freeze_preparation_anchor(ordinary_engine, anchor_session, snapshot, worker_bridge, *, host_id):
    """Read authentic installed calibration ownership plus a real native snapshot.

    This DOES NOT grant process termination. The returned immutable description
    must be included in the batch's consumed exact destructive confirmation.
    Ordinary and protocol-3 sessions must target the same actual process.
    """
    from .calibration import _fresh_host_observation, _host, _runtime
    from .garment_execution_scope import _overlap, _root
    from .shared.calibration_scope import document_scope
    from .shared.codec import verify
    from .workorder.native_garment_policy import native_scope

    root, secret, _, store = _runtime(ordinary_engine)
    policy = _host(store, host_id)
    _require(
        verify(policy, secret) and policy["expires_at"] > time.time(),
        "GENERATED_PREPARATION_DISPOSABLE_POLICY_EXPIRED_OR_CHANGED",
    )
    marker_path, marker, process, observed = _fresh_host_observation(
        ordinary_engine, policy["launch_attempt_id"]
    )
    _require(
        policy["document_scope"] == document_scope(observed)
        and process == marker["record"]["process_identity"]
        and snapshot.source is anchor_session
        and snapshot.value["instance"] == anchor_session.instance.to_dict()
        and anchor_session.instance.pid == process["pid"],
        "GENERATED_PREPARATION_DISPOSABLE_DOCUMENT_CHANGED",
    )
    original = native_scope(anchor_session, snapshot.value)
    _require(
        Path(anchor_session.bridge.root).resolve() != Path(worker_bridge.root).resolve()
        and not any(
            _overlap(_root(a), _root(b))
            for a in original["output_roots"]
            for b in worker_bridge.output_roots
        ),
        "GENERATED_PREPARATION_AND_WORKER_ROOTS_MUST_BE_DISJOINT",
    )
    value = {
        "contract": "generated_preparation_anchor_v1",
        "host_id": host_id,
        "ordinary_runtime_root": str(root),
        "native_runtime_root": str(anchor_session.bridge.root),
        "native_deployment": str(anchor_session.bridge.deployment_path),
        "original_scope": original,
        "ordinary_instance": observed["instance"],
        "ordinary_document_scope": document_scope(observed),
        "host_policy_sha256": digest(policy),
        "host_policy_expires_at": policy["expires_at"],
        "process_identity": process,
        "windows_owner": {"sid": marker["sid"], "session_id": marker["session_id"]},
        "launch_marker_path": str(marker_path),
        "launch_record_sha256": digest(marker),
        "launch_attempt_id": marker["attempt_id"],
        "snapshot_sha256": digest(snapshot.value),
        "worker_runtime_root": str(worker_bridge.root),
        "worker_output_roots": list(map(str, worker_bridge.output_roots)),
    }
    return _signed(worker_bridge, value)


def require_anchor_manifest(bridge, manifest):
    from .garment_execution_scope import _overlap, _root

    value = manifest.get("preparation_anchor")
    policy = manifest.get("preparation_policy")
    _require(
        type(value) is dict
        and verify_mapping(value, bridge.secret)
        and value.get("contract") == "generated_preparation_anchor_v1"
        and value["worker_runtime_root"] == str(bridge.root)
        and value["worker_output_roots"] == list(map(str, bridge.output_roots))
        and manifest["original_scope"] == value["original_scope"],
        "GENERATED_PREPARATION_AUTHENTICATED_ANCHOR_REQUIRED",
    )
    _require(
        type(policy) is dict
        and policy.get("contract") == "generated_preparation_retire_v1"
        and policy.get("anchor_sha256") == digest(value)
        and policy.get("terminate_owned_disposable_anchor") is True
        and type(policy.get("wait_ms")) is int
        and 1 <= policy["wait_ms"] <= 10000,
        "GENERATED_PREPARATION_EXACT_RETIRE_APPROVAL_REQUIRED",
    )
    roots = list(manifest["worker_roots"].values())
    _require(
        roots
        and not any(
            _overlap(_root(a), _root(b))
            for a in roots
            for b in value["original_scope"]["output_roots"]
        ),
        "GENERATED_PREPARATION_PROTECTED_ROOT_OVERLAP",
    )
    return value, policy


def _observe_exit(record):
    from .generated_worker_lifecycle import HeldWindowsProcess
    from .shared.bootstrap import observe_process_identity

    expected = record["anchor"]["process_identity"]
    try:
        actual = observe_process_identity(expected["pid"])
    except ProcessLookupError:
        return {"kind": "process_absent", "expected": expected}
    except OSError as error:
        # Only Windows' actual invalid-PID error proves absence. Access denial,
        # timeouts and generic read failures remain unclassified.
        if getattr(error, "winerror", None) in {87, 1168}:
            return {"kind": "process_absent", "expected": expected}
        raise
    if actual["process_created_at"] != expected["process_created_at"]:
        return {"kind": "pid_reused", "expected": expected, "observed": actual}
    with HeldWindowsProcess(expected, record["anchor"]["windows_owner"]) as held:
        return {"kind": "held_process_exited", "expected": expected} if held.exited() else None


def retire_preparation_anchor(ordinary_engine, anchor_session, worker_bridge, store, run_id):
    """One actual termination; recovery only observes its original process exit."""
    from .authoring_activation import (
        _require_no_owner,
        _require_service_contract,
        authoring_admission,
    )
    from .calibration import _fresh_host_observation, _host, _runtime
    from .generated_worker_lifecycle import HeldWindowsProcess
    from .ipc import DispatcherClient
    from .shared.calibration_scope import document_scope
    from .shared.codec import verify
    from .workorder.native_garment_policy import native_scope

    manifest = store.approval_manifest(run_id)
    anchor, policy = require_anchor_manifest(worker_bridge, manifest)
    path = _path(worker_bridge, run_id)
    with InterProcessLock(
        "generated-preparation-" + run_id, directory=store.jobs.root / "locks", timeout=0
    ):
        if path.is_file():
            old = loads(path.read_bytes())
            _require(
                verify_mapping(old, worker_bridge.secret)
                and old["run_id"] == run_id
                and old["anchor"] == anchor,
                "GENERATED_PREPARATION_RECORD_CHANGED",
            )
            if old["state"] == "exited":
                return old
            observed = _observe_exit(old)
            if observed is None:
                raise EvidenceRejected("GENERATED_PREPARATION_TERMINATION_OBSERVE_ONLY")
            result = _signed(
                worker_bridge,
                {key: value for key, value in old.items() if key != "signature"}
                | {"state": "exited", "exit_observation": observed},
            )
            atomic_write_json(path, result)
            return result
        # Original exit observation remains available after expiry. Only a NEW
        # termination attempt needs still-live exact approval.
        store._validate_record(store._record(run_id), require_live=True)
        root, secret, _, ordinary_store = _runtime(ordinary_engine)
        _require(
            str(root) == anchor["ordinary_runtime_root"]
            and str(anchor_session.bridge.root) == anchor["native_runtime_root"],
            "GENERATED_PREPARATION_RUNTIME_CHANGED",
        )
        _require_service_contract(ordinary_store)
        observer = DispatcherClient.observer(root, pid=anchor["process_identity"]["pid"])
        with (
            authoring_admission(ordinary_store, anchor['ordinary_instance']),
            InterProcessLock(
                'authoring-' + digest(anchor['ordinary_instance']),
                directory=ordinary_store.root / 'locks',
                timeout=0,
            ),
        ):
            _require_no_owner(ordinary_store, anchor["ordinary_instance"])
            _require(not observer.pending(), "GENERATED_PREPARATION_ORDINARY_PENDING")
            # A real native writer claim refuses existing owner/unknown work.
            with anchor_session.writer():
                current_policy = _host(ordinary_store, anchor["host_id"])
                _require(
                    verify(current_policy, secret)
                    and digest(current_policy) == anchor["host_policy_sha256"]
                    and current_policy["expires_at"] > time.time(),
                    "GENERATED_PREPARATION_POLICY_EXPIRED_OR_CHANGED",
                )
                _, marker, process, current = _fresh_host_observation(
                    ordinary_engine, anchor["launch_attempt_id"]
                )
                _require(
                    digest(marker) == anchor["launch_record_sha256"]
                    and process == anchor["process_identity"]
                    and document_scope(current) == anchor["ordinary_document_scope"],
                    "GENERATED_PREPARATION_CURRENT_DOCUMENT_CHANGED",
                )
                snapshot = anchor_session.inspect()
                _require(
                    native_scope(anchor_session, snapshot.value) == anchor["original_scope"],
                    "GENERATED_PREPARATION_NATIVE_SCOPE_CHANGED",
                )
                # Refuse queued/running/unknown work; do not cancel or rewrite it.
                with closing(ordinary_store.connect()) as db:
                    for row in db.execute(
                        'SELECT request_json FROM jobs WHERE state IN '
                        "('queued','running','unknown')"
                    ):
                        request = loads(row["request_json"])
                        _require(
                            request.get("pid") != process["pid"],
                            "GENERATED_PREPARATION_BROKER_WORK_UNSETTLED",
                        )
                record = _signed(
                    worker_bridge,
                    {
                        "contract": "generated_preparation_disposition_v1",
                        "run_id": run_id,
                        "state": "termination_entering",
                        "anchor": anchor,
                        "approval_sha256": digest(store.approval_receipt(run_id)),
                    },
                )
                path.parent.mkdir(parents=True, exist_ok=True)
                atomic_write_json(path, record)  # Before the sole external effect.
                with HeldWindowsProcess(process, anchor["windows_owner"], terminate=True) as held:
                    exited = held.terminate_and_wait(policy["wait_ms"])
                _require(exited, "GENERATED_PREPARATION_TERMINATION_OBSERVE_ONLY")
                result = _signed(
                    worker_bridge,
                    {key: value for key, value in record.items() if key != "signature"}
                    | {
                        "state": "exited",
                        "exit_observation": {
                            "kind": "held_process_exited",
                            "expected": process,
                        },
                    },
                )
                atomic_write_json(path, result)
                return result


def require_preparation_retired(bridge, store, run_id):
    anchor, _ = require_anchor_manifest(bridge, store.approval_manifest(run_id))
    path = _path(bridge, run_id)
    _require(path.is_file(), "GENERATED_PREPARATION_RETIREMENT_REQUIRED")
    value = loads(path.read_bytes())
    _require(
        verify_mapping(value, bridge.secret)
        and value["state"] == "exited"
        and value["run_id"] == run_id
        and value["anchor"] == anchor
        and value["approval_sha256"] == digest(store.approval_receipt(run_id))
        and value.get("exit_observation"),
        "GENERATED_PREPARATION_EXIT_UNCONFIRMED",
    )
    return value
