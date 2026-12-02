"""C03 spec-derived offline cases. No live MD or product-release attestation.

Only the SDK call and process-observation ports are scripted. Stage persistence,
v4 parsing/signatures/receipts, document registry and fixture comparisons are real.
An interrupted producer is represented by stopping at a durable operation boundary;
this is deliberately not evidence of an actual submitter process exit.
"""

from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from test_ipc_v4 import SECRET, scripted_result
from test_no_entry_settlement import RefusalHarness

from marvd_mcp.atomic import atomic_write_json, sha256_file
from marvd_mcp.broker.checkpoint_authority import persist_envelope
from marvd_mcp.bundle import compute_server_bundle_digest
from marvd_mcp.fabric_checkpoint import REQUIRED_BINDINGS, FabricCatalogCheckpoint, operation
from marvd_mcp.native_runtime import NativeSession
from marvd_mcp.shared.bootstrap import CANDIDATE_PROFILE_VERSION
from marvd_mcp.shared.codec import NativeCodec, digest, loads
from marvd_mcp.shared.command_v4 import parse_command
from marvd_mcp.shared.protocol import signed
from marvd_mcp.workflows.fixture import FixtureRunner
from marvd_mcp.workflows.fixture_stages import FixtureStages

RECIPE = {
    'patterns': [
        {'id': 'left', 'name': 'Left', 'width_mm': 100, 'height_mm': 150, 'fabric_index': 0},
        {'id': 'right', 'name': 'Right', 'width_mm': 100, 'height_mm': 150, 'fabric_index': 1},
    ],
    'fabrics': [
        {'index': 0, 'name': 'Cotton'},
        {'index': 1, 'name': 'Silk'},
        {'index': 2, 'name': 'Unused'},
    ],
    'native_unit': 'mm',
}


class SDKPort:
    """Script native returns through real DispatcherPortV4 and command parsing."""

    def __init__(self, harness):
        self.h = harness
        self.reply = lambda op: (True, [])
        self.entries = []
        self.pending = None
        harness.client.trigger = self.trigger

    def trigger(self, request_id, budget):
        with self.h.port.claim(request_id) as claimed:
            parsed = parse_command(
                loads(bytes(self.h.execution.command(request_id)['raw_bytes'])),
                SECRET,
                authority_root=self.h.authority,
            )
            op = dict(parsed.request_view['operation'])
            self.entries.append((request_id, op))
            if op['capability_id'] == self.pending:
                return  # Entered, but no terminal receipt: never infer no effect.
            value, artifacts = self.reply(op)
            native_value = value if op['kind'] == 'workflow' else {'native_return': value}
            result = {
                **scripted_result(request_id),
                'result': NativeCodec().encode(native_value),
                'artifacts': artifacts,
            }
            if op['capability_id'] in {
                'workflow.scene_info',
                'workflow.list_fabrics',
                'api.fabric_api.GetFabricInfo',
            }:
                result.update(effect_state='none', postcondition_state='not_applicable')
            self.h.port.write_receipt(claimed, result)

    def call(self, session, op, **options):
        request = signed(
            {**self.h.request(), 'operation': op, 'document_id': session.document_id}, SECRET
        )
        anchor = getattr(session, '_fixture_request_anchor', None)
        if anchor is not None:
            anchor(request)
        fields = {
            **self.h.fence_fields(request),
            'job_id': self.h.job_id,
            'document_generation': session.document_generation,
        }
        return self.h.client.publish(
            request,
            fence_fields=fields,
            policy_hash='e' * 64,
            document_id=session.document_id,
            document_generation=session.document_generation,
            instance_process_key=session.instance.key,
            plugin_nonce=str(session.instance.plugin_session_nonce),
            job_id=fields['job_id'],
            step_id=fields['step_id'],
            permit_id=fields['permit_id'],
            # The pending case deliberately withholds its receipt. Normal setup
            # exercises durable order, using the IPC harness's five-second budget
            # for the real worker thread and signed SQLite/file publication.
            timeout=0.1 if op['capability_id'] == self.pending else 5.0,
        )


