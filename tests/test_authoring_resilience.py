"""Runtime-manifest auto-probe, non-blocking md_job_get and the pump heartbeat retry."""

from __future__ import annotations

import asyncio
import inspect

import pytest

from marvd_mcp.bootstrap import create_offline_runtime
from marvd_mcp.engine import Engine


class FakeDispatcher:
    pid = 4242

    def __init__(self):
        self.operations = []

    def submit(self, operation, risk, **kwargs):
        self.operations.append(operation)
        return {"status": "ok", "result": 3}


@pytest.fixture
def engine(tmp_path, monkeypatch):
    engine = Engine(create_offline_runtime(state_root=tmp_path))
    engine.context.mode = "windows_legacy"
    engine.fake = FakeDispatcher()
    monkeypatch.setattr(engine, "_dispatcher", lambda pid: engine.fake)
    return engine


def test_unknown_function_probes_the_runtime_manifest_once(engine, monkeypatch):
    probes = []

    def workflow(name, arguments=None, **kwargs):
        probes.append(name)
        return {"status": "error", "error": "no MD"}

    monkeypatch.setattr(engine, "workflow", workflow)
    first = engine.api_invoke("pattern_api", "NoSuchFunctionA", [])
    second = engine.api_invoke("pattern_api", "NoSuchFunctionB", [])
    assert first["status"] == second["status"] == "precondition_failed"
    assert probes == ["runtime_manifest"]  # once per engine, never a probe loop
    assert engine.fake.operations == []


def test_a_successful_probe_lets_the_call_proceed(engine, monkeypatch):
    known = engine.registry.get("api.pattern_api.GetPatternCount")
    real_get = engine.registry.get
    state = {"probed": False}

    def get(cap_id):
        if cap_id == "api.pattern_api.RuntimeOnly" and state["probed"]:
            return known.model_copy(update={"id": cap_id, "function": "RuntimeOnly"})
        return real_get(cap_id)

    def workflow(name, arguments=None, **kwargs):
        state["probed"] = True  # the real probe saves the runtime manifest
        engine.registry.runtime_path.parent.mkdir(parents=True, exist_ok=True)
        engine.registry.runtime_path.write_text("{}", encoding="utf-8")
        return {"status": "ok"}

    monkeypatch.setattr(engine.registry, "get", get)
    monkeypatch.setattr(engine, "workflow", workflow)
    result = engine.api_invoke("pattern_api", "RuntimeOnly", [])
    assert result["status"] == "ok" and len(engine.fake.operations) == 1


def test_a_module_slip_gets_a_hint_and_no_probe(engine, monkeypatch):
    monkeypatch.setattr(engine, "workflow", lambda *a, **k: pytest.fail("must not probe"))
    result = engine.api_invoke("export_api", "ExportPatternJSON", ["C:/x.json"])
    assert result["status"] == "precondition_failed" and "pattern_api" in result["error"]


def test_no_probe_when_a_runtime_manifest_exists(engine, monkeypatch):
    engine._save_runtime_manifest({"modules": {}}, None)
    monkeypatch.setattr(engine, "workflow", lambda *a, **k: pytest.fail("must not probe again"))
    assert engine.api_invoke("pattern_api", "NoSuchFunctionC", [])["status"] == (
        "precondition_failed"
    )


def test_stale_catalog_reprobes_once_per_runtime_generation(engine, monkeypatch):
    from marvd_mcp.runtime_catalog import stamp_manifest

    identity = {
        "pid": 4242,
        "process_start_time": 10,
        "md_build": "2026.1",
        "plugin_session": "a",
        "plugin_build": "b",
        "wrapper_schema": 1,
        "official_catalog_sha256": "c",
    }
    monkeypatch.setattr(engine, "_runtime_manifest_identity", lambda pid: dict(identity))
    engine.registry.save_runtime(
        stamp_manifest(
            {"modules": {"pattern_api": {"functions": [{"name": "OldOnly", "signatures": []}]}}},
            identity,
        )
    )
    probes = []

    def failed_probe(*args, **kwargs):
        probes.append(dict(identity))
        return {"status": "error"}

    monkeypatch.setattr(engine, "workflow", failed_probe)
    assert engine._ensure_runtime_manifest(4242)
    identity["process_start_time"] = 11
    assert not engine._ensure_runtime_manifest(4242)
    assert not engine._ensure_runtime_manifest(4242)
    with pytest.raises(LookupError):
        engine.registry.get("api.pattern_api.OldOnly")
    for key, value in (
        ("md_build", "2026.2"),
        ("plugin_session", "next"),
        ("plugin_build", "next"),
        ("wrapper_schema", 2),
        ("official_catalog_sha256", "next"),
    ):
        identity[key] = value
        assert not engine._ensure_runtime_manifest(4242)
        assert not engine._ensure_runtime_manifest(4242)
    assert len(probes) == 6


