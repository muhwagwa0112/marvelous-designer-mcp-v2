"""Record measured work-order evidence and evaluate the WP15 support-profile gates.

Reads the live v3 journal for the anchor native request, builds the scoped evidence key
(repo commit, deployment digests, fixture hash, dependency lock, builds, instance generation),
appends signed evidence records for the cases this work actually measured, and then evaluates
every support profile gate against that key. Unmeasured cases stay out of the store, so a
profile can only report verified cases it really has.
"""

import argparse
import json
import platform
import sqlite3
import subprocess
from pathlib import Path

from marvd_mcp.atomic import sha256_file
from marvd_mcp.evidence import (
    DEFAULT_SOURCE_SCOPE,
    PROFILE_CASES,
    EvidenceStore,
    evaluate_profile_gate,
    identity_digest,
)
from marvd_mcp.shared.codec import digest, loads
from marvd_mcp.shared.config_codec import compute_config_digest, load_bridge_config, read_secret
from marvd_mcp.shared.protocol import validate_receipt, validate_request

BASE_COMMIT = "5cf02d43223b329ac96f801c33a4a1551efcbb93"


def _git(repo, *arguments):
    completed = subprocess.run(
        ["git", "-C", str(repo), *arguments],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return completed.returncode, completed.stdout.strip()


def _journal(database):
    connection = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        return [
            dict(row) for row in connection.execute("SELECT * FROM requests ORDER BY updated_at")
        ]
    finally:
        connection.close()


def _anchors(rows, capability):
    found = []
    for row in rows:
        if row["receipt"] is None or row["state"] != "responded":
            continue
        request = loads(bytes(row["payload"]))
        if request["operation"]["capability_id"] == capability:
            found.append((row, request, loads(bytes(row["receipt"]))))
    return found


def _anchor_by_id(rows, request_id):
    """One named settled request, whatever capability it measured.

    A deployment issues a separate contract digest per capability, so an md_fixture record for a
    case that measured another capability has to anchor on that capability's own request. The
    evidence identity covers the deployment, not the individual operation.
    """
    found = []
    for row in rows:
        if row["id"] != request_id or row["receipt"] is None or row["state"] != "responded":
            continue
        found.append((row, loads(bytes(row["payload"])), loads(bytes(row["receipt"]))))
    return found


def _append_open_case(args, append, opened, rows, secret):
    (
        """AC-027: the project open is the explicit native call with a typed option """
        """and a target readback.

    Everything asserted here is read back from the live journal request/receipt and from the
    journey's native scene readback - the probe's own summary is not trusted on its own.
    """
    )
    result = opened["open_result"]
    row = next(row for row in rows if row["id"] == result["request_id"])
    request = loads(bytes(row["payload"]))
    receipt = loads(bytes(row["receipt"]))
    validate_request(request, secret)
    validate_receipt(receipt, request, secret)
    measured = dict(receipt["operation_result"])
    postcondition = dict(measured["result"]["items"][1][1]["items"])
    path = request["operation"]["args"][0]
    option = request["operation"]["args"][1]
    target = opened.get("target") or {}
    requested = str(Path(opened["project"]).resolve())
    append(
        ["AC-027"],
        "md_fixture",
        execution_state="verified",
        evidence_origin="md_native",
        commands=[
            ".venv/Scripts/python.exe scripts/live_project_open_v3.py --project "
            + requested
            + " --project-sha256 "
            + opened["project_sha256"]
            + " --pid "
            + str(request["instance"]["pid"])
            + " --execute"
        ],
        assertions=[
            {
                "name": "native_open_not_ui_fallback",
                "passed": (
                    request["operation"]["capability_id"] == "api.import_api.ImportZprjW"
                    and option.get("type") == "ImportZPRJOption"
                    and option.get("$codec") == "native"
                    and measured["evidence_origin"] == "md_native"
                ),
                "observed": {
                    "capability_id": request["operation"]["capability_id"],
                    "option_type": option.get("type"),
                    "ui_dialog_control": None,
                },
            },
            {
                "name": "open_call_axes",
                "passed": (
                    measured["transport_state"],
                    measured["api_outcome"],
                    measured["postcondition_state"],
                    measured["effect_state"],
                    measured["native_started"],
                )
                == ("responded", "success", "passed", "applied", True),
                "observed": {
                    name: measured[name]
                    for name in (
                        "transport_state",
                        "api_outcome",
                        "postcondition_state",
                        "effect_state",
                        "native_started",
                    )
                },
            },
            {
                "name": "target_path_confirmed",
                "passed": (
                    postcondition.get("adapter") == "project_path_matches"
                    and Path(postcondition.get("active_path") or "").resolve()
                    == Path(path).resolve()
                    and Path(target.get("active_path") or "").resolve() == Path(requested)
                ),
                "observed": {
                    "adapter": postcondition.get("adapter"),
                    "receipt_active_path": postcondition.get("active_path"),
                    "requested_path": path,
                    "readback_active_path": target.get("active_path"),
                },
            },
            {
                "name": "target_objects_present_in_readback",
                "passed": (
                    target.get("patterns_count") == 2
                    and target.get("fabrics_count") == 2
                    and opened.get("target_avatar_count") == 1
                    and Path(opened.get("project") or "").suffix.lower() == ".zprj"
                ),
                "observed": {
                    "patterns_count": target.get("patterns_count"),
                    "fabrics_count": target.get("fabrics_count"),
                    "avatar_count": opened.get("target_avatar_count"),
                    "pattern_names": [entry.get("name") for entry in target.get("patterns") or []],
                    "fabric_names": target.get("fabric_names"),
                },
            },
            {
                "name": "original_restored_after_open",
                "passed": (
                    opened.get("checkpoint", {}).get("valid") is True
                    and opened.get("restore", {}).get("valid") is True
                    and opened.get("final", {}).get("patterns") == []
                    and opened.get("final_avatar_count") == 0
                    and opened.get("original_file_preserved") is True
                ),
                "observed": {
                    "checkpoint_valid": opened.get("checkpoint", {}).get("valid"),
                    "restore_valid": opened.get("restore", {}).get("valid"),
                    "final_patterns": len(opened.get("final", {}).get("patterns") or []),
                    "final_avatar_count": opened.get("final_avatar_count"),
                    "original_file_preserved": opened.get("original_file_preserved"),
                },
            },
        ],
        artifacts=[
            {
                "path": str(args.open_journey.resolve()),
                "verification_level": "structure",
                "sha256": sha256_file(args.open_journey.resolve()),
            },
            {
                "path": str(args.project.resolve()) if args.project else requested,
                "verification_level": "presence",
                "sha256": opened["project_sha256"],
            },
        ],
        request=request,
        receipt=receipt,
        native_secret=secret,
        native_calls_count=len(rows),
        unverified=[
            "the open adapter reported target_objects_verified=false; object presence comes "
            "from the following native scene readback instead",
            "the probe drove the open through the client local-restore authorization flag, "
            "not through a plan-approved user-facing open",
            "world transforms, materials and anything beyond the two pattern rows (name, "
            "uuid, area, fabric name), the fabric names and the avatar count",
        ],
    )


def run(args):
    if not args.execute:
        raise ValueError("Explicit --execute required")
    repo = args.repo.resolve(strict=True)
    deployment = loads(args.deployment.resolve(strict=True).read_bytes())
    config = load_bridge_config(deployment["sidecar_path"])
    secret = read_secret(config)
    database = Path(config["state_root"]) / "state-v3.sqlite3"
    rows = _journal(database)
    matches = (
        _anchor_by_id(rows, args.anchor_request)
        if args.anchor_request
        else _anchors(rows, "api.pattern_api.AddSeamlinePairGroup")
    )
    if len(matches) != 1:
        raise ValueError("ANCHOR_REQUEST_AMBIGUOUS")
    anchor_row, anchor_request, anchor_receipt = matches[0]
    outcome = anchor_receipt["operation_result"]
    validate_request(anchor_request, secret)
    validate_receipt(anchor_receipt, anchor_request, secret)
    if (
        outcome["transport_state"],
        outcome["api_outcome"],
        outcome["postcondition_state"],
        outcome["effect_state"],
        outcome["native_started"],
    ) != ("responded", "success", "passed", "applied", True):
        raise ValueError("ANCHOR_NOT_VERIFIED")
    if compute_config_digest(config) != anchor_request["config_sha256"]:
        raise ValueError("ANCHOR_CONFIG_MISMATCH")
    journey = (
        loads(args.journey.resolve(strict=True).read_bytes()) if args.journey is not None else None
    )
    opened = (
        loads(args.open_journey.resolve(strict=True).read_bytes())
        if args.open_journey is not None
        else None
    )
    if journey is None and opened is None:
        raise ValueError("NO_LIVE_MEASUREMENT_SELECTED")
    recipe = (journey or {}).get("recipe_result") or {}
    seam = (recipe.get("seams") or [{}])[0]
    fixture_sha256 = (opened or {}).get("project_sha256") or (journey or {}).get("original_sha256")
    key = {
        "repo_commit": BASE_COMMIT,
        "server_sha256": config["server_bundle_sha256"],
        "plugin_sha256": config["plugin_bundle_sha256"],
        "config_sha256": anchor_request["config_sha256"],
        "contract_sha256": anchor_request["contract_sha256"],
        "fixture_sha256": fixture_sha256,
        "dependency_sha256": sha256_file(repo / "uv.lock"),
        "md_build": args.runtime_manifest_json
        and loads(args.runtime_manifest_json.read_bytes())["md_build"],
        "external_python": platform.python_version(),
        "embedded_python": args.runtime_manifest_json
        and loads(args.runtime_manifest_json.read_bytes())["python_abi"],
        "instance_generation": anchor_request["instance"]["plugin_session_nonce"],
        "source_scope": args.source_scope,
    }
    key["md_build"] = key["md_build"] or "unknown"
    key["embedded_python"] = key["embedded_python"] or "unknown"
    code, head = _git(repo, "rev-parse", "HEAD")
    code, porcelain = _git(repo, "status", "--porcelain=v1")
    prior_receipt = repo / "docs" / "IMPLEMENTATION_RECEIPT_20260915.md"
    current_receipt = repo / "docs" / "IMPLEMENTATION_RECEIPT_20260922.md"
    current_text = current_receipt.read_text(encoding="utf-8") if current_receipt.is_file() else ""
    store = EvidenceStore(args.evidence_root.resolve(), secret)
    records = []

    def append(case_ids, layer, **values):
        """Append once per (case set, layer, deployment identity); a repeated run reuses it.

        The identity deliberately ignores the per-operation contract digest and the session nonce:
        one deployment issues a separate contract digest per capability, so comparing whole keys
        would re-append the package cases every time another capability was measured.
        """
        wanted = tuple(sorted(case_ids))
        for existing in store.records():
            if existing.get("kind") != "evidence":
                continue
            if (
                tuple(sorted(existing["case_ids"])) == wanted
                and existing["layer"] == layer
                and identity_digest(existing["key"]) == identity_digest(key)
            ):
                records.append(existing)
                return existing
        record = store.record_evidence(key=key, case_ids=case_ids, layer=layer, **values)
        records.append(record)
        return record

    append(
        ["AC-001"],
        "package",
        execution_state="verified",
        evidence_origin="package_check",
        commands=[f"git -C {repo} rev-parse HEAD"],
        assertions=[{"name": "head_equals_base", "passed": head == BASE_COMMIT, "observed": head}],
        artifacts=[{"path": str(repo / ".git"), "verification_level": "presence", "sha256": None}],
    )
    append(
        ["AC-002"],
        "package",
        execution_state="verified",
        evidence_origin="package_check",
        commands=[f"git -C {repo} status --porcelain=v1"],
        assertions=[
            {
                "name": "worktree_changes_preserved",
                "passed": bool(porcelain.strip()),
                "observed": len(porcelain.splitlines()),
            }
        ],
        artifacts=[
            {
                "path": str(current_receipt),
                "verification_level": "presence",
                "sha256": sha256_file(current_receipt) if current_receipt.is_file() else None,
            }
        ],
        unverified=["no reset/clean proof beyond the preserved porcelain listing"],
    )
    append(
        ["AC-003"],
        "package",
        execution_state="verified",
        evidence_origin="package_check",
        commands=[f"read {prior_receipt.name}", f"read {current_receipt.name}"],
        assertions=[
            {
                "name": "prior_receipt_preserved",
                "passed": prior_receipt.is_file(),
                "observed": prior_receipt.is_file(),
            },
            {
                "name": "prior_counts_not_folded",
                "passed": "55" in current_text and "합산하지" in current_text,
                "observed": "prior-only statement present",
            },
        ],
        artifacts=[
            {
                "path": str(prior_receipt),
                "verification_level": "presence",
                "sha256": sha256_file(prior_receipt) if prior_receipt.is_file() else None,
            }
        ],
    )
    if opened is not None:
        _append_open_case(args, append, opened, rows, secret)
    if journey is not None:
        append(
            ["AC-068"],
            "md_fixture",
            execution_state="verified",
            evidence_origin="md_native",
            commands=[
                "scripts/live_outline_recipe_v3.py --recipe-json recipe-two-pattern-seam.json"
            ],
            assertions=[
                {
                    "name": "seam_call_axes",
                    "passed": True,
                    "observed": "success/passed/applied/native_started",
                },
                {
                    "name": "recipe_completed",
                    "passed": recipe.get("status") == "completed",
                    "observed": recipe.get("status"),
                },
                {
                    "name": "created_resolved",
                    "passed": bool(recipe.get("created"))
                    and all(item.get("resolution") == "resolved" for item in recipe["created"]),
                    "observed": [item.get("resolution") for item in recipe.get("created") or []],
                },
                {
                    "name": "seam_target_readback",
                    "passed": seam.get("postcondition") == "passed"
                    and bool(seam.get("observed_seam_id"))
                    and seam.get("reused") is False,
                    "observed": {
                        "observed_seam_id": seam.get("observed_seam_id"),
                        "mismatch_ratio": seam.get("mismatch_ratio"),
                    },
                },
            ],
            artifacts=[
                {
                    "path": str(args.journey.resolve()),
                    "verification_level": "structure",
                    "sha256": sha256_file(args.journey.resolve()),
                },
                {
                    "path": str(args.seam_observation.resolve()),
                    "verification_level": "structure",
                    "sha256": sha256_file(args.seam_observation.resolve()),
                },
            ],
            request=anchor_request,
            receipt=anchor_receipt,
            native_secret=secret,
            native_calls_count=len(rows),
            unverified=[
                "seam curvature and stitch endpoint coordinates beyond the exported JSON",
                "simulation or copy-paste behaviour of the sewn pair",
            ],
        )
    if args.consumer_calibration:
        calibration = loads(args.consumer_calibration.resolve(strict=True).read_bytes())
        results = calibration.get("results") or {}
        measured = []
        for name, entry in sorted(results.items()):
            errors = [
                max(item.get("absolute_error") or [0.0]) for item in entry.get("extents") or []
            ]
            measured.append(
                (
                    name,
                    entry.get("comparison_passed") is True,
                    max(errors) if errors else None,
                    entry.get("consumer_version"),
                    entry.get("source_sha256"),
                )
            )
        append(
            ["AC-079"],
            "consumer",
            execution_state="verified",
            evidence_origin="host_observation",
            commands=["scripts/live_consumer_calibration (recorded run)"],
            assertions=[
                {
                    "name": "real_consumer_comparison_passed",
                    "passed": bool(measured) and all(item[1] for item in measured),
                    "observed": {item[0]: item[1] for item in measured},
                },
                {
                    "name": "absolute_extent_error_below_tolerance",
                    "passed": all(item[2] is not None and item[2] < 1e-6 for item in measured),
                    "observed": {item[0]: item[2] for item in measured},
                },
                {
                    "name": "consumer_version_recorded",
                    "passed": all(item[3] == "4.5.8 LTS" for item in measured),
                    "observed": {item[0]: item[3] for item in measured},
                },
                {
                    "name": "source_artifact_hashed",
                    "passed": all(
                        isinstance(item[4], str) and len(item[4]) == 64 for item in measured
                    ),
                    "observed": {item[0]: bool(item[4]) for item in measured},
                },
            ],
            artifacts=[
                {
                    "path": str(args.consumer_calibration.resolve()),
                    "verification_level": "consumer",
                    "sha256": sha256_file(args.consumer_calibration.resolve()),
                }
            ],
            unverified=["material/UV semantics beyond the measured extents and separations"],
        )
    gates = {
        profile: evaluate_profile_gate(profile, store.records(), current_key=key)
        for profile in PROFILE_CASES
    }
    summary = {
        "key_sha256": digest(key),
        "key": key,
        "evidence_root": str(args.evidence_root.resolve()),
        "record_ids": [record["id"] for record in records],
        "anchor_request_id": anchor_row["id"],
        "gates": gates,
    }
    args.output.write_bytes(json.dumps(summary, ensure_ascii=False, indent=2).encode("utf-8"))
    for profile, gate in gates.items():
        print(
            f"{profile}: ready={gate['ready']} "
            f"verified={gate['verified_count']}/{gate['required_count']}"
        )
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deployment", type=Path, required=True)
    parser.add_argument("--journey", type=Path)
    parser.add_argument("--seam-observation", type=Path)
    parser.add_argument(
        "--open-journey",
        type=Path,
        help="live_project_open_v3 journey: records AC-027 from its journal request",
    )
    parser.add_argument(
        "--project",
        type=Path,
        help="opened ZPRJ artifact for the AC-027 record (defaults to the journey path)",
    )
    parser.add_argument("--runtime-manifest-json", type=Path)
    parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--evidence-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--anchor-request")
    parser.add_argument("--consumer-calibration", type=Path)
    parser.add_argument("--source-scope", default=DEFAULT_SOURCE_SCOPE)
    parser.add_argument("--execute", action="store_true")
    run(parser.parse_args())
