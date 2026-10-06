# Construction recipes for scripted MD garments

Each recipe states the construction, the numbers to start from, and the failure it prevents.
Numbers are starting points for a ~1.7 m real-scale avatar; derive the real values from the
avatar's measured girths (`scripts/measure_avatar.py`) rather than copying them.
Sources: community-tips.md (with confidence labels), md-manual.md, marvd-measured.md.

## Contents
1. Ease table
2. Bodices, shoulders, darts
3. Sleeves and armholes (set-in, drop-shoulder, balloon) — the hole problem
4. Hoods and collars
5. Bands, cuffs, hems
6. Skirts: pleats, waistbands, belts
7. Tight knits: stockings, thigh-highs, garters
8. Footwear
9. Ribbons, bows, straps
10. Hardware, prints, topstitch
11. Stylised (anime) look

---

## 1. Ease table (garment girth − body girth, at the measured line)

| Garment | Chest/hip ease | Notes |
|---|---|---|
| Rib knit / halter top, leggings, stockings | −5 % to −15 % (negative) | draft at body size, then shrink 90–95 % (Shrinkage) — or draft smaller |
| Fitted woven top | +5–8 cm | |
| Shirt | ~+10 cm | |
| Jacket over a top | +10–15 cm | |
| Oversized / drop-shoulder jacket | +20–40 cm | stiffer fabric so volume reads as silhouette, not collapse |
| Coat | +15–20 cm | |
| Rib band (hem, cuff) | band = 70–85 % of the opening it is sewn to | gathers the opening — intentional |

Too much ease is the #1 "boxy and floating" cause after wrong avatar scale. Check avatar
height first (a stylised avatar imported at the wrong unit scale behaves like cardboard).

## 2. Bodices, shoulders, darts

- Shoulder seam follows the shoulder slope: in the 2D draft the shoulder line drops ~15–20°
  from neck point to shoulder point (less, ~8–12°, for a T-pose avatar whose shoulders are
  raised). A flat (horizontal) shoulder on a sloped body tents the fabric at the neck and
  leaves a void over the shoulder.
- Front shoulder ~20 mm longer than strict measurement compensates chest pull (cgworld).
- Shape comes from **darts and curved seams**, not from simulation: bust darts / princess
  seams, back shoulder darts, curved side seams at the waist. Darts are drawn into the
  outline (no dart API) — a dart is two edges that are sewn together.
- Front/back side seams must be equal length; their angles at the hem should sum to ~180°
  so the hem stays level.
- Neckline: the back neckline is shallow (15–25 mm deep); front 60–90 mm (deeper for a
  scoop). Sum of front + back neckline = collar/hood/band length.

## 3. Sleeves and armholes — avoiding holes and pinching

The armhole is a **closed loop**: front armhole + back armhole (+ underarm side panel if any).
The sleeve cap must be sewn along the *entire* loop — any unsewn stretch is a visible hole.

**Checklist (do this every time):**
1. Draw the armhole on body pieces as a curve, not a vertical slot. Its corners: shoulder
   point (top), underarm point (bottom, where it meets the side seam).
2. Sleeve cap edge(s) length = armhole edge(s) length + cap ease: set-in woven 1.5–3 cm
   total (stylised: 0–1.5 cm), knit/drop-shoulder 0–1 cm. `check_seams()` with an
   `allow` entry for the intended ease.
3. Split the cap at a corner vertex (type 0) placed exactly where the shoulder seam lands,
   so cap-front ↔ front armhole and cap-back ↔ back armhole are separate one-to-one seams.
4. Sew the sleeve underarm seam closed and make its length match the body side seam's
   continuation at the underarm point — the 4-way junction (front, back, sleeve front,
   sleeve back) at the underarm is where holes open if any of the four edges stops short.
5. After draping, read `GetSeamlinePairGroupListInPattern(i)` for every piece — an empty
   list means the piece is unsewn. Then render the armpit crop.
6. If the seam still gapes: Strengthen the sleeve while it settles, raise collision
   thickness slightly, lower particle distance on the sleeve/armhole pieces (coarse mesh
   on tight curves leaves gaps), and check for a twisted seam (same-direction flags).

**Set-in sleeve** (fitted): cap height ≈ 1/3 of armhole loop length − 1–2 cm; cap is a
bell curve; sleeve bicep width = arm girth + 3–5 cm.

**Drop-shoulder** (oversized jackets, hoodies): shoulder seam extends past the shoulder
point by the drop D (40–80 mm); the armhole becomes nearly vertical and shallow; the
cap height shrinks to ~30–60 mm (an almost flat cap). Sleeve length is reduced by D.
Armhole depth ≈ (arm girth at the drop point + ease) / 2. In T-pose the sleeve top line
continues the shoulder line.

**Balloon / puff**: sleeve width at cap and/or wrist much larger than the armhole / cuff;
the excess gathers when the long edge is sewn to the short one (deliberate mismatch —
allow it in `check_seams`). Put elastic on the gathered segment (`SetPatternPieceElastic`)
and a stiffer fabric or layer clone with small pressure (UI-only) if volume collapses.

