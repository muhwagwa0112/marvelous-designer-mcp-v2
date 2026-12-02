"""Parent-journaled, same-lifecycle project recovery with full semantic readback.

No default full-scene source is installed. A native save or reopen receipt is
only an input to this adapter; neither establishes preservation by itself.
"""

import math
from abc import ABC, abstractmethod
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from .atomic import sha256_file
from .fabric_checkpoint import FabricCatalogCheckpoint, checked_catalog, returned
from .garment_execution_scope import (
    OWNED_PRESERVATION,
    REQUIRED_OWNED_STATES,
    preservation_state_diagnostics,
    require_runtime_execution_scope,
)
from .reimport_preservation import PreservationUnavailable, semantic_rebind
from .scene.snapshots import ObservedSnapshot
from .shared.codec import canonical_bytes, digest, loads

SOURCE_CONTRACT = "owned_project_roundtrip_source_v1"
STATE_CONTRACT = "owned_project_semantic_state_v1"


class OwnedProjectRestoreUnknown(PreservationUnavailable):
    native_outcome_unknown = True


class OwnedProjectStateSource(ABC):
    """Installed native collector, not a wire callback or preservation flag.

    qualification is an ObservedSnapshot(source=session), containing independent
    feature_evidence for every required facet and a locked restoration_profile.
    Native calls in observe/rebind must use context.stages. Bounds cover all SDK
    guards, sidecars and mandatory post-readbacks, not just operation counts.
    No implementation is supplied for presently unobservable full-scene facets.
    """

    @abstractmethod
    def observe(self, context):
        raise NotImplementedError

    @abstractmethod
    def rebind(self, context, before, after):
        """Return fresh ObservedSnapshot with native target/rest binding evidence.

        No deterministic index/name-only fallback. Old target guards and rest
        correspondences must have been invalidated before installing new ones.
        """
        raise NotImplementedError


