"""Real static export orchestration plus a reusable animation bundle lifecycle."""

from __future__ import annotations

import math
import os
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import asdict
from pathlib import Path
from typing import Any, Protocol

from ..adapters.export import compile_export_options, export_operation
from ..artifacts import (
    InspectionLimits,
    create_staging_dir,
    file_record,
    publish_completion_manifest,
    verify_bundle,
)
from ..artifacts.consumer import validate_consumer_expectation
from ..artifacts.paths import checked_path, relative_name
from ..artifacts.staging import COMPLETION_MANIFEST
from ..presets.export_profiles import LEVELS, ExportError, ExportProfile, ReviewedExportBinding
from ..shared.codec import NativeCodec, canonical_bytes, digest, loads

_DEFAULT_LIMITS = InspectionLimits()


class ExportSession(Protocol):
    """Real backend owns policy, binding, native thread, IPC and writer recovery."""

    evidence_origin: str

    def new_id(self) -> str: ...
    def writer(self) -> AbstractContextManager[Any]: ...
    def call(
        self, operation: dict, *, timeout: float, observed_preconditions: tuple[str, ...]
    ) -> dict: ...


def _json_value(value: Any) -> Any:
    if type(value) is dict:
        return {key: _json_value(child) for key, child in value.items()}
    if type(value) in (list, tuple):
        return [_json_value(child) for child in value]
    return value


