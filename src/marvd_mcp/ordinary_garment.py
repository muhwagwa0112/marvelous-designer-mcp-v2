"""Installed ordinary garment environment and immutable broker submission.

Discovery establishes identity and exact callable contracts. It never promotes
those contracts into material, avatar, mesh, or garment effect evidence.
"""

from __future__ import annotations

from pathlib import Path

from .atomic import atomic_write_bytes, read_json
from .garment_assets import observe_garment_assets
from .garment_tools import GarmentEnvironment
from .lock import InterProcessLock
from .models import Capability, Risk, Route
from .security import (
    authoring_confirmation_scope,
    load_or_create_secret,
    sign_mapping,
    verify_mapping,
)
from .sewing_observation_contract import sewing_export_method
from .shared import build_qualification as builds
from .shared.api_returns import resolve_return_contract, return_contract_available
from .shared.authoring_scope import runtime_key
from .shared.codec import canonical_bytes, digest, loads
from .shared.native_semantic_sewing import MAX_EDGES, MAX_PATTERNS, MAX_SEAMS


def _context(engine, pid):
    response = engine.workflow(
        "authoring_context", pid=pid, risk=Risk.READ_ONLY, timeout=20, checkpoint=False
    )
    value = response.get("result")
    if (
        response.get("status") != "ok"
        or response.get("authenticated_response") is not True
        or type(value) is not dict
        or value.get("mutation_ownership_contract") != "authoring_v1"
        or canonical_bytes(value.get("instance"))
        != canonical_bytes(response.get("target_instance"))
    ):
        raise ValueError("AUTHORING_OWNERSHIP_CONTRACT_UNAVAILABLE")
    scope = {**authoring_confirmation_scope(value), "runtime_key": runtime_key(value)}
    return value, scope, {"request_id": response["request_id"], "sha256": digest(response)}


def _getter(
    engine,
    scope,
    pid,
    function,
    *,
    module="export_api",
    unavailable="GARMENT_AVATAR_CATALOG_OBSERVATION_UNAVAILABLE",
):
    response = engine.api_invoke(module, function, [], pid=pid, checkpoint=False, timeout=20)
    if (
        response.get("status") != "ok"
        or response.get("authenticated_response") is not True
        or canonical_bytes(response.get("target_instance")) != canonical_bytes(scope["instance"])
    ):
        raise ValueError(unavailable)
    return response.get("result"), {
        "request_id": response["request_id"],
        "sha256": digest(response),
    }


