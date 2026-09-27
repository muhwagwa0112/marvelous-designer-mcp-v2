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


def rollback_closed_readonly(*, run_root, run_id, dispatcher, ownership, private_root, settings_path):
    """Reprove exited close-only history before the existing exact registration inverse.

    No document trust or job outcome is changed. A close receipt alone is insufficient;
    current process absence, broker absence, original lineage and full history are required.
    """
    from scripts.native_driver_support import latest_attempt
    from scripts.native_driver_teardown import owned_readonly_scope, _require_broker_absent, _abort_receipt
    started = False
    try:
        previous = json.loads(latest_attempt(Path(run_root), run_id, "close-owned-readonly").read_bytes())
        if (previous.get("status") != "closed_owned_readonly"
                or previous.get("md", {}).get("closed") is not True
                or previous.get("broker", {}).get("stopped") is not True):
            raise ValueError("READONLY_NORMAL_CLOSE_RECEIPT_REQUIRED")
        with owned_readonly_scope(run_root=run_root, run_id=run_id, dispatcher=dispatcher,
                                 ownership=ownership, exited=True) as scope:
            _require_broker_absent(scope.install["authority_root"])
            proof = scope.recheck(exited=True)
            if proof != previous.get("proof"):
                raise ValueError("READONLY_CLOSED_HISTORY_CHANGED")
            started = True
            result = rollback_registration(scope.install, run_id=run_id, private_root=private_root,
                                           settings_path=settings_path)
            payload = {**result, "close_only_proof": proof, "document_trust_unchanged": True,
                       "job_outcomes_preserved": True, "restored": False, "trusted_document_proof": False}
    except Exception as error:
        payload = {"status": "residual", "reason_code": str(error), "error_type": type(error).__name__,
                   "candidate_entry_retained": None if started else True, "md_close_attempted": False,
                   "document_trust_unchanged": True}
    return _abort_receipt(run_root, run_id, "rollback-closed-readonly", payload)
