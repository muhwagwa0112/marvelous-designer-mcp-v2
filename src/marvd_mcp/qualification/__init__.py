"""Evidence provenance, dependency-based applicability and promotion paths (R4)."""

from .applicability import (
                            ApplicabilityRecord,
                            SupersessionError,
                            evaluate_applicability,
                            promotion_plan,
                            supersede,
)
from .dependencies import (
                            CaseDependency,
                            capability_groups,
                            closure_digest,
                            impacted,
                            load_legacy_catalog,
                            metadata_fields,
)
from .gates import (
                            HOST_LAYERS,
                            OFFLINE_LAYERS,
                            SATISFIED_VERDICTS,
                            VERDICTS,
                            CaseVerdict,
                            GateReport,
                            evaluate_gate,
)
from .profiles import aggregate_gate, capability_group_for_level

__all__ = ["ApplicabilityRecord", "SupersessionError", "evaluate_applicability",
           "promotion_plan", "supersede", "CaseDependency", "capability_groups",
           "closure_digest", "impacted", "load_legacy_catalog", "metadata_fields",
           "aggregate_gate", "capability_group_for_level", "HOST_LAYERS", "OFFLINE_LAYERS",
           "SATISFIED_VERDICTS", "VERDICTS", "CaseVerdict", "GateReport", "evaluate_gate"]
