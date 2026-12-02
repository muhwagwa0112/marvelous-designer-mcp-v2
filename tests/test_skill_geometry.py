"""Offline tests for the md-garment-authoring skill's drafting geometry (no MD required)."""

import json
import math
import sys
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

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


def test_cubic_cut_roots_include_exact_internal_root_and_tangent():
    line = Seg('l', 'line', (0, 0), (10, 10))
    assert line.crossings(0, 5) == [0.5]
    # x(t)=(t-.5)^2, represented exactly as a cubic; the old sign-sample loop missed it.
    tangent = Seg('t', 'curve', (0.25, 0), (0.25, 1), (-1 / 12, 1 / 3), (-1 / 12, 2 / 3))
    assert tangent.intersections(0, 0) == [{'kind': 'touch', 't': 0.5}]
    crossing = Seg('x', 'curve', (-0.5, 0), (0.5, 1), (-1 / 6, 1 / 3), (1 / 6, 2 / 3))
    hits = crossing.intersections(0, 0)
    assert len(hits) == 1 and hits[0]['kind'] == 'crossing'
    assert hits[0]['t'] == pytest.approx(0.5)


def test_cut_overlap_rejected_and_curved_area_preserved():
    with pytest.raises(ValueError, match='overlap'):
        cut_x(Panel('r', 'f', RECT), 0, 'L', 'R')
    curved = Panel(
        'c',
        'f',
        [
            ('bottom', 'line', [(0, 0)]),
            ('right', 'curve', [(200, 0), (250, 80), (240, 240)]),
            ('top', 'line', [(200, 300)]),
            ('left', 'line', [(0, 300)]),
        ],
    )
    left, right = cut_x(curved, 70, 'L', 'R')
    assert left.area() + right.area() == pytest.approx(curved.area(), abs=1e-6)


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


class _FakeResult:
    def __init__(self, value, error=False):
        self.structuredContent = value
        self.isError = error
        self.content = []


class _FakeSession:
    """Model tool discovery, a single durable batch submission and its retained result."""

    def __init__(self, batch_error=True):
        self.batch_error = batch_error
        self.calls = []
        self.results = {}
        self.observed = []
        self.resources = []

    async def list_tools(self):
        properties = {} if self.batch_error else {'as_job': {}, 'intent_id': {}}
        batch = SimpleNamespace(name='md_api_batch', inputSchema={'properties': properties})
        return SimpleNamespace(tools=[batch])

    def batch_values(self, calls):
        return {call['id']: i for i, call in enumerate(calls)}

    async def read_resource(self, uri):
        resource = str(uri)
        self.resources.append(resource)
        return SimpleNamespace(contents=[SimpleNamespace(text=json.dumps(self.results[resource]))])

    async def call_tool(self, tool, args):
        if tool == 'md_status':
            return _FakeResult(
                {
                    'status': 'ok',
                    'authoring_backend': {
                        'backend': 'broker',
                        'state_root': str(Path.cwd()),
                        'state_root_id': 'geometry-test',
                    },
                }
            )
        if tool == 'md_job_get':
            self.observed.append(args['job_id'])
            uri = f"md://jobs/{args['job_id']}/result"
            assert uri in self.results
            return _FakeResult({'status': 'completed', 'result_ref': {'uri': uri}})
        self.calls.append((tool, args))
        if tool == 'md_api_batch':
            assert not self.batch_error and args['as_job'] is True and args['intent_id']
            job_id = str(uuid4())
            values = self.batch_values(args['calls'])
            results = [{'id': c['id'], 'ok': True, 'value': values[c['id']]} for c in args['calls']]
            self.results[f'md://jobs/{job_id}/result'] = {'status': 'ok', 'results': results}
            return _FakeResult({'status': 'submitted', 'backend': 'broker', 'job_id': job_id})
        assert tool == 'md_api_invoke'
        if args['function'] == 'CreatePatternWithPoints':
            return _FakeResult({'status': 'ok', 'result': 7})
        if args['function'] == 'AddSeamlinePairGroup':
            return _FakeResult({'status': 'ok', 'result': args['args'][0] != args['args'][2]})
        return _FakeResult({'status': 'ok', 'result': args['args']})


def test_client_batch_falls_back_to_single_calls_and_resolves_refs():
    import asyncio

    from md_draft import MD, Batch

    session = _FakeSession()
    md = MD(session, 1)
    b = Batch()
    ref = b.add(
        'pattern_api', 'CreatePatternWithPoints', [[0, 0, 0]], id='p', expect={'type': 'int'}
    )
    b.add('pattern_api', 'SetPatternPieceName', ref, 'A', id='n')
    values = asyncio.run(md.batch(b))
    assert values == {'p': 7, 'n': [7, 'A']} and md.batch_supported is False
    assert [t for t, _ in session.calls] == ['md_api_invoke', 'md_api_invoke']
    bad = Batch()
    bad.add('pattern_api', 'AddSeamlinePairGroup', 1, 0, 1, 0, True, False, expect=True)
    with pytest.raises(RuntimeError, match='expected True'):
        asyncio.run(md.batch(bad))


