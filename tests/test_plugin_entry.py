"""Ticket-free plugin entry selection and invocation (R5/R7 code path)."""
import json
from uuid import uuid4

import pytest

from marvd_mcp.plugin_entry import (invoke_plugin_entry, menu_path_for, registered_entries,
                                    select_entry, v3_entries)

TITLE = "MarvD MCP Dispatcher v3"
BASE = "플러그인 / 플러그인"


def settings(tmp_path, *, entries=None):
    plugins = entries if entries is not None else [
        {"m_PlugInTitle": "MarvD MCP Dispatcher",
         "m_PlugInFileName": "D:/MarvD/plugin/marvd_mcp_dispatcher.py",
         "m_BaseMenuTreeByObjectName": BASE},
        {"m_PlugInTitle": TITLE,
         "m_PlugInFileName": "C:/bundle/dispatch_v3.py",
         "m_BaseMenuTreeByObjectName": BASE},
    ]
    path = tmp_path / "pluginSettings.json"
    path.write_text(json.dumps({"plugins": plugins, "version": 2}, ensure_ascii=False),
                    encoding="utf-8")
    return path


class FakeClient:
    def __init__(self):
        self.calls = []

    def invoke_reviewed_menu(self, request_id, *, menu_path, timeout=None):
        self.calls.append({"request_id": request_id, "menu_path": menu_path, "timeout": timeout})
        return {"status": "delivered", "reason_code": None}


def test_only_the_v3_entry_is_selected_and_the_path_is_exactly_the_registered_one(tmp_path):
    path = settings(tmp_path)
    entries = registered_entries(path)
    assert [entry["title"] for entry in entries] == ["MarvD MCP Dispatcher", TITLE]
    v3 = v3_entries(path)
    assert [entry["title"] for entry in v3] == [TITLE]
    assert menu_path_for(v3[0]) == [["플러그인"], ["플러그인"], [TITLE]]


def test_invocation_is_ticket_free_and_uses_the_reviewed_menu_seam(tmp_path):
    path = settings(tmp_path)
    client = FakeClient()
    request_id = str(uuid4())
    result = invoke_plugin_entry(client, request_id=request_id, settings_path=path, timeout=5.0)
    assert result["bootstrap_payload"] is None
    assert result["invocation"]["status"] == "delivered"
    assert client.calls == [{"request_id": request_id,
                             "menu_path": [["플러그인"], ["플러그인"], [TITLE]], "timeout": 5.0}]


def test_missing_or_invalid_registration_is_refused(tmp_path):
    with pytest.raises(FileNotFoundError, match="PLUGIN_SETTINGS_MISSING"):
        registered_entries(tmp_path / "absent.json")
    empty = settings(tmp_path, entries=[])
    with pytest.raises(ValueError, match="PLUGIN_SETTINGS_INVALID"):
        registered_entries(empty)
    only_legacy = settings(tmp_path, entries=[
        {"m_PlugInTitle": "MarvD MCP Dispatcher",
         "m_PlugInFileName": "D:/MarvD/plugin/marvd_mcp_dispatcher.py",
         "m_BaseMenuTreeByObjectName": BASE}])
    assert v3_entries(only_legacy) == []
    with pytest.raises(ValueError, match="PLUGIN_ENTRY_NOT_REGISTERED"):
        invoke_plugin_entry(FakeClient(), request_id=str(uuid4()), settings_path=only_legacy)


def test_ambiguous_entries_need_an_explicit_title():
    entries = [{"title": "a", "file": "x/dispatch_v3.py", "base_menu": BASE},
               {"title": "b", "file": "y/dispatch_v3.py", "base_menu": BASE}]
    with pytest.raises(ValueError, match="PLUGIN_ENTRY_AMBIGUOUS"):
        select_entry(entries, None)
    assert select_entry(entries, "b")["title"] == "b"


def test_menu_path_requires_an_exact_title():
    with pytest.raises(ValueError, match="PLUGIN_ENTRY_TITLE_REQUIRED"):
        menu_path_for({"title": "  ", "base_menu": BASE, "file": "x/dispatch_v3.py"})
    with pytest.raises(ValueError, match="Invalid reviewed menu exact title"):
        menu_path_for({"title": "bad\x01title", "base_menu": BASE, "file": "x/dispatch_v3.py"})
