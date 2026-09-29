"""F07: preserve every independent sample, including failures; no retry sampling."""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import subprocess
import sys
import time
import traceback
import uuid
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
from support.desktop_lock_harness import run_scenario

REPO = Path(__file__).resolve().parents[1]

SOURCE_PATHS = (
    "tests/test_v3_desktop_input_lock.py",
    "tests/support/desktop_lock_harness.py",
    "scripts/stress_desktop_input_lock.py",
    "src/marvd_mcp/ui_worker.py",
    "src/marvd_mcp/lock.py",
    "src/marvd_mcp/config.py",
    "src/marvd_mcp/__init__.py",
    "tests/conftest.py",
    "pyproject.toml",
    "uv.lock",
)


def digest(path):
    data = path.read_bytes()
    return dict(sha256=hashlib.sha256(data).hexdigest(), size=len(data))


def source_identity():
    return {path: digest(REPO / path) for path in SOURCE_PATHS}


def save(path, value):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-root", type=Path, required=True)
    parser.add_argument("--runs", type=int, default=100)
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("--runs must be positive")
    root = args.output_root.resolve()
    root.mkdir(parents=True, exist_ok=False)
    before = source_identity()
    started = datetime.now(UTC).isoformat()
    save(root / "source-before.json", before)
    selected = ["FC-053", "FC-054", "FC-055", "FC-056"]
    save(
        root / "invocation.json",
        dict(
            argv=sys.argv,
            executable=sys.executable,
            python=sys.version,
            platform=platform.platform(),
            source_commit=subprocess.check_output(
                ["git", "rev-parse", "HEAD"], cwd=REPO, text=True
            ).strip(),
            selected_cases=selected,
            requested_runs=args.runs,
            started_at=started,
            clock=dict(
                name="perf_counter_ns",
                implementation=time.get_clock_info("perf_counter").implementation,
                semantics=(
                    "same-host cross-process clock; sequence per process; interval ends inside lock"
                ),
            ),
            native_executed_now=False,
            synthetic_clicks=True,
            note=(
                "Working-tree content hashes qualify this focused run, not the final F03 runtime "
                "seal."
            ),
        ),
    )
    samples = []
    for index in range(1, args.runs + 1):
        sample = root / f"{index:03d}-{uuid.uuid4()}"
        sample.mkdir()
        result = dict(index=index, root=sample.name, passed=True, scenarios={})
        with (
            (sample / "stdout.txt").open("x") as stdout,
            (sample / "stderr.txt").open("x") as stderr,
        ):
            for name in ("production", "private"):
                try:
                    result["scenarios"][name] = run_scenario(
                        sample / name, private=name == "private"
                    )
                    print(f"{name}: passed", file=stdout, flush=True)
                except Exception as error:
                    result["passed"] = False
                    result["scenarios"][name] = dict(passed=False, error=str(error))
                    traceback.print_exc(file=stderr)
        save(sample / "result.json", result)
        samples.append(result)
        print(f"{index}/{args.runs}: {'PASS' if result['passed'] else 'FAIL'}", flush=True)
    after = source_identity()
    save(root / "source-after.json", after)
    stable = before == after
    passed = sum(sample["passed"] for sample in samples)
    summary = dict(
        started_at=started,
        finished_at=datetime.now(UTC).isoformat(),
        requested_runs=args.runs,
        completed_runs=len(samples),
        passed_runs=passed,
        failed_runs=len(samples) - passed,
        source_unchanged=stable,
        all_samples_passed=passed == args.runs and stable,
        hundred_run_requirement_met=args.runs == 100 and passed == 100 and stable,
        selected_cases=selected,
        samples=samples,
        native_executed_now=False,
        retries=0,
        synthetic_clicks=True,
    )
    save(root / "summary.json", summary)
    save(
        root / "artifact-hashes.json",
        {
            path.relative_to(root).as_posix(): digest(path)
            for path in sorted(root.rglob("*"))
            if path.is_file()
        },
    )
    return 0 if summary["all_samples_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
