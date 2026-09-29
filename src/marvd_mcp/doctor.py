from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from .atomic import read_json, sha256_file
from .config import (
    BACKUPS_DIR,
    DISPATCHER_PATH,
    RUNTIME_MANIFEST_PATH,
    RUNTIME_UI_CATALOG_PATH,
    VERIFICATION_PATH,
)
from .engine import Engine
from .marshalling import audit_marshalling_contract

LEGACY_ROOT = Path.home() / ".codex" / "vendor_imports" / "marvelous-designer-mcp"


def _command(command: list[str], cwd: Path | None = None) -> dict[str, Any]:
    completed = subprocess.run(
        command,
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return {
        "command": command,
        "exit_code": completed.returncode,
        "stdout": completed.stdout.strip(),
        "stderr": completed.stderr.strip(),
    }


def report() -> dict[str, Any]:
    from .bootstrap import create_windows_runtime

    engine = Engine(create_windows_runtime())
    status = engine.status()
    verification = read_json(VERIFICATION_PATH, {}) or {}
    coverage = engine.registry.coverage()
    marshalling = audit_marshalling_contract()
    from .install import _codex_command

    main_process = _codex_command("mcp", "get", "marvelous-designer", "--json", check=False)
    shadow_process = _codex_command("mcp", "get", "marvelous-designer-v2", "--json", check=False)
    main = {
        "exit_code": main_process.returncode,
        "stdout": main_process.stdout.strip(),
        "stderr": main_process.stderr.strip(),
    }
    shadow = {
        "exit_code": shadow_process.returncode,
        "stdout": shadow_process.stdout.strip(),
        "stderr": shadow_process.stderr.strip(),
    }
    legacy = {
        "exists": LEGACY_ROOT.is_dir(),
        "head": (
            _command(["git", "rev-parse", "HEAD"], LEGACY_ROOT) if LEGACY_ROOT.is_dir() else None
        ),
        "status": (
            _command(["git", "status", "--short", "--branch"], LEGACY_ROOT)
            if LEGACY_ROOT.is_dir()
            else None
        ),
    }
    dispatcher_registered = bool(status.get("result", {}).get("dispatcher", {}).get("registered"))
    expected_python = str(Path(sys.executable).resolve())

    def is_v2_server(value: dict[str, Any]) -> bool:
        if value["exit_code"] != 0:
            return False
        configured = json.loads(value["stdout"])
        transport = configured.get("transport", {})
        command = str(Path(transport.get("command", "")).resolve())
        return command == expected_python and transport.get("args") == ["-m", "marvd_mcp"]

    main_configured = is_v2_server(main)
    shadow_configured = is_v2_server(shadow)
    active_mcp = (
        "marvelous-designer"
        if main_configured
        else ("marvelous-designer-v2" if shadow_configured else None)
    )
    operational_ready = all(
        (
            dispatcher_registered,
            active_mcp is not None,
            RUNTIME_MANIFEST_PATH.is_file(),
            RUNTIME_UI_CATALOG_PATH.is_file(),
            bool(verification.get("live_dispatcher_verified")),
            bool(verification.get("mcp_handshake_verified")),
        )
    )
    backups = sorted(str(path) for path in BACKUPS_DIR.glob("*") if path.is_dir())
    return {
        "operational_ready": operational_ready,
        "strict_coverage_ready": bool(coverage.get("gate_passed")),
        "dispatcher": {
            "path": str(DISPATCHER_PATH),
            "exists": DISPATCHER_PATH.is_file(),
            "sha256": sha256_file(DISPATCHER_PATH) if DISPATCHER_PATH.is_file() else None,
            "registered": dispatcher_registered,
        },
        "active_mcp": active_mcp,
        "main_mcp": main,
        "shadow_mcp": shadow,
        "status": status,
        "coverage": coverage,
        "marshalling": marshalling,
        "verification": verification,
        "backups": backups,
        "legacy": legacy,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Audit MarvD MCP v2 installation and evidence")
    parser.add_argument(
        "--strict",
        action="store_true",
        help="fail until every local capability is live verified",
    )
    args = parser.parse_args()
    value = report()
    print(json.dumps(value, ensure_ascii=False, indent=2, default=str))
    ready = value["strict_coverage_ready"] if args.strict else value["operational_ready"]
    raise SystemExit(0 if ready else 1)


if __name__ == "__main__":
    main()
