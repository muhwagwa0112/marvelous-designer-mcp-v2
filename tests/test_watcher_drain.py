"""Watcher drain decision and pending-request scan (R5 automation, opt-in)."""

import json
import sys
from pathlib import Path
from uuid import uuid4

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from scripts.md_v3_autostart import pending_requests_for_pid, should_drain  # noqa: E402


def inbox(state_root: Path, *, pid: int, name: str | None = None, payload=None) -> Path:
    path = state_root / "queue" / str(uuid4()) / "inbox" / f"{name or uuid4()}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(
        payload
        if payload is not None
        else json.dumps({"instance": {"pid": pid, "plugin_session_nonce": str(uuid4())}}).encode(
            "utf-8"
        )
    )
    return path


def test_pending_scan_matches_only_this_md_process(tmp_path):
    mine = inbox(tmp_path, pid=16860)
    inbox(tmp_path, pid=9999)
    broken = inbox(tmp_path, pid=16860, payload=b"not json")
    found = pending_requests_for_pid(tmp_path, 16860)
    assert found == [mine]
    assert broken not in found
    assert pending_requests_for_pid(tmp_path / "absent", 16860) == []
    assert pending_requests_for_pid(tmp_path, 1234) == []


def test_pending_scan_respects_the_scan_limit(tmp_path):
    for _ in range(5):
        inbox(tmp_path, pid=1)
    assert len(pending_requests_for_pid(tmp_path, 1, limit=2)) == 2


def test_drain_happens_once_per_window_and_only_with_work_waiting():
    assert should_drain(pending=0, now=100.0, last=None) is False
    assert should_drain(pending=1, now=100.0, last=None) is True
    assert should_drain(pending=3, now=130.0, last=100.0) is False
    assert should_drain(pending=3, now=160.0, last=100.0) is True
    assert should_drain(pending=1, now=160.0, last=100.0, window=600.0) is False
