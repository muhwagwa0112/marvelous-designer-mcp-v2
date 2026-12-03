"""Isolated MD main-thread v3 host. Loaded only by the verified generated wrapper.

No v2 queue dispatch occurs here. Legacy function definitions are reused in a
private namespace with explicit configuration; their top-level main is never run.
"""

from __future__ import annotations

import ast
import math
import os
import sys
import sysconfig
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from .contracts.binding import validate_type
from .contracts.model import ArgumentValidator
from .docs_api import parse_signature
from .ipc_v3 import DispatcherPortV3, QueuePaths
from .results import evaluate_result
from .shared import build_qualification as _build_qualification
from .shared import native_instrumentation as _native_instrumentation
from .shared.bootstrap import (
    bootstrap_trigger_path,
    file_digest,
    observe_process_identity,
    read_bootstrap_trigger,
    verify_bundle,
    write_bootstrap_receipt,
)
from .shared.codec import (
    NativeCodec,
    NativeEnum,
    NativeField,
    NativeType,
    canonical_bytes,
    digest,
    loads,
)
from .shared.config_codec import compute_config_digest, load_bridge_config, read_secret
from .shared.native_call_budget import CONTRACT as NATIVE_BUDGET_CONTRACT
from .shared.pattern_dimension import point_move_readback_bound
from .shared.pattern_exchange import is_scene_replacing_pattern_api
from .shared.protocol import InstanceIdentity, strict_uuid, validate_request
from .shared.windows_paths import local_io_root
from .state.coordinator import InstanceCoordinator
from .state.db import StateDatabase

MAX_REQUEST_BYTES = 4 * 1024 * 1024
MAX_QUEUE_SCAN = 128
CANDIDATE_PROFILE_VERSION = 4
#: How long the candidate kernel waits for the state database: the broker reads the same file
#: while a v4 command is in flight, so an entry may meet a transient lock instead of a free
#: database. The legacy profile keeps fail-fast SQLite (ipc_v3 requires busy_timeout=0 there).
V4_DATABASE_BUSY_TIMEOUT_SECONDS = 5.0
NATIVE_MODULES = frozenset(
    {"export_api", "import_api", "pattern_api", "fabric_api", "utility_api", "rest_api"}
)
SAFE_LEGACY_WORKFLOWS = frozenset(
    {
        "scene_info",
        "list_patterns",
        "list_fabrics",
        "save_project",
        "checkpoint",
        "qt_snapshot",
        "qt_animation_state",
        "qt_action_state",
        "qt_object_meta",
    }
)
_REFUSAL_CODES = frozenset(
    {
        "CONFIG_HASH_MISMATCH",
        "CAPABILITY_NOT_APPROVED",
        "CONTRACT_HASH_MISMATCH",
        "CAPABILITY_ROUTE_MISMATCH",
        "WORKFLOW_ADAPTER_NOT_REVIEWED",
        "EXECUTION_PRECONDITION_REQUIRED",
        "DOCUMENT_TARGET_STALE",
        "PROJECT_NEW_READBACK_UNAVAILABLE",
        "QT_RETOPOLOGY_CLEAR_SELECTION_ACTION_REQUIRED",
        "QT_RETOPOLOGY_CAPTURE_ACTION_DISABLED",
        "QT_RETOPOLOGY_CAPTURE_SELECTION_REQUIRED",
        "TARGET_PRECONDITION_REQUIRED",
        "TARGET_STALE",
        "FABRIC_PRECONDITION_REQUIRED",
        "FABRIC_TARGET_STALE",
        "SEAM_GUARD_REQUIRED",
        "SEAM_TARGET_STALE",
        "SEAM_LINE_STALE",
        "FENCE_AUTHORITY_REQUIRED",
        "FENCE_GUARD_BUSY",
        "FENCE_MALFORMED",
        "FENCE_EPOCH_STALE",
        "FENCE_BROKER_MISMATCH",
        "FENCE_MISSING",
        "FENCE_NATIVE_NOT_RESERVED",
        "FENCE_PERMIT_UNCONSUMED",
        "FENCE_PERMIT_UNKNOWN",
        "FENCE_PERMIT_REFUSED",
        "FENCE_OWNERSHIP_UNRECORDED",
        "FENCE_AUTHORITY_UNAVAILABLE",
        "FENCE_AUTHORITY_UNREADABLE",
        "FENCE_JOB_MISMATCH",
        "FENCE_STEP_MISMATCH",
        "NATIVE_CALL_ACCOUNTING_CONTRACT_UNSUPPORTED",
        "NATIVE_CALL_ACCOUNTING_CALLBACK_ROUTE_UNSUPPORTED",
        "NATIVE_CALL_ACCOUNTING_HELPER_ROUTE_UNAVAILABLE",
        "NATIVE_CALL_ACCOUNTING_MUTATION_TAIL_UNSUPPORTED",
        "NATIVE_CALL_BUDGET_INSUFFICIENT",
        "SCENE_REPLACEMENT_DESTRUCTIVE_EFFECT_REQUIRED",
        "NATIVE_JOB_BUDGET_RESERVATION_MISMATCH",
        "NATIVE_JOB_BUDGET_RESERVED_REQUEST_CHANGED",
        "NATIVE_JOB_BUDGET_RESERVATION_UNAVAILABLE",
    }
)
_SESSIONS: dict[str, dict[str, Any]] = {}
_BOOTSTRAP_BUILDS: dict[str, dict[str, Any]] = {}
_native_import = _native_instrumentation.import_module
# Source bounds of the SDK calls in the corresponding readbacks below. These
# reserve the successful mandatory tail; only actual entered calls are reported.
_NATIVE_READBACK_BOUNDS = {
    "cpu_simulation_quality_matches": 1,
    "qt_recording_mode_matches": 0,
    "arrangement_position_matches": 2,
    "arrangement_selection_observed": 3,
    "pattern_json_exported": 0,
    "seam_pair_group_observed": 2,
    "created_pattern_index_observed": 2,
    "added_fabric_index_observed": 2,
    "animation_frame_matches": 1,
    "animation_layer_recorded": 16,
    "fixed_steps_completed": 0,
    "new_project_observed": 2,
    "project_path_matches": 3,
    "fabric_name_matches": 1,
    "pattern_name_matches": 1,
    "fabric_assignment_matches_scope": 1,
    "artifact_presence": 0,
    "fresh_project_artifact": 1,
    "internal_shape_geometry_delta": 2,
    "pattern_point_absolute_moved": point_move_readback_bound(32),
    "visual_artifact_written": 0,
    "pattern_count_delta": 1,
    "pattern_geometry_readback": 2,
    "pattern_property_matches": 1,
    "seam_count_delta": 1,
    "topstitch_assigned_matches": 2,
    "fabric_catalog_delta": 2,
    "fabric_pbr_matches": 12,
    "physics_property_matches": 1,
    "button_pair_info_readback": 1,
    "graphic_placement_readback": 2,
    "avatar_count_delta": 1,
    "uv_space_readback": 1,
    "arrangement_property_readback": 2,
}


def _main_thread() -> None:
    if threading.current_thread() is not threading.main_thread():
        raise RuntimeError("MD_NATIVE_MAIN_THREAD_REQUIRED")


def record_kernel_fault(
    state_root: str,
    *,
    pid: int,
    phase: str,
    error: BaseException,
    detail: dict[str, Any] | None = None,
) -> None:
    """Record why one kernel invocation stopped, inside the state root the broker reads.

    The MD host swallows a script exception: the click is logged, the receipt may already be
    written, and the broker only sees a command that never answered. The fault is therefore
    written where the broker can read it (one record per pid, the newest wins) so a failed
    invocation is a fact instead of a silence. Never raises: bookkeeping must not replace the
    original failure.
    """
    try:
        from datetime import UTC, datetime

        from .shared.bootstrap import atomic_record

        record = {
            "schema_version": 1,
            "phase": phase,
            "pid": int(pid),
            "error_type": type(error).__name__,
            "reason_code": str(getattr(error, "reason_code", None) or str(error))[:400],
            "detail": dict(detail or {}),
            "at": datetime.now(UTC).isoformat(),
        }
        atomic_record(Path(state_root) / "kernel-faults" / (str(int(pid)) + ".json"), record)
    except Exception:  # noqa: BLE001 - never mask the failure this records
        pass


def bundle_profile(manifest: dict[str, Any]) -> dict[str, Any]:
    """Explicit branch on the installed profile version (04.A/04.F).

    A bundle without a profile record is the legacy v3 host and behaves exactly as before. A
    candidate bundle records version=4 together with the authority root this installation must
    match, so the kernel never takes that root from an incoming request.
    """
    from .shared.bootstrap import BootstrapMismatch, bundled_profile

    try:
        return bundled_profile(manifest)
    except BootstrapMismatch as error:
        raise ValueError(error.reason_code) from None


def _legacy_helpers(path: Path, config: dict[str, Any]) -> dict[str, Any]:
    """Reuse trusted immutable definitions, never execute the v2 module entry point."""
    source = ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))
    definitions = [
        node
        for node in source.body
        if isinstance(node, (ast.Import, ast.ImportFrom, ast.FunctionDef))
    ]
    # Exclude both queue functions even from the private helper namespace.
    definitions = [
        node
        for node in definitions
        if not isinstance(node, ast.FunctionDef) or node.name not in {"main", "_claim_request"}
    ]
    namespace: dict[str, Any] = {"__name__": "_marvd_v3_native_helpers", "__file__": str(path)}
    exec(compile(ast.Module(body=definitions, type_ignores=[]), str(path), "exec"), namespace)
    root = Path(config["state_root"])
    namespace.update(
        {
            "PROTOCOL_VERSION": 3,
            "API_MODULES": set(NATIVE_MODULES),
            "OPTION_MODULE": "ApiTypes",
            "STATE_ROOT": root,
            "REQUESTS_DIR": root / "queue" / "requests",
            "PROCESSING_DIR": root / "queue" / "processing",
            "RESPONSES_DIR": root / "queue" / "responses",
            "CALLBACKS_DIR": root / "callbacks-v3",
            "FAILED_DIR": root / "queue" / "quarantine",
            "SECRET_PATH": Path(config["secret_ref"][5:]),
            "MAX_REQUEST_BYTES": MAX_REQUEST_BYTES,
            "_canonical": canonical_bytes,
        }
    )
    # Only this private definition namespace uses the instrumented import port.
    # Neither importlib nor any SDK module in the MD process is monkeypatched.
    namespace["importlib"] = _native_instrumentation.ImportPort()
    namespace["_import"] = _native_import
    namespace["_V3_NATIVE_IMPORT_PORT"] = _native_import
    return namespace


def _runtime_manifest(helpers: dict[str, Any]) -> dict[str, Any]:
    # Legacy _probe_runtime constructs every ApiTypes class; v3 never does that.
    modules = {}
    for name in sorted(NATIVE_MODULES):
        try:
            modules[name] = {"available": True, "functions": helpers["_public_functions"](name)}
        except (ImportError, AttributeError):
            modules[name] = {"available": False, "functions": []}
    observed_build = helpers["V3_MD_BUILD"]
    build_text = observed_build["value"]
    if observed_build["observed"]:
        build_text = (
            build_text
            if isinstance(build_text, str)
            else canonical_bytes(build_text).decode("utf-8")
        )
    else:
        build_text = ""  # Insufficient identity intentionally keeps contracts unresolved.
    from .adapters.project import ZPRJ_FIELDS
    from .presets.export_profiles import CACHE_EXPORT_FIELD_TYPES, EXPORT_FIELD_TYPES
    from .shared.import_options import FBX_IMPORT_FIELD_TYPES, OPTIONAL_IMPORT_FIELD_TYPES

    option_types = []
    try:
        api_types = _native_import("ApiTypes")
    except ImportError:
        api_types = None
    # Only two reviewed, needed option constructors and their documented fields.
    # Read class descriptor names without invoking unknown getters. Only the
    # documented fields below are read from the constructed option object.
    for type_name, field_types in (
        ("ImportZPRJOption", ZPRJ_FIELDS),
        (
            "ImportExportOption",
            {
                **EXPORT_FIELD_TYPES,
                **CACHE_EXPORT_FIELD_TYPES,
                **FBX_IMPORT_FIELD_TYPES,
                **OPTIONAL_IMPORT_FIELD_TYPES,
            },
        ),
    ):
        fields, members, error = [], [], None
        try:
            constructor = getattr(api_types, type_name)
            members = [
                {"name": name, "descriptor_kind": type(descriptor).__name__}
                for name, descriptor in sorted(vars(constructor).items())
                if not name.startswith('_')
            ]
            if len(members) > 1024:
                raise ValueError('OPTION_DESCRIPTOR_INVENTORY_LIMIT')
            option = _native_instrumentation.invoke(constructor)
            for field_name, documented_type in field_types.items():
                observation = {
                    "name": field_name,
                    "documented_type": documented_type,
                    "default_observed": False,
                }
                try:
                    value = _native_instrumentation.field_get(option, field_name)
                    observation["runtime_type"] = type(value).__name__
                    if type(value) in (str, int, float, bool) or value is None:
                        canonical_bytes(value)
                        observation.update(value=value, default_observed=True)
                except Exception as exception:
                    observation["error"] = type(exception).__name__
                fields.append(observation)
        except Exception as exception:
            error = type(exception).__name__
        option_types.append(
            {"name": type_name, "fields": fields, "members": members, "error": error}
        )
    # Documentation-only probe for the USD option types. The reviewed pair above is
    # constructed because its fields are documented; an undocumented option type is never
    # constructed or guessed - only its availability and its own docstring are recorded.
    usd_option_probe = []
    for type_name in ("ImportUSDOption", "ExportUSDOption"):
        probe = {
            "name": type_name,
            "present": False,
            "constructor_called": False,
            "runtime_kind": None,
            "doc": None,
            "members": [],
            "instance_fields_read": False,
            "error": None,
        }
        try:
            candidate = getattr(api_types, type_name)
            probe["present"] = True
            probe["runtime_kind"] = type(candidate).__name__
            doc = getattr(candidate, "__doc__", None)
            if isinstance(doc, str):
                probe["doc"] = doc[:4096]
            # Class dictionary only, exactly like the reviewed internal-shape metadata
            # reader: never construct the type and never read instance fields.
            members = type.__getattribute__(candidate, "__dict__")
            fields = []
            for key, member in members.items():
                if key.startswith("_"):
                    continue
                if len(fields) >= 128:
                    raise ValueError("USD_OPTION_MEMBER_LIMIT")
                member_doc = (
                    object.__getattribute__(member, "__doc__") if type(member) is property else None
                )
                fields.append(
                    {
                        "name": key,
                        "descriptor_kind": type(member).__name__,
                        "doc": member_doc[:2048] if type(member_doc) is str else None,
                    }
                )
            probe["members"] = sorted(fields, key=lambda row: row["name"])
            # Construct exactly the reviewed type and read only observed members.
            # Constructors and native property descriptors use the active counter.
            if probe["members"]:
                option = _native_instrumentation.invoke(candidate)
                probe["constructor_called"] = True
                probe["instance_fields_read"] = True
                observed = []
                for member in probe["members"]:
                    entry = {
                        "name": member["name"],
                        "descriptor_kind": member["descriptor_kind"],
                        "runtime_type": None,
                        "default_observed": False,
                        "value": None,
                        "error": None,
                    }
                    try:
                        value = _native_instrumentation.field_get(option, member["name"])
                        entry["runtime_type"] = type(value).__name__
                        if type(value) in (str, int, float, bool) or value is None:
                            canonical_bytes(value)
                            entry.update(
                                value=value if type(value) is str else value, default_observed=True
                            )
                    except Exception as exception:
                        entry["error"] = type(exception).__name__
                    observed.append(entry)
                probe["observed_fields"] = observed
        except AttributeError:
            probe["error"] = "AttributeError"
        except Exception as exception:
            probe["error"] = type(exception).__name__
        usd_option_probe.append(probe)
    return {
        "protocol_version": 3,
        "native_call_budget_contract": NATIVE_BUDGET_CONTRACT,
        "native_call_budget_scope_contract": "native_session_parent_v1",
        "native_call_budget_unsupported_routes": ["callback_contract"],
        "native_call_budget_bounded_postcondition_adapters": sorted(_NATIVE_READBACK_BOUNDS),
        "native_call_budget_unsupported_mutation_routes": [
            "workflow_except_save_project_checkpoint",
            "postcondition_without_source_native_tail_bound",
        ],
        "native_call_budget_entry_scope": (
            'python_to_sdk_calls_constructors_and_native_option_descriptors'
        ),
        "state_root": str(helpers["STATE_ROOT"]),
        "md_build": build_text,
        "build_source_contract": _build_qualification.source_contract(),
        "md_build_source": observed_build["source"],
        "python_abi": str(sysconfig.get_config_var("SOABI") or sys.implementation.cache_tag or ""),
        "plugin_hash": helpers["V3_PLUGIN_CODE_HASH"],
        "scene": helpers["_scene_snapshot"](),
        "modules": modules,
        "option_types": option_types,
        "option_probe_scope": "two_reviewed_types_class_descriptors_and_explicit_field_values",
        "usd_option_probe": usd_option_probe,
        "usd_option_probe_scope": (
            "availability_descriptors_and_reviewed_ExportUSDOption_default_values"
        ),
    }


