"""Observe animation recording MODE, separately from synchronous solver completion.

The official MD scenario enables recording mode with SetAnimationRecording(True),
then runs simulation: https://developer.marvelousdesigner.com/scenario.html.
RecordingState.recording therefore represents enabled/disabled recording mode, not
live physics activity. A native mode readback, or a Qt flag whose backend provenance
establishes that equivalence, is sufficient. An unqualified checked/armed UI flag is
kept separately. No status getter, solver-running flag or native cache ID is guessed.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from fractions import Fraction

from .adapters.animation import RecordingState
from .adapters.simulation import completed_step_count, settled_result
from .ipc_files import QueuePaths, read_envelope
from .ipc_v4 import CommandPaths
from .presets.simulation_profiles import SimulationError
from .recording_candidate import recording_layer_candidate
from .scene.snapshots import ObservedSnapshot, snapshot_hash
from .shared.call_binding import normalize_call
from .shared.codec import NativeCodec, digest
from .shared.command_v4 import COMMAND_VERSION, parse_command, validate_receipt_v4
from .shared.protocol import sha256, strict_uuid, validate_receipt, validate_request

RECORDING_OBSERVER = "native_animation_recording_v1"
ACTUAL_STATE_OBSERVER = "native_animation_recording_state_v1"
RECORDING_MODE_SCOPES = frozenset({"recording_mode", "actual_recording"})
__all__ = [
    "RECORDING_OBSERVER",
    "ACTUAL_STATE_OBSERVER",
    "RECORDING_MODE_SCOPES",
    "AnimationObservationUnavailable",
    "NativeRecordingReadback",
    "NativeRecordingObserver",
    "NativeRecordingContext",
]
MISSING_NATIVE_SURFACES = (
    "observed animation recording-mode enabled/disabled flag; a Qt checked flag is usable "
    "when backend provenance establishes equivalence to SetAnimationRecording mode",
    "observed recording sampling cadence in frames per sample",
    "measured/native-matched motion and rest-pose observations linked to the document/import; "
    "declared source hashes alone do not establish this match",
)
OBSERVATION_LIMITS = (
    "animation frame getters and GetAnimationLayerFrameRange report timeline/layer ranges, "
    "not recording mode",
    "an unqualified Qt/UIA action_RecordAnimation checked flag remains recording_armed; "
    "recording mode requires backend equivalence, not proof of live physics activity",
    "motion_loaded_v1 compares semantic clip/skeleton identity, but its rest_pose_source "
    "is declared_input",
    "cache provenance combines observed recording mode, owned start/stop receipts, "
    "synchronous solver completion and actual exported samples; no native revision ID",
)


class AnimationObservationUnavailable(SimulationError):
    def __init__(self, missing_native_surfaces=MISSING_NATIVE_SURFACES, *, observation=None):
        super().__init__("NATIVE_ANIMATION_OBSERVATION_UNAVAILABLE")
        self.missing_native_surfaces = tuple(missing_native_surfaces)
        self.observation = deepcopy(observation)

    def refusal(self):
        result = {
            "status": "blocked",
            "reason_code": self.reason_code,
            "effect_state": "none",
            "native_started": False,
            "loaded_verified": False,
            "animation_complete": False,
            "recording_state_scope": "recording_mode",
            "required_observation_adapter": ACTUAL_STATE_OBSERVER,
            "missing_native_surfaces": list(self.missing_native_surfaces),
            "observation_limits": list(OBSERVATION_LIMITS),
        }
        if self.observation is not None:
            result["observation"] = deepcopy(self.observation)
        return result


@dataclass(frozen=True)
class NativeRecordingReadback:
    """Output of trusted host integration code; never deserialized from caller JSON.

    The document/import fields are code-owned receipt provenance. Motion/pose hashes
    identify the declared inputs to which a measured host observation was matched;
    they are not undocumented native hash getters. The provenance fields distinguish
    that match from merely copying the inputs. recording_scope='recording_mode' means
    the enabled/disabled mode documented for SetAnimationRecording, not a running
    solver. A Qt flag may supply recording only with established backend equivalence;
    otherwise it supplies recording_armed alone. The legacy 'actual_recording' scope
    is accepted with the same mode semantics, without any live-physics claim.
    """

    source: object
    snapshot_sha256: str
    document_id: str
    document_generation: int
    import_request_id: str
    motion_sha256: str
    rest_pose_sha256: str
    clip_identity: str
    skeleton_identity: str
    recording: bool | None
    fps_numerator: int
    fps_denominator: int
    sample_every_frames: int
    evidence_id: str
    recording_scope: str = "unobserved"
    recording_armed: bool | None = None
    motion_hash_provenance: str = "declared_input"
    rest_pose_hash_provenance: str = "declared_input"


class NativeRecordingObserver:
    """Stable registration template: NativeRecordingObserver(state_reader=None).

    bind(session) returns a separate NativeRecordingContext for each runner. The
    optional reader is trusted integration code; otherwise the context resolves
    ACTUAL_STATE_OBSERVER from the bridge registry. Reader calls have the fixed
    signature reader(session, snapshot) -> RecordingState | NativeRecordingReadback.
    """

    def __init__(self, *, state_reader=None):
        self.state_reader = state_reader

    def bind(self, session):
        return NativeRecordingContext(session, state_reader=self.state_reader)


class NativeRecordingContext:
    """Stable per-run constructor: NativeRecordingContext(session, state_reader=None).

    A combined reader may optionally implement bind_context(context) -> reader.
    That binding runs once per reader registration and only captures this context;
    it must not dispatch native operations. The returned reader retains the two-arg
    (session, snapshot) call signature and can use context.loaded / context.plan to
    correlate measured observations with the code-owned import/range provenance.
    Declared hashes in those mappings are never themselves measured-match evidence.

    Lifecycle: bind_loaded_motion(motion, loaded_report, snapshot), then
    bind_plan(recording_id, range_plan, motion, requested_solver_steps=...), then
    remember_start, remember_simulation, remember_stop, or off-mode preparation
    followed by remember_range for a synchronous native range. The animation runner owns
    these lifecycle calls; the combined reader supplies observations only.
    """

    def __init__(self, session, *, state_reader=None):
        self.session = session
        self.state_reader = state_reader
        self._reader_source = None
        self._bound_reader = None
        self.loaded = None
        self.plan = None
        self.started = None
        self.stopped = None
        self.range_recording = None
        self.last_readback = None
        self.hash_match_provenance = None
        self.simulation = None

    def preflight(self):
        source = self.state_reader
        if source is None:
            source = self.session.bridge.observation_adapters.get(ACTUAL_STATE_OBSERVER)
        if source is not self._reader_source:
            binder = getattr(source, "bind_context", None)
            reader = binder(self) if callable(binder) else source
            self._reader_source, self._bound_reader = source, reader
        reader = self._bound_reader
        if not callable(reader):
            raise AnimationObservationUnavailable()
        # An integration can declare its observation scope without invoking MD. Qt
        # checked/armed readers retain their limited scope unless their integration
        # establishes equivalence to the native recording MODE. No running-solver
        # observation is required. Original RecordingState readers need no new flag.
        scope = getattr(reader, "recording_scope", None)
        if scope is not None and scope not in RECORDING_MODE_SCOPES:
            raise AnimationObservationUnavailable(
                (MISSING_NATIVE_SURFACES[0],), observation={"recording_scope": scope}
            )
        # A delegate's own dependency refusal must also happen before motion import.
        preflight = getattr(reader, "preflight", None)
        if preflight is not None:
            preflight(self.session)
        return reader

    def _snapshot_scope(self, snapshot):
        session = self.session
        if (
            not isinstance(snapshot, ObservedSnapshot)
            or snapshot.source is not session
            or snapshot.value.get("document_id") != session.document_id
            or snapshot.value.get("instance") != session.instance.to_dict()
        ):
            raise SimulationError("NATIVE_RECORDING_SNAPSHOT_SCOPE_MISMATCH")
        return snapshot_hash(snapshot.value)

    def bind_loaded_motion(self, motion, loaded, snapshot):
        seal = self._snapshot_scope(snapshot)
        result = loaded.get("result") or {}
        if (
            loaded.get("loaded_verified") is not True
            or loaded.get("source_sha256") != motion.source_sha256
            or not all(
                type(loaded.get(key)) is str and loaded[key]
                for key in ("clip_identity", "skeleton_identity", "evidence_id")
            )
        ):
            raise SimulationError("NATIVE_RECORDING_LOADED_MOTION_REQUIRED")
        strict_uuid(result.get("request_id"))
        motion.validate_file()
        detail = loaded.get("observation")
        detail = detail if isinstance(detail, dict) else {}
        load_provenance = detail.get("provenance")
        load_provenance = load_provenance if isinstance(load_provenance, dict) else {}
        self.loaded = {
            "instance": deepcopy(self.session.instance.to_dict()),
            "document_id": self.session.document_id,
            "document_generation": self.session.document_generation,
            "import_request_id": result["request_id"],
            "import_receipt": deepcopy(result),
            "motion_sha256": motion.source_sha256,
            "rest_pose_sha256": motion.rest_pose_sha256,
            "clip_identity": loaded["clip_identity"],
            "skeleton_identity": loaded["skeleton_identity"],
            "motion_evidence_id": loaded["evidence_id"],
            "snapshot_sha256": seal,
            "declared_source_hashes": {
                "motion_sha256": motion.source_sha256,
                "rest_pose_sha256": motion.rest_pose_sha256,
            },
            "loaded_motion_match": {
                "scope": "trusted_loaded_motion_observation",
                "evidence_id": loaded["evidence_id"],
                "clip_identity": loaded["clip_identity"],
                "skeleton_identity": loaded["skeleton_identity"],
                **(
                    {
                        'motion': {
                            'scope': 'native_matched',
                            'evidence_id': loaded['evidence_id'],
                            'matched_declared_source_sha256': motion.source_sha256,
                        }
                    }
                    if isinstance(detail.get('comparison'), dict)
                    and detail['comparison'].get('matches') is True
                    else {}
                ),
                **(
                    {
                        'rest_pose': {
                            'scope': 'native_matched',
                            'evidence_id': loaded['evidence_id'],
                            'matched_declared_source_sha256': motion.rest_pose_sha256,
                        }
                    }
                    if load_provenance.get('rest_pose_source')
                    == 'native_matched_motion_source_bind_pose'
                    and motion.rest_pose_sha256 == motion.source_sha256
                    and isinstance(detail.get('comparison'), dict)
                    and detail['comparison'].get('matches') is True
                    else {}
                ),
            },
            "load_rest_pose_provenance": load_provenance.get("rest_pose_source", "unspecified"),
        }
        self.plan = self.started = self.stopped = self.last_readback = None
        self.range_recording = None
        self.hash_match_provenance = None
        self.simulation = None

    def bind_plan(
        self, recording_id, range_plan, motion, *, requested_solver_steps=None, capture_range=None
    ):
        strict_uuid(recording_id)
        if self.loaded is None or any(
            self.loaded[key] != value
            for key, value in (
                ("motion_sha256", motion.source_sha256),
                ("rest_pose_sha256", motion.rest_pose_sha256),
            )
        ):
            raise SimulationError("NATIVE_RECORDING_MOTION_CONTEXT_REQUIRED")
        if capture_range is not None:
            from .animation_bindings import MAX_FRAME

            if (
                type(capture_range) is not dict
                or set(capture_range) != {'start_frame', 'end_frame', 'post_roll_frames'}
                or any(type(value) is not int for value in capture_range.values())
                or capture_range['start_frame'] != range_plan['start_frame']
                or capture_range['end_frame'] != range_plan['end_frame'] + 1
                or capture_range['post_roll_frames'] != 1
                or not 0 <= capture_range['start_frame'] <= capture_range['end_frame'] <= MAX_FRAME
            ):
                raise SimulationError('NATIVE_RECORDING_CAPTURE_RANGE_INVALID')
        self.plan = {
            "recording_id": recording_id,
            "range": deepcopy(range_plan),
            "requested_solver_steps": requested_solver_steps,
        }
        if capture_range is not None:
            self.plan['capture_range'] = deepcopy(capture_range)
        self.started = self.stopped = None
        self.range_recording = None
        self.simulation = None

    def __call__(self, session, snapshot):
        if session is not self.session:
            raise SimulationError("NATIVE_RECORDING_SESSION_MISMATCH")
        seal = self._snapshot_scope(snapshot)
        if self.loaded is None:
            raise SimulationError("NATIVE_RECORDING_LOADED_MOTION_REQUIRED")
        if (
            self.loaded["instance"] != session.instance.to_dict()
            or self.loaded["document_id"] != session.document_id
            or self.loaded["document_generation"] != session.document_generation
        ):
            raise SimulationError("NATIVE_RECORDING_READBACK_SCOPE_MISMATCH")
        observed = self.preflight()(session, snapshot)
        if (
            not isinstance(observed, (RecordingState, NativeRecordingReadback))
            or observed.source is not session
            or observed.snapshot_sha256 != seal
            or any(
                getattr(observed, key) != self.loaded[key]
                for key in ("motion_sha256", "rest_pose_sha256")
            )
            or type(observed.evidence_id) is not str
            or not observed.evidence_id
        ):
            raise SimulationError("NATIVE_RECORDING_READBACK_SCOPE_MISMATCH")
        if isinstance(observed, NativeRecordingReadback):
            if type(observed.document_generation) is not int or any(
                getattr(observed, key) != self.loaded[key]
                for key in (
                    "document_id",
                    "document_generation",
                    "import_request_id",
                    "clip_identity",
                    "skeleton_identity",
                )
            ):
                raise SimulationError("NATIVE_RECORDING_READBACK_SCOPE_MISMATCH")
            if observed.recording_scope not in RECORDING_MODE_SCOPES:
                raise AnimationObservationUnavailable(
                    (MISSING_NATIVE_SURFACES[0],),
                    observation={
                        "recording_scope": observed.recording_scope,
                        "recording_armed": observed.recording_armed,
                        "recording_mode": None,
                    },
                )
            if any(
                provenance not in {"measured", "native_matched"}
                for provenance in (
                    observed.motion_hash_provenance,
                    observed.rest_pose_hash_provenance,
                )
            ):
                raise AnimationObservationUnavailable(
                    (MISSING_NATIVE_SURFACES[2],),
                    observation={
                        "motion_hash_provenance": observed.motion_hash_provenance,
                        "rest_pose_hash_provenance": observed.rest_pose_hash_provenance,
                    },
                )
        if type(observed.recording) is not bool:
            raise AnimationObservationUnavailable((MISSING_NATIVE_SURFACES[0],))
        if any(
            type(value) is not int or value <= 0
            for value in (
                observed.fps_numerator,
                observed.fps_denominator,
                observed.sample_every_frames,
            )
        ):
            raise AnimationObservationUnavailable((MISSING_NATIVE_SURFACES[1],))
        sha256(observed.motion_sha256)
        sha256(observed.rest_pose_sha256)
        rate = Fraction(observed.fps_numerator, observed.fps_denominator)
        if rate > 1000:
            raise SimulationError("NATIVE_RECORDING_TIMEBASE_INVALID")
        self.last_readback = observed
        self.hash_match_provenance = {
            "motion": {
                "scope": observed.motion_hash_provenance
                if isinstance(observed, NativeRecordingReadback)
                else "trusted_RecordingState_observation",
                "matched_declared_source_sha256": observed.motion_sha256,
            },
            "rest_pose": {
                "scope": observed.rest_pose_hash_provenance
                if isinstance(observed, NativeRecordingReadback)
                else "trusted_RecordingState_observation",
                "matched_declared_source_sha256": observed.rest_pose_sha256,
            },
            "evidence_id": observed.evidence_id,
            "native_source_hash_getter_assumed": False,
        }
        return RecordingState(
            session,
            seal,
            observed.motion_sha256,
            observed.rest_pose_sha256,
            observed.recording,
            rate.numerator,
            rate.denominator,
            observed.sample_every_frames,
            observed.evidence_id,
        )

    def source_provenance(self):
        if self.loaded is None:
            raise SimulationError("NATIVE_RECORDING_LOADED_MOTION_REQUIRED")
        return deepcopy(
            {
                "declared_source_hashes": self.loaded["declared_source_hashes"],
                "loaded_motion_match": self.loaded["loaded_motion_match"],
                "load_rest_pose_provenance": self.loaded["load_rest_pose_provenance"],
                "recording_observer_hash_matches": self.hash_match_provenance,
                "instance": self.loaded["instance"],
                "document_id": self.loaded["document_id"],
                "document_generation": self.loaded["document_generation"],
                "import_request_id": self.loaded["import_request_id"],
                "recording_state_scope": "recording_mode",
                "solver_scope": "synchronous_completion_receipts; no live physics flag assumed",
            }
        )

    def _receipt(self, recording_id, receipt, state, active):
        if (
            self.plan is None
            or recording_id != self.plan["recording_id"]
            or not settled_result(receipt)
            or not isinstance(state, RecordingState)
            or state.source is not self.session
            or state.recording is not active
            or self.last_readback is None
            or state.evidence_id != self.last_readback.evidence_id
            or state.snapshot_sha256 != self.last_readback.snapshot_sha256
        ):
            raise SimulationError("NATIVE_RECORDING_LIFECYCLE_UNOBSERVED")
        strict_uuid(receipt.get("request_id"))
        return self.last_readback

    def remember_start(self, recording_id, receipt, state):
        observed = self._receipt(recording_id, receipt, state, True)
        if self.started is not None or self.stopped is not None or self.range_recording is not None:
            raise SimulationError("NATIVE_RECORDING_LIFECYCLE_ALREADY_CLAIMED")
        self.started = {
            "recording_id": recording_id,
            "request_id": receipt["request_id"],
            "evidence_id": observed.evidence_id,
            "snapshot_sha256": state.snapshot_sha256,
            "import_request_id": self.loaded["import_request_id"],
            "receipt": deepcopy(receipt),
            "recording_mode": True,
        }

    def remember_simulation(self, recording_id, report, *, preparation_state=None):
        """Use the runner's actual synchronous receipts; mode alone proves no solver work."""
        preparation = preparation_state is not None
        if (
            self.plan is None
            or self.stopped is not None
            or self.range_recording is not None
            or recording_id != self.plan["recording_id"]
            or (
                not preparation
                and (self.started is None or self.started["recording_id"] != recording_id)
            )
            or (
                preparation
                and (
                    self.started is not None
                    or not isinstance(preparation_state, RecordingState)
                    or preparation_state.source is not self.session
                    or preparation_state.recording is not False
                    or self.last_readback is None
                    or preparation_state.evidence_id != self.last_readback.evidence_id
                    or preparation_state.snapshot_sha256 != self.last_readback.snapshot_sha256
                )
            )
            or type(report) is not dict
        ):
            raise SimulationError("NATIVE_RECORDING_SOLVER_RECEIPT_SCOPE_MISMATCH")
        requested, completed = report.get("requested_steps"), report.get("completed_steps")
        if (
            type(requested) is not int
            or requested <= 0
            or type(completed) is not int
            or not 0 <= completed <= requested
            or self.plan["requested_solver_steps"] not in (None, requested)
            or type(report.get("attempted_chunks")) is not list
        ):
            raise SimulationError("NATIVE_RECORDING_SOLVER_BUDGET_MISMATCH")
        receipts, confirmed_steps, all_confirmed = [], 0, True
        seen = set() if preparation else {self.started["request_id"]}
        for chunk in report["attempted_chunks"]:
            count, receipt = chunk.get("requested_steps"), chunk.get("result")
            if type(count) is not int or count <= 0 or type(receipt) is not dict:
                raise SimulationError("NATIVE_RECORDING_SOLVER_RECEIPT_SCOPE_MISMATCH")
            strict_uuid(receipt.get("request_id"))
            if receipt["request_id"] in seen:
                raise SimulationError("NATIVE_RECORDING_SOLVER_RECEIPT_REUSED")
            seen.add(receipt["request_id"])
            observed_count = completed_step_count(receipt, count)
            if observed_count is None:
                all_confirmed = False
            elif not all_confirmed:
                raise SimulationError("NATIVE_RECORDING_SOLVER_RECEIPT_ORDER_INVALID")
            else:
                confirmed_steps += observed_count
            receipts.append({"requested_steps": count, "receipt": deepcopy(receipt)})
        if completed != confirmed_steps or (
            report.get("status") == "completed" and (not all_confirmed or completed != requested)
        ):
            raise SimulationError("NATIVE_RECORDING_SOLVER_COMPLETION_UNOBSERVED")
        self.simulation = {
            "recording_id": recording_id,
            "import_request_id": self.loaded["import_request_id"],
            "start_request_id": None if preparation else self.started["request_id"],
            "requested_steps": requested,
            "completed_steps": completed,
            "status": report.get("status"),
            "receipts": receipts,
            "synchronous_calls_returned": report.get("native_inflight") is False
            and report.get("native_inflight_possible") is False
            and report.get("effect_state") != "unknown",
        }
        if preparation:
            self.simulation.update(
                scope="synchronous_range_preparation",
                recording_mode=False,
                evidence_id=preparation_state.evidence_id,
                snapshot_sha256=preparation_state.snapshot_sha256,
                solver_continuity_verified=False,
            )

    def require_range_binding(self, operation):
        """Only the installed native range contract can supply this backend."""
        bridge = self.session.bridge
        if bridge.profile_version not in (3, COMMAND_VERSION):
            raise SimulationError("NATIVE_RECORDING_RANGE_RECEIPT_PROTOCOL_UNSUPPORTED")
        binding = self.session.binding(operation)
        if (
            operation.get("capability_id") != "api.utility_api.RunAnimationRecording"
            or operation.get("module") != "utility_api"
            or operation.get("function") != "RunAnimationRecording"
            or "animation_layer_recorded" not in binding.get("required_postconditions", ())
        ):
            raise SimulationError("NATIVE_RECORDING_RANGE_CONTRACT_REQUIRED")
        return binding

    def _signed_range_receipt(self, result, operation, before_snapshot):
        """Authenticate the returned range only; never reconcile/replay an unknown call."""
        binding = self.require_range_binding(operation)
        expected = normalize_call(operation, binding)
        capture = self.plan.get('capture_range') or self.plan['range']
        values = [float(capture[key]) for key in ("start_frame", "end_frame")]
        if expected["args"] != values or expected["kwargs"]:
            raise SimulationError("NATIVE_RECORDING_RANGE_ARGUMENTS_MISMATCH")
        return self._signed_operation_receipt(result, expected, before_snapshot, binding)

    def _signed_operation_receipt(self, result, operation, before_snapshot, binding):
        """Common range/frame receipt authentication; never replace an uncertain result."""
        session, bridge = self.session, self.session.bridge
        expected = normalize_call(operation, binding)
        self._snapshot_scope(before_snapshot)
        document = before_snapshot.value.get("document_observation") or {}
        if (
            document.get("document_id") != self.loaded["document_id"]
            or document.get("document_generation") != self.loaded["document_generation"]
            or type(document.get("active_path")) is not str
            or not document["active_path"]
            or self.loaded["document_id"] != session.document_id
            or self.loaded["document_generation"] != session.document_generation
            or self.loaded["instance"] != session.instance.to_dict()
        ):
            raise SimulationError("NATIVE_RECORDING_RANGE_DOCUMENT_CHANGED")
        request_id = strict_uuid(result.get("request_id"))
        if bridge.profile_version == 3:
            paths = QueuePaths(bridge.root / "queue", session.instance)
            signed_request = validate_request(
                session.coordinator.get_request(request_id)["payload"],
                bridge.secret,
                instance=session.instance,
            )
            request = signed_request
            signed_receipt = validate_receipt(
                read_envelope(paths.file("responses", request_id)),
                signed_request,
                bridge.secret,
            )
        else:
            paths = CommandPaths(bridge.root / "queue", session.instance)
            command = parse_command(
                read_envelope(paths.file("commands", request_id)),
                bridge.secret,
                instance=session.instance,
                authority_root=str(bridge.authority_root),
                authorize_entry=False,
                accepted_versions=bridge.accepted_command_versions,
            )
            signed_request, request = dict(command.raw_envelope), command.request_view
            signed_receipt = validate_receipt_v4(
                read_envelope(paths.file("receipts", request_id)),
                command,
                secret=bridge.secret,
                physical_instance_key=session.instance.key,
                plugin_nonce=session.instance.plugin_session_nonce,
            )
            if (
                signed_receipt["document_generation"] != self.loaded["document_generation"]
                or signed_receipt["native_entry_state"] != "returned"
                or signed_receipt["return_kind"] != "synchronous"
            ):
                raise SimulationError("NATIVE_RECORDING_RANGE_SIGNED_SCOPE_MISMATCH")
        actual = request["operation"]
        if (
            request["document_id"] != signed_receipt["document_id"]
            or request["document_id"] != self.loaded["document_id"]
            or request["session_id"] != bridge.session_id
            or request["instance"] != self.loaded["instance"]
            or request["config_sha256"] != bridge.config_sha256
            or request["contract_sha256"] != binding["contract_sha256"]
            or any(
                actual.get(key) != expected[key]
                for key in ("kind", "capability_id", "module", "function", "workflow", "args")
            )
            or {
                key: value
                for key, value in actual.get("kwargs", {}).items()
                if key != "__marvd_guard_v3"
            }
            != expected["kwargs"]
            or actual.get("kwargs", {}).get("__marvd_guard_v3", {}).get("project_path")
            != document["active_path"]
        ):
            raise SimulationError("NATIVE_RECORDING_RANGE_SIGNED_SCOPE_MISMATCH")
        native = signed_receipt["operation_result"]
        if (
            not settled_result(native)
            or native.get("native_started") is not True
            or native.get("evidence_origin") != "md_native"
            or native.get("postcondition_state") != "passed"
            or native.get("effect_state") != "applied"
            or any(
                result.get(key) != native.get(key)
                for key in (
                    "request_id",
                    "native_started",
                    "transport_state",
                    "api_outcome",
                    "postcondition_state",
                    "effect_state",
                    "result",
                    "artifacts",
                    "evidence_origin",
                )
            )
        ):
            raise SimulationError("NATIVE_RECORDING_RANGE_SIGNED_RESULT_MISMATCH")
        return signed_receipt, signed_request

    def require_frame_binding(self, operation, *, expected_function=None):
        binding = self.session.binding(operation)
        function = operation.get('function')
        if (
            operation.get('kind') != 'api'
            or operation.get('module') != 'utility_api'
            or function
            not in {'SetStartAnimationFrame', 'SetEndAnimationFrame', 'MoveAnimationFrame'}
            or (expected_function is not None and function != expected_function)
            or operation.get('capability_id') != 'api.utility_api.' + function
            or 'animation_frame_matches' not in binding.get('required_postconditions', ())
            or 'scene_write' not in binding.get('effects', ())
            or set(binding.get('effects', ())) - {'scene_read', 'scene_write'}
        ):
            raise SimulationError('NATIVE_RECORDING_FRAME_CONTRACT_REQUIRED')
        return binding

    def remember_export_frame(self, recording_id, receipt, *, operation, before_snapshot):
        if (
            self.plan is None
            or recording_id != self.plan['recording_id']
            or self.range_recording is None
            or not self.plan.get('capture_range')
        ):
            raise SimulationError('NATIVE_RECORDING_EXPORT_RANGE_CONTEXT_REQUIRED')
        restoration = self.range_recording['export_range_restoration']
        steps = restoration['steps']
        required = [
            ('SetEndAnimationFrame', self.plan['range']['end_frame']),
            ('MoveAnimationFrame', self.plan['range']['start_frame']),
        ]
        if len(steps) >= len(required) or restoration['verified']:
            raise SimulationError('NATIVE_RECORDING_EXPORT_RANGE_ALREADY_CLAIMED')
        function, frame = required[len(steps)]
        binding = self.require_frame_binding(operation)
        expected = normalize_call(operation, binding)
        if (
            expected['function'] != function
            or expected['args'] != [float(frame)]
            or expected['kwargs']
            or receipt.get('request_id')
            in {
                self.range_recording['request_id'],
                self.loaded['import_request_id'],
                *(step['receipt']['request_id'] for step in steps),
            }
        ):
            raise SimulationError('NATIVE_RECORDING_EXPORT_RANGE_ARGUMENTS_MISMATCH')
        signed, request = self._signed_operation_receipt(
            receipt, expected, before_snapshot, binding
        )
        value = NativeCodec().decode(receipt['result'])
        observed = value.get('postcondition') if type(value) is dict else None
        if (
            type(observed) is not dict
            or value.get('native_return', object()) is not None
            or observed.get('adapter') != 'animation_frame_matches'
            or type(observed.get('frame')) not in (int, float)
            or observed['frame'] != observed.get('expected')
            or observed['frame'] != frame
        ):
            raise SimulationError('NATIVE_RECORDING_EXPORT_FRAME_UNOBSERVED')
        steps.append(
            {
                'operation': deepcopy(expected),
                'receipt': deepcopy(receipt),
                'signed_request': request,
                'signed_receipt': signed,
            }
        )

    def require_timeline(self, frame_range, *, current_frame=None, stopped=False):
        """Observe actual native Qt controls; timeline metadata never proves cache samples."""
        observed = self.session.read('qt_animation_state')
        if (
            type(observed) is not dict
            or observed.get('available') is not True
            or observed.get('source') != 'in_process_qt_read_only'
            or observed.get('pid') != self.session.instance.pid
            or any(
                type(observed.get(key)) is not int or observed[key] != frame_range[key]
                for key in ('start_frame', 'end_frame')
            )
            or any(
                type(observed.get(key)) is not int or observed[key] <= 0
                for key in ('fps_numerator', 'fps_denominator')
            )
            or Fraction(observed['fps_numerator'], observed['fps_denominator'])
            != Fraction(self.plan['range']['fps_numerator'], self.plan['range']['fps_denominator'])
            or (
                current_frame is not None
                and (
                    type(observed.get('current_frame')) is not int
                    or observed['current_frame'] != current_frame
                )
            )
            or (stopped and observed.get('recording_armed') is not False)
        ):
            raise SimulationError('NATIVE_RECORDING_TIMELINE_MISMATCH')
        return observed

    def confirm_export_range(self, recording_id):
        if (
            self.range_recording is None
            or self.plan is None
            or recording_id != self.range_recording['recording_id']
            or recording_id != self.plan['recording_id']
        ):
            raise SimulationError('NATIVE_RECORDING_EXPORT_RANGE_CONTEXT_REQUIRED')
        restoration = self.range_recording['export_range_restoration']
        if len(restoration['steps']) != 2 or restoration['verified']:
            raise SimulationError('NATIVE_RECORDING_EXPORT_RANGE_NOT_RESTORED')
        snapshot = self.session.inspect()
        self._snapshot_scope(snapshot)
        if (
            self.loaded['document_generation'] != self.session.document_generation
            or self.loaded['document_id'] != self.session.document_id
            or self.loaded['instance'] != self.session.instance.to_dict()
        ):
            raise SimulationError('NATIVE_RECORDING_RANGE_DOCUMENT_CHANGED')
        observed = self.require_timeline(
            self.plan['range'], current_frame=self.plan['range']['start_frame'], stopped=True
        )
        restoration.update(verified=True, qt_observation=deepcopy(observed))
        return deepcopy(restoration)

    def remember_range(self, recording_id, receipt, state, *, operation, before_snapshot):
        """Own a synchronous recording candidate; exact sample coverage awaits its cache."""
        observed = self._receipt(recording_id, receipt, state, False)
        if (
            self.started is not None
            or self.stopped is not None
            or self.range_recording is not None
            or self.simulation is None
            or self.simulation.get("scope") != "synchronous_range_preparation"
            or self.simulation["recording_id"] != recording_id
            or self.simulation["import_request_id"] != self.loaded["import_request_id"]
            or self.simulation["status"] != "completed"
            or not self.simulation["synchronous_calls_returned"]
            or not 0 < self.simulation["completed_steps"] == self.simulation["requested_steps"]
            or self.simulation["snapshot_sha256"] != snapshot_hash(before_snapshot.value)
            or any(
                receipt.get("request_id") == chunk["receipt"]["request_id"]
                for chunk in self.simulation["receipts"]
            )
            or receipt.get("request_id") == self.loaded["import_request_id"]
            or any(
                getattr(state, key) != self.plan["range"][key]
                for key in ("fps_numerator", "fps_denominator", "sample_every_frames")
            )
        ):
            raise SimulationError("NATIVE_RECORDING_RANGE_RECEIPT_SCOPE_MISMATCH")
        signed_receipt, signed_request = self._signed_range_receipt(
            receipt, operation, before_snapshot
        )
        value = NativeCodec().decode(receipt["result"])
        observation = value.get("postcondition") if type(value) is dict else None
        capture = self.plan.get('capture_range') or self.plan['range']
        start, end = (capture[key] for key in ("start_frame", "end_frame"))
        if (
            type(observation) is not dict
            or value.get('native_return', object()) is not None
            or observation.get("adapter") != "animation_layer_recorded"
            or observation.get("requested_range") != [float(start), float(end)]
        ):
            raise SimulationError("NATIVE_RECORDING_RANGE_POSTCONDITION_MISMATCH")
        try:
            candidate = recording_layer_candidate(
                observation,
                [float(start), float(end)],
                request_id=receipt['request_id'],
                contract_sha256=self.require_range_binding(operation)['contract_sha256'],
            )
        except ValueError as error:
            raise SimulationError(str(error)) from error
        self.range_recording = {
            "scope": "synchronous_range",
            "recording_id": recording_id,
            "request_id": receipt["request_id"],
            "import_request_id": self.loaded["import_request_id"],
            "evidence_id": observed.evidence_id,
            "snapshot_sha256": state.snapshot_sha256,
            "receipt": deepcopy(receipt),
            "signed_receipt": signed_receipt,
            "signed_request": signed_request,
            "observation": deepcopy(observation),
            "recording_candidate": candidate,
            "sample_coverage_state": "pending_authored_usd_cache",
            "exact_sample_coverage_verified": False,
            "recording_mode": False,
            "transient_recording_mode": "unobserved",
            "solver_continuity_verified": False,
            "generation_proof_scope": "same_session_snapshots"
            if self.session.bridge.profile_version == 3
            else "signed_receipt_and_snapshots",
        }
        if self.plan.get('capture_range') is not None:
            self.range_recording.update(
                capture_range=deepcopy(self.plan['capture_range']),
                requested_range=deepcopy(self.plan['range']),
                capture_scope='acquisition_only_not_source_motion_coverage',
                export_range_restoration={'verified': False, 'steps': []},
            )

    def remember_stop(self, recording_id, receipt, state):
        observed = self._receipt(recording_id, receipt, state, False)
        if (
            self.started is None
            or self.stopped is not None
            or self.started["recording_id"] != recording_id
            or self.started["import_request_id"] != self.loaded["import_request_id"]
            or receipt["request_id"] == self.started["request_id"]
            or self.simulation is not None
            and any(
                receipt["request_id"] == chunk["receipt"]["request_id"]
                for chunk in self.simulation["receipts"]
            )
        ):
            raise SimulationError("NATIVE_RECORDING_STOP_RECEIPT_SCOPE_MISMATCH")
        self.stopped = {
            "recording_id": recording_id,
            "request_id": receipt["request_id"],
            "evidence_id": observed.evidence_id,
            "snapshot_sha256": state.snapshot_sha256,
            "import_request_id": self.loaded["import_request_id"],
            "start_request_id": self.started["request_id"],
            "receipt": deepcopy(receipt),
            "recording_mode": False,
        }

    def require_owned_mode(self, recording_id, state):
        """The workflow owns enabled recording mode; this says nothing about live physics."""
        observed = self.last_readback
        if (
            self.plan is None
            or self.started is None
            or observed is None
            or recording_id != self.plan["recording_id"]
            or not isinstance(state, RecordingState)
            or state.source is not self.session
            or state.evidence_id != observed.evidence_id
            or state.snapshot_sha256 != observed.snapshot_sha256
            or state.recording is not True
            or self.stopped is not None
            or self.started["recording_id"] != recording_id
            or self.started["import_request_id"] != self.loaded["import_request_id"]
        ):
            raise SimulationError("NATIVE_RECORDING_OWNERSHIP_CHANGED")

    def require_owned_active(self, recording_id, state):
        """Compatibility spelling; 'active' refers to recording mode only."""
        return self.require_owned_mode(recording_id, state)

    def require_stopped(self, recording_id, stop_request_id):
        strict_uuid(recording_id)
        strict_uuid(stop_request_id)
        if self.range_recording is not None:
            # stop_request_id is the existing cache interface's correlation token.
            # For this backend it names the native range, never a fabricated stop.
            if (
                self.plan is None
                or recording_id != self.plan["recording_id"]
                or recording_id != self.range_recording["recording_id"]
                or stop_request_id != self.range_recording["request_id"]
                or self.range_recording["import_request_id"] != self.loaded["import_request_id"]
                or self.started is not None
                or self.stopped is not None
                or self.simulation is None
                or self.simulation.get("scope") != "synchronous_range_preparation"
                or self.simulation["recording_id"] != recording_id
                or self.simulation["import_request_id"] != self.loaded["import_request_id"]
                or self.simulation["status"] != "completed"
                or not self.simulation["synchronous_calls_returned"]
                or not 0 < self.simulation["completed_steps"] == self.simulation["requested_steps"]
            ):
                raise SimulationError("NATIVE_STOPPED_CACHE_CONTEXT_REQUIRED")
        elif (
            self.plan is None
            or self.started is None
            or self.stopped is None
            or recording_id != self.plan["recording_id"]
            or recording_id != self.stopped["recording_id"]
            or stop_request_id != self.stopped["request_id"]
            or self.stopped["start_request_id"] != self.started["request_id"]
            or self.stopped["import_request_id"] != self.loaded["import_request_id"]
        ):
            raise SimulationError("NATIVE_STOPPED_CACHE_CONTEXT_REQUIRED")
        if self.range_recording is None and (
            self.simulation is None
            or self.simulation["recording_id"] != recording_id
            or self.simulation["import_request_id"] != self.loaded["import_request_id"]
            or self.simulation["start_request_id"] != self.started["request_id"]
            or not self.simulation["synchronous_calls_returned"]
            or self.simulation["completed_steps"] <= 0
        ):
            raise SimulationError("NATIVE_STOPPED_CACHE_SOLVER_COMPLETION_UNOBSERVED")
        snapshot = self.session.inspect()
        state = self(self.session, snapshot)
        if state.recording is not False or any(
            getattr(state, key) != self.plan["range"][key]
            for key in ("fps_numerator", "fps_denominator", "sample_every_frames")
        ):
            raise SimulationError("NATIVE_STOPPED_RECORDING_CACHE_CHANGED")
        if self.range_recording is not None and self.plan.get('capture_range') is not None:
            if self.range_recording['export_range_restoration']['verified'] is not True:
                raise SimulationError('NATIVE_RECORDING_EXPORT_RANGE_NOT_RESTORED')
            self.require_timeline(
                self.plan['range'], current_frame=self.plan['range']['start_frame'], stopped=True
            )
        provenance = {
            "loaded": self.loaded,
            "plan": self.plan,
            "started": self.started,
            "simulation": self.simulation,
            "stopped": self.stopped,
        }
        if self.range_recording is not None:
            provenance["synchronous_range"] = self.range_recording
        return digest(provenance)
