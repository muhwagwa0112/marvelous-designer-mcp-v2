"""Frozen ordinary export stages and broker-owned, non-replaying evaluation.

Profiles and evidence sources are installed Python objects. Wire plans contain
only their immutable identities, fixed native operations, paths and user quality
thresholds. The default installation has no qualified physical export source.
"""

from __future__ import annotations

import json
import os
import tempfile
import uuid
from copy import deepcopy
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from .adapters.export import compile_export_options, export_operation
from .artifacts.paths import InspectionLimits, checked_path, file_record
from .artifacts.staging import StagingArea, create_staging_dir, publish_completion_manifest
from .artifacts.verification import verify_bundle
from .atomic import atomic_write_json
from .ordinary_artifacts import OrdinaryArtifactAuthority, _require
from .presets.export_profiles import ExportProfile, ReviewedExportBinding
from .scene.snapshots import ObservedSnapshot
from .shared.codec import canonical_bytes, digest, loads
from .workflows.export import ExportRunner, _json_value

CONTRACT = "ordinary_frozen_export_phases_v1"
KEY = "ordinary_export_phases"


@dataclass(frozen=True)
class InstalledOrdinaryExportRoute:
    """Installation-only route; never constructed from a tool payload.

    quality_source.qualify(scope, panel_ids) returns a source-bound snapshot;
    quality_source.observe(mesh, context) consumes admitted artifacts only. It
    receives no native transport/session, writer or mutation callback.
    """

    id: str
    profile: ExportProfile
    binding: ReviewedExportBinding
    quality_source: object
    consumer: object = None
    approved_source_roots: tuple = ()


@dataclass(frozen=True)
class InstalledOrdinaryProjectRoute:
    """Installed native project export and independent editable-content reader.

    The reader parses the returned artifact without an MD session/transport.
    Target-tool consumer import is a separate, explicitly requested mesh check.
    """

    id: str
    source: object
    function: str = "ExportZPrjW"
    thumbnail: bool = False


def _project_operation(route, path):
    return {
        "kind": "api",
        "capability_id": "api.export_api." + route.function,
        "module": "export_api",
        "function": route.function,
        "workflow": None,
        "args": [str(path), route.thumbnail],
        "kwargs": {},
    }


def _bounded_bytes(path, limit=4 * 1024 * 1024):
    with path.open("rb") as stream:
        content = stream.read(limit + 1)
    _require(len(content) <= limit, "GARMENT_COMPLETION_RECORD_LIMIT")
    return content


def installed_routes():
    # Static call with no runtime returns empty to preserve fail-closed offline invariants.
    # Live/qualified MD .263 installations resolve concrete routes via installed_routes_for_runtime.
    return {}


def installed_routes_for_runtime(runtime: dict, *, output_root: Path):
    """Return concrete MD 2026.1.263.59265 ordinary export/project routes for ``runtime``."""
    from .concrete_garment_routes import default_ordinary_routes_263

    return default_ordinary_routes_263(runtime, output_root=Path(output_root))


