"""Qualified garment delivery through the existing export and artifact evaluator.

The installation supplies profiles, coordinate/selection qualification and real
consumer/quality adapters. A garment plan supplies intent and numeric thresholds,
never an executable adapter, binding, receipt or a claim that an export is usable.
"""
from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
from dataclasses import asdict, replace
from pathlib import Path
from uuid import uuid4

from .adapters.export import compile_export_options, export_operation
from .artifacts.consumer import validate_consumer_expectation
from .artifacts.paths import InspectionLimits, checked_path, file_record, relative_name
from .garment_observation import GarmentMeasurementObserver
from .garment_quality import evaluate
from .presets.export_profiles import ExportError, ExportProfile, ReviewedExportBinding
from .scene.snapshots import ObservedSnapshot
from .shared.codec import canonical_bytes, digest, loads
from .simulation_geometry import NativeObjGeometryObserver
from .workflows.export import ExportRunner, _json_value
from .workflows.recipes import StageExecutionContext


def _require(condition, reason):
    if not condition:
        raise ExportError(reason)


def _receipts(value):
    return type(value) is list and bool(value) and all(type(row) is dict and row for row in value)


class _SignedArtifacts:
    """Reuse the installed queue's command/receipt authentication, without export I/O."""
    _authenticated = NativeObjGeometryObserver._authenticated
    _authenticated_v3 = NativeObjGeometryObserver._authenticated_v3

    def __init__(self, session, limits):
        self.session, self.limits = session, limits


class _BorrowedExportSession:
    def __init__(self, owner, context, plan, format, scope, snapshot):
        self.owner, self.original = owner, owner.session
        self.context, self.plan, self.format = context, plan, format
        self.scope, self.snapshot = scope, snapshot

    def __getattr__(self, name):
        return getattr(self.original, name)

    @contextmanager
    def writer(self):
        self.context.require(self.original)
        yield self.context.writer_lease
        self.context.require(self.original)

    def inspect(self):
        # ExportRunner's optional OBJ consumer catalogue uses the already admitted
        # native snapshot. It must not acquire a second session or another writer.
        return ObservedSnapshot(deepcopy(self.snapshot), self)

    def call(self, operation, **options):
        self.context.require(self.original)
        state = self.owner._state(self.context, self.plan)
        _require(not state["unknown"], "GARMENT_DELIVERY_UNKNOWN_OBSERVE_ONLY")
        _require(self.format not in state["attempts"], "GARMENT_DELIVERY_ALREADY_SUBMITTED_OBSERVE_ONLY")
        attempt = {"operation": deepcopy(operation), "state": "pending"}
        state["attempts"][self.format] = attempt
        try:
            receipt = self.context.stages.call(
                ("garment_delivery", self.plan.plan_id, self.format), operation, **options)
            attempt["receipt"] = deepcopy(receipt)
            self.owner._authenticate(operation, receipt, self.scope)
            attempt["state"] = "returned"
            return receipt
        except Exception:
            attempt["state"] = "unknown"
            state["unknown"] = True
            raise  # Files found later cannot settle this request; no re-export.


