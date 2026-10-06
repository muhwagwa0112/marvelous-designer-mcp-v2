# Marvelous Designer 2024.0 - 2026.1: new features and UI-only tools, and how to automate each

Compiled 2026-10-06 for a script and UI-automation layer. The build on this machine is MD 2026.1.149 Personal (Windows, Qt6, CPython 3.11, Korean UI language).

## Legend

**Routes:** (a) Python API call; (b) pattern JSON field (`ExportPatternJSON` / `ImportPatternJSON`); (c) file content (`.zprj`, `.zpac`, `.zfab`, `.jfab`, `.smp`, presets); (d) UI only (menu, toolbar or hotkey that UI automation can trigger).

**Confidence:** H = official doc or verified on this machine. M = consistent indirect evidence. L = inference. UNVERIFIED = nobody has run it.

**Source tags:**
- `Z<id>` = https://support.marvelousdesigner.com/hc/en-us/articles/<id>. All 719 articles were pulled through `/api/v2/help_center/en-us/articles.json?per_page=100&page=1..8`.
- `API` = https://developer.marvelousdesigner.com/list.html (the "API 0.1" docs, covering 2024.2.189 to 2025.1.201); changelog at /changelog.html; option types at /optiontype.html.
- `RT` = live signature dump of 2026.1.149, 653 functions (`D:\MarvD-mcp\tests\fixtures\host-evidence\policy-preparation-probe-runtime.json`). "[RT]" means the function exists at runtime but is not in the docs.
- `REG` = `HKCU\Software\CLO Virtual Fashion\Marvelous Designer Personal\preference`. This is MD's QSettings tree: menu object names, action objectNames, current shortcuts and `default_ShortcutKey`. Dumped to (reg_pref.txt: research dump, not shipped).
- `EXE` = the default action/shortcut string table inside `MarvelousDesigner_Personal.exe`.
- `QM` = `Language\MD_ko.qm`, with 5,746 English-to-Korean label pairs, dumped to (md_ko_labels.tsv: research dump, not shipped).
- `TIP` = `Style\Tooltip_Info.xml`, which lists 677 action objectNames shared with CLO, dumped to (md_actions.txt: research dump, not shipped).
- `UIC` = `D:\MarvD-mcp\src\marvd_mcp\data\ui_catalog.json`: automation_ids verified against the live UIA tree.
- `PAC` = a string scan of a real `.zprj` / `.zpac` / `.pac` from this machine ((pac_sample.bin: research dump, not shipped)).
- `LOC` = local MarvD measurements ((api-reference.md: research dump, not shipped)).
- `MATTY` = https://github.com/matty/marvelous-designer-plugins (md-conventions.md, measured on 2026.0.315).
- `PRIOR` = (community-tips.md: research dump, not shipped) (practitioner values).
- `CG` = CGChannel, https://www.cgchannel.com/{2024/04,2024/06,2024/10,2025/04,2025/08,2025/11,2026/04,2026/08}/clo-virtual-fashion-releases-marvelous-designer-{2024-0,2024-1,2024-2,2025-0,2025-1,2025-2,2026-0,2026-1}/
- `80` = https://80.lv/articles/marvelous-designer-2024-2-now-available and https://80.lv/articles/marvelous-designer-2025-1-now-available
- `DP` = https://digitalproduction.com/2025/11/18/marvelous-designer-2025-2-metahumans-pleats-keyframes/
- `YT` = official video descriptions at youtube.com/watch?v=… : hM6viQZeHPI (2026.1 overview), YidfV2v9c-Y (2026.0 overview), mNiP-vMqExs (2025.2 overview), PKl4Wau9ZzY (2024.2 Add Thickness), sfu77PLuze4 (2024 Puckering), 5crSwqh2zKQ (Lacing), fjT6epUg5W8 (3D Pencil).
- `CLO` = support.clo3d.com/hc/en-us/articles/… (same simulation engine): 115012381348 Pressure, 360025440553 Shirring, 115012381408 Solidify, 115012381468 Strengthen.

---

## 0. Executive summary: what can be automated, and how

1. **The API covers most per-pattern physics flags** [API, H]:
   - Freeze, Strengthen, Solidify (with strength), Layer, Shrinkage weft/warp, Particle Distance, Add'l Collision Thickness
   - Elastic, Shirring and Seam Taping setters, Mesh Type, Layer Clone, Arrangement
   - Simulation settings, including GPU via `SetSimulationQuality(q, 1)`
   - Animation recording, UV packing and baking, Topstitch, Graphics, Zipper and Button styles, Wind, Avatar soft body and skin offset
2. **Neither the API nor the runtime exposes these** [API+RT, H]:
   - Pressure, Tack (all kinds), adding pins, Fold Arrangement, the Pleats tools, Superimpose, Steam
   - Bond/Skive, Puckering, Piping/Binding, creating a zipper or button on a seam, Glue trim
   - Retopology lines, 3D Pen/Flatten, Auto Fitting, the avatar size editor, fit maps, keyframes, Seamline Rip, Lacing
   - The AI tools, which are online and opt-in
3. **Pattern JSON carries some fields that have no setter call** [LOC/MATTY, H]:
   - Seam `FoldData{iAngle,iStrength}`, `bIsTurned` (Press), and partial-sewing `LengthParam{fStart,fEnd}`
   - `NotchList`, `OuterSeamAllowanceList`, `ButtonHeadList` / `ButtonHoleList`, `IsHalfSymmetric`, grainline
   - `strSuperImposeSide` (writing it is UNVERIFIED)
   - **ImportPatternJSON replaces the whole scene, and MD validates nothing.**
4. **A `.zprj` file can be read programmatically** [PAC, H]:
   - It is a `" ZPRJ       CLO "` header (u32 fields include the ZIP offset and length) followed by a ZIP.
   - The ZIP holds `<uuid>.zpac` (itself a `" ZPAC       CLO "` header plus a ZIP holding a binary `<uuid>.pac`), `_0.avt`, `.anm`, `.smp`, an Environment `.xml` (plain-text Wind and Light), `.cmt` / `.cmp` camera text, `displaysettings.json` and `fitmapsettings.json`.
   - `.pac` is typed key/value data with readable keys, for example `fPressure`, `fLu`/`fLv` (probably shrinkage), `iLayer`, `bActive`, `bSolidified`, `fSolidifyIntensity`, `bFreeze`, `bSuperimposed`, `fAdditionalCollisionThickness`, `fAdditionalRenderingThickness`, `iThickExtrusionDirection`, `listPin`, `listTackLine`, `listSteamStroke`, `listFoldGuideLine`, `bSeamTaping`, `listOuterPuckering`, `fRubberBandRatio`, `uiFoldAngleMode`, `bIsFur` + `fFur*` and `bSeamlineRip*`.
   - **Reading back UI-only state is feasible.** Writing it (patch a value in place, re-zip, fix the header lengths) is EXPERIMENTAL [L].
5. **UI automation works on stable Qt objectNames.** The UIA `AutomationId` is the Qt objectName [UIC, H]:
   - Toolbar tools are `CheckBox` controls with ids such as `actionFold_Pattern`, `actionSteam`, `action_Pleats`, `actionWeave2D` (Lacing) and `action_EditZipper`.
   - Menu items are `MenuItem`, with the action name as id.
   - Dialogs use dotted paths, e.g. `MVSingleApplication.ExportOBJ.frameDialogButtons.okButton`.
   - The full menu-to-action map and the shortcuts are in the registry (§5, §6).
   - **Main Menu ▶ Edit ▶ Context Menu ▶ {2D Pattern | 3D Garment | Avatar | Display | Materials | Sewing}** mirrors the right-click menus [Z47358146159769, REG]. Selection-based commands therefore run as `pattern_api.SelectPatternViaIndex` → menu item or hotkey, with no viewport right-click.
6. **Canvas tools need screen coordinates.** This covers Tack, Pin, Fold Arrangement, Steam, Zipper, Piping, Binding, Glue, Seamline Rip, 3D Pen, Flatten and the measure tools.
   - Get the camera: `export_api.GenerateZcmrFrom3DWindow(path, True)` then `utility_api.GetCustomViewInformation()` returns a 3x4 `cameraMatrix` and `fov` = 40 [API, H].
   - Project OBJ vertices (mm) into the viewport rectangle reported by UIA.
   - Hit-test with `GetPatternIndexFrom3DView(x, y)` or `GetPatternIndexFrom2DView(x, y)`; their coordinate space is UNVERIFIED.
   - **W+click pinning fails under a Korean IME**, so switch the input language to English first [Z47358422800537, H].
7. **Threading:** MD's Python runs only while a script runs, and it holds the main thread [MATTY, H]. Interleave API call → return → UIA action → API readback, or use a listener that pumps Qt messages, as MarvD does.
8. **Template injection is the robust route for UI-only state:**
   - Author the state once in the UI: pressure pair, tacks, pins, glued trims, piping/binding, puckering, bond/skive, topology, fur fabric.
   - Save it as `.zpac` / `.zprj` or a Modular block, then load it with `ImportZpac` or `ImportZprj(opt.bAppend=True)`.
   - Presets do the same job where they exist: `.smp` (`ImportSMP`), `.zfab`/`.jfab` (`AddFabric`), `.ssp` sewing style, `.PTP` puckering, `.ZFRAY` fray, and `.avs`/`.mea`/`.arr`/`.pan`/`.iks` for avatars.

---

## 1. Release timeline (automation-relevant items in bold)

Sources: Z47358170563481 (2024.x), Z47358120307353 (2025.x), Z55837641308313 (2026.0), Z59743730927129 (2026.1), CG, 80, DP, YT.

**2024.0 (Feb 28 2024)**
- Multiple Wind Controllers, Video Capture, Soft Body (default avatars), Auto Convert to Avatar, EveryWear, LiveSync, **Puckering**, Scene & Prop collision.
- Symmetrical 3D State, Match 2D Pattern Measurements, **Partial Strengthen**, arithmetic in input fields.
- Remeshing split into Quad (Grid) and Triangle / Quad (Optimized). Polygon Optimization for trims, buttons and zippers. USD sim-data export. 18 MetaHuman bodies.

**2024.1 (Jun 17 2024)**
- **AI Texture / AI Graphic Generator** (beta, online), PBR Map Generator, Trim Window.
- Patch Style (Grid/Uniform), Layer Depth display, 2D Ruler, Show/Hide 3D Color.
- USD animation, Hand Pose, UV packing with nesting (Fidelity, Advanced Placement), Density renamed to Weight (gsm).

**2024.2 (Oct 21 2024)**
- **GPU simulation matches CPU collision**, **Trim simulation with collision** (CPU only then), Advanced Pinching with soft selection, GoZ.
- **Thickness extrusion direction**, Duplicate Pins to Symmetric Pattern, Buttonhole Z-offset, Piping closed end, **Seam Tape Extension**.
- Simulation toolbar CPU/GPU plus Animation (Stable).