def test_unscoped_and_tampered_catalogs_are_not_current(engine, monkeypatch):
    from marvd_mcp.atomic import atomic_write_json
    from marvd_mcp.runtime_catalog import matches_manifest, stamp_manifest

    identity = {"pid": 4242, "plugin_session": "a"}
    assert not matches_manifest({"modules": {}}, identity)
    catalog = stamp_manifest({"modules": {}}, identity)
    assert matches_manifest(catalog, identity)
    catalog["modules"]["pattern_api"] = {"functions": []}
    assert not matches_manifest(catalog, identity)
    atomic_write_json(engine.registry.runtime_path, catalog)
    monkeypatch.setattr(engine, "_runtime_manifest_identity", lambda pid: identity)
    probes = []
    monkeypatch.setattr(engine, "workflow", lambda *a, **k: probes.append(1) or {"status": "error"})
    assert not engine._ensure_runtime_manifest(4242)
    assert not engine._ensure_runtime_manifest(4242)
    assert probes == [1]


def test_job_get_long_poll_runs_off_the_event_loop(tmp_path):
    from marvd_mcp.server import create_server

    server = create_server(create_offline_runtime(state_root=tmp_path), tool_mode="compat")
    try:
        exported = server.marvd_exports.md_job_get
        assert not inspect.iscoroutinefunction(exported)  # direct callers stay synchronous
        tool = server._tool_manager.get_tool("md_job_get")
        assert tool is not None and tool.is_async
        result = asyncio.run(server.call_tool("md_job_get", {"job_id": "missing"}))
        assert "missing" in str(result)
    finally:
        server.close()


def test_heartbeat_survives_a_brief_sharing_violation(tmp_path, monkeypatch):
    from marvd_mcp.shared import ui_pump

    real_replace = ui_pump.os.replace
    attempts = {"n": 0}

    def flaky(source, target):
        attempts["n"] += 1
        if attempts["n"] < 3:
            raise PermissionError(32, "sharing violation")
        return real_replace(source, target)

    monkeypatch.setattr(ui_pump.os, "replace", flaky)
    state = {
        "path": tmp_path / "pumps" / "1.json",
        "identity": {"pid": 1},
        "bundle_id": "v2",
        "hwnd": 1,
        "thread_id": 1,
        "window_class": "x",
        "busy": False,
        "processed": 0,
        "last_error": None,
        "secret": b"s" * 32,
    }
    body = ui_pump._heartbeat(state)
    assert attempts["n"] == 3 and state["path"].exists() and body["heartbeat"] > 0
    assert not list(state["path"].parent.glob(".*.tmp"))


def test_authoring_server_start_trims_an_old_checkpoint_backlog(tmp_path, monkeypatch):
    import os
    import threading
    import time

    from marvd_mcp import maintenance
    from marvd_mcp.server import create_server

    monkeypatch.setattr(maintenance, "_process_alive", lambda pid, start=None: False)
    directory = tmp_path / "checkpoints"
    directory.mkdir()
    now = time.time()
    for i in range(25):
        path = directory / f"auto-{i:02d}.zprj"
        path.write_bytes(b"x")
        os.utime(path, (now - 1000 + i, now - 1000 + i))
    context = create_offline_runtime(state_root=tmp_path)
    context.mode = "windows_legacy"
    server = create_server(context, tool_mode="compat")
    try:
        for thread in threading.enumerate():
            if thread.name == "marvd-retention":
                thread.join(10)
        left = sorted(path.name for path in directory.glob("auto-*.zprj"))
        assert left == [f"auto-{i:02d}.zprj" for i in range(5, 25)]
    finally:
        server.close()


class SlowDispatcher:
    pid = 4242

    def __init__(self):
        import threading

        self.active = 0
        self.overlap = False
        self.lock = threading.Lock()

    def submit(self, operation, risk, **kwargs):
        import time

        with self.lock:
            self.active += 1
            self.overlap = self.overlap or self.active > 1
        time.sleep(0.2)
        with self.lock:
            self.active -= 1
        return {"status": "ok", "result": 1}


def test_concurrent_calls_from_one_server_queue_instead_of_colliding(engine, monkeypatch):
    import threading

    slow = SlowDispatcher()
    monkeypatch.setattr(engine, "_dispatcher", lambda pid: slow)
    results = []

    def call():
        results.append(engine.api_invoke("pattern_api", "GetPatternCount", []))

    threads = [threading.Thread(target=call) for _ in range(3)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(5)
    assert [r["status"] for r in results] == ["ok"] * 3 and slow.overlap is False


def test_a_call_that_cannot_get_md_in_time_sends_nothing(engine):
    engine._native_lock.acquire()
    try:
        import threading

        out = {}
        worker = threading.Thread(
            target=lambda: out.update(
                engine.api_invoke("pattern_api", "GetPatternCount", [], timeout=0.1)
            )
        )
        worker.start()
        worker.join(5)
    finally:
        engine._native_lock.release()
    assert out["reason_code"] == "DISPATCH_QUEUE_TIMEOUT" and engine.fake.operations == []
