"""Hash-bound rollback of one run's exact plugin-only registration delta."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path


def _hash(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def rollback_registration(installation, *, run_id, private_root, settings_path):
    """Caller holds the native guard and has established a stopped broker/settled scope."""
    from marvd_mcp.install_v3 import rollback_shadow
    from marvd_mcp.installation_rollback import inverse_plugin_addition, rollback_added_entries

    if installation.get("run_id") != run_id:
        raise ValueError("ROLLBACK_RUN_MISMATCH")
    deployment = Path(installation["deployment_path"]).resolve()
    if not deployment.is_relative_to(Path(private_root).resolve()):
        raise ValueError("ROLLBACK_PRIVATE_ROOT_MISMATCH")
    registration = installation["registration"]
    receipt_path = Path(registration["rollback_receipt_path"])
    backup_root = deployment.parent / "backup"
    if receipt_path.resolve() != backup_root / "rollback.json" or receipt_path.is_symlink():
        raise ValueError("ROLLBACK_RECEIPT_SCOPE_MISMATCH")
    if _hash(receipt_path) != registration["rollback_receipt_sha256"]:
        raise ValueError("ROLLBACK_RECEIPT_HASH_MISMATCH")
    receipt = json.loads(receipt_path.read_bytes())
    if (receipt.get("run_id") != run_id or receipt.get("bundle_id") != installation["bundle_id"]
            or receipt.get("wrapper_path") != installation["wrapper_path"]
            or receipt.get("mode") != "shadow_v3" or receipt.get("plugin_only") is not True
            or len(receipt.get("targets", [])) != 1):
        raise ValueError("ROLLBACK_INSTALLATION_BINDING_MISMATCH")
    target = receipt["targets"][0]
    path, before_path, post_path = map(Path, (target["path"], target["backup"], target["post_backup"]))
    if (path.resolve() != Path(settings_path).resolve() or path.name != "pluginSettings.json"
            or before_path.resolve() != backup_root / "pluginSettings.json"
            or post_path.resolve() != backup_root / "pluginSettings.post.json"
            or any(p.is_symlink() for p in (path, before_path, post_path))):
        raise ValueError("ROLLBACK_TARGET_SCOPE_MISMATCH")
    if (_hash(before_path) != target["pre_sha256"] or _hash(post_path) != target["post_sha256"]
            or target["pre_sha256"] != registration["pre_sha256"]
            or target["post_sha256"] != registration["post_sha256"]):
        raise ValueError("ROLLBACK_BACKUP_HASH_MISMATCH")
    before, installed, current = before_path.read_bytes(), post_path.read_bytes(), path.read_bytes()
    added = json.loads(installed.decode("utf-8-sig"))["plugins"][-1]
    if (added.get("m_SourcePath") != installation["wrapper_path"]
            or added.get("m_PlugInFileName") != installation["wrapper_path"]
            or added.get("m_PlugInTitle") != installation["plugin_title"]):
        raise ValueError("ROLLBACK_ENTRY_BINDING_MISMATCH")
    # Pure inverse validates that this was exactly one appended, still-unchanged entry.
    inverse_plugin_addition(before, installed, current)
    if hashlib.sha256(current).hexdigest() == target["post_sha256"]:
        result = rollback_shadow(receipt_path)
        method = "exact_post_hash_restore"
    else:
        result = rollback_added_entries(receipt_path)
        method = "exact_entry_inverse_preserving_unrelated_edits"
    return {"status": "rolled_back", "method": method, "result": result,
            "plugin_only": True, "run_id": run_id, "receipt_path": str(receipt_path)}
