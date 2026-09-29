"""Settle a never-delivered v3 request and archive its expired bootstrap intent.

Administrative CLI, not an MCP tool. It makes no native call, never replays the
uncertain request, and never rewrites the original journal row or receipt column.
The only durable effects are the signed retirement record, the retired instance
marker, the release of exactly that writer lease and the archived expired intent.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import time
from pathlib import Path
from uuid import uuid4

from .atomic import atomic_write_json
from .shared.codec import loads
from .shared.config_codec import compute_config_digest, load_bridge_config, read_secret
from .shared.protocol import InstanceIdentity
from .state.compensation import retire_unstarted_request
from .state.coordinator import InstanceCoordinator
from .state.db import StateDatabase


def _unsettled(coordinator: InstanceCoordinator) -> list[dict]:
    with coordinator.database.connection() as db:
        return [
            {"id": row["id"], "state": row["state"], "native_started": bool(row["native_started"])}
            for row in db.execute("""SELECT id,state,native_started FROM requests
                    WHERE state NOT IN ('responded','cancelled') ORDER BY id""")
        ]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deployment", type=Path, required=True)
    parser.add_argument("--request-id", required=True)
    parser.add_argument("--pid", type=int, required=True)
    parser.add_argument("--queue-root", type=Path)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--retire-expired-bootstrap-intent", action="store_true")
    parser.add_argument(
        "--acknowledge-operator-recovery",
        action="store_true",
        required=True,
        help="Operator decision to retire a provably never-delivered request; never a replay grant",
    )
    parser.add_argument(
        "--user-reported-no-manual-edits",
        action="store_true",
        required=True,
        help="The operator confirms the application document was not manually edited",
    )
    args = parser.parse_args()
    if not args.acknowledge_operator_recovery or not args.user_reported_no_manual_edits:
        parser.error("Explicit operator acknowledgement and a no-manual-edits report are required")
    deployment_path = args.deployment.resolve(strict=True)
    deployment = loads(deployment_path.read_bytes())
    config = load_bridge_config(deployment["sidecar_path"])
    secret = read_secret(config)
    state_root = Path(config["state_root"])
    coordinator = InstanceCoordinator(
        StateDatabase(state_root / "state-v3.sqlite3", clock=time.time)
    )
    row = coordinator.get_request(args.request_id)
    instance = InstanceIdentity.from_mapping(row["payload"]["instance"])
    if instance.pid != args.pid:
        raise SystemExit("OPERATOR_PID_MISMATCH")
    queue_root = args.queue_root or state_root / "queue"
    record = {
        "mode": "operator_unstarted_request_retirement",
        "deployment_path": str(deployment_path),
        "state_root": str(state_root),
        "request_id": args.request_id,
        "pid": instance.pid,
        "instance": instance.to_dict(),
        "decision_id": str(uuid4()),
        "approval_id": str(uuid4()),
        "operator_acknowledgement": True,
        "user_reported_manual_edits": False,
        "evidence_origin": "trusted_operator_boundary_without_native_call",
        "replay_allowed": False,
        "native_call_made_by_this_cli": False,
    }
    record["unsettled_before"] = _unsettled(coordinator)
    record["retirement"] = retire_unstarted_request(
        coordinator,
        request_id=args.request_id,
        instance=instance,
        owner_token=row["owner_token"],
        decision_id=record["decision_id"],
        approval_id=record["approval_id"],
        operator_evidence={
            "kind": "operator_unstarted_request_retirement",
            "user_reported_manual_edits": False,
            "original_v3_request_unchanged": True,
            "operator_confirmation": "user_reported_no_manual_edits",
            "decision_id": record["decision_id"],
            "approval_id": record["approval_id"],
        },
        queue_root=queue_root,
        config_sha256=compute_config_digest(config),
        secret=secret,
    )
    if args.retire_expired_bootstrap_intent:
        from .shared.bootstrap import retire_expired_bootstrap_intent

        record["expired_bootstrap_intent"] = retire_expired_bootstrap_intent(
            deployment["sidecar_path"], pid=instance.pid, secret=secret
        )
    record["unsettled_after"] = _unsettled(coordinator)
    record["writers_after"] = coordinator.inventory()["writers"]
    record["retirement_digest"] = hashlib.sha256(
        json.dumps(record["retirement"], sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    atomic_write_json(args.evidence, record)
    print(
        json.dumps(
            {key: value for key, value in record.items() if key != "retirement"},
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