class OrdinaryGarmentAuthoringFactory:
    """Code-owned factory registered by create_windows_runtime; no fixture authority."""

    def observe(self, engine, spec, *, pid=None):
        with InterProcessLock(
            "garment-observations", directory=engine.context.state_root / "locks"
        ):
            return self._observe(engine, spec, pid=pid)

    def _observe(self, engine, spec, *, pid=None):
        if engine.context.mode != "windows_legacy" or engine.context.bridge is not None:
            raise ValueError("GARMENT_ORDINARY_AUTHORING_PROFILE_UNAVAILABLE")
        observed, scope, context_receipt = _context(engine, pid)
        target_pid = scope["instance"]["pid"]
        diagnostics = []

        def missing(feature, reason, target=None):
            diagnostics.append(
                {"feature": feature, "target": target or spec.garment_id, "reason_code": reason}
            )

        asset_observations = observe_garment_assets(spec)
        diagnostics.extend(asset_observations["diagnostics"])
        catalog = {}
        if engine._ensure_runtime_manifest(target_pid):
            catalog = read_json(engine.registry.runtime_path, {}) or {}
            try:
                if runtime_key(catalog.get("authoring", {})) != scope["runtime_key"]:
                    raise ValueError("GARMENT_RUNTIME_CATALOG_SCOPE_CHANGED")
            except (TypeError, ValueError):
                catalog = {}
        if not catalog:
            missing("runtime.catalog", "GARMENT_AUTHENTICATED_RUNTIME_CATALOG_UNAVAILABLE")
        modules = catalog.get("modules", {})
        source_contract = observed.get("pattern_binding_contract") or {}
        if type(source_contract) is not dict:
            raise ValueError("GARMENT_PATTERN_BINDING_CONTRACT_INVALID")
        unit = source_contract.get("unit_binding") or {}
        if type(unit) is not dict:
            raise ValueError("GARMENT_PATTERN_UNIT_BINDING_INVALID")
        unit_reason = None
        try:
            if (
                source_contract.get("contract") != "straight_outer_edges_v1"
                or source_contract.get("available") is not True
            ):
                raise ValueError(
                    source_contract.get("reason_code") or "GARMENT_PATTERN_UNIT_BINDING_UNAVAILABLE"
                )
            builds.validate_unit_binding(
                unit,
                signatures=builds.runtime_signatures(
                    catalog, [("pattern_api", name) for name in builds.PATTERN_SIGNATURES]
                ),
            )
            unit_available = True
        except (ValueError, TypeError) as error:
            unit_available, unit_reason = False, str(error)
        if not unit_available:
            missing(
                "authoring.native_unit",
                unit_reason
                or source_contract.get("reason_code")
                or "GARMENT_PATTERN_UNIT_BINDING_UNAVAILABLE",
            )
        binding = source_contract if unit_available else None
        creation_contract = observed.get("pattern_creation_contract") or {}
        if type(creation_contract) is not dict:
            raise ValueError("GARMENT_PATTERN_CREATION_CONTRACT_INVALID")
        sewing_contract = observed.get("semantic_sewing_contract") or {}
        if type(sewing_contract) is not dict:
            raise ValueError("GARMENT_SEMANTIC_SEWING_CONTRACT_INVALID")
        grainline_contract = observed.get("semantic_grainline_contract") or {}
        if type(grainline_contract) is not dict:
            raise ValueError("GARMENT_GRAINLINE_CONTRACT_INVALID")
        from .shared.native_grainline import CONTRACT as GRAINLINE_CONTRACT
        from .shared.native_grainline import REQUIRED_METHODS as GRAINLINE_METHODS

        grainline_available = (
            unit_available
            and grainline_contract.get("contract") == GRAINLINE_CONTRACT
            and grainline_contract.get("available") is True
            and grainline_contract.get("contract_checked") is True
            and type(grainline_contract.get("required_methods")) is list
            and canonical_bytes(sorted(grainline_contract["required_methods"]))
            == canonical_bytes(GRAINLINE_METHODS)
            and type(grainline_contract.get("evidence_id")) is str
            and bool(grainline_contract["evidence_id"])
            and canonical_bytes(grainline_contract.get("unit_binding")) == canonical_bytes(unit)
        )
        if not grainline_available:
            missing(
                "authoring.grainline",
                grainline_contract.get("reason_code")
                or "GARMENT_GRAINLINE_ANGLE_BASIS_UNQUALIFIED",
            )
        from .shared.native_semantic_arrangement import CONTRACT as ARRANGEMENT_CONTRACT
        from .shared.native_semantic_arrangement import REQUIRED_METHODS as ARRANGEMENT_METHODS

        arrangement_contract = observed.get("semantic_arrangement_contract") or {}
        if type(arrangement_contract) is not dict:
            raise ValueError("GARMENT_ARRANGEMENT_CONTRACT_INVALID")
        arrangement_available = (
            unit_available
            and arrangement_contract.get("contract") == ARRANGEMENT_CONTRACT
            and arrangement_contract.get("available") is True
            and arrangement_contract.get("contract_checked") is True
            and canonical_bytes(arrangement_contract.get("required_methods"))
            == canonical_bytes(ARRANGEMENT_METHODS)
            and canonical_bytes(arrangement_contract.get("unit_binding")) == canonical_bytes(unit)
            and arrangement_contract.get("scope_sha256")
            == digest(
                {
                    key: observed[key]
                    for key in ("instance", "document_id", "document_epoch", "plugin_generation")
                }
            )
            and type(arrangement_contract.get("evidence_id")) is str
            and bool(arrangement_contract["evidence_id"])
        )
        required_methods = {
            "CreatePatternWithPoints",
            "GetLineLength",
            "GetPatternCount",
            "GetPatternInputInformation",
            "GetPatternPieceName",
            "SetPatternPieceName",
        }
        creation_available = (
            unit_available
            and creation_contract.get("available") is True
            and creation_contract.get("contract") == "straight_semantic_pattern_creation_v1"
            and creation_contract.get("binding_contract") == "straight_outer_edges_v1"
            and type(creation_contract.get("required_methods")) is list
            and all(type(item) is str for item in creation_contract["required_methods"])
            and canonical_bytes(sorted(creation_contract["required_methods"]))
            == canonical_bytes(sorted(required_methods))
            and canonical_bytes(creation_contract.get("unit_binding")) == canonical_bytes(unit)
        )
        exporter = sewing_export_method(sewing_contract)
        sewing_methods = {
            "AddSeamlinePairGroup",
            exporter,
            "GetSeamlinePairGroupCount",
            "GetPatternCount",
            "GetPatternPieceName",
            "GetPatternInputInformation",
            "GetLineLength",
        }
        sewing_available = (
            unit_available
            and sewing_contract.get("available") is True
            and sewing_contract.get("contract") == "straight_outer_sewing_v1"
            and sewing_contract.get("partial_available") is False
            and exporter is not None
            and type(sewing_contract.get("required_methods")) is list
            and all(type(item) is str for item in sewing_contract["required_methods"])
            and canonical_bytes(sorted(sewing_contract["required_methods"]))
            == canonical_bytes(sorted(sewing_methods))
            and canonical_bytes(sewing_contract.get("unit_binding")) == canonical_bytes(unit)
            and all(
                type(sewing_contract.get(key)) is int and sewing_contract[key] == value
                for key, value in (
                    ("max_patterns", MAX_PATTERNS),
                    ("max_seams", MAX_SEAMS),
                    ("max_edges", MAX_EDGES),
                )
            )
        )
        source = {
            "scope": scope,
            "catalog_sha256": digest(modules),
            "native_call_budget_contract": observed.get("native_call_budget_contract"),
            "native_call_budget_control_contract": observed.get(
                "native_call_budget_control_contract"
            ),
            "native_call_budget_admission_contract": observed.get(
                "native_call_budget_admission_contract"
            ),
            "native_call_budget_implementation_sha256": digest(
                (Path(__file__).parent / "shared" / "native_call_budget.py").read_text(
                    encoding="utf-8"
                )
            ),
            "source_asset_observations_sha256": digest(asset_observations),
            "pattern_binding_contract": source_contract,
            "pattern_creation_contract": creation_contract,
            "semantic_sewing_contract": sewing_contract,
            "semantic_grainline_contract": grainline_contract,
            "semantic_arrangement_contract": arrangement_contract,
            "native_arrangement_implementation_sha256": digest(
                (Path(__file__).parent / "shared" / "native_semantic_arrangement.py").read_text(
                    encoding="utf-8"
                )
            ),
            "arrangement_prerequisites_implementation_sha256": digest(
                (Path(__file__).parent / "garment_arrangement.py").read_text(encoding="utf-8")
            ),
            "native_grainline_implementation_sha256": digest(
                (Path(__file__).parent / "shared" / "native_grainline.py").read_text(
                    encoding="utf-8"
                )
            ),
            "factory_sha256": digest(Path(__file__).read_text(encoding="utf-8")),
            "lowerer_sha256": digest(
                (Path(__file__).parent / "workflows" / "garment_operations.py").read_text(
                    encoding="utf-8"
                )
            ),
            "spec_sha256": digest(spec.model_dump(mode="json")),
        }
        if observed.get("native_call_budget_contract") != "actual_native_calls_v1":
            missing("budget.native_calls", "GARMENT_NATIVE_CALL_ACCOUNTING_UNAVAILABLE")
        if observed.get("native_call_budget_control_contract") != "native_budget_control_v1":
            missing("budget.native_calls", "GARMENT_NATIVE_BUDGET_CONTROL_UNAVAILABLE")
        if (
            observed.get("native_call_budget_admission_contract")
            != "journaled_authoring_context_v1"
        ):
            missing("budget.native_calls", "GARMENT_NATIVE_BUDGET_ADMISSION_UNAVAILABLE")
        native_contracts, ids = {}, []
        for module, details in modules.items():
            if details.get("available") is not True:
                continue
            for function in details.get("functions", []):
                name = function.get("name")
                if type(name) is not str:
                    continue
                rule = resolve_return_contract(module, name, function.get("doc", ""))
                checked = return_contract_available(module, name, rule)
                identifier = f"api.{module}.{name}"
                native_contracts[identifier] = {
                    "present": True,
                    "contract_checked": checked,
                    "effect_verified": False,
                    "signatures": function.get("signatures", []),
                    "return_contract": rule,
                }
                if checked:
                    ids.append(identifier)
        if unit_available:
            ids.append("workflow.observe_pattern_binding")
        if creation_available:
            ids.append("workflow.create_semantic_pattern")
        if sewing_available:
            ids.append("workflow.semantic_sew")
        if grainline_available:
            ids.append("workflow.set_semantic_grainline")
        if arrangement_available:
            ids.extend(
                ("workflow.observe_semantic_arrangement", "workflow.arrange_semantic_pattern")
            )
        capabilities = {
            "runtime.garment_authoring": {
                "available": True,
                "contract_checked": True,
                "effect_verified": False,
                "source": source,
            },
            "runtime.native_contracts": native_contracts,
        }
        for identifier, native in native_contracts.items():
            capabilities[identifier] = {
                **native,
                "available": native["contract_checked"],
                "reason_code": "GARMENT_NATIVE_EFFECT_EVIDENCE_UNAVAILABLE",
            }
        capabilities["workflow.observe_pattern_binding"] = {
            "available": unit_available,
            "contract_checked": unit_available,
            "effect_verified": unit_available,
            "evidence_id": unit.get("evidence_id") if unit_available else None,
            "verification_scope": "readback_semantics_only",
            "binding_contract": binding,
        }
        capabilities["workflow.create_semantic_pattern"] = {
            "available": creation_available,
            "contract_checked": creation_available,
            "effect_verified": False,
            "creation_contract": creation_contract,
            "reason_code": "GARMENT_NATIVE_EFFECT_EVIDENCE_UNAVAILABLE",
        }
        capabilities["workflow.semantic_sew"] = {
            "available": sewing_available,
            "contract_checked": sewing_available,
            "effect_verified": False,
            "sewing_contract": sewing_contract,
            "reason_code": "GARMENT_NATIVE_EFFECT_EVIDENCE_UNAVAILABLE",
        }
        capabilities["workflow.set_semantic_grainline"] = {
            "available": grainline_available,
            "contract_checked": grainline_available,
            "effect_verified": False,
            "grainline_contract": grainline_contract,
            "reason_code": "GARMENT_NATIVE_EFFECT_EVIDENCE_UNAVAILABLE"
            if grainline_available
            else grainline_contract.get("reason_code")
            or "GARMENT_GRAINLINE_ANGLE_BASIS_UNQUALIFIED",
        }
        capabilities["workflow.arrange_semantic_pattern"] = {
            "available": arrangement_available,
            "contract_checked": arrangement_available,
            "effect_verified": False,
            "arrangement_contract": arrangement_contract,
            "verification_scope": "arrangement_metadata_readback",
            "reason_code": "GARMENT_REALIZED_3D_PLACEMENT_READBACK_UNAVAILABLE"
            if arrangement_available
            else arrangement_contract.get("reason_code")
            or "GARMENT_AVATAR_LANDMARK_FRAME_ADAPTER_UNAVAILABLE",
        }
        # These are callable routes, not evidence that a garment phase preserved
        # all requested state. The compiler independently requires effect proof.
        features = {
            "authoring.patterns": "workflow.create_semantic_pattern",
            "authoring.bind": "workflow.observe_pattern_binding",
            "authoring.sewing": "workflow.semantic_sew",
            "authoring.grainline": "workflow.set_semantic_grainline",
            "authoring.arrange": "workflow.arrange_semantic_pattern",
            "authoring.simulation": "api.utility_api.Simulate",
            "export.zprj": "api.export_api.ExportZPrjW",
        }
        for feature, identifier in features.items():
            capabilities[feature] = {
                "available": identifier in ids,
                "contract_checked": identifier in ids,
                "effect_verified": False,
                "capability_id": identifier,
                "reason_code": "GARMENT_PHASE_EFFECT_EVIDENCE_UNAVAILABLE",
            }
        avatar = {
            "avatar_ref": spec.avatar_ref,
            "identity_verified": False,
            "measurements": {},
            "landmarks_mm": {},
            "source_receipts": [],
        }
        receipts = [context_receipt]
        from .garment_materials import acquire_inventory, material_diagnostics
        from .shared.native_material_inventory import CONTRACT as MATERIAL_INVENTORY_CONTRACT

        material_contract = observed.get("material_inventory_contract") or {}
        if type(material_contract) is not dict:
            raise ValueError("GARMENT_MATERIAL_INVENTORY_CONTRACT_INVALID")
        material_observation = {
            "availability": "unavailable",
            "reason_code": material_contract.get("reason_code")
            or "GARMENT_MATERIAL_INVENTORY_UNAVAILABLE",
        }
        if (
            material_contract.get("contract") == MATERIAL_INVENTORY_CONTRACT
            and material_contract.get("available") is True
        ):
            try:
                material_observation = acquire_inventory(engine, scope, pid=target_pid)
                receipts.append(material_observation["source_receipt"])
            except (ValueError, RuntimeError, LookupError, OSError) as error:
                material_observation["reason_code"] = str(error)[:200]
        diagnostics.extend(material_diagnostics(spec, material_observation))
        source.update(
            material_inventory_contract=material_contract,
            material_inventory_sha256=material_observation.get("inventory_sha256"),
            material_inventory_implementation_sha256=digest(
                (Path(__file__).parent / "shared" / "native_material_inventory.py").read_text(
                    encoding="utf-8"
                )
            ),
            material_prerequisites_implementation_sha256=digest(
                (Path(__file__).parent / "garment_materials.py").read_text(encoding="utf-8")
            ),
        )
        pattern_catalog = None
        try:
            response = engine.workflow(
                "list_patterns", pid=target_pid, risk=Risk.READ_ONLY, checkpoint=False, timeout=20
            )
            rows = response.get("result")
            if (
                response.get("status") != "ok"
                or response.get("authenticated_response") is not True
                or canonical_bytes(response.get("target_instance"))
                != canonical_bytes(scope["instance"])
                or type(rows) is not list
                or any(
                    type(row) is not dict
                    or type(row.get("index")) is not int
                    or row["index"] != index
                    or type(row.get("name")) is not str
                    for index, row in enumerate(rows)
                )
            ):
                raise ValueError("GARMENT_PATTERN_CATALOG_OBSERVATION_UNAVAILABLE")
            pattern_catalog = [{"index": row["index"], "name": row["name"]} for row in rows]
            receipts.append({"request_id": response["request_id"], "sha256": digest(response)})
            for panel in spec.panels:
                if any(row["name"] == panel.name for row in pattern_catalog):
                    missing("authoring.patterns", "GARMENT_TARGET_NAME_ALREADY_EXISTS", panel.id)
        except (ValueError, RuntimeError, LookupError, OSError) as error:
            missing("authoring.patterns", str(error)[:200])
        sewing_inventory = None
        if spec.seams:
            if (
                pattern_catalog is not None
                and len(pattern_catalog) + len(spec.panels) > MAX_PATTERNS
            ):
                missing("authoring.sewing", "GARMENT_SEWING_PATTERN_CAPACITY_EXCEEDED")
            pattern_module = modules.get("pattern_api", {})
            count_callable = pattern_module.get("available") is True and any(
                row.get("name") == "GetSeamlinePairGroupCount"
                for row in pattern_module.get("functions", [])
            )
            if count_callable:
                try:
                    count, receipt = _getter(
                        engine,
                        scope,
                        target_pid,
                        "GetSeamlinePairGroupCount",
                        module="pattern_api",
                        unavailable="GARMENT_SEWING_INVENTORY_OBSERVATION_UNAVAILABLE",
                    )
                    if type(count) is not int or count < 0:
                        raise ValueError("GARMENT_SEWING_INVENTORY_COUNT_INVALID")
                    sewing_inventory = {"count": count}
                    receipts.append(receipt)
                    if count + len(spec.seams) > MAX_SEAMS:
                        missing("authoring.sewing", "GARMENT_SEWING_SEAM_CAPACITY_EXCEEDED")
                except (ValueError, RuntimeError, LookupError, OSError) as error:
                    missing("authoring.sewing", str(error)[:200])
            else:
                missing("authoring.sewing", "GARMENT_SEWING_INVENTORY_PREFLIGHT_UNAVAILABLE")
        avatar_functions = {
            row.get("name") for row in modules.get("export_api", {}).get("functions", [])
        }
        if {"GetAvatarCount", "GetAvatarNameList"} <= avatar_functions:
            try:
                count, count_receipt = _getter(engine, scope, target_pid, "GetAvatarCount")
                names, names_receipt = _getter(engine, scope, target_pid, "GetAvatarNameList")
                if (
                    type(count) is not int
                    or count < 0
                    or type(names) is not list
                    or len(names) != count
                    or any(type(name) is not str for name in names)
                ):
                    raise ValueError("GARMENT_AVATAR_CATALOG_INVALID")
                avatar.update(
                    catalog=[{"index": index, "name": name} for index, name in enumerate(names)],
                    source_receipts=[count_receipt, names_receipt],
                )
                receipts += [count_receipt, names_receipt]
                if names.count(spec.avatar_ref) == 1:
                    avatar.update(identity_verified=True, native_index=names.index(spec.avatar_ref))
                else:
                    missing(
                        "avatar.identity",
                        "GARMENT_AVATAR_UNIQUE_TARGET_UNAVAILABLE",
                        spec.avatar_ref,
                    )
            except (ValueError, RuntimeError, LookupError, OSError) as error:
                missing("avatar.identity", str(error)[:200], spec.avatar_ref)
        else:
            missing("avatar.identity", "GARMENT_AVATAR_CATALOG_ROUTE_UNAVAILABLE", spec.avatar_ref)
        # Name/index observations establish neither physical measurement units nor
        # a landmark coordinate frame. No fallback avatar or default pose is used.
        if spec.measurement_bindings:
            missing(
                "avatar.measurements",
                "GARMENT_AVATAR_MEASUREMENT_UNIT_ADAPTER_UNAVAILABLE",
                spec.avatar_ref,
            )
        from .garment_arrangement import acquire_arrangement, arrangement_diagnostics

        arrangement_observation = {
            "availability": "unavailable",
            "reason_code": arrangement_contract.get("reason_code")
            or "GARMENT_AVATAR_LANDMARK_FRAME_ADAPTER_UNAVAILABLE",
        }
        if spec.arrangement and arrangement_available:
            try:
                arrangement_observation = acquire_arrangement(
                    engine,
                    scope,
                    arrangement_contract,
                    plugin_generation=observed["plugin_generation"],
                    pid=target_pid,
                )
                value = arrangement_observation["observation"]
                if (
                    value["avatar_ref"] != spec.avatar_ref
                    or not avatar["identity_verified"]
                    or value["avatar_index"] != avatar["native_index"]
                ):
                    raise ValueError("GARMENT_LANDMARK_AVATAR_TARGET_CHANGED")
                receipts.append(arrangement_observation["source_receipt"])
                avatar.update(
                    landmarks_mm=value["landmarks_mm"], landmark_evidence_id=value["evidence_id"]
                )
                avatar["source_receipts"].append(arrangement_observation["source_receipt"])
            except (ValueError, RuntimeError, LookupError, OSError) as error:
                arrangement_observation = {
                    "availability": "unavailable",
                    "reason_code": str(error)[:200],
                }
        diagnostics.extend(arrangement_diagnostics(spec, arrangement_observation))
        source["arrangement_observation_sha256"] = arrangement_observation.get("observation_sha256")
        if any(
            name.startswith(("warp_strain", "weft_strain", "shear_deg"))
            for name in spec.quality_profile.metrics
        ):
            missing("authoring.rest_capture", "GARMENT_REST_CORRESPONDENCE_ADAPTER_UNAVAILABLE")
        final_observed, final_scope, final_receipt = _context(engine, target_pid)
        receipts.append(final_receipt)
        if (
            canonical_bytes(final_scope) != canonical_bytes(scope)
            or canonical_bytes(final_observed.get("pattern_binding_contract") or {})
            != canonical_bytes(source_contract)
            or canonical_bytes(final_observed.get("pattern_creation_contract") or {})
            != canonical_bytes(creation_contract)
            or canonical_bytes(final_observed.get("semantic_sewing_contract") or {})
            != canonical_bytes(sewing_contract)
            or canonical_bytes(final_observed.get("semantic_grainline_contract") or {})
            != canonical_bytes(grainline_contract)
            or canonical_bytes(final_observed.get("semantic_arrangement_contract") or {})
            != canonical_bytes(arrangement_contract)
            or canonical_bytes(final_observed.get("material_inventory_contract") or {})
            != canonical_bytes(material_contract)
        ):
            raise ValueError("GARMENT_DOCUMENT_CHANGED_DURING_OBSERVATION")
        from .ordinary_garment_phases import OrdinaryGarmentPhaseFactory

        phase_factory = engine.context.domain_factories.get("ordinary_garment_phases")
        phase_observation = (
            phase_factory.observe(scope, spec, existing_patterns=pattern_catalog)
            if type(phase_factory) is OrdinaryGarmentPhaseFactory
            else None
        )
        source.update(
            ordinary_export_phases=phase_observation,
            pattern_catalog_sha256=digest(pattern_catalog),
            sewing_inventory_sha256=digest(sewing_inventory),
            avatar_catalog_sha256=digest(avatar.get("catalog")),
            diagnostics_sha256=digest(diagnostics),
        )
        cache_path = engine.context.state_root / "garment-observations" / (digest(source) + ".json")
        secret = load_or_create_secret(engine.context.state_root / "secret.bin")
        if cache_path.is_file():
            cached = loads(cache_path.read_bytes())
            if (
                type(cached) is dict
                and verify_mapping(cached, secret)
                and canonical_bytes(cached.get("source")) == canonical_bytes(source)
            ):
                value = cached["environment"]
                cached["latest_source_receipts"] = receipts
                cached["signature"] = sign_mapping(cached, secret)
                atomic_write_bytes(cache_path, canonical_bytes(cached))
                return GarmentEnvironment(
                    engine.context,
                    value["capabilities"],
                    value["avatar_observation"],
                    tuple(value["diagnostics"]),
                    value["authoring_admitted"],
                    value["authoring"],
                )
            raise ValueError("GARMENT_OBSERVATION_CACHE_SIGNATURE_INVALID")
        authoring = {
            **source,
            "native_unit": unit["unit"] if unit_available else None,
            "capability_ids": sorted(ids),
            "binding_contract": binding,
            "sewing_contract": sewing_contract,
            "grainline_contract": grainline_contract,
            "arrangement_contract": arrangement_contract,
            "arrangement_observation": arrangement_observation,
            "plugin_generation": observed["plugin_generation"],
            "sewing_inventory": sewing_inventory,
            "material_observation": material_observation,
            "asset_observations": asset_observations["assets"],
            "source_receipts": receipts,
        }
        if phase_observation and not phase_observation.get("blockers"):
            # This route proves only the frozen mesh-evaluation portion. Other
            # phase and effect prerequisites keep their independent blockers.
            for format, row in phase_observation.get("routes", {}).items():
                capabilities["export." + format] = {
                    "available": True,
                    "contract_checked": True,
                    "effect_verified": True,
                    "evidence_id": digest(row["qualification"]),
                    "verification_scope": "qualified_frozen_export_evaluation",
                }
                for name in row["qualification"].get("metric_names", []):
                    capabilities["quality.output." + name] = capabilities["export." + format]
                if spec.output_profile.require_consumer and format != "zprj":
                    capabilities["consumer." + spec.output_profile.consumer_id] = capabilities[
                        "export." + format
                    ]
        value = {
            "capabilities": capabilities,
            "avatar_observation": avatar,
            "diagnostics": diagnostics,
            "authoring_admitted": True,
            "authoring": authoring,
        }
        cache = {"source": source, "environment": value, "latest_source_receipts": receipts}
        cache["signature"] = sign_mapping(cache, secret)
        atomic_write_bytes(cache_path, canonical_bytes(cache))
        return GarmentEnvironment(
            engine.context, capabilities, avatar, tuple(diagnostics), True, authoring
        )

    def lower(self, plan, environment):
        from .workflows.garment_operations import lower_garment_plan

        source = environment.authoring or {}
        from .ordinary_garment_phases import OrdinaryGarmentPhaseFactory

        phase_factory = environment.source.domain_factories.get("ordinary_garment_phases")
        phase_factory = (
            phase_factory if type(phase_factory) is OrdinaryGarmentPhaseFactory else None
        )
        return lower_garment_plan(
            plan,
            capabilities=environment.capabilities,
            avatar_observation=environment.avatar_observation,
            native_unit=source.get("native_unit"),
            capability_ids=source.get("capability_ids", []),
            binding_contract=source.get("binding_contract"),
            sewing_contract=source.get("sewing_contract"),
            phase_factory=phase_factory,
            grainline_contract=source.get("grainline_contract"),
            material_observation=source.get("material_observation"),
            arrangement_contract=source.get("arrangement_contract"),
            arrangement_observation=(source.get("arrangement_observation") or {}).get(
                "observation"
            ),
            phase_observation=source.get("ordinary_export_phases"),
            output_root=environment.source.output_roots[0]
            if environment.source.output_roots
            else None,
        )

    @staticmethod
    def _ordinary_plan(plan, authoring, lowered_plan):
        return {
            **lowered_plan,
            "garment_plan_id": plan.plan_id,
            "environment_sha256": digest(authoring),
            "expected_document_scope": authoring["scope"],
        }

    def recover(self, engine, plan, record, intent_id):
        """Observe an existing immutable intent before touching the current MD document."""
        from .broker.client import BrokerClient
        from .broker.store import JobStore

        client = BrokerClient()
        if not (client.root / "jobs.sqlite3").is_file():
            return None
        existing = JobStore(client.root).find_intent(intent_id)
        if existing is None:
            return None
        expected = self._ordinary_plan(plan, record["authoring"], record["lowered"]["plan"])
        if existing["kind"] != "authoring.garment" or existing["request"]["plan"].get(
            "input_plan_sha256"
        ) != digest(expected):
            raise ValueError("AUTHORING_INTENT_PAYLOAD_CONFLICT")
        return engine._authoring_wait(existing, client.root, 0, True)

    def submit(
        self,
        engine,
        plan,
        *,
        intent_id,
        pid,
        confirmation_token,
        timeout,
        execute,
        environment,
        lowered,
    ):
        from .garment_tools import execute_garment

        if execute is not execute_garment or environment.source is not engine.context:
            raise ValueError("TRUSTED_GARMENT_ENVIRONMENT_REQUIRED")
        actual = self.lower(plan, environment)
        if (
            not actual.ready
            or canonical_bytes(actual.to_dict()) != canonical_bytes(lowered)
            or not plan.ready
            or environment.diagnostics
            or not environment.authoring_admitted
        ):
            raise ValueError("GARMENT_LOWERED_PLAN_NOT_EXECUTABLE")
        _, current_scope, _ = _context(engine, pid)
        if canonical_bytes(current_scope) != canonical_bytes(environment.authoring["scope"]):
            raise ValueError("GARMENT_RUNTIME_SCOPE_CHANGED_REPREPARE_REQUIRED")
        from .garment_materials import require_inventory_unchanged

        require_inventory_unchanged(
            engine,
            current_scope,
            environment.authoring.get("material_observation"),
            pid=current_scope["instance"]["pid"],
        )
        previous_arrangement = environment.authoring.get("arrangement_observation") or {}
        if previous_arrangement.get("availability") == "observed":
            from .garment_arrangement import acquire_arrangement

            current_arrangement = acquire_arrangement(
                engine,
                current_scope,
                environment.authoring["arrangement_contract"],
                plugin_generation=environment.authoring["plugin_generation"],
                pid=current_scope["instance"]["pid"],
            )
            if (
                current_arrangement["observation_sha256"]
                != previous_arrangement["observation_sha256"]
            ):
                raise ValueError("GARMENT_LANDMARK_STATE_CHANGED_REPREPARE_REQUIRED")
        capability = Capability(
            id="workflow.garment_authoring",
            title="Create the prepared garment",
            domain="pattern",
            route=Route.WORKFLOW,
            risk=Risk.MUTATING,
        )
        ordinary = self._ordinary_plan(plan, environment.authoring, actual.plan)
        return engine.authoring_submission(
            ordinary,
            capability=capability,
            intent_id=intent_id,
            pid=pid,
            confirmation_token=confirmation_token,
            timeout=timeout,
            checkpoint=True,
            as_job=True,
            kind="authoring.garment",
        )
