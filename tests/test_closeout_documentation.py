"""Document-content regressions; these are not actual FC-061 admission records."""

import json

import pytest

from marvd_mcp.qualification.source_identity import file_reference
from scripts.closeout_common import cases_from_suite
from scripts.closeout_documentation import (
    POINTER,
    inspect_source_documents,
    prepare_documentation,
    publish_documentation,
)


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


@pytest.fixture
def documents(tmp_path):
    repo, root = tmp_path / "repo", tmp_path / "delivery"
    (repo / "docs").mkdir(parents=True)
    (repo / "scripts").mkdir()
    root.mkdir()
    (repo / "README.md").write_text(
        f"# Current\n[LATEST_DELIVERY]({POINTER})\n과거 기록은 현재 후보의 검증 판정이 아닙니다\n",
        encoding="utf-8",
    )
    (repo / "docs/AUTONOMOUS_EXECUTION_AUTHORITY.md").write_text(
        f"[LATEST_DELIVERY](../{POINTER})\n"
        "실행 권한을 확대하지 않습니다. F00~F09 RW60 FC64 전체 필수 surface\n"
        "원격 push/main merge/default cutover 제외\n",
        encoding="utf-8",
    )
    source = {
        "source_commit": "a" * 40,
        "files": [
            file_reference(repo / n, repo)
            for n in ("README.md", "docs/AUTONOMOUS_EXECUTION_AUTHORITY.md")
        ],
    }
    save(root / "SOURCE_MANIFEST.json", source)
    (root / "INSTALL.md").write_text(
        "python install_candidate.py --destination new\nRollback:\n"
        "No MD launch, plugin registration, default change or native call\n",
        encoding="utf-8",
    )
    installer = (
        "import argparse\np=argparse.ArgumentParser()\n"
        "p.add_argument('--destination')\np.parse_args()\n"
    )
    (repo / "scripts/install_delivered_candidate.py").write_text(installer, encoding="utf-8")
    (root / "portable-install").mkdir()
    (root / "portable-install/install_candidate.py").write_text(installer, encoding="utf-8")
    runtime = {"source_commit": source["source_commit"], "candidate_id": "b" * 64}
    save(root / "RUNTIME_MANIFEST.json", runtime)
    save(
        root / "lock-stress/summary.json",
        {"completed_runs": 100, "passed_runs": 100, "failed_runs": 0},
    )
    save(root / "installation/relocated-reinstall.json", {"status": "passed"})
    report = {
        "source_commit": source["source_commit"],
        "suite": {
            "selected_nodeids": ["one", "two", "needs_native"],
            "outcomes": {"one": "passed", "two": "passed", "needs_native": "skipped"},
        },
    }
    save(root / "FINAL_REPORT.json", report)
    (root / "FINAL_REPORT.md").write_text("Actual report", encoding="utf-8")
    return repo, root, report, source


def test_current_document_snapshot_and_actual_cli_help(documents):
    repo, root, report, _ = documents
    paths = prepare_documentation(repo, root, report)
    proof = json.loads(paths[0].read_text(encoding="utf-8"))
    assert proof["facts"]["suite_outcomes"] == {"passed": 2, "skipped": 1}
    assert proof["installer_help"]["returncode"] == 0
    assert proof["native_executed_now"] is False
    publish_documentation(repo, root, report)
    assert (repo / POINTER).read_bytes() == (root / "LATEST_DELIVERY.md").read_bytes()


def test_changed_source_document_refused(documents):
    repo, root, report, _ = documents
    with (repo / "README.md").open("a", encoding="utf-8") as stream:
        stream.write("Changed after seal")
    with pytest.raises(ValueError, match="DOCUMENT_SOURCE_CHANGED"):
        prepare_documentation(repo, root, report)


@pytest.mark.parametrize(
    "mutation,reason",
    [
        ("link", "CURRENT_DOCUMENT_POINTER_MISMATCH"),
        ("authority", "DOCUMENT_AUTHORITY_SCOPE_CHANGED"),
    ],
)
def test_sealed_but_inconsistent_current_documents_refused(documents, mutation, reason):
    repo, root, _, source = documents
    name = "README.md" if mutation == "link" else "docs/AUTONOMOUS_EXECUTION_AUTHORITY.md"
    path = repo / name
    text = path.read_text(encoding="utf-8")
    path.write_text(
        text.replace(POINTER, "stale.md") if mutation == "link" else text.replace("RW60", "RW12"),
        encoding="utf-8",
    )
    source["files"] = [file_reference(repo / row["path"], repo) for row in source["files"]]
    with pytest.raises(ValueError, match=reason):
        inspect_source_documents(repo, source, (root / "INSTALL.md").read_text(encoding="utf-8"))


def test_final_report_fact_change_refused_before_pointer_publish(documents):
    repo, root, report, _ = documents
    prepare_documentation(repo, root, report)
    report["suite"]["outcomes"]["two"] = "failed"
    save(root / "FINAL_REPORT.json", report)
    with pytest.raises(ValueError, match="FINAL_DOCUMENT_FACTS_CHANGED"):
        publish_documentation(repo, root, report)
    assert not (repo / POINTER).exists()


def test_user_owned_latest_file_preserved(documents):
    repo, root, report, _ = documents
    prepare_documentation(repo, root, report)
    latest = repo / POINTER
    latest.parent.mkdir(parents=True)
    latest.write_text("User note", encoding="utf-8")
    with pytest.raises(ValueError, match="LATEST_DOCUMENT_NOT_GENERATED"):
        publish_documentation(repo, root, report)
    assert latest.read_text(encoding="utf-8") == "User note"


def test_unit_case_names_cannot_admit_runtime_or_current_documents():
    nodes = ["tests/test_fixture.py::test_fc029_sample", "tests/test_fixture.py::test_fc061_sample"]
    rows = cases_from_suite(
        [{"id": n, "level": "offline"} for n in ("FC-029", "FC-061")],
        {"selected_nodeids": nodes, "outcomes": dict.fromkeys(nodes, "passed")},
        {},
    )
    assert [row["status"] for row in rows] == ["NOT_RUN", "NOT_RUN"]
