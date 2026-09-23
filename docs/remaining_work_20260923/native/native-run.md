# Native host run 5 (RW-044, RW-049..RW-052) - 2026-09-24

Machine-readable handoff: `native-run.json` in this directory (the schema the lead reads; a case is
`passed: true` only when its own receipt carries the measurement). `stages/` holds one receipt per
step, and the three earlier attempts of this session are archived beside it: `attempt1-20260924T0025/`
(before the kernel fix was installed), `attempt2-20260924T0040/` and `attempt3-20260924T0055/` (the
fixture registrations a rebuilt fixture had to supersede).

Worktree `D:/MarvD-work-order-20260921`, branch `codex/md-mcp-closed-decisions-20260922`. Run
identifier: **native-20260923T1714Z** (the RW-052 closure pass; the run before it was
native-20260923T1645Z). Candidate interpreter of the installed deployment:
`D:/MarvD-v3-native/MarvD-v3-native-m07v-62cdb59985/Scripts/python.exe` (snapshot
`artifacts/native-m07v-build-62cdb59985`, built by `scripts/build_candidate.py` from this checkout).

The RW-052 closure pass rebuilt the broker/driver code as snapshot
`artifacts/native-m07w-build-12def568aa` (environment
`D:/MarvD-v3-native/MarvD-v3-native-m07w-12def568aa/Scripts/python.exe`, wheel sha256 45f6e09c...)
and ran the launch, bootstrap, preparation and late stages inside it. The deployment (the kernel
inside MD) was deliberately **not** reinstalled: the RW-052 fix is broker-side, so the installed
bundle, state root and authority root the five cases name are the ones the earlier pass measured
against, and the four cases that already passed keep their receipts.

## Per-case verdicts

| case | verdict | measured evidence |
|---|---|---|
| RW-044 | **passed** | owned pid 23324 (this pass), creation 2026-09-23T17:04:55Z, exe sha256 97854b7c..., redirect_suspected false, user_instances_touched 0 (`stages/launch.json`, `candidate/launch-23324-1f08c1fb.json`) |
| RW-049 | **passed** | one plan job completed with steps step-1 (rename) and step-2 (assign CDWO fabric 2), artifact `edit-result.zprj` sha256 e03aa33b..., source `cdwo-owned.zprj` unchanged (f080db4e...), and a native reopen of that copy with all five readback checks true (`stages/rw-049-journey.json`, `stages/rw-049-readback.json`) |
| RW-050 | **passed** | rollback of the plan own checkpoint: plan_status rolled_back, restore_phase verified, restore grant 7f6b863a-..., fabric catalog index map 0->0,1->1,2->2, snapshot comparison matches with 0 mismatches, all three declared fabrics present after the restore, source hash unchanged (`stages/rw-050-restore.json`) |
| RW-051 | **passed** | submitting process pid 33556 exited with 0 **before** the first native command and is gone afterwards; the job settled completed with 39 entered+receipted v4 commands; two independent store lookups returned the identical result; the command and receipt set did not grow after the lookups (`stages/rw-051-disconnect.json`) |
| RW-052 | **passed** (this pass) | publisher stopped after MD committed native entry (pid 39236, exit 1); MD own signed receipt for request 057d6339-... on disk before the restart (sha256 96f4ccce..., 195220 bytes); the publisher never projected it; after the restart the plan classified late_receipt / FINAL_RECEIPT_PRESENT, reconciled 116 stored receipts and settled **adopted** with `native_calls: 0` and zero native replay (commands 1 -> 1); the adopted outcome is in the job record as the restarted broker own observation of request 057d6339-... (receipt 96f4ccce..., api_outcome success, effect_state none, postcondition_state not_applicable, native_entry_state returned, command_state receipted, reason LATE_RECEIPT_SETTLED) and is reported by that broker own `status` (`settled_receipts`), while the job row own verdict stayed `unknown` (LEADER_LOST) - nothing from another broker instance was overwritten (`stages/rw-052-late-receipt.json`) |

RW-049 evidence detail: the readback receipt records what the host did. `catalog_after_reopen` =
[CDWO fabric 2] (only the fabric the patterns reference survives the import) and
`supplemented_fabrics.added` = [CDWO fabric 1, CDWO fabric 3] (the job re-materialised the declared
entries from the assets the declaration recorded before it took the readback; the artifact bytes were
never rewritten, source_unchanged true in the same receipt). The requested attributes verified on the
reopened copy are front-bodice-renamed -> CDWO fabric 2 and back-bodice -> CDWO fabric 2, with CDWO
fabric 3 present and unassigned; the declared 100x150 mm size is verified as the measured native area
(15000.00390625 mm2 per pattern).

