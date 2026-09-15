from __future__ import annotations

import hashlib
import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Literal

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

from .atomic import read_json
from .config import CALLBACKS_DIR, EVIDENCE_DIR, SERVER_NAME, STATE_ROOT
from .callbacks import CallbackSubmissionStore, submit_callback
from .planning import compile_edit_plan
from .engine import Engine
from .manifest import infer_domain, infer_risk
from .marshalling import audit_marshalling_contract
from .models import Capability, CapabilityState, Risk, Route
from .process import dependency_status
from .security import load_or_create_secret, verify_mapping
from .verification import CapabilityVerificationStore

INSTRUCTIONS = (
    "Local guarded control for Marvelous Designer. Search or describe capabilities before "
    "invoking unfamiliar actions. Read-only calls run directly; destructive, external, "
    "CONNECT, AI, and GoZ actions return input_required and a one-time confirmation token. "
    "Never retry unknown_outcome mutations automatically. Use transactions for multi-step edits. "
    "Authentication and external publishing remain user-controlled."
)

mcp = FastMCP(SERVER_NAME, instructions=INSTRUCTIONS, log_level="WARNING")
engine = Engine()
executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="marvd-job")

READ_ONLY = ToolAnnotations(
    readOnlyHint=True,
    destructiveHint=False,
    idempotentHint=True,
    openWorldHint=False,
)
MUTATING = ToolAnnotations(
    readOnlyHint=False,
    destructiveHint=False,
    idempotentHint=False,
    openWorldHint=False,
)
GUARDED = ToolAnnotations(
    readOnlyHint=False,
    destructiveHint=True,
    idempotentHint=False,
    openWorldHint=True,
)

DomainAction = Literal[
    "search",
    "execute",
    "list",
    "info",
    "new",
    "open",
    "save",
    "checkpoint",
    "runtime_manifest",
]
UIAction = Literal[
    "snapshot", "click", "toggle", "set_value", "hotkey", "pointer_click", "pointer_drag"
]
ACTIONABLE_CONTROL_TYPES = {
    "Button",
    "CheckBox",
    "ComboBox",
    "DataItem",
    "Edit",
    "Hyperlink",
    "ListItem",
    "MenuItem",
    "RadioButton",
    "Slider",
    "Spinner",
    "TabItem",
    "TreeItem",
}


@mcp.tool(annotations=READ_ONLY, structured_output=True)
def md_status() -> dict[str, Any]:
    """Return running MD instances, dispatcher registration, dependencies, and coverage."""
    return engine.status()


@mcp.tool(annotations=MUTATING, structured_output=True)
def md_app(action: Literal["status", "launch"] = "status") -> dict[str, Any]:
    """Inspect or explicitly launch the installed Marvelous Designer application."""
    return engine.app(action)


@mcp.tool(annotations=READ_ONLY, structured_output=True)
def md_dependency_status() -> dict[str, Any]:
    """Report local MD, ZBrush/GoZ, Blender, scanner, and cloud dependency availability."""
    return dependency_status()


@mcp.tool(annotations=READ_ONLY, structured_output=True)
def md_capability_search(
    query: str = "",
    domain: str | None = None,
    route: Literal["python_api", "ui_automation", "workflow", "local"] | None = None,
    state: Literal["present", "adapted", "version_changed", "conditional", "unavailable_dependency"]
    | None = None,
    limit: int = 100,
) -> dict[str, Any]:
    """Search the documented, runtime-discovered, workflow, and UI capability catalog."""
    results = engine.registry.search(
        query,
        domain=domain,
        route=Route(route) if route else None,
        state=CapabilityState(state) if state else None,
        limit=limit,
    )
    return {
        "count": len(results),
        "capabilities": [item.model_dump(mode="json") for item in results],
    }


@mcp.tool(annotations=READ_ONLY, structured_output=True)
def md_capability_describe(capability_id: str) -> dict[str, Any]:
    """Return the route, risk, signatures, selectors, and availability of one capability."""
    try:
        return engine.registry.get(capability_id).model_dump(mode="json")
    except LookupError as error:
        return {
            "status": "precondition_failed",
            "capability_id": capability_id,
            "error": str(error),
        }


