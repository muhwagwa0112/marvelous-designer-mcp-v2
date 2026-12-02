"""Concrete registry/environment/phase/measurement installation.

All bundle fields are frozen paired installation data. No wire plan can choose
an importable class, assign availability flags or install a source at runtime.
"""

from __future__ import annotations

from copy import deepcopy

from marvd_mcp.native_garment import InstalledNativeGarmentRoute
from marvd_mcp.qualified_phase_program import qualify_program, require
from marvd_mcp.scene.snapshots import ObservedSnapshot
from marvd_mcp.shared import build_qualification as builds
from marvd_mcp.shared.codec import digest

PHASES = (
    "create",
    "bind",
    "grainline",
    "materials",
    "notches",
    "internal_details",
    "internal_folds",
    "rest_capture",
    "arrange",
    "sew",
    "seam_folds",
    "atomic_import",
    "rebind_material_restore",
    "simulation",
    "simulation_quality",
    "candidate_quality",
    "candidate_seal",
)


def _capabilities(session, bundle):
    runtime = session._runtime_snapshot
    records, receipts = {}, []
    for capability, definition in sorted(bundle.CAPABILITY_RECORDS.items()):
        signatures = builds.runtime_signatures(runtime, definition["signature_pairs"])
        source = builds.select_build_contract(
            definition["feature"],
            executable_sha256=session.instance.to_dict()["executable_identity"],
            md_build=runtime["md_build"],
            python_abi=runtime["python_abi"],
            signatures=signatures,
            source=builds.source_contract(),
        )
        calibration = source["calibration"]
        require(
            calibration.get("candidate_only") is not True
            and not source["evidence_id"].startswith("candidate:")
            and capability in calibration.get("checked_capabilities", [])
            and calibration.get("validation_receipts"),
            "PRODUCTION_CAPABILITY_EFFECT_UNMEASURED:" + capability,
        )
        for program_id in definition.get("program_ids", []):
            qualify_program(session, bundle, program_id)
        records[capability] = {
            "available": True,
            "contract_checked": True,
            "effect_verified": True,
            "evidence_id": source["evidence_id"],
            "build_binding": source["binding"],
            "validation_receipts": deepcopy(calibration["validation_receipts"]),
        }
        if definition.get("preserved_features") is not None:
            require(
                set(definition["preserved_features"])
                <= set(calibration.get("preserved_features", [])),
                "PRODUCTION_IMPORT_PRESERVATION_UNMEASURED",
            )
            records[capability]["preserves"] = list(definition["preserved_features"])
        receipts.extend(calibration["validation_receipts"])
    return records, receipts


