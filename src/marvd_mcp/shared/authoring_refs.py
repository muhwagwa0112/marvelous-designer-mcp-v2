"""Immutable, prior-stage JSON references for ordinary authoring (stdlib only).

The caller supplies the plan, but only the broker's settled journal can supply
reference values. Native admission repeats resolution against that same journal.
"""

from __future__ import annotations

import re
from uuid import UUID

from .codec import canonical_bytes, loads

REFERENCE_CONTRACT = "prior_stage_json_v1"


def require_runtime_refs(plan, observation):
    """Negotiate before the first stage, so old dispatchers cannot create a prefix."""
    if "stage_ids" in plan and observation.get("stage_reference_contract") != REFERENCE_CONTRACT:
        raise ValueError("AUTHORING_STAGE_REFERENCE_CONTRACT_UNAVAILABLE")
    from .native_call_budget import ADMISSION_CONTRACT, CONTROL_CONTRACT, require_admission_plan

    if plan.get("native_call_admission_contract") is not None:
        require_admission_plan(plan)
        if observation.get("native_call_budget_control_contract") != CONTROL_CONTRACT:
            raise ValueError("AUTHORING_NATIVE_BUDGET_CONTROL_CONTRACT_UNAVAILABLE")
        if observation.get("native_call_budget_admission_contract") != ADMISSION_CONTRACT:
            raise ValueError("AUTHORING_NATIVE_BUDGET_ADMISSION_CONTRACT_UNAVAILABLE")


def _copy(value):
    return loads(canonical_bytes(value))


def operation_units(operation):
    """Number of journal units; slicing controls are never dynamic references."""
    if type(operation) is not dict:
        raise ValueError("AUTHORING_OPERATION_SCHEMA_INVALID")
    kwargs = operation.get("kwargs", {})
    if type(kwargs) is not dict:
        raise ValueError("AUTHORING_OPERATION_SCHEMA_INVALID")
    if operation.get("workflow") == "api_batch":
        calls = kwargs.get("calls")
        count = len(calls) if type(calls) is list else None
    elif operation.get("workflow") == "simulate_for":
        count = kwargs.get("steps")
    else:
        count = 1
    if type(count) is not int or count <= 0:
        raise ValueError("AUTHORING_PLAN_UNITS_INVALID")
    return count


def _refs(value):
    if type(value) is dict:
        if "$stage_ref" in value:
            ref = value["$stage_ref"]
            if (
                set(value) != {"$stage_ref"}
                or type(ref) is not dict
                or set(ref) != {"stage_id", "path"}
                or type(ref["stage_id"]) is not str
                or not ref["stage_id"]
                or type(ref["path"]) is not list
                or any(
                    type(part) is not str and not (type(part) is int and part >= 0)
                    for part in ref["path"]
                )
            ):
                raise ValueError("AUTHORING_STAGE_REF_SCHEMA_INVALID")
            yield ref
        else:
            for item in value.values():
                yield from _refs(item)
    elif type(value) is list:
        for item in value:
            yield from _refs(item)


def _budget_refs(value):
    from .native_call_budget import CONTROL_REF

    if type(value) is dict:
        if CONTROL_REF in value:
            ref = value[CONTROL_REF]
            if (
                set(value) != {CONTROL_REF}
                or type(ref) is not dict
                or set(ref) != {"stage_id", "field"}
                or type(ref.get("stage_id")) is not str
                or not ref["stage_id"]
                or ref.get("field") != "remaining"
            ):
                raise ValueError("AUTHORING_NATIVE_BUDGET_REF_SCHEMA_INVALID")
            yield ref
        else:
            for item in value.values():
                yield from _budget_refs(item)
    elif type(value) is list:
        for item in value:
            yield from _budget_refs(item)


def _has_refs(value):
    return any(True for _ in _refs(value)) or any(True for _ in _budget_refs(value))


def _unsafe_dynamic_operation(operation):
    # A result cannot select a new file or replace a scene. Such destinations
    # and replacement payloads must be present in the immutable approved plan.
    if operation.get("module") in {"import_api", "export_api"}:
        return True
    from .pattern_exchange import is_scene_replacing_pattern_api

    if is_scene_replacing_pattern_api(operation.get("module"), operation.get("function")):
        return True
    name = operation.get("workflow") or operation.get("function") or ""
    words = {word.lower() for word in re.findall(r"[A-Z]+(?=[A-Z][a-z]|\b)|[A-Z]?[a-z]+|\d+", name)}
    return bool(
        words & {"import", "export", "save", "open", "checkpoint", "load"}
        or name in {"new_project", "new_scene", "replace_scene", "execute_python", "raw"}
    )


