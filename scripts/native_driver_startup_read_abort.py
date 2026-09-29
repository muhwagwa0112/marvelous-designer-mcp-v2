"""Close-only proof for an owned startup session containing only authenticated initial reads.

Does not promote document trust, rewrite launch history or admit arbitrary successful SDK calls.
The original no-SDK abort and generic trusted-document guard remain separate entry points.
"""

from __future__ import annotations

import hashlib
import math
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from . import native_driver_teardown as cleanup
from .native_driver_support import latest_attempt, write_attempt

INITIAL_WORKFLOWS = frozenset({"scene_info", "runtime_manifest", "list_patterns", "list_fabrics"})


def corroborate_live_launch(launch, kernel_instance):
    """Two exact observations, not an epsilon: old psutil roundtrip AND current kernel identity."""
    import psutil

    from marvd_mcp.qualification.host_runner import KERNEL_CREATION_TIME_SOURCE
    from marvd_mcp.shared.bootstrap import observe_process_identity

    source = launch.get("creation_time_source")
    cleanup._abort_require(
        source in {None, KERNEL_CREATION_TIME_SOURCE}, "STARTUP_LAUNCH_TIME_SOURCE_UNSUPPORTED"
    )
    cleanup._abort_require(
        launch.get("status") == "owned"
        and launch.get("pid") == kernel_instance["pid"]
        and launch.get("md_exe_sha256") == kernel_instance["executable_identity"],
        "STARTUP_LAUNCH_PROCESS_MISMATCH",
    )

    def kernel_match(observed):
        cleanup._abort_require(
            all(
                observed.get(key) == kernel_instance[key]
                for key in ("pid", "process_created_at", "executable_identity")
            ),
            "STARTUP_CURRENT_KERNEL_IDENTITY_MISMATCH",
        )

    kernel_match(observe_process_identity(launch["pid"]))
    result = {
        "original_launch_creation_time": launch["creation_time"],
        "kernel_instance": kernel_instance,
        "creation_time_source": source,
    }
    if source == KERNEL_CREATION_TIME_SOURCE:
        cleanup.require_process_match(launch, kernel_instance)
        result["basis"] = "exact_kernel_identity"
    else:
        value = psutil.Process(launch["pid"]).create_time()
        cleanup._abort_require(
            type(value) in {int, float} and math.isfinite(value), "STARTUP_PSUTIL_TIME_INVALID"
        )
        roundtrip = datetime.fromtimestamp(float(value), UTC).isoformat()
        cleanup._abort_require(
            roundtrip == launch["creation_time"], "STARTUP_LEGACY_PSUTIL_ROUNDTRIP_MISMATCH"
        )
        result.update(
            basis="exact_legacy_psutil_plus_authenticated_kernel",
            psutil_value_hex=float(value).hex(),
            psutil_creation_time=roundtrip,
        )
    kernel_match(observe_process_identity(launch["pid"]))
    return result


def _read_only_startup_receipt(command, receipt, bindings, read_job_id):
    from marvd_mcp.broker.no_entry_settlement import _no_sdk_entry
    from marvd_mcp.shared.codec import loads

    if _no_sdk_entry(receipt):
        return True
    operation = loads(bytes(command["raw_bytes"]))["operation"]
    name = operation.get("workflow")
    capability = "workflow." + str(name)
    binding = bindings.get(capability, {})
    arguments = operation.get("kwargs")
    kwargs_ok = arguments == {} or (
        name == "list_patterns"
        and arguments == {"details": True}
        and arguments.get("details") is True
    )
    result = receipt["operation_result"]
    return (
        name in INITIAL_WORKFLOWS
        and operation.get("capability_id") == capability
        and operation.get("kind") == "workflow"
        and operation.get("module") is None
        and operation.get("function") is None
        and operation.get("args") == []
        and kwargs_ok
        and binding.get("kind") == "workflow"
        and binding.get("workflow") == name
        and binding.get("module") is None
        and binding.get("function") is None
        and binding.get("effects") == ["scene_read"]
        and binding.get("paths") == []
        and binding.get("return_rule") == "GetterValue"
        and binding.get("required_postconditions") == []
        and receipt["contract_sha256"] == binding.get("contract_sha256")
        and receipt["job_id"] == read_job_id
        and receipt["step_id"] == capability
        and receipt["native_entry_state"] == "returned"
        and receipt["return_kind"] == "synchronous"
        and receipt["transport_state"] == "responded"
        and receipt["api_outcome"] == "success"
        and receipt["effect_state"] == "none"
        and receipt["postcondition_state"] == "not_applicable"
        and result.get("native_started") is True
        and result.get("evidence_origin") == "md_native"
        and receipt["artifacts"] == []
        and result.get("artifacts") == []
    )


