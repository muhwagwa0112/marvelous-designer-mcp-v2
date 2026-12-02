"""In-place pattern edits run against a fake native API (no MD required)."""

import json
from pathlib import Path

from marvd_mcp.shared import authoring_edits


class FakePatternApi:
    def __init__(self, patterns):
        self.patterns = [[name, [list(p) for p in points]] for name, points in patterns]
        self.moves = 0

    def GetPatternCount(self):
        return len(self.patterns)

    def GetPatternPieceName(self, index):
        return self.patterns[index][0]

    def GetSeamlinePairGroupListInPattern(self, index):
        return []

    def GetPatternInputInformation(self, index):
        points = self.patterns[index][1]
        rows = [{"Point count": str(len(points))}] + [
            {"Point index": str(i), "Point positionX": x, "Point positionY": y}
            for i, (x, y) in enumerate(points)
        ]
        return json.dumps({"Pattern InputInformation": [{"PointList": rows}]})

    def MovePatternPoint(self, index, point, x, y):
        self.moves += 1
        self.patterns[index][1][point] = [x, y]

    def DeletePatternPiece(self, index):
        del self.patterns[index]


SQUARE = [(0, 0), (100, 0), (100, 100), (0, 100)]


def loader(modules):
    return lambda name: modules[name]


def test_morph_moves_all_points_and_verifies_readback():
    api = FakePatternApi([("A", SQUARE), ("B", SQUARE)])
    target = [[0, 0], [150, 0], [150, 180], [0, 180]]
    result = authoring_edits.execute(
        "morph_patterns",
        {"edits": [{"pattern_name": "B", "points": target}]},
        loader({"pattern_api": api}),
    )
    assert result["status"] == "ok", result
    assert api.patterns[1][1] == target and api.patterns[0][1] == [list(p) for p in SQUARE]
    edit = result["edits"][0]
    assert edit["verified"] and edit["moved_points"] == 3 and edit["substeps"] == 3


def test_morph_refuses_topology_change_and_self_intersection_before_writing():
    api = FakePatternApi([("A", SQUARE)])
    wrong_count = authoring_edits.execute(
        "morph_patterns",
        {"edits": [{"pattern_name": "A", "points": [[0, 0], [1, 0], [1, 1]]}]},
        loader({"pattern_api": api}),
    )
    bow_tie = authoring_edits.execute(
        "morph_patterns",
        {"edits": [{"pattern_name": "A", "points": [[0, 0], [100, 100], [100, 0], [0, 100]]}]},
        loader({"pattern_api": api}),
    )
    for result in (wrong_count, bow_tie):
        assert result["status"] == "precondition_failed" and result["retry_safe"]
    assert api.moves == 0


def test_morph_translated_small_square_checks_each_native_polygon():
    square = [(0, 0), (10, 0), (10, 10), (0, 10)]

    class CheckingApi(FakePatternApi):
        def MovePatternPoint(self, index, point, x, y):
            super().MovePatternPoint(index, point, x, y)
            assert authoring_edits._safe_polygon(self.patterns[index][1], 1)

    api = CheckingApi([("A", square)])
    target = [[x + 20, y] for x, y in square]
    result = authoring_edits.execute(
        "morph_patterns",
        {"edits": [{"pattern_name": "A", "points": target}]},
        loader({"pattern_api": api}),
    )
    assert result["status"] == "ok", result
    assert api.patterns[0][1] == target


def test_morph_budget_rejects_without_enlarging_step():
    import pytest

    with pytest.raises(ValueError, match="budget"):
        authoring_edits.plan_safe_point_moves(
            SQUARE, [(x + 10000, y) for x, y in SQUARE], {"max_step_mm": 40}, budget=20
        )


def test_morph_collinear_overlap_rejected_before_native_entry():
    api = FakePatternApi([("A", SQUARE)])
    result = authoring_edits.execute(
        "morph_patterns",
        {"edits": [{"pattern_name": "A", "points": [[0, 0], [100, 0], [50, 0], [0, 100]]}]},
        loader({"pattern_api": api}),
    )
    assert result["status"] == "precondition_failed" and api.moves == 0


def test_morph_readback_mismatch_stops_remaining_moves():
    class DriftingApi(FakePatternApi):
        def MovePatternPoint(self, index, point, x, y):
            super().MovePatternPoint(index, point, x + 1, y)

    api = DriftingApi([("A", SQUARE)])
    result = authoring_edits.execute(
        "morph_patterns",
        {"edits": [{"pattern_name": "A", "points": [[x + 20, y] for x, y in SQUARE]}]},
        loader({"pattern_api": api}),
    )
    assert result["status"] == "unknown_outcome" and api.moves == 1


