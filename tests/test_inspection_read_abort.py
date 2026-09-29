"""Real signed queue/store inspection histories; simulated OS closure, never live MD."""

import json

import pytest
import test_no_recorded_work_abort
from test_startup_read_abort import _replace_operation

from scripts import native_driver_inspection_abort as inspection
from scripts import native_driver_startup_read_abort as startup
from scripts import native_driver_teardown as cleanup

# Shared pytest fixtures, registered in this module under their own names.
owned = test_no_recorded_work_abort.owned

pytestmark = pytest.mark.parametrize(
    "owned", [{"startup": True, "inspection": True}], indirect=True
)


def close(o):
    return inspection.abort_inspection_only(
        run_root=o.root, run_id=o.run_id, dispatcher=o.h.client, ownership=o.h.ownership
    )


def rollback(o):
    return inspection.rollback_aborted_inspection_only(
        run_root=o.root,
        run_id=o.run_id,
        dispatcher=o.h.client,
        ownership=o.h.ownership,
        private_root=o.private,
        settings_path=o.settings,
    )


@pytest.mark.parametrize("broker_alive", [False, True])
def test_twelve_signed_inspections_close_and_rollback_preserving_unknown_job(owned, broker_alive):
    h = owned.h
    owned.states["broker_alive"] = broker_alive
    jobs = [h.store.status(jid) for jid in (h.job_id, h.fixture_job)]
    owner = h.ownership.state(owned.instance.key)
    raws = {p: p.read_bytes() for p in h.paths.receipts.glob("*.v4.json")}
    assert (
        len(raws) == 12 and jobs[1]["state"] == "unknown" and owner["document_trust"] == "unknown"
    )
    with pytest.raises(ValueError):
        cleanup.settled_scope(owned.instance, h.database.path, h.store.path)
    with pytest.raises(ValueError):
        cleanup._abort_no_recorded_work(h.client, h.ownership)
    assert (
        startup.abort_readonly_startup(
            run_root=owned.root, run_id=owned.run_id, dispatcher=h.client, ownership=h.ownership
        )["status"]
        == "residual"
    )
    assert not owned.calls
    result = close(owned)
    assert result["status"] == "aborted_inspection_only", result
    assert len(result["proof"]["receipts"]) == 12
    assert owned.calls == (["bound_broker_shutdown"] if broker_alive else []) + ["normal_WM_CLOSE"]
    restored = rollback(owned)
    assert restored["status"] == "rolled_back", restored
    assert [h.store.status(jid) for jid in (h.job_id, h.fixture_job)] == jobs
    assert h.ownership.state(owned.instance.key) == owner
    assert {p: p.read_bytes() for p in raws} == raws
    assert all(not guard.held for guard in owned.guards)


@pytest.mark.parametrize(
    "bad",
    [
        "write",
        "extra_api",
        "negative",
        "bool",
        "overflow",
        "string",
        "unknown",
        "unsigned",
        "async",
        "artifact",
        "wrong_contract",
        "pending",
        "foreign_job",
    ],
)
def test_inspection_refuses_unapproved_or_uncertain_history(owned, bad):
    h = owned.h
    rid = list(h.results)[-1]
    op = json.loads(bytes(h.execution.command(rid)["raw_bytes"]))["operation"]
    if bad in {"write", "extra_api", "negative", "bool", "overflow", "string", "wrong_contract"}:
        if bad in {"write", "extra_api"}:
            name = "SetFabricNameW" if bad == "write" else "GetFabricCount"
            op.update(function=name, capability_id="api.fabric_api." + name)
        elif bad != "wrong_contract":
            op["args"] = [
                {"negative": -1, "bool": True, "overflow": 2147483648, "string": "0"}[bad]
            ]
        _replace_operation(owned, rid, op, contract="f" * 64 if bad == "wrong_contract" else None)
    elif bad == "pending":
        h.store.submit("qualification.fixture", {})
    elif bad == "foreign_job":
        with h.store.connect() as db:
            db.execute("UPDATE jobs SET kind='domain.write' WHERE id=?", (h.fixture_job,))
    else:

        def change(r):
            if bad == "unknown":
                r["effect_state"] = r["operation_result"]["effect_state"] = "unknown"
            elif bad == "unsigned":
                r["signature"] = "0" * 64
            elif bad == "async":
                r["return_kind"] = "starts_async_job"
            else:
                r["artifacts"] = r["operation_result"]["artifacts"] = [{"path": "write.zprj"}]

        h.mutate_receipt(rid, change, resign=bad != "unsigned")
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


def test_inspection_rollback_rechecks_history_after_exit(owned):
    assert close(owned)["status"] == "aborted_inspection_only"
    before = owned.settings.read_bytes()
    owned.h.store.submit("qualification.fixture", {})
    assert rollback(owned)["status"] == "residual"
    assert owned.settings.read_bytes() == before
