"""Ordinary authoring admission at the native boundary. Stdlib only.

The signed request is a reference to broker authority, never authority by itself.
Fixture grants and their policy are deliberately outside this schema.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import time
from pathlib import Path

from .authoring_refs import (
    operation_units,
    require_runtime_refs,
    resolve_operation,
    validate_plan_refs,
)
from .codec import digest, loads
from .pattern_exchange import is_scene_replacing_pattern_api

CONTEXT_FIELDS = frozenset(
    {
        "parent_job_id",
        "attempt_id",
        "stage_id",
        "intent_id",
        "compiled_plan_sha256",
        "document_id",
        "document_epoch",
        "owner_generation",
        "grant_id",
        "grant_sha256",
        "slice_start",
        "confirmed_prefix_sha256",
    }
)
GRANT_FIELDS = frozenset(
    {
        "policy_type",
        "policy_id",
        "grant_id",
        "intent_id",
        "plan_sha256",
        "risk",
        "instance",
        "document_id",
        "document_epoch",
        "owner_generation",
        "allowed_operations",
        "allowed_output_roots",
        "expires_at",
        "runtime_root",
        "mutation",
    }
)
READ_WORKFLOWS = frozenset(
    {
        "ping",
        "scene_info",
        "runtime_manifest",
        "authoring_context",
        "list_patterns",
        "list_fabrics",
        "arrangement_context",
        "list_graphic_styles",
        "pattern_bounds_3d",
        "qt_snapshot",
        "qt_animation_state",
        "qt_action_state",
        "qt_object_meta",
        "observe_pattern_binding",
        "observe_semantic_arrangement",
        "observe_material_inventory",
        "observe_export_options_readonly_v1",
        "observe_calibration_targets_v1",
    }
)


def read_only_operation(operation):
    """Conservative native check; the request's risk label is not an exemption."""
    if operation.get("kind") == "probe":
        return operation.get("workflow") == "runtime_manifest"
    if operation.get("kind") == "workflow":
        if operation.get("workflow") == "api_batch":
            calls = operation.get("kwargs", {}).get("calls")
            return (
                type(calls) is list
                and 0 < len(calls) <= 10000
                and all(
                    type(call) is dict and read_only_operation({**call, "kind": "api"})
                    for call in calls
                )
            )
        return operation.get("workflow") in READ_WORKFLOWS
    if operation.get("kind") != "api" or operation.get("module") not in {
        "pattern_api",
        "fabric_api",
        "utility_api",
        "export_api",
        "import_api",
    }:
        return False
    name = operation.get("function")
    if not isinstance(name, str) or not name.isidentifier() or name.startswith("_"):
        return False
    tokens = {
        word.lower() for word in re.findall(r"[A-Z]+(?=[A-Z][a-z]|\b)|[A-Z]?[a-z]+|\d+", name)
    }
    if tokens.intersection(
        {
            "delete",
            "remove",
            "clear",
            "reset",
            "rest",
            "connect",
            "publish",
            "upload",
            "download",
            "goz",
            "ai",
        }
    ):
        return False
    return name.startswith(("Get", "Is", "Has", "Find", "List", "Count", "Query")) or name in {
        "CleanFilePath",
        "ValidateCLOFile",
        "ValidateCLOFileW",
    }


