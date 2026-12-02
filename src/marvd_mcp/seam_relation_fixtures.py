"""finite requests for investigating current MD seam serialization.

These are fixture *intentions*. They are never an observed inventory, a unit
calibration, or authority to create/import/replace a document. This module does
not call the SDK. An independently approved disposable fixture producer must
resolve semantic edges against its actual native pattern binding and retain
the original mutation requests/returns before the capture module is invoked.
"""

from __future__ import annotations

from copy import deepcopy

_PANELS = [
    {
        "panel_id": "A",
        "requested_name": "seam-source-A",
        "coordinate_space": "fixture_native_unqualified",
        "points": [[0, 0], [120, 0], [120, 80], [0, 80]],
        "edge_ids": ["A0", "A1", "A2", "A3"],
    },
    {
        "panel_id": "B",
        "requested_name": "seam-source-B",
        "coordinate_space": "fixture_native_unqualified",
        "points": [[200, 0], [320, 0], [320, 80], [200, 80]],
        "edge_ids": ["B0", "B1", "B2", "B3"],
    },
]


def _end(panel, edge, interval=(0.0, 1.0), forward=True):
    return {
        "panel_id": panel,
        "path_kind": "outline",
        "edge_id": edge,
        "interval": list(interval),
        "forward": forward,
    }


def _case(case_id, a=None, b=None, *, partial=False, distinguishes):
    return {
        "case_id": case_id,
        "contract": "seam_source_fixture_request_v1",
        "claim_scope": "requested_fixture_only",
        "expected_pattern_count": 2,
        "panels": deepcopy(_PANELS),
        "requested_relations": [] if a is None else [{"a": a, "b": b}],
        "requested_api": None
        if a is None
        else ("AddSeamlinePairGroupPartial" if partial else "AddSeamlinePairGroup"),
        "success_return": None if a is None else (0 if partial else True),
        "return_is_group_id": False,
        "distinguishes": distinguishes,
    }


CASES = {
    "none": _case("none", distinguishes="empty relation inventory"),
    "whole_tt": _case(
        "whole_tt", _end("A", "A0"), _end("B", "B0"), distinguishes="reference whole-edge relation"
    ),
    "whole_tf": _case(
        "whole_tf",
        _end("A", "A0"),
        _end("B", "B0", forward=False),
        distinguishes="B traversal with unchanged count/membership",
    ),
    "whole_ft": _case(
        "whole_ft",
        _end("A", "A0", forward=False),
        _end("B", "B0"),
        distinguishes="A traversal with unchanged count/membership",
    ),
    "whole_ff": _case(
        "whole_ff",
        _end("A", "A0", forward=False),
        _end("B", "B0", forward=False),
        distinguishes="both traversal flags; any canonical equivalence must be documented",
    ),
    "other_edge": _case(
        "other_edge",
        _end("A", "A2"),
        _end("B", "B2"),
        distinguishes="different endpoints with unchanged count/membership",
    ),
    "partial_mid": _case(
        "partial_mid",
        _end("A", "A0", (0.2, 0.8)),
        _end("B", "B0", (0.2, 0.8), forward=False),
        partial=True,
        distinguishes="normalized subinterval versus complete edge",
    ),
    "partial_shift": _case(
        "partial_shift",
        _end("A", "A0", (0.1, 0.7)),
        _end("B", "B0", (0.1, 0.7), forward=False),
        partial=True,
        distinguishes="same interval length, different normalized endpoints",
    ),
}


def fixture_request(case_id: str) -> dict:
    """Return immutable-by-copy intent data; it never certifies the loaded scene."""
    if case_id not in CASES:
        raise ValueError("SEAM_SOURCE_UNKNOWN_FIXTURE")
    return deepcopy(CASES[case_id])


def mutation_arguments(case_id: str, *, actual_edge_addresses: dict) -> dict | None:
    """Compile documented outline overloads after a producer's real binding.

    ``actual_edge_addresses`` is data, NOT a grant. Each semantic edge maps to
    {pattern_index, segment_index}; the authorized producer must validate that
    mapping from its actual creation/getter receipts before submitting a call.
    This helper deliberately neither builds an execution grant nor submits it.
    """
    case = fixture_request(case_id)
    if not case["requested_relations"]:
        return None
    relation = case["requested_relations"][0]
    ends = []
    for side in ("a", "b"):
        end = relation[side]
        address = actual_edge_addresses.get(end["edge_id"])
        if (
            type(address) is not dict
            or set(address) != {"pattern_index", "segment_index"}
            or any(type(v) is not int or v < 0 for v in address.values())
        ):
            raise ValueError("SEAM_SOURCE_ACTUAL_OUTLINE_ADDRESS_REQUIRED")
        ends.append((address, end))
    (a, ae), (b, be) = ends
    if case["requested_api"] == "AddSeamlinePairGroupPartial":
        args = [
            a["pattern_index"],
            a["segment_index"],
            *ae["interval"],
            ae["forward"],
            b["pattern_index"],
            b["segment_index"],
            *be["interval"],
            be["forward"],
        ]
    else:
        args = [
            a["pattern_index"],
            a["segment_index"],
            b["pattern_index"],
            b["segment_index"],
            ae["forward"],
            be["forward"],
        ]
    return {
        "kind": "api",
        "module": "pattern_api",
        "function": case["requested_api"],
        "capability_id": "api.pattern_api." + case["requested_api"],
        "args": args,
        "kwargs": {},
        "workflow": None,
    }
