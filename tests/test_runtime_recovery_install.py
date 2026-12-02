"""Offline tests for the ordinary authoring installer and its TOML table rewrite."""

from __future__ import annotations

import json
import tomllib
from datetime import date, datetime, time

import pytest

from marvd_mcp import install


def test_toml_values_round_trip():
    value = {
        "s": 'quote " and \\ and 한글',
        "b": True,
        "i": -3,
        "f": 1e100,
        "d": date(2026, 10, 5),
        "t": time(7, 32),
        "dt": datetime(2026, 10, 5, 1, 2, 3),
        "a": [1, "two", [False]],
        "nested": {"x.y": {"z": 1}},
    }
    rendered = "\n".join(
        f"{install._toml_value(k)} = {install._toml_value(v)}" for k, v in value.items()
    )
    assert tomllib.loads(rendered) == value
    with pytest.raises(ValueError):
        install._toml_value(object())


def test_replace_preserves_unrelated_tables_comments_and_newlines():
    raw = (
        "\ufeff# keep me\r\nmodel = \"x\"\r\n\r\n[mcp_servers.other]\r\ncommand = \"o\"\r\n"
        "[mcp_servers.marvd]\r\ncommand = \"old\"\r\nargs = [\r\n  \"-m\",\r\n  \"old\",\r\n]\r\n"
        "[mcp_servers.marvd.env]\r\nA = \"1\"\r\n# dropped with selected table\r\n"
        "[profiles.fast]\r\nmodel = \"y\"  # trailing\r\n"
    ).encode("utf-8")
    entry = {
        "command": "py",
        "args": ["-m", "marvd_mcp"],
        "env": {"B": "2"},
        "tool_timeout_sec": 300,
    }
    updated = install._replace_mcp_table(raw, "marvd", entry)
    assert updated.startswith(b"\xef\xbb\xbf")
    text = updated.decode("utf-8-sig")
    assert "# keep me\r\n" in text and "\n" not in text.replace("\r\n", "")
    parsed = tomllib.loads(text)
    assert parsed["mcp_servers"]["marvd"] == entry
    assert parsed["mcp_servers"]["other"] == {"command": "o"}
    assert parsed["profiles"] == {"fast": {"model": "y"}}
    assert parsed["model"] == "x"


def test_replace_appends_missing_table_and_quotes_dotted_names():
    updated = install._replace_mcp_table(b"model = 1", "md.v2", {"command": "py"})
    assert tomllib.loads(updated.decode()) == {
        "model": 1,
        "mcp_servers": {"md.v2": {"command": "py"}},
    }
    assert tomllib.loads(install._replace_mcp_table(b"", "m", {"a": 1}).decode()) == {
        "mcp_servers": {"m": {"a": 1}},
    }


@pytest.mark.parametrize(
    "raw",
    [
        b"mcp_servers.marvd.command = \"inline\"\n",
        b"[mcp_servers]\nmarvd = { command = \"inline\" }\n",
        b"[mcp_servers.marvd\n",
    ],
)
def test_replace_refuses_non_dedicated_or_invalid_entries(raw):
    with pytest.raises(ValueError):
        install._replace_mcp_table(raw, "marvd", {"command": "py"})


@pytest.fixture
def layout(tmp_path, monkeypatch):
    local = tmp_path / "local"
    root = local / "MarvD" / "MCP" / "v2"
    dispatcher = tmp_path / "plugin" / "marvd_mcp_dispatcher.py"
    dispatcher.parent.mkdir()
    dispatcher.write_text("# dispatcher\n", encoding="utf-8")
    from marvd_mcp.shared import build_qualification

    shared = dispatcher.parent / "shared"
    shared.mkdir()
    source = install.Path(build_qualification.__file__).parent
    for helper in [*source.glob("*.py"), source / "installed_physical_calibration.json"]:
        (shared / helper.name).write_bytes(helper.read_bytes())
    paths = {
        "CODEX_CONFIG": tmp_path / "codex" / "config.toml",
        "PUBLIC_PLUGIN_SETTINGS": tmp_path / "md" / "pluginSettings.json",
        "DISPATCHER_PATH": dispatcher,
        "BACKUPS_DIR": tmp_path / "backups",
        "STATE_ROOT": root,
        "LOCAL_APP_DATA": local,
    }
    for name, value in paths.items():
        monkeypatch.setattr(install, name, value)
    paths["CODEX_CONFIG"].parent.mkdir()
    paths["PUBLIC_PLUGIN_SETTINGS"].parent.mkdir()

    def secret(path):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"s" * 32)
        return b"s" * 32

    monkeypatch.setattr(install, "load_or_create_secret", secret)
    monkeypatch.setattr(install, "restrict_path_to_current_user", lambda path: None)
    return paths


