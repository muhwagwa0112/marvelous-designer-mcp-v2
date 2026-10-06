---
name: md-garment-authoring
description: Build and refine garments in Marvelous Designer (MD 2024–2026) through the MarvD MCP / MD Python API at professional quality — pattern drafting with real ease and shaping, matched sewing, arrangement-plate placement, staged draping, fabric physics (custom .zfab), particle-distance/skin-offset refinement, fit verification and in-place edits. Use this skill whenever the task touches Marvelous Designer, CLO-style pattern garments, the marvd MCP tools (md_api_invoke, md_workflow_execute, md_simulation_run, md_batch_edit), .zprj/.zfab files, or recreating an outfit/costume from reference images as 3D clothing — even if the user just says "make the jacket fit", "fix the sleeve holes", "the boots look like cloth", "the skirt doesn't match the reference" or "the outfit quality is low".
---

# Marvelous Designer garment authoring (MarvD MCP)

Garment quality in MD is decided mostly **before** the simulation runs: by the pattern
(ease, shaping, matched seam lengths, closed armhole loops), by the fabric's physics, and
by placing pieces where they belong. More simulation steps, more rebuilds, or lower
particle distance cannot rescue a bad pattern — they only make its flaws sharper. So the
workflow below spends most of its effort on drafting and verification, and treats the
simulator as the last step.

## Reference files (read when the step needs them)

| File | Read it when |
|---|---|
| `references/marvd-measured.md` | Always before scripting: measured API/MCP behaviour, arrangement plates, known dead ends. Wins over generic docs. |
| `references/construction-recipes.md` | Drafting any garment: ease table, shoulders/darts, sleeves & armholes (holes), hoods, bands, pleats, stockings, footwear, bows, hardware, anime look. |
| `references/api-reference.md` | Looking up a function, its args/units, what is *not* exposed and the workaround (pattern JSON, custom .zfab). |
| `references/md-manual.md` | Official semantics/defaults: particle distance, simulation modes, layer/freeze/solidify/strengthen, fold angle, elastic, fabric properties, export. |
| `references/community-tips.md` | Symptom→fix table and practitioner numbers, with confidence labels. |

Scripts (copy next to your garment scripts or add the folder to `PYTHONPATH`):

- `scripts/md_draft.py` — MCP client (`run`, `MD.api/workflow/drape/save/open/bounds`) and
  drafting helpers (`Panel` with CCW check, `mirrored`, `place`, `arrange`, `sew`,
  `build_fabrics`, **`check_seams`** to refuse length-mismatched seams before sewing).
- `scripts/make_zfab.py` — derive a stiffer/thicker custom fabric from a preset (the API has
  no physics setters).
- `scripts/measure_avatar.py` — Blender: slice an avatar OBJ into girth/height profiles.
- `scripts/review_render.py` — Blender: render front/back/side/¾ and close crops of an OBJ export.

## Workflow

### 0. Read the reference, then write a garment spec
For each garment list: silhouette (fitted / regular / oversized), ease at chest/waist/hip,
lengths as body landmarks (crop at underbust, mid-thigh…), pieces and their seams,
fabric character (stiff leather, rib knit, sheer, twill), and what must be **modelled
instead of simulated** (soles, platforms, buckles, bells, chains, gems — see recipes §8,
§10). Compare with the reference images feature by feature; a garment that "looks
different from the reference" usually has the wrong construction, not the wrong settings.

### 1. Prepare the avatar
- Check real-world scale (height ~1.5–1.8 m). Wrong scale makes everything boxy.
- Measure girths (chest, underbust, waist, hip, thigh, arm at bicep/wrist, neck) with
  `measure_avatar.py` from an avatar OBJ export; draft from these numbers.
- Remove baked-in shoes before footwear work (marvd-measured §7).
- Keep skin offset 3 mm while drafting (`SetAvatarProperties`), lower it only at the end.
- A-pose gives better sleeves than T-pose; if the pose is fixed, follow its plate table.

### 2. Draft patterns (2D, millimetres, counter-clockwise)
- Use `Panel` edges = one MD line per named edge (corner type 0 + curve controls type 2).
- Apply the ease table, sloped shoulders, darts/curved seams, shallow back neckline,
  curved armholes (recipes §1–§3). Prefer real garment construction over shortcuts like
  vertical-slot armholes or flat shoulders — those are what make garments boxy and holey.
- Put corners exactly where seams meet (cap apex ↔ shoulder seam, underarm point ↔ side
  seam), so every seam is a whole-line pair.
- Run `check_seams(seams, allow={…deliberate gathers…})` before touching MD. Every
  mismatch you did not intend becomes a pucker, a strain ring or a hole.

### 3. Place (arrangement)
- Use measured plate coordinates (marvd-measured §4). Position only takes effect after
  toggling the shape style; `place()` does this.
- Curved wrap: plate circumference must exceed the piece width — compute Z.
- Put each piece where it ends up (sleeve cap at the shoulder, hood behind the back, not
  over the head). Pieces that must travel far during the drape drag everything with them.
