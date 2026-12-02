"""Installer-owned bindings selected from documented AND observed signatures."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from .contracts import ContractRegistry, reviewed_builtin_bindings, runtime_fingerprint
from .shared.codec import canonical_bytes, digest, loads


def _json_containers(value):
    if isinstance(value, dict):
        return {key: _json_containers(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_containers(item) for item in value]
    return value


def build_profile_bindings(
    official: dict[str, Any], runtime: dict[str, Any], *, profile_id: str = "first_edit"
) -> dict[str, dict[str, Any]]:
    fingerprint = runtime_fingerprint(runtime)
    if fingerprint is None:
        raise ValueError("RUNTIME_FINGERPRINT_UNRESOLVED")
    reviewed = reviewed_builtin_bindings(
        official,
        runtime_fingerprint=fingerprint,
        approval_id="md-mcp-work-order-20260921-adapters",
        runtime=runtime,
    )
    registry = ContractRegistry(official, runtime, approved_bindings=reviewed)
    names = {
        "api.pattern_api.GetPatternCount",
        "api.pattern_api.GetPatternPieceName",
        "api.fabric_api.GetFabricIndexForPattern",
    }
    if profile_id == "project_io":
        names = {"api.import_api.ImportZprjW", "api.export_api.ExportZPrjW"}
    elif profile_id != "core_readonly":
        names |= {
            "api.pattern_api.SetPatternPieceName",
            "api.fabric_api.AssignFabricToPattern",
            "api.import_api.ImportZprjW",
            "api.export_api.ExportZPrjW",
            "api.utility_api.NewProject",
        }
    bindings = {}
    for name in sorted(names):
        contract = registry.get(name)
        if contract.contract_state != "resolved" or contract.runtime_presence != "present":
            raise ValueError("CONTRACT_UNRESOLVED:" + name)
        overloads = [overload for overload in contract.overloads if overload.resolved]
        if len(overloads) != 1:
            raise ValueError("PROFILE_OVERLOAD_AMBIGUOUS:" + name)
        overload = overloads[0]
        reviewed_binding = overload.binding
        _, module, function = name.split(".", 2)
        bindings[name] = {
            "profile_id": profile_id,
            "kind": "api",
            "module": module,
            "function": function,
            "workflow": None,
            "effects": sorted(reviewed_binding.effects),
            "return_rule": reviewed_binding.return_rule,
            "contract_sha256": contract.contract_hash,
            "signature": overload.signature.raw,
            "preconditions": list(reviewed_binding.preconditions),
            "required_postconditions": list(reviewed_binding.required_postconditions),
            "validators": [asdict(v) for v in reviewed_binding.validators],
            "runtime_fingerprint": fingerprint,
            "documented_signature": reviewed_binding.documented_signature
            or reviewed_binding.signature,
            "signature_adapter_id": reviewed_binding.signature_adapter_id,
            "argument_aliases": dict(reviewed_binding.argument_aliases),
            "type_aliases": dict(reviewed_binding.type_aliases),
            "signature_provenance": list(overload.provenance),
            "approval_id": reviewed_binding.approval_id,
            "paths": [
                {
                    "position": next(
                        i
                        for i, p in enumerate(overload.signature.parameters)
                        if p.name == path.argument
                    ),
                    "name": path.argument,
                    "direction": path.role,
                }
                for path in reviewed_binding.path_specs
            ],
        }
        if name == "api.utility_api.NewProject":
            # Documented and observed NewProject() -> None match directly;
            # keep the registry's real runtime provenance and require kernel readback.
            bindings[name].update(
                invalidates_topology=True,
                postcondition_adapter="new_project_observed",
            )
            bindings[name]["contract_sha256"] = digest(
                {key: value for key, value in bindings[name].items() if key != "contract_sha256"}
            )
        if name == "api.import_api.ImportZprjW":
            from .adapters.project import ZPRJ_FIELDS

            if profile_id == "project_io":
                options = [
                    o for o in runtime["option_types"] if o.get("name") == "ImportZPRJOption"
                ]
                if (
                    len(options) != 1
                    or options[0].get("error")
                    or len(options[0]["fields"]) != len(ZPRJ_FIELDS)
                    or {
                        f["name"]: f.get("runtime_type")
                        for f in options[0]["fields"]
                        if f.get("default_observed") is True
                        and type(f.get("value")).__name__ == f.get("runtime_type")
                    }
                    != ZPRJ_FIELDS
                ):
                    raise ValueError("PROJECT_LOAD_OPTION_SCHEMA_UNOBSERVED")

            bindings[name].update(
                option_fields={"ImportZPRJOption": ZPRJ_FIELDS},
                invalidates_topology=True,
                required_postconditions=["project_path_matches"],
                postcondition_adapter="project_path_matches",
                option_fields_provenance="documented_and_runtime_typed"
                if profile_id == "project_io"
                else "official_api_types_reviewed_not_runtime_defaults",
                workflow_postconditions="restored managed targets verified by WorkflowRunner",
            )
            bindings[name]["contract_sha256"] = digest(
                {key: value for key, value in bindings[name].items() if key != "contract_sha256"}
            )
    workflows = ["list_patterns", "list_fabrics", "scene_info", "runtime_manifest"]
    if profile_id == "project_io":
        workflows = ["checkpoint", "save_project"]
    elif profile_id != "core_readonly":
        workflows += ["checkpoint", "save_project"]
    for workflow in workflows:
        saving = workflow in {"checkpoint", "save_project"}
        if saving:
            save = registry.get("api.export_api.ExportZPrjW")
            if save.contract_state != "resolved":
                raise ValueError("CONTRACT_UNRESOLVED:api.export_api.ExportZPrjW")
        binding = {
            "profile_id": profile_id,
            "kind": "workflow",
            "module": None,
            "function": None,
            "workflow": workflow,
            "effects": ["scene_read", "file_write"] if saving else ["scene_read"],
            "return_rule": "GetterValue",
            "required_postconditions": ["artifact_presence"] if saving else [],
            "paths": [{"position": None, "name": "path", "direction": "output"}] if saving else [],
            "runtime_fingerprint": fingerprint,
        }
        if saving:
            native = save.overloads[0]
            binding.update(
                native_capability_id=save.capability_id,
                native_contract_sha256=save.contract_hash,
                native_signature=native.signature.raw,
                documented_signature=native.binding.documented_signature or native.signature.raw,
                signature_adapter_id=native.binding.signature_adapter_id,
                argument_aliases=dict(native.binding.argument_aliases),
                signature_provenance=list(native.provenance),
            )
        binding["contract_sha256"] = digest(binding)
        bindings["workflow." + workflow] = binding
    return loads(canonical_bytes(_json_containers(bindings)))
