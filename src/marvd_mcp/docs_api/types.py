"""Lossless bounded parser for documented Python-style signature types."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass

MAX_SOURCE_CHARS = 65_536
MAX_TYPE_DEPTH = 32

# Exact reviewed native spelling; preserve it in TypeSpec, never strip namespaces.
REVIEWED_OPTION_TYPE_ALIASES = {
    "Marvelous::ImportZPRJOption": "ImportZPRJOption",
    "Marvelous::ImportExportOption": "ImportExportOption",
    # ExportUSDOption is absent from the documented option list; the runtime signature
    # `ExportUSDW(arg0: str, arg1: Marvelous::ImportExportOption, arg2:
    # Marvelous::ExportUSDOption) -> List[str]` and the option probe
    # (artifacts/host-fixtures/usd-option-probe-20260922.json) are the evidence.
    "Marvelous::ExportUSDOption": "ExportUSDOption",
    # ImportAlembic carries its own option type in the runtime's own signature
    # (measured 2026-09-29:
    # `ImportAlembic(arg0: str, arg1: Marvelous::ImportAlembicOption) -> bool`).
    # The alias only lets that type name parse; whether ApiTypes exposes the type, and which
    # fields it has, is decided at call time by the plugin's own codec and never assumed here.
    "Marvelous::ImportAlembicOption": "ImportAlembicOption",
    # Observed verbatim in MD 2026.1.263.59265 runtime manifest (01-runtime_manifest.response.json).
    "Marvelous::ButtonPairEdgeOrigin": "ButtonPairEdgeOrigin",
    "Marvelous::ButtonPairPlacementOption": "ButtonPairPlacementOption",
    "Marvelous::CleanedPathResult": "CleanedPathResult",
    "Marvelous::CloApiAnchorPoint": "CloApiAnchorPoint",
    "Marvelous::CloApiAvatarMeasurement": "CloApiAvatarMeasurement",
    "Marvelous::CloApiGraphicDimensions": "CloApiGraphicDimensions",
    "Marvelous::CloApiGraphicPlacementPoints": "CloApiGraphicPlacementPoints",
    "Marvelous::CloApiGraphicPosition": "CloApiGraphicPosition",
    "Marvelous::CloApiInternalShape": "CloApiInternalShape",
    "Marvelous::CloApiIntersectionPoint": "CloApiIntersectionPoint",
    "Marvelous::CloApiLine": "CloApiLine",
    "Marvelous::CloApiPoint": "CloApiPoint",
    "Marvelous::CloApiRgb": "CloApiRgb",
    "Marvelous::CloApiRgba": "CloApiRgba",
    "Marvelous::CloGroundData": "CloGroundData",
    "Marvelous::ExportComponentSelection": "ExportComponentSelection",
    "Marvelous::ExportDxfOption": "ExportDxfOption",
    "Marvelous::ExportTechpackOption": "ExportTechpackOption",
    "Marvelous::ImportDxfOption": "ImportDxfOption",
    "Marvelous::MaterialBaseColorMapOptions": "MaterialBaseColorMapOptions",
    "Marvelous::MaterialBaseColorOptions": "MaterialBaseColorOptions",
    "Marvelous::MaterialContextOptions": "MaterialContextOptions",
    "Marvelous::MaterialDisplacementMapOptions": "MaterialDisplacementMapOptions",
    "Marvelous::MaterialFaceOptions": "MaterialFaceOptions",
    "Marvelous::MaterialMapTransformationOptions": "MaterialMapTransformationOptions",
    "Marvelous::MaterialMetalnessMapOptions": "MaterialMetalnessMapOptions",
    "Marvelous::MaterialNormalMapOptions": "MaterialNormalMapOptions",
    "Marvelous::MaterialOpacityMapOptions": "MaterialOpacityMapOptions",
    "Marvelous::MaterialOpacityOptions": "MaterialOpacityOptions",
    "Marvelous::MaterialPropertyOptions": "MaterialPropertyOptions",
    "Marvelous::MaterialReflectionOptions": "MaterialReflectionOptions",
    "Marvelous::MaterialRoughnessOptions": "MaterialRoughnessOptions",
    "Marvelous::MaterialTargetComponent": "MaterialTargetComponent",
    "Marvelous::ObjRegisterOptions": "ObjRegisterOptions",
    "Marvelous::ObjectBrowserContextOptions": "ObjectBrowserContextOptions",
    "Marvelous::ObjectBrowserResult": "ObjectBrowserResult",
    "Marvelous::ObjectBrowserType": "ObjectBrowserType",
    "Marvelous::PatternSnapShotColorwayOption": "PatternSnapShotColorwayOption",
    "Marvelous::PatternSnapShotImageOption": "PatternSnapShotImageOption",
    "Marvelous::PatternSnapShotInformationOption": "PatternSnapShotInformationOption",
    "Marvelous::PatternSnapShotLineOption": "PatternSnapShotLineOption",
    "Marvelous::PatternSnapShotSizeOption": "PatternSnapShotSizeOption",
    "Marvelous::PropertyEditorContextOptions": "PropertyEditorContextOptions",
    "Marvelous::RenderImageVideoOptions": "RenderImageVideoOptions",
    "Marvelous::RenderPropertyOptions": "RenderPropertyOptions",
    "Marvelous::SeamlinePairGroupResult": "SeamlinePairGroupResult",
    "Marvelous::TextureMapTarget": "TextureMapTarget",
    "Marvelous::TransformOptions": "TransformOptions",
    "Marvelous::VideoExportOption": "VideoExportOption",
    "Marvelous::WELD_TYPE": "WELD_TYPE",
    "Marvelous::WindControllerOptions": "WindControllerOptions",
    "Marvelous::ZipperObjectType": "ZipperObjectType",
    "Marvelous::ZipperScaleUnit": "ZipperScaleUnit",
}


def _json_record(value: object) -> object:
    if isinstance(value, (tuple, list)):
        return [_json_record(item) for item in value]
    if isinstance(value, dict):
        return {key: _json_record(item) for key, item in value.items()}
    return value


def split_top_level(text: str, separator: str = ",") -> list[str]:
    """Split outside nesting/quotes; reject mismatched syntax instead of flattening it."""
    if len(text) > MAX_SOURCE_CHARS:
        raise ValueError("Signature size limit exceeded")
    stack: list[str] = []
    quote = ""
    escaped = False
    start = 0
    output = []
    for index, char in enumerate(text):
        if quote:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                quote = ""
        elif char in "\"'":
            quote = char
        elif char in "([{":
            stack.append({"(": ")", "[": "]", "{": "}"}[char])
            if len(stack) > MAX_TYPE_DEPTH:
                raise ValueError("Type nesting limit exceeded")
        elif char in ")]}":
            if not stack or stack.pop() != char:
                raise ValueError("Mismatched signature delimiter")
        elif char == separator and not stack:
            output.append(text[start:index].strip())
            start = index + 1
    if quote or stack:
        raise ValueError("Unterminated signature syntax")
    output.append(text[start:].strip())
    return output


@dataclass(frozen=True)
class TypeSpec:
    raw: str
    name: str
    arguments: tuple[TypeSpec, ...] = ()
    status: str = "parsed"
    error: str | None = None

    def to_dict(self) -> dict:
        return _json_record(asdict(self))


def parse_type(raw: str, _depth: int = 0) -> TypeSpec:
    text = raw.strip()
    try:
        if _depth > MAX_TYPE_DEPTH:
            raise ValueError("Type nesting limit exceeded")
        if text in REVIEWED_OPTION_TYPE_ALIASES:
            return TypeSpec(raw, text)
        union = split_top_level(text, "|")
        if len(union) > 1:
            children = tuple(parse_type(t, _depth + 1) for t in union)
            if any(c.status != "parsed" for c in children):
                raise ValueError("Unknown union member")
            return TypeSpec(raw, "Union", children)
        match = re.fullmatch(r"([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)\s*(?:\[(.*)\])?", text, re.DOTALL)
        if not match:
            raise ValueError("Unknown type syntax")
        name, content = match.groups()
        if content is None:
            return TypeSpec(raw, name)
        children = tuple(
            parse_type(t, _depth + 1) if t != "..." else TypeSpec(t, "...")
            for t in split_top_level(content)
        )
        if any(c.status != "parsed" for c in children):
            raise ValueError("Unknown nested type syntax")
        base = name.rsplit(".", 1)[-1].lower()
        arities = {"list": 1, "optional": 1, "map": 2, "dict": 2}
        if base in arities and len(children) != arities[base]:
            raise ValueError("Invalid generic arity")
        if not children or (base == "union" and len(children) < 2):
            raise ValueError("Empty generic type")
        return TypeSpec(raw, name, children)
    except ValueError as exc:
        return TypeSpec(raw, "unknown", status="unknown", error=str(exc))


@dataclass(frozen=True)
class Parameter:
    name: str
    type: TypeSpec
    kind: str = "positional_or_keyword"
    default_raw: str | None = None


@dataclass(frozen=True)
class Signature:
    raw: str
    name: str | None
    parameters: tuple[Parameter, ...]
    returns: TypeSpec
    status: str
    error: str | None = None

    def to_dict(self) -> dict:
        return _json_record(asdict(self))


def parse_signature(raw: str) -> Signature:
    """Never eval defaults or discard unknown original syntax."""
    name = None
    params: list[Parameter] = []
    returns = TypeSpec("", "unknown", status="unknown")
    try:
        text = raw.strip()
        if len(text) > MAX_SOURCE_CHARS:
            raise ValueError("Signature size limit exceeded")
        match = re.match(r"(?:def\s+)?([A-Za-z_]\w*)\s*\(", text)
        if not match:
            raise ValueError("Unrecognized function signature")
        name = match.group(1)
        # The final argument ')' precedes ->; nested defaults stay in the argument body.
        end = re.search(r"\)\s*->\s*(.*?)\s*:?[ \t]*$", text, re.DOTALL)
        if not end:
            raise ValueError("Missing argument close or return annotation")
        body = text[match.end() : end.start()]
        returns = parse_type(end.group(1).removesuffix(":").strip())
        keyword_only = False
        seen: set[str] = set()
        if body.strip():
            for part in split_top_level(body):
                if part == "/":
                    params = [
                        Parameter(p.name, p.type, "positional_only", p.default_raw) for p in params
                    ]
                    continue
                if part == "*":
                    keyword_only = True
                    continue
                default_parts = split_top_level(part, "=")
                if len(default_parts) > 2:
                    raise ValueError("Unknown default syntax")
                param_name, separator, annotation = default_parts[0].partition(":")
                if not separator:
                    raise ValueError("Missing parameter type")
                param_name, annotation = param_name.strip(), annotation.strip()
                if not re.fullmatch(r"[A-Za-z_]\w*", param_name) or param_name in seen:
                    raise ValueError("Unknown or duplicate parameter name")
                seen.add(param_name)
                params.append(
                    Parameter(
                        param_name,
                        parse_type(annotation),
                        "keyword_only" if keyword_only else "positional_or_keyword",
                        default_parts[1] if len(default_parts) == 2 else None,
                    )
                )
        if returns.status != "parsed" or any(p.type.status != "parsed" for p in params):
            raise ValueError("Unknown annotation syntax")
        return Signature(raw, name, tuple(params), returns, "parsed")
    except ValueError as exc:
        return Signature(raw, name, tuple(params), returns, "unknown", str(exc))
