"""One frozen ordinary export boundary; all SDK/source adapters are synthetic."""

import ast
import importlib
import json
import os
import time
import zipfile
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest

from marvd_mcp.atomic import canonical_json_bytes, read_json
from marvd_mcp.broker import authoring
from marvd_mcp.broker.store import JobStore
from marvd_mcp.ipc import DispatcherClient, PreparedDispatch
from marvd_mcp.models import DispatchOperation, Risk
from marvd_mcp.ordinary_garment_phases import (
    KEY,
    InstalledOrdinaryExportRoute,
    InstalledOrdinaryProjectRoute,
    OrdinaryGarmentPhaseFactory,
    _progress,
    evaluate_ordinary_phase,
    ordinary_phase_summary,
    prepare_ordinary_phase,
)
from marvd_mcp.output_quality import CORE_METRICS, METRIC_UNITS, OutputQualityProfile
from marvd_mcp.presets.export_profiles import (
    EXPORT_FIELD_TYPES,
    ReviewedExportBinding,
    profile_from_mapping,
)
from marvd_mcp.scene.snapshots import ObservedSnapshot
from marvd_mcp.security import sign_mapping
from marvd_mcp.shared.authoring_scope import runtime_key
from marvd_mcp.shared.codec import digest
from marvd_mcp.shared.native_call_budget import (
    ADMISSION_CONTRACT,
    CONTROL_CONTRACT,
    with_admission_stages,
)