class OrdinaryGarmentPhaseFactory:
    def __init__(self):
        self.routes = installed_routes()

    def _qualified_project(self, route, scope, panels):
        _require(
            type(route) is InstalledOrdinaryProjectRoute
            and route.function == "ExportZPrjW"
            and type(route.thumbnail) is bool,
            "GARMENT_ORDINARY_PROJECT_SOURCE_UNAVAILABLE",
        )
        observed = route.source.qualify(deepcopy(scope), list(panels))
        _require(
            isinstance(observed, ObservedSnapshot) and observed.source is route.source,
            "GARMENT_ORDINARY_PROJECT_SOURCE_REQUIRED",
        )
        q = observed.value
        _require(
            q.get("contract") == "ordinary_editable_project_v1"
            and q.get("scope") == scope
            and q.get("panel_ids") == list(panels)
            and q.get("evidence_origin") == "md_native"
            and q.get("function") == route.function
            and q.get("signature") == "ExportZPrjW(arg0: str, arg1: bool) -> str"
            and q.get("native_effect_receipts")
            and q.get("editable_content_evidence_id")
            and q.get("editable_content_validation_receipts")
            and q.get("consumer_scope") == "requested_mesh_formats",
            "GARMENT_ORDINARY_PROJECT_CONTRACT_UNQUALIFIED",
        )
        return {
            "route_id": route.id,
            "function": route.function,
            "thumbnail": route.thumbnail,
            "qualification": deepcopy(q),
        }

    def _qualified(self, route, scope, panels):
        _require(
            type(route) is InstalledOrdinaryExportRoute
            and isinstance(route.profile, ExportProfile)
            and isinstance(route.binding, ReviewedExportBinding)
            and route.profile.format == "obj"
            and route.profile.options.get("bExportGarment") is True
            and route.profile.options.get("bExportAvatar") is False
            and route.profile.options.get("bThin") is True
            and route.profile.options.get("bSaveInZip") is False
            and route.profile.animation_scope == "none"
            and route.binding.runtime_fingerprint == scope["runtime_key"],
            "GARMENT_ORDINARY_EXPORT_PROFILE_UNQUALIFIED",
        )
        observed = route.quality_source.qualify(deepcopy(scope), list(panels))
        _require(
            isinstance(observed, ObservedSnapshot) and observed.source is route.quality_source,
            "GARMENT_ORDINARY_EXPORT_SOURCE_REQUIRED",
        )
        q = observed.value
        _require(
            q.get("contract") == "ordinary_export_quality_v1"
            and q.get("scope") == scope
            and q.get("panel_ids") == list(panels)
            and q.get("evidence_origin") == "md_native"
            and q.get("physical_units_verified") is True
            and q.get("axis_basis_verified") is True
            and q.get("entire_document_garment_only") is True
            and q.get("source_receipts")
            and q.get("coordinate_evidence_id") == route.profile.coordinates.evidence_id,
            "GARMENT_ORDINARY_EXPORT_PHYSICAL_SELECTION_UNQUALIFIED",
        )
        compile_export_options(
            route.profile, route.binding, runtime_fingerprint=scope["runtime_key"]
        )
        binding = asdict(route.binding)
        for name, value in binding.items():
            if isinstance(value, (set, frozenset)):
                binding[name] = sorted(value)
        return {
            "route_id": route.id,
            "profile": _json_value(asdict(route.profile)),
            "binding": _json_value(binding),
            "qualification": deepcopy(q),
            "approved_source_roots": [str(Path(p).resolve()) for p in route.approved_source_roots],
        }

    def observe(self, scope, spec, *, existing_patterns):
        panels = [panel.id for panel in spec.panels]
        rows, blockers = {}, []
        for format in spec.output_profile.formats:
            try:
                _require(
                    existing_patterns == [], "GARMENT_ORDINARY_EXPORT_EXISTING_PATTERNS_UNSUPPORTED"
                )
                _require(
                    format == "obj"
                    and not spec.output_profile.retopology
                    and not spec.output_profile.skinned,
                    "GARMENT_ORDINARY_OUTPUT_FORMAT_UNSUPPORTED",
                )
                route = self.routes.get(format)
                _require(route is not None, "GARMENT_ORDINARY_QUALIFIED_EXPORT_SOURCE_UNAVAILABLE")
                descriptor = self._qualified(route, scope, panels)
                required = (
                    set(spec.output_profile.mesh_quality.metrics)
                    if spec.output_profile.mesh_quality
                    else set()
                )
                _require(
                    required
                    and required <= set(descriptor["qualification"].get("metric_names", [])),
                    "GARMENT_ORDINARY_OUTPUT_QUALITY_COVERAGE_UNAVAILABLE",
                )
                if spec.output_profile.require_consumer:
                    _require(
                        route.profile.consumer_id == spec.output_profile.consumer_id
                        and route.consumer is not None
                        and descriptor["qualification"].get("consumer_id")
                        == spec.output_profile.consumer_id
                        and descriptor["qualification"].get("consumer_validation_receipts"),
                        "GARMENT_ORDINARY_CONSUMER_UNQUALIFIED",
                    )
                rows[format] = descriptor
            except (ValueError, AttributeError, KeyError) as error:
                blockers.append(
                    {
                        "feature": "authoring.final_quality",
                        "target": format,
                        "reason_code": getattr(error, "reason_code", str(error)),
                    }
                )
        if spec.output_profile.editable_project:
            try:
                rows["zprj"] = self._qualified_project(self.routes.get("zprj"), scope, panels)
            except (ValueError, AttributeError, KeyError) as error:
                blockers.append(
                    {
                        "feature": "authoring.export",
                        "target": "zprj",
                        "reason_code": getattr(error, "reason_code", str(error)),
                    }
                )
        return {
            "contract": CONTRACT,
            "scope": deepcopy(scope),
            "routes": rows,
            "blockers": blockers,
        }

    def append(self, plan, ordinary, observed, *, output_root):
        spec = plan.spec
        if observed.get("contract") != CONTRACT or observed.get("blockers"):
            return ordinary, set(), list(observed.get("blockers", []))
        if not ordinary.get("stage_ids"):
            return (
                ordinary,
                set(),
                [
                    {
                        "feature": "authoring.final_quality",
                        "target": spec.garment_id,
                        "reason_code": "GARMENT_ORDINARY_PATTERN_STAGE_REQUIRED",
                    }
                ],
            )
        result = deepcopy(ordinary)
        rows = []
        bundle_id = str(uuid.uuid5(uuid.NAMESPACE_URL, plan.plan_sha256 + digest(observed)))
        root = Path(output_root).resolve() / ("garment-" + bundle_id)
        _require(not root.exists(), "GARMENT_FROZEN_EXPORT_PATH_ALREADY_EXISTS")
        for format in spec.output_profile.formats:
            descriptor = observed["routes"][format]
            route = self.routes.get(format)
            _require(
                self._qualified(route, observed["scope"], [p.id for p in spec.panels])
                == descriptor,
                "GARMENT_ORDINARY_EXPORT_INSTALLATION_CHANGED",
            )
            profile = replace(
                route.profile,
                quality=spec.output_profile.mesh_quality.to_runtime_profile(),
                required_level="consumer"
                if spec.output_profile.require_consumer
                else "dependency_closure",
                consumer_id=route.profile.consumer_id
                if spec.output_profile.require_consumer
                else None,
                consumer_expectation=route.profile.consumer_expectation
                if spec.output_profile.require_consumer
                else None,
            )
            identity = str(
                uuid.uuid5(uuid.NAMESPACE_URL, plan.plan_sha256 + digest(observed) + format)
            )
            directory = root / ("export-" + identity)
            output = directory / profile.expected_files[0]
            checked_path(output, (root,), must_exist=False)
            _require(not directory.exists(), "GARMENT_FROZEN_EXPORT_PATH_ALREADY_EXISTS")
            operation = export_operation(
                profile,
                output,
                compile_export_options(
                    profile, route.binding, runtime_fingerprint=observed["scope"]["runtime_key"]
                ),
            )
            stage_id = "garment:final_export:" + format
            operation["kwargs"]["_native_call_budget"] = {
                "$stage_ref": {
                    "stage_id": result["stage_ids"][-1],
                    "path": ["native_call_budget", "remaining"],
                }
            }
            result["operations"].append(operation)
            result["stage_ids"].append(stage_id)
            result["stage_phases"].append("final_quality")
            rows.append(
                {
                    "stage_id": stage_id,
                    "format": format,
                    "export_id": identity,
                    "output_root": str(root),
                    "path": str(output),
                    "route": descriptor,
                    "profile": _json_value(asdict(profile)),
                }
            )
        if spec.output_profile.editable_project:
            descriptor = observed["routes"]["zprj"]
            route = self.routes.get("zprj")
            _require(
                self._qualified_project(route, observed["scope"], [p.id for p in spec.panels])
                == descriptor,
                "GARMENT_ORDINARY_PROJECT_INSTALLATION_CHANGED",
            )
            identity = str(
                uuid.uuid5(uuid.NAMESPACE_URL, plan.plan_sha256 + digest(observed) + "zprj")
            )
            path = root / ("export-" + identity) / "garment.zprj"
            operation = _project_operation(route, path)
            operation["kwargs"]["_native_call_budget"] = {
                "$stage_ref": {
                    "stage_id": result["stage_ids"][-1],
                    "path": ["native_call_budget", "remaining"],
                }
            }
            stage_id = "garment:final_export:zprj"
            result["operations"].append(operation)
            result["stage_ids"].append(stage_id)
            result["stage_phases"].append("export")
            rows.append(
                {
                    "stage_id": stage_id,
                    "format": "zprj",
                    "export_id": identity,
                    "output_root": str(root),
                    "path": str(path),
                    "route": descriptor,
                    "profile": {
                        "format": "zprj",
                        "expected_files": ["garment.zprj"],
                        "required_level": "dependency_closure",
                    },
                }
            )
        result[KEY] = {
            "contract": CONTRACT,
            "scope": observed["scope"],
            "garment_plan_sha256": plan.plan_sha256,
            "panel_ids": [p.id for p in spec.panels],
            "rows": rows,
            "bundle_root": str(root),
            "bundle_id": bundle_id,
            "editable_project_required": spec.output_profile.editable_project,
        }
        handled = {"export", "consumer_verify"}
        if spec.output_profile.formats:
            handled.add("final_quality")
        return result, handled, []


