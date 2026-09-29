"""FC-053/055/056: cross-process OS lock evidence, synthetic click markers only."""

from pathlib import Path

import pytest
from support.desktop_lock_harness import run_scenario

from marvd_mcp import ui_worker


def test_two_instances_serialise_mouse_input_on_the_production_lock(tmp_path):
    assert Path(ui_worker.DESKTOP_INPUT_LOCK_DIRECTORY).name == "marvd-mcp-desktop-input"
    result = run_scenario(tmp_path / "production")
    assert result["passed"] and result["timeout_no_acquire_or_click"]
    assert result["overlap_detected"] is False


def test_private_locks_would_be_detected_as_interleaved(tmp_path):
    result = run_scenario(tmp_path / "private", private=True)
    assert result["passed"] and result["overlap_detected"]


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
            {"timeout": ui_worker.DESKTOP_INPUT_LOCK_TIMEOUT_SECONDS + 1}
        )
