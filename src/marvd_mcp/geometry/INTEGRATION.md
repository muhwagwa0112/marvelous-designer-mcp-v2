# WP10 geometry / pattern / sewing / recipe handoff

Only `geometry/`, `adapters/pattern.py`, `adapters/sewing.py`,
`workflows/recipes.py`, and `tests/test_v3_geometry.py` are owned by this change.
No native_runtime, engine/server, model, plugin, deployment, or existing draft
files were edited. Acceptance tests are authored, not executed. No live MD
geometry, edge-map format, sewing return rule, or thread behavior was verified.

## Pure geometry and compilation

```python
from marvd_mcp.geometry import (
    Point, Segment, Contour, GeometryTolerance, contour_from_points,
    validate_outline, validate_path, bind_native_edges,
)
from marvd_mcp.adapters.pattern import PatternSpec, InternalShape, compile_pattern

outline = contour_from_points([(0, 0), (100, 0), (100, 150), (0, 150)],
                              unit="mm", closed=True)
spec = PatternSpec("front", "Front", outline)
compiled = compile_pattern(spec, native_unit="mm")  # unit must be host-verified
operation = compiled.creation_operation()
```

`Point` rejects bool/nonfinite/extreme coordinates. `Contour` uses explicit units
mm/cm/m/in and explicit closure; no source points are merged, snapped, reversed,
or normalized from image coordinates by guessing a scale. A closed point list
omits a repeated last vertex; `closed=True` explicitly adds the closing segment.
Segment endpoints must connect exactly. Duplicate/near-duplicate vertices,
zero-length segments, tiny area, adjacent backtracking, nonadjacent touches,
collinear overlap, and self-intersection fail before native work.

`Segment(id, start, end, controls=())` supports a straight line, quadratic Bezier
(one control) or cubic Bezier (two controls). `validate_outline` preserves these
curves. Area integrates the actual polynomial using Green's theorem; winding is
ccw/cw in mathematical x/y coordinates. Curve collision checks use bounded
de Casteljau sampling with explicit `curve_validation_mm`, retaining uncertainty
when nonadjacent curve envelopes get too close. They are tolerance-bounded
geometric checks, not a formal exact-curve intersection proof. Degenerate loops
whose single edge starts and ends at the same point are rejected; split them into
nondegenerate semantic segments explicitly.

`GeometryTolerance(length_mm=.001, area_mm2=.001, curve_validation_mm=.01,
max_segments=4096)` controls tolerances and work bounds. Tight curve clearance
returns `CURVE_CLEARANCE_UNRESOLVED_REDUCE_TOLERANCE`; it is never silently accepted.

`compile_pattern(spec, *, native_unit, tolerance=..., approximation_tolerance_mm=None,
curve_codec=None)` emits calls to documented `CreatePatternWithPoints` and
`CreateInternalShapeWithPoints`, with tuples tagged by the shared NativeCodec.
Native unit is required because the documented point signature alone does not
prove the installed coordinate-unit setting. Straight point type 0 follows the
official example. We do NOT guess control-point grouping for native types 2/3.

For curves, inject a reviewed `curve_codec(contour_mm, native_unit)` returning a
bounded list of `(x, y, vertex_type)` tuples, or explicitly permit approximation
with a positive millimetre error. The original curve is retained in `.source`;
`.execution` describes actual submitted geometry. Tolerance, output segment
count, and semantic-edge-to-piece mapping are retained. No tolerance means no
fallback to straight lines. Curve approximation can split a semantic edge into
several native segments; the single-segment sewing API then blocks that target
with `EDGE_SPANS_MULTIPLE_NATIVE_SEGMENTS`, rather than sewing only its first piece.

## Real native edge mapping boundary

The host must implement a version-specific observer from actual native topology
data. The code deliberately does not invent GetPatternInformation/ExportPatternJSON
field names. It consumes these internal typed DTOs, all coordinates/lengths in mm:

- `NativeEdgeObservation(segment_index, points_mm, length_mm, sample_error_mm=0)`.
  Samples follow the observed native forward direction; a curved edge needs its
  real shape/error bound, not merely endpoints and a fabricated length.
