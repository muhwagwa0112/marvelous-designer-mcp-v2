"""Configured stdlib plugin callback route; never imports an arbitrary wire module.

Installed binding.callback_contract (schema_version=1) has these explicit fields:
  native_function: CallbackRestRequest | CallbackRestMultiRequest
  request_type: ApiRestRequest | CloApiRestRequest
  response_type: ApiRestResponse | CloApiRestResponse
  __fields__: {request: {native_field: type_string}, response: {native_field: type_string}}
  required_request_fields: [native_field, ...]
  request_argument: name of the wire kwargs member containing one request or a list
  destination_field, method_field: approved request field names
  method_enum: {type: observed ApiTypes enum name, members: {wire_symbol: observed_member}}
  secret_fields: [request fields in which recursive {secret_ref: handle} is allowed]
  secret_only_fields: [request fields requiring an opaque reference, never plaintext]
  response_status_field: approved response int field
  response_identity_field: approved response str field (required for multi only)
  success_http_statuses: explicit integer list
  submission_return: bool | void
  evidence_id: observation/review reference for the installed field/enum metadata

No omitted native default is manufactured. __fields__ is installed observed metadata,
not caller JSON. If a native class exposes __fields__, names must also agree with it.
The request format is {__fields__: {approved_name: wire_value, ...}}; no type/import
name is accepted from the wire. Raw credentials are confined to the ephemeral decoder.
"""

from __future__ import annotations

import importlib
import threading
from collections.abc import Callable
from pathlib import Path  # noqa: F401 - re-exported
from typing import Any

from .external_native import CallbackAdapter
from .secret_store import DPAPISecretStore
from .shared.codec import canonical_bytes, digest, loads
from .shared.protocol import InstanceIdentity, validate_request
from .state.db import StateConflict
from .state.prepared import PreparedActionStore, require_secret_free  # noqa: F401 - re-exported

NATIVE_CALLBACKS = {"CallbackRestRequest": "single", "CallbackRestMultiRequest": "multi"}
REQUEST_TYPES = {"ApiRestRequest", "CloApiRestRequest"}
RESPONSE_TYPES = {"ApiRestResponse", "CloApiRestResponse"}
PRIMITIVE_TYPES = {"str", "int", "float", "bool", "dict[str,str]", "list[str]", "list[int]"}


