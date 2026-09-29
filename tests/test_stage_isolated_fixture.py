"""Isolated fixture staging keeps the source untouched and proves the copy hash (R5 preparation)."""

import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from scripts.stage_isolated_fixture import stage_copy  # noqa: E402


def test_stage_copy_preserves_bytes_and_reports_both_hashes(tmp_path):
    source = tmp_path / "fixture.zprj"
    source.write_bytes(b"zprj-payload")
    staged = stage_copy(source, tmp_path / "stage" / "fixture.zprj")
    assert staged["source_sha256"] == staged["copy_sha256"]
    assert Path(staged["copy"]).read_bytes() == source.read_bytes()
    assert staged["bytes"] == source.stat().st_size


def test_stage_copy_refuses_a_missing_source(tmp_path):
    with pytest.raises(FileNotFoundError, match="FIXTURE_SOURCE_MISSING"):
        stage_copy(tmp_path / "absent.zprj", tmp_path / "stage" / "fixture.zprj")
