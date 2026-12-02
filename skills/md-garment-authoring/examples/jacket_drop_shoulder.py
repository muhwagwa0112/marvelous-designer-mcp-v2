"""WORKED EXAMPLE - oversized cropped hooded jacket drafted from measured blocks.

From the Necoha outfit (FV2.1 Mia, T-pose). Run it offline to see the checks:
    python examples/jacket_drop_shoulder.py
then build it with md_draft.place / sew / verify_seams (SKILL.md step 4).


Construction (replaces jacket.py, whose 1280 mm chest, vertical-slot armholes and
front/back-swapped sleeves caused the boxy fit and the holes at the shoulder):
  * bodice blocks from Mia's measurements: chest 847 mm + ~250 mm ease (oversized),
    12 deg shoulder slope, 60 mm dropped shoulder, curved armhole, shallow back neck;
  * the blocks are cut into the colour panels (ivory placket / charcoal front / ivory side
    stripe / charcoal side), so every style seam matches by construction;
  * the sleeve is one block (low drop-shoulder cap solved to the armhole length, balloon
    sides, gathered wrist) cut into charcoal top stripe + ivory front + ivory back;
    on the arm plate pattern +x wraps toward the BACK of the arm (measured);
  * body armholes, back shoulders, back neck and cuff/band tops are split at the matching
    arc lengths of their partners; the right side is mirrored from the left;
  * three-panel hood (side panels + centre strip) sized to the neckline, hanging down the back.
"""

import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from md_geom import Panel, cut_x, mirror_assembly, solve, split_edge  # noqa: E402


PREFIXES = (
    'Jacket /',
    'Sleeve /',
    'Cuff /',
)  # pattern-name prefixes owned by this garment (stage.py)
ORIGIN = (0, -2200)  # 2D window position of the layout

FABRICS = {
    'charcoal': ('V2_Woven_Twill_1.zfab', '#1d1d21', {'scale': {'bending': 3}}),
    'ivory': ('V2_Woven_Poplin_1.zfab', '#e8e1d2', {'scale': {'bending': 2.5}}),
    'band': ('V2_Cut_Sew_Knit_Rib_1.zfab', '#e8e1d2', {'scale': {'bending': 2}}),
    'leather': (
        'V2_Animal_Alternatives_VeganLeather_1.zfab',
        '#151417',
        {'set': {'thickness_mm': 1.0}},
    ),
}

# ---- measurements (mm, pattern space; y = 0 at the body hem, z ~ 1.03 m)
W = 275  # front / back half width (chest 847 / 4 = 212 + 63 ease)
NY_F, NY_B = 575, 560  # neck point height, front / back (front runs over the bust)
NX = 75  # neck point half width (neck ~55 + room for the hood)
NECK_F, NECK_B = 82, 18  # neckline depths
SX = 245  # shoulder end (neck 75 + shoulder 110 + 60 drop)
SLOPE = math.radians(12)  # T-pose shoulders are raised: 8-12 deg
UA = 345  # underarm height (same on front and back so side seams match)
CUTS = (40, 195, 230)  # placket | main | side stripe | side
BAND_H, BAND_RATIO = 50, 0.9
# sleeve
L = 440  # underarm line to wrist (drop shoulder 60 + arm 400, blousing incl.)
CAP_H = 45  # low drop-shoulder cap
S = 40  # half width of the charcoal top stripe
WRIST = 300  # sleeve wrist width before gathering into the cuff
BALLOON = 560  # sleeve width at the balloon's widest point
CAP_EASE = 2  # mm per half cap (drop shoulder: ~0)
CUFF_W, CUFF_H = 170, 65


def sh_y(ny):
    return ny - (SX - NX) * math.tan(SLOPE)


def front_block():
    ny = NY_F
    sy = sh_y(ny)
    return Panel(
        'Jacket / front block',
        'charcoal',
        [
            ('hem', 'line', [(0, 0)]),
            ('side', 'line', [(W, 0)]),
            ('arm', 'curve', [(W, UA), (W - 8, UA + 70), (SX, sy - 80)]),
            ('shoulder', 'line', [(SX, sy)]),
            ('neck', 'curve', [(NX, ny), (NX - 6, ny - NECK_F * 0.65), (NX * 0.45, ny - NECK_F)]),
            ('cf', 'line', [(0, ny - NECK_F)]),
        ],
    )


