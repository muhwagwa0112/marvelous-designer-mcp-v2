"""Closeout aggregation keeps implementation, execution and delivery independent."""

from __future__ import annotations

from collections import Counter
from typing import Any

AXES = (
    "implementation_complete",
    "offline_verified",
    "native_verified",
    "evidence_verified",
    "surface_verified",
    "delivery_verified",
)
FC_IDS = frozenset(f"FC-{i:03}" for i in range(1, 65))
RW_IDS = frozenset(f"RW-{i:03}" for i in range(1, 61))
TASK_IDS = frozenset(f"F{i:02}" for i in range(10))


def complete_selection(rows, expected):
    if not isinstance(rows, list) or any(not isinstance(r, dict) for r in rows):
        return False
    ids = [r.get("id") for r in rows]
    return (
        len(ids) == len(expected)
        and set(ids) == set(expected)
        and all(r.get("status") == "PASS" and bool(r.get("evidence")) for r in rows)
    )


def evaluate_closeout(report: dict[str, Any]) -> dict[str, Any]:
    """Gate a populated report, never infer native success from a suite exit status.

    Evidence authenticity/byte verification must precede aggregation; this function
    can only reject inconsistent claims, not manufacture missing verification.
    """
    axes = report.get("axes", {})
    reasons = [name for name in AXES if axes.get(name) is not True]
    if not complete_selection(report.get("cases"), FC_IDS):
        reasons.append("FC_SELECTION_INCOMPLETE")
    if not complete_selection(report.get("existing_rw_cases"), RW_IDS):
        reasons.append("RW_SELECTION_INCOMPLETE")
    tasks = report.get("task_results", [])
    if (
        len(tasks) != 10
        or {r.get("id") for r in tasks} != TASK_IDS
        or any(r.get("implementation") != "IMPLEMENTED" for r in tasks)
    ):
        reasons.append("IMPLEMENTATION_INCOMPLETE")
    suite = report.get("suite", {})
    selected = suite.get("selected_nodeids", [])
    outcomes = suite.get("outcomes", {})
    if (
        not selected
        or len(selected) != len(set(selected))
        or set(selected) != set(outcomes)
        or suite.get("returncode") != 0
    ):
        reasons.append("FULL_SUITE_SELECTION_UNVERIFIED")
    for node, state in outcomes.items():
        if state != "passed":
            replacement = suite.get("native_skip_correspondence", {}).get(node)
            if (
                state != "skipped"
                or not replacement
                or not any(
                    r.get("id") == replacement and r.get("status") == "PASS"
                    for r in report.get("cases", [])
                )
            ):
                reasons.append("SUITE_OUTCOME_UNFULFILLED:" + node)
    surface = report.get("required_surface", [])
    if not surface or any(
        r.get("verification") != "PASS" or not r.get("evidence")
        for r in surface
        if r.get("required") is True
    ):
        reasons.append("SURFACE_UNVERIFIED")
    if any(
        d.get("severity") in {"P0", "P1"} and d.get("status") not in {"closed", "resolved"}
        for d in report.get("open_defects", [])
    ):
        reasons.append("OPEN_BLOCKING_DEFECT")
    if report.get("production") != "not_touched" or any(
        report.get(k) is not False
        for k in ("remote_push_performed", "main_changed", "default_changed")
    ):
        reasons.append("PRODUCTION_SCOPE_UNKNOWN_OR_CHANGED")
    for key in (
        "runtime_manifest",
        "source_manifest",
        "execution_inputs_manifest",
        "evidence_index",
    ):
        if not report.get(key):
            reasons.append("MANIFEST_MISSING:" + key)
    return {
        "product_ready": not reasons,
        "reasons": reasons,
        "counts": {
            key: dict(Counter(r.get("status", "NOT_RUN") for r in report.get(key, [])))
            for key in ("cases", "existing_rw_cases")
        },
    }


def render_report(report: dict[str, Any]) -> str:
    """Render measured axes and residuals without interpreting missing data as success."""
    lines = [
        "# Marvelous Designer MCP 최종 후보 결과",
        "",
        f"Source: `{report['source_commit']}`",
        "",
        f"**product_ready={str(report['axes']['product_ready']).lower()}**",
        "",
        "| 구분 | 결과 |",
        "|---|---|",
    ]
    labels = {
        "implementation_complete": "구현",
        "offline_verified": "오프라인",
        "native_verified": "실제 MD",
        "evidence_verified": "증거 검증",
        "surface_verified": "전체 기능 범위",
        "delivery_verified": "설치·납품",
    }
    lines += [f"| {label} | {str(report['axes'][key]).lower()} |" for key, label in labels.items()]
    suite = report.get("suite", {})
    counts = Counter(suite.get("outcomes", {}).values())
    lines += [
        "",
        f"전체 suite 선택: {len(suite.get('selected_nodeids', []))}개; "
        f"통과 {counts['passed']}, 실패 {counts['failed']}, skip {counts['skipped']}.",
        "",
    ]
    for label, key in (("FC64", "cases"), ("RW60", "existing_rw_cases")):
        values = Counter(row["status"] for row in report[key])
        lines.append(
            f"- {label}: "
            + ", ".join(f"{state} {count}" for state, count in sorted(values.items()))
        )
    kinds = Counter(row.get("kind", "unknown") for row in report.get("required_surface", []))
    lines += [
        "- Surface 목록: " + ", ".join(f"{key} {value}" for key, value in sorted(kinds.items())),
        "",
        "## 미충족 항목",
        "",
    ]
    lines += ["- " + reason for reason in report["gate"]["reasons"]] or ["- 없음"]
    for issue in report.get("open_defects", []):
        lines.append(f"- {issue['id']} ({issue['severity']}): {issue.get('reason', '')}")
    lines += ["", "## 소스·증거·납품", ""]
    for key in (
        "source_manifest",
        "runtime_manifest",
        "execution_inputs_manifest",
        "evidence_index",
        "surface_matrix",
    ):
        ref = report.get(key)
        lines.append(f"- {key}: `{ref['path']}` / `{ref['sha256']}`" if ref else f"- {key}: 미생성")
    lines += [
        "",
        "원격 push·main 병합·default cutover는 이 작업에 포함되지 않습니다.",
        f"관측된 main 변경: {report['main_changed']}; 설정 변경: {report['default_changed']}.",
        "실제 실행과 기록 재검증은 JSON의 execution_origin/native_executed_now로 구분합니다.",
        "로컬 검사 결과는 서명 키가 없는 다른 호스트에서의 native 재인증을 뜻하지 않습니다.",
        "",
    ]
    return "\n".join(lines)
