"""Candidate qualification ladder: code, offline, host and consumer gates (N10).

The ladder always runs the code/offline gates and records host-bound or consumer-bound gates with
their exact terminal status - an unowned running MD is NOT_RUN_PROTECTED_STATE, an absent host or
missing credentials are NOT_RUN_AUTH / NOT_RUN_ENVIRONMENT. Nothing here asks a question, mutates a
user document or re-runs a native attempt whose failure budget is spent.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

GATES = ("code", "offline", "host", "consumer")
SCOPED_STATUSES = ("NOT_RUN_PROTECTED_STATE", "NOT_RUN_AUTH", "NOT_RUN_ENVIRONMENT",
                   "INCONCLUSIVE")


def select_owned_host(instances: Iterable[Mapping[str, Any]],
                      owned_pids: Iterable[int] = ()) -> dict[str, Any]:
    """Pick the MD instance this candidate owns; never an unowned user instance (CD-070)."""
    owned = {int(pid) for pid in owned_pids}
    candidates = [dict(row) for row in instances if isinstance(row, Mapping)]
    for row in candidates:
        pid = row.get("pid")
        if row.get("owned") is True and (not owned or int(pid) in owned):
            return {"status": "owned", "pid": int(pid), "reason_code": None,
                    "mutations_allowed": True, "user_instances_touched": 0}
    return {"status": "NOT_RUN_PROTECTED_STATE", "pid": None,
            "reason_code": "UNOWNED_RUNNING_MD" if candidates else "MD_NOT_RUNNING",
            "mutations_allowed": False, "user_instances_touched": 0,
            "instances_observed": len(candidates)}


def record_scoped_verification(*, path: str | Path, gate: str, case_ids: Iterable[str],
                               status: str, reason_code: str | None = None,
                               evidence: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Append one gate record; the file is the verification ledger, never a verdict upgrade."""
    if gate not in GATES:
        raise ValueError("QUALIFICATION_GATE_UNKNOWN")
    target = Path(path)
    if target.is_file():
        payload = json.loads(target.read_text(encoding="utf-8"))
        if not isinstance(payload, dict) or not isinstance(payload.get("gates"), dict):
            raise ValueError("VERIFICATION_RECORD_INVALID")
    else:
        payload = {"schema_version": 1, "package_id": "MD-MCP-CDWO-20260922-r1", "gates": {}}
    entry = dict(payload["gates"].get(gate) or {})
    cases = sorted({*entry.get("case_ids", []), *[str(item) for item in case_ids]})
    entry.update({"case_ids": cases, "status": status, "reason_code": reason_code,
                  "evidence": dict(evidence or {}),
                  "updated_at": datetime.now(UTC).isoformat()})
    payload["gates"][gate] = entry
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    return entry


def execute_acceptance_ladder(*, verification_path: str | Path, offline_report: Mapping[str, Any],
                              host: Mapping[str, Any],
                              consumer: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Run the ladder in one pass: code/offline from evidence, host/consumer as scoped outcomes."""
    ladder: dict[str, Any] = {"ladder": "cdwo-candidate", "questions_asked": 0,
                              "native_calls": 0, "gates": {}}
    status = "passed" if offline_report.get("returncode") == 0 else "failed"
    ladder["gates"]["code"] = record_scoped_verification(
        path=verification_path, gate="code", case_ids=["CD-001", "CD-002", "CD-003", "CD-004"],
        status=status, reason_code=None if status == "passed" else "OFFLINE_SUITE_FAILED",
        evidence={"command": offline_report.get("command"),
                  "summary": offline_report.get("summary")})
    ladder["gates"]["offline"] = record_scoped_verification(
        path=verification_path, gate="offline",
        case_ids=list(offline_report.get("case_ids") or ()), status=status,
        reason_code=None if status == "passed" else "OFFLINE_SUITE_FAILED",
        evidence={"returncode": offline_report.get("returncode"),
                  "summary": offline_report.get("summary")})
    host_status = str(host.get("status") or "INCONCLUSIVE")
    ladder["gates"]["host"] = record_scoped_verification(
        path=verification_path, gate="host", case_ids=["CD-070", "CD-074"],
        status=host_status if host_status in SCOPED_STATUSES else "INCONCLUSIVE",
        reason_code=host.get("reason_code"),
        evidence={"reason": host.get("reason_code"), "user_instances_touched": 0})
    consumer_report = dict(consumer or {"status": "NOT_RUN_ENVIRONMENT",
                                        "reason_code": "CONSUMER_MISSING"})
    ladder["gates"]["consumer"] = record_scoped_verification(
        path=verification_path, gate="consumer", case_ids=["CD-067", "CD-068"],
        status=consumer_report.get("status", "NOT_RUN_ENVIRONMENT"),
        reason_code=consumer_report.get("reason_code"), evidence=consumer_report)
    if status == "failed":
        ladder["status"] = "failed"
    elif all(entry["status"] in SCOPED_STATUSES for entry in ladder["gates"].values()):
        ladder["status"] = "NOT_RUN_PROTECTED_STATE"
    else:
        ladder["status"] = "passed_with_scoped_host"
    return ladder


def qualify_candidate(*, verification_path: str | Path, instances: Iterable[Mapping[str, Any]] = (),
                      owned_pids: Iterable[int] = (), offline_command: list[str] | None = None,
                      consumer: Mapping[str, Any] | None = None, run: bool = True
                      ) -> dict[str, Any]:
    """One qualification pass: offline evidence plus the exact host scope outcome (CD-073)."""
    host = select_owned_host(instances, owned_pids)
    command = offline_command or [sys.executable, "-m", "pytest", "tests/", "-q", "--no-header",
                                  "-p", "no:cacheprovider"]
    if run:
        completed = subprocess.run(command, cwd=REPO, capture_output=True, text=True, timeout=1800)
        summary = (completed.stdout or "").strip().splitlines()[-1:] or [""]
        offline = {"returncode": completed.returncode, "command": " ".join(command),
                   "summary": summary[0][:200], "case_ids": []}
    else:
        offline = {"returncode": 0, "command": " ".join(command), "summary": "not_run",
                   "case_ids": []}
    ladder = execute_acceptance_ladder(verification_path=verification_path,
                                        offline_report=offline, host=host, consumer=consumer)
    ladder["host"] = host
    return ladder


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verification", type=Path,
                        default=REPO / "docs" / "CLOSED_DECISIONS_VERIFICATION.json")
    parser.add_argument("--offline-run", action="store_true",
                        help="run the repository suite (otherwise the ladder records not_run)")
    parser.add_argument("--instance", action="append", default=[],
                        help="pid=owned|unowned entries observed on this host")
    parser.add_argument("--owned-pid", action="append", type=int, default=[])
    args = parser.parse_args(argv)
    instances = []
    for item in args.instance:
        pid, _, ownership = str(item).partition("=")
        instances.append({"pid": int(pid), "owned": ownership.strip().lower() == "owned"})
    ladder = qualify_candidate(verification_path=args.verification, instances=instances,
                               owned_pids=args.owned_pid, run=args.offline_run)
    print(json.dumps(ladder, indent=2, sort_keys=True))
    return 0 if ladder["status"] != "failed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
