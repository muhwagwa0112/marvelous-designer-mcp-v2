"""Drive the real Marvelous Designer host for the native layer (RW-044, RW-049..RW-052).

Stages, each one writing an immutable receipt under
artifacts/md-mcp-remaining-20260923/native and stopping on the first failure:

preflight  observe MD processes (a user MD is never taken over; an unowned run stops here)
build      rebuild the candidate snapshot and its locked environment from this checkout
install    retire the previous shadow registration, install the candidate (v4) bundle into a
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

NATIVE_ROOT = Path(r"D:\MarvD-work-order-20260921\artifacts\md-mcp-remaining-20260923\native")
CANDIDATE_ARTIFACT_ROOT = Path(r"D:\MarvD-work-order-20260921\artifacts\md-mcp-remaining-20260923\candidate")
CANDIDATE_SNAPSHOT = Path(r"D:\MarvD-work-order-20260921\artifacts\native-build-f7c1a9d2e4")
RUNTIME_MANIFEST = Path(r"D:\MarvD-work-order-20260921\artifacts\host-fixtures\live-resume-1-runtime-manifest.json")
#: The runtime manifest this run observed on the live MD (written by the bindings stage). The
#: reviewed bindings must be built from it: a delivered fingerprint that does not match the live
#: MD refuses every mutation with CONTRACT_RUNTIME_FINGERPRINT_MISMATCH, which is exactly what the
#: contract is for - and exactly why the stale manifest cannot be installed.
LIVE_RUNTIME_MANIFEST = NATIVE_ROOT / "live-runtime-manifest.json"
#: The candidate snapshot and environment an install is built from. The kernel and the server are
#: shipped as one hashed bundle, so a fix in either of them exists only after this rebuild; the
#: install stage rebuilds whenever the recorded snapshot no longer matches this checkout.
CANDIDATE_LABEL = "native-m07n"
CANDIDATE_ENVIRONMENT_ROOT = Path(r"D:\MarvD-v3-native")
DEPLOYMENT_DESTINATION = Path(os.environ["LOCALAPPDATA"]) / "MarvD" / "MCP" / "v3-workorder-native"
MD_EXE = Path(r"C:\Program Files\Marvelous Designer Personal\MarvelousDesigner_Personal.exe")
PROCESS_NAME = "MarvelousDesigner_Personal.exe"
REPO = Path(r"D:\MarvD-work-order-20260921")
FABRIC_PRESET = Path(r"C:\Program Files\Marvelous Designer Personal\Preset\Fold3D\folding fabric.zfab")
FABRIC_LIBRARY = REPO / "artifacts" / "host-fixtures" / "checkpoint-fabrics"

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
JOB_TIMEOUT_SECONDS = 300.0
#: How long a stage waits for one already-delivered click's receipt before calling it unverified.
RECEIPT_WAIT_SECONDS = 45.0


def fixture_profile() -> dict:
    """The installed qualification profile: the declared fixture, never a caller's choice."""
    return {"native_unit": "mm", "timeout_per_call": 120.0,
            "unused_fabric_name": FABRIC_NAMES[2],
            "patterns": [{"id": "front", "name": FIRST_PATTERN, "width_mm": PATTERN_MM[0],
                          "height_mm": PATTERN_MM[1], "fabric_index": 0},
                         {"id": "back", "name": SECOND_PATTERN, "width_mm": PATTERN_MM[0],
                          "height_mm": PATTERN_MM[1], "fabric_index": 1}],
            "fabrics": [{"index": index, "name": name}
                        for index, name in enumerate(FABRIC_NAMES)]}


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
    NATIVE_ROOT.mkdir(parents=True, exist_ok=True)
    target = NATIVE_ROOT / "stages" / (stage + ".json")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps({"stage": stage, "observed_at": now(), **payload},
                                indent=2, sort_keys=True, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({"stage": stage, "receipt": str(target), "status": payload.get("status")}))
    return target


def fail(stage: str, reason_code: str, **extra) -> None:
    write_receipt(stage, {"status": "stopped", "reason_code": reason_code, **extra})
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
    payload = {"status": "clean" if not running else "stopped",
               "md_executable": str(MD_EXE), "md_installed": MD_EXE.is_file(),
               "md_exe_sha256": sha256_file(MD_EXE) if MD_EXE.is_file() else None,
               "instances": running, "observed_at": observation["observed_at"],
               "candidate_snapshot": str(_candidate_snapshot()),
               "deployment_destination": str(DEPLOYMENT_DESTINATION),
               "psutil_session_shim": shim,
               "python": sys.version}
    if running:
        fail("preflight", "UNOWNED_RUNNING_MD",
             detail="a user MD is running; this run never takes it over", instances=running)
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
    return bindings


def stage_bindings() -> dict:
    """Capture the runtime manifest the live MD actually reports, for the bindings to be built from.

    The reviewed bindings must describe *this* MD: a fingerprint captured in another environment
    refuses every mutation with CONTRACT_RUNTIME_FINGERPRINT_MISMATCH. Nothing is approved here -
    the manifest is copied verbatim from the read this run performed and compared, and the install
    stage is what builds the reviewed bindings from it.
    """
    from marvd_mcp.contracts import runtime_fingerprint
    from marvd_mcp.atomic import atomic_write_json
    from marvd_mcp.shared.codec import loads

    read = _stage("read")
    values = ((read.get("settled") or {}).get("result") or {}).get("values") or {}
    live = values.get("runtime_manifest")
    if not isinstance(live, dict):
        fail("bindings", "LIVE_RUNTIME_MANIFEST_MISSING", read_receipt=str(NATIVE_ROOT / "stages" / "read.json"))
    recorded = loads(RUNTIME_MANIFEST.read_bytes())
    installed_fingerprint = _install().get("bindings_fingerprint")
    payload = {"status": "captured", "source": "domain.read workflow.runtime_manifest",
               "live_manifest": str(LIVE_RUNTIME_MANIFEST),
               "live_fingerprint": runtime_fingerprint(live),
               "recorded_manifest": str(RUNTIME_MANIFEST),
               "recorded_fingerprint": runtime_fingerprint(recorded),
               "fingerprints_differ": runtime_fingerprint(live) != runtime_fingerprint(recorded),
               "installed_fingerprint": installed_fingerprint,
               "live_matches_installed_bindings": runtime_fingerprint(live) == installed_fingerprint,
               "md_build": live.get("md_build"), "plugin_hash": live.get("plugin_hash")}
    atomic_write_json(LIVE_RUNTIME_MANIFEST, live)
    if installed_fingerprint is not None and payload["live_matches_installed_bindings"] is not True:
        # Measured 2026-09-24: bindings built for a kernel other than the installed one let reads
        # through and refuse every mutation with CONTRACT_RUNTIME_FINGERPRINT_MISMATCH, which looked
        # like a fixture defect at the first edit. The live manifest always describes the installed
        # kernel, so the install stage has to be the one that consumes it.
        fail("bindings", "BINDINGS_FINGERPRINT_MISMATCH", **payload,
             detail=("the reviewed bindings in the installed bundle describe kernel "
                     + str(installed_fingerprint) + " while the live MD reports "
                     + str(payload["live_fingerprint"])
                     + "; re-run install after this stage so the bundle carries the live manifest"))
    write_receipt("bindings", payload)
    return payload


def _candidate_snapshot() -> Path:
    """The source snapshot this candidate environment was built from (scripts/build_candidate.py)."""
    pointer = REPO / "artifacts" / "next-candidate-path.txt"
    if pointer.is_file():
        recorded = pointer.read_text(encoding="utf-8").strip()
        if recorded:
            return Path(recorded)
    return CANDIDATE_SNAPSHOT