def callback_contract(binding: dict) -> dict:
    contract = loads(canonical_bytes(binding.get("callback_contract")))
    if (
        not isinstance(contract, dict)
        or contract.get("schema_version") != 1
        or not contract.get("evidence_id")
    ):
        raise StateConflict("CALLBACK_OBSERVED_CONTRACT_REQUIRED")
    function = contract.get("native_function")
    if (
        function not in NATIVE_CALLBACKS
        or binding.get("callback_mode") != NATIVE_CALLBACKS[function]
    ):
        raise StateConflict("CALLBACK_NATIVE_ROUTE_UNRESOLVED")
    if "external" not in binding.get("effects", ()):
        raise StateConflict("CALLBACK_EXTERNAL_EFFECT_REQUIRED")
    if binding.get("kind") == "api" and (binding.get("module"), binding.get("function")) != (
        "rest_api",
        function,
    ):
        raise StateConflict("CALLBACK_NATIVE_ROUTE_MISMATCH")
    if (
        contract.get("request_type") not in REQUEST_TYPES
        or contract.get("response_type") not in RESPONSE_TYPES
    ):
        raise StateConflict("CALLBACK_NATIVE_TYPE_UNREVIEWED")
    fields = contract.get("__fields__")
    if type(fields) is not dict or set(fields) != {"request", "response"}:
        raise StateConflict("CALLBACK_FIELD_METADATA_REQUIRED")
    for side in ("request", "response"):
        if type(fields[side]) is not dict or not fields[side]:
            raise StateConflict("CALLBACK_FIELD_METADATA_REQUIRED")
        for name, annotation in fields[side].items():
            if not isinstance(name, str) or not name.isidentifier() or name.startswith("_"):
                raise StateConflict("CALLBACK_FIELD_NAME_INVALID")
            if annotation not in PRIMITIVE_TYPES | (
                {"method_enum"} if side == "request" else set()
            ):
                raise StateConflict("CALLBACK_FIELD_TYPE_UNRESOLVED")
    request_fields = fields["request"]
    if (
        contract.get("destination_field") not in request_fields
        or request_fields[contract["destination_field"]] != "str"
        or contract.get("method_field") not in request_fields
        or request_fields[contract["method_field"]] != "method_enum"
    ):
        raise StateConflict("CALLBACK_DESTINATION_OR_METHOD_UNRESOLVED")
    required = contract.get("required_request_fields")
    if (
        type(required) is not list
        or len(set(required)) != len(required)
        or set(required) - set(request_fields)
        or not {contract["destination_field"], contract["method_field"]} <= set(required)
    ):
        raise StateConflict("CALLBACK_REQUIRED_FIELDS_INVALID")
    for key in ("secret_fields", "secret_only_fields"):
        if type(contract.get(key)) is not list or set(contract[key]) - set(request_fields):
            raise StateConflict("CALLBACK_SECRET_FIELDS_INVALID")
    if set(contract["secret_only_fields"]) - set(contract["secret_fields"]) or {
        contract["method_field"],
        contract["destination_field"],
    } & set(contract["secret_fields"]):
        raise StateConflict("CALLBACK_SECRET_SCOPE_INVALID")
    method = contract.get("method_enum")
    if (
        type(method) is not dict
        or set(method) != {"type", "members"}
        or type(method["type"]) is not str
        or not method["type"].isidentifier()
        or method["type"].startswith("_")
        or type(method["members"]) is not dict
        or not method["members"]
    ):
        raise StateConflict("OBSERVED_HTTP_METHOD_ENUM_REQUIRED")
    if any(
        type(key) is not str
        or not key
        or type(value) is not str
        or not value.isidentifier()
        or value.startswith("_")
        for key, value in method["members"].items()
    ):
        raise StateConflict("OBSERVED_HTTP_METHOD_ENUM_REQUIRED")
    status = contract.get("response_status_field")
    if status not in fields["response"] or fields["response"][status] != "int":
        raise StateConflict("TYPED_HTTP_STATUS_REQUIRED")
    if (
        binding["callback_mode"] == "multi"
        and fields["response"].get(contract.get("response_identity_field")) != "str"
    ):
        raise StateConflict("MULTI_CALLBACK_IDENTITY_FIELD_REQUIRED")
    codes = contract.get("success_http_statuses")
    if (
        type(codes) is not list
        or not codes
        or any(type(code) is not int or not 100 <= code <= 599 for code in codes)
    ):
        raise StateConflict("HTTP_OUTCOME_CONTRACT_REQUIRED")
    if contract.get("submission_return") not in {"bool", "void"}:
        raise StateConflict("NATIVE_SUBMISSION_RETURN_UNRESOLVED")
    argument = contract.get("request_argument")
    if type(argument) is not str or not argument.isidentifier() or argument.startswith("_"):
        raise StateConflict("CALLBACK_WIRE_ARGUMENT_INVALID")
    return contract


def request_records(operation: dict, contract: dict) -> list[dict]:
    kwargs = {key: value for key, value in operation["kwargs"].items() if key != "__marvd_guard_v3"}
    if operation["args"] or set(kwargs) != {contract["request_argument"]}:
        raise StateConflict("CALLBACK_WIRE_ARGUMENTS_MISMATCH")
    raw = kwargs[contract["request_argument"]]
    records = [raw] if contract["native_function"] == "CallbackRestRequest" else raw
    if type(records) is not list or not 1 <= len(records) <= 128:
        raise StateConflict("CALLBACK_REQUEST_COUNT_INVALID")
    result = []
    for record in records:
        if (
            type(record) is not dict
            or set(record) != {"__fields__"}
            or type(record["__fields__"]) is not dict
        ):
            raise StateConflict("CALLBACK_TYPED_REQUEST_REQUIRED")
        fields = record["__fields__"]
        if set(fields) - set(contract["__fields__"]["request"]) or set(
            contract["required_request_fields"]
        ) - set(fields):
            raise StateConflict("CALLBACK_REQUEST_FIELDS_MISMATCH")
        if (
            type(fields[contract["method_field"]]) is not str
            or fields[contract["method_field"]] not in contract["method_enum"]["members"]
        ):
            raise StateConflict("HTTP_METHOD_NOT_REVIEWED")
        for name in contract["secret_only_fields"]:
            if name in fields and (
                type(fields[name]) is not dict or set(fields[name]) != {"secret_ref"}
            ):
                raise StateConflict("OPAQUE_SECRET_REFERENCE_REQUIRED")
        result.append(fields)
    return result


