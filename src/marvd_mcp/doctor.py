from __future__ import annotations

import argparse
import json
import os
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


def _matches_deployment(configured: Any, deployment: Path) -> bool:
    """Recognize the installed stdio command without executing configured arguments."""
    if not isinstance(configured, dict) or configured.get("enabled") is False:
        return False
    transport = configured.get("transport")
    if not isinstance(transport, dict) or transport.get("type") not in {None, "stdio"}:
        return False
    command = transport.get("command")
    if (
        not isinstance(command, str)
        or not Path(command).is_absolute()
        or Path(command).resolve() != Path(sys.executable).resolve()
    ):
        return False
    arguments = transport.get("args")
    if not isinstance(arguments, list) or not all(isinstance(arg, str) for arg in arguments):
        return False
    arguments = arguments[1:] if arguments[:1] == ["-I"] else arguments[:]
    if arguments[:2] != ["-m", "marvd_mcp"]:
        return False
    arguments = arguments[2:]
    selected = None
    while arguments:
        option, *arguments = arguments
        if option in {"--allow-local-edits", "--allow-local-restore"}:
            continue
        if option == "--deployment" and arguments:
            value, *arguments = arguments
        elif option.startswith("--deployment="):
            value = option.split("=", 1)[1]
        else:
            return False
        if selected is not None or not Path(value).is_absolute():
            return False
        selected = Path(value).resolve()
    return selected == deployment


def _configured_source(configured: dict[str, Any], bundle: Path) -> dict[str, Any]:
    """Read the configured interpreter's source identity without starting its server."""
    transport = configured["transport"]
    environment = dict(os.environ)
    environment.update(transport.get("env") or {})
    code = (
        "import json,sys; from pathlib import Path; "
        "from marvd_mcp.bundle import compute_server_bundle_digest; "
        "from marvd_mcp.config import PACKAGE_ROOT; "
        "from marvd_mcp.shared.bootstrap import file_digest; "
        "from marvd_mcp.shared.codec import loads; "
        "from marvd_mcp.shared.kernel_abi import compare_kernel_sources; "
        "root=Path(sys.argv[1]); "
        "manifest=loads((root/'manifest.json').read_bytes()); "
        "print(json.dumps({'python':sys.executable,'package_root':str(PACKAGE_ROOT),"
        "'server_bundle_sha256':compute_server_bundle_digest(),"
        "'shared_codec_sha256':file_digest(PACKAGE_ROOT/'shared/codec.py'),"
        "'kernel':compare_kernel_sources(bundle_root=root,package_root=PACKAGE_ROOT,"
        "bundle_files=manifest['files'])}))"
    )
    isolation = ["-I"] if transport["args"][:1] == ["-I"] else []
    result = subprocess.run(
        [transport["command"], *isolation, "-B", "-c", code, str(bundle)],
        cwd=transport.get("cwd") or None,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    )
    if result.returncode:
        raise ValueError("CONFIGURED_SERVER_SOURCE_UNAVAILABLE: " + result.stderr.strip()[:2000])
    return json.loads(result.stdout)