def _factory(runtime):
    factory = runtime.domain_factories.get("ordinary_garment_phases")
    _require(
        type(factory) is OrdinaryGarmentPhaseFactory, "GARMENT_ORDINARY_PHASE_FACTORY_UNAVAILABLE"
    )
    return factory


def _row(job, operation=None, *, stage_id=None):
    plan = job["request"]["plan"]
    phases = plan.get(KEY)
    if phases is None:
        return None
    _require(
        type(phases) is dict
        and phases.get("contract") == CONTRACT
        and phases.get("scope") == plan.get("expected_document_scope")
        and phases.get("garment_plan_sha256") == plan.get("garment_plan_sha256"),
        "GARMENT_FROZEN_PHASE_CONTRACT_CHANGED",
    )
    matches = (
        [row for row in phases["rows"] if row["stage_id"] == stage_id]
        if stage_id
        else [row for row in phases["rows"] if (operation.get("args") or [None])[0] == row["path"]]
    )
    _require(len(matches) <= 1, "GARMENT_FROZEN_PHASE_DUPLICATE")
    return matches[0] if matches else None


def _validate(factory, job):
    phases = job["request"]["plan"][KEY]
    from .presets.export_profiles import profile_from_mapping

    for row in phases["rows"]:
        route = factory.routes.get(row["format"])
        if row["format"] == "zprj":
            _require(
                factory._qualified_project(route, phases["scope"], phases["panel_ids"])
                == row["route"]
                and row["profile"]
                == {
                    "format": "zprj",
                    "expected_files": ["garment.zprj"],
                    "required_level": "dependency_closure",
                },
                "GARMENT_ORDINARY_PROJECT_INSTALLATION_CHANGED",
            )
            expected = _project_operation(route, Path(row["path"]))
        else:
            _require(
                factory._qualified(route, phases["scope"], phases["panel_ids"]) == row["route"],
                "GARMENT_ORDINARY_EXPORT_INSTALLATION_CHANGED",
            )
            frozen = profile_from_mapping(row["profile"])
            required_consumer = frozen.required_level == "consumer"
            _require(
                frozen.quality is not None
                and frozen.required_level in {"consumer", "dependency_closure"}
                and row["profile"]
                == _json_value(
                    asdict(
                        replace(
                            route.profile,
                            quality=frozen.quality,
                            required_level=frozen.required_level,
                            consumer_id=route.profile.consumer_id if required_consumer else None,
                            consumer_expectation=route.profile.consumer_expectation
                            if required_consumer
                            else None,
                        )
                    )
                )
                and (
                    not required_consumer
                    or route.consumer is not None
                    and row["route"]["qualification"].get("consumer_id") == frozen.consumer_id
                    and row["route"]["qualification"].get("consumer_validation_receipts")
                ),
                "GARMENT_FROZEN_PROFILE_CHANGED",
            )
            expected = export_operation(
                route.profile,
                Path(row["path"]),
                compile_export_options(
                    route.profile, route.binding, runtime_fingerprint=phases["scope"]["runtime_key"]
                ),
            )
        root = Path(row["output_root"]).resolve()
        _require(
            root == Path(phases["bundle_root"])
            and root.name == "garment-" + str(uuid.UUID(phases["bundle_id"])),
            "GARMENT_FROZEN_BUNDLE_CHANGED",
        )
        allowed = tuple(Path(path).resolve() for path in job["policy"]["allowed_output_roots"])
        _require(
            any(root == path or path in root.parents for path in allowed),
            "GARMENT_FROZEN_ROOT_UNAPPROVED",
        )
        checked_path(Path(row["path"]), allowed, must_exist=False)
        index = job["request"]["plan"]["stage_ids"].index(row["stage_id"])
        operation = deepcopy(job["request"]["plan"]["operations"][index])
        operation["kwargs"].pop("_native_call_budget", None)
        _require(
            operation == expected
            and Path(row["path"]).parent
            == Path(row["output_root"]) / ("export-" + row["export_id"]),
            "GARMENT_FROZEN_OPERATION_CHANGED",
        )