def _typed(value: Any, annotation: str) -> None:
    expected = {"str": str, "int": int, "float": float, "bool": bool}
    if annotation in expected:
        if type(value) is not expected[annotation]:
            raise StateConflict("CALLBACK_FIELD_TYPE_MISMATCH")
    elif annotation == "dict[str,str]":
        if type(value) is not dict or any(
            type(k) is not str or type(v) is not str for k, v in value.items()
        ):
            raise StateConflict("CALLBACK_FIELD_TYPE_MISMATCH")
    elif annotation in {"list[str]", "list[int]"}:
        kind = str if annotation == "list[str]" else int
        if type(value) is not list or any(type(item) is not kind for item in value):
            raise StateConflict("CALLBACK_FIELD_TYPE_MISMATCH")
    else:
        raise StateConflict("CALLBACK_FIELD_TYPE_UNRESOLVED")
    canonical_bytes(value)


def _resolve(value: Any, annotation: str, secrets: dict[str, bytes], *, allowed: bool) -> Any:
    if type(value) is dict and set(value) == {"secret_ref"}:
        if not allowed or value["secret_ref"] not in secrets:
            raise StateConflict("UNDECLARED_SECRET_REFERENCE")
        raw = secrets[value["secret_ref"]]
        value = raw.decode("utf-8") if annotation == "str" else loads(raw)
    if type(value) is dict and annotation == "dict[str,str]":
        value = {
            key: _resolve(child, "str", secrets, allowed=allowed) for key, child in value.items()
        }
    elif type(value) is list and annotation in {"list[str]", "list[int]"}:
        value = [_resolve(child, annotation[5:-1], secrets, allowed=allowed) for child in value]
    _typed(value, annotation)
    return value


def make_callback_adapter(
    *,
    store: PreparedActionStore,
    binding: dict,
    capability_id: str,
    secret_store: DPAPISecretStore,
    live_context: Callable[[], tuple[InstanceIdentity, str]],
    api_types: Any = None,
    rest_api: Any = None,
) -> CallbackAdapter:
    """Native modules are imported lazily; injectable modules are trusted fixture seams."""
    contract = callback_contract(binding)
    api_types = importlib.import_module("ApiTypes") if api_types is None else api_types
    rest_api = importlib.import_module("rest_api") if rest_api is None else rest_api
    request_type = getattr(api_types, contract["request_type"], None)
    response_type = getattr(api_types, contract["response_type"], None)
    enum_type = getattr(api_types, contract["method_enum"]["type"], None)
    if not isinstance(request_type, type) or not isinstance(response_type, type):
        raise StateConflict("OBSERVED_NATIVE_REQUEST_OR_RESPONSE_TYPE_MISSING")
    if not isinstance(enum_type, type):
        raise StateConflict("OBSERVED_HTTP_METHOD_ENUM_MISSING")
    methods = {}
    for wire_name, member in contract["method_enum"]["members"].items():
        value = getattr(enum_type, member, None)
        if not isinstance(value, enum_type):
            raise StateConflict("OBSERVED_HTTP_METHOD_MEMBER_MISSING")
        methods[wire_name] = value
    for side, native_type in (("request", request_type), ("response", response_type)):
        metadata = getattr(native_type, "__fields__", None)
        if metadata is not None and (
            type(metadata) not in (dict, tuple, list)
            or not set(contract["__fields__"][side]) <= set(metadata)
        ):
            raise StateConflict("NATIVE_FIELD_METADATA_CHANGED")
    function = getattr(rest_api, contract["native_function"], None)
    if not callable(function):
        raise StateConflict("NATIVE_CALLBACK_FUNCTION_MISSING")

    def decode(payload, secrets):
        records = request_records(payload["operation"], contract)
        decoded = []
        # Resolve and validate ALL records before constructing any native request.
        for fields in records:
            values = {}
            for name, value in fields.items():
                if name == contract["method_field"]:
                    values[name] = methods[value]
                else:
                    values[name] = _resolve(
                        value,
                        contract["__fields__"]["request"][name],
                        secrets,
                        allowed=name in contract["secret_fields"],
                    )
            decoded.append(values)
        requests = []
        for values in decoded:
            native = request_type()
            for name, value in values.items():
                # Read only named reviewed properties; never enumerate native fields.
                if not hasattr(native, name):
                    raise StateConflict("NATIVE_REQUEST_FIELD_MISSING")
                setattr(native, name, value)
            requests.append(native)
        return requests[0] if binding["callback_mode"] == "single" else requests

    def serialize(response):
        if not isinstance(response, response_type):
            raise StateConflict("NATIVE_RESPONSE_TYPE_MISMATCH")
        result = {}
        for name, annotation in contract["__fields__"]["response"].items():
            value = getattr(response, name)
            _typed(value, annotation)
            result[name] = value
        return result

    def native_submit(decoded, on_response, on_finished):
        if binding["callback_mode"] == "single":
            return function(decoded, on_response)
        return function(decoded, on_response, on_finished)

    def submitted(value):
        if contract["submission_return"] == "void":
            if value is not None:
                raise StateConflict("NATIVE_SUBMISSION_RETURN_CHANGED")
            return None  # Await actual callback evidence; void is not acceptance.
        if type(value) is not bool:
            raise StateConflict("NATIVE_SUBMISSION_RETURN_CHANGED")
        return value

    return CallbackAdapter(
        store,
        bindings={capability_id: binding},
        native_submit=native_submit,
        decode_request=decode,
        serialize_response=serialize,
        evaluate_submission=submitted,
        evaluate_http=lambda value: (
            "success"
            if value[contract["response_status_field"]] in contract["success_http_statuses"]
            else "failed"
        ),
        secret_resolver=secret_store.resolve,
        live_context=live_context,
        response_count=lambda payload: len(request_records(payload["operation"], contract)),
        response_identity=(lambda response: response[contract["response_identity_field"]])
        if binding["callback_mode"] == "multi"
        else None,
        max_actions=1,
    )


