"""Regenerate the WP15 gate, evidence inventory and audit context from the signed evidence store.

The gate compares deployment identity (see marvd_mcp.evidence.identity_digest): repo, server and
plugin bundle, config, dependency lock, build, Python, fixture and scope. Per-capability contract
digests and the live session nonce stay per-record bindings, so every capability measured in one
deployment contributes to the same profile gates.
"""

import argparse
import json
from collections import Counter
from pathlib import Path

from marvd_mcp.evidence import (
    DEFAULT_SOURCE_SCOPE,
    PROFILE_CASES,
    EvidenceStore,
    evaluate_profile_gate,
    identity_digest,
)
from marvd_mcp.shared.codec import digest, loads
from marvd_mcp.shared.config_codec import load_bridge_config, read_secret


def run(args):
    deployment = loads(args.deployment.resolve(strict=True).read_bytes())
    config = load_bridge_config(Path(deployment["sidecar_path"]))
    store = EvidenceStore(args.evidence_root.resolve(strict=True), read_secret(config))
    records = store.records()
    key = loads(args.anchor_gate.resolve(strict=True).read_bytes())["key"]
    identity = identity_digest(key)
    evidence = [row for row in records if row.get("kind") == "evidence"]
    current = [row for row in evidence if identity_digest(row["key"]) == identity]
    gates = {
        profile: evaluate_profile_gate(profile, records, current_key=key)
        for profile in sorted(PROFILE_CASES)
    }
    (args.output_root / "wp15-gate-20260922-unified.json").write_bytes(
        json.dumps(
            {
                "key_sha256": digest(key),
                "identity_sha256": identity,
                "key": key,
                "evidence_root": str(args.evidence_root.resolve()),
                "record_ids": [row["id"] for row in current],
                "cases": sorted({case for row in current for case in row["case_ids"]}),
                "layers": dict(Counter(row["layer"] for row in current)),
                "gates": gates,
            },
            ensure_ascii=False,
            indent=2,
        ).encode("utf-8")
    )
    inventory = []
    for digest_value in sorted({row["key_sha256"] for row in evidence}):
        rows = [row for row in evidence if row["key_sha256"] == digest_value]
        inventory.append(
            {
                "key_sha256": digest_value,
                "identity_sha256": identity_digest(rows[0]["key"]),
                "records": len(rows),
                "current_for_anchor_identity": identity_digest(rows[0]["key"]) == identity,
                "layers": dict(Counter(row["layer"] for row in rows)),
                "cases": sorted({case for row in rows for case in row["case_ids"]}),
                "source_scope": rows[0]["key"]["source_scope"],
                "server_sha256": rows[0]["key"]["server_sha256"],
                "plugin_sha256": rows[0]["key"]["plugin_sha256"],
                "contract_sha256s": sorted({row["key"]["contract_sha256"] for row in rows}),
                "instance_generations": sorted({row["key"]["instance_generation"] for row in rows}),
            }
        )
    (args.output_root / "evidence-inventory-20260922.json").write_bytes(
        json.dumps(
            {
                "anchor_identity_sha256": identity,
                "keys": inventory,
                "evidence_records": len(evidence),
                "invalidation_records": len(
                    [row for row in records if row.get("kind") == "invalidation"]
                ),
                "invalidated_ids": len(
                    {
                        item
                        for row in records
                        if row.get("kind") == "invalidation"
                        for item in row["evidence_ids"]
                    }
                ),
                "default_source_scope": DEFAULT_SOURCE_SCOPE,
            },
            ensure_ascii=False,
            indent=2,
        ).encode("utf-8")
    )
    context_path = args.output_root / "audit-context-20260922.json"
    context = loads(context_path.read_bytes()) if context_path.is_file() else {}
    context.update(
        {
            "records_current_for_anchor": len(current),
            "record_keys": len(inventory),
            "gates": {
                profile: {
                    "ready": gate["ready"],
                    "verified": gate["verified_count"],
                    "required": gate["required_count"],
                }
                for profile, gate in gates.items()
            },
        }
    )
    context_path.write_bytes(json.dumps(context, ensure_ascii=False, indent=2).encode("utf-8"))
    print("current records:", len(current), "of", len(evidence), "keys:", len(inventory))
    for profile, gate in gates.items():
        print(
            f"{profile}: ready={gate['ready']} "
            f"verified={gate['verified_count']}/{gate['required_count']}"
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deployment", type=Path, required=True)
    parser.add_argument("--evidence-root", type=Path, required=True)
    parser.add_argument(
        "--anchor-gate",
        type=Path,
        default=Path("artifacts/host-fixtures/wp15-gate-20260922-unified.json"),
        help="existing gate artifact whose key defines the anchor identity",
    )
    parser.add_argument("--output-root", type=Path, default=Path("artifacts/host-fixtures"))
    run(parser.parse_args())
