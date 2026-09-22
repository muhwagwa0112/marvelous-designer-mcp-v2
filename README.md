# MarvD MCP — v2 compatibility / v3 alpha

> **현재 권위 (2026-09-22)**: `MD-MCP-CDWO-20260922-r1` 후속 작업이 진행 중이며, 그 실행 범위·종결 규칙은
> [docs/AUTONOMOUS_EXECUTION_AUTHORITY.md](docs/AUTONOMOUS_EXECUTION_AUTHORITY.md)와 패키지의
> `data/DECISIONS.json` · `data/DEFAULTS.json` · `data/RESOLUTION_MATRIX.json`이 정합니다. 이 README와
> 과거 문서의 '사용자 결정 / 재개 요청 / 준비되면' 규칙은 그 범위에서 대체되었고, 역사 기록은 보존됩니다.
> 후보 브랜치 `codex/md-mcp-closed-decisions-20260922`, 기준 커밋 `228a3a2`.
>
> 구현 영수증: [docs/CLOSED_DECISIONS_IMPLEMENTATION_RECEIPT.md](docs/CLOSED_DECISIONS_IMPLEMENTATION_RECEIPT.md)
> gate별 상태: [docs/CLOSED_DECISIONS_VERIFICATION.json](docs/CLOSED_DECISIONS_VERIFICATION.json)
> 미실행·residual: [docs/CLOSED_DECISIONS_RESIDUALS.json](docs/CLOSED_DECISIONS_RESIDUALS.json)
> code/offline gate는 실제 수행(841 passed, 2026-09-23)했고, host gate는 own 인스턴스가 없어
> NOT_RUN_PROTECTED_STATE로 종결했습니다(통과 주장 없음). N00→N11 로컬 커밋만 있고 원격 push·main 변경·
> 기본 MCP 전환은 하지 않았습니다.

The 2026-09-21 v3 work order is **in progress**. The registered shadow is an
intermediate candidate, not a qualified replacement for the default server.
See [current implementation and host limits](docs/WORK_ORDER_STATUS_20260921.md)
and [execution notes](execution-notes.md). Historical v2 coverage reports below
do not qualify v3.

V3 uses an explicit deployment sidecar and immutable plugin bundle. Mutations
require the matching live runtime fingerprint and a configured local policy.
An unknown operation remains quarantined; changing a timeout or restarting a
client does not authorize another mutation.

Stored recovery evidence can be inspected without triggering MD or changing
ownership:

```powershell
uv run python -m marvd_mcp.recovery_report --deployment <deployment.json> --request-id <request-uuid>
```

This command reports the original result. It does not retry, restore a project,
clear quarantine, or mark an operation successful.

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

## Image to pattern drafts

`md_pattern_from_image` separates visual analysis from scene mutation:

1. `analyze` normalizes a local image and returns the provider-neutral
   `PatternDraftV1` JSON schema.
2. `accept_analysis` validates panel outlines, inferred geometry, internal
   lines, darts, and seam references.
3. `preview` requires `bust_mm`, `waist_mm`, `hip_mm`, and `height_mm`, scales
   the draft against the target avatar profile, and writes non-mutating PNG,
   SVG, and JSON artifacts.
4. `commit` returns a one-time confirmation token. The confirmed call creates a
   `.zprj` checkpoint, adds the reviewed patterns without deleting existing
   ones, and verifies the actual pattern count and names.

The default `client_schema` provider lets the connected multimodal client fill
the schema. `rest_vision` and `md_ai` use the same handoff contract, so external
submission or the official Pattern Drafter UI never becomes the authority for
scene success. A UI preview is not considered committed until the official API
reports the expected persistent pattern objects.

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
