# Hard-surface / rigid objects in Marvelous Designer (MD) and CLO3D: research notes

Confidence labels: **[DOC]** = official help article. **[FILE]** = read directly from the MD install's preset files on this machine (C:\Program Files\Marvelous Designer Personal\Preset, C:\Users\Public\Documents\MarvelousDesigner\New Assets\Fabric). **[COMM]** = community, tutorial or forum. **[INF]** = my inference, not verified.

## 0. Reality check
- Rigid footwear examples do exist, for example ArtStation marketplace "Sneakers / MD-CLO project", "HEELS PACK", "SHOES PACK #2", and YouTube "How to make realistic shoe soles in marvelous designer" and "Nike Air Force 1 in MD/CLO". Most of them build the **sole/outsole as an imported mesh or a FROZEN pattern**, and only the upper is simulated. [COMM]
  - https://www.artstation.com/marketplace/p/Rxb1r/sneakers-marvelous-designer-clo-3d-project
  - https://www.artstation.com/marketplace/p/P3pdY/heels-pack-5-pairs-of-heeled-shoes-made-in-clo3d-marvelous-designer-zrpj-obj-fbx-pbr-4k (notes say "at least freeze the sole before" simulating)
  - https://www.youtube.com/watch?v=1W-lyoenQcM , https://www.youtube.com/watch?v=8z_zSKKRaBA , https://www.youtube.com/watch?v=3mK4v9_jI0M
- Forum consensus (Daz3D MD thread p5): MD is good for soft or baggy boots and is poor for truly rigid shoes unless you freeze or import the rigid parts. https://www.daz3d.com/forums/discussion/364011/the-marvelous-designer-thread/p5 [COMM]
- 3dfootwearacademy: MD and CLO are suited to textile uppers. Rigid outsoles belong in Rhino, Fusion or another polygon tool. [COMM]

## 1. Order of operations for stiff objects (synthesis)
1. **Collider / last first.** Load the shoe last (or the boot shaft form) as an avatar. CLO users import it twice: once as the avatar, and once as a UV-traced "garment" sole that stays **Frozen**, so the upper does not sag. [COMM] https://support.clo3d.com/hc/en-us/community/posts/360052745953 (search snippet; the page returns 403 to fetch)
2. **Rigid base parts are Frozen (or imported as an OBJ/trim) before any upper simulation.** "Frozen Patterns behave as solid objects... frozen Patterns [do collide]". You can sew upper patterns to a frozen sole. [DOC] https://support.marvelousdesigner.com/hc/en-us/articles/47358315135897 . Turn off Ground collision when you work under the sole (Simulation Properties > Ground). [COMM, MD community "Making leather boots"]
3. **Assign the stiff material BEFORE the first simulation** (Sarah Prado armor: "Trim Full Grain Leather" first, then tweak toward high shear, high bending, medium stretch). Soft-drape-then-stiffen is used only for the drape look on soft leather. [DOC user spotlight] https://www.marvelousdesigner.com/learn/userspotlight/post/8d4b3d81d36b4b1f976cbfb3db7a3342
4. **Strengthen (Ctrl+H) while settling.** "temporarily gain stiffness to all properties and express clean folds where fold angles are applied". Patterns turn orange. Unstrengthen afterwards. [DOC] https://support.marvelousdesigner.com/hc/en-us/articles/47358253657497
5. **Crisp edges and plate breaks: internal lines with Fold Angle and Fold Strength.** Fold Angle is 0-360 (180 = flat, below 180 folds to the front, above 180 to the back). Fold Strength is 0-20. Fold Rendering is soft or sharp, and sharp applies only to internal lines with Fold Arrangement. Folds show only in Normal/Fitting simulation. 2026.1 adds Variable Fold Angle along a line. [DOC] https://support.marvelousdesigner.com/hc/en-us/articles/47358354961049 , .../47358260153881 (Fold Arrangement), .../59783425428121
6. **Reinforce edges and areas:** Bond (an interlining-like stiffening, shown as semi-transparent orange), Seam Taping with Fusible presets (Common, Lapel, Nonwoven, Reinforcement), and Skive (0-100 %, softens). [DOC] .../47358358998809 , .../47358218656921 , .../47358373312921
7. **Volume (padded collar, tongue, midsole look):** Layer Clone (Under), then Pressure. CLO recipe: top layer **+20**, cloned layer **-20**, tune while the simulation runs. Optionally Add'l Collision Thickness 0.1 mm (0 is problematic, default 2.5 mm in CLO). Pressure is set at Property Editor > Simulation Properties > Pressure. [DOC + COMM] https://support.marvelousdesigner.com/hc/en-us/articles/47358312998809 , https://support.clo3d.com/hc/en-us/community/posts/360021129534
8. **Lock the result with Solidify** (whole pattern via right-click > Solidify; strength at Property Editor > Bond/Skive > Solidify > Strength; partial Solidify with the Select Mesh brush, v11+). Then **Freeze** finished rigid parts before you simulate the next layer or part. [DOC] .../47358310357529 , .../47782692703257
9. **Export:** use Add Pattern Thickness (2024.2+, Both/Forward/Backward, Quad options) for real geometry. Rendering thickness (default 0.5 mm) is visual only. [DOC] .../47358238232985 , .../47358450148761

