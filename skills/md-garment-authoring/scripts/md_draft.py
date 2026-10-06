"""MarvD MCP client + MD-side drafting operations for scripted garments.

Geometry (Panel, cuts, splits, offline seam checks) lives in md_geom.py; this module talks
to MD. Bulk operations run as ONE md_api_batch dispatch each (hundreds of native calls per
round trip); against an older server/plugin they fall back to one call per round trip.

    from md_draft import run, place, sew_all, build_fabrics, verify_seams, seam_coverage
    from md_geom import check_seams, check_openings

    async def main(md):
        check_seams(seams); check_openings(panels, seams, OPENINGS)    # offline, before MD
        fabs = await build_fabrics(md, FABRICS, 'Jacket')               # 1 batch
        await place(md, panels, fabs)                                  # 1 batch (+1 catalog read)
        await sew_all(md, seams)                                       # 1 batch
        await verify_seams(md, seams)                                  # 1 batch (MD's own lengths)
        await seam_coverage(md, panels)                                # 1 batch
        await md.drape(120)
        await md.save('stage_jacket.zprj')
    run(main)

Environment overrides: MARVD_MCP_REPO (default D:/MarvD-mcp), MARVD_MCP_STATE,
MD_FABRIC_DIR (preset folder), MD_WORK_DIR (project folder: trusted for saves/exports).
"""

import asyncio
import json
import os
import sys
from pathlib import Path

from md_geom import (  # noqa: F401  (re-export)
    Panel,
    check_openings,
    check_seams,
    mirrored,
    open_edges,
)

REPO = Path(os.environ.get('MARVD_MCP_REPO', 'D:/MarvD-mcp'))
STATE = os.environ.get(
    'MARVD_MCP_STATE', str(Path(os.environ.get('LOCALAPPDATA', '')) / 'MarvD/MCP/v2')
)
FAB = Path(
    os.environ.get('MD_FABRIC_DIR', 'C:/Users/Public/Documents/MarvelousDesigner/New Assets/Fabric')
)
WORK = Path(os.environ.get('MD_WORK_DIR', Path.cwd())).resolve()
OBJ_OPTION = {
    '$type': 'ImportExportOption',
    'fields': {
        'bExportGarment': True,
        'bExportAvatar': True,
        'bThin': True,
        'bSingleObject': False,
        'scale': 0.001,
        'axisX': 0,
        'axisY': 1,
        'axisZ': 2,
    },
}


# ---------------------------------------------------------------- batches
class Batch:
    """Collect native API calls for one md_api_batch dispatch.

    add() returns a {'$ref': id} placeholder that later calls may use as an argument, e.g.
    the index returned by CreatePatternWithPoints. Results come back keyed by id.
    """

    def __init__(self):
        self.calls = []

    def add(self, module, function, *args, id=None, expect=None):
        cid = str(id) if id is not None else f'c{len(self.calls)}'
        call = {'id': cid, 'module': module, 'function': function, 'args': list(args)}
        if expect is not None:
            call['expect'] = expect
        self.calls.append(call)
        return {'$ref': cid}

    def __len__(self):
        return len(self.calls)


def _resolve(value, values):
    if isinstance(value, list):
        return [_resolve(v, values) for v in value]
    if isinstance(value, dict):
        if '$ref' in value and set(value) <= {'$ref', 'key'}:
            out = values[value['$ref']]
            return out[value['key']] if 'key' in value else out
        return {k: _resolve(v, values) for k, v in value.items()}
    return value


def _expect_ok(expect, value):
    if isinstance(expect, dict):
        if 'not' in expect:
            return value != expect['not']
        if 'type' in expect:
            kinds = {'int': int, 'str': str, 'bool': bool, 'list': (list, tuple), 'dict': dict,
                     'float': (int, float)}
            return isinstance(value, kinds[expect['type']]) and not (
                expect['type'] == 'int' and isinstance(value, bool))
        if 'min' in expect:
            return isinstance(value, (int, float)) and value >= expect['min']
    return value == expect


