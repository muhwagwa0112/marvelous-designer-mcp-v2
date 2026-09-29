"""F01 FC-005..018: synthetic file/v4/ingestion/host/ledger integration, no MD calls."""

import copy
import hashlib
import json
from dataclasses import replace
from uuid import uuid4

import pytest

from marvd_mcp.qualification.host_runner import run_host_layer
from marvd_mcp.qualification.ledger import QualificationLedger
from marvd_mcp.qualification.native_cases import assertions_from_native_run, native_case_runner
from marvd_mcp.qualification.native_evaluators import normalize_job_read
from marvd_mcp.qualification.native_evidence import (
    NativeRunInvalid,
    NativeValidationContext,
    classify_historical_native_run,
    validate_native_run,
)
from marvd_mcp.shared.codec import NativeCodec, digest
from marvd_mcp.shared.command_v4 import envelope_v4, make_receipt_v4, parse_command
from marvd_mcp.shared.fence import FenceV4
from marvd_mcp.shared.protocol import InstanceIdentity, signed


def bind_case_reads(root, row, context, base_command, base_receipt):
    case = row['case_id']

    def getter(function, value, args=None, module='pattern_api'):
        command = copy.deepcopy(base_command)
        request_id = str(uuid4())
        command['request_id'] = request_id
        command['fence']['request_id'] = request_id
        command['fence']['permit_id'] = str(uuid4())
        command['operation'].update(
            capability_id='api.' + module + '.' + function,
            module=module,
            function=function,
            args=args or [0],
            kwargs={},
        )
        command = signed(command, context.secret)
        parsed = parse_command(
            command,
            context.secret,
            instance=context.instance,
            authority_root=context.authority_root,
            authorize_entry=False,
        )
        result = copy.deepcopy(base_receipt['operation_result'])
        result.update(
            request_id=request_id,
            effect_state='none',
            postcondition_state='not_applicable',
            result=NativeCodec().encode(value),
        )
        receipt = make_receipt_v4(
            parsed,
            result,
            secret=context.secret,
            native_entry_state='returned',
            physical_instance_key=context.instance.key,
            plugin_nonce=context.instance.plugin_session_nonce,
            document_id='doc',
        )
        cmdname = case + '-' + request_id + '-command.json'
        rcname = case + '-' + request_id + '-receipt.json'
        for role, name, value in [
            ('command', cmdname, command),
            ('native_receipt', rcname, receipt),
        ]:
            raw = json.dumps(value).encode()
            (root / name).write_bytes(raw)
            ref = dict(
                role=role,
                path=name,
                sha256=hashlib.sha256(raw).hexdigest(),
                size=len(raw),
                run_id=context.run_id,
                candidate_id=context.candidate_id,
                case_id=case,
                dependencies=[],
            )
            if role == 'native_receipt':
                ref.update(command_path=cmdname, dependencies=[cmdname])
            row['evidence'].append(ref)
        context.command_sha256_by_case[case] += (parsed.command_sha256,)
        return dict(request_id=request_id, source='native_return', pointer='')

    def selector(base, source, pointer):
        return dict(request_id=base['request_id'], source=source, pointer=pointer)

    rbref = next(r for r in row['evidence'] if r['role'] == 'readback')
    rb = json.loads((root / rbref['path']).read_bytes())
    if case == 'RW-049':
        pattern_specs = []
        for index, name in enumerate(('renamed', 'back')):
            points = [(0.0, 0.0), (100.0, 0.0), (100.0, 150.0), (0.0, 150.0)]
            lengths = [100.0, 150.0, 100.0, 150.0]
            raw = {
                'Pattern InputInformation': [
                    {
                        'Pattern index': '0',
                        'Pattern name': name,
                        'PointList': [{'Point count': '4'}]
                        + [
                            {'Point index': str(i), 'Point positionX': x, 'Point positionY': y}
                            for i, (x, y) in enumerate(points)
                        ],
                        'LineList': [{'Line count': '4'}]
                        + [
                            {'Line index': str(i), 'Line length': v, 'Line type': 'Straight type'}
                            for i, v in enumerate(lengths)
                        ],
                        'Children Information': [{'Children shape count': '0'}],
                    }
                ]
            }
            lines = {
                'patternIndex': index,
                'patternName': name,
                'status': 'success',
                'lineCount': 4,
                'lines': [
                    {
                        'lineIndex': i,
                        'length': lengths[i],
                        'start': dict(x=p[0], y=p[1]),
                        'end': dict(x=points[(i + 1) % 4][0], y=points[(i + 1) % 4][1]),
                    }
                    for i, p in enumerate(points)
                ],
            }
            name_ref = getter('GetPatternPieceName', name, [index])
            spec = {
                'name': name_ref,
                'fabric_index': getter(
                    'GetFabricIndexForPattern', index, [index], module='fabric_api'
                ),
                'dimensions': {
                    'geometry': {
                        'input': getter('GetPatternInputInformation', json.dumps(raw), [index]),
                        'lines': getter('GetPatternLineInfo', json.dumps(lines), [index]),
                        'index': selector(name_ref, 'command', '/operation/args/0'),
                        'name': name_ref,
                    }
                },
            }
            pattern_specs.append(spec)
            rb['raw_reopen_observation']['patterns'][index] = {
                'name': name,
                'fabric_index': index,
                'dimensions': {'width_mm': 100.0, 'height_mm': 150.0},
            }
        fabric_specs = [
            {'name': getter('GetFabricName', 'fabric' + str(i), [i], module='fabric_api')}
            for i in range(3)
        ]
        rb['restored_reopen_observation'] = {
            'fabrics': [{'name': 'fabric' + str(i)} for i in range(3)]
        }
        context.case_expectations[case] = dict(
            source_sha256='e' * 64,
            reopen_artifact_sha256='9' * 64,
            expected_patterns=copy.deepcopy(rb['expected_patterns']),
            fabric_assets=[
                {'name': 'fabric' + str(i), 'sha256': h * 64} for i, h in enumerate('abc')
            ],
            unit_binding={'unit': 'mm', 'meters_per_native_unit': 0.001},
            reads={
                'raw_reopen_observation': {'patterns': pattern_specs},
                'restored_reopen_observation': {'fabrics': fabric_specs},
            },
        )
    if case == 'RW-050':
        name = getter('GetPatternPieceName', 'renamed')
        info = {'uuid': '00000000-0000-0000-0000-000000000001', 'id': 0}
        after = {
            'document_id': 'doc',
            'instance': context.instance.to_dict(),
            'runtime_fingerprint': 'f' * 64,
            'patterns': [{'index': 0, 'name': 'renamed', 'fabric_index': 0, 'information': info}],
            'fabrics': [{'index': 0, 'name': 'fabric0'}],
        }
        template = {
            'document_id': selector(name, 'receipt', '/document_id'),
            'instance': selector(name, 'command', '/instance'),
            'runtime_fingerprint': selector(name, 'command', '/config_sha256'),
            'patterns': [
                {
                    'index': selector(name, 'command', '/operation/args/0'),
                    'name': name,
                    'fabric_index': getter('GetFabricIndexForPattern', 0, module='fabric_api'),
                    'information': getter('GetPatternInformation', info),
                }
            ],
            'fabrics': [
                {
                    'index': selector(name, 'command', '/operation/args/0'),
                    'name': getter('GetFabricName', 'fabric0', module='fabric_api'),
                }
            ],
        }
        rb.update(scene_before=copy.deepcopy(after), scene_after=after)
        context.case_expectations[case] = dict(
            source_sha256='e' * 64,
            before_snapshot=copy.deepcopy(after),
            fabric_index_map={0: 0},
            restore_phase='verified',
            reads={'scene_after': template},
        )
    if case in ('RW-049', 'RW-050'):
        update_file(root, rbref, rb)
    if case in ('RW-051', 'RW-052'):
        ref = next(
            r for r in row['evidence'] if r['role'] in ('client_observation', 'restart_observation')
        )
        obj = json.loads((root / ref['path']).read_bytes())
        job = dict(
            job_id=base_receipt['job_id'],
            state='completed',
            result=dict(
                journey={
                    'operations': [{'result': copy.deepcopy(base_receipt['operation_result'])}]
                }
            ),
        )
        if case == 'RW-052':
            from marvd_mcp.broker.recovery import receipt_projection
            from marvd_mcp.ipc_v4 import DispatcherClientV4

            outcome = DispatcherClientV4.outcome(
                base_receipt['request_id'],
                submitted=True,
                responded=True,
                reason='LATE_RECEIPT_SETTLED',
                native_entry_state='returned',
                command_state='receipted',
                result=base_receipt['operation_result'],
                receipt_ref={'receipt_hash': digest(base_receipt), 'stored': 'db'},
            )
            projection = receipt_projection(
                request_id=base_receipt['request_id'],
                outcome=outcome,
                reason_code='LATE_RECEIPT_SETTLED',
                observed_by=obj['broker_after'],
                issued_by=base_receipt['broker_id'],
            )
            job = dict(
                job_id=base_receipt['job_id'],
                state='unknown',
                result=None,
                settled_receipts=[
                    dict(
                        request_id=base_receipt['request_id'],
                        origin='observation_of_another_broker_instance',
                        observed_by=obj['broker_after'],
                        projection=projection,
                    )
                ],
            )
            obj['job_before_settlement'] = dict(
                job_id=base_receipt['job_id'], state='unknown', result=None
            )
        obj['reads'] = [job, copy.deepcopy(job)]
        update_file(root, ref, obj)


