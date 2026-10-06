"""Ordinary authoring graphic catalogs and new, explicitly positioned placements.

execute("list_graphic_styles", {}, load_module)
execute("place_graphic", kwargs, load_module)

Placement requires pattern_index, expected_pattern_name, x, y, width, height,
rotation, z_offset; absolute image_path OR (style_index, expected_style_name); and
face_raw OR (face, face_mapping="MD<running build>", e.g. "MD2026.1.219"). No retry or
reassignment.
"""

import math
from pathlib import Path

from .graphic_catalog import (
    GRAPHIC_FACE_MAPPINGS,
    catalog_addition,
    graphic_face,
    graphic_json_status,
    mapping_build,
    parse_style_catalog,
)


def _count(value):
    if type(value) is not int or not 0 <= value <= 16383:
        raise ValueError("GRAPHIC_NATIVE_COUNT_INVALID")
    return value


def _index(value):
    if type(value) is not int or not 0 <= value <= 16383:
        raise ValueError("GRAPHIC_TARGET_INDEX_INVALID")
    return value


def _name(value):
    if type(value) is not str or not value or "\x00" in value:
        raise ValueError("GRAPHIC_EXPECTED_NAME_REQUIRED")
    return value


def _placement(kwargs):
    required = {
        "pattern_index",
        "expected_pattern_name",
        "x",
        "y",
        "width",
        "height",
        "rotation",
        "z_offset",
    }
    optional = {
        "image_path",
        "style_index",
        "expected_style_name",
        "face_raw",
        "face",
        "face_mapping",
    }
    if not required <= kwargs.keys() or kwargs.keys() - required - optional:
        raise ValueError("GRAPHIC_EXPLICIT_PLACEMENT_ARGUMENTS_REQUIRED")
    _index(kwargs["pattern_index"])
    _name(kwargs["expected_pattern_name"])
    for key in ("x", "y", "width", "height", "rotation", "z_offset"):
        value = kwargs[key]
        if type(value) not in (int, float) or not math.isfinite(value):
            raise ValueError("GRAPHIC_PLACEMENT_MUST_BE_FINITE:" + key)
    if kwargs["width"] <= 0 or kwargs["height"] <= 0:
        raise ValueError("GRAPHIC_PLACEMENT_DIMENSIONS_MUST_BE_POSITIVE")
    if "image_path" in kwargs:
        if "style_index" in kwargs or "expected_style_name" in kwargs:
            raise ValueError("GRAPHIC_SOURCE_AMBIGUOUS")
        path = Path(_name(kwargs["image_path"]))
        if not path.is_absolute():
            raise ValueError("GRAPHIC_IMAGE_PATH_MUST_BE_ABSOLUTE")
        try:
            path = path.resolve(strict=True)
        except (OSError, RuntimeError):
            raise ValueError("GRAPHIC_IMAGE_FILE_REQUIRED") from None
        if not path.is_file():
            raise ValueError("GRAPHIC_IMAGE_FILE_REQUIRED")
    else:
        if "style_index" not in kwargs or "expected_style_name" not in kwargs:
            raise ValueError("GRAPHIC_STYLE_IDENTITY_REQUIRED")
        _index(kwargs["style_index"])
        _name(kwargs["expected_style_name"])
        path = None
    if "face_raw" in kwargs:
        if "face" in kwargs or "face_mapping" in kwargs or type(kwargs["face_raw"]) is not int:
            raise ValueError("GRAPHIC_FACE_AMBIGUOUS_OR_INVALID")
        face = graphic_face(kwargs["face_raw"])
    else:
        if type(kwargs.get("face")) is not str:
            raise ValueError("GRAPHIC_FACE_REQUIRED")
        face = graphic_face(kwargs["face"], kwargs.get("face_mapping"))
    return path, face