def observer(case):
    # Skip the constructor's UI client; retain real document binding/read methods.
    session = object.__new__(NativeSession)
    session.bridge, session.instance = case.bridge, case.h.identity
    session.document_id, session.document_generation = str(uuid4()), 0
    session.document_bound, session.document_session = False, None
    session._document_registry_cache = None
    session._active_path, session._path_observed = None, False
    session.topology_epoch, session.original_path = 0, None
    session.call = lambda op, **kw: case.sdk.call(session, op, **kw)
    return session


def prepared_save(tmp_path, *, empty_creation=False):
    h = RefusalHarness(tmp_path)
    bundle = compute_server_bundle_digest()
    bridge = SimpleNamespace(
        root=tmp_path,
        secret=SECRET,
        database=h.database,
        authority_root=Path(h.authority),
        verify_authority_root=lambda: Path(h.authority),
        profile_version=CANDIDATE_PROFILE_VERSION,
        job_context={
            'job_id': h.job_id,
            'broker_instance_id': h.broker_id,
            'broker_epoch': 1,
            'policy_grant': {'allowed_output_roots': [str(tmp_path)]},
        },
        server_bundle_sha256=bundle,
        config={'server_bundle_sha256': bundle},
        config_sha256='c' * 64,
        deployment={'bundle_id': 'b' * 64},
        manifest={},
        bindings={name: {} for name in REQUIRED_BINDINGS},
        output_roots=[tmp_path],
    )
    case = SimpleNamespace(h=h, bridge=bridge, sdk=SDKPort(h), execution_id=str(uuid4()))
    case.session = observer(case)
    target = tmp_path / 'original.zprj'
    case.session.bind_document_path(str(target))
    case.session.record_document_transition('save_as', observed_path=str(target))
    case.stages = FixtureStages(case.session, RECIPE, case.execution_id)
    checkpoint = tmp_path / 'before.zprj'
    checkpoint.write_bytes(b'pre-mutation checkpoint')
    cp = {'path': str(checkpoint), 'sha256': sha256_file(checkpoint)}
    registration = persist_envelope(
        Path(h.authority) / 'fixture-checkpoints',
        'fixture_checkpoint_registered_before_mutation',
        {'checkpoint': cp, 'instance': h.identity.to_dict()},
        SECRET,
    )
    directory = tmp_path / 'catalog'
    directory.mkdir()
    catalog = {'schema_version': 1, 'complete': True, 'entries': [], 'directory': str(directory)}
    atomic_write_json(directory / 'capture.json', catalog)
    case.record = {
        'target': str(target),
        'checkpoint': cp,
        'checkpoint_registration': registration,
        'fabric_assets': [],
        'fabric_checkpoint': catalog,
    }
    case.payload = {
        'action': 'create',
        'staging_root': str(tmp_path),
        'filename': target.name,
        'fabric_assets': [],
        'fixture_ref': 'interrupted-producer-input',
    }
    case.stages.substep('creation_started', {'payload_sha256': digest(case.payload)})
    # Real signed calls supply creation history, with independent declared data.
    # This is a recovery seed, not a replacement for FixtureRunner.create coverage.
    runner = FixtureRunner(case.session, RECIPE)
    runner.stages = case.stages
    case.record['declared'] = {
        'patterns': deepcopy(RECIPE['patterns']),
        'fabrics': deepcopy(RECIPE['fabrics']),
        'native_unit': 'mm',
    }
    case.record['patterns'], case.record['fabrics'] = [], []
    if empty_creation:
        # Negative control: a successful read is not fixture creation provenance.
        case.sdk.reply = lambda op: ({'project_path': str(target)}, [])
        runner._call(NativeSession.operation('scene_info'))
    else:
        for index, declared in enumerate(RECIPE['patterns']):
            case.sdk.reply = lambda op, index=index: (index, [])
            created = runner._call(runner._creation_operation(declared))
            runner._call(
                runner._api('pattern_api', 'SetPatternPieceName', [created, declared['name']])
            )
            case.record['patterns'].append({**declared, 'native_index': created})
        for index, declared in enumerate(RECIPE['fabrics']):
            source = tmp_path / ('source-' + str(index) + '.zfab')
            source.write_bytes(('source material ' + str(index)).encode())
            case.record['fabric_assets'].append(
                {'path': str(source), 'sha256': sha256_file(source)}
            )
            case.sdk.reply = lambda op, index=index: (index, [])
            if index == 0:
                runner._call(runner._api('fabric_api', 'ReplaceFabric', [0, str(source)]))
                added = 0
            else:
                added = runner._call(operation('AddFabric', [str(source)]))
            runner._call(operation('SetFabricNameW', [added, declared['name']]))
            case.record['fabrics'].append(
                {'declared_index': index, 'native_index': added, 'name': declared['name']}
            )
        case.sdk.reply = lambda op: (True, [])
        for pattern in case.record['patterns']:
            runner._call(
                operation(
                    'AssignFabricToPattern', [pattern['fabric_index'], pattern['native_index'], 1]
                )
            )

        def capture(op):
            if op['capability_id'] == 'workflow.list_fabrics':
                return deepcopy(RECIPE['fabrics']), []
            if op['function'] == 'GetFabricInfo':
                return {
                    'styleChipList': [{'materialFront': {'roughness': 0.2 + op['args'][0] / 10}}]
                }, []
            assert op['function'] == 'ExportZFabW'
            path = Path(op['args'][0])
            path.write_bytes(('exported material ' + str(op['args'][1])).encode())
            return str(path), [
                {'path': str(path), 'sha256': sha256_file(path), 'verification_level': 'presence'}
            ]

        case.sdk.reply = capture
        case.record['fabric_checkpoint'] = FabricCatalogCheckpoint(case.session).capture(
            {'fabrics': deepcopy(RECIPE['fabrics'])}, case.session.new_id(), stages=case.stages
        )
    case.stages.substep('save_prepared', {'record': case.record, 'operations': runner.operations})

    def save(op):
        assert op == NativeSession.operation('save_project', {'path': str(target)})
        target.write_bytes(b'original SDK Save bytes')
        return str(target), [
            {'path': str(target), 'sha256': sha256_file(target), 'verification_level': 'presence'}
        ]

    case.sdk.reply = save
    case.saved = case.stages.call(
        (case.execution_id, 'SAVED', 'save'),
        NativeSession.operation('save_project', {'path': str(target)}),
    )
    case.record.update(
        artifact={
            'path': str(target),
            'sha256': sha256_file(target),
            'size': target.stat().st_size,
        },
        save_result={'valid': True, 'result': case.saved},
    )
    return case


