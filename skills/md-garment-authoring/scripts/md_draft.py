"""Reusable MarvD MCP client + pattern drafting helpers for scripted MD garments.

Copy this file next to your garment scripts (or put its folder on PYTHONPATH):

    from md_draft import run, Panel, place, sew, mirrored, build_fabrics, check_seams

    async def main(md):
        fabs = await build_fabrics(md, {'shell': ('V2_Woven_Twill_1.zfab', '#1d1d21')}, 'Jacket')
        await place(md, panels, fabs)
        check_seams(seams)                 # refuse mismatched lengths before sewing
        for a, ea, b, eb in seams:
            await sew(md, a, ea, b, eb)
        await md.drape(60)
        await md.save(Path('stage_jacket.zprj'))
    run(main)

Panels are drafted in millimetres as ordered, counter-clockwise named edges. Each edge is
(name, 'line'|'curve', [start, *controls]); curve controls are sent as MD Bezier control
points (type 2), so every named edge becomes exactly one MD outline line and sewing can
address it by index.

Environment overrides: MARVD_MCP_REPO (default D:/MarvD-mcp), MARVD_MCP_STATE,
MD_FABRIC_DIR (preset folder), MD_WORK_DIR (paths auto-confirmed for save/export).
"""
import asyncio
import json
import math
import os
import sys
from pathlib import Path

REPO = Path(os.environ.get('MARVD_MCP_REPO', 'D:/MarvD-mcp'))
STATE = os.environ.get('MARVD_MCP_STATE', str(Path(os.environ.get('LOCALAPPDATA', '')) / 'MarvD/MCP/v2'))
FAB = Path(os.environ.get('MD_FABRIC_DIR', 'C:/Users/Public/Documents/MarvelousDesigner/New Assets/Fabric'))
WORK = Path(os.environ.get('MD_WORK_DIR', Path.cwd())).resolve()
CURVE = 2  # MD Bezier control point type


class MD:
    """Thin wrapper over the MarvD MCP tools with confirmation handling and job polling."""

    def __init__(self, session, pid):
        self.s, self.pid = session, pid

    async def _tool(self, tool, args, confirm):
        r = await self.s.call_tool(tool, args)
        v = r.structuredContent or json.loads(r.content[0].text)
        if v.get('status') == 'input_required' and confirm:
            r = await self.s.call_tool(tool, {**args, 'confirmation_token': v['confirmation_token']})
            v = r.structuredContent or json.loads(r.content[0].text)
        if r.isError or v.get('status') not in ('ok', 'working', None):
            raise RuntimeError(json.dumps(v, ensure_ascii=False)[:1500])
        return v

    async def api(self, mod, fn, *a, timeout=120, confirm=False):
        args = dict(module=mod, function=fn, args=list(a), pid=self.pid, timeout=timeout, checkpoint=False)
        return (await self._tool('md_api_invoke', args, confirm))['result']

    async def workflow(self, name, confirm=False, **arguments):
        args = dict(workflow=name, pid=self.pid, timeout=300)
        if arguments:
            args['arguments'] = arguments
        return (await self._tool('md_workflow_execute', args, confirm))['result']

    async def patterns(self):
        return {r['name']: r['index'] for r in await self.workflow('list_patterns')}

    async def save(self, path):
        path = Path(path).resolve()
        await self.workflow('save_project', confirm=path.is_relative_to(WORK), path=str(path), thumbnail=True)
        print('SAVED', path, flush=True)

    async def open(self, path):
        await self.workflow('open_project', confirm=True, path=str(Path(path).resolve()))

    async def bounds(self, prefix):
        """Per-pattern 3D AABB (metres) of patterns whose name starts with prefix."""
        return (await self.workflow('pattern_bounds_3d', name_prefix=prefix))['patterns']

    async def drape(self, steps, quiet=False):
        res = await self._tool('md_simulation_run', dict(steps=steps, chunk_steps=10, pid=self.pid,
                                                         timeout_per_chunk=120), False)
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
                await self.api('utility_api', 'Refresh3DWindow')
                if st['status'] == 'interrupted':
                    print('DRAPE INTERRUPTED after', (st.get('result') or {}).get('completed_steps'), flush=True)
                elif not quiet:
                    print('DRAPED', steps, flush=True)
                return st['status']
            if st['status'] not in ('queued', 'running', 'cancel_requested'):
                raise RuntimeError(json.dumps(st, ensure_ascii=False)[:1500])


def run(main):
    """Open an MCP session against the single running MD instance and run `await main(md)`."""
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    sys.path.insert(0, str(REPO / 'src'))
    from marvd_mcp.process import select_instance

    async def wrapper():
        pid = select_instance(None)['pid']
        params = StdioServerParameters(command=str(REPO / '.venv' / 'Scripts' / 'python.exe'),
                                       args=['-m', 'marvd_mcp', '--runtime', 'authoring'], cwd=str(REPO),
                                       env={**os.environ, 'MARVD_MCP_STATE': STATE, 'PYTHONPATH': str(REPO / 'src')})
        async with stdio_client(params) as (r, w):
            async with ClientSession(r, w) as s:
                await s.initialize()
                await main(MD(s, pid))
    sys.stdout.reconfigure(encoding='utf-8')
    asyncio.run(wrapper())