@pytest.fixture
def record(tmp_path):
    secret = b'f01-synthetic-only-existing-v4-test-key'
    instance = InstanceIdentity(1234, '2026-09-26T00:00:00+00:00', 'a' * 64, str(uuid4()))
    context = NativeValidationContext(
        'observed-run',
        'candidate',
        'b' * 40,
        'runtime',
        instance,
        'test-authority',
        secret,
        'c' * 64,
        'd' * 64,
    )
    payload = {
        k: getattr(context, k)
        for k in (
            'run_id',
            'candidate_id',
            'source_commit',
            'runtime_fingerprint',
            'source_content_manifest_sha256',
            'execution_inputs_sha256',
        )
    }
    payload.update(
        schema_version=2,
        execution_origin='live',
        started_at='2026-09-26T00:00:00Z',
        finished_at='2026-09-26T00:01:00Z',
        host={'owned': True},
        cases=[],
    )
    case_actuals = {
        'RW-044': {'host_matches_launch': True, 'user_instances_touched': 0},
        'RW-049': {
            'rename_persisted': True,
            'assignment_persisted': True,
            'source_unchanged': True,
            'raw_reopen_before_supplement': True,
            'pattern_dimensions_mm': [[100.0, 150.0], [100.0, 150.0]],
            'distinct_fabric_count': 3,
        },
        'RW-050': dict.fromkeys(
            (
                'scene_matches',
                'document_matches',
                'instance_matches',
                'source_unchanged',
                'restore_grant_verified',
            ),
            True,
        ),
        'RW-051': {
            'stdio_client_exited': True,
            'job_completed': True,
            'two_reads_identical': True,
            'native_reentry_delta': 0,
        },
        'RW-052': {
            'job_verdict_unchanged': True,
            'projection_gap': True,
            'restart_readback': True,
            'postcondition': True,
            'applied_effect': True,
            'native_reentry_delta': 0,
            'duplicate_event_delta': 0,
            'mutation_kind': 'rename',
            'capability_id': 'api.pattern_api.SetPatternPieceName',
        },
    }

    def put(row, role, value, dependencies=(), **extra):
        name = f'{row["case_id"]}-{role}.json'
        raw = json.dumps(value).encode()
        (tmp_path / name).write_bytes(raw)
        ref = dict(
            path=name,
            sha256=hashlib.sha256(raw).hexdigest(),
            size=len(raw),
            role=role,
            run_id=context.run_id,
            case_id=row['case_id'],
            candidate_id=context.candidate_id,
            dependencies=list(dependencies),
            **extra,
        )
        row['evidence'].append(ref)
        return name

    for case, actual in case_actuals.items():
        row = dict(case_id=case, passed=True, expected='human summary', actual=actual, evidence=[])
        axes = dict(
            pid=instance.pid,
            creation_time=instance.process_created_at,
            exe_sha256=instance.executable_identity,
            candidate_id=context.candidate_id,
        )
        put(row, 'launch', axes)
        put(
            row,
            'host_observation',
            {**axes, 'user_instances_before': [], 'user_instances_after': []},
        )
        raw_readback = {}
        if case == 'RW-049':
            raw_readback = dict(
                raw_reopen_observation={
                    'patterns': [
                        dict(name='renamed', fabric_index=0, width_mm=100, height_mm=150),
                        dict(name='back', fabric_index=1, width_mm=100, height_mm=150),
                    ]
                },
                expected_patterns=[
                    dict(name='renamed', fabric_index=0),
                    dict(name='back', fabric_index=1),
                ],
                restored_reopen_observation={'fabrics': [{'sha256': x * 64} for x in 'abc']},
                source_sha256_before='e' * 64,
                source_sha256_after='e' * 64,
                reopen_artifact_sha256_before='9' * 64,
                reopen_artifact_sha256_after='9' * 64,
                raw_observation_sequence=1,
                first_supplement_sequence=2,
            )
        if case == 'RW-050':
            raw_readback = dict(
                scene_before={'patterns': 2},
                scene_after={'patterns': 2},
                document_before='doc',
                document_after='doc',
                instance_before=instance.key,
                instance_after=instance.key,
                source_sha256_before='e' * 64,
                source_sha256_after='e' * 64,
                restore_phase='verified',
            )
        put(row, 'readback', raw_readback)
        if case in ('RW-049', 'RW-050'):
            put(row, 'asset', {'fixture': 'test'})
        request_id = str(uuid4())
        if case == 'RW-051':
            put(
                row,
                'client_observation',
                dict(
                    request_id=request_id,
                    transport='stdio',
                    client_returncode=0,
                    job_state='completed',
                    reads=[{'job': 'done'}, {'job': 'done'}],
                    native_entries_before=1,
                    native_entries_after=1,
                ),
            )
        if case == 'RW-052':
            put(
                row,
                'restart_observation',
                dict(
                    request_id=request_id,
                    projection_before=None,
                    reads=[{'job': 'done'}, {'job': 'done'}],
                    broker_before='old',
                    broker_after='new',
                    native_entries_before=1,
                    native_entries_after=1,
                    job_events_before=2,
                    job_events_after=2,
                ),
            )
            ref = next(r for r in row['evidence'] if r['role'] == 'readback')
            update_file(tmp_path, ref, dict(mutation_request_id=request_id, name_after='renamed'))
        req = signed(
            dict(
                protocol_version=3,
                request_id=request_id,
                session_id=str(uuid4()),
                instance=instance.to_dict(),
                document_id='doc',
                transaction_id=str(uuid4()),
                prepared_action_id=str(uuid4()),
                plan_sha256='e' * 64,
                config_sha256='f' * 64,
                contract_sha256='1' * 64,
                deadline_at='2026-09-25T00:00:00Z',
                operation=dict(
                    kind='api',
                    capability_id='api.pattern_api.SetPatternPieceName',
                    module='pattern_api',
                    function='SetPatternPieceName',
                    workflow=None,
                    args=[0, 'renamed'],
                    kwargs={},
                ),
            ),
            secret,
        )
        fence = FenceV4(1, str(uuid4()), str(uuid4()), 'job', 'step', request_id, 1, '2' * 64)
        cmd = envelope_v4(req, fence=fence, broker_root=context.authority_root, secret=secret)
        parsed = parse_command(
            cmd,
            secret,
            instance=instance,
            authority_root=context.authority_root,
            authorize_entry=False,
        )
        context.command_sha256_by_case[case] = (parsed.command_sha256,)
        command_path = put(row, 'command', cmd)
        result = dict(
            protocol_version=3,
            request_id=request_id,
            transport_state='responded',
            api_outcome='success',
            postcondition_state='passed',
            effect_state='applied',
            native_started=True,
            reason_code=None,
            result=NativeCodec().encode(
                {
                    'native_return': None,
                    'postcondition': {
                        'adapter': 'pattern_name_matches',
                        'pattern_index': 0,
                        'expected': 'renamed',
                        'after': 'renamed',
                    },
                }
            ),
            evidence_origin='md_native',
            artifacts=[],
        )
        receipt = make_receipt_v4(
            parsed,
            result,
            secret=secret,
            native_entry_state='returned',
            physical_instance_key=instance.key,
            plugin_nonce=instance.plugin_session_nonce,
            document_id='doc',
        )
        put(row, 'native_receipt', receipt, [command_path], command_path=command_path)
        payload['cases'].append(row)
        bind_case_reads(tmp_path, row, context, cmd, receipt)
    context = replace(context, case_records_sha256=digest(payload['cases']))
    path = tmp_path / 'native-run.json'

    def save():
        path.write_text(json.dumps(payload), encoding='utf-8')

    save()
    return payload, context, path, save


