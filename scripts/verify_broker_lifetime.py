"""Qualify the resident broker against LR01/LR10/LR19 on this Windows host, without MD.

The harness is deliberately independent of the user's real broker root: it uses an isolated
state root under ``artifacts/broker-qualification/<utc>`` and shuts the broker down at the end.
It never starts, stops or talks to Marvelous Designer, and it writes the whole observation to a
report file so the claim can be re-checked later.

Ceilings kept explicit in the report: cross-user / cross-session peer refusal needs a second
logon session, so it stays ``host_required`` here even though the rule is unit-tested.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from marvd_mcp.broker import named_pipe  # noqa: E402
from marvd_mcp.broker.client import BrokerClient, launch_broker  # noqa: E402
from marvd_mcp.broker.service import read_descriptor  # noqa: E402

CHILD_SCRIPT = """
import json, sys, time
sys.path.insert(0, {src!r})
from marvd_mcp.broker.client import BrokerClient
client = BrokerClient({root!r})
job = client.submit("broker.selftest", {{"sleep_seconds": {sleep}}})
print(json.dumps(job), flush=True)
time.sleep(120)
"""


def utc_stamp() -> str:
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")


def process_in_job(pid: int) -> bool:
    """True when the process belongs to any job object (the classic kill-on-close hazard)."""
    import win32api
    import win32con
    import win32job

    try:
        handle = win32api.OpenProcess(win32con.PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    except Exception:  # noqa: BLE001
        return False
    try:
        return bool(win32job.IsProcessInJob(handle, None))
    finally:
        win32api.CloseHandle(handle)


def wait_for(client: BrokerClient, job_id: str, states: set[str], *, timeout: float = 30.0) -> dict:
    deadline = time.monotonic() + timeout
    while True:
        status = client.status(job_id)
        if status.get("state") in states:
            return status
        if time.monotonic() >= deadline:
            raise TimeoutError(f"{job_id} stuck in {status.get('state')}")
        time.sleep(0.05)


def start_child(root: Path, sleep_seconds: float) -> tuple[subprocess.Popen, dict]:
    script = CHILD_SCRIPT.format(src=str(REPO / "src"), root=str(root), sleep=sleep_seconds)
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO / "src")
    child = subprocess.Popen([sys.executable, "-c", script], stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True, env=env)
    line = child.stdout.readline()
    if not line.strip():
        raise RuntimeError(f"child submitted nothing: {child.stderr.read()[:400]}")
    return child, json.loads(line)


def lr01(client: BrokerClient, root: Path, descriptor: dict) -> dict:
    child, submitted = start_child(root, 6.0)
    job_id = submitted["job_id"]
    running = wait_for(client, job_id, {"running"}, timeout=15.0)
    child.kill()
    child.wait(timeout=10)
    after_kill = wait_for(client, job_id, {"completed", "failed", "cancelled"}, timeout=30.0)
    events = client.events(job_id)["events"]
    return {
        "case": "LR01",
        "level": "windows_host_local_scope",
        "client_pid": child.pid,
        "client_in_job_object": process_in_job(child.pid),
        "child_killed_while_running": running["state"] == "running",
        "job_id": job_id,
        "state_after_client_death": after_kill["state"],
        "executed_once": [row["kind"] for row in events].count("started") == 1,
        "broker_pid_alive_after_client_death": read_descriptor(root) is not None,
        "executed_by_broker_pid": (after_kill.get("result") or {}).get("broker_pid"),
        "broker_pid": descriptor["pid"],
        "broker_in_job_object": process_in_job(descriptor["pid"]),
        "same_process": (after_kill.get("result") or {}).get("broker_pid") == descriptor["pid"],
        "md_started": False,
    }


def lr10(client: BrokerClient, job_id: str) -> dict:
    samples = []
    for _ in range(20):
        started = time.perf_counter()
        answer = client.status(job_id)
        samples.append((time.perf_counter() - started) * 1000.0)
        if answer.get("state") is None:
            raise AssertionError(f"status did not answer: {answer}")
    samples.sort()
    return {"case": "LR10", "level": "offline_integration", "calls": len(samples),
            "status_ms_p50": round(samples[len(samples) // 2], 3),
            "status_ms_max": round(samples[-1], 3),
            "md_started": False, "native_calls": 0,
            "note": "control answered by the broker pipe; no MD, bootstrap or writer claim"}


def lr19(client: BrokerClient, root: Path, descriptor: dict) -> dict:
    oversized = named_pipe.call(descriptor["pipe"], {"op": "ping",
                                                     "blob": "x" * (named_pipe.MAX_FRAME_BYTES + 1)})
    probe_id = client.submit("broker.selftest", {"sleep_seconds": 0})["job_id"]
    stale = named_pipe.call(descriptor["pipe"], {"op": "status", "nonce": "stale",
                                                "args": {"job_id": probe_id}})
    reused_id = str(uuid.uuid4())
    first = client.submit("broker.selftest", {"sleep_seconds": 0}, job_id=reused_id)
    second = client.submit("broker.selftest", {"sleep_seconds": 0}, job_id=reused_id)
    import win32pipe

    return {"case": "LR19", "level": "offline_integration_and_windows",
            "remote_clients_refused_by_flag": bool(named_pipe.pipe_mode()
                                                   & win32pipe.PIPE_REJECT_REMOTE_CLIENTS),
            "oversized_frame": oversized.get("reason_code"),
            "stale_instance_nonce": stale.get("reason_code"),
            "reused_request_identity": {"first": first["state"],
                                        "second": second.get("reason_code")},
            "other_user_or_session_peer": "host_required: needs a second logon session",
            "md_started": False}


def main() -> int:
    stamp = utc_stamp()
    out_dir = REPO / "artifacts" / "broker-qualification" / stamp
    root = out_dir / "state"
    out_dir.mkdir(parents=True, exist_ok=True)
    report: dict = {"schema_version": 1, "generated_at": stamp, "root": str(root),
                    "host": {"python": sys.version.split()[0], "cwd": str(REPO)}}
    client = BrokerClient(root)
    if client.live() is not None:
        client.shutdown()
    launched = launch_broker(root)
    descriptor = client.ensure(timeout=30.0)
    report["broker"] = {key: descriptor[key] for key in ("pid", "instance_id", "epoch", "pipe",
                                                         "session_id", "schema_version")}
    report["launch"] = launched
    try:
        report["lr01"] = lr01(client, root, descriptor)
        report["lr10"] = lr10(client, report["lr01"]["job_id"])
        report["lr19"] = lr19(client, root, descriptor)
    finally:
        report["shutdown"] = client.shutdown()
        report["descriptor_removed"] = read_descriptor(root) is None
    path = out_dir / "report.json"
    path.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps({"report": str(path), "lr01": report["lr01"]["state_after_client_death"],
                      "lr01_same_process": report["lr01"]["same_process"],
                      "lr10_status_ms_max": report["lr10"]["status_ms_max"],
                      "lr19": report["lr19"]}, indent=2, sort_keys=True))
    failures = []
    if report["lr01"]["state_after_client_death"] != "completed" \
            or not report["lr01"]["same_process"] or not report["lr01"]["executed_once"]:
        failures.append("LR01")
    if report["lr19"]["oversized_frame"] != "frame_too_large" \
            or report["lr19"]["stale_instance_nonce"] != "instance_nonce_invalid" \
            or report["lr19"]["reused_request_identity"]["second"] != "request_identity_reused":
        failures.append("LR19")
    if not report["descriptor_removed"]:
        failures.append("shutdown")
    print("FAILURES:" + (",".join(failures) if failures else "none"))
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
