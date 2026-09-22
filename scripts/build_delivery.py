"""Build and verify the CDWO delivery: receipt, binary patch and modified-files ZIP (N11).

The package records what was actually run, keeps native/host gates as scope outcomes, and never
touches the remote, main branch, default MCP registration or user files. Verification re-reads the
written artifacts: hashes, file sizes, internal links, task ids and acceptance-case ids must all
match the repository's own data files.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import zipfile
from collections.abc import Iterable
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

PACKAGE_ID = "MD-MCP-CDWO-20260922-r1"
BASELINE_SHA = "228a3a26272d46e2729875b3202eb9f8222e0587"
PACKAGE_DIR = (REPO / "artifacts" / "closed-decisions-20260922"
               / "MD_MCP_Closed_Decisions_Work_Order_20260922")
TASKS_PATH = PACKAGE_DIR / "data" / "TASKS.json"
CASES_PATH = PACKAGE_DIR / "data" / "ACCEPTANCE_CASES.json"
VERIFICATION_PATH = REPO / "docs" / "CLOSED_DECISIONS_VERIFICATION.json"
RESIDUALS_PATH = REPO / "docs" / "CLOSED_DECISIONS_RESIDUALS.json"
RECEIPT_PATH = REPO / "docs" / "CLOSED_DECISIONS_IMPLEMENTATION_RECEIPT.md"
FIXED_MTIME = (2026, 9, 23, 0, 0, 0)


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=REPO, capture_output=True, text=True,
                          check=True).stdout


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(65536):
            digest.update(block)
    return digest.hexdigest()


def _task_ids() -> list[str]:
    payload = json.loads(TASKS_PATH.read_text(encoding="utf-8"))
    return [str(row["id"]) for row in payload["tasks"]]


def _case_ids() -> dict[str, str]:
    payload = json.loads(CASES_PATH.read_text(encoding="utf-8"))
    cases = payload.get("cases") if isinstance(payload, dict) else payload
    return {str(row["id"]): str(row.get("task", "")) for row in cases}


def changed_files(*, base: str = BASELINE_SHA) -> list[dict[str, str]]:
    rows = []
    for line in _git("diff", "--name-status", f"{base}..HEAD").splitlines():
        parts = line.split("\t")
        if len(parts) >= 2:
            rows.append({"status": parts[0], "path": parts[-1]})
    return rows


def build_delivery_receipt(*, base: str = BASELINE_SHA, path: str | Path = RECEIPT_PATH
                           ) -> dict[str, Any]:
    """Write the implementation receipt and return its structured summary."""
    commits = [line.split(" ", 1) for line in
               _git("log", "--pretty=%H|%s", f"{base}..HEAD").splitlines() if line.strip()]
    tasks = _task_ids()
    cases = _case_ids()
    verification = json.loads(VERIFICATION_PATH.read_text(encoding="utf-8")) \
        if VERIFICATION_PATH.is_file() else {"gates": {}}
    residuals = json.loads(RESIDUALS_PATH.read_text(encoding="utf-8")) \
        if RESIDUALS_PATH.is_file() else {}
    files = changed_files(base=base)
    lines = [
        f"# {PACKAGE_ID} 구현 영수증",
        "",
        f"- 기준 commit: {base}",
        f"- 이수 commit: N00→N11 로컬 커밋 {len(commits)}개 (원격 push 없음)",
        f"- 변경 파일: {len(files)}개",
        "- 검증 gate: " + ", ".join(f"{name}={row.get('status')}" for name, row in
                                     sorted(verification.get("gates", {}).items())),
        "",
        "## task별 상태",
        "",
        "| task | implementation | verification | delivery | production |",
        "|---|---|---|---|---|",
    ]
    reports = (REPO / "artifacts" / "cdwo-20260922-r1" / "run-20260922T232001Z"
               / "task_reports.jsonl")
    seen: dict[str, dict] = {}
    if reports.is_file():
        for row in reports.read_text(encoding="utf-8").splitlines():
            if row.strip():
                record = json.loads(row)
                seen[str(record["task_id"])] = record
    for task_id in tasks:
        record = seen.get(task_id, {})
        lines.append("| {} | {} | {} | {} | {} |".format(
            task_id, record.get("implementation", "not_recorded"),
            record.get("verification", "not_recorded"), record.get("delivery", "not_recorded"),
            record.get("production", "not_touched")))
    lines.extend(["", "## 검증 (실제 실행)", ""])
    for name, row in sorted(verification.get("gates", {}).items()):
        lines.append("- {}: {} (reason={})".format(name, row.get("status"), row.get("reason_code")))
    lines.extend(["", "## 미실행·residual", ""])
    for item in residuals.get("residuals", []):
        lines.append("- {}".format(item.get("summary")) if isinstance(item, dict) else f"- {item}")
    lines.extend(["", "## 범위", "",
                  "- production=not_touched: 운영 cutover·기본 MCP 전환·기존 plugin 교체·자격증명·"
                  "원격 push 없음",
                  "- 사용자 MD pid 16860은 관측만 했고 kill/reopen/mutation 0회",
                  "- native gate는 수행한 것만 수행으로 기록했고 나머지는 NOT_RUN_* 로 남김", ""])
    target = Path(path)
    target.write_text("\n".join(lines), encoding="utf-8", newline="\n")
    return {"path": str(target), "commit_count": len(commits), "files": len(files),
            "tasks": tasks, "cases": len(cases), "gates": verification.get("gates", {})}


def export_feature_patch(*, base: str = BASELINE_SHA, out: str | Path) -> dict[str, Any]:
    """Write the binary patch for the whole feature range (no remote interaction)."""
    target = Path(out)
    target.parent.mkdir(parents=True, exist_ok=True)
    patch = subprocess.run(["git", "diff", "--binary", f"{base}..HEAD"], cwd=REPO,
                           capture_output=True).stdout
    target.write_bytes(patch)
    head = _git("rev-parse", "HEAD").strip()
    return {"path": str(target), "bytes": len(patch), "sha256": _sha256(target), "head": head,
            "base": base}


def package_delivery(*, out_dir: str | Path, base: str = BASELINE_SHA,
                     extra_files: Iterable[str | Path] = ()) -> dict[str, Any]:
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
        members.append({"name": name, "bytes": len(data),
                        "sha256": hashlib.sha256(data).hexdigest()})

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
    manifest = {"schema_version": 1, "package_id": PACKAGE_ID, "base": base,
                "head": patch["head"],
                "patch": {"name": Path(patch["path"]).name, "bytes": patch["bytes"],
                          "sha256": patch["sha256"]},
                "zip": {"name": zip_path.name, "bytes": zip_path.stat().st_size,
                        "sha256": _sha256(zip_path)},
                "members": members, "changed_files": [row["path"] for row in files],
                "remote_push_performed": False, "main_branch_changed": False,
                "default_mcp_changed": False}
    manifest_path = directory / f"{PACKAGE_ID}.manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
    return {"manifest": str(manifest_path), "zip": str(zip_path), "patch": patch["path"],
            "members": len(members), "bytes": zip_path.stat().st_size}


def verify_delivery_manifest(*, manifest_path: str | Path) -> dict[str, Any]:
    """Re-read the package: hashes, members, task ids, case ids and internal links must match."""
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
                data = archive.read(member["name"])
                if hashlib.sha256(data).hexdigest() != member["sha256"]:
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
        for match in re.findall(r"\(([^)]+)\)", receipt):
            if match.startswith("http"):
                continue
            candidate = (REPO / match) if not Path(match).is_absolute() else Path(match)
            if match.startswith("#"):
                continue
            if (match.endswith(".md") or match.endswith(".json")) and not candidate.exists():
                problems.append("broken_link:" + match)
    verification = json.loads(VERIFICATION_PATH.read_text(encoding="utf-8")) \
        if VERIFICATION_PATH.is_file() else {"gates": {}}
    for _gate, row in verification.get("gates", {}).items():
        for case_id in row.get("case_ids") or ():
            if case_id not in cases:
                problems.append("unknown_case:" + str(case_id))
    residuals = json.loads(RESIDUALS_PATH.read_text(encoding="utf-8")) \
        if RESIDUALS_PATH.is_file() else {}
    if not isinstance(residuals, dict):
        problems.append("residuals_invalid")
    for forbidden in ("waiting for user", "awaiting approval", "please confirm",
                      "준비되면", "승인 대기"):
        if forbidden in receipt:
            problems.append("question_language:" + forbidden)
    return {"manifest": str(path), "ok": not problems, "problems": problems,
            "tasks": len(tasks), "cases": len(cases), "members": len(manifest["members"]),
            "scope": {"remote_push_performed": bool(manifest.get("remote_push_performed")),
                      "main_branch_changed": bool(manifest.get("main_branch_changed")),
                      "default_mcp_changed": bool(manifest.get("default_mcp_changed"))}}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default=BASELINE_SHA)
    parser.add_argument("--out", type=Path,
                        default=REPO / "artifacts" / "cdwo-20260922-r1" / "delivery")
    parser.add_argument("--verify-only", type=Path, default=None,
                        help="path to an existing manifest to verify")
    args = parser.parse_args(argv)
    if args.verify_only is not None:
        result = verify_delivery_manifest(manifest_path=args.verify_only)
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0 if result["ok"] else 1
    receipt = build_delivery_receipt(base=args.base)
    package = package_delivery(out_dir=args.out, base=args.base,
                               extra_files=(RECEIPT_PATH, VERIFICATION_PATH, RESIDUALS_PATH))
    verification = verify_delivery_manifest(manifest_path=package["manifest"])
    print(json.dumps({"receipt": receipt["path"], "package": package,
                      "verification": verification}, indent=2, sort_keys=True))
    return 0 if verification["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