def pipeline(record, tmp_path):
    payload, context, path, save = record
    save()
    options = dict(
        native_run_path=path,
        native_export_root=tmp_path,
        native_validation_context=context,
        observe=False,
        shadow_root=False,
    )
    evidence = run_host_layer(
        run_id='replay-run', case_ids=[r['case_id'] for r in payload['cases']], options=options
    )
    catalog = [{'id': r['case_id'], 'level': 'host', 'task': 'F01'} for r in payload['cases']]
    ledger = QualificationLedger(
        root=tmp_path / 'ledger', run_id='replay-run', package_id='F01', case_catalog=catalog
    )
    snapshot = ledger.record(evidence)
    return evidence, snapshot, options


def test_fc015_018_positive_both_ingestion_host_ledger(record, tmp_path):
    evidence, snapshot, options = pipeline(record, tmp_path)
    assert evidence.status == 'passed'
    assert snapshot['summary']['passed_count'] == 5
    for row in record[0]['cases']:
        assert native_case_runner(case_id=row['case_id'], options=options)['passed'] is True
    assertions = assertions_from_native_run(record[0], export_root=tmp_path, context=record[1])
    assert len(assertions) == 5 and all(a.passed for a in assertions)
    model = validate_native_run(record[2], export_root=tmp_path, context=record[1])
    with pytest.raises(TypeError):
        model['cases'][0]['passed'] = False


