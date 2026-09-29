"""Distinguish measured qualification executions from packaging their records."""

from __future__ import annotations

from collections import Counter
from datetime import datetime
from pathlib import Path

from marvd_mcp.qualification.evidence_export import contained_file
from marvd_mcp.qualification.source_identity import content_digest, file_reference
from scripts.closeout_common import read


def _manifest(path):
    value = read(path)
    if not value.get("files") or content_digest(value["files"]) != value.get("content_sha256"):
        raise ValueError("QUALIFICATION_MANIFEST_INVALID:" + str(path))
    return value


def _receipts(root, stages):
    records = []
    for stage in stages:
        for path in sorted((root / "commands" / stage).glob("*/result.json")):
            value = read(path)
            if (
                type(value.get("returncode")) is not int
                or not value.get("argv")
                or not value.get("started_at")
                or not value.get("finished_at")
            ):
                continue
            if datetime.fromisoformat(value["finished_at"]) < datetime.fromisoformat(
                value["started_at"]
            ):
                raise ValueError("QUALIFICATION_RECEIPT_TIME_INVALID")
            for field in ("stdout", "stderr"):
                ref = value[field]
                actual = file_reference(contained_file(root, ref["path"]), root)
                if actual != {k: ref[k] for k in ("path", "size", "sha256")}:
                    raise ValueError("QUALIFICATION_RECEIPT_LOG_CHANGED:" + ref["path"])
            records.append((file_reference(path, root), value))
    return records


