"""Run-owned plugin delta rollback using real helpers and temporary settings only."""

import json
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
import test_final_candidate_registration
from native_driver_installation import rollback_registration

from scripts import run_native_host_cases as driver

# Shared pytest fixtures, registered in this module under their own names.
candidate = test_final_candidate_registration.candidate


@pytest.fixture
def registered(candidate, tmp_path):
    from marvd_mcp.shared.bootstrap import CANDIDATE_PROFILE_TITLE

    driver.configure(
        driver.DriverConfig(Path(__file__).resolve().parents[1], tmp_path, "rollback-test")
    )
    settings = tmp_path / "pluginSettings.json"
    original = json.dumps(
        {
            "plugins": [
                {"m_PlugInTitle": CANDIDATE_PROFILE_TITLE, "m_SourcePath": "protected-cdwo.py"}
            ],
            "ui": "original",
        }
    ).encode()
    settings.write_bytes(original)
    anchor = tmp_path / "private/config"
    registration = driver._register_entry(
        bundle_root=Path(candidate["bundle_root"]),
        wrapper_path=Path(candidate["wrapper_path"]),
        settings_path=settings,
        anchor=anchor,
        title=candidate["plugin_title"],
        record=candidate,
    )
    assert registration["status"] == "registered"
    installation = {
        **candidate,
        "run_id": driver.CONFIG.run_id,
        "registration": registration,
        "deployment_path": str(anchor / "deployment.json"),
    }
    return installation, settings, original, tmp_path / "private"


@pytest.mark.parametrize("unrelated_edit", [False, True])
def test_actual_run_delta_rollback_preserves_cdwo_and_unrelated_edits(registered, unrelated_edit):
    installation, settings, original, private = registered
    registration = installation["registration"]
    assert Path(registration["post_backup"]).read_bytes() == settings.read_bytes()
    if unrelated_edit:
        content = json.loads(settings.read_bytes())
        content["ui"] = "third-party-new-value"
        content["plugins"].append({"m_PlugInTitle": "another-plugin", "m_SourcePath": "another.py"})
        settings.write_text(json.dumps(content))
    result = rollback_registration(
        installation, run_id=driver.CONFIG.run_id, private_root=private, settings_path=settings
    )
    assert result["status"] == "rolled_back" and result["plugin_only"]
    content = json.loads(settings.read_bytes())
    assert content["plugins"][0] == json.loads(original)["plugins"][0]
    assert all(
        row.get("m_SourcePath") != installation["wrapper_path"] for row in content["plugins"]
    )
    if unrelated_edit:
        assert (
            content["ui"] == "third-party-new-value"
            and content["plugins"][-1]["m_SourcePath"] == "another.py"
        )
        assert result["method"] == "exact_entry_inverse_preserving_unrelated_edits"
    else:
        assert settings.read_bytes() == original and result["method"] == "exact_post_hash_restore"


def test_changed_candidate_entry_is_not_removed(registered):
    installation, settings, _, private = registered
    content = json.loads(settings.read_bytes())
    content["plugins"][-1]["m_SourcePath"] = "changed-by-third-party.py"
    settings.write_text(json.dumps(content))
    before = settings.read_bytes()
    with pytest.raises(ValueError, match="CANDIDATE_ENTRY_CHANGED_OR_AMBIGUOUS"):
        rollback_registration(
            installation, run_id=driver.CONFIG.run_id, private_root=private, settings_path=settings
        )
    assert settings.read_bytes() == before


def test_md_path_separator_rewrite_keeps_exact_candidate_identity(registered):
    installation, settings, original, private = registered
    content = json.loads(settings.read_bytes())
    for key in ("m_SourcePath", "m_PlugInFileName"):
        content["plugins"][-1][key] = content["plugins"][-1][key].replace("\\", "/")
    content["ui"] = "preserve-exit-update"
    settings.write_text(json.dumps(content))
    result = rollback_registration(
        installation, run_id=driver.CONFIG.run_id, private_root=private, settings_path=settings
    )
    assert result["status"] == "rolled_back"
    current = json.loads(settings.read_bytes())
    assert current["plugins"] == json.loads(original)["plugins"]
    assert current["ui"] == "preserve-exit-update"


def test_rollback_stage_retains_entry_on_unsettled_native(registered, tmp_path, monkeypatch):
    import native_driver_teardown

    from marvd_mcp.broker import service
    from marvd_mcp.broker.client import BrokerClient
    from marvd_mcp.shared import bootstrap, fence
    from marvd_mcp.shared.protocol import InstanceIdentity

    installation, settings, _, private = registered
    identity = InstanceIdentity(1234, "2026-09-26T00:00:00+00:00", "a" * 64, str(uuid4()))
    launch = {
        "status": "owned",
        "pid": identity.pid,
        "creation_time": identity.process_created_at,
        "md_exe_sha256": identity.executable_identity,
    }
    installation["state_root"] = str(tmp_path / "unused-state/v3")
    path = tmp_path / "bootstrap.json"
    path.write_text(json.dumps({"instance": identity.to_dict()}))
    monkeypatch.setattr(
        driver,
        "_stage",
        lambda name: (
            installation
            if name == "install"
            else {"status": "torn_down", "broker": {"stopped": True}}
        ),
    )
    monkeypatch.setattr(driver, "_launch", lambda: launch)
    monkeypatch.setattr(driver, "write_receipt", lambda *a: None)
    monkeypatch.setattr(bootstrap, "bootstrap_receipt_path", lambda *a: path)
    monkeypatch.setattr(service, "pid_alive", lambda _: False)
    monkeypatch.setattr(BrokerClient, "live", lambda *a, **k: None)
    monkeypatch.setattr(BrokerClient, "descriptor", lambda *a: None)

    class Guard:
        held = False

        def acquire(self):
            self.held = True
            return SimpleNamespace(acquired=True)

        def release(self):
            self.held = False

    monkeypatch.setattr(fence.InstanceGuard, "for_instance", lambda *a, **k: Guard())

    def unsettled(*a):
        raise ValueError("NATIVE_UNSETTLED:v4-request")

    monkeypatch.setattr(native_driver_teardown, "settled_scope", unsettled)
    before = settings.read_bytes()
    result = driver.stage_rollback_installation(SimpleNamespace())
    assert result["status"] == "residual" and result["candidate_entry_retained"] is True
    assert result["reason_code"] == "NATIVE_UNSETTLED:v4-request"
    assert settings.read_bytes() == before
