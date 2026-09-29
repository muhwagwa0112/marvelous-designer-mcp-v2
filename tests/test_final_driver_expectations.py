"""Driver expectation anchors and forwarding; synthetic local inputs, no native calls."""

import json
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from marvd_mcp.qualification.native_evidence import NativeValidationContext
from marvd_mcp.qualification.source_identity import content_digest, file_reference
from marvd_mcp.shared.protocol import InstanceIdentity
from scripts import run_native_host_cases as driver


@pytest.fixture
def anchored(tmp_path, monkeypatch):
    from marvd_mcp import geometry_probe

    seal = tmp_path / "seal"
    inputs = seal / "execution-inputs"
    inputs.mkdir(parents=True)
    (inputs / "domain-profiles.json").write_text(
        json.dumps({"qualification": {"candidate": {"native_unit": "mm"}}})
    )
    from marvd_mcp.contracts import runtime_fingerprint

    runtime = {
        "md_build": "test-build",
        "python_abi": "test-abi",
        "plugin_hash": "a" * 64,
        "modules": {},
        "option_types": [],
    }
    (inputs / "runtime.json").write_text(json.dumps(runtime))
    files = [file_reference(path, seal) for path in sorted(inputs.iterdir())]
    digest = content_digest(files)
    (seal / "EXECUTION_INPUT_MANIFEST.json").write_text(
        json.dumps({"files": files, "content_sha256": digest})
    )
    driver.configure(
        driver.DriverConfig(
            Path(__file__).resolve().parents[1],
            tmp_path / "output",
            "run",
            sealed_runtime=seal / "RUNTIME_MANIFEST.json",
        )
    )
    context = NativeValidationContext(
        "run",
        "candidate",
        "a" * 40,
        runtime_fingerprint(runtime),
        InstanceIdentity(1234, "2026-09-26T00:00:00+00:00", "b" * 64, str(uuid4())),
        "authority",
        b"synthetic-secret",
        "c" * 64,
        digest,
    )
    original, copy = tmp_path / "original.zprj", tmp_path / "edit-copy.zprj"
    original.write_bytes(b"original-owned-fixture")
    copy.write_bytes(b"edited-copy")
    driver.write_receipt(
        "fixture",
        {
            "fixture": {
                "artifact": {"path": str(original), "sha256": driver.sha256_file(original)},
                "fabric_checkpoint": {"entries": []},
            }
        },
    )
    driver.write_receipt(
        "rw-049-journey",
        {
            "request": {"edits": [{"kind": "rename", "pattern_name": "front", "name": "wanted"}]},
            "artifact": {
                "source": str(original),
                "source_sha256_before": driver.sha256_file(original),
                "source_sha256_after": driver.sha256_file(original),
                "path": str(copy),
                "sha256": driver.sha256_file(copy),
            },
        },
    )
    monkeypatch.setattr(
        geometry_probe,
        "observed_pattern_unit",
        lambda *a: {"unit": "mm", "meters_per_native_unit": 0.001},
    )
    return context, seal, original, copy


def test_fixture_expectations_pin_separate_original_copy_and_approved_input(anchored):
    context, _, original, copy = anchored
    inputs, errors = driver._record_expectation_inputs(
        context, {"rw-049-readback": {"status": "completed"}}
    )
    assert not errors
    refs = inputs["RW-049"]
    assert refs["run_id"] == context.run_id and refs["candidate_id"] == context.candidate_id
    assert refs["original_source"]["sha256"] == driver.sha256_file(original)
    assert refs["reopen_artifact"]["sha256"] == driver.sha256_file(copy)
    assert refs["original_source"]["sha256"] != refs["reopen_artifact"]["sha256"]
    assert refs["fixture_profile"]["pointer"] == "/qualification/candidate"
    assert refs["fabric_checkpoint"]["pointer"] == "/fixture/fabric_checkpoint"
    approved = refs["approved_edit_request"]
    assert approved["pointer"] == "/request"
    assert (
        json.loads(Path(approved["path"]).read_bytes())["request"]["edits"][0]["name"] == "wanted"
    )
    for value in refs.values():
        if isinstance(value, dict):
            assert driver.sha256_file(value["path"]) == value["sha256"]


