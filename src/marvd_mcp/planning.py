"""Deterministic, read-only edit planning from an explicitly supplied snapshot.

No Windows, MD, or MCP imports. This module never calls a native API or claims
that an input snapshot was collected from a live application.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path, PureWindowsPath
from typing import Any

API_SOURCE = "https://developer.marvelousdesigner.com/list.html"
ASSIGN_OPTIONS = {"current_colorway": 1, "all_unlinked": 2, "all_linked": 3}


def _canonical(value: Any) -> bytes:
    return json.dumps(
        value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")


def _index(value: Any) -> int:
    if type(value) is not int or value < 0:
        raise ValueError("Runtime indices must be nonnegative integers, not booleans")
    return value


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        raise ValueError(f"{label} must be a nonempty string without NUL")
    return value


def _rows(rows: Any, label: str) -> dict[str, dict[str, Any]]:
    if not isinstance(rows, list) or len(rows) > 10000:
        raise ValueError(f"{label} must be a list with at most 10000 rows")
    result, indices = {}, set()
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError(f"Invalid {label} row")
        ref = _text(row.get("ref"), f"{label} ref")
        index = _index(row.get("index"))
        if ref in result or index in indices:
            raise ValueError(f"Duplicate {label} ref or runtime index")
        result[ref] = row
        indices.add(index)
    return result


def _output_path(value: Any) -> str:
    text = _text(value, "output_path")
    path = PureWindowsPath(text)
    if not path.is_absolute() or not path.drive or text.startswith(("\\\\", "//")):
        raise ValueError(
            "Use an absolute drive-letter Windows output path; UNC/device paths unsupported"
        )
    if ".." in re.split(r"[\\/]", text) or path.suffix.lower() != ".zprj":
        raise ValueError("Output must be a .zprj path without parent traversal")
    reserved = {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
    for part in path.parts[1:]:
        if (
            any(c in '<>:"|?*' or ord(c) < 32 for c in part)
            or part.endswith((" ", "."))
            or part.split(".")[0].upper() in reserved
        ):
            raise ValueError("Invalid or reserved Windows output path component")
    return str(path)


def compile_edit_plan(
    snapshot: dict[str, Any], edits: list[dict[str, Any]], *, output_path: str | None = None
) -> dict[str, Any]:
    """Compile rename/fabric/save calls, not an executable or approved transaction."""
    if not isinstance(snapshot, dict) or not isinstance(edits, list) or len(edits) > 256:
        raise ValueError("Expected a snapshot object and at most 256 edits")
    _canonical({"snapshot": snapshot, "edits": edits})
    document_id = _text(snapshot.get("document_id"), "document_id")
    patterns = _rows(snapshot.get("patterns"), "patterns")
    fabrics = _rows(snapshot.get("fabrics", []), "fabrics")
    steps, required, seen = [], set(), set()

    def call(module: str, function: str, args: list[Any]) -> dict[str, Any]:
        required.add(f"api.{module}.{function}")
        return {"module": module, "function": function, "args": args, "kwargs": {}}

    for edit in edits:
        if not isinstance(edit, dict):
            raise ValueError("Each edit must be an object")
        kind, ref = edit.get("kind"), edit.get("pattern_ref")
        if not isinstance(ref, str) or ref not in patterns:
            raise ValueError("Pattern ref missing or not present in the supplied snapshot")
        if kind not in {"rename", "assign_fabric"} or (kind, ref) in seen:
            raise ValueError("Unsupported or duplicate edit for one pattern field")
        seen.add((kind, ref))
        row = patterns[ref]
        index = _index(row["index"])
        step: dict[str, Any] = {
            "pattern_ref": ref,
            "observed_index": index,
            "precondition": {"document_id": document_id, "target_snapshot": dict(row)},
        }
        if kind == "rename":
            if set(edit) != {"kind", "pattern_ref", "name"}:
                raise ValueError("Rename requires exactly kind, pattern_ref, name")
            name = _text(edit.get("name"), "name")
            _text(row.get("name"), "observed pattern name")
            step["call"] = call("pattern_api", "SetPatternPieceName", [index, name])
            step["postcondition"] = {
                "rule": "readback_equal",
                "expected": name,
                "call": call("pattern_api", "GetPatternPieceName", [index]),
            }
        else:
            if set(edit) != {"kind", "pattern_ref", "fabric_ref", "scope"}:
                raise ValueError("Fabric edit requires kind, pattern_ref, fabric_ref, scope")
            fabric_ref, scope = edit.get("fabric_ref"), edit.get("scope")
            if not isinstance(fabric_ref, str) or fabric_ref not in fabrics:
                raise ValueError("Fabric ref not present in the supplied snapshot")
            if not isinstance(scope, str) or scope not in ASSIGN_OPTIONS:
                raise ValueError("Specify current_colorway, all_unlinked, or all_linked")
            fabric_index = _index(fabrics[fabric_ref]["index"])
            step["call"] = call(
                "fabric_api", "AssignFabricToPattern", [fabric_index, index, ASSIGN_OPTIONS[scope]]
            )
            step["return_rule"] = "boolean_true"
            step["precondition"]["fabric_snapshot"] = dict(fabrics[fabric_ref])
            step["postcondition"] = {
                "rule": "readback_equal",
                "expected": fabric_index,
                "call": call("fabric_api", "GetFabricIndexForPattern", [index]),
                "scope": "current_colorway_only",
                "additional_check": "each_affected_colorway"
                if scope != "current_colorway"
                else None,
            }
        steps.append(step)
    if output_path is not None:
        path = _output_path(output_path)
        steps.append(
            {
                "call": call("export_api", "ExportZPrjW", [path, False]),
                "precondition": {"host_path_policy": "required", "overwrite": "explicit_approval"},
                "postcondition": {"rule": "matching_nonempty_artifact", "expected_path": path},
            }
        )
    advertised = snapshot.get("runtime_functions")
    if advertised is not None and (
        not isinstance(advertised, list) or any(not isinstance(x, str) for x in advertised)
    ):
        raise ValueError("runtime_functions must be a list of capability IDs")
    missing = sorted(required - set(advertised)) if advertised is not None else []
    plan = {
        "schema_version": 1,
        "kind": "offline_edit_plan",
        "executable": False,
        "evidence_origin": "supplied_snapshot",
        "document_id": document_id,
        "snapshot_sha256": hashlib.sha256(_canonical(snapshot)).hexdigest(),
        "steps": steps,
        "required_capabilities": sorted(required),
        "blockers": (
            ["runtime_unprobed"]
            if advertised is None
            else [f"runtime_missing:{x}" for x in missing]
        ),
        "required_host_checks": [
            "runtime_signature_binding",
            "document_and_target_identity",
            "instance_ownership",
            "verified_checkpoint_before_mutation",
            "path_and_overwrite_policy",
            "requested_postconditions",
        ],
        "source": API_SOURCE,
    }
    plan["plan_sha256"] = hashlib.sha256(_canonical(plan)).hexdigest()
    return plan


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Compile a read-only MD edit plan; never executes MD"
    )
    parser.add_argument(
        "input", type=Path, help="JSON object with snapshot, edits, optional output_path"
    )
    args = parser.parse_args()
    try:
        value = json.loads(args.input.read_text(encoding="utf-8"))
        plan = compile_edit_plan(**value)
    except (OSError, TypeError, ValueError) as error:
        parser.exit(2, f"Plan rejected: {error}\n")
    print(json.dumps(plan, ensure_ascii=False, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