## 2. Physical property values

### UI facts [DOC]
- Detail values can be set with the slider (0-99) or as a **constant value, 0 to 1,000,000,000**. https://support.marvelousdesigner.com/hc/en-us/articles/47358427696025
- Buckling Ratio: the closer it is to 100 %, the more easily the fabric bends. Use a **low %** for stiff fabric. Buckling Stiffness is the % of total bending applied at the buckle.
- Collision thickness default is 1.5 mm per side (3 mm total), which matches the default avatar skin offset of 3 mm. Lower both for tight fits (on a last). [DOC] .../47358430412441

### Actual preset values read from this install's .zfab/.fab files [FILE, high confidence on the numbers, medium on the key-to-UI mapping]
A .zfab file is a ZIP that contains a binary `.fab` key/value file. The key names map to UI fields as follows [INF, consistent across files]:
fSuK/fSvK = Stretch Weft/Warp, fLeftShearK/fRightShearK = Shear, fBuK/fBvK = Bending Weft/Warp, fBhK/fBLeftShearK = Bending Bias, f*LR = Buckling Ratio (0-1), fBucklingStiffness* = Buckling Stiffness (0-1), fDensity in g/mm2 (x10^6 = gsm), fIDS = Internal Damping, fFriction, fThickness (mm).

| Preset (file) | Stretch weft/warp | Shear | Bend weft/warp/bias | Buckl. ratio | Buckl. stiff | Density | Damping | Friction | Thick |
|---|---|---|---|---|---|---|---|---|---|
| Legacy **S_Hardware** (Preset/Zipper/Tape/Trim_Hardware.zfab, the old "Trim_Hardware") | 320000 / 320000 | 320000 | 15000 / 15000 | 0.01 / 0.01 (1 %) | 0.99 | 0.0003 (300 gsm) | 0.0001 | 0.03 | 0.5 |
| **V2_Non-Fabric_Trim_Hardware** (New Assets/Fabric) | 573217 / 104495 (2nd set 320000) | 320000 / 640000 (v2) | 49852 / 47013 / 15000 (2nd set 15000) | 0.0 | ~0.25 (2nd set 0) | 0.00092 (920 gsm) | 0.0001 | 0.03 | 0.5 |
| **V2_Leather_Full_Grain** | 64835 / 78001 (2nd set 150000) | 150000 / 300000 (v2) | 7545 / 30636 / 6705 (2nd set **900000**) | 0.3 (2nd set 0.01) | 1.0 (2nd set 0.99) | 0.00038 (380 gsm) | 0.0001 | 0.03 | 0.5 |
| V2_Cut_Sew_Knit_Neoprene_Scuba_1 | 84801 / 92038 | 35846 / 71692 | 31100 / 23327 / 15549 | 0.3 | 1.0 | 0.00048 | 0.0001 | 0.03 | 0.5 |
| Bond: Fusible (Common) | 55811 (weft) | n/a | 146 / 606 / 74 | 0 | 0 | 0.00005 | 0.0001 | 0.03 | 0.36 |

Each V2 file holds more than one physical-property block. The first block is the one shown above. The second and third blocks for Leather_Full_Grain are much stiffer (bending 900000, buckling 0.01, stiffness 0.99). This **"Trim/stiff" variant is the strongest stock leather setting**. [FILE, block role = INF]

