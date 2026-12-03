"""Runtime factories. No platform API is imported by the pure core."""

from __future__ import annotations

import os
from pathlib import Path

from .runtime_context import RuntimeContext


def create_offline_runtime(state_root: Path | None = None) -> RuntimeContext:
    from .config import STATE_ROOT

    return RuntimeContext(state_root=state_root or STATE_ROOT / "offline")


def create_windows_runtime(state_root: Path | None = None) -> RuntimeContext:
    if os.name != "nt":
        raise RuntimeError("Windows runtime requires Windows; use offline planning explicitly")
    from .config import STATE_ROOT
    from .ipc import DispatcherClient
    from .ordinary_garment import OrdinaryGarmentAuthoringFactory
    from .ordinary_garment_phases import OrdinaryGarmentPhaseFactory
    from .process import dependency_status, find_md_instances, launch_md, select_instance
    from .security import load_or_create_secret

    root = Path(state_root or STATE_ROOT)
    # Selecting MD scans every process and reads MD's environment; doing that once per call
    # cost more than the call itself. A client is reused while its exact process (PID and
    # start time) lives; an automatic selection (pid=None) is re-checked every 30 s so a
    # second MD instance is still noticed.
    clients: dict[int | None, tuple[float, int, int, DispatcherClient]] = {}

    def ui_factory(pid):
        from .ui import UIAutomation

        return UIAutomation(pid)

    def dispatcher_factory(pid):
        import contextlib
        import time

        from .shared.pump_protocol import process_start_time
        from .ui_bootstrap import require_matching_state_root

        cached = clients.get(pid)
        if cached is not None:
            created, target_pid, started, client = cached
            try:
                same = process_start_time(target_pid) == started
            except (OSError, RuntimeError, ValueError):
                same = False
            if same and (pid is not None or time.monotonic() - created < 30.0):
                return client
            clients.pop(pid, None)
        target_pid = int(select_instance(pid)["pid"])
        require_matching_state_root(target_pid, root)

        def bootstrap(request_id, timeout=30.0):
            from .ui_bootstrap import invoke_dispatcher

            invoke_dispatcher(target_pid, request_id, timeout=timeout)

        client = DispatcherClient(
            pid=target_pid,
            bootstrap=bootstrap,
            requests_dir=root / "requests",
            responses_dir=root / "responses",
            secret=load_or_create_secret(root / "secret.bin"),
        )
        # An unidentifiable process is simply not cached.
        with contextlib.suppress(OSError, RuntimeError, ValueError):
            clients[pid] = (time.monotonic(), target_pid, process_start_time(target_pid), client)
        return client

    return RuntimeContext(
        state_root=root,
        output_roots=(root / "artifacts",),
        mode="windows_legacy",
        domain_factories={
            "garment_authoring": OrdinaryGarmentAuthoringFactory(),
            "ordinary_garment_phases": OrdinaryGarmentPhaseFactory(),
        },
        dispatcher_factory=dispatcher_factory,
        ui_factory=ui_factory,
        instances=find_md_instances,
        dependencies=dependency_status,
        launch=launch_md,
    )


def create_v3_runtime(
    deployment_path: Path,
    *,
    allow_local_edits: bool = False,
    allow_local_restore: bool = False,
    restore_grant: dict | None = None,
) -> RuntimeContext:
    if os.name != "nt":
        raise RuntimeError("The installed MD bridge requires Windows")
    from .native_runtime import NativeBridge, V3Facade
    from .process import dependency_status, find_md_instances, launch_md

    bridge = NativeBridge(
        deployment_path,
        allow_local_edits=allow_local_edits,
        allow_local_restore=allow_local_restore,
        restore_grant=restore_grant,
    )
    from .generated_finalizer_source import build_installed_finalizer_sources

    bridge.observation_adapters["generated_finalizer_sources_v1"] = (
        build_installed_finalizer_sources(bridge)
    )
    if bridge.domain_profiles.get("generated_finalizer"):
        from .generated_journey import install_generated_journey
        from .installed_generated_bundle import GENERATED_BUNDLE

        install_generated_journey(bridge, installed_bundle=GENERATED_BUNDLE)
    # Register concrete MD .263 garment authoring route ONLY when all required .263
    # capabilities AND an installed recipe profile are present, without clobbering any
    # explicitly installed route registry.
    existing_routes = bridge.observation_adapters.get("native_garment_routes_v1")
    recipe_profiles = bridge.domain_profiles.get("recipe") or {}
    if not existing_routes and recipe_profiles:
        from .concrete_garment_routes import (
            DEFAULT_CAPABILITY_IDS_263,
            build_concrete_garment_route_263,
        )

        if set(DEFAULT_CAPABILITY_IDS_263).issubset(bridge.bindings):
            installed_recipe_profile_id = next(iter(recipe_profiles))
            concrete_route = build_concrete_garment_route_263(
                recipe_profile_id=str(installed_recipe_profile_id),
                capability_ids=tuple(sorted(bridge.bindings)),
            )
            bridge.observation_adapters["native_garment_routes_v1"] = {
                concrete_route.profile_id: concrete_route
            }
    from .domain_runtime import build_domain_factories

    return RuntimeContext(
        state_root=bridge.root,
        output_roots=bridge.output_roots,
        mode="windows_v3",
        bridge=bridge,
        domain_factories=build_domain_factories(bridge),
        dispatcher_factory=lambda pid: V3Facade(bridge.session(pid)),
        ui_factory=lambda pid: bridge.session(pid).ui,
        instances=find_md_instances,
        dependencies=dependency_status,
        launch=launch_md,
        closers=[bridge.transactions.close],
    )
