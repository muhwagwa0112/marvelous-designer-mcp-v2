# Marvelous Designer Python API: practical reference for garment-building agents

Compiled 2026-10-06. Target build on this machine: **MD 2026.1.149 Personal** (CPython 3.11, pybind11 modules).

## Legend and sources

Tags used below:
- **[DOC]**: quoted or paraphrased from the official docs (developer.marvelousdesigner.com, "Marvelous Designer API 0.1", which covers 2024.2.189 to 2025.1.201).
- **[RT]**: present in the live runtime signature dump of MD 2026.1.149 on this machine but **absent from the official docs**. Signatures are exact, and args are named `arg0..`.
- **[M-matty]**: measured by the matty/marvelous-designer-plugins project on MD 2026.0.315.
- **[M-local]**: measured by the local D:\MarvD-mcp project on MD 2026.1.149.
- **[UNVERIFIED]**: inferred, or documented without a confirming measurement.

Primary sources:
- Official API list (all signatures and docstrings): https://developer.marvelousdesigner.com/list.html
- Official option types: https://developer.marvelousdesigner.com/optiontype.html
- Official scenarios: https://developer.marvelousdesigner.com/scenario.html
- Official changelog: https://developer.marvelousdesigner.com/changelog.html
- Plug-in registration: https://developer.marvelousdesigner.com/register.html
- Community measurements: https://github.com/matty/marvelous-designer-plugins/blob/main/docs/md-conventions.md
- Other community repos: https://github.com/Laboon2501/MarvelousDesigner-MCP , https://github.com/KAFKA2306/image2outfit/pull/519 , https://github.com/FittingHome/APIthon
- Local catalogs:
  - `D:\MarvD-mcp\src\marvd_mcp\data\official_api_manifest.json`: 509 unique documented functions and 587 overloads, scraped from list.html on 2026-08-21.
  - `D:\MarvD-mcp\tests\fixtures\host-evidence\policy-preparation-probe-runtime.json`: the live runtime dump for build 2026.1.149, with 653 functions and option-struct defaults.
  - `D:\MarvD-mcp\skills\md-garment-authoring\references\marvd-measured.md`, `D:\MarvD-mcp\docs\ARRANGEMENT_PLATES_MD2026.md`, `D:\MarvD-mcp\execution-notes.md`, `D:\MarvD-mcp\docs\WORK_ORDER_GAPS_20260922.md`
- MD install: `C:\Program Files\Marvelous Designer Personal` contains **no** .pyi stubs, HTML API docs or CHM. It only has presets (see section 12).

---

## 0. Environment and general rules

- **Modules:** `pattern_api`, `fabric_api`, `utility_api`, `import_api`, `export_api` and `ApiTypes` (option structs). `rest_api` is documented, but matty reports `ModuleNotFoundError` on 2026.0.315 [M-matty]. The local runtime dump lists `rest_api` with 3 functions on 2026.1.149 [RT]. "mdsa" is not a module in any source found.
- **How scripts run:** Main Menu > Plugins > Python Editor in 2026; the docs still say "Script > Python" [M-matty]. Plugins are registered as single `.py` files through Plugin tab > Plug-in Manager > +ADD [DOC register.html]. `utility_api.RegisterPythonScript(name, path)` also works, but only from a top-level run; it returns False when nested [M-matty].
- **Units:**
  - All lengths are **millimetres**. The UI unit preference is ignored, and `ExportPatternJSON` states `"Unit":"mm"` [M-matty][M-local, calibrated UI vs API].
  - 2D pattern space has x to the right and y **up**. Point coordinates are absolute in the 2D window.
  - Gravity is in mm/s² [DOC].
- **`...W` twins:** wide-string variants such as `ExportZPrjW` and `ImportZprjW` exist. Use them for paths, because they handle non-ASCII characters [DOC/M-matty]. Use forward slashes and absolute paths.
- **Overloads dispatch on arity and type.** Always pass positional args and never pass `None` as a placeholder [M-matty].
- **Silent failure is the norm.** Many setters return `None` and have no getter. Read state back with `GetPatternInputInformation`, `ExportPatternJSON` or an OBJ export rather than trusting returns [M-matty].
- **Modal dialogs block MD's main thread.** Examples: a degenerate seam, and `ExportOBJ(path)` without options. Nothing times out. A timed-out caller does *not* cancel the work, so retrying applies the work twice [M-matty].
- **No undo exists in the API.** Checkpoint with `ExportZPrj` and `ImportZprj`. The round trip is lossless for pieces, fabrics, layers and seams [M-matty].
- **Typos are real names.** Use them verbatim: `SetPatternPieceSametapingWidth`, `DistribueInternalLinesbetweenSegments`, `DeletePoint(_poinIndex)`, and `SetAvatarTexureMap`/`GetAvatarTexureMap`.

---

## 1. Pattern creation (pattern_api)

### CreatePatternWithPoints(_points: list[tuple[float,float,int]]) -> int [DOC]
- Each tuple is (x, y, VertexType). **VertexType: 0 = Straight point, 2 = Spline curve point, 3 = Bezier curve point.** Type 1 is undocumented, so do not send it [DOC][M-matty].
- Returns the new pattern index. Indices are scene-global, 0-based and in creation order.
- The contour is **implicitly closed**. Do not repeat the first point, or the lines become unaddressable [M-matty].
- Winding is not enforced. Use CCW consistently, because sewing direction depends on it [M-matty][M-local].
- Curve semantics are measured, and the sources disagree on naming:
  - **[M-local, WORK_ORDER_GAPS_20260922]:**
    - A type-2 point between straight points is stored as a single "Polyline" through-point, smoothed by MD's internal sampling.
    - A type-3 point is stored as a *pair* of "Bezier Curve" points. The first repeats the previous vertex, so the edge becomes the cubic (prev, prev, authored, next).
    - Example: 4 tuples sent with 1 curve point produce 3 stored points and one curved line.
  - **[M-matty]:**
    - Treat type 2 as a smooth spline through the points, and use type 2 runs for curves.
    - "Type 3 is unusable in practice": MD exposes no tangent handles.
    - Use ≥4 interior spline points for curves that must match a seam length.
    - MD measures the true arc length. A spline is +1.23% over the chords with 1 interior point and +0.34% with 4.
  - **[M-local skill]:** says "type 2 = Bezier control point". That is functionally the same practice: a corner (0) followed by its curve points (2) makes one line per logical edge.
- **Line index rule (critical):**
  - A line runs from one straight (type-0) point to the next and absorbs all curve points in between.
  - The number of addressable lines equals the number of type-0 points. Line i starts at the i-th type-0 vertex.
  - Any point that must be sewn to two different counterparts has to be a type-0 point. Example: a sleeve-cap apex [M-matty][M-local].
- The docs' scenario example is a square, a triangle and a 16-segment circle, all type 0 [DOC scenario].

### CreateInternalShapeWithPoints(_patternIndex, _points, _isClosed: bool) -> int [DOC]
- Returns the **child (inner-shape) index, scoped to the parent pattern**. The docstring says "@return PatternIndex", which is a copy-paste error [M-matty].
- `_isClosed=False` gives an open internal line, such as a fold line or dart leg.
- Internal lines that touch the outline split it and **shift line indices**. Keep them ≥1 mm inside [M-local].

### CreateBaseShapeWithPoints(_patternIndex, _points, _isClosed) -> int [DOC]
- Creates a base line (baseline) shape and returns the internal shape index.

