from __future__ import annotations

from copy import deepcopy
from typing import Any

from ..planning import _output_path, _text
from ..scene.snapshots import resolve_ref, snapshot_hash
from ..shared.codec import digest


def compile_edit_plan_v2(snapshot: dict[str, Any], edits: list[dict[str, Any]], *,
                         output_path: str | None = None) -> dict[str, Any]:
    if not isinstance(edits, list) or not 1 <= len(edits) <= 256:
        raise ValueError("Provide between 1 and 256 edits")
    steps, blockers, seen = [], [], set()
    for edit in edits:
        if not isinstance(edit, dict):
            raise ValueError("Edit must be an intent object")
        kind = edit.get("kind")
        expected_keys = ({"kind", "pattern_ref", "name"} if kind == "rename" else
                         {"kind", "pattern_ref", "fabric_ref", "scope"})
        if kind not in {"rename", "assign_fabric"} or set(edit) != expected_keys:
            raise ValueError("Unsupported edit intent or executable fields supplied")
        ref = edit["pattern_ref"]
        row = resolve_ref(snapshot, ref)
        if (kind, ref) in seen:
            raise ValueError("Duplicate edit of the same field")
        seen.add((kind, ref))
        field = "name" if kind == "rename" else "fabric_index"
        if row.get(field) is None or row.get("field_errors", {}).get(field):
            blockers.append(f"TARGET_FIELD_UNOBSERVED:{ref}:{field}")
        if kind == "rename":
            expected = _text(edit["name"], "name")
        else:
            fabric = resolve_ref(snapshot, edit["fabric_ref"], "fabrics")
            expected = fabric["index"]
            if edit["scope"] not in {"current_colorway", "all_linked", "all_unlinked"}:
                raise ValueError("Unknown colorway scope")
            if edit["scope"] != "current_colorway":
                blockers.append("COLORWAY_SCOPE_ADAPTER_REQUIRED")
        steps.append({"id": f"step-{len(steps)+1}",
                      "depends_on": [steps[-1]["id"]] if steps else [],
                      "read_set": [f"patterns/{ref}/name", f"patterns/{ref}/{field}"],
                      "write_set": [f"patterns/{ref}/{field}"],
                      "expected_before": {"name": row.get("name"), field: row.get(field)},
                      "action": deepcopy(edit),
                      "postconditions": {field: expected}})
        if kind == "assign_fabric":
            steps[-1]["read_set"].extend([f"fabrics/{edit['fabric_ref']}/name",
                                          f"fabrics/{edit['fabric_ref']}/index"])
    if output_path is not None:
        output_path = _output_path(output_path)
    plan = {"schema_version": 2, "kind": "plan_intent", "executable": False,
            "document_id": snapshot["document_id"], "snapshot_sha256": snapshot_hash(snapshot),
            "steps": steps, "output_path": output_path, "blockers": sorted(set(blockers))}
    plan["plan_sha256"] = digest(plan)
    return plan


def advance_expected_state(snapshot: dict[str, Any], step: dict[str, Any],
                            observation: dict[str, Any]) -> dict[str, Any]:
    """Only matching readback advances state; a projected effect never does."""
    if any(observation.get(field) != value for field, value in step["postconditions"].items()):
        raise ValueError("POSTCONDITION_FAILED")
    result = deepcopy(snapshot)
    target = next(row for row in result["patterns"] if row["ref"] == step["action"]["pattern_ref"])
    for field in step["postconditions"]:
        target[field] = observation[field]
        target.setdefault("field_errors", {}).pop(field, None)
    # Opaque native information may embed the changed name/material. Its next
    # guard must use actual readback, never the original pre-edit blob or a guess.
    if "information" in observation:
        target["information"] = deepcopy(observation["information"])
        if observation.get("field_errors", {}).get("information"):
            target.setdefault("field_errors", {})["information"] = deepcopy(observation["field_errors"]["information"])
        else:
            target.setdefault("field_errors", {}).pop("information", None)
    return result
