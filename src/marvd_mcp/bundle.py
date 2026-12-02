"""Build a versioned host bundle without registration, key creation, or MD access.

``install_plugin_bundle`` is an artifact builder. The separate installer owns ACLs,
key provisioning and registration. Existing versions and sidecars are never replaced.
"""

from __future__ import annotations

import hashlib
import importlib.resources
import os
import shutil
import tempfile
import textwrap
from pathlib import Path
from typing import Any

from .shared.bootstrap import (
    CANDIDATE_ACCEPTED_VERSIONS,
    CANDIDATE_PROFILE_TITLE,
    CANDIDATE_PROFILE_VERSION,
    FINAL_CANDIDATE_PROFILE_TITLE,
    LEGACY_PROFILE_VERSION,
    bundled_profile,
    verify_bundle,
)
from .shared.codec import canonical_bytes, digest
from .shared.config_codec import absolute_path, compute_config_digest, validate_bridge_config

PLUGIN_TITLE = "MarvD MCP Dispatcher v3"
CANDIDATE_TITLE = CANDIDATE_PROFILE_TITLE
V4_ONLY_FILES = ("ipc_v4.py",)
REQUIRED_SHARED = {
    "codec.py",
    "config_codec.py",
    "bootstrap.py",
    "protocol.py",
    "build_qualification.py",
}


def compute_server_bundle_digest(source_root: str | Path | None = None) -> str:
    """Hash this running server's .py/.json resources, independent of checkout location.

    Plugin scripts are accounted for by the separate plugin bundle digest. Excluding
    the wheel's plugin resource directory makes development/wheel inventories equal.
    """
    package = (
        absolute_path(str(source_root)) / "src" / "marvd_mcp"
        if source_root is not None
        else importlib.resources.files("marvd_mcp")
    )
    inventory: dict[str, str] = {}

    def collect(directory: Any, prefix: str = "") -> None:
        for item in directory.iterdir():
            if item.name == "__pycache__" or (not prefix and item.name == "plugin"):
                continue
            relative = prefix + item.name
            if item.is_dir():
                collect(item, relative + "/")
            elif item.name.endswith((".py", ".json")):
                inventory[relative] = hashlib.sha256(item.read_bytes()).hexdigest()

    collect(package)
    return digest(inventory)


def _source_files(
    source_root: str | Path | None, profile_version: int = LEGACY_PROFILE_VERSION
) -> tuple[dict[str, bytes], str]:
    if source_root is not None:
        root = absolute_path(str(source_root))
        package = root / "src" / "marvd_mcp"
        plugins = root / "plugin"
    else:
        # Wheel files are read as package resources; no checkout-relative fallback.
        package = importlib.resources.files("marvd_mcp")
        plugins = package.joinpath("plugin")
    shared = package.joinpath("shared")
    entries = {
        item.name: item
        for item in shared.iterdir()
        if item.name.endswith(".py") or item.name == "installed_physical_calibration.json"
    }
    if not REQUIRED_SHARED.issubset(entries):
        raise FileNotFoundError(
            "Shared codec/protocol/config/bootstrap are required in the package"
        )
    files = {"shared/" + name: item.read_bytes() for name, item in entries.items()}
    files.setdefault("shared/__init__.py", b'"""Bundled stdlib host contracts."""\n')
    files["__init__.py"] = b'"""Immutable MD bridge bundle."""\n'
    for name in ("marvd_mcp_v3.py", "marvd_mcp_dispatcher.py"):
        files[name] = plugins.joinpath(name).read_bytes()
    files["ipc_v3.py"] = package.joinpath("ipc_v3.py").read_bytes()
    files["ipc_files.py"] = package.joinpath("ipc_files.py").read_bytes()
    files["results.py"] = package.joinpath("results.py").read_bytes()
    if profile_version == CANDIDATE_PROFILE_VERSION:
        # The candidate profile carries the v4 wire, the shared queue mechanics and the ctypes
        # fence helper in the same manifest-verified bundle (04.B, 04.F).
        for name in V4_ONLY_FILES:
            files[name] = package.joinpath(name).read_bytes()
    for name in ("external_native.py", "external_plugin.py", "secret_store.py"):
        files[name] = package.joinpath(name).read_bytes()
    for directory in ("state", "contracts", "docs_api"):
        for item in package.joinpath(directory).iterdir():
            if item.name.endswith(".py"):
                files[directory + "/" + item.name] = item.read_bytes()
    files["adapters/__init__.py"] = b'"""Reviewed native adapters."""\n'
    files["adapters/project.py"] = package.joinpath("adapters").joinpath("project.py").read_bytes()
    files["presets/__init__.py"] = b'"""Reviewed option metadata."""\n'
    files["output_quality.py"] = package.joinpath("output_quality.py").read_bytes()
    files["presets/export_profiles.py"] = (
        package.joinpath("presets").joinpath("export_profiles.py").read_bytes()
    )
    return files, compute_server_bundle_digest(source_root)


