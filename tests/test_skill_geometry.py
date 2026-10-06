"""Offline tests for the md-garment-authoring skill's drafting geometry (no MD required)."""

import math
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / 'skills' / 'md-garment-authoring' / 'scripts'
sys.path.insert(0, str(SCRIPTS))

from md_geom import (  # noqa: E402
    Panel,
    Seg,
    check_openings,
    check_seams,
    cut_x,
    mirror_assembly,
    mirrored,
    solve,
    split_edge,
)

RECT = [
    ('bottom', 'line', [(0, 0)]),
    ('right', 'line', [(200, 0)]),
    ('top', 'line', [(200, 300)]),
    ('left', 'line', [(0, 300)]),
]


def test_cubic_length_matches_md_type3_measurement():
    # MD GetLineLength reported 259.99 mm for this type-3 (Bezier) edge
    s = Seg('c', 'curve', (200, 0), (0, 0), (140, 100), (30, 90))
    assert s.length() == pytest.approx(259.99, abs=0.2)


def test_single_control_is_an_exact_quadratic():
    p = Panel(
        'q',
        'f',
        [
            ('b', 'line', [(0, -150)]),
            ('r', 'line', [(200, -150)]),
            ('c', 'curve', [(200, 0), (80, 60)]),
            ('l', 'line', [(0, 0)]),
        ],
    )
    assert len(p.edges[2][2]) == 3  # emitted as a cubic
    n = 4000
    pts = [
        ((1 - t) ** 2 * 200 + 2 * (1 - t) * t * 80, 2 * (1 - t) * t * 60)
        for t in (i / n for i in range(n + 1))
    ]
    quad = sum(math.dist(a, b) for a, b in zip(pts, pts[1:], strict=False))
    assert p.edge_length('c') == pytest.approx(quad, rel=1e-3)


def test_vertices_use_bezier_point_type():
    p = Panel(
        'q',
        'f',
        [
            ('b', 'line', [(0, 0)]),
            ('r', 'line', [(100, 0)]),
            ('c', 'curve', [(100, 100), (60, 140), (20, 120)]),
            ('l', 'line', [(0, 100)]),
        ],
    )
    assert [v[2] for v in p.vertices(0, 0)] == [0, 0, 0, 3, 3, 0]


def test_clockwise_outline_is_rejected():
    with pytest.raises(ValueError, match='counter-clockwise'):
        Panel('cw', 'f', list(reversed(RECT)))


def test_cut_keeps_area_and_names_the_seam_pair():
    p = Panel('r', 'f', RECT)
    left, right = cut_x(p, 70, 'L', 'R')
    assert left.area() + right.area() == pytest.approx(p.area(), rel=1e-6)
    assert left.edge_length('cut_r') == pytest.approx(right.edge_length('cut_l'))
    check_seams([(left, 'cut_r', right, 'cut_l')])
    assert 'bottom' in [e[0] for e in left.edges] and 'bottom' in [e[0] for e in right.edges]


def test_split_edge_preserves_total_length():
    p = Panel('r', 'f', RECT)
    q = split_edge(p, 'top', [50, 120], ['t1', 't2', 't3'])
    assert [round(q.edge_length(e), 6) for e in ('t1', 't2', 't3')] == [50, 70, 80]


def test_mirror_keeps_lengths_and_ccw():
    p = Panel(
        'r',
        'f',
        [
            ('b', 'line', [(0, 0)]),
            ('r', 'curve', [(100, 0), (140, 60), (120, 150)]),
            ('t', 'line', [(90, 200)]),
            ('l', 'line', [(0, 200)]),
        ],
    )
    m = mirrored(p)
    assert m.area() == pytest.approx(p.area(), rel=1e-6)
    for e in ('b', 'r', 't', 'l'):
        assert m.edge_length(e) == pytest.approx(p.edge_length(e), rel=1e-6)


def test_solve_finds_cap_width_for_target_length():
    def cap(h):
        return Seg('c', 'curve', (h, 0), (0, 45), (h * 0.7, 38), (h * 0.3, 45)).length()

    h = solve(cap, 160.0, 60, 400)
    assert cap(h) == pytest.approx(160.0, abs=0.1)


def test_seam_and_opening_checks_catch_holes():
    a = Panel('A', 'f', RECT)
    b = Panel('B', 'f', [(n, k, [(x, y * 0.9) for x, y in pts]) for n, k, pts in RECT])
    with pytest.raises(ValueError, match='mismatch'):
        check_seams([(a, 'right', b, 'left')])
    check_seams([(a, 'right', b, 'left')], allow=[('A', 'right')])
    with pytest.raises(ValueError, match='unsewn'):
        check_openings([a, b], [(a, 'right', b, 'left')], {'A': ['bottom', 'top', 'left']})


def test_mirror_assembly_reverse_rules():
    front = Panel('Front / L', 'f', RECT)
    sym_back = Panel(
        'Back',
        'f',
        [
            ('hem', 'line', [(-200, 0)]),
            ('side_R', 'line', [(200, 0)]),
            ('top', 'line', [(200, 300)]),
            ('side_L', 'line', [(-200, 300)]),
        ],
    )
    sleeve = Panel('Sleeve / L', 'f', RECT)
    seams = [(front, 'right', sym_back, 'side_L', True), (front, 'top', sleeve, 'bottom', True)]
    _, out = mirror_assembly(
        [front, sleeve],
        seams,
        lambda n: n.replace('/ L', '/ R'),
        lambda a: a,
        edge_map=lambda e: e.replace('_L', '_R'),
    )
    by_edge = {(s[1], s[3]): s[4] for s in out}
    # symmetric shared piece: counterpart edge runs the other way -> keep the flag
    assert by_edge[('right', 'side_R')] is True
    # both mirrored -> keep the flag
    assert by_edge[('top', 'bottom')] is True
    # asymmetric shared edge (same edge name) -> flip
    _, out2 = mirror_assembly(
        [front], [(front, 'right', sym_back, 'top', True)], lambda n: n + 'R', lambda a: a
    )
    assert out2[0][4] is False


def test_body_plate_conventions():
    from md_draft import body_azimuth, body_x, mirror_arrange

    assert body_azimuth('Body_Front_2_L', 75) == pytest.approx(90)  # wearer's left
    assert body_azimuth('Body_Back_Center_2', 25) == pytest.approx(90)  # mirrored convention
    assert body_azimuth('Body_Back_1_R', 90) == pytest.approx(-144)
    assert body_x('Body_Back_Center_2', 90) == pytest.approx(25)
    assert mirror_arrange(('Body_Front_2_L', [62, 60, 90], 'Curved'))[:2] == (
        'Body_Front_2_L',
        [38, 60, 90],
    )
    assert mirror_arrange(('Body_Back_1_L', [None, 88, 110], 'Curved'))[0] == 'Body_Back_1_R'
    assert mirror_arrange(('Arm_Outside_1_L', [22, 55, 55], 'Curved'))[:2] == (
        'Arm_Outside_1_R',
        [22, 55, 55],
    )
