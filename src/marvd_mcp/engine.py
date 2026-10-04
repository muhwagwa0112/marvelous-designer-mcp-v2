from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

from .config import CHECKPOINTS_DIR, PLUGIN_TITLE, PUBLIC_PLUGIN_SETTINGS, ensure_state_dirs
from .ipc import DispatcherClient
from .jobs import JobStore
from .manifest import CapabilityRegistry
from .models import (
    Capability,
    CommonResult,
    DispatchOperation,
    ResultStatus,
    Risk,
    Route,
)
from .path_policy import analyze_output_path
from .process import dependency_status, find_md_instances, launch_md
from .security import ConfirmationStore
from .transactions import TransactionStore
from .ui import UIAutomation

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

API_ALIASES = {
    ("pattern_api", "GetPatternSize"): ("pattern_api", "GetPatternCount"),
}

READ_ONLY_WORKFLOWS = {"ping", "scene_info", "runtime_manifest", "list_patterns", "list_fabrics"}
# These replace the open scene, so unsaved work is lost without a checkpoint.
SCENE_REPLACING_WORKFLOWS = {"new_project", "open_project"}
# These actions can reach any control in the window, whatever capability they are filed under.
GESTURE_ACTIONS = {"hotkey", "pointer_click", "pointer_drag"}
SNAPSHOT_ONLY_CAPABILITIES = {"ui.catalog", "ui.snapshot"}


