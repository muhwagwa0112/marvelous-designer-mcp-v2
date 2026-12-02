"""Actual native-call accounting shared by admitted dispatcher workflows.

No operation-count estimate is a native-call receipt. A wrapped callable debits
immediately before entering native code, including calls which then raise.
``ensure`` is used inside the single writer before a mutation to keep its whole
mandatory verification tail affordable. It does not consume calls in advance.
"""

from __future__ import annotations

from functools import wraps

ARGUMENT = "_native_call_budget"
RESULT = "native_call_budget"
CONTRACT = "actual_native_calls_v1"
JOB_SCOPE = "authoring_job_native_calls"
CONTROL_CONTRACT = "native_budget_control_v1"
CONTROL_REF = "$native_budget_ref"
ADMISSION_CONTRACT = "journaled_authoring_context_v1"
ADMISSION_PREFIX = "__admission__:"


def remaining_ref(stage_id):
    return {CONTROL_REF: {"stage_id": stage_id, "field": "remaining"}}


class NativeCallBudgetExceeded(ValueError):
    reason_code = "NATIVE_CALL_BUDGET_INSUFFICIENT"

    def __init__(self, required, remaining):
        self.required = required
        self.remaining = remaining
        super().__init__(self.reason_code)


class NativeCallBudget:
    def __init__(self, limit):
        # None retains the legacy direct-call port, explicitly unenforced. The
        # garment lowerer always supplies a finite signed remaining allowance.
        if limit is not None and (type(limit) is not int or limit < 0):
            raise ValueError("NATIVE_CALL_BUDGET_INVALID")
        self.limit = limit
        self.used = 0

    @property
    def remaining(self):
        return None if self.limit is None else self.limit - self.used

    def ensure(self, required):
        if type(required) is not int or required < 0:
            raise ValueError("NATIVE_CALL_RESERVATION_INVALID")
        if self.limit is not None and required > self.remaining:
            raise NativeCallBudgetExceeded(required, self.remaining)

    def debit(self):
        self.ensure(1)
        self.used += 1

    def to_dict(self):
        return {
            "contract": CONTRACT,
            "enforced": self.limit is not None,
            "limit": self.limit,
            "used": self.used,
            "remaining": self.remaining,
        }


def budget_for(api):
    value = getattr(api, "_marvd_native_call_budget", None)
    return value if isinstance(value, NativeCallBudget) else None


class BudgetedApi:
    def __init__(self, api, budget):
        self._api = api
        self._marvd_native_call_budget = budget

    def __getattr__(self, name):
        native = getattr(self._api, name)
        if not callable(native):
            return native

        @wraps(native)
        def call(*args, **kwargs):
            self._marvd_native_call_budget.debit()
            return native(*args, **kwargs)

        return call


def wrap(api, budget):
    installed = budget_for(api)
    if installed is not None:
        if installed is not budget:
            raise ValueError("NATIVE_CALL_BUDGET_CONTEXT_MISMATCH")
        return api
    return BudgetedApi(api, budget)


def prepare(kwargs, api, *, budget=None):
    """Extract the signed allowance; preserve a dispatcher-installed counter."""
    if type(kwargs) is not dict:
        raise ValueError("NATIVE_CALL_BUDGET_ARGUMENTS_INVALID")
    clean = dict(kwargs)
    supplied = clean.pop(ARGUMENT, None)
    if ARGUMENT in kwargs and (type(supplied) is not int or supplied < 0):
        raise ValueError("NATIVE_CALL_BUDGET_INVALID")
    installed = budget_for(api)
    counter = budget if budget is not None else installed
    if counter is not None and not isinstance(counter, NativeCallBudget):
        raise ValueError("NATIVE_CALL_BUDGET_CONTEXT_INVALID")
    if counter is None:
        counter = NativeCallBudget(supplied)
    elif ARGUMENT in kwargs and counter.limit != supplied:
        raise ValueError("NATIVE_CALL_BUDGET_CONTEXT_MISMATCH")
    return clean, wrap(api, counter), counter


def validate_report(value, *, limit):
    """Validate authenticated metadata; booleans are not integer counters."""
    if (
        type(limit) is not int
        or limit < 0
        or type(value) is not dict
        or set(value) != {"contract", "enforced", "limit", "used", "remaining"}
        or value.get("contract") != CONTRACT
        or value.get("enforced") is not True
        or any(
            type(value.get(key)) is not int or value[key] < 0
            for key in ("limit", "used", "remaining")
        )
        or value["limit"] != limit
        or value["used"] > limit
        or value["remaining"] != limit - value["used"]
    ):
        raise ValueError("AUTHORING_NATIVE_CALL_BUDGET_RECEIPT_INVALID")
    return value["remaining"]


