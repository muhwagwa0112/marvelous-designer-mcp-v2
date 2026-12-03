# MarvD MCP — Authoritative Code-Level Master Implementation Plan

- **Status:** ACTIVE SINGLE SOURCE OF TRUTH (supersedes `docs/implementation_20261115/*`, `docs/OFFICIAL_API_INTEGRATION_PLAN.md`, and `docs/full_completion_20260927/PROGRESS.md`)
- **Date:** 2026-12-03
- **Repository:** `muhwagwa0112/marvelous-designer-mcp-v2`
- **Branch / Baseline Commit:** `codex/md-completion-20261202` @ `bb2737086e143a4fc1c8f4e64d4d7291cea64a1a`
- **Target Runtime:** Marvelous Designer `2026.1.263.59265` (`MarvelousDesigner_Personal.exe`, CPython 3.11, `executable_sha256=1df67e5b4eef19c06e35769d4660861ee37650345c5d10d2f44fd7bea8fee64a`)
- **Verified Downstream Consumers:** Blender `4.5.8 LTS`, OpenUSD (`pxr.Usd` `0.25.11`), Python `3.11.9` & `3.12.10`
- **Verified SDK Inventory Ground Truth:** `639` live callable functions across 5 populated modules (`export_api`: 40, `fabric_api`: 107, `import_api`: 21, `pattern_api`: 167, `utility_api`: 304; `rest_api`: 0) + `88` `ApiTypes` option/struct/enum types observed directly from `01-runtime_manifest.response.json` on MD `2026.1.263.59265`.

> **Purpose of This Document**
> Every SDK signature, `ApiTypes` field name, repository file path, Python class/function name, wire contract, and refusal code in this plan is grounded verbatim in the MD `2026.1.263.59265` runtime manifest and current checkout `bb27370`. No speculative signatures, no empty stub registries, and no bureaucratic "pre-implementation proposal" packages are permitted.

---

## 0. Ground Truth Baseline & Post-Mortem of Prior Agent Stalling

### 0.1 What Already Works on `bb27370` (Do Not Break)
- **Durable V4 Broker & Fencing:** SQLite WAL anchor + `schema_ddl_fingerprint` DDL fast-path (`src/marvd_mcp/broker/service.py`, `src/marvd_mcp/broker/store.py`) proven over 14 consecutive 14-step settling windows (>2,200 V4 commands, 0 kernel faults).
- **Alembic Pose-Refresh Export:** `.263` bind-pose bug bypassed via Alembic pose-refresh (`scripts/register_candidate.py`, `scripts/prepare_final_policy.py`).
- **CPU `[0, 0]` Simulation Quality & External Motion Recording:** Live `external_motion` completed end-to-end on `.263` and verified to 6 decimals in OpenUSD and Blender 4.5.8 (`src/marvd_mcp/adapters/simulation.py`, `src/marvd_mcp/domain_runtime.py`, `src/marvd_mcp/workflows/simulation.py`, `src/marvd_mcp/native_motion_profiles.py`).
- **Signed 3-Export Settling Collision Observer:** `SignedSettlingCollisionObserver` (`src/marvd_mcp/settling_avatar_surface.py`) combines avatar body clearance + inter-panel clearance + per-panel self-collision with 3-valued verdicts and `budget_exhausted` terminal classification.
- **Offline Hygiene & Packaging:** `3,221` passing tests, `ruff check .` clean, clean wheel + MCP stdio verified on Python 3.11.9 & 3.12.10 for both V2 (`32` tools) and V4 (`37` tools), `verify_final_installation.py --execute` passing, `100/100` desktop input lock stress passing, `plugin_hash = 42ead2fc...`.

### 0.2 Root-Cause Audit: Why Current MarvD Still Cannot Perform Full MD Work
Prior agents repeatedly stacked design/policy layers instead of implementing concrete MD SDK adapters. Every blocker below is verified directly in source code:

| # | Exact Code Location | Current Failure / Anti-Pattern | Required Code Fix |
|---|---|---|---|
| **B1** | `src/marvd_mcp/broker/garment.py:48-49` | `if bridge.profile_version != 3: raise ValueError("NATIVE_GARMENT_V4_ORDINARY_GRANT_UNAVAILABLE")` hard-blocks `md_garment_run` on V4. | Issue separate `authoring_v1` user-document grant in V4 (`WP-1A`). |
| **B2** | `src/marvd_mcp/tool_surface.py:34-90` | When `qualified=True` (V4), all 11 `AUTHORING_TOOLS` (`md_api_batch`, `md_batch_edit`, `md_batch_get`, `md_fabric_physics`, `md_simulation_run`, `md_transaction_begin/commit/rollback/recover`, `md_animation_cache_inspect`, `md_request_status`) are hidden. | Expose safe authoring tools in unified V4 runtime backed by broker durability (`WP-1A`). |
| **B3** | `src/marvd_mcp/broker/fixture_document.py:21-75` | V4 mutations require pre-registered `project_copy` fixture manifest (`owned_fixture_ref` + `execution_policy_id`). Ordinary user `.zprj` documents cannot be edited in V4. | Split grant validation cleanly into `fixture_v1` (qualification) and `authoring_v1` (ordinary user documents) (`WP-1A`). |
| **B4** | `src/marvd_mcp/garment_simulation.py:48-53`, `src/marvd_mcp/workflows/simulation.py:859-889` | `ADAPTIVE_SOURCE_GAPS` unconditionally forces `adaptive_simulation_phase` to return `precondition_failed`, even though `SignedSettlingCollisionObserver` and UV barycentric rest already exist. | Replace unconditional refusal with concrete closed-loop staged PD + clearance + rollback engine (`WP-6`). |
| **B5** | `src/marvd_mcp/native_garment.py:128-150`, `ordinary_garment_phases.py:83-86`, `shared/native_semantic_arrangement.py:71-73`, `shared/native_grainline.py:43-68`, `native_preservation.py:21-27` | Abstract plugin registries (`installed_routes() -> {}`, `installed_landmark_frames() -> ()`) ship empty by default; `native_preservation.py` refuses unless 14 unobservable hidden facets are proven. | Ship concrete `.263` providers directly in default runtime; replace 14-facet theater with real `.zprj` checkpoint + observable catalog/geometry diff (`WP-8`, `WP-9`). |
| **B6** | `src/marvd_mcp/contracts/builtins.py`, `scripts/prepare_final_policy.py` | Only **75 / 639 (11.7%)** MD `.263` SDK APIs are bound in V4 (`export_api`: 7/40, `fabric_api`: 6/107, `import_api`: 7/21, `pattern_api`: 26/167, `utility_api`: 29/304). **0 / 51** visual snapshot/render APIs are bound. | Bind and wire complete practical SDK surface in domain packs (`WP-2` through `WP-9`). |
| **B7** | `src/marvd_mcp/manifest.py:919-979`, `shared/graphic_catalog.py:9-12`, `server.py:910`, `modal_hazards.py:1-67` | V2 `md_coverage_report` has `gate_passed=false` (`live_verified_count=8/142`, `unverified_required_count=17`); `GRAPHIC_FACE_MAPPINGS` lacks `MD2026.1.263`; `modal_hazards.py` only guards 4 calls out of 639. | Verify all 17 workflows live on `.263`, add `MD2026.1.263` face mapping, expand `modal_hazards.py` across all 639 APIs (`WP-1A`). |
| **B8** | `src/marvd_mcp/shared/native_dto.py:15-38`, `plugin/marvd_mcp_v3.py`, `plugin/marvd_mcp_dispatcher.py` | V4 `NativeCodec` only decodes flat `ImportExportOption`/`ImportZPRJOption`/`ExportUSDOption`/`ImportAlembicOption`; nested `ApiTypes` structs (`MaterialPropertyOptions`, `ButtonPairPlacementOption`, `RenderPropertyOptions`, `RenderImageVideoOptions`, `WindControllerOptions`, `PatternSnapShot*`, `ObjRegisterOptions`, `TransformOptions`) and `$enum` types cannot cross V4 wire. | Upgrade `NativeCodec` & `native_dto.py` once cleanly in `WP-1B` (bundle `v4.1`). |
| **B9** | `CANDIDATE_BUILD.json` (`f08-bb27370`) | `policy_unresolved: ["simulation_full_lifecycle_profile"]` remains open awaiting `.263` split-call continuity measurement (`Simulate(2)` vs `Simulate(1)+Simulate(1)`). | Execute `.263` continuity probe and seal `policy_unresolved: []` (`WP-0`). |

### 0.3 Non-Negotiable Anti-Stalling Engineering Rules
1. **No Empty Registries:** Never introduce an abstract provider registry (`installed_*() -> {}`) without shipping a working `.263` concrete implementation in the same commit.
2. **No Proposal-Only Docs:** Never commit unapplied patch folders or "pre-implementation design packages" under `docs/`. Code goes straight into `src/marvd_mcp/`, `plugin/`, `scripts/`, and `tests/`.
3. **Preserve Real Safety, Remove Theater:** Retain broker SQLite WAL durability, HMAC signing, OS handle/process fencing, unknown-outcome non-replay, and `.zprj` checkpoint rollback. Remove artificial `profile_version != 3` self-blocks and unachievable hidden-state refusal loops.
4. **Minimize `plugin_hash` Churn:** Files inside `src/marvd_mcp/bundle.py::_source_files` determine `plugin_hash` (currently `42ead2fc...`).
   - **WP-0 & WP-1A:** Host-only changes — `plugin_hash` stays `42ead2fc...` (zero plugin re-registration).
   - **WP-1B:** Single versioned plugin bundle upgrade (`v4.1`) adding nested `ApiTypes` DTO/enum codecs, `authoring_v1` V4 grant verification, and complete `_NATIVE_READBACK_BOUNDS`.
   - **WP-2 through WP-10:** 100% host-side modules, adapters, bindings, domain profiles, workflows, and MCP tools — **zero** further `plugin_hash` churn.
5. **Radical Honesty & Zero Fake Passing:** Every live `.263` acceptance test verifies physical geometry, PNG visual snapshots, file bytes, or OpenUSD/Blender readback. Features genuinely absent from MD's SDK are declared explicitly in Section 1.2 and never faked.

---

## 1. Complete MD `2026.1.263.59265` Capability Map & True SDK Boundaries

### 1.1 Module-Level SDK Coverage Plan (`75 / 639` -> `~310 / 639` High-Value Operational APIs)
The remaining ~329 functions are deprecated ASCII non-`W` duplicates (we standardize on Unicode `*W` variants where present), CLO-SET cloud-only login/upload helpers, GUI popup helpers (`DisplayMessageBox`, `CreateProgressBar`, `GetStyleSheetCodeForWidget`), and legacy deprecated JSON I/O (`ImportPatternJSON`/`ExportPatternJSON`).

| Module | Total `.263` | Bound Now (`bb27370`) | Target Bound (WP-0..9) | Primary Work Packages |
|---|---:|---:|---:|---|
| `export_api` | 40 | 7 | 28 | WP-2 (visual/render/video), WP-8 (AVT/pose), WP-9 (ZPac/OBJ/FBX/USD/Alembic/ZPrj) |
| `fabric_api` | 107 | 6 | 62 | WP-5 (catalog, assignment, PBR maps/colors/intensities, Substance, `.zfab`, AOP) |
| `import_api` | 21 | 7 | 17 | WP-7 (graphics/trims), WP-8 (pose/measurements/avatar), WP-9 (OBJ/FBX/ZPac/File) |
| `pattern_api` | 167 | 26 | 118 | WP-3 (editing/topology), WP-4 (partial seams/topstitch/seamtaping), WP-6 (physics/elastic/shrinkage/pins), WP-7 (buttons), WP-8 (arrangement/measures), WP-9 (mesh/UV/UDIM) |
| `utility_api` | 304 | 29 | 96 | WP-2 (render/camera/display), WP-4 (topstitch styles), WP-5 (material properties/transforms), WP-6 (solver/wind/reset), WP-7 (buttons/zippers/graphics/trims), WP-8 (avatar/measures/hang), WP-9 (UV packing/baking/project) |
| `rest_api` | 0 | 0 | 0 | Empty module in MD `2026.1.263.59265` (N/A) |
| **Total** | **639** | **75 (11.7%)** | **~321 (~50% total; ~98% of non-duplicate local garment APIs)** | **WP-0 through WP-10** |

### 1.2 Explicit SDK-Impossible / GUI-Only Boundary (Never Faked)
These MD features have **no callable SDK function** in MD `2026.1.263.59265` and are handled transparently as documented boundaries:

1. **Interactive 3D Viewport Brushes & Freehand Mesh Grab** (Steam, Tack, Freeze Brush, Mesh Grab/Pin-Drag): No SDK endpoint. Programmatic approximations use `SetPatternFreeze`, `SetPatternStrengthen`, `SetWidthShrinkagePercentage` / `SetHeightShrinkagePercentage`, `SetPatternPieceElastic*`, and `AddPinsForFabricValidation`.
2. **Arbitrary 3D Vertex Pinning:** SDK only exposes `AddPinsForFabricValidation(arg0: float, arg1: float, arg2: float, arg3: float) -> bool`, `RemovePin() -> bool`, `RemoveAllPins() -> bool`, `GetPinListSize() -> int`. General arbitrary-vertex pinning is not exposed.
3. **Interactive V-Ray IPR Live Viewport Editing:** Offline raytraced image output IS supported via `SetRenderingProperties`, `SetRenderImageVideoProperties`, `GenerateZcmrFrom3DWindow`, `ExportRenderingImageForCustomView`, `ExportRenderingImageForZcmrFile` (`WP-2`), but live interactive IPR tweaks remain GUI-only.
4. **Native Retopology / Joint Animation Import / Animation Range Cache Export:** No direct Python SDK call. Reached exclusively through the reviewed UI route (`src/marvd_mcp/reviewed_route.py` + `qt_retopology` + host-side semantic cache readback).
5. **Protected CLO-SET Library `.jfab` Export:** `fabric_api.ExportFabric` / `ExportFabricW` trigger a blocking modal on library fabrics; refused by `modal_hazards.py`. Use `.zfab` editing via `md_fabric_physics` + `ExportZFabW` + `ReplaceFabric`.
6. **Deprecated Pattern JSON I/O:** `ImportPatternJSON` and `ExportPatternJSON` return `False` in MD `2026.1.x`; `ConvertPatternJSONToCPX` replaces the active scene. Replaced by `ExportPatternCPX` + `GetPatternInputInformation` + `GetPatternOutlinePoints` + `GetPatternInternalShapePoints` + `GetPatternGroupsBySeamlineConnectivity`.
7. **Multi-Colorway Features:** Marvelous Designer Personal has a single colorway (`colorwayIndex = 0`). All APIs accepting `_colorwayIndex` pass `0` explicitly; colorway-count assertions are never treated as failure.

---

## 2. Target Unified Architecture & Shared Infrastructure

### 2.1 Unified Runtime Architecture
End the split between V2 (`--runtime authoring`, 32 tools, unverified workflows) and V4 (`--deployment`, 37 tools, fixture-only, authoring tools hidden). One unified V4-broker-backed runtime supports BOTH:
- **`fixture_v1` grant:** Strict qualification against registered `project_copy` fixtures (unchanged!).
- **`authoring_v1` grant:** Durable, checkpoint-protected editing of any ordinary user `.zprj` or fresh workspace, using the exact same SQLite WAL broker, OS process fence, native call budget, and unknown-outcome non-replay guarantees.

