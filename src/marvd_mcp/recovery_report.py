"""Read authenticated v3 recovery evidence without bootstrap, native calls or SQL writes."""

from __future__ import annotations

import argparse
import json
import sqlite3
import time
from pathlib import Path

from .shared.codec import digest, loads, verify
from .shared.config_codec import load_bridge_config, read_secret
from .shared.protocol import strict_uuid, validate_receipt, validate_request


def inspect_recovery(
    state_root: Path,
    secret: bytes,
    *,
    request_id: str | None = None,
    pid: int | None = None,
    limit: int = 100,
) -> dict:
    if request_id is not None:
        strict_uuid(request_id)
    if type(limit) is not int or not 1 <= limit <= 1000:
        raise ValueError("RECOVERY_LIMIT_INVALID")
    if pid is not None and (type(pid) is not int or pid <= 0):
        raise ValueError("RECOVERY_PID_INVALID")
    root = Path(state_root).resolve()
    path = root / "state-v3.sqlite3"
    report = {
        "mode": "authenticated_observation_only",
        "database_present": path.is_file(),
        "native_called": False,
        "replay_allowed": False,
        "ownership_changed": False,
        "requests": [],
        "writers": [],
        "retired_instances": [],
        "truncated": False,
    }
    if not path.is_file():
        return report
    connection = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA query_only=ON")
        connection.execute("BEGIN")
        # v4 adds execution tables; the v3 state tables this report reads are unchanged.
        if connection.execute("PRAGMA user_version").fetchone()[0] not in (3, 4):
            raise ValueError("RECOVERY_SCHEMA_UNSUPPORTED")
        writers = connection.execute(
            "SELECT instance_key,identity,session_id,lease_until,recovery_required FROM writers"
        ).fetchall()
        if connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='retired_instances'"
        ).fetchone():
            for item in connection.execute('SELECT instance_key,payload FROM retired_instances'):
                retirement = loads(bytes(item['payload']))
                if (
                    not verify(retirement, secret)
                    or digest(retirement['instance']) != item['instance_key']
                ):
                    raise ValueError('RECOVERY_RETIREMENT_AUTHENTICATION_FAILED')
                if pid is None or retirement['instance']['pid'] == pid:
                    report['retired_instances'].append(retirement)
        decisions = {}
        if connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='recovery_decisions'"
        ).fetchone():
            query = "SELECT request_id,payload FROM recovery_decisions"
            params = ()
            if request_id is not None:
                query += " WHERE request_id=?"
                params = (request_id,)
            decisions = {
                item['request_id']: loads(bytes(item['payload']))
                for item in connection.execute(query, params)
            }
        if request_id is not None:
            rows = connection.execute(
                "SELECT id,state,payload,receipt,native_started FROM requests WHERE id=?",
                (request_id,),
            ).fetchall()
            if not rows:
                raise LookupError("RECOVERY_REQUEST_NOT_FOUND")
        else:
            rows = connection.execute(
                "SELECT id,state,payload,receipt,native_started FROM requests ORDER BY updated_at "
                "DESC LIMIT ?",
                (limit + 1,),
            ).fetchall()
    finally:
        connection.close()
    report["truncated"] = len(rows) > limit
    for row in writers:
        identity = loads(bytes(row["identity"]))
        if pid is None or identity["pid"] == pid:
            report["writers"].append(
                {
                    "instance_key": row["instance_key"],
                    "instance": identity,
                    "session_id": row["session_id"],
                    "lease_expired": row["lease_until"] <= time.time(),
                    "recovery_required": bool(row["recovery_required"]),
                    "automatically_releasable": False,
                }
            )
    for row in rows[:limit]:
        request = validate_request(loads(bytes(row["payload"])), secret)
        if request["request_id"] != row["id"]:
            raise ValueError("RECOVERY_JOURNAL_ID_MISMATCH")
        if pid is not None and request["instance"]["pid"] != pid:
            continue
        entry = {
            "request_id": row["id"],
            "journal_state": row["state"],
            "capability_id": request["operation"]["capability_id"],
            "instance": request["instance"],
            "document_id": request["document_id"],
            "native_started": bool(row["native_started"]),
            "authenticated_receipt": False,
            "native_entry_returned": None,
            "requires_live_readback": None,
            "can_release_writer": False,
        }
        receipt = loads(bytes(row["receipt"])) if row["receipt"] is not None else None
        if receipt is None:
            key = digest(request["instance"])
            response_path = root / "queue" / key / "responses" / (strict_uuid(row["id"]) + ".json")
            if response_path.is_file():
                if response_path.is_symlink() or not response_path.resolve().is_relative_to(root):
                    raise ValueError("RECOVERY_RESPONSE_PATH_ESCAPE")
                with response_path.open("rb") as stream:
                    receipt = loads(stream.read(4 * 1024 * 1024 + 1))
        if receipt is not None:
            validate_receipt(receipt, request, secret)
            result = receipt["operation_result"]
            if bool(row["native_started"]) != result["native_started"]:
                raise ValueError("RECOVERY_NATIVE_MARKER_MISMATCH")
            entry.update(
                authenticated_receipt=True,
                receipt_sha256=digest(receipt),
                native_entry_returned=result["transport_state"] == "responded",
                requires_live_readback=result["effect_state"] in {"unknown", "partial"}
                or result["postcondition_state"] in {"failed", "unavailable", "not_checked"},
                axes={
                    key: result[key]
                    for key in (
                        "transport_state",
                        "api_outcome",
                        "postcondition_state",
                        "effect_state",
                        "reason_code",
                    )
                },
            )
        decision = decisions.get(row['id'])
        if decision is not None:
            if (
                not verify(decision, secret)
                or decision.get('request_id') != row['id']
                or decision.get('instance') != request['instance']
                or receipt is None
                or decision.get('original_receipt_sha256') != digest(receipt)
            ):
                raise ValueError('RECOVERY_DECISION_AUTHENTICATION_FAILED')
            entry['operator_recovery_decision'] = decision
        report["requests"].append(entry)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deployment", type=Path, required=True)
    parser.add_argument("--request-id")
    parser.add_argument("--pid", type=int)
    args = parser.parse_args()
    deployment = loads(args.deployment.read_bytes())
    config = load_bridge_config(deployment["sidecar_path"])
    print(
        json.dumps(
            inspect_recovery(
                Path(config["state_root"]),
                read_secret(config),
                request_id=args.request_id,
                pid=args.pid,
            ),
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
