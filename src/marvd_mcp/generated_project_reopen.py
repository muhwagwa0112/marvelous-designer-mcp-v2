"""Exact selected-project import in a real, disposable verifier parent.

The journal proves an import and a path/generation transition only. It does not
prove editable garment semantics, rest, quality, formats, or consumer delivery.
"""

import os
from pathlib import Path

from .adapters.project import ZPRJ_FIELDS, compile_open_project
from .atomic import sha256_file
from .generated_candidates import ActionKind, CandidateEvidence, EvidenceRejected, WorkerEvidence
from .generated_store import GeneratedCandidateStore
from .shared.codec import NativeCodec, canonical_bytes, digest, loads

CONTRACT = "generated_selected_reopen_v1"


class GeneratedReopenUnknown(EvidenceRejected):
    native_outcome_unknown = True


def _require(value, reason):
    if not value:
        raise EvidenceRejected(reason)


def selected_reopen_binding(store, action):
    """Authenticate the approved action, fresh-worker source, and sealed bytes.

    This reads existing broker/native journals and local artifacts; it performs
    no SDK discovery and cannot elect a worker or approve a different project.
    """
    _require(type(store) is GeneratedCandidateStore, "GENERATED_FINALIZER_STORE_REQUIRED")
    store._same_action(action)
    plan = store.load_approved_batch(action.run_id)
    args = loads(action.arguments_json)
    _require(
        action.kind is ActionKind.FINALIZE
        and action.native_reservation == plan.final_native_limit
        and action.key == "candidate/" + args["candidate_id"] + "/final/verify"
        and args["output_profile_sha256"] == plan.output_profile_sha256,
        "GENERATED_FINALIZER_ACTION_CHANGED",
    )
    acquired_action = store.action(
        store.action_identity(action.run_id, "candidate/" + args["candidate_id"] + "/final/acquire")
    )
    acquired = store.verified_result(acquired_action.action_id)
    receipt = store.source_receipt(acquired_action.action_id)
    acquired_args = loads(acquired_action.arguments_json)
    _require(
        acquired_action.kind is ActionKind.ACQUIRE
        and type(acquired) is WorkerEvidence
        and store.source_evidence(acquired_action.action_id) == acquired
        and receipt is not None
        and acquired_args.get("purpose") == "verify_selected"
        and acquired_args.get("selected_candidate_id") == args["candidate_id"]
        and acquired_args.get("selected_project_sha256") == args["project_sha256"]
        and acquired.worker_id == args["worker_id"]
        and acquired.scope_sha256 == args["worker_scope_sha256"],
        "GENERATED_FINALIZER_VERIFIER_ACQUISITION_REQUIRED",
    )
    scope = receipt["source"].get("generated_scope")
    runtime = receipt["source"].get("native_runtime")
    _require(
        type(scope) is dict
        and scope.get("worker_id") == acquired.worker_id
        and scope.get("run_id") == action.run_id
        and scope.get("lifecycle_scope_sha256") == acquired.scope_sha256
        and type(runtime) is dict
        and set(runtime) == {"deployment", "runtime_root", "native_contract_request_id"},
        "GENERATED_FINALIZER_ACQUIRED_RUNTIME_REQUIRED",
    )
    # The original protection shape may include additional document metadata;
    # identity and protected roots must still agree with the approved original.
    approved_original = store.approval_manifest(action.run_id)["original_scope"]
    _require(
        scope.get("original", {}).get("instance") == approved_original.get("instance")
        and scope.get("original", {}).get("document")
        == {
            "document_id": approved_original.get("document_id"),
            "generation": approved_original.get("document_generation"),
        }
        and scope.get("instance", {}).get("pid")
        != approved_original.get("instance", {}).get("pid"),
        "GENERATED_FINALIZER_ORIGINAL_SCOPE_CHANGED",
    )
    from .garment_execution_scope import _overlap, _root

    root = _root(scope.get("project_root"))
    outputs = [_root(value) for value in scope.get("output_roots", [])]
    protected = [_root(value) for value in scope.get("original", {}).get("protected_roots", [])]
    approved_roots = [_root(value) for value in approved_original.get("output_roots", [])]
    _require(
        root.is_relative_to(_root(acquired.output_root))
        and _root(acquired.output_root) in outputs
        and protected
        and approved_roots
        and all(any(p == a or p in a.parents for p in protected) for a in approved_roots)
        and not any(_overlap(a, b) for a in outputs for b in (*protected, *approved_roots)),
        "GENERATED_FINALIZER_ROOTS_UNQUALIFIED",
    )
    candidate_action = store.action(
        store.action_identity(action.run_id, "candidate/" + args["candidate_id"] + "/execute")
    )
    candidate = store.verified_result(candidate_action.action_id)
    candidate_receipt = store.source_receipt(candidate_action.action_id)
    _require(
        candidate_action.kind is ActionKind.GENERATE
        and type(candidate) is CandidateEvidence
        and store.source_evidence(candidate_action.action_id) == candidate
        and candidate_receipt is not None
        and candidate.outcome == "sealed"
        and candidate.all_final_quality_passed
        and candidate.all_required_metrics_observed
        and candidate.candidate_id == args["candidate_id"]
        and candidate.project_sha256 == args["project_sha256"]
        and candidate.project_manifest_ref == args["project_manifest_ref"],
        "GENERATED_FINALIZER_SELECTED_CANDIDATE_UNSEALED",
    )
    from .native_generated_candidates import authenticate_generated_child

    _require(
        authenticate_generated_child(
            store, candidate_action, store.child_job(candidate_action.action_id)
        )
        == candidate,
        "GENERATED_FINALIZER_CANDIDATE_SOURCE_CHANGED",
    )
    project = candidate_receipt["source"].get("project_exports", {}).get("zprj", {})
    from .artifacts.paths import InspectionLimits, checked_path

    staging = checked_path(
        Path(project["staging_path"]), (Path(project["staging_path"]).resolve(),)
    )
    manifest = checked_path(Path(candidate.project_manifest_ref), (staging,))
    _require(
        manifest.stat().st_size <= InspectionLimits().max_file_bytes,
        "GENERATED_FINALIZER_MANIFEST_TOO_LARGE",
    )
    serialized = loads(manifest.read_bytes())
    _require(
        serialized.get("complete") is True
        and serialized.get("verification") == project.get("verification"),
        "GENERATED_FINALIZER_PROJECT_MANIFEST_CHANGED",
    )
    files = [
        row
        for row in project.get("verification", {}).get("files", [])
        if Path(row["path"]).suffix.lower() == ".zprj"
    ]
    _require(len(files) == 1, "GENERATED_FINALIZER_PROJECT_AMBIGUOUS")
    source = checked_path(Path(files[0]["path"]), (staging,))
    _require(
        files[0]["sha256"] == candidate.project_sha256
        and sha256_file(source) == candidate.project_sha256,
        "GENERATED_FINALIZER_SELECTED_BYTES_CHANGED",
    )
    destination = root / "selected-project" / action.action_id / "selected.zprj"
    _require(
        source != destination and not source.is_relative_to(root),
        "GENERATED_FINALIZER_SEALED_SOURCE_NOT_SEPARATE",
    )
    return {
        "contract": CONTRACT,
        "run_id": plan.run_id,
        "approved_manifest_sha256": plan.approved_manifest_sha256,
        "finalize_action_id": action.action_id,
        "arguments_sha256": digest(args),
        "native_reservation": action.native_reservation,
        "acquisition_action_id": acquired_action.action_id,
        "acquisition_source_sha256": digest(receipt),
        "worker_scope_sha256": acquired.scope_sha256,
        "worker_instance": scope["instance"],
        "worker_scope": scope,
        "initial_document": scope["document"],
        "native_runtime": runtime,
        "selected_candidate_action_id": candidate_action.action_id,
        "selected_candidate_source_sha256": digest(candidate_receipt),
        "candidate_id": candidate.candidate_id,
        "selected_project_sha256": candidate.project_sha256,
        "source_path": str(source),
        "project_manifest_ref": str(manifest),
        "project_manifest_sha256": sha256_file(manifest),
        "verifier_local_path": str(destination),
        "quality_profile_sha256": digest(loads(plan.quality_profile_json)),
        "output_profile_sha256": plan.output_profile_sha256,
        "requested_formats": list(plan.requested_formats),
        "consumer_id": plan.consumer_id,
        "require_consumer": plan.require_consumer,
        "deadline_utc": plan.deadline_utc,
    }


