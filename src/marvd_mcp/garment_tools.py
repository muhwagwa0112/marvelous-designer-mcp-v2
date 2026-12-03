"""Public garment planning and admission over trusted runtime-owned adapters.

Ordinary authoring and qualified fixture sessions remain separate profiles. A plan
can be inspected and retained when the installed runtime cannot execute it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from pydantic import ValidationError

from .atomic import atomic_write_bytes
from .garment_prepare_actions import prepare_actions
from .garment_prepare_input import input_handoff, normalize_prepare_input
from .lock import InterProcessLock
from .models import Risk
from .security import load_or_create_secret, sign_mapping, verify_mapping
from .shared.codec import canonical_bytes, loads
from .shared.protocol import positive_seconds
from .workflows.garment import GarmentPlan, compile_garment_spec, run_garment_plan


@dataclass(frozen=True)
class GarmentEnvironment:
    """Returned by installed host code, never by a tool argument or deployment JSON."""

    source: object
    capabilities: dict
    avatar_observation: dict
    diagnostics: tuple[dict, ...] = ()
    authoring_admitted: bool = False
    authoring: dict | None = None


def _unavailable_environment(engine, spec, pid):
    diagnostics = []
    observed = None
    if engine.context.mode == "windows_legacy" and engine.context.bridge is None:
        try:
            response = engine.workflow(
                "authoring_context", pid=pid, risk=Risk.READ_ONLY, timeout=10, checkpoint=False
            )
            value = response.get("result") or {}
            if (
                response.get("status") == "ok"
                and response.get("authenticated_response") is True
                and value.get("mutation_ownership_contract") == "authoring_v1"
            ):
                observed = {
                    key: value.get(key)
                    for key in ("instance", "document_id", "document_epoch", "plugin_generation")
                }
            else:
                diagnostics.append(
                    {
                        "feature": "authoring.ownership",
                        "target": spec.garment_id,
                        "reason_code": "AUTHORING_OWNERSHIP_CONTRACT_UNAVAILABLE",
                    }
                )
        except (ValueError, RuntimeError, LookupError, OSError) as error:
            diagnostics.append(
                {
                    "feature": "authoring.ownership",
                    "target": spec.garment_id,
                    "reason_code": "AUTHORING_CONTEXT_OBSERVATION_UNAVAILABLE",
                    "detail": str(error)[:240],
                }
            )
    else:
        diagnostics.append(
            {
                "feature": "authoring.ownership",
                "target": spec.garment_id,
                "reason_code": "GARMENT_ORDINARY_AUTHORING_PROFILE_UNAVAILABLE",
            }
        )
    diagnostics.extend(
        [
            {
                "feature": "authoring.broker_stages",
                "target": spec.garment_id,
                "reason_code": "GARMENT_BROKER_STAGE_FACTORY_UNAVAILABLE",
            },
            {
                "feature": "authoring.preserve",
                "target": spec.garment_id,
                "reason_code": "GARMENT_SELECTIVE_PRESERVATION_ADAPTER_UNAVAILABLE",
            },
            {
                "feature": "avatar.measurements",
                "target": spec.avatar_ref,
                "reason_code": "GARMENT_AVATAR_OBSERVATION_ADAPTER_UNAVAILABLE",
            },
        ]
    )
    if any(
        name.startswith(("warp_strain", "weft_strain", "shear_deg"))
        for name in spec.quality_profile.metrics
    ):
        diagnostics.append(
            {
                "feature": "authoring.rest_capture",
                "target": spec.garment_id,
                "reason_code": "GARMENT_REST_CORRESPONDENCE_ADAPTER_UNAVAILABLE",
            }
        )
    # A runtime manifest alone cannot establish effect-verified garment adapters.
    return GarmentEnvironment(
        engine.context,
        {
            "runtime.garment_authoring": {
                "available": False,
                "runtime_mode": engine.context.mode,
                "ordinary_context": observed,
            },
        },
        {"measurements": {}, "landmarks_mm": {}},
        tuple(diagnostics),
    )


def observe_environment(engine, spec, pid=None):
    factory = engine.context.domain_factories.get("garment_authoring")
    observer = getattr(factory, "observe", None)
    if not callable(observer):
        return _unavailable_environment(engine, spec, pid), None
    environment = observer(engine, spec, pid=pid)
    if not isinstance(environment, GarmentEnvironment) or environment.source is not engine.context:
        raise ValueError("TRUSTED_GARMENT_ENVIRONMENT_REQUIRED")
    if environment.authoring_admitted and (
        engine.context.mode != "windows_legacy" or engine.context.bridge is not None
    ):
        from .native_garment import NativeGarmentAuthoringFactory

        if (
            type(factory) is not NativeGarmentAuthoringFactory
            or factory.bridge is not engine.context.bridge
            or engine.context.mode != "windows_v3"
            or factory.bridge.profile_version not in (3, 4)
        ):
            raise ValueError("GARMENT_ORDINARY_AUTHORING_PROFILE_UNAVAILABLE")
    canonical_bytes(environment.capabilities)
    canonical_bytes(environment.avatar_observation)
    if environment.authoring is not None:
        canonical_bytes(environment.authoring)
    return environment, factory


class GarmentPlanStore:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.directory = self.root / "garment-plans"

    def _path(self, plan_id):
        if type(plan_id) is not str or not re.fullmatch(r"garment-[0-9a-f]{64}", plan_id):
            raise ValueError("GARMENT_PLAN_ID_INVALID")
        return self.directory / (plan_id + ".json")

    def save(self, plan, environment, lowered=None, *, prepare_provenance=None):
        value = {
            "kind": "garment_plan",
            "version": 1,
            "state_root": str(self.root),
            "plan": plan.to_dict(),
            "spec": plan.spec.model_dump(mode="json"),
            "capabilities": environment.capabilities,
            "avatar_observation": environment.avatar_observation,
            "diagnostics": list(environment.diagnostics),
            "authoring_admitted": environment.authoring_admitted,
            "authoring": environment.authoring,
            "lowered": lowered,
            "prepare_provenance": prepare_provenance,
        }
        value["signature"] = sign_mapping(value, load_or_create_secret(self.root / "secret.bin"))
        path = self._path(plan.plan_id)
        # Atomically serialize the read-if-absent/write decision across servers.
        # Atomic replacement alone lets two preparers overwrite the same plan
        # identity with different lowered operations before either sees it.
        with InterProcessLock(plan.plan_id, directory=self.root / "locks" / "garment-plans"):
            if path.is_file():
                existing = self.load(plan.plan_id)[1]
                # Observation errors may contain incidental text; semantic plan bytes are fixed.
                if (
                    canonical_bytes(existing["plan"]) != canonical_bytes(value["plan"])
                    or canonical_bytes(existing.get("authoring"))
                    != canonical_bytes(value["authoring"])
                    or canonical_bytes(existing.get("lowered")) != canonical_bytes(lowered)
                    or canonical_bytes(existing.get("prepare_provenance"))
                    != canonical_bytes(prepare_provenance)
                ):
                    raise ValueError("GARMENT_PLAN_IDENTITY_CONFLICT")
                return path
            atomic_write_bytes(path, canonical_bytes(value))
        return path

    def load(self, plan_id):
        value = loads(self._path(plan_id).read_bytes())
        secret = (self.root / "secret.bin").read_bytes()
        if (
            type(value) is not dict
            or value.get("kind") != "garment_plan"
            or value.get("version") != 1
            or value.get("state_root") != str(self.root)
            or not verify_mapping(value, secret)
        ):
            raise ValueError("GARMENT_PLAN_SIGNATURE_INVALID")
        plan = compile_garment_spec(
            value["spec"], value["capabilities"], value["avatar_observation"]
        )
        if plan.plan_id != plan_id or canonical_bytes(plan.to_dict()) != canonical_bytes(
            value.get("plan")
        ):
            raise ValueError("GARMENT_PLAN_CONTENT_CHANGED")
        return plan, value


def prepare_garment(engine, spec, *, pid=None):
    try:
        spec, provenance, unresolved = normalize_prepare_input(engine, spec)
        if unresolved:
            diagnostics = prepare_actions(unresolved)
            needs_profile = any(row["resolution_owner"] == "profile_source" for row in diagnostics)
            return {
                "status": "needs_profile" if needs_profile else "input_required",
                "reason_code": "GARMENT_PROFILE_REQUIRED"
                if needs_profile
                else "GARMENT_DESIGN_INPUT_REQUIRED",
                "execution_ready": False,
                "effect_state": "none",
                "native_started": False,
                "requested_operation_state": "not_submitted",
                "unsupported_features": diagnostics,
                "prepare_actions": diagnostics,
                "input_handoff": input_handoff(),
            }
        environment, factory = observe_environment(engine, spec, pid)
        plan = compile_garment_spec(spec, environment.capabilities, environment.avatar_observation)
        lower = getattr(factory, "lower", None)
        lowered = lower(plan, environment).to_dict() if callable(lower) else None
        if lowered is not None:
            canonical_bytes(lowered)
        path = GarmentPlanStore(engine.context.state_root).save(
            plan, environment, lowered, prepare_provenance=provenance
        )
        diagnostics = [*plan.unsupported_features, *environment.diagnostics]
        if lowered is not None:
            diagnostics.extend(lowered.get("unsupported_features", []))
        diagnostics = prepare_actions(diagnostics, target=spec.garment_id)
        return {
            **plan.to_dict(),
            "status": "prepared",
            "execution_ready": plan.ready
            and environment.authoring_admitted
            and not environment.diagnostics
            and (lowered is None or lowered.get("status") == "ready"),
            "native_started": False,
            "effect_state": "none",
            "plan_path": str(path),
            "authoring_plan": lowered,
            "prepare_provenance": provenance,
            "prepare_actions": diagnostics,
            "unsupported_features": diagnostics,
            "requested_operation_state": "not_submitted",
        }
    except ValidationError as error:
        diagnostics = prepare_actions(
            [
                {
                    "feature": "design",
                    "target": "spec",
                    "reason_code": "GARMENT_SPEC_INVALID",
                    "next_action": (
                        'Correct the listed design fields; do not supply native authority or '
                        'adapter receipts.'
                    ),
                }
            ]
        )
        return {
            "status": "precondition_failed",
            "reason_code": "GARMENT_SPEC_INVALID",
            "effect_state": "none",
            "native_started": False,
            "unsupported_features": diagnostics,
            "prepare_actions": diagnostics,
            "errors": error.errors(include_url=False, include_context=False, include_input=False),
        }
    except (ValueError, OSError, RuntimeError, LookupError) as error:
        detail = str(error)[:300]
        reason = getattr(error, "reason_code", None) or detail.partition(":")[0]
        if type(reason) is not str or not re.fullmatch(r"[A-Z][A-Z0-9_]+", reason):
            reason = "GARMENT_PREPARATION_FAILED"
        feature = (
            "authoring.preservation"
            if reason.startswith("OWNED_PROJECT_")
            else "authoring.native_source"
            if reason.startswith("BUILD_SOURCE_")
            else "prepare"
        )
        diagnostics = prepare_actions(
            [{"feature": feature, "target": "garment", "reason_code": reason, "detail": detail}]
        )
        return {
            "status": "precondition_failed",
            "reason_code": "GARMENT_PREPARATION_FAILED",
            "effect_state": "none",
            "native_started": False,
            "error": str(error)[:300],
            "unsupported_features": diagnostics,
            "prepare_actions": diagnostics,
        }


def execute_garment(job_context, plan: GarmentPlan):
    """The installed broker factory calls this with its existing parent stage context."""
    if getattr(job_context, "backend", None) != "broker" or not getattr(
        job_context, "parent_job_id", None
    ):
        raise ValueError("GARMENT_BROKER_PARENT_CONTEXT_REQUIRED")
    return run_garment_plan(job_context, plan)


def run_garment(engine, plan_id, intent_id, *, pid=None, confirmation_token=None, timeout=600.0):
    submission_started = False
    try:
        positive_seconds(timeout)
        if type(intent_id) is not str or not intent_id or len(intent_id) > 256:
            raise ValueError("GARMENT_INTENT_ID_REQUIRED")
        plan, record = GarmentPlanStore(engine.context.state_root).load(plan_id)
        # Persisted diagnostics explain why this environment cannot execute the plan.
        if (
            not plan.ready
            or record["diagnostics"]
            or not record["authoring_admitted"]
            or (record.get("lowered") is not None and record["lowered"].get("status") != "ready")
        ):
            return {
                "status": "precondition_failed",
                "reason_code": "GARMENT_EXECUTION_ROUTES_UNAVAILABLE",
                "plan_id": plan_id,
                "intent_id": intent_id,
                "effect_state": "none",
                "native_started": False,
                "requested_operation_state": "not_submitted",
                "unsupported_features": prepare_actions(
                    [
                        *plan.unsupported_features,
                        *record["diagnostics"],
                        *(record.get("lowered") or {}).get("unsupported_features", []),
                    ],
                    target=plan.spec.garment_id,
                ),
            }
        installed_factory = engine.context.domain_factories.get("garment_authoring")
        from .native_garment import NativeGarmentAuthoringFactory

        native_factory = type(installed_factory) is NativeGarmentAuthoringFactory
        recover = getattr(installed_factory, "recover", None)
        if callable(recover) and (record.get("lowered") is not None or native_factory):
            existing = recover(engine, plan, record, intent_id)
            if existing is not None:
                return existing
        environment, factory = observe_environment(engine, plan.spec, pid)
        current = compile_garment_spec(
            plan.spec, environment.capabilities, environment.avatar_observation
        )
        if (
            not environment.authoring_admitted
            or environment.diagnostics
            or not current.ready
            or current.plan_sha256 != plan.plan_sha256
            or canonical_bytes(environment.authoring) != canonical_bytes(record.get("authoring"))
        ):
            raise ValueError("GARMENT_RUNTIME_SCOPE_CHANGED_REPREPARE_REQUIRED")
        lower = getattr(factory, "lower", None)
        lowered = lower(plan, environment).to_dict() if callable(lower) else None
        if canonical_bytes(lowered) != canonical_bytes(record.get("lowered")) or (
            lowered is not None and lowered.get("status") != "ready"
        ):
            raise ValueError("GARMENT_LOWERED_PLAN_CHANGED_REPREPARE_REQUIRED")
        submit = getattr(factory, "submit", None)
        if not callable(submit):
            raise ValueError("GARMENT_BROKER_STAGE_FACTORY_UNAVAILABLE")
        # Factory is installed Python, not a name or callback supplied in the spec.
        # It must create the common broker parent and supply its journal/writer/checkpoint.
        submission_started = True
        submission = {
            "intent_id": intent_id,
            "pid": pid,
            "confirmation_token": confirmation_token,
            "timeout": timeout,
            "execute": execute_garment,
        }
        if lowered is not None:
            submission.update(environment=environment, lowered=lowered)
        elif native_factory:
            submission["environment"] = environment
        answer = submit(engine, plan, **submission)
        if type(answer) is not dict:
            raise ValueError("GARMENT_BROKER_ACK_INVALID")
        if answer.get("status") == "submitted":
            if (
                answer.get("backend") != "broker"
                or not answer.get("job_id")
                or answer.get("intent_id") != intent_id
                or answer.get("survives_disconnect") is not True
                or answer.get("result_state") != "pending"
            ):
                raise ValueError("GARMENT_BROKER_ACK_INVALID")
        elif answer.get("status") not in {
            "input_required",
            "precondition_failed",
            "unknown_outcome",
        }:
            raise ValueError("GARMENT_BROKER_SUBMISSION_RECEIPT_REQUIRED")
        return answer
    except (ValueError, OSError, RuntimeError, LookupError) as error:
        if submission_started:
            return {
                "status": "unknown_outcome",
                "reason_code": "GARMENT_SUBMISSION_UNCERTAIN",
                "plan_id": plan_id,
                "intent_id": intent_id,
                "effect_state": "unknown",
                "native_started": None,
                "automatic_retry_allowed": False,
                "recover_tool": "md_job_find",
                "error": str(error)[:300],
            }
        return {
            "status": "precondition_failed",
            "reason_code": "GARMENT_ADMISSION_FAILED",
            "plan_id": plan_id,
            "intent_id": intent_id,
            "effect_state": "none",
            "native_started": False,
            "error": str(error)[:300],
        }


def garment_status(job_id, *, state_root=None, wait_ms=0, after_version=None):
    from .broker.client import BrokerClient
    from .broker.store import broker_root

    root = broker_root().resolve()
    if state_root is not None and Path(state_root).resolve() != root:
        return {"status": "precondition_failed", "reason_code": "AUTHORING_STATE_ROOT_MISMATCH"}
    try:
        return {
            **BrokerClient(root).status(job_id, wait_ms=wait_ms, after_version=after_version),
            "backend": "broker",
            "state_root": str(root),
        }
    except (ValueError, OSError, RuntimeError, LookupError) as error:
        return {
            "status": "precondition_failed",
            "job_id": job_id,
            "backend": "broker",
            "reason_code": "GARMENT_JOB_OBSERVATION_FAILED",
            "error": str(error)[:300],
        }