def execute(name, kwargs, load_module):
    """Execute once on the native thread; uncertainty is returned, never replayed.

    changed is always boolean: a confirmed change OR a dispatched mutation means
    True, including possible effects when readback is unavailable. changed_verified
    is True only when readback confirms a change; it does not prove full success.
    native_started covers reads too; mutation_started marks mutation dispatch.
    """
    native_started = False
    mutation_started = False
    known_change = False
    details = {}
    phase = "preflight"

    def reply(status, effect_state, reason=None):
        result = {
            "status": status,
            "changed": known_change or mutation_started,
            "changed_verified": known_change,
            "effect_state": effect_state,
            "native_started": native_started,
            "mutation_started": mutation_started,
            "result": {**details, "phase": phase},
            # Always present: the dispatcher copies it over its "call_returned" default.
            "success_scope": "not_confirmed",
        }
        if status == "ok":
            result["success_scope"] = (
                "graphic_style_catalog"
                if name == "list_graphic_styles"
                else "graphic_item_count_and_style_identity"
            )
        if reason is not None:
            result["reason_code"] = reason
            result["error"] = reason
            result["retry_safe"] = not mutation_started
        return result

    def call(function, *args):
        nonlocal native_started
        native_started = True
        return function(*args)

    def required(module, function):
        native = getattr(module, function, None)
        if not callable(native):
            raise ValueError("GRAPHIC_NATIVE_FUNCTION_UNAVAILABLE:" + function)
        return native

    try:
        if type(kwargs) is not dict:
            raise ValueError("GRAPHIC_ARGUMENTS_INVALID")
        if name not in {"list_graphic_styles", "place_graphic"}:
            raise ValueError("GRAPHIC_WORKFLOW_UNAVAILABLE")
        if name == "list_graphic_styles":
            if kwargs:
                raise ValueError("GRAPHIC_CATALOG_TAKES_NO_ARGUMENTS")
            utility = load_module("utility_api")
            catalog = parse_style_catalog(call(required(utility, "GetGraphicStyleListWithIndex")))
            details.update(
                {
                    "styles": [
                        {"index": index, "name": label} for index, label in sorted(catalog.items())
                    ],
                    "catalog_source": "GetGraphicStyleListWithIndex",
                    "scope": "Object Browser styles including unused entries; placed instances not "
                    "inferred",
                    "known_face_mappings": GRAPHIC_FACE_MAPPINGS,
                }
            )
            phase = "catalog_read"
            return reply("ok", "none")

        path, face = _placement(kwargs)
        utility = load_module("utility_api")
        patterns = load_module("pattern_api")
        read_catalog = required(utility, "GetGraphicStyleListWithIndex")
        read_quantity = required(utility, "GetTotalGraphicItemQuantity")
        read_pattern_count = required(patterns, "GetPatternCount")
        read_pattern_name = required(patterns, "GetPatternPieceName")
        add = getattr(utility, "AddGraphicStyleToPatternV2", None)
        v2 = callable(add)
        if not v2:
            add = required(utility, "AddGraphicStyleToPattern")
        import_style = (
            required(load_module("import_api"), "ImportGraphicStyleFromImage")
            if path is not None
            else None
        )
        if "face" in kwargs:
            # Refuse semantic labels on an unobserved build. The explicit raw
            # option remains available without claiming any cross-version meaning.
            version = tuple(
                call(required(utility, function))
                for function in ("GetMajorVersion", "GetMinorVersion", "GetPatchVersion")
            )
            if any(type(part) is not int for part in version) or version != mapping_build(
                kwargs.get("face_mapping")
            ):
                raise ValueError("GRAPHIC_FACE_MAPPING_BUILD_MISMATCH_USE_FACE_RAW")
        target = kwargs["pattern_index"]

        def state():
            count = _count(call(read_pattern_count))
            if target >= count:
                raise ValueError("GRAPHIC_PATTERN_TARGET_STALE")
            return {
                "pattern_count": count,
                "pattern_name": _name(call(read_pattern_name, target)),
                "catalog": parse_style_catalog(call(read_catalog)),
                "quantity": _count(call(read_quantity)),
            }

        before = state()
        if before["pattern_name"] != kwargs["expected_pattern_name"]:
            raise ValueError("GRAPHIC_PATTERN_IDENTITY_CHANGED")
        if path is None:
            index = kwargs["style_index"]
            if before["catalog"].get(index) != kwargs["expected_style_name"]:
                raise ValueError("GRAPHIC_STYLE_IDENTITY_CHANGED")
        details.update(
            {
                "pattern_index": target,
                "pattern_name": before["pattern_name"],
                "native_function": "AddGraphicStyleToPatternV2"
                if v2
                else "AddGraphicStyleToPattern",
                "requested_placement": {
                    key: kwargs[key]
                    for key in ("x", "y", "width", "height", "rotation", "z_offset")
                },
                "face_raw": face,
                "face_mapping": kwargs.get("face_mapping"),
                "placement_verified": False,
                "scope": "native item quantity and selected style; exact placement geometry not "
                "independently read back",
            }
        )
        if path is not None:
            # All target, numeric, enum, file and native-function preflight has
            # completed before even an unused Object Browser style is imported.
            phase = "import"
            mutation_started = True
            imported = call(import_style, str(path))
            after_import = state()
            change = catalog_addition(before["catalog"], after_import["catalog"])
            known_change = after_import != before
            details["import_observation"] = change
            if (
                imported is not True
                or not change["matched"]
                or after_import["pattern_count"] != before["pattern_count"]
                or after_import["pattern_name"] != before["pattern_name"]
                or after_import["quantity"] != before["quantity"]
            ):
                return reply(
                    "unknown_outcome",
                    "partial" if known_change else "unknown",
                    "GRAPHIC_IMPORT_NOT_UNAMBIGUOUS_NO_REPLAY",
                )
            index = change["style_index"]
            before = after_import
        details.update({"style_index": index, "style_name": before["catalog"][index]})
        phase = "placement_preflight"
        fresh = state()
        if fresh != before:
            known_change = known_change or fresh != before
            raise ValueError("GRAPHIC_TARGET_CHANGED_BEFORE_PLACEMENT")
        phase = "placement"
        mutation_started = True
        returned = call(
            add,
            target,
            index,
            float(kwargs["x"]),
            float(kwargs["y"]),
            float(kwargs["width"]),
            float(kwargs["height"]),
            face,
            float(kwargs["z_offset"]),
            float(kwargs["rotation"]),
        )
        after = state()
        known_change = known_change or after != before
        status = graphic_json_status(returned) if v2 else None
        succeeded = status is not None and status.lower() == "success" if v2 else returned is True
        details.update(
            {
                "native_status": status,
                "before_quantity": before["quantity"],
                "after_quantity": after["quantity"],
            }
        )
        if (
            not succeeded
            or after["quantity"] != before["quantity"] + 1
            or after["catalog"] != before["catalog"]
            or after["pattern_count"] != before["pattern_count"]
            or after["pattern_name"] != before["pattern_name"]
        ):
            return reply(
                "unknown_outcome",
                "partial" if known_change else "unknown",
                "GRAPHIC_PLACEMENT_READBACK_FAILED_NO_REPLAY",
            )
        phase = "placement_readback"
        return reply("ok", "applied")
    except Exception as error:
        if not mutation_started:
            return reply("precondition_failed", "none", str(error))
        return reply("unknown_outcome", "partial" if known_change else "unknown", str(error))
