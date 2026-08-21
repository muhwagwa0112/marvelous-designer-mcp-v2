from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .atomic import atomic_write_bytes, atomic_write_json, read_json, sha256_file
from .config import (
    BACKUPS_DIR,
    DISPATCHER_PATH,
    PLUGIN_TITLE,
    PUBLIC_PLUGIN_SETTINGS,
    SECRET_PATH,
    ensure_state_dirs,
)
from .security import load_or_create_secret, restrict_path_to_current_user

CODEX_CONFIG = Path.home() / ".codex" / "config.toml"
LEGACY_PLUGIN_TITLE = "md_start_listener"


def _codex_command(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    codex = shutil.which("codex") or shutil.which("codex.cmd")
    if not codex:
        raise FileNotFoundError("codex executable was not found on PATH")
    command = [codex, *args]
    if Path(codex).suffix.lower() in {".cmd", ".bat"}:
        command = [os.environ.get("COMSPEC", "cmd.exe"), "/d", "/c", codex, *args]
    return subprocess.run(command, check=check, capture_output=True, text=True, encoding="utf-8")


def _backup(shadow_name: str) -> Path:
    ensure_state_dirs()
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    directory = BACKUPS_DIR / timestamp
    directory.mkdir(parents=True, exist_ok=False)
    plugin_backup = directory / "pluginSettings.json"
    if PUBLIC_PLUGIN_SETTINGS.exists():
        shutil.copy2(PUBLIC_PLUGIN_SETTINGS, plugin_backup)
    current_shadow = _codex_command("mcp", "get", shadow_name, "--json", check=False)
    current_legacy = _codex_command("mcp", "get", "marvelous-designer", "--json", check=False)
    manifest = {
        "created_at": datetime.now(UTC).isoformat(),
        "shadow_name": shadow_name,
        "plugin_settings_path": str(PUBLIC_PLUGIN_SETTINGS),
        "plugin_backup": str(plugin_backup) if plugin_backup.exists() else None,
        "plugin_settings_sha256": (
            sha256_file(PUBLIC_PLUGIN_SETTINGS) if PUBLIC_PLUGIN_SETTINGS.exists() else None
        ),
        "shadow_before": (
            json.loads(current_shadow.stdout) if current_shadow.returncode == 0 else None
        ),
        "legacy_before": (
            json.loads(current_legacy.stdout) if current_legacy.returncode == 0 else None
        ),
    }
    atomic_write_json(directory / "manifest.json", manifest)
    return directory


def _register_plugin() -> dict[str, Any]:
    if not DISPATCHER_PATH.is_file():
        raise FileNotFoundError(DISPATCHER_PATH)
    settings = read_json(PUBLIC_PLUGIN_SETTINGS, {"plugins": [], "version": 2}) or {
        "plugins": [],
        "version": 2,
    }
    plugins = settings.setdefault("plugins", [])
    existing = next((item for item in plugins if item.get("m_PlugInTitle") == PLUGIN_TITLE), None)
    source = DISPATCHER_PATH.as_posix()
    if existing:
        if existing.get("m_SourcePath") != source:
            raise RuntimeError(
                f"{PLUGIN_TITLE!r} is already registered from another path: "
                f"{existing.get('m_SourcePath')}"
            )
        return existing
    menu_tree = "플러그인 / 플러그인"
    if plugins and plugins[0].get("m_BaseMenuTreeByObjectName"):
        menu_tree = plugins[0]["m_BaseMenuTreeByObjectName"]
    entry = {
        "m_AddingPositionIndex": 1,
        "m_BaseMenuTreeByObjectName": menu_tree,
        "m_PlugInFileName": source,
        "m_PlugInIconFileName": "",
        "m_PlugInTitle": PLUGIN_TITLE,
        "m_SourcePath": source,
        "m_SourceType": "script",
    }
    plugins.append(entry)
    atomic_write_json(PUBLIC_PLUGIN_SETTINGS, settings)
    return entry


def _register_codex(shadow_name: str) -> dict[str, Any]:
    existing = _codex_command("mcp", "get", shadow_name, "--json", check=False)
    python = str(Path(sys.executable).resolve())
    if existing.returncode == 0:
        current = json.loads(existing.stdout)
        transport = current.get("transport", {})
        if transport.get("command") == python and transport.get("args") == ["-m", "marvd_mcp"]:
            return current
        raise RuntimeError(f"MCP server {shadow_name!r} already exists with a different command")
    _codex_command("mcp", "add", shadow_name, "--", python, "-m", "marvd_mcp")
    configured = _codex_command("mcp", "get", shadow_name, "--json")
    return json.loads(configured.stdout)


def install(shadow_name: str) -> dict[str, Any]:
    existing_shadow = _codex_command("mcp", "get", shadow_name, "--json", check=False)
    current_settings = read_json(PUBLIC_PLUGIN_SETTINGS, {}) or {}
    plugin_entry = next(
        (
            item
            for item in current_settings.get("plugins", [])
            if item.get("m_PlugInTitle") == PLUGIN_TITLE
        ),
        None,
    )
    expected_python = str(Path(sys.executable).resolve())
    shadow_matches = False
    shadow_value = None
    if existing_shadow.returncode == 0:
        shadow_value = json.loads(existing_shadow.stdout)
        transport = shadow_value.get("transport", {})
        shadow_matches = transport.get("command") == expected_python and transport.get("args") == [
            "-m",
            "marvd_mcp",
        ]
    plugin_matches = bool(
        plugin_entry and plugin_entry.get("m_SourcePath") == DISPATCHER_PATH.as_posix()
    )
    if shadow_matches and plugin_matches:
        secret = load_or_create_secret()
        restrict_path_to_current_user(SECRET_PATH)
        backups = sorted(path for path in BACKUPS_DIR.glob("*") if path.is_dir())
        return {
            "already_installed": True,
            "backup": str(backups[-1]) if backups else None,
            "plugin": plugin_entry,
            "codex": shadow_value,
            "secret_path": str(SECRET_PATH),
            "secret_length": len(secret),
        }
    backup = _backup(shadow_name)
    secret = load_or_create_secret()
    if len(secret) < 32:
        raise RuntimeError("Generated IPC secret is invalid")
    restrict_path_to_current_user(SECRET_PATH)
    plugin = _register_plugin()
    codex = _register_codex(shadow_name)
    result = {
        "backup": str(backup),
        "plugin": plugin,
        "codex": codex,
        "secret_path": str(SECRET_PATH),
    }
    atomic_write_json(backup / "install-result.json", result)
    return result


def _without_legacy_plugin(settings: dict[str, Any]) -> dict[str, Any]:
    filtered = dict(settings)
    filtered["plugins"] = [
        item
        for item in settings.get("plugins", [])
        if item.get("m_PlugInTitle") != LEGACY_PLUGIN_TITLE
        and "vendor_imports/marvelous-designer-mcp" not in str(item.get("m_SourcePath", ""))
    ]
    return filtered


def cutover(shadow_name: str = "marvelous-designer-v2") -> dict[str, Any]:
    expected_python = str(Path(sys.executable).resolve())
    current_main = _codex_command("mcp", "get", "marvelous-designer", "--json", check=False)
    current_shadow = _codex_command("mcp", "get", shadow_name, "--json", check=False)
    settings = read_json(PUBLIC_PLUGIN_SETTINGS, {}) or {}
    main_value = json.loads(current_main.stdout) if current_main.returncode == 0 else None
    main_transport = (main_value or {}).get("transport", {})
    main_matches = main_transport.get("command") == expected_python and main_transport.get(
        "args"
    ) == [
        "-m",
        "marvd_mcp",
    ]
    legacy_plugin_present = any(
        item.get("m_PlugInTitle") == LEGACY_PLUGIN_TITLE for item in settings.get("plugins", [])
    )
    if main_matches and current_shadow.returncode != 0 and not legacy_plugin_present:
        backups = sorted(path for path in BACKUPS_DIR.glob("*-cutover") if path.is_dir())
        return {
            "already_cutover": True,
            "backup": str(backups[-1]) if backups else None,
            "main": main_value,
        }

    ensure_state_dirs()
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ-cutover")
    backup = BACKUPS_DIR / timestamp
    backup.mkdir(parents=True, exist_ok=False)
    config_backup = backup / "config.toml"
    plugin_backup = backup / "pluginSettings.json"
    shutil.copy2(CODEX_CONFIG, config_backup)
    shutil.copy2(PUBLIC_PLUGIN_SETTINGS, plugin_backup)
    manifest = {
        "mode": "cutover",
        "created_at": datetime.now(UTC).isoformat(),
        "shadow_name": shadow_name,
        "codex_config_path": str(CODEX_CONFIG),
        "codex_config_backup": str(config_backup),
        "codex_config_pre_sha256": sha256_file(CODEX_CONFIG),
        "plugin_settings_path": str(PUBLIC_PLUGIN_SETTINGS),
        "plugin_backup": str(plugin_backup),
        "plugin_pre_sha256": sha256_file(PUBLIC_PLUGIN_SETTINGS),
        "main_before": main_value,
        "shadow_before": (
            json.loads(current_shadow.stdout) if current_shadow.returncode == 0 else None
        ),
    }
    atomic_write_json(backup / "manifest.json", manifest)
    try:
        _codex_command("mcp", "remove", "marvelous-designer", check=False)
        _codex_command(
            "mcp",
            "add",
            "marvelous-designer",
            "--",
            expected_python,
            "-m",
            "marvd_mcp",
        )
        _codex_command("mcp", "remove", shadow_name, check=False)
        atomic_write_json(PUBLIC_PLUGIN_SETTINGS, _without_legacy_plugin(settings))
    except Exception:
        atomic_write_bytes(CODEX_CONFIG, config_backup.read_bytes())
        atomic_write_bytes(PUBLIC_PLUGIN_SETTINGS, plugin_backup.read_bytes())
        raise

    manifest.update(
        {
            "codex_config_post_sha256": sha256_file(CODEX_CONFIG),
            "plugin_post_sha256": sha256_file(PUBLIC_PLUGIN_SETTINGS),
        }
    )
    atomic_write_json(backup / "manifest.json", manifest)
    configured = json.loads(_codex_command("mcp", "get", "marvelous-designer", "--json").stdout)
    return {
        "cutover": True,
        "backup": str(backup),
        "main": configured,
        "shadow_removed": _codex_command(
            "mcp", "get", shadow_name, "--json", check=False
        ).returncode
        != 0,
        "legacy_plugin_removed": not any(
            item.get("m_PlugInTitle") == LEGACY_PLUGIN_TITLE
            for item in read_json(PUBLIC_PLUGIN_SETTINGS, {}).get("plugins", [])
        ),
    }


def rollback(backup: Path | None = None) -> dict[str, Any]:
    if backup is None:
        candidates = sorted(path for path in BACKUPS_DIR.iterdir() if path.is_dir())
        if not candidates:
            raise FileNotFoundError("No MarvD MCP backup is available")
        backup = candidates[-1]
    manifest = read_json(backup / "manifest.json")
    if not isinstance(manifest, dict):
        raise ValueError(f"Invalid backup manifest: {backup}")
    if manifest.get("mode") == "cutover":
        expected_config_hash = manifest.get("codex_config_post_sha256")
        expected_plugin_hash = manifest.get("plugin_post_sha256")
        if sha256_file(CODEX_CONFIG) != expected_config_hash:
            raise RuntimeError("Codex config changed after cutover; refusing broad rollback")
        if sha256_file(PUBLIC_PLUGIN_SETTINGS) != expected_plugin_hash:
            raise RuntimeError("Plugin settings changed after cutover; refusing broad rollback")
        config_backup = Path(manifest["codex_config_backup"])
        plugin_backup = Path(manifest["plugin_backup"])
        atomic_write_bytes(CODEX_CONFIG, config_backup.read_bytes())
        atomic_write_bytes(PUBLIC_PLUGIN_SETTINGS, plugin_backup.read_bytes())
        return {"restored_from": str(backup), "mode": "cutover"}
    plugin_backup = manifest.get("plugin_backup")
    if plugin_backup and Path(plugin_backup).is_file():
        atomic_write_bytes(PUBLIC_PLUGIN_SETTINGS, Path(plugin_backup).read_bytes())
    shadow_name = str(manifest["shadow_name"])
    if manifest.get("shadow_before") is None:
        _codex_command("mcp", "remove", shadow_name, check=False)
    else:
        raise RuntimeError(
            "The shadow MCP existed before installation; automatic restoration "
            "is intentionally refused"
        )
    return {"restored_from": str(backup), "shadow_name": shadow_name}


def main() -> None:
    parser = argparse.ArgumentParser(description="Install MarvD MCP v2 beside the legacy server")
    parser.add_argument("--shadow-name", default="marvelous-designer-v2")
    parser.add_argument("--rollback", action="store_true")
    parser.add_argument("--cutover", action="store_true")
    parser.add_argument("--backup", type=Path)
    args = parser.parse_args()
    if args.rollback and args.cutover:
        parser.error("--rollback and --cutover are mutually exclusive")
    if args.rollback:
        result = rollback(args.backup)
    elif args.cutover:
        result = cutover(args.shadow_name)
    else:
        result = install(args.shadow_name)
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
