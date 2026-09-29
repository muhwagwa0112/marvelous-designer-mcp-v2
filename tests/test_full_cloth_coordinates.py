"""Bounded real callback/codec/parser tests; native transport is explicitly scripted."""

from types import SimpleNamespace
from uuid import uuid4

import pytest
import test_candidate_profile_v4
import test_simulation_export_geometry
from test_ipc_v4 import SECRET

from marvd_mcp.cloth_geometry import CAPABILITY, acquire_cloth_obj_pair, parse_cloth_coordinates
from marvd_mcp.shared.cloth_coordinates import MAX_CLOTH_VERTICES
from marvd_mcp.shared.codec import MAX_BYTES, NativeCodec, canonical_bytes, digest
from marvd_mcp.shared.protocol import signed

# Shared pytest fixtures, registered in this module under their own names.
plugin = test_candidate_profile_v4.plugin
setup = test_simulation_export_geometry.setup

OP = {
    'kind': 'api',
    'module': 'utility_api',
    'function': 'GetClothPositions',
    'capability_id': CAPABILITY,
    'workflow': None,
    'args': [[]],
    'kwargs': {},
}
BINDING = {
    'kind': 'api',
    'module': 'utility_api',
    'function': 'GetClothPositions',
    'workflow': None,
    'return_rule': 'GetterValue',
    'effects': ['scene_read'],
    'required_postconditions': ['cloth_positions_sampled'],
}
XYZ = [0.0, 0.0, 0.0, 100.0, 0.0, 0.0, 0.0, 150.0, 0.0, 0.0, 0.0, 2.0]


def sdk(plugin, monkeypatch, arrays):
    calls = []
    values = iter(arrays)

    def getter(buffer):
        calls.append(True)
        buffer.extend(next(values))

    api = SimpleNamespace(GetClothPositions=getter)
    original = plugin.importlib.import_module
    monkeypatch.setattr(
        plugin.importlib,
        'import_module',
        lambda name, *a, **k: api if name == 'utility_api' else original(name, *a, **k),
    )
    return api, calls


def execute(plugin, api, request_id=None):
    observe = plugin._prepare_postcondition(OP, BINDING, {})
    return plugin._evaluate_call(
        {'request_id': request_id or str(uuid4()), 'operation': OP},
        BINDING,
        lambda: api.GetClothPositions([]),
        observe,
        NativeCodec(),
    )


def test_callback_produces_all_before_after_values_and_compatible_summary(plugin, monkeypatch):
    api, calls = sdk(plugin, monkeypatch, [XYZ, XYZ, XYZ])
    result = execute(plugin, api)
    parsed = parse_cloth_coordinates(result)
    obs = NativeCodec().decode(result['result'])['postcondition']
    assert len(calls) == 3 and len(parsed.after) == 4 and parsed.before == parsed.after
    assert list(parsed.after[-1]) == XYZ[-3:] and obs['sample_head'] == XYZ[:9]
    assert obs['coordinate_count'] == 12 and obs['positions_sha256'] == digest(XYZ)
    assert parsed.read_stable and not obs['temporal_vertex_identity_verified']


@pytest.mark.parametrize(
    'bad,reason',
    [
        ([1.0], 'TRIPLETS'),
        ([0.0, 0.0, float('nan')], 'NONFINITE'),
        ([0.0, True, 0.0], 'INVALID'),
        ([0.0] * ((MAX_CLOTH_VERTICES + 1) * 3), 'LIMIT'),
    ],
)
def test_invalid_pre_read_refused_before_requested_getter(plugin, monkeypatch, bad, reason):
    _, calls = sdk(plugin, monkeypatch, [bad])
    with pytest.raises(ValueError, match=reason):
        plugin._prepare_postcondition(OP, BINDING, {})
    assert len(calls) == 1


def test_invalid_post_read_preserves_native_outcome_but_not_observation(plugin, monkeypatch):
    api, _ = sdk(plugin, monkeypatch, [XYZ, XYZ, [float('inf'), 0.0, 0.0]])
    result = execute(plugin, api)
    assert result['native_started'] and result['api_outcome'] == 'success'
    assert result['postcondition_state'] == 'unavailable'
    with pytest.raises(ValueError, match='UNCONFIRMED'):
        parse_cloth_coordinates(result)


def test_unstable_read_retained_but_not_claimed_stable(plugin, monkeypatch):
    changed = [x + 1 for x in XYZ]
    api, _ = sdk(plugin, monkeypatch, [XYZ, XYZ, changed])
    parsed = parse_cloth_coordinates(execute(plugin, api))
    assert not parsed.read_stable and parsed.before != parsed.after


