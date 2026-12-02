"""Validate the ordinary compiler's signed sewing source against installed feature records."""

from .shared import build_qualification as builds
from .shared.native_semantic_sewing import inventory_backend, relation_signatures
from .shared.seam_relations import EVIDENCE_ID


def sewing_export_method(contract):
    if type(contract) is not dict:
        return None
    if contract.get("evidence_id") == EVIDENCE_ID:
        return "ExportPatternJSON"
    unit = contract.get("unit_binding")
    if type(unit) is not dict:
        return None
    try:
        builds.validate_unit_binding(unit)
        identity = {key: unit[key] for key in ("executable_sha256", "md_build", "python_abi")}
        methods = relation_signatures(**identity)
        source = unit["build_qualification"]["source"]
        selected = inventory_backend(
            **identity,
            signatures={("pattern_api", name): docs for name, docs in methods.items()},
            source=source,
        )
    except (ValueError, KeyError, TypeError):
        return None
    if (
        selected["backend"] == "pattern_cpx_99_5"
        and contract.get("evidence_id") == selected["evidence_id"]
        and contract.get("relation_observation") == {**selected, "available": True}
    ):
        return "ExportPatternCPX"
    return None