def _field_validator(
    kind: str,
    *,
    registered_types: dict[str, type] | None = None,
    registered_enums: dict[str, type] | None = None,
):
    expected = {"bool": bool, "int": int, "float": float, "str": str, "list": list}
    if kind in expected:
        target = expected[kind]

        def validate_scalar(value: Any) -> None:
            if type(value) is not target:
                raise ValueError("OPTION_FIELD_TYPE_MISMATCH")
            if target is list:
                allowed_objs = tuple((registered_types or {}).values()) + tuple(
                    (registered_enums or {}).values()
                )
                for item in value:
                    if allowed_objs and type(item) in allowed_objs:
                        continue
                    canonical_bytes(item)
                return
            canonical_bytes(value)

        return validate_scalar
    if kind.startswith("list[") and kind.endswith("]"):
        inner_kind = kind[5:-1].strip()
        elem_validator = _field_validator(
            inner_kind,
            registered_types=registered_types,
            registered_enums=registered_enums,
        )

        def validate_typed_list(value: Any) -> None:
            if type(value) is not list:
                raise ValueError("OPTION_FIELD_TYPE_MISMATCH")
            for item in value:
                elem_validator(item)

        return validate_typed_list
    if registered_types and kind in registered_types:
        nested_type = registered_types[kind]

        def validate_nested(value: Any) -> None:
            if (
                type(value) is dict
                and value.get("$codec") == "native"
                and value.get("type") == kind
            ):
                canonical_bytes(value)
                return
            if type(value) is not nested_type:
                raise ValueError("OPTION_FIELD_TYPE_MISMATCH")

        return validate_nested
    if registered_enums and kind in registered_enums:
        enum_type = registered_enums[kind]

        def validate_enum(value: Any) -> None:
            if type(value) is dict and value.get("$codec") == "enum" and value.get("type") == kind:
                canonical_bytes(value)
                return
            if type(value) is not enum_type:
                raise ValueError("OPTION_FIELD_TYPE_MISMATCH")

        return validate_enum
    raise ValueError("OPTION_FIELD_CONTRACT_UNRESOLVED")


def _native_codec(binding: dict[str, Any]) -> NativeCodec:
    option_specs = binding.get("option_fields", {})
    enum_specs = binding.get("enum_types", {})
    if not option_specs and not enum_specs:
        return NativeCodec()
    module = _native_import("ApiTypes")
    registered_enums: dict[str, type] = {}
    enum_regs: list[NativeEnum] = []
    for enum_name, allowed_members in enum_specs.items():
        if (
            not isinstance(enum_name, str)
            or not enum_name.isidentifier()
            or enum_name.startswith("_")
        ):
            raise ValueError("OPTION_ENUM_NOT_ALLOWED")
        native_enum = getattr(module, enum_name, None)
        members = getattr(native_enum, "__members__", None)
        if not isinstance(native_enum, type) or not hasattr(members, "items"):
            raise ValueError("OPTION_ENUM_UNAVAILABLE")
        if allowed_members is not None:
            if not isinstance(allowed_members, (list, tuple)) or any(
                not isinstance(m, str) or m not in members for m in allowed_members
            ):
                raise ValueError("OPTION_ENUM_MEMBERS_INVALID")
            filtered = {m: members[m] for m in allowed_members}
        else:
            filtered = dict(members.items())
        registered_enums[enum_name] = native_enum
        enum_regs.append(NativeEnum(enum_name, native_enum, filtered))

    registered_types: dict[str, type] = {}
    for type_name, fields in option_specs.items():
        if (
            not isinstance(type_name, str)
            or not type_name.isidentifier()
            or type_name.startswith("_")
        ):
            raise ValueError("OPTION_TYPE_NOT_ALLOWED")
        if not isinstance(fields, dict):
            raise ValueError("OPTION_FIELDS_INVALID")
        native_type = getattr(module, type_name, None)
        if not isinstance(native_type, type):
            raise ValueError("OPTION_TYPE_UNAVAILABLE")
        registered_types[type_name] = native_type

    registrations: list[NativeType] = []
    for type_name, fields in option_specs.items():
        native_type = registered_types[type_name]
        approved_fields = []
        for name, kind in fields.items():
            if not isinstance(name, str) or not name.isidentifier() or name.startswith("_"):
                raise ValueError("OPTION_FIELD_NOT_ALLOWED")
            approved_fields.append(
                NativeField(
                    name,
                    lambda value, field=name: _native_instrumentation.field_get(value, field),
                    _field_validator(
                        kind,
                        registered_types=registered_types,
                        registered_enums=registered_enums,
                    ),
                    lambda value, item, field=name: _native_instrumentation.field_set(
                        value, field, item
                    ),
                )
            )
        registrations.append(
            NativeType(
                type_name,
                native_type,
                tuple(approved_fields),
                lambda native_type=native_type: _native_instrumentation.invoke(native_type),
            )
        )
    return NativeCodec(tuple(registrations), tuple(enum_regs))


def _argument_wire(value: Any) -> Any:
    """Map plain JSON containers to NativeCodec's unambiguous envelope format."""
    if isinstance(value, list):
        return [_argument_wire(child) for child in value]
    if not isinstance(value, dict):
        return value
    if "$type" in value or "$repr" in value:
        raise ValueError("LEGACY_OPTION_ENCODING_REJECTED")
    if "$codec" in value:
        return value  # NativeCodec validates the entire tree before constructing.
    return {
        "$codec": "map",
        "items": [[key, _argument_wire(child)] for key, child in value.items()],
    }


def _binding(request: dict[str, Any], bindings: dict[str, Any], profile: str) -> dict[str, Any]:
    operation = request["operation"]
    binding = bindings.get(operation["capability_id"])
    if not isinstance(binding, dict) or binding.get("profile_id") != profile:
        raise ValueError("CAPABILITY_NOT_APPROVED")
    if binding.get("contract_sha256") != request["contract_sha256"]:
        raise ValueError("CONTRACT_HASH_MISMATCH")
    if any(
        binding.get(key) != operation[key] for key in ("kind", "module", "function", "workflow")
    ):
        raise ValueError("CAPABILITY_ROUTE_MISMATCH")
    effects = binding.get("effects")
    if (
        not isinstance(effects, list)
        or not effects
        or not set(effects)
        <= {
            "scene_read",
            "scene_write",
            "file_write",
            "destructive",
            "external",
        }
    ):
        raise ValueError("EFFECT_CONTRACT_UNRESOLVED")
    if (
        is_scene_replacing_pattern_api(operation.get("module"), operation.get("function"))
        and "destructive" not in effects
    ):
        # Historical profiles described these as ordinary setters. Reject that
        # stale contract before argument constructors, snapshots or any SDK read.
        raise ValueError("SCENE_REPLACEMENT_DESTRUCTIVE_EFFECT_REQUIRED")
    if binding.get("return_rule") not in {
        "GetterValue",
        "BooleanSuccess",
        "JSONStatusSuccess",
        "JsonSuccessPayload",
        "SeamlineResultCode",
        "ZeroSuccess",
        "NonNegativeIndex",
        "NonEmptyPath",
        "ArtifactSet",
        "NestedPathList",
        "VoidReadback",
    }:
        raise ValueError("RETURN_CONTRACT_UNRESOLVED")
    if operation["kind"] == "api" and operation["module"] not in NATIVE_MODULES:
        raise ValueError("NATIVE_MODULE_NOT_ALLOWED")
    if operation["kind"] == "workflow":
        external_callback = operation["workflow"] in {
            "rest_callback_request",
            "rest_callback_multi_request",
        }
        if external_callback:
            from .external_plugin import callback_contract

            callback_contract(binding)
            if "external" not in effects:
                raise ValueError("WORKFLOW_EFFECT_CONTRACT_MISMATCH")
        elif operation["workflow"] not in SAFE_LEGACY_WORKFLOWS | {
            "runtime_manifest",
            "internal_shape_records",
            "qt_snapshot",
            "qt_animation_state",
            "qt_action_state",
            "qt_object_meta",
            "qt_retopology",
        }:
            raise ValueError("WORKFLOW_ADAPTER_NOT_REVIEWED")
        if operation["args"]:
            raise ValueError("WORKFLOW_POSITIONAL_ARGUMENTS_NOT_SUPPORTED")
        if operation["workflow"] in {
            "runtime_manifest",
            "scene_info",
            "list_patterns",
            "list_fabrics",
            "internal_shape_records",
            "qt_snapshot",
            "qt_animation_state",
            "qt_action_state",
            "qt_object_meta",
        }:
            if set(effects) != {"scene_read"}:
                raise ValueError("WORKFLOW_EFFECT_CONTRACT_MISMATCH")
        elif operation['workflow'] == 'qt_retopology':
            if set(effects) != {'scene_read', 'scene_write'}:
                raise ValueError('WORKFLOW_EFFECT_CONTRACT_MISMATCH')
        elif not external_callback and "file_write" not in effects:
            raise ValueError("WORKFLOW_EFFECT_CONTRACT_MISMATCH")
    return binding


def _validate_bound_arguments(operation: dict[str, Any], binding: dict[str, Any]) -> None:
    if operation["kind"] != "api":
        allowed = {
            "runtime_manifest": set(),
            "scene_info": set(),
            "list_fabrics": set(),
            "list_patterns": {"details"},
            "save_project": {"path", "thumbnail"},
            "checkpoint": {"path", "thumbnail"},
            "internal_shape_records": {"query_index"},
            "qt_snapshot": {"offset", "limit", "query"},
            "qt_animation_state": set(),
            "qt_action_state": {"object_name"},
            "qt_object_meta": {"object_name"},
            "qt_retopology": {"pattern_index", "pattern_indices", "polygon_count", "inspect_only"},
        }[operation["workflow"]]
        kwargs = operation["kwargs"]
        if operation["args"] or set(kwargs) - allowed:
            raise ValueError("WORKFLOW_ARGUMENT_INVALID")
        for flag in ("details", "thumbnail"):
            if flag in kwargs and type(kwargs[flag]) is not bool:
                raise ValueError("WORKFLOW_ARGUMENT_INVALID")
        if operation["workflow"] in {"save_project", "checkpoint"} and (
            type(kwargs.get("path")) is not str or not kwargs["path"]
        ):
            raise ValueError("WORKFLOW_ARGUMENT_INVALID")
        if operation['workflow'] == 'internal_shape_records' and (
            type(kwargs.get('query_index')) is not int or not 0 <= kwargs['query_index'] < 16384
        ):
            raise ValueError('INTERNAL_SHAPE_QUERY_CONTEXT_UNQUALIFIED')
        if operation['workflow'] in {'qt_action_state', 'qt_object_meta'} and (
            type(kwargs.get('object_name')) is not str
            or not kwargs['object_name']
            or len(kwargs['object_name']) > 128
        ):
            raise ValueError('QT_ACTION_OBJECT_NAME_INVALID')
        if operation['workflow'] == 'qt_snapshot' and (
            type(kwargs.get('offset', 0)) is not int
            or kwargs.get('offset', 0) < 0
            or type(kwargs.get('limit', 512)) is not int
            or not 1 <= kwargs.get('limit', 512) <= 1024
            or type(kwargs.get('query', '')) is not str
            or len(kwargs.get('query', '')) > 128
        ):
            raise ValueError('QT_SNAPSHOT_PAGE_INVALID')
        if operation['workflow'] == 'qt_retopology':
            from .qt_native_operations import retopology_indices

            retopology_indices(kwargs)
            if (
                type(kwargs.get('polygon_count')) is not int
                or not 1 <= kwargs['polygon_count'] <= 100000
                or type(kwargs.get('inspect_only', False)) is not bool
            ):
                raise ValueError('QT_RETOPOLOGY_ARGUMENT_INVALID')
        return
    signature = parse_signature(binding.get("signature", ""))
    if signature.status != "parsed" or signature.name != operation["function"]:
        raise ValueError("SIGNATURE_CONTRACT_UNRESOLVED")
    positional = [
        parameter for parameter in signature.parameters if parameter.kind != "keyword_only"
    ]
    args, kwargs = operation["args"], operation["kwargs"]
    if len(args) > len(positional):
        raise ValueError("ARGUMENT_ARITY_MISMATCH")
    values = {parameter.name: value for parameter, value in zip(positional, args, strict=False)}
    by_name = {parameter.name: parameter for parameter in signature.parameters}
    for name, value in kwargs.items():
        if name not in by_name or name in values or by_name[name].kind == "positional_only":
            raise ValueError("ARGUMENT_NAME_MISMATCH")
        values[name] = value
    for parameter in signature.parameters:
        if parameter.name not in values:
            if parameter.default_raw is None:
                raise ValueError("ARGUMENT_REQUIRED")
            continue
        validate_type(
            values[parameter.name],
            parameter.type,
            tuple(binding.get("option_fields", {})) + tuple(binding.get("enum_types", {})),
        )
    for raw in binding.get("validators", []):
        validator = ArgumentValidator(**raw)
        if validator.argument in values:
            validator.validate(values[validator.argument])