class MD:
    """Thin wrapper over the MarvD MCP tools with confirmation handling and job polling."""

    def __init__(self, session, pid):
        self.s, self.pid = session, pid
        self.batch_supported = None  # unknown until the first batch

    async def _tool(self, tool, args, confirm):
        r = await self.s.call_tool(tool, args)
        v = r.structuredContent or json.loads(r.content[0].text)
        if v.get('status') == 'input_required' and confirm:
            r = await self.s.call_tool(
                tool, {**args, 'confirmation_token': v['confirmation_token']}
            )
            v = r.structuredContent or json.loads(r.content[0].text)
        if r.isError or v.get('status') not in ('ok', 'working', None):
            raise RuntimeError(json.dumps(v, ensure_ascii=False)[:1500])
        return v

    async def api(self, mod, fn, *a, timeout=120, confirm=False):
        args = dict(
            module=mod, function=fn, args=list(a), pid=self.pid, timeout=timeout, checkpoint=False
        )
        return (await self._tool('md_api_invoke', args, confirm))['result']

    async def api_confirm(self, mod, fn, *a, timeout=300):
        """api() that answers the one-time confirmation (imports, exports, deletes)."""
        return await self.api(mod, fn, *a, timeout=timeout, confirm=True)

    async def batch(self, batch, confirm=True, timeout=600, stop_on_error=True):
        """Run a Batch (or a list of call dicts) in one dispatch -> {call id: return value}.

        Raises RuntimeError naming the failing call. Falls back to one round trip per call when
        the server or the MD plugin predates md_api_batch (restart MD after updating MarvD).
        """
        calls = batch.calls if isinstance(batch, Batch) else list(batch)
        if not calls:
            return {}
        if self.batch_supported is not False:
            args = dict(calls=calls, pid=self.pid, timeout=timeout, stop_on_error=stop_on_error,
                        return_values='all')
            try:
                v = await self._tool('md_api_batch', args, confirm)
                self.batch_supported = True
                return {r['id']: r.get('value') for r in v['result']['results']}
            except RuntimeError as error:
                text = str(error)
                unsupported = ('Unknown workflow' in text or 'Unknown tool' in text
                               or 'md_api_batch' in text and 'not found' in text)
                if not unsupported:
                    raise
                self.batch_supported = False
                print('BATCH unsupported by this MD session; falling back to single calls',
                      flush=True)
        values = {}
        for i, call in enumerate(calls):
            args = _resolve(call.get('args', []), values)
            try:
                value = await self.api(call['module'], call['function'], *args, confirm=confirm,
                                       timeout=min(timeout, 300))
            except RuntimeError:
                if stop_on_error:
                    raise
                continue
            if 'expect' in call and not _expect_ok(call['expect'], value):
                raise RuntimeError(f'call {i} {call["module"]}.{call["function"]} returned {value!r}, '
                                   f'expected {call["expect"]!r}')
            values[call['id']] = value
        return values

    async def workflow(self, name, confirm=False, checkpoint=False, **arguments):
        """Run a workflow. checkpoint=False skips the server's automatic safety save before
        open/new/delete/arrange/trim workflows: the skill keeps explicit stage checkpoints."""
        args = dict(workflow=name, pid=self.pid, timeout=300, checkpoint=checkpoint)
        if arguments:
            args['arguments'] = arguments
        return (await self._tool('md_workflow_execute', args, confirm))['result']

    async def patterns(self):
        return {r['name']: r['index'] for r in await self.workflow('list_patterns')}

    async def save(self, path):
        path = Path(path).resolve()
        await self.workflow(
            'save_project', confirm=path.is_relative_to(WORK), path=str(path), thumbnail=True
        )
        print('SAVED', path, flush=True)

    async def open(self, path):
        await self.workflow('open_project', confirm=True, path=str(Path(path).resolve()))
        print('OPENED', path, flush=True)

    async def bounds(self, prefix):
        """Per-pattern 3D AABB (mm) of patterns whose name starts with prefix."""
        return (await self.workflow('pattern_bounds_3d', name_prefix=prefix))['patterns']

    async def export_obj(self, path, garment=True, avatar=True):
        opt = json.loads(json.dumps(OBJ_OPTION))
        opt['fields'].update(bExportGarment=garment, bExportAvatar=avatar)
        return await self.api(
            'export_api', 'ExportOBJW', str(Path(path).resolve()), opt, confirm=True, timeout=300
        )

    async def drape(self, steps, quiet=False):
        res = await self._tool(
            'md_simulation_run',
            dict(steps=steps, chunk_steps=10, pid=self.pid, timeout_per_chunk=120),
            False,
        )
        job, version = res['job']['id'], None
        loop = asyncio.get_running_loop()
        since = loop.time()
        while True:
            args = {'job_id': job, 'wait_ms': 20000}
            if version:
                args['after_version'] = version
            st = (await self.s.call_tool('md_job_get', args)).structuredContent
            version = st.get('version', version)
            if st['status'] == 'queued' and loop.time() - since > 120:
                raise RuntimeError(f'simulation job {job} never left the queue')
            if st['status'] in ('completed', 'interrupted'):
                # the dispatcher refreshes the viewport after every solver chunk
                if st['status'] == 'interrupted':
                    print(
                        'DRAPE INTERRUPTED after',
                        (st.get('result') or {}).get('completed_steps'),
                        flush=True,
                    )
                elif not quiet:
                    print('DRAPED', steps, flush=True)
                return st['status']
            if st['status'] not in ('queued', 'running', 'cancel_requested'):
                raise RuntimeError(json.dumps(st, ensure_ascii=False)[:1500])


