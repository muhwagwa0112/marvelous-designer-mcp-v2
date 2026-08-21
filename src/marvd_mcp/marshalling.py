from __future__ import annotations

import re
from typing import Any

from .atomic import read_json
from .config import OFFICIAL_MANIFEST_PATH, RUNTIME_MANIFEST_PATH
from .manifest import SPECIAL_SUPPORT


def audit_marshalling_contract() -> dict[str, Any]:
    official = read_json(OFFICIAL_MANIFEST_PATH, {}) or {}
    runtime = read_json(RUNTIME_MANIFEST_PATH, {}) or {}
    option_types = {item["name"] for item in runtime.get("option_types", [])}
    runtime_functions: dict[str, dict[str, Any]] = {}
    for module, details in runtime.get("modules", {}).items():
        for function in details.get("functions", []):
            runtime_functions[f"api.{module}.{function['name']}"] = function

    official_ids = []
    official_definition_count = 0
    malformed_official_signatures = []
    for module, details in official.get("modules", {}).items():
        for function in details.get("functions", []):
            cap_id = f"api.{module}.{function['name']}"
            official_ids.append(cap_id)
            signatures = list(function.get("signatures", []))
            official_definition_count += len(signatures)
            for signature in signatures:
                if (
                    not re.match(rf"^{re.escape(function['name'])}\s*\(", signature)
                    or ")" not in signature
                ):
                    malformed_official_signatures.append(
                        {"capability_id": cap_id, "signature": signature}
                    )

    missing_runtime = sorted(set(official_ids) - set(runtime_functions))
    generic = []
    adapted = []
    conditional = []
    missing_runtime_signatures = []
    for cap_id, function in sorted(runtime_functions.items()):
        signatures = list(function.get("signatures", []))
        if not signatures:
            missing_runtime_signatures.append(cap_id)
            continue
        if cap_id in SPECIAL_SUPPORT:
            special = SPECIAL_SUPPORT[cap_id]
            if special.get("adapter"):
                adapted.append(cap_id)
            else:
                conditional.append(cap_id)
        else:
            generic.append(cap_id)

    return {
        "official_unique_functions": len(set(official_ids)),
        "official_definition_count": official_definition_count,
        "runtime_public_functions": len(runtime_functions),
        "runtime_signature_count": sum(
            len(function.get("signatures", [])) for function in runtime_functions.values()
        ),
        "runtime_option_types": len(option_types),
        "generic_json_adapter_count": len(generic),
        "dedicated_adapter_count": len(adapted),
        "dedicated_adapters": adapted,
        "conditional_in_process_count": len(conditional),
        "conditional_in_process": conditional,
        "missing_runtime": missing_runtime,
        "missing_runtime_signatures": missing_runtime_signatures,
        "malformed_official_signatures": malformed_official_signatures,
        "unclassified": sorted(
            set(runtime_functions) - set(generic) - set(adapted) - set(conditional)
        ),
        "contract_passed": not missing_runtime
        and not missing_runtime_signatures
        and not malformed_official_signatures
        and not (set(runtime_functions) - set(generic) - set(adapted) - set(conditional)),
    }
