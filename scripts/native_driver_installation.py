"""Hash-bound rollback of one run's exact plugin-only registration delta."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path


def _hash(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def validate_cached_registration(installation):
    """Read/compare the original settings, title and wrapper; never repair registration."""
    from marvd_mcp.shared.bootstrap import bundled_profile, verify_bundle, verify_registered_wrapper

    manifest = verify_bundle(installation["bundle_root"], installation["bundle_id"])
    profile = bundled_profile(manifest)
    if installation["plugin_title"] != profile["title"]:
        raise ValueError("CACHED_PLUGIN_TITLE_CHANGED")
    verify_registered_wrapper(
        installation["registration"]["settings_path"],
        installation["wrapper_path"],
        installation["wrapper_sha256"],
        plugin_title=installation["plugin_title"],
    )


def validate_candidate_preflight(
    preflight,
    *,
    run_id,
    md_executable,
    md_exe_sha256,
    candidate_snapshot,
    deployment_destination,
    launch=None,
):
    """Pure receipt checks; optional launch must postdate the actual clean observation."""
    from marvd_mcp.shared.protocol import timestamp

    if (
        preflight.get("run_id") != run_id
        or preflight.get("stage") != "preflight"
        or preflight.get("status") != "clean"
        or preflight.get("instances") != []
        or preflight.get("md_installed") is not True
        or preflight.get("md_exe_sha256") != md_exe_sha256
        or Path(preflight["md_executable"]).resolve() != Path(md_executable).resolve()
        or Path(preflight["candidate_snapshot"]).resolve() != Path(candidate_snapshot).resolve()
        or Path(preflight["deployment_destination"]).resolve()
        != Path(deployment_destination).resolve()
    ):
        raise ValueError("CANDIDATE_PREFLIGHT_SCOPE_MISMATCH")
    observed = timestamp(preflight["observed_at"])
    if launch is not None and (
        launch.get("run_id") != run_id
        or launch.get("md_exe_sha256") != md_exe_sha256
        or Path(launch["md_executable"]).resolve() != Path(md_executable).resolve()
        or not observed <= timestamp(launch["launched_at"]) <= timestamp(launch["creation_time"])
    ):
        raise ValueError("CANDIDATE_PREFLIGHT_NOT_BEFORE_LAUNCH")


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
    if (
        receipt.get("run_id") != run_id
        or receipt.get("bundle_id") != installation["bundle_id"]
        or receipt.get("wrapper_path") != installation["wrapper_path"]
        or receipt.get("mode") != "shadow_v3"
        or receipt.get("plugin_only") is not True
        or len(receipt.get("targets", [])) != 1
    ):
        raise ValueError("ROLLBACK_INSTALLATION_BINDING_MISMATCH")
    target = receipt["targets"][0]
    path, before_path, post_path = map(
        Path, (target["path"], target["backup"], target["post_backup"])
    )
    if (
        path.resolve() != Path(settings_path).resolve()
        or path.name != "pluginSettings.json"
        or before_path.resolve() != backup_root / "pluginSettings.json"
        or post_path.resolve() != backup_root / "pluginSettings.post.json"
        or any(p.is_symlink() for p in (path, before_path, post_path))
    ):
        raise ValueError("ROLLBACK_TARGET_SCOPE_MISMATCH")
    if (
        _hash(before_path) != target["pre_sha256"]
        or _hash(post_path) != target["post_sha256"]
        or target["pre_sha256"] != registration["pre_sha256"]
        or target["post_sha256"] != registration["post_sha256"]
    ):
        raise ValueError("ROLLBACK_BACKUP_HASH_MISMATCH")
    before, installed, current = before_path.read_bytes(), post_path.read_bytes(), path.read_bytes()
    added = json.loads(installed.decode("utf-8-sig"))["plugins"][-1]
    if (
        added.get("m_SourcePath") != installation["wrapper_path"]
        or added.get("m_PlugInFileName") != installation["wrapper_path"]
        or added.get("m_PlugInTitle") != installation["plugin_title"]
    ):
        raise ValueError("ROLLBACK_ENTRY_BINDING_MISMATCH")
    # Pure inverse validates that this was exactly one appended, still-unchanged entry.
    inverse_plugin_addition(before, installed, current)
    if hashlib.sha256(current).hexdigest() == target["post_sha256"]:
        result = rollback_shadow(receipt_path)
        method = "exact_post_hash_restore"
    else:
        result = rollback_added_entries(receipt_path)
        method = "exact_entry_inverse_preserving_unrelated_edits"
    return {
        "status": "rolled_back",
        "method": method,
        "result": result,
        "plugin_only": True,
        "run_id": run_id,
        "receipt_path": str(receipt_path),
    }


def rollback_closed_readonly(
    *, run_root, run_id, dispatcher, ownership, private_root, settings_path
):
    """Reprove exited close-only history before the existing exact registration inverse.

    No document trust or job outcome is changed. A close receipt alone is insufficient;
    current process absence, broker absence, original lineage and full history are required.
    """
    from scripts.native_driver_support import latest_attempt
    from scripts.native_driver_teardown import (
        _abort_receipt,
        _require_broker_absent,
        owned_readonly_scope,
    )

    started = False
    try:
        previous = json.loads(
            latest_attempt(Path(run_root), run_id, "close-owned-readonly").read_bytes()
        )
        if (
            previous.get("status") != "closed_owned_readonly"
            or previous.get("md", {}).get("closed") is not True
            or previous.get("broker", {}).get("stopped") is not True
        ):
            raise ValueError("READONLY_NORMAL_CLOSE_RECEIPT_REQUIRED")
        with owned_readonly_scope(
            run_root=run_root,
            run_id=run_id,
            dispatcher=dispatcher,
            ownership=ownership,
            exited=True,
        ) as scope:
            from scripts.native_driver_broker import ServiceAcquisition

            original = ServiceAcquisition(run_root, run_id).recorded()
            if original is None or original != previous["broker"].get("original_acquisition"):
                raise ValueError("READONLY_ORIGINAL_BROKER_ACQUISITION_CHANGED")
            process_exits = _require_broker_absent(scope.install["authority_root"], original)
            proof = scope.recheck(exited=True)
            if proof != previous.get("proof"):
                raise ValueError("READONLY_CLOSED_HISTORY_CHANGED")
            started = True
            result = rollback_registration(
                scope.install, run_id=run_id, private_root=private_root, settings_path=settings_path
            )
            payload = {
                **result,
                "close_only_proof": proof,
                "document_trust_unchanged": True,
                "broker_process_exits": process_exits,
                "job_outcomes_preserved": True,
                "restored": False,
                "trusted_document_proof": False,
            }
    except Exception as error:
        payload = {
            "status": "residual",
            "reason_code": str(error),
            "error_type": type(error).__name__,
            "candidate_entry_retained": None if started else True,
            "md_close_attempted": False,
            "document_trust_unchanged": True,
        }
    return _abort_receipt(run_root, run_id, "rollback-closed-readonly", payload)