def _prepare_call(request: dict[str, Any], binding: dict[str, Any], helpers: dict[str, Any]):
    operation = request["operation"]
    _validate_bound_arguments(operation, binding)
    codec = _native_codec(binding)
    # Validate both trees together, before any approved constructor runs.
    decoded = codec.decode(
        _argument_wire({"args": operation["args"], "kwargs": operation["kwargs"]})
    )
    args, kwargs = decoded["args"], decoded["kwargs"]
    if operation["kind"] == "api":
        module = _native_import(operation["module"])
        function = getattr(module, operation["function"], None)
        if not callable(function):
            raise ValueError("NATIVE_BINDING_UNAVAILABLE")
        if (
            operation['capability_id'] == 'api.import_api.ImportFBXW'
            and binding.get('info_dialog_policy') == 'bind_pose_generated_notice_v1'
        ):
            from .qt_native_operations import prepare_fbx_import_call

            module = helpers.get('V3_QT_OBSERVATION')
            if module is None:
                raise ValueError('QT_OBSERVATION_REQUIRED_FOR_FBX_NOTICE')
            return prepare_fbx_import_call(
                module, lambda: function(*args, **kwargs), request['request_id']
            ), codec
        # Call exactly the approved function once, without legacy TypeError retry.
        return lambda: function(*args, **kwargs), codec
    workflow = operation["workflow"]
    if workflow == 'qt_retopology':
        from .qt_native_operations import prepare_retopology

        module = helpers.get('V3_QT_OBSERVATION')
        if module is None:
            raise ValueError(helpers.get('V3_QT_UNAVAILABLE') or 'QT_OBSERVATION_UNAVAILABLE')
        return prepare_retopology(module, kwargs, binding, load_module=_native_import), codec
    if workflow == "runtime_manifest":
        if kwargs:
            raise ValueError("PROBE_ARGUMENTS_NOT_ALLOWED")
        return lambda: _runtime_manifest(helpers), codec
    if workflow in {"qt_snapshot", "qt_animation_state", "qt_action_state", "qt_object_meta"}:
        module = helpers.get("V3_QT_OBSERVATION")
        if module is None:
            raise ValueError(helpers.get("V3_QT_UNAVAILABLE") or "QT_OBSERVATION_UNAVAILABLE")
        getter = {
            "qt_snapshot": module.GetQtSnapshot,
            "qt_animation_state": module.GetAnimationState,
            "qt_action_state": module.GetActionState,
            "qt_object_meta": module.GetObjectMeta,
        }[workflow]
        return lambda: getter(**kwargs), codec
    if workflow == 'internal_shape_records':
        from .shared.internal_shape import approved_internal_records

        getter = _native_import('utility_api').GetInternalShapeInformation

        def read_records():
            index = kwargs['query_index']
            count = _native_import('pattern_api').GetPatternCount()
            if type(count) is not int or not index < count:
                raise ValueError('INTERNAL_RECORD_PATTERN_TARGET_STALE')
            result = approved_internal_records(getter(index))
            return {
                **result,
                'query_index': index,
                'query_index_role': 'pattern_index',
                'query_index_role_verified': False,
                'query_role_evidence': 'internal-shape-b0797f35-3597-442e-abe2-ee4b0aab6370',
            }

        return read_records, codec
    return lambda: helpers["_workflow"](workflow, kwargs), codec


def _argument(operation: dict[str, Any], position: int, name: str) -> Any:
    args, kwargs = operation["args"], operation["kwargs"]
    if position < len(args):
        if name in kwargs:
            raise ValueError("DUPLICATE_ARGUMENT")
        return args[position]
    if name not in kwargs:
        raise ValueError("READBACK_ARGUMENT_MISSING")
    return kwargs[name]