def test_client_batch_uses_one_dispatch_when_supported(tmp_path):
    import asyncio

    from md_draft import MD, Batch

    session = _FakeSession(batch_error=False)
    md = MD(session, 1, recovery_dir=tmp_path)
    b = Batch()
    for i in range(50):
        b.add('pattern_api', 'SetPatternPieceName', i, f'P{i}')
    values = asyncio.run(md.batch(b))
    assert list(values.values()) == list(range(50)) and md.batch_supported is True
    assert [tool for tool, _ in session.calls] == ['md_api_batch']
    assert session.observed == [md.last_submission['job_id']]
    assert session.resources == [f"md://jobs/{session.observed[0]}/result"]


def test_prop_calls_cover_elastic_strengthen_and_one_arrange_toggle():
    from md_draft import Batch, _prop_calls

    p = Panel(
        'cuff',
        'rib',
        RECT,
        arrange=('Arm_Wrist_L', [None, 10, None], 'Curved'),
        extra={'elastic': {'top': 100, '*': (80, 10)}, 'strengthen': True},
    )
    catalog = {
        'Arm_Wrist_L': {
            'ArrangementIndex': 3,
            'ArrangementOffsetX': 1,
            'ArrangementOffsetY': 2,
            'ArrangementOffsetZ': 3,
        }
    }
    b = Batch()
    _prop_calls(b, p, 5, {'rib': 0}, catalog)
    calls = [(c['function'], c['args']) for c in b.calls]
    assert ('SetPatternPieceElastic', [5, 2, True]) in calls  # 'top' is outline line 2
    assert ('SetPatternPieceElasticStrengthRatio', [5, 2, 100]) in calls
    assert ('SetPatternPieceElasticStrengthRatio', [5, -1, 80]) in calls
    assert ('SetPatternPieceElasticStrength', [5, -1, 10.0]) in calls
    assert ('SetPatternStrengthen', [5, True]) in calls
    styles = [args[1] for name, args in calls if name == 'SetArrangementShapeStyle']
    assert styles == ['Flat', 'Curved']  # toggle realises the position and ends on the style
    assert ('SetArrangementPosition', [5, 1, 10, 3]) in calls


def test_layer_clone_reads_the_new_index_from_the_count(tmp_path):
    import asyncio

    from md_draft import MD

    class Session(_FakeSession):
        def __init__(self):
            super().__init__(batch_error=False)

        def batch_values(self, calls):
            values = {'n0': 7, 'n1': 8, 'name': 'Front'}
            return {call['id']: values.get(call['id']) for call in calls}

    p = Panel('Front', 'f', RECT)
    p.index = 3
    out = asyncio.run(
        __import__('md_draft').layer_clone(MD(Session(), 1, recovery_dir=tmp_path), p, under=True)
    )
    assert out == {'index': 7, 'name': 'Front'}


def test_partial_seam_arguments_follow_md_overloads():
    from md_draft import seam_args

    a, b = Panel('A', 'f', RECT), Panel('B', 'f', RECT)
    a.index, b.index = 0, 1
    assert seam_args(a, 'right', b, 'left', True, ((0.0, 0.5), (0.5, 1.0))) == [
        0,
        1,
        0.0,
        0.5,
        True,
        1,
        3,
        0.5,
        1.0,
        False,
    ]
    b.child['p'] = 7  # internal shape on b: outline side stays first
    args = seam_args(a, 'right', b, ('int', 'p', 0), False, ((0.0, 1.0), (0.2, 0.8)))
    assert args == [0, 1, 0.0, 1.0, True, 1, 7, 0, 0.2, 0.8, True]
    args = seam_args(b, ('int', 'p', 0), a, 'right', True, ((0.2, 0.8), (0.0, 1.0)))
    assert args == [0, 1, 0.0, 1.0, False, 1, 7, 0, 0.2, 0.8, True]


def test_check_seams_compares_partial_portions():
    tall = Panel('Tall', 'f', RECT)  # 'right' is 300 mm
    short = Panel(
        'Short',
        'f',
        [
            ('bottom', 'line', [(0, 0)]),
            ('right', 'line', [(200, 0)]),
            ('top', 'line', [(200, 150)]),
            ('left', 'line', [(0, 150)]),
        ],
    )
    check_seams([(tall, 'right', short, 'left', True, ((0.0, 0.5), (0.0, 1.0)))])
    with pytest.raises(ValueError, match='mismatch'):
        check_seams([(tall, 'right', short, 'left', True, ((0.0, 0.8), (0.0, 1.0)))])
    with pytest.raises(ValueError, match='start < end'):
        check_seams([(tall, 'right', short, 'left', True, ((0.6, 0.2), (0.0, 1.0)))])


def _batch_session(values_by_function):
    class Session(_FakeSession):
        def __init__(self):
            super().__init__(batch_error=False)

        def batch_values(self, calls):
            return {call['id']: values_by_function.get(call['function']) for call in calls}

    return Session()


