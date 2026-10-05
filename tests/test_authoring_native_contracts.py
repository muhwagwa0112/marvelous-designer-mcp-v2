"""Offline tests: bounded native DTO serialization, JSON status rule, V2 bindings, dispatcher."""

from __future__ import annotations

import ast
import json
import sys
import types
from pathlib import Path

import pytest

from marvd_mcp.advanced_primitive_profiles import FAMILIES, advanced_primitive_bindings
from marvd_mcp.contracts.return_rules import evaluate_api_return
from marvd_mcp.manifest import CapabilityRegistry
from marvd_mcp.shared import native_dto

ROOT = Path(__file__).resolve().parents[1]


# ------------------------------------------------------------------ native_dto


def install_api_types(monkeypatch):
    class CloApiRgb:
        R = property(lambda self: 10)
        G = property(lambda self: 20)

        @property
        def B(self):
            raise RuntimeError("native getter failed")

        def __repr__(self):  # must never be invoked by serialization
            raise AssertionError("custom repr called")

    class CloApiGraphicPosition:
        x = property(lambda self: 1.5)
        y = property(lambda self: CloApiRgb())

    module = types.ModuleType("ApiTypes")
    module.CloApiRgb = CloApiRgb
    module.CloApiGraphicPosition = CloApiGraphicPosition
    monkeypatch.setitem(sys.modules, "ApiTypes", module)
    return module


def test_serialize_expands_only_exact_installed_dto(monkeypatch):
    api = install_api_types(monkeypatch)
    result = native_dto.serialize(api.CloApiGraphicPosition())
    assert result == {
        "$type": "CloApiGraphicPosition",
        "fields": {
            "x": 1.5,
            "y": {
                "$type": "CloApiRgb",
                "fields": {"R": 10, "G": 20},
                "$field_errors": {"B": "RuntimeError"},
            },
        },
    }

    class CloApiRgb:  # same spelling, different class: stays opaque
        R = property(lambda self: pytest.fail("getter read"))

    opaque = native_dto.serialize(CloApiRgb())
    assert opaque["$type"] == "CloApiRgb" and "fields" not in opaque


def test_public_data_fields_does_not_construct(monkeypatch):
    api = install_api_types(monkeypatch)
    api.CloApiRgb.__init__ = lambda self: pytest.fail("constructed")
    assert native_dto.public_data_fields(api.CloApiRgb) == ("B", "G", "R")


def test_serialize_scalars_bytes_and_containers():
    value = {"a": [1, 2.5, None, True, "x"], "b": (b"\x01\xff",), 3: {"n": {1, 2}}}
    result = native_dto.serialize(value)
    assert result["a"] == [1, 2.5, None, True, "x"]
    assert result["b"] == [{"$type": "bytes", "hex": "01ff"}]
    assert sorted(result["3"]["n"]) == [1, 2]
    json.dumps(result, allow_nan=False)


@pytest.mark.parametrize(
    "value,reason",
    [
        (float("nan"), "<non-finite float>"),
        (float("inf"), "<non-finite float>"),
        (1 << 3000, "<serialization integer limit>"),
        ("\ud800", "<invalid UTF-8 scalar>"),
    ],
)
def test_serialize_rejects_unwritable_scalars(value, reason):
    assert native_dto.serialize(value)["$repr"] == reason


def test_serialize_depth_cycle_and_item_bounds(monkeypatch):
    nested = current = []
    for _ in range(20):
        current.append([])
        current = current[0]
    text = json.dumps(native_dto.serialize(nested))
    assert "<serialization depth limit>" in text

    cyclic = []
    cyclic.append(cyclic)
    assert native_dto.serialize(cyclic) == [{"$type": "list", "$repr": "<serialization cycle>"}]

    monkeypatch.setattr(native_dto, "MAX_ITEMS", 10)
    assert native_dto.serialize(list(range(50)))["$repr"] == "<serialization item limit>"
    assert native_dto.serialize({str(i): i for i in range(20)})["$repr"] == (
        "<serialization item limit>"
    )
    monkeypatch.setattr(native_dto, "MAX_SCALAR_BYTES", 8)
    assert native_dto.serialize(["abcd", "efghij"])[1]["$repr"] == ("<serialization scalar limit>")
    assert native_dto.serialize(b"\x00" * 8)["$repr"] == "<serialization bytes limit>"