def back_block():
    ny = NY_B
    sy = sh_y(ny)
    return Panel(
        'Jacket / Back (cat artwork)',
        'charcoal',
        [
            ('hem', 'line', [(-W, 0)]),
            ('side_R', 'line', [(W, 0)]),
            ('arm_R', 'curve', [(W, UA), (W - 8, UA + 65), (SX, sy - 75)]),
            ('sh_R', 'line', [(SX, sy)]),
            ('neck', 'curve', [(NX, ny), (NX * 0.5, ny - NECK_B), (-NX * 0.5, ny - NECK_B)]),
            ('sh_L', 'line', [(-NX, ny)]),
            ('arm_L', 'curve', [(-SX, sy), (-SX, sy - 75), (-W + 8, UA + 65)]),
            ('side_L', 'line', [(-W, UA)]),
        ],
        arrange=('Body_Back_Center_2', [0, 62, 90], 'Curved'),
        particle=12,
        extra={'collision': 1.5},
    )


def sleeve_block(front_arm, back_arm):
    """Cap halves solved separately to the front/back armhole lengths (+ ease). Front of the arm is pattern -x."""

    def block(hf, hb):
        return Panel(
            'Sleeve block',
            'ivory',
            [
                ('wrist', 'line', [(-WRIST / 2, 0)]),
                (
                    'side_b',
                    'curve',
                    [(WRIST / 2, 0), (BALLOON / 2 + 40, L * 0.35), (hb + 30, L * 0.8)],
                ),
                ('cap_b', 'curve', [(hb, L), (hb * 0.7, L + CAP_H * 0.85), (hb * 0.3, L + CAP_H)]),
                (
                    'cap_f',
                    'curve',
                    [(0, L + CAP_H), (-hf * 0.3, L + CAP_H), (-hf * 0.7, L + CAP_H * 0.85)],
                ),
                ('side_f', 'curve', [(-hf, L), (-hf - 30, L * 0.8), (-BALLOON / 2 - 40, L * 0.35)]),
            ],
        )

    hb = solve(lambda h: block(h, h).edge_length('cap_b'), back_arm + CAP_EASE, 60, 400)
    hf = solve(lambda h: block(h, hb).edge_length('cap_f'), front_arm + CAP_EASE, 60, 400)
    return block(hf, hb)


def hood_panel(n_len):
    """Side panel of a three-panel hood, face edge at x=0, neck at the bottom (wearer-left)."""
    return Panel(
        'Jacket / L ivory hood',
        'ivory',
        [
            ('neck', 'curve', [(0, 0), (n_len * 0.4, -8), (n_len * 0.75, -6)]),
            ('back_top', 'curve', [(n_len, 0), (n_len + 95, 120), (n_len + 60, 345)]),
            ('face', 'curve', [(25, 355), (45, 230), (12, 90)]),
        ],
        particle=12,
    )