class _StartupReadScope(cleanup._AbortScope):
    additional_code_paths = (__file__,)
    abort_stage = "abort-readonly-startup"
    aborted_status = "aborted_readonly_startup"
    corroboration_kind = "startup_read_launch_identity_corroboration"
    corroboration_stage = "startup-read-identity-corroboration"

    def __init__(self, *args, exited=False):
        super().__init__(*args)
        self.exited = exited
        self.identity_ref = None
        self.identity_observation = None

    def _launch_hash(self):
        return hashlib.sha256(
            latest_attempt(Path(self.run_root), self.run_id, "launch").read_bytes()
        ).hexdigest()

    def _load_corroboration(self):
        from marvd_mcp.shared.codec import loads, verify

        previous = loads(
            latest_attempt(Path(self.run_root), self.run_id, self.abort_stage).read_bytes()
        )
        cleanup._abort_require(
            previous.get("status") == self.aborted_status, "STARTUP_NORMAL_EXIT_RECEIPT_REQUIRED"
        )
        ref = previous["proof"]["identity_corroboration_ref"]
        path = Path(self.run_root) / ref["path"]
        cleanup._abort_require(
            path.resolve().is_relative_to(Path(self.run_root).resolve()) and not path.is_symlink(),
            "STARTUP_CORROBORATION_PATH_ESCAPE",
        )
        raw = path.read_bytes()
        cleanup._abort_require(
            hashlib.sha256(raw).hexdigest() == ref["sha256"] and len(raw) == ref["size"],
            "STARTUP_CORROBORATION_HASH_MISMATCH",
        )
        envelope = loads(raw)["identity_envelope"]
        cleanup._abort_require(
            verify(envelope, self.dispatcher.secret)
            and envelope.get("kind") == self.corroboration_kind,
            "STARTUP_CORROBORATION_SIGNATURE_INVALID",
        )
        value = envelope["context"]
        cleanup._abort_require(
            value["run_id"] == self.run_id
            and value["launch_stage_sha256"] == self._launch_hash()
            and value["identity"]["kernel_instance"] == self.dispatcher.paths.instance.to_dict(),
            "STARTUP_CORROBORATION_SCOPE_MISMATCH",
        )
        self.identity_ref, self.saved_corroboration = ref, value
        return value["identity"]

    def _match_launch(self, launch, kernel):
        if self.exited:
            observed = self.identity_observation or self._load_corroboration()
            cleanup._abort_require(
                observed["original_launch_creation_time"] == launch["creation_time"]
                and observed["creation_time_source"] == launch.get("creation_time_source")
                and observed["kernel_instance"] == kernel,
                "STARTUP_CORROBORATION_LAUNCH_MISMATCH",
            )
        else:
            observed = corroborate_live_launch(launch, kernel)
        if self.identity_observation is not None:
            cleanup._abort_require(
                observed == self.identity_observation, "STARTUP_IDENTITY_CHANGED_DURING_CLOSE"
            )
        self.identity_observation = observed

    def anchors(self):
        return cleanup._abort_anchors(
            self.run_root,
            self.run_id,
            self.dispatcher,
            self.ownership,
            _match_launch=self._match_launch,
        )

    def match_current_process(self, launch, observed):
        expected = self.dispatcher.paths.instance.to_dict()
        cleanup._abort_require(
            all(
                observed.get(key) == expected[key]
                for key in ("pid", "process_created_at", "executable_identity")
            ),
            "STARTUP_CURRENT_KERNEL_IDENTITY_MISMATCH",
        )

    def work_proof(self):
        from marvd_mcp.shared.codec import loads

        # _abort_anchors has verified the original bundle file inventory and sidecar.
        bindings = loads((Path(self.install["bundle_root"]) / "native_bindings.json").read_bytes())
        read = loads(latest_attempt(Path(self.run_root), self.run_id, "read").read_bytes())
        cleanup._abort_require(
            isinstance(read.get("job_id"), str), "STARTUP_READ_JOB_ANCHOR_REQUIRED"
        )
        return cleanup._authenticated_abort_history(
            self.dispatcher,
            self.ownership,
            accept_receipt=lambda command, receipt: _read_only_startup_receipt(
                command, receipt, bindings, read["job_id"]
            ),
            proof_kind="authenticated_readonly_startup",
        )

    def recheck(self, *, exited=False):
        from marvd_mcp.shared.codec import sign

        self.exited = exited
        proof = super().recheck(exited=exited)
        context = {
            "run_id": self.run_id,
            "launch_stage_sha256": self._launch_hash(),
            "launch_receipt_sha256": proof["launch_receipt_sha256"],
            "original_bundle_id": proof["original_bundle_id"],
            "original_config_sha256": proof["original_config_sha256"],
            "identity": self.identity_observation,
        }
        if self.identity_ref is None:
            cleanup._abort_require(not exited, "STARTUP_LIVE_CORROBORATION_REQUIRED")
            envelope = {"kind": self.corroboration_kind, "context": context}
            envelope["signature"] = sign(envelope, self.dispatcher.secret)
            path = write_attempt(
                Path(self.run_root),
                self.run_id,
                self.corroboration_stage,
                {"identity_envelope": envelope, "original_receipts_modified": False},
            )
            self.identity_ref = {
                "path": path.relative_to(self.run_root).as_posix(),
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                "size": path.stat().st_size,
            }
            self.saved_corroboration = context
        cleanup._abort_require(
            context == self.saved_corroboration, "STARTUP_CORROBORATION_CONTEXT_CHANGED"
        )
        proof["identity_corroboration_ref"] = self.identity_ref
        return proof

    def close_target(self):
        kernel = self.dispatcher.paths.instance
        return {
            "status": "owned",
            "pid": kernel.pid,
            "creation_time": kernel.process_created_at,
            "md_exe_sha256": kernel.executable_identity,
            "_abort_main_hwnd": self.launch["_abort_main_hwnd"],
            "identity_basis": "separately_corroborated_kernel_close_target",
        }


