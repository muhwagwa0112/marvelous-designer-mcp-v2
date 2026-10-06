# Marvelous Designer (MD 2024-2026.1) garment CONSTRUCTION techniques — research report

Date 2026-10-06. Scope: concrete construction recipes (step order, tool names, numbers) per garment type, plus generic MD tools.
Companion to community-tips.md / md-manual.md; this file goes deeper on construction and re-verifies overlaps.
For the API route of each tool see md-features-automation.md; for measured MarvD/MD 2026 behaviour see
marvd-measured.md, which wins on conflicts (e.g. fold data IS scriptable there through pattern JSON: `set_folds`).

## Contents
0. Cross-garment rules and numbers (cheat sheet) · 1. Tops & knits · 2. Skirts (pleats, circle,
pencil, waistbands) · 3. Pants / shorts · 4. Dresses · 5. Jackets / coats / hoodies (collars,
lapels, hoods, cuffs, linings) · 6. Gathers, ruffles, shirring/smocking, puff sleeves, bows ·
7. Corsets, bustiers, harnesses, lacing · 8. Generic MD tools with values · 9. Composite
recipes (UNVERIFIED as a whole) · 10. Conflicts, weak spots, gaps

## How to read this
- Labels: **OFFICIAL** = MD/CLO help center (any locale), Creator's Field Guide, official MD Japan/Korea blog text, or a forum reply
  signed by MD/CLO support staff. **PRACTITIONER** = page read in full and the author states it ("sewing ref" = real-world sewing
  source, not tested in MD). **SNIPPET** = only a search snippet, or an official video's chapter list/description (video not watched).
  **UNVERIFIED** = inference or synthesis.
- Sub-bullets inherit the source and label of their parent bullet unless they carry their own.
- Source keys:
  - `md/<id>` = https://support.marvelousdesigner.com/hc/en-us/articles/<id> (ja/ko pages have the same id)
  - `mdc/<id>` = https://support.marvelousdesigner.com/hc/en-us/community/posts/<id>
  - `clo/<id>` = https://support.clo3d.com/hc/en-us/articles/<id> ; `cloc/<id>` = https://support.clo3d.com/hc/en-us/community/posts/<id>
  - `yt/<id>` = https://www.youtube.com/watch?v=<id> (chapters/descriptions only; transcripts returned HTTP 429 all session)
  - `note/<key>` = https://note.com/clo_md_japan/n/<key> (official MD Japan, full step text)
  - `nb/<user>/<no>` = https://m.blog.naver.com/<user>/<no> ; `rd/<sub>/<post>#<c>` = https://www.reddit.com/r/<sub>/comments/<post>/_/<c>/
  - `FG24` = MD Creator's Field Guide 2024, https://s3.marvelousdesigner.com/newmdweb/case/20240626/MD+User+Guide+2024.pdf
  - `KCI-PLEAT` = https://www.koreascience.kr/article/JAKO202409436003532.pdf (2024 CLO paper: pleats, shirring, flounce numbers)
  - `KCI-SMOCK` = https://www.koreascience.kr/article/JAKO202034465347191.pdf ; `KCI-SLEEVE` = https://www.koreascience.kr/article/JAKO201513363799240.pdf
  - `KCI-COLLAR` = https://www.kci.go.kr/kciportal/ci/sereArticleSearch/ciSereArtiView.kci?sereArticleSearchBean.artiId=ART003012868
  - `ROOK-NINA` = https://www.therookies.co/blog/breakdowns/design-detail-and-animation-creating-custom-clothing-with-marvelous-designer
  - `ROOK-STYL` = https://www.therookies.co/blog/breakdowns/guide-to-creating-stylised-3d-clothing-for-a-personal-project
  - `ROOK-GAMES` = https://www.therookies.co/blog/breakdowns/designing-clothes-for-a-3d-character-in-marvelous-designer-for-games
  - `SIGG` = https://blog.siggraph.org/2022/07/creating-stylized-garments-for-pixel-with-marvelous-designer.html/
  - `GLAD` = https://3dgladiator.com/tutorials/marvelousdesigner/ ; `VERS` = https://www.versluis.com/2020/12/md-pleats/
  - `SOUP` = https://www.deviantart.com/soup-sammich/art/Pleated-Skirt-Tutorial-Marvelous-Designer-751394608
  - `80LV-DJ` = https://80.lv/articles/making-a-dress-and-a-leather-jacket-in-marvelous-designer
  - `JISAKU` = https://jisakuha.com/3d/?p=<n> ; `POCHI` = https://t05010.wixsite.com/pochimemo/post/<slug> ; `PERK` = https://perkup.jp/?p=<n>
  - `CGW09` = https://cgworld.jp/regular/202605-cgw330-tr09.html ; `MONO` = https://www.monolithsoft.co.jp/techblog/articles/000597.html
- Method: all 719 MD + 965 CLO help articles (Zendesk API), 1159 MD + 4695 CLO forum posts (~200 relevant threads incl. comments),
  ~110 official YouTube chapter lists, local MD 2026 library listing, plus four parallel passes (EN upper-body, EN skirts/tops,
  Korean, Japanese) covering blogs, KCI papers, Naver, note.com, Reddit (via Arctic-Shift archive), 80.lv, The Rookies.

---

## 0. Cross-garment rules and numbers (cheat sheet)
1. Work at real human scale (avatar ~1200-2000 mm tall). Tiny or huge avatars make cloth boxy and break offsets.
   (PRACTITIONER forum mods mdc/48273970379161, mdc/48276265386265; official tip video yt/-F1vEhYammI)
2. Particle distance (PD) 20 mm while drafting, <=5 final; small/kids garments work at 10. Step down 20 -> 10 -> 5 (sudden drops can crash).
   (OFFICIAL md/47358268602777, FG24; PRACTITIONER nb/jjinsori/222006501094)
