"""Actual signed queue stage binding; fake SDK/UI delivery only."""
import uuid

import pytest

from marvd_mcp.native_garment_stages import NativeGarmentStages, NativeGarmentStageStopped
from marvd_mcp.shared.codec import canonical_bytes, loads
from test_native_job_budget import make_native_budget_session


def test_native_stages_bind_hidden_requests_before_publication_and_never_replay_unknown(tmp_path, monkeypatch):
    fixture = make_native_budget_session(tmp_path, monkeypatch)
    session, bridge, invoke = fixture.session, fixture.bridge, fixture.invoke
    parent = str(uuid.uuid4())
    record, published = {"effect_state": "partial"}, []
    cancelled, cancel_after_hidden = [False], [False]

    def before_wake(request_id, timeout):
        # Transport may wake only after the immutable signed stage binding exists.
        with bridge.database.connection() as db:
            row = db.execute("SELECT request_json FROM native_garment_stage_requests WHERE request_id=?",
                             (request_id,)).fetchone()
        assert row is not None
        request = loads(bytes(row[0]))
        assert request["request_id"] == request_id
        assert request["native_call_budget"]["parent_job_id"] == parent
        published.append(request_id)
    monkeypatch.setattr(session, "_pump_trigger", before_wake)

    # Model a host preflight performing a real nested session read. Both requests
    # still traverse the actual signed transport/plugin and actual SDK wrappers.
    hidden = [True]
    def host_preflight(timeout):
        if hidden[0]:
            hidden[0] = False
            session.read("scene_info")
            if cancel_after_hidden[0]:
                cancelled[0] = True
        return {"state": "ready"}
    monkeypatch.setattr(session, "_require_background_pump", host_preflight)

    with bridge.job({"job_id": parent}):
        with session.native_job_budget(parent, 20) as budget:
            stages = NativeGarmentStages(session, job_id=parent, plan_sha256="c" * 64,
                                         record=record, cancel=lambda: cancelled[0])
            operation = fixture.operation
            first = invoke(lambda: stages.call(("observe", 0), operation))
            assert first["api_outcome"] == "success"
            snapshot = stages.snapshot()
            assert snapshot[0]["state"] == "settled"
            assert len(snapshot[0]["requests"]) == 2
            assert all(row["receipt_sha256"] for row in snapshot[0]["requests"])
            assert {row["request_id"] for row in snapshot[0]["requests"]} == set(published)
            assert budget.used == len(fixture.calls) == 6
            entered = len(fixture.calls)
            again = invoke(lambda: stages.call(("observe", 0), operation))
            assert canonical_bytes(first) == canonical_bytes(again)
            assert len(fixture.calls) == entered and len(published) == 2
            with pytest.raises(ValueError, match="OPERATION_CHANGED"):
                stages.call(("observe", 0), session.operation("scene_info"))

            hidden[0], cancel_after_hidden[0] = True, True
            before_cancel = len(fixture.calls)
            with pytest.raises(NativeGarmentStageStopped, match="CANCELLED_AT_BOUNDARY") as stopped:
                invoke(lambda: stages.call(("observe", "cancel"), fixture.operation))
            assert type(stopped.value) is NativeGarmentStageStopped
            assert stopped.value.native_outcome_known_none is True
            assert stopped.value.native_outcome_unknown is False
            assert len(fixture.calls) == before_cancel + 5  # Hidden scene read only; no primary getter.
            assert budget.state == "ready" and budget.used == 11
            assert record["effect_state"] == "partial"
            cancelled_stage = stages.snapshot()[1]
            assert cancelled_stage["state"] == "failed" and len(cancelled_stage["requests"]) == 2
            assert cancelled_stage["requests"][0]["receipt_sha256"]
            refused = cancelled_stage["requests"][1]
            assert refused["publication_state"] == "rejected_before_publication"
            assert refused["receipt_sha256"] is None
            with bridge.database.connection() as db:
                refusal = db.execute("SELECT * FROM native_parent_budget_unpublished WHERE request_id=?",
                                     (refused["request_id"],)).fetchone()
                reservation = db.execute("SELECT pending_json FROM native_parent_budgets WHERE job_id=?",
                                         (parent,)).fetchone()
                assert reservation[0] is None
                assert db.execute("SELECT 1 FROM requests WHERE id=?", (refused["request_id"],)).fetchone() is None
            assert loads(bytes(refusal["refusal_json"]))["publication_state"] == "not_attempted"
            cancelled[0], cancel_after_hidden[0] = False, False
            with pytest.raises(NativeGarmentStageStopped, match="SETTLED_FAILURE") as no_retry:
                invoke(lambda: stages.call(("observe", "cancel"), fixture.operation))
            assert no_retry.value.native_outcome_known_none is True
            assert len(fixture.calls) == before_cancel + 5 and len(published) == 3

            fixture.state["withhold"] = True
            with pytest.raises(NativeGarmentStageStopped, match="OBSERVE_ONLY") as stopped:
                invoke(lambda: stages.call(("observe", 1), fixture.operation, timeout=.5))
            assert stopped.value.result["transport_state"] == "uncertain"
            assert stages.snapshot()[2]["state"] == "unknown"
            entered = len(fixture.calls)
            fixture.state["withhold"] = False
            fixture.release()  # Actual late signed plugin receipt.
            assert budget.reconcile()["state"] == "unknown"
            restored = NativeGarmentStages(session, job_id=parent, plan_sha256="c" * 64,
                                           record=record, cancel=lambda: False)
            with pytest.raises(NativeGarmentStageStopped, match="OBSERVE_ONLY"):
                invoke(lambda: restored.call(("observe", 1), fixture.operation, timeout=.5))
            assert len(fixture.calls) == entered and len(published) == 4
            assert restored.snapshot()[2]["requests"][0]["receipt_sha256"]
            with pytest.raises(ValueError, match="PARENT_CHANGED"):
                NativeGarmentStages(session, job_id=parent, plan_sha256="d" * 64,
                                    record=record, cancel=lambda: False)
