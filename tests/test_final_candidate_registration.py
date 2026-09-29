"""Verified final title registration in temporary settings only; no real MD/config access."""

import json
from pathlib import Path

import pytest

from marvd_mcp.shared.bootstrap import CANDIDATE_PROFILE_TITLE, FINAL_CANDIDATE_PROFILE_TITLE
from scripts import run_native_host_cases as driver


@pytest.fixture
def candidate(tmp_path):
    from marvd_mcp.bundle import install_plugin_bundle

    state = tmp_path / "private/state/v3"
    return install_plugin_bundle(
        tmp_path / "private/bundles",
        sidecar_path=tmp_path / "private/config/bridge-v3.json",
        state_root=state,
        artifact_roots=[tmp_path / "outputs"],
        secret_ref="file:" + str(state / "secret-v3.bin"),
        source_root=Path(__file__).resolve().parents[1],
        profile_id="final-candidate",
        profile_version=4,
        authority_root=tmp_path / "private/authority",
    )


def register(record, settings, anchor, title=FINAL_CANDIDATE_PROFILE_TITLE):
    return driver._register_entry(
        bundle_root=Path(record["bundle_root"]),
        wrapper_path=Path(record["wrapper_path"]),
        settings_path=settings,
        anchor=anchor,
        title=title,
        record=record,
    )


def test_verified_final_addition_preserves_existing_cdwo(candidate, tmp_path):
    settings = tmp_path / "settings.json"
    old = {
        "m_PlugInTitle": CANDIDATE_PROFILE_TITLE,
        "m_SourcePath": "protected-old-wrapper.py",
        "custom": "preserve",
    }
    original = json.dumps({"plugins": [old]}).encode()
    settings.write_bytes(original)
    result = register(candidate, settings, tmp_path / "registration")
    assert result["status"] == "registered"
    entries = json.loads(settings.read_bytes())["plugins"]
    assert entries[0] == old and entries[1]["m_PlugInTitle"] == FINAL_CANDIDATE_PROFILE_TITLE
    assert Path(result["backup"]).read_bytes() == original


@pytest.mark.parametrize("tamper", ["record_title", "wrapper_hash", "requested_title"])
def test_registration_requires_exact_verified_declaration(candidate, tmp_path, tamper):
    settings = tmp_path / "settings.json"
    original = b'{"plugins": []}'
    settings.write_bytes(original)
    title = FINAL_CANDIDATE_PROFILE_TITLE
    if tamper == "record_title":
        candidate["plugin_title"] = CANDIDATE_PROFILE_TITLE
    elif tamper == "wrapper_hash":
        candidate["wrapper_sha256"] = "0" * 64
    else:
        title = CANDIDATE_PROFILE_TITLE
    result = register(candidate, settings, tmp_path / "registration", title)
    assert result["reason_code"] == "CANDIDATE_DECLARATION_MISMATCH"
    assert settings.read_bytes() == original and not (tmp_path / "registration").exists()


def test_final_slot_collision_is_preserved(candidate, tmp_path):
    settings = tmp_path / "settings.json"
    original = json.dumps(
        {
            "plugins": [
                {
                    "m_PlugInTitle": FINAL_CANDIDATE_PROFILE_TITLE,
                    "m_SourcePath": "someone-elses-final.py",
                }
            ]
        }
    ).encode()
    settings.write_bytes(original)
    assert (
        register(candidate, settings, tmp_path / "registration")["reason_code"]
        == "PLUGIN_TITLE_OCCUPIED"
    )
    assert settings.read_bytes() == original


@pytest.mark.parametrize(
    "title,blocked", [(FINAL_CANDIDATE_PROFILE_TITLE, True), (CANDIDATE_PROFILE_TITLE, False)]
)
def test_install_preflight_only_protects_final_slot(tmp_path, monkeypatch, title, blocked):
    from marvd_mcp import config

    settings = tmp_path / "settings.json"
    original = json.dumps({"plugins": [{"m_PlugInTitle": title}]}).encode()
    settings.write_bytes(original)
    driver.configure(
        driver.DriverConfig(Path(__file__).resolve().parents[1], tmp_path / "run", "title-test")
    )
    monkeypatch.setattr(config, "PUBLIC_PLUGIN_SETTINGS", settings)

    def stop_before_build(**kwargs):
        raise InterruptedError("preflight permitted build")

    monkeypatch.setattr(driver, "stage_build", stop_before_build)
    with pytest.raises(SystemExit if blocked else InterruptedError):
        driver.stage_install(previous=None, runtime_manifest=tmp_path / "unused")
    assert settings.read_bytes() == original
    if blocked:
        assert driver._stage("install")["reason_code"] == "NOT_RUN_PROTECTED_STATE"
