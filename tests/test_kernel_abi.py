"""Kernel ABI vs server integrity: a broker-only change never re-registers MD (LR16)."""
from marvd_mcp.shared.kernel_abi import (KERNEL_ABI_VERSION, broker_manifest, check_compatibility,
                                         kernel_manifest, plan_kernel_switch)

KERNEL_FILES = {"dispatch_v3.py": b"kernel-entry", "shared/fence.py": b"fence"}
ENTRY = "dispatch_v3.py"


def test_broker_only_change_keeps_the_kernel_registration():
    kernel = kernel_manifest(KERNEL_FILES, entry=ENTRY)
    before = broker_manifest({"server.py": b"v1", "broker/service.py": b"v1"})
    after = broker_manifest({"server.py": b"v2", "broker/service.py": b"v2"})
    assert before["tree_digest"] != after["tree_digest"]
    first = check_compatibility(kernel=kernel, broker=before,
                               installed_kernel_files=KERNEL_FILES)
    second = check_compatibility(kernel=kernel, broker=after,
                                 installed_kernel_files=KERNEL_FILES)
    assert first == second
    assert first["compatible"] is True and first["reason_codes"] == []
    assert first["server_change_requires_registration"] is False


def test_kernel_byte_or_abi_change_is_detected():
    kernel = kernel_manifest(KERNEL_FILES, entry=ENTRY)
    broker = broker_manifest({"server.py": b"v1"})
    drifted = {**KERNEL_FILES, "shared/fence.py": b"fence-v2"}
    assert check_compatibility(kernel=kernel, broker=broker,
                               installed_kernel_files=drifted)["reason_codes"] == \
        ["KERNEL_FILE_BYTES_CHANGED"]
    missing = {"dispatch_v3.py": b"kernel-entry"}
    assert "KERNEL_FILE_SET_CHANGED" in check_compatibility(
        kernel=kernel, broker=broker, installed_kernel_files=missing)["reason_codes"]
    other_abi = kernel_manifest(KERNEL_FILES, entry=ENTRY, abi_version=KERNEL_ABI_VERSION + 1)
    assert "KERNEL_ABI_VERSION_MISMATCH" in check_compatibility(
        kernel=other_abi, broker=broker)["reason_codes"]


def test_active_kernel_moves_only_at_an_idle_boundary():
    current = kernel_manifest(KERNEL_FILES, entry=ENTRY)
    candidate = kernel_manifest({**KERNEL_FILES, "shared/fence.py": b"fence-v2"}, entry=ENTRY)
    busy = plan_kernel_switch(current=current, candidate=candidate, idle=False,
                              registration_entry=ENTRY)
    assert busy["status"] == "refused" and busy["reason_code"] == "NATIVE_IN_PROGRESS"
    assert busy["registration_entry"] == ENTRY
    switched = plan_kernel_switch(current=current, candidate=candidate, idle=True,
                                  registration_entry=ENTRY)
    assert switched["status"] == "switch"
    assert switched["active_tree_digest"] == candidate["tree_digest"]
    renamed = kernel_manifest(KERNEL_FILES, entry="dispatch_v4.py") if False else \
        {**candidate, "entry": "dispatch_v4.py"}
    moved = plan_kernel_switch(current=current, candidate=renamed, idle=True,
                               registration_entry=ENTRY)
    assert moved["status"] == "refused" and moved["reason_code"] == "KERNEL_ENTRY_CHANGED"
    assert plan_kernel_switch(current=current, candidate={**candidate,
                                                          "abi_version": KERNEL_ABI_VERSION + 1},
                              idle=True, registration_entry=ENTRY)["reason_code"] == \
        "KERNEL_ABI_CHANGED"


def test_kernel_manifest_requires_the_fixed_entry():
    import pytest

    with pytest.raises(ValueError):
        kernel_manifest(KERNEL_FILES, entry="missing.py")
    with pytest.raises(ValueError):
        kernel_manifest(KERNEL_FILES, entry="")
