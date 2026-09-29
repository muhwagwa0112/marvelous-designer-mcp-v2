"""Produce F06 proof from this run's actual v4 journal, never caller-authored pins.

All database access is read-only. Original command/receipt bytes are preserved;
this module never signs native data or writes to the execution database.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

from marvd_mcp.qualification.native_evidence import NativeValidationContext
from marvd_mcp.qualification.source_identity import (
    content_digest,
    execution_inputs,
    require_same_content,
    source_manifest,
)
from marvd_mcp.qualification.surface_scope import SURFACE_CASE_STAGES, qualify_surface_proof
from marvd_mcp.shared.codec import NativeCodec, digest, sign, verify
from marvd_mcp.shared.command_v4 import parse_command, parse_strict_json, validate_receipt_v4
from marvd_mcp.shared.config_codec import compute_config_digest, load_bridge_config, read_secret
from marvd_mcp.shared.protocol import InstanceIdentity

STAGE_SCENARIOS = {
    "FC-049": {"garment": ("garment", "fabric", "outline")},
    "FC-050": {"simulation": ("simulation", "recording"), "recording": ("animation", "recording")},
    "FC-051": {name: (name,) for name in ("trim", "graphic", "stitch", "retopology")},
    "FC-052": {
        **{name: ("export_" + name,) for name in ("obj", "fbx", "usd")},
        "cache": ("animation",),
    },
}
VALUE_ROOTS = (("native_return",), ("postcondition",), ("native_return", "postcondition"))


def sha(data):
    return hashlib.sha256(data).hexdigest()


def verify_capture_publication(raw, *, secret, expected_identity, read_evidence):
    """Authenticate original-host publication before trusting any projection pins.

    Return cached, hash-verified bytes so later semantic validation cannot reread
    caller-edited evidence after checking the signed index. This is not native wire.
    """
    publication = dict(parse_strict_json(raw))
    if (
        publication.get("kind") != "surface_capture"
        or publication.get("schema_version") != 1
        or not verify(publication, secret)
    ):
        raise ValueError("SURFACE_CAPTURE_SIGNATURE_INVALID")
    for key, expected in expected_identity.items():
        if publication.get(key) != expected:
            raise ValueError("SURFACE_CAPTURE_IDENTITY_MISMATCH:" + key)
    refs = publication.get("evidence_refs")
    if (
        not isinstance(refs, list)
        or not refs
        or digest(refs) != publication.get("evidence_refs_sha256")
    ):
        raise ValueError("SURFACE_CAPTURE_INDEX_INVALID")
    cache = {}
    indexed = {}
    for ref in refs:
        if (
            type(ref) is not dict
            or set(ref) != {"path", "sha256", "size"}
            or type(ref["size"]) is not int
        ):
            raise ValueError("SURFACE_CAPTURE_REF_INVALID")
        name = ref["path"]
        if name in cache:
            raise ValueError("SURFACE_CAPTURE_DUPLICATE_REF")
        data = read_evidence(name)
        if len(data) != ref["size"] or sha(data) != ref["sha256"]:
            raise ValueError("SURFACE_CAPTURE_EVIDENCE_CHANGED:" + name)
        cache[name], indexed[name] = data, ref
    for field in ("proof_file_ref", "validation_file_ref", "qualified_cases_file_ref"):
        ref = publication.get(field)
        if not isinstance(ref, dict) or indexed.get(ref.get("path")) != ref:
            raise ValueError("SURFACE_CAPTURE_DOCUMENT_NOT_INDEXED:" + field)
    proof = dict(parse_strict_json(cache[publication["proof_file_ref"]["path"]]))
    pin = dict(parse_strict_json(cache[publication["validation_file_ref"]["path"]]))
    for key in (
        "run_id",
        "candidate_id",
        "source_commit",
        "source_content_manifest_sha256",
        "execution_inputs_sha256",
        "runtime_fingerprint",
    ):
        if proof.get(key) != publication.get(key) or pin.get(key) != publication.get(key):
            raise ValueError("SURFACE_CAPTURE_DOCUMENT_IDENTITY_MISMATCH:" + key)
    if pin.get("authority_root") != publication.get("authority_root") or pin.get(
        "instance"
    ) != publication.get("instance"):
        raise ValueError("SURFACE_CAPTURE_NATIVE_SCOPE_MISMATCH")
    return publication, proof, pin, cache


def read_pinned(entry):
    if type(entry) is not dict or set(entry) != {"path", "sha256"}:
        raise ValueError("SURFACE_HASH_BOUND_FILE_REQUIRED")
    path = Path(entry["path"]).resolve(strict=True)
    raw = path.read_bytes()
    if sha(raw) != entry["sha256"]:
        raise ValueError("SURFACE_INPUT_CHANGED:" + str(path))
    return dict(parse_strict_json(raw))


def load_sealed_candidate(inputs, repo):
    """No session/bootstrap/UI: read the existing seal, sidecar and original key."""
    runtime = read_pinned(inputs["runtime_manifest"])
    if (
        content_digest({k: v for k, v in runtime.items() if k != "candidate_id"})
        != runtime["candidate_id"]
        or runtime["candidate_id"] != inputs["candidate_id"]
    ):
        raise ValueError("SURFACE_CANDIDATE_SEAL_INVALID")
    expected_source = read_pinned(inputs["source_manifest"])
    actual_source = source_manifest(Path(repo))
    require_same_content(expected_source, actual_source)
    if (
        runtime["source_commit"] != actual_source["source_commit"]
        or runtime["source_content_manifest_sha256"] != actual_source["content_sha256"]
        or runtime["execution_inputs_sha256"] != verify_execution_inputs(inputs, actual_source)
    ):
        raise ValueError("SURFACE_SEALED_SOURCE_BINDING_MISMATCH")
    deployment = read_pinned(inputs["deployment"])
    if inputs["deployment"]["sha256"] != runtime["deployment"]["sha256"]:
        raise ValueError("SURFACE_DEPLOYMENT_BINDING_MISMATCH")
    config = load_bridge_config(deployment["sidecar_path"])
    launch = read_pinned(inputs["launch_receipt"])
    if launch.get("candidate_id") != runtime["candidate_id"] or launch.get("pid") != inputs["pid"]:
        raise ValueError("SURFACE_LAUNCH_BINDING_MISMATCH")
    return {
        "runtime": runtime,
        "source": expected_source,
        "launch": launch,
        "config": config,
        "config_sha256": compute_config_digest(config),
        "secret": read_secret(config),
        "database": Path(config["state_root"]) / "state-v3.sqlite3",
    }


def verify_execution_inputs(inputs, source):
    if "execution_input_manifest" not in inputs:
        return execution_inputs(source)["content_sha256"]
    manifest = read_pinned(inputs["execution_input_manifest"])
    if content_digest(manifest["files"]) != manifest["content_sha256"]:
        raise ValueError("SURFACE_EXECUTION_MANIFEST_INVALID")
    source_rows = {p["path"]: p for p in source["files"]}
    entries = {p["path"]: p for p in manifest["files"]}
    if len(entries) != len(manifest["files"]) or any(
        entries.get(k) != v for k, v in source_rows.items()
    ):
        raise ValueError("SURFACE_EXECUTION_SOURCE_CHANGED")
    root = Path(inputs["sealed_root"]).resolve(strict=True)
    for name, item in entries.items():
        if name in source_rows:
            continue
        path = (root / name).resolve(strict=True)
        if not path.is_relative_to(root):
            raise ValueError("SURFACE_EXECUTION_INPUT_ESCAPE")
        raw = path.read_bytes()
        if len(raw) != item["size"] or sha(raw) != item["sha256"]:
            raise ValueError("SURFACE_EXECUTION_INPUT_CHANGED:" + name)
    return manifest["content_sha256"]


def journal_rows(database):
    """Only public native wire columns are read; no migration or DB copy."""
    database = Path(database)
    if not database.exists():
        return {}
    connection = None
    try:
        connection = sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
        connection.row_factory = sqlite3.Row
        tables = {
            r[0] for r in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        if not {"commands_v4", "receipts_v4"} <= tables:
            return {}
        return {
            r["request_id"]: dict(r)
            for r in connection.execute(
                "SELECT c.request_id,c.raw_bytes,c.command_sha256,c.job_id,"
                "r.receipt_json,r.conflicting "
                "FROM commands_v4 c LEFT JOIN receipts_v4 r ON r.request_id=c.request_id"
            )
        }
    except sqlite3.Error as error:
        raise ValueError("SURFACE_V4_JOURNAL_UNREADABLE:" + str(error)) from error
    finally:
        if connection is not None:
            connection.close()


def correlation_ids(value):
    request_ids, job_ids = set(), set()

    def visit(item):
        if isinstance(item, dict):
            if type(item.get("request_id")) is str:
                request_ids.add(item["request_id"])
            if type(item.get("job_id")) is str:
                job_ids.add(item["job_id"])
            for child in item.values():
                visit(child)
        elif isinstance(item, list):
            for child in item:
                visit(child)

    visit(value)
    return request_ids, job_ids


class CurrentRunEvidence:
    def __init__(
        self,
        inputs,
        repo,
        output_root,
        run_id,
        *,
        observe_host,
        load_candidate=load_sealed_candidate,
    ):
        self.inputs, self.repo, self.run_id = inputs, Path(repo), run_id
        self.sealed = load_candidate(inputs, self.repo)
        self.root = Path(output_root) / "native-proof"
        self.root.mkdir(parents=True, exist_ok=False)
        self.observe_host = observe_host
        self.instance = None
        self.captures = []
        self.initial_ids = set(journal_rows(self.sealed["database"]))

    def save(self, name, data):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            if path.read_bytes() != data:
                raise ValueError("SURFACE_IMMUTABLE_PROOF_CONFLICT")
        else:
            with path.open("xb") as stream:
                stream.write(data)
        return {"path": name, "sha256": sha(data), "size": len(data)}

    def save_json(self, name, value):
        return self.save(
            name, json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2).encode("utf-8")
        )

    def begin(self, scenario):
        ownership = self.observe_host(self.inputs)
        return {
            "scenario": scenario["id"],
            "before_ids": set(journal_rows(self.sealed["database"])),
            "host_before": ownership,
        }

    def finish(self, token, run, scenario_root):
        host_after = self.observe_host(self.inputs)
        if token["host_before"]["proof"] != host_after["proof"]:
            raise ValueError("SURFACE_HOST_CHANGED_DURING_SCENARIO")
        raw_journal = Path(scenario_root) / "mcp-calls.json"
        artifacts = [run]
        if raw_journal.is_file():
            artifacts.append(json.loads(raw_journal.read_text(encoding="utf-8")))
        request_ids, job_ids = correlation_ids(artifacts)
        rows = journal_rows(self.sealed["database"])
        fresh = set(rows) - token["before_ids"] - self.initial_ids
        selected = [
            rows[rid]
            for rid in sorted(fresh)
            if rid in request_ids or rows[rid]["job_id"] in job_ids
        ]
        capture = {
            "scenario": token["scenario"],
            "completed": run.get("status") == "OBSERVED_UNQUALIFIED",
            "host_before": token["host_before"],
            "host_after": host_after,
            "pairs": [],
            "gaps": [],
        }
        scenario_report = run.get("raw", {}).get("result")
        if isinstance(scenario_report, dict) and str(
            scenario_report.get("scenario_profile", "")
        ).startswith("final."):
            capture["scenario_report"] = self.save_json(
                "scenarios/" + token["scenario"] + ".json", scenario_report
            )
            available = set(scenario_report.get("surface_observations", {}))
            available.update(
                k
                for k in ("relations_before", "relations_after")
                if scenario_report.get(k) is not None
            )
            if scenario_report.get("simulation_native_chunks"):
                available.update(("completed_steps", "simulation_states"))
            capture["derived_fields"] = sorted(available)
        for row in selected:
            rid = row["request_id"]
            if row["conflicting"] or not row["receipt_json"]:
                capture["gaps"].append("CONFLICTING_OR_MISSING_RECEIPT:" + rid)
                continue
            command_bytes = bytes(row["raw_bytes"])
            wire = parse_strict_json(command_bytes)
            instance = InstanceIdentity.from_mapping(wire["instance"])
            launch = self.sealed["launch"]
            if any(
                launch.get(k) != v
                for k, v in {
                    "pid": instance.pid,
                    "creation_time": instance.process_created_at,
                    "exe_sha256": instance.executable_identity,
                }.items()
            ):
                raise ValueError("SURFACE_COMMAND_NOT_OWNED_HOST")
            if self.instance is not None and instance != self.instance:
                raise ValueError("SURFACE_PLUGIN_INSTANCE_CHANGED")
            self.instance = instance
            command = parse_command(
                wire,
                self.sealed["secret"],
                instance=instance,
                authority_root=self.inputs["authority_root"],
                authorize_entry=False,
            )
            if (
                command.command_sha256 != row["command_sha256"]
                or command.request_view["config_sha256"] != self.sealed["config_sha256"]
            ):
                raise ValueError("SURFACE_JOURNAL_COMMAND_CONFIG_MISMATCH")
            receipt_bytes = row["receipt_json"].encode("utf-8")
            receipt = validate_receipt_v4(
                parse_strict_json(receipt_bytes),
                command,
                secret=self.sealed["secret"],
                physical_instance_key=instance.key,
                plugin_nonce=instance.plugin_session_nonce,
            )
            pair = {
                "command": self.save("commands/" + rid + ".json", command_bytes),
                "receipt": self.save("receipts/" + rid + ".json", receipt_bytes),
                "command_sha256": command.command_sha256,
                "capability_id": command.request_view["operation"]["capability_id"],
                "config_sha256": command.request_view["config_sha256"],
                "job_id": command.fence.job_id,
                "decoded": NativeCodec().decode(receipt["operation_result"]["result"]),
                "artifacts": [],
            }
            for artifact in receipt["artifacts"]:
                path = Path(artifact["path"]).resolve(strict=True)
                allowed = [Path(p).resolve() for p in self.sealed["config"]["artifact_roots"]]
                if not any(path.is_relative_to(p) for p in allowed):
                    raise ValueError("SURFACE_NATIVE_ARTIFACT_OUTSIDE_APPROVED_ROOTS")
                data = path.read_bytes()
                if sha(data) != artifact["sha256"]:
                    raise ValueError("SURFACE_NATIVE_ARTIFACT_CHANGED")
                ref = self.save("artifacts/" + sha(data) + path.suffix, data)
                ref["original_path"] = artifact["path"]
                pair["artifacts"].append(ref)
            consumer = run.get("raw", {}).get("consumer")
            if isinstance(consumer, dict) and consumer.get("state") == "passed":
                matching = [
                    a for a in pair["artifacts"] if a["sha256"] == consumer.get("artifact_sha256")
                ]
                if len(matching) == 1:
                    report_path = Path(scenario_root) / "consumer-reopen.json"
                    report_bytes = report_path.read_bytes()
                    if dict(parse_strict_json(report_bytes)) != consumer:
                        raise ValueError("SURFACE_CONSUMER_REPORT_CHANGED")
                    response_path = Path(consumer["evidence_path"]).resolve(strict=True)
                    if not response_path.is_relative_to(Path(scenario_root).resolve() / "consumer"):
                        raise ValueError("SURFACE_CONSUMER_RESPONSE_OUTSIDE_RUN")
                    response_bytes = response_path.read_bytes()
                    if sha(response_bytes) != consumer["response_sha256"]:
                        raise ValueError("SURFACE_CONSUMER_RESPONSE_CHANGED")
                    pair["host_consumer"] = {
                        "consumer": self.save("consumers/" + rid + "-report.json", report_bytes),
                        "response": self.save(
                            "consumers/" + rid + "-response.json", response_bytes
                        ),
                        "artifact_path": matching[0]["original_path"],
                    }
            capture["pairs"].append(pair)
        if not selected:
            capture["gaps"].append("NO_NEW_SCENARIO_CORRELATED_V4_COMMANDS")
        self.save_json("captures/" + token["scenario"] + ".json", capture)
        self.captures.append(capture)
        return {
            "captured_requests": [p["command"]["path"] for p in capture["pairs"]],
            "gaps": capture["gaps"],
        }

    def projections(self, pair, fields):
        """Only documented fixed roots; don't recursively hunt for success-shaped data."""
        found = []
        for field in sorted(fields):
            matches = []
            for path in VALUE_ROOTS:
                value = pair["decoded"]
                for key in path:
                    value = value.get(key) if isinstance(value, dict) else None
                if isinstance(value, dict) and field in value:
                    matches.append({"target": field, "source": "result", "path": [*path, field]})
            for artifact in pair["artifacts"]:
                if Path(artifact["original_path"]).suffix.lower() != ".json":
                    continue
                try:
                    value = parse_strict_json((self.root / artifact["path"]).read_bytes())
                except ValueError:
                    continue
                if field in value:
                    matches.append(
                        {
                            "target": field,
                            "source": "artifact",
                            "path": [field],
                            "artifact_path": artifact["original_path"],
                        }
                    )
            if (
                not matches
                and "host_consumer" in pair
                and field in {"obj", "fbx", "usd", "samples", "cache_frames"}
            ):
                consumer = pair["host_consumer"]
                report = parse_strict_json((self.root / consumer["consumer"]["path"]).read_bytes())
                fmt = report.get("measurements", {}).get("format")
                if field == fmt or (
                    field in {"samples", "cache_frames"} and report.get("time_samples")
                ):
                    matches.append(
                        {"target": field, "source": "host_consumer", "path": [], **consumer}
                    )
            if len(matches) == 1:
                found.extend(matches)
            elif not matches and isinstance(pair["decoded"], dict):
                post = pair["decoded"].get("postcondition", {})
                expected = {
                    "graphic": "graphic_item_added",
                    "trim": "trim_style_imported",
                    "stitch": "segment_topstitch_added",
                }
                if (
                    field in expected
                    and post.get("domain") == field
                    and post.get("adapter") == expected[field]
                ):
                    found.append({"target": field, "source": "native_primitive", "path": []})
        return found

    def finalize(self):
        # Another worker editing executable/authority inputs invalidates this seal.
        require_same_content(self.sealed["source"], source_manifest(self.repo))
        if "execution_input_manifest" in self.inputs and (
            verify_execution_inputs(self.inputs, self.sealed["source"])
            != self.sealed["runtime"]["execution_inputs_sha256"]
        ):
            raise ValueError("SURFACE_EXECUTION_INPUT_CHANGED_DURING_RUN")
        runtime = self.sealed["runtime"]
        identity = {
            key: runtime[key]
            for key in (
                "candidate_id",
                "source_commit",
                "runtime_fingerprint",
                "source_content_manifest_sha256",
                "execution_inputs_sha256",
            )
        }
        proof = {**identity, "run_id": self.run_id, "execution_origin": "live", "cases": []}
        bindings, command_hashes, gaps = {}, {}, []
        for case, stages in SURFACE_CASE_STAGES.items():
            proof_row = {"case_id": case, "stages": {}}
            bindings[case], command_hashes[case] = {}, []
            for stage, fields in stages.items():
                candidates = [
                    c
                    for c in self.captures
                    if c["completed"] and c["scenario"] in STAGE_SCENARIOS[case][stage]
                ]
                chosen = None
                for capture in candidates:
                    if capture.get("scenario_report") and fields <= set(
                        capture.get("derived_fields", [])
                    ):
                        pins, pairs, artifacts = [], [], {}
                        for index, pair in enumerate(capture["pairs"]):
                            projection = (
                                [
                                    {
                                        "target": field,
                                        "source": "final_scenario",
                                        "path": [field],
                                        "report": capture["scenario_report"],
                                    }
                                    for field in sorted(fields)
                                ]
                                if index == 0
                                else []
                            )
                            pins.append(
                                {
                                    k: pair[k]
                                    for k in (
                                        "command_sha256",
                                        "capability_id",
                                        "config_sha256",
                                        "job_id",
                                    )
                                }
                                | {"projections": projection}
                            )
                            pairs.append({k: pair[k] for k in ("command", "receipt")})
                            artifacts.update({a["original_path"]: a for a in pair["artifacts"]})
                        if pairs:
                            chosen = (pairs, pins, artifacts)
                            break
                    pairs, pins, covered, artifacts = [], [], set(), {}
                    ambiguous = False
                    for pair in capture["pairs"]:
                        projections = self.projections(pair, fields)
                        targets = {p["target"] for p in projections}
                        if covered & targets:
                            ambiguous = True
                        covered |= targets
                        if not projections:
                            continue
                        pins.append(
                            {
                                k: pair[k]
                                for k in (
                                    "command_sha256",
                                    "capability_id",
                                    "config_sha256",
                                    "job_id",
                                )
                            }
                            | {"projections": projections}
                        )
                        pairs.append({k: pair[k] for k in ("command", "receipt")})
                        artifacts.update({a["original_path"]: a for a in pair["artifacts"]})
                    if covered == fields and not ambiguous:
                        chosen = (pairs, pins, artifacts)
                        break
                if chosen is None:
                    available = set()
                    for capture in candidates:
                        available.update(capture.get("derived_fields", []))
                        for pair in capture["pairs"]:
                            available.update(p["target"] for p in self.projections(pair, fields))
                    gaps.append(
                        {
                            "case_id": case,
                            "stage": stage,
                            "reason": (
                                "STAGE_TYPED_OBSERVATION_ADAPTER_INCOMPLETE_OR_AMBIGUOUS"
                                if candidates
                                else "NO_COMPLETED_CURRENT_SCENARIO"
                            ),
                            "missing_fields": sorted(fields - available),
                            "capture_gaps": [g for c in candidates for g in c["gaps"]],
                            "scenario_adapters": list(STAGE_SCENARIOS[case][stage]),
                        }
                    )
                    continue
                pairs, pins, artifacts = chosen
                proof_row["stages"][stage] = {
                    "commands": pairs,
                    "artifacts": list(artifacts.values()),
                }
                bindings[case][stage] = pins
                command_hashes[case].extend(p["command_sha256"] for p in pins)
            command_hashes[case] = sorted(set(command_hashes[case]))
            proof["cases"].append(proof_row)
        proof_ref = self.save_json("surface-proof.json", proof)
        pin = {
            **identity,
            "run_id": self.run_id,
            "instance": self.instance.to_dict() if self.instance else None,
            "authority_root": self.inputs["authority_root"],
            "command_sha256_by_case": command_hashes,
            "stage_bindings": bindings,
        }
        validation_ref = self.save_json("surface-validation.json", pin)
        self.save_json("adapter-gaps.json", gaps)
        if self.instance is None:
            cases = {
                case: {
                    "status": "UNQUALIFIED",
                    "authenticity_verified": False,
                    "observations_passed": False,
                    "reason": "NO_CURRENT_RUN_AUTHENTICATED_NATIVE_INSTANCE",
                    "adapter_gaps": [g for g in gaps if g["case_id"] == case],
                }
                for case in SURFACE_CASE_STAGES
            }
        else:
            context = NativeValidationContext(
                **{
                    k: pin[k]
                    for k in (
                        "run_id",
                        "candidate_id",
                        "source_commit",
                        "runtime_fingerprint",
                        "authority_root",
                        "source_content_manifest_sha256",
                        "execution_inputs_sha256",
                        "command_sha256_by_case",
                    )
                },
                instance=self.instance,
                secret=self.sealed["secret"],
            )
            cases = qualify_surface_proof(
                proof,
                context=context,
                stage_bindings=bindings,
                read_evidence=lambda path: (self.root / path).read_bytes(),
            )
        for case, result in cases.items():
            result.update(
                evidence_export_root=str(self.root),
                producer="current_run_v4_journal",
                adapter_gaps=[g for g in gaps if g["case_id"] == case],
            )
        qualified_ref = self.save_json("qualified-cases.json", cases)
        refs = []
        for path in sorted(self.root.rglob("*")):
            if path.is_file():
                if path.is_symlink() or not path.resolve().is_relative_to(self.root.resolve()):
                    raise ValueError("SURFACE_CAPTURE_FILE_ESCAPE")
                raw = path.read_bytes()
                refs.append(
                    {
                        "path": path.relative_to(self.root).as_posix(),
                        "sha256": sha(raw),
                        "size": len(raw),
                    }
                )
        publication = {
            "kind": "surface_capture",
            "schema_version": 1,
            **identity,
            "run_id": self.run_id,
            "authority_root": pin["authority_root"],
            "instance": pin["instance"],
            "proof_file_ref": proof_ref,
            "validation_file_ref": validation_ref,
            "qualified_cases_file_ref": qualified_ref,
            "evidence_refs": refs,
            "evidence_refs_sha256": digest(refs),
        }
        publication["signature"] = sign(publication, self.sealed["secret"])
        capture_ref = self.save_json("surface-capture.json", publication)
        # Copy only replay inputs, never self.sealed or its deployment secret.
        names = (
            "candidate_id",
            "pid",
            "authority_root",
            "runtime_manifest",
            "source_manifest",
            "execution_input_manifest",
            "sealed_root",
            "deployment",
            "launch_receipt",
        )
        replay = {k: self.inputs[k] for k in names if k in self.inputs}
        replay.update(surface_evidence_root=str(self.root.resolve()), surface_run_id=self.run_id)
        for key, ref in (
            ("surface_capture", capture_ref),
            ("surface_proof", proof_ref),
            ("surface_validation", validation_ref),
        ):
            replay[key] = {
                "path": str((self.root / ref["path"]).resolve()),
                "sha256": ref["sha256"],
            }
        self.save_json("replay-inputs.json", replay)
        self.replay_inputs_path = str((self.root / "replay-inputs.json").resolve())
        for result in cases.values():
            result.update(
                replay_inputs_path=self.replay_inputs_path,
                capture_publication=str(self.root / "surface-capture.json"),
            )
        return cases