def test_serialize_unknown_objects_use_object_repr_only():
    class Hostile:
        def __repr__(self):
            raise AssertionError("custom repr called")

    result = native_dto.serialize(Hostile())
    assert result["$type"] == "Hostile" and result["$repr"].startswith("<")
    key_result = native_dto.serialize({Hostile(): 1})
    assert key_result["$repr"].startswith("<dictionary key rejected")


# ----------------------------------------------------------- JSONStatusSuccess


@pytest.mark.parametrize(
    "value,outcome",
    [
        ('{"status": "Success"}', "success"),
        ('{"status": "success", "message": "ok"}', "success"),
        ('{"status": "Failed"}', "failed"),
        ('{"status": "error"}', "failed"),
        ('{"status": "pending"}', "unknown"),
        ("Success", "unknown"),
        (True, "unknown"),
        (None, "unknown"),
    ],
)
def test_json_status_return_rule(value, outcome):
    assert evaluate_api_return(value, "JSONStatusSuccess").api_outcome == outcome


# --------------------------------------------------------- V2 placement binding


def synthetic_manifests(include_v2=True):
    official = json.loads(
        (ROOT / "src/marvd_mcp/data/official_api_manifest.json").read_text(encoding="utf-8")
    )
    runtime = {
        "md_build": "synthetic-test",
        "python_abi": "cpython-311",
        "plugin_hash": "a" * 64,
        "option_types": [],
        "modules": {},
    }
    for name, (arg_types, returns, _) in FAMILIES["graphic"].items():
        module, function = name.split(".")
        if function == "AddGraphicStyleToPatternV2" and not include_v2:
            continue
        params = ", ".join(f"arg{i}: {t}" for i, t in enumerate(arg_types))
        runtime["modules"].setdefault(module, {"functions": []})["functions"].append(
            {"name": function, "signatures": [f"{function}({params}) -> {returns}"]}
        )
    return official, runtime


def test_v2_placement_binding_uses_json_status_and_raw_face_range():
    bindings = advanced_primitive_bindings(*synthetic_manifests(), family="graphic")
    v2 = bindings["api.utility_api.AddGraphicStyleToPatternV2"]
    assert v2["return_rule"] == "JSONStatusSuccess"
    assert v2["postcondition_adapter"] == "graphic_item_added"
    assert {"argument": "arg6", "minimum": 0, "maximum": 2} in v2["validators"]
    legacy = bindings["api.utility_api.AddGraphicStyleToPattern"]
    assert legacy["return_rule"] == "BooleanSuccess"
    catalog = bindings["api.utility_api.GetGraphicStyleListWithIndex"]
    assert catalog["return_rule"] == "GetterValue"


def test_v2_placement_binding_is_optional_at_runtime():
    bindings = advanced_primitive_bindings(*synthetic_manifests(False), family="graphic")
    assert "api.utility_api.AddGraphicStyleToPatternV2" not in bindings
    assert "api.utility_api.AddGraphicStyleToPattern" in bindings


# -------------------------------------------------------------------- manifest


