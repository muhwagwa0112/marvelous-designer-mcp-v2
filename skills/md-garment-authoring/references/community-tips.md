# Marvelous Designer: Community Knowledge and Pro Tips for Garment Quality

Target reader: an AI agent drafting garments by script for a stylized anime/VTuber avatar.
Observed symptoms to fix: boxy silhouettes, crumpled cloth, holes at sleeve/body joins, poor fit,
cloth-like crumpling on shoes.

Research date: 2026-10-06. Method: WebSearch + WebFetch, plus text extraction of the official
"Creator's Field Guide 2024" PDF (CLO Virtual Fashion). Several primary pages (Polycount threads,
Marvelous Designer support articles, ArtStation blogs, Reddit) returned HTTP 403 to the fetcher; for those
only the search-engine snippet was available.

Confidence labels:
- **[OFFICIAL]** = from the MD Field Guide 2024 PDF or MD support/manual text (snippet or full).
- **[PRACTITIONER]** = stated by a named artist / article / forum answer (fetched text).
- **[SNIPPET]** = only seen in a search-engine summary; page itself not fetched (treat as likely but unverified).
- **[SEWING]** = real-world pattern-making rule; transfer to MD is reasoned, not verified by an MD source.
- **[UNVERIFIED]** = inference or paraphrase I could not confirm in a source.

---

## 0. TL;DR priority list for the agent (mapped to the symptoms)

| Symptom | Most likely causes (community consensus) | First fixes to script |
|---|---|---|
| Boxy | Too much ease; stiff preset everywhere; avatar at wrong scale; no darts/shaping; garment simulated at PD 20 and never refined | Check avatar is real-world scale (~1.5-1.8 m); reduce ease; add darts / curved side seams; Skin Offset 3 -> 0-1 mm at the end; tack waist/underbust; use elastic on hems/cuffs |
| Crumpled (too many small wrinkles) | Sewing lines of unequal length forcing gathers; low bending; low PD with soft fabric; shrinkage < 100% | Equalize sewing-pair lengths (Check Sewing Length); raise Bending weft/warp; lower Buckling Ratio; keep PD ~7-10 for stiff stylized cloth; Steam brush (stretch) on local crumples |
| Holes at sleeve/body joins | Sleeve cap vs armhole length mismatch; coarse PD on tight curves; sleeve arranged wrong (twisted sewing); T-pose armpit squeeze; avatar armpit self-intersection | Make cap = armhole + small ease (0-3 cm, less for stylized); add points/split lines on curved edges; arrange with arm arrangement points; simulate in A-pose; check twisted sewing (Edit Sewing, red/blue cues); Strengthen sleeve while settling |
| Poor fit / floating | Skin Offset 3 mm default, collision thickness 2.5 mm, too much ease, low friction, no tacks | Skin Offset 0-1 + PD 5 at final; Tack on Avatar at waist/shoulders; raise static/kinetic friction; shrinkage weft/warp < 100% on knits; elastic segments |
| Shoes crumple like cloth | MD is a cloth solver; rigid shoes are not its domain | Model hard shoe parts (sole, toe box, heel, platform) in Blender; only use MD for soft uppers / slouchy boot shafts / fold-down cuffs, with stiff leather preset, Solidify, and the shoe base imported as avatar/collider |

---

## 1. Fitting workflow

### 1.1 Particle distance (PD) staging
- **[OFFICIAL]** Field Guide 2024: "Set the value at 20mm when making a garment and dressing it on an avatar for faster
  working process, and set it 5mm or under to enhance the garment quality once it is completed." Recommended working
  PD = 20; "for childrenswear or smaller garments, working in 10mm might also be a good option."
- **[OFFICIAL/SNIPPET]** MD support "Particle Distance Setting": for multi-layer garments, inner (less visible) layers can
  stay at 20 mm; parts that don't need much wrinkle expression at 10 mm.
- **[PRACTITIONER]** 3dgladiator: styling at 20-25 for all elements; detail parts down to 3 (slow).
- **[PRACTITIONER]** azadjannati: step down gradually 20 -> 15 -> 10 -> 7 -> 5 (not one jump), and let it settle each time.
- **[PRACTITIONER]** 80.lv animation-ready article: blocking at PD 12-15 on the whole outfit; final detail 3-5.
- **[PRACTITIONER]** Nina Chernyshenko (The Rookies): working 15, main parts 5, small details (buttonholes) 3.
- **[PRACTITIONER]** Fabien Glasse (production do's/don'ts): "We have mainly used a PD of 7 mm or 8 mm on most wrinkly
  clothes. The stiffer the fabric, the higher the PD." Keep PD consistent across patterns that will be merged.
