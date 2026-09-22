"""Evidence provenance, dependency-based applicability and promotion paths (R4)."""

from .applicability import (ApplicabilityRecord, SupersessionError, evaluate_applicability,
                            promotion_plan, supersede)
from .dependencies import (CaseDependency, capability_groups, closure_digest, impacted,
                           load_legacy_catalog, metadata_fields)
from .profiles import aggregate_gate, capability_group_for_level

__all__ = ["ApplicabilityRecord", "SupersessionError", "evaluate_applicability",
           "promotion_plan", "supersede", "CaseDependency", "capability_groups",
           "closure_digest", "impacted", "load_legacy_catalog", "metadata_fields",
           "aggregate_gate", "capability_group_for_level"]