@pytest.mark.parametrize('negative', ['truthy', 'empty', 'path', 'signature', 'actual'])
def test_five_baseline_negatives_same_pipeline(record, tmp_path, negative):
    row = record[0]['cases'][0]
    if negative == 'truthy':
        row['passed'] = 'false'
    if negative == 'empty':
        row['evidence'] = []
    if negative == 'path':
        row['evidence'][0]['path'] = '../escape.json'
    if negative == 'signature':
        ref = next(r for r in row['evidence'] if r['role'] == 'native_receipt')
        obj = json.loads((tmp_path / ref['path']).read_bytes())
        obj['signature'] = '0' * 64
        update_file(tmp_path, ref, obj)
    if negative == 'actual':
        row['actual']['host_matches_launch'] = False
    evidence, snapshot, options = pipeline(record, tmp_path)
    assert evidence.status == 'failed' and snapshot['summary']['failed_count'] == 5
    with pytest.raises(NativeRunInvalid):
        native_case_runner(case_id='RW-044', options=options)
    with pytest.raises(NativeRunInvalid):
        assertions_from_native_run(record[0], export_root=tmp_path, context=record[1])


def update_file(root, ref, obj):
    raw = json.dumps(obj).encode()
    (root / ref['path']).write_bytes(raw)
    ref.update(size=len(raw), sha256=hashlib.sha256(raw).hexdigest())


@pytest.mark.parametrize('value', ['false', 0, 1, None])
def test_fc005_strict_bool(record, tmp_path, value):
    record[0]['cases'][0]['passed'] = value
    with pytest.raises(NativeRunInvalid):
        validate_native_run(record[0], export_root=tmp_path, context=record[1])


def test_fc006_duplicate_cases(record, tmp_path):
    record[0]['cases'].append(copy.deepcopy(record[0]['cases'][0]))
    with pytest.raises(NativeRunInvalid, match='DUPLICATE'):
        validate_native_run(record[0], export_root=tmp_path, context=record[1])


@pytest.mark.parametrize(
    'raw', [b'{"cases":[],"cases":[]}', b'{"x":NaN}', b'{"x":Infinity}', b'{"x":1e999}']
)
def test_fc007_json(record, tmp_path, raw):
    with pytest.raises(NativeRunInvalid):
        validate_native_run(raw, export_root=tmp_path, context=record[1])


def test_fc008_missing_file(record, tmp_path):
    (tmp_path / record[0]['cases'][0]['evidence'][0]['path']).unlink()
    with pytest.raises(NativeRunInvalid):
        validate_native_run(record[0], export_root=tmp_path, context=record[1])


@pytest.mark.parametrize('ref', ['proof', 1, {}, dict(role='fake')])
def test_fc009_evidence_types(record, tmp_path, ref):
    record[0]['cases'][0]['evidence'] = [ref]
    with pytest.raises(NativeRunInvalid):
        validate_native_run(record[0], export_root=tmp_path, context=record[1])


@pytest.mark.parametrize('field,value', [('size', 0), ('sha256', '0' * 64), ('role', 'fake')])
def test_fc009_010_tamper(record, tmp_path, field, value):
    record[0]['cases'][0]['evidence'][0][field] = value
    with pytest.raises(NativeRunInvalid):
        validate_native_run(record[0], export_root=tmp_path, context=record[1])


@pytest.mark.parametrize(
    'path', ['/absolute', 'C:/file', '../file', 'foo\\bar', 'a/../b', './file', 'a//b']
)
def test_fc011_paths(record, tmp_path, path):
    record[0]['cases'][0]['evidence'][0]['path'] = path
    with pytest.raises(NativeRunInvalid):
        validate_native_run(record[0], export_root=tmp_path, context=record[1])


@pytest.mark.parametrize(
    'field',
    [
        'run_id',
        'candidate_id',
        'source_commit',
        'runtime_fingerprint',
        'source_content_manifest_sha256',
        'execution_inputs_sha256',
    ],
)
def test_fc012_bindings(record, tmp_path, field):
    record[0][field] = 'foreign'
    with pytest.raises(NativeRunInvalid):
        validate_native_run(record[0], export_root=tmp_path, context=record[1])


@pytest.mark.parametrize(
    'field',
    [
        'request_id',
        'physical_instance_key',
        'document_id',
        'document_generation',
        'broker_id',
        'epoch',
        'command_sha256',
    ],
)
def test_fc012_013_signed_wrong_scope(record, tmp_path, field):
    ref = next(r for r in record[0]['cases'][0]['evidence'] if r['role'] == 'native_receipt')
    obj = json.loads((tmp_path / ref['path']).read_bytes())
    obj[field] = 2 if field in ('epoch', 'document_generation') else str(uuid4())
    update_file(tmp_path, ref, signed(obj, record[1].secret))
    with pytest.raises(NativeRunInvalid, match='CORRELATION'):
        validate_native_run(record[0], export_root=tmp_path, context=record[1])


@pytest.mark.parametrize(
    'case,key',
    [
        ('RW-044', 'host_matches_launch'),
        ('RW-049', 'rename_persisted'),
        ('RW-050', 'scene_matches'),
        ('RW-051', 'two_reads_identical'),
        ('RW-052', 'postcondition'),
    ],
)
def test_fc014_signed_false_actual(record, tmp_path, case, key):
    row = next(r for r in record[0]['cases'] if r['case_id'] == case)
    row['actual'][key] = False
    role = (
        'host_observation'
        if case == 'RW-044'
        else 'client_observation'
        if case == 'RW-051'
        else 'readback'
    )
    ref = next(r for r in row['evidence'] if r['role'] == role)
    raw = json.loads((tmp_path / ref['path']).read_bytes())
    if case == 'RW-044':
        raw['user_instances_after'] = [{'pid': 99}]
        row['actual']['host_matches_launch'] = True
        row['actual']['user_instances_touched'] = 1
    if case == 'RW-049':
        raw['raw_reopen_observation']['patterns'][0]['name'] = 'wrong'
    if case == 'RW-050':
        raw['scene_after'] = {'patterns': 3}
    if case == 'RW-051':
        raw['reads'][1] = {'job': 'different'}
    if case == 'RW-052':
        ref = next(r for r in row['evidence'] if r['role'] == 'native_receipt')
        obj = json.loads((tmp_path / ref['path']).read_bytes())
        decoded = NativeCodec().decode(obj['operation_result']['result'])
        decoded['postcondition']['expected'] = 'wrong'
        obj['operation_result']['result'] = NativeCodec().encode(decoded)
        update_file(tmp_path, ref, signed(obj, record[1].secret))
    else:
        update_file(tmp_path, ref, raw)
    with pytest.raises(NativeRunInvalid):
        validate_native_run(record[0], export_root=tmp_path, context=record[1])


