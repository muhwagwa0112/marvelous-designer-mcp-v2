"""Resolve exactly one approved overload before dispatch; never probe native calls."""

from __future__ import annotations

import math
from typing import Any

from ..docs_api import TypeSpec
from ..docs_api.types import REVIEWED_OPTION_TYPE_ALIASES
from ..shared.codec import canonical_bytes
from .model import APIContract, BoundCall, ContractError, OverloadContract


def validate_type(value: Any, spec: TypeSpec, option_codecs: tuple[str, ...] = ()) -> None:
    if spec.status != "parsed":
        raise ContractError("CONTRACT_UNRESOLVED", "Unknown argument type syntax")
    name = spec.name.rsplit(".", 1)[-1].lower()
    children = spec.arguments
    kind = type(value)
    # NativeCodec's tagged containers preserve tuple/map types on the JSON wire.
    if (
        name == "tuple"
        and kind is dict
        and set(value) == {"$codec", "items"}
        and value["$codec"] == "tuple"
    ):
        if type(value["items"]) is not list:
            raise ContractError("ARGUMENT_INVALID", "Malformed tuple envelope")
        value, kind = value["items"], list
    if name in ("map", "dict") and kind is dict and "$codec" in value:
        if (
            set(value) != {"$codec", "items"}
            or value["$codec"] != "map"
            or type(value["items"]) is not list
        ):
            raise ContractError("ARGUMENT_INVALID", "Malformed map envelope")
        if len(children) != 2:
            raise ContractError("CONTRACT_UNRESOLVED", "Map type requires two annotations")
        for pair in value["items"]:
            if type(pair) is not list or len(pair) != 2:
                raise ContractError("ARGUMENT_INVALID", "Malformed map pair")
            validate_type(pair[0], children[0], option_codecs)
            validate_type(pair[1], children[1], option_codecs)
        return
    if name in ("none", "nonetype", "void") and value is None:
        return
    if name in ("str", "string") and kind is str:
        return
    if name == "bool" and kind is bool:
        return
    if name == "int" and kind is int:
        return
    if (
        name in ("float", "double")
        and kind in (int, float)
        and (kind is int or math.isfinite(value))
    ):
        return
    if name == "optional" and len(children) == 1:
        if value is None:
            return
        return validate_type(value, children[0], option_codecs)
    if name == "union":
        for child in children:
            try:
                validate_type(value, child, option_codecs)
                return
            except ContractError:
                pass
    if name == "list" and kind is list and len(children) == 1:
        for child in value:
            validate_type(child, children[0], option_codecs)
        return
    if name == "tuple" and kind in (tuple, list):
        if len(children) == 2 and children[1].name == "...":
            for child in value:
                validate_type(child, children[0], option_codecs)
            return
        if len(value) == len(children):
            for child, annotation in zip(value, children, strict=False):
                validate_type(child, annotation, option_codecs)
            return
    if name in ("map", "dict") and kind is dict and len(children) == 2:
        for key, child in value.items():
            validate_type(key, children[0], option_codecs)
            validate_type(child, children[1], option_codecs)
        return
    native_name = REVIEWED_OPTION_TYPE_ALIASES.get(
        spec.name, spec.name.removeprefix("ApiTypes.").removeprefix("Marvelous::")
    )
    if (
        native_name in option_codecs
        and kind is dict
        and (
            (
                set(value) == {"$codec", "type", "fields"}
                and value["$codec"] == "native"
                and value["type"] == native_name
                and type(value["fields"]) is dict
            )
            or (
                set(value) <= {"$codec", "type", "name", "value"}
                and value.get("$codec") == "enum"
                and value.get("type") == native_name
                and ("name" in value or "value" in value)
                and ("name" not in value or type(value["name"]) is str)
                and ("value" not in value or type(value["value"]) is int)
            )
        )
    ):
        # Field validation/construction must additionally pass the registered NativeCodec.
        return
    raise ContractError("ARGUMENT_INVALID", f"Argument does not match {spec.raw}")


