"""FC-061: read current source documents and publish a factual delivery pointer.

This checks document references and rendered execution facts. It does not grant
execution authority, certify native observations, or decide product readiness.
"""

from __future__ import annotations

import os
import re
from collections import Counter
from pathlib import Path

from marvd_mcp.qualification.source_identity import file_reference
from scripts.closeout_common import command, read, write

MARKER = "<!-- marvd-mcp-generated-delivery-pointer -->"
POINTER = "artifacts/md-mcp-final-20260926/LATEST_DELIVERY.md"


def document_facts(report, runtime, stress, installation):
    suite = report["suite"]
    return {
        "source_commit": report["source_commit"],
        "runtime_source_commit": runtime["source_commit"],
        "candidate_id": runtime["candidate_id"],
        "suite_source_commit": suite.get("source_commit", report["source_commit"]),
        "suite_selected": len(suite["selected_nodeids"]),
        "suite_outcomes": dict(Counter(suite["outcomes"].values())),
        "stress_completed": stress["completed_runs"],
        "stress_passed": stress["passed_runs"],
        "stress_failed": stress["failed_runs"],
        "installation_status": installation["status"],
    }


def render_pointer(facts, prefix):
    counts = facts["suite_outcomes"]
    return (
        MARKER + "\n# 현재 로컬 납품\n\n"
        f"소스: `{facts['source_commit']}`  \n"
        f"설치 runtime 소스: `{facts['runtime_source_commit']}`  \n"
        f"후보: `{facts['candidate_id']}`\n\n"
        f"전체 suite 기록 소스: `{facts['suite_source_commit']}`. "
        f"선택 {facts['suite_selected']}개, 통과 {counts.get('passed', 0)}개, "
        f"실패 {counts.get('failed', 0)}개, skip {counts.get('skipped', 0)}개. "
        "Skip은 통과가 아닙니다.\n\n"
        f"보존된 잠금 stress: {facts['stress_completed']}회 중 "
        f"{facts['stress_passed']} 통과·{facts['stress_failed']} 실패. "
        f"설치 결과: `{facts['installation_status']}`. "
        "새 실행과 이력 재사용의 구분은 보고서와 원본 영수증을 따릅니다.\n\n"
        "Native 검증, 제품 준비 여부, 지원 범위와 미종결 기능은 최종 보고서의 "
        "독립 결과 축·required_surface·open_defects를 따릅니다. "
        "이 문서는 실행 권한을 확대하지 않습니다.\n\n"
        f"[보고서 JSON](<{prefix}FINAL_REPORT.json>) · "
        f"[보고서 Markdown](<{prefix}FINAL_REPORT.md>) · "
        f"[Runtime manifest](<{prefix}RUNTIME_MANIFEST.json>) · "
        f"[설치·rollback](<{prefix}INSTALL.md>)\n"
    )


def inspect_source_documents(repo, source, install_text):
    refs = {item["path"]: item for item in source["files"]}
    documents = []
    for name in ("README.md", "docs/AUTONOMOUS_EXECUTION_AUTHORITY.md"):
        path = repo / name
        ref = file_reference(path, repo)
        if refs.get(name) != ref:
            raise ValueError("DOCUMENT_SOURCE_CHANGED:" + name)
        text = path.read_bytes().decode("utf-8")
        first = re.search(r"\[LATEST_DELIVERY\]\(([^)]+)\)", text[:2500])
        if first is None or (path.parent / first.group(1)).resolve() != (repo / POINTER).resolve():
            raise ValueError("CURRENT_DOCUMENT_POINTER_MISMATCH:" + name)
        documents.append(
            {"source_path": name, "size": ref["size"], "sha256": ref["sha256"], "content": text}
        )
    if "과거 기록은 현재 후보의 검증 판정이 아닙니다" not in documents[0]["content"]:
        raise ValueError("DOCUMENT_HISTORY_SCOPE_MISSING")
    authority = documents[1]["content"].split("## 0.", 1)[0]
    if not all(
        token in authority
        for token in (
            "실행 권한을 확대하지",
            "F00~F09",
            "RW60",
            "FC64",
            "전체 필수 surface",
            "원격 push/main merge/default cutover",
        )
    ):
        raise ValueError("DOCUMENT_AUTHORITY_SCOPE_CHANGED")
    if not all(
        token in install_text
        for token in (
            "--destination",
            "Rollback:",
            "No MD launch, plugin registration, default change or native call",
        )
    ):
        raise ValueError("INSTALL_DOCUMENT_CONTRACT_MISSING")
    return documents