def _prepare_postcondition(
    operation: dict[str, Any],
    binding: dict[str, Any],
    config: dict[str, Any],
    execution_guard: dict | None = None,
    helpers: dict | None = None,
):
    """Resolve a small reviewed readback before mutation; never dynamic import paths.

    Returned callable runs immediately after the same native call, before the final
    receipt releases the coordinator. Unsupported scopes are rejected beforehand.
    """
    if is_scene_replacing_pattern_api(operation.get("module"), operation.get("function")):
        # No installed source observer proves new scene content/3D/material state.
        # A stale count/name/path adapter must never run as replacement proof.
        return None
    required = binding.get("required_postconditions", [])
    adapter = binding.get("postcondition_adapter")
    project_api = (operation["kind"], operation.get("module"), operation.get("function")) == (
        "api",
        "export_api",
        "ExportZPrjW",
    )
    if (
        adapter is None
        and project_api
        and "fresh_project_artifact" in required
        and not set(required) - {"fresh_project_artifact", "active_document_observed"}
    ):
        adapter = "fresh_project_artifact"
    if adapter is None and len(required) == 1:
        adapter = required[0]
    if adapter is None:
        return None
    qualification = binding.get("simulation_build_qualification")
    if qualification is not None and (
        not qualification.get("executable_sha256")
        or qualification["executable_sha256"] != (helpers or {}).get("V3_EXECUTABLE_IDENTITY")
    ):
        raise ValueError("SIMULATION_CONTROL_EXECUTABLE_MISMATCH")
    if adapter == 'cpu_simulation_quality_matches':
        if (operation['kind'], operation['module'], operation['function']) != (
            'api',
            'utility_api',
            'SetSimulationQuality',
        ):
            raise ValueError('READBACK_CONTRACT_MISMATCH')
        quality = _argument(operation, 0, 'arg0')
        mode = _argument(operation, 1, 'arg1')
        if (
            type(quality) is not int
            or quality not in (0, 1, 2)
            or (qualification is not None and quality != 0)
            or type(mode) is not int
            or mode != 0
        ):
            raise ValueError('SIMULATION_QUALITY_CPU_SCOPE_REQUIRED')
        getter = getattr(_native_import('utility_api'), 'GetSimulationQuality', None)
        if not callable(getter):
            raise ValueError('SIMULATION_QUALITY_READBACK_UNAVAILABLE')

        def observed_quality():
            pair = getter()
            if (
                type(pair) not in (tuple, list)
                or len(pair) != 2
                or any(type(value) is not int for value in pair)
            ):
                raise ValueError('SIMULATION_QUALITY_READBACK_UNAVAILABLE')
            return list(pair)

        before = observed_quality()

        def quality_readback(value):
            after = observed_quality()
            return {
                'matched': value is None and after == [quality, mode],
                'changed': after != before,
                'observation': {
                    'adapter': adapter,
                    'requested': [quality, mode],
                    'before': before,
                    'after': after,
                    'scope': 'same-call CPU quality/mode tuple only',
                    'settling_verified': False,
                    'gpu_verified': False,
                },
                'artifacts': [],
            }

        return quality_readback
    if adapter == 'qt_recording_mode_matches':
        if (operation['kind'], operation['module'], operation['function']) != (
            'api',
            'utility_api',
            'SetAnimationRecording',
        ):
            raise ValueError('READBACK_CONTRACT_MISMATCH')
        expected = _argument(operation, 0, 'arg0')
        module = (helpers or {}).get('V3_QT_OBSERVATION')
        if type(expected) is not bool or module is None:
            raise ValueError('QT_RECORDING_OBSERVER_UNAVAILABLE')
        before = module.GetAnimationState()

        def recording_readback(value):
            after = module.GetAnimationState()
            action = after.get('controls', {}).get('record', {})
            matched = (
                value is None
                and after.get('available') is True
                and after.get('recording_armed') is expected
                and action.get('object_name') == 'action_RecordAnimation'
                and action.get('parent_object_name') == 'CLO'
                and action.get('class_name') == 'QAction'
            )
            return {
                'matched': matched,
                'changed': before.get('recording_armed') != after.get('recording_armed'),
                'observation': {
                    'adapter': adapter,
                    'requested_mode': expected,
                    'recording_mode': after.get('recording_armed') if matched else None,
                    'scope': 'SetAnimationRecording mode plus same-call QAction readback',
                    'solver_running_observed': False,
                    'qt': after,
                },
                'artifacts': [],
            }

        return recording_readback
    if adapter == 'qt_route_completed':
        if operation['kind'] != 'workflow' or operation['workflow'] != 'qt_retopology':
            raise ValueError('READBACK_CONTRACT_MISMATCH')
        from .qt_native_operations import route_readback

        def retopology_readback(value):
            if type(value) is not dict or value.get('inspect_only') is not operation['kwargs'].get(
                'inspect_only', False
            ):
                raise ValueError('READBACK_CONTRACT_MISMATCH')
            return route_readback(value)

        return retopology_readback
    if adapter == 'fabric_material_properties_changed':
        from .shared.fabric_readback import prepare_replace_readback

        return prepare_replace_readback(operation, execution_guard, _native_import)
    if adapter == 'pattern_point_absolute_moved':
        from .shared.pattern_dimension import prepare_point_move

        return prepare_point_move(operation, execution_guard, _native_import)
    from .shared.advanced_primitives import ADAPTERS, prepare_advanced_readback

    if adapter in ADAPTERS:
        return prepare_advanced_readback(operation, adapter, _native_import)
    if adapter == 'arrangement_position_matches':
        if (operation['kind'], operation['module'], operation['function']) != (
            'api',
            'pattern_api',
            'SetArrangementPosition',
        ):
            raise ValueError('READBACK_CONTRACT_MISMATCH')
        module = _native_import('pattern_api')
        index = _argument(operation, 0, 'arg0')
        keys = ('ArrangementOffsetX', 'ArrangementOffsetY', 'ArrangementOffsetZ')
        expected = [_argument(operation, i + 1, 'arg' + str(i + 1)) for i in range(3)]
        before, count = module.GetArrangementOfPattern(index), module.GetPatternCount()
        if type(before) is not dict or not all(k in before for k in keys):
            raise ValueError('PATTERN_ARRANGEMENT_SCHEMA_CHANGED')

        def readback(value):
            after = module.GetArrangementOfPattern(index)
            matched = (
                type(after) is dict
                and all(k in after for k in keys)
                and all(after.get(k) == value for k, value in before.items() if k not in keys)
                and all(
                    float(after[k]) == wanted for k, wanted in zip(keys, expected, strict=False)
                )
            )
            return {
                'matched': value is None and matched and module.GetPatternCount() == count,
                'changed': after != before,
                'artifacts': [],
                'observation': {
                    'adapter': adapter,
                    'pattern_index': index,
                    'before': before,
                    'after': after,
                    'world_position_verified': False,
                    'collision_verified': False,
                },
            }

        return readback
    if adapter == 'arrangement_selection_observed':
        if (operation['kind'], operation['module'], operation['function']) != (
            'api',
            'pattern_api',
            'SetArrangement',
        ):
            raise ValueError('READBACK_CONTRACT_MISMATCH')
        from .shared.arrangement import FIELDS, select_arrangement

        module = _native_import('pattern_api')
        pattern_index, point_index = (
            _argument(operation, 0, 'arg0'),
            _argument(operation, 1, 'arg1'),
        )
        selected = (execution_guard or {}).get('arrangement', {})
        catalog = module.GetArrangementList()
        point = select_arrangement(catalog, index=point_index, name=selected.get('name'))
        before = module.GetArrangementOfPattern(pattern_index)
        if type(before) is not dict or set(before) != FIELDS - {'ArrangementIndex'}:
            raise ValueError('PATTERN_ARRANGEMENT_SCHEMA_CHANGED')
        count = module.GetPatternCount()

        def readback(value):
            after = module.GetArrangementOfPattern(pattern_index)
            valid = (
                type(after) is dict
                and set(after) == FIELDS - {'ArrangementIndex'}
                and after.get('ArrangementName') == point['ArrangementName']
            )
            return {
                'matched': value is None
                and valid
                and module.GetPatternCount() == count
                and digest(module.GetArrangementList()) == digest(catalog),
                'changed': after != before,
                'observation': {
                    'adapter': adapter,
                    'pattern_index': pattern_index,
                    'selected_point': point,
                    'before': before,
                    'after': after,
                    'verification_scope': 'native arrangement association only',
                    'world_position_verified': False,
                    'collision_verified': False,
                },
                'artifacts': [],
            }

        return readback
    if adapter in {
        'avatar_import_observed',
        'motion_avatar_import_observed',
        'static_obj_avatar_import_observed',
    }:
        function = (
            'ImportOBJW'
            if adapter == 'static_obj_avatar_import_observed'
            else 'ImportFBXW'
            if adapter == 'motion_avatar_import_observed'
            else 'ImportAvatar'
        )
        if (operation['kind'], operation['module'], operation['function']) != (
            'api',
            'import_api',
            function,
        ):
            raise ValueError('READBACK_CONTRACT_MISMATCH')
        if adapter == 'static_obj_avatar_import_observed':
            option = _argument(operation, 1, '_options')
            fields = option.get('fields') if isinstance(option, dict) else None
            if (
                not isinstance(fields, dict)
                or fields.get('ImportObjectType') != 0
                or fields.get('bAdd') is not True
                or fields.get('bAutoTranslate') is not False
                or fields.get('bMoveGarment') is not False
                or [fields.get('axis' + axis) for axis in 'XYZ'] != [0, 1, 2]
                or any(fields.get('bInvert' + axis) is not False for axis in 'XYZ')
                or any(
                    fields[name] is not False
                    for name in (
                        'bAddArrangementPoints',
                        'bCreateAvatarJointAnimation',
                        'bCreateAvatarCacheAnimation',
                        'bCreateAvatarBlendShapeAnimation',
                        'bCreateClothCacheAnimation',
                        'bAutoCreateFittingSuit',
                    )
                    if name in fields
                )
            ):
                raise ValueError('STATIC_OBJ_IMPORT_OPTIONS_INVALID')
        exports = _native_import('export_api')
        patterns = _native_import('pattern_api')
        if exports.GetAvatarCount() != 0:
            raise ValueError('AVATAR_IMPORT_REQUIRES_EMPTY_AVATAR_SCENE')
        pattern_count = patterns.GetPatternCount()

        def readback(value):
            avatars = exports.GetAvatarCount()
            after_patterns = patterns.GetPatternCount()
            return {
                'matched': value is True
                and type(avatars) is int
                and avatars == 1
                and after_patterns == pattern_count,
                'changed': avatars != 0 or after_patterns != pattern_count,
                'observation': {
                    'adapter': adapter,
                    'avatar_count': avatars,
                    'patterns_before': pattern_count,
                    'patterns_after': after_patterns,
                    'verification_scope': 'one avatar present and pattern count preserved',
                    'placement_verified': False,
                    'fit_verified': False,
                    'geometry_verified': False,
                    'import_notice': (
                        getattr(
                            helpers.get('V3_QT_OBSERVATION')._observer, 'last_import_notice', None
                        )
                        if adapter == 'motion_avatar_import_observed'
                        and helpers.get('V3_QT_OBSERVATION') is not None
                        else None
                    ),
                },
                'artifacts': [],
            }

        return readback
    if adapter == 'garment_import_observed':
        if (operation['kind'], operation['module'], operation['function']) != (
            'api',
            'import_api',
            'ImportZpac',
        ):
            raise ValueError('READBACK_CONTRACT_MISMATCH')
        patterns = _native_import('pattern_api')
        exports = _native_import('export_api')
        utility = _native_import('utility_api')
        getter = getattr(utility, 'GetProjectFilePathW', None) or getattr(
            utility, 'GetProjectFilePath', None
        )
        if not callable(getter):
            raise ValueError('GARMENT_PROJECT_PATH_READBACK_UNAVAILABLE')
        before_path = getter()
        before_patterns, before_avatars = patterns.GetPatternCount(), exports.GetAvatarCount()
        if type(before_path) is not str:
            raise ValueError('GARMENT_PROJECT_PATH_READBACK_UNAVAILABLE')
        if (
            type(before_patterns) is not int
            or before_patterns != 0
            or type(before_avatars) is not int
            or before_avatars != 0
        ):
            raise ValueError('GARMENT_IMPORT_REQUIRES_EMPTY_SCENE')

        def readback(value):
            count = patterns.GetPatternCount()
            avatars = exports.GetAvatarCount()
            active_path = getter()
            groups = patterns.GetSeamlinePairGroupCount()
            raw = patterns.GetAllStitchProperty()
            return {
                'matched': (
                    value is True
                    and type(count) is int
                    and count > 0
                    and type(avatars) is int
                    and avatars == 0
                    and type(active_path) is str
                ),
                'changed': count != 0 or avatars != 0,
                'observation': {
                    'adapter': adapter,
                    'pattern_count': count,
                    'avatar_count': avatars,
                    'previous_path': before_path,
                    'active_path': active_path,
                    'previous_pattern_count': before_patterns,
                    'previous_avatar_count': before_avatars,
                    'path_observed_in_native_call': True,
                    'seam_group_count': groups,
                    'raw_stitch_properties': raw,
                    'sewing_relations_verified': False,
                    'geometry_verified': False,
                },
                'artifacts': [],
            }

        return readback
    if adapter == 'internal_shape_geometry_delta':
        if (operation['kind'], operation['module'], operation['function']) != (
            'api',
            'pattern_api',
            'CreateInternalShapeWithPoints',
        ):
            raise ValueError('READBACK_CONTRACT_MISMATCH')
        from .shared.internal_shape import (
            approved_line_schema,
            children,
            creation_delta,
            indexed_pattern,
            returned_type_metadata,
        )

        pattern_index = _argument(operation, 0, 'arg0')
        points = NativeCodec().decode(_argument_wire(_argument(operation, 1, 'arg1')))
        closed = _argument(operation, 2, 'arg2')
        if (
            type(pattern_index) is not int
            or pattern_index < 0
            or type(closed) is not bool
            or type(points) is not list
            or not (3 if closed else 2) <= len(points) <= 64
        ):
            raise ValueError('INTERNAL_SHAPE_ARGUMENT_INVALID')
        import math

        for point in points:
            if (
                type(point) not in (tuple, list)
                or len(point) != 3
                or type(point[2]) is not int
                or point[2] != 0
                or any(
                    type(v) not in (int, float) or not math.isfinite(v) or abs(v) > 1e9
                    for v in point[:2]
                )
            ):
                raise ValueError('INTERNAL_SHAPE_STRAIGHT_POINTS_REQUIRED')
        getter = _native_import('pattern_api').GetPatternInputInformation
        before = getter(pattern_index)
        children(indexed_pattern(before))

        def readback(value):
            observed = creation_delta(before, getter(pattern_index), points, closed, value)
            # Optional, separately labelled SDK metadata observation. Never read
            # arbitrary returned object properties or turn metadata into geometry.
            try:
                types = _native_import('utility_api').GetInternalShapeInformation(pattern_index)
                observed['observation']['return_type_metadata'] = returned_type_metadata(types)
                try:
                    # Geometry and the metadata getter were reserved before the
                    # primary. DTO properties are optional: inspect their actual
                    # returned count and reserve both reviewed fields per shape
                    # before entering any native property descriptor.
                    counter = _native_instrumentation._ACTIVE.get()
                    if counter is not None:
                        counter.ensure(2 * len(types))
                    observed['observation']['internal_line_schema'] = approved_line_schema(
                        types, field_get=_native_instrumentation.field_get
                    )
                except Exception as error:
                    observed['observation']['internal_line_schema'] = {
                        'available': False,
                        'error_type': type(error).__name__,
                        'reason_code': (
                            'OPTIONAL_INTERNAL_METADATA_BUDGET_UNAVAILABLE'
                            if str(error) == 'NATIVE_CALL_BUDGET_INSUFFICIENT'
                            else 'OPTIONAL_INTERNAL_METADATA_UNAVAILABLE'
                        ),
                        'line_geometry_verified': False,
                    }
            except Exception as error:
                observed['observation']['return_type_metadata'] = {
                    'available': False,
                    'error_type': type(error).__name__,
                    'instance_fields_read': False,
                    'geometry_values_verified': False,
                }
            return observed

        return readback
    if adapter == "pattern_json_exported":
        # Read-only route that writes MD's own pattern JSON into an artifact root; it
        # proves presence only. Whether that JSON carries seam relations is a separate
        # question answered by parsing the file, never assumed here.
        if (operation["kind"], operation["module"], operation["function"]) != (
            "api",
            "pattern_api",
            "ExportPatternJSON",
        ):
            raise ValueError("READBACK_CONTRACT_MISMATCH")
        if set(required) - {"pattern_json_exported"}:
            raise ValueError("READBACK_CONTRACT_MISMATCH")
        from .shared.config_codec import absolute_path

        expected = absolute_path(_argument(operation, 0, "arg0"))
        if expected.suffix.lower() != ".json" or expected.exists():
            raise ValueError("FRESH_PATTERN_JSON_PATH_REQUIRED")
        if not any(Path(root) in expected.parents for root in config["artifact_roots"]):
            raise ValueError("PATTERN_JSON_OUTSIDE_ARTIFACT_ROOT")

        def readback(value):
            present = value is True and expected.is_file() and expected.stat().st_size > 0
            return {
                "matched": present,
                "changed": expected.exists(),
                "observation": {
                    "adapter": adapter,
                    "path": str(expected),
                    "size": expected.stat().st_size if expected.is_file() else None,
                    "seam_relations_verified": False,
                    "content_parsed_here": False,
                },
                "artifacts": [
                    {
                        "path": str(expected),
                        "verification_level": "presence",
                        "sha256": file_digest(expected),
                    }
                ]
                if present
                else [],
            }

        return readback
    if adapter == "seam_pair_group_observed":
        # WP10: the documented bool/group-name conflict is still open, so this same-call
        # readback records the raw return type and proves the group count/name only.
        # Endpoint and direction semantics stay with a separate seam inventory read.
        if (operation["kind"], operation["module"], operation["function"]) != (
            "api",
            "pattern_api",
            "AddSeamlinePairGroup",
        ):
            raise ValueError("READBACK_CONTRACT_MISMATCH")
        if set(required) - {"seam_pair_group_observed"}:
            raise ValueError("READBACK_CONTRACT_MISMATCH")
        module = _native_import("pattern_api")
        count = module.GetSeamlinePairGroupCount
        name = getattr(module, "GetSeamlinePairGroupName", None)
        first_pattern = _argument(operation, 0, "arg0")
        before = count()
        if type(before) is not int or before < 0:
            raise ValueError("SEAM_COUNT_UNOBSERVED")

        def readback(value):
            after = count()
            accepted = value is True or (type(value) is str and bool(value.strip()))
            observed_name = None
            if callable(name) and type(after) is int and after > 0:
                try:
                    observed_name = name(after - 1)
                except Exception:
                    observed_name = None
            return {
                "matched": type(after) is int and after >= before and after >= 1 and accepted,
                "changed": type(after) is int and after != before,
                "observation": {
                    "adapter": adapter,
                    "group_count_before": before,
                    "group_count_after": after,
                    "newest_group_name": observed_name,
                    "returned_type": type(value).__name__,
                    "returned_is_true": value is True,
                    "first_pattern_index": first_pattern,
                    "verification_scope": "seam group count/name readback in the same call",
                    "endpoint_verified": False,
                    "direction_verified": False,
                },
                "artifacts": [],
            }

        return readback
    if adapter in {"created_pattern_index_observed", "added_fabric_index_observed"}:
        pattern = adapter == "created_pattern_index_observed"
        expected_route = (
            ("pattern_api", "CreatePatternWithPoints") if pattern else ("fabric_api", "AddFabric")
        )
        if (operation["module"], operation["function"]) != expected_route:
            raise ValueError("READBACK_CONTRACT_MISMATCH")
        module = _native_import(expected_route[0])
        count = (
            (lambda: module.GetPatternCount())
            if pattern
            else (lambda: module.GetFabricCount(False))
        )
        name = module.GetPatternPieceName if pattern else module.GetFabricName
        before = count()
        if type(before) is not int or before < 0:
            raise ValueError("INDEX_INVENTORY_UNOBSERVED")

        def readback(value):
            after = count()
            valid_index = type(value) is int and type(after) is int and 0 <= value < after
            observed_name = name(value) if valid_index else None
            return {
                "matched": valid_index
                and value >= before
                and after > before
                and type(observed_name) is str,
                "changed": type(after) is int and after != before,
                "observation": {
                    "adapter": adapter,
                    "index": value,
                    "name": observed_name,
                    "count_before": before,
                    "count_after": after,
                    "catalog_scope": "patterns" if pattern else "global_object_browser",
                    "catalog_growth": after - before if type(after) is int else None,
                    "verification_scope": "index_existence_only",
                    "native_topology_verified": False,
                },
                "artifacts": [],
            }

        return readback
    if adapter == "animation_frame_matches":
        getters = {
            "SetStartAnimationFrame": "GetStartAnimationFrame",
            "SetEndAnimationFrame": "GetEndAnimationFrame",
            "SetCurrentAnimationFrame": "GetCurrentAnimationFrame",
            "MoveAnimationFrame": "GetCurrentAnimationFrame",
        }
        if operation["module"] != "utility_api" or operation["function"] not in getters:
            raise ValueError("READBACK_CONTRACT_MISMATCH")
        expected = _argument(operation, 0, "_frame")
        if type(expected) not in (int, float):
            raise ValueError("ANIMATION_FRAME_INVALID")
        getter = getattr(_native_import("utility_api"), getters[operation["function"]])
        before = getter()

        def readback(value):
            after = getter()
            return {
                "matched": type(after) in (int, float) and after == expected,
                "changed": after != before,
                "observation": {"adapter": adapter, "frame": after, "expected": expected},
                "artifacts": [],
            }

        return readback
    if adapter == "cloth_positions_sampled":
        # MD documents GetClothPositions as an output-list getter. The reviewed call still
        # observes the raw return; the sampler re-reads through the same module so the
        # positions themselves become evidence instead of an empty list argument.
        if (operation["kind"], operation["module"], operation["function"]) != (
            "api",
            "utility_api",
            "GetClothPositions",
        ):
            raise ValueError("READBACK_CONTRACT_MISMATCH")
        from .shared.cloth_coordinates import checked_coordinates, full_cloth_observation

        module = _native_import("utility_api")

        def sample():
            buffer: list = []
            module.GetClothPositions(buffer)
            return checked_coordinates(buffer)

        before = sample()

        def readback(value):
            after = sample()
            observation = full_cloth_observation(before, after)
            # Original getter completion semantics remain distinct from stability:
            # an unstable full read is retained, but the host cannot calibrate it.
            return {
                "matched": bool(after) and value is None,
                "changed": after != before,
                "observation": observation,
                "artifacts": [],
            }

        return readback
    if adapter == "animation_layer_recorded":
        # RunAnimationRecording documents that it records an animation over the given frame
        # range. The recorded result is observable: the animation layer range must cover the
        # requested span afterwards. No frame rate, sample continuity or cache content is
        # claimed here.
        if (operation["kind"], operation["module"], operation["function"]) != (
            "api",
            "utility_api",
            "RunAnimationRecording",
        ):
            raise ValueError("READBACK_CONTRACT_MISMATCH")
        start = _argument(operation, 0, "_startFrame")
        end = _argument(operation, 1, "_endFrame")
        if type(start) not in (int, float) or type(end) not in (int, float):
            raise ValueError("ANIMATION_RANGE_INVALID")
        module = _native_import("utility_api")

        def ranges():
            observed = []
            for index in range(16):
                try:
                    pair = module.GetAnimationLayerFrameRange(index)
                except Exception:
                    break
                if type(pair) in (tuple, list) and len(pair) == 2:
                    observed.append([float(pair[0]), float(pair[1])])
                else:
                    break
            return observed

        before = ranges()

        def readback(value):
            after = ranges()
            # Imported avatar layers may already cover the whole requested
            # span. Only a newly added or changed range can attest this call.
            unchanged = list(before)
            changed_ranges = []
            for row in after:
                if row in unchanged:
                    unchanged.remove(row)
                else:
                    changed_ranges.append(row)
            covering = [
                row
                for row in changed_ranges
                if row[0] > -1e30
                and row[1] > -1e30
                and row[0] <= start + 0.5
                and row[1] >= end - 0.5
            ]
            changed = after != before
            return {
                "matched": bool(covering) and changed and value is None,
                "changed": changed,
                "observation": {
                    "adapter": adapter,
                    "requested_range": [start, end],
                    "layer_ranges_before": before,
                    "layer_ranges_after": after,
                    "changed_layer_ranges": changed_ranges,
                    "covering_layers": covering,
                    "scope": (
                        "animation layer range readback in the same call; recorded sample "
                        "count, continuity and cache content are not claimed"
                    ),
                },
                "artifacts": [],
            }

        return readback
    if adapter == "fixed_steps_completed":
        if (operation["kind"], operation["module"], operation["function"]) != (
            "api",
            "utility_api",
            "Simulate",
        ):
            raise ValueError("READBACK_CONTRACT_MISMATCH")
        try:
            steps = _argument(operation, 0, "_steps")
        except ValueError:
            steps = _argument(operation, 0, "arg0")
        maximum = binding.get("max_call_steps")
        if type(steps) is not int or steps < 1 or type(maximum) is not int or steps > maximum:
            raise ValueError("SIMULATION_STEP_BUDGET_INVALID")
        if qualification is not None:
            pair = _native_import("utility_api").GetSimulationQuality()
            if (
                type(pair) not in (tuple, list)
                or len(pair) != 2
                or any(type(value) is not int or value != 0 for value in pair)
            ):
                raise ValueError("SIMULATION_QUALITY_CPU_SCOPE_REQUIRED")

        def readback(value):
            return {
                "matched": value is True,
                "changed": False,
                "observation": {
                    "adapter": adapter,
                    "completed_steps": steps if value is True else 0,
                    "observation_level": "native_completion_contract",
                    "convergence": None,
                    "quality_observed": False,
                },
                "artifacts": [],
            }

        return readback
    if adapter == "new_project_observed":
        if (
            (operation["kind"], operation["module"], operation["function"])
            != ("api", "utility_api", "NewProject")
            or operation["args"]
            or operation["kwargs"]
            or binding["return_rule"] != "VoidReadback"
        ):
            raise ValueError("READBACK_CONTRACT_MISMATCH")
        utility = _native_import("utility_api")
        patterns = _native_import("pattern_api")
        getter = getattr(utility, "GetProjectFilePathW", None) or getattr(
            utility, "GetProjectFilePath", None
        )
        count_getter = getattr(patterns, "GetPatternCount", None)
        if not callable(getter) or not callable(count_getter):
            raise ValueError("PROJECT_NEW_READBACK_UNAVAILABLE")
        before_path, before_count = getter(), count_getter()
        if type(before_path) is not str or type(before_count) is not int or before_count < 0:
            raise ValueError("PROJECT_NEW_READBACK_UNAVAILABLE")

        def new_project_readback(value):
            after_path, after_count = getter(), count_getter()
            if type(after_path) is not str or type(after_count) is not int or after_count < 0:
                raise ValueError("PROJECT_NEW_READBACK_UNAVAILABLE")
            return {
                "matched": value is None and after_count == 0 and after_path in ("", "NULL"),
                "changed": after_path != before_path or after_count != before_count,
                "observation": {
                    "adapter": adapter,
                    "active_path": after_path,
                    "pattern_count": after_count,
                    "previous_path": before_path,
                    "previous_pattern_count": before_count,
                    "scope": "same-call native garment reset and unsaved project path",
                    "avatar_reset_verified": False,
                    "fabric_reset_verified": False,
                },
                "artifacts": [],
            }

        return new_project_readback
    if adapter == "project_path_matches":
        if (operation["kind"], operation["module"], operation["function"]) != (
            "api",
            "import_api",
            "ImportZprjW",
        ):
            raise ValueError("READBACK_CONTRACT_MISMATCH")
        expected = Path(_argument(operation, 0, "filePath")).resolve()
        if expected.suffix.lower() != ".zprj" or not expected.is_file():
            raise ValueError("PROJECT_INPUT_MISSING")
        utility = _native_import("utility_api")
        getter = getattr(utility, "GetProjectFilePathW", None) or getattr(
            utility, "GetProjectFilePath", None
        )
        if not callable(getter):
            raise ValueError("PROJECT_PATH_READBACK_UNAVAILABLE")
        before = getter()

        options = _argument(operation, 1, 'loadOption')
        fields = options.get('fields', {}) if isinstance(options, dict) else {}
        if fields.get('bAppend') is True:
            # Appending does not make the source project the active document.
            # Qualify only garment-only import into an empty geometry scene;
            # general scene merges require a separate inventory observer.
            if fields.get('bLoadGarment') is not True or any(
                fields.get(key) is not False
                for key in (
                    'bLoadAvatar',
                    'bLoadSceneAndProps',
                    'bLoadRenderProperties',
                    'bLoadCustomView',
                )
            ):
                raise ValueError('PROJECT_APPEND_SCOPE_UNQUALIFIED')
            patterns = _native_import('pattern_api')
            exports = _native_import('export_api')
            if patterns.GetPatternCount() != 0 or exports.GetAvatarCount() != 0:
                raise ValueError('PROJECT_APPEND_REQUIRES_EMPTY_GEOMETRY')

            def append_readback(value):
                after = getter()
                count, avatars = patterns.GetPatternCount(), exports.GetAvatarCount()
                matched = (
                    value is True
                    and after == before
                    and type(count) is int
                    and count > 0
                    and avatars == 0
                )
                return {
                    'matched': matched,
                    'changed': count != 0 or avatars != 0,
                    'observation': {
                        'adapter': adapter,
                        'mode': 'garment_only_append',
                        'active_path': after,
                        'source_path': str(expected),
                        'pattern_count': count,
                        'avatar_count': avatars,
                        'target_objects_verified': False,
                        'geometry_verified': False,
                        'translation_verified': False,
                        'scope': (
                            'native import success and garment presence; active document preserved'
                        ),
                    },
                    'artifacts': [],
                }

            return append_readback

        def readback(value):
            after = getter()
            return {
                "matched": value is True
                and isinstance(after, str)
                and Path(after).resolve() == expected,
                "changed": after != before,
                "observation": {
                    "adapter": adapter,
                    "active_path": after,
                    "target_objects_verified": False,
                },
                "artifacts": [],
            }

        return readback
    if adapter == 'fabric_name_matches':
        if (operation['kind'], operation['module'], operation['function']) != (
            'api',
            'fabric_api',
            'SetFabricNameW',
        ):
            raise ValueError('READBACK_CONTRACT_MISMATCH')
        index = _argument(operation, 0, 'arg0')
        expected = _argument(operation, 1, 'arg1')
        getter = _native_import('fabric_api').GetFabricNameW

        def readback(value):
            actual = getter(index)
            return {
                'matched': type(actual) is str and actual == expected,
                'changed': False,
                'observation': {
                    'adapter': adapter,
                    'fabric_index': index,
                    'after': actual,
                    'expected': expected,
                },
                'artifacts': [],
            }

        return readback
    if adapter == "pattern_name_matches":
        if (operation["kind"], operation["module"], operation["function"]) != (
            "api",
            "pattern_api",
            "SetPatternPieceName",
        ) or set(required) - {"pattern_name_matches"}:
            raise ValueError("READBACK_CONTRACT_MISMATCH")
        index = _argument(operation, 0, "_patternIndex")
        expected = _argument(operation, 1, "_patternName")
        if type(index) is not int or index < 0 or type(expected) is not str:
            raise ValueError("READBACK_ARGUMENT_INVALID")
        getter = _native_import("pattern_api").GetPatternPieceName

        def readback(value):
            after = getter(index)
            return {
                "matched": type(after) is str and after == expected,
                "changed": False,
                "observation": {
                    "adapter": adapter,
                    "pattern_index": index,
                    "after": after,
                    "expected": expected,
                },
                "artifacts": [],
            }

        return readback
    if adapter == "fabric_assignment_matches_scope":
        if (operation["kind"], operation["module"], operation["function"]) != (
            "api",
            "fabric_api",
            "AssignFabricToPattern",
        ) or set(required) - {"fabric_assignment_matches_scope"}:
            raise ValueError("READBACK_CONTRACT_MISMATCH")
        fabric = _argument(operation, 0, "_fabricIndex")
        index = _argument(operation, 1, "_patternIndex")
        scope = _argument(operation, 2, "_assignOption")
        if type(scope) is not int or scope != 1:
            raise ValueError("COLORWAY_SCOPE_ADAPTER_REQUIRED")
        if type(index) is not int or index < 0 or type(fabric) is not int or fabric < 0:
            raise ValueError("READBACK_ARGUMENT_INVALID")
        getter = _native_import("fabric_api").GetFabricIndexForPattern

        def readback(value):
            after = getter(index)
            return {
                "matched": type(after) is int and after == fabric,
                "changed": False,
                "observation": {
                    "adapter": adapter,
                    "pattern_index": index,
                    "scope": "current_colorway",
                    "after": after,
                    "expected": fabric,
                },
                "artifacts": [],
            }

        return readback
    if adapter in {"artifact_presence", "fresh_project_artifact"}:
        if operation["kind"] == "api" and adapter == "artifact_presence":
            if not (
                (
                    operation["module"] == "export_api"
                    and operation["function"]
                    in {
                        "ExportOBJW",
                        "ExportFBXW",
                        "ExportUSDW",
                        "ExportAlembicW",
                        "ExportZPrjW",
                        "ExportZPacW",
                        "ExportAVTW",
                        "ExportPoseW",
                    }
                )
                or (operation['module'] == 'fabric_api' and operation['function'] == 'ExportZFabW')
            ):
                raise ValueError("READBACK_CONTRACT_MISMATCH")
            from .shared.config_codec import absolute_path

            try:
                raw_path = _argument(operation, 0, "_filePath")
            except ValueError:
                raw_path = _argument(operation, 0, "arg0")
            expected = absolute_path(raw_path)
            if expected.exists() or not any(
                Path(root) in expected.parents for root in config["artifact_roots"]
            ):
                raise ValueError("FRESH_EXPORT_PATH_REQUIRED")
            staging = expected.parent

            def readback(value):
                pending = list(value) if isinstance(value, (list, tuple)) else [value]
                files = []
                while pending:
                    if len(pending) + len(files) > 10000:
                        raise ValueError("EXPORT_ARTIFACT_LIMIT")
                    item = pending.pop()
                    if isinstance(item, (list, tuple)):
                        pending.extend(item)
                    elif isinstance(item, str):
                        path = absolute_path(item)
                        if (
                            staging not in path.parents
                            or not path.is_file()
                            or path.stat().st_size <= 0
                        ):
                            raise ValueError("EXPORT_ARTIFACT_MISSING_OR_OUTSIDE_STAGING")
                        files.append(path)
                    else:
                        raise ValueError("EXPORT_RETURN_PATH_INVALID")
                matched = bool(files) and expected in files
                artifacts = []
                for path in files:
                    before = path.stat()
                    checksum = file_digest(path)
                    after = path.stat()
                    # Presence is not format/reopen proof. Refuse an unstable byte observation.
                    identity = ("st_dev", "st_ino", "st_size", "st_mtime_ns", "st_ctime_ns")
                    if before.st_size <= 0 or any(
                        getattr(before, key) != getattr(after, key) for key in identity
                    ):
                        raise ValueError("EXPORT_ARTIFACT_CHANGED_DURING_READBACK")
                    artifacts.append(
                        {"path": str(path), "verification_level": "presence", "sha256": checksum}
                    )
                return {
                    "matched": matched,
                    "changed": bool(files),
                    "observation": {
                        "adapter": adapter,
                        "verification_level": "presence",
                        "fresh_target": True,
                        "dependency_closure_verified": False,
                    },
                    "artifacts": artifacts,
                }

            return readback
        if (
            not project_api
            and (
                operation["kind"] != "workflow"
                or operation["workflow"] not in {"save_project", "checkpoint"}
            )
            or set(required)
            - {"artifact_presence", "fresh_project_artifact", "active_document_observed"}
        ):
            raise ValueError("READBACK_CONTRACT_MISMATCH")
        from .shared.config_codec import absolute_path

        path = absolute_path(
            _argument(operation, 0, "arg0") if project_api else operation["kwargs"].get("path")
        )
        if path.suffix.lower() != ".zprj" or path.exists():
            raise ValueError("FRESH_PROJECT_PATH_REQUIRED")
        roots = [Path(root) for root in config["artifact_roots"]]
        if not project_api and operation["workflow"] == "checkpoint":
            roots.append(Path(config["state_root"]) / "checkpoints")
        if not any(root in path.parents for root in roots):
            raise ValueError("PROJECT_OUTPUT_ROOT_REJECTED")
        utility = _native_import("utility_api")
        project_path_getter = getattr(utility, "GetProjectFilePathW", None) or getattr(
            utility, "GetProjectFilePath", None
        )
        if not callable(project_path_getter):
            raise ValueError("PROJECT_PATH_READBACK_UNAVAILABLE")
        authorized_path = (execution_guard or {}).get("project_path")

        def readback(value):
            returned = value.get("path") if isinstance(value, dict) else value
            active_path = project_path_getter()
            matches = (
                isinstance(returned, str)
                and Path(returned).resolve() == path
                and path.is_file()
                and path.stat().st_size > 0
                and type(active_path) is str
                and bool(active_path)
            )
            if authorized_path is not None:
                matches = matches and Path(active_path).resolve() in {
                    Path(authorized_path).resolve(),
                    path,
                }
            return {
                "matched": matches,
                "changed": path.exists(),
                "observation": {
                    "adapter": adapter,
                    "verification_level": "presence",
                    "fresh_path": True,
                    "reopen_verified": False,
                    "active_path": active_path,
                    "active_path_observed_in_native_call": True,
                },
                "artifacts": [
                    {
                        "path": str(path),
                        "sha256": file_digest(path),
                        "verification_level": "presence",
                    }
                ]
                if matches
                else [],
            }

        return readback
    if adapter == "visual_artifact_written":
        from .shared.config_codec import absolute_path

        roots = [Path(root).resolve() for root in config.get("artifact_roots", [])]
        if not roots:
            raise ValueError("ARTIFACT_ROOTS_REQUIRED")
        for spec in binding.get("paths", []):
            if spec.get("direction") != "output":
                continue
            pos = spec.get("position")
            name = spec.get("name")
            try:
                raw_target = (
                    _argument(operation, pos, name)
                    if type(pos) is int and isinstance(name, str)
                    else operation["kwargs"].get(name)
                )
            except ValueError:
                raw_target = None
            if isinstance(raw_target, str) and raw_target.strip():
                target_path = absolute_path(raw_target)
                if not any(r == target_path or r in target_path.parents for r in roots):
                    raise ValueError("ARTIFACT_OUTPUT_ROOT_REJECTED")

        def visual_readback(value):
            paths: list[Path] = []
            stack: list[Any] = [value]
            while stack:
                item = stack.pop()
                if isinstance(item, (list, tuple)):
                    stack.extend(item)
                elif isinstance(item, str) and item.strip():
                    resolved = absolute_path(item)
                    if not any(r in resolved.parents for r in roots):
                        raise ValueError("EXPORT_ARTIFACT_OUTSIDE_ARTIFACT_ROOTS")
                    paths.append(resolved)
            verified = [p for p in paths if p.is_file() and p.stat().st_size > 0]
            artifacts = []
            for p in verified:
                before_stat = p.stat()
                checksum = file_digest(p)
                after_stat = p.stat()
                identity = ("st_dev", "st_ino", "st_size", "st_mtime_ns", "st_ctime_ns")
                if before_stat.st_size <= 0 or any(
                    getattr(before_stat, key) != getattr(after_stat, key) for key in identity
                ):
                    raise ValueError("EXPORT_ARTIFACT_CHANGED_DURING_READBACK")
                artifacts.append(
                    {
                        "path": str(p),
                        "sha256": checksum,
                        "verification_level": "presence",
                    }
                )
            return {
                "matched": bool(paths) and len(verified) == len(paths),
                "changed": bool(verified),
                "observation": {
                    "adapter": adapter,
                    "returned_count": len(paths),
                    "verified_count": len(verified),
                    "artifact_roots_enforced": True,
                },
                "artifacts": artifacts,
            }

        return visual_readback
    if adapter in {
        "pattern_count_delta",
        "seam_count_delta",
        "fabric_catalog_delta",
        "avatar_count_delta",
    }:
        counter_map = {
            "pattern_count_delta": ("pattern_api", "GetPatternCount"),
            "seam_count_delta": ("pattern_api", "GetSeamlinePairGroupCount"),
            "fabric_catalog_delta": ("fabric_api", "GetFabricCount"),
            "avatar_count_delta": ("export_api", "GetAvatarCount"),
        }
        mod_name, getter_name = counter_map[adapter]
        getter = getattr(_native_import(mod_name), getter_name, None)
        if not callable(getter):
            raise ValueError("COUNT_DELTA_READBACK_UNAVAILABLE")
        before = getter()
        op_fn = operation.get("function", "")
        grow_fns = {
            "CreatePatternWithPoints",
            "CopyPatternPieceMove",
            "CopyPatternPiecePos",
            "SymmetryPatternPiece",
            "SymmetryPatternPieceWithPatternName",
            "CutPatternAlongInternalShapes",
            "InstancePatternPiece",
            "InstancePatternPieceWithPatternName",
            "LayerClonePatternPieceMove",
            "LayerClonePatternPiecePos",
            "AddSeamlinePairGroup",
            "AddSeamlinePairGroupPartial",
            "AddFabricW",
            "ImportAvatar",
        }
        shrink_fns = {
            "DeletePatternPiece",
            "MergeSewnPatterns",
            "DeleteFabric",
            "DeleteAvatar",
        }
        replace_fns = {"ReplaceFabric"}
        if op_fn not in grow_fns | shrink_fns | replace_fns:
            raise ValueError("READBACK_CONTRACT_MISMATCH")
        replace_info_getter = None
        replace_before = None
        replace_idx = None
        if op_fn in replace_fns:
            replace_idx = _argument(operation, 0, "arg0")
            replace_info_getter = getattr(_native_import("fabric_api"), "GetFabricInfoW", None)
            if not callable(replace_info_getter):
                raise ValueError("COUNT_DELTA_READBACK_UNAVAILABLE")
            replace_before = replace_info_getter(replace_idx)

        def count_delta_readback(value):
            after = getter()
            valid_return = value is None or value is True or (type(value) is int and value >= 0)
            counts_int = type(before) is int and type(after) is int
            if not (counts_int and valid_return):
                delta_ok = False
                changed = False
            elif op_fn in grow_fns:
                delta_ok = after > before
                changed = after != before
            elif op_fn in shrink_fns:
                delta_ok = after < before
                changed = after != before
            else:  # ReplaceFabric
                replace_after = replace_info_getter(replace_idx)
                delta_ok = (
                    value is True
                    and after == before
                    and isinstance(replace_after, str)
                    and bool(replace_after.strip())
                )
                changed = replace_after != replace_before
            return {
                "matched": delta_ok,
                "changed": changed,
                "observation": {
                    "adapter": adapter,
                    "function": op_fn,
                    "before": before,
                    "after": after,
                    "delta": (after - before) if counts_int else None,
                },
                "artifacts": [],
            }

        return count_delta_readback
    from .shared.domain_readbacks import DOMAIN_READBACK_ADAPTERS, prepare_domain_readback

    if adapter in DOMAIN_READBACK_ADAPTERS:
        return prepare_domain_readback(operation, adapter, _native_import, config)
    raise ValueError("POSTCONDITION_ADAPTER_UNAVAILABLE")


