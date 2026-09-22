# MD-MCP-WO-20260921-r1 implementation status

Overall: **partial implementation, selective verification**. Baseline is
`5cf02d43223b329ac96f801c33a4a1551efcbb93`. The original working copy and its edits
were retained; work is in the separate `codex/md-mcp-work-order-20260921` branch.
The default MCP has not been cut over. No remote publication was performed.

## Current scope

| Work packages | Implemented path | Remaining evidence or behavior |
|---|---|---|
| WP00–01 | Preserved baseline/WIP, runtime injection, lazy server factory and lifecycle | Final package-wide compatibility remains unqualified |
| WP02–04 | Immutable bundle/bootstrap, observed signature adapters, shared codec/results | Six explicit SDK signature adaptations; unsupported contracts remain unresolved |
| WP05–07 | Effect/path policy, per-instance journal, immutable prepared actions, quarantine | Controlled live recovery from unresolved effects is incomplete; external native callbacks untested |
| WP08–09 | Managed refs, sealed plans, sequential readback; supplemental full fabric catalog checkpoint and UUID/index restore mapping; actual F-A create/rename/reassign/save/reopen/restore passed | Observed unique-name catalog and current-colorway profile only; hidden native material state and broader recovery cases remain unqualified |
| WP10 | Geometry/curve validation, measured mm unit; actual MCP outline and straight internal-path inspection for both fixture patterns, reloaded child indices rematched | Whole child inventory, curves and native seam endpoint/direction observation remain unqualified; live recipe qualification missing |
| WP11, WP13 | Bounded simulation and recording/cache orchestration; actual 2-frame Simulate completion observed | Avatar placement, fit/collision/convergence, named simulation settings and recording/cache continuity still unqualified |
| WP12 | Fresh staging/OBJ/MTL/dependency validation; three real MD OBJ calibration exports passed; real Blender measurement adapter wired | Physical units/native basis and production coordinate profiles unqualified; Blender adapter measured a known synthetic OBJ, not the MD export |
| WP14 | Bounded UI worker, reviewed menu executor, prepared UI journal and advanced domain factory now connected in source | Named feature-specific host semantic profiles and live UI qualification remain unavailable; new wiring is not installed yet |
| WP15 | Scoped evidence storage/profile evaluation, shadow installation and guarded rollback | Final release/profile gates not passed |

## Actual host findings

The observed host is Marvelous Designer Personal `2026.1.149.58486`, embedded
Python `3.11.8`. Signed v3 bootstrap and runtime-manifest responses were observed.
The runtime-manifest request initially exposed a short SQLite finalization race;
its authenticated successful response was recovered without replay. The source
now keeps validation outside the write transaction and bounds observation-only
retry on lock contention.

The first F-A attempt stopped before mutation because an option instance's
`bSaveColorWaysSingleFile` value changed. Constructor values are retained as
observations, while runtime schema identity now tracks fields, types and
availability. Explicit operation option validation remains required.

The next attempt saved a real original-scene checkpoint. `AddFabric` then returned
index `1`, but the current-colorway count stayed `0`; the original signed result
records a failed postcondition and unknown effects. Independent legacy read-only
diagnostics observed global count `2` and material data at the returned index.
Those diagnostics are not a successful v3 mutation receipt.

The source correction uses the global object-browser catalog for available
fabrics and records its scope. It does not claim all-colorway assignment or
topology verification. The failed request and its quarantine remain intact.
No fixture patterns have been created. After the user confirmed no manual edits,
the original checkpoint was reopened once through the existing native v2 route.
Import returned true; subsequent reads observed the checkpoint path, zero patterns,
zero avatars, and one global fabric catalog entry. The original preset file hash
was unchanged. This is operator-owned checkpoint recovery, not verified v3 rollback.
The original v3 unknown result remains intact. A later explicit operator recovery
decision authenticated the original return/checkpoint receipts, rechecked kernel
identity, checkpoint bytes, original file and current scene, and permanently retired
that plugin session. Its owner was released; the retired identity cannot reacquire
a writer. Original request/receipt bytes were compared with a SQLite backup and
were unchanged. This does not permit replay or classify the old request successful.

The source now supports append-only operator compensation decisions bound to the
original signed native return and checkpoint receipts. They neither rewrite the
unknown request nor unlock the writer by themselves. The separate administrative
`operator_recovery` adapter performs fixed live reads and retires only a recovered,
returned local AddFabric request with no other unresolved requests. It is not an
MCP tool or a general v3 rollback path. Five synthetic recording cases and three
retirement boundary cases passed; the actual host retirement also completed.

A corrected wheel/sdist was built in `artifacts/recovery-build-db5a3a18d0` and
installed in a new shadow environment. Its fresh MD runtime fingerprint matched
the installed expected contracts. The default MCP remains unchanged. The new
F-A journey created two patterns and two fabrics, applied rename/fabric edits through
MCP and saved `edited.zprj`. Its restore import returned true, but target comparison
failed: unused fabric catalog entries disappeared (3 to 1), fabric indices were
renumbered, and internal pattern IDs changed while UUIDs remained stable. The
complete first-edit/restore qualification therefore failed. Raw signed responses
are preserved in `fa-1abdf5ca-75ea-4374-8266-4fb156bc97f1/restore-diagnosis.json`.

Rollback handling now durably records the native return, observed state and
failure and prevents replay; its new targeted case passed. It was absent from
that older wheel and is included in the current catalogfix wheel. The old plan
record is preserved unchanged.
Separate owned fixture cleanup matched the last signed detailed scene observation
before restoring the original checkpoint; actual cleanup finished with zero
patterns, one baseline fabric and the original file hash unchanged. This does not
convert the failed full-catalog plan restore into success.

## First-edit host result: 2026-09-22

`artifacts/catalogfix-build-a9d7c55d5f` supplied this immutable wheel/sdist.
That shadow used `D:/MarvD-v3-catalogfix-a9d7c55d5f`; its fresh actual MD
runtime matched its expected bindings before mutation. The shadow registration
remains read-only; the owned fixture explicitly used local edit/restore policy.

The new run `fa-7b20db97-b365-492c-a96f-a996b9f66555` **completed**:
two patterns were created and assigned different initial fabrics, then renamed
and reassigned through a sealed MCP plan. The changed project was saved, the plan
checkpoint restored including all three catalog entries, the edited project
reopened and its target assignment checked, and the original scene restored.
Final readback found zero patterns, one baseline fabric and zero avatars; the
original file hash was unchanged. This is a new successful journey, not a rewrite
of the earlier failed outcomes.

Every checkpoint exports all global fabrics to separate hashed ZFab files.
Restore validates those files before import, reconstructs missing entries, checks
names and observed material properties, and maps changed native indices. Pattern
comparison uses unique UUIDs and retains native attribute differences. The adapter
rejects ambiguous fabric names. GetFabricInfo does not expose every physical or
texture property, so hidden-property verification remains explicitly false.

Four targeted synthetic cases passed for mapping/catalog loss, asset tampering,
missing-fabric import/rename/readback, and the exact export binding accepted by
the plugin. The intermediate bad return-rule binding was rejected before native
entry and remains in its original evidence folder.

A separate installed stdio MCP process passed initialize, tool discovery and one
native `md_scene_inspect` call after the journey (`stdio-readonly.json`). This is
read-only stdio evidence; mutation evidence comes from the real MD journey through
the in-process MCP protocol transport. Neither establishes topology/sewing,
simulation, animation, export consumers or conditional advanced profiles.

## Export calibration host result: 2026-09-22

The export-calibration shadow was `artifacts/export-build-e974318671`, installed in
`D:/MarvD-v3-export-e974318671`. It includes a pinned OBJ calibration binding and a
Blender consumer adapter; no production coordinate profile is claimed. The actual
MD option object lacks the documented `bExportAnimation` field. The existing
production export profile requirement was retained, while a separate calibration
path records the missing field and uses explicit supported options.

Real MD run `export-calibration-33ff5ce5-1fce-4fdb-8e57-6ab2be67ae10` collected three
OBJ/MTL samples. All passed presence, polygon/UV/material structure and dependency
closure checks, and published their completion manifests last. The hashed owned
fixture stayed unchanged between samples; the original scene and file were restored.
Across 156 vertices, changing scale 1 to 2 doubled coordinates within 0.0000011
exported units. Axes `(1,2,0)` plus first-axis inversion yielded `(-Y,Z,X)` relative
to the baseline OBJ frame, with zero observed residual. This is an observed-fixture
relative transform, not proof of physical units or the native MD coordinate basis.

Separately, Blender 4.5.8 LTS imported a known noncoplanar synthetic OBJ through the
new background-process adapter. It measured 0.10000000149011612 m for a 0.1 m
reference and zero basis-angle error. The adapter is wired into configured export
profiles, pins the executable hash, correlates input/response evidence, and measures
geometry without receiving the desired length/basis. Optional material verification
is limited to selected faces and declared Principled properties. This measurement
does not qualify an MD-to-Blender coordinate/material profile.

Official option/API documentation and a bounded local SDK search did not resolve
the physical scale/axis meanings. The subsequent pattern-unit experiment below
supplies a UI length reference; a noncoplanar MD basis fixture is still needed.
Relevant records are `relative-coordinate-analysis.json` in the
MD calibration run and `blender-consumer-7a395722-646b-4485-a31f-fbb5d0ce6aac/result.json`.

## Pattern-unit host result: 2026-09-22

The pattern-unit shadow was `geometry-build-c59c01f565`, installed in
`D:/MarvD-v3-geometry-c59c01f565`, with two version-pinned raw geometry getters.
An owned session held writer exclusion while the actual MD property editor showed
the fixture's bottom/right edges as 100.0 mm / 150.0 mm. After temporarily changing
the overall display unit to cm, those same UI lengths became 10.00 cm / 15.00 cm,
while signed native `GetLineLength(0,0)` / `(0,1)` responses remained 100.0 / 150.0.
The two getter pairs were authenticated against the native journal and correlated
with the actual UI preference observation intervals.

The original millimeter setting and one decimal place were restored; the native
session then compared the unchanged detailed fixture state and restored the
original scene and file. Evidence is in `ui-unit-calibration/length-calibration.json`
and `ui-calibration-0561dfc0-b455-44fd-a7f0-70100e98b2f2/journey.json`.

Source now provides `observed_pattern_unit` for this exact MD executable hash,
build, ABI and getter signatures. A configured recipe may bind to this evidence ID
and reject a conflicting unit. This resolver addition is not yet in the installed
wheel. Its scope is linear pattern coordinates and outer-edge lengths, not native
3D basis orientation or full curve/internal-shape/seam topology. A further bounded
investigation found only empty historical GetPatternInputInformation responses;
the subsequent populated-fixture probe is described below.

## Current native geometry observation: 2026-09-22

The outline-observation shadow was `geometryread-build-2b57070f09`, installed in
`D:/MarvD-v3-geometryread-2b57070f09`. `md_geometry_inspect` accepts a current managed
pattern ref, holds the instance writer for coherent reads, resolves the measured
unit against the actual MD executable, and cross-checks native InputInformation
points/line lengths against explicit GetPatternLineInfo start/end coordinates.
It rereads InputInformation and the scene to detect changes during observation.

Actual run `geometry-inspection-24a6ce3a-2748-48ec-9f8c-5ee19d8f7975` queried both
patterns through MCP. Both reported a verified closed straight outer contour with
four edges in mm; the source scene/file were restored. The second pattern's
InputInformation reports local ordinal `0`, so the parser deliberately uses the
correlated request index and separately observed target/name instead. Three small
synthetic parser cases also passed for target/correspondence rejection and retaining
unsupported curve/child states. This is not full topology or sewing qualification.

The native child header says `2` while one `Base Line` record is listed. Raw child
records are returned with `CHILD_COUNT_SEMANTICS_UNRESOLVED` and
`CHILD_NATIVE_ADDRESS_AND_TOPOLOGY_UNQUALIFIED`; `topology_complete` remains false.
No guessed decrement or fabricated internal-shape array was used to pass the gate.
The preceding schema run also read zero seam groups and empty memberships/stitches;
this does not qualify a nonempty seam's endpoints or direction.

A bounded inspection of the actual ZPRJ's seven readable XML/JSON entries found
environment/display/export/file-map data, not geometry; opaque PAC/OSW data was not
decoded. The actual SDK additionally exposes utility_api.GetInternalShapeInformation
returning native CloApiInternalShape objects. That type/schema has not yet been
observed or registered for serialization and remains a concrete investigation path.

## Current internal-shape result: 2026-09-22

The initial internal-shape shadow was `internal-build-cb32445e6e`, installed in
`D:/MarvD-v3-internal-cb32445e6e`. Actual run
`internal-shape-2b740ed8-3c88-49f8-88a3-0428d5a98bfc` created one open, asymmetric
three-point internal shape under an owned checkpoint. A native geometry hash guard
ran immediately before mutation; same-call readback verified the requested points
and lengths and unchanged parent/existing child geometry. The original scene and
file were restored afterward.

The creation result and reported child index were both **2**. Native
`GetLineLength(0,2,0)` and `(0,2,1)` returned 60.0 and 61.84658432006836, matching
the requested segment lengths. The child header changed 2→3, but listed rows changed
from Base Line index 0 to indices 0 and 2. Index 1 remains unlisted: do not densely
renumber children or treat this as proof the header merely counts a JSON header.
Line direction, complete child inventory and sewing remain unqualified.

A separately labelled optional native read returned one CloApiInternalShape.
Static class metadata exposes properties `name`, `lines`, `intersections`; no
instance property values or constructors were invoked by that metadata inspector.
The general NativeCodec still treats unregistered objects as opaque.

Five targeted internal-creation safety cases passed. Later source work also added
central epoch invalidation for declared structural native outcomes, with three
applied/uncertain/rejected cases passing. That epoch change is not in this installed
wheel. The next internal probe script will save an internal-shape fixture for reuse;
the completed run above retained raw observations but did not save that fixture.

