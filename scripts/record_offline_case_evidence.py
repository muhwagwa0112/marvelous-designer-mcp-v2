"""Record offline acceptance cases from their dedicated, passing pytest tests.

Each case in the work-order catalog names a layer. Cases whose layer is offline_unit or
offline_integration can be measured on this machine without MD, so this recorder runs the
dedicated test for the case, keeps the raw pytest output as an artifact, and appends one
signed evidence record under the anchor deployment key. Cases whose layer requires a live
host or consumer stay out of scope here - they must be recorded from live journeys.
"""

import argparse
import hashlib
import json
import os
import platform
import sqlite3
import subprocess
import sys
from pathlib import Path
from tempfile import mkdtemp
from xml.etree import ElementTree as ET

from marvd_mcp.atomic import sha256_file
from marvd_mcp.bundle import _source_files, compute_server_bundle_digest
from marvd_mcp.evidence import (
    DEFAULT_SOURCE_SCOPE,
    PROFILE_CASES,
    EvidenceStore,
    evaluate_profile_gate,
)
from marvd_mcp.qualification.source_identity import source_manifest
from marvd_mcp.shared.bootstrap import bundled_profile, verify_bundle
from marvd_mcp.shared.codec import NativeCodec, digest, loads
from marvd_mcp.shared.command_v4 import parse_command, validate_receipt_v4
from marvd_mcp.shared.config_codec import compute_config_digest, load_bridge_config, read_secret
from marvd_mcp.shared.protocol import InstanceIdentity, validate_receipt

OFFLINE_LAYERS = {"offline_unit": "scripted", "offline_integration": "host_observation"}


def _journal(database, version):
    connection = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        if version == 4:
            return [
                dict(row)
                for row in connection.execute(
                    """SELECT c.request_id AS id, c.raw_bytes AS payload, r.receipt_json AS receipt,
                'responded' AS state FROM commands_v4 c JOIN receipts_v4 r USING(request_id)
                WHERE c.state='receipted' AND r.conflicting=0"""
                )
            ]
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
        found.append((row, request, loads(row["receipt"])))
    return found


def _authenticate(entry, config, deployment, bindings, secret):
    row, request, receipt = entry
    instance = InstanceIdentity.from_mapping(request["instance"])
    parsed = parse_command(
        request,
        secret,
        accepted_versions=tuple(deployment["accepted_command_versions"]),
        authority_root=deployment.get("authority_root"),
        authorize_entry=False,
    )
    if parsed.wire_version == 4:
        validate_receipt_v4(
            receipt,
            parsed,
            secret=secret,
            physical_instance_key=instance.key,
            plugin_nonce=instance.plugin_session_nonce,
        )
    else:
        validate_receipt(receipt, request, secret)
    capability = request["operation"]["capability_id"]
    result = receipt["operation_result"]
    if (
        row["id"] != request["request_id"]
        or request["config_sha256"] != compute_config_digest(config)
        or request["contract_sha256"] != bindings[capability]["contract_sha256"]
        or result["api_outcome"] != "success"
        or result["transport_state"] != "responded"
        or result["evidence_origin"] != "md_native"
        or result["native_started"] is not True
    ):
        raise ValueError("ANCHOR_DEPLOYMENT_MISMATCH")


def _deployment_manifest(repo, deployment, config):
    bundle = Path(deployment["bundle_root"])
    manifest = verify_bundle(bundle, config["plugin_bundle_sha256"])
    profile = bundled_profile(manifest)
    version = profile["version"]
    files, server_sha = _source_files(repo, version)
    if (
        server_sha != config["server_bundle_sha256"]
        or server_sha != compute_server_bundle_digest()
        or server_sha != manifest["server_bundle_sha256"]
        or deployment["profile_version"] != version
        or tuple(deployment["accepted_command_versions"]) != profile["accepted_versions"]
        or deployment.get("authority_root") != profile["authority_root"]
        or deployment["bundle_id"] != config["plugin_bundle_sha256"]
        or deployment["config_sha256"] != compute_config_digest(config)
    ):
        raise ValueError("SOURCE_DEPLOYMENT_MISMATCH")
    for name in manifest["files"]:
        if name.endswith(".py") and not name.startswith("dependencies/") and name not in files:
            files[name] = (repo / "src/marvd_mcp" / name).read_bytes()
    if any(
        manifest["files"].get(name) != hashlib.sha256(data).hexdigest()
        for name, data in files.items()
    ):
        raise ValueError("SOURCE_DEPLOYMENT_PLUGIN_MISMATCH")
    return manifest