_FRAME_VALUE_ADAPTER = "animation_frame_getter_value"
_SENTINEL_MAGNITUDE = 1e30
_FRAME_GETTERS = {
    "GetStartAnimationFrame",
    "GetEndAnimationFrame",
    "GetTotalEndAnimationFrame",
    "GetCurrentAnimationFrame",
    "GetAnimationLayerFrameRange",
}


def _tag_animation_frame_value(value: Any) -> Any:
    """Keep a documented invalid frame sentinel JSON-safe instead of losing the whole read.

    MD documents -FLT_MAX for an invalid frame value. Encoding either fails on a non-finite
    float or writes a sentinel that any reader would mistake for a frame number, and a failed
    encode turns a completed read into an unknown request plus a quarantined writer. Only
    magnitudes no real frame range can carry are tagged; ordinary numbers pass through.
    """
    if type(value) is float:
        if not math.isfinite(value):
            return {"$codec": "animation_frame_value", "state": "non_finite", "raw": str(value)}
        if abs(value) >= _SENTINEL_MAGNITUDE:
            return {
                "$codec": "animation_frame_value",
                "state": "invalid_sentinel",
                "raw": value,
                "documentation": "official list: -FLT_MAX marks an invalid frame value",
            }
        return value
    if type(value) is int:
        return value
    if type(value) in (tuple, list):
        return [_tag_animation_frame_value(item) for item in value]
    return {
        "$codec": "animation_frame_value",
        "state": "unexpected_type",
        "type_name": type(value).__name__,
    }


