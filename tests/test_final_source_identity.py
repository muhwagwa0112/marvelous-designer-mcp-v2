"""F03 regressions for source and authority identity, without native claims."""

import subprocess

import pytest

from marvd_mcp.qualification.source_identity import require_same_content, source_manifest
from scripts import build_delivery


def test_fc_027_missing_tested_source_is_not_packaging():
    assert not build_delivery.packaging_only_difference(tested=None, delivered="HEAD")[
        "packaging_only"
    ]


def test_fc_028_authority_json_is_not_packaging(monkeypatch):
    def git(*args):
        if args[0] == "rev-parse":
            return "1" * 40 if args[-1].startswith("tested") else "2" * 40
        return "docs/final_closeout_20260926/data/DECISIONS.json\n"

    monkeypatch.setattr(build_delivery, "_git", git)
    assert not build_delivery.packaging_only_difference(tested="tested", delivered="delivered")[
        "packaging_only"
    ]


def test_fc_030_changed_inputs_require_reseal(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    path = tmp_path / "docs" / "DECISIONS.json"
    path.parent.mkdir()
    path.write_text('{"run":false}')
    subprocess.run(["git", "-C", str(tmp_path), "add", "docs/DECISIONS.json"], check=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(tmp_path),
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.invalid",
            "commit",
            "-qm",
            "baseline",
        ],
        check=True,
    )
    before = source_manifest(tmp_path)
    require_same_content(before, source_manifest(tmp_path))
    path.write_text('{"run":true}')
    with pytest.raises(ValueError, match="RESEAL_REQUIRED"):
        require_same_content(before, source_manifest(tmp_path))
