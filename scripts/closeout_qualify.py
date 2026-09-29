"""Final closeout qualify phase."""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

from marvd_mcp.qualification.source_identity import (
    require_same_content,
    source_manifest,
)
from scripts.closeout_common import (
    REPO,
    command,
    read,
    write,
)


def _stop(root, stage, reason, result):
    write(
        root / "native-stop.json",
        {
            "stage": stage,
            "native_complete": False,
            "reason": reason,
            "returncode": result.get("returncode"),
        },
    )
    return 1


def qualify(args):
    root = args.output_root
    sealed = read(root / "SOURCE_MANIFEST.json")
    require_same_content(sealed, source_manifest(REPO))
    test_state = root / "private/test-localappdata"
    test_state.mkdir(parents=True, exist_ok=True)
    # The suite audits recorded API signatures, never the user's live state.
    recorded_runtime = root / "execution-inputs/runtime.json"
    if recorded_runtime.is_file():
        manifest = test_state / "MarvD/MCP/v2/manifests/runtime_api_manifest.json"
        manifest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(recorded_runtime, manifest)
    env = dict(
        os.environ,
        MARVD_CLOSEOUT_PYTEST_REPORT=str(root / "suite.json"),
        LOCALAPPDATA=str(test_state),
        MARVD_MCP_STATE=str(test_state / "MarvD/MCP/v2"),
        MARVD_BROKER_AUTOSTART="0",
    )
    result = command(
        root,
        "full-suite",
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-p",
            "scripts.closeout_pytest_capture",
            "--junitxml=" + str(root / "suite.xml"),
        ],
        env=env,
    )
    require_same_content(sealed, source_manifest(REPO))
    if result["returncode"] != 0:
        # A failing suite stops before stress, installation or native work (R05).
        return _stop(root, "offline", "OFFLINE_TEST_FAILURE_REQUIRES_REPAIR", result)
    lint = command(root, "ruff", [sys.executable, "-m", "ruff", "check", "."])
    if lint["returncode"] != 0:
        return _stop(root, "lint", "LINT_FAILURE_REQUIRES_REPAIR", lint)
    stress_root = (
        args.stress_root or REPO / "artifacts/md-mcp-final-20260926/lock-stress/independent-100"
    )
    if stress_root.is_dir():
        from marvd_mcp.qualification.closeout_support import import_lock_stress

        try:
            projection = import_lock_stress(REPO, stress_root, root / "lock-stress")
        except ValueError as error:
            if not str(error).startswith("STRESS_RELEVANT_SOURCE_CHANGED:"):
                raise
            write(
                root / "previous-stress-not-reused.json",
                {"reason": str(error), "path": str(stress_root), "old_samples_preserved": True},
            )
            changed_stress = command(
                root,
                "changed-source-lock-stress",
                [
                    sys.executable,
                    str(REPO / "scripts/stress_desktop_input_lock.py"),
                    "--runs",
                    "100",
                    "--output-root",
                    str(root / "lock-stress"),
                ],
            )
            summary = read(root / "lock-stress/summary.json")
            projection = {
                "cases": summary["selected_cases"],
                "samples": summary["completed_runs"],
                "stress_executed_now": True,
                "native_executed_now": False,
                "relevant_source_projection_verified": changed_stress["returncode"] == 0
                and summary["source_unchanged"]
                and summary["hundred_run_requirement_met"],
            }
        write(root / "lock-stress-projection.json", projection)
    installation = None
    if (root / "execution-inputs/runtime.json").is_file():
        installation = command(
            root,
            "clean-install",
            [
                sys.executable,
                str(REPO / "scripts/verify_final_installation.py"),
                "--build-result",
                str(root / "CANDIDATE_BUILD.json"),
                "--runtime-manifest",
                str(root / "execution-inputs/runtime.json"),
                "--bindings",
                str(root / "execution-inputs/bindings.json"),
                "--domain-profiles",
                str(root / "execution-inputs/domain-profiles.json"),
                "--output-root",
                str(root / "installation"),
                "--execute",
            ],
        )
        if installation["returncode"] == 0:
            from marvd_mcp.qualification.source_identity import runtime_manifest

            clean = read(root / "installation/clean/clean-install.json")
            build = read(root / "CANDIDATE_BUILD.json")
            wheel_path = root / "install" / Path(build["wheel"]).name
            wheel_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(build["wheel"], wheel_path)
            runtime = runtime_manifest(
                source=sealed,
                inputs=read(root / "EXECUTION_INPUT_MANIFEST.json"),
                wheel=wheel_path,
                bundle=root / "installation/candidate-bundle.zip",
                deployment=Path(clean["deployment_path"]),
                runtime_fingerprint=clean["runtime_fingerprint"],
                import_observation={
                    "installed": True,
                    "module_path": clean["module_path"],
                    "environment": clean["environment"],
                },
                root=root,
            )
            runtime["host_observation"] = (
                "NOT_RUN; expected fingerprint from provided runtime manifest"
            )
            write(root / "RUNTIME_MANIFEST.json", runtime)
    if installation is not None and installation["returncode"] != 0:
        write(
            root / "native-stop.json",
            {
                "stage": "installation",
                "native_complete": False,
                "reason": "CANDIDATE_INSTALLATION_FAILED_REQUIRES_REPAIR",
            },
        )
        return 1
    if args.execute_owned_native:
        from scripts.closeout_native_run import run_native_qualification

        return run_native_qualification(root, read(root / "CANDIDATE_BUILD.json"), sealed)
    return 2