def test_fc016_017_no_historical_live_authority(record, tmp_path):
    evidence, snapshot, _ = pipeline(record, tmp_path)
    assert json.loads(evidence.note)['selection']['mutations_allowed'] is False
    assert json.loads(evidence.note)['selection']['status'] != 'owned'
    gate = snapshot['gates']['host']
    assert gate['execution_origin'] == 'recorded_replay' and gate['native_executed_now'] is False
    assert gate['observed_run_id'] == 'observed-run' and gate['replay_run_id'] == 'replay-run'
    record[0]['schema_version'] = 1
    record[3]()
    historical = classify_historical_native_run(record[2])
    assert historical['qualified'] is False and historical['mutations_allowed'] is False


@pytest.mark.parametrize('mode', ['missing', 'cycle', 'missing_role'])
def test_dependency_closure(record, tmp_path, mode):
    refs = record[0]['cases'][0]['evidence']
    if mode == 'missing':
        refs[0]['dependencies'] = ['absent.json']
    if mode == 'cycle':
        refs[0]['dependencies'] = [refs[0]['path']]
    if mode == 'missing_role':
        refs[:] = [r for r in refs if r['role'] != 'host_observation']
    with pytest.raises(NativeRunInvalid):
        validate_native_run(record[0], export_root=tmp_path, context=record[1])


def test_fc011_real_junction_escape(record, tmp_path):
    import os
    import subprocess

    outside = tmp_path.parent / (tmp_path.name + '-outside')
    outside.mkdir()
    ref = record[0]['cases'][0]['evidence'][0]
    (outside / 'launch.json').write_bytes((tmp_path / ref['path']).read_bytes())
    link = tmp_path / 'linked'
    if os.name == 'nt':
        result = subprocess.run(
            ['cmd', '/c', 'mklink', '/J', str(link), str(outside)], capture_output=True
        )
        assert result.returncode == 0, result.stderr
    else:
        link.symlink_to(outside, target_is_directory=True)
    try:
        ref['path'] = 'linked/launch.json'
        with pytest.raises(NativeRunInvalid, match='REPARSE'):
            validate_native_run(record[0], export_root=tmp_path, context=record[1])
    finally:
        if os.name == 'nt':
            os.rmdir(link)
        else:
            link.unlink()
        (outside / 'launch.json').unlink()
        outside.rmdir()


def test_sealed_source_cannot_relabel_foreign_command(record, tmp_path):
    context = replace(record[1], command_sha256_by_case={'RW-044': ('0' * 64,)})
    with pytest.raises(NativeRunInvalid, match='SEALED_COMMAND_BINDING'):
        validate_native_run(record[0], export_root=tmp_path, context=context)


@pytest.mark.parametrize(
    'case,role', [('RW-051', 'client_observation'), ('RW-052', 'restart_observation')]
)
def test_raw_observation_not_just_role_presence(record, tmp_path, case, role):
    row = next(r for r in record[0]['cases'] if r['case_id'] == case)
    ref = next(r for r in row['evidence'] if r['role'] == role)
    update_file(tmp_path, ref, {})
    with pytest.raises(NativeRunInvalid):
        validate_native_run(record[0], export_root=tmp_path, context=record[1])


@pytest.mark.parametrize(
    'dimension,valid', [(99.9, True), (100.1, True), (100.101, False), (75, False)]
)
def test_wire_dimensions_tolerance(record, tmp_path, dimension, valid):
    row = record[0]['cases'][1]
    ref = next(r for r in row['evidence'] if r['role'] == 'readback')
    obj = json.loads((tmp_path / ref['path']).read_bytes())
    obj['raw_reopen_observation']['patterns'][0]['dimensions']['width_mm'] = float(dimension)
    row['actual']['pattern_dimensions_mm'][0][0] = float(dimension)
    resize_signed_geometry(tmp_path, row, record[1], float(dimension))
    update_file(tmp_path, ref, obj)
    if valid:
        validate_native_run(
            record[0],
            export_root=tmp_path,
            context=replace(record[1], case_records_sha256=digest(record[0]['cases'])),
        )
    else:
        with pytest.raises(NativeRunInvalid, match='ACTUAL_FAILED'):
            validate_native_run(record[0], export_root=tmp_path, context=record[1])


