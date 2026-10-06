# Marvelous Designer -> anime / VTuber / VRChat avatar clothing: end-to-end pipeline (research report, 2026-10-06)

**Scope.** Stylized avatar outfits in Marvelous Designer (MD) 2024.0-2026.1, carried through Blender and Unity to a BOOTH product: avatar prep, stylized draping, export/retopology/UV/bake, rigging/shape keys/physics, delivery.
**Method.**
- Official pages read in full: MD Help Center and CLO CONNECT/EveryWear help center (via their Zendesk APIs; the HTML pages return 403 to fetchers), VRChat Creator Docs, Modular Avatar docs, Blender manual, Robust Weight Transfer source (v1.1.9), MD Japan's official note.
- Practitioner sources from four parallel passes: Japanese (note, zenn, hatena, BOOTH, CGWORLD), Korean (godhasdone, dcinside, postype, Coloso, CGENTRY), English (80.lv, The Rookies, ArtStation, MD user spotlights, forums), and rigging.
- The session's web-search budget (200) ran out mid-research; gaps are listed in section 6.
**Labels.** OFFICIAL = vendor/author docs or source code. PRACTITIONER = full page read, creator describing own practice. SNIPPET = search snippet, video description or deleted page only. UNVERIFIED = my inference/synthesis, single unclear source, or conflict. "(nqc)" = not quote-checked.
**Citations.** `[LABEL: ID or URL]`; IDs resolve under Sources. Numbers are quoted as found; "~" = a practitioner's typical value, not a rule.

