"""Retention: old transport records, dead-process queue files and pumps stop accumulating."""

from __future__ import annotations

import json
import os
import time
import uuid

from marvd_mcp import maintenance


def write(path, value, age_seconds=0.0):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")
    stamp = time.time() - age_seconds
    os.utime(path, (stamp, stamp))
    return path


def test_prunes_old_settled_records_and_keeps_active_and_recent(tmp_path, monkeypatch):
    monkeypatch.setattr(maintenance, "_process_alive", lambda pid, start=None: pid == 100)
    old, new, active = (str(uuid.uuid4()) for _ in range(3))
    week = 7 * 86400
    for name in ("responses", "transport_requests"):
        write(tmp_path / name / f"{old}.json", {}, week)
        write(tmp_path / name / f"{new}.json", {})
        write(tmp_path / name / f"{active}.json", {}, week)
    # Still queued for a live MD with a future deadline: never touched.
    write(
        tmp_path / "requests" / f"{active}.json",
        {"target_pid": 100, "deadline_at": "2999-01-01T00:00:00Z"},
    )
    counts = maintenance.prune_state(tmp_path)
    assert counts["responses"] == 1 and counts["history"] == 1
    for name in ("responses", "transport_requests"):
        assert not (tmp_path / name / f"{old}.json").exists()
        assert (tmp_path / name / f"{new}.json").exists()
        assert (tmp_path / name / f"{active}.json").exists()


def test_dead_process_queue_files_are_quarantined_not_deleted(tmp_path, monkeypatch):
    monkeypatch.setattr(maintenance, "_process_alive", lambda pid, start=None: pid == 100)
    dead = write(
        tmp_path / "processing" / f"{uuid.uuid4()}.json",
        {"target_pid": 7, "deadline_at": "2020-01-01T00:00:00Z"},
    )
    legacy = write(
        tmp_path / "processing" / f"{uuid.uuid4()}.json",
        {"target_pid": None, "deadline_at": "2020-01-01T00:00:00Z"},
    )
    live = write(
        tmp_path / "processing" / f"{uuid.uuid4()}.json",
        {"target_pid": 100, "deadline_at": "2020-01-01T00:00:00Z"},
    )
    counts = maintenance.prune_state(tmp_path)
    assert counts["stale_queue"] == 2 and live.exists()
    assert not dead.exists() and not legacy.exists()
    assert (tmp_path / "failed" / "stale" / f"processing-{dead.name}").exists()


def test_pumps_of_exited_processes_are_removed(tmp_path, monkeypatch):
    monkeypatch.setattr(maintenance, "_process_alive", lambda pid, start=None: pid == 100)
    write(tmp_path / "pumps" / "100.json", {"instance": {"pid": 100}})
    write(tmp_path / "pumps" / "7.json", {"instance": {"pid": 7}})
    write(tmp_path / "pumps" / "7.startup.json", {"instance": {"pid": 7}})
    assert maintenance.prune_state(tmp_path)["pumps"] == 2
    assert [p.name for p in (tmp_path / "pumps").iterdir()] == ["100.json"]


def test_missing_state_root_is_harmless(tmp_path):
    assert maintenance.prune_state(tmp_path / "absent") == {
        "responses": 0,
        "history": 0,
        "stale_queue": 0,
        "pumps": 0,
    }


def test_unknown_journal_receipt_and_checkpoint_survive_but_completed_are_pruned(
    tmp_path, monkeypatch
):
    from marvd_mcp.bootstrap import create_offline_runtime
    from marvd_mcp.broker.store import JobStore
    from marvd_mcp.engine import Engine

    broker = tmp_path / "broker"
    root = tmp_path / "runtime"
    monkeypatch.setenv("MARVD_BROKER_ROOT", str(broker))
    monkeypatch.setenv("MARVD_MCP_AUTO_CHECKPOINT_KEEP", "1")
    store = JobStore(broker)
    directory = root / "checkpoints"
    directory.mkdir(parents=True)
    unknown = directory / "authoring-unknown.zprj"
    completed = directory / "authoring-completed.zprj"
    current = directory / "auto-current.zprj"
    sidecar = directory / "authoring-completed.sidecar.json"
    week = 7 * 86400
    for path in (unknown, completed):
        path.write_bytes(b"synthetic project")
        os.utime(path, (time.time() - week, time.time() - week))
    current.write_bytes(b"current synthetic project")
    sidecar.write_text("{}", encoding="utf-8")
    for label, path, job_state, attempt_state, dispatch_state in (
        ("unknown", unknown, "unknown", "unknown", "observing"),
        ("completed", completed, "completed", "confirmed", "settled"),
    ):
        request_id = label + "-request"
        job = store.submit_intent(
            "authoring.operation",
            {"runtime_root": str(root), "plan": {"checkpoint_path": str(path)}},
            intent_id=label,
        )
        with store.connect() as connection:
            connection.execute("UPDATE jobs SET state=? WHERE id=?", (job_state, job["job_id"]))
            connection.execute(
                """INSERT INTO authoring_attempts
                (id,parent_job_id,job_id,stage_id,context_json,state,created_at)
                VALUES(?,?,?,?,?,?,?)""",
                (
                    label + "-attempt",
                    job["job_id"],
                    job["job_id"],
                    "stage",
                    json.dumps({"checkpoint_id": str(path)}),
                    attempt_state,
                    time.time() - week,
                ),
            )
            connection.execute(
                """INSERT INTO authoring_dispatches
                (id,attempt_id,request_id,request_sha256,envelope_json,state,prepared_at)
                VALUES(?,?,?,?,?,?,?)""",
                (
                    label + "-dispatch",
                    label + "-attempt",
                    request_id,
                    "a" * 64,
                    json.dumps({"request_id": request_id}),
                    dispatch_state,
                    time.time() - week,
                ),
            )
        for name in ("responses", "transport_requests"):
            write(
                root / name / f"{request_id}.json",
                {"status": "unknown_outcome" if label == "unknown" else "ok"},
                week,
            )
    # An active job belonging to another runtime cannot pin this runtime's old output.
    store.submit_intent(
        "authoring.operation",
        {
            "runtime_root": str(tmp_path / "other-runtime"),
            "plan": {"checkpoint_path": str(completed)},
        },
        intent_id="other-runtime",
    )
    assert not (root / "transport_pending").exists()
    database_stamp = store.path.stat().st_mtime_ns
    result = maintenance.prune_state(root)
    engine = Engine(create_offline_runtime(state_root=root))
    removed = engine._prune_automatic_checkpoints(directory, keep_path=current)
    assert result["responses"] == result["history"] == 1
    for name in ("responses", "transport_requests"):
        assert (root / name / "unknown-request.json").is_file()
        assert not (root / name / "completed-request.json").exists()
    assert unknown.is_file() and not completed.exists() and sidecar.is_file()
    assert removed == [completed.name]
    assert store.path.stat().st_mtime_ns == database_stamp
    # A failed read cannot authorize deleting any remaining recovery evidence.
    store.path.write_bytes(b"unreadable synthetic database")
    extra = write(root / "responses" / "old-extra.json", {}, week)
    assert maintenance.prune_state(root)["responses"] == 0 and extra.is_file()
    assert engine._prune_automatic_checkpoints(directory, keep_path=current) == []
    assert unknown.is_file()