def test_original_save_receipt_recovers_boundary_without_read_or_resave(tmp_path):
    c = prepared_save(tmp_path)
    assert c.stages.existing('SAVED') is None
    receipt = deepcopy(c.h.execution.receipt(c.saved['request_id']))
    entries = deepcopy(c.sdk.entries)
    resumed = FixtureRunner(observer(c), RECIPE).run_stage(
        {
            'action': 'run_stage',
            'stage': 'create_and_save',
            'fixture_execution_id': c.execution_id,
            'previous_stage_ref': None,
            'create_payload': c.payload,
        }
    )
    boundary = FixtureStages(observer(c), RECIPE, c.execution_id).load(resumed['next_stage_ref'])
    assert boundary['record']['save_result']['result']['request_id'] == c.saved['request_id']
    assert boundary['record']['artifact'] == c.record['artifact']
    # Recover the producer binding; do not stamp the fresh observer's random id
    # onto SAVED merely because the signed Save receipt still exists.
    assert (boundary['document_id'], boundary['document_generation']) == (
        c.session.document_id,
        c.session.document_generation,
    )
    assert sha256_file(Path(c.record['artifact']['path'])) == c.record['artifact']['sha256']
    assert c.h.execution.receipt(c.saved['request_id']) == receipt
    assert c.sdk.entries == entries  # No SDK read, create or Save at this boundary.
    assert sum(e['kind'] == 'issued' for e in c.h.execution.events(c.saved['request_id'])) == 1


