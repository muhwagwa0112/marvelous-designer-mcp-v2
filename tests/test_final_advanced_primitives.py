"""Real binding/readback/receipt logic with scripted native APIs; no MD evidence."""

import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import test_final_surface_inputs
import test_final_surface_scope

from marvd_mcp.advanced_primitive_profiles import (
    FAMILIES,
    advanced_primitive_bindings,
    generate_advanced_fixtures,
)
from marvd_mcp.shared.advanced_primitives import prepare_advanced_readback

# Shared pytest fixtures, registered in this module under their own names.
sealed_driver = test_final_surface_inputs.sealed_driver
signed_surface = test_final_surface_scope.signed_surface


@pytest.fixture
def manifests():
    official = json.loads(
        (
            Path(__file__).resolve().parents[1] / "src/marvd_mcp/data/official_api_manifest.json"
        ).read_text(encoding="utf-8")
    )
    runtime = {
        "md_build": "synthetic-test",
        "python_abi": "cpython-311",
        "plugin_hash": "a" * 64,
        "option_types": [],
        "modules": {},
    }
    for family in FAMILIES.values():
        for name, (types, returns, _) in family.items():
            module, function = name.split(".")
            runtime["modules"].setdefault(module, {"functions": []})["functions"].append(
                {
                    "name": function,
                    "signatures": [
                        function
                        + "("
                        + ", ".join(f"arg{i}: {t}" for i, t in enumerate(types))
                        + ") -> "
                        + returns
                    ],
                }
            )
    return official, runtime


@pytest.mark.parametrize("family", ["graphic", "stitch", "trim"])
def test_builder_matches_documented_and_observed_scalar_abi(manifests, family):
    official, runtime = manifests
    bindings = advanced_primitive_bindings(official, runtime, family=family)
    assert set(bindings) == {"api." + cap for cap in FAMILIES[family]}
    for binding in bindings.values():
        assert len(binding["contract_sha256"]) == 64 and binding["runtime_fingerprint"]
    if family == "trim":
        assert bindings["api.import_api.ImportTrim"]["return_rule"] == "VoidReadback"


def test_runtime_signature_drift_is_refused(manifests):
    official, runtime = manifests
    row = next(
        r for r in runtime["modules"]["import_api"]["functions"] if r["name"] == "ImportTrim"
    )
    row["signatures"] = ["ImportTrim(arg0: str, arg1: int) -> None"]
    with pytest.raises(ValueError, match="RUNTIME_SIGNATURE_CHANGED:import_api.ImportTrim"):
        advanced_primitive_bindings(official, runtime, family="trim")


def test_actual_policy_probe_duplicate_graphic_overloads_bind_without_native_call():
    root = Path(__file__).resolve().parents[1]
    official = json.loads(
        (root / "src/marvd_mcp/data/official_api_manifest.json").read_text(encoding="utf-8")
    )
    runtime = json.loads(
        (root / "tests/fixtures/host-evidence/policy-preparation-probe-runtime.json").read_text(
            encoding="utf-8"
        )
    )
    bindings = advanced_primitive_bindings(official, runtime, family="graphic")
    binding = bindings["api.import_api.ImportGraphicStyleFromImage"]
    assert binding["signature"] == "ImportGraphicStyleFromImage(arg0: str) -> bool"
    assert len(binding["signature_provenance"]) == 3
    from marvd_mcp.shared.call_binding import normalize_call

    operation = {
        "kind": "api",
        "function": "ImportGraphicStyleFromImage",
        "args": ["owned.png"],
        "kwargs": {},
    }
    assert normalize_call(operation, binding)["args"] == ["owned.png"]


