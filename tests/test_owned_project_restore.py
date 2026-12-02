"""Semantic roundtrip comparison only; no installed full-scene qualification."""

from copy import deepcopy

import pytest

from marvd_mcp.garment_execution_scope import REQUIRED_OWNED_STATES
from marvd_mcp.owned_project_restore import compare_roundtrip
from marvd_mcp.reimport_preservation import PreservationUnavailable


def test_roundtrip_compares_semantics_positions_and_fresh_order_provenance():
    receipt = {"source": "independent synthetic comparison input"}
    before = {
        "states": {
            name: {"state": "verified_absent", "source_receipts": [receipt]}
            for name in REQUIRED_OWNED_STATES
        },
        "panels": [
            {
                "semantic_id": "front",
                "name": "Front",
                "source_signature": "observed-outline",
                "native_index": 3,
            }
        ],
        "internals": [],
        "fabrics": [],
    }
    before["states"]["current_3d"] = {
        "state": "present",
        "source_receipts": [receipt],
        "value": {
            "unit": "mm",
            "axes": "qualified-source-frame",
            "panels": {
                "front": {
                    "vertices_mm": [[0.0, 0.0, 1.0], [10.0, 0.0, 1.0], [0.0, 10.0, 1.0]],
                    "faces": [[0, 1, 2]],
                    "source_vertex_order_evidence": {
                        "contract": "owned_project_vertex_order_v1",
                        "semantic_sha256": "a" * 64,
                        "source_receipts": [{"readback": "before"}],
                    },
                }
            },
        },
    }
    before["internals"] = [
        {
            "semantic_id": "front-dart",
            "panel_id": "front",
            "name": "Dart",
            "source_signature": "observed-internal-geometry",
            "native_index": 2,
        }
    ]
    after = deepcopy(before)
    after["panels"][0]["native_index"] = 0
    after["internals"][0]["native_index"] = 0
    mesh = after["states"]["current_3d"]["value"]["panels"]["front"]
    mesh["source_vertex_order_evidence"]["source_receipts"] = [{"readback": "after"}]
    mesh["vertices_mm"][0][2] += 0.001
    assert compare_roundtrip(before, after, {"position_tolerance_mm": 0.01}) == {
        "panels": {"front": 0},
        "internals": {"front-dart": {"pattern_index": 0, "internal_index": 0}},
        "fabrics": {},
    }
    for kind, reason in (
        ("position", "ROUNDTRIP_MISMATCH"),
        ("order", "CORRESPONDENCE_UNVERIFIED"),
        ("missing", "IDENTITY_UNVERIFIED"),
        ("unobserved", "STATE_CHANGED"),
    ):
        changed = deepcopy(after)
        current = changed["states"]["current_3d"]["value"]["panels"]
        if kind == "position":
            current["front"]["vertices_mm"][0][2] += 1
        elif kind == "order":
            current["front"]["source_vertex_order_evidence"]["semantic_sha256"] = "b" * 64
        elif kind == "missing":
            current.clear()
        else:
            changed["states"]["textures"] = {"state": "unobserved"}
        with pytest.raises(PreservationUnavailable, match=reason):
            compare_roundtrip(before, changed, {"position_tolerance_mm": 0.01})
