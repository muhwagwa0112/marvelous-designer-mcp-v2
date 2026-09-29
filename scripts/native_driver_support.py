"""Run-local driver configuration, immutable evidence and owned child cleanup."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import uuid
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class DriverConfig:
    repo: Path
    output_root: Path
    run_id: str
    deployment: Path | None = None
    md_exe: Path | None = None
    runtime_manifest: Path | None = None
    environment_root: Path | None = None
    build_result: Path | None = None
    sealed_runtime: Path | None = None

    def __post_init__(self):
        if not self.run_id or any(
            c not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_"
            for c in self.run_id
        ):
            raise ValueError("INVALID_RUN_ID")

    @property
    def run_root(self):
        return self.output_root / "runs" / self.run_id

    def child_args(self):
        result = [
            "--repo",
            str(self.repo),
            "--output-root",
            str(self.output_root),
            "--run-id",
            self.run_id,
        ]
        for key in (
            "deployment",
            "md_exe",
            "runtime_manifest",
            "environment_root",
            "build_result",
            "sealed_runtime",
        ):
            if getattr(self, key) is not None:
                result += ["--" + key.replace("_", "-"), str(getattr(self, key))]
        return result


def write_attempt(root: Path, run_id: str, stage: str, payload: dict) -> Path:
    if not stage or Path(stage).name != stage or any(c in stage for c in "/\\:"):
        raise ValueError("INVALID_STAGE")
    directory = root / "stages" / stage
    attempt = directory / str(uuid.uuid4())
    attempt.mkdir(parents=True, exist_ok=False)
    target = attempt / "receipt.json"
    data = json.dumps(
        {**payload, "run_id": run_id, "stage": stage, "attempt_id": attempt.name},
        ensure_ascii=False,
        sort_keys=True,
        indent=2,
        allow_nan=False,
    ).encode("utf-8")
    with target.open("xb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    pointer = {
        "path": target.relative_to(root).as_posix(),
        "sha256": hashlib.sha256(data).hexdigest(),
        "run_id": run_id,
        "stage": stage,
    }
    temporary = directory / (str(uuid.uuid4()) + ".tmp")
    with temporary.open("x", encoding="utf-8") as stream:
        json.dump(pointer, stream)
    os.replace(temporary, directory / "latest.json")
    return target


def latest_attempt(root: Path, run_id: str, stage: str) -> Path:
    pointer = json.loads((root / "stages" / stage / "latest.json").read_text(encoding="utf-8"))
    target = root / pointer["path"]
    if not target.resolve().is_relative_to(root.resolve()):
        raise ValueError("ATTEMPT_PATH_ESCAPE")
    if pointer["run_id"] != run_id or pointer["stage"] != stage:
        raise ValueError("ATTEMPT_IDENTITY_MISMATCH")
    if hashlib.sha256(target.read_bytes()).hexdigest() != pointer["sha256"]:
        raise ValueError("ATTEMPT_HASH_MISMATCH")
    return target


MD_SETTINGS_KEY = r"Software\CLO Virtual Fashion\Marvelous Designer Personal"
#: Measured 2026-09-29 (r42-r45): while MD restored the CONNECT web page as the *current* Library
#: tab (saved currentIndex=1 since 07:56), every new MD process kept its accessibility provider from
#: answering (UIA and MSAA timed out; other apps and MD's own message loop were fine; a reboot did
#: not help). Removing that saved tab restored UIA at once; MD later re-added the tab itself with
#: the local library current, and r47/r48 bootstrapped normally with both tabs saved.
BLOCKING_LIBRARY_TABS = ("m_CONNECTLibraryPage",)


def md_autosave_root() -> Path:
    """MD's autosave folders live beside the public plug-in settings (Configuration/Autosaves)."""
    from marvd_mcp.config import PUBLIC_PLUGIN_SETTINGS

    return Path(PUBLIC_PLUGIN_SETTINGS).parents[1] / "Configuration" / "Autosaves"


def pending_autosave_recoveries(root: Path | None = None) -> list[dict]:
    """Autosave folders MD will offer to recover at its next start (no `.no_recover` marker).

    Measured 2026-09-29 (r42-r52): MD writes `.no_recover` in its own Autosaves/<pid> folder on a
    normal exit; a force-ended instance leaves the folder unmarked and the next MD start opens an
    "Autosave Recovery" modal, behind which the accessibility provider does not answer, so every
    reviewed click times out. Read-only.
    """
    root = md_autosave_root() if root is None else Path(root)
    pending = []
    if root.is_dir():
        for folder in sorted(p for p in root.iterdir() if p.is_dir()):
            files = [p.name for p in folder.iterdir() if p.is_file() and p.name != ".no_recover"]
            if files and not (folder / ".no_recover").exists():
                pending.append({"folder": str(folder), "files": files[:8]})
    return pending