def run(main):
    """Open an MCP session against the single running MD instance and run `await main(md)`.

    The spawned server trusts MD_WORK_DIR for outputs (MARVD_MCP_TRUSTED_ROOTS), so saves and
    exports inside the project folder need no confirmation round trip.
    """
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    sys.path.insert(0, str(REPO / 'src'))
    from marvd_mcp.process import select_instance

    async def wrapper():
        pid = select_instance(None)['pid']
        trusted = os.pathsep.join(filter(None, [os.environ.get('MARVD_MCP_TRUSTED_ROOTS'), str(WORK)]))
        params = StdioServerParameters(
            command=str(REPO / '.venv' / 'Scripts' / 'python.exe'),
            args=['-m', 'marvd_mcp', '--runtime', 'authoring'],
            cwd=str(REPO),
            env={**os.environ, 'MARVD_MCP_STATE': STATE, 'PYTHONPATH': str(REPO / 'src'),
                 'MARVD_MCP_TRUSTED_ROOTS': trusted},
        )
        async with stdio_client(params) as (r, w), ClientSession(r, w) as s:
            await s.initialize()
            await main(MD(s, pid))

    sys.stdout.reconfigure(encoding='utf-8')
    asyncio.run(wrapper())


# ---------------------------------------------------------------- creation
async def fabric_physics(md, source, set=None, scale=None, load=None, fabric_index=None):  # noqa: A002
    """Read (no set/scale) or edit a .zfab's physics through md_fabric_physics (local file edit).

    Returns the tool result: fields before/after and the written target path. load='add' adds
    the edited copy to MD, load='replace' swaps it into fabric_index in place.
    """
    args = {'source_path': str(source)}
    for k, v in (('set', set), ('scale', scale), ('load', load), ('fabric_index', fabric_index)):
        if v is not None:
            args[k] = v
    if load:
        args['pid'] = md.pid
    return (await md._tool('md_fabric_physics', args, True))['result']


async def build_fabrics(md, specs, tag):
    """specs: {key: (preset_file_or_path, '#rrggbb'[, image][, physics])} -> {key: index} (1 batch).

    physics: {'set': {field: value}, 'scale': {...}} edits a copy of the preset BEFORE it is
    added (materials first: never drape soft and stiffen later). Fields: bending_weft/warp/
    bias, stretch_weft/warp, shear, buckling_ratio, buckling_stiffness, thickness_mm,
    density_gsm, friction, internal_damping; scale also takes 'bending' / 'stretch'.
    """
    from PIL import Image

    tex = WORK / 'textures'
    tex.mkdir(exist_ok=True)
    b = Batch()
    for key, (preset, color, *extra) in specs.items():
        path = preset if Path(preset).is_absolute() else FAB / preset
        if not Path(path).exists():
            raise FileNotFoundError(path)  # AddFabric silently returns 0 on a bad path
        physics = next((x for x in extra if isinstance(x, dict)), None)
        rest = [x for x in extra if not isinstance(x, dict)]
        if physics:
            edited = await fabric_physics(md, path, set=physics.get('set'), scale=physics.get('scale'))
            path = edited['target']
            print(f'FABRIC {tag} {key}: physics', {k: round(v, 4) for k, v in edited['after'].items()
                                                  if k in ('bending_warp', 'buckling_ratio', 'thickness_mm')},
                  flush=True)
        image = rest[0] if rest else None
        if image is None:
            image = tex / f'{tag}_{key}.png'
            Image.new('RGB', (16, 16), color).save(image)
        ref = b.add('fabric_api', 'AddFabric', str(path), id=f'fab:{key}', expect={'type': 'int'})
        b.add('fabric_api', 'SetFabricNameW', ref, f'{tag} {key}')
        b.add('fabric_api', 'SetBaseTextureMapImageGivenFilePathW', str(image), ref)
        b.add('fabric_api', 'SetFabricPBRMaterialBaseColor', ref, 0, 1.0, 1.0, 1.0, 1.0)
        b.add('fabric_api', 'SetUseSameMaterialAsFront', ref, 1, True)
    values = await md.batch(b)
    return {key: values[f'fab:{key}'] for key in specs}


