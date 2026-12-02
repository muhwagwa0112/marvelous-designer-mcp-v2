"""deterministic aggregate module for a reviewed paired installation.

This writes a fresh staging file only. Existing installer approval/source-pair
verification and fresh runtime activation remain the actual installation path.
"""

import hashlib
from pathlib import Path
from types import ModuleType

from marvd_mcp.qualified_phase_program import require
from marvd_mcp.shared.codec import canonical_bytes, digest, loads

HOST_FIELDS = frozenset(
    {
        "SIMULATION",
        "PRODUCTION_ROUTES",
        "PROFILE_DIGESTS",
        "GEOMETRY_OBSERVER_SETTINGS",
        "CAPABILITY_RECORDS",
        "AVATAR_PROFILES",
        "LANDMARK_TEMPLATES",
        "ARRANGEMENT_PROJECTION",
        "PHASE_DESCRIPTORS",
        "PHASE_PROGRAMS",
        "FEATURE_PROGRAM_IDS",
    }
)


def stage_generated_bundle(
    physical_module,
    host_data,
    *,
    expected_host_data_sha256,
    source_evidence,
    server_staging_directory,
):
    """Turn the reviewed DATA contract into the concrete imported bundle object.

    host_data contains finite records, paths, option maps and numeric settings;
    it contains no code names to import or callables. Its actual evidence must
    already be in the installation review, which binds this exact file hash.
    """
    require(
        type(physical_module) is ModuleType
        and physical_module.__name__ == "marvd_mcp.shared.installed_physical_calibration",
        "PAIRED_INSTALLED_PHYSICAL_MODULE_REQUIRED",
    )
    require(
        type(host_data) is dict
        and set(host_data) == HOST_FIELDS
        and digest(host_data) == expected_host_data_sha256
        and source_evidence,
        "AGGREGATE_INSTALLATION_DATA_CHANGED",
    )
    host_data = loads(canonical_bytes(host_data))
    source_evidence = loads(canonical_bytes(source_evidence))
    for name in (
        "BUILD_RECORDS",
        "MEASUREMENT_CONFIGS",
        "COORDINATES",
        "SOURCE_EVIDENCE",
        "BUNDLE_ID",
    ):
        require(hasattr(physical_module, name), "PHYSICAL_INSTALLATION_FIELD_REQUIRED:" + name)
    require(physical_module.BUILD_RECORDS, "PHYSICAL_BUILD_RECORDS_REQUIRED")
    require(set(host_data["PRODUCTION_ROUTES"]), "PRODUCTION_ROUTES_REQUIRED")
    for definition in host_data["PRODUCTION_ROUTES"].values():
        require(
            definition["capability_ids"]
            and definition["output_profile_ids"]
            and definition["quality_profile_ids"],
            "PRODUCTION_PROFILE_BINDINGS_REQUIRED",
        )
    for phase, by_kind in host_data["FEATURE_PROGRAM_IDS"].items():
        require(
            all(key in host_data["PHASE_PROGRAMS"] for key in by_kind.values()),
            "FEATURE_PROGRAM_REFERENCE_MISSING:" + phase,
        )
    payload = {
        "host_data": host_data,
        "physical_bundle_id": physical_module.BUNDLE_ID,
        "source_evidence": source_evidence,
    }
    identifier = digest(payload)
    source = (
        "# Generated from an exact reviewed paired-source installation.\n"
        "from types import SimpleNamespace\n"
        "from .shared import installed_physical_calibration as physical\n"
        f"if physical.BUNDLE_ID != {physical_module.BUNDLE_ID!r}:\n"
        "    raise ValueError('GENERATED_PHYSICAL_BUNDLE_CHANGED')\n"
        f"_HOST_DATA = {host_data!r}\n"
        "GENERATED_BUNDLE = SimpleNamespace(**_HOST_DATA,\n"
        f"    BUNDLE_ID={identifier!r},\n"
        "    BUILD_RECORDS=physical.BUILD_RECORDS,\n"
        "    MEASUREMENT_CONFIGS=physical.MEASUREMENT_CONFIGS,\n"
        "    COORDINATES=physical.COORDINATES,\n"
        "    SOURCE_EVIDENCE={'physical':physical.SOURCE_EVIDENCE,"
        f"'journey':{source_evidence!r}}})\n"
    )
    directory = Path(server_staging_directory).resolve()
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "installed_generated_bundle.py"
    payload_bytes = source.encode("utf-8")
    with path.open("xb") as stream:
        stream.write(payload_bytes)
    return {
        "state": "aggregate_source_staged",
        "path": str(path),
        "bundle_id": identifier,
        "source_sha256": hashlib.sha256(payload_bytes).hexdigest(),
        "runtime_registration_performed": False,
        "native_call_performed": False,
    }