def _operation_refs(operation):
    if (
        type(operation) is not dict
        or not {"kind", "capability_id"} <= set(operation)
        or set(operation)
        - {"kind", "capability_id", "module", "function", "args", "kwargs", "workflow"}
        or type(operation["kind"]) is not str
        or operation["kind"] not in {"api", "workflow", "probe"}
        or type(operation["capability_id"]) is not str
        or any(
            operation.get(key) is not None and type(operation[key]) is not str
            for key in ("module", "function", "workflow")
        )
        or type(operation.get("args", [])) is not list
        or type(operation.get("kwargs", {})) is not dict
    ):
        raise ValueError("AUTHORING_OPERATION_SCHEMA_INVALID")
    metadata = {key: value for key, value in operation.items() if key not in {"args", "kwargs"}}
    if _has_refs(metadata):
        raise ValueError("AUTHORING_STAGE_REF_LOCATION_INVALID")
    refs = list(_refs(operation.get("args", []))) + list(_refs(operation.get("kwargs", {})))
    from .native_call_budget import ARGUMENT, CONTROL_REF

    kwargs = operation.get("kwargs", {})
    noncontrol = [
        operation.get("args", []),
        {key: value for key, value in kwargs.items() if key != ARGUMENT},
    ]
    if any(True for _ in _budget_refs(noncontrol)):
        raise ValueError("AUTHORING_NATIVE_BUDGET_REF_LOCATION_INVALID")
    control_refs = list(_budget_refs(kwargs.get(ARGUMENT)))
    if control_refs and (
        len(control_refs) != 1 or kwargs[ARGUMENT] != {CONTROL_REF: control_refs[0]}
    ):
        raise ValueError("AUTHORING_NATIVE_BUDGET_REF_LOCATION_INVALID")
    old_control = list(_refs(kwargs.get(ARGUMENT)))
    if old_control and (
        len(old_control) != 1
        or old_control[0]["path"] != ["native_call_budget", "remaining"]
        or kwargs[ARGUMENT] != {"$stage_ref": old_control[0]}
    ):
        raise ValueError("AUTHORING_NATIVE_BUDGET_REF_LOCATION_INVALID")
    if _has_refs(noncontrol) and _unsafe_dynamic_operation(operation):
        raise ValueError("AUTHORING_STAGE_REF_DESTINATION_FORBIDDEN")
    refs.extend({"stage_id": ref["stage_id"], "path": []} for ref in control_refs)
    if operation.get("workflow") == "api_batch":
        kwargs = operation["kwargs"]
        if _has_refs(operation.get("args", [])) or _has_refs(
            {k: v for k, v in kwargs.items() if k != "calls"}
        ):
            raise ValueError("AUTHORING_STAGE_REF_LOCATION_INVALID")
        for call in kwargs["calls"]:
            if (
                type(call) is not dict
                or type(call.get("args", [])) is not list
                or type(call.get("kwargs", {})) is not dict
            ):
                raise ValueError("AUTHORING_OPERATION_SCHEMA_INVALID")
            if _has_refs({k: v for k, v in call.items() if k not in {"args", "kwargs"}}):
                raise ValueError("AUTHORING_STAGE_REF_LOCATION_INVALID")
            if any(
                call.get(key) is not None and type(call[key]) is not str
                for key in ("module", "function")
            ):
                raise ValueError("AUTHORING_OPERATION_SCHEMA_INVALID")
            if _has_refs(
                [call.get("args", []), call.get("kwargs", {})]
            ) and _unsafe_dynamic_operation(call):
                raise ValueError("AUTHORING_STAGE_REF_DESTINATION_FORBIDDEN")
    elif operation.get("workflow") == "simulate_for" and refs:
        raise ValueError("AUTHORING_STAGE_REF_LOCATION_INVALID")
    return refs


def validate_plan_refs(plan):
    """Reject every invalid dependency before any operation can enter native code."""
    canonical_bytes(plan)
    if type(plan) is not dict or type(plan.get("operations")) is not list or not plan["operations"]:
        raise ValueError("AUTHORING_PLAN_OPERATIONS_INVALID")
    if _has_refs({key: value for key, value in plan.items() if key != "operations"}):
        raise ValueError("AUTHORING_STAGE_REF_LOCATION_INVALID")
    operations = plan["operations"]
    stage_ids = plan.get("stage_ids")
    if "stage_ids" in plan and (
        type(stage_ids) is not list
        or len(stage_ids) != len(operations)
        or any(type(stage_id) is not str or not stage_id for stage_id in stage_ids)
        or len(set(stage_ids)) != len(stage_ids)
    ):
        raise ValueError("AUTHORING_STAGE_IDS_INVALID")
    positions = {stage_id: index for index, stage_id in enumerate(stage_ids or [])}
    from .native_call_budget import CONTROL_CONTRACT

    if (
        any(True for _ in _budget_refs(operations))
        and plan.get("native_call_budget_control_contract") != CONTROL_CONTRACT
    ):
        raise ValueError("AUTHORING_NATIVE_BUDGET_CONTROL_CONTRACT_REQUIRED")
    for index, operation in enumerate(operations):
        operation_units(operation)
        for ref in _operation_refs(operation):
            if stage_ids is None:
                raise ValueError("AUTHORING_STAGE_IDS_REQUIRED")
            producer = positions.get(ref["stage_id"])
            if producer is None or producer >= index:
                raise ValueError("AUTHORING_STAGE_REF_NOT_PRIOR")
            if (
                operations[producer].get("workflow") in {"api_batch", "simulate_for"}
                or operation_units(operations[producer]) != 1
            ):
                raise ValueError("AUTHORING_STAGE_REF_PRODUCER_UNSUPPORTED")


