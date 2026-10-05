from __future__ import annotations

import contextlib
import hashlib
import json
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Literal

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

from .atomic import read_json
from .callbacks import CallbackSubmissionStore, submit_callback
from .config import SERVER_NAME
from .engine import Engine
from .manifest import infer_domain, infer_ui_risk
from .marshalling import audit_marshalling_contract
from .models import Capability, CapabilityState, Risk, Route
from .planning import compile_edit_plan
from .runtime_context import RuntimeContext
from .security import load_or_create_secret, verify_mapping
from .verification import CapabilityVerificationStore

INSTRUCTIONS = (
    "Local guarded control for Marvelous Designer. Search or describe capabilities before "
    "invoking unfamiliar actions. Read-only calls run directly; destructive, external, "
    "CONNECT, AI, and GoZ actions return input_required and a one-time confirmation token. "
    "Never retry unknown_outcome mutations automatically. Use transactions for multi-step edits. "
    "Authentication and external publishing remain user-controlled."
)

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
PatternImageAction = Literal["analyze", "accept_analysis", "preview", "commit", "status"]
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


def create_server(context: RuntimeContext | None = None) -> FastMCP:
    """Create an isolated MCP registration with explicit resource lifetime."""
    if context is None:
        from .bootstrap import create_offline_runtime

        context = create_offline_runtime()
    engine = Engine(context)
    executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="marvd-job")
    callback_executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="marvd-callback")
    STATE_ROOT = context.state_root
    CALLBACKS_DIR = STATE_ROOT / "callbacks"
    EVIDENCE_DIR = STATE_ROOT / "evidence"
    closed = False
    owned_jobs: set[str] = set()

    def create_owned_job(capability_id):
        job = engine.jobs.create(capability_id)
        owned_jobs.add(job.id)
        return job

    def close() -> None:
        nonlocal closed
        if not closed:
            closed = True
            for job_id in tuple(owned_jobs):
                with contextlib.suppress(LookupError, ValueError, OSError):
                    engine.jobs.cancel(job_id)
            executor.shutdown(wait=True, cancel_futures=True)
            callback_executor.shutdown(wait=True, cancel_futures=True)
            engine.close()

    @asynccontextmanager
    async def lifespan(server):
        try:
            yield {"engine": engine}
        finally:
            close()

    mcp = FastMCP(SERVER_NAME, instructions=INSTRUCTIONS, log_level="WARNING", lifespan=lifespan)

    def installed_broker_root():
        # Submission and control must address the same installation-owned store.
        # Selecting that store grants no policy and does not touch MD.
        return getattr(context.bridge, 'authority_root', None)

    def broker_submission_target():
        root = installed_broker_root()
        return {} if root is None else {'root': root}

    @mcp.tool(annotations=READ_ONLY, structured_output=True)
    def md_status() -> dict[str, Any]:
        """Return running MD instances, dispatcher registration, dependencies, and coverage."""
        return engine.status()

    @mcp.tool(annotations=READ_ONLY, structured_output=True)
    def md_request_status(request_id: str, pid: int | None = None) -> dict[str, Any]:
        """Read a correlated late authoring response, including after MD exits.

        Never bootstraps MD, resumes a job, or repeats the native operation.
        """
        return engine.request_status(request_id, pid)

    @mcp.tool(annotations=MUTATING, structured_output=True)
    def md_usd_normalize_normals(source_path: str) -> dict[str, Any]:
        """Create a separate compatibility USD beside an existing local native export.

        No MD operation is invoked. Preserves the original and its receipts.
        Expands misdeclared point normals through face indices only after their
        directions agree with incident triangle geometry at EVERY authored
        sample, including the default. Unknown associations fail. Returns both
        paths and embedded source-hash provenance; does not certify Blender.
        """
        from .artifacts.usd_normalization import normalize_usd_normals

        try:
            return normalize_usd_normals(Path(source_path))
        except Exception as error:
            return {
                'status': 'failed',
                'native_mutation_started': False,
                'reason_code': getattr(error, 'reason_code', 'USD_NORMALS_NORMALIZATION_FAILED'),
                'exception_type': type(error).__name__,
                'exception_detail': str(error)[:240],
            }

    @mcp.tool(annotations=MUTATING, structured_output=True)
    def md_app(action: Literal["status", "launch"] = "status") -> dict[str, Any]:
        """Inspect or explicitly launch the installed Marvelous Designer application."""
        return engine.app(action)

    @mcp.tool(annotations=READ_ONLY, structured_output=True)
    def md_dependency_status() -> dict[str, Any]:
        """Report local MD, ZBrush/GoZ, Blender, scanner, and cloud dependency availability."""
        return engine.context.dependencies()

    @mcp.tool(annotations=READ_ONLY, structured_output=True)
    def md_capability_search(
        query: str = "",
        domain: str | None = None,
        route: Literal["python_api", "ui_automation", "workflow", "local"] | None = None,
        state: Literal[
            "present", "adapted", "version_changed", "conditional", "unavailable_dependency"
        ]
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
        as_job: bool = False,
    ) -> dict[str, Any]:
        """Invoke an MD API through the resident bridge, optionally returning a job handle."""
        if as_job:
            job = create_owned_job(f"api.{module}.{function}")
            executor.submit(
                _run_api_job,
                job.id,
                module,
                function,
                args,
                kwargs,
                pid,
                confirmation_token,
                timeout,
                checkpoint,
            )
            return {"status": "working", "job": job.model_dump(mode="json")}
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

    @mcp.tool(annotations=MUTATING, structured_output=True)
    def md_simulation_run(
        steps: int,
        chunk_steps: int = 5,
        pid: int | None = None,
        timeout_per_chunk: float = 120.0,
    ) -> dict[str, Any]:
        """Start an ordinary-document draping job using at most 10 steps per native call.

        Returns immediately. Observe md_job_get; md_job_cancel stops between calls.
        An in-flight native call cannot be force-cancelled, and a timeout is not replayed.
        Solver history continuity across separate calls is not asserted.
        """
        from .simulation_jobs import submit_simulation

        return submit_simulation(
            engine,
            executor,
            steps=steps,
            chunk_steps=chunk_steps,
            pid=pid,
            timeout_per_chunk=timeout_per_chunk,
            create_job=create_owned_job,
        )

    def _run_api_job(
        job_id, module, function, args, kwargs, pid, confirmation_token, timeout, checkpoint
    ) -> None:
        if not engine.jobs.start(job_id):
            return
        try:
            result = engine.api_invoke(
                module,
                function,
                args,
                kwargs,
                pid=pid,
                confirmation_token=confirmation_token,
                timeout=timeout,
                checkpoint=checkpoint,
            )
        except Exception as error:
            result = {
                "status": "unknown_outcome",
                "effect_state": "unknown",
                "error": f"API job interrupted: {type(error).__name__}: {error}",
            }
        engine.jobs.complete(job_id, result)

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

    @mcp.tool(annotations=GUARDED, structured_output=True)
    def md_pattern_from_image(
        action: PatternImageAction,
        payload: dict[str, Any] | None = None,
        pid: int | None = None,
        confirmation_token: str | None = None,
        execution_policy_id: str | None = None,
        owned_fixture_ref: str | None = None,
        document_session_ref: str | None = None,
    ) -> dict[str, Any]:
        """Prepare image analysis and preview; installed commits run as durable broker jobs.

        Commit payload contains draft_id, recipe_profile and length_policy. The
        server pins its stored preview hash; caller geometry/measurements cannot
        replace that preview at commit time.
        """
        if action == "commit" and context.bridge is not None:
            from .domain_services import deployment_anchor, submit_domain_job

            deployment = deployment_anchor(context)
            if deployment is None:
                return {
                    "status": "precondition_failed",
                    "reason_code": "DEPLOYMENT_ANCHOR_REQUIRED",
                }
            value = dict(payload or {})
            if set(value) != {"draft_id", "recipe_profile", "length_policy"}:
                return {
                    "status": "precondition_failed",
                    "reason_code": "CANDIDATE_IMAGE_COMMIT_FIELDS_INVALID",
                }
            engine.pattern_drafts.load_scaled(value["draft_id"])
            value["scaled_sha256"] = engine.pattern_drafts.record(value["draft_id"])[
                "scaled_sha256"
            ]
            request = {
                "deployment": deployment,
                "domain": "recipe",
                "profile_id": "final.image",
                "payload": value,
                "pid": pid,
                "execution_policy_id": execution_policy_id,
                "owned_fixture_ref": owned_fixture_ref,
            }
            if document_session_ref is not None:
                request["document_session_ref"] = document_session_ref
            return submit_domain_job(
                kind="domain.recipe",
                **broker_submission_target(),
                request=request,
            )
        return engine.pattern_from_image(
            action,
            payload,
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
                workflow,
                arguments,
                pid=pid,
                confirmation_token=confirmation_token,
                timeout=timeout,
            )
        except Exception as error:
            result = {
                "status": "unknown_outcome",
                "effect_state": "unknown",
                "error": f"Workflow interrupted: {type(error).__name__}",
            }
        engine.jobs.complete(job_id, result)

    def _monitor_callback(job_id: str, callback_id: str, timeout: float) -> None:
        path = CALLBACKS_DIR / f"{callback_id}.json"
        try:
            secret = load_or_create_secret(STATE_ROOT / "secret.bin")
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                job = engine.jobs.get(job_id)
                value = read_json(path)
                if value is not None:
                    if (
                        not isinstance(value, dict)
                        or not verify_mapping(value, secret)
                        or value.get("callback_id") != callback_id
                    ):
                        raise ValueError("Callback signature or identity rejected")
                    if value.get("status") != "working":
                        value.pop("signature", None)
                        engine.jobs.complete(job_id, value)
                        return
                if job.cancel_requested:
                    engine.jobs.complete(
                        job_id,
                        {
                            "status": "unknown_outcome",
                            "callback_id": callback_id,
                            "error": "Observation cancelled; remote request was NOT cancelled",
                        },
                    )
                    return
                time.sleep(min(0.1, max(0.0, deadline - time.monotonic())))
            engine.jobs.complete(
                job_id,
                {
                    "status": "unknown_outcome",
                    "callback_id": callback_id,
                    "error": "REST callback did not complete before its deadline",
                },
            )
        except Exception as error:
            engine.jobs.complete(
                job_id,
                {
                    "status": "unknown_outcome",
                    "callback_id": callback_id,
                    "error": f"Callback observation failed: {type(error).__name__}",
                },
            )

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
            "import_obj_trim",
            "arrangement_context",
            "arrange_pattern",
            "list_graphic_styles",
            "place_graphic",
            "qt_snapshot",
            "qt_animation_state",
            "qt_action_state",
            "qt_object_meta",
            "qt_retopology",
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
        """Execute a multi-call workflow, optionally returning a durable local job handle.

        Ordinary authoring: list_graphic_styles reads the full indexed browser;
        place_graphic requires pattern_index, expected_pattern_name, x, y, width,
        height, rotation, z_offset; image_path OR style_index+expected_style_name;
        face_raw OR face+face_mapping=MD2026.1.149 (never reassigns an existing item).
        import_obj_trim takes an absolute path and positive scale (1 = native mm).
        arrangement_context reads the API catalog, which may belong to the last
        loaded avatar. arrange_pattern takes pattern_index, pattern_name,
        arrangement_name, position=[int,int,int], orientation=int, shape=Flat|Curved,
        and optional expected_catalog_fingerprint from arrangement_context.
        No workflow reorders avatars or retries uncertain native operations.
        """
        arguments = arguments or {}
        if workflow in {"rest_callback_request", "rest_callback_multi_request"}:
            if not as_job:
                return {
                    "status": "precondition_failed",
                    "error": "REST callback workflows require as_job=true",
                }
            if context.bridge is not None:
                # v3 never writes the legacy callback DB or treats token echo as consent.
                from .state.db import StateConflict

                operation = {
                    "kind": "workflow",
                    "capability_id": "workflow." + workflow,
                    "workflow": workflow,
                    "module": None,
                    "function": None,
                    "args": [],
                    "kwargs": arguments,
                }
                try:
                    service = context.bridge.external_service(pid)
                    prepared = service.prepare_action(operation, action_id=prepared_action_id)
                    if prepared_action_id is not None:
                        service.authorize_action(prepared_action_id)
                except (ValueError, StateConflict, FileNotFoundError) as error:
                    return {
                        "status": "precondition_failed",
                        "reason_code": str(error),
                        "changed": False,
                        "effect_state": "none",
                        "api_outcome": "not_called",
                    }
                if prepared_action_id is None:
                    return {
                        "status": "input_required",
                        "reason_code": "OPERATOR_GRANT_REQUIRED",
                        **prepared,
                    }
                return service.submit(prepared_action_id, timeout=timeout)
            return submit_callback(
                engine=engine,
                store=CallbackSubmissionStore(STATE_ROOT / "prepared-callbacks.sqlite3"),
                workflow=workflow,
                arguments=arguments,
                pid=pid,
                timeout=timeout,
                confirmation_token=confirmation_token,
                prepared_action_id=prepared_action_id,
                executor=callback_executor,
                monitor=_monitor_callback,
                external_risk=Risk.EXTERNAL,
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
        job = create_owned_job(f"workflow.{workflow}")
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
        """Enumerate visible UIA controls; optionally merge them into the runtime capability \
catalog."""
        controls = engine.context.ui_factory(pid).catalog(include_menus=include_menus)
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
                risk=infer_ui_risk(title, auto_id),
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
            verification = CapabilityVerificationStore(
                context.state_root / "capability-verification.json"
            )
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
                    title_matches = not selector.get("title") or control.get(
                        "title"
                    ) == selector.get("title")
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
            if context.bridge is not None:
                from .prepared_jobs import PreparedJobObserver

                try:
                    return PreparedJobObserver(context.state_root / "state-v3.sqlite3").get(job_id)
                except LookupError:
                    pass
            job = engine.jobs.get(job_id)
            if context.bridge is None and job.status == "unknown_outcome":
                from .ipc import DispatcherClient

                try:
                    job = engine.jobs.reconcile(
                        job_id, DispatcherClient.observer(context.state_root)
                    )
                except (LookupError, ValueError, OSError) as error:
                    return {**job.model_dump(mode="json"), "observation_error": str(error)}
            return job.model_dump(mode="json")
        except Exception as error:
            return {"status": "precondition_failed", "job_id": job_id, "error": str(error)}

    @mcp.tool(annotations=GUARDED, structured_output=True)
    def md_transaction_recover(
        transaction_id: str,
        action: Literal["inspect", "commit", "rollback"] = "inspect",
        preparation: dict[str, Any] | None = None,
        confirmation_token: str | None = None,
    ) -> dict[str, Any]:
        """Inspect or explicitly recover a dead client's settled transaction without replay."""
        return engine.transaction_recover(
            transaction_id, action, preparation=preparation, confirmation_token=confirmation_token
        )

    @mcp.tool(annotations=MUTATING, structured_output=True)
    def md_job_cancel(job_id: str) -> dict[str, Any]:
        """Request cooperative cancellation; an in-flight MD call is never force-terminated."""
        try:
            if context.bridge is not None:
                from .prepared_jobs import PreparedJobObserver

                try:
                    return PreparedJobObserver(
                        context.state_root / "state-v3.sqlite3"
                    ).cancel_observation(job_id)
                except LookupError:
                    pass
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
            f"Search or execute {domain} capabilities. "
            "Use action=search before unfamiliar actions; "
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
        return json.dumps(md_job_get(job_id), default=str)

    @mcp.resource("md://pattern-drafts/{draft_id}", mime_type="application/json")
    def pattern_draft_resource(draft_id: str) -> str:
        try:
            value = engine.pattern_drafts.record(draft_id)
        except Exception as error:
            value = {"status": "precondition_failed", "error": str(error)}
        return json.dumps(value, ensure_ascii=False, default=str)

    @mcp.resource("md://evidence/{evidence_id}", mime_type="application/octet-stream")
    def evidence_resource(evidence_id: str) -> bytes:
        if Path(evidence_id).name != evidence_id:
            raise ValueError("Invalid evidence id")
        path = EVIDENCE_DIR / evidence_id
        if not path.is_file():
            raise FileNotFoundError(path)
        return path.read_bytes()

    def candidate_inspection(inspection: str, pid, **parameters):
        """Candidate reads are durable jobs; no bootstrap/session on the client."""
        if context.bridge is None or getattr(context.bridge, "profile_version", None) != 4:
            return None
        from .domain_services import deployment_anchor, submit_domain_job

        deployment = deployment_anchor(context)
        if deployment is None:
            return {"status": "precondition_failed", "reason_code": "DEPLOYMENT_ANCHOR_REQUIRED"}
        return submit_domain_job(
            kind="domain.read",
            **broker_submission_target(),
            request={
                "deployment": deployment,
                "pid": pid,
                "payload": {"inspection": inspection, **parameters},
            },
        )

    @mcp.tool(annotations=READ_ONLY, structured_output=True)
    def md_scene_inspect(pid: int | None = None) -> dict[str, Any]:
        """Collect managed refs. Candidate v4 returns a durable job acknowledgement."""
        if context.bridge is None:
            return {"status": "precondition_failed", "reason_code": "V3_BRIDGE_REQUIRED"}
        submitted = candidate_inspection("scene", pid)
        if submitted is not None:
            return submitted
        from .domain_services import scene_inspection_result

        return scene_inspection_result(context.bridge.session(pid).inspect().value)

    @mcp.tool(annotations=READ_ONLY, structured_output=True)
    def md_geometry_inspect(pattern_ref: str, pid: int | None = None) -> dict[str, Any]:
        """Observe native outlines. Candidate v4 returns a durable job acknowledgement."""
        if context.bridge is None:
            return {"status": "precondition_failed", "reason_code": "V3_BRIDGE_REQUIRED"}
        submitted = candidate_inspection("geometry", pid, pattern_ref=pattern_ref)
        if submitted is not None:
            return submitted
        from .geometry_inspection import inspect_pattern_geometry

        return inspect_pattern_geometry(context.bridge.session(pid), pattern_ref)

    @mcp.tool(annotations=READ_ONLY, structured_output=True)
    def md_mesh_counts_inspect(pattern_ref: str, pid: int | None = None) -> dict[str, Any]:
        """Acquire the raw native mesh-type map; never confirms applied retopology."""
        if context.bridge is None:
            return {"status": "precondition_failed", "reason_code": "V3_BRIDGE_REQUIRED"}
        submitted = candidate_inspection("mesh_counts", pid, pattern_ref=pattern_ref)
        if submitted is not None:
            return submitted
        from .mesh_inspection import inspect_mesh_counts

        return inspect_mesh_counts(context.bridge.session(pid), pattern_ref)

    @mcp.tool(annotations=READ_ONLY, structured_output=True)
    def md_simulation_inspect(pid: int | None = None) -> dict[str, Any]:
        """Read simulation inputs. Candidate v4 returns a durable read-job acknowledgement."""
        if context.bridge is None:
            return {"status": "precondition_failed", "reason_code": "V3_BRIDGE_REQUIRED"}
        submitted = candidate_inspection("simulation", pid)
        if submitted is not None:
            return submitted
        from .simulation_inspection import inspect_simulation_inputs

        return inspect_simulation_inputs(context.bridge.session(pid))

    @mcp.tool(annotations=READ_ONLY, structured_output=True)
    def md_internal_records(pattern_ref: str, pid: int | None = None) -> dict[str, Any]:
        """Read internal-line fields. Candidate v4 returns a durable job acknowledgement."""
        if context.bridge is None:
            return {"status": "precondition_failed", "reason_code": "V3_BRIDGE_REQUIRED"}
        submitted = candidate_inspection("internal", pid, pattern_ref=pattern_ref)
        if submitted is not None:
            return submitted
        from .internal_records_inspection import inspect_internal_records

        return inspect_internal_records(context.bridge.session(pid), pattern_ref)

    @mcp.tool(annotations=READ_ONLY, structured_output=True)
    def md_plan_intent(
        snapshot: dict[str, Any], edits: list[dict[str, Any]], output_path: str | None = None
    ) -> dict[str, Any]:
        """Compile rename, assign_fabric, or resize intent; snapshots never authorize native work.

        Resize uses width_mm/height_mm on a pattern_ref. Native sealing observes
        and correlates the supported straight four-point outline before execution.
        """
        from .workflows.planner import compile_edit_plan_v2

        return compile_edit_plan_v2(snapshot, edits, output_path=output_path)

    def workflow_runner(pid):
        if context.bridge is None:
            raise ValueError("V3_BRIDGE_REQUIRED")
        from .domain_services import plan_store_root
        from .workflows.runner import WorkflowRunner

        session = context.bridge.session(pid)
        return WorkflowRunner(session, plan_store_root(context), context.bridge.secret)

    def stored_plan_runner(plan_id):
        from .domain_services import plan_store_root
        from .workflows.runner import WorkflowRunner

        root = plan_store_root(context, plan_id)
        return WorkflowRunner(None, root, context.bridge.secret)

    @mcp.tool(annotations=READ_ONLY, structured_output=True)
    def md_plan_seal(
        edits: list[dict[str, Any]], output_path: str | None = None, pid: int | None = None
    ) -> dict[str, Any]:
        """Seal edits using a fresh native snapshot and the server's reviewed contracts."""
        submitted = candidate_inspection("seal", pid, edits=edits, output_path=output_path)
        if submitted is not None:
            return submitted
        return workflow_runner(pid).seal_plan(edits, output_path=output_path)

    @mcp.tool(annotations=GUARDED, structured_output=True)
    def md_plan_apply(
        plan_id: str,
        approval_sha256: str,
        pid: int | None = None,
        execution_policy_id: str | None = None,
        owned_fixture_ref: str | None = None,
        document_session_ref: str | None = None,
    ) -> dict[str, Any]:
        """Apply an immutable server plan through the broker's single workflow path (N08).

        A digest echo is not trusted policy approval: the broker job carries the plan reference and
        the grant, and the broker-owned policy decides whether it may run.
        """
        from .domain_services import deployment_anchor, submit_domain_job

        deployment = deployment_anchor(context)
        if deployment is None:
            return {
                "status": "precondition_failed",
                "reason_code": "DEPLOYMENT_ANCHOR_REQUIRED",
                "requires": "an installed deployment runtime",
            }
        request: dict[str, Any] = {
            "deployment": deployment,
            "domain": "plan",
            "plan_id": plan_id,
            "approval_sha256": approval_sha256,
            "pid": pid,
        }
        if execution_policy_id is not None:
            request["execution_policy_id"] = execution_policy_id
        if owned_fixture_ref is not None:
            request["owned_fixture_ref"] = owned_fixture_ref
        if document_session_ref is not None:
            request["document_session_ref"] = document_session_ref
        return submit_domain_job(kind="domain.plan", request=request, **broker_submission_target())

    @mcp.tool(annotations=READ_ONLY, structured_output=True)
    def md_plan_status(plan_id: str, pid: int | None = None) -> dict[str, Any]:
        """Observe a plan without replaying native calls."""
        return stored_plan_runner(plan_id).get(plan_id)

    @mcp.tool(annotations=MUTATING, structured_output=True)
    def md_plan_cancel(plan_id: str, pid: int | None = None) -> dict[str, Any]:
        """Request cancellation between native operations; cannot force-stop MD."""
        return stored_plan_runner(plan_id).request_cancel(plan_id)

    @mcp.tool(annotations=GUARDED, structured_output=True)
    def md_plan_restore(
        plan_id: str,
        pid: int | None = None,
        execution_policy_id: str | None = None,
        owned_fixture_ref: str | None = None,
        document_session_ref: str | None = None,
    ) -> dict[str, Any]:
        """Restore only with trusted approval and no intervening manual changes."""
        from .domain_services import deployment_anchor, submit_domain_job

        deployment = deployment_anchor(context)
        if deployment is None:
            return {"status": "precondition_failed", "reason_code": "DEPLOYMENT_ANCHOR_REQUIRED"}
        request = {
            "deployment": deployment,
            "domain": "plan",
            "rollback_plan_id": plan_id,
            "pid": pid,
        }
        if execution_policy_id is not None:
            request["execution_policy_id"] = execution_policy_id
        if owned_fixture_ref is not None:
            request["owned_fixture_ref"] = owned_fixture_ref
        if document_session_ref is not None:
            request["document_session_ref"] = document_session_ref
        return submit_domain_job(kind="domain.plan", request=request, **broker_submission_target())

    @mcp.tool(annotations=READ_ONLY, structured_output=True)
    def md_recovery_inspect(
        request_id: str | None = None, pid: int | None = None
    ) -> dict[str, Any]:
        """Authenticate stored recovery evidence without bootstrap, native calls or state \
changes."""
        if context.bridge is None:
            return {"status": "precondition_failed", "reason_code": "V3_BRIDGE_REQUIRED"}
        from .recovery_report import inspect_recovery

        return inspect_recovery(
            context.state_root, context.bridge.secret, request_id=request_id, pid=pid
        )

    @mcp.tool(annotations=READ_ONLY, structured_output=True)
    def md_profile_status(profile: str, current_key: dict[str, Any]) -> dict[str, Any]:
        """Evaluate stored scoped evidence; supplying a hash never records a successful check."""
        if context.bridge is None:
            return {"status": "precondition_failed", "reason_code": "V3_BRIDGE_REQUIRED"}
        from .evidence import EvidenceStore, evaluate_profile_gate

        store = EvidenceStore(context.state_root / "profile-evidence", context.bridge.secret)
        return evaluate_profile_gate(profile, store.records(), current_key=current_key)

    @mcp.tool(annotations=READ_ONLY, structured_output=True)
    def md_contract_describe(capability_id: str) -> dict[str, Any]:
        """Separate documentation, runtime presence, reviewed binding and verification state."""
        from .contracts import ContractRegistry

        official = read_json(engine.registry.official_path, {}) or {}
        runtime = read_json(engine.registry.runtime_path, None)
        registry = ContractRegistry(official, runtime)
        value = registry.get(capability_id).to_dict()
        if context.bridge is not None:
            binding = context.bridge.bindings.get(capability_id)
            value["installed_binding"] = binding
            value["installed_binding_is_native_evidence"] = False
        return value

    @mcp.tool(annotations=READ_ONLY, structured_output=True)
    def md_recipe_compile(
        recipe: dict[str, Any], native_unit: str, approximation_tolerance_mm: float | None = None
    ) -> dict[str, Any]:
        """Validate unit-bearing contour/curve intent. Never guesses MD edge order."""
        from .domain_services import compile_recipe

        return compile_recipe(
            recipe, native_unit=native_unit, approximation_tolerance_mm=approximation_tolerance_mm
        )

    @mcp.tool(annotations=GUARDED, structured_output=True)
    def md_domain_run(
        domain: Literal["recipe", "export", "simulation", "animation", "advanced", "avatar"],
        profile_id: str,
        payload: dict[str, Any],
        pid: int | None = None,
        as_job: bool = False,
        execution_policy_id: str | None = None,
        owned_fixture_ref: str | None = None,
        document_session_ref: str | None = None,
    ) -> dict[str, Any]:
        """Run a typed domain workflow; every mutation domain is one durable broker job (N08).

        The in-process thread path is gone: the broker owns the runtime, the policy grant and the
        ticket-free wakeup, and a client-side flag can never create authority. A runtime without an
        installed deployment anchor refuses instead of executing directly.
        """
        from .domain_services import (
            MUTATION_DOMAINS,
            deployment_anchor,
            run_domain,
            submit_domain_job,
        )

        if (
            as_job
            or domain in MUTATION_DOMAINS
            or document_session_ref is not None
            or (
                context.bridge is not None and getattr(context.bridge, "profile_version", None) == 4
            )
        ):
            deployment = deployment_anchor(context)
            if deployment is None:
                return {
                    "status": "precondition_failed",
                    "reason_code": "DEPLOYMENT_ANCHOR_REQUIRED",
                    "requires": "an installed deployment runtime",
                }
            request: dict[str, Any] = {
                "deployment": deployment,
                "domain": domain,
                "profile_id": profile_id,
                "payload": payload,
                "pid": pid,
            }
            if execution_policy_id is not None:
                request["execution_policy_id"] = execution_policy_id
            if owned_fixture_ref is not None:
                request["owned_fixture_ref"] = owned_fixture_ref
            if document_session_ref is not None:
                request["document_session_ref"] = document_session_ref
            return submit_domain_job(
                kind=f"domain.{domain}", request=request, **broker_submission_target()
            )
        return run_domain(context, domain, profile_id, payload, pid)

    mcp.marvd_engine = engine

    @mcp.tool(annotations=READ_ONLY, structured_output=True)
    def md_broker_submit(kind: str, request: dict[str, Any]) -> dict[str, Any]:
        """Queue one durable broker job. The broker, not this client, owns execution.

        Starts the resident broker for this state root when none is running, then returns the
        durable job row. Closing this MCP transport does not cancel or join the job.
        """
        from .broker.client import BrokerClient
        from .broker.named_pipe import BrokerUnavailable
        from .broker.store import DuplicateJob

        try:
            return BrokerClient(installed_broker_root()).submit(kind, request)
        except DuplicateJob as error:
            return {
                "status": "rejected",
                "reason_code": "request_identity_reused",
                "detail": str(error),
            }
        except BrokerUnavailable as error:
            return {
                "status": "precondition_failed",
                "reason_code": "broker_unavailable",
                "detail": str(error),
            }
        except (TypeError, ValueError) as error:
            return {"status": "precondition_failed", "reason_code": str(error)}

    @mcp.tool(annotations=READ_ONLY, structured_output=True)
    def md_broker_status(job_id: str) -> dict[str, Any]:
        """Bounded durable job state; large payloads carry md_broker_result references."""
        from .broker.client import BrokerClient

        try:
            return BrokerClient(installed_broker_root()).control("status", job_id=job_id)
        except (LookupError, ValueError) as error:
            return {"status": "not_found", "job_id": job_id, "reason_code": str(error)}

    @mcp.tool(annotations=READ_ONLY, structured_output=True)
    def md_broker_result(
        job_id: str,
        offset: int = 0,
        limit: int = 32768,
        field: str = "result",
        sha256: str | None = None,
    ) -> dict[str, Any]:
        """Read durable JSON as base64 byte chunks, up to 32 KiB per request.

        Fields are result, request, settled_receipts or kind. Concatenate decoded
        bytes until eof, then parse UTF-8 JSON. Pass a reference's sha256 to pin
        its content across reads; changed content is refused. No MD call or path input.
        """
        from .broker.client import BrokerClient

        try:
            return BrokerClient(installed_broker_root()).result(
                job_id, offset=offset, limit=limit, field=field, sha256=sha256
            )
        except LookupError as error:
            return {"status": "not_found", "job_id": job_id, "reason_code": str(error)}
        except (TypeError, ValueError) as error:
            return {"status": "rejected", "job_id": job_id, "reason_code": str(error)}

    @mcp.tool(annotations=READ_ONLY, structured_output=True)
    def md_broker_events(job_id: str, after: int = 0) -> dict[str, Any]:
        """Append-only broker events since a sequence number (no native call)."""
        from .broker.client import BrokerClient

        try:
            return BrokerClient(installed_broker_root()).control(
                "events", job_id=job_id, after=after
            )
        except (LookupError, ValueError) as error:
            return {"status": "not_found", "job_id": job_id, "reason_code": str(error)}

    @mcp.tool(annotations=READ_ONLY, structured_output=True)
    def md_broker_cancel(job_id: str) -> dict[str, Any]:
        """Request cancellation of a queued job; finished work is observed, not rewritten."""
        from .broker.client import BrokerClient

        try:
            return BrokerClient(installed_broker_root()).control("cancel", job_id=job_id)
        except (LookupError, ValueError) as error:
            return {"status": "not_found", "job_id": job_id, "reason_code": str(error)}

    mcp.marvd_exports = SimpleNamespace(
        **{
            name: value
            for name, value in locals().items()
            if name.startswith("md_") or name in {"engine", "executor"}
        }
    )
    mcp.close = close
    return mcp


_default_server = None


def __getattr__(name: str):
    """Lazy legacy Python facade; ordinary module import never starts a runtime."""
    global _default_server
    if name == "mcp" or name in {"engine", "executor"} or name.startswith("md_"):
        if _default_server is None:
            _default_server = create_server()
        return _default_server if name == "mcp" else getattr(_default_server.marvd_exports, name)
    raise AttributeError(name)


def main() -> None:
    import argparse

    from .bootstrap import create_offline_runtime, create_v3_runtime, create_windows_runtime

    parser = argparse.ArgumentParser(description="Marvelous Designer MCP stdio server")
    parser.add_argument(
        "--offline", action="store_true", help="planning/search only; no fake native backend"
    )
    parser.add_argument("--state-root", type=Path)
    parser.add_argument(
        "--runtime",
        choices=("authoring", "qualified"),
        help="authoring edits ordinary MD documents; qualified uses an installed fixture "
        "deployment",
    )
    parser.add_argument("--deployment", type=Path, help="installed v3 deployment receipt")
    parser.add_argument(
        "--allow-local-edits",
        action="store_true",
        help=(
            "explicit local edits policy within configured roots; no external/destructive authority"
        ),
    )
    parser.add_argument(
        "--allow-local-restore",
        action="store_true",
        help="allow restoring owned checkpoints only when no manual edit intervened",
    )
    args = parser.parse_args()
    if args.offline and args.deployment:
        parser.error("--offline and --deployment are mutually exclusive")
    if args.offline and args.runtime:
        parser.error("--offline and --runtime are mutually exclusive")
    if args.runtime == "authoring" and args.deployment:
        parser.error("authoring uses the resident Windows dispatcher, not a fixture deployment")
    if args.runtime == "qualified" and not args.deployment:
        parser.error("qualified requires --deployment")
    if args.deployment and args.state_root:
        parser.error("--deployment selects its own state root; do not also supply --state-root")
    context = (
        create_v3_runtime(
            args.deployment,
            allow_local_edits=args.allow_local_edits,
            allow_local_restore=args.allow_local_restore,
        )
        if args.deployment
        else create_offline_runtime(args.state_root)
        if args.offline
        else create_windows_runtime(args.state_root)
    )
    server = create_server(context)
    try:
        server.run(transport="stdio")
    finally:
        server.close()