3. Hi-Res preset: PD 5 / collision 1 mm / skin offset 0 / quality Complete. Low-Res: PD 20 / collision 2.5 (CLO-JA says 3) / skin 3 / Normal.
   (OFFICIAL FG24 p.50; https://support.clo3d.com/hc/ja/articles/115000430668)
4. Animation weights: hidden inner layers PD 20; visible low-wrinkle parts 10; wrinkle areas 5 (many 5s -> use 7 everywhere).
   (OFFICIAL md/47358255571609, staff mdc/48272473446937)
5. Thickness: Add'l Thickness-Collision default 2.5 mm (1.25 per side) + 0.5 mm fabric = 3 mm effective; avatar Skin Offset default 3 mm.
   Lower both only after PD is low (collision 0.5-1, skin 0-1 for tight/pleated work). 2026.1: collision follows rendering direction.
   (OFFICIAL md/47358430412441 ja version, FG24; PRACTITIONER KCI-PLEAT)
6. Seams: Check Sewing Length flags pairs differing >5 mm (bold red); live readout blue, red >1 inch. Notches parallel; crossed = twisted
   (Ctrl+B Reverse). Unequal lengths are what create wrinkles. (OFFICIAL md/47358338510873, md/47358199517209; PRACTITIONER nukex.jp 2018/04/05)
7. Fold Angle 0-360, 180 = flat; toward 0 folds to the pattern FRONT (mountain), toward 360 to the BACK (valley).
   Fold Strength documented "mostly 0-20"; CLO staff: default 5; practitioners type 20, 53, 100 -> read the stored value back in your build.
   (OFFICIAL md/47358354961049 en/ja/ko; staff cloc/4418790309273; PRACTITIONER rd/CLO3D/1d26qe1#l68cyxx, https://www.godhasdone.com/86)
8. Two plies sewn together (lining, Layer Clone, collar/cuff pairs) inflate from the default seam fold values. Fix with ONE of:
   seam Fold Strength 0, Sewing Line Type = Turned, Press tool, or Binding. (OFFICIAL md/47358411649305, staff mdc/48272311635097)
9. Layering: drape inner -> Freeze -> drape outer; or Layer values (outer higher), simulate, then reset ALL layers to 0.
   Deactivated pieces don't collide; reversed layer numbers cause clipping. Unfreeze before the final wrinkle pass.
   (OFFICIAL md/47358315135897, md/47358288780441, mdc/48273996650137; PRACTITIONER MONO)
10. Inflation = Layer Clone + equal/opposite Pressure (doc: outer +10 / inner -10). Single-ply pressure flies off or clings.
   (OFFICIAL clo/115012381348, FG24, staff mdc/48273501470873)
11. Temporary helpers: Strengthen (MD Ctrl+H Win / Ctrl+L Mac; CLO Ctrl+L) for folding, pleating, standing collars;
   Solidify locks a finished drape (Strength slider); Shrinkage <100% pulls an inner layer in temporarily, then back to 100.
   (OFFICIAL md/47358253657497, md/47358310357529, md/47358324821785, note/n52563cc6103a)
12. Elastic Ratio = % of current length (0-200); new elastic defaults to 80%; 100% = non-stretch "mobilon tape" — use on armholes,
   necklines, straps that over-stretch. Strength default/recommended 10. CLO: elastic acts perpendicular to the grain.
   (OFFICIAL FG24 p.32, clo/115012380228, https://support.clo3d.com/hc/ja/articles/115000414707; PRACTITIONER ROOK-NINA)
13. Final sims on CPU (Normal/Fitting). GPU differs; some features (tack on avatar) misbehaved on GPU in older builds.
   (OFFICIAL FG24 p.10; PRACTITIONER mdc/48276264245913, mdc/48276265386265)
14. Pins shape things but remove them before the final wrinkle sim (forced folds); prefer tacks/line tacks for permanent holds.
   (PRACTITIONER nb/ebys_/223144766969, https://fabienglasse.com/blog/marveloustips.html)
15. Add detail in stages: pockets/stitches added too early slow and destabilise the sim. (PRACTITIONER https://note.com/bd_publishing/n/n5d1007ffbd88)

---

## 1. Tops & knits

### 1.1 Blocks, ease, fit
- Blocks: trace a background image with the Polygon tool, Unfold the CF line, copy for the back.
  - MD Japan hoodie: background 600%, opacity 20. Kimono: 680%. (OFFICIAL note/n6079028a382b, note/n52563cc6103a)
  - Or modular blocks (local: Basic_Set-In/_Raglan/_Dropped/_Jacket, Button Down LS, Polo, Bottom), or Pattern Drafter (2025.1+;
    2026.1 "Match to Avatar Size" for default avatars). (OFFICIAL local library listing, md/48920347302297)
- First-draft sizing: draw ~1.5x the width of the avatar side silhouette, then reduce; silhouette-traced patterns ignore torso depth.
  (PRACTITIONER nb/dodaik/221598198228 summarising MD tips; mod mdc/48276295613209)
- Tops geometry fixes: lengthen the front shoulder line ~20 mm for bust pull; front+back side-seam angles should sum ~180° for a level hem.
  (PRACTITIONER CGW09)
- Fit diagnosis: strain map red (120% default; fabric-aware since 2026.0) at shoulder/underarm = armhole + across-back too small.
  - Fix: enlarge upper-sleeve girth, drop the underarm point, widen across back. (OFFICIAL md/56518392287513; PRACTITIONER mdc/48273576223129)
  - Quick test: all patterns Shrinkage weft/warp 103%, re-sim, redraft, reset to 100. Drafting large then shrinking distorts UVs. (same; PRACTITIONER CGW09)
- Real-garment seed numbers (KR draft): back chest = B/4 + 1.5 cm CB dart; waist = W/4 + 3 cm dart + 2.9 cm CB dart; hip line 18 cm below waist.
  (PRACTITIONER KCI-SLEEVE)
- Negative ease (sewing ref): fitted knit bust ~3%, typical 10%, leggings ~20% at hip/thigh.
  (PRACTITIONER https://blog.cashmerette.com/2019/02/what-is-negative-ease-and-how-does-it-work.html)
  - MD equivalents: stretch preset + shrink pieces 10-30% in all directions; latex skin-tight: skin offset 0.1 + back darts.
    (PRACTITIONER rd/MarvelousDesigner/17ldy6l, rd/MarvelousDesigner/10q3o8q)
  - Tight fits: lower collision thickness AND skin offset together (CLO hi-quality = 1 mm / 0 mm). (OFFICIAL md/47358430412441 ja)
- Strapless/sweetheart necklines only judge after Hi-Res settings (the "air buffers" hide the fit). (OFFICIAL staff cloc/40253425645721)
- Over-stretched necklines/armholes/waistbands: select them, Elastic ON, ratio 100 -> "the neckline rose and stretched edges shrank back".
  (PRACTITIONER nb/3d_maker_hye/222803844761, rd/MarvelousDesigner/1feae77#lmowx65)

### 1.2 Necklines, rib bands, turtlenecks, hems, crops
- Band/collar length = summed neckline length: Shift-select segments to read the total, make a rectangle that long, Unfold to wrap.
  (OFFICIAL note/n52563cc6103a; PRACTITIONER nb/dodaik/221598198228)
- Rib neckband = straight thin rectangle in rib fabric sewn across the curved neckline of both bodice pieces (ends at shoulders).
  Not a curved band. V-neck band: rectangle marked A(front)-B(back)-B-A.
  (PRACTITIONER mdc/48273912342425, rd/CLO3D/1oiman4, JISAKU p=1134)
- Band length:
  - Sewing ref: self-jersey ~80% of the opening, rib 70-75% (stretchier = shorter); finished width ~2 cm / 2.5 cm.
    (PRACTITIONER https://inthefolds.com/q-a-series/2023/tips-for-sewing-knit-necklines)
  - KR: rib 80% of the opening; knit trims ordered 1.5-3 cm shorter. (PRACTITIONER nb/suna8332/222223527730, peterpan-dayoon.tistory.com/55)
  - MD practice: equal to the finished neckline or "slightly shorter" (rib stretches, never shrinks below its length); or same length
    + Steam/Shrinkage on the band; raise band Stretch; normal map for texture. % -> MD elastic mapping is UNVERIFIED.
    (PRACTITIONER JISAKU p=1134, cloc/360000697127, cloc/360050808594)
- Rib not lying flat: band same size or slightly smaller, Steam-shrink its top edge, neckline must clear the avatar neck,
  flat (180°) seam with modest strength. (PRACTITIONER cloc/360050808594)
- Folded rib/polo collar wrinkling at the fold: Curved Side Geometry 80%, collision 1.0, render 2.0, Bond. (PRACTITIONER cloc/360020807153)
- Doubled rib: Layer Clone (Over) the rib pieces, simulate; neck rib offset 1.5 cm; final PD 5. (PRACTITIONER nb/lucycat_/223500274215)
- Official Knit Shirt (stretch turtleneck) order: clean pattern -> neckline -> measurements -> sew collar -> change SHRINKAGE ->
  check fit -> internal lines -> quilting -> fabric -> topstitch -> simulate. (SNIPPET yt/YFhZxa28nv4)
- Official long T-shirt order: front -> copy + symmetrise back -> place -> sew + first sim -> tweak neckline/armhole/shoulder ->
  sleeve -> sew -> tweak. (SNIPPET yt/CSH7fmMMk0c)
- Folded neckband/hem puffing:
  - Add an internal line at the fold (gives the mesh a hinge) and give it a fold angle. (OFFICIAL staff cloc/14559884771097)
  - Fold Arrangement only MOST of the way and let the sim finish; Reset 3D Arrangement and refold if overshot. (same)
  - Or Press / Turned seam / Binding (one only). (OFFICIAL staff mdc/48272311635097)
- Bindings and turn-backs: Offset as Internal Line at binding width -> Cut & Sew -> add thickness; or offset -> Trace same shape ->
  Superimpose (Under). (PRACTITIONER cloc/360033422514, cloc/360000012048)
- Fake two-ply edges without a second pattern: Curved Side Geometry > "double" (二重表現); curvature 100% = 50% of fabric thickness;
  recommended for collars and armholes instead of unstable real double layers. (OFFICIAL md/47358249618329; PRACTITIONER JISAKU p=708)
- Crop tank recipe (KR): Extend outline 30 on both hems -> Offset internal line 30 -> Cut & Sew band -> scale band narrower (body gathers in).
  - Cut-outs: rectangle internal shape -> Convert to Hole; offset internal line 3 around holes; edge roll fold strength 53 / angle 210.
  - PD 20 while working, 5 final (5 also fixes underwear poking through). (PRACTITIONER https://www.godhasdone.com/86)

### 1.3 Darts, bust shaping, halters, keyholes
- Darts: Dart tool (Width L/R, Height up/down, position by outline or centre) or Segment Dart (right-click outline point > Add Dart:
  Total Width, Dart Arm Width = 1/2, Length). CLO: Add Dart with Fullness, Shape Dart Cap / dart folding.
  (OFFICIAL md/47358304858265, md/47358357640345, clo/360043100233, https://support.clo3d.com/hc/ja/articles/360000451627)
- Pointy dart tips: LENGTHEN the dart, then Steam the area; diamond darts: Steam the tips. (OFFICIAL staff cloc/23421737613977, FG24 p.29)
- A dart's 3D form depends only on its amount (angle), not its position; larger spread angle = more volume. (PRACTITIONER https://cgworld.jp/article/202603-fashion-1.html)
- Big busts: full-bust adjustment with darts; bodice split into 4 panels for breast shaping; finer darts for exaggerated avatar proportions.
  (PRACTITIONER rd/MarvelousDesigner/1gxx87h, ROOK-NINA, https://www.marvelousdesigner.com/learn/userspotlight/post/909ee3d406ce44c9802e41562415ab25)
- Closing the back shoulder (scapula) dart before drawing the shoulder changes armhole length/ease and the sleeve. (PRACTITIONER nb/aboyinblue/224066099097)
- Official Halterneck Dress order: modular patterns -> symmetry -> clone/mirror -> place -> sew + CUT collar -> baselines -> neckline ->
  fit -> armholes -> smoothing + shrinking -> darts. (SNIPPET yt/PHhbAbDIHLY)
- Straps/halters slipping: Tack on Avatar or Line Tack on Avatar; raise avatar static/kinetic friction.
  (PRACTITIONER rd/MarvelousDesigner/1c3may2, ROOK-NINA; OFFICIAL md/47358326952601)
- Keyholes/cut-outs: internal shape -> Convert to Hole (or Cut); official stream: cutouts -> Line 3D Pattern -> Convert to Internal Shape.
  (OFFICIAL md/47358440603161; SNIPPET yt/I_PcsqJnImw)

### 1.4 Knit physics and presets
- Knit/swimwear recipe: Stretch weft/warp/shear 5-15 (lower = stretchier, smoother), Bending 30-50, keep weft = warp = bias,
  LOW buckling ratio = larger wrinkles. (PRACTITIONER rd/MarvelousDesigner/wg739s#ij0nxuf)
- KR rules: keep Stretch >= 10 ("10 is already very stretchy"), Stretch >= Shear; weft/warp ≈ shear for crease-prone cotton/denim,
  > shear for jersey/silk; Bending 100 = no wrinkles. (PRACTITIONER nb/ebys_/223176438545; OFFICIAL md/47358420149017)
- Buckling Ratio near 100% bends easily (silk, jersey), near 0% resists (denim, wool); Buckling Stiffness = % of bending at the fold
  (60 x 80% = 48). (OFFICIAL md/47358420908313, md/47358443144985)
- Complete Nonlinear ("fine fabric stretch") simulation matters most on long patterns; needs v3.0+ fabrics. (OFFICIAL md/47358403695129)
- Local MD 2026 presets: V2_Cut_Sew_Knit_Jersey_1, _Rib_1, _ITY_MatteJersey_1, _Ponte_1, _DoubleKnit_Interlock_1, _FrenchTerry_1,
  _Fleece_1, _Neoprene_Scuba_1, _Mesh_Tulle_1; Fabric/Elastic: Knitted Elastic, Woven Elastic. (OFFICIAL local library)
- Older names in tutorials: Knit_Cotton_Jersey (knits), Knit_Ponte_Jersey (dresses/pants), Cotton_Oxford (shirts/skirts),
  Cotton_Gabardine (coats), Nylon_Featherweight (windbreakers), Nylon_Matte (padded), Denim_Lightweight/Raw, Trim_Full_Grain_Leather.
  (PRACTITIONER nb/rightmode/223116657196, ROOK-NINA)

---

## 2. Skirts

### 2.1 Pleat tools — official semantics
- **Pleats tool** (MD 2025.2 "Pleat Creation Tool" / CLO):
  - Click start + end of a reference line ON the outline (pattern splits) -> click the side to pleat. (OFFICIAL md/51752931944857, clo/360044081693)
  - Dialog: Type Knife/Box/Accordion; Number; Depth (folded depth); Interval; (CLO) Create Notch; Reverse Direction;
    Outside/Inside fold angles — "the larger the difference, the sharper/flatter the fold".
  - An already-sewn edge re-sews automatically. A pleat cannot cross a segment point (red error): delete or convert non-corner points.
    (also PRACTITIONER rd/CLO3D/1gwq6o1#lybu4co)
  - 2025.2 preview is live and non-destructive. (SNIPPET https://digitalproduction.com/2025/11/18/marvelous-designer-2025-2-metahumans-pleats-keyframes/)
  - On curves (sleeve caps) diagonal pleats error out past ~1 inch; pleat, then edit/shorten the internal lines. (OFFICIAL staff cloc/41937281679897)
- **Pleats Fold** (assign angles to drawn internal lines): click, drag across the lines, double-click -> type.
  - Colours: MD-EN yellow = outside 0°, light-blue = inside 360°, none = 180°; CLO red outside / green inside; MD-JA page has a typo.
  - "Lines per pleat" 2 or 3 (choose 2 if the 180° lines are not drawn). (OFFICIAL md/47358364299033, clo/360000459348, clo/115000307468)
- **Pleats Sewing** (grouped every 3 segments):
  - Needs SEGMENT POINTS where internal lines meet the outline: select lines > right-click > Extend/Trim & Add Point > to Pattern Outline.
    (OFFICIAL staff mdc/48270821242777; official video description yt/MczNdvzegRE)
  - Sew the paired (band) edge FIRST, then the pleated edge in the same direction; pleated:paired line count 3:1. (OFFICIAL clo/360000469607)
  - Accordion -> M:N Free sewing; Enter = self-sew the pleated edge only. (OFFICIAL clo/360000469607, FG24 p.27; PRACTITIONER VERS)
  - It sets edge seams to Turned automatically; freehand seams must be set Turned manually. (OFFICIAL staff cloc/16785709373337)
- Budget: pleated edge ≈ 3x the band ("1:3 ratio"). Box-pleat bunching check: (total pleated top length)/3 must equal the band length;
  bands are straight rectangles. (OFFICIAL staff mdc/48271990994713; PRACTITIONER mod cloc/900002405326)
- Pleat math (sewing ref): flat width = finished + n x 2 x depth (knife) or n x 4 x depth (box); knife reaches 3x when depth = visible width.
  (PRACTITIONER https://fabricformula.com/pleat-calculator/)
- Elastic on a pleated waist roughly doubles the take-up; recompute or drop it. (OFFICIAL staff mdc/48271990994713)

### 2.2 Pleat recipes with numbers
- VERS (CLO 6 / MD 10):
  - Band 50 x 5 cm (frozen) + panel 150 x 50 cm; 14 lines 10 cm apart via Offset as Internal Line ("a number divisible by 3 plus 2").
  - Extend/Trim & Add Point -> Pleats Fold: knife = 3 lines/pleat, 180° reverse folds; box = 3 lines bent 90°; accordion = 2 lines, 90° opposite.
  - Pleats Sewing like M:N free sewing: band bottom L->R, then panel top L->R; not for accordion. (PRACTITIONER VERS)
- poya666 MD7.5 (JP): belt -> pleat panel = belt copy at width 300% -> internal lines (middle) with 14 divisions -> add division points
  on the outline -> Pleats Fold, knife, 3 lines -> Pleats Sewing belt->pleats -> Freeze belt, Strengthen pleats -> simulate -> unstrengthen.
  (PRACTITIONER https://poya666.blogspot.com/2018/07/marvelous-designer-7-for-steam.html)
- SOUP manual knife pleats (no pleat tools):
  - Band 220 mm uniform-split into 10 x 22 mm; panel 660 mm split into 30; lines on 2 points, skip 1, repeat.
  - Alternate fold 0 / 360 (0 = interiors meet, 360 = exteriors meet; swap to flip direction); duplicate for the back.
  - Sew in 3 rounds: A->X, B->B3...; then REVERSED A->A1, B->B1...; drape; then A->A2, B->B2... (PRACTITIONER SOUP)
  - JP variants: small panel bottom 4 segments, large 12; sew one upper segment to three lower, alternating; pin the top before sim.
    (PRACTITIONER PERK p=1902, https://playfulwanderer.net/3dcg/3dcg-tips/marvelous-designer/minitips/)
- KR CLO knife skirt:
  - Band 5-10 cm high x half waist; panel 80 cm high x 3x band; offset lines every 3 cm (= very dense; wider = looser).
  - Pleats Fold from the 2nd line so the side seam stays sewable; 3 lines/pleat; mirror-paste with sewing.
  - Place with the GIZMO, not arrangement points (points curl it into a self-intersecting tube).
  - Strengthen all -> sim -> unstrengthen -> PD 5. (PRACTITIONER nb/lovelyjoi/221564271545)
- KCI knife-pleat study (3 lines/pleat):
  - Outer ≈0° + inner ≈360° = sharpest, straightest, flattest; 100° / 260° / 180° = softer, fuller, rhythmic. (PRACTITIONER KCI-PLEAT)
  - Crisp but real edge: lines 1-2 mm either side of the outer fold at ≈160-180°, centre line 0-50°, "show sharp" OFF (local mesh density).
  - Remove gaps between stacked plies: collision 2.5 -> 0.5 mm, avatar surface distance 3 -> 0 (risk: waist slides without a band).
  - Without a band, sew the folded waist with Segment Sewing.
- Box pleats from DXF (KR CLO): Trace base lines -> internal lines -> Pleats Fold Box, 3 lines, reverse -> mirrored copies inherit folds ->
  Free-sew pleats to the yoke -> M:N sew belt to yoke -> Strengthen all, sim, unstrengthen -> merge CF seam. (PRACTITIONER nb/lovelyjoi/221610263242)
- Inverted box pleat: vent fold-in 0° (backs touching), crisp edges 360°, some seams Turned; CF insert 50 x 600 mm example.
  (OFFICIAL staff cloc/26094753610649; PRACTITIONER nb/dhyeok0121/222450172951)
- Single small pleat / pintuck: two internal lines at 0° and 360°, converging to a point if it should lie flat at one end.
  (PRACTITIONER mdc/48284865732377; OFFICIAL staff mdc/48272370918553)
- Pressed creases / sunray: 2026.1 Variable Fold Angle tapers from the set angle to 180° (⇄ swaps ends; symmetric lines mirror).
  (OFFICIAL md/59783425428121)
- Official circle-skirt video builds accordion pleats from internal lines + fold angle + PRESSURE. (SNIPPET yt/mx7RGiT-ptc)
- School-uniform reference (sewing ref): 2" centre box pleat + 25 knife pleats of 1.5" (3" fabric each), panel 82" x 24", band 5" wide,
  pleats edge-stitched 3" down; an MD artist's mini used 16 knife pleats.
  (PRACTITIONER https://lucerosewingcorner.com/2021/05/29/usagi-tsukino-seifuku-build/, https://www.deviantart.com/anniemuse/art/Pleated-Mini-Skirt-Pattern-in-Marvelous-Designer-875656737)

### 2.3 Keeping pleats crisp; pleat fixes
- Strengthen before simulating; raise Fold Strength above the default 5 ("near 5 looks realistic"); Fold Rendering ON. (OFFICIAL staff cloc/4418790309273)
- Practitioner crispness settings:
  - Crest 0° / valley 360° at strength "100", each vertical line drawn SEPARATELY (split lines can't take separate angles). (PRACTITIONER cloc/360049242653)
  - Tucks: centre line 360°/100, folded edge 0°/100, third line as a guide; freeze bodice, strengthen skirt while folding. (PRACTITIONER rd/CLO3D/1d26qe1#l68cyxx)
  - Several parallel offset lines a few mm apart at ~240° for a sharper crease. (PRACTITIONER rd/CLO3D/1l9ev4v#mxew39r)
  - Floating/z-fighting pleats (hakama): denser fabric, sew pleats manually, switch GPU -> Fitting (Accurate Fabric). (PRACTITIONER rd/MarvelousDesigner/1btjtnv)
- Deactivate (Pattern & Sewing) keeps pleats/slits from collapsing; Set Sublayer on self-folding seams; Solidify to lock the result.
  (OFFICIAL md/47358273409945, md/47358171818521, md/47358310357529)
- Gravity 0 while forming pleats is not enough on its own (result came out limp). (PRACTITIONER https://akuruhirennsuke.hatenablog.com/entry/2018/04/22/115454)
- Wrong side: deactivate pleat sewing -> Pleats Fold again with Reverse Direction -> Strengthen -> Reset 3D Arrangement (Selected).
  (OFFICIAL staff cloc/360000849087)
- Soft/organic pleats: pleat, simulate, then DELETE the pleat lines and re-simulate. (PRACTITIONER rd/CLO3D/1vuyvo2#p57q7iu)
- Stitched-down pleat tops: free-sew the top part of each pleat (staff) or Line Tack on Garment; sewing silently fails if an internal line
  lies exactly on the outline or red internal lines overlap black outlines. (OFFICIAL staff mdc/48272869009817, cloc/20774466966297; md/47358252467993)
- Cartridge pleats: a couple of rows of sewing through the pleated area, or stitch each pleat top to the band. (PRACTITIONER rd/CLO3D/1oth8x3)
- CLO auto-pleat notches can only be deleted with the Notch tool. (PRACTITIONER JISAKU p=1511)
- Plaid/tartan: right-click pattern > Align Grain X/Y or Parallel to Selected; place with the Edit Texture gizmo.
  KR lecture order: Pleats Fold -> Pleats Sewing -> tidy with Mesh Box selection -> wool -> check texture + grain -> two-layer band ->
  merge -> "check alignment". No numbers found. (SNIPPET md/47358423478169; PRACTITIONER nb/aboyinblue/223837970166)

### 2.4 Circle, flared, A-line, pencil, tiered, waistbands
- Flare principle (official MD Japan): never just lengthen the hem; curve the waist (Curvature tool) so the piece is a ring sector;
  flare type follows the angle. (SNIPPET yt/baAJscj5mh0)
  - A-line/flare from a straight skirt = Slash & Spread at the dart; several small spreads beat one big angle; Slash & Spread accepts
    typed distance + rotation angle. (OFFICIAL md/47358405908633; PRACTITIONER nb/dhyeok0121/222450172951, https://www.versluis.com/2021/01/clo-slash/)
  - Flare memo: rectangle waist x length, split the top into 3, open the edge lines outward ~half the centre spread.
    (PRACTITIONER https://zenn.dev/gogorabbit3939/scraps/fd7a848b481f7b)
- Circle skirts:
  - Radius (sewing ref): full r = W/2π (W/6.28), half W/π, quarter W/1.57; cut ~1/4" smaller. (PRACTITIONER https://sewguide.com/circle-skirt-calculator/)
  - KR MD 360°: circle radius 800 mm; inner circle circumference = band waist (670 mm); Trace, cut the centre, Free-sew band to inner circle.
    (PRACTITIONER nb/dhyeok0121/222450172951)
  - Spiral tool with Offset 0 makes a ring pattern; Ellipse dialog accepts diameter/radius/circumference. (OFFICIAL FG24 p.17)
  - Official 360°/720° videos: circle -> cut waist -> arrange/sew -> adjust Bending + grain line -> pleat look via internal lines.
    (SNIPPET yt/mx7RGiT-ptc, yt/PECRIkc9jTs)
- Wide skirts: MD Korea controls spread with Strengthen, Pressure and Wind. (SNIPPET yt/hAg132ZfSsY)
- Flared 9.5: change side-line angle; move waist side points down 20-30 mm; match CF lengths; widen back; Smooth Curve the waist. (SNIPPET yt/hblDOfk1owg)
- Lengthen hems with right-click Extend Outline (fewer errors than dragging points), then extend the seam with Edit Sewing. (PRACTITIONER JISAKU p=1106)
- Basic skirt (official 5 min): band -> sew -> simulate + FREEZE band -> body -> sew -> sim. Pencil: belt -> Strengthen + sim -> skirt.
  (SNIPPET yt/BkPDwtBr7Ps, yt/u5zEqRo_I_k)
- Tiered (KR MD): short A-line; points dividing the hem into 4 equal lines + 3 internal lines front/back; frill width = 2x its attach line,
  height = tier + 20; Elastic 100 on attach lines so it still reads A-line. (PRACTITIONER nb/dhyeok0121/222450172951)
  - Tier gathers 1.3-1.4x so the hem doesn't cling (CLO, JP). Sewing ref: each tier 1.5x the one above (1.25x for less volume).
    (PRACTITIONER JISAKU p=1251, https://www.unpickedstudio.com/blogs/pattern-making-blog/creating-tiered-garments)
- Bias cut: Property Editor > Fabric > Grain Direction 45°, or rotate the grain arrow with Edit Texture. (OFFICIAL staff cloc/10934044250649)
- Waistbands:
  - Collapsing band: give it curvature (contoured); straight bands keep the grain for textures. (PRACTITIONER mdc/48275858646297)
  - Turned seam at band bottom + fold line ~5-10° keeps the band from sliding. (PRACTITIONER cloc/360049088253)
  - Belt length: avatar circumference tape (3 clicks) -> rectangle of that length -> "attach to avatar tape". (PRACTITIONER PERK p=14673)
  - Sweatpants-style band wrinkles: tight base band + Bond + Solidify. (PRACTITIONER ROOK-STYL)

### 2.5 Petticoats, tulle, structured volume
- Tulle stack that worked: Add'l collision 1.0 mm, fabric thickness 0.05 mm, PD 20 -> 5, smaller PD in gathered zones, reduce stacked offsets.
  (PRACTITIONER cloc/360043722794)
- Tutu: 2-3 circle layers, circle waist slightly longer than the band, stiff low-stretch fabric (organza, canvas). (PRACTITIONER rd/MarvelousDesigner/1j7992l#mgwam7b)
- Build order (official wedding dress): petticoat -> structural ruffles -> main fabric -> silhouette -> decorative ruffles -> bodice ->
  sleeves; later "resetting layer values". (SNIPPET yt/_NQ18eKr7HM; PRACTITIONER rd/CLO3D/1mf80cm#n6hehmt)
- Pannier sewing ref (JP): 2 tulle tiers, first 10 cm from the top, second midway; gather rows 0.5 and 1.5 cm; casing folded 3 cm.
  (PRACTITIONER https://yousai.net/how_to/bubunnui/bubun_skirt/panier)
- Hoops/panniers in MD: Freeze a hoop pattern; or thicken a pattern, export OBJ, import as AVATAR and drape over it; or stacked ruffled
  underskirts with a corset. (OFFICIAL staff cloc/900003087343; PRACTITIONER cloc/360043551614, ROOK-NINA)
- Puffed band that won't stand: rigid Bond preset in the area that bends out. (PRACTITIONER mdc/48276681183385)
- Presets: V2_Cut_Sew_Knit_Mesh_Tulle_1, V2_Woven_Organza_1, _Taffeta_1, _Chiffon_1, _Georgette_1. (OFFICIAL local library)

---

## 3. Pants / shorts
- Sewing order (sewing ref): inseams -> crotch seam in one pass (back waist -> crotch -> front waist) -> side seams. Pleated pants:
  pleats first, then the crotch section by section, never sewing a span twice.
  (PRACTITIONER https://www.stylearc.com/magazine/sewing-tutorials/how-to-sew-pants-leg-crotch-and-side-seams/, rd/CLO3D/1mghllu#n6pkwz2)
- MD basic flow (JP): rectangle -> points into one leg -> line sewing -> Symmetric Pattern (copies seams) -> place -> reverse crossed seams ->
  simulate; sliding down = waist too wide -> fix -> re-place all. (PRACTITIONER POCHI marvelous-designer-zubon01)
- Waist first as the anchor, tighten it last; Freeze fixed parts. (PRACTITIONER nb/kooysjm/222140781562)
- Fit: crotch pinching/gathered look = more crotch depth + upper-thigh room; pulling into the seat = crotch-saddle shape;
  Line (Avatar) tool helps a snug draft. (PRACTITIONER rd/MarvelousDesigner/1f46vwz, mdc/48273576223129)
- Stop sliding: resize the waist with the circumference tape; Seam Taping on waist edges; Shrinkage weft <100.
  (PRACTITIONER POCHI marvelous-designer-zubon2)
- Official pants series (9.5): Wide ("pin the entire line"); Tight ("vertical lines at centre points", "hem completely tight",
  "Shrinkage weft 110"); Athletic (pockets, elastic waistband, wrinkles). (SNIPPET yt/DrOjhwVbpmA, yt/4M0rhKkFSR0, yt/pA5xxRqRoMw)
- Elastic Waist Pants (MD11): band -> legs -> ELASTIC + PINS -> band LAYER CLONE -> pocket. Harem pants (2026.1): separate waist and hem
  parts -> fit rise -> pleats -> delete internal lines to tidy wrinkles -> fix inseam/hip -> spread for volume. (SNIPPET yt/1ojG9Qs_6xo, yt/bfPvt7385mA)
- Trousers (MD Japan): trace -> sew -> place + sim -> Roll Up hem -> back pockets -> front pockets -> stitches -> denim. (SNIPPET yt/XwfiAJJE7eY)
- Volume: widen the pattern (pleated trousers: widen the block in X, then 1-2 hip darts); never Pressure for baggy pants (balloons).
  Block at PD 12-15, finish 3-5. (PRACTITIONER rd/MarvelousDesigner/1jfi7t0, rd/MarvelousDesigner/12yqsec,
  https://80.lv/articles/creating-animation-ready-clothes-simulation-in-marvelous-designer)
- Creases: internal line + fold angle/strength; 2026.1 Variable Fold Angle for a front crease fading out. (OFFICIAL md/59783425428121; PRACTITIONER POCHI zubon2)
- Elastic waistband puffing (CLO staff): remove elastic from the band bottom; Turned seam on top; PD 5; same elastic ratio on band bottom
  and pant top; raise 3D seamline intensity. (OFFICIAL staff cloc/360000910667)
  - Finer gathers near the band: CLO Shirring (local mesh) over ~3 cm instead of lowering global PD. (PRACTITIONER cloc/4406712161817)
  - Fold-over elastic: don't encase; sandwich with collision ~0.5 mm + Set Sublayer. (PRACTITIONER cloc/5184911099673)
- Fly: fly + underlap pieces, fold lines, Select Mesh to stiffen, zipper lines then Zipper tool; misbehaving fly cover = 3 tacks.
  (PRACTITIONER https://www.fashiontoolbox.co.uk/resource/how-to-insert-a-fly-zipper-in-clo3d/, rd/MarvelousDesigner/1p6p8ne)
- Hardware (KR jeans): belt loops 13 x 60 mm x5, top/bottom seams Turned, Superimpose (Over); waistband fold line 90° with sharp rendering;
  button 15 mm, hole 18 mm. (PRACTITIONER nb/3d_maker_hye/222856168278, nb/dhyeok0121/222450172951)
- Pockets:
  - Official kangaroo pocket: inverted-trapezoid internal line -> Clone as Pattern -> Superimpose -> Merge CF -> delete opening sewing ->
    internal lines 5 mm (11 mm at the opening). (OFFICIAL note/n6079028a382b)
  - JP three types: internal line -> Trace partial copy -> sew -> Superimpose; slit = cut & sew at two points; patch = offset outline;
    cargo crease too sharp -> fold strength/rendering 0. (PRACTITIONER POCHI marvelous-designer-zubon3)
  - Cargo: split the leg to create a pocket seam; elastic cuff. Pocket must be on the SAME layer as the pants (else "eaten").
    (PRACTITIONER https://blog.idlepigeon.net/making-clothes-with-marvelous-designer/, rd/MarvelousDesigner/1oirlnv)
- Tucked shirt: freeze shirt, pants Layer 1; for animation cut the shirt bottom and sew it INSIDE the waistband; heavy bodies: a hidden
  tank top sewn to the band holds pants up. (OFFICIAL cloc/360000993947, staff mdc/48272473446937; PRACTITIONER mdc/48273050596377)
- Roll Up hems: 1-3 rolls x 10-200 mm on unsewn tube openings; PD forced to 10. (OFFICIAL md/47358444385689)

---

## 4. Dresses (princess seams, bodice/skirt joins, gathered waists, tiers)
- Joins with unequal lengths: M:N (N divided in proportion to M) or 1:N (single segment split equally); gather = sew the longer edge to
  the shorter. Synthesis: gathered skirt waist ~1.5-2x bodice waist (ratios §6). (OFFICIAL md/47358238742553, md/47358225900825; UNVERIFIED ratio)
- Official Shirring Dress order: gravity off / freeze / deactivate -> import -> split line -> measure -> WAISTBAND -> place -> SHIRRING ->
  skirt -> back bodice -> SEAM TAPE. Gathered midi: prep -> gather sim -> Slash & Spread fullness -> refine -> ELASTIC.
  (SNIPPET yt/MXJXEEk3VNQ, yt/fJ-ZwSlQu7Q)
- Kimono (official, full text):
  - Body FROZEN while a STRENGTHENED collar rectangle (= neckline length) is Free-sewn segment by segment. (OFFICIAL note/n52563cc6103a)
  - Obi interfering -> body Shrinkage 80, simulate, back to 100.
  - Horizontal internal lines + Cut & Sew on body panels for cleaner wrinkles; obi Solidify + Elastic on body edges (tune ratio).
  - Turned seams on sleeves; final PD 5; obi detail = Layer Clone (Over) -> unclone -> shorten -> re-sew sides -> Seam Taping.
- Belts:
  - Tighten garment with Shrinkage weft, build belt, Freeze belt, restore 100%. (OFFICIAL staff mdc/48272242068249)
  - Or scale belt warp/weft 100 -> 80 -> 70% while simulating; belt 0.2-0.5 cm shorter, Layer 1, high-friction preset, gravity off while tying.
    (PRACTITIONER cloc/360033282773)
  - Heavy gathers dragging under a belt: sew belt, sim, delete stitches, sim again with the dress frozen. (PRACTITIONER cloc/360038249414)
- Layer discipline: one layer at a time, freeze finished layers (shirt/pants -> corset -> cape); Steam brush removes unwanted folds;
  PD 15 working / 5 main / 3 small details. (PRACTITIONER ROOK-GAMES, ROOK-NINA)
- Official gown streams (order only): bodice -> mermaid -> train -> WAIST CINCHER / corset layers -> gathering; sleeves -> volume ->
  scalloped edge -> CAPELET -> train pleating; Edwardian nightgown: bishop neckline, broomstick/tree-bark pleating, elastic, strengthen,
  mutton sleeve, solidify. (SNIPPET yt/12AUGkzFv-c, yt/IUpr6pJd-6w, yt/Us3VJhQQYG8)

---

## 5. Jackets / coats / hoodies

### 5.1 Hoods
- Official street hoodie (MD 2026.0, full text): (OFFICIAL note/n6079028a382b)
  - Trace the hood half, place left of the head, sew the hood bottom curve to the neckline (keep the BACK neckline shallow).
  - Symmetric Pattern (with Sewing); sew the crown/back seam BOTTOM -> TOP on both sides (same direction prevents twisting).
  - Face edge: Offset as Internal Line 30 mm. Drawstring: rectangle + equal-length internal line under the hood edge, sewn, symmetric.
  - Inner hood colour: Layer Clone (Over). PD 10 for wrinkles, hem Add'l thickness 3, final PD 5.
  - If a sleeve sim fails, Strengthen and pull it; heavy scenes: deactivate/freeze other garments; too soft: enable interlining (Bond).
- Head-traced hood: head-size rectangle on head arrangement points -> Translucent -> Line (3D Pattern) traces head + collar line ->
  convert to internal shape -> cut. 3-panel conversion to kill back wrinkles: offset hood outline 100 mm, cut, sew a centre rectangle
  of the same length. (PRACTITIONER SIGG)
- Hood down: re-drape the pattern in the down position (don't pull it down after it drapes on the head); fold line then rendering off;
  Select Mesh to move groups; final PD 5. (PRACTITIONER cloc/360019508934)
- Hood staying put in fast animation: hood-only fabric copy with more damping/friction/weight; Tack on Avatar with a long thread;
  Bond a heavier layer; or Solidify the down shape. (PRACTITIONER mdc/48274307799193)
- Cord/drawstring: ~2 mm strip with render thickness >=5 mm reads round; zip hoodie drawstring hole 12 x 150 mm, offsets 15 mm, render 1.0.
  (PRACTITIONER cloc/360043879233, nb/bgozmn/223603246677)
- Hood/coif folding at the neck: enlarge for head depth, quilt + Layer Clone for structure, denser fabric. (PRACTITIONER mod mdc/48274960593561)
- KR hoodie: Fold Arrangement on front and hood edges before sim; Thickness-Rendering ~1 mm; knife-sharp folds -> Fold Rendering ~5%.
  (PRACTITIONER https://lilys.ai/ko/notes/744974, AI transcript summary)

### 5.2 Collars and lapels
- Shirt collar anatomy: stand (vertical, stiffest: Bond and/or Strengthen; preset S_Collar_with_Interlining) + fall (stiffened less);
  both CURVED ("banana" — a collar is a cone), not straight; collar PD ~5 (8-10 + quad mesh also reported smooth).
  (PRACTITIONER mods mdc/48273970379161, mdc/48277038258585, POCHI marvelous-designer-shirts2; OFFICIAL nb/clovir21/220304939848)
- JP shirt collar draft: start from a 150 mm wide rectangle, Unfold Symmetric Editing, extend 15 mm front overlap, then spread.
  CLO shirt: stand (台衿) and upper collar (上衿) joined with multiple free sewing; cuffs closed with a tack.
  (PRACTITIONER https://note.com/bd_publishing/n/n7954ebb5749c, https://note.com/ryo_hsl/n/n2aa5b752835d)
- Collar won't fold / pops up:
  - Default 180 = flat; set the fold-line (or seam) angle to 0 or 360 (which one depends on face/sewing direction; test the slider).
    (PRACTITIONER mod mdc/48277232788249, JISAKU p=1010)
  - Move the fold line to where the collar self-folds and extend the fall instead. (same)
  - Checklist: no stray Pressure; collision ~1.5 mm at human scale; not a stiff preset; Solidify off; enough fold strength. (PRACTITIONER mdc/48273576223129)
  - Collar wrapping wrongly in a layered stack: right-click the collar > Reset Arrangement (that part only), re-simulate. (PRACTITIONER PERK p=2627)
- Fold Arrangement for collars/cuffs: sim OFF, click line, rotate red/green gizmo; Strengthen first when folding upward against gravity;
  Pins help turn collars, lapels, cuffs. (OFFICIAL FG24 p.24, md/47358260153881, md/47358146159769)
- Natural roll instead of a paper crease: Fold Rendering off, or Solidify then delete the line; partial fold = internal line not full length.
  (OFFICIAL staff mdc/48276748288153, mdc/48272242068249)
- Standing/mandarin collar: Strengthen (staff-recommended). Band collar = neckline-length rectangle, Unfold, sew; stand/loop collar =
  rectangle extending the neckline; edge thickness via Add'l Thickness-Rendering. (OFFICIAL staff mdc/48273060385561;
  PRACTITIONER nb/dodaik/221598198228, https://soysoftware.sakura.ne.jp/archives/3276)
- Open collar control: Tack between the two top-button positions, then adjust the tack thread length. (PRACTITIONER mdc/48273576223129)
- Turned edges: don't sew right-sides-together and turn; use Curved Side Geometry / Double Sided or Layer Clone (Over).
  Never stack 4 plies on a lapel. (OFFICIAL staff mdc/48272376736153; PRACTITIONER cloc/360033634853)
- Lapel won't fold (CLO staff): reset fold angles to 180 -> lapel-facing seams Turned -> Strengthen both panels -> sim -> fold ->
  keep strengthened until settled. Twisting lapel: REMOVE Set Sublayer (faces collide when folded). (OFFICIAL staff cloc/32736330603929, cloc/16332722029721)
- Sewn facing, 8 steps (Pablo): fold lapel + Freeze -> mirror facing -> Clone as Internal Shape on the front -> sew facing with Turned seams ->
  lower collision on facing/front -> Superimpose Under -> Bond the facing. (PRACTITIONER cloc/360033634853)
  - Fast variant (ottoline): one-piece front with folded lapel at collision 2.5 -> internal line + Cut & Sew facing -> Layer Clone (Under)
    -> merge front, front Layer 1 -> collision 1 mm, render ~1 mm -> Bond/Skive facing -> Strengthen + sim.
- Tailored-collar numbers (KCI, real fitting): DB jacket overlap 10 cm, collar 4.5 cm, stand 3 cm, lapel 8.5 cm; collar "laying amount"
  6.5 cm rated best (more = wrinkles neckline->lapel; less = collar lifts, seam shows). (PRACTITIONER KCI-COLLAR)
  - Muslin draft: laying 6 cm, stand 1.9 cm, lapel 8 cm, back collar 7.3 cm, roll line 1.91 cm outside SNP; shoulder +1.8 cm and chest
    +0.8 cm for the roll shortfall. (PRACTITIONER KCI-SLEEVE)
  - Under-collar 0.2 cm smaller than the top collar (sewing ref). (PRACTITIONER https://maisondeas.com/tailored-collar-tutorial/)
- Bond presets: Fusible (Lapel) wefted 30 gsm; (Common) tricot 47; (Nonwoven) 40; (Nonwoven_Small Parts) 32;
  Reinforcement (Pocket Bone) 38-42; (Undercollar) hair cloth 180. Same set for Seam Taping. (OFFICIAL clo/115000574207, md/47358218656921)
- Variable Fold Angle could fade a roll line toward the break point. (UNVERIFIED use of md/59783425428121)
- Placket/collar puffing: fold line with Fold Rendering off, PD ~3, collision ~0.2 mm. Puffy round neckband: lower skin offset, collision 0.
  (PRACTITIONER cloc/360036825653, cloc/23900391018265)
- Sailor collar: no MD-specific source found; sewing ref overlaps front/back shoulders when drafting. (PRACTITIONER https://yousai.net/how_to/bubunnui/collar/seizu_sailor)

### 5.3 Sleeves, caps, cuffs, plackets
- Lengths: cap seam ≈ front + back armhole ("close, not exact"); add points / use Match 2D Pattern Measurements to equalise.
  (PRACTITIONER cloc/360045781713, PERK p=1806; OFFICIAL md/47358409839001)
- Order: sew armhole-to-cap first, simulate, then the underarm seam. Caps need inflection points.
  (PRACTITIONER https://www.linkedin.com/posts/apoorva-a-714822241_how-i-attach-sleeves-in-clo3d-aka-trust-activity-7435321286173618176-EKvP, cloc/360045781713)
- Armpit holes/wrinkles: PD 2 is too low for a draping sim — raise to 10 until it drapes, then lower; don't Strengthen. (PRACTITIONER cloc/360045781713)
- Underarm gathers: check with skin offset 0 + collision 1; keep sleeves on another layer until posed; sleeve PD one step finer than the body
  (body 8 -> sleeve 5). (OFFICIAL staff + PRACTITIONER cloc/26173555128601)
- Pose: never tailor on arms-out avatars; draft arms down / A-pose (T-pose makes cap height hard); arms raised need extra underarm cloth
  or gussets; Steam can cheat stretch over the shoulder. (PRACTITIONER mdc/48276437801113, Yoyogi Mori spotlight 909ee3d406ce44c9802e41562415ab25)
- Cap height logic: high cap = crisp shoulder, little ease (jackets); low cap = soft dropped look (tees, sweats); front armhole slightly
  deeper; loose fit = widen body + LOWER cap. (PRACTITIONER https://cgworld.jp/article/202603-fashion-2.html, SNIPPET blog.naver.com/hello8947/223820836814)
- Cap numbers (real sewing): armhole depth B/4-1 with cap height AH/3 scored best (industry AH/3+1); cap ease example 1.7 cm total,
  10-20% near the top notch, 30-40% on mid sections; generic woven set-in ease 3-5 cm. No MD-specific ease values found.
  (PRACTITIONER KCI-SLEEVE, https://yousai-blog.com/sodeaijirushi; SNIPPET https://sewcalcs.uk/garment-construction/sleeve-ease-calculator/)
- Seam Tension type "Ease" (いせ込み) adds slight allowance for unequal lengths (soft); "Stretch" adds none (tight). (OFFICIAL md/47358171818521)
- Two-piece sleeves into one armhole: M:N sewing. Kimono-type: lift the shoulder joint (Show Avatar Joints) before sewing; free-sew sleeve
  sides in the same direction, underarm only half the sleeve. (OFFICIAL FG24 p.13, note/n52563cc6103a)
- Armhole reinforcement: Elastic ratio 100 on armhole seams. Tailored sleeve-head piece colliding: that piece alone Layer -1.
  (PRACTITIONER ROOK-NINA, nb/lifefashion97/222604867845)
- Raglan / bell / drop-shoulder (official, order only): knit top -> RAGLAN sleeve -> merge pieces -> bell sleeves -> cuffs -> collar -> rib;
  bell sleeve via Slash & Spread; MD11 dropped-shoulder hoodie. (SNIPPET yt/9_YhOsE0P4g, yt/__1XFLOTwCE, yt/N0V41rsWVDM)
- Cuffs and hem bands:
  - Official: cuff = Offset as Internal Line 50 mm -> Cut & Sew -> square + reduce width; hem band = Extend outline 60 mm -> Cut & Sew ->
    reduce width. (OFFICIAL note/n6079028a382b)
  - Sleeve end fold: centre internal line at 0° for a crisp edge, bending ~70 for a rolled look; sew folded edges together. (PRACTITIONER PERK p=2705)
  - Folded cuffs flipping: Strengthen before folding; Turned seam + Sublayer Back; wrist fold line 0° with higher strength; Bond;
    render thickness ≈ fabric thickness; Double Sided short edges. (PRACTITIONER cloc/900003087483, cloc/900003362363)
  - Inner hem strip: seam Fold Strength 10 / Fold Angle 100 (slightly inflated, thicker look); Superimpose (Under) if distorted. (PRACTITIONER GLAD)
  - Elastic band: rectangle ~1.5x the opening, 3 offset internal lines, Elastic on outlines + internal lines, add puckering. (PRACTITIONER cloc/360000772548)
- Rolled-up sleeve: fold lines (Internal Polygon) -> Fold Arrangement without crossings -> place cuff -> Strengthen + sim -> unstrengthen ->
  sew placket under the sleeve; or start short, box-pin the hem, lengthen in 2D step by step, then Solidify. Official Roll Up for tubes.
  (PRACTITIONER cloc/360000423308, https://www.renderosity.com/forums/threads/2941873; OFFICIAL md/47358444385689)
- Elbow/forearm folds: excess length + PD 5; an elastic hem at the biceps forces the crease. (PRACTITIONER rd/MarvelousDesigner/1axx4zs)
- Plackets/buttons: buttons through two plies = "number of patterns to sew" 2; for stability skip Fasten and sew offset internal lines
  (e.g. 30 mm x3) then lay buttons on top; buttons made from Internal Circle (3 points) sew better.
  (PRACTITIONER nb/bgozmn/223610873496, POCHI marvelous-designer-shirts1, nb/ebys_/223140738932, PERK p=2723)

### 5.4 Linings, layering, closures
- Lining/facing (official chain): Layer Clone (Under) for lining/facing -> seam Fold Strength 0 -> Turned for flush 2-ply edges ->
  Press for puffed edges; Superimpose Over/Under/Side for already-sewn facings, cuffs, collars.
  (OFFICIAL md/47358338558745, md/47358411649305, md/47358411103001, md/47358342363929, md/47358389619481)
  - Flip surface to colour inside/outside; lining presets Interlining_Acetate_Lining (jackets), Interlining_Polyester_Satin_Lining (dresses).
    (PRACTITIONER https://ppsd.tistory.com/90, nb/rightmode/223116657196)
- Layered uniform unstable: layers follow normals, folds destabilise -> turn off Layer values and freezes, check hidden garments and big
  skin offsets. Layer Clone gap closes on simulate (else reduce thickness). (OFFICIAL staff mdc/48267221899545, mdc/48273118074009)
- Tangled overlaps (CLO, JP): Cut & Sew the part, raise the top piece's layer by 1, drag mesh apart with sim stopped, simulate,
  layer back to 0, Merge the cut. (PRACTITIONER JISAKU p=1113)
- Zipper: draw start -> end (= zip direction), double-click; second side snaps to equal length at the blue dot; unzip by dragging the
  slider with sim OFF; Edit Zipper equalises lengths; CLO open-front = untick Lock on the tape; 2026.1 style: extension, tape PD,
  seam fold strength/angle. (OFFICIAL FG24 p.29, md/47358168494745, md/51757259179545; PRACTITIONER JISAKU p=1218)
  - Game art: zipper tape as texture/normal, slider as mesh; MD zipper as placement guide only. (PRACTITIONER nb/ebys_/223222420501)
- Open jacket hem/vent: fold along fold line in 3D + Turned seam; pins + tacks for vent overlap order. (PRACTITIONER nb/bgozmn/223610873496)

### 5.5 Puffers, leather, coats, capes, shoulder pads
- Puffers (all PRACTITIONER unless marked):
  - Internal lines -> Layer Clone (Over) -> Pressure -30 lower / +30 upper; Nylon Featherweight with raised bend stiffness. (SIGG)
  - Segment internal lines with Elastic strength 10 / ratio 86, Cut & Sew, inner/outer layer, Pressure 1-5. (ROOK-STYL)
  - Layer Clone (Under), +20 top / -20 bottom, Elastic 97-99% on quilt lines; placket collision 1.0 or 0.5-0.2, never 0. (cloc/360021129534)
  - Pressure minimum ±1; ~±10 for large chambers, ~±15 small. (OFFICIAL staff cloc/4404012517657)
  - Quilt lines BEFORE cloning so sewing is cloned; normals inward (Flip Normal); layers 0/1 then 0; GPU then CPU; PD 20 -> 10. (mdc/48273505364889)
  - KR: Elastic 97-100 on shell lines (more distorts); nylon preset or lower bending or it won't puff; cloned panels thickness 10, PD 5.
    (nb/soohyunro/221740012276, nb/dodaik/221598198228)
  - Padding without pressure: middle offset layer with collision = wadding thickness. (cloc/4404012517657)
- Leather jacket: higher PD is fine if sculpting later; denser topology at the collar break line; seams read better with an offset
  internal line beside the seam given a fold angle; official order: body -> zipper line -> collar -> sleeves -> Binding -> lining colour ->
  pockets. (PRACTITIONER 80LV-DJ, mod mdc/48273322264217; SNIPPET yt/oLjv8ZyT030)
- Shoulder pads: 3D Pen on avatar -> Freeze -> layer above -> leave armhole edge open -> Pressure 1-2 -> internal fold ~100° -> Press;
  or library pads (Female_4mm) sewn/tacked; real overfit pad 16 cm x 8 mm. (PRACTITIONER cloc/360028624214, nb/lifefashion97/222604867845, akzmwpdl.tistory.com/334)
- Capes: simulate in MD on the real motion (Mixamo computes no cloth); order shirt/pants -> corset -> cape; zero gravity while drafting
  avoids pose creases. (PRACTITIONER mod mdc/48274281215513, ROOK-GAMES, https://www.marvelousdesigner.com/en/learn/userspotlight/post/9aba618a803e4e5eb7adb3f7ac375ee9)
- Animation hold-downs: avatar pins + "attach all pins to avatar", avatar tape on skirt waists; gravity ~-2400 (vs -9800) plus time-stretched
  frames reduced stretching. (PRACTITIONER https://usagi-meteor.com/marvelous-designer-cloth/; OFFICIAL md/47358452805913)

---

## 6. Gathers, ruffles, frills, shirring/smocking, puff sleeves, bows
- Gather ratios:
  - Sewing ref: 1.5:1 light, 2:1 standard, 2.5:1 full, 3:1+ very full (go up a tier for stiff/heavy fabric); strips 1.5-3x the seam.
    (PRACTITIONER https://hemandthimble.com/gathering-ratio-calculator/, https://stitchcoach.blogspot.com/2017/01/how-to-estimate-ruffles-and-gathers.html)
  - CLO pattern-maker: 1.3-2x the attach line; thick/stiff (twill, velveteen) 1.5x, thin (sheeting, crepe de chine) 2x, tiers 1.3-1.4x.
    (PRACTITIONER JISAKU p=1251)
- MD gathering methods:
  - Split the outline where the gather starts/stops and sew the longer section into the shorter (M:N / 1:N). (PRACTITIONER rd/CLO3D/1565ewc)
  - Points at the gather limits + Elastic on that section; or treat it as a dart "closed by gathering". (PRACTITIONER rd/CLO3D/o947md)
  - Pleat-sewing tool directly on edges (no internal lines) also gathers. (PRACTITIONER https://playfulwanderer.net/3dcg/3dcg-tips/marvelous-designer/minitips/)
  - Test on a big rectangle sewn to a frozen small one; lower Stretch smooths gathers. (PRACTITIONER rd/MarvelousDesigner/wg739s)
- Elastic shirring numbers (KCI, CLO):
  - Ratio 60-75% appropriate; final garment 65% on both outer and inner lines. (PRACTITIONER KCI-PLEAT)
  - Inner lower than outer (65/55) = curved, voluminous gathers; inner higher (65/75) = flatter.
  - Stack 3 shirred copies with layer >=1 or sublayer for puffiness; equal-length edges -> use elastic.
  - CLO "Shirring" display (5.1+, Interval/Height, min 0.1) only refines the mesh along a line. (OFFICIAL clo/360025440553; PRACTITIONER cloc/360038213653)
- Shirring blouse (KR): split neck at the notch, Elastic 100 below the notch + Bond on the neck piece; side shirring = 4 traced lines at
  Elastic 50; PD 20 -> 10 -> 5. Shoulder shirring: change the ratio while simulating; ratio 100 on lines that must keep length.
  (PRACTITIONER nb/jjinsori/222006501094, nb/lovelyjoi/221566023930)
- Smocking:
  - KR CLO: new elastic defaults 80 -> lower to ~60; fabric thickness 0.5-0.7. (PRACTITIONER nb/lovelyjoi/221594197428)
  - North American smocking (KCI): 5 cm grid x10 + 5 cm margin; stitch points = 0.15 cm internal lines; crease lines 0° then Strengthen;
    flower smocking: cross lines 360°, diamond lines 0° 2 cm apart; PD 7 build / 3 final; collision 2.5 -> 1.0; surface distance 3 -> 0;
    thickness 0.27 mm; friction 3. (PRACTITIONER KCI-SMOCK)
  - Smocked waistband: the smocked (top) piece wider than the band; Layer Clone. (PRACTITIONER cloc/360004061528)
- Ruched band that looks puffy: something stiff inside (freeze one side, scale the other); micro internal lines near the elastic line;
  thin nylon, low PD; Solidify then unfreeze for animation. (PRACTITIONER cloc/360033594734)
- Ruffles/frills:
  - Small ruffle pieces need PD ~5; Quadrangulate after design relaxes angular folds; check avatar scale. (OFFICIAL staff mdc/48268679400601)
  - Make a ruffle stand up: raise the ruffle seam's fold angle away from 180 with higher strength; stiffer fabric. (PRACTITIONER cloc/7485903222937)
  - Hang straight: Bending-Warp ~55. (PRACTITIONER https://zenn.dev/gogorabbit3939/scraps/fd7a848b481f7b)
  - Frill: internal line -> Cut & Sew -> sew a longer rectangle, place with Superimpose (Over/Side); sew "a larger horizontal piece to a
    smaller one". (SNIPPET https://cgworld.jp/feature/201903-cgw248-marvelous.html; PRACTITIONER 80LV-DJ)
  - Ruffled arm band: band at arm girth + 2 long strips (zigzag sewing = more ruffle), stiff preset PD 5. (PRACTITIONER cloc/6746503150105)
  - Gathers covered by a smooth binding: build the binding as pattern pieces, not with the Binding tool. (OFFICIAL staff cloc/30460776951065)
  - Very long ruffles: cut in parts and seam them; two-layer ruffle = Layer Clone, keep only the top edges sewn.
    (PRACTITIONER rd/CLO3D/1ixavfw, nb/dodaik/221598198228)
  - Anime "anti-gravity" frills could not be done in MD; modelled in Blender/ZBrush. (PRACTITIONER https://note.com/ameli3/n/n70b6b61fc68a)
- Flounce (KCI): fabric density low enough to float (density 5 ≈ 80 g/m² chosen; 27 ≈ 300 g/m² sags); front flounce seam 360°/strength 20
  showed the inner face, side flounce 180°/5 dropped; add fullness only at the hem (Slash & Spread), no length difference on the joining
  seam; shape by dragging, Tack + Solidify, 180° internal lines to smooth; delete tacks/solidify before final. (PRACTITIONER KCI-PLEAT)
  - CLO flounce: rectangle -> offset lines -> Slash & Spread -> curve points -> sew -> lower PD. (PRACTITIONER cloc/360000806187)
- Puff / bishop / balloon sleeves:
  - Sewing ref puff: 6 slices at the bicep spread 1.5-1.75" each, raise the cap the same. (PRACTITIONER https://dresspatternmaking.com/patternmaking-basics/garment-elements/sleeves/puff-sleeves)
  - JP: ~2x shoulder width gathered into the armhole, pressure up on the shoulder puffs; stylised: "slight pressure" + smaller PD.
    (PRACTITIONER https://soysoftware.sakura.ne.jp/archives/3276, https://3dtotal.jp/tutorials/37759/2/)
  - No cuff gathers wanted: taper the sleeve edge to the cuff width. Shirred cap: 1:N at the cap centre.
    (OFFICIAL staff cloc/15531907860121; PRACTITIONER nb/3d_maker_hye/222803844761)
  - Official MD11 Puff Sleeve Shirt and wedding-dress "mutton sleeves" are video-only. (SNIPPET yt/8aoliu0-wtQ, yt/_NQ18eKr7HM)
- Bows and knots:
  - Library ribbons/bows are rigid TRIMS (glue only); simulated bows must be built from patterns. (PRACTITIONER mdc/48273026420377)
  - KR CLO bow: loops with a centre internal line (Turned loop seams) + tails on a diagonal line + separate knot piece Frozen first;
    fold loops with Fold Arrangement; pin in 2D; sew the knot last. (PRACTITIONER nb/lovelyjoi/221586131403)
  - Stability: clone layer under the ribbon; pin front/back instead of full attachment; a pre-tied fake bow saves work; doubling ribbon
    width exploded the sim. (PRACTITIONER https://note.com/la_wile_0/n/n15f101058e30)
  - Knot tying: freeze all but the tie, raise collision, pins, unfreeze; belts: one closed piece + decorative knot over the seam;
    knots pre-assembled via Trace. (PRACTITIONER nb/lovelyjoi/221597397500, mdc/48276497473177)
  - Official knot/furoshiki order: base cloth with Elastic -> pin + sim -> ring knot base -> leaf tips -> join -> pin wrinkles -> satin + thickness.
    (SNIPPET yt/5JhO2SDOSaY)
- Wraps/arm bindings: base rectangle Stretch ~20s, Bending 50-60, scale (not shrinkage), collision/render 0, pins attached to avatar,
  strips on diagonal lines matched to 3D line length, base Layer -1 hidden. (PRACTITIONER rd/MarvelousDesigner/1afs83g#kofoa7d)

---

## 7. Corsets, bustiers, harnesses, lacing
- Lacing tool (2026.0; Edit Lacing 2026.1): 2D toolbar -> click entry hole -> holes in order -> double-click / Enter (Backspace undo, Esc
  cancel); generates a normal lace pattern (own thickness/material); Edit: Reverse per hole, Curvature slider (higher = fewer collisions,
  more stable). No numeric defaults documented. (OFFICIAL md/55655183639193, ko/ja same id)
- Manual lace-up (MD support): freeze the corset base -> place eyelets, freeze -> bottom laces, then top laces -> Layer inner 1 / outer 2 ->
  simulate -> all back to 0, base stays frozen; eyelets a few mm bigger than the hole so the mesh pops up. (OFFICIAL staff mdc/48268966584089)
  - Grommets: internal circles -> Cut & Sew -> low-stretch fabric -> eyelet Button. Rings: PD 0.8, collision 0.5, Trim_Hardware physics or OBJ.
    (PRACTITIONER cloc/360000449647, staff cloc/21414901497497)
- Boning (CLO, Michelle): low default PD before flattening; flatten each bone one at a time and Freeze it immediately (never simulate bones);
  delete flattening lines before flattening the shell; Turned seams at bone edges; avatar skin offset 0.1-0. (PRACTITIONER cloc/360003560307)
  - Boning strips: snug patterns first, Cut & Sew strips, "Trim Hardware" preset + thickness — "no fabric becomes fully rigid". (PRACTITIONER cloc/360046825013)
  - Sewing ref channels: stitch at seam allowance - 2 mm; bias tape ~3 cm shorter than the bone section. (PRACTITIONER https://yousai.net/how_to/bonetape)
- Corset build (Nina): stiff Trim_Full_Grain_Leather base + Layer Clone (Over) soft top (Knit_Cotton_Rayon Jersey / Nylon_Featherweight) at
  PD 5 with Shrinkage weft/warp raised for folds; internal lines as ribs; Tack on Avatar at the centre; skin offset 1-0; raise friction.
  (PRACTITIONER ROOK-NINA)
- Edge-strip retention (Evil Jester): internal line a few mm from the edge, Cut, Freeze/Solidify the strip; paint-select regions to
  freeze/solidify. (PRACTITIONER https://www.marvelousdesigner.com/en/learn/userspotlight/post/693d6a4bdefe48ca871a21e3687f1c09)
- Structure tools: Solidify = documented tool for fixed shapes (hat crowns, BRA CUPS); Bond works only on a CLOSED internal shape
  (boning channel); Seam Taping along edges; Skive lower % = softer; Convert Pattern to Trim/Accessory for truly rigid parts (2025.2).
  (OFFICIAL clo/115012381408, clo/115000574207, md/47358218656921, md/51753492522265; PRACTITIONER nb/ebys_/223146350541)
- Straps/harness through buckles: buckle as AVATAR-type object, skin offset 0.5-1 mm, fabric collision 0.5-1 mm, thread with Select Mesh,
  Shrinkage to tighten. Official video order: remesh -> collision offsets -> thread -> shrink -> loop -> merge + partial freeze.
  (OFFICIAL FG24 p.30; SNIPPET yt/xP_hLt5uVLI)
  - Strap collision 2.5 -> 1.5, mesh Quad, PD 3-5, a few pins, freeze the inner item first; belt collision/render 2-3 mm, PD 5, layer 0,
    no pins; CLO trims passing through fabric: tick Collision on the trim. (PRACTITIONER cloc/14053124400409, rd/MarvelousDesigner/17jf9of, JISAKU p=1439)
- Official streams with corsets/harness (order only): waist cincher + corset layers; Medieval "Corset & Shirt"; stomacher; cyber harness.
  (SNIPPET yt/12AUGkzFv-c, yt/-2XoB1RdyNU, yt/l2KGG61f6Ks, yt/GOfQa8iOm50)

---

## 8. Generic MD tools — semantics, when to use, values
- **Fold angle / strength / rendering**: internal line Property Editor > Fold; seam: Edit Sewing (B) > Turned OFF -> angle/strength,
  Turned ON -> flat two-ply (locked). Fold Rendering = sharp display (only lines used with Fold Arrangement); a pocket line with strength /
  rendering 0 behaves as if deleted. Turned is the default when sewing a piece to an internal line.
  (OFFICIAL md/47358354961049, md/47358171818521; PRACTITIONER POCHI zubon3, https://www.versluis.com/2021/01/md-turned-sewing/)
- **Fold Arrangement**: gizmo fold along straight/curved internal or seam lines; sim off; symmetric since v11; works after draping;
  pre-folding seam allowances, collars, roll-ups speeds and stabilises the sim. (OFFICIAL md/47358260153881)
- **Superimpose** (Over Ctrl+[ / Under Ctrl+] / Side): only for patterns already sewn. **Layer Clone** (Over/Under; practitioner
  shortcuts Ctrl+Shift+V / Ctrl+Shift+B): 3D-state duplicate with outline + internal lines auto-sewn.
  (OFFICIAL md/47358389619481, md/47358338558745, FG24 p.19; PRACTITIONER https://3dmo-g.com/marvelousdesigner-basics)
- **Symmetry / editing**: Unfold (no CF seam); Unfold Symmetric Editing (with Sewing); Symmetric Pattern (with Sewing); Merge (blocked if a
  point sits on the merge segment); Remove Linked Editing; Offset as Internal Line (count, distance, Individual / Both Sides 2025.0,
  Extend to outline or internal line); Cut / Cut & Sew; Convert to Hole; Clone as Pattern / Internal Shape.
  (OFFICIAL md/47358434063001, md/47358430239513, md/47358369267481, md/47358442871705, md/47358433146393, md/47358332785689)
- **Sewing**: Segment; Free (right-click to type a length); 1:N (Shift; the single side is divided equally); M:N (Enter per group;
  proportional); seam Tension Ease vs Stretch + Strength + Ratio (<=200%); Set Sublayer (Front/Back) for self-folding seams; opposite
  sewing directions twist closed loops; Auto Sewing (2025.0) needs default bounding volumes.
  (OFFICIAL md/47358199517209, md/47358239854361, md/47358225900825, md/47358238742553, md/47358171818521, md/47358149073305; PRACTITIONER mdc/48277111706905)
- **Tack / Pin**: Tack (2 points held), Tack on Avatar, Line Tack on Avatar/Garment (line to line); Pins: W+click (English IME), Box/Lasso,
  double-click a segment, Duplicate to Symmetric (2024.2), Attach to Avatar (follows the body), keyframe attach mid-animation; invisible
  buttons (opacity 0) act as directional tacks.
  (OFFICIAL md/47358185301017, md/47358249329305, md/47358294114969, md/47358252467993, md/47358146159769, staff mdc/48272477726233, cloc/41937281679897)
- **Steam** (2D brush): Shrinkage %, Size mm, Hardness/density, Add/Remove (2026.0); + orange stretches, - blue shrinks; also calms
  thrashing overlapping layers. (OFFICIAL md/47358436596633, FG24 p.29; PRACTITIONER JISAKU p=701)
- **Shrinkage** weft/warp: 100 = natural; <100 pulls in (pants slipping, inner layers); >100 expands (more folds on overlays; 150% looks
  like another garment); fixing side A while raising B adds wrinkles; distorts UVs if used for sizing.
  (OFFICIAL md/47358324821785; PRACTITIONER GLAD, nb/ebys_/223131159598, https://poya666.blogspot.com/2018/07/marvelous-designer-7-for-steam.html)
- **Pressure**: + pushes from the back face, - from the front; only on Layer-Cloned, sewn pairs; equal magnitude; may need a reset after
  changing mid-sim (2021 bug). (OFFICIAL clo/115012381348, md/47358312998809, staff mdc/48275512363801)
- **Strengthen / Solidify / Freeze / Deactivate**: Strengthen = orange temporary rigidity (folds snap to angles, untangles);
  Solidify = keeps shape with a Strength value (apply after Pinching to keep it in animation; solidify then return to the start pose keeps
  joint wrinkles); Freeze (Ctrl+K) fixed but collides; Deactivate (Ctrl+J pattern only / pattern & sewing) ignored by sim.
  (OFFICIAL md/47358253657497, md/47358310357529, md/47358315135897, md/47358273409945, md/59782132043289; PRACTITIONER MONO)
- **Bond / Skive / Seam Taping / Binding / Press / Roll Up**: Bond presets with gsm (§5.2), closed shapes only; Skive 1-100%; Seam Taping
  Extend None / To Outline / To Seam Taping; Binding width 1-50 mm, length 50-200%, PD 4-20 (JA/KR: 1-20), bias/warp grain;
  Press converts 2-ply seams to Turned; Roll Up 1-3 x 10-200 mm.
  (OFFICIAL md/47358358998809, md/47358373312921, md/47358218656921, md/47358290200217, md/47358342363929, md/47358444385689)
- **Puckering** (2024.0) is texture-only (Segment/Free/Seamline; Cotton/Denim/Leather/Nylon/Polyester presets; Density %, Width).
  3D seamline normal thickness default 0.5 -> ~3 for visible seams. (OFFICIAL md/47358162160409; PRACTITIONER https://toramee2vr.tistory.com/417)
- **Mesh style**: simulate in triangles, switch shirt collars / piping to quad for smoother results at the end; Quad (Optimized) / Quad (Grid) in 2025.0.
  (OFFICIAL md/47358367597081)
- **Fit maps**: Strain (Alt+7) Global vs Fabric mode, click for Dominant Direction / Actual Stretch / Force %; Stress up to 100 kPa;
  Fit map; Pressure points. (OFFICIAL md/56518392287513, md/47358286228505)
- **Pinching**: Advanced falloff 1-500 mm, power -2..+2; 2026.1 Brush Pinching + Pinching Simulation Override (Update Rest Shape;
  Solidify afterwards to keep it in Animation Record). (OFFICIAL md/47358163705369, md/59781111736345, md/59782132043289)
- **Simulation**: Normal / Animation (Stable) / Fitting (>=5x calc); GPU 2-5x (up to 20x) faster but differs; gravity -9800;
  jittering wrinkles = too tight -> add ease, equalise seams, adjust skin offset, raise Number of Simulation.
  (OFFICIAL clo/23390057463577, md/47358125463321, staff mdc/48274262489369)
- **Python API** (md_list.txt in this scratchpad): exposed = PD, Shrinkage %, LayerClonePatternPiecePos/Move, OffsetAsInternalLine,
  UnfoldPatternPiece, SymmetryPatternPiece, Solidify (+Strength), Elastic (on/strength/ratio/segment/total length), Seamtaping,
  SetPatternLayer / Freeze / Strengthen, SetAddlThicknessCollision, AddSeamlinePairGroup. NOT in that list: fold angle/strength, Pressure,
  Bond/Skive, Superimpose, Fold Arrangement, Pleats (MarvD offers UI routes ui.toolbar.pleats / ui.toolbar.fold_pattern only).
  (OFFICIAL API list; gap = UNVERIFIED, probe the live build)

---

## 9. Composite recipes (synthesis of the sourced steps — UNVERIFIED as a whole)
- **Anime school pleated skirt**:
  1. Straight band = waist + 20-30 mm ease, 30-40 mm high; Freeze it after a first drape.
  2. Panel width 3x band (knife) or per §2.1 box math; Offset as Internal Line with 3 lines per pleat (count 3n+2), Extend/Trim & Add Point.
  3. Pleats Fold Knife (or Pleats tool, Depth = visible width); Pleats Sewing band-first; place with the gizmo.
  4. Strengthen -> sim PD 20 -> 10 -> unstrengthen; pleat-line fold strength 10-20 (verify scale), Fold Rendering on.
  5. Collision 1, skin offset 1, PD 5; free-sew or Line Tack pleat tops 5-8 cm below the band; Solidify.
  6. Fabric: V2_Woven_Twill_1 / _Plaid_1 with raised bending; plaid via Align Grain + Edit Texture.
- **Hoodie**: note/n6079028a382b verbatim (cuff 50 mm, hem 60 mm, face 30 mm, PD 10 -> 5, hem thickness 3) + 3-panel hood (SIGG) +
  rib bands 80-85% of the opening or Steam-shrunk.
- **Shirt collar**: stand ~30-35 mm curved + fall ~45-55 mm curved, total length = neckline; Bond stand (Fusible Common / Undercollar),
  lighter on fall; fold line near the stand seam at 0/360, strength 10+; Strengthen + Fold Arrangement; PD 5; tack the top button if open.
- **Shirred/smocked bodice**: internal lines every 10-20 mm, Elastic 60-75% (outer/inner 65/55 for volume), local PD 5,
  2-3 stacked layers for puff (layer >=1), then Solidify.
- **Puffer**: quilt lines -> Layer Clone (Under) -> ±10..±20 (smaller chambers higher) -> Elastic 97-99% on quilt lines -> nylon / low
  bending -> collision 0.5-1 (never 0) -> CPU final.
- **Corset**: snug panels at PD 5, skin offset 0-1; boning as Cut & Sew strips (Trim Hardware preset, frozen) or Bond on closed internal
  shapes; Turned seams at bone edges; Tack on Avatar at CF/CB; Lacing tool with curvature up (or manual layered laces); Solidify panels.

---

## 10. Conflicts, weak spots, gaps
- Video content unread: YouTube timedtext and transcript proxies returned HTTP 429 all session, so numbers inside official tutorials
  (pleat depth, Shirring Dress elastic %, puff sleeve, raglan, lapel videos such as yt/kwk8uFTGao8) are missing.
- Fold Strength scale: docs "0-20", staff "default 5", practitioners 20/53/100. Fold-angle direction wording varies (one KR practitioner
  inverts it; MD-JA pleats page has a colour typo). Probe the live build before scripting.
- Collision default: EN article "1.5 mm per side, 3 mm total" vs FG24 2.5 mm vs JA article "1.25 per side + 0.5 fabric = 3 mm";
  CLO-JA Low-Res preset says 3 mm. Treat 2.5 mm Add'l Collision as the UI default.
- No MD-specific numbers found for: sleeve-cap ease (only cap-height formulas and "close" lengths), rib-band elastic %, MD gather ratio,
  plaid matching, corset boning stiffness, petticoat layer counts, keyhole / halter / princess-seam specifics, sailor collar,
  raglan/kimono drafting in MD, open-vs-closed jacket handling, slits (2026.1 Seamline Rip not researched), leather physical values.
- Reddit content came via the Arctic-Shift archive; Polycount sat behind Cloudflare; several CLO/MD tutorial articles are video-only;
  CLO "Constructing a Collar/Lapel" (115013191087) and "Adding Pleats" (115013214147) need login; MD2-era Japanese values (PERK) use old scales.
