"""Unified MD 2026.1.263.59265 binding union across all WP-2..WP-9 domain packs.

Composes every domain binding table verbatim against an observed runtime manifest,
preserving canonical ``contract_sha256`` digests and reporting exact module coverage.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Collection, Mapping
from pathlib import Path
from typing import Any

from .avatar_arrange_bindings import avatar_arrange_bindings
from .hardware_bindings import hardware_bindings
from .material_ops_bindings import material_ops_bindings
from .pattern_ops_bindings import pattern_ops_bindings
from .physics_bindings import physics_bindings
from .sewing_ops_bindings import sewing_ops_bindings
from .shared.build_qualification import source_contract
from .shared.codec import canonical_bytes, digest
from .uv_mesh_bindings import uv_mesh_bindings
from .visual_bindings import visual_bindings

MD263_BUILD = "2026.1.263.59265"
MD263_ABI = "cpython-311"

# Capabilities governed by strict baseline qualification / calibration gates in
# prepare_final_policy.py (including core_readonly, project_io, fixture_bindings,
# geometry_probe_bindings, geometry_schema_bindings, internal_shape_bindings,
# pattern_dimension_bindings, simulation_observation_bindings, mesh_inspection_bindings,
# arrangement_binding, export_calibration, avatar_import_profile, garment_import_probe,
# bounded_simulation_binding, sewing_bindings, animation_bindings, and
# advanced_primitive_profiles.FAMILIES). If a baseline gate refuses any of these
# capabilities, install_full_md263_domain_packs MUST NOT silently backfill an
# unqualified or downgraded copy from a domain pack.
BASELINE_GOVERNED_CAPABILITIES: frozenset[str] = frozenset(
    {
        # Simulation / project / calibrated I/O / motion-load / static-avatar gates
        "api.utility_api.SetSimulationQuality",
        "api.utility_api.Simulate",
        "api.import_api.ImportZprjW",
        "api.export_api.ExportZPrjW",
        "api.export_api.ExportOBJW",
        "api.export_api.ExportFBXW",
        "api.export_api.ExportUSDW",
        "api.export_api.ExportAlembicW",
        "api.import_api.ImportZpac",
        "api.import_api.ImportAvatar",
        "api.import_api.ImportFBXW",
        "api.import_api.ImportAlembic",
        "api.import_api.ImportOBJW",
        # Fixture / geometry / internal shape / pattern dimension / arrangement mutations
        "api.fabric_api.ExportZFabW",
        "api.fabric_api.ReplaceFabric",
        "api.fabric_api.SetFabricNameW",
        "api.pattern_api.CreatePatternWithPoints",
        "api.pattern_api.CreateInternalShapeWithPoints",
        "api.pattern_api.MovePatternPoint",
        "api.pattern_api.SetArrangement",
        # Advanced primitive families (graphic, trim, stitch)
        "api.import_api.ImportGraphicStyleFromImage",
        "api.import_api.ImportTrim",
        "api.pattern_api.AddSegmentTopstitch",
        "api.utility_api.AddGraphicStyleToPattern",
        "api.utility_api.AddGraphicStyleToPatternV2",
        "api.pattern_api.GetAllStitchProperty",
        "api.pattern_api.GetPatternAssignedTopstitchCount",
        "api.pattern_api.GetPatternAssignedTopstitchStyleIndex",
        "api.utility_api.GetGraphicStyleCount",
        "api.utility_api.GetGraphicStyleListWithIndex",
        "api.utility_api.GetGraphicStyleName",
        "api.utility_api.GetTotalGraphicItemQuantity",
        "api.utility_api.GetTopStitchCount",
        "api.utility_api.GetTopStitchIndex",
        "api.utility_api.GetTopStitchName",
        "api.utility_api.GetTrimStyleCount",
        "api.utility_api.GetTrimStyleIndex",
        "api.utility_api.GetTrimStyleListWithIndex",
        "api.utility_api.GetTrimStyleName",
        # Precondition-gated baseline read-only getters
        "api.export_api.GetAvatarCount",
        "api.fabric_api.GetFabricIndexForPattern",
        "api.pattern_api.GetArrangementList",
        "api.pattern_api.GetArrangementOfPattern",
        "api.pattern_api.GetLineLength",
        "api.pattern_api.GetLineLength.outline",
        "api.pattern_api.GetLineLength.internal",
        "api.pattern_api.GetMeshCountByType",
        "api.pattern_api.GetPatternCount",
        "api.pattern_api.GetPatternLineInfo",
        "api.pattern_api.GetPatternPieceName",
        "api.pattern_api.GetSeamlinePairGroupCount",
        "api.pattern_api.GetSeamlinePairGroupListInPattern",
        "api.utility_api.GetAvatarProperties",
        "api.utility_api.GetEndAnimationFrame",
        "api.utility_api.GetInternalShapeInformation",
        "api.utility_api.GetSimulationQuality",
        "api.utility_api.GetStartAnimationFrame",
    }
)

DOMAIN_BINDING_BUILDERS = (
    ("visual", visual_bindings),
    ("pattern_ops", pattern_ops_bindings),
    ("sewing_ops", sewing_ops_bindings),
    ("material_ops", material_ops_bindings),
    ("physics", physics_bindings),
    ("hardware_graphics", hardware_bindings),
    ("avatar_arrange", avatar_arrange_bindings),
    ("uv_mesh_io", uv_mesh_bindings),
)

MD263_OPERATIONAL_DOMAINS: tuple[str, ...] = tuple(
    domain for domain, _builder in DOMAIN_BINDING_BUILDERS
)


def default_domain_profile(domain: str, artifact_root: Path) -> dict[str, Any]:
    """Return the sealed default profile config for an operational MD .263 domain.

    All file-writing / staging / checkpoint paths are strictly contained under ``artifact_root``.
    """
    base = Path(artifact_root).resolve(strict=False)
    if domain == "visual":
        return {"output_root": str(base / "visual")}
    if domain == "material_ops":
        return {"staging_root": str(base / "materials")}
    if domain == "physics":
        return {"checkpoint_dir": str(base / "drape-ckpt")}
    if domain == "uv_mesh_io":
        return {"output_root": str(base / "uv-mesh-io")}
    if domain in {"pattern_ops", "sewing_ops", "hardware_graphics", "avatar_arrange"}:
        return {}
    raise ValueError(f"UNKNOWN_MD263_OPERATIONAL_DOMAIN:{domain}")


def install_full_md263_domain_packs(
    runtime: Mapping[str, Any],
    compiled: dict[str, dict[str, Any]],
    profiles: dict[str, dict[str, Any]],
    *,
    artifact_root: Path,
    profile_id: str = "final-candidate",
    strict_option_types: bool | None = None,
    reserved_capabilities: Collection[str] = BASELINE_GOVERNED_CAPABILITIES,
) -> dict[str, Any]:
    """Install all verbatim-verified MD 2026.1.263.59265 domain packs into deployment policy.

    - Gated strictly to ``md_build == "2026.1.263.59265"``, ``python_abi == "cpython-311"``,
      and an exact match against ``build_qualification.source_contract()``.
    - Never overwrites existing baseline/reviewed capabilities already present in ``compiled``
      and never backfills ``reserved_capabilities`` that failed baseline qualification gates.
    - Each domain pack is compiled independently; packs whose verbatim signatures are absent
      from partial synthetic manifests are cleanly skipped without inventing fake authority.
    - When ``strict_option_types`` is omitted, automatically enables strict option field checks
      whenever ``runtime`` carries the full ``option_types`` catalog (>= 20 entries) while
      remaining compatible with lightweight V4 runtime manifests that only probe the two
      base option constructors.
    """
    for domain in MD263_OPERATIONAL_DOMAINS:
        profiles.setdefault(domain, {})

    if runtime.get("md_build") != MD263_BUILD or runtime.get("python_abi") != MD263_ABI:
        return {
            "eligible": False,
            "reason": "RUNTIME_BUILD_NOT_MD263",
            "installed_domains": [],
            "skipped_domains": {},
            "skipped_baseline_reserved": [],
            "added_bindings": 0,
        }

    provided_source = runtime.get("build_source_contract")
    try:
        source_ok = provided_source is not None and canonical_bytes(
            provided_source
        ) == canonical_bytes(source_contract())
    except ValueError:
        source_ok = False
    if not source_ok:
        return {
            "eligible": False,
            "reason": "BUILD_SOURCE_IMPLEMENTATION_UNQUALIFIED",
            "installed_domains": [],
            "skipped_domains": {},
            "skipped_baseline_reserved": [],
            "added_bindings": 0,
        }

    rt = dict(runtime)
    use_strict = (
        strict_option_types
        if strict_option_types is not None
        else len(rt.get("option_types") or []) >= 20
    )
    reserved_set = frozenset(reserved_capabilities)
    installed_domains: list[str] = []
    skipped_domains: dict[str, str] = {}
    skipped_reserved: set[str] = set()
    added_bindings = 0

    for domain, builder in DOMAIN_BINDING_BUILDERS:
        try:
            pack = builder(rt, profile_id=profile_id, strict_option_types=use_strict)
        except ValueError as exc:
            skipped_domains[domain] = str(exc)
            continue
        for cap_id, record in pack.items():
            if cap_id in compiled:
                # Preserve existing reviewed baseline bindings without overwriting.
                continue
            if cap_id in reserved_set:
                # Never backfill a baseline-governed capability that failed baseline qualification.
                skipped_reserved.add(cap_id)
                continue
            normalized = {**record, "profile_id": profile_id}
            normalized["contract_sha256"] = digest(
                {k: v for k, v in normalized.items() if k != "contract_sha256"}
            )
            compiled[cap_id] = normalized
            added_bindings += 1
        profiles[domain]["default"] = default_domain_profile(domain, artifact_root)
        installed_domains.append(domain)

    return {
        "eligible": True,
        "strict_option_types": use_strict,
        "installed_domains": installed_domains,
        "skipped_domains": skipped_domains,
        "skipped_baseline_reserved": sorted(skipped_reserved),
        "added_bindings": added_bindings,
        "coverage": summarize_binding_coverage(compiled),
    }


def build_full_md263_bindings(
    runtime: Mapping[str, Any],
    *,
    profile_id: str = "md263_full",
    strict_option_types: bool = False,
) -> dict[str, dict[str, Any]]:
    """Build the unified verified MD .263 binding map across all 8 operational domains."""
    merged: dict[str, dict[str, Any]] = {}
    rt = dict(runtime)
    for _domain, builder in DOMAIN_BINDING_BUILDERS:
        domain_map = builder(rt, profile_id=profile_id, strict_option_types=strict_option_types)
        for cap_id, record in domain_map.items():
            if cap_id in merged:
                # Duplicate shared read/utility getters across packs must match signature.
                if merged[cap_id]["signature"] != record["signature"]:
                    raise ValueError(
                        f"BINDING_UNION_SIGNATURE_CONFLICT:{cap_id}:"
                        f"{merged[cap_id]['signature']}!={record['signature']}"
                    )
                continue
            normalized = {**record, "profile_id": profile_id}
            normalized["contract_sha256"] = digest(
                {k: v for k, v in normalized.items() if k != "contract_sha256"}
            )
            merged[cap_id] = normalized
    return merged


def summarize_binding_coverage(bindings: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    """Return exact counts of bound capabilities and unique (module, function) pairs."""
    by_module: Counter[str] = Counter()
    unique_apis: set[tuple[str, str]] = set()
    for record in bindings.values():
        mod = str(record.get("module") or "")
        fn = str(record.get("function") or "")
        if mod and fn:
            unique_apis.add((mod, fn))
    for mod, _fn in unique_apis:
        by_module[mod] += 1
    return {
        "total_binding_entries": len(bindings),
        "unique_sdk_functions": len(unique_apis),
        "by_module": dict(sorted(by_module.items())),
    }