@pytest.mark.parametrize(
    "signatures",
    [
        ["ImportGraphicStyleFromImage(*args, **kwargs)"],
        [
            "ImportGraphicStyleFromImage(*args, **kwargs)",
            "1. ImportGraphicStyleFromImage(arg0: str) -> bool",
            "2. ImportGraphicStyleFromImage(arg0: int) -> bool",
        ],
        [
            "ImportGraphicStyleFromImage(*args, **kwargs)",
            "1. ImportGraphicStyleFromImage(arg0: str) -> bool",
            "2. ImportGraphicStyleFromImage(arg0: str) -> None",
        ],
        [
            "ImportGraphicStyleFromImage(*args, **kwargs)",
            "1. ImportGraphicStyleFromImage(arg0: str) -> bool",
            "2. ImportGraphicStyleFromImage(path: str) -> bool",
        ],
        [
            "ImportGraphicStyleFromImage(*args, **kwargs)",
            "1. ImportGraphicStyleFromImage(arg0: str) -> bool",
            "unknown overload",
        ],
    ],
)
def test_graphic_overload_canonicalization_does_not_hide_drift(manifests, signatures):
    official, runtime = manifests
    row = next(
        r
        for r in runtime["modules"]["import_api"]["functions"]
        if r["name"] == "ImportGraphicStyleFromImage"
    )
    row["signatures"] = signatures
    with pytest.raises(ValueError, match="ADVANCED_PRIMITIVE_.*SIGNATURE"):
        advanced_primitive_bindings(official, runtime, family="graphic")


@pytest.fixture
def native():
    state = {
        "styles": ["base"],
        "graphics": 0,
        "trims": [],
        "stitches": [],
        "pattern_name": "Owned",
    }
    utility = SimpleNamespace(
        GetGraphicStyleCount=lambda: len(state["styles"]),
        GetGraphicStyleName=lambda i: state["styles"][i],
        GetGraphicStyleListWithIndex=lambda: json.dumps(
            [{"Index": i, "Name": n} for i, n in enumerate(state["styles"])]
        ),
        GetTrimStyleListWithIndex=lambda: json.dumps(
            [{"Index": i, "Name": n} for i, n in enumerate(state["trims"])]
        ),
        GetTotalGraphicItemQuantity=lambda: state["graphics"],
        GetTrimStyleCount=lambda used: len(state["trims"]),
        GetTrimStyleName=lambda i: state["trims"][i],
        GetTrimStyleIndex=lambda name: state["trims"].index(name),
        GetTopStitchCount=lambda used: 1,
        GetTopStitchName=lambda i: "Default",
        GetTopStitchIndex=lambda n: 0,
    )
    pattern = SimpleNamespace(
        GetPatternCount=lambda: 1,
        GetPatternPieceName=lambda i: state["pattern_name"],
        GetPatternAssignedTopstitchCount=lambda i: len(state["stitches"]),
        GetPatternAssignedTopstitchStyleIndex=lambda p, i: state["stitches"][i],
    )
    return state, lambda name: utility if name == "utility_api" else pattern


@pytest.mark.parametrize(
    "adapter,module,function,args",
    [
        ("graphic_style_created", "import_api", "ImportGraphicStyleFromImage", ["owned.png"]),
        (
            "graphic_item_added",
            "utility_api",
            "AddGraphicStyleToPattern",
            [0, 0, 0.0, 0.0, 10.0, 10.0, 0, 0.0, 0.0],
        ),
        ("segment_topstitch_added", "pattern_api", "AddSegmentTopstitch", [0, 0, 0]),
        ("trim_style_imported", "import_api", "ImportTrim", ["owned.obj", False]),
    ],
)
def test_scalar_same_call_readback_needs_actual_count_delta(
    native, adapter, module, function, args
):
    state, load = native
    observe = prepare_advanced_readback(
        {"kind": "api", "module": module, "function": function, "args": args}, adapter, load
    )
    returned = None if adapter == "trim_style_imported" else True
    assert observe(returned)["matched"] is False
    if adapter == "graphic_style_created":
        state["styles"].append("Owned PNG")
    elif adapter == "graphic_item_added":
        state["graphics"] += 1
    elif adapter == "segment_topstitch_added":
        state["stitches"].append(0)
    else:
        state["trims"].append("Owned Trim")
    observation = observe(returned)
    assert observation["matched"] is True
    assert (
        observation["observation"]["after_count"] == observation["observation"]["before_count"] + 1
    )
    if adapter in {"graphic_item_added", "segment_topstitch_added"}:
        state["pattern_name"] = "Foreign"
        assert observe(returned)["matched"] is False


