"""Related-test selection, batching and the change union (N01 CD-008/009/010/011, D057)."""

import hashlib
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from marvd_mcp.qualification import ApplicabilityRecord, evaluate_applicability  # noqa: E402
from marvd_mcp.qualification.closure import ClosureCache, static_closure  # noqa: E402
from scripts.qualify_release import (  # noqa: E402
    batched_union,
    compute_candidate_changes,
    current_case_results,
    execution_batches,
    select_tests_for_changes,
)


def test_gate_attributes_real_pytest_results_and_requires_all_witnesses(tmp_path, monkeypatch):
    from scripts import qualify_release as gate

    monkeypatch.setattr(gate, "REPO", tmp_path)
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_complete.py").write_text("def test_ok(): pass\n")
    (tests / "test_partial.py").write_text(
        "import pytest\ndef test_ok(): pass\ndef test_skip(): pytest.skip('missing fixture')\n"
    )
    (tests / "test_failure.py").write_text(
        "class TestExample:\n    def test_bad(self): assert False\n"
    )
    batch = ["tests/test_complete.py", "tests/test_partial.py", "tests/test_failure.py"]
    collected = gate.collection_smoke()["collected_nodes"]
    run = gate.run_batches([[name] for name in batch], collected_nodes=collected)
    assert not run["passed"]
    assert run["executed"] == sorted(batch)
    assert run["passed_files"] == [batch[0]]
    assert run["failed"] == [batch[2]]
    assert run["batches"][1]["skipped_files"] == [batch[1]]
    assert run["batches"][2]["failed_nodes"] == [batch[2] + "::TestExample::test_bad"]
    assert current_case_results(
        {"complete": {batch[0]}, "partial": set(batch[:2]), "broken": set(batch)},
        set(run["passed_files"]),
        set(run["failed"]),
    ) == {"complete": "passed", "broken": "failed"}

    missing_node = batch[0] + "::test_disappeared"
    incomplete = gate.run_batches([[batch[0]]], collected_nodes=collected | {missing_node})
    assert not incomplete["passed"] and not incomplete["passed_files"]
    assert incomplete["batches"][0]["missing_nodes"] == [missing_node]


def test_gate_timeout_never_counts_as_execution(monkeypatch):
    from scripts import qualify_release as gate

    def timeout(command, **kwargs):
        raise gate.subprocess.TimeoutExpired(command, timeout=1)

    monkeypatch.setattr(gate.subprocess, "run", timeout)
    file = "tests/test_unfinished.py"
    run = gate.run_batches([[file]], collected_nodes={file + "::test_work"})
    assert run["executed"] == run["passed_files"] == []
    assert not run["passed"] and run["batches"][0]["missing_files"] == [file]


def all_test_files() -> list[str]:
    return [f"tests/{path.name}" for path in sorted((REPO / "tests").glob("test_*.py"))]


def test_a_source_change_selects_only_the_tests_that_execute_it():
    selected = select_tests_for_changes({"src/marvd_mcp/broker/store.py": "changed"}, root=REPO)
    assert "tests/test_broker_control_plane.py" in selected
    assert "tests/test_broker_service.py" in selected
    assert "tests/test_dependency_closure.py" not in selected
    assert all(name.startswith("tests/test_") for name in selected)
    assert "tests/test_advanced_runtime.py" in all_test_files()  # no permanent exclusion


def test_unrelated_or_empty_changes_select_nothing():
    assert select_tests_for_changes({}, root=REPO) == []
    selected = select_tests_for_changes({"docs/architecture.md": "changed"}, root=REPO)
    # A flagged closure cannot prove independence, so exactly those tests are selected; a test with
    # a complete closure that does not touch the change stays out.
    assert static_closure(REPO / "tests/test_consumer_observation.py", root=REPO).incomplete
    assert "tests/test_consumer_observation.py" in selected
    assert "tests/test_dependency_closure.py" not in selected
    verification_cache = ClosureCache()
    assert all(verification_cache.get(REPO / name, REPO).incomplete for name in selected)
    assert set(selected) <= set(all_test_files())


def test_contract_surface_change_selects_every_test_without_a_cut():
    selected = select_tests_for_changes({"src/marvd_mcp/shared/codec.py": "changed"}, root=REPO)
    assert selected == all_test_files()
    plugin_selected = select_tests_for_changes({"plugin/marvd_mcp_v3.py": "changed"}, root=REPO)
    assert plugin_selected == selected
    assert len(selected) > 20  # the old 60-entry break is gone


