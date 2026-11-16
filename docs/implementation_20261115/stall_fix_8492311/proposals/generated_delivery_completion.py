"""UNAPPLIED proposal for src/marvd_mcp/generated_delivery_completion.py.

Concrete output-plan lowering, borrowed ExportRunner execution and terminal
projection. FINAL_DELIVERY_COMPLETION.md specifies the necessary parent journal,
policy and installed semantic-source edits. This module is not an installed
source and must not be exposed as a JSON-to-qualification MCP endpoint.
"""
from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
from dataclasses import asdict, dataclass, replace
import hashlib
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from .adapters.export import compile_export_options, export_operation
from .artifacts.paths import InspectionLimits, checked_path, file_record
from .generated_candidates import EvidenceRejected, FinalEvidence
from .presets.export_profiles import ExportProfile, ReviewedExportBinding
from .scene.snapshots import ObservedSnapshot
from .shared.codec import canonical_bytes, digest, loads
from .workflows.export import ExportRunner, _json_value


def _require(condition, reason):
    if not condition:
        raise EvidenceRejected(reason)


@dataclass(frozen=True)
class PreparedOutputs:
    plan_json: str
    profiles: dict
    bindings: dict

    def plan(self):
        return loads(self.plan_json)


def prepare_outputs(selection, output_profile, *, profiles, bindings,
                    native_bindings, runtime_fingerprint, output_root):
    """SDK-free lowering from the authenticated selection and installed profiles.

    Persist the returned plan and its digest in the finalizer child request
    BEFORE issuing its policy. Profiles/bindings are installed Python objects.
    """
    output = output_profile.model_dump(mode="json")
    _require(digest(output) == selection["output_profile_sha256"],
             "GENERATED_OUTPUT_PROFILE_CHANGED")
    formats = tuple(output_profile.formats)
    _require(list(formats) == selection["requested_formats"]
             and output_profile.editable_project is True
             and output_profile.require_consumer == selection["require_consumer"]
             and output_profile.consumer_id == selection["consumer_id"],
             "GENERATED_REQUESTED_OUTPUTS_CHANGED")
    root = checked_path(Path(output_root), tuple(Path(p) for p in
                        selection["worker_scope"]["output_roots"]))
    _require(root.is_dir() and bool(runtime_fingerprint),
             "GENERATED_DELIVERY_OUTPUT_ROOT_REQUIRED")
    _require(not formats or output_profile.mesh_quality is not None,
             "GENERATED_OUTPUT_QUALITY_PROFILE_REQUIRED")
    quality = output_profile.mesh_quality.to_runtime_profile() if formats else None
    effective, entries = {}, {}
    for format in formats:
        profile, binding = profiles.get(format), bindings.get(format)
        _require(isinstance(profile, ExportProfile)
                 and isinstance(binding, ReviewedExportBinding)
                 and profile.format == format and profile.animation_scope == "none"
                 and profile.options.get("bExportGarment") is True
                 and profile.options.get("bExportAvatar") is False,
                 "GENERATED_INSTALLED_EXPORT_PROFILE_REQUIRED:" + format)
        if output_profile.require_consumer:
            _require(profile.required_level == "consumer"
                     and profile.consumer_id == output_profile.consumer_id,
                     "GENERATED_REQUESTED_CONSUMER_PROFILE_REQUIRED")
            profile = replace(profile, quality=quality)
        else:
            profile = replace(profile, quality=quality,
                required_level="dependency_closure", consumer_id=None,
                consumer_expectation=None)
        options = compile_export_options(profile, binding,
                                         runtime_fingerprint=runtime_fingerprint)
        export_id = str(uuid5(NAMESPACE_URL,
            "marvd:generated-final-export:" + selection["finalize_action_id"] + ":" + format))
        # Exact layout of artifacts.staging.create_staging_dir at the base SHA.
        filename = profile.expected_files[0]
        destination = root / ("export-" + export_id) / filename
        operation = export_operation(profile, destination, options)
        native = native_bindings.get(operation["capability_id"])
        _require(type(native) is dict and not set(native["effects"]) & {"destructive", "external"},
                 "GENERATED_EXPORT_NATIVE_BINDING_REQUIRED")
        entries[format] = {"export_id": export_id, "filename": filename,
            "operation": operation, "native_binding_sha256": digest(native),
            "profile_sha256": digest(_json_value(asdict(profile))),
            "consumer_id": profile.consumer_id,
            "required_level": profile.required_level}
        effective[format] = profile
    plan = {"contract": "generated_final_output_plan_v1",
        "finalize_action_id": selection["finalize_action_id"],
        "selected_project_sha256": selection["selected_project_sha256"],
        "worker_scope_sha256": selection["worker_scope_sha256"],
        "output_profile_sha256": selection["output_profile_sha256"],
        "runtime_fingerprint": runtime_fingerprint, "output_root": str(root),
        "exports": entries, "require_consumer": selection["require_consumer"],
        "consumer_id": selection["consumer_id"]}
    return PreparedOutputs(canonical_bytes(plan).decode("utf-8"), effective,
                           {format: bindings[format] for format in formats})


