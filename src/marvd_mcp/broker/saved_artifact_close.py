"""Owned saved-copy close baseline: authentic save + raw import, never restored catalog."""

import hashlib
from pathlib import Path

from ..contracts import runtime_fingerprint
from ..fabric_checkpoint import material_properties, returned
from ..scene import collect_snapshot
from ..shared.codec import loads, verify
from .checkpoint_authority import persist_envelope, pin, require
from .continuation_history import classify_continuation_history
from .registered_recovery_evidence import read_registered_ref, scene_equal


def _ref(ref):
    path = Path(ref['path'])
    raw = path.read_bytes()
    require(
        not path.is_symlink()
        and len(raw) == ref['size']
        and hashlib.sha256(raw).hexdigest() == ref['sha256'],
        'SAVED_REFERENCE_CHANGED',
    )
    return loads(raw)


def _read_inputs(client, ownership, value, hc=None, session=None):
    continuation = _ref(value['continuation_ref'])['context_envelope']
    require(
        verify(continuation, client.secret)
        and continuation['kind'] == 'late_fixture_continuation'
        and continuation['instance'] == client.paths.instance.to_dict()
        and Path(continuation['authority_root']).resolve() == ownership.store.root.resolve(),
        'SAVED_CONTINUATION_SCOPE',
    )
    install = value['installation']
    install_refs = [r for r in continuation['validated_refs'] if _is_stage(r, 'install')]
    require(len(install_refs) == 1 and _ref(install_refs[0]) == install, 'SAVED_INSTALLATION_SCOPE')
    for ref in continuation['validated_refs']:
        p = Path(ref['path'])
        require(
            p.is_file()
            and p.stat().st_size == ref['size']
            and hashlib.sha256(p.read_bytes()).hexdigest() == ref['sha256'],
            'SAVED_ORIGINAL_INPUT_CHANGED',
        )
    history = classify_continuation_history(
        client=client,
        baseline=continuation,
        installation=install,
        host_control_refs=value['host_control_refs'],
        _terminal_context=hc,
        _terminal_session=session,
    )
    require(
        len(history.host_controls) == 2
        and sum('import_request_id' in h for h in history.host_controls) == 1,
        'SAVED_EXACT_TWO_CONTROLS_REQUIRED',
    )
    return continuation, history


def _is_stage(ref, name):
    p = Path(ref['path'])
    return p.name == 'receipt.json' and p.parent.parent.name == name


