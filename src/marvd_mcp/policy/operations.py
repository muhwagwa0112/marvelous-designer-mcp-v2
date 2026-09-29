from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class OperationContext:
    capability_id: str
    effects: frozenset[str]
    instance: dict[str, Any] | None = None
    document_id: str | None = None
    contract_sha256: str | None = None
    config_sha256: str | None = None
    binding: dict[str, Any] = field(default_factory=dict)
    targets: tuple[str, ...] = ()
    read_set: tuple[str, ...] = ()
    write_set: tuple[str, ...] = ()
    destinations: tuple[str, ...] = ()
    owner_token: str | None = None
    required_preconditions: tuple[str, ...] = ()
    observed_preconditions: frozenset[str] = frozenset()


@dataclass(frozen=True)
class PolicyDecision:
    permitted: bool
    reason_code: str | None = None
    approval_required: bool = False
    checkpoint_required: bool = False


def evaluate_effects(context: OperationContext, *, approved_scope: bool = False) -> PolicyDecision:
    effects = context.effects
    if not effects or effects - {
        "scene_read",
        "scene_write",
        "file_write",
        "destructive",
        "external",
    }:
        return PolicyDecision(False, "CONTRACT_UNRESOLVED")
    if set(context.required_preconditions) - context.observed_preconditions:
        return PolicyDecision(False, "PRECONDITION_UNOBSERVED")
    changing = bool(effects - {"scene_read"})
    if changing and (
        not context.instance
        or not context.document_id
        or not context.contract_sha256
        or not context.config_sha256
    ):
        return PolicyDecision(False, "INSTANCE_UNRESOLVED")
    approval = bool(effects & {"destructive", "external"}) and not approved_scope
    return PolicyDecision(
        not approval,
        "APPROVAL_REQUIRED" if approval else None,
        approval,
        bool(effects & {"scene_write", "destructive"}),
    )


def validate_ui_binding(
    capability: Any, action: str, selector: dict[str, Any], arguments: dict[str, Any]
) -> PolicyDecision:
    expected = capability.selector or {}
    if capability.route.value != "ui_automation":
        return PolicyDecision(False, "UI_TARGET_MISMATCH")
    if selector and selector != expected:
        return PolicyDecision(False, "UI_TARGET_MISMATCH")
    if action == "snapshot":
        return PolicyDecision(True)
    if not expected or action in {"hotkey", "pointer_click", "pointer_drag"}:
        return PolicyDecision(False, "UI_ACTION_UNREVIEWED")
    if capability.risk.value == "read_only":
        return PolicyDecision(False, "UI_ACTION_UNREVIEWED")
    if action == "dialog_confirm" or arguments.get("dialog_confirm"):
        return PolicyDecision(False, "UI_DIALOG_UNREVIEWED")
    if any(key in arguments for key in ("selector", "window", "process", "pid", "hwnd")):
        return PolicyDecision(False, "UI_TARGET_MISMATCH")
    return PolicyDecision(True)
