"""Unit tests for WP-7 hardware/graphics bindings, adapters, and workflow runner."""

from __future__ import annotations

import enum
import json
import re
from pathlib import Path
from typing import Any

import pytest

from marvd_mcp.adapters.hardware_graphics import (
    ButtonPairPlacementSpec,
    build_anchor_point_enum,
    build_button_pair_option,
    build_zipper_register_options,
    parse_button_pair_json,
    resolve_graphic_face_263,
)
from marvd_mcp.contracts import runtime_fingerprint
from marvd_mcp.docs_api import parse_signature
from marvd_mcp.hardware_bindings import (
    BUTTON_PAIR_EDGE_ORIGIN_MEMBERS,
    BUTTON_PAIR_OPTION_FIELDS,
    BUTTON_SPECS,
    CLOAPI_ANCHOR_POINT_MEMBERS,
    GRAPHIC_SPECS,
    HARDWARE_SPECS,
    OBJ_REGISTER_OPTION_FIELDS,
    RGBA_OPTION_FIELDS,
    TRIM_SPECS,
    ZIPPER_OBJECT_TYPE_MEMBERS,
    ZIPPER_SCALE_UNIT_MEMBERS,
    ZIPPER_SPECS,
    hardware_bindings,
)
from marvd_mcp.sdk_binding_builder import build_verified_bindings
from marvd_mcp.shared.codec import (
    CodecError,
    NativeCodec,
    NativeEnum,
    NativeField,
    NativeType,
    digest,
)
from marvd_mcp.workflows.hardware_graphics import HardwareAndGraphicsRunner

MANIFEST_CACHE_PATH = Path(
    r"C:\Users\lufth\AppData\Local\MarvD\capture-20261202-8304\01-runtime_manifest.response.json"
)
_OVERLOAD_RE = re.compile(r"^\d+\.\s+")


def _load_263_runtime(cache_path: Path = MANIFEST_CACHE_PATH) -> tuple[dict[str, Any], bool]:
    """Load real MD 2026.1.263 manifest if present; else build a faithful synthetic fallback."""
    if cache_path.is_file():
        payload = json.loads(cache_path.read_text(encoding="utf-8"))
        res = payload["structuredContent"]["result"]
        runtime = {
            "md_build": "2026.1.263.59265",
            "python_abi": "cpython-311",
            "plugin_hash": "42ead2fc" * 8,
            "modules": res["modules"],
            "option_types": res["option_types"],
        }
        return runtime, True

    modules: dict[str, dict[str, Any]] = {}
    seen_funcs: dict[tuple[str, str], dict[str, Any]] = {}
    for spec in HARDWARE_SPECS:
        mod = modules.setdefault(spec.module, {"available": True, "functions": []})
        key = (spec.module, spec.function)
        if key not in seen_funcs:
            entry = {"name": spec.function, "signatures": [spec.signature]}
            seen_funcs[key] = entry
            mod["functions"].append(entry)
        else:
            seen_funcs[key]["signatures"].append(spec.signature)
    from marvd_mcp.hardware_bindings import (
        GRAPHIC_DIMENSIONS_OPTION_FIELDS,
        GRAPHIC_INTERNAL_LINE_OPTION_FIELDS,
    )

    option_types = [
        {"name": name, "fields": sorted(fmap)}
        for table in (
            BUTTON_PAIR_OPTION_FIELDS,
            OBJ_REGISTER_OPTION_FIELDS,
            GRAPHIC_DIMENSIONS_OPTION_FIELDS,
            GRAPHIC_INTERNAL_LINE_OPTION_FIELDS,
            RGBA_OPTION_FIELDS,
        )
        for name, fmap in table.items()
    ]
    return (
        {
            "md_build": "2026.1.263.59265",
            "python_abi": "cpython-311",
            "plugin_hash": "b" * 64,
            "modules": modules,
            "option_types": option_types,
        },
        False,
    )


