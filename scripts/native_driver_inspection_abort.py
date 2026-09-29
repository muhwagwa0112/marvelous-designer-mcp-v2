"""Owned-process close permission for authenticated, precisely allowlisted inspection history.

Unknown fixture job outcomes and document trust are evidence, never rewritten here.
This is distinct from both initial-read startup and no-SDK abort admission.
"""

import sqlite3
from contextlib import contextmanager
from pathlib import Path

from . import native_driver_startup_read_abort as startup
from . import native_driver_teardown as cleanup
from .native_driver_support import latest_attempt

FABRIC_INFO = "api.fabric_api.GetFabricInfo"


def _inspection_receipt(command, receipt, bindings, profile_id):
    from marvd_mcp.shared.codec import digest, loads

    operation = loads(bytes(command["raw_bytes"]))["operation"]
    capability = operation.get("capability_id")
    binding = bindings.get(capability, {})
    # Contract digest pins the full original signature, source, runtime and profile metadata.
    if (
        binding.get("profile_id") != profile_id
        or profile_id != "final-candidate"
        or not binding.get("runtime_fingerprint")
        or binding.get("contract_sha256")
        != digest({k: v for k, v in binding.items() if k != "contract_sha256"})
        or receipt["contract_sha256"] != binding.get("contract_sha256")
        or binding.get("effects") != ["scene_read"]
        or binding.get("paths") != []
        or binding.get("return_rule") != "GetterValue"
        or binding.get("required_postconditions") != []
    ):
        return False
    result = receipt["operation_result"]
    if not (
        receipt["native_entry_state"] == "returned"
        and receipt["return_kind"] == "synchronous"
        and receipt["transport_state"] == "responded"
        and receipt["api_outcome"] == "success"
        and receipt["effect_state"] == "none"
        and receipt["postcondition_state"] == "not_applicable"
        and result.get("native_started") is True
        and result.get("evidence_origin") == "md_native"
        and receipt["artifacts"] == []
        and result.get("artifacts") == []
        and receipt["step_id"] == capability
    ):
        return False
    if capability in {"workflow." + name for name in startup.INITIAL_WORKFLOWS}:
        # Job correlation is authenticated by the common scanner; not restricted to initial
        # read job.
        return startup._read_only_startup_receipt(command, receipt, bindings, receipt["job_id"])
    args = operation.get("args")
    return (
        capability == FABRIC_INFO
        and operation.get("kind") == "api"
        and operation.get("module") == "fabric_api"
        and operation.get("function") == "GetFabricInfo"
        and operation.get("workflow") is None
        and operation.get("kwargs") == {}
        and type(args) is list
        and len(args) == 1
        and type(args[0]) is int
        and 0 <= args[0] <= 2147483647
        and binding.get("kind") == "api"
        and binding.get("module") == "fabric_api"
        and binding.get("function") == "GetFabricInfo"
        and binding.get("workflow") is None
        and binding.get("signature") == "GetFabricInfo(arg0: int) -> str"
        and binding.get("preconditions") == []
        and binding.get("source") == "https://developer.marvelousdesigner.com/list.html"
    )


