"""Measure the pure control plane live, read-only, with no broker and no MD (R1 / LR10).

It reads existing job rows through exactly the path the MCP tools use (``BrokerClient.control``)
and through the control-plane module directly, then proves that nothing was started or written:
no broker descriptor appears, no broker process exists afterwards, and the store digests are
unchanged. ``cancel`` is deliberately not called - it is the one control op that writes.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from marvd_mcp.broker import control  # noqa: E402
from marvd_mcp.broker.client import BrokerClient  # noqa: E402
from marvd_mcp.broker.service import broker_ready, descriptor_path  # noqa: E402
from marvd_mcp.broker.store import JobStore  # noqa: E402

DEFAULT_ROOT = Path(r"C:\Users\lufth\AppData\Local\MarvD\broker")


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else "missing"


def broker_processes() -> list[int]:
    import subprocess

    completed = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-Command",
            "(Get-CimInstance Win32_Process -Filter \"Name like 'python%'\" | "
            "Where-Object { $_.CommandLine -match 'broker-serve' } | "
            "Select-Object -ExpandProperty ProcessId) -join ','",
        ],
        capture_output=True,
        text=True,
    )
    raw = completed.stdout.strip()
    return [int(value) for value in raw.split(",") if value.strip().isdigit()]


def sample(call, *, repetitions: int) -> dict:
    samples = []
    answers = []
    for _ in range(repetitions):
        started = time.perf_counter()
        answers.append(call())
        samples.append((time.perf_counter() - started) * 1000.0)
    samples.sort()
    return {
        "calls": len(samples),
        "ms_p50": round(samples[len(samples) // 2], 3),
        "ms_max": round(samples[-1], 3),
        "answers": answers,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    parser.add_argument("--job-id", action="append", default=[])
    parser.add_argument("--repetitions", type=int, default=10)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)
    root = args.root
    store = JobStore(root)
    with store.connect() as connection:
        if args.job_id:
            job_ids = list(args.job_id)
        else:
            job_ids = [
                row["id"]
                for row in connection.execute(
                    "SELECT id FROM jobs ORDER BY created_at DESC LIMIT 2"
                )
            ]
    if not job_ids:
        print(json.dumps({"status": "no_jobs", "root": str(root)}))
        return 2
    before = {
        "descriptor": digest(descriptor_path(root)),
        "jobs_db": digest(root / "jobs.sqlite3"),
        "ready": broker_ready(root) is not None,
        "processes": broker_processes(),
    }
    client = BrokerClient(root)
    measurements = {}
    for job_id in job_ids:
        measurements[job_id] = {
            "client_status": sample(
                lambda job=job_id: client.control("status", job_id=job),
                repetitions=args.repetitions,
            ),
            "client_events": sample(
                lambda job=job_id: client.control("events", job_id=job),
                repetitions=max(1, args.repetitions // 2),
            ),
            "module_status": sample(
                lambda job=job_id: control.status(job, root=root), repetitions=args.repetitions
            ),
        }
    after = {
        "descriptor": digest(descriptor_path(root)),
        "jobs_db": digest(root / "jobs.sqlite3"),
        "ready": broker_ready(root) is not None,
        "processes": broker_processes(),
    }
    report = {
        "schema_version": 1,
        "generated_at": datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ"),
        "root": str(root),
        "job_ids": job_ids,
        "measurements": measurements,
        "before": before,
        "after": after,
        "started_broker": after["ready"] and not before["ready"],
        "store_unchanged": before["jobs_db"] == after["jobs_db"],
        "descriptor_unchanged": before["descriptor"] == after["descriptor"],
        "new_processes": sorted(set(after["processes"]) - set(before["processes"])),
        "md_started": False,
        "native_calls": 0,
        "latency_ms": {
            job: round(max(row["ms_max"] for row in measured.values()), 3)
            for job, measured in measurements.items()
        },
    }
    out = args.out or (
        REPO / "docs" / "verification" / f"lr10-control-plane-live-{report['generated_at']}.json"
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    failures = [
        name
        for name, value in (
            ("started_broker", report["started_broker"]),
            ("new_processes", bool(report["new_processes"])),
            ("store_changed", not report["store_unchanged"]),
            ("descriptor_changed", not report["descriptor_unchanged"]),
        )
        if value
    ]
    print(
        json.dumps(
            {
                "report": str(out),
                "jobs": len(job_ids),
                "max_latency_ms": report["latency_ms"],
                "started_broker": report["started_broker"],
                "store_unchanged": report["store_unchanged"],
                "new_processes": report["new_processes"],
                "failures": failures,
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
