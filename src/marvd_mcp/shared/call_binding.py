"""Canonical positional calls from explicit installed aliases; no default evaluation."""

from __future__ import annotations

from ..docs_api import parse_signature
from .codec import canonical_bytes, loads


def normalize_call(operation: dict, binding: dict) -> dict:
    value = loads(canonical_bytes(operation))
    if value["kind"] != "api":
        return value
    signature = parse_signature(binding.get("signature", ""))
    if signature.status != "parsed" or signature.name != value["function"]:
        raise ValueError("SIGNATURE_CONTRACT_UNRESOLVED")
    positional = [
        parameter for parameter in signature.parameters if parameter.kind != "keyword_only"
    ]
    if len(value["args"]) > len(positional):
        raise ValueError("ARGUMENT_ARITY_MISMATCH")
    names = {parameter.name: parameter for parameter in signature.parameters}
    aliases = binding.get("argument_aliases", {})
    if not isinstance(aliases, dict) or any(target not in names for target in aliases.values()):
        raise ValueError("ARGUMENT_ALIAS_CONTRACT_INVALID")
    provided = {
        parameter.name: item for parameter, item in zip(positional, value["args"], strict=False)
    }
    for name, item in value["kwargs"].items():
        target = aliases.get(name, name)
        if target not in names or target in provided or names[target].kind == "positional_only":
            raise ValueError("ARGUMENT_NAME_MISMATCH")
        provided[target] = item
    for parameter in signature.parameters:
        if parameter.name not in provided and parameter.default_raw is None:
            raise ValueError("ARGUMENT_REQUIRED")
    args = []
    for parameter in positional:
        if parameter.name not in provided:
            break
        args.append(provided.pop(parameter.name))
    value["args"], value["kwargs"] = args, provided
    return value