def prepare_documentation(repo: Path, root: Path, report):
    source = read(root / "SOURCE_MANIFEST.json")
    runtime = read(root / "RUNTIME_MANIFEST.json")
    if source["source_commit"] != report["source_commit"]:
        raise ValueError("DOCUMENT_REPORT_SOURCE_MISMATCH")
    install = root / "INSTALL.md"
    documents = inspect_source_documents(repo, source, install.read_text(encoding="utf-8"))
    installer = root / "portable-install/install_candidate.py"
    source_installer = repo / "scripts/install_delivered_candidate.py"
    if installer.read_bytes() != source_installer.read_bytes():
        raise ValueError("DOCUMENT_INSTALLER_SOURCE_MISMATCH")
    import sys

    help_result = command(
        root,
        "documentation-installer-help",
        [sys.executable, "-I", str(installer), "--help"],
        timeout=15,
    )
    help_text = (root / help_result["stdout"]["path"]).read_text(encoding="utf-8")
    if help_result["returncode"] != 0 or "--destination" not in help_text:
        raise ValueError("DOCUMENT_INSTALLER_HELP_FAILED")
    facts = document_facts(
        report,
        runtime,
        read(root / "lock-stress/summary.json"),
        read(root / "installation/relocated-reinstall.json"),
    )
    prefix = Path(os.path.relpath(root, (repo / POINTER).parent)).as_posix() + "/"
    pointer = render_pointer(facts, prefix)
    snapshot = root / "LATEST_DELIVERY.md"
    snapshot.write_text(pointer, encoding="utf-8")
    if snapshot.read_text(encoding="utf-8") != pointer:
        raise ValueError("DOCUMENT_POINTER_READBACK_FAILED")
    proof = root / "DOCUMENTATION_READBACK.json"
    write(
        proof,
        {
            "case_id": "FC-061",
            "source_commit": source["source_commit"],
            "facts": facts,
            "documents": documents,
            "pointer": file_reference(snapshot, root),
            "install": file_reference(install, root),
            "installer_help": help_result,
            "native_executed_now": False,
            "authority_expanded": False,
            "independent_review_claimed": False,
            "scope": (
                "Current document references, pinned source content, execution fact rendering and "
                "actual installer --help; not native qualification"
            ),
        },
    )
    return [proof, snapshot]


def publish_documentation(repo: Path, root: Path, report):
    proof = read(root / "DOCUMENTATION_READBACK.json")
    facts = document_facts(
        read(root / "FINAL_REPORT.json"),
        read(root / "RUNTIME_MANIFEST.json"),
        read(root / "lock-stress/summary.json"),
        read(root / "installation/relocated-reinstall.json"),
    )
    if facts != proof["facts"]:
        raise ValueError("FINAL_DOCUMENT_FACTS_CHANGED")
    for name in ("FINAL_REPORT.json", "FINAL_REPORT.md", "RUNTIME_MANIFEST.json", "INSTALL.md"):
        if not (root / name).is_file():
            raise ValueError("FINAL_DOCUMENT_TARGET_MISSING:" + name)
    latest = repo / POINTER
    latest.parent.mkdir(parents=True, exist_ok=True)
    if latest.is_symlink():
        raise ValueError("LATEST_DOCUMENT_SYMLINK_REFUSED")
    if latest.exists():
        previous = latest.read_bytes()
        if not previous.startswith(MARKER.encode()):
            raise ValueError("LATEST_DOCUMENT_NOT_GENERATED")
        (root / "PREVIOUS_LATEST_DELIVERY.md").write_bytes(previous)
    temporary = latest.with_suffix(".publishing")
    with temporary.open("xb") as stream:
        stream.write((root / "LATEST_DELIVERY.md").read_bytes())
    os.replace(temporary, latest)
    if latest.read_bytes() != (root / "LATEST_DELIVERY.md").read_bytes():
        raise ValueError("PUBLISHED_DOCUMENT_READBACK_FAILED")
    return file_reference(latest, repo)