def _progress(store, job_id, key, *, claim=None, finish=None):
    """One atomic CAS; an existing started consumer is never automatically rerun."""
    with store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        row = store._row(db, job_id)
        # Job results are replaced on unknown/final settlement. The separate
        # parent-owned row must survive that replacement so a started consumer
        # can never turn into an invitation to execute it again after recovery.
        db.execute(
            "CREATE TABLE IF NOT EXISTS ordinary_phase_progress ("
            "parent_job_id TEXT NOT NULL REFERENCES jobs(id), phase TEXT NOT NULL, "
            "payload_json TEXT NOT NULL, PRIMARY KEY(parent_job_id,phase))"
        )
        saved = db.execute(
            "SELECT payload_json FROM ordinary_phase_progress WHERE parent_job_id=? AND phase=?",
            (job_id, key),
        ).fetchone()
        prior = json.loads(saved[0]) if saved else None
        if claim is not None and prior is None:
            _require(
                row["state"] == "running" and not row["cancel_requested"], "GARMENT_PARENT_STOPPED"
            )
            value = claim
        elif finish is not None:
            _require(
                prior and prior.get("state") == "started" and prior.get("token") == finish["token"],
                "GARMENT_EVALUATOR_CAS_FAILED",
            )
            value = finish
        else:
            db.execute("COMMIT")
            return prior, False
        db.execute(
            "INSERT INTO ordinary_phase_progress VALUES(?,?,?) ON CONFLICT(parent_job_id,phase) "
            "DO UPDATE SET payload_json=excluded.payload_json",
            (job_id, key, json.dumps(value, sort_keys=True)),
        )
        store._event(db, job_id, "frozen_export_progress", {"phase": key, "state": value["state"]})
        db.execute("COMMIT")
        return value, True


