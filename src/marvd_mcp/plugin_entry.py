"""Invoke the registered v3 plugin entry without a bootstrap ticket (R5/R7 code path).

The bootstrap trigger always makes the plugin run in bootstrap-only mode, which is why a queued
request can sit in the inbox while a receipt already exists. The queue is drained when MD itself runs
the registered plugin script - the same entry a user clicks. This module builds that exact reviewed
menu path from the installer-owned ``pluginSettings.json`` and drives it through the bounded UI
worker. It adds no bootstrap payload, so the invocation cannot be mistaken for a delivery ticket.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable

from .config import PUBLIC_PLUGIN_SETTINGS
from .ui_worker import validate_reviewed_menu_path

V3_ENTRY_SUFFIX = "dispatch_v3.py"
MAX_ENTRIES = 32


def registered_entries(settings_path: str | Path = PUBLIC_PLUGIN_SETTINGS) -> list[dict[str, str]]:
    path = Path(settings_path)
    if not path.is_file():
        raise FileNotFoundError("PLUGIN_SETTINGS_MISSING")
    payload = json.loads(path.read_text(encoding="utf-8"))
    plugins = payload.get("plugins") if isinstance(payload, dict) else None
    if not isinstance(plugins, list) or not plugins:
        raise ValueError("PLUGIN_SETTINGS_INVALID")
    entries: list[dict[str, str]] = []
    for item in plugins[:MAX_ENTRIES]:
        if not isinstance(item, dict):
            continue
        title = item.get("m_PlugInTitle")
        if not isinstance(title, str) or not title.strip():
            continue
        entries.append({"title": title.strip(),
                        "file": str(item.get("m_PlugInFileName") or ""),
                        "base_menu": str(item.get("m_BaseMenuTreeByObjectName") or "")})
    if not entries:
        raise ValueError("PLUGIN_SETTINGS_EMPTY")
    return entries


def v3_entries(settings_path: str | Path = PUBLIC_PLUGIN_SETTINGS) -> list[dict[str, str]]:
    return [entry for entry in registered_entries(settings_path)
            if entry["file"].replace("\\", "/").lower().endswith(V3_ENTRY_SUFFIX)]


def menu_path_for(entry: dict[str, str]) -> list[list[str]]:
    """Exact installer-owned path: the recorded base menu tree plus the plugin title."""
    base = [part.strip() for part in str(entry.get("base_menu", "")).split("/") if part.strip()]
    title = str(entry.get("title", "")).strip()
    if not title:
        raise ValueError("PLUGIN_ENTRY_TITLE_REQUIRED")
    return validate_reviewed_menu_path([[part] for part in base] + [[title]])


def select_entry(entries: Iterable[dict[str, str]], entry_title: str | None) -> dict[str, str]:
    candidates = list(entries)
    if entry_title is not None:
        candidates = [entry for entry in candidates if entry["title"] == entry_title]
    if not candidates:
        raise ValueError("PLUGIN_ENTRY_NOT_REGISTERED")
    if len(candidates) > 1:
        raise ValueError("PLUGIN_ENTRY_AMBIGUOUS")
    return candidates[0]


def invoke_plugin_entry(client, *, request_id: str,
                       settings_path: str | Path = PUBLIC_PLUGIN_SETTINGS,
                       entry_title: str | None = None,
                       timeout: float | None = None) -> dict[str, Any]:
    """Run the registered entry through the reviewed menu seam (ticket-free)."""
    entry = select_entry(v3_entries(settings_path), entry_title)
    path = menu_path_for(entry)
    invocation = client.invoke_reviewed_menu(request_id, menu_path=path, timeout=timeout)
    return {"entry": entry, "menu_path": path, "invocation": invocation,
            "bootstrap_payload": None}
