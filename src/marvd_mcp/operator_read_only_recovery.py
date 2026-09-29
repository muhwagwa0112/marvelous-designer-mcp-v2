"""Settle a delivered read-only request whose returned value never crossed the wire.

Administrative CLI, not an MCP tool. Use it when an authenticated receipt shows a
responded transport on a reviewed pure-getter route but the result could not be encoded,
which leaves the journal unknown and quarantines the writer. It makes no native call,
never replays the request and never rewrites the payload, the receipt column or the
original unknown journal event; the only durable effects are the signed retirement
record and the release of exactly that writer lease.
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
from .state.compensation import (
    READ_ONLY_RETIREMENT_ROUTES,
    READ_ONLY_WORKFLOW_RETIREMENT_CAPABILITIES,
    retire_settled_read_request,
)
from .state.coordinator import InstanceCoordinator
from .state.db import StateDatabase


def _unsettled(coordinator: InstanceCoordinator) -> list[dict]:
    with coordinator.database.connection() as db:
        return [
            {"id": row["id"], "state": row["state"], "native_started": bool(row["native_started"])}
            for row in db.execute("""SELECT id,state,native_started FROM requests
                    WHERE state NOT IN ('responded','cancelled') ORDER BY id""")
        ]


def _binding_effects(deployment: dict, request: dict) -> list[str]:
    bundle = Path(deployment["wrapper_path"]).parent
    capability = request["operation"]["capability_id"]
    bindings = loads((bundle / "native_bindings.json").read_bytes())
    binding = bindings.get(capability)
    if binding is not None:
        return list(binding.get("effects") or [])
    # Reviewed UI workflows live in the domain profiles, not in the native binding map.
    profiles_path = bundle / "domain_profiles.json"
    profiles = loads(profiles_path.read_bytes()) if profiles_path.is_file() else {}
    for entry in (profiles.get("advanced") or {}).values():
        contract = (entry or {}).get("contract") or {}
        if contract.get("name") == capability:
            return list(((contract.get("binding") or {}).get("effects")) or [])
    raise SystemExit("READ_RETIREMENT_BINDING_MISSING")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deployment", type=Path, required=True)
    parser.add_argument("--request-id", required=True)
    parser.add_argument("--pid", type=int, required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument(
        "--acknowledge-operator-recovery",
        action="store_true",
        required=True,
        help="Operator decision to retire a delivered pure-getter request; never a replay grant",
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
    operation = row["payload"]["operation"]
    route = (operation["kind"], operation["module"], operation["function"])
    capability = operation["capability_id"]
    effects = _binding_effects(deployment, row["payload"])
    reviewed = route in READ_ONLY_RETIREMENT_ROUTES or (
        route[0] == "workflow" and capability in READ_ONLY_WORKFLOW_RETIREMENT_CAPABILITIES
    )
    if not reviewed:
        raise SystemExit("READ_RETIREMENT_ROUTE_UNREVIEWED")
    if effects != ["scene_read"]:
        raise SystemExit("READ_RETIREMENT_EFFECTS_NOT_READ_ONLY")
    record = {
        "mode": "operator_read_only_value_lost_retirement",
        "deployment_path": str(deployment_path),
        "state_root": str(state_root),
        "request_id": args.request_id,
        "pid": instance.pid,
        "instance": instance.to_dict(),
        "capability_id": operation["capability_id"],
        "declared_route": list(route),
        "declared_effects": effects,
        "decision_id": str(uuid4()),
        "approval_id": str(uuid4()),
        "operator_acknowledgement": True,
        "user_reported_manual_edits": False,
        "evidence_origin": "trusted_operator_boundary_without_native_call",
        "replay_allowed": False,
        "native_call_made_by_this_cli": False,
    }
    record["unsettled_before"] = _unsettled(coordinator)
    record["retirement"] = retire_settled_read_request(
        coordinator,
        request_id=args.request_id,
        instance=instance,
        owner_token=row["owner_token"],
        decision_id=record["decision_id"],
        approval_id=record["approval_id"],
        operator_evidence={
            "kind": "operator_read_only_value_lost_retirement",
            "user_reported_manual_edits": False,
            "original_v3_request_unchanged": True,
            "operator_confirmation": "user_reported_no_manual_edits",
            "declared_effects": effects,
            "decision_id": record["decision_id"],
            "approval_id": record["approval_id"],
        },
        config_sha256=compute_config_digest(config),
        secret=secret,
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