def _bind(overload: OverloadContract, args: tuple | list, kwargs: dict) -> dict[str, Any]:
    binding = overload.binding
    if not overload.resolved or binding is None:
        raise ContractError("CONTRACT_UNRESOLVED", "Overload is unresolved")
    parameters = overload.signature.parameters
    positional = [p for p in parameters if p.kind != "keyword_only"]
    if len(args) > len(positional):
        raise ContractError("ARGUMENT_INVALID", "Too many positional arguments")
    values = {p.name: value for p, value in zip(positional, args, strict=False)}
    by_name = {p.name: p for p in parameters}
    aliases = dict(binding.argument_aliases)
    for key, value in kwargs.items():
        key = aliases.get(key, key)
        if key not in by_name or key in values or by_name[key].kind == "positional_only":
            raise ContractError(
                "ARGUMENT_INVALID", "Unknown, duplicate or positional-only argument"
            )
        values[key] = value
    for parameter in parameters:
        if parameter.name not in values:
            if parameter.default_raw is None:
                raise ContractError("ARGUMENT_INVALID", "Required argument missing")
            # Native defaults are retained by omission, never eval'd or invented here.
            continue
        validate_type(values[parameter.name], parameter.type, binding.option_codecs)
    for validator in binding.validators:
        if validator.argument in values:
            validator.validate(values[validator.argument])
    return values


def bind_overload(
    contract: APIContract,
    args: tuple | list = (),
    kwargs: dict | None = None,
    *,
    preconditions: dict[str, bool] | None = None,
    overload_id: str | None = None,
) -> BoundCall:
    """Pure binding. Preconditions must be trusted observations, not caller assertions.

    Native option envelopes remain encoded; the dispatcher decodes them only with
    the same reviewed allowlist. This does not grant policy/ownership permission.
    """
    if type(args) not in (list, tuple) or (kwargs is not None and type(kwargs) is not dict):
        raise ContractError("ARGUMENT_INVALID", "Expected positional array and keyword object")
    kwargs = {} if kwargs is None else kwargs
    canonical_bytes({"args": list(args), "kwargs": kwargs})
    if contract.contract_state == "conflict":
        raise ContractError("CONTRACT_CONFLICT", "Conflicting API contract")
    if contract.runtime_presence != "present" or contract.blockers:
        raise ContractError("CONTRACT_UNRESOLVED", "Runtime/binding is not ready")
    matches: list[tuple[OverloadContract, dict]] = []
    for overload in contract.overloads:
        if overload_id is not None and overload.id != overload_id:
            continue
        if not overload.resolved:
            continue
        try:
            matches.append((overload, _bind(overload, args, kwargs)))
        except ContractError as exc:
            if exc.reason_code != "ARGUMENT_INVALID":
                raise
    if not matches:
        raise ContractError(
            "CONTRACT_UNRESOLVED"
            if not any(o.resolved for o in contract.overloads)
            else "ARGUMENT_INVALID",
            "No approved overload accepts these arguments",
        )
    if len(matches) != 1:
        raise ContractError("OVERLOAD_AMBIGUOUS", "Choose an explicit reviewed overload")
    overload, values = matches[0]
    binding = overload.binding
    assert binding is not None
    observed = preconditions or {}
    if any(observed.get(name) is not True for name in binding.preconditions):
        raise ContractError("PRECONDITION_UNAVAILABLE", "Required precondition not observed true")
    paths = tuple((spec, spec.extract(values)) for spec in binding.path_specs)
    if binding.signature_adapter_id:
        # The reviewed native wrappers expose argN names but use positional calls.
        # These pinned signatures have no omitted defaults or keyword-only slots.
        return BoundCall(
            contract.capability_id,
            contract.contract_hash,
            overload,
            tuple(values[p.name] for p in overload.signature.parameters),
            {},
            values,
            paths,
        )
    return BoundCall(
        contract.capability_id,
        contract.contract_hash,
        overload,
        tuple(args),
        dict(kwargs),
        values,
        paths,
    )