def prepare_ordinary_phase(job, attempt, operation, *, runtime, store):
    plan = job["request"]["plan"]
    if KEY not in plan:
        return
    _validate(_factory(runtime), job)  # All routes before the first mutation.
    bundle, _ = _progress(store, attempt["parent_job_id"], "frozen_bundle")
    bundle_root = Path(plan[KEY]["bundle_root"])
    if bundle is None:
        _require(not bundle_root.exists(), "GARMENT_FROZEN_EXPORT_PATH_ALREADY_EXISTS")
    else:
        _require(
            bundle.get("path") == str(bundle_root)
            and file_record(bundle_root / "garment-staging.json", InspectionLimits())
            == bundle["marker"],
            "GARMENT_FROZEN_BUNDLE_CHANGED",
        )
    for planned in plan[KEY]["rows"]:
        saved, _ = _progress(store, attempt["parent_job_id"], "frozen_stage:" + planned["stage_id"])
        if saved is None:
            _require(
                not Path(planned["path"]).parent.exists(),
                "GARMENT_FROZEN_EXPORT_PATH_ALREADY_EXISTS",
            )
    row = _row(job, operation)
    if row is None:
        return
    root = Path(row["output_root"])
    _require(
        any(
            root == Path(p).resolve() or Path(p).resolve() in root.parents
            for p in job["policy"]["allowed_output_roots"]
        ),
        "GARMENT_FROZEN_ROOT_UNAPPROVED",
    )
    checked_path(root, (root,), must_exist=False)
    if bundle is None:
        root.mkdir(parents=True, exist_ok=False)
        marker = root / "garment-staging.json"
        atomic_write_json(
            marker,
            {
                "contract": CONTRACT,
                "bundle_id": plan[KEY]["bundle_id"],
                "phases_sha256": digest(plan[KEY]),
                "complete": False,
            },
        )
        _progress(
            store,
            attempt["parent_job_id"],
            "frozen_bundle",
            claim={
                "state": "prepared",
                "path": str(root),
                "marker": file_record(marker, InspectionLimits()),
            },
        )
    area = create_staging_dir(root, row["export_id"], profile_digest=digest(row["profile"]))
    _progress(
        store,
        attempt["parent_job_id"],
        "frozen_stage:" + row["stage_id"],
        claim={
            "state": "prepared",
            "path": str(area.path),
            "export_id": area.export_id,
            "marker_digest": area.marker_digest,
            "row_sha256": digest(row),
        },
    )


