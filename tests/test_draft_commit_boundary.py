import ast
import math
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from marvd_mcp.shared import authoring_edits


def test_draft_commit_never_casts_false_or_deletes_after_unknown_and_preflights_features():
    path = Path(__file__).resolve().parents[1] / "plugin" / "marvd_mcp_dispatcher.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    function = next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "_commit_pattern_draft"
    )
    namespace = {
        "Any": Any,
        "math": math,
        "NativeInputError": ValueError,
        "_shared_module": lambda name: authoring_edits,
        "_serialize": lambda value: value,
    }
    exec(compile(ast.Module(body=[function], type_ignores=[]), str(path), "exec"), namespace)
    points = [[0, 0, 0], [100, 0, 0], [100, 100, 0], [0, 100, 0]]
    draft = {
        "panels": [
            {"id": "first", "name": "First", "points": points},
            {"id": "second", "name": "Second", "points": points},
        ],
        "seams": [],
    }

    def boundary(mode):
        names, calls, deletes = ["Existing"], [], []

        def count():
            calls.append("count")
            return len(names)

        def name(index):
            calls.append(("name", index))
            return names[index]

        def create(points):
            calls.append("create")
            if mode == "false":
                return False
            names.append("NativeCreated")
            if mode == "entered_error" and len(names) == 3:
                raise RuntimeError("native failed after adding the second pattern")
            return len(names) - 1

        def rename(index, value):
            calls.append(("rename", index))
            names[index] = value

        native = SimpleNamespace(
            GetPatternCount=count,
            GetPatternPieceName=name,
            CreatePatternWithPoints=create,
            SetPatternPieceName=rename,
            DeletePatternPiece=deletes.append,
        )
        namespace["_guarded_import"] = lambda _: native
        return native, names, calls, deletes

    native, names, calls, deletes = boundary("false")
    result = namespace["_commit_pattern_draft"](draft)
    assert result["status"] == "unknown_outcome"
    assert result["reason_code"] == "DRAFT_CREATED_INDEX_INVALID"
    assert result["native_returns"][0]["value"] is False
    assert result["created_indices"] == []
    assert names == ["Existing"] and deletes == []
    assert not any(isinstance(call, tuple) and call[0] == "rename" for call in calls)

    native, names, calls, deletes = boundary("entered_error")
    result = namespace["_commit_pattern_draft"](draft)
    assert result["status"] == "unknown_outcome" and result["effect_state"] == "unknown"
    assert result["created_indices"] == [1] and result["created_names"] == ["First"]
    assert result["panel_indices"] == {"first": 1}
    assert names == ["Existing", "First", "NativeCreated"] and deletes == []
    assert result["cleanup"] == "not_attempted" and result["automatic_retry_allowed"] is False

    native, names, calls, deletes = boundary("ok")
    result = namespace["_commit_pattern_draft"](draft)
    assert result["status"] == "ok" and result["postcondition_state"] == "passed"
    assert (result["before_count"], result["after_count"]) == (1, 3)
    assert result["created_indices"] == [1, 2] and result["created_names"] == ["First", "Second"]
    assert names == ["Existing", "First", "Second"] and deletes == []

    for feature, reason in (
        ("duplicate", "DRAFT_PANEL_ID_OR_NAME_INVALID"),
        ("internal", "DRAFT_INTERNAL_NATIVE_BINDING_READBACK_REQUIRED"),
        ("seam", "DRAFT_SEAM_NATIVE_BINDING_READBACK_REQUIRED"),
        ("curve", "DRAFT_CURVE_NATIVE_BINDING_REQUIRED"),
        ("route", "DRAFT_NATIVE_ROUTE_UNAVAILABLE"),
    ):
        native, names, calls, deletes = boundary("ok")
        invalid = deepcopy(draft)
        if feature == "duplicate":
            invalid["panels"][1]["id"] = "first"
        elif feature == "internal":
            invalid["panels"][1]["internal_lines"] = [{"points": [[0, 0, 0], [1, 1, 0]]}]
        elif feature == "seam":
            invalid["seams"] = [{"first": {}, "second": {}}]
        elif feature == "curve":
            invalid["panels"][1]["points"][0][2] = 2
        else:
            native.SetPatternPieceName = None
        with pytest.raises(ValueError, match=reason):
            namespace["_commit_pattern_draft"](invalid)
        assert calls == [] and names == ["Existing"] and deletes == []