def suppress_owned_autosave_recovery(pid: int, root: Path | None = None) -> dict:
    """After ending the run's own process, mark its own autosave folder as MD does on exit."""
    root = md_autosave_root() if root is None else Path(root)
    folder = root / str(int(pid))
    if not folder.is_dir():
        return {"folder": str(folder), "present": False, "marked": False}
    marker = folder / ".no_recover"
    if not marker.exists():
        marker.write_bytes(b"")
    return {
        "folder": str(folder),
        "present": True,
        "marked": True,
        "autosaves_kept": sorted(p.name for p in folder.iterdir() if p.name != ".no_recover"),
    }


def saved_library_tabs(read_key=None) -> dict:
    (
        """The Library tabs MD will restore at start and the current one, """
        """read-only from its settings."""
    )
    if read_key is None:
        import winreg

        def read_key(path):
            values = {}
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
                    index = 0
                    while True:
                        try:
                            name, value, _ = winreg.EnumValue(key, index)
                        except OSError:
                            return values
                        values[name] = value
                        index += 1
            except OSError:
                return None

    base = MD_SETTINGS_KEY + r"\LibraryWindowSettings\tab\order"
    order = read_key(base) or {}
    names = []
    for index in range(1, int(order.get("size") or 0) + 1):
        entry = read_key(base + "\\" + str(index)) or {}
        if entry.get("name"):
            names.append(str(entry["name"]))
    current = (read_key(MD_SETTINGS_KEY + r"\LibraryWindowSettings\tab") or {}).get("currentIndex")
    return {
        "tabs": names,
        "current_index": current,
        "current": names[current] if type(current) is int and 0 <= current < len(names) else None,
    }


#: A command in one of these states may still enter, or has entered without a receipt.
UNSETTLED_COMMAND_STATES = ("issued", "entering", "unknown")
ACTIVE_JOB_STATES = ("queued", "running")


def launch_reentry(prior: dict | None, *, alive) -> dict:
    """Decide what a `launch` call may do in a run that may already have launched MD.

    One run owns one MD process. A live recorded instance is reused, never relaunched; a recorded
    instance that has gone ends this run's native execution (r32: a relaunch into the same run was
    refused later as RECOVERY_OTHER_INSTANCE, after work had already been submitted to it).
    ``alive(pid, creation_time)`` answers for the exact recorded process identity.
    """
    if not prior or prior.get("status") != "owned":
        return {"action": "launch", "reason_code": None}
    pid, created = int(prior["pid"]), prior.get("creation_time")
    if alive(pid, created):
        return {
            "action": "reuse",
            "reason_code": "RUN_INSTANCE_ALIVE_REUSED",
            "pid": pid,
            "creation_time": created,
        }
    return {
        "action": "refuse",
        "reason_code": "RUN_INSTANCE_ENDED_NEW_RUN_REQUIRED",
        "pid": pid,
        "creation_time": created,
    }


def fixture_reentry(prior_jobs: list[dict]) -> dict:
    """Decide whether a fixture create may be submitted, given this run's earlier fixture jobs.

    ``prior_jobs`` are this run's fixture jobs from the durable JobStore, oldest first, each with
    ``job_id``, ``state`` and the ``effect_state`` of its result. A job still in flight is
    observed, never duplicated. A completed fixture is not built twice. A job whose outcome is
    unknown, or that failed after touching the document, leaves a document the empty-scene guard
    correctly refuses (r32 attempt 2), so no new create goes to the same document.
    """
    if not prior_jobs:
        return {"action": "submit", "reason_code": None}
    last = prior_jobs[-1]
    state, effect = last.get("state"), last.get("effect_state")
    if state in ACTIVE_JOB_STATES:
        return {
            "action": "observe",
            "reason_code": "FIXTURE_JOB_IN_FLIGHT",
            "job_id": last["job_id"],
        }
    if state == "completed":
        return {
            "action": "refuse",
            "reason_code": "FIXTURE_ALREADY_COMPLETED_IN_RUN",
            "job_id": last["job_id"],
        }
    if state in {"failed", "cancelled"} and effect == "none":
        # Refused before any native effect: the document is the one the guard accepted.
        return {
            "action": "submit",
            "reason_code": "FIXTURE_PRIOR_REFUSED_WITHOUT_EFFECT",
            "job_id": last["job_id"],
        }
    if state == "unknown":
        return {
            "action": "refuse",
            "reason_code": "FIXTURE_PRIOR_OUTCOME_UNKNOWN_SETTLE_ORIGINAL",
            "job_id": last["job_id"],
        }
    return {
        "action": "refuse",
        "reason_code": "FIXTURE_PRIOR_DOCUMENT_TOUCHED_NEW_RUN_REQUIRED",
        "job_id": last["job_id"],
    }


