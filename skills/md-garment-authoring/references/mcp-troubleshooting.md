# MarvD MCP troubleshooting (authoring runtime)

Symptom → what it means → what to do. The rule underneath all of them: **never repeat a
mutation whose outcome is unknown** — MD has no undo, and a repeated create/sew/import
duplicates work silently.

| Symptom | Meaning | Do |
|---|---|---|
| `status: input_required` + `confirmation_token` | destructive/external/out-of-root output needs consent | Repeat the identical call with the token (scripts: `confirm=True`). Inside `MARVD_MCP_TRUSTED_ROOTS` (md_draft sets it to `MD_WORK_DIR`) saves/exports need none. |
| `precondition_failed`, `reason_code: MD_MODAL_DIALOG_OPEN` | MD shows a modal dialog; **nothing was sent** (the call is refused up front instead of waiting out its timeout) | Tell the user the dialog title (in the error / `dialogs`) and ask them to close it; then simply retry, since no request is pending. Never click it yourself. |
| `unknown_outcome`, `transport_state: native_busy` | the request was delivered; MD has not answered (a dialog opened *during* the call, or a long native call) | `md_status` (names any dialog with its text and buttons) → tell the user; then `md_request_status(request_id)`. Never re-send. |
| `NATIVE_BUSY: MD's UI thread has not serviced the resident pump for N s` | MD is busy with something else (loading, its own simulation, a long call); nothing was sent | Wait and retry. Restart MD only if it stays frozen. |
| `md_status.native_state: busy`, `pending_count > 0`, no dialog | a long native call (big export, solver chunk) or a wedged pump | Wait with `md_request_status`; if nothing settles for minutes, ask the user to check MD. Restarting MD settles the requests as `target_exited`. |
| `precondition_failed ... MODAL_HAZARD` | the call is known to open a blocking dialog | Fix the call (two different lines for a seam; pass an `ImportExportOption` to OBJ/FBX export). |
| `Unknown capability: api.X.F; F exists in Y` | wrong module | Use the module named in the error. |
| `Unknown capability` with no hint | function not in the manifest for this runtime | `md_workflow_execute(workflow='runtime_manifest')` once (records runtime-only functions), or use a documented equivalent. |
| `md_api_batch` → `BATCH_CALL_FAILED ... calls before it were applied` | one call raised or failed its `expect` | Fix that call; re-run only the remainder (or reopen the stage checkpoint). Earlier calls are already in the scene. |
| `md_api_batch` result `status: interrupted`, `next_index: k` | a later ~3 s slice of a long batch was not confirmed (transport error / timeout) | Calls before `k` are applied. Check `md_request_status`, then send only `calls[k:]` (re-resolving any `$ref` to earlier ids). |
| `md_api_batch` refuses `$ref` in an Export/Save call | output paths must be literal so the path policy can check them | Read the value first (one call), then pass the path itself. |
| `MODAL_HAZARD: refusing to sew a line to itself` inside a batch | two `$ref`s resolved to the same pattern and line | Fix the seam table (wrong ids/edges). |
| Batch says `Unknown workflow: api_batch` (or drapes run one 10-step chunk per dispatch) | the MD session still runs a dispatcher from before batching / `simulate_for` | One MD restart (or run the MarvD plug-in once from MD's Plugins menu). Later updates hot-reload once the files have been stable for ~1 s. `md_draft` and `md_simulation_run` fall back meanwhile. |
| `simulation job ... never left the queue` | dispatcher not draining | `md_status`; dialogs? Otherwise restart MD. |
| `SIMULATION_BATCH_REQUIRED` | `Simulate(n>10)` via api | Use `md_simulation_run` (≤10-step native calls in ~1.5 s slices, observable, cancellable). |
| Many seconds before an open/new/delete or a destructive api call | automatic safety checkpoint (full .zprj save) | It runs only before destructive/scene-replacing calls (`checkpoint=None` default). Pass `checkpoint=False` when you keep your own stage checkpoints (`md_draft` does); `md_simulation_run(checkpoint=True)` opts in for a drape. |
| Disk filling with `checkpoints/auto-*.zprj` / thousands of `responses`, `transport_requests` files | old server without retention | At start the server trims automatic checkpoints to the newest 20 (`MARVD_MCP_AUTO_CHECKPOINT_KEEP`, `0` keeps all), prunes transport records older than 3 days (`MARVD_MCP_RETENTION_DAYS`), moves dead-process queue files to `failed/stale/` and removes dead pumps. |
| `md_status` stays `busy` with `pending_count` > 0 from long-dead MD sessions | stale queue files | Restart the MCP server once (retention moves them to `failed/stale/`). |
| `button_pairs` → `INVALID_BUTTONHOLE_SIZE` | only one of buttonholeWidth/Height given | Give both (> 0) or neither |
| `FastenButtons` returns 0, pairs `TOO_FAR` | heads and holes more than max_distance apart (an open front fell apart while draping) | Fasten right after placing, before draping; or raise max_distance |
| Partial seam returns -5 / -6 | ratio outside 0..1 / start >= end | Fractions from each line's start; reverse the pairing with `reverse`, never with start > end |
| `ExportStdViewImage` "Failed to Save Image" | third argument 0 | Use `view_images` (passes 100, width, height in that order) |
| `place_graphic` face → `GRAPHIC_FACE_MAPPING_BUILD_MISMATCH_USE_FACE_RAW` | face_mapping names another MD build | `face_mapping="MD2026.1.219"` on 219 (verified), or `face_raw` |
| `DISPATCH_QUEUE_TIMEOUT` | another call from the same server held MD for this call's whole timeout; nothing was sent | Wait for the long call (batch, drape slice) and retry; give long calls their own timeout |
| `WARNING fabrics [...] were not made by build_fabrics in this session` after `sew_json`/`set_folds` | the pattern-JSON import reset those fabrics to name/colour only | Re-add or `replace_fabric` them with their physics and look |
| `sew_json needs a scene holding only these panels` | other garments are in the scene; the import would reset their drape | Use `sew_all`, or build the garment in its own stage first |
| `AddFabric` returns 0 | bad path (MD does not raise) | Check the file exists first (`build_fabrics` does). |
| `MODAL_HAZARD: ExportFabric ...` | `ExportFabric/ExportFabricW` opened a blocking "cannot export" dialog on library fabrics, so they are refused | Edit physics with `md_fabric_physics` on the `.zfab` (`build_fabrics` writes them). |
| An argument must be an `ApiTypes` enum member | e.g. `CloApiAnchorPoint` for `PlaceTopstitchOnInternalLine`, material-type fields | Pass `{"$enum": "CloApiAnchorPoint", "name": "<member>"}` (or `"value": n`; nested `"Outer.Inner"`). A wrong name lists the valid members. Needs the current dispatcher (one MD restart). |
| UI tool `could not be brought to the foreground` | another app holds focus (Windows foreground lock) | UI-automation tools need MD in front; prefer API/workflow routes. Never send synthetic ALT. |
| Arrangement position seems ignored | position applies only after a shape-style toggle; or X sign convention | `md_draft.arrange` toggles; use `body_x`/`mirror_arrange`; check with `md.bounds()`. |
| Pieces stacked at one spot after `ImportPatternJSON` | JSON import resets 3D placement | Re-apply arrangement (`apply_props`) — `set_folds` does it — and only before draping. |

## Restarting MD safely
1. Save the scene (`md.save(...)`) — a restart loses unsaved work.
2. Close MD; pending requests settle as `target_exited` (never replayed).
3. Start MD; the first MCP call bootstraps the dispatcher (MD's window must be activatable;
   the bootstrap activates it once — UIA does not answer before that).
4. Reopen the checkpoint with `md.open(...)`.
