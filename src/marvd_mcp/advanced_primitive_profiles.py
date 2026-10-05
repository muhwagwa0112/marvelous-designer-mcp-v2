"""Reviewed primitive bindings pinned to observed ABI and available documentation."""

import re

from .contracts import runtime_fingerprint
from .contracts.registry import signature_key
from .docs_api import parse_signature
from .shared.codec import digest

FAMILIES = {
    "graphic": {
        "import_api.ImportGraphicStyleFromImage": (("str",), "bool", "graphic_style_created"),
        "utility_api.GetGraphicStyleCount": ((), "int", None),
        "utility_api.GetGraphicStyleName": (("int",), "str", None),
        "utility_api.GetGraphicStyleListWithIndex": ((), "str", None),
        "utility_api.GetTotalGraphicItemQuantity": ((), "int", None),
        "utility_api.AddGraphicStyleToPattern": (
            ("int", "int", "float", "float", "float", "float", "int", "float", "float"),
            "bool",
            "graphic_item_added",
        ),
        "utility_api.AddGraphicStyleToPatternV2": (
            ("int", "int", "float", "float", "float", "float", "int", "float", "float"),
            "str",
            "graphic_item_added",
        ),
    },
    "stitch": {
        "pattern_api.AddSegmentTopstitch": (
            ("int", "int", "int"),
            "bool",
            "segment_topstitch_added",
        ),
        "pattern_api.GetPatternAssignedTopstitchCount": (("int",), "int", None),
        "pattern_api.GetPatternAssignedTopstitchStyleIndex": (("int", "int"), "int", None),
        "utility_api.GetTopStitchCount": (("bool",), "int", None),
        "utility_api.GetTopStitchName": (("int",), "str", None),
        "utility_api.GetTopStitchIndex": (("str",), "int", None),
    },
    "trim": {
        "import_api.ImportTrim": (("str", "bool"), "None", "trim_style_imported"),
        "utility_api.GetTrimStyleCount": (("bool",), "int", None),
        "utility_api.GetTrimStyleName": (("int",), "str", None),
        "utility_api.GetTrimStyleIndex": (("str",), "int", None),
        "utility_api.GetTrimStyleListWithIndex": ((), "str", None),
    },
}

# These concrete signatures are present in the stored native probe but absent
# from the older shipped documentation. Their exact ABI still must match the
# current fingerprinted manifest; do not manufacture a documented signature.
OBSERVED_ONLY = frozenset(
    {
        "utility_api.GetGraphicStyleListWithIndex",
        "utility_api.GetTrimStyleListWithIndex",
        "utility_api.AddGraphicStyleToPatternV2",
    }
)


