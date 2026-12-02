"""Acceptance evidence requires the exact selected JUnit cases and installed source."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from marvd_mcp.bundle import install_plugin_bundle
from scripts import record_offline_case_evidence as recorder

REPO = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("version", [3, 4])
def test_source_identity_is_checked_against_installed_bundle(tmp_path, version):
    state = tmp_path / "state" / "v3"
    deployment = install_plugin_bundle(
        tmp_path / "bundles",
        sidecar_path=tmp_path / "bridge-v3.json",
        state_root=state,
        artifact_roots=[tmp_path / "artifacts"],
        secret_ref="file:" + str(state / "secret-v3.bin"),
        source_root=REPO,
        profile_version=version,
        authority_root=tmp_path / "authority" if version == 4 else None,
    )
    assert recorder._deployment_manifest(REPO, deployment, deployment["config"])["files"]
    stale = {**deployment["config"], "server_bundle_sha256": "a" * 64}
    with pytest.raises(ValueError, match="SOURCE_DEPLOYMENT_MISMATCH"):
        recorder._deployment_manifest(REPO, deployment, stale)


@pytest.mark.parametrize(
    "selector, all_passed",
    [
        ("tests/test_cases.py::TestGroup::test_mixed[ok]", True),
        ("tests/test_cases.py::TestGroup::test_mixed", False),
    ],
)
def test_real_pytest_junit_checked_for_all_selected_cases(tmp_path, selector, all_passed):
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_cases.py").write_text(
        "import pytest\n"
        "class TestGroup:\n"
        "    @pytest.mark.parametrize('value', ['ok', 'skip'])\n"
        "    def test_mixed(self, value):\n"
        "        if value == 'skip': pytest.skip('missing prerequisite')\n"
    )
    capture = tmp_path / "capture.json"
    xml = tmp_path / "result.xml"
    process = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            selector,
            "-q",
            "-p",
            "scripts.closeout_pytest_capture",
            "-o",
            "junit_family=xunit1",
            "--junitxml",
            str(xml),
        ],
        cwd=tmp_path,
        capture_output=True,
        env={**os.environ, "PYTHONPATH": str(REPO), "MARVD_CLOSEOUT_PYTEST_REPORT": str(capture)},
    )
    assert process.returncode == 0, process.stdout
    selection = json.loads(capture.read_bytes())
    if all_passed:
        assert recorder._passed_junit(xml, selection, selector, 0) == [selector]
        with pytest.raises(ValueError, match="REQUESTED_TEST_NOT_PASSED"):
            recorder._passed_junit(xml, selection, selector.replace("ok", "other"), 0)
    else:
        with pytest.raises(ValueError, match="REQUESTED_TEST_NOT_PASSED"):
            recorder._passed_junit(xml, selection, selector, 0)
        selection["outcomes"] = dict.fromkeys(selection["selected_nodeids"], "passed")
        with pytest.raises(ValueError, match="REQUESTED_TEST_NOT_PASSED"):
            recorder._passed_junit(xml, selection, selector, 0)


def test_historical_text_only_measurement_is_not_reused():
    selector = "tests/test_cases.py::test_one"
    historical = {
        "assertions": [
            {"name": "measured_test_passed", "observed": {"test": selector, "returncode": 0}}
        ]
    }
    assert recorder._reusable(historical, [selector], {}, "a" * 64) is False