class GarmentDelivery:
    """Installation-owned final_quality/export/consumer_verify phase handlers.

    ``qualification`` is a source-bound ObservedSnapshot with contract
    ``garment_delivery_v1``, exact native document/mesh scope, profile digests,
    independently observed physical coordinates and garment-only selection,
    quality metric coverage and (when requested) consumer qualification receipts.
    No current build has an implicit qualification. Missing evidence refuses
    before creating a staging directory or invoking any exporter.
    """

    def __init__(self, session, *, output_root, profiles=None, bindings=None,
                 qualification=None, quality_observer=None, consumer=None, inspectors=None,
                 approved_source_roots=(), protected_paths=(), project_filename="garment.zprj",
                 final_garment_observer=None, limits=InspectionLimits()):
        self.session, self.output_root = session, Path(output_root).resolve()
        self.profiles, self.bindings = dict(profiles or {}), dict(bindings or {})
        self.qualification, self.quality_observer = qualification, quality_observer
        self.consumer, self.inspectors = consumer, dict(inspectors or {})
        self.source_roots = tuple(Path(path).resolve() for path in approved_source_roots)
        self.protected_paths = tuple(Path(path).resolve() for path in protected_paths)
        self.project_filename = relative_name(project_filename)
        _require(Path(self.project_filename).suffix.lower() == ".zprj", "GARMENT_EDITABLE_PROJECT_FILENAME_REQUIRED")
        self.final_garment_observer, self.limits = final_garment_observer, limits

    def _state(self, context, plan):
        state = context.record.setdefault("garment_delivery", {
            "plan_sha256": plan.plan_sha256, "attempts": {}, "exports": {}, "unknown": False,
            "bundle_root": None})
        _require(state["plan_sha256"] == plan.plan_sha256, "GARMENT_DELIVERY_PLAN_CHANGED")
        return state

    def _snapshot(self, context):
        context.require(self.session)
        observed = self.session.inspect()
        _require(isinstance(observed, ObservedSnapshot) and observed.source is self.session
                 and observed.value.get("provenance") == "native_observation", "GARMENT_DELIVERY_NATIVE_SNAPSHOT_REQUIRED")
        value = observed.value
        _require(value.get("document_id") == self.session.document_id
                 and value.get("instance") == self.session.instance.to_dict()
                 and context.identity == (digest(value["instance"]), value["document_id"]),
                 "GARMENT_DELIVERY_PARENT_DOCUMENT_CHANGED")
        _require(type(value.get("document_epoch")) is int and value["document_epoch"] >= 0
                 and type(value.get("mesh_epoch")) is int and value["mesh_epoch"] >= 0,
                 "GARMENT_DELIVERY_NATIVE_EPOCHS_REQUIRED")
        scope = {"session_id": self.session.bridge.session_id, "instance": value["instance"],
                 "document_id": value["document_id"], "document_generation": self.session.document_generation,
                 "runtime_fingerprint": value["runtime_fingerprint"],
                 "document_epoch": value["document_epoch"], "mesh_epoch": value["mesh_epoch"],
                 "native_catalog_sha256": digest({"patterns": value.get("patterns"), "avatars": value.get("avatars")})}
        return value, scope

    def _native_binding(self, operation, fingerprint):
        capability = operation["capability_id"]
        binding = self.session.bridge.bindings.get(capability, {})
        _require(binding.get("runtime_fingerprint") == fingerprint
                 and binding.get("contract_sha256") == digest({key: value for key, value in binding.items()
                                                                 if key != "contract_sha256"})
                 and all(binding.get(key) == operation.get(key) for key in ("kind", "module", "function", "workflow"))
                 and binding.get("return_rule") in {"ArtifactSet", "NonEmptyPath"}
                 and binding.get("required_postconditions") == ["artifact_presence"]
                 and set(binding.get("preconditions", ())) <= {
                     "calibration_options_explicit", "export_options_validated", "fresh_output_approved"},
                 "GARMENT_DELIVERY_NATIVE_EXPORT_CONTRACT_UNAVAILABLE:" + capability)
        return binding

    def preflight(self, context, plan):
        _require(isinstance(context, StageExecutionContext), "PARENT_STAGE_CONTEXT_REQUIRED")
        context.require(self.session)
        _require(self.session.evidence_origin == "md_native", "GARMENT_DELIVERY_NATIVE_SESSION_REQUIRED")
        state = self._state(context, plan)
        _require(not state["unknown"], "GARMENT_DELIVERY_UNKNOWN_OBSERVE_ONLY")
        qualification = self.qualification
        _require(isinstance(qualification, ObservedSnapshot) and qualification.source is self.session,
                 "GARMENT_DELIVERY_SOURCE_QUALIFICATION_REQUIRED")
        value = loads(canonical_bytes(qualification.value))
        snapshot, scope = self._snapshot(context)
        _require(value.get("contract") == "garment_delivery_v1" and value.get("evidence_id")
                 and _receipts(value.get("validation_receipts")) and value.get("scope") == scope,
                 "GARMENT_DELIVERY_QUALIFICATION_STALE_OR_UNAVAILABLE")
        checked_path(self.output_root, tuple(Path(path).resolve() for path in self.session.bridge.output_roots))
        output = plan.spec.output_profile
        formats = list(output.formats)
        _require(set(formats) <= set(self.profiles) and set(formats) <= set(self.bindings),
                 "GARMENT_DELIVERY_INSTALLED_EXPORT_PROFILE_REQUIRED")
        expected = {panel.id for panel in plan.spec.panels}
        selection = value.get("selection", {})
        _require(selection.get("target_ids") == sorted(expected)
                 and selection.get("native_indices") == {key: context.indices.get(key) for key in sorted(expected)}
                 and selection.get("scope") == "entire_document_garment_only"
                 and _receipts(selection.get("validation_receipts")), "GARMENT_DELIVERY_NATIVE_SELECTION_UNQUALIFIED")
        _require(all(type(index) is int and index >= 0 for index in selection["native_indices"].values())
                 and len(snapshot.get("patterns", [])) == len(expected), "GARMENT_DELIVERY_NATIVE_TARGET_SET_CHANGED")
        profile_digests = {format: digest(_json_value(asdict(self.profiles[format]))) for format in formats}
        _require(value.get("profiles") == profile_digests, "GARMENT_DELIVERY_QUALIFIED_PROFILE_CHANGED")
        mesh_quality = output.mesh_quality.to_runtime_profile() if output.mesh_quality is not None else None
        if formats:
            _require(mesh_quality is not None and callable(self.quality_observer), "GARMENT_DELIVERY_MESH_QUALITY_SOURCE_REQUIRED")
            coordinates = value.get("coordinates", {})
            _require(coordinates.get("physical_units_verified") is True
                     and coordinates.get("axis_basis_verified") is True
                     and coordinates.get("route") in {"independent_meter_reference_3d", "measured_native_reference_3d"}
                     and coordinates.get("evidence_id") and _receipts(coordinates.get("validation_receipts")),
                     "GARMENT_DELIVERY_PHYSICAL_COORDINATES_UNQUALIFIED")
            required = {name for name, rule in mesh_quality.metrics.items() if rule["required"]}
            _require(required <= set(value.get("quality_metric_names", []))
                     and _receipts(value.get("quality_validation_receipts")), "GARMENT_DELIVERY_REQUIRED_QUALITY_ROUTE_UNAVAILABLE")
        else:
            _require(isinstance(self.final_garment_observer, GarmentMeasurementObserver)
                     and self.final_garment_observer.session is self.session,
                     "GARMENT_DELIVERY_FINAL_GARMENT_QUALITY_OBSERVER_REQUIRED")
        effective = {}
        for format in formats:
            profile, binding = self.profiles[format], self.bindings[format]
            _require(isinstance(profile, ExportProfile) and isinstance(binding, ReviewedExportBinding)
                     and profile.format == format and profile.required_level in {"dependency_closure", "consumer"}
                     and profile.animation_scope == "none", "GARMENT_DELIVERY_PROFILE_SCOPE_UNQUALIFIED")
            _require(profile.options.get("bExportGarment") is True
                     and profile.options.get("bExportAvatar") is False, "GARMENT_DELIVERY_GARMENT_ONLY_PROFILE_REQUIRED")
            _require(profile.coordinates.unit == value["coordinates"].get("units")
                     and profile.coordinates.evidence_id == value["coordinates"].get("evidence_id"),
                     "GARMENT_DELIVERY_QUALIFIED_COORDINATES_CHANGED")
            if format not in {"obj", "usd"}:
                _require(callable(self.inspectors.get(format)), "GARMENT_DELIVERY_FORMAT_INSPECTOR_REQUIRED:" + format)
            profile = replace(profile, quality=mesh_quality)
            options = compile_export_options(profile, binding, runtime_fingerprint=scope["runtime_fingerprint"])
            operation = export_operation(profile, self.output_root / profile.expected_files[0], options)
            self._native_binding(operation, scope["runtime_fingerprint"])
            if output.require_consumer:
                _require(profile.required_level == "consumer" and profile.consumer_id == output.consumer_id
                         and callable(self.consumer), "GARMENT_DELIVERY_INSTALLED_CONSUMER_REQUIRED")
                validate_consumer_expectation(profile.consumer_expectation)
            effective[format] = profile
        if output.require_consumer:
            consumer = value.get("consumer", {})
            _require(formats and consumer.get("id") == output.consumer_id and consumer.get("evidence_id")
                     and _receipts(consumer.get("validation_receipts")), "GARMENT_DELIVERY_CONSUMER_QUALIFICATION_REQUIRED")
        _require(output.editable_project is True, "GARMENT_DELIVERY_EDITABLE_PROJECT_REQUIRED")
        project = {"kind": "workflow", "capability_id": "workflow.save_project", "module": None,
                   "function": None, "workflow": "save_project", "args": [],
                   "kwargs": {"path": str(self.output_root / self.project_filename)}}
        self._native_binding(project, scope["runtime_fingerprint"])
        return snapshot, scope, effective

    def _authenticate(self, operation, result, scope):
        _require(result.get("evidence_origin") == "md_native" and result.get("native_started") is True
                 and result.get("request_id"), "GARMENT_DELIVERY_SIGNED_NATIVE_RESULT_REQUIRED")
        command, receipt, reference = _SignedArtifacts(self.session, self.limits)._authenticated(
            result["request_id"], operation["capability_id"], scope)
        signed_result = receipt["operation_result"]
        _require(signed_result.get("evidence_origin") == "md_native"
                 and all(result.get(key) == signed_result.get(key) for key in (
                     "api_outcome", "postcondition_state", "effect_state", "native_started", "result", "artifacts")),
                 "GARMENT_DELIVERY_SIGNED_NATIVE_EVIDENCE_REQUIRED")
        actual = command.request_view["operation"]
        _require(all(canonical_bytes(actual.get(key)) == canonical_bytes(operation.get(key))
                     for key in ("kind", "module", "function", "workflow", "args", "kwargs")),
                 "GARMENT_DELIVERY_SIGNED_OPERATION_MISMATCH")
        if command.wire_version == 3:
            artifacts = receipt["operation_result"]["artifacts"]
        else:
            _require((result.get("receipt_ref") or {}).get("receipt_hash") == digest(receipt),
                     "GARMENT_DELIVERY_RECEIPT_MISMATCH")
            artifacts = receipt["artifacts"]
        path = Path(operation["kwargs"]["path"] if operation["kind"] == "workflow" else operation["args"][0])
        signed = [row for row in artifacts if Path(row["path"]) == path]
        current = file_record(path, self.limits)
        _require(len(signed) == 1 and signed[0].get("sha256") == current["sha256"],
                 "GARMENT_DELIVERY_SIGNED_ARTIFACT_CHANGED")
        return reference

    def _export(self, context, plan, format, snapshot, scope, profiles):
        state = self._state(context, plan)
        if format in state["exports"]:
            return self._recheck(state["exports"][format])
        if state["bundle_root"] is None:
            # One fresh parent folder contains every requested format's existing
            # ExportRunner bundle. Never adopt or overwrite an older result.
            bundle_root = checked_path(self.output_root / ("garment-" + uuid4().hex),
                                       (self.output_root,), must_exist=False)
            bundle_root.mkdir(parents=True, exist_ok=False)
            state["bundle_root"] = str(bundle_root)
        else:
            bundle_root = checked_path(Path(state["bundle_root"]), (self.output_root,))
        borrowed = _BorrowedExportSession(self, context, plan, format, scope, snapshot)

        def quality_observer(mesh, metadata):
            observation = self.quality_observer(mesh, {**metadata, "scope": deepcopy(scope),
                "garment_plan_sha256": plan.plan_sha256})
            _require(type(observation) is dict and observation.get("document_id") == scope["document_id"]
                     and observation.get("document_epoch") == scope["document_epoch"]
                     and observation.get("mesh_epoch") == scope["mesh_epoch"],
                     "GARMENT_DELIVERY_QUALITY_OBSERVATION_STALE")
            return observation

        runner = ExportRunner(borrowed, output_root=bundle_root,
            binding=self.bindings.get(format), runtime_fingerprint=scope["runtime_fingerprint"],
            approved_source_roots=self.source_roots, protected_paths=self.protected_paths,
            inspectors=self.inspectors, consumer=self.consumer if format != "zprj" else None,
            quality_observer=quality_observer if format != "zprj" else None, limits=self.limits)
        if format == "zprj":
            exported = runner.run_bundle(filename=self.project_filename, format="zprj",
                expected_files=(self.project_filename,), required_level="dependency_closure",
                operation_factory=lambda path: {"kind": "workflow", "capability_id": "workflow.save_project",
                    "module": None, "function": None, "workflow": "save_project", "args": [], "kwargs": {"path": str(path)}},
                metadata={"garment_plan_sha256": plan.plan_sha256, "scope": scope},
                observed_preconditions=("fresh_output_approved",))
        else:
            profile = profiles[format]
            exported = runner.run(profile, filename=profile.expected_files[0])
        state["exports"][format] = exported
        if exported.get("effect_state") == "unknown":
            state["unknown"] = True
        _require(exported.get("complete") is True, exported.get("reason_code") or "GARMENT_DELIVERY_EXPORT_UNVERIFIED")
        _require(self._snapshot(context)[1] == scope, "GARMENT_DELIVERY_DOCUMENT_OR_MESH_CHANGED")
        return self._recheck(exported)

    def _recheck(self, exported):
        _require(exported.get("complete") is True and exported.get("completion_manifest"), "GARMENT_DELIVERY_BUNDLE_NOT_COMPLETE")
        verification = exported["verification"]
        roots = (Path(exported["staging_path"]), *self.source_roots)
        for record in verification["files"]:
            path = checked_path(Path(record["path"]), roots)
            current = file_record(path, self.limits)
            _require(all(current[key] == record[key] for key in ("sha256", "bytes", "mtime_ns")),
                     "GARMENT_DELIVERY_ARTIFACT_CHANGED")
        manifest = checked_path(Path(exported["completion_manifest"]), (roots[0],))
        _require(manifest.stat().st_size <= self.limits.max_file_bytes, "GARMENT_DELIVERY_MANIFEST_TOO_LARGE")
        content = loads(manifest.read_bytes())
        _require(content.get("complete") is True and content.get("export_id") == exported["export_id"]
                 and content.get("verification") == verification, "GARMENT_DELIVERY_COMPLETION_CHANGED")
        return exported

    def _phase(self, phase, job_context, plan, context):
        _require(getattr(getattr(job_context, "recipe_runner", None), "session", None) is self.session,
                 "GARMENT_DELIVERY_PARENT_SESSION_REQUIRED")
        try:
            snapshot, scope, profiles = self.preflight(context, plan)
            state = self._state(context, plan)
            formats = list(plan.spec.output_profile.formats)
            if phase == "final_quality":
                if formats:
                    exported = self._export(context, plan, formats[0], snapshot, scope, profiles)
                    quality = exported["quality"]
                    return {"status": "ok", "effect_state": "applied", "postcondition_state": "passed",
                            "quality_state": quality["state"], "quality": quality, "export": exported}
                observation = self.final_garment_observer.observe(context,
                    expected_panels=[panel.id for panel in plan.spec.panels], avatar_ref=plan.spec.avatar_ref,
                    phase_key=(plan.plan_id, "final_quality"))
                quality = evaluate(observation, plan.spec.quality_profile.model_dump(mode="json"))
                return {"status": "ok", "effect_state": "applied", "postcondition_state": "passed",
                        "quality_state": quality["quality_state"], "quality": quality}
            expected = [*formats, "zprj"]
            if phase == "export":
                for format in expected:
                    self._export(context, plan, format, snapshot, scope, profiles)
            _require(set(expected) == set(state["exports"]), "GARMENT_DELIVERY_REQUESTED_BUNDLE_MISSING")
            exports = {format: self._recheck(state["exports"][format]) for format in expected}
            _require(all(exports[format].get("quality_complete") is True for format in formats),
                     "GARMENT_DELIVERY_OUTPUT_QUALITY_UNVERIFIED")
            if plan.spec.output_profile.require_consumer:
                _require(all(exports[format].get("consumer_state") == "passed"
                             and exports[format]["verification"].get("consumer", {}).get("comparison", {}).get("passed") is True
                             for format in formats), "GARMENT_DELIVERY_CONSUMER_UNVERIFIED")
            return {"status": "ok", "effect_state": "applied" if phase == "export" else "none",
                    "postcondition_state": "passed", "delivery_state": "verified", "exports": exports,
                    "bundle_root": state["bundle_root"],
                    "consumer_state": "passed" if plan.spec.output_profile.require_consumer else "not_requested"}
        except (ExportError, OSError, ValueError, KeyError, TypeError) as error:
            state = self._state(context, plan)
            effect = "unknown" if state["unknown"] else "applied" if state["attempts"] else "none"
            failed_quality = next((record.get("quality") for record in state["exports"].values()
                                   if (record.get("quality") or {}).get("state") == "fail"), None)
            return {"status": "unknown_outcome" if effect == "unknown" else "precondition_failed" if effect == "none" else "unverified",
                    "effect_state": effect, "postcondition_state": "unavailable",
                    "quality_state": "fail" if failed_quality else "unknown", "quality": failed_quality,
                    "delivery_state": "unverified", "reason_code": getattr(error, "reason_code", str(error)),
                    "exports": deepcopy(state["exports"]), "attempts": deepcopy(state["attempts"])}

    def final_quality(self, job_context, plan, context):
        return self._phase("final_quality", job_context, plan, context)

    def export(self, job_context, plan, context):
        return self._phase("export", job_context, plan, context)

    def consumer_verify(self, job_context, plan, context):
        return self._phase("consumer_verify", job_context, plan, context)
