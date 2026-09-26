"""A distinct reviewed v4 title coexists with the historical candidate namespace."""

import json
from pathlib import Path

import pytest

from marvd_mcp.bundle import install_plugin_bundle
from marvd_mcp.shared.bootstrap import (
    CANDIDATE_PROFILE_TITLE,
    FINAL_CANDIDATE_PROFILE_TITLE,
    BootstrapMismatch,
    bundled_profile,
)
from marvd_mcp.ui_worker import UIWorkerError, declared_entry_title


def test_final_title_is_bound_to_unchanged_v4_profile_schema(tmp_path):
    record = install_plugin_bundle(
        tmp_path / "bundles",
        sidecar_path=tmp_path / "anchor/bridge-v3.json",
        state_root=tmp_path / "state/v3",
        artifact_roots=[tmp_path / "artifacts"],
        secret_ref="file:" + str(tmp_path / "state/v3/secret-v3.bin"),
        profile_id="final-candidate",
        profile_version=4,
        authority_root=tmp_path / "authority",
        source_root=Path(__file__).resolve().parents[1],
    )
    manifest = json.loads((Path(record["bundle_root"]) / "manifest.json").read_bytes())
    assert record["plugin_title"] == FINAL_CANDIDATE_PROFILE_TITLE
    assert bundled_profile(manifest)["accepted_versions"] == (4,)
    assert (
        declared_entry_title(manifest, FINAL_CANDIDATE_PROFILE_TITLE)
        == FINAL_CANDIDATE_PROFILE_TITLE
    )
    with pytest.raises(UIWorkerError, match="UI_PLUGIN_TITLE_PROFILE_MISMATCH"):
        declared_entry_title(manifest, CANDIDATE_PROFILE_TITLE)
    manifest["profile"]["title"] = "arbitrary menu item"
    with pytest.raises(BootstrapMismatch):
        bundled_profile(manifest)


def test_historical_candidate_still_valid_and_cannot_select_final_title():
    manifest = {
        "profile": {
            "version": 4,
            "accepted_command_versions": [4],
            "authority_root": "D:/owned/authority",
            "title": CANDIDATE_PROFILE_TITLE,
        }
    }
    assert bundled_profile(manifest)["title"] == CANDIDATE_PROFILE_TITLE
    with pytest.raises(UIWorkerError, match="UI_PLUGIN_TITLE_PROFILE_MISMATCH"):
        declared_entry_title(manifest, FINAL_CANDIDATE_PROFILE_TITLE)
