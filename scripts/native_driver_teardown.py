"""Fail-closed teardown observations; never infer ownership from a PID alone."""
from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path


def require_process_match(launch, observed):
    if (launch.get("status") != "owned" or observed.get("pid") != launch.get("pid")
            or observed.get("process_created_at") != launch.get("creation_time")
            or observed.get("executable_identity") != launch.get("md_exe_sha256")):
        raise ValueError("MD_PROCESS_IDENTITY_MISMATCH")


def settled_scope(identity, state_database, job_database):
    """Inspect the v3/v4 union for every recorded session of the same OS process.

    Open existing databases read-only. Missing schema/identity is unknown, never an empty
    inventory. The caller holds the physical instance guard throughout inspection and close.
    """
    keys = {identity.key}
    physical = identity.to_dict()

    def include(key, raw):
        if key in keys:
            return
        value = json.loads(raw)
        instance = value.get("instance", value)
        if not all(name in instance for name in ("pid", "process_created_at", "executable_identity")):
            raise ValueError("TEARDOWN_SCOPE_IDENTITY_UNKNOWN")
        if all(instance[name] == physical[name] for name in ("pid", "process_created_at", "executable_identity")):
            keys.add(key)

    with sqlite3.connect(Path(state_database).resolve().as_uri() + "?mode=ro", uri=True) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        for row in db.execute("SELECT instance_key, identity FROM writers"):
            include(row["instance_key"], row["identity"])
        requests = db.execute("SELECT id, instance_key, payload, state FROM requests").fetchall()
        commands = db.execute("SELECT c.request_id, c.instance_process_key, c.raw_bytes, c.state, "
            "c.command_sha256, r.command_sha256 AS receipt_command_sha256, r.conflicting, "
            "r.api_outcome, r.effect_state FROM commands_v4 c LEFT JOIN receipts_v4 r "
            "ON r.request_id=c.request_id").fetchall()
        for row in requests:
            include(row["instance_key"], row["payload"])
        for row in commands:
            include(row["instance_process_key"], row["raw_bytes"])
        unsettled = [{"wire": "v3", "request_id": row["id"], "state": row["state"]}
                     for row in requests if row["instance_key"] in keys
                     and row["state"] not in {"responded", "cancelled"}]
        unsettled.extend({"wire": "v4", "request_id": row["request_id"], "state": row["state"]}
                         for row in commands if row["instance_process_key"] in keys and (
                             row["state"] != "receipted" or row["conflicting"] != 0
                             or row["receipt_command_sha256"] != row["command_sha256"]
                             or row["api_outcome"] == "unknown" or row["effect_state"] == "unknown"))
    with sqlite3.connect(Path(job_database).resolve().as_uri() + "?mode=ro", uri=True) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        owners = [dict(row) for row in db.execute("SELECT * FROM ownership") if row["instance_key"] in keys]
    if unsettled:
        raise ValueError("NATIVE_UNSETTLED:" + json.dumps(unsettled, sort_keys=True))
    if not owners:
        raise ValueError("NATIVE_OWNERSHIP_UNKNOWN")
    if any(row["native_state"] != "idle" or row["document_trust"] != "trusted" for row in owners):
        raise ValueError("NATIVE_OWNERSHIP_EXECUTING_OR_UNKNOWN")
    return {"instance_keys": sorted(keys), "unsettled": [], "ownership": owners}


