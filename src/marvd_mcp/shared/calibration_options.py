"""Fixed ImportExportOption observation; no scene edit or export is performed."""

from __future__ import annotations

import math

from . import native_call_budget as budget
from .codec import digest
from .native_dto import public_data_fields

WORKFLOW = "observe_export_options_readonly_v1"
CALL_LIMIT = 192
MAX_FIELDS = 128
AUTHENTICATION_FIELD = "m_AuthenticationKeyForAPI"


def obj_return_contract(native):
    """Read binding metadata without calling the exporter or constructing a DTO."""
    from .api_returns import resolve_return_contract, return_contract_available

    signature = getattr(native, "__doc__", "") or ""
    rule = resolve_return_contract("export_api", "ExportOBJW", signature)
    return {
        "module": "export_api",
        "function": "ExportOBJW",
        "callable": callable(native),
        "signature_text": signature,
        "rule": rule,
        "available": callable(native)
        and return_contract_available("export_api", "ExportOBJW", rule),
    }


def require_obj_return_contract(observation):
    """Require the authenticated observed signature before issuing a new lease."""
    from .api_returns import resolve_return_contract, return_contract_available

    value = observation.get("export_return_contract")
    if (
        type(value) is not dict
        or set(value) != {"module", "function", "callable", "signature_text", "rule", "available"}
        or value.get("module") != "export_api"
        or value.get("function") != "ExportOBJW"
        or value.get("callable") is not True
        or type(value.get("signature_text")) is not str
    ):
        raise ValueError("CALIBRATION_EXPORT_RETURN_OBSERVATION_REQUIRED")
    rule = resolve_return_contract("export_api", "ExportOBJW", value["signature_text"])
    if (
        rule != "ArtifactSet"
        or value["rule"] != rule
        or value["available"] is not True
        or not return_contract_available("export_api", "ExportOBJW", rule)
    ):
        raise ValueError("CALIBRATION_EXPORT_RETURN_CONTRACT_UNAVAILABLE")


def observe(kwargs, api_types, *, construct, field_get, scope_observer, export_function=None):
    if type(kwargs) is not dict or kwargs != {budget.ARGUMENT: CALL_LIMIT}:
        raise ValueError("EXPORT_OPTION_OBSERVATION_ARGUMENTS_INVALID")
    cls = getattr(api_types, "ImportExportOption", None)
    if not isinstance(cls, type):
        raise ValueError("EXPORT_OPTION_CLASS_UNAVAILABLE")
    fields = public_data_fields(cls)
    if not fields or len(fields) > MAX_FIELDS:
        raise ValueError("EXPORT_OPTION_DESCRIPTOR_LIMIT")
    before = scope_observer()
    value = construct()
    if type(value) is not cls:
        raise ValueError("EXPORT_OPTION_CONSTRUCTOR_TYPE_CHANGED")
    defaults, types, errors = {}, {}, {}
    for name in fields:
        if name == AUTHENTICATION_FIELD:
            # Its descriptor is public schema; its value is not calibration data.
            continue
        try:
            item = field_get(value, name)
        except Exception as error:
            # Retain the actual failure, never turn an unread getter into a type.
            errors[name] = type(error).__name__
            continue
        types[name] = type(item).__name__
        if type(item) in (bool, int, float, str) and (
            type(item) is not float or math.isfinite(item)
        ):
            defaults[name] = item
    after = scope_observer()
    if before != after:
        raise ValueError("EXPORT_OPTION_DOCUMENT_SCOPE_CHANGED")
    return {
        "status": "ok",
        "changed": False,
        "effect_state": "none",
        "postcondition_state": "passed",
        "native_started": True,
        "success_scope": "raw_export_option_fields_readback",
        "contract": "raw_export_option_observation_v1",
        "document_scope": before,
        "descriptor_fields": list(fields),
        "observed_option_types": types,
        "defaults": defaults,
        "field_errors": errors,
        "export_return_contract": obj_return_contract(export_function),
        "descriptor_sha256": digest(list(fields)),
        "physical_calibration_verified": False,
    }
