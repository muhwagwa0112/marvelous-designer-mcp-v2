"""Reconcile evidence without probing MD or promoting documentation to availability."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from ..docs_api import Signature, parse_signature
from ..shared.codec import digest
from .model import APIContract, ApprovedBinding, OverloadContract

# Documented in the work order's F14/D02, including the existing flattened manifest.
# This cannot be erased merely by rediscovering the same bool signature.
KNOWN_CONFLICTS = {
    "api.pattern_api.AddSeamlinePairGroup": ("SEAM_RETURN_BOOL_VS_NAME",),
}


def _json_value(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _json_value(child) for key, child in value.items()}
    if isinstance(value, (tuple, list)):
        return [_json_value(child) for child in value]
    if isinstance(value, (set, frozenset)):
        return sorted(value)
    return value


def signature_key(signature: Signature, *, include_return: bool = True) -> str:
    def annotation(spec: Any) -> dict:
        return {
            "name": spec.name,
            "arguments": [annotation(a) for a in spec.arguments],
            "status": spec.status,
        }

    value = {
        "name": signature.name,
        "status": signature.status,
        "parameters": [
            {
                "name": p.name,
                "kind": p.kind,
                "type": annotation(p.type),
                "default_raw": p.default_raw,
            }
            for p in signature.parameters
        ],
    }
    if include_return:
        value["returns"] = annotation(signature.returns)
    if signature.status != "parsed":
        value["unknown_raw"] = signature.raw
    return digest(value)


def binding_digest(bindings: tuple[ApprovedBinding, ...]) -> str:
    return digest([_json_value(asdict(b)) for b in sorted(bindings, key=lambda b: b.signature)])


def runtime_fingerprint(runtime: dict | None) -> str | None:
    """Fingerprint supplied observations only; None means identity is insufficient.

    Required snapshot keys: md_build, python_abi, plugin_hash, modules and
    option_types. A legacy snapshot lacking these keys remains unbound.
    """
    if not runtime or any(
        type(runtime.get(key)) is not str or not runtime[key]
        for key in ("md_build", "python_abi", "plugin_hash")
    ):
        return None
    modules = runtime.get("modules")
    options = runtime.get("option_types")
    if type(modules) is not dict or type(options) is not list:
        return None
    normalized_modules = {}
    for module, details in modules.items():
        if type(details) is not dict or type(details.get("functions")) is not list:
            return None
        normalized_modules[module] = sorted(
            [
                {"name": item["name"], "signatures": sorted(item.get("signatures", []))}
                for item in details["functions"]
            ],
            key=lambda item: item["name"],
        )
    if any(
        type(option) is not dict or "name" not in option or "fields" not in option
        for option in options
    ):
        return None
    # ABI/schema identity includes names, types and availability, not values of
    # option instances. Actual constructor observations remain in the snapshot;
    # calls must explicitly validate/set the options they depend on.
    normalized_options = []
    for option in options:
        fields = option["fields"]
        if type(fields) is list:
            fields = [
                {key: value for key, value in item.items() if key != "value"}
                if isinstance(item, dict) and type(item.get("default_observed")) is bool
                else item
                for item in fields
            ]
            fields = sorted(fields, key=lambda item: digest(item))
        normalized_options.append(
            {"name": option["name"], "fields": fields, "constructor_error": option.get("error")}
        )
    return digest(
        {
            "md_build": runtime["md_build"],
            "python_abi": runtime["python_abi"],
            "plugin_hash": runtime["plugin_hash"],
            "modules": normalized_modules,
            "option_types": sorted(normalized_options, key=lambda item: item["name"]),
        }
    )


def _entries(manifest: dict | None) -> dict[str, list[dict]]:
    result: dict[str, list[dict]] = {}
    for module, details in (manifest or {}).get("modules", {}).items():
        if module == "unassigned":
            continue
        for function in details.get("functions", []):
            result.setdefault(f"api.{module}.{function['name']}", []).append(function)
    return result


def reconcile_contract(
    capability_id: str,
    documented_entries: list[dict] | None = None,
    runtime_entries: list[dict] | None = None,
    *,
    runtime_probed: bool = False,
    fingerprint: str | None = None,
    md_build: str = "2026.1.149.58486",
    approved_bindings: tuple[ApprovedBinding, ...] = (),
    provenance: tuple[dict, ...] = (),
    verification: dict | None = None,
) -> APIContract:
    """Resolve a single API. All source definitions remain in overload provenance."""
    documented_entries = documented_entries or []
    runtime_entries = runtime_entries or []
    presence = "present" if runtime_entries else "missing" if runtime_probed else "unprobed"
    all_provenance = list(provenance)
    definitions: dict[str, tuple[Signature, list[dict]]] = {}
    docs_keys: set[str] = set()
    runtime_keys: set[str] = set()
    for kind, entries in (("documentation", documented_entries), ("runtime", runtime_entries)):
        for entry in entries:
            sources = entry.get("provenance") or [{"kind": kind}]
            all_provenance.extend(sources)
            overloads = entry.get("overloads", [])
            for index, raw in enumerate(entry.get("signatures", [])):
                signature = parse_signature(raw)
                key = signature_key(signature)
                if key not in definitions:
                    definitions[key] = (signature, [])
                elif kind == "runtime":
                    # Equal semantic keys can still differ in raw spelling.
                    # Dispatch exposes the observed spelling; docs stay in provenance.
                    definitions[key] = (signature, definitions[key][1])
                precise = overloads[index].get("provenance") if index < len(overloads) else None
                definitions[key][1].extend(
                    [{"kind": kind, "raw": raw, "source": precise or source} for source in sources]
                )
                (docs_keys if kind == "documentation" else runtime_keys).add(key)
    # Collapse only one exact reviewed pair, keeping both original signatures and
    # their evidence. Extra/unknown overloads remain strict drift blockers.
    documented_signatures: dict[str, tuple[Signature, ...]] = {}
    for binding in approved_bindings:
        if not binding.documented_signature or binding.runtime_fingerprint != fingerprint:
            continue
        from .builtins import reviewed_signature_adapter

        adapter = reviewed_signature_adapter(
            capability_id, binding.documented_signature, binding.signature, md_build=md_build
        )
        if (
            adapter is None
            or binding.signature_adapter_id != adapter["id"]
            or binding.argument_aliases != adapter["argument_aliases"]
            or binding.type_aliases != adapter["type_aliases"]
        ):
            continue
        doc_key = signature_key(parse_signature(binding.documented_signature))
        native_key = signature_key(parse_signature(binding.signature))
        if docs_keys != {doc_key} or runtime_keys != {native_key} or doc_key == native_key:
            continue
        documented, sources = definitions.pop(doc_key)
        definitions[native_key][1].extend(sources)
        definitions[native_key][1].append(
            {
                "kind": "reviewed_signature_adapter",
                "source": adapter["source"],
                "approval_id": binding.approval_id,
                "adapter_id": adapter["id"],
                "runtime_fingerprint": fingerprint,
                "documented_raw": documented.raw,
                "runtime_raw": definitions[native_key][0].raw,
            }
        )
        documented_signatures[native_key] = (documented,)
        docs_keys = {native_key}
    conflicts = list(KNOWN_CONFLICTS.get(capability_id, ()))
    argument_groups: dict[str, set[str]] = {}
    for key, (signature, _) in definitions.items():
        argument_groups.setdefault(signature_key(signature, include_return=False), set()).add(key)
    if any(len(keys) > 1 for keys in argument_groups.values()):
        conflicts.append("RETURN_SIGNATURE_CONFLICT")
    if docs_keys and runtime_keys and docs_keys != runtime_keys:
        conflicts.append("RUNTIME_SIGNATURE_DRIFT")
    approved_by_key: dict[str, list[ApprovedBinding]] = {}
    for binding in approved_bindings:
        approved_by_key.setdefault(signature_key(parse_signature(binding.signature)), []).append(
            binding
        )
    overloads = []
    unresolved_conflicts = set(conflicts)
    for key, (signature, sources) in definitions.items():
        blockers = []
        candidates = approved_by_key.get(key, [])
        binding = candidates[0] if len(candidates) == 1 else None
        if len(candidates) > 1:
            blockers.append("MULTIPLE_APPROVED_BINDINGS")
        if signature.status != "parsed":
            blockers.append("UNKNOWN_SIGNATURE")
        if not binding:
            blockers.append("ADAPTER_MISSING")
        else:
            if (
                binding.signature_adapter_id
                or binding.documented_signature
                or binding.argument_aliases
                or binding.type_aliases
            ) and key not in documented_signatures:
                blockers.append("SIGNATURE_ADAPTER_UNCONFIRMED")
            if not fingerprint or binding.runtime_fingerprint != fingerprint:
                blockers.append("BINDING_STALE")
            if key not in runtime_keys:
                blockers.append("RUNTIME_SIGNATURE_UNCONFIRMED")
            if binding.modal_behavior not in {"none", "may_show", "requires_user"}:
                blockers.append("MODAL_BEHAVIOR_UNRESOLVED")
            if binding.thread_affinity not in {"md_main", "adapter_managed"}:
                blockers.append("THREAD_AFFINITY_UNRESOLVED")
            for validator in binding.validators:
                if validator.argument not in {p.name for p in signature.parameters}:
                    blockers.append("INVALID_ARGUMENT_VALIDATOR")
            for path in binding.path_specs:
                if path.argument not in {p.name for p in signature.parameters}:
                    blockers.append("INVALID_PATH_SPEC")
            # Fixture metadata is checked against the approved binding set below.
            valid_fixture = (
                verification
                and verification.get("level") == "md_fixture"
                and verification.get("capability_id") == capability_id
                and verification.get("runtime_fingerprint") == fingerprint
                and verification.get("binding_digest") == binding_digest(approved_bindings)
                and verification.get("evidence_id") == binding.fixture_evidence_id
                and bool(binding.fixture_evidence_id)
            )
            if not blockers and valid_fixture:
                unresolved_conflicts.difference_update(binding.resolves_conflicts)
        overloads.append(
            OverloadContract(
                key,
                signature,
                tuple(sources),
                binding,
                tuple(blockers),
                documented_signatures.get(key, ()),
            )
        )
    verification_level = "none"
    if (
        verification
        and verification.get("runtime_fingerprint") == fingerprint
        and fingerprint
        and verification.get("binding_digest") == binding_digest(approved_bindings)
        and verification.get("capability_id") == capability_id
        and verification.get("evidence_id")
        and verification.get("level") in {"offline", "windows_host", "md_fixture"}
        and approved_bindings
        and all(not o.blockers for o in overloads if o.binding)
    ):
        verification_level = verification["level"]
    ready = bool(overloads) and all(o.resolved for o in overloads)
    blockers = tuple(sorted(unresolved_conflicts))
    return APIContract(
        capability_id=capability_id,
        documented=bool(documented_entries),
        runtime_presence=presence,
        adapter_state="implemented"
        if ready and not blockers
        else "conditional"
        if approved_bindings
        else "missing",
        verification_level=verification_level,
        contract_state="conflict" if blockers else "resolved" if ready else "candidate",
        overloads=tuple(overloads),
        conflicts=tuple(conflicts),
        source_ids=tuple(
            sorted({str(p.get("source", p.get("kind", "unknown"))) for p in all_provenance})
        ),
        provenance=tuple(all_provenance),
        runtime_fingerprint=fingerprint,
        blockers=blockers,
    )


class ContractRegistry:
    """In-memory explicit reload; no network, filesystem, constructors or native calls."""

    def __init__(
        self,
        official: dict,
        runtime: dict | None = None,
        *,
        approved_bindings: dict[str, tuple[ApprovedBinding, ...]] | None = None,
        verification: dict[str, dict] | None = None,
    ) -> None:
        self.reload(
            official, runtime, approved_bindings=approved_bindings, verification=verification
        )

    def reload(
        self,
        official: dict,
        runtime: dict | None = None,
        *,
        approved_bindings: dict[str, tuple[ApprovedBinding, ...]] | None = None,
        verification: dict[str, dict] | None = None,
    ) -> None:
        docs, observed = _entries(official), _entries(runtime)
        approved = approved_bindings or {}
        fingerprint = runtime_fingerprint(runtime)
        contracts = {}
        for capability_id in sorted(docs.keys() | observed.keys() | approved.keys()):
            module = capability_id.split(".")[1]
            probed = bool(
                runtime
                and (
                    runtime.get("inventory_complete") is True
                    or module in runtime.get("modules", {})
                )
            )
            provenance = (
                (
                    {
                        "source": official.get("source", "official_manifest"),
                        "kind": "api_list",
                        "collected_at": official.get("fetched_at"),
                        "sha256": official.get("source_sha256"),
                    },
                )
                if capability_id in docs
                else ()
            )
            contracts[capability_id] = reconcile_contract(
                capability_id,
                docs.get(capability_id),
                observed.get(capability_id),
                runtime_probed=probed,
                fingerprint=fingerprint,
                md_build=(runtime or {}).get("md_build"),
                approved_bindings=approved.get(capability_id, ()),
                provenance=provenance,
                verification=(verification or {}).get(capability_id),
            )
        self._contracts = contracts
        self.fingerprint = fingerprint

    def get(self, capability_id: str) -> APIContract:
        return self._contracts[capability_id]

    def all(self) -> list[APIContract]:
        return list(self._contracts.values())

    def profile_readiness(self, capability_ids: list[str]) -> dict:
        blockers = {}
        for capability_id in capability_ids:
            contract = self._contracts.get(capability_id)
            reasons = []
            if contract is None:
                reasons.append("CONTRACT_MISSING")
            else:
                if contract.contract_state != "resolved":
                    reasons.append("CONTRACT_UNRESOLVED")
                if contract.runtime_presence != "present":
                    reasons.append("RUNTIME_UNCONFIRMED")
                if contract.verification_level != "md_fixture":
                    reasons.append("HOST_UNVERIFIED")
                reasons.extend(contract.blockers)
            if reasons:
                blockers[capability_id] = reasons
        return {"ready": bool(capability_ids) and not blockers, "blockers": blockers}
