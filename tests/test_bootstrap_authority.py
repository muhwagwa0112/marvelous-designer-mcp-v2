"""Bounded bootstrap: separate states, finite retries, fingerprints that names cannot reset."""
import pytest

from marvd_mcp.broker import JobStore
from marvd_mcp.broker.bootstrap_state import BootstrapAuthority, classify, fingerprint

DIGESTS = {"broker_digest": "a" * 64, "kernel_digest": "b" * 64, "contract_digest": "c" * 64}


def attempt(**overrides):
    base = {"md_build": "2026.1.149.58486", "phase": "bootstrap", "error_code": None,
            "fixture": "fixture-1", **DIGESTS}
    base.update(overrides)
    return fingerprint(**base)


def test_unchanged_fingerprint_stops_after_the_budget(tmp_path):
    authority = BootstrapAuthority(JobStore(tmp_path), max_attempts=2)
    fp = attempt()
    assert authority.plan("md-16860", fp)["action"] == "trigger"
    first = authority.record("md-16860", fp, {"reason_code": "UI_WORKER_TIMEOUT",
                                              "delivered": True})
    assert first["state"] == "delivery_uncertain" and first["action"] == "trigger"
    second = authority.record("md-16860", fp, {"reason_code": "UI_WORKER_TIMEOUT",
                                               "delivered": True})
    assert second["state"] == "retry_exhausted" and second["action"] == "stop"
    assert second["attempts"] == 2
    # Repeated planning never re-opens the budget.
    assert authority.plan("md-16860", fp)["action"] == "stop"


def test_condition_change_opens_a_new_budget_but_names_do_not(tmp_path):
    authority = BootstrapAuthority(JobStore(tmp_path), max_attempts=1)
    fp = attempt()
    assert authority.record("md-1", fp, {"reason_code": "UI_WORKER_TIMEOUT"})["action"] == \
        "stop"
    # A different contract digest is a real condition change and gets its own fingerprint.
    changed = attempt(contract_digest="d" * 64)
    assert changed != fp
    assert authority.plan("md-1", changed)["action"] == "trigger"
    assert authority.plan("md-1", fp)["action"] == "stop"


def test_user_input_and_signature_failures_never_auto_retry(tmp_path):
    authority = BootstrapAuthority(JobStore(tmp_path), max_attempts=5)
    waiting = authority.record("md-2", attempt(error_code="USER_INPUT_REQUIRED"),
                               {"reason_code": "USER_INPUT_REQUIRED"})
    assert waiting["state"] == "user_input" and waiting["action"] == "wait_user"
    invalid = authority.record("md-2", attempt(error_code="SIGNATURE_INVALID"),
                               {"reason_code": "SIGNATURE_INVALID"})
    assert invalid["state"] == "signature_invalid" and invalid["action"] == "stop"


def test_alternating_reason_codes_cannot_buy_unlimited_attempts(tmp_path):
    authority = BootstrapAuthority(JobStore(tmp_path), max_attempts=2,
                                   max_attempts_per_instance=3)
    for index, code in enumerate(["UI_WORKER_TIMEOUT", "UI_FOCUS_MISMATCH",
                                  "INTENT_STILL_LIVE", "UI_WORKER_TIMEOUT"]):
        plan = authority.plan("md-4", attempt(error_code=code))
        assert plan["action"] == ("stop" if index >= 3 else "trigger"), plan
        authority.record("md-4", attempt(error_code=code), {"reason_code": code})
    final = authority.plan("md-4", attempt(error_code="UI_WORKER_TIMEOUT"))
    assert final["action"] == "stop" and final["total_attempts"] >= 3


def test_verified_receipt_is_ready_and_terminal(tmp_path):
    authority = BootstrapAuthority(JobStore(tmp_path), max_attempts=2)
    fp = attempt()
    ready = authority.record("md-3", fp, {"receipt_verified": True})
    assert ready["state"] == "ready" and ready["action"] == "none"
    assert authority.state("md-3")[0]["state"] == "ready"
    assert authority.summary() == {"ready": 1}


def test_classify_separates_the_reason_codes():
    assert classify({"receipt_verified": True}) == "ready"
    assert classify({"reason_code": "SIGNATURE_INVALID"}) == "signature_invalid"
    assert classify({"reason_code": "LICENSE_REQUIRED"}) == "user_input"
    assert classify({"reason_code": "UI_FOCUS_MISMATCH"}) == "delivery_uncertain"
    assert classify({"reason_code": "INTENT_STILL_LIVE"}) == "pending"
    assert classify({"delivered": True}) == "delivery_uncertain"
    with pytest.raises(ValueError):
        BootstrapAuthority(store=object(), max_attempts=0)  # type: ignore[arg-type]
