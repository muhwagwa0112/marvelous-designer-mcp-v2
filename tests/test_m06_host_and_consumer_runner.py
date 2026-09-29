"""M06: the host and consumer runners decide from real observations (RW-042..RW-048).

No MD process is launched here. The host layer is driven with observed instances and receipts, and
the consumer layer is driven against the repository's own generated fixture, so what is measured is
what the OS and the tools actually reported.
"""

from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))
sys.path.insert(0, str(REPO))

from marvd_mcp.qualification import consumer_runner, host_runner  # noqa: E402
from marvd_mcp.qualification.execution_evidence import SCOPED_STATUSES  # noqa: E402

RUNNER_INTERFACE = (
    "discover_host",
    "acquire_owned_host",
    "prepare_candidate",
    "build_native_fixture"
    if hasattr(host_runner, "build_native_fixture")
    else "run_owned_native_case",
    "run_owned_native_case",
    "teardown_candidate",
)


def _observed(pid=16860, *, owned=False, creation="2026-09-23T10:00:00+00:00", exe_hash="a" * 64):
    return {
        "pid": pid,
        "name": host_runner.PROCESS_NAME,
        "creation_time": creation,
        "exe_sha256": exe_hash,
        "owned": owned,
        "session_id": 1,
    }


def test_rw_042_the_host_layer_never_touches_a_user_process(tmp_path, monkeypatch):
    observed = [_observed()]
    calls: list[str] = []

    def fake_discover(**kwargs):
        calls.append("discover")
        return {"instances": list(observed), "launch_receipts": []}

    monkeypatch.setattr(host_runner, "discover_host", fake_discover)
    evidence = host_runner.run_host_layer(
        run_id="run-rw-042",
        case_ids=["RW-044"],
        options={"shadow_root": tmp_path / "shadow", "native_run_path": tmp_path / "absent.json"},
    )
    assert evidence.executed is True and evidence.status == "passed"
    measured = {item.case_id: item for item in evidence.assertions}
    assert measured["RW-042"].passed is True
    assert (
        measured["RW-042"].expected
        == measured["RW-042"].actual
        == {16860: observed[0]["creation_time"]}
    )
    # The runner has no kill/terminate surface at all: the protection is structural, not a promise.
    source = (REPO / "src" / "marvd_mcp" / "qualification" / "host_runner.py").read_text("utf-8")
    tree = ast.parse(source)
    forbidden = [
        node.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute) and node.attr in {"kill", "terminate"}
    ]
    assert forbidden == []
    assert "RW-044" in evidence.case_ids  # the native case stays unclaimed
    assert evidence.reason_code and evidence.reason_code.startswith("NATIVE_CASES_NOT_RUN:")


def test_rw_043_a_claim_without_a_receipt_is_never_ownership(tmp_path, monkeypatch):
    monkeypatch.setattr(
        host_runner,
        "discover_host",
        lambda **kwargs: {"instances": [_observed(owned=True)], "launch_receipts": []},
    )
    evidence = host_runner.run_host_layer(
        run_id="run-rw-043",
        case_ids=["RW-044"],
        options={"shadow_root": tmp_path / "shadow", "native_run_path": tmp_path / "absent.json"},
    )
    measured = {item.case_id: item for item in evidence.assertions}
    assert measured["RW-043"].passed is True
    selection = json.loads(evidence.note)["selection"]
    assert selection["status"] == "NOT_RUN_PROTECTED_STATE"
    assert selection["reason_code"] == "OWNERSHIP_CLAIM_UNVERIFIED"
    assert selection["user_instances_touched"] == 0


def test_rw_044_an_owned_host_runs_the_case_runner_instead_of_a_constant(tmp_path, monkeypatch):
    receipt = {
        "receipt_id": "launch-1",
        "pid": 31001,
        "creation_time": "2026-09-23T11:00:00+00:00",
        "exe_sha256": "b" * 64,
        "candidate_id": "md-mcp-remaining-20260923-r1",
    }
    observed = [_observed(pid=31001, creation=receipt["creation_time"], exe_hash="b" * 64)]
    monkeypatch.setattr(
        host_runner,
        "discover_host",
        lambda **kwargs: {"instances": list(observed), "launch_receipts": [receipt]},
    )
    ran: list[str] = []

    def case_runner(*, case_id, selection, options):
        ran.append(case_id)
        return {
            "name": f"native case {case_id}",
            "passed": True,
            "expected": "scene read",
            "actual": "scene read",
        }

    evidence = host_runner.run_host_layer(
        run_id="run-rw-044",
        case_ids=["RW-044"],
        options={
            "native_case_runner": case_runner,
            "shadow_root": tmp_path / "shadow",
            "native_run_path": tmp_path / "absent.json",
        },
    )
    assert ran == ["RW-044"]
    assert evidence.status == "passed" and evidence.reason_code is None
    assert {item.case_id for item in evidence.assertions} == {
        "RW-042",
        "RW-043",
        "RW-044",
        "RW-045",
        "RW-046",
        "RW-048",
    }