def _authenticated_job_chain(commands, jobs, writers, dispatcher, read_job_id):
    """Called only AFTER every original command/receipt/permit has authenticated.

    Two-job exception only: initial read epoch 1, then fixture inspection epoch 2.
    Publisher identity is native authority, never a broker-service owner descriptor.
    """
    from marvd_mcp.shared.codec import loads

    require = cleanup._abort_require
    groups = []
    for command in commands:
        wire = loads(bytes(command["raw_bytes"]))
        scope = (command["job_id"], command["broker_id"], command["epoch"], wire["session_id"])
        if not groups or groups[-1][0] != scope:
            groups.append((scope, []))
        groups[-1][1].append(command)
    require(1 <= len(groups) <= 2, "INSPECTION_MIXED_OR_REENTERED_JOB_SCOPE")
    job_rows = {row["id"]: dict(row) for row in jobs.execute("SELECT * FROM jobs")}
    require(len(job_rows) == len(groups), "INSPECTION_JOB_SCOPE_NOT_UNIQUE")
    first = groups[0][0]
    require(
        first[0] == read_job_id and job_rows[first[0]]["kind"] == "domain.read",
        "INSPECTION_INITIAL_READ_REQUIRED",
    )
    last = groups[-1][0]
    require(
        last[1:3] == (dispatcher.broker_id, dispatcher.epoch)
        and all(row["session_id"] == last[3] for row in writers),
        "INSPECTION_CURRENT_SCOPE_MISMATCH",
    )
    for scope, rows in groups:
        job = job_rows[scope[0]]
        require(job["state"] in {"completed", "failed", "unknown"}, "INSPECTION_JOB_NOT_TERMINAL")
        require(
            all(
                job["created_at"] <= row["created_at"] <= row["updated_at"] <= job["updated_at"]
                for row in rows
            ),
            "INSPECTION_JOB_COMMAND_TIME_MISMATCH",
        )
    if len(groups) == 2:
        require(
            first[0] != last[0] and job_rows[last[0]]["kind"] == "qualification.fixture",
            "INSPECTION_FIXTURE_JOB_REQUIRED",
        )
        # Existing same-publisher/same-session read+fixture history remains supported.
        if first[1:] != last[1:]:
            require(
                first[2] == 1 and last[2] == 2 and first[1] != last[1] and first[3] != last[3],
                "INSPECTION_EPOCH_TRANSITION_INVALID",
            )
            claims = []
            claim_times = []
            for row in jobs.execute(
                "SELECT at, detail_json FROM ownership_events WHERE kind='leadership_claimed' "
                "ORDER BY seq"
            ):
                detail = loads(row["detail_json"])
                claim = (detail["broker_instance_id"], detail["epoch"])
                require(not detail.get("recovery"), "INSPECTION_RECOVERY_TAKEOVER_NOT_ALLOWED")
                if not claims or claim != claims[-1]:
                    claims.append(claim)
                    claim_times.append(row["at"])
            require(claims == [first[1:3], last[1:3]], "INSPECTION_LEADERSHIP_CHAIN_MISMATCH")
            require(
                claim_times[0] <= groups[0][1][0]["created_at"]
                and job_rows[first[0]]["updated_at"]
                <= claim_times[1]
                <= groups[1][1][0]["created_at"],
                "INSPECTION_EPOCH_OVERLAP",
            )
        require(
            job_rows[first[0]]["updated_at"] <= groups[1][1][0]["created_at"],
            "INSPECTION_JOBS_OVERLAP",
        )
    return [
        {
            "job_id": scope[0],
            "publisher_id": scope[1],
            "epoch": scope[2],
            "session_id": scope[3],
            "command_count": len(rows),
            "preserved_job_state": job_rows[scope[0]]["state"],
        }
        for scope, rows in groups
    ]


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
        with sqlite3.connect(
            Path(self.ownership.store.path).resolve().as_uri() + "?mode=ro", uri=True
        ) as db:
            rows = db.execute("SELECT id, kind, state FROM jobs").fetchall()
        cleanup._abort_require(
            any(jid == read.get("job_id") and kind == "domain.read" for jid, kind, state in rows)
            and all(
                state in {"completed", "failed", "unknown"}
                and (
                    kind == "qualification.fixture"
                    or kind == "domain.read"
                    and jid == read.get("job_id")
                )
                for jid, kind, state in rows
            ),
            "INSPECTION_JOB_SCOPE_OR_STATE_INVALID",
        )
        return cleanup._authenticated_abort_history(
            self.dispatcher,
            self.ownership,
            accept_receipt=lambda command, receipt: _inspection_receipt(
                command, receipt, bindings, config["profile_id"]
            ),
            proof_kind="authenticated_inspection_only",
            _inspection_read_job=read["job_id"],
        )


@contextmanager
def authenticated_inspection_only_scope(*, run_root, run_id, dispatcher, ownership, exited=False):
    from marvd_mcp.shared.fence import InstanceGuard

    guard = InstanceGuard.for_instance(dispatcher.paths.instance.to_dict(), timeout_ms=0)
    cleanup._abort_require(guard.acquire().acquired, "ABORT_NATIVE_GUARD_BUSY")
    try:
        scope = _InspectionScope(
            Path(run_root), run_id, dispatcher, ownership, guard, exited=exited
        )
        scope.recheck(exited=exited)
        yield scope
    finally:
        guard.release()


def abort_inspection_only(*, run_root, run_id, dispatcher, ownership):
    return cleanup._execute_abort(
        run_root=run_root,
        run_id=run_id,
        dispatcher=dispatcher,
        ownership=ownership,
        scope_factory=authenticated_inspection_only_scope,
        stage="abort-inspection-only",
        success_status="aborted_inspection_only",
    )


def rollback_aborted_inspection_only(
    *, run_root, run_id, dispatcher, ownership, private_root, settings_path
):
    from .native_driver_installation import rollback_registration

    started = False
    try:
        with authenticated_inspection_only_scope(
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
    return cleanup._abort_receipt(run_root, run_id, "rollback-aborted-inspection-only", payload)