def _facts(session, client, ownership, inputs, hc=None):
    baseline, history = _read_inputs(client, ownership, inputs, hc, session)
    controls = history.host_controls
    control = next(x for x in controls if 'import_request_id' in x)
    full_control = _ref(control['control_ref'])
    source_manifest = Path(baseline['sealed_runtime']).parent / 'SOURCE_MANIFEST.json'
    require(
        hashlib.sha256(source_manifest.read_bytes()).hexdigest()
        == full_control['source_manifest_sha256'],
        'SAVED_SOURCE_MANIFEST_CHANGED',
    )
    native = list(history.native_rows)
    byid = {r['receipt']['request_id']: r for r in native}
    imported = byid[control['import_request_id']]
    artifact = control['artifact']
    require(imported['receipt']['job_id'] == control['job_id'], 'SAVED_IMPORT_JOB_CHANGED')
    plan_path = (
        Path(client.execution.database.path).parent / 'plans' / (inputs['plan_id'] + '.json')
    )
    from ..shared.protocol import strict_uuid

    strict_uuid(inputs['plan_id'])
    plan = loads(plan_path.read_bytes())
    require(
        verify(plan, client.secret)
        and plan['id'] == inputs['plan_id']
        and plan['apply_status'] == 'completed',
        'SAVED_COMPLETED_PLAN_REQUIRED',
    )
    save = byid.get(plan['save_result']['result']['request_id'])
    require(
        save is not None
        and save['receipt']['api_outcome'] == 'success'
        and save['receipt']['effect_state'] == 'applied'
        and save['receipt']['postcondition_state'] == 'passed'
        and plan['save_result']['valid'] is True
        and Path(plan['save_result']['path']).resolve() == Path(artifact['path']).resolve()
        and any(
            a['path'] == artifact['path'] and a['sha256'] == artifact['sha256']
            for a in save['receipt']['artifacts']
        ),
        'SAVED_AUTHENTIC_SAVE_REQUIRED',
    )
    job = ownership.store.status(save['receipt']['job_id'])
    require(
        job['kind'] == 'domain.plan'
        and job['state'] == 'completed'
        and job['result']['plan_id'] == plan['id']
        and job['request']['output_path'] == artifact['path']
        and job['request']['owned_fixture_ref'] == baseline['result']['fixture']['fixture_ref'],
        'SAVED_OUTPUT_JOB_SCOPE',
    )
    require(native.index(save) < native.index(imported), 'SAVED_IMPORT_BEFORE_SAVE')
    after = native[native.index(imported) + 1 :]
    # Full authenticated history includes revocations separately, never as native observations.
    require(
        after
        and all(
            set(session.bridge.bindings[r['command']['operation']['capability_id']]['effects'])
            == {'scene_read'}
            and r['receipt']['api_outcome'] == 'success'
            and r['receipt']['effect_state'] == 'none'
            for r in after
        ),
        'SAVED_LATER_MUTATION_OR_UNCERTAINTY',
    )
    original_after = [r for r in after if r['receipt']['job_id'] == control['job_id']]

    def last(cap):
        matches = [r for r in original_after if r['command']['operation']['capability_id'] == cap]
        require(matches, 'SAVED_POST_IMPORT_OBSERVATION_MISSING:' + cap)
        return matches[-1]

    scene_row = last('workflow.scene_info')
    patterns_row = last('workflow.list_patterns')
    fabrics_row = last('workflow.list_fabrics')
    scene = returned(scene_row['receipt']['operation_result'])
    patterns = returned(patterns_row['receipt']['operation_result'])
    fabrics = returned(fabrics_row['receipt']['operation_result'])
    require(
        Path(scene['project_path']).resolve() == Path(artifact['path']).resolve()
        and len(fabrics) == 1
        and fabrics[0]['index'] == 0
        and len(patterns) == 2,
        'SAVED_RAW_SCOPE_REQUIRED',
    )
    saved = plan['observed_after']
    saved_fabrics = {f['index']: f['name'] for f in saved['fabrics']}
    expected = sorted((p['name'], saved_fabrics[p['fabric_index']]) for p in saved['patterns'])
    actual = sorted((p['name'], fabrics[0]['name']) for p in patterns if p['fabric_index'] == 0)
    require(actual == expected, 'SAVED_RAW_ASSIGNMENTS_OR_NAMES_CHANGED')
    generation = patterns_row['receipt']['document_generation']
    document = patterns_row['receipt']['document_id']
    require(
        all(
            r['receipt']['document_id'] == document
            and r['receipt']['document_generation'] == generation
            for r in [scene_row, patterns_row, fabrics_row]
        )
        and session.document_id == document
        and session.document_generation == generation,
        'SAVED_CURRENT_DOCUMENT_SCOPE',
    )
    runtime_rows = [
        r
        for r in native[: native.index(imported)]
        if r['receipt']['job_id'] == control['job_id']
        and r['command']['operation']['capability_id'] == 'workflow.runtime_manifest'
    ]
    require(runtime_rows, 'SAVED_RUNTIME_OBSERVATION_REQUIRED')
    runtime = returned(runtime_rows[-1]['receipt']['operation_result'])
    snapshot = collect_snapshot(
        document_id=document,
        instance=session.instance.to_dict(),
        runtime_fingerprint=runtime_fingerprint(runtime),
        read=lambda name: patterns if name == 'list_patterns' else fabrics,
        observed_at='authenticated_raw_import',
        source=None,
    ).value
    snapshot['document_observation'] = {'document_generation': generation}
    entries = [
        e
        for e in baseline['result']['fixture']['fabric_checkpoint']['entries']
        if e['name'] == fabrics[0]['name']
    ]
    require(len(entries) == 1, 'SAVED_MATERIAL_REFERENCE_REQUIRED')
    entry = entries[0]
    info = byid[entry['information_receipt']['request_id']]
    require(
        material_properties(returned(info['receipt']['operation_result'])) == entry['properties'],
        'SAVED_MATERIAL_REFERENCE_CHANGED',
    )
    return {
        'status': 'verified_owned_saved_artifact',
        'baseline_kind': 'owned_saved_artifact',
        'inputs': inputs,
        'artifact': artifact,
        'scene': scene,
        'snapshot': snapshot,
        'material_properties': entry['properties'],
        'native_receipts': [pin(r) for r in native],
        'commands': list(history.commands),
        'host_controls': list(history.host_controls),
        'save_request_id': save['receipt']['request_id'],
        'import_request_id': imported['receipt']['request_id'],
        'current_instance': session.instance.to_dict(),
        'full_catalog_restoration_claimed': False,
        'global_trust_promoted': False,
        'plan_file_sha256': hashlib.sha256(plan_path.read_bytes()).hexdigest(),
    }