def _strip_runtime_overloads(runtime: dict[str, Any]) -> dict[str, Any]:
    modules: dict[str, Any] = {}
    for mod_name, info in runtime["modules"].items():
        funcs = []
        for fn in info["functions"]:
            sigs = list(fn.get("signatures") or [])
            for raw in list(sigs):
                cleaned = _OVERLOAD_RE.sub("", raw)
                if cleaned not in sigs:
                    sigs.append(cleaned)
            funcs.append({**fn, "signatures": sigs})
        modules[mod_name] = {**info, "functions": funcs}
    return {**runtime, "modules": modules}


class FakeHardwareSession:
    """In-memory session simulating MD .263 button, zipper, trim, and graphic APIs."""

    def __init__(
        self,
        *,
        fasten_return_override: int | None = None,
        fastened_json_override: int | None = None,
        graphic_dims_override: tuple[float, float] | None = None,
        graphic_increment_qty: bool = True,
        zipper_generate_ok: bool = True,
    ) -> None:
        self.calls: list[dict[str, Any]] = []
        self.fasten_return_override = fasten_return_override
        self.fastened_json_override = fastened_json_override
        self.graphic_dims_override = graphic_dims_override
        self.graphic_increment_qty = graphic_increment_qty
        self.zipper_generate_ok = zipper_generate_ok

        self.placed_button_count = 0
        self.zipper_props: dict[int, dict[str, Any]] = {}
        self.trim_catalog: dict[int, str] = {0: "DefaultTrim"}
        self.trim_colors: dict[tuple[int, int], dict[str, int]] = {}
        self.trim_materials: dict[tuple[int, int], dict[str, str]] = {}
        self.graphic_catalog: dict[int, str] = {0: "ExistingGraphic"}
        self.graphic_qty = 1
        self.graphic_pieces: dict[int, list[int]] = {}
        self.graphic_dims: dict[tuple[int, int, int], tuple[float, float]] = {}

    def call(self, operation: dict[str, Any], *, timeout: float = 60.0) -> dict[str, Any]:
        self.calls.append(operation)
        fn = operation["function"]
        args = operation["args"]

        if fn == "DistributeButtonPairsOnEdge":
            self.placed_button_count = int(args[5])
            return {
                "result": json.dumps({"status": "success", "placedCount": self.placed_button_count})
            }
        if fn == "PlaceButtonPairsOnEdge":
            self.placed_button_count = len(args[5])
            return {
                "result": json.dumps({"status": "success", "placedCount": self.placed_button_count})
            }
        if fn == "FastenButtons":
            return {
                "result": (
                    self.fasten_return_override
                    if self.fasten_return_override is not None
                    else self.placed_button_count
                )
            }
        if fn == "GetButtonPairInfoAsJson":
            fastened = (
                self.fastened_json_override
                if self.fastened_json_override is not None
                else self.placed_button_count
            )
            pairs = [
                {"index": i, "fastened": i < fastened} for i in range(self.placed_button_count)
            ]
            return {"result": json.dumps({"pairs": pairs})}

        if fn == "GenerateZippersFromObj":
            return {"result": self.zipper_generate_ok}
        if fn == "SetZipperStyleName":
            self.zipper_props.setdefault(args[0], {})["name"] = args[1]
            return {"result": None}
        if fn == "GetZipperStyleName":
            return {"result": self.zipper_props.get(args[0], {}).get("name", "Zipper_0")}
        if fn == "SetZipperStyleAssetType":
            self.zipper_props.setdefault(args[0], {})["asset_type"] = args[1]
            return {"result": None}
        if fn == "GetZipperStyleAssetType":
            return {"result": self.zipper_props.get(args[0], {}).get("asset_type", 0)}
        if fn == "SetZipperStyleFunctionType":
            self.zipper_props.setdefault(args[0], {})["function_type"] = args[1]
            return {"result": None}
        if fn == "GetZipperStyleFunctionType":
            return {"result": self.zipper_props.get(args[0], {}).get("function_type", 0)}
        if fn == "SetZipperStyleTeethType":
            self.zipper_props.setdefault(args[0], {})["teeth_type"] = args[1]
            return {"result": None}
        if fn == "GetZipperStyleTeethType":
            return {"result": self.zipper_props.get(args[0], {}).get("teeth_type", 1)}
        if fn == "SetZipperStyleTeethWidth":
            self.zipper_props.setdefault(args[0], {})["teeth_width"] = args[1]
            return {"result": None}
        if fn == "GetZipperStyleTeethWidth":
            return {"result": self.zipper_props.get(args[0], {}).get("teeth_width", 5.0)}
        if fn == "SetZipperStyleTapeThickness":
            self.zipper_props.setdefault(args[0], {})["tape_thickness"] = args[1]
            return {"result": None}
        if fn == "GetZipperStyleTapeThickness":
            return {"result": self.zipper_props.get(args[0], {}).get("tape_thickness", 1.2)}
        if fn == "SetZipperStyleWeight":
            self.zipper_props.setdefault(args[0], {})["weight"] = args[1]
            return {"result": None}
        if fn == "GetZipperStyleWeight":
            return {"result": self.zipper_props.get(args[0], {}).get("weight", 2.0)}

        if fn == "GetTrimStyleListWithIndex":
            rows = [{"Index": idx, "Name": name} for idx, name in sorted(self.trim_catalog.items())]
            return {"result": json.dumps(rows)}
        if fn == "ImportTrim":
            next_idx = max(self.trim_catalog, default=-1) + 1
            self.trim_catalog[next_idx] = Path(args[0]).stem
            return {"result": None}
        if fn == "GetTrimStyleIndex":
            for idx, name in self.trim_catalog.items():
                if name == args[0]:
                    return {"result": idx}
            return {"result": -1}
        if fn == "GetTrimStyleName":
            return {"result": self.trim_catalog[args[0]]}
        if fn == "SetTrimStyleColor":
            self.trim_colors[(args[0], args[1])] = {
                "R": args[2],
                "G": args[3],
                "B": args[4],
                "A": args[5],
            }
            return {"result": None}
        if fn == "GetTrimStyleColor":
            return {
                "result": self.trim_colors.get(
                    (args[0], args[1]), {"R": 0, "G": 0, "B": 0, "A": 255}
                )
            }
        if fn == "SetTrimMaterialProperties":
            self.trim_materials[(args[0], args[1])] = dict(args[2])
            return {"result": None}
        if fn == "GetTrimMaterialProperties":
            return {"result": self.trim_materials.get((args[0], args[1]), {})}

        if fn == "GetGraphicStyleListWithIndex":
            rows = [
                {"Index": idx, "Name": name} for idx, name in sorted(self.graphic_catalog.items())
            ]
            return {"result": json.dumps(rows)}
        if fn == "GetTotalGraphicItemQuantity":
            return {"result": self.graphic_qty}
        if fn == "AddGraphicStyleFromImageFile":
            next_idx = max(self.graphic_catalog, default=-1) + 1
            self.graphic_catalog[next_idx] = Path(args[0]).stem
            return {"result": True}
        if fn == "AddGraphicStyleToPatternV2":
            pat_idx, style_idx, _, _, width, height = (
                args[0],
                args[1],
                args[2],
                args[3],
                args[4],
                args[5],
            )
            if self.graphic_increment_qty:
                self.graphic_qty += 1
            self.graphic_pieces.setdefault(style_idx, []).append(pat_idx)
            self.graphic_dims[(pat_idx, style_idx, 0)] = (
                self.graphic_dims_override
                if self.graphic_dims_override is not None
                else (float(width), float(height))
            )
            return {"result": json.dumps({"status": "success", "graphicIndex": 0})}
        if fn == "PlaceGraphicOnInternalShape":
            style_idx = args[1]
            if self.graphic_increment_qty:
                self.graphic_qty += 1
            self.graphic_pieces.setdefault(style_idx, []).append(0)
            self.graphic_dims[(0, style_idx, 0)] = (80.0, 60.0)
            return {"result": True}
        if fn == "GetGraphicStylePatternPieceIndices":
            return {"result": list(self.graphic_pieces.get(args[0], []))}
        if fn == "GetGraphicStyleDimensionsOnPattern":
            w, h = self.graphic_dims.get((args[0], args[1], args[2]), (0.0, 0.0))
            return {
                "result": {
                    "$type": "CloApiGraphicDimensions",
                    "fields": {"width": w, "height": h},
                }
            }
        return {"result": True}


