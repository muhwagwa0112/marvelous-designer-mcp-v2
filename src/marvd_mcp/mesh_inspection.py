"""Named read-only mesh-count/type acquisition; no interpretation or retopology claim."""

import re

from .contracts import runtime_fingerprint
from .scene.snapshots import resolve_ref, snapshot_hash
from .shared.codec import NativeCodec, canonical_bytes, digest

CAPABILITY = 'api.pattern_api.GetMeshCountByType'
SIGNATURES = [
    'GetMeshCountByType(*args, **kwargs)',
    '1. GetMeshCountByType(arg0: int) -> Dict[str, str]',
    '2. GetMeshCountByType(arg0: str) -> Dict[str, str]',
]


def mesh_inspection_bindings(runtime, *, profile_id):
    if (
        runtime.get('md_build') not in {'2026.1.149.58486', '2026.1.263.59265'}
        or runtime.get('python_abi') != 'cpython-311'
    ):
        raise ValueError('MESH_INSPECTION_RUNTIME_UNQUALIFIED')
    fingerprint = runtime_fingerprint(runtime)
    rows = [
        f
        for f in runtime.get('modules', {}).get('pattern_api', {}).get('functions', [])
        if f.get('name') == 'GetMeshCountByType'
    ]
    if not fingerprint or len(rows) != 1 or rows[0].get('signatures') != SIGNATURES:
        raise ValueError('MESH_INSPECTION_SIGNATURE_CHANGED')
    binding = {
        'profile_id': profile_id,
        'kind': 'api',
        'module': 'pattern_api',
        'function': 'GetMeshCountByType',
        'workflow': None,
        'signature': 'GetMeshCountByType(arg0: int) -> Dict[str, str]',
        'observed_signatures': list(SIGNATURES),
        'effects': ['scene_read'],
        'return_rule': 'GetterValue',
        'paths': [],
        'preconditions': ['target_resolved'],
        'required_postconditions': [],
        'validators': [{'argument': 'arg0', 'minimum': 0}],
        'runtime_fingerprint': fingerprint,
        'source': (
            'authenticated runtime catalog 4f695d04-2657-4b2b-9b83-559a9825ffa9; '
            'SHA256 3c5c7b6d0472c1ee703d96da23e71e1c3c8c496fcd59edd60e5763f408039c76'
            if runtime['md_build'] == '2026.1.263.59265'
            else '478 authenticated runtime catalog receipt 2abb2021-5529-4792-8318-4ddf8951f5ad; '
            'SHA256 ef7451d285677fb2553a1adbdd9d8982e404f32642dab93f1ce5838b9f3e29c1'
        ),
        'scope': (
            'raw Dict[str,str] for a resolved current pattern index; no key/count/type semantics '
            'or applied retopology proof'
        ),
    }
    binding['contract_sha256'] = digest(binding)
    return {CAPABILITY: binding}


def inspect_mesh_counts(session, pattern_ref):
    with session.writer():
        observed = session.inspect()
        if observed.source is not session:
            raise ValueError('MESH_INSPECTION_SNAPSHOT_SOURCE_MISMATCH')
        before = observed.value
        session_scope = (
            session.bridge.session_id,
            session.document_id,
            session.document_generation,
        )
        target = resolve_ref(before, pattern_ref)
        if (
            before['document_id'] != session.document_id
            or before['instance'] != session.instance.to_dict()
            or target.get('topology_epoch') != before['topology_epoch']
        ):
            raise ValueError('MESH_INSPECTION_TARGET_SCOPE_MISMATCH')
        installed = session.bridge.bindings.get(CAPABILITY)
        if not isinstance(installed, dict):
            raise ValueError('MESH_INSPECTION_BINDING_UNAVAILABLE')
        expected = mesh_inspection_bindings(
            session._runtime_snapshot, profile_id=installed['profile_id']
        )[CAPABILITY]
        if (
            installed != expected
            or installed['runtime_fingerprint'] != before['runtime_fingerprint']
        ):
            raise ValueError('MESH_INSPECTION_BINDING_CHANGED')
        result = session.call(
            {
                'kind': 'api',
                'capability_id': CAPABILITY,
                'module': 'pattern_api',
                'function': 'GetMeshCountByType',
                'workflow': None,
                'args': [target['index']],
                'kwargs': {},
            },
            observed_preconditions=('target_resolved',),
            target_preconditions=session.target_guard(target, before),
        )
        if (
            result.get('transport_state') != 'responded'
            or result.get('api_outcome') != 'success'
            or result.get('postcondition_state') not in {'passed', 'not_applicable'}
            or result.get('effect_state') != 'none'
            or result.get('native_started') is not True
        ):
            raise ValueError(result.get('reason_code') or 'MESH_INSPECTION_READ_UNCONFIRMED')
        ref = result.get('receipt_ref')
        if (
            type(ref) is not dict
            or ref.get('request_id') != result.get('request_id')
            or type(ref.get('receipt_hash')) is not str
            or re.fullmatch('[0-9a-f]{64}', ref['receipt_hash']) is None
        ):
            raise ValueError('MESH_INSPECTION_SIGNED_RECEIPT_REFERENCE_REQUIRED')
        raw = NativeCodec().decode(result['result'])
        if (
            type(raw) is not dict
            or len(raw) > 256
            or any(type(k) is not str or type(v) is not str for k, v in raw.items())
            or len(canonical_bytes(raw)) > 65536
        ):
            raise ValueError('MESH_INSPECTION_RETURN_SCHEMA_CHANGED')
        after = session.inspect()
        if (
            (session.bridge.session_id, session.document_id, session.document_generation)
            != session_scope
            or after.source is not session
            or snapshot_hash(after.value) != snapshot_hash(before)
            or resolve_ref(after.value, pattern_ref) != target
        ):
            raise ValueError('MESH_INSPECTION_TARGET_CHANGED_DURING_READ')
        return {
            'status': 'observed',
            'snapshot': before,
            'pattern_ref': pattern_ref,
            'pattern_index': target['index'],
            'raw_mesh_count_by_type': raw,
            'native_receipts': [result],
            'signed_request_refs': [dict(ref)],
            'mesh_semantics_verified': False,
            'native_persistent_ids_verified': False,
            'retopology_applied_verified': False,
            'scope': (
                'one read-only native map; pattern ref is host snapshot-scoped, not a native '
                'persistent mesh ID'
            ),
        }
