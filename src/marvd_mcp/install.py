from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tomllib
from datetime import UTC, date, datetime, time
from pathlib import Path
from typing import Any

from .atomic import atomic_write_bytes, atomic_write_json, read_json, sha256_file
from .config import (
    BACKUPS_DIR,
    DISPATCHER_PATH,
    LOCAL_APP_DATA,
    PLUGIN_TITLE,
    PUBLIC_PLUGIN_SETTINGS,
    SECRET_PATH,
    STATE_ROOT,
    ensure_state_dirs,
)
from .security import load_or_create_secret, restrict_path_to_current_user

CODEX_CONFIG = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex")) / "config.toml"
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


def _register_plugin(*, replace_existing: bool = False) -> dict[str, Any]:
    if not DISPATCHER_PATH.is_file():
        raise FileNotFoundError(DISPATCHER_PATH)
    settings = (
        json.loads(PUBLIC_PLUGIN_SETTINGS.read_text(encoding="utf-8-sig"))
        if PUBLIC_PLUGIN_SETTINGS.exists()
        else None
    ) or {
        "plugins": [],
        "version": 2,
    }
    plugins = settings.setdefault("plugins", [])
    existing = next((item for item in plugins if item.get("m_PlugInTitle") == PLUGIN_TITLE), None)
    source = DISPATCHER_PATH.as_posix()
    if existing:
        if existing.get("m_SourcePath") != source:
            if not replace_existing:
                raise RuntimeError(
                    f"{PLUGIN_TITLE!r} is already registered from another path: "
                    f"{existing.get('m_SourcePath')}"
                )
            existing.update(m_SourcePath=source, m_PlugInFileName=source, m_SourceType="script")
            atomic_write_json(PUBLIC_PLUGIN_SETTINGS, settings)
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


def _toml_value(value: Any) -> str:
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, list):
        return "[" + ", ".join(_toml_value(item) for item in value) + "]"
    if isinstance(value, dict):
        return (
            "{ "
            + ", ".join(f"{_toml_value(key)} = {_toml_value(item)}" for key, item in value.items())
            + " }"
        )
    raise ValueError(f"Unsupported MCP configuration value: {type(value).__name__}")


def _replace_mcp_table(raw: bytes, name: str, entry: dict[str, Any]) -> bytes:
    """Rewrite only the selected table; consume multiline values as whole statements."""
    text = raw.decode("utf-8-sig")
    newline = "\r\n" if "\r\n" in text else "\n"
    replacement = f"[mcp_servers.{_toml_value(name)}]" + newline
    replacement += "".join(
        f"{_toml_value(key)} = {_toml_value(value)}{newline}" for key, value in entry.items()
    )
    lines = iter(text.splitlines(keepends=True))
    output = []
    selected = False
    inserted = False
    for line in lines:
        statement = line
        if line.strip() and not line.lstrip().startswith("#"):
            while True:
                try:
                    parsed = tomllib.loads(statement)
                    break
                except tomllib.TOMLDecodeError as error:
                    following = next(lines, None)
                    if following is None:
                        raise ValueError(
                            "Cannot safely locate the selected MCP TOML table"
                        ) from error
                    statement += following
            if statement.lstrip().startswith("["):
                path = []
                node = parsed
                while isinstance(node, (dict, list)) and node:
                    if isinstance(node, list):
                        node = node[0]
                    else:
                        key, node = next(iter(node.items()))
                        path.append(key)
                selected = path[:2] == ["mcp_servers", name]
                if selected and not inserted:
                    output.append(replacement)
                    inserted = True
        if not selected:
            output.append(statement)
    result = "".join(output)
    if not inserted:
        result += (newline if result and not result.endswith("\n") else "") + replacement
    expected = tomllib.loads(text)
    expected.setdefault("mcp_servers", {})[name] = entry
    if tomllib.loads(result) != expected:
        raise ValueError(
            "Selected MCP entry must use a dedicated TOML table; configuration unchanged"
        )
    return (b"\xef\xbb\xbf" if raw.startswith(b"\xef\xbb\xbf") else b"") + result.encode("utf-8")