## TL;DR: the decisions that matter
1. **Use MD 2026.x if possible:** VRM/glTF avatar import (MToon read automatically), Blend Shape Avatar (drape on the avatar's own morphs), Toon preview shader, EveryWear skirt-template rigging; 2026.1 adds Brush Pinching + Pinching Simulation Override, pitched for stylized shapes without external sculpting. [OFFICIAL: MD-NF2026.0, MD-NF2026.1, MDJ-2026.1]
2. **Avatar in:** prefer FBX or VRM (units stored, Auto Scale works); OBJ has no units, so use the same unit on both sides; always check height after import. Conflicting practitioner factors (x100, x1000, 1000 %, 10000 %) are all unit-mismatch fixes. [OFFICIAL: MD-ACC; UNVERIFIED synthesis]
3. **Strip first:** remove hair and hair/sway bones (they break arrangement points), bake or zero shape keys, delete broken materials, keep the body skinned (low-poly is fine); re-import the avatar's stock inner clothes as frozen Trims to act as colliders. [PRACTITIONER: 1.1]
4. **Drape in A-pose:** auto arrangement points and the fitting suit need A- or T-pose [OFFICIAL: MD-OBJ, MD-FSIMPORT]; A-pose keeps sleeve-cap height and shoulder silhouette [PRACTITIONER: MD-SPOT-YM, signyamo]; convert a VRChat T-pose by rotating the upper arms ~45-50° down and applying as rest pose [PRACTITIONER: yukyu -45° default, godhasdone 50°].
5. **Particle distance (PD):** 20 mm to draft, ~10 mm intermediate, ≤5 mm to finish [OFFICIAL: MD-PD, MD-FG2024]. Game meshes are retopologized or optimized afterwards, so finish density only serves shape and baking.
6. **Anime look = fewer, larger, controlled folds:** stiffer presets (raise bending, lower buckling ratio); keep primary/secondary folds only; force folds with pins/tacks, Strengthen + fold angles for crisp creases, Solidify/Freeze to lock, Steam to erase; zero gravity or A-pose so pose sag isn't baked in; clean up in ZBrush/Blender. [OFFICIAL + PRACTITIONER: section 2]
7. **Thickness:** simulate a single layer; add `Add'l Thickness - Rendering` 1-3 mm with Backward extrusion; Seam Face off; keep collision thickness ≥2.5 mm while layering. [OFFICIAL: CN-CLOTHING, CN-CHECK]
8. **Export for retopology:** Single Object, Unweld, Thin, Unified UV, all patterns, no avatar; plus a flat "Reset 2D" copy for UV-preserving retopo; Thick only for the bake high-poly. [PRACTITIONER: bd_publishing, MD-SPOT-TIDES, Boisvert, Wulfie]
9. **Retopology routes, least effort first:** EveryWear Polygon Optimization (target count) or Quad (Optimized) → MD Topology tools + Merge Vertex by Proximity → flat-pattern retopo + Surface Deform/Transfer Attributes → ZRemesher/Quad Draw + projection. [OFFICIAL: MD-RETOPO, CN-GARMENT, MD-MERGE; PRACTITIONER: 3.4]
10. **Whole-avatar triangle budget:** PC 32k Excellent, 70k Good/Medium/Poor, over 70k = Very Poor; Quest 7.5k/10k/15k/20k [OFFICIAL: VRC-RANK]. Observed MD-made BOOTH outfits: ~11k-35k typical, one at 93k (a 52.8k set doesn't state MD) [PRACTITIONER: 3.5].
11. **Weights:** Robust Weight Transfer at defaults (0.05 m, 30°, 4 groups/vertex), masking PhysBone parts with Invert; alternatives are Data Transfer (Nearest Face Interpolated + Generate Data Layers) or EveryWear rigging inside MD. [OFFICIAL: RWT-SRC, BL-DT, CN-GARMENT]
12. **Body morphs:** copy the avatar's shape keys (e.g. Breast_big) onto the outfit under the same names; link with MA Blendshape Sync; delete hidden body with MA Shape Changer (Delete) or AAO Remove Mesh By BlendShape. [OFFICIAL: MA-BSYNC, MA-SHAPE, AAO-RMBS]
13. **Deliver:** MA-compatible prefab with bone names matching the avatar, unitypackage exported with "Include dependencies", per-avatar variants, listing that states compatible avatars and triangle count. [OFFICIAL: CN-STEP2, MA-SELLER; PRACTITIONER: BOOTH pages]
14. **Blender → Unity FBX:** Apply Scalings "FBX All", Add Leaf Bones off, Apply Modifiers off (keeps shape keys); in Unity, Read/Write on (else Very Poor and blocked upload), Blend Shape Normals None or Calculate. [PRACTITIONER consensus; OFFICIAL: VRC-RANK]

## 0. Version landscape (features relevant to avatar clothing)
- **2024.0 (02-28):** EveryWear (beta, free to subscribers), Auto Convert to Avatar, Soft Body, Partial Strengthen, scaling custom-joint FBX avatars, remesh styles Triangle / Quad (Optimized) / Quad (Grid), Automatic Retopology to a target face count, trim polygon optimization. [OFFICIAL: MD-NF2024, CN-WHAT, MD-MAG2]
- **2024.1 (06):** Patch Style Grid/Uniform, UV nesting packer. **2024.2 (10-21):** EveryWear masking brush + Thin/Thick, better auto-rig and Quad (Optimized), Add Thickness, Register Pose/Motion, GoZ revamp. [OFFICIAL: MD-NF2024]
- **2025.0 (04):** Avatar Editor revamp, IK Joint Mapping, Auto Fitting/Re-Drape improvements, quad mesh improvement, side/back UV expansion, Sculpt tool, Auto Seal, Register Accessory (.zacs), FBX material names. [OFFICIAL: MD-NF2025]
- **2025.1 (08):** Keep Topology after Auto Fitting, soft body on custom avatars, Partial Auto Rigging, import/export presets. **2025.2 (11):** EveryWear FBX export, Target Joint Edit, Mirror Weights, Switch to Bind Pose, seamline sync on export. [OFFICIAL: MD-NF2025]
- **2026.0:** VRM + glTF import/export, Blend Shape Avatar, Toon Shader, EveryWear Template-Based Rigging (beta), rigged accessories, Avatar UV display, Weld Turned Seamlines, retopology performance/quality. Release date conflicts: 04-13 (metacul) vs 04-20 (CGWORLD). [OFFICIAL: MD-NF2026.0; UNVERIFIED: date]
- **2026.1:** Variable Fold Angle, Brush Pinching, Pinching Simulation Override, Seamline Ripping (beta), macOS GPU sim, collision thickness aligned with render direction, Garment OBJ UV Preservation, Blend Shape Animation. [OFFICIAL: MD-NF2026.1]

## 1. Avatar preparation
### 1.1 Getting a custom avatar into MD
- **Formats:**
  - Without joints: OBJ / FBX / Alembic / OpenCOLLADA. With joints or animation: FBX / Alembic. 2026.0 adds glTF/GLB and VRM. [OFFICIAL: MD-OWN, MD-GLTF, MD-VRM]
  - VRM import uses the glTF options (Avatar/Trim type, auto arrangement points, scale default metre, axis conversion) and reads MToon textures/parameters. [OFFICIAL: MD-VRM, MDJ-TOON]
- **CONNECT avatar spec:** [OFFICIAL: CN-AVATAR]
  - Required: Y-up, outward normals.
  - Recommended: A- or T-pose; ≤70,000 triangles; symmetric mesh and joints; hair/shoes/earrings as separate assets (not baked into the .avt); "Embed Media" on textured FBX.
  - Incompatible skinning: Dual Quaternion and "Weight Blend".
- **FBX import dialog:** [OFFICIAL: MD-FBX, CN-AVATAR]
  - Load Type Open/Add; Object Type Avatar / Trim (no collision unless Collision ticked) / Scene & Props; camera, joint and cache animation.
  - "Automatically Add Arrangement Points" + "Auto Create Fitting Suit" (humanoid only; CONNECT strongly recommends both).
  - Scale (value or unit), Axis Conversion, Align Bottom to Ground, Move Garment to Start Position.
- **Units:**
  - OBJ carries no unit, so use the same unit on export and import; FBX stores its unit, so Auto Scale works; scale menu = Auto Scale / mm (default) / cm (DAZ) / in / ft / m / two poster units. [OFFICIAL: MD-ACC]
  - Fix size afterwards with the Select/Move Scale gizmo or a numeric value (OBJ avatars v10+, FBX avatars 2024.0+). [OFFICIAL: MD-SCALE]
- **Reported scale recipes (all unit-mismatch fixes):**
  - Blender export x1000 → MD 100 %, or OBJ at 10000 % [SNIPPET: kazunoko (deleted); PRACTITIONER: zenn mz]; VRoid OBJ unit = m, FBX unit = cm [PRACTITIONER: https://note.com/brainvader/n/n05c80aad568b].
  - Cats FBX: check size = m [PRACTITIONER: soysoftware]; CC3 FBX: choose cm [PRACTITIONER: godhasdone/85]; ZBrush OBJ arrived 1/10 → 1000 % [PRACTITIONER: pochimemo]; IMVU avatar 1/100 → Scale(Local) 10.1 → 100 mm [PRACTITIONER: KATS-IMVU].
  - Rule: verify height with an Avatar Measure tape (VRChat expects 0.5-5 m humanoids, avg 1.65 m). [OFFICIAL: CN-STEP2; UNVERIFIED synthesis]
- **OptimizeForMD Blender add-on (yukyu, 2025-12, Blender 4.0+):** [PRACTITIONER: https://yukyu.net/posts/2025-12-22; OFFICIAL README: https://github.com/yukyu30/OptimizeForMD]
  - Set A Pose (default -45° arms) → Apply as Rest Pose; delete a bone plus all children (e.g. Hair Root; sway bones cause arrangement-point errors); Apply All Shapekeys; bulk-delete materials (broken materials stop MD loading).
  - Exports the body as FBX with armature and the avatar's own clothes as OBJ, both at scale 1000; in MD those clothes are imported as Trims and frozen so the stock inner layer becomes a collider.
- **Strip list (consensus):**
  - Delete hair, or add it later via Import (Add) as OBJ; long hair stops MD recognising the body and misaligns points. [PRACTITIONER: https://note.com/tsukikori_izumi/n/nb5229cbc3653, zenn mz]
  - Keep only body bones [SNIPPET: kazunoko]; load as "Avatar", since other types become physics objects that "melt" [PRACTITIONER: zenn mz]; the FBX should be skinned, low-poly OK [PRACTITIONER: monolithsoft].
- **VRoid/VRM:**
  - 2022 route: Cats "Fix Model" (Blender 2.93, Cats 0.19.0, VRM add-on 2.3.29) → FBX → File > Open > Avatar. [PRACTITIONER: soysoftware]
  - 2024 route: export only the Body + Face meshes with textures on; VRoid shading renders pure black in MD. [PRACTITIONER: brainvader] MD 2026 loads VRM directly. [OFFICIAL: MDJ-VRC]
  - Textures built from Blender shader nodes arrive white. [PRACTITIONER: https://redhologerbera.hatenablog.com/entry/2022/01/30/171901]
- **Blender settings for MD-compatible rigs (CONNECT pose/motion guide):** [OFFICIAL: CN-BLENDER, CN-POSE]
  - Scene Unit Scale 0.01 (cm) and 30 fps before import; never change the Armature object transform; root joint scale 1.0.
  - FBX export: Scale 1.0, Apply Scalings "All Local", Forward -Z, Up Y, Apply Unit + Use Space Transform on, Add Leaf Bones off, Bake Animation Simplify 0.0.

### 1.2 Arrangement points (AP) and bounding volumes (BV)
- **Auto-generation:** APs/BVs are generated at import for humanoids in A- or T-pose; an OBJ in any other pose gives "Arrangement Points were not fitted to the avatar. The avatar must be in a T-pose or A-pose." [OFFICIAL: MD-OBJ, MD-FBX]
- **Avatar Editor (2025.0, Avatar > Avatar Editor):** [OFFICIAL: MD-AVED, MD-ADDAP]
  - Tabs: Size, Measure, Arrangement, Fitting Suit, IK Joint (+ Blend Shape in 2026.0).
  - BV fields: Joint Name 0 (start) / Joint Name 1 (end), Height, Radius X/Y (mm), Hands/Feet toggle (extends the BV), Open/Save .PAN.
  - AP fields: Arrangement BV, X (left/right), Y (up/down), Offset (distance from body), Wrap Direction (up/down), Open/Save .ARR (reusable on another OBJ avatar after readjusting).
  - Name pairs `NAME_L`/`NAME_R` for symmetry (light-blue outline after save+reload); an AP without a BV is invisible.
- **After pose or joint changes:** Arrangement > Bounding Volume > Fit to Avatar (All). [OFFICIAL: MD-BVFIT]
- **Per-pattern arrangement:** Shape Style flat/curved, Position X/Y, Offset (also sets curvature), Orientation; long pieces such as cuffs can spiral → right-click Flip Wrap Direction. [OFFICIAL: MD-APPROP, MD-ARRANGE] Official 2:35 video on custom AP/BV setup (2025.2). [OFFICIAL: YT-AP]
- **When auto-generation fails:**
  - Avatar Editor > Arrangement > Initialize, then nudge leg/ankle/wrist points with the gizmo. [PRACTITIONER: godhasdone/85]
  - Enable Hands/Feet, regenerate, fix shoulders with the manipulator [PRACTITIONER: pochimemo]; Shift+F shows points, Shift+A toggles the avatar [PRACTITIONER: https://3dmo-g.com/marvelousdesigner-basics].

### 1.3 Fitting suit, Auto Fitting, conversion, IK
- **Fitting suit** = the dummy used to auto-grade garments between avatars. Auto-created at import for bipeds (2 arms, 2 legs, no tail) in A/T pose; otherwise draw circumference lines in Avatar Editor > Fitting Suit (symmetric tape) → "Drape Fitting Suit" → save .avt. [OFFICIAL: MD-FSIMPORT, MD-AUTOFIT, CN-AVATAR]
- **Auto Fitting** (2D Pattern > Fitting) resizes patterns to the new avatar: [OFFICIAL: MD-AUTOFIT, YT-AFTIPS]
  - Options: Maintain Pattern Curvature %, Maintain Graphic/Texture Size, Maintain Topology (needs a synchronized mesh, else it remeshes and UVs must be redone).
  - Re-Target Draping / Re-Drape (2025.0) keeps size, UVs and textures. Tip: raise PD and reset fabric to default before running.
  - Common errors: "Only works on Avatars registered in advance", "Clothes disappear when adding fit suit", "Only works for simulated garments".
- **Auto Convert to Avatar** (2024.0; A-pose humanoid): Automatic or Custom (keep rig, Exclude Hands & Feet); output MD Skin Style / Rigging Only (keeps shape and look, adds joints) / Size Editable [OFFICIAL: MD-CONVERT]. On stylized or muscular bodies all three gave awkward results (neck/jaw distortion, broken hands/jaw) [PRACTITIONER: https://www.cgradproject.com/archives/6811].
- **IK Joint Mapping (2025.0):** needs shoulders, elbows, wrists, pelvis, knees, ankles and no duplicate names; Auto Mapping only for MD-named or Daz/Mixamo/CC/MetaHuman rigs; symmetry names Left_/Right_, L_/R_, _L/_R, _Left/_Right; Set T-Pose; save .iks. [OFFICIAL: MD-IK]

### 1.4 Hair, shoes, accessories, skin offset
- **Exclude from collision:** Hide Avatar; Deactivate Avatar (ignored by simulation); or import as Trim (garments pass through). [OFFICIAL: MD-AVMENU, MD-FBX]
- **Register Accessory (.zacs, 2025.0):** [OFFICIAL: MD-ACC]
  - Build Y-up, mm, transforms zeroed, scale 1; mesh names `hair`, `shoes_l`/`shoes_r`, `glasses_*`, `earring_*`, `hat`.
  - Wrap complex shoe parts in a transparent dummy mesh; the Rigged type (2026.0) merges joints whose names match the avatar's.
- **Skin Offset:** default 3 mm (range 0-100); lower to 0-1 mm only once PD is low, because large PD + small offset lets the body poke through; Divide Mesh (1-3, 2025.0) smooths a low-poly avatar under tight clothes. [OFFICIAL: MD-SKIN, MD-AVPROP, MD-FG2024]
- **Objects loaded as avatars** don't follow pose changes, so fix the pose first; buckles: skin offset 0.5-1 mm, fabric collision 0.5-1 mm. [OFFICIAL: MD-FG2024 p.32]

### 1.5 Stylized proportions (big head, small waist, large chest)
- **Official tools:** Blend Shape Avatar (2026.0) drapes against the avatar's own morphs (0-100) and switches body variants [OFFICIAL: MD-BSA]; fitting suit + Auto Fitting moves a garment between bodies [OFFICIAL: MD-AUTOFIT]; Avatar Measure tapes (Basic/Surface) read circumferences [OFFICIAL: MD-AVED]; Strain map (blue = 100 %, unstretched; red = 120 %) flags over-stretch on tight anime fits [OFFICIAL: MD-FITMAPS].
- **YOYOGI MORI (VR fashion brand):** avatar curves are exaggerated, so real-world patterns look clumsy; they use finer darts plus partial Freeze/Strengthen. [PRACTITIONER: MD-SPOT-YM]
- **Korean creator, stylized character:** pants slide off the waist/hips, hoods fail because the head is too big; you need real tailoring methods, adapted. [PRACTITIONER: https://www.postype.com/@sothis/post/10980593]
- **Pixel (MD staff):** [PRACTITIONER: SIGG-PIXEL]
  - Scale the traced pattern to the avatar's shoulders (48 % there) and let the fitting suit auto-fit stylized proportions.
  - Hood wrinkle fix: offset the hood outline inward 100 mm as an internal line, cut it out, sew in a centre strip of equal length.
- **CGWORLD 2026:** front + back side-seam angles should sum to ~180°; add shoulder darts on steep-shouldered characters; Shrinkage distorts UVs by the same ratio. [PRACTITIONER: https://cgworld.jp/regular/202605-cgw330-tr09.html]
- **Chest:**
  - A "push breasts together" morph helps a bra fit [PRACTITIONER: kimura]; products ship per-avatar bust keys (Breast_big 100; Breast_big_PLUS for Manuka) [PRACTITIONER: https://booth.pm/ja/items/6705601].
  - Synthesis: under-bust bridging is often the desired anime look; otherwise tie it in with Tack on Avatar, Avatar Tape or an under-bust Elastic (default ratio 80 %, 100 % = stay tape); size hood/neck openings from a measured head circumference. [UNVERIFIED; tools OFFICIAL: MD-TACK, MD-ELASTIC, MD-FG2024]

### 1.6 A-pose vs T-pose, and converting garments between poses
- **Why A-pose:**
  - Garments are usually designed in A-pose; A-pose-only wrinkles (e.g. trench-coat shoulders) look wrong in an idle pose, so smooth them before rigging. [OFFICIAL: CN-TIPS]
  - VRChat custom favours T-pose, but T-pose leaves too little sleeve cap for jackets/shirts; YOYOGI MORI's base pose is A-pose. [PRACTITIONER: MD-SPOT-YM]
  - A collar clean in T-pose distorted after rigging; build shoulder designs in A-pose; sleeveless and wider skirts clip less. [PRACTITIONER: https://signyamo.blog/vrc_costume_miss/]
- **Inside MD:**
  - OBJ morph target: identical topology; Import OBJ > Load as Morph Target with a transition frame count; morph through an intermediate pose for big changes; AVT files also work. [OFFICIAL: MD-MORPH, MD-AVTMORPH, MD-OBJ]
  - Joint/cache animation: Transition Animation T-pose → first motion pose, "Move Avatar & Garment to Start Position"; multi-layer tips: inner layers 20 mm, outer 10 mm, detailed 5 mm (7 mm if many), tack shoulders, 5 FPS transition, Complete quality at start/end. [OFFICIAL: MD-ANIMIMP, MD-ANIMTIPS]
- **Practitioners:**
  - Arms rotated 50° for A-pose, each pose registered as an OBJ avatar and morphed into, Alembic exchange. [PRACTITIONER: https://www.godhasdone.com/229]
  - Simulate in A-pose then use a Mixamo T-pose as morph target, recorded at 30 FPS. [PRACTITIONER: 80.lv animation-ready]
  - Simulate with zero gravity so pose sag isn't baked into game clothes [PRACTITIONER: MD-SPOT-TIDES]; Maya animations (shoulder raised, elbow 45°) harvested good elbow wrinkles [PRACTITIONER: kimura].
- **After export (Blender):** duplicate the Armature modifier, apply one copy, Apply as Rest Pose [PRACTITIONER: https://signyamo.blog/b4-5_vrc-costume/], or use the "Pose to Rest Pose" add-on [PRACTITIONER: kxn4t 2025-01]. EveryWear: rig in Bind Pose, return the avatar to its default pose before export [OFFICIAL: CN-GARMENT, CN-CHECK].

## 2. Getting a stylized / anime look in MD
### 2.1 Particle distance (PD) strategy
- **Official:** PD = mean triangle edge length; 20 mm while drafting/dressing, ≤5 mm final, range 0.8-700 mm, 10 mm for small or kids' garments. [OFFICIAL: MD-PD, MD-FG2024 p.11]

| Field Guide preset | PD | Add'l Thickness-Collision | Avatar Skin Offset | Sim Quality |
|---|---|---|---|---|
| Hi-Res | 5 mm | 1 mm | 0 mm | Complete |
| Low-Res | 20 mm | 2.5 mm | 3 mm | Normal |
[OFFICIAL: MD-FG2024 p.50]

- **Staged PD in practice:**
  - 12-15 primary → 10 → 3-5 secondary/tertiary [PRACTITIONER: Pankaj, 80.lv animation-ready]; 15 fast sims, 5 dress parts, 3 buttonholes [PRACTITIONER: Rookies/Chernyshenko].
  - 20 → 10 → 5, refine only right before output because coarse meshes leave gaps [PRACTITIONER: CGWORLD 2026]; 10-20 for normal sims [PRACTITIONER: monolithsoft].
  - Official kimono guide: everything at 5 for the final pass; wrinkle character depends on the PD-to-elastic ratio. [OFFICIAL: MDJ-KIMONO]
- **Polygons and lighter meshes:**
  - A library garment at PD 15 = 25,524 polygons. [PRACTITIONER: cgradproject 6880]
  - Freeze a 5-10 mm sim, then raise PD to 20-30 mm for the same shape/UVs with a lighter mesh [PRACTITIONER: inu-games]; MD's Unreal case raises PD to cut faces, triangles fine for engine cloth [OFFICIAL: MD-UE].
- **Simulation modes:** Normal (default, editing), Animation (Stable), Fitting (Accurate Fabric; nonlinear, slowest) [OFFICIAL: MD-SIMPROP]. GPU vs CPU: the 2024 Field Guide says GPU uses a different collision algorithm and isn't for Animation mode, 2024.2 notes claim CPU-level accuracy; avoid GPU for layered garments. [CONFLICT; UNVERIFIED]

### 2.2 Fabric physics for crisp, low-noise folds
- **What the properties do:** [OFFICIAL: MD-BEND, MD-BUCKR, MD-BUCKS, MD-STRETCH, MD-DAMP, MD-PHYSDET, MD-UE]
  - Bending high = stiff (denim, leather); Buckling Ratio near 0 % resists folding (denim, wool), near 100 % folds easily (silk, jersey); Buckling Stiffness = % of bending used at fold corners (60 x 80 % = 48 effective).
  - High Shear creases easily (cotton, denim); Internal Damping mostly affects motion; detail values via 0-99 slider or raw constants; ~77 presets ship.
- **Practitioner choices:**
  - Slightly more rigid presets. [PRACTITIONER: https://80.lv/articles/love-death-robots-artist-on-using-marvelous-designer]
  - Pixel used Nylon Featherweight (coat) and Denim Lightweight (jeans) with weft/warp bending raised to look less realistic, PD 5 final. [PRACTITIONER: SIGG-PIXEL]
  - Raise Shrinkage Weft/Warp for fuller folds; raise friction (0-100) to stop sliding. [PRACTITIONER: Rookies/Chernyshenko, zenn mz, CGWORLD 2026]
- **Official kimono guide:** Shrinkage 80 while the obi interferes, back to 100 for the final pass; shape retention on the obi; freeze body sections; strengthen the collar; stay tape on belts; turned seams on sleeves; internal lines + cut & sew for cleaner wrinkles. [OFFICIAL: MDJ-KIMONO]
- **Gaps:** no source gives numeric anime-tuned fabric values; a web "guide" with 0-1 values doesn't match MD's units [UNVERIFIED: https://kafka2306.github.io/marvelousdesigner/]. One creator skipped MD for a frill-heavy dress with design-specified wrinkle shapes because material tuning was "gacha" (trial and error) [PRACTITIONER: ameli3].

### 2.3 Art-directing folds (MD tools)
- **Strengthen** (Ctrl+H Win / Ctrl+L Mac) temporarily stiffens a pattern so folds snap to their fold angles (orange tint); strengthen before simulating folds that must rise against gravity; Partial Strengthen since 2024.0. [OFFICIAL: MD-STR, MD-FG2024 p.24-25]
- **Solidify** (Bond/Skive > Solidify > Strength) holds the draped state; **Freeze** (Ctrl+K) = rigid but still collides (drape and freeze inner layers, then outer); **Deactivate** (Ctrl+J) = ignored by simulation. [OFFICIAL: MD-SOLID, MD-FREEZE, MD-FG2024 p.24-25]
- **Fold angles:**
  - Internal-line Fold Angle 0-360° (180 = flat; toward 0 folds to the front, toward 360 to the back), Fold Strength 0-20; seamline Fold Strength 0 flattens puffy lining seams (not on Turned seams); Variable Fold Angle (2026.1) tapers to 180° along the line. [OFFICIAL: MD-FOLDPAT, MD-FOLDSEAM, MD-VARFOLD]
  - Example crop top: fold strength 53, fold angle 210 [PRACTITIONER: godhasdone/86] (53 exceeds the documented 0-20 range; UNVERIFIED).
- **Pins and tacks:**
  - Pins: W+click, box/lasso; double-click a 2D segment to pin all of it. [OFFICIAL: MD-FG2024 p.12]
  - Tack, Tack on Avatar, Avatar Tape (3 clicks + "tack to avatar tape") for belts and bands. [OFFICIAL: MD-TACK; PRACTITIONER: https://perkup.jp/?p=14673]
- **Pressure, elastic, steam:**
  - Pressure only on Layer-Cloned pieces with equal and opposite values (e.g. inner -30 / outer +30), else pieces fly off. [OFFICIAL: MD-FG2024 p.28; PRACTITIONER: SIGG-PIXEL]
  - Elastic Strength, Ratio up to 200 %, Length [OFFICIAL: MD-ELASTIC]; Steam negative shrinks, positive stretches, eraser added in 2026.0 [OFFICIAL: MD-STEAM].
  - Steam tones down unwanted folds, but overuse keeps shrinking the garment. [PRACTITIONER: Rookies/Sudharshan; SNIPPET: ultra-noob]
- **Pinching and sculpt:** [OFFICIAL: MD-PINCH, MD-BPINCH, MD-PSO, MDJ-2026.1, MD-SCULPT]
  - Quick Pinching (Q); Advanced (Bump/Linear falloff, 1-500 mm, power -2..+2); Brush Pinching (2026.1: size, focal radius, lazy distance, strength, push inward, average radius).
  - Pinching Simulation Override (2026.1) temporarily overrides global/fabric properties; "Update Rest Shape" makes the sim relax toward the edited shape; then Solidify to keep it in animation.
  - Sculpt tool (2025.0): Wrinkle, Release, Sculpt, Smooth (Shift), Grab, Stamp, Pinch.
- **How practitioners use them:**
  - Realism doesn't automatically look good in games; force pleasing folds with pins, silhouette first. [PRACTITIONER: Peruzzo, https://magazine.artstation.com/2021/02/marvelous-designer-with-eugenia-peruzzo/]
  - YOYOGI MORI builds to a "cool wrinkles" target first (extra wrinkles can be removed later), steers with partial freeze + pins, and for symmetry details one side then partially Solidifies it (excluding seam allowance). [PRACTITIONER: MD-SPOT-YM]
  - Layer order + freeze finished layers; Solidify/Strengthen hold folds while other layers simulate; lots of pins instead of blockout props. [PRACTITIONER: Rookies/Sudharshan]

### 2.4 Thickness and collision
- **Rendering thickness** is visual only (Thick Textured Surface view); default 0.5 mm (manual) vs 0 (Field Guide). [OFFICIAL: MD-RTHICK, MD-FG2024; CONFLICT]
- **Collision thickness:** manual 1.5 mm per side (3 mm total) vs 2.5 mm in the Field Guide, EveryWear guide and MD-UE article; 2026.1 aligns its direction with rendering thickness; EveryWear: below 2.5 mm, layer collisions become unstable. [OFFICIAL: MD-CTHICK, MD-FG2024, CN-CLOTHING; CONFLICT]
- **Geometry thickness for export (2024.2+):** [OFFICIAL: MD-PTHICK, CN-CLOTHING, CN-TIPS]
  - Add'l Thickness-Rendering (mm) with Extrusion Both/Forward/Backward; Front/Back/Seam face toggles (2025.0); side Curvature % and Resolution (0 = no side faces); back/side UV expansion.
  - EveryWear recommends 1-3 mm (slightly exaggerated), Backward extrusion (Forward/Both inflate the silhouette), Back Face off except where the inside shows, side Resolution ≥2 only where needed, and Both (not Forward) for a layer step.

### 2.5 Making it read as anime
- **Wandance (TV anime, CYCLONE GRAPHICS):** [PRACTITIONER: https://cgworld.jp/article/animecg136-wandance02.html; OFFICIAL spotlight: MD-SPOT-WAND]
  - MD wrinkles carry too much information for anime, so they reduced and organized them.
  - Normals blurred with Blender Geometry Nodes, stored as an attribute and used in the shader (rounder shadows, no flicker); dummy spheres inside hoods; heavy pins/tacks.
- **Fold hierarchy:** keep primary + secondary folds, drop tertiary [PRACTITIONER: 80.lv kimono]; more detail near the face, and upper-body folds/tension lines matter most because they are baked [PRACTITIONER: MD-SPOT-TIDES]; combine the best parts of several sims, hand-sculpt anime folds, check sleeve clearance for wrist rotation [PRACTITIONER: kimura (nqc)].
- **Toon preview (2026.0):** Material > Type > Toon: shade colour, Hardness, Shift; rim light (Fresnel Power, Lift); MatCap; emission; outline None/World/Screen, width in mm, outline mask map. Look preview only; it doesn't change folds. [OFFICIAL: MD-TOON, MDJ-TOON]

### 2.6 Cleanup sculpting
- **ZBrush recipes:**
  - ZRemesh each piece and project detail back; Smooth Peaks/Valleys; DamStandard with LazyMouse 20-30 on big folds; after thickness: Inflate Balloon, Polish, Polish By Features; SK_Cloth for extra wrinkles. [PRACTITIONER: 80.lv kimono]
  - Polygroups from UVs → ZRemesher with Keep Groups → Project, thickness last. [PRACTITIONER: Rookies/Sudharshan]
  - Tides of Tomorrow: MD quadrangulate + UVs, export Thin + Unweld + single object; ZBrush polygroup per part, weld overlaps, subdivide, simplify too-realistic folds, thickness last. [PRACTITIONER: MD-SPOT-TIDES]
- **ZBrush reference:** [OFFICIAL: ZB-ZREM, ZB-DETAIL, ZB-POLISH, ZB-CLAY, ZB-PANEL]
  - ZRemesher Freeze Border keeps open-edge vertices (helps seams), Keep Groups, PolyPaint density (red more / blue less), Half/Same/Double, Adaptive Density may exceed the target.
  - Detail transfer = duplicate → ZRemesh → Project All (Dist) → subdivide and re-project per level; Clay Polish Max Angle 25°; Panel Loops (Loops, Polish, Bevel, Elevation, Thickness, Double).
- **Thickness cleanup:**
  - Sculpt before adding thickness, or use BackfaceMask / hide the inner polygroup; Extract with negative thickness and Double off to thicken inward. [PRACTITIONER: https://www.zbrushcentral.com/t/problem-with-cloth-imported-from-marvelous-designer/214379]
  - Panel Loops (Elevation -100 fixed intersections) or Blender Solidify; remove thickness before retopo or it spirals. [PRACTITIONER: 80.lv leather jacket]
- **Blender / in-MD:** fit with sculpt Elastic Grab, proportional editing or Lattice; avoid Shrinkwrap for fitting (bumpy topology) [PRACTITIONER: kxn4t 2025-01]. MD's Grab/Smooth sculpt and EveryWear's Fix Intersection brush avoid a round-trip [OFFICIAL: MD-SCULPT, CN-GARMENT].

## 3. Export, retopology, UVs and baking
### 3.1 MD export options (OBJ/FBX/glTF; GoZ and USD similar) [OFFICIAL: MD-OBJ, MD-FBX, MD-GLTF, MD-MERGE, MD-GOZ, MD-PRESET]
| Option | Meaning / range |
|---|---|
| Select All Patterns / Avatars / Graphics | What to export. OBJ (Selected) = selected patterns only. An avatar exports with its rig (FBX can only export joints that came in via FBX). |
| Single vs Multiple Objects | One mesh, or one per pattern. |
| Weld / Unweld / Weld Selected Pattern | Merge (or split) vertices along sewn seams. 2026.0 adds "Weld Turned Sewing Lines". |
| Thin vs Thick | Thick writes rendering thickness as geometry (the manual's v2.3 note ties thickness export to quad pattern meshes; EveryWear uses Quad (Optimized)). |
| Combined (Unified) UV Coordinates | All pattern UVs in 0-1. Texture size FBX 512-8192 px, OBJ 100-10000 px. Fill Texture Seams 0-15 mm. |
| Merge Vertex by Proximity (OBJ) | Welds by distance (mm) ignoring sewing; needed after MD retopology (sewing info is dropped). Disables Weld and Thick. |
| Include Internal Shape (OBJ) | Writes internal lines/shapes (e.g. curves to guide pockets). |
| Scale / Axis Conversion | Unit or value; MD native unit is mm; glTF/VRM default to metres. |
| File | FBX binary/ASCII; relative paths; zip with textures; diffuse colour baked into texture; alpha map; metadata XML. Material names (2025.0), presets (2025.1), OBJ UV preservation (2026.1). |

### 3.2 Export recipes by purpose
| Purpose | Settings | Source |
|---|---|---|
| Retopology source | Single Object, Unweld, Thin, Unified UV, all patterns, no avatar | SNIPPET: kyo2000 (deleted); PRACTITIONER: Tides, Wulfie, Boisvert |
| Flat copy for UV-preserving retopo | Same settings after Reset 2D Arrangement; save first; never move pieces between the two exports | PRACTITIONER: Boisvert, Wulfie, MD-MAG2 (Kukosh) |
| Bake high-poly | Second export, unwelded + Thick (Thin for retopo, Thick for bake); avoid MD merge-by-contact (hard to check merges in its small UI) | PRACTITIONER: bd_publishing |
| Direct game mesh | Quad (Optimized), Thick + Backward extrusion, Seam Face off, Weld or Merge-by-Proximity after MD retopo | OFFICIAL: CN-CLOTHING, CN-CHECK, MD-MERGE |
| EveryWear FBX | Only exports when an avatar with joints is present, all patterns are rigged, all UVs sit in one tile and a normal map is baked; platform General (Thin/Thick, optional avatar, Embed Media, OpenGL/DirectX) or inZOI (ARM/ARMO textures) | OFFICIAL: CN-EXPORTWARN, CN-EXPORT, CN-FBXEXP |
| ZBrush | GoZ (MD 2024.2+, ZBrush 2022+; patterns become one SubTool, PolyGroup per pattern) or FBX; one user saw GoZ alter meshes and OBJ lose UVs, so preferred FBX | OFFICIAL: MD-GOZ; PRACTITIONER: Boisvert part 1 |
| Other platforms' MD guidance | Sansar: FBX Single, Thin, Unweld (better shading), Unified UV, Fill Seams ~4 mm. IMVU: OBJ Single + Thin + Weld | OFFICIAL: SANSAR, IMVU-DOC |

### 3.3 Units and axes into Blender and Unity
- MD exports 1 unit = 1 mm by default [PRACTITIONER, dated: https://www.versluis.com/2015/03/how-to-export-a-garment-from-marvelous-designer/]; export in metres for Blender [PRACTITIONER: Wulfie]; FBX carries its unit, so check height in Blender before weighting [UNVERIFIED synthesis].
- Blender OBJ import: don't split by object (groups OK) [PRACTITIONER: https://www.versluis.com/2020/12/animations-md-to-blender/]. An alpha PNG imported with the FBX switches the Blender material to alpha blend and draws wrongly: set Opaque, turn backface display off [PRACTITIONER: zenn mz].

### 3.4 Retopology routes
- **A. Inside MD:**
  - Mesh Style per pattern: Triangle (default; MD recommends editing in triangles), Quad (Optimized) = automatic aligned quads (improved 2024.0/2024.2/2025.0), Quad (Grid) (EveryWear: avoid), legacy Remeshing (aligned to 2D axes; redo after rotating a pattern). [OFFICIAL: MD-QUADTRI, MD-REMESH, CN-CLOTHING]
  - Remeshing to Retopology (Selected) takes a polygon count; Automatic Retopology (2024.0) works to a face count. [OFFICIAL: MD-RETOPO514, MD-MAG2]
- **MD Topology tools (v12+):** [OFFICIAL: MD-RETOPO, MD-RETOPO12; PRACTITIONER: zenn mz]
  - 3- or 4-sided faces (2D window preferred); Shift+Ctrl adds an edge loop / extrudes; cutting faces gives orange n-gons; Patch Topology (subdivisions per edge, Grid/Uniform); ghost points snap across seams; Merge All by distance; Convert (Duplicate/Replace).
  - Sewing is lost after retopo: simulate first, weld at export with Merge Vertex by Proximity.
- **EveryWear Polygon Optimization:**
  - Enter a target (garment + trims, counted as triangles); buttons/trims may become billboards, switch prominent ones back to Mesh. [OFFICIAL: CN-GARMENT, CN-GAMEREADY, CN-TIPS]
  - Test: target 5,000 → 4,750 polygons, PD auto-raised 15 → 37.9; not reversible (reset gave 15,548, not the original 25,524). [PRACTITIONER: cgradproject 6880]
  - Verdict: 2020 users found MD auto-quads workable but with no joint-aware flow and stray triangles; no 2024-2026 head-to-head test exists. [PRACTITIONER, dated; UNVERIFIED]
- **B. Flat-pattern retopo + shape transfer (keeps pattern UVs):**
  - Blender (Wulfie Reanimator): export draped + flat (Reset 2D) meshes → retopo a duplicate of the flat mesh with equal vertex counts on edges to be sewn → join the draped mesh to the flat original as a shape key → Surface Deform the retopo to the flat original at key 0 → set key to 1 → apply, merge by distance, merge seams. Grid variant: intersect a subdivided plane with the extruded flat pattern. [PRACTITIONER: Wulfie thread]
  - Maya (Émilie Boisvert): all quads, borders aligned to the original flat, equal counts on sewn borders; Transfer Attributes flat→flat (Normal, World), then 3D→flat (Position, UV space); merge; smooth 3-4 levels and transfer again for the high-poly; extrude thickness negatively. [PRACTITIONER: Boisvert part 3]
  - Same idea with Maya Quad Draw [PRACTITIONER: MD-MAG2 (Kukosh)] and in MODO [PRACTITIONER: https://3d-girls.blog.jp/archives/1065950089.html].
- **C. Auto/manual retopo + projection:**
  - ZRemesher with polygroups/guides, then Quad Draw cleanup [PRACTITIONER: https://80.lv/articles/the-punisher-clothes-production-retopology-texturing]; Quad Remesher, then manual cleanup at zippers, pleats one by one [PRACTITIONER: kimura (nqc)].
  - Instant Meshes suits static props, not detailed characters [PRACTITIONER: https://www.godhasdone.com/144]; Blender ClothRetopo wraps a Top-Ortho retopo onto the garment [PRACTITIONER: https://nivord.gumroad.com/l/ClothRetopo].
- **D. Decimation:** keeps MD UVs, unordered topology [PRACTITIONER: https://blenderartists.org/t/retopology-from-marvelous-designer-cloth-simulation/1405868]; a VRoid uniform decimated to 1/10-1/20 to stay at a few tens of thousands of polygons [PRACTITIONER: soysoftware]; NDMF Meshia Mesh Simplification in Unity targets a triangle count per rank [PRACTITIONER: https://vrnavi.jp/meshia-mesh-simplification/].
- **Rules:** quads and equal border counts on sewn edges, or seams spiral or go non-manifold; remove thickness before retopo; any topology change breaks UVs, so plan the transfer; don't decimate after weighting, keep optimized base copies. [PRACTITIONER: Boisvert part 2, 80.lv leather jacket, ZBrushCentral 214374, himawarichan27]

### 3.5 Polycount budgets
| Limit (Excellent / Good / Medium / Poor) | PC | Mobile/Quest |
|---|---|---|
| Triangles | 32k / 70k / 70k / 70k | 7.5k / 10k / 15k / 20k |
| Texture memory | 40 / 75 / 110 / 150 MB | 10 / 18 / 25 / 40 MB |
| Skinned ; basic meshes | 1/2/8/16 ; 4/8/16/24 | 1/1/2/2 ; 1/1/2/2 |
| Material slots | 4 / 8 / 16 / 32 | 1 / 1 / 2 / 4 |
| Bones | 75 / 150 / 256 / 400 | 75 / 90 / 150 / 150 |
| PhysBone components ; affected transforms | 4/8/16/32 ; 16/64/128/256 | 0/4/6/8 ; 0/16/32/64 |
| PhysBone colliders ; collision checks | 4/8/16/32 ; 32/128/256/512 | 0/4/8/16 ; 0/16/32/64 |
| Unity Cloth components ; cloth vertices | 0/1/1/1 ; 0/50/100/200 | removed |
[OFFICIAL: VRC-RANK (updated 2026-04-21), VRC-QUEST, VRC-SIZE]

- **Mobile rules:** [OFFICIAL: VRC-RANK, VRC-QUEST, VRC-SIZE]
  - Hard limits of 8 PhysBone components / 64 transforms / 16 colliders; exceeding any removes **all** PhysBones and Contacts; default Minimum Displayed Rank is Medium.
  - Quest wants 1 material, ≤1024 px textures, ~10 MB download. Every component counts, even disabled ones.
  - Download limits: PC 200 MB download / 500 MB uncompressed; Android 10 MB / 40 MB.
- **CONNECT guidance:** whole avatar ≤70k for PC Good, ≤20k for Quest; list outfit triangles as "+8,500 Triangles"; Very Poor items may still be sold (popular avatars often are Very Poor) [OFFICIAL: CN-STEP2, CN-FAQ]; don't author avatars above ~70k triangles for MD/CLO performance [OFFICIAL: CN-AVATAR].

| Observed outfit (PRACTITIONER, from product pages and posts) | Triangles | Notes |
|---|---|---|
| ThirdPenguin "Schwarz" (MD + Blender) | 30,438 | https://booth.pm/ja/items/6705601 |
| ThirdPenguin "Luftkuss" (MD, then full Blender retopo) | 93,418 | https://booth.pm/ja/items/7085270 |
| jonipon UrbanCasualSet (MD) | top 11-17k, denim 10k, sandals 5k | https://jonipo.booth.pm/items/8075991 |
| "Jelly Dress for Manuka" | 34,788 | https://booth.pm/ja/items/5606610 |
| "Marvelous Bunny" (MD use not stated) | 52,815 | 14 material slots, 9 skinned meshes, 36.1 MB textures; https://booth.pm/ja/items/6982848 |
| Blender-made, for comparison | 41,912 (~3k/part); 5-15k per part; 68,870 trimmed under 70k | note airgreen; zenn maru_vrc |

### 3.6 UVs and texture sets
- **MD UV Editor:** [OFFICIAL: MD-UV]
  - Fit UV / Fit All to 0-1 (tile padding, max 0.4), Set UV from pattern alignment.
  - UV Packing: padding in per-mille of tile (0.001-0.999), Fidelity 1-5, Fix Scale Ratio, Rotation, Advanced Placement (recommended), target tile; 2025.2 selects by same PD/layer/fabric.
- **EveryWear Material tab:** UV Packing image size 2048, seam 8 px, UV area 0-1 (single map) [OFFICIAL: CN-GAMEREADY]; the image size only matters for CONNECT upload [PRACTITIONER: cgradproject 6880].
- **Pattern UVs:** make fabric textures behave realistically and ease production [PRACTITIONER: inu-games, MD-SPOT-TIDES], but can stretch, so re-unfold where needed [PRACTITIONER: Wulfie thread / OptimoMaximo]; thickness UVs used to be unwrapped by hand, largely replaced by 2025.0 back/side UV expansion [PRACTITIONER, dated: Boisvert part 4; OFFICIAL: MD-PTHICK].
- **Texture sizes:**
  - Outfits one creator checked were mostly 4K or 2K; another used 2K/1K per object instead of one 4K atlas. [PRACTITIONER: zenn maru_vrc (nqc)]
  - To fit under a 1 GB package drop 2048 → 1024 [OFFICIAL: CN-FAQ]; Quest max 1024 [OFFICIAL: VRC-QUEST]; watch texture memory against the rank table.

### 3.7 Baking
- **MD bake** (UV Editor > Bake Textures): PNG (transparent bg) or JPEG (black bg), square output, padding 1-256 px or Infinite, tiles 0-1/selected/all, seamline normals baked in. [OFFICIAL: MD-BAKE]
- **EveryWear:** Detail Normal + AO with intensity and ray count; Flip Normal so the outward side is the pattern front before baking AO. [OFFICIAL: CN-GAMEREADY, CN-MATERIAL]
- **Substance Painter / Marmoset:** [OFFICIAL: SUB-BAKE, SUB-BLEED, MARMO]
  - Name meshes `_low`/`_high` and use Match By Mesh Name to stop a shirt bleeding into a jacket; add a cage or reduce frontal distance.
  - Marmoset: Estimate Offset cage, Ignore Back Faces, MikkTSpace, 256 samples (medium) or 512+. Substance defaults: output 2048, anti-aliasing None.
- **Practitioner bake notes:**
  - Bake AO in a separate project [PRACTITIONER: ameli3]; Unity/Blender/Maya use OpenGL normals (Y+), 3ds Max/Unreal use DirectX (Y-), and hard edges go on UV seams [PRACTITIONER: https://yujungtong.com/3d-normal-map-baking-guide/].
  - Fill Texture Seams ~4 mm, UV padding 0.01 [OFFICIAL: SANSAR]; cut baked detail by ~30-40 % for a stylized read [PRACTITIONER: 80.lv kimono]; fabric weave via lilToon "Normal 2nd" with a 512 px tile at tiling 5.0 [PRACTITIONER: airgreen (nqc)].

### 3.8 Seams, normals, backfaces, inner faces
- **Inside MD:** [OFFICIAL: MD-PTHICK, CN-GARMENT, CN-TIPS, CN-CHECK]
  - Front/Back/Seam face toggles per pattern; Masking Brush hides unseen polygons (pocket linings, under-layers).
  - Auto Seal caps hems/cuffs (Disc mode = 3 points, or 3D-pen mode) and auto-masks the hidden inside (visible only in Thick view with Back Face on); alternative: cap tight openings with Backward thickness (no internal faces, flatter AO).
  - Checklist: no flipped mesh, Seam Face off, no see-through from any angle.
- **Practitioners:** linings by duplicating the shell, flipping normals and bridging [PRACTITIONER: bd_publishing]; reverse flipped shells after import [PRACTITIONER: Boisvert part 3]; slide seam vertices with "Correct UVs" before merge-by-distance so UVs don't distort [PRACTITIONER: Wulfie thread].

## 4. Rigging, shape keys, physics, Modular Avatar, VRM
### 4.1 Option A: rig inside MD with EveryWear
- **Preconditions:** avatar with joints + fitting suit, exactly one avatar in the project [OFFICIAL: CN-START, CN-GARMENT]; any re-simulation wipes the rigging, so rig the final design only; the 2024 beta's FBX looked irregular in Blender [PRACTITIONER: cgradproject 6880].
- **Transfer Weights:** All/Selected Patterns; Target Joint excludes a joint's weights; Switch to Bind Pose before rigging; Max Influence Joints: leave at the avatar's value (MD's Unreal case used 8; keep 4 for Unity/VRChat). [OFFICIAL: CN-GARMENT, MD-UE; UNVERIFIED: the 4 follows Unity's default]
- **Template (2026.0 beta)** for skirts, capes, coat hems, wide sleeves, ties, ribbons: run Transfer Weights first → Template Type → skirt rib count / joint count per rib / fitting strength → "Create Joints on Selected Patterns" → Apply → Proceed; the generated joints become PhysBone chains. [OFFICIAL: CN-GARMENT, MD-NEWS-VRC]
- **Brushes:** [OFFICIAL: CN-GARMENT, CN-GAMEREADY, CN-TIPS]
  - Weight Add/Subtract/Smooth (single or multiple joints); Ctrl+click select joint, Alt+click lock, Ctrl+Shift+click Full Smooth, Shift+click vertex = Hammering (kills armpit/sleeve/hem spikes), Copy Symmetric Weights; Sculpt Grab/Smooth/Fix Intersection.
  - Test with a .mtn skinning-test motion on collar, armpit, skirt, wrist/ankle, elbow/knee.
- **2026.0 extras:** anti-clipping blendshapes, toon materials, FBX "General" export; official 2-part tutorial (Lucy avatar → Unity → PhysBones → upload); Lucy is a free avatar + Unity package. [OFFICIAL: YT-EW1, YT-EW2, CN-EXPORT, MD-NEWS-LUCY]
- **Scope:** docs centre on CONNECT avatars (Lucy, inZOI), so creators targeting third-party BOOTH avatars mostly rig in Blender. [UNVERIFIED inference]

### 4.2 Option B: weight transfer in Blender
- **Data Transfer modifier:** [OFFICIAL: BL-DT, BL-API; PRACTITIONER: https://note.com/nek_12/n/n600006a8138f, https://signyamo.blog/blender3-3_costume_weight/]
  - Source = body; Vertex Data > Vertex Groups; mapping Nearest Face Interpolated (or Projected Face Interpolated); Layer Selection All Layers or Deform Pose Bones → Layer Mapping By Name.
  - Click **Generate Data Layers** (not automatic); untick Object Transform only if the meshes don't overlap; place it **above** the Armature modifier and apply in rest pose; API defaults: mapping NEAREST, max_distance 1.0 with the limit off.
- **Transfer Weights operator** copies only the active group by default; set source "All Layers" + destination "By Name"; changing Adjust Last Operation later re-runs it and wipes manual edits. [OFFICIAL: BL-WP]
- **Robust Weight Transfer (RWT):** GPL-3.0, v1.1.9 (2026-03-27), Blender 3.1+, sidebar "SENT" tab, based on SIGGRAPH Asia 2023 "Robust Skin Weights Transfer via Weight Inpainting". [OFFICIAL: RWT-SRC, RWT-REL]
  - Defaults: Max Distance 0.05 m, Max Normal Difference 30°, Flip Vertex Normal on, Inpaint Mode Point, Group Type Deform Pose Bones, Use Deformed Source/Target + Shape Key Mix on.
  - Smoothing off (factor 0.2, repeat 4); Limit Groups per Vertex on at 4 ("For VRChat/Unity keep it at 4"); Dilation 4; inpaint mask group with Invert; Visualize Rejected Weights (pink "RBT Matched" layer).
- **RWT author tips:** raise Max Distance 0.05 → 0.08 to match more and inpaint less; lower the normal limit 30 → 15° for a smoother chest; check distance with Fatten in Edit Mode; a loose part with all weights rejected → separate it, Data Transfer, re-join. [OFFICIAL: RWT-TUT; PRACTITIONER: nakro translation]
- **RWT setup:** [PRACTITIONER: https://signyamo.blog/b4-5r_robust-wt/, maruchikyu, kxn4t 2025-01; OFFICIAL: RWT-FORK]
  - Install Dependencies, then restart; parent with Ctrl+P "With Empty Groups"; mismatched bone names (even a half-width space) are the main cause of failure; wouldn't install on Blender 5.1 so that author used 5.0; a protoco-jp fork targets 5.2+.
  - PhysBone parts (skirt, ribbons): zero their weights or mask them with Invert during RWT, then weight to their own chains.
- **Other weighting tips:**
  - After an MD re-sim, earlier Blender weight fixes are lost, so re-transfer from the last corrected version. [PRACTITIONER: soysoftware]
  - Weight a very low-poly proxy skirt, transfer to the real skirt, then Normalize/Clean/Limit 4 [PRACTITIONER: ameli3]; skirt: Hips on the back, UpperLeg on front/sides [PRACTITIONER: https://vtuber-hudan.hatenablog.com/entry/blender_Original3]; pleated skirt 9 joints for 18 pleats [PRACTITIONER: kimura].
  - Finish modifiers before transfer; if bone-heat fails, merge by distance (0.0002-0.0005 m) or scale the object 10x temporarily; enable FBX Units Scale on export. [PRACTITIONER: himawarichan27]
  - CC3 tight clothes broke at shoulders/groin; fixed by separating matching body faces + Solidify 1 mm. [PRACTITIONER: https://www.godhasdone.com/88]
- **Cleanup:** Limit Total default 4; Clean default 0.0 (no source found for the popular "0.01"); Normalize All; Unity Skin Weights "Standard (4 Bones)"; an aggressive style uses Clean < 0.25, Limit Total 2, Quantize 4. [OFFICIAL: BL-API, UNITY-RIG; PRACTITIONER: https://signyamo.blog/blender3-1_weight_clean/]
- **Surface/Mesh Deform:** Surface Deform requires no edges with >2 faces, no concave faces, no doubles (falloff 4); Mesh Deform needs a closed cage (precision 5). Use them for fitting and shape transfer; VRChat still needs bone weights. [OFFICIAL: BL-SDEF, BL-MDEF]

### 4.3 Shape keys and body morphs
- **Built-ins:** modifier "Save as Shape Key" / "Apply as Shape Key"; "New from Objects" needs identical topology; `shape_key_transfer`; Data Transfer has no shape-key data type. [OFFICIAL: BL-MOD, BL-SK, BL-API]
- **Different vertex counts:** Surface Deform the outfit to the body → set the body key to 1 → "Save as Shape Key" → rename to exactly the body key's name. [PRACTITIONER confirms the approach: himawarichan27; exact steps UNVERIFIED]
- **Add-ons:** Mio3 Shape Keys Ver3 (smart mapping between different topologies, apply modifiers keeping keys) [OFFICIAL: MIO3-SK]; Mio3 Shrink Tools (body "shrink" keys) [OFFICIAL: MIO3-SHRINK]; SKkeeper 1.8.2 (fails with Decimate/Weld) [OFFICIAL: SKKEEPER].
- **Practitioners:**
  - Apply the body's Breast_flat or the chest pokes through, and widen renderer Bounds when using keys. [PRACTITIONER: https://zenn.dev/herman/scraps/9bd03fee07afc2]
  - ~20 "Shrink" keys collapse hidden body, but vertices move rather than vanish, so watch for clustering. [PRACTITIONER: https://note.com/kuruyanobu/n/ne252b1430080]
  - Hand-make a matching garment key when a body key pokes through [PRACTITIONER: https://signyamo.blog/b4-0_body-shape/]; copy chest weights from the body with Data Transfer, set "big breasts" to 1 before fitting, bone names are case-sensitive [PRACTITIONER: dcinside VR 1007242].

### 4.4 Penetration fixes in Unity
- **Modular Avatar:** [OFFICIAL: MA-BSYNC, MA-SHAPE, MA-CUT; PRACTITIONER: kxn4t 2026-01-26, maruchikyu, https://note.com/lawdamassy_xi/n/na51376fbd9c9]
  - Blendshape Sync: outfit key follows body key; names should match (red = unmatched); remap curve 1.18.0; syncs animator-driven values only.
  - Shape Changer: Delete removes polygons a key moves = real triangle savings for hidden body; Set mode; lower Threshold catches more vertices; per-variant sets (e.g. long vs rolled sleeves).
  - Mesh Cutter: by Mask/Axis/Bone/Blendshape/UV Tile; always-on deletes, toggled only hides.
- **Avatar Optimizer (AAO) v1.9.20:** Remove Mesh By BlendShape (tolerance 0.001 by default; raise to remove more), Remove Mesh By Box / By Mask / By UV Tile, Merge Skinned Mesh, Trace and Optimize. [OFFICIAL: AAO-RMBS, AAO-BOX, AAO-MERGE]
- **Chest clipping in motion:** remove the outfit's chest PhysBone, set the avatar chest PhysBone Multi-Child Type to First, put the outfit's breast bones under the avatar's chest bones. [PRACTITIONER: https://note.com/doritos20/n/nd457eae226f3]
- **Delivery checks:** delete hidden body parts and inner faces; test arms, chest and thighs across poses and body types [OFFICIAL: CN-STEP2, CN-STEP3]; some sellers state "no penetration guarantee without avatar-side adjustment" [PRACTITIONER: jonipon].

### 4.5 Secondary motion: PhysBones, Cloth
- **PhysBones (page updated 2026-08-27):** [OFFICIAL: VRC-PB, VRC-WL; Magica: UNVERIFIED, inferred from omission]
  - Simplified (stable) vs Advanced (adds Momentum, Stiffness); Pull, Spring, Gravity, Gravity Falloff (0.5-0.8 for hair modelled sticking out), Immobile; limits Angle/Hinge/Polar (cheaper than colliders; Polar costly, more than ~64 risky); Radius in metres; Stretch & Squish; Endpoint Position for single bones; Multi-Child Ignore by default.
  - Rules: no humanoid bone as root, root may rotate not translate, no Constraint on the same object, ≤256 transforms per component (split above ~128), ≤4 global colliders. Dynamic Bones auto-convert; custom scripts such as Magica Cloth aren't on the allowlist.

| Starting values (Simplified; signyamo, 2022) | Pull | Spring | Immobile | Angle | Radius |
|---|---|---|---|---|---|
| Skirt | 0.1 | 0.2 | 0.75 | 90 | 0.015 |
| Hair | 0.5 | 0.8 | 0.75 | 90 | 0.015 |
| Tail | 0.2 | 0.5 | 0.1 | 135 | - |
| Chest | 0.3 | 0.85 | 0.7 | 60 | 0.04 |
[PRACTITIONER: https://signyamo.blog/vrch_physbone_set/]

- **Skirt setup:**
  - One PhysBone per chain parent; 12 chains cut to 8; leg colliders on empties under the leg bones; offset chains half a face off the symmetry axis; try Multi-Child Ignore → Average → First. [PRACTITIONER: https://signyamo.blog/phys-bone_skirt/, https://signyamo.blog/phys-bone_component/]
  - Alternative: 14 bones around the circumference (wide gaps clip); curves Immobile 1 → 0.5 quadratic, Max Angle 1 → 0.7, Radius 0.4 → 1 linear. [PRACTITIONER: zenn maru_vrc]
  - Values differ per avatar (Pull/Spring/Gravity 0.615/0.3/-0.04 vs 0.703/0.233/-0.04); colliders on Hips (tail) and Chest (tie); test in VRChat itself. [PRACTITIONER: maruchikyu]
- **Unity Cloth:** PC only; ranks allow 1 component / 200 cloth vertices at Poor, and VRChat suggests Cloth only on meshes under ~200 vertices [OFFICIAL: VRC-RANK, VRC-OPT]; one BOOTH product uses Cloth for an apron and warns it doesn't sync between players [PRACTITIONER: Luftkuss page].

### 4.6 Modular Avatar ("MA対応") outfit structure (MA 1.18.7, 2026-09)
- **Setup Outfit:** right-click > [ModularAvatar] Setup Outfit adds Merge Armature; bones matched by name after stripping prefix/suffix, unmatched bones become children; Avoid Name Collisions; position lock Base→Target recommended; PhysBone/Contact targets rewritten. [OFFICIAL: MA-CLOTH, MA-MERGE]
- **Seller rules:** [OFFICIAL: MA-SELLER, MA-OUTFITROOT, MA-MESHSET, MA-CHANGELOG]
  - Hierarchy OutfitRoot > Armature > Hips; one prefix/suffix on every merged bone (case-sensitive); positions must match, rotations need not; rename the outfit armature to avoid ".1"; PhysBones only on bones not in the base avatar.
  - Run Setup Outfit before shipping; Mesh Settings sets probe anchor and bounds; 1.18.0 Outfit Root tools: adjust bone names, reset position, match Scale Adjusters.
- **Blender prep:**
  - Rename outfit bones to the avatar's names (Merge Armatures Tool on BOOTH auto-maps using MA's dictionary), or split outfit-only bones off and join them into the avatar armature. [OFFICIAL: MAT-BOOTH; PRACTITIONER: shimenin, nek12]
  - kxn4t sequence: scale/align at shoulders + apply transforms → fit in Pose Mode, apply Armature, apply as rest pose → RWT → Unity MA Setup Outfit → copy VRC components (CopyComponentsByRegex) → test with Gesture Manager; ~1 h when easy, up to ~1 week. [PRACTITIONER: kxn4t 2025-01]

### 4.7 VRM route
- MD 2026.0 exports VRM if the joint root is a single hierarchy and the rig is humanoid; no practitioner has tested it yet. [OFFICIAL: MD-VRM]
- VRM Add-on for Blender 4.7.2 (Blender 2.93-5.2): VRM 1.0 exports only 4 weights/vertex unless "Export All Bone Influences"; MToon via the material toggle (sample: Shading Toony 1, Shift 0, World outline 0.03); View Transform Standard. [OFFICIAL: VRMADDON]
- **Spring bones:** 1.0 per joint (hitRadius, stiffness, gravityPower, gravityDir, dragForce 0-1; sphere/capsule colliders); 0.x per bone group; VRM0 adds a 7 cm tail, VRM1 doesn't [OFFICIAL: VRM-SPEC, VRM-DEV]. UniVRM: Force T-Pose / Pose Freeze, FBX BlendShape Normals None [OFFICIAL: UNIVRM]; swap Principled BSDF for MToon, then fine-tune in Unity [PRACTITIONER: soysoftware].

### 4.8 Blender to Unity FBX
- **Exporter defaults (io_scene_fbx 5.15.0):** Apply Scalings "All Local", Forward -Z / Up Y, Apply Modifiers on (prevents shape-key export), Add Leaf Bones on, Only Deform Bones off. [OFFICIAL: BL-FBXSRC]
- **VRChat consensus:** [PRACTITIONER: https://note.com/4ozef/n/n7ed6da401f72, https://note.com/kikjin/n/n66595f364918, https://qiita.com/called_D/items/40590218b6a79a4aa574; SNIPPET: 100x rationale]
  - Apply Scalings "FBX All" ("All Local" leaves a 100 scale in Unity that throws PhysBone radii and outlines off), Add Leaf Bones off, Apply Modifiers off, no animation bake, export Armature + Mesh, or simply copy the base avatar's settings.
  - Variant: FBX All + Forward -Y / Up Z + Unity "Bake Axis Conversion" = no 100x and no -90° rotation.
- **Unity import:** **Read/Write on** (else Very Poor and the SDK blocks upload); Blend Shape Normals None, or Calculate if you made keys; clothes merged via MA may use Rig "Generic"; Unity 2022.3.22f1. [OFFICIAL: UNITY-FBX, VRC-RANK, VRC-UNITYVER; PRACTITIONER: kikjin, https://signyamo.blog/unity_fbx_model_inspector/]

## 5. Creator workflow, BOOTH delivery, common mistakes
### 5.1 Reference pipeline [UNVERIFIED: synthesis; each step is sourced above]
1. Blender: strip the avatar (no hair/sway bones, shape keys baked to the target body, materials cleaned); set A-pose, apply as rest pose; export FBX (body + armature) at a known unit, stock clothes as OBJ.
2. MD: import as Avatar with auto arrangement points + fitting suit; check height; import stock clothes as frozen Trims.
3. Draft at PD 20 with Strengthen, Solidify/Freeze, pins and tacks, keeping layer order; lock silhouette and primary/secondary folds at PD 10; finish at PD 5; preview with the Toon shader.
4. Branch: EveryWear (Optimize, Seal, Mask, rig, skirt template, bake, FBX), or export Thin + Unweld + Unified UV + a flat copy → retopo → high-to-low bake.
5. Blender: RWT with a PhysBone mask; skirt bone chains; shape keys matching the avatar's; Limit Total 4; FBX out (FBX All, no leaf bones, modifiers off).
6. Unity: Read/Write on, MA Setup Outfit, Blendshape Sync, Shape Changer delete, PhysBones, lilToon; test in VRChat across poses and avatars; package with dependencies; list compatible avatars and triangle count.

### 5.2 BOOTH / CONNECT delivery conventions [PRACTITIONER: BOOTH pages in 3.5; OFFICIAL: CN-STEP1, CN-STEP2, CN-STEP3, CN-UPLOAD, CN-VRCGUIDE]
- **What ships:** unitypackage with prefab, FBX, textures, materials and PSDs; per-avatar folder or prefab; MA prefab (sometimes beside a non-MA prefab); README/PDF; VN3 license (JP/EN/KO/ZH); required versions stated (e.g. MA ≥1.12.5, lilToon ≥1.10.3 for Luftkuss).
- **Pricing/scope:** ¥500-1,400 per avatar or a ¥1,800-2,200 set; a few sellers sell only the .zprj (¥500), with no avatar and no retopologized model.
- **Per-avatar notes:** bust keys per avatar (Breast_big 100, Manuka needs Breast_big_PLUS, some avatars need a separate mesh); penetration disclaimers. Common terms: avatar not included, no refunds, no redistribution.
- **CONNECT Gamewear rules (official):**
  - Package: .unitypackage or .zip ≤1 GB (≤500 MB recommended), tick "Include dependencies", don't bundle the VRChat SDK or MA.
  - Listing must state compatible avatar(s), triangle count, material count/shader (lilToon, Poiyomi), PhysBone usage and Quest details; thumbnail 900x1200 (3:4).
  - Recommended setup: VCC + Unity 2022.3.22f1 + VRChat SDK ≥3.9.0 + lilToon + MA; CONNECT VRChat files are built for the Windows (PC) platform only.
  - Checklist: no console errors or missing references, PhysBones work in-game, no penetration across poses, check from other users' view (mirror or friend).

### 5.3 Process lessons from creators
- First MD outfit 2-3 days, next character ~1 day; scratch modelling would have been ~50x the effort [PRACTITIONER: soysoftware]. Finalize mesh and rig before UVs/texturing, because motion fixes force re-unwrapping; design the model "to move" [PRACTITIONER: signyamo vrc_costume_miss].
- Collect a full-body tester shot per avatar; launch sales ¥1,000 → ¥700 and ¥2,200 → ¥1,800; support 8+ avatars at launch, have a clear concept, time releases (Friday nights, paydays). [PRACTITIONER: maruchikyu; zenn maru_vrc season 2 (nqc)]
- MD path in practice: MD base → polygon reduction + VRChat fixes → shape keys ("mundane but crucial") → accessories. [PRACTITIONER: https://note.com/jonipon/n/ne6d68a34d4f7]
- Korean VRChat outfit courses and commissions found were Blender-only; MD appears mainly in AAA game-character curricula (MD → ZBrush → Maya/Max low-poly → Marmoset/Substance bake). [PRACTITIONER: Coloso, CGENTRY curricula; UNVERIFIED: generalization]

### 5.4 Common mistakes and fixes
| Symptom | Cause | Fix | Label |
|---|---|---|---|
| "Arrangement Points were not fitted…" | Not in A/T pose; hair or sway bones | A-pose, remove hair/bones, Initialize Arrangement, Fit to Avatar | OFFICIAL + PRACTITIONER |
| Avatar tiny or huge, garment won't drape | Unit mismatch (OBJ has no units) | FBX/VRM with Auto Scale, or match units; check height | OFFICIAL + PRACTITIONER |
| Avatar "melts" | Imported as Trim/Props | Object Type = Avatar | PRACTITIONER |
| Auto Fitting errors | No fitting suit, or garment never simulated | Create a fitting suit; simulate first | OFFICIAL |
| Too many realistic, noisy wrinkles | Soft preset, low PD everywhere, gravity sag | Stiffer preset, staged PD, pins/Strengthen, zero gravity, Steam, sculpt out tertiary folds | PRACTITIONER |
| Shoulder or collar breaks after rigging | Drafted in T-pose; collar topology | Drape in A-pose; 2-3 internal lines with fold angles near the collar seam; EveryWear collar recipe | PRACTITIONER + OFFICIAL |
| Layers explode or stay unstable | Collision thickness <2.5 mm; unequal Pressure | ≥2.5 mm; Pressure only on layer clones, opposite values; freeze inner layers | OFFICIAL |
| Small patterns vanish, messy topology after optimization | Tiny pieces, cut-outs | Merge small patterns first; textures for tears; delete hidden pleat underlaps | OFFICIAL |
| Pleats clip | Overlapping pleats | Seam Taping on the hem (raise bending gradually); delete hidden parts | OFFICIAL |
| Inside of sleeves/hem visible | Single-sided cloth | Auto Seal or Backward-thickness capping; Back Face on where needed | OFFICIAL |
| Rigging lost | Simulated after rigging | Rig last; re-transfer from the corrected version | OFFICIAL + PRACTITIONER |
| EveryWear export blocked | No joints, unrigged patterns, UVs outside 0-1, no normal map | Fix each requirement | OFFICIAL |
| Spiral or non-manifold seams after retopo | Thickness left on; unequal border counts; non-quads | Remove thickness; match edge counts; all quads | PRACTITIONER |
| Weights fail or spike | Bone names differ (case, half-width space); dirty transforms | Rename; apply transforms; RWT; Hammer/Smooth | PRACTITIONER |
| Skirt follows legs, not PhysBones | Body weights on skirt vertices | Mask skirt in RWT (Invert), weight to its own chain | PRACTITIONER |
| Shape keys missing in Unity | Apply Modifiers on at FBX export | Turn it off | OFFICIAL + PRACTITIONER |
| 100x scale / broken PhysBone radius | Apply Scalings "All Local" | "FBX All" (or the Bake Axis Conversion variant) | PRACTITIONER |
| Very Poor or upload blocked | Read/Write off, or >70k triangles | Read/Write on; Shape Changer/AAO deletes; decimate/retopo | OFFICIAL |
| Pink or white materials | Shader or material missing | Install lilToon/Poiyomi before import; reassign the material | OFFICIAL |
| PhysBone transform error / end bone fails | Too many transforms; branched end | Ignore Transforms; Endpoint Position | OFFICIAL |
| Missing shaders in the package | "Include dependencies" unticked | Tick it | OFFICIAL |
| Weights break after decimation | Decimated after weighting | Decimate before weighting; keep base copies | PRACTITIONER |

## 6. Conflicts, gaps, open questions
- **Conflicts:**
  - Collision thickness default (manual 1.5 mm/side = 3 mm vs Field Guide / EveryWear / MD-UE 2.5 mm); rendering thickness default (manual 0.5 mm vs Field Guide 0). Read the field in your build.
  - GPU vs CPU accuracy (2024 Field Guide vs 2024.2 notes). Pins: realistic-workflow authors avoid forced folds, stylized authors force them; both fit their own look.
  - godhasdone "fold strength 53" exceeds the documented 0-20 range (another field or a typo).
- **Gaps:**
  - No numeric anime-tuned fabric presets (bending, buckling, stretch, density); no 2024-2026 head-to-head of MD auto-retopo vs ZRemesher/Quad Remesher; no MD-specific Quest workflow.
  - No practitioner reports yet on MD 2026 direct VRM export or EveryWear 2026 skirt templates on third-party avatars; no practitioner PhysBone values for ribbons or coat tails; no texel-density figures for MD-made outfits; KiseteNe/MochiFitter kisekae tools not verified.
- **Unreachable sources:** Naver blogs, arca.live, Reddit and Polycount (Cloudflare), YouTube transcripts; two deleted Japanese MD→Blender notes (kazunoko, kyo2000) survive only as snippets.

## Sources
**MD Help Center (OFFICIAL, read in full 2026-10-06).** URL = `https://support.marvelousdesigner.com/hc/en-us/articles/<id>`.
- Release notes: MD-NF2024 47358170563481 · MD-NF2025 47358120307353 · MD-NF2026.0 55837641308313 · MD-NF2026.1 59743730927129
- Import/units: MD-OWN 47358210334745 (own avatar) · MD-FBX 47358232885017 · MD-OBJ 47358223288601 · MD-GLTF 55686813557913 · MD-VRM 55686146760089 · MD-SCALE 47358293035289 · MD-ACC 47358145246361 (Register Accessory/units)
- Avatar/arrangement: MD-AVED 47358128221337 (Avatar Editor 2025.0) · MD-ADDAP 47358324263705 · MD-APPROP 47358278939417 · MD-ARRANGE 47358262924185 · MD-BVFIT 47358360672025
- Fitting: MD-FSIMPORT 47358401201433 · MD-AUTOFIT 47358335130649 · MD-CONVERT 47358210639897 · MD-IK 47358133151385 · MD-AVMENU 47358360352153 · MD-SKIN 47358339835929 · MD-AVPROP 47358263976729 · MD-FITMAPS 47358286228505
- Pose/morph: MD-BSA 55654243482649 (Blend Shape Avatar) · MD-MORPH 47358451017369 · MD-AVTMORPH 47358431264537 · MD-ANIMIMP 47358364600601 · MD-ANIMTIPS 47358255571609
- Simulation/folds: MD-PD 47358268602777 · MD-SIMPROP 47358125463321 · MD-STR 47358253657497 · MD-SOLID 47358310357529 · MD-FREEZE 47358315135897 · MD-FOLDPAT 47358354961049 · MD-FOLDSEAM 47358411649305 · MD-VARFOLD 59783425428121
- Pinching/tools: MD-PINCH 47358163705369 · MD-BPINCH 59781111736345 · MD-PSO 59782132043289 · MD-SCULPT 47358157142297 · MD-TACK 47358249329305 · MD-ELASTIC 47358239485593 · MD-STEAM 47358436596633
- Fabric/thickness: MD-BEND 47358432358809 · MD-BUCKR 47358420908313 · MD-BUCKS 47358443144985 · MD-STRETCH 47358420149017 · MD-DAMP 47358433418905 · MD-PHYSDET 47358427696025 · MD-RTHICK 47358450148761 · MD-CTHICK 47358430412441 · MD-PTHICK 47358238232985 (pattern thickness/geometry) · MD-TOON 55654577679129
- Export: MD-MERGE 47358323609369 · MD-PRESET 48920133557145 · MD-GOZ 47358410612377 · MD-UE 47358145573401 (MD + Unreal tips)
- Retopo/UV: MD-QUADTRI 47358367597081 · MD-REMESH 47358347315481 · MD-RETOPO514 47358258770073 · MD-RETOPO 47358214227353 · MD-RETOPO12 47358176294809 · MD-UV 47358235084313 · MD-BAKE 47358222133657

**MD PDFs, spotlights, news, video, note.**
- PDFs (OFFICIAL): MD-FG2024 = Creator's Field Guide 2024 https://s3.marvelousdesigner.com/newmdweb/case/20240626/MD+User+Guide+2024.pdf · MD-MAG2 = MD magazine 2nd ed. https://s3.marvelousdesigner.com/mdweb/magazine/0780-MD_2nd_edition-Digital-60-v2pp.pdf
- User spotlights (PRACTITIONER, vendor-hosted; prefix https://www.marvelousdesigner.com/learn/userspotlight/post/): MD-SPOT-YM 909ee3d406ce44c9802e41562415ab25 and b16c7780fc0f416caddd4a95f5df96f9 · MD-SPOT-TIDES 9aba618a803e4e5eb7adb3f7ac375ee9 · MD-SPOT-WAND 62d7c6e20b5f439fade6598fd25b1036
- News (OFFICIAL): MD-NEWS-VRC https://www.marvelousdesigner.com/support/news/view/b43d71d4ad08419d8f3cff28b8dbd2bc · MD-NEWS-LUCY https://www.marvelousdesigner.com/ko/support/news/view/a5c83c3dd6614c91a4262fa78e1fbe47
- Videos (OFFICIAL): YT-AP https://www.youtube.com/watch?v=ftml9Wqdv5s · YT-AFTIPS https://www.youtube.com/watch?v=OeoQ0UoC6AY · YT-EW1 https://youtu.be/IhUF-tbD88c · YT-EW2 https://youtu.be/Ebqggae2mn0 · EveryWear→VRChat (MD 2024) https://www.youtube.com/watch?v=rxmeAQGLAcU
- MD Japan note (OFFICIAL): MDJ-VRC https://note.com/clo_md_japan/n/n919ce239f960 · MDJ-TOON .../n6b29a974f6db · MDJ-2026.1 .../ne18866eaf75c · MDJ-KIMONO .../n52563cc6103a

**CLO CONNECT / EveryWear (OFFICIAL).** URL = `https://support-connect.clo-set.com/hc/en-us/articles/<id>`.
- EveryWear: CN-WHAT 45304312078873 · CN-START 45304285349273 · CN-GARMENT 45304301912857 (optimization, Auto Seal, rigging, template, brushes) · CN-MATERIAL 45304302920217
- EveryWear export: CN-EXPORT 51922118774425 · CN-EXPORTWARN 45304279620121 · CN-FBXEXP 51676653567129
- Garment prep: CN-CLOTHING 51485076667417 · CN-GAMEREADY 51485211774105 · CN-TIPS 51485404185497 (14 cases) · CN-CHECK 51485277455385
- Avatars/poses: CN-AVATAR 45304313038233 · CN-BLENDER 45304268333337 · CN-POSE 45304284297881
- VRChat: CN-VRCGUIDE 53059169807513 · CN-STEP1 53362556786329 · CN-STEP2 53362592443289 · CN-STEP3 53362625900057 · CN-FAQ 53362649308953 · CN-UPLOAD 54709436383641

**Engine, rigging and tool docs (OFFICIAL).**
- VRChat (prefix https://creators.vrchat.com/):
  - VRC-RANK avatars/avatar-performance-ranking-system/ · VRC-PB common-components/physbones/ · VRC-OPT avatars/avatar-optimizing-tips/
  - VRC-QUEST platforms/android/quest-content-optimization/ (also /quest-content-limitations/) · VRC-WL avatars/whitelisted-avatar-components/whitelisted-avatar-components · VRC-SIZE avatars/avatar-size-limits · VRC-UNITYVER sdk/upgrade/current-unity-version/
- Modular Avatar (prefix https://modular-avatar.nadena.dev/docs/):
  - MA-CLOTH tutorials/clothing · MA-MERGE reference/merge-armature · MA-SELLER distributing-prefabs/for-outfit-creators · MA-OUTFITROOT reference/outfit-root · MA-MESHSET reference/mesh-settings
  - MA-BSYNC reference/blendshape-sync · MA-SHAPE reference/reaction/shape-changer · MA-CUT reference/reaction/mesh-cutter · MA-CHANGELOG changelog
- Avatar Optimizer (prefix https://vpm.anatawa12.com/avatar-optimizer/en/docs/reference/): AAO-RMBS remove-mesh-by-blendshape · AAO-BOX remove-mesh-by-box · AAO-MERGE merge-skinned-mesh
- Blender:
  - Manual (prefix https://docs.blender.org/manual/en/latest/): BL-DT modeling/modifiers/modify/data_transfer.html · BL-WP sculpt_paint/weight_paint/editing.html · BL-SDEF modeling/modifiers/deform/surface_deform.html · BL-MDEF modeling/modifiers/deform/mesh_deform.html · BL-MOD modeling/modifiers/introduction.html · BL-SK animation/shape_keys/shape_keys_panel.html
  - BL-API https://docs.blender.org/api/current/bpy.ops.object.html (+ bpy.types.DataTransferModifier.html) · BL-FBXSRC https://projects.blender.org/blender/blender/raw/branch/main/scripts/addons_core/io_scene_fbx/__init__.py
- Unity: UNITY-FBX https://docs.unity3d.com/2022.3/Documentation/Manual/FBXImporter-Model.html · UNITY-RIG .../FBXImporter-Rig.html
- Robust Weight Transfer: RWT-SRC https://github.com/sentfromspacevr/robust-weight-transfer (README + __init__.py v1.1.9) · RWT-REL .../releases · RWT-TUT https://jinxxy.com/SentFromSpaceVR/robust-weight-transfer · RWT-FORK https://github.com/protoco-jp/robust-weight-transfer
- Other add-ons: MIO3-SK https://github.com/mio3io/mio3_shape_keys_ver3 · MIO3-SHRINK https://github.com/mio3io/mio3_shrink_tools · SKKEEPER https://extensions.blender.org/add-ons/shapekey-keeper/ · MAT-BOOTH https://booth.pm/ja/items/6551022
- VRM: VRMADDON https://vrm-addon-for-blender.info/en-us/ · VRM-SPEC https://github.com/vrm-c/vrm-specification · VRM-DEV https://vrm.dev/en/vrm1/springbone/ · UNIVRM https://vrm.dev/en/univrm/export/univrm_export/
- ZBrush (Maxon; prefix https://help.maxon.net/zbr/en-us/): ZB-ZREM ZRemesher · ZB-DETAIL transferring detail · ZB-POLISH Polish by Features · ZB-CLAY Clay Polish · ZB-PANEL Panel Loops
- Baking: SUB-BAKE https://experienceleague.adobe.com/en/docs/substance-3d/bakers/bakers-settings/common-parameters · SUB-BLEED https://experienceleague.adobe.com/en/docs/substance-3d/bakers/common-issues/mesh-parts-bleed-between-each-other · MARMO https://marmoset.co/posts/toolbag-baking-tutorial/
- Other platforms: SANSAR (OFFICIAL, Sansar) https://docs.sansar.com/latest/creating-in-sansar/marvelous-designer-info/marvelous-import-export · IMVU-DOC (OFFICIAL, IMVU) https://create.imvu.com/articles/studio/imvu-studio-meshing-avatar-clothing-4-marvelous-designer-uvs-finalizing-and-export/

**Practitioner short names (PRACTITIONER).**
- KATS-IMVU https://www.katsbits.com/codex/marvelous-designer-imvu/ · SIGG-PIXEL (MD staff) https://blog.siggraph.org/2022/07/creating-stylized-garments-for-pixel-with-marvelous-designer.html/
- Japanese (MD-centred):
  - kimura https://note.com/kimura_motoharu/n/n5eb5e68c070a · zenn mz https://zenn.dev/mz/scraps/80762a31d423c2 · soysoftware https://soysoftware.sakura.ne.jp/archives/3276
  - cgradproject https://www.cgradproject.com/archives/6880 (and /6811) · monolithsoft https://www.monolithsoft.co.jp/techblog/articles/000597.html · yukyu https://yukyu.net/posts/2025-12-22
  - bd_publishing https://note.com/bd_publishing/n/n8679b8e4552d · ameli3 https://note.com/ameli3/n/n70b6b61fc68a · CGWORLD 2026 https://cgworld.jp/regular/202605-cgw330-tr09.html
  - jonipon https://jonipo.booth.pm/items/8075991 · Luftkuss page https://booth.pm/ja/items/7085270 · pochimemo https://t05010.wixsite.com/pochimemo/post/avatorimp
  - kazunoko (deleted) https://note.com/kazunoko_1018/n/n9b6b753aac4d · kyo2000 (deleted) https://note.com/kyo2000/n/n420747ced58f · ultra-noob (unreachable) https://www.ultra-noob.com/blog/2023/9/
- Japanese (Blender/Unity side):
  - kxn4t https://kxn4t.hatenablog.com/entry/2025/01/11/152921 (2025-01; also /2025/12/07/172555, /2026/01/26/163232) · signyamo https://signyamo.blog/ (b4-5_vrc-costume, vrc_costume_miss, vrch_physbone_set, phys-bone_skirt)
  - maruchikyu https://note.com/maruchikyu_vrc/n/nb0e385624067 · zenn maru_vrc https://zenn.dev/maru_vrc/scraps/797d827dcbfa32 (and /3362328b46de05) · nakro https://note.com/nakro/n/n38457cb23f7f
  - nek12 https://note.com/nek_12/n/n600006a8138f · shimenin https://note.com/shimenin/n/n3e683bebc6ac · kikjin https://note.com/kikjin/n/n66595f364918 · airgreen https://note.com/airgreen/n/nc3668f248d7b
  - herman https://zenn.dev/herman/scraps/9bd03fee07afc2 · himawarichan27 https://zenn.dev/himawarichan27/scraps/febe31b4744f24
- Korean: godhasdone (캐공방TV) https://www.godhasdone.com/85 (also /86, /88, /144, /229) · dcinside VR 1007242 https://gall.dcinside.com/mgallery/board/view/?id=vr&no=1007242
- English:
  - Boisvert parts 1-4 (part 3 = OyYq) https://emilie_boisvert.artstation.com/blog/RDKR (also 9E1g, OyYq, mel8) · Wulfie Reanimator / OptimoMaximo (Second Life forum thread) https://community.secondlife.com/forums/topic/451171-marvelous-designer-to-blender/
  - Rookies/Sudharshan https://www.therookies.co/blog/breakdowns/designing-clothes-for-a-3d-character-in-marvelous-designer-for-games · Rookies/Chernyshenko https://www.therookies.co/blog/design-detail-and-animation-creating-custom-clothing-with-marvelous-designer/
  - inu-games https://inu-games.com/2018/01/15/marvelous-designer-to-unreal-4-tips/ · ZBrushCentral 214374 https://www.zbrushcentral.com/t/anyone-tried-using-zremesher-3-0-in-zbrush-2019-for-retoping-clothing-from-marvelous/214374
  - 80.lv kimono https://80.lv/articles/creating-a-stylized-character-in-kimono-with-zbrush-marvelous-designer · 80.lv animation-ready (Pankaj Kholiya) https://80.lv/articles/creating-animation-ready-clothes-simulation-in-marvelous-designer · 80.lv leather jacket https://80.lv/articles/making-a-dress-and-a-leather-jacket-in-marvelous-designer