The documented/observed Simulate signature pair is now explicitly mapped in source.
The new bounded simulation binding enforces a per-call step limit, and its actual
manifest/role normalization check accepted 16 steps and rejected 17. No native
simulation was run here; completion, convergence, collision and fit evidence remain
separate. This simulation source work also awaits the next immutable build.

## Earlier native points and bounded-step result: 2026-09-22

The current read-only shadow is `internalpoints-build-33d5b06538`, installed in
`D:/MarvD-v3-internalpoints-33d5b06538`. It includes the central topology-epoch
invalidation and bounded simulation binding. Actual run
`internal-shape-e0fa8865-c157-48d7-a443-3751a0fe96b3` saved `fixture-internal.zprj`,
then requested two native simulation frames. The signed result returned true with
`fixed_steps_completed=2`, while convergence remained unknown and quality unobserved.
The original scene/file were restored; the final topology epoch advanced to 3.
This is native completion-contract evidence, not an avatar/fit or convergence gate.

Staged, narrowly allowlisted DTO observation found `CloApiLine.lineNumber/start/end`,
then `CloApiPoint.x/y`. Unknown types stayed opaque; constructors, intersections and
unapproved properties were not invoked. The actual saved-fixture read returned
line 0 `(-30,-45)→(30,-45)` and line 1 `(30,-45)→(15,15)`. Adding the independently
observed pattern position `(50,75)` matched the prior native geometry readback.
Records are in `ui-calibration-1d0821ff-3507-4b87-b672-2a02c446772e`.
Only this unrotated fixture's translation is correlated; query-context meaning and
general transform/target/direction mapping are not yet qualified for sewing.

Three additional targeted property-boundary cases passed during these staged reads.
The source also exposes a guarded `md_internal_records` read-only wrapper; this
last wrapper is not in the installed wheel and has not itself run through MCP yet.
The underlying fixed native workflow and field reads did execute on MD.

A bounded read-only investigation found the installed stock avatar candidate
`C:/Users/Public/Documents/MarvelousDesigner/New Assets/Avatar/Mannequin/FV2.1_Mannequin.avt`.
Import/arrangement signatures were identified, but import option semantics, actual
placement and non-overlap evidence are still required before a production simulation
profile can use it. No avatar was imported during this stage.

## Current internal-path candidate: 2026-09-22

The current read-only shadow is `innermap-build-ddb310db43`, installed at
`D:/MarvD-v3-innermap-ddb310db43`, deployment
`14b63f0b-595f-457b-b069-ea292e0c9764`. Plugin Manager refresh completed.
The public `md_internal_records` tool now ran through the in-process MCP protocol
against two different internal polylines in the same-fabric fixture. Both pattern
indices independently matched native input coordinates, DTO directed endpoints,
and all four three-argument `GetLineLength` measurements. Evidence:
`artifacts/host-fixtures/geometry-inspection-4ede2699-b630-4d1a-b11f-0b7e5b61e823/journey.json`.
The process exited 0, `observed_and_restored`; original file hash was preserved,
restore was valid, and the final scene had zero patterns.

Reopening the saved fixture changed each internal child index from creation-time
2 to 0; fresh shape correlation and native length calls resolved the new addresses.
Do not cache creation-time indices across project reloads. The omitted child slot
also moved; its semantics remain unknown. This evidence qualifies the observed
straight internal paths, not the whole native child inventory, rotations, curves,
or sewing relations. Three focused pure correlation cases also passed; no full
suite was run. Earlier fixed-query wrapper limitations above are historical.

The next WP10 gap is a nonempty native sewing relation observation. A bounded
read-only SDK investigation found no published endpoint/direction getter: internal
DTO intersections describe geometric intersections, not sewing. A checkpoint-owned
single-seam fixture and raw `GetAllStitchProperty` observation are the next useful
experiment; counts or caller-requested directions alone cannot qualify sewing.

## Current garment import and seam observation: 2026-09-22

Current shadow: `garment-schema-build-3bb898f4a9`, deployment
`ad30658c-5c8c-486d-8dfb-f90f66bd4113`. It retains the qualified internal-path code
and adds checkpoint-owned `ImportZpac` with an immediate empty-scene guard and
same-call garment-presence readback. Native import of the local tutorial garment
returned true and observed 9 patterns, 0 avatars, and 21 sewing groups. The first
8 native group names and pattern memberships were recorded. Nevertheless,
`GetAllStitchProperty` returned empty `SeamlineStitchList` and `SegmentStichList`
both immediately and in a subsequent read. These are not sewing relation evidence.

Run `artifacts/host-fixtures/garment-schema-891d3e59-8c67-45b1-91f2-f8b078ff44c9`
exited 0, `observed_and_restored`; original file hash was preserved and restoration
was valid. Native sewing endpoint/direction observation remains unavailable from
the inspected getters, independently of the working import and group inventory.

Source now also contains an exact `ImportAvatar` binding, an empty-avatar guard,
one-avatar/preserved-pattern-count readback, and a `--avatar` mode in the owned
import runner. These avatar changes are not in the installed wheel and have not
run on the host. No placement, scale, pose, collision or fit claim follows from
avatar count. A fresh candidate and actual avatar import/restore are next.

## Avatar result and current simulation observation: 2026-09-22

Actual avatar import/restore completed in
`garment-schema-3c35b109-ee1e-4a28-8828-8bb5ce298c52`: one avatar appeared,
pattern count remained zero, restoration was valid, final avatar count was zero,
and the original file hash was preserved.

Current shadow is `sim-observe-build-8791b21290`, deployment
`b5d7143b-8fc5-46f3-9175-626b72aa861e`. Its production observation service read
110 native arrangement points, avatar properties, quality tuple `(0,1)`, and
frame settings start 0/end 100/current 0. However, the host report serializer
rejected that decoded tuple and the journey stopped before restoration. This is
not a successful complete observation journey. Signed native responses survived.
An authenticated, guarded cleanup restored the original without replaying import;
`garment-schema-56e1c7d9-8357-419e-aa2f-6a99d4879c53/serialization-recovery-2.json`
records valid restoration, zero avatars/patterns and preserved original hash.
The first cleanup attempt lacked its local-edit runtime flag and stopped before
native restoration; its separate record remains preserved.

Source now converts the exact native two-integer tuple to a JSON list. Replaying
the actual captured responses through the corrected service produced a valid
52,292-byte JSON result; no MD call was made by that focused serialization check.
This fix is not yet in the installed candidate. The new `md_simulation_inspect`
MCP wrapper is wired, but the public tool surface has not itself been called.
Raw arrangement and quality settings do not establish placement, collision,
hardware execution, convergence or recording-cache continuity.

## Current combined-fixture MCP observation: 2026-09-22

Current shadow is `arrangement-read-build-b96b3f53eb`, deployment
`a31ddbc9-1d51-499d-a4db-01dcfe1510bd`. It includes the serialization correction.
Run `garment-schema-0a2827dd-75cf-4fb6-8747-82ad7138a327` called the public
`md_simulation_inspect` tool through MCP with two owned patterns and one stock
avatar. Both per-pattern arrangement records were read, and JSON serialization,
combined-fixture save and original restoration all completed. Final avatar and
pattern counts were zero; the original file hash remained unchanged.

The saved `avatar-pattern-fixture.zprj` has SHA-256
`9d9a8595a413656ee0c5b0853bcf5c0bb2faa20e02ab7896fdbd06dbac6b69bd`.
Both patterns reported the default name `Arrangement Point`, not a qualified
physical placement. This fixture can support subsequent placement work without
recreating or reimporting the individual source assets.

Source additionally implements catalog/index/name guards, a version-pinned
`SetArrangement` binding, native association readback and the existing V3 facade
route with checkpoint/journal policy. One focused boundary test passed for stale
catalog rejection and incorrect native selection rejection. These placement
changes are not yet installed or executed on MD; their readback intentionally
does not claim world position, collision clearance or fit.

## Current native placement result: 2026-09-22

Current shadow is `arrangement-build-f380be0443`, deployment
`6c33cbda-74a8-45b2-8d50-5b0a76f57789`. Actual run
`arrangement-e8de0d92-f7ce-4f2e-95f6-4e9b2f86db9b` invoked `SetArrangement`
through public MCP for both patterns. MD read back `Body_Front_Center_1` and
`Body_Back_Center_1` respectively, with stable catalog and pattern count. Both
calls returned status `ok`. Before/after OBJ bundles passed dependency closure;
the arranged project was saved, then the original restored with zero patterns,
zero avatars and preserved original file hash.

The new bounded OBJ observation module compared the actual exports: both contain
two connected components, with 78 changed vertex coordinates in each and matching
ordered face topology. Their final AABBs are strictly separated on export axis 2.
`mesh-comparison.json` records source paths/hashes and detailed limits. Components
are source-index connectivity sets, not inferred pattern identities. This is
cloth-polygon separation evidence, not avatar clearance, thickness, fitting or
physical-axis qualification. The mesh module was added after this candidate's
build and is not yet in the installed wheel. No simulation ran in this journey.

## Cloth/avatar clearance evidence: 2026-09-22

Using the saved arranged fixture, run
`export-calibration-ae1b0abe-5e8e-435f-96d3-c688b75848d7` exported cloth and avatar
separately with identical scale/axis settings. The cloth bundle completed. The
avatar native call returned successfully, but its MTL contained duplicate material
definitions and bundle validation failed. No completion manifest was issued.

A new bounded conservative geometry observer evaluated the retained OBJ pair.
It found a degenerate avatar triangle after exact coordinate welding and returned
`collision_clear=null`, not clearance success. Raw file hashes and the incomplete
avatar bundle status are preserved in `geometry-clearance.json`. The observer
requires sufficient triangle-box separation and closed-shell containment exclusion;
it does not infer physical units, skin thickness or self-intersection validity.
Three focused known-solid cases (outside, contained, touching) passed.

Guarded original recovery completed with zero avatars/patterns and preserved
original file hash. Its first attempt conservatively stopped on a session-derived
fabric epoch mismatch; the corrected helper reused the existing native-row
comparison exclusions and retained both records. The native asset failure remains
unresolved. No simulation was started, and these new geometry modules are not yet
in the installed wheel. Current deployment remains the arrangement candidate above.

## Current material normalization and geometry limits: 2026-09-22

Current shadow is `mtl-normalize-build-ee9412fea2`, deployment
`2662f867-2378-4753-a920-c3a746712838`. ExportRunner now offers an installer-owned,
opt-in normalization of exactly identical repeated MTL definitions. Conflicting
definitions still fail; the original strict material verifier is unchanged.
Original bytes are durably backed up outside the bundle before replacement, and
completion metadata records the transformation and both hashes. Nine focused
normalization cases passed.

Actual run `export-calibration-154f7234-9936-41df-bd69-9c15fa5903bc` completed both
cloth and avatar bundles with structure/dependency closure. Two identical avatar
material definitions were removed; the cloth MTL was unchanged. The previous
failed bundle remains byte-preserved. Original scene/file restoration completed.
This fixes the material export defect, not physical export-axis or collision proof.

Clearance source now retains zero-area triangles in distance checks while excluding
their zero-volume contribution from shell parity. Two new boundary cases passed.
On the retained actual mesh, evaluation still returned unverified because the
avatar failed closed two-face edge incidence after exact welding. That newer
clearance change is not yet in the installed wheel. No mesh geometry was repaired,
no collision-clear result was issued, and no simulation was started.

## Advanced UI runtime connection: 2026-09-22

Source now connects the existing `md_domain_run(..., domain="advanced")` surface
to installer-owned menu profiles and the prepared-action UI journal. Execution
requires a started, authenticated, unexpired request with matching fixed scope.
The isolated worker validates bounded exact menu paths, process/window identity,
focus and modal state, and serializes input through the shared desktop lock.
It reacquires controls between steps and never treats delivery as semantic success.
Caller-provided selectors, coordinates, hotkeys and dialog confirmations are not
enabled by this path.

Feature-specific host precondition and semantic observers must be installed before
any input can run; none are yet qualified for live advanced features. Native journal
calls cannot be nested inside their UI request. The missing observers therefore
remain explicit profile limitations. Synthetic focused boundary checks passed for
104 cases after correcting one malformed test signature fixture and rerunning only
that failed case. No live UI action, build or deployment occurred in this stage.

Separately, avatar component diagnosis found that the large body component itself
is open, in addition to smaller cosmetic pieces. Its collision/containment blocker
cannot be dismissed as irrelevant distant geometry. The installed candidate stays
the MTL-normalization candidate above; source UI changes are not yet installed.

## Current ZPRJ common-bundle route: 2026-09-22

Current shadow is `project-bundle-build-18061ab794`, deployment
`94cd74dc-fe13-4f8c-926c-2b4aeeac689a`. The installed `project_archive` export
profile reuses the native save workflow and common fresh staging/verification/
completion-manifest pipeline. It deliberately requests archive structure only.
ZPRJ inspection streams members for CRC and bounds checks, rejects unsafe member
layouts, and checks the observed root XML/ZPAC pair without extracting or parsing
opaque embedded content. Structure and reference availability are now separate;
a measured reference failure still prevents completion at a lower requested level.

Actual public MCP run `project-bundle-d2e6258b-85a9-4969-a0b2-7e7a242b6ca2`
completed the profile and restored the original scene/file. The new project had
12 members, 42,700 compressed bytes and 54,779 expanded bytes. Presence and archive
structure passed; dependency closure remained unavailable, consumer not tested,
and project reopen unverified. This is not full project-semantic qualification.

27 focused archive/level cases passed after a Windows stat mismatch was corrected
and only the nine failed cases rerun. Windows path stat and fd stat returned
different ctime meanings; shared identity/size/mtime are cross-compared and each
ctime is checked only against the same API's later observation. The actual existing
13-member fixture also passed the corrected inspector. No full suite was run.
This candidate also contains the prior source UI, recipe-guard and evidence-key
changes, but this journey does not independently qualify those feature paths.

