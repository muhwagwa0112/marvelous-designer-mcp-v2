"""Combine fixed in-process Qt reads with this run's trusted import provenance.

Qt supplies timeline rate and recording mode, never a running-solver observation.
Neither a requested range nor the motion observer's sparse pose probes supplies
recording cadence. Missing measured axes remain explicit observation refusals.
"""

from __future__ import annotations

from copy import deepcopy
from fractions import Fraction
from pathlib import Path

from .native_animation_recording import (
    AnimationObservationUnavailable,
    NativeRecordingReadback,
)
from .presets.simulation_profiles import SimulationError
from .qt_dependencies import QT_VERSION
from .recording_mode_transition import ADAPTER as POST_EVENT_ADAPTER
from .recording_mode_transition import supported as supports_post_event_mode
from .scene.snapshots import ObservedSnapshot, snapshot_hash
from .shared.codec import digest, verify
from .shared.protocol import ProtocolError, sha256, strict_uuid

QT_WORKFLOW = "qt_animation_state"
QT_CAPABILITY = "workflow." + QT_WORKFLOW
RECORDING_CAPABILITY = "api.utility_api.SetAnimationRecording"
MODE_ADAPTER = "qt_recording_mode_matches"
RECORD_ACTION = "action_RecordAnimation"


def _mapping(value):
    return value if isinstance(value, dict) else {}


def _positive_int(value):
    return type(value) is int and value > 0


