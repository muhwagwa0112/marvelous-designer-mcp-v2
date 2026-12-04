from __future__ import annotations

import threading
import uuid
from contextlib import suppress
from pathlib import Path
from typing import Any

from .config import PLUGIN_TITLE, PUBLIC_PLUGIN_SETTINGS
from .ipc import DispatcherClient
from .jobs import JobStore
from .manifest import (
    AUTHORING_ONLY_WORKFLOWS,
    RAW_PATTERN_JSON_IMPORT_NOTICE,
    RISK_SEVERITY,
    CapabilityRegistry,
)
from .models import (
    Capability,
    CommonResult,
    DispatchOperation,
    ResultStatus,
    Risk,
    Route,
)
from .path_policy import analyze_output_path
from .pattern_drafts import PatternDraftStore, analysis_schema, scale_draft
from .runtime_context import RuntimeContext
from .security import ConfirmationStore, load_or_create_secret
from .shared.pattern_exchange import is_scene_replacing_pattern_api
from .transactions import TransactionStore

DOMAIN_ALIASES: dict[str, dict[str, str]] = {
    "project": {
        "checkpoint": "workflow.checkpoint",
        "new": "workflow.new_project",
        "open": "workflow.open_project",
        "save": "workflow.save_project",
    },
    "scene": {"info": "workflow.scene_info"},
    "pattern": {"list": "workflow.list_patterns"},
    "fabric": {"list": "workflow.list_fabrics"},
    "settings": {"runtime_manifest": "workflow.runtime_manifest"},
}

# Shared by dispatch errors and the server's per-domain action schemas.
DOMAIN_ACTIONS: dict[str, tuple[str, ...]] = {
    domain: tuple(
        sorted(
            {"search", "execute", *DOMAIN_ALIASES.get(domain, {})}
            | ({"info"} if domain == "retopology" else set())
        )
    )
    for domain in (
        "project",
        "scene",
        "pattern",
        "sewing",
        "fabric",
        "avatar",
        "simulation",
        "animation",
        "render",
        "retopology",
        "trim",
        "view",
        "connect_ai",
        "goz",
        "settings",
    )
}

API_ALIASES = {
    ("pattern_api", "GetPatternSize"): ("pattern_api", "GetPatternCount"),
}

SCENE_REPLACING_WORKFLOWS = {"new_project", "open_project"}