class ExportRunner:
    """Lead supplies an approved host output root and trusted adapter configuration.

    Native contract: ArtifactSet + same-request artifact_presence observation.
    This workflow adds structure/dependency/consumer gates before completion. A
    native unknown is never upgraded using subsequently discovered files.
    """

    @staticmethod
    def observe_ordinary_obj(
        authority, profile, binding, *, runtime_fingerprint, request_id, expected_scope
    ):
        """Read an existing ordinary export using its own signed broker authority.

        Installed code supplies profile/binding; public wire payloads cannot
        supply executable adapters. This entry submits no work and borrows no
        fixture session or queue receipt identity.
        """
        from ..ordinary_export_observation import OrdinaryObjExportObserver

        return OrdinaryObjExportObserver(
            authority, profile, binding, runtime_fingerprint=runtime_fingerprint
        ).observe(request_id, expected_scope=expected_scope)

    def __init__(
        self,
        session: ExportSession,
        *,
        output_root: Path,
        binding: ReviewedExportBinding | None = None,
        runtime_fingerprint: str | None = None,
        approved_source_roots: tuple[Path, ...] = (),
        protected_paths: tuple[Path, ...] = (),
        inspectors: dict | None = None,
        consumer: Callable | None = None,
        limits: InspectionLimits = _DEFAULT_LIMITS,
        normalize_identical_mtl: bool = False,
        quality_observer: Callable | None = None,
        garment_quality_observer: Callable | None = None,
    ):
        self.session = session
        self.output_root = Path(os.path.abspath(output_root))
        self.binding = binding
        self.runtime_fingerprint = runtime_fingerprint
        self.source_roots = tuple(Path(os.path.abspath(p)) for p in approved_source_roots)
        self.protected_paths = tuple(Path(os.path.abspath(p)) for p in protected_paths)
        self.inspectors = dict(inspectors or {})
        self.consumer = consumer
        self.quality_observer = quality_observer
        self.garment_quality_observer = garment_quality_observer
        self.limits = limits
        if type(normalize_identical_mtl) is not bool:
            raise ExportError('MTL_NORMALIZATION_POLICY_INVALID')
        self.normalize_identical_mtl = normalize_identical_mtl
        if session.evidence_origin not in {
            "md_native",
            "host_observation",
            "synthetic",
            "scripted",
        }:
            raise ExportError("BACKEND_EVIDENCE_ORIGIN_INVALID")

    def run(self, profile: ExportProfile, *, filename: str, timeout: float = 120) -> dict:
        if self.binding is None or not self.runtime_fingerprint:
            raise ExportError("EXPORT_BINDING_UNRESOLVED")
        options = compile_export_options(
            profile, self.binding, runtime_fingerprint=self.runtime_fingerprint
        )
        metadata = {
            "profile": _json_value(asdict(profile)),
            "approval_id": self.binding.approval_id,
            "runtime_fingerprint": self.runtime_fingerprint,
            "unavailable_option_fields": sorted(self.binding.unavailable_fields),
            "coordinate_mapping_evidence": profile.coordinates.evidence_id,
            "coordinate_consumer_verified": False,
            "consumer_expectation": profile.consumer_expectation,
        }
        return self.run_bundle(
            filename=filename,
            format=profile.format,
            expected_files=profile.expected_files,
            required_level=profile.required_level,
            operation_factory=lambda path: export_operation(profile, path, options),
            metadata=metadata,
            timeout=timeout,
            require_uv=profile.require_uv,
            require_materials=profile.require_materials,
            consumer_id=profile.consumer_id,
            quality_profile=profile.quality,
            # The installed mesh-export bindings declare `calibration_options_explicit`;
            # this profile path performs that explicit validation in
            # compile_export_options above, so both claims are true here.
            observed_preconditions=(
                "calibration_options_explicit",
                "export_options_validated",
                "fresh_output_approved",
            ),
        )

    def run_bundle(
        self,
        *,
        filename: str,
        format: str,
        expected_files: tuple[str, ...],
        required_level: str,
        operation_factory: Callable[[Path], dict],
        metadata: dict,
        timeout: float = 120,
        require_uv: bool = False,
        require_materials: bool = False,
        consumer_id: str | None = None,
        observed_preconditions: tuple[str, ...] = (),
        quality_profile=None,
    ) -> dict:
        """Animation integration seam, also used by run().

        operation_factory is trusted adapter code, not a caller-supplied executable
        or raw tool argument. It receives the newly allocated output path and must
        build one explicit export_api call with that path as its first argument.
        Animation must supply its own bound options, time-sample metadata and real
        format/consumer inspectors; static profile restrictions are not relaxed.
        """
        filename = relative_name(filename)
        if not expected_files or expected_files[0] != filename or required_level not in LEVELS:
            raise ExportError("EXPORT_EXPECTATIONS_INVALID")
        if type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout <= 0:
            raise ExportError("EXPORT_TIMEOUT_INVALID")
        for name in expected_files:
            relative_name(name)
            if Path(name).name in {"staging.json", "completion.json", "failure.json"}:
                raise ExportError("EXPORT_RESERVED_FILENAME")
        if (
            format not in {"obj", "usd", "usda", "usdc", "zprj"}
            and format not in self.inspectors
            and required_level != "presence"
        ):
            raise ExportError("FORMAT_INSPECTOR_UNAVAILABLE", format)
        if self.normalize_identical_mtl and format != 'obj':
            raise ExportError('MTL_NORMALIZATION_REQUIRES_OBJ')
        if required_level == "consumer" and not consumer_id:
            raise ExportError("CONSUMER_ID_REQUIRED")
        metadata = loads(canonical_bytes(metadata))
        if required_level == "consumer":
            validate_consumer_expectation(metadata.get("consumer_expectation"))
        export_id = self.session.new_id()
        record = {
            "export_id": export_id,
            "status": "failed",
            "complete": False,
            "native_result": None,
            "staging_path": None,
            "verification": None,
            "completion_manifest": None,
            "effect_state": "none",
            "reason_code": None,
            "evidence_origin": self.session.evidence_origin,
            "original_protection": "not_checked",
            "artifact_complete": False,
            "quality_complete": False,
            "production_ready": False,
            "consumer_state": "unverified",
        }
        area = None
        native_submitted = False
        try:
            with self.session.writer():
                if (metadata.get('consumer_expectation') or {}).get('kind') == 'obj_group_meshes':
                    from ..scene.snapshots import ObservedSnapshot, snapshot_hash

                    observed = self.session.inspect()
                    if (
                        not isinstance(observed, ObservedSnapshot)
                        or observed.source is not self.session
                    ):
                        raise ExportError('LIVE_EXPORT_TARGETS_REQUIRED')
                    patterns = observed.value['patterns']
                    targets = {p['name']: p['fabric_index'] for p in patterns}
                    if (
                        not targets
                        or len(targets) != len(patterns)
                        or any(
                            type(k) is not str or not k or type(v) is not int or v < 0
                            for k, v in targets.items()
                        )
                    ):
                        raise ExportError('EXPORT_PATTERN_FABRIC_MAPPING_UNAVAILABLE')
                    metadata['source_pattern_fabrics'] = targets
                    metadata['source_snapshot_sha256'] = snapshot_hash(observed.value)
                originals = []
                for path in self.protected_paths:
                    checked_path(path, (path.parent,))
                    originals.append(file_record(path, self.limits))
                identity = {
                    "metadata": metadata,
                    "format": format,
                    "filename": filename,
                    "expected_files": list(expected_files),
                    "required_level": required_level,
                    "require_uv": require_uv,
                    "require_materials": require_materials,
                    "consumer_id": consumer_id,
                    "normalize_identical_mtl": self.normalize_identical_mtl,
                }
                area = create_staging_dir(
                    self.output_root, export_id, profile_digest=digest(identity)
                )
                record["staging_path"] = str(area.path)
                output = area.path / filename
                output.parent.mkdir(parents=True, exist_ok=True)
                operation = operation_factory(output)
                canonical_bytes(operation)
                project_save = (
                    format == 'zprj'
                    and operation.get('kind') == 'workflow'
                    and operation.get('capability_id') == 'workflow.save_project'
                    and operation.get('workflow') == 'save_project'
                    and operation.get('module') is None
                    and operation.get('function') is None
                    and operation.get('args') == []
                    and operation.get('kwargs') == {'path': str(output)}
                )
                if not project_save and (
                    operation.get("kind") != "api"
                    or operation.get("module") != "export_api"
                    or operation.get("workflow") is not None
                    or operation.get("capability_id")
                    != "api.export_api." + str(operation.get("function"))
                    or type(operation.get("args")) is not list
                    or not operation["args"]
                    or operation["args"][0] != str(output)
                ):
                    raise ExportError("EXPORT_OPERATION_BINDING_INVALID")
                if output.exists():
                    raise ExportError("EXPORT_OUTPUT_NOT_FRESH")
                native_submitted = True
                receipt = self.session.call(
                    operation, timeout=timeout, observed_preconditions=observed_preconditions
                )
                record["native_result"] = receipt
                record["effect_state"] = receipt.get("effect_state", "unknown")
                # The broker classifies the workflow envelope, not its nested receipt.
                # Project the actual receipt axes; a status string is not entry evidence.
                record["native_started"] = receipt.get("native_started")
                record["postcondition_state"] = receipt.get("postcondition_state", "unavailable")
                if (
                    receipt.get("transport_state") != "responded"
                    or receipt.get("api_outcome") != "success"
                    or receipt.get("postcondition_state") != "passed"
                    or receipt.get("effect_state") != "applied"
                ):
                    raise ExportError(
                        receipt.get("reason_code") or "EXPORT_NATIVE_OUTCOME_UNCONFIRMED"
                    )
                returned = NativeCodec().decode(receipt.get("result"))
                if type(returned) is dict and "native_return" in returned:
                    # Same-request observation wrapper; presence is not closure.
                    returned = returned["native_return"]
                if (
                    format == 'zprj'
                    and (project_save or operation['function'] == 'ExportZPrjW')
                    and type(returned) is str
                ):
                    returned = [returned]
                if self.normalize_identical_mtl:
                    from ..artifacts.mtl_postprocess import normalize_staged_materials

                    record['postprocess'] = normalize_staged_materials(area, self.limits)
                verification = verify_bundle(
                    area,
                    returned,
                    format=format,
                    expected_files=expected_files,
                    required_level=required_level,
                    require_uv=require_uv,
                    require_materials=require_materials,
                    approved_source_roots=self.source_roots,
                    inspectors=self.inspectors,
                    consumer=self.consumer,
                    consumer_id=consumer_id,
                    consumer_context=metadata,
                    quality_profile=quality_profile,
                    quality_observer=self.quality_observer,
                    garment_quality_observer=self.garment_quality_observer,
                    limits=self.limits,
                )
                record["verification"] = verification
                record["artifact_complete"] = verification.get("artifact_complete", False)
                record["quality"] = verification.get("quality")
                record["quality_complete"] = (verification.get("quality") or {}).get(
                    "complete", False
                )
                if self.garment_quality_observer is not None:
                    record["garment_quality"] = verification.get("garment_quality")
                    record["quality_complete"] = (
                        record["quality_complete"]
                        and (record["garment_quality"] or {}).get("quality_state") == "pass"
                    )
                record["consumer_state"] = verification["levels"]["consumer"]
                for original in originals:
                    checked_path(Path(original["path"]), (Path(original["path"]).parent,))
                    current = file_record(Path(original["path"]), self.limits)
                    if (
                        current["sha256"] != original["sha256"]
                        or current["bytes"] != original["bytes"]
                    ):
                        record["original_protection"] = "failed"
                        raise ExportError("ORIGINAL_PROJECT_CHANGED")
                if originals:
                    record["original_protection"] = "passed"
                if verification["complete"] is not True:
                    raise ExportError("EXPORT_BUNDLE_INCOMPLETE")
                completion = publish_completion_manifest(
                    area,
                    verification,
                    metadata={
                        **metadata,
                        "native_request_id": receipt.get("request_id"),
                        "evidence_origin": self.session.evidence_origin,
                        "postprocess": record.get('postprocess'),
                        "original_protection": record["original_protection"],
                    },
                    limits=self.limits,
                )
                record.update(
                    status="completed",
                    complete=True,
                    completion_manifest=str(completion),
                    production_ready=record["quality_complete"],
                    success_scope="profile_quality_verified"
                    if record["quality_complete"]
                    else "artifact_bundle_verified",
                )
        except Exception as exc:
            # No retries and no deletion/promotion of partial artifacts.
            record["complete"] = False
            if record["completion_manifest"] is not None:
                record["publication_completed"] = True
            if native_submitted and record["native_result"] is None:
                record["effect_state"] = "unknown"
            record["status"] = (
                "unknown_outcome" if record["effect_state"] == "unknown" else "failed"
            )
            record["reason_code"] = (
                exc.reason_code if isinstance(exc, ExportError) else "EXPORT_EXECUTION_FAILED"
            )
            record["exception_type"] = type(exc).__name__
            record["exception_detail"] = str(exc)[:200]
            if area is not None and not (area.path / COMPLETION_MANIFEST).exists():
                try:
                    with (area.path / "failure.json").open("xb") as stream:
                        stream.write(
                            canonical_bytes(
                                {
                                    "export_id": export_id,
                                    "complete": False,
                                    "status": record["status"],
                                    "reason_code": record["reason_code"],
                                    "effect_state": record["effect_state"],
                                }
                            )
                        )
                        stream.flush()
                        os.fsync(stream.fileno())
                except OSError:
                    record["failure_record_written"] = False
        return record
