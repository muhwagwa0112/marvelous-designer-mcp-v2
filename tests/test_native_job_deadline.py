"""Accepted native time budget persists across signed SDK requests and re-entry."""

import time
import uuid

import pytest
from test_native_job_budget import make_native_budget_session

from marvd_mcp.native_job_budget import NativeJobBudget, NativeJobBudgetUncertain, _deadline_iso
from marvd_mcp.shared.codec import loads
from marvd_mcp.shared.protocol import timestamp


def test_signed_deadline_rounds_down_between_wire_microseconds():
    expiry = 1796212444.7212136
    assert _deadline_iso(expiry) == "2026-12-02T11:54:04.721213+00:00"
    assert timestamp(_deadline_iso(expiry)) <= expiry


def test_signed_native_parent_deadline_cannot_reset_or_hide_unknown(tmp_path, monkeypatch):
    fixture = make_native_budget_session(tmp_path, monkeypatch)
    session, bridge, invoke = fixture.session, fixture.bridge, fixture.invoke
    offset, preflight_timeouts = [0.0], []
    monkeypatch.setattr("marvd_mcp.native_job_budget._wall_time", lambda: time.time() + offset[0])
    monkeypatch.setattr(
        "marvd_mcp.native_job_budget._monotonic", lambda: time.monotonic() + offset[0]
    )
    monkeypatch.setattr(
        session, "_require_background_pump", lambda timeout: preflight_timeouts.append(timeout)
    )

    def ledger(parent):
        with bridge.database.connection() as db:
            deadline = dict(
                db.execute(
                    "SELECT * FROM native_parent_budget_deadlines WHERE job_id=?", (parent,)
                ).fetchone()
            )
            row = dict(
                db.execute(
                    "SELECT * FROM native_parent_budgets WHERE job_id=?", (parent,)
                ).fetchone()
            )
        return deadline, row

    parent = str(uuid.uuid4())
    with bridge.job({"job_id": parent}):
        with session.native_job_budget(parent, 20, seconds=10) as budget:
            initial, _ = ledger(parent)
            assert budget.seconds == 10 and 0 < budget.remaining_seconds <= 10
            anchor = budget.deadline_monotonic
            result = invoke(lambda: session.call(fixture.operation, timeout=120))
            assert result["api_outcome"] == "success" and len(fixture.calls) == 1
            assert 0 < preflight_timeouts[0] <= 10
            request = session._native_budget_observer().authenticated_request(result["request_id"])
            assert timestamp(request["deadline_at"]) <= initial["expires_at"]
            offset[0] = 3
            assert 0 < budget.remaining_seconds <= 7
            assert budget.deadline_monotonic == anchor
            with pytest.raises(ValueError, match="IMMUTABLE_SCOPE_CHANGED"):
                NativeJobBudget.require_active(session, job_id=parent, limit=20, seconds=11)
        with session.native_job_budget(parent, 20, seconds=10) as budget:
            assert ledger(parent)[0] == initial
            assert 0 < budget.remaining_seconds <= 7  # Re-entry grants no new ten seconds.
            offset[0] = 20
            entered = len(fixture.calls)
            with pytest.raises(ValueError, match="TIME_BUDGET_EXHAUSTED"):
                invoke(lambda: session.call(fixture.operation))
            assert len(fixture.calls) == entered
            _, row = ledger(parent)
            assert row["state"] == "ready" and row["pending_json"] is None and row["sequence"] == 1
        with session.native_job_budget(parent, 20, seconds=10) as expired:
            assert expired.remaining_seconds == 0
        with (
            pytest.raises(ValueError, match='IMMUTABLE_SCOPE_CHANGED'),
            session.native_job_budget(parent, 20, seconds=11),
        ):
            pass
        with (
            pytest.raises(ValueError, match='IMMUTABLE_SCOPE_CHANGED'),
            session.native_job_budget(parent, 21, seconds=10),
        ):
            pass

    # A preflight consumes the remaining wall time before request reservation.
    offset[0] = 0
    second = str(uuid.uuid4())

    def expires_during_preflight(timeout):
        offset[0] = 20

    monkeypatch.setattr(session, "_require_background_pump", expires_during_preflight)
    with bridge.job({"job_id": second}), session.native_job_budget(second, 20, seconds=10):
        entered = len(fixture.calls)
        with pytest.raises(ValueError, match="TIME_BUDGET_EXHAUSTED"):
            invoke(lambda: session.call(fixture.operation))
        _, row = ledger(second)
        assert len(fixture.calls) == entered
        assert row["state"] == "ready" and row["pending_json"] is None and row["sequence"] == 0

    # Expiry never rewrites an actual lost-response dispatch as a known refusal.
    offset[0] = 0
    monkeypatch.setattr(session, "_require_background_pump", lambda timeout: None)
    third = str(uuid.uuid4())
    with (
        bridge.job({'job_id': third}),
        session.native_job_budget(third, 20, seconds=10) as budget,
    ):
        fixture.state["withhold"] = True
        uncertain = invoke(lambda: session.call(fixture.operation, timeout=0.5))
        assert uncertain["transport_state"] == "uncertain"
        offset[0] = 20
        entered = len(fixture.calls)
        with pytest.raises(NativeJobBudgetUncertain):
            budget.require_time()
        with pytest.raises(NativeJobBudgetUncertain):
            invoke(lambda: session.call(fixture.operation))
        assert len(fixture.calls) == entered
        _, row = ledger(third)
        assert row["state"] == "unknown" and loads(bytes(row["pending_json"]))
