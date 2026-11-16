"""Selected-project durable file/admission boundary; no native reopen executed."""
from types import SimpleNamespace
import time
import uuid

import pytest

from marvd_mcp.atomic import sha256_file
from marvd_mcp.generated_candidates import EvidenceRejected
from marvd_mcp.generated_project_reopen import prepare_reopen_intent, consume_reopen_intent
from marvd_mcp.shared.codec import digest
from marvd_mcp.shared.codec import canonical_bytes
from marvd_mcp.state.db import StateDatabase


def test_selected_reopen_one_use_and_unknown_are_observe_only(tmp_path):
    # Import the real dispatch modules too: the new kind must resolve its actual
    # implementation, not an optional/canned wire callback.
    from marvd_mcp.broker.generated_finalizer import KIND, GeneratedFinalizerSource, _source
    from marvd_mcp.workorder.generated_finalizer_policy import authorize_generated_finalizer_operation
    from marvd_mcp.broker.worker import default_runner
    assert KIND == "domain.garment.generated_finalize"
    assert callable(default_runner) and callable(authorize_generated_finalizer_operation)
    db = StateDatabase(tmp_path / "state.sqlite3", clock=time.time)
    session = SimpleNamespace(bridge=SimpleNamespace(database=db, observation_adapters={}),
                              document_id=str(uuid.uuid4()), document_generation=2)
    with pytest.raises(EvidenceRejected, match="GENERATED_FINALIZER_SEMANTIC_SOURCE_UNAVAILABLE"):
        _source(session, "absent", {})
    source = tmp_path / "sealed.zprj"
    source.write_bytes(b"sealed project fixture bytes")
    manifest = tmp_path / "manifest.json"
    manifest.write_bytes(b'{"complete":true}')
    action_id, job_id = str(uuid.uuid4()), str(uuid.uuid4())
    selection = {"finalize_action_id": action_id, "source_path": str(source),
        "worker_scope": {"project_root": str(tmp_path / "worker")},
        "verifier_local_path": str(tmp_path / "worker" / action_id / "selected.zprj"),
        "selected_project_sha256": sha256_file(source), "project_manifest_ref": str(manifest),
        "project_manifest_sha256": sha256_file(manifest)}
    grant = {"job_id": job_id, "exact_scope": "fixture-journal-only"}
    operation = prepare_reopen_intent(session, selection, grant)
    assert source.read_bytes() == b"sealed project fixture bytes"
    with pytest.raises(EvidenceRejected, match="INTENT_CHANGED"):
        consume_reopen_intent(db, action_id=action_id, job_id=job_id,
            grant_sha256=digest(grant), operation={**operation, "args": [str(source)]})
    consume_reopen_intent(db, action_id=action_id, job_id=job_id,
        grant_sha256=digest(grant), operation=operation)
    with pytest.raises(EvidenceRejected, match="OBSERVE_ONLY"):
        consume_reopen_intent(db, action_id=action_id, job_id=job_id,
            grant_sha256=digest(grant), operation=operation)
    with db.transaction() as connection:
        connection.execute("UPDATE generated_selected_reopens SET state='unknown' WHERE action_id=?", (action_id,))
    with pytest.raises(EvidenceRejected, match="OBSERVE_ONLY"):
        prepare_reopen_intent(session, selection, grant)
    with pytest.raises(EvidenceRejected, match="OBSERVE_ONLY"):
        consume_reopen_intent(db, action_id=action_id, job_id=job_id,
            grant_sha256=digest(grant), operation=operation)


def test_known_terminal_source_gap_projects_failure_not_success():
    # Pure projection boundary; authentication is the caller's separate real
    # journal/counter path. These inputs do not claim a native receipt was run.
    from marvd_mcp.broker.generated_finalizer import _source_unavailable_evidence
    action = SimpleNamespace(arguments_json=canonical_bytes({"worker_id": "worker",
        "candidate_id": "candidate", "project_sha256": "a"*64}))
    source = {"terminal_ref": "native-parent:fixture:authenticated-terminal",
        "result": {"status": "precondition_failed", "effect_state": "none",
                   "reason_code": "GENERATED_FINALIZER_SEMANTIC_SOURCE_UNAVAILABLE"}}
    failure = _source_unavailable_evidence(action, source)
    assert failure.outcome == "source_unavailable" and failure.worker_id == "worker"
    assert failure.selected_candidate_id == "candidate" and failure.selected_project_sha256 == "a"*64
    assert failure.terminal_settlement_ref == source["terminal_ref"]
    assert not failure.final_garment_quality_passed and not failure.final_output_quality_passed
    assert not failure.delivery_manifests and not failure.consumer_comparison_refs
    assert not failure.generated_semantics_receipt_ref and not failure.final_quality_manifest_ref
    assert not failure.reopened_project_receipt_ref
    source["result"].update(status="unverified", effect_state="applied")
    with pytest.raises(EvidenceRejected):
        _source_unavailable_evidence(action, source)
    source["reopened_project_receipt_ref"] = "generated-selected-reopen:real-journal-ref"
    assert _source_unavailable_evidence(action, source).reopened_project_receipt_ref == source["reopened_project_receipt_ref"]
    for status, effect in (("unknown_outcome", "unknown"), ("unverified", "partial"),
                           ("precondition_failed", "unknown")):
        source["result"].update(status=status, effect_state=effect)
        with pytest.raises(EvidenceRejected):
            _source_unavailable_evidence(action, source)
