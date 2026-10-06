---
name: md-garment-authoring
description: Build and refine garments, shoes and hard-surface accessories in Marvelous Designer (MD 2024–2026) through the MarvD MCP / MD Python API at professional quality — measured pattern blocks cut into style panels, exact Bezier seams that match by construction, correct arrangement-plate placement, materials-first physics (custom .zfab), staged draping, refinement, and automatic QA (stretch, holes, floating, penetration, wrinkles) with heat-map renders. Use this skill whenever the task touches Marvelous Designer or CLO-style pattern garments, the marvd MCP tools (md_api_invoke, md_workflow_execute, md_simulation_run, md_batch_edit), .zprj/.zfab files, or recreating an outfit/costume/shoes from reference images as 3D clothing — even if the user only says "make the jacket fit", "fix the sleeve holes", "the boots look like cloth", "the skirt doesn't match the reference" or "the outfit quality is low".
---

# Marvelous Designer garment authoring (MarvD MCP)

Garment quality in MD is decided mostly **before** the simulation runs: by the pattern
(ease, shaping, seam lengths that match, closed armhole loops), by the material assigned
from the first frame, and by placing every piece on its own side of the body. More steps,
lower particle distance or rebuilding everything cannot rescue a bad draft — they make its
flaws sharper. So most of the effort goes into drafting with checks, and every drape is
followed by measurement, not by eyeballing return codes.

Three silent traps caused most failures in the first Necoha outfit; the tools below exist
to make them impossible:
1. **Curve type.** MD point type 2 is a spline *through* the points; type 3 is a Bezier
   control. Computing Bezier lengths for type-2 points made every curved seam 5–25 % off.
2. **Plate conventions.** Body X runs toward the wearer's left on `_L`/front points but
   toward the right on `_R`/back-centre points; on `Arm_*_L` pattern +x is the *back* of the
   arm. Wrong guesses twist sleeves and drag fronts across the body.
3. **Material order.** Draping soft and stiffening later locks cloth crumples into shoes
   and other hard parts. Assign the final material before the first frame.

## Files