RW-052 evidence detail: the case was measured on the instance this pass launched (MD pid 23324, instance
key `13be98ca...`), after the owned fixture had been put back into its declared state in the live
document by the preparation step (`stages/reopen-fixture.json`: reopened `cdwo-owned.zprj`, catalog
[front-bodice -> CDWO fabric 1, back-bodice -> CDWO fabric 2, CDWO fabric 3 present and unassigned],
all five checks true). One `domain.plan` job (rename back-bodice, save a copy) was submitted; a separate
one-shot publisher process claimed it and was killed as soon as MD committed native entry on its first
command, so MD - never interrupted - finished that call and wrote its own signed receipt, and the
projection the publisher would have written never happened. The restart then settled that receipt from
storage: 116 requests of the instance were reconciled by observation only (no native call, no wake, no
publication) and the settlement was adopted with `native_calls: 0`. The settled request is the plan own
first native call, and its receipt says so: `effect_state: none`, `postcondition_state: not_applicable`,
`native_entry_state: returned` - a read-shaped native outcome, the observation the plan performs before
it edits. The plan own later steps were never published, so the job is not claimed complete anywhere:
the job row keeps the verdict the restarted broker wrote when it marked the interrupted job, and the
settled outcome lives in that job record as the restart own observation - the case rule that a row
another broker instance issued is never overwritten.

Two attempts were needed and both are recorded. The first stopped in `_queue_paths` with
INSTANCE_IDENTITY_MISMATCH **before** the case was submitted - the readback job had just released its
writer row, so the table answered with the row of an MD process from the earlier pass. That first
attempt did leave a job of its own running (the failure path does not kill the publisher it had already
started); it completed normally, its output copy was archived and the fixture document was restored by
the preparation step before the measured run. See the leftovers below.

## Defects fixed in this pass (each measured on this host first)

