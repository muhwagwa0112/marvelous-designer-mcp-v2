"""Drive the real Marvelous Designer host for the native layer (RW-044, RW-049..RW-052).

Stages, each one writing an immutable receipt under
<output-root>/runs/<run-id>/stages/<stage>/<attempt UUID>/ and stopping on failure:

preflight  observe MD processes (a user MD is never taken over; an unowned run stops here)
build      rebuild the candidate snapshot and its locked environment from this checkout
install    preserve existing registrations, install the candidate (v4) bundle into a
           new state root and register its entry add-only (backup + pre/post hashes)
launch     launch the candidate MD, record the launch receipt, prove ownership against the OS
bootstrap  one ticket-free reviewed click of the candidate entry, then verify its receipt
read       one real v4 domain.read of a clean store through the resident broker
bindings   capture the runtime manifest the live MD reports, for the reviewed bindings
prepare    generate the declared reference fixture and register it as the owned source
fixture    build the owned fixture natively (patterns, fabrics, save, reopen, readback)
edit       RW-049 edit job (rename + fabric + save a copy) and the RW-050 rollback of it
readback   RW-049: reopen the saved copy natively and verify the requested attributes
disconnect RW-051: a real client process exits during its job, the result is still read back
late       RW-052: broker restart after the native return, the receipt settled from storage
teardown   close the resident broker and, on request, this run own MD window
record     assemble native-run.json from the stage receipts of this run

Nothing here kills, closes or edits a process or document this run did not create, enters a
credential, accepts a dialog or performs a default cutover.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

# Resolve configuration without touching environment-specific locations at import time.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from native_driver_support import (
    UNSETTLED_COMMAND_STATES,
    DriverConfig,
    fixture_reentry,
    followon_preflight,
    latest_attempt,
    launch_reentry,
    reap_child,
    sealed_runtime_identity,
    snapshot_matches,
    write_attempt,
)

_READ_DEPENDENCIES = {}
_FIXTURE_CONTINUATION = None
_FIXTURE_HOST_CONTROLS = ()

CONFIG = DriverConfig(
    Path(__file__).resolve().parents[1],
    Path(__file__).resolve().parents[1] / "artifacts/md-mcp-final-20260926",
    str(uuid.uuid4()),
)
CANDIDATE_LABEL = "final-closeout"


def configure(config: DriverConfig):
    global CONFIG, REPO, NATIVE_ROOT, CANDIDATE_ARTIFACT_ROOT, CANDIDATE_SNAPSHOT
    global RUNTIME_MANIFEST, LIVE_RUNTIME_MANIFEST, CANDIDATE_ENVIRONMENT_ROOT
    global DEPLOYMENT_DESTINATION, MD_EXE, PROCESS_NAME, FABRIC_PRESET, FABRIC_LIBRARY
    CONFIG = config
    _READ_DEPENDENCIES.clear()
    REPO, NATIVE_ROOT = config.repo, config.run_root
    CANDIDATE_ARTIFACT_ROOT = NATIVE_ROOT / "candidate"
    CANDIDATE_SNAPSHOT = NATIVE_ROOT / "snapshot"
    RUNTIME_MANIFEST = config.runtime_manifest or (
        config.build_result.parent / "execution-inputs/runtime.json"
        if config.build_result
        else NATIVE_ROOT / "runtime-manifest.json"
    )
    LIVE_RUNTIME_MANIFEST = NATIVE_ROOT / "live-runtime-manifest.json"
    CANDIDATE_ENVIRONMENT_ROOT = (
        config.environment_root
        or config.repo.parent / ".marvd-candidate-environments" / config.run_id
    )
    DEPLOYMENT_DESTINATION = config.output_root / "private" / config.run_id
    MD_EXE = config.md_exe or NATIVE_ROOT / "MD_EXECUTABLE_NOT_DISCOVERED"
    PROCESS_NAME = MD_EXE.name
    FABRIC_PRESET = MD_EXE.parent / "Preset/Fold3D/folding fabric.zfab"
    FABRIC_LIBRARY = REPO / "artifacts/host-fixtures/checkpoint-fabrics"


configure(CONFIG)


def _receipt_path(stage: str) -> Path:
    path = latest_attempt(NATIVE_ROOT, CONFIG.run_id, stage)
    record = json.loads(path.read_text(encoding="utf-8"))
    _READ_DEPENDENCIES[path.relative_to(NATIVE_ROOT).as_posix()] = {
        "path": path.relative_to(NATIVE_ROOT).as_posix(),
        "sha256": sha256_file(path),
        "size": path.stat().st_size,
        "run_id": CONFIG.run_id,
        "stage": stage,
        "case_id": record.get("case_id"),
        "candidate_id": record.get("candidate_id") or record.get("bundle_id"),
    }
    return path


#: The owned fixture this run builds natively (M07 decision 1): two 100x150 mm patterns, two
#: different fabrics and one fabric nobody assigns. Declared here exactly as the installed
#: qualification profile declares it, so the job and this driver cannot describe it differently.
FIXTURE_SOURCE_REF = "cdwo-source"
FIXTURE_REF = "cdwo-owned"
SOURCE_FILENAME = "patterns.obj"
FIXTURE_FILENAME = "cdwo-owned.zprj"
EDIT_COPY_FILENAME = "edit-result.zprj"
DISCONNECT_COPY_FILENAME = "disconnect-copy.zprj"
LATE_COPY_FILENAME = "late-copy.zprj"
FIRST_PATTERN = "front-bodice"
SECOND_PATTERN = "back-bodice"
FIRST_PATTERN_RENAMED = "front-bodice-renamed"
SECOND_PATTERN_RENAMED = "back-bodice-renamed"
FABRIC_NAMES = ("CDWO fabric 1", "CDWO fabric 2", "CDWO fabric 3")
PATTERN_MM = (100.0, 150.0)
#: Measured 2026-09-28: the owned-fixture create action issues well over a hundred native
#: commands at roughly 4.3s each, so a 300s observation window expires while the job is still
#: healthy and the stage reports OWNED_FIXTURE_NOT_COMPLETED. The wait covers the real journey;
#: the receipt still records the elapsed time, so a genuinely stuck job stays diagnosable.
JOB_TIMEOUT_SECONDS = 900.0
#: How long a stage waits for one already-delivered click's receipt before calling it unverified.
RECEIPT_WAIT_SECONDS = 45.0


def fixture_profile() -> dict:
    """The installed qualification profile: the declared fixture, never a caller's choice."""
    return {
        "native_unit": "mm",
        "timeout_per_call": 120.0,
        "unused_fabric_name": FABRIC_NAMES[2],
        "patterns": [
            {
                "id": "front",
                "name": FIRST_PATTERN,
                "width_mm": PATTERN_MM[0],
                "height_mm": PATTERN_MM[1],
                "fabric_index": 0,
            },
            {
                "id": "back",
                "name": SECOND_PATTERN,
                "width_mm": PATTERN_MM[0],
                "height_mm": PATTERN_MM[1],
                "fabric_index": 1,
            },
        ],
        "fabrics": [{"index": index, "name": name} for index, name in enumerate(FABRIC_NAMES)],
    }


def now() -> str:
    return datetime.now(UTC).isoformat()


def sha256_file(path: Path) -> str:
    import hashlib

    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        while block := stream.read(1 << 20):
            digest.update(block)
    return digest.hexdigest()


def write_receipt(stage: str, payload: dict) -> Path:
    target = write_attempt(
        NATIVE_ROOT,
        CONFIG.run_id,
        stage,
        {"observed_at": now(), "dependencies": list(_READ_DEPENDENCIES.values()), **payload},
    )
    print(json.dumps({"stage": stage, "receipt": str(target), "status": payload.get("status")}))
    return target


def fail(stage: str, reason_code: str, **extra) -> None:
    write_receipt(stage, {**extra, "status": "stopped", "reason_code": reason_code})
    raise SystemExit(2)


def install_psutil_session_shim() -> bool:
    """psutil 7.2.2 on this host has no Process.session_id; read it from kernel32 instead.

    The value is the real Windows session id. The shim only stops host_runner.discover_host
    from raising AttributeError; pid, creation time and executable hash stay the match axes.
    """
    import ctypes

    import psutil

    if hasattr(psutil.Process, "session_id"):
        return False

    def session_id(self) -> int:
        value = ctypes.c_ulong()
        if not ctypes.windll.kernel32.ProcessIdToSessionId(self.pid, ctypes.byref(value)):
            raise OSError("ProcessIdToSessionId failed")
        return int(value.value)

    psutil.Process.session_id = session_id
    return True


def stage_preflight() -> dict:
    from marvd_mcp.qualification.host_runner import discover_host

    shim = install_psutil_session_shim()
    observation = discover_host(receipt_root=CANDIDATE_ARTIFACT_ROOT)
    running = observation["instances"]
    payload = {
        "status": "clean" if not running else "stopped",
        "md_executable": str(MD_EXE),
        "md_installed": MD_EXE.is_file(),
        "md_exe_sha256": sha256_file(MD_EXE) if MD_EXE.is_file() else None,
        "instances": running,
        "observed_at": observation["observed_at"],
        "candidate_snapshot": str(_candidate_snapshot()),
        "deployment_destination": str(DEPLOYMENT_DESTINATION),
        "psutil_session_shim": shim,
        "python": sys.version,
    }
    if running:
        fail(
            "preflight",
            "UNOWNED_RUNNING_MD",
            detail="a user MD is running; this run never takes it over",
            instances=running,
        )
    from native_driver_support import (
        BLOCKING_LIBRARY_TABS,
        pending_autosave_recoveries,
        saved_library_tabs,
    )

    payload["pending_autosave_recoveries"] = pending = (
        pending_autosave_recoveries() if os.name == "nt" else []
    )
    if pending:
        fail(
            "preflight",
            "MD_AUTOSAVE_RECOVERY_PENDING",
            pending_autosave_recoveries=pending,
            detail="MD would open an Autosave Recovery modal at start, which blocks every reviewed "
            "click (r42-r52); an owned folder is marked by its run's teardown, any other is "
            "the operator's",
        )
    payload["saved_library_tabs"] = tabs = saved_library_tabs() if os.name == "nt" else {}
    if tabs.get("current") in BLOCKING_LIBRARY_TABS:
        fail(
            "preflight",
            "MD_LIBRARY_WEB_TAB_BLOCKS_ACCESSIBILITY",
            saved_library_tabs=tabs,
            detail="MD restores the CONNECT web page as the current Library tab, which kept MD's "
            "UIA provider from answering (r42-r45); the reviewed click cannot resolve it",
        )
    write_receipt("preflight", payload)
    return payload


def _bindings(runtime_manifest: Path) -> dict:
    from marvd_mcp.config import OFFICIAL_MANIFEST_PATH
    from marvd_mcp.fixture_profiles import fixture_bindings
    from marvd_mcp.native_profiles import build_profile_bindings
    from marvd_mcp.shared.codec import loads

    runtime = loads(Path(runtime_manifest).read_bytes())
    official = loads(OFFICIAL_MANIFEST_PATH.read_bytes())
    bindings = build_profile_bindings(official, runtime, profile_id="candidate")
    bindings.update(fixture_bindings(runtime, profile_id="candidate"))
    from marvd_mcp.geometry_probe import geometry_probe_bindings
    from marvd_mcp.geometry_schema_probe import geometry_schema_bindings

    bindings.update(geometry_probe_bindings(runtime, profile_id="candidate"))
    bindings.update(geometry_schema_bindings(runtime, profile_id="candidate"))
    return bindings


def stage_bindings() -> dict:
    """Capture the runtime manifest the live MD actually reports, for the bindings to be built from.

    The reviewed bindings must describe *this* MD: a fingerprint captured in another environment
    refuses every mutation with CONTRACT_RUNTIME_FINGERPRINT_MISMATCH. Nothing is approved here -
    the manifest is copied verbatim from the read this run performed and compared, and the install
    stage is what builds the reviewed bindings from it.
    """
    _require_ready_bootstrap("bindings")
    from marvd_mcp.atomic import atomic_write_json
    from marvd_mcp.contracts import runtime_fingerprint
    from marvd_mcp.shared.codec import loads

    read = _stage("read")
    values = ((read.get("settled") or {}).get("result") or {}).get("values") or {}
    live = values.get("runtime_manifest")
    if not isinstance(live, dict):
        fail(
            "bindings",
            "LIVE_RUNTIME_MANIFEST_MISSING",
            read_receipt=str(NATIVE_ROOT / "stages/read/latest.json"),
        )
    recorded = loads(RUNTIME_MANIFEST.read_bytes())
    installed_fingerprint = _install().get("bindings_fingerprint")
    payload = {
        "status": "captured",
        "source": "domain.read workflow.runtime_manifest",
        "live_manifest": str(LIVE_RUNTIME_MANIFEST),
        "live_fingerprint": runtime_fingerprint(live),
        "recorded_manifest": str(RUNTIME_MANIFEST),
        "recorded_fingerprint": runtime_fingerprint(recorded),
        "fingerprints_differ": runtime_fingerprint(live) != runtime_fingerprint(recorded),
        "installed_fingerprint": installed_fingerprint,
        "live_matches_installed_bindings": runtime_fingerprint(live) == installed_fingerprint,
        "md_build": live.get("md_build"),
        "plugin_hash": live.get("plugin_hash"),
    }
    atomic_write_json(LIVE_RUNTIME_MANIFEST, live)
    if installed_fingerprint is not None and payload["live_matches_installed_bindings"] is not True:
        # Measured 2026-09-24: bindings built for a kernel other than the installed one let reads
        # through and refuse every mutation with CONTRACT_RUNTIME_FINGERPRINT_MISMATCH, which looked
        # like a fixture defect at the first edit. The live manifest always describes the installed
        # kernel, so the install stage has to be the one that consumes it.
        fail(
            "bindings",
            "BINDINGS_FINGERPRINT_MISMATCH",
            **payload,
            detail=(
                "the reviewed bindings in the installed bundle describe kernel "
                + str(installed_fingerprint)
                + " while the live MD reports "
                + str(payload["live_fingerprint"])
                + "; re-run install after this stage so the bundle carries the live manifest"
            ),
        )
    write_receipt("bindings", payload)
    return payload


def _candidate_snapshot() -> Path:
    if CONFIG.build_result is not None:
        return Path(json.loads(CONFIG.build_result.read_text(encoding="utf-8"))["snapshot"])
    previous = _stage_or_none("build")
    return Path(previous["snapshot"]) if previous.get("snapshot") else CANDIDATE_SNAPSHOT


def _snapshot_matches_checkout(snapshot: Path) -> bool:
    return snapshot_matches(snapshot, REPO)


