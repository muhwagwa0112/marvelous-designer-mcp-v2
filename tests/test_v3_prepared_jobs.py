import time
from uuid import uuid4

from marvd_mcp.bootstrap import create_offline_runtime
from marvd_mcp.server import create_server
from marvd_mcp.shared.protocol import InstanceIdentity
from marvd_mcp.state import PreparedActionStore, StateDatabase


def test_job_tools_observe_and_cancel_without_live_selection_or_replay(tmp_path):
    db = StateDatabase(tmp_path / "state-v3.sqlite3", clock=time.time)
    store = PreparedActionStore(db)
    action = store.prepare_action(
        instance=InstanceIdentity(1234, "2026-09-21T00:00:00+00:00", "a" * 64, str(uuid4())),
        document_id="synthetic",
        session_id=str(uuid4()),
        transaction_id=str(uuid4()),
        operation={
            "kind": "workflow",
            "capability_id": "workflow.synthetic",
            "module": None,
            "function": None,
            "workflow": "synthetic",
            "args": [],
            "kwargs": {},
        },
        outputs=[],
        destination=None,
        plan_sha256="b" * 64,
        config_sha256="c" * 64,
        contract_sha256="d" * 64,
    )

    class NoLiveBridge:
        def __getattr__(self, name):
            raise AssertionError("Observation must not touch a live bridge")

    context = create_offline_runtime(tmp_path)
    context.bridge = NoLiveBridge()
    server = create_server(context)
    try:
        before = server.marvd_exports.md_job_get(action.job_id)
        after = server.marvd_exports.md_job_cancel(action.job_id)
        assert before["callback_id"] == after["callback_id"] == action.callback_id
        assert after["observation_cancelled"] is True
        assert after["external_request_cancelled"] is False
        assert after["replay_allowed"] is False
        assert store.get(action.id).state == "prepared"
        with db.connection() as connection:
            assert connection.execute("SELECT COUNT(*) FROM requests").fetchone()[0] == 0
    finally:
        server.close()