def _confirmed_results(plan, target, confirmed_prefix):
    if type(confirmed_prefix) is not list:
        raise ValueError("AUTHORING_CONFIRMED_PREFIX_INVALID")
    stages = plan.get("stage_ids") or []
    results, requests = {}, set()
    for row in confirmed_prefix:
        # Older batch/simulation prefix rows have no stage-result marker. They
        # remain valid progress but can never be reference authorities.
        if type(row) is not dict:
            raise ValueError("AUTHORING_CONFIRMED_PREFIX_INVALID")
        if not {"stage_id", "operation_index", "result_state"}.intersection(row):
            continue
        index, stage = row.get("operation_index"), row.get("stage_id")
        request_id = row.get("request_id")
        if (
            row.get("result_state") != "confirmed"
            or "result" not in row
            or type(index) is not int
            or index < 0
            or index >= target
            or index >= len(stages)
            or stage != stages[index]
            or type(request_id) is not str
        ):
            raise ValueError("AUTHORING_STAGE_RESULT_NOT_CONFIRMED")
        try:
            if str(UUID(request_id)) != request_id:
                raise ValueError("noncanonical UUID")
        except ValueError as exc:
            raise ValueError("AUTHORING_STAGE_RESULT_REQUEST_INVALID") from exc
        if stage in results or request_id in requests:
            raise ValueError("AUTHORING_STAGE_RESULT_DUPLICATE")
        producer = plan["operations"][index]
        if (
            producer.get("workflow") in {"api_batch", "simulate_for"}
            or operation_units(producer) != 1
        ):
            raise ValueError("AUTHORING_STAGE_REF_PRODUCER_UNSUPPORTED")
        results[stage] = row["result"]
        requests.add(request_id)
    return results


def resolve_operation(plan, operation_index, confirmed_prefix):
    """Resolve exact JSON paths from confirmed prior results; never from carry.

    An empty path refers to the entire raw native result. Values are copied,
    including null/false/zero, and are never interpreted as another reference.
    """
    validate_plan_refs(plan)
    canonical_bytes(confirmed_prefix)
    if type(operation_index) is not int or not 0 <= operation_index < len(plan["operations"]):
        raise ValueError("AUTHORING_OPERATION_POSITION_INVALID")
    results = _confirmed_results(plan, operation_index, confirmed_prefix)
    budgets = {}
    if any(True for _ in _budget_refs(plan["operations"][operation_index])):
        from .native_call_budget import RESULT, require_admission_plan, validate_report

        declared = require_admission_plan(plan)
        if declared is None:
            raise ValueError("AUTHORING_NATIVE_BUDGET_CONTROL_CONTRACT_REQUIRED")
        remaining = declared["limit"]
        for index in range(operation_index):
            stage = plan["stage_ids"][index]
            rows = [
                row
                for row in confirmed_prefix
                if type(row) is dict
                and type(row.get("operation_index")) is int
                and row["operation_index"] == index
                and row.get("stage_id") == stage
                and row.get("result_state") == "confirmed"
            ]
            if len(rows) != 1:
                raise ValueError("AUTHORING_NATIVE_BUDGET_PREFIX_INVALID")
            remaining = validate_report(rows[0].get(RESULT), limit=remaining)
            budgets[stage] = remaining

    def resolve(value):
        if type(value) is dict:
            from .native_call_budget import CONTROL_REF

            if CONTROL_REF in value:
                stage = value[CONTROL_REF]["stage_id"]
                if stage not in budgets:
                    raise ValueError("AUTHORING_NATIVE_BUDGET_RESULT_MISSING")
                return budgets[stage]
            if "$stage_ref" in value:
                ref = value["$stage_ref"]
                if ref["stage_id"] not in results:
                    raise ValueError("AUTHORING_STAGE_RESULT_MISSING")
                selected = results[ref["stage_id"]]
                for part in ref["path"]:
                    if (
                        type(part) is str
                        and type(selected) is dict
                        and part in selected
                        or type(part) is int
                        and type(selected) is list
                        and part < len(selected)
                    ):
                        selected = selected[part]
                    else:
                        raise ValueError("AUTHORING_STAGE_REF_PATH_MISSING")
                return _copy(selected)
            return {key: resolve(child) for key, child in value.items()}
        if type(value) is list:
            return [resolve(child) for child in value]
        return value

    operation = _copy(plan["operations"][operation_index])
    for key in ("args", "kwargs"):
        if key in operation:
            operation[key] = resolve(operation[key])
    canonical_bytes(operation)
    return operation
