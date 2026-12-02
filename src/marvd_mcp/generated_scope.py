"""Generated document admission, separate from lossless owned-document restore.

The public mode selects a lifecycle. Only an installed environment observation,
then the ordinary signed native policy, can authorize the actual worker.
"""

from copy import deepcopy
from pathlib import Path

from .shared.codec import canonical_bytes, digest, loads
from .shared.protocol import InstanceIdentity, sha256, strict_uuid

CONTRACT = "generated_candidate_scope_v1"
CAPABILITY = "authoring.generated_candidate"


def _require(value, reason):
    if not value:
        raise ValueError(reason)


def _receipts(value):
    return type(value) is list and bool(value) and all(type(row) is dict and row for row in value)


def compile_generated_scope(spec, capabilities):
    from .garment_execution_scope import _document, _overlap, _root

    diagnostics, value = [], None
    try:
        row = capabilities.get("authoring.execution_scope")
        _require(
            type(row) is dict and row.get("contract") == CONTRACT,
            "GENERATED_WORKER_SCOPE_SOURCE_UNAVAILABLE",
        )
        value = deepcopy(row.get("observation"))
        _require(
            type(value) is dict and value.get("mode") == "generated_candidate",
            "GENERATED_WORKER_SCOPE_SOURCE_UNAVAILABLE",
        )
        for field in (
            "lifecycle_id",
            "run_id",
            "worker_id",
            "batch_action_id",
            "launch_attempt_id",
        ):
            strict_uuid(value.get(field))
        _require(
            type(value.get("candidate_id")) is str and value["candidate_id"],
            "GENERATED_BATCH_BINDING_UNOBSERVED",
        )
        sha256(value.get("lifecycle_scope_sha256"))
        current = InstanceIdentity.from_mapping(value.get("instance"))
        document = _document(value.get("document"))
        prior = value.get("original")
        _require(type(prior) is dict, "GENERATED_ORIGINAL_PROTECTION_UNOBSERVED")
        original = InstanceIdentity.from_mapping(prior.get("instance"))
        previous_document = _document(prior.get("document"))
        _require(
            current.pid != original.pid
            and document["document_id"] != previous_document["document_id"],
            "GENERATED_DEDICATED_WORKER_REQUIRED",
        )
        roots, protected = value.get("output_roots"), prior.get("protected_roots")
        _require(
            type(roots) is list and roots and type(protected) is list and protected,
            "GENERATED_OUTPUT_SCOPE_UNOBSERVED",
        )
        roots, protected = [_root(path) for path in roots], [_root(path) for path in protected]
        _require(
            len(set(roots)) == len(roots)
            and len(set(protected)) == len(protected)
            and not any(_overlap(root, old) for root in roots for old in protected),
            "GENERATED_OUTPUT_OVERLAPS_PROTECTED_ROOT",
        )
        requested, project = (
            _root(spec.execution_scope.output_root),
            _root(value.get("project_root")),
        )
        _require(
            requested in roots and (project == requested or requested in project.parents),
            "GENERATED_REQUESTED_ROOT_NOT_OWNED",
        )
        _require(
            value.get("recipe_spec_sha256") == digest(spec.model_dump(mode="json")),
            "GENERATED_RECIPE_SOURCE_CHANGED",
        )
        for field in (
            "dedicated_process_receipts",
            "fresh_document_receipts",
            "original_protection_receipts",
            "output_ownership_receipts",
            "deployment_receipts",
        ):
            _require(_receipts(value.get(field)), "GENERATED_SOURCE_RECEIPTS_REQUIRED:" + field)
        _require(
            value.get("fresh_pattern_count") == 0 and type(value.get("fresh_pattern_count")) is int,
            "GENERATED_FRESH_DOCUMENT_UNOBSERVED",
        )
        canonical_bytes(value)
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        reason = str(error)
        if not reason.startswith("GENERATED_"):
            reason = "GENERATED_SCOPE_OBSERVATION_INVALID"
        diagnostics.append(
            {"feature": CAPABILITY, "target": spec.garment_id, "reason_code": reason}
        )
        value = None
    return {
        "requested": spec.execution_scope.model_dump(mode="json"),
        "observation": value,
        "observation_sha256": digest(value),
        "preservation_scope": "disposable_generated_candidate",
    }, diagnostics