@mcp.tool(annotations=READ_ONLY, structured_output=True)
def md_coverage_report() -> dict[str, Any]:
    """Return classification counts and the strict no-unclassified coverage gate."""
    return {
        **engine.registry.coverage(),
        "marshalling": audit_marshalling_contract(),
    }


@mcp.tool(annotations=GUARDED, structured_output=True)
def md_api_invoke(
    module: Literal[
        "export_api", "import_api", "pattern_api", "fabric_api", "utility_api", "rest_api"
    ],
    function: str,
    args: list[Any] | None = None,
    kwargs: dict[str, Any] | None = None,
    pid: int | None = None,
    confirmation_token: str | None = None,
    timeout: float = 120.0,
    checkpoint: bool = True,
) -> dict[str, Any]:
    """Invoke one runtime-catalogued MD API callable; arbitrary Python is never accepted."""
    return engine.api_invoke(
        module,
        function,
        args,
        kwargs,
        pid=pid,
        confirmation_token=confirmation_token,
        timeout=timeout,
        checkpoint=checkpoint,
    )


@mcp.tool(annotations=GUARDED, structured_output=True)
def md_ui_invoke(
    capability_id: str,
    action: UIAction,
    selector: dict[str, Any] | None = None,
    arguments: dict[str, Any] | None = None,
    pid: int | None = None,
    confirmation_token: str | None = None,
) -> dict[str, Any]:
    """Invoke a catalogued MD UI control or explicit normalized canvas gesture with evidence."""
    return engine.ui_invoke(
        capability_id,
        action,
        selector,
        arguments,
        pid=pid,
        confirmation_token=confirmation_token,
    )


def _run_job(
    job_id: str,
    workflow: str,
    arguments: dict[str, Any],
    pid: int | None,
    confirmation_token: str | None,
    timeout: float,
) -> None:
    if not engine.jobs.start(job_id):
        return
    try:
        result = engine.workflow(
            workflow, arguments, pid=pid,
            confirmation_token=confirmation_token, timeout=timeout,
        )
    except Exception as error:
        result = {"status": "unknown_outcome", "effect_state": "unknown",
                  "error": f"Workflow interrupted: {type(error).__name__}"}
    engine.jobs.complete(job_id, result)


def _monitor_callback(job_id: str, callback_id: str, timeout: float) -> None:
    path = CALLBACKS_DIR / f"{callback_id}.json"
    try:
        secret = load_or_create_secret()
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            job = engine.jobs.get(job_id)
            value = read_json(path)
            if value is not None:
                if (not isinstance(value, dict) or not verify_mapping(value, secret)
                        or value.get("callback_id") != callback_id):
                    raise ValueError("Callback signature or identity rejected")
                if value.get("status") != "working":
                    value.pop("signature", None)
                    engine.jobs.complete(job_id, value)
                    return
            if job.cancel_requested:
                engine.jobs.complete(job_id, {
                    "status": "unknown_outcome", "callback_id": callback_id,
                    "error": "Observation cancelled; remote request was NOT cancelled",
                })
                return
            time.sleep(min(0.1, max(0.0, deadline - time.monotonic())))
        engine.jobs.complete(job_id, {
            "status": "unknown_outcome", "callback_id": callback_id,
            "error": "REST callback did not complete before its deadline",
        })
    except Exception as error:
        engine.jobs.complete(job_id, {
            "status": "unknown_outcome", "callback_id": callback_id,
            "error": f"Callback observation failed: {type(error).__name__}",
        })


