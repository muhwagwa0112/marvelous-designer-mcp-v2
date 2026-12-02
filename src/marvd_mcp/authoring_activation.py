"""One bounded activation for a signed unsupported ordinary workflow.

The live broker must attest the same physical admission implementation before
this entry can deliver a menu click. An old resident is a restart prerequisite,
never an invitation to replace or terminate it automatically.
"""

from __future__ import annotations

import hashlib
import json
import time
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from .atomic import atomic_write_json
from .config import DISPATCHER_PATH, PLUGIN_TITLE, PUBLIC_PLUGIN_SETTINGS
from .ipc import DispatcherClient
from .lock import InterProcessLock
from .shared import calibration_cases
from .shared.codec import digest, loads

UNKNOWN_CONTEXT_ERRORS = frozenset(
    {
        "Unknown workflow: authoring_context",
        "ValueError: Unknown workflow: authoring_context",
    }
)
_LOADED_SOURCE_SHA256 = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


def admission_contract():
    """Source loaded by the actual issuer, not a descriptor/caller assertion."""
    from .broker import authoring

    return {
        "contract": authoring.AUTHORING_ADMISSION_CONTRACT,
        "issuer_source_sha256": authoring._LOADED_SOURCE_SHA256,
        "activation_source_sha256": _LOADED_SOURCE_SHA256,
    }


def _require_service_contract(store):
    from .broker.client import BrokerClient

    client = BrokerClient(store.root)
    answer = client.request("authoring_activation_contract", {})
    expected = admission_contract()
    descriptor = client.live()
    if (
        answer.get("status") != "ok"
        or answer.get("admission") != expected
        or descriptor is None
        or answer.get("instance_id") != descriptor.get("instance_id")
        or Path(answer.get("root", "")).resolve() != store.root.resolve()
    ):
        raise ValueError("AUTHORING_MATCHING_RESIDENT_BROKER_RESTART_REQUIRED")
    return {key: descriptor[key] for key in ("instance_id", "pid", "epoch", "root")}


class AuthoringContextUnavailable(ValueError):
    """New typed diagnostic; the original request/receipt remains authoritative."""

    def __init__(self, response):
        self.request_id = response.get("request_id")
        self.native_error = response.get("error")
        self.authenticated = response.get("authenticated_response") is True
        message = "AUTHORING_CONTEXT_UNAVAILABLE"
        if self.authenticated:
            detail = response.get("reason_code") or self.native_error or response.get("status")
            message += ": request_id=" + str(self.request_id) + "; native=" + str(detail)[:512]
        super().__init__(message)


class AuthoringActivationUnconfirmed(ValueError):
    """Only the physical admission guard raises this before grant issuance."""

    def __init__(self):
        super().__init__("AUTHORING_ACTIVATION_UNCONFIRMED")


def _physical(instance):
    value = {key: instance.get(key) for key in ("pid", "process_start_time")}
    if any(type(number) is not int or number <= 0 for number in value.values()):
        raise ValueError("AUTHORING_PHYSICAL_INSTANCE_REQUIRED")
    return value


def _admission_lock(store, instance):
    # New narrow mutex for grant issuance vs dispatcher activation. Native
    # execution keeps its existing full-instance authoring writer lock.
    return InterProcessLock(
        "authoring-admission-" + digest(_physical(instance)),
        timeout=0,
        directory=store.root / "locks",
    )


def _activation_path(store, instance):
    return store.root / "recovery" / ("authoring-" + digest(_physical(instance)) + ".json")


def _existing_activation(path):
    return loads(path.read_bytes()) if path.is_file() else None


@contextmanager
def authoring_admission(store, instance):
    """New wrapper used by the existing broker grant issuer only."""
    with _admission_lock(store, instance):
        marker = _existing_activation(_activation_path(store, instance))
        if marker is not None and marker.get("state") != "verified":
            raise AuthoringActivationUnconfirmed()
        yield


