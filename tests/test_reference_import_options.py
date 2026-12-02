from copy import deepcopy
from uuid import uuid4

import pytest

from marvd_mcp.calibration_completion import reference_import_operation
from marvd_mcp.known_reference_fixture import reference_payloads
from marvd_mcp.security import sign_mapping
from marvd_mcp.shared import native_call_budget as budget
from marvd_mcp.shared.calibration_options import CALL_LIMIT, WORKFLOW
from marvd_mcp.shared.calibration_scope import document_scope
from marvd_mcp.shared.codec import canonical_bytes, digest
from marvd_mcp.static_avatar_import import _ESSENTIAL, SIGNATURE


@pytest.fixture
def ordinary_sources(tmp_path, monkeypatch):
    from marvd_mcp import config

    monkeypatch.setattr(config, "STATE_ROOT", tmp_path)
    secret = bytes(range(32))
    (tmp_path / "secret.bin").write_bytes(secret)
    instance = {"pid": 72, "process_start_time": 93, "plugin_session_nonce": "test"}
    authoring = {
        "instance": instance,
        "plugin_generation": "test",
        "scene": {"version": "test"},
        "document_id": str(uuid4()),
        "document_epoch": 0,
    }
    scope = document_scope(authoring)
    descriptors = sorted(_ESSENTIAL)
    manifest = {
        "authoring": authoring,
        "state_root": str(tmp_path),
        "modules": {
            "import_api": {
                "available": True,
                "functions": [
                    {"name": "ImportOBJW", "signatures": [SIGNATURE]},
                ],
            }
        },
        "option_types": [{"name": "ImportExportOption", "fields": descriptors}],
    }

    def record(workflow, kwargs, result, extras):
        identifier = str(uuid4())
        operation = {
            "kind": "workflow",
            "capability_id": "workflow." + workflow,
            "workflow": workflow,
            "args": [],
            "kwargs": kwargs,
            "module": None,
            "function": None,
        }
        common = {
            "request_id": identifier,
            "target_instance": instance,
            "target_pid": instance["pid"],
            "session_id": str(uuid4()),
            "protocol_version": 2,
        }
        request = {
            **common,
            "risk": "read_only",
            "operation": operation,
            "created_at": "2026-01-01T00:00:00Z",
            "deadline_at": "2026-01-01T00:01:00Z",
        }
        receipt = {
            **common,
            "capability_id": operation["capability_id"],
            "changed": False,
            "status": "ok",
            "effect_state": "none",
            "result": result,
            **extras,
        }
        if workflow == WORKFLOW:
            receipt["native_execution"] = {
                "contract": "ordinary_fixed_option_observation_v1",
                "operation_sha256": digest(operation),
                "source_case_sha256": None,
                "lease_id": None,
            }
        for folder, item in [("transport_requests", request), ("responses", receipt)]:
            path = tmp_path / folder / (identifier + ".json")
            path.parent.mkdir(exist_ok=True)
            item["signature"] = sign_mapping(item, secret)
            path.write_bytes(canonical_bytes(item))
        return identifier

    discovery = record("runtime_manifest", {}, manifest, {"evidence_origin": "scripted"})
    options = {
        "contract": "raw_export_option_observation_v1",
        "document_scope": scope,
        "field_errors": {},
        "descriptor_fields": descriptors,
        "descriptor_sha256": digest(descriptors),
        "physical_calibration_verified": False,
        "observed_option_types": dict(_ESSENTIAL),
        "defaults": {
            name: {"bool": False, "int": 0, "float": 1.0}[kind] for name, kind in _ESSENTIAL.items()
        },
    }

    def option_record():
        used = len(descriptors) + 1
        return record(
            WORKFLOW,
            {budget.ARGUMENT: CALL_LIMIT},
            options,
            {
                "evidence_origin": "md_native",
                "postcondition_state": "passed",
                "native_started": True,
                budget.RESULT: {
                    "contract": budget.CONTRACT,
                    "enforced": True,
                    "limit": CALL_LIMIT,
                    "used": used,
                    "remaining": CALL_LIMIT - used,
                },
            },
        )

    path = tmp_path / "axis_reference.obj"
    path.write_bytes(reference_payloads()[path.name])
    args = dict(
        runtime_manifest=deepcopy(manifest),
        reference_path=path,
        runtime_root=tmp_path,
        manifest_request_id=discovery,
        options_request_id=option_record(),
        expected_scope=deepcopy(scope),
    )
    return args, options, option_record