- `NativePathObservation(child_index, closed, winding, edges)`. `child_index=None`
  denotes the outer boundary; child zero is valid. Winding is separately observed.
- `NativePatternObservation(source, observation_id, instance_key, document_id,
  topology_epoch, pattern_index, name, paths, complete)`. Source must be the exact
  trusted session object, not a caller-provided provenance flag.

```python
binding = bind_native_edges(
    compiled, observed_pattern, session=session, reference_id=session.new_id(),
    instance_key=session.instance.key, document_id=session.document_id,
    topology_epoch=session.topology_epoch, tolerance_mm=0.1,
)
edge = binding.edge("outline", "edge:0")
```

Native indices and returned creation index **0** are valid. Mapping checks name,
full scoped identity/epoch, complete path inventory, endpoints, sampled shape,
length and winding. It matches independent native indices by geometry; candidate
count must be exactly one, never an argmax similarity choice. Internal child
indices are mapped separately by shape. Count increase cannot produce a binding.
Identical/ambiguous paths, unknown orientation and missing observations block.

`PatternBinding` and its `EdgeBinding`s are immutable, epoch-scoped managed refs.
Creation/internal creation in RecipeRunner bumps `session.topology_epoch`. Other
clone/mirror/move/split/delete integrations must use `next_topology_epoch` (or
their common equivalent), invalidate old refs, and reobserve/rebind seams. This
change does not wire those other mutation entry points. `require_current` rejects
an old binding; Runner also remaps actual geometry before each seam to detect
manual changes even when a managed epoch did not advance.

## Sewing contract and exact arguments

The repository manifest and current official API list agree on these overloads:

| Kind | `AddSeamlinePairGroup` positional arguments |
| --- | --- |
| outer / outer | patternA, lineA, patternB, lineB, directionA, directionB |
| outer / inner | patternA, lineA, patternB, childB, lineB, directionA, directionB |
| inner / inner | patternA, childA, lineA, patternB, childB, lineB, directionA, directionB |

An inner/outer request swaps endpoints **and directions** to use outer/inner.
Direction true means native forward; design reversal is composed with observed
native orientation. The signature annotation says bool while the description
says group name. Supply an installed `SewingContract(signatures, return_rule,
resolution_evidence_id)` with resolved `BooleanSuccess` or `NonEmptyString`;
an unresolved conflict blocks before recipe mutation. The session's installed
binding/policy remains authoritative for execution.

```python
action = compile_sewing(
    SewTarget(first_binding, "outline", "edge:0", reverse=False),
    SewTarget(second_binding, "internal:0", "edge:1", reverse=True),
    policy=LengthPolicy("ease", 0.15, "reject"),
    existing=before_inventory, contract=installed_contract, session=session,
    instance_key=session.instance.key, document_id=session.document_id,
    topology_epoch=session.topology_epoch,
)
# action.operation is None only for verified reuse_identical.
actual = verify_sewing_targets(action, after_inventory, session=session)
```

Length mismatch is `abs(a-b)/max(a,b)` after rejecting zero lengths. Recipes
explicitly choose match/ease/gather intent and ratio threshold; no universal
same-length constraint is imposed. Gather here permits intentional length
difference; it does not claim to set native shirring properties automatically.

`SeamInventory(source, observation_id, instance_key, document_id, topology_epoch,
seams, complete)` contains `NativeSeamObservation(id, first, second)` where each
`NativeSeamEnd` explicitly names pattern/child/segment/forward. This is an internal
observation contract, not invented native JSON. Before dispatch, full target-pair
duplicates are checked under reject/reuse_identical/allow_parallel policy.
Direction mismatch or duplicate multiplicity prevents reuse. Post-call readback
must be fresh, preserve every pre-existing relation, and identify exactly one new
relation with the requested endpoints/directions. A seam count alone cannot pass.

## Production RecipeRunner

