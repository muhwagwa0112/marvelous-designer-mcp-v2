"""Actual report classification from on-disk seals, raw outcomes and receipts."""

import json

import pytest

from marvd_mcp.qualification.closeout_report import evaluate_closeout
from marvd_mcp.qualification.source_identity import content_digest, file_reference
from scripts.closeout_common import write
from scripts.closeout_execution_history import observe_execution_history, render_execution_history
from scripts.closeout_package import suite_report_fields


def qualification(tmp_path):
    root = tmp_path / "qualification"
    root.mkdir()
    code = root / "source.py"
    code.write_text("measured source\n", encoding="utf-8")
    refs = [file_reference(code, root)]
    source = dict(source_commit="a" * 40, files=refs, content_sha256=content_digest(refs))
    write(root / "SOURCE_MANIFEST.json", source)
    inputs = dict(files=refs, content_sha256=content_digest(refs))
    write(root / "EXECUTION_INPUT_MANIFEST.json", inputs)
    runtime = dict(
        source_commit=source["source_commit"],
        source_content_manifest_sha256=source["content_sha256"],
        execution_inputs_sha256=inputs["content_sha256"],
    )
    suite = dict(
        selected_nodeids=["test_one", "test_two", "test_native_skip"],
        outcomes={"test_one": "passed", "test_two": "passed", "test_native_skip": "skipped"},
        collection_errors=[],
        returncode=0,
    )
    write(root / "suite.json", suite)

    def receipt(stage, argv):
        directory = root / "commands" / stage / "attempt"
        directory.mkdir(parents=True)
        (directory / "stdout.log").write_text("actual recorded command output\n", encoding="utf-8")
        (directory / "stderr.log").write_bytes(b"")
        write(
            directory / "result.json",
            dict(
                argv=argv,
                returncode=0,
                started_at="2026-09-26T09:00:00+00:00",
                finished_at="2026-09-26T09:01:00+00:00",
                stdout=file_reference(directory / "stdout.log", root),
                stderr=file_reference(directory / "stderr.log", root),
            ),
        )

    receipt(
        "full-suite",
        [
            "python",
            "-m",
            "pytest",
            "-q",
            "-p",
            "scripts.closeout_pytest_capture",
            "--junitxml=" + str(root / "suite.xml"),
        ],
    )
    stress = root / "lock-stress"
    invocation = dict(
        executable="python",
        source_commit=source["source_commit"],
        argv=["stress_desktop_input_lock.py", "--runs", "100", "--output-root", str(stress)],
    )
    write(stress / "invocation.json", invocation)
    write(
        stress / "summary.json",
        dict(
            completed_runs=100,
            passed_runs=100,
            failed_runs=0,
            source_unchanged=True,
            all_samples_passed=True,
            hundred_run_requirement_met=True,
        ),
    )
    for filename in ("source-before.json", "source-after.json"):
        write(stress / filename, {"source.py": {k: refs[0][k] for k in ("sha256", "size")}})
    receipt("new-100-lock-stress", [invocation["executable"], *invocation["argv"]])
    return dict(
        handoff={"full_suite_source_sha": source["source_commit"]},
        prior=root,
        current=root,
        active=root,
        source=source,
        runtime=runtime,
    )


def test_current_source_original_full_execution_is_not_packaging_or_native_execution(tmp_path):
    args = qualification(tmp_path)
    observed = observe_execution_history(**args)
    assert observed["history_is_final_source_verification"] is True
    assert observed["full_suite_rerun"] is True
    assert observed["stress_reexecuted"] is True
    assert observed["full_suite_counts"] == {"passed": 2, "skipped": 1}
    assert observed["execution_origin"] == "recorded_replay"
    assert observed["packaging_executed_suite"] is False
    assert observed["packaging_executed_stress"] is False
    assert observed["native_executed_now"] is False
    text = render_execution_history(observed)
    assert "Final-source full suite" in text and "2 passed, 0 failed, 1 skipped" in text
    assert "Fresh original qualification stress" in text
    assert "1274" not in text and "No final-source" not in text
    report = {
        "suite": json.loads((args["prior"] / "suite.json").read_text()),
        "axes": {},
        "cases": [],
        "existing_rw_cases": [],
        "task_results": [],
    }
    gate = evaluate_closeout(report)
    assert gate["product_ready"] is False
    assert "SUITE_OUTCOME_UNFULFILLED:test_native_skip" in gate["reasons"]


