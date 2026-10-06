---
name: md-garment-authoring
description: Build and refine garments, shoes and hard-surface accessories in Marvelous Designer (MD 2024–2026) through the MarvD MCP / MD Python API at professional quality — measured pattern blocks cut into style panels, exact Bezier seams that match by construction, correct arrangement-plate placement, materials-first physics (md_fabric_physics), batched building (md_api_batch), staged draping, automatic QA (stretch, holes, floating, penetration, wrinkles), details/trims, and the anime/VTuber/VRChat export pipeline. Use this skill whenever the task touches Marvelous Designer or CLO-style pattern garments, the marvd MCP tools (md_api_invoke, md_api_batch, md_workflow_execute, md_simulation_run, md_fabric_physics, md_project_state), .zprj/.zfab/.avt files, or recreating an outfit, costume, shoes or accessories from reference images as 3D clothing — even if the user only says "make the jacket fit", "fix the sleeve holes", "the boots look like cloth", "add the ribbons and buckles" or "the outfit quality is low".
---

# Marvelous Designer garment authoring (MarvD MCP)

Garment quality in MD is decided mostly **before** the simulation runs: by the pattern
(ease, shaping, seam lengths that match, closed armhole loops), by the material assigned
from the first frame, and by placing every piece on its own side of the body. More steps,
lower particle distance or rebuilding everything cannot rescue a bad draft — they make its
flaws sharper. So the effort goes into drafting with checks, every drape is followed by
measurement (not by eyeballing return codes), and MD is driven in batches, not call by call.

Silent traps that caused most failures in the first Necoha outfit (each now has a tool):
1. **Curve type.** MD point type 2 is a spline *through* the points; type 3 is a Bezier
   control. Bezier lengths computed for type-2 points made curved seams 5–25 % off.
2. **Plate conventions.** Body X runs toward the wearer's left on `_L`/front points but
   toward the right on `_R`/back-centre points; on `Arm_*_L` pattern +x is the *back* of the
   arm. Wrong guesses twist sleeves and drag fronts across the body.
3. **Material order.** Draping soft and stiffening later locks cloth crumples into shoes
   and other hard parts. Assign the final material before the first frame.
4. **Round trips.** One API call per dispatch made a garment build take many minutes; build
   with `md_api_batch` (the `md_draft` helpers do).
5. **Modal dialogs.** A dialog blocks MD until a person clicks it; everything queues
   behind. The MCP refuses known triggers and names any open dialog — relay it, don't click.

## Files

