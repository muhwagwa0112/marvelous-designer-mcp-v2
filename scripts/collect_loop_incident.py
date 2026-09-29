"""Collect one loop-recovery incident: baseline, OS state, durable state and a consistent DB copy.

Read-only with respect to the deployment: the DB is copied with the SQLite backup API (WAL is not
ignored) and nothing is written back. Used by R0 of the Loop-Recovery redesign.
"""

import argparse
import json
import platform
import sqlite3
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from marvd_mcp.atomic import sha256_file
from marvd_mcp.shared.codec import loads
from marvd_mcp.shared.config_codec import compute_config_digest, load_bridge_config

REPO = Path(__file__).resolve().parents[1]


def git(*arguments):
    completed = subprocess.run(
        ["git", "-C", str(REPO), *arguments],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return completed.returncode, completed.stdout.strip()


def processes(pattern):
    completed = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-Command",
            "(Get-CimInstance Win32_Process | Where-Object { "
            f"$_.Name -like '{pattern}' }} | "
            "Select-Object ProcessId,ParentProcessId,Name,CreationDate | ConvertTo-Json -Compress",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    try:
        value = json.loads(completed.stdout or "[]")
    except ValueError:
        return []
    return value if isinstance(value, list) else [value]


def table_rows(connection, statement, parameters=()):
    connection.row_factory = sqlite3.Row
    rows = []
    for row in connection.execute(statement, parameters):
        value = {}
        for key in row:
            item = row[key]
            if isinstance(item, bytes):
                value[key] = {
                    "bytes": len(item),
                    "sha256": __import__("hashlib").sha256(item).hexdigest(),
                }
            else:
                value[key] = item
        rows.append(value)
    return rows


def collect(deployment_path: Path, output_root: Path, note: str) -> dict:
    deployment = loads(deployment_path.read_bytes())
    config = load_bridge_config(deployment["sidecar_path"])
    state_root = Path(config["state_root"])
    database = state_root / "state-v3.sqlite3"
    incident_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:8]
    root = output_root / incident_id
    root.mkdir(parents=True, exist_ok=False)
    record = {
        "schema_version": 1,
        "kind": "loop_recovery_incident",
        "incident_id": incident_id,
        "collected_at": datetime.now(UTC).isoformat(),
        "note": note,
        "platform": {
            "system": platform.system(),
            "release": platform.release(),
            "python": platform.python_version(),
        },
        "deployment": {
            "path": str(deployment_path.resolve()),
            "bundle_id": deployment["bundle_id"],
            "config_sha256": compute_config_digest(config),
            "server_bundle_sha256": config["server_bundle_sha256"],
            "plugin_bundle_sha256": config["plugin_bundle_sha256"],
            "state_root": str(state_root),
        },
    }
    code, head = git("rev-parse", "HEAD")
    _, porcelain = git("status", "--porcelain=v1")
    record["baseline"] = {
        "head": head,
        "worktree_entries": len(porcelain.splitlines()),
        "worktree_preserved": True,
        "branch": git("branch", "--show-current")[1],
    }
    record["processes"] = {"md": processes("MarvelousDesigner*"), "python": processes("python*")}
    evidence_root = state_root / "evidence"
    record["evidence_store"] = {
        "root": str(evidence_root),
        "records": len(list(evidence_root.glob("*.json"))) if evidence_root.is_dir() else 0,
    }
    bootstrap = Path(deployment["sidecar_path"] + ".bootstrap")
    record["bootstrap"] = {
        "directory": str(bootstrap),
        "files": sorted(path.name for path in bootstrap.glob("*")) if bootstrap.is_dir() else [],
    }
    if database.is_file():
        backup = root / "db-backup.sqlite3"
        source = sqlite3.connect(str(database))
        destination = sqlite3.connect(str(backup))
        try:
            source.backup(destination)
        finally:
            destination.close()
            source.close()
        connection = sqlite3.connect(backup.as_uri() + "?mode=ro", uri=True)
        try:
            record["database"] = {
                "source": str(database),
                "source_sha256": sha256_file(database),
                "backup": str(backup),
                "backup_sha256": sha256_file(backup),
                "request_states": table_rows(
                    connection, "SELECT state, COUNT(*) AS count FROM requests GROUP BY state"
                ),
                "writers": table_rows(connection, "SELECT * FROM writers"),
                "unsettled_requests": table_rows(
                    connection,
                    "SELECT id,state,native_started,updated_at FROM requests "
                    "WHERE state NOT IN ('responded','cancelled') ORDER BY updated_at",
                ),
                "recent_requests": table_rows(
                    connection,
                    "SELECT id,state,native_started,updated_at FROM requests "
                    "ORDER BY updated_at DESC LIMIT 20",
                ),
            }
        finally:
            connection.close()
    else:
        record["database"] = {"source": str(database), "present": False}
    (root / "incident.json").write_text(
        json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    return {"incident_id": incident_id, "root": str(root), "record": record}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deployment", type=Path, required=True)
    parser.add_argument("--output-root", type=Path, default=REPO / "artifacts/incidents")
    parser.add_argument("--note", default="")
    arguments = parser.parse_args()
    result = collect(arguments.deployment, arguments.output_root, arguments.note)
    print("incident:", result["incident_id"], result["root"])
    print("states:", result["record"]["database"].get("request_states"))
    print("writers:", len(result["record"]["database"].get("writers") or []))
    print("bootstrap files:", len(result["record"]["bootstrap"]["files"]))