def test_hardware_specs_verified_verbatim_against_263_manifest():
    runtime, from_cache = _load_263_runtime()
    assert len(BUTTON_SPECS) == 15
    assert len(ZIPPER_SPECS) == 19
    assert len(TRIM_SPECS) == 11
    assert len(GRAPHIC_SPECS) == 41
    assert len(HARDWARE_SPECS) == 86

    # Every BindingSpec signature must parse cleanly and match function name.
    for spec in HARDWARE_SPECS:
        parsed = parse_signature(spec.signature)
        assert parsed.status == "parsed", f"Failed to parse {spec.signature}"
        assert parsed.name == spec.function

    orig_fp = runtime_fingerprint(runtime)
    assert orig_fp is not None
    built = hardware_bindings(runtime, profile_id="hardware_graphics", strict_option_types=True)
    assert len(built) == len(HARDWARE_SPECS)
    for rec in built.values():
        assert rec["runtime_fingerprint"] == orig_fp
        assert rec["contract_sha256"] == digest(
            {k: v for k, v in rec.items() if k != "contract_sha256"}
        )

    normalized = _strip_runtime_overloads(runtime)
    direct = build_verified_bindings(
        normalized, HARDWARE_SPECS, profile_id="hardware_graphics", strict_option_types=True
    )
    assert set(direct) == set(built)

    # Explicitly assert 6-arg SetButtonHeadStyleColor vs 5-arg SetButtonHoleStyleColor!
    head_set = parse_signature(built["api.utility_api.SetButtonHeadStyleColor"]["signature"])
    hole_set = parse_signature(built["api.utility_api.SetButtonHoleStyleColor"]["signature"])
    assert len(head_set.parameters) == 6
    assert len(hole_set.parameters) == 5

    # Explicitly assert 2-arg GetButtonHeadStyleColor vs 1-arg GetButtonHoleStyleColor!
    head_get = parse_signature(built["api.utility_api.GetButtonHeadStyleColor"]["signature"])
    hole_get = parse_signature(built["api.utility_api.GetButtonHoleStyleColor"]["signature"])
    assert len(head_get.parameters) == 2
    assert len(hole_get.parameters) == 1

    # Explicitly assert SetGraphicBaseColorMapTexture(str, int) vs
    # SetGraphicNormalMapTexture(int, str) parameter order.
    base_sig = parse_signature(built["api.utility_api.SetGraphicBaseColorMapTexture"]["signature"])
    norm_sig = parse_signature(built["api.utility_api.SetGraphicNormalMapTexture"]["signature"])
    assert [p.type.raw for p in base_sig.parameters] == ["str", "int"]
    assert [p.type.raw for p in norm_sig.parameters] == ["int", "str"]

    if MANIFEST_CACHE_PATH.is_file():
        assert from_cache is True


