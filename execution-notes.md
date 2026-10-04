# Execution notes

## Objective

Build and verify the non-blocking Marvelous Designer MCP v2 in this repository
without modifying the legacy repository's two user-edited files.

## Baseline (2026-08-21)

- Marvelous Designer Personal: `2026.0.315 (r56650)`.
- Legacy repository HEAD: `ebfffe080f11c18f3a8c4577d9a253faeecec1fa`.
- Legacy dirty files: `scripts/install_md_plugin.py`,
  `scripts/md_start_listener.py`.
- Existing plug-in settings SHA-256 begins with `0865DFA687B01CD36FF399AE28ABC3A9`.
- The original `marvelous-designer` MCP was preserved until shadow verification
  completed, then replaced by the verified v2 command during cutover.

## Current state

- [x] Plan and safety boundaries fixed.
- [x] New Git repository initialized.
- [x] Core package implemented; current unit/integration suite passes.
- [x] One-shot dispatcher registered and live-probed without restarting MD.
- [x] Shadow MCP registered and protocol-probed.
- [x] Coverage report generated from official, runtime API, and live UI manifests.
- [x] Legacy preservation rechecked: same HEAD and same two modified files.
- [x] Default MCP name cut over to v2; shadow entry and legacy plug-in
  registration removed without changing the legacy source repository.

## Current evidence

- Official documentation snapshot: 509 functions, 587 definitions, 11 option
  types.
- Installed runtime: 596 public API callables after filtering C++ destructor
  artifacts; the current post-restart UI pass contains 319 controls and 208
  actionable capabilities.
- MCP smoke: 30 tools, 3 concrete resources, 3 resource templates, live
  stdio-to-MD ping successful.
- Core live receipt:
  `C:\Users\lufth\AppData\Local\MarvD\MCP\v2\evidence\live-core-smoke-20260821T011752Z.json`
  (`05ab3bb53f4f4f4690c28cf0500e181057166464fe33e7b69f7fbad87eb5c92b`).
- Support classification: `implemented=684`, `conditional=161`,
  `unavailable_dependency=1` (Fabric Scanner hardware not detected).
- Verification: 447 live API/workflow capabilities, 229 current UI selectors
  (control presence, not action behavior), 153 explicit conditional
  preconditions, 0 unverified required capabilities. The single
  `unavailable_dependency` (fabric scanner) is a recorded audit observation,
  not a live device probe.
- Marshalling contract: all 509 documented functions / 587 definitions and all
  596 runtime functions / 776 signatures are classified as 588 generic routes
  (the shared JSON/`ApiTypes` decoder, not per-function adapters), 3 dedicated
  adapters, or 5 in-process conditional paths. This is a classification count,
  not per-function behavioral verification.
- Strict coverage and operational doctor are green.
- Final regression: Ruff and format checks passed, 27 tests passed, wheel and
  sdist built, stdio live ping succeeded, and the current MD scene reconciled
  to 0 patterns / 0 fabrics. Final audit receipt:
  `C:\Users\lufth\AppData\Local\MarvD\MCP\v2\evidence\final-audit-20260821T0436Z.json`
  (`e386ce8c58ab2d5b4c10b823ed7e387296f81c096ac347d6c61101a5e117da2c`).
- Cutover backup:
  `C:\Users\lufth\AppData\Local\MarvD\MCP\v2\backups\20260821T040727Z-cutover`.
  Its manifest records pre/post configuration hashes for guarded rollback.
- Key live receipts additionally cover official avatar/garment/fabric fixture
  import, simulation, 3D/2D image evidence, AVT/ABC/FBX/OBJ/USD/ZPAC/ZPRJ
  exports, save/reopen, import roundtrips, fabric mutation, pattern mutation,
  setter same-value roundtrips, and utility configuration.

## Material fixes found by live testing

- Replaced deprecated `GetPatternSize()` fingerprint usage with
  `GetPatternCount()` after observing the real deprecation modal.
- Removed duplicate confirmation-token validation found during destructive
  pattern deletion; destructive calls now checkpoint before dispatch.
- Filtered non-callable C++ destructor artifacts such as
  `~ExportAPIInterface` from runtime discovery.
- Added path-policy escalation for overwrite and writes outside guarded roots.
- Fixed false risk matches where `Thumbnail` contained `ai` and `Preset`
  contained `reset` by switching to CamelCase token classification.
- Added `GetPatternSize -> GetPatternCount` compatibility routing to avoid the
  deprecated modal.
- Added start-up self-healing through Plug-in Manager refresh and fail-closed
  blocking-dialog detection.
- Recorded `RemovePin` as conditional on an existing pin selection after an
  empty-state call caused the MD process to exit; `RemoveAllPins` remains the
  verified safe empty-state operation.
- Corrected the GoZ route from the top-level menu to
  `actionExportGoZToZBrush`, then added guarded confirmation of the reviewed
  `Export to ZBrush` options dialog. A 22-pattern fixture launched ZBrush
  2026.2 through the real bridge. ZBrush then reported a license acquisition
  error, so round-trip completion is correctly `input_required` until the user
  selects an active license in Maxon App. Handoff receipt:
  `C:\Users\lufth\AppData\Local\MarvD\MCP\v2\evidence\goz-export-be893d95-ecc0-43ef-b19a-1a0181f375ef.json`;
  blocker receipt:
  `C:\Users\lufth\AppData\Local\MarvD\MCP\v2\evidence\goz-license-input-required-ed7e5a71-f7c0-41ee-8b02-5bc375d94aca.json`.
  After license activation, resume with
  `uv run python scripts/verify_goz_roundtrip.py <fixture.zprj> --dependency-ready`.

## Post-review fixes (2026-10-04)

Code-level fixes, covered by unit tests only; the live receipts above predate
them:

- UI hotkeys, pointer gestures, and selector overrides now require a token;
  `ui.snapshot`/`ui.catalog` accept only `snapshot`.
- REST callback confirmation no longer hashes the per-call callback id, which
  had made the confirmed second call impossible.
- The dispatcher skips expired or unreadable requests instead of claiming the
  oldest file, which had left every call after a dropped trigger one behind.
- `new_project`/`open_project` require a token and take an automatic
  checkpoint; rollback keeps working through its own token.
- Runtime UI risk also uses the automation id, so localized destructive
  controls are no longer classified as merely mutating.

Pending on the Windows PC: `uv run pytest` and `uv run python
scripts/live_smoke.py`, because the dispatcher changed.

## Evidence policy

Only current commands, MCP handshakes, real UI observations, and output
artifacts count as completion evidence. Missing hardware or external services
remain conditional and are not replaced by fixtures.
