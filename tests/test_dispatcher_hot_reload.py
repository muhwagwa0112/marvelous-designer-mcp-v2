"""The resident pump serves with the newest dispatcher code on disk (no MD restart)."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def plugin(tmp_path, monkeypatch):
    monkeypatch.setenv("MARVD_MCP_STATE", str(tmp_path / "md-state"))
    path = ROOT / "plugin/marvd_mcp_dispatcher.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    assert tree.body[-1].value.func.id == "main"
    tree.body.pop()
    namespace = {"__name__": "offline_hot_reload", "__file__": str(path)}
    exec(compile(tree, "dispatcher-under-test", "exec"), namespace)
    return namespace


def wire(plugin, stamps):
    calls = {"dispatch": 0, "load": 0}

    def dispatch_one(*, allow_legacy=True):
        calls["dispatch"] += 1
        return {"served": True}

    def load_resident():
        calls["load"] += 1
        return object()

    sequence = iter(stamps)
    plugin["_source_stamp"] = lambda: next(sequence)
    plugin["_dispatch_one"] = dispatch_one
    plugin["_load_resident"] = load_resident
    plugin["RESIDENT_CHECK_SECONDS"] = 0.0
    return calls


def test_unchanged_code_keeps_serving(plugin):
    calls = wire(plugin, [("a",), ("a",), ("a",)])
    for _ in range(3):
        assert plugin["_drain_latest"]() == {"served": True}
    assert calls == {"dispatch": 3, "load": 0}


def test_changed_code_hands_over_once(plugin):
    calls = wire(plugin, [("a",), ("b",), ("b",), ("b",)])
    assert plugin["_drain_latest"]() == {"served": True}  # records the generation
    assert plugin["_drain_latest"]() == {"served": True}  # change seen; wait until stable
    assert plugin["_drain_latest"]() is None  # stable: new code took over this tick
    assert plugin["_drain_latest"]() == {"served": True}  # no reload loop
    assert calls == {"dispatch": 3, "load": 1}


def test_a_checkout_still_being_written_is_not_loaded_half_way(plugin):
    calls = wire(plugin, [("a",), ("b",), ("c",), ("c",)])
    for _ in range(3):
        assert plugin["_drain_latest"]() == {"served": True}
    assert calls["load"] == 0  # b was never stable
    assert plugin["_drain_latest"]() is None and calls["load"] == 1


def test_broken_new_code_leaves_current_code_serving(plugin):
    calls = wire(plugin, [("a",), ("b",), ("b",)])

    def broken():
        calls["load"] += 1
        raise SyntaxError("half-saved file")

    plugin["_load_resident"] = broken
    plugin["_drain_latest"]()
    plugin["_drain_latest"]()
    assert plugin["_drain_latest"]() == {"served": True}
    assert calls["load"] == 1
    assert "half-saved file" in plugin["_dispatch_state"]()["last_reload_error"]


def test_api_batch_runs_through_the_normal_native_path(plugin, monkeypatch):
    import sys
    import types

    created = []
    module = types.ModuleType("pattern_api")
    module.CreatePatternWithPoints = lambda points: created.append(points) or len(created) - 1
    module.SetPatternPieceName = lambda index, name: created.append((index, name))
    module.AddSeamlinePairGroup = lambda a, la, b, lb, da, db: a != b
    module.GetPatternPieceName = lambda index: dict(
        row for row in created if isinstance(row, tuple)
    )[index]
    module.CreatePatternWithPoints.__doc__ = (
        "CreatePatternWithPoints(arg0: List[Tuple[float, float, int]]) -> int"
    )
    module.SetPatternPieceName.__doc__ = "SetPatternPieceName(arg0: int, arg1: str) -> None"
    module.GetPatternPieceName.__doc__ = "GetPatternPieceName(arg0: int) -> str"
    module.AddSeamlinePairGroup.__doc__ = (
        "AddSeamlinePairGroup(arg0: int, arg1: int, arg2: int, "
        "arg3: int, arg4: bool, arg5: bool) -> bool"
    )
    monkeypatch.setitem(sys.modules, "pattern_api", module)
    square = [[0, 0, 0], [100, 0, 0], [100, 100, 0], [0, 100, 0]]
    calls = [
        {
            "id": "a",
            "module": "pattern_api",
            "function": "CreatePatternWithPoints",
            "args": [square],
        },
        {
            "id": "b",
            "module": "pattern_api",
            "function": "CreatePatternWithPoints",
            "args": [square],
        },
        {
            "module": "pattern_api",
            "function": "SetPatternPieceName",
            "args": [{"$ref": "b"}, "Back"],
        },
        {
            "module": "pattern_api",
            "function": "AddSeamlinePairGroup",
            "args": [{"$ref": "a"}, 1, {"$ref": "b"}, 3, True, False],
            "expect": True,
        },
    ]
    with pytest.raises(plugin["NativeInputError"], match="not allow-listed"):
        plugin["_workflow"](
            "api_batch", {"calls": calls + [{"module": "ghost_api", "function": "Nope"}]}
        )
    assert created == []
    out = plugin["_workflow"]("api_batch", {"calls": calls})
    assert out["failed_at"] is None and out["succeeded"] == 4
    assert (1, "Back") in created


def test_shared_namespace_follows_the_code_generation(plugin, monkeypatch):
    first = plugin["_shared_generation"]()
    plugin["_GENERATION"].clear()
    stamps = plugin["_source_stamp"]()
    plugin["_source_stamp"] = lambda: stamps + (("new_helper.py", 1, 1),)
    assert plugin["_shared_generation"]() != first