@pytest.mark.parametrize('capability', ['api.export_api.ExportZPrjW', 'workflow.save_project'])
def test_wire_existing_save_payload(record, tmp_path, capability):
    # Real historical production result shape; no native aggregate inserted in signed payload.
    from pathlib import Path

    historical = json.loads(
        (Path(__file__).resolve().parent / 'fixtures/host-evidence/rw-049-journey.json').read_text()
    )
    existing = historical['artifact']['save_result']['result']
    row = record[0]['cases'][-1]
    cmdref = next(r for r in row['evidence'] if r['role'] == 'command')
    cmd = json.loads((tmp_path / cmdref['path']).read_bytes())
    cmd['operation'].update(
        capability_id=capability,
        module=None if capability.startswith('workflow.') else 'export_api',
        function=None if capability.startswith('workflow.') else 'ExportZPrjW',
        kind='workflow' if capability.startswith('workflow.') else 'api',
        workflow='save_project' if capability.startswith('workflow.') else None,
        args=['saved.zprj', False],
    )
    cmd = signed(cmd, record[1].secret)
    update_file(tmp_path, cmdref, cmd)
    parsed = parse_command(
        cmd,
        record[1].secret,
        instance=record[1].instance,
        authority_root=record[1].authority_root,
        authorize_entry=False,
    )
    record[1].command_sha256_by_case['RW-052'] = (parsed.command_sha256,)
    ref = next(r for r in row['evidence'] if r['role'] == 'native_receipt')
    receipt = json.loads((tmp_path / ref['path']).read_bytes())
    result = receipt['operation_result']
    result['result'] = existing['result']
    decoded = NativeCodec().decode(result['result'])
    original = decoded['native_return']
    data = b'owned test saved project'
    (tmp_path / 'saved.zprj').write_bytes(data)
    sha = hashlib.sha256(data).hexdigest()
    result['artifacts'] = [dict(path=original, sha256=sha, verification_level='presence')]
    receipt = make_receipt_v4(
        parsed,
        result,
        secret=record[1].secret,
        native_entry_state='returned',
        physical_instance_key=record[1].instance.key,
        plugin_nonce=record[1].instance.plugin_session_nonce,
        document_id='doc',
    )
    update_file(tmp_path, ref, receipt)
    ref['dependencies'].append('saved.zprj')
    row['evidence'].append(
        dict(
            path='saved.zprj',
            original_path=original,
            sha256=sha,
            size=len(data),
            role='asset',
            run_id=record[1].run_id,
            case_id='RW-052',
            candidate_id=record[1].candidate_id,
            dependencies=[],
        )
    )
    rb = next(r for r in row['evidence'] if r['role'] == 'readback')
    update_file(
        tmp_path,
        rb,
        dict(
            mutation_request_id=receipt['request_id'],
            artifact_sha256_before=sha,
            artifact_sha256_after=sha,
        ),
    )
    bind_case_reads(tmp_path, row, record[1], cmd, receipt)
    row['actual'].update(capability_id=capability, mutation_kind='save')
    captured = replace(record[1], case_records_sha256=digest(record[0]['cases']))
    assert validate_native_run(record[0], export_root=tmp_path, context=captured)
    result['result'] = NativeCodec().encode(
        {
            'native_return': original,
            'postcondition': {'adapter': 'artifact_presence', 'fresh_path': False},
        }
    )
    update_file(
        tmp_path,
        ref,
        make_receipt_v4(
            parsed,
            result,
            secret=record[1].secret,
            native_entry_state='returned',
            physical_instance_key=record[1].instance.key,
            plugin_nonce=record[1].instance.plugin_session_nonce,
            document_id='doc',
        ),
    )
    with pytest.raises(NativeRunInvalid):
        validate_native_run(record[0], export_root=tmp_path, context=record[1])


@pytest.mark.parametrize(
    'field,value',
    [
        ('native_entries_after', 2),
        ('projection_before', {'already': 'projected'}),
        ('broker_after', 'old'),
        ('job_events_after', 3),
        ('request_id', 'foreign'),
    ],
)
def test_wire_restart_observation_negative(record, tmp_path, field, value):
    row = record[0]['cases'][-1]
    ref = next(r for r in row['evidence'] if r['role'] == 'restart_observation')
    raw = json.loads((tmp_path / ref['path']).read_bytes())
    raw[field] = value
    update_file(tmp_path, ref, raw)
    with pytest.raises(NativeRunInvalid):
        validate_native_run(record[0], export_root=tmp_path, context=record[1])


def test_wire_rename_substring_not_a_capability(record, tmp_path):
    row = record[0]['cases'][-1]
    ref = next(r for r in row['evidence'] if r['role'] == 'command')
    cmd = json.loads((tmp_path / ref['path']).read_bytes())
    cmd['operation']['capability_id'] = 'api.pattern_api.FakeRename'
    cmd = signed(cmd, record[1].secret)
    update_file(tmp_path, ref, cmd)
    parsed = parse_command(
        cmd,
        record[1].secret,
        instance=record[1].instance,
        authority_root=record[1].authority_root,
        authorize_entry=False,
    )
    record[1].command_sha256_by_case['RW-052'] = (parsed.command_sha256,)
    ref = next(r for r in row['evidence'] if r['role'] == 'native_receipt')
    receipt = json.loads((tmp_path / ref['path']).read_bytes())
    update_file(
        tmp_path,
        ref,
        make_receipt_v4(
            parsed,
            receipt['operation_result'],
            secret=record[1].secret,
            native_entry_state='returned',
            physical_instance_key=record[1].instance.key,
            plugin_nonce=record[1].instance.plugin_session_nonce,
            document_id='doc',
        ),
    )
    with pytest.raises(NativeRunInvalid):
        validate_native_run(record[0], export_root=tmp_path, context=record[1])


@pytest.mark.parametrize('case', ['RW-049', 'RW-050'])
def test_review_unsigned_rehash_cannot_override_signed_reads(record, tmp_path, case):
    row = next(r for r in record[0]['cases'] if r['case_id'] == case)
    signed_before = {
        r['path']: (tmp_path / r['path']).read_bytes()
        for r in row['evidence']
        if r['role'] == 'native_receipt'
    }
    ref = next(r for r in row['evidence'] if r['role'] == 'readback')
    raw = json.loads((tmp_path / ref['path']).read_bytes())
    if case == 'RW-049':
        raw['raw_reopen_observation']['patterns'][0]['name'] = 'forged'
        raw['expected_patterns'][0]['name'] = 'forged'
    else:
        raw['scene_before']['patterns'][0]['name'] = 'forged'
        raw['scene_after']['patterns'][0]['name'] = 'forged'
    update_file(tmp_path, ref, raw)
    with pytest.raises(NativeRunInvalid, match='UNSIGNED_READBACK_MISMATCH'):
        validate_native_run(record[0], export_root=tmp_path, context=record[1])
    assert all((tmp_path / path).read_bytes() == data for path, data in signed_before.items())


