"""Actual reference import and reviewed calibration source staging.

No MD call or installation occurs on import. Public request JSON is never a
runtime calibration registry. Candidate observations become an installed source
package only after the existing exact-plan confirmation authority reviews the
original native/UI evidence and the generated package bytes.
"""

from __future__ import annotations

import hashlib
from copy import deepcopy
from pathlib import Path

from marvd_mcp.calibration_completion import (
    complete_calibration,
    reference_import_operation,
)
from marvd_mcp.shared.codec import canonical_bytes, digest, loads


def _require(value, reason):
    if not value:
        raise ValueError(reason)


def submit_reference_import_job(
    engine,
    *,
    runtime_manifest,
    reference_path,
    intent_id,
    pid,
    expected_scope,
    approved_import_job_native_limit,
    manifest_request_id=None,
    options_request_id=None,
    confirmation_token=None,
    timeout=120.0,
):
    """Normal owned authoring job; the caller persists intent/plan before entry.

    Call only for the already approved disposable startup document. All discovery
    and pending jobs are resolved before this stage. Reusing the stable intent
    observes the existing broker job rather than importing again.
    """
    from marvd_mcp.shared.native_call_budget import ARGUMENT, CONTRACT

    _require(
        type(approved_import_job_native_limit) is int and approved_import_job_native_limit > 0,
        "FINITE_IMPORT_JOB_BUDGET_REQUIRED",
    )
    draft = reference_import_operation(
        runtime_manifest,
        reference_path,
        runtime_root=engine.context.state_root
        if options_request_id or manifest_request_id
        else None,
        expected_scope=expected_scope,
        manifest_request_id=manifest_request_id,
        options_request_id=options_request_id,
    )
    plan = {
        "stage_ids": ["reference_import"],
        "operations": [
            {**draft["operation"], "kwargs": {ARGUMENT: approved_import_job_native_limit}}
        ],
        "expected_document_scope": expected_scope,
        "native_call_budget": {
            "contract": CONTRACT,
            "limit": approved_import_job_native_limit,
            "scope": "authoring_job_native_calls",
            "prepare_discovery_included": False,
        },
    }
    return engine.authoring_submission(
        plan,
        capability=engine.registry.get("api.import_api.ImportOBJW"),
        intent_id=intent_id,
        pid=pid,
        confirmation_token=confirmation_token,
        timeout=timeout,
        checkpoint=False,
        as_job=True,
    )


def observe_reference_import_job(engine, *, intent_id, expected_operation):
    """Read original generic-import settlement, not export-only authority.

    Does not renew approval, call MD, retry, or infer success from job existence.
    The exact original journal must contain one settled matching import.
    """
    from marvd_mcp.broker.authoring import authenticated_settlement
    from marvd_mcp.calibration import _runtime
    from marvd_mcp.security import verify_mapping
    from marvd_mcp.shared.native_call_budget import ARGUMENT

    root, secret, _, store = _runtime(engine)
    job = store.find_intent(intent_id)
    if job is None:
        return {"state": "not_submitted", "native_call_performed": False}
    if job["state"] != "completed":
        return {
            "state": "observe_only",
            "job_id": job["job_id"],
            "job_state": job["state"],
            "native_call_performed": False,
        }
    plan = job["request"]["plan"]
    with store.connect() as connection:
        rows = connection.execute(
            "SELECT d.envelope_json,d.receipt_json,d.settlement_json,d.state,"
            "a.context_json FROM authoring_dispatches d "
            "JOIN authoring_attempts a ON a.id=d.attempt_id WHERE a.parent_job_id=?",
            (job["job_id"],),
        ).fetchall()
    matches = []
    for row in rows:
        envelope = loads(row["envelope_json"])
        operation = envelope["operation"]
        # The signed execution carries the remaining allowance from admission;
        # authenticated_settlement below rederives and verifies its exact value.
        native_kwargs = {k: v for k, v in operation["kwargs"].items() if k != ARGUMENT}
        if {**operation, "kwargs": native_kwargs} != expected_operation:
            continue
        _require(
            row["state"] == "settled" and row["receipt_json"] and row["settlement_json"],
            "REFERENCE_IMPORT_SETTLEMENT_MISSING",
        )
        receipt, context = loads(row["receipt_json"]), loads(row["context_json"])
        _require(verify_mapping(envelope, secret), "REFERENCE_IMPORT_REQUEST_SIGNATURE_INVALID")
        settlement = authenticated_settlement(envelope, receipt, context, secret=secret, plan=plan)
        _require(
            settlement == loads(row["settlement_json"])
            and settlement["status"] == "ok"
            and settlement["native_started"] is True
            and settlement["effect_state"] != "unknown"
            and receipt.get("result") is True,
            "REFERENCE_IMPORT_NOT_CONFIRMED",
        )
        matches.append(
            {
                "request_id": envelope["request_id"],
                "operation": expected_operation,
                "source_receipts": [
                    {
                        "request_id": envelope["request_id"],
                        "request_sha256": digest(envelope),
                        "receipt_sha256": digest(receipt),
                        "plan_sha256": digest(plan),
                        "settlement_sha256": digest(settlement),
                    }
                ],
                "original_instance": envelope["target_instance"],
                "runtime_root": str(root),
            }
        )
    _require(len(matches) == 1, "REFERENCE_IMPORT_ORIGINAL_MISSING_OR_AMBIGUOUS")
    return {
        "state": "reference_import_settled",
        "intent_id": intent_id,
        **matches[0],
        "physical_calibration_verified": False,
        "native_call_performed": False,
        "next_step": "observe_post_import_scope_then_install_new_calibration_host",
    }