def validate_legacy_request(request):
    """Versioned legacy envelope, including the negotiated ownership extension."""
    required = {
        "protocol_version",
        "request_id",
        "session_id",
        "created_at",
        "deadline_at",
        "operation",
        "risk",
        "signature",
    }
    optional = {"target_pid", "target_instance", "confirmation_token", "expected_scene_fingerprint"}
    extension = {"authoring_context_version", "authoring_context"}
    if (
        type(request) is not dict
        or not required <= set(request)
        or set(request) - required - optional - extension
    ):
        raise ValueError("LEGACY_REQUEST_SCHEMA_INVALID")
    if extension & set(request):
        if (
            not extension <= set(request)
            or type(request["authoring_context_version"]) is not int
            or request["authoring_context_version"] != 1
        ):
            raise ValueError("AUTHORING_CONTEXT_VERSION_REQUIRED")
        validate_context(request["authoring_context"])
    operation = request["operation"]
    if (
        type(operation) is not dict
        or not {"kind", "capability_id"} <= set(operation)
        or set(operation)
        - {"kind", "capability_id", "module", "function", "args", "kwargs", "workflow"}
        or operation["kind"] not in {"api", "workflow", "probe"}
        or request["risk"] not in {"read_only", "mutating", "destructive", "external"}
    ):
        raise ValueError("LEGACY_OPERATION_SCHEMA_INVALID")
    if request["risk"] == "read_only" and not read_only_operation(operation):
        raise ValueError("AUTHORING_RISK_UNDERSTATED")
    # Imports and JSON-to-CPX conversion replace the whole current scene.
    # Do not let an older caller's signed `mutating` label promote local-edit
    # policy into permission for a destructive replacement, including in a batch.
    calls = (
        operation.get("kwargs", {}).get("calls", [])
        if operation.get("workflow") == "api_batch"
        else [operation]
    )
    replaces_scene = type(calls) is list and any(
        type(call) is dict
        and is_scene_replacing_pattern_api(call.get("module"), call.get("function"))
        for call in calls
    )
    if replaces_scene and request["risk"] not in {"destructive", "external"}:
        raise ValueError("AUTHORING_RISK_UNDERSTATED")
    digest(request)
    return request


def authority_root():
    override = os.environ.get("MARVD_BROKER_ROOT")
    return (
        Path(override)
        if override
        else Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "MarvD" / "broker"
    )


def runtime_key(observation):
    generation = observation.get("plugin_generation")
    build = observation.get("scene", {}).get("version")
    if (
        type(observation.get("instance")) is not dict
        or not observation["instance"]
        or type(generation) is not str
        or not generation
        or type(build) is not str
        or not build
    ):
        raise ValueError("AUTHORING_RUNTIME_IDENTITY_UNAVAILABLE")
    return digest(
        {
            "instance": observation["instance"],
            "plugin_generation": generation,
            "build": build,
            "schema": "authoring_v1",
        }
    )


def validate_context(value):
    if type(value) is not dict or set(value) != CONTEXT_FIELDS:
        raise ValueError("AUTHORING_CONTEXT_SCHEMA_INVALID")
    for key in ("document_epoch", "owner_generation", "slice_start"):
        if type(value[key]) is not int or value[key] < (1 if key == "owner_generation" else 0):
            raise ValueError("AUTHORING_CONTEXT_INTEGER_INVALID")
    for key in CONTEXT_FIELDS - {"document_epoch", "owner_generation", "slice_start"}:
        if type(value[key]) is not str or not value[key]:
            raise ValueError("AUTHORING_CONTEXT_ID_INVALID")
    for key in ("compiled_plan_sha256", "grant_sha256", "confirmed_prefix_sha256"):
        if re.fullmatch(r"[0-9a-f]{64}", value[key]) is None:
            raise ValueError("AUTHORING_CONTEXT_HASH_INVALID")
    digest(value)
    return value


def validate_authoring_grant(grant, *, admission=None):
    if (
        type(grant) is not dict
        or set(grant) != GRANT_FIELDS
        or grant.get("policy_type") != "authoring_v1"
    ):
        raise ValueError("AUTHORING_GRANT_SCHEMA_INVALID")
    if grant["mutation"] is not True or grant["expires_at"] <= time.time():
        raise ValueError("AUTHORING_GRANT_EXPIRED")
    if admission is None:
        raise ValueError("AUTHORING_FULL_ADMISSION_REQUIRED")
    for key in ("instance", "document_id", "document_epoch", "owner_generation"):
        if grant[key] != admission[key]:
            raise ValueError("AUTHORING_SCOPE_CHANGED:" + key)
    if admission.get("grant_id") != grant["grant_id"] or admission.get("grant_sha256") != digest(
        grant
    ):
        raise ValueError("AUTHORING_GRANT_NOT_REGISTERED")
    if admission.get("revoked") is not False or admission.get("policy_id") != grant["policy_id"]:
        raise ValueError("AUTHORING_GRANT_REVOKED")
    return grant


