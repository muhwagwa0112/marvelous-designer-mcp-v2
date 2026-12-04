from __future__ import annotations

import contextlib
import hashlib
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Literal, get_args, get_type_hints

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import BaseModel, ConfigDict, Field

from .atomic import read_json
from .callbacks import CallbackSubmissionStore, submit_callback
from .config import SERVER_NAME
from .engine import DOMAIN_ALIASES, Engine
from .manifest import AUTHORING_ONLY_WORKFLOWS, infer_domain, infer_ui_risk
from .marshalling import audit_marshalling_contract
from .models import Capability, CapabilityState, Risk, Route
from .planning import compile_edit_plan
from .response_projection import (
    TERMINAL_STATUSES,
    job_version,
    public_job_status,
    validate_projection,
)
from .runtime_context import RuntimeContext
from .security import load_or_create_secret, verify_mapping
from .tool_surface import tool_visible
from .verification import CapabilityVerificationStore

INSTRUCTIONS = (
    "Local guarded control for Marvelous Designer. Search or describe capabilities before "
    "invoking unfamiliar actions. Read-only calls run directly; destructive, external, "
    "CONNECT, AI, and GoZ actions return input_required and a one-time confirmation token. "
    "Never retry unknown_outcome mutations automatically. Use md_batch_edit for an authoring "
    "edit intent; reuse its batch_id only to observe it. Job responses are summaries; select "
    "fields explicitly for detail. Use after_version and wait_ms instead of busy polling. "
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
LOCAL_WRITE = ToolAnnotations(
    readOnlyHint=False,
    destructiveHint=True,
    idempotentHint=False,
    openWorldHint=False,
)
GUARDED = ToolAnnotations(
    readOnlyHint=False,
    destructiveHint=True,
    idempotentHint=False,
    openWorldHint=True,
)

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


class BatchEditStep(BaseModel):
    model_config = ConfigDict(extra="forbid")

    step_id: str = Field(min_length=1, max_length=64)
    module: Literal["pattern_api", "fabric_api"]
    function: Literal[
        "SetPatternPieceName",
        "SetPatternLayer",
        "SetParticleDistanceOfPattern",
        "SetPatternFreeze",
        "SetPatternHide3D",
        "SetPatternStrengthen",
        "SetFabricName",
        "SetFabricNameW",
    ]
    args: list[Any] = Field(min_length=2, max_length=2)
    expected_name: str = Field(min_length=1, max_length=256)


def create_server(
    context: RuntimeContext | None = None, *, tool_mode: str | None = None
) -> FastMCP:
    """Create an isolated MCP registration with explicit resource lifetime."""
    if context is None:
        from .bootstrap import create_offline_runtime

        context = create_offline_runtime()
    tool_mode = tool_mode or os.environ.get("MARVD_TOOL_MODE", "core")
    if tool_mode not in {"core", "advanced", "compat"}:
        raise ValueError("tool_mode must be core, advanced or compat")
    engine = Engine(context)
    if context.mode == "windows_legacy":
        # Bounded retention for transport records, stale queue files and dead pumps.
        import threading

        from .maintenance import prune_state

        def retention() -> None:
            prune_state(context.state_root)
            # Automatic checkpoints were only pruned when a new one was made; apply the same
            # keep-newest policy at start so an old backlog does not wait for the next one.
            directory = context.state_root / "checkpoints"
            with contextlib.suppress(OSError, ValueError):  # ValueError: no checkpoints yet
                newest = max(
                    (
                        item
                        for item in directory.glob("*.zprj")
                        if item.name.startswith(("auto-", "authoring-"))
                    ),
                    key=lambda item: item.stat().st_mtime,
                )
                engine._prune_automatic_checkpoints(directory, keep_path=newest)

        threading.Thread(target=retention, name="marvd-retention", daemon=True).start()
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

    def local_job_ack(job_id):
        job = engine.jobs.public_status(job_id)
        return {
            "status": job["status"] if job["status"] in TERMINAL_STATUSES else "working",
            "job_id": job_id,
            "job": job,
            "job_backend": "server_owned",
            "survives_disconnect": False,
            "poll_tool": "md_job_get",
        }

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

    def register_tool(*, offload: bool = False, **options):
        """offload=True registers an async wrapper that runs the tool in a worker thread, so a
        long wait (md_job_get long-polls) never blocks the server's event loop; the exported
        function itself stays synchronous for direct callers."""

        def register(function):
            if context.bridge is not None and function.__name__ in {
                "md_read",
                "md_workflow_execute",
            }:
                workflow_type = get_type_hints(function)["workflow"]
                authoring_only = AUTHORING_ONLY_WORKFLOWS
                function.__annotations__["workflow"] = Literal[
                    tuple(item for item in get_args(workflow_type) if item not in authoring_only)
                ]
            if tool_visible(
                function.__name__,
                mode=tool_mode,
                runtime=context.mode,
                qualified=context.bridge is not None,
            ):
                target = function
                if offload:
                    import functools

                    import anyio

                    @functools.wraps(function)
                    async def target(*args, **kwargs):
                        return await anyio.to_thread.run_sync(
                            functools.partial(function, *args, **kwargs)
                        )

                mcp.tool(**options)(target)
            return function

        return register

    def installed_broker_root():
        # Submission and control must address the same installation-owned store.
        # Selecting that store grants no policy and does not touch MD.
        return getattr(context.bridge, 'authority_root', None)

    def broker_submission_target():
        root = installed_broker_root()
        return {} if root is None else {'root': root}

    @register_tool(annotations=READ_ONLY, structured_output=True)
    def md_status() -> dict[str, Any]:
        """Return connection and pending work only; use md_coverage_report for coverage."""
        return {**engine.status(), "tool_mode": tool_mode}

    @register_tool(annotations=READ_ONLY, structured_output=True, offload=True)
    def md_garment_prepare(spec: dict[str, Any], pid: int | None = None) -> dict[str, Any]:
        """Validate a garment spec and retain its signed plan with unavailable-route diagnostics.

        The existing strict spec is accepted unchanged. An explicit prepare_version=1
        envelope accepts design, profile_id, goals, optional budget and a stored
        draft_id from md_pattern_from_image; panel_details supplies grain/design
        semantics. Grounded values are frozen in the signed plan. Missing purpose
        or metric grounds return needs_profile with actionable source diagnostics.
        Avatar, preservation and capability observations come from installed host adapters.
        Preparation never creates patterns, grants execution or runs simulation.
        """
        from .garment_tools import prepare_garment

        return prepare_garment(engine, spec, pid=pid)

    @register_tool(annotations=GUARDED, structured_output=True, offload=True)
    def md_garment_run(
        plan_id: str,
        intent_id: str,
        pid: int | None = None,
        confirmation_token: str | None = None,
        timeout: float = 600.0,
    ) -> dict[str, Any]:
        """Submit an immutable prepared garment through an installed ordinary broker factory.

        Missing preservation/rest/stage adapters fail before mutation. Unknown submissions
        are observed by intent lookup; they are never replayed as batch or recipe calls.
        """
        from .garment_tools import run_garment

        return run_garment(
            engine,
            plan_id,
            intent_id,
            pid=pid,
            confirmation_token=confirmation_token,
            timeout=timeout,
        )

    @register_tool(annotations=READ_ONLY, structured_output=True, offload=True)
    def md_garment_status(
        job_id: str,
        wait_ms: int = 0,
        after_version: int | None = None,
        state_root: str | None = None,
    ) -> dict[str, Any]:
        """Observe the garment's common durable broker job without resubmitting it."""
        from .garment_tools import garment_status

        return garment_status(
            job_id, state_root=state_root, wait_ms=wait_ms, after_version=after_version
        )

    @register_tool(annotations=READ_ONLY, structured_output=True)
    def md_request_status(request_id: str, pid: int | None = None) -> dict[str, Any]:
        """Read a correlated late authoring response, including after MD exits.

        Never bootstraps MD, resumes a job, or repeats the native operation.
        """
        return engine.request_status(request_id, pid)

    @register_tool(annotations=READ_ONLY, structured_output=True)
    def md_animation_cache_inspect(
        export_request_id: str, start_frame: int, end_frame: int, fps: float
    ) -> dict[str, Any]:
        """Check a signed ordinary garment USD export against the intended frame range.

        Returns complete or partial_prefix only for contiguous authored, time-varying geometry.
        The comparison uses the supplied expected range and FPS. It makes no motion-identity,
        recording-control, or current live document claim.
        """
        from .ordinary_animation_cache import inspect_ordinary_animation_cache

        try:
            return inspect_ordinary_animation_cache(
                engine.context, export_request_id, start_frame, end_frame, fps
            )
        except (ValueError, OSError, RuntimeError, ImportError) as error:
            return {
                "status": "failed",
                "reason_code": str(getattr(error, "reason_code", error)),
                "native_mutation_started": False,
            }

    @register_tool(annotations=MUTATING, structured_output=True)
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

    @register_tool(annotations=MUTATING, structured_output=True)
    def md_app(action: Literal["status", "launch"] = "status") -> dict[str, Any]:
        """Inspect or explicitly launch the installed Marvelous Designer application."""
        return engine.app(action)

    @register_tool(annotations=READ_ONLY, structured_output=True)
    def md_dependency_status() -> dict[str, Any]:
        """Report local MD, ZBrush/GoZ, Blender, scanner, and cloud dependency availability."""
        return engine.context.dependencies()

    @register_tool(annotations=READ_ONLY, structured_output=True)
    def md_capability_search(
        query: str = "",
        domain: str | None = None,
        route: Literal["python_api", "ui_automation", "workflow", "local"] | None = None,
        state: Literal[
            "present", "adapted", "version_changed", "conditional", "unavailable_dependency"
        ]
        | None = None,
        limit: int = 8,
    ) -> dict[str, Any]:
        """Search the documented, runtime-discovered, workflow, and UI capability catalog."""
        return engine.registry.search_summary(
            query,
            domain=domain,
            route=Route(route) if route else None,
            state=CapabilityState(state) if state else None,
            limit=limit,
            runtime="candidate_v4"
            if getattr(context.bridge, "profile_version", None) == 4
            else context.mode,
        )

    @register_tool(annotations=READ_ONLY, structured_output=True)
    def md_capability_describe(capability_id: str) -> dict[str, Any]:
        """Return the route, risk, signatures, selectors, and availability of one capability."""
        try:
            result = engine.registry.get(capability_id).model_dump(mode="json")
            if context.bridge is not None:
                result["installed_binding"] = context.bridge.bindings.get(capability_id)
                result["installed_binding_is_native_evidence"] = False
            return result
        except LookupError as error:
            return {
                "status": "precondition_failed",
                "capability_id": capability_id,
                "error": str(error),
            }

    @register_tool(annotations=READ_ONLY, structured_output=True)
    def md_coverage_report() -> dict[str, Any]:
        """Return classification counts and the strict no-unclassified coverage gate."""
        return {
            **engine.registry.coverage(),
            "marshalling": audit_marshalling_contract(),
        }

    @register_tool(annotations=READ_ONLY, structured_output=True, offload=True)
    def md_read(
        workflow: Literal[
            "ping",
            "scene_info",
            "list_patterns",
            "list_fabrics",
            "arrangement_context",
            "authoring_context",
            "runtime_manifest",
            "observe_pattern_binding",
            "list_graphic_styles",
            "pattern_bounds_3d",
            "qt_snapshot",
            "qt_animation_state",
            "qt_action_state",
            "qt_object_meta",
        ],
        arguments: dict[str, Any] | None = None,
        pid: int | None = None,
        timeout: float = 120.0,
    ) -> dict[str, Any]:
        """Read the scene or catalog without offering mutation or external actions."""
        allowed = {
            "ping",
            "scene_info",
            "list_patterns",
            "list_fabrics",
            "arrangement_context",
            "authoring_context",
            "runtime_manifest",
            "observe_pattern_binding",
            "list_graphic_styles",
            "pattern_bounds_3d",
            "qt_snapshot",
            "qt_animation_state",
            "qt_action_state",
            "qt_object_meta",
        }
        if workflow not in allowed:
            return {"status": "precondition_failed", "reason_code": "READ_WORKFLOW_REQUIRED"}
        return engine.workflow(workflow, arguments, pid=pid, timeout=timeout)

    @register_tool(annotations=GUARDED, structured_output=True, offload=True)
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
        checkpoint: bool | None = None,
        as_job: bool = False,
    ) -> dict[str, Any]:
        """Invoke an MD API through the resident bridge, optionally returning a job handle.

        checkpoint: None (default) saves an automatic safety .zprj only before destructive
        calls; True forces one, False skips it. Prefer md_api_batch for many calls.
        """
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
            return local_job_ack(job.id)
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

    @register_tool(annotations=GUARDED, structured_output=True, offload=True)
    def md_api_batch(
        calls: list[dict[str, Any]],
        pid: int | None = None,
        confirmation_token: str | None = None,
        timeout: float = 600.0,
        checkpoint: bool | None = None,
        stop_on_error: bool = True,
        return_values: Literal["all", "refs", "errors"] = "all",
        as_job: bool = False,
        intent_id: str | None = None,
    ) -> dict[str, Any]:
        """Run up to 5000 MD API calls in ONE dispatch (garment builds, readbacks, QA).

        calls=[{id?, module, function, args?, kwargs?, expect?}] with module in export_api,
        import_api, pattern_api, fabric_api, utility_api. Args may reference an earlier result:
        {"$ref": "<id>"} or {"$ref": "<id>", "key": k}. expect: a literal (e.g. true), or
        {"not": v}, {"type": "int"}, {"min": n}. Each call is checked like md_api_invoke; the
        batch carries its highest risk and a destructive/external batch needs one confirmation.
        stop_on_error stops at the first failure (earlier calls stay applied: MD has no undo).
        return_values: all | refs (only calls with an id) | errors. Simulate is not allowed:
        use md_simulation_run.
        """
        return engine.api_batch(
            calls,
            pid=pid,
            confirmation_token=confirmation_token,
            timeout=timeout,
            checkpoint=checkpoint,
            stop_on_error=stop_on_error,
            return_values=return_values,
            as_job=as_job,
            intent_id=intent_id,
        )

    @register_tool(annotations=READ_ONLY, structured_output=True)
    def md_project_state(path: str, name_prefix: str = "") -> dict[str, Any]:
        """Per-pattern state stored in a saved .zprj/.zpac (no MD needed).

        Returns, in pattern index order: name, pressure, shrinkage_weft_pct/warp_pct, layer,
        active, solidified, frozen, collision_thickness_mm — including values the API cannot
        read (freeze, pressure, active). Reflects the file as saved: save first to inspect
        the open scene.
        """
        from .project_state import project_state

        target = Path(path).expanduser()
        if not target.is_absolute() or not target.is_file():
            return {
                "status": "precondition_failed",
                "error": "path must be an existing absolute file",
            }
        try:
            return {"status": "ok", "result": project_state(target, name_prefix)}
        except (OSError, ValueError, KeyError) as error:
            return {"status": "precondition_failed", "error": f"{type(error).__name__}: {error}"}

    @register_tool(annotations=GUARDED, structured_output=True, offload=True)
    def md_visual_capture(
        mode: Literal[
            "multi_view",
            "snapshot_3d",
            "snapshot_2d",
            "turntable",
            "render",
            "video",
        ],
        output_dir: str,
        width: int = 1024,
        height: int = 1024,
        views: list[str] | None = None,
        count: int = 8,
        camera_index: int = 0,
        max_render_time: float = 30.0,
        start_frame: int = 0,
        end_frame: int = 30,
        fps: int = 30,
        show_avatar: bool = True,
        fallback_to_std_views: bool = True,
        custom_view_name: str | None = None,
        zcmr_path: str | None = None,
        auto_zcmr_from_3d_window: bool = True,
        fallback_to_snapshot_3d: bool = False,
        pid: int | None = None,
        timeout: float = 120.0,
    ) -> dict[str, Any]:
        """Capture verified 3D/2D PNG snapshots, turntables, raytraced renders, or video from MD.

        Works across both unified V4 deployments and resident Windows sessions; verifies every
        emitted image via PNG IHDR + zlib non-blank pixel entropy check (or MP4/AVI header check).
        """
        from .policy.paths import is_within
        from .workflows.visual import VisualCaptureRunner

        out_root = Path(output_dir)
        if not out_root.is_absolute():
            return {
                "status": "precondition_failed",
                "reason_code": "VISUAL_OUTPUT_DIR_MUST_BE_ABSOLUTE",
            }
        if context.mode == "offline" and context.bridge is None:
            return {
                "status": "precondition_failed",
                "reason_code": "VISUAL_CAPTURE_REQUIRES_LIVE_RUNTIME",
            }
        resolved_out = out_root.resolve(strict=False)
        if context.bridge is not None:
            allowed_roots = tuple(context.bridge.output_roots)
            if not allowed_roots or not any(
                is_within(resolved_out, Path(root).resolve(strict=False))
                for root in allowed_roots
            ):
                return {
                    "status": "precondition_failed",
                    "reason_code": "VISUAL_OUTPUT_OUTSIDE_ALLOWED_ROOTS",
                    "requested_output_dir": str(resolved_out),
                    "allowed_roots": [
                        str(Path(root).resolve(strict=False)) for root in allowed_roots
                    ],
                }
        else:
            # In ordinary authoring / windows_legacy mode (no V3/V4 bridge sandbox),
            # allow any absolute non-system user directory, matching md_api_invoke exports.
            system_roots = (
                Path(os.environ.get("SYSTEMROOT", r"C:\Windows")).resolve(strict=False),
                Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")).resolve(strict=False),
            )
            if any(is_within(resolved_out, sys_root) for sys_root in system_roots):
                return {
                    "status": "precondition_failed",
                    "reason_code": "VISUAL_OUTPUT_OUTSIDE_ALLOWED_ROOTS",
                    "requested_output_dir": str(resolved_out),
                    "error": "Refusing to write visual capture outputs inside OS system directory",
                }

        def _adapt_v4_to_v2(value: Any) -> Any:
            if isinstance(value, list):
                return [_adapt_v4_to_v2(item) for item in value]
            if isinstance(value, tuple):
                return [_adapt_v4_to_v2(item) for item in value]
            if isinstance(value, dict):
                tag = value.get("$codec")
                if tag == "native" and isinstance(value.get("type"), str):
                    fields = value.get("fields") or {}
                    return {
                        "$type": value["type"],
                        "fields": {k: _adapt_v4_to_v2(v) for k, v in fields.items()},
                    }
                if tag == "enum":
                    return value.get("value", value.get("name"))
                if tag == "tuple" and isinstance(value.get("items"), list):
                    return [_adapt_v4_to_v2(item) for item in value["items"]]
                if tag == "map" and isinstance(value.get("items"), list):
                    return {
                        _adapt_v4_to_v2(pair[0]): _adapt_v4_to_v2(pair[1])
                        for pair in value["items"]
                        if isinstance(pair, (list, tuple)) and len(pair) == 2
                    }
                return {k: _adapt_v4_to_v2(v) for k, v in value.items()}
            return value

        session = (
            context.bridge.session(pid)
            if context.bridge is not None
            else SimpleNamespace(
                call=lambda op, timeout=timeout: engine.api_invoke(
                    op["module"],
                    op["function"],
                    _adapt_v4_to_v2(op.get("args", [])),
                    _adapt_v4_to_v2(op.get("kwargs", {})),
                    pid=pid,
                    checkpoint=False,
                    timeout=timeout,
                )
            )
        )
        runner = VisualCaptureRunner(session, output_root=resolved_out)
        try:
            if mode == "multi_view":
                result = runner.capture_multi_view(
                    views=tuple(views) if views else ("front", "back", "left", "right"),
                    width=width,
                    height=height,
                    show_avatar=show_avatar,
                    output_dir=out_root,
                    timeout=timeout,
                )
            elif mode == "snapshot_3d":
                result = runner.capture_snapshot_3d(out_root / "snapshot_3d.png", timeout=timeout)
            elif mode == "snapshot_2d":
                result = runner.capture_pattern_2d(
                    out_root / "pattern_2d.png",
                    width=width,
                    height=height,
                    timeout=timeout,
                )
            elif mode == "turntable":
                result = runner.capture_turntable(
                    out_root / "turntable.png",
                    count=count,
                    width=width,
                    height=height,
                    fallback_to_std_views=fallback_to_std_views,
                    timeout=timeout,
                )
            elif mode == "render":
                result = runner.render_raytraced(
                    out_root / "render.png",
                    camera_index=camera_index,
                    custom_view_name=custom_view_name,
                    zcmr_path=zcmr_path,
                    max_render_time=max_render_time,
                    auto_zcmr_from_3d_window=auto_zcmr_from_3d_window,
                    fallback_to_snapshot_3d=fallback_to_snapshot_3d,
                    timeout=timeout,
                )
            else:
                result = runner.export_animation_video(
                    out_root / "animation.mp4",
                    start_frame=start_frame,
                    end_frame=end_frame,
                    fps=fps,
                    width=width,
                    height=height,
                    timeout=timeout,
                )
        except (OSError, ValueError, RuntimeError) as error:
            return {
                "status": "precondition_failed",
                "reason_code": str(error),
            }
        return {"status": "ok", "mode": mode, "result": result}

    @register_tool(annotations=GUARDED, structured_output=True, offload=True)
    def md_fabric_physics(
        source_path: str = "",
        output_path: str | None = None,
        set: dict[str, float] | None = None,  # noqa: A002 - tool argument name
        scale: dict[str, float] | None = None,
        load: Literal["add", "replace"] | None = None,
        fabric_index: int | None = None,
        apply_to_fabric_index: int | None = None,
        pid: int | None = None,
        confirmation_token: str | None = None,
        timeout: float = 120.0,
    ) -> dict[str, Any]:
        """Read or edit a fabric's physical properties (the MD API has no physics setters).

        Read: only source_path (.zfab) -> fields bending_weft/warp/bias, stretch_weft/warp,
        shear, buckling_ratio (0..1, presets 0.3, rigid ~0.01), buckling_stiffness (0..1),
        thickness_mm, density_gsm, friction, internal_damping (+ raw native keys per block).
        Write: set={field: value} and/or scale={field|'bending'|'stretch': factor} writes an
        edited copy (default under the state root); load='add' adds it as a new fabric,
        load='replace' swaps it into fabric_index in place (patterns keep their assignment;
        the fabric's name and look become the file's, so re-apply colour afterwards).
        In unified V4 mode, pass ``apply_to_fabric_index`` to export, patch, and replace in-place.
        """
        if apply_to_fabric_index is not None and context.bridge is not None:
            from .models import Capability, Risk, Route
            from .policy.paths import is_within
            from .workflows.material_ops import MaterialAuthoringRunner

            allowed_roots = tuple(context.bridge.output_roots)
            staging = (
                Path(output_path).parent.resolve(strict=False)
                if output_path
                else (Path(allowed_roots[0]) / "fabric-physics").resolve(strict=False)
                if allowed_roots
                else None
            )
            if (
                staging is None
                or not allowed_roots
                or not any(
                    is_within(staging, Path(root).resolve(strict=False)) for root in allowed_roots
                )
            ):
                return {
                    "status": "precondition_failed",
                    "reason_code": "FABRIC_PHYSICS_OUTPUT_OUTSIDE_ALLOWED_ROOTS",
                }
            if not getattr(context.bridge, "allow_local_edits", False):
                cap = Capability(
                    id="workflow.fabric_physics_v4",
                    title="Apply live fabric physics patch",
                    domain="material_ops",
                    route=Route.WORKFLOW,
                    risk=Risk.DESTRUCTIVE,
                )
                guarded = engine._guard(
                    cap,
                    {
                        "apply_to_fabric_index": apply_to_fabric_index,
                        "set": set,
                        "scale": scale,
                        "staging": str(staging),
                    },
                    confirmation_token,
                    pid=pid,
                )
                if guarded:
                    return guarded
            session = context.bridge.session(pid)
            runner = MaterialAuthoringRunner(session, staging_root=staging, timeout=timeout)
            return {
                "status": "ok",
                "result": runner.apply_fabric_physics_live(
                    apply_to_fabric_index,
                    set_values=set,
                    scale=scale,
                ),
            }
        return engine.fabric_physics(
            source_path,
            output_path=output_path,
            set_values=set,
            scale=scale,
            load=load,
            fabric_index=fabric_index,
            pid=pid,
            confirmation_token=confirmation_token,
            timeout=timeout,
        )

    @register_tool(annotations=MUTATING, structured_output=True)
    def md_batch_edit(
        batch_id: str,
        steps: list[BatchEditStep],
        pid: int | None = None,
        timeout: float = 120.0,
        confirmation_token: str | None = None,
    ) -> dict[str, Any]:
        """Apply 1–64 authoring setters with one checkpoint and durable per-step outcomes.

        Strict and deliberately slow (live API check, checkpoint, identity re-read between
        steps: about 2N+3 dispatches). For building or bulk edits use md_api_batch.

        Each step has step_id, module, function, args=[index,value], expected_name.
        Supported: pattern_api.SetPatternPieceName, SetPatternLayer,
        SetParticleDistanceOfPattern, SetPatternFreeze, SetPatternHide3D,
        SetPatternStrengthen (bool value); fabric_api.SetFabricName and SetFabricNameW.
        expected_name always identifies the initial catalog, including after a rename.
        Reuse batch_id only to observe identical saved intent; never replay uncertain edits.
        timeout covers all native calls. Poll md_batch_get after a disconnected call.
        """
        return engine.batch_edit(
            [
                step.model_dump(mode="json") if isinstance(step, BatchEditStep) else step
                for step in steps
            ],
            batch_id=batch_id,
            pid=pid,
            timeout=timeout,
            confirmation_token=confirmation_token,
        )

    @register_tool(annotations=READ_ONLY, structured_output=True)
    def md_batch_get(batch_id: str) -> dict[str, Any]:
        """Observe saved authoring batch outcomes without invoking MD or replaying steps."""
        return engine.batch_status(batch_id)

    @register_tool(annotations=MUTATING, structured_output=True)
    def md_simulation_run(
        steps: int,
        chunk_steps: int = 10,
        pid: int | None = None,
        timeout_per_chunk: float = 120.0,
        checkpoint: bool = False,
        intent_id: str | None = None,
    ) -> dict[str, Any]:
        """Start an ordinary-document draping job using at most 10 steps per native call.

        Each dispatch runs ~1.5 s of such calls inside MD (one round trip and one viewport
        refresh per slice). Returns immediately. Observe md_job_get; md_job_cancel stops
        between slices. checkpoint=True saves a safety .zprj first (off by default).
        An in-flight native call cannot be force-cancelled, and a timeout is not replayed.
        Solver history continuity across separate calls is not asserted.
        """
        from .models import DispatchOperation, Risk
        from .shared.authoring_intents import public_payload_sha256
        from .shared.simulation_limits import simulation_steps

        try:
            if type(steps) is not int or not 1 <= steps <= 100000:
                raise ValueError("SIMULATION_STEPS_INVALID")
            simulation_steps([chunk_steps], {})
        except ValueError as error:
            return {"status": "precondition_failed", "error": str(error), "effect_state": "none"}
        if context.bridge is not None:
            from .domain_services import deployment_anchor, submit_domain_job

            deployment = deployment_anchor(context)
            if deployment is None:
                return {
                    "status": "precondition_failed",
                    "reason_code": "DEPLOYMENT_ANCHOR_REQUIRED",
                    "requires": "an installed deployment runtime",
                }
            sim_profiles = context.bridge.domain_profiles.get("simulation") or {}
            profile_id = next(iter(sim_profiles), "default")
            return submit_domain_job(
                kind="domain.simulation",
                request={
                    "deployment": deployment,
                    "domain": "simulation",
                    "profile_id": str(profile_id),
                    "payload": {
                        "steps": steps,
                        "chunk_steps": chunk_steps,
                        "timeout_per_chunk": timeout_per_chunk,
                        "checkpoint": checkpoint,
                        "intent_id": intent_id,
                    },
                    "pid": pid,
                },
                **broker_submission_target(),
            )
        arguments = {"steps": steps, "chunk": chunk_steps}
        operation = DispatchOperation(
            kind="workflow",
            capability_id="workflow.simulate_for",
            workflow="simulate_for",
            kwargs=arguments,
        )
        return engine.authoring_submission(
            {
                "operations": [operation.model_dump(mode="json")],
                "public_payload_sha256": public_payload_sha256(
                    "md_simulation_run",
                    {
                        "steps": steps,
                        "chunk_steps": chunk_steps,
                        "pid": pid,
                        "timeout_per_chunk": timeout_per_chunk,
                        "checkpoint": checkpoint,
                    },
                ),
            },
            capability=engine._workflow_capability("simulate_for", Risk.MUTATING),
            intent_id=intent_id,
            pid=pid,
            timeout=timeout_per_chunk,
            checkpoint=checkpoint,
            as_job=True,
            kind="authoring.simulation",
        )

    def _run_api_job(
        job_id, module, function, args, kwargs, pid, confirmation_token, timeout, checkpoint
    ) -> None:
        if not engine.jobs.begin(job_id):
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

    @register_tool(annotations=GUARDED, structured_output=True)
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

    @register_tool(annotations=GUARDED, structured_output=True)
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
        checkpoint: bool | None = None,
    ) -> None:
        if not engine.jobs.begin(job_id):
            return
        try:
            result = engine.workflow(
                workflow,
                arguments,
                pid=pid,
                confirmation_token=confirmation_token,
                timeout=timeout,
                checkpoint=checkpoint,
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

    @register_tool(annotations=GUARDED, structured_output=True, offload=True)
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
            "morph_patterns",
            "delete_patterns",
            "pattern_bounds_3d",
            "observe_pattern_binding",
            "qt_snapshot",
            "create_semantic_pattern",
            "semantic_sew",
            "set_semantic_grainline",
            "observe_semantic_arrangement",
            "arrange_semantic_pattern",
            "observe_material_inventory",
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
        checkpoint: bool | None = None,
    ) -> dict[str, Any]:
        """Execute a workflow, optionally returning a server-owned job handle.

        checkpoint: None (default) saves an automatic safety .zprj only before
        open_project/new_project/delete_patterns; True also before arrange_pattern/
        place_graphic/import_obj_trim; False skips it (use your own stage checkpoints).

        Ordinary authoring: list_graphic_styles reads the full indexed browser;
        place_graphic requires pattern_index, expected_pattern_name, x, y, width,
        height, rotation, z_offset; image_path OR style_index+expected_style_name;
        face_raw OR face+face_mapping=MD<running build> (MD2026.1.149, MD2026.1.219,
        MD2026.1.263; never reassigns an existing item).
        import_obj_trim takes an absolute path and positive scale (1 = native mm).
        arrangement_context reads the API catalog, which may belong to the last
        loaded avatar. arrange_pattern takes pattern_index, pattern_name,
        arrangement_name, position=[int,int,int], orientation=int, shape=Flat|Curved,
        and optional expected_catalog_fingerprint from arrangement_context.
        morph_patterns takes edits=[{pattern_name, points=[[x, y], ...]}] listing every
        outline point in native order (same count; topology changes need a rebuild).
        delete_patterns takes unique names (destructive; checkpointed). pattern_bounds_3d
        returns named OBJ group bounds in unqualified native coordinates, with
        an optional name_prefix. observe_pattern_binding reads qualified straight
        outer-edge addresses for an exact named pattern and logical panel geometry.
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
                return {
                    **service.submit(prepared_action_id, timeout=timeout),
                    "job_backend": "prepared_observation",
                    "survives_disconnect": True,
                    "poll_tool": "md_job_get",
                }
            submitted = submit_callback(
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
            job = submitted.get("job")
            if isinstance(job, dict) and job.get("id"):
                owned_jobs.add(job["id"])
                return {**submitted, **local_job_ack(job["id"])}
            return submitted
        if prepared_action_id is not None:
            return {"status": "precondition_failed", "error": "prepared_action_id is REST-only"}
        if not as_job:
            return engine.workflow(
                workflow,
                arguments,
                pid=pid,
                confirmation_token=confirmation_token,
                timeout=timeout,
                checkpoint=checkpoint,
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
            checkpoint,
        )
        return local_job_ack(job.id)

    @register_tool(annotations=LOCAL_WRITE, structured_output=True)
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

    @register_tool(annotations=MUTATING, structured_output=True)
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

    @register_tool(annotations=MUTATING, structured_output=True)
    def md_transaction_begin(pid: int | None = None) -> dict[str, Any]:
        """Create one guarded project checkpoint and begin a multi-step edit transaction."""
        return engine.transaction_begin(pid)

    @register_tool(annotations=MUTATING, structured_output=True)
    def md_transaction_commit(transaction_id: str) -> dict[str, Any]:
        """Commit an active transaction while retaining its checkpoint as recovery evidence."""
        return engine.transaction_commit(transaction_id)

    @register_tool(annotations=GUARDED, structured_output=True)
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

    def prepared_job_status(
        observer, job_id, *, wait_ms=0, after_version=None, detail="summary", fields=None
    ):
        validate_projection(detail, fields)
        if type(wait_ms) is not int or not 0 <= wait_ms <= 30_000:
            raise ValueError("wait_ms must be an integer between 0 and 30000")
        deadline = time.monotonic() + wait_ms / 1000
        value = observer.get(job_id)
        baseline = after_version if after_version is not None else job_version(value)
        while wait_ms and job_version(value) == baseline:
            if value.get("status") in TERMINAL_STATUSES and not value.get("observation_allowed"):
                break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            time.sleep(min(0.1, remaining))
            value = observer.get(job_id)
        return public_job_status(
            value,
            after_version=after_version,
            detail=detail,
            fields=fields,
            job_backend="prepared_observation",
            survives_disconnect=True,
        )

    @register_tool(annotations=READ_ONLY, structured_output=True, offload=True)
    def md_job_get(
        job_id: str,
        wait_ms: int = 0,
        after_version: str | int | None = None,
        detail: Literal["summary", "selected"] = "summary",
        fields: list[str] | None = None,
        backend: Literal["broker", "server_owned", "prepared_observation"] | None = None,
        state_root: str | None = None,
    ) -> dict[str, Any]:
        """Observe a server-owned/prepared job without replay; wait for a stored version change.

        wait_ms must be 0..10000 ms (MAX_STATUS_WAIT_MS). Selected fields use safe paths
        such as result.effect_state, completed_steps or artifacts. Full stored results are
        an explicit md://jobs/{job_id}/result resource.
        """
        try:
            broker = ordinary_job_store(state_root)
            try:
                broker.status(job_id)
                found_broker = True
            except LookupError:
                found_broker = False
            if backend == "broker" or (backend is None and found_broker):
                cursor = int(after_version) if after_version is not None else None
                selected = [field.removeprefix("result.") for field in (fields or [])]
                from .broker.store import SELECTED_FIELDS

                selected = [field for field in selected if field in SELECTED_FIELDS]
                value = broker.public_status(
                    job_id,
                    wait_ms=wait_ms,
                    after_version=cursor,
                    detail=detail,
                    fields=selected if detail == "selected" else None,
                )
                return {
                    "status": "ok",
                    "backend": "broker",
                    "job_state": value["state"],
                    "state_root": str(broker.root.resolve()),
                    **value,
                }
            if context.bridge is not None:
                from .prepared_jobs import PreparedJobObserver

                try:
                    return prepared_job_status(
                        PreparedJobObserver(context.state_root / "state-v3.sqlite3"),
                        job_id,
                        wait_ms=wait_ms,
                        after_version=after_version,
                        detail=detail,
                        fields=fields,
                    )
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
                    return {
                        **public_job_status(
                            job.model_dump(mode="json"),
                            after_version=after_version,
                            detail=detail,
                            fields=fields,
                        ),
                        "observation_error": str(error)[:320],
                    }
            return engine.jobs.public_status(
                job_id,
                wait_ms=wait_ms,
                after_version=after_version,
                detail=detail,
                fields=fields,
            )
        except Exception as error:
            msg = str(error)
            payload: dict[str, Any] = {
                "status": "precondition_failed",
                "job_id": job_id,
                "error": msg,
            }
            if msg == "JOB_WAIT_INVALID":
                payload["hint"] = "wait_ms must be an integer between 0 and 10000 ms"
            return payload

    @register_tool(annotations=GUARDED, structured_output=True)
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

    @register_tool(annotations=MUTATING, structured_output=True)
    def md_job_cancel(
        job_id: str,
        backend: Literal["broker", "server_owned", "prepared_observation"] | None = None,
        state_root: str | None = None,
    ) -> dict[str, Any]:
        """Request cooperative cancellation; an in-flight MD call is never force-terminated."""
        try:
            broker = ordinary_job_store(state_root)
            try:
                broker.status(job_id)
                found_broker = True
            except LookupError:
                found_broker = False
            if backend == "broker" or (backend is None and found_broker):
                from .broker.store import public_job_status as broker_view

                value = broker.cancel(job_id)
                return {
                    "status": "ok" if value["state"] == "cancelled" else "cancel_requested",
                    "backend": "broker",
                    "job_state": value["state"],
                    **broker_view(value),
                }
            if context.bridge is not None:
                from .prepared_jobs import PreparedJobObserver

                try:
                    value = PreparedJobObserver(
                        context.state_root / "state-v3.sqlite3"
                    ).cancel_observation(job_id)
                    return public_job_status(
                        value,
                        job_backend="prepared_observation",
                        survives_disconnect=True,
                    )
                except LookupError:
                    pass
            return public_job_status(engine.jobs.cancel(job_id).model_dump(mode="json"))
        except Exception as error:
            msg = str(error)
            payload: dict[str, Any] = {
                "status": "precondition_failed",
                "job_id": job_id,
                "error": msg,
            }
            if msg == "JOB_WAIT_INVALID":
                payload["hint"] = "wait_ms must be an integer between 0 and 10000 ms"
            return payload

    def ordinary_job_store(state_root=None):
        from .broker.store import JobStore as DurableStore
        from .broker.store import broker_root

        root = broker_root().resolve()
        if state_root is not None and Path(state_root).resolve() != root:
            raise ValueError("BROKER_STATE_ROOT_MISMATCH")
        return DurableStore(root)

    @register_tool(annotations=READ_ONLY, structured_output=True)
    def md_job_find(
        intent_id: str, payload_sha256: str | None = None, state_root: str | None = None
    ) -> dict[str, Any]:
        """Recover a lost submit acknowledgement from durable intent identity; never replay."""
        from .broker.control import find_intent

        try:
            return find_intent(intent_id, payload_sha256, root=ordinary_job_store(state_root).root)
        except (ValueError, OSError) as error:
            return {"status": "precondition_failed", "error": str(error), "intent_id": intent_id}

    def _make_domain_tool(domain: str):
        def domain_tool(
            action: str,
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
        actions = {"search", "execute", *DOMAIN_ALIASES.get(domain, {})}
        if domain == "retopology" and context.bridge is not None:
            actions.add("info")
        domain_tool.__annotations__["action"] = Literal[tuple(sorted(actions))]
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
        if tool_mode == "compat" or (tool_mode == "advanced" and context.mode != "offline"):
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

    @mcp.resource("md://jobs/{job_id}/result", mime_type="application/json")
    def job_result_resource(job_id: str) -> str:
        """Explicit raw retrieval; reading the retained result never starts native work."""
        try:
            result = ordinary_job_store().status(job_id)["result"]
            return json.dumps(result, ensure_ascii=False, default=str)
        except LookupError:
            pass
        if context.bridge is not None:
            from .prepared_jobs import PreparedJobObserver

            try:
                record = PreparedJobObserver(context.state_root / "state-v3.sqlite3").get(job_id)
                return json.dumps(record.get("result"), ensure_ascii=False, default=str)
            except LookupError:
                pass
        return json.dumps(engine.jobs.get(job_id).result, ensure_ascii=False, default=str)

    @mcp.resource("md://batches/{batch_id}", mime_type="application/json")
    def batch_resource(batch_id: str) -> str:
        return json.dumps(
            engine.batch_status(batch_id, details=True), ensure_ascii=False, default=str
        )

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

    def candidate_inspection(inspection: str, pid, *, wait_ms: int = 1000, **parameters):
        """Candidate reads are durable jobs; no bootstrap/session on the client."""
        if context.bridge is None or getattr(context.bridge, "profile_version", None) != 4:
            return None
        from .domain_services import deployment_anchor, submit_domain_job

        deployment = deployment_anchor(context)
        if deployment is None:
            return {"status": "precondition_failed", "reason_code": "DEPLOYMENT_ANCHOR_REQUIRED"}
        return submit_domain_job(
            kind="domain.read",
            wait_ms=wait_ms,
            **broker_submission_target(),
            request={
                "deployment": deployment,
                "pid": pid,
                "payload": {"inspection": inspection, **parameters},
            },
        )

    @register_tool(annotations=READ_ONLY, structured_output=True)
    def md_scene_inspect(pid: int | None = None, wait_ms: int = 1000) -> dict[str, Any]:
        """Collect managed refs; briefly wait for a candidate read before returning its handle."""
        if context.bridge is None:
            return {"status": "precondition_failed", "reason_code": "V3_BRIDGE_REQUIRED"}
        submitted = candidate_inspection("scene", pid, wait_ms=wait_ms)
        if submitted is not None:
            return submitted
        from .domain_services import scene_inspection_result

        return scene_inspection_result(context.bridge.session(pid).inspect().value)

    @register_tool(annotations=READ_ONLY, structured_output=True)
    def md_geometry_inspect(
        pattern_ref: str, pid: int | None = None, wait_ms: int = 1000
    ) -> dict[str, Any]:
        """Observe native outlines. Candidate v4 returns a durable job acknowledgement."""
        if context.bridge is None:
            return {"status": "precondition_failed", "reason_code": "V3_BRIDGE_REQUIRED"}
        submitted = candidate_inspection("geometry", pid, wait_ms=wait_ms, pattern_ref=pattern_ref)
        if submitted is not None:
            return submitted
        from .geometry_inspection import inspect_pattern_geometry

        return inspect_pattern_geometry(context.bridge.session(pid), pattern_ref)

    @register_tool(annotations=READ_ONLY, structured_output=True)
    def md_mesh_counts_inspect(
        pattern_ref: str, pid: int | None = None, wait_ms: int = 1000
    ) -> dict[str, Any]:
        """Acquire the raw native mesh-type map; never confirms applied retopology."""
        if context.bridge is None:
            return {"status": "precondition_failed", "reason_code": "V3_BRIDGE_REQUIRED"}
        submitted = candidate_inspection(
            "mesh_counts", pid, wait_ms=wait_ms, pattern_ref=pattern_ref
        )
        if submitted is not None:
            return submitted
        from .mesh_inspection import inspect_mesh_counts

        return inspect_mesh_counts(context.bridge.session(pid), pattern_ref)

    @register_tool(annotations=READ_ONLY, structured_output=True)
    def md_simulation_inspect(pid: int | None = None, wait_ms: int = 1000) -> dict[str, Any]:
        """Read simulation inputs. Candidate v4 returns a durable read-job acknowledgement."""
        if context.bridge is None:
            return {"status": "precondition_failed", "reason_code": "V3_BRIDGE_REQUIRED"}
        submitted = candidate_inspection("simulation", pid, wait_ms=wait_ms)
        if submitted is not None:
            return submitted
        from .simulation_inspection import inspect_simulation_inputs

        return inspect_simulation_inputs(context.bridge.session(pid))

    @register_tool(annotations=READ_ONLY, structured_output=True)
    def md_internal_records(
        pattern_ref: str, pid: int | None = None, wait_ms: int = 1000
    ) -> dict[str, Any]:
        """Read internal-line fields. Candidate v4 returns a durable job acknowledgement."""
        if context.bridge is None:
            return {"status": "precondition_failed", "reason_code": "V3_BRIDGE_REQUIRED"}
        submitted = candidate_inspection("internal", pid, wait_ms=wait_ms, pattern_ref=pattern_ref)
        if submitted is not None:
            return submitted
        from .internal_records_inspection import inspect_internal_records

        return inspect_internal_records(context.bridge.session(pid), pattern_ref)

    @register_tool(annotations=LOCAL_WRITE, structured_output=True)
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

    @register_tool(annotations=READ_ONLY, structured_output=True)
    def md_plan_seal(
        edits: list[dict[str, Any]], output_path: str | None = None, pid: int | None = None
    ) -> dict[str, Any]:
        """Seal edits using a fresh native snapshot and the server's reviewed contracts."""
        submitted = candidate_inspection("seal", pid, edits=edits, output_path=output_path)
        if submitted is not None:
            return submitted
        return workflow_runner(pid).seal_plan(edits, output_path=output_path)

    @register_tool(annotations=GUARDED, structured_output=True)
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

    @register_tool(annotations=READ_ONLY, structured_output=True)
    def md_plan_status(plan_id: str, pid: int | None = None) -> dict[str, Any]:
        """Observe a plan without replaying native calls."""
        return stored_plan_runner(plan_id).get(plan_id)

    @register_tool(annotations=MUTATING, structured_output=True)
    def md_plan_cancel(plan_id: str, pid: int | None = None) -> dict[str, Any]:
        """Request cancellation between native operations; cannot force-stop MD."""
        return stored_plan_runner(plan_id).request_cancel(plan_id)

    @register_tool(annotations=GUARDED, structured_output=True)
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

    @register_tool(annotations=READ_ONLY, structured_output=True)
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

    @register_tool(annotations=READ_ONLY, structured_output=True)
    def md_profile_status(profile: str, current_key: dict[str, Any]) -> dict[str, Any]:
        """Evaluate stored scoped evidence; supplying a hash never records a successful check."""
        if context.bridge is None:
            return {"status": "precondition_failed", "reason_code": "V3_BRIDGE_REQUIRED"}
        from .evidence import EvidenceStore, evaluate_profile_gate

        store = EvidenceStore(context.state_root / "profile-evidence", context.bridge.secret)
        return evaluate_profile_gate(profile, store.records(), current_key=current_key)

    @register_tool(annotations=READ_ONLY, structured_output=True)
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

    @register_tool(annotations=READ_ONLY, structured_output=True)
    def md_recipe_compile(
        recipe: dict[str, Any], native_unit: str, approximation_tolerance_mm: float | None = None
    ) -> dict[str, Any]:
        """Validate unit-bearing contour/curve intent. Never guesses MD edge order."""
        from .domain_services import compile_recipe

        return compile_recipe(
            recipe, native_unit=native_unit, approximation_tolerance_mm=approximation_tolerance_mm
        )

    @register_tool(annotations=GUARDED, structured_output=True)
    def md_domain_run(
        domain: Literal[
            "recipe",
            "export",
            "simulation",
            "animation",
            "advanced",
            "avatar",
            "visual",
            "pattern_ops",
            "sewing_ops",
            "material_ops",
            "physics",
            "hardware_graphics",
            "avatar_arrange",
            "uv_mesh_io",
        ],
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

    @register_tool(annotations=GUARDED, structured_output=True)
    def md_broker_submit(kind: str, request: dict[str, Any], wait_ms: int = 0) -> dict[str, Any]:
        """Queue one durable broker job. The broker, not this client, owns execution.

        Starts the resident broker for this state root when none is running, then returns the
        durable job row. Closing this MCP transport does not cancel or join the job.
        """
        from .broker.client import BrokerClient
        from .broker.named_pipe import BrokerUnavailable
        from .broker.store import DuplicateJob

        try:
            return BrokerClient(installed_broker_root()).submit(kind, request, wait_ms=wait_ms)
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

    @register_tool(annotations=READ_ONLY, structured_output=True)
    def md_broker_status(
        job_id: str,
        wait_ms: int = 0,
        after_version: int | None = None,
        detail: Literal["summary", "selected"] = "summary",
        fields: list[str] | None = None,
        steps: list[int] | None = None,
    ) -> dict[str, Any]:
        """Compact durable state; wait up to 10000 ms for a version change.

        Use detail=selected with fields such as artifacts, path, counts, patterns,
        scene, geometry, simulation or result. steps selects up to 20 zero-based
        result step indices. Truncated data retains an original result reference.
        """
        from .broker.client import BrokerClient

        try:
            return BrokerClient(installed_broker_root()).status(
                job_id,
                wait_ms=wait_ms,
                after_version=after_version,
                detail=detail,
                fields=fields,
                steps=steps,
            )
        except LookupError as error:
            return {"status": "not_found", "job_id": job_id, "reason_code": str(error)}
        except (TypeError, ValueError) as error:
            return {"status": "rejected", "job_id": job_id, "reason_code": str(error)}

    @register_tool(annotations=READ_ONLY, structured_output=True)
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

    @register_tool(annotations=READ_ONLY, structured_output=True)
    def md_broker_events(job_id: str, after: int = 0, limit: int = 50) -> dict[str, Any]:
        """One bounded event page; pass next_cursor as after on the next call."""
        from .broker.client import BrokerClient

        try:
            return BrokerClient(installed_broker_root()).events(job_id, after=after, limit=limit)
        except LookupError as error:
            return {"status": "not_found", "job_id": job_id, "reason_code": str(error)}
        except (TypeError, ValueError) as error:
            return {"status": "rejected", "job_id": job_id, "reason_code": str(error)}

    @register_tool(annotations=MUTATING, structured_output=True)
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
        "--tool-mode",
        choices=("core", "advanced", "compat"),
        default=os.environ.get("MARVD_TOOL_MODE", "core"),
        help="core: runtime tools; advanced: add diagnostics/domain wrappers; compat: all tools",
    )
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
    server = create_server(context, tool_mode=args.tool_mode)
    try:
        server.run(transport="stdio")
    finally:
        server.close()
