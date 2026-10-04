from __future__ import annotations

import ast
import importlib.util
import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[1] / "plugin" / "marvd_mcp_dispatcher.py"


def test_dispatcher_is_one_shot_and_has_no_arbitrary_exec_or_socket_listener():
    source = PLUGIN.read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported = {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    }
    called_names = {
        node.func.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    }
    assert "socket" not in imported
    assert "exec" not in called_names
    assert "eval" not in called_names
    assert ".accept(" not in source
    assert "while True" not in source
    assert source.rstrip().endswith("main()")


def test_dispatcher_only_allows_official_modules():
    source = PLUGIN.read_text(encoding="utf-8")
    for module in (
        "export_api",
        "import_api",
        "pattern_api",
        "fabric_api",
        "utility_api",
        "rest_api",
    ):
        assert f'"{module}"' in source


def test_dispatcher_skips_expired_requests_left_by_timed_out_clients(tmp_path, monkeypatch):
    monkeypatch.setenv("MARVD_MCP_STATE", str(tmp_path))
    spec = importlib.util.spec_from_file_location("marvd_dispatcher_under_test", PLUGIN)
    dispatcher = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(dispatcher)  # main() finds an empty queue and returns
    now = datetime.now(UTC)
    stale = dispatcher.REQUESTS_DIR / "stale.json"
    stale.write_text(
        json.dumps(
            {"request_id": "stale", "deadline_at": (now - timedelta(seconds=5)).isoformat()}
        ),
        encoding="utf-8",
    )
    os.utime(stale, ns=(1, 1))
    corrupt = dispatcher.REQUESTS_DIR / "corrupt.json"
    corrupt.write_text("{", encoding="utf-8")
    os.utime(corrupt, ns=(2, 2))
    (dispatcher.REQUESTS_DIR / "live.json").write_text(
        json.dumps({"request_id": "live", "deadline_at": (now + timedelta(minutes=1)).isoformat()}),
        encoding="utf-8",
    )

    claimed_path, request = dispatcher._claim_request()

    assert request["request_id"] == "live"
    assert claimed_path.parent == dispatcher.PROCESSING_DIR
    assert sorted(path.name for path in dispatcher.FAILED_DIR.iterdir()) == [
        "corrupt.json",
        "stale.json",
    ]