def test_plugin_dispatches_trim_void_readback_and_fixture_builder(native, tmp_path, monkeypatch):
    fixtures = generate_advanced_fixtures(tmp_path / "fixtures")
    assert (
        fixtures["graphic"]["path"].endswith(".png")
        and fixtures["trim"]["native_verified"] is False
    )
    state, load = native
    path = Path(__file__).resolve().parents[1] / "plugin/marvd_mcp_v3.py"
    spec = importlib.util.spec_from_file_location("marvd_mcp.final_advanced_test", path)
    plugin = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(plugin)
    for module in ("pattern_api", "utility_api"):
        monkeypatch.setitem(sys.modules, module, load(module))
    observe = plugin._prepare_postcondition(
        {
            "kind": "api",
            "module": "import_api",
            "function": "ImportTrim",
            "args": [fixtures["trim"]["path"], False],
            "kwargs": {},
        },
        {"required_postconditions": ["trim_style_imported"]},
        {},
    )
    state["trims"].append("Owned")
    assert observe(None)["matched"] is True


def test_advanced_adapter_calls_real_primitives_with_generated_sources(
    native, tmp_path, monkeypatch
):
    from uuid import uuid4

    from marvd_mcp.shared.codec import NativeCodec
    from marvd_mcp.workflows.advanced_scenarios import run_advanced_primitives

    state, load = native
    fixtures = generate_advanced_fixtures(tmp_path / "fixtures")
    calls = []
    session = SimpleNamespace(
        bridge=SimpleNamespace(bindings={}),
        inspect=lambda: SimpleNamespace(
            value={
                "patterns": [{"ref": "p", "index": 0, "name": "Owned", "resolution": "resolved"}]
            }
        ),
    )
    runner = SimpleNamespace(
        session=session,
        report={"native_results": []},
        require=lambda *caps: None,
        source=lambda source: Path(source["path"]),
    )

    def call(module, function, args=()):
        calls.append(function)
        mapping = {
            "ImportGraphicStyleFromImage": "graphic_style_created",
            "AddGraphicStyleToPattern": "graphic_item_added",
            "ImportTrim": "trim_style_imported",
            "AddSegmentTopstitch": "segment_topstitch_added",
        }
        if function not in mapping:
            return getattr(load(module), function)(*args)
        adapter = mapping[function]
        observe = prepare_advanced_readback(
            {"kind": "api", "module": module, "function": function, "args": args}, adapter, load
        )
        if function == "ImportGraphicStyleFromImage":
            state["styles"].append("PNG")
        elif function == "AddGraphicStyleToPattern":
            state["graphics"] += 1
        elif function == "ImportTrim":
            state["trims"].append("Trim")
        else:
            state["stitches"].append(args[2])
        value = None if function == "ImportTrim" else True
        post = observe(value)
        assert post["matched"]
        runner.report["native_results"].append(
            {
                "request_id": str(uuid4()),
                "result": NativeCodec().encode(
                    {"native_return": value, "postcondition": post["observation"]}
                ),
            }
        )
        return value

    runner.call = call
    monkeypatch.setattr(
        "marvd_mcp.workflows.advanced_scenarios.inspect_pattern_geometry",
        lambda *a: {
            "native_receipts": [],
            "geometry": {"outline": {"edges": [{"segment_index": 0}]}},
        },
    )
    for domain in ("graphic", "trim", "stitch"):
        payload = {"domain": domain}
        if domain != "stitch":
            payload["source"] = fixtures[domain]
        if domain != "trim":
            payload["pattern_name"] = "Owned"
        run_advanced_primitives(runner, payload)
        assert runner.report["advanced_observation"]["domain"] == domain
    assert all(
        name in calls
        for name in (
            "ImportGraphicStyleFromImage",
            "AddGraphicStyleToPattern",
            "ImportTrim",
            "AddSegmentTopstitch",
        )
    )


