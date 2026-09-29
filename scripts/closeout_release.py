"""Local delivery is recorded here; an externally connected supervisor owns remote publication.

Without an injected controller the release action records a local delivery: the
submission bytes, the evidence root and the readiness the local package report
actually computed. Local delivery is never remote publication or production
cutover authority. When an embedding supervisor does inject a controller and its
independent trust authorizer, the external dispatch path below still applies;
neither is loaded from CLI arguments, environment variables, a repo module name,
or submitted JSON. That interface is not a same-account security boundary. See
AUTONOMOUS_EXECUTION_AUTHORITY.md for the host's obligations.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from threading import Lock
from typing import Protocol
from uuid import uuid4

from marvd_mcp.atomic import atomic_write_json
from marvd_mcp.lock import InterProcessLock
from scripts.closeout_common import write

# Explicit in-process exclusion complements the platform file locks. These
# independent locks cover only local intent/receipt IO, never controller calls.
_INTENT_THREAD_LOCK = Lock()
_RECEIPT_THREAD_LOCK = Lock()


@dataclass(frozen=True)
class ReleaseRequest:
    protocol: str
    request_id: str
    contract_id: str
    submission: str
    submission_sha256: str
    evidence_root: str


class ReleaseController(Protocol):
    def dispatch_release(self, request: ReleaseRequest) -> str:
        """Submit exact bytes to the protected verifier; return a tracking ID only."""
        ...

    def observe_release(self, request: ReleaseRequest) -> str | None:
        """Observe the same original ID; None is not permission to dispatch a replacement."""
        ...


def _strict_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("DUPLICATE_SUBMISSION_KEY:" + key)
        result[key] = value
    return result


def _invalid_constant(value):
    raise ValueError("NONFINITE_SUBMISSION_VALUE:" + value)


def _record_observation(output_root: Path, request_id: str, result: dict, name: str) -> Path:
    """Append one immutable observation and refresh the latest projection only."""
    path = output_root / (name + "-" + request_id + ".json")
    history = output_root / 'release-observations' / request_id
    receipt_lock = InterProcessLock(
        hashlib.sha256(request_id.encode('utf-8')).hexdigest(),
        directory=output_root / 'release-observations' / 'locks',
    )
    with _RECEIPT_THREAD_LOCK, receipt_lock:
        if path.exists():
            previous_raw = path.read_bytes()
            previous = json.loads(previous_raw)
            previous_digest = hashlib.sha256(previous_raw).hexdigest()
            archived = history / ('prior-' + previous_digest + '.json')
            if not archived.exists():
                write(archived, previous)
        event = history / (str(uuid4()) + '.json')
        write(event, result)
        atomic_write_json(path, {**result, 'observation_receipt': str(event)})
    return path


def _validate_submission(args):
    """Shared byte-level admission; a submitted JSON never approves itself."""
    submission = Path(args.submission).resolve(strict=True)
    evidence_root = Path(args.evidence_root).resolve(strict=True)
    if not submission.is_file() or not evidence_root.is_dir():
        raise ValueError("RELEASE_INPUT_PATH_INVALID")
    with submission.open("rb") as stream:
        raw = stream.read(32 * 1024 * 1024 + 1)
    if len(raw) > 32 * 1024 * 1024:
        raise ValueError("SUBMISSION_TOO_LARGE")
    submitted = json.loads(raw, object_pairs_hook=_strict_pairs, parse_constant=_invalid_constant)
    if type(submitted) is not dict:
        raise ValueError("SUBMISSION_OBJECT_REQUIRED")
    if {"product_ready", "goal_complete", "approval"} & submitted.keys():
        raise ValueError("SELF_APPROVAL_FIELDS_FORBIDDEN")
    return submission, evidence_root, hashlib.sha256(raw).hexdigest()


def _bind_local_package(root, report, submission):
    """Tie the report to this candidate, the submission, the evidence bytes and its own gate.

    R05 counter-examples: a submission for candidate A with a report for B, a different evidence
    index, changed artifact bytes, or READY set by hand without the cases that derive it.
    """
    import copy

    reasons, observed = [], {}
    root = Path(root)
    ref = report.get("evidence_index") or {}
    index_path = root / "EVIDENCE_INDEX.json"
    if not index_path.is_file():
        return {"reasons": ["EVIDENCE_INDEX_MISSING"], "observed": observed}
    index_raw = index_path.read_bytes()
    if ref.get("sha256") != hashlib.sha256(index_raw).hexdigest():
        reasons.append("EVIDENCE_INDEX_NOT_THE_REPORTED_ONE")
    index = json.loads(index_raw, object_pairs_hook=_strict_pairs, parse_constant=_invalid_constant)
    runtime = root / "RUNTIME_MANIFEST.json"
    sealed = (
        json.loads(runtime.read_text(encoding="utf-8")).get("candidate_id")
        if runtime.is_file()
        else "unsealed"
    )
    observed.update(index_candidate=index.get("candidate_id"), sealed_candidate=sealed)
    if index.get("candidate_id") != sealed:
        reasons.append("REPORT_CANDIDATE_NOT_THIS_OUTPUT_ROOT")
    submitted = json.loads(
        Path(submission).read_bytes(),
        object_pairs_hook=_strict_pairs,
        parse_constant=_invalid_constant,
    )
    observed["submission_candidate"] = submitted.get("candidate_id")
    if submitted.get("candidate_id") != index.get("candidate_id"):
        reasons.append("SUBMISSION_CANDIDATE_MISMATCH")
    try:
        from marvd_mcp.qualification.evidence_export import verify_index

        verify_index(root / "portable-evidence", index)
    except (ValueError, OSError, KeyError) as error:
        reasons.append("EVIDENCE_BYTES_CHANGED:" + str(error)[:120])
    try:
        from scripts.closeout_package import checkpoint_gate

        derived = copy.deepcopy(report)
        checkpoint_gate(derived)
        observed["derived_product_ready"] = derived.get("product_ready")
        if derived.get("product_ready") is not report.get("product_ready"):
            reasons.append("READY_NOT_DERIVED_FROM_REPORTED_CASES")
    except (ValueError, KeyError, TypeError) as error:
        reasons.append("READY_DERIVATION_FAILED:" + str(error)[:120])
    return {"reasons": reasons, "observed": observed}


def release_local(args):
    """Record a local delivery without an external supervisor.

    The delivered submission bytes and evidence root are bound as received. Product
    readiness is copied from the package report this run root actually computed, so a
    hand-written TRUE cannot create READY. exit 0 means a ready local package was
    delivered; exit 2 means the delivery was recorded while readiness is still
    false; exit 4 means the delivery input was invalid.
    """
    request_id = str(uuid4())
    result = {
        "schema_version": 1,
        "request_id": request_id,
        "artifact_kind": "local_delivery",
        "goal_status": "ACTIVE",
        "product_ready": False,
        "remote_publish_authorized": False,
        "execution_status": "LOCAL_DELIVERY_RECORDED_NOT_READY",
    }
    try:
        submission, evidence_root, submission_sha256 = _validate_submission(args)
        result["delivery"] = {
            "submission": str(submission),
            "submission_sha256": submission_sha256,
            "evidence_root": str(evidence_root),
        }
        report_path = args.output_root / "FINAL_REPORT.json"
        local_ready, gate_reasons = False, ["LOCAL_PACKAGE_REPORT_MISSING"]
        result["local_package_report"] = None
        if report_path.is_file():
            raw_report = report_path.read_bytes()
            report = json.loads(
                raw_report, object_pairs_hook=_strict_pairs, parse_constant=_invalid_constant
            )
            if type(report) is not dict:
                raise ValueError("LOCAL_PACKAGE_REPORT_INVALID")
            gate = report.get("gate") or {}
            gate_reasons = [str(reason) for reason in (gate.get("reasons") or [])]
            local_ready = (
                report.get("product_ready") is True
                and report.get("axes", {}).get("product_ready") is True
                and gate.get("product_ready") is True
            )
            binding = _bind_local_package(args.output_root, report, submission)
            result["package_binding"] = binding
            if binding["reasons"]:
                gate_reasons = [*gate_reasons, *binding["reasons"]]
                local_ready = False
            result["local_package_report"] = {
                "path": str(report_path),
                "sha256": hashlib.sha256(raw_report).hexdigest(),
                "artifact_kind": report.get("artifact_kind"),
                "gate_reasons": gate_reasons,
            }
        result["gate_reasons"] = gate_reasons
        result["product_ready"] = local_ready
        if local_ready:
            result["execution_status"] = "LOCAL_DELIVERY_RECORDED_READY"
            code = 0
        else:
            code = 2
    except Exception as exc:
        result.update(
            error=str(exc),
            error_type=type(exc).__name__,
            execution_status="LOCAL_DELIVERY_INPUT_INVALID",
        )
        code = 4
    path = _record_observation(args.output_root, request_id, result, "release-local")
    print(json.dumps({**result, "receipt": str(path)}, ensure_ascii=False))
    return code


def release(
    args,
    *,
    controller: ReleaseController | None = None,
    authorize_controller: Callable[[ReleaseController, ReleaseRequest], bool] | None = None,
):
    """Dispatch once after host authorization; never interpret an ACK as approval.

    authorize_controller must be supplied by the external supervisor's protected
    bootstrap and authenticate/approve this controller for this exact request.
    Only literal True allows dispatch. No local flag or approval JSON substitutes
    for it. The controller must recheck the submitted hash before verification.
    """
    request_id = str(uuid4())  # Correlation only, never an approval nonce.
    result = {
        "schema_version": 1,
        "request_id": request_id,
        "goal_status": "ACTIVE",
        "product_ready": False,
        "execution_status": "WAIT_EXTERNAL",
    }

    def finish(reason, code=3):
        result["reason"] = reason
        # Every observation is immutable, including the first uncertain dispatch.
        # The stable path is only a latest-observation projection, never authority.
        # This request lock is independent of intent creation, including failures
        # before an intent exists. Archive, event and projection are one section.
        path = _record_observation(args.output_root, request_id, result, "release-dispatch")
        print(json.dumps({**result, "receipt": str(path)}, ensure_ascii=False))
        return code

    if controller is None:
        return finish("EXTERNAL_CONTROLLER_NOT_CONNECTED")
    if not callable(authorize_controller) or not callable(
        getattr(controller, "dispatch_release", None)
    ):
        return finish("EXTERNAL_CONTROLLER_UNTRUSTED_OR_UNAPPROVED")
    try:
        submission, evidence_root, submission_sha256 = _validate_submission(args)
        request = ReleaseRequest(
            protocol="marvd-full-completion-release/v1",
            request_id=request_id,
            contract_id="MD-MCP-FULL-COMPLETION-20260927-r2",
            submission=str(submission),
            submission_sha256=submission_sha256,
            evidence_root=str(evidence_root),
        )
        identity = hashlib.sha256(
            json.dumps(
                {
                    'contract_id': request.contract_id,
                    'submission_sha256': request.submission_sha256,
                    'evidence_root': request.evidence_root,
                },
                sort_keys=True,
            ).encode()
        ).hexdigest()
        intent_path = args.output_root / 'release-intents' / (identity + '.json')
        intent_lock = InterProcessLock(identity, directory=intent_path.parent / 'locks')

        def read_original_intent():
            intent = json.loads(
                intent_path.read_text(encoding='utf-8'),
                object_pairs_hook=_strict_pairs,
                parse_constant=_invalid_constant,
            )
            if (
                type(intent) is not dict
                or intent.get('state') != 'dispatch_may_begin'
                or intent.get('product_ready') is not False
            ):
                raise ValueError('RELEASE_INTENT_INVALID')
            original_request = ReleaseRequest(**intent['request'])
            if (
                original_request.submission_sha256 != request.submission_sha256
                or original_request.evidence_root != request.evidence_root
                or original_request.contract_id != request.contract_id
                or original_request.protocol != request.protocol
                or type(original_request.request_id) is not str
                or not original_request.request_id
            ):
                raise ValueError('RELEASE_INTENT_SCOPE_CHANGED')
            return original_request

        # Readers share the creation lock so they cannot observe an in-progress
        # write. A crash leaves the file in place; malformed bytes fail closed.
        original_intent = None
        with _INTENT_THREAD_LOCK, intent_lock:
            if intent_path.exists():
                original_intent = read_original_intent()
        if original_intent is not None:
            request = original_intent
            request_id = request.request_id
            result['request_id'] = request_id
        result["request"] = asdict(request)
        if authorize_controller(controller, request) is not True:
            return finish("EXTERNAL_CONTROLLER_UNTRUSTED_OR_UNAPPROVED")
    except PermissionError as exc:
        result["error"] = str(exc)
        return finish("EXTERNAL_CONTROLLER_UNTRUSTED_OR_UNAPPROVED")
    except Exception as exc:
        result.update(
            error=str(exc), error_type=type(exc).__name__, execution_status="HOLD_UNCERTAIN"
        )
        return finish("RELEASE_INPUT_OR_AUTHORIZATION_FAILED", 4)

    # An exception after dispatch begins may mean the external request was accepted.
    # Preserve its identity and never retry automatically or report success.
    try:
        if original_intent is None:
            with _INTENT_THREAD_LOCK, intent_lock:
                # Authorization may have overlapped another caller's creation.
                # Never replace that caller's intent, even if it has not dispatched.
                if intent_path.exists():
                    original_intent = read_original_intent()
                else:
                    with intent_path.open('xb') as stream:
                        stream.write(
                            json.dumps(
                                {
                                    'request': asdict(request),
                                    'state': 'dispatch_may_begin',
                                    'product_ready': False,
                                },
                                ensure_ascii=False,
                                allow_nan=False,
                            ).encode('utf-8')
                        )
                        stream.flush()
                        os.fsync(stream.fileno())
            if original_intent is not None:
                request = original_intent
                request_id = request.request_id
                result['request_id'] = request_id
                result['request'] = asdict(request)
                # Approval for the losing proposal does not authorize the original.
                if authorize_controller(controller, request) is not True:
                    return finish('EXTERNAL_CONTROLLER_UNTRUSTED_OR_UNAPPROVED')
        if original_intent is not None:
            observer = getattr(controller, 'observe_release', None)
            if not callable(observer):
                return finish('ORIGINAL_RELEASE_OBSERVATION_INTERFACE_REQUIRED')
            tracking_id = observer(request)
            if tracking_id is None:
                return finish('ORIGINAL_RELEASE_OUTCOME_UNCONFIRMED_NO_REDISPATCH')
        else:
            tracking_id = controller.dispatch_release(request)
        if type(tracking_id) is not str or not tracking_id.strip() or len(tracking_id) > 1024:
            raise ValueError("CONTROLLER_TRACKING_ID_REQUIRED_NOT_APPROVAL_JSON")
        result["controller_tracking_id"] = tracking_id
    except Exception as exc:
        result.update(
            error=str(exc), error_type=type(exc).__name__, execution_status="HOLD_UNCERTAIN"
        )
        return finish("EXTERNAL_DISPATCH_UNCERTAIN_DO_NOT_RESUBMIT", 4)
    return finish("DISPATCHED_AWAIT_EXTERNAL_GUARD_AND_NONCE_CONSUMPTION")
