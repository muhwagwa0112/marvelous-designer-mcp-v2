import ast
import hashlib
import json
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from marvd_mcp.shared import authoring_refs
from marvd_mcp.shared import build_qualification as builds
from marvd_mcp.shared import native_pattern_binding as helper


def test_owned_binding_qualifies_real_image_and_readbacks_before_emitting_stage_addresses(
    tmp_path, monkeypatch
):
    image = tmp_path / "native-image.exe"
    image.write_bytes(b"synthetic reviewed process image")
    image_hash = hashlib.sha256(image.read_bytes()).hexdigest()
    records = builds.installed_build_contracts()
    monkeypatch.setattr(
        builds,
        "installed_build_contracts",
        lambda: tuple(
            replace(row, executable_sha256=image_hash)
            if row.feature == "pattern_2d_linear"
            else row
            for row in records
        ),
    )
    vertices = [(10, 0), (10, 20), (0, 20), (0, 0)]  # Rotated native start.
    lengths = [20, 10, 20, 10]
    row = {
        "Pattern InputInformation": [
            {
                "Pattern name": "Front",
                "Children Information": [
                    {"Children shape count": 1},
                    {
                        "Shape type": "Base Line",
                        "Shape index": "7",
                        "PointList": [{"Point count": 4}]
                        + [
                            {"Point index": i, "Point positionX": p[0], "Point positionY": p[1]}
                            for i, p in enumerate(vertices)
                        ],
                        "LineList": [{"Line count": 4}]
                        + [
                            {"Line index": i, "Line type": "Straight type", "Line length": length}
                            for i, length in enumerate(lengths)
                        ],
                    },
                ],
            }
        ]
    }
    reads = []
    source = {
        "instance": {"pid": 17, "process_start_time": 5, "plugin_session_nonce": "test"},
        "document_id": "doc",
        "document_epoch": 3,
        "plugin_generation": "generation",
    }

    def count():
        reads.append("count")
        return 1

    def name(index):
        reads.append(("name", index))
        return "Front"

    def information(index):
        reads.append(("information", index))
        return json.dumps(row)

    def length(*args):
        reads.append(("length", args))
        if len(args) == 3:
            assert args[1] == 7  # Observed shape address, never guessed zero.
        return lengths[args[-1]]

    api = SimpleNamespace(
        GetPatternCount=count,
        GetPatternPieceName=name,
        GetPatternInputInformation=information,
        GetLineLength=length,
    )
    for function_name, signatures in helper.SIGNATURES.items():
        getattr(api, function_name).__doc__ = "\n".join(sorted(signatures))

    def qualify(path=image, *, md_build="2026.1.149.58486", python_abi="cpython-311"):
        return helper.qualify(api, path, md_build=md_build, python_abi=python_abi)

    contract = qualify()
    assert contract["available"] is True
    assert contract["unit_binding"]["md_build"] == "2026.1.149.58486"
    assert contract["unit_binding"]["python_abi"] == "cpython-311"
    assert (
        qualify(md_build="2026.1.237.0")["reason_code"]
        == "BUILD_SOURCE_UNQUALIFIED:pattern_2d_linear"
    )
    assert (
        qualify(python_abi="cpython-312")["reason_code"]
        == "BUILD_SOURCE_UNQUALIFIED:pattern_2d_linear"
    )
    wrong_image = tmp_path / "other.exe"
    wrong_image.write_bytes(b"other")
    assert qualify(wrong_image)["available"] is False and reads == []
    old_doc = length.__doc__
    length.__doc__ = "GetLineLength(arg0: int) -> float"
    assert qualify()["reason_code"] == "BUILD_SOURCE_SIGNATURE_CHANGED:pattern_2d_linear"
    length.__doc__ = old_doc + "\n4. GetLineLength(arg0: str) -> float"
    assert qualify()["reason_code"] == "BUILD_SOURCE_SIGNATURE_CHANGED:pattern_2d_linear"
    length.__doc__ = old_doc

    design_vertices = [(0, 0), (10, 0), (10, 20), (0, 20)]
    kwargs = {
        "pattern_index": 0,
        "panel_id": "front",
        "name": "Front",
        "paths": [
            {
                "id": "outline",
                "closed": True,
                "edges": [
                    {
                        "id": str(i),
                        "start_mm": list(point),
                        "end_mm": list(design_vertices[(i + 1) % 4]),
                    }
                    for i, point in enumerate(design_vertices)
                ],
            }
        ],
    }
    plugin_path = Path(__file__).resolve().parents[1] / "plugin" / "marvd_mcp_dispatcher.py"
    function = next(
        node
        for node in ast.parse(plugin_path.read_text(encoding="utf-8")).body
        if isinstance(node, ast.FunctionDef) and node.name == "_workflow"
    )
    namespace = {
        "Any": object,
        "_shared_module": lambda _: helper,
        "_guarded_import": lambda _: api,
        "_pattern_binding_contract": lambda: contract,
        "_pattern_binding_source": lambda: deepcopy(source),
    }
    exec(compile(ast.Module(body=[function], type_ignores=[]), str(plugin_path), "exec"), namespace)
    result = namespace["_workflow"]("observe_pattern_binding", kwargs)
    assert result["status"] == "ok" and result["postcondition_state"] == "passed"
    assert result["effect_state"] == "none" and result["changed"] is False
    edges = result["binding"]["paths"]["outline"]["edges"]
    assert [edges[str(i)]["segment_index"] for i in range(4)] == [3, 0, 1, 2]
    assert all(edge["native_forward"] and edge["child_index"] is None for edge in edges.values())
    assert sum(read[0] == "length" for read in reads if isinstance(read, tuple)) == 8
    plan = {
        "stage_ids": ["bind", "consume"],
        "operations": [
            {
                "kind": "workflow",
                "capability_id": "workflow.observe_pattern_binding",
                "workflow": "observe_pattern_binding",
                "kwargs": kwargs,
            },
            {
                "kind": "api",
                "capability_id": "api.pattern_api.GetLineLength",
                "module": "pattern_api",
                "function": "GetLineLength",
                "args": [
                    0,
                    {
                        "$stage_ref": {
                            "stage_id": "bind",
                            "path": ["binding", "paths", "outline", "edges", "0", "segment_index"],
                        }
                    },
                ],
            },
        ],
    }
    resolved = authoring_refs.resolve_operation(
        plan,
        1,
        [
            {
                "stage_id": "bind",
                "operation_index": 0,
                "result_state": "confirmed",
                "request_id": str(uuid4()),
                "result": result,
            }
        ],
    )
    assert resolved["args"] == [0, 3]

    reads.clear()
    namespace["_pattern_binding_contract"] = lambda: {
        "contract": helper.CONTRACT,
        "available": False,
        "reason_code": "PATTERN_UNIT_EXECUTABLE_UNQUALIFIED",
    }
    refused = namespace["_workflow"]("observe_pattern_binding", kwargs)
    assert refused["native_started"] is False and "binding" not in refused and reads == []
    namespace["_pattern_binding_contract"] = lambda: contract
    observed = 0

    def drifting_source():
        nonlocal observed
        observed += 1
        return {**source, "document_epoch": 3 if observed == 1 else 4}

    namespace["_pattern_binding_source"] = drifting_source
    stale = namespace["_workflow"]("observe_pattern_binding", kwargs)
    assert stale["reason_code"] == "PATTERN_BINDING_SOURCE_CHANGED_DURING_OBSERVATION"
    assert "binding" not in stale and stale["effect_state"] == "none"