def shutdown_run_broker(root, owner_ids):
    """Use the existing client shutdown path, pinned to this run's recorded owner.

    Override discovery only to forbid autostart or transparently retrying a new owner.
    No PID termination or alternate transport is used.
    """
    from marvd_mcp.broker.client import BrokerClient
    from marvd_mcp.broker.service import pid_alive

    class BoundClient(BrokerClient):
        expected = None

        def live(self, *, wait_seconds=0.0):
            descriptor = super().live(wait_seconds=wait_seconds)
            if descriptor is None and self.expected is not None:
                recorded = self.descriptor()
                if recorded is not None and any(recorded.get(key) != self.expected.get(key)
                        for key in ("instance_id", "pid", "epoch", "root", "nonce")):
                    raise ValueError("BROKER_OWNER_CHANGED")
            if descriptor is not None and self.expected is not None:
                if any(descriptor.get(key) != self.expected.get(key)
                       for key in ("instance_id", "pid", "epoch", "root", "nonce")):
                    raise ValueError("BROKER_OWNER_CHANGED")
            return descriptor

        def ensure(self, **kwargs):
            descriptor = self.live()
            if descriptor is None:
                raise ValueError("BROKER_OWNER_DISAPPEARED")
            return descriptor

    client = BoundClient(root)
    descriptor = client.live()
    if descriptor is None:
        recorded = client.descriptor()
        if recorded and pid_alive(int(recorded.get("pid") or 0)):
            raise ValueError("BROKER_LIVENESS_UNKNOWN")
        return {"status": "not_running", "stopped": True}
    if Path(descriptor.get("root", "")).resolve() != Path(root).resolve():
        raise ValueError("BROKER_ROOT_MISMATCH")
    if not any(all(owner.get(key) == descriptor.get(key) and owner.get(key) is not None
                   for key in ("instance_id", "pid", "epoch")) for owner in owner_ids):
        raise ValueError("BROKER_NOT_OWNED_BY_RUN")
    client.expected = descriptor
    result = client.shutdown(timeout=5.0)
    if result.get("stopped") is not True:
        raise ValueError("BROKER_NOT_STOPPED")
    return result


def teardown(launch, install, owner_ids, *, close_md, close_window):
    import psutil
    from marvd_mcp.shared.bootstrap import bootstrap_receipt_path, observe_process_identity
    from marvd_mcp.shared.protocol import InstanceIdentity
    from marvd_mcp.shared.fence import InstanceGuard

    pid = launch["pid"]
    md = {"pid": pid, "closed": False, "left_running": True, "window_close_posted": False}
    broker = {"status": "preserved"}
    guard = None
    try:
        observed = observe_process_identity(pid)
        require_process_match(launch, observed)
        receipt = bootstrap_receipt_path(install["sidecar_path"], pid)
        identity = InstanceIdentity.from_mapping(json.loads(receipt.read_bytes())["instance"])
        require_process_match(launch, {"pid": identity.pid, "process_created_at": identity.process_created_at,
                                      "executable_identity": identity.executable_identity})
        guard = InstanceGuard.for_instance(identity.to_dict(), timeout_ms=0)
        if not guard.acquire().acquired:
            raise ValueError("NATIVE_GUARD_BUSY")
        state = Path(install["state_root"]) / "state-v3.sqlite3"
        jobs = Path(install["authority_root"]) / "jobs.sqlite3"
        md["scope"] = settled_scope(identity, state, jobs)
        broker = shutdown_run_broker(Path(install["authority_root"]), owner_ids)
        # Shutdown and OS observation may race queued work or a PID replacement: re-observe both.
        md["scope"] = settled_scope(identity, state, jobs)
        require_process_match(launch, observe_process_identity(pid))
        if close_md:
            process = psutil.Process(pid)
            # The callback rechecks exact identity immediately before each WM_CLOSE.
            posted = close_window(launch)
            md.update(window_close_posted=posted is not None, wm_close_hwnd=posted)
            if posted is None:
                raise ValueError("OWNED_MD_WINDOW_NOT_FOUND")
            deadline = time.monotonic() + 15.0
            while time.monotonic() < deadline:
                try:
                    process.wait(timeout=0.5)
                    md.update(closed=True, left_running=False)
                    break
                except psutil.TimeoutExpired:
                    continue
            if not md["closed"]:
                md["residual_reason"] = "OWNED_MD_DID_NOT_EXIT"
        else:
            md["residual_reason"] = "CLOSE_MD_NOT_REQUESTED"
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error, psutil.Error) as error:
        md["residual_reason"] = str(error)
        md["error_type"] = type(error).__name__
    finally:
        if guard is not None and guard.held:
            guard.release()
    return {"status": "torn_down" if md["closed"] or not close_md and broker.get("stopped") else "residual",
            "broker": broker, "md": md, "user_instances_touched": 0, "installed_state_kept": True}
