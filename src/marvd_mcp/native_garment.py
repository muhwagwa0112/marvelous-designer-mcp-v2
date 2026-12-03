"""Ordinary GarmentSpec execution in one broker-owned native parent.

Routes are installed Python objects. JSON profiles, GarmentSpec fields and tool
arguments cannot install observers, phase handlers or an effect qualification.
"""

from dataclasses import dataclass
from types import SimpleNamespace

from .garment_assets import observe_garment_assets
from .garment_tools import GarmentEnvironment, GarmentPlanStore, execute_garment
from .native_runtime import NativeJobBudget, NativeSession
from .scene.snapshots import ObservedSnapshot, snapshot_hash
from .shared.codec import canonical_bytes, digest, loads
from .shared.protocol import strict_uuid
from .workflows.recipes import RecipeRunner, StageExecutionContext


@dataclass(frozen=True)
class InstalledNativeGarmentRoute:
    profile_id: str
    recipe_profile_id: str
    capability_ids: tuple[str, ...]
    phase_ids: tuple[str, ...]
    environment_observer: object
    phase_factory: object
    output_profile_ids: tuple[str, ...] = ()
    quality_profile_ids: tuple[str, ...] = ()
    measurement_factory: object = None
    delivery_factory: object = None
    owned_project_source_factory: object = None

    def __post_init__(self):
        for value in (self.profile_id, self.recipe_profile_id):
            if type(value) is not str or not value:
                raise ValueError("NATIVE_GARMENT_ROUTE_ID_REQUIRED")
        for values in (
            self.capability_ids,
            self.phase_ids,
            self.output_profile_ids,
            self.quality_profile_ids,
        ):
            if (
                type(values) is not tuple
                or len(set(values)) != len(values)
                or any(type(value) is not str or not value for value in values)
            ):
                raise ValueError("NATIVE_GARMENT_ROUTE_FIELDS_INVALID")
        if (
            not self.capability_ids
            or not callable(self.environment_observer)
            or not callable(self.phase_factory)
        ):
            raise ValueError("NATIVE_GARMENT_INSTALLED_SOURCE_REQUIRED")
        if any(
            value is not None and not callable(value)
            for value in (
                self.measurement_factory,
                self.delivery_factory,
                self.owned_project_source_factory,
            )
        ):
            raise ValueError("NATIVE_GARMENT_INSTALLED_FACTORY_INVALID")

    def matches(self, spec):
        return (
            not self.output_profile_ids or spec.output_profile.id in self.output_profile_ids
        ) and (not self.quality_profile_ids or spec.quality_profile.id in self.quality_profile_ids)


