"""Closed-decisions work-order policy: execution grants, exception routes, outcome recording.

`MD-MCP-CDWO-20260922-r1` froze its decisions (66 locked entries), defaults and exception routes in
the package data. They are vendored under ``marvd_mcp/data/cdwo`` so runtime code resolves a
condition by exact lookup instead of inventing a criterion or asking a question.
"""

from .exceptions import (
    CONTROL_STATES_FORBIDDEN,
    Route,
    matrix_path,
    route_work_order_exception,
    routes,
    validate_control_state,
)
from .outcomes import (
    DELIVERY_STATES,
    IMPLEMENTATION_STATES,
    PRODUCTION_STATES,
    VERIFICATION_STATES,
    TaskOutcome,
    record_task_outcome,
)
from .policy import (
    DEPRECATED_AUTHORITY_FIELDS,
    JOB_KINDS,
    MUTATION_JOB_KINDS,
    ExecutionPolicy,
    PolicyDenied,
    defaults,
    resolve_execution_policy,
)

__all__ = [
    "CONTROL_STATES_FORBIDDEN",
    "Route",
    "matrix_path",
    "route_work_order_exception",
    "routes",
    "validate_control_state",
    "DELIVERY_STATES",
    "IMPLEMENTATION_STATES",
    "PRODUCTION_STATES",
    "VERIFICATION_STATES",
    "TaskOutcome",
    "record_task_outcome",
    "DEPRECATED_AUTHORITY_FIELDS",
    "JOB_KINDS",
    "MUTATION_JOB_KINDS",
    "ExecutionPolicy",
    "PolicyDenied",
    "defaults",
    "resolve_execution_policy",
]
