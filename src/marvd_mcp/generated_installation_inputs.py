"""Merge measured generated profiles into the existing installer.

The existing native binding compiler and installer still own permissions and
source-pair installation. This module cannot add a binding or qualify a source.
No MD process, consumer, network request or test is started here.
"""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path

from marvd_mcp.contracts import runtime_fingerprint
from marvd_mcp.garment_specs import GarmentOutputProfile
from marvd_mcp.shared.codec import canonical_bytes, digest

CONTRACT = "generated_installation_inputs_v1"
DOMAINS = frozenset({"recipe", "export", "garment", "generated_finalizer"})
FIELDS = frozenset(
    {"contract", "runtime_fingerprint", "bundle_id", "domain_profiles", "replacements"}
)


def build_generated_profile_inputs(
    runtime, installed_bundle, domain_profiles, *, replacements=None
):
    """Package actual already-produced profile data; never fill missing values.

    replacements maps 'domain/profile_id' to the exact prior profile digest. Omit
    it for new IDs. It is collision protection, not an additional approval token.
    The caller uses the existing install authorization when applying this data.
    """
    value = {
        "contract": CONTRACT,
        "runtime_fingerprint": runtime_fingerprint(runtime),
        "bundle_id": installed_bundle.BUNDLE_ID,
        "domain_profiles": deepcopy(domain_profiles),
        "replacements": deepcopy(replacements or {}),
    }
    canonical_bytes(value)
    return value