# ---------------------------------------------------------------- geometry
def bez(p0, p1, p2, p3, n=6):
    """Interior samples of a cubic Bezier (both ends excluded)."""
    out = []
    for i in range(1, n):
        t = i / n
        u = 1 - t
        out.append((u**3 * p0[0] + 3 * u * u * t * p1[0] + 3 * u * t * t * p2[0] + t**3 * p3[0],
                    u**3 * p0[1] + 3 * u * u * t * p1[1] + 3 * u * t * t * p2[1] + t**3 * p3[1]))
    return out


def signed_area(points):
    return sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(points, points[1:] + points[:1])) / 2


class Panel:
    """A pattern piece. edges: [(name, 'line'|'curve', [start, *controls]), ...] counter-clockwise.

    arrange: (arrangement_point, [X, Y, Z] (None = plate default), 'Curved'|'Flat'[, orientation])
    internals: [(id, [points], closed)] internal lines/shapes (keep >= 1 mm inside the outline).
    """

    def __init__(self, name, fabric, edges, arrange=None, particle=10.0, layer=0, internals=None, extra=None):
        self.name, self.fabric, self.edges = name, fabric, edges
        self.arrange, self.particle, self.layer = arrange, particle, layer
        self.internals = internals or []
        self.extra = extra or {}
        self.index, self.child, self.offset = None, {}, (0, 0)
        outline = [p for e in edges for p in e[2]]  # controls approximate curved edges
        if signed_area(outline) <= 0:
            raise ValueError(f'{name}: outline must be counter-clockwise')

    def line(self, edge):
        return [e[0] for e in self.edges].index(edge)

    def bounds(self):
        pts = [p for e in self.edges for p in e[2]]
        return min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts)

    def vertices(self, dx, dy):
        out = []
        for _, kind, pts in self.edges:
            out.append([round(pts[0][0] + dx, 3), round(pts[0][1] + dy, 3), 0])
            for p in pts[1:]:
                out.append([round(p[0] + dx, 3), round(p[1] + dy, 3), CURVE if kind == 'curve' else 0])
        return out

    def edge_length(self, edge):
        """Arc length of a named edge (Bezier-aware), mm."""
        i = self.line(edge)
        ctrl = list(self.edges[i][2])
        end = self.edges[(i + 1) % len(self.edges)][2][0]
        if len(ctrl) == 1:
            pts = [ctrl[0], end]
        else:
            p0, c = ctrl[0], ctrl[1:]
            c1, c2 = (c[0], c[0]) if len(c) == 1 else (c[0], c[1])
            pts = [p0] + bez(p0, c1, c2, end, 24) + [end]
        return sum(math.dist(a, b) for a, b in zip(pts, pts[1:]))


def mirrored(p, name=None, arrange=None):
    """Mirror across x=0 keeping the outline CCW; edge names survive, directions flip."""
    n = len(p.edges)
    out = []
    for i in reversed(range(n)):
        ename, kind, pts = p.edges[i]
        end = p.edges[(i + 1) % n][2][0]
        out.append((ename, kind, [(-end[0], end[1])] + [(-x, y) for x, y in reversed(pts[1:])]))
    internals = [(cid, [(-x, y) for x, y in pts], closed) for cid, pts, closed in p.internals]
    return Panel(name or p.name, p.fabric, out, arrange=arrange if arrange is not None else p.arrange,
                 particle=p.particle, layer=p.layer, internals=internals, extra=dict(p.extra))


def seam_length(p, e):
    if isinstance(e, (list, tuple)) and not isinstance(e, str):
        return sum(p.edge_length(x) for x in e)
    return p.edge_length(e)


def check_seams(seams, tol=0.04, allow=()):
    """Raise if any seam pairs edges whose lengths differ by more than tol (fraction).

    seams: [(panelA, edgeA, panelB, edgeB, ...)]. Put deliberate gathers/eases in `allow`
    as (panelA.name, edgeA) keys. Mismatch is the main cause of holes and puckers.
    """
    bad = []
    for a, ea, b, eb, *_ in seams:
        if isinstance(ea, tuple) and ea and ea[0] == 'int' or isinstance(eb, tuple) and eb and eb[0] == 'int':
            continue
        la, lb = seam_length(a, ea), seam_length(b, eb)
        if (a.name, ea) not in allow and abs(la - lb) / max(la, lb) > tol:
            bad.append(f'{a.name}:{ea} {la:.0f} mm vs {b.name}:{eb} {lb:.0f} mm')
    if bad:
        raise ValueError('seam length mismatch:\n  ' + '\n  '.join(bad))