## Authored USD cache reader: 2026-09-22

Added the optional `usd` dependency group pinned to `usd-core==25.11`, an actual
Sdf authored-layer cache reader, and its trusted session adapter. The animation
factory can select `usd_authored_mesh_cache` with explicit installed mesh paths
and uses the existing OpenUSD format inspector. It still requires real recording
and native-cache observers; these missing producers are not replaced by file data.

The reader uses explicit timeCodesPerSecond and actual authored point samples,
validates topology and resource limits, and rejects unsupported composition,
connections, clips, animated transforms and ambiguous sample schedules. It does
not use Stage.Open, compose external layers, fill gaps or infer world coordinates.
Native Sdf parsing memory is not isolated by the Python-side array limits.

Four focused cases passed with the real OpenUSD library: USDA/USDC continuity
handoff, authored gap rejection, and missing-rate/external-layer rejection. An
isolated wheel with the `usd` extra was installed outside the repo at
`D:/MarvD-v3-usd-cache-63a403aa04`; its reader observed three authored USDC samples
in `usd-cache-904c7681-0ca3-45d4-84e3-5842f921645f`. This is authored-file evidence,
not MD recording evidence. The wheel was not registered; the active MD shadow
remains the project-bundle candidate. No MD state changed during this work.

## Current FBX structure route: 2026-09-22

Current shadow is `fbx-export-build-033a05d56a`, deployment
`44b12861-bf1f-43b9-b61a-7fd3ce25114c` (built with the `usd` extra). Source adds a
parametrized calibration binding for `ExportFBXW`, an isolated Blender child that
parses the binary FBX element tree with the installed `io_scene_fbx` parser, and a
parent `BlenderFbxInspector` that verifies the Blender build, the addon file digest
and the source hash before and after the run.

The child never opens a scene, resolves textures or interprets transforms. It
validates `Vertices`/`PolygonVertexIndex` arrays, polygon termination, arity,
distinctness and index range under explicit element/vertex/corner budgets, and it
reports asset paths as text only. Reference closure, UV, material and world
transform semantics stay unverified.

Actual run `fbx-export-4db3cceb-3379-414a-8bd7-54a1c2ebac79` exported the owned
two-pattern fixture (32,032 bytes, FBX 7700) and observed two meshes with 78
vertices/127 polygons each under Blender 4.5.8. Presence and structure passed;
dependency closure stayed unavailable and consumer not tested. The original scene
and file were restored with the source snapshot unchanged.

Bring-up checks on a real Blender-exported cube FBX read 8 vertices/6 polygons
with correct bounds; a truncated file returned `failed` and a changed addon digest
returned `unavailable`. Those records are under `host-fixtures/fbx-bringup/`.
No full suite ran. FBX is not yet a production export profile and no consumer
importer has been exercised.

## Operational boundaries

## Observer now represents internal straight paths: 2026-09-22

The pattern observer was generalized from "outline only" to every straight child
path of a pattern. It reads each child row's own `PointList`/`LineList`, decides
closedness from the row data instead of assuming it (one line per point means a ring
whose wrap-around edge must match the last line's length), reports the outline as
`child_index = None` and each `InnerShape` with that row's own `Shape index`, and
still confirms every edge with a three-argument `GetLineLength` call. Unknown child
types fail closed. The code-owned adapter key is now `straight_paths_v1`.

Probe run `outline-probe-b0b12725-d456-4c2a-ba31-7dbfde91b2e3` loaded the fixture
that actually contains an internal shape and observed two paths for pattern 0:

| Path | child_index | closed | edges (mm) |
|---|---|---|---|
| outline | 1 | true (ccw) | 100 / 150 / 100 / 150 |
| internal | 0 | false | 60 / 61.8465843200684 |

A freshly created pattern in the same session observed a single outline path. Note
that the internal child index is 0 and the outline index 1 after a reload, which is
exactly why indices are read from the rows rather than assumed. The scene was
restored with zero patterns afterwards.

Scope: straight paths only. Sewing relations remain outside the observer, curves
still need a qualified codec, and the outline-only recipe journey was run on the
previous build, so the renamed adapter key has not yet been re-exercised by a recipe
run.

## Explicit consumer UV normalisation verified: 2026-09-22

Because MD's OBJ writes pattern-space UVs (measured `-50..50` x `-75..75` for a
100x150 mm pattern), the mesh-import consumer now takes an optional
`normalize_uv` policy. When enabled it maps each mesh's own UV bounding box to
`[0,1]` - no unit or garment size is assumed, degenerate axes are left untouched
rather than scaled by zero - and it always records the raw range alongside the
result.

Verified on the real exported OBJ: with the policy off the raw range is reported
and `uv_raw_within_unit_range` is `false`; with the policy on the same file reports
`uv_raw_min [-50,-75]`, `uv_raw_max [50,75]`, post-transform `uv_min [0,0]`,
`uv_max [1,1]` and `uv_within_unit_range` `true`. Material measurements are
unchanged by the UV policy.

Evidence: `artifacts/host-fixtures/material-value-comparison.json` (policy off) and
`artifacts/host-fixtures/uv-normalised/material-value-comparison.json` (policy on).
This is an explicit consumer-side adaptation with before/after values recorded, not
a claim that the exporter produces normalised UVs. No registered profile enables it
yet; enabling it would require re-running that profile's journey.

## Measured material and UV values through a real consumer: 2026-09-22

`inspect_mtl` now exposes the declared per-material `Ka/Kd/Ks/Ns/d` values, and the
Blender mesh-import consumer reports each material's Principled base color,
roughness and metallic plus the UV bounding box and loop count. Comparing an
existing MD OBJ export against its own MTL (`garment.obj` + `garment.mtl` from
`export-3c2b703c-...`) produced two measured rules and one open limitation:

| Observed | Value |
|---|---|
| Declared `Kd` per material | `1.0, 1.0, 1.0` (white) |
| Consumer base color | `1.0, 1.0, 1.0` - exact round trip |
| Declared `Ns` | `28.763239` |
| Consumer roughness | `0.8304027318954468` |
| Predicted by `1 - sqrt(Ns/1000)` | `0.8304027152339991` (delta `1.7e-08`) |
| UV layer | 1 layer, 762 loops, range `-50..50` x `-75..75` |

So Blender 4.5's OBJ import converts the MTL specular exponent to roughness with
`1 - sqrt(Ns/1000)`, which is now a verified consumer rule a production OBJ profile
can record. Base color round-trips exactly, but this fixture declares white for
every material, so no colour transform could be discriminated and that remains
unqualified. Metallic has no MTL source field and is reported without assertion.

The UV values are the important negative finding: MD writes pattern-space
coordinates, not normalised UVs, and `uv_within_unit_range` is `false`. A consumer
pipeline must therefore scale or re-map UVs explicitly; the export's UV convention
is measured but not yet qualified as a profile.

Evidence: `artifacts/host-fixtures/material-value-comparison.json` (declared and
observed values, deltas, UV summaries, limitations) plus the consumer evidence under
`artifacts/host-fixtures/material-evidence/`. No MD session was used; this was an
offline measurement of already-captured artifacts.

## Outline recipe completes end to end: 2026-09-22

The recipe path now works for outline-only designs. A real MCP run
(`outline-recipe-5b267d95-45ed-4544-a808-f81001c375b6`) executed
`md_domain_run(domain="recipe", profile_id="outline_recipe")` with a single 100x150
mm rectangle: the pattern was created and renamed (two native mutations, both
applied), its outline was observed, bound to the compiled geometry and published as
a resolved managed reference.

| Field | Value |
|---|---|
| status / phase | `completed` / `verified_targets` |
| created[0] | `front`, native_index 0, resolution `resolved` |
| managed ref | `28ce358a-71ba-4898-b4cf-64eacafb9c67` |
| observation_id | `7bafe24b-2b83-42c4-b3c9-f0553be8ff0b`, topology_epoch 1 |

The original project was restored with zero patterns, zero avatars and an unchanged
original file hash.

Two wiring defects were found and fixed on the way: the recipe factory passed the
observer *object* where `RecipeRunner` calls a plain callable (`'OutlinePatternObserver'
object is not callable`); it now binds `observe_pattern`/`observe_seams` when the
adapter exposes those methods, so class-shaped adapters work. `RecipeRunner` also
records a bounded `error_detail` on failure, which is what identified the defect.

Scope: outline-only, single pattern, no internal shapes and no sewing. Seam recipes
still require a native endpoint/direction observer, and curved outlines still
require a qualified curve codec.

## Outline pattern observer for the recipe path: 2026-09-22

WP10's missing observer now exists. `OutlinePatternObserver` reads the reviewed
`GetPatternInputInformation` JSON, requires exactly one `Base Line` child and no
internal/unknown child rows, requires a closed straight contour whose ordered points
match every declared line length, confirms each edge with a real three-argument
`GetLineLength` readback, and reports the JSON point order as the native forward
direction. Internal shapes and sewing stay explicitly unrepresented, so such recipes
still fail closed. It is registered as the code-owned adapter `outline_pattern_v1`
and referenced by a recipe domain profile.

Probe run `outline-probe-6741e708-69a9-4176-a41c-6a606a56c5b6` observed both an
owned-fixture pattern and a freshly created pattern: `closed=true`, `winding=ccw`,
edges 100/150/100/150 mm, every length confirmed by the native call. The original
scene was restored with an unchanged file hash.

The first full recipe attempt created and renamed its pattern (both native mutations
applied) and then failed during geometry binding with `RECIPE_ADAPTER_FAILED`
(`TypeError`), so the remaining defect is in the binding phase rather than in the
observer. `RecipeRunner` now records a bounded `error_detail` so the next run names
that exception. The recipe is not yet completing end to end; this is an identified,
pending fix rather than a qualified feature.

## General (non-fixture) mesh export profiles: 2026-09-22

Two production-shaped export profiles now exist that carry explicit options, the
measured axis/scale mapping and no fixture-specific geometry expectation, so they
stop at dependency closure:

- `obj_export` - scale 0.001, `require_uv`/`require_materials` true, expected
  `garment.obj`;
- `fbx_export` - scale 0.1, both requirements false because FBX UV/material values
  are unqualified, expected `garment.fbx`, with the isolated Blender structure
  inspector attached.

Real run `unit-calibration-3e7659a0-a020-4404-b63b-6cb9fb87c3e9` invoked both
through `md_domain_run` in one session. Each returned `complete=true` with presence,
structure and dependency closure passed and consumer not tested; the OBJ bundle
included and resolved `garment.mtl`. The original project was restored with zero
patterns, zero avatars and an unchanged original file hash.

Scope: these profiles declare units/axes from measurement, but they do not qualify
UV or material *values*, world transforms, or a general consumer import. They exist
so a normal export no longer depends on a fixture-sized expectation.

## Exported ZPRJ reopens with identical content: 2026-09-22

Run `project-reopen-57b0769e-742c-400c-aa42-807c7053f009` loaded the previously
exported project archive (`export-9afa5884-.../project.zprj`,
SHA-256 `37887ececae09b4bb9efc9482821f473f582783d1bbfa042e03f130fc7b81af2`) back into
MD and compared it with the source snapshot that produced it. Patterns matched by
native UUID, name, area and assigned fabric name, and the fabric name set matched:

| Pattern UUID | Name | Area (source -> reopened) | Fabric |
|---|---|---|---|
| ca8d9bdb-... | `__MCP_FA_FRONT` | 15000.00390625 -> 15000.00390625 | Fusible (Common) |
| 1de559e7-... | `__MCP_FA_BACK` | 15000.0048828125 -> 15000.0048828125 | Fusible (Lapel) |

Fabric indices are deliberately not used as identity because the catalog renumbers;
the comparison uses UUID, geometry and names. The original project was restored with
zero patterns, zero avatars and an unchanged original file hash. This closes the
ZPRJ reopen gap for this fixture; archive-level embedded-reference enumeration is
still not implemented, and no general export profile is promoted yet.

## FBX unit-calibration profile also reached consumer verification: 2026-09-22

The FBX inspector now reports the file's own external-asset set instead of
declaring reference closure unqualified: the isolated Blender child enumerates every
`FileName`/`RelativeFilename` property in the element tree and those paths are fed
to the common reference resolver. A survey of the actual MD export found no
`Video`/`Texture`/`FileName`/`RelativeFilename` elements at all, so its closure is
genuinely empty rather than unknown. Embedded media is still not enumerated.

With that, the second fixture profile `fbx_unit_calibration` (scale=0.1, Blender
mesh-import consumer, fixture expectation 0.1x0.15 m per pattern, centres 0.2 m
apart) completed through MCP in run
`unit-calibration-e1f6c6c0-190c-4242-8d7b-51778a2dcc27`: `complete=true` with
presence, structure, dependency_closure and consumer all passed. The original
project was restored with zero patterns, zero avatars and an unchanged original
file hash.

Both mesh formats now have a fixture-scoped profile that reaches consumer
verification with real MD output measured by a real Blender import. Remaining WP12
work: a general (non-fixture) export profile, UV/material value qualification, and
ZPRJ reopen/embedded-reference verification. This run does not qualify those.

## Unit-calibration export profile reached consumer verification: 2026-09-22

The measured scale mapping from the previous consumer calibration is now an
installer-owned profile (`obj_unit_calibration`) whose coordinates declare
`mm`/`scale=0.001` and whose consumer expectation is the owned fixture's physical
size. Real run `unit-calibration-b813eaca-66ba-4834-a627-00e30e6b1171` invoked
`md_domain_run(domain="export", profile_id="obj_unit_calibration")` through MCP and
reported `complete=true` with **presence, structure, dependency_closure and consumer
all passed** - the first static-export profile to reach the consumer level with real
MD output measured by a real Blender import. The original project was restored; a
post-restore check observed zero patterns, zero avatars, the baseline fabric and an
unchanged original file hash.