| # | Defect (measured) | Fix |
|---|---|---|
| 1 | The fixture never matched its own declaration: the import delivers only fabrics the patterns reference and drops an unreferenced catalog entry (4 -> 2 this run), so declared_fabric_catalog_complete, declared_fabrics_present, two_distinct_fabrics_assigned and unused_fabric_unassigned all failed | `src/marvd_mcp/workflows/fixture.py`: the job records `catalog_after_reopen`, re-adds exactly the declared entries the import dropped from their recorded assets (`_materialise_declared_fabrics`) and only then takes the readback; assignment checks anchor on the declared fabric name and the observed index; a `declared_pattern_area` check measures the 100x150 mm declaration on the reopened document |
| 2 | The broker registered a produced fixture only when the whole job reported ok, so the edit job was refused with FIXTURE_NOT_OWNED | `src/marvd_mcp/broker/worker.py`: `verified_creation_evidence()` decides registration from the verified creation (artifact inside the granted roots, hashed by the broker itself, reopen of those bytes confirmed) and records the document session/generation plus the job own checks; `run_once` calls it for every fixture job |
| 3 | An expired bootstrap intent left by a click that never landed made `read_bootstrap_trigger` raise before dispatch, wedging every later ticket-free call of that instance | `plugin/marvd_mcp_v3.py`: `_pending_bootstrap_ticket()` archives the expired intent with its bytes and continues ticket-free; a live intent and every other refusal are unchanged. The fix lives in the bundle, so the install stage rebuilt the candidate |
| 4 | A fresh install with bindings built from the previous kernel own live manifest let reads through and refused the first mutation with CONTRACT_RUNTIME_FINGERPRINT_MISMATCH | `scripts/run_native_host_cases.py`: the install receipt records the manifest and fingerprint the bindings were built for, and the bindings stage compares the live MD against exactly that fingerprint (BINDINGS_FINGERPRINT_MISMATCH) |
| 5 | The plan checkpoint save (ExportZPrjW) moved the live document to the checkpoint file; the next observation issued a NEW document identity for that path, so every reference sealed before the save stopped resolving and the first step failed with TARGET_AMBIGUOUS_OR_UNRESOLVED (and no rollback grant could ever match) | `src/marvd_mcp/broker/documents.py`: `_aliased_session()` and `DocumentSessionRegistry.identify` resolve a path this instance already recorded as an alias of one of its own documents to that document (save-as semantics, CD-055); `src/marvd_mcp/native_runtime.py`: the checkpoint save records its path as a save_as alias of the live document |
| 6 | Storing the requested (back-slash) path as the expected active path made the next guarded call in the same session refuse with DOCUMENT_TARGET_STALE | `src/marvd_mcp/native_runtime.py`: `_accept_native_project_path` returns the path MD reported and that spelling is what a save_as transition records (checkpoint and save_copy) |
| 7 | A rollback session verified the broker restore grant against the placeholder document id of an unobserved session and refused with RESTORE_GRANT_DOCUMENT_MISMATCH | `src/marvd_mcp/native_runtime.py` (`authorize_restore`): the session observes the live document once, then verifies the grant |
| 8 | A correct restore reported RESTORE_TARGET_MISMATCH because the comparison also compared the bookkeeping a restore necessarily moves (artifact and paths, generation, topology epoch, seal summary) | `src/marvd_mcp/scene/restoration.py`: `_root()` omits that bookkeeping explicitly; document id, instance and runtime fingerprint are still required and compared, and every scene field is compared as before |
| 9 | The plan rollback request field was never admitted by the candidate request allow-list, so every rollback was refused before native with REQUEST_FIELD_UNEXPECTED:rollback_plan_id | `src/marvd_mcp/workorder/policy.py`: rollback_plan_id is allowed (grant, restore postconditions and every policy check unchanged) |
| 10 | A verified rollback settled unknown because the mutation evidence contract demanded a flat postcondition axis | `src/marvd_mcp/broker/worker.py`: `mutation_evidence_gaps` treats plan_status=rolled_back with restore_phase=verified as its own completion carrier |
| 11 | A classified failure kept only the exception class name, so a job that said error=ValueError could not be investigated at all | `src/marvd_mcp/broker/worker.py`: the job row keeps the raiser own message (bounded to 300 chars) next to the classification |
| 12 | Driver defects found while running the cases: the edit stage submitted the rollback twice (the old submission survived the refactor); the save refused an existing copy (nothing archived it); the late stage watched any marker or receipt file instead of this job own command; the recovery runtime had no MARVD_BROKER_ROOT and no broker identity for the reconciler; the disconnect timeline compared an ISO string with an epoch; `_queue_paths` had no fallback to the kernel bootstrap receipt and missed a required clock argument | `scripts/run_native_host_cases.py`, one commit each |
| 13 | **RW-052 (this pass).** A v4-only command that already held its final signed receipt was still counted as unsettled work, because the inventory keyed settlement off the v3 journal row a v4-only command does not have: 629 of them in the failed attempt's instance, so the adoption could never pass `UNSETTLED_AFTER_RECONCILE` | `src/marvd_mcp/broker/recovery.py`: `_v4_rows`/`classify_request_evidence` carry `v4_settled` (commands_v4 state receipted + the receipts_v4 row of that exact command hash + no conflicting terminal); `unsettled` is work whose outcome neither wire establishes, and `late_receipts` is the adoption list; issued, entering, unknown, revoked-without-receipt and conflicting terminals stay unsettled, no row is deleted and the journal is never re-opened |
| 14 | **RW-052 (this pass).** Nothing projected the adopted receipt onto the job record, so a restarted broker could not report the outcome the publisher would have | `src/marvd_mcp/broker/store.py` + `recovery.py`: the adoption calls `record_receipt_outcome`, which records the projection (request id, receipt hash, transport/entry/effect/postcondition axes, reason code) as one `receipt_settled` event, deduped per receipt hash, and reports it through `JobStore.status` as `settled_receipts`; a row another broker instance issued is recorded as this broker own observation and never overwritten, while a row this instance's own command belongs to also keeps the projection in its result |
| 15 | The late stage resolved the instance identity from the first writer row (falling back to the bootstrap receipt only when no row existed), so a released row let a long-dead process answer: INSTANCE_IDENTITY_MISMATCH on the queue of the healthy instance this run had launched | `scripts/run_native_host_cases.py`: the kernel bootstrap receipt of the exact pid this run launched is preferred, the writer row is the fallback (still matched by pid), and neither existing is a named failure that carries the expected receipt path |
| 16 | The record stage stated conclusions this pass could not support: it required a whole-job `completed` verdict for RW-052 (which an interrupted plan never reaches), read the settled projection from the wrong nesting level, and attributed the earlier pass's native-work figure to this one | `scripts/run_native_host_cases.py`: the RW-052 case and its prose now require the measured settlement, the projection read-back and the preserved row verdict; the build/limits entries name which receipts this pass measured and which the earlier pass of the same candidate produced |

## Exact commands of this run