**Practical "rigid" recipe (synthesis, [INF] grounded on the presets above):**
- Rubber sole, heel counter, toe cap, armor plate, buckle strap core: Stretch weft/warp/shear **320000-640000**, Bending weft/warp/bias **50000-900000**, Buckling ratio **0-1 %**, Buckling stiffness **0.99**, Density **500-900 gsm**, Internal damping **0.0001** or higher (more damping means less jitter), Friction 0.03-0.3.
- Stiff leather upper or bag body: start from V2_Leather_Full_Grain and raise bending to 30000-150000. Keep buckling ratio around 1-10 % for crisp creases, or about 30 % for a softer leather drape.
- Very high bending with fine particles makes the solver slow and jittery. Raise particle distance (10-20 mm) on rigid panels. Use small particles only where crisp folds are needed. [COMM/INF]
- Known issue: older "Trim_Full_Grain_Leather" has a bending bias or warp of about 90 on the slider, which can cause physics problems on shoes. Tweak it, don't use it raw. [COMM search snippet, MD community "Making leather boots"]

## 3. Shoes in MD/CLO
- **Neither MD nor CLO has a dedicated last/outsole construction toolset (as of 2026).** CLO's shoe features cover **registering shoes as avatar accessories (.zacs, Register Accessory, auto left/right, heel assignment)**. Those are for display on avatars, not construction. [DOC] https://support.clo3d.com/hc/en-us/articles/24450919383961 , https://support.clo3d.com/hc/en-us/articles/360058272974
- Typical workflow [COMM synthesis]:
  1. The last goes in as the avatar (OBJ) and is the collider. Set the skin offset to about 1-3 mm and match the pattern collision thickness.
  2. Make the insole/sole pattern from the last's bottom outline (trace or UV), place it, and **Freeze** it. Disable Ground collision if needed.
  3. Draw the upper panels (vamp, quarters, heel counter, toe cap) in 2D, arrange them around the last, and sew them to the frozen sole edge.
  4. Assign stiff materials before simulation. Simulate with Strengthen on. Unstrengthen, then Solidify.
  5. Collar and tongue padding: Layer Clone (Under) and Pressure +-10..+-30.
  6. Outsole/midsole: either import a modeled mesh as an OBJ (avatar or trim), or build it as a thick Layer Clone + Pressure panel with very stiff fabric, then Freeze it, or use Add Pattern Thickness on export.

## 4. Simulation settings for rigid work [FILE: Preset/Simulation_Property/*.smp]
| Preset | Time step | Substeps (Number of Simulation) | CG iterations | Finish condition | Residual | Self-col iters | Nonlinear |
|---|---|---|---|---|---|---|---|
| Normal | 0.0333 | 1 | 50 | iteration | 1e-4 | 1 | off |
| Nonlinear (Fitting) | 0.0333 | **5** | 50 | residual | **1e-5** | 1 | **on** (SeamSpringK 500000, SelfCollisionStiffness 0.000176) |
| Complete (legacy text) | 0.0333 | 5 | 50 | ... | 1e-5 | ... | on |

- For stiff materials use the Fitting/Nonlinear quality (5 substeps, residual 1e-5) or raise substeps to 10-20 if it explodes or jitters [INF]. The docs say Nonlinear is more accurate for stretch and is enabled automatically with Fitting [DOC] https://support.marvelousdesigner.com/hc/en-us/articles/47358125463321 . Fold angles show only in Normal/Fitting [DOC].
- Gravity default is -9800 (mm/s2) [DOC]. Self-collision avoidance stiffness default is 0.001 [DOC].

## 5. Units and file notes
- In the UI the slider is 0-99 and the constant field takes 0-1e9. The `.fab` stores the constant (physical) values directly, for example bending 15000 or 900000 and stretch 320000. The "99999" heard in tutorials is just a typed constant, not a cap. The cap is 1e9. [DOC + FILE]
- Density is stored in g/mm2 (0.00038 = 380 g/m2). Buckling ratio and buckling stiffness are stored as 0-1 fractions (the UI shows %). Thickness is in mm. [FILE/INF]
- MD API: SetPatternFreeze, SetPatternStrengthen, SetPatternPieceSolidify / SetPatternPieceSolidifyStrengthen, LayerClonePatternPiecePos(bUnder), SetParticleDistanceOfPattern (default 0.8 returned on error), SetAddlThicknessCollision. [DOC] https://developer.marvelousdesigner.com/list.html

## Gaps
- No public source gives exact UI numbers for the Solidify strength range or a recommended Pressure range for MD (the CLO community gives +-20).
- Aron Versteeg's "Making Virtual Footwear in MD" (ArtStation 8eGzYE), the MD community "Making leather boots" thread, and CLO "Creating Shoes" returned 403 to fetch. The user can open them manually.
