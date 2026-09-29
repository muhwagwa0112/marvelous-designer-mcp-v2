"""Invoke the registered v3 plugin entry without a bootstrap ticket (R5/R7 code path).

The bootstrap trigger always makes the plugin run in bootstrap-only mode, which is why a queued
request can sit in the inbox while a receipt already exists. The queue is drained when MD itself
runs the registered plugin script - the same entry a user clicks. This module builds that exact
reviewed menu path from the installer-owned ``pluginSettings.json`` and drives it through the
bounded UI worker. It adds no bootstrap payload, so the invocation cannot be mistaken for a delivery
ticket.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any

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
        # The registered source path is preferred: m_SourcePath first, an absolute
        # m_PlugInFileName as the fallback (06.4); the raw file field stays for legacy callers.
        source = item.get("m_SourcePath")
        if not isinstance(source, str) or not source.strip():
            source = item.get("m_PlugInFileName")
        entries.append(
            {
                "title": title.strip(),
                "file": str(item.get("m_PlugInFileName") or ""),
                "source_path": str(source or ""),
                "base_menu": str(item.get("m_BaseMenuTreeByObjectName") or ""),
            }
        )
    if not entries:
        raise ValueError("PLUGIN_SETTINGS_EMPTY")
    return entries


def v3_entries(settings_path: str | Path = PUBLIC_PLUGIN_SETTINGS) -> list[dict[str, str]]:
    return [
        entry
        for entry in registered_entries(settings_path)
        if Path(str(entry.get("source_path") or entry["file"])).name.lower() == V3_ENTRY_SUFFIX
    ]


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


def invoke_plugin_entry(
    client,
    *,
    request_id: str,
    settings_path: str | Path = PUBLIC_PLUGIN_SETTINGS,
    entry_title: str | None = None,
    timeout: float | None = None,
) -> dict[str, Any]:
    """Run the registered entry through the reviewed menu seam (ticket-free)."""
    entry = select_entry(v3_entries(settings_path), entry_title)
    path = menu_path_for(entry)
    invocation = client.invoke_reviewed_menu(request_id, menu_path=path, timeout=timeout)
    return {"entry": entry, "menu_path": path, "invocation": invocation, "bootstrap_payload": None}


CANDIDATE_TITLE = "MarvD MCP Candidate CDWO"
MAX_REGISTRY_ENTRIES = 128
ENTRY_SUFFIXES = ("dispatch_v3.py", "dispatch_v4.py")


def _read_registry(path: str | Path) -> tuple[dict[str, Any], bool]:
    """Strict registry read: a UTF-8 BOM is allowed, other encodings are refused (06.4)."""
    source = Path(path)
    raw = source.read_bytes()
    bom = raw.startswith(b"\xef\xbb\xbf")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise ValueError("PLUGIN_SETTINGS_ENCODING") from error
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as error:
        raise ValueError("PLUGIN_SETTINGS_INVALID") from error
    if not isinstance(payload, dict) or not isinstance(payload.get("plugins"), list):
        raise ValueError("PLUGIN_SETTINGS_INVALID")
    if len(payload["plugins"]) > MAX_REGISTRY_ENTRIES:
        raise ValueError("HOST_REGISTRY_TOO_LARGE")
    return payload, bom


def _absolute(value: Any) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    candidate = Path(value.strip())
    if not candidate.is_absolute():
        return None
    return str(candidate)


def shadow_entry_identity(
    registration_path: str | Path = PUBLIC_PLUGIN_SETTINGS,
    *,
    title: str,
    expected_source: str | Path | None = None,
    expected_sha256: str | None = None,
) -> dict[str, Any]:
    """Exactly one registered shadow entry for one title, or an explicit refusal (06.4, CD-048/049).

    The registered source path is the authority: m_SourcePath is preferred, an absolute
    m_PlugInFileName is accepted only when m_SourcePath is absent, and two conflicting values are
    refused. Title or file suffix alone never decides. A duplicate candidate title is an ambiguity
    (HOST_REGISTRY_AMBIGUOUS) rather than a question, and nothing here calls MD.
    """
    if not isinstance(title, str) or not title.strip():
        raise ValueError("PLUGIN_ENTRY_TITLE_REQUIRED")
    payload, bom = _read_registry(registration_path)
    wanted = title.strip()
    matches: list[dict[str, Any]] = []
    for item in payload["plugins"]:
        if not isinstance(item, dict) or str(item.get("m_PlugInTitle") or "").strip() != wanted:
            continue
        raw_source = item.get("m_SourcePath")
        raw_file = item.get("m_PlugInFileName")
        from_source = _absolute(raw_source)
        from_file = _absolute(raw_file)
        if from_source and from_file and from_source != from_file:
            raise ValueError("HOST_REGISTRY_SOURCE_CONFLICT")
        # A relative file field is consistent only when it names the same script.
        if (
            from_source
            and isinstance(raw_file, str)
            and raw_file.strip()
            and not from_file
            and Path(raw_file.strip()).name != Path(from_source).name
        ):
            raise ValueError("HOST_REGISTRY_SOURCE_CONFLICT")
        resolved = from_source or from_file
        if resolved is None:
            raise ValueError("HOST_REGISTRY_SOURCE_NOT_ABSOLUTE")
        matches.append(
            {
                "title": wanted,
                "source_path": resolved,
                "source_field": "m_SourcePath" if from_source else "m_PlugInFileName",
                "source_type": str(item.get("m_SourceType") or ""),
                "base_menu": str(item.get("m_BaseMenuTreeByObjectName") or ""),
            }
        )
    if not matches:
        raise ValueError("PLUGIN_ENTRY_NOT_REGISTERED")
    sources = {entry["source_path"] for entry in matches}
    if len(sources) != 1:
        raise ValueError("HOST_REGISTRY_AMBIGUOUS")
    entry = matches[0]
    if not entry["source_path"].lower().replace("\\", "/").endswith(ENTRY_SUFFIXES):
        raise ValueError("PLUGIN_ENTRY_SUFFIX_INVALID")
    digest_verified = None
    if expected_source is not None:
        expected = Path(expected_source).resolve()
        if Path(entry["source_path"]).resolve() != expected:
            raise ValueError("PLUGIN_ENTRY_SOURCE_MISMATCH")
    if expected_sha256 is not None:
        import hashlib

        actual = hashlib.sha256(Path(entry["source_path"]).read_bytes()).hexdigest()
        digest_verified = actual == expected_sha256
        if not digest_verified:
            raise ValueError("PLUGIN_ENTRY_DIGEST_MISMATCH")
    return {
        **entry,
        "bom": bom,
        "entries_scanned": len(payload["plugins"]),
        "duplicates": len(matches),
        "digest_verified": digest_verified,
    }


def wakeup_command_once(
    client,
    *,
    request_id: str,
    settings_path: str | Path = PUBLIC_PLUGIN_SETTINGS,
    entry_title: str | None = None,
    expected_source: str | Path | None = None,
    expected_sha256: str | None = None,
    timeout: float | None = None,
) -> dict[str, Any]:
    """One ticket-free wakeup of the exact registered entry; this helper never retries (CD-046).

    A timeout is delivery uncertainty, not a reason to publish or wake again: the caller observes
    the receipt afterwards. No bootstrap payload is attached, so the invocation cannot be
    mistaken for a bootstrap ticket.
    """
    if entry_title is not None:
        entry = shadow_entry_identity(
            settings_path,
            title=entry_title,
            expected_source=expected_source,
            expected_sha256=expected_sha256,
        )
    else:
        entry = select_entry(v3_entries(settings_path), None)
    path = menu_path_for({"title": entry["title"], "base_menu": entry.get("base_menu", "")})
    invocation = client.invoke_reviewed_menu(request_id, menu_path=path, timeout=timeout)
    return {
        "entry": entry,
        "menu_path": path,
        "invocation": invocation,
        "wakeups": 1,
        "repeat_allowed": False,
        "bootstrap_payload": None,
    }
