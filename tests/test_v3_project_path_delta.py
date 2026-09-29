from types import SimpleNamespace

import pytest

from marvd_mcp.native_runtime import NativeSession
from marvd_mcp.shared.codec import NativeCodec


def receipt(path):
    return {
        "transport_state": "responded",
        "api_outcome": "success",
        "postcondition_state": "passed",
        "result": NativeCodec().encode({"postcondition": {"active_path": path}}),
    }


def test_later_document_cannot_replace_same_call_checkpoint_path():
    session = SimpleNamespace(
        _active_path="D:/A.zprj",
        _path_observed=True,
        read=lambda name: {"project_path": "D:/B.zprj"},
    )
    with pytest.raises(ValueError, match="DOCUMENT_CHANGED_AFTER_PROJECT_OPERATION"):
        NativeSession._accept_native_project_path(session, receipt("D:/checkpoint-A.zprj"))
    assert session._active_path == "D:/A.zprj"


def test_same_call_path_advances_only_after_matching_observation():
    session = SimpleNamespace(
        _active_path="D:/A.zprj",
        _path_observed=True,
        read=lambda name: {"project_path": "D:/checkpoint-A.zprj"},
    )
    NativeSession._accept_native_project_path(session, receipt("D:/checkpoint-A.zprj"))
    assert session._active_path == "D:/checkpoint-A.zprj"
