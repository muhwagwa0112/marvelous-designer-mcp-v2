"""MarvD MCP client + MD-side drafting operations for scripted garments.

Geometry (Panel, cuts, splits, offline seam checks) lives in md_geom.py; this module talks
to MD. Typical stage script:

    from md_draft import run, place, sew, build_fabrics, verify_seams, seam_coverage
    from md_geom import check_seams, check_openings

    async def main(md):
        check_seams(seams); check_openings(panels, seams, OPENINGS)    # offline, before MD
        fabs = await build_fabrics(md, FABRICS, 'Jacket')
        await place(md, panels, fabs)
        for s in seams: await sew(md, *s)
        await verify_seams(md, seams)          # MD's own GetLineLength on both sides
        await seam_coverage(md, panels)        # every piece has seam groups
        await md.drape(120)
        await md.save('stage_jacket.zprj')
    run(main)

Environment overrides: MARVD_MCP_REPO (default D:/MarvD-mcp), MARVD_MCP_STATE,
MD_FABRIC_DIR (preset folder), MD_WORK_DIR (paths auto-confirmed for save/export).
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


class MD:
    """Thin wrapper over the MarvD MCP tools with confirmation handling and job polling."""

    def __init__(self, session, pid):
        self.s, self.pid = session, pid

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

    async def workflow(self, name, confirm=False, **arguments):
        args = dict(workflow=name, pid=self.pid, timeout=300)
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
                await self.api('utility_api', 'Refresh3DWindow')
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
    """Open an MCP session against the single running MD instance and run `await main(md)`."""
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    sys.path.insert(0, str(REPO / 'src'))
    from marvd_mcp.process import select_instance

    async def wrapper():
        pid = select_instance(None)['pid']
        params = StdioServerParameters(
            command=str(REPO / '.venv' / 'Scripts' / 'python.exe'),
            args=['-m', 'marvd_mcp', '--runtime', 'authoring'],
            cwd=str(REPO),
            env={**os.environ, 'MARVD_MCP_STATE': STATE, 'PYTHONPATH': str(REPO / 'src')},
        )
        async with stdio_client(params) as (r, w), ClientSession(r, w) as s:
            await s.initialize()
            await main(MD(s, pid))

    sys.stdout.reconfigure(encoding='utf-8')
    asyncio.run(wrapper())


# ---------------------------------------------------------------- creation
async def build_fabrics(md, specs, tag):
    """specs: {key: (preset_file_or_path, '#rrggbb'[, image])} -> {key: fabric_index}."""
    from PIL import Image

    tex = WORK / 'textures'
    tex.mkdir(exist_ok=True)
    out = {}
    for key, (preset, color, *rest) in specs.items():
        path = preset if Path(preset).is_absolute() else FAB / preset
        if not Path(path).exists():
            raise FileNotFoundError(path)  # AddFabric silently returns 0 on a bad path
        i = await md.api('fabric_api', 'AddFabric', str(path))
        await md.api('fabric_api', 'SetFabricNameW', i, f'{tag} {key}')
        image = rest[0] if rest else None
        if image is None:
            image = tex / f'{tag}_{key}.png'
            Image.new('RGB', (16, 16), color).save(image)
        await md.api('fabric_api', 'SetBaseTextureMapImageGivenFilePathW', str(image), i)
        await md.api('fabric_api', 'SetFabricPBRMaterialBaseColor', i, 0, 1.0, 1.0, 1.0, 1.0)
        await md.api('fabric_api', 'SetUseSameMaterialAsFront', i, 1, True)
        out[key] = i
    return out


async def place(md, panels, fabrics, origin=(0, 0), row_width=2600):
    """Create panels in the 2D window (rows), assign fabric, particle distance, layer, arrangement."""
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
        for cid, pts, closed in p.internals:
            p.child[cid] = await md.api(
                'pattern_api',
                'CreateInternalShapeWithPoints',
                p.index,
                [[q[0] + dx, q[1] + dy, 0] for q in pts],
                closed,
            )
        await apply_props(md, p, fabrics, catalog)
        ox += (x1 - x0) + 90
        rowh = max(rowh, y1 - y0)


async def apply_props(md, p, fabrics, catalog):
    await md.api('fabric_api', 'AssignFabricToPattern', fabrics[p.fabric], p.index, 2)
    await md.api('pattern_api', 'SetParticleDistanceOfPattern', p.index, float(p.particle))
    if p.layer:
        await md.api('pattern_api', 'SetPatternLayer', p.index, p.layer)
    for fn, key in (('SetAddlThicknessCollision', 'collision'),):
        if key in p.extra:
            await md.api('pattern_api', fn, p.index, float(p.extra[key]))
    if 'shrink' in p.extra:
        w, h = p.extra['shrink']
        await md.api('pattern_api', 'SetWidthShrinkagePercentage', p.index, float(w))
        await md.api('pattern_api', 'SetHeightShrinkagePercentage', p.index, float(h))
    if p.arrange:
        await arrange(md, p, catalog)


async def arrange(md, p, catalog):
    """Apply arrangement; the position only takes effect after a shape-style toggle."""
    point, pos, shape, orient = (list(p.arrange) + [None, None])[:4]
    shape = shape or 'Curved'
    c = catalog[point]
    await md.api('pattern_api', 'SetArrangement', p.index, int(c['ArrangementIndex']))
    await md.api('pattern_api', 'SetArrangementShapeStyle', p.index, shape)
    if orient is not None:
        await md.api('pattern_api', 'SetArrangementOrientation', p.index, int(orient))
    native = [
        int(c[k]) if v is None else int(round(v))
        for k, v in zip(('ArrangementOffsetX', 'ArrangementOffsetY', 'ArrangementOffsetZ'), pos)
    ]
    await md.api('pattern_api', 'SetArrangementPosition', p.index, *native)
    await md.api(
        'pattern_api',
        'SetArrangementShapeStyle',
        p.index,
        'Flat' if shape == 'Curved' else 'Curved',
    )
    await md.api('pattern_api', 'SetArrangementShapeStyle', p.index, shape)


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


async def sew(md, a, ea, b, eb, reverse=True):
    """Sew edge ea of a to edge eb of b. Internal line: ('int', id, segment).

    Directions are about ENDPOINTS: reverse=True pairs a.start with b.end (the usual case for
    two CCW pieces lying side by side), reverse=False pairs a.start with b.start (e.g. a sleeve
    cap and an armhole both drafted from the underarm upward). Mirroring a piece reverses its
    edges, so flip `reverse` when exactly one side is a mirrored copy.
    """
    ca, la = _ref(a, ea)
    cb, lb = _ref(b, eb)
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


# ---------------------------------------------------------------- verification in MD
async def md_length(md, p, e):
    c, line = _ref(p, e)
    if c is None:
        return await md.api('pattern_api', 'GetLineLength', p.index, line)
    return await md.api('pattern_api', 'GetLineLength', p.index, c, line)


async def verify_seams(md, seams, tol=0.02, allow=(), quiet=False):
    """Compare MD's own line lengths for every seam pair (catches drafting/curve-type errors)."""
    allowed = {(n, str(e)) for n, e in allow}
    bad = []
    for a, ea, b, eb, *_ in seams:
        if isinstance(ea, list) or isinstance(eb, list):
            continue
        la, lb = await md_length(md, a, ea), await md_length(md, b, eb)
        if {(a.name, str(ea)), (b.name, str(eb))} & allowed:
            continue
        if abs(la - lb) / max(la, lb) > tol:
            bad.append(f'{a.name}:{ea} {la:.1f} vs {b.name}:{eb} {lb:.1f}')
    if not quiet:
        print('SEAMS VERIFIED', len(seams), 'mismatched', len(bad), flush=True)
    if bad:
        raise RuntimeError('MD seam length mismatch:\n  ' + '\n  '.join(bad))


async def seam_coverage(md, panels):
    """Every panel must belong to at least one seam group (an unsewn piece falls off)."""
    loose = [
        p.name
        for p in panels
        if not await md.api('pattern_api', 'GetSeamlinePairGroupListInPattern', p.index)
    ]
    if loose:
        raise RuntimeError(f'unsewn pieces: {loose}')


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
        for i in idx:
            current = await md.api('pattern_api', 'GetParticleDistanceOfPattern', i)
            target = min(pd, (floor or {}).get(i, pd))
            if current > target:
                await md.api('pattern_api', 'SetParticleDistanceOfPattern', i, float(target))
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
    catalog = {r['ArrangementName']: r for r in await md.api('pattern_api', 'GetArrangementList')}
    for p in panels:
        p.index = names[p.name]
        await apply_props(md, p, fabrics, catalog)
    print('FOLDS SET', len(folds), flush=True)


def _geom_distance(entry, want):
    pts = [
        (q['Position']['x'], q['Position']['y'])
        for line in entry['LineList']
        for q in line['PointList']
    ]
    return sum(min((px - wx) ** 2 + (py - wy) ** 2 for px, py in pts) for wx, wy in want)