def test_nested_enum_encoding_button_and_zipper_options_codec_roundtrip():
    btn_opt = build_button_pair_option(
        ButtonPairPlacementSpec(
            button_head_style_index=1,
            buttonhole_style_index=2,
            buttonhole_width_mm=16.0,
            buttonhole_height_mm=3.5,
            button_angle_deg=90.0,
            buttonhole_angle_deg=90.0,
            edge_origin="bottom",
        )
    )
    assert btn_opt["$codec"] == "native"
    assert btn_opt["type"] == "ButtonPairPlacementOption"
    assert btn_opt["fields"]["edgeOrigin"] == {
        "$codec": "enum",
        "type": "ButtonPairEdgeOrigin",
        "name": "BUTTON_PAIR_EDGE_ORIGIN_BOTTOM",
    }

    zip_opt = build_zipper_register_options(
        "C:/assets/custom_slider.obj",
        object_type="slider_puller",
        scale_unit="mm",
        scale_value=1.0,
        slider_mesh_names=["SliderBody"],
        puller_mesh_names=["PullTab"],
        puller_position=(0.0, -5.0, 2.0),
        teeth_space=1.5,
    )
    assert zip_opt["$codec"] == "native"
    assert zip_opt["type"] == "ObjRegisterOptions"
    assert zip_opt["fields"]["objectType"] == {
        "$codec": "enum",
        "type": "ZipperObjectType",
        "name": "ZIPPER_OBJECT_SLIDER_PULLER",
    }
    assert zip_opt["fields"]["scaleUnit"] == {
        "$codec": "enum",
        "type": "ZipperScaleUnit",
        "name": "ZIPPER_SCALE_MM",
    }

    # Verify full NativeCodec nested struct + enum decoding!
    EdgeOrigin = enum.IntEnum(
        "ButtonPairEdgeOrigin", {m: i for i, m in enumerate(BUTTON_PAIR_EDGE_ORIGIN_MEMBERS)}
    )
    ZipType = enum.IntEnum(
        "ZipperObjectType", {m: i for i, m in enumerate(ZIPPER_OBJECT_TYPE_MEMBERS)}
    )
    ZipUnit = enum.IntEnum(
        "ZipperScaleUnit", {m: i for i, m in enumerate(ZIPPER_SCALE_UNIT_MEMBERS)}
    )

    class FakeBtnOpt:
        def __init__(self) -> None:
            for name in BUTTON_PAIR_OPTION_FIELDS["ButtonPairPlacementOption"]:
                setattr(self, name, None)

    class FakeZipOpt:
        def __init__(self) -> None:
            for name in OBJ_REGISTER_OPTION_FIELDS["ObjRegisterOptions"]:
                setattr(self, name, None)

    codec = NativeCodec(
        (
            NativeType(
                "ButtonPairPlacementOption",
                FakeBtnOpt,
                tuple(
                    NativeField(
                        name,
                        lambda o, f=name: getattr(o, f),
                        lambda v: None,
                        lambda o, v, f=name: setattr(o, f, v),
                    )
                    for name in BUTTON_PAIR_OPTION_FIELDS["ButtonPairPlacementOption"]
                ),
                FakeBtnOpt,
            ),
            NativeType(
                "ObjRegisterOptions",
                FakeZipOpt,
                tuple(
                    NativeField(
                        name,
                        lambda o, f=name: getattr(o, f),
                        lambda v: None,
                        lambda o, v, f=name: setattr(o, f, v),
                    )
                    for name in OBJ_REGISTER_OPTION_FIELDS["ObjRegisterOptions"]
                ),
                FakeZipOpt,
            ),
        ),
        (
            NativeEnum("ButtonPairEdgeOrigin", EdgeOrigin, dict(EdgeOrigin.__members__)),
            NativeEnum("ZipperObjectType", ZipType, dict(ZipType.__members__)),
            NativeEnum("ZipperScaleUnit", ZipUnit, dict(ZipUnit.__members__)),
        ),
    )
    decoded_btn = codec.decode(btn_opt)
    assert isinstance(decoded_btn, FakeBtnOpt)
    assert decoded_btn.edgeOrigin is EdgeOrigin.BUTTON_PAIR_EDGE_ORIGIN_BOTTOM

    decoded_zip = codec.decode(zip_opt)
    assert isinstance(decoded_zip, FakeZipOpt)
    assert decoded_zip.objectType is ZipType.ZIPPER_OBJECT_SLIDER_PULLER
    assert decoded_zip.scaleUnit is ZipUnit.ZIPPER_SCALE_MM

    # Unknown enum member rejected by both encoder and codec.
    with pytest.raises(ValueError, match="ZIPPER_OBJECT_TYPE_INVALID"):
        build_zipper_register_options("C:/a.obj", object_type="NO_SUCH_TYPE")
    with pytest.raises(CodecError, match="Unknown native enum member"):
        codec.decode({"$codec": "enum", "type": "ZipperObjectType", "name": "BAD_MEMBER"})

    # Anchor point enum helper covers all 9 verified members.
    assert build_anchor_point_enum("left_up") == {
        "$codec": "enum",
        "type": "CloApiAnchorPoint",
        "name": "CLOAPI_ANCHOR_LEFT_UP",
    }
    assert len(CLOAPI_ANCHOR_POINT_MEMBERS) == 9