@pytest.mark.parametrize("change", ["delivery_source", "runtime_source", "execution_inputs"])
def test_changed_identity_keeps_execution_as_history(tmp_path, change):
    args = qualification(tmp_path)
    if change == "delivery_source":
        args["source"] = {**args["source"], "source_commit": "b" * 40}
    elif change == "runtime_source":
        args["runtime"] = {**args["runtime"], "source_commit": "b" * 40}
    else:
        args["runtime"] = {**args["runtime"], "execution_inputs_sha256": "f" * 64}
    observed = observe_execution_history(**args)
    assert observed["full_suite_rerun"] is False
    assert observed["history_is_final_source_verification"] is False
    assert observed["stress_reexecuted"] is False
    text = render_execution_history(observed)
    assert "Historical full suite" in text and "Preserved historical stress" in text
    assert "2 passed, 0 failed, 1 skipped" in text


def test_handoff_claim_alone_does_not_replace_command_receipt(tmp_path):
    args = qualification(tmp_path)
    args["handoff"].update(full_suite_new_execution=True, stress_source_unchanged=True)
    (args["prior"] / "commands/full-suite/attempt/result.json").unlink()
    (args["current"] / "commands/new-100-lock-stress/attempt/result.json").unlink()
    observed = observe_execution_history(**args)
    assert not observed["history_is_final_source_verification"]
    assert not observed["stress_reexecuted"]


def test_changed_command_log_cannot_support_a_current_report(tmp_path):
    args = qualification(tmp_path)
    (args["prior"] / "commands/full-suite/attempt/stdout.log").write_text(
        "changed", encoding="utf-8"
    )
    with pytest.raises(ValueError, match="QUALIFICATION_RECEIPT_LOG_CHANGED"):
        observe_execution_history(**args)


@pytest.mark.parametrize("is_current", [True, False])
def test_history_suite_maps_eligible_rows_before_report_and_keeps_native_unrun(
    tmp_path, is_current
):
    original = tmp_path / "raw"
    original.mkdir()
    nodeids = [
        "tests/test_final_native_evidence.py::test_fc005_strict_bool",
        "tests/test_delivery_package.py::test_rw_055_corruption_is_detected",
        "tests/test_fixture.py::test_fc_033_native_fixture",
        "tests/test_fixture.py::test_rw_001_native_fixture",
        "tests/test_fixture.py::test_fc_006_skipped",
    ]
    raw = dict(
        selected_nodeids=nodeids,
        outcomes={n: "skipped" if n == nodeids[-1] else "passed" for n in nodeids},
        returncode=0,
        collection_errors=[],
    )
    write(original / "suite.json", raw)
    proof = {
        **file_reference(original / "suite.json", original),
        "path": "history/original/suite.json",
    }
    selected = {
        **raw,
        "source_commit": "a" * 40,
        "final_source_verification": is_current,
        "execution_origin": "recorded_replay",
        "evidence": [proof],
    }
    history = {
        "report_fields": {"suite": selected},
        "sources": {proof["path"]: original / "suite.json"},
    }
    output = tmp_path / "delivery"
    output.mkdir()
    fields, used_proof = suite_report_fields(
        output,
        history,
        [
            {"id": "FC-005", "level": "offline"},
            {"id": "FC-033", "level": "native"},
            {"id": "FC-006", "level": "offline"},
        ],
        [{"id": "RW-055", "level": "targeted_offline"}, {"id": "RW-001", "level": "native"}],
    )
    assert not (output / "suite.json").exists()  # The original history-mode trigger.
    assert fields["suite"] is selected and used_proof == proof
    assert [r["status"] for r in fields["cases"]] == ["PASS", "NOT_RUN", "NOT_RUN"]
    assert [r["status"] for r in fields["existing_rw_cases"]] == ["PASS", "NOT_RUN"]
    assert fields["cases"][0]["evidence"] == [proof]
    assert all(r["final_source_verification"] is is_current for r in fields["cases"])
    assert (output / proof["path"]).read_bytes() == (original / "suite.json").read_bytes()
