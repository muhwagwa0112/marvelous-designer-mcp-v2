"""Qualify the broker-crash invariant live, in an isolated state root (R1/R5/R7).

A job that a dead leader left running must be settled as ``unknown`` with a ``leader_lost`` event by
the next leader - and must never be replayed. This starts real broker processes on a private root
under ``artifacts/broker-qualification/<utc>/crash``, hard-kills the first one mid-job, starts a
second, and records the whole observation. Nothing here touches Marvelous Designer.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from marvd_mcp.broker.client import BrokerClient  # noqa: E402
from marvd_mcp.broker.service import pid_alive, read_descriptor  # noqa: E402


def wait_for_state(client: BrokerClient, job_id: str, states: set[str], *, timeout: float) -> dict:
    deadline = time.monotonic() + timeout
    while True:
        status = client.status(job_id)
        if status["state"] in states:
            return status
        if time.monotonic() >= deadline:
            raise TimeoutError(f"job stuck in {status['state']}: wanted {sorted(states)}")
        time.sleep(0.2)


def kill(pid: int) -> bool:
    import win32api
    import win32con
    import win32process

    try:
        handle = win32api.OpenProcess(win32con.PROCESS_TERMINATE, False, pid)
    except Exception:  # noqa: BLE001 - already gone is fine
        return False
    try:
        win32process.TerminateProcess(handle, 1)
    finally:
        win32api.CloseHandle(handle)
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stamp", default=datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ"))
    parser.add_argument("--sleep-seconds", type=float, default=8.0)
    args = parser.parse_args(argv)
    out_dir = REPO / "artifacts" / "broker-qualification" / args.stamp / "crash"
    root = out_dir / "state"
    out_dir.mkdir(parents=True, exist_ok=True)
    report: dict = {
        "schema_version": 1,
        "generated_at": args.stamp,
        "root": str(root),
        "md_started": False,
    }

    first = BrokerClient(root)
    first.ensure(timeout=30.0)
    descriptor = read_descriptor(root)
    report["first_broker"] = {
        "pid": descriptor["pid"],
        "epoch": descriptor["epoch"],
        "instance_id": descriptor["instance_id"],
    }
    submitted = first.submit("broker.selftest", {"sleep_seconds": args.sleep_seconds})
    job_id = submitted["job_id"]
    running = wait_for_state(first, job_id, {"running"}, timeout=20.0)
    report["job_id"] = job_id
    report["running_state"] = running["state"]

    killed = kill(int(descriptor["pid"]))
    deadline = time.monotonic() + 10.0
    while pid_alive(int(descriptor["pid"])) and time.monotonic() < deadline:
        time.sleep(0.2)
    report["kill_requested"] = killed
    report["first_broker_alive_after_kill"] = pid_alive(int(descriptor["pid"]))

    second = BrokerClient(root)
    second.ensure(timeout=30.0)
    second_descriptor = read_descriptor(root)
    report["second_broker"] = {
        "pid": second_descriptor["pid"],
        "epoch": second_descriptor["epoch"],
        "instance_id": second_descriptor["instance_id"],
    }
    settled = second.status(job_id)
    events = [row["kind"] for row in second.events(job_id)["events"]]
    report["state_after_restart"] = settled["state"]
    report["result_after_restart"] = settled["result"]
    report["events"] = events
    report["started_events"] = events.count("started")
    # It must not be re-run by the new leader.
    time.sleep(3.0)
    report["state_after_wait"] = second.status(job_id)["state"]
    report["log"] = (root / "broker.log").read_text(encoding="utf-8").splitlines()[-4:]
    report["shutdown"] = second.shutdown()
    report["descriptor_removed"] = read_descriptor(root) is None
    report["executed_once"] = report["started_events"] == 1
    report["replayed"] = report["state_after_wait"] != "unknown"

    path = out_dir / "report.json"
    path.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    print(
        json.dumps(
            {
                "report": str(path),
                "job": job_id,
                "state_after_restart": report["state_after_restart"],
                "started_events": report["started_events"],
                "replayed": report["replayed"],
                "first_epoch": report["first_broker"]["epoch"],
                "second_epoch": report["second_broker"]["epoch"],
            },
            indent=2,
            sort_keys=True,
        )
    )
    failures = []
    if report["state_after_restart"] != "unknown":
        failures.append("not_settled_unknown")
    if (report["result_after_restart"] or {}).get("error") != "LEADER_LOST":
        failures.append("missing_leader_lost")
    if not report["executed_once"] or report["replayed"]:
        failures.append("replayed")
    if not report["descriptor_removed"]:
        failures.append("shutdown")
    print("FAILURES:" + (",".join(failures) if failures else "none"))
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
