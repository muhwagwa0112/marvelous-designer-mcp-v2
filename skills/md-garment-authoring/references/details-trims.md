# Marvelous Designer: how professionals build DETAILS, TRIMS and ACCESSORIES (steps, tools, numbers, API)

Compiled 2026-10-06 for an agent that drives MD 2024-2026 through the Python API / MarvD MCP. Scope: zippers, buttons/snaps/plackets,
pockets, belts/buckles/rings/chains/straps, rivets/eyelets, lacing, ribbons/bows/ties/tapes/tassels, lace/sheer/mesh, fur, topstitch/
piping/binding/puckering, quilting, graphics/embroidery/patches, metal charms, and the matching MD Python API surface.

## How this was researched (read first)
- Official docs pulled in full through the Zendesk APIs: MD help center (537 en-us articles plus ko/ja locales) and CLO help center (662 en-us
  articles plus ko/ja). CLO shares MD's engine and tools; a CLO-only claim is labeled as such.
- CLO "TRIMS - A Basic Guide" (2020, 71-page PDF attached to CLO:360051846314) and the MD "Creator's Field Guide 2024" PDF were read as text.
- The MD community forum was read through its public posts API: 1159 posts listed, and 49 detail-related threads read with their answers.
  Answers marked "staff" come from the Marvelous Designer Support Team.
- MD-Japan official note.com articles, YouTube descriptions, and practitioner blogs (Versluis, Fabien Glasse, 3dgladiator, The Rookies, 80.lv,
  SIGGRAPH blog, idlepigeon, Gwyn Conaway) were fetched directly.
- Limits:
  - The session's WebSearch budget was already exhausted (200/200), so no search-engine discovery was possible.
  - YouTube transcripts are IP-blocked (timedtext returns "Sorry"). For most videos only the title and description were read. The exception is
    the MD staff stream yPsToQ4naFc, whose transcript was fetched earlier this session.
  - ArtStation and Polycount were not reachable.
- Labels:
  - **OFFICIAL**: vendor docs, PDF guide, official video or official stream, or a staff forum answer (marked "staff").
  - **PRACTITIONER**: a named artist article or a non-staff forum answer, with the text read.
  - **SNIPPET**: only a title, description or summary was seen.
  - **UNVERIFIED**: my synthesis or inference.
- Source keys (each resolves to a URL):
  - MD:<id> = https://support.marvelousdesigner.com/hc/en-us/articles/<id>
  - CLO:<id> = https://support.clo3d.com/hc/en-us/articles/<id>
  - MDC:<id> = https://support.marvelousdesigner.com/hc/en-us/community/posts/<id>
  - YT:<id> = https://www.youtube.com/watch?v=<id>
  - API = https://developer.marvelousdesigner.com/list.html
  - APIT = https://developer.marvelousdesigner.com/optiontype.html
  - APICL = https://developer.marvelousdesigner.com/changelog.html
  - FG24 = https://s3.marvelousdesigner.com/newmdweb/case/20240626/MD+User+Guide+2024.pdf
  - CLOTG = https://support.clo3d.com/hc/article_attachments/360083874053 (CLO TRIMS guide PDF; page numbers given as p.N)
  - RAPI = api-reference.md (this skill), an API study that includes a live runtime dump of MD 2026.1.149
  - RTIPS = community-tips.md (this skill)
  - Practitioner URLs are given in full where cited.

---

## 0. Decision map: which MD mechanism for which detail

| Detail | Primary mechanism | Simulates with cloth? | API exposure |
|---|---|---|---|
| Zipper | Zipper tool (tape = generated pattern; slider, puller and stopper = components) | Tape yes; slider follows | Style setters only; creation is UI-only |
| Button / buttonhole / snap | Button and Buttonhole tools, Fasten Button, custom OBJ registration | Buttons hold layers together | Colors only (docs); placement is runtime-only [RT] |
| Pocket, flap, welt, belt loop | Pattern pieces + internal shapes + Layer/Superimpose/Press | Yes | Pattern, sewing and layer calls |
| Buckle, ring | OBJ as **Avatar** (threading) or as **Trim** (moves with cloth) | Avatar = static collider; trim = rigid | Import and avatar properties |
| Charm, bell, gem, chain link | OBJ **Trim** + Glue (1 point) or Tack on Trim (multi-point); trim simulation states | Rigid body (2025.0+) | Import, color and material only |
| Rivet, stud, eyelet | Register OBJ as **Button**, or Button tool + cut hole + opacity 0, or fabric eyelet | Rides on cloth | Partial |
| Lacing | Lacing tool (2026.0) -> generated cord pattern | Yes | None |
| Ribbon, bow, tie, tape | Pattern pieces (library ribbons are rigid trims) | Yes | Pattern calls |
| Topstitch | Segment/Free/Seamline topstitch; OBJ or Texture style | Mesh rides the surface | Good coverage |
| Piping, binding, puckering | Dedicated tools | Piping and binding yes | None |
| Quilting, puffer | Layer Clone + Pressure (CLO also has Fill) | Yes | Layer Clone yes; Pressure **no** |
| Logo, print, embroidery | Graphic tool, Print on Fabric, displacement maps | Texture only | Good coverage |
| Fur | Fur_Strand material (2025.0 beta) | Strands render on cloth | None |

---

## 1. Zippers

### Creation and editing [OFFICIAL]
- **Location:** Main Menu > Materials > Zipper > Zipper, or the 3D toolbar [MD:47358168494745].
- **Creation:**
  1. Click on the 3D garment or the 2D pattern (2D works since MD10).
  2. Move the cursor: the segment follows the cursor direction and highlights light blue.
  3. Double-click the end point to finish side 1.
  4. Click the other outline. A blue point marks the same length as side 1.
  5. Double-click the blue point. The puller, slider and stopper are created.
  6. Simulate: the zipper closes.
  - Esc or Ctrl+Z cancels everything; Delete or Backspace undoes the last click [MD:47358168494745].
- **Path control:**
  - The direction of application is the zip direction.
  - Single clicks while hovering drop anchor points, which is how to follow curves and corners [FG24 "Zipper Tool"].
  - The zipper can sit on pattern outlines **or internal lines** [CLO:115012227467].
- **Twisting:** both halves must be laid in the same direction, otherwise the tape twists. Fix it with right-click on the teeth > Reverse (sewing
  direction of that side). Flip Normal flips one tape face [CLO:115012227467][MD:47358288593177].
- **Edit Zipper tool (2025.2):** drag an end point; a blue dot appears when both sides match; the lengths of both sides update [MD:51757259179545].
- **Unzipping:**
  1. Turn simulation off.
  2. Use Select/Move without the gizmo and drag the slider along the tape (a grey preview shows).
  3. Simulate again to zip or unzip to that point [MD:47358239210777][FG24].
- **Slider gizmo:** it only translates along the tape; rotate with X/Y/Z rings; click the puller to rotate the puller alone. Right-click > Reset Slider
  Arrangement [MD:47358278497305].
- **Right-click menu:** Delete, Deactivate, Freeze, Reverse, Flip Normal, Duplicate to Symmetric Pattern (only on symmetric patterns, or when the
  zipper does not cross the CF of a half-symmetric pattern), and Show/Hide slider/puller/top or bottom stopper [MD:47358288593177][CLO:115004529388].
- **CLO only:** the zipper tape also appears in 2D, and sewing and internal lines can be added to the zipper patterns [CLO:115004529388]. MD
  parity is [UNVERIFIED].

### Styles and components [OFFICIAL]
- **Zipper Style (2025.1, Object Browser > Zipper tab):**
  - Function: one-way, or two-way with lock direction head-to-head or bottom-to-bottom.
  - Type: Plastic, Nylon, Metal, ...
  - Specification: gauge; zipper width and slider/puller/stopper size set individually.
  - Save and open as **.ZPS**.
  - Per component:
    - Chain: Length; Extend (2026.1) with length and direction; Particle Distance; Fold Strength and Angle of the zipper-to-pattern sewing;
      Physical Property.
    - Slider, Puller, Stopper: Size and Weight; Fasten (zip direction, and which tape side holds the slider when open); Material Type
      [MD:48920706512665].
- **Tape properties:**
  - Preset (2025.0): Custom, Plastic_01, Plastic_02, Metal, Nylon, Reverse_Nylon, Invisible.
  - Teeth as Texture or OBJ (2025.0).
  - Size: Teeth Width and Total Width (v11).
  - Tape Width, Thickness, Particle Distance, Fasten, Fold strength, Material, Physical Property [MD:47358231940889].
  - CLO adds a Fold **Angle** and a tape PD, both since v4.1 [CLO:115012227467].
- **Slider and stopper properties:**
  - Type One Way / Two Way, with Direction Bottom-to-Bottom or Head-to-Head (2025.0).
  - Slider shape and Puller shape.
  - **Stopper type Open / Closed End**, then Top and Bottom shapes (MD10).
  - Gauge or %, Weight (g), Reverse Zip Direction, Move to Opposite Side.
  - Material: untick "Use Same Material as Slider" to texture the puller or stopper separately.
  - Polygon Optimization: Count, or Plane (texture card) [MD:47358259456665][MD:47358264161433].
- **Custom OBJ components (Register OBJ):**
  - Types: Slider, Puller, Slider & Puller (one OBJ with nodes named "Slider" and "Puller"), Teeth (2026.0; the spacing between teeth defaults to
    0 mm and is set with "Space"), Stopper (Top and Bottom-Open files; the first OBJ goes toward the side created first).
  - Options: Scale, Axis Conversion, Puller Position X/Y/Z [MD:47358323508377].
  - Library: Library > Hardware and Trims > Zippers [FG24]. On disk the presets are .zst/.zpu/.zsl/.zth [RAPI, local install].
- **Recent releases:** 2026.0 brought "Zipper Usability Improvements" and "Custom OBJ Zipper Teeth". 2026.1 brought "Zipper Placement Improvement"
  and "Zipper End Extension" [MD:55837641308313][MD:59743730927129][YT:hM6viQZeHPI].

### Open-ended jacket zipper, curved seams, practice
- **Separating jacket zipper:**
  - Set Stopper type = Open, or register a Bottom-Open stopper OBJ.
  - Two-way zippers suit long coats.
  - To show the jacket open: with simulation off, drag the slider to the bottom stop, choose the tape side that keeps the slider (Move to
    Opposite Side), then simulate [MD:47358259456665][MD:47358323508377][OFFICIAL]. The full recipe is [UNVERIFIED].