def test_semantic_creator_never_renames_stale_index_and_proves_real_new_zero(tmp_path, monkeypatch):
    image = tmp_path / "creator-image.exe"
    image.write_bytes(b"synthetic qualified creator image")
    records = builds.installed_build_contracts()
    monkeypatch.setattr(
        builds,
        "installed_build_contracts",
        lambda: tuple(
            replace(row, executable_sha256=hashlib.sha256(image.read_bytes()).hexdigest())
            if row.feature == "pattern_2d_linear"
            else row
            for row in records
        ),
    )
    points = [(0, 0), (10, 0), (10, 20), (0, 20)]
    kwargs = {
        "panel_id": "front",
        "name": "Front",
        "paths": [
            {
                "id": "outline",
                "closed": True,
                "edges": [
                    {"id": str(i), "start_mm": list(point), "end_mm": list(points[(i + 1) % 4])}
                    for i, point in enumerate(points)
                ],
            }
        ],
    }
    source = {
        "instance": {"pid": 7},
        "document_id": "doc",
        "document_epoch": 0,
        "plugin_generation": "generation",
    }

    def boundary(mode, initial=()):
        names, setters, mutations = list(initial), [], []

        def create(payload):
            mutations.append("create")
            assert payload == [(float(x), float(y), 0) for x, y in points]
            names.append("NativeCreated")
            if mode == "raise":
                raise RuntimeError("native creation entered then failed")
            return False if mode == "false" else 0

        def rename(index, name):
            setters.append((index, name))
            mutations.append("rename")
            names[index] = name

        def information(index):
            return {
                "Pattern InputInformation": [
                    {
                        "Pattern name": names[index],
                        "Children Information": [
                            {"Children shape count": 1},
                            {
                                "Shape type": "Base Line",
                                "Shape index": 0,
                                "PointList": [{"Point count": 4}]
                                + [
                                    {"Point index": i, "Point positionX": x, "Point positionY": y}
                                    for i, (x, y) in enumerate(points)
                                ],
                                "LineList": [{"Line count": 4}]
                                + [
                                    {
                                        "Line index": i,
                                        "Line type": "Straight type",
                                        "Line length": length,
                                    }
                                    for i, length in enumerate([10, 20, 10, 20])
                                ],
                            },
                        ],
                    }
                ]
            }

        api = SimpleNamespace(
            GetPatternCount=lambda: len(names),
            GetPatternPieceName=lambda i: names[i],
            CreatePatternWithPoints=create,
            SetPatternPieceName=rename,
            GetPatternInputInformation=information,
            GetLineLength=lambda *args: [10, 20, 10, 20][args[-1]],
        )
        for name, signatures in {**helper.SIGNATURES, **helper.CREATION_SIGNATURES}.items():
            getattr(api, name).__doc__ = "\n".join(sorted(signatures))
        contract = helper.qualify(api, image, md_build="2026.1.149.58486", python_abi="cpython-311")
        return api, contract, names, setters, mutations

    api, contract, names, setters, mutations = boundary("stale", ["Existing"])
    stale = helper.create(kwargs, api, contract=contract, source=lambda: source)
    assert stale["status"] == "unknown_outcome" and stale["effect_state"] == "unknown"
    assert stale["reason_code"] == "SEMANTIC_CREATION_NEW_INDEX_UNCONFIRMED"
    assert names == ["Existing", "NativeCreated"] and setters == [] and mutations == ["create"]
    assert "binding" not in stale and "pattern_index" not in stale
    assert [
        call for call in stale["native_calls"] if call["function"] == "CreatePatternWithPoints"
    ][0]["value"] == 0
    for mode in ("false", "raise"):
        api, contract, names, setters, mutations = boundary(mode)
        unknown = helper.create(kwargs, api, contract=contract, source=lambda: source)
        assert unknown["status"] == "unknown_outcome" and unknown["effect_state"] == "unknown"
        assert setters == [] and mutations == ["create"] and names == ["NativeCreated"]
        assert unknown["cleanup"] == "not_attempted" and unknown["automatic_retry_allowed"] is False

    api, contract, names, setters, mutations = boundary("ok")
    route = helper.qualify_creation(api, contract)
    assert route["available"] is True and route["effect_verified"] is False
    assert route["contract"] == "straight_semantic_pattern_creation_v1"
    created = helper.create(kwargs, api, contract=contract, source=lambda: source)
    assert created["status"] == "ok" and created["effect_state"] == "applied"
    assert created["postcondition_state"] == "passed" and created["pattern_index"] == 0
    assert created["binding"]["pattern_index"] == 0 and names == ["Front"]
    assert setters == [(0, "Front")] and mutations == ["create", "rename"]
    assert len(created["binding"]["paths"]["outline"]["edges"]) == 4
    # Twenty-one actual calls include both length overloads and every catalogue
    # getter. One fewer refuses before creation, rather than stranding readback.
    assert len(created["native_calls"]) == 21
    api, contract, names, setters, mutations = boundary("ok")
    insufficient = helper.create(
        {**kwargs, "_native_call_budget": 20}, api, contract=contract, source=lambda: source
    )
    assert insufficient["reason_code"] == "NATIVE_CALL_BUDGET_INSUFFICIENT"
    assert insufficient["status"] == "precondition_failed" and mutations == [] and names == []
    assert insufficient["native_call_budget"]["used"] == 1
    from marvd_mcp.shared.native_call_budget import NativeCallBudget, wrap

    counter = NativeCallBudget(21)
    exact = helper.create(
        {**kwargs, "_native_call_budget": 21},
        wrap(api, counter),
        contract=contract,
        source=lambda: source,
    )
    assert exact["status"] == "ok" and mutations == ["create", "rename"]
    assert exact["native_call_budget"] == {
        "contract": "actual_native_calls_v1",
        "enforced": True,
        "limit": 21,
        "used": 21,
        "remaining": 0,
    }
    assert len(exact["native_calls"]) == 21  # Nested observe did not debit twice.
    stopped = helper.observe(
        {**kwargs, "pattern_index": 0, "_native_call_budget": 1},
        api,
        contract=contract,
        source=lambda: source,
    )
    assert stopped["reason_code"] == "NATIVE_CALL_BUDGET_INSUFFICIENT"
    assert stopped["native_call_budget"]["used"] == 1 and "binding" not in stopped
    invalid = helper.create(
        {**kwargs, "_native_call_budget": False}, api, contract=contract, source=lambda: source
    )
    assert invalid["reason_code"] == "NATIVE_CALL_BUDGET_INVALID" and invalid["native_calls"] == []
    api, contract, names, setters, mutations = boundary("ok", ["Front"])
    refused = helper.create(kwargs, api, contract=contract, source=lambda: source)
    assert refused["reason_code"] == "SEMANTIC_CREATION_NAME_NOT_UNIQUE"
    assert refused["effect_state"] == "none" and mutations == []
    api, contract, names, setters, mutations = boundary("ok")
    api.SetPatternPieceName.__doc__ = "SetPatternPieceName(arg0: str, arg1: str) -> None"
    assert helper.qualify_creation(api, contract)["available"] is False
    refused = helper.create(kwargs, api, contract=contract, source=lambda: source)
    assert refused["native_started"] is False and refused["native_calls"] == [] and mutations == []
    api, contract, names, setters, mutations = boundary("ok", [str(i) for i in range(4096)])
    refused = helper.create(kwargs, api, contract=contract, source=lambda: source)
    assert refused["reason_code"] == "SEMANTIC_CREATION_CATALOG_LIMIT_REACHED" and mutations == []