**Placement on a T-pose avatar via arm plates**: sleeve length on pattern y, wrapped with
`Curved`, X=50 puts the pattern centre on top of the arm. Wrap Z so 2π·radius > width.
The cap end must sit at Y≈90–100 (shoulder) — a cap arranged short of the armhole has to
travel during the drape and drags the body with it.

**Worked example:** `examples/jacket_drop_shoulder.py` — measured bodice blocks cut into colour
panels, drop-shoulder cap solved separately to the front and back armholes, balloon
sleeve cut into stripe + front + back, split partner edges, three-panel hood, mirrored
right side; 56 seams length-matched in MD, no holes at the armpit.

A-pose avatars give better cap height and armpit than T-pose; if the avatar choice is
free, drape in A-pose (plates must then be re-measured).

## 4. Hoods and collars

- Two-panel hood: height (neck seam to crown) ≈ 330–380 mm, width ≈ ½ head circumference
  + 20–40 mm. Three-panel hood (centre gusset 60–100 mm wide) holds shape with fewer
  wrinkles — preferred for stiff anime looks.
- Hood neck edge = jacket neckline (front + back) minus any front overlap. Back neckline
  shallow.
- Sew both centre-back/crown seams in the same direction (bottom→top on both sides);
  opposite directions twist the hood.
- Place each hood half behind its own shoulder blade (`Body_Back_1_L` / `_R` at their default
  X) and the centre strip on `Body_Back_Center_1` — *not* over the head unless hood-up.
  Hood halves placed on the wrong side (or stacked) drag the front necklines backwards:
  the first new jacket's fronts crossed in an X and the hem rode 150 mm up.
- Face edge facing: offset internal line ~30 mm (fold back) or a separate facing piece.
- **Dark / black hood interior** = you see the back face. Either the piece landed
  inside-out (flip the draft: mirror it, or `FlipPatternPiece`, or change arrangement
  orientation by 180°) or the back face has a different material — assign both faces the
  same material (`SetUseSameMaterialAsFront(fab, 1, True)`, front face colour only;
  writing face 1 colour has crashed MD).
- Collars and fold-down cuffs: a fold line as an internal line with fold angle (pattern JSON
  `FoldData` only via API) or build them as two layers sewn at the fold edge. Draft stand and
  fall as curved ("banana") pieces, never straight rectangles; Strengthen the stand while
  draping; put the fold line where the collar folds by itself, angle 0° or 360° (180° = flat).
- Two layers sewn together (collar/cuff pairs, facings, linings) balloon at the seam from the
  default seam fold values: set the seam fold strength to 0 or make it a Turned seam.

## 5. Bands, cuffs, hems

- Hem band 50–60 mm, cuffs 50–65 mm, face edge 30 mm (MD Japan hoodie tutorial).
- Rib bands 70–85 % of the opening, rib knit preset, particle distance 5–7.
- Add +2–3 mm additional collision thickness on bands so they ride over the body piece.
- Elastic ratio 100 % = non-stretch tape (stabilises an armhole or waistline);
  default 80 % gathers.

## 6. Skirts: pleats, waistbands, belts

- Pleated fabric needs ~3× the finished width (box or knife): the pleated top edge ÷ 3 ≈ the
  band length. Three internal lines per pleat; the sharpest pleat has the outer fold near 0°
  (mountain, toward the pattern front) and the inner fold near 360° (valley). **180° is flat,
  not a fold.** MD's Pleats Sewing works only after the internal-line ends are segment points
  on the outline (Extend/Trim & Add Point); sew the band first, then the pleated edge in the
  same direction (garment-techniques §2).
- Fold strength: the docs give 0–20, CLO staff a default of 5, practitioners type 20–100;
  read the stored value back (`ExportPatternJSON`) before relying on a number. Through the
  API, fold data is only reachable via `ExportPatternJSON` → edit → `ImportPatternJSON`
  (`set_folds`; replaces 3D placement — before draping, checkpoint first).
- Without fold data: draw pleats geometrically (separate face, underlay and return panels
  sewn at the fold edges) — robust and scriptable, at the cost of more seams.
- Strengthen while settling, then Solidify the skirt once the pleats look right.
- Stitch pleats down for the first 5–10 cm under the waistband (sew the pleat edges to
  internal lines) so they don't splay open.
- Waistband: stiff (interlining / fusible preset), sewn first; belts as separate strips
  sewn to band internal lines; buckles as imported trims or avatar-type objects.

## 7. Tight knits: stockings, thigh-highs, garters

- Leg tube width = leg girth × 0.85–0.95 (negative ease) or draft at 100 % and shrink
  weft 90–95 %. Shrink in steps while simulating; a big jump tunnels through the avatar.
- Place on `Leg_Front_*` with wrap Z chosen so the circumference exceeds the width.
- Top band: separate narrow piece, elastic, slightly tighter than the tube.
- Anti-slip: hang from a garter strap/belt (sew to internal lines on the band), raise
  friction (`SetAvatarProperties` StaticFriction/KineticFriction), Tack on Avatar (UI only).
