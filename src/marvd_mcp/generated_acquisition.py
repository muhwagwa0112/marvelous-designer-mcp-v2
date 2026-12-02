"""Installed Windows acquisition source for approved generated batches.

Uses the acquisition policy, bounded launcher and journaled native inspection.
Importing this module performs no launch, registration or SDK work. All stage
transitions below are explicit.
"""

import math
import time
from contextlib import closing
from contextvars import ContextVar
from copy import deepcopy
from pathlib import Path
from uuid import UUID, uuid5

from .atomic import atomic_write_json
from .generated_candidates import ActionKind, EvidenceRejected, WorkerEvidence
from .generated_store import GeneratedCandidateStore, _deadline
from .lock import InterProcessLock
from .security import sign_mapping, verify_mapping
from .shared.codec import canonical_bytes, digest, loads

_PREPARING = ContextVar("generated_acquisition_preparing", default=None)
SOURCE_ID = "generated_windows_worker_v1"


def _require(value, reason):
    if not value:
        raise EvidenceRejected(reason)


def _same(left, right):
    return canonical_bytes(left) == canonical_bytes(right)


def _marker_path():
    from .config import LOCAL_APP_DATA

    return LOCAL_APP_DATA / "MarvD" / "MCP" / "application-launch" / "md-wmi-launch.json"


def _signed_record(value, secret):
    return {**value, "signature": sign_mapping(value, secret)}


def _replace_paths(value, asset, exported):
    if isinstance(value, dict):
        return {key: _replace_paths(item, asset, exported) for key, item in value.items()}
    if isinstance(value, list):
        return [_replace_paths(item, asset, exported) for item in value]
    if value == "$AVATAR_ASSET":
        return asset
    if value == "$AVATAR_OBJ":
        return exported
    return value