def _read_native_receipt(bridge, request_id, instance):
    """New private reader of the original signed InstanceCoordinator records."""
    from .shared.protocol import InstanceIdentity, validate_request, validate_receipt
    from .state.coordinator import InstanceCoordinator

    journal = InstanceCoordinator(bridge.database).get_request(request_id)
    request = validate_request(journal["payload"], bridge.secret,
                               instance=InstanceIdentity.from_mapping(instance))
    _require(journal["state"] == "responded" and journal["receipt"] is not None
             and request["request_id"] == request_id
             and request["config_sha256"] == bridge.config_sha256,
             "GENERATED_FINAL_NATIVE_JOURNAL_REQUIRED")
    receipt = validate_receipt(journal["receipt"], request, bridge.secret)
    native = receipt["operation_result"]
    _require(native["transport_state"] == "responded"
             and native["api_outcome"] == "success"
             and native["postcondition_state"] == "passed"
             and native["effect_state"] == "applied"
             and native["native_started"] is True
             and native["evidence_origin"] == "md_native",
             "GENERATED_FINAL_NATIVE_RESULT_UNCONFIRMED")
    return request, receipt


def _require_native_projection(projected, native):
    """Compare native fields, allowing the existing transport metadata projection."""
    _require(type(projected) is dict and all(
        canonical_bytes(projected.get(field)) == canonical_bytes(native.get(field))
        for field in ("request_id", "transport_state", "api_outcome", "postcondition_state",
                      "effect_state", "native_started", "evidence_origin", "result", "artifacts",
                      "native_call_budget")), "GENERATED_FINAL_NATIVE_PROJECTION_CHANGED")


