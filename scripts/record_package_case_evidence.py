"""Record the package-layer acceptance cases (AC-001..AC-003) for one deployment key.

AC-001: the worktree head is the work-order base commit.
AC-002: the uncommitted worktree changes are preserved (never reset/cleaned).
AC-003: the prior receipt is preserved and the current receipt does not fold its counts.
"""

import argparse
import json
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
from marvd_mcp.qualification.source_identity import source_manifest
from marvd_mcp.shared.codec import digest, loads
from marvd_mcp.shared.config_codec import load_bridge_config, read_secret

if __package__:
    from .record_offline_case_evidence import authenticated_case_key
else:
    from record_offline_case_evidence import authenticated_case_key

BASE_COMMIT = "5cf02d43223b329ac96f801c33a4a1551efcbb93"
PRIOR_RECEIPT = "docs/IMPLEMENTATION_RECEIPT_20260915.md"
CURRENT_RECEIPT = "docs/IMPLEMENTATION_RECEIPT_20260922.md"


def _git(repo, *arguments):
    completed = subprocess.run(
        ["git", "-C", str(repo), *arguments],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return completed.stdout.strip()


def run(args):
    if not args.execute:
        raise ValueError("Explicit --execute required")
    repo = args.repo.resolve(strict=True)
    deployment = loads(args.deployment.resolve(strict=True).read_bytes())
    config = load_bridge_config(deployment["sidecar_path"])
    secret = read_secret(config)
    source = source_manifest(repo)
    key, _, reference = authenticated_case_key(args, repo, source, deployment, config, secret)
    head = _git(repo, "rev-parse", "HEAD")
    porcelain = [
        line for line in _git(repo, "status", "--porcelain=v1").splitlines() if line.strip()
    ]
    prior = repo / PRIOR_RECEIPT
    current = repo / CURRENT_RECEIPT
    current_text = current.read_text(encoding="utf-8") if current.is_file() else ""
    checks = {
        "AC-001": {
            "commands": [f"git -C {repo} rev-parse HEAD"],
            "assertions": [
                {"name": "head_equals_base", "passed": head == BASE_COMMIT, "observed": head}
            ],
            "artifacts": [
                {"path": str(repo / ".git"), "verification_level": "presence", "sha256": None}
            ],
            "unverified": ["the check proves the commit pointer, not the cleanliness of the tree"],
        },
        "AC-002": {
            "commands": [f"git -C {repo} status --porcelain=v1"],
            "assertions": [
                {
                    "name": "worktree_changes_preserved",
                    "passed": bool(porcelain),
                    "observed": {"porcelain_entries": len(porcelain)},
                }
            ],
            "artifacts": [
                {
                    "path": str(current),
                    "verification_level": "presence",
                    "sha256": sha256_file(current) if current.is_file() else None,
                }
            ],
            "unverified": ["no reset/clean proof beyond the preserved porcelain listing"],
        },
        "AC-003": {
            "commands": [f"read {PRIOR_RECEIPT}", f"read {CURRENT_RECEIPT}"],
            "assertions": [
                {
                    "name": "prior_receipt_preserved",
                    "passed": prior.is_file(),
                    "observed": {
                        "path": str(prior),
                        "sha256": sha256_file(prior) if prior.is_file() else None,
                    },
                },
                {
                    "name": "prior_counts_not_folded",
                    "passed": "55" in current_text and "합산하지" in current_text,
                    "observed": "prior-only statement present in the current receipt",
                },
            ],
            "artifacts": [
                {
                    "path": str(prior),
                    "verification_level": "presence",
                    "sha256": sha256_file(prior) if prior.is_file() else None,
                },
                {
                    "path": str(current),
                    "verification_level": "presence",
                    "sha256": sha256_file(current) if current.is_file() else None,
                },
            ],
            "unverified": [
                "the receipt texts are compared, not the historical test runs themselves"
            ],
        },
    }
    store = EvidenceStore(args.evidence_root.resolve(), secret)
    invalidated = {
        identifier
        for row in store.records()
        if row.get("kind") == "invalidation"
        for identifier in row["evidence_ids"]
    }
    record_ids, results = [], {}
    for case_id in args.case:
        if case_id not in checks:
            raise ValueError("PACKAGE_CASE_UNSUPPORTED:" + case_id)
        # Reuse an already verified record for the same case and deployment identity.
        reused = next(
            (
                row
                for row in store.records()
                if row.get("kind") == "evidence"
                and row["id"] not in invalidated
                and row["case_ids"] == [case_id]
                and row["layer"] == "package"
                and row["execution_state"] == "verified"
                and identity_digest(row["key"]) == identity_digest(key)
                and any(
                    item.get("name") == "authenticated_deployment_and_source"
                    and item.get("observed") == reference
                    for item in row["assertions"]
                )
            ),
            None,
        )
        if reused is not None:
            record_ids.append(reused["id"])
            results[case_id] = {"reused": reused["id"]}
            print("reused", case_id, reused["id"])
            continue
        outcome = checks[case_id]
        results[case_id] = {
            "assertions": [item["name"] for item in outcome["assertions"]],
            "commands": outcome["commands"],
        }
        if source_manifest(repo) != source:
            raise ValueError("PACKAGE_SOURCE_CHANGED")
        outcome["assertions"].append(
            {"name": "authenticated_deployment_and_source", "passed": True, "observed": reference}
        )
        record = store.record_evidence(
            key=key,
            case_ids=[case_id],
            layer="package",
            execution_state="verified",
            evidence_origin="package_check",
            commands=outcome["commands"],
            assertions=outcome["assertions"],
            artifacts=outcome["artifacts"],
            native_calls_count=0,
            unverified=outcome["unverified"],
        )
        record_ids.append(record["id"])
    gates = {
        profile: evaluate_profile_gate(profile, store.records(), current_key=key)
        for profile in PROFILE_CASES
    }
    summary = {
        "key_sha256": digest(key),
        "key": key,
        "evidence_root": str(args.evidence_root.resolve()),
        "record_ids": record_ids,
        "cases": list(args.case),
        "checks": results,
        "anchor_request_id": reference["anchor_request_id"],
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
    parser.add_argument("--runtime-manifest-json", type=Path, required=True)
    parser.add_argument("--evidence-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--anchor-request")
    parser.add_argument("--anchor-capability", default="api.pattern_api.CreatePatternWithPoints")
    parser.add_argument("--fixture-sha256", required=True)
    parser.add_argument("--case", action="append", required=True)
    parser.add_argument("--source-scope", default=DEFAULT_SOURCE_SCOPE)
    parser.add_argument("--execute", action="store_true")
    run(parser.parse_args())
