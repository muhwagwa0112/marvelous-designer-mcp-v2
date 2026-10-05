"""Offline contract tests for shared/authoring_operations (fake native modules only)."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from marvd_mcp.shared import authoring_operations as ops


class Options:
    """Stand-in for ApiTypes.ImportExportOption with the documented public fields."""

    def __init__(self):
        for field in (
            "ImportObjectType",
            "bAdd",
            "bAddArrangementPoints",
            "bAutoTranslate",
            "bMoveGarment",
            "scale",
            "axisX",
            "axisY",
            "axisZ",
            "bInvertX",
            "bInvertY",
            "bInvertZ",
        ):
            setattr(self, field, None)


def make_import_native(*, result=True, add_style=True, avatar_names=None, raises=None):
    state = {
        "styles": [{"Index": 0, "Name": "Existing"}],
        "avatars": list(avatar_names or ["Female"]),
        "calls": [],
    }

    def import_file(path, options):
        state["calls"].append((path, options))
        if add_style:
            state["styles"].append({"Index": 7, "Name": "Boots"})
        if raises:
            raise RuntimeError(raises)
        return result

    modules = {
        "import_api": SimpleNamespace(ImportFileW=import_file),
        "utility_api": SimpleNamespace(
            GetTrimStyleListWithIndex=lambda: json.dumps(state["styles"])
        ),
        "ApiTypes": SimpleNamespace(ImportExportOption=Options),
        "export_api": SimpleNamespace(
            GetAvatarCount=lambda: len(state["avatars"]),
            GetAvatarNameList=lambda: list(state["avatars"]),
        ),
    }
    return state, modules.__getitem__


def write_obj(tmp_path, mtl_body="newmtl a\nmap_Kd -s 1 1 tex.png\n", texture=True):
    obj = tmp_path / "boots.obj"
    obj.write_text("# test\nmtllib boots.mtl\nv 0 0 0\nf 1 1 1\n", encoding="utf-8")
    (tmp_path / "boots.mtl").write_text(mtl_body, encoding="utf-8")
    if texture:
        (tmp_path / "tex.png").write_bytes(b"png")
    return obj


def test_unknown_operation_and_arguments_are_preflight_failures():
    result = ops.execute("nope", {}, lambda name: pytest.fail("no native access"))
    assert result["status"] == "precondition_failed"
    assert result["native_started"] is False and result["success_scope"] == "not_confirmed"
    result = ops.execute("arrangement_context", {"x": 1}, lambda name: pytest.fail("native"))
    assert "Unknown workflow arguments: x" in result["error"]
    result = ops.execute("import_obj_trim", [], lambda name: pytest.fail("native"))
    assert result["reason_code"] == "AUTHORING_PRECONDITION_FAILED"


@pytest.mark.parametrize(
    "kwargs",
    [
        {"path": "relative/boots.obj"},
        {"path": "C:/assets/boots.fbx"},
        {"path": ""},
        {"path": None},
    ],
)
def test_import_obj_trim_requires_absolute_obj_path(kwargs):
    result = ops.execute("import_obj_trim", kwargs, lambda name: pytest.fail("native"))
    assert result["status"] == "precondition_failed" and result["native_started"] is False


@pytest.mark.parametrize("scale", [0, -1.0, float("nan"), float("inf"), True, "1"])
def test_import_obj_trim_rejects_invalid_scale(tmp_path, scale):
    obj = write_obj(tmp_path)
    result = ops.execute(
        "import_obj_trim", {"path": str(obj), "scale": scale}, lambda n: pytest.fail("native")
    )
    assert result["status"] == "precondition_failed"


def test_import_obj_trim_missing_texture_blocks_import(tmp_path):
    obj = write_obj(tmp_path, texture=False)
    state, load = make_import_native()
    result = ops.execute("import_obj_trim", {"path": str(obj)}, load)
    assert result["status"] == "precondition_failed" and not state["calls"]
    assert result["missing_dependencies"] == [str((tmp_path / "tex.png").resolve())]


def test_import_obj_trim_missing_mtl_blocks_import(tmp_path):
    obj = tmp_path / "boots.obj"
    obj.write_text("mtllib absent.mtl\n", encoding="utf-8")
    state, load = make_import_native()
    result = ops.execute("import_obj_trim", {"path": str(obj)}, load)
    assert result["status"] == "precondition_failed" and not state["calls"]
    assert [row["kind"] for row in result["dependencies"]] == ["obj", "mtl"]


def test_import_obj_trim_success_is_catalog_scoped(tmp_path):
    obj = write_obj(tmp_path)
    state, load = make_import_native()
    result = ops.execute("import_obj_trim", {"path": str(obj), "scale": 10}, load)
    assert result["status"] == "ok", result
    assert result["evidence"] == "trim_style_catalog_creation"
    assert result["success_scope"] == "trim_style_catalog_only"
    assert result["styles_added"] == [{"Index": 7, "Name": "Boots"}]
    assert result["instance_verified"] is False and result["placement_verified"] is False
    path, options = state["calls"][0]
    assert path == str(obj.resolve())
    assert options.ImportObjectType == 1 and options.bAdd is True
    assert options.bAddArrangementPoints is False and options.scale == 10.0
    kinds = [row["kind"] for row in result["dependencies"]]
    assert kinds == ["obj", "mtl", "texture"]


def test_import_obj_trim_tolerates_legacy_codepage_text(tmp_path):
    obj = write_obj(tmp_path)
    # cp949 group name: not UTF-8, but irrelevant to dependency resolution.
    obj.write_bytes("g 바지\nmtllib boots.mtl\n".encode("cp949"))
    _, load = make_import_native()
    result = ops.execute("import_obj_trim", {"path": str(obj)}, load)
    assert result["status"] == "ok", result


def test_import_obj_trim_mtllib_with_spaces_and_continuation(tmp_path):
    obj = tmp_path / "boots.obj"
    obj.write_text("mtllib my \\\nboots.mtl\n", encoding="utf-8")
    (tmp_path / "my boots.mtl").write_text("Kd 1 1 1\n", encoding="utf-8")
    _, load = make_import_native()
    result = ops.execute("import_obj_trim", {"path": str(obj)}, load)
    assert result["status"] == "ok", result
    assert result["dependencies"][1]["path"] == str((tmp_path / "my boots.mtl").resolve())


def test_import_obj_trim_rejects_unknown_texture_option(tmp_path):
    obj = write_obj(tmp_path, mtl_body="map_Kd -bogus tex.png\n")
    state, load = make_import_native()
    result = ops.execute("import_obj_trim", {"path": str(obj)}, load)
    assert result["status"] == "precondition_failed" and not state["calls"]
    assert "Unsupported MTL texture option" in result["error"]


def test_import_obj_trim_native_false_is_error_with_observation(tmp_path):
    obj = write_obj(tmp_path)
    _, load = make_import_native(result=False, add_style=False)
    result = ops.execute("import_obj_trim", {"path": str(obj)}, load)
    assert result["status"] == "error" and result["reason_code"] == "IMPORT_NATIVE_FALSE"
    assert result["native_started"] is True and result["changed"] is False


def test_import_obj_trim_native_exception_is_unknown_outcome(tmp_path):
    obj = write_obj(tmp_path)
    _, load = make_import_native(raises="boom")
    result = ops.execute("import_obj_trim", {"path": str(obj)}, load)
    assert result["status"] == "unknown_outcome"
    assert result["reason_code"] == "IMPORT_NATIVE_EXCEPTION"
    assert result["mutation_state"] == "observed" and result["changed"] is True


def test_import_obj_trim_true_without_catalog_change_is_unconfirmed(tmp_path):
    obj = write_obj(tmp_path)
    _, load = make_import_native(add_style=False)
    result = ops.execute("import_obj_trim", {"path": str(obj)}, load)
    assert result["status"] == "unknown_outcome"
    assert result["reason_code"] == "TRIM_STYLE_CREATION_UNCONFIRMED"


def test_import_obj_trim_avatar_change_is_error(tmp_path):
    obj = write_obj(tmp_path)
    state, load = make_import_native()
    original = load("import_api").ImportFileW

    def import_file(path, options):
        state["avatars"].append("Boots")
        return original(path, options)

    modules = {
        "import_api": SimpleNamespace(ImportFileW=import_file),
        **{name: load(name) for name in ("utility_api", "ApiTypes", "export_api")},
    }
    result = ops.execute("import_obj_trim", {"path": str(obj)}, modules.__getitem__)
    assert result["status"] == "error" and result["reason_code"] == "IMPORT_AVATAR_CHANGED"


def test_import_obj_trim_rejects_unretained_option(tmp_path):
    obj = write_obj(tmp_path)
    state, load = make_import_native()

    class Sticky(Options):
        def __setattr__(self, key, value):
            super().__setattr__(key, 0 if key == "ImportObjectType" else value)

    modules = {
        "ApiTypes": SimpleNamespace(ImportExportOption=Sticky),
        **{name: load(name) for name in ("utility_api", "import_api", "export_api")},
    }
    result = ops.execute("import_obj_trim", {"path": str(obj)}, modules.__getitem__)
    assert result["status"] == "precondition_failed" and not state["calls"]
    assert "not retained: ImportObjectType" in result["error"]


def test_duplicate_trim_style_index_is_rejected(tmp_path):
    obj = write_obj(tmp_path)
    state, load = make_import_native()
    state["styles"].append({"Index": 0, "Name": "Dup"})
    result = ops.execute("import_obj_trim", {"path": str(obj)}, load)
    assert result["status"] == "precondition_failed" and not state["calls"]


def test_texture_reference_options():
    assert ops._texture_reference(["-o", "1", "2", "tex.png"]) == "tex.png"
    assert ops._texture_reference(["-mm", "0", "1", "-clamp", "on", "a", "b.png"]) == "a b.png"
    with pytest.raises(ValueError, match="numeric"):
        ops._texture_reference(["-s", "x.png"])
    with pytest.raises(ValueError, match="no filename"):
        ops._texture_reference(["-bm", "1"])


# ---------------------------------------------------------------- arrangement


def make_arrangement_native(*, rows=None, names=("Front", "Back"), returns=None, readback=True):
    state = {
        "rows": [
            {"ArrangementName": "Body_Front", "ArrangementIndex": "3"},
            {"ArrangementName": "Body_Back", "ArrangementIndex": 4},
        ]
        if rows is None
        else rows,
        "names": list(names),
        "meta": {"ArrangementName": "None"},
        "calls": [],
    }
    returns = returns or {}

    def setter(method):
        def call(*args):
            state["calls"].append((method, list(args)))
            if method == "SetArrangement":
                state["meta"] = {"ArrangementName": "set", "index": args[1]}
            return returns.get(method)

        return call

    pattern = SimpleNamespace(
        GetArrangementList=lambda: [dict(row) for row in state["rows"]],
        GetPatternCount=lambda: len(state["names"]),
        GetPatternPieceName=lambda i: state["names"][i],
        **{
            name: setter(name)
            for name in (
                "SetArrangement",
                "SetArrangementOrientation",
                "SetArrangementPosition",
                "SetArrangementShapeStyle",
            )
        },
    )
    if readback:
        pattern.GetArrangementOfPattern = lambda i: dict(state["meta"])
    modules = {
        "pattern_api": pattern,
        "export_api": SimpleNamespace(
            GetAvatarCount=lambda: 1,
            GetAvatarNameList=lambda: ["Female"],
        ),
    }
    return state, modules.__getitem__


def arrange_kwargs(**overrides):
    kwargs = {
        "pattern_index": 0,
        "pattern_name": "Front",
        "arrangement_name": "Body_Front",
        "position": [10, -5, 20],
        "orientation": 90,
        "shape": "Curved",
    }
    kwargs.update(overrides)
    return kwargs


def test_arrangement_context_reports_fingerprint_and_owner_caveat():
    _, load = make_arrangement_native()
    result = ops.execute("arrangement_context", {}, load)
    assert result["status"] == "ok" and result["supported"] is True
    assert result["owner_verified"] is False
    assert result["catalog_fingerprint"] == ops._fingerprint(result["arrangements"])
    assert result["avatars"]["count"] == 1 and result["changed"] is False


def test_arrangement_context_empty_catalog_is_unsupported():
    _, load = make_arrangement_native(rows=[])
    result = ops.execute("arrangement_context", {}, load)
    assert result["status"] == "precondition_failed"
    assert result["reason_code"] == "ARRANGEMENT_CATALOG_EMPTY_UNSUPPORTED"


def test_avatar_getter_failure_is_not_fabricated_as_empty():
    _, load = make_arrangement_native()

    def loader(name):
        if name == "export_api":
            raise ImportError("no export_api")
        return load(name)

    result = ops.execute("arrangement_context", {}, loader)
    assert result["avatars"]["count"] is None and result["avatars"]["names"] is None
    assert "export_api" in result["avatars"]["errors"]


def test_arrange_pattern_success_alternates_shape_then_applies_requested():
    state, load = make_arrangement_native()
    fingerprint = ops.execute("arrangement_context", {}, load)["catalog_fingerprint"]
    result = ops.execute(
        "arrange_pattern", arrange_kwargs(expected_catalog_fingerprint=fingerprint), load
    )
    assert result["status"] == "ok", result
    assert result["arrangement_index"] == 3
    assert state["calls"] == [
        ("SetArrangement", [0, 3]),
        ("SetArrangementOrientation", [0, 90]),
        ("SetArrangementPosition", [0, 10, -5, 20]),
        ("SetArrangementShapeStyle", [0, "Flat"]),
        ("SetArrangementShapeStyle", [0, "Curved"]),
    ]
    assert result["changed"] is True and result["effect_state"] == "unknown"
    assert result["mutation_state"] == "calls_completed_effect_unverified"
    assert result["placement_verified"] is False
    assert result["identity_readback"]["matches"] is True


@pytest.mark.parametrize(
    "overrides",
    [
        {"position": [1, 2]},
        {"position": [1, 2, 3.5]},
        {"position": "1,2,3"},
        {"orientation": 1.0},
        {"orientation": True},
        {"shape": "flat"},
        {"pattern_index": -1},
        {"pattern_name": ""},
        {"arrangement_name": None},
        {"expected_catalog_fingerprint": ""},
        {"pattern_index": 5},
        {"pattern_name": "Back"},
        {"arrangement_name": "Missing"},
        {"expected_catalog_fingerprint": "0" * 64},
    ],
)
def test_arrange_pattern_preflight_failures_never_mutate(overrides):
    state, load = make_arrangement_native()
    result = ops.execute("arrange_pattern", arrange_kwargs(**overrides), load)
    assert result["status"] == "precondition_failed", result
    assert result["native_started"] is False and state["calls"] == []


def test_arrange_pattern_rejects_duplicate_pattern_names_and_indices():
    state, load = make_arrangement_native(names=("Front", "Front"))
    result = ops.execute("arrange_pattern", arrange_kwargs(), load)
    assert result["status"] == "precondition_failed" and not state["calls"]
    rows = [
        {"ArrangementName": "Body_Front", "ArrangementIndex": 3},
        {"ArrangementName": "Other", "ArrangementIndex": "3"},
    ]
    state, load = make_arrangement_native(rows=rows)
    result = ops.execute("arrange_pattern", arrange_kwargs(), load)
    assert "shared by multiple" in result["error"] and not state["calls"]


def test_arrange_pattern_empty_catalog_is_unsupported_without_mutation():
    state, load = make_arrangement_native(rows=[])
    result = ops.execute("arrange_pattern", arrange_kwargs(), load)
    assert result["reason_code"] == "ARRANGEMENT_CATALOG_EMPTY_UNSUPPORTED"
    assert not state["calls"]


def test_arrange_pattern_false_step_stops_and_keeps_steps():
    state, load = make_arrangement_native(returns={"SetArrangementOrientation": False})
    result = ops.execute("arrange_pattern", arrange_kwargs(), load)
    assert result["status"] == "error" and result["reason_code"] == "ARRANGEMENT_NATIVE_FALSE"
    assert [step["method"] for step in result["steps"]] == [
        "SetArrangement",
        "SetArrangementOrientation",
    ]
    assert len(state["calls"]) == 2 and result["changed"] is True
    assert result["retry_safe"] is False and result["success_scope"] == "not_confirmed"


def test_arrange_pattern_undocumented_return_is_unknown_outcome():
    state, load = make_arrangement_native(returns={"SetArrangement": 1})
    result = ops.execute("arrange_pattern", arrange_kwargs(), load)
    assert result["status"] == "unknown_outcome"
    assert result["reason_code"] == "NATIVE_EFFECT_UNKNOWN"
    assert len(state["calls"]) == 1 and "arrangement_after" in result


def test_arrange_pattern_without_readback_keeps_caveat():
    _, load = make_arrangement_native(readback=False)
    result = ops.execute("arrange_pattern", arrange_kwargs(), load)
    assert result["status"] == "ok" and result["changed"] is False
    assert any("readback is unavailable" in caveat for caveat in result["caveats"])


def test_arrange_pattern_identity_change_after_calls_is_unknown_outcome():
    state, load = make_arrangement_native()
    original = load("pattern_api").SetArrangementShapeStyle

    def rename(*args):
        state["names"][0] = "Renamed"
        return original(*args)

    load("pattern_api").SetArrangementShapeStyle = rename
    result = ops.execute("arrange_pattern", arrange_kwargs(), load)
    assert result["status"] == "unknown_outcome"
    assert result["reason_code"] == "PATTERN_IDENTITY_CHANGED"