def _require_selected_reopen(session, grant, *, catalogue=None):
    """New export-admission check of the recorded real reopen and current epoch.

    Called only with validated_grant(session); no generation is fabricated or
    changed here. NativeSession.call still observes and guards the actual path.
    """
    from .broker.documents import normalize_path
    from .adapters.project import compile_open_project
    from .native_runtime import NativeSession
    from .shared.call_binding import normalize_call
    from .shared.codec import NativeCodec

    _require(type(session) is NativeSession
             and canonical_bytes((session.bridge.job_context or {}).get("policy_grant"))
                 == canonical_bytes(grant), "GENERATED_FINALIZER_REAL_SESSION_REQUIRED")
    selection = grant["generated_selected_reopen"]
    with session.bridge.database.connection() as db:
        row = db.execute("SELECT * FROM generated_selected_reopens WHERE action_id=? AND job_id=?",
            (selection["finalize_action_id"], grant["job_id"])).fetchone()
    _require(row is not None and row["state"] == "reopened_pending_semantics"
             and row["grant_sha256"] == digest(grant) and row["result_json"] is not None,
             "GENERATED_FINALIZER_REOPEN_RECORD_REQUIRED")
    payload, reopened = loads(bytes(row["payload_json"])), loads(bytes(row["result_json"]))
    current = {"document_id": session.document_id, "generation": session.document_generation}
    previous = selection["initial_document"]
    _require(payload["selection"] == selection and payload["initial_document"] == previous
             and reopened["finalize_action_id"] == selection["finalize_action_id"]
             and reopened["selection_sha256"] == digest(selection)
             and reopened["previous_document"] == previous and reopened["current_document"] == current
             and current["document_id"] == previous["document_id"]
             and current["generation"] == previous["generation"] + 1,
             "GENERATED_FINALIZER_REOPEN_DOCUMENT_CHANGED")
    request, receipt = _read_native_receipt(session.bridge,
        reopened["reopen_receipt"]["request_id"], selection["worker_instance"])
    _require_native_projection(reopened["reopen_receipt"], receipt["operation_result"])
    actual = loads(canonical_bytes(request["operation"]))
    actual["kwargs"].pop("__marvd_guard_v3", None)
    operation = compile_open_project(selection["verifier_local_path"])
    _require(canonical_bytes(payload["operation"]) == canonical_bytes(operation),
             "GENERATED_FINALIZER_REOPEN_OPERATION_CHANGED")
    expected = normalize_call(operation, session.binding(operation))
    _require(canonical_bytes(actual) == canonical_bytes(expected)
             and request["document_id"] == previous["document_id"]
             and request["native_call_budget"]["parent_job_id"] == grant["job_id"]
             and request["native_call_budget"]["parent_limit"] == selection["native_reservation"],
             "GENERATED_FINALIZER_REOPEN_RECEIPT_SCOPE_CHANGED")
    decoded = NativeCodec().decode(receipt["operation_result"]["result"])
    observed_path = decoded.get("postcondition", {}).get("active_path") if type(decoded) is dict else None
    _require(type(observed_path) is str and session._path_observed
             and type(session._active_path) is str
             and normalize_path(observed_path) == normalize_path(session._active_path)
                 == normalize_path(selection["verifier_local_path"]),
             "GENERATED_FINALIZER_REOPEN_PATH_CHANGED")
    if catalogue is not None:
        _require(type(catalogue) is ObservedSnapshot and catalogue.source is session,
                 "GENERATED_FINALIZER_CURRENT_CATALOGUE_REQUIRED")
        value = catalogue.value
        document = value.get("document_observation") or {}
        _require(value.get("document_id") == current["document_id"]
                 and document.get("document_id") == current["document_id"]
                 and document.get("document_generation") == current["generation"]
                 and value.get("instance") == session.instance.to_dict()
                 and value.get("runtime_fingerprint") == grant["scope"]["runtime_fingerprint"]
                 and type(document.get("active_path")) is str
                 and normalize_path(document["active_path"]) == normalize_path(observed_path),
                 "GENERATED_FINALIZER_CATALOGUE_EPOCH_CHANGED")
    return reopened


def approved_export_operation(session, operation, binding):
    """New exact export branch for the existing generated finalizer policy.

    The caller supplies the real NativeSession, not a caller-authored grant.
    """
    from .shared.call_binding import normalize_call
    from .workorder.generated_finalizer_policy import validated_grant

    grant = validated_grant(session)
    if grant is None:
        return False
    plan = grant.get("generated_output_plan")
    if type(plan) is not dict:
        return False
    _require(digest(plan) == grant.get("generated_output_plan_sha256"),
             "GENERATED_FINAL_OUTPUT_PLAN_CHANGED")
    matches = [row for row in plan["exports"].values()
               if row["operation"]["capability_id"] == operation["capability_id"]
               and canonical_bytes(normalize_call(row["operation"], binding))
                   == canonical_bytes(operation)]
    if len(matches) != 1:
        return False
    _require(digest(binding) == matches[0]["native_binding_sha256"],
             "GENERATED_FINAL_EXPORT_BINDING_CHANGED")
    _require_selected_reopen(session, grant)
    return True


