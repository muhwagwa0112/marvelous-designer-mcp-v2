"""Read-only authentication of ordinary authoring export observations.

Ordinary envelopes are not queue-v3/v4 commands.  The broker journal, signed
approval, admitted operation and original signed response are checked together.
No method in this module publishes, retries, acquires a writer or adopts files
whose digest was not observed by the returning native export.
"""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from uuid import UUID

from .artifacts.paths import InspectionLimits, checked_path, file_record
from .presets.export_profiles import ExportError
from .security import verify_mapping
from .shared.api_returns import exact_primary_path_returned
from .shared.authoring_refs import resolve_operation, validate_plan_refs
from .shared.authoring_scope import GRANT_FIELDS, authority_root, validate_legacy_request
from .shared.codec import digest, loads

DEFAULT_INSPECTION_LIMITS = InspectionLimits()


def _require(condition, reason):
    if not condition:
        raise ExportError(reason)


class OrdinaryArtifactAuthority:
    """An observation port for the registered ordinary broker and native host."""

    def __init__(self, store, runtime_root, *, limits=DEFAULT_INSPECTION_LIMITS):
        from .broker.authoring import _secret, _trusted_root

        self.root = _trusted_root(runtime_root)
        _require(
            Path(store.root).resolve() == authority_root().resolve(),
            "ORDINARY_ARTIFACT_BROKER_NOT_REGISTERED",
        )
        self.store, self.secret, self.limits = store, _secret(self.root), limits

    def _read(self, path):
        path = checked_path(path, (self.root,))
        with path.open("rb") as stream:
            raw = stream.read(4 * 1024 * 1024 + 1)
        _require(len(raw) <= 4 * 1024 * 1024, "ORDINARY_ARTIFACT_RECEIPT_LIMIT")
        return loads(raw)

    def authenticate(self, request_id, *, expected_operation, expected_scope):
        from .broker.authoring import AUTHORING_KINDS, _position, authenticated_settlement

        _require(
            type(request_id) is str and str(UUID(request_id)) == request_id,
            "ORDINARY_ARTIFACT_REQUEST_ID_INVALID",
        )
        with self.store.connect() as db:
            row = db.execute(
                "SELECT * FROM authoring_dispatches WHERE request_id=?", (request_id,)
            ).fetchone()
            _require(row is not None, "ORDINARY_ARTIFACT_DISPATCH_NOT_FOUND")
            dispatch = self.store._dispatch_dict(row)
            attempt = self.store.inspect_attempt(dispatch["attempt_id"])
            parent = self.store.status(attempt["parent_job_id"])
            grant_row = db.execute(
                "SELECT * FROM authoring_sessions WHERE grant_id=?",
                (parent["request"]["grant_id"],),
            ).fetchone()
        _require(grant_row is not None, "ORDINARY_ARTIFACT_GRANT_MISSING")
        grant, approval = (
            json.loads(grant_row["grant_json"]),
            json.loads(grant_row["approval_json"]),
        )
        request, plan = parent["request"], parent["request"]["plan"]
        envelope, receipt, saved = dispatch["envelope"], dispatch["receipt"], attempt["context"]
        _require(
            parent["kind"] in AUTHORING_KINDS
            and dispatch["state"] == "settled"
            and attempt["state"] in {"confirmed", "cancelled"}
            and dispatch["entered_at"] is not None
            and dispatch["publishing_at"] is not None,
            "ORDINARY_ARTIFACT_NATIVE_RETURN_UNSETTLED",
        )
        validate_legacy_request(envelope)
        _require(
            envelope.get("protocol_version") == 2
            and verify_mapping(envelope, self.secret)
            and verify_mapping(approval, self.secret)
            and type(receipt) is dict
            and verify_mapping(receipt, self.secret),
            "ORDINARY_ARTIFACT_SIGNATURE_REJECTED",
        )
        _require(
            set(grant) == GRANT_FIELDS
            and grant["policy_type"] == "authoring_v1"
            and grant["mutation"] is True
            and not grant_row["revoked"]
            and grant["policy_id"] == grant_row["policy_id"] == approval.get("policy_id")
            and approval.get("approval_basis")
            in {"installed_local_edit_policy", "consumed_exact_confirmation"}
            and approval == request["approval_receipt"]
            and approval.get("intent_id") == grant["intent_id"] == request["intent_id"]
            and approval.get("plan_sha256") == grant["plan_sha256"] == digest(plan)
            and grant["risk"] == approval.get("risk") == envelope["risk"]
            and grant["expires_at"] == approval.get("expires_at") > dispatch["entered_at"]
            and Path(grant["runtime_root"]).resolve()
            == Path(request["runtime_root"]).resolve()
            == self.root,
            "ORDINARY_ARTIFACT_APPROVAL_MISMATCH",
        )
        scope = {key: grant[key] for key in ("instance", "document_id", "document_epoch")}
        scope["runtime_key"] = plan.get("capability_key")
        _require(
            scope == expected_scope
            and scope["runtime_key"] == saved["capability_key"]
            and all(
                approval["scope"].get(key) == grant[key]
                for key in ("instance", "document_id", "document_epoch")
            )
            and approval["scope"].get("output_roots") == grant["allowed_output_roots"]
            and digest(grant["allowed_operations"]) == digest(plan["operations"]),
            "ORDINARY_ARTIFACT_APPROVED_SCOPE_MISMATCH",
        )
        context = envelope["authoring_context"]
        _require(
            context["parent_job_id"] == attempt["parent_job_id"]
            and context["attempt_id"] == attempt["id"]
            and context["stage_id"] == attempt["stage_id"]
            and context["intent_id"] == grant["intent_id"]
            and context["grant_id"] == grant["grant_id"] == request["grant_id"]
            and context["grant_sha256"] == digest(grant)
            and context["compiled_plan_sha256"] == saved["compiled_plan_sha256"] == digest(plan)
            and context["document_id"] == grant["document_id"]
            and context["document_epoch"] == saved["document_epoch"] == grant["document_epoch"]
            and context["owner_generation"]
            == saved["owner_generation"]
            == grant["owner_generation"]
            and context["slice_start"] == saved["slice_start"]
            and context["confirmed_prefix_sha256"] == digest(saved["confirmed_prefix"])
            and saved["document_identity"]
            == {"instance": grant["instance"], "document_id": grant["document_id"]}
            and envelope.get("target_instance") == grant["instance"]
            and envelope.get("target_pid") == grant["instance"]["pid"]
            and dispatch["request_sha256"] == digest(envelope),
            "ORDINARY_ARTIFACT_JOURNAL_SCOPE_MISMATCH",
        )
        validate_plan_refs(plan)
        index, local = _position(plan, saved["slice_start"])
        operation = resolve_operation(plan, index, saved["confirmed_prefix"])
        _require(
            local == 0 and operation == envelope["operation"] == expected_operation,
            "ORDINARY_ARTIFACT_OPERATION_OUTSIDE_APPROVAL",
        )
        original = self._read(self.root / "transport_requests" / (request_id + ".json"))
        raw = self._read(self.root / "responses" / (request_id + ".json"))
        _require(
            original == envelope and raw == receipt, "ORDINARY_ARTIFACT_ORIGINAL_RECORD_CHANGED"
        )
        projection = authenticated_settlement(
            envelope, receipt, saved, secret=self.secret, plan=plan
        )
        _require(projection == dispatch["settlement"], "ORDINARY_ARTIFACT_SETTLEMENT_CHANGED")
        _require(
            receipt.get("status") == "ok"
            and receipt.get("api_outcome") == "success"
            and receipt.get("native_started") is True
            and receipt.get("effect_state") == "applied"
            and receipt.get("postcondition_state") == "passed"
            and receipt.get("evidence_origin") == "md_native"
            and receipt.get("native_execution")
            == {
                "contract": "ordinary_direct_export_v1",
                "operation_sha256": digest(operation),
                "direct_call_entered": True,
                "returned": True,
            },
            "ORDINARY_ARTIFACT_NATIVE_ORIGIN_UNCONFIRMED",
        )
        _require(
            operation.get("kind") == "api"
            and operation.get("module") == "export_api"
            and operation.get("function")
            in {
                "ExportOBJW",
                "ExportFBXW",
                "ExportUSDW",
                "ExportAlembicW",
                "ExportZPrjW",
                "ExportZPrj",
            }
            and operation.get("capability_id") == "api.export_api." + operation["function"]
            and type(operation.get("args")) is list
            and operation["args"]
            and type(operation["args"][0]) is str
            and type(operation.get("kwargs")) is dict
            and not set(operation["kwargs"]) - {"_native_call_budget"},
            "ORDINARY_ARTIFACT_DIRECT_EXPORT_REQUIRED",
        )
        roots = tuple(Path(root).resolve() for root in grant["allowed_output_roots"])
        path = checked_path(Path(operation["args"][0]), roots)
        returned = receipt.get("result")
        returned = [returned] if type(returned) is str else returned
        _require(
            exact_primary_path_returned(str(path), returned),
            "ORDINARY_ARTIFACT_NATIVE_PATH_MISMATCH",
        )
        artifacts = receipt.get("artifacts")
        _require(
            type(artifacts) is list and 0 < len(artifacts) <= self.limits.max_files,
            "ORDINARY_ARTIFACT_SIGNED_HASH_REQUIRED",
        )
        matches = [
            item for item in artifacts if type(item) is dict and item.get("path") == str(path)
        ]
        current = file_record(path, self.limits)
        _require(
            len(matches) == 1
            and matches[0].get("sha256") == current["sha256"]
            and matches[0].get("bytes") == current["bytes"],
            "ORDINARY_ARTIFACT_HASH_CHANGED",
        )
        return {
            "protocol": "ordinary_authoring_v1",
            "scope": deepcopy(scope),
            "operation": deepcopy(operation),
            "receipt": deepcopy(receipt),
            "artifact": current,
            "source_receipts": [
                {
                    "request_id": request_id,
                    "parent_job_id": attempt["parent_job_id"],
                    "attempt_id": attempt["id"],
                    "request_sha256": digest(envelope),
                    "receipt_sha256": digest(receipt),
                    "grant_sha256": digest(grant),
                    "plan_sha256": digest(plan),
                }
            ],
        }