**2025.0 (Apr 30 2025)**
- UI overhaul: Render and CONNECT menus, tabbed Object Browser. The Hotkey List and Window Switcher were removed.
- **Keyframe Animation**, quad improvement, IK Joint Mapping, Side/Back UV expansion, **[Beta] Fur Strand**, Auto Convert to Motion, Modular Library, New Library.
- Schematic Render, **Auto Sewing**, **Garment Fit Properties**, **Sculpt in the 3D window**, Two-way zippers, Register Accessory (`.zacs`), USDZ.
- **Tack on Trims**. The Stress Map option returned. Seamline Property expanded (`.ssp`). "Re-target Draping" renamed to **"Re-drape 3D Arrangement"**.

**2025.1 (Aug 21 2025)**
- **Off-avatar 3D Pen** (P toggles avatar or air), **Keep Topology in Auto Fitting**, **Pattern Drafter (beta)**, Soft Body for unrigged avatars, Denim Wet Wash, **AI Pose Generator (beta)**, Zipper Style.
- Group Internal Lines (Ctrl+G), Trim Mirror Paste, Print on Fabric, Import/Export Presets, Flatten-merge (Shift+Enter).
- API: `.py` plug-ins via the Plug-in Manager, and pip.

**2025.2 (Nov 17 2025)**
- **Convert Pattern to Trim / Accessory**, MetaHuman DNA importer.
- **Keyable Pressure, Solidify, Shrinkage, Tack**, and trim weight.
- EveryWear FBX, **Pleat Creation Tool** (Knife/Box/Accordion), Soft Body on GPU (NVIDIA), Instant Simulation Stop, **Pin Group Selection**, **Edit Zipper**.
- **The Script menu was renamed Plugins.** Graphic placement by measurement. Paths are no longer limited to 255 characters.

**2026.0 (Apr 20 2026)**
- **Lacing**, **3D Pencil**, Preserve 3D Shape on 2D Scaling, EveryWear Template Rigging (beta), Toon Shader, **GPU trim simulation**, **Isolate Selection (Shift+I)**.
- Timeline markers, **Steam Eraser**, fur that respects seams, **Pattern Archive**, Graphic On/Off, Pattern Drafter edit mode.
- **Fit maps on 2D patterns**, **fabric-aware Strain Map**, Blend Shape Avatar, glTF/VRM, export range, faster retopology, weld turned seams.

**2026.1 (Aug 24 2026)**
- Edit Lacing, 3D Pencil symmetry lock, **Variable Fold Angle**, symmetry sync, zipper placement and end extension.
- **Brush Pinching**, **Pinching Simulation Override**, **[Beta] Seamline Rip**, macOS Metal GPU, collision thickness direction now follows rendering.
- OBJ UV preservation, Lock Graphics, Blend Shape Animation, camera import/export, **Toolbar Customization (JSON)**, **Global Menu Search (Windows)**, time-based autosave.

**API documentation status:** the docs stop at 2025.1.201. The 2026.1 runtime has about 110 undocumented functions [API, RT, H].

---

## 2. Automation primitives

### 2.1 Python API essentials [API, RT, LOC, MATTY]

- **Module sizes in 2026.1.149:** pattern_api 183, utility_api 299, fabric_api 111, export_api 36, import_api 21, rest_api 3.
- **Conventions:**
  - Units are mm; the 2D y axis points up.
  - Setters return None, and many have no getter.
  - **There is no undo.** Checkpoint with `ExportZPrj` and `ImportZprj`.
- **Selection** [API, H]: `pattern_api.SelectPatternViaIndex(idx, keepPrev)`, `SelectPatternViaName(name, keepPrev)` and `GetSelectedPattern()`. These enable the "select by API, fire a UI command" pattern.
- **Hit-testing:** `GetPatternIndexFrom3DView(x, y)` and `GetPatternIndexFrom2DView(x, y)` [API; coordinate space UNVERIFIED].
- **Camera** [API, H]:
  - `SetCamViewPoint(n)`: 0 bottom, 1 3/4 right, 2 front, 3 3/4 left, 4 right, 5 top, 6 left, 7 focus zoom, 8 back, 9 zoom extents.
  - `GenerateZcmrFrom3DWindow(path, addToList)`, `GetCustomViewInformation()` (cameraMatrix + fov), `LoadCustomViewIn3DWindow(i)`, `Refresh3DWindow()`.
- **Display toggles** [API, H]:
  - `SetGarmentDisplayProperties(opt, show)`: 0 Garment, 1 Archived, 2 Seamlines, 3 Internal lines, 4 Baselines, 5 3D Pen, 6 Threads, 7 Pins, 8 Garment measures, 9 2D measures, 10 Fitting suit, 11 All.
  - `SetShowHideColorOptions(opt, show)`: 0 All, 1 Freeze, 2 Strengthen, 3 Solidify, 4 Layer, 5 to 9 mesh variants.
  - `SetEnvironmentDisplayProperties` also exists.
- **Plug-ins:** registered `.py` plug-ins appear as menu items under **Plugins ▶ Plug-in ▶ <name>** and can be bound to hotkeys [REG]. A UI layer can therefore trigger API scripts.

### 2.2 Pattern JSON [LOC, MATTY]

- **Top level:** `Unit:"mm"`, `PatternList`, `SeamLinePairGroupList`, `FabricList{FabricName, FabricUUID, strBaseColorHexCode}`, `SymmetricDataList`, `InstanceDataList`, `TopStitchStyleList`, `GradingRuleTableList`.
- **Pattern fields:**
  - `ID`, `Name`, `IsClosed`, `IsHalfSymmetric`, `CurrentFabricUUID`, `fGrainlineAngle`, `strGrainlineOrientation`, **`strSuperImposeSide`**, `ArrangementPointDataMap{PointName, fAngle, fOffSetX, fOffSetY}`
  - `ShapeInfo{IsSlashed, LineList[{ID, PointList[{ID, PointType "Straight"|"Polyline"|"Bezier Curve", Position, GradingRuleID}]}]}`
  - `InternalLineList[{ID, IsClosed, IsLinkable, ShapeType, LineList}]`
  - Present only when used: `NotchList`, `OuterSeamAllowanceList`, `ButtonHeadList`, `ButtonHoleList`.
- **Seam group fields:** `{Name, bIsTurned, FoldData{iAngle 180, iStrength 5}, PairList[{First|Second:{ShapeID, LineID, Direction, LengthParam{fStart,fEnd}}}]}`. `LengthParam` is a fraction of the outline perimeter.
- **Absent from the JSON:** pressure, layer, shrinkage, freeze/strengthen/solidify, elastic, tack, pin, steam, puckering, piping and bond/skive. Internal-line fold was not observed (UNVERIFIED).

### 2.3 Files [PAC, LOC, Z]

- **`.zprj`** (offsets as observed in the sample on this machine):
  - Header `" ZPRJ       CLO "` + u32 fields, including the ZIP offset (38489 in the sample) and the ZIP length (file size minus offset).
  - ZIP entries:
    - `<uuid>.zpac`, `<uuid>_0.avt`, `.anm`, `.smp`, `.osw` (binary), `.cpt`, `clofiles.json`
    - `.xml` Environment: Wind `WindStrength`, `WindTurbulence`, … and Light, in plain XML
    - `.cmt` camera 4x4 as text; `.cmp` (`Mode`, fov 40, near 10, far 100000)
    - `displaysettings.json` (includes `FITMAPS_3D.GARMENT_FITMAP_TYPE`), `fitmapsettings.json` (stress/strain ranges and colours), `snapshotoptionsettings.json`
- **`.zpac`:** header `" ZPAC       CLO "` + ZIP holding `<uuid>.pac` (binary key/value: key string then a little-endian float32, int32 or bool), `.pos`, textures and `displaysettings.json`.
  - `.fab` inside a `.zfab` uses the same codec (see `make_zfab.py` in `api-reference.md`).
  - Reading `.pac` keys for verification is safe. Writing them is EXPERIMENTAL.
- **`.jfab`** (JSON fabric): has a `mapPhysical` block that replaces all physics, and omitted keys reset to defaults (from the CLO MCP docs at glama.ai/mcp/servers/ttiimmaacc/mcp-for-clo3d). Learn the exact keys with `fabric_api.ExportFabric("x.jfab", idx)` [M].
- **Preset files the UI loads:**
  - `.smp` (also loadable via the API: `import_api.ImportSMP`), `.ssp` (Edit Sewing Open/Save), `.PTP` (`Preset/Sewing/Puckering`)
  - `.ZFRAY` (`C:\Users\Public\Documents\MarvelousDesigner\New Assets\Fabric\Fray`)
  - Avatar: `.avs`, `.mea`, `.arr`, `.pan`, `.iks`, `.zacs`
  - Trims and hardware: `.trm`, `.btn`/`.bth`, zipper `.zst/.zsl/.zpu/.zth`
  - Toolbar Tool Set JSON (Main Menu ▶ Save As/Open ▶ Tool Set) [Z59782795610393]

### 2.4 UI-automation layer (pywinauto, UIA backend) [UIC, REG, QM, Z]

- **Selector:** `automation_id` (the Qt objectName) plus `control_type`.
  - Toolbar tools are `CheckBox` controls. Toggling one arms the tool and does not run it.
  - Menus must be opened title by title before their `MenuItem` children appear, as MarvD `ui.py` does.
- **Labels are localised** (Korean here, e.g. Fold Arrangement = "접어 배치", Simulate = "시뮬레이션"). Use the automation_id; fall back to the QM table.
- **Hotkeys (§5)** are the cheapest trigger. Give focus to the right viewport first, because some keys are window-scoped.
- **2026.1 Global Search** (search icon in the top bar → type a feature name → click the result) activates any feature by label. Windows only, language dependent [Z59783042379673].
- **Modal dialogs** appear as `MVSingleApplication.<Dialog>.*`; dump each once.
- **Toolbar Customization** (2026.1) can regroup or hide tools. Rely on automation_id, or right-click the toolbar ▶ Reset to Default.

---

## 3. Feature-by-feature reference

Format per feature: What/UI · Params · (a) API · (b) JSON · (c) File · (d) UI recipe · confidence.

### 3.1 Fold Arrangement
- **What/UI:** folds internal lines or shapes in 3D before simulating (collars, cuffs, seam allowances). It is symmetric since v11 and also works after draping [Z47358260153881]. · Location: Main Menu ▶ 3D Garment ▶ Fold Arrangement, or the 3D toolbar. · `actionFold_Pattern` (CheckBox, verified [UIC]); KO label "접어 배치"; no default key [REG]. · Gesture: click an internal line, then rotate the red/green gizmo axis along the blue ring.
- **Params:** Fold Angle 0 to 360° (180 = flat; toward 0 folds to the front, toward 360 to the back). · Fold Strength 0 to 20. · Fold Rendering soft/sharp, which applies only to lines folded with this tool [Z47358354961049]. · For crisp folds: 0 or 360°, strength 15 to 20, and Strengthen (Ctrl+H) while settling [Z, PRIOR, M].
- **(a)** None; there is no fold-angle setter [H].
- **(b)** Seam `FoldData{iAngle, iStrength}` round-trips [LOC, H]. Internal-line fold is UNVERIFIED.
- **(c)** `.pac` `listFoldGuideLine`, `bFoldStrengthen`, `bRenderFolded`, `bFoldFlatStrengthen`, `uiFoldAngleMode` [PAC].
- **(d)** Arm the tool, click a projected line pixel, drag the gizmo ring. Fragile; prefer JSON fold + Strengthen + simulate.
- **Confidence:** H for UI and params; M for the workaround.

