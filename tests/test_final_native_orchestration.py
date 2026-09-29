"""Offline orchestration tests: subprocess/native execution is explicitly mocked."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts import closeout_native_run as flow
from scripts.native_driver_support import write_attempt


@pytest.fixture
def offline(tmp_path, monkeypatch):
    root = tmp_path / 'run'
    root.mkdir()
    build = {'python': 'installed-python', 'wheel': 'sealed.whl', 'wheel_sha256': 'a' * 64}
    source = {'source_commit': 'b' * 40, 'content_sha256': 'c' * 64}
    flow.write(root / 'CANDIDATE_BUILD.json', build)
    flow.write(root / 'SOURCE_MANIFEST.json', source)
    calls = []
    control = {'fail': None, 'missing': False, 'residue': False, 'missing_context': False}
    run_root = root / 'native/runs' / root.name
    installed = {
        'deployment_path': str(root / 'actual-native-deployment.json'),
        'secret_path': 'private-secret',
    }
    statuses = {
        'preflight': 'clean',
        'build': 'current',
        'install': 'installed',
        'launch': 'owned',
        'bootstrap': 'ready',
        'prepare': 'prepared',
        'record': 'recorded',
        'teardown': 'torn_down',
        'rollback-installation': 'rolled_back',
    }

    def command(receipt_root, label, argv, **kwargs):
        calls.append((label, argv))
        if label == control['fail']:
            return {'returncode': 1}
        if label == 'native-surface':
            flow.write(
                root / 'native-surface' / root.name / 'case-results.json', {'offline_mock': True}
            )
            return {'returncode': 0}
        name = argv[3]
        payload = {'status': statuses.get(name, 'completed')}
        receipt_name = {
            'edit': 'rw-049-journey',
            'disconnect': 'rw-051-disconnect',
            'readback': 'rw-049-readback',
        }.get(name, name)
        if name == 'install':
            payload.update(installed)
        if name == 'fixture':
            payload['fixture'] = {'artifact': {'path': str(root / 'original.zprj')}}
        if name == 'readback' and '--reopen-path' in argv:
            receipt_name = 'reopen-fixture'
        if name == 'late':
            receipt_name = 'rw-052-late-receipt'
            if argv[argv.index('--fault-phase') + 1] == 'no-receipt':
                receipt_name = 'fc-043-unknown-without-receipt'
                payload['status'] = 'observed_unknown'
        if name == 'record':
            kind = (
                'rename' if label == 'record-rename' else 'save' if label == 'record-save' else None
            )
            payload['cases'] = [
                {'case_id': c, 'passed': True, 'actual': {'mutation_kind': kind}}
                for c in (['RW-052'] if kind else ['RW-044', 'RW-049', 'RW-050', 'RW-051'])
            ]
            if control['missing']:
                payload['cases'] = []
            context = root / (label + '-context.json')
            flow.write(context, {'offline_mock': True})
            payload['context_path'] = str(context)
        if name in ('teardown', 'rollback-installation') and control['residue']:
            payload['status'] = 'residual'
        write_attempt(run_root, root.name, receipt_name, payload)
        return {'returncode': 0}

    monkeypatch.setattr(flow, 'command', command)

    def seal(r, b, s, installation, invoke):
        assert installation['deployment_path'] == installed['deployment_path']
        runtime = {'candidate_id': 'native-candidate'}
        flow.write(r / 'NATIVE_RUNTIME_MANIFEST.json', runtime)
        return runtime

    monkeypatch.setattr(flow, '_seal_native', seal)

    def packet(path, export, installation, runtime):
        if control['missing_context']:
            raise flow.NativeStop('SIGNED_VALIDATION_CONTEXT_MISSING')
        data = flow.read(path)
        return data, Path(data['context_path'])

    monkeypatch.setattr(flow, '_validated_packet', packet)
    import scripts.run_native_surface_cases as surface

    def inputs(*args):
        assert args[3] == root / 'NATIVE_RUNTIME_MANIFEST.json'
        p = root / 'surface-input.json'
        flow.write(p, {'offline_mock': True})
        return {'report_paths': {'inputs': str(p)}}

    monkeypatch.setattr(surface, 'inputs_from_native_run', inputs)
    return SimpleNamespace(root=root, build=build, source=source, calls=calls, control=control)


def test_serial_selected_stages_packets_and_actual_native_tuple(offline):
    x = offline
    assert flow.run_native_qualification(x.root, x.build, x.source) == 0
    labels = [c[0] for c in x.calls]
    assert (
        labels.index('record-before-fault')
        < labels.index('native-surface')
        < labels.index('late-rename')
        < labels.index('late-save')
        < labels.index('late-no-receipt')
    )
    for kind in ('rename', 'save', 'no-receipt'):
        assert labels.index('reset-before-' + kind) < labels.index('late-' + kind)
    launch = next(args for label, args in x.calls if label == 'launch')
    assert launch[:2] == ['installed-python', '-I']
    assert launch[launch.index('--sealed-runtime') + 1] == str(
        x.root / 'NATIVE_RUNTIME_MANIFEST.json'
    )
    output = flow.read(x.root / 'NATIVE_RECORD_LOCATIONS.json')
    assert len(output['records']) == 3 and output['missing_requirements'] == []
    assert [r['phase'] for r in output['records']] == [
        'record-before-fault',
        'record-rename',
        'record-save',
    ]
    assert len({r['packet_path'] for r in output['records']}) == 3
    teardown = next(args for label, args in x.calls if label == 'teardown')
    assert '--close-md' not in teardown
    assert labels[-2:] == ['teardown', 'rollback-installation']


@pytest.mark.parametrize('stage', ['install', 'readback', 'native-surface', 'late-rename'])
def test_failure_stops_dependent_mutations_and_always_guarded_cleanup(offline, stage):
    x = offline
    x.control['fail'] = stage
    assert flow.run_native_qualification(x.root, x.build, x.source) == 1
    labels = [c[0] for c in x.calls]
    assert labels[-2:] == ['teardown', 'rollback-installation']
    assert 'late-save' not in labels and 'late-no-receipt' not in labels
    output = flow.read(x.root / 'NATIVE_RECORD_LOCATIONS.json')
    assert 'COMMAND_NOT_SUCCESSFUL:' + stage in output['missing_requirements']
    assert output['outcomes']


@pytest.mark.parametrize('fault', ['missing', 'missing_context', 'residue'])
def test_missing_records_or_cleanup_residue_is_unqualified(offline, fault):
    x = offline
    x.control[fault] = True
    assert flow.run_native_qualification(x.root, x.build, x.source) == 2
    output = flow.read(x.root / 'NATIVE_RECORD_LOCATIONS.json')
    assert output['missing_requirements']
    if fault != 'residue':
        assert 'late-rename' not in [c[0] for c in x.calls]


def test_existing_execution_receipt_cannot_be_overwritten(offline):
    x = offline
    flow.write(x.root / 'NATIVE_RECORD_LOCATIONS.json', {'previous': True})
    with pytest.raises(FileExistsError):
        flow.run_native_qualification(x.root, x.build, x.source)
    assert x.calls == []