Four integration defects were found and fixed while promoting the mapping:

- the mesh-import consumer was constructed without its `format` argument, so the
  profile path could not build a consumer at all;
- the export binding could not express a documented option the runtime does not
  expose, so `bExportAnimation` removal broke the static-scope guard; bindings now
  carry `unavailable_fields` with mandatory observed evidence and the guard exempts
  only fields declared that way;
- `ExportRunner.run` claimed `export_options_validated` while the installed
  mesh-export bindings require `calibration_options_explicit`, which rejected the
  first live attempt before any request was registered;
- `register_candidate.py` crashed on a prior deployment whose state database does
  not exist; it now records that absence instead of failing.

Failed exports now also record the exception type and a bounded detail string, so a
previously opaque `EXPORT_EXECUTION_FAILED` is diagnosable. The wrapper script that
mis-read the MCP response envelope was corrected; that defect caused a spurious
failure classification after the profile had already succeeded, and its follow-up
`inspect()` hit a transient SQLite lock. The restore itself had completed.

Scope: one flat two-pattern owned fixture with default axis options. FBX still
cannot reach consumer level because its reference closure is unqualified, and no
general (non-fixture) export profile exists yet.

## Both mesh formats measured through a real consumer: 2026-09-22

The FBX-specific consumer was generalized into one format-parameterized Blender
consumer (`MeshImportConsumer` + `mesh_import_measure.py`) that imports either FBX
or OBJ with explicit orientation axes, then reports world-space AABB extents, mesh
inventory, UV-layer presence and material slot names. Axis enums differ per importer
(`-Z` style for FBX, `NEGATIVE_Z` style for OBJ) and are validated against each
operator's real enum.

Measured against the known owned fixtures:

| Format | Fixture | Expected | Measured | Uniform factor |
|---|---|---|---|---|
| FBX | two 100x150 mm patterns 200 mm apart | 0.1 x 0.15 m, centres 0.2 m apart | 1.0 x 1.5 m, centres 2.0 m apart | 10.0 |
| OBJ | three 100x150 mm patterns spanning 300x150 mm | 0.3 x 0.15 m | 300 x 150 m | 1000.0 |

Both comparisons fail by design rather than passing. FBX declares
`UnitScaleFactor=1.0` so a consumer reads centimetres for numbers whose established
meaning is millimetres; OBJ declares no unit and a consumer reads the same numbers
as metres. A production profile for either format must record an explicit consumer
scale mapping, or the export options must change. UV layers and material slots were
present in every measured mesh, but their values are not qualified.

Evidence: `fbx-export-4db3cceb-.../mesh-consumer-comparison.json` plus the per-format
observation files. The changed consumer contract regression was re-run:
`tests/test_v3_export.py` 19 passed. No profile was promoted and no full suite ran.

## Measured FBX consumer scale finding: 2026-09-22

A Blender import consumer now measures an actual MD FBX export. On the owned
fixture, whose patterns are 100x150 mm and 200 mm apart, Blender reports each mesh
as 1.0 x 1.5 m with centres 2.0 m apart. Every measured axis is a uniform factor of
10 away from the physical fixture, and the comparison correctly fails instead of
passing. The same export writes the same raw numbers (0..100) that the OBJ export
writes, while the FBX declares `UnitScaleFactor=1.0`; a consumer therefore reads
centimetres for numbers whose established meaning is millimetres.

Evidence: `fbx-export-4db3cceb-3379-414a-8bd7-54a1c2ebac79/fbx-consumer-comparison.json`
(measured extents, separations, per-axis ratios and the failing comparison) and
`fbx-consumer-observation.json`. The consumer comparator is axis-convention
independent: it compares each object's sorted extent triple plus the axis structure
of the centre separation, so an unknown consumer axis permutation cannot decide the
result. Absolute axis labelling is deliberately not asserted.

This is a measured interop finding, not a resolved one. A production FBX profile
must either record the exact consumer scale mapping or the exporter options must
change; until then FBX units/axes remain unqualified. No OBJ consumer measurement of
an MD export has been performed yet, and the OBJ path has no declared unit at all.

Because this changes the consumer comparison contract, the existing export/consumer
regression was re-run: `tests/test_v3_export.py` 19 passed.

## Continuity wiring and targeted regressions: 2026-09-22

The simulation factory now accepts installer-owned `continuity_evidence`, constructs
`ContinuityEvidence` and rejects it when its runtime fingerprint does not match both
the native binding map and the live session. No qualified continuity record exists,
so chunked simulation remains disabled and only the bounded single-call policy is
reachable. This closes the wiring gap without promoting the earlier two-frame
completion into chunk-continuity evidence.

Two changed-contract regressions were re-run because this pass altered
`verify_bundle`'s structure/reference split and the simulation factory:
`tests/test_v3_export.py` (19 passed) and `tests/test_v3_simulation.py` (18 passed).
No full suite ran and no other test file was repeated.

- Ordinary source imports do not start an MD runtime; choose the deployment explicitly.
- Shadow artifacts are versioned. Old candidate evidence is not current-source evidence.
- Repeated action IDs are observed rather than resubmitted. Lease expiry is not recovery.
- `md_recovery_inspect` authenticates stored evidence without bootstrap or native calls.
- Callback observation cancellation does not cancel an external request.
- A returned token/hash is not human approval. External grants require the explicit trusted approval route.
- Missing native topology, recording, hardware, license or consumer evidence remains scoped to that profile.

Detailed local commands, request IDs, checkpoint paths, actual checks and unresolved
items are in [execution-notes.md](../execution-notes.md). The old 55-test receipt
is historical. No whole-system or production qualification is claimed here.

## Operator recovery, registration retirement and the internal-shape recipe: 2026-09-22

The internal-shape recipe had been blocked by an `unknown` `workflow.runtime_manifest`
request on the `straight-paths2` deployment. That block is now resolved through the
designed operator boundary instead of a namespace bypass, and the recipe passes live.

Recovery (no native call, no replay): the request was still declared only in its own
inbox, byte-identical to the authenticated journal payload, with no processing copy, no
`.claimed.json`, no `.native_started.json`, no response and no quarantine entry, and its
deadline had passed, so no native entry was possible. `state/compensation.py`
`retire_unstarted_request` recorded a signed, append-only decision for that proof, moved
the request from `unknown` to `cancelled` (the state whose meaning is that pre-publication
cancellation is certain), released exactly its writer lease and left the receipt column,
payload bytes and original `unknown` journal event untouched with `replay_allowed=false`.
CLI: `python -m marvd_mcp.operator_unstarted_recovery --acknowledge-operator-recovery
--user-reported-no-manual-edits`. Evidence:
`artifacts/host-fixtures/straight-paths2-recovery-20260922/` (`operator-unstarted-retirement.json`,
`superseded-instance-retirement-row.json`, `shadow-registration-retirement.json`,
`shadow-registration-retirement-removed-block.json`).

Expired intents: `prepare_bootstrap_trigger` publishes exclusively and never overwrites a
pending intent, and `read_bootstrap_trigger` refused the expired one without archiving it,
so no mechanical path existed. `shared/bootstrap.py:retire_expired_bootstrap_intent` now
verifies the signature and expiry and archives the file beside itself; the
`straight-paths2` and `straight-paths3` expired intents were archived this way, and a
still-pending intent is never archived.

Registration retirement: `rollback_shadow` refused because the Codex application rewrote
unrelated `config.toml` settings after installation, and a whole-file restore would have
discarded them. `install_v3.py:retire_shadow_registration` restored the plugin settings
target from its verified install backup and removed only this deployment's own MCP server
table after proving it referenced that deployment, keeping every other line, a dated byte
backup and a TOML re-parse; `register_candidate.py --prior-registration-evidence`
re-verifies the signed record against the current host bytes before allowing a new shadow.

Observer regression (real defect, fixed): the `straight_paths_v1` generalisation made the
Base Line child report its native `Shape index` as `child_index`, while `bind_native_edges`
identifies the outline by `child_index is None`. Every recipe therefore failed with
`NATIVE_EDGE_MAP_AMBIGUOUS_OR_UNRESOLVED`; the earlier outline-only pass predated that
change. The fix restores the verified split (reported identity `None`, separate
`native_index` for `GetLineLength`) and was checked offline against the recorded native
rows before the live run.

Live result on the new deployment `3bea80fe-0daa-4ac4-90b0-10fb7c6745ea` (candidate
`straight-paths3-build-5652272e50`, profile `straight-paths3`): MD `2026.1.149.58486`,
PID 22840. `scripts/live_outline_recipe_v3.py` with
`artifacts/host-fixtures/recipe-internal-shape.json` returned `status=completed`,
`created[0].resolution=resolved` and then restored the original. Evidence:
`artifacts/host-fixtures/outline-recipe-ceb461d7-a642-4ee4-8034-50b88d9c6100/`
(`journey.json`, `native-calls.json`). `straight_paths_v1` bound the outline as the Base
Line path (`child_index=None`, closed, winding `ccw`) and the internal path to its own
native child index `2` (open, two edges), with every edge re-confirmed by a real
three-argument `GetLineLength` (outline 100/150/100/150, internal 60/61.84658432006836).
Three native mutations ran (`CreatePatternWithPoints`, `SetPatternPieceName`,
`CreateInternalShapeWithPoints`), all 91 journaled calls returned `api_outcome=success`,
and the run finished with patterns 0, avatars 0 and the original project hash unchanged.

Still open: sewing endpoint/direction observation, the curved-segment control-point
layout, MD recording/cache observers, avatar collision/fitting, WP14 semantic UI profiles
and the WP15 evidence store/gate. No full suite, push, merge or default cutover was
performed, and no claim is made beyond the recorded evidence.

## Sewing contract probe: what MD actually exposes (2026-09-22, live)

The previous sewing blocker ("no public getter") was only half true. A dedicated probe
deployment (`sewing-probe-1` / `sewing-probe-2`) created two owned rectangles, sewed one
outer/outer pair and read every seam route back. Evidence:
`artifacts/host-fixtures/sewing-probe-7e042c5e-4c0e-40c2-a10a-f16be7128b49/` (journey plus
`patterns-before.json` / `patterns-after.json`). MD was left as the untouched empty
original (patterns 0, avatars 0, original hash unchanged).

- `AddSeamlinePairGroup` returns **bool**: the runtime manifest advertises the three
  overloads (6/7/8 positional arguments, all `-> bool`), and the live call
  `AddSeamlinePairGroup(0, 1, 1, 3, True, False)` returned `True`. The web doc's "name of
  sewing group" line is prose drift; the group name comes from
  `GetSeamlinePairGroupName`, which returned `Sewing_324382`.
- Requesting the **same pair again** returned `True` and left `GetSeamlinePairGroupCount()`
  at 1, so MD treats a repeated identical request as a no-op. `compile_sewing`'s
  `duplicate_policy` therefore stays `reject`/`reuse_identical`, never "assume a new group".
- `GetSeamlinePairGroupCount`, `GetSeamlinePairGroupListInPattern` (returns `[0]` for both
  patterns) and `GetSeamlinePairGroupName` give count, membership and name only.
  `GetAllStitchProperty` returned `{"SeamlineStitchList": [], "SegmentStichList": []}` even
  with a live group, `GetPatternInformation` and `GetPatternLineInfo` were byte-identical
  before and after sewing, so none of them exposes endpoints or direction.
- **MD's own pattern JSON does.** `ExportPatternJSON(path)` grew from 6203 to 6586 bytes when
  the seam was added and its `SeamLinePairGroupList` entry carried, for each side,
  `ShapeID`, `LineID` and the `Direction` boolean that was requested: first
  `MCP_SEW_A` base line 1 `Direction=true`, second `MCP_SEW_B` base line 3 `Direction=false`
  (exactly the arguments passed). `geometry/seam_json.py` now parses that schema
  fail-closed (straight lines only, unique ids, ratios bounded) and two focused cases pass:
  `tests/test_v3_seam_json.py` (2 passed).
- Overload identity is now pinned three ways: web documentation, the runtime manifest and
  the adapter's `DOCUMENTED_SIGNATURES`; `adapters/sewing.py` records the resolved return
  rule, the duplicate behaviour and the target source with this journey id as evidence.

Still open for WP10: build the seam inventory observer on top of `seam_json` plus a fresh
`ExportPatternJSON` artifact per observation, register the matching `SewingContract`, and run
a live two-pattern seam recipe so `verify_sewing_targets` proves target and direction from
native data. Until that lands, `RecipeRunner` keeps refusing recipes with seams.

## Two-pattern sewing recipe completed live: 2026-09-22

WP10's remaining host item (create two patterns and sew them) now passes end to end on
MD 2026.1.149.58486 with the owned empty original. The seam path is production code, not a
probe: `geometry/seam_inventory.py` (observer `seam_inventory_v1`) exports MD's own pattern
JSON to a fresh artifact path, resolves every exported `ShapeID`/`LineID` to native
`(pattern_index, child_index, segment_index)` by coordinates, takes the exported `Direction`
as the native forward flag, and fails closed on any ambiguity; `adapters/sewing.py`
`observed_sewing_contract` builds the reviewed contract from the installed bindings (three
runtime-observed overloads plus the documented spellings, return rule bool, probe journey as
evidence); `domain_runtime` wires the observer and contract for recipe profiles that declare
`seam_observer`; and `call_recipe_operation` now guards `AddSeamlinePairGroup` by binding both
target patterns (name plus `GetPatternInputInformation` digest) and every inner-shape line
length, which the plugin re-derives and rechecks on MD's main thread immediately before the
native call.

