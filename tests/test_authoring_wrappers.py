"""Lost acknowledgments and retained terminal resources must never replay mutations."""

import asyncio
import importlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from marvd_mcp.shared.authoring_intents import public_payload_sha256


def draft_module(monkeypatch):
    monkeypatch.syspath_prepend(
        str(Path(__file__).parents[1] / 'skills/md-garment-authoring/scripts')
    )
    return importlib.import_module('md_draft')


class Session:
    def __init__(self, root, recovery, *, lost=False, terminal='completed', modern=True):
        self.root, self.recovery = root, recovery
        self.lost, self.terminal, self.modern = lost, terminal, modern
        self.calls, self.resources, self.observations = [], [], 0
        self.full_result = {
            'status': 'ok',
            'result': {
                'status': 'ok',
                'results': [{'id': f'c{i}', 'ok': True, 'value': i} for i in range(30)],
            },
        }

    async def list_tools(self):
        fields = {'as_job': {}, 'intent_id': {}} if self.modern else {}
        return SimpleNamespace(
            tools=[SimpleNamespace(name='md_api_batch', inputSchema={'properties': fields})]
        )

    async def call_tool(self, name, args):
        self.calls.append((name, args))
        if name == 'md_status':
            result = {
                'status': 'ok',
                'result': {
                    'authoring_backend': {
                        'backend': 'broker',
                        'state_root': str(self.root),
                        'state_root_id': 'canonical-test-root',
                    }
                },
            }
        elif name == 'md_api_batch':
            record = json.loads(
                (self.recovery / (args['intent_id'] + '.json')).read_text(encoding='utf-8')
            )
            assert record['submission_state'] == 'submitting'
            assert record['payload_sha256'] == public_payload_sha256(name, args)
            if self.lost:
                raise ConnectionError('response lost after broker accepted')
            result = {
                'status': 'submitted',
                'backend': 'broker',
                'job_id': 'job-1',
                'result_state': 'pending',
                'result': {'results': [{'id': 'poison', 'value': 'pending'}]},
            }
        elif name == 'md_job_find':
            result = {
                'status': 'ok',
                'backend': 'broker',
                'job_id': 'job-1',
                'job_state': 'running',
            }
        elif name == 'md_job_get':
            assert args['backend'] == 'broker' and args['wait_ms'] <= 10000
            assert args['state_root'] == str(self.root)
            self.observations += 1
            state = 'running' if self.observations == 1 else self.terminal
            result = {
                'status': state,
                'version': self.observations,
                'job_id': 'job-1',
                'result_summary': {'truncated': True},
                'result_ref': {'uri': 'md://jobs/job-1/result'},
            }
        elif name == 'md_api_invoke':
            result = {'status': 'ok', 'result': 2}
        else:
            raise AssertionError(name)
        return SimpleNamespace(structuredContent=result, content=[], isError=False)

    async def read_resource(self, uri):
        self.resources.append(uri)
        return SimpleNamespace(contents=[SimpleNamespace(text=json.dumps(self.full_result))])


def test_lost_ack_recovers_existing_intent_and_reads_full_result_without_replay(
    monkeypatch, tmp_path
):
    module = draft_module(monkeypatch)
    recovery = tmp_path / 'recover'
    session = Session(tmp_path.resolve(), recovery, lost=True)
    md = module.MD(session, 123, recovery_dir=recovery)
    values = asyncio.run(
        md.batch(
            [
                {'id': f'c{i}', 'module': 'pattern_api', 'function': 'GetPatternCount'}
                for i in range(30)
            ]
        )
    )
    assert len(values) == 30 and values['c29'] == 29
    assert [name for name, _ in session.calls].count('md_api_batch') == 1
    assert [name for name, _ in session.calls].count('md_job_find') == 1
    assert 'md_api_invoke' not in [name for name, _ in session.calls]
    assert session.resources == ['md://jobs/job-1/result']
    record = json.loads(next(recovery.glob('*.json')).read_text(encoding='utf-8'))
    assert record['job_id'] == 'job-1' and record['submission_state'] == 'acknowledged'
    another = module.MD(session, 123, recovery_dir=recovery)
    recovered = asyncio.run(another.recover_job(record['intent_id']))
    assert recovered['job_id'] == 'job-1'
    assert [name for name, _ in session.calls].count('md_api_batch') == 1


