"""Reactivate an installed deployment without rebuilding or migrating its state."""

from __future__ import annotations

import json
import os
from pathlib import Path

from .atomic import atomic_write_bytes, sha256_file
from .lock import InterProcessLock
from .shared.bootstrap import bundle_title, bundled_profile, verify_bundle
from .shared.codec import digest, loads
from .shared.config_codec import (
    absolute_path,
    compute_config_digest,
    load_bridge_config,
    read_secret,
)
from .shared.protocol import strict_uuid


def _path(value) -> Path:
    return absolute_path(str(value)).resolve(strict=True)


def _json_bytes(value) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def _installed_deployment(root: Path, anchor_path: Path):
    anchor_path = _path(anchor_path)
    anchor = anchor_path.parent
    if anchor_path.name != "deployment.json" or anchor.parent != root / "deployments":
        raise ValueError("DEPLOYMENT_OUTSIDE_INSTALLATION")
    strict_uuid(anchor.name)
    raw = anchor_path.read_bytes()
    record = loads(raw)
    if not isinstance(record, dict) or _path(record["deployment_path"]) != anchor_path:
        raise ValueError("DEPLOYMENT_ANCHOR_MISMATCH")
    if record.get("registration_performed") is not True:
        raise ValueError("PREVIOUS_REGISTERED_DEPLOYMENT_REQUIRED")
    sidecar = _path(record["sidecar_path"])
    if sidecar != anchor / "bridge-v3.json":
        raise ValueError("DEPLOYMENT_SIDECAR_OUTSIDE_ANCHOR")
    config = load_bridge_config(sidecar)
    if config != record["config"] or compute_config_digest(config) != record["config_sha256"]:
        raise ValueError("DEPLOYMENT_CONFIG_HASH_MISMATCH")
    deployment_id = digest(
        {
            "bundle_id": record["bundle_id"],
            "sidecar": str(sidecar),
            "config_sha256": record["config_sha256"],
        }
    )
    bundle = _path(record["bundle_root"])
    wrapper = _path(record["wrapper_path"])
    if bundle != root / "bundles" / ("v3-" + deployment_id) or wrapper != bundle / "dispatch_v3.py":
        raise ValueError("DEPLOYMENT_BUNDLE_OUTSIDE_INSTALLATION")
    manifest = verify_bundle(bundle, record["bundle_id"])
    profile = bundled_profile(manifest)
    if (
        sha256_file(wrapper) != record["wrapper_sha256"]
        or config["plugin_bundle_sha256"] != record["bundle_id"]
        or config["shared_codec_sha256"] != manifest["files"]["shared/codec.py"]
        or config["server_bundle_sha256"] != manifest["server_bundle_sha256"]
        or record["plugin_title"] != bundle_title(bundle)
        or record["profile_version"] != profile["version"]
        or tuple(record["accepted_command_versions"]) != profile["accepted_versions"]
    ):
        raise ValueError("DEPLOYMENT_BUNDLE_IDENTITY_MISMATCH")
    state = _path(config["state_root"])
    if state not in {anchor / "state" / "v3", root / "states" / anchor.name / "v3"}:
        raise ValueError("DEPLOYMENT_STATE_OUTSIDE_INSTALLATION")
    read_secret(config)  # Read-only: never provision or replace a previous deployment's key.
    if absolute_path(record["broker_root"]) != root / "broker":
        raise ValueError("DEPLOYMENT_BROKER_ROOT_MISMATCH")
    if (
        profile["authority_root"] is not None
        and absolute_path(profile["authority_root"]) != root / "broker"
    ):
        raise ValueError("DEPLOYMENT_AUTHORITY_ROOT_MISMATCH")
    registration = _path(record["registration_path"])
    if registration == root / "deployment.json" or any(
        registration.is_relative_to(root / name)
        for name in ("deployments", "bundles", "states", "native-bootstrap", "broker")
    ):
        # The registry is a host-owned target, never a bundle/state/anchor file.
        raise ValueError("DEPLOYMENT_REGISTRATION_TARGET_INVALID")
    _validate_bootstrap(root, record, registration, sidecar, wrapper, bundle)
    return record, raw, anchor_path, registration


