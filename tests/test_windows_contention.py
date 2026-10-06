"""Windows contention: shared job files polled while rewritten, and the foreground lock.

On Windows an open reader makes os.replace fail with PermissionError (sharing violation);
before the retry a worker lost its 'running' write and the job stayed queued forever.
"""

import threading

import pytest

from marvd_mcp.atomic import atomic_write_json, read_json
from marvd_mcp.jobs import JobStore


def test_concurrent_reader_never_breaks_writer(tmp_path):
    path = tmp_path / "job.json"
    atomic_write_json(path, {"n": 0})
    errors = []
    stop = threading.Event()

    def reader():
        while not stop.is_set():
            try:
                read_json(path)
            except Exception as error:  # pragma: no cover - failure path
                errors.append(("read", error))

    thread = threading.Thread(target=reader)
    thread.start()
    try:
        for n in range(500):
            try:
                atomic_write_json(path, {"n": n})
            except Exception as error:  # pragma: no cover - failure path
                errors.append(("write", error))
    finally:
        stop.set()
        thread.join()
    assert errors == []
    assert read_json(path) == {"n": 499}


def test_begin_records_failure_instead_of_leaving_job_queued(tmp_path, monkeypatch):
    store = JobStore(tmp_path)
    job = store.create("workflow.simulation_chunks")

    def broken_start(job_id):
        raise PermissionError(13, "sharing violation")

    monkeypatch.setattr(store, "start", broken_start)
    assert store.begin(job.id) is False
    record = store.get(job.id)
    assert record.status == "failed"
    assert record.result["reason_code"] == "JOB_START_NOT_RECORDED"


def test_focus_window_refuses_blind_input_when_foreground_is_denied(monkeypatch):
    from marvd_mcp import foreground

    class Window:
        handle = 1234

        def set_focus(self):
            raise RuntimeError("foreground lock")

    monkeypatch.setattr(foreground, "bring_to_foreground", lambda hwnd, timeout=2.0: False)
    with pytest.raises(LookupError, match="foreground"):
        foreground.focus_window(Window())
    monkeypatch.setattr(foreground, "bring_to_foreground", lambda hwnd, timeout=2.0: True)
    foreground.focus_window(Window())
