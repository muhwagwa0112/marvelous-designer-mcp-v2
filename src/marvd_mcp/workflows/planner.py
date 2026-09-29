from __future__ import annotations

from copy import deepcopy
from typing import Any

from ..planning import _output_path, _text
from ..scene.snapshots import resolve_ref, snapshot_hash
from ..shared.codec import digest


def compile_edit_plan_v2(
    snapshot: dict[str, Any],
    edits: list[dict[str, Any]],
    *,
    output_path: str | None = None,
    dimension_observations=None,
) -> dict[str, Any]:
    if not isinstance(edits, list) or not 1 <= len(edits) <= 256:
        raise ValueError("Provide between 1 and 256 edits")
    steps, blockers, seen = [], [], set()
    for edit in edits:
        if not isinstance(edit, dict):
            raise ValueError("Edit must be an intent object")
        kind = edit.get("kind")
        expected_keys = (
            {"kind", "pattern_ref", "name"}
            if kind == "rename"
            else {"kind", "pattern_ref", "width_mm", "height_mm"}
            if kind == "resize"
            else {"kind", "pattern_ref", "fabric_ref", "scope"}
        )
        if kind not in {"rename", "assign_fabric", "resize"} or set(edit) != expected_keys:
            raise ValueError("Unsupported edit intent or executable fields supplied")
        ref = edit["pattern_ref"]
        row = resolve_ref(snapshot, ref)
        if (kind, ref) in seen:
            raise ValueError("Duplicate edit of the same field")
        seen.add((kind, ref))
        if kind == 'resize':
            from ..dimension_plan import compile_moves, dimensions

            dimensions(edit)
            observed = (dimension_observations or {}).get(ref)
            if observed is None:
                blockers.append('DIMENSION_OBSERVATION_REQUIRED:' + ref)
                continue
            if observed.get('unit') != 'mm' or observed.get('snapshot_sha256') != snapshot_hash(
                snapshot
            ):
                raise ValueError('DIMENSION_OBSERVATION_STALE')
            for move in compile_moves(observed['points'], edit):
                steps.append(
                    {
                        'id': f'step-{len(steps) + 1}',
                        'depends_on': [steps[-1]['id']] if steps else [],
                        'read_set': [
                            f'patterns/{ref}/' + field
                            for field in ('name', 'fabric_index', 'information', 'area')
                        ],
                        'write_set': [
                            f'patterns/{ref}/' + field
                            for field in ('geometry', 'information', 'area')
                        ],
                        'expected_before': {
                            field: row.get(field)
                            for field in ('name', 'fabric_index', 'information', 'area')
                        },
                        'before_points': move['before_points'],
                        'action': {
                            'kind': 'move_dimension_point',
                            'pattern_ref': ref,
                            'point_index': move['point_index'],
                            'position_mm': move['position_mm'],
                        },
                        'postconditions': {'dimension_points': move['after_points']},
                    }
                )
            continue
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
        steps.append(
            {
                "id": f"step-{len(steps) + 1}",
                "depends_on": [steps[-1]["id"]] if steps else [],
                "read_set": [f"patterns/{ref}/name", f"patterns/{ref}/{field}"],
                "write_set": [f"patterns/{ref}/{field}"],
                "expected_before": {"name": row.get("name"), field: row.get(field)},
                "action": deepcopy(edit),
                "postconditions": {field: expected},
            }
        )
        if kind == "assign_fabric":
            steps[-1]["read_set"].extend(
                [f"fabrics/{edit['fabric_ref']}/name", f"fabrics/{edit['fabric_ref']}/index"]
            )
    if output_path is not None:
        output_path = _output_path(output_path)
    plan = {
        "schema_version": 2,
        "kind": "plan_intent",
        "executable": False,
        "document_id": snapshot["document_id"],
        "snapshot_sha256": snapshot_hash(snapshot),
        "steps": steps,
        "output_path": output_path,
        "blockers": sorted(set(blockers)),
    }
    if dimension_observations:
        plan['dimension_observations'] = deepcopy(dimension_observations)
    plan["plan_sha256"] = digest(plan)
    return plan


def advance_expected_state(
    snapshot: dict[str, Any], step: dict[str, Any], observation: dict[str, Any]
) -> dict[str, Any]:
    """Only matching readback advances state; a projected effect never does."""
    if step['action']['kind'] == 'move_dimension_point':
        from ..dimension_plan import points_match
        from ..scene.snapshots import BLOB_FIELDS, PATTERN_FIELDS

        if not points_match(
            observation.get('dimension_points'), step['postconditions']['dimension_points']
        ):
            raise ValueError('POSTCONDITION_FAILED')
        result = deepcopy(snapshot)
        target = next(
            row for row in result['patterns'] if row['ref'] == step['action']['pattern_ref']
        )
        if any(
            observation.get(k) != target.get(k) for k in ('ref', 'index', 'name', 'fabric_index')
        ):
            raise ValueError('DIMENSION_TARGET_CHANGED')
        for field in (*PATTERN_FIELDS, *BLOB_FIELDS, 'area'):
            if field in observation:
                target[field] = deepcopy(observation[field])
            else:
                target.pop(field, None)
        return result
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
            target.setdefault("field_errors", {})["information"] = deepcopy(
                observation["field_errors"]["information"]
            )
        else:
            target.setdefault("field_errors", {}).pop("information", None)
    return result
