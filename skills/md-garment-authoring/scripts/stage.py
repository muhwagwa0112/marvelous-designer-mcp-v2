"""Generic staged-build runner for scripted MD garments (one MCP session per invocation).

Run from a project folder that has a `garments/` package. Each garment module defines
    build() -> (pieces, seams)      FABRICS = {key: (preset, '#rrggbb'[, image][, physics])}
    PREFIXES = ('Jacket /', ...)     ORIGIN = (x, y)   # 2D window position of the layout
and optionally OPENINGS / GATHERS (offline checks before MD) and async finish(md, pieces).

    python stage.py open:base.zprj freeze:top,skirt jacket quality:fitting drape 200 \
        unfreeze:top,skirt saveas:stage_jacket.zprj qa:jacket

Steps (left to right, each batched where possible):
  new                        new project (avatar/pose via avatar:<avt> pose:<pos>)
  avatar:<path> pose:<path>  load an avatar / pose file
  open:<zprj> saveas:<zprj>  checkpoint handling (relative to the project folder)
  <garment>                  offline checks -> fabrics -> place -> sew -> verify -> coverage -> finish
  drape <n>                  md_simulation_run (<=10-step calls in ~1.5 s slices)
  freeze:/unfreeze:<g,...>   SetPatternFreeze on garments (by PREFIXES)
  strengthen:/unstrengthen:<g,...>
  solidify:<substring>       SetPatternPieceSolidify on pattern names containing it
  shrink:<g>:<w>[:<h>]       shrinkage percentages
  delete:<g>                 delete a garment's patterns (destructive)
  quality:<normal|fitting|animation> [gpu]   skin:<mm>   gravity:<mm/s2>
  refine:<g>:<pd>/<steps>,<pd>/<steps>...    stepwise particle distance
  bounds:<prefix>            per-pattern 3D bounds        report:<prefix>  scene settings
  qa:<tag>                   OBJ export + Blender QA (qa_mesh.py) with heat maps
"""

import importlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path.cwd()))
from md_draft import (  # noqa: E402
    WORK,
    Batch,
    avatar_settings,
    build_fabrics,
    place,
    qa,
    refine,
    run,
    scene_report,
    seam_coverage,
    garment_groups,
    sew_all,
    sew_json,
    simulation_quality,
    verify_seams,
)
from md_geom import check_openings, check_seams  # noqa: E402

OPTION = {'$type': 'ImportExportOption', 'fields': {}}


def garment(name):
    return importlib.import_module('garments.' + name)


def prefixes_of(groups):
    out = []
    for g in groups.split(','):
        mod = garment(g)
        out.extend(mod.PREFIXES if isinstance(mod.PREFIXES, (list, tuple)) else [mod.PREFIXES])
    return tuple(out)


async def for_patterns(md, predicate, module, function, *value):
    b = Batch()
    for name, idx in (await md.patterns()).items():
        if predicate(name):
            b.add(module, function, idx, *value)
    await md.batch(b)
    return len(b)


async def build_garment(md, name):
    mod = garment(name)
    pieces, seams = mod.build()
    gathers = getattr(mod, 'GATHERS', ())
    check_seams(seams, allow=gathers)
    if hasattr(mod, 'OPENINGS'):
        check_openings(pieces, seams, mod.OPENINGS)
    existing = await md.patterns()
    clash = [p.name for p in pieces if p.name in existing]
    if clash:
        raise RuntimeError(f'{name}: already in the scene: {clash[:5]}')
    fabrics = await build_fabrics(md, mod.FABRICS, name)
    await place(md, pieces, fabrics, getattr(mod, 'ORIGIN', (0, 0)))
    if existing:
        await sew_all(md, seams)  # other garments are in the scene: never re-import them
    else:
        # Only this garment in the scene: one pattern-JSON import sews everything (measured
        # 16.6 s -> ~5 s for 56 seams, identical seams); folds can join the same import.
        folds = mod.folds({p.name: p for p in pieces}) if hasattr(mod, 'folds') else ()
        await sew_json(md, pieces, seams, fabrics, folds)
    await verify_seams(md, seams, allow=gathers)
    await seam_coverage(md, pieces)
    groups = await garment_groups(md, pieces)
    if len(groups) > 1:
        print(
            f'WARNING {name}: pieces form {len(groups)} unconnected groups '
            f'{[g[:3] for g in groups]} - a missing seam, unless a part is meant to be loose',
            flush=True,
        )
    if hasattr(mod, 'finish'):
        await mod.finish(md, pieces)
    layout = {
        p.name: {'index': p.index, 'offset': p.offset, 'edges': [e[0] for e in p.edges]}
        for p in pieces
    }
    (WORK / 'layout').mkdir(exist_ok=True)
    (WORK / 'layout' / f'{name}.json').write_text(json.dumps(layout, indent=1), encoding='utf-8')
    print('BUILT', name, len(pieces), 'pieces', len(seams), 'seams', flush=True)