def layout(panels, origin=(0, 0), row_width=2600):
    """2D window positions in rows (sets p.offset)."""
    ox, oy, rowh = origin[0], origin[1], 0
    for p in panels:
        x0, y0, x1, y1 = p.bounds()
        if ox - origin[0] + (x1 - x0) > row_width:
            ox, oy, rowh = origin[0], oy - rowh - 120, 0
        p.offset = (ox - x0, oy - y1)
        ox += (x1 - x0) + 90
        rowh = max(rowh, y1 - y0)


async def place(md, panels, fabrics, origin=(0, 0), row_width=2600):
    """Create panels (outline, name, internal shapes), assign fabric, particle distance, layer,
    collision thickness, shrinkage and arrangement: one catalog read + one batch."""
    catalog = {r['ArrangementName']: r for r in await md.api('pattern_api', 'GetArrangementList')}
    layout(panels, origin, row_width)
    b = Batch()
    for k, p in enumerate(panels):
        dx, dy = p.offset
        ref = b.add('pattern_api', 'CreatePatternWithPoints', p.vertices(dx, dy), id=f'p{k}',
                    expect={'type': 'int'})
        b.add('pattern_api', 'SetPatternPieceName', ref, p.name)
        for cid, pts, closed in p.internals:
            b.add('pattern_api', 'CreateInternalShapeWithPoints', ref,
                  [[q[0] + dx, q[1] + dy, 0] for q in pts], closed, id=f'p{k}:{cid}')
        _prop_calls(b, p, ref, fabrics, catalog)
    values = await md.batch(b)
    for k, p in enumerate(panels):
        p.index = values[f'p{k}']
        for cid, _pts, _closed in p.internals:
            p.child[cid] = values[f'p{k}:{cid}']


def _prop_calls(b, p, target, fabrics, catalog):
    b.add('fabric_api', 'AssignFabricToPattern', fabrics[p.fabric], target, 2, expect=True)
    b.add('pattern_api', 'SetParticleDistanceOfPattern', target, float(p.particle))
    if p.layer:
        b.add('pattern_api', 'SetPatternLayer', target, p.layer)
    if 'collision' in p.extra:
        b.add('pattern_api', 'SetAddlThicknessCollision', target, float(p.extra['collision']))
    if 'shrink' in p.extra:
        w, h = p.extra['shrink']
        b.add('pattern_api', 'SetWidthShrinkagePercentage', target, float(w))
        b.add('pattern_api', 'SetHeightShrinkagePercentage', target, float(h))
    # extra['elastic'] = {edge_name or '*': ratio% | (ratio%, strength)}. Ratio is % of the
    # current length (80 = MD's default gather, 100 = non-stretch tape for armholes/necklines);
    # strength default 10. Same outline line index as sewing; MD has no getter, so check the drape.
    for edge, spec in p.extra.get('elastic', {}).items():
        ratio, strength = (spec, None) if isinstance(spec, (int, float)) else (list(spec) + [None])[:2]
        line = -1 if edge == '*' else p.line(edge)
        b.add('pattern_api', 'SetPatternPieceElastic', target, line, True)
        b.add('pattern_api', 'SetPatternPieceElasticStrengthRatio', target, line, int(ratio))
        if strength is not None:
            b.add('pattern_api', 'SetPatternPieceElasticStrength', target, line, float(strength))
    if p.extra.get('strengthen'):
        b.add('pattern_api', 'SetPatternStrengthen', target, True)  # stage 'unstrengthen:' later
    if p.arrange:
        _arrange_calls(b, p, target, catalog)


