"""Confirmed native reads complete without being reported as mutations or garment quality."""

from test_authoring_runtime import LocalAuthority, response, signed

from marvd_mcp.broker import authoring


def test_completed_read_batch_keeps_effect_none_and_public_result_axes(tmp_path, monkeypatch):
    authority = LocalAuthority(tmp_path, monkeypatch)
    prepared, _ = authority.published()
    receipt = response(prepared.envelope, count=2, status="ok")
    receipt.update(changed=False, effect_state="none")
    receipt["result"].update(changed=False, effect_state="none")
    settled = authority.settle(prepared, signed(receipt))
    authoring._continue_or_finish(authority.job, settled, store=authority.store)
    result = authority.store.status(authority.parent)["result"]
    assert result["job_state"] == "completed" and result["native_started"] is True
    assert result["changed"] is False and result["effect_state"] == "none"
    summary = authority.store.public_status(authority.parent)["result_summary"]
    assert summary["execution_state"] == "completed"
    assert summary["quality_state"] == "not_evaluated" and summary["delivery_state"] == "unverified"
    assert summary["success_scope"] == "native_calls_returned"