async def main(md):
    args = sys.argv[1:]
    i = 0
    while i < len(args):
        step = args[i]
        i += 1
        key, _, rest = step.partition(':')
        if step == 'new':
            await md.workflow('new_project', confirm=True)
        elif key == 'avatar':
            await md.api_confirm('import_api', 'ImportAvatar', rest, OPTION)
        elif key == 'pose':
            await md.api_confirm('import_api', 'ImportPoseW', rest, False, False)
        elif key == 'open':
            await md.open(WORK / rest)
        elif key == 'saveas':
            await md.save(WORK / rest)
        elif step == 'drape':
            await md.drape(int(args[i]))
            i += 1
        elif key in ('freeze', 'unfreeze'):
            wanted = prefixes_of(rest)
            n = await for_patterns(
                md,
                lambda name: name.startswith(wanted),
                'pattern_api',
                'SetPatternFreeze',
                key == 'freeze',
            )
            print(key.upper(), rest, n, flush=True)
        elif key in ('strengthen', 'unstrengthen'):
            wanted = prefixes_of(rest)
            n = await for_patterns(
                md,
                lambda name: name.startswith(wanted),
                'pattern_api',
                'SetPatternStrengthen',
                key == 'strengthen',
            )
            print(key.upper(), rest, n, flush=True)
        elif key == 'solidify':
            n = await for_patterns(
                md, lambda name: rest in name, 'pattern_api', 'SetPatternPieceSolidify', True
            )
            print('SOLIDIFY', rest, n, flush=True)
        elif key == 'shrink':
            group, width, *height = rest.split(':')
            wanted = prefixes_of(group)
            await for_patterns(
                md,
                lambda name: name.startswith(wanted),
                'pattern_api',
                'SetWidthShrinkagePercentage',
                float(width),
            )
            await for_patterns(
                md,
                lambda name: name.startswith(wanted),
                'pattern_api',
                'SetHeightShrinkagePercentage',
                float(height[0] if height else 100),
            )
            print('SHRINK', rest, flush=True)
        elif key == 'delete':
            wanted = prefixes_of(rest)
            targets = [n for n in await md.patterns() if n.startswith(wanted)]
            if targets:
                await md.workflow('delete_patterns', confirm=True, names=targets)
            print('DELETED', rest, len(targets), flush=True)
        elif key == 'quality':
            gpu = i < len(args) and args[i] == 'gpu'
            i += 1 if gpu else 0
            print('QUALITY', await simulation_quality(md, rest, gpu=gpu), flush=True)
        elif key == 'skin':
            print('SKIN', await avatar_settings(md, skin_offset=float(rest)), flush=True)
        elif key == 'gravity':
            await md.api('utility_api', 'SetSimulationGravity', float(rest))
        elif key == 'refine':
            group, schedule = rest.split(':', 1)
            wanted = prefixes_of(group)
            idx = [v for n, v in (await md.patterns()).items() if n.startswith(wanted)]
            plan = [
                tuple(float(x) if j == 0 else int(x) for j, x in enumerate(s.split('/')))
                for s in schedule.split(',')
            ]
            await refine(md, idx, schedule=plan)
        elif key == 'bounds':
            for name, b in (await md.bounds(rest)).items():
                print(f'BOUNDS {name:40s} min {b["min"]} max {b["max"]}', flush=True)
        elif key == 'report':
            for name, row in (await scene_report(md, rest)).items():
                print('REPORT', name, json.dumps(row, ensure_ascii=False), flush=True)
        elif key == 'qa':
            result = await qa(md, rest)
            if result.get('quality_state') != 'pass':
                raise RuntimeError(
                    'Quality requirements are not satisfied: '
                    + str(result.get('quality_state', 'unknown'))
                )
        else:
            await build_garment(md, step)


if __name__ == '__main__':
    run(main)