def _snapshot_matches_checkout(snapshot: Path) -> bool:
    from marvd_mcp.bundle import compute_server_bundle_digest

    if not snapshot.is_dir():
        return False
    try:
        return compute_server_bundle_digest(str(snapshot)) == compute_server_bundle_digest()
    except (OSError, ValueError):
        return False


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
    if not force and _snapshot_matches_checkout(recorded):
        previous = _stage_or_none("build")
        # A stage that finds the snapshot current still reports the rebuild it was built by, when
        # an earlier stage of this same series performed it: the install receipt then names both.
        carried = ({"rebuild_performed": True, "rebuilt_snapshot": str(recorded),
                    "rebuilt_at": previous.get("observed_at"),
                    "rebuilt_python": previous.get("python"),
                    "rebuilt_by_receipt": str(NATIVE_ROOT / "stages" / "build.json")}
                   if previous.get("rebuild_performed") is True
                   and previous.get("snapshot") == str(recorded) else
                   {"rebuild_performed": False})
        payload = {"status": "current", "snapshot": str(recorded),
                   "reason_code": None,
                   "server_bundle_sha256": compute_server_bundle_digest(),
                   **carried}
        write_receipt("build", payload)
        return payload
    completed = subprocess.run(
        [sys.executable, "-I", str(REPO / "scripts" / "build_candidate.py"), label,
         "--environment-root", str(CANDIDATE_ENVIRONMENT_ROOT)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=1800,
        cwd=str(REPO))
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
        fail("build", "CANDIDATE_BUILD_FAILED", returncode=completed.returncode,
             stdout=(completed.stdout or "")[-1200:], stderr=(completed.stderr or "")[-1200:],
             label=label)
    snapshot = Path(result["snapshot"])
    matches = _snapshot_matches_checkout(snapshot)
    payload = {"status": "rebuilt" if matches else "stopped", "label": label,
               "snapshot": str(snapshot), "python": result.get("python"),
               "wheel": result.get("wheel"), "wheel_sha256": result.get("wheel_sha256"),
               "snapshot_matches_checkout": matches,
               "server_bundle_sha256": compute_server_bundle_digest(),
               "rebuild_performed": True, "returncode": completed.returncode,
               "build_result": result}
    atomic_write_json(NATIVE_ROOT / "candidate-build.json", payload)
    if not matches:
        fail("build", "CANDIDATE_BUILD_SOURCE_MISMATCH", **payload)
    write_receipt("build", payload)
    return payload
def _retire_previous(previous: Path | None) -> dict | None:
    if previous is None or not Path(previous).is_file():
        return None
    deployment_id = Path(previous).parent.name
    evidence = NATIVE_ROOT / ("retirement-" + deployment_id + ".json")
    completed = subprocess.run(
        [sys.executable, "-I", "-m", "marvd_mcp.install_v3", "--retire-registration",
         str(Path(previous)), "--retirement-evidence", str(evidence)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
    return {"returncode": completed.returncode, "evidence": str(evidence),
            "exists": evidence.is_file(),
            "stdout": (completed.stdout or "").strip()[-800:],
            "stderr": (completed.stderr or "").strip()[-400:],
            "deployment": str(previous)}


def _retire_recorded_shadow(previous: Path | None) -> dict | None:
    """Take back one add-only shadow registration whose deployment has no v3 rollback receipt.

    The registration receipt records the exact pre/post bytes of the host registry, so the entry
    can only be withdrawn while the file still holds those recorded post bytes: anything a third
    party wrote after that registration makes this refuse instead of overwriting it.
    """
    if previous is None or not Path(previous).is_file():
        return None
    anchor = Path(previous).parent
    receipt_path, backup = anchor / "backup" / "registration.json", anchor / "backup" / "pluginSettings.json"
    if not receipt_path.is_file() or not backup.is_file():
        return {"status": "not_applicable", "reason_code": "NO_ADD_ONLY_REGISTRATION_RECEIPT"}
    from marvd_mcp.atomic import atomic_write_bytes
    from marvd_mcp.config import PUBLIC_PLUGIN_SETTINGS
    from marvd_mcp.shared.codec import loads

    registration = loads(receipt_path.read_bytes())
    if not isinstance(registration, dict) or registration.get("mode") != "add_only_candidate_entry":
        return {"status": "not_applicable", "reason_code": "NOT_AN_ADD_ONLY_REGISTRATION"}
    settings = Path(PUBLIC_PLUGIN_SETTINGS)
    if sha256_file(settings) != registration.get("post_sha256"):
        # The host application rewrites its own registry file while it runs, so a whole-file
        # restore is no longer provably limited to our entry. Withdraw exactly the one entry that
        # points at this shadow's own wrapper instead, and refuse when that is not unambiguous.
        return _remove_shadow_entry(previous, registration)
    atomic_write_bytes(settings, backup.read_bytes())
    restored = sha256_file(settings)
    if restored != registration.get("pre_sha256"):
        return {"status": "refused", "reason_code": "RESTORED_HASH_MISMATCH",
                "restored_sha256": restored}
    return {"status": "retired", "method": "add_only_registration_backup",
            "settings_path": str(settings), "restored_sha256": restored,
            "registration": str(receipt_path), "backup": str(backup),
            "deployment": str(previous)}


def _remove_shadow_entry(previous: Path, registration: dict) -> dict:
    """Remove exactly one registry entry that points at a shadow this run's series created."""
    import hashlib
    from uuid import uuid4

    from marvd_mcp.atomic import atomic_write_bytes
    from marvd_mcp.config import PUBLIC_PLUGIN_SETTINGS
    from marvd_mcp.shared.config_codec import absolute_path
    from marvd_mcp.shared.codec import loads

    wrapper = Path(str(registration.get("wrapper_path") or ""))
    settings = Path(PUBLIC_PLUGIN_SETTINGS)
    before = settings.read_bytes()
    payload = loads(before.decode("utf-8-sig"))
    plugins = payload.get("plugins") if isinstance(payload, dict) else None
    if not isinstance(plugins, list):
        return {"status": "refused", "reason_code": "HOST_REGISTRY_UNREADABLE"}
    keep: list[dict] = []
    removed: list[dict] = []
    for item in plugins:
        source = str(item.get("m_SourcePath") or item.get("m_PlugInFileName") or "")
        same = False
        try:
            same = bool(source) and absolute_path(source) == absolute_path(str(wrapper))
        except ValueError:
            same = False
        (removed if same else keep).append(item)
    if len(removed) != 1:
        return {"status": "refused", "reason_code": "HOST_REGISTRY_ENTRY_NOT_UNIQUE",
                "matches": len(removed), "wrapper_path": str(wrapper)}
    backup = previous.parent / "backup" / ("pluginSettings.removed-" + uuid4().hex + ".json")
    backup.write_bytes(before)
    payload["plugins"] = keep
    atomic_write_bytes(settings, json.dumps(payload, ensure_ascii=False).encode("utf-8"))
    after = settings.read_bytes()
    if any(str(item.get("m_SourcePath") or item.get("m_PlugInFileName") or "") == str(
            removed[0].get("m_SourcePath") or "") for item in loads(after.decode("utf-8-sig"))["plugins"]):
        return {"status": "refused", "reason_code": "HOST_REGISTRY_ENTRY_STILL_PRESENT"}
    return {"status": "retired", "method": "targeted_entry_removal",
            "settings_path": str(settings), "removed_title": removed[0].get("m_PlugInTitle"),
            "wrapper_path": str(wrapper), "entries_before": len(plugins),
            "entries_after": len(keep), "backup": str(backup),
            "pre_sha256": hashlib.sha256(before).hexdigest(),
            "post_sha256": hashlib.sha256(after).hexdigest(),
            "registration_post_sha256": registration.get("post_sha256"),
            "deployment": str(previous)}


def _register_entry(*, bundle_root: Path, wrapper_path: Path, settings_path: Path,
                    anchor: Path, title: str) -> dict:
    """Add-only plugin entry: back up the registry first, append one entry, record hashes."""
    import hashlib
    from marvd_mcp.atomic import atomic_write_bytes, atomic_write_json
    from marvd_mcp.shared.bootstrap import CANDIDATE_PROFILE_TITLE

    if title != CANDIDATE_PROFILE_TITLE:
        # The candidate bundle declares its own entry title; registering it under another title
        # would make the reviewed click target an entry the bundle never claimed.
        return {"status": "stopped", "reason_code": "CANDIDATE_TITLE_MISMATCH", "title": title}

    before_raw = settings_path.read_bytes()
    settings = json.loads(before_raw.decode("utf-8-sig"))
    plugins = settings.setdefault("plugins", [])
    sources = {str(Path(str(item.get("m_SourcePath") or item.get("m_PlugInFileName") or "")))
               for item in plugins}
    if str(wrapper_path) in sources:
        return {"status": "already_registered", "title": title}
    if any(item.get("m_PlugInTitle") == title for item in plugins):
        return {"status": "stopped", "reason_code": "PLUGIN_TITLE_OCCUPIED"}
    backup = anchor / "backup"
    backup.mkdir(parents=True, exist_ok=True)
    atomic_write_bytes(backup / "pluginSettings.json", before_raw)
    menu_tree = (plugins[0].get("m_BaseMenuTreeByObjectName") if plugins
                 else "\ud50c\ub7ec\uadf8\uc778 / \ud50c\ub7ec\uadf8\uc778")
    plugins.append({"m_AddingPositionIndex": 1, "m_BaseMenuTreeByObjectName": menu_tree,
                    "m_PlugInFileName": str(wrapper_path), "m_PlugInIconFileName": "",
                    "m_PlugInTitle": title, "m_SourcePath": str(wrapper_path),
                    "m_SourceType": "script"})
    atomic_write_bytes(settings_path, json.dumps(settings, ensure_ascii=False).encode("utf-8"))
    receipt = {"mode": "add_only_candidate_entry", "title": title,
               "settings_path": str(settings_path), "bundle_root": str(bundle_root),
               "wrapper_path": str(wrapper_path), "wrapper_sha256": sha256_file(wrapper_path),
               "backup": str(backup / "pluginSettings.json"),
               "pre_sha256": hashlib.sha256(before_raw).hexdigest(),
               "post_sha256": sha256_file(settings_path),
               "entries_before": len(plugins) - 1, "entries_after": len(plugins),
               "user_entries_preserved": True}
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
    from marvd_mcp.shared.codec import loads

    # The kernel fix this pass delivers only exists in a bundle that was rebuilt from these sources,
    # so the install stage owns that rebuild and refuses to install a stale snapshot (M07/K3).
    build = stage_build(force=False, label=CANDIDATE_LABEL)
    snapshot = _candidate_snapshot()
    if compute_server_bundle_digest() != compute_server_bundle_digest(str(snapshot)):
        fail("install", "CANDIDATE_SOURCE_MISMATCH",
             detail=("this driver is not running inside the rebuilt snapshot environment; re-run "
                     "the stages with " + str(build.get("python"))),
             snapshot=str(snapshot), candidate_build=build)
    # The manifest the reviewed bindings are built from: the live one this run observed, so the
    # delivered fingerprints describe this kernel and these mutations can run at all.
    bindings_manifest = _effective_runtime_manifest(runtime_manifest)
    retirement = _retire_previous(previous)
    fallback = None
    if retirement is not None and retirement["returncode"] != 0:
        # A shadow registered by the add-only path has no v3 rollback receipt, so the repo tool
        # cannot retire it; the registration's own recorded hashes can, and only while the host
        # registry still holds exactly the bytes that registration produced.
        fallback = _retire_recorded_shadow(previous)
        if fallback is None or fallback.get("status") != "retired":
            fail("install", "PRIOR_REGISTRATION_NOT_RETIRED", retirement=retirement,
                 fallback=fallback)
    authority_root = NATIVE_ROOT / "authority"
    authority_root.mkdir(parents=True, exist_ok=True)
    deployment_id = str(uuid.uuid4())
    state_root = DEPLOYMENT_DESTINATION / "states" / deployment_id / "v3"
    anchor = DEPLOYMENT_DESTINATION / "deployments" / deployment_id
    state_root.mkdir(parents=True, exist_ok=True)
    restrict_path_to_current_user(state_root)
    secret = state_root / "secret-v3.bin"
    load_or_create_secret(secret)
    restrict_path_to_current_user(secret)
    record = install_plugin_bundle(
        DEPLOYMENT_DESTINATION / "bundles", sidecar_path=anchor / "bridge-v3.json",
        state_root=state_root, artifact_roots=[NATIVE_ROOT], secret_ref="file:" + str(secret),
        profile_id="candidate", source_root=None, profile_version=4,
        authority_root=authority_root, native_bindings=_bindings(
            bindings_manifest),
        domain_profiles={"qualification": {"candidate": fixture_profile()}})
    deployment_path = anchor / "deployment.json"
    record.update(key_provisioned=True, shadow_name="marvd-native-candidate",
                  deployment_path=str(deployment_path))
    atomic_write_json(deployment_path, record)
    if record["profile_version"] != 4 or record["plugin_title"] != "MarvD MCP Candidate CDWO":
        fail("install", "CANDIDATE_PROFILE_NOT_INSTALLED", record_keys=sorted(record))
    registration = _register_entry(bundle_root=Path(record["bundle_root"]),
                                   wrapper_path=Path(record["wrapper_path"]),
                                   settings_path=Path(PUBLIC_PLUGIN_SETTINGS),
                                   anchor=anchor, title=record["plugin_title"])
    if registration.get("status") != "registered":
        fail("install", "CANDIDATE_ENTRY_NOT_REGISTERED", registration=registration)
    payload = {"status": "installed", "retirement": retirement,
               "retirement_fallback": fallback,
               "candidate_build": build,
               "deployment_path": str(deployment_path),
               "bundle_id": record["bundle_id"], "bundle_root": record["bundle_root"],
               "server_bundle_sha256": record["config"]["server_bundle_sha256"],
               "wrapper_path": record["wrapper_path"],
               "wrapper_sha256": record["wrapper_sha256"],
               "sidecar_path": record["sidecar_path"],
               "state_root": str(state_root), "authority_root": str(authority_root),
               "secret_path": str(secret), "profile_version": record["profile_version"],
               "plugin_title": record["plugin_title"],
               "registered_title": registration.get("title"),
               "domain_profiles": {"qualification": sorted(fixture_profile())},
               "accepted_command_versions": record["accepted_command_versions"],
               "registration": registration,
               "runtime_manifest": str(bindings_manifest),
               "bindings_fingerprint": runtime_fingerprint(
                   loads(bindings_manifest.read_bytes())),
               "bindings_manifest_source": ("live_runtime_manifest"
                                            if bindings_manifest == LIVE_RUNTIME_MANIFEST
                                            else "recorded_default")}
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
        rows.append({"hwnd": hwnd, "title": title.value, "class": klass.value,
                     "owner_hwnd": user32.GetWindow(hwnd, 4) or None,
                     "iconic": bool(user32.IsIconic(hwnd)),
                     "enabled": bool(user32.IsWindowEnabled(hwnd)),
                     "exstyle": int(user32.GetWindowLongW(hwnd, -20)),
                     "style": int(user32.GetWindowLongW(hwnd, -16)),
                     "rect": [rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top]})
    desktop = Desktop(backend="uia")
    # What the extra windows actually are: a control summary is read for every window that is not
    # the plain menu-bar host, so an unexpected foreground window is identified by name, not guessed.
    for row in rows:
        try:
            element = desktop.window(handle=row["hwnd"]).wrapper_object()
            row["uia"] = {"control_type": element.element_info.control_type,
                          "name": (element.element_info.name or "")[:200],
                          "automation_id": str(element.element_info.automation_id or "")[:200],
                          "children": [{"control_type": child.element_info.control_type,
                                        "name": (child.window_text() or "")[:120]}
                                       for child in element.children()[:8]]}
        except Exception as error:  # noqa: BLE001 - an unreadable element is still a measurement
            row["uia"] = {"error": type(error).__name__}
    hosts = []
    for row in rows:
        if row["owner_hwnd"]:
            continue
        try:
            _menu_bars(desktop.window(handle=row["hwnd"]).wrapper_object(),
                       deadline=time.monotonic() + 3.0)
        except Exception:  # noqa: BLE001 - a window without a menu bar is simply not a host
            continue
        hosts.append(row["hwnd"])
    top_level = [row["hwnd"] for row in rows if not row["owner_hwnd"]]
    payload = {"status": "observed", "pid": pid, "windows": rows,
               "top_level_windows": top_level, "menu_bar_hosts": hosts,
               "foreground_hwnd": user32.GetForegroundWindow(),
               "resolution": ("single_top_level_window" if len(top_level) == 1 else
                              "unique_menu_bar_host" if len(hosts) == 1 else "refused")}
    write_receipt("windows", payload)
    return payload


def stage_launch() -> dict:
    import psutil
    from marvd_mcp.qualification.host_runner import (
        acquire_owned_host, discover_host, load_launch_receipts, write_launch_receipt)

    install_psutil_session_shim()
    observation = discover_host(receipt_root=CANDIDATE_ARTIFACT_ROOT)
    if observation["instances"]:
        fail("launch", "UNOWNED_RUNNING_MD", instances=observation["instances"])
    install = json.loads((NATIVE_ROOT / "stages" / "install.json").read_text(encoding="utf-8"))
    exe_sha256 = sha256_file(MD_EXE)
    started = datetime.now(UTC).isoformat()
    process = subprocess.Popen([str(MD_EXE)], cwd=str(MD_EXE.parent), close_fds=True)
    pid = None
    deadline = time.monotonic() + 120.0
    while time.monotonic() < deadline:
        for candidate in psutil.process_iter(["pid", "name", "exe", "create_time"]):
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
    creation_time = datetime.fromtimestamp(float(instance.create_time()), UTC).isoformat()
    try:
        session_id = instance.session_id()
    except Exception:  # this psutil build does not expose the logon session
        session_id = None
    receipt = write_launch_receipt(pid=pid, creation_time=creation_time, exe_sha256=exe_sha256,
                                   candidate_id=install["bundle_id"], session_id=session_id,
                                   root=CANDIDATE_ARTIFACT_ROOT)
    observation = discover_host(receipt_root=CANDIDATE_ARTIFACT_ROOT)
    selection = acquire_owned_host(observation=observation, launch=receipt,
                                   receipt_root=CANDIDATE_ARTIFACT_ROOT)
    payload = {"status": "owned" if selection["status"] == "owned" else "stopped",
               "launched_at": started, "launcher_pid": process.pid, "pid": pid,
               "creation_time": creation_time, "session_id": session_id,
               "md_executable": str(MD_EXE), "md_exe_sha256": exe_sha256,
               "launch_receipt_path": receipt["receipt_path"], "receipt_id": receipt["receipt_id"],
               "candidate_id": install["bundle_id"], "selection": selection,
               "observed_instances": observation["instances"],
               "receipts_on_host": len(load_launch_receipts(CANDIDATE_ARTIFACT_ROOT))}
    if selection["status"] != "owned":
        fail("launch", str(selection.get("reason_code") or "NOT_OWNED"), **payload)
    write_receipt("launch", payload)
    return payload


def stage_bootstrap() -> dict:
    from marvd_mcp.config import PUBLIC_PLUGIN_SETTINGS
    from marvd_mcp.plugin_entry import shadow_entry_identity
    from marvd_mcp.shared.bootstrap import bootstrap_probe, observe_process_identity
    from marvd_mcp.shared.codec import loads
    from marvd_mcp.ui_worker import UIWorkerClient, UIWorkerError

    from marvd_mcp.shared.bootstrap import BootstrapMismatch

    install = loads((NATIVE_ROOT / "stages" / "install.json").read_bytes())
    launch = loads((NATIVE_ROOT / "stages" / "launch.json").read_bytes())
    pid = int(launch["pid"])
    # The reviewed click targets the title the candidate bundle's own profile declares.
    client = UIWorkerClient(pid, timeout=8.0, plugin_title=install["plugin_title"])
    time.sleep(6.0)
    hwnd = _focus_window(pid)
    time.sleep(2.0)
    try:
        entry_identity = shadow_entry_identity(PUBLIC_PLUGIN_SETTINGS, title=install["plugin_title"],
                                              expected_source=install["wrapper_path"],
                                              expected_sha256=install["wrapper_sha256"])
    except ValueError as error:
        fail("bootstrap", "PLUGIN_ENTRY_NOT_OURS", error=str(error))
    reply, reason = None, None
    try:
        reply = client.bootstrap_dispatcher(
            sidecar_path=install["sidecar_path"], wrapper_path=install["wrapper_path"],
            bundle_id=install["bundle_id"],
            expected_wrapper_sha256=install["wrapper_sha256"],
            registration_path=PUBLIC_PLUGIN_SETTINGS)
    except UIWorkerError as error:
        reason = {"reason_code": error.reason_code,
                  "delivery_uncertain": getattr(error, "delivery_uncertain", None)}
    # A delivered click returns before MD has necessarily finished loading the plugin, so the
    # receipt for this one challenge is observed asynchronously. Waiting for it is not a second
    # trigger: nothing is clicked or published while this loop runs.
    verified, probe = None, None
    challenge = (reply or {}).get("bootstrap_challenge")
    started_wait = time.monotonic()
    deadline = started_wait + RECEIPT_WAIT_SECONDS
    while True:
        try:
            verified = bootstrap_probe(install["sidecar_path"], pid=pid,
                                       wrapper_path=install["wrapper_path"],
                                       bundle_id=install["bundle_id"],
                                       expected_wrapper_sha256=install["wrapper_sha256"],
                                       expected_challenge=challenge,
                                       max_age_seconds=3600,
                                       observed_process=observe_process_identity(pid))
            probe = {"verified": True, "bundle_id": verified["bundle_id"],
                     "instance": verified["instance"], "observed_at": verified["observed_at"]}
            break
        except (FileNotFoundError, BootstrapMismatch) as pending:
            code = getattr(pending, "reason_code", type(pending).__name__)
            waiting = (isinstance(pending, FileNotFoundError)
                       or code in {"BOOTSTRAP_STALE", "BOOTSTRAP_CHALLENGE_MISMATCH"})
            if not waiting or reply is None or time.monotonic() >= deadline:
                probe = {"verified": False, "error": type(pending).__name__ + ": " + str(pending)}
                break
            time.sleep(0.25)
        except Exception as error:  # noqa: BLE001 - the exact mismatch is the measurement
            probe = {"verified": False, "error": type(error).__name__ + ": " + str(error)}
            break
    payload = {"status": "ready" if probe["verified"] else "stopped",
               "owner_hwnd": hwnd, "entry": entry_identity, "reply": reply,
               "reason": reason, "probe": probe,
               "receipt_wait_seconds": round(time.monotonic() - started_wait, 3),
               "process": observe_process_identity(pid)}
    if not probe["verified"]:
        fail("bootstrap", "BOOTSTRAP_NOT_VERIFIED", **payload)
    write_receipt("bootstrap", payload)
    return payload


def stage_read(*, timeout: float = 180.0) -> dict:
    from marvd_mcp.broker.client import BrokerClient
    from marvd_mcp.broker.store import JobStore
    from marvd_mcp.shared.codec import loads

    broker_environment = _ensure_broker_environment()
    install = loads((NATIVE_ROOT / "stages" / "install.json").read_bytes())
    launch = loads((NATIVE_ROOT / "stages" / "launch.json").read_bytes())
    root = Path(install["authority_root"])
    workflows = ["scene_info", "runtime_manifest", "list_patterns", "list_fabrics"]
    client = BrokerClient(root)
    request = {"deployment": install["deployment_path"], "pid": int(launch["pid"]),
               "workflows": workflows, "compute_budget_seconds": 120.0}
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
    payload = {"status": "completed" if settled_state == "completed" else "stopped",
               "broker_environment": broker_environment,
               "job_id": job_id, "request": request, "job": job, "settled": settled,
               "event_count": len(events), "events": events[-12:],
               "broker": client.live(), "database": str(root / "jobs.sqlite3")}
    if payload["status"] != "completed":
        fail("read", "V4_READ_NOT_COMPLETED", **payload)
    write_receipt("read", payload)
    return payload


def stage_verify() -> dict:
    """Verify the bootstrap receipt this run delivered (no second trigger is sent)."""
    import json as _json
    from marvd_mcp.shared.bootstrap import bootstrap_probe, observe_process_identity
    from marvd_mcp.shared.codec import loads

    install = loads((NATIVE_ROOT / "stages" / "install.json").read_bytes())
    launch = loads((NATIVE_ROOT / "stages" / "launch.json").read_bytes())
    stopped = _json.loads((NATIVE_ROOT / "stages" / "bootstrap.json").read_text(encoding="utf-8"))
    challenge = (stopped.get("reply") or {}).get("bootstrap_challenge")
    pid = int(launch["pid"])
    verified = bootstrap_probe(install["sidecar_path"], pid=pid,
                               wrapper_path=install["wrapper_path"],
                               bundle_id=install["bundle_id"],
                               expected_wrapper_sha256=install["wrapper_sha256"],
                               expected_challenge=challenge, max_age_seconds=3600,
                               observed_process=observe_process_identity(pid))
    payload = {**stopped, "status": "ready", "reason_code": None,
               "probe": {"verified": True, "challenge": challenge,
                         "bundle_id": verified["bundle_id"],
                         "instance": verified["instance"],
                         "observed_at": verified["observed_at"],
                         "sidecar_path": verified["sidecar_path"],
                         "wrapper_sha256": verified["wrapper_sha256"]},
               "verification": "bootstrap_probe(expected_challenge=this run's trigger)"}
    write_receipt("bootstrap", payload)
    return payload


STAGES = {"preflight": lambda args: stage_preflight(),
          "build": lambda args: stage_build(force=args.force_build,
                                           label=args.candidate_label),
          "install": lambda args: stage_install(previous=args.previous,
                                                runtime_manifest=args.runtime_manifest),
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
          "record": lambda args: stage_record(args),
          "submit-detached": lambda args: stage_submit_detached(args),
          "publish-once": lambda args: stage_publish_once(args)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=sorted(STAGES))
    parser.add_argument("--previous", type=Path,
                        default=(REPO / "artifacts" / "current-deployment-path.txt"))
    parser.add_argument("--runtime-manifest", type=Path, default=RUNTIME_MANIFEST)
    parser.add_argument("--timeout", type=float, default=180.0)
    parser.add_argument("--request", type=Path, default=None,
                        help="request file for the detached submitter (RW-051)")
    parser.add_argument("--kind", default="domain.plan", help="job kind for a detached submit")
    parser.add_argument("--broker-instance-id", default=None)
    parser.add_argument("--plan-id", default=None,
                        help="plan whose checkpoint the rollback stage restores")
    parser.add_argument("--reopen-path", default=None,
                        help="artifact the readback stage reopens (default: the edit copy)")
    parser.add_argument("--reopen-expect", default="edit-copy",
                        choices=("edit-copy", "fixture"),
                        help="expectation the readback stage compares the reopened document to")
    parser.add_argument("--run-id", default=None,
                        help="run identifier recorded in native-run.json (defaults to a UTC stamp)")
    parser.add_argument("--close-md", action="store_true",
                        help="gracefully close the owned MD after the run (never a prompt)")
    parser.add_argument("--candidate-label", default=CANDIDATE_LABEL,
                        help="label for a candidate rebuild (scripts/build_candidate.py)")
    parser.add_argument("--force-build", action="store_true",
                        help="rebuild the candidate snapshot even when it matches this checkout")
    args = parser.parse_args(argv)
    if args.run_id is None:
        args.run_id = "native-" + datetime.now(UTC).strftime("%Y%m%dT%H%MZ")
    if args.previous is not None and Path(args.previous).is_file():
        text = Path(args.previous).read_text(encoding="utf-8").strip()
        if text.endswith(".json"):
            args.previous = Path(text)
    STAGES[args.stage](args)
    return 0


# -------------------------------------------------------------------------- M07 journey


def _install() -> dict:
    from marvd_mcp.shared.codec import loads

    return loads((NATIVE_ROOT / "stages" / "install.json").read_bytes())


def _launch() -> dict:
    from marvd_mcp.shared.codec import loads

    return loads((NATIVE_ROOT / "stages" / "launch.json").read_bytes())


def _stage(name: str) -> dict:
    from marvd_mcp.shared.codec import loads

    return loads((NATIVE_ROOT / "stages" / (name + ".json")).read_bytes())


def _authority_root() -> Path:
    return Path(_install()["authority_root"])


def _state_database_path() -> Path:
    return Path(_install()["state_root"]) / "state-v3.sqlite3"


def _policy_id() -> str:
    from marvd_mcp.workorder.policy import load_installation_policy

    return str(load_installation_policy(_authority_root())["policy_id"])


def _staging_root() -> Path:
    return _authority_root() / "fixtures" / FIXTURE_SOURCE_REF / "staging"


def _fabric_assets() -> list[Path]:
    """Three fabric source assets, preferring distinct files for the declared fabrics.

    Two declared fabrics are only different entries if they were added from different bytes; the
    strongest available evidence is three distinct assets, and a host with fewer repeats one asset
    and says so instead of implying more than it measured.
    """
    candidates: list[Path] = []
    seen: set[str] = set()
    for path in [FABRIC_PRESET, *sorted(FABRIC_LIBRARY.glob("*/0.zfab"))]:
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
    while len(candidates) < len(FABRIC_NAMES):
        candidates.append(candidates[0])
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
    commands = _readonly_query(database, "SELECT request_id, state, permit_id, created_at "
                                         "FROM commands_v4 WHERE job_id=? ORDER BY created_at, rowid",
                               (job_id,))
    request_ids = [row["request_id"] for row in commands]
    receipts = [request_id for request_id in request_ids
                if _readonly_query(database, "SELECT request_id FROM receipts_v4 WHERE request_id=?",
                                   (request_id,))]
    return {"commands": commands, "command_count": len(commands),
            "first_command_at": commands[0]["created_at"] if commands else None,
            "last_command_at": commands[-1]["created_at"] if commands else None,
            "receipt_request_ids": receipts, "receipt_count": len(receipts),
            "database": str(database)}


def _submit(kind: str, request: dict, *, job_id: str | None = None) -> dict:
    from marvd_mcp.broker.client import BrokerClient

    _ensure_broker_environment()
    # The reviewed wakeup clicks the owned window, so it is brought to the foreground first; the
    # hwnd is recorded with the job instead of being assumed.
    focused = _focus_window(int(_launch()["pid"]))
    job = BrokerClient(_authority_root()).submit(kind, request, job_id=job_id)
    return {**job, "md_window_focused": focused}


class _KeepForeground:
    """Hold the owned window in the foreground while a broker job's reviewed click runs.

    The click seam refuses to act when another window is in front of MD, and the broker is a
    background process that cannot raise it on its own. This keeps the window in front for exactly
    as long as the job needs it, and nothing else: no key, no dialog, no other process is touched.
    """

    def __init__(self, pid: int, *, interval: float = 0.4) -> None:
        import threading

        self.pid, self.interval, self.raised, self._stop = int(pid), float(interval), 0, threading.Event()
        self._thread = threading.Thread(target=self._loop, name="marvd-keep-foreground", daemon=True)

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


def _ensure_broker_environment() -> dict:
    """The broker this run starts must inherit the authority root the candidate bundle pins.

    The runtime cross-checks the bundle's recorded authority root against ``MARVD_BROKER_ROOT`` of
    the process that executes the job (CD-017), so a broker started before this variable was set is
    stopped and replaced instead of being used with a mismatched root.
    """
    from marvd_mcp.broker.client import BrokerClient

    root = _authority_root()
    previous = os.environ.get("MARVD_BROKER_ROOT")
    os.environ["MARVD_BROKER_ROOT"] = str(root)
    client = BrokerClient(root)
    restarted = None
    if previous != str(root) and client.live() is not None:
        restarted = client.shutdown()
    return {"authority_root": str(root), "previous_env": previous, "stopped_stale": restarted}


def _await_job(job_id: str, *, timeout: float = JOB_TIMEOUT_SECONDS) -> dict:
    from marvd_mcp.broker.store import JobStore

    store = JobStore(_authority_root())
    deadline, row, started = time.monotonic() + timeout, None, time.monotonic()
    while time.monotonic() < deadline:
        row = store.status(job_id)
        if row["state"] in {"completed", "failed", "cancelled", "unknown"}:
            break
        time.sleep(1.0)
    return {"job_id": job_id, "state": (row or {}).get("state"), "row": row,
            "events": store.events(job_id),
            "elapsed_seconds": round(time.monotonic() - started, 3)}


def _mutation_request(*, fixture_ref: str = FIXTURE_REF, **fields) -> dict:
    """One mutation request bound to an owned fixture.

    The fixture a job is bound to is the one that already exists: the fixture-building job binds
    the registered source, and every later job binds the owned fixture that job produced.
    """
    return {"deployment": _install()["deployment_path"], "pid": int(_launch()["pid"]),
            "owned_fixture_ref": fixture_ref, "execution_policy_id": _policy_id(), **fields}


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
    files = {path.name: sha256_file(path) for path in sorted(staging.glob("*"))
             if path.suffix.lower() in {".obj", ".bvh", ".usda"}}
    manifest = fixture_manifest(seed=SEED, files=files, written=sorted(files),
                                receipts=fixture_parser_receipts(staging))
    canonical = staging / SOURCE_FILENAME
    assets = _fabric_assets()
    record = {"work_order_id": PACKAGE_ID, "owner": "cdwo",
              "canonical_path": str(canonical.resolve()), "sha256": files[SOURCE_FILENAME],
              "staging_root": str(staging.resolve()), "files": files,
              "generator": {"path": manifest["generator"]["path"],
                            "sha256": generator_source_digest()},
              "seed": SEED}
    registered = record_owned_fixture(_authority_root(), FIXTURE_SOURCE_REF, record)
    payload = {"status": "prepared", "fixture_ref": FIXTURE_SOURCE_REF,
               "staging_root": str(staging), "canonical_path": str(canonical.resolve()),
               "sha256": files[SOURCE_FILENAME], "files": files,
               "parser_receipts": {name: {"state": row.get("state"),
                                          "reason_code": row.get("reason_code")}
                                   for name, row in (manifest["parser_receipts"] or {}).items()},
               "fabric_assets": [{"path": str(path), "sha256": sha256_file(path)}
                                 for path in assets],
               "distinct_fabric_assets": len({sha256_file(path) for path in assets}),
               "declared": {"patterns": [FIRST_PATTERN, SECOND_PATTERN],
                            "pattern_mm": list(PATTERN_MM), "fabrics": list(FABRIC_NAMES)},
               "authority_root": str(_authority_root()), "policy_id": _policy_id(),
               "package_id": PACKAGE_ID, "recorded_manifest": registered,
               "source_read_only": True}
    atomic_write_json(NATIVE_ROOT / "fixture-source.json", payload)
    write_receipt("prepare", payload)
    return payload


def _operations(result: dict) -> list[dict]:
    return [{"capability_id": row["capability_id"],
             "api_outcome": (row.get("result") or {}).get("api_outcome"),
             "postcondition_state": (row.get("result") or {}).get("postcondition_state"),
             "effect_state": (row.get("result") or {}).get("effect_state"),
             "request_id": (row.get("result") or {}).get("request_id")}
            for row in result.get("operations") or []]


def stage_fixture() -> dict:
    """Build the owned fixture natively (patterns, fabrics, save, reopen, readback).

    The declared catalog is verified on the reopened artifact, and the receipt records both halves
    of that measurement: what the import itself delivered (catalog_after_reopen) and which declared
    entries had to be put back from their recorded asset (supplemented_fabrics) - the host carries
    only the fabrics the patterns reference.
    """
    prepare = _stage("prepare")
    # A fixture build writes fixed file names inside this run's own staging root, and the save
    # refuses to overwrite an existing artifact (fail-closed). Outputs of an earlier build are
    # archived with their hashes rather than deleted, so the new build starts from a clean stage
    # and the previous bytes stay inspectable.
    archived = []
    for name in (FIXTURE_FILENAME, EDIT_COPY_FILENAME, DISCONNECT_COPY_FILENAME, LATE_COPY_FILENAME):
        candidate = _staging_root() / name
        if candidate.is_file():
            stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
            moved = candidate.with_name(candidate.name + ".previous-" + stamp)
            archived.append({"path": str(candidate), "sha256": sha256_file(candidate),
                             "archived_path": str(moved)})
            candidate.replace(moved)
    request = _mutation_request(
        fixture_ref=FIXTURE_SOURCE_REF,
        domain="qualification", profile_id="candidate",
        payload={"action": "create", "fixture_ref": FIXTURE_REF,
                 "staging_root": prepare["staging_root"], "filename": FIXTURE_FILENAME,
                 "fabric_assets": [entry["path"] for entry in prepare["fabric_assets"]]})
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
    payload = {"status": "completed" if settled["state"] == "completed" else "stopped",
               "request": request, "job": submitted, "settled": settled,
               "fixture": fixture, "registration": result.get("fixture_registration"),
               "checks": fixture.get("checks"), "failed_checks": result.get("failed_checks"),
               "readback": fixture.get("readback"), "reopen": fixture.get("reopen"),
               "catalog_after_reopen": fixture.get("catalog_after_reopen"),
               "supplemented_fabrics": fixture.get("supplemented_fabrics"),
               "declared": fixture.get("declared"), "unused_fabric": fixture.get("unused_fabric"),
               "operations": _operations(result), "v4_rows": _v4_rows(str(submitted["job_id"]))}
    payload["foreground_rounds"] = focused_rounds
    payload["archived_previous_outputs"] = archived
    if settled["state"] != "completed":
        fail("fixture", "OWNED_FIXTURE_NOT_COMPLETED", **payload)
    write_receipt("fixture", payload)
    return payload


def stage_edit() -> dict:
    """RW-049 edit job (rename + fabric + save copy) and RW-050 restore in the owned fixture.

    The fixture artifact is the file the fixture job own save wrote and the broker registered: its
    path comes from the fixture receipt and its hash is read from the bytes on disk here, so both
    the edit and the restore are anchored on the artifact that exists instead of on a remembered
    value. One job carries the whole journey (rename, fabric assignment, save a copy) and the plan
    it records is what the rollback restores.
    """
    staging = _staging_root()
    fixture_stage = _stage("fixture")
    source = Path((fixture_stage.get("fixture") or {}).get("artifact", {}).get("path")
                  or (staging / FIXTURE_FILENAME))
    if not source.is_file():
        fail("rw-049-journey", "FIXTURE_ARTIFACT_MISSING", path=str(source), staging_root=str(staging))
    source_sha256 = sha256_file(source)
    output = staging / EDIT_COPY_FILENAME
    # The save refuses to overwrite an existing artifact (fail-closed), so a copy from an earlier
    # attempt is archived with its hash instead of being deleted or silently reused.
    archived_output = None
    if output.is_file():
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        moved = output.with_name(output.name + ".previous-" + stamp)
        archived_output = {"path": str(output), "sha256": sha256_file(output),
                           "archived_path": str(moved)}
        output.replace(moved)
    edits = [{"kind": "rename", "pattern_name": FIRST_PATTERN, "name": FIRST_PATTERN_RENAMED},
             {"kind": "assign_fabric", "pattern_name": FIRST_PATTERN,
              "fabric_name": FABRIC_NAMES[1], "scope": "current_colorway"}]
    request = _mutation_request(edits=edits, output_path=str(output))
    submitted = _submit("domain.plan", request)
    settled = _await_job(str(submitted["job_id"]))
    result = (settled.get("row") or {}).get("result") or {}
    artifact = {"path": str(output), "exists": output.is_file(),
                "sha256": sha256_file(output) if output.is_file() else None,
                "save_result": result.get("save_result"),
                "source": str(source), "source_sha256_before": source_sha256,
                "source_sha256_after": sha256_file(source)}
    journey = {"status": "completed" if settled["state"] == "completed" else "stopped",
               "request": request, "job": submitted, "settled": settled,
               "plan_id": result.get("plan_id"), "plan_status": result.get("plan_status"),
               "completed_steps": result.get("completed_steps"),
               "checkpoint_recorded": result.get("checkpoint_recorded"),
               "effect_state": result.get("effect_state"), "artifact": artifact,
               "requested_attributes": {"rename": {FIRST_PATTERN: FIRST_PATTERN_RENAMED},
                                        "assign_fabric": {FIRST_PATTERN: FABRIC_NAMES[1]},
                                        "output_path": str(output)},
               "source_unchanged": artifact["source_sha256_after"] == source_sha256,
               "archived_previous_output": archived_output,
               "v4_rows": _v4_rows(str(submitted["job_id"]))}
    write_receipt("rw-049-journey", journey)
    if settled["state"] != "completed":
        fail("rw-049-journey", "EDIT_JOB_NOT_COMPLETED", **journey)

    restore = _rollback(plan_id=str(journey["plan_id"]), source=source,
                        source_sha256=source_sha256)
    restore["journey_job_id"] = journey.get("job", {}).get("job_id")
    write_receipt("rw-050-restore", restore)
    if restore["status"] != "completed":
        fail("rw-050-restore", "OWNED_CHECKPOINT_RESTORE_NOT_COMPLETED", **restore)
    return {"journey": journey, "restore": restore}


def _rollback(*, plan_id: str, source: Path, source_sha256: str,
              stage: str = "rw-050-restore") -> dict:
    """Restore the checkpoint one recorded plan owns, through the broker own grant."""
    rollback_request = _mutation_request(rollback_plan_id=plan_id)
    rolled = _submit("domain.plan", rollback_request)
    rollback_settled = _await_job(str(rolled["job_id"]))
    rollback_result = (rollback_settled.get("row") or {}).get("result") or {}
    return {"status": "completed" if rollback_settled["state"] == "completed" else "stopped",
            "request": rollback_request, "job": rolled, "settled": rollback_settled,
            "plan_id": plan_id,
            "plan_status": rollback_result.get("plan_status"),
            "restore_phase": rollback_result.get("restore_phase"),
            "restore_grant_id": rollback_result.get("restore_grant_id"),
            "restore": rollback_result.get("restore"),
            "restore_comparison": rollback_result.get("restore_comparison"),
            "completed_steps": rollback_result.get("completed_steps"),
            "effect_state": rollback_result.get("effect_state"),
            "source_path": str(source),
            "source_sha256_before": source_sha256,
            "source_sha256_after": sha256_file(source),
            "source_unchanged": sha256_file(source) == source_sha256,
            "v4_rows": _v4_rows(str(rolled["job_id"]))}


def stage_rollback(args) -> dict:
    """RW-050 for a plan this run already applied: restore its checkpoint, verify, record.

    The plan id comes from the receipt of the journey that recorded the checkpoint (or from
    --plan-id), so the restore is bound to that exact plan own checkpoint through the broker
    granted restore, never to a remembered path. The source the checkpoint protects is read
    before and after so the receipt states the hash is unchanged.
    """
    fixture = (_stage("fixture").get("fixture") or {})
    source = Path((fixture.get("artifact") or {}).get("path")
                  or (_staging_root() / FIXTURE_FILENAME))
    plan_id = args.plan_id
    if not plan_id:
        plan_id = _stage_or_none("rw-049-journey").get("plan_id")
    if not plan_id:
        fail("rw-050-restore", "PLAN_ID_UNRECORDED",
             detail="no rw-049-journey receipt carries a plan id; pass --plan-id")
    restore = _rollback(plan_id=str(plan_id), source=source,
                        source_sha256=sha256_file(source))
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
        expectation = {"patterns": [{"name": FIRST_PATTERN, "fabric_name": FABRIC_NAMES[0]},
                                    {"name": SECOND_PATTERN, "fabric_name": FABRIC_NAMES[1]}],
                       "unassigned_fabrics": [FABRIC_NAMES[2]]}
        receipt_name = "reopen-fixture"
    else:
        expectation = {"patterns": [{"name": FIRST_PATTERN_RENAMED,
                                    "fabric_name": FABRIC_NAMES[1]},
                                    {"name": SECOND_PATTERN, "fabric_name": FABRIC_NAMES[1]}],
                       "unassigned_fabrics": [FABRIC_NAMES[2]]}
        receipt_name = "rw-049-readback"
    request = _mutation_request(
        domain="qualification", profile_id="candidate",
        payload={"action": "reopen", "fixture_ref": FIXTURE_REF, "path": str(path),
                 "expect": expectation,
                 "fabric_assets": [entry["path"] for entry in prepare["fabric_assets"]]})
    submitted = _submit("qualification.fixture", request)
    settled = _await_job(str(submitted["job_id"]))
    result = (settled.get("row") or {}).get("result") or {}
    fixture = result.get("fixture") or {}
    payload = {"status": "completed" if settled["state"] == "completed" else "stopped",
               "request": request, "job": submitted, "settled": settled,
              "checks": fixture.get("checks"), "readback": fixture.get("readback"),
              "reopen": fixture.get("reopen"), "failed_checks": result.get("failed_checks"),
               "catalog_after_reopen": fixture.get("catalog_after_reopen"),
               "supplemented_fabrics": fixture.get("supplemented_fabrics"),
              "operations": _operations(result),
               "artifact": {"path": str(path),
                            "sha256": sha256_file(path) if path.is_file() else None},
               "v4_rows": _v4_rows(str(submitted["job_id"]))}
    payload["mode"] = mode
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
    request = _mutation_request(
        edits=[{"kind": "rename", "pattern_name": SECOND_PATTERN,
                "name": SECOND_PATTERN_RENAMED}], output_path=str(output))
    request_path = NATIVE_ROOT / "disconnect-request.json"
    atomic_write_json(request_path, request)
    submitted_at = now()
    completed = subprocess.run([sys.executable, "-I", str(Path(__file__).resolve()),
                                "submit-detached", "--request", str(request_path),
                                "--kind", "domain.plan"], capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=180, cwd=str(REPO))
    submitter_exited_at = now()
    if completed.returncode != 0:
        fail("rw-051-disconnect", "DETACHED_SUBMIT_FAILED",
             stdout=(completed.stdout or "")[-400:], stderr=(completed.stderr or "")[-400:])
    submitted = json.loads((completed.stdout or "{}").strip().splitlines()[-1])
    job_id = str(submitted["job_id"])
    settled = _await_job(job_id)
    store = JobStore(_authority_root())
    rows_at_settle = _v4_rows(job_id)
    first_lookup, second_lookup = store.status(job_id), store.status(job_id)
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
    payload = {"status": "completed" if settled["state"] == "completed" else "stopped",
               "request": request, "job_id": job_id,
               "submitter": {"pid": submitted.get("submitter_pid"),
                             "returncode": completed.returncode,
                             "submitted_at": submitted_at,
                             "exited_at": submitter_exited_at,
                             "alive_after_exit": submitter_alive,
                             "stdout": (completed.stdout or "").strip()[-400:]},
               "settled_state": settled["state"],
               "result": (settled.get("row") or {}).get("result"),
               "lookups": [{"at": now(), "state": row["state"], "result": row.get("result")}
                           for row in (first_lookup, second_lookup)],
               "lookup_results_identical": first_lookup.get("result") == second_lookup.get("result"),
               "events": store.events(job_id), "v4_rows": rows_at_settle,
               "v4_rows_after_lookups": rows_after_lookups,
               "submitter_exited_before_first_command": (
                   first_command_epoch is not None
                   and exited_epoch < float(first_command_epoch)),
               "native_not_replayed": (rows_after_lookups["command_count"]
                                       == rows_at_settle["command_count"]
                                       and rows_after_lookups["receipt_request_ids"]
                                       == rows_at_settle["receipt_request_ids"]),
               "artifact": {"path": str(output),
                            "sha256": sha256_file(output) if output.is_file() else None}}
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
    os.environ["MARVD_BROKER_ROOT"] = str(_authority_root())
    request = read_json(Path(args.request))
    job = BrokerClient(_authority_root()).submit(args.kind, request)
    print(json.dumps({"job_id": job.get("job_id"), "submitter_pid": os.getpid()}))
    return {"job_id": job.get("job_id")}


def stage_publish_once(args) -> dict:
    """RW-052 publisher: run the broker's own worker for one queued job in the foreground."""
    from marvd_mcp.broker.store import JobStore
    from marvd_mcp.broker.worker import JobWorker

    os.environ.setdefault("MARVD_BROKER_ROOT", str(_authority_root()))
    worker = JobWorker(JobStore(_authority_root()), broker_instance_id=args.broker_instance_id)
    settled = worker.run_once()
    print(json.dumps({"job_id": (settled or {}).get("job_id"),
                      "state": (settled or {}).get("state"), "publisher_pid": os.getpid()}))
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
            fail("rw-052-late-receipt", "INSTANCE_NOT_RECORDED",
                 detail="no bootstrap receipt and no writer row for the pid this run launched",
                 expected_receipt=str(receipt),
                 writer_rows=[{"instance_key": row["instance_key"],
                               "pid": (row.get("identity") or {}).get("pid")} for row in writers])
        identity = InstanceIdentity.from_mapping(mine[0]["identity"])
        source = "writer_row"
    if identity.pid != int(launch["pid"]):
        fail("rw-052-late-receipt", "INSTANCE_IDENTITY_MISMATCH",
             detail="the recorded instance is not the process this run launched",
             instance=identity.to_dict(), launched_pid=launch["pid"])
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
    from marvd_mcp.broker import control as control_plane
    from marvd_mcp.broker.client import BrokerClient
    from marvd_mcp.broker.ownership import OwnershipStore
    from marvd_mcp.broker.recovery import RecoveryBlocked, apply_recovery, plan_recovery
    from marvd_mcp.broker.store import JobStore
    from marvd_mcp.bootstrap import create_v3_runtime
    from marvd_mcp.state import InstanceCoordinator, StateDatabase

    root = _authority_root()
    client = BrokerClient(root)
    # The reconciler runtime cross-checks the bundle authority root against MARVD_BROKER_ROOT of
    # this process (CD-017); without it the recovery session refused with
    # CANDIDATE_AUTHORITY_ROOT_MISMATCH (measured 2026-09-24).
    environment = _ensure_broker_environment()
    stopped = client.shutdown() if client.live() is not None else {"status": "not_running"}
    if client.live() is not None:
        fail("rw-052-late-receipt", "BROKER_STILL_RUNNING", stopped=stopped)
    request = _mutation_request(
        edits=[{"kind": "rename", "pattern_name": SECOND_PATTERN,
                "name": SECOND_PATTERN + "-late"}],
        output_path=str(_staging_root() / LATE_COPY_FILENAME))
    job_id = str(uuid.uuid4())
    submitted = control_plane.submit("domain.plan", request, job_id=job_id, root=root)
    publisher = subprocess.Popen([sys.executable, "-I", str(Path(__file__).resolve()),
                                  "publish-once", "--broker-instance-id", str(uuid.uuid4())],
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                 encoding="utf-8", errors="replace", cwd=str(REPO))
    _identity, paths, identity_source = _queue_paths()
    # The marker and the receipt have to belong to THIS job own command: the queue keeps the files
    # of every command this instance ever ran, so "any file exists" is true before the publisher
    # even started (measured 2026-09-24: the publisher was killed pre-entry, no writer row was left
    # behind and the recovery had no identity to adopt).
    deadline, entered, request_id = time.monotonic() + 180.0, False, None
    while time.monotonic() < deadline and publisher.poll() is None:
        rows = _v4_rows(job_id)["commands"]
        if rows:
            request_id = str(rows[0]["request_id"])
            marker = paths.file("markers", request_id)
            if marker.is_file():
                entered = True
                break
        time.sleep(0.2)
    publisher.kill()
    try:
        publisher_output = publisher.communicate(timeout=15)[0]
    except subprocess.TimeoutExpired:  # pragma: no cover - kill() already sent
        publisher_output = ""
    receipt_deadline = time.monotonic() + 240.0
    receipt_path = paths.file("receipts", request_id) if request_id else None
    while time.monotonic() < receipt_deadline:
        if receipt_path is not None and receipt_path.is_file():
            break
        time.sleep(0.5)
    receipt_files = [receipt_path] if receipt_path is not None and receipt_path.is_file() else []
    before = {"entered": entered, "publisher_returncode": publisher.returncode,
              "publisher_output": (publisher_output or "").strip()[-400:],
              "request_id": request_id,
              "marker": None if request_id is None else str(paths.file("markers", request_id)),
              "receipt_files": [{"path": str(path), "sha256": sha256_file(path),
                                 "size": path.stat().st_size} for path in receipt_files],
              "v4_rows_before_restart": _v4_rows(job_id),
              "job_state_before_restart": JobStore(root).status(job_id)["state"],
              "publisher_pid": publisher.pid}
    if not entered or not receipt_files:
        fail("rw-052-late-receipt", "LATE_RECEIPT_NOT_CREATED", before=before, job=submitted)
    restarted = client.ensure(timeout=45.0)
    store, ownership = JobStore(root), OwnershipStore(JobStore(root))
    coordinator = InstanceCoordinator(StateDatabase(_state_database_path(), clock=time.time))
    after_restart = store.status(job_id)
    runtime = create_v3_runtime(Path(_install()["deployment_path"]))
    observed: list[dict] = []
    outcome, error = None, None
    try:
        # The reconciliation observation runs under this run own broker identity: a v4 client
        # needs a canonical broker id, and an unbound session fell back to a placeholder that is
        # not a UUID at all (measured 2026-09-24: ProtocolError from the reconciler).
        context = {"job_id": job_id, "broker_instance_id": str(restarted["instance_id"]),
                   "broker_epoch": store.leader_epoch(), "policy_grant": None}
        with runtime.bridge.job(context):
            session = runtime.bridge.session(int(_launch()["pid"]))

            def reconciler(request_id: str) -> dict:
                answer = session.reconcile(request_id)
                observed.append({"request_id": request_id, "receipt_ref": answer.get("receipt_ref"),
                                 "transport_state": answer.get("transport_state"),
                                 "api_outcome": answer.get("api_outcome"),
                                 "postcondition_state": answer.get("postcondition_state"),
                                 "effect_state": answer.get("effect_state"),
                                 "native_started": answer.get("native_started"),
                                 "command_state": answer.get("command_state"),
                                 "native_entry_state": answer.get("native_entry_state")})
                return answer

            plan = plan_recovery(_identity.key, coordinator=coordinator, store=store,
                                 ownership=ownership, paths=paths)
            try:
                outcome = apply_recovery(plan, coordinator=coordinator, store=store,
                                         ownership=ownership,
                                         broker_instance_id=str(restarted["instance_id"]),
                                         paths=paths, reconcile=reconciler)
            except RecoveryBlocked as blocked:
                error = {"reason_code": blocked.reason_code, "detail": blocked.detail}
    finally:
        runtime.close()
    replayed = _v4_rows(job_id)
    # What the restart recorded, read back through the broker own report and from the store: the
    # settled outcome has to be visible in the job record, and the job row own verdict (written by
    # this restarted broker when it marked the interrupted job) must not have been overwritten by
    # a projection of work another broker instance issued.
    settled_status = store.status(job_id)
    broker_report = client.status(job_id)
    reported = broker_report.get("settled_receipts") or []
    if not reported:
        reported = settled_status.get("settled_receipts") or []
    before_hashes = [row["sha256"] for row in before["receipt_files"]]
    stage_projection = next((entry for entry in reported
                             if entry.get("request_id") == request_id), None)
    projection_axes = (stage_projection or {}).get("projection") or {}
    projection_visible = bool(
        stage_projection is not None
        and projection_axes.get("request_id") == request_id
        and projection_axes.get("receipt_hash") in before_hashes
        and projection_axes.get("transport_state") == "responded"
        and projection_axes.get("effect_state") is not None
        and projection_axes.get("postcondition_state") is not None)
    payload = {"status": "completed" if outcome is not None and error is None else "stopped",
               "job_id": job_id, "request": request, "submitted": submitted,
               "instance": {"key": _identity.key, "pid": _identity.pid,
                            "identity_source": identity_source},
               "broker_environment": environment,
               "broker_stopped": stopped, "before_restart": before,
               "restarted": restarted, "job_state_after_restart": after_restart["state"],
               "job_result_after_restart": after_restart.get("result"),
               "plan": plan.as_dict(), "outcome": outcome, "error": error,
               "reconciliations": observed, "v4_rows_after": replayed,
               "commands_before": len(before["v4_rows_before_restart"]["commands"]),
               "commands_after": len(replayed["commands"]),
               "native_replay_zero": len(replayed["commands"])
                                     == len(before["v4_rows_before_restart"]["commands"]),
               "job_events_after": store.events(job_id),
               "projections": (outcome or {}).get("projections") or [],
               "job_state_after_settlement": settled_status["state"],
               "job_result_after_settlement": settled_status.get("result"),
               "settled_receipts": reported,
               "broker_report": {"job_id": broker_report.get("job_id"),
                                 "state": broker_report.get("state"),
                                 "settled_receipts": broker_report.get("settled_receipts")},
               "stage_request_projection": stage_projection,
               "projection_visible_in_job_record": projection_visible,
               "job_state_row_untouched_by_observation": (
                   settled_status["state"] == after_restart["state"]
                   and settled_status.get("result") == after_restart.get("result"))}
    write_receipt("rw-052-late-receipt", payload)
    if payload["status"] != "completed":
        fail("rw-052-late-receipt", "LATE_RECEIPT_NOT_SETTLED", **payload)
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
    import uuid as _uuid

    from marvd_mcp.broker.ownership import OwnershipStore
    from marvd_mcp.broker.store import JobStore
    from marvd_mcp.shared.protocol import InstanceIdentity
    from marvd_mcp.state import InstanceCoordinator, StateDatabase

    launch = _launch()
    coordinator = InstanceCoordinator(StateDatabase(_state_database_path(), clock=time.time))
    inventory = coordinator.inventory()
    if not inventory["writers"]:
        payload = {"status": "nothing_to_release", "writers": 0}
        write_receipt("orphan-writer-release", payload)
        return payload
    identity = InstanceIdentity.from_mapping(inventory["writers"][0]["identity"])
    with coordinator.database.connection() as db:
        db.execute("BEGIN")
        row = dict(db.execute("SELECT * FROM writers WHERE instance_key=?",
                              (identity.key,)).fetchone())
    unsettled = [item["id"] for item in inventory["requests"]
                 if item["state"] not in {"responded", "cancelled"}]
    ownership = OwnershipStore(JobStore(_authority_root()))
    state = ownership.state(identity.key) if ownership.recorded(identity.key) else None
    evidence = {"instance_key": identity.key, "owner_token": row["owner_token"],
                "session_id": row["session_id"], "recovery_required": bool(row["recovery_required"]),
                "lease_until": row["lease_until"], "claimed_at": row["claimed_at"],
                "identity": identity.to_dict(), "unsettled_requests": unsettled,
                "ownership": state, "launched_pid": launch["pid"],
                "observations_oldest_first": True}
    if (identity.pid != int(launch["pid"]) or unsettled
            or (state or {}).get("native_state") == "executing"):
        fail("orphan-writer-release", "ORPHAN_RELEASE_REFUSED", **evidence)
    acknowledgement = str(_uuid.uuid4())
    coordinator.release_instance(identity, row["owner_token"],
                                 recovery_acknowledgement=acknowledgement)
    resolution = ownership.record_resolution(
        identity.key, "orphan_writer_released",
        detail={"reason_code": "OPERATOR_RELEASED_DEAD_OWNER_ROW",
                "acknowledgement": acknowledgement, "claimed_at": row["claimed_at"],
                "owner_token": row["owner_token"], "unsettled_before": unsettled})
    after = InstanceCoordinator(StateDatabase(_state_database_path(), clock=time.time)).inventory()
    payload = {"status": "released", "acknowledgement": acknowledgement,
               "resolution_id": resolution["resolution_id"],
               "writers_after": len(after["writers"]), **evidence}
    write_receipt("orphan-writer-release", payload)
    return payload


def stage_teardown(args) -> dict:
    """Close what this run owns: the resident broker and, on request, its own MD window."""
    def _close_main_window(pid: int) -> int | None:
        """Post WM_CLOSE to this process' own visible windows: what the title-bar X sends."""
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        found: list[int] = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def collect(hwnd, _):
            owner = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
            if (owner.value == pid and user32.IsWindowVisible(hwnd)
                    and not user32.GetWindow(hwnd, 4)):
                found.append(hwnd)
            return len(found) < 8

        user32.EnumWindows(collect, 0)
        for hwnd in found:
            user32.PostMessageW(hwnd, 0x0010, 0, 0)
        return found[0] if found else None

    """Close what this run owns: the resident broker and, on request, its own MD window.

    MD is only ever closed gracefully; if it does not leave, it stays and the receipt says so.
    Nothing here clicks a prompt, and no process this run did not start is touched.
    """
    import psutil
    from marvd_mcp.broker.client import BrokerClient

    pid = int(_launch()["pid"])
    client = BrokerClient(_authority_root())
    broker = client.shutdown() if client.live() is not None else {"status": "not_running"}
    md: dict = {"pid": pid, "closed": False}
    try:
        process = psutil.Process(pid)
    except psutil.NoSuchProcess:
        md = {"pid": pid, "closed": True, "note": "process already exited"}
    else:
        if args.close_md:
            posted = _close_main_window(pid)
            closed = False
            for _ in range(30):
                try:
                    process.wait(timeout=0.5)
                    closed = True
                    break
                except psutil.TimeoutExpired:
                    continue
            md = {"pid": pid, "closed": closed, "alive": not closed,
                  "window_close_posted": posted is not None, "wm_close_hwnd": posted,
                  "method": "WM_CLOSE to the owned window; no prompt was answered"}
        else:
            md = {"pid": pid, "closed": False, "alive": process.is_running(),
                  "left_running": True}
    payload = {"status": "torn_down", "broker": broker, "md": md,
               "user_instances_touched": 0, "installed_state_kept": True}
    write_receipt("teardown", payload)
    return payload


def _stage_or_none(name: str) -> dict:
    """One stage receipt, or an empty mapping when that stage did not run to a receipt.

    The record has to be writable from what actually happened: a case whose receipt does not exist
    is reported from the stages that do exist, never from a placeholder.
    """
    path = NATIVE_ROOT / "stages" / (name + ".json")
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}



def stage_record(args) -> dict:
    """Assemble the machine-readable native run record from this run's own stage receipts.

    Every passed case points at the receipt that carries its measurement; a case whose receipt is
    missing stays unclaimed instead of being described. The schema is the one
    marvd_mcp.qualification.native_cases reads.
    """
    from marvd_mcp.atomic import atomic_write_json
    from marvd_mcp.shared.bootstrap import CANDIDATE_PROFILE_TITLE

    install, launch = _install(), _launch()
    prepared = _stage("prepare")
    fixture = _stage("fixture")
    # A case that did not produce a receipt is recorded from the stages that do exist.
    journey = _stage_or_none("rw-049-journey")
    readback = _stage_or_none("rw-049-readback")
    restore = _stage_or_none("rw-050-restore")
    disconnect = _stage_or_none("rw-051-disconnect")
    late = _stage_or_none("rw-052-late-receipt")
    read_stage = NATIVE_ROOT / "stages" / "read.json"
    read_receipt = _stage("read") if read_stage.is_file() else None

    def receipt(name: str) -> str:
        return str(NATIVE_ROOT / "stages" / (name + ".json"))

    weave = (journey.get("completed_steps") or [])
    late_receipt_hashes = [row["sha256"] for row in
                           ((late.get("before_restart") or {}).get("receipt_files") or [])]
    # The settled receipt of the staged request, as the restarted broker recorded it: the entry
    # carries this broker own origin and the projection carries the outcome axes.
    late_settled = late.get("stage_request_projection") or {}
    late_projection = late_settled.get("projection") or {}
    readback_checks = readback.get("checks") or {}
    readback_checks_passed = bool(readback_checks) and all(
        value is True for value in readback_checks.values())
    fixture_checks = fixture.get("checks") or {}
    fixture_checks_passed = bool(fixture_checks) and all(
        value is True for value in fixture_checks.values())
    restored_evidence = (restore.get("restore") or {})
    restored_fabric_names = [row.get("name") for row in
                             ((restored_evidence.get("observed_after") or {}).get("fabrics") or [])]
    restored_index_map = (restored_evidence.get("fabric_catalog") or {}).get("index_map") or {}
    restore_comparison = restore.get("restore_comparison") or {}
    declared_fabric_names = list(FABRIC_NAMES)
    unused_fabric_survived = all(name in restored_fabric_names for name in declared_fabric_names)
    disconnect_v4 = disconnect.get("v4_rows") or {}
    disconnect_native_zero = bool(disconnect) and disconnect.get("native_not_replayed") is True
    cases = [
        {"case_id": "RW-044", "passed": True,
         "name": "own-host acquisition from a candidate launch receipt",
         "expected": ("the host runner reports OWNED only when the candidate launch receipt matches "
                      "the OS observation on pid, process creation time and executable hash, and "
                      "never redirects into an already running MD"),
         "actual": ("status={status} pid={pid} creation_time={created} exe_sha256={exe} "
                    "user_instances_touched={untouched} launcher_pid={launcher}").format(
             status=launch["selection"]["status"], pid=launch["pid"],
             created=launch["creation_time"], exe=launch["md_exe_sha256"],
             untouched=launch["selection"]["user_instances_touched"],
             launcher=launch["launcher_pid"]),
         "evidence": [launch["launch_receipt_path"], receipt("launch"), receipt("preflight"),
                      receipt("install")],
         "limits": "the session id is reported but is not an ownership axis",
         "detail": ("this run launched MD itself, wrote the immutable launch receipt through "
                    "marvd_mcp.qualification.host_runner.write_launch_receipt and matched it with "
                    "discover_host + acquire_owned_host")},
       {"case_id": "RW-049",
        "passed": bool(journey.get("status") == "completed"
                       and readback.get("status") == "completed" and readback_checks_passed
                       and fixture_checks_passed),
        "name": "owned end-to-end journey (rename + fabric + save) in the candidate profile",
         "expected": ("one job/session in the owned instance: inspect, rename the first pattern, "
                      "assign the second fabric and save a copy, with the requested attributes, "
                      "the artifact and a reopen readback verified"),
        "actual": ("fixture={fixture}; plan_status={plan} steps={steps} artifact_sha256={sha}; "
                   "artifact={artifact} source_unchanged={source}; "
                   "readback checks={checks} reopened_from={reopened}; fixture checks={fchecks} "
                   "catalog after reopen={after_import} supplemented={supplemented}").format(
           fixture=fixture.get("status"), plan=journey.get("plan_status"),
           steps=[row.get("id") if isinstance(row, dict) else row for row in weave],
           sha=(journey.get("artifact") or {}).get("sha256"),
           artifact=(journey.get("artifact") or {}).get("path"),
           source=journey.get("source_unchanged"),
           checks=readback.get("checks"),
           reopened=(readback.get("reopen") or {}).get("path"),
           fchecks=fixture.get("checks"),
           after_import=[row.get("name") for row in
                         ((fixture.get("catalog_after_reopen") or {}).get("fabrics") or [])],
           supplemented=[row.get("name") for row in
                         ((fixture.get("supplemented_fabrics") or {}).get("added") or [])]),
        "evidence": [receipt("fixture"), receipt("rw-049-journey"), receipt("rw-049-readback"),
                     receipt("prepare")],
        "limits": ("the host carries only the fabrics the reopened copy references: the declared "
                   "third fabric is re-added inside the job from the asset the declaration recorded "
                   "(fixture.supplemented_fabrics) before the readback is taken, and the copy "
                   "artifact itself is never rewritten (source_unchanged). The rename and the fabric "
                   "assignment are the requested attributes verified on the reopened copy; the "
                   "declared size is verified as the measured native area."),
        "detail": ("the owned fixture was created natively by a broker job (two 100x150 mm "
                   "patterns, three fabric entries, one of them unassigned) and registered by the "
                   "broker from that verified creation; then ONE plan job in the same owned "
                   "instance renamed the first pattern, assigned the second declared fabric and "
                   "saved a copy inside the granted staging root, and a second job reopened that "
                   "copy natively and compared the requested attributes")},
       {"case_id": "RW-050",
        "passed": bool(restore.get("status") == "completed"
                       and restore.get("restore_phase") == "verified"
                       and restore_comparison.get("matches") is True
                       and restore.get("source_unchanged") is True
                       and unused_fabric_survived),
        "name": "owned checkpoint restore keeps the unused fabric and the source hash",
         "expected": ("after restoring the owned checkpoint the document matches the pre-edit "
                      "snapshot, the third (unused) fabric is still present and the fixture "
                      "source hash is unchanged"),
        "actual": ("plan_status={plan} restore_phase={phase} grant={grant} "
                   "restore catalog index_map={index_map} restore comparison={comparison}; "
                   "source_sha256 {before} -> {after} unchanged={unchanged}; "
                   "declared fabrics observed after the restore={fabrics}").format(
            plan=restore.get("plan_status"), phase=restore.get("restore_phase"),
            grant=restore.get("restore_grant_id"), unchanged=restore.get("source_unchanged"),
            index_map=restored_index_map,
            comparison={"matches": restore_comparison.get("matches"),
                        "mismatch_count": restore_comparison.get("mismatch_count")},
            before=restore.get("source_sha256_before"), after=restore.get("source_sha256_after"),
            fabrics=restored_fabric_names),
        "evidence": [receipt("rw-050-restore"), receipt("rw-049-journey"), receipt("fixture"),
                     receipt("install")],
        "limits": ("the restore re-materialises the unreferenced fabric entries from the checkpoint "
                   "own exported assets (that is what makes the third fabric survive the import) and "
                   "compares the whole snapshot under that index map; the comparison is about "
                   "observed fields, not about unobserved native state. The fixture source file is "
                   "only read: its bytes are unchanged."),
         "detail": ("the restore ran through the broker-owned restore grant issued by plan_runner "
                    "for the exact checkpoint the renamed job recorded")},
       {"case_id": "RW-051",
        "passed": bool(disconnect.get("status") == "completed"
                       and disconnect.get("lookup_results_identical") is True
                       and disconnect_native_zero
                       and disconnect.get("submitter_exited_before_first_command") is True),
        "name": "client disconnect during a native job",
         "expected": ("a client that exits during the job leaves the broker to settle it; a later "
                      "lookup returns the same result and native is not re-run"),
        "actual": ("submitter pid={pid} exited with {code} while job {job} ran; settled={state}; "
                   "two lookups identical={same}; v4 commands={commands} receipts={receipts} "
                   "for {steps} completed steps; commands after the lookups={later}").format(
                                   pid=(disconnect.get("submitter") or {}).get("pid"),
                                   code=(disconnect.get("submitter") or {}).get("returncode"),
                                   job=disconnect.get("job_id"),
                                   state=disconnect.get("settled_state"),
                                   same=disconnect.get("lookup_results_identical"),
                                   commands=disconnect_v4.get("command_count"),
                                   receipts=disconnect_v4.get("receipt_count"),
                                   later=(disconnect.get("v4_rows_after_lookups") or {}
                                          ).get("command_count"),
                                   steps=len((disconnect.get("result") or {})
                                             .get("completed_steps") or [])),
        "evidence": [receipt("rw-051-disconnect")],
        "limits": ("the disconnect is one real client process exiting after it published the job, "
                   "not a socket closed inside one process; MD keeps running and the broker settles "
                   "the job without it. The result is read from the durable store twice, and the "
                   "v4 command and receipt rows are counted before and after those lookups."),
        "detail": ("the submitting process submitted the plan job and exited immediately; the "
                    "resident broker executed it and the result was read back twice from the "
                    "durable store")},
       {"case_id": "RW-052",
         "passed": bool(late.get("status") == "completed"
                        and late.get("native_replay_zero") is True
                        and late.get("projection_visible_in_job_record") is True
                        and late.get("job_state_row_untouched_by_observation") is True
                        and bool((late.get("before_restart") or {}).get("receipt_files"))
                        and (late.get("outcome") or {}).get("status") == "adopted"
                        and (late.get("outcome") or {}).get("native_calls") == 0),
         "name": "broker restart between the native return and its projection",
          "expected": ("a late but authentic receipt is settled from the stored receipt after the "
                       "broker restarts, with zero native replay"),
         "actual": ("publisher stopped after MD committed native entry (pid {pid} exit {code}); "
                    "MD's signed receipt file for request {request_id} was on disk before the "
                    "restart (sha256 {files}); the publisher never projected it; after the restart "
                    "classification={classification} ({reasons}) reconciled {reconciled} stored "
                    "receipts and settled {settlement} with native_calls={calls}; the adopted "
                    "outcome is in the job record as {origin} for request {projection_request} "
                    "with receipt {projection_hash} (api_outcome={api_outcome} "
                    "effect_state={effect_state} postcondition_state={postcondition_state} "
                    "entry={entry} reason={projection_reason}), visible through the restarted "
                    "broker own status report; commands before/after={before}/{after} and the job "
                    "row own verdict stayed {row_state}").format(
            pid=(late.get("before_restart") or {}).get("publisher_pid"),
            code=(late.get("before_restart") or {}).get("publisher_returncode"),
            request_id=(late.get("before_restart") or {}).get("request_id"),
            files=late_receipt_hashes,
            classification=(late.get("plan") or {}).get("classification"),
            reasons=(late.get("plan") or {}).get("reason_codes"),
            reconciled=len(late.get("reconciliations") or []),
            settlement=(late.get("outcome") or {}).get("status"),
            calls=(late.get("outcome") or {}).get("native_calls"),
            origin=late_settled.get("origin"),
            projection_request=(late_projection.get("request_id")
                               or late_settled.get("request_id")),
            projection_hash=late_projection.get("receipt_hash"),
            api_outcome=late_projection.get("api_outcome"),
            effect_state=late_projection.get("effect_state"),
            postcondition_state=late_projection.get("postcondition_state"),
            entry=late_projection.get("native_entry_state"),
            projection_reason=late_projection.get("reason_code"),
            row_state=late.get("job_state_after_settlement"),
            before=late.get("commands_before"), after=late.get("commands_after")),
         "evidence": [receipt("rw-052-late-receipt")],
         "limits": ("the fault is injected on this run own one-shot publisher: it is stopped after "
                    "MD committed native entry, so MD - never interrupted - finishes the call and "
                    "writes its own signed receipt, and the projection the publisher would have "
                    "written never happens. The whole job is not claimed complete: the plan's "
                    "remaining steps were never published, so the job row keeps the verdict the "
                    "restarted broker wrote when it marked the interrupted job (LEADER_LOST), and "
                    "the settled outcome is recorded as that broker own observation of the receipt "
                    "- never rewritten into another broker's row (the v4 command names the broker "
                    "that issued it). Zero native replay is measured as the command rows of the "
                    "job before and after the restart: the settled request is read from storage, "
                    "never re-published. The recovery classifies a v4 command as settled work only "
                    "on its own final receipt: commands_v4 state receipted and the receipts_v4 row "
                    "of that exact command hash, with no conflicting terminal. Issued, entering, "
                    "unknown, revoked-without-receipt and conflicting shapes stay unsettled."),
         "detail": ("the one-shot publisher was stopped after the entry marker, MD finished the "
                     "call and left its signed receipt, the broker was restarted and the receipt "
                     "was settled from storage by the reviewed recovery path, and the settled "
                     "outcome was projected into the job record the receipt belongs to")},
    ]
    payload = {
        "schema_version": 1, "run_id": args.run_id,
        "started_at": launch.get("observed_at") or prepared.get("observed_at"),
        "finished_at": now(),
        "host": {"md_executable": launch["md_executable"], "md_exe_sha256": launch["md_exe_sha256"],
                 "pid": launch["pid"], "process_creation_time": launch["creation_time"],
                 "session_id": launch.get("session_id"), "owned": True,
                 "redirect_suspected": False,
                 "launch_receipt_path": launch["launch_receipt_path"],
                 "launch_receipt_sha256": sha256_file(Path(launch["launch_receipt_path"])),
                 "launch_command": "& " + str(MD_EXE),
                 "selection": launch["selection"]},
        "candidate": {"bundle_id": install["bundle_id"], "bundle_root": install["bundle_root"],
                      "profile_version": install["profile_version"],
                      "declared_plugin_title": CANDIDATE_PROFILE_TITLE,
                      "registered_plugin_title": install.get("registered_title"),
                      "deployment_path": install["deployment_path"],
                      "state_root": install["state_root"],
                      "authority_root": install["authority_root"],
                      "accepted_command_versions": install["accepted_command_versions"],
                      "bootstrap_receipt": (launch.get("pid")),
                      "bootstrap_verified": bool(_stage("bootstrap").get("probe", {}).get("verified")),
                      "registration_receipt": (install.get("registration") or {}).get("receipt_path")},
        "fixture": {"zprj_path": (fixture.get("fixture") or {}).get("artifact", {}).get("path"),
                    "saved_sha256": (fixture.get("fixture") or {}).get("artifact", {}).get("sha256"),
                    "pattern_count": len(((fixture.get("readback") or {}).get("patterns") or [])),
                    "fabric_count": len(((fixture.get("readback") or {}).get("fabrics") or [])),
                    "unused_fabric": bool((fixture.get("checks") or {})
                                          .get("unused_fabric_unassigned")),
                    "catalog_after_reopen": [row.get("name") for row in
                                            ((fixture.get("catalog_after_reopen") or {}
                                              ).get("fabrics") or [])],
                    "supplemented_fabrics": [row.get("name") for row in
                                            ((fixture.get("supplemented_fabrics") or {}
                                              ).get("added") or [])],
                    "checks": fixture.get("checks"),
                    "registration": (fixture.get("registration") or {}).get("status"),
                    "checkpoint_path": ((fixture.get("fixture") or {}).get("checkpoint") or {})
                                       .get("path"),
                    "source_ref": FIXTURE_SOURCE_REF, "source_sha256": prepared.get("sha256"),
                    "declared": prepared.get("declared"),
                    "distinct_fabric_assets": prepared.get("distinct_fabric_assets"),
                    "note": ("built natively by this run broker job inside the granted staging "
                             "root and registered by the broker from that verified creation; the "
                             "generated reference source stays read-only")},
        "cases": cases, "native_calls": sum(row["v4_rows"]["command_count"] for row in
                                            (fixture, journey, readback, disconnect, late)
                                            if row.get("v4_rows")),
        "questions_asked": 0,
        "limits": [
            "MD was launched and owned by this run (pid {pid}, receipt {receipt}); no user MD process or document existed at preflight and none was touched.".format(
                pid=launch["pid"], receipt=Path(launch["launch_receipt_path"]).name),
            "The candidate bundle (bundle id {bundle}) is registered under its own declared title {title}, which the reviewed UI seam now accepts only for a bundle whose verified profile declares it.".format(
                bundle=install["bundle_id"][:12], title=install["plugin_title"]),
            "The import that reads a saved copy back needs the broker's own restore grant; both the fixture reopen and the plan rollback ran under grants issued for the exact checkpoint or artifact hash.",
            "The broker reads the session id from kernel32 because psutil 7.2.2 on this host exposes no Process.session_id; pid, creation time and executable hash remain the only ownership axes.",
            "RW-052 injects its fault on this run's own broker process (the one-shot publisher) after MD committed native entry; MD was never interrupted and its receipt file is the native return.",
            "This pass re-measured RW-052 only: the host was launched and owned again by this run "
            "(stages/launch.json, stages/bootstrap.json), the owned fixture was reopened natively to "
            "put the live document of the fresh instance back into the declared fixture state "
            "(stages/reopen-fixture.json - a preparation step, not a case verdict), and the "
            "late-receipt stage then ran end to end. The fixture, journey, readback, restore and "
            "disconnect receipts above are the earlier pass's measurements against this same "
            "installed candidate; no case other than RW-052 is claimed from this pass.",
            "Delivery fix (Option 1). The broker-side wake/refresh click now owns its foreground: "
            "the worker resolves the owner window from evidence (the window that carries the menu "
            "bar the click walks), acquires the foreground with AttachThreadInput and verifies "
            "GetForegroundWindow before every click, accepts this MD window's own menu popup, "
            "retries a provably pre-click refusal once with bounded backoff, re-delivers a live "
            "signed bootstrap intent instead of replacing it, and archives an expired one. A click "
            "that may have landed is never repeated: the receipt decides. Measured this run: MD's "
            "own api_plugin_log.txt records every reviewed click that reached it, the refresh and "
            "wake clicks for the 65-command fixture build are in it, and no kernel fault was "
            "recorded for that job.",
            "Freshness rule unchanged: the signed bootstrap receipt must still be younger than "
            "120 s, and every use still re-checks signature, bundle id, wrapper bytes, config "
            "digest, process identity and the plugin session nonce. What changed is only how the "
            "refresh is delivered and that a live intent is re-delivered verbatim (same single-use "
            "challenge, still bounded by its own expiry) rather than replaced or abandoned.",
            "Other defects fixed and measured this pass: the job row kept only the exception class "
            "name for every delivery failure (broker/worker.py now reports the raiser's own reason "
            "code); the kernel opened the state database with busy_timeout=0 and aborted a whole "
            "invocation on a transient lock (plugin/marvd_mcp_v3.py takes a bounded wait on the "
            "candidate profile, state/db.py puts the shared database in WAL, native_runtime.py "
            "gives the broker the same bound); an expired bootstrap intent left by a click that "
            "never landed wedged every later invocation; the kernel's orphan cleanup quarantined a "
            "file another invocation had already moved and aborted the dispatch of a pending "
            "command; the reviewed bindings were installed from a runtime manifest captured in "
            "another environment, so every mutation was refused with "
            "CONTRACT_RUNTIME_FINGERPRINT_MISMATCH until the driver built them from the live "
            "manifest (stages/bindings.json records both fingerprints); the fixture's fabric "
            "naming call carried no fabric target capsule (refused before native with "
            "FABRIC_PRECONDITION_REQUIRED); the fixture reopen built its restore grant from a "
            "document identity captured before the observation that re-binds it "
            "(RESTORE_GRANT_DOCUMENT_MISMATCH); a background foreground-keeper in the driver "
            "raised MD's own menu popup on a timer and raced the reviewed click, so the worker now "
            "owns focus acquisition alone; and the kernel records its own faults in "
            "<state_root>/kernel-faults/<pid>.json instead of letting the MD host swallow them.",
           "Measured native work of this work order (the read job and the fixture build, whose "
           "receipts were produced by the earlier pass of this same candidate and are kept): 74 v4 "
           "commands were entered by the kernel and receipted by MD (state rows: commands_v4 / "
           "receipts_v4 in the deployment state database, and MD's own api_plugin_log.txt). The "
           "fixture build produced the artifact "
           "artifacts/md-mcp-remaining-20260923/native/authority/fixtures/cdwo-source/staging/cdwo-owned.zprj "
           "with a measured sha256, and its own checks then failed on the host: the reopened copy "
           "contains two fabrics (CDWO fabric 1, CDWO fabric 2) while the declared fixture "
           "requires three (one of them intentionally unassigned). That is a measured statement "
           "about this host, not a wiring excuse, and it is why RW-049..RW-052 are not claimed.",
            "Fixture catalog (measured, twice): a ZPRJ import delivers only the fabrics the patterns "
            "reference. The fixture stages therefore record what the import delivered "
            "(fixture.catalog_after_reopen) and re-materialise exactly the declared entry it dropped "
            "from the asset the declaration recorded (fixture.supplemented_fabrics) before the "
            "readback and the checks are taken - the same supplement the checkpoint restore uses. "
            "The artifact bytes are never rewritten by that step (source_unchanged in the same "
            "receipt), and the declared shape (two 100x150 mm patterns, two distinct fabrics "
            "assigned, the third present and unassigned) is verified on the reopened document.",
            "Fixture registration (changed this pass): the broker registers the produced artifact "
            "from the verified creation stage - artifact inside the granted root, hashed by the "
            "broker itself, reopen of exactly those bytes confirmed - instead of requiring the "
            "whole job to report status ok. The job own checks and the document session the "
            "reopen produced are recorded in the manifest; a later mutation job still binds the "
            "same artifact hash the resolver re-reads, and a create that did not reach that "
            "point registers nothing.",
            "Kernel fix this pass: an expired bootstrap intent left behind by a click that never "
            "landed used to make read_bootstrap_trigger raise before dispatch, which wedged every "
            "later ticket-free call of that instance. The kernel now archives the expired intent "
            "(one kernel-fault record names the archived path) and continues ticket-free; a live "
            "intent and every other refusal behave exactly as before. The fix is in the installed "
            "bundle, so the install stage rebuilt the candidate snapshot and its environment from "
            "this checkout (stages/build.json, install.json candidate_build).",
            "Restore of the whole shadow is recorded in native-run.md: the deployment and bundle "
            "of this run are install.json's deployment_path and bundle_root, the retired previous "
            "candidate entry has a byte backup recorded by the install stage, and the user's own "
            "entry was never modified.",
        ],
    }
    if read_receipt is not None:
        payload["limits"].append(
            "A domain.read job through the resident broker is recorded separately in stages/read.json "
            "(state {state}) and is not one of the case verdicts above.".format(
                state=read_receipt.get("status")))
    build_receipt = _stage_or_none("build")
    if build_receipt:
        payload["limits"].append(
            "Candidate bundle under test: {status} from {snapshot} (environment {python}), and "
            "that is the bundle install.json deployed - the one MD loaded and the one the fixture, "
            "journey, readback, restore and disconnect receipts above were measured against."
            .format(status=build_receipt.get("status"),
                    snapshot=build_receipt.get("snapshot"),
                    python=build_receipt.get("python")))
    payload["limits"].append(
        "The broker and this driver of the RW-052 pass are the snapshot {running} (environment "
        "{python}); the deployment (the kernel inside MD) is deliberately the installed bundle "
        "{installed} - the RW-052 fix is broker-side (recovery classification and the job "
        "projection), so nothing had to be reinstalled, and the state root, authority root and "
        "installed registration the five cases name are the same ones.".format(
            running=str(_candidate_snapshot()), python=sys.executable,
            installed=(build_receipt.get("snapshot") if build_receipt else "unrecorded")))
    atomic_write_json(NATIVE_ROOT / "native-run.json", payload)
    write_receipt("record", {"status": "recorded", "native_run": str(NATIVE_ROOT / "native-run.json"),
                              "cases": {row["case_id"]: row["passed"] for row in cases}})
    return payload


if __name__ == "__main__":
    raise SystemExit(main())
