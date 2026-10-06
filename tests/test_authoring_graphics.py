"""Offline contract tests for shared/authoring_graphics and shared/graphic_catalog."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from marvd_mcp.shared import authoring_graphics as graphics
from marvd_mcp.shared.graphic_catalog import (
    catalog_addition,
    graphic_face,
    graphic_json_status,
    parse_style_catalog,
)


def make_native(*, v2=True, version=(2026, 1, 149), add_result=None, add_item=True):
    state = {
        "styles": [{"Index": 0, "Name": "Logo"}, {"Index": 5, "Name": "Unused"}],
        "quantity": 2,
        "patterns": ["Front", "Back"],
        "calls": [],
    }

    def add(*args):
        state["calls"].append(("add", args))
        if add_item:
            state["quantity"] += 1
        if add_result is not None:
            return add_result
        return json.dumps({"status": "Success"}) if v2 else True

    def import_image(path):
        state["calls"].append(("import", path))
        state["styles"].append({"Index": 9, "Name": "Imported"})
        return True

    utility = SimpleNamespace(
        GetGraphicStyleListWithIndex=lambda: json.dumps(state["styles"]),
        GetTotalGraphicItemQuantity=lambda: state["quantity"],
        GetMajorVersion=lambda: version[0],
        GetMinorVersion=lambda: version[1],
        GetPatchVersion=lambda: version[2],
    )
    if v2:
        utility.AddGraphicStyleToPatternV2 = add
    else:
        utility.AddGraphicStyleToPattern = add
    modules = {
        "utility_api": utility,
        "pattern_api": SimpleNamespace(
            GetPatternCount=lambda: len(state["patterns"]),
            GetPatternPieceName=lambda i: state["patterns"][i],
        ),
        "import_api": SimpleNamespace(ImportGraphicStyleFromImage=import_image),
    }
    return state, modules.__getitem__


def placement(**overrides):
    kwargs = {
        "pattern_index": 1,
        "expected_pattern_name": "Back",
        "x": 1,
        "y": 2.5,
        "width": 30,
        "height": 20.0,
        "rotation": 45,
        "z_offset": 0.5,
        "style_index": 5,
        "expected_style_name": "Unused",
        "face_raw": 2,
    }
    kwargs.update(overrides)
    return {key: value for key, value in kwargs.items() if value is not ...}


def test_list_graphic_styles_reads_indexed_catalog():
    _, load = make_native()
    result = graphics.execute("list_graphic_styles", {}, load)
    assert result["status"] == "ok" and result["changed"] is False
    assert result["success_scope"] == "graphic_style_catalog"
    assert result["result"]["styles"] == [
        {"index": 0, "name": "Logo"},
        {"index": 5, "name": "Unused"},
    ]
    assert "MD2026.1.149" in result["result"]["known_face_mappings"]


def test_list_graphic_styles_rejects_arguments_and_bad_catalog():
    _, load = make_native()
    result = graphics.execute("list_graphic_styles", {"x": 1}, load)
    assert result["status"] == "precondition_failed" and result["retry_safe"] is True
    assert result["success_scope"] == "not_confirmed"
    state, load = make_native()
    state["styles"].append({"Index": 0, "Name": "Duplicate"})
    result = graphics.execute("list_graphic_styles", {}, load)
    assert result["status"] == "precondition_failed"
    assert result["native_started"] is True


def test_unknown_workflow_and_non_dict_arguments():
    assert graphics.execute("nope", {}, None)["reason_code"] == "GRAPHIC_WORKFLOW_UNAVAILABLE"
    assert graphics.execute("place_graphic", [], None)["reason_code"] == (
        "GRAPHIC_ARGUMENTS_INVALID"
    )


def test_place_graphic_by_style_with_v2_json_status():
    state, load = make_native()
    result = graphics.execute("place_graphic", placement(), load)
    assert result["status"] == "ok", result
    assert result["effect_state"] == "applied" and result["changed_verified"] is True
    assert result["success_scope"] == "graphic_item_count_and_style_identity"
    assert result["result"]["placement_verified"] is False
    assert state["calls"] == [("add", (1, 5, 1.0, 2.5, 30.0, 20.0, 2, 0.5, 45.0))]


def test_place_graphic_legacy_bool_route():
    state, load = make_native(v2=False)
    result = graphics.execute("place_graphic", placement(), load)
    assert result["status"] == "ok"
    assert result["result"]["native_function"] == "AddGraphicStyleToPattern"


@pytest.mark.parametrize(
    "returned",
    [json.dumps({"status": "Error"}), "not json", json.dumps(["Success"]), True],
)
def test_place_graphic_v2_non_success_status_is_unknown_outcome(returned):
    state, load = make_native(add_result=returned)
    result = graphics.execute("place_graphic", placement(), load)
    assert result["status"] == "unknown_outcome"
    assert result["reason_code"] == "GRAPHIC_PLACEMENT_READBACK_FAILED_NO_REPLAY"
    assert result["retry_safe"] is False and result["success_scope"] == "not_confirmed"
    assert len(state["calls"]) == 1


def test_place_graphic_without_quantity_delta_is_unknown_outcome():
    _, load = make_native(add_item=False)
    result = graphics.execute("place_graphic", placement(), load)
    assert result["status"] == "unknown_outcome"
    assert result["changed"] is True and result["changed_verified"] is False
    assert result["effect_state"] == "unknown"


@pytest.mark.parametrize(
    "overrides",
    [
        {"x": ...},
        {"extra": 1},
        {"x": float("nan")},
        {"rotation": True},
        {"width": 0},
        {"height": -1},
        {"pattern_index": -1},
        {"pattern_index": 16384},
        {"expected_pattern_name": ""},
        {"face_raw": 3},
        {"face_raw": True},
        {"face_raw": 1, "face": "front"},
        {"face_raw": 1, "face_mapping": "MD2026.1.149"},
        {"face_raw": ..., "face": "front"},
        {"face_raw": ..., "face": "front", "face_mapping": "MD2025"},
        {"face_raw": ..., "face": 1, "face_mapping": "MD2026.1.149"},
        {"face_raw": ...},
        {"style_index": ...},
        {"expected_style_name": ...},
        {"image_path": "relative.png"},
    ],
)
def test_place_graphic_argument_contract_rejects_before_native(overrides):
    result = graphics.execute(
        "place_graphic", placement(**overrides), lambda name: pytest.fail("native")
    )
    assert result["status"] == "precondition_failed", result
    assert result["native_started"] is False and result["retry_safe"] is True


def test_place_graphic_ambiguous_source_is_rejected(tmp_path):
    image = tmp_path / "logo.png"
    image.write_bytes(b"png")
    result = graphics.execute(
        "place_graphic", placement(image_path=str(image)), lambda name: pytest.fail("native")
    )
    assert result["reason_code"] == "GRAPHIC_SOURCE_AMBIGUOUS"


def test_place_graphic_missing_image_has_stable_reason_code(tmp_path):
    result = graphics.execute(
        "place_graphic",
        placement(style_index=..., expected_style_name=..., image_path=str(tmp_path / "x.png")),
        lambda name: pytest.fail("native"),
    )
    assert result["status"] == "precondition_failed"
    assert result["reason_code"] == "GRAPHIC_IMAGE_FILE_REQUIRED"


def test_place_graphic_semantic_face_requires_observed_build():
    state, load = make_native()
    kwargs = placement(face_raw=..., face="front", face_mapping="MD2026.1.149")
    result = graphics.execute("place_graphic", kwargs, load)
    assert result["status"] == "ok"
    assert state["calls"][0][1][6] == 1
    state, load = make_native(version=(2025, 2, 0))
    result = graphics.execute("place_graphic", kwargs, load)
    assert result["reason_code"] == "GRAPHIC_FACE_MAPPING_BUILD_MISMATCH_USE_FACE_RAW"
    assert not state["calls"] and result["mutation_started"] is False


def test_place_graphic_face_mapping_is_honoured_only_on_its_own_build():
    later = placement(face_raw=..., face="back", face_mapping="MD2026.1.219")
    state, load = make_native(version=(2026, 1, 219))
    result = graphics.execute("place_graphic", later, load)
    assert result["status"] == "ok" and state["calls"][0][1][6] == 2
    # A mapping verified on another build is refused, even if the table looks the same.
    state, load = make_native(version=(2026, 1, 219))
    old = placement(face_raw=..., face="back", face_mapping="MD2026.1.149")
    result = graphics.execute("place_graphic", old, load)
    assert result["reason_code"] == "GRAPHIC_FACE_MAPPING_BUILD_MISMATCH_USE_FACE_RAW"
    assert not state["calls"]


def test_place_graphic_identity_checks_prevent_mutation():
    state, load = make_native()
    result = graphics.execute("place_graphic", placement(expected_pattern_name="Front"), load)
    assert result["reason_code"] == "GRAPHIC_PATTERN_IDENTITY_CHANGED" and not state["calls"]
    result = graphics.execute("place_graphic", placement(expected_style_name="Logo"), load)
    assert result["reason_code"] == "GRAPHIC_STYLE_IDENTITY_CHANGED" and not state["calls"]
    result = graphics.execute("place_graphic", placement(pattern_index=2), load)
    assert result["reason_code"] == "GRAPHIC_PATTERN_TARGET_STALE" and not state["calls"]


def test_place_graphic_from_image_imports_then_places_new_style(tmp_path):
    image = tmp_path / "logo.png"
    image.write_bytes(b"png")
    state, load = make_native()
    kwargs = placement(style_index=..., expected_style_name=..., image_path=str(image))
    result = graphics.execute("place_graphic", kwargs, load)
    assert result["status"] == "ok", result
    assert [call[0] for call in state["calls"]] == ["import", "add"]
    assert state["calls"][1][1][1] == 9
    assert result["result"]["style_name"] == "Imported"


def test_place_graphic_ambiguous_import_never_places(tmp_path):
    image = tmp_path / "logo.png"
    image.write_bytes(b"png")
    state, load = make_native()

    def import_twice(path):
        state["styles"] += [{"Index": 9, "Name": "A"}, {"Index": 10, "Name": "B"}]
        return True

    load("import_api").ImportGraphicStyleFromImage = import_twice
    kwargs = placement(style_index=..., expected_style_name=..., image_path=str(image))
    result = graphics.execute("place_graphic", kwargs, load)
    assert result["status"] == "unknown_outcome"
    assert result["reason_code"] == "GRAPHIC_IMPORT_NOT_UNAMBIGUOUS_NO_REPLAY"
    assert result["effect_state"] == "partial" and not state["calls"]


def test_place_graphic_missing_native_function_is_precondition():
    state, load = make_native()
    del load("utility_api").AddGraphicStyleToPatternV2
    result = graphics.execute("place_graphic", placement(), load)
    assert result["reason_code"] == ("GRAPHIC_NATIVE_FUNCTION_UNAVAILABLE:AddGraphicStyleToPattern")


# ------------------------------------------------------------- graphic_catalog


def test_graphic_face_rules():
    assert [graphic_face(value) for value in (0, 1, 2)] == [0, 1, 2]
    assert graphic_face("back", "MD2026.1.149") == 2
    for value, mapping in ((3, None), (True, None), ("front", None), ("front", "MD2025")):
        with pytest.raises(ValueError):
            graphic_face(value, mapping)


def test_parse_style_catalog_uses_index_not_position():
    assert parse_style_catalog('[{"Index": 4, "Name": "A"}]') == {4: "A"}
    for raw in (
        [],
        "{}",
        '[{"Index": "1", "Name": "A"}]',
        '[{"Index": 1, "Name": ""}]',
        '[{"Index": 1, "Name": "A"}, {"Index": 1, "Name": "B"}]',
        '[{"Index": 16384, "Name": "A"}]',
    ):
        with pytest.raises(ValueError):
            parse_style_catalog(raw)


def test_catalog_addition_requires_one_new_entry_and_surviving_identities():
    assert catalog_addition({0: "A"}, {0: "A", 3: "B"})["style_index"] == 3
    renamed = catalog_addition({0: "A"}, {0: "Z", 3: "B"})
    assert renamed["matched"] is False and renamed["ambiguous"] is True
    assert catalog_addition({0: "A"}, {0: "A"})["ambiguous"] is False


def test_graphic_json_status():
    assert graphic_json_status('{"status": "Success"}') == "Success"
    for value in (None, True, "", "x", '{"status": 1}', "[]"):
        assert graphic_json_status(value) is None