def _require_no_owner(store, instance):
    physical = _physical(instance)
    with store.connect() as connection:
        rows = connection.execute(
            "SELECT o.instance_key,o.state,o.active_request,s.grant_json "
            "FROM authoring_owners o LEFT JOIN authoring_sessions s "
            "ON s.grant_id=o.grant_id WHERE o.state!='released'"
        ).fetchall()
    for row in rows:
        if row["grant_json"] is None:
            raise ValueError("AUTHORING_OWNER_UNRESOLVED")
        grant = json.loads(row["grant_json"])
        if _physical(grant["instance"]) == physical:
            raise ValueError("AUTHORING_OWNER_ACTIVE_OR_UNKNOWN")


def _require_registered_source():
    settings = loads(PUBLIC_PLUGIN_SETTINGS.read_bytes())
    entries = [
        entry for entry in settings.get("plugins", []) if entry.get("m_PlugInTitle") == PLUGIN_TITLE
    ]
    if (
        len(entries) != 1
        or entries[0].get("m_SourceType") != "script"
        or Path(entries[0]["m_SourcePath"]).resolve() != DISPATCHER_PATH.resolve()
    ):
        raise ValueError("AUTHORING_INSTALL_REGISTRATION_REQUIRED")
    return {
        "dispatcher_path": str(DISPATCHER_PATH.resolve()),
        "dispatcher_sha256": hashlib.sha256(DISPATCHER_PATH.read_bytes()).hexdigest(),
        "case_source_sha256": calibration_cases.source_case_sha256(),
    }


def _unsupported_context_proof(observer, request_id):
    # Re-read authenticated originals. A caller-supplied error string is not proof.
    request = observer._read_request(request_id)
    response = observer._read_response(request)
    operation = request.get("operation", {})
    if (
        request.get("risk") != "read_only"
        or request.get("protocol_version") != 2
        or request.get("target_pid") != observer.pid
        or "authoring_context" in request
        or operation
        != {
            "kind": "workflow",
            "capability_id": "workflow.authoring_context",
            "workflow": "authoring_context",
            "module": None,
            "function": None,
            "args": [],
            "kwargs": {},
        }
        or response is None
        or response.get("authenticated_response") is not True
        or response.get("transport_state") != "responded"
        or any(
            response.get(key) != request.get(key)
            for key in ("protocol_version", "session_id", "target_instance", "target_pid")
        )
        or response.get("status") not in {"error", "precondition_failed"}
        or response.get("changed") is not False
        or response.get("effect_state") != "none"
        or response.get("error") not in UNKNOWN_CONTEXT_ERRORS
    ):
        raise ValueError("AUTHORING_EXACT_UNSUPPORTED_CONTEXT_REQUIRED")
    return request, response


def _ready_observation(root, instance, expected_source):
    from .broker.authoring import observe_authoring

    # Missing/late pump readiness must never bootstrap another menu delivery.
    observed = observe_authoring(root, instance["pid"], resident_only=True)
    descriptor = observed.get("calibration_case_contract", {})
    if (
        _physical(observed["instance"]) != _physical(instance)
        or descriptor.get("available") is not True
        or descriptor.get("source_case_sha256") != expected_source["case_source_sha256"]
    ):
        raise ValueError("AUTHORING_ACTIVATED_SOURCE_UNCONFIRMED")
    if _require_registered_source() != expected_source:
        raise ValueError("AUTHORING_INSTALL_CHANGED_DURING_ACTIVATION")
    return observed


def reconcile_authoring_activation(engine, *, store, instance, refresh_registry=False):
    """Observe a previous activation even when authoring_context now succeeds.

    The saved locator is not authority: recover_authoring_context_once authenticates
    the original failure and checks the live physical identity under its locks.
    """
    with _admission_lock(store, instance):
        marker = _existing_activation(_activation_path(store, instance))
        if marker is None:
            return None
        if marker.get("physical") != _physical(instance):
            raise ValueError("AUTHORING_ACTIVATION_PHYSICAL_IDENTITY_CHANGED")
        if marker.get("state") == "verified":
            return {"state": "ready", "activation_performed": False}
        failure_request_id = marker.get("failure_request_id")
        if type(failure_request_id) is not str or not failure_request_id:
            raise ValueError("AUTHORING_ACTIVATION_ORIGINAL_FAILURE_REQUIRED")
    # Do not recursively acquire the physical mutex. The callee rechecks the
    # marker under that mutex and can never deliver a menu in observe_only mode.
    return recover_authoring_context_once(
        engine,
        store=store,
        pid=instance["pid"],
        failure_request_id=failure_request_id,
        refresh_registry=refresh_registry,
        observe_only=True,
    )


