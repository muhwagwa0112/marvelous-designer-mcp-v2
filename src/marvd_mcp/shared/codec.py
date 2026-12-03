"""Bounded v3 JSON and explicitly registered native adapters (stdlib only).

This is a project wire format, not RFC 8785. JSON accepts exact built-in types
only. Native tuples/maps use tagged envelopes; ordinary JSON has no tags.
Registrations are trusted in-process code, never discovered from request data.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

MAX_BYTES = 4 * 1024 * 1024
MAX_DEPTH = 64
MAX_NODES = 100_000
MAX_INTEGER_BITS = 4096


class CodecError(ValueError):
    """The value is outside the v3 wire contract."""


def _validate(value: Any) -> None:
    remaining = MAX_NODES
    active: set[int] = set()

    def visit(item: Any, depth: int) -> None:
        nonlocal remaining
        remaining -= 1
        if remaining < 0 or depth > MAX_DEPTH:
            raise CodecError("JSON node/depth limit exceeded")
        kind = type(item)
        if item is None or kind is bool:
            return
        if kind is int:
            if item.bit_length() > MAX_INTEGER_BITS:
                raise CodecError("JSON integer limit exceeded")
            return
        if kind is float:
            if not math.isfinite(item):
                raise CodecError("Non-finite JSON number")
            return
        if kind is str:
            try:
                if len(item.encode("utf-8")) > MAX_BYTES:
                    raise CodecError("JSON string limit exceeded")
            except UnicodeError as exc:
                raise CodecError("Invalid Unicode scalar") from exc
            return
        if kind not in (list, dict):
            raise CodecError("Unsupported JSON type")
        identity = id(item)
        if identity in active:
            raise CodecError("Cyclic JSON value")
        active.add(identity)
        try:
            if kind is dict:
                for key, child in item.items():
                    if type(key) is not str:
                        raise CodecError("JSON keys must be strings")
                    visit(key, depth + 1)
                    visit(child, depth + 1)
            else:
                for child in item:
                    visit(child, depth + 1)
        finally:
            active.remove(identity)

    visit(value, 0)


def canonical_bytes(value: Any) -> bytes:
    """Sorted UTF-8, compact separators, finite numbers, no coercion."""
    _validate(value)
    output = bytearray()
    encoder = json.JSONEncoder(
        ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )
    for chunk in encoder.iterencode(value):
        output.extend(chunk.encode("utf-8"))
        if len(output) > MAX_BYTES:
            raise CodecError("JSON byte limit exceeded")
    return bytes(output)


def loads(data: bytes | str) -> Any:
    """Reject duplicate keys and oversized/deep input before materializing JSON."""
    if type(data) is bytes:
        if len(data) > MAX_BYTES:
            raise CodecError("JSON byte limit exceeded")
        try:
            text = data.decode("utf-8")
        except UnicodeError as exc:
            raise CodecError("JSON must be UTF-8") from exc
    elif type(data) is str:
        try:
            if len(data.encode("utf-8")) > MAX_BYTES:
                raise CodecError("JSON byte limit exceeded")
        except UnicodeError as exc:
            raise CodecError("Invalid Unicode scalar") from exc
        text = data
    else:
        raise CodecError("JSON input must be bytes or str")
    depth = 0
    quoted = escaped = False
    for char in text:
        if quoted:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                quoted = False
        elif char == '"':
            quoted = True
        elif char in "[{":
            depth += 1
            if depth > MAX_DEPTH:
                raise CodecError("JSON depth limit exceeded")
        elif char in "]}":
            depth -= 1

    def pairs(items: list[tuple[str, Any]]) -> dict:
        result: dict = {}
        for key, value in items:
            if key in result:
                raise CodecError("Duplicate JSON key")
            result[key] = value
        return result

    def reject_constant(_: str) -> None:
        raise CodecError("Non-finite JSON number")

    try:
        value = json.loads(text, object_pairs_hook=pairs, parse_constant=reject_constant)
    except (ValueError, RecursionError) as exc:
        raise CodecError("Invalid v3 JSON: " + str(exc)) from exc
    _validate(value)
    return value


def digest(value: Any) -> str:
    """SHA-256 of the whole value; only signing excludes signature."""
    return hashlib.sha256(canonical_bytes(value)).hexdigest()


def sign(value: dict, secret: bytes | str) -> str:
    """HMAC-SHA256 hex, excluding only the root signature; does not mutate value."""
    if type(value) is not dict:
        raise CodecError("Signed envelope must be an object")
    _validate(value)
    if type(secret) is str:
        secret = secret.encode("utf-8")
    if type(secret) is not bytes or not secret:
        raise CodecError("A nonempty signing secret is required")
    payload = {key: item for key, item in value.items() if key != "signature"}
    return hmac.new(secret, canonical_bytes(payload), hashlib.sha256).hexdigest()


def verify(value: dict, secret: bytes | str) -> bool:
    """Invalid/unbounded envelopes never verify. A bad secret is configuration error."""
    if type(value) is not dict:
        return False
    signature = value.get("signature")
    if type(signature) is not str or not re.fullmatch(r"[0-9a-f]{64}", signature):
        return False
    try:
        canonical_bytes(value)
        expected = sign(value, secret)
    except CodecError:
        return False
    return hmac.compare_digest(signature, expected)


@dataclass(frozen=True)
class NativeField:
    """Explicit accessors avoid enumerating native properties.

    validate must raise on invalid decoded values. Documented defaults are
    metadata only; omitted fields are never synthesized from documentation.
    """

    name: str
    read: Callable[[Any], Any]
    validate: Callable[[Any], None]
    write: Callable[[Any, Any], None] | None = None
    required: bool = False
    documented_default: str | None = None


@dataclass(frozen=True)
class NativeType:
    name: str
    python_type: type
    fields: tuple[NativeField, ...]
    factory: Callable[[], Any] | None = None


@dataclass(frozen=True)
class NativeEnum:
    name: str
    python_type: type
    members: dict[str, Any]


class NativeCodec:
    """Per-adapter allowlist; constructing a codec never constructs native objects."""

    def __init__(
        self,
        registrations: tuple[NativeType, ...] = (),
        enums: tuple[NativeEnum, ...] = (),
    ) -> None:
        self._by_name: dict[str, NativeType] = {}
        self._by_type: dict[type, NativeType] = {}
        self._enum_by_name: dict[str, NativeEnum] = {}
        self._enum_by_type: dict[type, NativeEnum] = {}
        for registration in registrations:
            self.register(registration)
        for enum_reg in enums:
            self.register_enum(enum_reg)

    def register(self, registration: NativeType) -> None:
        if not re.fullmatch(r"[A-Za-z_]\w*", registration.name):
            raise CodecError("Invalid registered native type name")
        if (
            registration.name in self._by_name
            or registration.python_type in self._by_type
            or registration.name in self._enum_by_name
        ):
            raise CodecError("Duplicate native registration")
        names = [field.name for field in registration.fields]
        if len(set(names)) != len(names) or any(
            not re.fullmatch(r"[A-Za-z_]\w*", n) for n in names
        ):
            raise CodecError("Invalid native field registration")
        self._by_name[registration.name] = registration
        self._by_type[registration.python_type] = registration

    def register_enum(self, registration: NativeEnum) -> None:
        if not re.fullmatch(r"[A-Za-z_]\w*", registration.name):
            raise CodecError("Invalid registered native enum name")
        if (
            registration.name in self._enum_by_name
            or registration.python_type in self._enum_by_type
            or registration.name in self._by_name
        ):
            raise CodecError("Duplicate native enum registration")
        if not isinstance(registration.members, dict) or not registration.members:
            raise CodecError("Invalid native enum members")
        for member_name in registration.members:
            if not isinstance(member_name, str) or not re.fullmatch(r"[A-Za-z_]\w*", member_name):
                raise CodecError("Invalid native enum member name")
        self._enum_by_name[registration.name] = registration
        self._enum_by_type[registration.python_type] = registration

    def encode(self, value: Any) -> Any:
        active: set[int] = set()
        remaining = MAX_NODES

        def visit(item: Any, depth: int) -> Any:
            nonlocal remaining
            remaining -= 1
            if depth > MAX_DEPTH or remaining < 0:
                raise CodecError("Native node/depth limit exceeded")
            kind = type(item)
            if item is None or kind in (str, bool, int, float):
                _validate(item)
                return item
            if id(item) in active:
                raise CodecError("Cyclic native value")
            active.add(id(item))
            try:
                if kind is list:
                    return [visit(child, depth + 1) for child in item]
                if kind is tuple:
                    return {"$codec": "tuple", "items": [visit(v, depth + 1) for v in item]}
                if kind is dict:
                    # Tag maps as well, so user keys can never collide with wire tags.
                    return {
                        "$codec": "map",
                        "items": [
                            [visit(k, depth + 1), visit(v, depth + 1)] for k, v in item.items()
                        ],
                    }
                enum_reg = self._enum_by_type.get(kind)
                if enum_reg is not None:
                    for member_name, member_value in enum_reg.members.items():
                        if item == member_value:
                            raw_val = getattr(item, "value", None)
                            if type(raw_val) is not int:
                                raw_val = int(item)
                            return {
                                "$codec": "enum",
                                "type": enum_reg.name,
                                "name": member_name,
                                "value": raw_val,
                            }
                    return {"$codec": "opaque", "type": kind.__name__, "executable": False}
                registration = self._by_type.get(kind)
                if registration is None:
                    # No repr/getattr/dir on opaque objects, including hostile properties.
                    return {"$codec": "opaque", "type": kind.__name__, "executable": False}
                fields = {}
                for field in registration.fields:
                    raw = field.read(item)
                    field.validate(raw)
                    fields[field.name] = visit(raw, depth + 1)
                return {"$codec": "native", "type": registration.name, "fields": fields}
            finally:
                active.remove(id(item))

        encoded = visit(value, 0)
        canonical_bytes(encoded)
        return encoded

    def decode(self, value: Any) -> Any:
        """Validate the *entire* tree before any registered factory can run."""
        canonical_bytes(value)

        def visit(item: Any, construct: bool) -> Any:
            if type(item) is list:
                return [visit(v, construct) for v in item]
            if type(item) is not dict:
                return item
            tag = item.get("$codec")
            if tag == "opaque":
                raise CodecError("Opaque diagnostics are not executable handles")
            if tag == "enum":
                keys = set(item)
                if (
                    not keys <= {"$codec", "type", "name", "value"}
                    or "type" not in item
                    or type(item["type"]) is not str
                    or not ("name" in item or "value" in item)
                ):
                    raise CodecError("Malformed enum envelope")
                enum_reg = self._enum_by_name.get(item["type"])
                if enum_reg is None:
                    raise CodecError("Native enum is not approved")
                resolved_name = None
                resolved_member = None
                if "name" in item:
                    if type(item["name"]) is not str or item["name"] not in enum_reg.members:
                        raise CodecError("Unknown native enum member")
                    resolved_name = item["name"]
                    resolved_member = enum_reg.members[resolved_name]
                    if "value" in item:
                        if type(item["value"]) is not int:
                            raise CodecError("Native enum value must be int")
                        member_raw = getattr(resolved_member, "value", resolved_member)
                        if type(member_raw) is not int:
                            member_raw = int(resolved_member)
                        if member_raw != item["value"]:
                            raise CodecError("Native enum name/value mismatch")
                else:
                    if type(item["value"]) is not int:
                        raise CodecError("Native enum value must be int")
                    for m_name, m_val in enum_reg.members.items():
                        candidate = getattr(m_val, "value", m_val)
                        if type(candidate) is not int:
                            candidate = int(m_val)
                        if candidate == item["value"]:
                            resolved_name = m_name
                            resolved_member = m_val
                            break
                    if resolved_name is None:
                        raise CodecError("Unknown native enum value")
                if not construct:
                    return {"$codec": "enum", "type": enum_reg.name, "name": resolved_name}
                return resolved_member
            if tag in ("tuple", "map"):
                if set(item) != {"$codec", "items"} or type(item["items"]) is not list:
                    raise CodecError("Malformed container envelope")
                children = item["items"]
                if tag == "tuple":
                    return tuple(visit(v, construct) for v in children)
                result = {}
                for pair in children:
                    if type(pair) is not list or len(pair) != 2:
                        raise CodecError("Malformed map pair")
                    key, child = pair
                    # Native objects as keys are never instantiated for hashing.
                    decoded_key = visit(key, False)
                    try:
                        if decoded_key in result:
                            raise CodecError("Duplicate native map key")
                        result[decoded_key] = visit(child, construct)
                    except TypeError as exc:
                        raise CodecError("Unhashable native map key") from exc
                return result
            if tag != "native" or set(item) != {"$codec", "type", "fields"}:
                raise CodecError("Unknown native envelope")
            if type(item["type"]) is not str:
                raise CodecError("Invalid native type name")
            registration = self._by_name.get(item["type"])
            if registration is None or registration.factory is None:
                raise CodecError("Native type is not approved for construction")
            fields = item["fields"]
            allowed = {f.name: f for f in registration.fields}
            if type(fields) is not dict or set(fields) - set(allowed):
                raise CodecError("Unregistered native field")
            if any(f.required and f.name not in fields for f in registration.fields):
                raise CodecError("Required native field missing")
            decoded = {}
            for name, raw in fields.items():
                field = allowed[name]
                if field.write is None:
                    raise CodecError("Native field is read-only")
                decoded[name] = visit(raw, construct)
                field.validate(decoded[name])
            if not construct:
                return {"$codec": "native", "type": registration.name, "fields": decoded}
            instance = registration.factory()
            if type(instance) is not registration.python_type:
                raise CodecError("Native factory returned an unexpected type")
            for name, child in decoded.items():
                allowed[name].write(instance, child)
            return instance

        visit(value, False)
        return visit(value, True)


def encode_native(value: Any, codec: NativeCodec | None = None) -> Any:
    return (codec if codec is not None else NativeCodec()).encode(value)


def decode_options(value: Any, codec: NativeCodec) -> Any:
    return codec.decode(value)
