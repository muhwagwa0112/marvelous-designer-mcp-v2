"""Bounded protocol cases for journal-derived, immutable stage references."""

from copy import deepcopy
from uuid import uuid4

import pytest

from marvd_mcp.shared.authoring_refs import operation_units, resolve_operation, validate_plan_refs
from marvd_mcp.shared.codec import CodecError


def api(function="Create", args=None):
    return {
        "kind": "api",
        "capability_id": "pattern_api." + function,
        "module": "pattern_api",
        "function": function,
        "args": args or [],
        "kwargs": {},
    }


def ref(path=None, stage_id="create"):
    return {"$stage_ref": {"stage_id": stage_id, "path": [] if path is None else path}}


def plan():
    return {
        "stage_ids": ["create", "name"],
        "operations": [api(), api("SetName", [ref(), "panel"])],
    }


def row(value, **kwargs):
    return {
        "stage_id": "create",
        "operation_index": 0,
        "result_state": "confirmed",
        "request_id": str(uuid4()),
        "result": value,
        **kwargs,
    }


@pytest.mark.parametrize("value", [0, False, None, {"indices": [0, {"id": 7}]}])
def test_raw_result_values_are_preserved_and_copied(value):
    source = plan()
    confirmed = [row(value)]
    original = deepcopy(source)
    resolved = resolve_operation(source, 1, confirmed)
    assert resolved["args"][0] == value and type(resolved["args"][0]) is type(value)
    assert source == original
    if type(value) is dict:
        resolved["args"][0]["indices"].append("new")
        assert confirmed[0]["result"] == value


def test_paths_are_exact_json_keys_and_indices_without_recursive_ref_evaluation():
    source = plan()
    source["operations"][1]["args"] = [ref(["indices", 1, "id"]), ref(["literal"])]
    literal = ref(stage_id="never-evaluate-returned-data")
    assert resolve_operation(source, 1, [row({"indices": [6, {"id": 0}], "literal": literal})])[
        "args"
    ] == [0, literal]
    source["operations"][1]["args"] = [ref(["indices", "0"])]
    with pytest.raises(ValueError, match="AUTHORING_STAGE_REF_PATH_MISSING"):
        resolve_operation(source, 1, [row({"indices": [6]})])


@pytest.mark.parametrize(
    "failure",
    [
        "missing_ids",
        "duplicate_ids",
        "forward",
        "self",
        "absent",
        "mixed_shape",
        "bool_path",
        "negative_path",
        "path_not_list",
    ],
)
def test_invalid_graph_or_reference_rejected_before_execution(failure):
    source = plan()
    if failure == "missing_ids":
        del source["stage_ids"]
    elif failure == "duplicate_ids":
        source["stage_ids"][1] = "create"
    elif failure == "forward":
        source["operations"][0]["args"] = [ref(stage_id="name")]
    elif failure in {"self", "absent"}:
        source["operations"][1]["args"] = [ref(stage_id="name" if failure == "self" else "absent")]
    elif failure == "mixed_shape":
        source["operations"][1]["args"][0]["extra"] = True
    else:
        source["operations"][1]["args"][0]["$stage_ref"]["path"] = {
            "bool_path": [True],
            "negative_path": [-1],
            "path_not_list": "result",
        }[failure]
    with pytest.raises(ValueError, match="AUTHORING_STAGE_"):
        validate_plan_refs(source)


@pytest.mark.parametrize(
    "workflow,kwargs", [("api_batch", {"calls": [api()]}), ("simulate_for", {"steps": 1})]
)
def test_even_single_unit_batch_or_simulation_cannot_produce_refs(workflow, kwargs):
    source = plan()
    source["operations"][0] = {
        "kind": "workflow",
        "workflow": workflow,
        "capability_id": "workflow." + workflow,
        "kwargs": kwargs,
    }
    assert operation_units(source["operations"][0]) == 1
    with pytest.raises(ValueError, match="AUTHORING_STAGE_REF_PRODUCER_UNSUPPORTED"):
        validate_plan_refs(source)


@pytest.mark.parametrize(
    "failure",
    ["missing", "unknown", "noncanonical_request", "wrong_index", "duplicate", "carry_only"],
)
def test_only_stamped_confirmed_prior_rows_can_supply_values(failure):
    prefix = [row(7)]
    if failure == "missing":
        prefix = []
    elif failure == "unknown":
        prefix[0]["result_state"] = "unknown"
    elif failure == "noncanonical_request":
        prefix[0]["request_id"] = prefix[0]["request_id"].replace("-", "")
    elif failure == "wrong_index":
        prefix[0]["operation_index"] = 1
    elif failure == "duplicate":
        prefix.append(row(8))
    elif failure == "carry_only":
        prefix = [{"request_id": str(uuid4()), "result": 7, "carry": {"create": 7}}]
    with pytest.raises(ValueError, match="AUTHORING_STAGE_"):
        resolve_operation(plan(), 1, prefix)


@pytest.mark.parametrize(
    "destination",
    ["export", "import", "save", "replace", "metadata", "batch_metadata", "batch_export"],
)
def test_refs_cannot_select_destinations_or_dispatch_metadata(destination):
    source = plan()
    operation = source["operations"][1]
    if destination in {"export", "import"}:
        operation["module"] = destination + "_api"
    elif destination == "save":
        operation.update(kind="workflow", workflow="save_project")
    elif destination == "replace":
        operation["function"] = "ImportPatternJSON"
    elif destination == "metadata":
        source["metadata"] = ref()
    else:
        call = api("ExportPatternJSON" if destination == "batch_export" else "SetName", [ref()])
        if destination == "batch_metadata":
            call["module"] = ref()
        source["operations"][1] = {
            "kind": "workflow",
            "workflow": "api_batch",
            "capability_id": "workflow.api_batch",
            "kwargs": {"calls": [call]},
        }
    with pytest.raises(
        ValueError, match="AUTHORING_STAGE_REF_(LOCATION_INVALID|DESTINATION_FORBIDDEN)"
    ):
        validate_plan_refs(source)


def test_batch_consumer_resolves_only_static_call_argument_positions():
    source = plan()
    source["operations"][1] = {
        "kind": "workflow",
        "workflow": "api_batch",
        "capability_id": "workflow.api_batch",
        "kwargs": {"calls": [api("SetName", [ref()])]},
    }
    resolved = resolve_operation(source, 1, [row(0)])
    assert resolved["kwargs"]["calls"][0]["args"] == [0]
    source["operations"][1]["kwargs"]["seed"] = {"caller": ref()}
    with pytest.raises(ValueError, match="AUTHORING_STAGE_REF_LOCATION_INVALID"):
        validate_plan_refs(source)


def test_codec_limits_are_enforced_and_legacy_plans_keep_copy_semantics():
    legacy = {"operations": [api()]}
    resolved = resolve_operation(legacy, 0, [])
    assert resolved == legacy["operations"][0] and resolved is not legacy["operations"][0]
    legacy["operations"][0]["args"] = [float("inf")]
    with pytest.raises(CodecError, match="Non-finite"):
        validate_plan_refs(legacy)
    source = plan()
    with pytest.raises(CodecError, match="Non-finite"):
        resolve_operation(source, 1, [row(float("nan"))])