### 3.2 Pleats / Pleats Fold / Pleats Sewing
- **What/UI:** The Pleats tool (2025.2) splits a pattern along a reference line and inserts Knife, Box or Accordion pleats, with fold lines and automatic sewing when the segment is sewn [Z51752931944857]. · Pleats Fold assigns fold angles across internal lines. Pleats Sewing sews every 3 segments [Z47358364299033]. · Location: Main Menu ▶ 2D Pattern ▶ Pleats ▶ {Pleats | Pleats Fold | Pleats Sewing}, or the 2D toolbar. · Actions: `action_Pleats` (verified [UIC]), `action_Pleats_Fold`, `action_Pleats_Sewing`; no keys. · Gestures: Pleats tool: 2 clicks for the reference line, 1 click for the side, then a dialog. · Pleats Fold: click then double-click across the lines, then a dialog with Type and Reverse Direction.
- **Params:** Type; Number of Pleats; Depth; Interval; Reverse Direction; Outside/Inside fold angle (a larger difference gives sharper pleats). · Colours: yellow = outside 0°, light blue = inside 360°, none = 180°. · A pleat cannot pass the next segment point; this shows in red. · Practice: about 3x the finished width; Fold Strength 15 to 20; tack the top 5 to 10 cm [PRIOR, M].
- **(a)** No pleat operation. Draw the pleat geometry into the outline, add lines with `CreateInternalShapeWithPoints(idx, pts, False)` or `DistribueInternalLinesbetweenSegments(...)`, then sew with `AddSeamlinePairGroup` [API, H].
- **(b)** Seam `FoldData` for fold angles.
- **(d)** Arm the tool, make the 2 or 3 clicks in the 2D window, fill the dialog.
- **Confidence:** H.

### 3.3 Tack, Tack on Avatar, Line Tack, Edit Tack
- **What/UI:** a temporary thread between garment and garment, garment and avatar, or trim and garment (2025.0). The thread length is keyable from 2025.2 [Z47358185301017, Z47358249329305, Z47358294114969, Z47358252467993, Z47358157019161]. · Location: Main Menu ▶ Sewing ▶ Tack ▶ {Edit Tack `actionEdit_Basting` | Tack `actionTack` | Tack on Avatar `actionTack_on_Avatar`} [REG]. · Line tack: `actionLine_Tack` and `actionLine_TackonAvatar` [TIP]. No keys. · Gestures: Tack: click A, then B. Tack on Avatar: click the garment, then the avatar. · Line tack: double-click to start and end. Ctrl = curve, Shift = guides, Del = undo last point, Esc / Ctrl+Z = cancel.
- **Params:** Tack Options, Tack Strength, thread length [QM]. Copy/paste requires the tack to sit inside one pattern.
- **(a)** None [H].
- **(b)** None.
- **(c)** `.pac` `listTackLine` [PAC]. The best route is a template `.zpac` or `.zprj`.
- **(d)** Arm the tool, then click 2 projected points. Avatar points come from `ExportOBJ` with `bExportAvatar=True`.
- **Confidence:** H.

### 3.4 Pin (add, attach, delete)
- **What/UI:** fixes vertices in space, ignoring gravity; pins are draggable and can attach to the avatar. 2024.2 added symmetric duplication; 2025.2 added double-click to select all pins on a pattern [Z47358146159769, Z47358422800537]. · Tools: Main Menu ▶ 3D Garment ▶ Pin (Box) `actionBox_Pinning_Tool` / Pin (Lasso) `actionLasso_Pinning_Tool`. · Gestures: **Select/Move (Q) + hold W + click** creates a pin. This needs an English IME. W+click on an existing pin deletes it. · Double-click an outline to pin the segment; double-click a pattern to pin the whole pattern. · In 2D, Shift+Ctrl+drag adds pins and Ctrl+drag removes them. · Deleting: Edit ▶ Context Menu ▶ 3D Garment ▶ Delete All Pins: `actionRemove_All_Pins` **Ctrl+W**. · Delete All Pins on Selected Patterns: `actionRemove_All_Pins_on_Selected_Patterns`. · Right-click a pin for: Attach (All) to Avatar: `actionAttach_to_Avatar` / `actionAttach_All_Pins_to_Avatar`. · Detach. · Duplicate to Symmetric Pattern: `action_Duplicate_Symmetric_Pin`.
- **(a)** Only `RemovePin()`, `RemoveAllPins()` and `GetPinListSize()` exist. `AddPinsForFabricValidation(4 floats)` only serves the fabric-kit scene. `SetGarmentDisplayProperties(7, b)` toggles pin display. **There is no add-pin call** [H].
- **(c)** `.pac` `listPin` [PAC].
- **(d)** Double-click a pattern with Pin (Box) to pin all of it (a soft freeze), or W+click projected vertices. Then optionally run "Attach All Pins to Avatar" through the Edit ▶ Context Menu path.
- **Confidence:** H.

### 3.5 Pressure
- **What/UI:** per-pattern air pressure for puffers, pillows and balloons [Z47358312998809, CLO115012381348, DP]. · Positive pushes from the back face, negative from the front face. · Use it on a Layer Clone pair with equal and opposite values (outer +10, inner -10). Keyable since 2025.2. · Location: Property Editor ▶ Simulation Properties ▶ **Pressure** (KO "압력"); no hotkey.
- **Params:** No range is documented. · Practice: ±10 (CLO doc); ±1 to 5 for a light puff; ±30 for heavy inflation. · Sew the pieces first or they fly away [PRIOR, M].
- **(a)** None [H].
- **(b)** None.
- **(c)** `.pac` `fPressure` (float32, default 0). It sits beside `fLu`, `fLv`, `iLayer` and `bActive` in each pattern block [PAC, H]. Patching it is EXPERIMENTAL [L]; otherwise use a template.
- **(d)** Select by API, then set the Property Editor numeric field. Its UIA id is not yet dumped, so this is fragile.
- **Confidence:** H for UI and semantics.

### 3.6 Layer Clone (Over / Under)
- **What/UI:** clones a pattern in its 3D state and sews the outline and internal lines to it. Used for padding, collars and cuffs [Z47358338558745]. · Location: right-click (2D or 3D) ▶ Layer Clone (Over/Under), also under Edit ▶ Context Menu ▶ 2D Pattern. · `actionLayer_Pattern_Cloning` **Ctrl+Shift+V** (Over); `actionLayer_Clone_Under` **Ctrl+Shift+B** (Under) [REG, EXE, H]. KO "겹 패턴 복제 (바깥쪽/안쪽)".
- **(a)** `LayerClonePatternPiecePos(idx, x, y, bUnder)` and `LayerClonePatternPieceMove(idx, dx, dy, bUnder)` return None [API]. · The new index is probably `GetPatternCount()-1` [M]. · Whether these calls auto-sew is UNVERIFIED; check with `GetSeamlinePairGroupListInPattern`.
- **(d)** `SelectPatternViaIndex`, then Ctrl+Shift+V or Ctrl+Shift+B.
- **Confidence:** H.

### 3.7 Superimpose (Over / Under / Side)
- **What/UI:** lays a newly sewn pattern onto its partner (facings, linings, cuffs). Works only on sewn patterns [Z47358389619481]. · Location: Select/Move ▶ 3D right-click ▶ Superimpose, also under Edit ▶ Context Menu ▶ 3D Garment. · `actionSuperimpose_Over` **Ctrl+[**, `actionSuperimpose_Under` **Ctrl+]**, `actionSuperimpose_Side` (no key) [REG, EXE]. · `actionSuperimposeGlue_Over` / `_Under` also exist; they are undocumented, probably for trims [L].
- **(a)** None.
- **(b)** `strSuperImposeSide` ("None" observed); whether writing it works is UNVERIFIED.
- **(c)** `.pac` `bSuperimposed`.
- **(d)** Select by API, then Ctrl+[ or Ctrl+], then simulate.
- **Confidence:** H for UI; L for JSON.

### 3.8 Steam
- **What/UI:** a local shrink or stretch brush. 2026.0 added Add/Remove modes (eraser) [Z47358436596633]. · Location: Main Menu ▶ Materials ▶ Steam ▶ Steam, or the 2D toolbar: `actionSteam` (verified [UIC]). · Removal: `actionRemove_All_Steam`, and `actionRemove_Steam_On_Selected_Pattern` under Edit ▶ Context Menu ▶ Materials. · The brush panel is at the top left of the 2D window.
- **Params:** Mode Add/Remove; Shrinkage % (orange = stretch, blue = shrink); Size; Hardness. Then simulate.
- **(a)** None. For a whole pattern, use shrinkage instead (§3.9).
- **(c)** `.pac` `listSteamStroke`.
- **(d)** Arm the tool, then drag strokes in the 2D window. Calibrate the 2D mapping from `GetBoundingBoxOfPattern` and Zoom Extents, and verify with `GetPatternIndexFrom2DView`.
- **Confidence:** H.

### 3.9 Shrink (Shrinkage Weft / Warp)
- **What/UI:** scales one pattern's 3D rest shape without changing it in 2D. 100% is natural; below 100% gives negative ease or helps an inner layer settle. Keyable since 2025.2 [Z47358324821785]. · Location: Property Editor ▶ Simulation Properties ▶ Shrinkage Weft / Warp (KO "수축률 - 위사/경사").
- **(a)** `SetWidthShrinkagePercentage(idx, %)`, `SetHeightShrinkagePercentage(idx, %)` and `GetShrinkagePercentage(idx) -> dict` [API, H]. · Width probably maps to weft [M]. · Practice: 95 to 98 to tighten; 85 to 95 for knits [LOC/PRIOR, M].
- **(c)** `.pac` `fLu` / `fLv` = 1.0, next to `fPressure` [PAC, M].
- **Confidence:** H.

### 3.10 Strengthen / Unstrengthen (Partial Strengthen since 2024.0)
- **What/UI:** temporary stiffness so folds stay crisp; the pattern shows orange [Z47358253657497, CLO]. · Location: 2D or 3D right-click ▶ Strengthen / Unstrengthen. · `actionPattern_Strengthen` **Ctrl+H** toggles it (Mac: Ctrl+L) [REG]. · Partial: Select Mesh ▶ right-click ▶ Strengthen.
- **(a)** `SetPatternStrengthen(idx, bool)` [API, H]. No getter. Hide the colour with `SetShowHideColorOptions(2, False)`.
- **Practice:** turn it on while settling pleats or collars, and off for the final drape.
- **Confidence:** H.

