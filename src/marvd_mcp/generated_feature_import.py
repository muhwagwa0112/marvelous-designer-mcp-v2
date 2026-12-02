"""exact PatternJSON replacement in an already approved owned worker.

Never used for an existing user document, CPX, arbitrary file imports or a
finalizer. The existing destructive-effect label and grant checks remain.
"""

from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from pathlib import Path

from marvd_mcp.qualified_phase_program import require
from marvd_mcp.shared.codec import canonical_bytes, digest, loads

_ACTIVE = ContextVar("generated_qualified_pattern_import", default=None)


@contextmanager
def exact_import_scope(context, plan, program, installed_record, operation):
    from marvd_mcp.artifacts.paths import InspectionLimits, checked_path, file_record
    from marvd_mcp.generated_scope import require_generated_worker
    from marvd_mcp.workorder.native_garment_policy import _validated_session_grant

    context.require(context.session)
    session = context.session
    grant = _validated_session_grant(session)
    require(
        grant is not None
        and grant.get("generated_candidate")
        and grant["plan_sha256"] == plan.plan_sha256
        and grant["job_id"] == context.stages.job_id
        and plan.spec.execution_scope.mode == "generated_candidate",
        "GENERATED_IMPORT_ACTUAL_APPROVED_PARENT_REQUIRED",
    )
    require_generated_worker(session, grant["generated_candidate"])
    require(
        operation.get("module") == "pattern_api"
        and operation.get("function") == "ImportPatternJSON"
        and operation.get("kind") == "api"
        and len(operation.get("args", [])) == 1
        and operation.get("kwargs") == {},
        "GENERATED_IMPORT_EXACT_JSON_ONLY",
    )
    calibration = installed_record["calibration"]
    require(
        calibration.get("program_sha256") == digest(program)
        and calibration.get("scene_replacement_source_receipts")
        and calibration.get("generated_document_only") is True,
        "GENERATED_IMPORT_REPLACEMENT_EXPERIMENT_REQUIRED",
    )
    path = checked_path(
        Path(operation["args"][0]),
        tuple(
            Path(p).resolve() for p in grant["generated_candidate"]["observation"]["output_roots"]
        ),
    )
    artifact = file_record(path, InspectionLimits())
    # Structural format checks here do not replace semantic readback.
    payload = loads(path.read_bytes())
    require(
        type(payload) is dict and payload.get("formatVersion") == 1,
        "GENERATED_IMPORT_JSON_FORMAT_CHANGED",
    )
    from marvd_mcp.shared.native_pattern_json import validate_native_pattern_json

    structural = validate_native_pattern_json(payload)
    require(not structural.limitations, "GENERATED_IMPORT_NATIVE_GRAMMAR_UNQUALIFIED")
    before = {
        "document_id": session.document_id,
        "generation": session.document_generation,
        "active_path": session._active_path,
    }
    active = {
        "context": context,
        "grant_sha256": digest(grant),
        "operation": deepcopy(operation),
        "artifact": artifact,
        "before": before,
        "program_sha256": digest(program),
    }
    require(_ACTIVE.get() is None, "GENERATED_IMPORT_NESTING_FORBIDDEN")
    token = _ACTIVE.set(active)
    try:
        yield active
    finally:
        _ACTIVE.reset(token)


def admit_generated_feature_import(session, operation, binding, grant):
    active = _ACTIVE.get()
    if active is None:
        return False
    from marvd_mcp.artifacts.paths import InspectionLimits, file_record

    context = active["context"]
    require(
        context.session is session
        and context.stages.session is session
        and context.stages.budget is session.current_native_budget
        and digest(grant) == active["grant_sha256"]
        and canonical_bytes(operation) == canonical_bytes(active["operation"])
        and "destructive" in binding["effects"]
        and "external" not in binding["effects"]
        and file_record(Path(operation["args"][0]), InspectionLimits()) == active["artifact"],
        "GENERATED_IMPORT_EXACT_APPROVAL_CHANGED",
    )
    context.require(session)
    return True


