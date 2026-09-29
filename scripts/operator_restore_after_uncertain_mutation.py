"""Operator restore of an owned checkpoint after an uncertain scene mutation.

Uses the legacy (v2) operator route, which stays available while the v3 writer is quarantined,
then - when a failed request is named - records the signed compensation decision and retires
the v3 instance. The failed request is never replayed and its receipt is never rewritten.
Restore-only mode is the same live walk without the journal bookkeeping.
"""

import argparse
import json
import sqlite3
import time
from pathlib import Path
from uuid import uuid4

from marvd_mcp.atomic import sha256_file
from marvd_mcp.bootstrap import create_windows_runtime
from marvd_mcp.engine import Engine
from marvd_mcp.operator_recovery import collect_live_observation
from marvd_mcp.shared.codec import canonical_bytes, loads
from marvd_mcp.shared.config_codec import load_bridge_config, read_secret
from marvd_mcp.shared.protocol import InstanceIdentity
from marvd_mcp.state.compensation import (
    CHECKPOINT_RECOVERABLE_ROUTES,
    INVERSE_ACTION_ROUTES,
    INVERSE_MODE_TOGGLE_LIMITS,
    record_compensation,
    record_inverse_action_compensation,
    retire_compensated_instance,
)
from marvd_mcp.state.coordinator import InstanceCoordinator
from marvd_mcp.state.db import StateDatabase

IMPORT_OPTION = {
    "$type": "ImportZPRJOption",
    "fields": {
        "bAppend": False,
        "bLoadGarment": True,
        "bLoadAvatar": True,
        "bLoadSceneAndProps": True,
        "bLoadRenderProperties": True,
        "bLoadCustomView": True,
    },
}


def _read_rows(database):
    connection = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        return [
            dict(row) for row in connection.execute("SELECT * FROM requests ORDER BY updated_at")
        ]
    finally:
        connection.close()


def _checkpoint_requests(rows, instance_key, document_id, before):
    matches = []
    for row in rows:
        if (
            row["instance_key"] != instance_key
            or row["receipt"] is None
            or row["updated_at"] >= before
        ):
            continue
        request, receipt = loads(bytes(row["payload"])), loads(bytes(row["receipt"]))
        operation = request["operation"]
        is_checkpoint = (
            operation["kind"] == "workflow" and operation["workflow"] == "checkpoint"
        ) or (
            operation["kind"] == "api"
            and operation["module"] == "export_api"
            and operation["function"] in {"ExportZPrj", "ExportZPrjW"}
        )
        result = receipt.get("operation_result") or {}
        if (
            is_checkpoint
            and request["document_id"] == document_id
            and result.get("api_outcome") == "success"
            and result.get("postcondition_state") == "passed"
            and result.get("artifacts")
        ):
            matches.append((row, request, result))
    return matches


