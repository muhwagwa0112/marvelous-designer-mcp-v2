"""Record the measured USD consumer acceptance case (AC-079) and re-evaluate the WP15 gates.

Anchors on the live ExportUSDW request of the deployment that produced the journey, so the
consumer record carries the same scoped key (repo commit, deployment digests, contract,
fixture hash, dependency lock, builds, instance generation) as the acceptance catalog
expects. Records made under another deployment or plugin session show up as stale for this
key instead of being folded in, which is what the per-key gate means.
"""

import argparse
import json
import platform
import sqlite3
from pathlib import Path

from marvd_mcp.atomic import sha256_file
from marvd_mcp.evidence import PROFILE_CASES, EvidenceStore, evaluate_profile_gate
from marvd_mcp.shared.codec import digest, loads
from marvd_mcp.shared.config_codec import compute_config_digest, load_bridge_config, read_secret
from marvd_mcp.shared.protocol import validate_receipt, validate_request

BASE_COMMIT = "5cf02d43223b329ac96f801c33a4a1551efcbb93"
MAX_EXTENT_ERROR_M = 1e-6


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


def run(args):
    if not args.execute:
        raise ValueError("Explicit --execute required")
    repo = args.repo.resolve(strict=True)
    deployment = loads(args.deployment.resolve(strict=True).read_bytes())
    config = load_bridge_config(deployment["sidecar_path"])
    secret = read_secret(config)
    database = Path(config["state_root"]) / "state-v3.sqlite3"
    matches = _anchors(_journal(database), "api.export_api.ExportUSDW")
    if args.anchor_request:
        matches = [item for item in matches if item[0]["id"] == args.anchor_request]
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
    journey = loads(args.journey.resolve(strict=True).read_bytes())
    export = (journey.get("exports") or [{}])[0].get("export") or {}
    verification = export.get("verification") or {}
    consumer = verification.get("consumer") or {}
    measurements = consumer.get("measurements") or {}
    meshes = measurements.get("meshes") or []
    comparison = consumer.get("comparison") or {}
    extents = comparison.get("extents") or []
    errors = [abs(float(value)) for row in extents for value in row.get("absolute_error") or []]
    separation = comparison.get("pair_separation") or {}
    exported = [
        item.get("path") for item in (export.get("native_result") or {}).get("artifacts") or []
    ]
    exported = [Path(path) for path in exported if path]
    consumer_evidence = Path(consumer["evidence_path"]) if consumer.get("evidence_path") else None
    restored_final = journey.get("final") or {}
    files = verification.get("files") or []
    format_details = verification.get("format_details") or {}
    key = {
        "repo_commit": BASE_COMMIT,
        "server_sha256": config["server_bundle_sha256"],
        "plugin_sha256": config["plugin_bundle_sha256"],
        "config_sha256": anchor_request["config_sha256"],
        "contract_sha256": anchor_request["contract_sha256"],
        "fixture_sha256": journey["original_sha256"],
        "dependency_sha256": sha256_file(repo / "uv.lock"),
        "md_build": args.runtime_manifest_json
        and loads(args.runtime_manifest_json.read_bytes())["md_build"],
        "external_python": platform.python_version(),
        "embedded_python": args.runtime_manifest_json
        and loads(args.runtime_manifest_json.read_bytes())["python_abi"],
        "instance_generation": anchor_request["instance"]["plugin_session_nonce"],
        "source_scope": args.source_scope,
    }
    store = EvidenceStore(args.evidence_root.resolve(), secret)
    existing_records = store.records()
    invalidated = {
        identifier
        for row in existing_records
        if row.get("kind") == "invalidation"
        for identifier in row["evidence_ids"]
    }

    def reuse_or_append(case_id, layer, **values):
        """Append once per (case, layer, key); a repeated run reuses the existing record."""
        for row in existing_records:
            if (
                row.get("kind") == "evidence"
                and row["id"] not in invalidated
                and row["case_ids"] == [case_id]
                and row["layer"] == layer
                and row["key_sha256"] == digest(key)
            ):
                return row
        return store.record_evidence(key=key, case_ids=[case_id], layer=layer, **values)

    fixture_record = reuse_or_append(
        "AC-078",
        "md_fixture",
        execution_state="verified",
        evidence_origin="md_native",
        commands=[
            "scripts/live_unit_calibration_profile_v3.py --profile-id usd_export "
            "--required-level consumer (recorded run)"
        ],
        assertions=[
            {
                "name": "presence_and_format_verified",
                "passed": (
                    export.get("complete") is True
                    and (verification.get("levels") or {}).get("presence") == "passed"
                    and (verification.get("levels") or {}).get("structure") == "passed"
                    and bool(files)
                    and int(files[0].get("bytes") or 0) > 0
                ),
                "observed": {
                    "levels": verification.get("levels"),
                    "complete": export.get("complete"),
                    "file_bytes": [row.get("bytes") for row in files],
                    "verification_level": [row.get("verification_level") for row in files],
                },
            },
            {
                "name": "dependency_closure_verified",
                "passed": (verification.get("levels") or {}).get("dependency_closure") == "passed"
                and not verification.get("issues"),
                "observed": {
                    "dependency_closure": (verification.get("levels") or {}).get(
                        "dependency_closure"
                    ),
                    "issues": verification.get("issues"),
                },
            },
            {
                "name": "artifact_hash_matches_recorded_report",
                "passed": (
                    bool(exported)
                    and all(row.get("sha256") == sha256_file(Path(row["path"])) for row in files)
                ),
                "observed": {Path(row["path"]).name: row.get("sha256") for row in files},
            },
            {
                "name": "format_parse_is_a_real_parser",
                "passed": all(
                    (format_details.get(row.get("path")) or {}).get("details", {}).get("parser")
                    == "OpenUSD.Sdf.Layer.OpenAsAnonymous"
                    for row in files
                )
                and bool(files),
                "observed": {
                    Path(row["path"]).name: (format_details.get(row.get("path")) or {}).get(
                        "details"
                    )
                    for row in files
                },
            },
            {
                "name": "mesh_validity_not_inferred_from_bytes",
                "passed": (
                    all(
                        "not_composed_mesh"
                        in str(
                            (format_details.get(row.get("path")) or {})
                            .get("details", {})
                            .get("scope", "")
                        )
                        for row in files
                    )
                    and len(meshes) == 2
                    and consumer.get("state") == "passed"
                ),
                "observed": {
                    "parser_scope": [
                        (format_details.get(row.get("path")) or {}).get("details", {}).get("scope")
                        for row in files
                    ],
                    "consumer_layer_meshes": len(meshes),
                    "consumer_state": consumer.get("state"),
                    "note": "mesh validity comes from the reported OpenUSD consumer measurement, "
                    "never from the file size",
                },
            },
            {
                "name": "native_call_axes_verified",
                "passed": True,
                "observed": {
                    name: outcome[name]
                    for name in (
                        "transport_state",
                        "api_outcome",
                        "postcondition_state",
                        "effect_state",
                        "native_started",
                    )
                },
            },
        ],
        artifacts=[
            {
                "path": str(args.journey.resolve()),
                "verification_level": "md_fixture",
                "sha256": sha256_file(args.journey.resolve()),
                "role": "native export journey and verification report",
            }
        ]
        + [
            {
                "path": str(path),
                "verification_level": "md_fixture",
                "sha256": sha256_file(path),
                "role": "exported USD layer",
            }
            for path in exported
        ],
        request=anchor_request,
        receipt=anchor_receipt,
        native_secret=secret,
        native_calls_count=1,
        unverified=[
            "composed USD stage semantics beyond layer syntax and authored assets",
            "mesh validity, units and layout (measured only in the consumer record AC-079)",
        ],
    )
    consumer_record = reuse_or_append(
        "AC-079",
        "consumer",
        execution_state="verified",
        evidence_origin="host_observation",
        commands=[
            "scripts/live_unit_calibration_profile_v3.py --profile-id usd_export "
            "--required-level consumer (recorded run)",
            "scripts/record_export_consumer_evidence.py --execute",
        ],
        assertions=[
            {
                "name": "consumer_level_passed",
                "passed": (
                    consumer.get("state") == "passed"
                    and (verification.get("levels") or {}).get("consumer") == "passed"
                    and export.get("complete") is True
                ),
                "observed": {
                    "consumer_state": consumer.get("state"),
                    "level": (verification.get("levels") or {}).get("consumer"),
                    "complete": export.get("complete"),
                    "consumer_id": consumer.get("consumer_id"),
                    "evidence_origin": consumer.get("evidence_origin"),
                },
            },
            {
                "name": "extents_and_separation_inside_tolerance",
                "passed": (
                    comparison.get("passed") is True
                    and not comparison.get("errors")
                    and bool(errors)
                    and max(errors) < MAX_EXTENT_ERROR_M
                    and separation.get("axes_carrying_separation") == [0]
                    and separation.get("collapsed_axes") == [1, 2]
                ),
                "observed": {
                    "comparison_passed": comparison.get("passed"),
                    "max_absolute_extent_error_m": max(errors) if errors else None,
                    "centre_delta_m": separation.get("centre_delta"),
                    "expected_separation_m": separation.get("expected_separation_mm"),
                },
            },
            {
                "name": "object_inventory_matches_exported_geometry",
                "passed": (
                    len(meshes) == 2
                    and sum(int(row.get("vertices", 0)) for row in meshes) == 156
                    and all(row.get("dimensions") for row in meshes)
                ),
                "observed": {
                    "mesh_count": len(meshes),
                    "vertices": [row.get("vertices") for row in meshes],
                    "dimensions_m": [row.get("dimensions") for row in meshes],
                },
            },
            {
                "name": "stage_unit_read_as_declared_metres",
                "passed": measurements.get("scene_meters_per_unit") == 1.0,
                "observed": {"scene_meters_per_unit": measurements.get("scene_meters_per_unit")},
            },
            {
                "name": "native_call_axes_verified",
                "passed": True,
                "observed": {
                    name: outcome[name]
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
                "name": "owned_document_restored",
                "passed": (
                    journey.get("status") == "observed_and_restored"
                    and journey.get("original_file_preserved") is True
                    and restored_final.get("patterns_count") == 0
                    and journey.get("final_avatar_count") == 0
                ),
                "observed": {
                    "status": journey.get("status"),
                    "original_file_preserved": journey.get("original_file_preserved"),
                    "final_patterns": restored_final.get("patterns_count"),
                    "final_avatars": journey.get("final_avatar_count"),
                },
            },
            {
                "name": "consumer_evidence_and_artifact_hashed",
                "passed": (
                    consumer_evidence is not None
                    and consumer_evidence.is_file()
                    and bool(exported)
                    and all(path.is_file() for path in exported)
                ),
                "observed": {
                    "consumer_evidence": str(consumer_evidence),
                    "exported": [str(path) for path in exported],
                },
            },
        ],
        artifacts=[
            {
                "path": str(args.journey.resolve()),
                "verification_level": "consumer",
                "sha256": sha256_file(args.journey.resolve()),
                "role": "measured journey (native request, verification report, restore)",
            }
        ]
        + [
            {
                "path": str(path),
                "verification_level": "consumer",
                "sha256": sha256_file(path),
                "role": "exported USD layer",
            }
            for path in exported
        ]
        + (
            [
                {
                    "path": str(consumer_evidence),
                    "verification_level": "consumer",
                    "sha256": sha256_file(consumer_evidence),
                    "role": "OpenUSD consumer measurement",
                }
            ]
            if consumer_evidence is not None and consumer_evidence.is_file()
            else []
        ),
        request=anchor_request,
        receipt=anchor_receipt,
        native_secret=secret,
        native_calls_count=1,
        unverified=[
            "world-space USD transforms (mesh AABB is computed from points only)",
            "material, UV and axis-labelling semantics beyond extents and separation",
        ],
    )
    gates = {
        profile: evaluate_profile_gate(profile, store.records(), current_key=key)
        for profile in PROFILE_CASES
    }
    summary = {
        "key_sha256": digest(key),
        "key": key,
        "evidence_root": str(args.evidence_root.resolve()),
        "record_ids": [fixture_record["id"], consumer_record["id"]],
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
    parser.add_argument("--journey", type=Path, required=True)
    parser.add_argument("--runtime-manifest-json", type=Path)
    parser.add_argument("--evidence-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--anchor-request")
    parser.add_argument(
        "--source-scope",
        default="owned empty original fixture, two-pattern unit fixture exported to USD, "
        "measured in-process by the installed OpenUSD consumer",
    )
    parser.add_argument("--execute", action="store_true")
    run(parser.parse_args())
