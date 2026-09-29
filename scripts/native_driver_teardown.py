"""Fail-closed teardown observations; never infer ownership from a PID alone."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path


def require_process_match(launch, observed):
    if (
        launch.get("status") != "owned"
        or observed.get("pid") != launch.get("pid")
        or observed.get("process_created_at") != launch.get("creation_time")
        or observed.get("executable_identity") != launch.get("md_exe_sha256")
    ):
        raise ValueError("MD_PROCESS_IDENTITY_MISMATCH")


def settled_scope(
    identity,
    state_database,
    job_database,
    *,
    allow_unclaimed=False,
    allow_accounted_unknown_trust=False,
):
    """Inspect the v3/v4 union for every recorded session of the same OS process.

    Open existing databases read-only. Missing schema/identity is unknown, never an empty
    inventory. A v4 store that was never created is settled only while the authoritative
    job store holds no job at all; any recorded job makes that absence unknown instead of
    empty. An unknown document trusts refuses a close unless the caller proves that every
    non-read job is accounted for; a job whose every request is receipted with known effects
    or revoked cannot hide an unrecorded document change, whatever the workflow did.
    The caller holds the physical instance guard throughout inspection and close.
    """
    keys = {identity.key}
    physical = identity.to_dict()

    def include(key, raw):
        if key in keys:
            return
        value = json.loads(raw)
        instance = value.get("instance", value)
        if not all(
            name in instance for name in ("pid", "process_created_at", "executable_identity")
        ):
            raise ValueError("TEARDOWN_SCOPE_IDENTITY_UNKNOWN")
        if all(
            instance[name] == physical[name]
            for name in ("pid", "process_created_at", "executable_identity")
        ):
            keys.add(key)

    state_path = Path(state_database)
    state_database_absent = not state_path.is_file()
    requests, commands = [], []
    if not state_database_absent:
        with sqlite3.connect(state_path.resolve().as_uri() + "?mode=ro", uri=True) as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            for row in db.execute("SELECT instance_key, identity FROM writers"):
                include(row["instance_key"], row["identity"])
            requests = db.execute(
                "SELECT id, instance_key, payload, state FROM requests"
            ).fetchall()
            commands = db.execute(
                "SELECT c.request_id, c.job_id, c.instance_process_key, c.raw_bytes, c.state, "
                "c.command_sha256, r.command_sha256 AS receipt_command_sha256, r.conflicting, "
                "r.api_outcome, r.effect_state FROM commands_v4 c LEFT JOIN receipts_v4 r "
                "ON r.request_id=c.request_id"
            ).fetchall()
            for row in requests:
                include(row["instance_key"], row["payload"])
            for row in commands:
                include(row["instance_process_key"], row["raw_bytes"])

    def settled_row(row):
        """A request is accounted for when it is receipted with known effects or revoked."""
        return row["state"] == "revoked" or (
            row["state"] == "receipted"
            and row["conflicting"] == 0
            and row["receipt_command_sha256"] == row["command_sha256"]
            and row["api_outcome"] != "unknown"
            and row["effect_state"] != "unknown"
        )

    unsettled = [
        {"wire": "v3", "request_id": row["id"], "state": row["state"]}
        for row in requests
        if row["instance_key"] in keys and row["state"] not in {"responded", "cancelled"}
    ]
    unsettled.extend(
        {"wire": "v4", "request_id": row["request_id"], "state": row["state"]}
        for row in commands
        if row["instance_process_key"] in keys and not settled_row(row)
    )
    with sqlite3.connect(Path(job_database).resolve().as_uri() + "?mode=ro", uri=True) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        if state_database_absent and db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]:
            raise ValueError("TEARDOWN_STATE_DATABASE_MISSING_UNKNOWN")
        job_count = db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
        job_rows = [dict(row) for row in db.execute("SELECT id,kind,state,result_json FROM jobs")]
        owners = [
            dict(row)
            for row in db.execute("SELECT * FROM ownership")
            if row["instance_key"] in keys
        ]
    by_job = {}
    for row in commands:
        by_job.setdefault(row["job_id"], []).append(row)

    # An unaccounted job: a non-read job with a request that is not settled, but never one
    # that failed or was cancelled without a single entry in the v4 command store.
    def rejected_before_session(row):
        # This exact NativeBridge.session refusal precedes writer acquisition and
        # command publication. It leaves a terminal unknown job in old brokers.
        # Do not promote that result, and never use it to excuse an issued command.
        result = json.loads(row.get("result_json") or "null")
        return (
            row.get("state") == "unknown"
            and isinstance(result, dict)
            and result.get("error") == "ValueError"
            and result.get("reason_code") == "INCIDENT_SETUP_REQUIRED_NO_IMPLICIT_BOOTSTRAP"
            and result.get("error_message") == result["reason_code"]
        )

    mutating = sorted(
        row["id"]
        for row in job_rows
        if not str(row.get("kind", "")).startswith("domain.read")
        and not (
            (row.get("state") in {"failed", "cancelled"} or rejected_before_session(row))
            and row["id"] not in by_job
        )
        and not (row["id"] in by_job and all(settled_row(r) for r in by_job[row["id"]]))
    )
    if unsettled:
        raise ValueError("NATIVE_UNSETTLED:" + json.dumps(unsettled, sort_keys=True))
    if not owners:
        # A freshly launched instance that never received one job has no ownership row.
        # Only a caller that already verified this exact launched process may treat that
        # as "never used"; any recorded job keeps the ownership state unknown.
        if not (allow_unclaimed and not job_count):
            raise ValueError("NATIVE_OWNERSHIP_UNKNOWN")
        return {
            "instance_keys": sorted(keys),
            "unsettled": [],
            "ownership": [],
            "ownership_state": "unclaimed_no_jobs",
            "state_database": "absent" if state_database_absent else "present",
        }
    unknown_trust = any(row["document_trust"] != "trusted" for row in owners)
    if any(row["native_state"] != "idle" for row in owners) or (
        unknown_trust and (mutating or not allow_accounted_unknown_trust)
    ):
        raise ValueError("NATIVE_OWNERSHIP_EXECUTING_OR_UNKNOWN")
    return {
        "instance_keys": sorted(keys),
        "unsettled": [],
        "ownership": owners,
        "ownership_state": "recorded",
        "recorded_jobs": job_count,
        "mutating_jobs": mutating,
        "document_trust_required": bool(mutating),
        "state_database": "absent" if state_database_absent else "present",
    }


def shutdown_run_broker(root, owner_ids):
    """Use the existing client shutdown path, pinned to this run's recorded owner.

    Override discovery only to forbid autostart or transparently retrying a new owner.
    No PID termination or alternate transport is used.
    """
    from marvd_mcp.broker.client import BrokerClient
    from marvd_mcp.broker.service import pid_alive

    class BoundClient(BrokerClient):
        expected = None

        def live(self, *, wait_seconds=0.0):
            descriptor = super().live(wait_seconds=wait_seconds)
            if descriptor is None and self.expected is not None:
                recorded = self.descriptor()
                if recorded is not None and any(
                    recorded.get(key) != self.expected.get(key)
                    for key in ("instance_id", "pid", "epoch", "root", "nonce")
                ):
                    raise ValueError("BROKER_OWNER_CHANGED")
            if (
                descriptor is not None
                and self.expected is not None
                and any(
                    descriptor.get(key) != self.expected.get(key)
                    for key in ("instance_id", "pid", "epoch", "root", "nonce")
                )
            ):
                raise ValueError("BROKER_OWNER_CHANGED")
            return descriptor

        def ensure(self, **kwargs):
            descriptor = self.live()
            if descriptor is None:
                raise ValueError("BROKER_OWNER_DISAPPEARED")
            return descriptor

    client = BoundClient(root)
    descriptor = client.live()
    if descriptor is None:
        recorded = client.descriptor()
        if recorded and pid_alive(int(recorded.get("pid") or 0)):
            raise ValueError("BROKER_LIVENESS_UNKNOWN")
        return {"status": "not_running", "stopped": True}
    if Path(descriptor.get("root", "")).resolve() != Path(root).resolve():
        raise ValueError("BROKER_ROOT_MISMATCH")
    if not any(
        all(
            owner.get(key) == descriptor.get(key) and owner.get(key) is not None
            for key in ("instance_id", "pid", "epoch")
        )
        for owner in owner_ids
    ):
        raise ValueError("BROKER_NOT_OWNED_BY_RUN")
    client.expected = descriptor
    result = client.shutdown(timeout=5.0)
    if result.get("stopped") is not True:
        raise ValueError("BROKER_NOT_STOPPED")
    return result


def teardown(
    launch,
    install,
    owner_ids,
    *,
    close_md,
    close_window,
    observe_save_prompt=None,
    terminate_when_no_session=False,
):
    import psutil

    from marvd_mcp.shared.bootstrap import bootstrap_receipt_path, observe_process_identity
    from marvd_mcp.shared.fence import InstanceGuard
    from marvd_mcp.shared.protocol import InstanceIdentity

    pid = launch["pid"]
    md = {"pid": pid, "closed": False, "left_running": True, "window_close_posted": False}
    broker = {"status": "preserved"}
    guard = None
    try:
        observed = observe_process_identity(pid)
        require_process_match(launch, observed)
        receipt = bootstrap_receipt_path(install["sidecar_path"], pid)
        identity = None
        if receipt.is_file():
            identity = InstanceIdentity.from_mapping(json.loads(receipt.read_bytes())["instance"])
            require_process_match(
                launch,
                {
                    "pid": identity.pid,
                    "process_created_at": identity.process_created_at,
                    "executable_identity": identity.executable_identity,
                },
            )
        else:
            # The plug-in session never started, so no request could enter this instance. The
            # launch identity is the whole evidence; nothing is invented to stand in for it.
            # A job recorded without one published command could not have reached this instance
            # (r42: a read submitted after a failed bootstrap never created a command); an active
            # job or any published command still requires the bootstrap receipt.
            jobs_path = Path(install["authority_root"]) / "jobs.sqlite3"
            recorded_jobs = 0
            if jobs_path.is_file():
                with sqlite3.connect(jobs_path.resolve().as_uri() + "?mode=ro", uri=True) as db:
                    recorded_jobs = db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
                    if db.execute(
                        "SELECT COUNT(*) FROM jobs WHERE state IN ('queued','running')"
                    ).fetchone()[0]:
                        raise ValueError("BOOTSTRAP_RECEIPT_REQUIRED_FOR_INSTALLED_WORK")
            if recorded_jobs:
                state_path = Path(install["state_root"]) / "state-v3.sqlite3"
                published = 0
                if state_path.is_file():
                    with sqlite3.connect(
                        state_path.resolve().as_uri() + "?mode=ro", uri=True
                    ) as db:
                        has_table = db.execute(
                            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='commands_v4'"
                        ).fetchone()
                        published = (
                            db.execute("SELECT COUNT(*) FROM commands_v4").fetchone()[0]
                            if has_table
                            else 0
                        )
                queue = Path(install["state_root"]) / "queue"
                if published or (queue.is_dir() and any(queue.rglob("*.json"))):
                    raise ValueError("BOOTSTRAP_RECEIPT_REQUIRED_FOR_INSTALLED_WORK")
            md.update(
                instance_identity="launch_only",
                bootstrap_receipt="absent",
                jobs_without_published_commands=recorded_jobs,
            )
        if identity is not None:
            guard = InstanceGuard.for_instance(identity.to_dict(), timeout_ms=0)
            if not guard.acquire().acquired:
                raise ValueError("NATIVE_GUARD_BUSY")
        state = Path(install["state_root"]) / "state-v3.sqlite3"
        jobs = Path(install["authority_root"]) / "jobs.sqlite3"
        # This process is the one this run launched (and, when the plug-in session started,
        # bootstrapped), so an instance that never received a job may be closed, and an unknown
        # document trust does not block a close while every non-read job of this instance is
        # fully accounted for by receipts or revocations.
        if identity is not None:
            md["scope"] = settled_scope(
                identity, state, jobs, allow_unclaimed=True, allow_accounted_unknown_trust=True
            )
        broker = shutdown_run_broker(Path(install["authority_root"]), owner_ids)
        # Shutdown and OS observation may race queued work or a PID replacement: re-observe both.
        if identity is not None:
            md["scope"] = settled_scope(
                identity, state, jobs, allow_unclaimed=True, allow_accounted_unknown_trust=True
            )
        require_process_match(launch, observe_process_identity(pid))
        if close_md:
            process = psutil.Process(pid)
            # The callback rechecks exact identity immediately before each WM_CLOSE.
            posted = close_window(launch)
            md.update(window_close_posted=posted is not None, wm_close_hwnd=posted)
            if posted is None:
                raise ValueError("OWNED_MD_WINDOW_NOT_FOUND")
            deadline = time.monotonic() + 15.0
            while time.monotonic() < deadline:
                try:
                    process.wait(timeout=0.5)
                    md.update(closed=True, left_running=False)
                    break
                except psutil.TimeoutExpired:
                    continue
            if not md["closed"]:
                # Observing the owned window's own decision prompt is allowed; answering it
                # is not. The receipt names the exact operator decision that is pending.
                prompt = observe_save_prompt(launch) if callable(observe_save_prompt) else None
                if prompt:
                    md["save_prompt"] = prompt
                    md["residual_reason"] = "OWNED_MD_AWAITING_SAVE_DECISION"
                elif terminate_when_no_session and identity is None:
                    # No plug-in session ever started (no bootstrap receipt, no jobs, no command),
                    # so no document change of ours can exist. A normal close was posted and
                    # observed; the exact launched process may now be ended and the fact recorded.
                    process.terminate()
                    try:
                        process.wait(timeout=15.0)
                    except psutil.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=15.0)
                    md.update(
                        closed=True, left_running=False, termination="owned_instance_no_session"
                    )
                else:
                    md["residual_reason"] = "OWNED_MD_DID_NOT_EXIT"
        else:
            md["residual_reason"] = "CLOSE_MD_NOT_REQUESTED"
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error, psutil.Error) as error:
        md["residual_reason"] = str(error)
        md["error_type"] = type(error).__name__
        # A close that could not even be posted is still explained by the owned window's own
        # pending decision; record it (never answer it) and keep the raw error beside it.
        if close_md and callable(observe_save_prompt):
            try:
                prompt = observe_save_prompt(launch)
            except Exception:
                prompt = None
            if prompt:
                md.update(
                    save_prompt=prompt,
                    close_error=str(error),
                    residual_reason="OWNED_MD_AWAITING_SAVE_DECISION",
                )
    finally:
        if guard is not None and guard.held:
            guard.release()
    return {
        "status": "torn_down"
        if md["closed"] or not close_md and broker.get("stopped")
        else "residual",
        "broker": broker,
        "md": md,
        "user_instances_touched": 0,
        "installed_state_kept": True,
    }


def discard_owned_instance(launch, install, owner_ids):
    """End this run's own MD process and discard its unsaved test document.

    Used after a normal close stopped at the owned window's save prompt or at an unsettled slot.
    The operator directed that owned run instances are closed without asking (2026-09-29), so the
    document the run itself created is discarded; nothing else is touched. Only the exact launched
    process (pid + kernel creation time + executable) is ended, and never while a native call is
    entering (a command in state 'entering' is still inside MD).
    """
    import psutil

    from marvd_mcp.shared.bootstrap import observe_process_identity

    pid = int(launch["pid"])
    require_process_match(launch, observe_process_identity(pid))
    state = Path(install["state_root"]) / "state-v3.sqlite3"
    entering = []
    if state.is_file():
        with sqlite3.connect(state.resolve().as_uri() + "?mode=ro", uri=True) as db:
            if db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='commands_v4'"
            ).fetchone():
                entering = [
                    row[0]
                    for row in db.execute(
                        "SELECT request_id FROM commands_v4 WHERE state='entering'"
                    )
                ]
    if entering:
        raise ValueError("NATIVE_CALL_IN_FLIGHT:" + ",".join(entering[:4]))
    broker = shutdown_run_broker(Path(install["authority_root"]), owner_ids)
    require_process_match(launch, observe_process_identity(pid))
    process = psutil.Process(pid)
    process.terminate()
    try:
        process.wait(timeout=15.0)
        forced = False
    except psutil.TimeoutExpired:
        process.kill()
        process.wait(timeout=15.0)
        forced = True
    # MD marks its own autosave folder on a normal exit; an ended process cannot, and the next
    # MD start would open an Autosave Recovery modal that blocks every reviewed click (r42-r52).
    from native_driver_support import suppress_owned_autosave_recovery

    autosave = suppress_owned_autosave_recovery(pid)
    return {
        "status": "torn_down",
        "broker": broker,
        "user_instances_touched": 0,
        "installed_state_kept": True,
        "md": {
            "pid": pid,
            "closed": True,
            "left_running": False,
            "forced_kill": forced,
            "termination": "owned_instance_discarded",
            "document_discarded": True,
            "autosave_recovery": autosave,
        },
    }


def _abort_require(condition, reason):
    if not condition:
        raise ValueError(reason)


def validated_bootstrap_owner(record, install, instance):
    """Use the verified worker's chosen root, never its caller's pre-focus HWND."""
    probe = record.get("probe") or {}
    _abort_require(
        record.get("status") == "ready"
        and probe.get("verified") is True
        and probe.get("bundle_id") == install["bundle_id"]
        and probe.get("instance") == instance,
        "ABORT_BOOTSTRAP_OWNER_CONTEXT_MISMATCH",
    )
    reply = record.get("reply") or {}
    evidence = reply.get("window_evidence")
    _abort_require(isinstance(evidence, dict), "ABORT_WORKER_OWNER_EVIDENCE_REQUIRED")
    owner, candidates = evidence.get("owner_hwnd"), evidence.get("owner_candidates")
    _abort_require(
        evidence.get("action") == "bootstrap"
        and evidence.get("plugin_title") == install["plugin_title"],
        "ABORT_WORKER_OWNER_ACTION_OR_TITLE_MISMATCH",
    )
    _abort_require(
        type(owner) is int
        and owner > 0
        and isinstance(candidates, list)
        and all(type(hwnd) is int and hwnd > 0 for hwnd in candidates)
        and len(set(candidates)) == len(candidates)
        and owner in candidates,
        "ABORT_WORKER_OWNER_SHAPE_INVALID",
    )
    selection = evidence.get("owner_selection")
    _abort_require(
        (selection == "single_top_level_window" and candidates == [owner])
        or (selection == "unique_menu_bar_host" and evidence.get("menu_bar_hosts") == [owner]),
        "ABORT_WORKER_OWNER_AMBIGUOUS",
    )
    return owner


def _abort_anchors(run_root, run_id, dispatcher, ownership, *, _match_launch=require_process_match):
    """Re-read original owned-launch files and authenticate original bootstrap/config bytes.

    Bootstrap freshness is historical for this close-only path. Its signed observation must
    postdate the exact owned process creation; it grants no new SDK or document authority.
    """
    try:
        from .native_driver_support import latest_attempt
    except ImportError:
        from native_driver_support import latest_attempt
    from marvd_mcp.shared.bootstrap import (
        MAX_BOOTSTRAP_BYTES,
        bootstrap_receipt_path,
        bundled_profile,
        verify_bundle,
        verify_registered_wrapper,
    )
    from marvd_mcp.shared.codec import loads, verify
    from marvd_mcp.shared.config_codec import compute_config_digest, load_bridge_config, read_secret

    root = Path(run_root).resolve()
    launch = loads(latest_attempt(root, run_id, "launch").read_bytes())
    install = loads(latest_attempt(root, run_id, "install").read_bytes())
    preflight = loads(latest_attempt(root, run_id, "preflight").read_bytes())
    _abort_require(
        preflight.get("status") == "clean" and preflight.get("instances") == [],
        "ABORT_OWNED_EMPTY_LAUNCH_PREFLIGHT_REQUIRED",
    )
    _abort_require(launch.get("launcher_pid") == launch.get("pid"), "ABORT_REDIRECTED_LAUNCH")
    launch_file = Path(launch["launch_receipt_path"])
    _abort_require(
        launch_file.resolve().is_relative_to(root / "candidate") and not launch_file.is_symlink(),
        "ABORT_LAUNCH_RECEIPT_SCOPE_MISMATCH",
    )
    recorded = loads(launch_file.read_bytes())
    _abort_require(
        all(
            recorded.get(k) == launch.get(v)
            for k, v in (
                ("pid", "pid"),
                ("creation_time", "creation_time"),
                ("exe_sha256", "md_exe_sha256"),
                ("receipt_id", "receipt_id"),
                ("candidate_id", "candidate_id"),
            )
        ),
        "ABORT_LAUNCH_RECEIPT_MISMATCH",
    )
    window_record = loads(latest_attempt(root, run_id, "bootstrap").read_bytes())
    owner_hwnd = validated_bootstrap_owner(
        window_record, install, dispatcher.paths.instance.to_dict()
    )
    launch = {**launch, "_abort_main_hwnd": owner_hwnd}
    instance = dispatcher.paths.instance
    _match_launch(launch, instance.to_dict())
    config = load_bridge_config(install["sidecar_path"])
    _abort_require(
        read_secret(config) == dispatcher.secret, "ABORT_ORIGINAL_DEPLOYMENT_KEY_REQUIRED"
    )
    state = Path(config["state_root"]).resolve()
    authority = Path(install["authority_root"]).resolve()
    _abort_require(
        state == Path(install["state_root"]).resolve()
        and Path(dispatcher.execution.database.path).resolve() == state / "state-v3.sqlite3"
        and Path(dispatcher.authority_root).resolve() == authority
        and Path(ownership.store.root).resolve() == authority
        and Path(dispatcher.paths.root).resolve() == state / "queue",
        "ABORT_STORE_SCOPE_MISMATCH",
    )
    manifest = verify_bundle(install["bundle_root"], install["bundle_id"])
    profile = bundled_profile(manifest)
    _abort_require(
        profile["version"] == 4 and Path(profile["authority_root"]).resolve() == authority,
        "ABORT_ORIGINAL_PROFILE_SCOPE_MISMATCH",
    )
    verify_registered_wrapper(
        install["registration"]["settings_path"],
        install["wrapper_path"],
        install["wrapper_sha256"],
        plugin_title=profile["title"],
    )
    path = bootstrap_receipt_path(install["sidecar_path"], instance.pid)
    with path.open("rb") as stream:
        raw = stream.read(MAX_BOOTSTRAP_BYTES + 1)
    _abort_require(len(raw) <= MAX_BOOTSTRAP_BYTES, "ABORT_BOOTSTRAP_TOO_LARGE")
    bootstrap = loads(raw)
    _abort_require(verify(bootstrap, dispatcher.secret), "ABORT_BOOTSTRAP_SIGNATURE_INVALID")
    expected = {
        "schema_version": 1,
        "protocol_version": 3,
        "instance": instance.to_dict(),
        "sidecar_path": str(Path(install["sidecar_path"]).resolve()),
        "state_root": config["state_root"],
        "queue_root": str(state / "queue"),
        "state_database": str(state / "state-v3.sqlite3"),
        "config_sha256": compute_config_digest(config),
        "bundle_id": install["bundle_id"],
        "wrapper_path": str(Path(install["wrapper_path"]).resolve()),
        "wrapper_sha256": install["wrapper_sha256"],
        **{
            key: config[key]
            for key in ("plugin_bundle_sha256", "server_bundle_sha256", "shared_codec_sha256")
        },
    }
    _abort_require(
        all(bootstrap.get(k) == value for k, value in expected.items()),
        "ABORT_BOOTSTRAP_SCOPE_MISMATCH",
    )
    created = datetime.fromisoformat(instance.process_created_at.replace("Z", "+00:00"))
    observed = datetime.fromisoformat(bootstrap["observed_at"].replace("Z", "+00:00"))
    _abort_require(
        created.tzinfo is not None
        and observed.tzinfo is not None
        and observed >= created
        and (observed - datetime.now(UTC)).total_seconds() <= 5,
        "ABORT_BOOTSTRAP_TIME_MISMATCH",
    )
    return (
        launch,
        install,
        {
            "bootstrap_sha256": hashlib.sha256(raw).hexdigest(),
            "original_bundle_id": install["bundle_id"],
            "original_config_sha256": expected["config_sha256"],
            "launch_receipt_sha256": hashlib.sha256(launch_file.read_bytes()).hexdigest(),
        },
    )


def _abort_no_recorded_work(dispatcher, ownership):
    """Strict ALL-history predicate, intentionally narrower than ordinary settlement.

    No known-return alternative, no legacy history, no other instance/session/owner, no
    orphan permit/receipt, and no queued/running jobs. This does not write either database.
    """
    from marvd_mcp.broker.no_entry_settlement import _no_sdk_entry

    return _authenticated_abort_history(
        dispatcher,
        ownership,
        accept_receipt=lambda command, receipt: _no_sdk_entry(receipt),
        proof_kind="authenticated_no_recorded_native_work",
    )


def _authenticated_abort_history(
    dispatcher, ownership, *, accept_receipt, proof_kind, _inspection_read_job=None
):
    """Shared scope/correlation checks; public close paths choose fixed strict predicates."""
    from marvd_mcp.broker.no_entry_settlement import _authenticated_stored
    from marvd_mcp.shared.codec import loads

    instance = dispatcher.paths.instance
    with (
        sqlite3.connect(
            Path(dispatcher.execution.database.path).as_uri() + "?mode=ro", uri=True
        ) as state,
        sqlite3.connect(
            Path(ownership.store.path).resolve().as_uri() + "?mode=ro", uri=True
        ) as jobs,
    ):
        state.row_factory = jobs.row_factory = sqlite3.Row
        state.execute("BEGIN")
        jobs.execute("BEGIN")
        for table in ("requests", "actions", "journal"):
            _abort_require(
                state.execute("SELECT COUNT(*) FROM " + table).fetchone()[0] == 0,
                "ABORT_LEGACY_HISTORY_NOT_EMPTY",
            )
        writers = state.execute("SELECT instance_key, identity, session_id FROM writers").fetchall()
        _abort_require(
            len(writers) <= 1
            and all(
                row["instance_key"] == instance.key and loads(row["identity"]) == instance.to_dict()
                for row in writers
            ),
            "ABORT_OTHER_WRITER_SESSION",
        )
        owners = jobs.execute("SELECT * FROM ownership").fetchall()
        _abort_require(
            len(owners) == 1 and owners[0]["instance_key"] == instance.key,
            "ABORT_OTHER_OWNERSHIP_SESSION",
        )
        owner = dict(owners[0])
        _abort_require(
            owner["native_state"] == "idle"
            and owner["native_job_id"] is None
            and owner["native_step_id"] is None,
            "ABORT_SETTLED_IDLE_SLOT_REQUIRED",
        )
        _abort_require(
            owner["broker_instance_id"] == dispatcher.broker_id
            and owner["leadership_epoch"] == dispatcher.epoch,
            "ABORT_CURRENT_OWNER_SCOPE_MISMATCH",
        )
        _abort_require(
            jobs.execute("SELECT COUNT(*) FROM permits").fetchone()[0] == 0,
            "ABORT_LEGACY_PERMIT_HISTORY",
        )
        job_rows = jobs.execute("SELECT id, state FROM jobs").fetchall()
        _abort_require(
            job_rows
            and all(
                row["state"] in {"completed", "failed", "cancelled", "unknown"} for row in job_rows
            ),
            "ABORT_JOBS_NOT_QUIESCENT",
        )
        commands = state.execute("SELECT * FROM commands_v4 ORDER BY rowid").fetchall()
        _abort_require(bool(commands), "ABORT_SIGNED_COMMAND_HISTORY_REQUIRED")
        receipts, request_ids, job_ids, session_ids = [], set(), set(), set()
        for command in commands:
            _abort_require(
                command["instance_process_key"] == instance.key
                and command["plugin_nonce"] == instance.plugin_session_nonce
                and (
                    _inspection_read_job is not None
                    or command["broker_id"] == dispatcher.broker_id
                    and command["epoch"] == dispatcher.epoch
                ),
                "ABORT_OTHER_COMMAND_SESSION",
            )
            receipt, sha = _authenticated_stored(state, dispatcher, command)
            _abort_require(accept_receipt(command, receipt), "ABORT_RECORDED_SDK_OR_UNCERTAIN_WORK")
            session_ids.add(loads(bytes(command["raw_bytes"]))["session_id"])
            _abort_require(
                dispatcher.paths.file("commands", command["request_id"]).read_bytes()
                == bytes(command["raw_bytes"])
                and hashlib.sha256(
                    dispatcher.paths.file("receipts", command["request_id"]).read_bytes()
                ).hexdigest()
                == sha,
                "ABORT_ORIGINAL_QUEUE_BYTES_CHANGED",
            )
            request_ids.add(command["request_id"])
            job_ids.add(command["job_id"])
            receipts.append(
                {
                    "request_id": command["request_id"],
                    "sha256": sha,
                    "command_sha256": command["command_sha256"],
                    "config_sha256": receipt["config_sha256"],
                }
            )
        epoch_chain = None
        if _inspection_read_job is None:
            _abort_require(
                len(session_ids) == 1 and all(row["session_id"] in session_ids for row in writers),
                "ABORT_OTHER_COMMAND_SESSION",
            )
        else:
            from scripts.native_driver_inspection_abort import _authenticated_job_chain

            epoch_chain = _authenticated_job_chain(
                commands, jobs, writers, dispatcher, _inspection_read_job
            )
        _abort_require(
            {p.stem for p in dispatcher.paths.commands.glob("*.json")} == request_ids
            and {
                p.name.removesuffix(".v4.json") for p in dispatcher.paths.receipts.glob("*.v4.json")
            }
            == request_ids,
            "ABORT_UNBOUND_QUEUE_HISTORY",
        )
        _abort_require(
            all(
                path.parent.parent.parent.name == instance.key
                for path in dispatcher.paths.root.glob("*/v4/commands/*.json")
            ),
            "ABORT_OTHER_QUEUE_SESSION",
        )
        _abort_require(job_ids == {row["id"] for row in job_rows}, "ABORT_UNBOUND_JOB_HISTORY")
        for table in ("permits_v4", "receipts_v4", "execution_events_v4"):
            recorded = {row[0] for row in state.execute("SELECT request_id FROM " + table)}
            _abort_require(recorded == request_ids, "ABORT_UNBOUND_EXECUTION_HISTORY:" + table)
        for row in jobs.execute("SELECT instance_key, kind, detail_json FROM ownership_events"):
            _abort_require(row["instance_key"] == instance.key, "ABORT_OTHER_OWNERSHIP_HISTORY")
            _abort_require(row["kind"] != "native_begin", "ABORT_LEGACY_NATIVE_ENTRY_HISTORY")
            detail = json.loads(row["detail_json"]) if row["detail_json"] else {}
            if (
                row["kind"] == "native_unknown"
                or row["kind"] == "native_end"
                and detail.get("outcome") == "unknown"
            ):
                _abort_require(
                    (detail.get("evidence") or {}).get("request_id") in request_ids,
                    "ABORT_UNKNOWN_WITHOUT_SIGNED_REQUEST",
                )
        return {
            "kind": proof_kind,
            "receipts": receipts,
            **({"authenticated_job_chain": epoch_chain} if epoch_chain is not None else {}),
            "instance": instance.to_dict(),
            "broker_instance_id": dispatcher.broker_id,
            "broker_epoch": dispatcher.epoch,
            "document_trust": owner["document_trust"],
            "document_reason": owner["document_reason"],
            "job_outcomes_preserved": True,
        }


class _AbortScope:
    def __init__(self, run_root, run_id, dispatcher, ownership, guard):
        self.run_root, self.run_id = run_root, run_id
        self.dispatcher, self.ownership, self.guard = dispatcher, ownership, guard

    def anchors(self):
        return _abort_anchors(self.run_root, self.run_id, self.dispatcher, self.ownership)

    def work_proof(self):
        return _abort_no_recorded_work(self.dispatcher, self.ownership)

    def match_current_process(self, launch, observed):
        require_process_match(launch, observed)

    def close_target(self):
        return self.launch

    def recheck(self, *, exited=False):
        import psutil

        from marvd_mcp.broker import no_entry_settlement
        from marvd_mcp.shared.bootstrap import observe_process_identity

        _abort_require(self.guard.held, "ABORT_GUARD_NOT_HELD")
        launch, install, anchors = self.anchors()
        self.launch, self.install = launch, install
        if exited:
            _abort_require(not psutil.pid_exists(launch["pid"]), "ABORT_PROCESS_STILL_PRESENT")
        else:
            self.match_current_process(launch, observe_process_identity(launch["pid"]))
        proof = self.work_proof()
        _abort_require(
            all(
                row["config_sha256"] == anchors["original_config_sha256"]
                for row in proof["receipts"]
            ),
            "ABORT_COMMAND_DEPLOYMENT_CONFIG_MISMATCH",
        )
        proof.update(anchors)
        proof["recovery_code"] = {
            Path(path).name: hashlib.sha256(Path(path).read_bytes()).hexdigest()
            for path in (
                __file__,
                no_entry_settlement.__file__,
                *getattr(self, "additional_code_paths", ()),
            )
        }
        self.launch, self.install = launch, install
        return proof


@contextmanager
def authenticated_no_recorded_work_scope(*, run_root, run_id, dispatcher, ownership, exited=False):
    """Own one actual InstanceGuard across proof, shutdown, close or inverse rollback.

    Exited mode checks actual OS absence; it is not a caller declaration of closure.
    Never nest this context inside another InstanceGuard. Generic settled_scope is unchanged.
    """
    from marvd_mcp.shared.fence import InstanceGuard

    guard = InstanceGuard.for_instance(dispatcher.paths.instance.to_dict(), timeout_ms=0)
    _abort_require(guard.acquire().acquired, "ABORT_NATIVE_GUARD_BUSY")
    scope = _AbortScope(run_root, run_id, dispatcher, ownership, guard)
    try:
        scope.recheck(exited=exited)
        yield scope
    finally:
        guard.release()


def validate_broker_process_identity(expected, observed):
    """Exact original kernel identity, including executable path; PID reuse is a refusal."""
    for key in ("pid", "process_created_at", "executable_identity", "executable_path"):
        _abort_require(
            expected.get(key) is not None and observed.get(key) == expected[key],
            "ORIGINAL_BROKER_PROCESS_IDENTITY_CHANGED:" + key,
        )


def capture_original_broker_processes(record):
    """Retain original service/launcher Process objects before ordinary shutdown."""
    import psutil

    from marvd_mcp.shared.bootstrap import observe_process_identity

    captured = {}
    for role, key in (("service", "process"), ("launcher", "launcher_process")):
        expected = record[key]
        if not psutil.pid_exists(expected["pid"]):
            captured[role] = None
            continue
        validate_broker_process_identity(expected, observe_process_identity(expected["pid"]))
        process = psutil.Process(expected["pid"])
        validate_broker_process_identity(expected, observe_process_identity(expected["pid"]))
        captured[role] = process
    return captured


def require_original_broker_exited(root, record, *, processes=None, timeout=0.0):
    """Actual OS exit of BOTH recorded processes, then auxiliary discovery checks.

    No kill/terminate, no autostart, no PID-only adoption. Observation failures and
    reused PIDs fail closed. A missing descriptor never substitutes for process exit.
    """
    import psutil

    from marvd_mcp.broker.client import BrokerClient
    from marvd_mcp.shared.bootstrap import observe_process_identity

    _abort_require(
        Path(record["authority_root"]).resolve() == Path(root).resolve(),
        "ORIGINAL_BROKER_ROOT_CHANGED",
    )
    deadline = time.monotonic() + timeout
    exits = {}
    for role, key in (("service", "process"), ("launcher", "launcher_process")):
        expected = record[key]
        if psutil.pid_exists(expected["pid"]):
            validate_broker_process_identity(expected, observe_process_identity(expected["pid"]))
            process = (processes or {}).get(role)
            _abort_require(
                process is not None and process.pid == expected["pid"],
                "ORIGINAL_BROKER_PROCESS_STILL_ALIVE:" + role,
            )
            try:
                process.wait(timeout=max(0.0, deadline - time.monotonic()))
            except psutil.TimeoutExpired:
                raise ValueError("ORIGINAL_BROKER_PROCESS_DID_NOT_EXIT:" + role) from None
        _abort_require(
            not psutil.pid_exists(expected["pid"]), "ORIGINAL_BROKER_PROCESS_STILL_PRESENT:" + role
        )
        exits[role] = {"identity": dict(expected), "exited": True, "basis": "os_process_absence"}
    broker = BrokerClient(Path(root))
    descriptor = broker.descriptor()
    _abort_require(
        broker.live() is None and (not descriptor or not psutil.pid_exists(descriptor["pid"])),
        "ABORT_BROKER_RESTARTED_OR_UNCERTAIN",
    )
    if descriptor is not None:
        _abort_require(
            all(
                descriptor.get(k) == record["service"].get(k)
                for k in ("pid", "instance_id", "epoch", "root")
            ),
            "ORIGINAL_BROKER_DESCRIPTOR_CHANGED",
        )
    return exits


def shutdown_original_broker(run_root, run_id):
    """Use the existing acquisition lineage and normal client shutdown, then wait."""
    from scripts.native_driver_broker import ServiceAcquisition

    acquisition = ServiceAcquisition(run_root, run_id)
    original = acquisition.recorded()
    _abort_require(original is not None, "ORIGINAL_BROKER_ACQUISITION_REQUIRED")
    owners = acquisition.cleanup_owners()
    processes = capture_original_broker_processes(original)
    result = shutdown_run_broker(acquisition.root, owners)
    exits = require_original_broker_exited(
        acquisition.root, original, processes=processes, timeout=15.0
    )
    _abort_require(acquisition.recorded() == original, "ORIGINAL_BROKER_ACQUISITION_CHANGED")
    return {**result, "original_acquisition": original, "process_exits": exits}


def _require_broker_absent(root, original_record=None):
    """With lineage, prove OS exit; without it, retain legacy discovery-only behavior.

    The root-only branch is NOT proof of original service/launcher exit. Existing
    adapters retain that limitation; owned-readonly close/rollback must supply lineage.
    """
    if original_record is not None:
        return require_original_broker_exited(root, original_record)
    import psutil

    from marvd_mcp.broker.client import BrokerClient

    broker = BrokerClient(Path(root))
    descriptor = broker.descriptor()
    _abort_require(
        broker.live() is None and (not descriptor or not psutil.pid_exists(descriptor["pid"])),
        "ABORT_BROKER_RESTARTED_OR_UNCERTAIN",
    )


def _abort_receipt(run_root, run_id, stage, payload):
    try:
        from .native_driver_support import write_attempt
    except ImportError:
        from native_driver_support import write_attempt
    path = write_attempt(Path(run_root), run_id, stage, payload)
    return {**payload, "receipt_path": str(path)}


def abort_no_recorded_work(*, run_root, run_id, dispatcher, ownership):
    """Normal owned WM_CLOSE only; prompt/timeout preserves process and registration.

    Uses only the driver's modal-aware normal-close callback. No save, discard, terminate,
    kill or registration rollback occurs here. Rollback needs a fresh exited-mode proof.
    """
    return _execute_abort(
        run_root=run_root,
        run_id=run_id,
        dispatcher=dispatcher,
        ownership=ownership,
        scope_factory=authenticated_no_recorded_work_scope,
        stage="abort-no-recorded-work",
        success_status="aborted_no_recorded_work",
    )


def _execute_abort(
    *, run_root, run_id, dispatcher, ownership, scope_factory, stage, success_status
):
    import psutil

    try:
        from .native_driver_support import latest_attempt
    except ImportError:
        from native_driver_support import latest_attempt
    from scripts.run_native_host_cases import _abort_close_owned_main_window

    broker, md = {"status": "preserved"}, {"closed": False, "window_close_posted": False}
    try:
        with scope_factory(
            run_root=run_root, run_id=run_id, dispatcher=dispatcher, ownership=ownership
        ) as scope:
            original_record = None
            if getattr(scope, "requires_original_broker_exit", False):
                broker = shutdown_original_broker(run_root, run_id)
                original_record = broker["original_acquisition"]
            else:
                # Preserve legacy owner discovery and normal shutdown; no OS-exit claim.
                owner_ids = []
                for source_stage, key in (
                    ("read", "broker"),
                    ("stdio-submitter", "broker_identity"),
                    ("rw-052-late-receipt", "restarted"),
                ):
                    try:
                        record = json.loads(
                            latest_attempt(Path(run_root), run_id, source_stage).read_bytes()
                        )
                    except FileNotFoundError:
                        continue
                    owner = record.get(key)
                    if isinstance(owner, dict):
                        owner_ids.append(owner)
                broker = shutdown_run_broker(scope.install["authority_root"], owner_ids)
            _require_broker_absent(scope.install["authority_root"], original_record)
            proof = scope.recheck()
            process = psutil.Process(scope.launch["pid"])
            hwnd = _abort_close_owned_main_window(scope.close_target())
            _abort_require(hwnd is not None, "ABORT_OWNED_WINDOW_NOT_FOUND")
            md.update(window_close_posted=True, wm_close_hwnd=hwnd)
            try:
                process.wait(timeout=15.0)
            except psutil.TimeoutExpired:
                raise ValueError("ABORT_PROMPT_OR_PROCESS_DID_NOT_EXIT") from None
            proof = scope.recheck(exited=True)
            _require_broker_absent(scope.install["authority_root"], original_record)
            md["closed"] = True
            payload = {
                "status": success_status,
                "broker": broker,
                "md": md,
                "proof": proof,
                "registration_retained": True,
                "document_trust_unchanged": True,
            }
    except Exception as error:
        payload = {
            "status": "residual",
            "reason_code": str(error),
            "error_type": type(error).__name__,
            "broker": broker,
            "md": md,
            "registration_retained": True,
            "document_trust_unchanged": True,
        }
    return _abort_receipt(run_root, run_id, stage, payload)


def rollback_aborted_no_recorded_work(
    *, run_root, run_id, dispatcher, ownership, private_root, settings_path
):
    """Reprove the same narrow scope after actual exit, then invert only our plugin delta."""
    try:
        from .native_driver_installation import rollback_registration
        from .native_driver_support import latest_attempt
    except ImportError:
        from native_driver_installation import rollback_registration
        from native_driver_support import latest_attempt
    started = False
    try:
        previous = json.loads(
            latest_attempt(Path(run_root), run_id, "abort-no-recorded-work").read_bytes()
        )
        _abort_require(
            previous.get("status") == "aborted_no_recorded_work",
            "ABORT_NORMAL_EXIT_RECEIPT_REQUIRED",
        )
        with authenticated_no_recorded_work_scope(
            run_root=run_root,
            run_id=run_id,
            dispatcher=dispatcher,
            ownership=ownership,
            exited=True,
        ) as scope:
            _require_broker_absent(scope.install["authority_root"])
            proof = scope.recheck(exited=True)
            started = True
            result = rollback_registration(
                scope.install, run_id=run_id, private_root=private_root, settings_path=settings_path
            )
            payload = {**result, "abort_proof": proof, "document_trust_unchanged": True}
    except Exception as error:
        payload = {
            "status": "residual",
            "reason_code": str(error),
            "error_type": type(error).__name__,
            "candidate_entry_retained": None if started else True,
            "md_close_attempted": False,
        }
    return _abort_receipt(run_root, run_id, "rollback-aborted-no-recorded-work", payload)


def _owned_readonly_history(dispatcher, ownership, install):
    """All recorded history, not a caller-selected request list or a job-count exception.

    Legacy v3 has no signed owner/epoch/permit fence. Any such history is therefore
    rejected, not treated as no-entry. The v4 path admits arbitrarily many completed
    read jobs/logical sessions, and plugin sessions of the same physical process,
    only within the exact current publisher/epoch. No database writes occur here.
    """
    from types import SimpleNamespace

    from marvd_mcp.broker.no_entry_settlement import _authenticated_stored
    from marvd_mcp.ipc_v4 import CommandPaths
    from marvd_mcp.shared.codec import digest, loads
    from marvd_mcp.shared.config_codec import compute_config_digest, load_bridge_config
    from marvd_mcp.shared.protocol import InstanceIdentity, timestamp

    require = _abort_require
    identity = dispatcher.paths.instance
    bindings = loads((Path(install["bundle_root"]) / "native_bindings.json").read_bytes())
    config = load_bridge_config(install["sidecar_path"])
    config_hash = compute_config_digest(config)
    with (
        sqlite3.connect(
            Path(dispatcher.execution.database.path).resolve().as_uri() + "?mode=ro", uri=True
        ) as db,
        sqlite3.connect(
            Path(ownership.store.path).resolve().as_uri() + "?mode=ro", uri=True
        ) as jobs,
    ):
        db.row_factory = jobs.row_factory = sqlite3.Row
        db.execute("BEGIN")
        jobs.execute("BEGIN")
        # Inspect both wire histories. Absence is not a positive no-entry proof.
        for table in ("requests", "actions", "journal", "recovery_decisions", "retired_instances"):
            require(
                db.execute("SELECT COUNT(*) FROM " + table).fetchone()[0] == 0,
                "READONLY_LEGACY_OWNER_PERMIT_BINDING_UNAVAILABLE:" + table,
            )
        require(
            jobs.execute("SELECT COUNT(*) FROM permits").fetchone()[0] == 0,
            "READONLY_LEGACY_PERMIT_BINDING_UNAVAILABLE",
        )
        commands = db.execute("SELECT * FROM commands_v4 ORDER BY rowid").fetchall()
        require(bool(commands), "READONLY_AUTHENTICATED_HISTORY_REQUIRED")
        job_rows = {r["id"]: dict(r) for r in jobs.execute("SELECT * FROM jobs")}
        require(
            job_rows and all(r["state"] == "completed" for r in job_rows.values()),
            "READONLY_COMPLETED_JOBS_REQUIRED",
        )
        receipts, sessions, instances, expected_files = [], {}, {}, set()
        for command in commands:
            wire = loads(bytes(command["raw_bytes"]))
            instance = InstanceIdentity.from_mapping(wire["instance"])
            require(
                all(
                    instance.to_dict()[k] == identity.to_dict()[k]
                    for k in ("pid", "process_created_at", "executable_identity")
                ),
                "READONLY_OTHER_PHYSICAL_INSTANCE",
            )
            require(
                command["broker_id"] == dispatcher.broker_id
                and command["epoch"] == dispatcher.epoch,
                "READONLY_OTHER_OWNER_EPOCH",
            )
            paths = CommandPaths(dispatcher.paths.root, instance)
            client = SimpleNamespace(
                paths=paths,
                secret=dispatcher.secret,
                authority_root=dispatcher.authority_root,
                accepted_versions=dispatcher.accepted_versions,
            )
            receipt, receipt_hash = _authenticated_stored(db, client, command)
            op = wire["operation"]
            binding = bindings.get(op["capability_id"], {})
            require(
                binding.get("contract_sha256")
                == digest({k: v for k, v in binding.items() if k != "contract_sha256"})
                and receipt["contract_sha256"] == binding.get("contract_sha256")
                and receipt["config_sha256"] == config_hash
                and binding.get("profile_id") == config["profile_id"]
                and bool(binding.get("runtime_fingerprint"))
                and all(op[k] == binding.get(k) for k in ("kind", "module", "function", "workflow"))
                and binding.get("effects") == ["scene_read"]
                and binding.get("paths") == []
                and binding.get("return_rule") == "GetterValue"
                and binding.get("required_postconditions") == []
                and not binding.get("invalidates_topology"),
                "READONLY_ORIGINAL_BINDING_REQUIRED",
            )
            result = receipt["operation_result"]
            require(
                receipt["native_entry_state"] == "returned"
                and receipt["return_kind"] == "synchronous"
                and receipt["transport_state"] == "responded"
                and receipt["api_outcome"] == "success"
                and receipt["effect_state"] == "none"
                and receipt["postcondition_state"] == "not_applicable"
                and result.get("native_started") is True
                and result.get("evidence_origin") == "md_native"
                and receipt["artifacts"] == []
                and result.get("artifacts") == [],
                "READONLY_AUTHENTICATED_RETURN_REQUIRED",
            )
            permit = db.execute(
                "SELECT * FROM permits_v4 WHERE request_id=?", (command["request_id"],)
            ).fetchone()
            fence = wire["fence"]
            require(
                permit["state"] == "entered"
                and permit["entered_at"] is not None
                and permit["grant_hash"] == command["policy_hash"] == fence["policy_grant_sha256"]
                and permit["document_generation"]
                == command["document_generation"]
                == fence["document_generation"]
                and command["document_id"] == wire["document_id"]
                and permit["expires_at"] == timestamp(wire["deadline_at"]),
                "READONLY_PERMIT_SCOPE_CHANGED",
            )
            job = job_rows.get(command["job_id"])
            require(job is not None, "READONLY_COMMAND_JOB_MISSING")
            request = loads(job["request_json"])
            require(
                request.get("deployment") == install["deployment_path"]
                and request.get("pid") == identity.pid
                and job["created_at"]
                <= command["created_at"]
                <= permit["entered_at"]
                <= command["updated_at"]
                <= job["updated_at"],
                "READONLY_JOB_DEPLOYMENT_OR_TIME_MISMATCH",
            )
            command_file, receipt_file = (
                paths.file("commands", command["request_id"]),
                paths.file("receipts", command["request_id"]),
            )
            require(
                command_file.read_bytes() == bytes(command["raw_bytes"])
                and hashlib.sha256(receipt_file.read_bytes()).hexdigest() == receipt_hash,
                "READONLY_ORIGINAL_QUEUE_BYTES_CHANGED",
            )
            expected_files.update((command_file.resolve(), receipt_file.resolve()))
            marker = paths.file("markers", command["request_id"])
            # Entry markers are diagnostics; authority comes from authenticated fence/receipt.
            if marker.exists():
                expected_files.add(marker.resolve())
            instances[instance.key] = instance.to_dict()
            sessions.setdefault(instance.key, set()).add(wire["session_id"])
            receipts.append(
                {
                    "request_id": command["request_id"],
                    "sha256": receipt_hash,
                    "command_sha256": command["command_sha256"],
                    "config_sha256": receipt["config_sha256"],
                    "job_id": command["job_id"],
                    "instance_key": instance.key,
                    "session_id": wire["session_id"],
                    "permit_id": command["permit_id"],
                }
            )
        require(identity.key in instances, "READONLY_CURRENT_SESSION_HISTORY_REQUIRED")
        ids = {r["request_id"] for r in receipts}
        require({r["job_id"] for r in receipts} == set(job_rows), "READONLY_UNBOUND_JOB_HISTORY")
        for table in ("permits_v4", "receipts_v4", "execution_events_v4"):
            require(
                {r[0] for r in db.execute("SELECT request_id FROM " + table)} == ids,
                "READONLY_UNBOUND_EXECUTION_HISTORY:" + table,
            )
        owners = [dict(r) for r in jobs.execute("SELECT * FROM ownership")]
        require(
            {r["instance_key"] for r in owners} == set(instances),
            "READONLY_OWNERSHIP_HISTORY_MISMATCH",
        )
        require(
            all(
                r["native_state"] == "idle"
                and r["native_job_id"] is None
                and r["native_step_id"] is None
                and r["workflow_job_id"] is None
                and r["broker_instance_id"] == dispatcher.broker_id
                and r["leadership_epoch"] == dispatcher.epoch
                for r in owners
            ),
            "READONLY_OWNER_NOT_QUIESCENT",
        )
        for writer in db.execute("SELECT * FROM writers"):
            require(
                writer["instance_key"] in instances
                and loads(writer["identity"]) == instances[writer["instance_key"]]
                and writer["session_id"] in sessions[writer["instance_key"]]
                and writer["recovery_required"] == 0,
                "READONLY_UNBOUND_WRITER",
            )
        for event in jobs.execute("SELECT * FROM ownership_events"):
            require(event["instance_key"] in instances, "READONLY_OTHER_OWNERSHIP_HISTORY")
            detail = loads(event["detail_json"]) if event["detail_json"] else {}
            require(
                event["kind"] not in {"native_begin", "native_unknown"}
                and not (event["kind"] == "native_end" and detail.get("outcome") != "completed"),
                "READONLY_LEGACY_OR_UNKNOWN_NATIVE_HISTORY",
            )
            if event["kind"] == "native_enter_v4":
                require(
                    any(
                        r["instance_key"] == event["instance_key"]
                        and r["permit_id"] == detail.get("permit_id")
                        and r["job_id"] == detail.get("job_id")
                        and r["command_sha256"] == detail.get("command_sha256")
                        for r in receipts
                    ),
                    "READONLY_UNBOUND_NATIVE_ENTRY",
                )
            if event["kind"] == "leadership_claimed":
                require(
                    detail.get("epoch") == dispatcher.epoch
                    and detail.get("broker_instance_id") == dispatcher.broker_id
                    and detail.get("recovery") is None,
                    "READONLY_OWNER_HISTORY_CHANGED",
                )
        files = list(dispatcher.paths.root.rglob("*"))
        require(
            not any(p.is_symlink() for p in files)
            and {p.resolve() for p in files if p.is_file()} == expected_files,
            "READONLY_UNBOUND_QUEUE_HISTORY",
        )
        return {
            "kind": "authenticated_owned_readonly_close_only",
            "receipts": receipts,
            "instances": instances,
            "ownership": owners,
            "jobs": [{"job_id": k, "state": v["state"]} for k, v in sorted(job_rows.items())],
            "broker_instance_id": dispatcher.broker_id,
            "broker_epoch": dispatcher.epoch,
            "document_trust_unchanged": True,
            "job_outcomes_preserved": True,
            "restored": False,
            "trusted_document_proof": False,
        }


class _OwnedReadonlyScope(_AbortScope):
    requires_original_broker_exit = True

    def anchors(self):
        from scripts.native_driver_installation import validate_candidate_preflight
        from scripts.native_driver_support import latest_attempt

        launch, install, anchors = super().anchors()
        root = Path(self.run_root)
        preflight_path = latest_attempt(root, self.run_id, "preflight")
        binding_path = latest_attempt(root, self.run_id, "prelaunch")
        binding = json.loads(binding_path.read_bytes())
        _abort_require(
            binding.get("run_id") == self.run_id
            and binding.get("stage") == "prelaunch"
            and binding["candidate_id"] == launch["candidate_id"]
            and binding["preflight_ref"]
            == json.loads((root / "stages/preflight/latest.json").read_bytes())
            and binding["install_ref"]
            == json.loads((root / "stages/install/latest.json").read_bytes()),
            "READONLY_PRELAUNCH_BINDING_CHANGED",
        )
        preflight = json.loads(preflight_path.read_bytes())
        # Driver deployment_destination is the run's private root, not deployment.json.
        validate_candidate_preflight(
            preflight,
            run_id=self.run_id,
            md_executable=binding["md_executable"],
            md_exe_sha256=binding["md_exe_sha256"],
            candidate_snapshot=binding["candidate_snapshot"],
            deployment_destination=root.parent.parent / "private" / self.run_id,
            launch=launch,
        )
        anchors.update(
            preflight_sha256=hashlib.sha256(preflight_path.read_bytes()).hexdigest(),
            prelaunch_sha256=hashlib.sha256(binding_path.read_bytes()).hexdigest(),
        )
        return launch, install, anchors

    def work_proof(self):
        from marvd_mcp.shared.codec import digest

        proof = _owned_readonly_history(self.dispatcher, self.ownership, self.install)
        fingerprint = digest(proof)
        _abort_require(
            getattr(self, "history_fingerprint", fingerprint) == fingerprint,
            "READONLY_HISTORY_CHANGED_DURING_CLOSE",
        )
        self.history_fingerprint = fingerprint
        return proof

    def broker_owners(self):
        from scripts.native_driver_broker import ServiceAcquisition

        owners = ServiceAcquisition(self.run_root, self.run_id).cleanup_owners()
        _abort_require(bool(owners), "READONLY_ORIGINAL_SERVICE_LINEAGE_REQUIRED")
        return owners


@contextmanager
def owned_readonly_scope(*, run_root, run_id, dispatcher, ownership, exited=False):
    """Close-only authority under the ordinary physical guard; never restores trust."""
    from marvd_mcp.shared.fence import InstanceGuard

    guard = InstanceGuard.for_instance(dispatcher.paths.instance.to_dict(), timeout_ms=0)
    admission = guard.acquire()
    _abort_require(admission.acquired, "READONLY_NATIVE_GUARD_BUSY")
    try:
        _abort_require(not admission.abandoned, "READONLY_NATIVE_GUARD_ABANDONED")
        scope = _OwnedReadonlyScope(Path(run_root), run_id, dispatcher, ownership, guard)
        scope.recheck(exited=exited)
        scope.broker_owners()
        yield scope
    finally:
        guard.release()


def close_owned_readonly(*, run_root, run_id, dispatcher, ownership):
    """Ordinary modal-aware WM_CLOSE and original broker shutdown, with registration retained."""
    return _execute_abort(
        run_root=run_root,
        run_id=run_id,
        dispatcher=dispatcher,
        ownership=ownership,
        scope_factory=owned_readonly_scope,
        stage="close-owned-readonly",
        success_status="closed_owned_readonly",
    )
