from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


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
    documented: bool = False
    present: bool | None = None
    contract_checked: bool = False
    effect_verified: bool = False
    runtime_presence: Literal["unprobed", "present", "absent"] = "unprobed"
    adapter_state: str = "unresolved"
    verification_level: str = "none"


class DispatchOperation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["probe", "api", "workflow"]
    capability_id: str
    module: str | None = None
    function: str | None = None
    args: list[Any] = Field(default_factory=list)
    kwargs: dict[str, Any] = Field(default_factory=dict)
    workflow: str | None = None


class AuthoringContextV1(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    parent_job_id: str
    attempt_id: str
    stage_id: str
    intent_id: str
    compiled_plan_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    document_id: str
    document_epoch: int = Field(ge=0)
    owner_generation: int = Field(ge=1)
    grant_id: str
    grant_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    slice_start: int = Field(ge=0)
    confirmed_prefix_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class DispatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    protocol_version: int = 2
    request_id: str
    session_id: str
    target_pid: int | None = Field(default=None, gt=0, strict=True)
    target_instance: dict[str, Any] | None = None
    created_at: datetime = Field(default_factory=utc_now)
    deadline_at: datetime
    operation: DispatchOperation
    risk: Risk
    confirmation_token: str | None = None
    expected_scene_fingerprint: str | None = None
    authoring_context_version: Literal[1] | None = None
    authoring_context: AuthoringContextV1 | None = None
    signature: str = ""

    @model_validator(mode="after")
    def authoring_extension(self):
        if (self.authoring_context_version is None) != (self.authoring_context is None):
            raise ValueError("AUTHORING_CONTEXT_VERSION_REQUIRED")
        return self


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
    observing_external: bool = False


class TransactionRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    status: Literal["active", "committed", "rolled_back", "interrupted"] = "active"
    created_at: datetime = Field(default_factory=utc_now)
    checkpoint_path: str | None = None
    scene_fingerprint: str | None = None
    target_pid: int | None = None
    process_start_time: int | None = None


class DraftPoint(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    x: float = Field(
        allow_inf_nan=False,
        description="Pattern-space X, positive to the right; units follow the draft.",
    )
    y: float = Field(
        allow_inf_nan=False,
        description=(
            "Pattern-space Y, positive upward, for both normalized and mm drafts. "
            "Convert source-image downward pixel Y before submitting; preview flips Y only for "
            "display."
        ),
    )
    point_type: Literal[0, 2, 3] = 0

    @field_validator("point_type", mode="before")
    @classmethod
    def validate_point_type(cls, value):
        if type(value) is not int:
            raise ValueError("point_type must be an integer 0, 2 or 3")
        return value


class DraftInternalLine(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = "internal"
    points: list[DraftPoint] = Field(min_length=2)
    closed: bool = False
    kind: Literal["internal", "dart", "fold", "placement"] = "internal"
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    source: Literal["observed", "inferred", "template"] = "observed"


class DraftPanel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[A-Za-z0-9_.-]+$")
    name: str
    outline: list[DraftPoint] = Field(min_length=3)
    body_anchor: Literal["bust", "waist", "hip", "shoulder", "free"] = "free"
    circumference_fraction: float = Field(default=0.5, gt=0.0, le=1.0)
    ease_class: Literal["close", "regular", "loose"] = "regular"
    target_width_mm: float | None = Field(default=None, gt=0.0)
    target_height_mm: float | None = Field(default=None, gt=0.0)
    symmetry: Literal["none", "half", "mirror_pair"] = "none"
    internal_lines: list[DraftInternalLine] = Field(default_factory=list)
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    source: Literal["observed", "inferred", "template"] = "observed"


class DraftSeamEndpoint(BaseModel):
    model_config = ConfigDict(extra="forbid")

    panel_id: str
    segment_index: int = Field(ge=0)
    reversed: bool = False


class DraftSeam(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    first: DraftSeamEndpoint
    second: DraftSeamEndpoint
    allowed_length_ratio: tuple[float, float] | None = Field(
        default=None,
        description="Explicit first/second arc-length ratio interval for ease or gathering.",
    )
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    source: Literal["observed", "inferred", "template"] = "observed"

    @field_validator("allowed_length_ratio")
    @classmethod
    def validate_length_ratio(cls, value):
        if value is not None:
            import math

            lo, hi = value
            if not (math.isfinite(lo) and math.isfinite(hi) and 0 < lo <= hi):
                raise ValueError("allowed_length_ratio requires positive finite min <= max")
        return value


class PatternDraftV1(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: Literal[1] = 1
    garment_type: str
    source_image: str
    source_sha256: str = Field(pattern=r"^[0-9a-fA-F]{64}$")
    units: Literal["normalized", "mm"] = "normalized"
    views: list[Literal["front", "back", "side", "detail"]] = Field(
        default_factory=lambda: ["front"]
    )
    panels: list[DraftPanel] = Field(min_length=1)
    seams: list[DraftSeam] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    provider: str = "client_schema"
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
