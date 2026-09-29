"""Canonical kernel identity and signed read-only startup cleanup, with scripted OS seams."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import psutil
import pytest
import test_no_recorded_work_abort

from marvd_mcp.shared.codec import canonical_bytes, verify
from marvd_mcp.shared.protocol import signed
from scripts import native_driver_startup_read_abort as startup
from scripts import native_driver_teardown as cleanup
from scripts import run_native_host_cases as driver
from scripts.native_driver_support import latest_attempt

# Shared pytest fixtures, registered in this module under their own names.
owned = test_no_recorded_work_abort.owned


def close(owned):
    return startup.abort_readonly_startup(
        run_root=owned.root,
        run_id=owned.run_id,
        dispatcher=owned.h.client,
        ownership=owned.h.ownership,
    )


@pytest.mark.parametrize(
    "owned", [{"startup": True, "legacy": True}, {"startup": True}], indirect=True
)
def test_authenticated_initial_reads_close_without_promoting_trust_or_rewriting_launch(
    owned, monkeypatch
):
    before_job = owned.h.store.status(owned.h.job_id)
    before_owner = owned.h.ownership.state(owned.instance.key)
    assert before_job["state"] == "completed" and before_owner["document_trust"] == "unknown"
    launch_path = latest_attempt(owned.root, owned.run_id, "launch")
    original = launch_path.read_bytes()
    launch_receipt = Path(owned.launch["launch_receipt_path"])
    receipt_bytes = launch_receipt.read_bytes()
    normal = driver._abort_close_owned_main_window

    def exact_kernel_target(target):
        assert target["creation_time"] == owned.instance.process_created_at
        assert target["identity_basis"] == "separately_corroborated_kernel_close_target"
        return normal(target)

    monkeypatch.setattr(driver, "_abort_close_owned_main_window", exact_kernel_target)
    result = close(owned)
    assert result["status"] == "aborted_readonly_startup", result
    ref = result["proof"]["identity_corroboration_ref"]
    envelope = json.loads((owned.root / ref["path"]).read_bytes())["identity_envelope"]
    assert verify(envelope, owned.secret)
    identity = envelope["context"]["identity"]
    assert identity["original_launch_creation_time"] == owned.launch["creation_time"]
    assert identity["kernel_instance"] == owned.instance.to_dict()
    if owned.launch.get("creation_time_source") is None:
        assert identity["psutil_creation_time"] == "2026-09-26T12:19:01.661386+00:00"
        assert (
            identity["kernel_instance"]["process_created_at"] == "2026-09-26T12:19:01.661385+00:00"
        )
        assert (
            datetime.fromtimestamp(float.fromhex(identity["psutil_value_hex"]), UTC).isoformat()
            == identity["psutil_creation_time"]
        )
    assert launch_path.read_bytes() == original and launch_receipt.read_bytes() == receipt_bytes
    restored = startup.rollback_aborted_readonly_startup(
        run_root=owned.root,
        run_id=owned.run_id,
        dispatcher=owned.h.client,
        ownership=owned.h.ownership,
        private_root=owned.private,
        settings_path=owned.settings,
    )
    assert restored["status"] == "rolled_back", restored
    assert owned.h.store.status(owned.h.job_id) == before_job
    assert owned.h.ownership.state(owned.instance.key) == before_owner
    assert all(not guard.held for guard in owned.guards)


@pytest.mark.parametrize("owned", [{"startup": True, "legacy": True}], indirect=True)
@pytest.mark.parametrize(
    "bad", ["psutil_one_us", "kernel_one_us", "pid", "exe", "future_kernel_marker"]
)
def test_legacy_corroboration_has_no_timestamp_tolerance_or_pid_only_fallback(
    owned, monkeypatch, bad
):
    from marvd_mcp.shared import bootstrap

    launch = dict(owned.launch)
    if bad == "psutil_one_us":
        monkeypatch.setattr(
            psutil,
            "Process",
            lambda pid: SimpleNamespace(
                create_time=lambda: datetime.fromisoformat(
                    "2026-09-26T12:19:01.661387+00:00"
                ).timestamp()
            ),
        )
    elif bad == "future_kernel_marker":
        launch["creation_time_source"] = "kernel32_GetProcessTimes"
    else:
        wrong = dict(owned.instance.to_dict())
        key, value = {
            "kernel_one_us": ("process_created_at", "2026-09-26T12:19:01.661384+00:00"),
            "pid": ("pid", owned.instance.pid + 1),
            "exe": ("executable_identity", "f" * 64),
        }[bad]
        wrong[key] = value
        monkeypatch.setattr(bootstrap, "observe_process_identity", lambda pid: wrong)
    with pytest.raises(ValueError):
        startup.corroborate_live_launch(launch, owned.instance.to_dict())
    assert owned.calls == []


@pytest.mark.parametrize("owned", [{"startup": True}], indirect=True)
def test_old_guards_stay_strict_for_successful_read_and_unknown_document(owned):
    with pytest.raises(ValueError, match="NATIVE_OWNERSHIP_EXECUTING_OR_UNKNOWN"):
        cleanup.settled_scope(owned.instance, owned.h.database.path, owned.h.store.path)
    with pytest.raises(ValueError, match="ABORT_RECORDED_SDK_OR_UNCERTAIN_WORK"):
        cleanup._abort_no_recorded_work(owned.h.client, owned.h.ownership)
    assert not owned.calls


def _replace_operation(owned, request_id, operation, *, contract=None):
    from marvd_mcp.shared.command_v4 import command_sha256

    h = owned.h
    command = json.loads(bytes(h.execution.command(request_id)["raw_bytes"]))
    command["operation"] = operation
    if contract is not None:
        command["contract_sha256"] = contract
    command = signed(command, owned.secret)
    digest = command_sha256(command)
    raw = canonical_bytes(command)
    h.paths.file("commands", request_id).write_bytes(raw)
    with h.database.transaction() as db:
        db.execute(
            "UPDATE commands_v4 SET raw_bytes=?,command_sha256=? WHERE request_id=?",
            (raw, digest, request_id),
        )
        db.execute(
            "UPDATE permits_v4 SET command_sha256=? WHERE request_id=?", (digest, request_id)
        )
        db.execute(
            "UPDATE receipts_v4 SET command_sha256=? WHERE request_id=?", (digest, request_id)
        )

    def changed(receipt):
        receipt["command_sha256"] = digest
        if contract is not None:
            receipt["contract_sha256"] = contract

    h.mutate_receipt(request_id, changed)


@pytest.mark.parametrize("owned", [{"startup": True}], indirect=True)
@pytest.mark.parametrize(
    "bad", ["write_workflow", "unknown_effect", "async", "wrong_contract", "pending_job"]
)
def test_readonly_startup_rejects_signed_write_unknown_async_or_unbound_contract(owned, bad):
    h = owned.h
    request_id = next(iter(h.results))
    command = json.loads(bytes(h.execution.command(request_id)["raw_bytes"]))
    if bad == "write_workflow":
        operation = {
            **command["operation"],
            "capability_id": "workflow.save_project",
            "workflow": "save_project",
        }
        _replace_operation(owned, request_id, operation)
    elif bad == "wrong_contract":
        _replace_operation(owned, request_id, command["operation"], contract="f" * 64)
    elif bad == "pending_job":
        h.store.submit("domain.read", {})
    else:

        def changed(receipt):
            if bad == "async":
                receipt["return_kind"] = "starts_async_job"
            else:
                receipt["effect_state"] = receipt["operation_result"]["effect_state"] = "unknown"

        h.mutate_receipt(request_id, changed)
    settings = owned.settings.read_bytes()
    result = close(owned)
    assert result["status"] == "residual", result
    assert (
        owned.calls == [] and owned.settings.read_bytes() == settings and owned.states["md_alive"]
    )


def test_discovery_and_launch_receipt_use_kernel_creation_identity(tmp_path, monkeypatch):
    from marvd_mcp.qualification import host_runner
    from marvd_mcp.shared import bootstrap

    kernel = {
        "pid": 1234,
        "process_created_at": "2026-09-26T12:19:01.661385+00:00",
        "executable_identity": "a" * 64,
        "executable_path": str(tmp_path / "MD.exe"),
    }
    process = SimpleNamespace(
        pid=1234,
        info={
            "pid": 1234,
            "name": host_runner.PROCESS_NAME,
            "exe": kernel["executable_path"],
            "create_time": datetime.fromisoformat("2026-09-26T12:19:01.661386+00:00").timestamp(),
        },
    )
    monkeypatch.setattr(psutil, "process_iter", lambda fields: [process])
    monkeypatch.setattr(bootstrap, "observe_process_identity", lambda pid: kernel)
    monkeypatch.setattr(host_runner, "observe_session_id", lambda proc: 1)
    row = host_runner.discover_host(receipt_root=tmp_path)["instances"][0]
    assert row["creation_time"] == kernel["process_created_at"]
    assert row["creation_time_source"] == host_runner.KERNEL_CREATION_TIME_SOURCE
    launch = host_runner.write_launch_receipt(
        pid=row["pid"],
        creation_time=row["creation_time"],
        exe_sha256=row["exe_sha256"],
        candidate_id="future",
        root=tmp_path,
        creation_time_source=row["creation_time_source"],
    )
    assert host_runner.select_owned_host([row], [launch])["status"] == "owned"
    assert (
        json.loads(Path(launch["receipt_path"]).read_bytes())["creation_time_source"]
        == "kernel32_GetProcessTimes"
    )


@pytest.mark.parametrize("owned", [{"startup": True, "legacy": True}], indirect=True)
def test_prompt_retains_process_and_registration_for_readonly_legacy_startup(owned):
    owned.states["prompt"] = True
    before = owned.settings.read_bytes()
    result = close(owned)
    assert (
        result["status"] == "residual"
        and result["reason_code"] == "ABORT_PROMPT_OR_PROCESS_DID_NOT_EXIT"
    )
    assert owned.states["md_alive"] and owned.settings.read_bytes() == before
