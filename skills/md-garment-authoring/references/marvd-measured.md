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
  `MARVD_MCP_STATE` = `%LOCALAPPDATA%/MarvD/MCP/v2`). Plugin/shared-module changes are cached
  inside MD — restart MD after editing `plugin/` or `src/marvd_mcp/shared/`.
- Mutating/destructive calls answer `input_required` with a one-time `confirmation_token`;
  repeat the identical call with the token. Never auto-retry an `unknown_outcome` mutation:
  check `md_request_status` first.
- Simulation: `md_simulation_run(steps, chunk_steps=10)` (10 per native call is the server
  max) and long-poll `md_job_get(job_id, wait_ms=20000, after_version=...)`. A job still
  `queued` after ~2 min means the dispatcher is wedged — investigate, don't loop.
- Raw `utility_api.Simulate(n)` with n>10 is refused (SIMULATION_BATCH_REQUIRED).
- MD's UI automation only responds after its main window has been activated once; the
  server does this (`activate_process_window`). Never send synthetic ALT.
- Stale transactions from a dead MD pid are settled automatically by `active_transaction()`.

## 2. Pattern creation

- `pattern_api.CreatePatternWithPoints([[x, y, type], ...])`, millimetres, 2D window space,
  **counter-clockwise** outline. type 0 = corner vertex, type 2 = Bezier control point.
  Encode each logical edge as `start vertex (0)` + its control points (2): MD then makes
  exactly **one outline line per logical edge**, so line indices are predictable for
  sewing (line i starts at the i-th type-0 vertex).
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
- For two CCW pieces sewn along adjacent edges (the normal case) use opposite directions:
  `dirA=True, dirB=False` ("reverse"). Same directions give a twisted (crossed) seam.
- When a seam joins a mirrored piece to an unmirrored one, flip `reverse`.
- Seam lengths must match within a few % (except deliberate gathering). Measure with the
  Bezier length, not the chord. A long side sewn to a short side gathers (good for balloon
  sleeves at the cuff), the reverse puckers and can open holes.
- An armhole/sleeve-cap seam must be sewn as segments that together cover the **whole**
  armhole loop on the body side (front armhole + back armhole + any underarm piece). Any
  unsewn stretch along that loop shows as a hole at the shoulder/underarm.

## 4. Arrangement (plates) — see also docs/ARRANGEMENT_PLATES_MD2026.md

`SetArrangement(i, arrangementIndex)` then `SetArrangementShapeStyle` + `SetArrangementPosition(i, X, Y, Z)`.
**The position is only realised after toggling the shape style** (set the other style and back).
`GetArrangementList()` belongs to the last loaded avatar.

| Plate | X | Y | Z |
|---|---|---|---|
| `Body_*` (one shared cylinder) | 50 centre front, increases toward wearer's **left**, 0/100 centre back | 0→z0.96 m, 100→z1.54 m (~5.8 mm/unit) | radial mm |
| `Leg_Skirt_*` | 0 front, increases toward wearer's **right** (25 R, 50 back, 75 L) | 80→z0.90 m | radial |
| `Arm_*_L/R` | wraps around arm: 50 top, 25 front, 75 back, 0/100 under | 0 wrist → 100 shoulder | radial |
| `Leg_Front/Back_*` | angle ≈ −15° + 3.6°·X (left leg: 85 front, 25 back, 50 inner, 0 outer) | 0→z0.156, 100→z1.006 | radius ≈ 7.5 + 1.9·Z mm |
| `Neck_Collar` | 50 = **back** of neck | | |
| `Wrist_Front_*` | works for cuffs | | |

- `Body_Back_Center_*` at X=50 lands on the **front** — the name only seeds the default X.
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
- There is no API setter for physical properties in this build. Make custom `.zfab` files:
  the `.fab` inside the zip stores `key + float32` (`fBuK/fBvK/fBhK(_v2)` bending,
  `fSuK/fSvK/fHK` stretch/shear, `fThickness` mm, `fBucklingStiffness*`); MD prepends
  bytes before `PK\x03\x04` that must be preserved. `scripts/make_zfab.py` does this.
  Proven values: boot leather = jersey ×40 bending, ×2 stretch, 1.5 mm, buckling 1;
  rigid sole = ×60 bending, ×4 stretch, 3 mm.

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

## 9. Review & verification

- Never judge from the API return codes alone. After each drape: `pattern_bounds_3d` for
  placement, then render (export OBJ → Blender headless) front/back/side/three-quarter and
  close crops of joins (armpit, shoulder, waist, ankle). Look for: holes at seams, pieces
  floating off the body, inside-out pieces (dark/backface colour), crumpling, penetration.
- The MD window can be captured with PrintWindow for a quick look at the live viewport.

## 10. Known dead ends

- Rotating sleeves 90° on arm plates (wrong; draft along y).
- Ankle plates for anything.
- Whole 3D shoe assets imported in place of garment patterns (user rejected: build as patterns).
- Soft knit boots without custom stiff fabric (crumple like cloth).
- Layers on all jacket pieces (collapse).
- Rebuild-everything-each-iteration loops — stage, checkpoint, edit in place instead.