class _BorrowedFinalizerSession:
    """Reuse the finalizer's actual writer and stable NativeGarmentStages key."""
    def __init__(self, session, stages, lease, selection, prepared, format, catalogue):
        from .native_garment_stages import NativeGarmentStages
        from .native_runtime import NativeSession

        _require(type(session) is NativeSession and type(stages) is NativeGarmentStages
                 and lease is not None and stages.session is session,
                 "GENERATED_FINALIZER_PARENT_WRITER_REQUIRED")
        _require(type(catalogue) is ObservedSnapshot and catalogue.source is session,
                 "GENERATED_FINALIZER_CURRENT_CATALOGUE_REQUIRED")
        self.original, self.stages, self.lease = session, stages, lease
        self.selection, self.plan, self.format = selection, prepared.plan(), format
        self.catalogue, self.row = catalogue, self.plan["exports"][format]
        self._require_active()

    def __getattr__(self, name):
        return getattr(self.original, name)

    def _require_active(self):
        from .workorder.generated_finalizer_policy import validated_grant
        grant = validated_grant(self.original)
        _require(grant is not None and canonical_bytes(grant["generated_output_plan"]) ==
                 canonical_bytes(self.plan), "GENERATED_FINALIZER_OUTPUT_GRANT_REQUIRED")
        _require(grant["generated_selected_reopen"] == self.selection,
                 "GENERATED_FINALIZER_SELECTION_CHANGED")
        _require(self.stages.session is self.original
                 and self.stages.job_id == grant["job_id"]
                 and self.stages.budget is self.original.current_native_budget
                 and self.original.bridge._owner.get() == (self.original.instance, self.lease),
                 "GENERATED_FINALIZER_PARENT_WRITER_CHANGED")
        _require_selected_reopen(self.original, grant, catalogue=self.catalogue)

    def new_id(self):
        return self.row["export_id"]

    @contextmanager
    def writer(self):
        self._require_active()
        yield self.lease
        self._require_active()

    def inspect(self):
        self._require_active()
        return ObservedSnapshot(deepcopy(self.catalogue.value), self)

    def call(self, operation, **options):
        self._require_active()
        _require(canonical_bytes(operation) == canonical_bytes(self.row["operation"]),
                 "GENERATED_FINAL_EXPORT_OPERATION_CHANGED")
        return self.stages.call(("generated_finalizer", "export", self.format),
                                operation, **options)


def run_frozen_export(session, stages, lease, selection, prepared, format, catalogue,
                      *, inspectors, quality_observer, garment_quality_observer,
                      consumer, approved_source_roots, protected_paths, timeout):
    """Call only after this format's durable entering record was committed.

    An existing entering/unknown export is observed from its original request;
    it must never call this function again. The parent wraps consumer with the
    durable consumer entry described in FINAL_DELIVERY_COMPLETION.md.
    """
    plan = prepared.plan()
    _require(format in plan["exports"] and callable(quality_observer)
             and callable(garment_quality_observer),
             "GENERATED_FINAL_QUALITY_OBSERVERS_REQUIRED")
    _require(not plan["require_consumer"] or callable(consumer),
             "GENERATED_FINAL_CONSUMER_SOURCE_REQUIRED")
    profile = prepared.profiles[format]
    _require(digest(_json_value(asdict(profile))) == plan["exports"][format]["profile_sha256"],
             "GENERATED_FINAL_EXPORT_PROFILE_CHANGED")
    borrowed = _BorrowedFinalizerSession(session, stages, lease, selection,
                                        prepared, format, catalogue)
    runner = ExportRunner(borrowed, output_root=Path(plan["output_root"]),
        binding=prepared.bindings[format], runtime_fingerprint=plan["runtime_fingerprint"],
        approved_source_roots=tuple(Path(p) for p in approved_source_roots),
        protected_paths=tuple(Path(p) for p in protected_paths), inspectors=inspectors,
        consumer=consumer if plan["require_consumer"] else None,
        quality_observer=quality_observer, garment_quality_observer=garment_quality_observer)
    return runner.run(profile, filename=plan["exports"][format]["filename"], timeout=timeout)