| File | Use it for |
|---|---|
| `scripts/md_geom.py` | Offline geometry: `Panel` (CCW, type-3 Bezier), `cut_x/cut_y` (block → style panels), `split_edge`, `solve`, `mirrored`, `mirror_assembly`, `check_seams`, `check_openings`, `draw_panels` |
| `scripts/md_draft.py` | MD client: `run`, `MD.api/batch/workflow/drape/save/open/bounds/export_obj`, `Batch`, `build_fabrics` (with physics), `place`, `sew_all` (full + partial seams), `sew_json` (whole garment in one pattern-JSON import), `restore_fabrics`, `verify_seams`, `seam_coverage`, `garment_groups`, `scene_report`, `fabric_physics`, `replace_fabric`, `layer_clone`, `button_pairs`, `flip_normals`, `view_images`, `hi_res_tolerance`, `mirror_arrange`, `body_x`, `avatar_settings`, `simulation_quality`, `refine`, `set_folds`, `qa` |
| `scripts/stage.py` | Generic staged build runner (open/build/drape/freeze/strengthen/solidify/quality/skin/refine/report/qa/saveas) for a project `garments/` package |
| `scripts/qa_mesh.py` | Blender QA of an OBJ export + heat maps |
| `scripts/make_zfab.py`, `scripts/fabric_table.py` | Offline fabric physics edit / preset table |
| `scripts/measure_avatar.py`, `scripts/review_render.py` | Blender: girth profile; review renders and crops |
| `examples/garment_template.py` | Skeleton of a garment module (FABRICS with physics, build, OPENINGS, GATHERS, finish) |
| `examples/jacket_drop_shoulder.py` | Worked example: blocks → panels → solved sleeve cap → split seams → 3-panel hood → mirrored side |
| MCP tools beyond `md_api_invoke` | `md_api_batch` (many calls, one dispatch, ~3 s slices continued automatically), `md_fabric_physics` (read/edit fabric physics, add/replace in MD), `md_project_state` (per-pattern frozen/active/solidified/layer/shrinkage/pressure/collision from a saved .zprj), `md_simulation_run` (≤10-step calls in ~1.5 s slices) + `md_job_get`, `md_status` (names blocking dialogs) |
| `references/marvd-measured.md` | **Read first.** Measured MD 2026 / MCP behaviour: transport & batching, curve types, sewing directions, plate tables and sign rules, pattern JSON, fabric format, OBJ/UV facts, QA calibration, dead ends |
| `references/mcp-troubleshooting.md` | Symptom → meaning → action for MCP/transport problems (unknown outcome, dialogs, confirmations, restarts) |
| `references/construction-recipes.md` | Ease table, shoulders/darts, sleeves & armholes, hoods, bands, pleats, knits, footwear & hard surface, bows, hardware, anime look |
| `references/garment-techniques.md` | Sourced construction research: 15-rule cheat sheet (§0), per garment type (tops/knits, skirts & pleats, pants, dresses, jackets/hoodies/collars/lapels, gathers/ruffles/smocking, corsets), generic tools with values (§8), composite recipes (§9), conflicts/gaps (§10) |
| `references/details-trims.md` | Zippers, buttons, pockets, belts/buckles/rings/chains, ribbons/bows, lace/sheer, fur, topstitch, prints/patches, hardware & charms |
| `references/pipeline-anime-vrchat.md` | Custom/stylised avatars, A/T pose, export, retopology, UV/texture baking, rigging/weights, VRChat/Unity |
| `references/md-features-automation.md` | MD 2024–2026 features and which are reachable by API / pattern JSON / file edit / UI only; shortcuts |
| `references/fabric-presets.md` | Decoded physics of every installed fabric preset |
| `references/api-reference.md`, `md-manual.md`, `community-tips.md` | API signatures and gaps; official semantics; practitioner numbers |
| `references/footwear-sources.md`, `hardsurface-sources.md` | Sourced shoe / hard-surface workflows |

Put `scripts/` on `PYTHONPATH`. A garment module defines `build() -> (pieces, seams)`,
`FABRICS`, `PREFIXES`, `ORIGIN`, and ideally `OPENINGS`/`GATHERS` (`examples/garment_template.py`).

## Workflow

### 0. Spec from the reference
Per garment: silhouette, ease, lengths as body landmarks, panel/colour layout, seams,
material character, hard parts (soles, heels, buckles, plates), and every detail (ribbons,
prints, hardware). Compare feature by feature; "looks different" is usually construction.
Read `garment-techniques.md` / `details-trims.md` for the item at hand before drafting.

### 1. Avatar
- Real-world scale (1.5–1.8 m). Measure girths with `measure_avatar.py`; draft from them.
- Remove baked-in shoes before footwear (marvd-measured §7). Skin offset 3 mm while
  drafting; 0–1 mm at the end (~1 mm for shoes on a last). A-pose drapes sleeves best; with a
  fixed T-pose use its plate tables. Custom avatars: `pipeline-anime-vrchat.md`.

### 2. Draft (offline, milliseconds)
- Whole blocks from measurements → `cut_x/cut_y` into style panels (style seams match by
  construction); curved edges with one or two Bezier controls.
- Partner edges joining several panels: `split_edge` at the partner lengths.
- Shape parameters that must hit a length: `solve` (sleeve cap halves to front/back armholes).
- Other side: `mirror_assembly(left, seams, name_map, mirror_arrange, edge_map)`.
- `check_seams(..., allow=GATHERS)`, `check_openings(..., OPENINGS)`, `draw_panels` and look.

### 3. Materials (before the first drape)
`FABRICS = {key: (preset, colour, {'scale': {'bending': 3}, 'set': {'buckling_ratio': 0.01}})}`
— `build_fabrics` writes edited copies through `md_fabric_physics` and adds them in one
batch. Choose the base preset from `fabric-presets.md`. Anime cloth: bending ×2–4. Leather
uppers: leather ×4, ratio 0.05. Rigid parts: hardware preset, thickness 3, ratio 0.01.

