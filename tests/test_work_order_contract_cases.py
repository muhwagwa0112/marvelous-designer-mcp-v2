"""Contract-level work-order cases that are not tied to a specific domain module.

AC-004: importing the engine/server must not create state, even with a different home.
AC-007: a runtime without a live bridge reports "unavailable" explicitly and never falls
        back to a scripted backend.
AC-046: resolving an instance without a pid returns exactly the single running instance.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from marvd_mcp.bootstrap import create_offline_runtime
from marvd_mcp.process import find_md_instances, select_instance


def test_ac004_import_creates_no_state_with_a_different_home(tmp_path):
    home = tmp_path / "home"
    state = tmp_path / "state"
    home.mkdir()
    state.mkdir()
    environment = {
        **os.environ,
        "HOME": str(home),
        "USERPROFILE": str(home),
        "APPDATA": str(home / "appdata"),
        "LOCALAPPDATA": str(home / "localappdata"),
        "MARVD_MCP_STATE": str(state),
    }
    code = (
        "import json, os, threading;from pathlib import Path;"
        "before = threading.active_count();"
        "import marvd_mcp.engine, marvd_mcp.server, marvd_mcp.bootstrap;"
        "context = marvd_mcp.bootstrap.create_offline_runtime(Path(os.environ['MARVD_MCP_STATE']));"
        "print(json.dumps({'mode': context.mode, 'state_root': str(context.state_root),"
        " 'threads_before': before, 'threads_after': threading.active_count()}))"
    )
    completed = subprocess.run(
        [sys.executable, "-I", "-c", code],
        cwd=tmp_path,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    payload = (
        json.loads(completed.stdout.strip().splitlines()[-1]) if completed.returncode == 0 else {}
    )
    created = sorted(
        str(path.relative_to(tmp_path)) for path in tmp_path.rglob("*") if path.is_file()
    )
    assert completed.returncode == 0, completed.stderr[-400:]
    assert payload.get("mode") == "offline" and created == []
    # AC-005: importing and constructing the offline runtime starts no worker thread either.
    assert payload.get("threads_after") == payload.get("threads_before")


def test_ac007_runtime_without_bridge_is_explicitly_unavailable(tmp_path):
    context = create_offline_runtime(tmp_path / "offline")
    assert context.mode == "offline" and context.instances() == []
    assert context.dependencies()["runtime"]["available"] is False
    for factory in (context.ui_factory, context.dispatcher_factory, context.launch):
        with pytest.raises(RuntimeError, match="LIVE_RUNTIME_UNAVAILABLE"):
            factory(1)
    assert not (tmp_path / "offline").exists()


def test_ac046_pid_none_resolves_the_single_running_instance():
    instances = find_md_instances()
    if not instances:
        pytest.skip("Marvelous Designer is not running")
    resolved = select_instance(None)
    explicit = select_instance(instances[0]["pid"])
    assert resolved == explicit
    # select_instance resolves the running MD *process*; the plugin session identity is only
    # established later by the bootstrap handshake, so this asserts the process fields.
    assert resolved["pid"] == instances[0]["pid"]
    assert Path(resolved["exe"]).is_file() and resolved["create_time"] > 0