def followon_preflight(
    *,
    launch: dict | None,
    alive,
    request: dict,
    deployment_path: str,
    fixture_stage: dict | None,
    policy_fixtures: dict,
    owned_fixture_ref: str,
    fixture_file_sha256,
    jobs: list[dict],
    unsettled_commands: list[dict],
    ownership: list[dict],
) -> dict:
    """Read-only admission of one dependent native job, before anything is published.

    Every check reads the run's own receipts and stores; nothing is inferred from a report. The
    native same-call guards still run inside the job: this only stops the driver from submitting a
    job the recorded state already says cannot be correct (r31/r32/r35 follow-on submissions).
    """
    checks, reasons = {}, []

    def check(name, ok, reason):
        checks[name] = bool(ok)
        if not ok:
            reasons.append(reason)

    owned = bool(launch) and launch.get("status") == "owned"
    check("launch_owned", owned, "FOLLOWON_NO_OWNED_LAUNCH")
    check(
        "instance_alive",
        owned and alive(int(launch["pid"]), launch.get("creation_time")),
        "FOLLOWON_RUN_INSTANCE_ENDED_NEW_RUN_REQUIRED",
    )
    check(
        "request_pid_matches_launch",
        owned and request.get("pid") == int(launch["pid"]),
        "FOLLOWON_REQUEST_PID_NOT_RUN_INSTANCE",
    )
    check(
        "request_deployment_matches",
        str(request.get("deployment")) == str(deployment_path),
        "FOLLOWON_REQUEST_DEPLOYMENT_MISMATCH",
    )
    ref = request.get("owned_fixture_ref")
    if ref == owned_fixture_ref:
        registered = policy_fixtures.get(ref)
        check(
            "fixture_stage_completed",
            bool(fixture_stage) and fixture_stage.get("status") == "completed",
            "FOLLOWON_FIXTURE_NOT_COMPLETED_IN_RUN",
        )
        check("fixture_registered", registered is not None, "FOLLOWON_FIXTURE_NOT_REGISTERED")
        check(
            "fixture_bytes_match",
            registered is not None
            and fixture_file_sha256(registered.get("canonical_path")) == registered.get("sha256"),
            "FOLLOWON_FIXTURE_BYTES_CHANGED",
        )
        reopened = ((fixture_stage or {}).get("catalog_after_reopen") or {}).get("instance") or {}
        check(
            "fixture_same_instance",
            owned
            and reopened.get("pid") == int(launch["pid"])
            and reopened.get("process_created_at") == launch.get("creation_time"),
            "FOLLOWON_FIXTURE_FROM_OTHER_INSTANCE",
        )
    active = [job["job_id"] for job in jobs if job.get("state") in ACTIVE_JOB_STATES]
    check("no_active_job", not active, "FOLLOWON_JOB_IN_FLIGHT")
    check("no_unsettled_command", not unsettled_commands, "FOLLOWON_UNSETTLED_COMMAND")
    # One run owns one instance, so every slot row of the run's store must be idle and trusted.
    slots = [
        {
            "instance_key": row.get("instance_key"),
            "native_state": row.get("native_state") or "idle",
            "native_job_id": row.get("native_job_id"),
            "document_trust": row.get("document_trust"),
        }
        for row in ownership
    ]
    check(
        "native_slot_idle",
        all(slot["native_state"] == "idle" for slot in slots),
        "FOLLOWON_NATIVE_SLOT_NOT_IDLE",
    )
    check(
        "document_not_in_recovery",
        all(slot["document_trust"] != "recovery_required" for slot in slots),
        "FOLLOWON_DOCUMENT_RECOVERY_REQUIRED",
    )
    return {
        "admitted": not reasons,
        "checks": checks,
        "reason_codes": reasons,
        "active_jobs": active,
        "unsettled_commands": unsettled_commands,
        "ownership": slots,
    }


def reap_child(child, *, timeout=15):
    """Use only the Popen-owned handle; preserve both streams and cleanup failures."""
    errors = []
    stdout = stderr = ""
    try:
        if child.poll() is None:
            child.terminate()
        stdout, stderr = child.communicate(timeout=timeout)
    except Exception as error:
        errors.append(repr(error))
        try:
            child.kill()
            stdout, stderr = child.communicate(timeout=timeout)
        except Exception as final:
            errors.append(repr(final))
            if isinstance(final, subprocess.TimeoutExpired):
                stdout, stderr = final.output or "", final.stderr or ""
    return {
        "pid": child.pid,
        "returncode": child.returncode,
        "stdout": stdout,
        "stderr": stderr,
        "cleanup_errors": errors,
        "reaped": child.returncode is not None,
    }