def _test_selector(repo, selector, hashes):
    parts = selector.split("::", 1)
    if len(parts) != 2 or not parts[1] or not parts[0].startswith("tests/"):
        raise ValueError("EXACT_TEST_SELECTOR_REQUIRED:" + selector)
    filename = parts[0]
    path = (repo / filename).resolve(strict=True)
    if (
        not path.is_relative_to(repo / "tests")
        or filename != path.relative_to(repo).as_posix()
        or filename not in hashes
    ):
        raise ValueError("TRACKED_TEST_REQUIRED:" + filename)
    return filename


def _passed_junit(xml, capture, selector, returncode):
    selected = capture["selected_nodeids"]
    if (
        returncode != 0
        or capture["returncode"] != 0
        or capture["collection_errors"]
        or not selected
        or len(set(selected)) != len(selected)
        or capture["outcomes"] != {node: "passed" for node in selected}
        or not all(
            node == selector or (node.startswith(selector + "[") and node.endswith("]"))
            for node in selected
        )
    ):
        raise ValueError("REQUESTED_TEST_NOT_PASSED:" + selector)
    cases = ET.parse(xml).findall(".//testcase")
    actual = []
    for tc in cases:
        filename = Path(tc.attrib["file"]).as_posix()
        stem = filename[:-3].replace("/", ".")
        classname = tc.attrib["classname"]
        if classname != stem and not classname.startswith(stem + "."):
            raise ValueError("JUNIT_CLASS_MISMATCH:" + selector)
        if any(tc.find(tag) is not None for tag in ("skipped", "failure", "error")):
            raise ValueError("REQUESTED_TEST_NOT_PASSED:" + selector)
        suffix = classname[len(stem) :].replace(".", "::")
        actual.append(filename + suffix + "::" + tc.attrib["name"])
    if sorted(actual) != sorted(selected):
        raise ValueError("JUNIT_SELECTION_MISMATCH:" + selector)
    return selected


def _reusable(row, tests, hashes, source_sha):
    if not any(
        a["name"] == "authenticated_deployment_and_source"
        and a["observed"]["source_sha256"] == source_sha
        for a in row["assertions"]
    ):
        return False
    measured = [a["observed"] for a in row["assertions"] if a.get("name") == "measured_test_passed"]
    if sorted(m["test"] for m in measured) != tests or not all(
        "junit" in m and "capture" in m for m in measured
    ):
        return False
    artifacts = {a["path"]: a["sha256"] for a in row["artifacts"]}
    if not all(
        Path(path).is_file() and sha256_file(Path(path)) == sha for path, sha in artifacts.items()
    ):
        return False
    for m in measured:
        filename = m["test"].split("::", 1)[0]
        if (
            m["junit"] not in artifacts
            or m["capture"] not in artifacts
            or hashes[filename] != m["test_sha256"]
        ):
            return False
        _passed_junit(
            m["junit"], loads(Path(m["capture"]).read_bytes()), m["test"], m["returncode"]
        )
    return True


def authenticated_case_key(args, repo, source, deployment, config, secret):
    """Bind acceptance measurements to this checkout and the observed installed generation."""
    database = Path(config["state_root"]) / "state-v3.sqlite3"
    manifest = _deployment_manifest(repo, deployment, config)
    bindings = loads((Path(deployment["bundle_root"]) / "native_bindings.json").read_bytes())
    rows = _journal(database, deployment["profile_version"])
    anchors = _anchor(rows, args.anchor_capability, args.anchor_request)
    if len(anchors) != 1:
        raise ValueError("ANCHOR_REQUEST_AMBIGUOUS")
    anchor_row, anchor_request, _ = anchors[0]
    _authenticate(anchors[0], config, deployment, bindings, secret)
    runtime = loads(args.runtime_manifest_json.read_bytes())
    plugin_hash = digest({n: h for n, h in manifest["files"].items() if n.endswith(".py")})
    if runtime.get("plugin_hash") != plugin_hash:
        raise ValueError("RUNTIME_PLUGIN_MISMATCH")
    for entry in _anchor(rows, "workflow.runtime_manifest"):
        if (
            entry[1]["instance"] != anchor_request["instance"]
            or entry[1]["config_sha256"] != anchor_request["config_sha256"]
        ):
            continue
        if entry[2]["operation_result"]["api_outcome"] != "success":
            continue
        _authenticate(entry, config, deployment, bindings, secret)
        if digest(NativeCodec().decode(entry[2]["operation_result"]["result"])) == digest(runtime):
            break
    else:
        raise ValueError("SIGNED_RUNTIME_MANIFEST_REQUIRED")
    key = {
        "repo_commit": source["source_commit"],
        "server_sha256": config["server_bundle_sha256"],
        "plugin_sha256": config["plugin_bundle_sha256"],
        "config_sha256": anchor_request["config_sha256"],
        "contract_sha256": anchor_request["contract_sha256"],
        "fixture_sha256": args.fixture_sha256,
        "dependency_sha256": sha256_file(repo / "uv.lock"),
        "md_build": runtime["md_build"],
        "external_python": platform.python_version(),
        "embedded_python": runtime["python_abi"],
        "instance_generation": anchor_request["instance"]["plugin_session_nonce"],
        "source_scope": args.source_scope,
    }
    reference = {
        "source_sha256": source["content_sha256"],
        "anchor_request_id": anchor_row["id"],
        "runtime_request_id": entry[0]["id"],
        "runtime_sha256": digest(runtime),
    }
    return key, anchor_request, reference