def _wrapper_source(sidecar: Path, bundle_id: str) -> bytes:
    # Verify bytes before executing bundled Python. The only deployment-specific
    # constants are the absolute sidecar and immutable bundle ID.
    text = f'''"""Generated MarvD v3 entry; managed by the versioned bundle builder."""
import hashlib as _h
import importlib.util as _u
import json as _j
import pathlib as _p
import sys as _s

SIDECAR_PATH = {str(sidecar)!r}
BUNDLE_ID = {bundle_id!r}
_root = _p.Path(__file__).resolve().parent
_io_root = local_io_root(_root)
_raw = (_io_root / "manifest.json").read_bytes()
if len(_raw) > 131072:
    raise RuntimeError("Bundle manifest too large")
_manifest = _j.loads(_raw)
_canonical = _j.dumps(_manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":"), \
allow_nan=False).encode("utf-8")
if _h.sha256(_canonical).hexdigest() != BUNDLE_ID:
    raise RuntimeError("Bundle manifest mismatch")
for _name, _hash in _manifest["files"].items():
    _path = (_io_root / _name).resolve()
    if _io_root not in _path.parents or _h.sha256(_path.read_bytes()).hexdigest() != _hash:
        raise RuntimeError("Bundle file mismatch")
_entry_diagnostic("bundle_verified")
_diagnostic_stage = "entry_import"
_package_name = "_marvd_v3_" + BUNDLE_ID
if _package_name not in _s.modules:
    _spec = _u.spec_from_file_location(_package_name, _root / "__init__.py", \
submodule_search_locations=[str(_root)])
    _module = _u.module_from_spec(_spec)
    _s.modules[_package_name] = _module
    _spec.loader.exec_module(_module)
_entry_name = _package_name + ".marvd_mcp_v3"
if _entry_name not in _s.modules:
    _spec = _u.spec_from_file_location(_entry_name, _root / "marvd_mcp_v3.py")
    _module = _u.module_from_spec(_spec)
    _s.modules[_entry_name] = _module
    try:
        _spec.loader.exec_module(_module)
    except BaseException:
        _s.modules.pop(_entry_name, None)
        raise
_entry_diagnostic("entry_imported")
_diagnostic_stage = "main_start"
_entry_diagnostic("main_start")
import inspect as _inspect
_main = _s.modules[_entry_name].main
_parameters = _inspect.signature(_main).parameters
_resident_supported = "resident" in _parameters or any(
    _parameter.kind == _inspect.Parameter.VAR_KEYWORD for _parameter in _parameters.values()
)
if _resident_supported:
    _main(SIDECAR_PATH, BUNDLE_ID, __file__, resident=True)
else:
    _main(SIDECAR_PATH, BUNDLE_ID, __file__)
_entry_diagnostic("main_return")
'''
    header, body = text.split('_root = ', 1)
    package = importlib.resources.files("marvd_mcp")
    diagnostic = package.joinpath("_wrapper_diagnostic.py").read_text(encoding="utf-8")
    windows_paths = package.joinpath("shared", "windows_paths.py").read_text(encoding="utf-8")
    text = (
        header
        + windows_paths
        + "\n"
        + diagnostic
        + '\n_entry_diagnostic("wrapper_entry")\n'
        + '_diagnostic_stage = "bundle_verify"\ntry:\n'
        + textwrap.indent('_root = ' + body, '    ')
        + 'except BaseException as _entry_error:\n'
        + '    _entry_diagnostic(_diagnostic_stage, _entry_error)\n'
        + '    raise\n'
    )
    return text.encode("utf-8")


