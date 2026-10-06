"""Calls known to block MD behind a modal dialog are refused before dispatch."""

from __future__ import annotations

import pytest

from marvd_mcp.bootstrap import create_offline_runtime
from marvd_mcp.engine import Engine
from marvd_mcp.ipc import _dialog_action
from marvd_mcp.modal_hazards import modal_hazard


@pytest.fixture
def engine(tmp_path, monkeypatch):
    engine = Engine(create_offline_runtime(state_root=tmp_path))
    engine.context.mode = "windows_legacy"

    def no_dispatch(pid):
        raise AssertionError("must not dispatch")

    monkeypatch.setattr(engine, "_dispatcher", no_dispatch)
    return engine


@pytest.mark.parametrize(
    "args",
    [[3, 1, 3, 1, True, False], [3, 0, 1, 3, 0, 1, True, False]],
)
def test_self_sewing_is_refused(engine, args):
    result = engine.api_invoke("pattern_api", "AddSeamlinePairGroup", args, checkpoint=False)
    assert result["status"] == "precondition_failed"
    assert "MODAL_HAZARD" in result["error"]


def test_obj_export_without_option_is_refused(engine):
    result = engine.api_invoke("export_api", "ExportOBJW", ["C:/tmp/a.obj"], checkpoint=False)
    assert result["status"] == "precondition_failed" and "ImportExportOption" in result["error"]


def test_valid_calls_are_not_hazards():
    assert (
        modal_hazard("pattern_api", "AddSeamlinePairGroup", [3, 1, 4, 1, True, False], {}) is None
    )
    option = {"$type": "ImportExportOption", "fields": {}}
    assert modal_hazard("export_api", "ExportOBJW", ["a.obj", option], {}) is None


def test_wrong_module_names_the_right_one(engine):
    result = engine.api_invoke(
        "export_api", "ExportPatternJSON", ["C:/tmp/p.json"], checkpoint=False
    )
    assert result["status"] == "precondition_failed"
    assert "exists in pattern_api" in result["error"]


def test_dialog_action_quotes_the_dialog():
    text = _dialog_action(
        [{"title": "MD", "texts": ["정보", "cannot export"], "buttons": ["확인"]}]
    )
    assert "cannot export" in text and "확인" in text and "md_request_status" in text


def test_partial_sewing_of_a_line_to_itself_is_refused():
    from marvd_mcp.modal_hazards import modal_hazard
    from marvd_mcp.shared.authoring_batch import _hazard

    same = [0, 1, 0.0, 0.5, True, 0, 1, 0.5, 1.0, False]
    other = [0, 1, 0.0, 0.5, True, 1, 3, 0.5, 1.0, False]
    assert "MODAL_HAZARD" in modal_hazard("pattern_api", "AddSeamlinePairGroupPartial", same, {})
    assert modal_hazard("pattern_api", "AddSeamlinePairGroupPartial", other, {}) is None
    inner = [0, 2, 1, 0.0, 1.0, True, 0, 2, 1, 0.0, 1.0, False]
    assert _hazard("pattern_api", "AddSeamlinePairGroupPartial", inner)
    assert _hazard("pattern_api", "AddSeamlinePairGroupPartial", other) is None