def _normalize_native_value(operation: dict[str, Any], binding: dict[str, Any], value: Any) -> Any:
    """Apply a binding-declared value adapter; an unknown adapter is refused, never guessed."""
    adapter = binding.get("value_normalizer")
    if adapter is None:
        return value
    if adapter != _FRAME_VALUE_ADAPTER:
        raise ValueError("VALUE_NORMALIZER_UNAVAILABLE")
    if (operation["kind"], operation["module"]) != ("api", "utility_api") or operation[
        "function"
    ] not in _FRAME_GETTERS:
        raise ValueError("VALUE_NORMALIZER_CONTRACT_MISMATCH")
    return _tag_animation_frame_value(value)


def _evaluate_call(
    request: dict[str, Any], binding: dict[str, Any], call, readback, codec: NativeCodec
) -> dict[str, Any]:
    """Adapt actual same-request observations to the shared semantic evaluator."""
    replacement = is_scene_replacing_pattern_api(
        request["operation"].get("module"), request["operation"].get("function")
    )
    value, error, observed = None, None, None
    try:
        value = call()
    except Exception as exc:
        error = exc
    if error is None and not replacement:
        value = _normalize_native_value(request["operation"], binding, value)
    required = tuple(binding.get("required_postconditions", ()))
    if replacement:
        required = ("pattern_scene_replacement_readback",)
    if not required and binding.get("postcondition_adapter"):
        required = (binding["postcondition_adapter"],)
    if not required and binding["return_rule"] in {"VoidReadback", "ArtifactSet"}:
        required = (
            "readback" if binding["return_rule"] == "VoidReadback" else "artifact_bundle_complete",
        )
    observations = {name: "unavailable" for name in required}
    if readback is not None and not replacement:
        try:
            observed = readback(value)
            observations = {name: observed["matched"] for name in required}
        except Exception:
            pass  # Preserve native outcome, but unavailable readback cannot complete.
    # The reviewed save workflow returns {path,validation,reopen_verified}; its
    # NonEmptyPath return contract is evaluated against that observed path only.
    evaluated = value
    operation = request["operation"]
    if operation["kind"] == "workflow" and operation["workflow"] in {"checkpoint", "save_project"}:
        evaluated = value.get("path") if isinstance(value, dict) else value
    inspection_completed = (
        operation['kind'] == 'workflow'
        and operation['workflow'] == 'qt_retopology'
        and operation['kwargs'].get('inspect_only') is True
        and error is None
        and observed is not None
        and observed.get('matched') is True
        and observed.get('inspection_completed') is True
    )
    result = evaluate_result(
        request_id=request["request_id"],
        rule=binding["return_rule"],
        value=evaluated,
        effects=frozenset(binding["effects"]),
        required_postconditions=required,
        observations=observations,
        exception=error,
        evidence_origin="md_native",
        codec=codec,
        artifacts=tuple(observed["artifacts"]) if observed else (),
        # Capture with verified unchanged selection/catalog has no net native
        # change. Keep effects unknown on failed/unavailable readback;
        # successful inspection is never a retopology-Apply receipt.
        effect_observation="unknown"
        if replacement
        else "none"
        if inspection_completed
        else "partial"
        if observed and not observed["matched"] and observed["changed"]
        else None,
    ).to_dict()
    if observed is not None:
        # Keep the shared evaluator's already encoded native value intact.
        result["result"] = {
            "$codec": "map",
            "items": [
                ["native_return", result["result"]],
                ["postcondition", codec.encode(observed["observation"])],
            ],
        }
    return result


def _quarantine_pattern_scene_replacement(request, result, *, primary_started, plugin_session=None):
    """Retain the raw return without upgrading an entered replacement to proof."""
    operation = request["operation"]
    if not primary_started or not is_scene_replacing_pattern_api(
        operation.get("module"), operation.get("function")
    ):
        return
    observation = {
        "possible_scene_replacement": True,
        "prior_document_id": request["document_id"],
        "prior_document_identity_invalidated": True,
        "scene_content_verified": False,
        "current_3d_verified": False,
        "material_preservation_verified": False,
    }
    result.update(
        effect_state="unknown",
        postcondition_state="unavailable",
        reason_code="SCENE_REPLACEMENT_READBACK_UNAVAILABLE",
        artifacts=[],
    )
    result["result"] = {
        "$codec": "map",
        "items": [
            ["native_return", result["result"]],
            ["postcondition", NativeCodec().encode(observation)],
        ],
    }
    if plugin_session is not None:
        plugin_session.pop("document_binding", None)
        plugin_session["scene_replacement_quarantine"] = {
            "request_id": request["request_id"],
            **observation,
        }


def _assert_execution_guard(request: dict[str, Any], binding: dict[str, Any], helpers) -> None:
    """Recheck server-observed targets on MD's main thread immediately before native."""
    if not set(binding["effects"]) - {"scene_read"}:
        return
    guard = request["operation"]["kwargs"].get("__marvd_guard_v3")
    if not isinstance(guard, dict) or set(guard) - {
        "project_path",
        "pattern",
        "fabric",
        "fabric_catalog_sha256",
        "fabric_source_sha256",
        "fabric_source_expectation",
        "pattern_input_sha256",
        "arrangement",
        "patterns",
        "seam_lines",
    }:
        raise ValueError("EXECUTION_PRECONDITION_REQUIRED")
    expected_path = guard.get("project_path")
    scene = helpers["_scene_snapshot"]()
    actual_path = scene.get("project_path")
    operation = request['operation']
    # MD returns the literal NULL for an unsaved recovered document. Resolve
    # absence only for an explicit project save/load; ordinary scene mutations
    # still require a real document path. Comparing NULL through Path.resolve
    # compared the broker and host working directories instead of the document.
    project_transition = operation['capability_id'] in {
        'workflow.checkpoint',
        'workflow.save_project',
        'api.export_api.ExportZPrjW',
        'api.import_api.ImportZprjW',
    }
    unsaved_transition = (
        project_transition and expected_path == actual_path and expected_path == 'NULL'
    )
    if not unsaved_transition and (
        type(expected_path) is not str
        or not expected_path
        or type(actual_path) is not str
        or Path(actual_path).resolve() != Path(expected_path).resolve()
    ):
        raise ValueError("DOCUMENT_TARGET_STALE")
    operation = request["operation"]
    if operation['capability_id'] == 'workflow.qt_retopology':
        from .qt_native_operations import retopology_indices

        indices = retopology_indices(operation['kwargs'])
        if 'pattern_indices' in operation['kwargs']:
            targets = guard.get('patterns')
            if (
                type(targets) is not list
                or len(targets) != len(indices)
                or any(type(row) is not dict for row in targets)
            ):
                raise ValueError('TARGET_PRECONDITION_REQUIRED')
            if [row.get('index') for row in targets] != indices:
                raise ValueError('TARGET_STALE')
            rows = helpers['_workflow']('list_patterns', {'details': True})
            current = {row['index']: row for row in rows}
            for target in targets:
                actual = current.get(target['index'])
                if (
                    actual is None
                    or any(
                        actual.get('field_errors', {}).get(field)
                        or actual.get(field) != target.get(field)
                        or type(actual.get(field)) is not type(target.get(field))
                        for field in ('name', 'fabric_index')
                    )
                    or type(target.get('information_sha256')) is not str
                    or actual.get('information') is None
                    or digest(actual['information']) != target['information_sha256']
                ):
                    raise ValueError('TARGET_STALE')
        else:
            if not isinstance(guard.get('pattern'), dict):
                raise ValueError('TARGET_PRECONDITION_REQUIRED')
            if indices[0] != guard['pattern'].get('index'):
                raise ValueError('TARGET_STALE')
    if operation["capability_id"] in {
        "api.pattern_api.SetPatternPieceName",
        "api.fabric_api.AssignFabricToPattern",
        "api.pattern_api.CreateInternalShapeWithPoints",
        "api.pattern_api.SetArrangement",
        "api.pattern_api.SetArrangementPosition",
        "api.pattern_api.MovePatternPoint",
    }:
        if not isinstance(guard.get("pattern"), dict):
            raise ValueError("TARGET_PRECONDITION_REQUIRED")
        position = 1 if operation["function"] == "AssignFabricToPattern" else 0
        if _argument(operation, position, "_patternIndex") != guard["pattern"].get("index"):
            raise ValueError("TARGET_STALE")
    if "pattern" in guard:
        expected = guard["pattern"]
        if type(expected.get("index")) is not int or expected["index"] < 0:
            raise ValueError("TARGET_PRECONDITION_REQUIRED")
        rows = helpers["_workflow"]("list_patterns", {"details": "information_sha256" in expected})
        matches = [row for row in rows if row["index"] == expected["index"]]
        if len(matches) != 1:
            raise ValueError("TARGET_STALE")
        actual = matches[0]
        for field in ("name", "fabric_index"):
            if field in expected and (
                actual.get("field_errors", {}).get(field)
                or type(actual.get(field)) is not type(expected[field])
                or actual.get(field) != expected[field]
            ):
                raise ValueError("TARGET_STALE")
        if "information_sha256" in expected and (
            actual.get("information") is None
            or digest(actual["information"]) != expected["information_sha256"]
        ):
            raise ValueError("TARGET_STALE")
    if operation['capability_id'] in {
        'api.pattern_api.CreateInternalShapeWithPoints',
        'api.pattern_api.MovePatternPoint',
    }:
        expected_hash = guard.get('pattern_input_sha256')
        geometry_scope = (
            'DIMENSION' if operation['function'] == 'MovePatternPoint' else 'INTERNAL_SHAPE'
        )
        if type(expected_hash) is not str or len(expected_hash) != 64:
            raise ValueError(geometry_scope + '_GEOMETRY_GUARD_REQUIRED')
        current = _native_import('pattern_api').GetPatternInputInformation(
            guard['pattern']['index']
        )
        if digest(current) != expected_hash:
            raise ValueError(geometry_scope + '_GEOMETRY_STALE')
    if operation['capability_id'] == 'api.pattern_api.SetArrangement':
        from .shared.arrangement import select_arrangement

        selected = guard.get('arrangement')
        if type(selected) is not dict or set(selected) != {
            'index',
            'name',
            'catalog_sha256',
            'pattern_before_sha256',
        }:
            raise ValueError('ARRANGEMENT_GUARD_REQUIRED')
        if selected['index'] != _argument(operation, 1, 'arg1'):
            raise ValueError('ARRANGEMENT_TARGET_STALE')
        module = _native_import('pattern_api')
        catalog = module.GetArrangementList()
        select_arrangement(catalog, index=selected['index'], name=selected['name'])
        if (
            digest(catalog) != selected['catalog_sha256']
            or digest(module.GetArrangementOfPattern(guard['pattern']['index']))
            != selected['pattern_before_sha256']
        ):
            raise ValueError('ARRANGEMENT_TARGET_STALE')
    if operation["module"] == "pattern_api" and operation["function"] == "AddSeamlinePairGroup":
        if "patterns" not in guard:
            raise ValueError("SEAM_GUARD_REQUIRED")
        guarded = guard["patterns"]
        seam_lines = guard.get("seam_lines")
        arguments = operation["args"]
        layout = {
            6: ((0, 2), (1, 3), (None, None)),
            7: ((0, 2), (1, 4), (None, 3)),
            8: ((0, 3), (2, 5), (1, 4)),
        }.get(len(arguments))
        if (
            not isinstance(guarded, list)
            or len(guarded) != 2
            or not isinstance(seam_lines, list)
            or len(seam_lines) != 2
            or layout is None
        ):
            raise ValueError("SEAM_GUARD_REQUIRED")
        positions, lines, children = layout
        if [item.get("index") for item in guarded] != [
            arguments[position] for position in positions
        ]:
            raise ValueError("SEAM_TARGET_STALE")
        module = _native_import("pattern_api")
        for entry, line in zip(guarded, seam_lines, strict=False):
            index = entry.get("index")
            if type(index) is not int or index < 0 or line.get("pattern_index") != index:
                raise ValueError("SEAM_TARGET_STALE")
            name = module.GetPatternPieceName(index)
            if type(name) is not str or name != entry.get("name"):
                raise ValueError("SEAM_TARGET_STALE")
            # Geometry guard: the same call and JSON digest the server recorded, so a
            # manual edit between observation and dispatch cannot silently resew a line.
            current = module.GetPatternInputInformation(index)
            if not isinstance(current, str) or digest(current) != entry.get("information_sha256"):
                raise ValueError("SEAM_TARGET_STALE")
            child_index = line.get("child_index")
            if child_index is not None:
                observed = module.GetLineLength(entry["index"], child_index, line.get("line_index"))
                if type(observed) not in (int, float) or float(observed) <= 0:
                    raise ValueError("SEAM_LINE_STALE")
    fabric_positions = {
        'api.fabric_api.AssignFabricToPattern': 0,
        'api.fabric_api.ExportZFabW': 1,
        'api.fabric_api.SetFabricNameW': 0,
        'api.fabric_api.ReplaceFabric': 0,
    }
    if operation['capability_id'] in fabric_positions and 'fabric' not in guard:
        raise ValueError("FABRIC_PRECONDITION_REQUIRED")
    if "fabric" in guard:
        rows = helpers["_workflow"]("list_fabrics", {})
        catalog = [{"index": row["index"], "name": row.get("name")} for row in rows]
        expected = guard["fabric"]
        if operation['capability_id'] in fabric_positions and _argument(
            operation, fabric_positions[operation['capability_id']], '_fabricIndex'
        ) != expected.get('index'):
            raise ValueError("FABRIC_TARGET_STALE")
        if (
            digest(catalog) != guard.get("fabric_catalog_sha256")
            or expected not in catalog
            or type(expected.get("index")) is not int
            or type(expected.get("name")) is not str
        ):
            raise ValueError("FABRIC_TARGET_STALE")


class _HeldFenceGuard:
    """Guard wrapper for the native call: release on exit, never re-acquire."""

    def __init__(self, guard, on_exit) -> None:
        self.guard = guard
        self.on_exit = on_exit

    def __enter__(self):
        return self

    def __exit__(self, *_exc) -> None:
        self.on_exit(self.guard)


class _NoFence:
    """Legacy producer command: no fence, no guard, no upgrade."""

    def __enter__(self):
        return self

    def __exit__(self, *_exc) -> None:
        return None