def _environment_observer(bridge, bundle):
    def observe(session, spec, snapshot):
        from marvd_mcp.generated_acquisition import current_avatar_observation, generated_scope_for
        from marvd_mcp.installed_measurement_provider import load_installed_calibration
        from marvd_mcp.simulation_completion import require_simulation_control
        from marvd_mcp.workorder.native_garment_policy import native_scope

        require(
            session.bridge is bridge
            and type(snapshot) is ObservedSnapshot
            and snapshot.source is session,
            "PRODUCTION_CURRENT_NATIVE_SESSION_REQUIRED",
        )
        require(
            spec.execution_scope.mode == "generated_candidate",
            "PRODUCTION_GENERATED_SCOPE_REQUIRED_NO_IMPLICIT_SCOPE_CHANGE",
        )
        physical = load_installed_calibration(session, bundle.MEASUREMENT_CONFIGS, bundle)
        control = require_simulation_control(session, session._runtime_snapshot)
        capabilities, receipts = _capabilities(session, bundle)
        if any(fold.kind == "seam" for fold in spec.folds):
            atomic = capabilities.get("authoring.atomic_seam_fold_import")
            require(atomic is not None, "GENERATED_ATOMIC_SEAM_FOLD_SOURCE_REQUIRED")
            atomic["selected"] = True
        capabilities["authoring.execution_scope"] = generated_scope_for(session, spec, snapshot)
        avatar = current_avatar_observation(session, spec, snapshot, bundle)
        require(avatar.get("source_receipts"), "PRODUCTION_AVATAR_SOURCE_REQUIRED")
        receipts.extend(avatar["source_receipts"])
        receipts.extend(control["calibration"]["validation_receipts"])
        diagnostics = []
        # OBJ has no rig/skin payload. This is an inconsistent requested output,
        # not a reason to delete skinned=True or quietly omit the OBJ deliverable.
        if spec.output_profile.skinned and "obj" in spec.output_profile.formats:
            diagnostics.append(
                {
                    "reason_code": "SKINNED_OBJ_FORMAT_INCOMPATIBLE",
                    "feature": "authoring.skinning",
                    "target": "obj",
                }
            )
        return ObservedSnapshot(
            {
                "contract": "native_garment_environment_v1",
                "scope": native_scope(session, snapshot.value),
                "evidence_id": "installed-generated:" + bundle.BUNDLE_ID,
                "validation_receipts": receipts,
                "capabilities": capabilities,
                "avatar_observation": avatar,
                "diagnostics": diagnostics,
                "physical_source_binding": physical["unit_record"]["binding"],
                "candidate_scope": "sealed_editable_candidate_then_independent_finalizer",
            },
            session,
        )

    return observe


def build_production_routes(bridge, *, installed_bundle):
    from marvd_mcp.generated_phase_factory import build_generated_phase_factory
    from marvd_mcp.geometry.outline_observer import OutlinePatternObserver
    from marvd_mcp.geometry.seam_inventory import SeamInventoryObserver
    from marvd_mcp.installed_measurement_provider import build_measurement_factory

    bundle = installed_bundle
    require(
        type(bundle.PRODUCTION_ROUTES) is dict and bundle.PRODUCTION_ROUTES,
        "INSTALLED_PRODUCTION_ROUTE_DECLARATIONS_REQUIRED",
    )
    result = {}
    for profile_id, definition in bundle.PRODUCTION_ROUTES.items():
        recipe_id = definition["recipe_profile_id"]
        recipe = bridge.domain_profiles.get("recipe", {}).get(recipe_id)
        require(
            type(recipe) is dict and digest(recipe) == bundle.PROFILE_DIGESTS["recipe"][recipe_id],
            "PRODUCTION_RECIPE_PROFILE_NOT_PAIRED",
        )
        require(recipe_id in bridge.sewing_contracts, "PRODUCTION_SEWING_CONTRACT_NOT_INSTALLED")
        # Existing geometric parser reads straight native paths. Explicit cubic
        # approximation is supported by existing compile_pattern; the approved
        # recipe tolerance is part of PROFILE_DIGESTS and is never silently set.
        observer = bundle.GEOMETRY_OBSERVER_SETTINGS[recipe_id]
        bridge.observation_adapters[recipe["pattern_observer"]] = OutlinePatternObserver(
            tolerance_mm=observer["tolerance_mm"], max_edges=observer["max_edges"]
        )
        bridge.observation_adapters[recipe["seam_observer"]] = SeamInventoryObserver(
            tolerance_mm=observer["tolerance_mm"],
            max_seams=observer["max_seams"],
            output_subdirectory=observer["output_subdirectory"],
        )
        result[profile_id] = InstalledNativeGarmentRoute(
            profile_id=profile_id,
            recipe_profile_id=recipe_id,
            capability_ids=tuple(definition["capability_ids"]),
            phase_ids=PHASES,
            output_profile_ids=tuple(definition["output_profile_ids"]),
            quality_profile_ids=tuple(definition["quality_profile_ids"]),
            environment_observer=_environment_observer(bridge, bundle),
            phase_factory=build_generated_phase_factory(bundle),
            measurement_factory=build_measurement_factory(bridge, bundle),
        )
    return result
