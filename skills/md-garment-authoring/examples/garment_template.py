"""TEMPLATE - a garment module for scripts/stage.py. Copy to <project>/garments/<name>.py.

    python <skill>/scripts/stage.py open:base.zprj freeze:<inner garments> <name> \
        quality:fitting drape 150 saveas:stage_<name>.zprj qa:<name>

Everything below `build()` is checked offline (seam lengths, unsewn edges) before MD is
touched; the runner then creates fabrics, places, sews and verifies in a handful of batches.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))  # skill scripts
from md_geom import Panel, cut_x, mirror_assembly, solve, split_edge  # noqa: E402,F401

PREFIXES = ('Skirt /',)  # pattern-name prefixes owned by this garment
ORIGIN = (0, -900)  # 2D window position of the layout (keep garments apart)

# key -> (preset in MD's Fabric folder or absolute .zfab, base colour[, image][, physics])
# physics edits a copy BEFORE the first drape (materials first): fields bending_weft/warp/
# bias, stretch_weft/warp, shear, buckling_ratio, buckling_stiffness, thickness_mm,
# density_gsm, friction, internal_damping; scale also accepts 'bending' / 'stretch'.
FABRICS = {
    'shell': ('V2_Woven_Twill_1.zfab', '#1b1b1f', {'scale': {'bending': 3}}),
}

# Measurements (mm) - derive from the avatar (scripts/measure_avatar.py), never guess.
WAIST, HIP, LENGTH = 640, 960, 380
EASE_HIP = 60


def build():
    """Return (pieces, seams). Pieces CCW, edges named; seams (a, edge_a, b, edge_b[, reverse])."""
    half_hip = (HIP + EASE_HIP) / 4
    half_waist = WAIST / 4 + 10
    front = Panel(
        'Skirt / front',
        'shell',
        [
            ('hem', 'line', [(-half_hip, 0)]),
            (
                'side_r',
                'curve',
                [(half_hip, 0), (half_hip, LENGTH * 0.6), (half_waist + 15, LENGTH * 0.9)],
            ),
            (
                'waist',
                'curve',
                [
                    (half_waist, LENGTH),
                    (half_waist * 0.4, LENGTH + 8),
                    (-half_waist * 0.4, LENGTH + 8),
                ],
            ),
            (
                'side_l',
                'curve',
                [
                    (-half_waist, LENGTH),
                    (-half_waist - 15, LENGTH * 0.9),
                    (-half_hip, LENGTH * 0.6),
                ],
            ),
        ],
        arrange=('Leg_Skirt_Front', [0, 80, 60], 'Curved'),
        particle=10,
        # per-panel options applied in the build batch: collision mm, shrink (w%, h%),
        # elastic {edge or '*': ratio% | (ratio%, strength)} (100 = non-stretch tape),
        # strengthen while draping (release with stage 'unstrengthen:')
        extra={'collision': 1.0, 'elastic': {'waist': 100}},
    )
    back = front.copy(name='Skirt / back', arrange=('Leg_Skirt_Back', [50, 80, 60], 'Curved'))
    pieces = [front, back]
    seams = [
        (front, 'side_r', back, 'side_l'),  # endpoints: front.start <-> back.end (reverse=True)
        (back, 'side_r', front, 'side_l'),
    ]
    return pieces, seams


GATHERS = []  # (piece name, edge) with deliberate ease


def folds(by_name):
    """Optional fold data applied in the same pattern-JSON import that sews the garment:
    [(panel, edge_name | ('int', id), angle_deg, strength)], 180 = flat (set_folds format)."""
    return []


OPENINGS = {
    'Skirt / front': ['hem', 'waist'],  # every other unsewn edge is a hole
    'Skirt / back': ['hem', 'waist'],
}


async def finish(md, pieces):
    """Optional: per-garment settings after sewing, for anything `extra` does not cover
    (here the same collision for every piece of the garment, as one batch)."""
    from md_draft import Batch

    b = Batch()
    for p in pieces:
        b.add('pattern_api', 'SetAddlThicknessCollision', p.index, 1.0)
    await md.batch(b)


if __name__ == '__main__':
    from md_geom import check_openings, check_seams, draw_panels

    pieces, seams = build()
    check_seams(seams, allow=GATHERS)
    check_openings(pieces, seams, OPENINGS)
    draw_panels(pieces, 'template_patterns.png')
    print('OK', len(pieces), 'pieces', len(seams), 'seams -> template_patterns.png')