def build():
    # ---------------- front (wearer-left), cut into colour panels
    fb = front_block()
    plk, rest = cut_x(fb, CUTS[0], 'Jacket / L ivory placket', 'rest')
    main, rest = cut_x(rest, CUTS[1], 'Jacket / L charcoal front', 'rest')
    stripe, side = cut_x(
        rest, CUTS[2], 'Jacket / L ivory side stripe', 'Jacket / L charcoal side front'
    )
    plk.fabric = stripe.fabric = 'ivory'
    bk = back_block()

    # ---------------- sleeve (wearer-left)
    sb = sleeve_block(side.edge_length('arm'), bk.edge_length('arm_L'))
    iv_f, rest = cut_x(sb, -S, 'Sleeve / L ivory front', 'rest')
    st, iv_b = cut_x(rest, S, 'Sleeve / L charcoal top stripe', 'Sleeve / L ivory back')
    st.fabric = 'charcoal'
    # body armholes split where the stripe meets the ivory
    side = split_edge(
        side, 'arm', [side.edge_length('arm') - st.edge_length('cap_f')], ['arm_low', 'arm_top']
    )
    bk = split_edge(bk, 'arm_L', [st.edge_length('cap_b')], ['arm_top_L', 'arm_low_L'])
    bk = split_edge(
        bk, 'arm_R', [bk.edge_length('arm_R') - st.edge_length('cap_b')], ['arm_low_R', 'arm_top_R']
    )
    # back shoulders split like the front shoulder panels (front shoulder runs end -> neck)
    f_sh = [
        side.edge_length('shoulder'),
        stripe.edge_length('shoulder'),
        main.edge_length('shoulder'),
    ]
    bk = split_edge(
        bk, 'sh_R', [f_sh[0], f_sh[0] + f_sh[1]], ['sh_side_R', 'sh_stripe_R', 'sh_main_R']
    )
    bk = split_edge(
        bk, 'sh_L', [f_sh[2], f_sh[2] + f_sh[1]], ['sh_main_L', 'sh_stripe_L', 'sh_side_L']
    )

    # ---------------- hood: back neck = right part | centre strip | left part
    strip_w = 90
    back_neck = bk.edge_length('neck')
    side_part = (back_neck - strip_w) / 2
    bk = split_edge(bk, 'neck', [side_part, side_part + strip_w], ['nk_R', 'nk_C', 'nk_L'])
    n_plk, n_main = plk.edge_length('neck'), main.edge_length('neck')
    n_len = n_plk + n_main + side_part
    hood = hood_panel(n_len)
    hood = split_edge(hood, 'neck', [n_plk, n_plk + n_main], ['n_plk', 'n_main', 'n_back'])
    bt = hood.edge_length('back_top')
    strip = Panel(
        'Jacket / ivory hood centre',
        'ivory',
        [
            ('bottom', 'line', [(-strip_w / 2, 0)]),
            ('r', 'curve', [(strip_w / 2, 0), (45, bt * 0.5), (40, bt * 0.8)]),
            ('top', 'line', [(35, bt)]),
            ('l', 'curve', [(-35, bt), (-40, bt * 0.8), (-45, bt * 0.5)]),
        ],
        particle=12,
    )
    strip_len = strip.edge_length('r')
    k = bt / strip_len  # rescale strip height so its sides match the hood
    strip = Panel(
        strip.name,
        'ivory',
        [(n, kd, [(x, y * k) for x, y in pts]) for n, kd, pts in strip.edges],
        arrange=('Body_Back_Center_1', [None, 90, 125], 'Curved'),
        particle=12,
    )

    # ---------------- cuff and hem bands (tops split proportionally to what they gather)
    wr = [iv_b.edge_length('wrist'), st.edge_length('wrist'), iv_f.edge_length('wrist')]
    tot = sum(wr)
    cuff = Panel(
        'Cuff / L 65 mm leather',
        'leather',
        [
            ('bottom', 'line', [(0, 0)]),
            ('east', 'line', [(CUFF_W, 0)]),
            ('top', 'line', [(CUFF_W, CUFF_H)]),
            ('west', 'line', [(0, CUFF_H)]),
        ],
        arrange=('Wrist_Front_L', [None, None, 35], 'Curved'),
        particle=6,
    )
    cuff = split_edge(
        cuff,
        'top',
        [CUFF_W * wr[0] / tot, CUFF_W * (wr[0] + wr[1]) / tot],
        ['top_b', 'top_s', 'top_f'],
    )
    hems = [
        side.edge_length('hem'),
        stripe.edge_length('hem'),
        main.edge_length('hem'),
        plk.edge_length('hem'),
    ]
    band_len = BAND_RATIO * sum(hems)
    fband = Panel(
        'Jacket / L front hem band',
        'band',
        [
            ('bottom', 'line', [(0, 0)]),
            ('east', 'line', [(band_len, 0)]),
            ('top', 'line', [(band_len, BAND_H)]),
            ('west', 'line', [(0, BAND_H)]),
        ],
        particle=8,
        extra={'collision': 2.0},
    )
    cum = [BAND_RATIO * sum(hems[:i]) for i in range(1, 4)]
    fband = split_edge(fband, 'top', cum, ['t_side', 't_stripe', 't_main', 't_plk'])
    bband = Panel(
        'Jacket / Back hem band',
        'band',
        [
            ('bottom', 'line', [(-BAND_RATIO * W, 0)]),
            ('east', 'line', [(BAND_RATIO * W, 0)]),
            ('top', 'line', [(BAND_RATIO * W, BAND_H)]),
            ('west', 'line', [(-BAND_RATIO * W, BAND_H)]),
        ],
        arrange=('Body_Back_Center_2', [0, 8, 92], 'Curved'),
        particle=8,
        extra={'collision': 2.0},
    )

    # ---------------- arrangement (Body plate X: 50 front, +X toward the wearer's left)
    def body_x(u):
        return 50 + u / 1000 * 100

    for p, u in ((plk, 20), (main, 118), (stripe, 212), (side, 252)):
        p.arrange = ('Body_Front_2_L', [body_x(u), 62, 92], 'Curved')
        p.particle = 12
        p.extra = {'collision': 1.5}
    fband.arrange = ('Body_Front_2_L', [body_x(band_len / 2), 8, 95], 'Curved')
    st.arrange = ('Arm_Outside_1_L', [50, 55, 55], 'Curved')
    iv_f.arrange = ('Arm_Outside_1_L', [22, 55, 55], 'Curved')
    iv_b.arrange = ('Arm_Outside_1_L', [78, 55, 55], 'Curved')
    for p in (st, iv_f, iv_b):
        p.particle = 12
    hood.arrange = (
        'Body_Back_1_L',
        [None, 88, 110],
        'Curved',
    )  # point default X: behind the left shoulder blade

    left = [plk, main, stripe, side, fband, st, iv_f, iv_b, cuff, hood]
    seams_l = [
        # front style seams
        (plk, 'cut_r', main, 'cut_l'),
        (main, 'cut_r', stripe, 'cut_l'),
        (stripe, 'cut_r', side, 'cut_l'),
        # shoulders, side seam
        (main, 'shoulder', bk, 'sh_main_L'),
        (stripe, 'shoulder', bk, 'sh_stripe_L'),
        (side, 'shoulder', bk, 'sh_side_L'),
        (side, 'side', bk, 'side_L'),
        # sleeve
        (st, 'cut_l', iv_f, 'cut_r'),
        (st, 'cut_r', iv_b, 'cut_l'),
        (iv_f, 'side_f', iv_b, 'side_b'),
        (st, 'cap_f', side, 'arm_top'),
        (iv_f, 'cap_f', side, 'arm_low'),
        (st, 'cap_b', bk, 'arm_top_L'),
        (iv_b, 'cap_b', bk, 'arm_low_L'),
        # cuff
        (cuff, 'top_b', iv_b, 'wrist'),
        (cuff, 'top_s', st, 'wrist'),
        (cuff, 'top_f', iv_f, 'wrist'),
        (cuff, 'east', cuff, 'west'),
        # hem band
        (fband, 't_side', side, 'hem'),
        (fband, 't_stripe', stripe, 'hem'),
        (fband, 't_main', main, 'hem'),
        (fband, 't_plk', plk, 'hem'),
        (fband, 'east', bband, 'west'),
        # hood
        (hood, 'n_plk', plk, 'neck'),
        (hood, 'n_main', main, 'neck'),
        (hood, 'n_back', bk, 'nk_L'),
        (hood, 'back_top', strip, 'l'),
    ]
    right, seams_r = mirror_assembly(
        left,
        seams_l,
        name_map=lambda n: n.replace('/ L ', '/ R ').replace('_L', '_R'),
        arrange_map=lambda a: _mirror_arrange(a),
        edge_map=lambda e: {'west': 'east', 'l': 'r'}.get(
            e, e[:-2] + '_R' if e.endswith('_L') else e
        ),
    )
    seams = seams_l + seams_r + [(bband, 'top', bk, 'hem'), (strip, 'bottom', bk, 'nk_C')]
    pieces = left + right + [bk, bband, strip]
    return pieces, seams