class Engine:
    def __init__(self) -> None:
        ensure_state_dirs()
        self.registry = CapabilityRegistry()
        self.confirmations = ConfirmationStore()
        self.transactions = TransactionStore()
        self.jobs = JobStore()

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

    @staticmethod
    def _plugin_registration() -> dict[str, Any]:
        try:
            import json

            settings = json.loads(PUBLIC_PLUGIN_SETTINGS.read_text(encoding="utf-8-sig"))
            entries = settings.get("plugins", [])
            match = next(
                (entry for entry in entries if entry.get("m_PlugInTitle") == PLUGIN_TITLE), None
            )
            return {"registered": match is not None, "entry": match}
        except Exception as error:
            return {"registered": False, "error": str(error)}

    def status(self) -> dict[str, Any]:
        return self._result(
            status=ResultStatus.OK,
            capability_id="local.status",
            result={
                "instances": find_md_instances(),
                "dependencies": dependency_status(),
                "dispatcher": self._plugin_registration(),
                "coverage": self.registry.coverage(),
                "transaction": (
                    self.transactions.active().model_dump(mode="json")
                    if self.transactions.active()
                    else None
                ),
            },
        )

    def app(self, action: str) -> dict[str, Any]:
        if action == "status":
            return self.status()
        if action == "launch":
            try:
                return self._result(
                    status=ResultStatus.OK,
                    capability_id="local.app.launch",
                    changed=True,
                    result=launch_md(),
                )
            except Exception as error:
                return self._result(
                    status=ResultStatus.ERROR,
                    capability_id="local.app.launch",
                    changed=False,
                    error=str(error),
                )
        raise ValueError(f"Unknown app action: {action}")

    def _dispatcher(self, pid: int | None) -> DispatcherClient:
        ui = UIAutomation(pid)
        return DispatcherClient(trigger=ui.invoke_dispatcher)

    def _guard(
        self,
        capability: Capability,
        arguments: dict[str, Any],
        confirmation_token: str | None,
    ) -> dict[str, Any] | None:
        if capability.risk not in {Risk.DESTRUCTIVE, Risk.EXTERNAL}:
            return None
        if confirmation_token and self.confirmations.consume(
            confirmation_token, capability.id, arguments
        ):
            return None
        summary = (
            f"{capability.title} may be {capability.risk.value}; "
            "review its arguments and repeat with the one-time confirmation token."
        )
        confirmation = self.confirmations.issue(capability.id, arguments, summary)
        return self._result(
            status=ResultStatus.INPUT_REQUIRED,
            capability_id=capability.id,
            route=capability.route,
            result={"expires_at": confirmation.expires_at, "arguments": arguments},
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
    ) -> dict[str, Any]:
        try:
            return self._dispatcher(pid).submit(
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
            return self._result(
                status=ResultStatus.ERROR,
                capability_id=capability.id,
                route=capability.route,
                error=f"{type(error).__name__}: {error}",
            )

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
        checkpoint: bool = True,
        skip_guard: bool = False,
        dispatch_kwargs: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        arguments = arguments or {}
        if workflow in READ_ONLY_WORKFLOWS:
            default_risk = Risk.READ_ONLY
        elif workflow in SCENE_REPLACING_WORKFLOWS:
            default_risk = Risk.DESTRUCTIVE
        else:
            default_risk = Risk.MUTATING
        capability = self._workflow_capability(workflow, risk or default_risk)
        if workflow in {"checkpoint", "save_project"} and arguments.get("path"):
            path_decision = analyze_output_path("ExportZPrj", [arguments["path"]], {})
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
            )
            if guarded:
                return guarded
        if (
            workflow in SCENE_REPLACING_WORKFLOWS
            and checkpoint
            and self.transactions.active() is None
        ):
            checkpoint_result = self._automatic_checkpoint(pid, timeout)
            if checkpoint_result.get("status") != "ok":
                checkpoint_result.setdefault("warnings", []).append(
                    f"Original operation {capability.id} was not dispatched "
                    "because checkpointing failed"
                )
                return checkpoint_result
        if dispatch_kwargs:
            # Per-dispatch values (such as a fresh callback id) stay out of the confirmed hash.
            operation = operation.model_copy(update={"kwargs": {**arguments, **dispatch_kwargs}})
        result = self._dispatch_operation(
            capability,
            operation,
            pid=pid,
            confirmation_token=confirmation_token,
            timeout=timeout,
        )
        if workflow == "runtime_manifest" and result.get("status") == "ok":
            runtime = result.get("result")
            if isinstance(runtime, dict):
                self.registry.save_runtime(runtime)
                result["coverage"] = self.registry.coverage()
        return result

    def _automatic_checkpoint(self, pid: int | None, timeout: float) -> dict[str, Any]:
        CHECKPOINTS_DIR.mkdir(parents=True, exist_ok=True)
        path = CHECKPOINTS_DIR / f"auto-{uuid.uuid4()}.zprj"
        return self.workflow("checkpoint", {"path": str(path)}, pid=pid, timeout=timeout)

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
        checkpoint: bool = True,
    ) -> dict[str, Any]:
        cap_id = f"api.{module}.{function}"
        try:
            capability = self.registry.get(cap_id)
        except LookupError as error:
            return self._result(
                status=ResultStatus.PRECONDITION_FAILED,
                capability_id=cap_id,
                route=Route.PYTHON_API,
                error=f"{error}; run workflow.runtime_manifest or update the official manifest",
            )
        if capability.state.value == "unavailable_dependency":
            return self._result(
                status=ResultStatus.UNAVAILABLE_DEPENDENCY,
                capability_id=capability.id,
                route=capability.route,
                error=f"Capability is unavailable in the current runtime: {capability.title}",
            )
        arguments = {"args": args or [], "kwargs": kwargs or {}}
        path_decision = analyze_output_path(function, args or [], kwargs or {})
        if path_decision.error:
            return self._result(
                status=ResultStatus.PRECONDITION_FAILED,
                capability_id=capability.id,
                route=capability.route,
                error=path_decision.error,
            )
        if path_decision.requires_confirmation:
            capability = capability.model_copy(update={"risk": Risk.DESTRUCTIVE})
            arguments["path_policy_reason"] = path_decision.reason
        guarded = self._guard(capability, arguments, confirmation_token)
        if guarded:
            return guarded
        if (
            capability.risk in {Risk.MUTATING, Risk.DESTRUCTIVE}
            and checkpoint
            and self.transactions.active() is None
        ):
            checkpoint_result = self._automatic_checkpoint(pid, timeout)
            if checkpoint_result.get("status") != "ok":
                checkpoint_result.setdefault("warnings", []).append(
                    f"Original operation {capability.id} was not dispatched "
                    "because checkpointing failed"
                )
                return checkpoint_result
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
        )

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
        if capability.id in SNAPSHOT_ONLY_CAPABILITIES and action != "snapshot":
            return self._result(
                status=ResultStatus.PRECONDITION_FAILED,
                capability_id=capability.id,
                route=Route.UI_AUTOMATION,
                error=f"{capability.id} only supports action=snapshot",
            )
        payload = {"action": action, "selector": selector, "arguments": arguments}
        if capability.dependency:
            dependency = dependency_status().get(capability.dependency, {})
            if dependency.get("available") is False:
                return self._result(
                    status=ResultStatus.UNAVAILABLE_DEPENDENCY,
                    capability_id=capability.id,
                    route=Route.UI_AUTOMATION,
                    result={"dependency": dependency},
                    error=str(dependency.get("reason") or "Required dependency is unavailable"),
                )
            if dependency.get("status") == ResultStatus.INPUT_REQUIRED.value and not arguments.get(
                "dependency_ready"
            ):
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
        escalation = None
        if action in GESTURE_ACTIONS:
            escalation = f"{action} can reach any control in the Marvelous Designer window"
        elif selector and selector != (capability.selector or {}):
            escalation = "caller-supplied selector replaces the catalogued control"
        if escalation and capability.risk not in {Risk.DESTRUCTIVE, Risk.EXTERNAL}:
            capability = capability.model_copy(update={"risk": Risk.DESTRUCTIVE})
            payload["risk_escalation"] = escalation
        guarded = self._guard(capability, payload, confirmation_token)
        if guarded:
            return guarded
        try:
            ui = UIAutomation(pid)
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
        if action == "search":
            results = self.registry.search(
                str(payload.get("query", "")), domain=domain, limit=int(payload.get("limit", 100))
            )
            return self._result(
                status=ResultStatus.OK,
                capability_id=f"domain.{domain}.search",
                result=[item.model_dump(mode="json") for item in results],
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
            suggestions = sorted(DOMAIN_ALIASES.get(domain, {})) + ["search", "execute"]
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

    def transaction_begin(self, pid: int | None = None) -> dict[str, Any]:
        if self.transactions.active():
            return self._result(
                status=ResultStatus.PRECONDITION_FAILED,
                capability_id="transaction.begin",
                error="A transaction is already active",
            )
        checkpoint = self._automatic_checkpoint(pid, 120.0)
        if checkpoint.get("status") != "ok":
            return checkpoint
        result = checkpoint.get("result") if isinstance(checkpoint.get("result"), dict) else {}
        transaction = self.transactions.begin(
            checkpoint_path=str(result.get("path") or ""),
            scene_fingerprint=checkpoint.get("scene_fingerprint"),
        )
        return self._result(
            status=ResultStatus.OK,
            capability_id="transaction.begin",
            changed=True,
            result=transaction.model_dump(mode="json"),
        )

    def transaction_commit(self, transaction_id: str) -> dict[str, Any]:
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

    def transaction_rollback(
        self,
        transaction_id: str,
        *,
        pid: int | None = None,
        confirmation_token: str | None = None,
    ) -> dict[str, Any]:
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
        guarded = self._guard(capability, arguments, confirmation_token)
        if guarded:
            return guarded
        if not transaction.checkpoint_path or not Path(transaction.checkpoint_path).exists():
            return self._result(
                status=ResultStatus.PRECONDITION_FAILED,
                capability_id=capability.id,
                error="Transaction checkpoint is missing",
            )
        # The rollback token above already confirmed replacing the scene with the checkpoint.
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