@pytest.mark.parametrize(
    'interrupt,require_consumer', ((False, True), (True, True), (False, False))
)
def test_frozen_signed_export_evaluation_is_durable_and_never_replays_consumer(
    tmp_path, monkeypatch, interrupt, require_consumer
):
    secret = b"ordinary-phase-synthetic-secret!"
    options = {
        key: False if kind == "bool" else 0 if kind == "int" else 1.0
        for key, kind in EXPORT_FIELD_TYPES.items()
    }
    options.update(bExportGarment=True, bThin=True, scale=1.0, axisX=0, axisY=1, axisZ=2)
    expectation = {
        "reference_length_m": 0.1,
        "length_tolerance_m": 0.000001,
        "basis_vectors": [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
        "axis_tolerance_degrees": 0.001,
    }
    profile = profile_from_mapping(
        {
            "id": "synthetic-installed",
            "format": "obj",
            "coordinates": {
                "unit": "mm",
                "meters_per_unit": 0.001,
                "scale": 1.0,
                "axes": ["X", "Y", "Z"],
                "native_axes": [0, 1, 2],
                "invert": [False] * 3,
                "evidence_id": "synthetic-independent-reference",
            },
            "options": options,
            "required_level": "consumer",
            "expected_files": ["cloth.obj"],
            "require_uv": True,
            "require_materials": False,
            "material_scope": "current_colorway",
            "consumer_id": "synthetic-reader",
            "consumer_expectation": expectation,
        }
    )
    rules = {
        name: {"unit": METRIC_UNITS[name], "min": 0, "max": 100000, "required": True}
        for name in CORE_METRICS
    }
    quality = OutputQualityProfile("explicit-user-thresholds", rules)
    plugin_path = Path(__file__).resolve().parents[1] / "plugin/marvd_mcp_dispatcher.py"
    tree = ast.parse(plugin_path.read_text(encoding="utf-8"))
    tree.body.pop()  # Never start the live pump.
    original_import = importlib.import_module

    root = tmp_path / (str(interrupt) + str(require_consumer))
    runtime = root / "runtime"
    runtime.mkdir(parents=True)
    (runtime / "secret.bin").write_bytes(secret)
    monkeypatch.setenv("MARVD_BROKER_ROOT", str(root / "broker"))
    monkeypatch.setenv("MARVD_MCP_STATE", str(runtime))
    monkeypatch.setattr(authoring, "_trusted_root", lambda path: runtime.resolve())
    store = JobStore(root / "broker")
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
        "scene": {
            "version": "synthetic",
            "pattern_count": 1,
            "fabric_count": 0,
            "project_name": "",
            "project_path": "",
        },
        "mutation_ownership_contract": "authoring_v1",
        "stage_reference_contract": "prior_stage_json_v1",
        "native_call_budget_control_contract": CONTROL_CONTRACT,
        "native_call_budget_admission_contract": ADMISSION_CONTRACT,
    }
    scope = {
        "instance": instance,
        "document_id": "doc",
        "document_epoch": 4,
        "runtime_key": runtime_key(observation),
    }
    calls, consumers = [], []

    class Source:
        def qualify(self, actual_scope, panels):
            return ObservedSnapshot(
                {
                    "contract": "ordinary_export_quality_v1",
                    "scope": actual_scope,
                    "panel_ids": panels,
                    "evidence_origin": "md_native",
                    "physical_units_verified": True,
                    "axis_basis_verified": True,
                    "entire_document_garment_only": True,
                    "source_receipts": [{"synthetic": "source-installation-only"}],
                    "coordinate_evidence_id": profile.coordinates.evidence_id,
                    "metric_names": sorted(CORE_METRICS),
                    "consumer_id": "synthetic-reader",
                    "consumer_validation_receipts": [{"synthetic": "reader-qualified"}],
                },
                self,
            )

        def observe(self, mesh, metadata):
            return {
                "scope": metadata["scope"],
                "coordinate_space": "canonical_mm",
                "artifact_sha256": mesh["artifact"]["sha256"],
                "reference_geometry": deepcopy(mesh),
                "reference_receipts": [{"synthetic": "independent-reference"}],
                "material_slots": [],
                "textures": [],
                "material_receipts": [{"synthetic": "material-read"}],
                "metrics": {
                    "silhouette_deviation_mm": {
                        "value": 0,
                        "unit": "mm",
                        "coverage": 1,
                        "method": "synthetic-exact-projection",
                        "source_receipts": [{"synthetic": "view-read"}],
                    }
                },
            }

    class ProjectSource:
        def qualify(self, actual_scope, panels):
            return ObservedSnapshot(
                {
                    "contract": "ordinary_editable_project_v1",
                    "scope": actual_scope,
                    "panel_ids": panels,
                    "evidence_origin": "md_native",
                    "function": "ExportZPrjW",
                    "signature": "ExportZPrjW(arg0: str, arg1: bool) -> str",
                    "native_effect_receipts": [{"synthetic": "native-project-effect"}],
                    "editable_content_evidence_id": "synthetic-xml-reader",
                    "editable_content_validation_receipts": [{"synthetic": "reader-contract"}],
                    "consumer_scope": "requested_mesh_formats",
                },
                self,
            )

        def observe_project(self, path, metadata):
            import xml.etree.ElementTree as ET

            from marvd_mcp.artifacts.paths import InspectionLimits, file_record

            with zipfile.ZipFile(path) as archive:
                panels = [node.attrib["id"] for node in ET.fromstring(archive.read("garment.xml"))]
            return {
                "contract": "ordinary_editable_content_v1",
                "state": "passed",
                "panel_ids": panels,
                "scope": metadata["scope"],
                "artifact_sha256": file_record(path, InspectionLimits())["sha256"],
                "source_receipts": [{"synthetic": "actual-xml-read"}],
                "evidence_id": "synthetic-xml-reader",
            }

    def consumer(path, metadata):
        consumers.append(str(path))
        if interrupt:
            raise RuntimeError("synthetic consumer interrupted after entry")
        from marvd_mcp.artifacts.mesh_observation import read_obj_geometry

        mesh = read_obj_geometry(path)
        return {
            "consumer_id": "synthetic-reader",
            "state": "passed",
            "evidence_id": "synthetic-reader",
            "measurements": {
                "length_m": mesh["extents"][0] / 1000,
                "basis_vectors": expectation["basis_vectors"],
            },
        }

    binding = ReviewedExportBinding(
        "synthetic-installation",
        scope["runtime_key"],
        profile.coordinates.evidence_id,
        {"ImportExportOption": EXPORT_FIELD_TYPES},
    )
    factory = OrdinaryGarmentPhaseFactory()
    factory.routes = {
        "obj": InstalledOrdinaryExportRoute("synthetic-obj", profile, binding, Source(), consumer),
        "zprj": InstalledOrdinaryProjectRoute("synthetic-project", ProjectSource()),
    }
    output = SimpleNamespace(
        formats=["obj"],
        retopology=False,
        skinned=False,
        editable_project=True,
        require_consumer=require_consumer,
        consumer_id="synthetic-reader" if require_consumer else None,
        mesh_quality=SimpleNamespace(metrics=rules, to_runtime_profile=lambda: quality),
    )
    domain_plan = SimpleNamespace(
        plan_sha256="e" * 64,
        spec=SimpleNamespace(
            garment_id="test", panels=[SimpleNamespace(id="front")], output_profile=output
        ),
    )
    observed = factory.observe(scope, domain_plan.spec, existing_patterns=[])
    assert not observed["blockers"]
    base = {
        "operations": [
            {
                "kind": "workflow",
                "workflow": "observe_pattern_binding",
                "capability_id": "workflow.observe_pattern_binding",
                "module": None,
                "function": None,
                "args": [],
                "kwargs": {"_native_call_budget": 100},
            }
        ],
        "stage_ids": ["bind"],
        "stage_phases": ["bind"],
        "native_call_budget": {
            "contract": "actual_native_calls_v1",
            "limit": 100,
            "scope": "authoring_job_native_calls",
            "prepare_discovery_included": False,
        },
    }
    compiled, handled, blockers = factory.append(
        domain_plan, base, observed, output_root=root / "outputs"
    )
    assert not blockers and handled == {"final_quality", "consumer_verify", "export"}
    if not require_consumer:
        assert compiled[KEY]["rows"][0]["profile"]["consumer_id"] is None
        assert compiled[KEY]["rows"][0]["profile"]["consumer_expectation"] is None
    transformed = with_admission_stages(compiled)
    assert transformed["stage_ids"][-1] == "garment:final_export:zprj"
    assert transformed["operations"][-1]["kwargs"]["_native_call_budget"] == {
        "$native_budget_ref": {"stage_id": transformed["stage_ids"][-2], "field": "remaining"}
    }
    # Isolate final frozen operations, retaining the real whole-parent
    # admission/counter chain and broker child continuation for each stage.
    frozen = deepcopy(compiled)
    frozen["operations"] = frozen["operations"][1:]
    frozen["stage_ids"] = frozen["stage_ids"][1:]
    frozen["stage_phases"] = frozen["stage_phases"][1:]
    frozen["operations"][0]["kwargs"]["_native_call_budget"] = 100
    plan = {
        **with_admission_stages(frozen),
        "reference_protocol": "prior_stage_json_v1",
        "capability_key": scope["runtime_key"],
        "garment_plan_sha256": domain_plan.plan_sha256,
        "expected_document_scope": scope,
        KEY: compiled[KEY],
    }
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
    approval["signature"] = sign_mapping(approval, secret)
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
    parent = store.submit_intent("authoring.garment", request, intent_id="intent")
    store.transition(parent["job_id"], "running")
    job = {
        "job_id": parent["job_id"],
        "kind": "authoring.garment",
        "request": request,
        "policy": grant,
    }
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
    host = SimpleNamespace(
        domain_factories={"ordinary_garment_phases": factory}, close=lambda: None
    )
    plugin = {"__name__": "ordinary_frozen_boundary", "__file__": str(plugin_path)}
    exec(compile(tree, str(plugin_path), "exec"), plugin)
    plugin["_dispatch_state"]().update(instance=instance, document_id="doc", document_epoch=4)
    plugin.update(
        _authoring_observation=lambda: observation,
        _targets_process=lambda *a, **k: True,
        _scene_fingerprint=lambda: None,
        _running_in_md=lambda: True,
    )

    def export(path, option):
        calls.append(path)
        Path(path).write_text(
            "o front\nv 0 0 0\nv 100 0 0\nv 0 150 0\n"
            "vt .1 .1\nvt .8 .1\nvt .1 .8\nvn 0 0 1\nf 1/1/1 2/2/1 3/3/1\n"
        )
        return [path]

    export.__doc__ = "ExportOBJW(arg0: str, arg1: Marvelous::ImportExportOption) -> List[str]"

    def project(path, thumbnail):
        calls.append(path)
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("garment.xml", '<garment><panel id="front"/></garment>')
            archive.writestr(
                "clofiles.json", json.dumps({"garment.xml": "C:/synthetic/garment.xml"})
            )
        return path

    project.__doc__ = "ExportZPrjW(arg0: str, arg1: bool) -> str"
    sdk = SimpleNamespace(ExportOBJW=export, ExportZPrjW=project)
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
        secret=secret,
        requests_dir=runtime / "requests",
        responses_dir=runtime / "responses",
    )
    monkeypatch.setattr(client, "_process_state", lambda *args: "alive")
    import marvd_mcp.bootstrap as bootstrap

    monkeypatch.setattr(bootstrap, "create_windows_runtime", lambda path: host)
    for index in range(len(plan["operations"])):
        operation = authoring.resolve_operation(plan, index, attempt["context"]["confirmed_prefix"])
        if attempt["job_id"] != parent["job_id"]:
            store.transition(attempt["job_id"], "running")
        prepare_ordinary_phase(job, attempt, operation, runtime=host, store=store)
        prepared = client.prepare_request(
            DispatchOperation.model_validate(operation),
            Risk.READ_ONLY if index % 2 == 0 else Risk.MUTATING,
            timeout=2,
            ownership_context=authoring.wire_context(job, attempt),
        )
        envelope = prepared.envelope
        envelope["target_instance"] = instance
        envelope["signature"] = sign_mapping(envelope, secret)
        prepared = PreparedDispatch(canonical_json_bytes(envelope))
        dispatch = store.record_prepared(
            attempt["id"], envelope, expected_version=attempt["version"]
        )
        result = client.submit_prepared(prepared, journal_dispatch_id=dispatch["id"])
        assert result["status"] == "ok", result.get("error") or result
        raw = read_json(runtime / "responses" / (prepared.request_id + ".json"))
        current = store.inspect_attempt(attempt["id"])
        store.settle_attempt(
            attempt["id"],
            request_id=prepared.request_id,
            receipt=raw,
            expected_version=current["version"],
            validate_receipt=lambda e, r, c: authoring.authenticated_settlement(
                e, r, c, secret=secret, plan=plan
            ),
        )
        settled = store.inspect_attempt(attempt["id"])
        terminal = authoring._continue_or_finish(job, settled, store=store)
        if "attempt_id" not in terminal:
            break
        assert store.status(parent["job_id"])["state"] == "running"
        attempt = store.inspect_attempt(terminal["attempt_id"])
    if interrupt:
        assert terminal["state"] == "unknown", terminal
        saved, _ = _progress(
            JobStore(root / "broker"), parent["job_id"], "frozen_eval:garment:final_export:obj"
        )
        assert saved["state"] == "started"  # Survives the terminal result replacement.
        again = evaluate_ordinary_phase(job, settled, store=store)
        assert again["reason_code"] == "GARMENT_CONSUMER_STARTED_OBSERVE_ONLY"
        assert len(calls) == len(consumers) == 1  # No project after unknown mesh consumer.
    else:
        assert terminal["state"] == "completed" and terminal["result"]["quality_state"] == "pass", (
            terminal
        )
        assert terminal["result"]["delivery_state"] == "verified"
        assert terminal["result"]["native_call_budget"]["used"] == len(options) + 3
        assert evaluate_ordinary_phase(job, settled, store=store) is None
        summary = ordinary_phase_summary(job, store=store)
        assert summary["frozen_export_evaluations"][0]["verification"]["levels"]["consumer"] == (
            "passed" if require_consumer else "not_tested"
        )
        assert summary["frozen_export_evaluations"][1]["editable_state"] == "pass"
        assert len(calls) == 2 and len(consumers) == int(require_consumer)
        Path(calls[0]).write_text(Path(calls[0]).read_text() + "# external edit\n")
        assert ordinary_phase_summary(job, store=store)["delivery_state"] == "unverified"
        assert len(calls) == 2 and len(consumers) == int(
            require_consumer
        )  # No native or consumer replay.
