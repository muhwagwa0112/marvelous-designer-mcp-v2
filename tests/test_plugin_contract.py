from __future__ import annotations

import ast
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


def test_pattern_inventory_uses_runtime_owned_modules():
    source = PLUGIN.read_text(encoding="utf-8")
    assert 'fabric_api = importlib.import_module("fabric_api")' in source
    assert '"GetPatternPieceName"' in source
    assert 'detailed = bool(kwargs.get("details", False))' in source


def test_zprj_workflow_uses_typed_non_modal_import():
    source = PLUGIN.read_text(encoding="utf-8")
    assert "api_types.ImportZPRJOption()" in source
    assert 'getattr(import_api, "ImportZprjW", None)' in source


def test_pattern_draft_commit_is_allowlisted_and_verifies_real_count():
    source = PLUGIN.read_text(encoding="utf-8")
    assert 'name == "commit_pattern_draft"' in source
    assert "CreatePatternWithPoints" in source
    assert "DRAFT_INTERNAL_NATIVE_BINDING_READBACK_REQUIRED" in source
    assert "DRAFT_SEAM_NATIVE_BINDING_READBACK_REQUIRED" in source
    assert "DRAFT_CREATED_PATTERN_COUNT_OR_IDENTITY_MISMATCH" in source
    assert "DRAFT_CREATED_NAME_READBACK_MISMATCH" in source
