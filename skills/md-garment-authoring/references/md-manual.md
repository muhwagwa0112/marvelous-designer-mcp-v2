# Marvelous Designer (MD 2024-2026) — Official-Manual Reference for Programmatic Garment Drafting

Research date: 2026-10-06. Primary sources:
- MD Help Center (support.marvelousdesigner.com, all 719 articles pulled via the public Zendesk API `/api/v2/help_center/en-us/articles.json`, since the HTML pages return 403 to bots).
- "Creator's Field Guide / MD User Guide 2024" PDF (official, CLO Virtual Fashion): https://s3.marvelousdesigner.com/newmdweb/case/20240626/MD+User+Guide+2024.pdf
- MD Python API docs: https://developer.marvelousdesigner.com/list.html (contain hard defaults/ranges).
- CLO3D Help Center (support.clo3d.com), where MD shares the engine and the manual text is often identical.
- Local MD install preset files (`C:\Program Files\Marvelous Designer Personal\Preset\Simulation_Property\*.smp`), decoded. Marked "(install file)".

Conventions: "(unverified)" = not found in an official source; my own/industry knowledge. Units in MD are mm unless stated; gravity is in mm/s^2.

---

## 0. TL;DR — professional workflow rules the docs actually state

1. **Draft at Particle Distance (PD) 20 mm**, finish at **5 mm or below** ("set it under 5mm to enhance the Garment quality once it is completed"). For kidswear/small garments working at 10 mm is OK. After lowering PD, "simulate for about 1~2 minutes" (CLO FAQ).
2. Keep **Avatar Skin Offset = 3 mm** and **collision thickness at default** while drafting; only after PD is lowered, reduce Skin Offset to **0–1 mm** and collision thickness (Hi-Res preset: PD 5, Add'l Collision 1 mm, Skin Offset 0, Simulation = Complete/Nonlinear).
3. Use **Triangle mesh for everything**; switch only collars/piping (things that must round smoothly) to Quad. Quad slows simulation.
4. Use **Normal** simulation for editing; **Fitting (Accurate Fabric / Nonlinear)** for final drape/fit; **Animation (Stable)** for recording caches.
5. **Layer** property (>0 = outer) to resolve layering, then **reset Layer to 0** after it drapes correctly ("for more stable simulation").
6. Multi-layer outfits: drape inner garment → **Freeze** it → drape outerwear.
7. Use **Fold Arrangement** to pre-fold collars, cuffs, seam allowances before first simulation; **Strengthen** temporarily to make folds hold; **Set Sublayer** on sewing lines of self-folding parts (seam allowances, pleats).
8. **Check Sewing Length** flags seams whose two sides differ by > 5 mm; the sewing tools turn the length readout red at > 1 inch difference.
9. Sew garments closed before adding buttons; fasten buttons; then remove the temporary sewing (User Guide).
Sources: Particle Distance Setting (47358268602777), Avatar Skin Offset (47358339835929), Quad/Tri Mesh (47358367597081), CLO Hi/Low-Res (115000430668), CLO FAQ 360001049328, Use Layer (47358288780441), Freeze (47358315135897), User Guide 2024.

---

## 1. Pattern drafting

### 1.1 2D space, points, curves
- 2D pattern window is in mm by default; API creates patterns from `(x, y, vertexType)` tuples: **0 = straight (segment) point, 2 = spline curve point, 3 = Bezier curve point** (`CreatePatternWithPoints`, `CreateInternalShapeWithPoints(_isClosed)`).
- **Segment points** (black) = anchors/corners; they split segments and therefore sewing/topstitch/pleat ranges. **Curve points** (red) exist only on curves. Convert with "Convert to Curve Point / Segment Point". Segment points with green outline have grading.
- Pleats tool is "dependent on segment point locations": a pleat started between two segment points will not pass the next segment point (error/red) → add segment points where pleats/seams must start/stop.
- Internal lines = red; baselines = dotted purple (reference only, not simulated; Trace converts to internal line). "Convert to Baseline" on internal lines/shapes.
- Edit Curvature (C): drag a straight line to curve it; Bezier handles added at both ends. Smooth Curve: right-click for exact curvature % and curve length. Optimize Curve Points / Create AI Bezier Curve exist.
- Precision input: right-click while moving/creating almost anything opens a numeric "Moving Distance"/precision dialog.
- Notches (CLO manual, shared): properties Type, Angle (Perpendicular / Custom), Direction at corners (Point center / Segment 1 / Segment 2), Flip, Length. Notches divide sewing lines ("Divide Sewing Lines Based on Notches").
Sources: User Guide 2024 pp.30–41; API list; CLO Edit Notch Properties https://support.clo3d.com/hc/en-us/articles/115015735687 ; CLO Convert to Baseline 115004423028; MD Pleats 51752931944857.

### 1.2 Grain line
- Grain controls warp/weft orientation of the physical property **and** the texture. Per-pattern: Edit Texture tool → drag the grainline arrow, or Property Editor ▶ Fabric ▶ **Grain Direction** (degrees); "Align Grain Parallel to Selected" snaps to a segment. Simulate after change — drape changes with grain.
- API: `SetPatternPieceGrainDirection(patternIndex, degree)`.
- Bias-cut effect = rotate grain 45° (unverified as an explicit doc statement; follows from Stretch-Weft/Warp vs Shear definition).
- Binding has its own Grain Direction: Bias / Warp / Custom + Angle.
Sources: MD "Edit Texture" article (47358423478169); User Guide p.86-87; API list; Binding (47358290200217).

### 1.3 Seam allowance
- MD itself simulates the **net** pattern (sew on the stitch line). Seam allowance (SA) is a CLO feature (Create/Edit Seam Allowance: width per line, Smooth Intersection, Seam/Corner types: 3 start/end options, 6 intersection options, 8 corner types in 2026.1). In MD, physical SA is modelled with real pattern flaps + **Fold Arrangement** + **Set Sublayer** ("Assign orders to the Sewing Lines on a Pattern that folds on itself such as seam allowances and pleats, to increase simulation stability").
- "Seamline Puckering" has a "Seam_Allowance_Puckering" preset folder (install).
- Recommendation for an agent: draft net patterns, no SA geometry unless SA bulk is visually needed (unverified, practical).
Sources: CLO Edit Seam Allowance Properties https://support.clo3d.com/hc/en-us/articles/115013370408 ; MD Seamline Property (47358171818521); CLO Set Sublayer 115000496367.

### 1.4 Internal lines / internal shapes
- Internal Polygon/Line (G), Internal Rectangle, Internal Ellipse (R), Dart tool. Uses: cut (Cut / Cut & Sew), fold (Fold Angle), sew (to outlines or other internal lines), quilting lines, pleat fold lines, buttonhole/pocket placement.
- Offset as Internal Line: Number of offsets, Distance (All / Individual), Reverse, Both Sides, Extend to outline/internal line. API: `OffsetAsInternalLine(pattern, line, number, distance, bReverse)`, `DistribueInternalLinesbetweenSegments(...)` (sic) to make evenly spaced pleat/quilt lines.
- Clone as Pattern (with Sewing) / Clone as Internal Shape / Clone as Reference Line; Trace as / Convert to Internal Shape; Convert to Hole.
Sources: Internal Polygon/Line (47358276422297), Offset as Internal Line (47358442871705), Clone as Pattern (47358332785689), User Guide pp.34–39.

### 1.5 Fold angle and fold strength (internal lines AND seams)
- **Fold Angle 0–360°, 180° = flat.** Toward 0° folds toward the pattern FRONT ("forward, away from viewer"); toward 360° folds to the BACK ("backward, towards viewer"). Direction depends on fabric face.
- **Fold Strength 0–20** (docs: "generally between 0 and 20"); higher → closer to target angle.
- **Fold Rendering**: soft vs sharp crease display (when Fold Arrangement used on the line).
- 2026.1: **Variable fold angle** (Uniform default / Variable: angle at one end tapering to 180° at the other; ⇄ reverses). Symmetric lines mirror automatically.
- Pleats Fold color code: yellow = outside fold (0°), light blue = inside fold (360°), none = 180°.
- On seams: lining/facing sewn to shell inflates ("puffs") with default seam fold → **set seam Fold Strength = 0** to flatten, or use Turned seam / Press tool.
- Pressed trouser crease = internal line with fold angle (e.g. ~0° or ~360°, strength high) (exact value unverified).
Sources: Fold Pattern (47358354961049), Fold Seam Line (47358411649305), Internal Line Variable Fold Angle (59783425428121), Fold/Sew Pleats (47358364299033), User Guide p.49.

### 1.6 Symmetry, linked editing, unfold
- **Symmetric Pattern (with Sewing) Ctrl+D**: pattern edits, arrangement AND sewing are mirrored (thick blue halo). **Symmetric Pattern**: edits + arrangement mirrored, sewing not (light blue). **Instance**: only pattern edits mirrored (mint halo).
- Apply/Remove Linked Editing; patterns can only be linked if identical with no asymmetric points/lines.
- **Unfold** (on a segment): turns a half pattern into a full one with no center seam; errors if outlines would overlap. **Unfold Symmetric Editing (with Sewing)**: unfolds but keeps half-pattern linked editing about the center line (center line editable since MD10). **Merge** symmetric patterns: removes linking; fails if points exist on the merge segment.
- **Symmetrical 3D State** (2024.0): right-click → Symmetric Arrangement mirrors the simulated 3D shape onto the partner.
- API: `SymmetryPatternPiece(idx, bWithSewing)`, `UnfoldPatternPiece(idx, lineIdx, bHalfSymmetry)`.
- Pins, topstitch, puckering, buttons can be duplicated/mirrored to symmetric pattern.
Sources: User Guide pp.28–31, 38; Unfold (47358434063001); Unfold Symmetric Editing (47358430239513); Merge Symmetric (47358369267481); Symmetrical 3D State (47358392697369).

### 1.7 Layer Clone and the Layer number
- **Layer Clone (Over/Under)**: duplicates the pattern in its 3D state, auto-sews all outlines and internal lines to the copy (padded jackets, collars, cuffs, linings, quilting). API: `LayerClonePatternPiecePos/Move(..., bUnder)`.
- **Layer** (Property Editor ▶ Simulation Properties ▶ Layer): **0 = off** (arrangement order decides). Higher value = further outward. Highlighted blue (MD) / neon green (CLO). Use, simulate, then **reset all to 0** ("no change in draping even after modifying the value back to zero"). Mixed values show red. Negative layers allowed (reverse order). "Show Pattern Layer" colors layers 1–23 (repeat from 24). API: `SetPatternLayer(idx, layer)`.
- Scene-level **Layer Based Collision Detection** (simulation property) uses layers/sublayers so layer 1 sits on top of 0.
Sources: Layer Clone (47358338558745), Use Layer (47358288780441), CLO Layer 115012381588, Simulation Properties (47358125463321).

### 1.8 Particle distance and mesh
- Definition: average edge length of the triangle mesh; **default 20 mm; range 0.8–700**. Docs: 20 mm while making/dressing; **≤ 5 mm when complete**. "Do not set below 1 for a wide area" (memory). Large patterns (flared skirts) are heavy even at 20.
- CLO animation guide: inner (hidden) layers 20 mm; outer parts without fine wrinkles 10 mm; wrinkle areas 5 mm; if many parts are at 5 mm, use 7 mm.
- Hi-Res Garment preset: PD 5 mm, tolerance 5–20 mm (small patterns already < 5 mm untouched). Low-Res: 20 mm.
- Feature-specific PD: Binding 4–20 mm; Piping 1–5 mm; Roll Up forces PD ≤ 10 mm; zipper tape has its own PD.
- Mesh style: **Triangle** (default, best for natural folds; also recommended for Unreal Chaos Cloth), **Quad (Optimized)** (aligned auto-retopo), **Quad (Grid)** (uniform grid, = old "Remeshing"). Quad only for smooth rounded details (collar, piping); Thick export historically required quad mesh. Remeshing follows 2D window X/Y axes — undo and re-apply after rotating a pattern.
- API: `SetParticleDistanceOfPattern(idx, mm)`, `SetParticleDistanceOfPatterns(mm)`, `SetMeshType(idx, "Triangle"|"Quad")`, `GetMeshCountByType`.
Sources: Particle Distance Setting (47358268602777); CLO Particle Distance 115012227227; CLO Hi/Low-Res 115000430668; CLO Garment Animation Making 115000560428; Quad/Tri Mesh (47358367597081); Remeshing (47358347315481); User Guide p.20-21.

---

## 2. Sewing

### 2.1 Tools
- **Segment Sewing (N)**: whole segment ↔ whole segment (2 clicks). **Free Sewing (M)**: arbitrary start/end on outlines/internal lines (4 clicks); right-click to type exact length.
- **1:N**: hold Shift; the single segment is divided equally (segment sewing) by N. Start on the longer segment.
- **M:N**: click M segments, Enter, click N segments, Enter. "N segments are divided in proportion to M segments" when totals differ. Recommended for **two-piece sleeves to whole armhole**. Edit Sewing can unlink M:N.
- Live length difference shown in blue; turns **red if > 1 inch (25.4 mm)**. **Check Sewing Length** highlights seams with **> 5 mm** difference.
- Auto Sewing (2025.0): works only with default avatars' default bounding volumes; tops/pants/skirts; collars on neck points, bodies on body points, sleeves on arm points.
- API: `AddSeamlinePairGroup(patternA, lineA, patternB, lineB, directionA, directionB)` (overloads for internal shapes); `True = forward`.
Sources: Segment Sewing (47358199517209), M:N Segment (47358238742553), 1:N (47358225900825), Free Sewing (47358239854361), Check Sewing Length (47358338510873), Auto Sewing (47358149073305), User Guide pp.24–26.

### 2.2 Direction / twisted seams
- Directional notches must be **parallel**. "When Directional Notches are crossed, the Sewing Lines in the 3D window are crossed as well ... either one of the Patterns is reversed and then sewn" → twisted/inside-out piece. Fix with **Reverse Sewing (Ctrl+B)**. In the API keep both `direction` flags consistent with how the edges run (e.g. side seam front edge runs top→bottom, back edge also top→bottom).
Sources: Segment Sewing (47358199517209), Reverse Sewing (47358393261593).

### 2.3 Seamline (sewing line) properties (2025.0)
- **Sewing Line Type**: Turned OFF → Fold Strength + Fold Angle editable (180 flat). **Turned ON** → "Sew two layers of pattern flatly" (crisp two-ply edge, e.g. collar/facing edges); fold settings locked. 2026.0 allows welding Turned seams at export.
- **Tension**: Ease (adds slight allowance → soft) vs Stretch (no allowance → tight/precise) when lengths differ; **Strength** and **Ratio**.
- **Set Sublayer / Reverse Direction / Sublayer Front|Back**: stabilizes self-folding pieces.
- Topstitch (Seam A / Seam B / Both), Puckering, 3D seamline normal maps attach here. Presets saved as `.ssp`.
- **Press tool**: click layer 1 then layer 2 → all their sewing lines become Turned; bulging edges flatten.
- **Deactivate sewing** (selected) keeps a folded placement without deleting sewing.
Sources: Seamline Property (47358171818521), Sewing Line Type (47358411103001), User Guide pp.49, 65.

### 2.4 Tack, pins, avatar tape
- **Tack**: temporary point-to-point constraint garment↔garment (also length-adjustable; Line Tack). **Tack on Avatar**: garment point → avatar point. Copy/paste tacks; tacks on trims (2025.0).
- **Pins**: W+click (Select/Move) or Pin Box/Lasso; double-click an outline = pin the segment (2D: adjacent vertices pinned if angle difference < 20°); pins act like local Freeze; "only move areas with pins while Simulation is on".
- **Attach to Avatar Tape**: align shoulder seams/waistlines to tapes on the avatar; each segment of a multi-segment edge must be paired.
Sources: Tack (47358185301017), Tack on Avatar (47358249329305), Pins (47358146159769), User Guide p.73.

### 2.5 Holes/gaps at armholes, sleeve cap ease (weakly sourced)
- Official docs only give tools: Check Sewing Length (>5 mm flag), red length readout >1 inch, M:N proportional distribution, Tension Ease/Stretch, Edit Sewing Line Length (drag ends, or right-click for exact Distance/Total Length).
- Typical causes of gaps/holes (unverified, practical): (a) unsewn remainder because sewing line ends before the segment end (free sewing short), (b) sleeve cap and armhole lengths differ a lot so 1:1 sewing over-stretches, (c) seam notches crossed (twist), (d) PD too large relative to the curve so the seam can't follow, (e) collision thickness pushing layers apart near underarm, (f) armhole split into several segments but sleeve cap not, so distribution mismatches — use M:N.
- Sleeve cap ease: traditional patternmaking ~ 1–4 cm total for set-in woven sleeves (≈ 3–5% of armhole), near 0 for knits/drop shoulders (unverified, not in MD docs). In MD, sew cap to armhole with M:N or one seam per half and set seam Tension = Ease so the extra cap length is absorbed softly; very large ease will show as puckers/gathers.
Sources: as above; CLO community threads only (not official).

---

## 3. Arrangement

- **Arrangement Points** (Shift+F to show): blue points on **Bounding Volumes (BVs)** around the avatar; hover previews; click places pattern center there; symmetric arrangement if patterns and points are symmetric (points named `_L`/`_R`).
- Per-pattern Arrangement properties (only for patterns placed via points): **Shape Style Flat / Curved** (wrap along BV), **Position X / Y** along BV, **Offset** (distance/curvature from BV), **Orientation**. API: `SetArrangement(patternIdx, arrangementIdx)`, `GetArrangementList()`, `SetArrangementShapeStyle(idx, "Flat"|"Curved")`, `SetArrangementPosition(idx, x, y, offset)`, `SetArrangementOrientation(idx, o)`.
- Avatar Editor ▶ Arrangement: add points (Name, BV, X, Y, Offset, Wrap Direction). "Fit to Avatar (All)" rebuilds BVs after pose/avatar change. Long pieces (cuffs) wrap spirally → **Flip Wrap Direction**.
- Custom avatars: OBJ/FBX import option "Add Arrangement Points & BVs" works only in **T- or A-pose**.
- **Fold Arrangement**: before simulation, click an internal line/seam → gizmo → rotate to pre-fold collars, cuffs, seam allowances; symmetric folds since v11; simulation should be off. If gravity unfolds it, Strengthen first.
- **Smart Arrangement**: places a newly sewn pattern onto the already-draped one.
- **Superimpose Over/Under/Side** (Ctrl+[ / Ctrl+]): places pieces using sewing (sew first).
- Reset 2D/3D Arrangement (Ctrl+F for selected); Re-Target Draping / Re-drape 3D Arrangement require a Fitting Suit.
- Intersection-avoidance tips from docs: arrange each piece on its own point, keep inner/outer order with Layer, Freeze inner garments, deactivate pieces that keep collapsing (pleats/slits), raise collision thickness slightly when layers interpenetrate (community: keep ≥3 mm total) (last item unverified/community).
- Order: drape innermost garment first; freeze; then outer layers (Freeze article). Shrinkage can temporarily pull inner layer against the body when layering.
Sources: Arrange with Arrangement Points (47358262924185), Arrangement Property Setting (47358278939417), Add Arrangement Point (47358324263705), Fit to Avatar (47358360672025), Fold Arrangement (47358260153881), Smart Arrangement (47358423599257), OBJ import (47358223288601), User Guide pp.15–16, 37, 49; API list.

---

## 4. Simulation

### 4.1 Global simulation properties (Object Browser ▶ Scene ▶ Environment ▶ Simulation Properties; or right-click 3D background)
| Property | Default / range | Notes |
|---|---|---|
| Preset / Quality | 0 Normal (default), 1 Animation (Stable), 2 Fitting (Accurate Fabric), 3 FAST (GPU); processor CPU/GPU | API `SetSimulationQuality(quality, mode)` |
| Time Step | **0.03333 s**, min 0.001 | "default values are recommended" |
| Simulations per frame (Number of Simulation / substeps) | **1**, range 1–50; Fitting/Nonlinear preset = **5** (install file) | 0.03 s with 10 substeps = 0.003 s effective |
| CG Finish Condition | 0 Iteration (Normal), 1 Residual (Fitting) | |
| CG Iteration Count | **50**, range 1–1000 | |
| CG Residual | **1e-4 Normal; 1e-5 Animation & Fitting** | |
| Self-Collision Iteration Count | **1** | "use the default" |
| Self-Collision Avoidance Stiffness | **0.001** | |
| Air Damping | **1.0** | raise for floaty/underwater look |
| Gravity | **-9800 mm/s^2** (y) | 0 = weightless |
| CPU threads | logical threads − 1 (doc: up to 12 cores used) | |
| Nonlinear Simulation | off in Normal, on in Fitting | more accurate stretch, esp. long garments |
| Collision detection | Ground, Avatar-Cloth (tri-vertex, edge-edge), Self-collision, Proximity | leave default |
| Intersection Resolution / Layer Based Collision | toggles | layer-based uses Layer numbers |
- Decoded install presets: Normal.smp = substeps 1, CG iter 50, finish=iteration, residual 1e-4, layer=on, nonlinear=off. Nonlinear.smp (Fitting) = substeps 5, finish=residual 1e-5, nonlinear=on, SeamSpringK 500000 (install file).
- Pinching Simulation Override (2026.1): temporary global/fabric override while pinching; Update/Reset Rest Shape; apply Solidify to keep pinched shape in animation.
Sources: MD Simulation Properties (47358125463321); CLO Edit Simulation Properties 30201166554649; API list; Complete Nonlinear Simulation (47358403695129); Pinching Simulation Override (59782132043289).

### 4.2 Simulation modes (when to use)
- **Normal**: editing; fastest. **Fitting (Accurate Fabric)**: slowest, most accurate stretch; required for fit maps; use for final drape. **Animation (Stable)**: higher quality for recording caches. **GPU**: since 2024.2 collision handling matches CPU "with minimal differences"; GPU trim simulation limited (trim collision CPU only per Trims article; 2026.0 adds GPU trim simulation); macOS GPU since 2026.1. Older note: GPU required NVIDIA GTX 960+, Windows only (2024 guide).
- Hi-Res Garment preset (CLO, same in MD guide): PD 5, Add'l Collision 1 mm, Skin Offset 0, quality Complete. Low-Res: PD 20, 2.5 mm, 3 mm, Normal.
- Animation tips: Complete quality on first and final recording; transition at 5 FPS for heavy garments; tack/avatar-tape shoulders and sides; simulate-stabilize before recording.
Sources: Simulation (47358232630937), CLO Hi/Low-Res 115000430668, CLO Garment Animation Making 115000560428, MD Animation Mode article (47358255571609).

### 4.3 Per-pattern simulation states
- **Freeze** (Ctrl+K, ice blue): pattern fixed like a solid but **still collides**. Use: drape & freeze inner garments, then drape outerwear.
- **Deactivate (Pattern Only)** (Ctrl+J): pattern ignored in sim, sewing still active. **Deactivate (Pattern & Sewing)**: both ignored (transparent purple). Faster sim; protects pleats/slits from collapsing; patterns pass through deactivated ones.
- **Solidify** (Bond/Skive ▶ Solidify ▶ Strength; higher = holds shape better): keeps current draped shape (e.g. knee creases, bags). API `SetPatternPieceSolidifyStrengthen`.
- **Strengthen** (Ctrl+H Win, orange): temporary stiffening of all properties; gives clean folds where fold angles applied; un-strengthen afterwards. API `SetPatternStrengthen(idx, bool)`.
- **Hide 3D Pattern** (Shift+Q): hidden but still simulates.
- **Shrinkage Weft/Warp (%)**: default 100 (no shrink); 3D-only; post-wash shrinkage or temporarily pulling inner layers in. API `SetWidthShrinkagePercentage/SetHeightShrinkagePercentage`.
- **Pressure**: inflation for padding/pillows. Positive pushes into back face, negative into front face. For filled/quilted: apply on Layer-Cloned pairs with **equal and opposite** values, else pieces fly away; garment must be sewn first.
- **Elastic** (per line): Strength, Ratio (% of segment length, up to 200%), Length / Entire Length. **Default ratio 80% (20% reduction)**; 100% = non-stretch "mobilon tape". API `SetPatternPieceElastic*`.
- **Seam Taping**: reinforces edges against gravity (presets Fusible common/lapel/nonwoven/small parts, Reinforcement bone pocket/under collar, Custom). **Bond** (interfacing) presets (CLO): Fusible Common 47 gsm tricot; Lapel 30 gsm wefted; Nonwoven 40 gsm; Nonwoven small parts 32 gsm; Reinforcement Pocket Bone 38–42 gsm; Undercollar hair cloth 180 gsm. **Skive** softens (percent).
- **Steam tool**: brush shrink/stretch (%), size mm, hardness.
Sources: Freeze (47358315135897), Deactivate (47358273409945, 47358262829849), Solidify (47358310357529), Strengthen (47358253657497), Shrink Pattern (47358324821785), Express Air Pressure (47358312998809), Elastic (47358239485593), Seam Taping (47358218656921), CLO Bond 115000574207, User Guide pp.47–58, 63–66.

### 4.4 Thickness, collision, skin offset
- **Additional Thickness – Collision** (pattern): invisible collision shell. Manual text: "1.5 mm on each side, total 3 mm"; 2024 User Guide: "default of 2.5 mm on all pieces". Low-Res preset 2.5 mm, Hi-Res 1 mm. Lower for tight-fitting/final; raise for padding. 2026.1: collision thickness direction now matches render thickness. API `SetAddlThicknessCollision(idx, mm)`.
- **Rendering thickness**: fabric Thickness default **0.5 mm** (visual only, needs "Thick Textured Surface"); plus per-pattern **Add'l Thickness – Rendering** (default 0) with Extrusion Both/Forward/Backward, Front/Back/Seam faces, side Curvature % and Resolution.
- **Avatar Skin Offset**: default **3 mm**, range 0–100; reduce to 0–1 mm only after PD is lowered (else avatar pokes through). Buckles/rings loaded as avatar: skin offset 0.5–1 mm + fabric collision 0.5–1 mm.
- **Avatar friction**: Static and Kinetic coefficients (API example values: Static 0.8, Kinetic 0.05 — likely defaults); raise to stop garments sliding during draping/animation. Avatar **Divide Mesh** 1–3 for leggings-type tight fits. Soft Body Stiffness 5000–10000.
Sources: Adjust Collision Thickness (47358430412441), Adjust Rendering Thickness (47358450148761), Add Pattern Thickness (47358238232985), Avatar Skin Offset (47358339835929), Avatar Properties (47358263976729), User Guide pp.17, 21–22, 62; API GetAvatarProperties docstring.

---

## 5. Fabric physical properties

### 5.1 Parameters (Fabric Property Editor ▶ Physical Property ▶ Detail)
- Each slider is 0–99 (UI stage) mapped to a constant 0–1,000,000,000 (exact physics value). All parameters interact.
- **Stretch-Weft / Stretch-Warp / Shear**: resistance to horizontal / vertical / diagonal (per 2D window) stretching. Shear ≈ same ratio as weft/warp → crisp, crease-prone wovens (cotton, denim). Shear much lower than weft/warp → supple/elastic (silk, jersey).
- **Bending-Weft / Warp / Bias** (bias since CLO 5.1): stiffness against bending. High → denim, leather; low → drapey silk. Set weft and warp separately.
- **Buckling Ratio** (%): threshold behaviour — fabric resists until a force then folds suddenly. ~100% → easy bending (silk, jersey); ~0% → needs force (denim, wool).
- **Buckling Stiffness** (% of bending used once buckled): e.g. 80 with bending 60 → 48 effective. Higher → harder to fold corners.
- **Internal Damping**: resistance to bouncing speed; high = slow/"underwater", low = springy. Little effect on static draping; mainly animation.
- **Density / Weight (gsm)** (renamed "Weight" in 2024.1): heavier → more drag, longer drape.
- **Friction Coefficient**: garment-to-garment friction.
- **Thickness**: render thickness of the fabric (default 0.5 mm) — separate from collision.
- Library: MD ships **77 fabric presets** (2024 Tips article). Old manual taxonomy of presets: `0_user` (default quick fabric), `A_` animation (e.g. waistband with friction for pants/skirts that slide), `D_` draft (fast), `R_` reality (tested, "90%" match to real fabrics), `S_` subsidiary/hardware (Button_Zipper_Pad, Collar_with_Interlining, Leather_belt).
- Fabric files: `.zfab` (binary) or `.jfab` (JSON) — API `AddFabric(path)`, `ExportFabric(path, idx)`, `AssignFabricToPattern(fabIdx, patIdx, opt)`, `GetFabricInfo` (JSON).
Sources: Physical Property Detail Setting (47358427696025), Adjust Stretch (47358420149017), Bending (47358432358809), Buckling Ratio (47358420908313), Buckling Stiffness (47358443144985), Internal Damping (47358433418905), Density/Weight (47358460243737), Friction (47358444242457), CLO Bending 115000483187; old manual "Presets" (archive.org 2017); Tips&Tricks Unreal (47358145573401); API list.

### 5.2 Material recipes (directional; NUMBERS UNVERIFIED — no official numeric table found)
Use the closest library preset first, then adjust relative to it:
- **Leather**: very high bending weft/warp, buckling ratio low, high weight (~600–1200 gsm, unverified), stretch high, shear high; thickness 1–1.5 mm render; consider Quad mesh off, PD 5–8 final.
- **Denim (12–14 oz ≈ 400–475 gsm)**: shear ≈ weft/warp (crease-prone), high bending, buckling ratio low (0–30%), warp stiffer than weft (unverified numbers).
- **Jersey / single knit (150–200 gsm)**: low stretch weft (stretchy across), shear low, bending low, buckling ratio high (~70–100%).
- **Rib knit (cuffs/neckbands)**: very low weft stretch + Elastic on edge or shorter pattern sewn to longer opening; buckling high (unverified; MD has a Knitwear preset folder).
- **Chiffon / sheer (30–60 gsm)**: very low bending, low weight, buckling ratio high, low damping; opacity map for sheerness; PD ≤ 5 to show fine folds.
- **Wool coating (350–600 gsm)**: medium-high bending, buckling ratio low, moderate stretch, thickness 1.5–3 mm; bond/fusible on fronts, collar (hair cloth), seam taping on lapel/front edges.
- Validate with **Fit maps**: Strain map default red at 120% (raise scale for stretchy fabrics, lower for wovens); Stress map (kPa, gf/cm², mmHg); Pressure points. Requires Fitting/Animation mode.
Sources: Garment Fit Properties (47358145163033); User Guide p.70; numeric ranges = unverified.

### 5.3 Measuring real fabric (CLO Fabric Kit / Emulator — shared engine)
- Three swatches 220 × 30 mm: weft, warp, bias (ironed, grain confirmed). Measure total weight and thickness.
- Bending test (cantilever): contact distance A and length B for each of weft, warp, bias.
- Stretch test: 3–5 (length, force) sets per swatch; if 1 mm pull < 0.01 kgf, start at 0.01 kgf and record each 10 mm; if > 0.01 kgf at 1 mm, record every 1 mm; use sections only if force differs by ≥ 0.02 kgf.
- Emulator-made fabrics should be simulated with Complete (Nonlinear) quality.
- Non-testable: long fur, feather yarn, sequins, pleated fabric, elastic band, multi-layer, crinkle, openwork lace.
Sources: CLO Fabric Kit Manual https://support.clo3d.com/hc/en-us/articles/360041074334 ; CLO Hi/Low-Res; CLO Non-testable Fabrics 40040576374425. (KES-specific mapping not found in official docs — unverified.)

---

## 6. Avatar

- Avatar Editor tabs: Avatar Size, Measure, Arrangement, Fitting Suit, IK Joint. Size presets: women Curvy/Straight/Petite/Plus variants; men 34–52 Standard; Female/Male/Kid/Baby shapes; units mm/cm/inch/ft-in. Linked (proportional, body-scan-driven) or unlinked editing. Height accuracy: **HPS Height > Inseam > Total Height** (Total Height least accurate). Basic vs Advanced detail sets. Only V2 avatars (MD10+) are size-editable. ASTM size library under the avatar's Size folder.
- Avatar properties: Skin Offset (3 mm default), Static/Kinetic friction, Soft Body (stiffness 5000–10000; smaller = smoother), Divide Mesh 1–3, Skin Style, Eye control.
- Right-click avatar: Change Heels Up/Down, Flip Pose, Reset Joints, Deactivate (garments ignore it), Deactivate/Hide selected part, Show/Hide. Accessories (hair/shoes/glasses/hat) registered as `.zacs` (2025.0).
- Import custom avatar: OBJ, FBX (joints/animation), Alembic, Collada. OBJ/FBX import dialog: Load as Avatar / Trim / Garment (Trace 2D patterns from UV) / Morph Target; **Scale (value or unit — wrong unit = wrong size)**; Axis Conversion; Align Bottom to Ground; Add Arrangement Points & BVs (T/A pose only); **Auto Create Fitting Suit** (biped, two arms, two legs, no tail, A/T pose, Load Type Open, Object Type Avatar). Scale avatar afterwards with gizmo or Property Editor values.
- Fitting Suit enables Auto Fitting / Re-drape / Re-target draping. Auto Fitting: set **PD 20 mm** for best result; "Maintain Pattern Curvature (%)".
- Measurement tools: basic/surface circumference, basic/surface tape, linear, height; garment linear/circumference measures; Attach to Avatar Tape.
Sources: Avatar Editor (47358128221337), Size Editor (47358221206297), Avatar Properties (47358263976729), Avatar/Joints Right-Click (47358347146649), OBJ Import/Export (47358223288601), FBX Import/Export (47358232885017), Auto Create Fitting Suit (47358401201433), Scale Avatars (47358293035289), CLO Auto Fitting 360034333053, User Guide pp.15, 72–73.

---

## 7. Trims & details

- **Buttons**: Button tool (2D/3D; right-click for exact placement). Properties: Angle, Thread Length 0.00–1.00 cm, Style, **Collision on/off** (off = fixed, no collision), 2D measurements, polygon count/Plane. Button style: shape, thread type Cross/Parallel/Square, Width mm, Thickness mm, Weight g, Link to Fastened Buttonhole. **Buttonhole**: asks number of garment layers. Fasten Button → purple dotted link. Tip: sew garment closed, fasten, then remove temp sewing. Create along pattern outline, mirror paste, duplicate to symmetric.
- **Zipper**: click/double-click along both sides (second side snaps to equal length); simulates closed; drag slider to unzip (sim off). Tape: Preset (Plastic_01/02, Metal, Nylon, Reverse_Nylon, Invisible), Teeth/Total width, Thickness, PD, Fold strength, physical property.
- **Topstitch**: Segment (K), Free (L), Seamline (;) topstitch; Type OBJ (3D mesh, heavy) or Texture (prefer for performance); Offset; Stitch Count 1–5; Length in **SPI (standard garments often SPI-11)**, Space, Thread Thickness (mm since 2025); presets Bartack, Buttonhole, Single, Overlock, Pickstitch, Zigzag; Corner Curved/Right Angled/Smooth; Placement Seam A/B/Both. API `AddSeamlineTopstitch(group, startRatio, endRatio, styleIdx)`.
- **Puckering** (2024.0): Segment / Free / Seamline puckering; style Material, Density %, Width, normal maps; Render "Seam Puckering Intensity".
- **Trims**: OBJ/FBX "Load as Trim" (no collision by default; toggle Collision; Glue icon attaches to garment; Tack on Trim 2025.0); OBJ trim Weight, Collision Thickness, Scale; Convert Pattern to Trim / Avatar Accessory. Trim collision historically CPU-only. Buckles/rings: load as **Avatar**, skin offset 0.5–1 mm, fabric collision 0.5–1 mm; final pose first.
- **Graphics/Logos**: PNG/JPEG/PDF/AI/PS; Transform Graphic tool; RGB color; maintain/scale with Auto Fitting option.
- **Elastic / shirring**: Elastic on line (default ratio 80%); or sew a longer edge to a shorter one (ruffles/gathers: "sewing longer pattern edges onto shorter ones"). Shirring dress tutorial uses elastic lines.
- **Piping**: along seams/edges (2D/3D); Width 1–15 mm; PD 1–5 mm; close start/end; quad mesh recommended for round look.
- **Binding** (v11): Type Under/Over/Both; Width 1–50 mm; Length 50–200% or value; PD 4–20 mm; Add'l collision thickness; Fabric; Grain Bias/Warp/Custom.
- **Quilting / puffer**: Layer Clone + quilt internal lines sewn + equal/opposite Pressure; CLO "Fill" tool: filler type, weight, Quilting Distance (widest spacing between quilt lines).
- **Pleats**: Pleats tool (2025): type Knife/Box/Accordion, Number, Depth, Interval, Reverse, outside/inside fold angles (bigger difference = sharper). Pleats Fold tool on existing internal lines (yellow 0°, blue 360°); Pleats Sewing sews every 3 segments per pleat. Deactivate/Strengthen to stop pleats collapsing; Sublayer on pleat seams.
- **Gathers**: longer edge sewn to shorter edge (M:N), or Elastic, or Shrinkage.
- **Ribbing**: no dedicated tool documented — use a knit/rib fabric preset, shorter band + stretch, Elastic (unverified).
- **Roll Up** (12.2): sleeve/pant hems, up to 3 rolls, 10–200 mm each; forces PD ≤ 10 mm; not on sewn edges.
- **Lacing** (2026.0): path through eyelet holes → generated cord pattern; curvature slider stabilizes.
- **Seamline Rip** (2026.1 beta): rip/fray along sewing lines.
Sources: Create Button (47358185011225), Button Property Setting (47358408637721), Button Property Editor (47358121260441), Create Buttonhole (47358241901593), Zipper (47358168494745, 47358231940889), Topstitch Style Property Editor (47358128286617), Topstitch Preset (47358403528985), Puckering (47358162160409), Trims (47358146261913), OBJ Trim Properties (47358224060953), Piping (47358232127129), Binding (47358290200217), CLO Fill 4409103548953, Pleats (51752931944857), Fold/Sew Pleats (47358364299033), Roll Up (47358444385689), Lacing (55655183639193), Seamline Rip (59816167297433), User Guide pp.58–66.

---

## 8. Finishing & export

- **Final quality pass**: PD 5 (or lower on hero areas), collision 1 mm, skin offset 0–1 mm, Fitting/Complete quality, simulate ~1–2 min until settled; then Solidify/Freeze if more edits follow.
- **Mesh for export**: Triangle (natural folds, fine for game cloth sim) vs Quad (Optimized / Grid) per pattern; **Retopology tools** (Create/Edit/Patch Topology; faces only for 3- or 4-sided shapes; N-gons highlighted orange; Add Division; Merge All by distance; Remesh All (duplicate) + Lock All Remesh Patterns). EveryWear toolkit / Quad Optimize for game auto-retopo.
- Reducing polys for real-time: increase PD (Tips article); bake complex layers to textures.
- **OBJ export**: Single vs Multiple Objects; **Weld** (merge sewn vertices) / Unweld / Weld Selected; **Thin vs Thick** (export render thickness; historically needs Quad mesh); **Merge Vertex by Proximity** (distance in mm; for retopo meshes; disables Weld/Thick); Unified/Combined UV Coordinates (0–1); Texture size 512–8192 px; Fill Texture Seams 0–15 mm; Scale/unit; Axis Conversion; relative/absolute texture paths; zip with textures. Garment OBJ UV preservation (2026.1).
- **FBX export**: avatar with rigging, Single/Multiple, Weld/Thin/Thick, Unified UV, Avatar Joint Animation (bake keys 2026.0), Garment Animation (MCX), Scale, Axis, Binary/ASCII, play-region only, material names (2025.0). Only joints imported from FBX re-export as FBX.
- **USD**: "Include garment simulation data" for Unreal Chaos Cloth (thick + unified UV + multiple objects); **Alembic** for caches; glTF/GLB, VRM (2026.0).
- **UV Editor**: Unified map vs Texture Repeat; Back/Side UV expansion (2025.0); UV snapshot; bake textures; normal-map blending.
- API: `ExportOBJ(options)`, `ExportFBX(options)`, `ImportOBJ/ImportFBX(path, options)` using `ImportExportOption` (fields not documented in list page — inspect object; `bSaveInZip` exists).
Sources: OBJ Import/Export (47358223288601), FBX Import/Export (47358232885017), Merge Vertex by Proximity (47358323609369), Retopology (47358214227353, 47358176294809), Lock Remesh (47358261226905), UV Editor (47358198817689), Tips&Tricks Unreal (47358145573401), 2026.0/2026.1 feature lists (55837641308313, 59743730927129).

---

## 9. Troubleshooting matrix (doc-derived + marked)

| Symptom | Fix (source) |
|---|---|
| Avatar pokes through garment | PD too large vs low skin offset → keep skin offset 3 mm until PD lowered (Skin Offset article) |
| Piece inside-out / twisted | Crossed notches → Reverse Sewing Ctrl+B (Segment Sewing) |
| Seam mismatch | Check Sewing Length (>5 mm), M:N, Edit Sewing Line Length |
| Lining/facing edge bulges | Seam Fold Strength 0, Turned seam, Press tool (Seamline Property, User Guide) |
| Collar/cuff won't fold | Fold Arrangement + Strengthen + fold angle on roll line (Fold Arrangement, User Guide) |
| Pleats collapse | Deactivate, Strengthen, Sublayer, Pleats Fold angles (Deactivate, Set Sublayer) |
| Layers interpenetrate | Layer value then reset to 0; Freeze inner; raise collision thickness (Use Layer, Freeze) |
| Garment slides down | Raise avatar friction; A_ waistband preset; Tack on Avatar (Avatar Friction, old Presets) |
| Edge droops | Seam Taping / Bond (Seam Taping) |
| Padded pieces fly away | Equal and opposite Pressure; sew first (User Guide p.55) |
| Slow sim | PD 20, triangle mesh, texture topstitch instead of OBJ, deactivate hidden pieces (CLO Speed Up 23390057463577) |
| Fit check unrealistic | Fitting mode, right avatar size/pose, adjust strain scale (Garment Fit Properties) |

Unverified items in this file: material numeric ranges (5.2), sleeve-cap ease amounts and hole causes (2.5), ribbing technique, KES mapping, exact trouser crease angle, avatar friction defaults (from API docstring example only).