class NativeQtRecordingReader:
    """Trusted registration template; bind_context captures one runner only.

    A loaded_motion_match may supply individual ``motion`` / ``rest_pose``
    matches using scope=measured|native_matched, evidence_id, and
    matched_declared_source_sha256. Its existing clip/skeleton match alone does
    not establish either hash axis. declared_input rest pose always refuses.

    Optional loaded.recording_cache contains path, mesh_paths, cache_sha256,
    export_receipt and the same instance/document/import scope as loaded. Its
    cadence is read from the real authored USD samples, not supplied numbers.
    Alternatively the installed animation.motion_load.host_cadence is signed
    prior metadata: scope=measured_host_recording_cadence, runtime_fingerprint,
    qt_version, fps_numerator/denominator, sample_every_frames, evidence_id and
    measurement containing cache_sha256 and time_samples_seconds. No metadata
    is created or signed here, and no context.plan value is read.
    """

    recording_scope = "recording_mode"

    def __init__(self, *, context=None):
        self.context = context

    def bind_context(self, context):
        return NativeQtRecordingReader(context=context)

    def preflight(self, session):
        """Require installed fixed getters and the native same-call mode binding."""
        if self.context is not None and self.context.session is not session:
            raise SimulationError("NATIVE_RECORDING_SESSION_MISMATCH")
        bindings = _mapping(getattr(session.bridge, "bindings", None))
        qt = _mapping(bindings.get(QT_CAPABILITY))
        native = _mapping(bindings.get(RECORDING_CAPABILITY))
        missing = []
        if not qt:
            missing.append("installed workflow.qt_animation_state binding")
        elif any(
            qt.get(key) != value
            for key, value in (
                ("kind", "workflow"),
                ("workflow", QT_WORKFLOW),
                ("module", None),
                ("function", None),
            )
        ) or qt.get("effects") != ["scene_read"]:
            missing.append("fixed read-only workflow.qt_animation_state binding")
        if not native:
            missing.append("installed native api.utility_api.SetAnimationRecording binding")
        else:
            if any(
                native.get(key) != value
                for key, value in (
                    ("kind", "api"),
                    ("module", "utility_api"),
                    ("function", "SetAnimationRecording"),
                    ("workflow", None),
                    ("signature", "SetAnimationRecording(arg0: bool) -> None"),
                )
            ):
                missing.append("native SetAnimationRecording(bool) binding")
            required = native.get("required_postconditions", ())
            adapter = native.get("postcondition_adapter")
            if adapter is None and isinstance(required, (list, tuple)) and len(required) == 1:
                adapter = required[0]
            if adapter != MODE_ADAPTER and not supports_post_event_mode(session):
                missing.append("SetAnimationRecording same-call adapter qt_recording_mode_matches")
            if (
                type(native.get("runtime_fingerprint")) is not str
                or not native["runtime_fingerprint"]
            ):
                missing.append("runtime-qualified native SetAnimationRecording binding")
        if QT_VERSION != "6.10.3":
            missing.append("installed MD in-process Qt binding for exactly Qt 6.10.3")
        if missing:
            raise AnimationObservationUnavailable(
                missing,
                observation={
                    "recording_scope": "unobserved",
                    "recording_mode": None,
                    "qt_workflow_installed": bool(qt),
                    "native_recording_binding_installed": bool(native),
                    "installed_mode_adapter": native.get("postcondition_adapter"),
                    "required_qt_version": "6.10.3",
                },
            )

    def _loaded(self, session, snapshot):
        if self.context is None:
            raise AnimationObservationUnavailable(("context-bound trusted loaded motion reader",))
        if self.context.session is not session:
            raise SimulationError("NATIVE_RECORDING_SESSION_MISMATCH")
        if (
            not isinstance(snapshot, ObservedSnapshot)
            or snapshot.source is not session
            or snapshot.value.get("document_id") != session.document_id
            or snapshot.value.get("instance") != session.instance.to_dict()
        ):
            raise SimulationError("NATIVE_RECORDING_SNAPSHOT_SCOPE_MISMATCH")
        loaded = _mapping(self.context.loaded)
        if not loaded:
            return loaded
        if (
            loaded.get("instance") != session.instance.to_dict()
            or loaded.get("document_id") != session.document_id
            or type(loaded.get("document_generation")) is not int
            or loaded["document_generation"] != session.document_generation
        ):
            raise SimulationError("NATIVE_RECORDING_READBACK_SCOPE_MISMATCH")
        receipt = _mapping(loaded.get("import_receipt"))
        if receipt.get("request_id") != loaded.get("import_request_id"):
            raise SimulationError("NATIVE_RECORDING_READBACK_SCOPE_MISMATCH")
        try:
            strict_uuid(loaded.get("import_request_id"))
            for key in ("motion_sha256", "rest_pose_sha256"):
                sha256(loaded.get(key))
        except ProtocolError as error:
            raise SimulationError("NATIVE_RECORDING_READBACK_SCOPE_MISMATCH") from error
        return loaded

    @staticmethod
    def _hash_provenance(loaded, axis):
        match = _mapping(loaded.get("loaded_motion_match"))
        measured = _mapping(match.get(axis))
        provenance = measured.get("scope")
        if axis == "rest_pose" and loaded.get("load_rest_pose_provenance") == "declared_input":
            return "declared_input"
        if (
            match.get("scope") == "trusted_loaded_motion_observation"
            and match.get("evidence_id") == loaded.get("motion_evidence_id")
            and type(match.get("evidence_id")) is str
            and match["evidence_id"]
            and match.get("clip_identity") == loaded.get("clip_identity")
            and match.get("skeleton_identity") == loaded.get("skeleton_identity")
            and type(measured.get("evidence_id")) is str
            and measured["evidence_id"]
            and type(provenance) is str
            and provenance in {"measured", "native_matched"}
            and measured.get("matched_declared_source_sha256") == loaded.get(axis + "_sha256")
        ):
            return provenance
        return "declared_input"

    @staticmethod
    def _sample_cadence(times, rate):
        if not isinstance(times, (list, tuple)) or len(times) < 2:
            return None
        if any(type(value) not in (int, float) for value in times):
            return None
        try:
            frames = [Fraction(str(value)) * rate for value in times]
        except (ValueError, OverflowError):
            return None
        intervals = [b - a for a, b in zip(frames, frames[1:], strict=False)]
        # Cache readers expose float seconds, so permit only their rounding error.
        step = round(intervals[0])
        if step <= 0 or any(abs(value - step) > Fraction(1, 1_000_000) for value in intervals):
            return None
        return step

    def _cadence(self, session, loaded, rate, fingerprint):
        cache = _mapping(loaded.get("recording_cache"))
        if cache:
            from .adapters.simulation import settled_result
            from .artifacts.paths import checked_path
            from .artifacts.usd_cache import read_usd_cache
            from .shared.bootstrap import file_digest

            if any(
                cache.get(key) != loaded.get(key)
                for key in ("instance", "document_id", "document_generation", "import_request_id")
            ) or not settled_result(_mapping(cache.get("export_receipt"))):
                return None, {"source": "exported_cache", "reason": "cache scope/receipt mismatch"}
            try:
                strict_uuid(cache["export_receipt"].get("request_id"))
                sha256(cache.get("cache_sha256"))
                path = checked_path(
                    Path(cache["path"]),
                    tuple(Path(root).resolve() for root in session.bridge.output_roots),
                )
                if file_digest(path) != cache["cache_sha256"]:
                    raise ValueError("EXPORTED_CACHE_CHANGED")
                value = read_usd_cache(
                    path, mesh_paths=cache["mesh_paths"], allow_local_material_connections=True
                )
                if value["cache_sha256"] != cache["cache_sha256"]:
                    raise ValueError("EXPORTED_CACHE_CHANGED")
                step = self._sample_cadence(value["time_samples_seconds"], rate)
                return step, {
                    "source": "actual_exported_cache",
                    "cache_sha256": value["cache_sha256"],
                    "evidence_id": value["evidence_id"],
                    "time_samples_seconds": value["time_samples_seconds"],
                }
            except (KeyError, TypeError, ValueError, OSError, ImportError) as error:
                return None, {"source": "exported_cache", "reason": str(error)}
        profiles = _mapping(getattr(session.bridge, "domain_profiles", None))
        profile = _mapping(_mapping(profiles.get("animation")).get("motion_load"))
        prior = _mapping(loaded.get("host_cadence") or profile.get("host_cadence"))
        if not prior:
            return None, {"source": "unobserved"}
        measurement = _mapping(prior.get("measurement"))
        secret = getattr(session.bridge, "secret", None)
        step = self._sample_cadence(measurement.get("time_samples_seconds"), rate)
        try:
            sha256(measurement.get("cache_sha256"))
            authenticated = bool(secret) and verify(prior, secret)
        except (TypeError, ValueError):
            authenticated = False
        if (
            not authenticated
            or prior.get("scope") != "measured_host_recording_cadence"
            or prior.get("runtime_fingerprint") != fingerprint
            or prior.get("qt_version") != "6.10.3"
            or not _positive_int(prior.get("fps_numerator"))
            or not _positive_int(prior.get("fps_denominator"))
            or Fraction(prior["fps_numerator"], prior["fps_denominator"]) != rate
            or not _positive_int(prior.get("sample_every_frames"))
            or prior["sample_every_frames"] != step
            or type(prior.get("evidence_id")) is not str
            or not prior["evidence_id"]
        ):
            return None, {
                "source": "installed_host_cadence",
                "reason": "signed measured cadence unavailable or mismatched",
            }
        return step, {
            "source": "signed_prior_measured_host_cadence",
            "evidence_id": prior["evidence_id"],
            "measurement": deepcopy(measurement),
        }

    def __call__(self, session, snapshot):
        self.preflight(session)
        loaded = self._loaded(session, snapshot)
        observation = {
            "recording_scope": "unobserved",
            "recording_mode": None,
            "solver_running_observed": False,
            "required_qt_version": "6.10.3",
        }
        try:
            qt = session.read(QT_WORKFLOW)
        except Exception as error:
            observation["qt_read_error"] = str(error)
            raise AnimationObservationUnavailable(
                ("real in-process Qt qt_animation_state read: " + str(error),),
                observation=observation,
            ) from error
        observation["qt"] = deepcopy(qt)
        qt = _mapping(qt)
        missing = []
        fingerprint = snapshot.value.get("runtime_fingerprint")
        native = session.bridge.bindings[RECORDING_CAPABILITY]
        runtime_matched = bool(fingerprint) and native.get("runtime_fingerprint") == fingerprint
        observation["native_recording_binding_runtime_matches"] = runtime_matched
        if not runtime_matched:
            missing.append("SetAnimationRecording binding matching the observed MD runtime")
        trusted_qt = (
            qt.get("available") is True
            and qt.get("source") == "in_process_qt_read_only"
            and type(qt.get("pid")) is int
            and qt["pid"] == session.instance.pid
        )
        if not trusted_qt:
            missing.append("available in-process Qt animation state for this MD process")
        record = _mapping(_mapping(qt.get("controls")).get("record"))
        action = _mapping(record.get("action"))
        armed = qt.get("recording_armed")
        if type(armed) is bool:
            observation["recording_armed"] = armed
        mode_observed = (
            runtime_matched
            and trusted_qt
            and type(armed) is bool
            and record.get("object_name") == RECORD_ACTION
            and record.get("class_name") == "QAction"
            and record.get("parent_object_name") == "CLO"
            and action.get("checkable") is True
            and action.get("checked") is armed
        )
        if mode_observed:
            observation.update(
                recording_scope="recording_mode",
                recording_mode=armed,
                mode_adapter=POST_EVENT_ADAPTER
                if supports_post_event_mode(session)
                else MODE_ADAPTER,
            )
        else:
            missing.append(
                "SetAnimationRecording-equivalent checked QAction action_RecordAnimation owned by "
                "CLO"
            )
        numerator, denominator = qt.get("fps_numerator"), qt.get("fps_denominator")
        rate = (
            Fraction(numerator, denominator)
            if (trusted_qt and _positive_int(numerator) and _positive_int(denominator))
            else None
        )
        if rate is None or rate > 1000:
            rate = None
            missing.append("actual Qt animation rate as positive FPS numerator/denominator")
        if not loaded:
            missing.append("trusted loaded motion document identity and native import receipt")
        observation["loaded"] = deepcopy(loaded)
        motion_provenance = self._hash_provenance(loaded, "motion")
        rest_provenance = self._hash_provenance(loaded, "rest_pose")
        observation.update(
            motion_hash_provenance=motion_provenance, rest_pose_hash_provenance=rest_provenance
        )
        for axis, provenance in (("motion", motion_provenance), ("rest_pose", rest_provenance)):
            if provenance not in {"measured", "native_matched"}:
                missing.append(
                    "trusted measured/native-matched "
                    + axis
                    + " hash axis linked to this document/import; provenance="
                    + provenance
                )
        if any(
            type(loaded.get(key)) is not str or not loaded[key]
            for key in ("clip_identity", "skeleton_identity", "motion_evidence_id")
        ):
            missing.append("trusted measured loaded clip/skeleton identity and motion evidence")
        cadence, cadence_evidence = (
            self._cadence(session, loaded, rate, fingerprint)
            if rate
            else (None, {"source": "unobserved", "reason": "actual Qt rate unavailable"})
        )
        observation.update(sample_every_frames=cadence, cadence=cadence_evidence)
        if cadence is None:
            missing.append(
                "recording sampling cadence from actual exported cache samples or installed signed "
                "prior measured host cadence"
            )
        if missing:
            raise AnimationObservationUnavailable(missing, observation=observation)
        return NativeRecordingReadback(
            source=session,
            snapshot_sha256=snapshot_hash(snapshot.value),
            document_id=loaded["document_id"],
            document_generation=loaded["document_generation"],
            import_request_id=loaded["import_request_id"],
            motion_sha256=loaded["motion_sha256"],
            rest_pose_sha256=loaded["rest_pose_sha256"],
            clip_identity=loaded["clip_identity"],
            skeleton_identity=loaded["skeleton_identity"],
            recording=armed,
            fps_numerator=numerator,
            fps_denominator=denominator,
            sample_every_frames=cadence,
            evidence_id="native-qt-recording:"
            + digest(
                {"snapshot_sha256": snapshot_hash(snapshot.value), "observation": observation}
            ),
            recording_scope="recording_mode",
            recording_armed=armed,
            motion_hash_provenance=motion_provenance,
            rest_pose_hash_provenance=rest_provenance,
        )
