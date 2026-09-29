"""Plan integration and refusal controls; scripted backends are not native evidence."""

import math
from copy import deepcopy

import pytest
from test_v3_workflows import ScriptedRuntime, edits

from marvd_mcp.dimension_plan import compile_moves, points_match
from marvd_mcp.scene.snapshots import snapshot_hash
from marvd_mcp.shared.codec import digest
from marvd_mcp.shared.pattern_dimension import validate_polygon
from marvd_mcp.workflows.planner import compile_edit_plan_v2
from marvd_mcp.workflows.runner import WorkflowRunner

POINTS = [[0.0, 0.0], [100.0, 0.0], [100.0, 150.0], [0.0, 150.0]]
RESIZE = {'kind': 'resize', 'pattern_ref': 'front', 'width_mm': 110.0, 'height_mm': 160.0}


@pytest.mark.parametrize('width,height', [(110, 160), (60, 80), (200, 300), (100, 150)])
def test_resize_compiles_all_bounded_convex_intermediates(width, height):
    current = deepcopy(POINTS)
    moves = compile_moves(current, {**RESIZE, 'width_mm': width, 'height_mm': height})
    for move in moves:
        assert move['before_points'] == current
        assert 0.001 < math.dist(current[move['point_index']], move['position_mm']) <= 20
        current[move['point_index']] = move['position_mm']
        validate_polygon(current)
        assert current == move['after_points']
    assert points_match(current, [[0, 0], [width, 0], [width, height], [0, height]])


@pytest.mark.parametrize('value', [0, -1, True, float('nan'), float('inf')])
def test_invalid_dimensions_fail_before_a_plan(value):
    with pytest.raises(ValueError):
        compile_moves(POINTS, {**RESIZE, 'width_mm': value})


class DimensionBackend(ScriptedRuntime):
    def __init__(self):
        super().__init__()
        self.points = deepcopy(POINTS)
        self.fail_move = False
        self.state['patterns'][0].update(information=deepcopy(self.points), area=15000.0)

    def observe_plan_geometry(self, edits, snapshot):
        return {
            'front': {
                'points': deepcopy(self.points),
                'unit': 'mm',
                'snapshot_sha256': snapshot_hash(snapshot),
                'receipts': [],
            }
        }

    def inspect_dimension_target(self, ref):
        return {
            **self.inspect_target(ref),
            'dimension_points': deepcopy(self.points),
            'dimension_input_sha256': digest(self.points),
        }

    def execute_dimension_step(self, step, checkpoint, observed):
        assert checkpoint['valid'] and points_match(
            observed['dimension_points'], step['before_points']
        )
        self.calls.append(deepcopy(step))
        if self.fail_move:
            return {
                'api_outcome': 'unknown',
                'effect_state': 'unknown',
                'reason_code': 'REQUEST_UNCERTAIN',
            }
        action = step['action']
        self.points[action['point_index']] = deepcopy(action['position_mm'])
        self.state['patterns'][0]['information'] = deepcopy(self.points)
        self.state['patterns'][0]['area'] = (
            abs(
                sum(
                    a[0] * b[1] - b[0] * a[1]
                    for a, b in zip(self.points, self.points[1:] + self.points[:1], strict=False)
                )
            )
            / 2
        )
        return {
            'api_outcome': 'success',
            'effect_state': 'applied',
            'postcondition_state': 'passed',
        }


def test_public_intent_needs_native_geometry_and_rejects_lowered_point_payload():
    backend = DimensionBackend()
    intent = compile_edit_plan_v2(backend.state, [RESIZE])
    assert intent['blockers'] == ['DIMENSION_OBSERVATION_REQUIRED:front']
    with pytest.raises(ValueError, match='Unsupported edit'):
        compile_edit_plan_v2(
            backend.state,
            [
                {
                    'kind': 'move_dimension_point',
                    'pattern_ref': 'front',
                    'point_index': 1,
                    'position_mm': [110, 0],
                }
            ],
        )


def test_resize_advances_actual_state_between_rename_fabric_and_save(tmp_path):
    backend = DimensionBackend()
    runner = WorkflowRunner(backend, tmp_path / 'plans', b's' * 32)
    sequence = [edits()[0], RESIZE, edits()[1]]
    sealed = runner.seal_plan(sequence, output_path='D:/owned/resized.zprj')
    result = runner.apply_plan(sealed['plan_id'], approval_sha256=sealed['approval_sha256'])
    assert result['status'] == 'completed', result
    assert points_match(backend.points, [[0, 0], [110, 0], [110, 160], [0, 160]])
    assert backend.checkpoints == 1
    assert result['observed_after']['patterns'][0]['information'] == backend.points
    assert result['observed_after']['patterns'][0]['area'] == 17600
    assert backend.calls[-1]['expected_before']['name'] == 'Bodice'
    count = len(backend.calls)
    with pytest.raises(ValueError, match='ALREADY_CLAIMED'):
        runner.apply_plan(sealed['plan_id'], approval_sha256=sealed['approval_sha256'])
    assert len(backend.calls) == count


def test_geometry_change_invisible_to_regular_snapshot_refuses_before_checkpoint(tmp_path):
    backend = DimensionBackend()
    runner = WorkflowRunner(backend, tmp_path / 'plans', b's' * 32)
    sealed = runner.seal_plan([RESIZE])
    backend.points[1][0] += 2  # Keep the scripted regular snapshot unchanged.
    result = runner.apply_plan(sealed['plan_id'], approval_sha256=sealed['approval_sha256'])
    assert result['reason_code'] == 'DIMENSION_GEOMETRY_STALE'
    assert backend.checkpoints == 0 and not backend.calls


def test_uncertain_move_never_runs_later_points(tmp_path):
    backend = DimensionBackend()
    runner = WorkflowRunner(backend, tmp_path / 'plans', b's' * 32)
    sealed = runner.seal_plan([RESIZE])
    backend.fail_move = True
    result = runner.apply_plan(sealed['plan_id'], approval_sha256=sealed['approval_sha256'])
    assert result['status'] == 'unknown_outcome'
    assert result['reason_code'] == 'REQUEST_UNCERTAIN' and len(backend.calls) == 1