def _arrange_calls(b, p, target, catalog):
    """Arrangement; the position only takes effect after a shape-style toggle (measured), and
    that toggle also leaves the requested style set, so no separate style call is needed."""
    point, pos, shape, orient = (list(p.arrange) + [None, None])[:4]
    shape = shape or 'Curved'
    c = catalog[point]
    b.add('pattern_api', 'SetArrangement', target, int(c['ArrangementIndex']))
    if orient is not None:
        b.add('pattern_api', 'SetArrangementOrientation', target, int(orient))
    native = [
        int(c[k]) if v is None else int(round(v))
        for k, v in zip(('ArrangementOffsetX', 'ArrangementOffsetY', 'ArrangementOffsetZ'), pos)
    ]
    b.add('pattern_api', 'SetArrangementPosition', target, *native)
    b.add('pattern_api', 'SetArrangementShapeStyle', target, 'Flat' if shape == 'Curved' else 'Curved')
    b.add('pattern_api', 'SetArrangementShapeStyle', target, shape)


async def apply_props(md, panels, fabrics, catalog=None):
    """Re-apply fabric/particle/layer/collision/shrink/arrangement to existing panels (1 batch)."""
    if catalog is None:
        catalog = {r['ArrangementName']: r for r in await md.api('pattern_api', 'GetArrangementList')}
    b = Batch()
    for p in (panels if isinstance(panels, (list, tuple)) else [panels]):
        _prop_calls(b, p, p.index, fabrics, catalog)
    await md.batch(b)


async def arrange(md, p, catalog):
    b = Batch()
    _arrange_calls(b, p, p.index, catalog)
    await md.batch(b)


async def layer_clone(md, p, dx=0.0, dy=0.0, under=False):
    """Layer Clone one panel (lining, puffer inner shell, double-layer collars) in one batch.

    MD's LayerClonePatternPieceMove(idx, dx, dy, under) returns None, so the new index is read
    as the pattern count before the call; the count must grow by exactly one and the name at
    that index is returned for the caller to check before renaming or sewing it. `under` puts
    the clone on the inner side (API parameter _bUnder; verify on the first use).
    """
    b = Batch()
    b.add('pattern_api', 'GetPatternCount', id='n0', expect={'type': 'int'})
    b.add('pattern_api', 'LayerClonePatternPieceMove', p.index, float(dx), float(dy), bool(under))
    b.add('pattern_api', 'GetPatternCount', id='n1', expect={'type': 'int'})
    b.add('pattern_api', 'GetPatternPieceName', {'$ref': 'n0'}, id='name')
    v = await md.batch(b)
    if v['n1'] != v['n0'] + 1:
        raise RuntimeError(f'layer clone of {p.name}: pattern count {v["n0"]} -> {v["n1"]}')
    return {'index': v['n0'], 'name': v['name']}


def body_azimuth(point, x):
    """Measured (MD 2026.1, FV2.1 Mia): where X puts a piece on the body cylinder, in degrees
    from centre front, + = wearer's LEFT. `_L` points and the front points run +3.6 deg per
    X unit from 50; `Body_Back_Center_*` and every `_R` point run the other way."""
    sign = (
        -1 if (point.endswith('_R') or 'Back_Center' in point or point == 'Body_Back_Waist') else 1
    )
    return sign * 3.6 * (x - 50)


def body_x(point, azimuth):
    """Inverse of body_azimuth: the X that puts a piece at `azimuth` deg (+ = wearer's left)."""
    sign = (
        -1 if (point.endswith('_R') or 'Back_Center' in point or point == 'Body_Back_Waist') else 1
    )
    return 50 + sign * azimuth / 3.6


def mirror_arrange(a):
    """Arrangement for the mirrored (other-side) copy of a piece.

    Body points with an explicit X: same point, X -> 100 - X (negates the azimuth in either
    convention). Body points at their default X: swap _L/_R (their defaults are mirrored).
    Limb plates (arm, wrist, leg): swap _L/_R and keep X — the R plate wraps the mirrored draft.
    """
    if not a:
        return a
    point, pos, *rest = a
    swap = point.replace('_L', '_TMP').replace('_R', '_L').replace('_TMP', '_R')
    if point.startswith('Body_') and pos and pos[0] is not None:
        return (point, [100 - pos[0]] + list(pos[1:]), *rest)
    return (swap, pos, *rest)


