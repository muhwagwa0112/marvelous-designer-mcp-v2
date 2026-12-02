"""Record and inspect the current document without asserting loaded-motion identity.

The installed domain factory owns wiring. This separate runner never imports a
motion, restores a checkpoint, replays a native operation, or satisfies the richer
AnimationRunner contract. Qt supplies FPS; synchronous signed native receipts
supply recording provenance; the authored USD supplies geometry and sample times.
"""

from __future__ import annotations

import math
from copy import deepcopy
from fractions import Fraction
from pathlib import Path

from .adapters.export import compile_export_options, export_operation
from .artifacts.paths import InspectionLimits, checked_path, file_record
from .artifacts.usd_cache import read_usd_cache
from .contracts import runtime_fingerprint
from .ipc_files import QueuePaths, read_envelope
from .presets.export_profiles import ReviewedExportBinding, profile_from_mapping
from .recording_candidate import recording_layer_candidate
from .scene.snapshots import ObservedSnapshot, snapshot_hash
from .shared.codec import NativeCodec
from .shared.command_v4 import COMMAND_VERSION, validate_receipt_v4
from .shared.protocol import strict_uuid, validate_receipt, validate_request

__all__ = ["NativeCurrentAnimationRunner"]

_MAX_FRAME = 100_000
_LIMITS = InspectionLimits(max_records=100_000)
_AXES = (
    "transport_state",
    "api_outcome",
    "postcondition_state",
    "effect_state",
    "native_started",
    "native_entry_state",
)
_SETTERS = ("SetStartAnimationFrame", "SetEndAnimationFrame", "MoveAnimationFrame")
_RECORD = "RunAnimationRecording"
_STOP = "SetAnimationRecording"


class _Stopped(ValueError):
    def __init__(self, reason_code):
        self.reason_code = reason_code
        super().__init__(reason_code)


def _require(condition, reason):
    if not condition:
        raise _Stopped(reason)


def _native_success(result):
    return (
        type(result) is dict
        and result.get("evidence_origin") == "md_native"
        and result.get("native_started") is True
        and result.get("transport_state") == "responded"
        and result.get("api_outcome") == "success"
        and result.get("postcondition_state") == "passed"
        and result.get("effect_state") == "applied"
    )


def _postcondition(result):
    value = NativeCodec().decode(result["result"])
    _require(
        type(value) is dict
        and value.get("native_return", object()) is None
        and type(value.get("postcondition")) is dict,
        "CURRENT_ANIMATION_NATIVE_READBACK_REQUIRED",
    )
    return value["postcondition"]


def _pending(report):
    # A call that raises without a receipt cannot inherit a previous call's axes.
    for axis in _AXES:
        report.pop(axis, None)
    report.update(native_result=None, effect_state="unknown", native_started=None)


def _mesh_paths(path):
    """Discover every authored Mesh from bounded local Sdf specs, never job metadata.

    read_usd_cache subsequently rejects composition, clips, connections and
    unsupported transforms across the entire layer and reads complete samples.
    """
    from pxr import Sdf

    layer = Sdf.Layer.OpenAsAnonymous(str(path))
    _require(layer is not None, "CURRENT_ANIMATION_USD_LAYER_UNAVAILABLE")
    meshes, records = [], 0
    stack = [iter(layer.rootPrims)]
    while stack:
        prim = next(stack[-1], None)
        if prim is None:
            stack.pop()
            continue
        records += 1 + len(prim.properties)
        _require(records <= _LIMITS.max_records, "CURRENT_ANIMATION_USD_SPEC_LIMIT")
        if prim.typeName == "Mesh":
            meshes.append(str(prim.path))
        stack.append(iter(prim.nameChildren.values()))
    _require(bool(meshes), "CURRENT_ANIMATION_AUTHORED_MESH_REQUIRED")
    return tuple(sorted(meshes))