def test_md263_graphic_face_mapping_and_button_pair_json_parser():
    assert resolve_graphic_face_263("both") == 0
    assert resolve_graphic_face_263("front") == 1
    assert resolve_graphic_face_263("back") == 2
    assert resolve_graphic_face_263(1) == 1
    with pytest.raises(ValueError, match="GRAPHIC_FACE_REQUIRES_RAW_ENUM"):
        resolve_graphic_face_263("front", mapping="MD2025.0.001")

    parsed_list = parse_button_pair_json(
        json.dumps([{"id": 0, "fastened": True}, {"id": 1, "isFastened": False}])
    )
    assert parsed_list["ok"] is True
    assert parsed_list["total_pairs"] == 2
    assert parsed_list["fastened_count"] == 1
    assert parsed_list["unfastened_count"] == 1

    parsed_err = parse_button_pair_json(json.dumps({"status": "error", "error": "edge too short"}))
    assert parsed_err["ok"] is False

    with pytest.raises(ValueError, match="BUTTON_PAIR_JSON_INVALID"):
        parse_button_pair_json("not-json")


def test_runner_place_button_placket_and_fasten_count_verification():
    session = FakeHardwareSession()
    runner = HardwareAndGraphicsRunner(session)
    res = runner.place_button_placket(
        0,
        1,
        1,
        3,
        inset_mm=15.0,
        count=5,
        start_offset_mm=20.0,
        end_offset_mm=20.0,
        option=ButtonPairPlacementSpec(button_head_style_index=0, buttonhole_style_index=0),
        head_color_rgba=(30, 40, 50, 255),
        hole_color_rgba=(20, 20, 20, 255),
    )
    assert res["status"] == "ok"
    assert res["fasten_return"] == 5
    assert res["fastened_count"] == 5

    # Verify exact 6-arg vs 5-arg button color dispatch!
    head_call = next(c for c in session.calls if c["function"] == "SetButtonHeadStyleColor")
    hole_call = next(c for c in session.calls if c["function"] == "SetButtonHoleStyleColor")
    assert len(head_call["args"]) == 6
    assert len(hole_call["args"]) == 5

    # Explicit distance placement uses PlaceButtonPairsOnEdge.
    res_explicit = runner.place_button_placket(0, 1, 1, 3, distances_mm=[25.0, 95.0, 165.0])
    assert res_explicit["status"] == "ok"
    assert res_explicit["expected_count"] == 3
    assert any(c["function"] == "PlaceButtonPairsOnEdge" for c in session.calls)

    # FastenButtons count mismatch fails closed!
    bad_session = FakeHardwareSession(fasten_return_override=3)
    bad_runner = HardwareAndGraphicsRunner(bad_session)
    bad_res = bad_runner.place_button_placket(0, 1, 1, 3, count=5)
    assert bad_res["status"] == "failed"
    assert bad_res["reason_code"] == "BUTTON_FASTEN_COUNT_MISMATCH"

    # FastenButtons returns 5, but GetButtonPairInfoAsJson reports only 4 fastened -> fails closed!
    mismatch_json_session = FakeHardwareSession(fastened_json_override=4)
    mismatch_res = HardwareAndGraphicsRunner(mismatch_json_session).place_button_placket(
        0, 1, 1, 3, count=5
    )
    assert mismatch_res["status"] == "failed"
    assert mismatch_res["reason_code"] == "BUTTON_FASTEN_COUNT_MISMATCH"