The RW-052 closure pass, in this order (cwd `D:/MarvD-work-order-20260921`, `<m07w>` =
`D:/MarvD-v3-native/MarvD-v3-native-m07w-12def568aa/Scripts/python.exe`):

    <repo .venv python> -I scripts\build_candidate.py native-m07w --environment-root D:\MarvD-v3-native
    <m07w> scripts\run_native_host_cases.py preflight
    <m07w> scripts\run_native_host_cases.py launch
    <m07w> scripts\run_native_host_cases.py bootstrap
    <m07w> scripts\run_native_host_cases.py readback --reopen-expect fixture --reopen-path <staging>\cdwo-owned.zprj   # preparation (reopen-fixture.json)
    <m07w> scripts\run_native_host_cases.py late          # RW-052, measured
    <m07w> scripts\run_native_host_cases.py teardown --close-md
    <m07w> scripts\run_native_host_cases.py record

The build step is `build_candidate.py` directly rather than the driver build stage: the install was
deliberately left as it was (the fix is broker-side), so `stages/build.json` still names the snapshot
the installed bundle came from. The first `late` run of this pass stopped in `_queue_paths` with
INSTANCE_IDENTITY_MISMATCH before the case was submitted; the fix is commit e3fbeb8 and the measured
run is the one whose receipt is cited above. `release-orphan` was **not** needed in this pass: the
killed publisher's writer row belongs to a process that is gone and the queue identity now comes from
the kernel bootstrap receipt.

Commits of the RW-052 closure pass (all local, on `codex/md-mcp-closed-decisions-20260922`):

* `3b176a4` fix(broker): a v4 command with its own final receipt is settled work - `recovery.py`
  (classification, the late-receipt adoption and the projection call) and `store.py`
  (`record_receipt_outcome`, `settled_receipts` in `status`).
* `b0cab5e` fix(native-driver): read the settled receipt back from the job record - the late stage's
  projection/status read-back and the record stage's RW-052 case and limits.
* `e3fbeb8` fix(native-driver): resolve the instance from the bootstrap receipt of the launched pid.
* `a3ccc68` fix(native-driver): read the settled projection at the level the broker records it.

The run before this one (native-20260923T1645Z), whose receipts the four already-passing cases still
use:

    <repo .venv python> -I scripts\run_native_host_cases.py preflight
    <repo .venv python> -I scripts\run_native_host_cases.py build --candidate-label native-m07n
    <candidate python> -I scripts\run_native_host_cases.py install --previous <previous deployment.json>
    <candidate python> -I scripts\run_native_host_cases.py launch | windows | bootstrap | read | bindings
    <candidate python> -I scripts\run_native_host_cases.py prepare
    <candidate python> -I scripts\run_native_host_cases.py fixture        # 84 v4 commands
    <candidate python> -I scripts\run_native_host_cases.py edit           # RW-049 + RW-050, 50 v4 commands
    <candidate python> -I scripts\run_native_host_cases.py readback       # RW-049 reopen readback
    <candidate python> -I scripts\run_native_host_cases.py disconnect     # RW-051, 39 v4 commands
    <candidate python> -I scripts\run_native_host_cases.py late           # RW-052 (refused, see above)
    <candidate python> -I scripts\run_native_host_cases.py teardown --close-md
    <candidate python> -I scripts\run_native_host_cases.py record

`release-orphan` was run twice: the killed one-shot publishers of the RW-052 attempts left writer rows
that the coordinator refuses to reclaim on its own (INSTANCE_BUSY); that stage releases one under an
explicit recovery acknowledgement recorded in `stages/orphan-writer-release.json`. The fixture ref
`cdwo-owned` was registered once per build, so a rebuilt fixture had to supersede the previous
registration by moving its manifest directory and policy entry aside (recoverably, into the attempt
archives); the registry itself was never weakened - `record_owned_fixture` still refuses to re-record
an existing ref.

## What this run installed, and the exact rollback

* Bundle id `a85cb7d30a71b9bbab0a3973610131914fc94b52cbd8ad92a9676fd13def7df3`, bundle root
  `C:/Users/lufth/AppData/Local/MarvD/MCP/v3-workorder-native/bundles/v3-2f6ac4aae686c773beb5c935852ccbda8199bb2d27a9cdcd243d3f0f344d059d`.
* Deployment `.../deployments/96c6dbcb-5723-4125-94b2-66cfe8a5d6b8/deployment.json`, state root
  `.../states/96c6dbcb-5723-4125-94b2-66cfe8a5d6b8/v3`, registered add-only under its own declared
  title `MarvD MCP Candidate CDWO`. The registry held the user own entry plus this one before and after
  (registration.pre_sha256 7663fcbb..., post_sha256 01e94723...; backup
  `.../deployments/96c6dbcb-5723-4125-94b2-66cfe8a5d6b8/backup/pluginSettings.json`).
