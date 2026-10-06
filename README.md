# MarvD MCP — v2 compatibility / v3 alpha

## Ordinary garment authoring

Use the ordinary document runtime for making garments. Fixture deployments are
for their explicitly installed workflows and do not grant permission to edit an
arbitrary open document.

```powershell
uv run python -m marvd_mcp.install --authoring --name marvd --replace-existing
uv run python -m marvd_mcp --runtime authoring
```

The authoring installer backs up the affected configuration, replaces only the
selected MCP entry, preserves its timeouts and unrelated settings, and keeps
other MD plug-ins. It uses the shared default dispatcher state directory.
For garment quality (drafting, sewing, plates, staged draping, fabric physics,
verification) agents should load the `skills/md-garment-authoring` skill; link
it into `~/.claude/skills/` or `~/.codex/skills/` (a directory junction keeps it
current with this checkout).

### Fast authoring (batches, physics, fewer round trips)

- **`md_api_batch`** runs up to 5000 MD API calls inside MD in one dispatch (a garment
  build is hundreds of calls; one round trip each made it the slowest part of authoring).
  Every call is checked like `md_api_invoke`; arguments may reference earlier results with
  `{"$ref": "<id>"}`; `expect` asserts returns (e.g. `true` for `AddSeamlinePairGroup`);
  the batch carries its highest call risk and a destructive batch needs one confirmation.
  Long batches run as ~3 s native slices that the server continues automatically (`slices`
  in the result), so MD stays responsive and no dispatch nears its timeout. `$ref` may not
  feed an Export/Save path (the output-path policy only judges literal paths), and
  self-sewing is re-checked after `$ref` resolution. `utility_api.Simulate` stays with
  `md_simulation_run`.
  ```python
  md_api_batch(calls=[
      {"id": "p", "module": "pattern_api", "function": "CreatePatternWithPoints",
       "args": [[[0, 0, 0], [200, 0, 0], [200, 300, 0], [0, 300, 0]]], "expect": {"type": "int"}},
      {"module": "pattern_api", "function": "SetPatternPieceName", "args": [{"$ref": "p"}, "Front"]},
  ])
  ```
- **`md_fabric_physics`** reads or edits a `.zfab`'s physical properties (bending, stretch,
  shear, buckling ratio/stiffness, thickness, density, friction, damping — the API has no
  setters) and can `AddFabric` the result or `ReplaceFabric` an existing fabric in place.
- **`MARVD_MCP_TRUSTED_ROOTS`** (os.pathsep-separated absolute folders): saves and exports
  inside them need no confirmation round trip, overwrites included.
- **`md_simulation_run`** runs ≤10-step native `Simulate` calls for ~1.5 s per dispatch
  inside MD (`simulate_for`, one viewport refresh per slice); a 200-step drape takes a
  handful of round trips instead of 20, and cancellation is still checked between slices.
  It no longer saves a checkpoint first unless `checkpoint=True`.
- **Automatic checkpoints** (a full `.zprj` save, ~4 s) precede only destructive or
  scene-replacing operations by default (`checkpoint=None` on `md_api_invoke` and
  `md_workflow_execute`, including `as_job`); `True` also checkpoints mutating calls and
  arrange/trim/graphic workflows, `False` skips it. The newest
  `MARVD_MCP_AUTO_CHECKPOINT_KEEP` (default 20; `0` keeps all) are kept.
- **Retention**: an authoring server prunes `responses/` and `transport_requests/` records
  older than `MARVD_MCP_RETENTION_DAYS` (default 3) at start, moves queue files of exited MD
  processes to `failed/stale/`, removes their pump files and trims automatic checkpoints to
  the newest `MARVD_MCP_AUTO_CHECKPOINT_KEEP`; expired confirmation tokens are dropped from
  `confirmations.json`.
- **Blocking dialogs**: a call made while MD shows a modal dialog is refused at once with
  `MD_MODAL_DIALOG_OPEN` and the dialog title (nothing is sent), instead of waiting out its
  timeout. `md_status` and `md_request_status` add the dialog's text and buttons. Calls known
  to open one (sewing a line to itself, OBJ/FBX export without options, `ExportFabric`) are
  refused before dispatch, and a function used with the wrong module name gets the right
  module in the error. An old heartbeat is refreshed once before a call is refused as
  `NATIVE_BUSY`.