def install_authoring(
    name: str = "marvd",
    *,
    replace_existing: bool = False,
    qt_bundle: Path | None = None,
    qt_bundle_id: str | None = None,
) -> dict[str, Any]:
    """Register ordinary resident authoring without changing candidate registrations."""
    if not name or name.startswith("-"):
        raise ValueError("A nonempty MCP server name that does not start with '-' is required")
    root = (LOCAL_APP_DATA / "MarvD" / "MCP" / "v2").resolve()
    if STATE_ROOT.resolve() != root:
        raise RuntimeError("Authoring installation requires the default MARVD_MCP_STATE root")
    if not DISPATCHER_PATH.is_file():
        raise FileNotFoundError(DISPATCHER_PATH)
    if (qt_bundle is None) != (qt_bundle_id is None):
        raise ValueError("Authoring Qt requires both --qt-bundle and --qt-bundle-id")
    from .shared.ordinary_qt import CONTRACT as QT_CONTRACT
    from .shared.ordinary_qt import FILENAME as QT_FILENAME
    from .shared.ordinary_qt import verify_declaration

    qt_path = root / QT_FILENAME
    qt_bytes = qt_path.read_bytes() if qt_path.exists() else None
    qt_declaration = None
    if qt_bundle is not None:
        qt_declaration = {
            "contract": QT_CONTRACT,
            "runtime_root": str(root),
            "bundle_root": str(qt_bundle.resolve(strict=True)),
            "bundle_id": qt_bundle_id,
            "loader_sha256": sha256_file(Path(__file__).parent / "qt_dependencies.py"),
            "signature": None,
        }
        loader, _ = verify_declaration(qt_declaration, runtime_root=root)
        from .config import MD_EXE
        from .shared.bootstrap import executable_version_resource

        for dll_name in loader.HOST_QT_DLLS:
            if executable_version_resource(MD_EXE.parent / dll_name) != loader.QT_FILE_VERSION:
                raise ValueError("ORDINARY_QT_INSTALL_HOST_DLL_VERSION_MISMATCH:" + dll_name)
    # Pair the standalone dispatcher helper with this server before any config
    # writes. This does not install the separate v3 deployment/profile.
    from .shared.build_qualification import source_contract

    server_registry = Path(__file__).parent / "shared" / "build_qualification.py"
    script_root = DISPATCHER_PATH.resolve().parent
    candidates = (script_root, script_root.parent, script_root.parent / "src" / "marvd_mcp")
    shared = next(
        (base / "shared" for base in candidates if (base / "shared" / "ui_pump.py").is_file()), None
    )
    if (
        shared is None
        or not (shared / "build_qualification.py").is_file()
        or (shared / "build_qualification.py").read_bytes() != server_registry.read_bytes()
    ):
        raise ValueError("INSTALL_BUILD_SOURCE_SERVER_DISPATCHER_MISMATCH")
    # Every shared producer/entry guard participates in the installed source.
    # Matching only the registry could pair new leases with an old native case.
    server_shared = server_registry.parent

    def shared_inventory(directory):
        return {
            path.name: sha256_file(path)
            for path in directory.iterdir()
            if path.suffix == ".py" or path.name == "installed_physical_calibration.json"
        }

    source_modules = shared_inventory(server_shared)
    native_modules = shared_inventory(shared)
    if native_modules != source_modules:
        raise ValueError("INSTALL_SHARED_SOURCE_SERVER_DISPATCHER_MISMATCH")
    if (
        qt_declaration is not None
        and sha256_file(shared.parent / "qt_dependencies.py") != qt_declaration["loader_sha256"]
    ):
        raise ValueError("INSTALL_QT_LOADER_SERVER_DISPATCHER_MISMATCH")
    build_source_pair = {
        "contract": source_contract(),
        "registry_module_sha256": sha256_file(server_registry),
        "dispatcher_sha256": sha256_file(DISPATCHER_PATH),
        "shared_modules_sha256": source_modules,
        "installed_runtime": "ordinary_authoring",
        "v3_deployment_configured": False,
    }
    config_bytes = CODEX_CONFIG.read_bytes() if CODEX_CONFIG.exists() else None
    config = tomllib.loads(config_bytes.decode("utf-8-sig")) if config_bytes is not None else {}
    existing = config.get("mcp_servers", {}).get(name)
    python = str(Path(sys.executable).resolve())
    arguments = ["-m", "marvd_mcp", "--runtime", "authoring"]
    selected = dict(existing or {})
    for key in (
        "cwd",
        "url",
        "bearer_token_env_var",
        "http_headers",
        "env_http_headers",
        "transport",
    ):
        selected.pop(key, None)
    route_env = {"MARVD_MCP_STATE", "MARVD_RUNTIME", "MARVD_DISPATCHER_PATH", "PYTHONPATH"}
    environment = {
        key: value
        for key, value in selected.get("env", {}).items()
        if key not in route_env and not key.startswith(("MARVD_BROKER_", "MARVD_DEPLOY"))
    }
    environment["MARVD_MCP_STATE"] = str(root)
    environment["PYTHONPATH"] = str(Path(__file__).resolve().parent.parent)
    selected.update(command=python, args=arguments, env=environment)
    selected.setdefault("startup_timeout_sec", 120)
    selected.setdefault("tool_timeout_sec", 300)
    matches = existing == selected
    if existing is not None and not matches and not replace_existing:
        raise RuntimeError(f"MCP server {name!r} differs; use --replace-existing to replace it")
    updated_config = _replace_mcp_table(config_bytes or b"", name, selected)
    plugin_bytes = PUBLIC_PLUGIN_SETTINGS.read_bytes() if PUBLIC_PLUGIN_SETTINGS.exists() else None
    settings = json.loads(plugin_bytes.decode("utf-8-sig")) if plugin_bytes is not None else {}
    entry = next(
        (item for item in settings.get("plugins", []) if item.get("m_PlugInTitle") == PLUGIN_TITLE),
        None,
    )
    if entry and entry.get("m_SourcePath") != DISPATCHER_PATH.as_posix() and not replace_existing:
        raise RuntimeError(f"{PLUGIN_TITLE!r} differs; use --replace-existing to replace it")

    backup = BACKUPS_DIR / datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ-authoring")
    backup.mkdir(parents=True, exist_ok=False)
    config_backup = backup / "config.toml"
    plugin_backup = backup / "pluginSettings.json"
    if config_bytes is not None:
        atomic_write_bytes(config_backup, config_bytes)
    if plugin_bytes is not None:
        atomic_write_bytes(plugin_backup, plugin_bytes)
    qt_backup = backup / QT_FILENAME
    if qt_declaration is not None and qt_bytes is not None:
        atomic_write_bytes(qt_backup, qt_bytes)
    manifest = {
        "mode": "authoring",
        "build_source_pair": build_source_pair,
        "name": name,
        "codex_config_path": str(CODEX_CONFIG),
        "codex_config_backup": str(config_backup) if config_bytes is not None else None,
        "plugin_settings_path": str(PUBLIC_PLUGIN_SETTINGS),
        "plugin_backup": str(plugin_backup) if plugin_bytes is not None else None,
    }
    if qt_declaration is not None:
        manifest.update(
            qt_binding_path=str(qt_path),
            qt_binding_backup=str(qt_backup) if qt_bytes is not None else None,
        )
    atomic_write_json(backup / "manifest.json", manifest)
    try:
        secret = load_or_create_secret(root / "secret.bin")
        restrict_path_to_current_user(root / "secret.bin")
        if qt_declaration is not None:
            from .shared.codec import sign

            current_qt = qt_path.read_bytes() if qt_path.exists() else None
            if current_qt != qt_bytes:
                raise RuntimeError("Ordinary Qt binding installation changed; refusing overwrite")
            qt_declaration["signature"] = sign(qt_declaration, secret)
            atomic_write_json(qt_path, qt_declaration)
            restrict_path_to_current_user(qt_path)
        for target, original in (
            (CODEX_CONFIG, config_bytes),
            (PUBLIC_PLUGIN_SETTINGS, plugin_bytes),
        ):
            current = target.read_bytes() if target.exists() else None
            if current != original:
                raise RuntimeError(f"{target} changed during installation; refusing overwrite")
        plugin = _register_plugin(replace_existing=replace_existing)
        if not matches:
            current_bytes = CODEX_CONFIG.read_bytes() if CODEX_CONFIG.exists() else None
            if current_bytes != config_bytes:
                raise RuntimeError(
                    "Codex configuration changed during installation; refusing overwrite"
                )
            atomic_write_bytes(CODEX_CONFIG, updated_config)
    except Exception as error:
        raise RuntimeError(
            "Authoring installation did not finish; original configuration is backed up at "
            f"{backup}"
        ) from error
    manifest.update(
        codex_config_post_sha256=sha256_file(CODEX_CONFIG),
        plugin_post_sha256=sha256_file(PUBLIC_PLUGIN_SETTINGS),
    )
    if qt_declaration is not None:
        manifest["qt_binding_post_sha256"] = sha256_file(qt_path)
    atomic_write_json(backup / "manifest.json", manifest)
    return {
        "authoring": True,
        "build_source_pair": build_source_pair,
        "name": name,
        "backup": str(backup),
        "plugin": plugin,
        "command": python,
        "args": arguments,
        "state_root": str(root),
        "secret_path": str(root / "secret.bin"),
        "secret_length": len(secret),
        "qt_binding": qt_declaration,
    }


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
    if manifest.get("mode") == "authoring":
        targets = (
            (
                Path(manifest["codex_config_path"]),
                "codex_config_post_sha256",
                "codex_config_backup",
            ),
            (Path(manifest["plugin_settings_path"]), "plugin_post_sha256", "plugin_backup"),
        )
        if "qt_binding_path" in manifest:
            targets += (
                (Path(manifest["qt_binding_path"]), "qt_binding_post_sha256", "qt_binding_backup"),
            )
        for target, digest_key, _ in targets:
            if not target.is_file() or sha256_file(target) != manifest.get(digest_key):
                raise RuntimeError(
                    f"{target} changed or installation did not finish; refusing rollback"
                )
        for target, _, backup_key in targets:
            saved = manifest.get(backup_key)
            if saved is None:
                target.unlink()
            else:
                atomic_write_bytes(target, Path(saved).read_bytes())
        return {"restored_from": str(backup), "mode": "authoring"}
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
    parser.add_argument(
        "--authoring", action="store_true", help="install ordinary resident authoring"
    )
    parser.add_argument("--name", help="authoring MCP server name (default: marvd)")
    parser.add_argument("--replace-existing", action="store_true")
    parser.add_argument(
        "--qt-bundle",
        type=Path,
        help="immutable binding-only Qt source bundle for ordinary authoring",
    )
    parser.add_argument("--qt-bundle-id", help="exact canonical manifest digest of --qt-bundle")
    args = parser.parse_args()
    if sum((args.rollback, args.cutover, args.authoring)) > 1:
        parser.error("--rollback, --cutover and --authoring are mutually exclusive")
    if (
        args.name is not None
        or args.replace_existing
        or args.qt_bundle is not None
        or args.qt_bundle_id is not None
    ) and not args.authoring:
        parser.error("--name, --replace-existing and Qt binding options require --authoring")
    if args.authoring:
        result = install_authoring(
            args.name or "marvd",
            replace_existing=args.replace_existing,
            qt_bundle=args.qt_bundle,
            qt_bundle_id=args.qt_bundle_id,
        )
    elif args.rollback:
        result = rollback(args.backup)
    elif args.cutover:
        result = cutover(args.shadow_name)
    else:
        result = install(args.shadow_name)
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