| File | Use it for |
|---|---|
| `scripts/md_geom.py` | Offline geometry: `Panel` (CCW check, type-3 Bezier), `cut_x/cut_y` (block → style panels), `split_edge` (match partner seams), `solve` (fit a shape parameter to a length), `mirrored`, `mirror_assembly` (derive the other side + its seam flags), `check_seams`, `check_openings`, `draw_panels` (PNG pattern sheet) |
| `scripts/md_draft.py` | MD side: `run`, `MD.api/api_confirm/workflow/drape/save/open/bounds/export_obj`, `build_fabrics`, `place`, `sew`, `verify_seams` (MD's own lengths), `seam_coverage`, `mirror_arrange`, `body_azimuth/body_x`, `avatar_settings`, `simulation_quality`, `refine`, `set_folds` (fold angle via pattern JSON), `qa` |
| `scripts/qa_mesh.py` | Blender QA of an OBJ export: stretch from 2D UVs, penetration/gap to avatar, wrinkle index, backface, open boundary chains; heat-map renders |
| `scripts/make_zfab.py` | `info` / `scale` / `blend` fabric physics (bending, stretch, buckling ratio, thickness, density) — the API has no physics setters |
| `scripts/measure_avatar.py`, `scripts/review_render.py` | Blender: body girth profile; front/back/side/¾ + crop renders |
| `examples/jacket_drop_shoulder.py` | Worked example: blocks → panels → solved sleeve cap → split seams → 3-panel hood → mirrored side |
| `references/marvd-measured.md` | **Read first.** Measured MD 2026 behaviour: curve types, sewing directions, plate tables and sign rules, pattern JSON, fabric file format, OBJ/UV facts, QA calibration, dead ends |
| `references/construction-recipes.md` | Ease table, shoulders/darts, sleeves & armholes, hoods, bands, pleats, knits, **footwear & hard surface**, bows, hardware, anime look |
| `references/api-reference.md` | Function signatures, units, what is not exposed and the workaround |
| `references/md-manual.md`, `community-tips.md` | Official semantics/defaults; practitioner numbers with confidence labels |
| `references/footwear-sources.md`, `hardsurface-sources.md` | Sourced shoe/hard-surface workflows (MD staff streams, CLO shoe pipeline, preset values) |

Put `scripts/` on `PYTHONPATH` (or `sys.path.insert`). Garment modules define `build()`
returning `(pieces, seams)` plus `FABRICS`, `OPENINGS` (intended unsewn edges) and
`GATHERS` (intended length differences), so a driver can refuse a bad draft before MD.

## Workflow

### 0. Spec from the reference
Per garment: silhouette, ease, lengths as body landmarks, the panel/colour layout, seams,
material character, and which parts are hard (soles, heels, buckles, plates). Compare the
reference feature by feature; "looks different" is usually construction, not settings.

### 1. Avatar
- Real-world scale (1.5–1.8 m). Measure girths with `measure_avatar.py` and draft from them.
- Remove baked-in shoes before footwear (marvd-measured §7). Skin offset 3 mm while
  drafting; 0–1 mm only at the end (or ~1 mm for shoes on a last).
- A-pose drapes sleeves best; if the pose is fixed (T-pose here), use its plate tables.

### 2. Draft (offline, milliseconds)
- Draft **whole blocks** from measurements (front/back bodice, sleeve), then `cut_x/cut_y`
  them into style panels — style seams then match by construction.
- Curved edges: one or two Bezier controls (`md_geom` emits type 3).
- Partner edges that join several panels: `split_edge` at the partner lengths
  (back shoulder ↔ front panels, armhole ↔ sleeve stripe/ivory, band ↔ hem panels).
- Shape parameters that must hit a length: `solve` (e.g. sleeve cap half-width to the
  armhole length, separately for front and back).
- Other side: `mirror_assembly(left, seams, name_map, mirror_arrange, edge_map)`.
- `check_seams(seams, allow=GATHERS)` and `check_openings(pieces, seams, OPENINGS)`;
  `draw_panels(...)` and look at the sheet.

### 3. Place
- `mirror_arrange` / `body_x(point, azimuth)` encode the measured sign rules. Put each piece
  where it ends up, on its own side. Hood halves go behind their shoulder blades.
- Right after `place()`: `md.bounds(prefix)` — every L piece at +x, R at −x, fronts at +z.

### 4. Sew and verify in MD
- `sew()` flags are endpoint pairs: `reverse=True` = A.start↔B.end. Ask which corner must meet
  which; for CCW pieces lying side by side that is `reverse=True`.
- `verify_seams(md, seams, allow=GATHERS)` (MD `GetLineLength` on both sides) and
  `seam_coverage(md, pieces)`. Fold angles/turned seams: `set_folds` now, before any drape.

### 5. Materials (before the first drape)
- Presets from the MD Fabric folder; stiffen with `make_zfab.py scale` (all v1/_v2 keys).
  Anime cloth: bending ×2–4. Leather upper: leather ×4, ratio 0.05. Rigid parts: MD's
  hardware preset, thickness 3, buckling `ratio=0.01`.
- Colour: solid PNG + front material shared to back (`build_fabrics`).

### 6. Drape in stages
- Inner → outer, one garment per stage; freeze finished garments; save a checkpoint
  `.zprj` per stage and reopen it instead of rebuilding.
- Hard parts: Strengthen while draping, Fitting quality, unstrengthen and settle, then
  Solidify (marvd-measured §5, recipes §8).
- Layers only for single overlays (reset to 0); collision thickness 1–2 mm on outer layers.

### 7. Refine
`refine(md, pieces, schedule=((10, 40), (8, 50)))` — particle distance in steps with a
settle each; anime look stops at ~8 on body panels, 3–5 on trims, bands, shoes. Then
(optionally) skin offset 0–1 mm and Fitting quality for the final settle.

### 8. QA every stage — `await qa(md, tag, prefixes=(...))`
Read the table it prints (one row per pattern):

| column | good | investigate |
|---|---|---|
| `str95` stretch p95 | < 0.05 wovens | > 0.15: too small/short, twisted seam, wrong side placement |
| `str%` edges > 8 % stretched | < 5 % wovens (knits under negative ease 40–60 % is expected) | large on a woven: strain ring (armhole/cap) |
| `pen%` | 0 | > 1: lower particle distance, collision thickness, inner layer frozen? |
| `gap50/gap90` mm | close-fitting 4–15 | 50+ on a fitted piece = floating / boxy (ease, slope, darts) |
| `wrk` wrinkle ° | 1–3 smooth, 5–8 jacket | > 15 crumpled: material, seam mismatch, particle distance |
| `back%` | ≈ 0 on pieces lying on the body | high: inside-out piece (mirror the draft / flip) — hoods down and open fronts legitimately show their inside |
| `open` chains | intended openings only | unexpected chain = hole; `nearest other` 8–40 mm next to a seam = gap |

Then render (`review_render.py` crops: armpit, shoulders, torso, feet) and compare with the
reference. Report honestly what still looks wrong.

## Symptom → cause → fix

| Symptom | Likely cause | Fix |
|---|---|---|
| Hole at armpit / shoulder join | Unsewn stretch of the armhole loop; cap ≠ armhole; sleeve front/back swapped (arm plate +x = back) | Cut blocks + `split_edge` + `solve`; `check_openings`; `verify_seams` |
| Fronts cross / hem rides up | A piece placed on the wrong side (often hood halves) drags the neckline | `mirror_arrange`, `bounds` check before draping |
| Boxy, standing off the body | Too much ease (e.g. 1280 mm chest on an 847 mm body), flat shoulder, no darts | Ease table, 8–12° slope (T-pose), darts/curved seams |
| Crumpled cloth | Seam mismatch; soft fabric; type-2 curves | Exact Bezier, `check_seams`, bending ×2–4, refine |
| Shoes/hard parts like cloth | Soft first, stiff later; buckling ratio 0.3 | Final hard material before frame 1, ratio 0.01, Strengthen → Solidify |
| Dark / inside-out panel | Back face out | Mirror the draft or flip; share front material to back |
| Explodes / twists | Same-direction seam flags; edge sewn to itself | Endpoint rule; never self-sew |
| Pleats splay | No fold data | `set_folds` (before drape) or geometric pleats; Strengthen → Solidify |

## Working efficiently
- Validate offline first (geometry checks cost milliseconds; a failed drape costs minutes).
- Stage + checkpoint + edit in place (`morph_patterns`, `delete_patterns` + rebuild only the
  affected garment) — never re-run the whole outfit to change one piece.
- When MD behaves differently from these notes (new build/avatar), probe with a small piece
  (see the probes described in marvd-measured), update `references/marvd-measured.md`, go on.