def admit_native(request, *, instance, observation, root=None, runtime_root=None):
    """One CAS from a committed publishing dispatch to native entry; no replay path."""
    context = validate_context(request.get("authoring_context"))
    if request.get("authoring_context_version") != 1:
        raise ValueError("AUTHORING_CONTEXT_VERSION_REQUIRED")
    db = Path(root or authority_root()) / "jobs.sqlite3"
    connection = sqlite3.connect(str(db), timeout=2, isolation_level=None)
    connection.row_factory = sqlite3.Row
    calibration_claim = None
    try:
        connection.execute("BEGIN IMMEDIATE")
        session = connection.execute(
            "SELECT * FROM authoring_sessions WHERE grant_id=?", (context["grant_id"],)
        ).fetchone()
        owner = connection.execute(
            "SELECT * FROM authoring_owners WHERE instance_key=?", (digest(instance),)
        ).fetchone()
        row = connection.execute(
            "SELECT * FROM authoring_dispatches WHERE request_id=?", (request["request_id"],)
        ).fetchone()
        if not session or not owner or not row:
            raise ValueError("AUTHORING_AUTHORITY_MISSING")
        grant = json.loads(session["grant_json"])
        validate_authoring_grant(
            grant,
            admission={
                "instance": instance,
                "document_id": observation["document_id"],
                "document_epoch": observation["document_epoch"],
                "owner_generation": owner["generation"],
                "grant_id": session["grant_id"],
                "grant_sha256": context["grant_sha256"],
                "revoked": bool(session["revoked"]),
                "policy_id": session["policy_id"],
            },
        )
        if (
            runtime_root is not None
            and Path(grant["runtime_root"]).resolve() != Path(runtime_root).resolve()
        ):
            raise ValueError("AUTHORING_RUNTIME_ROOT_MISMATCH")
        if (
            owner["grant_id"] != context["grant_id"]
            or owner["state"] != "idle"
            or owner["active_request"] is not None
            or context["owner_generation"] != owner["generation"]
            or context["document_id"] != grant["document_id"]
            or context["document_epoch"] != grant["document_epoch"]
            or context["compiled_plan_sha256"] != grant["plan_sha256"]
            or context["intent_id"] != grant["intent_id"]
        ):
            raise ValueError("AUTHORING_OWNER_STALE")
        if (
            row["request_sha256"] != digest(request)
            or row["state"] not in {"publishing", "published"}
            or row["attempt_id"] != context["attempt_id"]
        ):
            raise ValueError("AUTHORING_DISPATCH_NOT_ADMITTED")
        attempt = connection.execute(
            "SELECT * FROM authoring_attempts WHERE id=?", (row["attempt_id"],)
        ).fetchone()
        parent = connection.execute(
            "SELECT * FROM jobs WHERE id=?", (context["parent_job_id"],)
        ).fetchone()
        if not attempt or not parent or parent["cancel_requested"] or parent["state"] != "running":
            raise ValueError("AUTHORING_PARENT_STOPPED")
        saved = json.loads(attempt["context_json"])
        if (
            attempt["parent_job_id"] != context["parent_job_id"]
            or saved["slice_start"] != context["slice_start"]
            or digest(saved["confirmed_prefix"]) != context["confirmed_prefix_sha256"]
        ):
            raise ValueError("AUTHORING_PREFIX_CHANGED")
        if saved["capability_key"] != runtime_key(observation):
            raise ValueError("AUTHORING_RUNTIME_CONTRACT_CHANGED")
        operation = request["operation"]
        parent_request = loads(parent["request_json"])
        plan = parent_request.get("plan")
        if (
            type(plan) is not dict
            or digest(plan) != grant["plan_sha256"]
            or digest(plan.get("operations")) != digest(grant["allowed_operations"])
        ):
            raise ValueError("AUTHORING_PARENT_PLAN_MISMATCH")
        validate_plan_refs(plan)
        require_runtime_refs(plan, observation)
        allowed = plan["operations"]
        # The broker journal owns dynamic carry and slice arguments. The immutable plan owns
        # the complete operation/call list and native risk; both must match.
        cursor = saved["slice_start"]
        approved = None
        for operation_index, candidate in enumerate(allowed):
            count = operation_units(candidate)
            if cursor < count:
                approved = resolve_operation(plan, operation_index, saved["confirmed_prefix"])
                break
            cursor -= count
        if approved is None or cursor != saved.get("local_start", cursor):
            raise ValueError("AUTHORING_OPERATION_POSITION_INVALID")
        if operation["kind"] == "workflow" and operation["workflow"] == "api_batch":
            batch = operation["kwargs"]
            dynamic = {"start", "seed", "budget_ms", "return_values"}
            static_operation = {
                **operation,
                "kwargs": {k: v for k, v in batch.items() if k not in dynamic},
            }
            static_approved = {
                **approved,
                "kwargs": {k: v for k, v in approved["kwargs"].items() if k not in dynamic},
            }
            if (
                approved.get("workflow") != "api_batch"
                or digest(static_operation) != digest(static_approved)
                or digest(batch.get("calls")) != digest(approved["kwargs"]["calls"])
                or type(batch.get("start", 0)) is not int
                or batch.get("start", 0) != cursor
                or digest(batch.get("seed", {})) != digest(saved["carry"])
                or batch.get("return_values", "all") != "all"
                or type(batch.get("budget_ms", 3000)) not in (int, float)
                or not 1 <= batch.get("budget_ms", 3000) <= 3000
                or type(batch.get("stop_on_error", True)) is not bool
                or digest(batch.get("stop_on_error", True))
                != digest(approved["kwargs"].get("stop_on_error", True))
            ):
                raise ValueError("AUTHORING_OPERATION_OUTSIDE_GRANT")
        elif operation["kind"] == "workflow" and operation["workflow"] == "simulate_for":
            kwargs = operation["kwargs"]
            static_operation = {
                **operation,
                "kwargs": {k: v for k, v in kwargs.items() if k not in {"steps", "budget_ms"}},
            }
            static_approved = {
                **approved,
                "kwargs": {
                    k: v for k, v in approved["kwargs"].items() if k not in {"steps", "budget_ms"}
                },
            }
            if (
                approved.get("workflow") != "simulate_for"
                or digest(static_operation) != digest(static_approved)
                or type(operation["kwargs"].get("steps")) is not int
                or kwargs["steps"] != approved["kwargs"]["steps"] - cursor
                or type(kwargs.get("budget_ms", 1500)) not in (int, float)
                or not 50 <= kwargs.get("budget_ms", 1500) <= 1500
            ):
                raise ValueError("AUTHORING_OPERATION_OUTSIDE_GRANT")
        elif digest(operation) != digest(approved):
            raise ValueError("AUTHORING_OPERATION_OUTSIDE_GRANT")
        risk_order = {"read_only": 0, "mutating": 1, "destructive": 2, "external": 3}
        if risk_order.get(request["risk"], 99) > risk_order.get(grant["risk"], -1):
            raise ValueError("AUTHORING_RISK_OUTSIDE_GRANT")
        from .calibration_cases import RAW_EXPORT_PROBES
        from .calibration_scope import (
            claim_native_calibration_scope,
            claim_native_export_scope,
            has_installed_calibration_operation,
        )

        if has_installed_calibration_operation(plan):
            if operation.get("workflow") in {
                "calibration_rectangle_2d_v1",
                "calibration_asymmetric_2d_v1",
            }:
                calibration_claim = claim_native_calibration_scope(
                    connection,
                    request=request,
                    plan=plan,
                    grant=grant,
                    instance=instance,
                    observation=observation,
                    runtime_root=runtime_root,
                )
            elif (
                plan.get("calibration", {}).get("probe_id") in RAW_EXPORT_PROBES
                and operation.get("module") == "export_api"
                and operation.get("function") == "ExportOBJW"
            ):
                calibration_claim = claim_native_export_scope(
                    connection,
                    request=request,
                    plan=plan,
                    grant=grant,
                    instance=instance,
                    observation=observation,
                    runtime_root=runtime_root,
                )
            elif operation.get("workflow") != "authoring_context":
                raise ValueError("CALIBRATION_EXACT_FIXED_OPERATION_REQUIRED")
        connection.execute(
            "UPDATE authoring_owners SET state='executing',active_request=? WHERE "
            "instance_key=? AND state='idle'",
            (request["request_id"], digest(instance)),
        )
        connection.execute(
            'UPDATE authoring_dispatches SET '
            "state='entered',entered_at=?,version=version+1 WHERE id=?",
            (time.time(), row["id"]),
        )
        connection.execute("COMMIT")
    except Exception:
        if connection.in_transaction:
            connection.execute("ROLLBACK")
        raise
    finally:
        connection.close()
    return calibration_claim