@mcp.tool(annotations=GUARDED, structured_output=True)
def md_workflow_execute(
    workflow: Literal[
        "ping",
        "scene_info",
        "runtime_manifest",
        "checkpoint",
        "new_project",
        "open_project",
        "save_project",
        "list_patterns",
        "list_fabrics",
        "rest_callback_request",
        "rest_callback_multi_request",
    ],
    arguments: dict[str, Any] | None = None,
    pid: int | None = None,
    confirmation_token: str | None = None,
    timeout: float = 120.0,
    as_job: bool = False,
    prepared_action_id: str | None = None,
) -> dict[str, Any]:
    """Execute a vetted multi-call workflow, optionally returning a durable local job handle."""
    arguments = arguments or {}
    if workflow in {"rest_callback_request", "rest_callback_multi_request"}:
        if not as_job:
            return {
                "status": "precondition_failed",
                "error": "REST callback workflows require as_job=true",
            }
        return submit_callback(
            engine=engine,
            store=CallbackSubmissionStore(STATE_ROOT / "prepared-callbacks.sqlite3"),
            workflow=workflow, arguments=arguments, pid=pid, timeout=timeout,
            confirmation_token=confirmation_token, prepared_action_id=prepared_action_id,
            executor=executor, monitor=_monitor_callback, external_risk=Risk.EXTERNAL,
        )
    if prepared_action_id is not None:
        return {"status": "precondition_failed", "error": "prepared_action_id is REST-only"}
    if not as_job:
        return engine.workflow(
            workflow,
            arguments,
            pid=pid,
            confirmation_token=confirmation_token,
            timeout=timeout,
        )
    job = engine.jobs.create(f"workflow.{workflow}")
    executor.submit(
        _run_job,
        job.id,
        workflow,
        arguments,
        pid,
        confirmation_token,
        timeout,
    )
    return {"status": "working", "job": job.model_dump(mode="json")}


@mcp.tool(annotations=READ_ONLY, structured_output=True)
def md_edit_plan(
    snapshot: dict[str, Any],
    edits: list[dict[str, Any]],
    output_path: str | None = None,
) -> dict[str, Any]:
    """Compile rename/fabric/save steps from supplied data. Does not execute or approve them."""
    try:
        return compile_edit_plan(snapshot, edits, output_path=output_path)
    except (TypeError, ValueError) as error:
        return {"status": "precondition_failed", "error": str(error)}


@mcp.tool(annotations=READ_ONLY, structured_output=True)
def md_ui_catalog(
    pid: int | None = None,
    persist: bool = False,
    include_menus: bool = False,
) -> dict[str, Any]:
    """Enumerate visible UIA controls; optionally merge them into the runtime capability catalog."""
    from .ui import UIAutomation

    controls = UIAutomation(pid).catalog(include_menus=include_menus)
    capabilities: list[dict[str, Any]] = []
    seen: set[str] = set()
    for control in controls:
        title = str(control.get("title", ""))
        auto_id = str(control.get("automation_id", ""))
        control_type = str(control.get("control_type", ""))
        if control_type not in ACTIONABLE_CONTROL_TYPES:
            continue
        selector_id = auto_id.rsplit(".", 1)[-1]
        basis = f"{title}|{auto_id}|{control_type}"
        digest = hashlib.sha256(basis.encode("utf-8")).hexdigest()[:12]
        cap_id = f"ui.runtime.{digest}"
        if cap_id in seen:
            continue
        seen.add(cap_id)
        name = title or auto_id or control_type
        capability = Capability(
            id=cap_id,
            title=name,
            domain=infer_domain(name, selector_id),
            route=Route.UI_AUTOMATION,
            risk=infer_risk(name, selector_id),
            state=CapabilityState.PRESENT,
            selector={
                "title": title or None,
                "automation_id": auto_id or None,
                "control_type": control_type or None,
            },
        )
        capabilities.append(capability.model_dump(mode="json"))
    if persist:
        engine.registry.save_runtime_ui(capabilities, controls)
        evidence_path = str(engine.registry.runtime_ui_path)
        verification = CapabilityVerificationStore()
        verified: dict[str, dict[str, Any]] = {
            item["id"]: {
                "status": "selector_verified",
                "evidence": evidence_path,
                "details": {"source": "runtime_uia_catalog"},
            }
            for item in capabilities
        }
        for capability in engine.registry.all():
            if capability.route != Route.UI_AUTOMATION or not capability.selector:
                continue
            selector = capability.selector
            for control in controls:
                title_matches = not selector.get("title") or control.get("title") == selector.get(
                    "title"
                )
                auto_id = str(control.get("automation_id", ""))
                selector_auto_id = selector.get("automation_id")
                auto_matches = (
                    not selector_auto_id
                    or auto_id == selector_auto_id
                    or auto_id.endswith(f".{selector_auto_id}")
                )
                type_matches = not selector.get("control_type") or control.get(
                    "control_type"
                ) == selector.get("control_type")
                if title_matches and auto_matches and type_matches:
                    verified[capability.id] = {
                        "status": "selector_verified",
                        "evidence": evidence_path,
                        "details": {"source": "static_selector_match"},
                    }
                    break
        verification.mark_many(verified)
    return {"controls": controls, "capabilities": capabilities, "persisted": persist}


