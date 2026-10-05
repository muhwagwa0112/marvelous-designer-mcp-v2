"""Bounded v2 wire serialization for observed ApiTypes public DTO fields.

The field lists below come from the v2 runtime option_types inventory. They are
not derived from an object's name or from walking an arbitrary returned object.
Unknown native values retain the legacy opaque $type/$repr representation.
"""

from __future__ import annotations

import importlib
import math
from types import GetSetDescriptorType, MemberDescriptorType
from typing import Any

DTO_FIELDS = {
    "AttachFileInfo": ("fileName", "filePath"),
    "MimeData": ("mimeNmae", "mimeType", "mimeValue"),
    "CloApiAvatarMeasurement": (
        "basicLength",
        "measurementName",
        "measurementType",
        "surfaceLength",
        "unit",
        "value",
    ),
    "CloApiRgb": ("R", "G", "B"),
    "CloApiRgba": ("R", "G", "B", "A"),
    "CloApiGraphicDimensions": ("width", "height"),
    "CloApiGraphicPlacementPoints": ("center", "corners", "edgeCenters"),
    "CloApiGraphicPosition": ("x", "y"),
    "CloApiPoint": ("x", "y"),
    "CloApiLine": ("lineNumber", "start", "end"),
    "CloApiInternalShape": ("name", "lines", "intersections"),
    "CloApiIntersectionPoint": ("coordinate", "lineANumber", "lineBNumber"),
    "CloApiRestRequest": ("attachements", "formData", "header", "method", "payload", "url"),
    "CloApiRestResponse": ("buffer", "header", "responseCode"),
    "ObjectBrowserResult": ("message", "objectUid", "success"),
}

MAX_DEPTH = 8
MAX_ITEMS = 100_000
MAX_SCALAR_BYTES = 4 * 1024 * 1024
# At most 617 decimal digits, below Python's minimum configurable digit limit.
MAX_INTEGER_BITS = 2048
_SCALAR_TYPES = (type(None), bool, int, float, str)
_DATA_DESCRIPTORS = (property, GetSetDescriptorType, MemberDescriptorType)


def public_data_fields(cls: type) -> tuple[str, ...]:
    """Inspect class metadata only; never construct an instance or read getters."""
    members: dict[str, Any] = {}
    for base in reversed(type.__getattribute__(cls, "__mro__")):
        members.update(type.__getattribute__(base, "__dict__"))
    return tuple(
        sorted(
            name
            for name, descriptor in members.items()
            if name.isidentifier()
            and not name.startswith("_")
            and (
                isinstance(descriptor, _DATA_DESCRIPTORS)
                or type(descriptor) in (bool, int, float, str)
                or type(descriptor) is cls
            )
        )
    )


def _opaque(value: Any, reason: str | None = None) -> dict[str, str]:
    # object.__repr__ avoids calling arbitrary native/user repr implementations.
    return {
        "$type": type.__getattribute__(type(value), "__name__"),
        "$repr": reason if reason is not None else object.__repr__(value)[:4000],
    }


def serialize(value: Any, depth: int = 0) -> Any:
    """Keep v2 arrays/bytes/tags, expanding only exact observed native DTO types."""
    remaining = MAX_ITEMS
    remaining_scalar_bytes = MAX_SCALAR_BYTES
    active: set[int] = set()
    native_types = None

    def scalar_error(item: Any) -> str | None:
        """Validate exact builtin scalars before conversion and charge their size."""
        nonlocal remaining_scalar_bytes
        kind = type(item)
        if kind not in _SCALAR_TYPES:
            return "<unsupported scalar type>"
        if kind is int and item.bit_length() > MAX_INTEGER_BITS:
            return "<serialization integer limit>"
        if kind is float and not math.isfinite(item):
            return "<non-finite float>"
        text = item if kind is str else str(item)
        if len(text) > remaining_scalar_bytes:
            return "<serialization scalar limit>"
        try:
            size = len(text.encode("utf-8"))
        except UnicodeEncodeError:
            return "<invalid UTF-8 scalar>"
        if size > remaining_scalar_bytes:
            return "<serialization scalar limit>"
        remaining_scalar_bytes -= size
        return None

    def visit(item: Any, level: int) -> Any:
        nonlocal remaining, remaining_scalar_bytes, native_types
        if level > MAX_DEPTH:
            return _opaque(item, "<serialization depth limit>")
        if remaining <= 0:
            return _opaque(item, "<serialization item limit>")
        remaining -= 1
        if type(item) in _SCALAR_TYPES:
            error = scalar_error(item)
            if error:
                return _opaque(item, error)
            return item
        if type(item) is bytes:
            if len(item) * 2 > remaining_scalar_bytes:
                return _opaque(item, "<serialization bytes limit>")
            remaining_scalar_bytes -= len(item) * 2
            return {"$type": "bytes", "hex": item.hex()}
        identity = id(item)
        if identity in active:
            return _opaque(item, "<serialization cycle>")
        active.add(identity)
        try:
            if isinstance(item, (list, tuple, set)):
                if len(item) > remaining:
                    return _opaque(item, "<serialization item limit>")
                result = []
                for child in item:
                    if remaining <= 0:
                        result.append(_opaque(item, "<serialization item limit>"))
                        break
                    result.append(visit(child, level + 1))
                return result
            if isinstance(item, dict):
                if len(item) * 2 > remaining:
                    return _opaque(item, "<serialization item limit>")
                result = {}
                for key, child in item.items():
                    if remaining < 2:
                        return _opaque(item, "<serialization item limit>")
                    remaining -= 1
                    error = scalar_error(key)
                    if error:
                        return _opaque(item, "<dictionary key rejected: " + error[1:-1] + ">")
                    # Only exact builtin scalars reach str(); no user hooks run.
                    result[str(key)] = visit(child, level + 1)
                return result

            cls = type(item)
            name = type.__getattribute__(cls, "__name__")
            fields = DTO_FIELDS.get(name)
            if fields is None:
                return _opaque(item)
            if native_types is None:
                try:
                    native_types = vars(importlib.import_module("ApiTypes"))
                except ImportError:
                    native_types = {}
            # A matching spelling alone never grants access to native properties.
            if native_types.get(name) is not cls:
                return _opaque(item)
            available = public_data_fields(cls)
            values = {}
            errors = {}
            for field in fields:
                if field not in available:
                    errors[field] = "public data descriptor absent"
                    continue
                try:
                    values[field] = visit(getattr(item, field), level + 1)
                except Exception as error:
                    errors[field] = type(error).__name__
            result = {"$type": name, "fields": values}
            if errors:
                result["$field_errors"] = errors
            return result
        finally:
            active.remove(identity)

    return visit(value, depth)
