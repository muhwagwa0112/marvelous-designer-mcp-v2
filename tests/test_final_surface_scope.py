"""F06 offline coverage; synthetic data never qualifies native MD cases."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import subprocess
from copy import deepcopy
from pathlib import Path

import pytest

from marvd_mcp.qualification.surface_scope import (
    SCENARIOS,
    build_matrix,
    evaluate_observations,
    observations_from_runs,
    validate_matrix,
)

REPO = Path(__file__).resolve().parents[1]
LOCK = REPO / "docs/final_closeout_20260926/inherited-scope-lock.json"


@pytest.fixture
def driver(monkeypatch):
    monkeypatch.syspath_prepend(str(REPO / "scripts"))
    spec = importlib.util.spec_from_file_location(
        "f06_driver", REPO / "scripts/run_native_surface_cases.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def arguments():
    locked = json.loads(LOCK.read_text(encoding="utf-8"))
    return dict(
        locked=locked,
        tools=locked["tools"],
        profiles=locked["profiles"],
        acceptance=json.loads(
            (REPO / "src/marvd_mcp/data/work_order_acceptance_cases.json").read_text(
                encoding="utf-8"
            )
        ),
        remaining=locked["rw"],
        surface=locked["surface"],
        official={
            "modules": {
                "rest_api": {"functions": [{"name": "CallREST"}]},
                "pattern_api": {"functions": [{"name": "GetPatternCount"}]},
            }
        },
        source_manifest_sha256="a" * 64,
        original_catalog_sha256=locked["sources"][
            "src/marvd_mcp/data/work_order_acceptance_cases.json"
        ],
    )


def test_real_create_server_inventory_and_f09_api(driver, tmp_path, monkeypatch):
    # The locked inventory is the full public registration. The default core mode intentionally
    # hides runtime tools on the offline inventory runtime, so inventory the compat surface.
    monkeypatch.setenv("MARVD_TOOL_MODE", "compat")
    result = driver.inventory_surface(REPO, LOCK, tmp_path / "inventory")
    matrix = result["matrix"]
    assert matrix["scope_delta"]["accepted"], matrix["scope_delta"]
    rows = matrix["rows"]
    locked = json.loads(LOCK.read_text(encoding="utf-8"))
    assert set(locked["tools"]) <= {r["tool"] for r in rows if r["kind"] == "tool"}
    # Tools added after the lock are inventoried as present rows; additions never violate scope.
    present = {
        r["tool"] for r in rows if r["kind"] == "tool" and r["runtime_presence"] == "present"
    }
    assert {"md_api_batch", "md_fabric_physics", "md_project_state"} <= present
    assert set(locked["profiles"]) <= {r["profile"] for r in rows if r["kind"] == "profile"}
    assert all(r["implemented"] is None for r in rows)
    assert all(r["verification"] == "NOT_RUN" for r in rows)
    assert Path(result["matrix_path"]).is_file()
    assert len(result["source_manifest_sha256"]) == 64
    assert matrix["native_executed_now"] is False
    with pytest.raises(FileExistsError):
        driver.inventory_surface(REPO, LOCK, tmp_path / "inventory")


@pytest.mark.parametrize("mutation", ["tool", "profile", "profile_case", "rw", "domain", "catalog"])
def test_scope_removal_and_change_rejected(arguments, mutation):
    args = deepcopy(arguments)
    if mutation == "tool":
        args["tools"] = args["tools"][1:]
    elif mutation == "profile":
        args["profiles"] = {k: v for k, v in args["profiles"].items() if k != "animation"}
    elif mutation == "profile_case":
        args["profiles"] = {**args["profiles"], "animation": []}
    elif mutation == "rw":
        args["remaining"] = deepcopy(args["remaining"])
        args["remaining"]["cases"][0]["expected"] = "weakened"
    elif mutation == "domain":
        args["surface"] = deepcopy(args["surface"])
        args["surface"]["conditional_domains"].append(args["surface"]["required_domains"].pop())
    else:
        args["original_catalog_sha256"] = "b" * 64
    result = build_matrix(**args)
    assert not result["scope_delta"]["accepted"]


def test_matrix_deletion_downgrade_and_route_replacement_rejected(arguments):
    reference = build_matrix(**arguments)
    for field, value in (("required", False), ("required", 1), ("route", ["fake"])):
        altered = deepcopy(reference)
        altered["rows"][0][field] = value
        assert not validate_matrix(altered, reference)["accepted"]
    altered = deepcopy(reference)
    altered["rows"].pop()
    assert not validate_matrix(altered, reference)["accepted"]


def test_catalog_presence_does_not_promote_conditional_or_implementation(arguments):
    result = build_matrix(**arguments)
    capabilities = [r for r in result["rows"] if r["kind"] == "capability"]
    assert all(r["required"] is False for r in capabilities)
    rest = next(r for r in capabilities if "rest_api" in r["id"])
    assert rest["requirement_level"] == "conditional"
    assert all(r["implemented"] is None for r in result["rows"])
    arguments["locked"]["required_capabilities"] = ["api.rest_api.CallREST"]
    promoted = build_matrix(**arguments)
    assert next(r for r in promoted["rows"] if r["id"] == rest["id"])["required"] is True


@pytest.mark.parametrize("case", ["FC-049", "FC-050", "FC-051", "FC-052"])
def test_caller_success_flags_do_not_pass(case):
    result = evaluate_observations(case, {"passed": True, "complete": True, "status": "completed"})
    assert result["observations_passed"] is False
    assert result["missing_or_invalid"]


def good_observations():
    points = [[0, 0, 0], [0.1, 0, 0], [0.1, 0.15, 0]]
    panels = [
        dict(
            id=name,
            width_mm=100,
            height_mm=150,
            before_width_mm=90,
            before_height_mm=140,
            fabric_index=i,
            arrangement=name,
        )
        for i, name in enumerate(("a", "b"))
    ]
    mesh = dict(vertices=3, dimensions=[0.1, 0.15, 0], uv_layers=1, materials=["cotton"])
    return {
        "FC-049": dict(panels=panels, seams=[dict(first="a", second="b", group=0)], avatar_count=1),
        "FC-050": dict(
            samples=[
                dict(frame=0, vertices=points),
                dict(frame=1, vertices=[[0, 0, 0.1], *points[1:]]),
            ],
            record_states=["started", "stopped"],
            simulation_states=["started", "settled", "stopped"],
            completed_steps=3,
            relations_before=["seam-a"],
            relations_after=["seam-a"],
        ),
        "FC-051": {
            name: dict(before_ids=[], after_ids=[name + "-1"], native_request_id=name + "-request")
            for name in ("trim", "graphic", "stitch", "retopology")
        },
        "FC-052": {
            **{
                fmt: dict(
                    consumer="real-consumer-test-fixture",
                    artifact_sha256="a" * 64,
                    meters_per_unit=1.0,
                    up_axis="Y",
                    meshes=[mesh],
                )
                for fmt in ("obj", "fbx", "usd")
            },
            "cache_frames": [0, 1],
        },
    }


@pytest.mark.parametrize("case", ["FC-049", "FC-050", "FC-051", "FC-052"])
def test_typed_measurements_require_every_obligation(case):
    good = good_observations()[case]
    result = evaluate_observations(case, good)
    assert result["observations_passed"] is True
    assert result["authenticity_verified"] is False
    for key in good:
        altered = deepcopy(good)
        del altered[key]
        assert evaluate_observations(case, altered)["observations_passed"] is False, key


def test_dimensions_not_area_nan_static_frames_and_fake_object_bool_rejected():
    good = good_observations()
    good["FC-049"]["panels"][0].update(width_mm=75, height_mm=200)
    assert not evaluate_observations("FC-049", good["FC-049"])["observations_passed"]
    good["FC-050"]["samples"][0]["vertices"][0][0] = float("nan")
    assert not evaluate_observations("FC-050", good["FC-050"])["observations_passed"]
    good["FC-051"]["trim"]["after_ids"] = True
    assert not evaluate_observations("FC-051", good["FC-051"])["observations_passed"]
    good["FC-052"]["obj"]["meshes"][0]["vertices"] = True
    assert not evaluate_observations("FC-052", good["FC-052"])["observations_passed"]


def test_failed_journey_or_completed_flag_cannot_supply_observations():
    for status in ("FAILED", "OBSERVED_UNQUALIFIED"):
        observed = observations_from_runs(
            [
                {
                    "scenario": {"id": "simulation"},
                    "status": status,
                    "raw": {"result": {"passed": True, "complete": True}},
                }
            ]
        )
        assert not evaluate_observations("FC-050", observed["FC-050"])["observations_passed"]


def test_scenarios_preserve_all_requested_native_domains():
    domains = {d for s in SCENARIOS for d in s["domains"]}
    assert {
        "pattern",
        "sewing",
        "fabric",
        "arrangement",
        "simulation",
        "animation",
        "export",
        "trim",
        "graphic",
        "stitch",
        "retopology",
        "image_pattern",
    } <= domains
    assert {s["id"] for s in SCENARIOS} >= {"export_obj", "export_fbx", "export_usd"}


def test_protected_host_stops_before_process_or_mcp(driver, tmp_path, monkeypatch):
    def refuse(_):
        raise ValueError("NOT_RUN_PROTECTED_STATE:UNOWNED_RUNNING_MD")

    monkeypatch.setattr(driver, "require_live_candidate", refuse)

    def forbidden(*args, **kwargs):
        pytest.fail("must not spawn on ownership refusal")

    monkeypatch.setattr(subprocess, "Popen", forbidden)
    result = driver.execute_scenario(SCENARIOS[0], {}, tmp_path / "protected", REPO)
    assert result["status"] == "NOT_RUN"
    assert result["native_executed_now"] is False


def test_broker_submission_is_waited_and_not_replayed(driver):
    class Response:
        isError = False

        def __init__(self, value):
            self.structuredContent = value

    class Client:
        def __init__(self):
            self.calls = []

        async def call_tool(self, name, args):
            self.calls.append(name)
            return Response(
                {"status": "submitted", "job_id": "j1"}
                if len(self.calls) == 1
                else {"state": "completed", "result": {"native_value": 7}}
            )

    client = Client()
    result = asyncio.run(driver.settled_call(client, "md_domain_run", {}, []))
    assert result == {"native_value": 7}
    assert client.calls == ["md_domain_run", "md_broker_status"]


@pytest.fixture
def signed_surface():
    """Real v4 signing/verifying with a synthetic test key; not native MD proof."""
    import hashlib
    from uuid import uuid4

    from marvd_mcp.qualification.native_evidence import NativeValidationContext
    from marvd_mcp.qualification.surface_scope import SURFACE_CASE_STAGES
    from marvd_mcp.shared.codec import NativeCodec
    from marvd_mcp.shared.command_v4 import envelope_v4, make_receipt_v4, parse_command
    from marvd_mcp.shared.fence import FenceV4
    from marvd_mcp.shared.protocol import InstanceIdentity, signed

    secret = b"f06-synthetic-key-not-a-native-qualification"
    instance = InstanceIdentity(123, "2026-09-26T00:00:00+00:00", "a" * 64, str(uuid4()))
    context = NativeValidationContext(
        "surface-run",
        "candidate",
        "b" * 40,
        "runtime",
        instance,
        "test-authority",
        secret,
        "c" * 64,
        "d" * 64,
    )
    proof = {
        key: getattr(context, key)
        for key in (
            "run_id",
            "candidate_id",
            "source_commit",
            "runtime_fingerprint",
            "source_content_manifest_sha256",
            "execution_inputs_sha256",
        )
    }
    proof.update(execution_origin="live", cases=[])
    files, bindings = {}, {}

    def put(path, value):
        data = json.dumps(value, allow_nan=False).encode()
        files[path] = data
        return dict(path=path, sha256=hashlib.sha256(data).hexdigest(), size=len(data))

    observations = good_observations()
    for case, stages in SURFACE_CASE_STAGES.items():
        row = dict(case_id=case, stages={})
        bindings[case] = {}
        hashes = []
        for stage, fields in stages.items():
            rid = str(uuid4())
            capability = "api.pattern_api.GetPatternInputInformation"
            request = signed(
                dict(
                    protocol_version=3,
                    request_id=rid,
                    session_id=str(uuid4()),
                    instance=instance.to_dict(),
                    document_id="doc",
                    transaction_id=str(uuid4()),
                    prepared_action_id=str(uuid4()),
                    plan_sha256="e" * 64,
                    config_sha256="f" * 64,
                    contract_sha256="1" * 64,
                    deadline_at="2026-09-25T00:00:00Z",
                    operation=dict(
                        kind="api",
                        capability_id=capability,
                        module="pattern_api",
                        function="GetPatternInputInformation",
                        workflow=None,
                        args=[0],
                        kwargs={},
                    ),
                ),
                secret,
            )
            fence = FenceV4(1, str(uuid4()), str(uuid4()), "job", stage, rid, 1, "2" * 64)
            wire = envelope_v4(
                request, fence=fence, broker_root=context.authority_root, secret=secret
            )
            parsed = parse_command(
                wire,
                secret,
                instance=instance,
                authority_root=context.authority_root,
                authorize_entry=False,
            )
            returned = {k: observations[case][k] for k in fields}
            artifact_refs, native_artifacts = [], []
            if case == "FC-051":
                returned[stage]["native_request_id"] = rid
            if case == "FC-052" and stage in {"obj", "fbx", "usd"}:
                artifact = put(f"{case}-{stage}-artifact.json", {"synthetic_test_artifact": stage})
                artifact["original_path"] = "owned-" + stage + "." + stage
                artifact_refs.append(artifact)
                native_artifacts.append(
                    {
                        "path": artifact["original_path"],
                        "sha256": artifact["sha256"],
                        "verification_level": "presence",
                    }
                )
                returned[stage]["artifact_sha256"] = artifact["sha256"]
            outcome = dict(
                protocol_version=3,
                request_id=rid,
                transport_state="responded",
                api_outcome="success",
                postcondition_state="passed",
                effect_state="none",
                native_started=True,
                reason_code=None,
                result=NativeCodec().encode({"native_return": returned}),
                evidence_origin="md_native",
                artifacts=native_artifacts,
            )
            receipt = make_receipt_v4(
                parsed,
                outcome,
                secret=secret,
                native_entry_state="returned",
                physical_instance_key=instance.key,
                plugin_nonce=instance.plugin_session_nonce,
                document_id="doc",
            )
            row["stages"][stage] = {
                "commands": [
                    {
                        "command": put(f"{case}-{stage}-command.json", wire),
                        "receipt": put(f"{case}-{stage}-receipt.json", receipt),
                    }
                ],
                "artifacts": artifact_refs,
            }
            bindings[case][stage] = [
                dict(
                    command_sha256=parsed.command_sha256,
                    capability_id=capability,
                    config_sha256="f" * 64,
                    job_id="job",
                    projections=[
                        dict(target=k, source="result", path=["native_return", k])
                        for k in sorted(fields)
                    ],
                )
            ]
            hashes.append(parsed.command_sha256)
        context.command_sha256_by_case[case] = hashes
        proof["cases"].append(row)
    return proof, context, bindings, files


def test_authenticated_surface_can_pass_update_matrix_and_exit_zero(signed_surface, arguments):
    from marvd_mcp.qualification.surface_scope import (
        qualify_surface_proof,
        surface_exit_code,
        update_surface_evidence,
    )

    proof, context, bindings, files = signed_surface
    qualified = qualify_surface_proof(
        proof, context=context, stage_bindings=bindings, read_evidence=files.__getitem__
    )
    assert all(row["status"] == "PASS" for row in qualified.values()), qualified
    assert all(
        row["authenticity_verified"] and row["observations_passed"] for row in qualified.values()
    )
    matrix = build_matrix(**arguments)
    updated = update_surface_evidence(matrix, qualified)
    pattern = next(r for r in updated["rows"] if r["id"] == "domain:pattern")
    assert pattern["verification"] == "CASE_VERIFIED" and pattern["evidence"]
    assert all(r["verification"] == "NOT_RUN" for r in updated["rows"] if r["kind"] == "profile")
    assert matrix["rows"][0]["verification"] == "NOT_RUN"
    assert surface_exit_code(matrix, qualified, native_requested=True) == 0


@pytest.mark.parametrize(
    "change",
    [
        "signature",
        "command",
        "stage",
        "instance",
        "nonce",
        "source",
        "candidate",
        "runtime",
        "unsigned_actual",
        "projection",
        "outcome",
    ],
)
def test_surface_authentication_rejects_tamper_and_does_not_promote_matrix(
    signed_surface, arguments, change
):
    import hashlib
    from dataclasses import replace

    from marvd_mcp.qualification.surface_scope import (
        qualify_surface_proof,
        surface_exit_code,
        update_surface_evidence,
    )
    from marvd_mcp.shared.protocol import signed

    proof, context, bindings, files = signed_surface
    stage = proof["cases"][0]["stages"]["garment"]
    ref = stage["commands"][0]["receipt"]
    receipt = json.loads(files[ref["path"]])
    if change in {"source", "candidate", "runtime"}:
        key = {
            "source": "source_content_manifest_sha256",
            "candidate": "candidate_id",
            "runtime": "runtime_fingerprint",
        }[change]
        proof[key] = "wrong"
        with pytest.raises(ValueError, match="BINDING_MISMATCH"):
            qualify_surface_proof(
                proof, context=context, stage_bindings=bindings, read_evidence=files.__getitem__
            )
        return
    if change == "signature":
        receipt["signature"] = "0" * 64
    elif change in {"instance", "nonce"}:
        receipt["physical_instance_key" if change == "instance" else "plugin_nonce"] = "wrong"
        receipt = signed({k: v for k, v in receipt.items() if k != "signature"}, context.secret)
    elif change == "outcome":
        receipt["operation_result"]["evidence_origin"] = "synthetic"
        receipt = signed({k: v for k, v in receipt.items() if k != "signature"}, context.secret)
    elif change == "command":
        context = replace(
            context, command_sha256_by_case={**context.command_sha256_by_case, "FC-049": ["0" * 64]}
        )
    elif change == "stage":
        del proof["cases"][0]["stages"]["garment"]
    elif change == "projection":
        bindings["FC-049"]["garment"][0]["projections"][0]["path"] = ["passed"]
    elif change == "unsigned_actual":
        proof["cases"][0].update(actual=good_observations()["FC-049"], passed=True)
        stage["commands"] = []
    data = json.dumps(receipt).encode()
    files[ref["path"]] = data
    ref.update(sha256=hashlib.sha256(data).hexdigest(), size=len(data))
    result = qualify_surface_proof(
        proof, context=context, stage_bindings=bindings, read_evidence=files.__getitem__
    )
    assert result["FC-049"]["status"] == "UNQUALIFIED", result
    matrix = build_matrix(**arguments)
    updated = update_surface_evidence(matrix, result)
    assert (
        next(r for r in updated["rows"] if r["id"] == "domain:pattern")["verification"] == "NOT_RUN"
    )
    assert surface_exit_code(matrix, result, native_requested=True) == 1


def test_authentic_but_semantically_false_is_fail(signed_surface):
    import hashlib

    from marvd_mcp.qualification.surface_scope import qualify_surface_proof
    from marvd_mcp.shared.codec import NativeCodec
    from marvd_mcp.shared.protocol import signed

    proof, context, bindings, files = signed_surface
    ref = proof["cases"][0]["stages"]["garment"]["commands"][0]["receipt"]
    receipt = json.loads(files[ref["path"]])
    raw = NativeCodec().decode(receipt["operation_result"]["result"])
    raw["native_return"]["panels"][0]["width_mm"] = 75
    receipt["operation_result"]["result"] = NativeCodec().encode(raw)
    receipt = signed({k: v for k, v in receipt.items() if k != "signature"}, context.secret)
    data = json.dumps(receipt).encode()
    files[ref["path"]] = data
    ref.update(sha256=hashlib.sha256(data).hexdigest(), size=len(data))
    result = qualify_surface_proof(
        proof, context=context, stage_bindings=bindings, read_evidence=files.__getitem__
    )
    assert result["FC-049"]["authenticity_verified"] is True
    assert result["FC-049"]["status"] == "FAIL"


def test_cli_qualification_pass_exit_and_portable_matrix(
    driver, signed_surface, arguments, tmp_path, monkeypatch
):
    from marvd_mcp.qualification.surface_scope import qualify_surface_proof

    proof, context, bindings, files = signed_surface
    proof_root = tmp_path / "original-proof"
    proof_root.mkdir()
    for name, content in files.items():
        (proof_root / name).write_bytes(content)
    authenticated = qualify_surface_proof(
        proof, context=context, stage_bindings=bindings, read_evidence=files.__getitem__
    )
    for case in authenticated.values():
        case["evidence_export_root"] = str(proof_root)

    # Native protocol validation above is real; the original-host filesystem loader
    # and inventory are injected so this CLI test never touches an installed MD/key.
    async def inventory(*args):
        return build_matrix(**arguments)

    monkeypatch.setattr(driver, "inventory", inventory)
    monkeypatch.setattr(driver, "qualify_recorded_surface", lambda *a, **k: deepcopy(authenticated))

    def forbidden(*args, **kwargs):
        pytest.fail("read-only qualification must not execute native scenarios")

    monkeypatch.setattr(driver, "execute_scenario", forbidden)
    scope = tmp_path / "scope.json"
    scope.write_text(json.dumps(arguments["surface"]))
    lock = tmp_path / "lock.json"
    lock.write_text(json.dumps(arguments["locked"]))
    monkeypatch.setattr(
        driver.sys,
        "argv",
        [
            "surface",
            "--qualify-proof",
            "--run-id",
            "qualification-test",
            "--scope-lock",
            str(lock),
            "--surface-scope",
            str(scope),
            "--output-root",
            str(tmp_path / "output"),
        ],
    )
    assert driver.main() == 0
    result_root = tmp_path / "output/qualification-test"
    cases = json.loads((result_root / "case-results.json").read_text())
    assert all(cases[c]["status"] == "PASS" for c in bindings)
    assert all(cases[c]["native_executed_now"] is False for c in bindings)
    matrix = json.loads((result_root / "SURFACE_MATRIX.evidence.json").read_text(encoding="utf-8"))
    evidence = next(r for r in matrix["rows"] if r["id"] == "domain:pattern")["evidence"]
    assert evidence and all((result_root / r["path"]).is_file() for r in evidence)


def test_qualification_loader_rejects_unsealed_source_before_secret(driver, tmp_path, monkeypatch):
    from marvd_mcp.qualification import source_identity

    source = {"source_commit": "a" * 40, "files": [{"path": "a.py", "sha256": "b" * 64, "size": 1}]}
    source["content_sha256"] = source_identity.content_digest(source["files"])
    runtime = {
        "source_commit": source["source_commit"],
        "source_content_manifest_sha256": source["content_sha256"],
        "execution_inputs_sha256": source["content_sha256"],
        "runtime_fingerprint": "runtime",
    }
    runtime["candidate_id"] = source_identity.content_digest(runtime)
    inputs = {"candidate_id": runtime["candidate_id"]}
    for key, value in (("runtime_manifest", runtime), ("source_manifest", source)):
        path = tmp_path / (key + ".json")
        path.write_text(json.dumps(value))
        inputs[key] = {"path": str(path), "sha256": driver.file_identity(path)["sha256"]}
    altered = deepcopy(source)
    altered["files"][0]["sha256"] = "c" * 64
    altered["content_sha256"] = source_identity.content_digest(altered["files"])
    monkeypatch.setattr(source_identity, "source_manifest", lambda repo: altered)
    with pytest.raises(ValueError, match="EXECUTION_INPUTS_CHANGED_RESEAL_REQUIRED"):
        driver.qualify_recorded_surface(inputs, tmp_path)


@pytest.mark.parametrize("kind", ["consumer_hash", "object_request", "failed_postcondition"])
def test_signed_but_wrong_stage_correlations_refused(signed_surface, kind):
    import hashlib

    from marvd_mcp.qualification.surface_scope import qualify_surface_proof
    from marvd_mcp.shared.codec import NativeCodec
    from marvd_mcp.shared.protocol import signed

    proof, context, bindings, files = signed_surface
    index, stage = (
        (3, "obj")
        if kind == "consumer_hash"
        else (2, "trim")
        if kind == "object_request"
        else (0, "garment")
    )
    ref = proof["cases"][index]["stages"][stage]["commands"][0]["receipt"]
    receipt = json.loads(files[ref["path"]])
    decoded = NativeCodec().decode(receipt["operation_result"]["result"])
    if kind == "consumer_hash":
        decoded["native_return"]["obj"]["artifact_sha256"] = "0" * 64
    elif kind == "object_request":
        decoded["native_return"]["trim"]["native_request_id"] = "foreign-request"
    else:
        receipt["postcondition_state"] = receipt["operation_result"]["postcondition_state"] = (
            "failed"
        )
    receipt["operation_result"]["result"] = NativeCodec().encode(decoded)
    receipt = signed({k: v for k, v in receipt.items() if k != "signature"}, context.secret)
    raw = json.dumps(receipt).encode()
    files[ref["path"]] = raw
    ref.update(sha256=hashlib.sha256(raw).hexdigest(), size=len(raw))
    qualified = qualify_surface_proof(
        proof, context=context, stage_bindings=bindings, read_evidence=files.__getitem__
    )
    assert qualified[proof["cases"][index]["case_id"]]["status"] == "UNQUALIFIED"


@pytest.fixture
def current_producer_fixture(driver, signed_surface, tmp_path, monkeypatch):
    """Actual v4 DB schema/wire/signatures; host and native calls remain synthetic."""
    import sqlite3

    import native_surface_evidence as producer_module

    from marvd_mcp.qualification.source_identity import content_digest
    from marvd_mcp.state.migrations import V4_TABLES

    proof, context, bindings, files = signed_surface
    native_root = tmp_path / "native"
    native_root.mkdir()
    monkeypatch.chdir(native_root)
    database = native_root / "state-v3.sqlite3"
    with sqlite3.connect(database) as db:
        db.execute(V4_TABLES["commands_v4"])
        db.execute(V4_TABLES["receipts_v4"])
    source = {"files": [{"path": "synthetic.py", "sha256": "a" * 64, "size": 1}]}
    source["content_sha256"] = content_digest(source["files"])
    runtime = {
        k: getattr(context, k)
        for k in (
            "candidate_id",
            "source_commit",
            "runtime_fingerprint",
            "source_content_manifest_sha256",
            "execution_inputs_sha256",
        )
    }
    launch = dict(
        pid=context.instance.pid,
        creation_time=context.instance.process_created_at,
        exe_sha256=context.instance.executable_identity,
        candidate_id=context.candidate_id,
    )
    sealed = dict(
        runtime=runtime,
        source=source,
        launch=launch,
        secret=context.secret,
        database=database,
        config_sha256="f" * 64,
        config={"artifact_roots": [str(native_root)]},
    )
    monkeypatch.setattr(producer_module, "source_manifest", lambda repo: source)
    selection = dict(
        status="owned", pid=context.instance.pid, proof={**launch, "receipt_id": "test-launch"}
    )
    groups = {}
    for case in proof["cases"]:
        for stage, record in case["stages"].items():
            name = {
                "FC-049": {"garment": "fabric"},
                "FC-050": {"simulation": "simulation", "recording": "recording"},
                "FC-051": {n: n for n in ("trim", "graphic", "stitch", "retopology")},
                "FC-052": {
                    "obj": "export_obj",
                    "fbx": "export_fbx",
                    "usd": "export_usd",
                    "cache": "animation",
                },
            }[case["case_id"]][stage]
            groups[name] = record
            for artifact in record.get("artifacts", []):
                (native_root / artifact["original_path"]).write_bytes(files[artifact["path"]])

    def insert(record):
        ids = []
        with sqlite3.connect(database) as db:
            for pair in record["commands"]:
                raw = files[pair["command"]["path"]]
                cmd = json.loads(raw)
                receipt_raw = files[pair["receipt"]["path"]]
                receipt = json.loads(receipt_raw)
                rid = cmd["request_id"]
                ids.append(rid)
                db.execute(
                    "INSERT INTO commands_v4(request_id,command_sha256,raw_bytes,"
                    "instance_process_key,plugin_nonce,job_id,step_id,broker_id,epoch,permit_id,"
                    "policy_hash,document_id,document_generation,state,created_at,updated_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        rid,
                        receipt["command_sha256"],
                        raw,
                        context.instance.key,
                        context.instance.plugin_session_nonce,
                        receipt["job_id"],
                        receipt["step_id"],
                        receipt["broker_id"],
                        receipt["epoch"],
                        receipt["permit_id"],
                        "2" * 64,
                        "doc",
                        1,
                        "receipted",
                        1,
                        2,
                    ),
                )
                db.execute(
                    "INSERT INTO receipts_v4(request_id,command_sha256,receipt_hash,receipt_json,"
                    "native_entry_state,transport_state,api_outcome,effect_state,written_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?)",
                    (
                        rid,
                        receipt["command_sha256"],
                        producer_module.sha(receipt_raw),
                        receipt_raw.decode(),
                        "returned",
                        "responded",
                        "success",
                        "none",
                        2,
                    ),
                )
        return ids

    inputs = {
        "candidate_id": context.candidate_id,
        "pid": context.instance.pid,
        "authority_root": context.authority_root,
    }

    def new_producer(root, run_id="fresh-run"):
        return producer_module.CurrentRunEvidence(
            inputs,
            REPO,
            root,
            run_id,
            observe_host=lambda inputs: selection,
            load_candidate=lambda inputs, repo: sealed,
        )

    return dict(
        module=producer_module,
        inputs=inputs,
        new=new_producer,
        selection=selection,
        groups=groups,
        insert=insert,
        sealed=sealed,
        files=files,
        context=context,
    )


@pytest.mark.parametrize("observation_source", ["result", "artifact", "consumer"])
def test_fresh_execute_auto_produces_and_authenticates_without_caller_proof(
    driver, current_producer_fixture, arguments, tmp_path, monkeypatch, observation_source
):
    fixture = current_producer_fixture
    real_class = fixture["module"].CurrentRunEvidence

    def construct(inputs, repo, output_root, run_id, *, observe_host):
        return real_class(
            inputs,
            repo,
            output_root,
            run_id,
            observe_host=observe_host,
            load_candidate=lambda inputs, repo: fixture["sealed"],
        )

    monkeypatch.setattr(fixture["module"], "CurrentRunEvidence", construct)
    monkeypatch.setattr(driver, "require_live_candidate", lambda inputs: fixture["selection"])

    async def inventory(*args):
        return build_matrix(**arguments)

    monkeypatch.setattr(driver, "inventory", inventory)
    scenarios = [{"id": name, "domains": []} for name in fixture["groups"]]
    monkeypatch.setattr(driver, "SCENARIOS", scenarios)

    async def native_run(scenario, inputs, root):
        from marvd_mcp.shared.codec import NativeCodec
        from marvd_mcp.shared.protocol import signed

        record = fixture["groups"][scenario["id"]]
        receipt_path = record["commands"][0]["receipt"]["path"]
        receipt = json.loads(fixture["files"][receipt_path])
        returned = NativeCodec().decode(receipt["operation_result"]["result"])["native_return"]
        consumer = None
        if observation_source == "artifact" and scenario["id"] == "fabric":
            asset = Path.cwd() / "native-readback.json"
            raw = json.dumps(returned).encode()
            asset.write_bytes(raw)
            receipt["operation_result"]["artifacts"] = [
                {
                    "path": str(asset),
                    "sha256": fixture["module"].sha(raw),
                    "verification_level": "structure",
                }
            ]
            receipt["artifacts"] = receipt["operation_result"]["artifacts"]
            receipt["operation_result"]["result"] = NativeCodec().encode({"native_return": None})
        if observation_source == "consumer" and scenario["id"].startswith("export_"):
            fmt = scenario["id"].removeprefix("export_")
            measured = returned[fmt]
            response = {
                "source_sha256": measured["artifact_sha256"],
                "format": fmt,
                "meshes": measured["meshes"],
                "scene_meters_per_unit": measured["meters_per_unit"],
            }
            response_path = root / "consumer/response.json"
            response_path.parent.mkdir()
            response_raw = json.dumps(response).encode()
            response_path.write_bytes(response_raw)
            consumer = {
                "state": "passed",
                "consumer_id": "synthetic-consumer-fixture",
                "artifact_sha256": measured["artifact_sha256"],
                "evidence_path": str(response_path),
                "response_sha256": fixture["module"].sha(response_raw),
                "evidence_origin": "installed_openusd_library"
                if fmt == "usd"
                else "installed_blender_process",
                "up_axis": "Y",
                "measurements": {
                    "format": fmt,
                    "meshes": measured["meshes"],
                    "scene_meters_per_unit": measured["meters_per_unit"],
                },
            }
            (root / "consumer-reopen.json").write_text(json.dumps(consumer), encoding="utf-8")
            receipt["operation_result"]["result"] = NativeCodec().encode({"native_return": None})
        receipt = signed(
            {k: v for k, v in receipt.items() if k != "signature"}, fixture["context"].secret
        )
        fixture["files"][receipt_path] = json.dumps(receipt).encode()
        # Newly issued IDs are obtained only after producer.begin's DB snapshot.
        ids = fixture["insert"](record)
        result = {"native_receipts": [{"request_id": rid} for rid in ids]}
        if consumer:
            result["consumer"] = consumer
        return result

    monkeypatch.setattr(driver, "run_mcp_scenario", native_run)

    def forbidden(*args, **kwargs):
        pytest.fail("fresh execution must not read caller-authored proof")

    monkeypatch.setattr(driver, "qualify_recorded_surface", forbidden)
    inputs_file = tmp_path / "fresh-inputs.json"
    inputs_file.write_text(json.dumps(fixture["inputs"]))
    assert (
        "surface_proof" not in fixture["inputs"] and "surface_validation" not in fixture["inputs"]
    )
    scope, lock = tmp_path / "surface.json", tmp_path / "lock.json"
    scope.write_text(json.dumps(arguments["surface"]))
    lock.write_text(json.dumps(arguments["locked"]))
    monkeypatch.setattr(
        driver.sys,
        "argv",
        [
            "surface",
            "--execute",
            "--run-id",
            "fresh-test",
            "--scope-lock",
            str(lock),
            "--surface-scope",
            str(scope),
            "--inputs",
            str(inputs_file),
            "--output-root",
            str(tmp_path / "output"),
        ],
    )
    assert driver.main() == 0
    root = tmp_path / "output/fresh-test"
    cases = json.loads((root / "case-results.json").read_text(encoding="utf-8"))
    assert all(cases[case]["status"] == "PASS" for case in ("FC-049", "FC-050", "FC-051", "FC-052"))
    pin = json.loads((root / "native-proof/surface-validation.json").read_text(encoding="utf-8"))
    assert all(pin["command_sha256_by_case"].values())
    assert (root / "native-proof/surface-proof.json").is_file()
    assert (root / "SURFACE_MATRIX.evidence.json").is_file()


@pytest.mark.parametrize("kind", ["old", "foreign", "missing_fields", "failed_scenario"])
def test_current_producer_keeps_genuinely_missing_or_foreign_work_unqualified(
    current_producer_fixture, tmp_path, kind
):
    f = current_producer_fixture
    record = f["groups"]["fabric"]
    if kind == "old":
        ids = f["insert"](record)
    producer = f["new"](tmp_path)
    token = producer.begin({"id": "fabric"})
    if kind != "old":
        ids = f["insert"](record)
    if kind == "missing_fields":
        # Genuine signed command captured under the wrong stage cannot fill absent
        # simulation measurement contracts by a generic completed flag.
        token["scenario"] = "simulation"
    run = {
        "status": "FAILED" if kind == "failed_scenario" else "OBSERVED_UNQUALIFIED",
        "raw": {
            "requests": [{"request_id": "unrelated" if kind == "foreign" else rid} for rid in ids]
        },
    }
    producer.finish(token, run, tmp_path)
    result = producer.finalize()
    assert all(r["status"] == "UNQUALIFIED" for r in result.values())
    gaps = json.loads((tmp_path / "native-proof/adapter-gaps.json").read_text())
    assert any(g["missing_fields"] for g in gaps)
