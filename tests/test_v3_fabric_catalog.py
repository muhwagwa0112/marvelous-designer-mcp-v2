import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace


def test_new_fabric_checks_global_catalog_and_records_implicit_entries(monkeypatch):
    path = Path(__file__).resolve().parents[1] / "plugin" / "marvd_mcp_v3.py"
    spec = importlib.util.spec_from_file_location("marvd_mcp.fabric_catalog_test", path)
    plugin = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(plugin)
    state = {"global_count": 0}
    scopes = []

    def count(current):
        scopes.append(current)
        return 0 if current else state["global_count"]

    monkeypatch.setitem(
        sys.modules,
        "fabric_api",
        SimpleNamespace(GetFabricCount=count, GetFabricName=lambda index: "Bond"),
    )
    operation = {"kind": "api", "module": "fabric_api", "function": "AddFabric"}
    observe = plugin._prepare_postcondition(
        operation, {"required_postconditions": ["added_fabric_index_observed"]}, {}
    )
    state["global_count"] = 2
    observed = observe(1)
    assert observed["matched"] is True
    assert scopes == [False, False]
    assert observed["observation"]["catalog_growth"] == 2
    assert observed["observation"]["native_topology_verified"] is False


def test_existing_return_index_cannot_be_called_new_fabric(monkeypatch):
    path = Path(__file__).resolve().parents[1] / "plugin" / "marvd_mcp_v3.py"
    spec = importlib.util.spec_from_file_location("marvd_mcp.fabric_existing_test", path)
    plugin = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(plugin)
    state = {"count": 1}
    monkeypatch.setitem(
        sys.modules,
        "fabric_api",
        SimpleNamespace(
            GetFabricCount=lambda current: state["count"], GetFabricName=lambda index: "Existing"
        ),
    )
    observe = plugin._prepare_postcondition(
        {"kind": "api", "module": "fabric_api", "function": "AddFabric"},
        {"required_postconditions": ["added_fabric_index_observed"]},
        {},
    )
    state["count"] = 2
    assert observe(0)["matched"] is False