### 3.11 Solidify (with Strength)
- **What/UI:** keeps the draped state of a pattern, or of a mesh region (Partial Solidify, v11+). The manual recommends it after pinching to hold the shape through animation recording. Keyable since 2025.2 [Z47358310357529, Z59782132043289]. · Location: 3D right-click ▶ Solidify; `actionSolidify` **Ctrl+E** (the effective registry value) [REG]. · Strength: Property Editor ▶ Bond/Skive ▶ Solidify ▶ Strength.
- **(a)** `SetPatternPieceSolidify(idx, bool)`, `IsPatternPieceSolidify(idx)`, `SetPatternPieceSolidifyStrengthen(idx, float)` and `GetPatternPieceSolidifyStrengthen(idx)` [API, H]. · The UI range is undocumented. An unset value reads 534070.75 [MATTY].
- **(c)** `.pac` `bSolidified`, `fSolidifyIntensity`.
- **Confidence:** H.

### 3.12 Freeze / Unfreeze (pattern, partial mesh, trims)
- **What/UI:** makes a pattern a solid that still collides. Workflow: drape the inner layer, freeze it, then drape the outer layer [Z47358315135897]. · Location: right-click ▶ Freeze / Unfreeze; `actionFreeze_Only_Pattern` **Ctrl+K**; `actionUnFreeze_Only_Pattern`. · Partial: Select Mesh (Box/Lasso/Brush) ▶ right-click ▶ Freeze. · Trims: right-click ▶ Simulation ▶ Freeze / Activate / Deactivate [Z48955485213209].
- **(a)** `SetPatternFreeze(idx, bool)` [API, H]. No getter; read it back from `.pac` `bFreeze`.
- **Confidence:** H.

### 3.13 Deactivate / Activate, and Archive
- **What/UI:** a deactivated pattern is invisible to the solver, which is faster and protects slits and pleats [Z47358262829849, Z47358273409945]. · Location: right-click ▶ Deactivate (Pattern Only) / (Pattern & Sewing) / Activate. · Keys: `actionActivate_Pattern` and `actionActivate_Pattern_with_Seam_Lines` both **Ctrl+J**; `actionDeactivate_Pattern_with_Sewings` has none. · 2026.0 Archive: right-click ▶ Archive / Unarchive (`actionArchive`) [Z55690089563417].
- **(a)** · [RT] `ActivateAllPatterns(bool, bool)` (argument meaning UNVERIFIED). · [RT] `SetPatternArchiveState(idx, bool)` / `GetPatternArchiveState`. · **No per-pattern deactivate.** `SetPatternHide3D` is display only.
- **(c)** `.pac` `bActive`, `bArchive`.
- **(d)** Select by API, then the Edit ▶ Context Menu ▶ 3D Garment item.
- **Confidence:** H.

### 3.14 Bond / Skive
- **What/UI:** **Bond** adds fused-interlining stiffness (shown semi-transparent orange). · **Skive** thins an area to 0 to 100% (shown grey) [Z47358358998809, Z47358373312921]. · Location: Property Editor (pattern or internal shape) ▶ Bond/Skive ▶ Bond (preset + Detail, with the same physics fields as a fabric) or Skive (slider). · Display toggle: `actionShow_Bond_Skive`. Presets: `Preset\Bond\Fusible (*).zfab`.
- **(a)** None [H].
- **Workaround:** an inner pattern with a stiff `.zfab` (via `AddFabric` + `AssignFabricToPattern`), or seam taping.
- **Confidence:** H.

### 3.15 Puckering (2024.0)
- **What/UI:** gathers built from texture (normal and colour maps), not geometry [Z47358162160409, Z47358111713817]. · Location: Main Menu ▶ Materials ▶ Puckering ▶ Edit `actionEdit_Puckering` (verified [UIC]) / Segment `actionSegment_Puckering` / Free `actionFree_Puckering` / Seamline `actionSeam_Line_Puckering`, or the 2D toolbar. · Styles: Object Browser ▶ Puckering tab (`.PTP`); `actionAssign_To_New_PuckeringStyle`. · Dragging a box in 2D applies it to several segments.
- **Params:** Object: Name, Style, Extend, Offset, Z Offset, Placement (Both Sides, Flip, Seam A/B/Both). · Style: Material (Cotton, Denim, Leather, Nylon, Polyester), Texture, Desaturation, Shadow, Normal intensity %, Color, Opacity, Density %, Width.
- **(a)** None.
- **(c)** `.pac` `listOuterPuckering`, `listSLPGroupPuckering`, `bUsePuckering`; textures are embedded.
- **(d)** Arm the tool, then click or box-drag segments in 2D.
- **Confidence:** H.

### 3.16 Elastic
- **What/UI:** an elastic band in an outline or internal line, for waistbands, cuffs and gathers [Z47358239485593]. · Location: select the line ▶ Property Editor ▶ Selected Line ▶ Elastic (checkbox, Strength, Ratio up to 200%, Length, Entire Length). KO "고무줄".
- **(a)** [API, H; effect unverified, no getters] · `SetPatternPieceElastic(idx, line, bool)` · `…ElasticStrength(idx, line, float)` · `…ElasticStrengthRatio(idx, line, int%)` · `…ElasticSegmentLength(idx, line, mm)` · `…ElasticTotalLength(idx, line, mm)` · `line = -1` means all lines.
- **Practice:** ratio 80 to 90%, strength about 10 [PRIOR, M].
- **(c)** `.pac` `fRubberBandRatio`, `fStrength`, `bUseRatio` [M].

### 3.17 Shirring
- **What:** refines the mesh along a line so gathers fold finely (Interval, Height). · The MD manual has no article. The CLO article (same engine) gives Property Editor ▶ Selected Line ▶ Shirring [CLO360025440553].
- **(a)** `SetPatternPieceShirring(idx, line, bool)`, `…ShirringInterval(idx, line, float)`, `…ShirringHeight(idx, line, float)`, `…ShirringExtend(idx, line, bool)` [API, H for existence; M for UI parity].
- **MD practice for gathers:** Elastic; sewing a long edge to a short one; or seam Tension (Edit Sewing ▶ Tension Ease/Stretch, Strength, Ratio) [Z47358171818521].

### 3.18 Seam Taping
- **What/UI:** reinforces an edge against drooping. Extend arrived in 2024.2, physical presets in 2025.0 [Z47358218656921]. · Location: 2D toolbar ▶ Seam Taping `action_Edit_Seam_Taping` (verified [UIC]), or Property Editor ▶ Selected Line ▶ Seam Taping. · Click or drag over segments; arrows show the direction.
- **Params:** Extend: None / To Outline / To Seam Taping. · Physical presets: Fusible (common, lapel, nonwoven, nonwoven small), Reinforcement (bone pocket, under collar), Custom.
- **(a)** `SetPatternPieceSeamtaping(idx, line, bool)` and `SetPatternPieceSametapingWidth(idx, line, float)` (sic) [API, H]. There is no setter for Extend or the preset.
- **(c)** `.pac` `bSeamTaping`, `fSeamTapingWidth`, `bSeamTapingExtend`, `enStart/EndSeamTapingExtendType`.
- **Confidence:** H.

### 3.19 Fur (Fur Strand, beta since 2025.0; respects seams since 2026.0)
- **What/UI:** fur strands in the viewport and in render. Windows only; not for avatars or stitches; USD export can include the strands [Z47358127687193]. · Location: Object Browser ▶ Fabric ▶ Property Editor ▶ Material ▶ Type ▶ **Fur_Strand**.
- **Params:** Presets: Default, Angora, Fox, Mink Skin, Mohair, Muskrat Belly, Plush, Rabbit, Raw Edge Denim, Terry Cloth, Custom. · Melanin, Pheomelanin, Glossiness, Softness, colour gradation. · Length mm, Thickness mm, Bend, Taper, Density /inch², Segments, maps (0 to 1 multipliers), Gravity, Curl radius and count, Variances, Seed.
- **(a)** `fabric_api.SetMaterialType(fab, face, int)` exists, but the Fur_Strand enum value is unknown [L]. · Best route: build a fur `.zfab` once, then `AddFabric` + `AssignFabricToPattern(fab, pat, 1)` [M].
- **(c)** Fur parameters live in the fabric data: `.pac` `bIsFur`, `iFurType`, `fFurLength`, `fFurDensity`, … [PAC, H].

### 3.20 Thickness (render, collision, geometry, export)
Sources: Z47358238232985, Z47358450148761, Z47358430412441, YT PKl4Wau9ZzY.
- **Fabric rendering thickness:** Object Browser ▶ Fabric ▶ Thickness (default 0.5 mm, visual only; needs Thick Textured display). (c) `.fab` key `fThickness` in `.zfab` [LOC, H].
- **Pattern Add'l Thickness - Rendering:** Property Editor ▶ Simulation Properties or ▶ Geometry. No API. (c) `.pac` `fAdditionalRenderingThickness`.
- **Pattern Add'l Thickness - Collision:** The default simulation thickness is 1.5 mm per side. Since 2026.1 the collision direction follows rendering. · (a) `SetAddlThicknessCollision(idx, mm)` / `GetAddlThicknessCollisionValue(idx)` [API, H]. Practice: 1 to 1.5 mm on outerwear [LOC].
- **Geometry (2024.2 / 2025.0):** Extrusion Direction Both/Forward/Backward (`.pac` `iThickExtrusionDirection`). · Front / Back / Seam face toggles; Side Geometry Curvature %, Resolution, Double Side. · UV Expansion Back/Side: `SetBackUVExpansion(idx, b)` / `SetSideUVExpansion(idx, b)` [API, H]. · Display: Garment Display ▶ Wireframe on Monochrome (Thick); `Set3DGarmentRenderingStyle(1)` for thick textured [LOC].
- **Export:** `ImportExportOption.bThin=False` exports thick geometry [API].

### 3.21 Retopology, Remesh, Quad mesh
- **What/UI:** [Z47358214227353, Z47358347315481, Z47358367597081] · Retopology menu: Create Topology `actionCreate_Topology` (**U**, the current registry value; the default table is blank), Patch Topology `actionPatch_Topology`, Edit Topology `actionEdit_Topology`. · 3D variants: `actionCreate_Topology3D`, `actionEdit_Topology3D` (verified [UIC]).
- **Gestures:** A closed triangle or quad becomes a face; double-click ends an open line. · Shift+Ctrl+click adds a loop; Shift+Ctrl+drag extrudes; double-click selects a loop. · Right-click: Merge, Merge All (distance), Add Division, Convert (Duplicate/Replace) and Convert All. · Patch: Subdivisions, Style Grid/Uniform.
- **Mesh Style:** Set it via right-click ▶ Mesh Style ▶ Triangle / Quad (Optimized) / Quad (Grid), or Property Editor ▶ Geometry ▶ Mesh Style. · Commands: `action_Quadrangulate_Selected` / `action_Triangulate_Selected`; `action_All_Remesh_PatternLock` locks remeshed patterns. · Practice: triangles while editing; quads only for collars and piping [Z].
- **(a)** `SetMeshType(idx, "Triangle"|"Quad")` and `GetMeshCountByType` [API]. Which quad variant "Quad" produces is UNVERIFIED. There is no API for topology.
- **(c)** `.pac` `bRetopology`, `bNeedToRemeshing`, `bRegularMesh`, `listTopologyInnerShape`, `uiQuadCountMVMeshData`.
- **(d)** Canvas clicks in 2D are hard to automate; prefer template injection.