def evaluate_ordinary_phase(job, attempt, *, store):
    plan = job["request"]["plan"]
    if KEY not in plan:
        return None
    from .broker.authoring import _position

    index, local = _position(plan, attempt["context"]["slice_start"])
    if local or index >= len(plan["stage_ids"]):
        return None
    row = _row(job, stage_id=plan["stage_ids"][index])
    if row is None:
        return None
    from .bootstrap import create_windows_runtime

    runtime = create_windows_runtime(Path(job["request"]["runtime_root"]))
    key, parent_id = "frozen_eval:" + row["stage_id"], attempt["parent_job_id"]
    token = str(uuid.uuid4())
    try:
        factory = _factory(runtime)
        _validate(factory, job)
        route = factory.routes[row["format"]]
        request_id = attempt["dispatches"][-1]["request_id"]
        authority = OrdinaryArtifactAuthority(store, job["request"]["runtime_root"])
        if row["format"] == "zprj":
            expected = _project_operation(route, Path(row["path"]))
            expected["kwargs"] = deepcopy(
                attempt["dispatches"][-1]["envelope"]["operation"]["kwargs"]
            )
            proof = authority.authenticate(
                request_id, expected_operation=expected, expected_scope=plan[KEY]["scope"]
            )
            artifact, source_receipt = proof["artifact"], proof["source_receipts"][0]
        else:
            sample = ExportRunner.observe_ordinary_obj(
                authority,
                route.profile,
                route.binding,
                runtime_fingerprint=plan[KEY]["scope"]["runtime_key"],
                request_id=request_id,
                expected_scope=plan[KEY]["scope"],
            )
            artifact, source_receipt = (
                sample.evidence["mesh"]["artifact"],
                sample.evidence["export_request"],
            )
        identity = {
            "request_id": request_id,
            "row_sha256": digest(row),
            "artifact_sha256": artifact["sha256"],
        }
        saved, claimed = _progress(
            store, parent_id, key, claim={"state": "started", "token": token, **identity}
        )
        if not claimed:
            _require(
                all(saved.get(k) == v for k, v in identity.items()),
                "GARMENT_EVALUATOR_IDENTITY_CHANGED",
            )
            if saved["state"] == "completed":
                if saved["result"]["status"] == "ok":
                    _publish_bundle(job, store=store)
                return None if saved["result"]["status"] == "ok" else saved["result"]
            return {
                "status": "unknown_outcome",
                "reason_code": "GARMENT_CONSUMER_STARTED_OBSERVE_ONLY",
                "effect_state": "applied",
                "quality_state": "unknown",
                "delivery_state": "unverified",
            }
        stage, _ = _progress(store, parent_id, "frozen_stage:" + row["stage_id"])
        _require(
            stage and stage.get("row_sha256") == digest(row), "GARMENT_FROZEN_STAGING_UNCONFIRMED"
        )
        area = StagingArea(Path(stage["path"]), stage["export_id"], stage["marker_digest"])
        from .presets.export_profiles import profile_from_mapping

        context = {
            "profile": row["profile"],
            "scope": plan[KEY]["scope"],
            "panel_ids": plan[KEY]["panel_ids"],
            "source_receipts": [source_receipt],
        }

        def quality(mesh, evidence):
            value = route.quality_source.observe(mesh, evidence)
            _require(
                type(value) is dict
                and value.get("artifact_sha256") == identity["artifact_sha256"]
                and value.get("scope") == plan[KEY]["scope"],
                "GARMENT_OUTPUT_OBSERVATION_SCOPE_CHANGED",
            )
            return value

        if row["format"] == "zprj":
            verification = verify_bundle(
                area,
                [row["path"]],
                format="zprj",
                expected_files=("garment.zprj",),
                required_level="dependency_closure",
            )
            content = (
                route.source.observe_project(Path(row["path"]), context)
                if verification.get("complete")
                else {}
            )
            passed = (
                verification.get("complete")
                and type(content) is dict
                and content.get("contract") == "ordinary_editable_content_v1"
                and content.get("state") == "passed"
                and content.get("scope") == plan[KEY]["scope"]
                and content.get("panel_ids") == plan[KEY]["panel_ids"]
                and content.get("artifact_sha256") == identity["artifact_sha256"]
                and content.get("source_receipts")
                and content.get("evidence_id")
                == row["route"]["qualification"]["editable_content_evidence_id"]
            )
            verification["editable_content"] = content
        else:
            profile = profile_from_mapping(row["profile"])
            context["consumer_expectation"] = profile.consumer_expectation
            verification = verify_bundle(
                area,
                [row["path"]],
                format=row["format"],
                expected_files=profile.expected_files,
                required_level=profile.required_level,
                require_uv=profile.require_uv,
                require_materials=profile.require_materials,
                approved_source_roots=route.approved_source_roots,
                quality_profile=profile.quality,
                quality_observer=quality,
                consumer=route.consumer if profile.consumer_id else None,
                consumer_id=profile.consumer_id,
                consumer_context=context,
            )
            passed = verification.get("complete") and verification.get("quality", {}).get(
                "complete"
            )
        # Consumer processing never authorizes changing the native artifact.
        current = file_record(Path(row["path"]), InspectionLimits())
        _require(current == artifact, "GARMENT_EXPORT_CHANGED_DURING_EVALUATION")
        result = {
            "status": "ok" if passed else "unverified",
            "effect_state": "applied",
            "format": row["format"],
            "quality_state": ("not_applicable" if row["format"] == "zprj" else "pass")
            if passed
            else (verification.get("quality") or {}).get("state", "unknown"),
            "editable_state": "pass" if passed and row["format"] == "zprj" else "not_evaluated",
            "delivery_state": "unverified",
            "verification": verification,
            **identity,
        }
        if passed:
            result["completion_manifest"] = str(
                publish_completion_manifest(area, verification, metadata=context)
            )
            result["completion_manifest_record"] = file_record(
                Path(result["completion_manifest"]), InspectionLimits()
            )
        _progress(
            store,
            parent_id,
            key,
            finish={"state": "completed", "token": token, "result": result, **identity},
        )
        if passed:
            _publish_bundle(job, store=store)
        return None if passed else result
    except Exception as error:
        return {
            "status": "unknown_outcome",
            "reason_code": getattr(error, "reason_code", "GARMENT_PHASE_EVALUATION_UNCONFIRMED"),
            "error": str(error)[:300],
            "effect_state": "applied",
            "quality_state": "unknown",
            "delivery_state": "unverified",
        }
    finally:
        runtime.close()