# ---------------------------------------------------------------- MD operations
async def build_fabrics(md, specs, tag):
    """specs: {key: (preset_file_or_path, '#rrggbb'[, image])} -> {key: fabric_index}."""
    from PIL import Image
    tex = WORK / 'textures'
    tex.mkdir(exist_ok=True)
    out = {}
    for key, (preset, color, *rest) in specs.items():
        path = preset if Path(preset).is_absolute() else FAB / preset
        i = await md.api('fabric_api', 'AddFabric', str(path))
        await md.api('fabric_api', 'SetFabricNameW', i, f'{tag} {key}')
        image = rest[0] if rest else None
        if image is None:
            image = tex / f'{tag}_{key}.png'
            Image.new('RGB', (16, 16), color).save(image)
        await md.api('fabric_api', 'SetBaseTextureMapImageGivenFilePathW', str(image), i)
        await md.api('fabric_api', 'SetFabricPBRMaterialBaseColor', i, 0, 1., 1., 1., 1.)
        await md.api('fabric_api', 'SetUseSameMaterialAsFront', i, 1, True)
        out[key] = i
    return out


async def place(md, panels, fabrics, origin=(0, 0), row_width=2600):
    """Create panels in the 2D window (laid out in rows), assign fabric, particle distance, arrangement."""
    catalog = {r['ArrangementName']: r for r in await md.api('pattern_api', 'GetArrangementList')}
    ox, oy, rowh = origin[0], origin[1], 0
    for p in panels:
        x0, y0, x1, y1 = p.bounds()
        if ox - origin[0] + (x1 - x0) > row_width:
            ox, oy, rowh = origin[0], oy - rowh - 120, 0
        dx, dy = ox - x0, oy - y1
        p.offset = (dx, dy)
        p.index = await md.api('pattern_api', 'CreatePatternWithPoints', p.vertices(dx, dy))
        await md.api('pattern_api', 'SetPatternPieceName', p.index, p.name)
        await md.api('fabric_api', 'AssignFabricToPattern', fabrics[p.fabric], p.index, 2)
        await md.api('pattern_api', 'SetParticleDistanceOfPattern', p.index, float(p.particle))
        if p.layer:
            await md.api('pattern_api', 'SetPatternLayer', p.index, p.layer)
        for cid, pts, closed in p.internals:
            p.child[cid] = await md.api('pattern_api', 'CreateInternalShapeWithPoints', p.index,
                                        [[q[0] + dx, q[1] + dy, 0] for q in pts], closed)
        if p.arrange:
            await arrange(md, p, catalog)
        ox += (x1 - x0) + 90
        rowh = max(rowh, y1 - y0)


async def arrange(md, p, catalog):
    """Apply arrangement; the position only takes effect after a shape-style toggle."""
    point, pos, shape, orient = (list(p.arrange) + [None, None])[:4]
    shape = shape or 'Curved'
    c = catalog[point]
    await md.api('pattern_api', 'SetArrangement', p.index, int(c['ArrangementIndex']))
    await md.api('pattern_api', 'SetArrangementShapeStyle', p.index, shape)
    if orient is not None:
        await md.api('pattern_api', 'SetArrangementOrientation', p.index, int(orient))
    native = [int(c[k]) if v is None else int(v)
              for k, v in zip(('ArrangementOffsetX', 'ArrangementOffsetY', 'ArrangementOffsetZ'), pos)]
    await md.api('pattern_api', 'SetArrangementPosition', p.index, *native)
    await md.api('pattern_api', 'SetArrangementShapeStyle', p.index, 'Flat' if shape == 'Curved' else 'Curved')
    await md.api('pattern_api', 'SetArrangementShapeStyle', p.index, shape)


async def sew(md, a, ea, b, eb, reverse=True):
    """Sew edge ea of a to edge eb of b. Internal line: ('int', id, segment).

    reverse=True (default) is right for two CCW pieces meeting along adjacent edges;
    flip it when one side is a mirrored copy and the other is not.
    """
    def ref(p, e):
        return (p.child[e[1]], e[2]) if isinstance(e, tuple) else (None, p.line(e))
    ca, la = ref(a, ea)
    cb, lb = ref(b, eb)
    if ca is None and cb is None:
        args = [a.index, la, b.index, lb, True, not reverse]
    elif ca is None:
        args = [a.index, la, b.index, cb, lb, True, not reverse]
    elif cb is None:
        args = [b.index, lb, a.index, ca, la, not reverse, True]
    else:
        args = [a.index, ca, la, b.index, cb, lb, True, not reverse]
    if await md.api('pattern_api', 'AddSeamlinePairGroup', *args) is not True:
        raise RuntimeError(f'sew failed {a.name}:{ea} -> {b.name}:{eb}')