- Right-side plates wrap mirrored: curved pieces use the mirrored draft, flat ones don't.

### 4. Sew
- `sew()` defaults to opposite directions (correct for two CCW pieces); flip it across a
  mirrored↔unmirrored pair. Same-direction flags make a twisted seam that explodes.
- Close every loop: armholes, necklines, waistbands, tubes. After sewing, every piece
  should have a non-empty `GetSeamlinePairGroupListInPattern(i)`.
- Never sew an edge to itself (modal dialog freezes MD).

### 5. Fabric
- Start from presets in the MD Fabric folder; for stiffness/thickness the API has no
  setters — derive a custom `.zfab` with `make_zfab.py` (bending ×2–4 for a clean anime
  look, ×40–60 for leather soles/boot walls, thickness in mm).
- Assign colour with a solid PNG + front material shared to back (marvd-measured §6).

### 6. Drape in stages (inner → outer)
- Particle distance 20 for the first drape (10 for small pieces), Normal quality.
- Drape one garment, verify (step 8), `SetPatternFreeze` it, save a checkpoint `.zprj`,
  then start the next. Reopen checkpoints instead of rebuilding from scratch.
- Use `SetPatternLayer` only for a single overlay piece and reset to 0 after it settles;
  use `SetAddlThicknessCollision` (1–3 mm) on outer layers and bands instead.
- Strengthen pieces that must fold/pleat or hold volume while they settle; Solidify
  pieces whose drape is accepted (or that must stay rigid).

### 7. Refine for final quality
- Lower particle distance in steps (20 → 15 → 10 → 7 → 5), settling each step. For an anime
  look stop at ~8–10 on body panels and use 5 (or 3) only on bands, trims, tight curves.
- Only after PD is low: skin offset 0–1 mm, collision thickness ~1 mm, Fitting quality
  (`SetSimulationQuality(2, 0)`) — the MD "Hi-Res" preset is PD 5 / collision 1 / skin 0 /
  Complete. Lowering skin offset at PD 20 makes the avatar poke through.
- Fix local problems locally (morph that piece, shrink that band) and re-settle.

### 8. Verify — every stage, not just at the end
- Placement: `pattern_bounds_3d` per garment prefix.
- Seams: seam groups per piece non-empty; `GetLineLength` on both sides of suspicious seams.
- Look: export OBJ and render (`review_render.py`) front/back/side/¾ plus close crops of
  armpit, shoulder, neckline, waist, hem, wrists, feet. Inspect for: holes at joins,
  pieces floating off the body, dark/inside-out panels, penetration, micro-crumpling,
  silhouette vs reference.
- Diagnose with the symptom table below, change the pattern or physics, and re-drape from
  the stage checkpoint.
- Report results honestly: say what still looks wrong in the renders.

## Symptom → cause → fix

| Symptom | Likely cause | Fix |
|---|---|---|
| Hole at armpit / shoulder join | Armhole loop not fully sewn; cap shorter than armhole; 4-way underarm junction edges stop short; twisted seam; coarse PD on tight curve | Recipes §3 checklist; `check_seams`; corner at cap apex; lower PD locally; Strengthen sleeve while settling |
| Boxy, standing off the body | Too much ease; flat shoulder; no darts; skin offset still 3 mm; wrong avatar scale; stiff fabric everywhere | Re-draft with ease table, slope, darts; refine step 7 |
| Many small wrinkles / crumpled | Seam length mismatch; soft fabric at low PD; shrinkage < 100 % on wovens | Equalise seams; raise bending (custom zfab); PD 8–10 |
| Garment slides / floats | No anchor; low friction | Hang from belts/straps; avatar friction up; elastic band; negative ease for knits |
| Dark/black panel | Back face visible (inside-out) or different back material | Flip/mirror the draft or orientation 180°; share front material to back |
| Explodes / flies away | Twisted seam; pressure on unsewn piece; edge sewn to itself | Fix directions; re-check seams |
| Shoe/hard part crumples | Cloth solver on rigid part | Model it (recipes §8) or stiff zfab + Solidify |
| Pleats splay / vanish | No fold data, soft fabric | Fold via pattern JSON or geometric pleats; stitch down top; Strengthen then Solidify |
| Piece penetrates another garment | Layer order / collision thickness | Freeze inner; add collision thickness on outer; layer 1 then back to 0 |

## Working efficiently (the user notices wasted cycles)
- Build garment by garment with checkpoints; never re-run the whole outfit to change one
  piece. Use `morph_patterns` (move outline points in place), `delete_patterns` + re-add
  only the affected pieces, and `open_project` on the last good checkpoint.
- Validate geometry offline first (`check_seams`, CCW, widths vs wrap circumference) —
  it costs milliseconds; a failed drape costs minutes.
- When a measured behaviour contradicts these notes (new MD build), probe it with a small
  test piece, update `references/marvd-measured.md`, and continue.
