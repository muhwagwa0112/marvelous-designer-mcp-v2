"""Recording mode off + returned solver receipts + actual exported cache samples."""

from __future__ import annotations

import importlib
import math
import shutil
from pathlib import Path
from tempfile import mkdtemp

from .adapters.animation import CacheObservation, verify_time_samples
from .artifacts.paths import checked_path, relative_name
from .artifacts.usd_cache import read_usd_cache
from .fabric_checkpoint import returned
from .presets.simulation_profiles import SimulationError
from .shared.bootstrap import file_digest
from .shared.codec import digest
from .shared.protocol import strict_uuid

CACHE_OBSERVER = "native_stopped_animation_cache_v1"
USD_CACHE_READER = "native_usd_recording_cache_v1"

__all__ = [
    "CACHE_OBSERVER",
    "USD_CACHE_READER",
    "NativeCacheExportUnsettled",
    "NativeUsdRecordingCacheReader",
    "NativeStoppedCacheObserver",
    "NativeStoppedCacheContext",
    "native_animation_observers",
    "register_native_animation_adapters",
]


class NativeCacheExportUnsettled(SimulationError):
    def __init__(self, receipt, directory):
        super().__init__("NATIVE_STOPPED_CACHE_EXPORT_UNSETTLED")
        self.cache_export_result = receipt
        self.cache_export_directory = str(directory)
        self.effect_state = (receipt or {}).get("effect_state", "unknown")


def native_animation_observers():
    """Stable no-argument factory returning the recording/cache template registration map."""
    from .native_animation_recording import RECORDING_OBSERVER, NativeRecordingObserver

    return {
        RECORDING_OBSERVER: NativeRecordingObserver(),
        CACHE_OBSERVER: NativeStoppedCacheObserver(),
    }


def register_native_animation_adapters(bridge) -> None:
    """Register per-run context templates without replacing another owner's adapters.

    NativeBridge calls this after creating observation_adapters. The actual recording
    MODE reader remains separately registered as native_animation_recording_state_v1;
    registration here does not promote an unqualified Qt armed flag to recording mode.
    native_usd_recording_cache_v1 is selected and bound by animation_factory because it
    requires that run's session, recording context and installed mesh scope.
    """
    for name, adapter in native_animation_observers().items():
        bridge.observation_adapters.setdefault(name, adapter)


class NativeUsdRecordingCacheReader:
    """Stable constructor: (session, *, mesh_paths, recording).

    Call (session, path, recording_id, stop_request_id) -> CacheObservation.
    recording is the per-run NativeRecordingContext. Frame-zero seconds and
    topology come from authored USD, never requested metadata. No native IDs or
    whole Qt inventory snapshots are needed by this reader.
    """

    def __init__(self, session, *, mesh_paths, recording):
        if mesh_paths is not None and (
            type(mesh_paths) not in (list, tuple)
            or not mesh_paths
            or any(type(path) is not str or not path for path in mesh_paths)
            or len(set(mesh_paths)) != len(mesh_paths)
        ):
            raise SimulationError("USD_CACHE_MESH_SCOPE_REQUIRED")
        self.session, self.mesh_paths, self.recording = (
            session,
            None if mesh_paths is None else tuple(mesh_paths),
            recording,
        )

    def preflight(self):
        try:
            importlib.import_module("pxr.Sdf")
        except (ImportError, OSError) as error:
            raise SimulationError("OPENUSD_CACHE_DEPENDENCY_UNAVAILABLE") from error

    def __call__(self, session, path, recording_id, stop_request_id):
        if session is not self.session:
            raise SimulationError("USD_CACHE_SESSION_MISMATCH")
        strict_uuid(recording_id)
        strict_uuid(stop_request_id)
        scope = self.recording.require_stopped(recording_id, stop_request_id)
        source = checked_path(
            Path(path), tuple(Path(root).resolve() for root in session.bridge.output_roots)
        )
        mesh_paths = self.mesh_paths
        if mesh_paths is None:
            # Reuse record_current's bounded authored-mesh discovery. The linked
            # export profile is garment-only; no paths or samples are fabricated.
            from .current_animation import _mesh_paths

            mesh_paths = _mesh_paths(source)
        value = read_usd_cache(source, mesh_paths=mesh_paths, allow_local_material_connections=True)
        plan = self.recording.plan["range"]
        rate = value["metadata"]["stage_metadata"]["timeCodesPerSecond"]
        if not math.isclose(
            rate, plan["fps_numerator"] / plan["fps_denominator"], rel_tol=0, abs_tol=1e-9
        ):
            raise SimulationError("USD_CACHE_OBSERVED_TIMEBASE_MISMATCH")
        # This reader cannot evaluate Alembic, composed USD or held/interpolated samples.
        # Its underlying Sdf reader explicitly refuses those instead of filling gaps.
        if any(mesh["distinct_point_samples"] < 2 for mesh in value["motion"].values()):
            raise SimulationError("USD_CACHE_ANIMATION_STATIC")
        if value["cache_sha256"] != file_digest(source) or scope != self.recording.require_stopped(
            recording_id, stop_request_id
        ):
            raise SimulationError("NATIVE_CACHE_CHANGED_DURING_OBSERVATION")
        observation = CacheObservation(
            session,
            recording_id,
            stop_request_id,
            "native-usd-recording-cache-v1:"
            + digest({"native_scope": scope, "authored_cache_evidence": value["evidence_id"]}),
            tuple(value["time_samples_seconds"]),
            tuple(value["topology_hashes"]),
            value["cache_sha256"],
            value["recorded_frame_count"],
        )
        verify_time_samples(
            plan,
            observation,
            source=session,
            recording_id=recording_id,
            stop_request_id=stop_request_id,
            topology_policy="varying",
            allow_partial=True,
        )
        return observation


