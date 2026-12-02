"""One actual ordinary journal/dispatcher boundary, with a synthetic SDK only."""

import ast
import importlib
import json
import os
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from marvd_mcp.atomic import canonical_json_bytes, read_json
from marvd_mcp.broker import authoring
from marvd_mcp.broker.store import JobStore
from marvd_mcp.ipc import DispatcherClient, PreparedDispatch
from marvd_mcp.models import DispatchOperation, Risk
from marvd_mcp.ordinary_artifacts import OrdinaryArtifactAuthority
from marvd_mcp.presets.export_profiles import (
    EXPORT_FIELD_TYPES,
    ExportError,
    ReviewedExportBinding,
    profile_from_mapping,
)
from marvd_mcp.security import sign_mapping
from marvd_mcp.shared.authoring_scope import runtime_key
from marvd_mcp.shared.codec import digest
from marvd_mcp.workflows.export import ExportRunner

SECRET = b"ordinary-export-synthetic-secret!"


@pytest.mark.parametrize('native_host', (False, True))
def test_existing_ordinary_native_export_is_reauthenticated_without_replay(
    tmp_path, monkeypatch, native_host
):
    options = {
        key: False if kind == "bool" else 0 if kind == "int" else 1.0
        for key, kind in EXPORT_FIELD_TYPES.items()
    }
    options.update(bExportGarment=True, bThin=True, scale=1.0, axisX=0, axisY=1, axisZ=2)
    profile = profile_from_mapping(
        {
            "id": "raw-observation",
            "format": "obj",
            "coordinates": {
                "unit": "declared-only",
                "meters_per_unit": 0.001,
                "scale": 1.0,
                "axes": ["X", "Y", "Z"],
                "native_axes": [0, 1, 2],
                "invert": [False] * 3,
                "evidence_id": "unqualified",
            },
            "options": options,
            "required_level": "structure",
            "expected_files": ["cloth.obj"],
            "require_uv": False,
            "require_materials": False,
            "material_scope": "current_colorway",
        }
    )
    binding = ReviewedExportBinding(
        approval_id="synthetic-installed-profile",
        runtime_fingerprint="a" * 64,
        coordinate_evidence_id="unqualified",
        option_fields={"ImportExportOption": EXPORT_FIELD_TYPES},
    )
    from marvd_mcp.adapters.export import compile_export_options, export_operation

    compiled_options = compile_export_options(profile, binding, runtime_fingerprint="a" * 64)
    plugin_path = Path(__file__).resolve().parents[1] / "plugin/marvd_mcp_dispatcher.py"
    tree = ast.parse(plugin_path.read_text(encoding="utf-8"))
    tree.body.pop()  # The live pump must never start in this boundary case.
    original_import = importlib.import_module

    root = tmp_path / str(native_host)
    runtime = root / "runtime"
    runtime.mkdir(parents=True)
    (runtime / "secret.bin").write_bytes(SECRET)
    broker = root / "broker"
    monkeypatch.setenv("MARVD_BROKER_ROOT", str(broker))
    monkeypatch.setenv("MARVD_MCP_STATE", str(runtime))
    monkeypatch.setattr(authoring, "_trusted_root", lambda path: runtime.resolve())
    store = JobStore(broker)
    output = root / "cloth.obj"
    operation = DispatchOperation.model_validate(
        export_operation(profile, output, compiled_options)
    )
    operation.kwargs["_native_call_budget"] = len(options) + 12
    instance = {
        "pid": os.getpid(),
        "process_start_time": 123456,
        "plugin_session_nonce": "synthetic",
    }
    observation = {
        "instance": instance,
        "document_id": "doc",
        "document_epoch": 4,
        "plugin_generation": "synthetic",
        "scene": {"version": "synthetic"},
        "mutation_ownership_contract": "authoring_v1",
    }
    plan = {
        "operations": [operation.model_dump(mode="json")],
        "capability_key": runtime_key(observation),
    }
    ordinary_binding = replace(binding, runtime_fingerprint=plan["capability_key"])
    approval = {
        "intent_id": "intent",
        "plan_sha256": digest(plan),
        "policy_id": "local_authoring_v1",
        "approval_basis": "installed_local_edit_policy",
        "risk": "mutating",
        "expires_at": time.time() + 100,
        "scope": {
            "instance": instance,
            "document_id": "doc",
            "document_epoch": 4,
            "output_roots": [str(root)],
        },
    }
    approval["signature"] = sign_mapping(approval, SECRET)
    grant = {
        "policy_type": "authoring_v1",
        "policy_id": "local_authoring_v1",
        "grant_id": "grant",
        "intent_id": "intent",
        "plan_sha256": digest(plan),
        "risk": "mutating",
        "instance": instance,
        "document_id": "doc",
        "document_epoch": 4,
        "owner_generation": 1,
        "allowed_operations": plan["operations"],
        "allowed_output_roots": [str(root)],
        "expires_at": approval["expires_at"],
        "runtime_root": str(runtime),
        "mutation": True,
    }
    request = {
        "runtime_root": str(runtime),
        "intent_id": "intent",
        "plan": plan,
        "grant_id": "grant",
        "approval_receipt": approval,
        "timeout": 2,
        "checkpoint": False,
    }
    parent = store.submit_intent("authoring.operation", request, intent_id="intent")
    store.transition(parent["job_id"], "running")
    job = {"job_id": parent["job_id"], "request": request, "policy": grant}
    attempt = store.begin_attempt(
        parent["job_id"], "authoring", context=authoring.initial_context(job)
    )
    with store.connect() as db:
        db.execute(
            "INSERT INTO authoring_sessions VALUES(?,?,?,?,?,0)",
            ("grant", "intent", "local_authoring_v1", json.dumps(approval), json.dumps(grant)),
        )
        db.execute(
            "INSERT INTO authoring_owners VALUES(?,?,?,?,NULL)",
            (digest(instance), "grant", 1, "idle"),
        )
    plugin = {"__name__": "ordinary_export_boundary", "__file__": str(plugin_path)}
    exec(compile(tree, str(plugin_path), "exec"), plugin)
    plugin["_dispatch_state"]().update(instance=instance, document_id="doc", document_epoch=4)
    plugin["_authoring_observation"] = lambda: observation
    plugin["_targets_process"] = lambda *args, **kwargs: True
    plugin["_scene_fingerprint"] = lambda: None
    plugin["_running_in_md"] = lambda: native_host
    calls = []

    def export(path, option):
        calls.append(path)
        Path(path).write_text("o cloth\nv 0 0 0\nv 100 0 0\nv 0 150 0\nf 1 2 3\n", encoding="utf-8")
        return [path]

    export.__doc__ = "ExportOBJW(arg0: str, arg1: Marvelous::ImportExportOption) -> List[str]"
    sdk = SimpleNamespace(ExportOBJW=export)
    option_type = type("ImportExportOption", (), {"__slots__": tuple(options)})
    types = SimpleNamespace(ImportExportOption=option_type)
    monkeypatch.setattr(
        importlib,
        "import_module",
        lambda name, *args: (
            sdk
            if name == "export_api"
            else types
            if name == "ApiTypes"
            else original_import(name, *args)
        ),
    )

    def trigger(identifier):
        path = runtime / "requests" / (identifier + ".json")
        plugin["_claim_request"] = lambda **kwargs: (path, read_json(path))
        plugin["_execute_one"](allow_legacy=True)

    client = DispatcherClient(
        trigger,
        pid=os.getpid(),
        secret=SECRET,
        requests_dir=runtime / "requests",
        responses_dir=runtime / "responses",
    )
    monkeypatch.setattr(client, "_process_state", lambda *args: "alive")
    prepared = client.prepare_request(
        operation,
        Risk.MUTATING,
        timeout=2,
        ownership_context=authoring.wire_context(job, attempt),
    )
    envelope = prepared.envelope
    envelope["target_instance"] = instance
    envelope["signature"] = sign_mapping(envelope, SECRET)
    prepared = PreparedDispatch(canonical_json_bytes(envelope))
    dispatch = store.record_prepared(attempt["id"], envelope, expected_version=attempt["version"])
    result = client.submit_prepared(prepared, journal_dispatch_id=dispatch["id"])
    assert result["status"] == "ok", result.get("error") or result
    raw = read_json(runtime / "responses" / (prepared.request_id + ".json"))
    assert raw["native_call_budget"]["used"] == len(options) + 2
    current = store.inspect_attempt(attempt["id"])
    store.settle_attempt(
        attempt["id"],
        request_id=prepared.request_id,
        receipt=raw,
        expected_version=current["version"],
        validate_receipt=lambda e, r, c: authoring.authenticated_settlement(
            e, r, c, secret=SECRET, plan=plan
        ),
    )
    authority = OrdinaryArtifactAuthority(store, runtime)
    scope = {
        "instance": instance,
        "document_id": "doc",
        "document_epoch": 4,
        "runtime_key": plan["capability_key"],
    }

    def observe():
        return ExportRunner.observe_ordinary_obj(
            authority,
            profile,
            ordinary_binding,
            runtime_fingerprint=plan["capability_key"],
            request_id=prepared.request_id,
            expected_scope=scope,
        )

    if not native_host:
        result["evidence_origin"] = (
            "md_native"  # Unsigned projection cannot replace the signed origin.
        )
        assert raw["evidence_origin"] == "scripted" and raw["artifacts"] == []
        with pytest.raises(ExportError, match="NATIVE_ORIGIN_UNCONFIRMED"):
            observe()
    else:
        sample = observe()
        assert sample.evidence["receipt_protocol"] == "ordinary_authoring_v1"
        assert len(sample.evidence["mesh"]["vertices"]) == 3
        assert sample.evidence["physical_units_verified"] is False
        assert sample.evidence["current_scene_verified"] is False
        with pytest.raises(ExportError, match="APPROVED_SCOPE_MISMATCH"):
            ExportRunner.observe_ordinary_obj(
                authority,
                profile,
                ordinary_binding,
                runtime_fingerprint=plan["capability_key"],
                request_id=prepared.request_id,
                expected_scope={**scope, "document_epoch": 5},
            )
        output.write_text(output.read_text() + "# external edit\n")
        with pytest.raises(ExportError, match="HASH_CHANGED"):
            observe()
    assert calls == [str(output)]
