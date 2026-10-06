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
        "responses": 0, "history": 0, "stale_queue": 0, "pumps": 0
    }