def advanced_primitive_bindings(official, runtime, *, profile_id="final", family="all"):
    """Call per family from prepare_final_policy.attempt; unknown ABI is rejected.

    No native call or host probing occurs. Parameter names may differ (arg0 versus
    documented names), but arity, scalar types and return type must match exactly.
    """
    fingerprint = runtime_fingerprint(runtime)
    if fingerprint is None:
        raise ValueError("ADVANCED_PRIMITIVE_RUNTIME_IDENTITY_REQUIRED")
    if family not in {*FAMILIES, "all"}:
        raise ValueError("ADVANCED_PRIMITIVE_FAMILY_INVALID")
    specs = {
        k: v
        for name, entries in FAMILIES.items()
        if family in {name, "all"}
        for k, v in entries.items()
    }
    bindings = {}
    for capability, (types, returns, adapter) in specs.items():
        module, function = capability.split(".")
        if function == "AddGraphicStyleToPatternV2" and not any(
            row["name"] == function
            for row in runtime.get("modules", {}).get(module, {}).get("functions", [])
        ):
            # Legacy placement remains available; never retry it after a V2 mutation.
            continue

        def matched(
            manifest,
            observed,
            *,
            module=module,
            function=function,
            capability=capability,
            types=types,
            returns=returns,
        ):
            rows = [
                r
                for r in manifest.get("modules", {}).get(module, {}).get("functions", [])
                if r["name"] == function
            ]
            if len(rows) != 1:
                raise ValueError("ADVANCED_PRIMITIVE_FUNCTION_UNAVAILABLE:" + capability)
            signatures = list(dict.fromkeys(rows[0].get("signatures", [])))
            if (
                observed
                and capability == "import_api.ImportGraphicStyleFromImage"
                and signatures
                and re.fullmatch(
                    re.escape(function) + r"\(\s*\*args\s*,\s*\*\*kwargs\s*\)", signatures[0]
                )
            ):
                # Pybind's dispatcher header is not a callable overload. Only this
                # observed numbered format is stripped; all concrete bodies still
                # undergo the existing parser and exact canonical-equivalence check.
                concrete = []
                for number, text in enumerate(signatures[1:], 1):
                    overload = re.fullmatch(r"([1-9][0-9]*)\.\s+(.+)", text)
                    if overload is None or int(overload[1]) != number:
                        raise ValueError(
                            "ADVANCED_PRIMITIVE_RUNTIME_SIGNATURE_CHANGED:"
                            + capability
                            + ":"
                            + text
                        )
                    concrete.append(overload[2])
                signatures = concrete
            valid = {}
            for text in signatures:
                parsed = parse_signature(text)
                if (
                    parsed.status == "parsed"
                    and parsed.name == function
                    and tuple(p.type.name for p in parsed.parameters) == types
                    and parsed.returns.name == returns
                    and all(
                        not p.type.arguments and p.default_raw is None for p in parsed.parameters
                    )
                ):
                    valid.setdefault(signature_key(parsed), parsed)
                elif observed:
                    raise ValueError(
                        "ADVANCED_PRIMITIVE_RUNTIME_SIGNATURE_CHANGED:" + capability + ":" + text
                    )
            if len(valid) != 1:
                raise ValueError("ADVANCED_PRIMITIVE_SIGNATURE_UNRESOLVED:" + capability)
            return next(iter(valid.values()))

        has_documentation = any(
            row["name"] == function
            for row in official.get("modules", {}).get(module, {}).get("functions", [])
        )
        documented = (
            None
            if capability in OBSERVED_ONLY and not has_documentation
            else matched(official, False)
        )
        actual = matched(runtime, True)
        binding = {
            "profile_id": profile_id,
            "kind": "api",
            "module": module,
            "function": function,
            "workflow": None,
            "signature": actual.raw,
            "documented_signature": documented.raw if documented else None,
            "runtime_fingerprint": fingerprint,
            "effects": ["scene_read", "scene_write"] if adapter else ["scene_read"],
            "return_rule": "VoidReadback"
            if returns == "None"
            else "BooleanSuccess"
            if adapter and returns == "bool"
            else "JSONStatusSuccess"
            if function == "AddGraphicStyleToPatternV2"
            else "GetterValue",
            "required_postconditions": [adapter] if adapter else [],
            "preconditions": [],
            "paths": [],
            "argument_aliases": {
                d.name: a.name
                for d, a in zip(
                    documented.parameters if documented else (), actual.parameters, strict=False
                )
                if d.name != a.name
            },
            "validators": [
                {"argument": p.name, "minimum": 0, "maximum": 16383}
                for p in actual.parameters
                if p.type.name == "int"
            ],
        }
        binding["signature_provenance"] = [
            {"kind": "runtime", "raw": raw}
            for row in runtime["modules"][module]["functions"]
            if row["name"] == function
            for raw in row.get("signatures", [])
        ]
        if adapter:
            binding["postcondition_adapter"] = adapter
        if function in {"AddGraphicStyleToPattern", "AddGraphicStyleToPatternV2"}:
            # Raw enum values retain their native meaning. Semantic labels require
            # an explicitly selected versioned mapping at the workflow boundary.
            binding["validators"] = [
                {"argument": p.name, "minimum": 0, "maximum": 2 if i == 6 else 16383}
                for i, p in enumerate(actual.parameters)
                if p.type.name == "int"
            ]
        if function in {"ImportTrim", "ImportGraphicStyleFromImage"}:
            binding["paths"] = [
                {"position": 0, "name": actual.parameters[0].name, "direction": "input"}
            ]
        binding["contract_sha256"] = digest(binding)
        bindings["api." + capability] = binding
    return bindings


def generate_advanced_fixtures(output_root):
    """Explicit pre-seal fixture builder; never import into MD or overwrite inputs."""
    from pathlib import Path

    from PIL import Image

    from .atomic import sha256_file

    root = Path(output_root).resolve()
    root.mkdir(parents=True, exist_ok=False)
    png = root / "graphic.png"
    # r50: a 16x16 image was accepted (True) but added no graphic style; use a normal-size logo.
    image = Image.new("RGBA", (512, 512), (0, 0, 0, 0))
    from PIL import ImageDraw

    ImageDraw.Draw(image).ellipse((64, 64, 448, 448), fill=(30, 130, 220, 255))
    image.save(png)
    trim = root / "trim.obj"
    trim.write_text("o F06_owned_trim\nv 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n", encoding="ascii")
    return {
        name: {"path": str(path), "sha256": sha256_file(path), "native_verified": False}
        for name, path in (("graphic", png), ("trim", trim))
    }