def prepare_saved_artifact_close(
    *, session, client, ownership, continuation_ref, host_control_refs, installation, plan_id
):
    """Read-only authentication plus NEW signed host baseline; no SDK or state repair."""
    from ..shared.fence import InstanceGuard

    guard = InstanceGuard.for_instance(session.instance.to_dict(), timeout_ms=0)
    acquired = guard.acquire()
    require(acquired.acquired and not acquired.abandoned, 'SAVED_GUARD_UNAVAILABLE')
    try:
        inputs = {
            'continuation_ref': continuation_ref,
            'host_control_refs': host_control_refs,
            'installation': installation,
            'plan_id': plan_id,
        }
        value = _facts(session, client, ownership, inputs)
        ref = persist_envelope(
            ownership.store.root / 'saved-artifact-close',
            'owned_saved_artifact_baseline',
            value,
            client.secret,
        )
        return {
            'status': value['status'],
            'saved_artifact_ref': ref,
            'sdk_calls': 0,
            'full_catalog_restoration_claimed': False,
        }
    finally:
        guard.release()


def verify_saved_artifact(
    *, session, client, ownership, saved_artifact_ref, _terminal_context=None
):
    original = read_registered_ref(
        saved_artifact_ref,
        client.secret,
        ownership.store.root / 'saved-artifact-close',
        'owned_saved_artifact_baseline',
    )['value']
    current = _facts(session, client, ownership, original['inputs'], _terminal_context)
    n = len(original['native_receipts'])
    count = 0 if _terminal_context is None else 5 * len(_terminal_context.job_ids)
    require(
        len(current['native_receipts']) == n + count
        and current['native_receipts'][:n] == original['native_receipts']
        and current['commands'][: len(original['commands'])] == original['commands']
        and current['host_controls'] == original['host_controls'],
        'SAVED_HISTORY_CHANGED',
    )
    for key in (
        'artifact',
        'scene',
        'snapshot',
        'material_properties',
        'plan_file_sha256',
        'save_request_id',
        'import_request_id',
    ):
        require(current[key] == original[key], 'SAVED_BASELINE_CHANGED:' + key)
    return {**current, 'saved_artifact_ref': saved_artifact_ref}


def saved_artifact_history(*, session, client, ownership, saved_artifact_ref, hc):
    original = read_registered_ref(
        saved_artifact_ref,
        client.secret,
        ownership.store.root / 'saved-artifact-close',
        'owned_saved_artifact_baseline',
    )['value']
    _, history = _read_inputs(client, ownership, original['inputs'], hc, session)
    return list(history.native_rows)


def compare_saved_artifact(values, baseline, instance, document_id):
    from ..scene.restoration import compare_restored_snapshot

    snapshot = collect_snapshot(
        document_id=document_id,
        instance=instance.to_dict(),
        runtime_fingerprint=runtime_fingerprint(values[0]),
        read=lambda name: values[2] if name == 'list_patterns' else values[3],
        observed_at='terminal',
        source=None,
    ).value
    expected = {k: v for k, v in baseline['snapshot'].items() if k != 'document_observation'}
    full = compare_restored_snapshot(expected, snapshot, {0: 0})
    # Signed JSON preserves the exact map with string keys; non-empty patterns expose
    # this boundary whereas the existing empty-fixture path always emitted an empty map.
    full['pattern_index_map'] = {str(k): v for k, v in full['pattern_index_map'].items()}
    require(
        scene_equal(values[1], baseline['scene'])
        and full['matches']
        and material_properties(values[4]) == baseline['material_properties'],
        'SAVED_TERMINAL_STATE_CHANGED',
    )
    return {
        'scene_matches': True,
        'snapshot_comparison': full,
        'material_properties_match': True,
        'snapshot': snapshot,
        'scope': 'raw imported owned saved artifact; observed properties only',
        'full_catalog_restoration_claimed': False,
    }