def _validate_bootstrap(root, record, registration, sidecar, wrapper, bundle):
    path = _path(record["native_bootstrap_binding"])
    if not path.is_relative_to(root / "native-bootstrap"):
        raise ValueError("DEPLOYMENT_BOOTSTRAP_OUTSIDE_INSTALLATION")
    product = loads(path.read_bytes())
    binding = product["binding"]
    if product["schema_version"] != 1 or digest(binding) != product["binding_id"]:
        raise ValueError("DEPLOYMENT_BOOTSTRAP_BINDING_MISMATCH")
    for key, expected in (
        ("wrapper", wrapper),
        ("sidecar", sidecar),
        ("manifest", bundle / "manifest.json"),
    ):
        if (
            _path(binding[key + "_path"]) != expected
            or sha256_file(expected) != binding[key + "_sha256"]
        ):
            raise ValueError("DEPLOYMENT_BOOTSTRAP_FILE_MISMATCH:" + key)
    if (
        _path(binding["registration_path"]) != registration
        or binding["bundle_id"] != record["bundle_id"]
        or binding["config_sha256"] != record["config_sha256"]
        or binding["plugin_title"] != record["plugin_title"]
    ):
        raise ValueError("DEPLOYMENT_BOOTSTRAP_IDENTITY_MISMATCH")
    dll = _path(product["dll_path"])
    if dll.parent != path.parent or sha256_file(dll) != product["dll_sha256"]:
        raise ValueError("DEPLOYMENT_BOOTSTRAP_DLL_MISMATCH")
    # Validate the saved product without loading its DLL or invoking a host hook.
    fields = ["executable", "python_dll"]
    if binding.get("qt_startup"):
        fields.extend(["qt_core", "qt_gui", "qt_widgets"])
    for field in fields:
        if sha256_file(_path(binding[field + "_path"])) != binding[field + "_sha256"]:
            raise ValueError("DEPLOYMENT_BOOTSTRAP_HOST_CHANGED:" + field)
    from .broker.named_pipe import current_identity

    if binding["owner_sid"] != current_identity().sid:
        raise ValueError("DEPLOYMENT_BOOTSTRAP_OWNER_MISMATCH")


def _require_md_closed():
    import psutil

    # Read names without requesting executable paths: access denial on an exe
    # query must not silently hide a running MD process from this installer gate.
    for process in psutil.process_iter(["name"], ad_value=None):
        name = process.info.get("name")
        if not isinstance(name, str) or not name:
            if not process.is_running():
                continue
            # Protected Windows processes can have an empty psutil name while
            # the local WMI inventory exposes their real name (Secure System).
            # Observe it independently; never assume an unnamed process is safe.
            import pythoncom
            import win32com.client

            pythoncom.CoInitialize()
            try:
                services = win32com.client.Dispatch("WbemScripting.SWbemLocator").ConnectServer(
                    ".", "root\\cimv2"
                )
                rows = list(
                    services.ExecQuery(
                        "SELECT ProcessId, Name FROM Win32_Process WHERE "
                        f"ProcessId={int(process.pid)}"
                    )
                )
                name = str(rows[0].Name) if len(rows) == 1 and rows[0].Name is not None else None
            finally:
                rows = services = None
                pythoncom.CoUninitialize()
            if not isinstance(name, str) or not name.strip():
                if not process.is_running():
                    continue
                raise RuntimeError("MD_PROCESS_STATE_UNOBSERVED")
        if name.lower().startswith("marvelousdesigner"):
            raise RuntimeError("MD_MUST_BE_CLOSED_FOR_ACTIVATION")


def _entry(settings, title):
    rows = settings.get("plugins") if isinstance(settings, dict) else None
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ValueError("PLUGIN_REGISTRATION_INVALID")
    matches = [i for i, row in enumerate(rows) if row.get("m_PlugInTitle") == title]
    if len(matches) != 1:
        raise ValueError("PLUGIN_REGISTRATION_MISSING_OR_AMBIGUOUS")
    return rows, matches[0]