class _ParentJournal:
    def __init__(self, session, job_id, plan):
        self.database, self.job_id, self.plan_sha = (
            session.bridge.database,
            strict_uuid(job_id),
            plan.plan_sha256,
        )
        with self.database.transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS native_garment_parents(
                job_id TEXT PRIMARY KEY, plan_sha256 TEXT NOT NULL, state TEXT NOT NULL,
                record_json BLOB NOT NULL, result_json BLOB)""")

    def claim(self):
        with self.database.transaction() as db:
            row = db.execute(
                "SELECT * FROM native_garment_parents WHERE job_id=?", (self.job_id,)
            ).fetchone()
            if row is not None:
                if row["plan_sha256"] != self.plan_sha:
                    raise ValueError("NATIVE_GARMENT_PARENT_PLAN_CHANGED")
                if row["result_json"] is not None:
                    return loads(bytes(row["result_json"]))
                return {
                    "status": "unknown_outcome",
                    "effect_state": "unknown",
                    "reason_code": "NATIVE_GARMENT_INTERRUPTED_PARENT_OBSERVE_ONLY",
                    "automatic_retry_allowed": False,
                }
            db.execute(
                "INSERT INTO native_garment_parents VALUES(?,?,'running',?,NULL)",
                (self.job_id, self.plan_sha, canonical_bytes({})),
            )
        return None

    def save(self, record):
        with self.database.transaction() as db:
            db.execute(
                'UPDATE native_garment_parents SET record_json=? WHERE job_id=? AND '
                "state='running'",
                (canonical_bytes(record), self.job_id),
            )

    def finish(self, record, result):
        with self.database.transaction() as db:
            db.execute(
                'UPDATE native_garment_parents SET '
                "state='settled',record_json=?,result_json=? WHERE job_id=?",
                (canonical_bytes(record), canonical_bytes(result), self.job_id),
            )


class NativeGarmentAuthoringFactory:
    """Registered native route; admission and per-operation authority stay broker-owned."""

    def __init__(self, bridge, recipe_factory):
        self.bridge, self.recipe_factory = bridge, recipe_factory

    def _routes(self):
        routes = self.bridge.observation_adapters.get("native_garment_routes_v1", {})
        if type(routes) is not dict or any(
            type(route) is not InstalledNativeGarmentRoute or key != route.profile_id
            for key, route in routes.items()
        ):
            raise ValueError("NATIVE_GARMENT_SOURCE_REGISTRY_INVALID")
        return routes

    def _route(self, spec, profile_id=None):
        routes = self._routes()
        matches = [
            route
            for key, route in routes.items()
            if (profile_id is None or key == profile_id) and route.matches(spec)
        ]
        if len(matches) != 1:
            raise ValueError(
                "NATIVE_GARMENT_SOURCE_ROUTE_UNAVAILABLE"
                if not matches
                else "NATIVE_GARMENT_SOURCE_ROUTE_AMBIGUOUS"
            )
        return matches[0]

    def _contract_reference(self, session):
        advertisement = session._native_budget_advertisement
        if type(advertisement) is not dict or not advertisement.get("request_id"):
            raise ValueError("NATIVE_GARMENT_SIGNED_BUDGET_CONTRACT_REQUIRED")
        key = digest(
            {
                "instance": session.instance.to_dict(),
                "config": self.bridge.config_sha256,
                "contracts": digest(self.bridge.bindings),
                "source": NativeJobBudget._advertisement_key(
                    advertisement, session._runtime_snapshot
                ),
            }
        )
        with self.bridge.database.transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS native_garment_contract_observations(
                source_sha256 TEXT PRIMARY KEY, request_id TEXT NOT NULL)""")
            db.execute(
                "INSERT OR IGNORE INTO native_garment_contract_observations VALUES(?,?)",
                (key, advertisement["request_id"]),
            )
            request_id = db.execute(
                "SELECT request_id FROM native_garment_contract_observations WHERE source_sha256=?",
                (key,),
            ).fetchone()[0]
        session.authenticate_native_budget_contract(request_id)
        return request_id

    def _environment(self, runtime, session, spec, route, snapshot):
        from .workorder.native_garment_policy import native_scope

        scope = native_scope(session, snapshot.value)
        qualified = route.environment_observer(session, spec, snapshot)
        if (
            not isinstance(qualified, ObservedSnapshot)
            or qualified.source is not session
            or qualified.value.get("contract") != "native_garment_environment_v1"
            or qualified.value.get("scope") != scope
            or not qualified.value.get("evidence_id")
            or type(qualified.value.get("validation_receipts")) is not list
            or not qualified.value["validation_receipts"]
        ):
            raise ValueError("NATIVE_GARMENT_SOURCE_QUALIFICATION_REQUIRED")
        value = loads(canonical_bytes(qualified.value))
        if (
            type(value.get("capabilities")) is not dict
            or type(value.get("avatar_observation")) is not dict
        ):
            raise ValueError("NATIVE_GARMENT_SOURCE_ENVIRONMENT_INVALID")
        assets = observe_garment_assets(spec)
        diagnostics = list(value.get("diagnostics", [])) + assets["diagnostics"]
        if any(type(row) is not dict or not row.get("reason_code") for row in diagnostics):
            raise ValueError("NATIVE_GARMENT_SOURCE_DIAGNOSTICS_INVALID")
        capabilities = {
            **value["capabilities"],
            "runtime.native_garment_authoring": {
                "profile_id": route.profile_id,
                "source_sha256": digest(
                    {
                        "scope": scope,
                        "observed_catalog": snapshot_hash(snapshot.value),
                        "assets": assets,
                        "evidence_id": value["evidence_id"],
                    }
                ),
                "physical_lineage_inferred": False,
            },
        }
        return GarmentEnvironment(
            runtime,
            capabilities,
            value["avatar_observation"],
            tuple(diagnostics),
            not diagnostics,
            {
                "profile_id": route.profile_id,
                "scope": scope,
                "native_contract_request_id": self._contract_reference(session),
                "asset_sha256": digest(assets),
                "source_evidence_id": value["evidence_id"],
            },
        )

    def observe(self, engine, spec, *, pid=None):
        if engine.context.bridge is not self.bridge or self.bridge.profile_version not in (3, 4):
            raise ValueError("NATIVE_GARMENT_PROFILE_UNAVAILABLE")
        session = self.bridge.session(pid)
        if type(session) is not NativeSession or self.bridge.job_context is not None:
            raise ValueError("NATIVE_GARMENT_PREPARATION_SESSION_REQUIRED")
        if session._runtime_snapshot is None:
            session.read("runtime_manifest")
        snapshot = session.inspect()
        try:
            route = self._route(spec)
        except ValueError as error:
            if str(error) != "NATIVE_GARMENT_SOURCE_ROUTE_UNAVAILABLE":
                raise
            return GarmentEnvironment(
                engine.context,
                {},
                {"avatar_ref": spec.avatar_ref, "measurements": {}, "landmarks_mm": {}},
                (
                    {
                        "feature": "authoring.native_source",
                        "target": spec.garment_id,
                        "reason_code": str(error),
                    },
                ),
            )
        return self._environment(engine.context, session, spec, route, snapshot)

    def approved_capabilities(self, plan, record, profile_id):
        route = self._route(plan.spec, profile_id)
        if (
            record.get("authoring", {}).get("profile_id") != route.profile_id
            or record["plan"]["plan_sha256"] != plan.plan_sha256
        ):
            raise ValueError("NATIVE_GARMENT_SOURCE_PLAN_CHANGED")
        phases = set(route.phase_ids) | {"create", "bind", "sew"}
        if route.measurement_factory is not None:
            phases |= {"rest_capture", "simulation_quality"}
        if route.delivery_factory is not None:
            phases |= {"final_quality", "export", "consumer_verify"}
        if (
            route.owned_project_source_factory is not None
            and plan.spec.execution_scope.mode == "owned_project"
        ):
            phases.add("preserve")
        if set(plan.phases) - phases:
            raise ValueError("NATIVE_GARMENT_SOURCE_PHASES_UNAVAILABLE")
        if set(route.capability_ids) - set(self.bridge.bindings):
            raise ValueError("NATIVE_GARMENT_SOURCE_BINDINGS_UNAVAILABLE")
        return tuple(sorted(route.capability_ids))

    def recover(self, engine, plan, record, intent_id):
        from .broker.garment import recover_native_garment

        return recover_native_garment(engine, plan, record, intent_id)

    def submit(
        self,
        engine,
        plan,
        *,
        intent_id,
        pid=None,
        confirmation_token=None,
        timeout=600,
        execute=None,
        environment=None,
    ):
        from .broker.garment import submit_native_garment

        if execute is not execute_garment or type(environment) is not GarmentEnvironment:
            raise ValueError("NATIVE_GARMENT_INSTALLED_ENTRY_REQUIRED")
        return submit_native_garment(
            engine,
            plan,
            environment=environment,
            intent_id=intent_id,
            pid=pid,
            confirmation_token=confirmation_token,
            timeout=timeout,
            profile_id=environment.authoring["profile_id"],
        )

    def advance_generated_batch(self, engine, run_id, *, profile_id):
        from .native_generated_candidates import advance_native_generated_batch

        if engine.context.bridge is not self.bridge or engine.context.mode != "windows_v3":
            raise ValueError("GENERATED_INSTALLED_NATIVE_ENTRY_REQUIRED")
        return advance_native_generated_batch(self.bridge, run_id, profile_id=profile_id)

    def run_parent(self, runtime, session, *, job, plan, cancel):
        if plan.spec.execution_scope.mode == "generated_candidate":
            from .native_generated_candidates import authorize_generated_child

            authorize_generated_child(session, job, plan)
        return self._run_parent(runtime, session, job=job, plan=plan, cancel=cancel)

    def _run_parent(self, runtime, session, *, job, plan, cancel):
        from .garment_delivery import GarmentDelivery
        from .garment_observation import GarmentMeasurementObserver
        from .native_garment_stages import NativeGarmentStages
        from .workorder.native_garment_policy import admit_native_garment_scope

        NativeJobBudget.require_active(
            session,
            job_id=job["job_id"],
            limit=plan.spec.budget.native_calls,
            seconds=plan.spec.budget.seconds,
        )
        saved_plan, record = GarmentPlanStore(runtime.state_root).load(plan.plan_id)
        if saved_plan.plan_sha256 != plan.plan_sha256 or not plan.ready:
            raise ValueError("NATIVE_GARMENT_PLAN_NOT_EXECUTABLE")
        profile_id = record["authoring"]["profile_id"]
        route = self._route(plan.spec, profile_id)
        self.approved_capabilities(plan, record, profile_id)
        journal = _ParentJournal(session, job["job_id"], plan)
        cached = journal.claim()
        if cached is not None:
            return cached
        execution = {
            "effect_state": "none",
            "operations": [],
            "mutations": 0,
            "created": [],
            "seams": [],
        }
        try:
            with session.writer(execution) as lease:
                snapshot = session.inspect()
                grant = session.bridge.job_context["policy_grant"]
                admit_native_garment_scope(session, grant, snapshot.value)
                environment = self._environment(runtime, session, plan.spec, route, snapshot)
                if (
                    environment.diagnostics
                    or digest(environment.capabilities) != plan.capability_sha256
                    or digest(environment.avatar_observation) != plan.avatar_sha256
                    or canonical_bytes(environment.authoring)
                    != canonical_bytes(record["authoring"])
                ):
                    raise ValueError("NATIVE_GARMENT_ENVIRONMENT_CHANGED_BEFORE_ENTRY")
                handler = self.recipe_factory(session, route.recipe_profile_id)
                recipe_runner = getattr(handler, "recipe_runner", None)
                if type(recipe_runner) is not RecipeRunner or recipe_runner.session is not session:
                    raise ValueError("NATIVE_GARMENT_RECIPE_RUNNER_REQUIRED")
                reasons = recipe_runner.blockers(plan.recipe)
                if reasons:
                    raise ValueError("NATIVE_GARMENT_RECIPE_PREREQUISITES:" + ",".join(reasons))
                if cancel():
                    raise ValueError("NATIVE_GARMENT_CANCELLED_AT_BOUNDARY")
                parent = SimpleNamespace(
                    backend="broker",
                    parent_job_id=job["job_id"],
                    recipe_runner=recipe_runner,
                    capabilities=environment.capabilities,
                    avatar_observation=environment.avatar_observation,
                )
                scope_row = environment.capabilities.get("authoring.execution_scope", {})
                if type(scope_row) is dict and type(scope_row.get("observation")) is dict:
                    # This is the just-authenticated installed environment's
                    # current source projection, not an input ownership flag.
                    parent.execution_scope_observation = ObservedSnapshot(
                        scope_row["observation"], session
                    )
                if plan.spec.execution_scope.mode == "owned_project":
                    from .owned_project_restore import OwnedProjectCheckpointAdapter

                    if route.owned_project_source_factory is None:
                        raise ValueError("OWNED_PROJECT_FULL_SEMANTIC_SOURCE_UNAVAILABLE")
                    parent.owned_project_state_source = route.owned_project_source_factory(
                        session, plan, parent
                    )
                    # Refuse missing lifecycle/readback authority before even
                    # the initial project save can enter native code.
                    OwnedProjectCheckpointAdapter.preflight_parent(session, plan, parent)
                execution["effect_state"] = "unknown"
                journal.save(execution)
                checkpoint = session.checkpoint(execution)
                execution["checkpoint"] = checkpoint
                execution["effect_state"] = checkpoint.get("effect_state", "unknown")
                journal.save(execution)
                if checkpoint.get("valid") is not True:
                    raise ValueError("NATIVE_GARMENT_CHECKPOINT_UNCONFIRMED")
                stages = NativeGarmentStages(
                    session,
                    job_id=job["job_id"],
                    plan_sha256=plan.plan_sha256,
                    record=execution,
                    cancel=cancel,
                )
                context = StageExecutionContext(
                    session,
                    stages,
                    lease,
                    checkpoint,
                    recipe_runner.compile(plan.recipe),
                    execution,
                    (digest(snapshot.value["instance"]), snapshot.value["document_id"]),
                    cancel,
                )
                parent.stage_context = context
                if plan.spec.execution_scope.mode == "owned_project":
                    # Phase construction can bind its adaptive callbacks to this
                    # concrete adapter before closing over a runtime object.
                    parent.owned_project_checkpoint = OwnedProjectCheckpointAdapter(
                        context, plan, parent
                    )

                def record_phase(phase, receipt, compiled):
                    execution.setdefault("phase_receipts", []).append(
                        {"phase": phase, "receipt": receipt}
                    )
                    journal.save(execution)

                parent.record_phase = record_phase
                parent.phase_handlers = route.phase_factory(parent, plan, context)
                if type(parent.phase_handlers) is not dict:
                    raise ValueError("NATIVE_GARMENT_PHASE_FACTORY_INVALID")
                if plan.spec.execution_scope.mode == "owned_project":
                    parent.phase_handlers.setdefault(
                        "preserve", parent.owned_project_checkpoint.phase_handler
                    )
                    adaptive = getattr(parent, "adaptive_runtime", None)
                    if adaptive is not None:
                        parent.adaptive_runtime = parent.owned_project_checkpoint.bind_runtime(
                            adaptive
                        )
                if route.measurement_factory is not None:
                    parent.garment_observer = route.measurement_factory(context, plan)
                    if (
                        type(parent.garment_observer) is not GarmentMeasurementObserver
                        or parent.garment_observer.session is not session
                    ):
                        raise ValueError("NATIVE_GARMENT_MEASUREMENT_SOURCE_REQUIRED")
                if route.delivery_factory is not None:
                    parent.garment_delivery = route.delivery_factory(context, plan)
                    if (
                        type(parent.garment_delivery) is not GarmentDelivery
                        or parent.garment_delivery.session is not session
                    ):
                        raise ValueError("NATIVE_GARMENT_DELIVERY_SOURCE_REQUIRED")
                result = execute_garment(parent, plan)
                # Recipe mutations are counted only after authenticated native
                # success. Preserve that evidence for the common broker result
                # classifier rather than making it infer entry from a phase name.
                result["mutations"] = execution["mutations"]
                if result.get("status") in {"completed", "generated_candidate_sealed"}:
                    result["postcondition_state"] = "passed"
        except Exception as error:
            effect = (
                "unknown"
                if getattr(error, "native_outcome_unknown", False)
                else execution["effect_state"]
            )
            execution["effect_state"] = effect
            reason = getattr(error, "reason_code", str(error))
            cancelled = reason in {
                "GARMENT_CANCELLED_AT_BOUNDARY",
                "NATIVE_GARMENT_CANCELLED_AT_BOUNDARY",
            }
            result = {
                "status": (
                    "unknown_outcome"
                    if effect == "unknown"
                    else "cancelled"
                    if cancelled
                    else "precondition_failed"
                    if effect == "none"
                    else "failed"
                ),
                "effect_state": effect,
                "reason_code": reason,
                "automatic_retry_allowed": False,
                "plan_id": plan.plan_id,
                "execution_state": "interrupted",
                "mutations": execution["mutations"],
            }
        if plan.spec.execution_scope.mode == "generated_candidate":
            result.update(
                success_scope="generated_candidate_only",
                generated_batch_state="pending",
                editable_project_verified=False,
                production_ready=False,
            )
        journal.finish(execution, result)
        return result