def _tables(database):
    with database.transaction() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS owned_project_checkpoints(
            job_id TEXT NOT NULL, checkpoint_id TEXT NOT NULL, grant_sha256 TEXT NOT NULL,
            state TEXT NOT NULL, payload_json BLOB NOT NULL,
            PRIMARY KEY(job_id,checkpoint_id))""")
        db.execute("""CREATE TABLE IF NOT EXISTS owned_project_restores(
            attempt_id TEXT PRIMARY KEY, job_id TEXT NOT NULL, checkpoint_id TEXT NOT NULL,
            state TEXT NOT NULL, payload_json BLOB NOT NULL, result_json BLOB)""")


def _settled(result):
    return (
        type(result) is dict
        and result.get("transport_state") == "responded"
        and result.get("api_outcome") == "success"
        and result.get("postcondition_state") == "passed"
        and result.get("effect_state") == "applied"
        and result.get("request_id")
    )


def _receipts(value):
    return type(value) is list and bool(value) and all(type(row) is dict and row for row in value)


def _accept_path(context, result, expected, key):
    """Journal the fresh path read as well as the correlated same-call evidence."""
    from .broker.documents import is_unsaved_path, normalize_path
    from .shared.codec import NativeCodec

    decoded = NativeCodec().decode(result["result"])
    path = decoded.get("postcondition", {}).get("active_path") if type(decoded) is dict else None
    if (
        type(path) is not str
        or is_unsaved_path(path)
        or normalize_path(path) != normalize_path(str(expected))
    ):
        raise OwnedProjectRestoreUnknown("OWNED_PROJECT_CORRELATED_PATH_UNVERIFIED")
    current = returned(context.stages.call(key, context.session.operation("scene_info")))
    if (
        type(current) is not dict
        or type(current.get("project_path")) is not str
        or normalize_path(current["project_path"]) != normalize_path(path)
    ):
        raise OwnedProjectRestoreUnknown("OWNED_PROJECT_CURRENT_PATH_CHANGED")
    context.session._active_path, context.session._path_observed = path, True
    return path


def _grant(session):
    from .workorder.native_garment_policy import _validated_session_grant

    grant = _validated_session_grant(session)
    if type(grant) is not dict or type(grant.get("owned_project")) is not dict:
        raise PreservationUnavailable("OWNED_PROJECT_SIGNED_LIFECYCLE_UNAVAILABLE")
    return grant


def require_settled_owned_project_history(database, job_id):
    """An interrupted save/readback or reopen can only be observed, never replayed."""
    with database.connection() as db:
        pending = db.execute(
            "SELECT state FROM owned_project_restores WHERE job_id=? AND state!='verified'",
            (job_id,),
        ).fetchone()
        capture_pending = db.execute(
            "SELECT state FROM owned_project_checkpoints WHERE job_id=? AND state!='captured'",
            (job_id,),
        ).fetchone()
    if pending is not None or capture_pending is not None:
        raise OwnedProjectRestoreUnknown("OWNED_PROJECT_PRIOR_RESTORE_OBSERVE_ONLY")


def owned_restore_preflight(session):
    grant = _grant(session)
    owned = grant["owned_project"]["observation"]
    if owned["instance"] != session.instance.to_dict() or session.__dict__.get(
        "_native_garment_admission"
    ) != (digest(grant), session.document_id, session.document_generation):
        raise PreservationUnavailable("OWNED_PROJECT_LIFECYCLE_ADMISSION_LOST")
    binding = session.bridge.bindings.get("api.import_api.ImportZprjW", {})
    if (
        "api.import_api.ImportZprjW" not in grant["capability_ids"]
        or "workflow.scene_info" not in grant["capability_ids"]
        or binding.get("module") != "import_api"
        or binding.get("function") != "ImportZprjW"
        or "destructive" not in binding.get("effects", [])
        or "external" in binding.get("effects", [])
    ):
        raise PreservationUnavailable("OWNED_PROJECT_REOPEN_CONTRACT_UNAVAILABLE")
    runtime = session._runtime_snapshot or {}
    from .adapters.project import ZPRJ_FIELDS

    options = [
        row for row in runtime.get("option_types", []) if row.get("name") == "ImportZPRJOption"
    ]
    if (
        binding.get("postcondition_adapter") != "project_path_matches"
        or "project_path_matches"
        not in runtime.get("native_call_budget_bounded_postcondition_adapters", [])
        or len(options) != 1
        or options[0].get("error")
        or any(
            not any(
                field.get("name") == name
                and field.get("runtime_type") == kind
                and field.get("default_observed") is True
                and not field.get("error")
                for field in options[0].get("fields", [])
            )
            for name, kind in ZPRJ_FIELDS.items()
        )
    ):
        raise PreservationUnavailable(
            "OWNED_PROJECT_REOPEN_MANDATORY_READBACK_CONTRACT_UNAVAILABLE"
        )
    return grant


def admit_owned_restore_operation(session, operation, binding, grant):
    """Consume one durable pending intent, before NativeSession can publish it."""
    if type(grant.get("owned_project")) is not dict:
        return False
    from .adapters.project import compile_open_project

    if operation.get("capability_id") != "api.import_api.ImportZprjW":
        return False
    owned_restore_preflight(session)
    _tables(session.bridge.database)
    with session.bridge.database.transaction() as db:
        rows = db.execute(
            "SELECT * FROM owned_project_restores WHERE job_id=? AND state='prepared'",
            (grant["job_id"],),
        ).fetchall()
        if len(rows) != 1:
            raise PreservationUnavailable("OWNED_PROJECT_RESTORE_INTENT_REQUIRED")
        row = rows[0]
        payload = loads(bytes(row["payload_json"]))
        path = Path(payload["path"])
        captured = db.execute(
            'SELECT * FROM owned_project_checkpoints WHERE job_id=? AND checkpoint_id=? '
            "AND state='captured'",
            (grant["job_id"], row["checkpoint_id"]),
        ).fetchone()
        saved = loads(bytes(captured["payload_json"])) if captured is not None else {}
        project_root = Path(grant["owned_project"]["observation"]["project_root"]).resolve()
        if (
            payload["grant_sha256"] != digest(grant)
            or captured is None
            or captured["grant_sha256"] != digest(grant)
            or saved.get("path") != payload["path"]
            or saved.get("project_sha256") != payload["project_sha256"]
            or path.suffix.lower() != ".zprj"
            or not path.resolve().is_relative_to(project_root)
            or payload["prior_document"]
            != {"document_id": session.document_id, "generation": session.document_generation}
            or payload["lifecycle_id"] != grant["owned_project"]["observation"]["lifecycle_id"]
            or canonical_bytes(operation) != canonical_bytes(compile_open_project(str(path)))
            or sha256_file(path) != payload["project_sha256"]
        ):
            raise PreservationUnavailable("OWNED_PROJECT_RESTORE_INTENT_CHANGED")
        changed = db.execute(
            "UPDATE owned_project_restores SET state='admitted' WHERE attempt_id=? AND "
            "state='prepared'",
            (row["attempt_id"],),
        )
        if changed.rowcount != 1:
            raise PreservationUnavailable("OWNED_PROJECT_RESTORE_ALREADY_ADMITTED")
    return True


def validated_owned_restore_transition(session, initial_observation_sha256):
    """No SDK/replay: accept only a verified journal transition of this signed grant."""
    grant = _grant(session)
    if grant["owned_project"][
        "observation_sha256"
    ] != initial_observation_sha256 or session.__dict__.get("_native_garment_admission") != (
        digest(grant),
        session.document_id,
        session.document_generation,
    ):
        raise PreservationUnavailable("OWNED_PROJECT_VERIFIED_TRANSITION_UNAVAILABLE")
    _tables(session.bridge.database)
    with session.bridge.database.connection() as db:
        rows = db.execute(
            "SELECT * FROM owned_project_restores WHERE job_id=? AND state='verified' "
            'ORDER BY rowid DESC',
            (grant["job_id"],),
        ).fetchall()
    for row in rows:
        value = loads(bytes(row["result_json"]))
        if value["current_document"] == {
            "document_id": session.document_id,
            "generation": session.document_generation,
        } and value["grant_sha256"] == digest(grant):
            return value
    raise PreservationUnavailable("OWNED_PROJECT_VERIFIED_TRANSITION_UNAVAILABLE")


def validated_owned_restore_readback(session, attempt_id):
    """Pending read-only view, never authority for another native mutation.

    Installed collectors can relate their fresh generation to the exact admitted
    reopen while the original mutation admission is intentionally still frozen.
    """
    grant = _grant(session)
    with session.bridge.database.connection() as db:
        row = db.execute(
            'SELECT * FROM owned_project_restores WHERE attempt_id=? AND job_id=? AND '
            "state='admitted'",
            (attempt_id, grant["job_id"]),
        ).fetchone()
    if row is None or row["result_json"] is None:
        raise OwnedProjectRestoreUnknown("OWNED_PROJECT_PENDING_READBACK_UNAVAILABLE")
    intent, observed = loads(bytes(row["payload_json"])), loads(bytes(row["result_json"]))
    current = {"document_id": session.document_id, "generation": session.document_generation}
    if (
        intent["grant_sha256"] != digest(grant)
        or intent["lifecycle_id"] != grant["owned_project"]["observation"]["lifecycle_id"]
        or observed["current_document"] != current
        or current["document_id"] != intent["prior_document"]["document_id"]
        or current["generation"] != intent["prior_document"]["generation"] + 1
        or not _settled(observed["reopen_receipt"])
        or session.__dict__.get("_native_garment_admission")
        != (
            digest(grant),
            intent["prior_document"]["document_id"],
            intent["prior_document"]["generation"],
        )
    ):
        raise OwnedProjectRestoreUnknown("OWNED_PROJECT_PENDING_READBACK_SCOPE_CHANGED")
    return {
        "lifecycle_id": intent["lifecycle_id"],
        "current_document": current,
        "reopen_request_id": observed["reopen_receipt"]["request_id"],
    }


def _internal_rebind(sources, observed, panels):
    """Child indices are local to a source-bound semantic panel, not global IDs."""
    result = {}
    if len({row.get("semantic_id") for row in sources}) != len(sources) or len(
        {row.get("semantic_id") for row in observed}
    ) != len(observed):
        raise PreservationUnavailable("OWNED_PROJECT_INTERNAL_IDENTITY_AMBIGUOUS")
    for rows in (sources, observed):
        if any(row.get("panel_id") not in panels for row in rows):
            raise PreservationUnavailable("OWNED_PROJECT_INTERNAL_PARENT_UNOBSERVED")
    for panel_id, native_index in panels.items():
        prior = [row for row in sources if row["panel_id"] == panel_id]
        current = [row for row in observed if row["panel_id"] == panel_id]
        if {row["semantic_id"] for row in prior} != {row["semantic_id"] for row in current}:
            raise PreservationUnavailable("OWNED_PROJECT_INTERNAL_PARENT_CHANGED")
        for semantic_id, child_index in semantic_rebind(prior, current).items():
            result[semantic_id] = {"pattern_index": native_index, "internal_index": child_index}
    return result


def _projection(snapshot, session, *, binding):
    if not isinstance(snapshot, ObservedSnapshot) or snapshot.source is not session:
        raise PreservationUnavailable("OWNED_PROJECT_NATIVE_STATE_SOURCE_REQUIRED")
    value = loads(canonical_bytes(snapshot.value))
    if (
        value.get("contract") != STATE_CONTRACT
        or value.get("instance") != session.instance.to_dict()
        or value.get("document")
        != {"document_id": session.document_id, "generation": session.document_generation}
        or value.get("lifecycle_id") != binding["observation"]["lifecycle_id"]
        or not _receipts(value.get("source_receipts"))
    ):
        raise PreservationUnavailable("OWNED_PROJECT_NATIVE_STATE_SCOPE_CHANGED")
    diagnostics = preservation_state_diagnostics(
        value.get("states"), required=REQUIRED_OWNED_STATES
    )
    if diagnostics:
        raise PreservationUnavailable(diagnostics[0]["reason_code"], diagnostics=diagnostics)
    for name in REQUIRED_OWNED_STATES:
        if value["states"][name]["state"] == "present" and "value" not in value["states"][name]:
            raise PreservationUnavailable("OWNED_PROJECT_SEMANTIC_VALUE_UNOBSERVED:" + name)
    for name in ("panels", "fabrics"):
        rows = value.get(name)
        if type(rows) is not list:
            raise PreservationUnavailable("OWNED_PROJECT_SEMANTIC_MEMBERSHIP_UNOBSERVED:" + name)
        # This validates uniqueness and observed geometry/source signature before
        # save; indices remain locators only, and must be rebound after reopen.
        semantic_rebind(rows, rows)
    if type(value.get("internals")) is not list:
        raise PreservationUnavailable("OWNED_PROJECT_SEMANTIC_MEMBERSHIP_UNOBSERVED:internals")
    _internal_rebind(
        value["internals"], value["internals"], semantic_rebind(value["panels"], value["panels"])
    )
    catalog = value.get("fabric_catalog")
    if type(catalog) is not list or any(type(row) is not dict for row in catalog):
        raise PreservationUnavailable("OWNED_PROJECT_GLOBAL_FABRIC_CATALOG_UNOBSERVED")
    checked_catalog(catalog)
    if {(row["name"], row["index"]) for row in catalog} != {
        (row["name"], row["native_index"]) for row in value["fabrics"]
    }:
        raise PreservationUnavailable("OWNED_PROJECT_GLOBAL_FABRIC_CATALOG_INCOMPLETE")
    if bool(value["panels"]) != (value["states"]["current_3d"]["state"] == "present"):
        raise PreservationUnavailable("OWNED_PROJECT_CURRENT_3D_MEMBERSHIP_UNOBSERVED")
    return value


def compare_roundtrip(before, after, profile):
    """Semantic values are exact; actual 3D positions use the frozen mm tolerance."""
    tolerance = profile.get("position_tolerance_mm")
    if type(tolerance) not in (int, float) or not math.isfinite(tolerance) or tolerance < 0:
        raise PreservationUnavailable("OWNED_PROJECT_RESTORE_TOLERANCE_UNQUALIFIED")
    if (
        set(before["states"]) != set(after["states"])
        or not before["states"].keys() >= REQUIRED_OWNED_STATES
    ):
        raise PreservationUnavailable("OWNED_PROJECT_RESTORE_SCOPE_CHANGED")
    for name in before["states"]:
        a, b = before["states"][name], after["states"][name]
        if a["state"] != b["state"]:
            raise PreservationUnavailable("OWNED_PROJECT_RESTORE_STATE_CHANGED:" + name)
        if a["state"] != "present":
            if canonical_bytes(a.get("product_contract")) != canonical_bytes(
                b.get("product_contract")
            ):
                raise PreservationUnavailable(
                    "OWNED_PROJECT_RESTORE_PRODUCT_CONTRACT_CHANGED:" + name
                )
            continue
        if name != "current_3d":
            if canonical_bytes(a["value"]) != canonical_bytes(b["value"]):
                raise PreservationUnavailable("OWNED_PROJECT_RESTORE_VALUE_CHANGED:" + name)
            continue
        a, b = a["value"], b["value"]
        if (
            a.get("unit") != "mm"
            or b.get("unit") != "mm"
            or a.get("axes") != b.get("axes")
            or not a.get("axes")
            or type(a.get("panels")) is not dict
            or type(b.get("panels")) is not dict
            or set(a["panels"]) != {row["semantic_id"] for row in before["panels"]}
            or set(b["panels"]) != {row["semantic_id"] for row in after["panels"]}
        ):
            raise PreservationUnavailable("OWNED_PROJECT_CURRENT_3D_IDENTITY_UNVERIFIED")
        for panel_id, mesh in a["panels"].items():
            current = b["panels"][panel_id]
            order, current_order = (
                mesh.get("source_vertex_order_evidence"),
                current.get("source_vertex_order_evidence"),
            )
            # Fresh readbacks have fresh receipts. Compare the independently
            # qualified semantic order binding, never receipt IDs or UV order.
            if (
                type(order) is not dict
                or type(current_order) is not dict
                or order.get("contract") != "owned_project_vertex_order_v1"
                or current_order.get("contract") != order["contract"]
                or type(order.get("semantic_sha256")) is not str
                or len(order["semantic_sha256"]) != 64
                or current_order.get("semantic_sha256") != order["semantic_sha256"]
                or not _receipts(order.get("source_receipts"))
                or not _receipts(current_order.get("source_receipts"))
                or canonical_bytes(mesh.get("faces")) != canonical_bytes(current.get("faces"))
                or len(mesh.get("vertices_mm", [])) != len(current.get("vertices_mm", []))
                or not mesh.get("vertices_mm")
            ):
                raise PreservationUnavailable("OWNED_PROJECT_CURRENT_3D_CORRESPONDENCE_UNVERIFIED")
            for first, second in zip(mesh["vertices_mm"], current["vertices_mm"], strict=False):
                if (
                    type(first) is not list
                    or type(second) is not list
                    or len(first) != 3
                    or len(second) != 3
                    or any(
                        type(v) not in (int, float) or not math.isfinite(v) for v in first + second
                    )
                    or math.dist(first, second) > tolerance
                ):
                    raise PreservationUnavailable("OWNED_PROJECT_CURRENT_3D_ROUNDTRIP_MISMATCH")
    mappings = {}
    for name in ("panels", "fabrics"):
        if {row["semantic_id"] for row in before[name]} != {
            row["semantic_id"] for row in after[name]
        }:
            raise PreservationUnavailable("OWNED_PROJECT_MEMBERSHIP_CHANGED:" + name)
        mappings[name] = semantic_rebind(before[name], after[name])
    mappings["internals"] = _internal_rebind(
        before["internals"], after["internals"], mappings["panels"]
    )
    return mappings


class OwnedProjectCheckpointAdapter:
    @staticmethod
    def preflight_parent(session, plan, job_context):
        binding = require_runtime_execution_scope(plan, job_context, session)
        if binding is None:
            raise PreservationUnavailable("OWNED_PROJECT_EXPLICIT_SCOPE_REQUIRED")
        grant = owned_restore_preflight(session)
        if canonical_bytes(grant["owned_project"]) != canonical_bytes(binding):
            raise PreservationUnavailable("OWNED_PROJECT_APPROVED_LIFECYCLE_CHANGED")
        owned_roots = {str(Path(root).resolve()) for root in binding["observation"]["output_roots"]}
        if any(
            str(Path(root).resolve()) not in owned_roots for root in session.bridge.output_roots
        ):
            raise PreservationUnavailable("OWNED_PROJECT_OUTPUT_SCOPE_CHANGED")
        source = getattr(job_context, "owned_project_state_source", None)
        if source is None:
            source = session.bridge.observation_adapters.get("owned_project_restore_v1")
        if (
            not isinstance(source, OwnedProjectStateSource)
            or getattr(source, "session", None) is not session
        ):
            raise PreservationUnavailable("OWNED_PROJECT_FULL_SEMANTIC_SOURCE_UNAVAILABLE")
        qualification = getattr(source, "qualification", None)
        if not isinstance(qualification, ObservedSnapshot) or qualification.source is not session:
            raise PreservationUnavailable("OWNED_PROJECT_ROUNDTRIP_QUALIFICATION_REQUIRED")
        q = qualification.value
        from .contracts import runtime_fingerprint

        if (
            q.get("contract") != SOURCE_CONTRACT
            or q.get("execution_scope_sha256") != binding["observation_sha256"]
            or q.get("runtime_fingerprint") != runtime_fingerprint(session._runtime_snapshot)
            or q.get("instance") != session.instance.to_dict()
            or type(q.get("feature_evidence")) is not dict
            or any(
                not q["feature_evidence"].get(name, {}).get("evidence_id")
                or not _receipts(q["feature_evidence"].get(name, {}).get("validation_receipts"))
                for name in REQUIRED_OWNED_STATES
            )
            or type(q.get("capture_native_call_bound")) is not int
            or q["capture_native_call_bound"] < 1
            or type(q.get("restore_native_call_bound")) is not int
            or q["restore_native_call_bound"] < 1
        ):
            raise PreservationUnavailable("OWNED_PROJECT_INDEPENDENT_FEATURE_SOURCE_REQUIRED")
        tolerance = q.get("restoration_profile", {}).get("position_tolerance_mm")
        if type(tolerance) not in (int, float) or not math.isfinite(tolerance) or tolerance < 0:
            raise PreservationUnavailable("OWNED_PROJECT_RESTORE_TOLERANCE_UNQUALIFIED")
        FabricCatalogCheckpoint(session).require_bindings()
        return source, binding, deepcopy(q)

    def __init__(self, context, plan, job_context):
        context.require(context.session)
        self.context, self.session, self.plan = context, context.session, plan
        self.source, self.binding, self.qualification = self.preflight_parent(
            self.session, plan, job_context
        )
        self.job_context = job_context
        self.grant = _grant(self.session)
        self.job_id, self.database = self.grant["job_id"], self.session.bridge.database
        self._qualification_sha = digest(self.qualification)
        self._last_receipt = None
        _tables(self.database)

    def _require(self, remaining, phase):
        from .native_runtime import NativeJobBudget

        self.context.require(self.session)
        installed = getattr(self.job_context, "owned_project_state_source", None)
        if installed is None:
            installed = self.session.bridge.observation_adapters.get("owned_project_restore_v1")
        if (
            installed is not self.source
            or digest(self.source.qualification.value) != self._qualification_sha
        ):
            raise PreservationUnavailable("OWNED_PROJECT_SOURCE_CHANGED")
        active = NativeJobBudget.require_active(
            self.session, job_id=self.job_id, limit=self.plan.spec.budget.native_calls
        )
        if type(remaining) is not int or remaining != active.remaining:
            raise PreservationUnavailable("OWNED_PROJECT_NATIVE_BUDGET_REMAINING_CHANGED")
        if active.remaining < self.qualification[phase + "_native_call_bound"]:
            raise PreservationUnavailable("OWNED_PROJECT_MANDATORY_READBACK_BUDGET_UNAVAILABLE")
        owned_restore_preflight(self.session)
        require_settled_owned_project_history(self.database, self.job_id)

    def capture_checkpoint(self, *, native_call_budget):
        self._require(native_call_budget, "capture")
        point_id = str(uuid4())
        before = _projection(self.source.observe(self.context), self.session, binding=self.binding)
        path = (
            Path(self.binding["observation"]["project_root"]) / "checkpoints" / (point_id + ".zprj")
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "path": str(path),
            "before": before,
            "qualification_sha256": self._qualification_sha,
            "execution_scope_sha256": self.binding["observation_sha256"],
        }
        with self.database.transaction() as db:
            db.execute(
                "INSERT INTO owned_project_checkpoints VALUES(?,?,?,'capturing',?)",
                (self.job_id, point_id, digest(self.grant), canonical_bytes(payload)),
            )
        # A port supplies the legacy fabric collector's key prefix, while every
        # read/export is still a separate immutable parent stage.
        try:
            fabrics = FabricCatalogCheckpoint(self.session).capture(
                {"fabrics": before["fabric_catalog"]},
                point_id,
                stages=SimpleNamespace(execution_id=point_id, call=self.context.stages.call),
            )
            result = self.context.stages.call(
                ("owned_checkpoint", point_id),
                self.session.operation("checkpoint", {"path": str(path)}),
            )
            if not _settled(result) or not path.is_file() or path.stat().st_size <= 0:
                raise OwnedProjectRestoreUnknown("OWNED_PROJECT_CHECKPOINT_UNCONFIRMED")
            accepted = _accept_path(self.context, result, path, ("owned_checkpoint_path", point_id))
            self.session.record_document_transition("save_as", observed_path=accepted)
            from .workorder.native_garment_policy import accept_native_garment_checkpoint

            accept_native_garment_checkpoint(
                self.session,
                {
                    "document_id": before["document"]["document_id"],
                    "document_observation": {
                        "document_generation": before["document"]["generation"]
                    },
                },
                result,
            )
            after = _projection(
                self.source.observe(self.context), self.session, binding=self.binding
            )
            compare_roundtrip(before, after, self.qualification["restoration_profile"])
            payload.update(
                project_sha256=sha256_file(path),
                fabric_catalog=fabrics,
                save_receipt=result,
                capture_readback=after,
            )
            with self.database.transaction() as db:
                db.execute(
                    "UPDATE owned_project_checkpoints SET state='captured',payload_json=? "
                    'WHERE job_id=? AND checkpoint_id=?',
                    (canonical_bytes(payload), self.job_id, point_id),
                )
        except BaseException as error:
            with self.database.transaction() as db:
                db.execute(
                    "UPDATE owned_project_checkpoints SET state='unknown' WHERE job_id=? AND"
                    ' checkpoint_id=?',
                    (self.job_id, point_id),
                )
            if isinstance(error, Exception):
                raise OwnedProjectRestoreUnknown(
                    "OWNED_PROJECT_CAPTURE_OBSERVE_ONLY:" + str(error)
                ) from error
            raise
        return {
            "valid": True,
            "checkpoint_id": point_id,
            "path": str(path),
            "sha256": payload["project_sha256"],
            "reopen_verified": False,
            "preservation_scope": OWNED_PRESERVATION,
            "effect_state": "applied",
        }

    def restore_checkpoint(self, point, *, native_call_budget):
        self._require(native_call_budget, "restore")
        with self.database.connection() as db:
            row = db.execute(
                "SELECT * FROM owned_project_checkpoints WHERE job_id=? AND checkpoint_id=?",
                (self.job_id, point.get("checkpoint_id")),
            ).fetchone()
        if row is None or row["state"] != "captured" or row["grant_sha256"] != digest(self.grant):
            raise PreservationUnavailable("OWNED_PROJECT_CHECKPOINT_NOT_CAPTURED")
        saved = loads(bytes(row["payload_json"]))
        path = Path(saved["path"])
        if (
            point.get("sha256") != saved["project_sha256"]
            or sha256_file(path) != saved["project_sha256"]
        ):
            raise PreservationUnavailable("OWNED_PROJECT_CHECKPOINT_FILE_CHANGED")
        FabricCatalogCheckpoint(self.session).validate(saved["fabric_catalog"])
        attempt_id = str(uuid4())
        intent = {
            "grant_sha256": digest(self.grant),
            "lifecycle_id": self.binding["observation"]["lifecycle_id"],
            "path": str(path),
            "project_sha256": saved["project_sha256"],
            "prior_document": {
                "document_id": self.session.document_id,
                "generation": self.session.document_generation,
            },
        }
        with self.database.transaction() as db:
            db.execute(
                "INSERT INTO owned_project_restores VALUES(?,?,?,'prepared',?,NULL)",
                (attempt_id, self.job_id, point["checkpoint_id"], canonical_bytes(intent)),
            )
        from .adapters.project import compile_open_project

        try:
            result = self.context.stages.call(
                ("owned_restore", attempt_id),
                compile_open_project(str(path)),
                observed_preconditions=(
                    "project_load_semantics_explicit",
                    "checkpoint_valid",
                    "import_zprj_codec_registered",
                ),
            )
            if not _settled(result):
                raise OwnedProjectRestoreUnknown("OWNED_PROJECT_REOPEN_UNCONFIRMED")
            accepted = _accept_path(self.context, result, path, ("owned_restore_path", attempt_id))
            self.session.record_document_transition("reopen_confirmed", observed_path=accepted)
            # Read-only source acquisition can follow this authenticated reopen;
            # mutation admission remains the OLD generation until full commit.
            # The durable admitted row is the authority for this pending view.
            self.context.identity = (
                digest(self.session.instance.to_dict()),
                self.session.document_id,
            )
            # Do not reuse old native indices, target guards or rest samples.
            self.context.indices.clear()
            self.context.bindings.clear()
            self.context.references.clear()
            self.context.references["owned_project_restore_pending"] = {
                "attempt_id": attempt_id,
                "lifecycle_id": intent["lifecycle_id"],
                "reopen_request_id": result["request_id"],
            }
            with self.database.transaction() as db:
                updated = db.execute(
                    'UPDATE owned_project_restores SET result_json=? WHERE attempt_id=? AND '
                    "state='admitted'",
                    (
                        canonical_bytes(
                            {
                                "reopen_receipt": result,
                                "current_document": {
                                    "document_id": self.session.document_id,
                                    "generation": self.session.document_generation,
                                },
                            }
                        ),
                        attempt_id,
                    ),
                )
                if updated.rowcount != 1:
                    raise OwnedProjectRestoreUnknown("OWNED_PROJECT_RESTORE_ADMISSION_UNCONFIRMED")
            after = _projection(
                self.source.observe(self.context), self.session, binding=self.binding
            )
            mappings = compare_roundtrip(
                saved["before"], after, self.qualification["restoration_profile"]
            )
            rebound = self.source.rebind(self.context, deepcopy(saved["before"]), deepcopy(after))
            if (
                not isinstance(rebound, ObservedSnapshot)
                or rebound.source is not self.session
                or rebound.value.get("contract") != "owned_project_native_rebind_v1"
                or rebound.value.get("document") != after["document"]
                or rebound.value.get("semantic_mappings") != mappings
                or not _receipts(rebound.value.get("target_guard_receipts"))
                or (
                    after["panels"]
                    and not _receipts(rebound.value.get("rest_correspondence_receipts"))
                )
                or (
                    not after["panels"]
                    and not _receipts(rebound.value.get("empty_mesh_inventory_receipts"))
                )
            ):
                raise OwnedProjectRestoreUnknown("OWNED_PROJECT_NATIVE_REBIND_UNVERIFIED")
            from .geometry.binding import PatternBinding

            if self.context.indices != mappings["panels"]:
                raise OwnedProjectRestoreUnknown("OWNED_PROJECT_NATIVE_INDICES_NOT_INSTALLED")
            for panel_id, index in mappings["panels"].items():
                native = self.context.bindings.get(panel_id)
                if (
                    type(native) is not PatternBinding
                    or native.pattern_index != index
                    or native.instance_key != self.context.identity[0]
                    or native.document_id != self.session.document_id
                    or native.topology_epoch != self.session.topology_epoch
                    or not native.observation_id
                    or native.ref != self.context.references.get(panel_id)
                ):
                    raise OwnedProjectRestoreUnknown("OWNED_PROJECT_NATIVE_GUARDS_NOT_INSTALLED")
            transition = {
                "lifecycle_id": intent["lifecycle_id"],
                "grant_sha256": digest(self.grant),
                "initial_observation_sha256": self.binding["observation_sha256"],
                "current_document": after["document"],
                "restore_attempt_id": attempt_id,
                "readback_sha256": digest(after),
                "rebind_sha256": digest(rebound.value),
            }
            with self.database.transaction() as db:
                updated = db.execute(
                    "UPDATE owned_project_restores SET state='verified',result_json=? WHERE "
                    "attempt_id=? AND state='admitted'",
                    (canonical_bytes(transition), attempt_id),
                )
                if updated.rowcount != 1:
                    raise OwnedProjectRestoreUnknown("OWNED_PROJECT_RESTORE_ADMISSION_UNCONFIRMED")
            self.session._native_garment_admission = (
                digest(self.grant),
                self.session.document_id,
                self.session.document_generation,
            )
            self.context.identity = (
                digest(self.session.instance.to_dict()),
                self.session.document_id,
            )
            self.context.references.pop("owned_project_restore_pending", None)
            self._last_receipt = {
                "preservation_scope": OWNED_PRESERVATION,
                "execution_scope_sha256": self.binding["observation_sha256"],
                "states": after["states"],
                "capture_receipts": saved["before"]["source_receipts"],
                "roundtrip_receipts": [result, *after["source_receipts"], rebound.value],
                "semantic_mappings": mappings,
            }
            return {
                **result,
                **deepcopy(self._last_receipt),
                "valid": True,
                "reopen_verified": True,
            }
        except BaseException as error:
            with self.database.transaction() as db:
                db.execute(
                    "UPDATE owned_project_restores SET state='unknown' WHERE attempt_id=? "
                    "AND state!='verified'",
                    (attempt_id,),
                )
            if isinstance(error, Exception):
                raise OwnedProjectRestoreUnknown(
                    "OWNED_PROJECT_RESTORE_OBSERVE_ONLY:" + str(error)
                ) from error
            raise

    def preservation_receipt(self):
        if self._last_receipt is None:
            raise PreservationUnavailable("OWNED_PROJECT_ROUNDTRIP_NOT_OBSERVED")
        return deepcopy(self._last_receipt)

    def bind_runtime(self, runtime):
        from .garment_repair import AdaptiveRuntime

        if (
            type(runtime) is not AdaptiveRuntime
            or getattr(runtime.source, "context", None) is not self.context
        ):
            raise PreservationUnavailable("OWNED_PROJECT_ADAPTIVE_PARENT_CHANGED")
        return replace(
            runtime,
            capture_checkpoint=self.capture_checkpoint,
            restore_checkpoint=self.restore_checkpoint,
        )

    def phase_handler(self, job_context, plan, context):
        """Preserve means an actual checkpoint roundtrip, never save-only success."""
        from .native_runtime import NativeJobBudget

        if (
            job_context is not self.job_context
            or context is not self.context
            or plan.plan_sha256 != self.plan.plan_sha256
        ):
            raise PreservationUnavailable("OWNED_PROJECT_PARENT_PHASE_CHANGED")
        budget = NativeJobBudget.require_active(
            self.session, job_id=self.job_id, limit=plan.spec.budget.native_calls
        )
        checkpoint = self.capture_checkpoint(native_call_budget=budget.remaining)
        result = self.restore_checkpoint(checkpoint, native_call_budget=budget.remaining)
        return {**result, "status": "completed", "postcondition_state": "passed"}
