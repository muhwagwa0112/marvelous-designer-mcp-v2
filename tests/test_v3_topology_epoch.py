from types import SimpleNamespace

import pytest

from marvd_mcp.native_runtime import NativeSession


@pytest.mark.parametrize(
    'result, expected',
    [
        ({'native_started': True, 'transport_state': 'responded', 'effect_state': 'applied'}, 5),
        ({'native_started': False, 'transport_state': 'uncertain', 'effect_state': 'unknown'}, 5),
        ({'native_started': False, 'transport_state': 'responded', 'effect_state': 'none'}, 4),
    ],
)
def test_structural_native_outcomes_invalidate_refs_but_rejected_calls_do_not(result, expected):
    session = SimpleNamespace(topology_epoch=4)
    NativeSession._advance_topology_epoch(session, {'invalidates_topology': True}, result)
    assert session.topology_epoch == expected