Result (`artifacts/host-fixtures/outline-recipe-68841526-f33b-4af7-9729-ba7a58313f73/`,
deployment `82aa95b9-faef-4097-a663-64508d5d792a`, profile `sewing-recipe-4`, candidate
`sewing-recipe-build-49ece183b6`): recipe `completed`, `mutations 5`, `effect_state applied`,
no blockers, both created patterns reported `resolution: resolved` with their observation ids
and refs at `topology_epoch 2`, and `seams[0] = {recipe_seam_id: side, observed_seam_id:
Sewing_337017, mismatch_ratio: 0.0, intent: match, reused: false, postcondition: passed}` -
so `verify_sewing_targets` proved the new seam's endpoints and directions from native data.
The seam call itself returned `success / passed / applied` with `native_return true`, and the
same-call adapter recorded `group_count 0 -> 1`, `newest_group_name Sewing_337017` and
`returned_type bool`. The run finished `observed_and_restored`: patterns 0, avatars 0 and the
original project hash unchanged. Four seam-observation artifacts were produced; the one
carrying the group is copied to the journey folder as `seam-observation-with-seam.json`.

Two live-environment lessons are recorded rather than hidden. First, one earlier attempt lost
the dispatcher click for a read request and the client correctly marked it `unknown`; the
writer stayed quarantined by design, and the run was recovered with the operator non-delivery
path (`operator_unstarted_recovery`) plus `scripts/restore_original_from_checkpoint_v3.py`,
which restored the original with patterns 0 and avatars 0. Second, the observer was rewritten
to cost one addressing read per managed pattern instead of a full `straight_paths_v1` pass,
because the first version tripled the number of dispatcher clicks per inventory; the runner
still performs the length-confirmed `straight_paths_v1` observation for the edge bindings.

Still open in WP10: the curved-segment control-point layout (documented vertex types, no
layout contract) and the whole-child inventory question. Everything else in the sewing
contract - overload selection, direction, explicit length intent, duplicate policy (MD
treats a repeated identical pair as a no-op) and existing-seam preservation - is implemented
and now exercised live.

## Operator recovery now covers every reviewed scene mutation (2026-09-22)

The uncertain-mutation recovery path used to accept exactly one native call
(`fabric_api.AddFabric`). Live work since then produced two uncertain requests that the
old rule could not have recovered - a dispatcher-click miss on a read request (handled by
the separate non-delivery adapter) and a guarded seam dispatch refusal - so the allowance
was generalised to an explicit, reviewed list instead of one hard-coded route:
`state/compensation.py:CHECKPOINT_RECOVERABLE_ROUTES` now holds `fabric_api.AddFabric`,
`pattern_api.CreatePatternWithPoints`, `pattern_api.SetPatternPieceName`,
`pattern_api.CreateInternalShapeWithPoints` and `pattern_api.AddSeamlinePairGroup` (its
reviewed overload suffixes such as `api.pattern_api.AddSeamlinePairGroup.inner` are
accepted, and the capability id must still name the same function).

Everything else is unchanged and still fail-closed: the failed request must be `unknown`
with an authenticated receipt and `native_started` true, the checkpoint request must be a
successful checkpoint in the same instance and document that precedes it, the checkpoint
artifact hash must match, the operator evidence must declare no manual edits, preserved
original and unverified v3 rollback, and `retire_compensated_instance` still performs the
fresh live readback before retiring the instance and releasing the writer. Uploads,
exports, imports, destructive and external routes remain deliberately absent, because a
checkpoint cannot undo them.

Verification: `tests/test_v3_compensation.py` - 19 passed (the six reviewed routes are
accepted and produce an immutable decision while the request stays `unknown`, and five
unreviewed routes - `export_api.ExportOBJW`, `export_api.ExportZPrjW`,
`import_api.ImportZprjW`, `rest_api.CallbackRestRequest`, `pattern_api.ExportPatternJSON` -
are refused with `RECOVERY_OPERATION_UNSUPPORTED` and create no decision row).

The legacy operator route that this recovery depends on was re-confirmed live on the
current document: `create_windows_runtime()` + `Engine` returned `scene_info` status ok with
0 patterns and `GetFabricCount(False)` 1, so the v2 dispatcher registration still works and
an operator can restore the owned checkpoint even while the v3 writer is quarantined.

Known limit of this pass: the generalised recorder is verified by focused journal tests and
the legacy route by a live read, but the end-to-end operator restore of an uncertain
*mutation* has not yet been exercised live, because that needs a real incident. The next
turn wires `scripts/operator_restore_after_uncertain_mutation.py` (legacy checkpoint import
+ live readback + decision + retirement), exercises its restore half on a controlled
scenario, and only then runs the risky curved-vertex probe.

## Curved-vertex semantics observed, and the operator restore path exercised live (2026-09-22)

WP10's last open question was how a `VertexType` 2/3 point behaves in
`CreatePatternWithPoints`. A probe deployment (`sewing-curve-1`, candidate
`sewing-curve-build-43570c19d6`, deployment `f8b9e352-5d24-4712-b3c4-2f4a3d4d1f89`) created one
rectangle whose second vertex was typed 2 and one typed 3, then read every route back.
Evidence: `artifacts/host-fixtures/curve-probe-9c0dbeb3-57de-48fc-ae8e-04060e36ca60/`.

- Both calls were accepted (`success / passed / applied`).
- The typed point is absorbed as a curve control/through point: 4 sent tuples became **3
  stored points** and 3 lines, with one curved line spanning the neighbours of the typed
  point.
- MD's own pattern JSON classifies the two cases differently: type 2 exports as
  `Straight, Polyline, Straight`, type 3 as `Straight, Bezier Curve, Bezier Curve, Straight`
  (an extra control point is inserted).
- The curved line's native `LineList` entry **omits** `Line type`, and `GetLineLength`
  confirms its arc length: 258.6945495605469 mm for the type-2 shape and 199.7797088623047 mm
  for the type-3 shape of the same input rectangle, so the two types are not interchangeable.
- `straight_paths_v1` and `seam_json` keep refusing curved lines, which is exactly the
  fail-closed behaviour the missing `Line type` key produces.

What is *not* claimed: a general curve codec. The measurement covers a single control point
between two straight vertices; the two-control-point layout, MD's own interpolation and the
resulting control-point values are still unmeasured, so no Bezier encoding is fabricated from
partial data.

The same run also exercised the operator restore path for real. The probe deliberately left
the two created patterns in place (`--stop-before-restore`), then
`scripts/operator_restore_after_uncertain_mutation.py` restored the owned checkpoint through
the legacy (v2) route: `scene_info` before showed 2 patterns, `ImportZprjW` returned
`status ok`, `result true` (request `baf4c988-5338-4b08-bf6d-838a9182a9a0`), the scene after
showed 0 patterns with the active path back at the checkpoint, and the checkpoint file's
hash was unchanged. Record: `operator-restore.json` in the same journey folder. The record
+ retirement half of that script is verified at journal level (19 focused cases) and still
awaits a real uncertain mutation to be exercised live.

## WP15 evidence store and profile gates exercised (2026-09-22)

The work-order evidence layer is no longer only implemented - it now holds signed measured
records and reports a real per-profile split.

`scripts/record_work_order_evidence.py` reads the live v3 journal for an anchor native request
(here the two-pattern seam call `5cb60488-c9cd-45e5-8dbd-51bdb659cfc2`), builds the scoped
evidence key (repo commit, deployment server/plugin/config digests, anchor contract,
owned-fixture hash, `uv.lock` dependency hash, MD build `2026.1.149.58486`, external and
embedded Python, plugin session generation, source scope), appends records through
`EvidenceStore`, and evaluates every support profile with `evaluate_profile_gate`.

Four signed records were appended (key `ac1555722faf…`): AC-001 `head_equals_base`,
AC-002 `worktree_changes_preserved`, AC-003 `prior_counts_not_folded` (package layer, origin
`package_check`) and AC-068 `seam_call_axes` + `recipe_completed` + `created_resolved` +
`seam_target_readback` (md_fixture layer, origin `md_native`, anchored on the authenticated
request and receipt, with the journey and seam-observation artifacts hashed).

Gate result: core_readonly 3/24 verified, first_edit 3/66, pattern_sewing 1/8, static_export
0/11, simulation 0/8, animation 0/14, advanced_external 0/12 - **no profile is ready**, which
is the honest state: only the cases this work actually measured are recorded, everything else
stays `not_run`, and no historical receipt is relabelled. Summary:
`artifacts/host-fixtures/wp15-profile-gate-20260922.json`; records in the deployment state root
under `evidence/`.

What WP15 still needs is coverage rather than plumbing: consumer and windows_host records
(Blender consumer runs, UI worker bounds), more md_fixture cases per profile, and the final
receipt that reports implementation/offline/Windows/MD/consumer columns separately. `cutover`
and `rollback_install` remain deliberately unexercised because the work order excludes a
default cutover.

## ZPRJ embedded references enumerated, and the first consumer evidence recorded (2026-09-22)

WP12's archive-level gap is closed for the shapes MD 2026 actually writes. `artifacts/zprj.py`
now parses the observed `clofiles.json` manifest (member name -> the path it came from),
recognises the ` ZPAC   ` container header, locates the nested ZIP inside the container and
enumerates its members while streaming each one to EOF so the nested CRCs are validated. Every
manifest entry is cross-checked against the archive, a manifest that cannot be understood is
never treated as an empty reference set, and a manifest naming a missing member fails with
`ZPRJ_EMBEDDED_REFERENCE_MISSING`. Nothing is extracted to disk and the semantics stay
explicitly unqualified.

The root-document rule had to be corrected against the hardware: the empty checkpoint MD
itself produced has a root `.xml` and **no** `.zpac`, so the old "xml + zpac pair" requirement
rejected a legitimate archive. The measured rule is now "a root `.xml` is always present; a
`.zpac` appears only when assets are embedded and never without its xml".

Live enumeration over four real archives (`artifacts/host-fixtures/
zprj-embedded-reference-enumeration-20260922.json`): the empty checkpoint resolves 10 manifest
references with no container; `arranged-fixture.zprj` resolves 12 manifest entries plus 5
embedded members; `project.zprj` and `edited.zprj` resolve 11 plus 4 each. `tests/
test_zprj_structure.py` and `tests/test_artifact_levels.py` pass (29 tests), including two new
cases for the enumerated container and for the missing-reference refusal.

The same pass recorded the first consumer-layer evidence: AC-079 is anchored on the Blender
4.5.8 consumer calibration (`verified-scale-mapping.json`) with measured extents, separations
and absolute errors below 1e-6 for both the OBJ and FBX runs. The gate split moved to
core_readonly 3/24, first_edit 3/66, static_export 1/11, pattern_sewing 1/8, animation 1/14,
simulation 0/8, advanced_external 0/12 - still no promoted profile, which remains the honest
state.

## USD export unlocked from a runtime-observed option schema (2026-09-22)

WP12's last blocked capability was USD export: the runtime signature
`ExportUSDW(arg0: str, arg1: Marvelous::ImportExportOption, arg2: Marvelous::ExportUSDOption)`
existed, but `ExportUSDOption` is absent from the official option list, so no reviewed field
schema could be written and the adapter deliberately raised
`USD_OPTION_CONTRACT_UNRESOLVED`.

The gap was closed by observation rather than guessing. The plugin's runtime manifest now
carries a documentation-only probe: it never constructs an undocumented type first, it reads
the pybind11 class dictionary for member names and kinds, and only then reads exactly those
observed members from one constructed value object. Both `ImportUSDOption` (absent) and
`ExportUSDOption` (present, ten properties) are reported with their runtime types and
defaults - evidence `artifacts/host-fixtures/usd-option-probe-20260922.json`.

On the product side: the reviewed option-type alias list gained
`Marvelous::ExportUSDOption` (the parser previously returned `unknown` for it, which surfaced as
`SIGNATURE_CONTRACT_UNRESOLVED` on the first attempt), `USD_FIELD_TYPES` records the observed
schema, `build_usd_calibration_binding` refuses the binding unless the manifest exposes that
exact schema, and the installer-owned `usd_export` profile declares explicit USD option values
(`m_metersPerUnit=0.001`, empty avatar/scene-and-prop assignment, observed default prim paths,
`m_upAxis=1`) at structure level.

Live result (`unit-calibration-60f52c23-d793-44e4-a3ef-1a20c2633794`, deployment
`e41639f2-3400-4307-9714-a38db595bd82`, profile `usd-export-2`, candidate
`usd-export-build-0c1610241e`): the `usd_export` profile ran through the public MCP tool and
returned `complete=true` with presence, structure and dependency_closure passed; the produced
`unit_calibration.usd` was parsed by `OpenUSD.Sdf.Layer.OpenAsAnonymous`, and the owned original
was restored (patterns 0, avatars 0, `original_protection=passed`).

Honest limits: the USD unit/axis **consumer** mapping is unverified (consumer `not_tested`),
world transforms remain unmeasured, and the USD option defaults were read from a freshly
constructed value object rather than confirmed by a second fixture. The plugin probe also made
the runtime fingerprint move, so the earlier deployments' bindings stay scoped to their own
snapshot.

## USD unit mapping measured in a real consumer (2026-09-22)

The first live USD export looked successful but was wrong at the unit level. Reading the
artifact with usd-core showed `metersPerUnit = 0.001` (millimetres) while the coordinates had
already been scaled to metres by `ImportExportOption.scale = 0.001`, so any consumer honouring
the stage unit would import the garment 1000x too small. This is exactly the kind of change-seam
uncertainty the work order asks to resolve by minimal verification rather than assumption.

The profile now declares `ExportUSDOption.m_metersPerUnit = 1.0` (metres) with the measured
`scale = 0.001`, and the live re-run (`unit-calibration-e1f1b5f0-78ae-4b47-b625-3245762b6cce`,
deployment `0262b0fb-7764-4c29-8f70-ba2323f0968d`, profile `usd-export-4`) again passed presence,
structure and dependency_closure with the owned original restored (patterns 0, avatars 0).

Offline usd-core measurement of the corrected artifact (`usd-consumer-measurement.json` in that
journey): `metersPerUnit = 1.0`, `upAxis = Y`, two mesh prims of 78 vertices each with extents
(0.1, 0.15, ~0) m and minima at x = 0.0 and x = 0.2 m - the owned fixture's two 100x150 mm
patterns 200 mm apart, matching the physical reference within 1e-8 m. The measurement uses
OpenUSD 25.11 as the consumer library rather than an external tool, which is the honest scope
label for this evidence.