@mcp.tool(annotations=MUTATING, structured_output=True)
def md_transaction_begin(pid: int | None = None) -> dict[str, Any]:
    """Create one guarded project checkpoint and begin a multi-step edit transaction."""
    return engine.transaction_begin(pid)


@mcp.tool(annotations=MUTATING, structured_output=True)
def md_transaction_commit(transaction_id: str) -> dict[str, Any]:
    """Commit an active transaction while retaining its checkpoint as recovery evidence."""
    return engine.transaction_commit(transaction_id)


@mcp.tool(annotations=GUARDED, structured_output=True)
def md_transaction_rollback(
    transaction_id: str,
    pid: int | None = None,
    confirmation_token: str | None = None,
) -> dict[str, Any]:
    """Reload a transaction checkpoint after one-time destructive confirmation."""
    return engine.transaction_rollback(
        transaction_id,
        pid=pid,
        confirmation_token=confirmation_token,
    )


@mcp.tool(annotations=READ_ONLY, structured_output=True)
def md_job_get(job_id: str) -> dict[str, Any]:
    """Return durable state and result for a long-running local job."""
    try:
        return engine.jobs.get(job_id).model_dump(mode="json")
    except Exception as error:
        return {"status": "precondition_failed", "job_id": job_id, "error": str(error)}


@mcp.tool(annotations=MUTATING, structured_output=True)
def md_job_cancel(job_id: str) -> dict[str, Any]:
    """Request cooperative cancellation; an in-flight MD call is never force-terminated."""
    try:
        return engine.jobs.cancel(job_id).model_dump(mode="json")
    except Exception as error:
        return {"status": "precondition_failed", "job_id": job_id, "error": str(error)}


def _make_domain_tool(domain: str):
    def domain_tool(
        action: DomainAction,
        payload: dict[str, Any] | None = None,
        pid: int | None = None,
        confirmation_token: str | None = None,
    ) -> dict[str, Any]:
        return engine.domain(
            domain,
            action,
            payload,
            pid=pid,
            confirmation_token=confirmation_token,
        )

    domain_tool.__name__ = f"md_{domain}"
    domain_tool.__doc__ = (
        f"Search or execute {domain} capabilities. Use action=search before unfamiliar actions; "
        "action=execute requires payload.capability_id."
    )
    return domain_tool


for _domain in (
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
):
    mcp.tool(name=f"md_{_domain}", annotations=GUARDED, structured_output=True)(
        _make_domain_tool(_domain)
    )


@mcp.resource("md://status", mime_type="application/json")
def status_resource() -> str:
    return json.dumps(engine.status(), ensure_ascii=False, default=str)


@mcp.resource("md://coverage", mime_type="application/json")
def coverage_resource() -> str:
    return json.dumps(md_coverage_report(), ensure_ascii=False, default=str)


@mcp.resource("md://scene", mime_type="application/json")
def scene_resource() -> str:
    return json.dumps(engine.workflow("scene_info"), ensure_ascii=False, default=str)


@mcp.resource("md://capabilities/{capability_id}", mime_type="application/json")
def capability_resource(capability_id: str) -> str:
    return json.dumps(
        engine.registry.get(capability_id).model_dump(mode="json"),
        ensure_ascii=False,
        default=str,
    )


@mcp.resource("md://jobs/{job_id}", mime_type="application/json")
def job_resource(job_id: str) -> str:
    return json.dumps(engine.jobs.get(job_id).model_dump(mode="json"), default=str)


@mcp.resource("md://evidence/{evidence_id}", mime_type="application/octet-stream")
def evidence_resource(evidence_id: str) -> bytes:
    if Path(evidence_id).name != evidence_id:
        raise ValueError("Invalid evidence id")
    path = EVIDENCE_DIR / evidence_id
    if not path.is_file():
        raise FileNotFoundError(path)
    return path.read_bytes()


def main() -> None:
    mcp.run(transport="stdio")
