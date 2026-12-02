"""Cancellation must release only owners whose native work is conclusively settled."""

import pytest
from test_authoring_runtime import LocalAuthority


@pytest.mark.parametrize("phase", ["queued", "confirmed", "unsettled"])
def test_cancel_releases_idle_owner_only_without_unsettled_dispatch(tmp_path, monkeypatch, phase):
    authority = LocalAuthority(tmp_path, monkeypatch)
    prefix = []
    receipt = None
    if phase == "queued":
        authority.store.transition(authority.parent, "queued")
    else:
        prepared, _ = authority.published()
        if phase == "confirmed":
            settled = authority.settle(prepared)
            prefix = settled["dispatches"][-1]["settlement"]["confirmed_prefix"]
            receipt = settled["dispatches"][-1]["receipt"]
    result = authority.store.cancel(authority.parent)
    with authority.store.connect() as connection:
        owner = connection.execute(
            "SELECT * FROM authoring_owners WHERE grant_id='grant'"
        ).fetchone()
    assert result["cancel_requested"] is True
    if phase == "unsettled":
        assert result["state"] == "running" and owner["state"] == "idle"
    else:
        assert result["state"] == "cancelled" and owner["state"] == "released"
        assert result["result"]["confirmed_prefix"] == prefix
        assert result["result"]["effect_state"] == ("partial" if prefix else "none")
        if receipt:
            assert result["result"]["native_receipt"] == receipt
    assert authority.triggers == []