### 3.22 UV editing
- **What/UI:** Window ▶ UV Editor, or the viewport title bar right-click ▶ UV Editor [Z47358198817689, Z47358235084313, Z47358222133657]. · Right-click: Align, Flip, Fit UV to 0-1, Fit All UV, Set UV from pattern alignment. · Toolbar: Move UV by value, UV Packing, Bake Textures. · 2026.0 UV Display (All/Selected, Garment/Avatar); 2025.2 Select All with Same Property.
- **Params:** Packing: Padding ‰ (0.001 to 0.999), Fidelity 1 to 5, Fix Scale Ratio, Rotation, Advanced Placement (recommended on), UV Area. · Bake: Size px, Fill Texture Seams 1 to 256 px, Infinite Seams, tile range, map types.
- **(a)** Good coverage [API, H unless marked]: `UVPacking(bAll, bFixScaleRatio, bAdvancedSearch, padding, fidelity=3, rotationAngleOptions=[0])` · `FitAllUV(int, int, bool, float)`, `ResetUVTo2DArrangement()` · `BakeUVTexture(path, ImportExportOption, bool)`, `SetBack/SideUVExpansion` · [RT] `MovePatternToUVSpace(idx, tileX, tileY, offX, offY, bAllowRotation, scale, padding)`, `MovePatternsToUVSpace`, `FitPatternUVToUDIM(idx, udim, fillRatio)`, `GetPatternUVSpace`

### 3.23 Auto Fitting, Fitting Suit, Re-drape 3D Arrangement
Sources: Z47358335130649, Z47358401201433, Z47358128221337.
- **Fitting Suit** is avatar data: Avatar ▶ Avatar Editor ▶ Fitting Suit tab. Draw the circumference lines (Create Symmetric Tape), run Drape Fitting Suit, then Save `.avt`; an Auto Create option also exists. · At import: File ▶ Import ▶ OBJ/FBX ▶ **Auto Create Fitting Suit**. The API equivalent is `ImportExportOption.bAutoCreateFittingSuit=True` with `ImportOBJ/ImportFBX(path, opt)` [API, H].
- **Auto Fitting** resizes the garment to the new avatar and drapes it. · Location: Main Menu ▶ 2D Pattern ▶ Fitting ▶ Auto Fitting, or the 2D toolbar (KO "자동 피팅"). · Its registry submenu `menu_2D\menuGrading` holds `actionAuto_Grading`, so that action is probably Auto Fitting [M].
- **Dialog params:** Maintain Pattern Curvature % (high = change size only), Maintain Graphic Size, Maintain Texture Size, **Maintain Topology** (2025.1; needs a synced mesh, so simulate first). Tip: raise PD and reset properties before running.
- **Re-drape 3D Arrangement** (2025.0) keeps size, UV and textures. · Location: 3D Garment menu or toolbar: `actionAuto_Draping` (verified [UIC], "Refit garment to avatar"). `action_DrapePattern` also exists.
- **(a)** [RT] `ReDrape3DArrangement(ImportExportOption)` (UNVERIFIED). `AutoHang(garment, hanger, 0 top|1 bottom, opt)` hangs a garment [API]. **No Auto Fitting call.**
- **(d)** Invoke the menu item and fill the dialog; dump its ids first.

### 3.24 Avatar Editor and measurements
- **What/UI:** Main Menu ▶ Avatar ▶ Avatar Editor (KO "아바타 편집창"); it needs an avatar in the scene [Z47358128221337, Z47358154578585]. Tabs: **Size:** presets or Custom; key Width/Height measures with Link/Unlink proportional; Set Details; Shape (hand, head, crotch, hip, breast); Save `.avs` (same avatar version only) or `.avt`. · **Measure:** 6 tape types, Fit to Avatar, `.mea`. · **Arrangement:** BVs (`.pan`) and points (`.arr`: BV, X, Y, Offset, Wrap Direction). · **Fitting Suit.** · **IK Joint:** Auto Mapping for Daz, Mixamo, CC and MetaHuman; Set T-Pose; `.iks`.
- **Avatar ▶ Measurements** [REG]: `actionEdit_Measure_Line`, `actionBasic_Tape_Measure`, `actionSurface_Tape_Measure`, `actionBasic_Linear_Measure`, `actionBasic_Height_Measure`, `actionBasic_Circumference_Measure`, `actionSurface_Circumference_Measure`. The Avatar Editor's own action id was not in the registry; capture it from UIA.
- **(a)** · `ImportAvatarMeasurement(csv, avt, opt)`, `ImportMeasurement(csv)` [API]. · [RT] `GetAvatarMeasurements(i) -> List[CloApiAvatarMeasurement]`, `AttachPatternToAvatarMeasure(int, int, str)`. · `SetAvatarProperties(i, {'SkinOffsetMM','StaticFriction','KineticFriction','DivideMesh','SoftBodySimulation'})` (defaults 3.0 / 0.8 / 0.05). · `SetAvatarSoftBodyStiffness(i, 5000..10000)`. · There is no size-editor call. Applying `.avs` via `ImportFile` is UNVERIFIED; in the UI you drag it from the Library.

### 3.25 3D Pen (Avatar / Garment), 3D Pencil, Flatten, Styleline
Sources: Z47358252183833, Z47358203039257, Z55654873005081, Z47358340247193, Z47358319689881, Z47358182919065.
- **UI (3D Garment menu or 3D toolbar)** [REG]: 3D Pen (Avatar) `actionDraw_Cut_Line_on_Avatar`; Edit `actionEdit_Cut_Line_on_Avatar` · 3D Pen (Garment) `actionDraw_Cut_Line_on_Pattern`; Edit `actionEdit_Cut_Line_on_Pattern` (verified [UIC]) · **3D Pencil** `action3D_Pencil_Avatar` (2026.0; long-press 3D Pen) · **Flatten** `actionFlattening` · Styleline tools: `action_Edit_Styleline` (verified [UIC]), `action_Scale_Styleline`, `action_Move_Styleline`, `action_Draw_Styleline`
- **Gestures:** Pen: click points, click the start point to close. Ctrl+click = curve point. Del = undo the last point; Esc / Ctrl+Z = cancel. **P** toggles points on the avatar vs. in 3D space (2025.1). · 3D Pencil: the view is fixed front or back. Options Symmetry, Eraser, Conversion Guide, then **Convert to 3D Pen**. A front+back sketch auto-sews when flattened. · Flatten: hover (light blue), Shift+click to add, **Enter** = Separate, **Shift+Enter** = Merge. · Edit 3D Pen right-click ▶ Flattening as Straight Line. · Lines are saved in `.zprj`, `.zpac` and `.avt`.
- **(a)** None [H]. Alternative: draft in 2D with `CreatePatternWithPoints` and arrange.
- **(d)** Dense click polylines on avatar points projected through the camera (§0.6).

### 3.26 Mesh to pattern ("OBJ to Garment"), and Pattern to Trim / Accessory
- **OBJ to Garment:** File ▶ Import (Add) ▶ **OBJ to Garment** (`actionOBJ_to_Garment`, KO "OBJ를 의상으로"). · Alternative: Import OBJ with Object Type = Load as Garment and **Trace 2D Patterns from UV Map**, which builds 2D patterns from UV islands [Z47358223288601]. 2026.1 keeps the OBJ UVs. · (a) `ImportOBJ(path, opt)` has an option field `bTrace2DPatternsUVMap` [API optiontype]. `ImportObjectType` 2 and 3 returned False in local probes [LOC], so this route is UNVERIFIED.
- **Pattern to Trim / Avatar Accessory (2025.2):** 3D right-click ▶ Convert ▶ to Trim `actionConvert_to_Trim` gives a rigid Trim Style (armor workflow). · ▶ to Avatar Accessory `actionConvert_to_Avatar_Accessory` opens Register Accessory and saves `.zacs` [Z51753492522265, CG]. · API none. Recipe: select by API, then Edit ▶ Context Menu ▶ 3D Garment ▶ Convert.

### 3.27 AI features (online, opt-in, beta)
- **Activation:** Personal licences use a toggle on the website; Enterprise admins enable it per License ID. · In the app: Plugins ▶ AI Studio Activation (`actionAI_Studio_Activation`) [Z49694260744089, REG].
- **AI Texture Generator (2024.1):** Fabric Property ▶ Material ▶ Basic Parameters ▶ button [Z47358351055897]. · Fabric Type; Content None / Art (Cartoon, Watercolor, Croquis, Oil, Vintage) / Print (Camouflage, Tartan, Paisley, Polka dot, Stripe); Pattern Size. · Prompt syntax: `(word)` = 1.1x weight, `((word))` = 1.21x. History; Apply.
- **AI Graphic Generator (2024.1):** Graphic Property ▶ AI button; Content None / Art (Embroidery, Patch, Pop Art); Transparent BG [Z47358161486361].
- **AI Pose Generator (2025.1):** Avatar ▶ AI Pose Generator (`actionAI_Pose_Generator`); prompt or image; saves `.pos` [Z48920289920537].
- **Pattern Drafter and AI Pattern Drafter (2025.1):** 2D ▶ Pattern Drafter (`actionParametric_Pattern_Editor`; Window ▶ "Parametric Pattern") [Z48920347302297]. · T-shirt first; pants and skirts in 2025.2. · General / Simple / Custom measures; Match to Avatar Size (2026.1, default avatars only); Edit mode (2026.0).
- **AI Image Generator:** prompt, try-on, flat lay [Z51581344460185].
- **PBR Map Generator is not AI, and it is scriptable:** [RT] `AutoGenerateFabric{Normal,Displacement,Opacity,Roughness}Map(fab, face)` and `AutoGenerateGraphic*Map`.
- **(a)** None for the AI tools [H].
- **(d)** Possible (button → prompt edit → Generate → Apply), but the result is non-deterministic and needs the network. MarvD rates it "external". **Keep these user-gated.**

### 3.28 Simulation by layer, partial simulation, "simulate selected"
- **MD has no "simulate selected" command** [Z, H].
- **Ways to restrict simulation:** Freeze or Deactivate the other patterns. · **Layer:** Property Editor ▶ Simulation Properties ▶ Layer. `SetPatternLayer(idx, n)` / `GetPatternLayer`. 0 = off; positive layers sit outside lower ones; reset to 0 after draping [Z47358288780441, API]. · **Layer Based Collision Detection:** `SetSimulationLayerBasedCollisionDetection(bool)`. · Sewing sublayers: `actionSetSewingLayers`. · Pinching "Limit to Selected Patterns". · Isolate Selection (Shift+I) affects display only [Z55689610452889].
- **Show Pattern Layer:** 2D Information ▶ `actionShow_Pattern_Layer_Name`.

