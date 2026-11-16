"""Fixed ImportExportOption observation; no scene edit or export is performed."""
from __future__ import annotations

import math

from .codec import digest
from .native_dto import public_data_fields
from . import native_call_budget as budget

WORKFLOW = "observe_export_options_readonly_v1"
CALL_LIMIT = 192
MAX_FIELDS = 128


def observe(kwargs, api_types, *, construct, field_get, scope_observer):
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
    return {"status": "ok", "changed": False, "effect_state": "none",
            "postcondition_state": "passed", "native_started": True,
            "success_scope": "raw_export_option_fields_readback",
            "contract": "raw_export_option_observation_v1", "document_scope": before,
            "descriptor_fields": list(fields), "observed_option_types": types,
            "defaults": defaults, "field_errors": errors,
            "descriptor_sha256": digest(list(fields)),
            "physical_calibration_verified": False}