@pytest.mark.parametrize(
    'case,role', [('RW-051', 'client_observation'), ('RW-052', 'restart_observation')]
)
def test_review_identical_unrelated_jobs_rejected(record, tmp_path, case, role):
    row = next(r for r in record[0]['cases'] if r['case_id'] == case)
    ref = next(r for r in row['evidence'] if r['role'] == role)
    raw = json.loads((tmp_path / ref['path']).read_bytes())
    raw['reads'] = [{'unrelated': 1}, {'unrelated': 1}]
    update_file(tmp_path, ref, raw)
    with pytest.raises(NativeRunInvalid):
        validate_native_run(record[0], export_root=tmp_path, context=record[1])


@pytest.mark.parametrize('key', ['job_id', 'state', 'request_id', 'receipt_hash', 'result_sha256'])
def test_review_job_read_exact_binding(record, tmp_path, key):
    row = record[0]['cases'][-2]
    ref = next(r for r in row['evidence'] if r['role'] == 'client_observation')
    raw = json.loads((tmp_path / ref['path']).read_bytes())
    receipt_ref = next(r for r in row['evidence'] if r['role'] == 'native_receipt')
    receipt = json.loads((tmp_path / receipt_ref['path']).read_bytes())
    raw['reads'] = [
        normalize_job_read(job, [receipt], request_id=receipt['request_id']) for job in raw['reads']
    ]
    for job in raw['reads']:
        (job if key in ('job_id', 'state') else job['result'])[key] = 'foreign'
    update_file(tmp_path, ref, raw)
    with pytest.raises(NativeRunInvalid):
        validate_native_run(record[0], export_root=tmp_path, context=record[1])


def test_review_host_and_merge_preserve_provenance(monkeypatch):
    from marvd_mcp.qualification import host_runner
    from marvd_mcp.qualification.execution_evidence import (
        AssertionResult,
        ExecutionEvidence,
        merge_evidence,
    )

    replay = ExecutionEvidence(
        layer='host',
        origin='host_runner',
        executed=True,
        returncode=0,
        selection_complete=True,
        assertions=(AssertionResult(name='proof', passed=True, case_id='RW-052'),),
        execution_origin='recorded_replay',
        native_executed_now=False,
        observed_run_id='old',
        replay_run_id='new',
    )
    monkeypatch.setattr(host_runner, 'run_owned_native_case', lambda **kwargs: replay)
    monkeypatch.setattr(
        host_runner,
        'acquire_owned_host',
        lambda **kwargs: dict(
            status='owned',
            pid=1,
            reason_code=None,
            user_instances_touched=0,
            instances_observed=1,
            proof={'receipt_id': 'launch'},
        ),
    )
    result = host_runner.run_host_layer(
        run_id='new',
        case_ids=['RW-052'],
        options=dict(observe=False, shadow_root=False, native_case_runner=lambda **kwargs: None),
    )
    assert (
        result.execution_origin == 'recorded_replay'
        and result.observed_run_id == 'old'
        and result.replay_run_id == 'new'
    )
    assert result.native_executed_now is False
    merged = merge_evidence([replay, replay])
    assert merged.execution_origin == 'recorded_replay' and merged.observed_run_id == 'old'
    live = replace(
        replay,
        execution_origin='live',
        native_executed_now=True,
        observed_run_id=None,
        replay_run_id=None,
    )
    mixed = merge_evidence([live, replay])
    assert mixed.execution_origin == 'mixed' and mixed.native_executed_now is False
    assert {p['execution_origin'] for p in mixed.as_dict()['provenance']} == {
        'live',
        'recorded_replay',
    }
    assert merge_evidence([mixed]).execution_origin == 'mixed'


def resize_signed_geometry(root, row, context, width):
    for ref in row['evidence']:
        if ref['role'] != 'native_receipt':
            continue
        cmd = json.loads((root / ref['command_path']).read_bytes())
        op = cmd['operation']
        if op['args'] != [0] or op['function'] not in (
            'GetPatternInputInformation',
            'GetPatternLineInfo',
        ):
            continue
        receipt = json.loads((root / ref['path']).read_bytes())
        raw = json.loads(NativeCodec().decode(receipt['operation_result']['result']))
        if op['function'] == 'GetPatternInputInformation':
            pattern = raw['Pattern InputInformation'][0]
            for point in pattern['PointList'][1:]:
                if point['Point positionX'] == 100.0:
                    point['Point positionX'] = width
            for line in pattern['LineList'][1:]:
                if line['Line index'] in ('0', '2'):
                    line['Line length'] = width
        else:
            for line in raw['lines']:
                if line['lineIndex'] in (0, 2):
                    line['length'] = width
                for end in ('start', 'end'):
                    if line[end]['x'] == 100.0:
                        line[end]['x'] = width
        receipt['operation_result']['result'] = NativeCodec().encode(json.dumps(raw))
        update_file(root, ref, signed(receipt, context.secret))


def test_review_native_runner_exports_replay_provenance(record, tmp_path):
    from marvd_mcp.qualification.host_runner import run_owned_native_case

    result = run_owned_native_case(
        selection={'status': 'owned'},
        case_ids=['RW-044'],
        run_id='current',
        options=dict(
            native_case_runner=native_case_runner,
            native_run_path=record[2],
            native_export_root=tmp_path,
            native_validation_context=record[1],
        ),
    )
    assert result.execution_origin == 'recorded_replay' and result.observed_run_id == 'observed-run'
    assert result.replay_run_id == 'current' and result.native_executed_now is False


def test_job_normalizer_real_projected_wire_and_missing_receipt_ref(record, tmp_path):
    from marvd_mcp.ipc_v4 import DispatcherClientV4

    row = record[0]['cases'][-1]
    ref = next(r for r in row['evidence'] if r['role'] == 'native_receipt')
    receipt = json.loads((tmp_path / ref['path']).read_bytes())
    projected = DispatcherClientV4.outcome(
        receipt['request_id'],
        submitted=True,
        responded=True,
        reason='LATE_RECEIPT_SETTLED',
        native_entry_state='returned',
        result=receipt['operation_result'],
    )
    raw = {
        'at': 'now',
        'state': 'completed',
        'result': {
            'job_id': receipt['job_id'],
            'journey': {
                'operations': [
                    {'capability_id': 'api.pattern_api.SetPatternPieceName', 'result': projected}
                ]
            },
        },
    }
    original = copy.deepcopy(raw)
    normalized = normalize_job_read(raw, [receipt], request_id=receipt['request_id'])
    assert normalized['raw_job'] == original and raw == original
    assert normalized['result']['receipt_hash'] == digest(receipt)
    assert normalized['result']['raw_result_sha256'] == [digest(projected)]
    raw['result']['journey']['operations'][0]['result']['result'] = NativeCodec().encode('tampered')
    with pytest.raises(ValueError, match='JOB_NATIVE_RESULT_MISMATCH'):
        normalize_job_read(raw, [receipt], request_id=receipt['request_id'])