### 3.29 GPU simulation settings
- **What/UI:** Long-press Simulate ▶ Normal / Animation (Stable) / Fitting (Accurate Fabric) × CPU / GPU (2024.2+). **Space** toggles simulation (`action_SimStop`) [Z47358232630937]. · Advanced: Object Browser ▶ Scene ▶ Environment ▶ Simulation Properties, or right-click the 3D background [Z47358125463321]: Time Step 0.0333, Number of Simulation, CG Finish Condition, Iteration Count / Residual, Self Collision Iteration Count, Air Damping, Gravity -9800, CPU cores ≤12, Nonlinear · Collision toggles, Intersection Resolution, Layer Based Collision, and 2026.1 **Pinching Simulation Override**
- **Hardware:** GPU means NVIDIA on Windows [YT]; macOS Metal from 2026.1 [CG]. Trims on GPU since 2026.0; soft body on GPU since 2025.2.
- **(a)** [API, H] · `SetSimulationQuality(quality 0 Normal | 1 Animation | 2 Fitting | 3 FAST-GPU, mode 0 CPU | 1 GPU)`, `GetSimulationQuality()` · `SetSimulationTimeStep`, `…NumberOfSimulation` (1 to 50), `…CGFinishCondition`, `…CGIterationCount` (1 to 1000), `…CGResidual` · `…SelfCollisionIterationCount`, `…SelfCollisionAvoidanceStiffness` (0.001), `…AirDamping`, `…Gravity` · `…NumberOfCPUInUse`, `…NonlinearSimulation`, `…GroundCollision`, `…GroundHeight`, `…LayerBasedCollisionDetection` · `ImportSMP(Preset/Simulation_Property/{Normal,Nonlinear,Complete}.smp)`, `Simulate(steps)` · The pinching override is UI only (`.smp` key `mapPinchingOverride`).

### 3.30 Animation recording, keyframes, video capture
- **Record:** Animation Editor ▶ Record (KO "녹화") [Z47358228358425].
- **Menus:** Main Menu ▶ Animation ▶ Animation Editor `action_ShowAnimationEditor` / Video Capture `actionVideo_Capture` (1920x1080 etc.; MP4/AVI) [Z47358345086233].
- **Keyframes (2025.0+):** Add Animation ▶ layer ▶ Insert Key; Auto Keying; Constant / Linear / Cubic [Z47358157019161]. Keyable properties: Fabric materials and physics · Pattern Fabric Index, plus Solidify, Shrinkage Weft/Warp and Pressure (2025.2) · Avatar joints; Pin Activate · Tack / Line Tack Activate and Thread Length (2025.2) · Wind (Active, Bound, Transform, Strength, Decay, Frequency, Turbulence) · Simulation Gravity and Air Damping · Markers since 2026.0; blend shapes since 2026.1
- **(a)** [API, H] · `SetAnimationRecording(bool)`, `RunAnimationRecording(start, end)` (2025.0.157+), `MoveAnimationFrame`, `SetCurrentAnimationFrame` · `Get/SetStart/EndAnimationFrame`, `GetTotalEndAnimationFrame`, `CopyFromFirstClothCache()`, [RT] `GetAnimationLayerFrameRange` · Output: `ExportAnimationVideo(path, VideoExportOption)`, `ExportTurntableVideo`, `ExportAlembic`, `ExportUSD`, `ExportFBX` · Wind: `SetWindActive`, `SetWindPosition`, `SetWindRotation`, `SetWindControllerSettings` · **Keyframes have no API.** A per-frame property script with chunked recording is UNVERIFIED.

### 3.31 Garment grading
- **MD has no grading UI.** Grading is a CLO feature, and the MD manual has no grading article [Z corpus, H].
- **MD equivalents:** Auto Fitting. · Match 2D Pattern Measurements (right-click segment ▶ Match Up ▶ Match Measurement, 2024.0) [Z47358409839001]. · Preserve 3D Shape on 2D Scaling (2026.0). · MetaHuman DNA follow-up (2025.2).
- **(a)** CLO-derived, undocumented [RT, L]: `AddGradingSize(int, str)`, `AddGradingSizeGroup(bool)`, `ImportGradeRuleToSizeGroup(int, str)`, `SetGradingPairedAvatar/FromFile/Sizing`, `Set/GetPatternPointGradingPositionOffsets`, `{Button, ButtonHole, Graphic}GradingPositionOffsets`, `GradingSizeQuantityMix`. Behaviour in MD is unknown.
- **(b)** Per-point `GradingRuleID` and `GradingRuleTableList`.

### 3.32 Hardware and trims (Glue, simulation state, collision)
Sources: Z47358146261913, Z47358187139609, Z47358285834137, Z48955485213209.
- **Import:** UI: File ▶ Import ▶ OBJ/FBX "Load as Trim", or Open ▶ Trim (`.trm`). · API: `ImportTrim(path, bTranslateToOrigin)`, `ImportFile(path, opt ImportObjectType=1)`, `ImportOBJ(path, opt)` [API, H].
- **Glue:** Select/Move ▶ click the trim ▶ **Glue** icon next to the gizmo ▶ click the garment (Esc cancels). · Unglue: `actionUnglue` (KO "의상에서 떼기"). Tack on Trim (2025.0) uses the Tack tool. · **No API.** The icon is not a toolbar action, so dump its id. Template injection is preferred.
- **Trim right-click:** Simulation ▶ Freeze / Activate / Deactivate (2024.2), Show All Trim Status Color (2025.1), Hide, Refresh Textures, Export to USD Layer.
- **Trim properties:** Skin Offset, Static/Kinetic Friction, Scale XYZ, Weight, Collision on/off, Collision Thickness, Stiffness (2024.2), Polygon Optimization. · Trim cache layer (2025.0); GPU trims (2026.0).
- **(a)** `SetTrimMaterialProperties(style, mesh, {MaterialType 0..14, …})`, `SetTrimStyleColor`, `GetTrimStyle*`, `SetTrimDisplaySettings`, [RT] `OpenTrimStyleFileByIndex` [API, H]. There are no state, glue or stiffness setters.
- Convert Pattern to Trim: §3.26.

### 3.33 Graphics
- **What/UI:** Main Menu ▶ Materials ▶ Graphics ▶ Graphic (2D Pattern) `action_InsertPrintTexture` / Graphic (3D Pattern) `actionCreate_Print_Overlay_3D` / Transform `action_Transform_Graphic` [REG, Z47358239678745]. · Dialog: Width/Height (linked), Position Outline/Center. · F1 (Mac: Ctrl) or right-click opens the move-distance input. · Version additions: Blend (2025.0), placement by measurement (2025.2), On/Off (2026.0), Lock (2026.1).
- **(a)** [API, H] · `ImportAsGraphic(path)`, `ImportGraphicStyleFromImage(path)` · `utility_api.AddGraphicStyleToPattern(pat, style, x, y, w, h, face 0/1/2, zOffset, angle)` (centre point, pattern-local coordinates, y downward [PRIOR]) · [RT] `AddGraphicStyleToPatternV2`, `PlaceGraphicOnInternalShape(colorway, style, shapeName, face, z)`, `RepositionGraphicByAnchor`, `DrawInternalLinesAroundGraphic` · `SetGraphicStyle{Dimensions, Width, Height, Color, Name, Locked}`, `ReplaceGraphicStyleFromImage(idx, img, anchor 0..8)` · The AI generator is UI only.

### 3.34 Zipper
- **What/UI:** Main Menu ▶ Materials ▶ Zipper ▶ Zipper `action_CreateZipper` / Edit Zipper `action_EditZipper` (2025.2, verified [UIC]) / Register Zipper Object `actionRegister_Zipper_Object` [Z47358168494745, Z51757259179545, Z48920706512665].
- **Gesture:** Click the start, move along the segment, double-click the end. Then click the other side and double-click the **blue point** (equal length). · Del/Backspace undoes the last step; Esc / Ctrl+Z cancels. Drag the slider with the gizmo off to unzip. · Version additions: two-way (2025.0), Zipper Style (2025.1), end extension (2026.1).
- **(a)** Styles only [API, H]: `SetZipperStyle{Name, Weight, TapeThickness, TeethWidth, TeethType, AssetType, FunctionType}` · `SetZipper{Slider, Puller, TopStopper, BottomStopper}Style(idx, file)` · [RT] `GenerateZippersFromObj(out, ObjRegisterOptions, idx=-1)` · **No call creates a zipper along a seam.**
- **(d)** 4 projected outline clicks.

### 3.35 Button / Buttonhole
- **What/UI:** Main Menu ▶ Materials ▶ Button ▶ Button `actionCreate_Button` / Buttonhole `actionCreate_ButtonHole` / Edit `actionEdit_Button_Button_Hole` (verified [UIC]) / Fasten `actionButton_Lock` / Register [REG, Z47358185011225]. · Click on the garment or 2D pattern. Right-click in 2D opens Moving Distance. · Also: along the outline; Duplicate to Symmetric; Fasten (button, then hole).
- **(a)** · [RT] `AddButtonToPattern(int, float, float, float) -> bool` and `AddButtonHoleToPattern`: undocumented; probably (pattern, x, y, angle/size) [L]. · `SetButtonHeadStyleColor`, `SetButtonHoleStyleColor` [API].
- **(b)** `ButtonHeadList` / `ButtonHoleList` [MATTY]. Fastening is UI only.

### 3.36 Topstitch
- **What/UI:** Main Menu ▶ Materials ▶ Topstitch ▶ Edit **J** `actionEdit_Stitch` (verified [UIC]) / Segment **K** / Free **L** / Seamline **;** [REG, EXE]. · Box or lasso multi-select; right-click sets the length. · Style: thread thickness (mm since 2025.2), length, offset, number of lines, normal map, corner type Curved / Right Angled / Smooth, OBJ topstitch, Polygon Optimization.
- **(a)** [API, H] · `AddSegmentTopstitch(pat, line, style)`, `AddSeamlineTopstitch(seamGroup, start%, end%, style)` · `SetPatternAssignedTopstitch{Style, ZOffset, Curved, CurvedLength, CurvedRightAngled, ExtendStart, ExtendEnd}` · `GetTopstitchStyleList`, `ImportTopStitchStyle`, `SetTopStitchColor/Opacity` · [RT] `SetTopStitchWidthValue/DistanceValue/NumberOfLines/OffsetIndex/Name`, `PlaceTopstitchOnInternalLine`, `SetTopstitchStyleModelType`, `ExportTopStitchStyle` · Free topstitch has no API.