@pytest.mark.parametrize("target", ["original", "sealed-profile"])
def test_changed_authority_cannot_be_rehashed_into_expectation(anchored, target):
    context, seal, original, _ = anchored
    changed = original if target == "original" else seal / "execution-inputs/domain-profiles.json"
    changed.write_bytes(b"changed-after-seal")
    inputs, errors = driver._record_expectation_inputs(
        context, {"rw-049-readback": {"status": "completed"}}
    )
    assert "RW-049" not in inputs
    assert (
        "EXPECTATION_ANCHOR_HASH_MISMATCH" in errors["RW-049"]
        or "SEALED_EXPECTATION_INPUT_CHANGED" in errors["RW-049"]
    )


def test_record_forwards_expectation_inputs_before_case_projection(anchored, monkeypatch):
    import native_driver_evidence

    context, _, _, _ = anchored
    received = {}
    monkeypatch.setattr(
        driver,
        "_stage_or_none",
        lambda name: {"status": "completed"} if name == "rw-049-readback" else {},
    )
    monkeypatch.setattr(
        driver, "_install", lambda: {"state_root": "state", "authority_root": "authority"}
    )

    def measured(**kwargs):
        received.update(kwargs["expectation_inputs"])
        return [], [], kwargs["context"]

    monkeypatch.setattr(native_driver_evidence, "measured_cases", measured)
    driver.stage_record(SimpleNamespace(case_records=None), context=context)
    assert received["RW-049"]["fixture_profile"]["pointer"] == "/qualification/candidate"


def test_restore_pins_authenticated_plan_before_submitting(anchored, tmp_path, monkeypatch):
    from marvd_mcp.workflows.runner import WorkflowRunner

    context, _, original, _ = anchored
    state = tmp_path / "state"
    key = tmp_path / "secret.bin"
    key.write_bytes(context.secret)
    monkeypatch.setattr(
        driver, "_install", lambda: {"state_root": str(state), "secret_path": str(key)}
    )
    plan_id = str(uuid4())
    plan_store = WorkflowRunner(None, state / "plans", context.secret)
    before = {
        "document_id": "doc",
        "instance": context.instance.to_dict(),
        "patterns": [],
        "fabrics": [],
    }
    plan = {"id": plan_id, "snapshot": before}
    plan_store._save(plan)
    monkeypatch.setattr(driver, "_mutation_request", lambda **fields: fields)

    def submit(*args):
        checkpoint = driver._stage("restore-checkpoint-authority")
        assert checkpoint["checkpoint"]["snapshot"] == before
        plan_store._save(
            {
                **plan,
                "restore_phase": "verified",
                "restore_observed_after": {**before, "observed_at": "after"},
                "restore": {"fabric_catalog": {"index_map": {"0": 2}}},
            }
        )
        return {"job_id": "restore-job"}

    monkeypatch.setattr(driver, "_submit", submit)
    monkeypatch.setattr(
        driver,
        "_await_job",
        lambda _: {"state": "completed", "row": {"result": {"restore_phase": "verified"}}},
    )
    monkeypatch.setattr(driver, "_v4_rows", lambda _: {})
    result = driver._rollback(
        plan_id=plan_id, source=original, source_sha256=driver.sha256_file(original)
    )
    assert result["restore_observed_after"]["observed_at"] == "after"
    result["run_id"] = context.run_id
    inputs, errors = driver._record_expectation_inputs(context, {"rw-050-restore": result})
    assert not errors
    refs = inputs["RW-050"]
    assert refs["checkpoint"]["pointer"] == ""
    captured = json.loads(Path(refs["checkpoint"]["path"]).read_bytes())
    assert captured["plan_id"] == plan_id and captured["authenticated_plan"]["snapshot"] == before
    assert json.loads(Path(refs["restore_map"]["path"]).read_bytes())["restore_map"] == {"0": 2}
