"""N08: one broker path for public mutation tools, sequential state and checkpoint reuse.

Scripted backends and file/DB fixtures only: no MD process is contacted and no native call is made.
"""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))
sys.path.insert(0, str(REPO / "tests"))

from test_broker_plan_job import ScriptedBackend, edits  # noqa: E402

from marvd_mcp.fabric_checkpoint import REQUIRED_BINDINGS as REQUIRED  # noqa: E402
from marvd_mcp.server import mcp  # noqa: E402


def _plan_job(**request_overrides) -> dict:
    request = {
        "deployment": "D:/fixture/deployment.json",
        "pid": 4242,
        "edits": edits(),
        "output_path": "D:/fixture/result.zprj",
        **request_overrides,
    }
    return {"job_id": str(uuid4()), "kind": "domain.plan", "request": request}


def _wired(tmp_path, monkeypatch):
    backend = ScriptedBackend()
    bridge = SimpleNamespace(
        root=tmp_path / "state", secret=b"s" * 32, session=lambda pid=None: backend
    )

    class JobContext:
        def __init__(self, value):
            self.value = value

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return None

    bridge.job = lambda value: JobContext(value)
    runtime = SimpleNamespace(bridge=bridge, closed=False)

    def fake_runtime(deployment, **kwargs):
        return runtime

    runtime.close = lambda: None
    monkeypatch.setattr("marvd_mcp.bootstrap.create_v3_runtime", fake_runtime)
    return backend, bridge, runtime


def test_cd057_public_mutation_tools_submit_one_broker_job(tmp_path, monkeypatch):
    """md_domain_run/md_plan_apply reach the durable broker, never a second native caller."""
    from marvd_mcp import domain_services

    submitted: list[tuple[str, dict]] = []

    class FakeClient:
        def __init__(self, root=None):
            self.root = root

        def submit(self, kind, request, wait_ms=None):
            submitted.append((kind, dict(request)))
            return {"job_id": str(uuid4()), "state": "queued", "kind": kind}

    monkeypatch.setattr("marvd_mcp.broker.client.BrokerClient", FakeClient)
    started: list[str] = []
    monkeypatch.setattr(
        domain_services,
        "run_domain",
        lambda *args, **kwargs: started.append("direct") or {"status": "ok"},
    )

    result = domain_services.submit_domain_job(
        kind="domain.export",
        request={
            "deployment": "D:/fixture/deployment.json",
            "domain": "export",
            "profile_id": "p",
            "payload": {},
        },
    )
    assert result["status"] == "submitted" and result["job_id"]
    assert submitted[0][0] == "domain.export"
    assert started == []  # submission never runs native here

    monkeypatch.setattr(domain_services, "deployment_anchor", lambda context: "D:/fixture/d.json")
    exports = mcp.marvd_exports.md_domain_run(domain="export", profile_id="p", payload={})
    assert exports["status"] == "submitted" and submitted[-1][0] == "domain.export"
    applied = mcp.marvd_exports.md_plan_apply(plan_id="plan-1", approval_sha256="a" * 64)
    assert applied["status"] == "submitted" and submitted[-1][0] == "domain.plan"
    assert submitted[-1][1]["plan_id"] == "plan-1"
    assert started == []  # the in-process bypass is gone

    monkeypatch.setattr(domain_services, "deployment_anchor", lambda context: None)
    refused = mcp.marvd_exports.md_domain_run(domain="export", profile_id="p", payload={})
    assert refused["reason_code"] == "DEPLOYMENT_ANCHOR_REQUIRED"
    assert started == []


def test_cd058_a_renamed_target_is_expectation_for_the_next_step(tmp_path, monkeypatch):
    """rename -> assign_fabric: the second step expects the NEW name and the same index."""
    from marvd_mcp.broker.worker import plan_runner

    backend, _, _ = _wired(tmp_path, monkeypatch)
    result = plan_runner(_plan_job())
    assert result["status"] == "ok" and result["plan_status"] == "completed"
    assert [step["action"]["kind"] for step in backend.calls] == ["rename", "assign_fabric"]
    first, second = backend.calls
    assert first["expected_before"] == {"name": "Front"}
    # The next step is checked against the state the rename produced, not the old name.
    assert second["expected_before"] == {"name": "Bodice", "fabric_index": 0}
    assert backend.state["patterns"][0]["name"] == "Bodice"
    assert backend.state["patterns"][0]["fabric_index"] == 1


def test_cd059_a_three_step_workflow_takes_exactly_one_initial_checkpoint(tmp_path, monkeypatch):
    from marvd_mcp.broker.worker import plan_runner

    backend, _, _ = _wired(tmp_path, monkeypatch)
    backend.state["patterns"].append(
        {
            "ref": "back",
            "index": 1,
            "name": "Back",
            "fabric_index": 0,
            "topology_epoch": 0,
            "resolution": "resolved",
            "field_errors": {},
        }
    )
    job = _plan_job(
        edits=[
            {"kind": "rename", "pattern_ref": "front", "name": "Bodice"},
            {
                "kind": "assign_fabric",
                "pattern_ref": "front",
                "fabric_ref": "silk",
                "scope": "current_colorway",
            },
            {"kind": "rename", "pattern_ref": "back", "name": "Back Bodice"},
        ]
    )
    result = plan_runner(job)
    assert result["status"] == "ok" and result["plan_status"] == "completed"
    assert backend.checkpoints == 1  # one backup, not one per step
    assert len(backend.calls) == 3
    assert [row["action"]["pattern_ref"] for row in backend.calls] == ["front", "front", "back"]