def readonly_workflow_bindings(profile_id: str, *, with_qt: bool) -> dict:
    workflows = ["runtime_manifest", "scene_info"]
    if with_qt:
        workflows.extend(("qt_snapshot", "qt_animation_state", "qt_action_state", "qt_object_meta"))
    bindings = {}
    for workflow in workflows:
        binding = {
            "profile_id": profile_id,
            "kind": "workflow",
            "module": None,
            "function": None,
            "workflow": workflow,
            "effects": ["scene_read"],
            "return_rule": "GetterValue",
            "required_postconditions": [],
        }
        binding["contract_sha256"] = digest(binding)
        bindings["workflow." + workflow] = binding
    return bindings


def install_plugin_bundle(
    destination: str | Path,
    *,
    sidecar_path: str | Path,
    state_root: str | Path,
    artifact_roots: list[str | Path],
    secret_ref: str,
    profile_id: str = "core",
    source_root: str | Path | None = None,
    profile_version: int = LEGACY_PROFILE_VERSION,
    plugin_title: str | None = None,
    authority_root: str | Path | None = None,
    native_bindings: dict[str, Any] | None = None,
    domain_profiles: dict[str, Any] | None = None,
    qt_dependency_root: str | Path | None = None,
    python_stable_abi_dll: str | Path | None = None,
) -> dict[str, Any]:
    """Create files only. ``source_root`` explicitly selects development sources.

    ``native_bindings`` is installer-owned reviewed policy keyed by capability ID.
    Each binding supplies kind/module/function/workflow, effects, contract_sha256,
    and optional allowlisted option_fields. No supplied binding means probe-only.
    This does not grant approval or replace the coordinator/policy checks.
    """
    destination = absolute_path(str(destination))
    sidecar = absolute_path(str(sidecar_path))
    if sidecar.name != "bridge-v3.json":
        raise ValueError("The isolated sidecar must be named bridge-v3.json")
    if profile_version not in (LEGACY_PROFILE_VERSION, CANDIDATE_PROFILE_VERSION):
        raise ValueError("Only the legacy (3) and candidate (4) install profiles exist")
    requested_title = plugin_title
    if profile_version == CANDIDATE_PROFILE_VERSION:
        if authority_root is None:
            raise ValueError("The candidate profile requires the installation authority root")
        authority = str(absolute_path(str(authority_root)))
        plugin_title = (
            FINAL_CANDIDATE_PROFILE_TITLE if profile_id == "final-candidate" else CANDIDATE_TITLE
        )
    else:
        if authority_root is not None:
            raise ValueError("An authority root is a candidate-profile field")
        authority = None
        plugin_title = PLUGIN_TITLE
    if requested_title is not None:
        if (
            not isinstance(requested_title, str)
            or not requested_title.strip()
            or len(requested_title) > 120
            or any(ord(char) < 32 for char in requested_title)
        ):
            raise ValueError("Invalid installation plug-in title")
        if profile_version == CANDIDATE_PROFILE_VERSION and requested_title != plugin_title:
            raise ValueError("Candidate profile title is fixed by its authority contract")
        plugin_title = requested_title
    if native_bindings is not None and not isinstance(native_bindings, dict):
        raise ValueError("Native bindings must be a reviewed mapping")
    bindings = dict(native_bindings) if native_bindings is not None else {}
    if profile_id == "final-candidate":
        for capability, binding in bindings.items():
            if not isinstance(binding, dict) or binding.get("profile_id") != profile_id:
                raise ValueError("FINAL_BINDING_PROFILE_MISMATCH:" + str(capability))
    files, server_hash = _source_files(source_root, profile_version)
    if qt_dependency_root is not None:
        from .qt_dependencies import select_qt_dependency_files

        package = (
            absolute_path(str(source_root)) / "src" / "marvd_mcp"
            if source_root is not None
            else importlib.resources.files("marvd_mcp")
        )
        for name in (
            "qt_dependencies.py",
            "qt_observation.py",
            "qt_native_operations.py",
            "retopology_scope.py",
        ):
            files[name] = package.joinpath(name).read_bytes()
        selected = select_qt_dependency_files(
            qt_dependency_root, python_stable_abi_dll=python_stable_abi_dll
        )
        for name, path in selected.items():
            files["dependencies/qt/" + name] = path.read_bytes()
    for capability, binding in readonly_workflow_bindings(
        profile_id, with_qt=qt_dependency_root is not None
    ).items():
        bindings.setdefault(capability, binding)
    files["native_bindings.json"] = canonical_bytes(bindings)
    files["domain_profiles.json"] = canonical_bytes(domain_profiles or {})
    manifest = {
        "schema_version": 1,
        "protocol_version": 3,
        "server_bundle_sha256": server_hash,
        "build_source_pair": {
            "registry_module_sha256": hashlib.sha256(
                files["shared/build_qualification.py"]
            ).hexdigest(),
            "server_bundle_sha256": server_hash,
        },
        "files": {name: hashlib.sha256(data).hexdigest() for name, data in files.items()},
    }
    if profile_version == CANDIDATE_PROFILE_VERSION:
        # Profile manifest record (04.A): the candidate accepts only v4 commands and pins the
        # installation authority root the kernel must match, never one taken from a request.
        manifest["profile"] = {
            "version": CANDIDATE_PROFILE_VERSION,
            "accepted_command_versions": list(CANDIDATE_ACCEPTED_VERSIONS),
            "authority_root": authority,
            "title": plugin_title,
        }
    elif requested_title is not None:
        manifest["profile"] = {
            "version": LEGACY_PROFILE_VERSION,
            "accepted_command_versions": [LEGACY_PROFILE_VERSION],
            "authority_root": None,
            "title": plugin_title,
        }
    bundled_profile(manifest)  # build-time self-check: the profile record must be readable
    bundle_id = digest(manifest)
    config = validate_bridge_config(
        {
            "schema_version": 1,
            "protocol_version": 3,
            "profile_id": profile_id,
            "state_root": str(state_root),
            "artifact_roots": [str(path) for path in artifact_roots],
            "secret_ref": secret_ref,
            "server_bundle_sha256": server_hash,
            "plugin_bundle_sha256": bundle_id,
            "shared_codec_sha256": manifest["files"]["shared/codec.py"],
        }
    )
    for root in map(Path, config["artifact_roots"]):
        if root == destination or root in destination.parents or destination in root.parents:
            raise ValueError("Artifact roots must not overlap bundle code")
        if root == sidecar.parent or root in sidecar.parents:
            raise ValueError("Artifact roots must not contain the sidecar")
    config_bytes = canonical_bytes(config)
    # The sidecar anchor is part of the deployment identity but not the code hash.
    deployment_id = digest(
        {
            "bundle_id": bundle_id,
            "sidecar": str(sidecar),
            "config_sha256": compute_config_digest(config),
        }
    )
    target = destination / ("v3-" + deployment_id)
    wrapper = _wrapper_source(sidecar, bundle_id)
    if sidecar.exists() and sidecar.read_bytes() != config_bytes:
        raise FileExistsError(
            "Sidecar changes require a new anchor/session, never in-place replacement"
        )
    if target.exists():
        verify_bundle(target, bundle_id)
        if (target / "dispatch_v3.py").read_bytes() != wrapper:
            raise ValueError("Existing generated wrapper differs")
    else:
        destination.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix=".building-v3-", dir=destination))
        try:
            for name, raw in files.items():
                path = staging / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(raw)
            (staging / "manifest.json").write_bytes(canonical_bytes(manifest))
            (staging / "dispatch_v3.py").write_bytes(wrapper)
            # Never replace a published directory. Concurrent creators fail closed.
            staging.rename(target)
        finally:
            if staging.exists():
                if staging.resolve().parent != destination or not staging.name.startswith(
                    ".building-v3-"
                ):
                    raise ValueError("Refusing cleanup outside this bundle staging directory")
                shutil.rmtree(staging)
    sidecar.parent.mkdir(parents=True, exist_ok=True)
    if not sidecar.exists():
        # Exclusive creation; a partial sidecar is rejected by all readers.
        with sidecar.open("xb") as stream:
            stream.write(config_bytes)
            stream.flush()
            os.fsync(stream.fileno())
    return {
        "bundle_id": bundle_id,
        "bundle_root": str(target),
        "wrapper_path": str(target / "dispatch_v3.py"),
        "wrapper_sha256": hashlib.sha256(wrapper).hexdigest(),
        "sidecar_path": str(sidecar),
        "config": config,
        "config_sha256": compute_config_digest(config),
        "plugin_title": plugin_title,
        "profile_version": profile_version,
        "authority_root": authority,
        "accepted_command_versions": (
            [CANDIDATE_PROFILE_VERSION] if profile_version == CANDIDATE_PROFILE_VERSION else [3]
        ),
        "native_bindings": bindings,
        "registration_performed": False,
        "key_provisioned": False,
        "acl_configured": False,
    }