```mermaid
flowchart TD
    Client["MCP Client (Claude / Codex / Antigravity)"]
    Server["src/marvd_mcp/server.py + tool_surface.py (Unified Surface)"]
    Guard["modal_hazards.py (All 639 APIs) + ContractRegistry"]
    Broker["broker/service.py + broker/store.py (SQLite WAL + Fence)"]
    FixGrant["fixture_v1 Grant (fixture_document.py)"]
    AuthGrant["authoring_v1 Grant (broker/authoring.py + broker/garment.py)"]
    Domains["domain_runtime.py (visual, pattern_ops, sewing_ops, material_ops, physics, hardware_graphics, avatar_arrange, uv_mesh_io, simulation, animation, export, garment)"]
    Codec["shared/codec.py + shared/native_dto.py (88 ApiTypes + $enum)"]
    Plugin["plugin/marvd_mcp_v3.py (MD UI-Thread Dispatcher v4.1)"]
    MD["Marvelous Designer 2026.1.263.59265 SDK (639 APIs)"]

    Client --> Server
    Server --> Guard
    Guard --> Broker
    Broker --> FixGrant
    Broker --> AuthGrant
    FixGrant --> Domains
    AuthGrant --> Domains
    Domains --> Codec
    Codec --> Plugin
    Plugin --> MD
```

### 2.2 Complete `modal_hazards.py` Refusal Matrix (All 639 `.263` APIs)
Expand `src/marvd_mcp/modal_hazards.py` from 4 rules to cover EVERY blocking-dialog or silent-scene-destruction hazard verified in `.263`:

| Module | Function(s) | Trigger Condition | Refusal Code & Safe Alternative |
|---|---|---|---|
| `fabric_api` | `ExportFabric`, `ExportFabricW` | Always | `MODAL_HAZARD_LIBRARY_FABRIC_EXPORT` — use `ExportZFabW` + `md_fabric_physics`. |
| `pattern_api` | `AddSeamlinePairGroup` | Same pattern+line (6-arg or 8-arg) | `MODAL_HAZARD_SELF_SEW` — sew two distinct lines. |
| `pattern_api` | `AddSeamlinePairGroupPartial` | Same pattern+line (10-arg or 12-arg) OR `start >= end` OR out of `[0.0, 1.0]` | `MODAL_HAZARD_SELF_OR_INVALID_PARTIAL_SEW`. |
| `export_api` | `ExportOBJ`, `ExportOBJW`, `ExportFBX`, `ExportFBXW`, `ExportAlembic`, `ExportAlembicW` | Missing `$type == "ImportExportOption"` OR missing non-empty path arg0 | `MODAL_HAZARD_MISSING_EXPORT_OPTION_OR_PATH`. |
| `export_api` | `ExportUSD`, `ExportUSDW` | Missing path arg0 OR missing `ImportExportOption` OR missing `ExportUSDOption` | `MODAL_HAZARD_MISSING_USD_OPTIONS`. |
| `export_api` | `ExportSnapshot3D`, `ExportSnapshot3DW`, `ExportThumbnail3D`, `ExportThumbnail3DW`, `ExportThumbnail2D`, `ExportTurntableVideo`, `ExportTurntableVideoW`, `ExportPose`, `ExportPoseW`, `ExportZPac`, `ExportZPacW`, `ExportZPrj`, `ExportZPrjW`, `ExportAnimationVideo`, `ExportAnimationVideoW` | Called with 0 args or empty path string `""` (opens Save File modal!) | `MODAL_HAZARD_EMPTY_EXPORT_PATH`. |
| `export_api` | `ExportTurntableImages`, `ExportTurntableImagesW` | 1-arg overload `ExportTurntableImages(int)` (opens Save File modal!) or empty path | `MODAL_HAZARD_MISSING_TURNTABLE_PATH`. |
| `import_api` | `ImportOBJ`, `ImportOBJW`, `ImportFBX`, `ImportFBXW`, `ImportAvatar`, `ImportZpac`, `ImportFile`, `ImportFileW` | Missing non-empty file path OR missing `$type == "ImportExportOption"` (except `ImportFileW` with explicit option) | `MODAL_HAZARD_MISSING_IMPORT_OPTION_OR_PATH`. |
| `import_api` | `ImportZprj`, `ImportZprjW` | Missing path OR missing `$type == "ImportZPRJOption"` | `MODAL_HAZARD_MISSING_ZPRJ_OPTION`. |
| `import_api` | `ImportAlembic` | Missing path OR missing `$type == "ImportAlembicOption"` | `MODAL_HAZARD_MISSING_ALEMBIC_OPTION`. |
| `utility_api` | `DisplayMessageBox`, `DisplayMessageBoxW`, `CreateProgressBar`, `DeleteProgressBar`, `SetProgress`, `SetProgressW` | Always in headless/MCP calls (`DisplayMessageBox*` freezes main thread indefinitely!) | `MODAL_HAZARD_UI_DIALOG_FORBIDDEN`. |
| `pattern_api` | `ImportPatternJSON`, `ImportPatternCPX`, `ConvertPatternJSONToCPX` | Without explicit destructive grant + checkpoint (`is_scene_replacing_pattern_api`) | `MODAL_HAZARD_SCENE_REPLACING_PATTERN_API`. |
| `pattern_api` | `ExportPatternJSON` | Always on MD `>= 2026.1` (deprecated, returns `False`) | `DEPRECATED_API_PATTERN_JSON` — use `ExportPatternCPX` + `GetPatternInputInformation`. |
| `utility_api` | `ExportTechpackOption` with `m_bShowModalProgressBar=True` | `m_bShowModalProgressBar` must be forced `False` | `MODAL_HAZARD_PROGRESS_BAR_FLAG`. |

---

## 3. Code-Level Work Packages (`WP-0` through `WP-10`)

---

### WP-0: Close Out Current V4 Shipping Gate (`simulation_full_lifecycle_profile`)

**Objective:** Resolve the single remaining `policy_unresolved` item on `f08-bb27370` (`simulation_full_lifecycle_profile`) by executing the live MD `.263` split-call solver continuity probe and sealing `policy_unresolved: []`.

**`plugin_hash` Impact:** **None** (`42ead2fc...` preserved).

