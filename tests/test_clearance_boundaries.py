"""Known solids distinguish exterior, containment and unresolved contact."""

import pytest

from marvd_mcp.artifacts.clearance import observe_clearance


def obj(path, points, faces):
    path.write_text(
        ''.join('v ' + ' '.join(map(str, row)) + '\n' for row in points)
        + ''.join('f ' + ' '.join(str(i + 1) for i in row) + '\n' for row in faces),
        encoding='utf-8',
    )
    return path


@pytest.mark.parametrize('x,expected', [(2.0, True), (0.5, False), (1.0, None)])
def test_closed_cube_exterior_containment_and_contact(tmp_path, x, expected):
    avatar = obj(
        tmp_path / 'avatar.obj',
        [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1)],
        [
            (0, 2, 1),
            (0, 3, 2),
            (4, 5, 6),
            (4, 6, 7),
            (0, 1, 5),
            (0, 5, 4),
            (1, 2, 6),
            (1, 6, 5),
            (2, 3, 7),
            (2, 7, 6),
            (3, 0, 4),
            (3, 4, 7),
        ],
    )
    cloth = obj(tmp_path / 'cloth.obj', [(x, 0.2, 0.2), (x, 0.3, 0.2), (x, 0.2, 0.3)], [(0, 1, 2)])
    result = observe_clearance(cloth, avatar, clearance=0.001, same_coordinate_frame=True)
    assert result['collision_clear'] is expected


@pytest.mark.parametrize('collapsed_position,expected', [((0, 0, 0), True), ((3, 0.3, 0.3), None)])
def test_zero_area_primitives_remain_in_surface_distance_checks(
    tmp_path, collapsed_position, expected
):
    vertices = [
        (0, 0, 0),
        (1, 0, 0),
        (1, 1, 0),
        (0, 1, 0),
        (0, 0, 1),
        (1, 0, 1),
        (1, 1, 1),
        (0, 1, 1),
    ]
    vertices.extend([collapsed_position, collapsed_position])
    avatar = obj(
        tmp_path / 'avatar.obj',
        vertices,
        [
            (0, 2, 1),
            (0, 3, 2),
            (4, 5, 6),
            (4, 6, 7),
            (0, 1, 5),
            (0, 5, 4),
            (1, 2, 6),
            (1, 6, 5),
            (2, 3, 7),
            (2, 7, 6),
            (3, 0, 4),
            (3, 4, 7),
            (0, 8, 9),
        ],
    )
    cloth = obj(tmp_path / 'cloth.obj', [(2, 0.2, 0.2), (2, 0.3, 0.2), (2, 0.2, 0.3)], [(0, 1, 2)])
    result = observe_clearance(cloth, avatar, clearance=0.001, same_coordinate_frame=True)
    assert result['zero_area_primitives']['avatar_source_face_indices'] == [12]
    assert result['collision_clear'] is expected


def test_two_panels_can_touch_at_end_of_matched_open_edge():
    from marvd_mcp.geometry.surface_clearance import _Budget, _Mesh, _pairs

    def panel(tip, back):
        return _Mesh(dict(vertices=[(0, 0, 0), (0, 1, 0), tip, back], faces=[(0, 1, 2), (0, 2, 3)]))

    first = panel((-1, 0, 0), (-1, -1, 0))
    second = panel((1, 0, 1), (1, -1, 1))
    budget = _Budget(1000)
    assert _pairs(first, second, budget, shared_boundaries=True) is None
    assert budget.border > 0


@pytest.mark.parametrize(
    "direction,matched,point_only", [(1, True, False), (-1, True, True), (-1, False, False)]
)
def test_border_endpoint_requires_known_seam_and_disjoint_cut_directions(
    direction, matched, point_only
):
    from marvd_mcp.geometry.surface_clearance import _Budget, _Mesh, _only_border_endpoint

    def triangle(p, q):
        return _Mesh(dict(vertices=[(0, 0, 0), p, q], faces=[(0, 1, 2)])).triangles[0]

    first = triangle((1, 1, 0), (1, -1, 0))
    second = triangle((direction, 0, 1), (direction, 0, -1))
    assert (
        _only_border_endpoint(first, second, {(0, 0)} if matched else set(), _Budget(1000))
        is point_only
    )