def _grant(session):
    from .workorder.native_garment_policy import _validated_session_grant

    grant = _validated_session_grant(session)
    _require(
        type(grant) is dict and type(grant.get("generated_candidate")) is dict,
        "GENERATED_SIGNED_SCOPE_REQUIRED",
    )
    return grant


def require_generated_worker(session, binding):
    """Recheck the actual WMI-created process, Windows owner, and launch record."""
    from .broker.named_pipe import _token_identity, authorize, current_identity
    from .config import LOCAL_APP_DATA
    from .shared.bootstrap import observe_process_identity

    value = binding["observation"]
    _require(session.instance.to_dict() == value["instance"], "GENERATED_WORKER_INSTANCE_CHANGED")
    actual = observe_process_identity(session.instance.pid)
    _require(
        all(
            actual[key] == value["instance"][key]
            for key in ("pid", "process_created_at", "executable_identity")
        ),
        "GENERATED_KERNEL_IDENTITY_CHANGED",
    )
    caller = current_identity()
    _require(
        authorize(_token_identity(session.instance.pid), caller) is None,
        "GENERATED_WINDOWS_OWNER_CHANGED",
    )
    marker_path = LOCAL_APP_DATA / "MarvD" / "MCP" / "application-launch" / "md-wmi-launch.json"
    marker = loads(marker_path.read_bytes())
    _require(
        marker.get("state") == "created"
        and marker.get("attempt_id") == value["launch_attempt_id"]
        and marker.get("record", {}).get("process_identity") == actual
        and marker.get("sid") == caller.sid
        and marker.get("session_id") == caller.session_id,
        "GENERATED_ACTUAL_LAUNCH_REQUIRED",
    )
    _require(
        observe_process_identity(session.instance.pid) == actual,
        "GENERATED_KERNEL_IDENTITY_CHANGED",
    )
    return actual


def admit_generated_scope(session, grant, snapshot):
    binding = grant.get("generated_candidate")
    _require(
        type(binding) is dict and type(binding.get("observation")) is dict,
        "GENERATED_SIGNED_SCOPE_REQUIRED",
    )
    require_generated_worker(session, binding)
    expected = binding["observation"]["document"]
    _require(
        snapshot.get("document_id") == expected["document_id"]
        and snapshot.get("document_observation", {}).get("document_generation")
        == expected["generation"]
        and type(snapshot.get("patterns_count")) is int
        and snapshot["patterns_count"] == 0
        and snapshot.get("patterns") == [],
        "GENERATED_DOCUMENT_NOT_FRESH",
    )
    _tables(session.bridge.database)
    with session.bridge.database.connection() as db:
        prior = db.execute(
            "SELECT * FROM generated_initial_saves WHERE job_id=?", (grant["job_id"],)
        ).fetchone()
    _require(prior is None, "GENERATED_INITIAL_SAVE_OBSERVE_ONLY")
    return binding