def recover_authoring_context_once(
    engine,
    *,
    store,
    pid,
    failure_request_id,
    refresh_registry=False,
    observe_only=False,
):
    """New internal recovery. At most one menu delivery per physical process.

    Unknown delivery is observed later, never redelivered. A source change after
    an unresolved attempt does not create a new activation entitlement.
    """
    from .broker.authoring import _trusted_root
    from .ui_bootstrap import invoke_dispatcher, require_matching_state_root

    if engine.context.mode != "windows_legacy" or engine.context.bridge is not None:
        raise ValueError("AUTHORING_ORDINARY_RUNTIME_REQUIRED")
    if type(refresh_registry) is not bool:
        raise ValueError("AUTHORING_REGISTRY_REFRESH_ARGUMENT_INVALID")
    if type(observe_only) is not bool:
        raise ValueError("AUTHORING_ACTIVATION_OBSERVATION_ARGUMENT_INVALID")
    root = _trusted_root(engine.context.state_root)
    _require_service_contract(store)
    observer = DispatcherClient.observer(root, pid=pid)
    request, response = _unsupported_context_proof(observer, failure_request_id)
    instance = request["target_instance"]
    require_matching_state_root(pid, root)

    # Same lock and name used by existing run_authoring_job().
    with (
        _admission_lock(store, instance),
        InterProcessLock(
            'authoring-' + digest(instance), timeout=0, directory=store.root / 'locks'
        ),
    ):
        service = _require_service_contract(store)
        _require_no_owner(store, instance)
        if engine.active_transaction() is not None:
            raise ValueError("AUTHORING_TRANSACTION_ACTIVE")
        if observer.pending():
            raise ValueError("AUTHORING_TRANSPORT_UNSETTLED")
        pump = observer._read_pump()
        if (
            pump is None
            or _physical(pump["instance"]) != _physical(instance)
            or pump.get("busy")
            or pump.get("modal")
            or pump.get("disabled")
        ):
            raise ValueError("AUTHORING_IDLE_PUMP_REQUIRED")
        path = _activation_path(store, instance)
        previous = _existing_activation(path)
        source = _require_registered_source()
        if previous is not None:
            # A stable resident reload may install newer verified source.
            # Preserve the sole attempted delivery's original source/proof;
            # the new source only permits a signed readiness observation.
            observed = _ready_observation(root, instance, source)
            atomic_write_json(
                path,
                {
                    **previous,
                    "state": "verified",
                    "observed": observed,
                    "observed_source": source,
                },
            )
            return {"state": "ready", "activation_performed": False, "observed": observed}
        if observe_only:
            raise ValueError("AUTHORING_ACTIVATION_MARKER_MISSING")
        if pump["instance"] != instance:
            raise ValueError("AUTHORING_FAILURE_INSTANCE_STALE")
        marker = {
            "state": "activation_entering",
            "physical": _physical(instance),
            "source": source,
            "failure_request_id": failure_request_id,
            "failure_error": response["error"],
            "activation_id": str(uuid4()),
            "created_at": time.time(),
            "refresh_registry": refresh_registry,
            "broker_service": service,
        }
        # This record must reach disk before the only UI delivery.
        atomic_write_json(path, marker)
        try:
            # Return None means the worker's menu click completed, not readiness.
            invoke_dispatcher(
                pid, marker["activation_id"], timeout=30.0, refresh_registry=refresh_registry
            )
            marker = {**marker, "state": "menu_invoked"}
            atomic_write_json(path, marker)
            observed = _ready_observation(root, instance, source)
            atomic_write_json(path, {**marker, "state": "verified", "observed": observed})
            return {"state": "ready", "activation_performed": True, "observed": observed}
        except Exception as error:
            # Never reset this record, owner, grant, queue, deadline or launch marker.
            atomic_write_json(
                path,
                {
                    **marker,
                    "state": "observation_required",
                    "error": type(error).__name__ + ": " + str(error),
                    "delivery_uncertain": getattr(error, "delivery_uncertain", None),
                },
            )
            raise
