"""Ticket-free plugin entry selection and invocation (R5/R7 code path)."""

import hashlib
import json
import uuid
from uuid import uuid4

import pytest

from marvd_mcp.plugin_entry import (
    invoke_plugin_entry,
    menu_path_for,
    registered_entries,
    select_entry,
    v3_entries,
)

TITLE = "MarvD MCP Dispatcher v3"
BASE = "플러그인 / 플러그인"


def settings(tmp_path, *, entries=None):
    plugins = (
        entries
        if entries is not None
        else [
            {
                "m_PlugInTitle": "MarvD MCP Dispatcher",
                "m_PlugInFileName": "D:/MarvD/plugin/marvd_mcp_dispatcher.py",
                "m_BaseMenuTreeByObjectName": BASE,
            },
            {
                "m_PlugInTitle": TITLE,
                "m_PlugInFileName": "C:/bundle/dispatch_v3.py",
                "m_BaseMenuTreeByObjectName": BASE,
            },
        ]
    )
    path = tmp_path / "pluginSettings.json"
    path.write_text(
        json.dumps({"plugins": plugins, "version": 2}, ensure_ascii=False), encoding="utf-8"
    )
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
    assert client.calls == [
        {
            "request_id": request_id,
            "menu_path": [["플러그인"], ["플러그인"], [TITLE]],
            "timeout": 5.0,
        }
    ]


def test_missing_or_invalid_registration_is_refused(tmp_path):
    with pytest.raises(FileNotFoundError, match="PLUGIN_SETTINGS_MISSING"):
        registered_entries(tmp_path / "absent.json")
    empty = settings(tmp_path, entries=[])
    with pytest.raises(ValueError, match="PLUGIN_SETTINGS_INVALID"):
        registered_entries(empty)
    only_legacy = settings(
        tmp_path,
        entries=[
            {
                "m_PlugInTitle": "MarvD MCP Dispatcher",
                "m_PlugInFileName": "D:/MarvD/plugin/marvd_mcp_dispatcher.py",
                "m_BaseMenuTreeByObjectName": BASE,
            }
        ],
    )
    assert v3_entries(only_legacy) == []
    with pytest.raises(ValueError, match="PLUGIN_ENTRY_NOT_REGISTERED"):
        invoke_plugin_entry(FakeClient(), request_id=str(uuid4()), settings_path=only_legacy)


def test_ambiguous_entries_need_an_explicit_title():
    entries = [
        {"title": "a", "file": "x/dispatch_v3.py", "base_menu": BASE},
        {"title": "b", "file": "y/dispatch_v3.py", "base_menu": BASE},
    ]
    with pytest.raises(ValueError, match="PLUGIN_ENTRY_AMBIGUOUS"):
        select_entry(entries, None)
    assert select_entry(entries, "b")["title"] == "b"


def test_menu_path_requires_an_exact_title():
    with pytest.raises(ValueError, match="PLUGIN_ENTRY_TITLE_REQUIRED"):
        menu_path_for({"title": "  ", "base_menu": BASE, "file": "x/dispatch_v3.py"})
    with pytest.raises(ValueError, match="Invalid reviewed menu exact title"):
        menu_path_for({"title": "bad\x01title", "base_menu": BASE, "file": "x/dispatch_v3.py"})