class NativeStoppedCacheObserver:
    """Stable no-argument template; bind creates the per-run cache observer.

    bind(session, *, recording, reader, output_root, profile, operation_factory,
         topology_policy, runtime_fingerprint) -> NativeStoppedCacheContext.
    reader(session, path, recording_id, stop_request_id) -> CacheObservation;
    operation_factory(path, metadata) -> installed native export operation.
    """

    def bind(
        self,
        session,
        *,
        recording,
        reader,
        output_root,
        profile,
        operation_factory,
        topology_policy,
        runtime_fingerprint,
    ):
        return NativeStoppedCacheContext(
            session,
            recording=recording,
            reader=reader,
            output_root=output_root,
            profile=profile,
            operation_factory=operation_factory,
            topology_policy=topology_policy,
            runtime_fingerprint=runtime_fingerprint,
        )


class NativeStoppedCacheContext:
    """Constructor has the same arguments as NativeStoppedCacheObserver.bind.

    Call (session, recording_id, stop_request_id) -> CacheObservation. Observation
    uses an actual scoped export and the injected four-argument file reader.
    """

    def __init__(
        self,
        session,
        *,
        recording,
        reader,
        output_root,
        profile,
        operation_factory,
        topology_policy,
        runtime_fingerprint,
    ):
        self.session, self.recording, self.reader = session, recording, reader
        self.output_root, self.profile = Path(output_root).resolve(), dict(profile)
        self.operation_factory, self.topology_policy = operation_factory, topology_policy
        self.runtime_fingerprint = runtime_fingerprint
        self.unsettled_exports = {}
        if self.output_root not in tuple(
            Path(root).resolve() for root in session.bridge.output_roots
        ):
            raise SimulationError("ANIMATION_OUTPUT_ROOT_NOT_APPROVED")
        self.filename = relative_name(profile["filename"])

    def preflight(self):
        # Use the sealed operation factory solely to inspect its declared binding/options;
        # this does not allocate an output or submit a native call.
        operation = self.operation_factory(self.output_root / self.filename, {})
        binding = self.session.bridge.bindings.get(operation.get("capability_id")) or {}
        if (
            operation.get("kind") != "api"
            or operation.get("module") != "export_api"
            or operation.get("workflow") is not None
            or operation.get("capability_id") != "api.export_api." + str(operation.get("function"))
            or not binding
            or binding.get("module") != "export_api"
            or binding.get("function") != operation.get("function")
            or type(self.runtime_fingerprint) is not str
            or not self.runtime_fingerprint
            or binding.get("runtime_fingerprint") != self.runtime_fingerprint
        ):
            raise SimulationError("NATIVE_STOPPED_CACHE_EXPORT_BINDING_UNAVAILABLE")
        options = [
            value
            for value in operation.get("args", [])[1:]
            if isinstance(value, dict)
            and value.get("$codec") == "native"
            and value.get("type") == "ImportExportOption"
        ]
        if len(options) != 1:
            raise SimulationError("NATIVE_ANIMATION_EXPORT_OPTIONS_REQUIRED")
        fields = options[0].get("fields") or {}
        cloth_cache = (
            self.profile.get('format') in {'usd', 'usda', 'usdc'}
            and fields.get('bCreateClothCacheAnimation') is True
            and binding.get('option_fields', {})
            .get('ImportExportOption', {})
            .get('bCreateClothCacheAnimation')
            == 'bool'
        )
        if (
            not (cloth_cache or fields.get("bExportAnimation") is True)
            or fields.get("bExportGarment") is not True
            or fields.get("bExportAvatar") is not False
        ):
            raise SimulationError("NATIVE_ANIMATION_GARMENT_CACHE_EXPORT_REQUIRED")
        # The first cache observation cannot claim recorded_cache_verified yet.
        if "recorded_cache_verified" in binding.get("preconditions", ()):
            raise SimulationError("NATIVE_CACHE_EXPORT_REQUIRES_UNOBSERVED_CACHE")
        supported_preconditions = {
            "calibration_options_explicit",
            "export_options_validated",
            "fresh_output_approved",
            "recording_stopped_observed",
            "recording_mode_disabled_observed",
        }
        missing = set(binding.get("preconditions", ())) - supported_preconditions
        if missing:
            raise SimulationError(
                "NATIVE_CACHE_EXPORT_PRECONDITIONS_UNRESOLVED:" + ",".join(sorted(missing))
            )

    def __call__(self, session, recording_id, stop_request_id):
        if session is not self.session:
            raise SimulationError("NATIVE_CACHE_SESSION_MISMATCH")
        with session.writer():
            scope = self.recording.require_stopped(recording_id, stop_request_id)
            key = (recording_id, stop_request_id, scope)
            if key in self.unsettled_exports:
                raise self.unsettled_exports[key]
            # Receipt provenance identifies this recording. Fresh native export and file
            # reads provide cache observation; there is no native revision-ID requirement
            # and no cached return standing in for a current export.
            checked_path(self.output_root, (self.output_root,), must_exist=False)
            self.output_root.mkdir(parents=True, exist_ok=True)
            self.preflight()
            directory = Path(mkdtemp(prefix="animation-cache-", dir=self.output_root))
            dispatched = False
            try:
                target = directory / self.filename
                target.parent.mkdir(parents=True, exist_ok=True)
                operation = self.operation_factory(
                    target,
                    {
                        "recording_id": recording_id,
                        "stop_request_id": stop_request_id,
                        "range": self.recording.plan["range"],
                    },
                )
                if (
                    operation.get("kind") != "api"
                    or operation.get("module") != "export_api"
                    or operation.get("workflow") is not None
                    or operation.get("capability_id")
                    != "api.export_api." + str(operation.get("function"))
                    or type(operation.get("args")) is not list
                    or not operation["args"]
                    or operation["args"][0] != str(target)
                    or target.exists()
                ):
                    raise SimulationError("NATIVE_STOPPED_CACHE_EXPORT_OPERATION_INVALID")
                binding = session.bridge.bindings.get(operation["capability_id"])
                if not isinstance(binding, dict):
                    raise SimulationError("NATIVE_STOPPED_CACHE_EXPORT_BINDING_UNAVAILABLE")
                dispatched = True
                try:
                    receipt = session.call(
                        operation,
                        timeout=self.profile.get("timeout", 120),
                        observed_preconditions=(
                            "calibration_options_explicit",
                            "export_options_validated",
                            "fresh_output_approved",
                            "recording_stopped_observed",
                            "recording_mode_disabled_observed",
                        ),
                    )
                except Exception as error:
                    failure = NativeCacheExportUnsettled(None, directory)
                    self.unsettled_exports[key] = failure
                    raise failure from error
                # Even a parseable file cannot upgrade an unsettled native export receipt.
                if (
                    receipt.get("transport_state") != "responded"
                    or receipt.get("api_outcome") != "success"
                    or receipt.get("postcondition_state") != "passed"
                    or receipt.get("effect_state") != "applied"
                ):
                    failure = NativeCacheExportUnsettled(receipt, directory)
                    self.unsettled_exports[key] = failure
                    raise failure
                strict_uuid(receipt.get("request_id"))
                artifacts = returned(receipt)
                if (
                    type(artifacts) not in (list, tuple)
                    or any(type(path) is not str for path in artifacts)
                    or target.resolve() not in {Path(path).resolve() for path in artifacts}
                ):
                    raise SimulationError("NATIVE_STOPPED_CACHE_EXPORT_TARGET_UNOBSERVED")
                publish = getattr(session.bridge, 'record_job_progress', None)
                if callable(publish):
                    publish(
                        'native_cache_export',
                        {
                            'recording_id': recording_id,
                            'completion_request_id': stop_request_id,
                            'native_result': receipt,
                            'path': str(target),
                            'recording_scope': scope,
                            'cache_verified': False,
                        },
                    )
                observed = self.reader(session, target, recording_id, stop_request_id)
                verify_time_samples(
                    self.recording.plan["range"],
                    observed,
                    source=session,
                    recording_id=recording_id,
                    stop_request_id=stop_request_id,
                    topology_policy=self.topology_policy,
                    allow_partial=True,
                )
                if observed.cache_sha256 != file_digest(
                    target
                ) or scope != self.recording.require_stopped(recording_id, stop_request_id):
                    raise SimulationError("NATIVE_CACHE_CHANGED_DURING_EXPORT")
                observed = CacheObservation(
                    session,
                    recording_id,
                    stop_request_id,
                    "native-stopped-cache-v1:"
                    + digest(
                        {
                            "native_scope": scope,
                            "export_request_id": receipt["request_id"],
                            "cache_evidence_id": observed.evidence_id,
                        }
                    ),
                    observed.time_samples_seconds,
                    observed.topology_hashes,
                    observed.cache_sha256,
                    observed.recorded_frame_count,
                )
            finally:
                # Keep every dispatched native export for read-only recovery,
                # including one whose later consumer observation failed.
                if not dispatched:
                    shutil.rmtree(directory, ignore_errors=True)
            return observed