def test_cd060_an_unused_fabric_survives_the_fixture_checkpoint(tmp_path):
    """The checkpoint keeps every global fabric entry, including the ones no edit uses."""
    from marvd_mcp.fabric_checkpoint import FabricCatalogCheckpoint
    from marvd_mcp.shared.codec import NativeCodec

    catalog = [
        {"index": 0, "name": "Silk", "fabric_index": 0},
        {"index": 1, "name": "Unused Cotton", "fabric_index": None},
    ]
    info = {
        "styleChipList": [
            {"index": 0, "id": 99, "thumbnail": "ignored", "materialFront": {"provider": "MD"}}
        ]
    }
    exported: list[Path] = []

    class Session:
        def __init__(self, rows):
            self.rows = rows
            self.bridge = SimpleNamespace(
                output_roots=(tmp_path / "artifacts",), bindings={name: {} for name in REQUIRED}
            )

        def read(self, workflow):
            assert workflow == "list_fabrics"
            return [dict(row) for row in self.rows]

        def call(self, operation, **kwargs):
            function = operation["function"]
            if function == "GetFabricInfo":
                return {
                    "transport_state": "responded",
                    "api_outcome": "success",
                    "postcondition_state": "passed",
                    "effect_state": "none",
                    "reason_code": None,
                    "result": NativeCodec().encode({"styleChipList": info["styleChipList"]}),
                }
            path = Path(operation["args"][0])
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"zfab:" + str(operation["args"][1]).encode())
            exported.append(path)
            return {
                "transport_state": "responded",
                "api_outcome": "success",
                "postcondition_state": "passed",
                "effect_state": "applied",
                "result": str(path),
                "reason_code": None,
            }

    session = Session([dict(row) for row in catalog])
    checkpoint = FabricCatalogCheckpoint(session)
    record = checkpoint.capture({"fabrics": session.read("list_fabrics")}, "cp-1")
    assert record["complete"] is True
    assert [entry["name"] for entry in record["entries"]] == ["Silk", "Unused Cotton"]
    assert record["entries"][1]["index"] == 1  # the unused entry is exported too
    assert len(exported) == 2 and all(path.is_file() for path in exported)
    assert "id" not in record["entries"][0]["properties"]["styleChipList"][0]
    # The catalog itself is preserved: capture never drops or renames an entry.
    assert session.read("list_fabrics") == catalog
    assert record["asset_scope"] == "native_ZFab_export_all_entries"


def test_cd061_a_display_name_never_selects_capabilities():
    from marvd_mcp.profiles.manifest import ProfileManifest, policy_digest, resolve_capabilities
    from marvd_mcp.sewing_bindings import SEWING_CAPABILITY, sewing_bindings

    base = ProfileManifest(
        profile_id="outline_recipe",
        display_name="Outline recipe",
        capabilities=frozenset({"pattern_sewing"}),
    )
    renamed = ProfileManifest(
        profile_id="outline_recipe",
        display_name="Sewing (display only)",
        capabilities=frozenset({"pattern_sewing"}),
    )
    assert policy_digest(base) == policy_digest(renamed)
    assert resolve_capabilities([base], "pattern_sewing") == ("outline_recipe",)
    assert resolve_capabilities([base], "simulation") == ()
    runtime = {"modules": {"pattern_api": {"functions": []}}}
    assert sewing_bindings(runtime, profile_id="sewing-probe", capabilities=()) == {}
    with pytest.raises(ValueError):
        sewing_bindings(runtime, profile_id="outline_recipe", capabilities={SEWING_CAPABILITY})


def test_cd062_the_static_export_gate_is_independent_of_unverified_animation():
    from marvd_mcp.qualification.profiles import aggregate_gate, capability_group_for_level

    assert (
        capability_group_for_level(
            "windows_host", case_id="AC-075", overrides={"AC-075": "static_export"}
        )
        == "static_export"
    )
    summary = aggregate_gate(
        [
            {"capability": "static_export", "decision": "reuse"},
            {"capability": "static_export", "decision": "retest_group"},
            {"capability": "animation", "decision": "not_run"},
            {"capability": "animation", "decision": "blocked"},
        ]
    )
    assert summary["static_export"]["reuse"] == 1
    assert summary["static_export"]["ready"] == 1  # animation never gates this group
    assert summary["static_export"]["retest_group"] == 1
    assert summary["animation"]["not_run"] == 1 and summary["animation"]["blocked"] == 1