### Other drafting and editing calls (all [DOC])
- `MovePatternPoint(_patternIndex, _pointIndex, _x, _y) -> None`: new 2D coordinates in pattern space. Fixed in 2025.1.157 (it used to also move other selected points). Point index semantics with curve points are [UNVERIFIED]. The local MarvD "morph" workflow uses it for in-place edits and verifies by readback.
- `DeletePoint(_patternIndex, _poinIndex)` and `DeleteLine(_patternIndex, _lineIndex)`: both return None.
- `DeletePatternPiece(_patternIndex)`: **renumbers the survivors**. Re-read all indices after a delete [M-matty].
- `ConvertToInternalLine(_patternIndex, _childrenIndex)` and `ConvertToBaseLine(_patternIndex, _childrenIndex)`.
- `OffsetAsInternalLine(_patternIndex, _lineIndex, _number, _distance, _bReverseDirection, _bExtend)`: the distance is in mm. Useful for hem and facing guide lines.
- `DistribueInternalLinesbetweenSegments(_patternIndex, _lineIndexs: list[int], _number, _bStraightLine, _bPerpendicularDirection, _bGraduateSegmentLengths)`.
- `CopyPatternPieceMove(_idx, _offsetX, _offsetY) -> int` and `CopyPatternPiecePos(_idx, _x, _y) -> int`: both **return the new index**.
- `FlipPatternPiece(_idx, _bHorizontally, _bEach) -> None`.
- `SymmetryPatternPiece(_idx, _bWithSewing)` and `SymmetryPatternPieceWithPatternName(name, _bWithSewing)`: return None, so **there is no way to learn the created index**. For pieces that must be sewn later, use `CopyPatternPieceMove` + `FlipPatternPiece` instead [M-matty].
- `UnfoldPatternPiece(_idx, _lineIndex, _bHalfSymmetry) -> bool` and `UnfoldPatternPieceWithPatternName(...)`: unfold around a fold edge, optionally as a half-symmetric pattern.
- `InstancePatternPiece(_idx)` and `LayerClonePatternPieceMove/Pos(_idx, x, y, _bUnder)`: return None, so the new index is unknown.
- `SetPatternPiecePos(_idx, _x, _y)` sets an absolute 2D position. `SetPatternPieceMove(_idx, dx, dy)` moves relatively. `GetPatternPiecePos(_idx) -> [x, y]`.
- `SetPatternPieceName(_idx, name)` and `GetPatternPieceName(_idx)`. `GetPatternIndex(name)` returns the index.
- `SetPatternPieceGrainDirection(_idx, _degree)` and its getter: degrees, round-trips [M-matty].
- `SetPatternPieceCategory(_idx, int)` and `SetPatternPieceClassification(_idx, str)`: metadata only.
- Counts:
  - `GetPatternCount()` is reliable.
  - **`GetPatternSize()` returned 0 for a 3-piece scene**, so do not use it [M-matty].
- [RT] Runtime-only extras in 2026.1:
  - `CutPatternAlongInternalShapes(arg0:int, arg1:int, arg2:bool) -> bool`: cut a pattern along an internal shape.
  - `MergeSewnPatterns(int,int) -> bool`
  - `TraceBaselineAsInternalShape(int,int) -> bool`
  - `ActivateAllPatterns(bool,bool) -> bool`
  - `SetPatternArchiveState(int,bool)` and `GetPatternArchiveState(int)`
  - `ImportPatternCPX(str)`, `ExportPatternCPX(str)` and `ConvertPatternJSONToCPX(str,str)`
  - `FitPatternUVToUDIM(...)` and `MovePatternToUVSpace(...)`
  - All are [UNVERIFIED] behaviourally.

### Reading pattern geometry
- `GetPatternInputInformation(_idx) -> str` returns a **JSON string**.
  - Shape: `{"Pattern InputInformation":[{"Pattern index","Pattern name","PointList","LineList",...}]}`. The key contains a space.
  - `PointList[0]` and `LineList[0]` are **count headers** such as `{"Point count":"8"}`, not data [M-matty].
  - `PointList` holds **only straight points**. A line's `"Line type"` is `"Straight type"`, or `""` for a curve.
  - The children count is reported as one higher than the child entries returned, and the order is not stable [M-local].
- `GetPatternInformation(_idx) -> str` returns JSON with id, name, uuid, thumbnail, isTrimItem and isSeamlessBlock. It has **no geometry** [M-matty].
- `GetLineLength(_idx, _lineIndex)` and `GetLineLength(_idx, _childIndex, _lineIndex) -> float`: the true arc length in mm.
- `GetBoundingBoxOfPattern(...) -> map` (width and height) and `GetPatternPieceArea(_idx)`.
- [RT] `GetPatternLineInfo(int) -> str` is very useful. It returns JSON with `boundingBox` and `lines[]{lineIndex, start, end, mid, midNorm, length, location: "bottom"/..., orientation}` [M-local].
- [RT] `GetPatternOutlinePoints(int) -> List[List[float]]`: it returned `[]` once in a local probe, so it is unreliable [M-local].
- [RT] `GetPatternInternalShapePoints(int,int)`, `GetPatternBaselinePoints(int,int)` and `utility_api.GetInternalShapeInformation(int) -> List[CloApiInternalShape]`.
- **Pattern JSON route:** `ExportPatternJSON(path) -> bool` and `ImportPatternJSON(path) -> bool`.
  - **Import replaces the scene.**
  - The JSON is richer than the call API. It contains:
    - `PatternList[]`: ShapeInfo.LineList[].PointList[]{ID, PointType "Straight"/..., Position{x,y}}, InternalLineList, **NotchList**, **OuterSeamAllowanceList**, **ButtonHeadList/ButtonHoleList**, ArrangementPointDataMap, fGrainlineAngle and IsHalfSymmetric
    - `SeamLinePairGroupList[]`: {Name, bIsTurned, **FoldData{iAngle,iStrength}**, PairList[{First,Second}:{ShapeID, LineID, LengthParam{fStart,fEnd}, Direction}]}
    - FabricList, SymmetricDataList, TopStitchStyleList and GradingRuleTableList
  - `LengthParam` values are **fractions of the whole outline perimeter**. On a 100x150 rectangle, line 1 is 0.2 to 0.5; a reversed pair shows fStart 1.0 and fEnd 0.7 [M-local evidence].
  - MD validates **nothing** on import, and missing fields read uninitialised memory. Export a document from an MD-built scene and edit it rather than authoring one from scratch [M-matty].

### Symmetric and half patterns
- `SymmetryPatternPiece(idx, bWithSewing)` creates a linked mirror. Its index is unknown, so find it with `GetPatternCount()-1` [UNVERIFIED].
- `UnfoldPatternPiece(idx, line, bHalfSymmetry=True)` makes an unfolded half-symmetric piece.

---

## 2. Per-pattern simulation and quality properties (pattern_api)

All of these return None unless noted.