def test_batches_cover_every_selected_test():
    selected = all_test_files()
    batches = execution_batches(selected, batch_size=20)
    assert all(len(batch) <= 20 for batch in batches)
    assert batched_union(batches) == selected
    assert len(batches) == -(-len(selected) // 20)
    assert execution_batches([], batch_size=20) == []
    assert execution_batches(["a"], batch_size=1) == [["a"]]


def test_an_incomplete_closure_selects_its_group(tmp_path):
    (tmp_path / "tests").mkdir()
    (tmp_path / "src").mkdir()
    test = tmp_path / "tests" / "test_dynamic.py"
    test.write_text(
        "import importlib\n\ndef test_x():\n    importlib.import_module('json')\n", encoding="utf-8"
    )
    assert select_tests_for_changes({"docs/x.md": "changed"}, root=tmp_path) == []
    test.write_text(
        "import importlib\n\ndef test_x(name):\n    importlib.import_module(name)\n",
        encoding="utf-8",
    )
    assert select_tests_for_changes({"docs/x.md": "changed"}, root=tmp_path) == [
        "tests/test_dynamic.py"
    ]


def test_closure_cache_is_keyed_by_bytes_manifest_and_parser_version(tmp_path):
    module = tmp_path / "src" / "pkg"
    module.mkdir(parents=True)
    (module / "__init__.py").write_text("", encoding="utf-8")
    entry = tmp_path / "tests"
    entry.mkdir()
    test = entry / "test_cache.py"
    test.write_text("from pkg import value\n", encoding="utf-8")
    (module / "value.py").write_text("X = 1\n", encoding="utf-8")
    cache = ClosureCache(dependency_manifest_hash="manifest-1")
    first = cache.get(test, tmp_path)
    second = cache.get(test, tmp_path)
    assert first.files == second.files and cache.hits == 1 and cache.misses == 1
    test.write_text("from pkg import value\n# changed\n", encoding="utf-8")
    third = cache.get(test, tmp_path)
    assert third.files != first.files and cache.misses == 2
    other = ClosureCache(dependency_manifest_hash="manifest-2").get(test, tmp_path)
    assert other.files == third.files


def test_changed_set_is_the_documented_union():
    # Recompute the four documented sources independently and require the union to contain them.
    import subprocess

    def git(*args: str) -> set[str]:
        completed = subprocess.run(["git", *args], cwd=REPO, capture_output=True, text=True)
        return {line.strip() for line in completed.stdout.splitlines() if line.strip()}

    start = "228a3a26272d46e2729875b3202eb9f8222e0587"  # frozen implementation start
    from_start = compute_candidate_changes(implementation_start_sha=start, root=REPO)
    committed = git("diff", "--name-only", f"{start}...HEAD", "--")
    assert committed and committed <= set(from_start)
    assert "docs/AUTONOMOUS_EXECUTION_AUTHORITY.md" in from_start  # N00 output is covered
    unstaged = git("diff", "--name-only", "--")
    staged = git("diff", "--cached", "--name-only", "--")
    untracked = git("ls-files", "--others", "--exclude-standard")
    assert (unstaged | staged | untracked) <= set(from_start)
    explicit = compute_candidate_changes(
        implementation_start_sha=start, root=REPO, explicit_paths=["docs/architecture.md"]
    )
    assert (
        explicit["docs/architecture.md"]
        == hashlib.sha256((REPO / "docs/architecture.md").read_bytes()).hexdigest()
    )


def test_explicit_changed_path_reaches_selection_and_applicability_identically():
    # One dict, handed to both consumers: selection must not see a different change set than the
    # applicability decision (CD-011). The path itself is a real repository file.
    changes = {"src/marvd_mcp/qualification/closure.py": "assumed-change", "docs/note.md": "x"}
    selected = select_tests_for_changes(changes, root=REPO)
    assert "tests/test_dependency_closure.py" in selected
    record = ApplicabilityRecord(
        case_id="AC-014",
        capability="core_readonly",
        evidence_id="ev-1",
        evidence_sha256="e" * 64,
        test_id="tests/test_dependency_closure.py",
        test_revision="rev",
        assertions=("a",),
        closure={
            "tests/test_dependency_closure.py": hashlib.sha256(
                (REPO / "tests/test_dependency_closure.py").read_bytes()
            ).hexdigest()
        },
        observed_closure={"src/marvd_mcp/qualification/closure.py": "x"},
    )
    decision = evaluate_applicability([record], changes=changes)["decisions"][0]
    assert decision["decision"] == "required_retest"
    assert decision["reason_code"] == "PROVENANCE_GAP" and decision["provenance_gap"] is True
