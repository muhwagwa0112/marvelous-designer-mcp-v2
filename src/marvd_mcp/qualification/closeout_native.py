"""Admit original-host evidence before projecting native cases into final reports."""

from __future__ import annotations

from pathlib import Path

from ..shared.codec import loads, verify
from ..shared.config_codec import compute_config_digest, load_bridge_config, read_secret
from ..shared.protocol import InstanceIdentity
from .native_evidence import NativeValidationContext, validate_native_run
from .source_identity import file_reference


def native_record_locations(root: Path):
    many = root / "NATIVE_RECORD_LOCATIONS.json"
    if many.is_file():
        listing = loads(many.read_bytes())
        return [
            {
                "context_path": row["validation_context_path"],
                "deployment_path": row["deployment"],
                "native_run_path": row["packet_path"],
                "export_root": row["export_root"],
                "run_id": row["run_id"],
                "phase": row["phase"],
            }
            for row in listing["records"]
        ]
    single = root / "NATIVE_RECORD_LOCATION.json"
    return [loads(single.read_bytes())] if single.is_file() else []


def merge_case_results(existing, incoming):
    """Repeated capture does not multiply passes or erase a same-candidate failure."""
    by_id = {row["id"]: dict(row) for row in existing}
    for row in incoming:
        old = by_id.get(row["id"])
        combined = dict(row)
        if old and old["status"] in {"PASS", "FAIL"}:
            combined["status"] = (
                "FAIL" if "FAIL" in {old["status"], row["status"]} else row["status"]
            )
            evidence = {item["path"]: item for item in old["evidence"] + row["evidence"]}
            combined["evidence"] = list(evidence.values())
        by_id[row["id"]] = combined
    return list(by_id.values())


def admit_native_result(root: Path, pointer: dict, sealed: dict, runtime: dict):
    """The pointer locates private context; no private bytes enter the export."""
    deployment_path = Path(pointer["deployment_path"])
    if file_reference(deployment_path, root) != runtime["deployment"]:
        raise ValueError("NATIVE_DEPLOYMENT_NOT_SEALED")
    deployment = loads(deployment_path.read_bytes())
    config = load_bridge_config(Path(deployment["sidecar_path"]))
    if compute_config_digest(config) != deployment["config_sha256"]:
        raise ValueError("NATIVE_SIDECAR_CHANGED")
    secret = read_secret(config)
    context_record = loads(Path(pointer["context_path"]).read_bytes())
    envelope = context_record["context_envelope"]
    if envelope.get("kind") != "native_admission_context" or not verify(envelope, secret):
        raise ValueError("NATIVE_CONTEXT_AUTHENTICATION_FAILED")
    fields = dict(envelope["context"])
    for key, value in (
        ("source_commit", sealed["source_commit"]),
        ("source_content_manifest_sha256", sealed["content_sha256"]),
        ("execution_inputs_sha256", runtime["execution_inputs_sha256"]),
        ("candidate_id", runtime["candidate_id"]),
        ("runtime_fingerprint", runtime["runtime_fingerprint"]),
    ):
        if fields.get(key) != value:
            raise ValueError("NATIVE_CANDIDATE_BINDING_MISMATCH:" + key)
    fields["secret"] = secret
    fields["instance"] = InstanceIdentity.from_mapping(fields["instance"])
    context = NativeValidationContext(**fields)
    source = Path(pointer["native_run_path"])
    export_root = Path(pointer["export_root"])
    native = validate_native_run(source, export_root=export_root, context=context)
    context_ref = native.get("validation_context_ref")
    if not context_ref or file_reference(Path(pointer["context_path"]), export_root) != context_ref:
        raise ValueError("NATIVE_CONTEXT_REFERENCE_MISMATCH")
    # A moved export may be admitted on the original host, but is never re-execution.
    if native["run_id"] != pointer["run_id"]:
        raise ValueError("NATIVE_RUN_ID_MISMATCH")
    proof = file_reference(source, root)
    rows = [
        {
            "id": row["case_id"],
            "status": "PASS" if row["passed"] else "FAIL",
            "evidence": [proof],
            "reason": "Original-host authenticated case observations",
            "execution_origin": "recorded_replay",
            "native_executed_now": False,
            "observed_run_id": native["run_id"],
        }
        for row in native["cases"]
    ]
    return native, rows


def project_shared_requirements(native, proof):
    """Only requirements wholly proved by an admitted case are projected.

    Tamper, missing-receipt, save and rename fault variants and full transport
    scenarios retain separate entries; a nearby pass cannot fulfil them.
    """
    cases = {r["case_id"]: r for r in native["cases"]}
    predicates = {
        "FC-033": ("RW-049", ("raw_reopen_before_supplement",)),
        "FC-034": ("RW-049", ("rename_persisted", "assignment_persisted", "source_unchanged")),
        "FC-038": (
            "RW-050",
            ("scene_matches", "document_matches", "instance_matches", "source_unchanged"),
        ),
        "FC-041": ("RW-052", ("postcondition", "applied_effect", "projection_gap")),
        "FC-044": ("RW-051", ("stdio_client_exited", "job_completed", "two_reads_identical")),
    }
    rows = []
    for case, (native_id, keys) in predicates.items():
        row = cases.get(native_id)
        if row is not None:
            passed = row["passed"] and all(row["actual"].get(key) is True for key in keys)
            rows.append(
                {
                    "id": case,
                    "status": "PASS" if passed else "FAIL",
                    "evidence": [proof],
                    "reason": "Shared requirement proved by authenticated " + native_id,
                }
            )
    late = cases.get("RW-052")
    if late:
        case_id = {"rename": "FC-039", "save": "FC-040"}.get(late["actual"].get("mutation_kind"))
        if case_id:
            rows.append(
                {
                    "id": case_id,
                    "status": "PASS" if late["passed"] else "FAIL",
                    "evidence": [proof],
                    "reason": "Authenticated mutation projection gap variant",
                }
            )
    return rows
