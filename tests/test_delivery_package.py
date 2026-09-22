"""N11: delivery package integrity, axes, no-question termination, scope.

Covers CD-077..CD-080.
"""
from __future__ import annotations

import json
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))
sys.path.insert(0, str(REPO))

import scripts.build_delivery as delivery  # noqa: E402


@pytest.fixture(scope="module")
def package(tmp_path_factory):
    out = tmp_path_factory.mktemp("delivery")
    receipt = delivery.build_delivery_receipt()
    built = delivery.package_delivery(out_dir=out, extra_files=(delivery.RECEIPT_PATH,
                                                               delivery.VERIFICATION_PATH,
                                                               delivery.RESIDUALS_PATH))
    return {"out": out, "build": built, "receipt": receipt}


def test_cd077_the_patch_zip_and_manifest_verify(package):
    manifest_path = Path(package["build"]["manifest"])
    verified = delivery.verify_delivery_manifest(manifest_path=manifest_path)
    assert verified["ok"] is True and verified["problems"] == []
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    patch = manifest_path.parent / manifest["patch"]["name"]
    assert patch.is_file() and patch.stat().st_size == manifest["patch"]["bytes"]
    assert "diff --git" in patch.read_text(encoding="utf-8", errors="replace")
    archive = manifest_path.parent / manifest["zip"]["name"]
    with zipfile.ZipFile(archive) as zip_file:
        names = zip_file.namelist()
    assert manifest["changed_files"] and all(path in names for path in manifest["changed_files"])
    assert manifest["patch"]["name"] in names
    assert verified["tasks"] == 12 and verified["cases"] == 80


def test_cd077_corruption_is_detected(package, tmp_path):
    manifest_path = Path(package["build"]["manifest"])
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    forged = json.loads(json.dumps(manifest))
    forged["zip"]["sha256"] = "0" * 64
    forged_path = tmp_path / "forged.manifest.json"
    forged_path.write_text(json.dumps(forged), encoding="utf-8")
    for name in (manifest["patch"]["name"], manifest["zip"]["name"]):
        (tmp_path / name).write_bytes((manifest_path.parent / name).read_bytes())
    result = delivery.verify_delivery_manifest(manifest_path=forged_path)
    assert result["ok"] is False and "zip_hash_mismatch" in result["problems"]


def test_cd078_the_receipt_separates_code_from_the_host_scope():
    text = delivery.RECEIPT_PATH.read_text(encoding="utf-8")
    assert "| N11 |" in text and "| N00 |" in text
    verification = json.loads(delivery.VERIFICATION_PATH.read_text(encoding="utf-8"))
    assert verification["gates"]["offline"]["status"] == "passed"
    assert verification["gates"]["host"]["status"] == "NOT_RUN_PROTECTED_STATE"
    assert "NOT_RUN_PROTECTED_STATE" in text
    assert "production=not_touched" in text
    assert "native gate는 수행한 것만 수행으로 기록" in text


def test_cd079_no_question_or_approval_language_is_accepted(monkeypatch, tmp_path):
    clean = delivery.RECEIPT_PATH.read_text(encoding="utf-8")
    tampered = tmp_path / "receipt.md"
    tampered.write_text(clean + "\n승인 대기: 준비되면 진행합니다.\n", encoding="utf-8")
    monkeypatch.setattr(delivery, "RECEIPT_PATH", tampered)
    result = delivery.verify_delivery_manifest(manifest_path=Path(clean and
                                                                  _manifest_path()))

    assert any(problem.startswith("question_language:") for problem in result["problems"])
    monkeypatch.setattr(delivery, "RECEIPT_PATH", Path(delivery.__file__).resolve().parents[1]
                        / "docs" / "CLOSED_DECISIONS_IMPLEMENTATION_RECEIPT.md")
    assert delivery.verify_delivery_manifest(manifest_path=_manifest_path())["ok"] is True


def _manifest_path() -> Path:
    matches = sorted((REPO / "artifacts" / "cdwo-20260922-r1" / "delivery").glob("*.manifest.json"))
    if not matches:
        pytest.skip("delivery manifest has not been built in this workspace")
    return matches[-1]


def test_cd080_scope_flags_stay_false_and_main_is_untouched(package):
    manifest = json.loads(Path(package["build"]["manifest"]).read_text(encoding="utf-8"))
    assert manifest["remote_push_performed"] is False
    assert manifest["main_branch_changed"] is False
    assert manifest["default_mcp_changed"] is False
    branch = subprocess.run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=REPO,
                            capture_output=True, text=True, check=True).stdout.strip()
    assert branch == "codex/md-mcp-closed-decisions-20260922"
    ancestor = subprocess.run(["git", "merge-base", "--is-ancestor", "HEAD", "main"], cwd=REPO,
                              capture_output=True, text=True)
    assert ancestor.returncode != 0            # main does not contain the feature commits
    pushed = subprocess.run(["git", "rev-parse", "--verify",
                             "origin/codex/md-mcp-closed-decisions-20260922"], cwd=REPO,
                            capture_output=True, text=True)
    assert pushed.returncode != 0              # the candidate branch was never pushed

