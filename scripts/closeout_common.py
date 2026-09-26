"""Closeout command receipts, input IO and explicit test-to-case mapping."""

from __future__ import annotations

import json
import re
import subprocess
import uuid
from datetime import UTC, datetime
from pathlib import Path

from marvd_mcp.qualification.source_identity import (
    file_reference,
)

REPO = Path(__file__).resolve().parents[1]
BASELINE = "d85605c678f0f4f40cb1ada6e545fafdc17ebec2"
PACKAGE_ID = "MD-MCP-FINAL-CLOSEOUT-20260926-r1"
SPEC = REPO / "docs/final_closeout_20260926/data"

# Explicit mappings for regression functions whose names predate the FC catalog.
CASE_TEST_PREFIXES = {
    "FC-019": ("test_portable_import_and_plan_without_localappdata",),
    "FC-020": (
        "test_attempts_preserve_failure_and_success",
        "test_attempt_dependency_keeps_exact_previous_bytes",
    ),
    "FC-021": ("test_cleanup_real_owned_child_after_exception",),
    "FC-022": ("test_timeout_kills_and_reaps_without_masking_error",),
    "FC-023": ("test_v4_only_unsettled_refuses_release", "test_settled_exact_orphan_releases"),
    "FC-024": ("test_orphan_owner_scope_refusals", "test_settled_exact_orphan_releases"),
    "FC-026": (
        "test_attempts_preserve_failure_and_success",
        "test_fail_never_overrides_failure_with_pass_payload",
    ),
}


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")


def command(root, stage, argv, *, cwd=REPO, env=None, timeout=3600):
    directory = root / "commands" / stage / str(uuid.uuid4())
    directory.mkdir(parents=True)
    start = datetime.now(UTC).isoformat()
    result = {"argv": [str(x) for x in argv], "cwd": str(cwd), "started_at": start}
    with (
        (directory / "stdout.log").open("wb") as stdout,
        (directory / "stderr.log").open("wb") as stderr,
    ):
        try:
            process = subprocess.run(
                argv, cwd=cwd, env=env, stdout=stdout, stderr=stderr, timeout=timeout, check=False
            )
            result["returncode"] = process.returncode
        except subprocess.TimeoutExpired:
            result.update(returncode=None, error="TIMEOUT")
    result["finished_at"] = datetime.now(UTC).isoformat()
    result["stdout"] = file_reference(directory / "stdout.log", root)
    result["stderr"] = file_reference(directory / "stderr.log", root)
    write(directory / "result.json", result)
    print(
        json.dumps(
            {
                "stage": stage,
                "returncode": result["returncode"],
                "receipt": str(directory / "result.json"),
            }
        ),
        flush=True,
    )
    return result


def cases_from_suite(catalog, suite, proof):
    rows = []
    selected = suite.get("selected_nodeids", [])
    outcomes = suite.get("outcomes", {})
    for case in catalog:
        case_id = case["id"]
        prefix, number = case_id.lower().split("-")
        pattern = re.compile(prefix + r"[-_]?(\d{3}(?:_\d{3})*)(?!\d)")
        tests = [
            node
            for node in selected
            if any(
                number in found.split("_")
                for found in pattern.findall(node.rsplit("::", 1)[-1].split("[", 1)[0])
            )
        ]
        aliases = CASE_TEST_PREFIXES.get(case_id, ())
        alias_nodes = [
            node
            for node in selected
            if node.startswith("tests/test_final_native_driver.py::")
            and node.rsplit("::", 1)[-1].split("[", 1)[0] in aliases
        ]
        tests = sorted(set(tests + alias_nodes))
        aliases_complete = all(
            any(node.rsplit("::", 1)[-1].split("[", 1)[0] == alias for node in alias_nodes)
            for alias in aliases
        )
        # Native requirements can never be fulfilled by unit tests with similar names.
        eligible = case.get("level") in {
            "offline",
            "code",
            "offline_integration",
            "targeted_offline",
        } and case_id not in {"FC-029", "FC-061"}
        # These offline cases require the actual installed tuple and current
        # document artifacts. Unit fixtures alone cannot qualify either case.
        passed = (
            eligible
            and bool(tests)
            and aliases_complete
            and all(outcomes.get(n) == "passed" for n in tests)
        )
        failed = eligible and any(outcomes.get(n) == "failed" for n in tests)
        rows.append(
            {
                "id": case_id,
                "status": "PASS" if passed else "FAIL" if failed else "NOT_RUN",
                "evidence": [proof] if tests else [],
                "selected_tests": tests,
                "reason": "Actual mapped test outcomes"
                if eligible and tests
                else "Requires separate current candidate evidence",
            }
        )
    return rows
