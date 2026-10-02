"""Install-time profile data selects fixed domain code, never executable tool input."""

from __future__ import annotations

from pathlib import Path

from .contracts import runtime_fingerprint


def build_domain_factories(bridge):
    def configuration(domain, profile_id):
        profiles = bridge.domain_profiles.get(domain, {})
        if not isinstance(profiles, dict) or profile_id not in profiles:
            raise ValueError("DOMAIN_PROFILE_NOT_INSTALLED")
        return profiles[profile_id]

    def export_factory(session, profile_id):
        from .presets.export_profiles import ReviewedExportBinding, profile_from_mapping
        from .workflows.export import ExportRunner

        config = configuration("export", profile_id)
        if config.get('kind') == 'project_zprj':
            from .workflows.project_export import ProjectBundleRunner

            if set(config) != {'kind', 'output_root', 'filename', 'required_level'}:
                raise ValueError('PROJECT_EXPORT_PROFILE_FIELDS_INVALID')
            project = ProjectBundleRunner(
                session,
                output_root=config['output_root'],
                filename=config['filename'],
                required_level=config['required_level'],
            )

            def execute_project(payload, *, cancel=lambda: False):
                if set(payload) - {'timeout'}:
                    raise ValueError('PROJECT_EXPORT_PAYLOAD_FIELDS_INVALID')
                if cancel():
                    return {'status': 'cancelled', 'effect_state': 'none'}
                return project.run(timeout=payload.get('timeout', 120))

            return execute_project
        inspectors = dict(bridge.format_inspectors)
        if config.get('fbx_inspector') is not None:
            from .artifacts.blender_fbx import BlenderFbxInspector

            inspector_config = dict(config['fbx_inspector'])
            if inspector_config.pop('kind', None) != 'blender_binary_fbx':
                raise ValueError('FBX_INSPECTOR_PROFILE_UNSUPPORTED')
            inspectors['fbx'] = BlenderFbxInspector(
                evidence_root=bridge.root / 'fbx-evidence', **inspector_config
            )
        profile = profile_from_mapping(config["profile"])
        values = dict(config["binding"])
        values["inactive_fields"] = frozenset(values.get("inactive_fields", []))
        values["unavailable_fields"] = frozenset(values.get("unavailable_fields", []))
        values["unavailable_field_evidence"] = dict(values.get("unavailable_field_evidence", {}))
        binding = ReviewedExportBinding(**values)
        actual_fingerprint = runtime_fingerprint(session.read("runtime_manifest"))
        root = Path(config["output_root"]).resolve()
        if root not in tuple(path.resolve() for path in bridge.output_roots):
            raise ValueError("EXPORT_ROOT_NOT_APPROVED")
        session.inspect()
        protected = (Path(session.original_path),) if session.original_path else ()
        consumer = None
        if config.get('consumer') is not None:
            consumer_config = dict(config['consumer'])
            kind = consumer_config.pop('kind', None)
            if not profile.consumer_id:
                raise ValueError('EXPORT_CONSUMER_PROFILE_UNSUPPORTED')
            if kind == 'blender_obj':
                from .artifacts.blender_consumer import BlenderObjConsumer

                if profile.format != 'obj':
                    raise ValueError('EXPORT_CONSUMER_PROFILE_UNSUPPORTED')
                consumer = BlenderObjConsumer(
                    consumer_id=profile.consumer_id,
                    evidence_root=bridge.root / 'consumer-evidence',
                    **consumer_config,
                )
            elif kind == 'blender_mesh_import':
                from .artifacts.mesh_import_consumer import MeshImportConsumer

                consumer_format = consumer_config.pop('format', None)
                if consumer_format != profile.format:
                    raise ValueError('EXPORT_CONSUMER_FORMAT_MISMATCH')
                consumer = MeshImportConsumer(
                    format=consumer_format,
                    consumer_id=profile.consumer_id,
                    evidence_root=bridge.root / 'consumer-evidence',
                    **consumer_config,
                )
            elif kind == 'usd_mesh_extents':
                from .artifacts.usd_mesh_consumer import UsdMeshConsumer

                if profile.format != 'usd':
                    raise ValueError('EXPORT_CONSUMER_PROFILE_UNSUPPORTED')
                consumer = UsdMeshConsumer(
                    consumer_id=profile.consumer_id,
                    evidence_root=bridge.root / 'consumer-evidence',
                    **consumer_config,
                )
            else:
                raise ValueError('EXPORT_CONSUMER_PROFILE_UNSUPPORTED')
        runner = ExportRunner(
            session,
            output_root=root,
            binding=binding,
            runtime_fingerprint=actual_fingerprint,
            approved_source_roots=tuple(
                Path(path) for path in config.get("approved_source_roots", [])
            ),
            protected_paths=protected,
            consumer=consumer,
            inspectors=inspectors,
            normalize_identical_mtl=config.get('normalize_identical_mtl', False),
        )

        def execute(payload, *, cancel=lambda: False):
            if set(payload) - {"timeout"}:
                raise ValueError(
                    "EXPORT_PAYLOAD_FIELDS_INVALID: choose output options through a reviewed "
                    "profile"
                )
            if cancel():
                return {"status": "cancelled", "effect_state": "none"}
            return runner.run(
                profile, filename=profile.expected_files[0], timeout=payload.get("timeout", 120)
            )

        return execute

    def recipe_factory(session, profile_id):
        from .domain_services import parse_recipe
        from .geometry.model import GeometryTolerance
        from .workflows.recipes import RecipeRunner

        config = configuration("recipe", profile_id)
        if config.get('unit_evidence_id') is not None:
            from .geometry_probe import observed_pattern_unit

            unit = observed_pattern_unit(session.read('runtime_manifest'), session.instance)
            if (
                config['unit_evidence_id'] != unit['evidence_id']
                or config['native_unit'] != unit['unit']
            ):
                raise ValueError('RECIPE_NATIVE_UNIT_EVIDENCE_MISMATCH')
        adapters = bridge.observation_adapters

        def bound_observer(adapter, method):
            """Accept either a plain callable or an adapter object exposing `method`.

            RecipeRunner calls the observer as `observer(session, snapshot, ...)`, so a
            class-shaped adapter must be bound to that method here.
            """
            if adapter is None:
                return None
            candidate = getattr(adapter, method, None)
            if callable(candidate):
                return candidate
            return adapter if callable(adapter) else None

        pattern_observer = bound_observer(
            adapters.get(config.get("pattern_observer")), "observe_pattern"
        )
        seam_observer = bound_observer(adapters.get(config.get("seam_observer")), "observe_seams")
        contract = bridge.sewing_contracts.get(profile_id)
        runner = RecipeRunner(
            session,
            native_unit=config["native_unit"],
            observe_pattern=pattern_observer,
            observe_seams=seam_observer,
            sewing_contract=contract,
            tolerance=GeometryTolerance(**config.get("tolerance", {})),
            mapping_tolerance_mm=config["mapping_tolerance_mm"],
            approximation_tolerance_mm=config.get("approximation_tolerance_mm"),
        )

        def execute(payload, *, cancel=lambda: False):
            if set(payload) - {"recipe", "timeout_per_call"}:
                raise ValueError("RECIPE_PAYLOAD_FIELDS_INVALID")
            if cancel():
                return {"status": "cancelled", "effect_state": "none"}
            return runner.run(
                parse_recipe(payload["recipe"]),
                timeout_per_call=payload.get("timeout_per_call", 120),
            )

        return execute

    def make_simulation(session, config):
        from .adapters.simulation import NativeBindingMap
        from .atomic import read_json
        from .config import OFFICIAL_MANIFEST_PATH
        from .presets.simulation_profiles import RuntimeSimulationMapping, SimulationProfile
        from .workflows.simulation import SimulationRunner

        roles = NativeBindingMap(
            read_json(OFFICIAL_MANIFEST_PATH),
            session.read("runtime_manifest"),
            bridge.bindings,
            config["roles"],
        )
        observation = bridge.observation_adapters.get(config["arrangement_observer"])
        if observation is None:
            raise ValueError("ARRANGEMENT_OBSERVER_UNAVAILABLE")
        continuity = None
        if config.get('continuity_evidence') is not None:
            from .presets.simulation_profiles import ContinuityEvidence

            continuity = ContinuityEvidence(**config['continuity_evidence'])
            if (
                continuity.runtime_fingerprint != roles.runtime_fingerprint
                or continuity.runtime_fingerprint != session.inspect().value['runtime_fingerprint']
            ):
                raise ValueError('CONTINUITY_EVIDENCE_RUNTIME_MISMATCH')
        runtime = RuntimeSimulationMapping(
            **{**config["runtime"], "settings": tuple(config["runtime"].get("settings", []))}
        )
        geometry_config = config.get("geometry_observer")
        if isinstance(geometry_config, dict):
            if (
                not {"kind", "export_profile_id"} <= set(geometry_config)
                or set(geometry_config)
                - {"kind", "export_profile_id", "calibration_export_profile_id"}
                or geometry_config["kind"] != "native_obj_export"
            ):
                raise ValueError("SIMULATION_GEOMETRY_OBSERVER_CONFIG_INVALID")
            from .simulation_geometry import NativeObjGeometryObserver

            export_id = geometry_config["export_profile_id"]
            reference_id = geometry_config.get("calibration_export_profile_id")
            reference = (
                NativeObjGeometryObserver(
                    session,
                    export_factory(session, reference_id),
                    profile_config=configuration("export", reference_id),
                )
                if reference_id is not None
                else None
            )
            geometry_observer = NativeObjGeometryObserver(
                session,
                export_factory(session, export_id),
                profile_config=configuration("export", export_id),
                calibration_reference=reference,
            )
        else:
            geometry_observer = bridge.observation_adapters.get(geometry_config)
        runner = SimulationRunner(
            session,
            roles,
            runtime,
            arrangement_observer=lambda snapshot: observation(session, snapshot),
            geometry_observer=geometry_observer,
            settings_observer=bridge.observation_adapters.get(config.get("settings_observer")),
            continuity=continuity,
        )

        return runner, SimulationProfile(**config["profile"])

    def simulation_factory(session, profile_id):
        from .adapters.avatar import AvatarSource

        config = configuration("simulation", profile_id)
        runner, profile = make_simulation(session, config)

        def execute(payload, *, cancel=lambda: False):
            if set(payload) != {"avatar"}:
                raise ValueError("SIMULATION_PAYLOAD_FIELDS_INVALID")
            plan = runner.prepare(profile, AvatarSource(**payload["avatar"]))
            return runner.run(plan["id"], cancel=cancel)

        return execute

    def animation_factory(session, profile_id):
        from .adapters.animation import AnimationAdapter, MotionSource, RecordingContract
        from .adapters.avatar import AvatarSource
        from .workflows.animation import AnimationRunner
        from .workflows.export import ExportRunner
        from .native_animation_recording import (
            AnimationObservationUnavailable,
            NativeRecordingObserver,
        )
        from .native_animation_cache import (
            NativeStoppedCacheObserver,
            NativeUsdRecordingCacheReader,
            USD_CACHE_READER,
        )

        config = configuration("animation", profile_id)
        if config.get('kind') == 'native_current_animation':
            from .current_animation import NativeCurrentAnimationRunner

            return NativeCurrentAnimationRunner(session, config, export_factory=export_factory).handler()
        from .animation_motion import load_motion

        if config.get('kind') == 'motion_load':

            def execute_load(payload, *, cancel=lambda: False):
                if type(payload) is not dict or set(payload) != {'motion'}:
                    raise ValueError('ANIMATION_MOTION_LOAD_PAYLOAD_FIELDS_INVALID')
                return load_motion(
                    session, config, MotionSource(**payload['motion']), cancel=cancel
                )

            return execute_load
        recording_observer = bridge.observation_adapters.get(config["recording_observer"])
        cache_observer = bridge.observation_adapters.get(config["cache_observer"])
        if recording_observer is None:
            raise ValueError("RECORDING_OBSERVER_UNAVAILABLE:" + config["recording_observer"])
        recording_context = None
        if isinstance(recording_observer, NativeRecordingObserver):
            recording_context = recording_observer.bind(session)
            recording_observer = recording_context
            try:
                recording_context.preflight()
            except AnimationObservationUnavailable as error:
                refusal = error.refusal()

                def execute_unavailable(payload, *, cancel=lambda: False):
                    if type(payload) is not dict or set(payload) != {"avatar", "motion", "range"}:
                        raise ValueError("ANIMATION_PAYLOAD_FIELDS_INVALID")
                    if cancel():
                        return {"status": "cancelled", "effect_state": "none",
                                "animation_complete": False}
                    from copy import deepcopy

                    return deepcopy(refusal)

                return execute_unavailable
        simulation_config = {
            **configuration("simulation", config["simulation_profile"]),
            "roles": config["roles"],
        }
        simulation, simulation_profile = make_simulation(session, simulation_config)
        if config['export_cache_reader'] in {'usd_authored_mesh_cache', USD_CACHE_READER}:
            from .adapters.usd_cache import UsdExportCacheReader

            if config['export']['format'] not in {'usd', 'usda', 'usdc'}:
                raise ValueError('USD_CACHE_READER_FORMAT_MISMATCH')
            try:
                import importlib

                importlib.import_module('pxr.Sdf')
            except (ImportError, OSError) as error:
                raise ValueError('OPENUSD_CACHE_DEPENDENCY_UNAVAILABLE') from error
            if recording_context is not None:
                cache_reader = NativeUsdRecordingCacheReader(
                    session, mesh_paths=config['cache_mesh_paths'], recording=recording_context
                )
            else:
                if config['export_cache_reader'] == USD_CACHE_READER:
                    raise ValueError('NATIVE_RECORDING_CONTEXT_REQUIRED')
                cache_reader_impl = UsdExportCacheReader(session, mesh_paths=config['cache_mesh_paths'])

                def cache_reader(observed_session, path, record_id, stop_id):
                    if observed_session is not session:
                        raise ValueError('USD_CACHE_SESSION_MISMATCH')
                    return cache_reader_impl(path, record_id, stop_id)
        else:
            cache_reader = bridge.observation_adapters.get(config["export_cache_reader"])
        if recording_observer is None or cache_observer is None or cache_reader is None:
            raise ValueError("RECORDING_CACHE_OBSERVER_UNAVAILABLE")
        output_root = Path(config["output_root"]).resolve()
        if output_root not in tuple(root.resolve() for root in bridge.output_roots):
            raise ValueError("ANIMATION_OUTPUT_ROOT_NOT_APPROVED")
        export_config = config["export"]
        format_inspector = bridge.format_inspectors.get(export_config["format"])
        if format_inspector is None and export_config['format'] in {'usd', 'usda', 'usdc'}:
            from .artifacts.formats import OpenUSDInspector

            format_inspector = OpenUSDInspector()
        if format_inspector is None:
            raise ValueError("ANIMATION_FORMAT_INSPECTOR_UNAVAILABLE")
        exporter = ExportRunner(
            session,
            output_root=output_root,
            inspectors={export_config["format"]: format_inspector},
            protected_paths=(Path(session.original_path),) if session.original_path else (),
        )

        def export_operation(path, metadata):
            binding = bridge.bindings[config["export_capability"]]
            return {
                "kind": "api",
                "capability_id": config["export_capability"],
                "module": binding["module"],
                "function": binding["function"],
                "workflow": None,
                "args": [str(path), *config["export_options"]],
                "kwargs": {},
            }

        if isinstance(cache_observer, NativeStoppedCacheObserver):
            if recording_context is None:
                raise ValueError('NATIVE_RECORDING_CONTEXT_REQUIRED')
            cache_observer = cache_observer.bind(
                session, recording=recording_context, reader=cache_reader,
                output_root=output_root, profile=export_config,
                operation_factory=export_operation,
                topology_policy=config['recording_contract'].get('topology_policy', 'fixed'),
                runtime_fingerprint=config['recording_contract']['runtime_fingerprint'],
            )
            cache_observer.preflight()

        runner = AnimationRunner(
            session,
            simulation,
            AnimationAdapter(
                simulation.bindings, RecordingContract(**config["recording_contract"])
            ),
            recording_observer=lambda snapshot: recording_observer(session, snapshot),
            cache_observer=lambda record_id, stop_id: cache_observer(session, record_id, stop_id),
            exporter=exporter,
            export_operation_factory=export_operation,
            export_cache_reader=lambda path, record_id, stop_id: cache_reader(
                session, path, record_id, stop_id
            ),
            recording_context=recording_context,
        )

        def execute(payload, *, cancel=lambda: False):
            if type(payload) is not dict or set(payload) != {"avatar", "motion", "range"}:
                raise ValueError("ANIMATION_PAYLOAD_FIELDS_INVALID")
            motion = MotionSource(**payload['motion'])
            from .adapters.animation import compile_animation_range
            from .adapters.avatar import validate_source_files

            avatar = AvatarSource(**payload['avatar'])
            validate_source_files(avatar)
            compile_animation_range(**payload['range'])
            if motion.rest_pose_sha256 != avatar.pose_sha256:
                raise ValueError('MOTION_AVATAR_REST_POSE_MISMATCH')
            if recording_context is not None:
                try:
                    recording_context.preflight()
                except AnimationObservationUnavailable as error:
                    return error.refusal()
                cache_preflight = getattr(cache_observer, 'preflight', None)
                if cache_preflight is not None:
                    cache_preflight()
            load_config = configuration('animation', config['motion_load_profile'])
            loaded = load_motion(session, load_config, motion, cancel=cancel)
            if loaded.get('loaded_verified') is not True:
                return loaded
            if recording_context is not None:
                recording_context.bind_loaded_motion(motion, loaded, session.inspect())
            plan = runner.prepare(
                avatar=avatar,
                motion=motion,
                simulation_profile=simulation_profile,
                **payload["range"],
            )
            recorded = runner.record_animation(plan["id"], cancel=cancel)
            if recorded["status"] != "completed":
                return {**recorded, 'motion_load': loaded}
            exported = runner.export(plan["id"], profile=export_config)
            return {
                "status": "completed" if exported.get("animation_complete") else "failed",
                "recording": recorded,
                "export": exported,
                "motion_load": loaded,
                "effect_state": exported.get("effect_state", "unknown"),
            }

        return execute

    def advanced_factory(session, profile_id):
        from .advanced_runtime import build_advanced_handler

        config = configuration('advanced', profile_id)
        if config.get('kind') == 'native_retopology':
            from .native_retopology import NativeRetopologyRunner

            return NativeRetopologyRunner(session, config, export_factory=export_factory).handler()
        return build_advanced_handler(session, profile_id, config)

    def avatar_factory(session, profile_id):
        """Import one owned avatar asset; the inventory readback is the observation (M05)."""
        from .adapters.avatar import AvatarSource
        from .avatar_import import load_avatar

        config = configuration('avatar', profile_id)
        if config.get('kind') != 'avatar_import':
            raise ValueError('AVATAR_PROFILE_UNSUPPORTED')

        def execute_import(payload, *, cancel=lambda: False):
            if type(payload) is not dict or set(payload) != {'avatar'}:
                raise ValueError('AVATAR_IMPORT_PAYLOAD_FIELDS_INVALID')
            return load_avatar(session, config, AvatarSource(**payload['avatar']), cancel=cancel)

        return execute_import

    def qualification_factory(session, profile_id):
        """Owned-fixture preparation and reopen readback (M07): the fixture is built natively.

        This is the one domain that creates the work-order-owned fixture instead of consuming it;
        its authority is still the broker job grant it runs under (the staging root the grant names
        is the only place it may write), and the declared fixture comes from the installed profile
        record rather than from the caller.
        """
        from .workflows.fixture import FixtureRunner

        return FixtureRunner(session, configuration('qualification', profile_id)).handler()

    return {
        "export": export_factory,
        "recipe": recipe_factory,
        "simulation": simulation_factory,
        "animation": animation_factory,
        "advanced": advanced_factory,
        "qualification": qualification_factory,
        "avatar": avatar_factory,
    }
