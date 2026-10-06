# MarvD MCP + MD 2026 — measured behaviour

Everything here was measured on MD 2026.1.149 (Personal), FV2.1 Mia avatar in T-pose,
through the MarvD MCP authoring runtime. Treat it as ground truth over generic docs; if a
version change breaks something, re-measure with a probe rather than guessing.

## Contents
1. Session / transport
2. Pattern creation
3. Sewing
4. Arrangement (plates)
5. Simulation & staging
6. Fabrics & physics
7. Avatar handling
8. Editing in place
9. Review & verification
10. Known dead ends

## 1. Session / transport

- Run one MCP server process per script (`python -m marvd_mcp --runtime authoring`,
  `MARVD_MCP_STATE` = `%LOCALAPPDATA%/MarvD/MCP/v2`). Since the hot-reload dispatcher
  (2026-10-06) the MD pump picks up edited `plugin/` / `src/marvd_mcp/shared/` code on its
  next tick; an MD session started before that still needs one restart (or one run of the
  plug-in from MD's Plugins menu).
- **Batch everything.** One `md_api_invoke` = one request/response round trip. A garment
  build is 300–1500 calls; `md_api_batch` runs them in one dispatch (`$ref` links later
  calls to earlier results, `expect` asserts returns). `md_draft` does this for
  `build_fabrics`, `place`, `sew_all`, `verify_seams`, `seam_coverage`, `refine`,
  `apply_props`, and falls back to single calls against an old plugin.
- Mutating/destructive calls answer `input_required` with a one-time `confirmation_token`;
  repeat the identical call with the token. Never auto-retry an `unknown_outcome` mutation:
  check `md_request_status` first. `MARVD_MCP_TRUSTED_ROOTS` (the `md_draft` client sets it to
  `MD_WORK_DIR`) removes the round trip for saves/exports inside the project folder.
- Automatic safety checkpoints (a full `.zprj` save, ~4 s and 30–46 MB each) precede only
  destructive or scene-replacing operations (`checkpoint=None`, the default of
  `md_api_invoke` and `md_workflow_execute`); `checkpoint=True` restores the old behaviour
  (also before arrange/trim/graphic workflows and every mutating api call), `False` skips it.
  `md_draft` passes `False` because the skill keeps explicit stage checkpoints. Measured
  before the change: 48 automatic saves were 17 % of all native time in one session, and
  `md_simulation_run` saved silently before every drape (now opt-in: `checkpoint=True`).
  The server keeps the newest 20 automatic checkpoints (`MARVD_MCP_AUTO_CHECKPOINT_KEEP`;
  282 files / 7.8 GB had accumulated) and prunes transport records older than 3 days at start.
- Per-call cost (5,163 calls measured): ~91 ms fixed transport per dispatch, of which the
  flat 50 ms poll wasted ~30 ms. The client now polls 1, 2, 4 … 50 ms after the wake message,
  caches the MD target per process (no process scan per call) and refuses at once while a
  modal dialog is open (`MD_MODAL_DIALOG_OPEN`, nothing sent) instead of waiting 120 s.
- `md_api_batch` runs long call lists in ~3 s native slices and continues automatically
  (`slices` in the result); `$ref` values cross slices as JSON. A `$ref` may not feed an
  Export/Save path (refused), and self-sewing is re-checked after `$ref` resolution.
- **Modal dialogs block MD's main thread** until a person clicks them; every later request
  queues behind with `unknown_outcome`. `md_status` / unsettled responses now name the dialog
  (title, text, buttons) — relay it to the user, do not click it yourself. Known triggers are
  refused before dispatch: sewing a line to itself, `ExportOBJ/FBX` without an
  `ImportExportOption`. `fabric_api.ExportFabric(... .jfab)` on a library (CLO-SET) fabric opens
  "cannot export as Json Fabric" — use `md_fabric_physics` on the `.zfab` instead.
- Simulation: `md_simulation_run(steps)`: each dispatch runs ≤10-step native calls for
  ~1.5 s inside MD (`simulate_for`) with one viewport refresh, so 200 steps take a handful of
  round trips instead of 20; cancellation is checked between slices. Long-poll
  `md_job_get(job_id, wait_ms=20000, after_version=...)`. A job still `queued` after ~2 min
  means the dispatcher is wedged — investigate, don't loop.
- Enum-typed arguments (`CloApiAnchorPoint` for `PlaceTopstitchOnInternalLine`, material
  option fields of `SetMaterialProperties`) are passed as `{"$enum": "Name", "name": member}`.
- Raw `utility_api.Simulate(n)` with n>10 is refused (SIMULATION_BATCH_REQUIRED).
- MD's UI automation only responds after its main window has been activated once; the
  server does this (`activate_process_window`). Never send synthetic ALT.
- Stale transactions from a dead MD pid are settled automatically by `active_transaction()`.

### MD 2026.1.219 update (measured 2026-10-06)
- Live update 2026.1.149 → 2026.1.219: the MarvD plug-in and dispatcher kept working; all 653
  old API functions keep their signatures; `pattern_api.RemovePatternFromAvatarMeasure` was
  removed; 25 added, notably `pattern_api.AddSeamlinePairGroupPartial` (partial sewing),
  `FlipPatternNormal`, `PlaceButtonPairsOnEdge` / `DistributeButtonPairsOnEdge`,
  `utility_api.CreateButtonholesForButtonHeads`, `FastenButtons` / `UnfastenAllButtons`,
  `ConvertTrimsToButtons`, `GetPatternGroupsBySeamlineConnectivity`, `Get/SetHiResTolerance`
  (signatures unprobed — read them with `md_capability_describe` before use).
  `MaterialFaceOptions` / `MaterialPropertyOptions` lost their `Get*` methods;
  `ImportExportOption` gained `buttonList/graphicList/patternList/zipperList`.
- After any MD update: re-probe the runtime manifest (`md_workflow_execute(workflow=
  'runtime_manifest')`; keep a copy of the old one to diff) — runtime-only functions come from it.
- Build version: `utility_api.GetMajorVersion/GetMinorVersion/GetPatchVersion` (the scene
  fingerprint's `version` is null on both builds). `place_graphic` face labels stay refused
  off 2026.1.149 until re-verified; `face_raw` works on any build. Qualified-runtime
  inspections are calibrated to 149 and refuse other builds by design.
- Measured on 219 (jacket2: 23 pieces, 56 seams, 4 physics-edited fabrics): single calls
  45.8 s vs `md_api_batch` 22.8 s (fabrics 5.4→1.8, place 13.9→4.7, sew 21.3→16.2 —
  native `AddSeamlinePairGroup` dominates, verify 5.2→0.2). Single call 41 ms median; a
  200-call batch 144 ms. Drape 100 steps from the same saved state: slices 3.9–4.0 s vs ten
  single `Simulate(10)` calls 4.25–4.3 s (solver-bound).
- `LayerClonePatternPieceMove` appends the clone as the last pattern, named `<source>_1`
  (`layer_clone` relies on this and checks the count).
- Sewing cost: `AddSeamlinePairGroup` and `...Partial` each take a flat ~281 ms of MD time
  per seam whether or not an avatar is loaded or pieces are arranged (jacket: 56 seams =
  15.7 s native). `ImportPatternJSON` created all 23 pieces + 56 seams in 0.7 s; seams written
  into SeamLinePairGroupList with `LengthParam` = cumulative `GetLineLength` share of the
  outline perimeter match MD's own export exactly (max error 0.000000), and JSON `LineList`
  order equals the API line index. `sew_json`: 16.6 s → 4.2–5.5 s including re-arrangement,
  identical seam sets. The import rebuilds fabrics from the export's thin `FabricList`
  (name/type/colour only): physics and textures are lost until reloaded (`restore_fabrics`);
  dropping `FabricList` is refused by MarvD's JSON validator (patterns reference it).
- Drape determinism: two identical API builds of the open jacket differed after 100 steps as
  much as an API vs JSON build (≈25k changed pixels front) — compare settled states.
- `MoveNonFabricObjectsToUVSpace([placket], 1, 0)` moved the 2 button UV islands of the
  draped jacket into tile (1,0) (`['button']` filter works). `ConvertTrimsToButtons` converts
  trim *instances* on patterns; an OBJ imported with `import_obj_trim` is only a catalog
  style (0 converted), and placing trim instances has no API. Avatar measures: FV2.1 Mia has
  none (`GetAvatarMeasurements` = []); create them in MD or `ImportAvatarMeasurement` before
  `SetPatternEdgeToAvatarMeasure`/`AttachPatternToAvatarMeasure`.
- 2026.1.219 renamed the toolbar containers (`2D Toolbar` → `ToolBar_MD_2D`, 3D:
  `ToolBar_MD_3D`); UI selectors use action ids (`action_TransformShape`) or the unique
  `ToolBar_MD_3D.CloUICommon::DelegateIconButton` (simulation toggle), not localized titles.
- New-API semantics (partial sewing, buttons, normals, view images, Hi-Res tolerance) are in
  api-reference.md "MD 2026.1.219 additions". Graphic faces re-verified on 219 (same 0 both /
  1 front / 2 back; `face_mapping="MD2026.1.219"`). `ReplaceFabric` loads the whole file and
  resets the fabric's name and look to the preset's (use `replace_fabric`).

## 2. Pattern creation

- `pattern_api.CreatePatternWithPoints([[x, y, type], ...])`, millimetres, 2D window space,
  **counter-clockwise** outline. Encode each logical edge as `start vertex (type 0)` + its
  curve points: MD then makes exactly **one outline line per logical edge** (line i starts
  at the i-th type-0 vertex), so sewing can address edges by index.
- **Curve point types (measured with `GetLineLength`, 2026-10-06):**

  | type | meaning | length vs our math |
  |---|---|---|
  | 3 | true Bezier control point. 2 controls = cubic (MD 259.99 vs cubic 259.96 mm); 1 control ≈ quadratic (209.6 vs 211.6) | exact for 2 controls |
  | 2 | interpolating spline **through** the points | up to +28 % longer than the Bezier of the same points |

  Use type 3 with exactly two controls per curved edge (`md_geom` emits this, and turns a
  single control into the exact cubic of the quadratic). Drafting with type 2 while
  computing Bezier lengths was the cause of mismatched seams (puckers, holes) in the
  first Necoha rebuild — every curved seam was 5–25 % off.
- `GetPatternInputInformation(i)` → JSON; its `PointList` (after the count row) lists only
  the corner vertices, not Bezier controls.
- `SetPatternPieceName`, `SetParticleDistanceOfPattern(i, mm)`, `AssignFabricToPattern(fab, i, 2)`
  (2 = front+back+side).
- Internal lines: `CreateInternalShapeWithPoints(pattern, [[x,y,0]...], closed)` → child id;
  sew to it with the internal-line overloads of `AddSeamlinePairGroup` (see §3). Internal
  lines that touch the outline split it and shift line indices — keep them ≥1 mm inside.
- Mirroring a piece: reverse the edge order and the controls so the outline stays CCW;
  edge *names* survive, directions flip (matters for seam `reverse`, §3).

## 3. Sewing

- `AddSeamlinePairGroup` overloads:
  - outline↔outline: `(patA, lineA, patB, lineB, dirA, dirB)`
  - outline↔internal: `(patA, lineA, patB, childB, segB, dirA, dirB)`
  - internal↔internal: `(patA, childA, segA, patB, childB, segB, dirA, dirB)`
  Returns `True` on success — check it; a silent False means no seam.
- Direction flags are about **endpoints**: `(True, False)` pairs A.start with B.end,
  `(True, True)` pairs A.start with B.start. Two CCW pieces lying side by side need
  `(True, False)` ("reverse"); a wrong pair gives a twisted seam that bunches or explodes.
  Decide by asking "which corner of A must meet which corner of B", not by folklore.
- Mirroring reverses a piece's edges. `md_geom.mirror_assembly` derives the other side's
  seams: two mirrored pieces keep the flag; a mirrored piece to a *symmetric shared* piece
  (one-piece back, centre hood strip, back band) also keeps it, because the shared
  counterpart edge (`arm_L` → `arm_R`) runs the opposite way too; only a seam to the same
  edge of an asymmetric shared piece flips.
- Seam lengths must match within 2 % unless a gather is intended (`check_seams` offline,
  `verify_seams` reads MD's own `GetLineLength` after sewing). A long side sewn to a short
  side gathers (balloon sleeve into cuff, hem into band); the reverse puckers or opens holes.
- `GetLineLength(pattern, line)` / `(pattern, child, line)` and
  `GetSeamlinePairGroupListInPattern(i)` (empty = unsewn piece) are the authoritative checks.
- An armhole/sleeve-cap seam must be sewn as segments that together cover the **whole**
  armhole loop on the body side (front armhole + back armhole + any underarm piece). Any
  unsewn stretch along that loop shows as a hole at the shoulder/underarm.

## 4. Arrangement (plates) — see also docs/ARRANGEMENT_PLATES_MD2026.md

`SetArrangement(i, arrangementIndex)` then `SetArrangementShapeStyle` + `SetArrangementPosition(i, X, Y, Z)`.
**The position is only realised after toggling the shape style** (set the other style and back).
`GetArrangementList()` belongs to the last loaded avatar.

| Plate | X | Y | Z |
|---|---|---|---|
| `Body_*` (one shared cylinder) | azimuth = ±3.6°·(X−50) from centre front; see the sign rule below | 0→z0.96 m, 100→z1.54 m (~5.8 mm/unit) | radial mm |
| `Leg_Skirt_*` | 0 front, increases toward wearer's **right** (25 R, 50 back, 75 L) | 80→z0.90 m | radial |
| `Arm_*_L/R` | wraps around arm: 50 top, 25 front, 75 back, 0/100 under | 0 wrist → 100 shoulder | radial |
| `Leg_Front/Back_*` | angle ≈ −15° + 3.6°·X (left leg: 85 front, 25 back, 50 inner, 0 outer) | 0→z0.156, 100→z1.006 | radius ≈ 7.5 + 1.9·Z mm |
| `Neck_Collar` | 50 = **back** of neck | | |
| `Wrist_Front_*` | works for cuffs | | |

- **Body sign rule (probe 2026-10-06, 23 placements):** on `_L` points and the front points
  X runs toward the wearer's **left** (`Body_Front_2_L`: 60 → +36°, 75 → +90°, 90 → +143°,
  0/100 → back); on `Body_Back_Center_*` and every `_R` point the same X runs toward the
  wearer's **right** (`Body_Back_Center_2`: 10 → +144° i.e. back-LEFT, 90 → back-right;
  X=50 → front). `_L`/`_R` points are not separate plates. `md_draft.body_azimuth/body_x`
  encode this; `mirror_arrange` mirrors an arrangement correctly (explicit X → 100−X on the
  same point; default X → swap `_L`/`_R`).
- Getting this wrong is silent: the first new jacket placed its hood halves on swapped
  sides; the seams then dragged the left front across to the right (fronts crossed in an
  X, hem rode 150 mm up). Always `pattern_bounds_3d` right after `place()` and check that
  every piece is on its own side before draping.
- Pattern +x direction after wrapping: front-body pieces +x → wearer's left; back pieces
  (`Body_Back_Center_*`) +x → wearer's right; `Arm_*_L` pattern +x → the **back** of the
  arm (pattern y → shoulder). The R plates wrap the mirrored draft.
- On `Arm_*` plates with `Curved`, the pattern's x wraps around the arm and y runs along
  it: draft sleeves with length on y. Do not rotate them.
- `Ankle_*` plates are degenerate (zero radius) — a curved piece collapses to a line. Use
  `Leg_Front_*` at Y=0. Negative Y is ignored, so nothing goes below z≈0.15 m from a plate.
- Curved wrap needs the plate circumference (2π·radius) to exceed the pattern width,
  otherwise the tube closes on the wrong side. Compute Z from the width you are wrapping.
- The right-side plates wrap mirrored. Curved pieces need the mirrored draft; Flat pieces
  need the unmirrored draft (else outer/inner swap and the piece twists).

## 5. Simulation & staging

- Draft and drape garment by garment, inner to outer, then `SetPatternFreeze(i, True)` the
  finished ones before the next. Separate processes per stage are fine; save a checkpoint
  `.zprj` after each stage (`save_project`) and reopen it (`open_project`) instead of
  rebuilding from scratch.
- `SetPatternLayer` on many jacket pieces made the jacket collapse; use layer only for a
  single overlay piece (e.g. a fold-down cuff, layer 1), and prefer
  `AddlThicknessCollision` (1–1.5 mm) on outer garments to stop interpenetration.
- `SetSimulationGravity` exists; lowering gravity for the first frames helps pieces close
  seams before they fall.
- Shrinkage `SetWidthShrinkagePercentage/SetHeightShrinkagePercentage` (100 = none, 95 =
  5 % smaller) is the API way to give knits negative ease (stockings ~95 %).
- `SetPatternPieceSolidify(i, True)` makes a piece hold its draped shape (rigid-ish) —
  use after draping for sole walls and other hard parts. `SetPatternStrengthen` stiffens.

- Avatar collision/fit: `utility_api.GetAvatarProperties(0)` → `{'SkinOffsetMM': '3.000000',
  'StaticFriction': '0.800000', 'KineticFriction': '0.050000', 'DivideMesh': '0',
  'SoftBodySimulation': '0'}` (strings); set with `SetAvatarProperties(0, {...})`.
- `utility_api.GetSimulationQuality()` → `[quality, mode]`; this install reported `[0, 1]`
  (Normal, GPU mode). CPU and GPU collide differently — pick one per project and keep it.

## 6. Fabrics & physics

- `fabric_api.AddFabric(path.zfab)` → index. Presets live in
  `C:/Users/Public/Documents/MarvelousDesigner/New Assets/Fabric` (`V2_*.zfab`).
- Colour: `SetBaseTextureMapImageGivenFilePathW(png, i)` with a solid-colour PNG plus
  `SetFabricPBRMaterialBaseColor(i, 0, 1,1,1,1)` and `SetUseSameMaterialAsFront(i, 1, True)`.
- There is no API setter for physical properties in this build. Use the MCP tool
  `md_fabric_physics` (read a `.zfab`; write an edited copy with `set={field: value}` /
  `scale={'bending'|'stretch'|field: factor}`; `load='add'` or `load='replace'` +
  `fabric_index` swaps physics of an assigned fabric in place) or the offline
  `scripts/make_zfab.py` (`info` / `scale` / `blend`). `references/fabric-presets.md` lists the
  physics of every installed preset. Format: the `.fab` inside the zip
  is a flat run of `name` + float32 with **no separator** — the byte after a name is often
  an ASCII letter, so never match keys with a "next byte is not a letter" regex (an older
  version of the tool missed `fHK`/`fRightShearK_v2` that way). MD prepends bytes before
  `PK\x03\x04`; keep them. V2 presets carry v1 and `_v2` key sets — edit both.
- Reference values (preset → bending `fBuK_v2`/`fBvK_v2`, stretch `fSuK`, density):
  jersey 95 / 6 448, 19 336, 0.0002 · denim (v1) 1 983 / 15 481, —, 0.000248 · full-grain
  leather 23 702 / 96 244, 64 835, 0.00038. Buckling ratio keys `fBuLR/fBvLR/fBhLR/
  fBLeftShearLR` are 0.3 in every preset; `fBucklingStiffness*` 1.0 (denim 0.31).
- **Material first.** Assign the final (stiff) fabric before the first drape of a hard
  part. Draping soft and stiffening later freezes the cloth wrinkles into the "hard" part —
  that is why the first pattern boots looked like crumpled sacks.

## 7. Avatar handling

- The FV2.1 Mia avatar ships with pumps welded into the mesh (`shoes_l/shoes_r` groups);
  `SetAvatarActivation` returns False. For footwear, export the avatar OBJ without the
  shoe groups (mm scale), `ImportOBJW(path, ImportObjectType 0, bAdd)`, then `DeleteAvatar`
  the old one. Arrange pieces using the original avatar's plates *before* the swap.
- `ImportOBJW` type 1 = trim (rigid accessory), types 2/3 fail (no garment-from-OBJ).

## 8. Editing in place (no rebuild)

- `morph_patterns` workflow: move all outline vertices of a named pattern to new
  positions (topology must stay identical; refuses self-intersection; verifies readback).
- `delete_patterns` workflow (destructive, by exact unique names).
- `pattern_bounds_3d` (read-only): per-pattern 3D AABB from a temporary garment OBJ export
  — the cheapest way to check where a piece actually landed.
- `md_batch_edit` takes pattern switches (`SetPatternFreeze/Hide3D/Strengthen`, bool only).
- **Saved-project readback (`md_project_state`).** A `.zprj` is a header + ZIP holding
  `<name>.zpac`, itself a header + ZIP holding a binary `.pac` of `name + value` records
  (float32/int32 LE, bool 1 byte). Each pattern has one block `fPressure, fLu, fLv, iLayer,
  bActive, bSolidified, bFreeze, fAdditionalCollisionThickness` (fLu/fLv = shrinkage factor,
  1.0 = 100 %); its name is the nearest `qsName…qsTrimTypeUTF8` record before the block.
  Validated 53/53 against a scene with known settings. Frozen patterns read `bActive 0`.
  Also present (unvalidated): `fAdditionalRenderingThickness`, `iThickExtrusionDirection`,
  `listPin`, `listTackLine`, `listSteamStroke`, `listFoldGuideLine`, `fRubberBandRatio`
  (elastic). Writing these by patching is untested — do not.
- **Pattern JSON** (`pattern_api.ExportPatternJSON(path)` / `ImportPatternJSON(path)`, both
  confirmed): round-trips pattern count, seams and fabrics. It exposes what the call API
  cannot set: `SeamLinePairGroupList[].FoldData{iAngle,iStrength}` (default 180/5),
  `InternalLineList[].FoldData{iAngle,iStrength,bRenderFolded}`, `bIsTurned`, `LengthParam`
  (partial sewing as perimeter fractions), seam allowance, notches, buttons. Seams reference
  `PatternList[].ID` + `ShapeInfo.LineList[i].ID` (i = our line index). Import **resets the
  3D state** (pieces pile up at their arrangement points), so use it right after place+sew
  and before draping, then re-apply fabric/particle/arrangement (`md_draft.set_folds`).

## 9. Review & verification

- Never judge from the API return codes alone. After each drape: `pattern_bounds_3d` for
  placement, then render (export OBJ → Blender headless) front/back/side/three-quarter and
  close crops of joins (armpit, shoulder, waist, ankle). Look for: holes at seams, pieces
  floating off the body, inside-out pieces (dark/backface colour), crumpling, penetration.
- The MD window can be captured with PrintWindow for a quick look at the live viewport.
- OBJ export (`ExportOBJW(path, ImportExportOption)`, scale 0.001 → metres): one `g` group
  per pattern; **UVs are the 2D pattern, centred per piece, at 25.4/4.5 mm per unit**
  (measured), so 3D edge length / UV length = stretch. `qa_mesh.py` uses this.
- In exports, two sewn edges sit 4–7 mm apart (collision thickness on both sides); the QA
  hole test treats boundaries closer than 8 mm to another piece as sewn.
- QA calibration on the first Necoha outfit: knit/rib pieces under negative ease show
  40–60 % of edges stretched > 8 % (expected); woven pieces should stay < 5 %. Wrinkle index
  (mean dihedral) ≈ 1–3° for smooth skirts, 5–8° acceptable on jackets, > 15° = crumpled.
  `backface_pct` is reliable on pieces lying against the body (skirt/top ≈ 0 %); a hood
  lying down or an open front shows its inner face legitimately.

## 10. Known dead ends

- Rotating sleeves 90° on arm plates (wrong; draft along y).
- Ankle plates for anything.
- Whole 3D shoe assets imported in place of garment patterns (user rejected: build as patterns).
- Soft knit boots without custom stiff fabric (crumple like cloth); also soft-drape-then-
  stiffen (locks the crumples in).
- Drafting with type-2 curve points while computing Bezier lengths.
- Assuming body X always runs toward the wearer's left (`_R`/back-centre points run mirrored).
- Sleeves drafted with front at +x (on `Arm_*_L` +x is the back of the arm).
- Layers on all jacket pieces (collapse).
- Rebuild-everything-each-iteration loops — stage, checkpoint, edit in place instead.