def test_morph_curved_outline_refused_before_move():
    class CurvedApi(FakePatternApi):
        def GetPatternInputInformation(self, index):
            value = json.loads(super().GetPatternInputInformation(index))
            value["Pattern InputInformation"][0]["LineList"] = [{"Line type": "Curve type"}]
            return json.dumps(value)

    api = CurvedApi([("A", SQUARE)])
    result = authoring_edits.execute(
        "morph_patterns",
        {"edits": [{"pattern_name": "A", "points": SQUARE}]},
        loader({"pattern_api": api}),
    )
    assert result["status"] == "precondition_failed" and api.moves == 0


def test_morph_sewn_pattern_refused_before_move():
    class SewnApi(FakePatternApi):
        def GetSeamlinePairGroupListInPattern(self, index):
            return [0]

    api = SewnApi([("A", SQUARE)])
    result = authoring_edits.execute(
        "morph_patterns",
        {"edits": [{"pattern_name": "A", "points": SQUARE}]},
        loader({"pattern_api": api}),
    )
    assert result["status"] == "precondition_failed" and api.moves == 0


def test_delete_by_name_confirms_surviving_catalog():
    api = FakePatternApi([("A", SQUARE), ("B", SQUARE), ("C", SQUARE), ("D", SQUARE)])
    result = authoring_edits.execute(
        "delete_patterns", {"names": ["B", "D"]}, loader({"pattern_api": api})
    )
    assert result["status"] == "ok", result
    assert [p[0] for p in api.patterns] == ["A", "C"]
    assert result["deleted"] == ["D", "B"] and result["count_after"] == 2


def test_delete_refuses_ambiguous_or_missing_names_without_deleting():
    api = FakePatternApi([("A", SQUARE), ("A", SQUARE), ("B", SQUARE)])
    for names in (["A"], ["Z"], ["B", "B"]):
        result = authoring_edits.execute(
            "delete_patterns", {"names": names}, loader({"pattern_api": api})
        )
        assert result["status"] == "precondition_failed"
    assert len(api.patterns) == 3


def test_bounds_from_temporary_garment_export(monkeypatch, tmp_path):
    class Option:
        bExportGarment = False
        bExportAvatar = True
        bSingleObject = True
        scale = 0.001

    class ApiTypes:
        ImportExportOption = Option

    class ExportApi:
        def ExportOBJW(self, path, option):
            assert option.bExportAvatar is False and option.scale == 1.0
            Path(path).write_text(
                "v 0 0 0\nv 10 20 30\nv -5 1 2\nv 1 1 1\n"
                "g Boot / L vamp\nf 1 2 3\ng Top / collar\nf 2 3 4\n"
            )
            return [path]

    result = authoring_edits.execute(
        "pattern_bounds_3d",
        {"name_prefix": "Boot"},
        loader({"export_api": ExportApi(), "ApiTypes": ApiTypes}),
    )
    assert result["status"] == "ok", result
    assert result["patterns"] == {"Boot / L vamp": {"min": [-5, 0, 0], "max": [10, 20, 30]}}
    assert result["units"] is None and result["axes"] is None
    assert result["coordinate_provenance"]["availability"] == "unqualified"
    assert result["group_identity"] == "exported_obj_name_not_native_pattern_binding"


def test_obj_bounds_preserves_precision_and_rejects_nonfinite_or_zero_index(tmp_path):
    import pytest

    path = tmp_path / "bounds.obj"
    path.write_text("v 0.001 0 0\nv 1 0 0\nv 0 1 0\ng panel\nf 1 2 3\n")
    assert authoring_edits._obj_bounds(path)["panel"]["min"][0] == 0
    assert authoring_edits._obj_bounds(path)["panel"]["max"][0] == 1
    path.write_text("v 0.001 0 0\nv 0.002 1 0\nv 0.003 0 1\ng panel\nf 1 2 3\n")
    assert authoring_edits._obj_bounds(path)["panel"]["min"][0] == 0.001
    assert authoring_edits._obj_bounds(path)["panel"]["max"][0] == 0.003
    for bad in (
        "v nan 0 0\nv 1 0 0\nv 0 1 0\ng panel\nf 1 2 3\n",
        "v 0 0 0\nv 1 0 0\nv 0 1 0\ng panel\nf 0 2 3\n",
    ):
        path.write_text(bad)
        with pytest.raises(ValueError):
            authoring_edits._obj_bounds(path)


def test_unknown_arguments_are_rejected():
    result = authoring_edits.execute("delete_patterns", {"names": ["A"], "force": True}, loader({}))
    assert result["status"] == "precondition_failed" and "force" in result["error"]


def test_batch_edit_accepts_boolean_pattern_switches_only():
    import pytest

    from marvd_mcp.batch_edit import _steps

    def step(function, value):
        return {
            "step_id": function,
            "module": "pattern_api",
            "function": function,
            "args": [3, value],
            "expected_name": "Boot / L vamp",
        }

    assert (
        len(
            _steps(
                [
                    step("SetPatternFreeze", True),
                    step("SetPatternHide3D", False),
                    step("SetPatternStrengthen", True),
                ]
            )
        )
        == 3
    )
    with pytest.raises(ValueError, match="true or false"):
        _steps([step("SetPatternFreeze", 1)])
