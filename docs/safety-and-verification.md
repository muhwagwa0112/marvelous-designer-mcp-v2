# Safety and verification contract

## Guard mode

- Read-only actions dispatch directly.
- Destructive and open-world actions first return `input_required` with a
  short-lived token bound to the capability and exact argument hash.
- The token is stored as used after one successful validation and cannot be
  replayed.
- Mutating and destructive API calls create a `.zprj` checkpoint unless an
  explicit transaction is active.
- `new_project` and `open_project` replace the open scene, so they are
  destructive workflows: they need a token and take the same automatic
  checkpoint first. Transaction rollback is confirmed by its own token and
  reloads the checkpoint without a second prompt.
- UI hotkeys, pointer gestures, and caller-supplied selectors can reach any
  control in the window, so they always need a token regardless of the
  capability they are filed under. `ui.snapshot` and `ui.catalog` accept only
  `action=snapshot`.
- Runtime UI controls are classified from both their localized title and their
  automation id, so Korean-titled delete/reset controls stay destructive.
- REST callback confirmation is bound to the caller's arguments; the per-call
  callback id is added after confirmation.
- Authentication, password entry, cloud publication, and external submission
  are never inferred from a generic UI call.

The state directory is protected for the current Windows user. Request and
response files carry HMAC-SHA256 signatures; signatures are verified and then
removed before the result reaches the MCP client.

## Coverage states

- `present`: documented and present in the current runtime.
- `version_changed`: new in the runtime or has a changed pybind signature.
- `adapted`: implemented by a reviewed workflow or UI adapter.
- `conditional`: the route exists but depends on an account, service, external
  application, selection, workspace, or hardware.
- `unavailable_dependency`: a required dependency is absent.

Each capability also carries an independent support classification with exactly
`implemented`, `conditional`, or `unavailable_dependency`. Discovery/version
state therefore does not obscure whether the MCP has an execution route.

Discovery is not behavioral verification. The strict gate requires a current
live result for API/workflow behavior, a current selector match for UI actions,
or an explicit observed/configuration precondition for conditional behavior.
Unavailable hardware is accepted only when its named dependency record reports
it absent. The `fabric_scanner` record is a static installation-audit
observation, not a live device probe. A UI selector match proves that a control
exists in the current UI, not that its action behaves as intended. The doctor
distinguishes operational and strict readiness.

## Evidence

`scripts/mcp_smoke.py` proves the real stdio initialize/tools/list/status path.
`scripts/live_smoke.py` proves a real one-shot dispatch, runtime discovery,
checkpoint, create/count/delete/count transaction, confirmation token, live UI
catalog, and GUI responsiveness. Receipts and hashes are written under
`%LOCALAPPDATA%\MarvD\MCP\v2\evidence`.

Additional fixture scripts verify format export/import, save/reopen visual
identity, getter and setter contracts, patterns, fabrics, graphics, trims, and
utility configuration. Verifiers stop on unknown outcomes rather than retrying
mutations.

GoZ uses the concrete `actionExportGoZToZBrush` QAction and confirms the
reviewed export-options dialog only after the one-time external-operation token
has been consumed. The verifier proves the process handoff separately from the
return trip. A missing or inactive Maxon license is persisted as
`input_required`; the server never signs in, selects a subscription, or treats
the installed executable alone as operational proof.

## Cutover and rollback

`marvd-mcp-install --cutover` replaces the default Codex MCP command only after
shadow validation has completed, removes the legacy plug-in registration, and
leaves the legacy repository untouched. It captures full copies and hashes of
both configuration files. Cutover rollback restores those copies only while the
current files still match the recorded post-cutover hashes; otherwise it fails
closed to preserve later user edits.
