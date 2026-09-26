"""Owned-process close permission for authenticated, precisely allowlisted inspection history.

Unknown fixture job outcomes and document trust are evidence, never rewritten here.
This is distinct from both initial-read startup and no-SDK abort admission.
"""
from contextlib import contextmanager
from pathlib import Path
import sqlite3

from . import native_driver_teardown as cleanup
from . import native_driver_startup_read_abort as startup
from .native_driver_support import latest_attempt

FABRIC_INFO = "api.fabric_api.GetFabricInfo"


def _inspection_receipt(command, receipt, bindings, profile_id):
    from marvd_mcp.shared.codec import loads, digest
    operation = loads(bytes(command["raw_bytes"]))["operation"]
    capability = operation.get("capability_id")
    binding = bindings.get(capability, {})
    # Contract digest pins the full original signature, source, runtime and profile metadata.
    if (binding.get("profile_id") != profile_id or profile_id != "final-candidate"
            or not binding.get("runtime_fingerprint")
            or binding.get("contract_sha256") != digest({k: v for k, v in binding.items() if k != "contract_sha256"})
            or receipt["contract_sha256"] != binding.get("contract_sha256")
            or binding.get("effects") != ["scene_read"] or binding.get("paths") != []
            or binding.get("return_rule") != "GetterValue" or binding.get("required_postconditions") != []):
        return False
    result = receipt["operation_result"]
    if not (receipt["native_entry_state"] == "returned" and receipt["return_kind"] == "synchronous"
            and receipt["transport_state"] == "responded" and receipt["api_outcome"] == "success"
            and receipt["effect_state"] == "none" and receipt["postcondition_state"] == "not_applicable"
            and result.get("native_started") is True and result.get("evidence_origin") == "md_native"
            and receipt["artifacts"] == [] and result.get("artifacts") == []
            and receipt["step_id"] == capability):
        return False
    if capability in {"workflow." + name for name in startup.INITIAL_WORKFLOWS}:
        # Job correlation is authenticated by the common scanner; not restricted to initial read job.
        return startup._read_only_startup_receipt(command, receipt, bindings, receipt["job_id"])
    args = operation.get("args")
    return (capability == FABRIC_INFO and operation.get("kind") == "api"
        and operation.get("module") == "fabric_api" and operation.get("function") == "GetFabricInfo"
        and operation.get("workflow") is None and operation.get("kwargs") == {}
        and type(args) is list and len(args) == 1 and type(args[0]) is int and 0 <= args[0] <= 2147483647
        and binding.get("kind") == "api" and binding.get("module") == "fabric_api"
        and binding.get("function") == "GetFabricInfo" and binding.get("workflow") is None
        and binding.get("signature") == "GetFabricInfo(arg0: int) -> str"
        and binding.get("preconditions") == []
        and binding.get("source") == "https://developer.marvelousdesigner.com/list.html")


class _InspectionScope(startup._StartupReadScope):
    additional_code_paths = (startup.__file__, __file__)
    abort_stage = "abort-inspection-only"
    aborted_status = "aborted_inspection_only"
    corroboration_kind = "inspection_launch_identity_corroboration"
    corroboration_stage = "inspection-identity-corroboration"

    def work_proof(self):
        from marvd_mcp.shared.codec import loads
        from marvd_mcp.shared.config_codec import load_bridge_config
        bindings = loads((Path(self.install["bundle_root"]) / "native_bindings.json").read_bytes())
        config = load_bridge_config(self.install["sidecar_path"])
        read = loads(latest_attempt(Path(self.run_root), self.run_id, "read").read_bytes())
        # Only original initial read and fixture jobs, with their original terminal outcomes.
        with sqlite3.connect(Path(self.ownership.store.path).resolve().as_uri() + "?mode=ro", uri=True) as db:
            rows = db.execute("SELECT id, kind, state FROM jobs").fetchall()
        cleanup._abort_require(any(jid == read.get("job_id") and kind == "domain.read" for jid, kind, state in rows)
            and all(state in {"completed", "failed", "unknown"} and
                (kind == "qualification.fixture" or kind == "domain.read" and jid == read.get("job_id"))
                for jid, kind, state in rows), "INSPECTION_JOB_SCOPE_OR_STATE_INVALID")
        return cleanup._authenticated_abort_history(self.dispatcher, self.ownership,
            accept_receipt=lambda command, receipt: _inspection_receipt(command, receipt, bindings, config["profile_id"]),
            proof_kind="authenticated_inspection_only")


@contextmanager
def authenticated_inspection_only_scope(*, run_root, run_id, dispatcher, ownership, exited=False):
    from marvd_mcp.shared.fence import InstanceGuard
    guard = InstanceGuard.for_instance(dispatcher.paths.instance.to_dict(), timeout_ms=0)
    cleanup._abort_require(guard.acquire().acquired, "ABORT_NATIVE_GUARD_BUSY")
    try:
        scope = _InspectionScope(Path(run_root), run_id, dispatcher, ownership, guard, exited=exited)
        scope.recheck(exited=exited)
        yield scope
    finally:
        guard.release()


def abort_inspection_only(*, run_root, run_id, dispatcher, ownership):
    return cleanup._execute_abort(run_root=run_root, run_id=run_id, dispatcher=dispatcher, ownership=ownership,
        scope_factory=authenticated_inspection_only_scope, stage="abort-inspection-only",
        success_status="aborted_inspection_only")


def rollback_aborted_inspection_only(*, run_root, run_id, dispatcher, ownership, private_root, settings_path):
    from .native_driver_installation import rollback_registration
    started = False
    try:
        with authenticated_inspection_only_scope(run_root=run_root, run_id=run_id, dispatcher=dispatcher,
                ownership=ownership, exited=True) as scope:
            cleanup._require_broker_absent(scope.install["authority_root"])
            proof = scope.recheck(exited=True)
            started = True
            result = rollback_registration(scope.install, run_id=run_id, private_root=private_root, settings_path=settings_path)
            payload = {**result, "abort_proof": proof, "document_trust_unchanged": True}
    except Exception as error:
        payload = {"status": "residual", "reason_code": str(error), "error_type": type(error).__name__,
                   "candidate_entry_retained": None if started else True, "md_close_attempted": False}
    return cleanup._abort_receipt(run_root, run_id, "rollback-aborted-inspection-only", payload)