def _command_fence_scope(
    request: dict[str, Any], *, instance: InstanceIdentity, config: dict[str, Any]
):
    """Validate the broker fence under the OS guard and hold it for the native call.

    The guard is taken before native entry and released when the call returns, so a recovery epoch
    transition cannot interleave with a running native call. A command without a fence is a legacy
    producer command: it is neither rejected nor silently upgraded here (the migration window is
    explicit), and it never holds the guard.
    """
    from .shared.fence import Fence, FenceAuthority, InstanceGuard

    fence = Fence.from_mapping(request.get("fence"))  # ValueError("FENCE_MALFORMED: ...")
    if fence is None:
        return _NoFence()
    root = request.get("broker_root") or config.get("broker_root")
    if not isinstance(root, str) or not root:
        raise ValueError("FENCE_AUTHORITY_REQUIRED")
    guard = InstanceGuard.for_instance(instance, timeout_ms=0)
    if not guard.acquire().acquired:
        raise ValueError("FENCE_GUARD_BUSY")
    try:
        reason = FenceAuthority(root).check(instance.key, fence)
    except BaseException:
        guard.release()
        raise
    if reason is not None:
        guard.release()
        raise ValueError(reason.upper())
    return _HeldFenceGuard(guard, lambda held: held.release())


def _dispatch_counter(request):
    control = request.get("native_call_budget")
    if control is None:
        return None
    # The strict signed protocol validates the complete parent-chain metadata.
    # Native enforces this dispatch allowance; the trusted session ledger owns
    # cumulative parent accounting from correlated authenticated receipts.
    if (
        type(control) is not dict
        or control.get("contract") != NATIVE_BUDGET_CONTRACT
        or type(control.get("limit")) is not int
        or control["limit"] < 0
    ):
        raise ValueError("NATIVE_CALL_ACCOUNTING_CONTRACT_UNSUPPORTED")
    return _native_instrumentation.DispatchCounter(control["limit"])


def _assert_accounted_routes(request, binding, helpers, counter):
    if counter is None:
        return
    if "callback_contract" in binding:
        raise ValueError("NATIVE_CALL_ACCOUNTING_CALLBACK_ROUTE_UNSUPPORTED")
    operation = request["operation"]
    needs_helpers = bool(set(binding["effects"]) - {"scene_read"}) or (
        operation["kind"] == "workflow"
        and operation["workflow"] in SAFE_LEGACY_WORKFLOWS | {"runtime_manifest"}
    )
    if needs_helpers and helpers.get("_V3_NATIVE_IMPORT_PORT") is not _native_import:
        raise ValueError("NATIVE_CALL_ACCOUNTING_HELPER_ROUTE_UNAVAILABLE")
    _native_mutation_reservation(operation, binding)


def _native_mutation_reservation(operation, binding, readback=None):
    if not set(binding["effects"]) - {"scene_read"}:
        return 1 if operation["kind"] == "api" else 0
    if (
        operation["kind"] == "workflow"
        and operation["workflow"] == "qt_retopology"
        and operation["kwargs"].get("inspect_only") is True
    ):
        return 0  # Source route forbids selection changes and Apply/Convert.
    if operation["kind"] == "workflow" and operation["workflow"] not in {
        "save_project",
        "checkpoint",
    }:
        raise ValueError("NATIVE_CALL_ACCOUNTING_MUTATION_TAIL_UNSUPPORTED")
    required = binding.get("required_postconditions", [])
    adapter = binding.get("postcondition_adapter")
    if adapter is None and len(required) == 1:
        adapter = required[0]
    if (
        adapter is None
        and operation.get("module") == "export_api"
        and operation.get("function") == "ExportZPrjW"
        and "fresh_project_artifact" in required
    ):
        adapter = "fresh_project_artifact"
    if adapter is None:
        if required or binding["return_rule"] in {"VoidReadback", "ArtifactSet"}:
            raise ValueError("NATIVE_CALL_ACCOUNTING_MUTATION_TAIL_UNSUPPORTED")
        return 1  # One approved SDK primary, with no mandatory readback.
    if adapter not in _NATIVE_READBACK_BOUNDS:
        raise ValueError("NATIVE_CALL_ACCOUNTING_MUTATION_TAIL_UNSUPPORTED")
    tail = _NATIVE_READBACK_BOUNDS[adapter]
    if adapter == "pattern_point_absolute_moved" and readback is not None:
        observed_bound = getattr(readback, "native_call_bound", None)
        if type(observed_bound) is not int or not 7 <= observed_bound <= tail:
            raise ValueError("NATIVE_CALL_ACCOUNTING_MUTATION_TAIL_UNSUPPORTED")
        tail = observed_bound
    if adapter == "artifact_presence" and operation["kind"] == "workflow":
        tail = 1  # The project workflow also reads its active native path.
    if adapter == "project_path_matches":
        options = _argument(operation, 1, "loadOption")
        if not (isinstance(options, dict) and options.get("fields", {}).get("bAppend") is True):
            tail = 1
    return 1 + tail


def _reserve_native_mutation_tail(counter, operation, binding, readback=None):
    if counter is not None:
        counter.ensure(_native_mutation_reservation(operation, binding, readback))


def _finish_native_accounting(counter, result):
    if counter is not None:
        result["native_call_budget"] = counter.to_dict()
        if counter.used > 0:
            result["native_started"] = True
            # The approved primary was not called, but its read-only guards did
            # enter native. Preserve known no mutation and the refusal reason.
            if result["api_outcome"] == "not_called":
                result["api_outcome"] = "failed"


def dispatch_one(
    *,
    config: dict[str, Any],
    instance: InstanceIdentity,
    secret: bytes,
    bindings: dict[str, Any],
    helpers: dict[str, Any],
    coordinator: InstanceCoordinator,
    plugin_session: dict | None = None,
) -> dict[str, Any] | None:
    """Validate, durably claim/mark, call once on main thread, publish signed receipt.

    Processing files and markers are retained for reconciliation. This never
    retries or discards a claimed request after a crash or an unknown native call.
    """
    _main_thread()
    paths = QueuePaths(local_io_root(Path(config["state_root"]) / "queue"), instance)
    paths.ensure()

    def record_refusal(request_id, error):
        identity = (request_id, type(error).__name__, str(error)[:400])
        if plugin_session is not None:
            if plugin_session.get("last_request_preflight_refusal") == identity:
                return
            plugin_session["last_request_preflight_refusal"] = identity
        record_kernel_fault(
            str(config["state_root"]),
            pid=instance.pid,
            phase="request_preflight",
            error=error,
            detail={"request_id": request_id},
        )

    # Bounded enumeration; other instances' requests remain unclaimed.
    candidates = []
    with os.scandir(paths.inbox) as entries:
        for entry in entries:
            if len(candidates) >= MAX_QUEUE_SCAN:
                break
            if entry.is_file(follow_symlinks=False) and entry.name.endswith(".json"):
                candidates.append(Path(entry.path))
    for source in sorted(candidates):
        try:
            request_id = strict_uuid(source.stem)
            with source.open("rb") as stream:
                raw = stream.read(MAX_REQUEST_BYTES + 1)
            if len(raw) > MAX_REQUEST_BYTES:
                continue
            request = loads(raw)
            validate_request(request, secret, instance=instance, now=time.time())
            if request["request_id"] != request_id:
                continue
        except (ValueError, OSError) as error:
            record_refusal(source.stem, error)
            continue
        # The immutable profile determines the expected contract hash; never use
        # the incoming hash to bootstrap a permissive dispatcher port.
        candidate_binding = bindings.get(request["operation"]["capability_id"])
        if not isinstance(candidate_binding, dict):
            record_refusal(request_id, ValueError("CAPABILITY_BINDING_UNAVAILABLE"))
            continue
        port = DispatcherPortV3(
            paths,
            coordinator,
            secret=secret,
            clock=time.time,
            config_sha256=compute_config_digest(config),
            contract_sha256=candidate_binding["contract_sha256"],
        )
        claimed_request = port.claim_request(request_id)
        if claimed_request is None:
            continue
        request = claimed_request
        started = False
        binding = None
        counter = _dispatch_counter(request)
        accounting_scope = None
        journal_started = False

        def mark_native_entry(port=port, request_id=request_id):
            nonlocal journal_started
            if not journal_started:
                port.mark_native_started(request_id)
                journal_started = True

        if counter is not None:
            counter.before_entry = mark_native_entry
        try:
            if request["config_sha256"] != compute_config_digest(config):
                raise ValueError("CONFIG_HASH_MISMATCH")
            binding = _binding(request, bindings, config["profile_id"])
            if counter is not None:
                from .shared.native_budget_reservation import validate_parent_budget_reservation

                validate_parent_budget_reservation(coordinator.database.path, request)
            _assert_accounted_routes(request, binding, helpers, counter)
            accounting_scope = _native_instrumentation.scope(counter)
            accounting_scope.__enter__()
            if "callback_contract" in binding:
                if plugin_session is None:
                    raise ValueError("CALLBACK_SESSION_LIFETIME_REQUIRED")
                _assert_execution_guard(request, binding, helpers)
                guard = request["operation"]["kwargs"]["__marvd_guard_v3"]
                # Establish a managed document association only after native-path
                # guard validation. Later callback checks observe the actual path.
                document_binding = {"id": request["document_id"], "path": guard["project_path"]}
                plugin_session["document_binding"] = document_binding

                def actual_context(document_binding=document_binding):
                    actual_path = helpers["_scene_snapshot"]().get("project_path")
                    current = plugin_session.get("document_binding")
                    matches = (
                        current == document_binding
                        and type(actual_path) is str
                        and Path(actual_path).resolve() == Path(document_binding["path"]).resolve()
                    )
                    return instance, document_binding["id"] if matches else "DOCUMENT_CHANGED"

                from .external_plugin import dispatch_external_callback

                return dispatch_external_callback(
                    request,
                    port,
                    plugin_session=plugin_session,
                    bindings=bindings,
                    live_context=actual_context,
                )
            native_request = {
                **request,
                "operation": {
                    **request["operation"],
                    "kwargs": {
                        key: value
                        for key, value in request["operation"]["kwargs"].items()
                        if key != "__marvd_guard_v3"
                    },
                },
            }
            from .shared.call_binding import normalize_call

            native_request["operation"] = normalize_call(native_request["operation"], binding)
            call, codec = _prepare_call(native_request, binding, helpers)
            readback = _prepare_postcondition(
                native_request["operation"],
                binding,
                config,
                execution_guard=request["operation"]["kwargs"].get("__marvd_guard_v3"),
                helpers=helpers,
            )
            validate_request(request, secret, instance=instance, now=time.time())
            guard_request = {
                **native_request,
                "operation": {
                    **native_request["operation"],
                    "kwargs": {
                        **native_request["operation"]["kwargs"],
                        "__marvd_guard_v3": request["operation"]["kwargs"].get("__marvd_guard_v3"),
                    },
                },
            }
            _assert_execution_guard(guard_request, binding, helpers)
            _reserve_native_mutation_tail(counter, native_request["operation"], binding, readback)
            with _command_fence_scope(request, instance=instance, config=config):
                mark_native_entry()
                started = True
                result = _evaluate_call(native_request, binding, call, readback, codec)
                if counter is not None and counter.blocked:
                    raise ValueError("NATIVE_CALL_BUDGET_INSUFFICIENT")
        except Exception as error:
            # Exception strings can contain paths/credentials; expose a fixed code.
            reason = (
                "NATIVE_CALL_OR_SERIALIZATION_UNCERTAIN"
                if started
                else "DISPATCH_PRECONDITION_FAILED"
            )
            if not started and isinstance(error, ValueError) and str(error) in _REFUSAL_CODES:
                reason = str(error)
            result = evaluate_result(
                request_id=request_id,
                rule=binding["return_rule"] if binding else "Unresolved",
                effects=frozenset(binding["effects"]) if binding else frozenset(),
                native_started=started,
                exception=error,
                evidence_origin="md_native" if started else "host_observation",
            ).to_dict()
            result["reason_code"] = reason
            if counter is not None and counter.blocked:
                result["reason_code"] = "NATIVE_CALL_BUDGET_INSUFFICIENT"
        finally:
            if accounting_scope is not None:
                accounting_scope.__exit__(None, None, None)
        _quarantine_pattern_scene_replacement(
            request, result, primary_started=started, plugin_session=plugin_session
        )
        _finish_native_accounting(counter, result)
        return port.write_result(request_id, result)
    return None