def dispatch_external_callback(
    request: dict,
    port,
    *,
    plugin_session: dict,
    bindings: dict,
    live_context: Callable[[], tuple[InstanceIdentity, str]],
) -> dict:
    """Call after the real main-thread execution guard and port.claim_request.

    live_context MUST consult the plugin's validated project/document binding. It
    takes no request argument: request.document_id is never accepted as evidence.
    This helper owns marker + final receipt via CallbackAdapter; return it directly.
    """
    if threading.current_thread() is not threading.main_thread():
        raise StateConflict("MD_NATIVE_MAIN_THREAD_REQUIRED")
    validate_request(request, port.secret, instance=port.paths.instance, now=port.clock())
    actual, document = live_context()
    if actual != port.paths.instance or document != request["document_id"]:
        raise StateConflict("PLUGIN_DOCUMENT_BINDING_MISMATCH")
    row = port.coordinator.get_request(request["request_id"])
    if row["state"] != "claimed" or canonical_bytes(row["payload"]) != canonical_bytes(request):
        raise StateConflict("CALLBACK_CLAIM_REQUIRED")
    capability = request["operation"]["capability_id"]
    binding = bindings.get(capability)
    if not binding or binding.get("contract_sha256") != request["contract_sha256"]:
        raise StateConflict("CALLBACK_BINDING_HASH_MISMATCH")
    callback_contract(binding)
    registry = plugin_session.setdefault("external_callback_adapters", {})
    if len(registry) >= 128:
        raise StateConflict("CALLBACK_SESSION_CAPACITY_EXCEEDED")
    action_id = request["prepared_action_id"]
    if action_id in registry:
        raise StateConflict("NATIVE_EXTERNAL_REPLAY_FORBIDDEN")
    root = port.coordinator.database.path.parent
    adapter = make_callback_adapter(
        store=PreparedActionStore(port.coordinator.database),
        binding=binding,
        capability_id=capability,
        secret_store=DPAPISecretStore(root / "secrets-v3"),
        live_context=live_context,
    )
    registry[action_id] = {"binding_sha256": digest(binding), "adapter": adapter}
    return adapter.submit(request, port)