def test_sew_all_uses_partial_sewing_for_ranged_seams(tmp_path):
    import asyncio

    from md_draft import MD, sew_all

    a, b = Panel('A', 'f', RECT), Panel('B', 'f', RECT)
    a.index, b.index = 0, 1
    session = _batch_session({'AddSeamlinePairGroup': True, 'AddSeamlinePairGroupPartial': 0})
    asyncio.run(
        sew_all(
            MD(session, 1, recovery_dir=tmp_path),
            [
                (a, 'right', b, 'left'),
                (a, 'top', b, 'top', True, ((0.25, 0.75), (0.25, 0.75))),
            ],
        )
    )
    calls = session.calls[0][1]['calls']
    assert [c['function'] for c in calls] == ['AddSeamlinePairGroup', 'AddSeamlinePairGroupPartial']
    assert calls[0]['expect'] is True and calls[1]['expect'] == 0


def test_button_pairs_place_fasten_and_report(tmp_path):
    import asyncio
    import json as _json

    from md_draft import MD, button_pairs

    a, b = Panel('L', 'f', RECT), Panel('R', 'f', RECT)
    a.index, b.index = 0, 10
    placed = _json.dumps({'status': 'success', 'createdCount': 2, 'skippedCount': 0})
    info = _json.dumps(
        {
            'pairs': [
                {
                    'headName': 'B1',
                    'holeName': 'H1',
                    'fastened': True,
                    'reason': 'ALREADY_FASTENED',
                    'separation': 46.47,
                }
            ]
        }
    )
    session = _batch_session(
        {'DistributeButtonPairsOnEdge': placed, 'FastenButtons': 2, 'GetButtonPairInfoAsJson': info}
    )
    out = asyncio.run(
        button_pairs(
            MD(session, 1, recovery_dir=tmp_path),
            a,
            'right',
            b,
            'left',
            count=2,
            buttonholeWidth=18.0,
            buttonholeHeight=4.0,
        )
    )
    assert out['created'] == 2 and out['fastened'] == 2 and out['pairs'][0][-1] == 46.5
    call = session.calls[0][1]['calls'][0]
    assert call['args'][:8] == [0, 1, 10, 3, 12.0, 2, 60.0, 60.0]
    assert call['args'][8]['fields'] == {'buttonholeWidth': 18.0, 'buttonholeHeight': 4.0}
    with pytest.raises(ValueError, match='together'):
        asyncio.run(
            button_pairs(
                MD(session, 1, recovery_dir=tmp_path),
                a,
                'right',
                b,
                'left',
                count=2,
                buttonholeWidth=18.0,
            )
        )
    failed = _json.dumps({'status': 'failed', 'reason': 'SAME_PATTERN', 'message': 'x'})
    session = _batch_session({'PlaceButtonPairsOnEdge': failed, 'GetButtonPairInfoAsJson': info})
    with pytest.raises(RuntimeError, match='SAME_PATTERN'):
        asyncio.run(
            button_pairs(
                MD(session, 1, recovery_dir=tmp_path), a, 'right', a, 'left', at=[50], fasten=False
            )
        )
    with pytest.raises(ValueError):
        asyncio.run(
            button_pairs(
                MD(session, 1, recovery_dir=tmp_path), a, 'right', b, 'left', count=2, bogus=1
            )
        )


def test_view_images_use_measured_argument_order(tmp_path):
    import asyncio

    from md_draft import MD, STD_VIEWS, view_images

    session = _batch_session({'ExportStdViewImage': '{}'})
    paths = asyncio.run(
        view_images(
            MD(session, 1, recovery_dir=tmp_path),
            tmp_path,
            views=('front', 'back'),
            width=640,
            height=900,
        )
    )
    calls = session.calls[0][1]['calls']
    assert [c['args'][0] for c in calls] == [STD_VIEWS['front'], STD_VIEWS['back']] == [2, 8]
    assert calls[0]['args'][2:] == [100, 640, 900, False]
    assert paths['front'].name == 'review_front.png'


def test_replace_fabric_reapplies_the_look(tmp_path, monkeypatch):
    import asyncio

    import md_draft
    from md_draft import MD, replace_fabric

    monkeypatch.setattr(md_draft, 'WORK', tmp_path)
    preset = tmp_path / 'shell.zfab'
    preset.write_bytes(b'x')
    session = _batch_session({'ReplaceFabric': True})
    asyncio.run(
        replace_fabric(
            MD(session, 1, recovery_dir=tmp_path), 3, (str(preset), '#202024'), 'Jacket', 'shell'
        )
    )
    calls = session.calls[0][1]['calls']
    assert [c['function'] for c in calls][:2] == ['ReplaceFabric', 'SetFabricNameW']
    assert calls[0]['args'] == [3, str(preset)]
    assert any(c['function'] == 'SetBaseTextureMapImageGivenFilePathW' for c in calls)