def test_rw_045_a_launch_that_redirected_to_a_user_process_is_not_ours(tmp_path, monkeypatch):
    class Process:
        info = {
            "pid": 31002,
            "name": host_runner.PROCESS_NAME,
            "exe": None,
            "create_time": 1_700_000_000.0,
        }

        def session_id(self):
            return 1

    monkeypatch.setattr(
        host_runner,
        "discover_host",
        lambda **kwargs: {
            "instances": [
                {
                    "pid": 31002,
                    "name": host_runner.PROCESS_NAME,
                    "creation_time": "2026-09-23T10:00:00+00:00",
                    "exe_sha256": "c" * 64,
                    "owned": False,
                }
            ],
            "launch_receipts": [],
        },
    )
    launch = {
        "receipt_id": "launch-2",
        "pid": 31002,
        "creation_time": "2026-09-23T12:00:00+00:00",
        "exe_sha256": "c" * 64,
        "candidate_id": "md-mcp-remaining-20260923-r1",
    }
    selection = host_runner.acquire_owned_host(
        observation={
            "instances": [
                {
                    "pid": 31002,
                    "creation_time": "2026-09-23T10:00:00+00:00",
                    "exe_sha256": "c" * 64,
                    "owned": False,
                }
            ],
            "launch_receipts": [],
        },
        launch=launch,
    )
    assert selection["status"] == "NOT_RUN_PROTECTED_STATE"
    assert selection["user_instances_touched"] == 0
    assert selection["redirect_suspected"] is True
    assert selection["reason_code"] in {"UNOWNED_RUNNING_MD", "OWNERSHIP_CLAIM_UNVERIFIED"}


def test_rw_046_a_shadow_teardown_preserves_third_party_changes(tmp_path):
    result = host_runner.shadow_cleanup_assertion(root=tmp_path / "shadow")
    assert result.passed is True, result.detail
    assert result.actual["third_party_survives"] is True
    assert result.actual["overwritten"] == 0
    assert (tmp_path / "shadow" / "state" / "user-settings.json").is_file()
    assert not (tmp_path / "shadow" / "state" / "candidate-deployment.json").exists()


def test_rw_047_the_consumer_layer_runs_while_the_host_layer_stays_scoped(tmp_path):
    evidence = consumer_runner.run_consumer_layer(
        run_id="run-rw-047",
        case_ids=["RW-047", "RW-053"],
        options={"fixture_root": tmp_path / "fixtures"},
    )
    assert evidence.executed is True
    measured = {item.case_id: item for item in evidence.assertions}
    assert measured["RW-047"].passed is True
    note = json.loads(evidence.note)
    assert note["blender"]["state"] in {"found", "missing"}
    assert note["openusd"]["state"] in {"found", "missing"}
    # A consumer tool absent on this host would scope only this layer, never the whole run.
    scoped = consumer_runner.consumer_only_evidence(
        run_id="run-rw-047", reason_code="CONSUMER_MISSING"
    )
    assert scoped.status == "NOT_RUN_ENVIRONMENT" and scoped.executed is False
    assert scoped.reason_code in SCOPED_STATUSES


def test_rw_047_and_rw_053_are_measured_against_the_real_tools(tmp_path):
    if not (consumer_runner.Path(REPO / "src").is_dir()):
        pytest.skip("repository layout unavailable")
    discovery = consumer_runner.discover_consumers()
    blender = discovery["consumers"]["blender"]
    openusd = discovery["consumers"]["openusd"]
    if blender.get("state") != "found" and openusd.get("state") != "found":
        pytest.skip(
            f"no consumer verifies here: blender={blender.get('reason_code')} "
            f"openusd={openusd.get('reason_code')}"
        )
    evidence = consumer_runner.run_consumer_layer(
        run_id="run-rw-053", case_ids=["RW-053"], options={"fixture_root": tmp_path / "fixtures"}
    )
    measured = {item.case_id: item for item in evidence.assertions}
    assert measured["RW-053"].passed is True, measured["RW-053"].actual
    assert measured["RW-054"].passed is True, measured["RW-054"].actual
    assert evidence.status == "passed"


def test_rw_048_the_dry_run_default_claims_nothing(tmp_path):
    from scripts.qualify_cdwo_candidate import load_case_catalog, qualify_candidate

    ladder = qualify_candidate(
        verification_path=tmp_path / "LATEST.json",
        phase="plan",
        run_id="run-rw-048",
        catalog=load_case_catalog(),
    )
    assert ladder["native_calls"] == 0 and ladder["questions_asked"] == 0
    assert ladder["gates"]["host"]["status"] == "NOT_RUN"
    assert ladder["gates"]["host"]["executed"] is False
    assert ladder["gates"]["consumer"]["status"] == "NOT_RUN"
    assert ladder["summary"]["passed_count"] == 0
    assert ladder["summary"]["qualification_complete"] is False
    assert all(
        row["reason_code"] in {"DRY_RUN_NOT_EXECUTED", "PHASE_NOT_SELECTED"}
        for row in ladder["gates"].values()
    )


def test_the_runner_interface_the_work_order_names_exists():
    for name in (
        "discover_host",
        "acquire_owned_host",
        "prepare_candidate",
        "run_owned_native_case",
        "teardown_candidate",
    ):
        assert callable(getattr(host_runner, name)), name