def _mirror_arrange(a):
    from md_draft import mirror_arrange

    return mirror_arrange(a)


GATHERS = [  # deliberate length differences (wrist into cuff, hem into band)
    ('Cuff / L 65 mm leather', 'top_b'),
    ('Cuff / L 65 mm leather', 'top_s'),
    ('Cuff / L 65 mm leather', 'top_f'),
    ('Cuff / R 65 mm leather', 'top_b'),
    ('Cuff / R 65 mm leather', 'top_s'),
    ('Cuff / R 65 mm leather', 'top_f'),
    ('Jacket / L front hem band', 't_side'),
    ('Jacket / L front hem band', 't_stripe'),
    ('Jacket / L front hem band', 't_main'),
    ('Jacket / L front hem band', 't_plk'),
    ('Jacket / R front hem band', 't_side'),
    ('Jacket / R front hem band', 't_stripe'),
    ('Jacket / R front hem band', 't_main'),
    ('Jacket / R front hem band', 't_plk'),
    ('Jacket / Back hem band', 'top'),
]

OPENINGS = {  # every other unsewn edge is a hole
    **{f'Jacket / {s} ivory placket': ['cf'] for s in 'LR'},
    **{f'Jacket / {s} front hem band': ['bottom', 'west'] for s in 'LR'},
    'Jacket / Back hem band': ['bottom'],
    **{f'Cuff / {s} 65 mm leather': ['bottom'] for s in 'LR'},
    **{f'Jacket / {s} ivory hood': ['face'] for s in 'LR'},
    'Jacket / ivory hood centre': ['top'],
}


async def finish(md, panels):
    pass


if __name__ == '__main__':
    from md_geom import check_seams, check_openings

    pieces, seams = build()
    check_seams(seams, allow=GATHERS)
    check_openings(pieces, seams, OPENINGS)
    for p in pieces:
        print(f'{p.name:38s} area {p.area() / 1e4:7.1f} cm2  edges {[e[0] for e in p.edges]}')
    print('OK', len(pieces), 'pieces', len(seams), 'seams')