def test_fresh_observer_binds_from_live_path_not_ephemeral_identity(tmp_path, monkeypatch):
    c = prepared_save(tmp_path)
    ref = c.stages.complete('SAVED', c.record)
    fresh = observer(c)
    ephemeral = fresh.document_id
    before = deepcopy(c.sdk.entries)
    c.sdk.reply = lambda op: ({'project_path': c.record['artifact']['path']}, [])
    monkeypatch.setattr(
        'marvd_mcp.shared.bootstrap.observe_process_identity', lambda pid: c.h.identity.to_dict()
    )
    resumed = FixtureStages(fresh, RECIPE, c.execution_id)
    resumed.admit(resumed.load(ref))
    assert fresh.document_bound and fresh.document_id != ephemeral
    assert (fresh.document_id, fresh.document_generation) == (
        c.session.document_id,
        c.session.document_generation,
    )
    assert c.sdk.entries[: len(before)] == before
    assert [op['capability_id'] for _, op in c.sdk.entries[len(before) :]] == [
        'workflow.scene_info'
    ]


@pytest.mark.parametrize('kind', ['import', 'add'])
def test_applied_original_primitive_reused_without_second_entry(tmp_path, kind):
    from marvd_mcp.adapters.project import compile_open_project

    c = prepared_save(tmp_path)
    op = (
        compile_open_project(c.record['artifact']['path'])
        if kind == 'import'
        else operation('AddFabric', ['unused.zfab'])
    )
    key = (
        (c.execution_id, 'RAW_OBSERVED', 'import')
        if kind == 'import'
        else (c.execution_id, 'RESTORED', 'a' * 64, 'AddFabric', 0)
    )
    c.sdk.reply = lambda op: (2, [])
    original = c.stages.call(key, op)
    before = deepcopy(c.sdk.entries)
    cached = FixtureStages(observer(c), RECIPE, c.execution_id).call(key, op)
    assert cached['request_id'] == original['request_id']
    assert cached['result'] == original['result']
    assert c.sdk.entries == before
    assert sum(e['kind'] == 'issued' for e in c.h.execution.events(original['request_id'])) == 1


def test_entered_unknown_add_stays_guarded_without_replay(tmp_path):
    c = prepared_save(tmp_path)
    op = operation('AddFabric', ['unused.zfab'])
    key = (c.execution_id, 'RESTORED', 'a' * 64, 'AddFabric', 0)
    c.sdk.pending = op['capability_id']
    original = c.stages.call(key, op)
    before = deepcopy(c.sdk.entries)
    with pytest.raises(ValueError, match='UNCERTAIN'):
        FixtureStages(observer(c), RECIPE, c.execution_id).call(key, op)
    assert c.sdk.entries == before
    assert c.h.execution.receipt(original['request_id']) is None


def test_add_receipt_before_rename_restores_by_observed_index_without_duplicate(tmp_path):
    c = prepared_save(tmp_path)
    catalog = c.record['fabric_checkpoint']
    asset = Path(catalog['directory']) / 'unused.zfab'
    asset.write_bytes(b'exported material')
    info = {'styleChipList': [{'materialFront': {'roughness': 0.37}}]}
    catalog['entries'] = [
        {
            'index': 2,
            'name': 'Unused',
            'path': str(asset),
            'sha256': sha256_file(asset),
            'properties': info,
        }
    ]
    atomic_write_json(Path(catalog['directory']) / 'capture.json', catalog)
    rows = []

    def sdk(op):
        if op['capability_id'] == 'workflow.list_fabrics':
            return deepcopy(rows), []
        if op['function'] == 'AddFabric':
            rows.append({'index': 7, 'name': 'Imported'})
            return 7, []
        if op['function'] == 'GetFabricInfo':
            assert op['args'] == [7]
            return info, []
        assert op['function'] == 'SetFabricNameW' and op['args'] == [7, 'Unused']
        rows[0]['name'] = 'Unused'
        return True, []

    c.sdk.reply = sdk
    key = (c.execution_id, 'RESTORED', sha256_file(asset), 'AddFabric', 0)
    before = len(c.sdk.entries)
    added = c.stages.call(key, operation('AddFabric', [str(asset)]))
    fresh = observer(c)
    restored = FabricCatalogCheckpoint(fresh).restore_missing(
        catalog, stages=FixtureStages(fresh, RECIPE, c.execution_id)
    )
    assert restored['index_map'] == {'2': 7}
    assert rows == [{'index': 7, 'name': 'Unused'}]
    assert [rid for rid, op in c.sdk.entries[before:] if op['function'] == 'AddFabric'] == [
        added['request_id']
    ]
    assert sha256_file(asset) == catalog['entries'][0]['sha256']