def _tables(database):
    with database.transaction() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS generated_initial_saves(
            job_id TEXT PRIMARY KEY, grant_sha256 TEXT NOT NULL, state TEXT NOT NULL,
            before_document_json BLOB NOT NULL, path TEXT NOT NULL, result_json BLOB)""")


def begin_generated_save(session, before, path):
    grant = _grant(session)
    binding = grant["generated_candidate"]
    require_generated_worker(session, binding)
    root = Path(binding["observation"]["project_root"]).resolve()
    path = Path(path).resolve()
    _require(
        path.is_relative_to(root) and path.suffix.lower() == ".zprj" and not path.exists(),
        "GENERATED_INITIAL_SAVE_PATH_INVALID",
    )
    expected = binding["observation"]["document"]
    _require(
        expected
        == {
            "document_id": before["document_id"],
            "generation": before["document_observation"]["document_generation"],
        },
        "GENERATED_INITIAL_DOCUMENT_CHANGED",
    )
    _tables(session.bridge.database)
    with session.bridge.database.transaction() as db:
        _require(
            db.execute(
                "SELECT 1 FROM generated_initial_saves WHERE job_id=?", (grant["job_id"],)
            ).fetchone()
            is None,
            "GENERATED_INITIAL_SAVE_OBSERVE_ONLY",
        )
        db.execute(
            "INSERT INTO generated_initial_saves VALUES(?,?,'entering',?,?,NULL)",
            (grant["job_id"], digest(grant), canonical_bytes(expected), str(path)),
        )


def finish_generated_save(session, checkpoint):
    """Persist the actual save alias transition; validity is never synthesized."""
    from .atomic import sha256_file

    grant = _grant(session)
    result = checkpoint.get("result") or {}
    _require(
        checkpoint.get("valid") is True
        and result.get("request_id")
        and result.get("api_outcome") == "success"
        and result.get("postcondition_state") == "passed"
        and result.get("effect_state") == "applied"
        and checkpoint.get("sha256")
        and sha256_file(Path(checkpoint["path"])) == checkpoint["sha256"],
        "GENERATED_INITIAL_SAVE_UNCONFIRMED",
    )
    current = {"document_id": session.document_id, "generation": session.document_generation}
    with session.bridge.database.transaction() as db:
        row = db.execute(
            "SELECT * FROM generated_initial_saves WHERE job_id=?", (grant["job_id"],)
        ).fetchone()
        _require(
            row is not None
            and row["state"] == "entering"
            and row["grant_sha256"] == digest(grant)
            and row["path"] == checkpoint["path"],
            "GENERATED_INITIAL_SAVE_INTENT_CHANGED",
        )
        previous = loads(bytes(row["before_document_json"]))
        _require(
            current["document_id"] == previous["document_id"]
            and current["generation"] == previous["generation"] + 1,
            "GENERATED_SAVE_ALIAS_TRANSITION_UNVERIFIED",
        )
        value = {
            "grant_sha256": digest(grant),
            "initial_observation_sha256": grant["generated_candidate"]["observation_sha256"],
            "current_document": current,
            "checkpoint": checkpoint,
            "request_id": result["request_id"],
        }
        db.execute(
            "UPDATE generated_initial_saves SET state='verified',result_json=? WHERE "
            "job_id=? AND state='entering'",
            (canonical_bytes(value), grant["job_id"]),
        )
    return value


def validate_generated_transition(session, initial_observation_sha256):
    grant = _grant(session)
    _tables(session.bridge.database)
    with session.bridge.database.connection() as db:
        row = db.execute(
            "SELECT * FROM generated_initial_saves WHERE job_id=? AND state='verified'",
            (grant["job_id"],),
        ).fetchone()
    _require(
        row is not None and row["grant_sha256"] == digest(grant),
        "GENERATED_SAVE_TRANSITION_UNAVAILABLE",
    )
    value = loads(bytes(row["result_json"]))
    _require(
        value["initial_observation_sha256"] == initial_observation_sha256,
        "GENERATED_SAVE_TRANSITION_CHANGED",
    )
    if value["current_document"] != {
        "document_id": session.document_id,
        "generation": session.document_generation,
    }:
        with session.bridge.database.connection() as db:
            parent = db.execute(
                "SELECT record_json FROM native_garment_parents WHERE job_id=?", (grant["job_id"],)
            ).fetchone()
        _require(parent is not None, "GENERATED_IMPORT_PARENT_RECORD_REQUIRED")
        from .generated_feature_import import validate_import_chain

        return validate_import_chain(session, value, loads(bytes(parent["record_json"])))
    return value