* The previously registered shadow (4b167de7-...) was retired by targeted entry removal with a byte
  backup (`.../deployments/4b167de7-2155-44e9-bc11-8a32e40bf635/backup/pluginSettings.removed-e0107e170b77403695679866483df4eb.json`);
  the user own entry was never modified.
* MD of this run (pid 37992) was closed gracefully: WM_CLOSE, no prompt answered,
  user_instances_touched 0 (`stages/teardown.json`). No MD process is running now.

The RW-052 closure pass installed nothing new. What it left behind, and how to undo it:

* the MD process it launched (pid 23324, receipt `candidate/launch-23324-1f08c1fb.json`) was closed the
  same way - WM_CLOSE to its own window, no prompt answered, `user_instances_touched 0`
  (`stages/teardown.json`); no MD process and no broker process is running now.
* the broker/driver build is a snapshot plus a locked environment, both outside the deployment:
  `artifacts/native-m07w-build-12def568aa` and
  `D:/MarvD-v3-native/MarvD-v3-native-m07w-12def568aa`. Neither is registered with MD and neither is
  read by the installed deployment; delete them if the pass is not to be re-runnable.
* `artifacts/next-candidate-path.txt` names that snapshot (written by `build_candidate.py`). Restore it
  to `artifacts/native-m07v-build-62cdb59985` if the pointer should name the installed bundle again.
* state rows this pass added to the **installed** state root, all append-only: instance
  `13be98ca...` (pid 23324) with its 116 v4 commands and 116 receipt rows (five jobs: two preparation
  reopens, the abandoned first attempt, the second preparation reopen and the measured late job), its
  writer row, its retired-identity
  record, the `orphan_adopted` Resolution 4411257e-... and the ownership row for that instance. Nothing
  was deleted and no earlier instance's rows were touched.
* one job of the abandoned first attempt (a normal `domain.plan` job that completed) and the archived
  output copy `late-copy.zprj.previous-20260923T171140Z` (sha256
  `08df451c75d966aaaba1ac3c5f11a6866c96e65731a8d3629ac7b1144e8219dc`) inside the owned fixture staging
  root; the measured run wrote no artifact of its own.

To undo the shadow: (1) make sure no candidate MD is running, (2) restore the plugin registry from
`.../deployments/96c6dbcb-5723-4125-94b2-66cfe8a5d6b8/backup/pluginSettings.json` (the bytes before
this run entry was added), (3) delete the bundle, deployment and state directories named above.

## Limits of this record

* Every number in `native-run.json` comes from a receipt or a database row produced by this run; the
  case verdicts are the ones in the table above.
* All five cases are measured: RW-044 and RW-052 by the RW-052 closure pass (run
  native-20260923T1714Z), RW-049, RW-050 and RW-051 by the run before it (native-20260923T1645Z), whose
  receipts are kept and whose installed bundle - the deployment, state root and authority root named
  above - is the one this pass drove. A case is claimed only from its own receipt; the four earlier
  ones were not re-measured in this pass.
* RW-052 settles the receipt of the plan own **first** native call, whose outcome is read-shaped
  (`effect_state: none`, `postcondition_state: not_applicable`): the publisher was stopped at the first
  entry, so the plan own later steps (the rename and the save) were never published. The case measures
  the settlement, the projection and the zero native replay - not that a mutation landed. The
  command/receipt/v4 rows of the settled request were never rewritten (state receipted, permit
  entered), and the job row own verdict (`unknown`, LEADER_LOST) was not overwritten by the
  observation.
* The recovery that ran the adoption was the driver's own process under the restarted broker's
  identity (as in the run before), and it classified, reconciled and projected from storage only: the
  116 reconciliations are `DispatcherClientV4.observe` readings - no native call, no wake, no
  publication.
* The recovery classifies a v4 command as settled work only on its own final receipt. Shapes that stay
  unsettled and were exercised offline against the real modules before the host run: an unconsumed
  permit (still refuses the adoption with UNSETTLED_AFTER_RECONCILE and projects nothing), a
  revocation without a receipt, a conflicting terminal, and a journal row that is unsettled - all four
  stay unsettled; a journal row already terminal is history and is never re-adopted.
* The reviewed wake click missed once in about 48 commands during the first RW-051 attempt (the command
  stayed issued and the job settled REQUEST_UNCERTAIN); the retry completed with 39/39 commands
  receipted. The delivery code is unchanged from the previous pass.
* `native_calls` in `native-run.json` sums the v4 command counts of the stage receipts that recorded
  them (fixture, journey, readback, disconnect): 203.
* Installed state left behind: the deployment, bundle, state root, authority root and the fixture
  staging artifacts described above. Nothing was published to a remote.