- Final: skin offset 0–1 mm and particle distance 5 on the visible tube; otherwise the
  avatar shows through or a gap remains.

## 8. Footwear

Shoes, boots, heels and other hard-surface parts **are** built in MD: MD's own staff build a
heel, an oxford, a boot, an ice skate and a sandal entirely in MD (official "Design Stream:
Basic Shoes" / "Design Stream: Footwear"), and CLO has a shoe-last/outsole pipeline. An
early version of this skill said "model shoes outside MD"; that was wrong. Details and
sources: `footwear-sources.md`, `hardsurface-sources.md`.

**Order (every source agrees; the first pattern boots failed by doing it the other way):**
1. Collider: the foot/last as the avatar (for Mia: the barefoot OBJ, see marvd-measured §7);
   skin offset ~1 mm (`avatar_settings(md, skin_offset=1)`).
2. Final **stiff materials before the first simulation** — never drape soft and stiffen
   later (that locks cloth crumples into the "hard" part).
   - sole / platform / heel walls: MD's `V2_Non-Fabric_Trim_Hardware` (bending ~50–150 k,
     stretch 320–570 k, density ~900 g/m²) + `make_zfab.py scale … thickness=3 ratio=0.01`.
   - leather upper: `V2_Leather_Full_Grain` `bend=4 stretch=2 thickness=1.2 ratio=0.05`.
   - fold-down cuff / soft collar: leather `bend=1.5 thickness=0.8 ratio=0.1`.
   - buckling ratio (`ratio=`) is the hard-surface knob: presets ship 0.3; rigid ≈ 0.01.
3. Particle distance 3–5 on all shoe parts; Fitting quality (`simulation_quality(md,
   'fitting')`, 5 substeps) while shaping; Strengthen every shoe piece during the drape.
4. Sole first: drape/strengthen the sole (walls + outsole/insole, a closed box) and freeze it,
   then the upper; frozen pieces still collide and can be sewn to.
5. Seams sole↔upper: turned seam with fold angle 90 (pattern JSON `FoldData`, `bIsTurned` —
   `md_draft.set_folds`, before the first drape).
6. Unstrengthen and settle; **Solidify** the rigid parts last (`SetPatternPieceSolidify`).
7. Padding (padded collar, tongue, toe box volume): Layer Clone + pressure (MD ±10, CLO −70
   to pull an upper onto a last) — UI only, not in the API; with the API use a closed
   two-layer pocket and a slightly longer outer layer instead.
8. Eyelets = Button tool; laces sewn into internal lines on the piece underneath, then
   strengthened and frozen ("permanent lacing").
9. Measured result on the Necoha boots (same patterns, materials-first + Strengthen +
   Fitting + Solidify vs soft-then-stiffen): wrinkle index sole walls 4–9.5° → 2.5–3°,
   vamps 7° → 3–5°, quarters 8–11° → 6°; the platform holds its shape.

Fold-down cuffs: two layers (outer layer 1) or a fold line; thin, low collision thickness
avoids an "air cushion" fold.

## 9. Ribbons, bows, straps

- Bow: long rectangle with an internal centre line, the loop ends sewn to a shorter span
  of the centre (the mismatch gathers the knot) + a small wrapped rectangle as the knot.
  Stiff fabric keeps loops round; tails as separate tapering strips.
- Straps (garters, belts): narrow strips, elastic ratio 100 (non-stretch), sewn to internal
  lines of the host pieces (internal lines ≥ 1 mm inside the outline).
- Very small parts: particle distance 3–5.

## 10. Hardware, prints, topstitch

- Buckles, rings, plates, rigid straps: patterns with the hardware fabric (§8 materials,
  buckling ratio ~0.01, Strengthen, then Solidify/Freeze) — or, for tiny solid metal parts
  (bells, chain links, gems), an OBJ imported as trim (`ImportObjectType` 1). Buckles you
  thread fabric through: buckle skin offset 0.5–1 mm, fabric collision 0.5–1 mm.
- Prints/logos: `ImportAsGraphic` + `AddGraphicStyleToPattern` (pattern-local coordinates,
  y downward from top-left) or a texture on the fabric. Pattern UVs come from the 2D
  pieces, so prints follow folds correctly.
- Topstitch: `AddSegmentTopstitch(pattern, line, style)`; for a toon look paint it into the
  texture instead.
- Custom buttons: < 1000 vertices, mm, facing +Y, contact point at origin.

## 11. Stylised (anime) look

1. Silhouette first: correct ease + darts/curved seams + stiff fabric at PD 15–20.
2. Fewer, larger folds: bending ×2–4 of the preset, lower buckling ratio, final PD ~8–10
   on body panels, 5 only on small trims and tight curves.
3. Lock accepted regions with Solidify; inner/hidden layers can stay at PD 20.
4. Visual thickness: additional *rendering* thickness 2–4 mm (no physics cost).
5. Hard items modelled, not simulated.
6. Post: remesh/retopo, smooth tertiary wrinkles, shape keys for penetration fixes.