def test_failed_terminal_preserves_structured_result_and_locator_without_fallback(
    monkeypatch, tmp_path
):
    module = draft_module(monkeypatch)
    session = Session(tmp_path.resolve(), tmp_path / 'recover', terminal='failed')
    session.full_result = {
        'status': 'error',
        'reason_code': 'NATIVE_FAILED',
        'result': {'results': []},
    }
    md = module.MD(session, 123, recovery_dir=tmp_path / 'recover')
    with pytest.raises(module.JobStopped) as caught:
        asyncio.run(md.batch([{'module': 'pattern_api', 'function': 'GetPatternCount'}]))
    assert caught.value.result['result']['reason_code'] == 'NATIVE_FAILED'
    assert caught.value.locator['job_id'] == 'job-1' and Path(caught.value.recovery_path).is_file()
    assert 'md_api_invoke' not in [name for name, _ in session.calls]


def test_legacy_fallback_selected_only_from_readonly_schema_before_first_mutation(
    monkeypatch, tmp_path
):
    module = draft_module(monkeypatch)
    session = Session(tmp_path.resolve(), tmp_path / 'recover', modern=False)
    md = module.MD(session, 123, recovery_dir=tmp_path / 'recover')
    values = asyncio.run(
        md.batch([{'id': 'count', 'module': 'pattern_api', 'function': 'GetPatternCount'}])
    )
    assert values == {'count': 2}
    assert [name for name, _ in session.calls] == ['md_api_invoke']


def test_public_intent_hash_fills_defaults_and_ignores_only_submission_authority_fields():
    args = {'calls': []}
    first = public_payload_sha256('md_api_batch', args)
    assert first == public_payload_sha256(
        'md_api_batch',
        {
            **args,
            'timeout': 600,
            'as_job': True,
            'intent_id': 'anything',
            'confirmation_token': 'opaque',
        },
    )
    assert first != public_payload_sha256('md_api_batch', {**args, 'timeout': 601})
    with pytest.raises(ValueError):
        public_payload_sha256('md_api_batch', {**args, 'timeout': float('nan')})


def test_recovery_equivalent_defaults_never_create_second_submission(tmp_path):
    from uuid import uuid4

    from marvd_mcp.authoring_recovery import SubmissionRecovery

    store, intent = SubmissionRecovery(tmp_path / 'records'), str(uuid4())
    backend = {'backend': 'broker', 'state_root': str(tmp_path.resolve()), 'state_root_id': 'same'}
    original = {'calls': []}
    key = public_payload_sha256('md_api_batch', original)
    _, created = store.prepare(
        intent_id=intent,
        payload_sha256=key,
        tool='md_api_batch',
        arguments=original,
        backend=backend,
    )
    recovered, repeated = store.prepare(
        intent_id=intent,
        payload_sha256=key,
        tool='md_api_batch',
        arguments={**original, 'timeout': 600.0},
        backend=backend,
    )
    assert created and not repeated and recovered['arguments'] == original


def test_trusted_blender_programs_are_package_resources_without_importing_bpy():
    from importlib.resources import files

    from marvd_mcp.blender_resources import PROGRAMS, run_blender_program

    assert all(
        files('marvd_mcp.blender').joinpath(program + '.py').is_file() for program in PROGRAMS
    )
    with pytest.raises(ValueError, match='TRUSTED_BLENDER_PROGRAM_UNKNOWN'):
        run_blender_program('../caller_script', [])
