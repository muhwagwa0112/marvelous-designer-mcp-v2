"""Persist an ordinary option-read locator before publication and restore it.

Only the coordinator may provide record_prepared. No public tool accepts a
callback, native operation factory, observation object or issuer token.
"""

from pathlib import Path

from .host_export_options import _ISSUER, OrdinaryExportOptionObservation, _authenticate
from .models import DispatchOperation, Risk
from .shared.calibration_options import CALL_LIMIT, WORKFLOW
from .shared.codec import digest
from .shared.native_call_budget import ARGUMENT


def restore_ordinary_export_options(request_id, *, runtime_root, expected_scope):
    """New read-only restorer; use original signed request/receipt, not stored JSON claims."""
    value = _authenticate(request_id, runtime_root, expected_scope)
    return OrdinaryExportOptionObservation(
        request_id,
        str(Path(runtime_root).resolve()),
        digest(value),
        _ISSUER,
    )


def observe_ordinary_export_options_once(
    engine, *, pid, expected_scope, record_prepared, timeout=30.0
):
    """New durable form of existing observe_ordinary_export_options().

    Prepare the same fixed signed operation; persist its ID before publication.
    A coordinator crash after persistence resumes observation of that ID only.
    """
    if engine.context.mode != "windows_legacy" or engine.context.bridge is not None:
        raise ValueError("EXPORT_OPTION_ORDINARY_RUNTIME_REQUIRED")
    client = engine.context.dispatcher_factory(pid)
    # A preparation retry must not repeat a UI bootstrap. Activation belongs to
    # the separately guarded recovery entry; this read needs an existing pump.
    client.bootstrap = None
    operation = DispatchOperation(
        kind="workflow",
        capability_id="workflow." + WORKFLOW,
        workflow=WORKFLOW,
        module=None,
        function=None,
        args=[],
        kwargs={ARGUMENT: CALL_LIMIT},
    )
    prepared = client.prepare_request(operation, Risk.READ_ONLY, timeout=timeout)
    record_prepared(prepared.request_id)  # Must succeed durably before publish.
    response = client.submit_prepared(prepared)
    if response.get("authenticated_response") is not True or response.get("status") != "ok":
        raise ValueError("EXPORT_OPTION_OBSERVATION_UNCONFIRMED_OBSERVE_ONLY")
    return restore_ordinary_export_options(
        prepared.request_id,
        runtime_root=engine.context.state_root,
        expected_scope=expected_scope,
    )