def install_input_epoch(state, *, runtime_root=None):
    """Invalidate continuations on spontaneous UI editing input, including same-path reopen.

    This deliberately also invalidates harmless user interactions. A false refusal is safer
    than silently attributing user input to the broker. No UI is disabled or intercepted.
    """
    if "input_epoch_filter" in state:
        return True
    import importlib

    if runtime_root is not None:
        try:
            from .ordinary_qt import load_installed_binding

            binding, observation = load_installed_binding(runtime_root)
            # Retain native DLL-directory handles for the full resident lifetime.
            state["input_epoch_binding"] = binding
            state["input_epoch_binding_observation"] = observation
            choices = [(binding.qt_core, binding.qt_widgets)]
        except (ImportError, OSError, AttributeError, RuntimeError, ValueError) as error:
            state["input_epoch_error"] = type(error).__name__ + ": " + str(error)[:400]
            return False
    else:
        # Backwards-compatible helper use; real ordinary installation always
        # supplies its state root and must use the authenticated declaration.
        choices = [(package, None) for package in ("PySide6", "PySide2")]
    for core, widgets in choices:
        try:
            if widgets is None:
                package = core
                core = importlib.import_module(package + ".QtCore")
                widgets = importlib.import_module(package + ".QtWidgets")
            app = widgets.QApplication.instance()
            if app is None:
                if runtime_root is not None:
                    state["input_epoch_error"] = "ORDINARY_QT_EXISTING_QAPPLICATION_UNAVAILABLE"
                continue
            if runtime_root is not None:
                import threading

                if (
                    threading.current_thread() is not threading.main_thread()
                    or not isinstance(app, widgets.QApplication)
                    or not binding.shiboken.isValid(app)
                    or core.QThread.currentThread() != app.thread()
                ):
                    raise RuntimeError("ORDINARY_QT_EXISTING_GUI_APPLICATION_REQUIRED")
            event_type = getattr(core.QEvent, "Type", core.QEvent)
            watched = {
                getattr(event_type, name)
                for name in ("MouseButtonPress", "KeyPress", "Drop", "Wheel", "TouchBegin")
            }

            class EpochFilter(core.QObject):
                watched_events = watched

                def eventFilter(self, obj, event):
                    if event.type() in self.watched_events and event.spontaneous():
                        state["document_epoch"] = state.get("document_epoch", 0) + 1
                    return False

            watcher = EpochFilter(app)
            app.installEventFilter(watcher)
            state["input_epoch_filter"] = watcher
            state.setdefault("document_epoch", 0)
            state.pop("input_epoch_error", None)
            return True
        except (ImportError, AttributeError, RuntimeError) as error:
            if runtime_root is not None:
                state["input_epoch_error"] = type(error).__name__ + ": " + str(error)[:400]
            continue
    return False