```python
runner = RecipeRunner(
    session, native_unit=verified_native_unit,
    observe_pattern=host_pattern_observer,
    observe_seams=host_seam_observer,
    sewing_contract=installed_sewing_contract,
    # optional: checkpoint(session, record), invalidate_topology(session),
    # tolerance, mapping_tolerance_mm, approximation_tolerance_mm, curve_codec
)
missing = runner.blockers(recipe)  # pure compilation and adapter inventory
result = runner.run(recipe, timeout_per_call=120)
```

`Recipe(id, patterns: tuple[PatternSpec,...], seams: tuple[RecipeSeam,...])` uses
`RecipeSeam(id, first: EdgeTarget, second: EdgeTarget, policy: LengthPolicy)` and
`EdgeTarget(pattern_id, edge_id, shape_id='outline', reverse=False)`.

`observe_pattern(session, observed_snapshot, native_pattern_index)` returns the
typed pattern observation; `observe_seams(session, observed_snapshot)` returns
the typed relation inventory. Both are trusted injected host functions. They may
use reviewed session.call getter bindings, but must not execute arbitrary Python
or bypass the common session. The default common attributes-only snapshot does
not supply native edge geometry; that is an exact current integration blocker.

All native mutations run through `session.call(operation, timeout=...)` under
one `session.writer()` spanning checkpoint, create/name/internal shapes, mapping,
sewing and readback. `session.inspect()` must return a snapshot with `.source is
session` and `.value` holding instance/document/topology epoch/pattern attributes.
`session.new_id()` provides managed IDs. Default checkpoint uses
`session.checkpoint(record)`; inject it for a different common backend. An absent
checkpoint provider blocks. Default topology invalidation increments the common
session's epoch; alternate sessions may inject that operation.

Runner accepts creation index zero, rejects a returned pre-existing index, and
keeps `CreateInternalShapeWithPoints`'s return in its operation receipt without
assuming it is the child index (documentation is ambiguous). It creates/renames
all requested shapes, then binds real name/geometry before any sewing. It rechecks
identity at mutation boundaries and geometry/relations at sewing boundaries.
Failure/unknown stops subsequent calls; completed operations and partial created
indices are retained. Unknown effects remain unknown. No rollback or native retry
is performed. Completion means these requested native patterns/relations were
observed; it does not imply draping quality, 3D arrangement, simulation, or export.

`run` returns an in-memory recipe receipt with actual per-call results; common
v3 request/action journals remain durable. This is a new execution, not a resume
API. The lead should persist the returned receipt in its workflow/evidence store;
do not call `run` again to recover an interrupted recipe. Use the v3 observation
and reconciliation path instead. No recipe-level atomic transaction is promised.

`recipe_from_scaled_draft(scaled_dict, recipe_id=..., length_policy=...)` consumes
the existing `scale_draft` mm output, maps draft source segment indices to semantic
edge IDs, and sends them through the same compiler/observer path. It never equates
a draft segment index to a native line index. Unresolved point_type 2/3 input is
blocked pending explicit control geometry. Existing scale_draft's own 3% seam
check is outside this ownership scope; construct a Recipe directly for intentional
easing that the older scaler currently rejects.

## Evidence and limitations

Pure arithmetic and fixture-oriented acceptance cases have been authored in
`tests/test_v3_geometry.py`; they were not run. No real edge-map JSON schema,
creation units, curve control encoding, return conflict resolution or seam
relation getter format was observed on the host in this task. Those adapters
must be backed by actual host fixtures before enabling sewing. The production
code contains no fake native implementation; test recorders stay in the tests.

Sources read for contracts:
- repository `src/marvd_mcp/data/official_api_manifest.json`
- <https://developer.marvelousdesigner.com/list.html> (three overloads, direction,
  return conflict, point type definitions)
- <https://developer.marvelousdesigner.com/scenario.html> (straight point tuples)
- work package WP10, 05_DOMAIN_WORKFLOWS, AC-065 through AC-069.

## Production tool payload and native getter observer (follow-up)

