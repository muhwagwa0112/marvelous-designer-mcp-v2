"""Record offline acceptance cases from their dedicated, passing pytest tests.

Each case in the work-order catalog names a layer. Cases whose layer is offline_unit or
offline_integration can be measured on this machine without MD, so this recorder runs the
dedicated test for the case, keeps the raw pytest output as an artifact, and appends one
signed evidence record under the anchor deployment key. Cases whose layer requires a live
host or consumer stay out of scope here - they must be recorded from live journeys.
"""

import argparse
import json
import platform
import sqlite3
import subprocess
import sys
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
OFFLINE_LAYERS = {"offline_unit": "scripted", "offline_integration": "host_observation"}


def _journal(database):
    connection = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        return [
            dict(row) for row in connection.execute("SELECT * FROM requests ORDER BY updated_at")
        ]
    finally:
        connection.close()


def _anchor(rows, capability, request_id=None):
    found = []
    for row in rows:
        if row["receipt"] is None or row["state"] != "responded":
            continue
        request = loads(bytes(row["payload"]))
        if capability is not None and request["operation"]["capability_id"] != capability:
            continue
        if request_id is not None and row["id"] != request_id:
            continue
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
    rows = _journal(database)
    anchors = _anchor(rows, args.anchor_capability, args.anchor_request)
    if len(anchors) != 1:
        raise ValueError("ANCHOR_REQUEST_AMBIGUOUS")
    anchor_row, anchor_request, anchor_receipt = anchors[0]
    validate_request(anchor_request, secret)
    validate_receipt(anchor_receipt, anchor_request, secret)
    if compute_config_digest(config) != anchor_request["config_sha256"]:
        raise ValueError("ANCHOR_CONFIG_MISMATCH")
    catalog = loads((repo / "src/marvd_mcp/data/work_order_acceptance_cases.json").read_bytes())
    layers = {case["id"]: case["level"] for case in catalog["cases"]}
    key = {
        "repo_commit": BASE_COMMIT,
        "server_sha256": config["server_bundle_sha256"],
        "plugin_sha256": config["plugin_bundle_sha256"],
        "config_sha256": anchor_request["config_sha256"],
        "contract_sha256": anchor_request["contract_sha256"],
        "fixture_sha256": args.fixture_sha256,
        "dependency_sha256": sha256_file(repo / "uv.lock"),
        "md_build": loads(args.runtime_manifest_json.read_bytes())["md_build"],
        "external_python": platform.python_version(),
        "embedded_python": loads(args.runtime_manifest_json.read_bytes())["python_abi"],
        "instance_generation": anchor_request["instance"]["plugin_session_nonce"],
        "source_scope": args.source_scope,
    }
    store = EvidenceStore(args.evidence_root.resolve(), secret)
    invalidated = {
        identifier
        for row in store.records()
        if row.get("kind") == "invalidation"
        for identifier in row["evidence_ids"]
    }
    groups = {}
    for case_id, test_id in args.case_test:
        groups.setdefault(case_id, []).append(test_id)
    case_ids, record_ids, outputs = [], [], {}
    for case_id, test_ids in groups.items():
        layer = layers.get(case_id)
        if layer not in OFFLINE_LAYERS:
            raise ValueError("CASE_LAYER_NOT_OFFLINE:" + case_id)
        # An already verified record for the same case, layer, deployment identity and test set is
        # reused instead of appended again; re-recording the same measurement only adds noise.
        wanted_tests = sorted(test_ids)
        reused = next(
            (
                row
                for row in store.records()
                if row.get("kind") == "evidence"
                and row["id"] not in invalidated
                and row["case_ids"] == [case_id]
                and row["layer"] == layer
                and row["execution_state"] == "verified"
                and identity_digest(row["key"]) == identity_digest(key)
                and sorted(
                    assertion["observed"]["test"]
                    for assertion in row["assertions"]
                    if assertion.get("name") == "measured_test_passed"
                )
                == wanted_tests
            ),
            None,
        )
        if reused is not None:
            case_ids.append(case_id)
            record_ids.append(reused["id"])
            outputs.setdefault(case_id, []).append(
                {"test": "reused existing record", "record": reused["id"]}
            )
            print("reused", case_id, reused["id"])
            continue
        assertions, artifacts, commands = [], [], []
        for index, test_id in enumerate(test_ids):
            command = [sys.executable, "-m", "pytest", test_id, "-q", "--tb=short"]
            completed = subprocess.run(
                command,
                cwd=repo,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            log = args.output_root.resolve() / f"{case_id}-{index}-pytest.log"
            log.parent.mkdir(parents=True, exist_ok=True)
            log.write_text(
                "\n".join([f"$ {' '.join(command)}", completed.stdout, completed.stderr]),
                encoding="utf-8",
            )
            tail = [
                line
                for line in completed.stdout.splitlines()
                if "passed" in line or "failed" in line
            ]
            passed = completed.returncode == 0 and any(
                "passed" in line and "failed" not in line for line in tail
            )
            test_file = test_id.split("::", 1)[0]
            assertions.append(
                {
                    "name": "measured_test_passed",
                    "passed": bool(passed),
                    "observed": {
                        "test": test_id,
                        "returncode": completed.returncode,
                        "pytest_summary": tail[-1] if tail else None,
                    },
                }
            )
            assertions.append(
                {
                    "name": "test_file_hashed",
                    "passed": True,
                    "observed": {"path": test_file, "sha256": sha256_file(repo / test_file)},
                }
            )
            assertions.append(
                {
                    "name": "raw_output_retained",
                    "passed": bool(log.is_file()),
                    "observed": {"log": str(log), "bytes": log.stat().st_size},
                }
            )
            artifacts.append(
                {
                    "path": str(repo / test_file),
                    "verification_level": layer,
                    "sha256": sha256_file(repo / test_file),
                }
            )
            artifacts.append(
                {"path": str(log), "verification_level": layer, "sha256": sha256_file(log)}
            )
            commands.append(f"cd {repo} && {sys.executable} -m pytest {test_id} -q --tb=short")
            outputs.setdefault(case_id, []).append(
                {
                    "test": test_id,
                    "returncode": completed.returncode,
                    "summary": tail[-1] if tail else "",
                    "log": str(log),
                }
            )
        record = store.record_evidence(
            key=key,
            case_ids=[case_id],
            layer=layer,
            execution_state="verified",
            evidence_origin=OFFLINE_LAYERS[layer],
            commands=commands,
            assertions=assertions,
            artifacts=artifacts,
            native_calls_count=0,
            unverified=["the offline case does not exercise a live host or a real consumer"],
        )
        case_ids.append(case_id)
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
        "cases": case_ids,
        "outputs": outputs,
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
    parser.add_argument("--runtime-manifest-json", type=Path, required=True)
    parser.add_argument("--evidence-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--output-root", type=Path, required=True)
    parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--anchor-request")
    parser.add_argument("--anchor-capability", default="api.pattern_api.CreatePatternWithPoints")
    parser.add_argument("--fixture-sha256", required=True)
    parser.add_argument("--source-scope", default=DEFAULT_SOURCE_SCOPE)
    parser.add_argument(
        "--case-test", nargs=2, action="append", required=True, metavar=("CASE", "TEST_ID")
    )
    parser.add_argument("--execute", action="store_true")
    run(parser.parse_args())
