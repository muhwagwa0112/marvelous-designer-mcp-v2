# MarvD MCP — Guarded MCP Server for Marvelous Designer 2026

<p align="center">
  <strong>If MarvD MCP saves you time, consider supporting its continued development, testing, and maintenance.</strong>
</p>

<p align="center">
  <a href="https://ko-fi.com/muhwagwa0112">
    <img src="docs/assets/kofi-support-red.png"
         alt="Support Muhwagwa0112 on Ko-fi"
         width="420">
  </a>
</p>

A guarded, non-blocking [Model Context Protocol (MCP)](https://modelcontextprotocol.io/) server and resident plug-in dispatcher for **Marvelous Designer 2026 (`2026.1.263.59265`)** on Windows.

MarvD MCP exposes Marvelous Designer's native Python SDK (`pattern_api`, `fabric_api`, `import_api`, `export_api`, `utility_api`, `rest_api`) behind strict modal-dialog hazard guards, pre/post readback verification, durable broker jobs, automatic `.zprj` safety checkpoints, and verified physical calibrations.

## Highlights (Live-Verified on MD `2026.1.263.59265`)

| Area | Coverage & Verified Behavior |
|---|---|
| **Full SDK Authoring Coverage** | **648 / 648** compiled WP-2..WP-9 bindings (`478` unique `.263` SDK functions) bridged with authoring return contracts and readback verification (`0` `RETURN_CONTRACT_UNAVAILABLE`). |
| **2D Patterns & Topology** | Straight & Bezier/Curve patterns, unfold, mirror, clone, internal lines/cuts, morphing, area/bounding-box inspection, and semantic pattern binding (`create_semantic_pattern`, `observe_pattern_binding`). |
| **Sewing, Topstitch & Hardware** | Full & partial seamlines (`AddSeamlinePairGroupPartial`, `CPX 1.5` readback), seamtaping, topstitching, button/buttonhole placement & fastening, zippers, trims, and face-mapped graphics (`MD2026.1.263`). |
| **Fabrics, PBR & Physics** | `.zfab` loading, nested `ApiTypes` PBR properties (color, metalness, roughness, opacity, normal/displacement), particle distance, solidify, wind controller, and deterministic CPU `[0, 0]` adaptive draping (`0.0 mm` split-call continuity). |
| **Visual Feedback & Media** | Multi-view 3D snapshots (`ExportStdViewImage`, `ExportSnapshot3DW`), 2D pattern canvas (`ExportSnapshot2D`), **non-modal native 1-arg 360° turntable (`ExportTurntableImages(count)`)**, animation MP4 video (`ExportAnimationVideoW`), and edition-aware raytrace diagnostics (`VISUAL_RAYTRACE_UNAVAILABLE_IN_EDITION` + opt-in snapshot fallback). |
| **Semantic Grainline & Avatar Arrangement** | Physically calibrated on MD `2026.1.263.59265`: UV least-squares grainline basis (`<= 5e-6 deg` error) + 10 core 3D OBJ landmark frames each for `FV2.1_Mia.avt` and `MV2.1_Luka.avt`, verified live end-to-end (`set_semantic_grainline`, `observe_semantic_arrangement`, `arrange_semantic_pattern`). |
| **Mesh, UV/UDIM & Production Export** | Quad/Triangle topology switching, UDIM packing & PBR texture baking (`BakeUVTextureW`), `.zprj` / `.zpac` / `.obj` / `.fbx` / `.abc` / `.usd` export with `md_usd_normalize_normals` and `md_animation_cache_inspect`. |
| **Safety & Durability** | Pre-dispatch modal-dialog blocking (`modal_hazards.py`), nested `{"$type","fields"}` DTO validation, automatic `.zprj` checkpoints, one-time confirmation tokens for destructive ops, and disconnect-resilient broker jobs (`md_job_get` / `md_job_cancel` / `md_job_find`). |

> [!NOTE]
> **Implementation Blueprint & Benchmarks:**
> - [Master Implementation Plan (`WP-0`–`WP-10` + Remaining-Boundary Closeout)](docs/MASTER_IMPLEMENTATION_PLAN.md)
> - [Machine-Readable Task Graph (`MASTER_TASKS.json`)](docs/MASTER_TASKS.json)
> - Full garment benchmark suite (`BM-1`..`BM-4`): `scripts/run_full_garment_benchmarks_263.py`

## Quick Start

### Requirements
- Windows 10/11 with **Marvelous Designer 2026** (`2026.1.263.59265`) installed
- Python `3.11` or `3.12` (`uv` recommended)

### Install & Register Plug-in
```powershell
git clone https://github.com/muhwagwa0112/marvelous-designer-mcp-v2.git
cd marvelous-designer-mcp-v2
uv sync --extra dev
uv run python -m marvd_mcp.install --authoring --name marvd --replace-existing
```

### Run the MCP Server
```powershell
uv run python -m marvd_mcp --runtime authoring
```

### Verify Offline Quality Gates
```powershell
uv run ruff check .
uv run pytest -q
uv run python scripts/run_full_garment_benchmarks_263.py --mock-verify --output-root "$env:TEMP\marvd-bench"
```

---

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

### Durable authoring and runtime requirements

Ordinary mutation now requires a matching resident dispatcher advertising
`mutation_ownership_contract=authoring_v1`. Update both the server and MD plug-in;
an older plug-in is refused before mutation. Installed v3/v4 fixture profiles
retain their existing authority. The v3 GarmentSpec parent uses a separate signed
ordinary-document grant; it never borrows fixture authority. The v4 ordinary
GarmentSpec grant is currently unavailable.
UI mutation also requires an ownership adapter and is currently unavailable.

`md_api_batch(as_job=True, intent_id="<stable ID>")` and `md_simulation_run`
submit to the existing broker. The acknowledgement contains `backend="broker"`,
`job_id`, `intent_id`, `payload_sha256`, `state_root`, and
`survives_disconnect=true`. Keep that locator. Poll `md_job_get` with the backend
and root, cancel with `md_job_cancel`, and read the complete original result from
`md://jobs/{job_id}/result`. After a lost acknowledgement use `md_job_find` with
the original intent and payload hash. Status/find never resume native execution;
the broker reconciles authenticated receipts and schedules only confirmed work.
An unknown request is retained without replay. Checkpoints and changes share
one owner, including across bounded native slices.

Installed multi-stage authoring code can use immutable `stage_ids` and
`{"$stage_ref":{"stage_id":"create.front","path":[]}}` arguments. Only a
confirmed direct native result from a prior stage can supply the value. The
broker and MD independently resolve it from the same settled journal and compare
the concrete operation with JSON types preserved. Batch/simulation progress,
unconfirmed returns, caller carry, and dynamic file destinations cannot supply
these references. Staged plans require
`stage_reference_contract=prior_stage_json_v1` before their first mutation;
older dispatchers cannot create a partial prefix and then fail on a reference.

`md_garment_prepare(spec)` validates `GarmentSpecV1` and saves a signed immutable
plan, its lowered native operations, and observed document/runtime scope. The
ordinary runtime installs its broker factory and observes native capabilities
and explicit avatar names without borrowing fixture authority. Run checks the
retained scope and immutable operations again before submitting one parent job;
an existing intent is observed before rediscovering the current MD document.
Presence and callable return contracts remain separate from effect verification.
Declared material/texture files are hashed before cached observations are reused;
a missing or replaced source blocks preparation for execution. Matching source
bytes establish input identity, without certifying native material properties.
The read-only `observe_material_inventory` prerequisite retains the entire native
fabric catalog, including unused entries and duplicate names, the existing
`GetFabricInfo` property projection, and raw pattern assignment indices. Signed
document-scoped observations enter preparation fingerprints; a changed native
material state requires preparation again before submission. Fresh acquisition
receipts are retained separately so unchanged state keeps the same immutable plan.
This observation does not qualify material assignment or preservation: source
asset equivalence, current colorway, face mapping, hidden physics and texture
identity remain explicit blockers. It never mutates or reimports fabrics.
Preservation, avatar landmarks/rest capture, curved/internal/partial sewing,
materials, adaptive simulation/quality and delivery phases still require real ordinary host adapters;
the full plan is refused before submission when any requested route is absent.
`md_garment_status` observes an accepted broker job. Planning a garment does not
certify that the current host can execute it.

Prepare also accepts an explicit `prepare_version: 1` envelope containing
`design`, `profile_id`, `goals`, and optional `draft_id`, `panel_details`,
`seam_details`, and `budget`. The original strict `GarmentSpecV1` input remains
supported. A stored physical-mm pattern draft can supply panel geometry; an
unscaled draft still needs actual dimensions. Local assets are hashed by the
resolver. The source-owned `editable_static_v1` profile derives fit limits from
the supplied target dimensions and tolerances, and zero-intersection limits from
an explicit collision-free goal. It supplies no guessed material/strain limits.
Required metrics without grounded limits return `needs_profile`. Resource ceilings
are policy limits, not duration estimates. Resolved quality, outputs, and budgets
are frozen in the signed plan. Blockers include `target`, `reason_code`,
`resolution_owner`, `next_action`, and `blocking_phase`, distinguishing missing
implementation from missing user design decisions or assets.
Preparation exceptions retain their specific source reason in these actions while
keeping the existing top-level failure response. Missing build calibration belongs
to implementation; a mismatched source/server pair belongs to supported bootstrap.

`execution_scope` defaults to `{"mode": "existing_document"}` and retains selective
preservation requirements. Explicit `{"mode": "owned_project"}` requires observed
ownership of a separate MD process/document and output roots that do not overlap
the protected original. An optional absolute `output_root` must match those
observations. Input fields cannot assert ownership. Full owned-project restoration
and selective preservation have separate capabilities. A save/reopen acknowledgement
does not verify either: owned restoration requires actual semantic/3D roundtrip
readback, fresh target/rest bindings, and a journaled one-use same-lifecycle reopen.
Unknown restoration stays observe-only. No complete full-scene source or dedicated
process supplier is installed by default. Product-supported absence, observed
absence, and unobserved material/physics state remain distinct.

`execution_scope.mode="generated_candidate"` is a separate disposable lifecycle.
The native parent requires an approved batch action, an actually owned fresh
process/document, protected original roots and a genuine initial ZPRJ save with
its observed document-generation transition. It then uses the existing recipe,
rest, simulation, measurement and export phases. This mode does not remove
existing-document preservation errors or establish full owned-project restore.
A settled child reports `generated_candidate_only`; it cannot report final
editable delivery by itself.

`NativeGarmentAuthoringFactory.advance_generated_batch` is the internal batch
entry for a source-installed route. Its signed approved manifest freezes candidate
specs, selection policy, output requirements, deadline and cumulative native-call
reservations. SQLite binds each reserved action and child queue insertion in one
transaction. Repeated advances observe the same actions; unknown work retains
its reservation. Before acquiring a new candidate worker, the same transaction
requires room for generation, both retirements, fresh verifier acquisition and
final verification. The first candidate with fully verified final delivery wins.
Generating-worker retirement, fresh verifier acquisition, exact-project semantic
reopening and requested consumer comparisons remain mandatory. Their actual
acquisition and semantic/delivery sources are not installed by default, so batch
preflight reports the missing source before reserving or dispatching an action.
The disposition implementation requires an approved lifecycle policy, the actual
acquisition and native terminal journals, and the loaded immutable runtime's
fence implementation. Broker revocation and a separate runtime database fence
precede termination on the same held Windows process handle used to verify its
creation time, executable and owner. Unknown native requests retain their original
outcome, writer and reservations; disposal excludes their candidate artifacts.
No uncertain external/consumer operation is treated as disposable scene work. JSON fields,
an artifact hash or a signed coordinator record cannot supply these observations.

The queued `domain.garment.generated_finalize` parent binds its actual broker job,
native-call budget and writer to the selected project and fresh verifier's retained
runtime source. It copies the authenticated selected ZPRJ into the verifier root
and consumes an exact one-use import intent before checking the correlated path
and document-generation transition. An installed same-session semantic source is
required before that import. Submission freezes the exact requested output
profile, compiled operations, native binding digests, staging destinations and
finite semantic reads in the durable child. Export borrows the same parent
writer and native budget after the original reopen record and current document
are checked. Signed parent updates retain export and consumer entry before
effects; an unresolved entry is observation-only. Terminal projection rereads
the original native receipts, manifests, artifact bytes and installed semantic
reader before producing final delivery evidence. Missing formats, quality
observations or consumer settlement cannot become a successful delivery.
When all original native, export and consumer records are settled, resume can
finish missing delivery manifests and the parent/child terminal saves without
calling the SDK or consumer again. A parent-first save interrupted before the
child update is recoverable from its signed recovery marker; unresolved native
or external effects remain observation-only.

`create_v3_runtime` rebuilds `generated_finalizer_sources_v1` from installed
`generated_finalizer` domain profiles on each invocation. A profile selects a
code-installed `GeneratedFinalizerObservationSource` by `source_id`, with
`kind="generated_finalizer_v1"`, the exact `output_profile`, `export_profiles`
(format to installed export profile ID), and `output_root`. The provider must
implement SDK-free preflight and finite getter planning, actual collection,
quality/consumer adapters and a reader that reauthenticates the original records
without SDK or consumer replay. No complete provider is installed for the current
MD build. Missing providers produce a retained non-executable source-unavailable
plan and failure evidence, allowing orderly worker retirement; an empty output
plan never satisfies requested formats.

Queued/running finalizer children are pending observations. A retained ABANDON
action is observed before its excluded generation/finalizer child is revisited;
only authenticated process exit, fencing, revocation and artifact exclusion
permit the next approved candidate. Resume creates no new disposal permit and
does not resubmit termination or the original native/consumer operation.

With the wheel installed, use `marvd-mcp-batch` to resume a previously approved
run from the deployment that owns its journal. Pass its original run and profile
IDs. Use `--max-wait-seconds 0` for a single advancement without waiting for a
running child.

```powershell
marvd-mcp-batch --deployment C:/MD/worker/deployment.json --run-id <run-uuid> --profile-id <profile-id> --allow-local-edits
```

The installed `create_semantic_pattern` workflow accepts one named straight outer
contour, proves a fresh native index before naming it, and reads back its actual
geometry and edge addresses. `observe_pattern_binding` can refresh those semantic
addresses after other creation stages. Both require the exact measured executable,
build, Python ABI and native getter contracts. The creator result is consumed with
`path=["pattern_index"]`; a missing or uncertain receipt cannot supply an index.
These routes do not qualify curved/internal geometry, sewing or a complete garment.

Installed build qualifications are selected by exact executable hash, MD build,
Python ABI, API signatures, and paired dispatcher/source versions in
`shared/build_qualification.py`. Historical `.149` records do not qualify `.237`.
Unit, angle, arrangement and seam-inventory qualifications are independent;
build calibration never substitutes for current target/landmark observations.
The installer checks server/dispatcher helper bytes before writing, and immutable
v3 bundles include the source registry. This pairing does not deploy or qualify a
complete ordinary garment route by itself.
Recipe unit discovery uses this registry too; newly qualified builds require the
actual manifest's matching API signatures and source pair. Historical v1 geometry
evidence retains its original projection.

The MD 2026.1.263.59265 calibration was measured on Windows with embedded
CPython 3.11. Its straight-edge unit readings came from five native 2D edges.
The joint garment/avatar OBJ profile uses 22 measured landmark distances and
five UV corners identified in the UV Editor. The installed loader reads
`shared/installed_physical_calibration.json` from the verified bundle. Each
measurement profile requires its recorded runtime fingerprint and export
options. After a plugin update, check the reported qualification before using
exported coordinates as physical measurements.

`arrange_semantic_pattern` applies only source-qualified landmark-local metadata
that the native integer position/orientation controls can represent. It checks
the semantic panel, avatar and arrangement catalogue before and after setting,
reserving the full readback tail before the first setter. Its result describes
metadata readback; actual 3D placement and the separate strengthen state remain
separate postconditions. For MD `2026.1.263.59265`, 10 core 3D OBJ landmark
frames each for `FV2.1_Mia.avt` (`Mara_09_eye_Joint`) and `MV2.1_Luka.avt`
(`MV2_Thomas_1_eye_Joint`) are installed in `shared/installed_physical_calibration.json`
and live-verified against MD `.263`'s 6-field `GetArrangementOfPattern` schema.

`semantic_sew` re-observes two logical edge bindings and the complete exported
native seam inventory (`CPX 1.5` / `99.5`) before and after a single full-edge sew.
Reusing an identical existing relation requires an explicit duplicate policy and
performs no additional sew. Its measured route covers straight outer edges only,
with declared capacities checked before creation. Missing ratios remain unknown;
partial intervals are refused without matching native effect evidence.

`set_semantic_grainline` accepts a semantic binding and a pattern-space vector.
It re-observes the target, sets once, then verifies the native angle (`mod 360`)
and target geometry. Vector conversion requires independent zero-axis,
positive-rotation and period evidence bound to the exact executable, build, ABI
and signatures. For MD `2026.1.263.59265`, the measured UV-vs-pattern angle basis
(`zero_axis=[0.0, 1.0]`, `counterclockwise`, `360°`) is installed in
`shared/installed_physical_calibration.json` and live-verified.

Garment native-call limits are carried through the immutable stage results,
including the initial checkpoint. The dispatcher counts actual API entries,
admission reads, nested helper reads and final fingerprint reads. A mutation's
mandatory readback tail must fit before that mutation enters native code.
Preparation discovery is outside this execution budget; old dispatchers without
the explicit accounting contract cannot qualify a garment plan for execution.
After acceptance, each broker revalidation is an immutable `authoring_context`
admission stage in that same journal and budget. It must settle before the next
operation; a missing acknowledgement cannot trigger replay. Reserved budget
references use authenticated control metadata, preserving raw API return values
while keeping export paths and options fixed in the approved plan.

For the v3/v4 `NativeSession` route, a concrete `native_job_budget` context
must start before the accepted parent's first inspection or checkpoint. Each
signed request carries the remaining allowance; the native dispatcher caps SDK
entries for that request, and a durable server ledger accumulates its signed
usage under the original parent job and immutable limit. This includes nested
readbacks and SDK option construction. An unresolved dispatch freezes that
parent's budget; observing its late receipt does not authorize another dispatch.
Reattaching after unbudgeted accepted work, substituting a child job, or supplying
a counter-shaped callback cannot establish this contract. Older installed
dispatchers without the authenticated accounting contract remain unavailable.
The manifest lists supported mandatory-tail adapters. Budgeted callback
contracts, mutating workflows other than save/checkpoint, and mutations without
a concrete readback bound are refused before SDK work. Read-only Qt retopology
inspection is supported; its apply/convert routes remain unavailable with this
budget contract. These are SDK-entry counts, not physical effect qualification.
Internal-shape creation reserves its existing geometry readback and metadata
getter before mutation; optional native DTO properties are counted only when
their complete observed-size allowance fits. Absolute point moves reserve their
existing full readback according to the observed pattern count. Neither bound
qualifies a new build, native child addressing, or complete garment preservation.
The v3 runtime registers `NativeGarmentAuthoringFactory` and connects prepare,
the signed plan and approval, broker admission, and one parent-owned execution.
Installed Python routes supply qualified environment, phase, measurement and
delivery adapters; a GarmentSpec or JSON profile cannot install those callbacks.
The default native route registry is empty, so this registration alone does not
make the connected MD build executable. The legacy ordinary lowering route remains
available under its own prerequisites.

Native parent stages save their immutable operation and every signed request
before publication, including nested admission reads. Confirmed duplicate calls
return the authenticated original projection. Interrupted or unknown stages stay
observe-only even after a late receipt. The parent's call and time limits begin
before its first accepted inspection and checkpoint and survive reconnection;
they do not reset at each garment phase. A native call already in progress cannot
be forcibly interrupted by this budget, and an uncertain timeout is not a known
zero-effect failure. Native confirmation binds the observed document generation
using `native_document_generation_v1`; this does not establish a physical mesh
epoch or detect every same-path external edit.
Authenticated OBJ acquisitions additionally carry `garment_artifact_sample_v2`:
managed document instance, managed correspondence generation, a fresh acquisition
UUID, signed export references, profile and artifact hashes. Separate exports
remain separate samples even when their bytes match. These identities explicitly
leave native atomic capture, physical revision and live repair unqualified.
The measurement v2 route can evaluate qualified serialized garment geometry
without inventing native document/mesh epochs; separately exported garment/avatar
collision remains unknown. Its quality results state
`claim_scope: serialized_artifact_geometry` and `live_repair_authority: false`.

The installed UV-rest adapter preserves the OBJ's independent `v/vt/vn` face-corner
indices. It requires a qualified UV-to-native-mm transform, fresh native contours,
full nonoverlapping coverage, and independently observed grainline. UV axes do not
supply grainline. Fixed material-space points are mapped barycentrically into each
fresh mesh, so remeshing can preserve a material comparison only after renewed
source qualification. Every material sample is retained; bounded spatial lookup
refuses excessive or ambiguous work. This route does not supply seam relations,
atomic garment/avatar capture, or live repair authority. No current-host UV/3D
calibration is installed by this implementation.
Dense straight boundaries retain every original OBJ texture index and native
boundary sample. Simplification identifies contiguous straight spans; the chosen
transform still checks the original samples in both directions and checks full
triangle coverage. Symmetric fits need independent anchors or a source-installed
linear rule bound to the exact build and measurement profiles. An arbitrary
first fit cannot select the material frame.

The internal ordinary calibration entry is
`calibration_resume.resume_calibration(engine, run_path=..., spec=...)`.
Its frozen spec contains `run_id`, `launch_attempt_id`, `output_root` and
`filename`; `specimen_probe="asymmetric_2d_v1"` selects the fixed five-point
specimen instead of the rectangle. The specimen reserves eleven SDK calls
before entry. The durable run file must be outside the new artifact root.
Each call advances one stage or observes its existing intent. Confirmation
tokens use the `host`, `rectangle` and `export` keys, including for an asymmetric
specimen, and are never stored in that file. Export fields must be explicit and
match an authenticated typed-options observation. Expiry prevents new work;
it does not hide already authenticated results or renew authority.
That read also captures the actual `ExportOBJW` signature and resolves its return
contract. A fresh export lease requires the authenticated supported artifact-set
contract; missing or unsupported metadata stops before consuming that lease.
Preparation validates all explicit option values before freezing them. Set every
available animation, ZIP and colorway export flag to `False` for the fixed single
OBJ; observed defaults are field observations, not a valid export policy. An older
invalid preparation may be corrected only before any export lease or submission
exists, retaining the rejected values and the same intent. Valid frozen values and
leased or submitted requests remain immutable.
Ordinary API dispatch decodes approved `$codec:native` DTOs through the existing
native codec, bound to the actual `ApiTypes` class descriptors. Constructors and
property assignments count against the same native allowance, with the final
readback reserved before export. Pattern probes retain their 64-call ceiling;
new raw-export leases have a separate bounded 128-call allowance. For the observed
38-field option shape, admission, DTO construction, export and fingerprints need
75 actual entries. Existing leases and unknown exports retain their original
approved limits and never acquire a replacement intent automatically.
Direct exports retain the serialized native return before artifact inspection.
The dispatcher and server authenticate the same absolute primary path, allowing
Windows separator differences while preserving exact case, approved roots and
the existing reparse, file identity and digest checks. Inspection failure still
leaves the export unknown; it does not authorize a replay or adopt its files.

Old-dispatcher recovery uses only an original, signed
`Unknown workflow: authoring_context` response. The resident broker must attest
the matching grant-admission implementation before the single bounded menu
delivery. A durable activation marker blocks grants until the new signed source
is observed. An uncertain click remains observation-only across restarts.
`install_authoring` checks the entire selected native/server shared-module
inventory before writing configuration; replacing only the registry is
insufficient. An old resident broker requires an orderly restart before recovery.
MD installations without Python Qt bindings also need an existing immutable
binding-only bundle: pass `--qt-bundle <v3-bundle-directory>` and
`--qt-bundle-id <canonical-manifest-digest>` to the ordinary authoring installer.
The signed declaration verifies the manifest and binding files, then reuses the
existing loader's actual host DLL, Python ABI and Qt version checks. It attaches
the event filter to MD's existing GUI application; it does not create another
Qt application or install that bundle's garment qualifications. Missing or
incompatible bindings leave document ownership unavailable.

`calibration_producer.produce_calibration_candidates` reads authenticated settled
pattern and optional raw OBJ originals without another native call. It returns
native-coordinate numerical fits and deterministic reference OBJ/spec bytes.
Independent display-unit measurements, an actual reference import and its
observed landmarks, and independent UV anchors remain separate inputs. These
numerical candidates do not issue qualification records or register production
sources. `calibration_reference.resume_reference_calibration` supports separate
garment/avatar/joint exports only for a host explicitly approved with
`reference_role_exports=True`, one settled panel, and one independently imported
avatar. Each export has its own fixed options, durable intent and authenticated
target catalogue; the three exports do not establish an atomic capture.

For a completed reference run, call
`calibration_producer.produce_completed_calibration_candidate(engine, ...)` with
the pattern lease/intent, original reference run path/spec, actual runtime
manifest, joint measurement config template and measured tolerance. The entry
reopens the original signed pattern/target/export records and current OBJ bytes,
checks exact predecessor/host/scope/options pairing, then calls the unit, 3D and
UV calculations. It never submits another native operation.
`calibration_completion.independent_readings_from_mapping` requires edge-indexed
display lengths, 22 labelled straight reference distances, explicitly observed
axis permutation/origin with source locators, import source locators, and at
least four independently labelled native-corner/joint-OBJ texture-index pairs.
Reference points are reconstructed from those distances; supplied `points_mm`
cannot replace them. `reference_import_operation` prepares the existing typed
`ImportOBJW` call for the deterministic reference input but does not submit it.
For an ordinary Windows host, pass `runtime_root`, `expected_scope`,
`manifest_request_id` from the runtime discovery, and `options_request_id` from
the fixed option observation. The builder reads both signed originals, checks
the process instance and runtime generation, and checks the option values
against the approved document scope. Pass the same two request IDs to
`submit_reference_import_job` with the approved native-call limit.
`capture_ui_readings` and `numeric_ui_reading` preserve actual selected control
text and screenshot sources without treating them as signed native evidence.
The result contains candidate record fields, joint configs/profile hashes and
the profile-bound UV linear rule. Every qualification/registration flag remains
false; independent UI/import review and final exact-build installation are still
required. Candidate JSON cannot register a production source. Supported frame
calculation is limited to the fixed eight landmarks, measured tolerance at most
0.1 mm, native millimeters, and the existing offset-free mm/cm/m signed-axis
consumer. Separate role exports still supply no atomic or live authority.
`attach_installed_uv_source(session, measurement, plan, context)` is available
only after an installed route has current targets, measurement qualifications
and the matching plan/context. The factory's measurement construction runs
before pattern creation/binding, so it does not attach this source automatically.
No current-host calibration record or production route is installed here.

If the source-owned stage hook refuses a request before transport entry, its
explicit signed unpublished record releases only that pending reservation. A
failed stage still cannot replay. Confirmed no-effect reads and unpublished
refusals preserve effects already recorded by earlier parent stages; a missing
receipt or a cancellation request alone cannot establish zero effect.

Adaptive simulation consumes the remaining step count in its last slice and
retains calls already spent by earlier parent stages. Candidate quality must use
the locked profile's exact units and regions with unique, finite metric values;
convergence cannot turn missing or conflicting quality evidence into completion.
The concrete adaptive observation source uses this same accepted-parent counter.
An independently qualified best-checkpoint restoration route is still required;
the default session snapshot also lacks independently observed document/mesh
lineage needed by the physical observation source. These accounting controls do
not install a complete default adaptive runtime.

Quality observations require explicit mesh roles, units/axes, and qualified rest
correspondence. Missing measurements remain unknown. Solver steps, convergence,
quality pass, output artifact presence, and consumer verification are separate
results. Legacy pattern-JSON reimport requires a complete preservation adapter;
otherwise scripted reimport is refused before changing MD.
The paired-boundary metrics `seam_gap_max_mm` and `seam_gap_rms_mm` require
complete semantic seam/mesh boundary correspondence with design arc parameters;
they never select the nearest unrelated edge. Partial intervals and direction are
retained, and stale/missing correspondence produces unknown values. Region strain
uses independently observed face mappings at the current mesh epoch; a global
strain statistic cannot satisfy a collar/sleeve region threshold. Exceedance-area
rules can declare `sample_min`/`sample_max` separately from the aggregate bounds.
With the qualified planar rest source installed, the seam observer reuses its
complete analytic boundary chains and reads fresh native seam inventories through
the parent journal. Exact partners, intervals and directions must agree before
those chains enter gap measurement; a caller-supplied receipt list cannot qualify
them. Seam-gap profiles therefore include the rest-capture phase for this route.
Explicit `fit.*` metrics may declare a `measurement` with `panel_ids`, canonical
3D `axis` (0/1/2), and `kind` `extent` or `section_circumference`. A section also
requires `coordinate_mm`; multiple connected contours require an explicit
`contour_index`. These measurements require independently qualified canonical mm
coordinates. Open sections and coincident surfaces remain unknown; section
intersection coordinates are not rounded to close small gaps. Separate contours
never become one convex hull. The metric's explicit mm thresholds define its
acceptance range; sample-exceedance thresholds do not apply to these dimensions.
Region collision metrics check pairs involving the selected faces against the
complete other surfaces, so an intersecting partner outside the region is retained.
Missing or stale region mappings cannot fall back to the global collision result.

The parent-session measurement and delivery adapters borrow the existing writer
and journal. Measurement exports authenticate their native receipts and artifact
bytes, retain selected/unselected target provenance, and convert only qualified
coordinates to canonical mm. Delivery evaluates the requested output profile,
keeps formats in one fresh bundle directory, and rechecks file identity before
consumer verification. These adapters require source-installed, current-document
qualifications; their existence does not qualify the connected MD build.
V2 final OBJ verification evaluates both the output mesh profile and the locked
garment quality profile on that same authenticated file. It rechecks actual panel
partitions and binds both reports to the acquisition/hash before writing the
completion manifest. A prior simulation pass cannot replace missing final-file
rest or fit observations. V2 editable ZPRJ delivery remains unavailable without
an installed semantic reopen/readback source.
`ExportRunner.observe_ordinary_obj` separately authenticates a completed ordinary
export against its persisted approval, journal, signed response and artifact hash.
It submits no new operation. Its historical OBJ observation does not establish
current-scene identity, physical units, or persistent vertex correspondence.

`ordinary_frozen_export_phases_v1` lowers qualified final OBJ and editable ZPRJ
exports into fixed paths and profiles in the same immutable ordinary authoring
plan. The broker authenticates each actual native return and signed primary-file
hash before evaluating output quality. Installed source routes must independently
qualify physical coordinates, garment selection and metric acquisition. ZPRJ
archive structure and qualified editable-content readback are distinct checks;
file presence alone proves neither. Requested target-tool consumer checks cover
the selected mesh formats; `require_consumer=False` invokes no target consumer.
SQLite records consumer entry before execution, so an interrupted consumer remains
observe-only across recovery. A fresh bundle receives its completion manifest only
after all requested outputs and their hashes are rechecked; this is a last-write
completion record, not an atomic filesystem publication of the whole bundle.
The default installed route registry is empty: current host coordinate, selection
and editable-content qualifications remain unavailable, so this path refuses
before native mutation. Other rest, adaptive simulation and quality prerequisites
retain their own independent blockers.

Requested mesh formats, retopology or skinning require explicit
`output_profile.mesh_quality` thresholds. This strict profile converts to the
existing `OutputQualityProfile`, including topology, deviation, UV and material
requirements; skinned output also binds the target skeleton and deformation poses.
No mesh quality thresholds are silently supplied. Editable-project-only output
does not acquire unrelated UV or rig requirements.
Raw `pattern_api.ImportPatternJSON`, `ImportPatternCPX` and
`ConvertPatternJSONToCPX` require a document-scoped destructive confirmation,
also inside batches. The JSON-to-CPX converter replaces the current scene while
writing the CPX file; it is suitable only for a disposable document. Without
semantic/material/3D readback, an entered replacement remains
`unknown_outcome`, invalidates prior document/mesh bindings, and stops the plan;
its boolean return is insufficient evidence to continue or retry.
The [current MD 2026.1 documentation](https://developer.marvelousdesigner.com/list.html)
deprecates Pattern JSON import/export in favor of binary CPX and documents the
JSON functions as returning `False`. Historical JSON qualifications remain tied
to their observed build. The bundled catalog contains a partial refresh of these
five exchange APIs, not a refresh of the full SDK surface. CPX has no qualified
geometry, seam or material preservation parser here and cannot replace the JSON
adapter merely by changing the file extension.

### Fast authoring (batches, physics, fewer round trips)

- **`md_api_batch`** runs up to 5000 MD API calls inside MD in one dispatch (a garment
  build is hundreds of calls; one round trip each made it the slowest part of authoring).
  Every call is checked like `md_api_invoke`; arguments may reference earlier results with
  `{"$ref": "<id>"}`; `expect` asserts returns (e.g. `true` for `AddSeamlinePairGroup`);
  the batch carries its highest call risk and a destructive batch needs one confirmation.
  Long batches run as ~3 s native slices that the broker continues after receipt
  settlement. `$ref` may not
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
  arrange/trim/graphic workflows, `False` skips it. Active and unknown job references
  are protected from retention. The newest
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
- `pattern_bounds_3d` (`md_read`) returns named OBJ face-group bounds from a
  temporary garment-only export; `name_prefix` filters. Coordinates retain full
  native precision. `units` and `axes` remain null until an exact export route
  establishes their physical meaning; OBJ names alone do not bind native patterns.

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
Legacy server-owned executor jobs receive cancellation on shutdown; an in-flight
native call cannot be forcibly stopped. Ordinary durable batch/simulation jobs
use the broker and outlive the client.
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
manifest (`tests/conftest.py`), never the live `%LOCALAPPDATA%\MarvD\MCP\v2`; set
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
