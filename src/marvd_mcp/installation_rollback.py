"""Remove only an unchanged candidate addition when unrelated settings moved."""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path

from .atomic import atomic_write_bytes, sha256_file


def inverse_plugin_addition(before: bytes, installed: bytes, current: bytes) -> bytes:
    old, added, now = (json.loads(raw.decode("utf-8-sig")) for raw in (before, installed, current))
    previous = old.get("plugins", [])
    after = added.get("plugins", [])
    if len(after) != len(previous) + 1 or after[:-1] != previous:
        raise ValueError("INSTALL_WAS_NOT_ADD_ONLY")
    entry = after[-1]

    def normalized_paths(row):
        # MD rewrites these Windows paths to forward slashes on normal exit.
        # No other field, spelling, or path component may change.
        result = dict(row)
        for key in ("m_SourcePath", "m_PlugInFileName"):
            if isinstance(result.get(key), str):
                result[key] = result[key].replace("\\", "/")
        return result

    matches = [
        i
        for i, row in enumerate(now.get("plugins", []))
        if normalized_paths(row) == normalized_paths(entry)
    ]
    if len(matches) != 1:
        raise ValueError("CANDIDATE_ENTRY_CHANGED_OR_AMBIGUOUS")
    del now["plugins"][matches[0]]
    return (json.dumps(now, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def inverse_mcp_addition(before: bytes, installed: bytes, current: bytes, name: str) -> bytes:
    if not re.fullmatch(r"[a-z][a-z0-9-]+", name) or name in {
        "marvelous-designer",
        "marvelous-designer-v2",
    }:
        raise ValueError("DISTINCT_CANDIDATE_NAME_REQUIRED")
    old, added, now = (
        tomllib.loads(raw.decode("utf-8-sig")) for raw in (before, installed, current)
    )
    if name in old.get("mcp_servers", {}) or name not in added.get("mcp_servers", {}):
        raise ValueError("INSTALL_WAS_NOT_ADD_ONLY")
    entry = added["mcp_servers"][name]
    if now.get("mcp_servers", {}).get(name) != entry:
        raise ValueError("CANDIDATE_ENTRY_CHANGED_OR_AMBIGUOUS")
    lines = current.decode("utf-8-sig").splitlines(keepends=True)
    headers = {
        f"[mcp_servers.{name}]",
        f'["mcp_servers".{name}]',
        f'[mcp_servers."{name}"]',
        f'["mcp_servers"."{name}"]',
    }
    starts = [i for i, line in enumerate(lines) if line.strip() in headers]
    if len(starts) != 1:
        raise ValueError("CANDIDATE_TABLE_LAYOUT_UNSUPPORTED")
    start = starts[0]
    end = next(
        (i for i in range(start + 1, len(lines)) if lines[i].lstrip().startswith("[")), len(lines)
    )
    result = "".join(lines[:start] + lines[end:]).encode("utf-8")
    expected = json.loads(json.dumps(now))
    del expected["mcp_servers"][name]
    actual = tomllib.loads(result.decode())
    if not expected["mcp_servers"]:
        expected.pop("mcp_servers")
    if actual != expected:
        raise ValueError("INVERSE_REMOVAL_CHANGED_UNRELATED_SETTINGS")
    return result


def rollback_added_entries(receipt_path: Path) -> dict:
    """Precompute all inverses and recheck hashes before writing any target."""
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    if receipt.get("mode") != "shadow_v3" or not receipt.get("shadow_name"):
        raise ValueError("ADD_ONLY_ROLLBACK_RECEIPT_REQUIRED")
    changes = []
    for item in receipt["targets"]:
        path, backup, post = Path(item["path"]), Path(item["backup"]), Path(item["post_backup"])
        if sha256_file(backup) != item["pre_sha256"] or sha256_file(post) != item["post_sha256"]:
            raise ValueError("ROLLBACK_BACKUP_HASH_MISMATCH")
        raw = path.read_bytes()
        if path.name == "pluginSettings.json":
            value = inverse_plugin_addition(backup.read_bytes(), post.read_bytes(), raw)
        elif path.suffix == ".toml":
            value = inverse_mcp_addition(
                backup.read_bytes(), post.read_bytes(), raw, receipt["shadow_name"]
            )
        else:
            raise ValueError("ROLLBACK_TARGET_UNSUPPORTED")
        changes.append((path, raw, value))
    if any(path.read_bytes() != raw for path, raw, _ in changes):
        raise ValueError("ROLLBACK_TARGET_CHANGED_DURING_PREPARATION")
    for path, _, value in changes:
        atomic_write_bytes(path, value)
    return {
        "candidate_entries_removed": True,
        "unrelated_settings_preserved": True,
        "targets": [{"path": str(p), "sha256": sha256_file(p)} for p, _, _ in changes],
        "bundles_and_evidence_retained": True,
    }