def test_cd048_shadow_entry_identity_verifies_bom_source_and_digest(tmp_path):
    """A BOM registry resolves through m_SourcePath and a conflicting file field is refused."""
    from marvd_mcp.plugin_entry import shadow_entry_identity

    wrapper = tmp_path / "bundles" / "v3-abc" / "dispatch_v3.py"
    wrapper.parent.mkdir(parents=True)
    wrapper.write_bytes(b"# wrapper\n")
    digest = hashlib.sha256(wrapper.read_bytes()).hexdigest()
    registry = tmp_path / "pluginSettings.json"
    registry.write_bytes(
        "\ufeff".encode("utf-8")
        + json.dumps(
            {
                "plugins": [
                    {
                        "m_PlugInTitle": "MarvD MCP Dispatcher v3",
                        "m_SourceType": "script",
                        "m_SourcePath": str(wrapper),
                        "m_PlugInFileName": "dispatch_v3.py",
                        "m_BaseMenuTreeByObjectName": "MarvD",
                    },
                ]
            }
        ).encode("utf-8")
    )
    entry = shadow_entry_identity(
        registry, title="MarvD MCP Dispatcher v3", expected_source=wrapper, expected_sha256=digest
    )
    assert entry["bom"] is True and entry["source_field"] == "m_SourcePath"
    assert entry["digest_verified"] is True and entry["duplicates"] == 1
    conflicting = tmp_path / "conflicting.json"
    conflicting.write_text(
        json.dumps(
            {
                "plugins": [
                    {
                        "m_PlugInTitle": "MarvD MCP Dispatcher v3",
                        "m_SourceType": "script",
                        "m_SourcePath": str(wrapper),
                        "m_PlugInFileName": "other.py",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError) as conflict:
        shadow_entry_identity(conflicting, title="MarvD MCP Dispatcher v3")
    assert str(conflict.value) == "HOST_REGISTRY_SOURCE_CONFLICT"
    fallback = tmp_path / "fallback.json"
    fallback.write_text(
        json.dumps(
            {
                "plugins": [
                    {
                        "m_PlugInTitle": "MarvD MCP Candidate CDWO",
                        "m_SourceType": "script",
                        "m_PlugInFileName": str(wrapper),
                        "m_BaseMenuTreeByObjectName": "MarvD",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    entry = shadow_entry_identity(
        fallback, title="MarvD MCP Candidate CDWO", expected_sha256=digest
    )
    assert entry["source_field"] == "m_PlugInFileName" and entry["bom"] is False
    relative = tmp_path / "relative.json"
    relative.write_text(
        json.dumps(
            {
                "plugins": [
                    {
                        "m_PlugInTitle": "MarvD MCP Candidate CDWO",
                        "m_SourceType": "script",
                        "m_PlugInFileName": "dispatch_v3.py",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError) as not_absolute:
        shadow_entry_identity(relative, title="MarvD MCP Candidate CDWO")
    assert str(not_absolute.value) == "HOST_REGISTRY_SOURCE_NOT_ABSOLUTE"
    with pytest.raises(ValueError) as digest_mismatch:
        shadow_entry_identity(fallback, title="MarvD MCP Candidate CDWO", expected_sha256="0" * 64)
    assert str(digest_mismatch.value) == "PLUGIN_ENTRY_DIGEST_MISMATCH"


def test_cd049_two_candidate_titles_are_ambiguous_without_any_invocation(tmp_path):
    """A duplicate candidate title is HOST_REGISTRY_AMBIGUOUS and never a question or a call."""

    first = tmp_path / "one" / "dispatch_v4.py"
    second = tmp_path / "two" / "dispatch_v4.py"
    for path in (first, second):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"# wrapper\n")
    registry = tmp_path / "pluginSettings.json"
    registry.write_text(
        json.dumps(
            {
                "plugins": [
                    {
                        "m_PlugInTitle": "MarvD MCP Candidate CDWO",
                        "m_SourceType": "script",
                        "m_SourcePath": str(first),
                    },
                    {
                        "m_PlugInTitle": "MarvD MCP Candidate CDWO",
                        "m_SourceType": "script",
                        "m_SourcePath": str(second),
                    },
                ]
            }
        ),
        encoding="utf-8",
    )
    calls = []

    class Client:
        def invoke_reviewed_menu(self, *args, **kwargs):
            calls.append(args)
            raise AssertionError("an ambiguous registry must not be invoked")

    from marvd_mcp.plugin_entry import wakeup_command_once

    with pytest.raises(ValueError) as ambiguous:
        wakeup_command_once(
            Client(),
            request_id=str(uuid.uuid4()),
            settings_path=registry,
            entry_title="MarvD MCP Candidate CDWO",
        )
    assert str(ambiguous.value) == "HOST_REGISTRY_AMBIGUOUS"
    assert calls == []


def test_cd046_a_ready_instance_allows_exactly_one_ticket_free_wakeup(tmp_path):
    """Verified READY -> one wakeup, no bootstrap payload and no repeat (CD-046)."""
    from marvd_mcp.broker.bootstrap_state import BootstrapAuthority, ensure_candidate_ready
    from marvd_mcp.broker.store import JobStore
    from marvd_mcp.plugin_entry import wakeup_command_once

    store = JobStore(tmp_path / "broker")
    authority = BootstrapAuthority(store)
    fp = "f" * 64
    pending = ensure_candidate_ready(authority, instance_key="md:1", fingerprint=fp)
    assert pending["action"] == "trigger_bootstrap" and pending["bootstrap_required"] is True
    ready = ensure_candidate_ready(
        authority, instance_key="md:1", fingerprint=fp, outcome={"receipt_verified": True}
    )
    assert ready["state"] == "ready" and ready["wakeup_allowed"] is True
    assert ready["native_calls"] == 0
    wrapper = tmp_path / "bundle" / "dispatch_v3.py"
    wrapper.parent.mkdir(parents=True)
    wrapper.write_bytes(b"# wrapper\n")
    registry = tmp_path / "pluginSettings.json"
    registry.write_text(
        json.dumps(
            {
                "plugins": [
                    {
                        "m_PlugInTitle": "MarvD MCP Dispatcher v3",
                        "m_SourceType": "script",
                        "m_SourcePath": str(wrapper),
                        "m_BaseMenuTreeByObjectName": "MarvD",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    seen = []

    class Client:
        def invoke_reviewed_menu(self, request_id, *, menu_path, timeout=None):
            seen.append((request_id, menu_path))
            return {"status": "delivered", "transport_state": "responded"}

    request_id = str(uuid.uuid4())
    outcome = wakeup_command_once(
        Client(), request_id=request_id, settings_path=registry, timeout=5.0
    )
    assert outcome["wakeups"] == 1 and outcome["repeat_allowed"] is False
    assert outcome["bootstrap_payload"] is None
    assert seen == [(request_id, [["MarvD"], ["MarvD MCP Dispatcher v3"]])]


def test_cd050_and_cd051_budget_and_auth_states_stop_without_another_trigger(tmp_path):
    from marvd_mcp.broker.bootstrap_state import BootstrapAuthority, ensure_candidate_ready
    from marvd_mcp.broker.store import JobStore

    store = JobStore(tmp_path / "broker")
    authority = BootstrapAuthority(store, max_attempts=2, max_attempts_per_instance=4)
    fp = "a" * 64
    first = ensure_candidate_ready(
        authority, instance_key="md:2", fingerprint=fp, outcome={"delivered": True}
    )
    assert first["action"] == "trigger_bootstrap"
    second = ensure_candidate_ready(
        authority, instance_key="md:2", fingerprint=fp, outcome={"delivered": True}
    )
    assert second["state"] == "retry_exhausted" and second["action"] == "stop"
    assert second["scoped_outcome"] == "INCONCLUSIVE"
    third = ensure_candidate_ready(authority, instance_key="md:2", fingerprint=fp)
    assert third["action"] == "stop" and third["bootstrap_required"] is False
    modal = ensure_candidate_ready(
        authority,
        instance_key="md:3",
        fingerprint="b" * 64,
        outcome={"reason_code": "AUTHENTICATION_REQUIRED"},
    )
    assert modal["state"] == "user_input" and modal["action"] == "wait_user"
    assert modal["scoped_outcome"] == "NOT_RUN_AUTH" and modal["native_calls"] == 0
    again = ensure_candidate_ready(authority, instance_key="md:3", fingerprint="b" * 64)
    assert again["action"] == "wait_user" and again["bootstrap_required"] is False