@contextmanager
def authenticated_readonly_startup_scope(*, run_root, run_id, dispatcher, ownership, exited=False):
    from marvd_mcp.shared.fence import InstanceGuard

    guard = InstanceGuard.for_instance(dispatcher.paths.instance.to_dict(), timeout_ms=0)
    cleanup._abort_require(guard.acquire().acquired, "ABORT_NATIVE_GUARD_BUSY")
    scope = _StartupReadScope(Path(run_root), run_id, dispatcher, ownership, guard, exited=exited)
    try:
        scope.recheck(exited=exited)
        yield scope
    finally:
        guard.release()


def abort_readonly_startup(*, run_root, run_id, dispatcher, ownership):
    return cleanup._execute_abort(
        run_root=run_root,
        run_id=run_id,
        dispatcher=dispatcher,
        ownership=ownership,
        scope_factory=authenticated_readonly_startup_scope,
        stage="abort-readonly-startup",
        success_status="aborted_readonly_startup",
    )


def rollback_aborted_readonly_startup(
    *, run_root, run_id, dispatcher, ownership, private_root, settings_path
):
    from .native_driver_installation import rollback_registration

    started = False
    try:
        with authenticated_readonly_startup_scope(
            run_root=run_root,
            run_id=run_id,
            dispatcher=dispatcher,
            ownership=ownership,
            exited=True,
        ) as scope:
            cleanup._require_broker_absent(scope.install["authority_root"])
            proof = scope.recheck(exited=True)
            started = True
            result = rollback_registration(
                scope.install, run_id=run_id, private_root=private_root, settings_path=settings_path
            )
            payload = {**result, "abort_proof": proof, "document_trust_unchanged": True}
    except Exception as error:
        payload = {
            "status": "residual",
            "reason_code": str(error),
            "error_type": type(error).__name__,
            "candidate_entry_retained": None if started else True,
            "md_close_attempted": False,
        }
    return cleanup._abort_receipt(run_root, run_id, "rollback-aborted-readonly-startup", payload)