def test_native_primitive_receipt_is_projected_and_typed_not_an_invented_id(signed_surface):
    import hashlib

    from marvd_mcp.qualification.surface_scope import qualify_surface_proof
    from marvd_mcp.shared.codec import NativeCodec
    from marvd_mcp.shared.command_v4 import make_receipt_v4, parse_command
    from marvd_mcp.shared.protocol import signed

    proof, context, pins, files = signed_surface
    stage = proof["cases"][2]["stages"]["trim"]
    pair = stage["commands"][0]
    old_hash = pins["FC-051"]["trim"][0]["command_sha256"]
    wire = json.loads(files[pair["command"]["path"]])
    wire["operation"].update(
        capability_id="api.import_api.ImportTrim",
        module="import_api",
        function="ImportTrim",
        args=["owned.obj", False],
    )
    wire = signed({k: v for k, v in wire.items() if k != "signature"}, context.secret)
    parsed = parse_command(
        wire,
        context.secret,
        instance=context.instance,
        authority_root=context.authority_root,
        authorize_entry=False,
    )
    receipt = json.loads(files[pair["receipt"]["path"]])
    outcome = receipt["operation_result"]
    outcome["result"] = NativeCodec().encode(
        {
            "native_return": None,
            "postcondition": {
                "adapter": "trim_style_imported",
                "domain": "trim",
                "before_count": 0,
                "after_count": 1,
                "style_index": 0,
                "style_name": "Owned Trim",
                "style_index_readback": 0,
            },
        }
    )
    receipt = make_receipt_v4(
        parsed,
        outcome,
        secret=context.secret,
        native_entry_state="returned",
        physical_instance_key=context.instance.key,
        plugin_nonce=context.instance.plugin_session_nonce,
        document_id="doc",
    )
    for key, value in (("command", wire), ("receipt", receipt)):
        raw = json.dumps(value).encode()
        ref = pair[key]
        files[ref["path"]] = raw
        ref.update(size=len(raw), sha256=hashlib.sha256(raw).hexdigest())
    pin = pins["FC-051"]["trim"][0]
    pin.update(
        command_sha256=parsed.command_sha256,
        capability_id="api.import_api.ImportTrim",
        projections=[{"target": "trim", "source": "native_primitive", "path": []}],
    )
    context.command_sha256_by_case["FC-051"] = [
        parsed.command_sha256 if v == old_hash else v
        for v in context.command_sha256_by_case["FC-051"]
    ]
    result = qualify_surface_proof(
        proof, context=context, stage_bindings=pins, read_evidence=files.__getitem__
    )
    assert result["FC-051"]["status"] == "PASS", result
    assert result["FC-051"]["actual"]["trim"]["kind"] == "native_primitive"
    assert "after_ids" not in result["FC-051"]["actual"]["trim"]


def test_f09_advanced_assets_and_bindings_construct_real_primitive_profiles(sealed_driver):
    module, sealed, driver, runtime, declaration_path, put = sealed_driver
    declaration = json.loads(declaration_path.read_text())
    declaration["advanced_assets"] = generate_advanced_fixtures(
        sealed / "execution-inputs/outputs/advanced"
    )
    put(declaration_path, declaration)
    bindings_path = sealed / "execution-inputs/bindings.json"
    bindings = json.loads(bindings_path.read_text())
    bindings.update({"api." + cap: {} for family in FAMILIES.values() for cap in family})
    put(bindings_path, bindings)
    result = module.inputs_from_native_run(Path.cwd(), sealed, driver, runtime)
    for domain in ("graphic", "trim", "stitch"):
        assert result["profiles"][domain]["profile_id"] == "final.advanced"
        assert result["profiles"][domain]["payload"]["domain"] == domain
    assert any(r["scenario"] == "retopology" for r in result["unresolved_scenarios"])