def observe_execution_history(*, handoff, prior, current, active, source, runtime):
    """No executions: bind raw outcomes/receipts to the exact source and input seal.

    A matched full selection is an execution fact, including failures and skips.
    It is not the offline/native/product gate. Packaging remains recorded_replay.
    """
    prior, current, active = map(Path, (prior, current, active))
    measured = _manifest(prior / "SOURCE_MANIFEST.json")
    measured_inputs = _manifest(prior / "EXECUTION_INPUT_MANIFEST.json")
    active_inputs = _manifest(active / "EXECUTION_INPUT_MANIFEST.json")
    if content_digest(source["files"]) != source["content_sha256"]:
        raise ValueError("DELIVERY_SOURCE_MANIFEST_INVALID")
    source_matches = (
        measured["source_commit"]
        == handoff["full_suite_source_sha"]
        == source["source_commit"]
        == runtime["source_commit"]
        and measured["files"] == source["files"]
        and runtime["source_content_manifest_sha256"] == source["content_sha256"]
    )
    inputs_match = (
        measured_inputs["files"] == active_inputs["files"]
        and runtime["execution_inputs_sha256"] == active_inputs["content_sha256"]
    )
    if source_matches and inputs_match:
        source_paths = {ref["path"] for ref in source["files"]}
        for ref in measured_inputs["files"]:
            if ref["path"] not in source_paths:
                for base in {prior, active}:
                    if file_reference(contained_file(base, ref["path"]), base) != ref:
                        raise ValueError("QUALIFICATION_EXECUTION_INPUT_CHANGED:" + ref["path"])
    suite = read(prior / "suite.json")
    selected, outcomes = suite.get("selected_nodeids", []), suite.get("outcomes", {})
    complete = (
        bool(selected)
        and len(selected) == len(set(selected))
        and set(selected) == set(outcomes)
        and all(state in {"passed", "failed", "skipped"} for state in outcomes.values())
        and not suite.get("collection_errors")
    )
    suite_receipts = []
    for ref, receipt in _receipts(prior, ("full-suite", "full-suite-final-source")):
        argv = receipt["argv"]
        if "pytest" not in argv:
            continue
        pytest_args = argv[argv.index("pytest") + 1 :]
        # Recognize the existing whole-selection runner, not a similarly named delta.
        expected = [
            "-q",
            "-p",
            "scripts.closeout_pytest_capture",
            "--junitxml=" + str(prior / "suite.xml"),
        ]
        if pytest_args == expected and receipt["returncode"] == suite.get("returncode"):
            suite_receipts.append(ref)
    final_suite = bool(source_matches and inputs_match and complete and suite_receipts)

    stress = current / "lock-stress"
    invocation, summary = read(stress / "invocation.json"), read(stress / "summary.json")
    stress_source = _manifest(current / "SOURCE_MANIFEST.json")
    stress_inputs = _manifest(current / "EXECUTION_INPUT_MANIFEST.json")
    relevant = read(stress / "source-before.json")
    source_refs = {ref["path"]: {k: ref[k] for k in ("sha256", "size")} for ref in source["files"]}
    stress_source_matches = (
        stress_source["source_commit"] == source["source_commit"] == runtime["source_commit"]
        and stress_source["files"] == source["files"]
        and runtime["source_content_manifest_sha256"] == source["content_sha256"]
        and stress_inputs["files"] == active_inputs["files"]
        and runtime["execution_inputs_sha256"] == active_inputs["content_sha256"]
        and all(source_refs.get(name) == ref for name, ref in relevant.items())
    )
    stress_receipts = []
    for ref, receipt in _receipts(
        current, ("new-100-lock-stress", "changed-source-lock-stress", "lock-stress")
    ):
        if receipt["argv"] == [invocation["executable"], *invocation["argv"]]:
            stress_receipts.append(ref)
    stress_fresh = bool(
        stress_source_matches
        and stress_receipts
        and invocation["source_commit"] == source["source_commit"]
        and invocation["argv"][-2:] == ["--output-root", str(stress)]
        and summary.get("source_unchanged") is True
        and read(stress / "source-before.json") == read(stress / "source-after.json")
    )
    stress_passed = (
        summary.get("completed_runs") == summary.get("passed_runs") == 100
        and summary.get("failed_runs") == 0
        and summary.get("all_samples_passed") is True
        and summary.get("hundred_run_requirement_met") is True
    )
    return dict(
        full_suite_counts=dict(Counter(outcomes.values())),
        full_suite_selected=len(selected),
        full_suite_returncode=suite.get("returncode"),
        full_suite_source_commit=measured["source_commit"],
        source_matches=source_matches,
        execution_inputs_match=inputs_match,
        full_suite_rerun=final_suite,
        history_is_final_source_verification=final_suite,
        full_suite_original_execution_receipts=suite_receipts,
        stress_source_commit=invocation["source_commit"],
        stress_reexecuted=stress_fresh,
        stress_original_execution_receipts=stress_receipts,
        stress_counts={
            key: summary.get(key) for key in ("completed_runs", "passed_runs", "failed_runs")
        },
        stress_passed=stress_passed,
        execution_origin="recorded_replay",
        packaging_executed_suite=False,
        packaging_executed_stress=False,
        native_executed_now=False,
    )


def render_execution_history(observed):
    counts = observed["full_suite_counts"]
    scope = (
        "Final-source full suite"
        if observed["history_is_final_source_verification"]
        else "Historical full suite"
    )
    suite = (
        f"{scope} at `{observed['full_suite_source_commit']}`: "
        f"{observed['full_suite_selected']} selected; {counts.get('passed', 0)} passed, "
        f"{counts.get('failed', 0)} failed, {counts.get('skipped', 0)} skipped. "
        "Skips are not passes and do not satisfy required native cases."
    )
    stress_scope = (
        "Fresh original qualification" if observed["stress_reexecuted"] else "Preserved historical"
    )
    stress = (
        f"{stress_scope} stress at `{observed['stress_source_commit']}`: "
        f"{observed['stress_counts']['completed_runs']} completed, "
        f"{observed['stress_counts']['passed_runs']} passed, "
        f"{observed['stress_counts']['failed_runs']} failed. "
        "Packaging replays these records; it does not rerun suite/stress or native work."
    )
    return suite + "\n\n" + stress