def dispatch_one_v4(
    *,
    config: dict[str, Any],
    instance: InstanceIdentity,
    secret: bytes,
    bindings: dict[str, Any],
    helpers: dict[str, Any],
    database: StateDatabase,
    authority_root: str,
    accepted_versions: tuple[int, ...],
    clock=time.time,
) -> dict[str, Any] | None:
    """Candidate kernel entry (04.D): claim one exact v4 command, call native once, publish receipt.

    The v4 path never reads the legacy v3 inbox: a command that is not published to this exact
    instance queue is never executed, and a refused original is quarantined with its bytes instead
    of being deleted or retried. The OS execution guard is held across entry, the native call and
    the signed receipt file.
    """
    _main_thread()
    from .ipc_files import quarantine, read_envelope
    from .ipc_v4 import CommandPaths, DispatcherPortV4, ExecutionRefused
    from .shared.command_v4 import parse_command
    from .shared.fence import FenceAuthority
    from .state.execution import ExecutionStore

    paths = CommandPaths(local_io_root(Path(config["state_root"]) / "queue"), instance)
    paths.ensure()
    execution = ExecutionStore(database, clock=clock)
    # Eligible issued commands come from the database in issue order, not from the first 128 file
    # names on disk: a directory full of completed commands can no longer starve a new request,
    # and a terminal command is never selected again (M02 D-M02.5, RW-018).
    issued = execution.issued_commands(instance_process_key=instance.key, limit=MAX_QUEUE_SCAN)
    candidates = []
    issued_ids = set()
    for row in issued:
        try:
            source = paths.file("commands", str(row["request_id"]))
        except ValueError:
            continue
        issued_ids.add(str(row["request_id"]))
        candidates.append((str(row["request_id"]), source, row["expires_at"]))
    # A v4 command file the database never issued can never be entered (entry is a CAS over the
    # issued row), so it is inventoried once instead of being re-scanned on every tick.
    orphans = []
    with os.scandir(paths.commands) as entries:
        for entry in entries:
            if len(orphans) >= MAX_QUEUE_SCAN:
                break
            if (
                entry.is_file(follow_symlinks=False)
                and entry.name.endswith(".json")
                and Path(entry.name).stem not in issued_ids
            ):
                orphans.append(Path(entry.path))
    for orphan in orphans:
        try:
            permit = execution.permit(strict_uuid(orphan.stem))
        except ValueError:
            permit = None
        if (
            permit
            and permit["physical_instance_key"] == instance.key
            and permit["state"] == "issued"
        ):
            # Its file may have appeared after the issued-row snapshot or beyond its scan limit.
            continue
        try:
            quarantine(paths.quarantine, orphan)
        except OSError as error:
            # Cleanup of a finished file must never abort the dispatch of a pending one: when the
            # source is simply gone the goal is already met, and anything else is recorded.
            record_kernel_fault(
                str(config["state_root"]),
                pid=os.getpid(),
                phase="orphan_quarantine",
                error=error,
                detail={"file": orphan.name},
            )
    for request_id, source, expires_at in candidates:
        if not source.is_file():
            # The publisher commits the permit before it atomically exposes the signed file.
            if clock() >= expires_at:
                execution.revoke_issued(request_id, reason_code="COMMAND_FILE_MISSING")
            continue
        try:
            request_id = strict_uuid(request_id)
            parsed = parse_command(
                read_envelope(source),
                secret,
                instance=instance,
                now=clock(),
                authority_root=authority_root,
                accepted_versions=accepted_versions,
            )
            if parsed.request_id != request_id:
                raise ValueError("COMMAND_ID_MISMATCH")
        except (ValueError, OSError) as refused:
            try:
                quarantine(paths.quarantine, source)
            except OSError as move_error:
                record_kernel_fault(
                    str(config["state_root"]),
                    pid=os.getpid(),
                    phase="command_quarantine",
                    error=move_error,
                    detail={"file": source.name},
                )
            record_kernel_fault(
                str(config["state_root"]),
                pid=os.getpid(),
                phase="dispatch_command_refused",
                error=refused,
                detail={"request_id": str(request_id), "quarantined": source.name},
            )
            continue
        request = dict(parsed.request_view)
        binding = bindings.get(request["operation"]["capability_id"])
        if not isinstance(binding, dict):
            # An unknown binding is a finite, authenticated refusal, not a silent retry loop.
            execution.revoke_issued(request_id, reason_code="BINDING_UNKNOWN")
            continue
        port = DispatcherPortV4(
            paths,
            execution,
            secret=secret,
            authority_root=authority_root,
            config_sha256=compute_config_digest(config),
            contract_sha256=binding["contract_sha256"],
            instance_process_key=instance.key,
            clock=clock,
            authority=FenceAuthority(authority_root),
        )
        try:
            with port.claim(request_id) as claimed:
                started = False
                counter = _dispatch_counter(request)
                accounting_scope = None
                try:
                    native_request = {
                        **request,
                        "operation": {
                            **request["operation"],
                            "kwargs": {
                                key: value
                                for key, value in request["operation"]["kwargs"].items()
                                if key != "__marvd_guard_v3"
                            },
                        },
                    }
                    binding = _binding(request, bindings, config["profile_id"])
                    if counter is not None:
                        from .shared.native_budget_reservation import (
                            validate_parent_budget_reservation,
                        )

                        validate_parent_budget_reservation(database.path, request)
                    _assert_accounted_routes(request, binding, helpers, counter)
                    accounting_scope = _native_instrumentation.scope(counter)
                    accounting_scope.__enter__()
                    from .shared.call_binding import normalize_call

                    native_request["operation"] = normalize_call(
                        native_request["operation"], binding
                    )
                    call, codec = _prepare_call(native_request, binding, helpers)
                    readback = _prepare_postcondition(
                        request["operation"],
                        binding,
                        config,
                        execution_guard=request["operation"]["kwargs"].get("__marvd_guard_v3"),
                        helpers=helpers,
                    )
                    _assert_execution_guard(request, binding, helpers)
                    _reserve_native_mutation_tail(
                        counter, native_request["operation"], binding, readback
                    )
                    started = True
                    result = _evaluate_call(native_request, binding, call, readback, codec)
                    if counter is not None and counter.blocked:
                        raise ValueError("NATIVE_CALL_BUDGET_INSUFFICIENT")
                    entry_state = "returned"
                except Exception as error:
                    # Exception strings can contain paths/credentials; expose a fixed code.
                    reason = (
                        "NATIVE_CALL_OR_SERIALIZATION_UNCERTAIN"
                        if started
                        else "DISPATCH_PRECONDITION_FAILED"
                    )
                    if (
                        not started
                        and isinstance(error, ValueError)
                        and str(error) in _REFUSAL_CODES
                    ):
                        reason = str(error)
                    result = evaluate_result(
                        request_id=request_id,
                        rule=binding["return_rule"] if binding else "Unresolved",
                        effects=frozenset(binding["effects"]) if binding else frozenset(),
                        native_started=started,
                        exception=error,
                        evidence_origin="md_native" if started else "host_observation",
                    ).to_dict()
                    result["reason_code"] = reason
                    if counter is not None and counter.blocked:
                        result["reason_code"] = "NATIVE_CALL_BUDGET_INSUFFICIENT"
                    entry_state = "entry_committed"
                finally:
                    if accounting_scope is not None:
                        accounting_scope.__exit__(None, None, None)
                _quarantine_pattern_scene_replacement(request, result, primary_started=started)
                _finish_native_accounting(counter, result)
                return port.write_receipt(
                    claimed,
                    result,
                    native_entry_state=entry_state,
                    return_kind=binding.get("return_kind", "synchronous"),
                )
        except ExecutionRefused as refused:
            # An entry refusal is a decision, not a silence: the command stays issued and the job
            # waits for it, so the reason has to be readable without a debugger.
            record_kernel_fault(
                str(config["state_root"]),
                pid=os.getpid(),
                phase="entry_refused",
                error=refused,
                detail={"request_id": request_id, **dict(refused.detail or {})},
            )
            continue
    return None


def _pending_bootstrap_ticket(
    sidecar_path: str,
    *,
    config: dict[str, Any],
    process: dict[str, Any],
    wrapper_path: str,
    bundle_id: str,
    secret: bytes,
) -> dict[str, Any] | None:
    """The pending signed intent, with an expired one archived instead of wedging this entry.

    An intent past its expiry is refused by every reader forever (its expiry is monotonic), so it
    can never be the delivery this invocation has to answer. Leaving it in place made
    read_bootstrap_trigger raise before any dispatch, which wedged every later ticket-free call of
    that instance (measured 2026-09-23: the broker archives its own expired intent before a wake,
    but a click that never landed left one behind and the kernel refused everything afterwards).
    Here the expired intent is archived with its bytes and the invocation continues ticket-free. A
    live intent is never touched, and every other refusal still raises unchanged.
    """
    from .shared.bootstrap import BootstrapMismatch, retire_expired_bootstrap_intent

    try:
        return read_bootstrap_trigger(
            sidecar_path,
            config=config,
            process=process,
            wrapper_path=wrapper_path,
            bundle_id=bundle_id,
            secret=secret,
        )
    except BootstrapMismatch as refusal:
        if getattr(refusal, "reason_code", None) != "BOOTSTRAP_INTENT_EXPIRED":
            raise
        detail = {
            "bootstrap_trigger_path": str(bootstrap_trigger_path(sidecar_path, int(process["pid"])))
        }
        try:
            retired = retire_expired_bootstrap_intent(
                sidecar_path, pid=int(process["pid"]), secret=secret
            )
        except Exception as error:  # noqa: BLE001 - bookkeeping never replaces the dispatch
            record_kernel_fault(
                str(config["state_root"]),
                pid=int(process["pid"]),
                phase="expired_bootstrap_intent_archive_failed",
                error=error,
                detail=detail,
            )
            return None
        detail["archived_path"] = (retired or {}).get("archived_path")
        detail["archived_sha256"] = (retired or {}).get("sha256")
        record_kernel_fault(
            str(config["state_root"]),
            pid=int(process["pid"]),
            phase="expired_bootstrap_intent_archived",
            error=refusal,
            detail=detail,
        )
        return None


def _bootstrap_build(actual):
    key = digest(
        {name: actual[name] for name in ("pid", "process_created_at", "executable_identity")}
    )
    if key in _BOOTSTRAP_BUILDS:
        return loads(canonical_bytes(_BOOTSTRAP_BUILDS[key]))
    md_build = {"value": None, "source": None, "observed": False}
    utility = _native_import("utility_api")
    for name in ("GetCLOVersion", "GetVersion"):
        function = getattr(utility, name, None)
        if callable(function):
            try:
                value = function()
                canonical_bytes(value)
                if type(value) not in (str, int) or not str(value):
                    continue
                md_build = {"value": value, "source": "utility_api." + name, "observed": True}
                break
            except Exception:
                continue
    if not md_build["observed"] and actual.get("executable_version"):
        md_build = {
            "value": actual["executable_version"],
            "source": "executable_version_resource",
            "observed": True,
        }
    _BOOTSTRAP_BUILDS[key] = loads(canonical_bytes(md_build))
    return md_build


def main(
    sidecar_path: str, bundle_id: str, wrapper_path: str, *, resident: bool = False
) -> dict[str, Any] | None:
    _main_thread()
    root = Path(__file__).resolve().parent
    manifest = verify_bundle(root, bundle_id)
    profile = bundle_profile(manifest)
    config = load_bridge_config(sidecar_path)
    if (
        config["plugin_bundle_sha256"] != bundle_id
        or config["server_bundle_sha256"] != manifest["server_bundle_sha256"]
        or config["shared_codec_sha256"] != manifest["files"]["shared/codec.py"]
    ):
        raise ValueError("CONFIG_BUNDLE_MISMATCH")
    secret = read_secret(config)
    actual = observe_process_identity(os.getpid())
    bootstrap_ticket = _pending_bootstrap_ticket(
        sidecar_path,
        config=config,
        process=actual,
        wrapper_path=wrapper_path,
        bundle_id=bundle_id,
        secret=secret,
    )
    key = str(Path(sidecar_path).resolve())
    configuration_digest = compute_config_digest(config)
    session = _SESSIONS.get(key)
    if session is None:
        identity = {
            name: actual[name] for name in ("pid", "process_created_at", "executable_identity")
        }
        identity["plugin_session_nonce"] = str(uuid.uuid4())
        session = {
            "config_sha256": configuration_digest,
            "instance": identity,
            "helpers": _legacy_helpers(root / "marvd_mcp_dispatcher.py", config),
        }
        _SESSIONS[key] = session
    if "qt_observation.py" in manifest["files"] and "qt_initialized" not in session:
        session["qt_initialized"] = True
        try:
            from .qt_observation import create_qt_observation_module

            session["helpers"]["V3_QT_OBSERVATION"] = create_qt_observation_module(
                root / "dependencies" / "qt", host_executable=sys.executable
            )
        except Exception as error:
            session["helpers"]["V3_QT_UNAVAILABLE"] = (
                getattr(error, "reason_code", None) or "QT_BINDING_INITIALIZATION_FAILED"
            )
            record_kernel_fault(
                config['state_root'],
                pid=os.getpid(),
                phase='qt_binding_initialization',
                error=error,
                detail={'reason_code': session['helpers']['V3_QT_UNAVAILABLE']},
            )
    if session["config_sha256"] != configuration_digest:
        raise ValueError("CONFIG_CHANGED_NEW_SESSION_REQUIRED")
    if any(
        session["instance"][name] != actual[name]
        for name in ("pid", "process_created_at", "executable_identity")
    ):
        raise ValueError("PLUGIN_PROCESS_IDENTITY_CHANGED")
    # Fresh OS process identity was checked above. Version SDK calls occur only
    # once in bootstrap, never as free work before a later accepted request.
    md_build = _bootstrap_build(actual)
    session["helpers"]["V3_MD_BUILD"] = md_build
    session["helpers"]["V3_EXECUTABLE_IDENTITY"] = actual["executable_identity"]
    session["helpers"]["V3_BUNDLE_ID"] = bundle_id
    # Runtime contracts identify executable plugin code independently of the
    # binding/config data built FROM that runtime observation (no hash cycle).
    session["helpers"]["V3_PLUGIN_CODE_HASH"] = digest(
        {path: checksum for path, checksum in manifest["files"].items() if path.endswith(".py")}
    )
    write_bootstrap_receipt(
        sidecar_path,
        config=config,
        instance=session["instance"],
        wrapper_path=wrapper_path,
        bundle_id=bundle_id,
        md_build=md_build,
        secret=secret,
        challenge=bootstrap_ticket["challenge"] if bootstrap_ticket else None,
    )
    from .shared.pump_protocol import pump_path
    from .shared.ui_pump import ensure_pump

    instance = InstanceIdentity.from_mapping(session["instance"])

    def pending() -> bool:
        if bootstrap_trigger_path(sidecar_path, actual["pid"]).exists():
            return False
        if profile["version"] == CANDIDATE_PROFILE_VERSION:
            from .ipc_v4 import CommandPaths

            directory = CommandPaths(
                local_io_root(Path(config["state_root"]) / "queue"), instance
            ).commands
        else:
            directory = QueuePaths(
                local_io_root(Path(config["state_root"]) / "queue"), instance
            ).inbox
        return directory.is_dir() and next(directory.glob("*.json"), None) is not None

    def drain() -> dict[str, Any] | None:
        if compute_config_digest(load_bridge_config(sidecar_path)) != configuration_digest:
            raise ValueError("CONFIG_CHANGED_NEW_SESSION_REQUIRED")
        verify_bundle(root, bundle_id)
        return _dispatch_session(config, profile, instance, secret, session, root)

    if resident:
        ensure_pump(
            key,
            state_path=pump_path(Path(config["state_root"]), actual["pid"]),
            secret=secret,
            identity=session["instance"],
            bundle_id=bundle_id,
            drain=drain,
            pending=pending,
        )
    if bootstrap_ticket is not None:
        # This explicit action MUST NOT process an inbox, including a concurrently
        # published request for an already known plugin session.
        try:
            bootstrap_trigger_path(sidecar_path, actual["pid"]).unlink()
        except OSError as error:
            # The native starter holds this exact authenticated challenge
            # without delete sharing until it observes the signed receipt.
            # Preserve it for that observer; never turn bootstrap into dispatch.
            if os.name != 'nt' or getattr(error, 'winerror', None) != 32:
                raise
        return None
    return _dispatch_session(config, profile, instance, secret, session, root)


def _dispatch_session(config, profile, instance, secret, session, root):
    """One native entry shared by the menu bootstrap and resident UI pump."""
    _main_thread()
    bindings = loads((root / "native_bindings.json").read_bytes())
    if not isinstance(bindings, dict):
        raise ValueError("INVALID_NATIVE_BINDINGS")
    # Both server and plugin use precisely this DB and the same journal CAS. The
    # plugin refuses a missing DB; installation/probe cannot create ready actions.
    database_path = Path(config["state_root"]) / "state-v3.sqlite3"
    if not database_path.is_file():
        return None  # Bootstrap-only invocation, with no queue/native mutation.
    # The candidate kernel takes a bounded wait; the legacy v3 transport keeps fail-fast SQLite
    # for its own outer budget, which ipc_v3 enforces. Opening this database is a write
    # transaction (schema/version check), and the broker reads it while a v4 command is in
    # flight, so a fail-fast open turned a transient lock into a silently skipped command: the
    # entry raised before dispatch_one_v4, the command stayed issued, and the job settled
    # REQUEST_UNCERTAIN with no marker, no quarantine and no receipt (measured 2026-09-23).
    try:
        database = StateDatabase(
            database_path,
            clock=time.time,
            busy_timeout=(
                V4_DATABASE_BUSY_TIMEOUT_SECONDS
                if profile["version"] == CANDIDATE_PROFILE_VERSION
                else 0
            ),
        )
    except BaseException as error:  # noqa: BLE001 - the host swallows this otherwise
        record_kernel_fault(
            str(config["state_root"]),
            pid=instance.pid,
            phase="state_database_open",
            error=error,
            detail={"database_path": str(database_path)},
        )
        raise
    if profile["version"] == CANDIDATE_PROFILE_VERSION:
        # The candidate profile dispatches only the v4 wire (CD-016); the legacy v3 inbox is never
        # scanned here and the authority root comes from the installed profile record (CD-017).
        try:
            return dispatch_one_v4(
                config=config,
                instance=instance,
                secret=secret,
                bindings=bindings,
                helpers=session["helpers"],
                database=database,
                authority_root=profile["authority_root"],
                accepted_versions=profile["accepted_versions"],
            )
        except BaseException as error:  # noqa: BLE001 - the host swallows this otherwise
            record_kernel_fault(
                str(config["state_root"]), pid=instance.pid, phase="dispatch_one_v4", error=error
            )
            raise
    return dispatch_one(
        config=config,
        instance=instance,
        secret=secret,
        bindings=bindings,
        helpers=session["helpers"],
        coordinator=InstanceCoordinator(database),
        plugin_session=session,
    )