- **Curved seams:**
  - Drop anchor clicks along the curve, or run the zipper along an internal line [FG24][CLO:115012227467][OFFICIAL].
  - Lower the tape PD and keep the tape physical property stiff.
  - For intersections, staff advise: lower the zipper PD, and switch the zipper Physical Property from Custom to something hard such as "Trims".
    Zippers have no Layer setting [MDC:48274303142809 staff][OFFICIAL].
  - Tape PD values of about 1-3 mm on tight curves are [UNVERIFIED].
- **When to add it:** place the zipper early, before styling, to avoid complications (Francesco, The Rookies)
  [https://www.therookies.co/blog/guide-to-creating-stylised-3d-clothing-for-a-personal-project/][PRACTITIONER].
- **How practitioners treat zippers:** they are "visual sewing lines", best used sparingly; they can destabilise the sim, and you should be ready to
  replace them with solid geometry downstream [https://3dgladiator.com/tutorials/marvelousdesigner/][PRACTITIONER].
- **Games:**
  - Retopology tools do not touch trims or zippers. Bake the zipper into maps, or build custom low-poly components [MDC:48268519616537 staff][OFFICIAL].
  - Zippers and bag chains that can't be baked become alpha cards (Blender array + curve modifier)
    [https://80.lv/articles/making-a-dress-and-a-leather-jacket-in-marvelous-designer][PRACTITIONER].
  - Zipper normals can come out inverted on creation; check them when a pocket area looks stiff [MDC:48268403901977 staff][OFFICIAL].
- **API:**
  - `utility_api` zipper-style setters:
    - SetZipperStyleFunctionType: 0 one-way, 1 two-way bottom-to-bottom, 2 head-to-head.
    - SetZipperStyleAssetType: 0 Custom, 1 Plastic_01, 2 Plastic_02, 3 Metal, 4 Nylon, 5 Reverse_Nylon, 6 Invisible.
    - SetZipperStyleTeethType: 0 Texture, 1 OBJ.
    - SetZipperStyleTeethWidth (mm), SetZipperStyleWeight (g), SetZipperStyleTapeThickness (mm), SetZipperStyleName.
    - SetZipperSliderStyle(.zsd/.zsl/.zss), SetZipperPullerStyle(.zpl/.zpu), SetZipperTopStopperStyle and SetZipperBottomStopperStyle (.zsp/.zst).
    - Get* twins for each [API][OFFICIAL].
  - No call creates a zipper along a seam (UI only). [RT] `GenerateZippersFromObj` exists only in the runtime [RAPI][UNVERIFIED behaviour].

---

## 2. Buttons, buttonholes, snaps, plackets

> **MD 2026.1.219+: buttons are scriptable.** `button_pairs(md, a, edge, b, edge, count=n |
> at=[mm...], offset=12)` (md_draft) places buttons on one edge and holes on the other and
> fastens them in one batch (`PlaceButtonPairsOnEdge` / `DistributeButtonPairsOnEdge` +
> `FastenButtons`). Fasten before the drape that closes the garment; buttonhole width and
> height together or not at all. Semantics and error codes: api-reference.md "MD 2026.1.219
> additions". The UI recipes below still apply to styling (head models, thread, sizes).

### Placing and fastening [OFFICIAL]
- **Button:** Materials > Button > Button, or the 3D toolbar. Click the 3D garment or a 2D pattern. Right-click in 2D opens "Moving Distance" for
  exact placement [MD:47358185011225].
- **Buttonhole:** click to place, then enter the **number of garment layers** [MD:47358241901593]. The 2D marker is a blue cross, the 3D marker a
  red dot [FG24].
- **Along an outline:** with the Button or Buttonhole tool, right-click the outline (Shift-click for several segments).
  - Start Position mode: Distance (segment to button centre), Interval, Reverse, Replicate Interval, Number.
  - Distribute mode (v11): Distance, Start/End interval, Number.
  - The result is a group; grouped buttons can't be moved; right-click > Unlink [MD:47358214462745][MD:47358235204121].
- **Fasten:** click a button, then its hole. Lock icons appear and a purple dotted link shows. For many buttons, marquee them in 2D and click the
  first hole (v4.0). Fastened pairs can be moved [MD:47358265086361][FG24].
- **Field Guide rule:** "Sew garments closed before adding/fastening buttons ... Remove the sewing once the buttons are in place and fastened"
  [FG24].
- Copy/Paste, Mirror Paste and Duplicate to Symmetric Pattern exist for buttons and holes [MD:47358394793369][MD:47358342146841].

### Properties [OFFICIAL]
- **Button instance:** Angle; Thread Length (mm in the 2025 docs; 0.00-1.00 **cm** in the older doc); Style; **Collision** (OFF fixes the button and
  avoids pattern collision); 2D measurements; Polygon Optimization Count or Plane [MD:47358121260441][MD:47358408637721].
- **Button style:**
  - Shape: the "+" registers an OBJ for the button **or the thread**; a CONNECT store link is offered.
  - Thread Type: Cross, Parallel, Square.
  - Width (mm), Thickness (mm), Weight (g), "Link to Fastened Buttonhole".
  - Button and thread materials: type, base map, normal -100..100, displacement (amount, shift, clipping, PD, keep continuity), opacity 0-100,
    roughness, metalness [MD:47358121260441].
  - CLO: untick "Use Same Material as Button" to give the thread its own material [CLO:360001749447].
  - 2026.0 updated the metal presets for button material [MD:55837641308313].
- **Buttonhole:**
  - Style: Shape (+ registers an OBJ), Width (mm), material.
  - Instance: Angle; Z-Offset (default 0.13 mm; option added in 2024.0); **Bind Position** (which edge of the hole the button fastens to)
    [MD:47358144548377][MD:47358387376025][MD:47358170563481].
- **Custom OBJ button:**
  - Requirements: face toward +Y; the contact point at 0,0,0; units in **mm**; fewer than 1000 vertices recommended; ground distance 0 (use Thread
    Length for the gap).
  - Since v11 several sizes can be registered (Size Name, OBJ, width/thickness/weight, Default Size).
  - Saved to Assets > Materials > Hardware_and_Trims > Button & Buttonhole > Button.
  - Thread-type variants: name the meshes REN_BUTTON and REN_THREAD, export *_Cross.obj, *_Parallel.obj and *_Square.obj, and put the .btn files in
    C:\Users\Public\Documents\MarvelousDesigner\Assets\Materials\Hardware_and_Trims\Button & Buttonhole\Button [MD:47358452715161].
  - A custom image can be registered as a buttonhole [MD:47358446869401]. Button texture PSD templates hold front, back and thread
    [MD:47358436696473].
- **Buttons built from patterns** (CLOTG p.51-58):
  1. Ellipse pattern with Add'l Thickness-Rendering.
  2. Holes: internal ellipse > right-click > Convert to Hole. Curved Side Geometry curvature for a rounded rim (OFF for a crisp edge).
  3. A separate rim: offset an internal line and Cut & Sew.
  4. JPG texture plus normal map; small strip patterns as threads.
  5. Lay it flat at the X/Y origin and export OBJ: Select All, Multiple Objects, Thick, mm, Absolute texture path, Unified UV.
  6. Either Register as Button ("+", name, OBJ, thumbnail), or Import OBJ (Add, **Load as Trim**, mm, scale down) and glue.
  - As a trim, each part (rim, centre) keeps its own color, texture and material type [CLOTG][OFFICIAL].

### Practice
- **Reversed buttons:** put the buttons on the flap and the holes where the buttons "should" be, so the buttons stay on the flap when the jacket is
  opened [https://3dgladiator.com/tutorials/marvelousdesigner/][PRACTITIONER].
- **Production (Nexus Studios):**
  - Model button positions as internal ellipses welded during pre-sim; avoid rhombus or I-shaped holes.
  - Don't ship MD's buttons, whose backside topology is poor; replace them with UV-mapped meshes.
  - Remove placket and button seams in an "_unseamed" copy before export [https://www.fabienglasse.com/blog/marveloustips.html][PRACTITIONER].
- **Custom buttons that import wrong:** match MD's axis orientation and mm scale; unzip an MD .btn to copy its insertion point and scale
  [MDC:48277115504921][PRACTITIONER].
- **Staff:** buttons "keep the 2 patterns together while simulating" [MDC:48268267042969 staff][OFFICIAL].
- **Snaps:** no snap-specific tool was found in either help center. Workable path: register the snap cap OBJ as a button and the socket OBJ as a
  buttonhole shape ("+" OBJ), then Fasten. Thread Length is about 0 and Collision OFF for stability; the CLO guide turns Collision OFF for stability
  on its sequin buttons [CLOTG p.37][UNVERIFIED overall].
- **Plackets** (no dedicated tool):
  - Build them as a cut-on fold (Offset as Internal Line from the CF, then a fold angle on that line) or as a separate strip sewn to an internal line.
    Sewing to an internal line defaults to **Turned** sewing, i.e. folded 180 deg [https://www.versluis.com/2021/01/md-turned-sewing/][PRACTITIONER].
  - Add **Bond** (interfacing; Fusible presets) for stiffness [MD:47358358998809][MD:47358218656921][OFFICIAL].
  - Place buttons with "along outline" Distribute.
  - Auto Sewing (2025.0) knows a waistband placket over the fly zipper [MD:47358149073305][OFFICIAL].
  - The recipe as a whole is [UNVERIFIED].
- **API:**
  - Documented: SetButtonHeadStyleColor(style, mesh -1 all / 0 head / 1 thread, r,g,b,a ints), SetButtonHoleStyleColor, Get* twins, and
    SetTrimDisplaySettings(0=Button ...) [API].
  - Runtime only: [RT] `pattern_api.AddButtonToPattern(int, float, float, float)->bool` and `AddButtonHoleToPattern`. The argument meaning is
    undocumented (pattern, x, y, ?) [RAPI][UNVERIFIED].
  - Button placements are readable and writable through pattern JSON `ButtonHeadList/ButtonHoleList` (ExportPatternJSON / ImportPatternJSON;
    the import replaces the scene) [RAPI].

---

## 3. Pockets (patch, welt, flap) and belt loops

### Tools [OFFICIAL]
- **Clone as Pattern:** copies an internal shape as a pattern ("helpful for creation of patches and pockets"). Clone as Internal Shape copies a
  pattern outline onto another piece [FG24 p.18].
- **Convert to Hole / Convert to Internal Shape:** right-click an internal shape with the Transform or Edit Pattern tool [MD:47358440603161].
- **Layer:** Layer > 0 pulls inward-simulated pockets and buttons out. Set it back to 0 when done; the drape stays [MD:47358288780441].
- **Superimpose:** Over/Under/Side, after sewing; Ctrl+[ / Ctrl+] [FG24].
- **Press:** click one layer, then the other. All sewing lines on the first become **Turned**, which flattens bulging edges [FG24].
- **Seamline Property:**
  - Turned on/off; Fold Strength; Fold Angle (180 = flat; 0 folds to the front, 360 to the back).
  - Fold Strength 0 flattens lining and facing seams.
  - Tension Ease/Stretch; Sublayer [MD:47358171818521].
- A graphic "Over Seamline" also works on 2-layer sewn pieces such as pockets [MD:47358146871065].
- An official tutorial "Pockets" (cargo and patch) exists as a video [MD:47358261728025][SNIPPET].

### Practice
- **Pockets on top:** pockets are "literally placed on top of the jacket".
  - Inverted box-pleat pockets are made with the Pleats Fold tool, instead of the manual Fold Strength 10 / Fold Angle 100 used for hems.
  - Demo file: pockets_blueprint.zprj [https://3dgladiator.com/tutorials/marvelousdesigner/][PRACTITIONER].
- **Stiff single welt with flap** [MDC:48268403901977 staff][OFFICIAL]:
  1. **Quadrangulate** the small flap.
  2. Use the **Press** tool on the pocket bag and the layer above.
  3. Freeze everything except the flap.
  4. Flap on layer 1, everything else on 0. Simulate.
  5. Reset all layers to 0.
- **Final pocket-bag layering:** use the CPU solver, because GPU gets the layer order wrong. Set layers back to 0 afterwards. Check the avatar scale
  (about 180 cm) [MDC:48273469952537][PRACTITIONER].
- **Small stitched pieces inflate:** set sewing type Turned, bring the fold angle from 180 toward 0, and lower Add'l Thickness-Collision
  [MDC:48274058370457 staff][OFFICIAL].
- **Linked editing:** it wraps the mesh around pockets even at the lowest seam strength. Keep pockets and buttons in a separate copy file
  [https://www.fabienglasse.com/blog/marveloustips.html][PRACTITIONER].
- **Belt loops:** cut the leg pattern to create seams for pockets, make the pockets from small pieces sewn on both sides, and sew belt loops on
  [https://blog.idlepigeon.net/making-clothes-with-marvelous-designer/][PRACTITIONER].
- **Recipes [UNVERIFIED synthesis of the OFFICIAL tools above]:**
  - **Patch pocket:**
    1. Draw an internal shape on the body.
    2. Clone as Pattern.
    3. Sew three sides of the pocket outline to the internal shape (Turned by default).
    4. Layer 1, simulate, then back to 0.
    5. Segment Topstitch around the edge.
  - **Welt pocket:**
    1. Internal rectangle (e.g., 150 x 10 mm) > Convert to Hole.
    2. Two welt strips folded on an internal line (fold angle 0 or 360, Fold Strength high), sewn to the hole edges.
    3. Pocket bag Superimposed Under.
    4. Press.
  - **Flap:** a pattern sewn to an internal line above the opening, with Bond and Strengthen while settling, plus an optional button and hole.
  - **Belt loop:** a rectangle about 10-12 x 50-60 mm, top and bottom edges sewn to waistband internal lines, layer 1 then 0.
- **API:**
  - CreateInternalShapeWithPoints(pattern, pts[(x,y,type)], closed); ConvertToInternalLine.
  - AddSeamlinePairGroup has three overloads: outline-outline, outline-internal shape, internal shape-internal shape.
  - SetPatternLayer / GetPatternLayer, LayerClonePatternPiecePos/Move, SetAddlThicknessCollision, SetPatternStrengthen [API].
  - Press, Superimpose, Convert to Hole and fold angle are not in the docs. Seam fold angle is reachable only via pattern JSON `FoldData` [RAPI].

---

## 4. Belts and buckles, O/D-rings, chains, harness and garter straps, clips

### Official method [OFFICIAL]
- **Buckles and rings** live in Library > Hardware and Trims.
  1. Right-click > Add to Workspace; **Object Type: Add as Avatar**.
  2. Pick the creation unit (a wrong unit means a wrong size) and the translation [FG24 p.62].
- **Threading a buckle** [FG24 p.62]:
  1. Put the human avatar in its **final pose first**; avatar-type trims don't move when the pose changes.
  2. Gizmo the buckle next to the strap.
  3. Use the **Select Mesh** tool to thread the fabric through without touching.
  4. **Buckle Skin Offset 0.5-1 mm**; **fabric Collision Thickness 0.5-1 mm**.
  5. Simulate. Expect testing per mesh.
- **Official video "Threading Fabric through OBJ Mesh" (MD11):** Freeze, shrinkage weft/warp, Select Mesh brush and fold angles to thread "without any
  collision issues" [YT:xP_hLt5uVLI][OFFICIAL, description only].
- **Select Mesh (Brush):** the selected region can get Partial Freeze, Partial Solidify (v11+) or Subdivide [MD:47782692703257].
- **Tight OBJ trims via Morph Target** [MD:47358153407257]:
  1. Import the trim as **Avatar** (Load Type Add; no arrangement points; no fitting suit). Scale it with the gizmo but don't move it.
  2. Simulate the garment to fit.
  3. Import the original trim again as **Morph Target** (Add, Morphing Frame Count **30**).
- **Avatar Skin Offset:** default 3 mm; lower it only near the end [MD:47358263976729]. A buckle loaded as a second avatar gets its own skin offset:
  API `utility_api.SetAvatarProperties(idx, {'SkinOffsetMM':'0.5','StaticFriction':..,'KineticFriction':..})` [API].

### Trim route (buckle moves with the strap) [OFFICIAL]
- **Glue:**
  1. Select/Move the trim.
  2. Click the glue icon by the gizmo, hover, click the location.
  3. Refine with the gizmo; Esc cancels.
  4. Simulate: the trim moves with the cloth [MD:47358285834137][MD:47358146261913].
- **Tack on Trim (2025.0):** Direct Positioning, then the Tack tool from a trim point to a garment point, repeated for **multiple points or
  patterns**. Not available on deactivated trims [MD:47358146261913].
- **Trim properties:** Skin Offset, Static/Kinetic Friction, Scale X/Y/Z (mm), Lock aspect, Weight, Collision with Collision Thickness (only for
  trims "not attached to a garment"), Material, Polygon optimization [MD:47358187139609][MD:47358224060953].
- **Collision gotcha:**
  - Collision must be toggled **before** gluing; once glued the field greys out. "Unglue" restores it but the trim moves [MDC:48272922681113 staff;
    MDC:48267847356057 staff][OFFICIAL].
  - In 2022 staff acknowledged a bug where glued trims lost collision [MDC:48272922681113 staff].
  - User workaround: import the buckle as an **avatar with skin offset 0** [same thread][PRACTITIONER].
- **Buckle "not working" on a bag (2024 staff):** check the scale (tiny objects misbehave). Use the buckles as **additional avatars**; buckles need
  **smaller skin offsets** [MDC:48267774049817 staff][OFFICIAL].
- **Other options:**
  - A buckle imported as a trim moves with the fabric. Alternatively import it as a garment stiffened to the maximum, or animate it with the avatar
    [MDC:48276009378329][PRACTITIONER].
  - A metal ring that must move with cloth: import it as an avatar and either Alembic-animate it or **rig it with a single joint (FBX)** and move
    the joint while simulating [MDC:48272269910553 staff][OFFICIAL].
- **Rigid armour and hardware (2022 staff, before trim simulation):** no full rigid body.
  - Option 1: an OBJ as button or trim glued with weight, which gives one constraint point.
  - Option 2: pattern pieces with pressure, high bending and stretch, tacks and Strengthen.
  - [MDC:48272498932633 staff][OFFICIAL]
- **Trim simulation since 2024.2/2025.0:**
  - States: **Freeze** collides with no gravity; **Activate** collides, has gravity and a controllable transform; **Deactivate** does not collide.
    2025.1 adds status colors [MD:48955485213209][MD:47358146261913].
  - Trim **Stiffness** (2024.2): lower = semi-elastic, available only when Active.
  - Collision for trims ran on CPU only; **GPU-accelerated trim simulation** arrived in 2026.0 [MD:55837641308313].
  - CLO: simulation applies to **unglued** trims, which are Activate by default [CLO:13261774963737].

### Practice
- **Nina Chernyshenko:** gems imported "as trims or register[ed] as buttons, buckles, knives, swords"; trims move with the fabric; watch Skin Offset,
  Static/Kinetic Friction, Weight and Collision. Stiff base Trim_Full_Grain_Leather plus a Layer Clone (Over) soft layer at PD 5.2
  [https://www.therookies.co/blog/design-detail-and-animation-creating-custom-clothing-with-marvelous-designer/][PRACTITIONER].
- **Glue is a single nail.** For more anchor points use tacks or line tacks; give the glued trim weight so it animates. Separate rigid assemblies
  (chain plus anchor) are animated elsewhere and imported as an avatar, with the cloth attached by tack, glue or line tack [MDC:48275231244825][PRACTITIONER].
- **Holster or harness strap over cloth:**
  1. Trace a proxy cloth pattern from the strap model's inner surface.
  2. Simulate it so it presses the cloth.
  3. Import the strap model as **avatar #2** and delete the proxy [MDC:48275724685977][PRACTITIONER].
- **Belts and corsets:** usually modelled in other software, with an MD proxy for pressure. The **trace pattern tool** is used for pockets, straps
  and belts (Sudharshan, The Rookies) [https://www.therookies.co/blog/breakdowns/designing-clothes-for-a-3d-character-in-marvelous-designer-for-games][PRACTITIONER].
- **Chest belt riding up:** make it slightly longer; add short sewing attachments to an internal line low on the torso side; **avoid elastic**,
  which shortens it; Steam over the shoulder [MDC:48277030806553][PRACTITIONER].
- **Gathered sash belt** [MDC:48273945394073][PRACTITIONER]:
  1. Freeze the inner band.
  2. Layer Clone (Over), then remove linked editing and the clone sewing.
  3. Re-sew only the ends and the top edge.
  4. Top clone at PD 5; drag its bottom edge to add height.
  5. Use Shrinkage warp/weft to add volume without redrawing.
  - Gathers need extra length perpendicular to the folds.
- **Knotted belt:** don't let the knot carry load. Sew the belt into one closed piece and build the knot over that seam as decoration
  [MDC:48276497473177][PRACTITIONER].
- **Straps and buckles tutorial** used by practitioners: "How to Create Buckles & Straps" (veryveig) [YT:ZdWcPtKl4Hs][SNIPPET]
  [https://blog.idlepigeon.net/making-clothes-with-marvelous-designer/].
- **Faking metal with cloth:** "the stiffest preset is Trim Hardware ... increase the simulation thickness" [YT:yPsToQ4naFc, MD staff stream][OFFICIAL].
- **Chains:**
  - In-sim: OBJ trims (glue or tack) for a few links. Chains of interlocking active trims are untested [UNVERIFIED].
  - Along a curve on the surface: a **custom OBJ topstitch**. Staff confirm custom OBJ topstitch is the way to sew pearls along lines
    [MDC:48272575865241 staff]. OBJ topstitches follow the surface and are hidden while simulating [MD:47358222294937]. That chain links work this
    way is [UNVERIFIED].
  - Chain mail: texture, normal and displacement maps on a cloth pattern [MDC:48275996913177][PRACTITIONER].
  - Hero or game chains: alpha cards, or a Blender array + curve modifier
    [https://80.lv/articles/making-a-dress-and-a-leather-jacket-in-marvelous-designer][PRACTITIONER].
- **Garter and harness straps [UNVERIFIED synthesis]:**
  - Strap = narrow pattern; Elastic Ratio **100%** = "mobilon tape", neither stretching nor contracting [FG24 p.63][OFFICIAL]; Bond for webbing
    stiffness.
  - Tack on Avatar at anchor points [MD:47358249329305].
  - Metal clip = OBJ trim glued to the strap end, plus Tack on Trim to the stocking band (2025.0+).
- **API:**
  - Import: `import_api.ImportTrim(path, bTranslateToOrigin)`; `ImportFile(path, opt)` and `ImportOBJ/ImportFBX(path, opt)` with
    `opt.ImportObjectType` 0 = avatar, 1 = trim, plus `bAdd`, `scale` and `translationValueX/Y/Z` [API][APIT].
  - Avatar: SetAvatarProperties for SkinOffsetMM and friction [API].
  - **No** documented API for Glue, Tack, trim weight, collision, stiffness, simulation state or transform.

---

## 5. Rivets, studs, eyelets, grommets (Button-tool tricks)

- **Eyelets via the Button tool (MD staff live)** [YT:yPsToQ4naFc transcript][OFFICIAL]:
  1. Pick an eyelet shape from the default buttons and buttonholes; Width **10 mm**, Thickness **2 mm**.
  2. Reflect-paste with Ctrl+R.
  3. Buttons attach to "the center of their circle". To make a real see-through hole, draw an internal circle about the button's size at its centre
     and Cut & Sew.
  4. Give the hole pieces a copy of the fabric with **opacity 0**.
- **Lace-up eyelets workflow (2023 staff)** [MDC:48268966584089 staff][OFFICIAL]:
  1. **Freeze** the base pattern.
  2. Place the eyelets and freeze them.
  3. Create the bottom-layer laces, then the top-layer laces. Inner on **layer 1**, outer on **layer 2**.
  4. Simulate, then set everything back to 0. Keep the base frozen.
  - Make eyelets "a few mm" bigger than the hole and its internal line so they stand off the surface.
  - Known issue: a cut-and-sew hole with opacity 0 is not a real hole, so laces drift; and Convert to Hole deletes the button-eyelet
    [MDC:48269316891161][PRACTITIONER]. Hence the 2026.0 Lacing tool (section 6).
- **Fabric eyelets (CLOTG p.67-71)** [OFFICIAL]:
  1. Internal ellipse > Cut & Sew.
  2. Offset an internal line inside it > Cut & Sew to make the inner circle.
  3. **Seam Taping** on the hole.
  4. **Bond** both pieces.
  5. New fabrics with physical property **Trim_Hardware**; eyelet material type **Metal**; inner circle **opacity 0**.
  6. Add'l Thickness-Rendering on the eyelet.
  7. Delete the 3D-seamline normal map around it.
  8. **PD 0.8 mm** for the eyelet and the inner shape.
  - Lace: sew the lace pattern to the transparent inner circle.
  - Note: the API docstring gives MIN_PARTICLE_DISTANCE = 0.8 mm [API GetParticleDistanceOfPattern].
- **Rivets (CLOTG p.45-50)** [OFFICIAL]:
  1. One pattern per rivet part. "The bigger the pattern, the easier the simulation"; the figure shows 200 mm.
  2. Add'l Thickness-Rendering; Pin (Box) to arrange.
  3. Hide seams: delete the seam normal map and set its intensity and thickness to 0.
  4. Lay flat at the X/Y origin.
  5. Export OBJ: Select All, **Single Object, Thick, mm**, absolute texture path.
  6. **Register as button** ("+").
- **Studs, spikes, sequins:** the guide's images show spikes treated like rivets.
  - Sequins as buttons: a 10 x 10 mm pattern with holes, plus a tiny thread strip; low PD and rendering thickness; export a thick OBJ; register.
  - Then move the sequin close to the garment and turn **Collision OFF "for stabler simulation"** [CLOTG p.32-38][OFFICIAL].
- **Beads:**
  1. 50 x 50 mm pattern; lower PD; rendering thickness; JPG texture.
  2. Export a thick OBJ.
  3. Import OBJ: Add, **Load as Trim**, mm, scale down.
  4. Glue bottle to place.
  - Material types shown: Fabric_Silk/Satin, Glitter, Metal [CLOTG p.39-44][OFFICIAL].
- **Gems and rhinestones:**
  1. Pattern **50% larger** than the final stone, with the texture applied.
  2. Internal lines > Clone as Pattern for the facets.
  3. Rendering thickness; **Curved Side Geometry OFF** for crisp facets.
  4. Reset 2D Arrangement in 3D; arrange with the gizmo (Shift = 45 deg steps); Superimpose (Side).
  5. Export OBJ (Multiple Objects, Thick, mm, Unified UV).
  6. Import as trim and set the material type per area [CLOTG p.59-66].
  - CLO also has a "Gem (Render Only)" material with Absorption and Abbe, plus Glass [CLO:115015998728] (CLO-only listing).
- **API:**
  - Fabric eyelets: SetOpacityIntensity(fab, face 0/1/2, %), SetMaterialType, SetMetalness, SetPatternPieceSeamtaping, SetParticleDistanceOfPattern
    [API].
  - The cut is done with internal shapes; [RT] CutPatternAlongInternalShapes exists in the runtime [RAPI][UNVERIFIED].

---

## 6. Lacing

- **Lacing tool (2026.0, 2D toolbar)** [MD:55655183639193][CLO:55445403329305][OFFICIAL]:
  1. Click the start hole, then each hole in order.
  2. Double-click the last hole, or press Enter.
  3. An **editable lace pattern** is generated in 2D.
- **Edit Lacing (2026.1):**
  - **Reverse:** click a hole to flip the direction there, e.g. when the cord enters an eyelet from the wrong side.
  - **Curvature:** a slider. Higher curvature "helps stabilise simulation by preventing the cord from colliding with or clipping into nearby
    patterns".
  - The lace is a normal pattern, so thickness, material and physics are edited like any piece.
- **Before 2026:**
  - Layered freeze method (section 5); the CLO "Express Lace-ups" video [CLO:115013661487 -> YT:yl2UH56_ZWo][SNIPPET].
  - Knots need tacks (Daz forum) [RTIPS][SNIPPET].
  - Lacing or zipping cannot be animated (2022 staff) [MDC:48272917373465 staff][OFFICIAL].
- **Shoe laces:** MD staff often "cheat" laces as permanently laced sewn strips [YT:yPsToQ4naFc][OFFICIAL]. Practitioners often model them in
  Blender [RTIPS][PRACTITIONER].
- **API:** none. The generated lace is an ordinary pattern, so physics and fabric are scriptable afterwards [UNVERIFIED].

---

## 7. Ribbons, bows, neck ties, shaped tails, long hanging tapes/webbing with metal tips, tassels, cords

- **Library ribbons are rigid trims.** They only glue; to simulate a bow, build it from patterns
  [FG24 "Ribbon added from MD Library"][MDC:48273026420377][PRACTITIONER].
- **Kimono obi (MD-Japan official guide)** [https://note.com/clo_md_japan/n/n52563cc6103a][OFFICIAL]:
  1. Rectangle obi plus a back copy; sew the sides with line sewing.
  2. If the obi fights the body, temporarily set the body **Shrinkage 80**, simulate, then return to 100.
  3. Detail: Layer Clone (Over) the upper obi, unlink, shorten it with the arrow keys, delete the clone's sewing, and re-sew only the sides.
  4. Turn on **Seam Taping** on the obi; **Solidify** the obi; put **Elastic** on the body edges to steer wrinkles.
  5. All pieces at **PD 5**.
- **Official sources without transcripts:**
  - CLO "Express Knots", "Express Ribbons" [CLO:115013661487 -> YT:EebVlMhwSX8, YT:PbKhPFeqxqA][SNIPPET].
  - MD stream "Accessories Tricks": "Wrapping items, stabilizing knots" [YT:lgHoznZonGg][SNIPPET].
  - Spiral tool for flares and ruffles (Offset 0 = flared shape) [FG24][MD:47358247409817][OFFICIAL]; Ruffles stream [YT:3dVp8ADTdvU].
- **Bow tie:** the "knot" is "a small piece of twisted cloth wrapped around two rectangular patterns"; about 5 minutes. Size variants come from
  scaling the rectangles [MDC:48273026420377][PRACTITIONER].
- **Bows (earlier snippet):** a long rectangle with pointed or rounded ends and an internal line down the centre, sewn to a shorter span so it
  gathers, plus a small wrapped rectangle for the knot [RTIPS][SNIPPET]. 80.lv kimono: bow and obi centres were finished by hand in ZBrush
  [RTIPS][PRACTITIONER].
- **Belt plus knot:** "free-sewing different pieces together" instead of one long tied strip
  [https://80.lv/articles/making-a-dress-and-a-leather-jacket-in-marvelous-designer][PRACTITIONER].
- **Complex knots:**
  1. Build the knot in a knot app or Blender.
  2. Reduce it to a single flat strip and use it as a trace reference.
  3. Trace it as a pattern in MD.
  4. Add thickness with curved side geometry.
  5. Simulate [MDC:48276497473177][MDC:48273026420377][PRACTITIONER].
- **Cords:**
  - Ear loops: **Line Tack on Avatar** (Ctrl for curved points); extend the thread length to adjust [MDC:48276325133593 staff+user][OFFICIAL].
  - Round look: a rectangle pattern with **simulation thickness** added, at low PD [same thread].
  - Drawcord: Thick Textured Surface plus Add'l Thickness Collision and Rendering [MDC:48276884413081 staff][OFFICIAL].
  - Hood strings and similar tertiary items are often cheaper to model outside MD
    [https://3dgladiator.com/tutorials/marvelousdesigner/][PRACTITIONER].
- **Reflective or glitter tapes sewn onto the garment (CLOTG p.8-23)** [OFFICIAL]:
  1. A pattern of the tape size, sewn on top.
  2. Texture plus normal map (e.g., Nylon-Featherweight); **Bond**.
  3. Material Metal (reflective) or Glitter.
  4. **Reduce PD**; **decrease Add'l Thickness-Collision** to bring the layers together; **increase Add'l Thickness-Rendering**.
  - Thermal tape: a texture cropped to tape height (e.g., 10 x 10 mm JPG) assigned as a **texture topstitch** (p.12-16).
- **Neck tape (CLOTG p.3-7)** [OFFICIAL]:
  1. Offset an internal line **0.5 mm** from the neckline.
  2. The tape is the neckline length, with the upper edge **5 mm shorter**.
  3. Sew it and Superimpose Under.
  4. **Shirring** on the outline; **PD 0.8**; sublayers; bonding; normal map up.
  5. **Steam** to flatten.
- **Recipes [UNVERIFIED synthesis]:**
  - **Anime bow:**
    - Loops: one rectangle (2 x loop length by width) folded and sewn to itself; small Layer Clone + Pressure (about +/-3-5) keeps loops round.
    - Knot: a small rectangle wrapped and sewn closed behind.
    - Tails: separate strips with a V-notch (swallowtail) or angled cut drawn with the polygon tool; notch depth about 0.5-1 x width.
    - Stiffness: Bond or Seam Taping on the tails to stop curling; Strengthen while settling; PD 3-5 (small-part PD 3 per Nina/3dgladiator).
    - Attach with Tack on Garment, or by sewing the knot back to an internal shape.
  - **Neck tie:**
    - Blade and tail cut as one 2-piece pattern; **Bond** as interlining.
    - The knot is a separate decorative piece over the neckband seam (the karate-belt principle above).
    - Tack the blade to the shirt.
  - **Long hanging webbing with metal tips** (e.g., teal straps):
    - Strap: a narrow strip (e.g., 25 x 600 mm); leather or webbing preset with higher bending; Bond; Seam Taping on the long edges; PD 5-10.
    - Root: sewn, or Line Tack to the garment.
    - Tip, option 1: an OBJ trim glued to the end (weight a few g; the glue point acts as a hinge), or Tack on Trim at 2 points for a rigid clamp.
    - Tip, option 2: a small pattern with physical preset **Trim_Hardware**, material Metal and rendering thickness (CLOTG and the staff stream use
      this pattern-as-metal trick).
  - **Tassel:**
    - Cut a rectangle into strips with internal lines and Cut, then roll the top band.
    - Or Fur_Strand on a small tube: long Length, high Bend (fur applies to all objects except avatar and stitch [MD:47358127687193]).
    - Or a rigid OBJ trim with Activate simulation hanging from a tack.
- **API:**
  - CreatePatternWithPoints / CreateInternalShapeWithPoints, AddSeamlinePairGroup, LayerClonePatternPiece*, SetPatternPieceSolidify(+Strengthen),
    SetPatternPieceSeamtaping(+SametapingWidth), SetPatternPieceElastic*, SetPatternPieceShirring*, SetParticleDistanceOfPattern [API].
  - No knot, tack, pressure or fold-angle calls (fold angle only via pattern JSON) [RAPI].

---

## 8. Lace, sheer/organza/chiffon, mesh/fishnet, stockings with prints

- **Opacity** [MD:47358386621337][OFFICIAL]:
  - Fabric > Material > Opacity, 0-100. At 0 the piece can't be selected in 3D; check it with Show Thick Texture.
  - Opacity maps come in **RGB mode** (alpha encoded in RGB) or **Alpha mode** [MD:47358121260441][MD:47358146871065].
- **Lace:**
  - CLO: "apply the lace texture in PNG on the Pattern" [CLO:115013661227][OFFICIAL].
  - Full recipe (CLOTG p.17-20) [OFFICIAL]:
    1. Scan and clean the lace; delete the transparent areas; save as PNG.
    2. Separate pattern piece with the PNG.
    3. Displacement map: white raised, black flat, with a **Gaussian blur**.
    4. Property editor: raise the normal intensity, set the displacement height, use **Clipping** (deletes geometry below the value, which turns
      openings into real holes), **Keep Continuity ON**, Shift, and a displacement PD.
- **Displacement values:**
  - Amount 10 mm gives white 10, grey 5, black 0. Clipping deletes geometry below its value.
  - Keep PD **>= 1 mm** over large areas because of memory. Keep Continuity works on welded OBJs only [CLO:360025439933][MD:47358146871065][OFFICIAL].
  - API: `fabric_api.SetPBRMaterialDisplacementMap(fab, path)` and `SetPBRMaterialDisplacementMapValue(fab, amount_mm, shift_mm, clipping_mm,
    particleDist_mm, keepContinuity)` [API].
- **Lace trim for games:**
  - Use four straight hem strips, not one round strip, so the UVs stay straight.
  - Stack the strips' UVs and paint one lace strip with opacity in Substance; layer MD's exported normal on top
    [https://www.versluis.com/2024/10/how-to-add-a-lace-trim-with-substance-painter/][PRACTITIONER].
- **Sheer double layers:**
  - Layer Clone (Over/Under) duplicates a piece in its 3D state with all lines sewn [MD:47358338558745][OFFICIAL].
  - Lower Add'l Thickness-Collision so the layers sit close (CLOTG uses this for tapes) [OFFICIAL].
  - Opacity about 30-60% for organza or chiffon [UNVERIFIED].
  - Physical presets V2_Woven_Organza_1 and V2_Woven_Chiffon_1 ship with MD [RAPI local install][OFFICIAL].
  - The CLO digitization service lists openwork lace, sequins, multi-layer and long fur as non-testable, so their physics are approximations
    [CLO:40040576374425][OFFICIAL].
- **Real-time:** "represent the multiple layers through textures instead of geometry"; collision thickness raised from 2.5 to 5 mm for Chaos Cloth
  [MD:47358145573401][OFFICIAL].
- **Mesh and fishnet:** a tiled alpha opacity map (cheap), or displacement + Clipping for true holes (expensive; PD >= 1 mm).
  [UNVERIFIED that clipping holds at fishnet scale.]
- **Prints on stockings:**
  - **Print on Fabric (2025.1):** Add Print on a fabric in the Object Browser. Face Front/Back/Both; Repeat Type Block, Half Drop, Brick, Diamond
    or Stripe; Space X/Y; Shift X/Y; "Use Same PBR Maps as Fabric"; transform; saved as .PRT and inside the ZFAB [MD:49132239080857][OFFICIAL].
  - Graphic Tile X/Y/Pattern for placed motifs [MD:47358340283033].
  - A denier gradient via an opacity map is [UNVERIFIED].
- **API:** SetOpacityIntensity(fab, face, %), SetOpacityMapImageGivenFilePath(path, fab), SetNormalMapIntensity, CreateZfabFromTextures(zfab, base,
  normal, displacement, opacity, roughness, metalness), SetTextureMapping(fab, 0 Repeat / 1 Unified) [API]. [RT] TransformAOPOnFabric and
  AddTextureToPatterns [RAPI][UNVERIFIED].

---

## 9. Fur, faux-fur trims, pompoms

- **MD Fur_Strand (2025.0, beta)** [MD:47358127687193][OFFICIAL]:
  - Location: Fabric > Material > Type > **Fur_Strand**. Visible in Default, Quality and Interactive render.
  - Presets: Default, Angora, Fox, Mink Skin, Mohair, Muskrat Belly, Plush, Rabbit, Raw Edge Denim, Terry Cloth, Custom.
  - Colour: Melanin, Pheomelanin (scales with melanin), Glossiness, Softness; gradation Mid/Tip colour, Position, Interpolation.
  - Shape: Base **Length (mm)**, **Thickness (mm)**, Bend, Taper, **Density (per inch^2)**, Segments (raise for long, bent fur).
  - Maps: black multiplies by 0, white by 1. Available for length, thickness, density, curl, gravity, bend, bend direction and initial direction.
  - Gravity: Force and Vector. Curl: Radius (mm) and Number.
  - Variance: length, thickness, direction, gravity (only if Bend is not 0), curl radius. Seed.
  - Limits: Windows only; applies to every object except Avatar and Stitch; USD export can include strand data.
- **CLO reference values** for the same parameters [CLO:360001526568][CLO:44205065227801][OFFICIAL]:
  - Example comparisons: Length 50 vs 10; Thickness 10 vs 0.20; Bend 1 vs 0.20; Taper 1 vs 0 at Thickness 2; Density 1 vs 0.20; Curl Radius 5 vs 1
    at Number 5.
  - Extras: Glossiness Boost (coated fur), Compensate Energy, and a **Fur Cluster Generator** (cropping map Low/High length; trimming intensity and
    random; cluster bend intensity, pores density, detail cluster, relax).
  - 3D display shape Cylinder, Plane or Line: User Settings > 3D > Fur Strand Shape.
  - CLO also has a render-only "Fur (Render Only)" type.
- **Graphics on fur:**
  - 2026.0: "Maintain Graphics & Seam Lines on Fur".
  - The graphic style option **Fur Trimmer** grows no fur under a graphic, for logos on fur [MD:55837641308313][MD:47358146871065][OFFICIAL].
- **Production advice (staff, 2023):**
  - Keep the fur area as its own pattern.
  - Expect extra weight; tune fabric and weight.
  - For film, export the cloth (FBX or cache) and groom elsewhere (XGen or alpha cards) [MDC:48268446766617 staff][OFFICIAL].
  - In 2021 fur presets looked like plain fabric because there was no fur shader; that is superseded by Fur_Strand [MDC:48273911509273][PRACTITIONER].
- **Fluffy trim [UNVERIFIED]:**
  - A separate band pattern (cuff, hood rim) sewn on, with Fur_Strand. Keep the PD modest (5-10).
  - Raise Add'l Thickness-Collision on the neighbouring pieces so the cloth doesn't sit inside the fur visually.
  - Use Fur Trimmer for patches.
- **Pompom [UNVERIFIED combination]:**
  - Two circles sewn edge to edge, **normals both outward**, Pressure about 20 (the Versluis pillow: gravity 0 for testing), then Fur_Strand.
    [https://www.versluis.com/2016/05/how-to-create-a-pillow-in-marvelous-designer/][PRACTITIONER for the inflation]
  - Or an OBJ sphere imported as a trim with Fur_Strand, glued or tacked to the hat.
- **API:** no fur parameters. SetMaterialType(fab, face, type) exists, but the fabric type indices (including Fur_Strand) are undocumented [API][UNVERIFIED].

---

## 10. Topstitching, decorative X stitches, piping, binding, puckering, 3D seamlines

### Topstitch [OFFICIAL]
- **Tools:** Segment (K), Free (L) and Seamline (;) topstitch [MD:47358178144025][MD:47358222294937][MD:47358211010457][FG24].
  - Marquee or lasso applies them to many lines at once; right-click while creating gives an exact length.
  - **OBJ topstitches hide while simulating.**
  - A seamline topstitch can't cross several seamlines. Placement can be Seam A, Seam B or Both [FG24][MD:47358171818521].
- **Style (2025.0)** [MD:47358128286617]:
  - Type **OBJ** (3D mesh) or **Texture** (material).
  - Offset: inch presets or a mm value.
  - **Stitch Count 1-5**, each with its own material; "Use Same Specification / Use Same Material".
  - Shape presets: Bartack, Buttonhole, Single, Overlock, Pickstitch, Zigzag.
  - **Length in SPI** ("SPI-11 is often used"; SPI-4 = 4 stitches per inch); Space; **Thread Thickness**.
  - Materials: normal -100..100, displacement, opacity, roughness, metalness.
  - Configuration: Face; Number of Lines plus Distance (inch, mm or cm); **3D** (a normal-map "caved line" with Intensity % and Thickness)
    [MD:47358420787993].
  - Thread-thickness units: mm by default since 2025.2 [MD:47358120307353]. CLO offers Tex, Ticket, Nm, Denier or mm [CLO:115000560328]. The
    default value is 0.2 mm, and decimal input was once bugged [MDC:48277238570265][PRACTITIONER].
  - CLO adds **Space** (can be negative) and Stitch Width for Overlock or Buttonhole [CLO:115013590827].
- **Per-instance (Edit Topstitch, J):** Extend Start/End; Corner **Curved** (only when joined with Free topstitch), **Right Angled**, **Smooth**
  (2025.0); **Z Offset (mm)**.
  - Use Curved corners for Overlock [MD:47358449159961].
  - Topstitch normal-map intensity is -10..10 [MD:47358426952729].
  - Polygon Optimization (2025.0) applies to OBJ type [MD:47358112803225].
- **Custom OBJ topstitch:** same rules as buttons (+Y face, contact at the origin, mm, under 1000 vertices), saved as **.sst** [MD:47358155220249].
  Triangulate the OBJ on export or it breaks [MDC:48267829301913][PRACTITIONER]. Staff use custom OBJ topstitch for **pearls sewn along a line**
  [MDC:48272575865241 staff].
- **Custom texture topstitch** [CLO:115004681008][CLO:115004681168][MD:47358155220249][OFFICIAL]:
  - Make five PNGs with alpha, named for example Zigzag_verythin (0.2-0.4 mm thread), Zigzag_thin (0.5-0.6), Zigzag (0.7-1.0), Zigzag_thick
    (1.0-1.5) and Zigzag_verythick (>1.5), all in one folder.
  - Load the base name. The images load at about 2 cm actual size; set Stitch Width (e.g., 5 mm).
  - Types with a width property: Overlock, Zigzag, Buttonhole, Bar Tack. Without: Default single needle, Default Offset 0, Pick Stitch.
- **Libraries:** ISO-standard topstitches at Library > Download > Hardware and Trims > Topstitch > ISO_Standard (CLO) [CLO:360001243107]; MD's
  library is under Hardware & Trims > Topstitch [FG24].
- **Decorative cross / X stitch [UNVERIFIED synthesis on the OFFICIAL mechanics]:**
  - A custom **texture topstitch** with an X motif registered as a Zigzag-type style, so its width is adjustable and SPI controls the repeat.
  - Or an X-shaped OBJ topstitch.
  - Or Bartack or Zigzag presets with 2 stitch counts offset.
  - For dense cross-stitch embroidery, use a tiled Graphic instead.
- **Export:** OBJ topstitch is high-poly, so for games bake stitches into the diffuse, normal and depth maps [MDC:48273685621913][PRACTITIONER].
  Use topstitch as the finishing step [RTIPS MD-Japan hoodie][PRACTITIONER].

### Piping, binding, puckering, seamline [OFFICIAL]
- **Piping** (Materials > Piping, 3D toolbar) [MD:47358192016537][MD:47358232127129][MD:47358235732761][CLO:115012380128]:
  - Dashed lines show valid edges. Click the start, drag, double-click the end. For a full loop: first point, second point, first point.
  - **Width 1-15 mm**, **PD 1-5 mm** (CLO default 1.5 mm; narrower piping needs a smaller PD), Close start/end (closed end added 2024.0), Fabric,
    Edit Texture.
  - Right-click: Refresh All Piping (re-drape distorted piping), Deactivate, Freeze, **Quadrangulate** (for a round look), Triangulate, Hide.
- **Binding (v11)** [MD:47358290200217][CLO:360007912913]:
  - Click the start, double-click the end, on 3D or 2D.
  - Type **Under / Over / Both**; **Width 1-50 mm**; **Length 50-200%** or a value; **PD 4-20 mm** (CLO 1-20); Add'l Thickness-Collision.
  - Fabric; **Grain Bias / Warp / Custom** plus Angle; built-in Topstitch; Sewing Line Type.
  - Extend is not possible when the segment angle at the ends is over 180 deg.
  - Right-click: **Reset Arrangement** (fixes unstable sims), Flip Normal.
- **Puckering (2024.0)** [MD:47358162160409][FG24]:
  - Segment, Free or Seamline puckering. Style presets Cotton, Denim, Leather, Nylon, Polyester.
  - Style: texture, desaturation, shadow intensity and brightness, normal map + intensity %, color, opacity, **Density %**, **Width**.
  - Object: Extend, Offset (include the width or not), Z-Offset, Placement (both sides or flip for internal lines).
  - Render: "Seam Puckering Intensity".
- **3D Seamline:** Plain or Directional normal map with Intensity % and Thickness (mm) [MD:47358171818521][MD:47358397937945]. On small rigid parts
  delete the seam normal map, or set intensity and thickness to 0 [CLOTG p.46].
- **API:**
  - pattern_api topstitch calls:
    - AddSegmentTopstitch(pattern, line, style)->bool.
    - AddSeamlineTopstitch(seamGroup, startRatio, endRatio, style), where the ratios are **% of the seam-group length**.
    - GetTopstitchStyleList; GetPatternAssignedTopstitch{Count, Style, StyleIndex}.
    - SetPatternAssignedTopstitch{Style, ExtendStart, ExtendEnd, Curved, CurvedLength, CurvedRightAngled, ZOffset}(pattern, segStitchIdx, ...).
    - ImportTopStitchStyle(.sst); Get/SetTopstitchStyleModelType (OBJ = 0, Texture = 1).
  - utility_api: Get/SetTopStitchColor(style, line -1 all, r,g,b,a or a colour name), Get/SetTopStitchOpacity, GetTopStitchCount/Index/Name,
    SetShowSchematicTopstitchLine, SetSchematicTopstitchLineScalePercent [API].
  - [RT] SetTopStitchWidthValue, DistanceValue, NumberOfLines, OffsetIndex, PlaceTopstitchOnInternalLine [RAPI].
  - **No API** for piping, binding, puckering or 3D seamline. SetTrimDisplaySettings(1 = Pipings, 3 = Puckering) only shows or hides them [API].

---

## 11. Quilting, puffer, padding

- **Layer Clone (Over/Under):** copies a piece in its 3D state; outlines **and internal lines** sew to the copy automatically [MD:47358338558745][FG24][OFFICIAL].
- **Pressure (Simulation Properties)** [FG24 p.55][MD:47358312998809][OFFICIAL]:
  - Positive pushes into the back face; negative into the front face.
  - "Make sure the garment is sewn ... before applying Pressure ... only applied to pattern pieces that have a Layer Clone."
  - Use **equal and opposite** values on outer and inner, "or patterns will fly away".
  - CLO's worked example: outer **+10**, inner **-10** [CLO:115012381348].
- **Fill tool (CLO 6.2; not documented for MD)** [CLO:4409103548953][OFFICIAL, CLO-only]:
  - Duplicates and auto-sews the pieces, including internal lines; then click the grey quilt lines on.
  - Filler Type; **Weight** (split by area across the selected pieces); **Quilting Distance** (enter the widest gap between quilt lines). The volume
    is derived from these.
- **Practitioner values:**
  - SIGGRAPH Pixel puffer: internal lines across the body, Layer Clone (Over), **-30 lower / +30 upper**, then a zipper
    [https://blog.siggraph.org/2022/07/creating-stylized-garments-for-pixel-with-marvelous-designer.html/][PRACTITIONER].
  - Stylised puffer: Superimpose (Over) inner and outer with a light pressure of **about 1-5**
    [https://www.therookies.co/blog/guide-to-creating-stylised-3d-clothing-for-a-personal-project/][PRACTITIONER].
  - Down jacket (hex quilting) [MDC:48273688785177][PRACTITIONER]:
    1. Hex internal lines, offset-repeated.
    2. Clone over.
    3. **Flip the normals of the rear piece so all normals point outward.**
    4. Pressure **10** on a lightweight nylon preset.
    - With both normals outward the same sign works; with a plain Layer Clone use opposite signs [UNVERIFIED reconciliation].
  - Pillow: both normals outward, pressure **about 20**, gravity set to 0 for testing
    [https://www.versluis.com/2016/05/how-to-create-a-pillow-in-marvelous-designer/][PRACTITIONER].
  - Large quilted items: equal and opposite pressure, equal areas, normals checked, **PD 20 first, then 10** [MDC:48273505364889][PRACTITIONER].
  - Changing pressure mid-sim only takes effect after a pattern reset (bug, 2021) [MDC:48275512363801 staff][OFFICIAL].
  - Gwyn Conaway's puff-jacket lesson: the fabric preset and pressure combination; stitch internal seams with pressure for quilting; patterning set
    pockets over a puff garment [http://gwynconawayart.com/the-talking-threads][PRACTITIONER].
  - The official MD 9.5 Padded Jacket tutorial exists as a video [YT:GxWfMNf44KY][SNIPPET].
- **Padding without inflation:**
  - Add Pattern Thickness: Add'l Thickness-Rendering (visual only; Extrusion Both/Forward/Backward; Front/Back/Seam faces; Side Geometry Curvature
    % and Resolution; UV expansion) [MD:47358238232985][CLO:44177925839897][OFFICIAL].
  - Bond for stiffness [MD:47358358998809]; Seam Taping presets (Fusible common/lapel/nonwoven/small parts, Reinforcement bone pocket/under collar)
    [MD:47358218656921].
- **API:**
  - LayerClonePatternPiecePos/Move(pattern, x, y, bUnder); OffsetAsInternalLine(pattern, line, number, distance, bReverse, bExtend);
    DistribueInternalLinesbetweenSegments(...) (sic); AddSeamlinePairGroup [API].
  - **Pressure is not exposed** (no def contains "Pressure") [API], so a scripted puffer needs a manual UI step. Whether pattern JSON carries pressure
    is [UNVERIFIED].

---

## 12. Graphics, prints, logos, embroidery, patches, badges, decals

- **Applying a graphic** [MD:47358239678745][FG24][OFFICIAL]:
  - Graphic (2D Pattern) or Graphic (3D Pattern) tool, or right-click a library image > Add as Graphic.
  - Formats: PNG, JPEG, PDF, AI, PS(D). AI or PDF artboards are chosen in a dialog. Export the art in **RGB**; transparency survives in AI or PNG.
  - Placing in 2D opens "Add Graphic": Width/Height (linked aspect), Position by **Outline** or **Center** distances.
  - The PBR generator makes displacement, opacity, roughness and metalness maps (2024.1).
- **Editing:**
  - Only **Transform Graphic** selects graphics.
  - Right-click: Duplicate to Symmetric, Flip, Tile, Order, Rotate, Revert, **Lock Placement (2026.1)**.
  - Right-click while scaling gives a precision box [MD:47358146871065][FG24].
  - Removing tracing "graphic trims": Transform Graphic > right-click the pattern > Delete
    [https://www.versluis.com/2022/10/how-to-remove-graphic-trims-from-pattern-pieces-in-marvelous-designer/][PRACTITIONER].
- **Properties** [MD:47358146871065][MD:47358288909337][OFFICIAL]:
  - Classification: Embroidery, Logo, Print, Wash.
  - Face Front/Back/Both; Tile X/Y/Pattern.
  - **Over Seamline** with **Tolerance (mm)**, which must exceed the seam-length difference shown by Edit Sewing; it can't be combined with Tile.
  - Fur Trimmer (2026.0).
  - Transform: angle, width, height, **Z-Offset**; raise the Z-Offset when the fabric carries displacement.
  - Material types: Fabric_Matte, Shiny, Silk/Satin, Velvet, Fur_Strand, Leather, Metal, Plastic.
  - Normal map Generate plus Intensity; graphic normal -10..10 [MD:47358344070937].
  - Displacement: amount, shift, clipping, PD >= 1, keep continuity.
  - Opacity map RGB or Alpha.
  - Roughness intensity 0-**50 (default)**-100; for metal foil use about Roughness 10 and Reflection 90.
- **Newer features:** Blend Graphic with Fabric (2025.0), placement by measurement (2025.2), Graphic On/Off toggle (2026.0) [MD:47358120307353][MD:55837641308313].
- **Embroidery with thickness (CLO FAQ)** [CLO:115013821908][OFFICIAL]:
  1. Rectangle pattern with the embroidery texture; internal lines in the motif shape > cut.
  2. Duplicate the outline as an internal shape on the garment; sew.
  3. Fabric preset **Fusible Rigid**, **PD 5**.
  - Flat embroidery is just a Graphic.
  - Video: "Express Embroidery with Thickness" [YT:unFS2e09qd8][SNIPPET].
- **Embroidered patch (CLOTG p.24-27)** [OFFICIAL]:
  1. Cleaned PNG plus a blurred displacement map (white raised, black flat).
  2. Rectangle pattern with the PNG graphic; internal lines around it > cut out the patch.
  3. Sew it onto the garment.
  4. Raise the normal intensity; displacement height; clipping; keep continuity; shift; PD.
- **Pitfalls:**
  - A printed pattern piece sewn on shows an "embossed background"; use the Graphic tool directly instead [MDC:48276783527577][PRACTITIONER].
  - Graphics can't cover buttonholes or topstitch on export; the buttonhole is a mesh with a decal [MDC:48275099345689][PRACTITIONER].
- **3D badge or rigid patch:**
  - Thick pattern patch (Add'l Thickness-Rendering, Bond, topstitch around); or Convert Pattern > to Trim (2025.2) once shaped [MD:51753492522265][OFFICIAL].
  - The CLO equivalent is Convert to Trim [CLO:5961322479769].
  - Woven labels: practitioners bake weave detail to maps [MDC:48277115504921][PRACTITIONER].
- **Decals with normal maps:** a graphic with its own normal (Generate, or "use same map as fabric") plus displacement; the normal-map blending method
  is set in the UV Editor [MD:47358274479129]; API SetNormalBlendingMethod [API][OFFICIAL].
- **Emblem on a back panel [UNVERIFIED steps; API calls OFFICIAL]:**
  1. `import_api.ImportAsGraphicW(path)`.
  2. styleIdx = `utility_api.GetGraphicStyleCount()-1`.
  3. `utility_api.AddGraphicStyleToPattern(backIdx, styleIdx, x, y, w, h, face, zOffset, angle)`:
     - x and y are the **centre** of the graphic in pattern-local mm, origin at the top-left, **y downward** ("in a 100x100 pattern, the
       bottom-right corner is (100,100)").
     - face: 0 Front, 1 Back, 2 Both.
  4. Verify with `GetGraphicStylePosition(styleIdx, True)`, which returns {pattern: [positions]} [API].
  - For "centre back, 120 mm below the collar", compute x = width/2 and y = 120 + h/2 from the pattern bbox.
- **Text:** no Text tool was found in the MD docs; supply text as AI, PDF or PNG artwork [UNVERIFIED absence].
- **API:**
  - Import: ImportAsGraphic(W)(path), ImportGraphicStyleFromImage(path)->bool.
  - Style edits: ReplaceGraphicStyleFromImage(idx, img, anchor 0 centre .. 8 left-up), SetGraphicStyleDimensions(idx, w, h), SetGraphicStyleWidth and
    SetGraphicStyleHeight(idx, v, bOnly), SetGraphicStyleName, SetGraphicStyleColor.
  - Maps: SetGraphic{BaseColor, Normal, Displacement, Opacity, Roughness, Metalness}MapTexture([idx,] path) and their Get twins.
  - Colorways: SetGraphicStyleToGraphic(style, graphic, assignOption 1 current colorway / 2 all unlinked / 3 all linked).
  - Queries: GetTotalGraphicItemQuantity, GetGraphicStyleName and GetGraphicStyleDimensions [API].
  - Changelog: "AddGraphicToPattern" was added in 2025.0.157 and 2025.1.107 [APICL].
  - [RT] PlaceGraphicOnInternalShape and AddGraphicStyleToPatternV2 [RAPI][UNVERIFIED].

---

## 13. Metal hardware and charms (bells, cat charms, gems, keychains)

- **Importing a trim** [FG24 p.61][MD:47358285834137][OFFICIAL]:
  - Library > Hardware and Trims (OBJ folder) > Add to Workspace, or File > Import > OBJ/FBX/USD with Object Type **Trim**.
  - Pick the creation unit (a wrong unit means a wrong size). It loads on the floor.
  - Glue bottle > hover > click. Click the glue bottle again to re-place. The scale gizmo is the yellow centre cube for uniform scale.
- **Trim styles (2025.0):** Object Browser > Trim. Add .trm/.obj/.fbx/.zip, Assign, Copy, delete unused. **.TRM** is the native format; it saves with
  Position Original or Reset [MD:47358155635481][MD:47358353673753].
- **Related features:** Trim Mirror Paste (2025.1) [MD:47358120307353]; SBSAR materials on trims [MD:47358170767897]; Convert Pattern > to Trim or
  Avatar Accessory (2025.2) [MD:51753492522265].
- **Behaviour:**
  - Glue gives a rigid single-point attachment.
  - Tack on Trim gives multi-point attachments (2025.0).
  - States Freeze, Activate or Deactivate; Stiffness; Weight; Collision with Collision Thickness; Skin Offset; friction.
  - The trim cache records to its own layer under the garment layer (2025.0).
  - GPU trim simulation (2026.0) [MD:47358146261913][MD:48955485213209][MD:47358187139609][MD:55837641308313].
  - Legacy note: "Load as Trim: due to nonfunctional collision detection, objects pass through garments (ver3.0.0)" [MD:47358223288601]. Collision
    for trims arrived in v11 and simulation-with-collision in 2024.0 [MD:47358170563481].
- **Accessory registration (.zacs)** [MD:47358145246361][OFFICIAL]:
  - Types: hair, shoes, glasses, **earrings**, hat. Rigged type (2026.0) merges same-name joints.
  - Modelling rules: Y-up, mm; mesh names (earring_r/earring_l); transforms zeroed.
  - Wrap complex contact areas in a transparent **dummy mesh**.
  - Export **FBX**, which carries units; OBJ carries none.
  - Earring-style charms belong here.
- **Charm recipe [UNVERIFIED synthesis of OFFICIAL behaviours]:**
  1. Model the charm with its jump ring or bail, at real size in mm. Use Polygon Optimization if heavy.
  2. Import it as a trim and switch **Collision ON before attaching**.
  3. Use Direct Positioning, then **Tack on Trim** from the ring to the garment (1-2 points) so it hangs and swings. Glue would make it rigid.
  4. State **Activate**, a realistic Weight (a few grams).
  5. Simulate with CPU, or GPU on 2026.0+. Record the animation.
  - Gems sitting flush on fabric: Glue plus Collision OFF.
  - Bells on a choker: tack to an internal line of the band.
  - Keychain chains: a few linked trims, or one pre-rigged chain imported as an avatar animated outside MD [MDC:48275231244825][PRACTITIONER].
- **Material:**
  - Trim material is per mesh part (button-as-trim colours per part [CLOTG p.56-57]).
  - API: `SetTrimMaterialProperties(style, mesh, {'MaterialType': '0'..'14', 'Metalness': '..', 'Roughness': '..', 'ReflectionIntensity': '..',
    'NormalMapIntensity': '..', 'Opacity': '..', 'RoughnessMapIntensity': '..', 'RoughnessMapInvert': 'true'})`, plus
    `SetTrimStyleColor(style, mesh -1 all, r,g,b,a | colorName)` [API][OFFICIAL].
  - The meaning of each of the 15 MaterialType indices is undocumented [UNVERIFIED].
- **API (trims):**
  - Import: ImportTrim(path, bTranslateToOrigin: true = move to (0,0)); ImportFile(path, opt) and ImportOBJ(path, opt) with ImportObjectType=1.
  - Queries: GetTrimStyleCount(usedOnly), GetTrimStyleIndex(name), GetTrimStyleName(idx).
  - SetTrimDisplaySettings(option 0 Button / 1 Pipings / 2 Bond-Skive / 3 Puckering / 4 All Trims / 5 All, show) [API].
  - GetTrimStyleCount returned 0 with trims present in one measurement [RAPI][PRACTITIONER].
  - Glue, tack, transform, weight, state and stiffness have no documented setters.

---

## 14. MD Python API: relevant functions (from list.html unless marked [RT])

| Module | Function (documented arguments) | Detail use |
|---|---|---|
| pattern_api | AddSegmentTopstitch(patternIdx, lineIdx, styleIdx)->bool | Edge topstitch |
| pattern_api | AddSeamlineTopstitch(seamGroupIdx, startRatio %, endRatio %, styleIdx)->bool | Seam topstitch |
| pattern_api | Get/SetPatternAssignedTopstitch{Style, ExtendStart, ExtendEnd, Curved, CurvedLength(int), CurvedRightAngled, ZOffset(float)} | Per-instance edits |
| pattern_api | GetTopstitchStyleList(), ImportTopStitchStyle(.sst), Get/SetTopstitchStyleModelType(idx, 0 OBJ / 1 Texture) | Styles |
| pattern_api | LayerClonePatternPiecePos(idx, x, y, bUnder), LayerClonePatternPieceMove(idx, dx, dy, bUnder) | Quilting, linings, sheer layers |
| pattern_api | SetPatternLayer(idx, layer), GetPatternLayer, SetPatternFreeze, SetPatternStrengthen, Set/IsPatternPieceSolidify, Set/GetPatternPieceSolidifyStrengthen | Pockets, straps, holding shapes |
| pattern_api | SetPatternPieceElastic / ElasticStrength / ElasticStrengthRatio(int) / ElasticSegmentLength / ElasticTotalLength(idx, line or -1, ...) | Bands; ratio 100 = non-stretch tape (FG24) |
| pattern_api | SetPatternPieceShirring / ShirringInterval / ShirringHeight / ShirringExtend | Neck tape, gathers |
| pattern_api | SetPatternPieceSeamtaping(idx, line, bool), SetPatternPieceSametapingWidth (sic) | Obi, ribbon tails, eyelets |
| pattern_api | SetAddlThicknessCollision(idx, mm), GetAddlThicknessCollisionValue | Tapes close to the body; inflated hems |
| pattern_api | Set/GetParticleDistanceOfPattern(idx, mm), SetParticleDistanceOfPatterns(mm); error return = MIN_PARTICLE_DISTANCE 0.8 | Small trims at 0.8-5 mm |
| pattern_api | OffsetAsInternalLine(idx, line, number, distance, bReverse, bExtend), DistribueInternalLinesbetweenSegments(...) | Quilt lines, plackets, neck tape offsets |
| pattern_api | CreateInternalShapeWithPoints(idx, [(x,y,type)], closed), ConvertToInternalLine(idx, child) | Pocket marks, eyelet circles |
| pattern_api | AddSeamlinePairGroup (3 overloads: outline/outline, outline/inner shape, inner shape/inner shape) | Patches, loops, straps |
| import_api | ImportTrim(path, bTranslateToOrigin); ImportFile(path, opt) (0 avatar, 1 trim); ImportOBJ/ImportFBX(path, opt) | Hardware |
| import_api | ImportAsGraphic(W)(path); ImportGraphicStyleFromImage(path) | Logos |
| utility_api | AddGraphicStyleToPattern(pattern, style, x, y, w, h, face 0/1/2, zOffset, angle) | Place an emblem |
| utility_api | ReplaceGraphicStyleFromImage(idx, img, anchor 0-8); SetGraphicStyle{Dimensions, Width, Height, Name, Color}; SetGraphic*MapTexture; SetGraphicStyleToGraphic; GetGraphicStylePosition | Graphic styles |
| utility_api | SetZipperStyle{Name, FunctionType 0-2, AssetType 0-6, TeethType 0-1, TeethWidth mm, Weight g, TapeThickness mm}; SetZipper{Slider, Puller, TopStopper, BottomStopper}Style(idx, file) | Zipper look |
| utility_api | Set/GetButtonHeadStyleColor(style, mesh -1/0/1, rgba), Set/GetButtonHoleStyleColor | Button colours |
| utility_api | SetTrimStyleColor, Set/GetTrimMaterialProperties, GetTrimStyle{Count, Index, Name}, SetTrimDisplaySettings | Hardware material |
| utility_api | Set/GetTopStitchColor(style, line), Set/GetTopStitchOpacity, GetTopStitch{Count, Index, Name} | Stitch colours |
| utility_api | SetAvatarProperties(idx, {'SkinOffsetMM', 'StaticFriction', 'KineticFriction'}), GetAvatarProperties | Avatar-type buckles |
| utility_api | Set3DGarmentRenderingStyle(0 textured, 1 thick textured, 2 mono, 3 translucent, 4 mesh, 5 thick back, 6 random) | Inspect rendering thickness |
| fabric_api | SetOpacityIntensity(fab, face, %), SetOpacityMapImageGivenFilePath(path[, fab]), SetMaterialType, SetMetalness, SetReflectionIntensity/Roughness, SetNormalMapIntensity | Sheer, metal, lace |
| fabric_api | SetPBRMaterialDisplacementMap(fab, path), SetPBRMaterialDisplacementMapValue(fab, amount, shift, clipping, pd, keep) | Lace and embroidery relief |
| fabric_api | CreateZfabFromTextures(zfab, base, normal, disp, opacity, rough, metal) | Lace and mesh fabrics |
| [RT] pattern_api | AddButtonToPattern(int, float, float, float)->bool, AddButtonHoleToPattern(same) | Button placement (args unnamed) [RAPI] |
| [RT] | GenerateZippersFromObj, PlaceTopstitchOnInternalLine, PlaceGraphicOnInternalShape, AddGraphicStyleToPatternV2, SetTopStitch{WidthValue, DistanceValue, NumberOfLines}, CutPatternAlongInternalShapes, TransformAOPOnFabric, AddTextureToPatterns | Undocumented [RAPI][UNVERIFIED] |

- **Not exposed in the docs:**
  - Zipper creation, piping, binding, puckering, lacing, Pressure, Glue, Tack / Tack on Trim / Line Tack.
  - Trim weight, collision, stiffness, state and transform; Press; Superimpose; Convert to Hole.
  - Fur parameters; fold angle (pattern JSON FoldData only); Steam; pins (except remove).
- **Workaround:** pattern JSON round trip (ExportPatternJSON / ImportPatternJSON, with ButtonHeadList, ButtonHoleList, FoldData and bIsTurned).
  ImportPatternJSON **replaces the scene** [RAPI][PRACTITIONER measurement].

---

## 15. Cross-cutting numbers cheat-sheet

| Setting | Value | Source / label |
|---|---|---|
| Buckle skin offset; fabric collision when threading | 0.5-1 mm; 0.5-1 mm | FG24, OFFICIAL |
| Morph-target trim fit | Morphing Frame Count 30 | MD:47358153407257, OFFICIAL |
| Eyelet (Button tool) | width 10 mm, thickness 2 mm; hole = internal circle Cut & Sew + opacity 0 | YT:yPsToQ4naFc, OFFICIAL staff |
| Fabric eyelet PD | 0.8 mm (also the API minimum PD) | CLOTG p.70, API, OFFICIAL |
| Neck tape | offset 0.5 mm; upper edge 5 mm shorter; PD 0.8 | CLOTG p.4-5, OFFICIAL |
| Bead, gem, sequin build sizes | bead 50 x 50 mm; gem pattern +50%; sequin 10 x 10 mm; rivet parts large (about 200 mm) | CLOTG, OFFICIAL |
| Embroidery with thickness | Fusible Rigid preset, PD 5 | CLO:115013821908, OFFICIAL |
| Piping | width 1-15 mm; PD 1-5 (CLO default 1.5) | MD:47358232127129, CLO:115012380128, OFFICIAL |
| Binding | width 1-50 mm; length 50-200%; PD 4-20 | MD:47358290200217, OFFICIAL |
| Topstitch | SPI-11 standard; stitch count 1-5; thread 0.2 mm default; topstitch normal -10..10 | MD:47358128286617, MDC:48277238570265 |
| Custom OBJ button or topstitch | +Y face, origin contact, mm, under 1000 vertices | MD:47358452715161, MD:47358155220249, OFFICIAL |
| Buttonhole Z-offset | default 0.13 mm | MD:47358387376025, OFFICIAL |
| Elastic | default 80%; 100% = mobilon tape (no stretch) | FG24, OFFICIAL |
| Pressure | +/-10 (CLO); +/-30 (Pixel); 1-5 (stylised); 10 with flipped normals; about 20 pillow | CLO:115012381348; practitioners |
| Displacement | Amount sets the white height; PD >= 1 mm over wide areas | CLO:360025439933, OFFICIAL |
| Graphic roughness | default 50; metal foil about roughness 10 / reflection 90 | MD:47358146871065, OFFICIAL |
| Kimono obi | body shrinkage 80 temporarily, then 100; PD 5; seam taping + solidify | note.com MD-Japan, OFFICIAL |
| Small trims PD | 3 (buttonholes); 5 for most details | Rookies (Nina), PRACTITIONER |
| Chaos-cloth export | collision 2.5 -> 5 mm; layers as textures | MD:47358145573401, OFFICIAL |

---

## 16. Confidence gaps and what to verify on the live MD 2026.1

1. Bow, tie, tassel and webbing-tip recipes are syntheses. Test loop pressure (+/-3-5), tail Seam Taping, and tack versus glue for metal tips.
2. AddButtonToPattern and AddButtonHoleToPattern argument order (runtime only). Probe on a 100 x 100 mm test pattern and read back through
   ExportPatternJSON ButtonHeadList.
3. Whether Fur_Strand is selectable through fabric_api.SetMaterialType, and with which index. Whether the 15 trim MaterialType indices map to the UI
   material list.
4. Whether an OBJ topstitch can carry chain links cleanly (orientation per link; it hides during simulation).
5. Glued-trim collision. Staff call collision-before-glue the rule, and a 2022 bug was acknowledged; retest on 2026.x CPU and GPU.
6. Whether pattern JSON stores Pressure, Layer and Bond (the API has no pressure setter).
7. Snap fasteners: no official snap tool was found; confirm whether the MD library ships snap button presets (Hardware and Trims > Button).
8. Video-only sources whose transcripts were blocked: YT:lgHoznZonGg (accessories, knots), YT:xP_hLt5uVLI (threading through OBJ),
   YT:ZdWcPtKl4Hs (buckles and straps), YT:PbKhPFeqxqA (ribbons), YT:GxWfMNf44KY (padded jacket). Watch them for exact numbers.
