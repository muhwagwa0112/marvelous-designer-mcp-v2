"""Windows SAVED path representation, with real stage/receipt/document admission.

Only SDK scene return and OS identity observation are scripted. All files belong
to tmp_path; no installed package, persisted live SAVED or MD state is modified.
"""

import os
from copy import deepcopy
from pathlib import Path
from uuid import uuid4

import pytest
from test_full_completion_fixture_resume import RECIPE, observer, prepared_save

from marvd_mcp.shared.protocol import InstanceIdentity
from marvd_mcp.workflows.fixture_stages import FixtureStages


@pytest.fixture
def saved(tmp_path, monkeypatch):
    case = prepared_save(tmp_path)
    ref = case.stages.complete('SAVED', case.record)
    fresh = observer(case)
    monkeypatch.setattr(
        'marvd_mcp.shared.bootstrap.observe_process_identity', lambda pid: case.h.identity.to_dict()
    )
    return case, ref, fresh


def scene_path(case, path):
    def reply(operation):
        assert operation == {
            'kind': 'workflow',
            'capability_id': 'workflow.scene_info',
            'workflow': 'scene_info',
            'module': None,
            'function': None,
            'args': [],
            'kwargs': {},
        }
        return {'project_path': path}, []

    case.sdk.reply = reply


@pytest.mark.skipif(
    os.name != 'nt', reason='Requires real Windows Path resolution of slash variants'
)
def test_native_forward_slashes_admit_same_saved_windows_file(saved):
    case, ref, fresh = saved
    source = Path(case.record['artifact']['path'])
    native = source.as_posix()
    assert native != str(source) and Path(native).is_absolute()
    assert Path(native).resolve() == source.resolve()
    original_artifact, original_boundary = source.read_bytes(), Path(ref['path']).read_bytes()
    before = deepcopy(case.sdk.entries)
    scene_path(case, native)
    stages = FixtureStages(fresh, RECIPE, case.execution_id)
    stages.admit(stages.load(ref))
    assert fresh.document_bound
    assert (fresh.document_id, fresh.document_generation) == (
        case.session.document_id,
        case.session.document_generation,
    )
    assert [op['capability_id'] for _, op in case.sdk.entries[len(before) :]] == [
        'workflow.scene_info'
    ]
    assert case.sdk.entries[: len(before)] == before
    assert source.read_bytes() == original_artifact
    assert Path(ref['path']).read_bytes() == original_boundary


@pytest.mark.parametrize('changed', ['different_absolute', 'relative'])
def test_other_or_relative_active_path_cannot_bind_saved_document(saved, changed):
    case, ref, fresh = saved
    source = Path(case.record['artifact']['path'])
    native = (
        str(source.with_name('another.zprj')) if changed == 'different_absolute' else source.name
    )
    scene_path(case, native)
    before = len(case.sdk.entries)
    stages = FixtureStages(fresh, RECIPE, case.execution_id)
    with pytest.raises(ValueError, match='^STAGE_ACTIVE_PATH_CHANGED$'):
        stages.admit(stages.load(ref))
    assert fresh.document_bound is False
    assert [op['capability_id'] for _, op in case.sdk.entries[before:]] == ['workflow.scene_info']


@pytest.mark.parametrize('changed', ['process', 'nonce'])
def test_same_path_does_not_authorize_another_instance_or_nonce(saved, changed):
    case, ref, fresh = saved
    original = case.h.identity
    fresh.instance = InstanceIdentity(
        original.pid + 1 if changed == 'process' else original.pid,
        original.process_created_at,
        original.executable_identity,
        str(uuid4()) if changed == 'nonce' else original.plugin_session_nonce,
    )
    scene_path(case, Path(case.record['artifact']['path']).as_posix())
    before = deepcopy(case.sdk.entries)
    stages = FixtureStages(fresh, RECIPE, case.execution_id)
    with pytest.raises(ValueError, match='^STAGE_INSTANCE_CHANGED$'):
        stages.admit(stages.load(ref))
    assert case.sdk.entries == before
    assert fresh.document_bound is False