def observed_record():
    patterns = [
        {
            'name': name,
            'area': 15000,
            'fabric_index': index,
            'dimensions': {'width_mm': 100, 'height_mm': 150, 'native_receipts': []},
        }
        for name, index in [('Left', 0), ('Right', 1)]
    ]
    raw = {
        'document_id': 'live-document',
        'instance': {'pid': 4242},
        'patterns': patterns,
        'fabrics': deepcopy(RECIPE['fabrics'][:2]),
        'fabric_count': 2,
        'unassigned_fabric_indices': [],
    }
    restored = {
        **deepcopy(raw),
        'fabrics': deepcopy(RECIPE['fabrics']),
        'fabric_count': 3,
        'unassigned_fabric_indices': [2],
    }
    return {
        'artifact': {'sha256': 'a' * 64},
        'source_sha256_after_reopen': 'a' * 64,
        'raw_reopen_observation': raw,
        'restored_reopen_observation': restored,
        'readback': restored,
        'supplemented_fabrics': {'receipts': []},
    }


def test_runner_keeps_raw_loss_and_restored_catalog_separate():
    record = observed_record()
    original_raw = deepcopy(record['raw_reopen_observation'])
    result = FixtureRunner(None, RECIPE).verify(record)
    assert result['failed_checks'] == []
    assert record['raw_reopen_observation'] == original_raw
    assert record['raw_catalog_checks']['exact_declared_catalog_size'] is False
    assert record['restored_checks']['exact_declared_catalog_size'] is True
    assert record['raw_reopen_observation']['fabric_count'] == 2
    assert record['restored_reopen_observation']['fabric_count'] == 3
    assert result.get('product_ready', False) is False
    assert result.get('goal_status') != 'COMPLETE'


@pytest.mark.parametrize(
    'corruption,failed_check',
    [('same_area', 'declared_pattern_dimensions'), ('hash', 'source_unchanged')],
)
def test_runner_rejects_equal_area_wrong_dimensions_and_original_hash_change(
    corruption, failed_check
):
    record = observed_record()
    if corruption == 'same_area':
        record['readback']['patterns'][0]['dimensions'].update(width_mm=75, height_mm=200)
    else:
        record['source_sha256_after_reopen'] = 'b' * 64
    result = FixtureRunner(None, RECIPE).verify(record)
    assert failed_check in result['failed_checks']
    assert result['status'] == 'failed'


def test_changed_sidecar_refuses_before_any_sdk_entry(tmp_path):
    c = prepared_save(tmp_path)
    ref = c.stages.complete('SAVED', c.record)
    catalog = c.record['fabric_checkpoint']
    atomic_write_json(Path(catalog['directory']) / 'capture.json', {**catalog, 'complete': False})
    before = deepcopy(c.sdk.entries)
    with pytest.raises(ValueError, match='FABRIC_CHECKPOINT_RECORD_CHANGED'):
        FixtureStages(observer(c), RECIPE, c.execution_id).load(ref)
    assert c.sdk.entries == before


def test_declaration_and_successful_read_cannot_replace_creation_history(tmp_path):
    c = prepared_save(tmp_path, empty_creation=True)
    # Valid recipe and signed Save, but no patterns, no fabric capture, no creation.
    # This must fail semantically, not merely because a dummy recipe cannot parse.
    before = deepcopy(c.sdk.entries)
    with pytest.raises(ValueError):
        c.stages.complete('SAVED', c.record)
    assert c.stages.existing('SAVED') is None
    assert c.sdk.entries == before