def capture_bound_ui_readings(engine, ui, selectors, *, label, expected_instance):
    """Existing signed context reads surround existing UIA/screenshot capture.

    No selector is supplied by a guessed build table. Obtain the actual controls
    through UIAutomation.catalog first. The source context reads and every UI
    file remain reviewable originals; capture itself does not qualify anything.
    """
    from marvd_mcp.calibration_completion import capture_ui_readings
    from marvd_mcp.models import Risk
    from marvd_mcp.shared.calibration_scope import document_scope

    def context():
        answer = engine.workflow("authoring_context", pid=ui.pid, risk=Risk.READ_ONLY, timeout=30)
        _require(
            answer.get("authenticated_response") is True
            and answer.get("status") == "ok"
            and answer.get("target_instance") == expected_instance,
            "UI_CAPTURE_NATIVE_PROCESS_CONTEXT_UNAVAILABLE",
        )
        return answer, document_scope(answer["result"])

    before, before_scope = context()
    capture = capture_ui_readings(ui, selectors, label=label)
    after, after_scope = context()
    _require(before_scope == after_scope, "UI_CAPTURE_DOCUMENT_CHANGED")
    return {
        "capture": capture,
        "document_scope": before_scope,
        "source_receipts": [
            {"request_id": row["request_id"], "receipt_sha256": digest(row)}
            for row in (before, after)
        ],
        "physical_calibration_verified": False,
    }


def _image_sources(value):
    """Enumerate the exact captured files recursively; never trust a path label."""
    found = {}

    def visit(item):
        if type(item) is dict:
            if item.get("type") == "screenshot" and "path" in item and "sha256" in item:
                path = Path(item["path"]).resolve(strict=True)
                actual = hashlib.sha256(path.read_bytes()).hexdigest()
                _require(actual == item["sha256"], "INDEPENDENT_UI_IMAGE_CHANGED")
                found[str(path)] = actual
            for child in item.values():
                visit(child)
        elif type(item) in (list, tuple):
            for child in item:
                visit(child)

    visit(value)
    _require(found, "ACTUAL_INDEPENDENT_UI_IMAGES_REQUIRED")
    return found


