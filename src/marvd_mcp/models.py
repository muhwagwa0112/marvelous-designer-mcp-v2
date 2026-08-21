from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


def utc_now() -> datetime:
    return datetime.now(UTC)


class ResultStatus(StrEnum):
    OK = "ok"
    INPUT_REQUIRED = "input_required"
    UNAVAILABLE_DEPENDENCY = "unavailable_dependency"
    PRECONDITION_FAILED = "precondition_failed"
    UNKNOWN_OUTCOME = "unknown_outcome"
    CANCEL_REQUESTED = "cancel_requested"
    ERROR = "error"


class Route(StrEnum):
    PYTHON_API = "python_api"
    UI_AUTOMATION = "ui_automation"
    WORKFLOW = "workflow"
    LOCAL = "local"


class Risk(StrEnum):
    READ_ONLY = "read_only"
    MUTATING = "mutating"
    DESTRUCTIVE = "destructive"
    EXTERNAL = "external"


class CapabilityState(StrEnum):
    PRESENT = "present"
    ADAPTED = "adapted"
    VERSION_CHANGED = "version_changed"
    CONDITIONAL = "conditional"
    UNAVAILABLE = "unavailable_dependency"


class SupportState(StrEnum):
    IMPLEMENTED = "implemented"
    CONDITIONAL = "conditional"
    UNAVAILABLE = "unavailable_dependency"


class Capability(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    title: str
    domain: str
    route: Route
    risk: Risk = Risk.MUTATING
    state: CapabilityState = CapabilityState.PRESENT
    support: SupportState = SupportState.IMPLEMENTED
    module: str | None = None
    function: str | None = None
    signatures: list[str] = Field(default_factory=list)
    description: str = ""
    dependency: str | None = None
    selector: dict[str, Any] | None = None
    adapter: str | None = None
    preconditions: list[str] = Field(default_factory=list)


class DispatchOperation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["probe", "api", "workflow"]
    capability_id: str
    module: str | None = None
    function: str | None = None
    args: list[Any] = Field(default_factory=list)
    kwargs: dict[str, Any] = Field(default_factory=dict)
    workflow: str | None = None


class DispatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    protocol_version: int = 2
    request_id: str
    session_id: str
    created_at: datetime = Field(default_factory=utc_now)
    deadline_at: datetime
    operation: DispatchOperation
    risk: Risk
    confirmation_token: str | None = None
    expected_scene_fingerprint: str | None = None
    signature: str = ""


class CommonResult(BaseModel):
    model_config = ConfigDict(extra="allow")

    status: ResultStatus
    request_id: str
    capability_id: str
    route: Route
    changed: bool = False
    result: Any = None
    artifacts: list[dict[str, Any]] = Field(default_factory=list)
    evidence: list[dict[str, Any]] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    duration_ms: int = 0
    scene_fingerprint: str | None = None
    error: str | None = None
    confirmation_token: str | None = None
    confirmation_summary: str | None = None


class JobRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    capability_id: str
    status: str
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)
    request_id: str | None = None
    result: dict[str, Any] | None = None
    cancel_requested: bool = False


class TransactionRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    status: Literal["active", "committed", "rolled_back"] = "active"
    created_at: datetime = Field(default_factory=utc_now)
    checkpoint_path: str | None = None
    scene_fingerprint: str | None = None