| Function | Args / units | Notes |
|---|---|---|
| `SetParticleDistanceOfPattern(_idx, _length)` | mm | Round-trips with `GetParticleDistanceOfPattern(idx or name)` [M-matty]. Default is about 20 mm. Use 5 to 10 for final quality and smaller for detail [UNVERIFIED typical values]. |
| `SetParticleDistanceOfPatterns(_length)` | mm | Applies to all pieces. |
| `SetPatternLayer(_idx, _layer:int)` | 0..n | `GetPatternLayer`. Layer >0 simulates *outside* lower layers, which suits pockets and straps. **Reset to 0 when finished**, otherwise trims float proud [M-matty]. Layering many jacket pieces made the jacket collapse; use it for single overlays only [M-local]. The 3D view colour-codes by layer (lime and tan), which is not a fabric bug [M-matty]. |
| `SetAddlThicknessCollision(_idx, _value)` | mm | The reader is named **`GetAddlThicknessCollisionValue`**. Per piece. 1 to 1.5 mm on outer garments prevents interpenetration [M-local]. |
| `SetPatternFreeze(_idx, bool)` | | **No getter anywhere** [M-matty]. Freeze finished inner garments before draping the next one [M-local]. |
| `SetPatternHide3D(_idx, bool)` and `SetPatternLock(_idx, bool)` | | |
| `SetPatternStrengthen(_idx, bool)` | | Stiffens the piece. |
| `SetPatternPieceSolidify(_idx, bool)`, `IsPatternPieceSolidify` | | Holds the draped shape (rigid-ish) [M-local]. |
| `SetPatternPieceSolidifyStrengthen(_idx, float)` and its getter | | The unset default reads `534070.75` [M-matty]. |
| `SetWidthShrinkagePercentage(_idx, %)` and `SetHeightShrinkagePercentage(_idx, %)` | % | 100 = none and 95 = 5% smaller. This is the API way to get negative ease for knits [M-local]. `GetShrinkagePercentage(idx)` returns a map. |
| `SetMeshType(_idx, "Triangle" or "Quad")` | | Only these two strings [DOC]. `GetMeshCountByType`. |
| `SetPatternPieceFabricIndex(_idx, fab)` | | See the fabric caveats in section 5. |
| `SetBackUVExpansion` and `SetSideUVExpansion(_idx, bool)` | | |
| Elastic: `SetPatternPieceElastic(_idx, _lineIndex, bool)`, `...ElasticStrength(_idx,_line,float)`, `...ElasticStrengthRatio(_idx,_line,int)`, `...ElasticSegmentLength(_idx,_line,float)`, `...ElasticTotalLength(_idx,_line,float)` | `_lineIndex=-1` means **all lines** | Accepted. **No getter exists**, so the effect is unverified [M-matty]. |
| Shirring: `SetPatternPieceShirring(_idx,_line,bool)`, `...ShirringInterval`, `...ShirringHeight`, `...ShirringExtend` | -1 = all | Same caveat. |
| Seam taping: `SetPatternPieceSeamtaping(_idx,_line,bool)`, `SetPatternPieceSametapingWidth(_idx,_line,float)` | -1 = all | Same caveat. Note the typo in the name. |

