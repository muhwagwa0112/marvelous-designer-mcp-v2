"""Static import closure: what a case really executes, so a source change invalidates it (R4)."""

import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from marvd_mcp.qualification.closure import (  # noqa: E402
    ClosureCache,
    ImportClosure,
    closure_cache_key,
    closure_for_tests,
    dependency_manifest_hash,
    module_file,
    module_name,
    static_closure,
)


def test_closure_follows_repository_imports():
    closure = static_closure(REPO / "tests/test_broker_control_plane.py", root=REPO)
    files = set(closure.files)
    assert "tests/test_broker_control_plane.py" in files
    for expected in (
        "src/marvd_mcp/broker/__init__.py",
        "src/marvd_mcp/broker/store.py",
        "src/marvd_mcp/broker/control.py",
        "src/marvd_mcp/cli.py",
    ):
        assert expected in files, expected
    # A module from an unrelated area is not dragged in by the walk.
    assert "src/marvd_mcp/qualification/profiles.py" not in files
    # The work order fixes depth 8. This import graph is deeper, so the walk must *report* the
    # truncation instead of pretending the closure is complete (D058).
    assert closure.truncated is True and closure.as_dict()["truncated"] is True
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


def test_closure_cache_key_covers_bytes_manifest_and_parser_version(tmp_path):
    source = tmp_path / "module.py"
    source.write_text("X = 1\n", encoding="utf-8")
    first = closure_cache_key(source, dependency_manifest_hash="m1")
    assert first == closure_cache_key(source, dependency_manifest_hash="m1")
    assert first != closure_cache_key(source, dependency_manifest_hash="m2")
    source.write_text("X = 2\n", encoding="utf-8")
    assert closure_cache_key(source, dependency_manifest_hash="m1") != first
    assert dependency_manifest_hash(files=["module.py"], root=tmp_path) != dependency_manifest_hash(
        files=[], root=tmp_path
    )


def test_dynamic_import_and_parse_error_are_reported_not_dropped(tmp_path):
    (tmp_path / "src" / "pkg").mkdir(parents=True)
    (tmp_path / "src" / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "tests").mkdir()
    test = tmp_path / "tests" / "test_flags.py"
    test.write_text(
        "import importlib\n\ndef test_x(name):\n    importlib.import_module(name)\n",
        encoding="utf-8",
    )
    flagged = static_closure(test, root=tmp_path)
    assert flagged.incomplete is True and flagged.unresolved_dynamic
    assert flagged.as_dict()["incomplete"] is True
    broken = tmp_path / "src" / "pkg" / "broken.py"
    broken.write_text("def (:\n", encoding="utf-8")
    test.write_text("from pkg import broken\n", encoding="utf-8")
    errored = static_closure(test, root=tmp_path)
    assert errored.import_error and errored.incomplete is True
    literal = tmp_path / "tests" / "test_literal.py"
    literal.write_text(
        "import importlib\n\ndef test_x():\n    importlib.import_module('json')\n", encoding="utf-8"
    )
    clean = static_closure(literal, root=tmp_path)
    assert clean.unresolved_dynamic == () and clean.incomplete is False


def test_closure_cache_reuses_only_an_unchanged_source(tmp_path):
    (tmp_path / "src" / "pkg").mkdir(parents=True)
    (tmp_path / "src" / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    source = tmp_path / "src" / "pkg" / "value.py"
    source.write_text("X = 1\n", encoding="utf-8")
    (tmp_path / "tests").mkdir()
    test = tmp_path / "tests" / "test_cache.py"
    test.write_text("from pkg import value\n", encoding="utf-8")
    cache = ClosureCache(
        manifest_provider=lambda: dependency_manifest_hash(
            files=["src/pkg/value.py"], root=tmp_path
        )
    )
    first = closure_for_tests(["tests/test_cache.py"], root=tmp_path, cache=cache)
    second = closure_for_tests(["tests/test_cache.py"], root=tmp_path, cache=cache)
    assert first.files == second.files and cache.hits == 1
    original_stat = source.stat()
    source.write_text("X = 2\n", encoding="utf-8")
    os.utime(source, ns=(original_stat.st_atime_ns, original_stat.st_mtime_ns))
    assert source.stat().st_mtime_ns == original_stat.st_mtime_ns
    third = closure_for_tests(["tests/test_cache.py"], root=tmp_path, cache=cache)
    assert third.files != first.files and cache.misses == 2


def test_closure_of_a_real_test_makes_a_source_change_decidable():
    """The point of the walk: a changed module inside the closure forces a retest, others do not."""
    sys.path.insert(0, str(REPO / "src"))
    from marvd_mcp.qualification import ApplicabilityRecord, evaluate_applicability

    closure = static_closure(REPO / "tests/test_broker_control_plane.py", root=REPO).files
    record = ApplicabilityRecord(
        case_id="AC-014",
        capability="core_readonly",
        evidence_id="ev",
        evidence_sha256="e" * 64,
        test_id="tests/test_broker_control_plane.py",
        test_revision=closure["tests/test_broker_control_plane.py"],
        assertions=("a",),
        closure=closure,
    )
    inside = evaluate_applicability(
        [record], changes={"src/marvd_mcp/broker/store.py": "different"}
    )
    assert inside["decisions"][0]["decision"] == "required_retest"
    outside = evaluate_applicability(
        [record], changes={"src/marvd_mcp/qualification/profiles.py": "different"}
    )
    assert outside["decisions"][0]["decision"] == "reuse"
