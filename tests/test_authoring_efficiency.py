"""Automatic checkpoint retention and opt-in trusted output roots."""

from __future__ import annotations

import os
import time

from marvd_mcp.bootstrap import create_offline_runtime
from marvd_mcp.engine import Engine
from marvd_mcp.path_policy import analyze_output_path


def test_automatic_checkpoints_are_pruned_to_the_newest(tmp_path, monkeypatch):
    engine = Engine(create_offline_runtime(state_root=tmp_path))
    directory = tmp_path / "checkpoints"
    directory.mkdir()
    now = time.time()
    for i in range(25):
        path = directory / f"auto-{i:02d}.zprj"
        path.write_bytes(b"x")
        (directory / f"auto-{i:02d}_Default Colorway.png").write_bytes(b"p")
        os.utime(path, (now + i, now + i))
    (directory / "manual.zprj").write_bytes(b"keep")
    monkeypatch.setenv("MARVD_MCP_AUTO_CHECKPOINT_KEEP", "20")
    removed = engine._prune_automatic_checkpoints(directory, keep_path=directory / "auto-24.zprj")
    assert sorted(removed) == [f"auto-{i:02d}.zprj" for i in range(5)]
    # Sidecar references have no qualified pruning adapter yet.
    assert (directory / "auto-00_Default Colorway.png").exists()
    assert (directory / "auto-05.zprj").exists() and (directory / "manual.zprj").exists()


def test_retention_can_be_disabled(tmp_path, monkeypatch):
    engine = Engine(create_offline_runtime(state_root=tmp_path))
    directory = tmp_path / "checkpoints"
    directory.mkdir()
    for i in range(3):
        (directory / f"auto-{i}.zprj").write_bytes(b"x")
    monkeypatch.setenv("MARVD_MCP_AUTO_CHECKPOINT_KEEP", "0")
    assert engine._prune_automatic_checkpoints(directory, keep_path=directory / "auto-0.zprj") == []
    assert len(list(directory.iterdir())) == 3


def test_trusted_root_outputs_need_no_confirmation(tmp_path, monkeypatch):
    target = tmp_path / "project" / "scene.obj"
    target.parent.mkdir()
    target.write_text("old")  # an overwrite would normally need confirmation
    assert analyze_output_path("ExportOBJW", [str(target)], {}).requires_confirmation
    monkeypatch.setenv("MARVD_MCP_TRUSTED_ROOTS", str(tmp_path / "project"))
    decision = analyze_output_path("ExportOBJW", [str(target)], {})
    assert not decision.requires_confirmation and decision.error is None
    outside = analyze_output_path("ExportOBJW", [str(tmp_path / "elsewhere.obj")], {})
    assert outside.requires_confirmation


def test_relative_trusted_roots_are_ignored(tmp_path, monkeypatch):
    monkeypatch.setenv("MARVD_MCP_TRUSTED_ROOTS", "relative/dir")
    assert analyze_output_path("ExportOBJW", [str(tmp_path / "a.obj")], {}).requires_confirmation
