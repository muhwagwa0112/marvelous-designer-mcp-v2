"""Install-time profile data selects fixed domain code, never executable tool input."""

from __future__ import annotations

from pathlib import Path

from .contracts import runtime_fingerprint


def _current_cadence_complete(result):
    # The current-document runner deliberately cannot certify external motion.
    # Its actual recording/cache guarantees qualify cadence, not the complete journey.
    return result.get('status') == 'completed' and all(
        result.get(key) is True
        for key in (
            'native_recording_verified',
            'recording_complete',
            'exported_cache_geometry_verified',
        )
    )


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
        if config.get('kind') == 'native_current_garment_usd':
            from .current_usd_export import NativeCurrentUsdRunner

            return NativeCurrentUsdRunner(session, config, export_factory).run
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
        observed = session.inspect()
        if observed.value.get('document_observation', {}).get('active_path') == 'NULL':
            # Unsaved MD documents require the existing owned checkpoint
            # transition before ordinary export. Never resolve the sentinel
            # against the broker's working directory as an original file.
            raise ValueError('EXPORT_UNSAVED_PROJECT_REQUIRES_CHECKPOINT')
        protected = (
            (Path(session.original_path),)
            if session.original_path and session.original_path != 'NULL'
            else ()
        )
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
            quality_observer=(
                (
                    lambda mesh, context: bridge.observation_adapters[config['quality_observer']](
                        session, mesh, context
                    )
                )
                if config.get('quality_observer') in bridge.observation_adapters
                else None
            ),
        )

        def execute(payload, *, cancel=lambda: False):
            if set(payload) - {"timeout", "usd_normals_compatibility"}:
                raise ValueError(
                    "EXPORT_PAYLOAD_FIELDS_INVALID: choose output options through a reviewed "
                    "profile"
                )
            compatibility = payload.get('usd_normals_compatibility', False)
            if type(compatibility) is not bool or (compatibility and profile.format != 'usd'):
                raise ValueError('USD_NORMALS_COMPATIBILITY_OPTION_INVALID')
            if cancel():
                return {"status": "cancelled", "effect_state": "none"}
            exported = runner.run(
                profile, filename=profile.expected_files[0], timeout=payload.get("timeout", 120)
            )
            if compatibility and exported.get('complete') is True:
                from .artifacts.usd_normalization import with_usd_normals_compatibility

                return with_usd_normals_compatibility(
                    exported,
                    Path(exported['staging_path']) / profile.expected_files[0],
                    cancel=cancel,
                )
            return exported

        # The animation factory can reuse this exact installed runner/compiler;
        # callers still receive only the existing bounded export handler.
        execute.export_runner = runner
        execute.export_profile = profile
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
            recipe = parse_recipe(payload["recipe"])
            # The installed native seam guard accepts distinct pattern targets only.
            # Refuse that known limitation before checkpointing or creating any panels.
            if any(seam.first.pattern_id == seam.second.pattern_id for seam in recipe.seams):
                return {
                    "status": "precondition_failed",
                    "effect_state": "none",
                    "reason_code": "RECIPE_SELF_SEWING_TARGET",
                    "requested_operation_state": "not_submitted",
                }
            return runner.run(
                recipe,
                timeout_per_call=payload.get("timeout_per_call", 120),
            )

        execute.recipe_runner = runner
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
        arrangement_context = None
        arrangement_config = config['arrangement_observer']
        if (
            isinstance(arrangement_config, dict)
            and arrangement_config.get('kind') == 'matched_motion_obj'
        ):
            from .native_arrangement import NativeMotionArrangementObserver
            from .simulation_geometry import NativeObjGeometryObserver

            def mesh_reader(key, kind):
                name = arrangement_config[key]
                return NativeObjGeometryObserver(
                    session,
                    export_factory(session, name),
                    profile_config=configuration('export', name),
                    target_kind=kind,
                )

            arrangement_context = NativeMotionArrangementObserver(
                session,
                mesh_reader('garment_export_profile', 'garment'),
                mesh_reader('avatar_export_profile', 'avatar'),
            )
            arrangement_observer = arrangement_context
        else:
            observation = bridge.observation_adapters.get(arrangement_config)
            if observation is None:
                raise ValueError("ARRANGEMENT_OBSERVER_UNAVAILABLE")

            def arrangement_observer(snapshot):
                return observation(session, snapshot)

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
        collision_config = config.get("collision_observer")
        if isinstance(collision_config, dict):
            if (
                set(collision_config) != {"kind", "export_profile_id"}
                or collision_config["kind"] != "signed_avatar_surface_and_self_collision"
            ):
                raise ValueError("SIMULATION_COLLISION_OBSERVER_CONFIG_INVALID")
            from .settling_avatar_surface import SignedSettlingCollisionObserver

            collision_export = configuration("export", collision_config["export_profile_id"])
            collision_root = Path(collision_export["output_root"]).resolve()
            if collision_root not in tuple(path.resolve() for path in bridge.output_roots):
                raise ValueError("SIMULATION_COLLISION_OUTPUT_ROOT_NOT_APPROVED")
            collision_observer = SignedSettlingCollisionObserver(
                session,
                runtime_fingerprint=roles.runtime_fingerprint,
                output_root=collision_root,
            )
        else:
            collision_observer = bridge.observation_adapters.get(collision_config)
        settings_config = config.get("settings_observer")
        if settings_config == "native_simulation_quality_v1":
            from .adapters.simulation import native_value, settled_result
            from .simulation_quality import GETTER

            if GETTER not in bridge.bindings:
                raise ValueError("SIMULATION_QUALITY_OBSERVER_UNAVAILABLE")

            def settings_observer():
                session.inspect()
                result = session.call(
                    {
                        "kind": "api",
                        "capability_id": GETTER,
                        "module": "utility_api",
                        "function": "GetSimulationQuality",
                        "workflow": None,
                        "args": [],
                        "kwargs": {},
                    },
                    observed_preconditions=("scene_observed",),
                )
                if not settled_result(result):
                    raise ValueError("SIMULATION_QUALITY_OBSERVATION_FAILED")
                pair = native_value(result)
                if (
                    type(pair) not in (list, tuple)
                    or len(pair) != 2
                    or any(type(v) is not int for v in pair)
                ):
                    raise ValueError("SIMULATION_QUALITY_OBSERVATION_INVALID")
                return {"set_simulation_quality": {"quality": pair[0], "mode": pair[1]}}
        else:
            settings_observer = bridge.observation_adapters.get(settings_config)
        runner = SimulationRunner(
            session,
            roles,
            runtime,
            arrangement_observer=arrangement_observer,
            geometry_observer=geometry_observer,
            collision_observer=collision_observer,
            settings_observer=settings_observer,
            continuity=continuity,
        )
        runner.arrangement_context = arrangement_context

        return runner, SimulationProfile(**config["profile"])

    def simulation_factory(session, profile_id):
        from .adapters.avatar import AvatarSource

        config = configuration("simulation", profile_id)
        if config.get('kind') == 'native_settling':
            from .native_settling import NativeSettlingRunner

            return NativeSettlingRunner(session, config, export_factory=export_factory).handler()
        runner, profile = make_simulation(session, config)

        def execute(payload, *, cancel=lambda: False):
            if set(payload) != {"avatar"}:
                raise ValueError("SIMULATION_PAYLOAD_FIELDS_INVALID")
            avatar = AvatarSource(**payload['avatar'])
            loaded = None
            if runner.arrangement_context is not None:
                from .adapters.animation import MotionSource
                from .adapters.simulation import settled_result
                from .animation_motion import load_motion

                motion = MotionSource(avatar.path, avatar.source_sha256, avatar.pose_sha256, True)
                loaded = load_motion(
                    session,
                    configuration('animation', config['motion_load_profile']),
                    motion,
                    cancel=cancel,
                    avatar=avatar,
                )
                if loaded.get('loaded_verified') is not True:
                    return loaded
                if 'api.utility_api.MoveAnimationFrame' in bridge.bindings:
                    samples = ((loaded.get('observation') or {}).get('frame_range') or {}).get(
                        'sample_frames'
                    )
                    start_frame = float(samples[0]['host_frame']) if samples else 0.0
                    moved = session.call(
                        {
                            'kind': 'api',
                            'capability_id': 'api.utility_api.MoveAnimationFrame',
                            'module': 'utility_api',
                            'function': 'MoveAnimationFrame',
                            'workflow': None,
                            'args': [start_frame],
                            'kwargs': {},
                        },
                        observed_preconditions=('owned_fixture_checkpoint',),
                    )
                    if not settled_result(moved):
                        return {
                            'status': 'recovery_required',
                            'motion_load': loaded,
                            'initial_frame_result': moved,
                            'effect_state': moved.get('effect_state', 'unknown'),
                            'reason_code': moved.get('reason_code')
                            or 'SIMULATION_INITIAL_FRAME_UNSETTLED',
                        }
                runner.arrangement_context.bind_loaded_motion(avatar, motion, loaded)
            plan = runner.prepare(profile, avatar)
            result = runner.run(plan['id'], cancel=cancel)
            return {**result, 'motion_load': loaded} if loaded is not None else result

        return execute

    def animation_factory(session, profile_id):
        from .adapters.animation import AnimationAdapter, MotionSource, RecordingContract
        from .adapters.avatar import AvatarSource
        from .native_animation_cache import (
            USD_CACHE_READER,
            NativeStoppedCacheObserver,
            NativeUsdRecordingCacheReader,
        )
        from .native_animation_recording import (
            AnimationObservationUnavailable,
            NativeRecordingObserver,
        )
        from .workflows.animation import AnimationRunner
        from .workflows.export import ExportRunner

        config = configuration("animation", profile_id)
        if config.get('kind') == 'native_current_animation':
            from .current_animation import NativeCurrentAnimationRunner

            return NativeCurrentAnimationRunner(
                session, config, export_factory=export_factory
            ).handler()
        from .animation_motion import load_motion

        if config.get('kind') == 'motion_load':

            def execute_load(payload, *, cancel=lambda: False):
                if type(payload) is not dict or set(payload) != {'motion'}:
                    raise ValueError('ANIMATION_MOTION_LOAD_PAYLOAD_FIELDS_INVALID')
                result = load_motion(
                    session, config, MotionSource(**payload['motion']), cancel=cancel
                )
                if result.get('status') == 'imported' and result.get('loaded_verified') is True:
                    receipt = result.get('result') or {}
                    from .adapters.simulation import settled_result

                    if settled_result(receipt):
                        return {
                            **result,
                            'status': 'completed',
                            'native_started': receipt.get('native_started'),
                            'postcondition_state': receipt.get('postcondition_state'),
                        }
                return result

            return execute_load
        payload_fields = {"avatar", "motion", "range"}
        if config.get('requires_cadence_job'):
            payload_fields.add('cadence_job_id')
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
                    if type(payload) is not dict or set(payload) != payload_fields:
                        raise ValueError("ANIMATION_PAYLOAD_FIELDS_INVALID")
                    if cancel():
                        return {
                            "status": "cancelled",
                            "effect_state": "none",
                            "animation_complete": False,
                        }
                    from copy import deepcopy

                    return deepcopy(refusal)

                return execute_unavailable
        simulation_config = {
            **configuration("simulation", config["simulation_profile"]),
            "roles": config["roles"],
        }
        from .presets.simulation_profiles import SimulationError

        try:
            simulation, simulation_profile = make_simulation(session, simulation_config)
        except SimulationError as error:
            # Constructor contract checks precede load_motion and all native
            # mutations. Do not classify a pure profile mismatch as an unknown
            # import/recording outcome; preserve the concrete missing contract.
            reason = error.reason_code

            def execute_profile_unavailable(payload, *, cancel=lambda: False):
                if type(payload) is not dict or set(payload) != payload_fields:
                    raise ValueError('ANIMATION_PAYLOAD_FIELDS_INVALID')
                return {
                    'status': 'cancelled' if cancel() else 'blocked',
                    'reason_code': reason,
                    'effect_state': 'none',
                    'native_mutation_started': False,
                    'animation_complete': False,
                    'scope': 'profile_preflight',
                }

            return execute_profile_unavailable
        linked_export = 'export_profile_id' in config
        if linked_export:
            if set(config) & {'export', 'export_capability', 'export_options', 'output_root'}:
                raise ValueError('ANIMATION_EXPORT_PROFILE_AMBIGUOUS')
            from .adapters.export import compile_export_options
            from .adapters.export import export_operation as compiled_export_operation

            handler = export_factory(session, config['export_profile_id'])
            exporter = getattr(handler, 'export_runner', None)
            export_profile = getattr(handler, 'export_profile', None)
            if (
                exporter is None
                or export_profile is None
                or export_profile.animation_scope != 'cloth_cache'
                or export_profile.format != 'usd'
                or export_profile.options.get('bCreateClothCacheAnimation') is not True
                or export_profile.options.get('bExportGarment') is not True
                or export_profile.options.get('bExportAvatar') is not False
                or (export_profile.usd_options or {}).get('m_bExportSimulationData') is not False
                or export_profile.usd_options.get('m_bAssignGarment') is not True
                or export_profile.usd_options.get('m_bAssignAvatar') is not False
                or export_profile.usd_options.get('m_bAssignSceneNProp') is not False
            ):
                raise ValueError('ANIMATION_GARMENT_CACHE_PROFILE_REQUIRED')
            output_root = exporter.output_root.resolve()
            export_config = {
                'format': export_profile.format,
                'filename': export_profile.expected_files[0],
                'expected_files': list(export_profile.expected_files),
                'required_level': export_profile.required_level,
                'require_uv': export_profile.require_uv,
                'require_materials': export_profile.require_materials,
                'consumer_id': export_profile.consumer_id,
            }
            native_options = compile_export_options(
                export_profile, exporter.binding, runtime_fingerprint=exporter.runtime_fingerprint
            )

            def export_operation(path, metadata):
                return compiled_export_operation(export_profile, Path(path), native_options)

            # The linked profile passed compile_export_options above, exactly
            # like ExportRunner.run. Carry that fact into the animation wrapper.
            export_operation.validated_preconditions = ('calibration_options_explicit',)
        else:
            export_config = config['export']
        if config['export_cache_reader'] in {'usd_authored_mesh_cache', USD_CACHE_READER}:
            from .adapters.usd_cache import UsdExportCacheReader

            if export_config['format'] not in {'usd', 'usda', 'usdc'}:
                raise ValueError('USD_CACHE_READER_FORMAT_MISMATCH')
            try:
                import importlib

                importlib.import_module('pxr.Sdf')
            except (ImportError, OSError) as error:
                raise ValueError('OPENUSD_CACHE_DEPENDENCY_UNAVAILABLE') from error
            if recording_context is not None:
                cache_reader = NativeUsdRecordingCacheReader(
                    session,
                    mesh_paths=(
                        config.get('cache_mesh_paths')
                        if linked_export
                        else config['cache_mesh_paths']
                    ),
                    recording=recording_context,
                )
            else:
                if config['export_cache_reader'] == USD_CACHE_READER:
                    raise ValueError('NATIVE_RECORDING_CONTEXT_REQUIRED')
                cache_reader_impl = UsdExportCacheReader(
                    session, mesh_paths=config['cache_mesh_paths']
                )

                def cache_reader(observed_session, path, record_id, stop_id):
                    if observed_session is not session:
                        raise ValueError('USD_CACHE_SESSION_MISMATCH')
                    return cache_reader_impl(path, record_id, stop_id)
        else:
            cache_reader = bridge.observation_adapters.get(config["export_cache_reader"])
        if recording_observer is None or cache_observer is None or cache_reader is None:
            raise ValueError("RECORDING_CACHE_OBSERVER_UNAVAILABLE")
        output_root = output_root if linked_export else Path(config["output_root"]).resolve()
        if output_root not in tuple(root.resolve() for root in bridge.output_roots):
            raise ValueError("ANIMATION_OUTPUT_ROOT_NOT_APPROVED")
        if not linked_export:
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
                session,
                recording=recording_context,
                reader=cache_reader,
                output_root=output_root,
                profile=export_config,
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

        def run_external(payload, progress, *, cancel=lambda: False):
            if type(payload) is not dict or set(payload) != payload_fields:
                raise ValueError("ANIMATION_PAYLOAD_FIELDS_INVALID")
            if (
                config.get('cadence_profile')
                and config.get('cadence_measurement_only') is not True
                and 'measure_motion_cadence' in bridge.domain_profiles.get('animation', {})
            ):
                return {
                    'status': 'precondition_failed',
                    'effect_state': 'none',
                    'animation_complete': False,
                    'native_mutation_started': False,
                    'reason_code': 'HOST_CADENCE_MEASUREMENT_REQUIRED',
                    'calibration_profile': 'measure_motion_cadence',
                }
            motion = MotionSource(**payload['motion'])
            from .adapters.animation import compile_animation_range
            from .adapters.avatar import validate_source_files

            avatar = AvatarSource(**payload['avatar'])
            validate_source_files(avatar)
            compile_animation_range(**payload['range'])
            if motion.rest_pose_sha256 != avatar.pose_sha256:
                raise ValueError('MOTION_AVATAR_REST_POSE_MISMATCH')
            prior = None
            if config.get('requires_cadence_job'):
                from fractions import Fraction

                from .recording_calibration import load_recording_calibration
                from .shared.protocol import signed

                if recording_context is None:
                    raise ValueError('NATIVE_RECORDING_CONTEXT_REQUIRED')
                measurement = load_recording_calibration(
                    bridge.deployment_path, payload['cadence_job_id']
                )
                if measurement['runtime_fingerprint'] != config['recording_contract'][
                    'runtime_fingerprint'
                ] or Fraction(
                    measurement['fps_numerator'], measurement['fps_denominator']
                ) != Fraction(str(payload['range']['fps'])):
                    raise ValueError('HOST_CADENCE_MEASUREMENT_MISMATCH')
                prior = signed(measurement, bridge.secret)
            if recording_context is not None:
                try:
                    recording_context.preflight()
                except AnimationObservationUnavailable as error:
                    return error.refusal()
                cache_preflight = getattr(cache_observer, 'preflight', None)
                if cache_preflight is not None:
                    cache_preflight()
            load_config = configuration('animation', config['motion_load_profile'])
            loaded = load_motion(session, load_config, motion, cancel=cancel, avatar=avatar)
            progress['motion_load'] = loaded
            publish = getattr(bridge, 'record_job_progress', None)
            if callable(publish):
                publish('motion_load', loaded)
            if loaded.get('loaded_verified') is not True:
                return loaded
            samples = ((loaded.get('observation') or {}).get('frame_range') or {}).get(
                'sample_frames'
            )
            if (
                not samples
                or payload['range']['start_frame'] < samples[0]['host_frame']
                or payload['range']['end_frame'] > samples[-1]['host_frame']
            ):
                raise ValueError('ANIMATION_REQUESTED_RANGE_OUTSIDE_OBSERVED_SOURCE')
            initial_frame = session.call(
                {
                    'kind': 'api',
                    'capability_id': 'api.utility_api.MoveAnimationFrame',
                    'module': 'utility_api',
                    'function': 'MoveAnimationFrame',
                    'workflow': None,
                    'args': [float(payload['range']['start_frame'])],
                    'kwargs': {},
                },
                observed_preconditions=('owned_fixture_checkpoint',),
            )
            from .adapters.simulation import settled_result

            progress['initial_frame'] = initial_frame
            if not settled_result(initial_frame):
                return {
                    **progress,
                    'status': 'recovery_required',
                    'animation_complete': False,
                    'effect_state': initial_frame.get('effect_state', 'unknown'),
                }
            if recording_context is not None:
                recording_context.bind_loaded_motion(motion, loaded, session.inspect())
                if prior is not None:
                    recording_context.loaded['host_cadence'] = prior
            if simulation.arrangement_context is not None:
                simulation.arrangement_context.bind_loaded_motion(avatar, motion, loaded)
            cadence = None
            if recording_context is not None and config.get('cadence_profile'):
                from .current_animation import NativeCurrentAnimationRunner

                # Initialize the imported garment through the installed bounded
                # solver profile before asking MD to record cadence samples.
                # Loading a prepared mesh does not initialize native solver state.
                preparation = simulation.prepare(simulation_profile, avatar)
                prepared = simulation.run(preparation['id'], cancel=cancel)
                progress['simulation_preparation'] = prepared
                if prepared.get('status') != 'completed':
                    return {
                        **progress,
                        'status': prepared.get('status', 'failed'),
                        'reason_code': prepared.get('reason_code'),
                        'effect_state': prepared.get('effect_state', 'unknown'),
                        'animation_complete': False,
                    }
                start = payload['range']['start_frame']
                end = min(start + 2, payload['range']['end_frame'])
                cadence = NativeCurrentAnimationRunner(
                    session,
                    configuration('animation', config['cadence_profile']),
                    export_factory=export_factory,
                ).handler()(
                    {'start_frame': start, 'end_frame': end, 'fps': payload['range']['fps']},
                    cancel=cancel,
                )
                progress['cadence_measurement'] = cadence
                if callable(publish):
                    publish('cadence_measurement', cadence)
                if not _current_cadence_complete(cadence):
                    status = cadence.get('status', 'failed')
                    return {
                        'status': 'failed' if status in {'completed', 'ok'} else status,
                        'motion_load': loaded,
                        'cadence_measurement': cadence,
                        'animation_complete': False,
                        'reason_code': cadence.get('reason_code') or 'CADENCE_RECORDING_INCOMPLETE',
                        'effect_state': cadence.get('effect_state', 'unknown'),
                    }
                if config.get('cadence_measurement_only') is True:
                    return {
                        **progress,
                        'status': 'completed',
                        'scope': 'measured_host_recording_cadence',
                        'animation_complete': False,
                        'effect_state': cadence['effect_state'],
                        'native_started': cadence['native_started'],
                        'postcondition_state': cadence['postcondition_state'],
                        'native_result': cadence['native_result'],
                        'full_animation_lifecycle_executed': False,
                    }
                bound = recording_context.loaded
                recording_context.loaded['recording_cache'] = {
                    **{
                        k: bound[k]
                        for k in (
                            'instance',
                            'document_id',
                            'document_generation',
                            'import_request_id',
                        )
                    },
                    'path': cadence['cache_artifact']['path'],
                    'cache_sha256': cadence['cache_artifact']['sha256'],
                    'mesh_paths': cadence['cache_observation']['mesh_paths'],
                    'export_receipt': cadence['export']['native_result'],
                }
                # Return to the requested initial sample before preparation.
                moved = session.call(
                    {
                        'kind': 'api',
                        'capability_id': 'api.utility_api.MoveAnimationFrame',
                        'module': 'utility_api',
                        'function': 'MoveAnimationFrame',
                        'workflow': None,
                        'args': [float(start)],
                        'kwargs': {},
                    },
                    observed_preconditions=('owned_fixture_checkpoint',),
                )
                from .adapters.simulation import settled_result

                if not settled_result(moved):
                    return {
                        'status': 'recovery_required',
                        'motion_load': loaded,
                        'cadence_measurement': cadence,
                        'initial_frame_result': moved,
                        'animation_complete': False,
                        'effect_state': moved.get('effect_state', 'unknown'),
                    }
            plan = runner.prepare(
                avatar=avatar,
                motion=motion,
                simulation_profile=simulation_profile,
                **payload["range"],
            )
            recorded = runner.record_animation(plan["id"], cancel=cancel)
            progress['recording'] = recorded
            if recorded["status"] != "completed":
                return {**recorded, 'motion_load': loaded, 'cadence_measurement': cadence}
            exported = runner.export(plan["id"], profile=export_config)
            progress['export'] = exported
            imported_receipt = loaded.get('result') or {}
            exported_receipt = exported.get('native_result') or {}
            complete = (
                loaded.get('loaded_verified') is True
                and recorded.get('status') == 'completed'
                and exported.get('animation_complete') is True
                and all(
                    settled_result(receipt) and receipt.get('native_started') is True
                    for receipt in (imported_receipt, exported_receipt)
                )
            )
            return {
                "status": "completed" if complete else "failed",
                "animation_complete": complete,
                "native_started": imported_receipt.get('native_started'),
                "postcondition_state": 'passed' if complete else 'unavailable',
                "reason_code": None
                if complete
                else exported.get('reason_code') or 'EXTERNAL_ANIMATION_INCOMPLETE',
                "recording": recorded,
                "export": exported,
                "motion_load": loaded,
                "cadence_measurement": cadence,
                "effect_state": exported.get("effect_state", "unknown"),
            }

        def execute(payload, *, cancel=lambda: False):
            progress = {}
            try:
                result = run_external(payload, progress, cancel=cancel)
            except (ValueError, OSError, KeyError, TypeError) as error:
                if not progress:
                    raise
                arrangement = simulation.arrangement_context
                exports = (
                    []
                    if arrangement is None
                    else [*arrangement.garment.records, *arrangement.avatar.records]
                )
                unknown = (
                    getattr(session, 'recovery_required', False)
                    or any(v.get('effect_state') == 'unknown' for v in progress.values())
                    or any(
                        row.get('export', {}).get('effect_state') == 'unknown' for row in exports
                    )
                )
                return {
                    **progress,
                    'status': 'recovery_required' if unknown else 'failed',
                    'reason_code': getattr(error, 'reason_code', None) or str(error),
                    'error_type': type(error).__name__,
                    'animation_complete': False,
                    'effect_state': 'unknown' if unknown else 'applied',
                    'automatic_replay_allowed': False,
                    'arrangement_observation': getattr(arrangement, 'last', None),
                    'arrangement_exports': exports,
                }
            if progress:
                arrangement = simulation.arrangement_context
                return {
                    **progress,
                    **result,
                    'automatic_replay_allowed': False,
                    'arrangement_observation': getattr(arrangement, 'last', None),
                    'arrangement_exports': (
                        []
                        if arrangement is None
                        else [*arrangement.garment.records, *arrangement.avatar.records]
                    ),
                }
            return result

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
        if config.get('kind') == 'static_obj_avatar_import':
            from .static_avatar_import import build_static_avatar_handler

            return build_static_avatar_handler(session, config, export_factory=export_factory)
        if config.get('kind') != 'avatar_import':
            raise ValueError('AVATAR_PROFILE_UNSUPPORTED')

        def execute_import(payload, *, cancel=lambda: False):
            if type(payload) is not dict or set(payload) != {'avatar'}:
                raise ValueError('AVATAR_IMPORT_PAYLOAD_FIELDS_INVALID')
            result = load_avatar(session, config, AvatarSource(**payload['avatar']), cancel=cancel)
            if result.get('status') == 'imported' and result.get('imported_verified') is True:
                from .adapters.simulation import settled_result

                receipt = result.get('result') or {}
                if (
                    settled_result(receipt)
                    and result.get('avatar_count_after') == 1
                    and result.get('avatar_names_after')
                ):
                    return {
                        **result,
                        'status': 'completed',
                        'import_status': 'imported',
                        'native_started': receipt.get('native_started'),
                        'postcondition_state': receipt.get('postcondition_state'),
                    }
            return result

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

    def _require_bridge_output_path(candidate, *, label: str) -> Path:
        from .policy.paths import is_within

        if candidate is None:
            raise ValueError(f"OUTPUT_PATH_OUTSIDE_ALLOWED_ROOTS:{label}")
        resolved = Path(str(candidate)).resolve(strict=False)
        allowed = tuple(Path(r).resolve(strict=False) for r in bridge.output_roots)
        if not allowed or not any(is_within(resolved, root) for root in allowed):
            raise ValueError(f"OUTPUT_PATH_OUTSIDE_ALLOWED_ROOTS:{label}")
        return resolved

    def _default_bridge_output_root(*, label: str, subdir: str | None = None) -> Path:
        if not bridge.output_roots:
            raise ValueError(f"OUTPUT_PATH_OUTSIDE_ALLOWED_ROOTS:{label}")
        base = Path(bridge.output_roots[0])
        return base / subdir if subdir else base

    def visual_factory(session, profile_id):
        from .workflows.visual import VisualCaptureRunner

        config = configuration("visual", profile_id)
        root = _require_bridge_output_path(
            config.get("output_root") or _default_bridge_output_root(label="output_root"),
            label="output_root",
        )
        runner = VisualCaptureRunner(session, output_root=root)

        def execute_visual(payload, *, cancel=lambda: False):
            if cancel():
                return {"status": "cancelled", "effect_state": "none"}
            action = str((payload or {}).get("action") or config.get("action") or "multi_view")
            kwargs = {k: v for k, v in (payload or {}).items() if k != "action"}
            dispatch = {
                "multi_view": runner.capture_multi_view,
                "snapshot_3d": runner.capture_snapshot_3d,
                "snapshot_2d": runner.capture_pattern_2d,
                "turntable": runner.capture_turntable,
                "render_raytraced": runner.render_raytraced,
                "animation_video": runner.export_animation_video,
                "display_style": runner.set_display_style,
            }
            if action not in dispatch:
                raise ValueError(f"VISUAL_ACTION_UNSUPPORTED:{action}")
            return dispatch[action](**kwargs)

        return execute_visual

    def pattern_ops_factory(session, profile_id):
        from .workflows.pattern_ops import PatternTopologyRunner

        config = configuration("pattern_ops", profile_id)
        runner = PatternTopologyRunner(session)

        def execute_pattern_ops(payload, *, cancel=lambda: False):
            if cancel():
                return {"status": "cancelled", "effect_state": "none"}
            action = str((payload or {}).get("action") or config.get("action") or "")
            kwargs = {k: v for k, v in (payload or {}).items() if k != "action"}
            method = getattr(runner, action, None)
            if not callable(method) or action.startswith("_"):
                raise ValueError(f"PATTERN_OPS_ACTION_UNSUPPORTED:{action}")
            return method(**kwargs)

        return execute_pattern_ops

    def sewing_ops_factory(session, profile_id):
        from .workflows.sewing_ops import SewingAndTopstitchRunner

        config = configuration("sewing_ops", profile_id)
        runner = SewingAndTopstitchRunner(session)

        def execute_sewing_ops(payload, *, cancel=lambda: False):
            if cancel():
                return {"status": "cancelled", "effect_state": "none"}
            action = str((payload or {}).get("action") or config.get("action") or "")
            kwargs = {k: v for k, v in (payload or {}).items() if k != "action"}
            method = getattr(runner, action, None)
            if not callable(method) or action.startswith("_"):
                raise ValueError(f"SEWING_OPS_ACTION_UNSUPPORTED:{action}")
            return method(**kwargs)

        return execute_sewing_ops

    def material_ops_factory(session, profile_id):
        from .workflows.material_ops import MaterialAuthoringRunner

        config = configuration("material_ops", profile_id)
        staging_root = _require_bridge_output_path(
            config.get("staging_root") or _default_bridge_output_root(label="staging_root"),
            label="staging_root",
        )
        runner = MaterialAuthoringRunner(session, staging_root=staging_root)

        def execute_material_ops(payload, *, cancel=lambda: False):
            if cancel():
                return {"status": "cancelled", "effect_state": "none"}
            action = str((payload or {}).get("action") or config.get("action") or "")
            kwargs = {k: v for k, v in (payload or {}).items() if k != "action"}
            for path_key in ("staging_dir", "output_dir", "output_path", "output_zfab"):
                if path_key in kwargs and kwargs[path_key] is not None:
                    kwargs[path_key] = _require_bridge_output_path(kwargs[path_key], label=path_key)
            method = getattr(runner, action, None)
            if not callable(method) or action.startswith("_"):
                raise ValueError(f"MATERIAL_OPS_ACTION_UNSUPPORTED:{action}")
            return method(**kwargs)

        return execute_material_ops

    def physics_factory(session, profile_id):
        from .concrete_garment_routes import ObservableCheckpointPreservation
        from .workflows.adaptive_drape import AdaptiveDrapeRunner

        config = configuration("physics", profile_id)
        observer_key = config.get("collision_observer", "signed_avatar_surface_and_self_collision")
        ckpt_dir = _require_bridge_output_path(
            config.get("checkpoint_dir")
            or _default_bridge_output_root(label="checkpoint_dir", subdir="drape-ckpt"),
            label="checkpoint_dir",
        )
        observer = bridge.observation_adapters.get(observer_key)
        preservation = ObservableCheckpointPreservation(session, checkpoint_dir=ckpt_dir)

        def _default_checkpoint(stage_name: str):
            return preservation.checkpoint(ckpt_dir / f"{stage_name}.zprj")

        def _default_restore(receipt):
            return preservation.rollback(receipt)

        def _uninstalled_collision_observer(*_args, **_kwargs):
            raise ValueError("ADAPTIVE_DRAPE_COLLISION_OBSERVER_REQUIRED")

        runner = AdaptiveDrapeRunner(
            session,
            collision_observer=observer if callable(observer) else _uninstalled_collision_observer,
            checkpoint_fn=_default_checkpoint,
            restore_fn=_default_restore,
        )

        def execute_physics(payload, *, cancel=lambda: False):
            if cancel():
                return {"status": "cancelled", "effect_state": "none"}
            action = str((payload or {}).get("action") or config.get("action") or "run")
            kwargs = {k: v for k, v in (payload or {}).items() if k != "action"}
            if action == "run" and not callable(observer):
                raise ValueError("ADAPTIVE_DRAPE_COLLISION_OBSERVER_REQUIRED")
            method = getattr(runner, action, None)
            if not callable(method) or action.startswith("_"):
                raise ValueError(f"PHYSICS_ACTION_UNSUPPORTED:{action}")
            return method(**kwargs)

        return execute_physics

    def hardware_graphics_factory(session, profile_id):
        from .workflows.hardware_graphics import HardwareAndGraphicsRunner

        config = configuration("hardware_graphics", profile_id)
        runner = HardwareAndGraphicsRunner(session)

        def execute_hardware(payload, *, cancel=lambda: False):
            if cancel():
                return {"status": "cancelled", "effect_state": "none"}
            action = str((payload or {}).get("action") or config.get("action") or "")
            kwargs = {k: v for k, v in (payload or {}).items() if k != "action"}
            method = getattr(runner, action, None)
            if not callable(method) or action.startswith("_"):
                raise ValueError(f"HARDWARE_ACTION_UNSUPPORTED:{action}")
            return method(**kwargs)

        return execute_hardware

    def avatar_arrange_factory(session, profile_id):
        from .workflows.avatar_arrange import AvatarAndArrangementRunner

        config = configuration("avatar_arrange", profile_id)
        runner = AvatarAndArrangementRunner(session)

        def execute_avatar_arrange(payload, *, cancel=lambda: False):
            if cancel():
                return {"status": "cancelled", "effect_state": "none"}
            action = str((payload or {}).get("action") or config.get("action") or "")
            kwargs = {k: v for k, v in (payload or {}).items() if k != "action"}
            method = getattr(runner, action, None)
            if not callable(method) or action.startswith("_"):
                raise ValueError(f"AVATAR_ARRANGE_ACTION_UNSUPPORTED:{action}")
            return method(**kwargs)

        return execute_avatar_arrange

    def uv_mesh_io_factory(session, profile_id):
        from .workflows.uv_mesh_io import UvMeshAndIoRunner

        config = configuration("uv_mesh_io", profile_id)
        default_output_root = _require_bridge_output_path(
            config.get("output_root") or _default_bridge_output_root(label="output_root"),
            label="output_root",
        )
        runner = UvMeshAndIoRunner(session)

        def execute_uv_mesh_io(payload, *, cancel=lambda: False):
            if cancel():
                return {"status": "cancelled", "effect_state": "none"}
            action = str((payload or {}).get("action") or config.get("action") or "")
            kwargs = {k: v for k, v in (payload or {}).items() if k != "action"}
            if action in {"bake_pbr_textures", "export_production_bundle"}:
                kwargs.setdefault("output_dir", default_output_root)
            for path_key in ("output_dir", "output_path"):
                if path_key in kwargs and kwargs[path_key] is not None:
                    kwargs[path_key] = _require_bridge_output_path(kwargs[path_key], label=path_key)
            method = getattr(runner, action, None)
            if not callable(method) or action.startswith("_"):
                raise ValueError(f"UV_MESH_IO_ACTION_UNSUPPORTED:{action}")
            return method(**kwargs)

        return execute_uv_mesh_io

    from .motion_observation import bind_motion_domain_factory
    from .native_garment import NativeGarmentAuthoringFactory

    return {
        "export": export_factory,
        "recipe": recipe_factory,
        "simulation": bind_motion_domain_factory(simulation_factory, 'simulation'),
        "animation": bind_motion_domain_factory(animation_factory, 'animation'),
        "advanced": advanced_factory,
        "qualification": qualification_factory,
        "avatar": avatar_factory,
        "garment_authoring": NativeGarmentAuthoringFactory(bridge, recipe_factory),
        "visual": visual_factory,
        "pattern_ops": pattern_ops_factory,
        "sewing_ops": sewing_ops_factory,
        "material_ops": material_ops_factory,
        "physics": physics_factory,
        "hardware_graphics": hardware_graphics_factory,
        "avatar_arrange": avatar_arrange_factory,
        "uv_mesh_io": uv_mesh_io_factory,
    }