def run(args):
    if not args.execute:
        raise ValueError("Explicit --execute required")
    repo = args.repo.resolve(strict=True)
    source = source_manifest(repo)
    if source["working_tree_dirty"]:
        raise ValueError("COMMITTED_TEST_SOURCE_REQUIRED")
    hashes = {f["path"]: f["sha256"] for f in source["files"]}
    deployment = loads(args.deployment.resolve(strict=True).read_bytes())
    config = load_bridge_config(deployment["sidecar_path"])
    secret = read_secret(config)
    key, _, reference = authenticated_case_key(args, repo, source, deployment, config, secret)
    catalog = loads((repo / "src/marvd_mcp/data/work_order_acceptance_cases.json").read_bytes())
    layers = {case["id"]: case["level"] for case in catalog["cases"]}
    store = EvidenceStore(args.evidence_root.resolve(), secret)
    invalidated = {
        identifier
        for row in store.records()
        if row.get("kind") == "invalidation"
        for identifier in row["evidence_ids"]
    }
    groups = {}
    for case_id, test_id in args.case_test:
        _test_selector(repo, test_id, hashes)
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
                and row["key"] == key
                and _reusable(row, wanted_tests, hashes, source["content_sha256"])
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
        assertions = [
            {
                "name": "authenticated_deployment_and_source",
                "passed": True,
                "observed": reference,
            }
        ]
        artifacts, commands = [], []
        for index, test_id in enumerate(test_ids):
            root = args.output_root.resolve()
            root.mkdir(parents=True, exist_ok=True)
            directory = Path(mkdtemp(prefix=f"{case_id}-{index}-", dir=root))
            xml = directory / "junit.xml"
            capture = directory / "selection.json"
            log = directory / "pytest.log"
            command = [
                sys.executable,
                "-m",
                "pytest",
                test_id,
                "-q",
                "--tb=short",
                "-o",
                "junit_family=xunit1",
                "--junitxml",
                str(xml),
                "-p",
                "scripts.closeout_pytest_capture",
            ]
            env = {
                **os.environ,
                "PYTHONPATH": os.pathsep.join([str(repo / "src"), str(repo)]),
                "MARVD_CLOSEOUT_PYTEST_REPORT": str(capture),
            }
            env.pop("PYTEST_ADDOPTS", None)
            env.pop("PYTEST_PLUGINS", None)
            completed = subprocess.run(command, cwd=repo, capture_output=True, env=env)
            log.write_bytes(completed.stdout + b"\n" + completed.stderr)
            if completed.returncode or not xml.is_file() or not capture.is_file():
                raise ValueError("PYTEST_MEASUREMENT_FAILED:" + str(log))
            passed_nodes = _passed_junit(
                xml, loads(capture.read_bytes()), test_id, completed.returncode
            )
            test_file = test_id.split("::", 1)[0]
            assertions.append(
                {
                    "name": "measured_test_passed",
                    "passed": True,
                    "observed": {
                        "test": test_id,
                        "returncode": completed.returncode,
                        "passed_nodes": passed_nodes,
                        "junit": str(xml),
                        "capture": str(capture),
                        "test_sha256": hashes[test_file],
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
            for path in (xml, capture):
                artifacts.append(
                    {"path": str(path), "verification_level": layer, "sha256": sha256_file(path)}
                )
            commands.append(
                f"cd {subprocess.list2cmdline([str(repo)])} && {subprocess.list2cmdline(command)}"
            )
            outputs.setdefault(case_id, []).append(
                {
                    "test": test_id,
                    "returncode": completed.returncode,
                    "passed_nodes": passed_nodes,
                    "log": str(log),
                }
            )
        if source_manifest(repo) != source:
            raise ValueError("TEST_SOURCE_CHANGED")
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
