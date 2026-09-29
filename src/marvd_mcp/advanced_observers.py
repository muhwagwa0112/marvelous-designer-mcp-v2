"""Host semantic observers for reviewed advanced UI profiles (WP14).

First measured profile: opening MD's Animation Editor through the reviewed menu path
('애니메이션' -> 'Animation Editor'). Measured 2026-09-22 on MD 2026.1.149.58486: the panel
appears as a Pane whose automation id ends with 'Animation Editor' and brings 70 controls,
including the recording toggle CheckBox 'action_RecordAnimation' (title 녹화), the frame
spinners m_StartTimeBox / m_EndTimeBox / m_CurrentTimeBox, the FPS combo m_pFPSCombo and a
CloseBtn that removes the panel again. The observer only reads that inventory - it never
clicks, never confirms a dialog and never calls a native API while the UI request is
inflight.
"""

from __future__ import annotations

import uuid

from .adapters.advanced import SemanticObservation

PANEL_MARKER = "Animation Editor"
RECORD_TOGGLE_SUFFIX = "action_RecordAnimation"
PRECONDITION = "animation_editor_state_observed"
RECORD_PRECONDITION = "animation_record_toggle_ready"
TARGET_STATE_KEY = "target_state"


def _controls(pid: int) -> list:
    from .ui import UIAutomation

    return UIAutomation(pid).catalog(include_menus=False)


def panel_state(pid: int) -> dict:
    """Read the Animation Editor inventory; a failed read is an exception, never a guess."""
    controls = _controls(pid)
    panel = [row for row in controls if PANEL_MARKER in (row.get("automation_id") or "")]
    root = [
        row
        for row in panel
        if (row.get("automation_id") or "").split(".")[-1] == PANEL_MARKER
        and row.get("control_type") == "Pane"
    ]
    record = [
        row for row in panel if (row.get("automation_id") or "").endswith(RECORD_TOGGLE_SUFFIX)
    ]
    return {
        "present": bool(root),
        "panel_control_count": len(panel),
        "panel_rectangle": root[0].get("rectangle") if root else None,
        "record_toggle_automation_id": record[0]["automation_id"] if record else None,
        "record_toggle_present": bool(record),
        "control_types": sorted(
            {row.get("control_type") for row in panel if row.get("control_type")}
        ),
        "control_count_total": len(controls),
    }


def animation_editor_preconditions(session, contract, values) -> tuple:
    """Observe the host before the reviewed menu click; unknown state refuses the profile."""
    panel_state(session.instance.pid)
    return (PRECONDITION,)


def record_toggle_state(pid: int) -> dict:
    """Strict actual UIA toggle read; missing/ambiguous/unsupported values refuse."""
    from .animation_ui_observation import read_record_toggle

    return read_record_toggle(pid)


def animation_editor_observed(
    session, contract, values, request_id, delivery
) -> SemanticObservation:
    """Semantic evidence for the reviewed Animation Editor menu profile."""
    state = panel_state(session.instance.pid)
    passed = bool(state["present"] and state["record_toggle_present"])
    toggle = (
        record_toggle_state(session.instance.pid)
        if passed
        else {"present": False, "toggle_state": None}
    )
    measurements = {
        "animation_editor_present": state["present"],
        "panel_control_count": state["panel_control_count"],
        "record_toggle_present": state["record_toggle_present"],
        "record_toggle_state": toggle.get("toggle_state"),
        "record_toggle_scope": toggle.get("toggle_scope"),
        "panel_control_types": state["control_types"],
        "panel_rectangle": state["panel_rectangle"],
        "observation_transport": "host UIA control inventory of the MD main window",
        "delivery_reason_code": (delivery or {}).get("reason_code")
        if isinstance(delivery, dict)
        else None,
    }
    return SemanticObservation(
        source=session,
        request_id=request_id,
        postcondition=contract.postcondition,
        passed=passed,
        effect_state="applied" if passed else "unknown",
        measurements=measurements,
        evidence_id=str(uuid.uuid4()),
    )


def _target_state(contract) -> int:
    """Installer-owned target state for a reviewed record-toggle click."""
    constants = getattr(contract, "ui_constants", None) or {}
    target = constants.get(TARGET_STATE_KEY)
    if type(target) is not int or target not in (0, 1):
        raise ValueError("ANIMATION_RECORD_TARGET_UNOBSERVED")
    return target


def _record_selector(contract):
    selector = getattr(contract, "selector", None) or {}
    aid = selector.get("automation_id", "")
    if (
        getattr(contract, "route", None) != "ui"
        or getattr(contract, "ui_action", None) != "control_click"
        or selector.get("control_type") != "CheckBox"
        or "Animation Editor" not in aid.split(".")
        or not aid.endswith(".ControlPanel.action_RecordAnimation")
    ):
        raise ValueError("ANIMATION_REVIEWED_RECORD_SELECTOR_REQUIRED")


def animation_record_preconditions(session, contract, values) -> tuple:
    """Ready only when the panel is open and the toggle is the opposite of the target."""
    target = _target_state(contract)
    _record_selector(contract)
    state = record_toggle_state(session.instance.pid)
    if state.get("provenance", {}).get("automation_id") != contract.selector["automation_id"]:
        raise ValueError("ANIMATION_RECORD_SELECTOR_OBSERVATION_MISMATCH")
    observed = state.get("toggle_state")
    if (
        state.get("present") is not True
        or type(observed) is not int
        or observed not in (0, 1)
        or observed == target
    ):
        return ()
    return (RECORD_PRECONDITION,)


def animation_record_observed(
    session, contract, values, request_id, delivery
) -> SemanticObservation:
    """Semantic evidence for one reviewed record-toggle click."""
    target = _target_state(contract)
    _record_selector(contract)
    state = record_toggle_state(session.instance.pid)
    if state.get("provenance", {}).get("automation_id") != contract.selector["automation_id"]:
        raise ValueError("ANIMATION_RECORD_SELECTOR_OBSERVATION_MISMATCH")
    observed = state.get("toggle_state")
    passed = state.get("present") is True and type(observed) is int and observed == target
    measurements = {
        "animation_record_target_state": target,
        "animation_record_observed_state": observed,
        "animation_record_toggle_scope": state.get("toggle_scope"),
        "animation_record_provenance": state.get("provenance"),
        "animation_record_observed_at": state.get("observed_at"),
        "animation_editor_present": state.get("present"),
        "observation_transport": "host UIA CheckBox state of the Animation Editor record toggle",
        "delivery_reason_code": (delivery or {}).get("reason_code")
        if isinstance(delivery, dict)
        else None,
    }
    return SemanticObservation(
        source=session,
        request_id=request_id,
        postcondition=contract.postcondition,
        passed=passed,
        effect_state="applied" if passed else "unknown",
        measurements=measurements,
        evidence_id=str(uuid.uuid4()),
    )