def validate_plan_budget(plan):
    """Check the immutable whole-job allowance chain before the first dispatch."""
    if RESULT not in plan:
        return None
    declared = plan[RESULT]
    if (
        type(declared) is not dict
        or set(declared) != {"contract", "limit", "scope", "prepare_discovery_included"}
        or declared.get("contract") != CONTRACT
        or type(declared.get("limit")) is not int
        or declared["limit"] < 0
        or declared.get("scope") != JOB_SCOPE
        or declared.get("prepare_discovery_included") is not False
    ):
        raise ValueError("AUTHORING_NATIVE_CALL_BUDGET_PLAN_INVALID")
    operations, stages = plan.get("operations"), plan.get("stage_ids")
    if (
        type(operations) is not list
        or not operations
        or type(stages) is not list
        or len(stages) != len(operations)
        or any(type(stage) is not str or not stage for stage in stages)
        or len(set(stages)) != len(stages)
    ):
        raise ValueError("AUTHORING_NATIVE_CALL_BUDGET_CHAIN_INVALID")
    admitted = plan.get("native_call_admission_contract") == ADMISSION_CONTRACT
    if "native_call_admission_contract" in plan and not admitted:
        raise ValueError("AUTHORING_NATIVE_CALL_ADMISSION_CONTRACT_INVALID")
    if admitted and (
        plan.get("native_call_budget_control_contract") != CONTROL_CONTRACT or len(operations) % 2
    ):
        raise ValueError("AUTHORING_NATIVE_CALL_ADMISSION_PLAN_INVALID")
    for index, operation in enumerate(operations):
        if (
            type(operation) is not dict
            or type(operation.get("kwargs")) is not dict
            or operation.get("workflow") in {"api_batch", "simulate_for"}
        ):
            # Sliced operations would need a per-dispatch remaining continuation;
            # reusing one initial allowance for every slice would reset the cap.
            raise ValueError("AUTHORING_NATIVE_CALL_BUDGET_CHAIN_INVALID")
        allowance = operation["kwargs"].get(ARGUMENT)
        if index == 0:
            valid = type(allowance) is int and allowance == declared["limit"]
        else:
            from .codec import digest

            expected = (
                remaining_ref(stages[index - 1])
                if admitted
                else {"$stage_ref": {"stage_id": stages[index - 1], "path": [RESULT, "remaining"]}}
            )
            valid = digest(allowance) == digest(expected)
        if not valid:
            raise ValueError("AUTHORING_NATIVE_CALL_BUDGET_CHAIN_INVALID")
        if (
            admitted
            and index % 2 == 0
            and (
                stages[index] != ADMISSION_PREFIX + stages[index + 1]
                or stages[index + 1].startswith(ADMISSION_PREFIX)
                or operation.get("kind") != "workflow"
                or operation.get("capability_id") != "workflow.authoring_context"
                or operation.get("workflow") != "authoring_context"
                or operation.get("args", []) != []
                or set(operation["kwargs"]) != {ARGUMENT}
                or operation.get("module") is not None
                or operation.get("function") is not None
            )
        ):
            raise ValueError("AUTHORING_NATIVE_CALL_ADMISSION_PLAN_INVALID")
    return declared


def require_admission_plan(plan):
    declared = validate_plan_budget(plan)
    if declared is not None and plan.get("native_call_admission_contract") != ADMISSION_CONTRACT:
        raise ValueError("AUTHORING_NATIVE_CALL_ADMISSION_CONTRACT_REQUIRED")
    return declared


def with_admission_stages(plan):
    """Freeze all post-acceptance discovery in the same approved journal/limit."""
    from .codec import canonical_bytes, loads

    result = loads(canonical_bytes(plan))
    declared = validate_plan_budget(result)
    if declared is None:
        return result
    if result.get("native_call_admission_contract") == ADMISSION_CONTRACT:
        return result
    operations, stages, phases = [], [], []
    old_phases = result.get("stage_phases")
    if old_phases is not None and (
        type(old_phases) is not list or len(old_phases) != len(result["operations"])
    ):
        raise ValueError("AUTHORING_NATIVE_CALL_ADMISSION_PHASES_INVALID")
    for index, (stage, operation) in enumerate(
        zip(result["stage_ids"], result["operations"], strict=False)
    ):
        if stage.startswith(ADMISSION_PREFIX):
            raise ValueError("AUTHORING_NATIVE_CALL_ADMISSION_STAGE_RESERVED")
        admission = ADMISSION_PREFIX + stage
        allowance = declared["limit"] if not stages else remaining_ref(stages[-1])
        operations.append(
            {
                "kind": "workflow",
                "capability_id": "workflow.authoring_context",
                "workflow": "authoring_context",
                "module": None,
                "function": None,
                "args": [],
                "kwargs": {ARGUMENT: allowance},
            }
        )
        stages.append(admission)
        operation["kwargs"][ARGUMENT] = remaining_ref(admission)
        operations.append(operation)
        stages.append(stage)
        if old_phases is not None:
            phases.extend(["admission", old_phases[index]])
    result.update(
        operations=operations,
        stage_ids=stages,
        native_call_admission_contract=ADMISSION_CONTRACT,
        native_call_budget_control_contract=CONTROL_CONTRACT,
    )
    if old_phases is not None:
        result["stage_phases"] = phases
    validate_plan_budget(result)
    return result
