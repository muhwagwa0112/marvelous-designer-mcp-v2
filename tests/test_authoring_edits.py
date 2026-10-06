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
