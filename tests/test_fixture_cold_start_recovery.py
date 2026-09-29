"""Signed cold-start pair plus 17 checkpoint-bound commands, with exact native scene correlation."""

import pytest
import test_fixture_checkpoint_recovery
from test_raw_fixture_checkpoint_recovery import raw_args

from marvd_mcp.broker.fixture_recovery import prepare_raw_fixture_recovery

# Shared pytest fixtures, registered in this module under their own names.
sample = test_fixture_checkpoint_recovery.sample


@pytest.mark.parametrize('sample', [{'raw': True, 'cold': True}], indirect=True)
def test_authenticated_two_prefix_and_seventeen_bound_are_preserved(sample):
    s = sample
    s.mutate()
    before = s.h.store.status(s.h.job_id), s.h.ownership.state(s.h.identity.key)
    proof = prepare_raw_fixture_recovery(**raw_args(s))
    assert len(proof['receipts']) == 19
    prefix = proof['cold_start_prefix']
    assert (
        len(prefix['receipts']) == 2
        and prefix['ephemeral_generation'] == 0
        and prefix['bound_generation'] == 1
    )
    assert (
        prefix['ephemeral_document_id']
        != proof['checkpoint']['document_id']
        == prefix['bound_document_id']
    )
    assert prefix['runtime_manifest_scope'] == 'process_catalog_only'
    assert (
        proof['raw_checkpoint_only']['scene_ref'] == prefix['bound_scene_ref']
        or proof['raw_checkpoint_only']['scene_ref'] not in prefix['receipts']
    )
    assert proof['raw_checkpoint_only']['information_ref'] not in prefix['receipts']
    assert (s.h.store.status(s.h.job_id), s.h.ownership.state(s.h.identity.key)) == before


@pytest.mark.parametrize(
    'sample,reason',
    [
        ({'raw': True, 'cold': True, 'bad': 'order'}, 'RECOVERY_COLD_PREFIX_OPERATION_INVALID'),
        (
            {'raw': True, 'cold': True, 'bad': 'mixed_ephemeral'},
            'RECOVERY_COLD_PREFIX_DOCUMENT_SEQUENCE_INVALID',
        ),
        (
            {'raw': True, 'cold': True, 'bad': 'write_prefix'},
            'RECOVERY_COLD_PREFIX_OPERATION_INVALID',
        ),
        (
            {'raw': True, 'cold': True, 'bad': 'different_scene'},
            'RECOVERY_COLD_PREFIX_SCENE_MISMATCH',
        ),
        (
            {'raw': True, 'cold': True, 'bad': 'reentry'},
            'RECOVERY_COLD_PREFIX_DOCUMENT_SEQUENCE_INVALID',
        ),
    ],
    indirect=['sample'],
)
def test_authenticated_but_invalid_prefix_refuses_without_state_changes(sample, reason):
    s = sample
    s.mutate()
    before = s.h.store.status(s.h.job_id), s.h.ownership.state(s.h.identity.key)
    with pytest.raises(ValueError, match=reason):
        prepare_raw_fixture_recovery(**raw_args(s))
    assert (s.h.store.status(s.h.job_id), s.h.ownership.state(s.h.identity.key)) == before
