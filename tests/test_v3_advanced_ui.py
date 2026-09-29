"""Reviewed advanced UI contracts: reviewed menu paths and one exact control click."""

import pytest

from marvd_mcp.adapters.advanced import AdvancedContract
from marvd_mcp.ui_worker import validate_reviewed_control_selector, validate_reviewed_menu_path

RECORD_SELECTOR = {
    "automation_id": (
        "MVSingleApplication.TitleFrame.CloUICommon::Frame.CloUICommon::Frame.CLO."
        "centralWg.DummyDockingWindow.Animation Editor.QSplitter.QWidget."
        "ControlPanel.action_RecordAnimation"
    ),
    "control_type": "CheckBox",
}


def _binding(workflow, preconditions):
    value = {
        "kind": "workflow",
        "module": None,
        "function": None,
        "workflow": workflow,
        "effects": ["scene_read"],
        "paths": [],
        "preconditions": list(preconditions),
        "runtime_fingerprint": "a" * 64,
        "contract_sha256": "b" * 64,
    }
    return value


def test_reviewed_control_selector_is_exact():
    assert validate_reviewed_control_selector(RECORD_SELECTOR) == RECORD_SELECTOR
    for invalid in (
        {},
        {"automation_id": RECORD_SELECTOR["automation_id"]},
        {**RECORD_SELECTOR, "action": "click"},
        {"automation_id": "", "control_type": "CheckBox"},
        {"automation_id": "a", "control_type": 3},
    ):
        with pytest.raises(ValueError):
            validate_reviewed_control_selector(invalid)


def test_reviewed_menu_path_still_accepts_title_alternatives():
    assert validate_reviewed_menu_path([["애니메이션"], ["Animation Editor"]]) == [
        ["애니메이션"],
        ["Animation Editor"],
    ]
    with pytest.raises(ValueError):
        validate_reviewed_menu_path([])


def test_control_click_contract_requires_target_state_constants():
    contract = AdvancedContract(
        name="ui.animation_record_on",
        profile="animation_record_on",
        route="ui",
        ui_action="control_click",
        selector=dict(RECORD_SELECTOR),
        argument_types={},
        ui_constants={"target_state": 1},
        dialog_classification="none",
        postcondition="animation_record_target_state_observed",
        binding=_binding("animation_record_toggle", ["animation_record_toggle_ready"]),
    )
    assert contract.ui_action == "control_click" and contract.ui_constants == {"target_state": 1}
    assert contract.binding["effects"] == ["scene_read"]
    with pytest.raises(ValueError, match="REVIEWED_UI_SELECTOR_REQUIRED"):
        AdvancedContract(
            name="x",
            profile="x",
            route="ui",
            ui_action="control_click",
            selector=None,
            argument_types={},
            ui_constants=None,
            dialog_classification="none",
            postcondition="p",
            binding=_binding("w", []),
        )