def finish_import(context, plan, active, result):
    """Record only a known import and actual same-path observation.

    Binding/material/UV restoration is separate and mandatory. This transition
    authorizes no quality claim, and a later mismatch discards this candidate.
    """
    from marvd_mcp.broker.documents import normalize_path
    from marvd_mcp.shared.codec import NativeCodec

    session = context.session
    decoded = NativeCodec().decode(result["result"])
    returned = decoded.get("native_return") if type(decoded) is dict else decoded
    require(
        result.get("transport_state") == "responded"
        and result.get("native_started") is True
        and result.get("api_outcome") == "success"
        and result.get("effect_state") == "applied"
        and returned is True,
        "GENERATED_IMPORT_UNSETTLED_OBSERVE_ONLY",
    )
    snapshot = session.inspect(
        stages=context.stages, stage_key=(plan.plan_id, "import_current_path", result["request_id"])
    )
    observed = snapshot.value["document_observation"]["active_path"]
    require(
        snapshot.source is session
        and type(observed) is str
        and normalize_path(observed) == normalize_path(active["before"]["active_path"])
        and session.document_id == active["before"]["document_id"]
        and session.document_generation == active["before"]["generation"],
        "GENERATED_IMPORT_OBSERVED_DOCUMENT_CHANGED",
    )
    transition = session.record_document_transition("import_confirmed", observed_path=observed)
    current = {"document_id": session.document_id, "generation": session.document_generation}
    require(
        current["document_id"] == active["before"]["document_id"]
        and current["generation"] == active["before"]["generation"] + 1,
        "GENERATED_IMPORT_TRANSITION_UNCONFIRMED",
    )
    session._native_garment_admission = (
        active["grant_sha256"],
        current["document_id"],
        current["generation"],
    )
    context.record.setdefault("generated_feature_imports", []).append(
        {
            "before": {key: active["before"][key] for key in ("document_id", "generation")},
            "after": current,
            "request_id": result["request_id"],
            "native_result_sha256": digest(result),
            "grant_sha256": active["grant_sha256"],
            "program_sha256": active["program_sha256"],
            "input_artifact": active["artifact"],
            "transition": transition,
            "rebind_state": "required",
        }
    )
    context.bindings.clear()
    context.references = {pattern.id: session.new_id() for pattern in context.compiled_recipe}


def rebind_after_import(parent, plan, context, observed_indices):
    """Use indices read from the native post-import projection, then bind geometry."""
    context.require(context.session)
    rows = context.record.get("generated_feature_imports", [])
    require(
        rows
        and rows[-1]["rebind_state"] == "required"
        and type(observed_indices) is dict
        and set(observed_indices) == {p.id for p in plan.recipe.patterns}
        and all(type(index) is int and index >= 0 for index in observed_indices.values())
        and len(set(observed_indices.values())) == len(observed_indices),
        "GENERATED_IMPORT_CURRENT_TARGET_MAPPING_REQUIRED",
    )
    context.indices = deepcopy(observed_indices)
    # bind_patterns reads every actual contour and rejects a wrong index/shape.
    parent.recipe_runner.bind_patterns(context)
    rows[-1].update(
        rebind_state="verified",
        rebound_indices=deepcopy(context.indices),
        bindings={key: binding.observation_id for key, binding in context.bindings.items()},
    )


def validate_import_chain(session, initial, record):
    from marvd_mcp.generated_observation_provider import _authenticate_request_ids

    grant = (session.bridge.job_context or {})["policy_grant"]
    current = deepcopy(initial["current_document"])
    for row in record.get("generated_feature_imports", []):
        require(
            row["before"] == current
            and row["grant_sha256"] == digest(grant)
            and row["rebind_state"] == "verified",
            "GENERATED_IMPORT_CHAIN_CHANGED",
        )
        pair = _authenticate_request_ids(session, [row["request_id"]], job_id=grant["job_id"])[
            row["request_id"]
        ]
        require(
            digest(pair["receipt"]["operation_result"]) == row["native_result_sha256"],
            "GENERATED_IMPORT_ORIGINAL_RESULT_CHANGED",
        )
        current = row["after"]
    require(
        current == {"document_id": session.document_id, "generation": session.document_generation},
        "GENERATED_IMPORT_CHAIN_CURRENT_DOCUMENT_CHANGED",
    )
    return {
        **initial,
        "current_document": current,
        "import_chain_sha256": digest(record["generated_feature_imports"]),
    }
