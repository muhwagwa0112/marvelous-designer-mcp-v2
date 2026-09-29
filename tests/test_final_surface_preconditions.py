"""Classify only proven pre-mutation missing profiles as NOT_RUN, no native calls."""

from types import SimpleNamespace

import pytest
import test_final_surface_scope
from test_final_surface_scope import REPO

# Shared pytest fixtures, registered in this module under their own names.
driver = test_final_surface_scope.driver


@pytest.mark.parametrize(
    "phase,effect,message,expected",
    [
        ("before", "none", "NOT_RUN_PROFILE_INPUT_MISSING:simulation", "NOT_RUN"),
        ("read", "none", "NOT_RUN_INSTALLED_PROFILE_MISSING:simulation:absent", "NOT_RUN"),
        ("local", "none", "NOT_RUN_PROFILE_INPUT_MISSING:image_pattern", "NOT_RUN"),
        ("mutation", "applied", "NOT_RUN_INSTALLED_PROFILE_MISSING:late", "FAILED"),
        ("read", "unknown", "NOT_RUN_PROFILE_INPUT_MISSING:late", "FAILED"),
        ("read", "partial", "NOT_RUN_PROFILE_INPUT_MISSING:late", "FAILED"),
        ("before", "none", "NOT_RUN_NEW_WIRING_BUG", "FAILED"),
        ("before", "none", "BROKEN_ADAPTER", "FAILED"),
    ],
)
def test_preconditions_respect_actual_attempt_boundary(
    driver, tmp_path, monkeypatch, phase, effect, message, expected
):
    monkeypatch.setattr(driver, "require_live_candidate", lambda inputs: {"status": "owned"})

    class Client:
        async def call_tool(self, tool, args):
            return SimpleNamespace(
                isError=False, structuredContent={"status": "ok", "effect_state": effect}
            )

    async def run(scenario, inputs, root):
        journal = []
        if phase != "before":
            tool, args = {
                "read": ("md_scene_inspect", {}),
                "mutation": ("md_domain_run", {}),
                "local": ("md_pattern_from_image", {"action": "preview"}),
            }[phase]
            await driver.settled_call(Client(), tool, args, journal)
        raise ExceptionGroup("MCP context exit", [ValueError(message)])

    monkeypatch.setattr(driver, "run_mcp_scenario", run)
    result = driver.execute_scenario(
        {"id": "simulation", "domain": "simulation"}, {}, tmp_path / "run", REPO
    )
    assert result["status"] == expected
    assert result["attempt_scope"]["read_calls_attempted"] == int(phase == "read")
    assert result["mutation_attempted"] is (phase == "mutation")
    assert result["native_execution_attempted"] is (phase in {"read", "mutation"})
    if expected == "NOT_RUN":
        assert result["required_unresolved"] and result["implementation"] == "PARTIAL"


def test_unexpected_setup_exception_is_failed(driver, tmp_path, monkeypatch):
    def broken(inputs):
        raise KeyError("deployment-wiring")

    monkeypatch.setattr(driver, "require_live_candidate", broken)
    result = driver.execute_scenario({"id": "simulation"}, {}, tmp_path / "run", REPO)
    assert result["status"] == "FAILED" and result["native_execution_attempted"] is False


def test_mutation_attempt_is_recorded_even_if_call_raises(driver, tmp_path, monkeypatch):
    monkeypatch.setattr(driver, "require_live_candidate", lambda inputs: {"status": "owned"})
    journal = []

    class Client:
        async def call_tool(self, *args):
            raise ValueError("NOT_RUN_PROFILE_INPUT_MISSING:transport")

    async def run(*args):
        return await driver.settled_call(Client(), "md_domain_run", {}, journal)

    monkeypatch.setattr(driver, "run_mcp_scenario", run)
    result = driver.execute_scenario(
        {"id": "simulation", "domain": "simulation"}, {}, tmp_path / "run", REPO
    )
    assert result["status"] == "FAILED" and result["mutation_attempted"] is True
    assert journal[0]["attempt_scope"] == "mutation" and journal[0]["response_received"] is False


@pytest.mark.parametrize(
    "scenario,profiles",
    [
        (
            {"id": "simulation", "domain": "simulation"},
            {"simulation": {"profile_id": "absent", "payload": {}}},
        ),
        (
            {"id": "image_pattern"},
            {
                "image_pattern": {
                    "profile_id": "final.image",
                    "payload": {"recipe_profile": "absent"},
                }
            },
        ),
    ],
)
def test_real_scenario_preflight_detects_missing_profile_before_first_read(
    driver, tmp_path, monkeypatch, scenario, profiles
):
    monkeypatch.setattr(driver, "require_live_candidate", lambda inputs: {"status": "owned"})
    monkeypatch.setattr(driver, "checked_file", lambda ref: tmp_path / "deployment.json")
    closed = []
    context = SimpleNamespace(
        bridge=SimpleNamespace(
            profile_version=4,
            verify_authority_root=lambda: None,
            domain_profiles={"recipe": {}, "simulation": {}},
        ),
        close=lambda: closed.append("context"),
    )
    monkeypatch.setattr("marvd_mcp.bootstrap.create_v3_runtime", lambda *a, **k: context)
    monkeypatch.setattr(
        "marvd_mcp.server.create_server",
        lambda context: SimpleNamespace(close=lambda: closed.append("server")),
    )
    result = driver.execute_scenario(
        scenario, {"deployment": {}, "profiles": profiles}, tmp_path / "run", REPO
    )
    assert result["status"] == "NOT_RUN"
    assert "NOT_RUN_INSTALLED_PROFILE_MISSING" in result["reason"]
    assert (
        result["attempt_scope"]["read_calls_attempted"] == 0
        and result["mutation_attempted"] is False
    )
    assert closed == ["server", "context"]