def test_registry_exposes_authoring_workflows_and_observed_notes(tmp_path):
    runtime = {
        "modules": {
            "import_api": {"functions": [{"name": "ImportTrim", "signatures": []}]},
            "utility_api": {
                "functions": [
                    {"name": "BrandNewFunction", "signatures": ["BrandNewFunction() -> int"]},
                    {"name": "_private", "signatures": []},
                ]
            },
            "ghost_api": {"available": False, "functions": [{"name": "Ghost"}]},
        }
    }
    runtime_path = tmp_path / "runtime.json"
    runtime_path.write_text(json.dumps(runtime), encoding="utf-8")
    registry = CapabilityRegistry(
        runtime_path=runtime_path,
        ui_path=tmp_path / "ui.json",
        runtime_ui_path=tmp_path / "runtime-ui.json",
        dependency_provider=lambda: {},
        verification_root=tmp_path,
    )
    ids = {cap.id for cap in registry.all()}
    for workflow in (
        "list_graphic_styles",
        "place_graphic",
        "import_obj_trim",
        "arrangement_context",
        "arrange_pattern",
    ):
        assert "workflow." + workflow in ids
    assert (
        "OBJ is unsupported by ImportTrim" in registry.get("api.import_api.ImportTrim").description
    )
    discovered = registry.get("api.utility_api.BrandNewFunction")
    assert discovered.support.value == "conditional"
    assert "api.utility_api._private" not in ids and "api.ghost_api.Ghost" not in ids
    assert any(cap.id == discovered.id for cap in registry.search("brandnewfunction() -> int"))


# ------------------------------------------------------------------ dispatcher


@pytest.fixture
def plugin(tmp_path, monkeypatch):
    monkeypatch.setenv("MARVD_MCP_STATE", str(tmp_path / "md-state"))
    path = ROOT / "plugin/marvd_mcp_dispatcher.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    assert tree.body[-1].value.func.id == "main"
    tree.body.pop()
    namespace = {"__name__": "offline_authoring_dispatcher", "__file__": str(path)}
    exec(compile(tree, "dispatcher-under-test", "exec"), namespace)
    return namespace


def native(monkeypatch, name, **functions):
    module = types.ModuleType(name)
    module.__dict__.update(functions)
    monkeypatch.setitem(sys.modules, name, module)
    return module


@pytest.mark.parametrize(
    "operation",
    [
        {"args": ["C:/assets/boots.OBJ", False]},
        {"kwargs": {"arg0": "C:/assets/boots.obj", "arg1": False}},
    ],
)
def test_dispatcher_rejects_import_trim_on_obj_before_native(plugin, monkeypatch, operation):
    calls = []
    native(monkeypatch, "import_api", ImportTrim=lambda *a, **k: calls.append(a))
    entered = []
    with pytest.raises(plugin["NativeInputError"], match="import_obj_trim"):
        plugin["_invoke_api"](
            {"module": "import_api", "function": "ImportTrim", **operation},
            before_native=lambda: entered.append(True),
        )
    assert not calls and not entered


def test_dispatcher_allows_import_trim_on_other_formats(plugin, monkeypatch):
    calls = []
    native(monkeypatch, "import_api", ImportTrim=lambda *a: calls.append(a))
    plugin["_invoke_api"](
        {"module": "import_api", "function": "ImportTrim", "args": ["C:/t/a.trm", False]}
    )
    assert calls == [("C:/t/a.trm", False)]


def test_dispatcher_routes_authoring_workflows_to_shared_modules(plugin, monkeypatch):
    native(
        monkeypatch,
        "pattern_api",
        GetArrangementList=lambda: [{"ArrangementName": "Body", "ArrangementIndex": 0}],
    )
    native(monkeypatch, "export_api", GetAvatarCount=lambda: 0, GetAvatarNameList=lambda: [])
    native(
        monkeypatch,
        "utility_api",
        GetGraphicStyleListWithIndex=lambda: '[{"Index": 2, "Name": "Logo"}]',
    )
    context = plugin["_workflow"]("arrangement_context", {})
    assert context["status"] == "ok" and context["operation"] == "arrangement_context"
    styles = plugin["_workflow"]("list_graphic_styles", {})
    assert styles["result"]["styles"] == [{"index": 2, "name": "Logo"}]
    failed = plugin["_workflow"]("place_graphic", {})
    assert failed["status"] == "precondition_failed"
    assert failed["success_scope"] == "not_confirmed"


def test_dispatcher_serialize_is_bounded(plugin):
    assert plugin["_serialize"]({"v": float("nan")})["v"]["$repr"] == "<non-finite float>"