- **Enum arguments**: `{"$enum": "CloApiAnchorPoint", "name": "<member>"}` (or `"value"`,
  dotted names for nested enums) passes an `ApiTypes` enum member, e.g. to
  `PlaceTopstitchOnInternalLine` or the option fields of `SetMaterialProperties`.
- **Non-blocking server**: `md_api_invoke`, `md_api_batch`, `md_workflow_execute`, `md_read`,
  `md_fabric_physics` and `md_job_get` run off the event loop, so `md_status`, `md_job_get`
  and `md_job_cancel` answer during a long call; native dispatches from one server queue on
  an engine lock instead of failing with `DISPATCH_PENDING` (`DISPATCH_QUEUE_TIMEOUT` if a
  call cannot get MD within its timeout; nothing is sent then).
- **Transport**: the client caches the MD target per process (no process scan per call),
  polls 1, 2, 4 … 50 ms after the wake message, and waits up to 0.5 s for a stale busy flag
  to clear. Script registration and MD base/asset/library folder changes need confirmation;
  `CleanFilePath`/`ValidateCLOFile*` are read-only.

Restart existing MCP connections after updating this source. The resident MD
dispatcher reloads itself: at most once a second the pump compares the dispatcher and
`shared/` files with the ones it was loaded from and, once a change has been stable for one
more check, hands over to the new code (a version that fails to load is recorded and the
current code keeps serving). An MD session
started with a dispatcher older than this mechanism needs one restart (or one run of the
plug-in from MD's Plugins menu).
An MCP-only `--state-root` cannot change the environment of an already running
MD process; a mismatch is reported before dispatch. Bootstrap UI work runs in
a bounded subprocess, so an unresponsive accessibility provider does not hold
the MCP caller indefinitely.

`--runtime qualified --deployment <path>` explicitly selects an installed
deployment. Existing `--deployment <path>` commands remain supported. The
status response identifies the selected runtime, connection, pending native work
and active transaction. Full validation coverage is available only through
`md_coverage_report` or `md://coverage`.

The default `--tool-mode core` exposes tools for the selected runtime.
`--tool-mode advanced` adds diagnostics and domain aliases; `--tool-mode compat`
exposes all legacy tools. `MARVD_TOOL_MODE` sets the same default through the
environment. Domain aliases advertise only their supported actions. These modes
change discovery, never execution authority. `md_read` provides the read-only
scene/catalog workflows; mixed API/UI/workflow execution remains guarded.

`md_capability_search` returns eight compact matches by default, prioritizing
exact IDs/function names, runtime readiness and workflows. Use
`md_capability_describe` for full signatures. Catalog readiness does not certify
a live connection or grant authority.

Use `md_batch_edit` for one authoring edit intent, for example:

```python
md_batch_edit(batch_id="front-properties-001", steps=[
    {"step_id": "rename", "module": "pattern_api", "function": "SetPatternPieceName",
     "args": [0, "Front"], "expected_name": "Pattern 1"},
    {"step_id": "layer", "module": "pattern_api", "function": "SetPatternLayer",
     "args": [0, 1], "expected_name": "Pattern 1"},
])
```

The 1–64 step batch supports pattern names, layers, particle distance and the
per-pattern simulation switches `SetPatternFreeze`, `SetPatternHide3D` and
`SetPatternStrengthen` (boolean values), plus fabric names. It validates input and target identities, saves one checkpoint,
then executes in order. Repeated targets use their initial `expected_name`, even
after a rename. Applied, failed, uncertain and unrun steps remain stored; reusing
the batch ID observes the same intent and never resumes or replays it. Use
`md_batch_get(batch_id)` for compact observation and `md://batches/{batch_id}`
for the stored record. Successful setters mean authenticated native returns,
not a visual inspection of the garment.

### Editing existing garments in place

Rebuilding a garment from a fresh project for every tweak is unnecessary:

- `morph_patterns` (`md_workflow_execute`) moves every outline point of named
  patterns in one dispatch: `edits=[{"pattern_name": ..., "points": [[x, y], ...]}]`
  in native point order. The point count must match (topology changes need a
  rebuild), substeps that would self-intersect are refused before any write, and
  each pattern is verified by point readback. Seams on unchanged lines survive.
  Bezier control points are not outline points and keep their positions.
- `delete_patterns` (destructive, checkpointed) deletes uniquely named patterns,
  re-verifying each name right before its delete and confirming the surviving
  catalog afterwards, so one garment can be removed and rebuilt in place.
- `pattern_bounds_3d` (`md_read`) returns per-pattern 3D bounds in mm (MD axes,
  +Y up) from a temporary garment-only OBJ export; `name_prefix` filters. Use it
  for placement checks instead of exporting and parsing whole scenes.

An active transaction whose MD process has exited or been replaced is settled
as `interrupted` (its checkpoint file is kept) by status, batch and transaction
calls, so it no longer blocks later edits.

Job status is a summary by default, with original requests/results/receipts
retained separately. `md_job_get` and `md_broker_status` accept `wait_ms`,
`after_version`, and `detail="selected"` with explicit `fields`. Pass back the
returned version unchanged; local versions are strings and broker versions are
integers. Unchanged responses omit payloads. Local waits are capped at 30 seconds,
broker waits at 10 seconds. Broker events use `limit` (default 50, maximum 200)
and `next_cursor`, passed as `after` on the next call. Candidate reads wait up to
one second by default and return a job handle if still running.

Each job response states `job_backend`, `survives_disconnect`, and `poll_tool`.
Ordinary executor jobs belong to their MCP server and receive cancellation on
shutdown; an in-flight native call cannot be forcibly stopped. Broker jobs outlive the client.
Prepared external observations retain state across disconnects; cancelling
observation does not cancel the external request. Retrieve local raw results only
when needed through `md://jobs/{job_id}/result`. `md_broker_result` remains a
hash-pinned base64 transfer/debugging path, backed by cached canonical bytes.

For longer draping, call `md_simulation_run(steps=120, chunk_steps=5)`. It returns
a job immediately; use `md_job_get` to observe completed steps and `md_job_cancel`
to stop between calls. Ordinary raw `Simulate` calls accept 1–10 steps; larger
requests return `SIMULATION_BATCH_REQUIRED` before native entry. Separate calls
do not assert continuous solver history. A single native call can still be slow
or unresponsive and cannot be forcibly cancelled by the bridge.

Successful native simulation calls now request `Refresh3DWindow`; project saves
and snapshots refresh before capture. `viewport_refresh` is reported separately:
a redraw failure does not erase solver completion or replay any solver steps.
This reports a returned redraw call, not a pixel comparison or convergence.

The ordinary authoring runtime also exposes these `md_workflow_execute` routes:

- `list_graphic_styles`: the full indexed Object Browser catalog, including unused
  styles. `GetGraphicStyleCount`/`GetGraphicStyleName` describe the used subset in
  the observed build and must not be used to predict a new style index.
- `place_graphic`: explicit placement with catalog identity and native item-count
  readback. Reassigning through raw `SetGraphicStyleToGraphic` can reset layout;
  item insertion order must not be replaced with sorted pattern order.
- `import_obj_trim`: `arguments={"path":"C:/assets/boots.obj","scale":1.0}` imports
  local OBJ geometry with `ImportFileW`, `ImportObjectType=1`, and additive options.
  It checks OBJ/MTL texture dependencies and observes the indexed trim catalog and
  available avatar getters. Style creation is distinct from verified instance
  placement. `ImportTrim` on OBJ is rejected before native entry because that
  binding silently did nothing in the observed build. No fallback import is tried.
- `arrangement_context`: returns the current native arrangement catalog and avatar
  observations. An empty catalog is unsupported, not a successful placement.
- `arrange_pattern`: resolves a unique named arrangement against the current
  pattern identity, applies orientation/position, then alternates the native
  shape style before applying the requested shape so metadata changes take effect.

`place_graphic` arguments require `pattern_index`, `expected_pattern_name`,
`x`, `y`, `width`, `height`, `rotation`, `z_offset`, and either `image_path` or
`style_index` plus `expected_style_name`. Choose either the explicit native
`face_raw` integer, or `face="front"|"back"|"both"` together with
`face_mapping="MD2026.1.149"`. The semantic mapping is restricted to that observed
build (0 both, 1 front, 2 back); raw integers are never silently remapped.
Positions describe the graphic centre in the native pattern frame (X right,
Y down), not its upper-left corner. An asymmetric pattern's native origin need
not coincide with its geometric bounding-box minimum. Successful item-count
readback does not certify visual alignment.

`arrange_pattern` requires `pattern_index`, `pattern_name`, `arrangement_name`,
`position=[positionX,positionY,offset]`, `orientation` and `shape="Flat"|"Curved"`.
Position/orientation components are native integers. Supply
`expected_catalog_fingerprint` from `arrangement_context` to reject a changed
catalog. Body and neck markers have different native coordinate conventions;
the bridge does not invent a universal front/back offset. Metadata readback and
pattern identity are returned separately from physical placement, which remains
unverified until the actual garment is inspected.

OBJ trim scale 1 uses native millimetres. Automatic arrangement-point generation
is disabled for props; `bAddArrangementPoints` requests generation rather than
preservation. The native arrangement API was observed to follow the last loaded
avatar, and selecting another avatar in the UI did not establish API ownership.
These workflows never reorder or reimport avatars to work around that behavior.
Cloth pattern counts exclude trims; exported names such as `Mesh` are not stable
source-object identities.

For the separate Blender MCP dependency, match the addon protocol to its MCP
server. `uvx --python 3.11 mcp-for-blender addon-paths` lists installations;
`uvx --python 3.11 mcp-for-blender install-addon --addons-dir <active-version-addons-directory>`
targets the Blender version actually in use. Do not assume the newest installed
Blender directory is the running version. Back up its existing addon first, then
disable/enable it and start its server again. Existing MCP clients may retain a
dead socket and need reconnection after that reload. This repository does not
vendor or modify the third-party Blender server.

Native color, graphic dimensions and placement DTOs now return `$type`/`fields`
instead of only an opaque object representation. Serialization is bounded and
only reads known fields on the exact installed `ApiTypes` class. Unknown types
remain diagnostic values. Runtime discovery exposes newer functions and signatures
without claiming that presence alone establishes a qualified executable binding.

After an authoring timeout, use `md_request_status(request_id)` rather than
repeating the operation. Signed original requests and responses remain available
across client sessions and MD exits. Unsettled requests block fresh dispatch for
the same process instance. An authenticated late result can settle a job; a
partially finished simulation remains interrupted without replaying its remaining
steps. Transactions from exited processes retain their checkpoints and do not
suppress checkpoints in a newly started MD process.

Unsettled responses include the authenticated pump's last busy/modal observation
and its age when available. A native modal event loop can update that observation
without re-entering the dispatcher. It neither dismisses dialogs nor retries an
uncertain operation; use the original request ID to observe its eventual result.

Native pattern JSON imports receive bounded geometry, reference and sewing
preflight before MD reads the file. On Windows the input stays open without
write sharing until import returns. Straight pattern creation and point edits
also reject definite outline intersections and degeneracies before native entry.
Curved-path validation is limited; preflight does not guarantee that MD's native
importer or simulation will not crash.

API and workflow calls now use a resident Win32 message-only bridge in MD.
The first connection starts the plug-in once; subsequent requests post a
wake-up message to its hidden window and run on MD's main thread without
bringing the application forward or clicking its menus. The timer yields
between requests, pauses for modal dialogs, and preserves signed receipts,
exact process/session identity and one-time native entry. An unavailable pump
does not trigger a UI fallback or replay a possibly completed mutation.

Install a bundle built from this source to use the resident v3/v4 bridge.
Existing immutable bundles retain their original implementation. UI-only
features still use their explicitly requested reviewed UI routes.

The installer-bound native startup helper loads only the registered immutable
wrapper on MD's GUI thread. With the matching Qt 6.10.3 SDK-built starter, a
cold Python engine is initialized by MD's own registered plug-in action,
without desktop input. The helper never calls Python's initialization API,
and a pending native operation is never replayed during startup recovery.

`scripts/install_background_bridge.py` installs a probe bundle, or the reviewed
domain bindings when given `--runtime <captured runtime_api_manifest.json>`.
Use the returned deployment path with `python -m marvd_mcp --deployment <path>
--allow-local-edits`. The installer preserves other plug-ins and keeps each
installed bundle and its state in a separate directory.

With `--runtime`, omitting `--consumers` runs the existing bounded Blender/OpenUSD
discovery once. To use previously captured discovery data, pass
`--consumers <consumers.json>`. An explicit `{"consumers": {}}` disables discovery
and records both consumers as missing; a partial map preserves supplied entries.
Malformed input, including an explicit JSON `null`, is rejected before registration.
The installation anchor's `policy-inventory.json` records installed profile IDs
and missing dependencies. Its `resolved` state describes configuration, not native
execution or external-motion verification.

On the observed MD 2026.1 build, FBX skeletal motion uses the native
`bCreateAvatarJointAnimation` field. The runtime probe records its actual type
and value; the motion profile enables it and preserves garments with `bAdd`.
This import requires an empty avatar scene and observes one imported avatar.
`loaded_verified` still requires source/native skeleton, rest-pose and sampled
pose comparison. Sampling uses the imported animation layer's range, which can
be longer than the current playback window; motion inspection does not start
garment recording. The richer external-motion garment lifecycle remains separate
from `record_current` and requires its arrangement, recording and cache observers.

`animation/external_motion` connects the matched FBX import, initial-frame garment
and avatar OBJ observations, native recording, and the reviewed USD cache reader.
It preserves the garment's prepared world placement. Missing placement or real
surface intersections stop recording and retain the successful import evidence.
FBX source-unit metadata determines native import scale; source/native world
surface area also checks the imported unit class. This does not certify garment fit.

`simulation/settle_current` runs bounded solver chunks and observes native OBJ
geometry after each chunk. Its calibrated geometric-rest result is separate from
native step completion, collision clearance and solver-state continuity. Pattern
area calibration uses closed straight outlines in measured millimetres; unsupported
outlines leave calibration unavailable. Neither profile registration nor a successful
fixed-step call certifies a complete external-motion garment lifecycle.

Project append readback distinguishes garment-only append into empty geometry
from opening a replacement project. Append keeps the active project path and
checks new garment presence with no avatar; other merge scopes are refused.
Translation and garment geometry still require the actual exported mesh checks.
Recording readback requires a newly added or changed layer range; an existing
avatar animation layer cannot certify a new cloth recording.

The external-motion runner uses the synchronous native frame-range operation
when that reviewed binding is installed. It observes recording mode off before
and after that operation; it does not manufacture an intermediate mode-on state.
The existing signed `host_cadence` measurement format can be supplied to the
local install function to reuse actual cache sampling measurements and avoid a
second cadence recording. Runtime fingerprint, Qt version and observed FPS must match.

Completed import, recording and cache-export phases are committed to the existing
broker job result before subsequent consumer work. Leader loss keeps those phase
results under an unknown overall outcome, without replay or promotion to success.
Native cache files remain available for read-only recovery. Fixed USD topology
is validated once per point-count change while every authored point sample is checked.

The fixed `qt_retopology` route uses MD's own action and captured numeric/Apply
controls without desktop mouse or keyboard input. The
`advanced/native_retopology` profile additionally checks native before/after
OBJ connectivity, quad faces, UV/material regions and boundaries for explicitly
selected patterns. The native export must uniquely map every pattern to its
observed name; ambiguous mappings are refused before Apply. Nonselected
patterns are checked for changes too. The Apply receipt alone does not
establish a verified mesh.

Retopology includes native Convert Replace after generation. This replaces the
selected patterns and removes their sewing; the original checkpoint and observed
old/new pattern mapping are returned. A document-wide conversion is permitted
only when the explicit selection covers the entire document. Native progress
windows are observed without clicking or closing them.

`md_status` lists installed domain profile IDs separately from runtime verification.
The `animation/record_current` profile accepts `start_frame`, `end_frame`, optional
`fps` and `timeout`. It records the current garment and exports a cloth animation
USD through the runtime-observed `bCreateClothCacheAnimation` option. Completion
requires the actual authored sample grid and changing mesh positions; this profile
does not claim that an external avatar motion or rest pose was matched.

Use `md_api_invoke(..., as_job=true)` for a long API call, then `md_job_get`
to read its result. Cancelling a queued job prevents submission; cancelling
a native call already running does not replay it or pretend it was interrupted.

For broker jobs, `md_broker_status(job_id)` retains the terminal state even when
the result is large. A `result_ref` supplies its SHA-256 and byte length; call
`md_broker_result(job_id, offset=0, sha256=...)` and follow `next_offset` until
`eof`. Concatenate base64-decoded `data` bytes and parse the UTF-8 JSON. Retrieving
results never resubmits the native job.

On Windows the broker starts through local WMI with the caller's user and
session identity, outside the MCP transport's process-lifetime group. Closing
the MCP connection therefore leaves submitted jobs running. Startup is hidden,
bounded, and fixed to the installed Python/module/state root. An unconfirmed
process creation blocks another launch; it never falls back to a second start.

`final.integrated` accepts optional `simulation`, `animation` and `retopology` stages as
`{profile_id, payload}`, followed by `exports` (profile IDs or
`{profile_id, payload}`). Set `result_mode` to `retain_result` to keep the
finished garment in MD; the default `restore_checkpoint` preserves existing
qualification behavior. Explicit `dimensions` map pattern IDs to
`{width_mm, height_mm}` within the existing bounded point-edit contract.

> **현재 작업 (2026-09-27, 구현 우선):** 사용자 지시 패키지 `MD-MCP-IMPLEMENTATION-FIRST-20260927-r3`가
> 활성 계약입니다. 기준 커밋 `34e8024`, 브랜치 `codex/md-mcp-full-completion-20260927`.
> 활성 규칙 교체는 `docs/AUTONOMOUS_EXECUTION_AUTHORITY.md` 상단에, 남은 실제 기능과 바로 다음 동작은
> `docs/full_completion_20260927/PROGRESS.md`에 있습니다. 외부 감독·최종 승인 HMAC·예산 승인 절차는
> 제품 완성의 선행조건이 아니며, 로컬 납품은 외부 controller 연결 없이도 기록됩니다(원격 게시는 별도 승인).
> 제품 준비 상태는 `READY`/`NOT_READY` 사실 보고이며, 관리 도구 결과는 그 근거가 아닙니다.
> `docs/full_completion_20260927/work-order/`는 사용자 제공 과거 패키지의 역사 사본입니다.
>
> **과거 F09 로컬 납품 기록:** [LATEST_DELIVERY](artifacts/md-mcp-final-20260926/LATEST_DELIVERY.md)를 참조하세요.
> 아래 납품 보고는 그 후보의 역사 기록이며 현재 후보의 검증 판정이 아닙니다.
> 이 생성 문서는 완료된 납품의 정확한 source/runtime, 실제 suite·stress·설치 결과,
> 최종 JSON/MD·ZIP·체크섬과 `INSTALL.md`의 설치·rollback 절차를 연결합니다.
> 서로 다른 소스의 실행 결과와 미실행 native 요구를 구분하며, skip을 통과로 세지 않습니다.
> 제품 준비 판정은 해당 보고서의 독립 결과 축과 열린 필수 요구를 따릅니다.
> 아래 날짜가 붙은 과거 기록은 현재 후보의 검증 판정이 아닙니다.

기존 증거만 정직하게 납품하는 명령은 `python scripts/final_closeout.py package
--output-root <새 폴더> --history-handoff <EXECUTION_HANDOFF.json>
--work-order-root <원본 작업지시 압축해제 폴더>`입니다. 결과가 NOT_READY이면
ZIP 생성·무결성 검사가 성공해도 exit 2를 반환합니다. MD/UI/native를 실행하지 않습니다.

새로 봉인하고 설치 검증한 후보는 `--candidate-root <후보 run>`으로 지정하고,
추가 공개 이력은 `--extra-public-history <해시가 고정된 파일 목록 JSON>`으로 전달합니다.
기존 delivery02 및 과거 native 실패는 변경하거나 새 후보의 성공으로 승격하지 않습니다.

> **현재 작업 (2026-09-26)**: `MD-MCP-FINAL-CLOSEOUT-20260926-r1`, 기준
> `d85605c678f0f4f40cb1ada6e545fafdc17ebec2`, 로컬 브랜치
> `codex/md-mcp-final-close-20260926`. 증거 수용·실행기·복원·납품을 교정하는 후보입니다.
> 제품 준비 판정은 [최신 납품 보고 연결](artifacts/md-mcp-final-20260926/LATEST_DELIVERY.md)을 따르며,
> 운영 전환은 이번 범위에서 수행하지 않습니다(`production=not_touched`).
> source/runtime identity와 검사 결과는 각 run의 `SOURCE_MANIFEST.json`,
> `RUNTIME_MANIFEST.json`, `FINAL_REPORT.json`을 기준으로 읽으세요.
> 아래 841/922개 검사 및 이전 native 결과는 이전 후보의 역사 기록입니다.

현재 후보 CLI는 `uv run python scripts/final_closeout.py --help`로 확인합니다.
순서는 `inventory`, `seal`, `qualify --execute-owned-native`, `package`이며 각 명령에
같은 `--output-root <새 run 폴더>`를 지정합니다. 후보 생성은 기존 잠긴 의존성을
사용하고 운영/default MCP는 바꾸지 않습니다. 등록된 동일 제목의 후보가 있으면
자동 교체하지 않으며 해당 live 계층은 보호 상태로 보고합니다.

ZPRJ 자체 재개방 관측과 원단 checkpoint 복원 관측은 별도입니다. 전체 원단
카탈로그 보존에는 ZPRJ와 검증된 sidecar가 필요합니다. 미실행 기능과 관측되지
않은 의복 품질을 제품 완성으로 주장하지 않습니다.

## 이전 후보 기록

### 2026-09-26 delivery03 당시 안내 — 역사 기록

> **F09 로컬 납품 (2026-09-26): product_ready=false.** dimension 편집은 guarded
> MovePatternPoint와 readback까지 구현됐으며 native 검증은 미수행입니다. 새 wheel은
> 최신 봉인 source에서 재빌드하며 정확한 SHA는 최종 source/runtime manifest를 따릅니다.
> 원래 전체 suite는 `136ffab`에서 1274 pass / 4 fail /
> 1 skip, 실패 4개 delta는 `0f257c3`, rollback 5개 delta는 `70c52d0`에서 통과했습니다.
> 최종 전체 suite 재실행은 없고 prior-source native bootstrap은 실패했습니다.
> simulation physical settling/full animation/retopology는 미종결입니다.
> [당시 로컬 납품 보고](artifacts/md-mcp-final-20260926/f09-local-delivery-20260926-03/FINAL_REPORT.md)
> 및 해당 폴더의 `delivery/Marvelous_Designer_MCP_Final_Candidate.zip`을 참조하세요.
> ZIP의 `INSTALL.md`는 별도 candidate 설치·rollback 절차이며 운영 전환은 미수행입니다.

### 2026-09-22~23 후보 — 역사 기록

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

1. a resident main-thread dispatcher for the official `*_api` modules; and
2. Microsoft UI Automation for controls that the Python API does not expose.

The dispatcher handles one signed request per event-loop turn and returns to
Marvelous Designer between calls. It does not expose arbitrary Python execution.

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

Tests run against a throwaway state root seeded with the recorded MD 2026.1.149 runtime
manifest (`tests/conftest.py`), never the live `%LOCALAPPDATA%\MarvD\MCP2`; set
`MARVD_TEST_LIVE_STATE=1` to use the real root on purpose.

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

Features with no scriptable binding (animation-range cache export, Joint
Animation import, native retopology) are reached through a *reviewed UI route*:
an installer-captured sequence of one menu path, exact-control form steps and
one dialog confirm (`src/marvd_mcp/reviewed_route.py`). The caller supplies
only the declared path arguments, which the broker validates before they are
written into their one Edit control. A route is registered only from a capture
file that records its host build and evidence
(`prepare_final_policy.py --route-captures`), and only for route kinds with a
host-side semantic observer: a routed cache export passes only when the file
it wrote is read back as a time-varying cache. Import and retopology routes
change only the document and stay unresolved until such an observer exists.
The motion host frame rate is admitted only when sealed from a positive-control
Alembic export (`--timebase-control`).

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
