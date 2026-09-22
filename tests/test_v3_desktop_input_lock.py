"""AC-084: the per-user desktop input lock serialises mouse input across instances.

The measurement is a real cross-process one: every child asks the production
marvd_mcp.ui_worker.desktop_input_lock helper for the lock, writes the interval it held plus the
click it performed while holding it, and the test checks the intervals never overlap, that no click
happens outside the holder's own interval, and that a child whose timeout expires before the holder
releases performs no click at all.
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from marvd_mcp import ui_worker

REPO = Path(__file__).resolve().parents[1]
CHILD_SCRIPT = """\
import json, sys, time
from pathlib import Path
from marvd_mcp import ui_worker

journal, label, hold, timeout, mode = (Path(sys.argv[1]), sys.argv[2], float(sys.argv[3]),
                                       float(sys.argv[4]), sys.argv[5])

def note(event, **extra):
    with journal.open("a", encoding="utf-8") as stream:
        print(json.dumps({"event": event, "label": label, "time": time.time(), **extra}),
              file=stream, flush=True)

if mode == "private":
    from marvd_mcp.lock import InterProcessLock
    lock = lambda: InterProcessLock("desktop-input", timeout=timeout,
                                    directory=journal.parent / ("private-" + label))
else:
    lock = lambda: ui_worker.desktop_input_lock(timeout)

note("start")
try:
    with lock():
        note("enter")
        time.sleep(hold)
        note("click")   # stands for target.click_input(), which only runs while the lock is held
except TimeoutError as error:
    note("timeout", error=str(error))
    raise SystemExit(3)
note("exit")
"""


def _observations(journal: Path) -> list[dict]:
    return [json.loads(line) for line in journal.read_text(encoding="utf-8").splitlines() if line]


def _events(observed: list[dict], label: str, event: str) -> list[dict]:
    return [row for row in observed if row["label"] == label and row["event"] == event]


def _spawn(journal: Path, label: str, hold: float, timeout: float,
           mode: str = "production") -> subprocess.Popen:
    environment = dict(os.environ, PYTHONPATH=str(REPO / "src"))
    return subprocess.Popen([sys.executable, "-c", CHILD_SCRIPT, str(journal), label,
                             str(hold), str(timeout), mode], cwd=str(REPO), env=environment,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def test_two_instances_serialise_mouse_input_on_the_production_lock(tmp_path):
    journal = tmp_path / "intervals.jsonl"
    assert Path(ui_worker.DESKTOP_INPUT_LOCK_DIRECTORY).name == "marvd-mcp-desktop-input"
    holder = _spawn(journal, "holder", hold=0.5, timeout=5.0)
    time.sleep(0.15)
    waiter = _spawn(journal, "waiter", hold=0.1, timeout=5.0)
    short = _spawn(journal, "short-timeout", hold=0.1, timeout=0.05)
    codes = []
    for child in (holder, waiter, short):
        _, err = child.communicate(timeout=30)
        codes.append(child.returncode)
        assert child.returncode in {0, 3}, err
    assert codes[:2] == [0, 0]
    observed = _observations(journal)
    for label in ("holder", "waiter"):
        assert len(_events(observed, label, "enter")) == 1
        assert len(_events(observed, label, "exit")) == 1
        assert len(_events(observed, label, "click")) == 1
    intervals = {}
    for row in observed:
        if row["event"] in {"enter", "exit"}:
            intervals.setdefault(row["label"], {})[row["event"]] = row["time"]
    holder_interval, waiter_interval = intervals["holder"], intervals["waiter"]
    # Serialised, not interleaved: the waiter can only enter after the holder released.
    assert waiter_interval["enter"] >= holder_interval["exit"], observed
    assert holder_interval["enter"] < holder_interval["exit"] < waiter_interval["enter"]
    for label in ("holder", "waiter"):
        click = _events(observed, label, "click")[0]["time"]
        assert intervals[label]["enter"] <= click <= intervals[label]["exit"]
    # Serialisation stays short: the waiter waited for the holder, not for the 5s it asked for.
    assert waiter_interval["enter"] - holder_interval["enter"] < 2.0 + 0.5
    # The timed-out child must not have clicked at all (must-not-happen: click another window).
    assert _events(observed, "short-timeout", "click") == []
    assert not any(row["event"] == "enter" and row["label"] == "short-timeout" for row in observed)
    timed_out = _events(observed, "short-timeout", "timeout")
    assert len(timed_out) == 1 and ui_worker.DESKTOP_INPUT_LOCK_NAME in timed_out[0]["error"]


def test_private_locks_would_be_detected_as_interleaved(tmp_path):
    """Negative control: the same journal reports overlap when the processes do not share a lock."""
    journal = tmp_path / "private.jsonl"
    first = _spawn(journal, "first", hold=0.5, timeout=5.0, mode="private")
    time.sleep(0.15)
    second = _spawn(journal, "second", hold=0.5, timeout=5.0, mode="private")
    for child in (first, second):
        _, err = child.communicate(timeout=30)
        assert child.returncode == 0, err
    intervals = {}
    for row in _observations(journal):
        if row["event"] in {"enter", "exit"}:
            intervals.setdefault(row["label"], {})[row["event"]] = row["time"]
    assert second.returncode == 0
    assert intervals["second"]["enter"] < intervals["first"]["exit"]


def test_lock_timeout_is_capped_by_the_worker_not_by_the_caller(monkeypatch):
    """The child cannot extend its own wait: the payload timeout is a ceiling, not the value."""
    captured = {}

    class Recorder:
        def __init__(self, name, *, timeout, directory):
            captured.update(name=name, timeout=timeout, directory=Path(directory))

    monkeypatch.setattr("marvd_mcp.lock.InterProcessLock", Recorder)
    ui_worker.desktop_input_lock(30.0)
    assert captured["name"] == ui_worker.DESKTOP_INPUT_LOCK_NAME
    assert captured["directory"] == Path(ui_worker.DESKTOP_INPUT_LOCK_DIRECTORY)
    assert captured["timeout"] == ui_worker.DESKTOP_INPUT_LOCK_TIMEOUT_SECONDS
    captured.clear()
    ui_worker.desktop_input_lock(0.25)
    assert captured["timeout"] == 0.25


def test_worker_payload_rejects_timeout_above_the_cap():
    with pytest.raises(ValueError):
        ui_worker._validate_worker_payload(
            {"timeout": ui_worker.DESKTOP_INPUT_LOCK_TIMEOUT_SECONDS + 1})