def merge_generated_profile_inputs(runtime, native_bindings, profiles, inputs, *, output_roots):
    """Return an installed profile mapping, or all locally resolvable errors.

    Only fields actually consumed by the existing generated route are checked.
    Runtime physical/semantic qualification remains in the existing sources. The
    result is not a generated job approval or a garment quality verdict.
    """
    from marvd_mcp.installed_generated_bundle import GENERATED_BUNDLE as bundle

    errors = []

    def problem(path, reason, **details):
        errors.append({"path": path, "reason_code": reason, **details})

    if type(inputs) is not dict or set(inputs) != FIELDS:
        raise ValueError("GENERATED_INSTALLATION_INPUT_FIELDS_REQUIRED")
    if inputs["contract"] != CONTRACT:
        problem("contract", "GENERATED_INSTALLATION_CONTRACT_CHANGED")
    if inputs["runtime_fingerprint"] != runtime_fingerprint(runtime):
        problem("runtime_fingerprint", "GENERATED_INSTALLATION_RUNTIME_CHANGED")
    if inputs["bundle_id"] != bundle.BUNDLE_ID:
        problem("bundle_id", "GENERATED_INSTALLATION_BUNDLE_CHANGED")
    supplied, replacements = inputs["domain_profiles"], inputs["replacements"]
    if type(supplied) is not dict or not supplied or set(supplied) - DOMAINS:
        problem("domain_profiles", "GENERATED_PROFILE_DOMAIN_INVALID")
        supplied = {}
    if type(replacements) is not dict:
        problem("replacements", "GENERATED_PROFILE_REPLACEMENTS_INVALID")
        replacements = {}
    result, used_replacements = deepcopy(profiles), set()
    for domain, rows in supplied.items():
        if type(rows) is not dict:
            problem(domain, "GENERATED_PROFILE_MAP_REQUIRED")
            continue
        existing = result.setdefault(domain, {})
        if type(existing) is not dict:
            problem(domain, "INSTALLED_PROFILE_MAP_INVALID")
            continue
        expected = bundle.PROFILE_DIGESTS.get(domain, {})
        for name, row in rows.items():
            locator = domain + "/" + str(name)
            if type(name) is not str or not name or type(row) is not dict:
                problem(locator, "GENERATED_PROFILE_OBJECT_REQUIRED")
                continue
            checksum = digest(row)
            if expected.get(name) != checksum:
                problem(locator, "GENERATED_PROFILE_NOT_IN_INSTALLED_BUNDLE")
                continue
            if name in existing and digest(existing[name]) != checksum:
                if replacements.get(locator) != digest(existing[name]):
                    problem(
                        locator,
                        "GENERATED_PROFILE_EXISTING_VALUE_CHANGED",
                        current_sha256=digest(existing[name]),
                    )
                    continue
                used_replacements.add(locator)
            existing[name] = deepcopy(row)
    for extra in set(replacements) - used_replacements:
        problem("replacements/" + str(extra), "GENERATED_PROFILE_UNUSED_REPLACEMENT")
    roots = tuple(Path(p).resolve() for p in output_roots)
    for profile_id, route in bundle.PRODUCTION_ROUTES.items():
        locator = "generated_finalizer/" + profile_id
        recipe_id = route["recipe_profile_id"]
        recipe = result.get("recipe", {}).get(recipe_id)
        if recipe is None or digest(recipe) != bundle.PROFILE_DIGESTS.get("recipe", {}).get(
            recipe_id
        ):
            problem("recipe/" + recipe_id, "GENERATED_RECIPE_PROFILE_REQUIRED")
        missing_bindings = sorted(set(route["capability_ids"]) - set(native_bindings))
        if missing_bindings:
            problem(
                locator,
                "GENERATED_EXISTING_NATIVE_BINDINGS_REQUIRED",
                capabilities=missing_bindings,
            )
        row = result.get("generated_finalizer", {}).get(profile_id)
        if type(row) is not dict:
            problem(locator, "GENERATED_FINALIZER_PROFILE_REQUIRED")
            continue
        if (
            row.get("kind") != "generated_finalizer_v1"
            or row.get("source_id") != "generated_native_semantics_v1"
        ):
            problem(locator, "GENERATED_FINALIZER_SOURCE_SELECTION_CHANGED")
        try:
            output = GarmentOutputProfile.model_validate(row.get("output_profile"))
        except (TypeError, ValueError) as error:
            problem(
                locator + "/output_profile",
                "GENERATED_OUTPUT_PROFILE_INVALID",
                detail=str(error)[:600],
            )
            continue
        if output.id not in route["output_profile_ids"]:
            problem(locator + "/output_profile/id", "GENERATED_ROUTE_OUTPUT_PROFILE_MISMATCH")
        target = row.get("output_root")
        if (
            type(target) is not str
            or not Path(target).is_absolute()
            or not any(Path(target).resolve().is_relative_to(root) for root in roots)
        ):
            problem(locator + "/output_root", "GENERATED_INSTALLER_OUTPUT_ROOT_REQUIRED")
        formats = set(output.formats)
        if output.skinned and "obj" in formats:
            problem(locator + "/output_profile", "OBJ_CANNOT_DELIVER_REQUESTED_SKINNING")
        if output.retopology or output.skinned or "gltf" in formats:
            derived = row.get("derived_profiles")
            if type(derived) is not dict or set(derived) != formats:
                problem(locator + "/derived_profiles", "GENERATED_DERIVED_FORMAT_COVERAGE_REQUIRED")
        if output.require_consumer:
            consumers = row.get("consumers")
            if type(consumers) is not dict or set(consumers) != formats:
                problem(locator + "/consumers", "GENERATED_CONSUMER_FORMAT_COVERAGE_REQUIRED")
        observation = row.get("observation")
        if type(observation) is not dict:
            problem(locator + "/observation", "GENERATED_MEASURED_OUTPUT_INPUTS_REQUIRED")
        else:
            observed_formats = observation.get("formats")
            if type(observed_formats) is not dict or not formats <= set(observed_formats):
                problem(locator + "/observation/formats", "GENERATED_IMPORT_FORMAT_INPUTS_REQUIRED")
            for key in (
                "blender",
                "silhouette_views",
                "max_geometry_work",
                "max_vertices",
                "material_decoding",
                "approved_source_roots",
            ):
                if key not in observation:
                    problem(locator + "/observation/" + key, "GENERATED_MEASURED_FIELD_REQUIRED")
    if errors:
        raise ValueError(
            canonical_bytes(
                {"reason_code": "GENERATED_INSTALLATION_INPUTS_REQUIRED", "items": errors}
            ).decode("utf-8")
        )
    return result
