"""Rebuild a qualification snapshot from verified native reads, without new wire fields."""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy

from ..contracts import runtime_fingerprint
from ..scene import collect_snapshot


def project_signed_snapshot(spec, receipts, commands, *, anchor, resolve):
    if not isinstance(anchor, Mapping) or not all(
        anchor.get(k) for k in ('document_id', 'instance', 'runtime_fingerprint')
    ):
        raise ValueError('TRUSTED_SNAPSHOT_ANCHOR_REQUIRED')
    required = {
        'patterns': 'workflow.list_patterns',
        'fabrics': 'workflow.list_fabrics',
        'scene_info': 'workflow.scene_info',
    }
    if (
        not isinstance(spec, Mapping)
        or not set(required) <= set(spec)
        or set(spec) - set(required) - {'runtime_manifest'}
    ):
        raise ValueError('SNAPSHOT_SELECTOR_FIELDS')
    capabilities = {**required, 'runtime_manifest': 'workflow.runtime_manifest'}
    values = {}
    correlated = []
    for key, selector in spec.items():
        if (
            not isinstance(selector, Mapping)
            or selector.get('source') != 'native_return'
            or selector.get('pointer') != ''
        ):
            raise ValueError('SNAPSHOT_REQUIRES_WHOLE_NATIVE_READ')
        matches = [
            (r, c)
            for r, c in zip(receipts, commands, strict=False)
            if r['request_id'] == selector.get('request_id')
        ]
        if len(matches) != 1:
            raise ValueError('SNAPSHOT_READ_MISSING_OR_DUPLICATE')
        receipt, command = matches[0]
        if command.request_view['operation']['capability_id'] != capabilities[key]:
            raise ValueError('SNAPSHOT_READ_CAPABILITY_MISMATCH')
        if receipt['document_id'] != anchor['document_id'] or dict(
            command.request_view['instance']
        ) != dict(anchor['instance']):
            raise ValueError('SNAPSHOT_IDENTITY_MISMATCH')
        if (
            receipt['native_entry_state'] != 'returned'
            or receipt['api_outcome'] != 'success'
            or receipt['operation_result']['native_started'] is not True
        ):
            raise ValueError('SNAPSHOT_READ_NOT_SUCCESSFUL')
        correlated.append(receipt)
        values[key] = resolve(selector)
    # Cached runtime identity is already sealed with the trusted checkpoint. If a
    # current native runtime read is supplied, it must confirm the same fingerprint.
    fingerprint = anchor['runtime_fingerprint']
    if (
        'runtime_manifest' in values
        and runtime_fingerprint(values['runtime_manifest']) != fingerprint
    ):
        raise ValueError('SNAPSHOT_RUNTIME_MISMATCH')
    if not isinstance(values['scene_info'], dict):
        raise ValueError('SNAPSHOT_SCENE_INFO_INVALID')
    if len({r['document_generation'] for r in correlated}) != 1:
        raise ValueError('SNAPSHOT_DOCUMENT_GENERATION_CHANGED')
    result = collect_snapshot(
        document_id=anchor['document_id'],
        instance=deepcopy(dict(anchor['instance'])),
        runtime_fingerprint=fingerprint,
        read=lambda workflow: values[workflow.removeprefix('list_')],
        observed_at='signed-read-reconstruction',
        source=project_signed_snapshot,
        level=anchor.get('level', 'attributes'),
        topology_epoch=0,
    ).value
    if 'document_observation' in anchor:
        scene = values['scene_info']
        path = scene.get('project_path')
        if 'project_path' not in scene:
            raise ValueError('SIGNED_PROJECT_PATH_MISSING')
        result['document_observation'] = {
            'original_path': path,
            'active_path': path,
            'dirty': None,
            'dirty_observed': False,
            'document_id': anchor['document_id'],
            'document_generation': correlated[0]['document_generation'],
            'artifact_id': None,
            'identity_limitation': (
                'managed session identity; same-path native reopen has no observed generation API'
            ),
            'manual_reopen_detected': False,
            'guard_scope': 'path+dirty-unobserved',
        }
    return result