def _undo_registration(path, before, after, old_entry, new_entry):
    current = path.read_bytes()
    if current == before:
        return
    if current == after:
        restored = before
    else:
        # Preserve a concurrent edit to unrelated entries even during compensation.
        settings = loads(current.decode("utf-8-sig"))
        rows, index = _entry(settings, new_entry["m_PlugInTitle"])
        if rows[index] == old_entry:
            return
        if rows[index] != new_entry:
            raise ValueError("OWN_PLUGIN_REGISTRATION_CHANGED_DURING_ACTIVATION")
        rows[index] = old_entry
        restored = _json_bytes(settings)
    if path.read_bytes() != current:
        raise ValueError("REGISTRATION_CHANGED_DURING_ACTIVATION_ROLLBACK")
    atomic_write_bytes(path, restored)


def activate_deployment(*, destination: Path, deployment_path: Path) -> dict:
    """Switch two local targets with atomic replacements and guarded compensation.

    This is not a crash-atomic multi-file transaction. No journal, deployment
    record, immutable bundle, state database or application config is rewritten.
    """
    if os.name != "nt":
        raise ValueError("WINDOWS_REQUIRED")
    root = _path(destination)
    stable = root / "deployment.json"
    if _path(stable) != stable:
        raise ValueError("STABLE_DEPLOYMENT_POINTER_INVALID")
    with InterProcessLock("shadow-install", directory=root / "locks"):
        _require_md_closed()
        before = stable.read_bytes()
        selected = loads(before)
        current, _, current_anchor, registration = _installed_deployment(
            root, selected["deployment_path"]
        )
        if current != selected:
            raise ValueError("STABLE_DEPLOYMENT_ANCHOR_MISMATCH")
        target, target_raw, target_anchor, target_registration = _installed_deployment(
            root, deployment_path
        )
        if target_registration != registration or target["plugin_title"] != current["plugin_title"]:
            raise ValueError("DEPLOYMENT_REGISTRATION_OWNERSHIP_MISMATCH")
        registry_before = registration.read_bytes()
        settings = loads(registry_before.decode("utf-8-sig"))
        rows, index = _entry(settings, current["plugin_title"])
        old_entry = dict(rows[index])
        if old_entry.get("m_SourceType") != "script" or any(
            _path(old_entry.get(key)) != _path(current["wrapper_path"])
            for key in ("m_SourcePath", "m_PlugInFileName")
        ):
            raise ValueError("EXISTING_PLUGIN_REGISTRATION_PROTECTED")
        new_entry = {
            **old_entry,
            "m_SourcePath": Path(target["wrapper_path"]).as_posix(),
            "m_PlugInFileName": Path(target["wrapper_path"]).as_posix(),
        }
        rows[index] = new_entry
        registry_after = _json_bytes(settings)
        attempted = []
        try:
            for path, old, new in (
                (registration, registry_before, registry_after),
                (stable, before, target_raw),
            ):
                _require_md_closed()
                if path.read_bytes() != old:
                    raise ValueError("ACTIVATION_TARGET_CHANGED")
                if current_anchor == target_anchor:
                    continue
                attempted.append(path)
                atomic_write_bytes(path, new)
                if path.read_bytes() != new:
                    raise ValueError("ACTIVATION_TARGET_CHANGED")
            _require_md_closed()
            if current_anchor != target_anchor and registration.read_bytes() != registry_after:
                raise ValueError("ACTIVATION_REGISTRATION_CHANGED")
        except BaseException as error:
            failures = []
            for path in reversed(attempted):
                try:
                    if path == registration:
                        _undo_registration(
                            path, registry_before, registry_after, old_entry, new_entry
                        )
                    else:
                        current_raw = stable.read_bytes()
                        if current_raw == target_raw:
                            atomic_write_bytes(stable, before)
                        elif current_raw != before:
                            raise ValueError("STABLE_DEPLOYMENT_CHANGED_DURING_ACTIVATION")
                except BaseException as undo_error:
                    failures.append(f"{path}: {undo_error}")
            if failures:
                raise RuntimeError(
                    "ACTIVATION_ROLLBACK_INCOMPLETE: " + "; ".join(failures)
                ) from error
            raise
        return {
            "status": "already_active" if current_anchor == target_anchor else "activated",
            "deployment_path": str(target_anchor),
            "previous_deployment_path": str(current_anchor),
            "stable_deployment_path": str(stable),
            "registration_path": str(registration),
            "bundle_id": target["bundle_id"],
        }