def restore(args):
    deployment = loads(args.deployment.resolve(strict=True).read_bytes())
    config = load_bridge_config(deployment["sidecar_path"])
    secret = read_secret(config)
    database = Path(config["state_root"]) / "state-v3.sqlite3"
    if not database.is_file():
        raise ValueError("V3_STATE_MISSING")
    rows = _read_rows(database)
    failed = None
    if args.failed_request:
        matches = [row for row in rows if row["id"] == args.failed_request]
        if len(matches) != 1:
            raise ValueError("FAILED_REQUEST_NOT_FOUND")
        failed = matches[0]
        request = loads(bytes(failed["payload"]))
        operation = request["operation"]
        route = (operation["kind"], operation["module"], operation["function"])
        capability = str(operation["capability_id"])
        reviewed_routes = CHECKPOINT_RECOVERABLE_ROUTES + (
            INVERSE_ACTION_ROUTES if args.inverse_mode_toggle else ()
        )
        if (
            route not in reviewed_routes
            or not capability.startswith(f"api.{route[1]}.{route[2]}")
            or failed["state"] != "unknown"
            or failed["receipt"] is None
            or not failed["native_started"]
        ):
            raise ValueError("FAILED_REQUEST_NOT_OPERATOR_RECOVERABLE")
        instance = InstanceIdentity.from_mapping(request["instance"])
        instance_key, document_id = failed["instance_key"], request["document_id"]
        before = failed["updated_at"]
    else:
        candidates = [row for row in rows if row["receipt"] is not None]
        if not candidates:
            raise ValueError("CHECKPOINT_REQUEST_REQUIRED")
        last = candidates[-1]
        request = loads(bytes(last["payload"]))
        instance = InstanceIdentity.from_mapping(request["instance"])
        instance_key, document_id = last["instance_key"], request["document_id"]
        before = float("inf")
    checkpoints = _checkpoint_requests(rows, instance_key, document_id, before)
    if args.checkpoint_request:
        checkpoints = [item for item in checkpoints if item[0]["id"] == args.checkpoint_request]
    if len(checkpoints) != 1:
        raise ValueError("CHECKPOINT_REQUEST_AMBIGUOUS")
    checkpoint_row, _, checkpoint_result = checkpoints[0]
    artifacts = [
        item
        for item in checkpoint_result["artifacts"]
        if str(item.get("path", "")).lower().endswith(".zprj") and item.get("sha256")
    ]
    if args.checkpoint:
        artifacts = [
            item for item in artifacts if Path(item["path"]).resolve() == args.checkpoint.resolve()
        ]
    if len(artifacts) != 1:
        raise ValueError("CHECKPOINT_ARTIFACT_AMBIGUOUS")
    checkpoint = Path(artifacts[0]["path"]).resolve(strict=True)
    checkpoint_sha = artifacts[0]["sha256"]
    if sha256_file(checkpoint) != checkpoint_sha:
        raise ValueError("CHECKPOINT_ARTIFACT_CHANGED")
    engine = Engine(create_windows_runtime())
    record = {
        "mode": "operator_checkpoint_restore",
        "deployment": str(args.deployment.resolve()),
        "checkpoint_request_id": checkpoint_row["id"],
        "checkpoint_path": str(checkpoint),
        "checkpoint_sha256": checkpoint_sha,
        "failed_request_id": args.failed_request,
        "replay_allowed": False,
        "v3_rollback_verified": False,
        "user_reported_manual_edits": False,
        "native_replayed": False,
    }
    try:
        before_scene = engine.workflow("scene_info", {}, pid=args.pid, timeout=60)
        if before_scene.get("status") != "ok":
            raise ValueError("LEGACY_SCENE_UNREADABLE")
        original = Path(before_scene["result"]["project_path"]).resolve(strict=True)
        original_sha = sha256_file(original)
        record["before"] = before_scene["result"]
        record["original_path"] = str(original)
        record["original_sha256"] = original_sha
        imported = engine.api_invoke(
            "import_api", "ImportZprjW", [str(checkpoint), IMPORT_OPTION], pid=args.pid, timeout=180
        )
        if imported.get("status") == "input_required" and imported.get("confirmation_token"):
            imported = engine.api_invoke(
                "import_api",
                "ImportZprjW",
                [str(checkpoint), IMPORT_OPTION],
                pid=args.pid,
                timeout=180,
                checkpoint=False,
                confirmation_token=imported["confirmation_token"],
            )
        record["import_operation"] = imported
        if imported.get("status") != "ok" or imported.get("result") is not True:
            raise ValueError("LEGACY_CHECKPOINT_IMPORT_FAILED")
        after_scene = engine.workflow("scene_info", {}, pid=args.pid, timeout=60)
        if after_scene.get("status") != "ok":
            raise ValueError("LEGACY_SCENE_UNREADABLE")
        record["after"] = after_scene["result"]
        if Path(after_scene["result"]["project_path"]).resolve() != checkpoint:
            raise ValueError("RESTORED_ACTIVE_PATH_MISMATCH")
        if sha256_file(original) != original_sha:
            raise ValueError("ORIGINAL_FILE_CHANGED")
        record["original_file_preserved"] = True
        if args.failed_request:
            fabric = engine.api_invoke(
                "fabric_api", "GetFabricCount", [False], pid=args.pid, timeout=60, checkpoint=False
            )
            avatars = engine.api_invoke(
                "export_api", "GetAvatarCount", [], pid=args.pid, timeout=60, checkpoint=False
            )
            if fabric.get("status") != "ok" or avatars.get("status") != "ok":
                raise ValueError("LEGACY_READBACK_FAILED")
            evidence = {
                "kind": "operator_owned_checkpoint_recovery",
                "user_reported_manual_edits": False,
                "original_file_preserved": True,
                "original_v3_request_unchanged": True,
                "v3_rollback_verified": False,
                "checkpoint_path": str(checkpoint),
                "checkpoint_sha256": checkpoint_sha,
                "observed_restore_scope": {"pattern_count": after_scene["result"]["pattern_count"]},
                "global_fabric_count": fabric.get("result"),
                "avatar_count": avatars.get("result"),
            }
            if args.inverse_mode_toggle:
                inverse = engine.api_invoke(
                    "utility_api",
                    "SetAnimationRecording",
                    [False],
                    pid=args.pid,
                    timeout=60,
                    checkpoint=False,
                )
                record["inverse_mode_toggle"] = inverse
                if inverse.get("status") != "ok":
                    raise ValueError("LEGACY_INVERSE_TOGGLE_FAILED")
                evidence.update(
                    kind="operator_inverse_action_recovery",
                    inverse_route="legacy_v2_operator",
                    verification_limits=INVERSE_MODE_TOGGLE_LIMITS,
                    inverse_action={
                        "capability_id": "api.utility_api.SetAnimationRecording",
                        "arguments": [False],
                        "status": inverse.get("status"),
                        "result": inverse.get("result"),
                        "request_id": inverse.get("request_id"),
                        "observed_at": time.time(),
                    },
                )
            recovery = {
                "status": "recovering",
                "observed_at": time.time(),
                "evidence_origin": "legacy_native_readback_for_operator_recovery",
                "checkpoint_path": str(checkpoint),
                "checkpoint_sha256": checkpoint_sha,
                "original_file_preserved": True,
                "restore_returned_true": True,
                "active_path_matches": True,
                "pattern_count": after_scene["result"]["pattern_count"],
                "global_fabric_count": fabric.get("result"),
                "avatar_count": avatars.get("result"),
                "operations": [{**imported, "capability_id": "api.import_api.ImportZprjW"}],
            }
            journey = {
                "original_checkpoint": {
                    "path": str(checkpoint),
                    "sha256": checkpoint_sha,
                    "instance": instance.to_dict(),
                    "result": {"request_id": checkpoint_row["id"]},
                },
                "original_path": str(original),
                "original_sha256": original_sha,
            }
            coordinator = InstanceCoordinator(StateDatabase(database, clock=time.time))
            recorder = (
                record_inverse_action_compensation
                if args.inverse_mode_toggle
                else record_compensation
            )
            decision = recorder(
                coordinator,
                request_id=args.failed_request,
                instance=instance,
                owner_token=failed["owner_token"],
                checkpoint_request_id=checkpoint_row["id"],
                decision_id=str(uuid4()),
                approval_id=str(uuid4()),
                operator_evidence=evidence,
                secret=secret,
            )
            observation = collect_live_observation(engine, instance, recovery, journey)
            record["decision_id"] = decision["decision_id"]
            record["retirement"] = retire_compensated_instance(
                coordinator,
                instance=instance,
                owner_token=failed["owner_token"],
                decision=decision,
                live_observation=observation,
                secret=secret,
            )
            record["live_observation"] = observation
    finally:
        engine.close()
    record["status"] = "restored"
    args.evidence.write_bytes(canonical_bytes(record))
    print(json.dumps(record, ensure_ascii=False, indent=2, default=str)[:2000])
    return record


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deployment", type=Path, required=True)
    parser.add_argument("--pid", type=int, required=True)
    parser.add_argument("--checkpoint", type=Path)
    parser.add_argument("--checkpoint-request")
    parser.add_argument("--failed-request")
    parser.add_argument(
        "--inverse-mode-toggle",
        action="store_true",
        help="Send the documented inverse of an unobservable application-mode toggle "
        "(SetAnimationRecording(False)) through the legacy operator route before retiring",
    )
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--acknowledge-operator-recovery", action="store_true", required=True)
    parser.add_argument("--user-reported-no-manual-edits", action="store_true", required=True)
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args()
    if not args.execute:
        raise SystemExit("Explicit --execute required")
    if args.inverse_mode_toggle and not args.failed_request:
        raise SystemExit("--inverse-mode-toggle requires --failed-request")
    restore(args)