def stage_build(*, force: bool, label: str) -> dict:
    """Rebuild the candidate snapshot and its locked environment from this checkout.

    The installed bundle carries the kernel (plugin/) and the server library (src/) as one hashed
    set: a source fix reaches MD only after scripts/build_candidate.py produced a new snapshot and a
    fresh environment, and the driver that installs it runs inside that environment. Nothing here
    registers, installs, launches or touches MD - it only writes under artifacts/ and the
    environment root outside the checkout.
    """
    from marvd_mcp.atomic import atomic_write_json
    from marvd_mcp.bundle import compute_server_bundle_digest

    recorded = _candidate_snapshot()
    if CONFIG.build_result is not None:
        if force:
            fail("build", "EXPLICIT_BUILD_RESULT_CANNOT_REBUILD")
        result = json.loads(CONFIG.build_result.read_text(encoding="utf-8"))
        if (
            not _snapshot_matches_checkout(recorded)
            or not Path(result["python"]).is_file()
            or sha256_file(Path(result["wheel"])) != result["wheel_sha256"]
        ):
            fail(
                "build", "SEALED_BUILD_RESULT_MISMATCH", build_result_path=str(CONFIG.build_result)
            )
        payload = {
            **result,
            "status": "current",
            "rebuild_performed": False,
            "build_result_path": str(CONFIG.build_result),
            "build_result_sha256": sha256_file(CONFIG.build_result),
            "snapshot_matches_checkout": True,
        }
        write_receipt("build", payload)
        return payload
    if not force and _snapshot_matches_checkout(recorded):
        previous = _stage("build")
        payload = {
            **previous,
            "status": "current",
            "rebuild_performed": False,
            "rebuilt_by_receipt": str(_receipt_path("build")),
        }
        write_receipt("build", payload)
        return payload
    completed = subprocess.run(
        [
            sys.executable,
            "-I",
            str(REPO / "scripts" / "build_candidate.py"),
            label,
            "--environment-root",
            str(CANDIDATE_ENVIRONMENT_ROOT),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=1800,
        cwd=str(REPO),
    )
    result = None
    for line in reversed((completed.stdout or "").strip().splitlines()):
        try:
            candidate = json.loads(line)
        except ValueError:
            continue
        if isinstance(candidate, dict) and candidate.get("snapshot"):
            result = candidate
            break
    if completed.returncode != 0 or result is None:
        fail(
            "build",
            "CANDIDATE_BUILD_FAILED",
            returncode=completed.returncode,
            stdout=(completed.stdout or "")[-1200:],
            stderr=(completed.stderr or "")[-1200:],
            label=label,
        )
    snapshot = Path(result["snapshot"])
    matches = _snapshot_matches_checkout(snapshot)
    payload = {
        "status": "rebuilt" if matches else "stopped",
        "label": label,
        "snapshot": str(snapshot),
        "python": result.get("python"),
        "wheel": result.get("wheel"),
        "wheel_sha256": result.get("wheel_sha256"),
        "snapshot_matches_checkout": matches,
        "server_bundle_sha256": compute_server_bundle_digest(),
        "rebuild_performed": True,
        "returncode": completed.returncode,
        "build_result": result,
    }
    atomic_write_json(NATIVE_ROOT / "candidate-build.json", payload)
    if not matches:
        fail("build", "CANDIDATE_BUILD_SOURCE_MISMATCH", **payload)
    write_receipt("build", payload)
    return payload


def _register_entry(
    *,
    bundle_root: Path,
    wrapper_path: Path,
    settings_path: Path,
    anchor: Path,
    title: str,
    record: dict | None = None,
) -> dict:
    """Add-only plugin entry: back up the registry first, append one entry, record hashes."""
    import hashlib

    from marvd_mcp.atomic import atomic_write_bytes, atomic_write_json
    from marvd_mcp.shared.bootstrap import (
        CANDIDATE_PROFILE_TITLE,
        FINAL_CANDIDATE_PROFILE_TITLE,
        bundled_profile,
        verify_bundle,
    )

    if title not in {CANDIDATE_PROFILE_TITLE, FINAL_CANDIDATE_PROFILE_TITLE}:
        # The candidate bundle declares its own entry title; registering it under another title
        # would make the reviewed click target an entry the bundle never claimed.
        return {"status": "stopped", "reason_code": "CANDIDATE_TITLE_MISMATCH", "title": title}

    before_raw = settings_path.read_bytes()
    settings = json.loads(before_raw.decode("utf-8-sig"))
    plugins = settings.setdefault("plugins", [])
    sources = {
        str(Path(str(item.get("m_SourcePath") or item.get("m_PlugInFileName") or "")))
        for item in plugins
    }
    if any(item.get("m_PlugInTitle") == title for item in plugins):
        return {"status": "stopped", "reason_code": "PLUGIN_TITLE_OCCUPIED"}
    if str(wrapper_path) in sources:
        return {"status": "stopped", "reason_code": "WRAPPER_ALREADY_REGISTERED"}
    if record is None:
        return {"status": "stopped", "reason_code": "CANDIDATE_DECLARATION_REQUIRED"}
    try:
        profile = bundled_profile(verify_bundle(bundle_root, record["bundle_id"]))
        if (
            record["plugin_title"] != title
            or profile["title"] != title
            or profile["version"] != 4
            or profile["authority_root"] != record["authority_root"]
            or Path(record["bundle_root"]).resolve() != bundle_root.resolve()
            or Path(record["wrapper_path"]).resolve() != wrapper_path.resolve()
            or sha256_file(wrapper_path) != record["wrapper_sha256"]
        ):
            raise ValueError("CANDIDATE_DECLARATION_MISMATCH")
    except (OSError, ValueError, KeyError, TypeError) as error:
        return {
            "status": "stopped",
            "reason_code": "CANDIDATE_DECLARATION_MISMATCH",
            "detail": str(error),
        }
    backup = anchor / "backup"
    backup.mkdir(parents=True, exist_ok=False)
    atomic_write_bytes(backup / "pluginSettings.json", before_raw)
    menu_tree = (
        plugins[0].get("m_BaseMenuTreeByObjectName")
        if plugins
        else "\ud50c\ub7ec\uadf8\uc778 / \ud50c\ub7ec\uadf8\uc778"
    )
    plugins.append(
        {
            "m_AddingPositionIndex": 1,
            "m_BaseMenuTreeByObjectName": menu_tree,
            "m_PlugInFileName": str(wrapper_path),
            "m_PlugInIconFileName": "",
            "m_PlugInTitle": title,
            "m_SourcePath": str(wrapper_path),
            "m_SourceType": "script",
        }
    )
    installed_raw = json.dumps(settings, ensure_ascii=False).encode("utf-8")
    atomic_write_bytes(backup / "pluginSettings.post.json", installed_raw)
    rollback = {
        "mode": "shadow_v3",
        "shadow_name": "marvelous-designer-final-candidate",
        "run_id": CONFIG.run_id,
        "bundle_id": record["bundle_id"],
        "wrapper_path": str(wrapper_path),
        "plugin_only": True,
        "targets": [
            {
                "path": str(settings_path),
                "backup": str(backup / "pluginSettings.json"),
                "post_backup": str(backup / "pluginSettings.post.json"),
                "pre_sha256": hashlib.sha256(before_raw).hexdigest(),
                "post_sha256": hashlib.sha256(installed_raw).hexdigest(),
            }
        ],
    }
    atomic_write_json(backup / "rollback.json", rollback)
    if settings_path.read_bytes() != before_raw:
        return {
            "status": "stopped",
            "reason_code": "PLUGIN_SETTINGS_CHANGED_BEFORE_REGISTRATION",
            "private_backup": str(backup),
        }
    atomic_write_bytes(settings_path, installed_raw)
    receipt = {
        "mode": "add_only_candidate_entry",
        "title": title,
        "settings_path": str(settings_path),
        "bundle_root": str(bundle_root),
        "wrapper_path": str(wrapper_path),
        "wrapper_sha256": sha256_file(wrapper_path),
        "backup": str(backup / "pluginSettings.json"),
        "pre_sha256": hashlib.sha256(before_raw).hexdigest(),
        "post_sha256": hashlib.sha256(installed_raw).hexdigest(),
        "post_backup": str(backup / "pluginSettings.post.json"),
        "rollback_receipt_path": str(backup / "rollback.json"),
        "rollback_receipt_sha256": sha256_file(backup / "rollback.json"),
        "entries_before": len(plugins) - 1,
        "entries_after": len(plugins),
        "user_entries_preserved": True,
    }
    atomic_write_json(backup / "registration.json", receipt)
    receipt["status"] = "registered"
    receipt["receipt_path"] = str(backup / "registration.json")
    return receipt


def _effective_runtime_manifest(default: Path) -> Path:
    """The manifest the reviewed bindings are built from: the live one this run observed.

    A manifest captured in another environment delivers fingerprints that do not match this MD,
    and every mutation is then refused by contract - correctly. So the observed manifest wins
    whenever this run has one, and the install receipt records which one was used.
    """
    return LIVE_RUNTIME_MANIFEST if LIVE_RUNTIME_MANIFEST.is_file() else default


def stage_install(*, previous: Path | None, runtime_manifest: Path) -> dict:
    from marvd_mcp.atomic import atomic_write_json
    from marvd_mcp.bundle import compute_server_bundle_digest, install_plugin_bundle
    from marvd_mcp.config import PUBLIC_PLUGIN_SETTINGS
    from marvd_mcp.contracts import runtime_fingerprint
    from marvd_mcp.security import load_or_create_secret, restrict_path_to_current_user
    from marvd_mcp.shared.bootstrap import FINAL_CANDIDATE_PROFILE_TITLE
    from marvd_mcp.shared.codec import loads

    settings = Path(PUBLIC_PLUGIN_SETTINGS)
    if settings.is_file():
        entries = json.loads(settings.read_text(encoding="utf-8-sig")).get("plugins", [])
        conflicts = [
            entry
            for entry in entries
            if entry.get("m_PlugInTitle") == FINAL_CANDIDATE_PROFILE_TITLE
        ]
        if conflicts:
            fail(
                "install",
                "NOT_RUN_PROTECTED_STATE",
                protected_entries=conflicts,
                settings_sha256=sha256_file(settings),
                private_deployment_created=False,
            )

    # The kernel fix this pass delivers only exists in a bundle that was rebuilt from these sources,
    # so the install stage owns that rebuild and refuses to install a stale snapshot (M07/K3).
    build = stage_build(force=False, label=CANDIDATE_LABEL)
    snapshot = _candidate_snapshot()
    if compute_server_bundle_digest() != compute_server_bundle_digest(str(snapshot)):
        fail(
            "install",
            "CANDIDATE_SOURCE_MISMATCH",
            detail=(
                "this driver is not running inside the rebuilt snapshot environment; re-run "
                "the stages with " + str(build.get("python"))
            ),
            snapshot=str(snapshot),
            candidate_build=build,
        )
    # The manifest the reviewed bindings are built from: the live one this run observed, so the
    # delivered fingerprints describe this kernel and these mutations can run at all.
    bindings_manifest = _effective_runtime_manifest(runtime_manifest)
    native_bindings = _bindings(bindings_manifest)
    domain_profiles = {"qualification": {"candidate": fixture_profile()}}
    policy_artifact_roots = [NATIVE_ROOT / "outputs", DEPLOYMENT_DESTINATION / "authority/fixtures"]
    sealed_policy = None
    if CONFIG.build_result is not None:
        from prepare_final_policy import load_sealed_policy

        sealed_policy = load_sealed_policy(
            CONFIG.build_result.parent / "execution-inputs",
            build,
            loads(bindings_manifest.read_bytes()),
            DEPLOYMENT_DESTINATION,
            required_binding_ids=native_bindings,
        )
        native_bindings = sealed_policy["bindings"]
        domain_profiles = sealed_policy["domain_profiles"]
        policy_artifact_roots = sealed_policy["artifact_roots"]

    retirement, fallback = None, None  # Existing shadows are never retired by this driver.
    authority_root = (
        Path(sealed_policy["fixture_layout"]["authority_root"])
        if sealed_policy
        else DEPLOYMENT_DESTINATION / "authority"
    )
    authority_root.mkdir(parents=True, exist_ok=True)
    if sealed_policy:
        from marvd_mcp.qualification.fixture_layout import provision_fixture_authority

        provision_fixture_authority(sealed_policy["fixture_layout"])
    deployment_id = str(uuid.uuid4())
    state_root = DEPLOYMENT_DESTINATION / "states" / deployment_id / "v3"
    anchor = DEPLOYMENT_DESTINATION / "deployments" / deployment_id
    state_root.mkdir(parents=True, exist_ok=True)
    restrict_path_to_current_user(state_root)
    secret = state_root / "secret-v3.bin"
    load_or_create_secret(secret)
    restrict_path_to_current_user(secret)
    record = install_plugin_bundle(
        DEPLOYMENT_DESTINATION / "bundles",
        sidecar_path=anchor / "bridge-v3.json",
        state_root=state_root,
        artifact_roots=policy_artifact_roots,
        secret_ref="file:" + str(secret),
        profile_id="final-candidate",
        source_root=None,
        profile_version=4,
        authority_root=authority_root,
        native_bindings=native_bindings,
        domain_profiles=domain_profiles,
    )
    deployment_path = anchor / "deployment.json"
    record.update(
        key_provisioned=True,
        shadow_name="marvelous-designer-final-candidate",
        fixture_fabric_assets=sealed_policy['fabric_assets'] if sealed_policy else None,
        deployment_path=str(deployment_path),
    )
    atomic_write_json(deployment_path, record)
    if record["profile_version"] != 4 or record["plugin_title"] != FINAL_CANDIDATE_PROFILE_TITLE:
        fail("install", "CANDIDATE_PROFILE_NOT_INSTALLED", record_keys=sorted(record))
    registration = _register_entry(
        bundle_root=Path(record["bundle_root"]),
        wrapper_path=Path(record["wrapper_path"]),
        settings_path=Path(PUBLIC_PLUGIN_SETTINGS),
        anchor=anchor,
        title=record["plugin_title"],
        record=record,
    )
    if registration.get("status") != "registered":
        fail(
            "install",
            "NOT_RUN_PROTECTED_STATE"
            if registration.get("reason_code") == "PLUGIN_TITLE_OCCUPIED"
            else "CANDIDATE_ENTRY_NOT_REGISTERED",
            registration=registration,
        )
    payload = {
        "status": "installed",
        "retirement": retirement,
        "retirement_fallback": fallback,
        "candidate_build": build,
        "deployment_path": str(deployment_path),
        "bundle_id": record["bundle_id"],
        "bundle_root": record["bundle_root"],
        "server_bundle_sha256": record["config"]["server_bundle_sha256"],
        "wrapper_path": record["wrapper_path"],
        "wrapper_sha256": record["wrapper_sha256"],
        "sidecar_path": record["sidecar_path"],
        "state_root": str(state_root),
        "authority_root": str(authority_root),
        "artifact_roots": [str(path) for path in policy_artifact_roots],
        "fixture_layout": sealed_policy["fixture_layout"] if sealed_policy else None,
        "fixture_source_files": sealed_policy["fixture_source_files"] if sealed_policy else None,
        "fixture_fabric_assets": sealed_policy['fabric_assets'] if sealed_policy else None,
        "secret_path": str(secret),
        "profile_version": record["profile_version"],
        "plugin_title": record["plugin_title"],
        "registered_title": registration.get("title"),
        "domain_profiles": {"qualification": sorted(fixture_profile())},
        "accepted_command_versions": record["accepted_command_versions"],
        "registration": registration,
        "runtime_manifest": str(bindings_manifest),
        "bindings_fingerprint": runtime_fingerprint(loads(bindings_manifest.read_bytes())),
        "bindings_manifest_source": (
            "live_runtime_manifest"
            if bindings_manifest == LIVE_RUNTIME_MANIFEST
            else "recorded_default"
        ),
    }
    write_receipt("install", payload)
    return payload


def _focus_window(pid: int) -> int | None:
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    found: list[int] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def collect(hwnd, _):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(hwnd):
            found.append(hwnd)
        return len(found) < 8

    user32.EnumWindows(collect, 0)
    for hwnd in found:
        user32.ShowWindow(hwnd, 9)
        user32.SetForegroundWindow(hwnd)
    return found[0] if found else None


def stage_windows() -> dict:
    """Read-only: the owned MD's visible top-level windows and which of them host a menu bar.

    The reviewed click resolves its owner window from this set. When more than one top-level window
    is visible, the one that carries the menu bar the click walks is the window it may use; a tie is
    refused. Nothing here clicks, focuses or writes - this is the measurement behind that decision.
    """
    import ctypes
    from ctypes import wintypes

    from pywinauto import Desktop

    from marvd_mcp.ui_worker import _menu_bars

    launch = _launch()
    pid = int(launch["pid"])
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    for name in ("IsWindowVisible", "IsIconic", "IsWindowEnabled", "GetWindowTextLengthW"):
        getattr(user32, name).argtypes = [wintypes.HWND]
    user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetWindow.restype = wintypes.HWND
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.GetWindowLongW.restype = wintypes.LONG
    found: list[int] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def collect(hwnd, _):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(hwnd):
            found.append(hwnd)
        return len(found) < 64

    user32.EnumWindows(collect, 0)
    rows = []
    for hwnd in found:
        title, klass = ctypes.create_unicode_buffer(512), ctypes.create_unicode_buffer(256)
        user32.GetWindowTextW(hwnd, title, 512)
        user32.GetClassNameW(hwnd, klass, 256)
        rect = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        rows.append(
            {
                "hwnd": hwnd,
                "title": title.value,
                "class": klass.value,
                "owner_hwnd": user32.GetWindow(hwnd, 4) or None,
                "iconic": bool(user32.IsIconic(hwnd)),
                "enabled": bool(user32.IsWindowEnabled(hwnd)),
                "exstyle": int(user32.GetWindowLongW(hwnd, -20)),
                "style": int(user32.GetWindowLongW(hwnd, -16)),
                "rect": [rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top],
            }
        )
    desktop = Desktop(backend="uia")
    # What the extra windows actually are: a control summary is read for every window that is not
    # the plain menu-bar host, so an unexpected foreground window is identified by name, not
    # guessed.
    for row in rows:
        try:
            element = desktop.window(handle=row["hwnd"]).wrapper_object()
            row["uia"] = {
                "control_type": element.element_info.control_type,
                "name": (element.element_info.name or "")[:200],
                "automation_id": str(element.element_info.automation_id or "")[:200],
                "children": [
                    {
                        "control_type": child.element_info.control_type,
                        "name": (child.window_text() or "")[:120],
                    }
                    for child in element.children()[:8]
                ],
            }
        except Exception as error:  # noqa: BLE001 - an unreadable element is still a measurement
            row["uia"] = {"error": type(error).__name__}
    hosts = []
    for row in rows:
        if row["owner_hwnd"]:
            continue
        try:
            _menu_bars(
                desktop.window(handle=row["hwnd"]).wrapper_object(), deadline=time.monotonic() + 3.0
            )
        except Exception:  # noqa: BLE001 - a window without a menu bar is simply not a host
            continue
        hosts.append(row["hwnd"])
    top_level = [row["hwnd"] for row in rows if not row["owner_hwnd"]]
    payload = {
        "status": "observed",
        "pid": pid,
        "windows": rows,
        "top_level_windows": top_level,
        "menu_bar_hosts": hosts,
        "foreground_hwnd": user32.GetForegroundWindow(),
        "resolution": (
            "single_top_level_window"
            if len(top_level) == 1
            else "unique_menu_bar_host"
            if len(hosts) == 1
            else "refused"
        ),
    }
    write_receipt("windows", payload)
    return payload


def stage_launch() -> dict:
    import psutil

    from marvd_mcp.process import spawn_detached
    from marvd_mcp.qualification.host_runner import (
        acquire_owned_host,
        canonical_process_identity,
        discover_host,
        load_launch_receipts,
        write_launch_receipt,
    )

    install_psutil_session_shim()
    # A run owns exactly one MD process: reuse it while it lives, end the run when it is gone.
    # The decision is written to its own stage so a refusal never replaces the owned launch
    # receipt that every later stage reads.
    prior = _run_owned_launch()
    reentry = launch_reentry(prior, alive=_instance_alive)
    if reentry["action"] != "launch":
        write_receipt(
            "launch-reentry",
            {
                **reentry,
                "status": reentry["action"],
                "owned_launch_receipt_id": prior.get("receipt_id"),
            },
        )
        if reentry["action"] == "reuse":
            return prior
        raise SystemExit(2)
    observation = discover_host(receipt_root=CANDIDATE_ARTIFACT_ROOT)
    if observation["instances"]:
        fail("launch", "UNOWNED_RUNNING_MD", instances=observation["instances"])
    install = _install()
    if CONFIG.sealed_runtime is None:
        fail("launch", "SEALED_RUNTIME_REQUIRED")
    sealed = sealed_runtime_identity(
        CONFIG.sealed_runtime, repo=REPO, deployment=Path(install["deployment_path"])
    )
    exe_sha256 = sha256_file(MD_EXE)
    started = datetime.now(UTC).isoformat()
    # Detached from this driver's console, process group and (when allowed) job object, so ending
    # an observer never ends MD (r31). The granted flags go into the launch receipt.
    process, spawn = spawn_detached([str(MD_EXE)], cwd=MD_EXE.parent)
    pid = None
    deadline = time.monotonic() + 120.0
    while time.monotonic() < deadline:
        for candidate in psutil.process_iter(["pid", "name", "exe"]):
            if (candidate.info.get("name") or "").lower() == PROCESS_NAME.lower():
                pid = int(candidate.info["pid"])
                break
        if pid is not None:
            break
        time.sleep(1.0)
    if pid is None:
        fail("launch", "MD_DID_NOT_START", launcher_pid=process.pid)
    if process.pid != pid:
        # A launch that only redirected to an already running document is not an acquisition.
        fail("launch", "LAUNCH_REDIRECT_SUSPECTED", launcher_pid=process.pid, observed_pid=pid)
    instance = psutil.Process(pid)
    kernel_identity = canonical_process_identity(pid)
    if kernel_identity["exe_sha256"] != exe_sha256:
        fail("launch", "LAUNCHED_EXECUTABLE_CHANGED", launcher_pid=process.pid)
    creation_time = kernel_identity["creation_time"]
    try:
        session_id = instance.session_id()
    except Exception:  # this psutil build does not expose the logon session
        session_id = None
    receipt = write_launch_receipt(
        pid=pid,
        creation_time=creation_time,
        exe_sha256=exe_sha256,
        candidate_id=sealed["candidate_id"],
        session_id=session_id,
        root=CANDIDATE_ARTIFACT_ROOT,
        creation_time_source=kernel_identity["creation_time_source"],
    )
    observation = discover_host(receipt_root=CANDIDATE_ARTIFACT_ROOT)
    selection = acquire_owned_host(
        observation=observation, launch=receipt, receipt_root=CANDIDATE_ARTIFACT_ROOT
    )
    payload = {
        "status": "owned" if selection["status"] == "owned" else "stopped",
        "launched_at": started,
        "launcher_pid": process.pid,
        "pid": pid,
        "spawn": spawn,
        "creation_time": creation_time,
        "session_id": session_id,
        "creation_time_source": kernel_identity["creation_time_source"],
        "md_executable": str(MD_EXE),
        "md_exe_sha256": exe_sha256,
        "launch_receipt_path": receipt["receipt_path"],
        "receipt_id": receipt["receipt_id"],
        "candidate_id": sealed["candidate_id"],
        "selection": selection,
        "observed_instances": observation["instances"],
        "receipts_on_host": len(load_launch_receipts(CANDIDATE_ARTIFACT_ROOT)),
    }
    if selection["status"] != "owned":
        fail("launch", str(selection.get("reason_code") or "NOT_OWNED"), **payload)
    write_receipt("launch", payload)
    return payload


def stage_bootstrap() -> dict:
    from marvd_mcp.config import PUBLIC_PLUGIN_SETTINGS
    from marvd_mcp.plugin_entry import shadow_entry_identity
    from marvd_mcp.shared.bootstrap import (
        BootstrapMismatch,
        bootstrap_probe,
        observe_process_identity,
    )
    from marvd_mcp.ui_worker import UIWorkerClient, UIWorkerError

    install = _install()
    launch = _launch()
    pid = int(launch["pid"])
    # The reviewed click targets the title the candidate bundle's own profile declares.
    # Measured 2026-09-27: the reviewed click walked trace_armed..focus inside 2.2s and then spent
    # the remaining 8s budget in slow UIA resolution of the menu/entry wrappers on this host, with
    # no refusal stage. The action itself is unchanged; only this caller's observation budget grows.
    ui_budget_seconds = 25.0
    client = UIWorkerClient(pid, timeout=ui_budget_seconds, plugin_title=install["plugin_title"])
    # Keep startup free of speculative UIA probes. The r3m run still timed out without an
    # early probe, then exposed UIA and bootstrapped in the same process after an independent
    # client observed it. Early contact is therefore not an established cause of the timeout.
    time.sleep(6.0)
    hwnd = _focus_window(pid)
    time.sleep(2.0)
    try:
        entry_identity = shadow_entry_identity(
            PUBLIC_PLUGIN_SETTINGS,
            title=install["plugin_title"],
            expected_source=install["wrapper_path"],
            expected_sha256=install["wrapper_sha256"],
        )
    except ValueError as error:
        fail("bootstrap", "PLUGIN_ENTRY_NOT_OURS", error=str(error))
    reply, reason = None, None
    try:
        reply = client.bootstrap_dispatcher(
            sidecar_path=install["sidecar_path"],
            wrapper_path=install["wrapper_path"],
            bundle_id=install["bundle_id"],
            expected_wrapper_sha256=install["wrapper_sha256"],
            registration_path=PUBLIC_PLUGIN_SETTINGS,
        )
    except UIWorkerError as error:
        reason = {
            "reason_code": error.reason_code,
            "delivery_uncertain": getattr(error, "delivery_uncertain", None),
        }
    # A delivered click returns before MD has necessarily finished loading the plugin, so the
    # receipt for this one challenge is observed asynchronously. Waiting for it is not a second
    # trigger: nothing is clicked or published while this loop runs.
    verified, probe = None, None
    challenge = (reply or {}).get("bootstrap_challenge")
    started_wait = time.monotonic()
    deadline = started_wait + RECEIPT_WAIT_SECONDS
    while True:
        try:
            verified = bootstrap_probe(
                install["sidecar_path"],
                pid=pid,
                wrapper_path=install["wrapper_path"],
                bundle_id=install["bundle_id"],
                expected_wrapper_sha256=install["wrapper_sha256"],
                expected_challenge=challenge,
                max_age_seconds=3600,
                observed_process=observe_process_identity(pid),
            )
            probe = {
                "verified": True,
                "bundle_id": verified["bundle_id"],
                "instance": verified["instance"],
                "observed_at": verified["observed_at"],
            }
            break
        except (FileNotFoundError, BootstrapMismatch) as pending:
            code = getattr(pending, "reason_code", type(pending).__name__)
            waiting = isinstance(pending, FileNotFoundError) or code in {
                "BOOTSTRAP_STALE",
                "BOOTSTRAP_CHALLENGE_MISMATCH",
            }
            if not waiting or reply is None or time.monotonic() >= deadline:
                probe = {"verified": False, "error": type(pending).__name__ + ": " + str(pending)}
                break
            time.sleep(0.25)
        except Exception as error:  # noqa: BLE001 - the exact mismatch is the measurement
            probe = {"verified": False, "error": type(error).__name__ + ": " + str(error)}
            break
    payload = {
        "status": "ready" if probe["verified"] else "stopped",
        "owner_hwnd": None,
        "focused_hwnd": hwnd,
        "entry": entry_identity,
        "reply": reply,
        "reason": reason,
        "probe": probe,
        "ui_budget_seconds": ui_budget_seconds,
        "receipt_wait_seconds": round(time.monotonic() - started_wait, 3),
        "process": observe_process_identity(pid),
    }
    if not probe["verified"]:
        fail("bootstrap", "BOOTSTRAP_NOT_VERIFIED", **payload)
    from native_driver_teardown import validated_bootstrap_owner

    try:
        payload["owner_hwnd"] = validated_bootstrap_owner(payload, install, verified["instance"])
    except ValueError as error:
        fail("bootstrap", "BOOTSTRAP_OWNER_UNVERIFIED", owner_error=str(error), **payload)
    write_receipt("bootstrap", payload)
    return payload


def stage_read(*, timeout: float = 180.0) -> dict:
    from marvd_mcp.broker.client import BrokerClient

    _require_ready_bootstrap("read")
    from marvd_mcp.broker.store import JobStore

    broker_environment = _ensure_broker_environment()
    install = _install()
    launch = _launch()
    root = Path(install["authority_root"])
    workflows = ["scene_info", "runtime_manifest", "list_patterns", "list_fabrics"]
    client = BrokerClient(root)
    request = {
        "deployment": install["deployment_path"],
        "pid": int(launch["pid"]),
        "workflows": workflows,
        "compute_budget_seconds": 120.0,
    }
    job = client.submit("domain.read", request)
    job_id = job.get("job_id")
    store = JobStore(root)
    settled, deadline = None, time.monotonic() + timeout
    while time.monotonic() < deadline:
        row = store.status(job_id)
        if row["state"] in {"completed", "failed", "cancelled", "unknown"}:
            settled = row
            break
        time.sleep(1.0)
    events = store.events(job_id)
    settled_state = (settled or {}).get("state")
    payload = {
        "status": "completed" if settled_state == "completed" else "stopped",
        "broker_environment": broker_environment,
        "job_id": job_id,
        "request": request,
        "job": job,
        "settled": settled,
        "event_count": len(events),
        "events": events[-12:],
        "broker": broker_environment["service"],
        "broker_acquisition_ref": broker_environment["acquisition_ref"],
        "database": str(root / "jobs.sqlite3"),
    }
    if payload["status"] != "completed":
        fail("read", "V4_READ_NOT_COMPLETED", **payload)
    write_receipt("read", payload)
    return payload


def stage_verify() -> dict:
    """Verify the bootstrap receipt this run delivered (no second trigger is sent)."""
    import json as _json

    from marvd_mcp.shared.bootstrap import bootstrap_probe, observe_process_identity

    install = _install()
    launch = _launch()
    stopped = _json.loads((_receipt_path("bootstrap")).read_text(encoding="utf-8"))
    challenge = (stopped.get("reply") or {}).get("bootstrap_challenge")
    pid = int(launch["pid"])
    verified = bootstrap_probe(
        install["sidecar_path"],
        pid=pid,
        wrapper_path=install["wrapper_path"],
        bundle_id=install["bundle_id"],
        expected_wrapper_sha256=install["wrapper_sha256"],
        expected_challenge=challenge,
        max_age_seconds=3600,
        observed_process=observe_process_identity(pid),
    )
    payload = {
        **stopped,
        "status": "ready",
        "reason_code": None,
        "probe": {
            "verified": True,
            "challenge": challenge,
            "bundle_id": verified["bundle_id"],
            "instance": verified["instance"],
            "observed_at": verified["observed_at"],
            "sidecar_path": verified["sidecar_path"],
            "wrapper_sha256": verified["wrapper_sha256"],
        },
        "verification": "bootstrap_probe(expected_challenge=this run's trigger)",
    }
    write_receipt("bootstrap", payload)
    return payload


STAGES = {
    "preflight": lambda args: stage_preflight(),
    "build": lambda args: stage_build(force=args.force_build, label=args.candidate_label),
    "install": lambda args: stage_install(
        previous=args.previous, runtime_manifest=args.runtime_manifest
    ),
    "launch": lambda args: stage_launch(),
    "windows": lambda args: stage_windows(),
    "bootstrap": lambda args: stage_bootstrap(),
    "verify": lambda args: stage_verify(),
    "read": lambda args: stage_read(timeout=args.timeout),
    "bindings": lambda args: stage_bindings(),
    "prepare": lambda args: stage_prepare(),
    "fixture": lambda args: stage_fixture(),
    "edit": lambda args: stage_edit(),
    "readback": lambda args: stage_readback(args),
    "rollback": lambda args: stage_rollback(args),
    "disconnect": lambda args: stage_disconnect(),
    "late": lambda args: stage_late(args),
    "release-orphan": lambda args: stage_release_orphan(args),
    "teardown": lambda args: stage_teardown(args),
    "rollback-installation": lambda args: stage_rollback_installation(args),
    "record": lambda args: stage_record(args),
    "submit-detached": lambda args: stage_submit_detached(args),
    "publish-once": lambda args: stage_publish_once(args),
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=sorted(STAGES))
    parser.add_argument("--previous", type=Path, default=None)
    parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--output-root", type=Path)
    parser.add_argument("--deployment", type=Path)
    parser.add_argument("--md-exe", type=Path)
    parser.add_argument("--environment-root", type=Path)
    parser.add_argument("--build-result", type=Path)
    parser.add_argument("--sealed-runtime", type=Path)
    parser.add_argument("--runtime-manifest", type=Path)
    parser.add_argument("--plan-only", action="store_true")
    parser.add_argument(
        "--fixture-host-control",
        type=Path,
        action="append",
        default=[],
        help="explicit signed post-fixture read revocation record",
    )
    parser.add_argument(
        "--fixture-continuation",
        type=Path,
        help="explicit authenticated late fixture continuation receipt",
    )
    parser.add_argument(
        "--case-records",
        type=Path,
        help="v2 case derivations and evidence refs produced for this run",
    )
    for field in (
        "source-commit",
        "source-content-manifest-sha256",
        "execution-inputs-sha256",
        "runtime-fingerprint",
        "candidate-id",
    ):
        parser.add_argument("--" + field)
    parser.add_argument(
        "--validation-context",
        type=Path,
        help="sealed v2 public context; original secret comes from deployment",
    )
    parser.add_argument("--fault-capability", choices=("rename", "save"), default="rename")
    parser.add_argument("--fault-job-id")
    parser.add_argument("--fault-output")
    parser.add_argument("--fault-phase", choices=("receipt", "no-receipt"), default="receipt")
    parser.add_argument("--fault-barrier", type=Path)
    parser.add_argument("--timeout", type=float, default=180.0)
    parser.add_argument(
        "--request",
        type=Path,
        default=None,
        help="request file for the detached submitter (RW-051)",
    )
    parser.add_argument("--kind", default="domain.plan", help="job kind for a detached submit")
    parser.add_argument("--broker-instance-id", default=None)
    parser.add_argument(
        "--plan-id", default=None, help="plan whose checkpoint the rollback stage restores"
    )
    parser.add_argument(
        "--reopen-path",
        default=None,
        help="artifact the readback stage reopens (default: the edit copy)",
    )
    parser.add_argument(
        "--reopen-expect",
        default="edit-copy",
        choices=("edit-copy", "fixture"),
        help="expectation the readback stage compares the reopened document to",
    )
    parser.add_argument(
        "--run-id",
        default=None,
        help="run identifier recorded in native-run.json (defaults to a UTC stamp)",
    )
    parser.add_argument(
        "--close-md",
        action="store_true",
        help="gracefully close the owned MD after the run (never a prompt)",
    )
    parser.add_argument(
        "--discard-owned",
        action="store_true",
        help="if the close stops at a save prompt or an unsettled slot, end the exact "
        "owned MD process and discard the run's own test document",
    )
    parser.add_argument(
        "--candidate-label",
        default=CANDIDATE_LABEL,
        help="label for a candidate rebuild (scripts/build_candidate.py)",
    )
    parser.add_argument(
        "--force-build",
        action="store_true",
        help="rebuild the candidate snapshot even when it matches this checkout",
    )
    args = parser.parse_args(argv)
    global _FIXTURE_CONTINUATION, _FIXTURE_HOST_CONTROLS
    _FIXTURE_CONTINUATION = args.fixture_continuation
    _FIXTURE_HOST_CONTROLS = tuple(args.fixture_host_control)
    if args.run_id is None:
        args.run_id = str(uuid.uuid4())
    configure(
        DriverConfig(
            args.repo.resolve(),
            (args.output_root or args.repo / "artifacts/md-mcp-final-20260926").resolve(),
            args.run_id,
            args.deployment,
            args.md_exe,
            args.runtime_manifest,
            args.environment_root,
            args.build_result,
            args.sealed_runtime,
        )
    )
    args.runtime_manifest = RUNTIME_MANIFEST
    if args.md_exe is None and not args.plan_only:
        program_files = os.environ.get("PROGRAMFILES")
        candidates = (
            []
            if not program_files
            else [
                Path(program_files) / "Marvelous Designer Personal/MarvelousDesigner_Personal.exe",
                Path(program_files)
                / "Marvelous Designer Enterprise/MarvelousDesigner_Enterprise.exe",
            ]
        )
        found = [path for path in candidates if path.is_file()]
        if len(found) == 1:
            configure(
                DriverConfig(
                    CONFIG.repo,
                    CONFIG.output_root,
                    CONFIG.run_id,
                    CONFIG.deployment,
                    found[0],
                    CONFIG.runtime_manifest,
                    CONFIG.environment_root,
                    CONFIG.build_result,
                    CONFIG.sealed_runtime,
                )
            )
    if args.plan_only:
        print(
            json.dumps(
                {
                    "stage": args.stage,
                    "repo": str(REPO),
                    "run_root": str(NATIVE_ROOT),
                    "native_executed_now": False,
                }
            )
        )
        return 0
    if args.previous is not None and Path(args.previous).is_file():
        text = Path(args.previous).read_text(encoding="utf-8").strip()
        if text.endswith(".json"):
            args.previous = Path(text)
    try:
        STAGES[args.stage](args)
    except Exception as error:
        import traceback

        try:
            write_receipt(
                args.stage,
                {
                    "status": "failed",
                    "error_type": type(error).__name__,
                    "reason_code": str(error),
                    "traceback": traceback.format_exc(),
                },
            )
        except Exception as evidence_error:
            error.add_note("Failure receipt could not be persisted: " + repr(evidence_error))
        raise
    return 0


# -------------------------------------------------------------------------- M07 journey


def _install() -> dict:
    from marvd_mcp.shared.codec import loads

    if CONFIG.deployment is not None:
        from marvd_mcp.shared.bootstrap import verify_bundle

        record = loads(CONFIG.deployment.read_bytes())
        verify_bundle(Path(record["bundle_root"]), record["bundle_id"])
        config = record["config"]
        return {
            **record,
            "deployment_path": str(CONFIG.deployment),
            "state_root": config["state_root"],
            "authority_root": record["authority_root"],
            "artifact_roots": config["artifact_roots"],
            "secret_path": str(config["secret_ref"]).removeprefix("file:"),
        }
    return loads((_receipt_path("install")).read_bytes())


def _launch() -> dict:
    from marvd_mcp.shared.codec import loads

    return loads((_receipt_path("launch")).read_bytes())


def _run_owned_launch() -> dict | None:
    """The first owned launch receipt of this run, read from every attempt, or None.

    `latest.json` alone is not enough: a later refused launch attempt must not hide the instance
    this run already owns.
    """
    from marvd_mcp.shared.codec import loads

    owned = []
    for receipt in sorted((NATIVE_ROOT / "stages" / "launch").glob("*/receipt.json")):
        try:
            record = loads(receipt.read_bytes())
        except (OSError, ValueError):
            continue
        if record.get("status") == "owned" and record.get("run_id") == CONFIG.run_id:
            owned.append(record)
    owned.sort(key=lambda record: str(record.get("launched_at")))
    return owned[0] if owned else None


def _instance_alive(pid: int, creation_time: str | None) -> bool:
    """The exact recorded process (pid + kernel creation time) still exists."""
    from marvd_mcp.qualification.host_runner import canonical_process_identity

    try:
        return canonical_process_identity(int(pid))["creation_time"] == creation_time
    except (OSError, ValueError, LookupError, RuntimeError):
        return False
    except Exception as error:  # psutil.NoSuchProcess / AccessDenied are not OSError subclasses
        if type(error).__module__.startswith("psutil"):
            return False
        raise


def _require_ready_bootstrap(stage: str) -> None:
    """Native stages need this run's plug-in session; a failed bootstrap stops them (r42)."""
    record = _stage_or_none("bootstrap")
    if record.get("status") != "ready":
        write_receipt(
            stage + "-refused",
            {
                "status": "refused",
                "reason_code": "RUN_BOOTSTRAP_NOT_READY",
                "bootstrap_status": record.get("status"),
                "bootstrap_reason_code": record.get("reason_code"),
            },
        )
        raise SystemExit(2)


def _stage(name: str) -> dict:
    from marvd_mcp.shared.codec import loads

    return loads((_receipt_path(name)).read_bytes())


def _authority_root() -> Path:
    return Path(_install()["authority_root"])


def _state_database_path() -> Path:
    return Path(_install()["state_root"]) / "state-v3.sqlite3"


def _policy_id() -> str:
    from marvd_mcp.workorder.policy import load_installation_policy

    return str(load_installation_policy(_authority_root())["policy_id"])


def _staging_root() -> Path:
    install = _install()
    layout = install.get("fixture_layout")
    if layout is not None:
        from marvd_mcp.qualification.fixture_layout import require_plain_path

        authority = require_plain_path(install["authority_root"])
        expected = authority / "outputs" / "fixtures" / FIXTURE_SOURCE_REF / "staging"
        if (
            layout.get("authority_root") != str(authority)
            or layout.get("fixture_ref") != FIXTURE_SOURCE_REF
            or layout.get("staging_root") != str(expected)
            or install.get("artifact_roots") != [str(authority / "outputs")]
        ):
            raise ValueError("FINAL_FIXTURE_LAYOUT_MISMATCH")
        return require_plain_path(expected)
    roots = install.get("artifact_roots") or []
    if roots:
        return Path(roots[0]) / "fixtures" / FIXTURE_SOURCE_REF / "staging"
    return _authority_root() / "fixtures" / FIXTURE_SOURCE_REF / "staging"


def fabric_asset_candidates(
    *, preset: Path | None, library: Path, max_entries: int = 256
) -> list[Path]:
    """Read only the explicit preset and bounded approved checkpoint directory children."""
    from itertools import islice

    children = sorted(islice(library.iterdir(), max_entries)) if library.is_dir() else []
    return ([preset] if preset is not None else []) + [
        child / "0.zfab" for child in children if child.is_dir()
    ]


def _fabric_assets() -> list[Path]:
    """Three byte-distinct assets from the preset and approved checkpoint lineage."""
    installation = _install()
    declared = installation.get('fixture_fabric_assets')
    if declared is not None:
        if declared.get('status') != 'resolved' or len(declared.get('entries', [])) != 3:
            raise ValueError('SEALED_FABRIC_SELECTION_UNRESOLVED')
        from marvd_mcp.qualification.fixture_layout import require_plain_path

        paths = [require_plain_path(Path(e['path'])) for e in declared['entries']]
        roots = [Path(p).resolve() for p in installation['artifact_roots']]
        if (
            any(
                not any(p.is_relative_to(root) for root in roots) or sha256_file(p) != e['sha256']
                for p, e in zip(paths, declared['entries'], strict=False)
            )
            or len({sha256_file(p) for p in paths}) != 3
        ):
            raise ValueError('SEALED_FABRIC_SELECTION_CHANGED')
        return paths
    if CONFIG.build_result is not None:
        raise ValueError('SEALED_FABRIC_SELECTION_REQUIRED')
    candidates: list[Path] = []
    seen: set[str] = set()
    for path in fabric_asset_candidates(preset=FABRIC_PRESET, library=FABRIC_LIBRARY):
        if not path.is_file():
            continue
        digest = sha256_file(path)
        if digest in seen:
            continue
        seen.add(digest)
        candidates.append(path)
        if len(candidates) == len(FABRIC_NAMES):
            break
    if not candidates:
        fail("prepare", "FABRIC_ASSET_UNAVAILABLE")
    if len(candidates) < len(FABRIC_NAMES):
        fail("prepare", "DISTINCT_FABRIC_ASSETS_REQUIRED", distinct_count=len(candidates))
    return candidates


def _readonly_query(database: Path, sql: str, parameters: tuple) -> list[dict]:
    """Read-only evidence queries; a database this run cannot read answers with no rows."""
    import sqlite3

    if not database.is_file():
        return []
    connection = sqlite3.connect("file:" + str(database) + "?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        return [dict(row) for row in connection.execute(sql, parameters).fetchall()]
    except sqlite3.Error:
        return []
    finally:
        connection.close()


def _v4_rows(job_id: str) -> dict:
    """The v4 wire rows of one job: how many commands, permits and receipt rows it produced."""
    database = _state_database_path()
    commands = _readonly_query(
        database,
        "SELECT request_id, state, permit_id, created_at "
        "FROM commands_v4 WHERE job_id=? ORDER BY created_at, rowid",
        (job_id,),
    )
    for row in commands:
        entries = _readonly_query(
            database,
            "SELECT MIN(seq) AS seq FROM execution_events_v4 WHERE request_id=? AND kind='entered'",
            (row["request_id"],),
        )
        row["native_entry_sequence"] = entries[0]["seq"] if entries else None
    request_ids = [row["request_id"] for row in commands]
    receipts = [
        request_id
        for request_id in request_ids
        if _readonly_query(
            database, "SELECT request_id FROM receipts_v4 WHERE request_id=?", (request_id,)
        )
    ]
    return {
        "commands": commands,
        "command_count": len(commands),
        "first_command_at": commands[0]["created_at"] if commands else None,
        "last_command_at": commands[-1]["created_at"] if commands else None,
        "receipt_request_ids": receipts,
        "receipt_count": len(receipts),
        "database": str(database),
    }


def _entry_counts(job_id: str) -> dict:
    import sqlite3

    with sqlite3.connect("file:" + _state_database_path().as_posix() + "?mode=ro", uri=True) as db:
        return dict(
            db.execute(
                "SELECT c.request_id, COUNT(e.seq) FROM commands_v4 c "
                "LEFT JOIN execution_events_v4 e ON e.request_id=c.request_id "
                "AND e.kind='entered' WHERE c.job_id=? GROUP BY c.request_id",
                (job_id,),
            ).fetchall()
        )


def _run_jobs(kind: str | None = None) -> list[dict]:
    """This run's broker jobs from its durable store, oldest first (read-only)."""
    rows = _readonly_query(
        _authority_root() / "jobs.sqlite3",
        "SELECT id AS job_id, kind, state, result_json FROM jobs ORDER BY created_at, rowid",
        (),
    )
    jobs = []
    for row in rows:
        if kind is not None and row["kind"] != kind:
            continue
        try:
            result = json.loads(row.pop("result_json") or "null") or {}
        except ValueError:
            result = {}
        row["effect_state"] = result.get("effect_state") if isinstance(result, dict) else None
        row["reason_code"] = result.get("reason_code") if isinstance(result, dict) else None
        jobs.append(row)
    return jobs


def _unsettled_commands() -> list[dict]:
    placeholders = ",".join("?" for _ in UNSETTLED_COMMAND_STATES)
    return _readonly_query(
        _state_database_path(),
        "SELECT request_id, job_id, step_id, state FROM commands_v4 WHERE state IN ("
        + placeholders
        + ") "
        "ORDER BY created_at, rowid",
        tuple(UNSETTLED_COMMAND_STATES),
    )


def _followon_admission(request: dict) -> dict:
    """Refuse a dependent job before publication when this run's recorded state cannot host it."""
    from marvd_mcp.workorder.policy import load_installation_policy

    def file_sha256(path):
        try:
            return sha256_file(Path(path)) if path else None
        except OSError:
            return None

    ownership = _readonly_query(
        _authority_root() / "jobs.sqlite3",
        "SELECT instance_key, native_state, native_job_id, document_trust FROM ownership",
        (),
    )
    return followon_preflight(
        launch=_run_owned_launch(),
        alive=_instance_alive,
        request=request,
        deployment_path=_install()["deployment_path"],
        fixture_stage=_stage_or_none("fixture") or None,
        policy_fixtures=load_installation_policy(_authority_root()).get("fixtures") or {},
        owned_fixture_ref=FIXTURE_REF,
        fixture_file_sha256=file_sha256,
        jobs=_run_jobs(),
        unsettled_commands=_unsettled_commands(),
        ownership=ownership,
    )


def _submit(kind: str, request: dict, *, job_id: str | None = None) -> dict:
    from marvd_mcp.broker.client import BrokerClient

    broker_environment = _ensure_broker_environment()
    # The reviewed wakeup clicks the owned window, so it is brought to the foreground first; the
    # hwnd is recorded with the job instead of being assumed.
    focused = _focus_window(int(_launch()["pid"]))
    job = BrokerClient(_authority_root()).submit(kind, request, job_id=job_id)
    return {
        **job,
        "md_window_focused": focused,
        "broker_acquisition_ref": broker_environment["acquisition_ref"],
        "broker_identity": broker_environment["service"],
    }


class _KeepForeground:
    """Hold the owned window in the foreground while a broker job's reviewed click runs.

    The click seam refuses to act when another window is in front of MD, and the broker is a
    background process that cannot raise it on its own. This keeps the window in front for exactly
    as long as the job needs it, and nothing else: no key, no dialog, no other process is touched.
    """

    def __init__(self, pid: int, *, interval: float = 0.4) -> None:
        import threading

        self.pid, self.interval, self.raised, self._stop = (
            int(pid),
            float(interval),
            0,
            threading.Event(),
        )
        self._thread = threading.Thread(
            target=self._loop, name="marvd-keep-foreground", daemon=True
        )

    def _loop(self) -> None:
        while not self._stop.is_set():
            if _focus_window(self.pid) is not None:
                self.raised += 1
            self._stop.wait(self.interval)

    def __enter__(self) -> _KeepForeground:
        self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self._stop.set()
        self._thread.join(timeout=5.0)


def _ensure_broker_environment(*, timeout: float = 20.0) -> dict:
    """Acquire only an original run-owned service; caller environment is not service proof."""
    from native_driver_broker import ServiceAcquisition

    acquired = ServiceAcquisition(NATIVE_ROOT, CONFIG.run_id).ensure(timeout=timeout)
    _receipt_path("broker-service-acquired")  # immutable dependency exists before any job
    return acquired


def _await_job(job_id: str, *, timeout: float = JOB_TIMEOUT_SECONDS) -> dict:
    from marvd_mcp.broker.store import JobStore

    store = JobStore(_authority_root())
    deadline, row, started = time.monotonic() + timeout, None, time.monotonic()
    while time.monotonic() < deadline:
        row = store.status(job_id)
        if row["state"] in {"completed", "failed", "cancelled", "unknown"}:
            break
        time.sleep(1.0)
    return {
        "job_id": job_id,
        "state": (row or {}).get("state"),
        "row": row,
        "events": store.events(job_id),
        "elapsed_seconds": round(time.monotonic() - started, 3),
    }


def _mutation_request(*, fixture_ref: str = FIXTURE_REF, **fields) -> dict:
    """One mutation request bound to an owned fixture.

    The fixture a job is bound to is the one that already exists: the fixture-building job binds
    the registered source, and every later job binds the owned fixture that job produced.
    """
    return {
        "deployment": _install()["deployment_path"],
        "pid": int(_launch()["pid"]),
        "owned_fixture_ref": fixture_ref,
        "execution_policy_id": _policy_id(),
        **fields,
    }


def stage_prepare() -> dict:
    """Generate the declared reference fixture and register it as the owned source (read-only)."""
    from marvd_mcp.atomic import atomic_write_json
    from marvd_mcp.qualification.fixtures import (
        SEED,
        fixture_manifest,
        fixture_parser_receipts,
        generate_owned_fixture_set,
        generator_source_digest,
    )
    from marvd_mcp.workorder.policy import PACKAGE_ID, record_owned_fixture

    staging = _staging_root()
    staging.mkdir(parents=True, exist_ok=True)
    generate_owned_fixture_set(staging, seed=SEED, overwrite=False)
    files = {
        path.name: sha256_file(path)
        for path in sorted(staging.glob("*"))
        if path.suffix.lower() in {".obj", ".bvh", ".usda"}
    }
    installation = _install()
    if installation.get("fixture_layout") is not None:
        from marvd_mcp.qualification.fixture_layout import verify_source_files

        verify_source_files(staging, installation["fixture_source_files"])
        if files != installation["fixture_source_files"]:
            raise ValueError("SEALED_FIXTURE_SOURCE_SET_MISMATCH")
    manifest = fixture_manifest(
        seed=SEED, files=files, written=sorted(files), receipts=fixture_parser_receipts(staging)
    )
    canonical = staging / SOURCE_FILENAME
    assets = _fabric_assets()
    record = {
        "work_order_id": PACKAGE_ID,
        "owner": "cdwo",
        "canonical_path": str(canonical.resolve()),
        "sha256": files[SOURCE_FILENAME],
        "staging_root": str(staging.resolve()),
        "files": files,
        "generator": {"path": manifest["generator"]["path"], "sha256": generator_source_digest()},
        "seed": SEED,
    }
    registered = record_owned_fixture(_authority_root(), FIXTURE_SOURCE_REF, record)
    payload = {
        "status": "prepared",
        "fixture_ref": FIXTURE_SOURCE_REF,
        "staging_root": str(staging),
        "canonical_path": str(canonical.resolve()),
        "sha256": files[SOURCE_FILENAME],
        "files": files,
        "parser_receipts": {
            name: {"state": row.get("state"), "reason_code": row.get("reason_code")}
            for name, row in (manifest["parser_receipts"] or {}).items()
        },
        "fabric_assets": [{"path": str(path), "sha256": sha256_file(path)} for path in assets],
        "distinct_fabric_assets": len({sha256_file(path) for path in assets}),
        "declared": {
            "patterns": [FIRST_PATTERN, SECOND_PATTERN],
            "pattern_mm": list(PATTERN_MM),
            "fabrics": list(FABRIC_NAMES),
        },
        "authority_root": str(_authority_root()),
        "policy_id": _policy_id(),
        "package_id": PACKAGE_ID,
        "recorded_manifest": registered,
        "source_read_only": True,
    }
    atomic_write_json(NATIVE_ROOT / "fixture-source.json", payload)
    write_receipt("prepare", payload)
    return payload


def _operations(result: dict) -> list[dict]:
    return [
        {
            "capability_id": row["capability_id"],
            "api_outcome": (row.get("result") or {}).get("api_outcome"),
            "postcondition_state": (row.get("result") or {}).get("postcondition_state"),
            "effect_state": (row.get("result") or {}).get("effect_state"),
            "request_id": (row.get("result") or {}).get("request_id"),
        }
        for row in result.get("operations") or []
    ]


def stage_fixture() -> dict:
    """Build the owned fixture natively (patterns, fabrics, save, reopen, readback).

    The declared catalog is verified on the reopened artifact, and the receipt records both halves
    of that measurement: what the import itself delivered (catalog_after_reopen) and which declared
    entries had to be put back from their recorded asset (supplemented_fabrics) - the host carries
    only the fabrics the patterns reference.
    """
    _require_ready_bootstrap("fixture")
    prepare = _stage("prepare")
    # One fixture create per document: an in-flight job is observed, and an unknown, touched or
    # completed one is never followed by another create on the same document (r32).
    reentry = fixture_reentry(_run_jobs("qualification.fixture"))
    if reentry["action"] == "refuse":
        write_receipt("fixture-reentry", {**reentry, "status": "refused"})
        raise SystemExit(2)
    if reentry["action"] == "observe":
        settled = _await_job(reentry["job_id"])
        write_receipt(
            "fixture-reentry",
            {
                **reentry,
                "status": "observed",
                "settled_state": settled["state"],
                "elapsed_seconds": settled["elapsed_seconds"],
            },
        )
        raise SystemExit(0 if settled["state"] == "completed" else 2)
    if not _instance_alive(int(_launch()["pid"]), _launch().get("creation_time")):
        write_receipt(
            "fixture-reentry",
            {
                "action": "refuse",
                "status": "refused",
                "reason_code": "RUN_INSTANCE_ENDED_NEW_RUN_REQUIRED",
            },
        )
        raise SystemExit(2)
    # A fixture build writes fixed file names inside this run's own staging root, and the save
    # refuses to overwrite an existing artifact (fail-closed). Outputs of an earlier build are
    # archived with their hashes rather than deleted, so the new build starts from a clean stage
    # and the previous bytes stay inspectable.
    archived = []
    for name in (
        FIXTURE_FILENAME,
        EDIT_COPY_FILENAME,
        DISCONNECT_COPY_FILENAME,
        LATE_COPY_FILENAME,
    ):
        candidate = _staging_root() / name
        if candidate.is_file():
            stamp = str(uuid.uuid4())
            moved = candidate.with_name(candidate.name + ".previous-" + stamp)
            archived.append(
                {
                    "path": str(candidate),
                    "sha256": sha256_file(candidate),
                    "archived_path": str(moved),
                }
            )
            candidate.replace(moved)
    request = _mutation_request(
        fixture_ref=FIXTURE_SOURCE_REF,
        domain="qualification",
        profile_id="candidate",
        payload={
            "action": "create",
            "fixture_ref": FIXTURE_REF,
            "staging_root": prepare["staging_root"],
            "filename": FIXTURE_FILENAME,
            "fabric_assets": [entry["path"] for entry in prepare["fabric_assets"]],
        },
    )
    # No background foreground-keeper while a reviewed click runs: the keeper raised every visible
    # MD window on a timer, including the menu popup a click had just opened, which raced the
    # reviewed entry click and left it delivered-but-inert (measured 2026-09-23). The worker
    # acquires and verifies the foreground itself before every click; the only raise this driver
    # makes is the single one inside _submit below.
    focused = _focus_window(int(_launch()["pid"]))
    submitted = _submit("qualification.fixture", request)
    settled = _await_job(str(submitted["job_id"]))
    focused_rounds = 1 if focused else 0
    result = (settled.get("row") or {}).get("result") or {}
    fixture = result.get("fixture") or {}
    payload = {
        "status": "completed" if settled["state"] == "completed" else "stopped",
        "request": request,
        "job": submitted,
        "settled": settled,
        "fixture": fixture,
        "registration": result.get("fixture_registration"),
        "checks": fixture.get("checks"),
        "failed_checks": result.get("failed_checks"),
        "readback": fixture.get("readback"),
        "reopen": fixture.get("reopen"),
        "catalog_after_reopen": fixture.get("catalog_after_reopen"),
        "supplemented_fabrics": fixture.get("supplemented_fabrics"),
        "declared": fixture.get("declared"),
        "unused_fabric": fixture.get("unused_fabric"),
        "operations": _operations(result),
        "v4_rows": _v4_rows(str(submitted["job_id"])),
    }
    payload["foreground_rounds"] = focused_rounds
    payload["archived_previous_outputs"] = archived
    if settled["state"] != "completed":
        fail("fixture", "OWNED_FIXTURE_NOT_COMPLETED", **payload)
    write_receipt("fixture", payload)
    return payload


def _fixture_stage_for_followon():
    if _FIXTURE_CONTINUATION is None:
        return _stage("fixture")
    from native_driver_late_fixture import file_ref, load_fixture_continuation

    value = load_fixture_continuation(
        path=_FIXTURE_CONTINUATION,
        run_root=NATIVE_ROOT,
        run_id=CONFIG.run_id,
        installation=_install(),
        host_control_refs=[file_ref(p) for p in _FIXTURE_HOST_CONTROLS],
    )
    for control in value["history_classification"]["host_controls"]:
        control_ref = control["control_ref"]
        _READ_DEPENDENCIES[control_ref["path"]] = {
            **control_ref,
            "stage": "host-control",
            "run_id": CONFIG.run_id,
            "native_pass": False,
        }
    ref = value["continuation_ref"]
    _READ_DEPENDENCIES[Path(ref["path"]).relative_to(NATIVE_ROOT).as_posix()] = {
        **ref,
        "path": Path(ref["path"]).relative_to(NATIVE_ROOT).as_posix(),
        "run_id": CONFIG.run_id,
        "stage": "fixture-continuation",
        "original_stage_passed": False,
    }
    return value


def stage_edit() -> dict:
    """RW-049 edit job (rename + fabric + save copy) and RW-050 restore in the owned fixture.

    The fixture artifact is the file the fixture job own save wrote and the broker registered: its
    path comes from the fixture receipt and its hash is read from the bytes on disk here, so both
    the edit and the restore are anchored on the artifact that exists instead of on a remembered
    value. One job carries the whole journey (rename, fabric assignment, save a copy) and the plan
    it records is what the rollback restores.
    """
    staging = _staging_root()
    fixture_stage = _fixture_stage_for_followon()
    source = Path(
        (fixture_stage.get("fixture") or {}).get("artifact", {}).get("path")
        or (staging / FIXTURE_FILENAME)
    )
    if not source.is_file():
        fail(
            "rw-049-journey",
            "FIXTURE_ARTIFACT_MISSING",
            path=str(source),
            staging_root=str(staging),
        )
    source_sha256 = sha256_file(source)
    output = staging / EDIT_COPY_FILENAME
    # The save refuses to overwrite an existing artifact (fail-closed), so a copy from an earlier
    # attempt is archived with its hash instead of being deleted or silently reused.
    archived_output = None
    if output.is_file():
        stamp = str(uuid.uuid4())
        moved = output.with_name(output.name + ".previous-" + stamp)
        archived_output = {
            "path": str(output),
            "sha256": sha256_file(output),
            "archived_path": str(moved),
        }
        output.replace(moved)
    edits = [
        {"kind": "rename", "pattern_name": FIRST_PATTERN, "name": FIRST_PATTERN_RENAMED},
        {
            "kind": "assign_fabric",
            "pattern_name": FIRST_PATTERN,
            "fabric_name": FABRIC_NAMES[1],
            "scope": "current_colorway",
        },
    ]
    request = _mutation_request(edits=edits, output_path=str(output))
    submitted = _submit("domain.plan", request)
    settled = _await_job(str(submitted["job_id"]))
    result = (settled.get("row") or {}).get("result") or {}
    artifact = {
        "path": str(output),
        "exists": output.is_file(),
        "sha256": sha256_file(output) if output.is_file() else None,
        "save_result": result.get("save_result"),
        "source": str(source),
        "source_sha256_before": source_sha256,
        "source_sha256_after": sha256_file(source),
    }
    journey = {
        "status": "completed" if settled["state"] == "completed" else "stopped",
        "request": request,
        "job": submitted,
        "settled": settled,
        "plan_id": result.get("plan_id"),
        "plan_status": result.get("plan_status"),
        "completed_steps": result.get("completed_steps"),
        "checkpoint_recorded": result.get("checkpoint_recorded"),
        "effect_state": result.get("effect_state"),
        "artifact": artifact,
        "requested_attributes": {
            "rename": {FIRST_PATTERN: FIRST_PATTERN_RENAMED},
            "assign_fabric": {FIRST_PATTERN: FABRIC_NAMES[1]},
            "output_path": str(output),
        },
        "source_unchanged": artifact["source_sha256_after"] == source_sha256,
        "archived_previous_output": archived_output,
        "v4_rows": _v4_rows(str(submitted["job_id"])),
    }
    write_receipt("rw-049-journey", journey)
    if settled["state"] != "completed":
        fail("rw-049-journey", "EDIT_JOB_NOT_COMPLETED", **journey)

    restore = _rollback(plan_id=str(journey["plan_id"]), source=source, source_sha256=source_sha256)
    restore["journey_job_id"] = journey.get("job", {}).get("job_id")
    write_receipt("rw-050-restore", restore)
    if restore["status"] != "completed":
        fail("rw-050-restore", "OWNED_CHECKPOINT_RESTORE_NOT_COMPLETED", **restore)
    return {"journey": journey, "restore": restore}


def _rollback(
    *, plan_id: str, source: Path, source_sha256: str, stage: str = "rw-050-restore"
) -> dict:
    """Restore the checkpoint one recorded plan owns, through the broker own grant."""
    from marvd_mcp.scene.snapshots import semantic_projection
    from marvd_mcp.workflows.runner import WorkflowRunner

    plan_store = WorkflowRunner(
        None, Path(_install()["state_root"]) / "plans", Path(_install()["secret_path"]).read_bytes()
    )
    original_plan = plan_store.get(
        plan_id
    )  # Existing signature verifier, before restore submission.
    original_ref = _pinned_file_ref(source, source_sha256)
    checkpoint_path = write_receipt(
        "restore-checkpoint-authority",
        {
            "status": "pinned_before_restore",
            "authenticated_plan": original_plan,
            "plan_id": plan_id,
            "snapshot": original_plan["snapshot"],
            "checkpoint": {"plan_id": plan_id, "snapshot": original_plan["snapshot"]},
            "source": original_ref,
        },
    )
    checkpoint_ref = _pinned_file_ref(checkpoint_path, sha256_file(checkpoint_path))
    rollback_request = _mutation_request(rollback_plan_id=plan_id)
    rolled = _submit("domain.plan", rollback_request)
    rollback_settled = _await_job(str(rolled["job_id"]))
    rollback_result = (rollback_settled.get("row") or {}).get("result") or {}
    plan_record = plan_store.get(plan_id)
    restore_refs = {"checkpoint": checkpoint_ref, "source": original_ref}
    if plan_record.get("restore_phase") == "verified":
        index_map = plan_record["restore"]["fabric_catalog"]["index_map"]
        map_path = write_receipt(
            "restore-map-authority",
            {
                "status": "authenticated_restore_map",
                "plan_id": plan_id,
                "authenticated_plan": plan_record,
                "restore_map": index_map,
            },
        )
        restore_refs["restore_map"] = _pinned_file_ref(
            map_path, sha256_file(map_path), "/restore_map"
        )
    before_scene = plan_record["snapshot"]
    after_scene = plan_record.get("restore_observed_after") or {}
    raw_restore = {
        "scene_before": semantic_projection(before_scene),
        "scene_after": semantic_projection(after_scene),
        "document_before": before_scene.get("document_id"),
        "document_after": after_scene.get("document_id"),
        "instance_before": before_scene.get("instance"),
        "instance_after": after_scene.get("instance"),
        "source_sha256_before": source_sha256,
        "source_sha256_after": sha256_file(source),
        "restore_phase": rollback_result.get("restore_phase"),
    }
    return {
        "status": "completed" if rollback_settled["state"] == "completed" else "stopped",
        "request": rollback_request,
        "job": rolled,
        "settled": rollback_settled,
        "plan_id": plan_id,
        "plan_status": rollback_result.get("plan_status"),
        "restore_phase": rollback_result.get("restore_phase"),
        "restore_grant_id": rollback_result.get("restore_grant_id"),
        "readback_observation": raw_restore,
        "restore_observed_after": after_scene,
        "expectation_authority_refs": restore_refs,
        "restore": rollback_result.get("restore"),
        "restore_comparison": rollback_result.get("restore_comparison"),
        "completed_steps": rollback_result.get("completed_steps"),
        "effect_state": rollback_result.get("effect_state"),
        "source_path": str(source),
        "source_sha256_before": source_sha256,
        "source_sha256_after": sha256_file(source),
        "source_unchanged": sha256_file(source) == source_sha256,
        "v4_rows": _v4_rows(str(rolled["job_id"])),
    }


def stage_rollback(args) -> dict:
    """RW-050 for a plan this run already applied: restore its checkpoint, verify, record.

    The plan id comes from the receipt of the journey that recorded the checkpoint (or from
    --plan-id), so the restore is bound to that exact plan own checkpoint through the broker
    granted restore, never to a remembered path. The source the checkpoint protects is read
    before and after so the receipt states the hash is unchanged.
    """
    fixture = _stage("fixture").get("fixture") or {}
    source = Path(
        (fixture.get("artifact") or {}).get("path") or (_staging_root() / FIXTURE_FILENAME)
    )
    plan_id = args.plan_id
    if not plan_id:
        plan_id = _stage_or_none("rw-049-journey").get("plan_id")
    if not plan_id:
        fail(
            "rw-050-restore",
            "PLAN_ID_UNRECORDED",
            detail="no rw-049-journey receipt carries a plan id; pass --plan-id",
        )
    restore = _rollback(plan_id=str(plan_id), source=source, source_sha256=sha256_file(source))
    restore["source_exists"] = source.is_file()
    write_receipt("rw-050-restore", restore)
    if restore["status"] != "completed":
        fail("rw-050-restore", "OWNED_CHECKPOINT_RESTORE_NOT_COMPLETED", **restore)
    return restore


def stage_readback(args=None) -> dict:
    """RW-049 readback: reopen the saved copy natively and compare the requested attributes.

    The expectation is what the edit job really requested: the renamed first pattern carries the
    second declared fabric, the second pattern keeps the second fabric it was created with, and the
    declared third fabric is present and unassigned. The reopen drops that unreferenced entry (the
    host carries only the referenced fabrics), so the job re-adds the declared entry from its own
    recorded asset before it reads the catalog back - the receipt keeps both observations.

    With --reopen-path/--reopen-expect=fixture the same readback reopens the owned fixture artifact
    and compares the fixture declaration instead. That is a preparation step (receipt
    reopen-fixture), used to put the live document back into the declared fixture state after a
    job that could not finish; it is not one of the case verdicts.
    """
    staging = _staging_root()
    reopen_path = getattr(args, "reopen_path", None)
    mode = getattr(args, "reopen_expect", None) or "edit-copy"
    path = Path(reopen_path) if reopen_path else staging / EDIT_COPY_FILENAME
    prepare = _stage("prepare")
    if mode == "fixture":
        expectation = {
            "patterns": [
                {"name": FIRST_PATTERN, "fabric_name": FABRIC_NAMES[0]},
                {"name": SECOND_PATTERN, "fabric_name": FABRIC_NAMES[1]},
            ],
            "unassigned_fabrics": [FABRIC_NAMES[2]],
        }
        receipt_name = "reopen-fixture"
    else:
        expectation = {
            "patterns": [
                {"name": FIRST_PATTERN_RENAMED, "fabric_name": FABRIC_NAMES[1]},
                {"name": SECOND_PATTERN, "fabric_name": FABRIC_NAMES[1]},
            ],
            "unassigned_fabrics": [FABRIC_NAMES[2]],
        }
        receipt_name = "rw-049-readback"
    request = _mutation_request(
        domain="qualification",
        profile_id="candidate",
        payload={
            "action": "reopen",
            "fixture_ref": FIXTURE_REF,
            "path": str(path),
            "expect": expectation,
            "fabric_checkpoint": _fixture_stage_for_followon()["fixture"]["fabric_checkpoint"],
            "fabric_assets": [entry["path"] for entry in prepare["fabric_assets"]],
        },
    )
    submitted = _submit("qualification.fixture", request)
    settled = _await_job(str(submitted["job_id"]))
    result = (settled.get("row") or {}).get("result") or {}
    fixture = result.get("fixture") or {}
    payload = {
        "status": "completed" if settled["state"] == "completed" else "stopped",
        "request": request,
        "job": submitted,
        "settled": settled,
        "checks": fixture.get("checks"),
        "readback": fixture.get("readback"),
        "reopen": fixture.get("reopen"),
        "failed_checks": result.get("failed_checks"),
        "catalog_after_reopen": fixture.get("catalog_after_reopen"),
        "supplemented_fabrics": fixture.get("supplemented_fabrics"),
        "operations": _operations(result),
        "artifact": {"path": str(path), "sha256": sha256_file(path) if path.is_file() else None},
        "v4_rows": _v4_rows(str(submitted["job_id"])),
    }
    payload["mode"] = mode
    if _FIXTURE_CONTINUATION is not None:
        payload["fixture_continuation_path"] = str(_FIXTURE_CONTINUATION)
        payload["original_fixture_stage_passed"] = False
    write_receipt(receipt_name, payload)
    if settled["state"] != "completed":
        fail(receipt_name, "REOPEN_READBACK_NOT_CONFIRMED", **payload)
    return payload


def stage_disconnect() -> dict:
    """RW-051: a client that exits while its native job runs, and the same result afterwards.

    The submitter is a real second process: it publishes the job and exits, and this driver then
    waits for the resident broker to settle it. What the receipt measures is the timeline (the
    submitter was gone before the first native command was issued), that two independent lookups
    return the same stored result, and that the v4 command set of the job did not grow afterwards -
    native was not re-run to answer a question the durable store could already answer.
    """
    from marvd_mcp.atomic import atomic_write_json
    from marvd_mcp.broker.store import JobStore

    output = _staging_root() / DISCONNECT_COPY_FILENAME
    broker_environment = _ensure_broker_environment()
    request = _mutation_request(
        edits=[{"kind": "rename", "pattern_name": SECOND_PATTERN, "name": SECOND_PATTERN_RENAMED}],
        output_path=str(output),
    )
    request_path = NATIVE_ROOT / "disconnect-request.json"
    atomic_write_json(request_path, request)
    submitted_at = now()
    completed = subprocess.run(
        [
            sys.executable,
            "-I",
            str(Path(__file__).resolve()),
            "submit-detached",
            *CONFIG.child_args(),
            "--request",
            str(request_path),
            "--kind",
            "domain.plan",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
        cwd=str(REPO),
    )
    submitter_exited_at = now()
    if completed.returncode != 0:
        fail(
            "rw-051-disconnect",
            "DETACHED_SUBMIT_FAILED",
            broker_acquisition_ref=broker_environment["acquisition_ref"],
            stdout=(completed.stdout or "")[-400:],
            stderr=(completed.stderr or "")[-400:],
        )
    submitted = json.loads((completed.stdout or "{}").strip().splitlines()[-1])
    job_id = str(submitted["job_id"])
    settled = _await_job(job_id)
    store = JobStore(_authority_root())
    rows_at_settle = _v4_rows(job_id)
    import asyncio

    from native_driver_faults import stdio_calls

    counts_before = _entry_counts(job_id)
    lookup_environment = _ensure_broker_environment()
    lookup_transcript = asyncio.run(
        stdio_calls(
            python=sys.executable,
            deployment=Path(_install()["deployment_path"]),
            environment=dict(os.environ),
            calls=[
                ("md_broker_status", {"job_id": job_id}),
                ("md_broker_status", {"job_id": job_id}),
            ],
        )
    )
    first_lookup, second_lookup = lookup_transcript["results"]
    counts_after = _entry_counts(job_id)
    rows_after_lookups = _v4_rows(job_id)
    # The submitter stamped its exit as ISO, the command row carries an epoch: compare epochs of
    # the same clock instead of two spellings that can never be ordered as strings.
    exited_epoch = datetime.fromisoformat(submitter_exited_at).timestamp()
    first_command_epoch = rows_at_settle.get("first_command_at")
    try:
        import psutil

        submitter_alive = psutil.pid_exists(int(submitted.get("submitter_pid")))
    except Exception:  # noqa: BLE001 - the exit code above is the delivered evidence
        submitter_alive = None
    payload = {
        "status": "completed" if settled["state"] == "completed" else "stopped",
        "request": request,
        "job_id": job_id,
        "transport_transcript": submitted.get("transcript"),
        "submitter_broker_identity": submitted.get("broker_identity"),
        "initial_broker_acquisition_ref": broker_environment["acquisition_ref"],
        "submitter_broker_acquisition_ref": submitted.get("broker_acquisition_ref"),
        "lookup_broker_acquisition_ref": lookup_environment["acquisition_ref"],
        "lookup_transcript": lookup_transcript,
        "client_observation": {
            "client_returncode": completed.returncode,
            "transport": "stdio",
            "job_state": settled["state"],
            "reads": [first_lookup, second_lookup],
            "native_entries_before": sum(counts_before.values()),
            "native_entries_after": sum(counts_after.values()),
            "request_id": (rows_at_settle["receipt_request_ids"] or [None])[-1],
        },
        "entry_counts_before": counts_before,
        "entry_counts_after": counts_after,
        "submitter": {
            "pid": submitted.get("submitter_pid"),
            "returncode": completed.returncode,
            "submitted_at": submitted_at,
            "exited_at": submitter_exited_at,
            "alive_after_exit": submitter_alive,
            "stdout": (completed.stdout or "").strip()[-400:],
        },
        "settled_state": settled["state"],
        "result": (settled.get("row") or {}).get("result"),
        "lookups": [
            {"at": now(), "state": row["state"], "result": row.get("result")}
            for row in (first_lookup, second_lookup)
        ],
        "lookup_results_identical": first_lookup.get("result") == second_lookup.get("result"),
        "events": store.events(job_id),
        "v4_rows": rows_at_settle,
        "v4_rows_after_lookups": rows_after_lookups,
        "submitter_exited_before_first_command": (
            first_command_epoch is not None and exited_epoch < float(first_command_epoch)
        ),
        "native_not_replayed": (
            bool(counts_before)
            and counts_before == counts_after
            and rows_after_lookups["command_count"] == rows_at_settle["command_count"]
            and rows_after_lookups["receipt_request_ids"] == rows_at_settle["receipt_request_ids"]
        ),
        "artifact": {
            "path": str(output),
            "sha256": sha256_file(output) if output.is_file() else None,
        },
    }
    write_receipt("rw-051-disconnect", payload)
    if settled["state"] != "completed":
        fail("rw-051-disconnect", "DISCONNECTED_JOB_NOT_SETTLED", **payload)
    return payload


def stage_submit_detached(args) -> dict:
    """Client side of RW-051: submit one job and exit immediately (the client disconnects)."""
    from marvd_mcp.atomic import read_json
    from marvd_mcp.broker.client import BrokerClient

    if args.request is None:
        raise SystemExit("--request is required for submit-detached")
    import asyncio

    from native_driver_faults import stdio_calls

    _require_ready_bootstrap("submit-detached")
    request = read_json(Path(args.request))
    admission = _followon_admission(request)
    if not admission["admitted"]:
        # Nothing is published: the recorded state already says this job cannot be correct.
        write_receipt(
            "followon-admission",
            {
                **admission,
                "status": "refused",
                "kind": args.kind,
                "request_path": str(args.request),
            },
        )
        raise SystemExit(2)
    write_receipt(
        "followon-admission",
        {**admission, "status": "admitted", "kind": args.kind, "request_path": str(args.request)},
    )
    broker_environment = _ensure_broker_environment()
    transcript = asyncio.run(
        stdio_calls(
            python=sys.executable,
            deployment=Path(_install()["deployment_path"]),
            environment=dict(os.environ),
            calls=[("md_broker_submit", {"kind": args.kind, "request": request})],
        )
    )
    job = transcript["results"][0]
    BrokerClient(_authority_root()).ensure(autostart=False)  # pin still matches after stdio
    transcript["broker_identity"] = broker_environment["service"]
    transcript["broker_acquisition_ref"] = broker_environment["acquisition_ref"]
    transcript_path = write_receipt("stdio-submitter", transcript)
    print(
        json.dumps(
            {
                "job_id": job["job_id"],
                "submitter_pid": os.getpid(),
                "transcript": str(transcript_path),
                "broker_identity": transcript["broker_identity"],
                "broker_acquisition_ref": broker_environment["acquisition_ref"],
            }
        )
    )
    return {
        "job_id": job["job_id"],
        "broker_acquisition_ref": broker_environment["acquisition_ref"],
    }


def stage_publish_once(args) -> dict:
    """RW-052 publisher: run the broker's own worker for one queued job in the foreground."""
    from marvd_mcp.broker.store import JobStore
    from marvd_mcp.broker.worker import JobWorker

    os.environ["MARVD_BROKER_ROOT"] = str(_authority_root())
    if args.fault_barrier is not None:
        from native_driver_faults import install_projection_barrier

        if not args.fault_job_id or not args.broker_instance_id:
            raise ValueError("EXACT_FAULT_SCOPE_REQUIRED")
        _queue_paths()  # candidate launch identity must be present before arming
        install_projection_barrier(
            job_id=args.fault_job_id,
            capability=args.fault_capability,
            barrier=args.fault_barrier,
            broker_id=args.broker_instance_id,
            output_path=args.fault_output,
        )
    worker = JobWorker(JobStore(_authority_root()), broker_instance_id=args.broker_instance_id)
    settled = worker.run_once()
    print(
        json.dumps(
            {
                "job_id": (settled or {}).get("job_id"),
                "state": (settled or {}).get("state"),
                "publisher_pid": os.getpid(),
            }
        )
    )
    return settled or {}


def _queue_paths():
    """The v4 queue of the recorded instance, the identity behind it and where it was read from.

    The instance identity is read from the bootstrap receipt the kernel wrote for the process this
    run launched; the writer row is only the broker own claim of that instance and is released
    between jobs, so it cannot be the only source (measured 2026-09-24: INSTANCE_NOT_RECORDED with
    the queue of a healthy instance).

    The writer row is matched to the pid this run launched, never to whichever row the table
    happens to list first: the state root survives every earlier run of this work order, so a row
    of a process that is long gone can still be sitting in the table (measured 2026-09-24: the
    queue of a healthy fresh instance with INSTANCE_IDENTITY_MISMATCH against the stale row).
    """
    from marvd_mcp.ipc_v4 import CommandPaths
    from marvd_mcp.shared.bootstrap import bootstrap_receipt_path
    from marvd_mcp.shared.codec import loads
    from marvd_mcp.shared.protocol import InstanceIdentity
    from marvd_mcp.state import InstanceCoordinator, StateDatabase

    coordinator = InstanceCoordinator(StateDatabase(_state_database_path(), clock=time.time))
    writers = coordinator.inventory()["writers"]
    launch, install = _launch(), _install()
    launched = int(launch["pid"])
    receipt = bootstrap_receipt_path(install["sidecar_path"], launched)
    if receipt.is_file():
        # The durable record of this exact process, written by the kernel itself and refreshed on
        # every invocation. It is preferred because the writer row is only the broker own claim of
        # the instance and is released as soon as its job ends (measured 2026-09-24: with the row
        # released, the first-row lookup answered with the row of an earlier, long-dead process).
        identity = InstanceIdentity.from_mapping(loads(receipt.read_bytes())["instance"])
        source = str(receipt)
    else:
        mine = [row for row in writers if (row.get("identity") or {}).get("pid") == launched]
        if not mine:
            fail(
                "rw-052-late-receipt",
                "INSTANCE_NOT_RECORDED",
                detail="no bootstrap receipt and no writer row for the pid this run launched",
                expected_receipt=str(receipt),
                writer_rows=[
                    {
                        "instance_key": row["instance_key"],
                        "pid": (row.get("identity") or {}).get("pid"),
                    }
                    for row in writers
                ],
            )
        identity = InstanceIdentity.from_mapping(mine[0]["identity"])
        source = "writer_row"
    if (
        launch.get("status") != "owned"
        or identity.pid != int(launch["pid"])
        or identity.process_created_at != launch.get("creation_time")
        or identity.executable_identity != launch.get("md_exe_sha256")
    ):
        fail(
            "rw-052-late-receipt",
            "INSTANCE_IDENTITY_MISMATCH",
            detail="the recorded instance is not the process this run launched",
            instance=identity.to_dict(),
            launched_pid=launch["pid"],
        )
    paths = CommandPaths(Path(install["state_root"]) / "queue", identity)
    paths.ensure()
    return identity, paths, source


def stage_late(args) -> dict:
    """RW-052: stop the publisher after native entry, restart the broker, settle the late receipt.

    The fault is injected on this run's own broker process only: MD is never interrupted, its
    signed receipt file is the native return, and the projection the publisher would have written
    never happens. The restart then has to settle that receipt from storage, without replaying the
    command, which is what the recorded evidence compares.
    """
    from marvd_mcp.bootstrap import create_v3_runtime
    from marvd_mcp.broker import control as control_plane
    from marvd_mcp.broker.client import BrokerClient
    from marvd_mcp.broker.ownership import OwnershipStore
    from marvd_mcp.broker.recovery import RecoveryBlocked, plan_recovery
    from marvd_mcp.broker.store import JobStore
    from marvd_mcp.state import InstanceCoordinator, StateDatabase

    root = _authority_root()
    # The reconciler runtime cross-checks the bundle authority root against MARVD_BROKER_ROOT of
    # this process (CD-017); without it the recovery session refused with
    # CANDIDATE_AUTHORITY_ROOT_MISMATCH (measured 2026-09-24).
    environment = _ensure_broker_environment()
    client = BrokerClient(root)  # expected service pin came from the original acquisition
    stopped = client.shutdown() if client.live() is not None else {"status": "not_running"}
    if client.live() is not None:
        fail("rw-052-late-receipt", "BROKER_STILL_RUNNING", stopped=stopped)
    request = _mutation_request(
        edits=[
            {"kind": "rename", "pattern_name": SECOND_PATTERN, "name": SECOND_PATTERN + "-late"}
        ],
        output_path=str(_staging_root() / LATE_COPY_FILENAME),
    )
    job_id = str(uuid.uuid4())
    submitted = control_plane.submit("domain.plan", request, job_id=job_id, root=root)
    # Complete all queue/ownership preflight before creating an owned child.
    _identity, paths, identity_source = _queue_paths()
    publisher_id = str(uuid.uuid4())
    barrier = NATIVE_ROOT / "faults" / (job_id + ".json")
    from marvd_mcp.broker.client import EXPECTED_SERVICE_ENV

    publisher_environment = dict(os.environ)
    publisher_environment.pop(EXPECTED_SERVICE_ENV, None)
    publisher = subprocess.Popen(
        [
            sys.executable,
            "-I",
            str(Path(__file__).resolve()),
            "publish-once",
            *CONFIG.child_args(),
            "--broker-instance-id",
            publisher_id,
            "--fault-job-id",
            job_id,
            "--fault-barrier",
            str(barrier),
            "--fault-capability",
            args.fault_capability,
            "--fault-output",
            request["output_path"],
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=str(REPO),
        env=publisher_environment,
    )
    entered, request_id, fault = False, None, None
    original_error = None
    try:
        from marvd_mcp.shared.bootstrap import observe_process_identity

        write_receipt(
            "publisher-launch",
            {
                "role": "native_fence_publisher",
                "pid": publisher.pid,
                "process": observe_process_identity(publisher.pid),
                "publisher_instance_id": publisher_id,
                "service_acquisition_ref": environment["acquisition_ref"],
                "job_id": job_id,
            },
        )
        deadline = time.monotonic() + JOB_TIMEOUT_SECONDS
        while time.monotonic() < deadline and publisher.poll() is None:
            if args.fault_phase == "no-receipt":
                from native_driver_faults import mutation_matches

                for command in _v4_rows(job_id)["commands"]:
                    candidate_id = command["request_id"]
                    path = paths.file("commands", candidate_id)
                    if not path.is_file():
                        continue
                    operation = json.loads(path.read_bytes())["operation"]
                    if (
                        mutation_matches(operation, args.fault_capability, request["output_path"])
                        and paths.file("markers", candidate_id).is_file()
                        and not paths.file("receipts", candidate_id).exists()
                    ):
                        request_id, entered = candidate_id, True
                        fault = {
                            "phase": "native_entry_without_receipt",
                            "operation": operation,
                            "request_id": request_id,
                            "observed_at": now(),
                        }
                        break
                if entered:
                    break
                if barrier.is_file():
                    # Native already returned: preserve receipt, never remove it to force unknown.
                    break
                time.sleep(0.05)
                continue
            if barrier.is_file():
                try:
                    fault = json.loads(barrier.read_text(encoding="utf-8"))
                except json.JSONDecodeError:
                    time.sleep(0.05)
                    continue
                request_id = fault["request_id"]
                entered = paths.file("markers", request_id).is_file()
                break
            time.sleep(0.1)
    except BaseException as error:
        original_error = repr(error)
        raise
    finally:
        cleanup = reap_child(publisher)
        write_receipt(
            "publisher-cleanup",
            {
                "job_id": job_id,
                "publisher_instance_id": publisher_id,
                "original_error": original_error,
                **cleanup,
            },
        )
    if args.fault_phase == "no-receipt":
        return _record_unknown_restart(
            job_id=job_id,
            request_id=request_id,
            fault=fault,
            identity=_identity,
            paths=paths,
            client=client,
            cleanup=cleanup,
        )
    publisher_output = cleanup["stdout"]
    receipt_deadline = time.monotonic() + 240.0
    receipt_path = paths.file("receipts", request_id) if request_id else None
    while receipt_path is not None and time.monotonic() < receipt_deadline:
        if receipt_path is not None and receipt_path.is_file():
            break
        time.sleep(0.5)
    receipt_files = [receipt_path] if receipt_path is not None and receipt_path.is_file() else []
    saved_artifact = Path(request["output_path"])
    artifact_before = (
        {
            "path": str(saved_artifact),
            "sha256": sha256_file(saved_artifact),
            "size": saved_artifact.stat().st_size,
        }
        if saved_artifact.is_file()
        else None
    )
    job_before = JobStore(root).status(job_id)
    projection_before = next(
        (p for p in job_before.get("settled_receipts", []) if p.get("request_id") == request_id),
        None,
    )
    before = {
        "job_record": job_before,
        "projection_before": projection_before,
        "artifact": artifact_before,
        "entered": entered,
        "fault": fault,
        "cleanup": cleanup,
        "entry_counts": _entry_counts(job_id),
        "publisher_returncode": publisher.returncode,
        "publisher_output": (publisher_output or "").strip()[-400:],
        "request_id": request_id,
        "marker": None if request_id is None else str(paths.file("markers", request_id)),
        "receipt_files": [
            {"path": str(path), "sha256": sha256_file(path), "size": path.stat().st_size}
            for path in receipt_files
        ],
        "v4_rows_before_restart": _v4_rows(job_id),
        "job_state_before_restart": JobStore(root).status(job_id)["state"],
        "publisher_pid": publisher.pid,
    }
    if not entered or not receipt_files:
        fail("rw-052-late-receipt", "LATE_RECEIPT_NOT_CREATED", before=before, job=submitted)
    restarted_environment = _ensure_broker_environment(timeout=45.0)
    client = BrokerClient(root)
    restarted = {
        **restarted_environment["service"],
        "broker_acquisition_ref": restarted_environment["acquisition_ref"],
    }
    store, ownership = JobStore(root), OwnershipStore(JobStore(root))
    coordinator = InstanceCoordinator(StateDatabase(_state_database_path(), clock=time.time))
    after_restart = store.status(job_id)
    runtime = create_v3_runtime(Path(_install()["deployment_path"]))
    observed: list[dict] = []
    outcome, error = None, None
    double_reconcile, readback = {}, None
    try:
        # The reconciliation observation runs under this run own broker identity: a v4 client
        # needs a canonical broker id, and an unbound session fell back to a placeholder that is
        # not a UUID at all (measured 2026-09-24: ProtocolError from the reconciler).
        context = {
            "job_id": job_id,
            "broker_instance_id": str(restarted["instance_id"]),
            "broker_epoch": store.leader_epoch(),
            "policy_grant": None,
        }
        with runtime.bridge.job(context):
            session = runtime.bridge.session(int(_launch()["pid"]))

            def reconciler(request_id: str) -> dict:
                answer = session.reconcile(request_id)
                observed.append(
                    {
                        "request_id": request_id,
                        "receipt_ref": answer.get("receipt_ref"),
                        "transport_state": answer.get("transport_state"),
                        "api_outcome": answer.get("api_outcome"),
                        "postcondition_state": answer.get("postcondition_state"),
                        "effect_state": answer.get("effect_state"),
                        "native_started": answer.get("native_started"),
                        "command_state": answer.get("command_state"),
                        "native_entry_state": answer.get("native_entry_state"),
                    }
                )
                return answer

            if (
                ownership.recorded(_identity.key)
                and ownership.state(_identity.key)["native_state"] == "executing"
            ):
                from marvd_mcp.broker.recovery import settle_driver_publisher
                from marvd_mcp.broker.service import pid_alive

                settle_driver_publisher(
                    coordinator=coordinator,
                    ownership=ownership,
                    identity=_identity,
                    publisher=_stage("publisher-cleanup"),
                    request_id=request_id,
                    reconcile=reconciler,
                    process_alive=pid_alive,
                )
            plan = plan_recovery(
                _identity.key,
                coordinator=coordinator,
                store=store,
                ownership=ownership,
                paths=paths,
            )
            try:
                from marvd_mcp.broker.recovery import (
                    project_adopted_receipts,
                    release_settled_driver_orphan,
                )
                from marvd_mcp.broker.service import pid_alive

                first = reconciler(request_id)
                projections = project_adopted_receipts(
                    coordinator=coordinator,
                    store=store,
                    observed=[(request_id, first)],
                    broker_instance_id=str(restarted["instance_id"]),
                )
                released = release_settled_driver_orphan(
                    coordinator=coordinator,
                    ownership=ownership,
                    identity=_identity,
                    launch=_launch(),
                    publisher=_stage("publisher-cleanup"),
                    paths=paths,
                    process_alive=pid_alive,
                )
                outcome = {"status": "settled", "release": released, "projections": projections}
                event_count_before = len(store.events(job_id))
                second = reconciler(request_id)
                second_projection = project_adopted_receipts(
                    coordinator=coordinator,
                    store=store,
                    observed=[(request_id, second)],
                    broker_instance_id=str(restarted["instance_id"]),
                )
                double_reconcile = {
                    "projections": second_projection,
                    "events_before": event_count_before,
                    "events_after": len(store.events(job_id)),
                    "idempotent": len(store.events(job_id)) == event_count_before,
                }
            except RecoveryBlocked as blocked:
                error = {"reason_code": blocked.reason_code, "detail": blocked.detail}
    finally:
        runtime.close()
    if outcome is not None and error is None and args.fault_capability == "rename":
        read_job = _submit(
            "domain.read",
            {
                "deployment": _install()["deployment_path"],
                "pid": int(_launch()["pid"]),
                "workflows": ["list_patterns"],
                "compute_budget_seconds": 120.0,
            },
        )
        read_settled = _await_job(read_job["job_id"])
        readback = {
            "job_id": read_job["job_id"],
            "settled": read_settled,
            "patterns": ((read_settled.get("row") or {}).get("result") or {})
            .get("values", {})
            .get("list_patterns", []),
        }
    replayed = _v4_rows(job_id)
    entries_after = _entry_counts(job_id)
    # What the restart recorded, read back through the broker own report and from the store: the
    # settled outcome has to be visible in the job record, and the job row own verdict (written by
    # this restarted broker when it marked the interrupted job) must not have been overwritten by
    # a projection of work another broker instance issued.
    settled_status = store.status(job_id)
    broker_report = client.status(job_id)
    second_broker_report = client.status(job_id)
    reported = broker_report.get("settled_receipts") or []
    if not reported:
        reported = settled_status.get("settled_receipts") or []
    before_hashes = [row["sha256"] for row in before["receipt_files"]]
    stage_projection = next(
        (entry for entry in reported if entry.get("request_id") == request_id), None
    )
    projection_axes = (stage_projection or {}).get("projection") or {}
    projection_visible = bool(
        stage_projection is not None
        and projection_axes.get("request_id") == request_id
        and projection_axes.get("receipt_hash") in before_hashes
        and projection_axes.get("transport_state") == "responded"
        and projection_axes.get("effect_state") is not None
        and projection_axes.get("postcondition_state") is not None
    )
    effect_observed = (
        any(
            row.get("name") == SECOND_PATTERN + "-late"
            for row in (readback or {}).get("patterns", [])
        )
        if args.fault_capability == "rename"
        else bool(
            artifact_before
            and artifact_before["size"] > 0
            and saved_artifact.is_file()
            and sha256_file(saved_artifact) == artifact_before["sha256"]
        )
    )
    payload = {
        "status": "completed"
        if outcome is not None
        and error is None
        and effect_observed
        and (fault or {}).get("outcome", {}).get("effect_state") == "applied"
        and (fault or {}).get("outcome", {}).get("postcondition_state") == "passed"
        and double_reconcile.get("idempotent")
        and projection_visible
        and entries_after == before["entry_counts"]
        else "stopped",
        "fault_capability": args.fault_capability,
        "effect_observed": effect_observed,
        "fresh_readback": readback,
        "double_reconcile": double_reconcile,
        "restart_observation": {
            "request_id": request_id,
            "projection_before": projection_before,
            "reads": [broker_report, second_broker_report],
            "native_entries_before": sum(before["entry_counts"].values()),
            "native_entries_after": sum(entries_after.values()),
            "job_events_before": double_reconcile.get("events_before"),
            "job_events_after": double_reconcile.get("events_after"),
            "broker_before": publisher_id,
            "broker_after": restarted["instance_id"],
        },
        "readback_observation": {
            "mutation_request_id": request_id,
            "name_after": next(
                (
                    row.get("name")
                    for row in (readback or {}).get("patterns", [])
                    if row.get("name") == SECOND_PATTERN + "-late"
                ),
                None,
            ),
            "artifact_sha256_before": (artifact_before or {}).get("sha256"),
            "artifact_sha256_after": sha256_file(saved_artifact)
            if saved_artifact.is_file()
            else None,
        },
        "job_id": job_id,
        "request": request,
        "submitted": submitted,
        "instance": {
            "key": _identity.key,
            "pid": _identity.pid,
            "identity_source": identity_source,
        },
        "broker_environment": environment,
        "broker_stopped": stopped,
        "before_restart": before,
        "restarted": restarted,
        "job_state_after_restart": after_restart["state"],
        "job_result_after_restart": after_restart.get("result"),
        "plan": plan.as_dict(),
        "outcome": outcome,
        "error": error,
        "reconciliations": observed,
        "v4_rows_after": replayed,
        "commands_before": len(before["v4_rows_before_restart"]["commands"]),
        "commands_after": len(replayed["commands"]),
        "native_entry_counts_after": entries_after,
        "native_replay_zero": (
            bool(before["entry_counts"])
            and before["entry_counts"].get(request_id) == 1
            and entries_after == before["entry_counts"]
            and len(replayed["commands"]) == len(before["v4_rows_before_restart"]["commands"])
        ),
        "job_events_after": store.events(job_id),
        "projections": (outcome or {}).get("projections") or [],
        "job_state_after_settlement": settled_status["state"],
        "job_result_after_settlement": settled_status.get("result"),
        "settled_receipts": reported,
        "broker_report": {
            "job_id": broker_report.get("job_id"),
            "state": broker_report.get("state"),
            "settled_receipts": broker_report.get("settled_receipts"),
        },
        "stage_request_projection": stage_projection,
        "projection_visible_in_job_record": projection_visible,
        "job_state_row_untouched_by_observation": (
            settled_status["state"] == after_restart["state"]
            and settled_status.get("result") == after_restart.get("result")
        ),
    }
    write_receipt("rw-052-late-receipt", payload)
    if payload["status"] != "completed":
        fail("rw-052-late-receipt", "LATE_RECEIPT_NOT_SETTLED", **payload)
    return payload


def _record_unknown_restart(*, job_id, request_id, fault, identity, paths, client, cleanup):
    """Observe a missing-receipt crash window; never delete a receipt or replay native."""
    from marvd_mcp.broker.ownership import OwnershipStore
    from marvd_mcp.broker.store import JobStore
    from marvd_mcp.state import StateDatabase
    from marvd_mcp.state.execution import ExecutionStore

    stage = "fc-043-unknown-without-receipt"
    execution = ExecutionStore(StateDatabase(_state_database_path(), clock=time.time))
    if (
        request_id is None
        or paths.file("receipts", request_id).exists()
        or execution.receipt(request_id) is not None
    ):
        fail(stage, "NO_RECEIPT_FAULT_WINDOW_NOT_OBSERVED", fault=fault, cleanup=cleanup)
    counts_before = _entry_counts(job_id)
    from marvd_mcp.broker.client import BrokerClient

    restarted_environment = _ensure_broker_environment(timeout=45.0)
    client = BrokerClient(_authority_root())
    restarted = {
        **restarted_environment["service"],
        "broker_acquisition_ref": restarted_environment["acquisition_ref"],
    }
    store = JobStore(_authority_root())
    ownership = OwnershipStore(store)
    state = ownership.state(identity.key)
    publisher = _stage("publisher-cleanup")
    if (
        state["broker_instance_id"] != publisher["publisher_instance_id"]
        or state["native_job_id"] != job_id
    ):
        fail(stage, "PUBLISHER_SCOPE_MISMATCH", ownership=state)
    state = ownership.mark_native_unknown(
        identity.key,
        reason_code="PUBLISHER_DIED_WITHOUT_RECEIPT",
        evidence={"request_id": request_id, "fault": fault},
    )
    reads = [client.status(job_id), client.status(job_id)]
    counts_after = _entry_counts(job_id)
    receipt_arrived = (
        paths.file("receipts", request_id).exists() or execution.receipt(request_id) is not None
    )
    payload = {
        "status": "observed_unknown"
        if not receipt_arrived and reads[0]["state"] == "unknown" and counts_before == counts_after
        else "stopped",
        "job_id": job_id,
        "request_id": request_id,
        "fault": fault,
        "restarted": restarted,
        "ownership": state,
        "reads": reads,
        "entry_counts_before": counts_before,
        "entry_counts_after": counts_after,
        "receipt_arrived_during_observation": receipt_arrived,
        "native_replay_zero": bool(counts_before) and counts_before == counts_after,
    }
    write_receipt(stage, payload)
    if payload["status"] != "observed_unknown":
        fail(stage, "UNKNOWN_WINDOW_NOT_CONFIRMED", **payload)
    return payload


def stage_release_orphan(args) -> dict:
    """Release a writer row this run's own killed broker left behind (operator decision, recorded).

    An orphaned row blocks every later claim with INSTANCE_BUSY while the process that created it
    is gone. It is released through the coordinator's own release path with an explicit recovery
    acknowledgement - the same release a clean broker performs on exit - and only when no request
    is unsettled, ownership is not executing and the row describes the MD process this run launched.
    The decision, its evidence and the ownership Resolution are recorded; request and receipt rows
    are never deleted.
    """
    from marvd_mcp.broker.ownership import OwnershipStore
    from marvd_mcp.broker.recovery import RecoveryBlocked, release_settled_driver_orphan
    from marvd_mcp.broker.service import pid_alive
    from marvd_mcp.broker.store import JobStore
    from marvd_mcp.state import InstanceCoordinator, StateDatabase

    identity, paths, _ = _queue_paths()
    coordinator = InstanceCoordinator(StateDatabase(_state_database_path(), clock=time.time))
    try:
        payload = release_settled_driver_orphan(
            coordinator=coordinator,
            ownership=OwnershipStore(JobStore(_authority_root())),
            identity=identity,
            launch=_launch(),
            publisher=_stage("publisher-cleanup"),
            paths=paths,
            process_alive=pid_alive,
        )
    except RecoveryBlocked as error:
        fail("orphan-writer-release", error.reason_code, detail=error.detail)
    write_receipt("orphan-writer-release", payload)
    return payload


#: Buttons that belong to the app's own unsaved-changes decision, not to our menus.
NOT_SAVED_LABELS = frozenset(
    {'\uc544\ub2c8\uc624', 'No', '\u3044\u3044\u3048', "Don't Save", 'Do not save'}
)


def _read_owned_prompt(launch) -> dict | None:
    from native_driver_teardown import require_process_match

    from marvd_mcp.shared.bootstrap import observe_process_identity

    try:
        require_process_match(launch, observe_process_identity(launch["pid"]))
        from pywinauto import Desktop
    except (ImportError, ValueError, OSError):
        return None
    for window in Desktop(backend="uia").windows():
        try:
            if window.element_info.process_id != launch["pid"]:
                continue
            labels = [
                child.window_text().strip()
                for child in window.descendants()
                if child.element_info.control_type == "Button" and child.window_text().strip()
            ]
        except Exception:
            continue
        if NOT_SAVED_LABELS & set(labels):
            return {"window_title": window.window_text(), "buttons": labels}
    return None


def _observe_owned_save_prompt(launch, *, timeout: float = 3.0) -> dict | None:
    """Observe - never answer - the owned window's unsaved-changes prompt, within a bound.

    Read-only: the exact launched process is re-verified, only that process's windows are read
    through UIA, and nothing is clicked. A UIA read can block while the app is busy, so it runs
    in a daemon thread and a timeout means "not observed" instead of a hang inside the receipt.
    """
    import threading

    observed: dict[str, dict | None] = {}

    def read():
        observed["value"] = _read_owned_prompt(launch)

    thread = threading.Thread(target=read, daemon=True)
    thread.start()
    thread.join(timeout)
    return observed.get("value") if not thread.is_alive() else None


def _close_owned_main_window(launch) -> int | None:
    import win32con
    import win32gui
    import win32process
    from native_driver_teardown import require_process_match

    from marvd_mcp.shared.bootstrap import observe_process_identity

    found = []

    def collect(hwnd, _):
        _, owner = win32process.GetWindowThreadProcessId(hwnd)
        if (
            owner == launch["pid"]
            and win32gui.IsWindowVisible(hwnd)
            and not win32gui.GetWindow(hwnd, win32con.GW_OWNER)
        ):
            found.append(hwnd)

    win32gui.EnumWindows(collect, None)
    for hwnd in found[:8]:
        require_process_match(launch, observe_process_identity(launch["pid"]))
        _, owner = win32process.GetWindowThreadProcessId(hwnd)
        if owner != launch["pid"]:
            raise ValueError("MD_WINDOW_OWNER_CHANGED")
        win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
    return found[0] if found else None


def _abort_close_owned_main_window(launch) -> int:
    """Close exactly the recorded owned root once; never interact with a modal/prompt."""
    import win32con
    import win32gui
    import win32process
    from native_driver_teardown import require_process_match

    from marvd_mcp.shared.bootstrap import observe_process_identity

    require_process_match(launch, observe_process_identity(launch["pid"]))
    hwnd = launch["_abort_main_hwnd"]
    if (
        not win32gui.IsWindow(hwnd)
        or not win32gui.IsWindowVisible(hwnd)
        or not win32gui.IsWindowEnabled(hwnd)
        or win32gui.GetWindow(hwnd, win32con.GW_OWNER)
        or win32gui.GetAncestor(hwnd, win32con.GA_ROOT) != hwnd
    ):
        raise ValueError("ABORT_ROOT_DISABLED_OR_MODAL")
    if win32process.GetWindowThreadProcessId(hwnd)[1] != launch["pid"]:
        raise ValueError("ABORT_ROOT_OWNER_CHANGED")
    dialogs = []

    def inspect_window(other, _):
        if (
            other != hwnd
            and win32gui.IsWindowVisible(other)
            and win32process.GetWindowThreadProcessId(other)[1] == launch["pid"]
            and (
                win32gui.GetWindow(other, win32con.GW_OWNER)
                or win32gui.GetClassName(other) == "#32770"
            )
        ):
            dialogs.append(other)

    win32gui.EnumWindows(inspect_window, None)
    if dialogs:
        raise ValueError("ABORT_DIALOG_PRESENT")
    require_process_match(launch, observe_process_identity(launch["pid"]))
    win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
    return hwnd


def stage_teardown(args) -> dict:
    """Preserve MD on identity mismatch, unsettled native work or unowned broker state."""
    from native_driver_broker import ServiceAcquisition
    from native_driver_teardown import teardown

    owners = ServiceAcquisition(NATIVE_ROOT, CONFIG.run_id).cleanup_owners()
    payload = teardown(
        _launch(),
        _install(),
        owners,
        close_md=args.close_md,
        close_window=_close_owned_main_window,
        observe_save_prompt=_observe_owned_save_prompt,
        terminate_when_no_session=True,
    )
    if payload["status"] != "torn_down" and getattr(args, "discard_owned", False) and args.close_md:
        from native_driver_teardown import discard_owned_instance

        first = payload
        try:
            payload = {
                **discard_owned_instance(_launch(), _install(), owners),
                "first_attempt": first,
            }
        except Exception as error:  # noqa: BLE001 - the residual stays recorded with its reason
            payload = {
                **first,
                "discard_error": str(error),
                "discard_error_type": type(error).__name__,
            }
    write_receipt("teardown", payload)
    return payload


def stage_rollback_installation(args) -> dict:
    """Undo only this run's recorded plugin addition after safe serial teardown."""
    from native_driver_installation import rollback_registration
    from native_driver_teardown import require_process_match, settled_scope

    from marvd_mcp.broker.client import BrokerClient
    from marvd_mcp.broker.service import pid_alive
    from marvd_mcp.config import PUBLIC_PLUGIN_SETTINGS
    from marvd_mcp.shared.bootstrap import bootstrap_receipt_path, observe_process_identity
    from marvd_mcp.shared.fence import InstanceGuard
    from marvd_mcp.shared.protocol import InstanceIdentity

    guard = None
    rollback_started = False
    try:
        installation = _stage("install")  # Never a generic --deployment or current-pointer target.
        previous = _stage("teardown")
        if (
            previous.get("status") != "torn_down"
            or previous.get("broker", {}).get("stopped") is not True
        ):
            raise ValueError("SAFE_TEARDOWN_REQUIRED")
        launch = _launch()
        receipt = bootstrap_receipt_path(installation["sidecar_path"], int(launch["pid"]))
        identity = InstanceIdentity.from_mapping(json.loads(receipt.read_bytes())["instance"])
        require_process_match(launch, identity.to_dict())
        if pid_alive(identity.pid):
            require_process_match(launch, observe_process_identity(identity.pid))
        guard = InstanceGuard.for_instance(identity.to_dict(), timeout_ms=0)
        if not guard.acquire().acquired:
            raise ValueError("NATIVE_GUARD_BUSY")
        client = BrokerClient(Path(installation["authority_root"]))
        descriptor = client.descriptor()
        if client.live() is not None or descriptor and pid_alive(int(descriptor.get("pid") or 0)):
            raise ValueError("BROKER_RESTARTED_OR_UNKNOWN")
        scope = settled_scope(
            identity,
            Path(installation["state_root"]) / "state-v3.sqlite3",
            Path(installation["authority_root"]) / "jobs.sqlite3",
        )
        rollback_started = True
        payload = rollback_registration(
            installation,
            run_id=CONFIG.run_id,
            private_root=DEPLOYMENT_DESTINATION,
            settings_path=Path(PUBLIC_PLUGIN_SETTINGS),
        )
        payload["scope"] = scope
    except Exception as error:
        payload = {
            "status": "residual",
            "candidate_entry_retained": None if rollback_started else True,
            "reason_code": str(error),
            "error_type": type(error).__name__,
            "md_close_attempted": False,
            "plugin_only": True,
        }
    finally:
        if guard is not None and guard.held:
            guard.release()
    write_receipt("rollback-installation", payload)
    return payload


def _stage_or_none(name: str) -> dict:
    """One stage receipt, or an empty mapping when that stage did not run to a receipt.

    The record has to be writable from what actually happened: a case whose receipt does not exist
    is reported from the stages that do exist, never from a placeholder.
    """
    try:
        path = _receipt_path(name)
    except FileNotFoundError:
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _pinned_file_ref(path, expected_sha256, pointer=""):
    path = Path(path)
    if not isinstance(expected_sha256, str) or sha256_file(path) != expected_sha256:
        raise ValueError("EXPECTATION_ANCHOR_HASH_MISMATCH:" + str(path))
    return {
        "path": str(path.resolve()),
        "sha256": expected_sha256,
        "size": path.stat().st_size,
        "pointer": pointer,
    }


def _record_expectation_inputs(context, stages):
    """Pin authority refs before measured result projection, never infer desired outcomes."""
    from marvd_mcp.qualification.source_identity import content_digest
    from marvd_mcp.shared.codec import loads

    inputs, errors = {}, {}
    binding = {"run_id": context.run_id, "candidate_id": context.candidate_id}
    if stages.get("rw-049-readback"):
        try:
            if CONFIG.sealed_runtime is None:
                raise ValueError("SEALED_EXPECTATION_MANIFEST_REQUIRED")
            root = CONFIG.sealed_runtime.parent
            manifest = loads((root / "EXECUTION_INPUT_MANIFEST.json").read_bytes())
            if (
                manifest["content_sha256"] != context.execution_inputs_sha256
                or content_digest(manifest["files"]) != context.execution_inputs_sha256
            ):
                raise ValueError("SEALED_EXECUTION_INPUT_MISMATCH")

            def sealed(name, pointer=""):
                matches = [r for r in manifest["files"] if r["path"] == "execution-inputs/" + name]
                if len(matches) != 1:
                    raise ValueError("SEALED_EXPECTATION_INPUT_MISSING:" + name)
                return _pinned_file_ref(root / matches[0]["path"], matches[0]["sha256"], pointer)

            from native_driver_evidence import build_expectation_inputs

            stage_refs = {}
            for name in ("fixture", "rw-049-journey"):
                path = _receipt_path(name)
                stage_refs[name] = _pinned_file_ref(path, sha256_file(path))
            inputs.update(
                build_expectation_inputs(
                    context=context,
                    stage_refs=stage_refs,
                    domain_profiles_ref=sealed("domain-profiles.json"),
                    runtime_manifest_ref=sealed("runtime.json"),
                    export_root=NATIVE_ROOT,
                )
            )
        except (KeyError, OSError, ValueError, TypeError) as error:
            errors["RW-049"] = str(error)
    if stages.get("rw-050-restore"):
        try:
            stage = stages["rw-050-restore"]
            if stage["run_id"] != context.run_id:
                raise ValueError("EXPECTATION_RUN_MISMATCH")
            refs = stage["expectation_authority_refs"]
            pinned = {
                key: _pinned_file_ref(
                    refs[key]["path"], refs[key]["sha256"], refs[key].get("pointer", "")
                )
                for key in ("checkpoint", "restore_map", "source")
            }
            inputs["RW-050"] = {**binding, **pinned}
        except (KeyError, OSError, ValueError, TypeError) as error:
            errors["RW-050"] = str(error)
    return inputs, errors


def stage_record(args, *, context=None, cases=None) -> dict:
    """Publish a v2 run only after the common native evidence verifier admits it.

    No historical stage prose, cross-run copying, or local status-to-pass promotion.
    The caller owns case derivation; this boundary requires the sealed host context.
    """
    from marvd_mcp.qualification.native_evidence import NativeValidationContext, validate_native_run
    from marvd_mcp.shared.command_v4 import parse_strict_json
    from marvd_mcp.shared.protocol import InstanceIdentity

    sealed_producer_context = context is None and CONFIG.sealed_runtime is not None
    measured_context = False
    if context is None and CONFIG.sealed_runtime is not None:
        install = _install()
        sealed = sealed_runtime_identity(
            CONFIG.sealed_runtime, repo=REPO, deployment=Path(install["deployment_path"])
        )
        identity, _, _ = _queue_paths()
        context = NativeValidationContext(
            run_id=CONFIG.run_id,
            candidate_id=sealed["candidate_id"],
            source_commit=sealed["source_commit"],
            runtime_fingerprint=sealed["runtime_fingerprint"],
            instance=identity,
            authority_root=install["authority_root"],
            secret=Path(install["secret_path"]).read_bytes(),
            source_content_manifest_sha256=sealed["source_content_manifest_sha256"],
            execution_inputs_sha256=sealed["execution_inputs_sha256"],
        )
    if context is None:
        if getattr(args, "validation_context", None) is None:
            payload = {
                "schema_version": 2,
                "run_id": CONFIG.run_id,
                "execution_origin": "not_run",
                "native_executed_now": False,
                "cases": [],
                "status": "unqualified",
                "reason_code": "SEALED_VALIDATION_CONTEXT_REQUIRED",
                "attempts": [
                    {
                        "path": p.relative_to(NATIVE_ROOT).as_posix(),
                        "sha256": sha256_file(p),
                        "size": p.stat().st_size,
                    }
                    for p in sorted((NATIVE_ROOT / "stages").glob("*/*/receipt.json"))
                ],
            }
            for key in (
                "source_commit",
                "source_content_manifest_sha256",
                "execution_inputs_sha256",
                "runtime_fingerprint",
                "candidate_id",
            ):
                payload[key] = getattr(args, key, None)
            target = write_receipt("record", payload)
            return {"status": "unqualified", "native_run_path": str(target), "native_run": payload}
        fields = dict(parse_strict_json(args.validation_context.read_bytes()))
        fields["instance"] = InstanceIdentity.from_mapping(fields["instance"])
        fields["secret"] = Path(_install()["secret_path"]).read_bytes()
        context = NativeValidationContext(**fields)
    if context.run_id != CONFIG.run_id:
        fail("record", "RUN_ID_MISMATCH")
    unqualified = []
    expectation_input_errors = {}
    if cases is None:
        if getattr(args, "case_records", None) is not None:
            cases = json.loads(args.case_records.read_text(encoding="utf-8"))
        else:
            from native_driver_evidence import measured_cases

            from marvd_mcp.ipc_v4 import CommandPaths

            names = (
                "preflight",
                "launch",
                "bootstrap",
                "read",
                "rw-049-readback",
                "rw-050-restore",
                "rw-051-disconnect",
                "rw-052-late-receipt",
            )
            stages = {name: _stage_or_none(name) for name in names}
            try:
                install = _install()
                expectation_inputs, expectation_input_errors = _record_expectation_inputs(
                    context, stages
                )
                cases, unqualified, context = measured_cases(
                    context=context,
                    export_root=NATIVE_ROOT,
                    stages=stages,
                    queue_paths=CommandPaths(
                        Path(install["state_root"]) / "queue", context.instance
                    ),
                    job_rows=_v4_rows,
                    artifact_roots=[
                        NATIVE_ROOT,
                        Path(install["state_root"]),
                        Path(install["authority_root"]) / "fixtures",
                        *map(Path, install.get("artifact_roots", [])),
                    ],
                    expectation_inputs=expectation_inputs,
                )
                measured_context = True
            except (KeyError, FileNotFoundError, ValueError) as error:
                cases = []
                unqualified = [
                    {"case_id": case, "status": "unqualified", "reason": str(error)}
                    for case in ("RW-044", "RW-049", "RW-050", "RW-051", "RW-052")
                ]
    if isinstance(cases, dict) and "case_inputs" in cases:
        from native_driver_evidence import produce_case

        cases = [
            produce_case(context=context, export_root=NATIVE_ROOT, **item)
            for item in cases["case_inputs"]
        ]
    if sealed_producer_context and measured_context:
        from native_driver_evidence import finalize_case_context
        from native_driver_expectations import attach_expectation_closure

        install = _install()
        context = attach_expectation_closure(
            cases,
            context,
            export_root=NATIVE_ROOT,
            allowed_roots=[
                NATIVE_ROOT,
                CONFIG.sealed_runtime.parent,
                Path(install["state_root"]),
                *map(Path, install.get("artifact_roots", [])),
            ],
        )
        context = finalize_case_context(context, cases)
    attempts = []
    for path in sorted((NATIVE_ROOT / "stages").glob("*/*/receipt.json")):
        row = dict(parse_strict_json(path.read_bytes()))
        if row.get("run_id") != CONFIG.run_id:
            raise ValueError("ATTEMPT_RUN_MISMATCH")
        attempts.append(
            {
                "path": path.relative_to(NATIVE_ROOT).as_posix(),
                "sha256": sha256_file(path),
                "size": path.stat().st_size,
                "stage": row["stage"],
                "status": row.get("status"),
                "observed_at": row.get("observed_at"),
            }
        )
    payload = {
        "schema_version": 2,
        "execution_origin": "live",
        "native_executed_now": False,
        "record_action": "validated_same_run_projection",
        "started_at": min((r["observed_at"] for r in attempts if r["observed_at"]), default=now()),
        "finished_at": now(),
        "cases": cases,
        "attempts": attempts,
        "unqualified_cases": unqualified,
        "expectation_input_errors": expectation_input_errors,
        "command_sha256_by_case": dict(context.command_sha256_by_case),
    }
    for key in (
        "run_id",
        "candidate_id",
        "source_commit",
        "runtime_fingerprint",
        "source_content_manifest_sha256",
        "execution_inputs_sha256",
    ):
        payload[key] = getattr(context, key)
    if cases:
        validate_native_run(payload, export_root=NATIVE_ROOT, context=context)
    else:
        payload["execution_origin"] = "not_run"
    status = "recorded" if cases else "unqualified"
    context_path = None
    if sealed_producer_context and measured_context:
        context_ref, context_path = _write_validation_context(context)
        payload["validation_context_ref"] = context_ref
    else:
        payload["validation_context_ref"] = None
        payload["validation_context_reason"] = "ORIGINAL_SEALED_PRODUCER_CONTEXT_REQUIRED"
    # The run itself is immutable; only the usual latest pointer is replaceable.
    target = write_receipt("record", {**payload, "status": status})
    return {
        "status": status,
        "native_run_path": str(target),
        "native_run": payload,
        "validation_context_path": str(context_path) if context_path is not None else None,
    }


def _write_validation_context(context):
    """Package a context already derived by this sealed original-host producer."""
    from dataclasses import fields

    from marvd_mcp.qualification.native_evidence import thaw
    from marvd_mcp.shared.codec import sign

    public = {
        field.name: (
            context.instance.to_dict()
            if field.name == "instance"
            else thaw(getattr(context, field.name))
        )
        for field in fields(context)
        if field.name != "secret"
    }
    envelope = {"kind": "native_admission_context", "context": public}
    envelope["signature"] = sign(envelope, context.secret)
    path = write_receipt("validation-context", {"status": "recorded", "context_envelope": envelope})
    return {
        "path": path.relative_to(NATIVE_ROOT).as_posix(),
        "sha256": sha256_file(path),
        "size": path.stat().st_size,
    }, path


if __name__ == "__main__":
    raise SystemExit(main())