class NativeCurrentAnimationRunner:
    """Installed config {kind: native_current_animation, export_profile_id}.

    export_factory(session, profile_id) is the existing installed ExportRunner
    handler factory. handler() returns run(payload, cancel=...), accepting only
    start_frame, end_frame, timeout?, fps? and usd_normals_compatibility?. FPS
    must exactly match Qt; there is no caller-provided mesh scope, source motion
    or inferred rest pose. Compatibility is opt-in and preserves the raw cache.
    """

    def __init__(self, session, config, export_factory):
        _require(
            type(config) is dict
            and set(config)
            in ({"kind", "export_profile_id"}, {"kind", "export_profile_id", "qualified_fps"})
            and (
                "qualified_fps" not in config
                or type(config["qualified_fps"]) is int
                and config["qualified_fps"] == 30
            )
            and config["kind"] == "native_current_animation"
            and config["export_profile_id"] == "usd_animation_cache",
            "CURRENT_ANIMATION_PROFILE_FIELDS_INVALID",
        )
        _require(callable(export_factory), "CURRENT_ANIMATION_EXPORT_FACTORY_REQUIRED")
        self.session = session
        self.config = deepcopy(config)
        self.export_factory = export_factory

    def handler(self):
        return self.run

    def _snapshot(self, identity=None):
        session = self.session
        observed = session.inspect()
        _require(
            isinstance(observed, ObservedSnapshot) and observed.source is session,
            "CURRENT_ANIMATION_SNAPSHOT_SOURCE_MISMATCH",
        )
        value = observed.value
        document = value.get("document_observation") or {}
        _require(
            value.get("document_id") == session.document_id
            and value.get("instance") == session.instance.to_dict()
            and document.get("document_id") == session.document_id
            and document.get("document_generation") == session.document_generation
            and type(document.get("active_path")) is str
            and bool(document["active_path"]),
            "CURRENT_ANIMATION_DOCUMENT_OBSERVATION_REQUIRED",
        )
        scope = {
            "document_id": session.document_id,
            "document_generation": session.document_generation,
            "instance": deepcopy(session.instance.to_dict()),
            "active_path": document["active_path"],
        }
        _require(
            type(scope["document_generation"]) is int and scope["document_generation"] >= 0,
            "CURRENT_ANIMATION_DOCUMENT_GENERATION_REQUIRED",
        )
        _require(identity is None or identity == scope, "CURRENT_ANIMATION_DOCUMENT_CHANGED")
        _require(bool(value.get("patterns")), "CURRENT_ANIMATION_GARMENT_REQUIRED")
        return value, scope

    def _qt_state(self, expected_rate=None):
        value = self.session.read("qt_animation_state")
        _require(
            type(value) is dict
            and value.get("available") is True
            and value.get("source") == "in_process_qt_read_only"
            and value.get("pid") == self.session.instance.pid
            and type(value.get("recording_armed")) is bool,
            "CURRENT_ANIMATION_QT_TIMEBASE_UNAVAILABLE",
        )
        numerator, denominator = value.get("fps_numerator"), value.get("fps_denominator")
        _require(
            type(numerator) is int
            and numerator > 0
            and type(denominator) is int
            and denominator > 0,
            "CURRENT_ANIMATION_QT_FPS_INVALID",
        )
        rate = Fraction(numerator, denominator)
        qualified = self.config.get("qualified_fps")
        _require(qualified is None or rate == qualified, "CURRENT_ANIMATION_UNQUALIFIED_HOST_FPS")
        _require(
            0 < rate <= 1000 and (expected_rate is None or rate == expected_rate),
            "CURRENT_ANIMATION_QT_FPS_CHANGED",
        )
        _require(
            all(
                type(value.get(field)) is int and value[field] >= 0
                for field in ("start_frame", "end_frame")
            )
            and type(value.get('current_frame')) in (int, float)
            and math.isfinite(value['current_frame'])
            and value["start_frame"] <= value["current_frame"] <= value["end_frame"],
            "CURRENT_ANIMATION_QT_RANGE_INVALID",
        )
        return value, rate

    def _installed(self, snapshot):
        session, bridge = self.session, self.session.bridge
        _require(
            session.evidence_origin == "md_native", "CURRENT_ANIMATION_NATIVE_SESSION_REQUIRED"
        )
        _require(
            bridge.profile_version in (3, COMMAND_VERSION),
            "CURRENT_ANIMATION_RECEIPT_PROTOCOL_UNSUPPORTED",
        )
        runtime = session.read("runtime_manifest")
        fingerprint = runtime_fingerprint(runtime)
        _require(
            bool(fingerprint) and fingerprint == snapshot.get("runtime_fingerprint"),
            "CURRENT_ANIMATION_RUNTIME_CHANGED",
        )
        bindings = {}
        functions = [("utility_api", name) for name in (*_SETTERS, _RECORD)]
        stop_capability = "api.utility_api." + _STOP
        # A stop binding is needed only if the post-recording flag is armed.
        # Preserve its installed value here; validate its ABI before using it.
        bindings[stop_capability] = deepcopy(bridge.bindings.get(stop_capability))
        for module, function in functions + [("export_api", "ExportUSDW")]:
            capability = f"api.{module}.{function}"
            binding = bridge.bindings.get(capability)
            _require(
                type(binding) is dict
                and binding.get("kind") == "api"
                and binding.get("module") == module
                and binding.get("function") == function
                and binding.get("workflow") is None
                and binding.get("runtime_fingerprint") == fingerprint,
                "CURRENT_ANIMATION_INSTALLED_BINDING_REQUIRED:" + function,
            )
            entries = [
                row
                for row in runtime.get("modules", {}).get(module, {}).get("functions", [])
                if row.get("name") == function
            ]
            _require(
                len(entries) == 1
                and type(binding.get("signature")) is str
                and binding["signature"] in entries[0].get("signatures", [])
                and bool(binding.get("contract_sha256")),
                "CURRENT_ANIMATION_NATIVE_SIGNATURE_UNOBSERVED:" + function,
            )
            postcondition = (
                "animation_layer_recorded"
                if function == _RECORD
                else "qt_recording_mode_matches"
                if function == _STOP
                else "artifact_presence"
                if module == "export_api"
                else "animation_frame_matches"
            )
            _require(
                postcondition in binding.get("required_postconditions", []),
                "CURRENT_ANIMATION_NATIVE_POSTCONDITION_REQUIRED:" + function,
            )
            if module == "utility_api":
                _require(
                    "scene_write" in binding.get("effects", [])
                    and set(binding.get("preconditions", []))
                    <= {"owned_fixture_checkpoint", "checkpoint_valid", "scene_observed"},
                    "CURRENT_ANIMATION_BINDING_PRECONDITIONS_UNSUPPORTED:" + function,
                )
            bindings[capability] = deepcopy(binding)
        checkpoint_binding = bridge.bindings.get("workflow.checkpoint")
        _require(
            type(checkpoint_binding) is dict
            and checkpoint_binding.get("kind") == "workflow"
            and checkpoint_binding.get("workflow") == "checkpoint"
            and checkpoint_binding.get("module") is None
            and checkpoint_binding.get("function") is None
            and checkpoint_binding.get("runtime_fingerprint") == fingerprint
            and bool(checkpoint_binding.get("contract_sha256")),
            "CURRENT_ANIMATION_CHECKPOINT_BINDING_REQUIRED",
        )
        bindings["workflow.checkpoint"] = deepcopy(checkpoint_binding)
        config = bridge.domain_profiles.get("export", {}).get(self.config["export_profile_id"])
        _require(
            type(config) is dict and type(config.get("profile")) is dict,
            "CURRENT_ANIMATION_USD_EXPORT_PROFILE_REQUIRED",
        )
        profile = profile_from_mapping(config["profile"])
        _require(
            profile.format == "usd"
            and profile.animation_scope == 'cloth_cache'
            and profile.options.get('bCreateClothCacheAnimation') is True
            and profile.required_level in {"dependency_closure", "consumer"}
            and profile.options.get("bExportGarment") is True
            and profile.options.get("bExportAvatar") is False
            and (profile.usd_options or {}).get("m_bExportSimulationData") is False
            and profile.usd_options.get("m_bAssignGarment") is True,
            "CURRENT_ANIMATION_SIMULATION_USD_EXPORT_REQUIRED",
        )
        values = dict(config["binding"])
        for name in ("inactive_fields", "unavailable_fields"):
            values[name] = frozenset(values.get(name, []))
        binding = ReviewedExportBinding(**values)
        options = compile_export_options(profile, binding, runtime_fingerprint=fingerprint)
        _require(
            set(bindings["api.export_api.ExportUSDW"].get("preconditions", []))
            <= {
                "calibration_options_explicit",
                "export_options_validated",
                "fresh_output_approved",
            },
            "CURRENT_ANIMATION_EXPORT_PRECONDITIONS_UNSUPPORTED",
        )
        # Resolve parsing/ABI dependencies and the real export handler before recording.
        try:
            from pxr import Sdf
        except (ImportError, OSError) as error:
            raise _Stopped("CURRENT_ANIMATION_OPENUSD_UNAVAILABLE") from error
        _require(
            callable(getattr(Sdf.Layer, "OpenAsAnonymous", None)),
            "CURRENT_ANIMATION_OPENUSD_READER_UNAVAILABLE",
        )
        exporter = self.export_factory(session, self.config["export_profile_id"])
        _require(callable(exporter), "CURRENT_ANIMATION_EXPORT_FACTORY_REQUIRED")
        return bindings, deepcopy(config), profile, options, exporter

    def _unchanged_installation(self, bindings, config):
        bridge = self.session.bridge
        _require(
            all(bridge.bindings.get(key) == value for key, value in bindings.items())
            and bridge.domain_profiles.get("export", {}).get(self.config["export_profile_id"])
            == config,
            "CURRENT_ANIMATION_INSTALLED_PROFILE_CHANGED",
        )

    def _owned_job(self):
        context = self.session.bridge.job_context or {}
        grant = context.get('policy_grant') or {}
        _require(
            bool(context.get('job_id'))
            and grant.get('mutation') is True
            and bool(grant.get('fixture_ref')),
            'CURRENT_ANIMATION_OWNED_FIXTURE_REQUIRED',
        )
        strict_uuid(context['job_id'])
        return {'job_id': context['job_id'], 'policy_grant': deepcopy(grant)}

    def _signed_receipt(self, result, operation, identity, binding):
        """Authenticate the original command/receipt, retaining all native axes.

        NativeSession returns a projection with transport bookkeeping. Compare
        native result fields to the signed envelope, not that bookkeeping. Never
        look for a late receipt to upgrade an unknown returned outcome.
        """
        session, bridge = self.session, self.session.bridge
        _require(
            _native_success(result),
            (result or {}).get("reason_code") or "CURRENT_ANIMATION_NATIVE_UNCONFIRMED",
        )
        request_id = strict_uuid(result.get("request_id"))
        if bridge.profile_version == 3:
            paths = QueuePaths(bridge.root / "queue", session.instance)
            signed_request = validate_request(
                session.coordinator.get_request(request_id)["payload"],
                bridge.secret,
                instance=session.instance,
            )
            request = signed_request
            receipt = validate_receipt(
                read_envelope(paths.file("responses", request_id)),
                signed_request,
                bridge.secret,
            )
            # v3 authenticates document/session/instance, not managed generation.
            # The runner brackets calls with snapshots under this same writer.
        else:
            observer = session._native_budget_observer()
            paths = observer.paths
            command = observer._parse_published(request_id)
            signed_request = dict(command.raw_envelope)
            request = command.request_view
            receipt = validate_receipt_v4(
                read_envelope(paths.file("receipts", request_id)),
                command,
                secret=bridge.secret,
                physical_instance_key=session.instance.key,
                plugin_nonce=session.instance.plugin_session_nonce,
            )
            _require(
                receipt["document_generation"] == identity["document_generation"]
                and receipt["native_entry_state"] == "returned"
                and receipt["return_kind"] == "synchronous",
                "CURRENT_ANIMATION_SIGNED_RECEIPT_SCOPE_MISMATCH",
            )
        _require(
            request["document_id"] == receipt["document_id"] == identity["document_id"]
            and request["session_id"] == bridge.session_id
            and request["instance"] == identity["instance"]
            and request["config_sha256"] == bridge.config_sha256
            and request["contract_sha256"] == binding["contract_sha256"],
            "CURRENT_ANIMATION_SIGNED_RECEIPT_SCOPE_MISMATCH",
        )
        actual = request["operation"]
        _require(
            all(
                actual.get(key) == operation[key]
                for key in ("kind", "capability_id", "module", "function", "workflow", "args")
            )
            and {
                key: value
                for key, value in actual.get("kwargs", {}).items()
                if key != "__marvd_guard_v3"
            }
            == operation["kwargs"],
            "CURRENT_ANIMATION_SIGNED_OPERATION_MISMATCH",
        )
        _require(
            actual.get("kwargs", {}).get("__marvd_guard_v3", {}).get("project_path")
            == identity["active_path"],
            "CURRENT_ANIMATION_SIGNED_DOCUMENT_PATH_MISMATCH",
        )
        native = receipt["operation_result"]
        _require(
            _native_success(native)
            and all(
                result.get(key) == native.get(key)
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
            ),
            "CURRENT_ANIMATION_SIGNED_RESULT_MISMATCH",
        )
        return receipt, signed_request

    def _generation_proof(self, before, after, identity):
        return {
            "proof_scope": "managed_snapshots"
            if self.session.bridge.profile_version == 3
            else "command_receipts",
            "document_generation": identity["document_generation"],
            "generation_cryptographically_signed": self.session.bridge.profile_version
            == COMMAND_VERSION,
            "before_snapshot_sha256": snapshot_hash(before),
            "after_snapshot_sha256": snapshot_hash(after),
            "writer_scope": "same_session_writer",
            "manual_same_path_reopen_observed": False,
            "manual_same_path_reopen_state": "unknown",
            "identity_limitation": after["document_observation"].get("identity_limitation"),
        }

    def _checkpoint_identity(self, checkpoint, before, identity, bindings, report):
        result = checkpoint["result"]
        operation = {
            "kind": "workflow",
            "capability_id": "workflow.checkpoint",
            "module": None,
            "function": None,
            "workflow": "checkpoint",
            "args": [],
            "kwargs": {"path": checkpoint["path"]},
        }
        signed, request = self._signed_receipt(
            result, operation, identity, bindings["workflow.checkpoint"]
        )
        report["signed_checkpoint_receipt"] = signed
        report["signed_checkpoint_request"] = request
        value = NativeCodec().decode(result["result"])
        observed = value.get("postcondition") if type(value) is dict else None
        _require(
            type(observed) is dict
            and observed.get("active_path_observed_in_native_call") is True
            and type(observed.get("active_path")) is str
            and bool(observed["active_path"]),
            "CURRENT_ANIMATION_CHECKPOINT_PATH_READBACK_REQUIRED",
        )
        path = observed["active_path"]
        _require(
            Path(path).resolve()
            in {Path(identity["active_path"]).resolve(), Path(checkpoint["path"]).resolve()},
            "CURRENT_ANIMATION_CHECKPOINT_PATH_UNEXPECTED",
        )
        # Only the checkpoint's native readback can authorize this one Save As alias.
        expected = {**identity, "active_path": path}
        after, new_identity = self._snapshot(expected)
        report["checkpoint_generation_proof"] = self._generation_proof(before, after, new_identity)
        report["document_before_checkpoint"] = deepcopy(report["document"])
        report["document"] = {
            **new_identity,
            "snapshot_sha256": snapshot_hash(after),
            "identity_limitation": after["document_observation"].get("identity_limitation"),
        }
        report["checkpoint_active_path"] = path
        return after, new_identity

    def _recording_flag(self, report, rate, phase):
        # This is the observed Qt flag, never a claim of live solver activity.
        report.update(recording_armed=None, recording_mode_off_observed=False)
        qt, _ = self._qt_state(rate)
        report[phase] = qt
        report["recording_armed"] = qt["recording_armed"]
        report["recording_mode_off_observed"] = qt["recording_armed"] is False
        return qt

    def _stop_recording(self, identity, rate, bindings, config, timeout, report, cancel):
        qt = self._recording_flag(report, rate, "qt_after_recording")
        if not qt["recording_armed"]:
            return True
        if cancel():
            report.update(
                status="cancelled", reason_code="CURRENT_ANIMATION_CANCELLED_RECORDING_ARMED"
            )
            return False
        capability = "api.utility_api." + _STOP
        binding = bindings.get(capability)
        _require(
            type(binding) is dict, "CURRENT_ANIMATION_RECORDING_ARMED_STOP_BINDING_UNAVAILABLE"
        )
        before, _ = self._snapshot(identity)
        self._unchanged_installation(bindings, config)
        runtime = self.session.read("runtime_manifest")
        fingerprint = runtime_fingerprint(runtime)
        entries = [
            row
            for row in runtime.get("modules", {}).get("utility_api", {}).get("functions", [])
            if row.get("name") == _STOP
        ]
        _require(
            bool(fingerprint)
            and fingerprint == before.get("runtime_fingerprint")
            and binding.get("kind") == "api"
            and binding.get("module") == "utility_api"
            and binding.get("function") == _STOP
            and binding.get("workflow") is None
            and binding.get("runtime_fingerprint") == fingerprint
            and bool(binding.get("contract_sha256"))
            and len(entries) == 1
            and type(binding.get("signature")) is str
            and binding["signature"] in entries[0].get("signatures", [])
            and "scene_write" in binding.get("effects", [])
            and "qt_recording_mode_matches" in binding.get("required_postconditions", [])
            and set(binding.get("preconditions", []))
            <= {"owned_fixture_checkpoint", "checkpoint_valid", "scene_observed"},
            "CURRENT_ANIMATION_RECORDING_ARMED_REVIEWED_STOP_UNAVAILABLE",
        )
        if cancel():
            report.update(
                status="cancelled", reason_code="CURRENT_ANIMATION_CANCELLED_RECORDING_ARMED"
            )
            return False
        operation = {
            "kind": "api",
            "capability_id": capability,
            "module": "utility_api",
            "function": _STOP,
            "workflow": None,
            "args": [False],
            "kwargs": {},
        }
        report["recording_stop_attempted"] = True
        report.update(recording_armed=None, recording_mode_off_observed=False)
        _pending(report)
        result = self.session.call(
            operation,
            timeout=timeout,
            observed_preconditions=(
                "owned_fixture_checkpoint",
                "checkpoint_valid",
                "scene_observed",
            ),
        )
        report["recording_stop"] = result
        report["native_result"] = result
        report.update({key: result[key] for key in _AXES if key in result})
        row = {"phase": _STOP, "operation": operation, "result": result}
        report["lifecycle"].append(row)
        signed, request = self._signed_receipt(result, operation, identity, binding)
        row.update(signed_receipt=signed, signed_request=request)
        after, _ = self._snapshot(identity)
        row["document_generation_proof"] = self._generation_proof(before, after, identity)
        observed = _postcondition(result)
        _require(
            observed.get("adapter") == "qt_recording_mode_matches"
            and observed.get("requested_mode") is False
            and observed.get("recording_mode") is False
            and (observed.get("qt") or {}).get("recording_armed") is False,
            "CURRENT_ANIMATION_NATIVE_STOP_MODE_UNOBSERVED",
        )
        qt = self._recording_flag(report, rate, "qt_after_stop")
        _require(
            qt["recording_armed"] is False, "CURRENT_ANIMATION_RECORDING_STILL_ARMED_AFTER_STOP"
        )
        return True

    def _restore_export_range(
        self, start, end, identity, rate, bindings, config, owned_job, timeout, report, cancel
    ):
        """Set native export controls; this does not crop or rewrite any cache."""
        report['export_range_restoration_attempted'] = True
        for function, frame in (('SetEndAnimationFrame', end), ('MoveAnimationFrame', start)):
            if cancel():
                report.update(
                    status='cancelled',
                    reason_code='CURRENT_ANIMATION_CANCELLED_EXPORT_RANGE_PENDING',
                )
                return False
            _require(self._owned_job() == owned_job, 'CURRENT_ANIMATION_JOB_SCOPE_CHANGED')
            before, _ = self._snapshot(identity)
            self._unchanged_installation(bindings, config)
            capability = 'api.utility_api.' + function
            operation = {
                'kind': 'api',
                'capability_id': capability,
                'module': 'utility_api',
                'function': function,
                'workflow': None,
                'args': [float(frame)],
                'kwargs': {},
            }
            _pending(report)
            result = self.session.call(
                operation,
                timeout=timeout,
                observed_preconditions=(
                    'owned_fixture_checkpoint',
                    'checkpoint_valid',
                    'scene_observed',
                ),
            )
            row = {
                'phase': 'restore_export_range',
                'function': function,
                'operation': operation,
                'result': result,
            }
            report['lifecycle'].append(row)
            report['native_result'] = result
            report.update({key: result[key] for key in _AXES if key in result})
            signed, request = self._signed_receipt(
                result, operation, identity, bindings[capability]
            )
            row.update(signed_receipt=signed, signed_request=request)
            after, _ = self._snapshot(identity)
            row['document_generation_proof'] = self._generation_proof(before, after, identity)
            observed = _postcondition(result)
            _require(
                observed.get('adapter') == 'animation_frame_matches'
                and type(observed.get('frame')) in (int, float)
                and observed['frame'] == observed.get('expected') == float(frame),
                'CURRENT_ANIMATION_EXPORT_RANGE_SETTER_MISMATCH',
            )
        qt = self._recording_flag(report, rate, 'qt_export_range_restored')
        _require(
            (qt['start_frame'], qt['end_frame'], qt['current_frame']) == (start, end, start)
            and qt['recording_armed'] is False,
            'CURRENT_ANIMATION_EXPORT_RANGE_NOT_RESTORED',
        )
        report['export_range_restored'] = True
        return True

    def _cache(self, exported, profile, start, end, rate, report):
        _require(
            type(exported) is dict
            and exported.get("status") == "completed"
            and exported.get("complete") is True
            and exported.get("evidence_origin") == "md_native",
            (exported or {}).get("reason_code") or "CURRENT_ANIMATION_EXPORT_INCOMPLETE",
        )
        verification = exported.get("verification") or {}
        _require(
            verification.get("complete") is True
            and verification.get("levels", {}).get("dependency_closure") == "passed",
            "CURRENT_ANIMATION_EXPORT_DEPENDENCY_CLOSURE_REQUIRED",
        )
        roots = tuple(Path(root).resolve() for root in self.session.bridge.output_roots)
        root = checked_path(Path(exported["staging_path"]), roots)
        path = checked_path(root / profile.expected_files[0], (root,))
        files = verification.get("files", [])
        rows = [row for row in files if row.get("path") == str(path)]
        _require(
            len(rows) == 1
            and sum(Path(row["path"]).suffix.lower() in {".usd", ".usda", ".usdc"} for row in files)
            == 1,
            "CURRENT_ANIMATION_USD_ARTIFACT_AMBIGUOUS",
        )
        artifact = file_record(path, _LIMITS)
        _require(
            all(artifact[key] == rows[0].get(key) for key in ("sha256", "bytes", "mtime_ns")),
            "CURRENT_ANIMATION_EXPORTED_ARTIFACT_CHANGED",
        )
        native_files = exported["native_result"].get("artifacts", [])
        native_rows = [row for row in native_files if row.get("path") == str(path)]
        _require(
            len(native_rows) == 1 and native_rows[0].get("sha256") == artifact["sha256"],
            "CURRENT_ANIMATION_SIGNED_CACHE_ARTIFACT_MISMATCH",
        )
        report["cache_artifact"] = artifact
        meshes = _mesh_paths(path)
        count = end - start + 1
        observed = read_usd_cache(
            path,
            mesh_paths=meshes,
            limits=_LIMITS,
            max_samples=count,
            allow_local_material_connections=True,
        )
        report["cache_observation"] = {
            "evidence_id": observed["evidence_id"],
            "cache_sha256": observed["cache_sha256"],
            "mesh_paths": observed["mesh_paths"],
            "recorded_frame_count": observed["recorded_frame_count"],
            "motion": observed["motion"],
            "metadata": observed["metadata"],
            "first_sample_seconds": observed["time_samples_seconds"][0],
            "last_sample_seconds": observed["time_samples_seconds"][-1],
        }
        _require(
            observed["cache_sha256"] == artifact["sha256"]
            and artifact == file_record(path, _LIMITS),
            "CURRENT_ANIMATION_CACHE_CHANGED_DURING_READ",
        )
        metadata = observed["metadata"]
        stage = metadata["stage_metadata"]
        _require(
            stage["timeCodesPerSecond"] == float(rate)
            and ("framesPerSecond" not in stage or stage["framesPerSecond"] == float(rate))
            and metadata["time_origin"] == "time_code_zero_no_startTimeCode_subtraction",
            "CURRENT_ANIMATION_AUTHORED_TIMEBASE_MISMATCH",
        )
        codes, seconds = observed["authored_time_codes"], observed["time_samples_seconds"]
        _require(
            observed["recorded_frame_count"] == count
            and len(codes) == len(seconds) == count
            and all(
                code == frame
                and math.isclose(
                    second,
                    float(Fraction(frame) / rate),
                    rel_tol=0,
                    abs_tol=2 * math.ulp(float(Fraction(frame) / rate)),
                )
                for frame, code, second in zip(range(start, end + 1), codes, seconds, strict=False)
            ),
            "CURRENT_ANIMATION_AUTHORED_SAMPLE_RANGE_MISMATCH",
        )
        _require(
            len(observed["topology_hashes"]) == count
            and set(observed["mesh_topology_hashes"]) == set(meshes)
            and all(len(hashes) == count for hashes in observed["mesh_topology_hashes"].values()),
            "CURRENT_ANIMATION_FULL_TOPOLOGY_REQUIRED",
        )
        _require(
            all(value["distinct_point_samples"] >= 2 for value in observed["motion"].values()),
            "CURRENT_ANIMATION_CACHE_STATIC",
        )
        return {
            "complete": True,
            "expected_sample_count": count,
            "recorded_sample_count": count,
            "timecode_origin": "frame_zero",
            "fps_numerator": rate.numerator,
            "fps_denominator": rate.denominator,
            "all_authored_meshes_observed": True,
            "all_requested_samples_observed": True,
            "changing_positions_observed": True,
            "full_topology_per_sample_observed": True,
            "topology_policy": "varying",
            "consumer_world_coordinates_verified": False,
            "evidence_id": observed["evidence_id"],
            "cache_sha256": observed["cache_sha256"],
        }

    def run(self, payload, *, cancel=lambda: False):
        report = {
            "status": "precondition_failed",
            "reason_code": None,
            "effect_state": "none",
            "native_started": False,
            "native_result": None,
            "lifecycle": [],
            "checkpoint": None,
            "recording": None,
            "export": None,
            "recording_complete": False,
            "recording_candidate": None,
            "sample_coverage_state": "not_observed",
            "exact_sample_coverage_verified": False,
            "native_recording_verified": False,
            "exported_cache_geometry_verified": False,
            "recording_armed": None,
            "recording_mode_off_observed": False,
            "recording_state_scope": "observed_Qt_recording_armed_flag_not_live_solver_activity",
            "recording_stop_attempted": False,
            "recording_stop": None,
            "export_range_restoration_attempted": False,
            "export_range_restored": False,
            "document_generation_proof_scope": None,
            "loaded_motion_verified": False,
            "native_motion_identity": "unknown",
            "rest_pose_verified": False,
            "animation_complete": False,
            "automatic_restore_attempted": False,
            "retry_attempted": False,
            "resume_supported": False,
            "scope": "native_current_document_recording_and_authored_local_USD_geometry",
        }
        attempted = False
        try:
            _require(
                type(payload) is dict
                and {"start_frame", "end_frame"} <= set(payload)
                and not set(payload)
                - {"start_frame", "end_frame", "timeout", "fps", "usd_normals_compatibility"},
                "CURRENT_ANIMATION_PAYLOAD_FIELDS_INVALID",
            )
            compatibility = payload.get('usd_normals_compatibility', False)
            _require(type(compatibility) is bool, 'USD_NORMALS_COMPATIBILITY_OPTION_INVALID')
            start, end, timeout = (
                payload["start_frame"],
                payload["end_frame"],
                payload.get("timeout", 120.0),
            )
            _require(
                type(start) is int and type(end) is int and 0 <= start <= end <= _MAX_FRAME,
                "CURRENT_ANIMATION_FRAME_RANGE_INVALID",
            )
            capture_end = end + 1
            _require(capture_end <= _MAX_FRAME, 'CURRENT_ANIMATION_CAPTURE_ENVELOPE_OUT_OF_RANGE')
            _require(
                type(timeout) in (int, float) and math.isfinite(timeout) and 0 < timeout <= 120,
                "CURRENT_ANIMATION_TIMEOUT_INVALID",
            )
            timeout = float(timeout)
            owned_job = self._owned_job()
            with self.session.writer():
                if cancel():
                    report["status"] = "cancelled"
                    return report
                snapshot, identity = self._snapshot()
                report["document"] = {
                    **identity,
                    "snapshot_sha256": snapshot_hash(snapshot),
                    "identity_limitation": snapshot["document_observation"].get(
                        "identity_limitation"
                    ),
                }
                qt, rate = self._qt_state()
                report["qt_before"] = qt
                if "fps" in payload:
                    fps = payload["fps"]
                    _require(
                        type(fps) in (int, float, str) and len(str(fps)) <= 128,
                        "CURRENT_ANIMATION_FPS_INVALID",
                    )
                    try:
                        requested_rate = Fraction(str(fps))
                    except (ValueError, ZeroDivisionError, OverflowError) as error:
                        raise _Stopped("CURRENT_ANIMATION_FPS_INVALID") from error
                    _require(requested_rate == rate, "CURRENT_ANIMATION_FPS_MISMATCH")
                report["range"] = {
                    "start_frame": start,
                    "end_frame": end,
                    "fps_numerator": rate.numerator,
                    "fps_denominator": rate.denominator,
                    "expected_sample_count": end - start + 1,
                    "timecode_origin": "frame_zero",
                }
                report['requested_range'] = deepcopy(report['range'])
                report['export_range'] = deepcopy(report['range'])
                report['capture_range'] = {
                    'start_frame': start,
                    'end_frame': capture_end,
                    'post_roll_frames': 1,
                    'fps_numerator': rate.numerator,
                    'fps_denominator': rate.denominator,
                    'scope': 'current_document_acquisition_envelope_not_export_acceptance',
                }
                report['owned_fixture_ref'] = owned_job['policy_grant']['fixture_ref']
                bindings, config, profile, options, exporter = self._installed(snapshot)
                report["document_generation_proof_scope"] = (
                    "managed_snapshots"
                    if self.session.bridge.profile_version == 3
                    else "command_receipts"
                )
                if cancel():
                    report["status"] = "cancelled"
                    return report
                before_checkpoint, _ = self._snapshot(identity)
                _require(self._owned_job() == owned_job, 'CURRENT_ANIMATION_JOB_SCOPE_CHANGED')
                self._unchanged_installation(bindings, config)
                # Saving is a real effect too. Preserve its result on every exit.
                attempted = True
                _pending(report)
                checkpoint = self.session.checkpoint(
                    {"purpose": "native_current_animation"}, timeout=timeout
                )
                report["checkpoint"] = checkpoint
                report["effect_state"] = checkpoint.get("effect_state", "unknown")
                checkpoint_result = checkpoint.get("result")
                if type(checkpoint_result) is dict:
                    report["native_result"] = checkpoint_result
                    report.update(
                        {key: checkpoint_result[key] for key in _AXES if key in checkpoint_result}
                    )
                _require(
                    checkpoint.get("valid") is True and _native_success(checkpoint.get("result")),
                    "CURRENT_ANIMATION_CHECKPOINT_INVALID",
                )
                snapshot, identity = self._checkpoint_identity(
                    checkpoint, before_checkpoint, identity, bindings, report
                )
                self._unchanged_installation(bindings, config)
                qt, _ = self._qt_state(rate)
                setters = [("SetStartAnimationFrame", start), ("SetEndAnimationFrame", capture_end)]
                if start > qt["end_frame"]:
                    setters.reverse()
                operations = [(function, [float(frame)]) for function, frame in setters]
                operations.extend(
                    [
                        ("MoveAnimationFrame", [float(start)]),
                        (_RECORD, [float(start), float(capture_end)]),
                    ]
                )
                for function, args in operations:
                    if cancel():
                        report["status"] = "cancelled"
                        return report
                    before, _ = self._snapshot(identity)
                    _require(self._owned_job() == owned_job, 'CURRENT_ANIMATION_JOB_SCOPE_CHANGED')
                    self._unchanged_installation(bindings, config)
                    if function == _RECORD:
                        current, _ = self._qt_state(rate)
                        report["qt_before_recording"] = current
                        _require(
                            (current["start_frame"], current["end_frame"], current["current_frame"])
                            == (start, capture_end, start),
                            "CURRENT_ANIMATION_QT_FRAME_READBACK_MISMATCH",
                        )
                    capability = "api.utility_api." + function
                    operation = {
                        "kind": "api",
                        "capability_id": capability,
                        "module": "utility_api",
                        "function": function,
                        "workflow": None,
                        "args": args,
                        "kwargs": {},
                    }
                    attempted = True
                    _pending(report)
                    result = self.session.call(
                        operation,
                        timeout=timeout,
                        observed_preconditions=(
                            "owned_fixture_checkpoint",
                            "checkpoint_valid",
                            "scene_observed",
                        ),
                    )
                    report["lifecycle"].append(
                        {"phase": function, "operation": operation, "result": result}
                    )
                    report["native_result"] = result
                    report.update({key: result[key] for key in _AXES if key in result})
                    if function == _RECORD:
                        report["recording"] = result
                    signed, request = self._signed_receipt(
                        result, operation, identity, bindings[capability]
                    )
                    report["lifecycle"][-1]["signed_receipt"] = signed
                    report["lifecycle"][-1]["signed_request"] = request
                    after, _ = self._snapshot(identity)
                    report["lifecycle"][-1]["document_generation_proof"] = self._generation_proof(
                        before, after, identity
                    )
                    observed = _postcondition(result)
                    if function != _RECORD:
                        _require(
                            observed.get("adapter") == "animation_frame_matches"
                            and type(observed.get("frame")) in (int, float)
                            and observed["frame"] == observed.get("expected") == args[0],
                            "CURRENT_ANIMATION_NATIVE_FRAME_MISMATCH",
                        )
                    else:
                        _require(
                            observed.get("adapter") == "animation_layer_recorded"
                            and observed.get("requested_range") == args,
                            "CURRENT_ANIMATION_NATIVE_RECORDING_RANGE_MISMATCH",
                        )
                        candidate = recording_layer_candidate(
                            observed,
                            args,
                            request_id=result['request_id'],
                            contract_sha256=bindings[capability]['contract_sha256'],
                        )
                        report['recording_candidate'] = candidate
                        report['sample_coverage_state'] = candidate['sample_coverage_state']
                        report["recording_observation"] = observed
                        report["signed_recording_receipt"] = signed
                        report["signed_recording_request"] = request
                        report["native_recording_verified"] = True
                if not self._stop_recording(
                    identity, rate, bindings, config, timeout, report, cancel
                ):
                    return report
                if not self._restore_export_range(
                    start, end, identity, rate, bindings, config, owned_job, timeout, report, cancel
                ):
                    return report
                self._snapshot(identity)
                self._unchanged_installation(bindings, config)
                if cancel():
                    report["status"] = "cancelled"
                    return report
                before_export, _ = self._snapshot(identity)
                _require(self._owned_job() == owned_job, 'CURRENT_ANIMATION_JOB_SCOPE_CHANGED')
                qt = self._recording_flag(report, rate, "qt_before_export")
                _require(
                    qt["recording_armed"] is False,
                    "CURRENT_ANIMATION_RECORDING_REARMED_BEFORE_EXPORT",
                )
                _require(
                    (qt['start_frame'], qt['end_frame'], qt['current_frame'])
                    == (start, end, start),
                    'CURRENT_ANIMATION_EXPORT_RANGE_CHANGED',
                )
                previous_result = report["native_result"]
                _pending(report)
                export_payload = {"timeout": timeout}
                if compatibility:
                    export_payload['usd_normals_compatibility'] = True
                exported = exporter(export_payload, cancel=cancel)
                report["export"] = exported
                result = exported.get("native_result")
                if type(result) is dict:
                    report["native_result"] = result
                    report.update({key: result[key] for key in _AXES if key in result})
                elif exported.get("effect_state") == "none":
                    # No export entered; the earlier recording remains applied.
                    report["native_result"] = previous_result
                    report.update(
                        {key: previous_result[key] for key in _AXES if key in previous_result}
                    )
                if exported.get("status") == "cancelled":
                    _require(
                        _native_success(result)
                        if result is not None
                        else exported.get("effect_state") == "none",
                        exported.get("reason_code")
                        or "CURRENT_ANIMATION_CANCELLED_EXPORT_UNSETTLED",
                    )
                    report["status"] = "cancelled"
                    return report
                _require(
                    _native_success(result),
                    exported.get("reason_code") or "CURRENT_ANIMATION_EXPORT_UNCONFIRMED",
                )
                output = Path(exported["staging_path"]) / profile.expected_files[0]
                operation = export_operation(profile, output, options)
                signed, request = self._signed_receipt(
                    result, operation, identity, bindings["api.export_api.ExportUSDW"]
                )
                report["signed_export_receipt"] = signed
                report["signed_export_request"] = request
                after_export, _ = self._snapshot(identity)
                report["export_generation_proof"] = self._generation_proof(
                    before_export, after_export, identity
                )
                self._unchanged_installation(bindings, config)
                qt = self._recording_flag(report, rate, "qt_after_export")
                _require(
                    qt["recording_armed"] is False,
                    "CURRENT_ANIMATION_RECORDING_REARMED_AFTER_EXPORT",
                )
                _require(
                    (qt['start_frame'], qt['end_frame'], qt['current_frame'])
                    == (start, end, start),
                    'CURRENT_ANIMATION_EXPORT_RANGE_CHANGED',
                )
                if cancel():
                    report["status"] = "cancelled"
                    return report
                report["cache_verification"] = self._cache(
                    exported, profile, start, end, rate, report
                )
                report.update(
                    sample_coverage_state='verified_authored_usd_cache',
                    exact_sample_coverage_verified=True,
                )
                self._snapshot(identity)
                qt = self._recording_flag(report, rate, "qt_after_cache")
                _require(
                    qt["recording_armed"] is False,
                    "CURRENT_ANIMATION_RECORDING_REARMED_DURING_CACHE_READ",
                )
                _require(
                    (qt['start_frame'], qt['end_frame'], qt['current_frame'])
                    == (start, end, start),
                    'CURRENT_ANIMATION_EXPORT_RANGE_CHANGED',
                )
                if cancel():
                    report["status"] = "cancelled"
                    return report
                report.update(
                    status="completed",
                    recording_complete=True,
                    exported_cache_geometry_verified=True,
                )
        except Exception as error:
            unknown = (
                report.get("effect_state") == "unknown"
                or report.get("transport_state") == "uncertain"
                or report.get("native_entry_state") == "async_pending"
            )
            report.update(
                status="unknown_outcome"
                if unknown
                else "recovery_required"
                if attempted
                else "precondition_failed",
                reason_code=getattr(error, "reason_code", None)
                or str(error)
                or "CURRENT_ANIMATION_EXECUTION_FAILED",
                exception_type=type(error).__name__,
                exception_detail=str(error)[:200],
            )
            diagnostic = getattr(error, "host_failure_diagnostic", None)
            if type(diagnostic) is dict:
                report["host_failure_diagnostic"] = diagnostic
                if diagnostic.get("reported_result_axes", {}).get("transport_state") == "uncertain":
                    report["status"] = "unknown_outcome"
        return report
