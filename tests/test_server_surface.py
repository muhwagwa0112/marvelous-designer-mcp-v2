from __future__ import annotations

import asyncio

import pytest

from marvd_mcp.bootstrap import create_offline_runtime
from marvd_mcp.server import create_server, md_workflow_execute
from marvd_mcp.ui import UIAutomation


@pytest.fixture(scope="module")
def compat_tools(tmp_path_factory):
    """The full public surface. The default core mode hides runtime tools on an offline
    runtime, so the complete registration is listed in compat mode."""
    server = create_server(
        create_offline_runtime(tmp_path_factory.mktemp("compat-state")), tool_mode="compat"
    )
    try:
        yield asyncio.run(server.list_tools())
    finally:
        server.close()


def test_expected_public_tools_are_registered(compat_tools):
    names = {tool.name for tool in compat_tools}
    required = {
        "md_status",
        "md_app",
        "md_capability_search",
        "md_capability_describe",
        "md_dependency_status",
        "md_coverage_report",
        "md_api_invoke",
        "md_api_batch",
        "md_fabric_physics",
        "md_project_state",
        "md_ui_invoke",
        "md_pattern_from_image",
        "md_ui_catalog",
        "md_workflow_execute",
        "md_transaction_begin",
        "md_transaction_commit",
        "md_transaction_rollback",
        "md_job_get",
        "md_job_cancel",
        "md_broker_submit",
        "md_broker_status",
        "md_broker_events",
        "md_broker_cancel",
        "md_project",
        "md_scene",
        "md_pattern",
        "md_sewing",
        "md_fabric",
        "md_avatar",
        "md_simulation",
        "md_animation",
        "md_render",
        "md_retopology",
        "md_trim",
        "md_view",
        "md_connect_ai",
        "md_goz",
        "md_settings",
    }
    assert required <= names
    assert "execute_python" not in names


def test_ui_adapter_supports_locale_independent_combo_index():
    constants = UIAutomation.invoke.__code__.co_consts
    assert "option_index" in constants
    assert "semantic_invoke" in constants


def test_tool_annotations_are_present(compat_tools):
    by_name = {tool.name: tool for tool in compat_tools}
    assert by_name["md_status"].annotations.readOnlyHint is True
    assert by_name["md_api_invoke"].annotations.destructiveHint is True
    assert by_name["md_api_invoke"].annotations.openWorldHint is True


def test_rest_callback_workflow_is_guarded_before_network_dispatch():
    result = md_workflow_execute(
        "rest_callback_request",
        arguments={"request": {"url": "https://example.invalid", "method": 0}},
        as_job=True,
    )
    assert result["status"] == "input_required"
    assert result["confirmation_token"]
