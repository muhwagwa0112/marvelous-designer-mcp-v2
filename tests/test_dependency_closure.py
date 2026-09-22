"""Static import closure: what a case really executes, so a source change invalidates it (R4)."""
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from marvd_mcp.qualification.closure import (  # noqa: E402
    ImportClosure,
    closure_for_tests,
    merge_closures,
    module_file,
    module_name,
    static_closure,
)


def test_closure_follows_repository_imports():
    closure = static_closure(REPO / "tests/test_broker_control_plane.py", root=REPO)
    files = set(closure.files)
    assert "tests/test_broker_control_plane.py" in files
    for expected in ("src/marvd_mcp/broker/__init__.py", "src/marvd_mcp/broker/store.py",
                     "src/marvd_mcp/broker/control.py", "src/marvd_mcp/cli.py"):
        assert expected in files, expected
    # A module from an unrelated area is not dragged in by the walk.
    assert "src/marvd_mcp/qualification/profiles.py" not in files
    assert closure.truncated is False
    assert "marvd_mcp.broker.store" in closure.modules


def test_closure_includes_third_party_free_helpers_and_stops_at_the_repository():
    closure = static_closure(REPO / "tests/test_consumer_observation.py", root=REPO)
    files = set(closure.files)
    assert "scripts/verify_existing_exports.py" in files
    assert "src/marvd_mcp/artifacts/usd_mesh_consumer.py" in files
    assert all(name.startswith(("src/", "scripts/", "tests/")) for name in files)


def test_closure_is_bounded_and_reports_truncation(tmp_path):
    (tmp_path / "src" / "pkg").mkdir(parents=True)
    (tmp_path / "src" / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "tests").mkdir()
    entry = tmp_path / "tests" / "test_chain.py"
    entry.write_text("from pkg import a\n", encoding="utf-8")
    (tmp_path / "src" / "pkg" / "a.py").write_text("from pkg import b\n", encoding="utf-8")
    (tmp_path / "src" / "pkg" / "b.py").write_text("VALUE = 1\n", encoding="utf-8")
    assert static_closure(entry, root=tmp_path).truncated is False
    shallow = static_closure(entry, root=tmp_path, max_depth=0)
    assert shallow.truncated is True and set(shallow.files) == {"tests/test_chain.py"}
    limited = static_closure(entry, root=tmp_path, max_files=1)
    assert limited.truncated is True


def test_missing_test_file_contributes_nothing(tmp_path):
    assert closure_for_tests(["tests/absent.py"], root=tmp_path) == ImportClosure()
    assert module_file("marvd_mcp.broker.store", tmp_path) is None
    assert module_file("json", REPO) is None
    assert module_name(REPO / "src/marvd_mcp/broker/store.py", REPO) == "marvd_mcp.broker.store"
    assert module_name(REPO / "tests/test_x.py", REPO) == "tests.test_x"


def test_recorded_digests_win_over_the_observed_closure(tmp_path):
    observed = ImportClosure(files={"src/marvd_mcp/cli.py": "observed",
                                    "tests/test_x.py": "test"})
    merged = merge_closures({"src/marvd_mcp/cli.py": "recorded"}, observed)
    assert merged == {"src/marvd_mcp/cli.py": "recorded", "tests/test_x.py": "test"}


def test_closure_of_a_real_test_makes_a_source_change_decidable():
    """The point of the walk: a changed module inside the closure forces a retest, others do not."""
    sys.path.insert(0, str(REPO / "src"))
    from marvd_mcp.qualification import ApplicabilityRecord, evaluate_applicability

    closure = static_closure(REPO / "tests/test_broker_control_plane.py", root=REPO).files
    record = ApplicabilityRecord(case_id="AC-014", capability="core_readonly", evidence_id="ev",
                                 evidence_sha256="e" * 64,
                                 test_id="tests/test_broker_control_plane.py",
                                 test_revision=closure["tests/test_broker_control_plane.py"],
                                 assertions=("a",), closure=closure)
    inside = evaluate_applicability([record], changes={
        "src/marvd_mcp/broker/store.py": "different"})
    assert inside["decisions"][0]["decision"] == "required_retest"
    outside = evaluate_applicability([record], changes={
        "src/marvd_mcp/qualification/profiles.py": "different"})
    assert outside["decisions"][0]["decision"] == "reuse"