### 3.37 Piping / Binding
- **Piping:** Main Menu ▶ Materials ▶ Piping ▶ Piping `actionCreate_Piping_3D` / Edit `action_EditPiping_3D` (verified [UIC]) [Z47358192016537, Z47358232127129]. · Gesture: click, drag, double-click. For a full loop click p1, p2, p1. · Params: Width 1 to 15 mm, PD 1 to 5 mm, closed Start/End (2024.2), Fabric, Hide.
- **Binding:** Main Menu ▶ Materials ▶ Binding ▶ Binding `actionCreate_Binding` / Select `actionEdit_Binding` (verified [UIC]) [Z47358290200217]. · Params: Type Under/Over/Both, Width 1 to 50 mm, Length 50 to 200%, PD 4 to 20 mm, Add'l collision thickness, Fabric, Grain Bias/Warp/angle, Topstitch, Line Type, Extend. · Right-click: Reset Arrangement, Deactivate, Freeze, Flip Normal.
- **(a)** None [H].
- **(c)** `.pac` `listPiping`.
- **Alternative:** model a binding strip as a real pattern and sew it.

### 3.38 Measure tools
- **3D garment:** Main Menu ▶ 3D Garment ▶ Measurement ▶ Linear `actionLinear_Distance_Measurement` (click, then **Shift+click** the end) / Circumference `actionRound_Garment_Measure` / Edit `actionEdit_Garment_Measurement` [Z47358215823257]. No API.
- **Avatar tapes:** §3.24.
- **2D:** Property Editor ▶ 2D Measurements ▶ To Outline / To Center [Z47358466150041]; Show Line Length **Shift+Z**. · (a) `GetLineLength(idx, line)` and `(idx, child, line)`, [RT] `GetPatternLineInfo(idx)` (JSON lengths), `GetBoundingBoxOfPattern`, `GetPatternPieceArea`, `SetGarmentDisplayProperties(8/9, b)` [API, H].

### 3.39 Check Sewing Length
- **What/UI:** Main Menu ▶ Sewing ▶ Check Sewing Length `actionCheck_Sewing_Length`, or the 2D toolbar. Pairs that differ by more than 5 mm turn bold red [Z47358338510873].
- **Thresholds:** registry `preference\CheckSewingLength` holds `LengthDifference=5`, `RatioDifference=0.1`, both enabled [REG].
- **(a)** Script your own check: `ExportPatternJSON` `LengthParam` × `GetLineLength`/perimeter, then compare [M].

### 3.40 Strain, Stress, Pressure and Fit maps
- **What/UI:** long-press the Fit Map icon at the top left of the 3D window [REG, Z47358286228505, Z56518392287513]: **Strain Map Alt+7** `actionStrain_Map` · **Pressure Map Alt+6** `action_ClothPressure` · Show Pressure Points `action_ShowContactPoint` · Legacy `actionFit_Map` Alt+8. Stress has been an option again since 2025.0.
- **Settings ▶ Garment Fit Properties:** Stress kPa / gf/cm² / mmHg; Strain %; Pressure; 8 or 4 colours; Gradation / Section; Mesh / Face / Point; Weft / Warp / Shear [Z47358145163033].
- **2026.0 additions:** maps on 2D patterns; fabric-aware Strain (Global vs Fabric mode, Stretch limit, click to read Dominant Direction, Actual Stretch and Force %).
- **Workflow:** use the Fitting or Animation preset and re-simulate after each change.
- **(a)** None to enable a map or read its values [H].
- **(c)** `.zprj` `displaysettings.json` `FITMAPS_3D.GARMENT_FITMAP_TYPE` (e.g. "FITMAP_OFF") and `fitmapsettings.json` [PAC, H].
- **(d)** Press Alt+7 or Alt+6, then call `ExportSnapshot3D`. For numeric strain, compare OBJ edge lengths with the 2D rest lengths (MarvD QA) [M].

### 3.41 Other 2025-2026 tools
- **Lacing (2026.0):** `actionWeave2D` (verified [UIC]). Click holes in order, then double-click or Enter. · Edit Lacing `actionEditLacing2D` (2026.1): Reverse per hole, Curvature. · The cord is an ordinary pattern [Z55655183639193]. No API.
- **Seamline Rip (2026.1 beta):** `actionCreate_SeamlineRip` / `actionEdit_Rip` (KO "재봉선 찢기") [Z59816167297433]. · Click start and end on a sewing line. Batch: Sewing tool ▶ select lines ▶ right-click ▶ **Add Seamline Rip**. · Params: Activate, Restore on Deactivation, Rip Resistance; `.ZFRAY` presets. · `.pac` `bSeamlineRipActivated`, `fSeamlineRipResistance`, `fProceduralFray*`. No API.
- **Brush Pinching (2026.1):** long-press Quick Pinching ▶ `actionSimulationBrushPinching`. Size, Focal Radius, Lazy Distance, Strength, Push Inward, Average Radius [Z59781111736345].
- **Pinching Simulation Override:** Update / Reset Rest Shape; Override Strength 0 to 1. **Solidify after it** before recording [Z59782132043289].
- **Advanced Pinching:** Falloff Bump/Linear, 1 to 500 mm, Power -2 to +2, Surface/Straight. It used Shift+E up to 2024.2 [Z47358163705369].
- **Variable Fold Angle (2026.1):** Edit Pattern ▶ internal line ▶ Fold Uniform / Variable; ⇄ reverses. Mirrors to the symmetric line unless Remove Linked Editing is applied [Z59783425428121]. `.pac` `uiFoldAngleMode`.
- **Press:** `actionPress` (verified [UIC]). Click layer A, then layer B; the seams become Turned [Z47358342363929]. JSON equivalent: `bIsTurned=true` [M].
- **Auto Sewing (2025.0):** Sewing ▶ Auto Sewing `actionAutoSewing`. Type Top / Pants / Skirt; Front Openable / Partially / Closed; Collar seam. Needs the default BVs and correct arrangement points [Z47358149073305]. No API.
- **Symmetric Arrangement** `actionSymmetric_Arrangement` [Z47358392697369].
- **Sculpt** `actionSculpt` (verified [UIC]): Shift = smooth, Alt = invert, Shift+Q = isolate pattern [Z47358157142297].

---

## 4. Recommended automation patterns

1. **API-only:** geometry, sewing, arrangement, fabrics (`.zfab`/`.jfab`), per-pattern flags (§0.1), simulation and GPU, recording, UV, topstitch, graphics, zipper styles, avatar properties and wind. Verify each step with `ExportPatternJSON`, `ExportOBJ(path, opt)`, and `.pac` readback from a saved `.zprj`.
2. **JSON round-trip:** seam fold angle/strength, Press (`bIsTurned`), partial sewing, notches, seam allowance, buttons. Export → edit → import into a clean scene, because import replaces the scene.
3. **Template injection:** pressure pairs, tacks, pins, glued trims, piping/binding, puckering, bond/skive, topology, fur. Load with `ImportZpac`, or `ImportZprj` with `bAppend=True`; then adjust with API point edits.
4. **Select + command:** `SelectPatternViaIndex(i, False)`, focus the 3D window with Select/Move (Q) active, then send a hotkey (Ctrl+Shift+V/B, Ctrl+[/], Ctrl+K, Ctrl+H, Ctrl+E, Ctrl+J, Ctrl+W, Shift+Q/C, Shift+H/V) or click Edit ▶ Context Menu ▶ 3D Garment ▶ <item>.
5. **Canvas tools:**
   1. `SetCamViewPoint(2)`, then `GenerateZcmrFrom3DWindow` + `GetCustomViewInformation`.
   2. Read the viewport rectangle from UIA, project vertices from `ExportOBJ`, and hit-test them.
   3. Toggle the tool's CheckBox by automation_id, then click or drag.
   4. Undo with Ctrl+Z on failure; verify via `.pac` or OBJ.
   - Prefer the 2D window (affine mapping) for Seam Taping, Puckering, Topstitch, Steam and Pleats.
6. **Dialogs:** dump the `MVSingleApplication.<Name>.*` ids once (Pleats, Auto Fitting, Advanced Pinch, Sketch, Register Accessory, Import OBJ/FBX, Video Capture). Set values through UIA Value patterns, then press OK.
7. **Gate as external or user-confirmed:** AI, CONNECT and GoZ.

---

## 5. Keyboard shortcuts (MD 2026.1.149 effective defaults, Windows)

Source: `REG default_ShortcutKey` + per-menu `shortcuts`, cross-checked with the `EXE` table and Z articles. Most tools have **no** default key; bind any action in Main Menu ▶ Settings ▶ Preferences ▶ Shortcuts (search by name/key, per-entry Reset/Delete, Restore defaults) [Z47358395237529, Z47358120094361]. The in-app Hotkey List / Active Tool Hotkey Viewer were removed in 2025.0 [Z47358126161177].

- **File/Edit:** Ctrl+N new project · Ctrl+O open · Ctrl+S save · Ctrl+Shift+S save as · Ctrl+Shift+O add project · Ctrl+Shift+A open avatar · Ctrl+Shift+P open pose · Ctrl+Shift+D import DXF · Ctrl+Shift+F add DXF · Ctrl+Z/Ctrl+Y undo/redo · Ctrl+C/Ctrl+V · Ctrl+R mirror paste (also trims) · Ctrl+D symmetric paste · Del · Ctrl+A select all · Ctrl+Alt+A select all sewn · Ctrl+Shift+I invert · Ctrl+G / Ctrl+Del group/ungroup internal lines · F5 refresh textures · F9 3D window size · F10 3D snapshot · F12 Property Editor (`actionPattern_Editor_Property`) · Y Library.
- **3D / simulation:** Space simulate toggle · Q Select/Move (Quick Pinching while simulating) · **hold W + click = add pin / delete pin** (hard-coded; English IME) · Ctrl+W delete all pins · Ctrl+K freeze · Ctrl+H strengthen (Mac Ctrl+L) · Ctrl+E solidify · Ctrl+J activate · Shift+Q hide pattern · Shift+C show all patterns · Shift+H / Shift+V reverse horizontally/vertically · Ctrl+F reset arrangement of selection (`actionInitialize_Selected_Pattern_Arrangement`; 2D vs 3D UNVERIFIED) · Ctrl+[ / Ctrl+] superimpose over/under · Ctrl+Shift+V / Ctrl+Shift+B layer clone over/under · Shift+I isolate selection · F zoom to selected (2D and 3D) · +/- (hold) zoom · [ / ] gizmo scale (brush size in brush tools) · arrows move the 3D selection (Ctrl+Up/Down = Z) · U Create Topology (current registry value) · Shift+E Advanced Pinch (≤2024.2).
- **Camera:** 2 front · 8 back · 6 left · 4 right · 1 3/4 right · 3 3/4 left · 5 top · 0 bottom.
- **2D tools:** A Transform Pattern · Z Edit Pattern · H Polygon · S Rectangle · E Ellipse · G Internal Polygon/Line · R Internal Circle · X Add Point/Split Line · C Edit Curvature · V Edit Curve Point · I Trace · T Edit Texture (2D) · Ctrl+Shift+C Clone as Pattern · Ctrl+Left/Right rotate 45° · Ctrl+Up/Down rotate 90° · Shift+Z show line length · `)` show all patterns in window · Shift+T 2D texture surface.
- **Sewing/topstitch:** B Edit Sewing · N Segment Sewing · M Free Sewing · Ctrl+B reverse sewing · `'` sewing line type · J Edit Topstitch · K Segment Topstitch · L Free Topstitch · `;` Seamline Topstitch.
- **Display:** Alt+1 thick textured · Alt+2 textured · Alt+3 thick monochrome (probable) · Alt+4 monochrome · Alt+5 opaque/translucent · Alt+9 random colour · Alt+W wireframe · Alt+0 feature lines (render) · Alt+6 pressure map · Alt+7 strain map · Alt+8 fit map (legacy) · Shift+W garment · Shift+S 3D seamlines · Shift+A avatar · Shift+F arrangement points · Shift+X X-ray joints · Shift+P scene & props.
- **Tool-local modifiers [Z]:** Shift = multi-select / 45° constraint · Select Mesh/Pin: Shift+Ctrl+drag adds, Ctrl+drag removes · 3D Pen: Ctrl = curve point, P = air/avatar · Flatten: Enter = separate, Shift+Enter = merge · linear garment measure: Shift+click = end point · Topology: Shift+Ctrl+click = loop, Shift+Ctrl+drag = extrude · Sculpt: Shift = smooth, Alt = invert · graphic/move: F1 or right-click = distance input · Divided Gizmo: Q/W/E = select/move/rotate (pin key moves to P) · while drawing: Del/Backspace = undo last point, Esc / Ctrl+Z = cancel.

