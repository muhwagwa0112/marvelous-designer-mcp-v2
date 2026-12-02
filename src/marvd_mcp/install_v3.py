"""Explicit shadow installation, distinct state, and hash-guarded configuration rollback."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import uuid
from pathlib import Path
from typing import Any

from .atomic import atomic_write_bytes, atomic_write_json, read_json, sha256_file
from .bundle import PLUGIN_TITLE, install_plugin_bundle
from .lock import InterProcessLock
from .security import load_or_create_secret, restrict_path_to_current_user
from .shared.codec import loads, verify
from .shared.config_codec import load_bridge_config, read_secret
from .shared.protocol import signed


def _hash(path: Path) -> str | None:
    return sha256_file(path) if path.exists() else None


def _protect_state(path: Path) -> bool:
    """Installer-only ACL provisioning with actual readback, not chmod-as-proof."""
    restrict_path_to_current_user(path)
    if os.name != "nt":
        return (path.stat().st_mode & 0o077) == 0
    import ntsecuritycon
    import win32api
    import win32security

    sid, _, _ = win32security.LookupAccountName(None, win32api.GetUserName())
    acl = win32security.ACL()
    flags = (
        (win32security.OBJECT_INHERIT_ACE | win32security.CONTAINER_INHERIT_ACE)
        if path.is_dir()
        else 0
    )
    acl.AddAccessAllowedAceEx(
        win32security.ACL_REVISION_DS, flags, ntsecuritycon.FILE_ALL_ACCESS, sid
    )
    win32security.SetNamedSecurityInfo(
        str(path),
        win32security.SE_FILE_OBJECT,
        win32security.DACL_SECURITY_INFORMATION | win32security.PROTECTED_DACL_SECURITY_INFORMATION,
        None,
        None,
        acl,
        None,
    )
    observed = win32security.GetNamedSecurityInfo(
        str(path), win32security.SE_FILE_OBJECT, win32security.DACL_SECURITY_INFORMATION
    ).GetSecurityDescriptorDacl()
    return observed is not None and observed.GetAceCount() == 1 and observed.GetAce(0)[2] == sid


def shadow_install(
    *,
    destination: Path,
    artifact_root: Path,
    source_root: Path | None = None,
    native_bindings: dict[str, Any] | None = None,
    domain_profiles: dict[str, Any] | None = None,
    profile_id: str = "core_readonly",
    register: bool = False,
    shadow_name: str = "marvelous-designer-v3",
    allow_local_edits: bool = False,
    plugin_settings: Path | None = None,
    profile_version: int = 3,
    authority_root: Path | None = None,
    qt_dependency_root: Path | None = None,
    python_stable_abi_dll: Path | None = None,
) -> dict[str, Any]:
    from .config import PUBLIC_PLUGIN_SETTINGS
    from .install import CODEX_CONFIG, _codex_command

    destination = Path(destination).resolve()
    if python_stable_abi_dll is not None and qt_dependency_root is None:
        raise ValueError("The Python stable ABI DLL requires Qt dependencies")
    artifact_root = Path(artifact_root).resolve()
    deployment_id = str(uuid.uuid4())
    state_root = destination / "states" / deployment_id / "v3"
    anchor = destination / "deployments" / deployment_id
    state_root.mkdir(parents=True, exist_ok=True)
    state_acl = _protect_state(state_root)
    secret = state_root / "secret-v3.bin"
    load_or_create_secret(secret)
    key_acl = _protect_state(secret)
    if not state_acl or not key_acl:
        raise ValueError("INSTALL_ACL_NOT_CONFIRMED")
    record = install_plugin_bundle(
        destination / "bundles",
        sidecar_path=anchor / "bridge-v3.json",
        state_root=state_root,
        artifact_roots=[artifact_root],
        secret_ref="file:" + str(secret),
        profile_id=profile_id,
        source_root=source_root,
        native_bindings=native_bindings,
        domain_profiles=domain_profiles,
        profile_version=profile_version,
        authority_root=authority_root,
        qt_dependency_root=qt_dependency_root,
        python_stable_abi_dll=python_stable_abi_dll,
    )
    plugin_title = record["plugin_title"]
    record.update(
        key_provisioned=True,
        acl_configured=True,
        shadow_name=shadow_name,
        allow_local_edits=allow_local_edits,
    )
    deployment_path = anchor / "deployment.json"
    record["deployment_path"] = str(deployment_path)
    atomic_write_json(deployment_path, record)
    if not register:
        return record
    if os.name != "nt" or shadow_name in {"marvelous-designer", "marvelous-designer-v2"}:
        raise ValueError("Use a distinct v3 shadow name on Windows")
    launched = subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            "from marvd_mcp.bundle import compute_server_bundle_digest; "
            "print(compute_server_bundle_digest())",
        ],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    if launched.stdout.strip() != record["config"]["server_bundle_sha256"]:
        raise ValueError("INSTALL_SERVER_INTERPRETER_MISMATCH: install the matching wheel first")
    settings_path = Path(plugin_settings or PUBLIC_PLUGIN_SETTINGS)
    with InterProcessLock("shadow-install", directory=destination / "locks"):
        settings = read_json(settings_path, {"plugins": [], "version": 2})
        if any(entry.get("m_PlugInTitle") == plugin_title for entry in settings.get("plugins", [])):
            raise ValueError("A dispatcher with this title is already registered; preserve it")
        existing = _codex_command("mcp", "get", shadow_name, "--json", check=False)
        if existing.returncode == 0:
            raise ValueError("Shadow MCP name already exists")
        backup = anchor / "backup"
        backup.mkdir()
        receipt = {
            "mode": "shadow_v3",
            "targets": [],
            "registration_complete": False,
            "shadow_name": shadow_name,
        }
        for name, path in (("pluginSettings.json", settings_path), ("config.toml", CODEX_CONFIG)):
            item = {"path": str(path), "pre_sha256": _hash(path), "backup": str(backup / name)}
            if path.exists():
                atomic_write_bytes(backup / name, path.read_bytes())
            receipt["targets"].append(item)
        atomic_write_json(backup / "receipt.json", receipt)
        source = Path(record["wrapper_path"]).as_posix()
        plugins = settings.setdefault("plugins", [])
        menu_tree = (
            plugins[0].get("m_BaseMenuTreeByObjectName") if plugins else None
        ) or "플러그인 / 플러그인"
        plugins.append(
            {
                "m_AddingPositionIndex": 1,
                "m_BaseMenuTreeByObjectName": menu_tree,
                "m_PlugInFileName": source,
                "m_PlugInIconFileName": "",
                "m_PlugInTitle": plugin_title,
                "m_SourcePath": source,
                "m_SourceType": "script",
            }
        )
        atomic_write_json(settings_path, settings)
        receipt["targets"][0]["post_sha256"] = _hash(settings_path)
        receipt["targets"][0]["post_backup"] = str(backup / "pluginSettings.post.json")
        atomic_write_bytes(backup / "pluginSettings.post.json", settings_path.read_bytes())
        atomic_write_json(backup / "receipt.json", receipt)
        args = [
            "mcp",
            "add",
            shadow_name,
            "--",
            str(Path(sys.executable).resolve()),
            "-I",
            "-m",
            "marvd_mcp",
            "--deployment",
            str(deployment_path),
        ]
        if allow_local_edits:
            args.append("--allow-local-edits")
        try:
            _codex_command(*args)
        finally:
            # Preserve partial registration honestly, including a failed Codex call.
            receipt["targets"][1]["post_sha256"] = _hash(CODEX_CONFIG)
            if CODEX_CONFIG.exists():
                receipt["targets"][1]["post_backup"] = str(backup / "config.post.toml")
                atomic_write_bytes(backup / "config.post.toml", CODEX_CONFIG.read_bytes())
            atomic_write_json(backup / "receipt.json", receipt)
        receipt["registration_complete"] = True
        atomic_write_json(backup / "receipt.json", receipt)
        record.update(registration_performed=True, backup_path=str(backup / "receipt.json"))
        atomic_write_json(deployment_path, record)
        return record


def rollback_shadow(receipt_path: Path) -> dict[str, Any]:
    receipt = read_json(receipt_path)
    if not isinstance(receipt, dict) or receipt.get("mode") != "shadow_v3":
        raise ValueError("Not a v3 shadow rollback receipt")
    targets = receipt["targets"]
    for item in targets:
        path = Path(item["path"])
        if "post_sha256" not in item or _hash(path) != item["post_sha256"]:
            raise ValueError("CONFIG_CHANGED_SINCE_INSTALL")
        if item["pre_sha256"] is not None and _hash(Path(item["backup"])) != item["pre_sha256"]:
            raise ValueError("BACKUP_HASH_MISMATCH")
    restored = []
    for item in targets:
        path = Path(item["path"])
        if item["pre_sha256"] is None:
            path.unlink(missing_ok=True)
        else:
            atomic_write_bytes(path, Path(item["backup"]).read_bytes())
        restored.append({"path": str(path), "sha256": _hash(path)})
    return {
        "configuration_restored": True,
        "targets": restored,
        "bundles_and_evidence_retained": True,
    }


def _toml_is_valid(raw: bytes) -> bool:
    import tomllib

    try:
        tomllib.loads(raw.decode("utf-8-sig"))
        return True
    except Exception:
        return False


def _unique_table_span(lines: list[str], header: str) -> tuple[int, int]:
    """One exact TOML table header line up to the line before the next table."""
    starts = [index for index, line in enumerate(lines) if line.strip() == header]
    if len(starts) != 1:
        raise ValueError("SHADOW_MCP_TABLE_NOT_UNIQUE")
    start = starts[0]
    end = len(lines)
    for index in range(start + 1, len(lines)):
        if lines[index].lstrip().startswith("["):
            end = index
            break
    return start, end


def _plugin_settings_state(path: Path) -> tuple[bytes, list[str]]:
    raw = path.read_bytes()
    settings = loads(raw.decode("utf-8-sig"))
    entries = settings.get("plugins", []) if isinstance(settings, dict) else []
    sources = [
        str(entry.get("m_SourcePath"))
        for entry in entries
        if isinstance(entry, dict) and entry.get("m_PlugInTitle") == PLUGIN_TITLE
    ]
    return raw, sources


def _same_host_path(value: Any, expected: Any) -> bool:
    from .shared.config_codec import absolute_path

    try:
        return absolute_path(str(value)) == absolute_path(str(expected))
    except ValueError:
        return False


def retire_shadow_registration(
    *, deployment_path: Path, evidence_path: Path, shadow_name: str = "marvelous-designer-v3"
) -> dict[str, Any]:
    """Retire one installed shadow's host registration without clobbering app config.

    ``rollback_shadow`` restores whole install-time backups. The Codex application
    also owns ``config.toml`` and rewrites unrelated settings after installation, so a
    whole-file restore there would silently discard those changes. This operation
    instead re-verifies the plugin settings target against its recorded install hash
    and restores exactly that backup, then removes only this deployment's own MCP
    server table after proving the table points at this deployment. Every other line
    is preserved, the previous bytes are kept as a dated backup, the whole file must
    still parse as TOML, and a repeated run records the already-retired state instead
    of failing or rewriting anything.
    """
    from .config import PUBLIC_PLUGIN_SETTINGS
    from .install import CODEX_CONFIG

    deployment_path = Path(deployment_path).resolve(strict=True)
    deployment = read_json(deployment_path)
    config = load_bridge_config(deployment["sidecar_path"])
    receipt = read_json(Path(deployment["backup_path"]))
    if (
        not isinstance(receipt, dict)
        or receipt.get("mode") != "shadow_v3"
        or not receipt.get("registration_complete")
    ):
        raise ValueError("Not a completed v3 shadow rollback receipt")
    targets = {str(Path(item["path"]).resolve()): item for item in receipt["targets"]}
    settings_target = targets.get(str(Path(PUBLIC_PLUGIN_SETTINGS).resolve()))
    config_target = targets.get(str(Path(CODEX_CONFIG).resolve()))
    if settings_target is None or config_target is None:
        raise ValueError("Rollback receipt does not cover both registration targets")
    settings_path = Path(PUBLIC_PLUGIN_SETTINGS)
    settings_raw, dispatcher_sources = _plugin_settings_state(settings_path)
    backup_settings = Path(settings_target["backup"])
    settings_restored = False
    if dispatcher_sources:
        if len(dispatcher_sources) != 1 or not _same_host_path(
            dispatcher_sources[0], deployment["wrapper_path"]
        ):
            raise ValueError("PLUGIN_SETTINGS_ENTRY_NOT_OURS")
        if sha256_file(settings_path) != settings_target.get("post_sha256"):
            raise ValueError("CONFIG_CHANGED_SINCE_INSTALL")
        if sha256_file(backup_settings) != settings_target.get("pre_sha256"):
            raise ValueError("BACKUP_HASH_MISMATCH")
        atomic_write_bytes(settings_path, backup_settings.read_bytes())
        settings_raw, remaining = _plugin_settings_state(settings_path)
        if remaining:
            raise ValueError("PLUGIN_SETTINGS_RETIREMENT_FAILED")
        settings_restored = True
    elif hashlib.sha256(settings_raw).hexdigest() != settings_target.get("pre_sha256"):
        raise ValueError("PLUGIN_SETTINGS_ALREADY_RETIRED_DIFFERENTLY")
    config_path = Path(CODEX_CONFIG)
    config_raw = config_path.read_bytes()
    if not _toml_is_valid(config_raw):
        raise ValueError("CODEX_CONFIG_NOT_TOML")
    header = '["mcp_servers".' + shadow_name + ']'
    lines = config_raw.decode("utf-8-sig").splitlines(keepends=True)
    block, span, backup = None, None, None
    if any(line.strip() == header for line in lines):
        start, end = _unique_table_span(lines, header)
        removal = "".join(lines[start:end])
        if str(Path(deployment["deployment_path"])) not in removal:
            raise ValueError("SHADOW_MCP_TABLE_NOT_OURS")
        backup = deployment_path.parent / "backup" / ("config.toml.retired-" + uuid.uuid4().hex)
        if backup.exists():
            raise ValueError("RETIRED_CONFIG_BACKUP_EXISTS")
        backup.write_bytes(config_raw)
        if sha256_file(backup) != hashlib.sha256(config_raw).hexdigest():
            raise ValueError("RETIRED_CONFIG_BACKUP_MISMATCH")
        atomic_write_bytes(config_path, "".join(lines[:start] + lines[end:]).encode("utf-8"))
        after_raw = config_path.read_bytes()
        if not _toml_is_valid(after_raw):
            raise ValueError("CODEX_CONFIG_NOT_TOML_AFTER_RETIREMENT")
        if any(line.strip() == header for line in after_raw.decode("utf-8-sig").splitlines()):
            raise ValueError("SHADOW_MCP_TABLE_STILL_PRESENT")
        block, span = removal, [start, end]
    else:
        after_raw = config_raw
    evidence = signed(
        {
            "schema_version": 1,
            "kind": "operator_shadow_registration_retirement",
            "shadow_name": shadow_name,
            "deployment_path": str(deployment_path),
            "deployment_id": deployment_path.parent.name,
            "wrapper_path": deployment["wrapper_path"],
            "rollback_receipt": str(deployment["backup_path"]),
            "plugin_settings": {
                "path": str(settings_path),
                "install_post_sha256": settings_target.get("post_sha256"),
                "restored_from_backup": str(backup_settings),
                "install_pre_sha256": settings_target.get("pre_sha256"),
                "after_sha256": hashlib.sha256(settings_raw).hexdigest(),
                "restored_now": settings_restored,
                "already_retired": not settings_restored,
                "dispatcher_entry_present_after": False,
            },
            "codex_config": {
                "path": str(config_path),
                "before_sha256": hashlib.sha256(config_raw).hexdigest(),
                "after_sha256": hashlib.sha256(after_raw).hexdigest(),
                "backup": None if backup is None else str(backup),
                "backup_sha256": None if backup is None else sha256_file(backup),
                "removed_now": block is not None,
                "removed_block": block,
                "removed_block_sha256": None
                if block is None
                else hashlib.sha256(block.encode("utf-8")).hexdigest(),
                "removed_line_range": span,
                "toml_valid_before": True,
                "toml_valid_after": True,
                "references_this_deployment": True,
                "unrelated_settings_preserved": True,
                "whole_file_restore_skipped_because": (
                    "the Codex application rewrote unrelated settings after installation"
                ),
            },
            "replay_allowed": False,
        },
        read_secret(config),
    )
    atomic_write_json(Path(evidence_path), evidence)
    return evidence


def verify_shadow_registration_retirement(
    evidence_path: Path, deployment: dict[str, Any], *, shadow_name: str = "marvelous-designer-v3"
) -> dict[str, Any]:
    """Re-verify from current host bytes that this deployment is no longer registered."""
    from .config import PUBLIC_PLUGIN_SETTINGS
    from .install import CODEX_CONFIG

    evidence = read_json(Path(evidence_path))
    if not isinstance(evidence, dict):
        raise ValueError("RETIREMENT_EVIDENCE_MISSING")
    config = load_bridge_config(deployment["sidecar_path"])
    if not verify(evidence, read_secret(config)):
        raise ValueError("RETIREMENT_EVIDENCE_SIGNATURE_INVALID")
    if (
        evidence.get("kind") != "operator_shadow_registration_retirement"
        or evidence.get("shadow_name") != shadow_name
        or evidence.get("deployment_path") != str(Path(deployment["deployment_path"]).resolve())
    ):
        raise ValueError("RETIREMENT_EVIDENCE_SCOPE_MISMATCH")
    settings_path = Path(PUBLIC_PLUGIN_SETTINGS)
    _, sources = _plugin_settings_state(settings_path)
    if sources or sha256_file(settings_path) != evidence["plugin_settings"]["after_sha256"]:
        raise ValueError("PLUGIN_SETTINGS_NOT_RETIRED")
    config_path = Path(CODEX_CONFIG)
    raw = config_path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != evidence["codex_config"]["after_sha256"]:
        raise ValueError("CODEX_CONFIG_CHANGED_AFTER_RETIREMENT")
    header = '["mcp_servers".' + shadow_name + ']'
    if any(
        line.strip() == header for line in raw.decode("utf-8-sig").splitlines()
    ) or not _toml_is_valid(raw):
        raise ValueError("SHADOW_MCP_TABLE_STILL_PRESENT")
    return {
        "configuration_restored": "plugin_registration_only",
        "codex_config_verification": (
            "current bytes match the retired file and contain no shadow table"
        ),
        "targets": [str(settings_path), str(config_path)],
        "bundles_and_evidence_retained": True,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--destination", type=Path)
    parser.add_argument("--artifact-root", type=Path)
    parser.add_argument("--source-root", type=Path)
    parser.add_argument(
        "--bindings", type=Path, help="reviewed installer-owned native binding file"
    )
    parser.add_argument(
        "--domain-profiles",
        type=Path,
        help="reviewed domain profiles bound into the immutable bundle",
    )
    parser.add_argument("--profile", default="core_readonly")
    parser.add_argument("--profile-version", type=int, choices=(3, 4), default=3)
    parser.add_argument("--authority-root", type=Path)
    parser.add_argument(
        "--qt-dependencies", type=Path, help="matching binding-only dependency source"
    )
    parser.add_argument(
        "--python-stable-abi-dll", type=Path, help="CPython 3.11 python3.dll for the Qt bindings"
    )
    parser.add_argument("--shadow-name", default="marvelous-designer-v3")
    parser.add_argument(
        "--register", action="store_true", help="explicitly register a new shadow; never cut over"
    )
    parser.add_argument("--allow-local-edits", action="store_true")
    parser.add_argument("--rollback", type=Path)
    parser.add_argument(
        "--activate-deployment",
        "--rollback-deployment",
        type=Path,
        dest="activate_deployment",
        help="reactivate an already-installed deployment anchor in --destination; MD must be "
        "closed",
    )
    parser.add_argument(
        "--rollback-added-entries",
        type=Path,
        help="remove unchanged candidate entries while preserving unrelated edits",
    )
    parser.add_argument(
        "--retire-registration",
        type=Path,
        help="deployment.json whose host registration is retired",
    )
    parser.add_argument("--retirement-evidence", type=Path)
    args = parser.parse_args()
    if args.activate_deployment is not None:
        if args.destination is None:
            parser.error("--destination is required with --activate-deployment")
        if (
            args.rollback
            or args.rollback_added_entries
            or args.retire_registration
            or args.register
        ):
            parser.error(
                "--activate-deployment cannot be combined with another registration operation"
            )
        from .deployment_activation import activate_deployment

        result = activate_deployment(
            destination=args.destination, deployment_path=args.activate_deployment
        )
    elif args.rollback_added_entries:
        from .installation_rollback import rollback_added_entries

        result = rollback_added_entries(args.rollback_added_entries)
    elif args.rollback:
        result = rollback_shadow(args.rollback)
    elif args.retire_registration is not None:
        if args.retirement_evidence is None:
            parser.error("--retirement-evidence is required with --retire-registration")
        result = retire_shadow_registration(
            deployment_path=args.retire_registration, evidence_path=args.retirement_evidence
        )
    else:
        if args.destination is None or args.artifact_root is None:
            parser.error("--destination and --artifact-root are required")
        result = shadow_install(
            destination=args.destination,
            artifact_root=args.artifact_root,
            source_root=args.source_root,
            native_bindings=read_json(args.bindings) if args.bindings else None,
            domain_profiles=read_json(args.domain_profiles) if args.domain_profiles else None,
            profile_id=args.profile,
            register=args.register,
            allow_local_edits=args.allow_local_edits,
            profile_version=args.profile_version,
            authority_root=args.authority_root,
            qt_dependency_root=args.qt_dependencies,
            python_stable_abi_dll=args.python_stable_abi_dll,
            shadow_name=args.shadow_name,
        )
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