def snapshot_matches(snapshot: Path, repo: Path) -> bool:
    """Match the builder's product-runtime inventory, including additions and deletions.

    The snapshot pins what the wheel and the installed bundle are built from. Work-order
    tooling, tests and documents may move on while that candidate is still being prepared,
    and the recorded full inventory keeps those names visible for readback.
    """
    try:
        inventory = json.loads((snapshot / "input-inventory.json").read_text(encoding="utf-8"))
        from marvd_mcp.qualification.source_identity import is_execution_input, source_manifest

        manifest = source_manifest(repo)
        expected_inventory = {
            name: sha256 for name, sha256 in inventory.items() if is_execution_input(name)
        }
        current = {
            row["path"]: row["sha256"]
            for row in manifest["files"]
            if is_execution_input(row["path"])
        }
        if not expected_inventory or current != expected_inventory:
            return False
        # Every copied byte stays accounted for; only the repo-side comparison is limited
        # to the product runtime, because tooling and documents may move on.
        for name, expected in inventory.items():
            for root in (repo, snapshot) if is_execution_input(name) else (snapshot,):
                path = root / name
                if path.is_symlink() or not path.resolve().is_relative_to(root.resolve()):
                    return False
                if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
                    return False
        return True
    except (OSError, ValueError, TypeError, subprocess.CalledProcessError):
        return False


def sealed_runtime_identity(path: Path, *, repo: Path, deployment: Path) -> dict:
    """Validate the exact installation tuple and its source/authority inputs before launch."""
    from marvd_mcp.qualification.source_identity import (
        content_digest,
        require_same_execution_inputs,
        source_manifest,
    )

    record = json.loads(path.read_text(encoding="utf-8"))
    keys = (
        "schema_version",
        "source_commit",
        "source_content_manifest_sha256",
        "execution_inputs_sha256",
        "lockfile_sha256",
        "runtime_fingerprint",
        "wheel",
        "bundle",
        "deployment",
        "import_observation",
    )
    if content_digest({key: record[key] for key in keys}) != record["candidate_id"]:
        raise ValueError("SEALED_RUNTIME_DIGEST_MISMATCH")
    root = path.parent.resolve()
    for key in ("wheel", "bundle", "deployment"):
        ref = record[key]
        target = root / ref["path"]
        if not target.resolve().is_relative_to(root) or target.is_symlink():
            raise ValueError("SEALED_RUNTIME_PATH_ESCAPE")
        raw = target.read_bytes()
        if len(raw) != ref["size"] or hashlib.sha256(raw).hexdigest() != ref["sha256"]:
            raise ValueError("SEALED_RUNTIME_COMPONENT_CHANGED:" + key)
    if (root / record["deployment"]["path"]).resolve() != deployment.resolve():
        raise ValueError("SEALED_RUNTIME_DIFFERENT_INSTALLATION")
    source = json.loads((root / "SOURCE_MANIFEST.json").read_text(encoding="utf-8"))
    inputs = json.loads((root / "EXECUTION_INPUT_MANIFEST.json").read_text(encoding="utf-8"))
    # Documentation prose may change while this candidate runs; executable inputs may not.
    record["documentation_delta"] = require_same_execution_inputs(source, source_manifest(repo))
    if (
        source["content_sha256"] != record["source_content_manifest_sha256"]
        or content_digest(inputs["files"]) != inputs["content_sha256"]
        or inputs["content_sha256"] != record["execution_inputs_sha256"]
    ):
        raise ValueError("SEALED_EXECUTION_INPUT_MISMATCH")
    from marvd_mcp.qualification.source_identity import is_execution_input

    source_paths = {entry["path"] for entry in source["files"]}
    # The repo keeps only the product runtime authoritative; every other sealed source input
    # is read from the build snapshot the candidate was actually made from.
    snapshot = Path(
        json.loads((root / "CANDIDATE_BUILD.json").read_text(encoding="utf-8"))["snapshot"]
    )
    for ref in inputs["files"]:
        if ref["path"] in source_paths:
            base = repo if is_execution_input(ref["path"]) else snapshot
        else:
            base = root
        target = base / ref["path"]
        if not target.resolve().is_relative_to(base.resolve()) or target.is_symlink():
            raise ValueError("SEALED_INPUT_PATH_ESCAPE")
        raw = target.read_bytes()
        if len(raw) != ref["size"] or hashlib.sha256(raw).hexdigest() != ref["sha256"]:
            raise ValueError("SEALED_INPUT_CHANGED:" + ref["path"])
    return record