@pytest.mark.parametrize(
    'fault', ['digest', 'head', 'count', 'drop_values', 'claimed_units', 'claimed_stable']
)
def test_parser_recomputes_complete_data_not_metadata(plugin, monkeypatch, fault):
    api, _ = sdk(plugin, monkeypatch, [XYZ, XYZ, XYZ])
    result = execute(plugin, api)
    decoded = NativeCodec().decode(result['result'])
    obs = decoded['postcondition']
    if fault == 'digest':
        obs['positions_sha256'] = '0' * 64
    if fault == 'head':
        obs['sample_head'] = [9.0] * 9
    if fault == 'count':
        obs['vertex_count'] = 3
    if fault == 'drop_values':
        obs.pop('positions_xyz')
    if fault == 'claimed_units':
        obs['absolute_units_verified'] = True
    if fault == 'claimed_stable':
        obs['before_positions_xyz'][0][0] = 2.0
    result['result'] = NativeCodec().encode(decoded)
    with pytest.raises(ValueError):
        parse_cloth_coordinates(result)


def test_maximum_observation_fits_signed_protocol_budget(plugin, monkeypatch):
    full = [1.2345678901234567e100, -1.2345678901234567e-100, 2.0] * MAX_CLOTH_VERTICES
    api, _ = sdk(plugin, monkeypatch, [full, full, full])
    result = execute(plugin, api)
    assert len(parse_cloth_coordinates(result).after) == MAX_CLOTH_VERTICES
    assert len(canonical_bytes(signed({'operation_result': result}, SECRET))) < MAX_BYTES


def test_observation_byte_limit_is_fail_closed(plugin, monkeypatch):
    monkeypatch.setattr('marvd_mcp.shared.cloth_coordinates.MAX_CLOTH_OBSERVATION_BYTES', 64)
    api, _ = sdk(plugin, monkeypatch, [XYZ, XYZ, XYZ])
    result = execute(plugin, api)
    assert result['postcondition_state'] == 'unavailable'


@pytest.mark.parametrize(
    'fault', [None, 'between_reads', 'within_read', 'foreign_receipt', 'sample_only']
)
def test_signed_native_obj_pair_real_callback_and_authentication(setup, plugin, monkeypatch, fault):
    session, observer = setup
    binding = {**BINDING, 'runtime_fingerprint': 'a' * 64, 'contract_sha256': 'd' * 64}
    session.bridge.bindings[CAPABILITY] = binding
    changed = [x + 1 for x in XYZ]
    arrays = [XYZ] * 6
    if fault == 'between_reads':
        arrays = [XYZ] * 3 + [changed] * 3
    if fault == 'within_read':
        arrays = [XYZ, XYZ, changed] + [changed] * 3
    api, _ = sdk(plugin, monkeypatch, arrays)
    original = session.call

    def call(operation, **kwargs):
        if operation['function'] != 'GetClothPositions':
            return original(operation, **kwargs)
        session.calls.append(operation)
        request = signed(
            {
                **session.h.request(),
                'session_id': session.bridge.session_id,
                'operation': operation,
            },
            SECRET,
        )
        fields = {
            'job_id': session.bridge.job_context['job_id'],
            'step_id': CAPABILITY,
            'permit_id': str(uuid4()),
            'document_generation': 3,
        }

        def trigger(request_id, budget):
            with session.h.port.claim(request_id) as claimed:
                result = execute(plugin, api, request_id)
                result['evidence_origin'] = 'scripted'
                if fault == 'sample_only':
                    decoded = NativeCodec().decode(result['result'])
                    decoded['postcondition'].pop('positions_xyz')
                    result['result'] = NativeCodec().encode(decoded)
                session.h.port.write_receipt(claimed, result)

        session.h.client.trigger = trigger
        result = session.h.publish(request, fence_fields=fields)
        if fault == 'foreign_receipt':
            session.bridge.job_context['job_id'] = str(uuid4())
        return result

    session.call = call
    if fault:
        reason = {
            'between_reads': 'CHANGED_DURING_EXPORT',
            'within_read': 'READ_UNSTABLE',
            'foreign_receipt': 'RECEIPT_SCOPE_MISMATCH',
            'sample_only': 'FULL_TRIPLETS',
        }[fault]
        with pytest.raises(ValueError, match=reason):
            acquire_cloth_obj_pair(observer)
    else:
        pair = acquire_cloth_obj_pair(observer)
        assert pair['native_positions_xyz'] == pair['export_geometry']['mesh']['vertices']
        assert pair['vertex_counts_equal'] and pair['read_stable_across_export']
        assert not pair['correspondence_verified'] and not pair['absolute_units_verified']
        assert pair['before_read']['receipt_hash'] and pair['after_read']['receipt_hash']
        assert len(session.calls) == 3 and pair['collisions_clear'] is None
