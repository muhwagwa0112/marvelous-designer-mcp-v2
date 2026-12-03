"""Unified MD 2026.1.263.59265 binding union across all WP-2..WP-9 domain packs.

Composes every domain binding table verbatim against an observed runtime manifest,
preserving canonical ``contract_sha256`` digests and reporting exact module coverage.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from typing import Any

from .avatar_arrange_bindings import avatar_arrange_bindings
from .hardware_bindings import hardware_bindings
from .material_ops_bindings import material_ops_bindings
from .pattern_ops_bindings import pattern_ops_bindings
from .physics_bindings import physics_bindings
from .sewing_ops_bindings import sewing_ops_bindings
from .shared.codec import digest
from .uv_mesh_bindings import uv_mesh_bindings
from .visual_bindings import visual_bindings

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
