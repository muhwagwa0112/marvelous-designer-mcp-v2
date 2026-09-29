"""N10/M06: candidate install and qualification boundaries (CD-070..CD-075, RW-043).

No MD process is contacted: the host is modelled as observed instances, the registration path is
driven with a fake Codex CLI and an owned temporary config, and every host-bound gate is recorded
as a scope outcome instead of a request to a person. Ownership is only ever proven by a launch
receipt that matches the observed process (M06 D19): a row that merely claims owned=True is
reported as an unverified claim.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))
sys.path.insert(0, str(REPO))

from marvd_mcp.bundle import compute_server_bundle_digest  # noqa: E402
from scripts.qualify_cdwo_candidate import (  # noqa: E402
    qualify_candidate,
    record_scoped_verification,
    select_owned_host,
)


def test_cd070_an_unowned_running_md_is_never_touched():
    observed = [
        {
            "pid": 16860,
            "owned": False,
            "creation_time": "2026-09-21T10:00:00",
            "exe_sha256": "a" * 64,
        },
        {
            "pid": 16861,
            "owned": False,
            "creation_time": "2026-09-21T10:05:00",
            "exe_sha256": "a" * 64,
        },
    ]
    outcome = select_owned_host(observed)
    assert outcome["status"] == "NOT_RUN_PROTECTED_STATE"
    assert outcome["reason_code"] == "UNOWNED_RUNNING_MD"
    assert outcome["mutations_allowed"] is False and outcome["user_instances_touched"] == 0
    # A claim without a launch receipt is not ownership (RW-043).
    claimed = select_owned_host(
        [
            {
                "pid": 19001,
                "owned": True,
                "creation_time": "2026-09-21T11:00:00",
                "exe_sha256": "b" * 64,
            }
        ]
    )
    assert claimed["status"] == "NOT_RUN_PROTECTED_STATE"
    assert claimed["reason_code"] == "OWNERSHIP_CLAIM_UNVERIFIED"
    receipt = {
        "receipt_id": "launch-1",
        "pid": 19001,
        "creation_time": "2026-09-21T11:00:00",
        "exe_sha256": "b" * 64,
        "candidate_id": "md-mcp-remaining-20260923-r1",
    }
    owned = select_owned_host(
        [
            {"pid": 16860, "owned": False, "creation_time": "x", "exe_sha256": "a" * 64},
            {
                "pid": 19001,
                "owned": False,
                "creation_time": "2026-09-21T11:00:00",
                "exe_sha256": "b" * 64,
            },
        ],
        [receipt],
    )
    assert owned["status"] == "owned" and owned["pid"] == 19001
    assert owned["proof"]["receipt_id"] == "launch-1"
    # A re-used pid with a different creation time is a different process.
    assert (
        select_owned_host(
            [
                {
                    "pid": 19001,
                    "owned": False,
                    "creation_time": "2026-09-21T12:00:00",
                    "exe_sha256": "b" * 64,
                }
            ],
            [receipt],
        )["reason_code"]
        == "UNOWNED_RUNNING_MD"
    )
    assert select_owned_host([])["reason_code"] == "MD_NOT_RUNNING"


def test_cd073_an_absent_host_still_runs_the_code_and_offline_gates(tmp_path):
    verification = tmp_path / "verification.json"
    ladder = qualify_candidate(
        verification_path=verification,
        instances=[],
        offline_command=[sys.executable, "-c", "print('offline ok')"],
        run=True,
        options={"native_run_path": str(tmp_path / "absent-native.json")},
    )
    # The code/offline gates really ran. The host layer now measures its protections against two
    # real observations and keeps the native cases unclaimed with the exact reason; there is no
    # aggregate phrase that would let an unrun native case read as a pass.
    assert ladder["summary"]["qualification_complete"] is False
    assert ladder["questions_asked"] == 0 and ladder["native_calls"] == 0
    assert ladder["gates"]["code"]["status"] == "passed"
    assert ladder["gates"]["offline"]["status"] == "passed"
    host = ladder["gates"]["host"]
    assert host["executed"] is True and host["status"] == "passed"
    assert host["reason_code"].startswith("NATIVE_CASES_NOT_RUN:")
    assert "RW-044" in host["unverified_case_ids"]
    assert {item["case_id"] for item in host["assertions"]} >= {"RW-042", "RW-043", "RW-048"}
    # run=True selects every phase, so the consumer layer also ran here; a host with no consumer
    # tools would scope only that layer (RW-047).
    consumer = ladder["gates"]["consumer"]
    assert consumer["executed"] is True and consumer["status"] in {"passed", "failed"}
    assert consumer["assertion_count"] >= 1
    payload = json.loads(verification.read_text(encoding="utf-8"))
    assert sorted(payload["gates"]) == ["code", "consumer", "host", "offline"]
    assert payload["summary"]["passed_count"] > 0  # the guard cases really ran
    assert payload["summary"]["not_run_count"] > 0  # and the native cases stay unclaimed
    assert payload["summary"]["qualification_complete"] is False
    text = json.dumps(payload, ensure_ascii=False).lower()
    for forbidden in (
        "waiting for",
        "await approval",
        "please confirm",
        "user_input_required",
        "prepared to proceed",
    ):
        assert forbidden not in text


def test_cd075_the_third_attempt_at_the_same_failure_does_not_run_native(tmp_path):
    from marvd_mcp.broker.bootstrap_state import BootstrapAuthority, ensure_candidate_ready
    from marvd_mcp.broker.store import JobStore

    authority = BootstrapAuthority(
        JobStore(tmp_path / "broker"), max_attempts=2, max_attempts_per_instance=4
    )
    fingerprint = "c" * 64
    first = ensure_candidate_ready(
        authority,
        instance_key="md:7",
        fingerprint=fingerprint,
        outcome={"reason_code": "BOOTSTRAP_NO_RECEIPT"},
    )
    second = ensure_candidate_ready(
        authority,
        instance_key="md:7",
        fingerprint=fingerprint,
        outcome={"reason_code": "BOOTSTRAP_NO_RECEIPT"},
    )
    third = ensure_candidate_ready(authority, instance_key="md:7", fingerprint=fingerprint)
    assert first["action"] == "trigger_bootstrap"
    assert second["state"] == "retry_exhausted" and second["action"] == "stop"
    assert third["action"] == "stop" and third["bootstrap_required"] is False
    assert third["native_calls"] == 0 and third["scoped_outcome"] == "INCONCLUSIVE"


def test_scoped_verification_ledger_keeps_gate_statuses_separate(tmp_path):
    path = tmp_path / "verification.json"
    record_scoped_verification(
        path=path,
        gate="offline",
        case_ids=["CD-050"],
        status="passed",
        run_id="run-1",
        evidence={
            "suite": "unit",
            "assertions": [{"name": "unit_suite", "passed": True, "case_id": "CD-050"}],
        },
    )
    record_scoped_verification(
        path=path,
        gate="host",
        case_ids=["CD-074"],
        status="NOT_RUN_PROTECTED_STATE",
        reason_code="UNOWNED_RUNNING_MD",
        run_id="run-1",
    )
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["gates"]["offline"]["status"] == "passed"
    assert payload["gates"]["offline"]["executed"] is True
    assert payload["gates"]["offline"]["returncode"] == 0
    assert payload["gates"]["host"]["status"] == "NOT_RUN_PROTECTED_STATE"
    assert payload["gates"]["host"]["executed"] is False
    assert payload["gates"]["host"]["returncode"] is None
    with pytest.raises(ValueError):
        record_scoped_verification(path=path, gate="unknown-gate", case_ids=[], status="passed")
    with pytest.raises(ValueError, match="PASSED_REQUIRES_MEASURED_ASSERTIONS"):
        record_scoped_verification(
            path=path,
            gate="offline",
            case_ids=["CD-051"],
            status="passed",
            evidence={"suite": "unit"},
        )
    record_scoped_verification(
        path=path,
        gate="offline",
        case_ids=["CD-051"],
        status="passed",
        run_id="run-1",
        evidence={"assertions": [{"name": "unit_suite_2", "passed": True, "case_id": "CD-051"}]},
    )
    payload = json.loads(path.read_text(encoding="utf-8"))
    # The newest record of a gate inside one run replaces the projection view: the ledger never
    # unions an older case set with new evidence and then stamps the new status over it. Callers
    # that own several parts of one gate merge them first (as the ladder does for its batches).
    assert payload["gates"]["offline"]["case_ids"] == ["CD-051"]
    # Each write left its own immutable run evidence behind.
    runs = sorted((tmp_path / "runs" / "run-1").glob("*.json"))
    assert len(runs) == 3
    assert [row.name.split("-")[0] for row in runs] == ["host", "offline", "offline"]


@pytest.fixture
def installable(tmp_path, monkeypatch):
    """A shadow install without ACLs, the real Codex config or the real plugin registry."""
    from marvd_mcp import install as install_module
    from marvd_mcp import install_v3

    settings = tmp_path / "pluginSettings.json"
    settings.write_text(
        json.dumps(
            {
                "version": 2,
                "plugins": [
                    {
                        "m_PlugInTitle": "md_startup_listener",
                        "m_SourceType": "script",
                        "m_SourcePath": "C:/legacy/listener.py",
                        "m_BaseMenuTreeByObjectName": "Plugins",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    config = tmp_path / "config.toml"
    config.write_text("[mcp_servers.other]\ncommand = \"other\"\n", encoding="utf-8")
    monkeypatch.setattr(install_v3, "_protect_state", lambda path: True)
    monkeypatch.setattr(install_module, "CODEX_CONFIG", config)
    digest = compute_server_bundle_digest(REPO)
    monkeypatch.setattr(
        install_v3.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(stdout=digest + "\n", returncode=0),
    )
    commands: list[tuple[str, ...]] = []

    def fake_codex(*args, check=True):
        commands.append(tuple(str(item) for item in args))
        if args[:2] == ("mcp", "get"):
            return SimpleNamespace(returncode=1, stdout="", stderr="")
        return SimpleNamespace(returncode=0, stdout="ok", stderr="")

    monkeypatch.setattr(install_module, "_codex_command", fake_codex)
    return {"settings": settings, "config": config, "commands": commands, "module": install_v3}


def test_cd071_registration_is_add_only_and_backed_up(tmp_path, installable):
    module = installable["module"]
    original = installable["settings"].read_bytes()
    record = module.shadow_install(
        destination=tmp_path / "install",
        artifact_root=tmp_path / "artifacts",
        source_root=REPO,
        register=True,
        plugin_settings=installable["settings"],
        allow_local_edits=False,
    )
    assert record["registration_performed"] is True
    settings = json.loads(installable["settings"].read_text(encoding="utf-8"))
    titles = [entry["m_PlugInTitle"] for entry in settings["plugins"]]
    assert titles[0] == "md_startup_listener"  # the existing entry is untouched
    assert titles.count("MarvD MCP Dispatcher v3") == 1
    receipt = json.loads(Path(record["backup_path"]).read_text(encoding="utf-8"))
    targets = {Path(item["path"]).name: item for item in receipt["targets"]}
    assert targets["pluginSettings.json"]["pre_sha256"] is not None
    assert Path(targets["pluginSettings.json"]["backup"]).read_bytes() == original
    assert any(command[:2] == ("mcp", "add") for command in installable["commands"])
    assert not any(
        command[:3] == ("mcp", "remove", "--all") or command[:2] == ("mcp", "remove")
        for command in installable["commands"]
    )


def test_cd072_a_third_party_change_is_never_overwritten(tmp_path, installable):
    module = installable["module"]
    record = module.shadow_install(
        destination=tmp_path / "install",
        artifact_root=tmp_path / "artifacts",
        source_root=REPO,
        register=True,
        plugin_settings=installable["settings"],
    )
    third_party = json.loads(installable["settings"].read_text(encoding="utf-8"))
    third_party["third_party_edit"] = True
    installable["settings"].write_text(json.dumps(third_party), encoding="utf-8")
    changed = installable["settings"].read_bytes()
    with pytest.raises(ValueError, match="CONFIG_CHANGED_SINCE_INSTALL"):
        module.rollback_shadow(Path(record["backup_path"]))
    assert installable["settings"].read_bytes() == changed  # nothing was restored over it


def test_cd071_a_second_shadow_install_does_not_replace_the_first(tmp_path, installable):
    module = installable["module"]
    module.shadow_install(
        destination=tmp_path / "install",
        artifact_root=tmp_path / "artifacts",
        source_root=REPO,
        register=True,
        plugin_settings=installable["settings"],
    )
    with pytest.raises(ValueError, match="already registered"):
        module.shadow_install(
            destination=tmp_path / "install2",
            artifact_root=tmp_path / "artifacts",
            source_root=REPO,
            register=True,
            plugin_settings=installable["settings"],
        )