def _tables(database):
    with database.transaction() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS generated_selected_reopens(
            action_id TEXT PRIMARY KEY, job_id TEXT NOT NULL UNIQUE, grant_sha256 TEXT NOT NULL,
            state TEXT NOT NULL, payload_json BLOB NOT NULL, result_json BLOB)""")


def require_reopen_contract(session):
    from .contracts import runtime_fingerprint

    runtime = session._runtime_snapshot or {}
    binding = session.bridge.bindings.get("api.import_api.ImportZprjW", {})
    options = [
        row for row in runtime.get("option_types", []) if row.get("name") == "ImportZPRJOption"
    ]
    _require(
        binding.get("effects") is not None
        and "destructive" in binding["effects"]
        and "external" not in binding["effects"]
        and binding.get("postcondition_adapter") == "project_path_matches"
        and binding.get("runtime_fingerprint") == runtime_fingerprint(runtime)
        and "project_path_matches"
        in runtime.get("native_call_budget_bounded_postcondition_adapters", [])
        and len(options) == 1
        and not options[0].get("error")
        and all(
            any(
                field.get("name") == name
                and field.get("runtime_type") == kind
                and field.get("default_observed") is True
                and not field.get("error")
                for field in options[0].get("fields", [])
            )
            for name, kind in ZPRJ_FIELDS.items()
        ),
        "GENERATED_FINALIZER_REOPEN_READBACK_CONTRACT_UNAVAILABLE",
    )


def prepare_reopen_intent(session, selection, grant):
    """Freeze before creating the local copy, then never restart this intent."""
    _tables(session.bridge.database)
    action_id, job_id = selection["finalize_action_id"], grant["job_id"]
    payload = {
        "selection": selection,
        "operation": compile_open_project(selection["verifier_local_path"]),
        "initial_document": {
            "document_id": session.document_id,
            "generation": session.document_generation,
        },
    }
    with session.bridge.database.transaction() as db:
        _require(
            db.execute(
                "SELECT 1 FROM generated_selected_reopens WHERE action_id=? OR job_id=?",
                (action_id, job_id),
            ).fetchone()
            is None,
            "GENERATED_FINALIZER_REOPEN_OBSERVE_ONLY",
        )
        db.execute(
            "INSERT INTO generated_selected_reopens VALUES(?,?,?,'copying',?,NULL)",
            (action_id, job_id, digest(grant), canonical_bytes(payload)),
        )
    try:
        source, target = Path(selection["source_path"]), Path(selection["verifier_local_path"])
        from .artifacts.paths import checked_path

        owned_root = Path(selection["worker_scope"]["project_root"])
        target = checked_path(target, (owned_root,), must_exist=False)
        _require(
            sha256_file(source) == selection["selected_project_sha256"],
            "GENERATED_FINALIZER_SOURCE_CHANGED",
        )
        target.parent.mkdir(parents=True, exist_ok=False)
        checked_path(target.parent, (owned_root,))
        with source.open("rb") as original, target.open("xb") as copied:
            while chunk := original.read(1024 * 1024):
                copied.write(chunk)
            copied.flush()
            os.fsync(copied.fileno())
        _require(
            sha256_file(source) == sha256_file(target) == selection["selected_project_sha256"],
            "GENERATED_FINALIZER_COPY_CHANGED",
        )
        with session.bridge.database.transaction() as db:
            changed = db.execute(
                "UPDATE generated_selected_reopens SET state='prepared' WHERE action_id=? "
                "AND state='copying'",
                (action_id,),
            )
            _require(changed.rowcount == 1, "GENERATED_FINALIZER_COPY_INTENT_CHANGED")
    except BaseException:
        with session.bridge.database.transaction() as db:
            db.execute(
                "UPDATE generated_selected_reopens SET state='unknown' WHERE action_id=?",
                (action_id,),
            )
        raise
    return payload["operation"]


def consume_reopen_intent(database, *, action_id, job_id, grant_sha256, operation):
    """Exact bytes and one CAS; invoked only after real signed-policy validation."""
    with database.transaction() as db:
        row = db.execute(
            "SELECT * FROM generated_selected_reopens WHERE action_id=? AND job_id=?",
            (action_id, job_id),
        ).fetchone()
        _require(
            row is not None and row["state"] == "prepared" and row["grant_sha256"] == grant_sha256,
            "GENERATED_FINALIZER_REOPEN_OBSERVE_ONLY",
        )
        saved = loads(bytes(row["payload_json"]))
        selected = saved["selection"]
        from .artifacts.paths import checked_path

        checked_path(
            Path(selected["verifier_local_path"]), (Path(selected["worker_scope"]["project_root"]),)
        )
        _require(
            canonical_bytes(operation) == canonical_bytes(saved["operation"])
            and canonical_bytes(operation)
            == canonical_bytes(compile_open_project(selected["verifier_local_path"]))
            and sha256_file(Path(selected["source_path"])) == selected["selected_project_sha256"]
            and sha256_file(Path(selected["verifier_local_path"]))
            == selected["selected_project_sha256"]
            and sha256_file(Path(selected["project_manifest_ref"]))
            == selected["project_manifest_sha256"],
            "GENERATED_FINALIZER_REOPEN_INTENT_CHANGED",
        )
        changed = db.execute(
            "UPDATE generated_selected_reopens SET state='admitted' WHERE action_id=? AND "
            "state='prepared'",
            (action_id,),
        )
        _require(changed.rowcount == 1, "GENERATED_FINALIZER_REOPEN_OBSERVE_ONLY")
    return saved


def reopen_selected_project(session, stages, writer_lease, selection, grant):
    from .native_garment_stages import NativeGarmentStages
    from .native_runtime import NativeJobBudget, NativeSession

    _require(
        type(session) is NativeSession
        and type(stages) is NativeGarmentStages
        and stages.session is session
        and stages.job_id == grant["job_id"]
        and session.bridge._owner.get() == (session.instance, writer_lease),
        "GENERATED_FINALIZER_REAL_PARENT_REQUIRED",
    )
    NativeJobBudget.require_active(
        session, job_id=grant["job_id"], limit=selection["native_reservation"]
    )
    require_reopen_contract(session)
    operation = prepare_reopen_intent(session, selection, grant)
    identifier = selection["finalize_action_id"]
    try:
        result = stages.call(
            ("selected_project", identifier, "open"),
            operation,
            observed_preconditions=(
                "project_load_semantics_explicit",
                "checkpoint_valid",
                "import_zprj_codec_registered",
            ),
        )
        _require(
            result.get("transport_state") == "responded"
            and result.get("api_outcome") == "success"
            and result.get("postcondition_state") == "passed"
            and result.get("effect_state") == "applied",
            "GENERATED_FINALIZER_REOPEN_UNCONFIRMED",
        )
        from .broker.documents import normalize_path

        decoded = NativeCodec().decode(result["result"])
        path = (
            decoded.get("postcondition", {}).get("active_path") if type(decoded) is dict else None
        )
        _require(
            type(path) is str
            and normalize_path(path) == normalize_path(selection["verifier_local_path"]),
            "GENERATED_FINALIZER_CORRELATED_PATH_CHANGED",
        )
        from .fabric_checkpoint import returned

        scene = returned(
            stages.call(
                ("selected_project", identifier, "path_readback"), session.operation("scene_info")
            )
        )
        _require(
            type(scene) is dict
            and type(scene.get("project_path")) is str
            and normalize_path(scene["project_path"]) == normalize_path(path),
            "GENERATED_FINALIZER_CURRENT_PATH_CHANGED",
        )
        prior = {"document_id": session.document_id, "generation": session.document_generation}
        session.record_document_transition("reopen_confirmed", observed_path=path)
        current = {"document_id": session.document_id, "generation": session.document_generation}
        _require(
            current["document_id"] == prior["document_id"]
            and current["generation"] == prior["generation"] + 1,
            "GENERATED_FINALIZER_GENERATION_UNCONFIRMED",
        )
        observed = {
            "status": "reopened_pending_semantic_readback",
            "effect_state": "applied",
            "postcondition_state": "unavailable",
            "reason_code": "GENERATED_SELECTED_PROJECT_SEMANTIC_READBACK_REQUIRED",
            "finalize_action_id": identifier,
            "current_document": current,
            "previous_document": prior,
            "reopen_receipt": result,
            "selection_sha256": digest(selection),
            "editable_semantics_verified": False,
            "quality_state": "unverified",
            "delivery_state": "unverified",
        }
        with session.bridge.database.transaction() as db:
            changed = db.execute(
                'UPDATE generated_selected_reopens SET '
                "state='reopened_pending_semantics',result_json=? WHERE action_id=? AND "
                "state='admitted'",
                (canonical_bytes(observed), identifier),
            )
            _require(changed.rowcount == 1, "GENERATED_FINALIZER_REOPEN_ADMISSION_UNCONFIRMED")
        return observed
    except BaseException as error:
        with session.bridge.database.transaction() as db:
            db.execute(
                "UPDATE generated_selected_reopens SET state='unknown' WHERE action_id=? AND"
                " state!='reopened_pending_semantics'",
                (identifier,),
            )
        if isinstance(error, Exception):
            raise GeneratedReopenUnknown(
                "GENERATED_FINALIZER_REOPEN_OBSERVE_ONLY:" + str(error)
            ) from error
        raise