def prepare_calibration_bundle(
    engine,
    *,
    completion_arguments,
    import_intent_id,
    import_operation,
    extra_record_candidates=(),
    source_files,
    bundle_directory,
    source_tables=None,
):
    """Recompute from originals and prepare exact immutable files for review.

    completion_arguments are exactly the kwargs of existing complete_calibration.
    extra_record_candidates come from semantic/PD/cloth experiments, never from
    2D-unit inference. This stage has no registry writes and sets no proof flags.
    """
    from marvd_mcp.atomic import atomic_write_json

    imported = observe_reference_import_job(
        engine, intent_id=import_intent_id, expected_operation=import_operation
    )
    _require(imported["state"] == "reference_import_settled", "REFERENCE_IMPORT_REQUIRED")
    candidate = complete_calibration(engine, **completion_arguments)
    tables = deepcopy(source_tables or {})
    _require(
        set(tables)
        <= {
            "LANDMARK_TEMPLATES",
            "ARRANGEMENT_PROJECTION",
            "PHASE_DESCRIPTORS",
            "AVATAR_PROFILES",
            "SIMULATION",
            "CAPABILITY_RECORDS",
        },
        "UNREVIEWED_SOURCE_TABLE_NAME",
    )
    independent = completion_arguments["independent"]
    images = _image_sources(independent)
    source_hashes = {
        str(Path(path).resolve(strict=True)): hashlib.sha256(Path(path).read_bytes()).hexdigest()
        for path in source_files
    }
    _require(source_hashes, "EXACT_INSTALLED_SOURCE_FILES_REQUIRED")
    value = {
        "contract": "calibration_installation_review_v1",
        "candidate": candidate,
        "extra_record_candidates": deepcopy(list(extra_record_candidates)),
        "source_tables": tables,
        "import": imported,
        "independent": deepcopy(independent),
        "ui_images": images,
        "completion_arguments": deepcopy(completion_arguments),
        "source_hashes": source_hashes,
        "physical_review_complete": False,
        "source_package_installed": False,
    }
    path = Path(bundle_directory).resolve()
    path.mkdir(parents=True, exist_ok=False)
    atomic_write_json(path / "review.json", value)
    return {
        "state": "review_ready",
        "review_path": str(path / "review.json"),
        "review_sha256": digest(value),
        "candidate": candidate,
        "registry_write_performed": False,
        "native_call_performed": False,
    }


def _installation_payload(review, *, accepted_evidence_id):
    """Only invoked after existing exact-plan review authorization succeeds.

    Produces static Python source data, not a runtime JSON admission endpoint.
    Physical flags express this explicit original-evidence review and may not
    be set by numeric completion or candidate callers.
    """
    candidate = deepcopy(review["candidate"])

    # The signed originals, screenshots and project paths are held in the
    # installation review. Ship content addresses so the bundle is portable.
    def receipt_references(rows):
        return [
            {
                "reviewed_source_sha256": digest(row),
                **{
                    key: row[key]
                    for key in ("request_id", "request_sha256", "receipt_sha256", "capture_sha256")
                    if key in row
                },
            }
            for row in rows
        ]

    configs = candidate["measurement_config_candidates"]
    coordinate_id = accepted_evidence_id + ":coordinates"
    for config in configs.values():
        config["profile"]["coordinates"]["evidence_id"] = coordinate_id
        config["binding"]["coordinate_evidence_id"] = coordinate_id
    profile_hashes = {role: digest(config) for role, config in configs.items()}
    records = []
    for record in [*candidate["record_fields_candidates"], *review["extra_record_candidates"]]:
        fields = deepcopy(record)
        calibration = loads(fields["calibration_json"])
        calibration.pop("candidate_only", None)
        fields["evidence_id"] = accepted_evidence_id + ":" + fields["feature"]
        for key in ("validation_receipts", "transform_validation_receipts"):
            if key in calibration:
                calibration[key] = receipt_references(calibration[key])
        if fields["feature"] == "uv_native_mapping":
            rule = calibration["linear_rule"]
            rule["measurement_profiles"] = profile_hashes
            rule["validation_receipts"] = receipt_references(rule["validation_receipts"])
        fields["calibration_json"] = canonical_bytes(calibration).decode()
        fields["signatures"] = [
            [module, name, list(overloads)] for module, name, overloads in fields["signatures"]
        ]
        records.append(fields)
    coordinates = deepcopy(candidate["coordinate_source_candidate"])
    coordinates["validation_receipts"] = receipt_references(coordinates["validation_receipts"])
    coordinates.update(
        evidence_id=coordinate_id, physical_units_verified=True, axis_basis_verified=True
    )
    return {
        "records": records,
        "coordinates": coordinates,
        "measurement_configs": configs,
        "source_tables": deepcopy(review["source_tables"]),
        "source_evidence": {
            "review_sha256": digest(review),
            "import_receipt_sha256": digest(review["import"]),
            "ui_image_hashes": sorted(review["ui_images"].values()),
            "implementation_hashes": sorted(review["source_hashes"].values()),
            "native_sources": {
                **candidate["source_evidence"],
                "source_receipts": receipt_references(
                    candidate["source_evidence"]["source_receipts"]
                ),
            },
        },
    }