def test_reference_options_are_taken_from_originals(ordinary_sources):
    args, _, _ = ordinary_sources
    result = reference_import_operation(**args)
    fields = result["operation"]["args"][1]["fields"]
    assert set(fields) == set(_ESSENTIAL)
    assert fields["ImportObjectType"] == 0 and fields["scale"] == 1.0
    assert fields["bAdd"] is True and fields["bAutoTranslate"] is False
    assert result["runtime_key"] == args["expected_scope"]["runtime_key"]
    assert [row["request_id"] for row in result["source_receipts"]] == [
        args["manifest_request_id"],
        args["options_request_id"],
    ]
    assert result["native_call_performed"] is result["physical_calibration_verified"] is False


def test_reference_submission_freezes_native_budget_and_binding(ordinary_sources):
    from types import SimpleNamespace

    from marvd_mcp.calibration_journey import submit_reference_import_job
    from marvd_mcp.shared.api_returns import evaluate_api_return, resolve_return_contract

    args, _, _ = ordinary_sources
    engine = SimpleNamespace(
        context=SimpleNamespace(state_root=args.pop("runtime_root")),
        registry={"api.import_api.ImportOBJW": object()},
        authoring_submission=lambda plan, **kwargs: budget.with_admission_stages(plan),
    )
    plan = submit_reference_import_job(
        engine,
        **args,
        intent_id=str(uuid4()),
        pid=args["expected_scope"]["instance"]["pid"],
        approved_import_job_native_limit=120,
    )
    admission, reference = plan["stage_ids"]
    assert reference == "reference_import"
    assert budget.require_admission_plan(plan)["limit"] == 120
    assert plan["operations"][0]["kwargs"] == {budget.ARGUMENT: 120}
    assert plan["operations"][1]["kwargs"] == {budget.ARGUMENT: budget.remaining_ref(admission)}
    rule = resolve_return_contract("import_api", "ImportOBJW", SIGNATURE)
    assert evaluate_api_return(True, rule)["api_outcome"] == "success"
    assert evaluate_api_return(False, rule)["api_outcome"] == "failed"
    assert evaluate_api_return(1, rule)["api_outcome"] == "unknown"
    assert resolve_return_contract("import_api", "ImportOBJW", SIGNATURE + "x") == "Unresolved"


@pytest.mark.parametrize(
    "change, reason",
    [
        ("document", "SCOPE_OR_FIELDS_UNAVAILABLE"),
        ("runtime", "MANIFEST_CHANGED"),
        ("instance", "DISCOVERY_UNAUTHENTICATED"),
        ("descriptor", "DESCRIPTOR_MISMATCH"),
        ("catalog", "MANIFEST_CHANGED"),
        ("type", "OPTION_UNOBSERVED:scale"),
        ("relocated", "SIGNED_NATIVE_OBSERVATION_REQUIRED"),
    ],
)
def test_reference_import_refuses_mixed_observations(ordinary_sources, change, reason):
    args, source, record = ordinary_sources
    if change == "document":
        args["expected_scope"]["document_epoch"] += 1
    elif change == "runtime":
        args["expected_scope"]["runtime_key"] = "0" * 64
    elif change == "instance":
        args["expected_scope"]["instance"]["pid"] += 1
    elif change == "catalog":
        args["runtime_manifest"]["modules"]["import_api"]["functions"].clear()
    elif change == "descriptor":
        source["descriptor_fields"] = source["descriptor_fields"] + ["other"]
        source["descriptor_sha256"] = digest(source["descriptor_fields"])
        args["options_request_id"] = record()
    elif change == "type":
        source["defaults"]["scale"] = True
        args["options_request_id"] = record()
    elif change == "relocated":
        replacement = str(uuid4())
        for folder in ("transport_requests", "responses"):
            root = args["runtime_root"] / folder
            (root / (replacement + ".json")).write_bytes(
                (root / (args["options_request_id"] + ".json")).read_bytes()
            )
        args["options_request_id"] = replacement
    with pytest.raises(ValueError, match=reason):
        reference_import_operation(**args)
