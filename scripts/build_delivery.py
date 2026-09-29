"""Build and verify the remaining-work delivery: receipt, patch and ZIP (M00 D-M00.5, M08).

The receipt is rendered from the qualification ledger of one run, never from a wish: a case is
listed as passed only when the ledger holds an executed assertion for it, residuals are read by
their real keys (id/status/detail/artifacts) and a malformed row is a schema error rather than a
row of "None". The packaging step records the tested source tree, the commit the tests ran on and
the delivery commit separately so re-packaging never rewrites a verification SHA.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import zipfile
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))
sys.path.insert(0, str(REPO))

from marvd_mcp.qualification.execution_evidence import SCOPED_STATUSES  # noqa: E402

PACKAGE_ID = "MD-MCP-REMAINING-20260923-r1"
BASELINE_SHA = "14c5c53e6cbe55e3c996a4678812e6d604b505b0"
PACKAGE_DIR = (
    REPO / "artifacts" / "md-mcp-remaining-20260923" / "MD_MCP_Remaining_Work_Order_20260923"
)
SPEC_DIR = REPO / "docs" / "remaining_work_20260923"
TASKS_PATH = SPEC_DIR / "TASKS.json"
CASES_PATH = SPEC_DIR / "ACCEPTANCE_CASES.json"
PROJECTION_PATH = SPEC_DIR / "QUALIFICATION_LATEST.json"
RESIDUALS_PATH = SPEC_DIR / "RESIDUALS.json"
TASK_REPORTS_PATH = SPEC_DIR / "TASK_REPORTS.json"
RECEIPT_PATH = REPO / "docs" / "REMAINING_20260923_IMPLEMENTATION_RECEIPT.md"
FIXED_MTIME = (2026, 9, 23, 0, 0, 0)
RESIDUAL_KEYS = ("id", "task", "status", "detail", "artifacts")
LAYER_NAMES = ("implementation", "wiring", "offline", "windows", "md", "consumer", "delivery")


def _git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=REPO, capture_output=True, text=True, check=True
    ).stdout


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(65536):
            digest.update(block)
    return digest.hexdigest()


def _task_ids() -> list[str]:
    payload = json.loads(TASKS_PATH.read_text(encoding="utf-8"))
    return [str(row["id"]) for row in payload["tasks"]]


def _case_catalog() -> list[dict[str, Any]]:
    payload = json.loads(CASES_PATH.read_text(encoding="utf-8"))
    cases = payload.get("cases") if isinstance(payload, dict) else payload
    return [dict(row) for row in cases or ()]


def _case_ids() -> dict[str, str]:
    return {str(row["id"]): str(row.get("task", "")) for row in _case_catalog()}


def render_residuals(payload: Mapping[str, Any]) -> list[str]:
    """Render residual rows by their real keys; a malformed row is a schema error, not "None"."""
    rows = payload.get("residuals")
    if rows is None:
        raise ValueError("RESIDUAL_SCHEMA_INVALID:residuals missing")
    if not rows:
        return ["- (없음)"]
    lines: list[str] = []
    for row in rows:
        if not isinstance(row, Mapping):
            raise ValueError(f"RESIDUAL_SCHEMA_INVALID:{row!r}")
        missing = [key for key in RESIDUAL_KEYS if key not in row]
        if missing:
            raise ValueError("RESIDUAL_SCHEMA_INVALID:missing=" + ",".join(missing))
        artifacts = row["artifacts"]
        if not isinstance(artifacts, list):
            raise ValueError("RESIDUAL_SCHEMA_INVALID:artifacts must be a list")
        rendered = (
            "artifacts=[" + ",".join(str(item) for item in artifacts) + "]"
            if artifacts
            else "artifacts=[]"
        )
        lines.append(
            "- [{}] {} (task={}, status={}) {}".format(
                row["id"], row["detail"], row["task"], row["status"], rendered
            )
        )
    return lines


def source_tree_state(*, base: str = BASELINE_SHA) -> dict[str, Any]:
    """Name the source tree the report is about without making the delivery SHA self-referential."""
    head = _git("rev-parse", "HEAD").strip()
    dirty = bool(_git("status", "--porcelain").strip())
    changed = changed_files(base=base)
    return {
        "commit": head,
        "dirty": dirty,
        "changed_count": len(changed),
        "changed_files": [row["path"] for row in changed],
    }


def packaging_only_difference(*, tested: str | None, delivered: str) -> dict[str, Any]:
    """Allow only named generated reports; execution authority is never packaging."""
    if not tested:
        return {"packaging_only": False, "paths": [], "reason": "TESTED_SOURCE_REQUIRED"}
    # Resolve even equal inputs: an invented or missing revision establishes no identity.
    tested = _git("rev-parse", "--verify", tested + "^{commit}").strip()
    delivered = _git("rev-parse", "--verify", delivered + "^{commit}").strip()
    paths = [
        line.strip()
        for line in _git("diff", "--name-only", f"{tested}..{delivered}").splitlines()
        if line.strip()
    ]
    allowed = {
        "docs/REMAINING_20260923_IMPLEMENTATION_RECEIPT.md",
        "docs/REMAINING_20260923_DELIVERY_REPORT.md",
        "docs/final_closeout_20260926/FINAL_REPORT.md",
        "docs/final_closeout_20260926/FINAL_REPORT.json",
    }
    return {"packaging_only": all(path in allowed for path in paths), "paths": paths}


def changed_files(*, base: str = BASELINE_SHA) -> list[dict[str, str]]:
    """Every path the delivery covers: committed range, working tree and untracked additions."""
    rows: dict[str, dict[str, str]] = {}
    for args in (
        ("diff", "--name-status", f"{base}..HEAD"),
        ("diff", "--name-status", "HEAD"),
        ("diff", "--name-status", "--cached"),
    ):
        for line in _git(*args).splitlines():
            parts = line.split("	")
            if len(parts) >= 2:
                rows[parts[-1]] = {"status": parts[0], "path": parts[-1]}
    for path in _git("ls-files", "--others", "--exclude-standard").splitlines():
        if path.strip():
            rows[path.strip()] = {"status": "??", "path": path.strip()}
    return [rows[path] for path in sorted(rows)]


def _task_reports() -> dict[str, dict[str, Any]]:
    if not TASK_REPORTS_PATH.is_file():
        raise ValueError("TASK_REPORTS_MISSING:" + str(TASK_REPORTS_PATH))
    payload = json.loads(TASK_REPORTS_PATH.read_text(encoding="utf-8"))
    rows = payload.get("tasks") if isinstance(payload, dict) else payload
    if not isinstance(rows, list) or not rows:
        raise ValueError("TASK_REPORTS_INVALID")
    return {str(row["id"]): dict(row) for row in rows}


def build_delivery_receipt(
    *, base: str = BASELINE_SHA, path: str | Path | None = None
) -> dict[str, Any]:
    """Write the implementation receipt from the ledger, the task reports and the residuals."""
    target = Path(path) if path is not None else RECEIPT_PATH
    tasks = _task_ids()
    cases = _case_ids()
    reports = _task_reports()
    missing = [task for task in tasks if task not in reports]
    if missing:
        raise ValueError("TASK_REPORT_MISSING:" + ",".join(missing))
    projection = (
        json.loads(PROJECTION_PATH.read_text(encoding="utf-8"))
        if PROJECTION_PATH.is_file()
        else {"gates": {}, "cases": {}, "summary": {}, "run_id": None, "tested_source_tree": {}}
    )
    residuals = (
        json.loads(RESIDUALS_PATH.read_text(encoding="utf-8"))
        if RESIDUALS_PATH.is_file()
        else {"residuals": []}
    )
    tree = source_tree_state(base=base)
    tested = (projection.get("tested_source_tree") or {}).get("commit")
    comparison = packaging_only_difference(tested=tested, delivered=tree["commit"])
    summary = projection.get("summary") or {}
    gate_rows = projection.get("gates") or {}
    lines = [
        f"# {PACKAGE_ID} 구현 영수증",
        "",
        f"- 기준 commit(작업지시): {base}",
        f"- tested_source_tree: {tested or 'not_recorded'} "
        f"(dirty={(projection.get('tested_source_tree') or {}).get('dirty')})",
        f"- test_run_commit: {tested or 'not_recorded'} (run_id={projection.get('run_id')})",
        f"- delivery_commit: {tree['commit']} (dirty={tree['dirty']})",
        f"- packaging_only_difference: {comparison['packaging_only']} "
        f"(paths={len(comparison['paths'])})",
        f"- 변경 파일: {tree['changed_count']}개",
        "- 검증 gate: "
        + ", ".join(f"{name}={row.get('status')}" for name, row in sorted(gate_rows.items())),
        f"- required cases: {len(cases)}, passed={summary.get('passed_count')}, "
        f"failed={summary.get('failed_count')}, scoped={summary.get('scoped_count')}, "
        f"not_run={summary.get('not_run_count')}",
        f"- qualification_complete: {summary.get('qualification_complete')}",
        "",
        "## task별 상태",
        "",
        "| task | implementation | wiring | verification | delivery | production |",
        "|---|---|---|---|---|---|",
    ]
    for task_id in tasks:
        record = reports[task_id]
        layers = record.get("layers") or {}
        lines.append(
            "| {} | {} | {} | {} | {} | {} |".format(
                task_id,
                record.get("implementation", "not_recorded"),
                record.get("wiring", "not_recorded"),
                record.get("verification", "not_recorded"),
                record.get("delivery", "not_recorded"),
                record.get("production", "not_touched"),
            )
        )
        for layer in LAYER_NAMES:
            if layer in layers:
                lines.append(f"| {task_id}.{layer} | {layers[layer]} | | | | |")
    lines.extend(["", "## 검증 (실제 실행)", ""])
    for name, row in sorted(gate_rows.items()):
        lines.append(
            "- {}: status={} executed={} returncode={} assertions={} reason={} evidence={}".format(
                name,
                row.get("status"),
                row.get("executed"),
                row.get("returncode"),
                row.get("assertion_count"),
                row.get("reason_code"),
                row.get("evidence_path"),
            )
        )
    lines.extend(
        [
            "",
            "## case ledger",
            "",
            "| case | task | level | verdict | gate | assertion | reason |",
            "|---|---|---|---|---|---|---|",
        ]
    )
    case_rows = projection.get("cases") or {}
    catalog = {str(row["id"]): row for row in _case_catalog()}
    for case_id in sorted(catalog):
        row = case_rows.get(case_id) or {}
        lines.append(
            "| {} | {} | {} | {} | {} | {} | {} |".format(
                case_id,
                catalog[case_id].get("task"),
                catalog[case_id].get("level"),
                row.get("verdict", "not_recorded"),
                row.get("gate") or "-",
                row.get("assertion") or "-",
                row.get("reason_code") or "-",
            )
        )
    lines.extend(["", "## 미실행·residual", ""])
    lines.extend(render_residuals(residuals))
    lines.extend(
        [
            "",
            "## 범위",
            "",
            "- production=not_touched: 운영 cutover·기본 MCP 전환·기존 plugin 교체·자격증명·"
            "원격 push 없음",
            "- 사용자 MD 프로세스는 관측만 했고 kill/reopen/mutation 없음",
            "- native gate는 실제 runner가 수행한 것만 passed이며 나머지는 정확한 "
            "NOT_RUN_* 로 남김",
            "",
        ]
    )
    target.write_text("\n".join(lines), encoding="utf-8", newline="\n")
    return {
        "path": str(target),
        "tasks": tasks,
        "cases": len(cases),
        "gates": {name: row.get("status") for name, row in gate_rows.items()},
        "tested_source_tree": tested,
        "delivery_commit": tree["commit"],
        "packaging_only": comparison["packaging_only"],
    }


def export_feature_patch(*, base: str = BASELINE_SHA, out: str | Path) -> dict[str, Any]:
    """Write the binary patch for the whole feature range (no remote interaction)."""
    target = Path(out)
    target.parent.mkdir(parents=True, exist_ok=True)
    patch = subprocess.run(
        ["git", "diff", "--binary", f"{base}..HEAD"], cwd=REPO, capture_output=True
    ).stdout
    target.write_bytes(patch)
    return {
        "path": str(target),
        "bytes": len(patch),
        "sha256": _sha256(target),
        "head": _git("rev-parse", "HEAD").strip(),
        "base": base,
    }


def package_delivery(
    *, out_dir: str | Path, base: str = BASELINE_SHA, extra_files: Iterable[str | Path] = ()
) -> dict[str, Any]:
    """Zip the patch, the receipt and every changed file, and write its manifest."""
    directory = Path(out_dir)
    directory.mkdir(parents=True, exist_ok=True)
    patch = export_feature_patch(base=base, out=directory / f"{PACKAGE_ID}.patch")
    files = changed_files(base=base)
    members: list[dict[str, Any]] = []

    def add(archive: zipfile.ZipFile, path: Path, name: str) -> None:
        data = path.read_bytes()
        info = zipfile.ZipInfo(name, date_time=FIXED_MTIME)
        info.compress_type = zipfile.ZIP_DEFLATED
        archive.writestr(info, data)
        members.append(
            {"name": name, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
        )

    zip_path = directory / f"{PACKAGE_ID}.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as archive:
        add(archive, Path(patch["path"]), Path(patch["path"]).name)
        for relative in [row["path"] for row in files]:
            source = REPO / relative
            if source.is_file():
                add(archive, source, relative)
        for extra in extra_files:
            source = Path(extra)
            if source.is_file():
                add(archive, source, source.name)
    tree_clean = not bool(_git("status", "--porcelain").strip())
    manifest = {
        "schema_version": 1,
        "package_id": PACKAGE_ID,
        "base": base,
        "head": patch["head"],
        "tree_clean_at_packaging": tree_clean,
        "patch": {
            "name": Path(patch["path"]).name,
            "bytes": patch["bytes"],
            "sha256": patch["sha256"],
        },
        "zip": {
            "name": zip_path.name,
            "bytes": zip_path.stat().st_size,
            "sha256": _sha256(zip_path),
        },
        "members": members,
        "changed_files": [row["path"] for row in files],
        "remote_push_performed": False,
        "main_branch_changed": False,
        "default_mcp_changed": False,
    }
    manifest_path = directory / f"{PACKAGE_ID}.manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
    return {
        "manifest": str(manifest_path),
        "zip": str(zip_path),
        "patch": patch["path"],
        "members": len(members),
        "bytes": zip_path.stat().st_size,
    }


def verify_delivery_manifest(*, manifest_path: str | Path) -> dict[str, Any]:
    """Re-read the package and the ledger: hashes, members, cases and evidence must agree."""
    path = Path(manifest_path)
    manifest = json.loads(path.read_text(encoding="utf-8"))
    directory = path.parent
    problems: list[str] = []
    zip_path = directory / manifest["zip"]["name"]
    if not zip_path.is_file():
        problems.append("zip_missing")
    else:
        if _sha256(zip_path) != manifest["zip"]["sha256"]:
            problems.append("zip_hash_mismatch")
        if zip_path.stat().st_size != manifest["zip"]["bytes"]:
            problems.append("zip_size_mismatch")
        with zipfile.ZipFile(zip_path) as archive:
            names = set(archive.namelist())
            for member in manifest["members"]:
                if member["name"] not in names:
                    problems.append("member_missing:" + member["name"])
                    continue
                if hashlib.sha256(archive.read(member["name"])).hexdigest() != member["sha256"]:
                    problems.append("member_hash_mismatch:" + member["name"])
    patch_path = directory / manifest["patch"]["name"]
    if not patch_path.is_file():
        problems.append("patch_missing")
    elif _sha256(patch_path) != manifest["patch"]["sha256"]:
        problems.append("patch_hash_mismatch")
    tasks = set(_task_ids())
    cases = _case_ids()
    receipt = RECEIPT_PATH.read_text(encoding="utf-8") if RECEIPT_PATH.is_file() else ""
    if not receipt:
        problems.append("receipt_missing")
    else:
        for task_id in sorted(tasks):
            if task_id not in receipt:
                problems.append("task_missing_in_receipt:" + task_id)
        for match in re.findall(r"artifacts=\[([^\]]*)\]", receipt):
            for candidate in (item.strip() for item in match.split(",")):
                if candidate and not (REPO / candidate).exists():
                    problems.append("broken_link:" + candidate)
    projection = (
        json.loads(PROJECTION_PATH.read_text(encoding="utf-8"))
        if PROJECTION_PATH.is_file()
        else {"gates": {}, "cases": {}, "summary": {}}
    )
    gate_rows = projection.get("gates") or {}
    case_rows = projection.get("cases") or {}
    for case_id in sorted(cases):
        if case_id not in case_rows:
            problems.append("case_missing_in_ledger:" + case_id)
            continue
        row = case_rows[case_id]
        if row.get("verdict") == "passed":
            gate = gate_rows.get(str(row.get("gate"))) or {}
            measured = [
                item
                for item in gate.get("assertions") or ()
                if item.get("case_id") == case_id and item.get("passed") is True
            ]
            if not measured or gate.get("executed") is not True:
                problems.append("pass_without_measured_assertion:" + case_id)
        elif row.get("verdict") in ("scoped", "not_run") and not row.get("reason_code"):
            problems.append("unexplained_verdict:" + case_id)
    summary = projection.get("summary") or {}
    for name, row in gate_rows.items():
        if row.get("status") == "passed" and row.get("executed") is not True:
            problems.append("layer_passed_without_execution:" + name)
        if row.get("executed") is True and row.get("returncode") is None:
            problems.append("executed_layer_without_returncode:" + name)
        if row.get("status") in SCOPED_STATUSES and not row.get("reason_code"):
            problems.append("scoped_layer_without_reason:" + name)
    if summary.get("qualification_complete") and summary.get("not_run_count"):
        problems.append("completion_claimed_with_unrun_cases")
    residuals = (
        json.loads(RESIDUALS_PATH.read_text(encoding="utf-8")) if RESIDUALS_PATH.is_file() else {}
    )
    try:
        render_residuals(residuals)
    except ValueError as error:
        problems.append(str(error).split(":")[0])
    for forbidden in (
        "waiting for user",
        "awaiting approval",
        "please confirm",
        "준비되면",
        "승인 대기",
    ):
        if forbidden in receipt:
            problems.append("question_language:" + forbidden)
    return {
        "manifest": str(path),
        "ok": not problems,
        "problems": problems,
        "tasks": len(tasks),
        "cases": len(cases),
        "members": len(manifest["members"]),
        "qualification_complete": bool(summary.get("qualification_complete")),
        "gate_statuses": {name: row.get("status") for name, row in sorted(gate_rows.items())},
        "scope": {
            "remote_push_performed": bool(manifest.get("remote_push_performed")),
            "main_branch_changed": bool(manifest.get("main_branch_changed")),
            "default_mcp_changed": bool(manifest.get("default_mcp_changed")),
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default=BASELINE_SHA)
    parser.add_argument(
        "--out", type=Path, default=REPO / "artifacts" / "md-mcp-remaining-20260923" / "delivery"
    )
    parser.add_argument("--verify-only", type=Path, default=None)
    args = parser.parse_args(argv)
    if args.verify_only is not None:
        result = verify_delivery_manifest(manifest_path=args.verify_only)
        print(json.dumps(result, indent=2, sort_keys=True, ensure_ascii=False))
        return 0 if result["ok"] else 1
    receipt = build_delivery_receipt(base=args.base)
    package = package_delivery(
        out_dir=args.out,
        base=args.base,
        extra_files=(RECEIPT_PATH, PROJECTION_PATH, RESIDUALS_PATH, TASK_REPORTS_PATH),
    )
    verification = verify_delivery_manifest(manifest_path=package["manifest"])
    print(
        json.dumps(
            {"receipt": receipt, "package": package, "verification": verification},
            indent=2,
            sort_keys=True,
            ensure_ascii=False,
        )
    )
    return 0 if verification["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