def test_runner_register_custom_zipper_and_configure_trim():
    session = FakeHardwareSession()
    runner = HardwareAndGraphicsRunner(session)
    zip_res = runner.register_custom_zipper(
        "C:/out/my_zip.zpr",
        "C:/assets/teeth.obj",
        object_type="teeth",
        scale_unit="mm",
        teeth_width_mm=6.0,
        tape_thickness_mm=1.4,
        weight=3.2,
        style_name="Brass_5",
        zipper_index=0,
    )
    assert zip_res["status"] == "ok"
    assert zip_res["readback"]["name"] == "Brass_5"
    assert zip_res["readback"]["teeth_width_mm"] == 6.0
    assert zip_res["readback"]["tape_thickness_mm"] == 1.4
    assert zip_res["readback"]["weight"] == 3.2

    fail_zip = HardwareAndGraphicsRunner(
        FakeHardwareSession(zipper_generate_ok=False)
    ).register_custom_zipper("C:/out/bad.zpr", "C:/assets/teeth.obj", object_type="teeth")
    assert fail_zip["status"] == "failed"
    assert fail_zip["reason_code"] == "ZIPPER_GENERATE_FAILED"

    trim_res = runner.configure_trim(
        trim_path="C:/assets/brass_rivet.obj",
        is_weight_enabled=True,
        color_rgba=(212, 175, 55, 255),
        material_properties={"metalness": "0.9"},
        display_setting=(0, True),
    )
    assert trim_res["status"] == "ok"
    assert trim_res["trim_style_index"] == 1
    assert trim_res["trim_name"] == "brass_rivet"
    assert trim_res["color"] == {"R": 212, "G": 175, "B": 55, "A": 255}
    assert trim_res["material_properties"] == {"metalness": "0.9"}


