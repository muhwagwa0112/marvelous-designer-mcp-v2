"""Broker control plane: durable jobs, cancel semantics and MD-free status (R1 / LR10 shape)."""

import json
import sys

import pytest

from marvd_mcp import cli
from marvd_mcp.broker import JobStore, control


def test_submit_is_durable_across_store_instances(tmp_path):
    store = JobStore(tmp_path)
    submitted = store.submit("domain.recipe", {"profile_id": "outline_recipe"})
    assert submitted["state"] == "queued" and submitted["cancel_requested"] is False
    reopened = JobStore(tmp_path)
    status = reopened.status(submitted["job_id"])
    assert status["state"] == "queued"
    kinds = [row["kind"] for row in reopened.events(submitted["job_id"])]
    assert kinds == ["submitted"]


def test_cancel_is_durable_and_idempotent(tmp_path):
    store = JobStore(tmp_path)
    job = store.submit("domain.recipe", {})
    first = store.cancel(job["job_id"])
    assert first["cancel_requested"] is True
    kinds = [row["kind"] for row in store.events(job["job_id"])]
    assert kinds == ["submitted", "cancel_requested"]
    store.cancel(job["job_id"])
    kinds = [row["kind"] for row in store.events(job["job_id"])]
    assert kinds[-1] == "cancel_duplicate"
    store.transition(job["job_id"], "completed", result={"status": "ok"})
    terminal = store.cancel(job["job_id"])
    assert terminal["state"] == "completed"
    assert [row["kind"] for row in store.events(job["job_id"])][-1] == "cancel_ignored"


def test_control_plane_needs_no_md_and_starts_no_native_work(tmp_path, monkeypatch):
    """LR10: status/events/cancel answer inside a local budget with zero native attempts."""

    def forbidden(*_args, **_kwargs):  # pragma: no cover - must never run
        raise AssertionError("control plane touched MD")

    monkeypatch.setattr("marvd_mcp.bootstrap.create_v3_runtime", forbidden, raising=False)
    monkeypatch.setattr("marvd_mcp.native_runtime.NativeBridge", forbidden, raising=False)
    job = control.submit("domain.recipe", {"profile_id": "outline_recipe"}, root=tmp_path)
    status = control.status(job["job_id"], root=tmp_path)
    assert status["state"] == "queued"
    # Public events are one bounded page; the event rows are under "events".
    assert control.events(job["job_id"], root=tmp_path)["events"][0]["kind"] == "submitted"
    assert control.cancel(job["job_id"], root=tmp_path)["cancel_requested"] is True
    assert "marvd_mcp.broker.control" in sys.modules
    import ast
    import pathlib

    source = (
        pathlib.Path(__file__).resolve().parents[1] / "src/marvd_mcp/broker/control.py"
    ).read_text(encoding="utf-8")
    imported = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom) and node.module:
            imported.append(node.module)
        elif isinstance(node, ast.Import):
            imported.extend(alias.name for alias in node.names)
    # The control plane may depend on the durable store and a path type only; nothing that can
    # reach MD (native runtime, bridge, IPC, engine, server, UI worker).
    assert set(imported) == {"__future__", "store", "pathlib"}, imported


@pytest.mark.parametrize("bad", ["", "not-a-uuid", "../../escape"])
def test_job_id_validation(tmp_path, bad):
    store = JobStore(tmp_path)
    with pytest.raises((ValueError, LookupError)):
        store.status(bad)


def test_cli_submit_status_and_cancel(tmp_path, capsys):
    assert (
        cli.main(
            ["--root", str(tmp_path), "submit", "--kind", "demo", "--request", json.dumps({"x": 1})]
        )
        == 0
    )
    submitted = json.loads(capsys.readouterr().out.strip())
    job_id = submitted["job_id"]
    assert cli.main(["--root", str(tmp_path), "status", job_id]) == 0
    assert json.loads(capsys.readouterr().out.strip())["state"] == "queued"
    assert cli.main(["--root", str(tmp_path), "cancel", job_id]) == 0
    assert json.loads(capsys.readouterr().out.strip())["cancel_requested"] is True
    assert cli.main(["--root", str(tmp_path), "status", "bad-id"]) == 2