def _ref(p, e):
    return (p.child[e[1]], e[2]) if isinstance(e, tuple) else (None, p.line(e))


def seam_args(a, ea, b, eb, reverse=True):
    """AddSeamlinePairGroup arguments for edge ea of a and edge eb of b (internal: ('int', id, seg)).

    Directions are about ENDPOINTS: reverse=True pairs a.start with b.end (the usual case for
    two CCW pieces lying side by side), reverse=False pairs a.start with b.start (e.g. a sleeve
    cap and an armhole both drafted from the underarm upward). Mirroring a piece reverses its
    edges, so flip `reverse` when exactly one side is a mirrored copy.
    """
    ca, la = _ref(a, ea)
    cb, lb = _ref(b, eb)
    if ca is None and cb is None:
        return [a.index, la, b.index, lb, True, not reverse]
    if ca is None:
        return [a.index, la, b.index, cb, lb, True, not reverse]
    if cb is None:
        return [b.index, lb, a.index, ca, la, not reverse, True]
    return [a.index, ca, la, b.index, cb, lb, True, not reverse]


async def sew(md, a, ea, b, eb, reverse=True):
    """Sew one seam (prefer sew_all for a garment)."""
    if await md.api('pattern_api', 'AddSeamlinePairGroup', *seam_args(a, ea, b, eb, reverse)) is not True:
        raise RuntimeError(f'sew failed {a.name}:{ea} -> {b.name}:{eb}')


async def sew_all(md, seams):
    """Sew every (a, ea, b, eb[, reverse]) seam in one batch; each must return True."""
    b = Batch()
    for k, (a, ea, pb, eb, *rest) in enumerate(seams):
        b.add('pattern_api', 'AddSeamlinePairGroup',
              *seam_args(a, ea, pb, eb, rest[0] if rest else True), id=f's{k}', expect=True)
    try:
        await md.batch(b)
    except RuntimeError as error:
        raise RuntimeError(f'sewing failed: {error}') from None


# ---------------------------------------------------------------- verification in MD
def _length_call(b, p, e, cid):
    c, line = _ref(p, e)
    if c is None:
        return b.add('pattern_api', 'GetLineLength', p.index, line, id=cid)
    return b.add('pattern_api', 'GetLineLength', p.index, c, line, id=cid)


async def md_length(md, p, e):
    b = Batch()
    _length_call(b, p, e, 'len')
    return (await md.batch(b))['len']


async def verify_seams(md, seams, tol=0.02, allow=(), quiet=False):
    """Compare MD's own line lengths for every seam pair (catches drafting/curve-type errors)."""
    allowed = {(n, str(e)) for n, e in allow}
    b = Batch()
    pairs = []
    for k, (a, ea, pb, eb, *_) in enumerate(seams):
        if isinstance(ea, list) or isinstance(eb, list):
            continue
        _length_call(b, a, ea, f'a{k}')
        _length_call(b, pb, eb, f'b{k}')
        pairs.append((k, a, ea, pb, eb))
    values = await md.batch(b)
    bad = []
    for k, a, ea, pb, eb in pairs:
        la, lb = values[f'a{k}'], values[f'b{k}']
        if {(a.name, str(ea)), (pb.name, str(eb))} & allowed:
            continue
        if abs(la - lb) / max(la, lb) > tol:
            bad.append(f'{a.name}:{ea} {la:.1f} vs {pb.name}:{eb} {lb:.1f}')
    if not quiet:
        print('SEAMS VERIFIED', len(pairs), 'mismatched', len(bad), flush=True)
    if bad:
        raise RuntimeError('MD seam length mismatch:\n  ' + '\n  '.join(bad))


async def seam_coverage(md, panels):
    """Every panel must belong to at least one seam group (an unsewn piece falls off)."""
    b = Batch()
    for k, p in enumerate(panels):
        b.add('pattern_api', 'GetSeamlinePairGroupListInPattern', p.index, id=f'g{k}')
    values = await md.batch(b)
    loose = [p.name for k, p in enumerate(panels) if not values[f'g{k}']]
    if loose:
        raise RuntimeError(f'unsewn pieces: {loose}')


