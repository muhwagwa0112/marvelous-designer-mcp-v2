from __future__ import annotations

from marvd_mcp.marshalling import audit_marshalling_contract


def test_every_documented_and_runtime_signature_has_a_marshalling_route():
    audit = audit_marshalling_contract()
    assert audit["official_unique_functions"] == 509
    assert audit["official_definition_count"] == 587
    assert audit["runtime_public_functions"] >= 596
    assert audit["dedicated_adapter_count"] == 3
    assert audit["conditional_in_process_count"] == 5
    assert audit["missing_runtime"] == []
    assert audit["missing_runtime_signatures"] == []
    assert audit["malformed_official_signatures"] == []
    assert audit["unclassified"] == []
    assert audit["contract_passed"] is True