#### Exact Code Changes
1. **`scripts/probe_263_sim_continuity.py` (New Script):**
   - Connects to an isolated MD `2026.1.263.59265` deployment (only when user's interactive MD is closed!).
   - Loads owned reference fixture `fixture-authority/.../settled-reference.zprj`.
   - Branch A: `ImportZprjW` clean reset -> `SetSimulationQuality(0, 0)` -> `Simulate(2)` -> `ExportOBJW(thin_garment_A)`.
   - Branch B: `ImportZprjW` clean reset -> `SetSimulationQuality(0, 0)` -> `Simulate(1)` -> `Simulate(1)` -> `ExportOBJW(thin_garment_B)`.
   - Computes vertex-to-vertex max L2 delta `max_delta_mm`, RMS delta `rms_delta_mm`, topology hash match, and writes signed evidence receipt `shipping-20261203/sim-continuity-263/continuity_receipt.json`.
   - Threshold: `same_vertex_count == True`, `same_face_topology == True`, `max_delta_mm <= 0.05` (or documents exact deterministic bound if sub-mm solver delta exists; never fabricates zero).
2. **`scripts/prepare_final_policy.py`:**
   - Add CLI flag `--simulation-continuity-receipt <path>`.
   - Function `_build_simulation_lifecycle_profile(runtime, bindings, continuity_receipt, collision_observer)`:
     - Validates `continuity_receipt["runtime_fingerprint"] == actual_fingerprint`, `continuity_receipt["quality_pair"] == [0, 0]`, `continuity_receipt["passed"] is True`.
     - Populates `domain_profiles["simulation"]["settle_current"]["continuity_evidence"]` and removes `"simulation_full_lifecycle_profile"` from `policy_unresolved`.
3. **`src/marvd_mcp/domain_runtime.py`:**
   - Wire `settle_current` profile to pass `continuity_evidence` and `SignedSettlingCollisionObserver` into `SimulationRunner`.

#### Offline & Live Verification
- Offline: `pytest tests/test_final_policy.py tests/test_shipping_lifecycle_fixes.py -q` (assert `policy_unresolved == []` when valid receipt supplied, fails closed when receipt fingerprint mismatches).
- Live `.263`: Run `probe_263_sim_continuity.py` -> `final_closeout.py inventory` -> `final_closeout.py seal --with-qt --simulation-continuity-receipt ...` -> assert `CANDIDATE_BUILD.json["policy_unresolved"] == []`.

---

### WP-1: Unify V4 + Ordinary Authoring, Upgrade `ApiTypes` Nested Codec & Close V2 Coverage Gate

Split cleanly into **WP-1A (Host-Only, `plugin_hash` preserved)** and **WP-1B (Single Plugin Bundle `v4.1` Upgrade)**.

#### WP-1A: Unblock V4 Ordinary Authoring, Tool Surface, `MD2026.1.263` Graphics & Complete `modal_hazards.py`

**`plugin_hash` Impact:** **None** (`42ead2fc...` preserved).

**Exact Files & Code Changes:**
1. **`src/marvd_mcp/tool_surface.py:34-90`:**
   - Introduce `UNIFIED_AUTHORING_TOOLS = AUTHORING_TOOLS` and update `tool_visible(name, *, mode, runtime, qualified)`:
     - When `qualified=True`: expose BOTH `QUALIFIED_TOOLS` AND `AUTHORING_TOOLS` (all 11 authoring tools become visible and broker-backed in V4: `md_api_batch`, `md_batch_edit`, `md_batch_get`, `md_fabric_physics`, `md_simulation_run`, `md_transaction_begin/commit/rollback/recover`, `md_animation_cache_inspect`, `md_request_status`).
     - Add `VISUAL_TOOLS = frozenset({"md_visual_capture"})` (used in `WP-2`).
   - Update affected tests in `tests/test_tool_surface.py` and wheel stdio smoke tool count expectations cleanly.
2. **`src/marvd_mcp/broker/garment.py:45-55`:**
   - Replace:
     ```python
     if bridge.profile_version != 3:
         raise ValueError("NATIVE_GARMENT_V4_ORDINARY_GRANT_UNAVAILABLE")
     ```
     with:
     ```python
     if bridge.profile_version not in (3, 4):
         raise ValueError("NATIVE_GARMENT_PROFILE_VERSION_UNSUPPORTED")
     ```
   - Ensure `resolve_native_garment_policy(job, *, store)` works identically on `profile_version == 4`, validating `authoring_v1` approval receipts against `bridge.authority_root` and `bridge.config_sha256` without borrowing any `fixture_v1` manifest.
3. **`src/marvd_mcp/broker/fixture_document.py:21-35`:**
   - Explicit dispatch on `policy.get("policy_type")`:
     - If `policy_type == "native_garment_v1"` or `policy_type == "ordinary_authoring_v1"`: delegate to `require_ordinary_document(job, bridge, pid=pid, session=session)` (checks `physical_instance_key`, `plugin_nonce`, active `document_id`, `document_generation`, and protected-original-path guard; NEVER requires `fixture_ref`).
     - Otherwise: retain strict `project_copy` fixture manifest validation unchanged.
4. **`src/marvd_mcp/broker/authoring.py`:**
   - Add `issue_v4_authoring_grant(bridge, *, pid, intent_id, plan, checkpoint_root, ttl_seconds=600)` returning HMAC-signed `{"policy_type": "ordinary_authoring_v1", "scope": native_scope(session, snapshot), "checkpoint_root": ..., "protected_original": ...}`.
   - Route `md_api_batch`, `md_batch_edit`, `md_simulation_run`, `md_transaction_*` when `context.bridge is not None` through `broker.submit("authoring.batch" | "authoring.simulation" | "authoring.operation", ...)` using the V4 session transport instead of refusing or requiring V2 `windows_legacy`.
5. **`src/marvd_mcp/modal_hazards.py:1-67`:**
   - Implement the complete 14-row hazard table from Section 2.2.
   - Hook `modal_hazard(module, function, args, kwargs)` into **BOTH** V2 `Engine` dispatch AND V4 `NativeSession.call()` (`src/marvd_mcp/native_runtime.py`) so no V4 or V2 call can ever freeze MD behind a modal dialog.
6. **`src/marvd_mcp/shared/graphic_catalog.py:9-12` & `src/marvd_mcp/server.py:910`:**
   - Add `"MD2026.1.263": {"both": 0, "front": 1, "back": 2}` to `GRAPHIC_FACE_MAPPINGS` (verified live on `.263` during WP-1A live pass by placing graphic with raw `0/1/2` and inspecting front/back `ExportStdViewImage` PNGs!).
   - Update `server.py:910` docstring to include `MD2026.1.263`.
7. **Live-Verify All 17 Unverified Authoring Workflows (`gate_passed: true`):**
   - Script `scripts/verify_authoring_workflows_263.py`: executes all 17 unverified workflows against a disposable `.263` workspace and writes signed evidence records to `verification.py`:
     1. `workflow.api_batch`
     2. `arrange_pattern`
     3. `arrange_semantic_pattern`
     4. `arrangement_context`
     5. `create_semantic_pattern`
     6. `delete_patterns`
     7. `import_obj_trim`
     8. `list_graphic_styles`
     9. `morph_patterns`
     10. `observe_material_inventory`
     11. `observe_pattern_binding`
     12. `observe_semantic_arrangement`
     13. `pattern_bounds_3d`
     14. `place_graphic`
     15. `semantic_sew`
     16. `set_semantic_grainline`
     17. `simulate_for`
   - Fix any `.263`-specific signature/DTO bugs exposed during execution (e.g., `GetFabricCount` default arg, `SetArrangementShapeStyleW`, `AddGraphicStyleToPatternV2` JSON return).
   - Target outcome: `md_coverage_report` -> `unverified_required_count == 0`, `gate_passed == true`, `marvd-mcp-doctor --strict` exits `0`.

#### WP-1B: Single Versioned Plugin Bundle Upgrade (`v4.1`) — Full Nested `ApiTypes` DTO & `$enum` Codec

**`plugin_hash` Impact:** **Intentional Single Versioned Bump (`v4.1`)**. All changes to `bundle.py::_source_files` happen ONCE here so WP-2..WP-10 require zero further plugin rebuilds.

**Exact Files & Code Changes:**
1. **`src/marvd_mcp/shared/native_dto.py:15-38`:**
   - Expand `DTO_FIELDS` from 15 types to all serializable `.263` output DTOs observed in `sdk_263_option_types.txt`:
     - Add `CleanedPathResult`, `CloApiGraphicDimensions`, `CloApiGraphicPlacementPoints`, `CloApiGraphicPosition`, `CloGroundData`, `MaterialPropertyOptions`, `MaterialFaceOptions`, `MaterialBaseColorOptions`, `MaterialBaseColorMapOptions`, `MaterialMapTransformationOptions`, `MaterialNormalMapOptions`, `MaterialRoughnessOptions`, `MaterialReflectionOptions`, `MaterialMetalnessMapOptions`, `MaterialOpacityOptions`, `MaterialOpacityMapOptions`, `MaterialDisplacementMapOptions`, `MaterialContextOptions`, `TransformOptions`, `WindControllerOptions`, `PatternSnapShotImageOption`, `PatternSnapShotInformationOption`, `PatternSnapShotLineOption`, `PatternSnapShotSizeOption`, `PatternSnapShotColorwayOption`, `RenderPropertyOptions`, `RenderImageVideoOptions`, `VideoExportOption`, `ButtonPairPlacementOption`, `ObjRegisterOptions`, `ObjectBrowserContextOptions`, `PropertyEditorContextOptions`, `ExportComponentSelection`, `ExportDxfOption`, `ImportDxfOption`, `ExportTechpackOption`, `ExportUSDOption`, `ImportAlembicOption`.
   - Support enum serialization (`{"$enum": type_name, "name": item.name, "value": int(item)}`) when returning `ApiTypes` enum instances.
2. **`src/marvd_mcp/shared/codec.py` & `plugin/marvd_mcp_v3.py`:**
   - Implement recursive `decode_api_value(value, *, allowed_types, api_types_module)` supporting:
     - Tagged structs `{"$type": "<TypeName>", "fields": {...}}` with **nested** `$type` and `$enum` field values (required for `MaterialPropertyOptions` 4-level nesting and `ImportExportOption.selectComponent: ExportComponentSelection` + `weldType: WELD_TYPE` and `ButtonPairPlacementOption.edgeOrigin: ButtonPairEdgeOrigin` and `ObjRegisterOptions.objectType: ZipperObjectType` + `scaleUnit: ZipperScaleUnit`!).
     - Tagged enums `{"$enum": "<EnumName>", "name": "<MEMBER>"}` or `{"$enum": "<EnumName>", "value": <int>}` validated strictly against `getattr(ApiTypes, enum_name).__members__`.
     - Strict allowlist: every `$type` and `$enum` name MUST be declared in the binding's `option_fields` / `enum_types` schema (never arbitrary attribute lookup or construction).
   - Register all new postcondition readback bounds in `plugin/marvd_mcp_v3.py::_NATIVE_READBACK_BOUNDS`:
     ```python
     _NATIVE_READBACK_BOUNDS.update({
         "visual_artifact_written": 0,
         "pattern_count_delta": 1,
         "pattern_geometry_readback": 2,
         "pattern_property_matches": 1,
         "seam_count_delta": 1,
         "topstitch_assigned_matches": 2,
         "fabric_catalog_delta": 2,
         "fabric_pbr_matches": 2,
         "physics_property_matches": 1,
         "button_pair_info_readback": 1,
         "graphic_placement_readback": 2,
         "avatar_count_delta": 1,
         "uv_space_readback": 1,
     })
     ```
   - Implement matching readback handlers in `plugin/marvd_mcp_v3.py` using generic parameterized readback evaluators (e.g., `getter_equals`, `count_delta`, `non_empty_file_list`) so WP-2..WP-9 bindings declare postconditions declaratively without ever modifying `plugin/marvd_mcp_v3.py` again!
3. **`src/marvd_mcp/contracts/binding.py` & `src/marvd_mcp/contracts/return_rules.py`:**
   - Add two missing return rules:
     - `"NestedPathList"`: for `ExportSnapshot3DW(arg0: str) -> List[List[str]]` (flattens nested list, asserts `>= 1` non-empty path inside approved output root with `size > 0`).
     - `"SeamlineResultCode"`: for `AddSeamlinePairGroupPartial(...) -> int` (`value == 0` -> `SEAMLINE_PAIR_SUCCESS`, non-zero mapped explicitly to `SeamlinePairGroupResult` error enum name — NEVER treated as Python falsiness!).
     - `"JsonSuccessPayload"`: for functions returning JSON strings (`AddGraphicStyleToPatternV2`, `DistributeButtonPairsOnEdge`, `PlaceButtonPairsOnEdge`, `MovePatternToUVSpace`, `MovePatternsToUVSpace`, `MoveNonFabricObjectsToUVSpace`, `AttachPatternToAvatarMeasure`, `AddTextureToPatterns`, `TransformAOPOnFabric`, `SetMaterialProperties`).

#### Offline & Live Verification (WP-1)
- Offline: `pytest tests/test_tool_surface.py tests/test_modal_hazards.py tests/test_native_dto.py tests/test_codec_nested_apitypes.py tests/test_v4_ordinary_authoring.py -q` (new tests verify nested 4-level `MaterialPropertyOptions`, `$enum` rejection of unknown members, `SeamlineResultCode(0) == ok`, all 14 modal hazards refused in V2 & V4, and V4 `md_garment_run` + `md_api_batch` + `md_fabric_physics` admission without `fixture_ref`).
- Live `.263`: Install `v4.1` candidate bundle -> run `verify_authoring_workflows_263.py` -> verify `md_coverage_report["gate_passed"] is True` and `md_garment_run` executes on an ordinary unsaved/saved `.zprj` in V4!

---

### WP-2: Visual Feedback, 3D/2D Snapshots, Turntable, Video & Offline Rendering (`0/51` -> Full Visual Loop)

**Objective:** Give AI agents and operators complete visual observability of MD's 3D viewport, 2D pattern canvas, custom/standard camera views, turntables, animation videos, and raytraced offline renders. Without visual feedback, AI garment authoring is blind.

**`plugin_hash` Impact:** **None** (100% host-side after WP-1B).

#### Verified MD `2026.1.263.59265` SDK Signatures (Verbatim)
- **3D & 2D Viewport Snapshots & Thumbnails (`export_api`):**
  - `ExportSnapshot3DW(arg0: str) -> List[List[str]]`
  - `ExportSnapshot2D(arg0: str, arg1: int) -> List[str]`
  - `ExportCustomViewSnapshotW(_targetFolderPath: str, _width: int, _height: int, _outputPrefix: str = '') -> List[str]`
  - `ExportStdViewImage(arg0: int, arg1: str, arg2: int, arg3: int, arg4: int, arg5: bool) -> str`
  - `ExportThumbnail3DW(arg0: str) -> str`
  - `ExportThumbnail2D(arg0: str) -> str`
- **Turntable & Animation Media (`export_api`):**
  - `ExportTurntableImagesW(_filePath: str, _numberOfImages: int, _width: int = 2500, _height: int = 2500, _startIndex: int = 0) -> List[str]`
  - `ExportTurntableVideoW(arg0: str) -> str`
  - `ExportAnimationVideoW(arg0: str, arg1: Marvelous::VideoExportOption) -> str`
- **Offline Raytraced Rendering & Camera Files (`export_api` + `utility_api`):**
  - `GenerateZcmrFrom3DWindow(arg0: str, arg1: bool) -> List[str]`
  - `ExportZCMR(arg0: str) -> List[str]`
  - `ExportRenderingImageForCustomView(arg0: str, arg1: int, arg2: int) -> str` (and overload `(arg0: str, arg1: str, arg2: int) -> str`)
  - `ExportRenderingImageForZcmrFile(arg0: str, arg1: str, arg2: int) -> str`
  - `GetCustomViewInformationW() -> str`
  - `LoadCustomViewIn3DWindow(arg0: int) -> None`
  - `GetViewPoint() -> int`, `SetViewPoint(arg0: int) -> None`, `SetCamViewPoint(arg0: int) -> None`, `SetZoomView() -> None`, `Refresh3DWindow() -> None`
  - `GetRenderingProperties() -> str`, `SetRenderingProperties(arg0: Marvelous::RenderPropertyOptions) -> None`
  - `GetRenderImageVideoProperties() -> str`, `SetRenderImageVideoProperties(arg0: Marvelous::RenderImageVideoOptions) -> None`
  - `SetQualityRender(arg0: bool) -> None`, `GetQualityRenderStatus() -> bool`
- **2D Snapshot Options & 3D Display / Schematic Styling (`utility_api`):**
  - `GetPatternSnapShotImageOption(arg0: int) -> Marvelous::PatternSnapShotImageOption` / `SetPatternSnapShotImageOption(arg0: Marvelous::PatternSnapShotImageOption, arg1: int) -> None`
  - `GetPatternSnapShotInformationOption(arg0: int) -> Marvelous::PatternSnapShotInformationOption` / `SetPatternSnapShotInformationOption(arg0: Marvelous::PatternSnapShotInformationOption, arg1: int) -> None`
  - `GetPatternSnapShotLineOption(arg0: int) -> Marvelous::PatternSnapShotLineOption` / `SetPatternSnapShotLineOption(arg0: Marvelous::PatternSnapShotLineOption, arg1: int) -> None`
  - `GetPatternSnapShotSizeOption(arg0: int) -> Marvelous::PatternSnapShotSizeOption` / `SetPatternSnapShotSizeOption(arg0: Marvelous::PatternSnapShotSizeOption, arg1: int) -> None`
  - `Set3DGarmentRenderingStyle(arg0: int) -> None`, `Get3DGarmentRenderingStyle() -> int`
  - `SetGarmentDisplayProperties(arg0: int, arg1: bool) -> None`
  - `SetEnvironmentDisplayProperties(arg0: int, arg1: bool) -> None`
  - `SetFormat3DBackground(arg0: float, arg1: float, arg2: float) -> None`
  - `SetCropBackground(arg0: bool) -> None`
  - `SetSchematicRender(arg0: bool) -> None`, `GetSchematicRender() -> bool`

#### Exact Verified `ApiTypes` DTO Fields
- `VideoExportOption`: `startFrame`, `endFrame`, `fps`, `width`, `height`
- `RenderPropertyOptions`: `m_RenderEngineType`, `m_LightQuality`, `m_MaterialQuality`, `m_NoiseThreshold`, `m_MaxRenderTime`, `m_ImageFilterSize`, `m_ColorMappingType`, `m_BurnValue`, `m_SeamPuckeringIntensity`, `m_bCPUSupporting`, `m_bLinearWorkFlow`, `m_bLowGPUPriority`, `m_bKnitWearLOD`, `m_bKnitWearFrustumCulling`
- `RenderImageVideoOptions`: `m_Width`, `m_Height`, `m_Resolution`, `m_Unit`, `m_ImageFormat`, `m_VideoFormat`, `m_FileName`, `m_FilePath`, `m_ColorHex`, `m_bTransparency`, `m_bBackgroundCrop`, `m_bMaintainRatio`, `m_ViewPoint`, `m_ImageCount`, `m_AnimationFPS`, `m_FrameDuration`, `m_TotalDuration`, `m_RotationAngle`, `m_RotationAxis`, `m_RotationAxisX`, `m_RotationAxisZ`, `m_RotationDirection`, `m_bTurnTableSaveVideo`, `m_bAnimationSaveVideo`, `m_bSaveGIF`, `m_bAnimSaveGIF`, `m_bSaveHtml`, `m_Colorway`, `m_ImageSize`, `m_ImageVideo`, `m_Orientation`, `m_Region`, `m_Texture`, `m_bPanaromicColorways`, `m_bPanaromicCustomView`
- `PatternSnapShotImageOption`: `ShowFabricTexture`, `ShowGraphicTexture`, `ShowPatternTexture`, `FabricTextureOpacity`
- `PatternSnapShotSizeOption`: `m_width`, `m_height`, `m_resolution`, `m_unit`, `m_orientation`, `m_paperPreset`

#### Exact Code Architecture (Files & Signatures)
1. **`src/marvd_mcp/visual_bindings.py` (New):**
   - `visual_bindings(runtime: dict, *, profile_id: str) -> dict[str, dict[str, Any]]`: binds all 28 visual APIs above with exact `.263` signatures, `NestedPathList` / `ArtifactSet` / `NonEmptyPath` return rules, `PathSpec` output-root enforcement, and `option_fields` for `VideoExportOption`, `RenderPropertyOptions`, `RenderImageVideoOptions`, and `PatternSnapShot*Option`.
2. **`src/marvd_mcp/adapters/visual.py` (New):**
   - `verify_image_artifact(path: Path, *, min_width: int = 64, min_height: int = 64) -> dict`: pure-stdlib PNG/JPEG header parser (reads PNG IHDR / JPEG SOF dimensions, file size, SHA-256, non-blank pixel entropy check via `zlib` decompression on PNG) so a 0-byte or blank image NEVER passes!
   - `verify_video_artifact(path: Path) -> dict`: validates non-zero file size + MP4 `ftyp`/AVI `RIFF` header + SHA-256.
   - `build_render_options(overrides: dict) -> dict` & `build_video_options(start_frame, end_frame, fps, width, height) -> dict`.
3. **`src/marvd_mcp/workflows/visual.py` (New):**
   - `class VisualCaptureRunner`:
     - `capture_multi_view(views=("front", "back", "left", "right"), width=1024, height=1024, show_avatar=True, output_dir=...)`: sets camera / calls `ExportStdViewImage` (or `ExportSnapshot3DW` after `SetViewPoint` + `SetZoomView` + `Refresh3DWindow`), verifies every PNG via `verify_image_artifact`, returns `{"files": [...], "sha256": {...}, "dimensions": {...}}`.
     - `capture_pattern_2d(output_path, *, width=2048, height=2048, show_annotations=True, show_grainline=True, show_line_length=True)`: configures `PatternSnapShot*Option`, calls `ExportSnapshot2D`, verifies PNG.
     - `capture_turntable(output_prefix, *, count=8, width=1024, height=1024)`: calls `ExportTurntableImagesW`, verifies all `count` PNGs exist and have distinct SHA-256s (proving camera actually rotated!).
     - `render_raytraced(output_path, *, camera_index=0, quality_preset="preview", max_render_time=30.0)`: applies `SetRenderingProperties` (`m_MaxRenderTime` strictly bounded to prevent hangs!), calls `ExportRenderingImageForCustomView`, verifies output PNG.
     - `export_animation_video(output_path, *, start_frame, end_frame, fps=30, width=1280, height=720)`: validates frame range against `GetStartAnimationFrame`/`GetEndAnimationFrame`, calls `ExportAnimationVideoW`, verifies video header.
4. **`src/marvd_mcp/domain_runtime.py` & `src/marvd_mcp/server.py`:**
   - Register domain `"visual"` in `build_domain_factories(bridge)` (`profiles`: `capture_3d`, `capture_2d`, `multi_view`, `turntable`, `render_raytraced`, `animation_video`, `display_style`).
   - Expose ergonomic MCP tool `md_visual_capture(mode: Literal["multi_view", "snapshot_3d", "snapshot_2d", "turntable", "render", "video"], output_dir: str, width: int = 1024, height: int = 1024, views: list[str] | None = None, ...)` returning verified local PNG/MP4 paths + dimensions + SHA-256 so multimodal agents can directly inspect the rendered garment via `read_file`.

#### Offline & Live Verification (WP-2)
- Offline: `tests/test_visual_capture.py` — test all 28 binding signature matches against `.263` manifest, PNG IHDR/non-blank verification, turntable duplicate-frame rejection, empty-path modal-hazard refusal, and `m_MaxRenderTime` upper bound enforcement.
- Live `.263`: On a dressed avatar fixture, run `capture_multi_view` (4 views), `capture_pattern_2d`, `capture_turntable(count=4)`, and `render_raytraced(max_render_time=15)` -> assert all PNGs exist, dimensions match requested resolution, non-blank pixel variance > 0, and turntable frames have 4 distinct hashes.

---

### WP-3: Complete 2D Pattern Authoring, Curves (Bezier/Curve), Editing & Topology (`pattern_api` 26/167 -> Core Complete)

**Objective:** Move beyond straight-edge rectangles (`straight_outer_edges_v1`) to full production 2D pattern drafting and editing: curved armholes/necklines/hems, pattern deletion/cloning/mirroring/unfolding, internal cuts/offsets/darts, line/point deletion, grainline rotation, area/bbox inspection, and symmetric/instance pattern linking.

**`plugin_hash` Impact:** **None** (100% host-side).

#### Verified MD `2026.1.263.59265` SDK Signatures (Verbatim)
- **Pattern Creation & Curved Geometry (`pattern_api`):**
  - `CreatePatternWithPoints(arg0: List[Tuple[float, float, int]]) -> int` (point type enum: `0=Straight`, `2=CurvePoint`, `3=BezierHandle`; already bound, extend lowering to curves!)
  - `CreateInternalShapeWithPoints(arg0: int, arg1: List[Tuple[float, float, int]], arg2: bool) -> int` (already bound, extend to curved internal lines & closed cutouts)
- **Pattern Lifecycle, Clone, Mirror, Unfold, Cut & Merge (`pattern_api`):**
  - `DeletePatternPiece(arg0: int) -> None`
  - `CopyPatternPieceMove(arg0: int, arg1: float, arg2: float) -> int`
  - `CopyPatternPiecePos(arg0: int, arg1: float, arg2: float) -> int`
  - `FlipPatternPiece(arg0: int, arg1: bool, arg2: bool) -> None`
  - `FlipPatternNormal(arg0: List[int]) -> bool`
  - `SymmetryPatternPiece(arg0: int, arg1: bool) -> None`
  - `SymmetryPatternPieceWithPatternName(arg0: str, arg1: bool) -> None`
  - `UnfoldPatternPiece(arg0: int, arg1: int, arg2: bool) -> bool`
  - `UnfoldPatternPieceWithPatternName(arg0: str, arg1: int, arg2: bool) -> bool`
  - `CutPatternAlongInternalShapes(arg0: int, arg1: int, arg2: bool) -> bool`
  - `MergeSewnPatterns(arg0: int, arg1: int) -> bool`
  - `InstancePatternPiece(arg0: int) -> None`
  - `LayerClonePatternPieceMove(arg0: int, arg1: float, arg2: float, arg3: bool) -> None`
  - `LayerClonePatternPiecePos(arg0: int, arg1: float, arg2: float, arg3: bool) -> None`
- **Internal Lines, Offsets, Point/Line Editing (`pattern_api`):**
  - `OffsetAsInternalLine(arg0: int, arg1: int, arg2: int, arg3: float, arg4: bool, arg5: bool) -> None`
  - `DistribueInternalLinesbetweenSegments(arg0: int, arg1: List[int], arg2: int, arg3: bool, arg4: bool, arg5: bool) -> None` *(exact SDK spelling with missing 't' in `Distribue`!)*
  - `DeleteLine(arg0: int, arg1: int) -> None`
  - `DeletePoint(arg0: int, arg1: int) -> None`
  - `MovePatternPoint(arg0: int, arg1: int, arg2: float, arg3: float) -> None` (already bound)
- **2D Placement, Grainline, Classification, Selection & Geometry Readback (`pattern_api`):**
  - `SetPatternPieceName(arg0: int, arg1: str) -> None`
  - `GetPatternPiecePos(arg0: int) -> List[float]`
  - `SetPatternPiecePos(arg0: int, arg1: float, arg2: float) -> None`
  - `SetPatternPieceMove(arg0: int, arg1: float, arg2: float) -> None`
  - `GetPatternPieceGrainDirection(arg0: int) -> float`
  - `SetPatternPieceGrainDirection(arg0: int, arg1: float) -> None`
  - `GetPatternPieceClassification(arg0: int) -> str`
  - `SetPatternPieceClassification(arg0: int, arg1: str) -> None`
  - `GetPatternOutlinePoints(arg0: int) -> List[List[float]]`
  - `GetPatternInternalShapePoints(arg0: int, arg1: int) -> List[List[float]]`
  - `GetBoundingBoxOfPattern(arg0: int) -> Dict[str, str]` / `GetBoundingBoxOfPattern() -> List[Dict[str, str]]`
  - `GetPatternPieceArea(arg0: int) -> float`
  - `GetPatternIndexW(arg0: str) -> int`
  - `GetLinkedPatternIndex(arg0: int) -> List[int]`
  - `GetLinkedPatternLists() -> str`
  - `GetUnusedSinglePatterns() -> str`
  - `GetPatternComponents(arg0: int, arg1: List[str]) -> str`
  - `SelectPatternViaIndex(arg0: int, arg1: bool) -> None`
  - `GetSelectedPattern() -> List[str]`
  - `GetSelectedPatternViaIndex(arg0: int) -> bool`
- **Geometric Utility (`utility_api`):**
  - `GetInternalShapeInformation(arg0: int) -> List[Marvelous::CloApiInternalShape]`
  - `GetIntersectionPoints(arg0: List[Marvelous::CloApiLine]) -> Marvelous::CloApiInternalShape`

#### Exact Code Architecture (Files & Signatures)
1. **`src/marvd_mcp/shared/curve_lowering.py` (New):**
   - `lower_outline_to_md_points(segments: list[SegmentSpec], *, max_chord_error_mm: float = 0.25) -> list[tuple[float, float, int]]`:
     - Supports `SegmentSpec` kinds: `"line"`, `"cubic_bezier"` (`p0, c1, c2, p3`), `"quadratic_bezier"`, `"arc"` (`center, radius, start_deg, end_deg`), `"polyline_curve"`.
     - Emits exact MD `(x_mm, y_mm, point_type)` triples using native Bezier point type `3` (or calibrated adaptive curve points type `2`) with self-intersection validation and CCW winding check (`signed_area > 0`).
   - `verify_curved_outline_readback(expected_segments, observed_points: list[list[float]], *, tolerance_mm: float = 0.5) -> dict`: compares readback from `GetPatternOutlinePoints(idx)` and `GetLineLength(idx, line_idx)` (curved arc length!) against analytic Bezier arc length (Gauss-Legendre quadrature) and `GetPatternPieceArea(idx)` against Green's theorem polygon area.
2. **`src/marvd_mcp/pattern_ops_bindings.py` (New):**
   - `pattern_ops_bindings(runtime: dict, *, profile_id: str) -> dict[str, dict[str, Any]]`: binds all 38 functions above with exact `.263` signatures, positive-index validators, and topology-invalidation flags (`invalidates_topology=True` on `DeletePatternPiece`, `CopyPatternPiece*`, `SymmetryPatternPiece`, `UnfoldPatternPiece`, `CutPatternAlongInternalShapes`, `MergeSewnPatterns`, `InstancePatternPiece`, `LayerClonePatternPiece*`).
3. **`src/marvd_mcp/adapters/pattern_ops.py` & `src/marvd_mcp/workflows/pattern_ops.py` (New):**
   - `class PatternTopologyRunner`:
     - `create_curved_pattern(name, outline_segments, *, internal_shapes=(), grain_angle_deg=None, pos_2d=None)`: creates pattern -> names -> sets grain/pos -> verifies `GetPatternOutlinePoints`, `GetPatternPieceArea`, `GetLineLength`, and internal shape count.
     - `duplicate_or_symmetry(pattern_ref, *, mode: Literal["copy", "symmetry_with_sewing", "symmetry_no_sewing", "instance", "layer_clone_under", "layer_clone_over"], offset_mm=(300.0, 0.0))`: captures `before_count` and `before_names`, invokes exact API, reads back new pattern index and `GetLinkedPatternIndex`, returns stable identity map of created piece(s).
     - `unfold_half_pattern(pattern_ref, *, fold_line_index: int, symmetric_editing: bool = True)`: verifies `area_after ≈ 2.0 * area_before` within 1% tolerance!
     - `cut_and_sew_internal_line(pattern_ref, *, internal_shape_index: int, sew_cut_edges: bool = True)`: calls `CutPatternAlongInternalShapes`, verifies `pattern_count_after == pattern_count_before + 1` and `area_sum_after ≈ area_before`.
     - `merge_panels(pattern_a, pattern_b)`: verifies seam connectivity first, calls `MergeSewnPatterns`, verifies `pattern_count_after == pattern_count_before - 1`.
     - `offset_internal_line(pattern_ref, *, line_index: int, count: int, distance_mm: float, reverse: bool = False, extend: bool = True)`: calls `OffsetAsInternalLine`, reads back `GetInternalShapeInformation`.
     - `delete_patterns_safe(pattern_refs: list[str])`: always creates a `.zprj` checkpoint first, deletes in **descending index order** (critical MD index-shift safety!), verifies exact remaining name set.
4. **Calibrate `.263` Grainline Angle Basis (`src/marvd_mcp/shared/installed_physical_calibration.json`):**
   - Add `"native_grainline_angle"` calibration record for MD `2026.1.263.59265` (measured live on an asymmetric L-shaped test panel via `SetPatternPieceGrainDirection` + `ExportOBJW` UV rotation matrix) so `shared/native_grainline.py::installed_angle_bases()` is populated out-of-the-box!

#### Offline & Live Verification (WP-3)
- Offline: `tests/test_pattern_ops.py` — test Bezier/arc lowering, CCW winding enforcement, analytic arc-length & area checks, descending-order deletion indexing, exact `.263` signature matching (including `DistribueInternalLinesbetweenSegments` typo!), and topology invalidation flags.
- Live `.263`: Build a curved bodice front (curved neckline + armhole + waist dart internal cutout), unfold along center-front fold line (`area_after == 2 * area_before`), clone symmetric back + sleeve via `SymmetryPatternPiece`, cut yoke via `CutPatternAlongInternalShapes`, verify all `GetPatternPieceArea` / `GetBoundingBoxOfPattern` / `GetLinkedPatternIndex` readbacks + 2D PNG snapshot via WP-2.

---

### WP-4: Complete Sewing, Partial Seams, Connectivity Inspection, Seamtaping & Topstitching (`pattern_api` + `utility_api`)

**Objective:** Support ALL real-world garment sewing operations: full & partial edge-to-edge seams, internal-line-to-outline seams (pockets, yokes, plackets, facings), seam connectivity graph readback without deprecated `ExportPatternJSON`, seamtaping (stay tape on bias necklines/armholes), and full topstitch styling/assignment.

**`plugin_hash` Impact:** **None** (100% host-side).

#### Verified MD `2026.1.263.59265` SDK Signatures (Verbatim)
- **Sewing & Partial Sewing (`pattern_api`):**
  - `AddSeamlinePairGroup(arg0: int, arg1: int, arg2: int, arg3: int, arg4: bool, arg5: bool) -> bool` (outline-outline)
  - `AddSeamlinePairGroup(arg0: int, arg1: int, arg2: int, arg3: int, arg4: int, arg5: bool, arg6: bool) -> bool` (outline-internal)
  - `AddSeamlinePairGroup(arg0: int, arg1: int, arg2: int, arg3: int, arg4: int, arg5: int, arg6: bool, arg7: bool) -> bool` (internal-internal)
  - `AddSeamlinePairGroupPartial(arg0: int, arg1: int, arg2: float, arg3: float, arg4: bool, arg5: int, arg6: int, arg7: float, arg8: float, arg9: bool) -> int`
  - `AddSeamlinePairGroupPartial(arg0: int, arg1: int, arg2: float, arg3: float, arg4: bool, arg5: int, arg6: int, arg7: int, arg8: float, arg9: float, arg10: bool) -> int`
  - `AddSeamlinePairGroupPartial(arg0: int, arg1: int, arg2: int, arg3: float, arg4: float, arg5: bool, arg6: int, arg7: int, arg8: int, arg9: float, arg10: float, arg11: bool) -> int`
  - *(Return enum `SeamlinePairGroupResult`: `0=SEAMLINE_PAIR_SUCCESS`, non-zero = `SEAMLINE_PAIR_ERROR_*`!)*
- **Seam Inspection & Connectivity (`pattern_api`):**
  - `GetSeamlinePairGroupCount() -> int` (bound)
  - `GetSeamlinePairGroupNameW(arg0: int) -> str`
  - `GetSeamlinePairGroupIndexFromNameW(arg0: str) -> int`
  - `GetSeamlinePairGroupListInPattern(arg0: int) -> List[int]` (bound)
  - `GetPatternGroupsBySeamlineConnectivity(_bIncludeAttachments: bool = False, _bIncludeComponents: bool = False) -> str`
  - `ExportPatternCPX(arg0: str) -> bool`
- **Seamtaping (`pattern_api`):**
  - `SetPatternPieceSeamtaping(arg0: int, arg1: int, arg2: bool) -> None`
  - `SetPatternPieceSametapingWidth(arg0: int, arg1: int, arg2: float) -> None` *(exact SDK typo `Sametaping`!)*
- **Topstitching (`pattern_api` + `utility_api` + `export_api`):**
  - `AddSeamlineTopstitch(arg0: int, arg1: float, arg2: float, arg3: int) -> bool`
  - `AddSegmentTopstitch(arg0: int, arg1: int, arg2: int) -> bool` (bound)
  - `PlaceTopstitchOnInternalLine(arg0: int, arg1: int, arg2: int, arg3: Marvelous::CloApiLine, arg4: Marvelous::CloApiAnchorPoint) -> bool`
  - `GetTopstitchStyleList() -> List[Dict[str, str]]`
  - `ImportTopStitchStyle(arg0: str) -> bool` / `ExportTopStitchStyle(arg0: str, arg1: int) -> str`
  - `GetTopstitchStyleModelType(arg0: int) -> int` / `SetTopstitchStyleModelType(arg0: int, arg1: int) -> bool`
  - `GetPatternAssignedTopstitch(arg0: int) -> List[Dict[str, str]]`
  - `GetPatternAssignedTopstitchStyle(arg0: int) -> List[Dict[str, str]]`
  - `SetPatternAssignedTopstitchStyle(arg0: int, arg1: int, arg2: int) -> None`
  - `SetPatternAssignedTopstitchZOffset(arg0: int, arg1: int, arg2: float) -> None` / `GetPatternAssignedTopstitchZOffset(arg0: int, arg1: int) -> float`
  - `SetPatternAssignedTopstitchCurved(arg0: int, arg1: int, arg2: bool) -> None` / `IsPatternAssignedTopstitchCurved(arg0: int, arg1: int) -> bool`
  - `SetPatternAssignedTopstitchCurvedLength(arg0: int, arg1: int, arg2: int) -> None` / `GetPatternAssignedTopstitchCurvedLength(arg0: int, arg1: int) -> int`
  - `SetPatternAssignedTopstitchCurvedRightAngled(arg0: int, arg1: int, arg2: bool) -> None` / `IsPatternAssignedTopstitchCurvedRightAngled(arg0: int, arg1: int) -> bool`
  - `SetPatternAssignedTopstitchExtendStart(arg0: int, arg1: int, arg2: bool) -> None` / `IsPatternAssignedTopstitchExtendStart(arg0: int, arg1: int) -> bool`
  - `SetPatternAssignedTopstitchExtendEnd(arg0: int, arg1: int, arg2: bool) -> None` / `IsPatternAssignedTopstitchExtendEnd(arg0: int, arg1: int) -> bool`
  - `SetTopStitchName(arg0: int, arg1: str) -> None`
  - `SetTopStitchColor(arg0: int, arg1: int, arg2: int, arg3: int, arg4: int, arg5: int) -> None` / `GetTopStitchColor(arg0: int, arg1: int) -> Marvelous::CloApiRgba`
  - `SetTopStitchNumberOfLines(arg0: int, arg1: int, arg2: int) -> None` / `GetTopStitchNumberOfLines(arg0: int, arg1: int) -> int`
  - `SetTopStitchDistanceValue(arg0: int, arg1: int, arg2: float) -> None` / `GetTopStitchDistanceValue(arg0: int, arg1: int) -> float`
  - `SetTopStitchWidthValue(arg0: int, arg1: int, arg2: float) -> None` / `GetTopStitchWidthValue(arg0: int, arg1: int) -> float`
  - `SetTopStitchOffsetIndex(arg0: int, arg1: int) -> None` / `GetTopStitchOffsetIndex(arg0: int) -> int`
  - `GetTopStitchOffsetValue(arg0: int) -> float` *(read-only in `.263`; set offset via `SetTopStitchOffsetIndex`)*
  - `SetTopStitchOpacity(arg0: int, arg1: int, arg2: int) -> None` / `GetTopStitchOpacity(arg0: int, arg1: int) -> int`

#### Exact Code Architecture (Files & Signatures)
1. **`src/marvd_mcp/sewing_ops_bindings.py` (New):**
   - Binds all 3 overloads of `AddSeamlinePairGroupPartial` with `"SeamlineResultCode"` return rule (explicitly mapping `0 -> ok` and non-zero -> `SeamlinePairGroupResult` enum name), plus all seamtaping, connectivity, and topstitch APIs above.
   - Pins exact spelling `SetPatternPieceSametapingWidth`.
2. **`src/marvd_mcp/adapters/sewing_ops.py` & `src/marvd_mcp/workflows/sewing_ops.py` (New):**
   - `class SewingAndTopstitchRunner`:
     - `sew_partial(pattern_a, line_a, interval_a=(0.0, 1.0), rev_a=False, pattern_b=..., line_b=..., interval_b=(0.0, 1.0), rev_b=False, *, internal_a=None, internal_b=None, allow_length_mismatch_ratio=1.35)`:
       - Pre-checks `modal_hazards.modal_hazard` (blocks self-sew and invalid intervals), reads actual line lengths via `GetLineLength`, computes physical arc-length ratio `(len_a * span_a) / (len_b * span_b)` and warns/refuses extreme accidental distortion unless `gather_or_ease=True`, invokes exact overload, checks `result == 0`, verifies `GetSeamlinePairGroupCount` incremented and both patterns appear in `GetPatternGroupsBySeamlineConnectivity()`.
     - `inspect_seam_topology()`: replaces deprecated `ExportPatternJSON` dependency completely! Combines `GetPatternGroupsBySeamlineConnectivity(True, True)` + `GetSeamlinePairGroupCount` + `GetSeamlinePairGroupListInPattern` + `ExportPatternCPX` binary seam parser (`seam_relation_pattern_cpx` already calibrated in `installed_physical_calibration.json`!) to return complete `{groups, connected_components, isolated_panels, seam_endpoints}`.
     - `apply_seamtaping(pattern_ref, line_index, *, enabled=True, width_mm=10.0)`: invokes `SetPatternPieceSeamtaping` + `SetPatternPieceSametapingWidth`.
     - `configure_and_apply_topstitch(style_index, *, target: Literal["segment", "seamline", "internal_line"], color_rgba=None, lines=None, width_mm=None, distance_mm=None, offset_mm=None, z_offset_mm=None, ...)`: updates style properties (`colorwayIndex=0`), assigns topstitch, verifies via `GetPatternAssignedTopstitch` and `GetTopStitch*` getters.

#### Offline & Live Verification (WP-4)
- Offline: `tests/test_sewing_ops.py` — test all 3 partial-sew overloads, `SeamlineResultCode(0)` vs error enum mapping (`1..7`), self-sew refusal, arc-length ease/gather guard, `Sametaping` exact spelling, and CPX + connectivity graph topology inspection.
- Live `.263`: Sew sleeve cap (partial multi-segment seam with ease ratio ~1.08) to curved front/back armholes, sew patch pocket edges to front internal lines, apply 10mm stay tape to neckline, apply twin-needle contrasting topstitch along hem and pocket -> verify `GetSeamlinePairGroupCount`, `GetPatternGroupsBySeamlineConnectivity`, `GetPatternAssignedTopstitch`, and visual close-up PNG via WP-2.

---

### WP-5: Complete Fabric Management, `.zfab` Physics, PBR Materials, Textures & Substance (`fabric_api` 6/107 -> Complete)

**Objective:** Give full programmatic control over garment look AND physical behavior: creating/deleting/assigning fabrics, editing `.zfab` mechanical physics (stretch/bending/shear/weight/friction/thickness) inside unified V4, setting PBR base color + all 6 texture maps + intensities + roughness/metalness/opacity/displacement + UV texture transform/scale + Substance `.sbsar` import.

**`plugin_hash` Impact:** **None** (100% host-side).

#### Verified MD `2026.1.263.59265` SDK Signatures (Verbatim)
- **Fabric Catalog & Pattern Assignment (`fabric_api` + `pattern_api`):**
  - `AddFabricW(arg0: str) -> int`
  - `DeleteFabric(arg0: int) -> bool`
  - `ReplaceFabric(arg0: int, arg1: str) -> bool` (bound)
  - `ExportZFabW(arg0: str, arg1: int) -> str` (bound)
  - `AssignFabricToPattern(arg0: int, arg1: int, arg2: int) -> bool` (`assignOption`: `1=current_colorway`, `2=all_unlinked`, `3=all_linked`)
  - `SetPatternPieceFabricIndex(arg0: int, arg1: int) -> None` / `GetPatternPieceFabricIndex(arg0: int) -> int`
  - `GetFabricCount(_bCurrentColorway: bool = True) -> int`
  - `GetFabricIndexW(arg0: str) -> int`, `GetFabricNameW(arg0: int) -> str`, `SetFabricNameW(arg0: int, arg1: str) -> None` (bound)
  - `GetFabricInfoW(arg0: int) -> str`, `GetFabricInformationW(arg0: int) -> Dict[str, str]`, `SetFabricInformationW(arg0: int, arg1: Dict[str, str]) -> None`
  - `GetFabricLength(arg0: int) -> float`, `GetFabricStyleNameList() -> List[str]`, `GetCurrentFabricIndex() -> int`, `SetCurrentFabricIndex(arg0: int) -> bool`, `GetPrimaryFabric() -> int`
- **PBR Color, Material Type, Front/Back/Side & Texture Maps (`fabric_api`):**
  - `SetFabricPBRMaterialBaseColor(arg0: int, arg1: int, arg2: float, arg3: float, arg4: float, arg5: float) -> bool` (and hex overload `(arg0: int, arg1: int, arg2: str) -> bool`)
  - `GetFabricPBRMaterialBaseColor(arg0: int, arg1: int) -> Tuple[float, float, float, float]`
  - `SetMaterialType(arg0: int, arg1: int, arg2: int) -> None` / `GetMaterialType(arg0: int, arg1: int) -> int`
  - `SetUseSameColorAsFront(arg0: int, arg1: int, arg2: bool) -> None` / `GetUseSameColorAsFront(arg0: int, arg1: int) -> bool`
  - `SetUseSameMaterialAsFront(arg0: int, arg1: int, arg2: bool) -> None` / `GetUseSameMaterialAsFront(arg0: int, arg1: int) -> bool`
  - `SetBaseTextureMapImageGivenFilePathW(arg0: str, arg1: int) -> None` / `GetBaseTextureMapImageFilePathW(arg0: int) -> str`
  - `SetNormalMapImageGivenFilePathW(arg0: str, arg1: int) -> None` / `GetNormalMapImageFilePathW(arg0: int) -> str`
  - `SetNormalMapIntensity(arg0: int, arg1: int, arg2: float) -> None` / `GetNormalMapIntensity(arg0: int, arg1: int) -> float`
  - `SetRoughnessMapImageGivenFilePathW(arg0: str, arg1: int) -> None` / `GetRoughnessMapImageFilePathW(arg0: int) -> str`
  - `SetRoughnessType(arg0: int, arg1: int, arg2: int) -> None` / `GetRoughnessType(arg0: int, arg1: int) -> int`
  - `SetRoughnessValueIntensity(arg0: int, arg1: int, arg2: int) -> None` / `GetRoughnessValueIntensity(arg0: int, arg1: int) -> int`
  - `SetRoughnessValueMapIntensity(arg0: int, arg1: int, arg2: int) -> None` / `GetRoughnessValueMapIntensity(arg0: int, arg1: int) -> int`
  - `SetRoughnessValueMapInvert(arg0: int, arg1: int, arg2: bool) -> None` / `IsRoughnessValueMapInvert(arg0: int, arg1: int) -> bool`
  - `SetReflectionIntensity(arg0: int, arg1: int, arg2: float) -> None` / `GetReflectionIntensity(arg0: int, arg1: int) -> float`
  - `SetReflectionRoughness(arg0: int, arg1: int, arg2: float) -> None` / `GetReflectionRoughness(arg0: int, arg1: int) -> float`
  - `SetMetalness(arg0: int, arg1: int, arg2: float) -> None` / `GetMetalness(arg0: int, arg1: int) -> float`
  - `SetMetalnessMapImageGivenFilePathW(arg0: str, arg1: int) -> None` / `GetMetalnessMapImageFilePathW(arg0: int) -> str`
  - `SetOpacityIntensity(arg0: int, arg1: int, arg2: float) -> None` / `GetOpacityIntensity(arg0: int, arg1: int) -> float`
  - `SetOpacityMapImageGivenFilePathW(arg0: str, arg1: int) -> None` / `GetOpacityMapImageFilePathW(arg0: int) -> str`
  - `SetDisplacementMapImageGivenFilePathW(arg0: str, arg1: int) -> None` / `GetDisplacementMapImageFilePathW(arg0: int) -> str`
  - `SetPBRMaterialDisplacementMap(arg0: int, arg1: str) -> bool`
  - `SetPBRMaterialDisplacementMapValue(arg0: int, arg1: float, arg2: float, arg3: float, arg4: float, arg5: bool) -> bool` / `GetPBRMaterialDisplacementMapValue(arg0: int) -> Tuple[float, float, float, float, bool]`
  - `AutoGenerateFabricNormalMap(arg0: int, arg1: int) -> None` (and Roughness/Opacity/Displacement equivalents + `DeleteFabric*Map`)
- **Texture Mapping, AOP Transform, `.zfab` Creation & Substance (`fabric_api` + `utility_api`):**
  - `SetTextureMapping(arg0: int, arg1: int) -> None` / `GetFabricTextureMappingType(arg0: int) -> int`
  - `AddTextureToPatterns(_imageFilePath: str, _colorwayIndex: int, _fabricIndex: int, _styleChipIndex: int, _aopMode: int = 0, _materialSide: int = 0) -> str`
  - `TransformAOPOnFabric(_aopMode: int, _colorwayIndex: int, _fabricIndex: int, _styleChipIndex: int, _transformOptions: Marvelous::TransformOptions, _materialSide: int = 0) -> str`
  - `CreateZfabFromTextures(arg0: str, arg1: str, arg2: str, arg3: str, arg4: str, arg5: str, arg6: str) -> bool`
  - `CombineZfab(arg0: str, arg1: str, arg2: str) -> None`
  - `ImportSubstanceFileW(arg0: int, arg1: str) -> bool` / `ImportSubstanceFileAsFaceTypeW(arg0: int, arg1: str, arg2: str) -> bool`
  - `SetSubstancePreset(arg0: int, arg1: int, arg2: int) -> None` / `SetSubstanceResolution(arg0: int, arg1: int, arg2: int) -> None`
  - `GetMaterialProperties(arg0: int, arg1: int, arg2: Marvelous::ObjectBrowserContextOptions, arg3: Marvelous::MaterialPropertyOptions) -> Marvelous::MaterialPropertyOptions`
  - `SetMaterialProperties(arg0: int, arg1: int, arg2: Marvelous::ObjectBrowserContextOptions, arg3: Marvelous::MaterialPropertyOptions, arg4: Marvelous::MaterialPropertyOptions) -> str`
  - `GetMaterialTextureTransformations(arg0: int, arg1: int, arg2: Marvelous::ObjectBrowserContextOptions, arg3: Marvelous::PropertyEditorContextOptions) -> Marvelous::TransformOptions`
  - `SetMaterialTextureTransformations(arg0: int, arg1: int, arg2: Marvelous::ObjectBrowserContextOptions, arg3: Marvelous::PropertyEditorContextOptions, arg4: Marvelous::TransformOptions) -> None`

#### Exact Code Architecture (Files & Signatures)
1. **`src/marvd_mcp/material_ops_bindings.py` (New):**
   - Binds all 56 fabric/material APIs above with exact `.263` signatures, `PathSpec` input validation for texture/zfab/sbsar paths (verifying `IsReadableImageFormatW` or extension check), and nested `option_fields` for `TransformOptions`, `ObjectBrowserContextOptions`, `PropertyEditorContextOptions`, `MaterialPropertyOptions`.
2. **`src/marvd_mcp/adapters/material_ops.py` & `src/marvd_mcp/workflows/material_ops.py` (New):**
   - `class MaterialAuthoringRunner`:
     - `create_or_update_fabric(name, *, base_zfab=None, physics_overrides=None, base_color_rgba=None, base_color_hex=None, maps: dict[str, Path] = {}, roughness=None, metalness=None, normal_intensity=None, opacity=None, texture_transform=None, assign_to_patterns=())`:
       1. If `physics_overrides` is supplied (e.g., `stretch_weft`, `stretch_warp`, `bending_weft`, `bending_warp`, `shear`, `density`, `friction`, `thickness_mm`), uses existing `src/marvd_mcp/fabric_physics.py` to generate a staged `.zfab` (exported from `base_zfab` or current fabric via `ExportZFabW`, patched cleanly in CLOFAB XML/binary format, SHA-256 verified) and loads it via `AddFabricW` or `ReplaceFabric`.
       2. Applies PBR color (`SetFabricPBRMaterialBaseColor`), all texture maps (`Set*MapImageGivenFilePathW`), scalar intensities, and `SetMaterialTextureTransformations` (`TransformOptions`).
       3. Assigns to requested patterns via `AssignFabricToPattern(fabric_idx, pattern_idx, 1)`.
       4. Performs full readback (`GetFabricNameW`, `GetFabricPBRMaterialBaseColor`, `Get*MapImageFilePathW`, `GetMetalness`, `GetNormalMapIntensity`, `GetOpacityIntensity`, `GetFabricIndexForPattern`) so every written material property is verified!
     - `import_substance_material(fabric_index, sbsar_path, *, preset=0, resolution=1024)`: calls `ImportSubstanceFileW`, `SetSubstancePreset`, `SetSubstanceResolution`.
     - `create_zfab_package(output_zfab, *, diffuse, normal, roughness, metalness, opacity, displacement)`: wraps `CreateZfabFromTextures` + validates output `.zfab` non-empty zip/archive header.
3. **Unify `md_fabric_physics` in V4 (`src/marvd_mcp/server.py`):**
   - Ensure `md_fabric_physics` works directly in V4 mode with optional `apply_to_fabric_index: int | None` that invokes `ExportZFabW` -> patch -> `ReplaceFabric` -> readback in one atomic broker job!

#### Offline & Live Verification (WP-5)
- Offline: `tests/test_material_ops.py` — test all 56 binding signatures against `.263`, `.zfab` physics roundtrip + SHA-256 check, nested `MaterialPropertyOptions` + `TransformOptions` encoding, and readback mismatch detection.
- Live `.263`: Create 2 distinct fabrics (navy cotton poplin + tan ribbed knit via `.zfab` physics override + PNG diffuse/normal/roughness maps + texture tile scaling), assign to bodice vs cuff/collar, read back all PBR getters + `GetFabricIndexForPattern` + export OBJ+MTL + capture 3D PNG snapshot verifying visual material differentiation.

---

### WP-6: Complete Simulation Controls, Garment Physics/Constraints & Real Adaptive Draping

**Objective:** Replace the unconditional `ADAPTIVE_SOURCE_GAPS` stub (`src/marvd_mcp/garment_simulation.py:48-53`) with a real closed-loop physical draping & auto-repair engine, and bind ALL per-pattern physics constraints (freeze, lock, strengthen, solidify, layer, particle distance, collision thickness, shrinkage, elastic, wind, solver config).

**`plugin_hash` Impact:** **None** (100% host-side).

#### Verified MD `2026.1.263.59265` SDK Signatures (Verbatim)
- **Per-Pattern Physics, Layering, Activation & Constraints (`pattern_api`):**
  - `ActivateAllPatterns(arg0: bool, arg1: bool) -> bool`
  - `SetPatternFreeze(arg0: int, arg1: bool) -> None`
  - `SetPatternLock(arg0: int, arg1: bool) -> None`
  - `SetPatternHide3D(arg0: int, arg1: bool) -> None`
  - `SetPatternArchiveState(arg0: int, arg1: bool) -> None` / `GetPatternArchiveState(arg0: int) -> bool`
  - `SetPatternStrengthen(arg0: int, arg1: bool) -> None`
  - `SetPatternPieceSolidify(arg0: int, arg1: bool) -> None` / `IsPatternPieceSolidify(arg0: int) -> bool`
  - `SetPatternPieceSolidifyStrengthen(arg0: int, arg1: float) -> None` / `GetPatternPieceSolidifyStrengthen(arg0: int) -> float`
  - `GetPatternLayer(arg0: int) -> int` / `SetPatternLayer(arg0: int, arg1: int) -> None`
  - `GetParticleDistanceOfPattern(arg0: int) -> float` / `SetParticleDistanceOfPattern(arg0: int, arg1: float) -> None` / `SetParticleDistanceOfPatterns(arg0: float) -> None`
  - `GetAddlThicknessCollisionValue(arg0: int) -> float` / `SetAddlThicknessCollision(arg0: int, arg1: float) -> None`
  - `GetShrinkagePercentage(arg0: int) -> Dict[str, str]` / `SetWidthShrinkagePercentage(arg0: int, arg1: float) -> None` / `SetHeightShrinkagePercentage(arg0: int, arg1: float) -> None`
  - `SetPatternPieceElastic(arg0: int, arg1: int, arg2: bool) -> None`
  - `SetPatternPieceElasticStrength(arg0: int, arg1: int, arg2: float) -> None`
  - `SetPatternPieceElasticStrengthRatio(arg0: int, arg1: int, arg2: int) -> None`
  - `SetPatternPieceElasticSegmentLength(arg0: int, arg1: int, arg2: float) -> None`
  - `SetPatternPieceElasticTotalLength(arg0: int, arg1: int, arg2: float) -> None`
  - `GetHiResTolerance(arg0: int) -> List[float]` / `SetHiResTolerance(arg0: int, arg1: float, arg2: float) -> bool`
  - `GetPinListSize() -> int` / `RemovePin() -> bool` / `RemoveAllPins() -> bool`
- **Solver, Ground, Gravity, Wind & Reset (`utility_api`):**
  - `SetSimulationQuality(arg0: int, arg1: int) -> None` / `GetSimulationQuality() -> Tuple[int, int]` (bound; default CPU `[0, 0]`)
  - `Simulate(arg0: int) -> bool` (bound)
  - `ResetClothArrangement() -> None`
  - `SetSimulationGravity(arg0: float) -> None`
  - `SetSimulationAirDamping(arg0: float) -> None`
  - `SetSimulationTimeStep(arg0: float) -> None`
  - `SetSimulationCGFinishCondition(arg0: int) -> None`
  - `SetSimulationCGIterationCount(arg0: int) -> None`
  - `SetSimulationCGResidual(arg0: float) -> None`
  - `SetSimulationGroundCollision(arg0: bool) -> None`
  - `SetSimulationGroundHeight(arg0: float) -> None`
  - `SetSimulationLayerBasedCollisionDetection(arg0: bool) -> None`
  - `SetSimulationNonlinearSimulation(arg0: bool) -> None`
  - `SetSimulationNumberOfCPUInUse(arg0: int) -> None`
  - `SetSimulationNumberOfSimulation(arg0: int) -> None`
  - `SetSimulationSelfCollisionAvoidanceStiffness(arg0: float) -> None`
  - `SetSimulationSelfCollisionIterationCount(arg0: int) -> None`
  - `SetWindActive(arg0: bool) -> None` / `GetWindActive() -> bool`
  - `SetWindControllerSettings(arg0: int, arg1: Marvelous::WindControllerOptions) -> bool` / `GetWindControllerSettings(arg0: int) -> Marvelous::WindControllerOptions`
  - `SetWindPosition(arg0: float, arg1: float, arg2: float) -> None` / `GetWindPosition() -> List[float]`
  - `SetWindRotation(arg0: float, arg1: float, arg2: float) -> None` / `GetWindRotation() -> List[float]`
  - `AddPinsForFabricValidation(arg0: float, arg1: float, arg2: float, arg3: float) -> bool`

#### Exact Code Architecture (Files & Signatures)
1. **`src/marvd_mcp/physics_bindings.py` (New):**
   - Binds all 45 physics/solver/wind APIs above with exact `.263` signatures, safe finite-float/range validators (`particle_distance_mm in [2.0, 100.0]`, `shrinkage_pct in [50.0, 150.0]`, `collision_thickness_mm in [0.5, 20.0]`, `layer in [-10, 10]`, `timestep in [0.001, 0.05]`), and `WindControllerOptions` struct fields.
2. **`src/marvd_mcp/workflows/adaptive_drape.py` (New — Replaces `ADAPTIVE_SOURCE_GAPS` Refusal):**
   - `class AdaptiveDrapeRunner`:
     - Inputs: `DrapeSchedule(stages=[Stage(name="coarse_strengthen", pd_mm=20.0, strengthen=True, steps_per_window=10, max_windows=6, target_disp_mm=0.5), Stage(name="release_settle", pd_mm=15.0, strengthen=False, steps_per_window=14, max_windows=10, target_disp_mm=0.15), Stage(name="high_res_finish", pd_mm=5.0, strengthen=False, steps_per_window=10, max_windows=8, target_disp_mm=0.05)])`.
     - Execution Loop (per stage):
       1. Saves stage checkpoint `.zprj` via `ExportZPrjW` before mutating PD/physics.
       2. Forces `SetSimulationQuality(0, 0)` (verified CPU mode), enables `SetSimulationLayerBasedCollisionDetection(True)` when `distinct_layers > 1`, sets per-pattern `SetParticleDistanceOfPattern` + `SetPatternStrengthen` + `SetAddlThicknessCollision`.
       3. Runs bounded `Simulate(window_steps)` chunks.
       4. After each window, calls `SignedSettlingCollisionObserver` (existing 3-export signed body + inter-panel + per-panel self-collision observer) AND computes vertex displacement norm `max_step_disp_mm` + UV barycentric strain ratio `max_strain_pct` (from existing `artifacts/mesh_observation.py` + `installed_physical_calibration.json`'s verified `.263` `uv_native_mapping`!).
       5. **Automatic Bounded Repair (max 2 retries per stage):**
          - If `body_clear is False` (avatar poke-through): restore pre-stage checkpoint -> increase `SetAddlThicknessCollision(+1.5 mm)` + temporary `SetPatternStrengthen(True)` -> re-drape!
          - If `inter_panel_clear is False` (layer penetration): ensure strict layer ordering (`SetPatternLayer(inner, 0)`, `SetPatternLayer(outer, 1)`) + `SetSimulationLayerBasedCollisionDetection(True)` -> re-drape!
          - If blowup (`max_strain_pct > 250%` or non-finite vertices or exploded bbox > `3x` avatar height): immediately rollback to last valid stage checkpoint and return `status="failed", reason_code="SIMULATION_BLOWUP_ROLLED_BACK"` (never silently accept exploded cloth!).
       6. When `settled is True and collisions_clear is True`: advances to next finer PD stage (or finishes and captures final multi-view PNG via WP-2).
3. **`src/marvd_mcp/garment_simulation.py:48-53` & `src/marvd_mcp/workflows/simulation.py:859-889`:**
   - Wire `adaptive_simulation_phase` directly to `AdaptiveDrapeRunner` when `.263` `installed_physical_calibration.json` (`pattern_2d_linear`, `uv_native_mapping`, `coordinates`) and `SignedSettlingCollisionObserver` are present — eliminating the unconditional `ADAPTIVE_SOURCE_GAPS` failure!
4. **Standalone GPU `[0, 1]` Qualification Probe (`scripts/probe_263_gpu_sim.py`):**
   - Separate opt-in diagnostic script testing `SetSimulationQuality(0, 1)` on `.263` for 5 repeated runs (checking crash-freedom, step completion, and numerical parity with CPU `[0, 0]`). CPU `[0, 0]` remains the default until GPU passes this probe with 0 faults.

#### Offline & Live Verification (WP-6)
- Offline: `tests/test_adaptive_drape.py` — test all 45 physics binding signatures, staged PD progression (`20 -> 15 -> 5mm`), automatic poke-through repair + layer collision repair, blowup rollback to last valid checkpoint, `budget_exhausted` stop condition, and `WindControllerOptions` encoding.
- Live `.263`: Drape a 2-layer outfit (inner tank layer 0 + outer elastic pleated skirt layer 1 + active wind controller) using `AdaptiveDrapeRunner` -> assert `settled == True`, `body_clear == True`, `inter_panel_clear == True`, `self_collision_clear == True`, `max_strain_pct < 35%`, and inspect final 4-view PNGs.

---

### WP-7: Trims, Buttons, Buttonholes, Zippers & Graphics End-to-End (`pattern_api` + `utility_api` + `import_api`)

**Objective:** Turn buttons, buttonholes, zippers, 3D trims, and decals/graphics from unverified isolated stubs into complete, readback-verified garment construction tools.

**`plugin_hash` Impact:** **None** (100% host-side).

#### Verified MD `2026.1.263.59265` SDK Signatures (Verbatim)
- **Buttons & Buttonholes (`pattern_api` + `utility_api`):**
  - `AddButtonToPattern(arg0: int, arg1: float, arg2: float, arg3: float) -> bool`
  - `AddButtonHoleToPattern(arg0: int, arg1: float, arg2: float, arg3: float) -> bool`
  - `DistributeButtonPairsOnEdge(arg0: int, arg1: int, arg2: int, arg3: int, arg4: float, arg5: int, arg6: float, arg7: float, arg8: Marvelous::ButtonPairPlacementOption) -> str`
  - `PlaceButtonPairsOnEdge(arg0: int, arg1: int, arg2: int, arg3: int, arg4: float, arg5: List[float], arg6: Marvelous::ButtonPairPlacementOption) -> str`
  - `CreateButtonholesForButtonHeads() -> int`
  - `ConvertTrimsToButtons(arg0: int, arg1: bool) -> int`
  - `FastenButtons(arg0: float) -> int` / `UnfastenAllButtons() -> int`
  - `GetButtonHeadStyleListWithIndex() -> str` / `OpenButtonHeadStyleFileByIndex(arg0: str, arg1: int) -> bool`
  - `GetButtonHeadStyleColor(arg0: int, arg1: int) -> Marvelous::CloApiRgba` / `SetButtonHeadStyleColor(arg0: int, arg1: int, arg2: int, arg3: int, arg4: int, arg5: int) -> None` *(6 int args)*
  - `GetButtonHoleStyleColor(arg0: int, arg1: int) -> Marvelous::CloApiRgba` / `SetButtonHoleStyleColor(arg0: int, arg1: int, arg2: int, arg3: int, arg4: int) -> None` *(5 int args!)*
  - `GetButtonPairInfoAsJson(arg0: float, arg1: float) -> str`
- **Zippers (`utility_api`):**
  - `GenerateZippersFromObj(_outputFilePathWithExt: str, _options: Marvelous::ObjRegisterOptions, _zipperIndex: int = -1) -> bool`
  - `GetZipperStyleName(arg0: int) -> str` / `SetZipperStyleName(arg0: int, arg1: str) -> None`
  - `GetZipperStyleAssetType(arg0: int) -> int` / `SetZipperStyleAssetType(arg0: int, arg1: int) -> None`
  - `GetZipperStyleFunctionType(arg0: int) -> int` / `SetZipperStyleFunctionType(arg0: int, arg1: int) -> None`
  - `GetZipperStyleTeethType(arg0: int) -> int` / `SetZipperStyleTeethType(arg0: int, arg1: int) -> None`
  - `GetZipperStyleTeethWidth(arg0: int) -> float` / `SetZipperStyleTeethWidth(arg0: int, arg1: float) -> None`
  - `GetZipperStyleTapeThickness(arg0: int) -> float` / `SetZipperStyleTapeThickness(arg0: int, arg1: float) -> None`
  - `GetZipperStyleWeight(arg0: int) -> float` / `SetZipperStyleWeight(arg0: int, arg1: float) -> None`
  - `SetZipperSliderStyle(arg0: int, arg1: str) -> None`, `SetZipperPullerStyle(arg0: int, arg1: str) -> None`, `SetZipperTopStopperStyle(arg0: int, arg1: str) -> None`, `SetZipperBottomStopperStyle(arg0: int, arg1: str) -> None`
- **3D Trims (`import_api` + `utility_api`):**
  - `ImportTrim(arg0: str, arg1: bool) -> None` (bound)
  - `GetTrimStyleCount(arg0: bool) -> int`, `GetTrimStyleIndex(arg0: str) -> int`, `GetTrimStyleName(arg0: int) -> str`, `GetTrimStyleListWithIndex() -> str` (bound)
  - `OpenTrimStyleFileByIndex(arg0: str, arg1: int) -> bool`
  - `GetTrimStyleColor(arg0: int, arg1: int) -> Marvelous::CloApiRgba` / `SetTrimStyleColor(arg0: int, arg1: int, arg2: int, arg3: int, arg4: int, arg5: int) -> None`
  - `GetTrimMaterialProperties(arg0: int, arg1: int) -> Dict[str, str]` / `SetTrimMaterialProperties(arg0: int, arg1: int, arg2: Dict[str, str]) -> None`
  - `SetTrimDisplaySettings(arg0: int, arg1: bool) -> None`
- **Graphics / Prints / Decals (`import_api` + `pattern_api` + `utility_api`):**
  - `ImportGraphicStyleFromImage(arg0: str) -> bool` (bound), `AddGraphicStyleFromImageFile(arg0: str, arg1: int) -> bool`
  - `AddGraphicStyleToPattern(arg0: int, arg1: int, arg2: float, arg3: float, arg4: float, arg5: float, arg6: int, arg7: float, arg8: float) -> bool` (bound)
  - `AddGraphicStyleToPatternV2(arg0: int, arg1: int, arg2: float, arg3: float, arg4: float, arg5: float, arg6: int, arg7: float, arg8: float) -> str` (bound)
  - `PlaceGraphicOnInternalShape(_colorwayIndex: int, _graphicStyleIndex: int, _shapeName: str, _face: int = 0, _zOffset: float = 0.0) -> bool`
  - `RepositionGraphicByAnchor(arg0: int, arg1: int, arg2: int, arg3: Marvelous::CloApiAnchorPoint, arg4: float, arg5: float) -> bool`
  - `CopyGraphicStyle(arg0: int) -> int`, `RemoveGraphicStyle(arg0: int) -> str` (and 4-arg overload `(arg0: int, arg1: int, arg2: int, arg3: int) -> str`), `ReplaceGraphicStyleFromImageW(arg0: int, arg1: str, arg2: int) -> bool`
  - `DrawInternalLinesAroundGraphic(arg0: int, arg1: Marvelous::CloApiGraphicPlacementPoints) -> Marvelous::CloApiInternalShape`
  - `GetGraphicStyleDimensions(arg0: int) -> Marvelous::CloApiGraphicDimensions`, `SetGraphicStyleDimensions(arg0: int, arg1: float, arg2: float) -> None`, `SetGraphicStyleDimensionsOnPattern(arg0: int, arg1: int, arg2: int, arg3: float, arg4: float) -> bool`, `SetGraphicStylePositionOnPattern(arg0: int, arg1: int, arg2: int, arg3: float, arg4: float) -> bool`, `GetGraphicStylePosition(arg0: int, arg1: bool) -> Dict[int, List[List[float]]]`, `GetGraphicStylePlacementPoints(arg0: int, arg1: int, arg2: int, arg3: bool) -> Marvelous::CloApiGraphicPlacementPoints`, `GetGraphicStylePatternPieceIndices(arg0: int) -> List[int]`, `SetGraphicStyleColor(arg0: int, arg1: float, arg2: float, arg3: float, arg4: float) -> bool`, `SetGraphicStyleName(arg0: int, arg1: str) -> None`, `SetGraphicStyleLocked(arg0: int, arg1: bool) -> None`, `SetGraphicBaseColorMapTexture(arg0: str, arg1: int) -> None`, `SetGraphicNormalMapTexture(arg0: int, arg1: str) -> None`, `SetGraphicRoughnessMapTexture(arg0: int, arg1: str) -> None`, `SetGraphicMetalnessMapTexture(arg0: int, arg1: str) -> None`, `SetGraphicOpacityMapTexture(arg0: int, arg1: str) -> None`, `SetGraphicDisplacementMapTexture(arg0: int, arg1: str) -> None`.

#### Exact Code Architecture (Files & Signatures)
1. **`src/marvd_mcp/hardware_bindings.py` (New):**
   - Binds all 58 button/zipper/trim/graphic APIs above with exact `.263` signatures, `ButtonPairPlacementOption` + `ButtonPairEdgeOrigin` + `ObjRegisterOptions` + `ZipperObjectType` + `ZipperScaleUnit` + `CloApiAnchorPoint` + `CloApiRgba` schemas, and `JsonSuccessPayload` return rules.
2. **`src/marvd_mcp/adapters/hardware_graphics.py` & `src/marvd_mcp/workflows/hardware_graphics.py` (New):**
   - `class HardwareAndGraphicsRunner`:
     - `place_button_placket(button_pattern, button_line, hole_pattern, hole_line, *, inset_mm=15.0, count=6, start_offset_mm=20.0, end_offset_mm=20.0, option: ButtonPairPlacementSpec, fasten_tolerance_mm=20.0)`: calls `DistributeButtonPairsOnEdge` (or `PlaceButtonPairsOnEdge` for explicit distances), parses returned JSON status, invokes `FastenButtons(fasten_tolerance_mm)`, reads back `GetButtonPairInfoAsJson` to confirm fastened pair count == `count`.
     - `register_custom_zipper(obj_path, *, object_type: str, scale_unit="ZIPPER_SCALE_MM", teeth_width_mm=None, tape_thickness_mm=None, zipper_index=-1)`: builds `ObjRegisterOptions`, calls `GenerateZippersFromObj`, applies style setters and reads back `GetZipperStyle*`.
     - `place_and_verify_graphic(pattern_ref, image_path, *, x_mm, y_mm, width_mm, height_mm, rotation_deg=0.0, face="front", z_offset_mm=0.0, anchor=None, pbr_maps={})`: uses `MD2026.1.263` face mapping (`both=0, front=1, back=2`), imports image via `AddGraphicStyleFromImageFile` (diffing `GetGraphicStyleListWithIndex` before/after via `catalog_addition`), places via `AddGraphicStyleToPatternV2` (or `PlaceGraphicOnInternalShape`), verifies `GetTotalGraphicItemQuantity` incremented + `GetGraphicStylePatternPieceIndices` contains `pattern_index` + `GetGraphicStyleDimensionsOnPattern` matches target `width_mm`/`height_mm`.
3. **Wire Existing Bound Advanced Profiles (`src/marvd_mcp/domain_runtime.py`):**
   - Register domain `"hardware_graphics"` with profiles `buttons`, `zippers`, `trims`, `graphics`.

#### Offline & Live Verification (WP-7)
- Offline: `tests/test_hardware_graphics.py` — test all 58 binding signatures against `.263`, 5-arg vs 6-arg button color signatures, `ButtonPairPlacementOption` + `ObjRegisterOptions` nested enum encoding, `MD2026.1.263` face mapping, and graphic catalog diffing.
- Live `.263`: On a front placket shirt fixture, distribute 5 button+buttonhole pairs, fasten them (`FastenButtons` returns `5`), place a chest PNG graphic on `face="front"` with `face_mapping="MD2026.1.263"`, import an OBJ trim, read back `GetButtonPairInfoAsJson` + `GetGraphicStyleDimensionsOnPattern` + front/back `ExportStdViewImage` PNGs (proving graphic appears ONLY on front face!).

---

### WP-8: Avatar, Pose, Body Measurements & Real 3D Arrangement / Landmark Provider (`import_api` + `export_api` + `pattern_api` + `utility_api`)

**Objective:** Replace the empty `installed_landmark_frames() -> ()` stub (`src/marvd_mcp/shared/native_semantic_arrangement.py:71-73`) with a real live `.263` avatar-measurement + mesh-derived landmark frame provider, and bind complete avatar/pose/arrangement control.

**`plugin_hash` Impact:** **None** (100% host-side).

#### Verified MD `2026.1.263.59265` SDK Signatures (Verbatim)
- **Avatar & Pose Lifecycle (`import_api` + `export_api` + `utility_api`):**
  - `ImportAvatar(arg0: str, arg1: Marvelous::ImportExportOption) -> bool` (bound)
  - `ExportAVTW(arg0: str) -> str`
  - `ImportPoseW(arg0: str, arg1: bool, arg2: bool) -> bool` (and 1-arg `(arg0: str) -> bool`)
  - `ExportPoseW(arg0: str) -> str`
  - `DeleteAvatar(arg0: List[int]) -> bool`
  - `GetAvatarCount() -> int` (bound), `GetAvatarNameListW() -> List[str]`, `GetAvatarGenderList() -> List[int]`
  - `GetAvatarProperties(arg0: int) -> Dict[str, str]` (bound), `SetAvatarProperties(arg0: int, arg1: Dict[str, str]) -> None`
  - `SetShowHideAvatar(arg0: bool, arg1: int) -> None` / `IsShowAvatar(arg0: int) -> bool`
  - `SetAvatarActivation(arg0: str, arg1: bool) -> bool`
  - `SetAvatarSmooth(arg0: int, arg1: int) -> None` / `GetAvatarSubdivisionLevel(arg0: int) -> int`
  - `SetAvatarSoftBodyStiffness(arg0: int, arg1: float) -> None` / `GetAvatarSoftBodyStiffness(arg0: int) -> float`
  - `SetAvatarMeshTexture(arg0: str, arg1: int, arg2: str) -> bool`
  - `SetAvatarTexureMap(arg0: str, arg1: int) -> None` / `GetAvatarTexureMap(arg0: int) -> List[str]` *(exact SDK typo `Texure`!)*
  - `SetAvatarOpacityMapByIndex(arg0: str, arg1: int) -> None` / `GetAvatarOpacityMaps() -> List[str]`
  - `AlignAvatarsAndGarmentToCenter() -> None`
  - `AutoHang(arg0: str, arg1: str, arg2: int, arg3: Marvelous::ImportExportOption) -> bool`
- **Avatar Measurements & Pattern-to-Avatar Measure Attachment (`import_api` + `pattern_api` + `utility_api`):**
  - `GetAvatarMeasurements(arg0: int) -> List[Marvelous::CloApiAvatarMeasurement]`
  - `ImportAvatarMeasurement(arg0: str, arg1: str, arg2: Marvelous::ImportExportOption) -> bool`
  - `ImportMeasurement(arg0: str) -> bool`
  - `AttachPatternToAvatarMeasure(arg0: int, arg1: int, arg2: str) -> str`
  - `SetPatternEdgeToAvatarMeasure(arg0: int, arg1: int, arg2: str, arg3: bool) -> bool`
  - `GetAllPatternToAvatarMeasures() -> List[Tuple[str, str]]`
  - `GetPatternsAttachedToAvatarMeasures() -> List[Dict[str, str]]`
  - `GetPatternOnBodyDetails() -> str`
- **3D Arrangement Plates & Positioning (`pattern_api`):**
  - `GetArrangementList() -> List[Dict[str, str]]` (bound)
  - `GetArrangementOfPattern(arg0: int) -> Dict[str, str]` (bound)
  - `SetArrangement(arg0: int, arg1: int) -> None` (bound)
  - `SetArrangementPosition(arg0: int, arg1: int, arg2: int, arg3: int) -> None`
  - `SetArrangementOrientation(arg0: int, arg1: int) -> None`
  - `SetArrangementShapeStyleW(arg0: int, arg1: str) -> None`

#### Exact Code Architecture (Files & Signatures)
1. **`src/marvd_mcp/avatar_arrange_bindings.py` (New):**
   - Binds all 34 avatar/pose/measurement/arrangement APIs above with exact `.263` signatures (including `SetAvatarTexureMap` typo!) and `CloApiAvatarMeasurement` output DTO schema.
2. **`src/marvd_mcp/adapters/avatar_landmarks.py` (New — Replaces Empty `installed_landmark_frames()`):**
   - `derive_avatar_landmark_frame(session, avatar_index: int = 0) -> AvatarLandmarkFrame`:
     1. Reads `GetAvatarNameListW()`, `GetAvatarProperties(avatar_index)`, `GetAvatarMeasurements(avatar_index)` (returns exact `measurementName`, `surfaceLength`, `basicLength`, `unit`, `value` for bust/waist/hip/neck/shoulder/inseam/arm length!), and `GetArrangementList()`.
     2. Exports the posed avatar mesh (via Alembic pose-refresh -> OBJ, already proven on `.263`!) and computes horizontal slice rings (`bust_y`, `waist_y`, `hip_y`, `neck_y`, `shoulder_y`, `left_arm_axis`, `right_arm_axis`, `crotch_y`, `ankle_y`) in verified `.263` right-handed mm coordinates (`installed_physical_calibration.json::coordinates`).
     3. Maps every MD arrangement plate name in `GetArrangementList()` (`Front_Center`, `Back_Center`, `Upper_Arm_R`, `Upper_Arm_L`, `Leg_Front_R`, etc.) to its empirical 3D anchor and radial clearance radius so pattern placement automatically clears the avatar skin by `>= 15mm` before `Simulate`!
   - Wire `derive_avatar_landmark_frame` into `src/marvd_mcp/shared/native_semantic_arrangement.py` and `src/marvd_mcp/domain_runtime.py` so `arrange_semantic_pattern` works out-of-the-box on ANY `.avt` or rigged FBX avatar!
3. **`src/marvd_mcp/workflows/avatar_arrange.py` (New):**
   - `class AvatarAndArrangementRunner`:
     - `load_avatar_and_pose(avatar_path, *, pose_path=None, measurement_path=None, scale=1.0, show=True)` -> verifies `GetAvatarCount`, `GetAvatarNameListW`, `GetAvatarMeasurements`.
     - `arrange_panels_on_avatar(panel_specs: list[PanelArrangementSpec], *, verify_clearance_mm=5.0)`: assigns each panel to its arrangement point (`SetArrangement`), sets `SetArrangementPosition`, `SetArrangementOrientation`, `SetArrangementShapeStyleW("Flat" | "Curved")`, `SetPatternLayer`, and verifies via `GetArrangementOfPattern` + quick pre-sim `SignedSettlingCollisionObserver` check (`arrangement_clear == True`!).

#### Offline & Live Verification (WP-8)
- Offline: `tests/test_avatar_arrange.py` — test all 34 binding signatures against `.263`, mesh-slice landmark extraction on synthetic torso/limb OBJ, arrangement plate mapping, and `CloApiAvatarMeasurement` parsing.
- Live `.263`: Load `FV2.1_Mia.avt`, read `GetAvatarMeasurements(0)`, derive landmark frame, import a pose `.pos` (and roundtrip `ExportPoseW`), auto-arrange front/back/left-sleeve/right-sleeve panels around Mia -> assert `arrangement_clear == True` before running step 1 of `Simulate`!

---

### WP-9: Mesh Topology, UV Packing / UDIM, Texture Baking, Full Format I/O & Concrete Garment Routes

**Objective:** Complete the production pipeline from 3D draped garment to game/VFX/render-ready output (quad/tri mesh switching, automated UV packing & UDIM tile layout, baked PBR maps, ZPac/OBJ/FBX/USD/Alembic/ZPrj full I/O) AND populate the previously empty `native_garment.py` / `ordinary_garment_phases.py` registries with concrete `.263` routes so `md_garment_prepare` -> `md_garment_run` works end-to-end out of the box!

**`plugin_hash` Impact:** **None** (100% host-side).

#### Verified MD `2026.1.263.59265` SDK Signatures (Verbatim)
- **Mesh & UV / UDIM & Texture Baking (`pattern_api` + `utility_api`):**
  - `SetMeshTypeW(arg0: int, arg1: str) -> None` (`"Triangle"` | `"Quad"`)
  - `GetMeshCountByType(arg0: int) -> Dict[str, str]` (bound)
  - `UVPacking(_bAll: bool, _bFixScaleRatio: bool, _bAdvancedSearch: bool, _padding: float, _fidelity: int = 3, _roationAngleOptions: List[int] = [0]) -> bool` *(exact SDK typo `_roationAngleOptions`!)*
  - `FitAllUV(arg0: int, arg1: int, arg2: bool, arg3: float) -> None`
  - `FitPatternUVToUDIM(_patternIndex: int, _udim: int, _fillRatio: float = 1.0) -> bool`
  - `MovePatternToUVSpace(_patternIndex: int, _uvTileX: int, _uvTileY: int, _offsetX: float = 0.0, _offsetY: float = 0.0, _bAllowRotation: bool = False, _scale: float = 1.0, _padding: float = 0.0) -> str`
  - `MovePatternsToUVSpace(_patternIndices: List[int], _uvTileX: int, _uvTileY: int, _offsetX: float = 0.0, _offsetY: float = 0.0, _bAllowRotation: bool = False, _scale: float = 1.0, _padding: float = 0.0) -> str`
  - `MoveNonFabricObjectsToUVSpace(_patternIndices: List[int], _uvTileX: int, _uvTileY: int, _offsetX: float = 0.0, _offsetY: float = 0.0, _bAllowRotation: bool = False, _scale: float = 1.0, _padding: float = 0.0, _componentTypes: List[str] = []) -> str`
  - `GetPatternUVSpace(arg0: int) -> str`
  - `ResetUVTo2DArrangement() -> None`
  - `SetBackUVExpansion(arg0: int, arg1: bool) -> None` / `GetBackUVExpansion(arg0: int) -> bool`
  - `SetSideUVExpansion(arg0: int, arg1: bool) -> None` / `GetSideUVExpansion(arg0: int) -> bool`
  - `BakeUVTextureW(arg0: str, arg1: Marvelous::ImportExportOption, arg2: bool) -> List[str]`
- **Complete File I/O & Project State (`import_api` + `export_api` + `utility_api`):**
  - `ExportZPacW(arg0: str) -> str`, `ImportZpac(arg0: str, arg1: Marvelous::ImportExportOption) -> bool` (bound)
  - `ImportOBJW(arg0: str, arg1: Marvelous::ImportExportOption) -> bool`
  - `ImportFBXW(arg0: str, arg1: Marvelous::ImportExportOption) -> bool` (bound)
  - `ImportFileW(arg0: str, arg1: Marvelous::ImportExportOption) -> bool`
  - `ExportOBJW`, `ExportFBXW`, `ExportUSDW`, `ExportAlembicW`, `ExportZPrjW`, `ImportZprjW` (bound)
  - `CheckZPRJForUnsavedChanges() -> bool`
  - `ValidateCLOFileW(arg0: str) -> Dict[str, str]`
  - `GetProjectFilePathW() -> str`, `GetProjectNameW() -> str`, `GetActiveWorkspaceFileNameW() -> str`

#### Exact Code Architecture (Files & Signatures)
1. **`src/marvd_mcp/uv_mesh_bindings.py` (New):**
   - Binds all 23 mesh/UV/baking/I/O APIs above with exact `.263` signatures (including `_roationAngleOptions` typo!) and `ArtifactSet` / `JsonSuccessPayload` return rules.
2. **`src/marvd_mcp/workflows/uv_mesh_io.py` (New):**
   - `class UvMeshAndIoRunner`:
     - `set_mesh_topology(pattern_indices, mesh_type: Literal["Triangle", "Quad"])`: calls `SetMeshTypeW`, reads back `GetMeshCountByType` verifying quad/tri counts match requested topology!
     - `pack_uvs_and_udim(*, mode: Literal["single_tile", "udim_by_fabric", "udim_explicit"], padding=0.01, fix_scale_ratio=True, udim_map: dict[int, int] | None = None)`: runs `UVPacking` or `FitPatternUVToUDIM` / `MovePatternsToUVSpace` + `MoveNonFabricObjectsToUVSpace`, reads back `GetPatternUVSpace` for every pattern, and validates exported OBJ `vt` bounds lie cleanly inside target `[u_tile, u_tile+1] x [v_tile, v_tile+1]` with zero out-of-tile leakage!
     - `bake_pbr_textures(output_dir, *, size=2048, margin=0.01, fill_seam=10, maps=("diffuse", "normal", "roughness", "metalness", "opacity", "displacement"))`: builds `ImportExportOption` (`bCreateUnifiedTexture=True`, `unifiedTextureSize=float(size)`, `bUnified*Map=True`), calls `BakeUVTextureW`, verifies every emitted PNG via `adapters/visual.py::verify_image_artifact`.
     - `export_production_bundle(output_dir, *, formats=("zprj", "zpac", "obj", "fbx", "usd"), thin=False, weld="DEFAULT_WELDED", scale=0.001, include_textures=True, run_consumers=True)`: exports all requested formats, normalizes USD normals (`md_usd_normalize_normals`) if needed, verifies `.zprj` via `ValidateCLOFileW` + `artifacts/zprj.py`, and optionally invokes Blender 4.5.8 & OpenUSD consumers to prove mesh/UV/material integrity!
3. **`src/marvd_mcp/concrete_garment_routes.py` (New — Replaces Empty Registries in `native_garment.py` & `ordinary_garment_phases.py`):**
   - Implements concrete `.263` `InstalledNativeGarmentRoute`, `InstalledOrdinaryExportRoute`, and `InstalledOrdinaryProjectRoute` connecting:
     - Phase 1 (Drafting & Curves): `PatternTopologyRunner` (`WP-3`)
     - Phase 2 (Sewing & Topstitch): `SewingAndTopstitchRunner` (`WP-4`)
     - Phase 3 (Materials & `.zfab` Physics): `MaterialAuthoringRunner` (`WP-5`)
     - Phase 4 (Avatar Landmarks & 3D Arrangement): `AvatarAndArrangementRunner` (`WP-8`)
     - Phase 5 (Hardware & Graphics): `HardwareAndGraphicsRunner` (`WP-7`)
     - Phase 6 (Adaptive Drape & Collision Clearance): `AdaptiveDrapeRunner` (`WP-6`)
     - Phase 7 (Visual Snapshot QA): `VisualCaptureRunner` (`WP-2`)
     - Phase 8 (Mesh/UV/UDIM/Bake & Multi-Format Export + Consumers): `UvMeshAndIoRunner` (`WP-9`)
   - Registers this concrete route by default inside `src/marvd_mcp/bootstrap.py::create_v3_runtime` (when `.263` runtime manifest matches) AND `src/marvd_mcp/ordinary_garment_phases.py::installed_routes()`, ending the "default installation has no route" dead-end permanently!
   - Replaces `native_preservation.py`'s 14-facet unachievable refusal with a practical, honest **Observable Preservation Contract (`observable_checkpoint_v1`)**:
     - Always takes a verified `.zprj` checkpoint via `ExportZPrjW` before editing an existing document (`CheckZPRJForUnsavedChanges` + `ValidateCLOFileW`).
     - Verifies observable state before/after (pattern catalog, fabric catalog + PBR getters, layer assignments, seam counts, graphic/button counts) and guarantees clean `.zprj` rollback via `ImportZprjW` if any edit fails!

#### Offline & Live Verification (WP-9)
- Offline: `tests/test_uv_mesh_io.py` + `tests/test_concrete_garment_routes.py` — test all 23 binding signatures, `_roationAngleOptions` exact parameter name, UDIM `vt` containment validator, PBR bake PNG check, and full `md_garment_prepare` -> `md_garment_run` end-to-end execution with mocked `.263` bridge (zero empty-registry errors!).
- Live `.263`: Switch garment to `"Quad"` mesh (`GetMeshCountByType` confirms quads > 0), pack UVs into UDIM 1001/1002 by fabric, bake 2048px diffuse/normal/roughness maps (`verify_image_artifact` passes on all), export `.zprj`, `.zpac`, `.obj`, `.fbx`, `.usd`, verify `.zprj` via `ValidateCLOFileW` + reload, verify `.fbx`/`.obj` in Blender 4.5.8 and `.usd` in OpenUSD!

---

### WP-10: End-to-End Complex Real-Garment Qualification Benchmarks & Release Gate

**Objective:** Replace the 2-panel rectangle toy fixture as the definition of "complete" with **4 real production garment benchmarks** executed live on MD `2026.1.263.59265` through the unified MCP server, proving the server can genuinely perform end-to-end Marvelous Designer work.

**`plugin_hash` Impact:** **None**.

#### Benchmark Suite (`scripts/run_full_garment_benchmarks_263.py`)

| Benchmark | Garment & Workflow Exercised | Mandatory Automated Pass Criteria |
|---|---|---|
| **BM-1: Tailored Curved Collared Shirt** | Load `FV2.1_Mia.avt` -> curved front/back/yoke/collar/collar-stand/sleeves/cuffs/pocket (`WP-3`) -> unfold center back + symmetric sleeves -> partial armhole ease seams + pocket-to-internal-line seams + neckline stay tape + twin-needle topstitch (`WP-4`) -> 2 custom `.zfab` fabrics (cotton poplin + stiffer interlined collar/cuff PBR textures, `WP-5`) -> 5 front placket button/buttonhole pairs fastened + chest graphic (`face="front"`, `WP-7`) -> landmark-derived 3D arrangement (`WP-8`) -> adaptive drape (`PD 20->10->5mm`, collar solidify, `WP-6`) -> 4-view 3D PNG + 2D pattern PNG (`WP-2`) -> Quad mesh + UDIM 1001/1002 packing + 2048px PBR bake + ZPRJ/ZPAC/OBJ/FBX/USD export (`WP-9`). | `settled == True`, `body_clear == True`, `inter_panel_clear == True`, `self_collision_clear == True`, `fastened_buttons == 5`, graphic verified front-only on 3D PNGs, 4-view + 2D PNGs valid & non-blank, quad mesh verified, UVs in UDIM bounds, ZPRJ reloads cleanly, Blender 4.5.8 & OpenUSD load with 0 missing textures/meshes. |
| **BM-2: Layered Outfit + Elastic + Wind** | Inner fitted tank (`layer=0`) + outer gathered pleated skirt (`layer=1`) with waistband elastic (`SetPatternPieceElastic*`) + active `WindControllerOptions` -> multi-layer adaptive drape (`SetSimulationLayerBasedCollisionDetection(True)`) -> 8-frame turntable PNGs + raytraced render (`m_MaxRenderTime=20s`). | `body_clear == True`, `inter_panel_clear == True` (0 tank-through-skirt penetration!), 8 distinct turntable PNGs, raytraced PNG non-blank & valid dimensions. |
| **BM-3: Dynamic Rigged Motion Cache** | Import `11_clean_final_v8.fbx` -> static rest settle -> pose refresh -> `RunAnimationRecording` -> `ExportUSDW` + `ExportAlembicW` + `ExportAnimationVideoW` (`VideoExportOption`). | OpenUSD & Blender 4.5.8 time-varying frame delta verified (`<= 1e-6` parity), MP4 video header valid & non-zero size, `KERNEL_FAULTS == []`. |
| **BM-4: Existing User `.zprj` Non-Destructive Edit & Rollback** | Open saved BM-1 `.zprj` via unified V4 `authoring_v1` grant (NO `fixture_ref`!) -> inspect scene + 3D snapshot -> modify hem length, fabric PBR color, and graphic position -> test intentional failure rollback (verify exact restoration of pre-edit state!) -> apply clean edit -> export to new path leaving original `.zprj` SHA-256 untouched. | Original `.zprj` SHA-256 unchanged, rollback verified byte/geometry identical, edited `.zprj` reflects all 3 changes on readback + visual PNG diff. |

#### Final Shipping Release Gate (All Must Be `PASS`)
1. `pytest` full suite: **0 failures**, every Windows skip honestly justified & verified (e.g. symlink test verified in WSL).
2. `ruff check .` & `ruff format --check`: **0 issues**.
3. `marvd-mcp-doctor --strict`: **`gate_passed == true`**, `unverified_required_count == 0`.
4. Clean wheel install + MCP stdio outside checkout on **Python 3.11 & Python 3.12**: all unified tools discoverable, zero import errors.
5. `verify_final_installation.py --execute` + `100/100` desktop input lock stress: **PASS**.
6. `CANDIDATE_BUILD.json`: **`policy_unresolved == []`**, sealed against final commit SHA.
7. Live MD `2026.1.263.59265` benchmarks **BM-1, BM-2, BM-3, BM-4**: **4/4 PASS** with archived visual PNG evidence and Blender/OpenUSD consumer receipts.

---

## 4. Execution Order, Dependency DAG & `plugin_hash` Cutover Schedule

```mermaid
flowchart LR
    WP0["WP-0: .263 Sim Continuity Closeout (Host Only)"]
    WP1A["WP-1A: Unify V4/Authoring + Modal Guards + 17 Workflows (Host Only)"]
    WP1B["WP-1B: Plugin Bundle v4.1 (Nested ApiTypes Codec + Readback Bounds)"]
    WP2["WP-2: Visual Snapshots / Render / Video"]
    WP3["WP-3: 2D Curves / Pattern Editing / Topology"]
    WP4["WP-4: Partial Sewing / Seamtaping / Topstitch"]
    WP5["WP-5: Fabrics / .zfab Physics / PBR / Substance"]
    WP6["WP-6: Physics Constraints & Real Adaptive Drape"]
    WP7["WP-7: Buttons / Zippers / Trims / Graphics"]
    WP8["WP-8: Avatar / Pose / Measurements / Landmarks"]
    WP9["WP-9: Mesh / UV / UDIM / Bake / Concrete Routes"]
    WP10["WP-10: BM-1..BM-4 Full Garment Qualification & Release"]

    WP0 --> WP1A --> WP1B
    WP1B --> WP2
    WP1B --> WP3
    WP1B --> WP4
    WP1B --> WP5
    WP2 --> WP6
    WP3 --> WP6
    WP4 --> WP6
    WP5 --> WP6
    WP3 --> WP7
    WP4 --> WP7
    WP2 --> WP7
    WP3 --> WP8
    WP2 --> WP8
    WP5 --> WP9
    WP6 --> WP9
    WP7 --> WP9
    WP8 --> WP9
    WP9 --> WP10
```

### Summary of Exact SDK Quirks & Typos Captured from MD `2026.1.263.59265`
Preserve these exact spellings in all bindings (never "autocorrect" them):
- `pattern_api.DistribueInternalLinesbetweenSegments` (missing `t` in `Distribue`)
- `pattern_api.SetPatternPieceSametapingWidth` (`Sametaping` instead of `Seamtaping`)
- `utility_api.UVPacking(..., _roationAngleOptions: List[int] = [0])` (`_roationAngleOptions`)
- `utility_api.SetAvatarTexureMap` / `GetAvatarTexureMap` (`Texure` missing `t`)
- `utility_api.SetButtonHeadStyleColor` takes **6** ints vs `SetButtonHoleStyleColor` takes **5** ints
- `pattern_api.AddSeamlinePairGroupPartial` returns `int` (`0 == SEAMLINE_PAIR_SUCCESS`; falsy `0` is success!)
- `ApiTypes.ImportExportOption`: `bUseInifinteSeams`, `unifiedTextureBakeRelateive`
- `ApiTypes.ImportAlembicOption`: `boolAlignBottonToGround`
- `ApiTypes.MimeData`: `mimeNmae`
- `ApiTypes.PatternSnapShotLineType`: `DefualtLine`
- `utility_api.SetSimulationQuality(0, 0)`: verified CPU mode on `.263` (GPU `[0, 1]` requires explicit standalone qualification via `probe_263_gpu_sim.py`).
- `export_api.ExportOBJW(avatar)`: on `.263`, bind-pose export bug requires Alembic pose-refresh before exporting posed avatar geometry.

---

## 5. Remaining-Boundary Closeout Addendum (MD `2026.1.263.59265` Live-Verified)

All remaining boundaries identified after WP-0..WP-10 live verification have been empirically measured, resolved, and verified against live MD Personal `2026.1.263.59265`:

1. **Full WP-2..WP-9 Authoring Return-Contract Bridge (`648/648`):** Added `shared/md263_return_contracts.py` and wired pre-mutation `prepare_void_return` + `domain_readbacks.py` into `authoring_batch.py` and `plugin/marvd_mcp_dispatcher.py` so every compiled WP-2..WP-9 binding executes cleanly in ordinary authoring mode (`0` `RETURN_CONTRACT_UNAVAILABLE`). Also prevented failed pure-export calls (`export_api` returning `""`/`[]`) from marking `effect_state="unknown"` and locking broker sessions.
2. **Visual `.263` Native 1-Arg Turntable & Raytrace Edition Diagnostics:**
   - Live-verified that 1-arg `export_api.ExportTurntableImages(count: int) -> List[str]` runs **non-modally** on MD Personal `.263` (~1.6 s for 4 frames) and emits `N` hash-distinct `2500x2500` 360-degree PNGs into MD's per-PID temp folder (`modal_hazards.py` updated to allow 1-arg positive `int`, `visual_bindings.py` updated to `478` unique SDK functions, `VisualCaptureRunner.capture_turntable` copies & resizes to approved output root with `turntable_source="native_turntable_1arg"`).
   - Live-verified `GenerateZcmrFrom3DWindow` + `ExportRenderingImageForZcmrFile` (0 V-Ray/Chaos DLLs in MD Personal) -> surfaces actionable `VISUAL_RAYTRACE_UNAVAILABLE_IN_EDITION` and supports opt-in `fallback_to_snapshot_3d=True`.
   - Fixed `server.py::_adapt_v4_to_v2` to emit nested `{"$type": ..., "fields": {...}}` DTOs and updated `domain_readbacks.py` for MD Personal `GetViewPoint() == -1`.
3. **Phase 2 (`set_semantic_grainline`) Live-Calibrated & Verified:** Measured UV-vs-pattern least-squares fit (`<= 5e-6 deg` error across `0°, 30°, 90°, 180°, 270°`): `zero_axis=[0.0, 1.0]`, `positive_rotation="counterclockwise"`, `period_degrees=360`. Registered in `shared/installed_physical_calibration.json`, added `angle_mod360` readback in `api_returns.py`/`domain_readbacks.py`, and live-verified `workflow.set_semantic_grainline` (`vector=[-1,0] -> 90°`, `vector=[1,1] -> 315°`, `status=ok`, `postcondition_state=passed`).
4. **Phase 3 (`observe_semantic_arrangement` & `arrange_semantic_pattern`) Live-Calibrated & Verified:** Measured 10 core 3D OBJ landmark frames each on both `FV2.1_Mia.avt` (`Mara_09_eye_Joint`, `110` plates) and `MV2.1_Luka.avt` (`MV2_Thomas_1_eye_Joint`, `110` plates), with `mm_per_native_offset=2.0`, `orientation_zero_degrees=180.0`, `orientation_sign=-1`, and per-landmark `native_base_position`. Fixed live MD `.263` 6-field `GetArrangementOfPattern` schema (no `ArrangementIndex`) in `shared/arrangement.py`, `shared/native_semantic_arrangement.py`, and `semantic_phase_handlers.py`, plus MD `.263`'s `"NULL"` unsaved project path sentinel in `plugin/marvd_mcp_dispatcher.py::_project_change_readback`. Live-verified `observe_semantic_arrangement` (Mia & Luka), `arrange_semantic_pattern` (`front_chest`, `offset_mm=[0,0,20] -> [50,75,60]`, `status=ok`, `postcondition_state=passed`), and `workflow.new_project` (`status=ok`, `postcondition_state=passed`).
5. **Phase 4 (`NativeBootstrap` V4.1 & Desktop Isolation Diagnostics):** Added `shared/desktop.py`, `NATIVE_BOOTSTRAP_DESKTOP_ISOLATED` (`native_runtime.py`), `DESKTOP_ISOLATED` (`ipc.py`), and reproducible interactive-desktop smoke script `scripts/smoke_native_bootstrap_263.py` (with automatic `pluginSettings.json` SHA-256 backup/restore; dry-run verified).

---

*Machine-readable task graph: [MASTER_TASKS.json](MASTER_TASKS.json)*
