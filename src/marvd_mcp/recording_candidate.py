"""Server-side interpretation of an authenticated animation_layer_recorded result.

Callers must authenticate the installed contract's request/receipt before using
this helper. The kernel owns the covering-layer predicate; layer metadata never
establishes exact sample coverage, continuity, topology or changing geometry.
"""

from __future__ import annotations

import math
from copy import deepcopy

from .shared.protocol import sha256, strict_uuid


def _ranges(value):
    if type(value) is not list or len(value) > 16:
        raise ValueError('RECORDING_CANDIDATE_LAYER_METADATA_INVALID')
    result = []
    for pair in value:
        if (
            type(pair) not in (list, tuple)
            or len(pair) != 2
            or any(type(frame) not in (int, float) or not math.isfinite(frame) for frame in pair)
        ):
            raise ValueError('RECORDING_CANDIDATE_LAYER_METADATA_INVALID')
        result.append(list(pair))
    return result


def recording_layer_candidate(observation, requested_range, *, request_id, contract_sha256):
    strict_uuid(request_id)
    sha256(contract_sha256)
    if (
        type(observation) is not dict
        or observation.get('adapter') != 'animation_layer_recorded'
        or observation.get('requested_range') != requested_range
    ):
        raise ValueError('RECORDING_CANDIDATE_REQUEST_MISMATCH')
    before = _ranges(observation.get('layer_ranges_before'))
    after = _ranges(observation.get('layer_ranges_after'))
    declared_changed = _ranges(observation.get('changed_layer_ranges'))
    covering = _ranges(observation.get('covering_layers'))
    if not after or before == after or not covering:
        raise ValueError('RECORDING_CANDIDATE_NEW_LAYER_UNOBSERVED')
    # Multiset subtraction retains multiplicity. An unchanged avatar layer
    # cannot substitute for a changed/new recording layer with the same span.
    unmatched, changed = list(before), []
    for pair in after:
        if pair in unmatched:
            unmatched.remove(pair)
        else:
            changed.append(pair)
    if declared_changed != changed:
        raise ValueError('RECORDING_CANDIDATE_CHANGED_LAYERS_MISMATCH')
    remaining = list(changed)
    for pair in covering:
        if pair not in remaining or pair[1] < pair[0]:
            raise ValueError('RECORDING_CANDIDATE_COVERING_LAYER_NOT_NEW')
        remaining.remove(pair)
    # Do not invent another endpoint tolerance here. This authenticated field
    # was produced by the installed native contract, not caller declarations.
    # A freshly exported authored cache must independently prove every sample.
    return {
        'state': 'recording_candidate',
        'provenance': 'authenticated_same_call_animation_layer_recorded_contract',
        'request_id': request_id,
        'contract_sha256': contract_sha256,
        'requested_range': deepcopy(requested_range),
        'changed_layer_ranges': deepcopy(changed),
        'covering_layers': deepcopy(covering),
        'sample_coverage_state': 'pending_authored_usd_cache',
        'exact_sample_coverage_verified': False,
        'recording_complete': False,
        'animation_complete': False,
    }