def install_reviewed_calibration_bundle(
    engine,
    *,
    review_path,
    expected_review_sha256,
    install_intent_id,
    installation_scope,
    server_staging_directory,
    native_staging_directory,
    confirmation_token=None,
):
    """Stage the approved static module for existing paired-source installer.

    This does NOT rewrite build_qualification.py or load code in a running MD.
    The accompanying patch recipe wires the module into existing registry/bundle
    pairing and production_route. Existing installer activation remains explicit.
    No arbitrary true flag replaces the existing signed confirmation authority.
    """
    from marvd_mcp.models import Capability, Risk, Route
    from marvd_mcp.security import authorize_intent

    review = loads(Path(review_path).read_bytes())
    _require(digest(review) == expected_review_sha256, "INSTALL_REVIEW_CHANGED")
    _require(
        _image_sources(review["independent"]) == review["ui_images"], "INSTALL_UI_SOURCE_CHANGED"
    )
    for path, expected in review["source_hashes"].items():
        _require(
            hashlib.sha256(Path(path).read_bytes()).hexdigest() == expected,
            "INSTALL_IMPLEMENTATION_SOURCE_CHANGED",
        )
    imported = observe_reference_import_job(
        engine,
        intent_id=review["import"]["intent_id"],
        expected_operation=review["import"]["operation"],
    )
    # The persisted locator must be present; do not recover an ID from a filename.
    _require(
        imported["state"] == "reference_import_settled" and imported == review["import"],
        "INSTALL_IMPORT_ORIGINAL_CHANGED",
    )
    candidate = complete_calibration(engine, **review["completion_arguments"])
    _require(
        canonical_bytes(candidate) == canonical_bytes(review["candidate"]),
        "INSTALL_NUMERIC_ORIGINALS_CHANGED",
    )
    plan = {
        "contract": "install_reviewed_calibration_source_v1",
        "review_sha256": expected_review_sha256,
        "server_staging_directory": str(Path(server_staging_directory).resolve()),
        "native_staging_directory": str(Path(native_staging_directory).resolve()),
        "source_hashes": review["source_hashes"],
        "ui_images": review["ui_images"],
        "features": [
            r["feature"]
            for r in [*candidate["record_fields_candidates"], *review["extra_record_candidates"]]
        ],
    }
    approval = authorize_intent(
        intent_id=install_intent_id,
        plan=plan,
        capability=Capability(
            id="internal.calibration.install_reviewed_source",
            title="Install reviewed physical calibration source",
            domain="settings",
            route=Route.WORKFLOW,
            risk=Risk.EXTERNAL,
        ),
        scope=installation_scope,
        confirmations=engine.confirmations,
        confirmation_token=confirmation_token,
        local_edits_allowed=False,
    )
    if approval.get("status") == "input_required":
        return {
            **approval,
            "state": "installation_review_required",
            "plan": plan,
            "registry_write_performed": False,
            "native_call_performed": False,
        }
    evidence_id = "measured:" + expected_review_sha256
    payload = _installation_payload(review, accepted_evidence_id=evidence_id)
    bundle_id = digest(payload)
    loader = Path(__file__).parent / "shared" / "installed_physical_calibration.py"
    source = loader.read_bytes()
    data = canonical_bytes(payload)
    paths = []
    data_paths = []
    for directory in (server_staging_directory, native_staging_directory):
        directory = Path(directory).resolve()
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / loader.name
        data_path = path.with_suffix(".json")
        with path.open("xb") as stream:
            stream.write(source)
        with data_path.open("xb") as stream:
            stream.write(data)
        paths.append(str(path))
        data_paths.append(str(data_path))
    return {
        "state": "paired_source_staged",
        "paths": paths,
        "bundle_id": bundle_id,
        "data_paths": data_paths,
        "data_sha256": hashlib.sha256(data).hexdigest(),
        "source_sha256": hashlib.sha256(source).hexdigest(),
        "approval": approval,
        "runtime_registration_performed": False,
        "native_call_performed": False,
        "next_step": "existing_pair_checked_installer_then_source_activation",
    }
