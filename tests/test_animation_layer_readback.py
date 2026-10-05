"""Scripted native layer inventories; no recording or MD execution."""

import sys
from types import SimpleNamespace

import pytest
import test_candidate_profile_v4

# Shared pytest fixture, registered in this module under its own name.
plugin = test_candidate_profile_v4.plugin


@pytest.mark.parametrize(
    'after,matched',
    [
        ([(0.0, 0.99999), (0.0, 985.0)], False),
        ([(0.0, 985.0)], False),
        ([(0.0, 985.0), (0.0, 985.0)], True),
    ],
)
def test_existing_avatar_range_cannot_certify_new_recording(plugin, monkeypatch, after, matched):
    state = {'ranges': [(0.0, 985.0)]}

    def layer(index):
        return state['ranges'][index]

    monkeypatch.setitem(
        sys.modules, 'utility_api', SimpleNamespace(GetAnimationLayerFrameRange=layer)
    )
    operation = {
        'kind': 'api',
        'module': 'utility_api',
        'function': 'RunAnimationRecording',
        'args': [0.0, 2.0],
        'kwargs': {},
    }
    readback = plugin._prepare_postcondition(
        operation, {'postcondition_adapter': 'animation_layer_recorded'}, {}
    )
    state['ranges'] = after
    assert readback(None)['matched'] is matched