---

## 6. Main menu structure (registry object name → items with action ids) [REG; labels from Z]

**Top menus:** File `menu_File`, Edit `menu_Edit`, 3D Garment `menu_3DCloth`, 2D Pattern `menu_2D`, Sewing `menu_Sewing`, Materials `menuMaterials`, Avatar `menu_3DAvatar`, Retopology `menuRetopology`, Animation `menuAnimation`, Render `menuRender`, Display `menuDisplay`, Settings `menuPreferences`, Window `menu_Display_Window`, CONNECT `menuConnect`, GoZ `menuGoZ`, **Plugins** `menuScript` (called "Script" before 2025.2), Help `menu_Help`.

**File and Edit**
- **File:** Open, Save As, Add, Import, Import (Add) (incl. `actionOBJ_to_Garment`), Export, Snapshot (2D `action2D_Patterns_Snapshot`, 3D F10), Share via CLO-SET, Information, Recent.
- **Edit:** Undo, Redo, Delete, Copy, Paste, Select All (Sewn), Invert, and **Context Menu** `menuPop_up_Menus` ▶ 2D Pattern / 3D Garment / Avatar / Display / Materials / Sewing.

**3D Garment**
- Simulate; Select/Move; Soft/Brush Selection; Select Mesh Box/Lasso; Pin Box/Lasso; Attach/Detach All Pins.
- Styleline Edit/Scale/Move/Draw; 3D Pen (Garment/Avatar) Draw/Edit; 3D Pencil; Flatten.
- Press; Fold Arrangement; Reset 2D Arrangement (All) `actionInitialize_to_Arrange`; Re-drape `actionAuto_Draping` / `action_DrapePattern`; Brush Pinching; `action_HR/LR/CR_Garment_Tool` (purpose unknown).
- Submenus: Measurement (Edit, Linear, Circumference); **Ripping** (Edit Rip, Seamline Rip); Pattern Arrangement.

**2D Pattern**
- Create: Polygon H, Rectangle S, Ellipse E, Spiral, Internal Polygon G, Internal Rectangle, Internal Circle R, Dart.
- Edit: A, Transform Point/Line, Z, C, V, X, Round Corner, Slash & Spread.
- Submenus: **Pleats** (Pleats, Fold, Sewing); **Fitting** `menuGrading` (Auto Fitting `actionAuto_Grading` [M]); Lock (patterns, internal shapes, guide lines, remesh).
- Also: Pattern Drafter; Trace I; Lacing `actionWeave2D`; Edit Lacing `actionEditLacing2D`.

**Sewing, Materials, Avatar**
- **Sewing:** B, N, M, 1:N Segment/Free, Auto Sewing, Check Sewing Length, Activate All Seam Lines; **Tack** ▶ Edit Tack `actionEdit_Basting`, Tack, Tack on Avatar.
- **Materials:**
  - Seam Taping
  - Texture (T, Edit Texture 3D `actionEdit_Grainline_3D`, F5); Graphics (2D, 3D, Transform)
  - Topstitch (J/K/L/;); Puckering (Edit/Segment/Free/Seamline)
  - Button (Edit, Button, Buttonhole, Fasten `actionButton_Lock`, Register ×2)
  - Zipper (Edit, Zipper, Register Object); Piping (Edit, Piping); Binding (Select, Binding); Steam (Steam, Remove All Steam)
- **Avatar:** Avatar Editor (id not captured); Delete Avatar / All; Delete Scene&Prop / All; Play Motion `action_MotionStart`; `action_AvatarStyle`; Auto Convert to Motion `action_MotionConvert`; Auto Convert to Avatar `action_AvatarAutoConverter`; Register Accessory `actionCreate_Hair_Shoes`; Register Pose/Motion; AI Pose Generator; **Measurements** ▶ (§3.24).

**Edit ▶ Context Menu submenus**
- **3D Garment** (`menu3D_Garment`):
  - Reverse H/V; Activate (Ctrl+J); Deactivate (Pattern & Sewing); Freeze (Ctrl+K); Strengthen (Ctrl+H); Solidify (Ctrl+E)
  - Quadrangulate/Triangulate; Flip Normal; Reset to 2D Arrangement; Ctrl+F reset; Symmetric Arrangement; Arrange to Plane; Flip Wrap Direction; Copy Joint Weight to Symmetric
  - Superimpose Over/Under/Side and SuperimposeGlue Over/Under
  - Duplicate Symmetric Pin; Remove Pin / All on Selected / All (Ctrl+W); Attach/Detach to Avatar
  - Roll Up H/V; **Archive** `actionArchive`; **Convert ▶ to Trim / to Avatar Accessory**
- **2D Pattern:**
  - Layer Clone Over/Under; Clone as Pattern (+ with Sewing) / Internal Shape; Trace as Pattern / Internal Shape
  - Cut, Cut & Sew; Mirror / Symmetric / Instance paste; Remove Linked Editing; Change Length; Symmetric Unfold; Offset as Internal Line
  - Submenus: Attach (Start/Center/End, Match Measurement), Align, Distribute, Rotate, Order, Group, Flip, Convert to Curve/Segment Point, Extend/Trim
- **Sewing:** Split M:N; Reverse (Ctrl+B); Activate/Deactivate Seam Line; Merge by seamline; Assign New Topstitch Style; Add Topstitch on Sewing; Change Line Type (').
- **Materials:** Reset Fabric; Assign to New Fabric; Delete Texture; Flip Texture; Align Grain X/Y/Parallel; Duplicate to Symmetric; Reset Button Position; Set Sewing Layers; Flip Button; Remove Steam on Selected.
- **Avatar:** Hide, Show All, Activate, Reset Joint, Delete Accessories, Set As Heel, Move to Ground.
- **Display:** Hide Pattern (Shift+Q), Show All (Shift+C), Wireframe (Alt+W).

**Display, Render, Plugins, Settings, Window, Help**
- **Display:**
  - Format Background; 2D Background; Isolate Selection; Environment (grid, shadow, light, wind, camera, statistics, F9, autosave time, ruler, guideline)
  - **Fit Map** (Alt+6, Alt+7, Pressure Points); Customize Tools (`action_GroupTools`, `action_RearrangeTools`, `action_ResetToolbarDefault`)
  - 2D Information, 2D Pattern, rendering styles, 3D Garment (Show Archived / Topology / Graphics), 3D Trims (Buttons, Pipings, Bond/Skive, All Trims, Puckering, Trim Status Colour), Avatar, Sewing, Viewpoint
- **Render:** Render quality, Feature lines (Alt+0). **Animation:** Animation Editor, Video Capture. **CONNECT:** EveryWear and store. **GoZ:** export and settings.
- **Plugins:** Plug-in Manager `actionPlug_in_Manager`, Python Editor `actionPythonForMD`, AI Studio Activation, Python Script `action_Python_Script_CLO`, API Reference `actionAPIReference`, **Plug-in ▶ <registered plugins>**.
- **Settings:** Property Editor (F12), Simulation Properties `actionSet_Simulation_Property`, Stretching Ratio Display, Preferences `actionPreference` (Shortcuts tab), Language, 2D Snap, Gizmo, Garment Fit Properties.
- **Window:** 3D Window, 2D Pattern Window, UV Editor, Parametric Pattern, Library (Y), Modular Library, Object Browser, Property Editor, Animation Editor, History, USD Layer, Omniverse Connector, Python Editor, Layout ▶ Default.
- **Help:** manuals, tutorials, FAQ, What's New, LiveSync download, GoZ install, About, Log out, AI chat bot.

---

## 7. Gaps and next probes (prioritised)

1. **Dump the live UIA tree** with each top menu expanded and with the Property Editor showing a selected pattern. Use it to:
   - Capture the missing ids: Avatar Editor, Auto Fitting, the Pressure / Layer / Shrinkage fields, the Glue icon.
   - Confirm `actionAuto_Grading` and what Ctrl+F does.
2. **Save the 2026.1 Tool Set JSON** (Main Menu ▶ Save As ▶ Tool Set) to enumerate every toolbar tool id and group.
3. **Probe these API behaviours:**
   - `SetMeshType("Quad")` (which variant), `AddButtonToPattern` arguments, `ReDrape3DArrangement`, `ActivateAllPatterns`
   - Coordinate space of `GetPatternIndexFrom3DView` / `GetPatternIndexFrom2DView`
   - `ImportOBJ` with `bTrace2DPatternsUVMap`, and whether `LayerClonePatternPiece*` auto-sews
4. **Pattern JSON:** check whether `strSuperImposeSide` writes take effect, and whether internal-line fold data appears after a UI fold (export and diff).
5. **`.jfab`:** run `ExportFabric("x.jfab", i)` on a preset to learn the `mapPhysical` keys, giving a text route for fabric physics.
6. **`.pac` patch test** (on a copy): set `fPressure` from 0 to 10, repack the inner ZIP and fix the ZPAC/ZPRJ header offset and length fields, then reload and inspect. If it works, Pressure, Layer, Freeze and Solidify become file-scriptable.
7. **Sourcing caveat:** CGChannel, 80.lv and digitalproduction were read through a summariser and used only for dates and feature lists. Every UI path and parameter here comes from the Zendesk manual or this machine.