SCENE_FIELDS = {  # field -> (module, function); each read is one call inside one batch
    'particle': ('pattern_api', 'GetParticleDistanceOfPattern'),
    'layer': ('pattern_api', 'GetPatternLayer'),
    'collision': ('pattern_api', 'GetAddlThicknessCollisionValue'),
    'shrinkage': ('pattern_api', 'GetShrinkagePercentage'),
    'solidify': ('pattern_api', 'IsPatternPieceSolidify'),
    'fabric': ('pattern_api', 'GetPatternPieceFabricIndex'),
    'seam_groups': ('pattern_api', 'GetSeamlinePairGroupListInPattern'),
}


async def scene_report(md, prefix=''):
    """Per-pattern settings in one batch: {name: {index, particle, layer, collision, shrinkage,
    solidify, fabric, seam_groups}} for patterns whose name starts with prefix.
    (Freeze/strengthen have no getters in MD's API.)"""
    names = {n: i for n, i in (await md.patterns()).items() if n.startswith(prefix)}
    b = Batch()
    for name, i in names.items():
        for field, (module, function) in SCENE_FIELDS.items():
            b.add(module, function, i, id=f'{i}:{field}')
    values = await md.batch(b, stop_on_error=False)
    return {name: {'index': i, **{f: values.get(f'{i}:{f}') for f in SCENE_FIELDS}}
            for name, i in names.items()}


BLENDER = os.environ.get('BLENDER', r'C:\Program Files\Blender Foundation\Blender 4.5\blender.exe')
HERE = Path(__file__).resolve().parent


async def qa(md, tag, prefixes=None, render=True, out_dir=None):
    """Export the scene and run qa_mesh.py in Blender. Returns {pattern: metrics} for `prefixes`.

    Prints one line per pattern plus every open boundary chain, the input for deciding what
    to fix (see SKILL.md 'Reading the QA report').
    """
    import subprocess

    out_dir = Path(out_dir or WORK / 'qa').resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    obj = out_dir / f'{tag}.obj'
    await md.export_obj(obj)
    names = list((await md.patterns()).keys())
    names_path = out_dir / f'{tag}_patterns.json'
    names_path.write_text(json.dumps(names), encoding='utf-8')
    cmd = [
        BLENDER,
        '-b',
        '--python-exit-code',
        '1',
        '-P',
        str(HERE / 'qa_mesh.py'),
        '--',
        str(obj),
        str(names_path),
        str(out_dir / tag),
    ]
    if render:
        cmd.append('render')
    done = subprocess.run(cmd, capture_output=True, text=True, errors='replace')
    if done.returncode:
        raise RuntimeError('qa_mesh failed:\n' + done.stdout[-3000:] + done.stderr[-2000:])
    report = json.loads((out_dir / f'{tag}_qa.json').read_text(encoding='utf-8'))
    if prefixes:
        report = {k: v for k, v in report.items() if k.startswith(tuple(prefixes))}
    print_qa(report)
    return report


def print_qa(report):
    print(
        f'{"pattern":42s} {"str50":>6s} {"str95":>6s} {"str%":>5s} {"cmp%":>5s} {"pen%":>5s} '
        f'{"gap50":>6s} {"gap90":>6s} {"wrk":>5s} {"back%":>5s}',
        flush=True,
    )
    for name, m in sorted(report.items()):
        print(
            f'{name[:42]:42s} {m["stretch_p50"]:6.3f} {m["stretch_p95"]:6.3f} {m["stretched_pct"]:5.1f} '
            f'{m["compressed_pct"]:5.1f} {m["penetration_pct"]:5.1f} {m["gap_p50_mm"]:6.1f} {m["gap_p90_mm"]:6.1f} '
            f'{m["wrinkle_deg"]:5.1f} {m["backface_pct"] if m["backface_pct"] is not None else "-":>5}',
            flush=True,
        )
        for c in m['open_chains']:
            print(
                f'    open {c["length_mm"]:5d} mm at {c["center_m"]} nearest other {c["near_mm"]} mm',
                flush=True,
            )


# ---------------------------------------------------------------- scene settings
async def avatar_settings(
    md, skin_offset=None, static_friction=None, kinetic_friction=None, avatar=0
):
    props = {}
    if skin_offset is not None:
        props['SkinOffsetMM'] = f'{skin_offset:.3f}'
    if static_friction is not None:
        props['StaticFriction'] = f'{static_friction:.3f}'
    if kinetic_friction is not None:
        props['KineticFriction'] = f'{kinetic_friction:.3f}'
    if props:
        await md.api('utility_api', 'SetAvatarProperties', avatar, props)
    return await md.api('utility_api', 'GetAvatarProperties', avatar)