An intermediate edit also dropped one USD option field (`m_garmentPrimPath`); the adapter's
`_typed_fields` field-set check refused the call before dispatch with
`EXPORT_OPTION_FIELDS_MISMATCH`, which is the fail-closed behaviour working as intended. The
field was restored and the run repeated.

Still open: no `usd` mesh consumer is registered yet, so the profile requires structure only and
`consumer` remains `not_tested` even though the measurement exists; world transforms remain
unmeasured; and the USD option defaults were read from one constructed value object.

## USD mesh consumer promotion (2026-09-22)

Previous goal turn progress: the USD unit mapping had been corrected and measured offline, but
no consumer was registered, so the profile still required structure only. This turn promoted it
to the consumer level and exercised it against the running host.

1. New `src/marvd_mcp/artifacts/usd_mesh_consumer.py`: an in-process OpenUSD consumer. It opens the
   layer with `Usd.Stage.Open`, refuses any layer carrying sublayers, reads the stage's declared
   `metersPerUnit` (refusing a non-finite or non-positive value) and reports each mesh prim's
   vertex count, point-derived AABB extents in metres, centre and direct material-binding
   presence. Input size, mesh count and vertex count are bounded, the source hash is re-checked
   after the read (`CONSUMER_INPUT_CHANGED`), and the raw measurement is written as evidence with
   its own sha256. The scope stays honest: mesh AABB is computed from points only, so world
   transforms are not measured, and the module never asserts axis labelling on its own.
2. Contract reuse instead of a parallel path: `artifacts/consumer.py` accepts the new
   `usd_mesh_extents` expectation kind in both `validate_consumer_expectation` and
   `compare_consumer_measurements`, so the axis-permutation-agnostic comparison (size multisets,
   centre separation on exactly one axis, tolerance, optional material slots) is shared with the
   FBX/Blender route. `domain_runtime.py` builds the consumer only for `usd` profiles.