def _read_authenticated_export(store, action, *, format):
    """New private reader: existing terminal parent -> native receipt -> bytes.

    No export/manifest/qualification dictionary is accepted from the caller.
    The new parent integration stores generated_delivery in its already signed
    result and freezes canonical output-plan JSON in the durable child request.
    This verifies provenance and bytes, not the semantic/consumer journals.
    """
    from .bootstrap import create_v3_runtime
    from .broker.generated_finalizer import authenticate_finalizer_terminal
    from .generated_project_reopen import selected_reopen_binding
    from .generated_store import GeneratedCandidateStore
    from .shared.call_binding import normalize_call

    _require(type(store) is GeneratedCandidateStore, "GENERATED_BROKER_STORE_REQUIRED")
    child = store.child_job(action.action_id)
    source = authenticate_finalizer_terminal(store, action, child)
    selection = selected_reopen_binding(store, action)
    serialized = child["request"].get("generated_output_plan")
    _require(type(serialized) is str, "GENERATED_FINAL_OUTPUT_PLAN_REQUIRED")
    plan = loads(serialized)
    delivery = source["result"].get("generated_delivery")
    _require(type(plan) is dict and type(delivery) is dict
             and canonical_bytes(plan).decode("utf-8") == serialized
             and digest(plan) == child["request"].get("generated_output_plan_sha256")
                 == delivery.get("output_plan_sha256"),
             "GENERATED_FINAL_OUTPUT_PLAN_SOURCE_CHANGED")
    _require(plan.get("contract") == "generated_final_output_plan_v1"
             and plan.get("finalize_action_id") == action.action_id
             and plan.get("selected_project_sha256") == selection["selected_project_sha256"]
             and plan.get("worker_scope_sha256") == selection["worker_scope_sha256"]
             and plan.get("output_profile_sha256") == selection["output_profile_sha256"]
             and plan.get("consumer_id") == selection["consumer_id"]
             and plan.get("require_consumer") == selection["require_consumer"]
             and set(plan["exports"]) == set(selection["requested_formats"])
             and format in plan["exports"], "GENERATED_FINAL_OUTPUT_PLAN_SELECTION_CHANGED")
    exported = deepcopy(delivery["exports"][format])
    entry = plan["exports"][format]
    _require(type(exported) is dict and exported.get("complete") is True
             and exported.get("artifact_complete") is True
             and exported.get("export_id") == entry["export_id"],
             "GENERATED_FINAL_EXPORT_PARENT_RECORD_REQUIRED")
    runtime = create_v3_runtime(Path(child["request"]["deployment"]), allow_local_edits=False)
    try:
        bridge = runtime.bridge
        _require(bridge.profile_version == 3
                 and Path(bridge.root).resolve() == Path(selection["native_runtime"]["runtime_root"]).resolve()
                 and Path(bridge.authority_root).resolve() == store.jobs.root.resolve(),
                 "GENERATED_FINAL_EXPORT_RUNTIME_CHANGED")
        operation = entry["operation"]
        binding = bridge.bindings.get(operation["capability_id"])
        _require(type(binding) is dict and digest(binding) == entry["native_binding_sha256"]
                 and binding.get("runtime_fingerprint") == plan["runtime_fingerprint"],
                 "GENERATED_FINAL_EXPORT_BINDING_CHANGED")
        native_result = exported["native_result"]
        request, receipt = _read_native_receipt(bridge, native_result["request_id"],
                                               selection["worker_instance"])
        native = receipt["operation_result"]
        _require_native_projection(native_result, native)
        _require(request["request_id"] in source["native_terminal"]["request_ids"]
                 and request["native_call_budget"]["parent_job_id"] == source["job_id"]
                 and request["native_call_budget"]["parent_limit"] == action.native_reservation
                 and request["contract_sha256"] == binding["contract_sha256"]
                 and request["document_id"] == source["result"]["reopen"]["current_document"]["document_id"],
                 "GENERATED_FINAL_EXPORT_NATIVE_SCOPE_CHANGED")
        actual = loads(canonical_bytes(request["operation"]))
        guard = actual["kwargs"].pop("__marvd_guard_v3", None)
        _require(guard == {"project_path": selection["verifier_local_path"]}
                 and canonical_bytes(actual) == canonical_bytes(normalize_call(operation, binding)),
                 "GENERATED_FINAL_EXPORT_NATIVE_OPERATION_CHANGED")

        limits = InspectionLimits()
        owned = tuple(Path(path).resolve() for path in selection["worker_scope"]["output_roots"])
        root = checked_path(Path(plan["output_root"]), owned)
        staging = checked_path(root / ("export-" + entry["export_id"]), (root,))
        manifest_path = checked_path(staging / "completion.json", (staging,))
        _require(exported.get("staging_path") == str(staging)
                 and exported.get("completion_manifest") == str(manifest_path)
                 and operation["args"][0] == str(staging / entry["filename"]),
                 "GENERATED_FINAL_EXPORT_MANIFEST_PATH_CHANGED")
        manifest_file = file_record(manifest_path, limits)
        _require(manifest_file["bytes"] <= limits.max_text_bytes,
                 "GENERATED_FINAL_EXPORT_MANIFEST_TOO_LARGE")
        with manifest_path.open("rb") as stream:
            raw = stream.read(limits.max_text_bytes + 1)
        _require(len(raw) == manifest_file["bytes"]
                 and hashlib.sha256(raw).hexdigest() == manifest_file["sha256"],
                 "GENERATED_FINAL_EXPORT_MANIFEST_CHANGED_DURING_READ")
        manifest = loads(raw)
        _require(manifest.get("complete") is True
                 and manifest.get("export_id") == entry["export_id"]
                 and manifest.get("verification") == exported.get("verification"),
                 "GENERATED_FINAL_EXPORT_MANIFEST_SOURCE_CHANGED")
        metadata, verification = manifest["metadata"], manifest["verification"]
        _require(metadata.get("native_request_id") == request["request_id"]
                 and metadata.get("evidence_origin") == "md_native"
                 and metadata.get("runtime_fingerprint") == plan["runtime_fingerprint"]
                 and digest(metadata.get("profile")) == entry["profile_sha256"]
                 and verification.get("complete") is True
                 and verification.get("artifact_complete") is True
                 and verification.get("export_id") == entry["export_id"]
                 and verification.get("staging") == str(staging)
                 and verification.get("required_level") == entry["required_level"],
                 "GENERATED_FINAL_EXPORT_VERIFICATION_SOURCE_CHANGED")
        # These source roots and measurements come from the signed parent result,
        # matched above to the actual completion manifest, never caller input.
        roots = (staging, *(Path(path).resolve() for path in verification["approved_source_roots"]))
        files = verification["files"]
        _require(type(files) is list and 0 < len(files) <= limits.max_files
                 and sum(row["bytes"] for row in files) <= limits.max_total_bytes,
                 "GENERATED_FINAL_EXPORT_FILE_LIMIT")
        measured = {}
        for row in files:
            path = checked_path(Path(row["path"]), roots)
            current = file_record(path, limits)
            _require(str(path) not in measured and all(current[key] == row[key]
                     for key in ("bytes", "sha256", "mtime_ns")),
                     "GENERATED_FINAL_EXPORT_ARTIFACT_BYTES_CHANGED")
            measured[str(path)] = current
        primary = str(checked_path(staging / entry["filename"], (staging,)))
        _require(primary in measured and any(
            artifact["path"] == primary and artifact["sha256"] == measured[primary]["sha256"]
            for artifact in native["artifacts"]), "GENERATED_FINAL_EXPORT_SIGNED_PRIMARY_REQUIRED")
        return {"export": exported, "output_plan": plan, "terminal_source": source,
            "native_request": request, "native_receipt": receipt,
            "completion_manifest": manifest, "manifest_file": manifest_file,
            "artifact_files": list(measured.values())}
    finally:
        runtime.close()


