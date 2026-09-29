"""Authenticated two-job inspection epoch chains; only isolated fixture databases."""

import json
from uuid import uuid4

import pytest
import test_no_recorded_work_abort
from test_inspection_read_abort import close, rollback
from test_startup_read_abort import _replace_operation

from marvd_mcp.shared.codec import canonical_bytes
from marvd_mcp.shared.command_v4 import command_sha256
from marvd_mcp.shared.protocol import signed
from scripts import native_driver_teardown as cleanup

# Shared pytest fixtures, registered in this module under their own names.
owned = test_no_recorded_work_abort.owned

pytestmark = pytest.mark.parametrize(
    "owned", [{"startup": True, "inspection": True, "epoch_chain": True}], indirect=True
)


def test_two_authenticated_publishers_close_and_rollback_preserve_history(owned):
    h = owned.h
    owned.states["broker_alive"] = False
    before = (
        [h.store.status(jid) for jid in (h.job_id, h.fixture_job)],
        h.ownership.state(owned.instance.key),
    )
    raw = {p: p.read_bytes() for p in h.paths.receipts.glob("*.v4.json")}
    with pytest.raises(ValueError):
        cleanup._abort_no_recorded_work(h.client, h.ownership)
    result = close(owned)
    assert result["status"] == "aborted_inspection_only", result
    chain = result["proof"]["authenticated_job_chain"]
    assert [r["epoch"] for r in chain] == [1, 2]
    assert [r["command_count"] for r in chain] == [4, 8]
    assert len({r["publisher_id"] for r in chain}) == len({r["session_id"] for r in chain}) == 2
    assert rollback(owned)["status"] == "rolled_back"
    assert (
        [h.store.status(jid) for jid in (h.job_id, h.fixture_job)],
        h.ownership.state(owned.instance.key),
    ) == before
    assert {p: p.read_bytes() for p in raw} == raw
    assert owned.calls == ["normal_WM_CLOSE"]


@pytest.mark.parametrize(
    "bad", ["forged", "mixed_session", "write", "unsettled", "epoch_claim", "overlap"]
)
def test_chain_rejects_forged_mixed_write_unsettled_or_unproven_transition(owned, bad):
    h = owned.h
    owned.states["broker_alive"] = False
    rid = list(h.results)[0 if bad == "forged" else -1]
    if bad == "forged":
        h.mutate_receipt(rid, lambda r: r.update(signature="0" * 64), resign=False)
    elif bad in {"mixed_session", "write"}:
        command = json.loads(bytes(h.execution.command(rid)["raw_bytes"]))
        if bad == "write":
            op = {
                **command["operation"],
                "capability_id": "api.fabric_api.SetFabricNameW",
                "function": "SetFabricNameW",
            }
            _replace_operation(owned, rid, op)
        else:
            command["session_id"] = str(uuid4())
            command = signed(command, owned.secret)
            digest = command_sha256(command)
            raw = canonical_bytes(command)
            h.paths.file("commands", rid).write_bytes(raw)
            with h.database.transaction() as db:
                db.execute(
                    "UPDATE commands_v4 SET raw_bytes=?,command_sha256=? WHERE request_id=?",
                    (raw, digest, rid),
                )
                db.execute(
                    "UPDATE permits_v4 SET command_sha256=? WHERE request_id=?", (digest, rid)
                )
                db.execute(
                    "UPDATE receipts_v4 SET command_sha256=? WHERE request_id=?", (digest, rid)
                )
            h.mutate_receipt(rid, lambda r: r.update(command_sha256=digest))
    elif bad == "unsettled":
        with h.database.transaction() as db:
            db.execute("UPDATE commands_v4 SET state='unknown' WHERE request_id=?", (rid,))
    else:
        with h.store.connect() as db:
            if bad == "epoch_claim":
                db.execute(
                    "UPDATE ownership_events SET detail_json=? "
                    "WHERE kind='leadership_claimed' AND seq=(SELECT MAX(seq) "
                    "FROM ownership_events WHERE kind='leadership_claimed')",
                    (json.dumps({"broker_instance_id": h.broker_id, "epoch": 3}),),
                )
            else:
                db.execute("UPDATE jobs SET updated_at=updated_at+3600 WHERE id=?", (h.job_id,))
    before = (
        h.store.status(h.fixture_job),
        h.ownership.state(owned.instance.key),
        owned.settings.read_bytes(),
    )
    result = close(owned)
    assert result["status"] == "residual", result
    assert not owned.calls and owned.states["md_alive"]
    assert (
        h.store.status(h.fixture_job),
        h.ownership.state(owned.instance.key),
        owned.settings.read_bytes(),
    ) == before


def test_new_history_does_not_adopt_unrecorded_current_service(owned, monkeypatch):
    from marvd_mcp.broker.client import BrokerClient

    current = {
        **owned.service,
        "pid": 9999,
        "epoch": 2,
        "instance_id": str(uuid4()),
        "nonce": "new",
    }
    monkeypatch.setattr(BrokerClient, "live", lambda self, **kw: current)
    monkeypatch.setattr(BrokerClient, "descriptor", lambda self: current)
    result = close(owned)
    assert result["status"] == "residual" and result["reason_code"] == "BROKER_NOT_OWNED_BY_RUN", (
        result
    )
    assert not owned.calls


def test_rollback_reauthenticates_earlier_epoch(owned):
    owned.states["broker_alive"] = False
    assert close(owned)["status"] == "aborted_inspection_only"
    owned.h.mutate_receipt(
        next(iter(owned.h.results)), lambda r: r.update(signature="0" * 64), resign=False
    )
    before = owned.settings.read_bytes()
    assert rollback(owned)["status"] == "residual"
    assert owned.settings.read_bytes() == before