**Fold angle on internal lines and seams has no setter call.**
- It is reachable only through pattern JSON (`SeamLinePairGroupList[].FoldData{iAngle,iStrength}`; the default observed is iAngle 180, iStrength 5) [M-local evidence]. Internal-line fold data may live in `InternalLineList`, but that is [UNVERIFIED].
- MD semantics: 180° is flat. Values toward 0° fold to the front, and toward 360° fold to the back (support article "Fold Seam Line": https://support.marvelousdesigner.com/hc/en-us/articles/47358411649305-Fold-Seam-Line).

**Seam allowance and notches have no setter.** They are reachable only through `OuterSeamAllowanceList` and `NotchList` in pattern JSON [M-matty]. Seam allowance does not affect simulation in MD.

**Pins:**
- Only `RemovePin()`, `RemoveAllPins()`, `GetPinListSize()` and `utility_api.AddPinsForFabricValidation(size1..4)` exist. The last one is for the fabric-kit validation scene, not for general pinning.
- **No general "add pin" API exists.**

**Tack, pressure and Fold Arrangement:** not exposed at all. Fold Arrangement is UI-only (`ui.toolbar.fold_pattern` in the local UI catalog).

---

## 3. Sewing (pattern_api)

### AddSeamlinePairGroup: 3 overloads [DOC], -> bool
1. Outline to outline (6 args): `(_patternAIndex, _lineAIndex, _patternBIndex, _lineBIndex, _directionA, _directionB)`
2. Outline to inner shape (7 args): `(_patternAIndex, _lineAIndex, _patternBIndex, _childIndex, _lineBIndex, _directionA, _directionB)`
3. Inner shape to inner shape (8 args): `(_patternAIndex, _childAIndex, _lineAIndex, _patternBIndex, _childBIndex, _lineBIndex, _directionA, _directionB)`

- Direction: `true` = forward, `false` = backward, meaning along increasing point index of that line's contour.
- **Two CCW pieces sewn face to face need `(True, False)`.** Same flags give a twisted seam. When joining a mirrored piece to an unmirrored one, flip the pair [M-matty][M-local].
- Measured effect on an avatar limb: `(True,False)` gave a proper 600 mm tube, while `(True,True)` collapsed to a 238 mm bunched mass [M-matty].
- Return value:
  - The docstring says it returns the group name, but it actually returns **bool True** [M-local][M-matty].
  - It returns False for nonexistent pattern or line indices, negative indices, or a line index that points into absorbed curve points [M-matty].
  - Repeating an identical pair returns True and is a no-op, so the count is unchanged [M-local].
  - **It validates indices, not meaning.** A hem sewn to a neckline is accepted.
- **Whole lines only.** There is no partial-segment or free-sewing variant in the call API. Partial sewing is possible through pattern JSON `LengthParam{fStart,fEnd}` [M-matty].
- **M:N sewing:** call it repeatedly with the same line on one side. For example, a front armhole plus a back armhole against one sleeve cap needs a straight point at the cap apex [M-local]. Lengths should match within a few %. A long side sewn to a short side gathers; the reverse puckers or opens holes [M-local].
- Sewing an edge to itself raises a **modal "abnormal seamlines" dialog** that freezes MD [M-matty].

### Seam readback
- `GetSeamlinePairGroupCount()`
- `GetSeamlinePairGroupListInPattern(_idx) -> list[int]`. An empty list means the piece is unsewn, and mirrored _L/_R pieces should have equal counts [M-matty].
- `GetSeamlinePairGroupName(idx)` and `GetSeamlinePairGroupIndexFromName(name)`
- `GetAllStitchProperty() -> JSON {"SeamlineStitchList","SegmentStichList"}`
- `GetLinkedPatternIndex(idx)`
- The endpoints and directions of seams are only observable through `ExportPatternJSON` → `SeamLinePairGroupList` [M-local].

### Other sewing operations
- **Deleting seams:** there is no delete-seam call. Workarounds are `ImportPatternJSON` with an edited `SeamLinePairGroupList`, or reloading a checkpoint [UNVERIFIED that JSON import removes seams cleanly; it replaces the whole scene].
- **Seam fold angle and turned seams:** JSON only (`FoldData`, `bIsTurned`).

---

## 4. Arrangement (pattern_api)

- `GetArrangementList() -> list[map]` returns the arrangement points of the loaded avatar (Name, Type, Offset x/y/z, Orientation).
  - It can be **empty**. Genesis8_Female.avt has none, and `bAddArrangementPoints=True` does not add them [M-matty].
  - FV2.1 Mia (Library) provides about 110 points, such as `Body_Front_Center_1` and `Arm_Back_1_L` [M-local].
  - The list belongs to the **last loaded avatar** [M-local].
- `SetArrangement(_idx, _arrangementIndex)`: the second argument is the index into GetArrangementList [DOC][M-local].
- `GetArrangementOfPattern(idx or name or none)` echoes the stored values, even when nothing happened [M-matty].
- `SetArrangementShapeStyle(_idx, "Flat" | "Curved")`: only these two strings are valid [DOC].
- `SetArrangementOrientation(_idx, _orientation:int)`: **degrees, default 180** [M-matty].
- `SetArrangementPosition(...)`:
  - The docs give `(_patternIndex, _positionX:int, _positionY:int, _offset:int)`. The runtime is `(arg0:int, arg1:int, arg2:int, arg3:int)`, where X and Y are plate coordinates on a 0 to 100 scale and the last argument is the radial offset (Z) in mm.
  - matty measured that it "does nothing".
  - **Local finding: the position is stored but only realised after re-applying the shape style.** Set the other style and then back again [M-local, ARRANGEMENT_PLATES_MD2026.md].
- Plate geometry, measured on FV2.1 Mia in T-pose [M-local]:
  - `Body_*` plates are one shared cylinder. X=50 is centre front; X increases toward the wearer's **left**; 0 and 100 are centre back. Y=0 is z≈0.96 m and Y=100 is z≈1.54 m.
  - `Body_Back_Center_*` at X=50 lands on the **front**. The name only seeds the default X.
  - `Leg_Skirt_*`: X=0 front, 25 right, 50 back, 75 left.
  - `Arm_*`: Y=0 is the wrist and Y=100 the shoulder. X=50 top, 25 front, 75 back. With Curved, the pattern's x wraps around the arm, so draft sleeve length along y and **do not rotate**.
  - `Leg_Front/Back_*`: the radius is about 7.5 + 1.9·Z mm. Negative Y is ignored.
  - `Ankle_*` plates are degenerate, so avoid them. `Neck_Collar` X=50 is the back of the neck.
  - For Curved wrap, the plate circumference must exceed the pattern width.
  - Right-side plates wrap mirrored.
- [RT] `utility_api.ReDrape3DArrangement(ImportExportOption)` exists [UNVERIFIED]. `utility_api.ResetClothArrangement()` restores the cloth to its load-time shape [DOC].

---

## 5. Fabrics (fabric_api)

### Adding and assigning
- `AddFabric(inputFilePath) -> int` takes a path to a **.zfab (MD) or .jfab (JSON)** file and returns the object-browser index [DOC].
  - Given a non-path string, it adds nothing and **returns 0** [M-matty].
  - Verify with `GetFabricStyleNameList()`.
- `AssignFabricToPattern(_fabricIndex, _patternIndex, _assignOption) -> bool`. Options: **1** = current colorway, **2** = all colorways with unlinked materials, **3** = all colorways linked [DOC]. Option 0 returns False [M-matty]. It takes **three ints**.
- `SetPatternPieceFabricIndex(pat, fab)` reads back but may not rebind rendering in merged scenes. Verify by recolouring the fabric and looking [M-matty].
- `GetFabricIndexForPattern(pat)`, `GetPatternPieceFabricIndex(pat)` and `GetPrimaryFabric()`.
- `ReplaceFabric(_fabricIndex, zfabPath) -> bool`, `DeleteFabric(idx) -> bool` (pieces fall back to the default fabric), `SetFabricName(idx, str)` and `GetFabricName(idx)`.
  - Past the end, `GetFabricName` returns `''` instead of raising [M-matty].
- Counts:
  - `GetFabricCount(bCurrentColorway)` is **unreliable** and reported 0 on a new project [M-matty].
  - Use `GetFabricStyleNameList()` or `pattern_api.ExportObjectBrowserMaterialsList()` instead.
- `GetFabricInfo(idx) -> JSON str` returns something like `{"rollWidth":44.0,"styleChipList":[...]}`, with **no physics** [M-local]. `GetFabricInformation`/`SetFabricInformation(idx, map)` cover metadata only (Classification, Content, SupplierName, Owner).
- `ExportZFab(path, idx)` and `ExportFabric(path, idx)` (.jfab/.zfab).

### Physical properties: NOT exposed in the API
- There are no setters for stretch, bending, buckling, density, thickness, friction or internal damping in the docs or in the 2026.1 runtime [M-local skill][RT search].
- **Workaround [M-local]:** derive a custom .zfab from a preset by editing the `.fab` inside the zip.
  - The `.fab` stores `key + little-endian float32`.
  - MD prepends header bytes before `PK\x03\x04`, and these must be preserved.
  - Tool: `D:\MarvD-mcp\skills\md-garment-authoring\scripts\make_zfab.py`.
  - Keys:
    - Bending: `fBuK`, `fBvK`, `fBhK` (+`_v2`), `fBLeftShearK`, `fB*ShearK_v2`
    - Stretch and shear: `fSuK`, `fSvK`, `fHK`, `fLeftShearK`(+`_v2`), `fRightShearK_v2`
    - Thickness: `fThickness` in mm, for example 0.5 for denim
    - Buckling: `fBucklingStiffnessU/V/H/LeftShear`
    - Density: `fDensity`. Denim is 0.000248, which is presumably g/mm² (= 248 g/m²) [UNVERIFIED unit].
  - Proven values: boot leather = jersey ×40 bending, ×2 stretch, 1.5 mm and buckling 1. Rigid sole = ×60 bending, ×4 stretch and 3 mm.
- The .jfab JSON format would be the cleaner route, but no schema or example was found [UNVERIFIED]. Try `ExportFabric(path.jfab, idx)` to obtain one.
- [RT] `utility_api.GetMaterialProperties/SetMaterialProperties(int,int,ObjectBrowserContextOptions,MaterialPropertyOptions[,...])` and `GetMaterialPropertiesAsJson`. These look like render-material properties, not physics [UNVERIFIED].
## MD 2026.1.219 additions (measured live 2026-10-06; not in the official docs yet)

| Function | Semantics as measured | Skill helper |
|---|---|---|
| `pattern_api.AddSeamlinePairGroupPartial(pA, lA, sA, eA, dirA, pB, lB, sB, eB, dirB) -> int` (+ overloads with an internal shape on B, or on both, like `AddSeamlinePairGroup`) | s/e = fractions of each line from its own start point; returns 0 ok, -5 ratio out of range (e.g. 1.5), -6 start >= end. Stored in pattern JSON as `LengthParam` fractions of the whole outline (a 300 mm right edge of a 200x300 rectangle = 0.2..0.5). Direction flags as in full sewing. | `sew_all` with `ranges` |
| `pattern_api.PlaceButtonPairsOnEdge(btnPat, btnLine, holePat, holeLine, edgeOffset, [mm...], ButtonPairPlacementOption) -> json` / `DistributeButtonPairsOnEdge(..., edgeOffset, count, startMargin, endMargin, option)` | Distances in mm from the line start, offset inward; JSON `status, createdCount, skippedCount, placements[{button, buttonhole, distanceAlongEdge, status}]`, reasons `SAME_PATTERN, DISTANCE_OUT_OF_RANGE, POSITION_OFF_PATTERN, MARGINS_EXCEED_EDGE, EMPTY_DISTANCE_LIST, INVALID_PATTERN, NOT_FINITE_ARGUMENT, INVALID_BUTTONHOLE_SIZE` (width+height both 0 or both > 0), `CURVED_PATTERN_NOT_SUPPORTED` (not triggered by a draped curved-arranged placket). Existing pairs at the same spot are skipped. Option fields: `buttonHeadStyleIndex, buttonholeStyleIndex, buttonAngleDegree, buttonholeAngleDegree, buttonholeWidth, buttonholeHeight, edgeOrigin` (`ButtonPairEdgeOrigin` TOP/BOTTOM). | `button_pairs` |
| `utility_api.FastenButtons(maxDistance) -> int`, `UnfastenAllButtons() -> int`, `GetButtonPairInfoAsJson(maxDistance, misalignmentTolerance) -> json`, `CreateButtonholesForButtonHeads() -> int`, `ConvertTrimsToButtons(trimIndex, bool) -> int` | Fastens head/hole pairs within maxDistance mm (pairing by proximity); info JSON per pair: `fastened, fastenable, reason (OK, TOO_FAR, ALREADY_FASTENED, MISALIGNED ...), separation, deviation`. `CreateButtonholes...` returned 0 when every head already had a hole. `ConvertTrimsToButtons` works on trim instances placed on patterns; an `import_obj_trim` OBJ is only a catalog style (0 converted). | `button_pairs(fasten=True)` |
| `pattern_api.FlipPatternNormal([indices]) -> bool` | Flips the face normal (True); flipping twice restores. | `flip_normals` |
| `pattern_api.GetPatternGroupsBySeamlineConnectivity(includeAttachments=False, includeComponents=False) -> json` | `{groupCount, groups[{patternIndices, patternNames, components?}]}` | `garment_groups` |
| `pattern_api.GetPatternComponents(patternIndex=-1, types=[]) -> json` | Buttons/buttonholes/graphics/prints/zippers/trims per pattern with uid, name, styleIndex, position, angle (graphics: width/height; their position read back as 0,0 after `place_graphic` — do not rely on it). Types: button, buttonhole, graphic, print, zipper, trim. | — |
| `export_api.ExportStdViewImage(view, path, 100, width, height, allColorways) -> json` | Image of a standard view: 0 top, 1 and 3 three-quarter, 2 front, 4 and 6 sides, 5 bottom, 7 whole scene, 8 back, 9+ front. The third argument is NOT the size (0 fails with "Failed to Save Image"; 100 works). | `view_images` |
| `pattern_api.GetHiResTolerance(type) -> [a, b]`, `SetHiResTolerance(type, a, b) -> bool` | Defaults: type 0 [5, 20], 1 [1, 100], 2 [0, 100] (Hi-Res targets PD 5 / collision 1 / skin 0 with a tolerance; meaning of the pair unverified). Possibly app-wide: restore after experiments. | `hi_res_tolerance` |
| `pattern_api.SetPatternEdgeToAvatarMeasure(pat, line, measureName, bool)`, `AttachPatternToAvatarMeasure(pat, line, name)`, `Get*AvatarMeasure*`, `utility_api.GetAvatarMeasurements(avatar)`, `import_api.ImportAvatarMeasurement(path, ?, option)` | Attach a pattern line to an avatar measure (grading/fit). FV2.1 Mia ships no measures (`GetAvatarMeasurements(0)` = []) — create them in MD or import a measurement file first; unprobed beyond that. | — |
| `pattern_api.MoveNonFabricObjectsToUVSpace([indices], tileX, tileY, offX=0, offY=0, allowRotation=False, scale=1, padding=0, componentTypes=[])` | Moves button/zipper/trim UV islands of the patterns into a UV tile (texture baking): on the draped jacket 2 button islands moved to tile (1,0); "No non-fabric object UV islands" before the buttons exist in 3D. | — |
| `export_api.ExportRenderingImageForCustomView`, `ExportRenderingImageForZcmrFile` | Render-engine images (unprobed; slow). | — |
| `utility_api.GetActiveWorkspaceFileName(W)` | Active workspace file (NULL without one). | — |

Removed in 2026.1.219: `pattern_api.RemovePatternFromAvatarMeasure`. `MaterialFaceOptions` /
`MaterialPropertyOptions` lost their `Get*` methods.

- **Enum arguments through MarvD:** `ApiTypes` enums (e.g. `CloApiAnchorPoint` for
  `PlaceTopstitchOnInternalLine`, enum-typed fields of `ObjectBrowserContextOptions` /
  `MaterialPropertyOptions`) are passed as `{"$enum": "CloApiAnchorPoint", "name": "<member>"}`
  or `{"$enum": ..., "value": n}`; dotted names reach nested enums. A wrong name is refused with
  the list of valid members, which is also the cheapest way to discover them. Option objects
  stay `{"$type": "MaterialPropertyOptions", "fields": {...}}` and may contain `$enum` values.

### Render material
- `SetFabricPBRMaterialBaseColor(fab, face, r,g,b,a) -> bool` takes floats 0..1. Overload: `(fab, face, colorName)`. Face: 0 Front, 1 Back, 2 Side.
  - **Writing face 1 crashed MD 2026.0.315** [M-matty], so save first. Face 0 is safe.
- `SetMaterialType(fab, face, type)` and `GetMaterialType`. Values are undocumented for fabrics. Trims use "MaterialType 0 to 14" [DOC SetTrimMaterialProperties].
- `SetOpacityIntensity(fab, face, %)`, `SetNormalMapIntensity(fab, face, %)`, `SetReflectionIntensity`, `SetReflectionRoughness`, `SetMetalness`, `SetRoughnessType(fab, face, 0 Intensity|1 Map)`, `SetRoughnessValueIntensity`, `SetRoughnessValueMapIntensity` and `SetRoughnessValueMapInvert`.
- Textures: `SetBaseTextureMapImageGivenFilePath(path[, fab])`, plus Normal, Displacement, Opacity, Roughness and Metalness variants. `SetCustomImage(fab, png)`. `SetTextureMapping(fab, 0 Repeat|1 Unified)`.
  - `SetPBRMaterialDisplacementMap(fab, path)` and `SetPBRMaterialDisplacementMapValue(fab, amount_mm, shift_mm, clipping_mm, particleDist_mm, keepContinuity)`.
  - `CreateZfabFromTextures(out, base, normal, disp, opacity, rough, metal) -> bool` and `CombineZfab(...)`.
- `SetUseSameColorAsFront(fab, face, bool)` and `SetUseSameMaterialAsFront(fab, face, bool)`. Back and Side edits unlink inheritance from Front (Laboon2501).
- Substance: `ImportSubstanceFile(fab, path)` and `ImportSubstanceFileAsFaceType(fab, path, "Front"|"Back"|"Side")`.
- Working local colour recipe: a solid-colour PNG through `SetBaseTextureMapImageGivenFilePathW(png, i)`, plus `SetFabricPBRMaterialBaseColor(i,0,1,1,1,1)`, plus `SetUseSameMaterialAsFront(i,1,True)` [M-local].
- [RT] `AddTextureToPatterns(...)`, `TransformAOPOnFabric(...)` and `AutoGenerateFabric{Normal,Displacement,Opacity,Roughness}Map(int,int)`.

---

## 6. Simulation (utility_api)

- `Simulate(_steps:int) -> bool` runs `_steps` solver steps (frames) using the current simulation properties [DOC].
  - It returns True for every n, including 0 and 1, and `Simulate(1)` leaves the garment flat [M-matty].
  - Steps accumulate across calls.
  - Measured on 2 sewn panels:

    | Steps | Approx. time |
    |---|---|
    | 10 | 0.15 s |
    | 100 | 0.46 s |
    | 1000 | 3.5 s |

  - Draping takes a few hundred steps, and settling takes about 600 to 800.
  - Judge convergence by vertex displacement between OBJ exports, not by bounding spread [M-matty].
  - The local MarvD MCP limits each native call to 10 steps and chunks larger runs [M-local].
- `SetSimulationQuality(_quality, _simulationMode)`: **two ints** (one argument raises TypeError).
  - Quality: 0 Normal, 1 Animation (Stable), 2 Fitting (Accurate Fabric), 3 FAST (GPU).
  - Mode: 0 CPU, 1 FAST (GPU).
  - `GetSimulationQuality() -> (type, mode)` [DOC][M-matty].
- `SetSimulationTimeStep(sec)`: default 0.03333 s, minimum 0.001.
- `SetSimulationNumberOfSimulation(n)`: substeps, default 1, range 1 to 50.
- `SetSimulationCGFinishCondition(0 iteration|1 residual)`.
- `SetSimulationCGIterationCount(n)`: default 50, range 1 to 1000.
- `SetSimulationCGResidual(r)`: 1e-4 in Normal and 1e-5 in Animation and Fitting.
- `SetSimulationSelfCollisionIterationCount(n)`: default 1.
- `SetSimulationSelfCollisionAvoidanceStiffness(f)`: default 0.001.
- `SetSimulationAirDamping(f)`: default 1.0.
- `SetSimulationGravity(f)`: **y-axis, default -9800.0 mm/s²**. Lowering gravity for the first frames helps seams close before pieces fall [M-local].
- `SetSimulationNumberOfCPUInUse(n)`, `SetSimulationNonlinearSimulation(bool)`, `SetSimulationGroundCollision(bool)`, `SetSimulationGroundHeight(y)` (default 0) and `SetSimulationLayerBasedCollisionDetection(bool)`.
- `import_api.ImportSMP(path)` loads simulation property presets. Presets ship at `Preset/Simulation_Property/{Normal,Nonlinear,Complete}.smp`.
- Animation: `SetAnimationRecording(bool)`, `RunAnimationRecording(start, end)` (2025.0.157+), `Set/GetStart/EndAnimationFrame`, `MoveAnimationFrame` and `CopyFromFirstClothCache()`.
- `GetClothPositions(list)` gives cloth vertex positions as a flat xyz list. Its out-parameter usage from Python is [UNVERIFIED].
- [RT] Wind: `SetWindActive(bool)`, `SetWindPosition(x,y,z)`, `SetWindRotation(x,y,z)` and `SetWindControllerSettings(idx, WindControllerOptions)`.

---

## 7. Avatar

- `import_api.ImportAvatar(_avtPath, ImportExportOption) -> bool`. The option argument is required.
- Avatar readback lives in **export_api**: `GetAvatarCount()`, `GetAvatarNameList()` and `GetAvatarGenderList()` [M-matty].
- `ImportFile(path)` covers .avt as well, but it shows a dialog.
- `ImportFile(path, opt)` with `opt.ImportObjectType`: 0 = avatar, 1 = trim. **Types 2 and 3 return False** (no garment-from-OBJ) [DOC][M-local].
- Measurements:
  - `ImportAvatarMeasurement(csv, avt, opt)` and `ImportMeasurement(csv)`.
  - [RT] `GetAvatarMeasurements(int) -> List[CloApiAvatarMeasurement]`.
  - [RT] `AttachPatternToAvatarMeasure(int,int,str)`, `RemovePatternFromAvatarMeasure` and `GetPatternsAttachedToAvatarMeasures`.
  - **There is no API to drive the avatar size editor** (apply .avs or set girths) [UNVERIFIED that `ImportFile(.avs)` works].
- `SetAvatarProperties(idx, {'KineticFriction','StaticFriction','SkinOffsetMM','DivideMesh','SoftBodySimulation'})` and `GetAvatarProperties(idx)`.
  - The defaults seen in the docs: skin offset 3.0 mm, static friction 0.8, kinetic friction 0.05.
- `SetAvatarSoftBodyStiffness(idx, 5000..10000; 0 = off)`, `SetAvatarSmooth(idx, level)`.
- `SetShowHideAvatar(bShow[, idx])`, `IsShowAvatar(idx)` and `SetAvatarActivation(name, bool) -> bool`. For Mia with welded shoes it returned False [M-local].
- `DeleteAvatar([indices])` and `AlignAvatarsAndGarmentToCenter()`.
- Poses: `ImportPose(path)` and `ExportPose`.
- Avatars on this machine:
  - `C:/Users/Public/Documents/MarvelousDesigner/New Assets/Avatar/{Female/FV2.1_Mia.avt, Male/MV2.1_Luka.avt, Kid/KV1.1B_Oliver_(7-20).avt, KV1.1G_Melody_(7-20).avt, Mannequin/FV2.1_Mannequin.avt, MV2.1_Mannequin.avt}`
  - Size presets as `.avs` under `Avatar/Female/Size/...`
  - `C:/Program Files/Marvelous Designer Personal/Preset/Avatar/Converting/*/Genesis8_*.avt`. These have **no arrangement points**.

---

## 8. Trims, graphics, buttons, topstitch and zippers

- **Topstitch:**
  - `GetTopstitchStyleList()` returns `[{'TopstitchStyleIndex':'0','TopstitchStyleName':'Default Topstitch'}]`.
  - `AddSegmentTopstitch(pat, line, style) -> bool` works, and `GetPatternAssignedTopstitchCount(pat)` reads back [M-matty].
  - `AddSeamlineTopstitch(seamGroupIdx, startRatio, endRatio, style)`: the ratios are a percentage of the seam-group length [DOC].
  - Per-assignment settings: `SetPatternAssignedTopstitch{Style,ZOffset,Curved,CurvedLength,CurvedRightAngled,ExtendStart,ExtendEnd}(pat, segStitchIdx, ...)`.
  - Style colour and opacity: `utility_api.SetTopStitchColor/Opacity(styleIdx, lineIdx, ...)`. [RT] `SetTopStitchWidthValue`, `DistanceValue`, `NumberOfLines`, `OffsetIndex` and `Name`.
  - `ImportTopStitchStyle(path)`.
  - Topstitch geometry is not a pattern piece and is unaffected by fabric calls. Wide stitches look like "tan webbing" [M-matty].
- **Buttons and buttonholes:** [RT only] `pattern_api.AddButtonToPattern(arg0:int, arg1:float, arg2:float, arg3:float) -> bool` and `AddButtonHoleToPattern(same)`.
  - Args are probably (pattern, x, y, angle or size) [UNVERIFIED]. They are undocumented and unmeasured.
  - Style colour: `utility_api.SetButtonHeadStyleColor(style, mesh, r,g,b,a ints)` and `SetButtonHoleStyleColor(style, r,g,b,a)`.
  - Button placement is also expressible through `ButtonHeadList` and `ButtonHoleList` in pattern JSON.
- **Zipper:**
  - Only style setters exist: `SetZipperStyle{Name,Weight(g),TapeThickness,TeethWidth,TeethType,AssetType,FunctionType}` and `SetZipper{Slider,Puller,TopStopper,BottomStopper}Style(idx, file)`.
  - [RT] `GenerateZippersFromObj(...)`.
  - **No API creates a zipper along a seam**. That is UI-only (`ui.toolbar.edit_zipper`).
- **Graphics:**
  - `ImportAsGraphic(path)`, `AddGraphicStyleToPattern(pat, styleIdx, x, y, w, h, face 0/1/2, zOffset, angle) -> bool`. The x and y are the graphic centre in pattern-local coordinates with y **downward** from the top-left [DOC].
  - `SetGraphicStyle*`, `ReplaceGraphicStyleFromImage(idx, img, anchor 0..8)` and [RT] `PlaceGraphicOnInternalShape`, `AddGraphicStyleToPatternV2`.
- **Trims:**
  - `ImportTrim(path, bTranslateToOrigin)`.
  - `SetTrimStyleColor(style, mesh, r,g,b,a)` and `SetTrimMaterialProperties(style, mesh, {'MaterialType':'0'..'14','Metalness','Opacity','Roughness',...})`.
  - `GetTrimStyleCount()` returns 0 even with trims present [M-matty].
- **Not exposed:** piping, binding, puckering, pleats tool, lacing, steam, press, basting, fold arrangement, tack, add pin, darts as an operation, Bezier tangent handles and undo [M-matty][local ui_catalog.json lists these as UI-only].

---

## 9. Import, export and projects

- **Project:**
  - `utility_api.NewProject()` clears the scene and resets pattern indices to 0.
  - `import_api.ImportZprj(path, ApiTypes.ImportZPRJOption()) -> bool` loads without a dialog and replaces the scene (~2 s).
    - ImportZPRJOption defaults: `bAppend=False`, `bLoadGarment=True`, `bLoadAvatar=True`, `translationValueX/Y/Z=0`, `bLoadSceneAndProps=True`, `bLoadRenderProperties=True`, `bLoadCustomView=False` [RT defaults].
  - `export_api.ExportZPrj(path[, bCreateThumbnail]) -> str` returns the path. The bool only controls the PNG thumbnail.
  - `GetProjectFilePath()`, `GetProjectName()` and `CheckZPRJForUnsavedChanges()`.
- **Garment packages:** `ImportZpac(path, ImportExportOption)` and `ExportZPac(path)`.
- **ImportFile(path[, opt])** handles zprj, zpac, avt, obj, fbx and zcmr, and **shows a dialog** per type. Prefer the typed importers.
- **ImportOBJ(path, opt)** and **ImportFBX(path, opt)**: use `opt.ImportObjectType` (0 avatar, 1 trim), `bAdd`, `scale` and `bAutoTranslate`.
- `ImportAlembic(path, ImportAlembicOption)`.
- **ExportOBJ:** overloads take `()`, `(path)`, `(opt)` or `(path, opt)` and return `list[str]` (obj + mtl, or a zip if `bSaveInZip`).
  - **Always pass an ImportExportOption.** `ExportOBJ(path)` hung for 300 s and wrote 0 bytes, while `(path, opt)` returned in 4.7 s [M-matty].
  - **Units:** OBJ coordinates are raw mm with scale=1.0. Blender reads them as metres, so they appear 1000× too large. Set `opt.scale=0.001` for metres [M-local].
- **ExportFBX(path, opt)**: the path must be ASCII.
  - FBX declares UnitScaleFactor=1.0, and Blender imports it 10× too large at the default scale [M-local].
- **ExportUSD(path, opt, ExportUSDOption)**:
  - ExportUSDOption defaults: `m_metersPerUnit=0.01`, `m_upAxis=1`, `m_garmentPrimPath="/Garment"`, `m_avatarPrimPath="/Avatar"`, `m_bExportSimulationData=False`.
  - With `opt.scale=0.001`, set `m_metersPerUnit=1.0`, otherwise the result is 1000× too small [M-local].
- **ImportExportOption fields and runtime defaults:**
  - `bExportGarment=True`, `bExportAvatar=True`, `bSingleObject=False`, `bThin=True`, `bIncludeHiddenObject=False`, `bIncludeInnerShape=False`, `scale=1.0`, `axisX/Y/Z=0/1/2`, `bInvertX/Y/Z=False`, `bSaveColorWays`, `bSaveInZip`, `bUnifiedUVCoordinates`, `bCreateUnifiedTexture`, `unifiedTextureSize=2048`, `bExportFabric`, `bMetaData`, `bEmbedded` and `bTrace2DPatternsUVMap`.
  - Import side: `ImportObjectType`, `bAutoTranslate`, `bAdd`, `bAddArrangementPoints`, `bAutoCreateFittingSuit`, `bMoveGarment`, `bCreateAnimation` and `translationValueX/Y/Z`.
  - `bExportAnimation` is documented, but it raised AttributeError in 2026.1 [RT].
- **Other export functions:**
  - `ExportAlembic(path, opt)`
  - `ExportSnapshot3D(path) -> [[paths]]` works and shows a dialog. `ExportThumbnail3D(path)`.
  - `ExportTurntableImages` and `ExportCustomViewSnapshot` returned [] and wrote nothing [M-matty].
  - `ExportPatternJSON` and `ImportPatternJSON` are covered in section 1.
- **DXF:** `ImportDxfOption` and `ExportDxfOption` structs exist, but **no function takes them** [M-matty].
- **Camera:**
  - `SetCamViewPoint(0 bottom,1 3/4 right,2 front,3 3/4 left,4 right,5 top,6 left,7 focus zoom,8 back,9 zoom extents)` works.
  - `SetViewPoint` (render property window) does **not** move the camera [M-matty].
  - Call `Refresh3DWindow()` before taking snapshots.
  - `Set3DGarmentRenderingStyle(0 textured,1 thick textured,2 monochrome,3 translucent,4 mesh,5 thick back,6 random colour)`.

---

## 10. What is NOT exposed (consolidated)

| Category | Not exposed |
|---|---|
| Fabric | Physical property setters (stretch, bending, buckling, density, thickness, friction, damping). Workaround: a custom .zfab or .jfab. |
| Seams | Seamline fold angle/strength, turned seams, partial-length sewing, free sewing and seam deletion. Workaround: pattern JSON (FoldData, bIsTurned, LengthParam) or reloading a checkpoint. |
| Internal lines | Fold angle (JSON InternalLineList, [UNVERIFIED]). |
| Pattern features | Seam allowance, notches and button placement as calls. All are in pattern JSON. Buttons have [RT] `AddButtonToPattern`. |
| Pins | Adding pins. Only remove/count exist. |
| UI-only tools | Tack, pressure (balloon pressure), Fold Arrangement, Steam/Press/Pleats/Lacing/Piping/Binding/Puckering and zipper creation along a seam. |
| Avatar | The avatar size editor (girths). Only CSV measurement import exists. |
| Geometry | Darts and pleats as operations (draw them into the contour), Bezier tangent handles, and reading curve interior points. |
| Other | Undo, getters for freeze/elastic/shirring/seamtaping, DXF import/export, and creating garments from OBJ (ImportObjectType 2/3 returns False). |

Sources: matty md-conventions "Not exposed at all", local marvd-measured.md, local ui_catalog.json and a runtime search of 653 functions.

## 11. Version differences

- **2024.2.189:** ImportAlembic, colour and graphic assign APIs, Get/Set map and GetFabricIndexForPattern [DOC changelog].
- **2025.0.157:** RunAnimationRecording, MoveAnimationFrame, AlignAvatarsAndGarmentToCenter, AddGraphicToPattern, Get/SetAvatarTextureMap, Show/Hide options, SetViewControlDefaults, SetFormat3DBackground and SetTrimDisplaySettings.
- **2025.0.243 to 2025.0.285:** turntable start index, and fixes for ImportAvatarMeasure and ImportFile(zprj).
- **2025.1.107:** .py plugins through Plug-in Manager, built-in pip on Windows, and a PythonLib path fix.
- **2025.1.157:** MovePatternPoint fix. **2025.1.201:** macOS script-menu fix.
- **2026.0.315 (matty):** 688 members across pattern_api 147, utility_api 278, export_api 37, import_api 22, fabric_api 112 and ApiTypes 92. There is no rest_api, and the interpreter is CPython 3.11.8.
- **2026.1.149 (this machine, runtime dump):**
  - Module sizes: pattern_api 183, utility_api 299, fabric_api 111, export_api 36, import_api 21 and rest_api 3.
  - About 110 functions are not in the docs. Examples:
    - Buttons: AddButtonToPattern, AddButtonHoleToPattern
    - Pattern operations: CutPatternAlongInternalShapes, MergeSewnPatterns
    - Pattern readback: GetPatternLineInfo, GetPatternOutlinePoints
    - Grading: AddGradingSize, SetGradingPairedAvatar*
    - Render settings: GetRenderingProperties, SetRenderingProperties
    - Wind: SetWind*
    - Material settings: Get/SetMaterialProperties
    - Avatar measurement: GetAvatarMeasurements
    - Graphic placement: PlaceTopstitchOnInternalLine, PlaceGraphicOnInternalShape
  - All have argN-only signatures and are behaviourally [UNVERIFIED] unless noted.
- The docs are titled "API 0.1" and have not been updated for 2026.

## 12. Local MD install: presets usable by scripts

- Fabrics:
  - `C:/Users/Public/Documents/MarvelousDesigner/New Assets/Fabric/*.zfab`, about 70 files. Examples: `(Default for Simulation)`, `V2_Woven_{Denim,Twill,Poplin,Chiffon,Satin,Canvas,Organza,...}_1`, `V2_Cut_Sew_Knit_{Jersey,Rib,Fleece,Ponte,Neoprene_Scuba,...}_1`, `V2_Leather_Full_Grain`, `Knitted Elastic` and `Woven Elastic`.
  - `C:/Program Files/Marvelous Designer Personal/Preset/Bond/Fusible (*).zfab` (interfacing) and `Preset/Fold3D/folding fabric.zfab`.
- Simulation presets: `Preset/Simulation_Property/{Normal,Nonlinear,Complete}.smp` (load with `import_api.ImportSMP`).
- Trims:
  - `New Assets/Trim/Button/*.btn` (buttons) and `Preset/Button/{Basic_Button.btn,ButtonHole01.bth}`.
  - `Preset/Zipper/...` (.zst, .zpu, .zsl, .zth).
- Sewing presets: `Preset/Sewing/Puckering/*.PTP`, `Multi_Stitch/*.MSTP` and `Thread_Preset.txt`. None is reachable through the API.
- No `.pyi` stubs or HTML docs ship with MD.

## 13. Community techniques for building garments programmatically

1. **matty/marvelous-designer-plugins** (MCP bridge, 2026.0.315)
   - Uses CCW rectangles where line 0 is the bottom, 1 the right, 2 the top and 3 the left.
   - Side seams use `AddSeamlinePairGroup(0,1,1,3,True,False)` and `(0,3,1,1,True,False)`.
   - Measures by exporting OBJ with `bExportAvatar=False`, then judges the drape from vertex spans and displacement between exports.
   - Uses `ExportZPrj`/`ImportZprj` as checkpoints, and uses `ExportPatternJSON` → edit → `ImportPatternJSON` for features without calls.
   - Snapshot sequence: `SetCamViewPoint` → `Refresh3DWindow` → `ExportSnapshot3D`.
2. **Local MarvD-mcp skill** (2026.1.149)
   - Encodes each logical edge as a corner (0) followed by its curve points (2), so there is exactly one MD line per edge.
   - Runs `SetArrangement` → `SetArrangementShapeStyle` toggle → `SetArrangementPosition(i,X,Y,Z)`.
   - Drapes garments inner to outer and freezes each finished one.
   - Sets `AddlThicknessCollision` to 1 to 1.5 mm on outerwear, and uses shrinkage of about 95% for negative ease.
   - Makes custom stiff .zfab files for leather and soles.
   - Simulates in 10-step chunks and checks placement with a 3D AABB of the per-pattern OBJ.
   - Renders review shots in Blender, and saves a checkpoint .zprj per stage instead of rebuilding.
3. **KAFKA2306/image2outfit PR #519**
   - Maps a canonical pattern to millimetre points, and a named edge to an MD line index.
   - Converts a canonical stitch graph into `AddSeamlinePairGroup` calls, failing closed on ambiguity.
   - Reports MD results as UNVERIFIED unless observed.
4. **Laboon2501/MarvelousDesigner-MCP** (2026.0.315)
   - 42 tools.
   - Checks whole-edge sewing for outer and internal lines, both straight and curved. Partial and free sewing are unverified.
   - Warns that timeouts do not cancel work, so "never guess indices" and re-read the topology first.
5. **FittingHome/APIthon**
   - FastAPI + Celery driving MD simulations through Windows automation. It does not show the API calls.
6. **Official scenario**
   - Runs NewProject → ImportAvatar(avt, ImportExportOption()) → ImportZpac(zpac, op) → Simulate(100).

## 14. API functions relevant to garment quality (cross-check against the local catalog)

All entries below are present in `official_api_manifest.json` [DOC], unless marked [RT]. The local runtime dump has every [DOC] entry.

| Area | Functions |
|---|---|
| Fabric physics (indirect) | `AddFabric`, `ReplaceFabric`, `AssignFabricToPattern`, `SetPatternPieceFabricIndex`, `ExportZFab`, `ExportFabric`, `CombineZfab`, `CreateZfabFromTextures`, `SetPBRMaterialDisplacementMapValue` (includes particle distance for displacement). There are **no** physical setters. |
| Simulation properties | `SetSimulationQuality`, `SetSimulationTimeStep`, `SetSimulationNumberOfSimulation`, `SetSimulationCGFinishCondition`, `SetSimulationCGIterationCount`, `SetSimulationCGResidual`, `SetSimulationSelfCollisionIterationCount`, `SetSimulationSelfCollisionAvoidanceStiffness`, `SetSimulationAirDamping`, `SetSimulationGravity`, `SetSimulationNumberOfCPUInUse`, `SetSimulationNonlinearSimulation`, `SetSimulationGroundCollision`, `SetSimulationGroundHeight`, `SetSimulationLayerBasedCollisionDetection`, `GetSimulationQuality`, `Simulate`, `import_api.ImportSMP` |
| Mesh resolution | `SetParticleDistanceOfPattern`, `SetParticleDistanceOfPatterns`, `GetParticleDistanceOfPattern`, `SetMeshType`, `GetMeshCountByType` |
| Layer and collision | `SetPatternLayer`, `GetPatternLayer`, `SetAddlThicknessCollision`, `GetAddlThicknessCollisionValue`, avatar `SetAvatarProperties` (SkinOffsetMM, frictions), `SetAvatarSoftBodyStiffness` |
| Shape holding | `SetPatternFreeze`, `SetPatternPieceSolidify`, `SetPatternPieceSolidifyStrengthen`, `SetPatternStrengthen`, `SetPatternHide3D`, `SetPatternLock`, [RT] `ActivateAllPatterns` |
| Fit and ease | `SetWidthShrinkagePercentage`, `SetHeightShrinkagePercentage`, `GetShrinkagePercentage`, the `SetPatternPieceElastic*` family, the `SetPatternPieceShirring*` family, `SetPatternPieceSeamtaping`, `SetPatternPieceSametapingWidth` |
| Grain | `SetPatternPieceGrainDirection` |
| Pins | `RemovePin`, `RemoveAllPins`, `GetPinListSize`, `AddPinsForFabricValidation` (no add-pin) |
| Tack, pressure, fold angle | None. Fold angle is reachable through pattern JSON `FoldData`. |
| Topstitch | `AddSegmentTopstitch`, `AddSeamlineTopstitch`, `SetPatternAssignedTopstitch*`, `GetTopstitchStyleList`, `ImportTopStitchStyle`, `SetTopStitchColor`, `SetTopStitchOpacity`, [RT] `SetTopStitchWidthValue`, `SetTopStitchDistanceValue`, `SetTopStitchNumberOfLines`, `PlaceTopstitchOnInternalLine` |
| Buttons | [RT] `AddButtonToPattern`, [RT] `AddButtonHoleToPattern`, `SetButtonHeadStyleColor`, `SetButtonHoleStyleColor`, [RT] `GetButtonHeadStyleListWithIndex`, [RT] `OpenButtonHeadStyleFileByIndex` |
| Zipper (style only) | `SetZipperStyle*`, `SetZipper*Style`, `GetZipperStyle*`, [RT] `GenerateZippersFromObj` |
| Arrangement | `GetArrangementList`, `SetArrangement`, `SetArrangementShapeStyle`, `SetArrangementOrientation`, `SetArrangementPosition`, `GetArrangementOfPattern`, `ResetClothArrangement`, [RT] `ReDrape3DArrangement` |
| Verification readback | `GetPatternInputInformation`, `GetLineLength`, [RT] `GetPatternLineInfo`, `GetSeamlinePairGroupListInPattern`, `GetAllStitchProperty`, `ExportPatternJSON`, `ExportOBJ(path, opt)`, `ExportSnapshot3D`, `SetCamViewPoint` |

The local catalog file `D:\MarvD-mcp\src\marvd_mcp\data\official_api_manifest.json` lists exactly the [DOC] set. The 2026.1 runtime dump in `D:\MarvD-mcp\tests\fixtures\host-evidence\policy-preparation-probe-runtime.json` is the superset, including the [RT] extras and option-struct defaults.