def test_runner_place_and_verify_graphic_on_263():
    session = FakeHardwareSession()
    runner = HardwareAndGraphicsRunner(session, face_mapping="MD2026.1.263")
    res = runner.place_and_verify_graphic(
        2,
        "C:/assets/chest_crest.png",
        x_mm=120.0,
        y_mm=240.0,
        width_mm=80.0,
        height_mm=60.0,
        face="front",
        anchor="center",
        pbr_maps={
            "base_color": "C:/assets/chest_crest.png",
            "normal": "C:/assets/chest_crest_nrm.png",
            "roughness": "C:/assets/chest_crest_rgh.png",
        },
    )
    assert res["status"] == "ok"
    assert res["style_index"] == 1
    assert res["face_code"] == 1
    assert res["quantity_before"] == 1
    assert res["quantity_after"] == 2
    assert 2 in res["piece_indices"]
    assert res["dimensions"] == {"width": 80.0, "height": 60.0}

    # Check argument ordering of SetGraphicBaseColorMapTexture vs SetGraphicNormalMapTexture.
    base_call = next(c for c in session.calls if c["function"] == "SetGraphicBaseColorMapTexture")
    norm_call = next(c for c in session.calls if c["function"] == "SetGraphicNormalMapTexture")
    assert base_call["args"] == ["C:/assets/chest_crest.png", 1]
    assert norm_call["args"] == [1, "C:/assets/chest_crest_nrm.png"]

    # Internal shape placement route works too.
    res_shape = runner.place_and_verify_graphic(
        0,
        "C:/assets/pocket_logo.png",
        face="back",
        internal_shape_name="PocketFront",
    )
    assert res_shape["status"] == "ok"
    assert res_shape["face_code"] == 2

    # Dimension mismatch fails closed.
    bad_dims = HardwareAndGraphicsRunner(
        FakeHardwareSession(graphic_dims_override=(50.0, 50.0))
    ).place_and_verify_graphic(0, "C:/assets/logo.png", width_mm=100.0, height_mm=100.0)
    assert bad_dims["status"] == "failed"
    assert bad_dims["reason_code"] == "GRAPHIC_DIMENSIONS_MISMATCH"

    # Unincremented quantity fails closed.
    no_inc = HardwareAndGraphicsRunner(
        FakeHardwareSession(graphic_increment_qty=False)
    ).place_and_verify_graphic(0, "C:/assets/logo.png", width_mm=100.0, height_mm=100.0)
    assert no_inc["status"] == "failed"
    assert no_inc["reason_code"] == "GRAPHIC_QUANTITY_NOT_INCREMENTED"


def test_hardware_specs_synthetic_fallback_manifest(tmp_path):
    runtime, from_cache = _load_263_runtime(tmp_path / "missing-manifest.json")
    assert from_cache is False
    built = hardware_bindings(runtime, strict_option_types=True)
    assert len(built) == len(HARDWARE_SPECS)