def _collect_bundle(job, *, store):
    phases = job["request"]["plan"].get(KEY)
    if phases is None:
        return {}
    results = []
    expected_paths = set()
    parent_id = job["request"].get("authoring_continuation", {}).get("parent_job_id", job["job_id"])
    authority = OrdinaryArtifactAuthority(store, job["request"]["runtime_root"])
    for row in phases["rows"]:
        value, _ = _progress(store, parent_id, "frozen_eval:" + row["stage_id"])
        if not value or value.get("state") != "completed":
            return {"quality_state": "unknown", "delivery_state": "unverified"}
        result = value["result"]
        _require(result.get("status") == "ok", "GARMENT_FROZEN_EXPORT_UNVERIFIED")
        with store.connect() as db:
            original = db.execute(
                "SELECT envelope_json FROM authoring_dispatches WHERE request_id=?",
                (result["request_id"],),
            ).fetchone()
        _require(original is not None, "GARMENT_FROZEN_RECEIPT_MISSING")
        authority.authenticate(
            result["request_id"],
            expected_operation=loads(original[0])["operation"],
            expected_scope=phases["scope"],
        )
        verification = result["verification"]
        staging = Path(verification["staging"])
        roots = (staging, *(Path(root) for root in verification["approved_source_roots"]))
        for record in verification["files"]:
            current = file_record(checked_path(Path(record["path"]), roots), InspectionLimits())
            _require(
                all(current[k] == record[k] for k in ("bytes", "sha256", "mtime_ns")),
                "GARMENT_FROZEN_BUNDLE_ARTIFACT_CHANGED",
            )
            if staging == Path(record["path"]).parent or staging in Path(record["path"]).parents:
                expected_paths.add(Path(record["path"]))
        completed = file_record(
            checked_path(Path(result["completion_manifest"]), (staging,)), InspectionLimits()
        )
        _require(
            completed == result["completion_manifest_record"], "GARMENT_FROZEN_COMPLETION_CHANGED"
        )
        stage, _ = _progress(store, parent_id, "frozen_stage:" + row["stage_id"])
        marker = staging / "staging.json"
        checked_path(marker, (staging,))
        _require(
            stage and digest(loads(_bounded_bytes(marker, 65536))) == stage["marker_digest"],
            "GARMENT_FROZEN_STAGING_CHANGED",
        )
        expected_paths.update((marker, Path(result["completion_manifest"])))
        results.append(result)
    bundle, _ = _progress(store, parent_id, "frozen_bundle")
    root = Path(phases["bundle_root"])
    _require(
        bundle
        and file_record(root / "garment-staging.json", InspectionLimits()) == bundle["marker"],
        "GARMENT_FROZEN_BUNDLE_CHANGED",
    )
    expected_paths.add(root / "garment-staging.json")
    allowed_dirs = {root}
    for path in expected_paths:
        allowed_dirs.update(
            parent for parent in path.parents if parent == root or root in parent.parents
        )
    pending, actual, entries = [root], set(), 0
    while pending:
        directory = pending.pop()
        with os.scandir(directory) as listing:
            for entry in listing:
                entries += 1
                _require(entries <= InspectionLimits().max_files, "GARMENT_BUNDLE_FILE_LIMIT")
                path = checked_path(Path(entry.path), (root,))
                if path.is_dir():
                    _require(path in allowed_dirs, "GARMENT_BUNDLE_INVENTORY_CHANGED")
                    pending.append(path)
                elif path != root / "delivery.complete.json":
                    actual.add(path)
    _require(actual == expected_paths, "GARMENT_BUNDLE_INVENTORY_CHANGED")
    mesh = [result for result in results if result["format"] != "zprj"]
    project_ok = not phases["editable_project_required"] or any(
        result["format"] == "zprj" and result["editable_state"] == "pass" for result in results
    )
    return {
        "quality_state": "pass"
        if mesh and all(r["quality_state"] == "pass" for r in mesh)
        else "unknown",
        "delivery_state": "verified" if results and project_ok else "unverified",
        "bundle_root": str(root),
        "frozen_export_evaluations": results,
        "consumer_scope": "requested_mesh_formats",
        "editable_scope": "qualified_artifact_content_readback",
    }