- **[PRACTITIONER]** cgworld.jp (#09 tops): working 20, 5 as the practical minimum before output. Coarse mesh relative to
  curve complexity "creates gaps" -> add points / split lines on curved edges.
- **Agent takeaway [UNVERIFIED synthesis]:** For an anime look you do NOT want PD 3-5 everywhere with a soft preset; that
  produces realistic micro-wrinkles. Draft at 20-30, fit at 10-15, finish at ~7-10 for body panels with stiff fabric,
  and 5 only on small/tight-curvature parts (collar, cuffs, ribbing, bows). Always lower Skin Offset/collision together
  with PD (see 1.3).

### 1.2 Simulation modes
- **[OFFICIAL]** Normal (default, fastest, use while working). Fitting / "Accurate Fabric" (red icon): "Garment
  Simulation is more defined and fabric stretch is expressed more realistically" - slowest; enables nonlinear
  simulation; use for fit validation and fit maps. Animation (Stable): higher quality for motion.
- **[OFFICIAL]** GPU sim uses a different collision algorithm; CPU vs GPU results differ; GPU not for Animation mode.
- **[PRACTITIONER]** azadjannati: for animation, Number of Simulation 1 instead of 5 and Self Collision Iteration Count 1
  can be acceptable for speed (quality tradeoff).
- Agent takeaway: do the final settle pass in Fitting mode, then read the fit/strain map.

### 1.3 Skin Offset and Collision Thickness (the "floating" problem)
- **[OFFICIAL]** Avatar Skin Offset default **3 mm**; "can be REDUCED to 0 or 1 mm after the garment particle distance has
  been reduced." Lower skin offset = fabric sits closer. Skin offset is per-avatar (applies to the whole body).
- **[OFFICIAL]** Fabric Additional Thickness - Collision default **2.5 mm** on all pieces; "AFTER the garment is complete
  and particle distance is reduced ... the Collision Thickness can be reduced."
- **[OFFICIAL/SNIPPET]** If skin offset is lowered, PD must also be lowered or the avatar pokes through; keep defaults while
  drafting, lower both together at the end.
- **[PRACTITIONER]** Nina Chernyshenko: "If you want your clothes to fit more closely to the avatar, set Skin Offset 1 or 0."
- **[PRACTITIONER]** azadjannati: keep simulation thickness >= 3 mm; increase slightly above 3 mm where garments intersect.
- **[OFFICIAL]** Additional Thickness - Rendering: visual only, default 0, does not affect physics (seen in Thick
  Textured Surface view). Useful to give anime clothes a chunky edge without changing the sim.

### 1.4 Friction (anti-slip)
- **[OFFICIAL]** Static and Kinetic Friction Coefficient (avatar and fabric): higher = garment stays put / moves slower.
- **[PRACTITIONER]** cgworld.jp: Property Editor -> Physical Properties -> Detail -> Friction, range 0-100.
- **[SNIPPET]** pixelfondue / MD docs: raise static + kinetic friction to stop clothes sliding down.

### 1.5 Pins vs Tacks
- **[OFFICIAL]** Pin (W+click / Pin Box / Lasso): fixes fabric in space; pinned area ignores gravity. Only move pinned
  areas while simulation is on. Segment pinning in 2D: double-click a segment with the pin tool.
- **[OFFICIAL]** Tack: attach two points of pattern(s) together. Tack on Avatar: attach a pattern point to the avatar.
- **[PRACTITIONER]** Fabien Glasse: "Do. Not. Pin" on characters intended for movement - pins distort topology and
  complicate edits; prefer pinning lines (MD7+) or tacks.
- **[PRACTITIONER]** Nina Chernyshenko: tack on avatar at the center of a corset for fit.
- **[PRACTITIONER]** YOYOGI MORI (VR avatar costume designer): "apply tacks to prevent floating sections".
- **[SNIPPET]** Versluis: when garments fly off, Tack on Avatar around the hood and shoulders.
- **[SNIPPET]** pixelfondue: tacks do not create weird triangles/bumps the way pins can.
- **[SNIPPET]** Tack has a length; it can be used to control distance between fabric and body.

### 1.6 Shrinkage (Weft/Warp) and the Steam tool
- **[OFFICIAL/SNIPPET]** Shrinkage Weft/Warp default 100% = natural; <100% shrinks the 3D pattern without changing 2D.
  Also used "temporarily to draw inner layers against the avatar".
- **[PRACTITIONER]** Nina Chernyshenko + 80.lv SWAT article: raising shrinkage (>100%) adds more folds (realism) -
  i.e. do the opposite for anime: keep at 100% or slightly below on tight pieces.
- **[OFFICIAL]** Steam tool: brush in % - positive (orange) stretches, negative (blue) shrinks; Size mm; Hardness.
  **[PRACTITIONER]** Rookies student breakdown: "use the steam brush to reduce unwanted folds in specific areas."
- **[SNIPPET]** Quick resize: select all patterns, scale to 95-98% for minor tightening.

### 1.7 Pressure
- **[OFFICIAL]** Pressure inflates patterns: positive pushes from the back face, negative from the front face. "Make sure
  the garment is sewn ... before applying Pressure, or the pattern pieces will float away. Pressure should only be applied
  to pattern pieces that have a Layer Clone." Equal and opposite values on outer/inner layers or "patterns will fly away".
- **[PRACTITIONER]** SIGGRAPH Pixel article: Layer Clone (Over), then -30 on lower layer and +30 on upper -> puffy.
- **[PRACTITIONER]** Rookies stylised puffer: light pressure 1-5 for puffed segments; elastic strength 10 / ratio 86.
- **[SNIPPET]** Pressure on a single-layer garment makes it tighten to or float off the avatar - avoid as a fit hack.

### 1.8 Ease (how pros make garments hug the body)
- **[SEWING]** Typical wearing ease at bust/chest: fitted woven top ~5-8 cm; regular shirt ~10 cm; jacket over a top
  ~10-15 cm; coat 15-20 cm; oversized/drop-shoulder 20-40 cm. Knits (jersey tops, leggings, stockings) use zero or
  negative ease (commonly -5% to -20% of body circumference; very stretchy hosiery more). [UNVERIFIED in an MD source]
- **[PRACTITIONER]** cgworld.jp: measure the avatar bust, add a guideline at chest height, make the pattern width there
  slightly larger than the bust; extend front shoulder ~20 mm to compensate for chest pull; align front/back side seams
  so their angle totals ~180 degrees.
- **[PRACTITIONER]** cgworld.jp / YOYOGI MORI: use darts (bust darts, shoulder darts toward the scapula for broad
  shoulders) to follow body curves - this is the main antidote to the boxy look.
- **[PRACTITIONER]** Polycount "stiff fabric - not form fitting": #1 cause of stiff/boxy fabric is wrong avatar scale.
  Import avatar at real size (e.g., from Maya cm with 1000% scale). Stylized/VTuber avatars exported in meters at tiny
  scale behave like cardboard. **Check avatar height first.**
- **[PRACTITIONER]** YOYOGI MORI: for non-realistic avatar proportions, "take finer darts or use freezing and strengthening
  on specific parts only" rather than strictly realistic construction.
- **[SNIPPET]** Fabien Glasse: never import low-poly avatars ("mysterious mesh lines" from visible avatar edges).
- **[PRACTITIONER]** azadjannati: avoid avatar self-pinching (forearm/upper arm, thigh/shin, arm/chest) - garments get
  trapped and holes appear.

### 1.9 Diagnosis maps
- **[OFFICIAL/SNIPPET]** Garment Fit Maps (icon top-left of 3D window): Stress Map (red = 100 kPa, blue = 0), Strain Map
  (red = 120% stretch, blue = 100%), Fit Map ("Can't Wear" red, "Very Tight" orange, "Tight" yellow).
  Strain map shortcut cited as ALT+7 [SNIPPET]. Red strain alone isn't fatal; confirm with stress map.
- Agent use: red strain ring around the armhole = sleeve cap or armhole too short / sleeve twisted; red at bust = need
  more width or a dart; uniformly blue + floating = too much ease.

---

## 2. Jackets, coats, hoodies

### 2.1 Sleeve cap vs armhole
- **[SEWING]** Threads Magazine: set-in sleeve cap ease "at least 1 1/4 in (3 cm) but no more than 1 1/2 in (3.75 cm)"
  larger than the armhole; depends on style and fabric. Knit/drop-shoulder sleeves: ~0-1 cm ease.
- **[SEWING]** To add cap length without puffing: broaden the cap rather than raise it; or put small darts in the cap.
  Raising/lowering underarm on body and sleeve must change by the same amount.
- **[OFFICIAL]** "Check Sewing Length" tool flags seam pairs with noticeable length differences (threshold adjustable).
  While sewing, a blue dot shows the previous sewing length as a guide.
- **[PRACTITIONER]** Japanese VRChat creator notes (zenn/maru_vrc via snippet): to reduce wrinkles, make the two sewn
  lines the same length; otherwise the longer fabric is forced onto the shorter and gathers. [SNIPPET]
- **[PRACTITIONER]** Nina Chernyshenko: select the armhole sewing lines and set Elastic Ratio = 100 (non-stretching
  "mobilon tape" behavior per the Field Guide) to stabilize the seam.
- **[PRACTITIONER]** Gwyn Conaway tutorials: "reinforce arm scyes to deter puckering"; structured sleeves prevent broken
  geometry under the arm.
- **Agent rule [UNVERIFIED synthesis]:** For stylized anime jackets use cap ease 0-1.5 cm (not 3+ cm), equal-length
  underarm seams on sleeve and body, and Elastic Ratio 100 on the armhole if it gapes. Ease mismatch beyond ~5% of
  armhole length produces either gathers (cap longer) or a strained ring/hole (cap shorter).

### 2.2 Holes and pinching at the armhole
- Causes reported: twisted sewing (sew directions opposite), coarse PD on small-radius armhole curves (cgworld:
  "insufficient mesh density relative to curve complexity creates gaps"), sleeve arranged inside the body or crossing the
  arm, avatar armpit pinching, T-pose squeezing cap height.
- **[OFFICIAL]** Edit Sewing Tool: red/blue cues show crossed/reversed sewing; right-click -> Reverse / Ctrl+B.
- **[PRACTITIONER]** 3dgladiator: for strange results "stop simulation, check for twisted sewing lines, reverse problematic
  seams, reposition, then resume".
- **[PRACTITIONER]** MD hoodie tutorial (note.com/clo_md_japan): "Enable 'Strengthen' on sleeves if simulation fails" -
  strengthen while it settles, then unstrengthen.
- **[SNIPPET]** Gaps also appear after deleting Layer-Clone pieces (sewing lost) - restore sewing and simulate briefly.
- **[SNIPPET]** Exported gaps in other apps: welding/merging seams at export; Fabien Glasse warns not to auto-weld
  unless seams are final.

### 2.3 Pose: A-pose vs T-pose
- **[PRACTITIONER]** YOYOGI MORI (VR avatar costumes): T-pose "makes it difficult to secure the height of the sleeve cap";
  use A-pose as the standard.
- **[PRACTITIONER]** 80.lv animation-ready: simulate in A-pose; import T-pose as morph target to convert garment.
- **[PRACTITIONER]** Versluis: exported character in open A-pose and matched the garment; blend standing A-pose into
  animation before simulating.
- **[SNIPPET]** VRChat convention often T-pose; workflow = drape in A-pose, then morph to T-pose for export.

### 2.4 Sleeve arrangement
- **[OFFICIAL]** Arrangement Points (Shift+F): blue points; hover previews placement; click to wrap the pattern around
  the limb. Use the Gizmo when points aren't enough. Ctrl+F resets 2D/3D arrangement of selected.
- **[PRACTITIONER]** MD hoodie tutorial: "select blue point on arm for automatic wrapping", sew sleeve curve to armhole,
  then "Symmetric Pattern (with Sewing)".
- **[SNIPPET]** Versluis: place big patterns first and sew; attach smaller patterns (hood) in a second step.

### 2.5 Drop shoulder / oversized / cropped
- **[SEWING]** Drop-shoulder: shoulder seam extends past the shoulder point toward the upper arm; armhole becomes nearly
  vertical and shallower; sleeve cap becomes low and flat (often almost straight). Sleeve length shortened by the drop.
- **[PRACTITIONER]** idlepigeon blog: a cropped hoodie was made by simply shortening the official hoodie base pattern.
- **[PRACTITIONER]** Rookies stylised puffer: started from an oversized long-sleeve T-shirt template.
- **[UNVERIFIED]** For anime oversized jackets: use a stiffer fabric (denim/canvas/wool preset with raised bending) so the
  volume holds as a clean silhouette instead of collapsing into folds; tack the back hem or use elastic hem rib.

### 2.6 Hoods
- **[PRACTITIONER]** Official MD Japan hoodie tutorial (MD 2026.0): "keep the back neckline shallow"; sew hood bottom
  curve to torso neckline; "Symmetric Pattern (with Sewing)"; sew the crown/back-of-head seam "from bottom to top on both
  sides" (consistent direction prevents twisting); face edge = "Offset as Internal Line" 30 mm (facing/fold).
- **[SNIPPET]** Hood drafting trick: rectangle sized to the head, place via arrangement points, translucent view, trace the
  head shape and match the collar line, convert to internal shape, cut excess.
- **[PRACTITIONER]** SIGGRAPH Pixel: reduce excess hood wrinkles by offsetting the outline as an internal line ~100 mm,
  cutting it out, and sewing a center panel (rectangle the same length) - i.e., a 3-panel hood holds shape better.
- **[SNIPPET]** Tack on Avatar around hood/shoulders to stop it flying off.
- **[UNVERIFIED]** To keep a hood lying on the back: drape with the hood folded back via Fold Arrangement, tack hood's
  crown to the upper back, then remove tack after settle; slightly heavier/stiffer fabric helps.
- Backface/normals: MD garments are single-sided; inside can look black/transparent in other engines.
  **[SNIPPET]** Blender/SL users: recalc normals; Solidify modifier (thickness 0 or small, Fill Rim off) or duplicate +
  flip normals (rig first, then duplicate) for double-sided. For game/VRChat, add real thickness at export
  (MD "Thick" export) or Solidify in Blender.

### 2.7 Ribbing, cuffs, hems
- **[PRACTITIONER]** MD hoodie tutorial: cuffs = "Offset as Internal Line" 50 mm on sleeve hem -> "Cut and Sew"; hem band
  = "Extend External Line" 60 mm -> "Cut and Sew" -> reduce band width (shorter band than body = natural blousing);
  add +3 mm thickness to the hem; Particle Distance 10 then all patterns 5; "Interlining" if fabric too soft.
- **[OFFICIAL]** Elastic: on segments, default ratio 80% (1:0.8, 20% reduction); Strength scales effect; Ratio 100% =
  non-stretch tape. Elastic segments highlight green.
- **[PRACTITIONER]** 3dgladiator: hem pieces with Fold Strength 10 and Fold Angle 100 for thicker/inflated folded hems;
  if hems distort, right-click -> Superimpose (Under).
- **[SEWING]** Rib bands are typically cut ~70-85% of the opening they're sewn to. [UNVERIFIED in MD source]

### 2.8 Layering jacket over top
- **[OFFICIAL/SNIPPET]** Layer property (Simulation Properties): 0 = off; 1/2 keep pieces above layer 0. Set layer, simulate
  until ordered, then set back to 0 for more stable sim.
- **[PRACTITIONER]** Rookies student: simulate one layer at a time, Freeze completed layers (or Solidify/Strengthen to retain
  folds) while working on others.
- **[OFFICIAL]** Deactivate (Ctrl+J) pieces not being worked on; Freeze (Ctrl+K) holds in space.
- **[OFFICIAL/SNIPPET]** Inner layers can stay at PD 20; outer visible layers lower PD.
- **[SNIPPET]** "Superimpose (Over/Under)" on mis-ordered pockets/collars.

### 2.9 Collars
- **[OFFICIAL]** Fold Arrangement is "particularly useful for folding collars and cuffs" - simulation off, click line,
  rotate with gizmo arrows.
- **[PRACTITIONER]** inu-games: double collar meshes for thickness.
- **[PRACTITIONER]** 80.lv leather jacket: higher density at the collar break line.

### 2.10 Puff / balloon sleeves
- **[SEWING]** Puff = extra width at cap gathered into armhole; balloon = also gathered into a fitted cuff.
- In MD: make the sleeve cap much longer than the armhole and sew 1:N (free sewing) so the excess gathers; put elastic
  on the cuff segment; optionally Layer Clone + small pressure for fullness. **[UNVERIFIED synthesis]** of:
  **[SNIPPET]** Gwyn Conaway "Puff Sleeves" (reinforce armscye, use pressure without excess) and the MD elastic docs.
- **[PRACTITIONER]** Gwyn Conaway: slash-and-spread a fitted sleeve to get a fuller one; build sleeves wrist upward.

---

## 3. Skirts (pleats, waistbands, belts)

### 3.1 Pleat tools
- **[PRACTITIONER]** Versluis (pleats tool): two pieces - unfrozen waistband (e.g., 50x5 cm) and skirt panel (e.g.,
  150x50 cm). Internal line count "a number divisible by 3 with an added value of 2 works best" (e.g., 14 lines, 10 cm
  apart). Select lines -> Extend/Trim & Add Point - to Pattern Outline. Pleats Fold tool: knife = 2 folds of 180 deg
  in reverse; **box = each fold bent 90 deg in various directions, 3 lines per pleat**; accordion = 2x90 opposite.
  Pleats Sewing tool: click bottom of waistband left->right, then top of skirt left->right. Don't use it for accordion.
  *Note:* these are bend amounts ("folded 180 deg back"), not MD Fold Angle values. In MD's
  Fold Angle, 180° = flat; a full fold back is 0° (outside, yellow) or 360° (inside, light blue).
- **[PRACTITIONER]** soup-sammich (DeviantArt): manual method. Waist guide 220 mm in 10 segments of 22 mm; skirt top
  3x length = 660 mm in 30 segments; alternate fold angles 0 and 360 on adjacent internal lines; sew segment-by-segment.
  Fabric for a knife pleat needs 3x the finished width; box pleats also ~3x.
- **[OFFICIAL]** Fold Angle: 0 deg folds forward (away from viewer), 360 deg folds backward (toward viewer);
  **Fold Strength 0-20** (higher = closer to the angle, crisper); **Fold Rendering** = sharp edge display.
- **[OFFICIAL]** Strengthen is "especially useful for folding or pleating pattern pieces" (apply while settling).
- **[OFFICIAL]** Auto fold angle assignment exists; lines color-coded by fold angle; "Reverse fold angle".

### 3.2 Keeping pleats crisp (anime school skirt)
- Raise Fold Strength toward 15-20 on all pleat lines; use a stiffer woven preset (e.g., cotton twill/wool gabardine) with
  higher bending; PD ~5 near fold lines **[UNVERIFIED numbers]**.
- **[PRACTITIONER]** YOYOGI MORI: uses the Pleats function plus tacks to stop floating, partial freezing/pins to shape.
- **[UNVERIFIED]** Tack pleats closed for the first 5-10 cm under the waistband (as in real stitched-down pleats) so they
  don't splay open; Solidify the skirt once it looks right to lock it before refining other layers.
- **[SNIPPET]** Milad Kambari (ArtStation, 403) covers plaid pleated skirt: pleat geometry and plaid alignment.

### 3.3 Waistbands and belts
- **[PRACTITIONER]** Rookies stylised: tight base band with Bond + Solidify to keep wrinkle placement.
- **[SNIPPET]** Pixel/SIGGRAPH: duplicate band, scale width up a lot, sew to internal lines -> realistic gathered
  waistband (use only if you want gathers).
- **[OFFICIAL]** Buckles: load from Library > Hardware and Trims as **Avatar** (correct unit!), put avatar in final pose
  first; thread fabric with Select Mesh tool; **buckle Skin Offset 0.5-1 mm, fabric Collision Thickness 0.5-1 mm**.
- **[SNIPPET]** MD community: a buckle imported as **trim** moves with the fabric; alternatively import as garment and
  stiffen to max. "Tips and Tricks: Threading Fabric through OBJ Mesh" uses Freeze, shrinkage, Select Mesh brush, fold
  angles.
- **[PRACTITIONER]** idlepigeon: buckles and loops via dedicated tutorial; elastic cuffs on cargo pants.

---

## 4. Stockings, thigh-highs, tight garments

- **[SEWING/UNVERIFIED]** Draft at negative ease: hosiery leg circumference roughly 70-85% of body circumference for a
  woven-like MD fabric; or draft at 100% and set Shrinkage Weft ~85-95% on a knit preset. Avoid going very low at once -
  shrink in steps while simulating (the cloth solver can tunnel through the avatar otherwise).
- **[OFFICIAL]** Shrinkage can be used "temporarily to draw inner layers against the avatar".
- **[OFFICIAL]** Skin Offset to 0-1 mm and PD 5 at the end, otherwise the avatar mesh shows through or a gap remains.
- **[SNIPPET]** For "can't wear" tightness check the Fit Map; red = solver forced overlap.
- **Anti-slip [OFFICIAL/SNIPPET]:** elastic on the top band segment (ratio ~80%), raise static/kinetic friction, Tack on
  Avatar at a few points of the band. Daz forum: tacks were needed to keep a belt knot from slipping.
- **Garter straps [UNVERIFIED]:** narrow strip with Elastic Ratio 100 (non-stretch) tacked/sewn between belt and stocking
  band; metal clips as avatar-type trims or modeled externally.
- **[PRACTITIONER]** leggings tutorial (YouTube snippet): drawing patterns, adjusting fit, adding convincing thickness.
- Practical note **[UNVERIFIED]**: for game avatars, many creators skip MD for stockings and do them as a shrink-wrapped
  offset of the leg mesh in Blender (texture-based), because a skin-tight sim adds nothing visually.

---

## 5. Shoes and boots

- **[PRACTITIONER]** Daz3D forum MD thread: "MD is really designed around cloth simulation and therefore probably isn't
  the best tool for making most forms of shoes." Exceptions: soft ballet shoes, baggy/slouchy leather boots.
  For rigid shoes "it probably isn't a good idea to use MD." One user models shoes in ZBrush and clothing in MD.
- **[PRACTITIONER]** Rookies stylised project: boots modelled separately in Maya, imported into MD only for outfit assembly.
- **[SNIPPET]** "Leather boots ... half-hardsurface and half organic": MD for organic (soft upper), ZBrush for hardsurface.
- **[SNIPPET]** MD 2025 supports importing OBJ as accessories (shoes, hair, earrings); CLO/MD has outsole import tools and
  shoe tutorials (Converse-style) using a foot volume/last as the base and 2D upper patterns.
- **[SNIPPET]** For stiff boot parts: Hardware/metal presets or maxed Stiffness/Bending; stiffen only the cuff area.
- **Recommended approach for the agent (consensus):**
  1. Model sole, platform, heel, toe cap, and the overall shoe volume (a "last") in Blender as hard surface.
  2. If MD is used at all, import the last/shoe as **avatar or OBJ collider** and only simulate soft parts on it:
     slouchy shaft, fold-down cuff, tongue, ribbons/laces.
  3. Use a stiff leather preset (e.g., Trim_Full_Grain_Leather) with raised bending, PD ~10, and Solidify once shaped.
  4. Laces: do in Blender with curves; MD laces are fiddly (knots need tacks - Daz forum).
- Fold-down cuffs: Fold Arrangement on an internal line + fold angle ~360/0 and Fold Strength high; Daz forum: use
  thinner (silk-like) or lower collision thickness to avoid a ballooned "air cushion" fold; reduce Shrinkage Weft and use
  pins wisely for folds without internal lines.

---

## 6. Hardware and details

- **Buttons [OFFICIAL]**: Materials > Button / Buttonhole; custom OBJ button: face toward +Y, contact point at 0,0,0, units
  mm, < 1000 vertices. Field Guide: sew/fasten buttons while simulating, "Remove the sewing once the buttons are in place".
- **[PRACTITIONER]** Fabien Glasse: MD built-in buttons have poor backside topology - make custom UV-mapped buttons; use
  internal ellipses for button positions and weld during pre-simulation; avoid rhombus/I-shaped holes.
- **Zippers [OFFICIAL/SNIPPET]**: Zipper tool direction = zip direction; tapes/sliders/pullers in Library > Hardware and
  Trims > Zippers. Rookies: place the zipper early to avoid complications. 80.lv: zippers that won't bake -> alpha cards.
- **Piping / Binding [OFFICIAL]**: work like the zipper tool along seams; edit via Edit Piping.
- **Topstitch [PRACTITIONER]**: Topstitch Tool at the end for authenticity (MD hoodie tutorial). For anime/toon look,
  topstitch is usually painted into the texture instead [UNVERIFIED].
- **Buckles/rings [OFFICIAL]**: see 3.3 (avatar-type trims don't move if the avatar pose changes).
- **Bows/ribbons [SNIPPET]**: long rectangle with pointed or rounded ends, internal line down the vertical center, sew it to
  a shorter span of the center (length difference gathers the knot); add a small wrapped rectangle as the knot.
  Several YouTube tutorials ("Tutorial for Marvelous Designer Bow making", "How to making BOW in CLO3D & MD").
  **[PRACTITIONER]** 80.lv kimono: final obi/bow centers adjusted by hand in ZBrush rather than trusting the sim.
  **[UNVERIFIED]** For anime bows, give the loops a stiff preset + Layer Clone with small pressure (+/-3 to 5) so loops
  stay round instead of collapsing.
- **Bells, chains, metal charms**: model externally (Blender) and parent/attach; MD is the wrong tool [consensus].
- **Graphics/prints [OFFICIAL]**: Graphic tool / fabric textures on patterns; UVs come from the 2D patterns
  (inu-games: keep pattern UVs so prints behave correctly on folds).

---

## 7. Fabric settings for an anime look

- **[OFFICIAL]** Bending weft/warp: higher = stiffer (denim, leather); lower = drapey (silk).
- **[OFFICIAL]** Buckling Ratio: closer to 100% = easily bendable (silk, jersey); closer to 0% = less bendable (denim, wool).
  **Lower buckling ratio = fewer sharp creases.**
- **[OFFICIAL]** Buckling Stiffness: % of bending used at the fold corners (e.g., 80 with bending 60 -> 48).
- **[PRACTITIONER]** SIGGRAPH Pixel: start from Nylon Featherweight and Denim Lightweight; "increase bend stiffness value"
  on weft and warp to stylize and reduce realism.
- **[PRACTITIONER]** 3dgladiator: Denim Raw for top layers; default for underlayers.
- **[PRACTITIONER]** Nina Chernyshenko: stiff Trim_Full_Grain_Leather as structural base + soft jersey Layer Clone (Over).
- **[PRACTITIONER]** Fabien Glasse: hidden areas -> flatter geometry with higher buckling ratios; stiffer fabric -> higher PD.
- **[PRACTITIONER]** MD hoodie tutorial: "Interlining" if fabric appears too soft (for collars, cuffs, waistbands, plackets).
- **[SNIPPET]** ArtStation "Marvelous Designer 2025 Fabric Preset Reference Chart" exists as a visual comparison.
- **Solidify / Strengthen / Freeze [OFFICIAL]**:
  - Strengthen (Ctrl+H): temporary starch; good for folding, pleating, untangling; orange.
  - Freeze (Ctrl+K): fixed in space; ice blue.
  - Solidify: pattern keeps its shape with simulation on ("especially useful for bags"); no color indicator.
  - **[PRACTITIONER]** YOYOGI MORI: partial solidification (except near seam allowance) to mirror one good side.
  - **[SNIPPET]** JP blog: "shape retention" ON then return to initial pose keeps nice joint wrinkles.
- **Recipe [UNVERIFIED synthesis] for low-wrinkle anime cloth:** start from a cotton/denim/twill preset; Bending weft/warp
  x2-x4 of preset; Buckling Ratio down (~10-30%); Shrinkage 100%; PD 8-10 for body panels, 5 for trims; Collision
  thickness ~2 mm; Additional Rendering Thickness 2-4 mm for chunky edges; finally Solidify accepted panels.

---

## 8. Common mistakes and fixes

| Problem | Fix (source) |
|---|---|
| Garment "explodes" / flies away | Twisted or crossed sewing - Edit Sewing shows red/blue cues; reverse (Ctrl+B) or delete and re-sew [SNIPPET/PRACTITIONER 3dgladiator]. Pressure on un-sewn or unbalanced layers flies away [OFFICIAL]. Very low PD with high skin offset/collision mismatch [UNVERIFIED]. |
| Penetration through avatar | Lower PD whenever Skin Offset is lowered; keep collision >= 3 mm while drafting [OFFICIAL/PRACTITIONER]; enable Vertex-Triangle collision for fingers/small gaps [PRACTITIONER azadjannati]; avoid avatar self-pinching. |
| Pieces on wrong side (pocket under body, collar inside) | Layer 1/2 then back to 0; Superimpose Over/Under [OFFICIAL]. |
| Crumpling at seams | Sewing pair length mismatch -> Check Sewing Length [OFFICIAL]; equalize lengths [SNIPPET JP]; Elastic Ratio 100 on armhole [PRACTITIONER]. |
| Gaps / holes at seams | Coarse PD on tight curves -> add points / split lines [PRACTITIONER cgworld]; strain from too-short partner; restore lost sewing after Layer Clone deletion [SNIPPET]. |
| Boxy / stiff / doesn't fit | Avatar scale wrong [PRACTITIONER Polycount]; too much ease; no darts; skin offset still 3 mm. |
| Garment slips down | Friction up, tacks, elastic bands [OFFICIAL/SNIPPET]. |
| Mysterious lines on fabric | Low-poly avatar - use higher-res avatar [PRACTITIONER Fabien Glasse]. |
| Black / see-through insides after export | Single-sided mesh; recalc normals, Solidify, or export with thickness [SNIPPET Blender Artists / SL forums]. |
| Pins distort topology | Use tacks or pinning lines instead [PRACTITIONER Fabien Glasse]. |
| Diagnosing | Fit maps: Strain (red 120%), Stress (red 100 kPa), Fit map (Can't wear / Very tight / Tight) [OFFICIAL]. |

---

## 9. Stylized / anime-specific advice

- **[PRACTITIONER]** 80.lv kimono breakdown: in MD aim for "the main wrinkle structure" only; in ZBrush ZRemesh and
  "strip away fine tertiary wrinkles"; Smooth Peaks/Valleys; DamStandard (LazyMouse 20-30) to reinforce primary folds;
  inflate/polish borders after adding thickness for soft rounded edges. (A "30-40% reduction" figure appeared in the
  fetch summary but I could not confirm it in the article - **[UNVERIFIED]**.)
- **[PRACTITIONER]** 80.lv leather jacket: no need to export at low PD if you will sculpt; only "general feel and folds".
- **[PRACTITIONER]** SIGGRAPH Pixel (Google stylized characters): raise bend stiffness on library presets; auto-fitting to
  stylized proportions; build a fit suit first; retopo via MD topology tools.
- **[PRACTITIONER]** YOYOGI MORI: target "cool wrinkles" as finished form rather than fighting all folds; one detailed side
  + mirrored solidified copy.
- **[PRACTITIONER]** JP VRChat creators (note/zenn): MD for silhouette + main folds, then polygon reduction, shape keys
  for fit/penetration, Blender cleanup; MD quad remesh/retopo before export.
- **[PRACTITIONER]** cgworld 2019: convert to quads before animation/recording (doing it after clears the sim).
- Synthesis for the agent **[UNVERIFIED but consistent across sources]**:
  1. Silhouette first: correct ease + darts + stiff fabric at PD 15-20.
  2. Fewer, larger folds: higher bending, lower buckling ratio, PD ~8-10 for final body panels.
  3. Lock good regions with Solidify; only drop to PD 5 on small trims.
  4. Add visual thickness (rendering thickness or Solidify modifier) and round the edges.
  5. Hard items (shoes, buckles, bells, chains, platform soles) are modeled, not simulated.
  6. Post-process in Blender: remesh/retopo, smooth tertiary wrinkles, shape keys for avatar penetration.

---

## 10. Concrete numbers cheat-sheet

| Setting | Value | Source |
|---|---|---|
| Working PD | 20 mm (10 for small garments) | OFFICIAL |
| Styling PD | 20-25 | PRACTITIONER |
| Final PD | <= 5 mm (realistic); 7-8 production wrinkly; stiffer -> higher | OFFICIAL / Fabien Glasse |
| Blocking PD | 12-15 | 80.lv |
| Small details PD | 3 | Rookies / 3dgladiator |
| Reference-image plane PD | 100-400 + pins | cgworld |
| Skin Offset | default 3 mm -> 0-1 mm at end | OFFICIAL |
| Collision Thickness | default 2.5 mm; keep >= 3 mm if intersecting | OFFICIAL / azadjannati |
| Buckle threading | buckle skin offset 0.5-1 mm, fabric collision 0.5-1 mm | OFFICIAL |
| Elastic | default ratio 80%; 100% = non-stretch tape | OFFICIAL |
| Puffer elastic | strength 10 / ratio 86, pressure 1-5 | Rookies |
| Puffy layers | Layer Clone, pressure -30 / +30 | SIGGRAPH Pixel |
| Fold Strength | range 0-20; hems 10 with Fold Angle 100 | OFFICIAL / 3dgladiator |
| Fold Angle | 0 = forward, 360 = backward; box pleat 90-deg folds, knife 180 | OFFICIAL / Versluis |
| Pleat internal lines | count = 3n + 2 | Versluis |
| Pleat fabric | 3x finished width | soup-sammich / Versluis |
| Hoodie cuff | offset 50 mm; hem band 60 mm; face edge 30 mm; hem +3 mm thickness | MD Japan hoodie |
| Front shoulder | +20 mm for chest pull | cgworld |
| Sleeve cap ease (real) | 3-3.75 cm over armhole | Threads (SEWING) |
| Custom button | < 1000 verts, mm, faces +Y | OFFICIAL |
| Friction | 0-100 | cgworld |
| Sim speed (anim) | Number of Simulation 1, Self Collision Iteration 1 | azadjannati |
| Hood wrinkle trick | offset outline 100 mm, cut, sew center panel | SIGGRAPH Pixel |

---

## Sources

Official / vendor
- MD Creator's Field Guide 2024 (PDF): https://s3.marvelousdesigner.com/newmdweb/case/20240626/MD+User+Guide+2024.pdf
- MD support - Particle Distance Setting (403; snippet): https://support.marvelousdesigner.com/hc/en-us/articles/47358268602777-Particle-Distance-Setting
- MD support - Avatar Skin Offset (snippet): https://support.marvelousdesigner.com/hc/en-us/articles/47358339835929-Avatar-Skin-Offset-Setting
- MD support - Fold Pattern / Fold-Sew Pleats (snippet): https://support.marvelousdesigner.com/hc/en-us/articles/47358354961049-Fold-Pattern , https://support.marvelousdesigner.com/hc/en-us/articles/47358364299033-Fold-Sew-Pleats
- MD support - Bending / Buckling Ratio / Buckling Stiffness (snippet): https://support.marvelousdesigner.com/hc/en-us/articles/47358432358809-FABRIC-PHYSICAL-PROPERTIES-Adjust-Bending-Weft-Warp , https://support.marvelousdesigner.com/hc/en-us/articles/47358420908313-FABRIC-PHYSICAL-PROPERTIES-Adjust-Buckling-Ratio , https://support.marvelousdesigner.com/hc/en-us/articles/47358443144985-FABRIC-PHYSICAL-PROPERTIES-Adjust-Buckling-Stiffness
- MD support - Garment Fit Maps / Strain Map (snippet): https://support.marvelousdesigner.com/hc/en-us/articles/47358286228505-Garment-Fit-Maps
- MD support - Use Layer (snippet): https://support.marvelousdesigner.com/hc/en-us/articles/47358288780441-Use-Layer-Drape-Additional-Garment
- MD support - Shrink Pattern (snippet): https://support.marvelousdesigner.com/hc/en-us/articles/47358324821785-Shrink-Pattern
- MD support - Simulation Properties / modes (snippet): https://support.marvelousdesigner.com/hc/en-us/articles/47358125463321-Simulation-Properties
- MD support - Custom OBJ button (snippet): https://support.marvelousdesigner.com/hc/en-us/articles/47358452715161-ADD-CUSTOM-BUTTON-AND-BUTTONHOLE-Register-Custom-OBJ-as-Button
- MD Japan official hoodie tutorial: https://note.com/clo_md_japan/n/n6079028a382b?hl=en
- YOYOGI MORI user spotlight (VR avatar costumes): https://www.marvelousdesigner.com/learn/userspotlight/post/b16c7780fc0f416caddd4a95f5df96f9

Practitioner articles
- SIGGRAPH blog - Stylized garments for Pixel: https://blog.siggraph.org/2022/07/creating-stylized-garments-for-pixel-with-marvelous-designer.html/
- The Rookies - stylised clothing guide: https://www.therookies.co/blog/guide-to-creating-stylised-3d-clothing-for-a-personal-project/
- The Rookies - Nina Chernyshenko custom clothing: https://www.therookies.co/blog/design-detail-and-animation-creating-custom-clothing-with-marvelous-designer/
- The Rookies - clothes for games student project: https://www.therookies.co/blog/breakdowns/designing-clothes-for-a-3d-character-in-marvelous-designer-for-games
- 80.lv - animation-ready clothes: https://80.lv/articles/creating-animation-ready-clothes-simulation-in-marvelous-designer
- 80.lv - stylized kimono: https://80.lv/articles/creating-a-stylized-character-in-kimono-with-zbrush-marvelous-designer
- 80.lv - dress and leather jacket: https://80.lv/articles/making-a-dress-and-a-leather-jacket-in-marvelous-designer
- Fabien Glasse - Do's and Don'ts in production: https://www.fabienglasse.com/blog/marveloustips.html
- 3dgladiator tutorial: https://3dgladiator.com/tutorials/marvelousdesigner/
- azadjannati tips: https://azadjannati.wordpress.com/2014/11/28/marvelous-designer-tips-and-tricks/
- inu-games MD to UE4 tips: https://inu-games.com/2018/01/15/marvelous-designer-to-unreal-4-tips/
- Versluis - pleats tools: https://www.versluis.com/2020/12/md-pleats/
- soup-sammich pleated skirt: https://www.deviantart.com/soup-sammich/art/Pleated-Skirt-Tutorial-Marvelous-Designer-751394608
- cgworld.jp #09 tops: https://cgworld.jp/regular/202605-cgw330-tr09.html
- cgworld.jp MD basics: https://cgworld.jp/feature/201903-cgw248-marvelous.html
- Gwyn Conaway tutorials: http://gwynconawayart.com/the-talking-threads
- idlepigeon blog: https://blog.idlepigeon.net/making-clothes-with-marvelous-designer/
- jonipon VRChat note: https://note.com/jonipon/n/ne6d68a34d4f7
- zenn maru_vrc (snippet): https://zenn.dev/maru_vrc/scraps/344a7724db85c6

Forums (some 403 - snippet only)
- Daz3D MD thread p5 (shoes): https://www.daz3d.com/forums/discussion/364011/the-marvelous-designer-thread/p5
- Daz3D folding without ballooning: https://www.daz3d.com/forums/discussion/714481/in-marvelous-designer-how-can-you-fold-fabric-without-turning-it-like-a-baloon
- Polycount stiff fabric not form fitting (snippet): https://polycount.com/discussion/220753/marvelous-designer-stiff-fabric-not-form-fitting
- Polycount wrinkles (snippet): https://polycount.com/discussion/194978/wrinkles-in-marvelous-designer
- MD community leather boots (snippet): https://marvelousdesigner.zendesk.com/hc/en-us/community/posts/900002781463-Making-leather-boots
- MD community belt with buckle (snippet): https://marvelousdesigner.zendesk.com/hc/en-us/community/posts/900001548826-Belt-with-buckle
- Blender Artists normals (snippet): https://blenderartists.org/t/blender-to-marvelous-designer-normals-issue/1240120

Sewing references
- Threads - sleeve fitting: https://www.threadsmagazine.com/project-guides/fit-and-sew-tops/on-fitting-sleeves
- The Cutting Class - dropped shoulder: https://www.thecuttingclass.com/shaping-the-shoulder-curve-the-dropped-shoulder/