def _plugins(layout):
    return json.loads(layout["PUBLIC_PLUGIN_SETTINGS"].read_text(encoding="utf-8-sig"))["plugins"]


def test_install_authoring_registers_and_rolls_back(layout):
    config = layout["CODEX_CONFIG"]
    original = (
        b"[mcp_servers.marvd]\ncommand = \"old\"\nstartup_timeout_sec = 9\ncwd = \"x\"\n"
        b"[mcp_servers.marvd.env]\nKEEP = \"1\"\nMARVD_DEPLOYMENT = \"d\"\n"
        b"[mcp_servers.other]\ncommand = \"o\"\n"
    )
    config.write_bytes(original)
    with pytest.raises(RuntimeError, match="replace-existing"):
        install.install_authoring("marvd")
    assert config.read_bytes() == original

    result = install.install_authoring("marvd", replace_existing=True)
    entry = tomllib.loads(config.read_text(encoding="utf-8"))["mcp_servers"]["marvd"]
    assert entry["args"] == ["-m", "marvd_mcp", "--runtime", "authoring"]
    assert entry["startup_timeout_sec"] == 9 and entry["tool_timeout_sec"] == 300
    assert "cwd" not in entry
    assert entry["env"]["KEEP"] == "1" and "MARVD_DEPLOYMENT" not in entry["env"]
    assert entry["env"]["MARVD_MCP_STATE"] == str(layout["STATE_ROOT"].resolve())
    assert [item["m_SourcePath"] for item in _plugins(layout)] == [
        layout["DISPATCHER_PATH"].as_posix()
    ]
    assert result["secret_length"] == 32
    assert result["build_source_pair"]["v3_deployment_configured"] is False
    assert result["build_source_pair"]["registry_module_sha256"] == install.sha256_file(
        layout["DISPATCHER_PATH"].parent / "shared" / "build_qualification.py"
    )

    # Idempotent re-run does not rewrite matching configuration.
    before = config.read_bytes()
    install.install_authoring("marvd")
    assert config.read_bytes() == before

    restored = install.rollback(install.Path(result["backup"]))
    assert restored["mode"] == "authoring"
    assert config.read_bytes() == original
    assert not layout["PUBLIC_PLUGIN_SETTINGS"].exists()


def test_install_authoring_refuses_mismatched_source_before_configuration_writes(layout):
    registry = layout["DISPATCHER_PATH"].parent / "shared" / "build_qualification.py"
    registry.write_bytes(registry.read_bytes() + b"\n# changed implementation\n")
    with pytest.raises(ValueError, match="INSTALL_BUILD_SOURCE_SERVER_DISPATCHER_MISMATCH"):
        install.install_authoring("marvd")
    assert not layout["CODEX_CONFIG"].exists()
    assert not layout["PUBLIC_PLUGIN_SETTINGS"].exists()


def test_rollback_refuses_after_external_change(layout):
    result = install.install_authoring("marvd")
    layout["CODEX_CONFIG"].write_text("# edited\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="refusing rollback"):
        install.rollback(install.Path(result["backup"]))
    assert layout["CODEX_CONFIG"].read_text(encoding="utf-8") == "# edited\n"


def test_install_authoring_preserves_other_plugins_and_guards_foreign_dispatcher(layout):
    settings = layout["PUBLIC_PLUGIN_SETTINGS"]
    foreign = {"m_PlugInTitle": install.PLUGIN_TITLE, "m_SourcePath": "C:/elsewhere.py"}
    other = {"m_PlugInTitle": "keep", "m_SourcePath": "C:/keep.py"}
    settings.write_text(json.dumps({"plugins": [other, foreign], "version": 2}), encoding="utf-8")
    with pytest.raises(RuntimeError, match="replace-existing"):
        install.install_authoring("marvd")
    assert not layout["CODEX_CONFIG"].exists()
    install.install_authoring("marvd", replace_existing=True)
    plugins = _plugins(layout)
    assert plugins[0] == other
    assert plugins[1]["m_SourcePath"] == layout["DISPATCHER_PATH"].as_posix()


@pytest.mark.parametrize("name", ["", "-x"])
def test_install_authoring_rejects_option_like_names(layout, name):
    with pytest.raises(ValueError):
        install.install_authoring(name)


def test_install_authoring_requires_default_state_root(layout, monkeypatch, tmp_path):
    monkeypatch.setattr(install, "STATE_ROOT", tmp_path / "custom")
    with pytest.raises(RuntimeError, match="default MARVD_MCP_STATE"):
        install.install_authoring("marvd")


def test_install_cli_flags_are_mutually_exclusive(monkeypatch):
    for argv in (["--authoring", "--rollback"], ["--name", "x"], ["--replace-existing"]):
        monkeypatch.setattr(install.sys, "argv", ["install", *argv])
        with pytest.raises(SystemExit):
            install.main()