def _deployment_report(deployment_path: Path) -> dict[str, Any]:
    from .config import PUBLIC_PLUGIN_SETTINGS
    from .install import _codex_command
    from .shared.bootstrap import (
        bootstrap_probe,
        bundled_profile,
        verify_bundle,
        verify_registered_wrapper,
    )
    from .shared.codec import loads
    from .shared.config_codec import (
        absolute_path,
        compute_config_digest,
        load_bridge_config,
        read_secret,
    )

    value: dict[str, Any] = {
        "mode": "windows_v3",
        "deployment_path": str(deployment_path.resolve()),
        "operational_ready": False,
        "installation_ready": False,
        "strict_coverage_ready": False,
        "active_mcp": None,
        "mcp": {},
        "bootstrap": [],
        "errors": [],
        "dispatcher": {"registered": False},
        "readiness_scope": "Registered installation, source compatibility and authenticated "
        "bootstrap only",
        "coverage": {
            "gate_passed": False,
            "reason": "Native capability coverage is not exercised by doctor",
        },
        "verification": {"native_runtime_verified": False, "mcp_handshake_verified": False},
    }
    try:
        path = deployment_path.resolve(strict=True)
        deployment = loads(path.read_bytes())
        if not isinstance(deployment, dict):
            raise ValueError("DEPLOYMENT_RECORD_INVALID")
        if deployment.get("deployment_path") is not None:
            anchor = absolute_path(deployment["deployment_path"])
            if anchor != path and loads(anchor.read_bytes()) != deployment:
                raise ValueError("DEPLOYMENT_ANCHOR_CHANGED")
            path = anchor
        value["deployment_path"] = str(path)
        sidecar = absolute_path(deployment["sidecar_path"])
        config = load_bridge_config(sidecar)
        if compute_config_digest(config) != deployment["config_sha256"]:
            raise ValueError("DEPLOYMENT_CONFIG_MISMATCH")
        wrapper = absolute_path(deployment["wrapper_path"])
        manifest = verify_bundle(wrapper.parent, deployment["bundle_id"])
        if (
            config["plugin_bundle_sha256"] != deployment["bundle_id"]
            or config["server_bundle_sha256"] != manifest["server_bundle_sha256"]
            or config["shared_codec_sha256"] != manifest["files"]["shared/codec.py"]
        ):
            raise ValueError("DEPLOYMENT_BUNDLE_MISMATCH")
        value["bundle"] = {
            "path": str(wrapper.parent),
            "sha256": deployment["bundle_id"],
            "profile": bundled_profile(manifest),
        }
        # The installer records custom settings paths in its rollback receipt.
        registration = (
            absolute_path(deployment["registration_path"])
            if deployment.get("registration_path")
            else PUBLIC_PLUGIN_SETTINGS
        )
        if deployment.get("backup_path"):
            backup = loads(absolute_path(deployment["backup_path"]).read_bytes())
            registration = absolute_path(backup["targets"][0]["path"])
        verify_registered_wrapper(registration, wrapper, deployment["wrapper_sha256"])
        value["dispatcher"] = {
            "path": str(wrapper),
            "registered": True,
            "sha256": deployment["wrapper_sha256"],
            "registration_path": str(registration),
        }
        read_secret(config)  # Read existing authority only; never create a key or state directory.
        names = dict.fromkeys(
            (
                "marvelous-designer",
                deployment.get("shadow_name") or "marvelous-designer-v3",
                "marvelous-designer-v3",
            )
        )
        for name in names:
            try:
                process = _codex_command("mcp", "get", name, "--json", check=False)
                configured = loads(process.stdout) if process.returncode == 0 else None
                matches = _matches_deployment(configured, path) or _matches_deployment(
                    configured, deployment_path.resolve()
                )
                value["mcp"][name] = {
                    "exit_code": process.returncode,
                    "matches_deployment": matches,
                    "stderr": process.stderr.strip(),
                }
                if matches and value["active_mcp"] is None:
                    # Apply the same override refusal to the configured process environment.
                    environment = dict(os.environ)
                    environment.update(configured["transport"].get("env") or {})
                    load_bridge_config(sidecar, environ=environment)
                    source = _configured_source(configured, wrapper.parent)
                    source["server_bundle_drift"] = (
                        source["server_bundle_sha256"] != config["server_bundle_sha256"]
                    )
                    value["source"] = source
                    if (
                        source["shared_codec_sha256"] != config["shared_codec_sha256"]
                        or not source["kernel"]["compatible"]
                    ):
                        raise ValueError("KERNEL_WIRE_ABI_DRIFT")
                    value["active_mcp"] = name
            except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
                value["mcp"][name] = {"matches_deployment": False, "error": str(error)}
        value["installation_ready"] = value["active_mcp"] is not None
        if value["active_mcp"] is None:
            value["errors"].append(
                "MATCHING_MCP_RUNTIME_UNAVAILABLE: run doctor with the configured Python "
                "interpreter"
            )
        # Signed receipts identify their live process; stale/PID-reused receipts fail closed.
        # Do not use bridge.session(), which may recover/bootstrap the native host.
        for receipt_path in sorted(sidecar.with_name(sidecar.name + ".bootstrap").glob("*.json")):
            if not receipt_path.stem.isascii() or not receipt_path.stem.isdecimal():
                continue
            pid = int(receipt_path.stem)
            try:
                receipt = bootstrap_probe(
                    sidecar,
                    pid=pid,
                    wrapper_path=wrapper,
                    bundle_id=deployment["bundle_id"],
                    expected_wrapper_sha256=deployment["wrapper_sha256"],
                )
                value["bootstrap"].append(
                    {
                        "pid": pid,
                        "authenticated": True,
                        "instance": receipt["instance"],
                        "md_build": receipt["md_build"],
                        "observed_at": receipt["observed_at"],
                    }
                )
            except (OSError, ValueError, KeyError, TypeError) as error:
                value["bootstrap"].append({"pid": pid, "authenticated": False, "error": str(error)})
        value["operational_ready"] = value["installation_ready"] and any(
            row["authenticated"] for row in value["bootstrap"]
        )
        if not any(row["authenticated"] for row in value["bootstrap"]):
            value["errors"].append("AUTHENTICATED_BOOTSTRAP_UNAVAILABLE")
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError) as error:
        value["errors"].append(str(error))
    return value


def report(deployment_path: Path | None = None) -> dict[str, Any]:
    if deployment_path is not None:
        return _deployment_report(Path(deployment_path))
    from .bootstrap import create_windows_runtime
    from .engine import Engine
    from .marshalling import audit_marshalling_contract

    engine = Engine(create_windows_runtime())
    try:
        status = engine.status(details=True)
        coverage = engine.registry.coverage()
    finally:
        engine.close()
    verification = read_json(VERIFICATION_PATH, {}) or {}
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

    def is_v2_server(configured: dict[str, Any]) -> bool:
        transport = configured.get("transport", {})
        command = transport.get("command")
        return (
            configured.get("enabled") is not False
            and transport.get("type") in {None, "stdio"}
            and isinstance(command, str)
            and Path(command).is_absolute()
            and Path(command).resolve() == Path(sys.executable).resolve()
            and transport.get("args")
            in (["-m", "marvd_mcp"], ["-m", "marvd_mcp", "--runtime", "authoring"])
        )

    registered = _codex_command("mcp", "list", "--json", check=False)
    entries = json.loads(registered.stdout) if registered.returncode == 0 else []
    names = {row["name"] for row in entries if is_v2_server(row)}
    active_mcp = next(
        (
            name
            for name in ("marvelous-designer", "marvelous-designer-v2", *sorted(names))
            if name in names
        ),
        None,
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
    parser = argparse.ArgumentParser(description="Inspect MarvD MCP installation and evidence")
    parser.add_argument(
        "--deployment", type=Path, help="installed v3 deployment receipt; omit for legacy v2"
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="fail until every local capability is live verified",
    )
    args = parser.parse_args()
    value = report(args.deployment)
    print(json.dumps(value, ensure_ascii=False, indent=2, default=str))
    ready = value["strict_coverage_ready"] if args.strict else value["operational_ready"]
    raise SystemExit(0 if ready else 1)


if __name__ == "__main__":
    main()