3. Installer-owned profile: `scripts/register_candidate.py:_usd_calibration_profile` now declares
   `required_level='consumer'`, `consumer_id='openusd-25-usd-consumer'`,
   `consumer={'kind': 'usd_mesh_extents'}` and the measured expectation from the earlier usd-core
   read (2 objects, 156 vertices, extents 0.1x0.15 m each, 0.2 m separation, tolerance 0.001 in the
   contract's metre-valued fields).
4. LIVE RESULT: candidate `artifacts/usd-consumer-build-0221cb192e` (wheel
   `b49a3f89d843bc1389b4234e29b4d5f56a7a0ba171ed580302db7e6a15e88fc5`, venv
   `D:/MarvD-v3-usd-consumer-0221cb192e` with `--extra usd`), deployment
   `ff7f3fca-9289-4794-874b-ce099162f052` (profile `usd-consumer-1`) after
   `UIAutomation(pid=22840)._refresh_plugin_registry()` (no blocking dialog). Run
   `artifacts/host-fixtures/unit-calibration-7f0bf32d-5f83-414f-a08d-9dfd6c261b8c` exited 0
   `observed_and_restored`: `complete=true` with presence/structure/dependency_closure/consumer
   all `passed`, the consumer measurement taken in-process by the installed usd-core
   (`consumer_version 0.25.11`, `evidence_origin=installed_openusd_library`). Measured: two mesh
   prims of 78 vertices, extents (0.1, 0.15, ~0) m, centre delta 0.2 m on exactly one axis with the
   other two collapsed, max absolute extent error 2.98e-8 m against the 0.001 tolerance. The
   original was restored (patterns 0, avatars 0, checkpoint hash unchanged), and the deployment
   journal settled at 39/39 responded with 0 writers and 0 unsettled requests.
5. WP15: new `scripts/record_export_consumer_evidence.py` anchors the consumer acceptance case on
   the live `ExportUSDW` request of a deployment. It validates the signed request/receipt, matches
   the config digest, rebuilds the scoped key, asserts the consumer axes, extents, inventory, stage
   unit, restore and artifact hashes, and then re-evaluates every support profile for that key.
   Record `f3811c53-e7f1-4caf-9207-f18ae39a8b6c` (AC-079, layer `consumer`, origin
   `host_observation`) binds request `ca645e4f-0df3-48c9-a344-b66b628e37eb` and its receipt hash.
   A provisional first record (`608296e0-...`) that reported the whole journal size as the covered
   call count and carried no request binding was invalidated (`3354e584-...`) in favour of the
   corrected record rather than deleted, so the append-only log stays truthful. Gate summary for
   this key: `artifacts/host-fixtures/wp15-profile-gate-20260922-usd-consumer.json` - static_export
   2/11 (AC-078 md_fixture + AC-079 consumer) and animation 2/14, every other profile 0, all `ready=false`. The evidence
   key is deployment/instance scoped, so records from the sewing deployment show as stale for this
   key instead of being folded in; the earlier summary keeps its own five records. A second record from the same request (`4304b96a-3446-4c90-a7bb-e87080e080b7`, AC-078, layer `md_fixture`) asserts presence/format/dependency closure, matches the recorded artifact hash to the file on disk, and records that mesh validity is never inferred from the file size (the parser scope is layer syntax only; the meshes are measured in the consumer record).
6. Honest limits: world-space USD transforms are still unmeasured (point AABB only), the USD option
   defaults were observed on one constructed value object, and the open blockers are unchanged
   (sewing curve codec, MD recorded-state/native-cache observer, avatar collision/fitting, advanced
   UI semantic profiles). No push, merge, cutover, full test suite or external transmission; the MD
   document was left as the restored owned original.

## WP13 animation timeline measured; recording mode blocked (2026-09-22)

Previous goal turn progress: the USD consumer promotion was live-verified and WP15 held two
verified cases for that key. This turn opened WP13 and measured what the host actually exposes.

1. New `src/marvd_mcp/animation_bindings.py` installs the animation capability set for animation
   profiles: the four frame getters, `GetAnimationLayerFrameRange`, the four frame setters (each
   with the plugin's existing `animation_frame_matches` same-call readback) and the two recording
   entry points (`SetAnimationRecording`, `RunAnimationRecording`) with argument validators.
   `scripts/register_candidate.py` wires the builder, so a probe deployment can carry the set
   without touching production profiles.
2. New `scripts/live_animation_probe_v3.py` checkpoints the owned empty original, imports the
   owned avatar+garment fixture, reads every getter before and after each frame setter, then around
   arming and disarming animation recording, and restores the checkpoint. Measurements
   (deployment `a89a0dd4-ae0e-44b6-b3f5-8cf5d128b4a1`, candidate
   `artifacts/animation-probe-2-build-d7c7278541`): start/end/current frames are 0/100/0 on both
   the empty original and the fixture; all four frame setters settled `success/passed/applied` with
   the readback matching, and `SetEndAnimationFrame(2.0)`/`MoveAnimationFrame(1.0)` visibly changed
   the re-read frame; every animation-layer index (0, 1, 2, 3, 15) returns the documented
   `-FLT_MAX` pair while no layer exists.
3. DEFECT FOUND AND FIXED: `GetTotalEndAnimationFrame()` returns `-inf` rather than the documented
   `-FLT_MAX`, and the wire codec refuses to encode it. The first probe therefore turned a
   completed read into an unknown request (`RESULT_ENCODING_FAILED`) and quarantined the writer, and
   the failure-restore path was blocked by that same quarantine even though nothing had been
   mutated. The plugin now applies a binding-declared `value_normalizer`
   (`animation_frame_getter_value`) that tags non-finite and `-FLT_MAX`-scale values as
   `{"$codec": "animation_frame_value", ...}`, so the read settles and the sentinel stays visible
   instead of being lost.
4. TWO REVIEWED RECOVERY ADAPTERS ADDED, because the design had no route for either case:
   `state.compensation.retire_settled_read_request` (CLI
   `python -m marvd_mcp.operator_read_only_recovery`) retires a delivered pure-getter request whose
   value was lost - reviewed route allowlist, authenticated receipt with `effect_state=none`,
   append-only decision, writer release, no replay, original unknown row preserved; and
   `state.compensation.record_inverse_action_compensation` retires an unobservable
   application-mode toggle through the documented inverse call, exercised by
   `scripts/operator_restore_after_uncertain_mutation.py --inverse-mode-toggle`, which sends
   `SetAnimationRecording(False)` over the legacy operator route and records both that receipt and
   the checkpoint restore. `register_candidate.py`'s prior-state guard now counts unsettled requests
   only for instances that were not retired through a signed decision, so a retired instance's
   preserved unknown request stays evidence instead of blocking the namespace.
5. HONEST BLOCKER: `SetAnimationRecording(True)` returns
   `responded/success/native_started` but its effect is unobservable - the binding has no same-call
   readback and this build has no getter that distinguishes armed from disarmed recording. The
   evaluator must therefore classify the call as an unknown effect and quarantine the writer, so a
   production animation/recording profile cannot be enabled safely and recording continuity and
   resume semantics stay unestablished. The remaining path is a reviewed UI observer for MD's
   record toggle or a native getter on a later build.
6. Evidence: `artifacts/host-fixtures/animation-timeline-observation-20260922.json` (measurements,
   incidents, product changes), the two probe journeys `animation-probe-e6c6af76-...` and
   `animation-probe-e92181fd-...`, `animation-probe-incident-227a608c/anomaly.json` with its
   `read-only-retirement.json`, and `operator-mode-toggle-recovery.json`. The owned document was
   restored (patterns 0, avatars 0) and both quarantined probes were retired with no writer or live
   unsettled request left behind. No push, merge, cutover, full test suite or external transmission.

## WP13 follow-up: cloth sampling unconfirmed, timeline is not checkpointed (2026-09-22)

Follow-up measurements on the same fixture and the same day, recorded in
`artifacts/host-fixtures/animation-timeline-observation-20260922.json`.

1. New same-call readbacks in the plugin: `cloth_positions_sampled` (re-reads
   `GetClothPositions` through the same module so the documented output list becomes evidence)
   and `animation_layer_recorded` (re-reads `GetAnimationLayerFrameRange(0..15)` around
   `RunAnimationRecording` and matches only when a layer covers the requested span). The
   `animation_bindings` profile now carries both, so a recording call can settle as an applied
   effect instead of an unknown one.
2. MEASURED LIMIT: `GetClothPositions` left the output list empty when called with `[]`
   (postcondition failed, no vertex count, no position hash). Because the route is `scene_read` the
   failure settled the call without quarantining the writer, but the native cloth-sampling primitive
   is still unconfirmed, so the WP13 cache observer cannot yet sample per-frame cloth state.
3. DEFECT FOUND: the checkpoint/restore contract does not cover the animation timeline. After the
   operator restored the owned checkpoint the frame range stayed where the previous probe left it
   (end 2.0, current 1.0) while the document itself was restored. The probe now captures the frame
   range before the experiment and restores start/end/current explicitly in both the success and
   failure paths (`restore_timeline`); the live document was restored to 0/100/0 and verified by
   readback (three setters settled `success/passed/applied`).
4. Re-run `animation-probe-94fd345b` (deployment `953e8bbc-6c2f-4783-8134-b03474a56aef`,
   candidate `artifacts/animation-probe-3-build-622e2f59e7`) exited `observed_and_restored` with the
   document and the timeline restored and no writer quarantine. The default probe no longer calls
   `SetAnimationRecording`; it is available only behind `--include-recording-toggle`, which
   documents that it quarantines the writer on this build.

## WP10 curve codec implemented, WP13 cloth sampling closed (2026-09-22)

Previous goal turn progress: the animation timeline was measured and the animation probe was
cleaned up so that the default path no longer quarantines the writer. This turn read the
recorded curve exports, implemented the codec they justify, and closed the cloth-sampling
question.

1. Curve layout measured from MD's own export: a type-3 vertex is stored as a PAIR of
   `Bezier Curve` outline points - the first repeats the previous vertex and the second is the
   authored point - so the edge is the cubic (previous, previous, authored, next); a type-2
   vertex stays a single `Polyline` through-point whose smoothing exists only as MD's dense
   internal sampling (59 internal points for one typed vertex in the measured rectangle, 29 for
   the Bezier case), which is why `GetLineLength` reports 258.6945 mm and 199.7797 mm instead of
   the chord.
2. New `src/marvd_mcp/geometry/curve_codec.py`: strict typed points (Straight, Polyline,
   Bezier Curve), classification, explicit segments (`line`, `polyline_through` with
   `sampling='host_sampled'`, and `cubic` with both control points), a cubic evaluation
   helper, and `sampler_available() == False` so no arc length is ever claimed from our own
   interpolation. `geometry/seam_json.py` now parses and classifies curved lines through the
   codec instead of refusing them; unknown point types and Bezier runs that do not match the
   measured pair rule still fail closed (`CURVE_POINT_TYPE_UNKNOWN`,
   `CURVE_LAYOUT_UNVERIFIED`).
3. Tests: `tests/test_v3_curve_codec.py` (4 cases, parsing the two recorded live exports)
   plus the updated `tests/test_v3_seam_json.py` (3 cases, including a new one that parses MD's
   own recorded sewing export `sewing-probe-7e042c5e-4c0e-40c2-a10a-f16be7128b49/patterns-after.json`
   and resolves the sewn lines) - 7 passed offline.
4. Cloth sampling closed: `GetClothPositions` returned an empty list on the empty original,
   with a garment loaded, after a bounded `Simulate(5)` settled success/passed/applied, at frames
   0-3, and with a 3000-value pre-sized output list. Because the route is `scene_read` the failed
   readback never quarantined the writer, but WP13's native cache observer has no sampling
   primitive on this build.
5. Evidence: `artifacts/host-fixtures/curve-layout-20260922.json`, the cloth probe journey
   `cloth-sampling-probe-e49f8141-385c-4b63-84c4-d0a4de8a75d3` and
   `animation-timeline-observation-20260922.json`. The owned document and the animation timeline
   were restored and verified (patterns 0, frames 0/100/0). No push, merge, cutover or full suite.

## WP14 first live advanced UI profile, WP13 record toggle readable (2026-09-22)

Previous goal turn progress: the WP10 curve codec was implemented and the cloth-sampling
question was closed. This turn qualified the first reviewed advanced UI profile on the host.

1. A read-only dry run on the host UI worker resolved MD's menu path 애니메이션 ->
   Animation Editor and showed what the panel exposes: a Pane whose automation id ends with
   Animation Editor, 70 controls including the recording toggle CheckBox
   ControlPanel.action_RecordAnimation (title 녹화), the frame spinners m_StartTimeBox /
   m_EndTimeBox / m_CurrentTimeBox, the FPS combo m_pFPSCombo and a CloseBtn that removes the
   panel again.
2. New `src/marvd_mcp/advanced_observers.py` registers the host semantic observer and the
   precondition observer (`animation_editor_v1`, `animation_editor_v1_preconditions`) and reads that
   inventory plus the toggle state; `scripts/register_candidate.py:_advanced_profiles` installs
   `ui.animation_editor_open` as a reviewed menu-path profile with declared effects
   `scene_read`, preconditions `animation_editor_state_observed` and postcondition
   `animation_editor_observed`. New `scripts/live_advanced_profile_v3.py` drives it through
   the public MCP surface and records before/after panel state.
3. LIVE RESULT: two consecutive runs (deployment `3c17a645-ae64-4ca7-9544-41af424799d6`,
   candidate `artifacts/ui-advanced-probe-2-build-aaba2aff0e`) settled
   `api_outcome=success`, `postcondition_state=passed`, `effect_state=applied`, with the panel
   present (70 controls) after the run and closed again by the script. The observer measured the
   record toggle at state 0 (`get_toggle_state`), which is the WP13 readback that was missing.
4. INCIDENT AND FIX: the first binding declared only `workflow`, while the reviewed UI executor compares
   the journal operation against `kind<<BT>/`module<<BT>/`function`/`workflow`, so the executor raised and the
   request became unknown (writer quarantined). The binding now carries all four keys, and
   `state.compensation.READ_ONLY_WORKFLOW_RETIREMENT_CAPABILITIES` +
   `retire_settled_read_request` (plus `python -m marvd_mcp.operator_read_only_recovery`, which now reads
   declared effects from the installed domain profile) retired the request and released the lease.
5. Evidence: `artifacts/host-fixtures/advanced-ui-profile-20260922.json` (panel inventory, both
   run receipts and journeys, the incident and its retirement record
   `advanced-profile-bc324baa-.../ui-read-only-retirement.json`). The Animation Editor panel is closed
   again and the owned document is unchanged. No push, merge, cutover or full suite.

## Reviewed UI control click: recording armed and disarmed with verified state (2026-09-22)

Previous goal turn progress: the first reviewed UI menu profile was live-qualified and the
record toggle was measurable. This turn made that toggle controllable through the journal.

1. New UI action kind `control_click`: the isolated worker admits a reviewed exact control
   identity (automation_id + control_type), applies the same modal-dialog refusal and desktop
   input lock as the menu path, resolves the control with a deeper bounded walk (depth 14, 2048
   nodes - the record toggle sits deep inside the Animation Editor tree) and clicks once.
   `ReviewedUIExecutor` dispatches the action from the installed contract only.
2. Installer profiles `animation_record_on` (target_state 1) and `animation_record_off`
   (target_state 0) act on the measured CheckBox
   `ControlPanel.action_RecordAnimation` (title 녹화) with `scene_read` effects, precondition
   `animation_record_toggle_ready` (panel open and state opposite the target) and postcondition
   `animation_record_target_state_observed`.
3. LIVE SEQUENCE (deployment `96c5fdc6-6acb-4b30-98bf-e4bf277bf678`, candidate
   `artifacts/ui-advanced-probe-6-build-75c4768013`): `animation_editor_open` ->
   success/passed/applied (panel open, state 0); `animation_record_on` -> success/passed/applied
   (state 1); `animation_record_off` -> success/passed/applied (state 0); panel closed
   afterwards and the document untouched. Arming and disarming MD's recording is therefore a
   verified UI action now, which is the WP13 readback and control path that was missing.
4. Three incidents, all retired: the binding missed `kind`/`module`/`function` (executor KeyError),
   the worker envelope did not admit `reviewed_control`, and the record toggle was deeper than the
   catalog walk bound. Each unknown request was settled with the reviewed read-only workflow
   retirement adapter; the fixes are the binding keys, the worker allowlist plus modal refusal,
   and the deeper bounded walk.
5. Evidence: `artifacts/host-fixtures/advanced-ui-record-toggle-20260922.json` (journey, receipts,
   incidents, fixes) alongside the earlier `advanced-ui-profile-20260922.json`. Still unclaimed: the
   recording itself (`RunAnimationRecording` plus a cache observation needs an approved motion
   fixture) and canvas/pointer adapters. No push, merge, cutover or full suite.

## Recording lifecycle attempted live: no layer produced (2026-09-22)

Previous goal turn progress: the reviewed control-click action was qualified and the record
toggle could be armed and disarmed with verified state. This turn tried the full lifecycle on
the owned fixture.

1. New `scripts/live_recording_lifecycle_v3.py` checkpoints the owned original, imports the
   avatar+garment fixture, sets the frame range through the reviewed setters, opens the
   Animation Editor, arms the record toggle, runs a bounded `Simulate(3)`, disarms, then reads
   the animation layer ranges and the timeline before restoring both the checkpoint and the
   timeline.
2. MEASURED RESULT (deployment `f7474ab2-9496-4b5c-81dd-0a5a5133ecb0`, candidate
   `artifacts/animation-record-build-75c4768013`): every step settled (timeline setters, panel
   open, arm at state 1, `Simulate(3)` success/passed/applied, disarm at state 0) and the document
   plus timeline were restored - but NO animation layer was created: all layer ranges stayed at
   the documented `-FLT_MAX` sentinel and `GetTotalEndAnimationFrame` stayed `-inf`. Arming
   recording and simulating is therefore not the trigger MD needs on this fixture.
3. Control inventory limit: the Animation Editor ControlPanel exposes seven
   `CloUICommon::IconButton` controls and two `CloUICommon::IconButton` CheckBoxes with identical
   automation ids, control types and no titles or help text, so a play/stop control cannot be
   addressed by the current exact-identity selector. The record toggle itself stays uniquely
   addressable (`ControlPanel.action_RecordAnimation`).
4. Honest state: WP13's recording half stays blocked with two measured causes - no recording
   layer appears from arm+simulate, and the remaining UI controls are not uniquely
   addressable. The paths forward are an approved motion fixture (work order U07) or an
   index-based reviewed selector plus a reviewed identification of the play control.
5. Evidence: `artifacts/host-fixtures/recording-lifecycle-20260922.json` (sequence, receipts, layer
   and timeline readings, restore verification, control inventory finding). No push, merge,
   cutover or full suite.

## Consecutive curve vertices measured and the codec generalised (2026-09-22)

Previous goal turn progress: the recording lifecycle was attempted live (no layer from
arm+simulate) and the UI control-click action was qualified. This turn closed the last
measured gap of the WP10 curve codec, still with no external asset needed.

1. New `scripts/live_curve_multipoint_probe_v3.py`: creates a rectangle whose adjacent
   vertices carry the same type (two type-3, two type-2, three type-3), exports MD's own
   pattern JSON for each candidate, records the raw outline point types and positions and
   restores the checkpoint.
2. MEASURED (deployment `66aeaa01-85b1-4596-bbde-9064dc284a31`, candidate
   `artifacts/curve-multipoint-build-75c4768013`): one type-3 vertex stores one Bezier point
   and MD duplicates a neighbour to complete the pair; two adjacent type-3 vertices at (100,0)
   and (100,150) become the two control points of one cubic
   (Straight(0,0) -> Bezier(100,0) -> Bezier(100,150) -> Straight(0,150)); three adjacent type-3
   vertices produce four Bezier points (two cubics) with the closing vertex duplicated; each
   type-2 vertex stores one Polyline through-point, so a run of two keeps both points in the
   same line.
3. Codec generalised (`geometry/curve_codec.py`): `segments()` now collects whole Bezier runs
   between anchors, emits the measured cubic for a two-point run and a `bezier_run` carrying
   every control point plus `cubic_count` beyond that (no invented intermediate anchors),
   keeps one `polyline_through` per point and still fails closed on odd runs or a run that does not
   start after an anchor.
4. Tests: `tests/test_v3_curve_codec.py` plus `tests/test_v3_seam_json.py` - 9 passed against
   the recorded live exports for the single, pair and triple cases.
5. Evidence: `artifacts/host-fixtures/curve-multipoint-20260922.json`; the owned document was restored
   (patterns 0, original hash preserved). Still unclaimed: MD's own interpolation inside a
   multi-cubic run. No push, merge, cutover or full suite.

## WP15 offline acceptance cases recorded (2026-09-22)

Previous goal turn progress: the consecutive-vertex curve layout was measured and the codec generalised. This turn grew the evidence store with every offline acceptance case that has a dedicated test.

1. New `scripts/record_offline_case_evidence.py`: reads the acceptance catalog, refuses any case whose layer is not offline, runs that case dedicated test with pytest, keeps the raw output as an artifact, hashes the test file, and appends one signed record under the anchor deployment key at the catalog layer (offline_unit -> scripted, offline_integration -> host_observation).
2. 23 records appended in deployment `66aeaa01-85b1-4596-bbde-9064dc284a31` (profile sewing-multipoint-1, anchor request `61c4b007-f616-4641-89e8-1fcf20a61f38`): AC-014..AC-026, AC-040/041, AC-070/071/072/074, AC-075/076/077, AC-080. Each record carries the exact pytest command, the interpreter path, the summary line of the run and the hashed log.
3. Gate for that key: core_readonly 9/24, first_edit 15/66, static_export 3/11, pattern_sewing 0/8, simulation 4/8, animation 8/14, advanced_external 0/12 - all still `ready=false` because the remaining cases are md_fixture, consumer or windows_host and need live journeys.
4. Honest correction: the first 23 records were invalidated (invalidation record `1f2b552c-67fd-4130-b59b-b35547f0d085`) because their command string dropped the interpreter path and was not directly runnable; the corrected records were appended without rewriting the originals.
5. Evidence: `artifacts/host-fixtures/wp15-offline-cases-20260922.json` plus the per-case pytest logs under `artifacts/host-fixtures/wp15-offline-logs/`. No push, merge, cutover or full suite.

## WP15 second offline batch and a flaky claim test fixed (2026-09-22)

Previous goal turn progress: 23 offline acceptance cases were recorded from their dedicated tests. This turn mapped 26 more cases to the tests that already cover their behaviour and fixed the one test that could not be measured deterministically.

1. Recorded (same anchor key, `artifacts/host-fixtures/wp15-offline-cases-20260922-c.json`): AC-011, AC-028, AC-029, AC-035..AC-039, AC-042, AC-043, AC-045, AC-047..AC-050, AC-052..AC-054, AC-056, AC-059, AC-060, AC-062, AC-065..AC-067, AC-069. Each record keeps the pytest command, the interpreter path, the run summary and the hashed log.
2. Gate for the anchor key: core_readonly 10/24, first_edit 37/66, static_export 7/11, pattern_sewing 6/8, simulation 6/8, animation 8/14, advanced_external 5/12 - all still `ready=false` because the remaining cases are md_fixture, consumer or windows_host.
3. Scope discipline finding: the evidence key contains `source_scope`, so a batch recorded with a different scope string lands under a different key and shows as stale for the anchor key. The first pass did exactly that; those 12 records were re-recorded under the anchor scope and the duplicates were invalidated instead of edited.
4. Flaky test fixed: `tests/test_v3_external.py::test_common_prepared_claim_has_one_winner` mapped SQLite lock contention to a lost claim, so the assertion `sum(outcomes) == 1` intermittently saw 0 winners. It now retries contention a bounded number of times (200 attempts, 5 ms apart) and keeps the same one-winner assertion; 5/5 isolated runs pass and AC-048 is recorded from that test. Three more harness defects surfaced while mapping the batch and are fixed: `test_offline_hardening.py::server_function` only searched the module body although the server defines its tools inside a factory (now it walks the whole tree), and the two tests that extract `md_workflow_execute` and `_monitor_callback` injected stubs for the old closure variables; they now provide `context.bridge=None` (legacy path) and `STATE_ROOT` plus a path-taking secret loader. `tests/test_offline_hardening.py` passes 55/55 and the eight affected files pass 175/175, where the same command previously failed three tests.
5. Evidence: `artifacts/host-fixtures/wp15-offline-cases-20260922.json` (first batch), `artifacts/host-fixtures/wp15-offline-cases-20260922-b.json` (second batch output) and `artifacts/host-fixtures/wp15-offline-cases-20260922-c.json` (final anchor-key gate), with the per-case pytest logs under `artifacts/host-fixtures/wp15-offline-logs/`. No push, merge, cutover or full suite.

## WP15 third offline batch with multi-test cases (2026-09-22)

Previous goal turn progress: a second offline batch lifted the gate and fixed four test defects. This turn grouped several tests per acceptance case so that cases with more than one required behaviour can be recorded honestly.

1. Recorder change: `scripts/record_offline_case_evidence.py` now groups repeated `--case-test` pairs for the same case, runs every test for it, keeps one log per test and emits a single record whose assertions must all pass - so a case is never marked verified by a single convenient aspect.
2. Recorded (anchor key, `artifacts/host-fixtures/wp15-offline-cases-20260922-d.json`): AC-006, AC-009, AC-010, AC-030 (three tests: signature tampering, wrong-instance inbox, wrong queue config), AC-031 (two tests), AC-032 (three tests: unsafe Windows paths, dependency traversal, untrusted output path) and AC-087 (two tests).
3. Gate for the anchor key: core_readonly 14/24, first_edit 44/66, static_export 8/11, pattern_sewing 6/8, simulation 6/8, animation 8/14, advanced_external 6/12 - all still `ready=false`; the remaining cases in every profile are md_fixture, consumer or windows_host and need live journeys (or a Windows host observation).
4. The store now holds 56 valid records under one key, plus the invalidations that replaced the earlier scope-mismatched duplicates. No push, merge, cutover or full suite.

## WP10 whole-child inventory answered (2026-09-22)

Previous goal turn progress: the third offline evidence batch lifted the gate. This turn closed the last open WP10 question with a read-only live comparison.

1. New `scripts/live_child_inventory_probe_v3.py`: checkpoints the owned original, imports the owned fixture that already contains an internal shape, reads `GetPatternInformation` and `GetPatternInputInformation` for both patterns, exports MD's own pattern JSON for the same state and restores both the document and the file hash.
2. MEASURED (deployment `66aeaa01-85b1-4596-bbde-9064dc284a31`, journey `child-inventory-f535630c-ded6-44c7-b22f-848780cee4a6`): the native children shape count is 3 while only two child entries are returned (InnerShape with 2 lines, then Base Line with 4 lines) - one higher than the entries, matching the earlier base-only state where the count was 2 with a single entry. The returned order is not stable (InnerShape first), and MD's export lists the same populated children as two internal groups (2 and 4 lines) with four ShapeInfo outline edges.
3. Rule and residual: the count cannot prove completeness, the extra counted child is never returned, and an empty child cannot be distinguished from an absent one; observers must enumerate the returned entries and resolve child identity by geometry, which `internal_shape_geometry_delta` (coordinate-matched lengths, observed_child_index 2) and `seam_inventory_v1` already do.
4. Evidence: `artifacts/host-fixtures/child-inventory-20260922.json` (native summaries, export summary, rule and residual) plus the earlier internal-shape journeys. Document restored (patterns 0, original hash preserved). No push, merge, cutover or full suite.

## WP15 windows_host evidence and one unified gate scope (2026-09-22)

Previous goal turn progress: the third offline batch and the WP10 child-inventory answer. This turn opened the windows_host layer and consolidated the deployment onto a single evidence scope.

1. New `scripts/record_windows_host_evidence.py` with five real host checks, none of which touches the open document: the bundle verifies from the installed snapshot outside the checkout (AC-008), the sidecar anchor is authoritative and an environment override needs explicit opt-in, a conflicting override is refused and a matching one is accepted (AC-012), the configured shared codec digest equals the bundle codec bytes and the manifest digest equals the deployment bundle id (AC-013), a real directory junction that leaves the approved root is refused with PATH_REPARSE_ESCAPE (AC-033), and a UI worker started with a 0.05 s budget reports UI_WORKER_TIMEOUT with delivery_uncertain true instead of success (AC-044).
2. Scope consolidation: the key contains `source_scope`, so the earlier batches (which used two different scope strings) produced two keys. Every case was re-measured under one unified scope for this deployment (offline batches plus host checks) and the old records were invalidated rather than edited. The store now holds 61 valid records under one key across three layers (offline_unit, offline_integration, windows_host).
3. Gate for that key: core_readonly 17/24, first_edit 49/66, static_export 9/11, pattern_sewing 6/8, simulation 6/8, animation 8/14, advanced_external 6/12 - all still `ready=false`; 27 cases remain and all of them need a live MD journey (md_fixture/consumer) or a host observation that only a real MD UI session can produce (AC-085/AC-086-style dialogs and cache states).
4. Evidence: `artifacts/host-fixtures/wp15-windows-host-20260922.json` (host checks) and `artifacts/host-fixtures/wp15-gate-20260922-unified.json` (single-key gate), with the per-case logs under `artifacts/host-fixtures/wp15-offline-logs/`. No push, merge, cutover or full suite.

## Completion audit derived from current artifacts (2026-09-22)

Previous goal turn progress: the windows_host layer was opened and the deployment gate unified onto one scope. This turn produced `docs/COMPLETION_AUDIT_20260922.md`: every row was re-derived from the work-order package, the current source tree, the three evidence keys, the 76 recorded journeys and a fresh test run instead of restating earlier claims.

1. Per-WP table with the design requirement, the implementing entry symbols, the verifying evidence and the remaining blocker; three WPs are partial (WP11 fitting/collision, WP13 recording/cache, WP14 canvas/dialog) and the other thirteen are implemented and verified to the recorded evidence ceiling.
2. Evidence inventory: sewing-multipoint-1 (61 records over offline_unit/offline_integration/windows_host), sewing-recipe-4 (5 records over package/md_fixture/consumer) and usd-consumer-1 (2 records over md_fixture/consumer) - 68 valid records in total, no profile `ready=true`.
3. Symbol mapping: the design names eight entry symbols that exist under other names or are inlined `open_project`->`compile_open_project`, `build_operation_context`->`policy.OperationContext`, `enforce_special_adapter`->`signature adapter checks`, `run_step`->`run_step_chunks`, `confirm_readback`-> runner inline readback`, `commit_workflow`->`transactions_v3.commit`, `rollback_install`->`rollback_shadow`.
4. Fresh verification inside the audit: 15 offline acceptance test files run again, `261 passed`.
5. No push, merge, cutover, external transmission or full suite; the receipt keeps implementation and assurance separate.

## Contract-level cases AC-004/007/046 recorded (2026-09-22)

Previous goal turn progress: the completion audit was derived from current artifacts. This turn turned three remaining offline cases into real tests and recorded them.

1. New `tests/test_work_order_contract_cases.py` with three cases: AC-004 imports engine/server/bootstrap in an isolated subprocess with a different HOME and state root and proves no file is created (side effect 0), AC-007 shows the offline runtime reports `LIVE_RUNTIME_UNAVAILABLE` for UI/dispatcher/launch and exposes no scripted fallback, and AC-046 resolves the single running MD instance from `pid=None` and matches the explicit pid (process-level identity: pid, exe, create_time - the plugin session identity comes later).
2. All three recorded as signed evidence under the unified key (commands, pytest summary, hashed logs), lifting the gate to core_readonly 19/24, first_edit 52/66, static_export 9/11, pattern_sewing 6/8, simulation 6/8, animation 8/14, advanced_external 7/12 - still `ready=false` with 24 cases left, all md_fixture/consumer or UI-session host observations.
3. The completion audit was regenerated from the refreshed inventories: 3 keys / 71 valid records, 76 journeys (41 terminal, 36 preserved), and the audit test command now covers 16 files with `264 passed`.
4. Evidence: `artifacts/host-fixtures/wp15-offline-cases-20260922-e.json`, refreshed `wp15-gate-20260922-unified.json` / `evidence-inventory-20260922.json` / `audit-test-run-20260922.json`, and the regenerated `docs/COMPLETION_AUDIT_20260922.md`. No push, merge, cutover or full suite.

## core_readonly promoted to ready=true (2026-09-22)

Previous goal turn progress: contract-level cases AC-004/007/046 were recorded. This turn closed the remaining core_readonly cases and promoted the first profile in this work order.

1. New `scripts/record_package_case_evidence.py` records the package layer: AC-001 (head equals the base commit), AC-002 (dirty worktree preserved) and AC-003 (prior receipt preserved, counts not folded).
2. `tests/test_work_order_contract_cases.py` now also measures that importing engine/server/bootstrap and constructing an offline runtime starts no worker thread, so one test covers AC-004 and AC-005; AC-055 is covered by the topology-epoch test and AC-085 by a new bounded-selector host check in `scripts/record_windows_host_evidence.py` (an unresolvable reviewed menu path fails closed with `UI_TARGET_NOT_FOUND`, no click attempted, bounded walk).
3. RESULT: the unified key now holds 70 valid records and `core_readonly` is `ready=true` at 24/24 - the first promoted support profile of this work order. first_edit 58/66, static_export 9/11, pattern_sewing 6/8, simulation 6/8, animation 8/14, advanced_external 8/12 stay `ready=false` with 18 cases left, all md_fixture/consumer or UI-session host observations.
4. The completion audit was regenerated: 3 keys / 77 valid records, 16 test files / `264 passed`, the promotion marked per key, and the AC-085 evidence limit (bounded re-search observed, DPI cause not reproduced) stated in the record.
5. Evidence: `artifacts/host-fixtures/wp15-package-cases-20260922.json`, `wp15-offline-cases-20260922-f.json`, `wp15-windows-host-20260922.json`, refreshed `wp15-gate-20260922-unified.json` / `evidence-inventory-20260922.json`, and the regenerated audit. No push, merge, cutover or full suite.

## Offline cases AC-034/AC-058 and one shared evidence scope default (2026-09-22)

Previous goal turn progress: core_readonly was promoted to ready=true. This turn closed two more offline cases and removed a tooling footgun.

1. AC-034 (문서 교체 → 공통 가드) is measured by the external-wiring test that blocks a changed destination and a project switch through the shared preparation guard; AC-058 (체크포인트 실패 → 변경 0) is measured by two tests: a checkpoint targeting an existing file is refused before any native call, and a checkpoint that fails after the file write is reported as unknown rather than as "no change".
2. Tooling fix: the evidence key contains `source_scope`, and the three recorders used to carry three different defaults, which twice split the same deployment into two keys and forced re-recording. All three now import `marvd_mcp.evidence.DEFAULT_SOURCE_SCOPE` (one place to change when a new scope is started).
3. Gate for the unified key: core_readonly 24/24 `ready=true`, first_edit 60/66, static_export 9/11, pattern_sewing 6/8, simulation 6/8, animation 8/14, advanced_external 8/12 - the remaining 16 cases are md_fixture/consumer or UI-session host observations.
4. Evidence: `artifacts/host-fixtures/wp15-offline-cases-20260922-g.json`, refreshed gate/inventory/audit context JSONs and the regenerated `docs/COMPLETION_AUDIT_20260922.md` (3 keys / 79 records, 16 files / 264 passed). No push, merge, cutover or full suite.

## Evidence identity correction, AC-084 and a live ZPRJ open (2026-09-22)

Previous goal turn progress: the unified key held 72 valid records with `core_readonly` promoted. This turn fixed why no md_fixture record could reach that gate and recorded two more cases.

1. Root cause measured on the live journal: one deployment issues a separate `contract_sha256` per capability (12 distinct digests over 100 requests) and `instance_generation` is the session nonce, yet both were compared as evidence identity - so md_fixture evidence for any non-anchor capability landed in its own key (0 md_fixture records under the anchor key). `marvd_mcp.evidence.identity_digest` now compares the deployment identity (repo, server/plugin bundle, config, dependency, build, Python, fixture, scope) and leaves the two binding fields checked per record against its own request/receipt. Gate recomputation over the unchanged store reproduced every earlier value.
2. AC-084 (`tests/test_v3_desktop_input_lock.py`, offline_integration): three real child processes run against the production `ui_worker.desktop_input_lock` seam - two instances serialise with no overlap and no click outside the holder interval, the child whose timeout expires performs no click, and a private-lock negative control is detected as interleaved.
3. AC-027 (`scripts/live_project_open_v3.py`, md_fixture): the owned `avatar-pattern-fixture.zprj` (9d9a8595...) was opened through `compile_open_project` - the native `api.import_api.ImportZprjW` with a typed `ImportZPRJOption`, never the ImportFile dialog - and the native readback reported 2 patterns, 2 fabrics and 1 avatar, with the original restored (patterns 0, avatars 0, file hash preserved).
4. Gate for the unified key: core_readonly 24/24 `ready=true`, first_edit 62/66, static_export 9/11, pattern_sewing 6/8, simulation 6/8, animation 8/14, advanced_external 9/12 - 14 cases remain (md_fixture journeys, two consumer sessions, one Windows-host modal).
5. Evidence: `artifacts/host-fixtures/wp15-live-open-20260922.json`, `project-open-856c67a8-7f90-4ed8-b296-6b636e808765/`, `wp15-offline-cases-20260922-h.json`, refreshed gate/inventory/audit context JSONs, `audit-test-run-20260922.json` (20 files / 385 passed) and the regenerated `docs/COMPLETION_AUDIT_20260922.md` (6 keys / 186 records, 74 current). Live probes must run from a build matching the installed bundle until a shadow install; no push, merge, cutover or full suite.

## WP14B reviewed canvas gesture path (2026-09-22)

Previous goal turn progress: evidence identity was corrected and AC-084/AC-027 were recorded. This turn implemented the reviewed canvas gesture path through the bounded worker.

1. `src/marvd_mcp/ui_worker.py`: `reviewed_pointer` action, `validate_reviewed_pointer_gesture`, pure `map_pointer_point`, `UIWorkerClient.invoke_reviewed_pointer`, and child execution inside the per-user desktop input lock with focus/process/window-generation re-checks, modal refusal and a `pointer_observation` receipt (client rectangle, mapped coordinates, declared conditions). A delivered gesture still reports `action_verified=false`.
2. `src/marvd_mcp/advanced_runtime.py`: pointer profiles are accepted only when the selector is exactly the declared viewport/zoom/tool-mode/target conditions, the float arguments are exactly x/y/end_x/end_y and the constants are limited to button/duration; `pointer_gesture` builds the gesture from the installed contract and re-validates it through the worker validator.
3. `src/marvd_mcp/adapters/advanced.py`: the rule that pixels, selectors or screenshots alone are never action evidence moved into `semantic_measurement_covers_target` and is now covered by tests.
4. Tests: new `tests/test_v3_reviewed_pointer.py` (43 cases). Audit scope is 21 files / 429 passed in 9.81s; the canvas route stays host-unqualified until an installed profile and semantic observer declare it. No push, merge, cutover or full suite.
