"""$enum arguments reach ApiTypes enum members (PlaceTopstitchOnInternalLine, material presets)."""

from __future__ import annotations

import ast
import enum
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def plugin(tmp_path, monkeypatch):
    monkeypatch.setenv("MARVD_MCP_STATE", str(tmp_path / "md-state"))
    tree = ast.parse((ROOT / "plugin/marvd_mcp_dispatcher.py").read_text(encoding="utf-8"))
    assert isinstance(tree.body[-1], ast.Expr) and tree.body[-1].value.func.id == "main"
    tree.body.pop()
    namespace = {"__name__": "offline_dispatcher"}
    exec(compile(tree, "dispatcher-under-test", "exec"), namespace)
    return namespace


class Anchor(enum.IntEnum):
    START = 0
    CENTER = 1
    END = 2


class Options:
    class Kind(enum.IntEnum):
        WOVEN = 0
        KNIT = 3

    def __init__(self):
        self.kind = None


@pytest.fixture
def api_types(monkeypatch):
    module = types.ModuleType("ApiTypes")
    module.CloApiAnchorPoint = Anchor
    module.MaterialOptions = Options
    monkeypatch.setitem(sys.modules, "ApiTypes", module)
    return module


def test_enum_by_name_and_value(plugin, api_types):
    decode = plugin["_decode"]
    assert decode({"$enum": "CloApiAnchorPoint", "name": "END"}) is Anchor.END
    assert decode({"$enum": "CloApiAnchorPoint", "value": 1}) is Anchor.CENTER
    assert decode([{"$enum": "CloApiAnchorPoint", "name": "START"}, 5]) == [Anchor.START, 5]


def test_nested_enum_inside_an_option_type(plugin, api_types):
    kind = {"$enum": "MaterialOptions.Kind", "name": "KNIT"}
    option = plugin["_decode"]({"$type": "MaterialOptions", "fields": {"kind": kind}})
    assert option.kind is Options.Kind.KNIT


@pytest.mark.parametrize(
    "reference",
    [
        {"$enum": "CloApiAnchorPoint", "name": "MIDDLE"},
        {"$enum": "CloApiAnchorPoint", "value": 9},
        {"$enum": "CloApiAnchorPoint"},
        {"$enum": "CloApiAnchorPoint", "name": "END", "value": 2},
        {"$enum": "CloApiAnchorPoint", "name": "END", "extra": 1},
        {"$enum": "_private", "name": "x"},
        {"$enum": "CloApiAnchorPoint.__class__", "name": "x"},
        {"$enum": "Missing", "name": "x"},
        {"$enum": "MaterialOptions", "name": "kind"},
    ],
)
def test_bad_enum_references_are_refused(plugin, api_types, reference):
    with pytest.raises(ValueError):
        plugin["_decode"](reference)
