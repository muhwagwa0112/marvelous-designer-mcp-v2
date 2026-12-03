"""Shared verbatim runtime-manifest binding builder for MD 2026.1.263+ domain packs.

Every capability binding created through this module pins the exact observed runtime
signature string (no heuristic matching or fallback) and computes a canonical
``contract_sha256`` matching the V4 plugin verifier.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from .contracts import runtime_fingerprint
from .shared.codec import digest

OFFICIAL_RUNTIME_SOURCE = (
    "MD 2026.1.263.59265 observed runtime manifest verified via sdk_binding_builder"
)


@dataclass(frozen=True)
class BindingSpec:
    """Declarative specification for one verified MD native API binding."""

    module: str
    function: str
    signature: str
    effects: tuple[str, ...]
    return_rule: str
    preconditions: tuple[str, ...] = ()
    required_postconditions: tuple[str, ...] = ()
    postcondition_adapter: str | None = None
    validators: tuple[dict[str, Any], ...] = ()
    paths: tuple[dict[str, Any], ...] = ()
    option_fields: Mapping[str, Mapping[str, str]] | None = None
    enum_types: Mapping[str, tuple[str, ...]] | None = None
    invalidates_topology: bool = False
    scope: str = ""
    capability_suffix: str | None = None
    extra_fields: Mapping[str, Any] | None = None

    @property
    def capability_id(self) -> str:
        base = f"api.{self.module}.{self.function}"
        return f"{base}.{self.capability_suffix}" if self.capability_suffix else base


def runtime_function_signatures(
    runtime: Mapping[str, Any], module: str, function: str
) -> list[str]:
    """Return observed runtime signatures for ``module.function`` or raise."""
    modules = runtime.get("modules")
    if not isinstance(modules, Mapping):
        raise ValueError("RUNTIME_MODULES_MISSING")
    mod = modules.get(module)
    if not isinstance(mod, Mapping):
        raise ValueError(f"RUNTIME_MODULE_MISSING:{module}")
    entries = mod.get("functions") or []
    for item in entries:
        if isinstance(item, Mapping) and item.get("name") == function:
            raw_sigs = [str(sig) for sig in (item.get("signatures") or [])]
            normalized = [re.sub(r"^\d+\.\s*", "", s.strip()) for s in raw_sigs]
            return list(dict.fromkeys([*raw_sigs, *normalized]))
    raise ValueError(f"RUNTIME_ENTRY_MISSING:{module}.{function}")


def _option_type_fields(runtime: Mapping[str, Any]) -> dict[str, set[str]]:
    result: dict[str, set[str]] = {}
    for entry in runtime.get("option_types") or []:
        if not isinstance(entry, Mapping):
            continue
        name = entry.get("name")
        if not isinstance(name, str) or not name:
            continue
        fields = set()
        for item in entry.get("fields") or []:
            if isinstance(item, Mapping) and isinstance(item.get("name"), str):
                fields.add(item["name"])
            elif isinstance(item, str):
                fields.add(item)
        result[name] = fields
    return result


def build_verified_bindings(
    runtime: Mapping[str, Any],
    specs: Sequence[BindingSpec],
    *,
    profile_id: str,
    source: str = OFFICIAL_RUNTIME_SOURCE,
    strict_option_types: bool = False,
) -> dict[str, dict[str, Any]]:
    """Compile BindingSpecs into V4 binding records verified verbatim against ``runtime``."""
    fingerprint = runtime_fingerprint(dict(runtime))
    if fingerprint is None:
        raise ValueError("RUNTIME_FINGERPRINT_UNRESOLVED")
    available_options = _option_type_fields(runtime) if strict_option_types else {}
    bindings: dict[str, dict[str, Any]] = {}
    for spec in specs:
        observed = runtime_function_signatures(runtime, spec.module, spec.function)
        if spec.signature not in observed:
            raise ValueError(
                f"RUNTIME_SIGNATURE_UNRESOLVED:{spec.module}.{spec.function}:{spec.signature}"
            )
        if strict_option_types and spec.option_fields:
            for type_name, field_map in spec.option_fields.items():
                if type_name not in available_options:
                    raise ValueError(f"RUNTIME_OPTION_TYPE_MISSING:{type_name}")
                unknown = set(field_map) - available_options[type_name]
                if unknown:
                    raise ValueError(f"RUNTIME_OPTION_FIELDS_UNKNOWN:{type_name}:{sorted(unknown)}")
        referenced_native_types = set(re.findall(r"Marvelous::([A-Za-z0-9_]+)", spec.signature))
        registered_native_types = set(spec.option_fields or ()) | set(spec.enum_types or ())
        missing_native_types = sorted(referenced_native_types - registered_native_types)
        if missing_native_types:
            raise ValueError(
                f"BINDING_NATIVE_TYPE_UNREGISTERED:{spec.capability_id}:{missing_native_types}"
            )
        if spec.option_fields:
            valid_primitives = {"bool", "int", "float", "str", "list"}
            valid_nested = set(spec.option_fields)
            valid_enums = set(spec.enum_types or ())
            for type_name, field_map in spec.option_fields.items():
                for fname, kind in field_map.items():
                    base_kind = kind
                    if isinstance(kind, str) and kind.startswith("list[") and kind.endswith("]"):
                        base_kind = kind[5:-1].strip()
                    if (
                        base_kind not in valid_primitives
                        and base_kind not in valid_nested
                        and base_kind not in valid_enums
                    ):
                        raise ValueError(
                            f"BINDING_OPTION_FIELD_UNRESOLVED:{spec.capability_id}:{type_name}.{fname}:{kind}"
                        )
        validated_paths: list[dict[str, Any]] = []
        for path_spec in spec.paths:
            if (
                not isinstance(path_spec, Mapping)
                or not isinstance(path_spec.get("name"), str)
                or not path_spec["name"]
                or path_spec.get("direction") not in {"input", "output"}
                or (
                    "position" in path_spec
                    and path_spec["position"] is not None
                    and (type(path_spec["position"]) is not int or path_spec["position"] < 0)
                )
            ):
                raise ValueError(f"BINDING_PATH_SCHEMA_INVALID:{spec.capability_id}:{path_spec!r}")
            validated_paths.append(dict(path_spec))
        record: dict[str, Any] = {
            "profile_id": profile_id,
            "kind": "api",
            "module": spec.module,
            "function": spec.function,
            "workflow": None,
            "signature": spec.signature,
            "effects": list(spec.effects),
            "paths": validated_paths,
            "return_rule": spec.return_rule,
            "runtime_fingerprint": fingerprint,
            "preconditions": list(spec.preconditions),
            "required_postconditions": list(spec.required_postconditions),
            "validators": [dict(v) for v in spec.validators],
            "invalidates_topology": bool(spec.invalidates_topology),
            "scope": spec.scope,
            "source": source,
        }
        if spec.postcondition_adapter is not None:
            record["postcondition_adapter"] = spec.postcondition_adapter
        if spec.option_fields is not None:
            record["option_fields"] = {
                tname: dict(fmap) for tname, fmap in spec.option_fields.items()
            }
        if spec.enum_types is not None:
            record["enum_types"] = {
                ename: list(members) for ename, members in spec.enum_types.items()
            }
        if spec.extra_fields is not None:
            for extra_key, extra_val in spec.extra_fields.items():
                if extra_key == "contract_sha256":
                    raise ValueError("BINDING_EXTRA_FIELD_FORBIDDEN:contract_sha256")
                record[extra_key] = extra_val
        record["contract_sha256"] = digest(record)
        cap_id = spec.capability_id
        if cap_id in bindings:
            raise ValueError(f"DUPLICATE_BINDING_CAPABILITY:{cap_id}")
        bindings[cap_id] = record
    return bindings
