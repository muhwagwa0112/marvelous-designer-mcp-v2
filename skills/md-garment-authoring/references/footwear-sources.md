# Shoes / boots / hard-surface parts built in Marvelous Designer & CLO: research notes

Date: 2026-10-06. The previous conclusion, "MD can't do shoes", is wrong. MD's own staff build heels, men's shoes, boots, ice skates and sandals live in MD. CLO (which shares MD's engine and tools) has an official shoe-last plus outsole pipeline. The honest caveat comes from the MD staff themselves: it is fiddly, and for uniform sneakers or very rigid soles many artists still model the sole outside MD.

Confidence labels:
- **[T]** = read from the full video transcript, pulled with youtube-transcript-api. This is the strongest evidence.
- **[F]** = read from the fetched page.
- **[S]** = search-result snippet only.
- **[D]** = YouTube description or chapters only.

---

## 1. Sources (best first)

1. **Marvelous Designer official, "Design Stream: Basic Shoes"**: https://www.youtube.com/watch?v=AvBmQ4w04_8 **[T]**. MD staff build a women's high heel and a men's Oxford/Chelsea entirely in MD.
2. **Marvelous Designer official, "Design Stream: Footwear"**: https://www.youtube.com/watch?v=yPsToQ4naFc **[T]**. Continues into a high boot, an ice skate, a thong sandal, eyelets and a box-built heel.
3. **CLO official, "Creating Shoes with SHOE-LAST (Sneakers & Heels)"**: https://www.youtube.com/watch?v=GrgDdQVx1r0 **[T]**. Covers the last as avatar, 3D pen + Flatten, particle distance 3 mm, Strengthen, fold angle 90, pressure −70, Layer Clone outsole, a heel pillar with shrinkage 60, and a dummy with skin offset 13 mm.
4. **CLO official, "Applying OUTSOLES in CLO"**: https://www.youtube.com/watch?v=4-hqxnmLzrg **[T]**. Covers an outsole OBJ as a Trim with Glue, a heel-drop sole imported as an avatar with Flatten, and a dummy with collision 15.
5. **CLO official, "Constructing Shoes"**: https://www.youtube.com/watch?v=CqVO7jaQNV4 **[T]**. Covers the Freeze/Strengthen/Deactivate workflow, Trim Full Grain Leather, turned seams, additional thickness 3, layer + pressure on the tongue, and laces sewn to internal lines.
6. Georgian Avasilcutei, "How to approach leather boots in Marvelous Designer": https://www.youtube.com/watch?v=Rl-WtZxESLU **[T]**. Covers a sculpted boot interior used as the avatar, the trace tool, frozen sole leather, fold angle with strength 50–150, and stretch >50 / high bending / low buckling stiffness.
7. SMoore's Characters, "Trick for Making Boots with Marvelous Designer": https://www.youtube.com/watch?v=3mK4v9_jI0M **[T]**. Covers a "former" mesh as the avatar, a shaft simulated over it, merge, and lower particle distance.
8. Sarah Prado, "Making an Armor in Marvelous Designer" (MD user spotlight): https://www.marvelousdesigner.com/learn/userspotlight/post/8d4b3d81d36b4b1f976cbfb3db7a3342 **[F]**.
9. MD user spotlight, footwear (Plasticity sole extracted as the base pattern): https://www.marvelousdesigner.com/learn/userspotlight/post/6e1ab00454e742fab78792c619bec679 **[F]**.
10. MD Help, Solidify (article 47358310357529, via the API): https://support.marvelousdesigner.com/hc/en-us/articles/47358310357529-Solidify **[F]**.
11. MD Help, "Can I make Bags, Interior Props, or Shoes": https://support.marvelousdesigner.com/hc/en-us/articles/47358260731929 **[F]**. Says yes, and recommends dummy or frame assets plus the official shoe tutorials.
12. TXTG channel, CLO/MD boots, sneakers and pumps. These are timelapses with project or sole-OBJ files. **[D]**
    - https://www.youtube.com/watch?v=S-nVsSZjm7g (Dr. Martens 1460, project file)
    - https://www.youtube.com/watch?v=jw3G_X432ao (LV platform desert boot, sole OBJ provided)
    - https://www.youtube.com/watch?v=MrgsVROvxJI
    - https://www.youtube.com/watch?v=IiTdEVBUSqs (running shoe, sells an athletic last OBJ)
    - https://www.youtube.com/watch?v=NKs9jNy9PZc (Converse)
    - https://www.youtube.com/watch?v=sRIcV6Zl51s (pointed pumps)
13. Other relevant results:
    - Maryam Shariati, boot soles timelapse: https://www.youtube.com/watch?v=29caqohzUJc **[D]**
    - "3d clothing design", realistic insoles: https://www.youtube.com/watch?v=1W-lyoenQcM **[D]**
    - Ms. Marvelous, futuristic boots: https://www.youtube.com/watch?v=k93PaBAfq4U (title only)
    - MD official, Medieval Shoulder Armor (MD 2026.0): https://www.youtube.com/watch?v=tHeY13vmhtM **[D]**. The transcript was IP-blocked.
    - MD official, School Bag: https://www.youtube.com/watch?v=S0d0q1R4_Tw **[D]**
14. Paid courses and marketplace items (not reviewed):
    - ArtStation, "How to make shoes in MD and CLO3D" (Converse, 2h+): https://www.artstation.com/marketplace/p/VGezA **[S]**
    - Sneakers project: https://www.artstation.com/marketplace/p/Rxb1r **[S]**
    - alkirilenko Gumroad: https://alkirilenko.gumroad.com/l/UKXhq **[S]**
    - Sahar Khazeni ArtStation blog on shoe soles (403 when fetched): https://www.artstation.com/blogs/saharkhazeni/DV4wy **[S]**
15. CLO community threads (all 403 when fetched; titles only):
    - Shoe last as avatar: https://support.clo3d.com/hc/en-us/community/posts/360052745953 **[S]**. The snippet says to import the last as an avatar and a UV-mapped copy as a garment.
    - Creating Shoes: https://support-connect.clo-set.com/hc/en-us/articles/45304287994521-Creating-Shoes **[S]**
16. Other languages:
    - JP: Gorouya (X), who built VRChat avatar shoes in MD; the shape is fine but wrinkles need work: https://x.com/gorouya_cg/status/1880987011282305107 **[S]**
    - JP: A Japanese note.com write-up says Blender is faster for crisp shoes: https://note.com/kazunoko_1018/n/n9b6b753aac4d **[S]**
    - KR, JP and CN searches found no text tutorial with concrete values. Korean and Japanese YouTube results pointed back to the TXTG and Avasilcutei videos.
    - Korean MD help article (same content as #11): https://support.marvelousdesigner.com/hc/ko/articles/360037297511 **[S]**

---

## 2. Construction recipes

### 2A. MD staff method: pattern the shoe on the stock or custom avatar [T, AvBmQ4w04_8 / yPsToQ4naFc]

**Setup**
1. Keep a heel pose on the avatar: delete only one of the two shoes. Deleting both makes the avatar go feet-flat.
2. For a custom shape, turn on X-ray joints, rotate the foot or heel, then use "Move Avatar to Ground".
3. You can also lower the ground (Simulation Properties > Ground height, e.g. 78 mm for a skate blade) instead of moving the avatar.

**Sole (start with this)**
1. Trace a photo of a shoe bottom with a 12.5 mm reference square. Set particle distance **5** immediately.
2. Flip it, flip normals, freeze it, sew it to the upper and Strengthen.
3. For the visual sole: **3 mm thickness** (additional rendering / simulation thickness), **Thick-Textured Surface** on, and **reduce Curved Side Geometry** for a square edge.
4. Partial-freeze the curved part with the Select Mesh box, then freeze the whole sole once it is placed.

**Upper**
1. Use real shoe patterns found online, adapted to the avatar. Panels are toe box, quarters, back and tongue. Darts are needed because real leather is heat-shaped. Alternatively draw on the avatar with Line Avatar / Edit 3D Pattern + Flatten.
2. Fabric: preset **Custom Trim Full Grain Leather**; for the boot, use "trim leather", not lambskin (too soft).
3. Add **elastic** on the top edge to cheat leather heat-shaping.
4. Collision and thickness:
   - Skin offset **≤5, ~1**.
   - Particle distance **5** everywhere (10 is acceptable for the first pass).
   - Additional rendering thickness **3** on upper and tongue.
5. Toe box shaping uses **pressure**:
   - "a little pressure" to round it out.
   - **−10** to flatten or suck it to the foot.
   - 50 on a tiny toe box, then turn pressure back to 0 after shaping.
   - −1 to lift the toe box over an upturned big toe.
6. Combine pressure with pins and partial freeze.
7. For leather thickness, use **offset pattern outline 5 mm** and put the seams on an internal line.
8. Make the seams **turned** so they stick down onto the sole.
9. Tongue: duplicate the upper piece, set **layer −1**, superimpose under.

**Heel**
- Method 1: Layer Clone the sole with curvature 20 and raise simulation/rendering thickness to about 15.
- Method 2 (better): a **closed box** of panels. Measure circumference (e.g. 88.4 × 20 mm), make a rectangle, segment-sew it to the sole and its own edges, use turned seams, PD 5, freeze, and a high collision thickness of about 5.
- A sandal heel uses Layer Clone Under + simulation thickness 9, or a full box of panels using the measured circumference (69.84).
- Quote from the staff: "the stiffest preset is Hardware ... you can do the trim hard[ware]".

**Laces and eyelets**
1. Place Button tool "eyelets" at the lace positions, then unlock pattern outlines.
2. Give the grommet pieces an opacity 0 fabric copy.
3. Laces are "permanently laced up": sewn to internal lines.

**Export:** OBJ.

**Staff caveat:** stock MD avatars have rigid toes, so ease is hard. For game or film work they personally prefer a custom avatar or a cut-off scaled-up foot.

### 2B. CLO official shoe-last pipeline (the same tools exist in MD 2024+: 3D Pen/Line Avatar, Flatten, Layer Clone, Strengthen, Pressure, Fold Angle) [T, GrgDdQVx1r0]

**Last and upper**
1. Open the last (.avt) as the avatar. The last comes with pre-drawn 3D pen center and edge lines and an **insole pattern**.
2. Draw the design lines with the 3D Pen (Avatar). Lines must meet with no gaps.
3. Use **Flatten**, selecting all areas at once so the pieces auto-sew.
4. Set particle distance **3 mm**, apply **Strengthen**, sew to the insole and simulate.
5. Tongue: duplicate the upper piece and give it a **negative layer**.

**Outsole**
1. Select the insole, **Layer Clone Over**, then set **collision thickness = rendering thickness = sole height**.
2. Turn off or reduce **Curved Side Geometry**.

**Heels**
1. Sew the insole to the side pieces with **fold angle 90** on that seam.
2. After the simulation, set **pressure −70** on the side pieces to pull them tight onto the last.
3. Delete the 3D seam-line normal map on the front center for a smooth front.

**Heel block (stiletto)**
1. Layer-clone the insole twice and remove linked editing.
2. Cut along an internal line to get the heel top-lift, then let it fall to the floor.
3. Make a rectangle pillar from the measured height and perimeter. Sew top and bottom, PD **5**.
4. Set **shrinkage warp 60** to tighten it, and add an internal line at **fold angle 90** for the edge.
5. Flip normals.

**Dummy (for clothing collision)**
1. Flatten the whole last minus the insole, with **skin offset ≈13 mm** and PD about 10 mm.
2. Strengthen, simulate over the frozen shoe, then set opacity 0.

**Register:** Convert to Avatar Accessory. MD has the equivalent .zacs register in 2025.0 (help article 47358145246361).

**Polycount:** keep it under 100k per shoe. Change topstitch to texture, delete hidden insoles, and raise PD on flat parts.

### 2C. Imported OBJ sole as a Trim or as an avatar [T, 4-hqxnmLzrg]

- **Flat sole:** drag the outsole OBJ in as a **Trim**. Use **Glue** mode (gizmo icon 3, bottom view key 0) to bond it to the insole/upper. The trim is deactivated during the dummy simulation.
- **Heel-drop / platform sole:**
  1. Import the sole OBJ **as an avatar** that carries 3D pen lines.
  2. Flatten the top surface into a sole pattern: PD **5**, collision thickness **1**, freeze.
  3. Sew the upper to it, **Strengthen** all upper pieces, simulate so the upper conforms to the slope.
  4. Delete the sole avatar and attach the OBJ as a glued Trim.
- **Heel trim:** scale Y independently (aspect ratio unlocked, e.g. 90 mm).
- TXTG also distributes a boots-sole OBJ with its CLO/MD boot videos [D].

### 2D. CLO "Constructing Shoes" freeze-stack method [T, CqVO7jaQNV4]

1. Build the heel first, then build everything else around it.
2. Freeze the top-lift and the floor piece.
3. Sew the inner sole, apply **Strengthen**, simulate, freeze. Repeat piece by piece.
4. **Deactivate and hide** everything not being worked on (Shift+Q).
5. Split the sole into two halves so each can be frozen separately.
6. Fabric: Leather type, **Trim Full Grain Leather** preset ("a lot of stiffness, lets things stand up").
7. Sole to upper seams are **turned**. Remove 3D seam lines for smooth joins.
8. Measure tape lines on the heel and attach the shoe top to them so it doesn't sag.
9. Sole: **additional rendering thickness 3** + curved side geometry.
10. Sneaker details:
    - Laces are strengthened, then frozen. Lace ends are sewn to internal lines on an under-piece; they never actually tie.
    - The tongue gets a **layer + pressure** for puffiness.
    - Binding tool for the collar; a heel-counter stabilizer is sewn inside.

### 2E. Boot over a sculpted "former" or last mesh [T, 3mK4v9_jI0M; Rl-WtZxESLU]

1. Sculpt the boot interior or "former", including the shaft, around the foot.
2. Import it **as the avatar** and disable ground collision if needed.
3. Measure the ankle and shin circumference and make a rectangle shaft. Use Segment sewing, a leather preset and **reduced particle distance**.
4. Add an ankle strip that tapers wider at the base and **Merge** it so there is no seam.
5. Simulate until leather bunches at the ankle.
6. Trace the sole shape on the avatar with the trace tool, freeze it, and shrink it so the leather wraps under the sole. Model the rubber sole elsewhere or fold it in.
7. Export OBJ (single object, weld, thin) and detail in ZBrush.

**Avasilcutei material advice for crisp, flat-folded leather**
- Stretch and shear **>50**: at 12 the folds get stretchy and are lost.
- **High bending** gives few folds.
- **Low buckling ratio** keeps folds from overlapping.
- **Very low buckling stiffness** makes folds sharper; high values make them round.
- Internal lines with **fold strength 50–150 and a fold angle**. Use 1 mm offset internal lines ×3 to force sharper creases.
- Use "negative inflate", i.e. **negative pressure**, so pieces stick to the form, the same as with straps.

### 2F. Hard-surface armor (applies to heel counters, soles, cuffs) [F, Prado spotlight; S, Polycount / MD Help]

1. Start from **Trim Full Grain Leather** and raise shear and bending high, stretch medium, for a "stiff but smooth" result.
2. Shape with **internal lines + fold angles**: below 180 pinches, above 180 creases.
3. Add seam taping (the "Under the collar" preset).
4. **Solidify after the shape is reached.**
5. Lower or remove curved-side geometry to keep edges angular.
6. Use Normal or Fitting simulation, not Fast.
7. Invisible support pieces can be sewn to edges.
8. Search snippets name **S_Leather_Belt** (stands on its own) and **S_Button_Zipper_Pad** (stiffest) as presets [S, marvelousdesignerhelp.com t=16, which was down on fetch]. MD staff say "Hardware/Trim" is the stiffest family [T].

---

## 3. Order of operations (consensus)

1. Assign a stiff leather/trim preset **before** the first simulation. Every transcript does this: Full Grain Leather is applied at pattern creation, or right after Flatten together with Strengthen.
2. **Strengthen while draping** (Ctrl+H in MD staff usage). Re-apply it after edits, because pieces "lost their strengthening". Remove it (un-strengthen) at the end for the final look, as in CLO shoe-last.
3. **Freeze** finished parts (sole, heel) and build outward. Use deactivate/hide to isolate work.
4. Use pressure as a temporary sculpting force, then set it back to 0.
5. **Solidify last** to lock the shape (Property Editor > Bond/Skive > Solidify > Strength; higher holds better) [F MD Help]. Solidify and Pressure can be keyframed since 2025.2 [F].

## 4. Last / avatar workflow
- Import the last, former or sole as the **avatar** (OBJ), using arrangement points where they help.
- Skin offset:
  - Upper on the last: **≈1 mm** (MD staff: "less than 5, 1").
  - Dummy shell: **13 mm**.
  - Raise the last's skin offset if the dummy penetrates it.
  - 0 makes sandal straps clip [T].
- CLO/MD can register finished shoes as a .zacs accessory with heel type (MD 2025.0 help article 47358145246361) [F via API search].

## 5. Simulation settings seen
- Particle distance:
  - **3 mm**: CLO upper after Flatten.
  - **5 mm**: MD staff on all shoe pieces; CLO heel pillar and sole pattern.
  - **10 mm**: first pass, and the dummy.
- Thickness:
  - Additional rendering thickness **3 mm** on sole, upper and tongue.
  - Sole collision equals rendering thickness equals sole height.
  - Heel clone thickness about 15.
  - Dummy collision **15**.
- Fold angle **90** on the sole/upper seam and on heel edge internal lines. Fold strength **50–150** [T Avasilcutei].
- Pressure:
  - **−70** to pull the upper to the last (CLO).
  - **−10** to flatten (MD).
  - Small positive values (1–50) to puff toe boxes and tongues.
- Shrinkage warp **60** to tighten a long heel pillar.
- No substeps or simulation-quality numbers were stated in any source. Prado only says to use Normal/Fitting mode, not Fast [F].
- Exact bending/buckling numbers are not given anywhere, only directions. Avasilcutei: stretch/shear above 50, bending high, buckling ratio low, buckling stiffness very low.

## 6. Gaps
- I could not open the ArtStation blog, the CLO community threads, Polycount or marvelousdesignerhelp.com (403/523 errors).
- The transcripts for the armor, bag and thickness videos were IP-blocked.
- I found no Korean, Japanese or Chinese text tutorials with numbers.