def test_job_normalizer_wrong_present_receipt_hash(record, tmp_path):
    row = record[0]['cases'][-1]
    ref = next(r for r in row['evidence'] if r['role'] == 'native_receipt')
    receipt = json.loads((tmp_path / ref['path']).read_bytes())
    operation = {**receipt['operation_result'], 'receipt_ref': {'receipt_hash': '0' * 64}}
    raw = {
        'job_id': receipt['job_id'],
        'state': 'completed',
        'result': {'operations': [{'result': operation}]},
    }
    with pytest.raises(ValueError, match='JOB_RECEIPT_HASH_MISMATCH'):
        normalize_job_read(raw, [receipt], request_id=receipt['request_id'])


def test_capture_digest_failed_job_cannot_be_promoted(record, tmp_path):
    row = next(r for r in record[0]['cases'] if r['case_id'] == 'RW-051')
    record[0]['cases'] = [row]
    observation_ref = next(r for r in row['evidence'] if r['role'] == 'client_observation')
    observation = json.loads((tmp_path / observation_ref['path']).read_bytes())
    for job in observation['reads']:
        job['state'] = 'failed'
    update_file(tmp_path, observation_ref, observation)
    row['actual'].update(job_completed=False, two_reads_identical=False)
    row['passed'] = False
    context = replace(record[1], case_records_sha256=digest(record[0]['cases']))
    validate_native_run(record[0], export_root=tmp_path, context=context)
    originals = {
        r['path']: (tmp_path / r['path']).read_bytes()
        for r in row['evidence']
        if r['role'] == 'native_receipt'
    }
    for job in observation['reads']:
        job['state'] = 'completed'
    update_file(tmp_path, observation_ref, observation)
    row['actual'].update(job_completed=True, two_reads_identical=True)
    row['passed'] = True
    with pytest.raises(NativeRunInvalid, match='CAPTURE_CASE_RECORDS_DIGEST_MISMATCH'):
        validate_native_run(record[0], export_root=tmp_path, context=context)
    assert all((tmp_path / p).read_bytes() == raw for p, raw in originals.items())


def test_capture_digest_required_after_native_semantics(record, tmp_path):
    context = replace(record[1], case_records_sha256='')
    with pytest.raises(NativeRunInvalid, match='CAPTURE_CASE_RECORDS_DIGEST_REQUIRED'):
        validate_native_run(record[0], export_root=tmp_path, context=context)
    ref = next(r for r in record[0]['cases'][0]['evidence'] if r['role'] == 'native_receipt')
    receipt = json.loads((tmp_path / ref['path']).read_bytes())
    receipt['signature'] = '0' * 64
    update_file(tmp_path, ref, receipt)
    with pytest.raises(NativeRunInvalid, match='SIGNATURE_INVALID'):
        validate_native_run(record[0], export_root=tmp_path, context=context)


def test_capture_digest_passed_bit_is_immutable(record, tmp_path):
    row = record[0]['cases'][0]
    row['passed'] = False
    context = replace(record[1], case_records_sha256=digest(record[0]['cases']))
    validate_native_run(record[0], export_root=tmp_path, context=context)
    row['passed'] = True
    with pytest.raises(NativeRunInvalid, match='CAPTURE_CASE_RECORDS_DIGEST_MISMATCH'):
        validate_native_run(record[0], export_root=tmp_path, context=context)


def test_reconciliation_unknown_job_positive(record, tmp_path):
    from marvd_mcp.qualification.native_evaluators import normalize_reconciliation_read

    row = record[0]['cases'][-1]
    rc = next(r for r in row['evidence'] if r['role'] == 'native_receipt')
    receipt = json.loads((tmp_path / rc['path']).read_bytes())
    ref = next(r for r in row['evidence'] if r['role'] == 'restart_observation')
    observation = json.loads((tmp_path / ref['path']).read_bytes())
    original = copy.deepcopy(observation['reads'][0])
    result = normalize_reconciliation_read(
        original,
        [receipt],
        request_id=receipt['request_id'],
        before_job=observation['job_before_settlement'],
        observed_by=observation['broker_after'],
    )
    assert result['state'] == 'unknown' and result['result'] is None
    assert (
        result['projection']['effect_state'] == 'applied'
        and result['job_verdict_unchanged'] is True
    )
    assert original == result['raw_job']
    validate_native_run(record[0], export_root=tmp_path, context=record[1])


@pytest.mark.parametrize('fault', ['request', 'hash', 'state', 'result'])
def test_reconciliation_unrelated_or_overwritten_refused(record, tmp_path, fault):
    from marvd_mcp.qualification.native_evaluators import normalize_reconciliation_read

    row = record[0]['cases'][-1]
    receipt = json.loads(
        (
            tmp_path / next(r for r in row['evidence'] if r['role'] == 'native_receipt')['path']
        ).read_bytes()
    )
    observation = json.loads(
        (
            tmp_path
            / next(r for r in row['evidence'] if r['role'] == 'restart_observation')['path']
        ).read_bytes()
    )
    job = observation['reads'][0]
    if fault == 'request':
        job['settled_receipts'][0]['request_id'] = 'unrelated'
    if fault == 'hash':
        job['settled_receipts'][0]['projection']['receipt_hash'] = '0' * 64
    if fault == 'state':
        job['state'] = 'completed'
    if fault == 'result':
        job['result'] = {'fabricated': 'success'}
    with pytest.raises(ValueError):
        normalize_reconciliation_read(
            job,
            [receipt],
            request_id=receipt['request_id'],
            before_job=observation['job_before_settlement'],
            observed_by=observation['broker_after'],
        )