class InstalledGeneratedAcquisitionSource:
    """A fixed producer using actual WMI, bootstrap, native journals and approval."""

    source_id = SOURCE_ID

    def __init__(self, bridge, installed_bundle):
        from .shared.bootstrap import file_digest

        self.bridge, self.bundle = bridge, installed_bundle
        self._store = None
        policy_path = Path(__file__).parent / "workorder" / "generated_acquisition_policy.py"
        self.source_sha256 = digest(
            {"producer": file_digest(Path(__file__)), "policy": file_digest(policy_path)}
        )

    @property
    def store(self):
        # Runtime registration precedes Engine.confirmations, which owns the
        # approval secret. Only an actual approved-batch operation needs this
        # store; installing a route must not invent approval authority.
        if self._store is None:
            from .broker.store import JobStore

            store = GeneratedCandidateStore(
                JobStore(self.bridge.authority_root), approval_root=self.bridge.root
            )
            with closing(store.jobs.connect()) as db:
                db.execute("""CREATE TABLE IF NOT EXISTS generated_acquisitions(
                  action_id TEXT PRIMARY KEY, state TEXT NOT NULL, version INTEGER NOT NULL,
                  payload_json BLOB NOT NULL, signature TEXT NOT NULL)""")
            self._store = store
        return self._store

    def record(self, action):
        self.store._same_action(action)
        with closing(self.store.jobs.connect()) as db:
            row = db.execute(
                "SELECT * FROM generated_acquisitions WHERE action_id=?", (action.action_id,)
            ).fetchone()
        if row is None:
            return None
        value = loads(bytes(row["payload_json"]))
        _require(
            verify_mapping({**value, "signature": row["signature"]}, self.store.secret)
            and value["action_id"] == action.action_id
            and value["run_id"] == action.run_id
            and value["arguments_sha256"] == digest(loads(action.arguments_json))
            and value["state"] == row["state"]
            and value["version"] == row["version"]
            and value["source_sha256"] == self.source_sha256,
            "GENERATED_ACQUISITION_RECORD_CHANGED",
        )
        return value

    def write(self, action, previous, state, **changes):
        value = {
            **(previous or {}),
            **changes,
            "state": state,
            "version": 0 if previous is None else previous["version"] + 1,
            "action_id": action.action_id,
            "run_id": action.run_id,
            "arguments_sha256": digest(loads(action.arguments_json)),
            "source_sha256": self.source_sha256,
        }
        payload = canonical_bytes(value)
        signature = sign_mapping(value, self.store.secret)
        with closing(self.store.jobs.connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                if previous is None:
                    db.execute(
                        "INSERT INTO generated_acquisitions VALUES(?,?,?,?,?)",
                        (action.action_id, state, 0, payload, signature),
                    )
                else:
                    changed = db.execute(
                        'UPDATE generated_acquisitions SET '
                        'state=?,version=?,payload_json=?,signature=? '
                        "WHERE action_id=? AND state=? AND version=?",
                        (
                            state,
                            value["version"],
                            payload,
                            signature,
                            action.action_id,
                            previous["state"],
                            previous["version"],
                        ),
                    ).rowcount
                    _require(changed == 1, "GENERATED_ACQUISITION_CAS_CONFLICT")
                db.execute("COMMIT")
            except BaseException:
                db.execute("ROLLBACK")
                raise
        return value

    def preflight(self, plan, store):
        _require(
            store.load_approved_batch(plan.run_id) == plan
            and store.jobs.root.resolve() == self.store.jobs.root.resolve(),
            "GENERATED_ACQUISITION_BATCH_CHANGED",
        )
        manifest = store.approval_manifest(plan.run_id)
        from .generated_preparation import require_preparation_retired

        require_preparation_retired(self.bridge, store, plan.run_id)
        policy = manifest.get("acquisition_policy")
        _require(
            type(policy) is dict
            and policy.get("source_id") == self.source_id
            and policy.get("source_sha256") == self.source_sha256
            and policy.get("bundle_id") == self.bundle.BUNDLE_ID
            and policy.get("allow_prepared_local_edits") is True
            and policy.get("bootstrap_contract_reads_per_worker") == 1,
            "GENERATED_ACQUISITION_APPROVED_POLICY_REQUIRED",
        )
        _require(self.bridge.profile_version == 3, "GENERATED_ACQUISITION_PROTOCOL3_REQUIRED")
        _require(
            type(manifest.get("candidate_specs")) is dict
            and type(manifest.get("worker_roots")) is dict,
            "GENERATED_ACQUISITION_FROZEN_INPUTS_REQUIRED",
        )
        for candidate in plan.candidates:
            spec = self.spec(plan.run_id, candidate.candidate_id)
            _require(
                digest(spec.model_dump(mode="json")) == candidate.spec_sha256,
                "GENERATED_CANDIDATE_SPEC_CHANGED",
            )
            self.avatar_asset(plan.run_id, spec)  # File/hash/profile/input check before launch.
        allowed_roots = [Path(path).resolve() for path in self.bridge.output_roots]
        for value in manifest["worker_roots"].values():
            root = Path(value).resolve()
            _require(
                any(parent == root or parent in root.parents for parent in allowed_roots),
                "GENERATED_WORKER_OUTPUT_NOT_IN_INSTALLED_ROOTS",
            )

    def spec(self, run_id, candidate_id):
        from .garment_specs import GarmentSpecV1

        value = self.store.approval_manifest(run_id)["candidate_specs"][candidate_id]
        return GarmentSpecV1.model_validate(value)

    def avatar_asset(self, run_id, spec):
        from .shared.bootstrap import file_digest

        manifest = self.store.approval_manifest(run_id)
        value = manifest.get("avatar_assets", {}).get(spec.avatar_ref)
        _require(
            type(value) is dict
            and set(value)
            >= {
                "path",
                "sha256",
                "profile_id",
                "landmarks",
                "measurements",
                "meters_per_asset_unit",
            },
            "GENERATED_REQUIRED_INPUT:avatar_asset_path_hash_landmarks_and_measurements",
        )
        path = Path(value["path"]).resolve(strict=True)
        _require(
            path.suffix.lower() == ".obj" and file_digest(path) == value["sha256"],
            "GENERATED_AVATAR_ASSET_CHANGED",
        )
        profiles = getattr(self.bundle, "AVATAR_PROFILES", {})
        profile = profiles.get(value["profile_id"])
        _require(
            type(profile) is dict
            and set(profile)
            >= {
                "import_operation",
                "readback_operation",
                "coordinates",
                "position_tolerance_mm",
                "source_receipts",
            }
            and profile["source_receipts"],
            "GENERATED_REQUIRED_INPUT:reviewed_avatar_import_export_profile",
        )
        _require(
            type(value["landmarks"]) is dict
            and value["landmarks"]
            and type(value["measurements"]) is dict
            and value["measurements"],
            "GENERATED_REQUIRED_INPUT:asset_bound_landmark_triangles_and_measurement_paths",
        )
        scale = value["meters_per_asset_unit"]
        _require(
            type(scale) in (int, float) and math.isfinite(scale) and scale > 0,
            "GENERATED_REQUIRED_INPUT:asset_coordinate_unit",
        )
        return {**deepcopy(value), "path": str(path), "profile_sha256": digest(profile)}

    def operations_for(self, action, record):
        asset = record.get("avatar_asset")
        if asset is None:  # Verifier acquisition loads the selected ZPRJ later.
            return []
        profile = self.bundle.AVATAR_PROFILES[asset["profile_id"]]
        _require(digest(profile) == asset["profile_sha256"], "GENERATED_AVATAR_PROFILE_CHANGED")
        result = [
            _replace_paths(profile[key], asset["path"], record["avatar_obj"])
            for key in ("import_operation", "readback_operation")
        ]
        _require(
            [(item.get("module"), item.get("function")) for item in result]
            == [("import_api", "ImportOBJW"), ("export_api", "ExportOBJW")]
            and result[0]["args"][0] == asset["path"]
            and result[1]["args"][0] == record["avatar_obj"],
            "GENERATED_AVATAR_FIXED_OPERATION_PLAN_REQUIRED",
        )
        return result

    @staticmethod
    def require_live_process(record):
        from .generated_worker_lifecycle import HeldWindowsProcess
        from .shared.bootstrap import observe_process_identity

        with HeldWindowsProcess(record["process_identity"], record["windows_owner"]) as held:
            _require(not held.exited(), "GENERATED_ACQUIRED_PROCESS_EXITED")
        actual = observe_process_identity(record["process_identity"]["pid"])
        marker = loads(_marker_path().read_bytes())
        _require(
            actual == record["process_identity"]
            and marker["state"] == "created"
            and marker["attempt_id"] == record["launch_attempt_id"]
            and marker["record"]["process_identity"] == actual,
            "GENERATED_ACQUIRED_LAUNCH_CHANGED",
        )

    def _prepare(self, action):
        from .garment_execution_scope import _overlap, _root

        plan = self.store.load_approved_batch(action.run_id)
        self.preflight(plan, self.store)
        args = loads(action.arguments_json)
        candidate_id = args.get("candidate_id") or args.get("selected_candidate_id")
        manifest = self.store.approval_manifest(action.run_id)
        root = _root(manifest["worker_roots"][action.key])
        protected = [_root(path) for path in manifest["original_scope"]["output_roots"]]
        _require(
            not any(_overlap(root, old) for old in protected),
            "GENERATED_OUTPUT_OVERLAPS_PROTECTED_ROOT",
        )
        _require(not root.exists(), "GENERATED_FRESH_WORKER_OUTPUT_REQUIRED")
        spec = self.spec(action.run_id, candidate_id)
        if args["purpose"] == "generate":
            _require(
                _root(spec.execution_scope.output_root) == root,
                "GENERATED_SPEC_OUTPUT_ROOT_CHANGED",
            )
        record = self.write(
            action,
            None,
            "prepared",
            candidate_id=candidate_id,
            output_root=str(root),
            project_root=str(root / "project"),
            worker_id=str(uuid5(UUID(action.action_id), "worker")),
            launch_attempt_id=str(uuid5(UUID(action.action_id), "md-launch")),
            avatar_obj=str(root / "avatar-readback.obj"),
            avatar_asset=self.avatar_asset(action.run_id, spec)
            if args["purpose"] == "generate"
            else None,
        )
        root.mkdir(parents=True, exist_ok=False)
        (root / "project").mkdir(exist_ok=False)
        claim = _signed_record(
            {
                "contract": "generated_output_ownership_v1",
                "run_id": action.run_id,
                "action_id": action.action_id,
                "worker_id": record["worker_id"],
                "path": str(root),
                "approval_sha256": digest(self.store.approval_receipt(action.run_id)),
            },
            self.store.secret,
        )
        atomic_write_json(root / "ownership.json", claim)
        return record

    def _owned_session(self, record, *, allow_bootstrap):
        from .native_runtime import NativeSession
        from .shared.bootstrap import bootstrap_probe
        from .shared.protocol import InstanceIdentity

        self.require_live_process(record)
        pid = record["process_identity"]["pid"]
        if allow_bootstrap:
            return self.bridge.session(pid)
        receipt = bootstrap_probe(
            self.bridge.deployment["sidecar_path"],
            pid=pid,
            wrapper_path=self.bridge.deployment["wrapper_path"],
            bundle_id=self.bridge.deployment["bundle_id"],
            expected_wrapper_sha256=self.bridge.deployment["wrapper_sha256"],
            expected_instance=record.get("instance"),
        )
        session = NativeSession(
            self.bridge, InstanceIdentity.from_mapping(receipt["instance"]), receipt
        )
        self.bridge._sessions[pid] = session
        if record.get("initial_document_id"):
            session.document_id = record["initial_document_id"]
        return session

    def _complete_output_claim(self, action, record):
        root = Path(record["output_root"])
        if not root.exists():
            # The durable action reserved this still-absent exact path; no native
            # action has started. An existing unclaimed directory is NOT adopted.
            root.mkdir(parents=True, exist_ok=False)
            (root / "project").mkdir(exist_ok=False)
            atomic_write_json(
                root / "ownership.json",
                _signed_record(
                    {
                        "contract": "generated_output_ownership_v1",
                        "run_id": action.run_id,
                        "action_id": action.action_id,
                        "worker_id": record["worker_id"],
                        "path": str(root),
                        "approval_sha256": digest(self.store.approval_receipt(action.run_id)),
                    },
                    self.store.secret,
                ),
            )
        owner_path = root / "ownership.json"
        _require(owner_path.is_file(), "GENERATED_OUTPUT_OWNER_UNPROVED_OBSERVE_ONLY")
        owner = loads(owner_path.read_bytes())
        _require(
            verify_mapping(owner, self.store.secret)
            and owner["action_id"] == action.action_id
            and owner["worker_id"] == record["worker_id"]
            and owner["path"] == str(root),
            "GENERATED_OUTPUT_OWNER_OBSERVE_ONLY",
        )

    def acquire(self, action, store):
        from .broker.named_pipe import current_identity
        from .windows_md_launch import launch_fixed_md

        _require(
            store.jobs.root.resolve() == self.store.jobs.root.resolve()
            and action.kind is ActionKind.ACQUIRE,
            "GENERATED_ACQUISITION_ACTION_REQUIRED",
        )
        with InterProcessLock(
            "generated-acquire-" + action.action_id, directory=store.jobs.root / "locks", timeout=0
        ):
            record = self.record(action) or self._prepare(action)
            if record["state"] == "prepared":
                self._complete_output_claim(action, record)
                previous_marker = (
                    loads(_marker_path().read_bytes()) if _marker_path().is_file() else None
                )
                record = self.write(
                    action,
                    record,
                    "launch_entering",
                    prior_launch_marker_sha256=digest(previous_marker),
                )
                # Proposed optional argument binds the existing global WMI record
                # to this durable intent. Existing no-MD-running checks stay intact.
                launch_fixed_md(attempt_id=record["launch_attempt_id"])
            if record["state"] == "launch_entering":
                marker = loads(_marker_path().read_bytes()) if _marker_path().is_file() else None
                if (marker or {}).get("attempt_id") != record["launch_attempt_id"] and digest(
                    marker
                ) == record["prior_launch_marker_sha256"]:
                    # Original fixed launcher persists its attempt BEFORE WMI
                    # Create. An unchanged retained predecessor proves this
                    # exact planned attempt has not been published.
                    launch_fixed_md(attempt_id=record["launch_attempt_id"])
                    marker = loads(_marker_path().read_bytes())
                _require(type(marker) is dict, "GENERATED_LAUNCH_OBSERVE_ONLY")
                _require(
                    marker.get("attempt_id") == record["launch_attempt_id"]
                    and marker.get("state") == "created",
                    "GENERATED_LAUNCH_OBSERVE_ONLY",
                )
                caller = current_identity()
                _require(
                    marker["sid"] == caller.sid and marker["session_id"] == caller.session_id,
                    "GENERATED_LAUNCH_OWNER_CHANGED",
                )
                record = self.write(
                    action,
                    record,
                    "launched",
                    launch_record=marker,
                    process_identity=marker["record"]["process_identity"],
                    windows_owner={"sid": caller.sid, "session_id": caller.session_id},
                )
            allow_bootstrap = record["state"] == "launched"
            if allow_bootstrap:
                record = self.write(action, record, "bootstrap_entering")
            elif record["state"] == "bootstrap_entering" and not self.bridge.deployment.get(
                "native_bootstrap_binding"
            ):
                from .shared.bootstrap import bootstrap_receipt_path, bootstrap_trigger_path

                pid = record["process_identity"]["pid"]
                sidecar = self.bridge.deployment["sidecar_path"]
                # Existing menu delivery writes this durable trigger first. No
                # record cleanup is allowed while this acquisition is retained.
                allow_bootstrap = (
                    not bootstrap_trigger_path(sidecar, pid).exists()
                    and not bootstrap_receipt_path(sidecar, pid).exists()
                )
            session = self._owned_session(record, allow_bootstrap=allow_bootstrap)
            if record["state"] == "bootstrap_entering":
                record = self.write(
                    action,
                    record,
                    "bootstrapped",
                    instance=session.instance.to_dict(),
                    bootstrap=session.bootstrap,
                    initial_document_id=session.document_id,
                )
            if record["state"] == "bootstrapped":
                record = self.write(
                    action, record, "contract_entering", contract_session_id=self.bridge.session_id
                )
                session.read("runtime_manifest")
                record = self.write(
                    action,
                    record,
                    "contract_ready",
                    native_contract_request_id=session._native_budget_advertisement["request_id"],
                )
            if record["state"] == "contract_entering":
                # Authenticate the original discovery receipt; never issue a new
                # discovery to replace an unacknowledged native read.
                request_ids = []
                for row in session.coordinator.inventory()["requests"]:
                    request = session.coordinator.get_request(row["id"])["payload"]
                    if (
                        request.get("session_id") == record["contract_session_id"]
                        and request["operation"].get("workflow") == "runtime_manifest"
                        and request.get("instance") == record["instance"]
                    ):
                        request_ids.append(row["id"])
                if not request_ids:
                    # A real writer excludes a delayed prior publisher. Re-read
                    # the authoritative request journal while holding that owner.
                    with session.writer():
                        rows = session.coordinator.inventory()["requests"]
                        matched = [
                            session.coordinator.get_request(row["id"])["payload"] for row in rows
                        ]
                        _require(
                            not any(
                                req.get("session_id") == record["contract_session_id"]
                                and req["operation"].get("workflow") == "runtime_manifest"
                                and req.get("instance") == record["instance"]
                                for req in matched
                            ),
                            "GENERATED_CONTRACT_DISCOVERY_CHANGED",
                        )
                        record = self.write(
                            action,
                            record,
                            "contract_entering",
                            contract_session_id=self.bridge.session_id,
                        )
                        session.read("runtime_manifest")
                        request_ids = [session._native_budget_advertisement["request_id"]]
                _require(len(request_ids) == 1, "GENERATED_CONTRACT_DISCOVERY_OBSERVE_ONLY")
                session.authenticate_native_budget_contract(request_ids[0])
                record = self.write(
                    action, record, "contract_ready", native_contract_request_id=request_ids[0]
                )
            if record["state"] in {"contract_ready", "native_entering"}:
                session.authenticate_native_budget_contract(record["native_contract_request_id"])
                return self._collect(action, session, record)
            return self.observe(action, store)

    def _collect(self, action, session, record):
        from .fabric_checkpoint import returned
        from .native_garment_stages import NativeGarmentStages
        from .native_generated_candidates import _native_terminal
        from .workorder.generated_acquisition_policy import issue_acquisition_policy

        plan = self.store.load_approved_batch(action.run_id)
        if record["state"] == "contract_ready":
            record = self.write(
                action,
                record,
                "native_entering",
                native_seconds=max(0.001, _deadline(plan) - time.time()),
            )
        operations = self.operations_for(action, record)
        grant = issue_acquisition_policy(self, action, session, operations)
        stages = NativeGarmentStages(
            session,
            job_id=action.action_id,
            plan_sha256=digest({"action": action.action_id, "operations": operations}),
            record={},
            cancel=lambda: False,
        )
        spec = self.spec(action.run_id, record["candidate_id"])
        with (
            self.bridge.job({'job_id': action.action_id, 'policy_grant': grant}),
            session.native_job_budget(
                action.action_id, action.native_reservation, seconds=record['native_seconds']
            ) as budget,
        ):
            fresh = session.inspect(stages=stages, stage_key=("acquire", "fresh"))
            _require(
                fresh.source is session
                and fresh.value["patterns_count"] == 0
                and fresh.value["patterns"] == [],
                "GENERATED_NEW_EMPTY_WORKER_REQUIRED",
            )
            results = []
            for index, operation in enumerate(operations):
                result = stages.call(("acquire", "avatar", index), operation)
                returned(result)
                results.append(result)
            current = session.inspect(stages=stages, stage_key=("acquire", "prepared"))
            _require(
                current.source is session and current.value["patterns_count"] == 0,
                "GENERATED_AVATAR_PREPARATION_CREATED_PATTERNS",
            )
            scope = self._scope(action, session, record, spec, current)
            avatar = self._avatar_observation(record, spec, results) if operations else None
            if avatar is not None:
                avatar["document_id"] = session.document_id
            token = _PREPARING.set((session, action, scope, avatar))
            try:
                request = (
                    self._prepare_child(action, session, spec, current) if operations else None
                )
            finally:
                _PREPARING.reset(token)
            accounting = budget.reconcile()
            _require(
                accounting["state"] == "ready" and accounting["pending_request_id"] is None,
                "GENERATED_ACQUISITION_NATIVE_OBSERVE_ONLY",
            )
        terminal = _native_terminal(
            self.bridge, action.action_id, session.instance.to_dict(), action.native_reservation
        )
        record = self.write(
            action,
            record,
            "sealed",
            generated_scope=scope,
            avatar_observation=avatar,
            native_garment_request=request,
            native_terminal=terminal,
            snapshot_sha256=digest(current.value),
            acquisition_policy_grant=grant,
            native_results=results,
        )
        return self._seal(action, record)

    def _scope(self, action, session, record, spec, snapshot):
        manifest = self.store.approval_manifest(action.run_id)
        original = manifest["original_scope"]
        _require(
            original["instance"]["pid"] != session.instance.pid,
            "GENERATED_ORIGINAL_PROCESS_PROTECTED",
        )
        document = {"document_id": session.document_id, "generation": session.document_generation}
        value = {
            "mode": "generated_candidate",
            "lifecycle_id": str(uuid5(UUID(action.run_id), "lifecycle")),
            "run_id": action.run_id,
            "worker_id": record["worker_id"],
            "batch_action_id": self.store.action_identity(
                action.run_id, "candidate/" + record["candidate_id"] + "/execute"
            ),
            "candidate_id": record["candidate_id"],
            "launch_attempt_id": record["launch_attempt_id"],
            "instance": session.instance.to_dict(),
            "document": document,
            "output_roots": [record["output_root"]],
            "project_root": record["project_root"],
            "recipe_spec_sha256": digest(spec.model_dump(mode="json")),
            "fresh_pattern_count": 0,
            "original": {
                "instance": original["instance"],
                "document": {
                    "document_id": original["document_id"],
                    "generation": original["document_generation"],
                },
                "protected_roots": original["output_roots"],
            },
            "dedicated_process_receipts": [
                {
                    "launch_record_sha256": digest(record["launch_record"]),
                    "process_identity": record["process_identity"],
                    "windows_owner": record["windows_owner"],
                }
            ],
            "fresh_document_receipts": [
                {
                    "native_parent": action.action_id,
                    "snapshot_sha256": digest(snapshot.value),
                    "document": document,
                }
            ],
            "original_protection_receipts": [
                {
                    "batch_approval_sha256": digest(self.store.approval_receipt(action.run_id)),
                    "original_scope_sha256": digest(original),
                }
            ],
            "output_ownership_receipts": [
                loads((Path(record["output_root"]) / "ownership.json").read_bytes())
            ],
            "deployment_receipts": [
                {
                    "bundle_id": self.bridge.deployment["bundle_id"],
                    "config_sha256": self.bridge.config_sha256,
                    "native_contract_request_id": record["native_contract_request_id"],
                }
            ],
        }
        value["lifecycle_scope_sha256"] = digest(value)
        return value

    def _prepare_child(self, action, session, spec, snapshot):
        # Use the actual factory assembled by create_v3_runtime's registry hook.
        from .domain_runtime import build_domain_factories
        from .engine import Engine
        from .garment_tools import GarmentPlanStore
        from .models import Capability, Risk, Route
        from .runtime_context import RuntimeContext
        from .security import authorize_intent
        from .workflows.garment import compile_garment_spec

        factories = build_domain_factories(self.bridge)
        runtime = RuntimeContext(
            state_root=self.bridge.root,
            output_roots=self.bridge.output_roots,
            mode="windows_v3",
            bridge=self.bridge,
            domain_factories=factories,
        )
        factory = factories["garment_authoring"]
        route = factory._route(
            spec, self.store.approval_manifest(action.run_id)["production_profile_id"]
        )
        environment = factory._environment(runtime, session, spec, route, snapshot)
        plan = compile_garment_spec(spec, environment.capabilities, environment.avatar_observation)
        _require(
            plan.ready and environment.authoring_admitted and not environment.diagnostics,
            "GENERATED_COMPILED_PLAN_HAS_REQUIRED_INPUT_OR_SOURCE_GAPS",
        )
        GarmentPlanStore(runtime.state_root).save(plan, environment)
        _, saved = GarmentPlanStore(runtime.state_root).load(plan.plan_id)
        capability_ids = list(factory.approved_capabilities(plan, saved, route.profile_id))
        intent_id = self.store.action_identity(
            action.run_id, "candidate/" + self.record(action)["candidate_id"] + "/execute"
        )
        approved = {
            "plan_id": plan.plan_id,
            "plan_sha256": plan.plan_sha256,
            "environment_sha256": digest(environment.authoring),
            "profile_id": route.profile_id,
            "capability_ids": capability_ids,
        }
        engine = Engine(runtime)
        try:
            receipt = authorize_intent(
                intent_id=intent_id,
                plan=approved,
                capability=Capability(
                    id="workflow.garment_authoring",
                    title="Create the prepared garment",
                    domain="garment",
                    route=Route.WORKFLOW,
                    risk=Risk.MUTATING,
                ),
                scope=environment.authoring["scope"],
                confirmations=engine.confirmations,
                local_edits_allowed=self.store.approval_manifest(action.run_id)[
                    "acquisition_policy"
                ]["allow_prepared_local_edits"],
            )
        finally:
            engine.close()
        _require(
            receipt.get("status") != "input_required", "GENERATED_CHILD_EXACT_APPROVAL_REQUIRED"
        )
        return {
            "deployment": str(self.bridge.deployment_path),
            "runtime_root": str(self.bridge.root),
            "pid": session.instance.pid,
            "profile_id": route.profile_id,
            "plan_id": plan.plan_id,
            "plan_sha256": plan.plan_sha256,
            "environment_sha256": digest(environment.authoring),
            "intent_id": intent_id,
            "approval_receipt": receipt,
            "timeout": spec.budget.seconds,
        }

    def _seal(self, action, record):
        scope = record["generated_scope"]
        evidence = WorkerEvidence(
            record["worker_id"],
            scope["lifecycle_scope_sha256"],
            record["output_root"],
            "generated-output-owner:" + digest(scope["output_ownership_receipts"]),
            "generated-fresh-document:" + digest(scope["fresh_document_receipts"]),
            "generated-deployment:" + digest(scope["deployment_receipts"]),
        )
        source = {
            "producer": SOURCE_ID,
            "acquisition": record,
            "generated_scope": scope,
            "process_identity": record["process_identity"],
            "windows_owner": record["windows_owner"],
            "lifecycle_policy_sha256": digest(
                self.store.approval_manifest(action.run_id)["worker_lifecycle_policy"]
            ),
            "native_runtime": {
                "deployment": str(self.bridge.deployment_path),
                "runtime_root": str(self.bridge.root),
                "native_contract_request_id": record["native_contract_request_id"],
            },
        }
        if record["native_garment_request"] is not None:
            source["native_garment_request"] = record["native_garment_request"]
        self.store.seal_source_receipt(action, evidence, source)
        return evidence

    def observe(self, action, store):
        record = self.record(action)
        if record is None or record["state"] != "sealed":
            return None
        self._seal(action, record)  # Pure original-record last write only.
        return self.store.source_receipt(action.action_id)

    def authenticate(self, action, raw, store):
        expected = self.observe(action, store)
        if expected is None:
            return None
        _require(_same(raw, expected), "GENERATED_ACQUISITION_SOURCE_RECEIPT_CHANGED")
        from .native_generated_candidates import _native_terminal

        record = expected["source"]["acquisition"]
        terminal = _native_terminal(
            self.bridge, action.action_id, record["instance"], action.native_reservation
        )
        _require(
            _same(terminal, record["native_terminal"]),
            "GENERATED_ACQUISITION_COUNTER_CHAIN_CHANGED",
        )
        return self.store.source_evidence(action.action_id)

    def recheck_cached(self, action, evidence, store):
        _require(
            self.authenticate(action, self.observe(action, store), store) == evidence,
            "GENERATED_CACHED_ACQUISITION_CHANGED",
        )

    def unknown_action_observed(self, action, raw, store):
        # Acquisition uncertainty never pretends to be a fresh WorkerEvidence.
        return False

    def _avatar_observation(self, record, spec, results):
        return _avatar_observation(self, record, spec, results)


def generated_scope_for(session, spec, snapshot):
    """Return the existing execution-scope row from an actual installed producer."""
    active = _PREPARING.get()
    if active is not None and active[0] is session:
        value = active[2]
    else:
        from .broker.store import JobStore
        from .workorder.native_garment_policy import _validated_session_grant

        grant = _validated_session_grant(session)
        _require(
            grant is not None and type(grant.get("generated_candidate")) is dict,
            "GENERATED_AUTHENTICATED_WORKER_SOURCE_REQUIRED",
        )
        value = grant["generated_candidate"]["observation"]
        store = GeneratedCandidateStore(
            JobStore(session.bridge.authority_root), approval_root=session.bridge.root
        )
        acquired_id = store.action_identity(
            value["run_id"], "candidate/" + value["candidate_id"] + "/acquire"
        )
        receipt = store.source_receipt(acquired_id)
        _require(
            receipt is not None and _same(receipt["source"]["generated_scope"], value),
            "GENERATED_ACQUISITION_SOURCE_SCOPE_CHANGED",
        )
        from .generated_scope import require_generated_worker

        require_generated_worker(session, grant["generated_candidate"])
    _require(
        snapshot.source is session
        and value["instance"] == session.instance.to_dict()
        and value["document"]
        == {"document_id": session.document_id, "generation": session.document_generation}
        and value["recipe_spec_sha256"] == digest(spec.model_dump(mode="json"))
        and snapshot.value["patterns_count"] == 0,
        "GENERATED_CURRENT_FRESH_SCOPE_CHANGED",
    )
    return {"contract": "generated_candidate_scope_v1", "observation": deepcopy(value)}


def current_avatar_observation(session, spec, snapshot, installed_bundle):
    active = _PREPARING.get()
    if active is not None and active[0] is session:
        observed = active[3]
    else:
        row = generated_scope_for(session, spec, snapshot)["observation"]
        from .broker.store import JobStore

        store = GeneratedCandidateStore(
            JobStore(session.bridge.authority_root), approval_root=session.bridge.root
        )
        action_id = store.action_identity(
            row["run_id"], "candidate/" + row["candidate_id"] + "/acquire"
        )
        receipt = store.source_receipt(action_id)
        _require(receipt is not None, "GENERATED_AVATAR_SOURCE_RECEIPT_REQUIRED")
        observed = receipt["source"]["acquisition"]["avatar_observation"]
    _require(
        type(observed) is dict
        and observed.get("avatar_ref") == spec.avatar_ref
        and observed.get("source_receipts")
        and observed.get("measurements")
        and observed.get("landmarks_mm"),
        "GENERATED_REQUIRED_INPUT:observed_avatar_landmarks_measurements",
    )
    return deepcopy(observed)


def _avatar_observation(source, record, spec, results):
    from .artifacts.mesh_observation import read_obj_geometry
    from .artifacts.paths import InspectionLimits
    from .garment_quality import canonical_vertices
    from .installed_measurement_provider import landmarks_from_bound_mesh

    asset = record["avatar_asset"]
    profile = source.bundle.AVATAR_PROFILES[asset["profile_id"]]
    _require(
        len(results) == 2
        and all(
            row.get("api_outcome") == "success" and row.get("effect_state") != "unknown"
            for row in results
        ),
        "GENERATED_AVATAR_IMPORT_EXPORT_UNCONFIRMED",
    )
    original = read_obj_geometry(asset["path"], limits=InspectionLimits())
    mesh = read_obj_geometry(record["avatar_obj"], limits=InspectionLimits())
    _require(original["artifact"]["sha256"] == asset["sha256"], "GENERATED_AVATAR_ASSET_CHANGED")
    actual = canonical_vertices(mesh["vertices"], profile["coordinates"])
    expected = [
        [float(c) * asset["meters_per_asset_unit"] * 1000.0 for c in point]
        for point in original["vertices"]
    ]
    tolerance = profile["position_tolerance_mm"]
    _require(
        type(tolerance) in (int, float) and math.isfinite(tolerance) and tolerance > 0,
        "GENERATED_AVATAR_MATCH_TOLERANCE_UNQUALIFIED",
    )
    receipts = [
        {
            "asset_sha256": asset["sha256"],
            "import_request_id": results[0]["request_id"],
            "readback_request_id": results[1]["request_id"],
            "artifact_sha256": mesh["artifact"]["sha256"],
            "profile_sha256": digest(profile),
        },
        *deepcopy(profile["source_receipts"]),
    ]
    mapped = {}
    for name, binding in asset["landmarks"].items():
        _require(
            binding.get("artifact_sha256") == asset["sha256"]
            and len(binding.get("vertex_indices", [])) == len(binding.get("weights", [])) == 3,
            "GENERATED_REQUIRED_INPUT:asset_bound_landmark_triangle:" + name,
        )
        indices = []
        for index in binding["vertex_indices"]:
            _require(
                type(index) is int and 0 <= index < len(expected),
                "GENERATED_AVATAR_LANDMARK_INDEX_INVALID",
            )
            matches = [
                i
                for i, position in enumerate(actual)
                if math.dist(position, expected[index]) <= tolerance
            ]
            _require(
                len(matches) == 1,
                "GENERATED_REQUIRED_INPUT:unambiguous_avatar_landmark_correspondence:" + name,
            )
            indices.append(matches[0])
        mapped[name] = {
            "artifact_sha256": mesh["artifact"]["sha256"],
            "vertex_indices": indices,
            "weights": binding["weights"],
            "source_receipts": receipts + [{"asset_landmark": deepcopy(binding)}],
        }
    landmarks = landmarks_from_bound_mesh(mesh, mapped, coordinates=profile["coordinates"])
    positions = {name: row["position_mm"] for name, row in landmarks.items()}
    measurements = {}
    for name, definition in asset["measurements"].items():
        names = definition["landmarks"]
        _require(
            type(names) is list and len(names) >= 2 and all(key in positions for key in names),
            "GENERATED_REQUIRED_INPUT:measurement_landmark_path:" + name,
        )
        points = [positions[key] for key in names]
        if definition.get("closed") is True:
            points.append(points[0])
        value = sum(math.dist(a, b) for a, b in zip(points, points[1:], strict=False))
        measurements[name] = {
            "availability": "observed",
            "unit": "mm",
            "value": value,
            "coverage": 1,
            "source_receipts": receipts + [{"measurement_path": deepcopy(definition)}],
            "avatar_ref": spec.avatar_ref,
        }
    return {
        "avatar_ref": spec.avatar_ref,
        "source_sha256": asset["sha256"],
        "measurements": measurements,
        "landmarks_mm": positions,
        "source_receipts": receipts,
    }
