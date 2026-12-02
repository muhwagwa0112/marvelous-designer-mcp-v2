import threading
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

from marvd_mcp.native_job_budget import _ledger_database
from marvd_mcp.state.db import StateDatabase


def test_budget_ledger_can_wait_for_kernel_without_changing_transport_timeout(tmp_path):
    transport = StateDatabase(tmp_path / "state.db", clock=time.time)
    session = SimpleNamespace(bridge=SimpleNamespace(database=transport))
    ledger = _ledger_database(session, seconds=1)
    assert transport.busy_timeout == 0
    assert ledger.busy_timeout == 1

    started = threading.Event()

    def update_ledger():
        started.set()
        with ledger.transaction() as db:
            db.execute("INSERT INTO sample VALUES (1)")

    with ThreadPoolExecutor(max_workers=1) as executor:
        with transport.transaction() as db:
            db.execute("CREATE TABLE sample (value INTEGER)")
            updated = executor.submit(update_ledger)
            assert started.wait(1)
        updated.result(timeout=2)
    with transport.connection() as db:
        assert db.execute("SELECT value FROM sample").fetchall()[0][0] == 1