def project_verified_delivery(action, selection, source, *, authenticated_delivery):
    """Internal final projection AFTER authenticate_finalizer_terminal and the
    per-export journal/manifest/semantic checks in the integration document.

    authenticated_delivery is produced by that installed reader from original
    records. This function alone is not an authority for arbitrary dictionaries.
    No final_evidence is embedded in the parent before its terminal ref exists.
    """
    value = authenticated_delivery
    _require(value["selection_sha256"] == digest(selection)
             and value["finalize_action_id"] == action.action_id
             and value["parent_job_id"] == source["job_id"]
             and value["terminal_ref"] == source["terminal_ref"],
             "GENERATED_FINAL_DELIVERY_SOURCE_CHANGED")
    _require(value["selected_project_sha256"] == selection["selected_project_sha256"]
             and value["reopened_project_receipt_ref"] == source["reopened_project_receipt_ref"],
             "GENERATED_FINAL_DELIVERED_PROJECT_CHANGED")
    _require(value["semantics"]["state"] == "passed"
             and value["semantics"]["expected_features_sha256"] == value["expected_features_sha256"]
             and bool(value["semantics"]["receipt_ref"]),
             "GENERATED_FINAL_EDITABLE_SEMANTICS_UNVERIFIED")
    exports = value["exports"]
    formats = set(selection["requested_formats"])
    _require(set(exports) == formats and set(value["delivery_manifests"]) == {"zprj", *formats},
             "GENERATED_FINAL_REQUESTED_FORMATS_MISSING")
    garment_passed = value["garment_quality"]["quality_state"] == "pass"
    output_passed = all(row["quality"]["state"] == "pass"
                        and row["quality_complete"] is True for row in exports.values())
    _require(garment_passed and output_passed and value["external_outcome"] == "settled",
             "GENERATED_FINAL_REQUIRED_QUALITY_OR_CONSUMER_UNVERIFIED")
    _require(all(row["complete"] is True and row["artifact_complete"] is True
                 and row["native_result"]["request_id"] in source["native_terminal"]["request_ids"]
                 for row in exports.values()), "GENERATED_FINAL_EXPORT_JOURNALS_REQUIRED")
    comparisons = value["consumer_comparison_refs"]
    if selection["require_consumer"]:
        _require(set(comparisons) == formats and all(comparisons.values())
                 and all(row["consumer_state"] == "passed"
                         and row["verification"]["consumer"]["consumer_id"] == selection["consumer_id"]
                         and row["verification"]["consumer"]["comparison"]["passed"] is True
                         for row in exports.values()), "GENERATED_FINAL_CONSUMER_UNVERIFIED")
    else:
        _require(not comparisons, "GENERATED_UNREQUESTED_CONSUMER_EVIDENCE")
    _require(bool(value["final_quality_manifest_ref"]), "GENERATED_FINAL_QUALITY_MANIFEST_REQUIRED")
    return FinalEvidence(worker_id=selection["worker_scope"]["worker_id"],
        selected_candidate_id=selection["candidate_id"],
        selected_project_sha256=selection["selected_project_sha256"],
        reopened_project_receipt_ref=source["reopened_project_receipt_ref"],
        generated_semantics_receipt_ref=value["semantics"]["receipt_ref"],
        final_garment_quality_passed=garment_passed,
        final_output_quality_passed=output_passed,
        final_quality_manifest_ref=value["final_quality_manifest_ref"],
        delivery_manifests=dict(value["delivery_manifests"]),
        consumer_comparison_refs=dict(comparisons),
        terminal_settlement_ref=source["terminal_ref"], outcome="verified")
