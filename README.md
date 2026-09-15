# MarvD MCP v2

`marvd-mcp` is a Windows-only, local stdio MCP server for Marvelous Designer.
It uses two execution routes:

1. a one-shot Python plug-in dispatcher for the official `*_api` modules; and
2. Microsoft UI Automation for controls that the Python API does not expose.

Unlike the legacy listener on this PC, the dispatcher handles exactly one signed
request and returns. It never blocks the Marvelous Designer GUI in a socket
`accept()` loop and it does not expose arbitrary Python execution.

## Development

```powershell
uv sync --extra dev
uv run pytest
uv run ruff check .
uv run python -m marvd_mcp
uv run python scripts/mcp_smoke.py
uv run python scripts/live_smoke.py
uv run marvd-mcp-doctor
uv run marvd-mcp-doctor --strict
```

## Install beside the legacy server

```powershell
uv run marvd-mcp-install --shadow-name marvelous-designer-v2
```

The installer backs up `pluginSettings.json` and the existing Codex MCP entry,
adds `MarvD MCP Dispatcher` without removing `md_start_listener`, and registers
the new stdio server under the shadow name. Run `--rollback` to restore the
captured configuration.

After the strict gate and real-app smoke tests pass, switch the default name and
remove only the legacy plug-in registration:

```powershell
uv run marvd-mcp-install --cutover
```

Cutover stores complete pre-change copies of Codex `config.toml` and Marvelous
Designer `pluginSettings.json`. To roll back, pass the reported backup folder:

```powershell
uv run marvd-mcp-install --rollback --backup <cutover-backup-folder>
```

Rollback is hash guarded and refuses to overwrite either configuration after an
unrelated post-cutover edit.

## Safety model

- API calls are limited to runtime-discovered Marvelous Designer modules and
  callables. There is no `exec` tool.
- Destructive or open-world operations require a short-lived, one-time
  confirmation token.
- A transaction or automatic `.zprj` checkpoint protects mutating workflows.
- Cloud authentication and credential entry remain user-controlled.

Asynchronous `rest_api` callback functions use signed callback files and the
existing `md_job_get` / `md_job_cancel` interface. They require `as_job=true`
and an external-operation confirmation token before any request is submitted.

The strict coverage gate requires route-appropriate evidence for every current
capability and an explicit dependency record for unavailable hardware.
`marvd-mcp-doctor --strict` is the final local gate; discovery alone cannot pass
it.

Runtime state, requests, evidence, and local backups live under
`%LOCALAPPDATA%\MarvD\MCP\v2`; they are never committed to this repository.

## Official API hardening (2026-09-15)

- [Implementation authority and full follow-on specification](docs/OFFICIAL_API_INTEGRATION_PLAN.md)
- [Implemented scope, offline evidence, and remaining host checks](docs/IMPLEMENTATION_RECEIPT_20260915.md)
- [Machine-readable implementation tasks](docs/implementation_tasks.json)

This branch adds checkpoint validation, corrected pattern getters, durable prepared
REST submissions, response correlation, safer job states, and an offline edit
planner. `md_edit_plan` only compiles rename/fabric/save steps from supplied data;
its output is NOT approved or executable. The full workflow apply engine is planned,
not implemented by this patch.

Run only the targeted checks for this change:

```powershell
uv run pytest tests/test_offline_hardening.py -q
uv run python -m marvd_mcp.planning examples/offline_edit_request.json
```

For REST approval retries, retain `prepared_action_id` and the original arguments.
Token-only retries also resolve the prepared action. Reusing an action does not
resubmit it. Cancelling observation does NOT cancel an accepted remote request.
`unknown_outcome` requires inspection, not an automatic retry.

Update the server and dispatcher together. Neither a passing offline test nor an
old strict-coverage receipt certifies this branch on an installed MD build. Review
the host gate in the receipt before cutover. No installation or live MD execution
was performed while preparing this branch.