QUALITY = {'normal': 0, 'animation': 1, 'fitting': 2, 'gpu': 3}


async def simulation_quality(md, quality='normal', gpu=False):
    await md.api('utility_api', 'SetSimulationQuality', QUALITY[quality], 1 if gpu else 0)
    return await md.api('utility_api', 'GetSimulationQuality')


async def refine(md, panels, schedule=((15, 40), (10, 40), (8, 60)), floor=None):
    """Lower particle distance step by step, settling after each step.

    panels: pattern indices or Panel objects. floor: {index: min_pd} keeps small parts finer
    (never coarser than their own setting).
    """
    idx = [p.index if hasattr(p, 'index') else p for p in panels]
    for pd, steps in schedule:
        b = Batch()
        for i in idx:
            b.add('pattern_api', 'GetParticleDistanceOfPattern', i, id=f'pd{i}')
        current = await md.batch(b)
        b = Batch()
        for i in idx:
            target = min(pd, (floor or {}).get(i, pd))
            if current[f'pd{i}'] > target:
                b.add('pattern_api', 'SetParticleDistanceOfPattern', i, float(target))
        await md.batch(b)
        await md.drape(steps, quiet=True)
        print('REFINED pd', pd, flush=True)


# ---------------------------------------------------------------- pattern JSON (fold data)
async def set_folds(md, panels, folds, fabrics, path=None):
    """Set fold angle/strength through ExportPatternJSON -> edit -> ImportPatternJSON.

    folds: [(panel, ('int', cid) | edge_name, angle_deg, strength_0_20)]. 180 = flat, toward 0
    folds to the front, toward 360 to the back. ImportPatternJSON REPLACES THE SCENE'S
    PATTERNS AND RESETS THEIR 3D STATE, so call this right after place()+sew() and before any
    drape; it re-applies fabric, particle distance and arrangement for `panels` afterwards.
    """
    path = Path(path or WORK / 'pattern_folds.json').resolve()
    if await md.api('pattern_api', 'ExportPatternJSON', str(path), confirm=True) is not True:
        raise RuntimeError('ExportPatternJSON failed')
    doc = json.loads(path.read_text(encoding='utf-8'))
    by_name = {p['Name']: p for p in doc['PatternList']}
    for panel, target, angle, strength in folds:
        pj = by_name[panel.name]
        if isinstance(target, tuple):
            cid = target[1]
            pts = next(pts for c, pts, _ in panel.internals if c == cid)
            want = [(x + panel.offset[0], y + panel.offset[1]) for x, y in pts]
            best = min(
                (e for e in pj['InternalLineList'] if e.get('ShapeType') == 1),
                key=lambda e: _geom_distance(e, want),
            )
            best['FoldData'].update(iAngle=int(angle), iStrength=int(strength))
        else:
            line_id = pj['ShapeInfo']['LineList'][panel.line(target)]['ID']
            hits = [
                g
                for g in doc['SeamLinePairGroupList']
                if any(
                    (q['First']['ShapeID'], q['First']['LineID']) == (pj['ID'], line_id)
                    or (q['Second']['ShapeID'], q['Second']['LineID']) == (pj['ID'], line_id)
                    for q in g['PairList']
                )
            ]
            if not hits:
                raise ValueError(f'no seam on {panel.name}:{target}')
            for g in hits:
                g['FoldData'].update(iAngle=int(angle), iStrength=int(strength))
    edited = path.with_name(path.stem + '_edited.json')
    edited.write_text(json.dumps(doc), encoding='utf-8')
    if await md.api('pattern_api', 'ImportPatternJSON', str(edited), confirm=True) is not True:
        raise RuntimeError('ImportPatternJSON failed')
    names = await md.patterns()
    for p in panels:
        p.index = names[p.name]
    await apply_props(md, panels, fabrics)
    print('FOLDS SET', len(folds), flush=True)


def _geom_distance(entry, want):
    pts = [
        (q['Position']['x'], q['Position']['y'])
        for line in entry['LineList']
        for q in line['PointList']
    ]
    return sum(min((px - wx) ** 2 + (py - wy) ** 2 for px, py in pts) for wx, wy in want)
