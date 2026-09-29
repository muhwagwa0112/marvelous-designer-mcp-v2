"""Recipe production seam must supply native guards and reject altered checkpoints."""

from contextlib import nullcontext
from types import SimpleNamespace
from uuid import uuid4

import pytest

from marvd_mcp.atomic import sha256_file
from marvd_mcp.native_runtime import NativeSession
from marvd_mcp.shared.protocol import InstanceIdentity


def test_recipe_rename_uses_fresh_target_and_unchanged_owned_checkpoint(tmp_path):
    session = object.__new__(NativeSession)
    session.instance = InstanceIdentity(1234, '2026-09-21T00:00:00+00:00', 'a' * 64, str(uuid4()))
    operation = {
        'kind': 'api',
        'module': 'pattern_api',
        'function': 'SetPatternPieceName',
        'workflow': None,
        'capability_id': 'api.pattern_api.SetPatternPieceName',
        'args': [0, 'Renamed'],
        'kwargs': {},
    }
    session.bridge = SimpleNamespace(
        root=tmp_path,
        bindings={
            operation['capability_id']: {
                **{k: operation[k] for k in ('kind', 'module', 'function', 'workflow')},
                'signature': 'SetPatternPieceName(arg0: int, arg1: str) -> None',
            }
        },
    )
    folder = tmp_path / 'checkpoints'
    folder.mkdir()
    path = folder / 'owned.zprj'
    path.write_bytes(b'synthetic checkpoint bytes')
    checkpoint = {
        'valid': True,
        'instance': session.instance.to_dict(),
        'path': str(path),
        'sha256': sha256_file(path),
    }
    session.writer = lambda: nullcontext()
    session.inspect = lambda: SimpleNamespace(
        value={'patterns': [{'index': 0, 'name': 'Actual old name', 'fabric_index': 2}]}
    )
    calls = []
    session.call = lambda op, **kw: calls.append((op, kw)) or {'synthetic': True}
    session.call_recipe_operation(operation, checkpoint=checkpoint, timeout=10)
    assert calls[0][1]['target_preconditions']['pattern'] == {
        'index': 0,
        'name': 'Actual old name',
        'fabric_index': 2,
    }
    assert 'owned_fixture_checkpoint' in calls[0][1]['observed_preconditions']
    path.write_bytes(b'changed outside the workflow')
    with pytest.raises(ValueError, match='RECIPE_CHECKPOINT_STALE'):
        session.call_recipe_operation(operation, checkpoint=checkpoint, timeout=10)
    assert len(calls) == 1