The tuple-tagged native point wire is unchanged. The lead's shared contract/type
and result codec fixes remain authoritative; no shared files were edited here.

`workflows.recipes.recipe_from_payload(payload, tolerance=...) -> Recipe` is the
strict tool converter. `RecipeRunner.run_payload(payload, timeout_per_call=120)`
uses that converter, then the normal production runner. Example tool JSON:

```json
{
  "schema_version": 1,
  "id": "two-panels",
  "patterns": [
    {"id": "front", "name": "Front", "outline": {
      "unit": "mm", "closed": true,
      "points": [[0,0], [100,0], [100,150], [0,150]]
    }},
    {"id": "back", "name": "Back", "outline": {
      "unit": "mm", "closed": true,
      "points": [[200,0], [300,0], [300,150], [200,150]]
    }}
  ],
  "seams": [{
    "id": "join",
    "first": {"pattern_id": "front", "edge_id": "edge:0", "reverse": false},
    "second": {"pattern_id": "back", "edge_id": "edge:0", "reverse": true},
    "policy": {"intent": "match", "max_mismatch_ratio": 0.03, "duplicate_policy": "reject"}
  }]
}
```

The payload accepts no unknown fields. Native handles/indices, approval/instance,
parser/source claims, runtime fingerprints and native-unit bindings are rejected.
`seams` and each pattern's `internal_shapes` are optional. Internal shapes use
`{"id":"dart","contour":{...}}`; targets optionally include `shape_id` (default
outline). Point contours generate semantic `edge:0`, `edge:1`, etc. Alternatively
provide `segments` instead of `points`, with objects containing `id`, `start:[x,y]`,
`end:[x,y]`, and optional `controls:[[x,y],...]` (one quadratic/two cubic). Curves
remain curves. `closed`, physical `unit` and each seam endpoint's `reverse` are
explicit. Shared JSON size/depth/type limits and bounded pattern/shape/seam counts
apply. No bool-to-number coercion or automatic unit inference occurs.

`geometry.observation.NativeTopologyObserver` supplies the actual production
session-call side of the host observer interface:

```python
observer = NativeTopologyObserver(
    session, parser=installed_version_specific_parser,
    parser_id=installed_parser_id,
    runtime_fingerprint=verified_runtime_fingerprint,
    native_unit=verified_native_unit, timeout=30,
)
runner = RecipeRunner(
    session, native_unit=verified_native_unit,
    observe_pattern=observer.observe_pattern,
    observe_seams=observer.observe_seams,
    sewing_contract=installed_sewing_contract,
)
result = runner.run_payload(tool_payload)
```

`observer.observe_pattern(session, snapshot, index)` calls the documented
`pattern_api.GetPatternInformation(index)` through common `session.call`.
`observer.observe_seams(session, snapshot)` calls `GetAllStitchProperty()` through
the same port. Both require a responded successful read-only native receipt,
use the actual request UUID as observation ID, and stamp the exact stored session
as trusted source. Session/instance/document/epoch and installed runtime fingerprint
are checked around reading/parsing. A synthetic caller `source` field cannot
construct these observations through the tool converter.

The injected `NativeTopologyParser` protocol has:

```python
parse_pattern(raw, *, pattern_index: int, context: ObservationContext) -> ParsedPatternTopology
parse_seams(raw, *, context: ObservationContext) -> ParsedSeamRelations
```

`ObservationContext` carries instance_key/document_id/topology_epoch/
runtime_fingerprint/native_unit. Parser outputs are
`ParsedPatternTopology(pattern_index, name, paths, complete)` and
`ParsedSeamRelations(seams, complete)` using the typed path/edge/seam models above.
The installed parser handles the actual observed native format and conversion to
mm; it must report incomplete if relation endpoints/directions or edge geometry
are absent. Missing methods/parser, runtime mismatch and incomplete data are hard
blockers. GetAllStitchProperty's existence alone does not prove it exposes all
required relations. No default JSON parser or fabricated topology field map is
provided: the native layout still requires a host fixture before installing a
parser. Parser selection/identity is installer-owned, never a tool payload field.
