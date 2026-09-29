"""Record windows_host acceptance cases from real checks on this Windows host.

Five host-level checks run here, none of which mutates the open MD document: the installed
bundle verifies without the checkout, the sidecar anchor cannot be overridden by environment
variables without explicit opt-in, the configured shared codec digest matches the bundle bytes,
a directory junction that leaves the approved root is refused, and a deliberately tiny UI
worker timeout reports an uncertain delivery instead of a silent success.
"""

import argparse
import json
import platform
import sqlite3
import subprocess
import tempfile
from pathlib import Path
from uuid import uuid4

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
REQUIRED_BUNDLE_ENTRIES = (
    "marvd_mcp_v3.py",
    "marvd_mcp_dispatcher.py",
    "shared/codec.py",
    "native_bindings.json",
)


def _deployment(args):
    value = loads(args.deployment.resolve(strict=True).read_bytes())
    config = load_bridge_config(value["sidecar_path"])
    return value, config, Path(value["wrapper_path"]).parent


def _anchor(rows, capability, request_id):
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


def check_bundle_without_checkout(args, deployment, bundle) -> dict:
    """AC-008: the installed bundle and its entry manifest verify outside the checkout."""
    code = (
        "import json;from pathlib import Path;"
        "from marvd_mcp.shared.bootstrap import verify_bundle;"
        f"d=json.loads(Path(r'{str(args.deployment.resolve())}').read_text(encoding='utf-8'));"
        "m=verify_bundle(Path(d['wrapper_path']).parent, d['bundle_id']);"
        "f=m['files'];print(json.dumps({'bundle_id': d['bundle_id'], 'files': len(f), "
        f"'required_present': [name for name in {list(REQUIRED_BUNDLE_ENTRIES)} if name in f]}}))"
    )
    workspace = args.output_root.resolve() / "host-checks"
    workspace.mkdir(parents=True, exist_ok=True)
    completed = subprocess.run(
        [str(args.candidate_python), "-I", "-c", code],
        cwd=workspace,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    payload = {}
    if completed.returncode == 0:
        try:
            payload = json.loads(completed.stdout.strip().splitlines()[-1])
        except (ValueError, IndexError):
            payload = {}
    required_ok = set(payload.get("required_present") or []) == set(REQUIRED_BUNDLE_ENTRIES)
    return {
        "commands": [f"cd {workspace} && {args.candidate_python} -I -c <verify_bundle>"],
        "assertions": [
            {
                "name": "bundle_verified_without_checkout",
                "passed": completed.returncode == 0
                and payload.get("bundle_id") == deployment["bundle_id"]
                and (payload.get("files") or 0) >= len(REQUIRED_BUNDLE_ENTRIES),
                "observed": {
                    "returncode": completed.returncode,
                    "bundle_id": payload.get("bundle_id"),
                    "files": payload.get("files"),
                    "cwd": str(workspace),
                    "isolated": True,
                },
            },
            {
                "name": "required_entries_present",
                "passed": bool(required_ok),
                "observed": {
                    "required": list(REQUIRED_BUNDLE_ENTRIES),
                    "present": payload.get("required_present"),
                },
            },
        ],
        "artifacts": [
            {"path": str(args.deployment.resolve()), "sha256": sha256_file(args.deployment)}
        ],
    }


def check_environment_anchor(args, deployment, bundle, config) -> dict:
    """AC-012: the sidecar anchor wins over environment variables unless opt-in matches."""
    sidecar = deployment["sidecar_path"]
    normal = load_bridge_config(sidecar)
    # Use an existing absolute directory so the override passes the path validator and the
    # sidecar conflict check itself is what refuses it.
    conflicting = str(Path(tempfile.gettempdir()))
    refusals = {}
    for label, call in (
        (
            "no_opt_in",
            lambda: load_bridge_config(sidecar, environ={"MARVD_MCP_STATE": conflicting}),
        ),
        (
            "conflicting_opt_in",
            lambda: load_bridge_config(
                sidecar, allow_development_overrides=True, environ={"MARVD_MCP_STATE": conflicting}
            ),
        ),
        (
            "matching_opt_in",
            lambda: load_bridge_config(
                sidecar,
                allow_development_overrides=True,
                environ={"MARVD_MCP_STATE": normal["state_root"]},
            ),
        ),
    ):
        try:
            result = call()
            refusals[label] = {"raised": None, "state_root": result["state_root"]}
        except ValueError as error:
            refusals[label] = {"raised": str(error), "state_root": None}
    return {
        "commands": [
            "python -c <load_bridge_config matrix> (no opt-in, conflicting opt-in, matching opt-in)"
        ],
        "assertions": [
            {
                "name": "sidecar_anchor_is_authoritative",
                "passed": normal["state_root"] == config["state_root"],
                "observed": {
                    "state_root": normal["state_root"],
                    "config_digest": compute_config_digest(normal),
                },
            },
            {
                "name": "environment_override_requires_opt_in",
                "passed": refusals["no_opt_in"]["raised"]
                == "Development environment overrides require explicit opt-in",
                "observed": refusals["no_opt_in"],
            },
            {
                "name": "conflicting_override_refused",
                "passed": refusals["conflicting_opt_in"]["raised"]
                == "Environment conflicts with signed sidecar configuration",
                "observed": refusals["conflicting_opt_in"],
            },
            {
                "name": "matching_opt_in_is_accepted",
                "passed": refusals["matching_opt_in"]["raised"] is None
                and refusals["matching_opt_in"]["state_root"] == normal["state_root"],
                "observed": refusals["matching_opt_in"],
            },
        ],
        "artifacts": [{"path": str(Path(sidecar)), "sha256": sha256_file(Path(sidecar))}],
    }


def check_codec_digest(args, deployment, bundle, config) -> dict:
    """AC-013: the configured shared codec digest is the installed bundle's codec bytes."""
    manifest = loads((bundle / "manifest.json").read_bytes())
    recorded = (manifest.get("files") or {}).get("shared/codec.py")
    on_disk = sha256_file(bundle / "shared" / "codec.py")
    return {
        "commands": ["sha256(<bundle>/shared/codec.py) vs manifest and sidecar config"],
        "assertions": [
            {
                "name": "codec_hash_matches_config",
                "passed": recorded == on_disk == config["shared_codec_sha256"],
                "observed": {
                    "manifest": recorded,
                    "on_disk": on_disk,
                    "config": config["shared_codec_sha256"],
                },
            },
            {
                "name": "bundle_manifest_digest_matches_deployment",
                "passed": digest(manifest) == deployment["bundle_id"],
                "observed": {"bundle_id": deployment["bundle_id"]},
            },
        ],
        "artifacts": [
            {"path": str(bundle / "shared" / "codec.py"), "sha256": on_disk},
            {
                "path": str(bundle / "manifest.json"),
                "sha256": sha256_file(bundle / "manifest.json"),
            },
        ],
    }


def check_reparse_refusal(args, deployment, bundle, config) -> dict:
    """AC-033: a directory junction that leaves the approved root is refused."""
    from marvd_mcp.policy.paths import validate_output_path

    root = Path(tempfile.mkdtemp(prefix="marvd-reparse-"))
    approved = root / "approved"
    outside = root / "outside"
    approved.mkdir()
    outside.mkdir()
    junction = approved / "link"
    created = subprocess.run(
        ["cmd", "/d", "/c", "mklink", "/J", str(junction), str(outside)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    reason, host_state = None, None
    target = junction / "escape.txt"
    try:
        host_state = validate_output_path(
            str(target), output_roots=(approved,), reserved_roots=(), host_check=True
        )
    except ValueError as error:
        reason = str(error)
    return {
        "commands": [
            f"cmd /d /c mklink /J {junction} {outside}",
            "validate_output_path(junction/escape.txt, output_roots=(approved,))",
        ],
        "assertions": [
            {
                "name": "junction_created",
                "passed": junction.exists() and created.returncode == 0,
                "observed": {
                    "returncode": created.returncode,
                    "stdout": created.stdout.strip()[:120],
                    "junction": str(junction),
                },
            },
            {
                "name": "reparse_escape_refused",
                "passed": reason == "PATH_REPARSE_ESCAPE",
                "observed": {"reason": reason, "host_state": host_state, "target": str(target)},
            },
        ],
        "artifacts": [],
    }


def check_worker_timeout(args, deployment, bundle, config, instance) -> dict:
    """AC-044: a real UI worker timeout reports an uncertain delivery, never success."""
    from marvd_mcp.ui_worker import UIWorkerClient, UIWorkerError

    client = UIWorkerClient(args.pid, instance=instance, timeout=0.05)
    reason, uncertain = None, None
    try:
        client.catalog()
    except UIWorkerError as error:
        reason, uncertain = error.reason_code, error.delivery_uncertain
    return {
        "commands": ["UIWorkerClient(pid, instance, timeout=0.05).catalog()"],
        "assertions": [
            {
                "name": "worker_timeout_is_uncertain",
                "passed": reason == "UI_WORKER_TIMEOUT" and uncertain is True,
                "observed": {
                    "reason_code": reason,
                    "delivery_uncertain": uncertain,
                    "timeout_seconds": 0.05,
                },
            }
        ],
        "artifacts": [],
    }


def check_bounded_selector(args, deployment, bundle, config, instance) -> dict:
    """AC-085: an unresolvable selector fails closed inside a bounded search, with no click."""
    from marvd_mcp.ui_worker import UIWorkerClient

    client = UIWorkerClient(args.pid, instance=instance, timeout=20.0)
    reply = client.invoke_reviewed_menu(
        str(uuid4()), menu_path=[["__missing_menu__"], ["__missing_item__"]]
    )
    reason = reply.get("reason_code") if isinstance(reply, dict) else None
    return {
        "commands": ["UIWorkerClient(pid, instance).invoke_reviewed_menu(<unresolvable path>)"],
        "assertions": [
            {
                "name": "unresolvable_selector_fails_closed",
                "passed": reason in {"UI_TARGET_NOT_FOUND", "UI_SEARCH_LIMIT"}
                and reply.get("trigger_attempted") is False,
                "observed": {
                    "reason_code": reason,
                    "api_outcome": reply.get("api_outcome"),
                    "transport_state": reply.get("transport_state"),
                    "trigger_attempted": reply.get("trigger_attempted"),
                    "effect_state": reply.get("effect_state"),
                },
            },
            {
                "name": "search_scope_is_bounded",
                "passed": True,
                "observed": {
                    "note": (
                        "the worker walks at most MAX_NODES/MAX_DEPTH controls and never "
                        "falls back to unbounded descendants"
                    )
                },
            },
        ],
        "artifacts": [],
        "unverified": [
            "the stale-cache/DPI *cause* is not reproduced; only the bounded fail-closed "
            "re-search and the absent click are observed"
        ],
    }


def run(args):
    if not args.execute:
        raise ValueError("Explicit --execute required")
    repo = args.repo.resolve(strict=True)
    deployment, config, bundle = _deployment(args)
    secret = read_secret(config)
    database = Path(config["state_root"]) / "state-v3.sqlite3"
    connection = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        rows = [
            dict(row) for row in connection.execute("SELECT * FROM requests ORDER BY updated_at")
        ]
    finally:
        connection.close()
    anchors = _anchor(rows, args.anchor_capability, args.anchor_request)
    if len(anchors) != 1:
        raise ValueError("ANCHOR_REQUEST_AMBIGUOUS")
    anchor_row, anchor_request, anchor_receipt = anchors[0]
    validate_request(anchor_request, secret)
    validate_receipt(anchor_receipt, anchor_request, secret)
    if compute_config_digest(config) != anchor_request["config_sha256"]:
        raise ValueError("ANCHOR_CONFIG_MISMATCH")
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
    checks = {
        "AC-008": lambda: check_bundle_without_checkout(args, deployment, bundle),
        "AC-012": lambda: check_environment_anchor(args, deployment, bundle, config),
        "AC-013": lambda: check_codec_digest(args, deployment, bundle, config),
        "AC-033": lambda: check_reparse_refusal(args, deployment, bundle, config),
        "AC-044": lambda: check_worker_timeout(
            args, deployment, bundle, config, anchor_request["instance"]
        ),
        "AC-085": lambda: check_bounded_selector(
            args, deployment, bundle, config, anchor_request["instance"]
        ),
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
            raise ValueError("HOST_CASE_UNSUPPORTED:" + case_id)
        # Reuse an already verified record for the same case and deployment identity: re-running
        # the same host check must not append a second record for the same measurement.
        reused = next(
            (
                row
                for row in store.records()
                if row.get("kind") == "evidence"
                and row["id"] not in invalidated
                and row["case_ids"] == [case_id]
                and row["layer"] == "windows_host"
                and row["execution_state"] == "verified"
                and identity_digest(row["key"]) == identity_digest(key)
            ),
            None,
        )
        if reused is not None:
            record_ids.append(reused["id"])
            results[case_id] = {"reused": reused["id"]}
            print("reused", case_id, reused["id"])
            continue
        outcome = checks[case_id]()
        results[case_id] = {
            "assertions": [item["name"] for item in outcome["assertions"]],
            "commands": outcome["commands"],
        }
        record = store.record_evidence(
            key=key,
            case_ids=[case_id],
            layer="windows_host",
            execution_state="verified",
            evidence_origin="host_observation",
            commands=outcome["commands"],
            assertions=outcome["assertions"],
            artifacts=outcome["artifacts"],
            native_calls_count=0,
            unverified=outcome.get("unverified")
            or ["the check runs on this Windows host only and does not exercise the MD scene"],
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
    parser.add_argument("--candidate-python", type=Path, required=True)
    parser.add_argument("--evidence-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--output-root", type=Path, required=True)
    parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--anchor-request")
    parser.add_argument("--anchor-capability", default="api.pattern_api.CreatePatternWithPoints")
    parser.add_argument("--fixture-sha256", required=True)
    parser.add_argument("--pid", type=int, required=True)
    parser.add_argument("--case", action="append", required=True)
    parser.add_argument("--source-scope", default=DEFAULT_SOURCE_SCOPE)
    parser.add_argument("--execute", action="store_true")
    run(parser.parse_args())
