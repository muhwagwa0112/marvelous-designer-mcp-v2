from __future__ import annotations

import asyncio

from marvd_mcp import server
from marvd_mcp.jobs import JobStore
from marvd_mcp.security import ConfirmationStore
from marvd_mcp.server import mcp, md_workflow_execute


def test_expected_public_tools_are_registered():
    tools = asyncio.run(mcp.list_tools())
    names = {tool.name for tool in tools}
    required = {
        "md_status",
        "md_app",
        "md_capability_search",
        "md_capability_describe",
        "md_dependency_status",
        "md_coverage_report",
        "md_api_invoke",
        "md_ui_invoke",
        "md_ui_catalog",
        "md_workflow_execute",
        "md_transaction_begin",
        "md_transaction_commit",
        "md_transaction_rollback",
        "md_job_get",
        "md_job_cancel",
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


def test_tool_annotations_are_present():
    tools = asyncio.run(mcp.list_tools())
    by_name = {tool.name: tool for tool in tools}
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


def test_rest_callback_confirmation_dispatches_with_fresh_callback_id(tmp_path, monkeypatch):
    dispatched = []
    monitors = []

    class Dispatcher:
        def submit(self, operation, risk, **kwargs):
            dispatched.append(operation)
            return {"status": "ok", "result": {"accepted": True}}

    class Executor:
        def submit(self, *args):
            monitors.append(args)

    monkeypatch.setattr(
        server.engine,
        "confirmations",
        ConfirmationStore(path=tmp_path / "confirmations.json", secret=b"k" * 32),
    )
    monkeypatch.setattr(server.engine, "jobs", JobStore(tmp_path / "jobs"))
    monkeypatch.setattr(server.engine, "_dispatcher", lambda pid: Dispatcher())
    monkeypatch.setattr(server, "callback_executor", Executor())
    arguments = {"request": {"url": "https://example.invalid", "method": 0}}

    planned = md_workflow_execute("rest_callback_request", arguments=arguments, as_job=True)
    confirmed = md_workflow_execute(
        "rest_callback_request",
        arguments=arguments,
        as_job=True,
        confirmation_token=planned["confirmation_token"],
    )

    assert confirmed["status"] == "working"
    assert len(dispatched) == 1
    callback_id = dispatched[0].kwargs["callback_id"]
    assert monitors[0][2] == callback_id