class Engine:
    def __init__(self, context: RuntimeContext | None = None) -> None:
        if context is None:
            from .bootstrap import create_offline_runtime

            context = create_offline_runtime()
        self.context = context
        root = context.state_root
        self.registry = context.registry or CapabilityRegistry(
            runtime_path=root / "manifests" / "runtime_api_manifest.json",
            runtime_ui_path=root / "manifests" / "runtime_ui_catalog.json",
            dependency_provider=context.dependencies,
            verification_root=root,
        )
        self._confirmations = context.confirmations
        self.transactions = context.transactions or TransactionStore(root / "transactions.json")
        self.jobs = context.jobs or JobStore(root / "jobs")
        self.pattern_drafts = PatternDraftStore(root / "pattern-drafts")
        self._runtime_probe_keys: set[str] = set()
        self._runtime_identity_nonce = str(uuid.uuid4())
        if context.mode == "windows_legacy":
            self.registry.validate_runtime(False)
        # One native dispatch at a time per server: concurrent tool calls (they run in worker
        # threads) and job threads queue here instead of failing with DISPATCH_PENDING.
        self._native_lock = threading.RLock()

    def _ensure_runtime_manifest(self, pid: int | None, *, probe_missing: bool = True) -> bool:
        """Reuse only an intact catalog for this process/build/plugin/schema generation."""
        if self.context.bridge is not None or self.context.mode != "windows_legacy":
            return False
        from .atomic import read_json
        from .runtime_catalog import digest, matches_manifest

        identity = self._runtime_manifest_identity(pid)
        try:
            valid = matches_manifest(read_json(self.registry.runtime_path, {}), identity)
        except (OSError, ValueError, TypeError):
            valid = False
        self.registry.validate_runtime(valid)
        if valid:
            return True
        if not probe_missing and not self.registry.runtime_path.exists():
            return False
        key = digest(identity)
        if key in self._runtime_probe_keys:
            return False
        self._runtime_probe_keys.add(key)
        try:
            probed = self.workflow("runtime_manifest", pid=pid, timeout=120.0)
        except Exception:  # noqa: BLE001 - the original lookup error is reported instead
            return False
        return probed.get("status") == "ok" and self.registry.runtime_path.exists()

    def _runtime_manifest_identity(self, pid: int | None) -> dict[str, Any]:
        from .config import DISPATCHER_PATH
        from .process import executable_version
        from .runtime_catalog import WRAPPER_SCHEMA, file_digest, plugin_build_digest
        from .shared.pump_protocol import process_start_time

        rows = self.context.instances()
        target = pid
        if target is None:
            with suppress(Exception):
                target = self._dispatcher(pid).pid
        instance = next((row for row in rows if row.get("pid") == target), {})
        started = instance.get("process_start_time", instance.get("create_time"))
        with suppress(OSError, RuntimeError, ValueError, TypeError):
            started = process_start_time(target)
        pump = next(
            (
                row.get("pump")
                for row in self.background_status()
                if row.get("pid") == target and row.get("active")
            ),
            None,
        )
        pump_instance = (pump or {}).get("instance", {})
        session = pump_instance.get("plugin_session_nonce")
        if pump_instance.get("process_start_time") is not None:
            started = pump_instance["process_start_time"]
        build = instance.get("md_build") or instance.get("version")
        if not build and instance.get("exe"):
            with suppress(OSError):
                build = executable_version(instance["exe"])
        return {
            "pid": target,
            "process_start_time": started,
            "md_build": build,
            "plugin_session": session,
            "plugin_build": plugin_build_digest(DISPATCHER_PATH, Path(__file__).parent / "shared"),
            "wrapper_schema": WRAPPER_SCHEMA,
            "official_catalog_sha256": file_digest(self.registry.official_path),
            # Missing physical identity cannot authorize persistent cache reuse across servers.
            "unobserved_identity": None
            if started is not None and session and build
            else self._runtime_identity_nonce,
        }

    def _save_runtime_manifest(self, runtime: dict, pid: int | None) -> None:
        from .runtime_catalog import stamp_manifest

        self.registry.save_runtime(stamp_manifest(runtime, self._runtime_manifest_identity(pid)))

    @property
    def confirmations(self):
        if self._confirmations is None:
            root = self.context.state_root
            self._confirmations = ConfirmationStore(
                root / "confirmations.json", load_or_create_secret(root / "secret.bin")
            )
        return self._confirmations

    @confirmations.setter
    def confirmations(self, value):
        self._confirmations = value

    def close(self) -> None:
        self.context.close()

    def authoring_submission(
        self,
        plan,
        *,
        capability,
        intent_id=None,
        pid=None,
        confirmation_token=None,
        confirmation_arguments=None,
        timeout=120.0,
        checkpoint=None,
        as_job=False,
        kind="authoring.operation",
    ):
        """Approve one immutable intent and submit exactly once to the resident broker."""
        from .broker.authoring import observe_authoring
        from .broker.client import BrokerClient
        from .broker.store import JobStore as DurableStore
        from .security import authorize_intent
        from .shared.authoring_refs import require_runtime_refs, validate_plan_refs
        from .shared.authoring_scope import runtime_key
        from .shared.codec import digest

        if self.context.mode != "windows_legacy" or self.context.bridge is not None:
            return {
                "status": "precondition_failed",
                "reason_code": "AUTHORING_PROFILE_UNAVAILABLE",
                "effect_state": "none",
                "native_started": False,
            }
        identity = intent_id or str(uuid.uuid4())
        client = BrokerClient()
        input_plan_sha256 = digest(plan)
        try:
            # Recovery lookup precedes fresh target discovery. It never resumes execution.
            existing = DurableStore(client.root).find_intent(identity)
            if existing:
                if existing["request"]["plan"].get("input_plan_sha256") != input_plan_sha256:
                    raise ValueError("AUTHORING_INTENT_PAYLOAD_CONFLICT")
                return self._authoring_wait(existing, client.root, timeout, as_job)
            validate_plan_refs(plan)
            observed = observe_authoring(self.context.state_root, pid or self._dispatcher(pid).pid)
            require_runtime_refs(plan, observed)
            if plan.get("native_call_budget") is not None:
                from .shared.native_call_budget import CONTRACT

                native_budget = plan["native_call_budget"]
                if (
                    type(native_budget) is not dict
                    or native_budget.get("contract") != CONTRACT
                    or type(native_budget.get("limit")) is not int
                    or native_budget["limit"] < 0
                    or native_budget.get("scope") != "authoring_job_native_calls"
                    or native_budget.get("prepare_discovery_included") is not False
                ):
                    raise ValueError("AUTHORING_NATIVE_CALL_BUDGET_INVALID")
                if observed.get("native_call_budget_contract") != CONTRACT:
                    raise ValueError("AUTHORING_NATIVE_CALL_ACCOUNTING_UNAVAILABLE")
            if "expected_document_scope" in plan:
                actual_scope = {
                    "instance": observed["instance"],
                    "document_id": observed["document_id"],
                    "document_epoch": observed["document_epoch"],
                    "runtime_key": runtime_key(observed),
                }
                if digest(plan["expected_document_scope"]) != digest(actual_scope):
                    raise ValueError("AUTHORING_PREPARED_DOCUMENT_SCOPE_CHANGED")
            if "stage_phases" in plan and (
                type(plan["stage_phases"]) is not list
                or len(plan["stage_phases"]) != len(plan["operations"])
                or any(
                    type(phase) is not str or not 0 < len(phase) <= 128
                    for phase in plan["stage_phases"]
                )
            ):
                raise ValueError("AUTHORING_STAGE_PHASE_METADATA_INVALID")
            operations = [
                DispatchOperation.model_validate(operation).model_dump(mode="json")
                for operation in plan["operations"]
            ]
            capture = checkpoint is True or (
                checkpoint is None and capability.risk == Risk.DESTRUCTIVE
            )
            if capture:
                checkpoint_path = (
                    self.context.state_root
                    / "checkpoints"
                    / f"authoring-{uuid.uuid5(uuid.NAMESPACE_URL, identity)}.zprj"
                )
                checkpoint_op = DispatchOperation(
                    kind="workflow",
                    capability_id="workflow.checkpoint",
                    workflow="checkpoint",
                    kwargs={"path": str(checkpoint_path)},
                ).model_dump(mode="json")
                native_budget = plan.get("native_call_budget")
                if native_budget is not None:
                    from .shared.native_call_budget import ARGUMENT, CONTRACT

                    if (
                        type(native_budget) is not dict
                        or native_budget.get("contract") != CONTRACT
                        or type(native_budget.get("limit")) is not int
                        or native_budget["limit"] < 0
                        or not plan.get("stage_ids")
                        or type(operations[0].get("kwargs", {}).get(ARGUMENT)) is not int
                        or operations[0].get("kwargs", {}).get(ARGUMENT) != native_budget["limit"]
                    ):
                        raise ValueError("AUTHORING_NATIVE_CALL_BUDGET_INVALID")
                    checkpoint_op["kwargs"][ARGUMENT] = native_budget["limit"]
                    operations[0]["kwargs"][ARGUMENT] = {
                        "$stage_ref": {
                            "stage_id": "__checkpoint__",
                            "path": ["native_call_budget", "remaining"],
                        }
                    }
                operations.insert(0, checkpoint_op)
                plan = {**plan, "checkpoint_path": str(checkpoint_path)}
                if "stage_ids" in plan:
                    if "__checkpoint__" in plan["stage_ids"]:
                        raise ValueError("AUTHORING_CHECKPOINT_STAGE_ID_RESERVED")
                    plan = {**plan, "stage_ids": ["__checkpoint__", *plan["stage_ids"]]}
                if "stage_phases" in plan:
                    plan = {**plan, "stage_phases": ["checkpoint", *plan["stage_phases"]]}
            plan = {
                **plan,
                "operations": operations,
                "input_plan_sha256": input_plan_sha256,
                "capability_key": runtime_key(observed),
            }
            if plan.get("native_call_budget") is not None:
                from .shared.native_call_budget import with_admission_stages

                plan = with_admission_stages(plan)
            validate_plan_refs(plan)
            require_runtime_refs(plan, observed)
            scope = {
                "instance": observed["instance"],
                "document_id": observed["document_id"],
                "document_epoch": observed["document_epoch"],
                "output_roots": [str(path.resolve()) for path in self._guarded_roots()],
            }
            receipt = authorize_intent(
                intent_id=identity,
                plan=plan,
                capability=capability,
                scope=scope,
                confirmations=self.confirmations,
                confirmation_token=confirmation_token,
                confirmation_arguments=confirmation_arguments,
                local_edits_allowed=True,
            )
            if receipt.get("status") == "input_required":
                return {
                    **receipt,
                    "intent_id": identity,
                    "capability_id": capability.id,
                    "native_started": False,
                    "effect_state": "none",
                }
            request = {
                "runtime_root": str(self.context.state_root.resolve()),
                "intent_id": identity,
                "plan": plan,
                "grant_id": str(uuid.uuid5(uuid.NAMESPACE_URL, receipt["signature"])),
                "approval_receipt": receipt,
                "timeout": timeout,
                "checkpoint": checkpoint,
            }
            # This exact hash can be used even if the pipe acknowledgement is lost.
            payload_hash = digest({"kind": kind, "request": request})
            try:
                answer = client.request(
                    "authoring_submit",
                    {"kind": kind, "request": request, "payload_sha256": payload_hash},
                )
            except Exception as error:
                return {
                    "status": "unknown_outcome",
                    "reason_code": "AUTHORING_SUBMISSION_UNCERTAIN",
                    "intent_id": identity,
                    "payload_sha256": plan.get("public_payload_sha256", payload_hash),
                    "backend": "broker",
                    "state_root": str(client.root.resolve()),
                    "automatic_retry_allowed": False,
                    "recover_tool": "md_job_find",
                    "error": str(error),
                }
            if answer.get("status") in {"rejected", "not_found"} or not answer.get("job_id"):
                return answer
            stored = DurableStore(client.root).status(answer["job_id"])
            stored.update(
                intent_id=identity, payload_sha256=plan.get("public_payload_sha256", payload_hash)
            )
            return self._authoring_wait(stored, client.root, timeout, as_job)
        except (ValueError, OSError, RuntimeError, LookupError) as error:
            return {
                "status": "precondition_failed",
                "reason_code": "AUTHORING_ADMISSION_FAILED",
                "error": str(error),
                "effect_state": "none",
                "native_started": False,
                "intent_id": identity,
            }

    @staticmethod
    def _authoring_wait(job, root, timeout, as_job):
        import time

        from .broker.store import TERMINAL_STATES
        from .broker.store import JobStore as DurableStore

        store = DurableStore(root)
        deadline = time.monotonic() + max(0, timeout)
        while not as_job and job["state"] not in TERMINAL_STATES and time.monotonic() < deadline:
            job = store.status(job["job_id"])
            if job["state"] not in TERMINAL_STATES:
                time.sleep(min(0.1, max(0, deadline - time.monotonic())))
        if not as_job and job["state"] in TERMINAL_STATES:
            value = dict(job["result"] or {})
            value.update(
                backend="broker",
                job_id=job["job_id"],
                job={"id": job["job_id"]},
                job_state=job["state"],
                state_root=str(Path(root).resolve()),
                survives_disconnect=True,
            )
            value.update(
                intent_id=job["request"].get("intent_id"),
                payload_sha256=job["request"]["plan"].get("public_payload_sha256"),
            )
            return value
        return {
            "status": "submitted",
            "backend": "broker",
            "job_id": job["job_id"],
            "job": {"id": job["job_id"]},
            "intent_id": job.get("intent_id", job["request"].get("intent_id")),
            "payload_sha256": job["request"]["plan"].get(
                "public_payload_sha256", job.get("payload_sha256")
            ),
            "state_root": str(Path(root).resolve()),
            "survives_disconnect": True,
            "result_state": "pending",
        }

    @staticmethod
    def _result(
        *,
        status: ResultStatus,
        capability_id: str,
        route: Route = Route.LOCAL,
        changed: bool = False,
        result: Any = None,
        error: str | None = None,
        warnings: list[str] | None = None,
        artifacts: list[dict[str, Any]] | None = None,
        evidence: list[dict[str, Any]] | None = None,
        confirmation_token: str | None = None,
        confirmation_summary: str | None = None,
    ) -> dict[str, Any]:
        return CommonResult(
            status=status,
            request_id=str(uuid.uuid4()),
            capability_id=capability_id,
            route=route,
            changed=changed,
            result=result,
            error=error,
            warnings=warnings or [],
            artifacts=artifacts or [],
            evidence=evidence or [],
            confirmation_token=confirmation_token,
            confirmation_summary=confirmation_summary,
        ).model_dump(mode="json")

    def _plugin_registration(self) -> dict[str, Any]:
        try:
            import json

            deployment = getattr(self.context.bridge, "deployment", {}) or {}
            registration = Path(deployment.get("registration_path") or PUBLIC_PLUGIN_SETTINGS)
            title = deployment.get("plugin_title") or PLUGIN_TITLE
            settings = json.loads(registration.read_text(encoding="utf-8-sig"))
            entries = settings.get("plugins", [])
            match = next((entry for entry in entries if entry.get("m_PlugInTitle") == title), None)
            return {"registered": match is not None, "entry": match}
        except Exception as error:
            return {"registered": False, "error": str(error)}

    def status(self, *, details: bool = False) -> dict[str, Any]:
        instances = self.context.instances()
        background = self.background_status()
        transport = self.transport_status()
        transaction = self.active_transaction()
        pending = transport.get("pending", [])
        active = [row for row in background if row.get("active")]
        busy = any(
            item.get("transport_state") not in {"target_exited", "target_replaced"}
            for item in pending
        ) or any((row.get("pump") or {}).get("busy") for row in active)
        result = {
            "runtime": (
                "candidate_v4"
                if getattr(self.context.bridge, "profile_version", None) == 4
                else self.context.mode
            ),
            "connected": bool(active),
            "pid": (
                active[0]["pid"]
                if len(active) == 1
                else instances[0]["pid"]
                if len(instances) == 1
                else None
            ),
            "native_state": (
                "busy"
                if busy
                else "idle"
                if active
                else "unknown"
                if transport.get("status") == "error"
                else "disconnected"
            ),
            "pending_request_id": pending[0].get("request_id") if len(pending) == 1 else None,
            "pending_count": transport.get("pending_count", len(pending)),
            "active_transaction_id": transaction.id if transaction else None,
        }
        from .broker.store import broker_root
        from .shared.codec import digest

        canonical_root = str(broker_root().resolve())
        result["authoring_backend"] = {
            "backend": "broker",
            "state_root": canonical_root,
            "state_root_id": digest(canonical_root.casefold()),
        }
        dialogs = next(
            (
                (item.get("pump_observation") or {}).get("dialogs")
                for item in pending
                if (item.get("pump_observation") or {}).get("dialogs")
            ),
            None,
        )
        modal_pid = next(
            (row.get("pid") for row in active if (row.get("pump") or {}).get("modal")), None
        )
        if modal_pid and not dialogs:
            from .ipc import _dialogs_of

            dialogs = _dialogs_of(modal_pid, detail=True) or [{"title": "(unreadable dialog)"}]
        if dialogs:
            # A modal dialog is why native work is stuck: say which one and how to clear it.
            result["dialogs"] = dialogs
            result["native_state"] = "modal_dialog"
        elif result["native_state"] == "disconnected" and result["pid"] is not None:
            result["connection_hint"] = (
                f"Marvelous Designer (PID {result['pid']}) is running, but the resident "
                "dispatcher bridge is not bootstrapped yet. md_status is read-only and never "
                "triggers bootstrap; call md_read(workflow='ping') to auto-connect the bridge "
                "(or close any startup/recovery dialog and click Plug-in -> MarvD MCP in MD)."
            )
        if details:
            result.update(
                instances=instances,
                transport=transport,
                dispatcher=self._plugin_registration(),
                background_bridge=background,
                transaction=transaction.model_dump(mode="json") if transaction else None,
            )
        return self._result(
            status=ResultStatus.OK,
            capability_id="local.status",
            result=result,
        )

    def background_status(self) -> list[dict[str, Any]]:
        if self.context.bridge is not None:
            return getattr(self.context.bridge, "pump_status", lambda: [])()
        if self.context.mode == "offline":
            return []
        from .atomic import read_json
        from .shared.pump_protocol import process_start_time, pump_path, read_pump

        rows = []
        secret_path = self.context.state_root / "secret.bin"
        secret = secret_path.read_bytes() if secret_path.is_file() else b""
        for instance in self.context.instances():
            pid = int(instance["pid"])
            info = None
            try:
                path = pump_path(self.context.state_root, pid)
                value = read_json(path)
                identity = value["instance"]
                if identity.get("process_start_time") == process_start_time(pid):
                    info = read_pump(path, secret=secret, identity=identity, bundle_id="v2")
            except (OSError, ValueError, TypeError, KeyError):
                pass
            rows.append({"pid": pid, "active": info is not None, "pump": info})
        return rows

    def app(self, action: str) -> dict[str, Any]:
        if action == "status":
            return self.status()
        if action == "launch":
            try:
                return self._result(
                    status=ResultStatus.OK,
                    capability_id="local.app.launch",
                    changed=True,
                    result=self.context.launch(),
                )
            except Exception as error:
                if str(error).startswith("MD_WMI_LAUNCH_OUTCOME_UNKNOWN"):
                    result = self._result(
                        status=ResultStatus.UNKNOWN_OUTCOME,
                        capability_id="local.app.launch",
                        error=str(error),
                    )
                    result.update(
                        changed=None,
                        automatic_retry_allowed=False,
                        reason_code="MD_WMI_LAUNCH_OUTCOME_UNKNOWN",
                    )
                    return result
                return self._result(
                    status=ResultStatus.ERROR,
                    capability_id="local.app.launch",
                    changed=False,
                    error=str(error),
                )
        raise ValueError(f"Unknown app action: {action}")

    def _dispatcher(self, pid: int | None) -> DispatcherClient:
        return self.context.dispatcher_factory(pid)

    def transport_status(self):
        if self.context.bridge is not None or self.context.mode != "windows_legacy":
            return {"status": "not_applicable"}
        if not (self.context.state_root / "secret.bin").is_file():
            return {"status": "not_initialized", "pending": []}
        try:
            pending = DispatcherClient.observer(self.context.state_root).pending()
            return {"status": "ok", "pending": pending[:32], "pending_count": len(pending)}
        except (OSError, ValueError, LookupError) as error:
            return {"status": "error", "error": str(error)}

    def request_status(self, request_id, pid=None):
        if self.context.bridge is not None:
            return {
                "status": "precondition_failed",
                "reason_code": "AUTHORING_TRANSPORT_REQUIRED",
                "error": "Use md_broker_status or md_job_get for qualified deployment jobs",
            }
        try:
            return DispatcherClient.observer(self.context.state_root, pid=pid).observe(request_id)
        except (OSError, ValueError, LookupError) as error:
            return {
                "status": "precondition_failed",
                "request_id": request_id,
                "error": str(error),
                "automatic_retry_allowed": False,
            }

    def active_transaction(self):
        """The active transaction, after settling one whose target MD process is gone.

        A transaction bound to an exited or replaced process can never be committed or
        rolled back against that process; left active it would block every later batch
        edit and transaction. It is marked interrupted; its checkpoint file is kept.
        """
        active = self.transactions.active()
        if active and active.target_pid is not None and active.process_start_time is not None:
            state = DispatcherClient._process_state(
                active.target_pid, {"process_start_time": active.process_start_time}
            )
            if state in {"exited", "replaced"}:
                with suppress(ValueError):  # already settled concurrently
                    self.transactions.set_status(active.id, "interrupted")
                return self.transactions.active()
        return active

    def _active_transaction_for(self, pid):
        transaction = self.active_transaction()
        if (
            transaction is None
            or transaction.target_pid is None
            or transaction.process_start_time is None
        ):
            return None
        try:
            from .shared.pump_protocol import process_start_time

            target = self._dispatcher(pid).pid
            if (
                target == transaction.target_pid
                and process_start_time(target) == transaction.process_start_time
            ):
                return transaction
        except (OSError, ValueError, RuntimeError, LookupError):
            pass
        return None

    def _guard(
        self,
        capability: Capability,
        arguments: dict[str, Any],
        confirmation_token: str | None,
        *,
        pid: int | None = None,
        authoring_scope: bool = False,
    ) -> dict[str, Any] | None:
        if capability.risk not in {Risk.DESTRUCTIVE, Risk.EXTERNAL}:
            return None
        scope = None
        if (
            authoring_scope
            and self.context.mode == "windows_legacy"
            and self.context.bridge is None
        ):
            try:
                dispatcher = self._dispatcher(pid)
                if isinstance(dispatcher, DispatcherClient):
                    from .broker.authoring import observe_authoring
                    from .security import authoring_confirmation_scope
                    from .shared.authoring_scope import runtime_key

                    observed = observe_authoring(self.context.state_root, pid or dispatcher.pid)
                    runtime_key(observed)
                    scope = authoring_confirmation_scope(observed)
            except Exception as error:
                return {
                    **self._result(
                        status=ResultStatus.PRECONDITION_FAILED,
                        capability_id=capability.id,
                        route=capability.route,
                        error=str(error),
                    ),
                    "reason_code": "AUTHORING_CONFIRMATION_SCOPE_UNAVAILABLE",
                    "native_started": False,
                    "effect_state": "none",
                }
        if confirmation_token and self.confirmations.consume(
            confirmation_token, capability.id, arguments, scope=scope
        ):
            if not hasattr(self, "_consumed_approval_arguments"):
                self._consumed_approval_arguments = {}
            self._consumed_approval_arguments[(capability.id, confirmation_token)] = arguments
            return None
        if confirmation_token and scope is not None:
            return {
                **self._result(
                    status=ResultStatus.PRECONDITION_FAILED,
                    capability_id=capability.id,
                    route=capability.route,
                    error=(
                        'Confirmation does not match this operation and observed MD document scope'
                    ),
                ),
                "reason_code": "AUTHORING_CONFIRMATION_REJECTED_OR_SCOPE_CHANGED",
                "native_started": False,
                "effect_state": "none",
            }
        summary = (
            f"{capability.title} may be {capability.risk.value}; "
            "review its arguments and repeat with the one-time confirmation token."
        )
        if scope is not None:
            summary += (
                f" Target MD instance {scope['instance']}, document {scope['document_id']}, "
                f"epoch {scope['document_epoch']}."
            )
        confirmation = self.confirmations.issue(capability.id, arguments, summary, scope=scope)
        return self._result(
            status=ResultStatus.INPUT_REQUIRED,
            capability_id=capability.id,
            route=capability.route,
            result={
                "expires_at": confirmation.expires_at,
                "arguments": arguments,
                **({"scope": scope} if scope is not None else {}),
            },
            confirmation_token=confirmation.token,
            confirmation_summary=confirmation.summary,
        )

    def _dispatch_operation(
        self,
        capability: Capability,
        operation: DispatchOperation,
        *,
        pid: int | None,
        confirmation_token: str | None,
        timeout: float,
        expected_scene_fingerprint: str | None = None,
        skip_guard: bool = False,
        checkpoint: bool | None = False,
    ) -> dict[str, Any]:
        arguments = operation.model_dump(mode="json", exclude={"capability_id"})
        if not skip_guard:
            guarded = self._guard(
                capability, arguments, confirmation_token, pid=pid, authoring_scope=True
            )
            if guarded:
                return guarded
        if not self._native_lock.acquire(timeout=max(0.0, float(timeout))):
            result = self._result(
                status=ResultStatus.PRECONDITION_FAILED,
                capability_id=capability.id,
                route=capability.route,
                error="DISPATCH_QUEUE_TIMEOUT: another call from this server kept MD busy for "
                "the whole timeout; nothing was sent",
            )
            result["reason_code"] = "DISPATCH_QUEUE_TIMEOUT"
            return result
        try:
            dispatcher = self._dispatcher(pid)
            if capability.risk != Risk.READ_ONLY and isinstance(dispatcher, DispatcherClient):
                return self.authoring_submission(
                    {"operations": [operation.model_dump(mode="json")]},
                    capability=capability,
                    pid=pid,
                    confirmation_token=confirmation_token,
                    timeout=timeout,
                    confirmation_arguments=getattr(self, "_consumed_approval_arguments", {}).get(
                        (capability.id, confirmation_token), arguments
                    ),
                    checkpoint=checkpoint,
                )
            # Custom dispatcher ports retain their synchronous checkpoint seam. The
            # installed native dispatcher compiles both operations under one owner above.
            if checkpoint:
                checkpoint_result = self._automatic_checkpoint(pid, timeout)
                if checkpoint_result.get("status") != "ok":
                    checkpoint_result.setdefault("warnings", []).append(
                        f"Original operation {capability.id} was not dispatched "
                        "because checkpointing failed"
                    )
                    return checkpoint_result
            return dispatcher.submit(
                operation,
                capability.risk,
                timeout=timeout,
                confirmation_token=confirmation_token,
                expected_scene_fingerprint=expected_scene_fingerprint,
            )
        except LookupError as error:
            return self._result(
                status=ResultStatus.PRECONDITION_FAILED,
                capability_id=capability.id,
                route=capability.route,
                error=str(error),
            )
        except Exception as error:
            if getattr(error, "reason_code", None) == "PYTHON_NOT_INITIALIZED":
                return self._result(
                    status=ResultStatus.INPUT_REQUIRED,
                    capability_id=capability.id,
                    route=capability.route,
                    error="MD's Python engine is not initialized",
                    confirmation_summary=(
                        "Run the registered MarvD MCP plug-in once in MD to initialize its "
                        "embedded Python engine; subsequent operations use the resident bridge."
                    ),
                )
            return self._result(
                status=ResultStatus.ERROR,
                capability_id=capability.id,
                route=capability.route,
                error=f"{type(error).__name__}: {error}",
            )
        finally:
            self._native_lock.release()

    def _workflow_capability(self, workflow: str, risk: Risk) -> Capability:
        cap_id = f"workflow.{workflow}"
        try:
            return self.registry.get(cap_id)
        except LookupError:
            return Capability(
                id=cap_id,
                title=workflow.replace("_", " ").title(),
                domain="project"
                if "project" in workflow or workflow == "checkpoint"
                else "settings",
                route=Route.WORKFLOW,
                risk=risk,
            )

    def workflow(
        self,
        workflow: str,
        arguments: dict[str, Any] | None = None,
        *,
        pid: int | None = None,
        confirmation_token: str | None = None,
        timeout: float = 120.0,
        risk: Risk | None = None,
        checkpoint: bool | None = None,
        skip_guard: bool = False,
    ) -> dict[str, Any]:
        """checkpoint: None saves a safety .zprj only before scene-replacing or deleting
        workflows; True also before import_obj_trim/arrange_pattern/place_graphic; False never."""
        arguments = arguments or {}
        if workflow in AUTHORING_ONLY_WORKFLOWS and (
            self.context.bridge is not None or self.context.mode != "windows_legacy"
        ):
            return {
                "status": "precondition_failed",
                "reason_code": "AUTHORING_RUNTIME_REQUIRED",
                "changed": False,
                "effect_state": "none",
                "error": "This workflow uses the ordinary authoring dispatcher; qualified "
                "deployments require their own installed binding.",
            }
        if self.context.bridge is not None:
            if workflow == "new_project":
                return self._new_project_v3(
                    arguments, pid=pid, confirmation_token=confirmation_token, timeout=timeout
                )
            if workflow == "open_project":
                return self._open_project_v3(
                    arguments, pid=pid, confirmation_token=confirmation_token, timeout=timeout
                )
            result = self._invoke_v3(
                DispatchOperation(
                    kind="workflow",
                    capability_id=f"workflow.{workflow}",
                    workflow=workflow,
                    kwargs=arguments,
                ),
                pid=pid,
                timeout=timeout,
            )
            if workflow == "runtime_manifest" and result.get("status") == "ok":
                runtime = result.get("result")
                if isinstance(runtime, dict) and "modules" in runtime:
                    self._save_runtime_manifest(runtime, pid)
            return result
        default_risk = (
            Risk.READ_ONLY
            if workflow
            in {
                "ping",
                "scene_info",
                "runtime_manifest",
                "authoring_context",
                "list_patterns",
                "list_fabrics",
                "arrangement_context",
                "list_graphic_styles",
                "pattern_bounds_3d",
                "observe_pattern_binding",
                "observe_export_options_readonly_v1",
                "qt_snapshot",
                "qt_animation_state",
                "qt_action_state",
                "qt_object_meta",
            }
            else Risk.MUTATING
        )
        capability = self._workflow_capability(workflow, risk or default_risk)
        if workflow in SCENE_REPLACING_WORKFLOWS:
            capability = capability.model_copy(update={"risk": Risk.DESTRUCTIVE})
        if workflow in {"checkpoint", "save_project"} and arguments.get("path"):
            path_decision = analyze_output_path(
                "ExportZPrj", [arguments["path"]], {}, roots=self._guarded_roots()
            )
            if path_decision.error:
                return self._result(
                    status=ResultStatus.PRECONDITION_FAILED,
                    capability_id=capability.id,
                    route=capability.route,
                    error=path_decision.error,
                )
            if path_decision.requires_confirmation:
                capability = capability.model_copy(update={"risk": Risk.DESTRUCTIVE})
                arguments = {**arguments, "path_policy_reason": path_decision.reason}
        operation = DispatchOperation(
            kind="probe" if workflow == "runtime_manifest" else "workflow",
            capability_id=capability.id,
            workflow=workflow,
            kwargs=arguments,
        )
        if not skip_guard:
            guarded = self._guard(
                capability,
                operation.model_dump(mode="json", exclude={"capability_id"}),
                confirmation_token,
                pid=pid,
                authoring_scope=True,
            )
            if guarded:
                return guarded
        checkpointed = SCENE_REPLACING_WORKFLOWS | {"delete_patterns"}
        if checkpoint:
            checkpointed = checkpointed | {"import_obj_trim", "arrange_pattern", "place_graphic"}
        checkpoint_needed = (
            workflow in checkpointed
            and checkpoint is not False
            and self._active_transaction_for(pid) is None
        )
        result = self._dispatch_operation(
            capability,
            operation,
            pid=pid,
            confirmation_token=confirmation_token,
            timeout=timeout,
            skip_guard=True,
            checkpoint=checkpoint_needed,
        )
        from .shared.workflow_results import project_workflow_result

        result = project_workflow_result(workflow, result)
        if workflow == "runtime_manifest" and result.get("status") == "ok":
            runtime = result.get("result")
            if isinstance(runtime, dict):
                self._save_runtime_manifest(runtime, pid)
                result["coverage"] = self.registry.coverage()
        return result

    def _new_project_v3(self, arguments, *, pid, confirmation_token, timeout):
        from .project_operations import execute_new, prepare_new
        from .shared.protocol import positive_seconds

        capability = Capability(
            id="workflow.new_project",
            title="New Marvelous Designer project",
            domain="project",
            route=Route.WORKFLOW,
            risk=Risk.DESTRUCTIVE,
        )
        try:
            timeout = positive_seconds(timeout)
            if self.context.bridge.profile_version != 3:
                raise ValueError("PROJECT_NEW_REQUIRES_BROKER_ROUTE")
            if not self.context.bridge.allow_local_edits:
                raise ValueError("LOCAL_EDIT_POLICY_REQUIRED")
            session = self.context.bridge.session(pid)
            scope, operation = prepare_new(session, arguments)
        except (ValueError, RuntimeError, OSError, LookupError) as error:
            return self._result(
                status=ResultStatus.PRECONDITION_FAILED,
                capability_id=capability.id,
                error=str(error),
            )
        guarded = self._guard(capability, scope, confirmation_token)
        if guarded:
            return guarded
        try:
            return execute_new(
                session, operation, scope, approval_id=self.context.new_id(), timeout=timeout
            )
        except (ValueError, RuntimeError, OSError, LookupError) as error:
            result = self._result(
                status=ResultStatus.UNKNOWN_OUTCOME, capability_id=capability.id, error=str(error)
            )
            result.update(changed=None, automatic_retry_allowed=False)
            return result

    def _open_project_v3(self, arguments, *, pid, confirmation_token, timeout):
        from .project_operations import execute_open, prepare_open
        from .shared.protocol import positive_seconds

        capability = Capability(
            id="workflow.open_project",
            title="Open Marvelous Designer project",
            domain="project",
            route=Route.WORKFLOW,
            risk=Risk.DESTRUCTIVE,
        )
        try:
            timeout = positive_seconds(timeout)
            if self.context.bridge.profile_version != 3:
                raise ValueError("PROJECT_OPEN_REQUIRES_BROKER_ROUTE")
            if not self.context.bridge.allow_local_edits:
                raise ValueError("LOCAL_EDIT_POLICY_REQUIRED")
            session = self.context.bridge.session(pid)
            scope, operation = prepare_open(session, arguments)
        except (ValueError, RuntimeError, OSError, LookupError) as error:
            return self._result(
                status=ResultStatus.PRECONDITION_FAILED,
                capability_id=capability.id,
                error=str(error),
            )
        guarded = self._guard(capability, scope, confirmation_token)
        if guarded:
            return guarded
        try:
            return execute_open(
                session, operation, scope, approval_id=self.context.new_id(), timeout=timeout
            )
        except (ValueError, RuntimeError, OSError, LookupError) as error:
            result = self._result(
                status=ResultStatus.UNKNOWN_OUTCOME, capability_id=capability.id, error=str(error)
            )
            result.update(changed=None, automatic_retry_allowed=False)
            return result

    def _module_hint(self, module: str, function: str) -> str:
        """'X is in module Y' when the function exists under another module (a common slip,
        e.g. ExportPatternJSON lives in pattern_api, not export_api)."""
        others = sorted(
            {
                cap.id.split(".")[1]
                for cap in self.registry.all()
                if cap.id.startswith("api.")
                and cap.id.endswith(f".{function}")
                and cap.id.count(".") == 2
                and cap.id.split(".")[1] != module
            }
        )
        return f"{function} exists in {', '.join(others)}; " if others else ""

    def _guarded_roots(self) -> tuple[Path, ...]:
        """This runtime's own state/output roots for the output-path policy."""
        return (
            Path(self.context.state_root),
            *(Path(root) for root in (getattr(self.context, "output_roots", ()) or ())),
        )

    def _automatic_checkpoint(self, pid: int | None, timeout: float) -> dict[str, Any]:
        directory = self.context.state_root / "checkpoints"
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"auto-{self.context.new_id()}.zprj"
        result = self.workflow("checkpoint", {"path": str(path)}, pid=pid, timeout=timeout)
        if result.get("status") == "ok":
            self._prune_automatic_checkpoints(directory, keep_path=path)
        return result

    def _prune_automatic_checkpoints(self, directory: Path, keep_path: Path) -> list[str]:
        """Keep the newest MARVD_MCP_AUTO_CHECKPOINT_KEEP automatic checkpoints (default 20).

        Each is a full project save (tens of MB); without retention they grew without bound
        (282 files / 7.8 GB in one authoring session). 0 keeps everything. Checkpoints that a
        transaction or unresolved broker job still references are never removed.
        Sidecars are preserved until a reference-aware sidecar adapter exists.
        """
        import os

        try:
            keep = int(os.environ.get("MARVD_MCP_AUTO_CHECKPOINT_KEEP", "20"))
        except ValueError:
            keep = 20
        if keep <= 0:
            return []
        from .maintenance import broker_recovery_protections

        recovery = broker_recovery_protections(self.context.state_root)
        if recovery is None:
            return []
        protected = {keep_path.resolve()}
        protected.update(recovery.checkpoint_paths)
        active = self.transactions.active()
        if active is not None and getattr(active, "checkpoint_path", None):
            protected.add(Path(active.checkpoint_path).resolve())
        try:
            files = sorted(
                (
                    item
                    for item in directory.glob("*.zprj")
                    if item.name.startswith(("auto-", "authoring-"))
                ),
                key=lambda item: item.stat().st_mtime,
                reverse=True,
            )
        except OSError:
            return []
        removed = []
        for stale in files[keep:]:
            if stale.resolve() in protected:
                continue
            with suppress(OSError):
                stale.unlink()
                removed.append(stale.name)
        return removed

    def api_invoke(
        self,
        module: str,
        function: str,
        args: list[Any] | None = None,
        kwargs: dict[str, Any] | None = None,
        *,
        pid: int | None = None,
        confirmation_token: str | None = None,
        timeout: float = 120.0,
        checkpoint: bool | None = None,
    ) -> dict[str, Any]:
        """checkpoint: None saves a safety .zprj only before destructive calls (the per-call
        save costs seconds and a full project file); True before any mutating call; False never."""
        cap_id = f"api.{module}.{function}"
        if self.context.bridge is not None:
            target_module, target_function = API_ALIASES.get((module, function), (module, function))
            return self._invoke_v3(
                DispatchOperation(
                    kind="api",
                    capability_id=f"api.{target_module}.{target_function}",
                    module=target_module,
                    function=target_function,
                    args=args or [],
                    kwargs=kwargs or {},
                ),
                pid=pid,
                timeout=timeout,
            )
        if module == "utility_api" and function == "Simulate":
            from .shared.simulation_limits import simulation_steps

            try:
                simulation_steps(args or [], kwargs or {})
            except ValueError as error:
                return self._result(
                    status=ResultStatus.PRECONDITION_FAILED,
                    capability_id=cap_id,
                    route=Route.PYTHON_API,
                    error=str(error),
                )
        from .modal_hazards import modal_hazard

        hazard = modal_hazard(module, function, args or [], kwargs or {})
        if hazard:
            return self._result(
                status=ResultStatus.PRECONDITION_FAILED,
                capability_id=cap_id,
                route=Route.PYTHON_API,
                error=hazard,
            )
        # A definitely misplaced official function needs no native discovery.
        if not self._module_hint(module, function) or any(
            cap.id == cap_id for cap in self.registry.all()
        ):
            self._ensure_runtime_manifest(pid, probe_missing=False)
        try:
            capability = self.registry.get(cap_id)
        except LookupError as error:
            capability = None
            # A function known under another module is a module slip, not a missing manifest.
            if not self._module_hint(module, function) and self._ensure_runtime_manifest(pid):
                with suppress(LookupError):
                    capability = self.registry.get(cap_id)
            if capability is None:
                return self._result(
                    status=ResultStatus.PRECONDITION_FAILED,
                    capability_id=cap_id,
                    route=Route.PYTHON_API,
                    error=f"{error}; {self._module_hint(module, function)}"
                    "run workflow.runtime_manifest or update the official manifest",
                )
        if capability.state.value == "unavailable_dependency":
            return self._result(
                status=ResultStatus.UNAVAILABLE_DEPENDENCY,
                capability_id=capability.id,
                route=capability.route,
                error=f"Capability is unavailable in the current runtime: {capability.title}",
            )
        arguments = {"args": args or [], "kwargs": kwargs or {}}
        if is_scene_replacing_pattern_api(module, function):
            capability = capability.model_copy(update={"risk": Risk.DESTRUCTIVE})
            arguments["scene_replacement_policy"] = RAW_PATTERN_JSON_IMPORT_NOTICE
        path_decision = analyze_output_path(
            function, args or [], kwargs or {}, roots=self._guarded_roots()
        )
        if path_decision.error:
            return self._result(
                status=ResultStatus.PRECONDITION_FAILED,
                capability_id=capability.id,
                route=capability.route,
                error=path_decision.error,
            )
        scene_risk = capability.risk  # an output-path confirmation does not change the scene
        if path_decision.requires_confirmation:
            capability = capability.model_copy(update={"risk": Risk.DESTRUCTIVE})
            arguments["path_policy_reason"] = path_decision.reason
        guarded = self._guard(
            capability, arguments, confirmation_token, pid=pid, authoring_scope=True
        )
        if guarded:
            return guarded
        checkpoint_needed = (
            scene_risk in {Risk.MUTATING, Risk.DESTRUCTIVE}
            if checkpoint
            else scene_risk == Risk.DESTRUCTIVE and checkpoint is None
        ) and self._active_transaction_for(pid) is None
        target_module, target_function = API_ALIASES.get((module, function), (module, function))
        operation = DispatchOperation(
            kind="api",
            capability_id=capability.id,
            module=target_module,
            function=target_function,
            args=args or [],
            kwargs=kwargs or {},
        )
        return self._dispatch_operation(
            capability,
            operation,
            pid=pid,
            confirmation_token=confirmation_token,
            timeout=timeout,
            skip_guard=True,
            checkpoint=checkpoint_needed,
        )

    def fabric_physics(
        self,
        source_path: str,
        *,
        output_path: str | None = None,
        set_values: dict[str, float] | None = None,
        scale: dict[str, float] | None = None,
        load: str | None = None,
        fabric_index: int | None = None,
        pid: int | None = None,
        confirmation_token: str | None = None,
        timeout: float = 120.0,
    ) -> dict[str, Any]:
        """Read or edit fabric physics in a .zfab, optionally loading the result into MD.

        Without set_values/scale this only reads (local, no MD). With them it writes an edited
        copy (default under the state root) and, for load='add' / 'replace', calls
        fabric_api.AddFabric / ReplaceFabric(fabric_index, copy) through md_api_invoke.
        """
        import hashlib
        import json as _json

        from .fabric_physics import read_physics, write_physics

        cap_id = "local.fabric_physics"

        def fail(error: str) -> dict[str, Any]:
            return self._result(
                status=ResultStatus.PRECONDITION_FAILED,
                capability_id=cap_id,
                route=Route.LOCAL,
                error=error,
            )

        source = Path(source_path).expanduser()
        if not source.is_absolute() or not source.is_file():
            return fail("source_path must be an existing absolute .zfab file")
        if load not in {None, "add", "replace"}:
            return fail("load must be add, replace or omitted")
        if load == "replace" and (type(fabric_index) is not int or fabric_index < 0):
            return fail("load='replace' needs the fabric_index to replace")
        try:
            if not set_values and not scale:
                return self._result(
                    status=ResultStatus.OK,
                    capability_id=cap_id,
                    route=Route.LOCAL,
                    result=read_physics(source),
                )
            if output_path is None:
                digest = hashlib.sha256(
                    _json.dumps([str(source), set_values, scale], sort_keys=True).encode()
                ).hexdigest()[:10]
                target = self.context.state_root / "fabrics" / f"{source.stem}-{digest}.zfab"
            else:
                target = Path(output_path).expanduser()
            decision = analyze_output_path(
                "ExportFabricPhysics", [str(target)], {}, roots=self._guarded_roots()
            )
            if decision.error:
                return fail(decision.error)
            if decision.requires_confirmation and output_path is not None:
                capability = Capability(
                    id=cap_id,
                    title="Write an edited fabric file",
                    domain="fabric",
                    route=Route.LOCAL,
                    risk=Risk.DESTRUCTIVE,
                )
                guarded = self._guard(
                    capability,
                    {
                        "source": str(source),
                        "target": str(target),
                        "set": set_values,
                        "scale": scale,
                        "load": load,
                        "fabric_index": fabric_index,
                    },
                    confirmation_token,
                )
                if guarded:
                    return guarded
            written = write_physics(source, target, set_values, scale)
        except (OSError, ValueError, KeyError) as error:
            return fail(f"{type(error).__name__}: {error}")
        result = self._result(
            status=ResultStatus.OK, capability_id=cap_id, route=Route.LOCAL, result=written
        )
        if load:
            function, args = (
                ("AddFabric", [str(target)])
                if load == "add"
                else ("ReplaceFabric", [fabric_index, str(target)])
            )
            loaded = self.api_invoke(
                "fabric_api",
                function,
                args,
                pid=pid,
                confirmation_token=confirmation_token,
                timeout=timeout,
                checkpoint=False,
            )
            result["load"] = loaded
            if loaded.get("status") != "ok":
                result["status"] = loaded.get("status", "error")
                result["error"] = f"fabric file written but {function} did not complete"
        return result

    BATCH_API_MODULES = frozenset(
        {"export_api", "import_api", "pattern_api", "fabric_api", "utility_api"}
    )
    # Native time per batch dispatch before MD hands the rest back for the next dispatch.
    BATCH_SLICE_MS = 3000

    def api_batch(
        self,
        calls: list[dict[str, Any]],
        *,
        pid: int | None = None,
        confirmation_token: str | None = None,
        timeout: float = 600.0,
        checkpoint: bool | None = None,
        stop_on_error: bool = True,
        return_values: str = "all",
        as_job: bool = False,
        intent_id: str | None = None,
    ) -> dict[str, Any]:
        """Run many python_api calls inside MD in one dispatch.

        Every call passes the same checks as md_api_invoke (allow-listed module, known
        capability, modal hazards, output-path policy). The batch takes the highest call risk;
        a destructive/external batch needs one confirmation for the exact call list.
        utility_api.Simulate is excluded: draping stays an observable md_simulation_run job.
        Long batches run as ~3 s native slices that continue automatically; timeout applies
        to each slice dispatch.
        """
        from .modal_hazards import modal_hazard
        from .path_policy import is_output_call
        from .shared.authoring_batch import refs_in, validate

        cap_id = "workflow.api_batch"

        def refuse(error: str, reason: str = "BATCH_PRECONDITION_FAILED") -> dict[str, Any]:
            result = self._result(
                status=ResultStatus.PRECONDITION_FAILED,
                capability_id=cap_id,
                route=Route.WORKFLOW,
                error=error,
            )
            result["reason_code"] = reason
            return result

        if self.context.bridge is not None or self.context.mode != "windows_legacy":
            return refuse(
                "api_batch needs the ordinary authoring runtime", "AUTHORING_RUNTIME_REQUIRED"
            )
        if return_values not in {"all", "refs", "errors"}:
            return refuse("return_values must be all, refs or errors")
        try:
            validate(calls)
        except ValueError as error:
            return refuse(str(error))
        order = {risk: rank for rank, risk in enumerate(RISK_SEVERITY)}
        self._ensure_runtime_manifest(pid, probe_missing=False)
        roots = self._guarded_roots()
        overall = Risk.READ_ONLY
        destructive: list[str] = []
        for index, call in enumerate(calls):
            module, function = call.get("module"), call.get("function")
            args, kwargs = call.get("args", []), call.get("kwargs", {})
            label = f"call {index} ({module}.{function})"
            if module not in self.BATCH_API_MODULES or not isinstance(function, str):
                return refuse(f"{label}: module is not allow-listed for batches")
            if module == "utility_api" and function == "Simulate":
                return refuse(f"{label}: use md_simulation_run for draping, not a batch")
            hazard = modal_hazard(module, function, args, kwargs)
            if hazard:
                return refuse(f"{label}: {hazard}", "MODAL_HAZARD")
            try:
                capability = self.registry.get(f"api.{module}.{function}")
            except LookupError as error:
                capability = None
                if not self._module_hint(module, function) and self._ensure_runtime_manifest(pid):
                    with suppress(LookupError):
                        capability = self.registry.get(f"api.{module}.{function}")
                if capability is None:
                    hint = self._module_hint(module, function)
                    return refuse(f"{label}: {error}; {hint}".rstrip("; "))
            if capability.state.value == "unavailable_dependency":
                return refuse(f"{label}: unavailable in the current runtime")
            if is_output_call(function) and (refs_in(args) or refs_in(kwargs)):
                # The output-path policy can only judge literal paths before dispatch.
                return refuse(
                    f"{label}: output calls take literal arguments only ($ref would bypass the "
                    "output-path policy); read the value first, then pass the path itself"
                )
            risk = (
                Risk.DESTRUCTIVE
                if is_scene_replacing_pattern_api(module, function)
                else capability.risk
            )
            decision = analyze_output_path(function, args, kwargs, roots=roots)
            if decision.error:
                return refuse(f"{label}: {decision.error}")
            if decision.requires_confirmation:
                risk = Risk.DESTRUCTIVE
            if order[risk] >= order[Risk.DESTRUCTIVE]:
                destructive.append(f"{index}:{module}.{function}")
            if order[risk] > order[overall]:
                overall = risk
        arguments = {"calls": calls, "stop_on_error": stop_on_error, "return_values": return_values}
        capability = self._workflow_capability("api_batch", Risk.MUTATING).model_copy(
            update={
                "risk": overall,
                "title": f"API batch of {len(calls)} calls"
                + (f" (needs confirmation: {', '.join(destructive[:8])})" if destructive else "")
                + (
                    f". {RAW_PATTERN_JSON_IMPORT_NOTICE}"
                    if any(
                        is_scene_replacing_pattern_api(call.get("module"), call.get("function"))
                        for call in calls
                    )
                    else ""
                ),
            }
        )
        guarded = self._guard(
            capability, arguments, confirmation_token, pid=pid, authoring_scope=True
        )
        if guarded:
            return guarded
        if as_job or isinstance(self._dispatcher(pid), DispatcherClient):
            from .shared.authoring_intents import public_payload_sha256

            operation = DispatchOperation(
                kind="workflow", capability_id=cap_id, workflow="api_batch", kwargs=arguments
            )
            plan = {
                "operations": [operation.model_dump(mode="json")],
                "return_values": return_values,
                "public_payload_sha256": public_payload_sha256(
                    "md_api_batch",
                    {**arguments, "pid": pid, "timeout": timeout, "checkpoint": checkpoint},
                ),
            }
            return self.authoring_submission(
                plan,
                capability=capability,
                intent_id=intent_id,
                pid=pid,
                confirmation_token=confirmation_token,
                confirmation_arguments=arguments,
                timeout=timeout,
                checkpoint=checkpoint,
                as_job=as_job,
                kind="authoring.batch",
            )
        if (
            overall in {Risk.MUTATING, Risk.DESTRUCTIVE}
            and (checkpoint is True or (checkpoint is None and overall == Risk.DESTRUCTIVE))
            and self._active_transaction_for(pid) is None
        ):
            checkpoint_result = self._automatic_checkpoint(pid, timeout)
            if checkpoint_result.get("status") != "ok":
                checkpoint_result.setdefault("warnings", []).append(
                    "API batch was not dispatched because checkpointing failed"
                )
                return checkpoint_result
        result, batch = self._run_batch_slices(
            capability,
            arguments,
            pid=pid,
            confirmation_token=confirmation_token,
            timeout=timeout,
        )
        if (
            result.get("status") in {"ok", "error"}
            and isinstance(batch, dict)
            and batch.get("status") == "failed"
        ):
            failed = next((r for r in batch.get("results", []) if not r.get("ok")), {})
            result["status"] = ResultStatus.ERROR.value
            result["reason_code"] = "BATCH_CALL_FAILED"
            result["error"] = (
                f"batch stopped at call {batch.get('failed_at')} ({failed.get('function')}): "
                f"{failed.get('error')}; calls before it were applied (MD has no undo)"
            )
            result["automatic_retry_allowed"] = False
        return result

    def _run_batch_slices(
        self,
        capability: Any,
        arguments: dict[str, Any],
        *,
        pid: int | None,
        confirmation_token: str | None,
        timeout: float,
    ) -> tuple[dict[str, Any], dict[str, Any] | None]:
        """Dispatch the batch in native time slices, merging the per-slice reports."""
        from .shared.authoring_batch import _plain
        from .shared.workflow_results import project_workflow_result

        merged: dict[str, Any] | None = None
        start, seed, slices = 0, {}, 0
        while True:
            kwargs = {**arguments, "budget_ms": self.BATCH_SLICE_MS}
            if start:
                kwargs.update(start=start, seed=seed)
            operation = DispatchOperation(
                kind="workflow",
                capability_id="workflow.api_batch",
                workflow="api_batch",
                kwargs=kwargs,
            )
            result = self._dispatch_operation(
                capability,
                operation,
                pid=pid,
                confirmation_token=confirmation_token,
                timeout=timeout,
                skip_guard=True,
            )
            slices += 1
            result = project_workflow_result("api_batch", result)
            batch = result.get("result")
            if not isinstance(batch, dict) or (
                result.get("status") != "ok"
                and batch.get("status") not in {"failed", "unknown_outcome"}
            ):
                if merged is not None:
                    # Earlier slices were applied; report them with this slice's outcome.
                    result["result"] = {
                        **merged,
                        "status": "interrupted",
                        "slices": slices,
                        "next_index": start,
                    }
                    result["effect_state"] = (
                        result.get("effect_state")
                        if result.get("effect_state") not in (None, "none")
                        else "partial"
                    )
                    result["changed"] = True
                partial = result.get("result")
                return result, partial if isinstance(partial, dict) else None
            if merged is None:
                merged = {**batch}
                merged.pop("next_index", None)
                merged.pop("carry", None)
            else:
                merged["results"] = merged.get("results", []) + batch.get("results", [])
                merged["executed"] = merged.get("executed", 0) + batch.get("executed", 0)
                merged["succeeded"] = merged.get("succeeded", 0) + batch.get("succeeded", 0)
                merged["elapsed_ms"] = round(
                    merged.get("elapsed_ms", 0) + batch.get("elapsed_ms", 0), 1
                )
                merged["native_started"] = bool(
                    merged.get("native_started") or batch.get("native_started")
                )
                if merged.get("failed_at") is None:
                    merged["failed_at"] = batch.get("failed_at")
            merged["slices"] = slices
            next_index = batch.get("next_index")
            if batch.get("status") == "partial" and result.get("status") == "ok":
                carry = batch.get("carry")
                if (
                    type(next_index) is not int
                    or not start < next_index < len(arguments["calls"])
                    or next_index != start + batch.get("executed", -1)
                    or not isinstance(carry, dict)
                    or not _plain(carry)
                ):
                    result.update(
                        status="unknown_outcome",
                        effect_state="unknown",
                        reason_code="BATCH_CONTINUATION_INVALID",
                        result=merged,
                    )
                    return result, merged
                start, seed = next_index, batch.get("carry") or {}
                continue
            merged["status"] = (
                "failed" if merged.get("failed_at") is not None else batch.get("status", "ok")
            )
            if merged.get("failed_at") is not None and merged.get("native_started"):
                result["effect_state"] = (
                    "unknown" if result.get("effect_state") == "unknown" else "partial"
                )
            merged["start"] = 0
            result["result"] = merged
            if merged["status"] == "failed" and result.get("status") == "ok":
                result.update(
                    status="error", reason_code="BATCH_CALL_FAILED", automatic_retry_allowed=False
                )
            if not merged.get("native_started"):
                result["changed"] = False
                result["effect_state"] = "none"
            return result, merged

    def batch_edit(
        self,
        steps: list[dict[str, Any]],
        *,
        batch_id: str,
        pid: int | None = None,
        timeout: float = 120.0,
        confirmation_token: str | None = None,
    ) -> dict[str, Any]:
        """Apply a bounded setter batch once; repeat its ID only to observe saved progress.

        Steps require step_id, module, function, args=[index, value], expected_name.
        See batch_edit.BATCH_EDIT_APIS for the explicit permitted native functions.
        Production dispatch submits one durable broker owner for checkpoint, native
        catalog guards, setters and property readbacks. Repeating batch_id observes
        that intent. Setter pairs without qualified readback fail before mutation.
        timeout bounds preflight and each broker dispatch; observe via md_batch_get.
        """
        from .batch_edit import execute_batch

        if self.context.bridge is not None or self.context.mode != "windows_legacy":
            return self._result(
                status=ResultStatus.PRECONDITION_FAILED,
                capability_id="authoring.batch_edit",
                error="AUTHORING_RUNTIME_REQUIRED",
            )
        return execute_batch(
            self,
            steps,
            batch_id=batch_id,
            pid=pid,
            timeout=timeout,
            confirmation_token=confirmation_token,
        )

    def batch_status(self, batch_id: str, *, details: bool = False) -> dict[str, Any]:
        """Read persisted batch progress or its full native receipts without dispatch."""
        from .batch_edit import observe_batch

        return observe_batch(self, batch_id, details=details)

    def _invoke_v3(self, operation: DispatchOperation, *, pid: int | None, timeout: float):
        try:
            return self._dispatcher(pid).submit(operation, Risk.MUTATING, timeout=timeout)
        except (ValueError, LookupError, OSError, RuntimeError) as error:
            # Without a correlated transport result an exception cannot prove that
            # no preceding checkpoint/native effect happened.
            return {
                "status": "unknown_outcome",
                "capability_id": operation.capability_id,
                "request_id": self.context.new_id(),
                "changed": None,
                "transport_state": "uncertain",
                "api_outcome": "unknown",
                "effect_state": "unknown",
                "reason_code": getattr(error, "reason_code", type(error).__name__),
                "error": str(error),
                "automatic_retry_allowed": False,
            }

    def ui_invoke(
        self,
        capability_id: str,
        action: str,
        selector: dict[str, Any] | None = None,
        arguments: dict[str, Any] | None = None,
        *,
        pid: int | None = None,
        confirmation_token: str | None = None,
    ) -> dict[str, Any]:
        selector = selector or {}
        arguments = arguments or {}
        try:
            capability = self.registry.get(capability_id)
        except LookupError as error:
            return self._result(
                status=ResultStatus.PRECONDITION_FAILED,
                capability_id=capability_id,
                route=Route.UI_AUTOMATION,
                error=str(error),
            )
        from .policy import validate_ui_binding

        decision = validate_ui_binding(capability, action, selector, arguments)
        if not decision.permitted:
            return self._result(
                status=ResultStatus.PRECONDITION_FAILED,
                capability_id=capability.id,
                route=Route.UI_AUTOMATION,
                error=decision.reason_code,
            )
        payload = {"action": action, "selector": selector, "arguments": arguments}
        if capability.dependency:
            dependency = self.context.dependencies().get(capability.dependency, {})
            if dependency.get("available") is False:
                return self._result(
                    status=ResultStatus.UNAVAILABLE_DEPENDENCY,
                    capability_id=capability.id,
                    route=Route.UI_AUTOMATION,
                    result={"dependency": dependency},
                    error=str(dependency.get("reason") or "Required dependency is unavailable"),
                )
            if dependency.get("status") == ResultStatus.INPUT_REQUIRED.value:
                return self._result(
                    status=ResultStatus.INPUT_REQUIRED,
                    capability_id=capability.id,
                    route=Route.UI_AUTOMATION,
                    result={"dependency": dependency},
                    error=str(dependency.get("reason") or "Dependency requires user input"),
                    confirmation_summary=str(
                        dependency.get("required") or "Complete the dependency setup and retry"
                    ),
                )
        if capability.risk != Risk.READ_ONLY:
            # UIA has no broker-owned stage adapter. It must not race a durable
            # authoring owner or silently fall back to an unguarded UI write.
            return {
                **self._result(
                    status=ResultStatus.PRECONDITION_FAILED,
                    capability_id=capability.id,
                    route=Route.UI_AUTOMATION,
                    error="UI_AUTHORING_OWNERSHIP_ADAPTER_UNAVAILABLE",
                ),
                "reason_code": "UI_AUTHORING_OWNERSHIP_ADAPTER_UNAVAILABLE",
                "native_started": False,
                "effect_state": "none",
            }
        guarded = self._guard(capability, payload, confirmation_token)
        if guarded:
            return guarded
        try:
            ui = self.context.ui_factory(pid)
            result = ui.invoke(action, selector or capability.selector or {}, arguments)
            return self._result(
                status=ResultStatus.OK,
                capability_id=capability.id,
                route=Route.UI_AUTOMATION,
                changed=capability.risk != Risk.READ_ONLY,
                result=result,
                evidence=[
                    item
                    for item in (
                        result.get("before"),
                        result.get("dialog_before"),
                        result.get("after"),
                    )
                    if isinstance(item, dict)
                ],
                warnings=(
                    []
                    if action == "snapshot" or result.get("pixel_changed")
                    else ["No visual pixel change was detected"]
                ),
            )
        except LookupError as error:
            return self._result(
                status=ResultStatus.PRECONDITION_FAILED,
                capability_id=capability.id,
                route=Route.UI_AUTOMATION,
                error=str(error),
            )
        except Exception as error:
            return self._result(
                status=ResultStatus.ERROR,
                capability_id=capability.id,
                route=Route.UI_AUTOMATION,
                error=f"{type(error).__name__}: {error}",
            )

    def domain(
        self,
        domain: str,
        action: str,
        payload: dict[str, Any] | None = None,
        *,
        pid: int | None = None,
        confirmation_token: str | None = None,
    ) -> dict[str, Any]:
        payload = payload or {}
        if domain == "retopology" and action == "info":
            from .retopology_observation import inspect_retopology_target, retopology_availability

            if self.context.bridge is None:
                return self._result(
                    status=ResultStatus.UNAVAILABLE_DEPENDENCY,
                    capability_id="domain.retopology.info",
                    error="A live native bridge is required to inspect retopology support",
                )
            try:
                session = self.context.bridge.session(pid)
                if session._runtime_snapshot is None:
                    session.read("runtime_manifest")
                result = (
                    inspect_retopology_target(session, payload["pattern_ref"])
                    if payload.get("pattern_ref")
                    else retopology_availability(session)
                )
                return self._result(
                    status=ResultStatus.OK,
                    capability_id="domain.retopology.info",
                    result=result,
                )
            except (LookupError, ValueError, RuntimeError) as error:
                return self._result(
                    status=ResultStatus.PRECONDITION_FAILED,
                    capability_id="domain.retopology.info",
                    error=str(error),
                )
        if action == "search":
            runtime = (
                "candidate_v4"
                if getattr(self.context.bridge, "profile_version", None) == 4
                else self.context.mode
            )
            results = self.registry.search_summary(
                str(payload.get("query", "")),
                domain=domain,
                limit=int(payload.get("limit", 8)),
                runtime=runtime,
            )
            return self._result(
                status=ResultStatus.OK,
                capability_id=f"domain.{domain}.search",
                result=results,
            )
        if action == "execute":
            cap_id = str(payload.get("capability_id", ""))
            capability = self.registry.get(cap_id)
            if capability.domain != domain:
                raise ValueError(f"{cap_id} belongs to {capability.domain}, not {domain}")
            if capability.route == Route.PYTHON_API:
                return self.api_invoke(
                    capability.module or "",
                    capability.function or "",
                    payload.get("args", []),
                    payload.get("kwargs", {}),
                    pid=pid,
                    confirmation_token=confirmation_token,
                    timeout=float(payload.get("timeout", 120.0)),
                )
            if capability.route == Route.UI_AUTOMATION:
                return self.ui_invoke(
                    capability.id,
                    str(payload.get("ui_action", "click")),
                    payload.get("selector", {}),
                    payload.get("arguments", {}),
                    pid=pid,
                    confirmation_token=confirmation_token,
                )
            raise ValueError(f"Use the workflow alias for {capability.id}")
        alias = DOMAIN_ALIASES.get(domain, {}).get(action)
        if not alias:
            suggestions = list(DOMAIN_ACTIONS.get(domain, ("execute", "search")))
            return self._result(
                status=ResultStatus.PRECONDITION_FAILED,
                capability_id=f"domain.{domain}.{action}",
                error=f"Unknown domain action. Available actions: {suggestions}",
            )
        workflow = alias.removeprefix("workflow.")
        return self.workflow(
            workflow,
            payload,
            pid=pid,
            confirmation_token=confirmation_token,
            timeout=float(payload.get("timeout", 120.0)),
        )

    def pattern_from_image(
        self,
        action: str,
        payload: dict[str, Any] | None = None,
        *,
        pid: int | None = None,
        confirmation_token: str | None = None,
    ) -> dict[str, Any]:
        payload = payload or {}
        capability_id = f"pattern.image.{action}"
        try:
            if action == "analyze":
                provider = str(payload.get("provider", "client_schema"))
                if provider not in {"client_schema", "rest_vision", "md_ai"}:
                    raise ValueError("provider must be client_schema, rest_vision, or md_ai")
                record = self.pattern_drafts.create_request(
                    str(payload.get("image_path", "")), provider
                )
                handoff = {
                    **record,
                    "analysis_schema": analysis_schema(),
                    "next_action": "accept_analysis",
                    "provider_instructions": (
                        "Return PatternDraftV1 JSON. Mark observed and inferred geometry "
                        "separately and include confidence for hidden panels."
                    ),
                }
                return self._result(
                    status=ResultStatus.INPUT_REQUIRED,
                    capability_id=capability_id,
                    result=handoff,
                    artifacts=[
                        {
                            "type": "image",
                            "path": record["normalized_image"],
                            "sha256": record["normalized_sha256"],
                        }
                    ],
                    confirmation_summary=(
                        "Analyze the normalized image, then submit provider-neutral "
                        "PatternDraftV1 using action=accept_analysis."
                    ),
                )
            if action == "accept_analysis":
                draft_id = str(payload.get("draft_id", ""))
                draft = self.pattern_drafts.accept(draft_id, dict(payload.get("draft", {})))
                return self._result(
                    status=ResultStatus.OK,
                    capability_id=capability_id,
                    result={"draft_id": draft_id, "draft": draft.model_dump(mode="json")},
                )
            if action == "preview":
                draft_id = str(payload.get("draft_id", ""))
                draft = self.pattern_drafts.load(draft_id)
                measurements = {
                    str(key): float(value)
                    for key, value in dict(payload.get("avatar_measurements", {})).items()
                }
                scaled = scale_draft(draft, measurements)
                scaled_path = self.pattern_drafts.save_scaled(draft_id, scaled)
                artifacts = self.pattern_drafts.preview(draft_id, scaled)
                artifacts.append(
                    {
                        "type": "json",
                        "path": str(scaled_path),
                        "sha256": self.pattern_drafts.record(draft_id)["scaled_sha256"],
                    }
                )
                low_confidence = [
                    panel["name"] for panel in scaled["panels"] if panel["confidence"] < 0.6
                ]
                warnings = list(scaled.get("warnings", []))
                if low_confidence:
                    warnings.append(
                        "Low-confidence panels require review: " + ", ".join(low_confidence)
                    )
                return self._result(
                    status=ResultStatus.OK,
                    capability_id=capability_id,
                    result={"draft_id": draft_id, "scaled": scaled},
                    artifacts=artifacts,
                    warnings=warnings,
                )
            if action == "commit":
                draft_id = str(payload.get("draft_id", ""))
                record = self.pattern_drafts.record(draft_id)
                capability = Capability(
                    id=capability_id,
                    title="Commit Image Pattern Draft",
                    domain="pattern",
                    route=Route.WORKFLOW,
                    risk=Risk.DESTRUCTIVE,
                )
                guard_arguments = {
                    "draft_id": draft_id,
                    "scaled_sha256": record.get("scaled_sha256"),
                    "pid": pid,
                }
                guarded = self._guard(capability, guard_arguments, confirmation_token)
                if guarded:
                    guarded["confirmation_summary"] = (
                        "Create the reviewed pattern panels, internal lines, and seams in the "
                        "selected Marvelous Designer instance. Existing patterns are preserved."
                    )
                    return guarded
                # The confirmation is resolved before the preview is re-read, so a replayed token
                # asks for a fresh one-time confirmation instead of reporting the previous commit's
                # stale preview (the guard is the outer boundary, not the draft state machine).
                scaled = self.pattern_drafts.load_scaled(draft_id)
                checkpoint = self._automatic_checkpoint(pid, 120.0)
                if checkpoint.get("status") != "ok":
                    return checkpoint
                result = self.workflow(
                    "commit_pattern_draft",
                    {"draft": scaled},
                    pid=pid,
                    timeout=float(payload.get("timeout", 120.0)),
                    risk=Risk.MUTATING,
                )
                if result.get("status") == "ok":
                    committed = (
                        result.get("result") if isinstance(result.get("result"), dict) else {}
                    )
                    committed["checkpoint"] = checkpoint.get("result")
                    result["result"] = committed
                    self.pattern_drafts.mark_committed(draft_id, committed)
                return result
            if action == "status":
                draft_id = str(payload.get("draft_id", ""))
                return self._result(
                    status=ResultStatus.OK,
                    capability_id=capability_id,
                    result=self.pattern_drafts.record(draft_id),
                )
            raise ValueError("action must be analyze, accept_analysis, preview, commit, or status")
        except (LookupError, OSError, ValueError) as error:
            return self._result(
                status=ResultStatus.PRECONDITION_FAILED,
                capability_id=capability_id,
                error=str(error),
            )

    def transaction_begin(self, pid: int | None = None) -> dict[str, Any]:
        if self.context.bridge is not None:
            return self.context.bridge.transactions.begin(pid)
        active = self.active_transaction()
        if active:
            return self._result(
                status=ResultStatus.PRECONDITION_FAILED,
                capability_id="transaction.begin",
                error="A transaction is already active",
            )
        from .shared.pump_protocol import process_start_time

        try:
            target = self._dispatcher(pid).pid
            started = process_start_time(target)
        except (OSError, ValueError, RuntimeError, LookupError) as error:
            return self._result(
                status=ResultStatus.PRECONDITION_FAILED,
                capability_id="transaction.begin",
                error=str(error),
            )
        checkpoint = self._automatic_checkpoint(target, 120.0)
        if checkpoint.get("status") != "ok":
            return checkpoint
        result = checkpoint.get("result") if isinstance(checkpoint.get("result"), dict) else {}
        transaction = self.transactions.begin(
            checkpoint_path=str(result.get("path") or ""),
            scene_fingerprint=checkpoint.get("scene_fingerprint"),
            target_pid=target,
            process_start_time=started,
        )
        return self._result(
            status=ResultStatus.OK,
            capability_id="transaction.begin",
            changed=True,
            result=transaction.model_dump(mode="json"),
        )

    def transaction_commit(self, transaction_id: str) -> dict[str, Any]:
        if self.context.bridge is not None:
            return self.context.bridge.transactions.commit(transaction_id)
        try:
            transaction = self.transactions.set_status(transaction_id, "committed")
            return self._result(
                status=ResultStatus.OK,
                capability_id="transaction.commit",
                changed=True,
                result=transaction.model_dump(mode="json"),
            )
        except Exception as error:
            return self._result(
                status=ResultStatus.ERROR,
                capability_id="transaction.commit",
                error=str(error),
            )

    def transaction_recover(
        self,
        transaction_id: str,
        action: str = "inspect",
        *,
        preparation: dict[str, Any] | None = None,
        confirmation_token: str | None = None,
    ) -> dict[str, Any]:
        if self.context.bridge is None:
            return self._result(
                status=ResultStatus.PRECONDITION_FAILED,
                capability_id="transaction.recover",
                error="V3_BRIDGE_REQUIRED",
            )
        transactions = self.context.bridge.transactions
        try:
            if action == "inspect":
                return transactions.inspect_recovery(transaction_id)
            if action not in {"commit", "rollback"}:
                raise ValueError("TRANSACTION_RECOVERY_ACTION_INVALID")
            if preparation is None:
                if confirmation_token is not None:
                    raise ValueError("TRANSACTION_RECOVERY_PREPARATION_REQUIRED")
                preparation = transactions.prepare_recovery(transaction_id, action)
            from .shared.codec import verify

            if not isinstance(preparation, dict) or not verify(
                preparation, self.context.bridge.secret
            ):
                raise ValueError("TRANSACTION_RECOVERY_PREPARATION_INVALID")
            if (
                preparation.get("transaction_id") != transaction_id
                or preparation.get("action") != action
            ):
                raise ValueError("TRANSACTION_RECOVERY_PREPARATION_MISMATCH")
        except (ValueError, RuntimeError, OSError, LookupError) as error:
            return self._result(
                status=ResultStatus.PRECONDITION_FAILED,
                capability_id="transaction.recover",
                error=str(error),
            )
        capability = Capability(
            id="transaction.recover",
            title="Recover interrupted transaction",
            domain="project",
            route=Route.WORKFLOW,
            risk=Risk.DESTRUCTIVE,
        )
        guarded = self._guard(capability, {"preparation": preparation}, confirmation_token)
        if guarded:
            guarded["preparation"] = preparation
            return guarded
        try:
            return transactions.apply_recovery(
                transaction_id,
                preparation,
                recovery_acknowledgement=self.context.new_id(),
            )
        except (ValueError, RuntimeError, OSError, LookupError) as error:
            result = self._result(
                status=ResultStatus.UNKNOWN_OUTCOME, capability_id=capability.id, error=str(error)
            )
            result.update(changed=None, automatic_retry_allowed=False)
            return result

    def transaction_rollback(
        self,
        transaction_id: str,
        *,
        pid: int | None = None,
        confirmation_token: str | None = None,
    ) -> dict[str, Any]:
        if self.context.bridge is not None:
            return self.context.bridge.transactions.rollback(transaction_id, pid)
        try:
            transaction = self.transactions.get(transaction_id)
        except Exception as error:
            return self._result(
                status=ResultStatus.ERROR,
                capability_id="transaction.rollback",
                error=str(error),
            )
        capability = Capability(
            id="transaction.rollback",
            title="Rollback Marvelous Designer transaction",
            domain="project",
            route=Route.WORKFLOW,
            risk=Risk.DESTRUCTIVE,
        )
        arguments = {
            "transaction_id": transaction_id,
            "checkpoint_path": transaction.checkpoint_path,
        }
        guarded = self._guard(
            capability, arguments, confirmation_token, pid=pid, authoring_scope=True
        )
        if guarded:
            return guarded
        if not transaction.checkpoint_path or not Path(transaction.checkpoint_path).exists():
            return self._result(
                status=ResultStatus.PRECONDITION_FAILED,
                capability_id=capability.id,
                error="Transaction checkpoint is missing",
            )
        if isinstance(self._dispatcher(pid), DispatcherClient):
            operation = DispatchOperation(
                kind="workflow",
                capability_id="workflow.open_project",
                workflow="open_project",
                kwargs={"path": transaction.checkpoint_path},
            )
            loaded = self.authoring_submission(
                {"operations": [operation.model_dump(mode="json")]},
                capability=capability,
                pid=pid,
                confirmation_token=confirmation_token,
                confirmation_arguments=arguments,
                timeout=120.0,
                checkpoint=False,
            )
        else:
            loaded = self.workflow(
                "open_project",
                {"path": transaction.checkpoint_path},
                pid=pid,
                timeout=120.0,
                checkpoint=False,
                skip_guard=True,
            )
        if loaded.get("status") == "ok":
            self.transactions.set_status(transaction_id, "rolled_back")
        return loaded