### 4. Build in MD (a few dispatches)
`stage.py ... <garment>` or by hand: `build_fabrics` → `place` (outline, names, internal
lines, fabric, particle distance, layer, collision, shrinkage, arrangement) → `sew_json` when
the scene holds only this garment (one import: 56 seams 16.6 s → ~5 s, identical seams; the
stage runner does this automatically and passes a garment's `folds()`), else `sew_all` →
`verify_seams` (MD's own lengths) → `seam_coverage` → `garment_groups` (one connected group
per garment unless a part is meant to be separate). Partial seams (MD 2026.1.219+: slits,
vents, a collar sewn only along part of a neckline, a sleeve opening): add
`ranges=((sa, ta), (sb, tb))` as the 6th seam element — fractions of each line from its own
start, start < end; checks compare the sewn portions. Per-panel options go in
`Panel(extra=...)`: `collision` (mm), `shrink` (w%, h%), `elastic` ({edge or `'*'`: ratio% or
(ratio%, strength)}: 100 = non-stretch tape on armholes/necklines, 80 = MD's default
gather, 60–75 shirring),
`strengthen` (True for collars, cuffs, pleated or hard pieces while draping). Fold angles /
turned seams: `set_folds` right after sewing, before any drape. Check placement with
`md.bounds(prefix)`: every L piece at +x, R at −x, fronts at +z, hood halves behind their own
shoulder blades.

### 5. Drape in stages
Inner → outer, one garment per stage; freeze finished garments; `saveas:` a checkpoint per
stage and `open:` it instead of rebuilding. Hard parts: Strengthen while draping, Fitting
quality, unstrengthen and settle, Solidify last. Layers only for single overlays (reset to 0);
collision thickness 1–2 mm on outer layers.

### 6. Refine
`refine:<garment>:15/40,10/40,8/50` (particle distance in steps with a settle each). Anime
look: ~8 on body panels, 3–5 on trims, bands, shoes. Then optionally skin offset 0–1 mm and
Fitting quality for the final settle.

### 7. Details
Ribbons, bows, belts, buckles, chains, bells, prints, stitches: `details-trims.md` — most are
patterns or internal lines sewn to a host piece, graphics placed with `place_graphic`, and
small rigid metal parts imported as trims. **Buttons (MD 2026.1.219+)**: `button_pairs(md, a,
edge, b, edge, count=n | at=[mm...], offset=12)` places buttons on one edge and matching holes
on the other and fastens them in one batch — call it before the drape that closes the front
(fastening only joins pairs within `max_distance`, 80 mm; an open front falls apart); measured
46 mm → 2–4 mm after the drape. Buttonhole width and height go together or not at all.

### 8. QA every stage — `qa:<tag>` (or `await qa(md, tag, prefixes=...)`)

| column | good | investigate |
|---|---|---|
| `str95` stretch p95 | < 0.05 wovens | > 0.15: too small/short, twisted seam, wrong side placement |
| `str%` edges > 8 % stretched | < 5 % wovens (knits under negative ease 40–60 % expected) | large on a woven: strain ring (armhole/cap) |
| `pen%` | 0 | > 1: particle distance, collision thickness, inner layer frozen? |
| `gap50/gap90` mm | close-fitting 4–15 | 50+ on a fitted piece = floating / boxy |
| `wrk` wrinkle ° | 1–3 smooth, 5–8 jacket | > 15 crumpled: material, seam mismatch, particle distance |
| `back%` | ≈ 0 on pieces lying on the body | high: inside-out (mirror the draft / flip); hoods down and open fronts show their inside legitimately |
| `open` chains | intended openings only | unexpected chain = hole; `nearest other` 8–40 mm next to a seam = gap |

Then render and compare with the reference: `view_images(md, out_dir)` gives MD's own
front/back/side/three-quarter viewport images in one batch (no Blender; MD 2026.1.219+), and
`review_render.py` crops armpit, shoulders, torso and feet from an OBJ export. `report:<prefix>` lists particle distance / layer / collision / shrinkage /
solidify / fabric / seam groups per pattern. Report honestly what still looks wrong.

### 9. Export / rigging (when the outfit goes to an avatar)
`pipeline-anime-vrchat.md`: thickness, retopology/quad remesh, UVs and baking, weight
transfer, shape keys for penetration, polycount budgets.

## Construction numbers that decide quality (sourced; full detail in `garment-techniques.md`)

| Topic | Rule (start here, then verify on the drape) |
|---|---|
| Scale & resolution | Real human scale. Particle distance 20 while drafting → 10 → 5 final (never jump straight down); anime look ~8 body / 3–5 trims. Hi-Res finish: PD 5, collision 1 mm, skin offset 0, quality Complete. |
| Seam lengths | Pairs that differ > 5 mm wrinkle or pucker (MD's own Check Sewing Length threshold): `verify_seams`. Unequal lengths are what create wrinkles, so make them equal unless you mean ease or gathers. |
| Fold angle | 180° = flat; toward 0° folds to the pattern front (mountain), toward 360° to the back (valley). Fold strength scale is inconsistent across sources: read the stored value back. |
| Two plies sewn together | Lining, Layer Clone, collar/cuff pairs inflate at the seam. Use ONE of: seam fold strength 0, Turned seam, Press, Binding. Lapels: folds back to 180°, Turned facing seams, Strengthen, simulate, then fold; a twisting lapel: remove Set Sublayer. |
| Collars | Curved ("banana") stand and fall, never straight rectangles; Strengthen/Bond the stand; fold line at 0/360°, placed where the collar folds by itself. |
| Pleats | Pleated edge ≈ 3× band length; 3 internal lines per pleat (outer fold ≈0°, inner ≈360°); sew the band first; Strengthen while simulating, then release. |
| Gathers / tiers | Gathered edge 1.3–2× its partner (tiers 1.3–1.4×, frills 2× with a 100 % elastic on the attach line). Shirring elastic 60–75 %, smocking ≈ 60 %. |
| Elastic | New elastic = 80 % of length; 100 % = non-stretch tape (stops necklines/armholes/straps over-stretching); strength 10. |
| Layering | Inner → Freeze → outer; or Layer values (outer higher) for one drape, then reset all to 0. Unfreeze before the final wrinkle pass. |
| Inflation (puffers) | Layer Clone + equal and opposite pressure ±10 to ±20 (±1–5 subtle). Pressure is UI-only: inject a template (below) or approximate with a longer outer layer. Quilt lines before cloning. |
| Sheer / tulle | Collision ≈ 1 mm, fabric thickness 0.05 mm; hoops as a frozen pattern or an OBJ loaded as avatar. |
| Corsets | Boning strips frozen, never simulated; Turned seams at bone edges; skin offset 0–1. Lacing tool (2026.0+) with higher curvature. |
| Dressing tricks | Kimono/wrap: body shrinkage 80 % while dressing, then 100 %. Pins shape, but remove them before the final sim; add pockets/stitches late (they slow and destabilise the sim). |

## Symptom → cause → fix

| Symptom | Likely cause | Fix |
|---|---|---|
| Hole at armpit / shoulder join | Unsewn stretch of the armhole loop; cap ≠ armhole; sleeve front/back swapped (arm plate +x = back) | Blocks + `split_edge` + `solve`; `check_openings`; `verify_seams` |
| Fronts cross / hem rides up | A piece on the wrong side (often hood halves) drags the neckline | `mirror_arrange`, `bounds` before draping |
| Boxy, standing off the body | Too much ease (1280 mm chest on an 847 mm body), flat shoulder, no darts | Ease table, 8–12° slope (T-pose), darts/curved seams |
| Crumpled cloth | Seam mismatch; soft fabric; type-2 curves | Exact Bezier, `check_seams`, bending ×2–4, refine |
| Shoes/hard parts like cloth | Soft first, stiff later; buckling ratio 0.3 | Hard material before frame 1, ratio 0.01, Strengthen → Solidify |
| Dark / inside-out panel | Back face out | `flip_normals(md, [panel])` (MD 2026.1.219+), or mirror the draft; share front material to back |
| Fabric lost its colour/name after a physics swap | `ReplaceFabric` loads the whole file | `replace_fabric` (re-applies the look in the same batch) |
| Explodes / twists | Same-direction seam flags; edge sewn to itself | Endpoint rule (`reverse=True` = A.start↔B.end) |
| Pleats splay | No fold data | `set_folds` before draping, or geometric pleats; Strengthen → Solidify |
| MD stops answering | Modal dialog or long native call | `md_status` (names the dialog) → `mcp-troubleshooting.md` |

## Not reachable from the API (and what to do instead)
UI-only: pressure, tacks, adding pins, fold arrangement, pleats tools, superimpose, steam,
bond/skive, puckering, piping/binding, zipper creation on a seam, glue, lacing, 3D pen /
flatten, auto fitting, avatar size editor. Physics setters do not exist; fold angle, turned
seams, seam allowance and notches exist only in pattern JSON. Since MD 2026.1.219 the API also
does partial sewing, button pairs + fastening, normal flips, seam-connectivity groups, standard
view images and Hi-Res tolerances (`api-reference.md` "MD 2026.1.219 additions");
freeze/strengthen/pressure/elastic have no getters. Setters that DO exist: elastic and
shirring per line, strengthen/solidify/freeze, shrinkage, collision thickness, layer,
topstitch styles. Enum-typed arguments (`PlaceTopstitchOnInternalLine`'s
`CloApiAnchorPoint`, `SetMaterialProperties` option fields) take
`{"$enum": "Name", "name": "<member>"}` (a wrong name lists the members; effects unverified).
Routes, best first:
1. **Do it with what the API has** — `md_fabric_physics` for physics; `set_folds` (pattern
   JSON, pre-drape) for creases/turned seams; sew to internal lines instead of tacking;
   two-layer pockets with a longer outer layer instead of pressure; precise arrangement
   instead of fold arrangement; `layer_clone` (index-safe wrapper of `LayerClonePatternPieceMove`)
   for linings, double-layer collars and puffer shells.
2. **Read back from a saved project** — `md_project_state(path)` reports per pattern frozen,
   active, solidified, layer, shrinkage, pressure, collision thickness (save first).
3. **Template injection** — build the UI-only state once by hand (pressure pair, tacks, pins,
   piping, puckering), save it as `.zpac`/`.zprj`, load with `ImportZpac` or `ImportZprj`
   (`bAppend=True`), then adjust geometry by API.
4. **Ask the user** for a one-off UI action when nothing else works; never click MD dialogs.
Details per feature (UI paths, shortcuts, file fields): `md-features-automation.md`.

## Working efficiently
- Validate offline first (milliseconds) — a failed drape costs minutes.
- Batch: one dispatch per build/sew/verify/report; never loop single `md_api_invoke` calls
  over pieces. Long batches run as ~3 s slices automatically (MD stays responsive).
- Sewing is a flat ~280 ms of MD time per `AddSeamlinePairGroup` call (avatar or not,
  arranged or not); build each garment in its own stage so `sew_json` can sew it in one
  import. A pattern-JSON import resets the fabrics' physics/texture: `sew_json`/`set_folds`
  reload fabrics made by `build_fabrics` in the same session (`restore_fabrics`) — fabrics
  from elsewhere print a warning.
- Short drapes of loose, open garments differ run to run (same build, same steps): compare
  QA numbers or settled drapes, not single 100-step snapshots.
- Automatic safety checkpoints (~4 s full saves) now run only before destructive or
  scene-replacing calls; keep your own stage checkpoints and pass `checkpoint=False`
  (`md_draft` does). Draping never checkpoints unless `md_simulation_run(checkpoint=True)`.
- A call made while MD shows a dialog is refused at once with `MD_MODAL_DIALOG_OPEN` and the
  dialog title: nothing was sent, so ask the user to close it and simply retry.
- Stage + checkpoint + edit in place (`morph_patterns`, `delete:<garment>` + rebuild only it).
- Probe unknown behaviour with one small piece and record it in `marvd-measured.md`.
