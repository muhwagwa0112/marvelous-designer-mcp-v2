"""One authenticated ordinary material read boundary; SDK is synthetic."""

import ast
import importlib
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from marvd_mcp.atomic import canonical_json_bytes, read_json
from marvd_mcp.garment_materials import (
    acquire_inventory,
    material_diagnostics,
    require_inventory_unchanged,
)
from marvd_mcp.ipc import DispatcherClient, PreparedDispatch
from marvd_mcp.models import DispatchOperation, Risk
from marvd_mcp.security import sign_mapping, verify_mapping
from marvd_mcp.shared.authoring_scope import runtime_key
from marvd_mcp.shared.native_material_inventory import SIGNATURES, qualify


def test_signed_inventory_retains_unused_fabrics_and_detects_native_edit(tmp_path, monkeypatch):
    secret = b"material-inventory-synthetic-secret!"
    (tmp_path / "secret.bin").write_bytes(secret)
    monkeypatch.setenv("MARVD_MCP_STATE", str(tmp_path))
    instance = {"pid": os.getpid(), "process_start_time": 1234, "plugin_session_nonce": "synthetic"}
    observation = {
        "instance": instance,
        "document_id": "doc",
        "document_epoch": 3,
        "plugin_generation": "synthetic",
        "scene": {"version": "synthetic"},
    }
    scope = {key: observation[key] for key in ("instance", "document_id", "document_epoch")}
    scope["runtime_key"] = runtime_key(observation)
    fabrics = [
        {
            "styleChipList": [
                {
                    "id": str(i),
                    "thumbnail": "generated",
                    "materialFront": {"id": "generated", "roughness": 0.2 + i / 10},
                    "materialBack": {"color": "blue"},
                    "materialSide": {"color": "red"},
                }
            ]
        }
        for i in range(3)
    ]
    calls = []

    def native(module, name, callback):
        def invoke(*args):
            calls.append((module, name, args))
            return callback(*args)

        invoke.__doc__ = "\n".join(sorted(SIGNATURES[module][name]))
        return invoke

    pattern = SimpleNamespace(
        **{
            name: native("pattern_api", name, fn)
            for name, fn in {
                "GetPatternCount": lambda: 1,
                "GetPatternPieceName": lambda i: "front",
            }.items()
        }
    )
    fabric = SimpleNamespace(
        **{
            name: native("fabric_api", name, fn)
            for name, fn in {
                "GetFabricCount": lambda current=True: len(fabrics),
                "GetFabricNameW": lambda i: "duplicate" if i < 2 else "unused",
                "GetFabricInfo": lambda i: json.dumps(fabrics[i]),
                "GetFabricIndexForPattern": lambda i: 0,
            }.items()
        }
    )
    assert qualify(pattern, fabric)["available"] is True and calls == []
    plugin_path = Path(__file__).resolve().parents[1] / "plugin/marvd_mcp_dispatcher.py"
    tree = ast.parse(plugin_path.read_text(encoding="utf-8"))
    tree.body.pop()  # Never start the live pump.
    plugin = {"__name__": "material_inventory_boundary", "__file__": str(plugin_path)}
    exec(compile(tree, str(plugin_path), "exec"), plugin)
    plugin["_dispatch_state"]().update(instance=instance, document_id="doc", document_epoch=3)
    plugin.update(
        _authoring_observation=lambda: observation,
        _targets_process=lambda *a, **k: True,
        _scene_fingerprint=lambda: None,
    )
    original_import = importlib.import_module
    monkeypatch.setattr(
        importlib,
        "import_module",
        lambda name, *a: (
            pattern
            if name == "pattern_api"
            else fabric
            if name == "fabric_api"
            else original_import(name, *a)
        ),
    )

    def trigger(identifier):
        path = tmp_path / "requests" / (identifier + ".json")
        plugin["_claim_request"] = lambda **kwargs: (path, read_json(path))
        plugin["_execute_one"](allow_legacy=True)

    client = DispatcherClient(
        trigger,
        pid=os.getpid(),
        secret=secret,
        requests_dir=tmp_path / "requests",
        responses_dir=tmp_path / "responses",
    )
    monkeypatch.setattr(client, "_process_state", lambda *a: "alive")
    responses = []

    def workflow(name, *, pid, risk, checkpoint, timeout):
        assert (
            name == "observe_material_inventory" and risk == Risk.READ_ONLY and checkpoint is False
        )
        op = DispatchOperation(
            kind="workflow",
            workflow=name,
            capability_id="workflow." + name,
            kwargs={"_native_call_budget": 100},
        )
        prepared = client.prepare_request(op, risk, timeout=timeout)
        envelope = prepared.envelope
        envelope["target_instance"] = instance
        envelope["signature"] = sign_mapping(envelope, secret)
        result = client.submit_prepared(PreparedDispatch(canonical_json_bytes(envelope)))
        raw = read_json(tmp_path / "responses" / (prepared.request_id + ".json"))
        assert verify_mapping(raw, secret)
        assert raw["native_call_budget"]["used"] == 24
        assert len(raw["result"]["actual_calls"]) == 24
        responses.append(result)
        return result

    engine = SimpleNamespace(workflow=workflow)
    first = acquire_inventory(engine, scope, pid=os.getpid())
    inventory = first["inventory"]
    assert [row["name"] for row in inventory["fabrics"]] == ["duplicate", "duplicate", "unused"]
    assert inventory["panels"] == [{"index": 0, "name": "front", "fabric_index_raw": 0}]
    assert inventory["source_material_equivalence_verified"] is False
    assert inventory["current_colorway_verified"] is False
    assert inventory["full_preservation_verified"] is False
    second = acquire_inventory(engine, scope, pid=os.getpid())
    assert second["inventory_sha256"] == first["inventory_sha256"]
    assert second["source_receipt"] != first["source_receipt"]
    spec = SimpleNamespace(
        materials=[
            SimpleNamespace(
                id="cloth", required_physics=["stretch"], required_appearance=[], textures=[]
            )
        ]
    )
    assert "MATERIAL_HIDDEN_PHYSICS_UNOBSERVED" in {
        row["reason_code"] for row in material_diagnostics(spec, first)
    }
    fabrics[2]["styleChipList"][0]["materialFront"]["roughness"] = 0.91
    with pytest.raises(
        ValueError, match="GARMENT_NATIVE_MATERIAL_STATE_CHANGED_REPREPARE_REQUIRED"
    ):
        require_inventory_unchanged(engine, scope, first, pid=os.getpid())
    assert len(responses) == 3 and len(calls) == 72
    assert all(name.startswith("Get") for _, name, _ in calls)
    assert all(
        result["effect_state"] == "none" and result["changed"] is False for result in responses
    )
