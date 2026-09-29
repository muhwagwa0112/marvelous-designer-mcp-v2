"""Operator entry point for evidence-based instance recovery (R2), with no row deletion.

It plans first and only applies when asked. An ``adoptable`` plan (empty orphan, unconsumed fenced
permit, late receipt) needs no operator decision. A blocked plan (native started without a receipt,
or legacy unsettled work) needs an explicit ``--operator-decision`` id and reason code, and even
then the request rows stay in place: the settlement is journaled as ``cancelled`` with that reason
and the orphaned writer identity is retired rather than edited.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from marvd_mcp.broker.ownership import OwnershipStore  # noqa: E402
from marvd_mcp.broker.recovery import RecoveryBlocked, apply_recovery, plan_recovery  # noqa: E402
from marvd_mcp.broker.store import JobStore, broker_root  # noqa: E402
from marvd_mcp.ipc_v3 import QueuePaths  # noqa: E402
from marvd_mcp.shared.codec import loads  # noqa: E402
from marvd_mcp.shared.protocol import InstanceIdentity  # noqa: E402
from marvd_mcp.state import InstanceCoordinator, StateDatabase  # noqa: E402


def quarantined_instances(coordinator: InstanceCoordinator) -> list[dict[str, Any]]:
    return [row for row in coordinator.inventory()["writers"] if row["recovery_required"]]


def identity_for(path: Path, instance_key: str) -> InstanceIdentity:
    import sqlite3

    connection = sqlite3.connect("file:" + str(path) + "?mode=ro", uri=True)
    try:
        row = connection.execute(
            "SELECT identity FROM writers WHERE instance_key=?", (instance_key,)
        ).fetchone()
    finally:
        connection.close()
    if row is None:
        raise LookupError("WRITER_NOT_FOUND")
    return InstanceIdentity.from_mapping(loads(bytes(row[0])))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--state-db",
        type=Path,
        required=True,
        help="path to the v3 state database (state-v3.sqlite3)",
    )
    parser.add_argument("--broker-root", type=Path, default=None)
    parser.add_argument(
        "--print-evidence",
        action="store_true",
        help="include the per-request recovery classification in the output",
    )
    parser.add_argument("--instance-key", action="append", default=[])
    parser.add_argument("--all-quarantined", action="store_true")
    parser.add_argument("--operator-decision")
    parser.add_argument("--reason-code", default="OPERATOR_RESOLUTION")
    parser.add_argument(
        "--broker-instance-id",
        default=None,
        help="broker instance id recorded as the new leader (default: a fresh uuid)",
    )
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)

    from uuid import uuid4

    state_db = args.state_db.resolve()
    state_root = state_db.parent
    store = JobStore(args.broker_root or broker_root())
    ownership = OwnershipStore(store)
    coordinator = InstanceCoordinator(
        StateDatabase(state_db, clock=__import__("time").time, busy_timeout=5.0)
    )
    targets = list(args.instance_key)
    if args.all_quarantined:
        targets.extend(row["instance_key"] for row in quarantined_instances(coordinator))
    targets = list(dict.fromkeys(targets))
    if not targets:
        print(json.dumps({"status": "no_targets"}))
        return 2

    operator = None
    if args.operator_decision:
        operator = {
            "decision_id": args.operator_decision,
            "reason_code": args.reason_code,
            "state_db": str(state_db),
        }
    results = []
    exit_code = 0
    for instance_key in targets:
        identity = identity_for(state_db, instance_key)
        paths = QueuePaths(state_root / "queue", identity)
        plan = plan_recovery(
            instance_key, coordinator=coordinator, store=store, ownership=ownership, paths=paths
        )
        entry: dict[str, Any] = {
            "instance_key": instance_key,
            "classification": plan.classification,
            "plan": plan.as_dict(),
        }
        if args.print_evidence:
            entry["evidence"] = [row for row in plan.evidence]
        if not args.apply:
            entry["status"] = "planned"
            results.append(entry)
            continue
        try:
            entry["outcome"] = apply_recovery(
                plan,
                coordinator=coordinator,
                store=store,
                ownership=ownership,
                broker_instance_id=args.broker_instance_id or str(uuid4()),
                paths=paths,
                operator_decision=operator,
            )
            entry["status"] = "applied"
        except RecoveryBlocked as blocked:
            entry["status"] = "blocked"
            entry["reason_code"] = blocked.reason_code
            entry["required"] = blocked.detail.get("required")
            exit_code = 1
        results.append(entry)
    print(
        json.dumps(
            {
                "state_db": str(state_db),
                "broker_root": str(store.root),
                "applied": bool(args.apply),
                "results": results,
            },
            indent=2,
            sort_keys=True,
            default=str,
        )
    )
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