def _publish_bundle(job, *, store):
    result = _collect_bundle(job, store=store)
    if result.get("delivery_state") != "verified":
        return
    content = {
        "contract": CONTRACT,
        "complete": True,
        "result": result,
        "publication": "completion_manifest_last_write_not_bundle_atomic",
    }
    root = Path(result["bundle_root"])
    target, data = root / "delivery.complete.json", canonical_bytes(content)
    if target.exists():
        checked_path(target, (root,))
        _require(_bounded_bytes(target) == data, "GARMENT_BUNDLE_COMPLETION_CHANGED")
        return
    parent_id = job["request"].get("authoring_continuation", {}).get("parent_job_id", job["job_id"])
    parent = store.status(parent_id)
    if parent["cancel_requested"] or parent["state"] != "running":
        return
    descriptor, temporary = tempfile.mkstemp(prefix=".garment-completion-", dir=root.parent)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.link(temporary, target)  # Exclusive publication; no replacement/adoption.
    finally:
        os.unlink(temporary)


def ordinary_phase_summary(job, *, store):
    if KEY not in job["request"]["plan"]:
        return {}
    try:
        result = _collect_bundle(job, store=store)
        if result.get("delivery_state") == "verified":
            path = Path(result["bundle_root"]) / "delivery.complete.json"
            checked_path(path, (path.parent,))
            _require(
                _bounded_bytes(path)
                == canonical_bytes(
                    {
                        "contract": CONTRACT,
                        "complete": True,
                        "result": result,
                        "publication": "completion_manifest_last_write_not_bundle_atomic",
                    }
                ),
                "GARMENT_BUNDLE_COMPLETION_CHANGED",
            )
            result["completion_manifest"] = str(path)
        return result
    except (OSError, ValueError, KeyError) as error:
        return {
            "quality_state": "unknown",
            "delivery_state": "unverified",
            "reason_code": getattr(error, "reason_code", "GARMENT_BUNDLE_CHANGED"),
        }
