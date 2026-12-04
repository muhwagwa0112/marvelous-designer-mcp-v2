"""Resident Marvelous Designer dispatcher for MarvD MCP v2.

The Plug-in menu installs a main-thread pump and handles one legacy request.
Background callbacks handle only signed requests addressed to this MD process,
performing one allow-listed operation per callback and returning to the UI.
"""

from __future__ import annotations

import builtins
import hashlib
import hmac
import importlib
import importlib.util
import json
import math
import os
import sys
import traceback
import uuid
from contextlib import contextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic, perf_counter, sleep
from typing import Any

PROTOCOL_VERSION = 2
API_MODULES = {
    "export_api",
    "import_api",
    "pattern_api",
    "fabric_api",
    "utility_api",
    "rest_api",
}
OPTION_MODULE = "ApiTypes"
LOCAL_APP_DATA = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
STATE_ROOT = Path(os.environ.get("MARVD_MCP_STATE", LOCAL_APP_DATA / "MarvD" / "MCP" / "v2"))
REQUESTS_DIR = STATE_ROOT / "requests"
PROCESSING_DIR = STATE_ROOT / "processing"
RESPONSES_DIR = STATE_ROOT / "responses"
CALLBACKS_DIR = STATE_ROOT / "callbacks"
FAILED_DIR = STATE_ROOT / "failed"
SECRET_PATH = STATE_ROOT / "secret.bin"
PUMPS_DIR = STATE_ROOT / "pumps"
MAX_REQUEST_BYTES = 4 * 1024 * 1024


def _canonical(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    ).encode("utf-8")


def _sign(value: dict[str, Any], secret: bytes) -> str:
    unsigned = {key: item for key, item in value.items() if key != "signature"}
    return hmac.new(secret, _canonical(unsigned), hashlib.sha256).hexdigest()


def _verify(value: dict[str, Any], secret: bytes) -> bool:
    supplied = str(value.get("signature", ""))
    return bool(supplied) and hmac.compare_digest(supplied, _sign(value, secret))


def _atomic_write_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        with temp.open("w", encoding="utf-8", newline="\n") as handle:
            json.dump(value, handle, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            handle.flush()
            os.fsync(handle.fileno())
        deadline = monotonic() + 1.0
        delay = 0.002
        while True:
            try:
                os.replace(temp, path)
                return
            except PermissionError:
                if os.name != "nt" or monotonic() >= deadline:
                    raise
                remaining = deadline - monotonic()
                if remaining <= 0:
                    raise
                sleep(min(delay, remaining))
                delay = min(delay * 2, 0.05)
    finally:
        with suppress(OSError):
            if temp.exists():
                temp.unlink()


def _safe_call(module_name: str, names: tuple[str, ...], *args: Any) -> Any:
    module = _guarded_import(module_name)
    last_error = None
    for name in names:
        function = getattr(module, name, None)
        if not callable(function):
            continue
        try:
            return function(*args)
        except TypeError as error:
            if _dispatch_state().get("active_authoring_context"):
                # A native TypeError does not prove that the call had no effects.
                raise
            last_error = error
    if last_error:
        raise last_error
    raise AttributeError(f"None of {names!r} exists in {module_name}")


def _scene_snapshot() -> dict[str, Any]:
    snapshot: dict[str, Any] = {}
    calls = {
        "project_name": ("utility_api", ("GetProjectNameW", "GetProjectName")),
        "project_path": ("utility_api", ("GetProjectFilePathW", "GetProjectFilePath")),
        "version": ("utility_api", ("GetCLOVersion", "GetVersion")),
        "pattern_count": ("pattern_api", ("GetPatternCount",)),
        "fabric_count": ("fabric_api", ("GetFabricCount",)),
    }
    for key, (module, names) in calls.items():
        try:
            if key == "version":
                try:
                    snapshot[key] = _safe_call(module, names)
                except AttributeError:
                    # MD 2026 has no GetCLOVersion; it exposes the build as three integers.
                    snapshot[key] = ".".join(
                        str(_safe_call(module, (name,)))
                        for name in ("GetMajorVersion", "GetMinorVersion", "GetPatchVersion")
                    )
            elif key == "fabric_count":
                try:
                    snapshot[key] = _safe_call(module, names, False)
                except TypeError:
                    snapshot[key] = _safe_call(module, names)
            else:
                snapshot[key] = _safe_call(module, names)
        except Exception:
            snapshot[key] = None
    return snapshot


def _scene_fingerprint() -> str:
    return hashlib.sha256(_canonical(_scene_snapshot())).hexdigest()


def _serialize(value: Any, depth: int = 0) -> Any:
    return _shared_module("native_dto").serialize(value, depth)


def _decode_enum(value: dict) -> Any:
    """{"$enum": "CloApiAnchorPoint", "name": "..."} (or "value": int) -> that ApiTypes member.

    Dotted names reach nested enums ("MaterialPropertyOptions.Type"). Only members listed
    in the enum's __members__ are accepted, so no arbitrary attribute is ever reached.
    """
    enum_name = value.get("$enum")
    if (
        not isinstance(enum_name, str)
        or set(value) - {"$enum", "name", "value"}
        or ("name" in value) == ("value" in value)
    ):
        raise ValueError('Enum reference needs "$enum" and exactly one of "name" or "value"')
    target: Any = importlib.import_module(OPTION_MODULE)
    for part in enum_name.split("."):
        if not part.isidentifier() or part.startswith("_"):
            raise ValueError(f"Invalid enum type: {enum_name}")
        target = getattr(target, part, None)
        if target is None:
            raise ValueError(f"Unknown ApiTypes enum: {enum_name}")
    members = getattr(target, "__members__", None)
    if not hasattr(members, "items"):
        raise ValueError(f"{enum_name} is not an enum")
    members = dict(members.items())
    if "name" in value:
        if value["name"] not in members:
            raise ValueError(
                f"{enum_name} has no member {value['name']!r}; one of {sorted(members)}"
            )
        return members[value["name"]]
    for member in members.values():
        try:
            if int(member) == value["value"]:
                return member
        except (TypeError, ValueError):
            continue
    raise ValueError(f"{enum_name} has no member with value {value['value']!r}")


def _native_argument_call(function, *args):
    """Account for native DTO constructors and property setters, not just APIs.

    Building a local in-memory ApiTypes DTO option object has no side effect on
    MD's document, so it debits budget and marks dispatch_native_entered without
    marking authoring_native_entered (which would turn pre-call DTO validation
    errors into unrecoverable unknown_outcome locks).
    """
    _assert_authoring_epoch()
    state = _dispatch_state()
    budget = state.get("native_call_budget")
    if budget is not None:
        budget.debit()
    state["dispatch_native_entered"] = True
    return function(*args)


def _native_argument_cost(value):
    if isinstance(value, list):
        return sum(_native_argument_cost(child) for child in value)
    if not isinstance(value, dict):
        return 0
    fields = value.get("fields", {})
    own = (
        1 + len(fields)
        if (value.get("$codec") == "native" or value.get("$type")) and isinstance(fields, dict)
        else 0
    )
    return own + sum(_native_argument_cost(child) for child in value.values())


def _decode_native_codec(value):
    """Use the shared codec, registering only actual public ApiTypes DTOs.

    Class descriptors supply field membership; native setters enforce their
    concrete value types. Before any factory runs, the codec validates envelope
    shape and registered field membership throughout the tagged subtree. Native
    value-type enforcement occurs at assignment, not in that metadata check.
    Tuple/map and nested native envelopes retain their existing codec meanings.
    """
    codec = _shared_module("codec")
    codec.canonical_bytes(value)
    api_types = importlib.import_module(OPTION_MODULE)
    registrations = {}

    def collect(item):
        if isinstance(item, list):
            for child in item:
                collect(child)
        elif isinstance(item, dict):
            if item.get("$codec") == "native":
                name = item.get("type")
                if not isinstance(name, str) or not name.isidentifier() or name.startswith("_"):
                    raise ValueError("Invalid native option type")
                cls = getattr(api_types, name, None)
                if not isinstance(cls, type):
                    raise ValueError("Unknown ApiTypes class: " + name)
                if name not in registrations:
                    fields = []
                    for field in _shared_module("native_dto").public_data_fields(cls):
                        descriptor = next(
                            (vars(base)[field] for base in cls.__mro__ if field in vars(base)), None
                        )
                        writable = (
                            not isinstance(descriptor, property) or descriptor.fset is not None
                        )
                        fields.append(
                            codec.NativeField(
                                field,
                                read=lambda obj, key=field: getattr(obj, key),
                                # DTO type checking is performed by the real setter;
                                # no native getter/default is sampled or substituted.
                                validate=lambda child: None,
                                write=(
                                    lambda obj, child, key=field: _native_argument_call(
                                        setattr, obj, key, child
                                    )
                                )
                                if writable
                                else None,
                            )
                        )
                    registrations[name] = codec.NativeType(
                        name,
                        cls,
                        tuple(fields),
                        factory=lambda target=cls: _native_argument_call(target),
                    )
            for child in item.values():
                collect(child)

    collect(value)
    return codec.NativeCodec(tuple(registrations.values())).decode(value)


def _decode(value: Any) -> Any:
    if isinstance(value, list):
        return [_decode(item) for item in value]
    if not isinstance(value, dict):
        return value
    if "$codec" in value:
        return _decode_native_codec(value)
    if "$enum" in value:
        return _decode_enum(value)
    type_name = value.get("$type")
    if type_name:
        if not isinstance(type_name, str) or type_name.startswith("_"):
            raise ValueError("Invalid option type")
        extra_keys = sorted(k for k in value if k not in {"$type", "fields"})
        if extra_keys:
            if "fields" in value:
                raise ValueError(
                    f"Ambiguous {type_name} payload: unexpected top-level keys {extra_keys} "
                    "alongside 'fields'"
                )
            raise ValueError(
                f"{type_name} fields must be nested under 'fields' "
                f"(unexpected top-level keys: {extra_keys})"
            )
        module = importlib.import_module(OPTION_MODULE)
        option_type = getattr(module, type_name, None)
        if option_type is None or not callable(option_type):
            raise ValueError(f"Unknown ApiTypes class: {type_name}")
        instance = _native_argument_call(option_type)
        fields = value.get("fields", {})
        if not isinstance(fields, dict):
            raise ValueError("ApiTypes fields must be an object")
        for key, item in fields.items():
            if not isinstance(key, str) or key.startswith("_") or key not in dir(instance):
                raise ValueError(f"Invalid {type_name} field: {key}")
            _native_argument_call(setattr, instance, key, _decode(item))
        return instance
    return {str(key): _decode(item) for key, item in value.items()}


def _public_functions(module_name: str) -> list[dict[str, Any]]:
    module = importlib.import_module(module_name)
    functions: list[dict[str, Any]] = []
    for name, value in sorted(vars(module).items()):
        if name.startswith("_") or not name.isidentifier():
            continue
        if not callable(value) or isinstance(value, type):
            continue
        doc = getattr(value, "__doc__", None) or ""
        signatures = [line.strip() for line in doc.splitlines() if name in line and "(" in line]
        functions.append(
            {
                "name": name,
                "doc": doc[:12000],
                "signatures": signatures,
                "type": type(value).__name__,
            }
        )
    return functions


def _probe_runtime() -> dict[str, Any]:
    modules: dict[str, Any] = {}
    for module_name in sorted(API_MODULES):
        try:
            modules[module_name] = {"available": True, "functions": _public_functions(module_name)}
        except Exception as error:
            modules[module_name] = {"available": False, "error": str(error), "functions": []}

    option_types: list[dict[str, Any]] = []
    try:
        api_types = importlib.import_module(OPTION_MODULE)
        dto = _shared_module("native_dto")
        for name, value in sorted(vars(api_types).items()):
            if name.startswith("_") or not name.isidentifier():
                continue
            if not isinstance(value, type):
                continue
            fields = list(dto.public_data_fields(value))
            option_types.append(
                {
                    "name": name,
                    "fields": fields,
                    "constructor_called": False,
                    "field_values_observed": False,
                    "serializable_fields": [
                        field for field in dto.DTO_FIELDS.get(name, ()) if field in fields
                    ],
                }
            )
    except Exception as error:
        option_types.append({"name": "$error", "fields": [], "error": str(error)})
    return {
        "protocol_version": PROTOCOL_VERSION,
        "state_root": str(STATE_ROOT.resolve()),
        "scene": _scene_snapshot(),
        "modules": modules,
        "option_types": option_types,
        "authoring": _authoring_observation(),
    }


def _pattern_binding_contract():
    helper = _shared_module("native_pattern_binding")
    try:
        # Query this running process's executable, not sys.executable (which can
        # name the embedded Python installation) or a path supplied by a request.
        if os.name != "nt":
            raise OSError("Windows process-image observation unavailable")
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.GetModuleFileNameW.argtypes = [wintypes.HMODULE, wintypes.LPWSTR, wintypes.DWORD]
        kernel.GetModuleFileNameW.restype = wintypes.DWORD
        buffer = ctypes.create_unicode_buffer(32768)
        size = kernel.GetModuleFileNameW(None, buffer, len(buffer))
        if size == 0 or size >= len(buffer):
            raise OSError("Running process image path unavailable")
        return helper.qualify(
            _guarded_import("pattern_api"),
            buffer.value,
            md_build=helper.executable_build(buffer.value),
            python_abi=sys.implementation.cache_tag,
        )
    except (OSError, ImportError, AttributeError) as error:
        return {
            "contract": helper.CONTRACT,
            "available": False,
            "reason_code": "PATTERN_UNIT_EXECUTABLE_OBSERVATION_UNAVAILABLE",
            "detail": str(error)[:160],
        }


def _pattern_binding_source():
    state = _dispatch_state()
    _assert_authoring_epoch()
    return {
        "instance": state.get("instance"),
        "document_id": state.get("document_id"),
        "document_epoch": state.get("document_epoch"),
        "plugin_generation": _shared_generation(),
    }


def _authoring_observation():
    state = _dispatch_state()
    supported = bool(state.get("input_epoch_filter"))
    binding_contract = _pattern_binding_contract()
    creation_contract = _shared_module("native_pattern_binding").qualify_creation(
        _guarded_import("pattern_api") if binding_contract.get("available") else None,
        binding_contract,
    )
    sewing_contract = _shared_module("native_semantic_sewing").qualify(
        _guarded_import("pattern_api") if binding_contract.get("available") else None,
        binding_contract,
    )
    grainline_contract = _shared_module("native_grainline").qualify(
        _guarded_import("pattern_api") if binding_contract.get("available") else None,
        binding_contract,
    )
    arrangement_contract = _shared_module("native_semantic_arrangement").qualify(
        _guarded_import, binding_contract, _pattern_binding_source
    )
    material_inventory_contract = _shared_module("native_material_inventory").qualify(
        _guarded_import("pattern_api"), _guarded_import("fabric_api")
    )
    return {
        "mutation_ownership_contract": "authoring_v1" if supported else None,
        "stage_reference_contract": _shared_module("authoring_refs").REFERENCE_CONTRACT
        if supported
        else None,
        "native_call_budget_contract": _shared_module("native_call_budget").CONTRACT
        if supported
        else None,
        "native_call_budget_control_contract": "native_budget_control_v1" if supported else None,
        "native_call_budget_admission_contract": "journaled_authoring_context_v1"
        if supported
        else None,
        "reason_code": None if supported else "UI_INPUT_EPOCH_UNAVAILABLE",
        "input_epoch_binding": state.get("input_epoch_binding_observation"),
        "input_epoch_error": state.get("input_epoch_error"),
        "instance": state.get("instance"),
        "document_id": state.get("document_id"),
        "document_epoch": state.get("document_epoch"),
        "external_edit_scope": "spontaneous_ui_input_and_context_guarded_writers",
        "plugin_generation": _shared_generation(),
        "pattern_binding_contract": binding_contract,
        "pattern_creation_contract": creation_contract,
        "semantic_sewing_contract": sewing_contract,
        "semantic_grainline_contract": grainline_contract,
        "semantic_arrangement_contract": arrangement_contract,
        "material_inventory_contract": material_inventory_contract,
        "calibration_case_contract": _shared_module("calibration_cases").descriptor(
            _guarded_import("pattern_api")
        ),
        "scene": _scene_snapshot(),
    }


def _assert_authoring_epoch():
    state = _dispatch_state()
    context = state.get("active_authoring_context")
    if context and (
        context["document_epoch"] != state.get("document_epoch")
        or context["document_id"] != state.get("document_id")
    ):
        raise NativeInputError("AUTHORING_EXTERNAL_UI_INPUT")


def _guarded_import(name):
    module = importlib.import_module(name)
    budget = _dispatch_state().get("native_call_budget")
    if (
        not _dispatch_state().get("active_authoring_context")
        and budget is None
        and not _dispatch_state().get("authenticated_dispatch")
    ):
        return module

    class GuardedModule:
        _marvd_native_call_budget = budget

        def __getattr__(self, key):
            value = getattr(module, key)
            if not callable(value):
                return value

            def call(*args, **kwargs):
                _assert_authoring_epoch()
                if budget is not None:
                    budget.debit()
                _dispatch_state()["dispatch_native_entered"] = True
                if _dispatch_state().get("active_authoring_context"):
                    _dispatch_state()["authoring_native_entered"] = True
                return value(*args, **kwargs)

            call.__doc__ = getattr(value, "__doc__", None)
            return call

    return GuardedModule()


class NativeInputError(ValueError):
    pass


@contextmanager
def _native_json_input(path: str, *, binary: bool = False):
    """Keep Windows writers out until the native importer has consumed the file."""
    if os.name == "nt":
        import ctypes
        import msvcrt
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateFileW.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.LPVOID,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.HANDLE,
        ]
        kernel.CreateFileW.restype = wintypes.HANDLE
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel.CreateFileW(path, 0x80000000, 1, None, 3, 0x80, None)
        if handle == ctypes.c_void_p(-1).value:
            raise NativeInputError(
                "Pattern source cannot be opened for stable reading: "
                f"{ctypes.WinError(ctypes.get_last_error())}"
            )
        try:
            descriptor = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
        except Exception:
            kernel.CloseHandle(handle)
            raise
        stream = os.fdopen(descriptor, "rb")
    else:
        stream = open(path, "rb")  # noqa: SIM115 - closed by the shared `with stream:` below
    with stream:
        if binary:
            if os.fstat(stream.fileno()).st_size <= 0:
                raise NativeInputError("Pattern CPX source must be nonempty")
        else:
            validator = _shared_module("native_pattern_json")
            raw = stream.read(validator.MAX_BYTES + 1)
            validator.validate_native_pattern_json(raw)
        yield


def _preflight_pattern_edit(module, function, args, kwargs):
    validator = _shared_module("native_pattern_json")
    if function == "CreatePatternWithPoints":
        points = args[0] if args else kwargs.get("arg0", kwargs.get("_points"))
        if isinstance(points, (list, tuple)) and all(
            isinstance(p, (list, tuple)) and len(p) == 3 and p[2] == 0 for p in points
        ):
            validator.validate_straight_outline([p[:2] for p in points])
    elif function == "MovePatternPoint":
        values = list(args) if args else [kwargs.get(f"arg{i}") for i in range(4)]
        if len(values) != 4 or type(values[0]) is not int or type(values[1]) is not int:
            raise NativeInputError(
                "MovePatternPoint requires pattern index, point index and XY coordinates"
            )
        if values[0] < 0 or values[0] >= module.GetPatternCount() or values[1] < 0:
            raise NativeInputError("Point-edit target is outside the current pattern list")
        if any(type(v) not in (int, float) or not math.isfinite(v) for v in values[2:]):
            raise NativeInputError("Point-edit coordinates must be finite numbers")
        raw = json.loads(module.GetPatternInputInformation(values[0]))
        patterns = raw.get("Pattern InputInformation", [])
        if len(patterns) != 1:
            raise NativeInputError("Cannot resolve the point-edit outline")
        source = patterns[0]
        points, lines = source.get("PointList", [])[1:], source.get("LineList", [])[1:]
        if points and lines and all(line.get("Line type") == "Straight type" for line in lines):
            if [int(p["Point index"]) for p in points] != list(range(len(points))):
                raise NativeInputError("Point-edit outline indices are not consecutive")
            if not 0 <= values[1] < len(points):
                raise NativeInputError("Point-edit index is outside the current outline")
            proposed = [[float(p["Point positionX"]), float(p["Point positionY"])] for p in points]
            proposed[values[1]] = values[2:]
            validator.validate_straight_outline(proposed)


def _invoke_api(operation: dict[str, Any], before_native=None) -> Any:
    module_name = operation.get("module")
    function_name = operation.get("function")
    if module_name not in API_MODULES:
        raise ValueError(f"Module is not allow-listed: {module_name}")
    if (
        not isinstance(function_name, str)
        or not function_name.isidentifier()
        or function_name.startswith("_")
    ):
        raise ValueError("Invalid function name")
    module = _guarded_import(module_name)
    function = getattr(module, function_name, None)
    if not callable(function):
        raise AttributeError(f"{module_name}.{function_name} is not callable")
    try:
        raw = [operation.get("args", []), operation.get("kwargs", {})]
        _shared_module("codec").canonical_bytes(raw)
        cost = _native_argument_cost(raw)
        budget = _dispatch_state().get("native_call_budget")
        if cost and budget is not None:
            # Reserve DTO construction/setters, the API call, and the mandatory
            # final scene fingerprint. Its guarded fallback paths are bounded by
            # 2 project-name + 2 path + 3 version + 1 pattern + 2 fabric calls.
            budget.ensure(cost + 1 + 10)
        args = _decode(raw[0])
        kwargs = _decode(raw[1])
    except Exception as error:
        raise NativeInputError(str(error)) from error
    # Dispatcher control metadata is authenticated with the operation but is
    # never an argument to the native API itself.
    kwargs.pop("_native_call_budget", None)
    native_entered = False

    def call():
        nonlocal native_entered
        _assert_authoring_epoch()
        budget = _dispatch_state().get("native_call_budget")
        if budget is not None:
            budget.ensure(1)
        prev_authoring_entered = bool(_dispatch_state().get("authoring_native_entered"))
        prev_dispatch_entered = bool(_dispatch_state().get("dispatch_native_entered"))
        native_entered = True
        _dispatch_state()["authoring_native_entered"] = True
        if before_native is not None:
            before_native()
        try:
            return function(*args, **kwargs)
        except TypeError as error:
            msg = str(error)
            if (
                "incompatible function arguments." in msg
                and "The following argument types are supported:" in msg
            ):
                # Pybind11 overload resolution rejected the arguments BEFORE
                # invoking the underlying C++ MD API implementation.
                native_entered = False
                _dispatch_state()["authoring_native_entered"] = prev_authoring_entered
                _dispatch_state()["dispatch_native_entered"] = prev_dispatch_entered
                err = NativeInputError(msg)
                err.native_started = False
                raise err from error
            raise

    try:
        if module_name == "import_api" and function_name == "ImportTrim":
            source = args[0] if args else kwargs.get("arg0", kwargs.get("_filePath"))
            if isinstance(source, str) and Path(source).suffix.lower() == ".obj":
                raise NativeInputError(
                    "ImportTrim does not import OBJ geometry in the observed MD binding. "
                    "Use workflow.import_obj_trim (ImportFileW with ImportObjectType=1)."
                )
        if module_name == "utility_api" and function_name == "Simulate":
            _shared_module("simulation_limits").simulation_steps(args, kwargs)
        if module_name == "pattern_api" and function_name in {
            "CreatePatternWithPoints",
            "MovePatternPoint",
        }:
            _preflight_pattern_edit(module, function_name, args, kwargs)
        exchange = _shared_module("pattern_exchange")
        if exchange.is_scene_replacing_pattern_api(module_name, function_name):
            try:
                paths = exchange.raw_exchange_paths(function_name, args, kwargs)
            except ValueError as error:
                prefix = (
                    "RAW_PATTERN_JSON_IMPORT_ONLY: " if function_name == "ImportPatternJSON" else ""
                )
                raise NativeInputError(prefix + str(error)) from error
            if any(type(path) is not str or not Path(path).is_absolute() for path in paths):
                raise NativeInputError(function_name + " requires absolute file paths")
            path = paths[0]
            if len(paths) == 2:
                if Path(path).resolve() == Path(paths[1]).resolve():
                    raise NativeInputError("PATTERN_EXCHANGE_SOURCE_EQUALS_OUTPUT")
                if not Path(paths[1]).parent.is_dir():
                    raise NativeInputError("Pattern CPX output directory must already exist")
            source = (
                _native_json_input(path, binary=True)
                if function_name == "ImportPatternCPX"
                else _native_json_input(path)
            )
            with source:
                try:
                    value = call()
                finally:
                    if native_entered:
                        # Even False/exception can leave partial scene replacement. Never
                        # reuse the prior document, semantic locators, or rest mesh lineage.
                        # Keep active_authoring_context intact for signed receipt correlation.
                        state = _dispatch_state()
                        state["document_id"] = str(uuid.uuid4())
                        state["document_epoch"] = state.get("document_epoch", 0) + 1
                        state["mesh_epoch"] = state.get("mesh_epoch", 0) + 1
                        state["document_identity_reason"] = "pattern_exchange_effect_unverified"
                raise NativeInputError(
                    (
                        "PATTERN_JSON_IMPORT_EFFECT_UNVERIFIED"
                        if function_name == "ImportPatternJSON"
                        else "PATTERN_EXCHANGE_EFFECT_UNVERIFIED"
                    )
                    + ": "
                    + function_name
                    + " returned "
                    + repr(value)
                    + "; complete semantic/material/current-3D readback is unavailable. "
                    "Prior bindings are invalid; do not retry or continue this plan."
                )
        else:
            value = call()
    except NativeInputError as error:
        if not native_entered and getattr(error, "native_started", None) is None:
            error.native_started = False
        raise
    except (ValueError, TypeError, KeyError, OSError) as error:
        if not native_entered:
            wrapped = NativeInputError(str(error))
            wrapped.native_started = False
            raise wrapped from error
        raise
    if module_name == "export_api" and function_name in {"ExportZPrj", "ExportZPrjW"}:
        expected = args[0] if args and isinstance(args[0], str) else kwargs.get("_filePath")
        _validate_saved_project(value, expected)
    elif module_name == "fabric_api" and function_name == "AssignFabricToPattern":
        if value is not True:
            raise RuntimeError("AssignFabricToPattern did not return boolean success")
    return value


def _validate_saved_project(value: Any, expected: str | None = None) -> str:
    """Presence validation on the MD host; not a claim that the project can reopen."""
    if not isinstance(value, str) or not value.strip():
        raise RuntimeError("Project export returned an empty or invalid output path")
    path = Path(value)
    if not path.is_absolute():
        raise RuntimeError("Project export returned a relative output path")
    if expected is not None and path.resolve() != Path(expected).resolve():
        raise RuntimeError("Project export returned a different output path")
    if not path.is_file() or path.stat().st_size <= 0:
        raise RuntimeError("Project export did not produce a nonempty file")
    return value


def _save_project(path: str, thumbnail: bool = False) -> str:
    if not Path(path).is_absolute():
        raise ValueError("Project output path must be absolute")
    export_api = _guarded_import("export_api")
    for name in ("ExportZPrjW", "ExportZPrj"):
        function = getattr(export_api, name, None)
        if callable(function):
            # Both documented forms accept path and thumbnail. Never retry a
            # mutation after TypeError: the native call may already have effects.
            return _validate_saved_project(function(path, thumbnail), path)
    raise AttributeError("No project export function is available")


def _project_change_readback(name: str, path: str | None = None) -> dict[str, Any]:
    scene = _scene_snapshot()
    actual_path = scene.get("project_path")
    if name == "new_project":
        try:
            avatars = _safe_call("export_api", ("GetAvatarCount",))
        except (AttributeError, TypeError, RuntimeError):
            avatars = None
        verified = (
            type(scene.get("pattern_count")) is int
            and scene["pattern_count"] == 0
            and type(avatars) is int
            and avatars == 0
            and actual_path in {"", "NULL"}
        )
        scope = "empty_scene_and_project_path_readback"
    else:
        verified = (
            isinstance(actual_path, str)
            and bool(actual_path)
            and actual_path != "NULL"
            and os.path.normcase(str(Path(actual_path).resolve()))
            == os.path.normcase(str(Path(path).resolve()))
        )
        scope = "opened_project_path_readback"
    if verified:
        # A document replacement ends the prior document identity even when its
        # path/name equals a previously opened file. Its old grant cannot resume.
        state = _dispatch_state()
        state["document_id"] = str(uuid.uuid4())
        state["document_epoch"] = state.get("document_epoch", 0) + 1
    return {
        "status": "ok" if verified else "unknown_outcome",
        "native_started": True,
        "changed": True,
        "effect_state": "applied" if verified else "unknown",
        "postcondition_state": "passed" if verified else "unavailable",
        "success_scope": scope if verified else "call_returned",
        "reason_code": None if verified else "PROJECT_CHANGE_READBACK_UNAVAILABLE",
        "scene": scene,
    }


def _commit_pattern_draft(draft: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(draft, dict):
        raise NativeInputError("DRAFT_SCHEMA_INVALID")
    panels, seams = draft.get("panels"), draft.get("seams", [])
    if not isinstance(panels, list) or not panels or not isinstance(seams, list):
        raise NativeInputError("DRAFT_PANELS_OR_SEAMS_INVALID")
    if draft.get("requires_curve_binding"):
        raise NativeInputError("DRAFT_CURVE_NATIVE_BINDING_REQUIRED")
    prepared, ids = [], set()
    geometry = _shared_module("authoring_edits")
    # Preflight every panel/feature before loading or invoking any native route.
    for panel in panels:
        if not isinstance(panel, dict):
            raise NativeInputError("DRAFT_PANEL_INVALID")
        panel_id, name, rows = panel.get("id"), panel.get("name"), panel.get("points")
        if (
            not isinstance(panel_id, str)
            or not panel_id
            or panel_id in ids
            or not isinstance(name, str)
            or not name.strip()
            or "\0" in name
        ):
            raise NativeInputError("DRAFT_PANEL_ID_OR_NAME_INVALID")
        ids.add(panel_id)
        if not isinstance(rows, list) or not 3 <= len(rows) <= 4096:
            raise NativeInputError("DRAFT_OUTLINE_POINTS_INVALID")
        points = []
        for point in rows:
            if (
                not isinstance(point, (list, tuple))
                or len(point) != 3
                or any(type(v) not in (int, float) or not math.isfinite(v) for v in point[:2])
                or type(point[2]) is not int
            ):
                raise NativeInputError("DRAFT_POINT_INVALID")
            if point[2] != 0:
                raise NativeInputError("DRAFT_CURVE_NATIVE_BINDING_REQUIRED")
            points.append(tuple(point))
        xy = [(point[0], point[1]) for point in points]
        orientation = 1 if geometry._area(xy) > 0 else -1
        if not geometry._safe_polygon(xy, orientation):
            raise NativeInputError("DRAFT_OUTLINE_INVALID")
        internal = panel.get("internal_lines", [])
        if not isinstance(internal, list):
            raise NativeInputError("DRAFT_INTERNAL_LINES_INVALID")
        if internal:
            raise NativeInputError("DRAFT_INTERNAL_NATIVE_BINDING_READBACK_REQUIRED")
        prepared.append((panel_id, name, points))
    if seams:
        raise NativeInputError("DRAFT_SEAM_NATIVE_BINDING_READBACK_REQUIRED")
    pattern_api = _guarded_import("pattern_api")
    methods = {}
    for method in (
        "GetPatternCount",
        "GetPatternPieceName",
        "CreatePatternWithPoints",
        "SetPatternPieceName",
    ):
        methods[method] = getattr(pattern_api, method, None)
        if not callable(methods[method]):
            raise NativeInputError("DRAFT_NATIVE_ROUTE_UNAVAILABLE:" + method)

    def catalog():
        count = methods["GetPatternCount"]()
        if type(count) is not int or count < 0:
            raise NativeInputError("DRAFT_PATTERN_COUNT_INVALID")
        names = [methods["GetPatternPieceName"](index) for index in range(count)]
        if any(type(name) is not str for name in names):
            raise NativeInputError("DRAFT_PATTERN_NAME_READBACK_INVALID")
        return names

    prior = catalog()
    before_count = len(prior)
    created, names, panel_indices, native_returns = [], [], {}, []
    active_panel = None
    try:
        for panel_id, name, points in prepared:
            active_panel = panel_id
            if catalog() != prior:
                raise NativeInputError("DRAFT_CATALOG_CHANGED")
            value = methods["CreatePatternWithPoints"](points)
            native_returns.append(
                {
                    "panel_id": panel_id,
                    "function": "CreatePatternWithPoints",
                    "value": _serialize(value),
                }
            )
            if type(value) is not int or value < 0:
                raise NativeInputError("DRAFT_CREATED_INDEX_INVALID")
            observed = catalog()
            if len(observed) != len(prior) + 1 or value != len(prior) or observed[:-1] != prior:
                raise NativeInputError("DRAFT_CREATED_PATTERN_COUNT_OR_IDENTITY_MISMATCH")
            # Only the observed new index may be named; existing indices stay untouched.
            created.append(value)
            panel_indices[panel_id] = value
            returned = methods["SetPatternPieceName"](value, name)
            native_returns.append(
                {
                    "panel_id": panel_id,
                    "function": "SetPatternPieceName",
                    "value": _serialize(returned),
                }
            )
            if returned is not None:
                raise NativeInputError("DRAFT_NAME_RETURN_UNCONFIRMED")
            expected = prior + [name]
            if catalog() != expected:
                raise NativeInputError("DRAFT_CREATED_NAME_READBACK_MISMATCH")
            prior = expected
            names.append(name)
        return {
            "status": "ok",
            "native_started": True,
            "effect_state": "applied",
            "postcondition_state": "passed",
            "success_scope": "pattern_count_and_name_readback",
            "before_count": before_count,
            "after_count": len(prior),
            "created_indices": created,
            "created_names": names,
            "panel_indices": panel_indices,
            "native_returns": native_returns,
        }
    except Exception as error:
        # Never delete guessed indices or undo a known prefix after unknown native entry.
        return {
            "status": "unknown_outcome",
            "native_started": True,
            "effect_state": "unknown",
            "postcondition_state": "not_checked",
            "reason_code": str(error),
            "error": type(error).__name__ + ": " + str(error),
            "before_count": before_count,
            "created_indices": created,
            "created_names": names,
            "panel_indices": panel_indices,
            "native_returns": native_returns,
            "uncertain_panel_id": active_panel,
            "automatic_retry_allowed": False,
            "cleanup": "not_attempted",
        }


def _simulate_for(kwargs: dict[str, Any]) -> dict[str, Any]:
    """Run Simulate in <=10-step native calls until `steps` or a ~1.5 s time budget is reached.

    The per-call step cap is unchanged (each native call stays short and observable); only the
    request/response round trip and the viewport refresh are shared by the calls of one slice,
    and the caller re-dispatches the remainder, checking for cancellation in between.
    """
    limits = _shared_module("simulation_limits")
    steps, chunk = kwargs.get("steps"), kwargs.get("chunk", limits.MAX_NATIVE_SIMULATION_STEPS)
    budget = kwargs.get("budget_ms", 1500)
    if type(steps) is not int or not 1 <= steps <= 100000:
        raise NativeInputError("simulate_for needs 1..100000 steps")
    if type(chunk) is not int or not 1 <= chunk <= limits.MAX_NATIVE_SIMULATION_STEPS:
        raise NativeInputError("simulate_for chunk must be 1..10 steps")
    if type(budget) not in (int, float) or not 50 <= budget <= 10000:
        raise NativeInputError("simulate_for budget_ms must be 50..10000")
    utility_api = importlib.import_module("utility_api")
    started, done, ok, calls = perf_counter(), 0, True, 0
    while done < steps:
        _assert_authoring_epoch()
        count = min(chunk, steps - done)
        calls += 1
        _dispatch_state()["authoring_native_entered"] = True
        if utility_api.Simulate(count) is not True:
            ok = False
            break
        done += count
        if (perf_counter() - started) * 1000 >= budget:
            break
    refresh = _refresh_view()
    return {
        "ok": ok,
        "steps_done": done,
        "requested_steps": steps,
        "native_calls": calls,
        "elapsed_ms": int((perf_counter() - started) * 1000),
        "viewport_refresh": refresh.get("status"),
    }


def _workflow(name: str, kwargs: dict[str, Any]) -> Any:
    if name == "authoring_context":
        return _authoring_observation()
    if name == "observe_export_options_readonly_v1":
        helper = _shared_module("calibration_options")
        counter = _dispatch_state().get("native_call_budget")
        if counter is None or counter.limit != helper.CALL_LIMIT:
            raise NativeInputError("EXPORT_OPTION_FINITE_BUDGET_REQUIRED")
        types = importlib.import_module(OPTION_MODULE)
        fields = _shared_module("native_dto").public_data_fields(types.ImportExportOption)

        def construct():
            # Scope collection also spends calls. Reserve after its fresh read,
            # immediately before constructing and reading the DTO.
            counter.ensure(len(fields) + 1)
            return _guarded_import(OPTION_MODULE).ImportExportOption()

        def field_get(value, field):
            _assert_authoring_epoch()
            counter.debit()
            _dispatch_state()["dispatch_native_entered"] = True
            return getattr(value, field)

        def current_scope():
            return _shared_module("calibration_scope").document_scope(_authoring_observation())

        return helper.observe(
            kwargs,
            types,
            construct=construct,
            field_get=field_get,
            scope_observer=current_scope,
            export_function=getattr(importlib.import_module("export_api"), "ExportOBJW", None),
        )
    if name == "observe_calibration_targets_v1":
        return _shared_module("calibration_targets").observe(
            kwargs,
            load_module=_guarded_import,
            scope_observer=lambda: _shared_module("calibration_scope").document_scope(
                _authoring_observation()
            ),
        )
    if name in {"calibration_rectangle_2d_v1", "calibration_asymmetric_2d_v1"}:
        helper = _shared_module("calibration_cases")
        execute = helper.rectangle2d_v1 if name == helper.WORKFLOW else helper.asymmetric2d_v1
        return execute(
            kwargs,
            _guarded_import("pattern_api"),
            claim=_dispatch_state().get("active_calibration_claim"),
        )
    if name == "observe_pattern_binding":
        return _shared_module("native_pattern_binding").observe(
            kwargs,
            _guarded_import("pattern_api"),
            contract=_pattern_binding_contract(),
            source=_pattern_binding_source,
        )
    if name == "create_semantic_pattern":
        return _shared_module("native_pattern_binding").create(
            kwargs,
            _guarded_import("pattern_api"),
            contract=_pattern_binding_contract(),
            source=_pattern_binding_source,
        )
    if name == "semantic_sew":
        return _shared_module("native_semantic_sewing").execute(
            kwargs,
            _guarded_import("pattern_api"),
            pattern_contract=_pattern_binding_contract(),
            source=_pattern_binding_source,
            artifact_root=STATE_ROOT / "semantic-seam-observations",
        )
    if name == "set_semantic_grainline":
        return _shared_module("native_grainline").execute(
            kwargs,
            _guarded_import("pattern_api"),
            pattern_contract=_pattern_binding_contract(),
            source=_pattern_binding_source,
        )
    if name in {"observe_semantic_arrangement", "arrange_semantic_pattern"}:
        helper = _shared_module("native_semantic_arrangement")
        return (helper.observe if name == helper.READ_WORKFLOW else helper.execute)(
            kwargs,
            _guarded_import,
            pattern_contract=_pattern_binding_contract(),
            source=_pattern_binding_source,
        )
    if name == "observe_material_inventory":
        return _shared_module("native_material_inventory").observe(
            kwargs,
            _guarded_import("pattern_api"),
            _guarded_import("fabric_api"),
            source=_authoring_observation,
        )
    if name in {"list_graphic_styles", "place_graphic"}:
        return _shared_module("authoring_graphics").execute(name, kwargs, _guarded_import)
    if name in {"import_obj_trim", "arrangement_context", "arrange_pattern"}:
        return _shared_module("authoring_operations").execute(name, kwargs, _guarded_import)
    if name in {"morph_patterns", "delete_patterns", "pattern_bounds_3d"}:
        return _shared_module("authoring_edits").execute(name, kwargs, _guarded_import)
    if name == "api_batch":
        # Every call goes through the same allow-list, decoding and native preflights as a
        # single md_api_invoke; only the request/response round trip is shared.
        batch = _shared_module("authoring_batch")
        batch.validate(kwargs.get("calls"))
        returns = _shared_module("api_returns")
        contracts = {}
        for index, call in enumerate(kwargs["calls"]):
            module, function = call["module"], call["function"]
            if module not in API_MODULES or function.startswith("_"):
                raise NativeInputError("Batch function is not allow-listed")
            native = getattr(importlib.import_module(module), function, None)
            if not callable(native):
                raise NativeInputError(f"{module}.{function} is not callable")
            contracts[call.get("id", str(index))] = returns.resolve_return_contract(
                module, function, getattr(native, "__doc__", "")
            )
            if not returns.return_contract_available(
                module, function, contracts[call.get("id", str(index))]
            ):
                raise NativeInputError(f"RETURN_CONTRACT_UNAVAILABLE:{module}.{function}")

        def invoke_batch(operation):
            started = False

            def entered():
                nonlocal started
                started = True

            try:
                return _invoke_api(operation, before_native=entered)
            except Exception as error:
                if getattr(error, "native_started", None) is not False:
                    error.native_started = started
                raise

        return batch.execute(
            kwargs,
            invoke_batch,
            _serialize,
            return_contracts=contracts,
            evaluate_return=returns.evaluate_api_return,
            verify_return=lambda operation, value, rule: returns.verify_void_return(
                operation, value, rule, importlib.import_module, _invoke_api
            ),
            prepare_return=lambda operation, rule: returns.prepare_void_return(
                operation, rule, _guarded_import
            ),
        )
    if name == "simulate_for":
        return _simulate_for(kwargs)
    if name == "ping":
        return {"pong": True, "protocol_version": PROTOCOL_VERSION}
    if name == "scene_info":
        return _scene_snapshot()
    if name == "runtime_manifest":
        return _probe_runtime()
    if name == "checkpoint" or name == "save_project":
        raw_path = kwargs.get("path")
        if not isinstance(raw_path, str) or not raw_path.strip():
            raise NativeInputError(f"{name} requires a non-empty absolute 'path'")
        path = raw_path
        if not Path(path).is_absolute():
            raise NativeInputError("Project output path must be absolute")
        if name == "checkpoint" and Path(path).exists():
            raise NativeInputError("Checkpoint path must be new; refusing a stale checkpoint")
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        return {
            "path": _save_project(path, bool(kwargs.get("thumbnail", False))),
            "validation": "artifact_presence",
            "reopen_verified": False,
        }
    if name == "new_project":
        _safe_call("utility_api", ("NewProject",))
        return _project_change_readback(name)
    if name == "open_project":
        raw_path = kwargs.get("path")
        if not isinstance(raw_path, str) or not raw_path.strip():
            raise NativeInputError("open_project requires a non-empty absolute 'path'")
        path = raw_path
        if not Path(path).is_file():
            raise NativeInputError(f"Project file does not exist: {path}")
        if Path(path).suffix.lower() == ".zprj":
            import_api = _guarded_import("import_api")
            api_types = importlib.import_module(OPTION_MODULE)
            option = api_types.ImportZPRJOption()
            for key, value in {
                "bAppend": False,
                "bLoadGarment": True,
                "bLoadAvatar": True,
                "bLoadSceneAndProps": True,
                "bLoadRenderProperties": True,
                "bLoadCustomView": True,
            }.items():
                if hasattr(option, key):
                    setattr(option, key, value)
            function = getattr(import_api, "ImportZprjW", None)
            if function is None:
                function = import_api.ImportZprj
            loaded = function(path, option)
            if not loaded:
                raise RuntimeError(f"Project import failed: {path}")
        else:
            _safe_call("import_api", ("ImportFileW", "ImportFile"), path)
        return _project_change_readback(name, path)
    if name == "list_patterns":
        pattern_api = importlib.import_module("pattern_api")
        count = int(pattern_api.GetPatternCount())
        detailed = bool(kwargs.get("details", False))
        rows = []
        bindings = {
            "name": (("pattern_api", "GetPatternPieceName"),),
            "fabric_index": (
                ("pattern_api", "GetPatternPieceFabricIndex"),
                ("fabric_api", "GetFabricIndexForPattern"),
            ),
        }
        for index in range(count):
            row: dict[str, Any] = {"index": index, "field_errors": {}}
            for key, candidates in bindings.items():
                row[key] = None
                errors = []
                for module_name, candidate in candidates:
                    try:
                        module = importlib.import_module(module_name)
                        function = getattr(module, candidate, None)
                        if not callable(function):
                            errors.append(f"{module_name}.{candidate}: unavailable")
                            continue
                        row[key] = function(index)
                        break
                    except Exception as error:
                        errors.append(f"{module_name}.{candidate}: {type(error).__name__}")
                else:
                    row["field_errors"][key] = errors
            if detailed:
                for key, function_name in {
                    "area": "GetPatternPieceArea",
                    "position_2d": "GetPatternPiecePos",
                    "category": "GetPatternPieceCategory",
                    "classification": "GetPatternPieceClassification",
                    "arrangement": "GetArrangementOfPattern",
                    "particle_distance": "GetParticleDistanceOfPattern",
                }.items():
                    function = getattr(pattern_api, function_name, None)
                    row[key] = None
                    if callable(function):
                        try:
                            row[key] = function(index)
                        except Exception as error:
                            row["field_errors"][key] = [type(error).__name__]
                    else:
                        row["field_errors"][key] = ["unavailable"]
                information_function = getattr(pattern_api, "GetPatternInformation", None)
                if callable(information_function):
                    try:
                        information = information_function(index)
                        row["information"] = (
                            json.loads(information) if isinstance(information, str) else information
                        )
                    except Exception as error:
                        row["field_errors"]["information"] = [type(error).__name__]
            rows.append(row)
        return rows
    if name == "list_fabrics":
        fabric_api = importlib.import_module("fabric_api")
        # Available object-browser fabrics are not the current-colorway subset.
        # MD 2026 can report zero current-colorway fabrics with global entries.
        count = fabric_api.GetFabricCount(False)
        if type(count) is not int or count < 0:
            raise ValueError("Fabric catalog count is invalid")
        rows = []
        for index in range(count):
            row: dict[str, Any] = {
                "index": index,
                "name": None,
                "catalog_scope": "global_object_browser",
                "field_errors": {},
            }
            errors = []
            for candidate in ("GetFabricNameW", "GetFabricName"):
                function = getattr(fabric_api, candidate, None)
                if callable(function):
                    try:
                        row["name"] = function(index)
                        break
                    except Exception as error:
                        errors.append(f"{candidate}: {type(error).__name__}")
            if row["name"] is None:
                row["field_errors"]["name"] = errors or ["unavailable"]
            rows.append(row)
        return rows
    if name == "commit_pattern_draft":
        draft = kwargs.get("draft")
        if not isinstance(draft, dict):
            raise ValueError("commit_pattern_draft requires an object draft")
        return _commit_pattern_draft(draft)
    if name in {"rest_callback_request", "rest_callback_multi_request"}:
        callback_id = str(kwargs.get("callback_id", ""))
        if not callback_id or any(char not in "0123456789abcdef-" for char in callback_id.lower()):
            raise ValueError("Invalid REST callback id")
        CALLBACKS_DIR.mkdir(parents=True, exist_ok=True)
        callback_path = CALLBACKS_DIR / f"{callback_id}.json"
        secret = SECRET_PATH.read_bytes()

        def write_callback(value: dict[str, Any]) -> None:
            value["signature"] = _sign(value, secret)
            _atomic_write_json(callback_path, value)

        rest_api = _guarded_import("rest_api")
        if name == "rest_callback_request":
            request = _decode({"$type": "CloApiRestRequest", "fields": kwargs.get("request", {})})

            def on_response(response: Any) -> None:
                write_callback(
                    {
                        "status": "ok",
                        "callback_id": callback_id,
                        "response": _serialize(response),
                        "signature": "",
                    }
                )

            write_callback({"status": "working", "callback_id": callback_id, "signature": ""})
            rest_api.CallbackRestRequest(request, on_response)
        else:
            requests = [
                _decode({"$type": "CloApiRestRequest", "fields": item})
                for item in kwargs.get("requests", [])
            ]
            responses: list[Any] = []

            def on_response(response: Any) -> None:
                responses.append(_serialize(response))

            def on_finished() -> None:
                write_callback(
                    {
                        "status": "ok",
                        "callback_id": callback_id,
                        "responses": responses,
                        "signature": "",
                    }
                )

            write_callback({"status": "working", "callback_id": callback_id, "signature": ""})
            rest_api.CallbackRestMultiRequest(requests, on_response, on_finished)
        return {
            "accepted": True,
            "callback_id": callback_id,
            "callback_path": str(callback_path),
        }
    if name in {
        "qt_snapshot",
        "qt_animation_state",
        "qt_action_state",
        "qt_object_meta",
        "qt_retopology",
    }:
        raise NativeInputError(
            f"QT_WORKFLOW_REQUIRES_V3_BRIDGE: workflow.{name} requires the v3/v4 Qt bridge"
        )
    raise ValueError(f"Unknown workflow: {name}")


def _targets_process(request: dict[str, Any], *, allow_legacy: bool) -> bool:
    target = request.get("target_pid")
    if target is None:
        return allow_legacy
    identity = request.get("target_instance")
    if identity is not None and identity != _dispatch_state().get("instance"):
        return False
    return type(target) is int and target == os.getpid()


def _request_candidates() -> list[Path]:
    candidates = []
    for path in REQUESTS_DIR.glob("*.json"):
        try:
            candidates.append((path.stat().st_mtime_ns, path))
        except FileNotFoundError:
            continue
    return [path for _, path in sorted(candidates)]


def _claim_request(*, allow_legacy: bool = True) -> tuple[Path, dict[str, Any]] | None:
    for directory in (REQUESTS_DIR, PROCESSING_DIR, RESPONSES_DIR, FAILED_DIR):
        directory.mkdir(parents=True, exist_ok=True)
    for source in _request_candidates():
        try:
            if source.stat().st_size > MAX_REQUEST_BYTES:
                if allow_legacy:
                    os.replace(source, FAILED_DIR / source.name)
                continue
            request = json.loads(source.read_text(encoding="utf-8"))
            if not isinstance(request, dict):
                raise ValueError("Request must be an object")
        except FileNotFoundError:
            continue
        except (ValueError, UnicodeError):
            if allow_legacy:
                with suppress(FileNotFoundError):
                    os.replace(source, FAILED_DIR / source.name)
            continue
        if not _targets_process(request, allow_legacy=allow_legacy):
            continue
        try:
            if str(uuid.UUID(source.stem)) != source.stem:
                raise ValueError("Request filename must be a canonical UUID")
        except ValueError:
            with suppress(FileNotFoundError):
                os.replace(source, FAILED_DIR / source.name)
            continue
        try:
            deadline = datetime.fromisoformat(str(request["deadline_at"]).replace("Z", "+00:00"))
            if deadline.tzinfo is None:
                deadline = deadline.replace(tzinfo=UTC)
        except (KeyError, TypeError, ValueError):
            deadline = None
        if deadline is not None and datetime.now(UTC) > deadline:
            # A discarded queue item must settle explicitly; otherwise a timed-out
            # client can never distinguish expiry from a still-running native call.
            secret = SECRET_PATH.read_bytes() if SECRET_PATH.is_file() else b""
            if (
                len(secret) >= 32
                and _verify(request, secret)
                and request.get("request_id") == source.stem
            ):
                operation = (
                    request.get("operation") if isinstance(request.get("operation"), dict) else {}
                )
                response = {
                    "status": "precondition_failed",
                    "request_id": source.stem,
                    "session_id": request.get("session_id"),
                    "protocol_version": PROTOCOL_VERSION,
                    "target_pid": os.getpid(),
                    "target_instance": request.get("target_instance"),
                    "capability_id": operation.get("capability_id", "unknown"),
                    "route": "python_api" if operation.get("kind") == "api" else "workflow",
                    "changed": False,
                    "effect_state": "none",
                    "native_started": False,
                    "success_scope": "not_executed",
                    "result": None,
                    "reason_code": "REQUEST_EXPIRED_BEFORE_DISPATCH",
                    "error": "Request deadline expired before native entry",
                }
                if request.get("authoring_context") is not None:
                    response["authoring_context_version"] = request.get("authoring_context_version")
                    response["authoring_context"] = request["authoring_context"]
                response["signature"] = _sign(response, secret)
                _atomic_write_json(RESPONSES_DIR / source.name, response)
            with suppress(FileNotFoundError):
                os.replace(source, FAILED_DIR / source.name)
            continue
        claimed = PROCESSING_DIR / source.name
        try:
            os.replace(source, claimed)
        except FileNotFoundError:
            continue
        return claimed, request
    return None


def _refresh_view() -> dict[str, Any]:
    """Redraw is separate from solver completion and never retries a mutation."""
    state = _dispatch_state()
    prev_authoring_entered = bool(state.get("authoring_native_entered"))
    try:
        utility = _guarded_import("utility_api")
        refresh = getattr(utility, "Refresh3DWindow", None)
        if not callable(refresh):
            return {"status": "unavailable", "pixels_verified": False}
        value = refresh()
        return {"status": "failed" if value is False else "call_returned", "pixels_verified": False}
    except Exception as error:
        return {
            "status": "failed",
            "error": f"{type(error).__name__}: {error}",
            "pixels_verified": False,
        }
    finally:
        state["authoring_native_entered"] = prev_authoring_entered


def _ordinary_export_artifacts(request, returned):
    """Digest the exact primary path returned by an admitted direct export.

    This is an artifact observation, never a physical-unit or consumer proof.
    It runs only after the caller's direct native-entry callback has returned.
    """
    import sqlite3
    import stat

    operation = request["operation"]
    context = request.get("authoring_context")
    if (
        operation.get("kind") != "api"
        or operation.get("module") != "export_api"
        or operation.get("function")
        not in {
            "ExportOBJW",
            "ExportFBXW",
            "ExportUSDW",
            "ExportAlembicW",
            "ExportZPrjW",
            "ExportZPrj",
        }
        or not context
    ):
        return []
    args = operation.get("args")
    control = operation.get("kwargs", {})
    if (
        type(args) is not list
        or not args
        or type(args[0]) is not str
        or type(control) is not dict
        or set(control) - {"_native_call_budget"}
    ):
        raise RuntimeError("ORDINARY_EXPORT_EXPLICIT_PRIMARY_PATH_REQUIRED")
    values = [returned] if type(returned) is str else returned
    if type(values) is not list or not values or any(type(value) is not str for value in values):
        raise RuntimeError("ORDINARY_EXPORT_NATIVE_RETURN_PATH_REQUIRED")
    helper = _shared_module("authoring_scope")
    connection = sqlite3.connect(str(helper.authority_root() / "jobs.sqlite3"), timeout=2)
    try:
        row = connection.execute(
            "SELECT grant_json FROM authoring_sessions WHERE grant_id=?", (context["grant_id"],)
        ).fetchone()
    finally:
        connection.close()
    if row is None:
        raise RuntimeError("ORDINARY_EXPORT_GRANT_MISSING")
    grant = json.loads(row[0])
    if (
        _shared_module("codec").digest(grant) != context["grant_sha256"]
        or Path(grant["runtime_root"]).resolve() != STATE_ROOT.resolve()
    ):
        raise RuntimeError("ORDINARY_EXPORT_GRANT_CHANGED")
    path = Path(os.path.abspath(args[0]))
    if not _shared_module("api_returns").exact_primary_path_returned(args[0], values):
        raise RuntimeError("ORDINARY_EXPORT_NATIVE_PATH_MISMATCH")
    roots = tuple(Path(os.path.abspath(root)) for root in grant["allowed_output_roots"])
    if not any(path == root or root in path.parents for root in roots):
        raise RuntimeError("ORDINARY_EXPORT_OUTSIDE_APPROVED_ROOT")
    cursor = Path(path.anchor)
    for part in path.parts[1:]:
        if cursor.is_dir() and part not in os.listdir(cursor):
            raise RuntimeError("ORDINARY_EXPORT_PATH_CASE_MISMATCH")
        cursor = cursor / part
        info = cursor.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise RuntimeError("ORDINARY_EXPORT_REPARSE_REJECTED")
    before = path.stat()
    if (
        not stat.S_ISREG(before.st_mode)
        or not 0 < before.st_size <= 1024**3
        or before.st_nlink != 1
    ):
        raise RuntimeError("ORDINARY_EXPORT_FILE_LIMIT")
    checksum, total = hashlib.sha256(), 0
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            total += len(chunk)
            if total > 1024**3:
                raise RuntimeError("ORDINARY_EXPORT_FILE_LIMIT")
            checksum.update(chunk)
    after = path.stat()

    def identity(item):
        return (
            item.st_dev,
            item.st_ino,
            item.st_size,
            item.st_mtime_ns,
            item.st_ctime_ns,
        )

    if identity(before) != identity(after) or total != after.st_size:
        raise RuntimeError("ORDINARY_EXPORT_CHANGED_DURING_READ")
    return [
        {
            "path": str(path),
            "bytes": total,
            "sha256": checksum.hexdigest(),
            "verification_level": "stable_native_returned_primary",
        }
    ]


def _pattern_export_path(request, *, must_exist):
    """Exact admitted file target; this check issues no scene or build proof."""
    import sqlite3
    import stat

    operation = request["operation"]
    function = operation.get("function")
    if (
        operation.get("kind") != "api"
        or operation.get("module") != "pattern_api"
        or function not in {"ExportPatternJSON", "ExportPatternCPX"}
    ):
        return None
    reason = "PATTERN_JSON_" if function == "ExportPatternJSON" else "PATTERN_CPX_"
    context = request.get("authoring_context")
    args, control = operation.get("args"), operation.get("kwargs", {})
    if (
        not context
        or type(args) is not list
        or len(args) != 1
        or type(args[0]) is not str
        or not Path(args[0]).is_absolute()
        or type(control) is not dict
        or set(control) - {"_native_call_budget"}
    ):
        raise NativeInputError(reason + "EXPLICIT_ADMITTED_PATH_REQUIRED")
    helper = _shared_module("authoring_scope")
    connection = sqlite3.connect(str(helper.authority_root() / "jobs.sqlite3"), timeout=2)
    try:
        row = connection.execute(
            "SELECT grant_json FROM authoring_sessions WHERE grant_id=?", (context["grant_id"],)
        ).fetchone()
    finally:
        connection.close()
    if row is None:
        raise NativeInputError(reason + "GRANT_MISSING")
    grant = json.loads(row[0])
    if (
        _shared_module("codec").digest(grant) != context["grant_sha256"]
        or Path(grant["runtime_root"]).resolve() != STATE_ROOT.resolve()
    ):
        raise NativeInputError(reason + "GRANT_CHANGED")
    path = Path(os.path.abspath(args[0]))
    roots = tuple(Path(os.path.abspath(p)) for p in grant["allowed_output_roots"])
    if not any(path != root and root in path.parents for root in roots):
        raise NativeInputError(reason + "OUTSIDE_APPROVED_ROOT")
    cursor = Path(path.anchor)
    for position, part in enumerate(path.parts[1:], start=1):
        cursor = cursor / part
        if not must_exist and position == len(path.parts) - 1:
            if os.path.lexists(cursor):
                raise NativeInputError(reason + "FRESH_PATH_REQUIRED")
            break
        info = cursor.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise NativeInputError(reason + "REPARSE_REJECTED")
        if part not in os.listdir(cursor.parent):
            raise NativeInputError(reason + "PATH_CASE_MISMATCH")
    return str(path)


def _pattern_export_artifacts(request, returned, fresh_path):
    """Bind a true native bool to stable bytes; CPX contents remain opaque."""
    import stat

    function = request["operation"].get("function")
    reason = "PATTERN_JSON_" if function == "ExportPatternJSON" else "PATTERN_CPX_"
    if returned is not True or fresh_path is None:
        raise RuntimeError(reason + "NATIVE_TRUE_AND_FRESH_TARGET_REQUIRED")
    admitted = _pattern_export_path(request, must_exist=True)
    if admitted is None:
        raise RuntimeError(reason + "EXACT_EXPORT_REQUIRED")
    path = Path(admitted)
    if str(path) != fresh_path:
        raise RuntimeError(reason + "TARGET_CHANGED")
    before = path.lstat()
    maximum = 64 * 1024 * 1024
    if (
        not stat.S_ISREG(before.st_mode)
        or before.st_nlink != 1
        or not 0 < before.st_size <= maximum
    ):
        raise RuntimeError(reason + "FILE_LIMIT")
    with path.open("rb") as stream:
        opened = os.fstat(stream.fileno())
        raw = stream.read(maximum + 1)
        closed = os.fstat(stream.fileno())
    after = path.lstat()

    def identity(item):
        return (
            item.st_dev,
            item.st_ino,
            item.st_size,
            item.st_mtime_ns,
            item.st_ctime_ns,
            item.st_nlink,
        )

    if (
        len(raw) > maximum
        or not identity(before) == identity(opened) == identity(closed) == identity(after)
        or len(raw) != after.st_size
    ):
        raise RuntimeError(reason + "CHANGED_DURING_READ")
    artifact = {"path": str(path), "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}
    if function == "ExportPatternJSON":

        def nonfinite(value):
            raise ValueError("PATTERN_JSON_NONFINITE:" + value)

        payload = json.loads(raw.decode("utf-8-sig"), parse_constant=nonfinite)
        if type(payload) is not dict:
            raise RuntimeError("PATTERN_JSON_OBJECT_REQUIRED")
        artifact["verification_level"] = "stable_native_true_fresh_pattern_json"
    return [artifact]


def _execute_one(*, allow_legacy: bool) -> dict[str, Any] | None:
    _dispatch_state().pop("active_calibration_claim", None)
    started = perf_counter()
    claimed = _claim_request(allow_legacy=allow_legacy)
    if claimed is None:
        return
    request_path, request = claimed
    request_id = request_path.stem  # Never use untrusted JSON as a response path.
    operation = request.get("operation") if isinstance(request.get("operation"), dict) else {}
    capability_id = str(operation.get("capability_id", "unknown"))
    route = "python_api" if operation.get("kind") == "api" else "workflow"
    response: dict[str, Any] = {
        "status": "error",
        "request_id": request_id,
        "capability_id": capability_id,
        "route": route,
        "changed": False,
        "effect_state": "none",
        "success_scope": "not_executed",
        "result": None,
        "artifacts": [],
        "evidence_origin": "scripted",
        "evidence": [],
        "warnings": [],
        "duration_ms": 0,
        "scene_fingerprint": None,
        "error": None,
        "signature": "",
        "session_id": request.get("session_id"),
        "protocol_version": PROTOCOL_VERSION,
        "target_instance": request.get("target_instance"),
    }
    if request.get("target_pid") is not None:
        response["target_pid"] = os.getpid()
    if request.get("authoring_context") is not None:
        response["authoring_context_version"] = request.get("authoring_context_version")
        response["authoring_context"] = request["authoring_context"]
    try:
        _dispatch_state()["authoring_native_entered"] = False
        _dispatch_state()["dispatch_native_entered"] = False
        secret = SECRET_PATH.read_bytes()
        if len(secret) < 32 or not _verify(request, secret):
            raise PermissionError("Request signature verification failed")
        if request.get("request_id") != request_id:
            raise ValueError("Request id does not match its filename")
        if int(request.get("protocol_version", 0)) != PROTOCOL_VERSION:
            raise ValueError("Unsupported protocol version")
        try:
            _shared_module("authoring_scope").validate_legacy_request(request)
        except ValueError as error:
            raise NativeInputError(str(error)) from error
        if not _targets_process(request, allow_legacy=allow_legacy):
            raise ValueError("Request target PID does not match this process")
        deadline = datetime.fromisoformat(str(request["deadline_at"]).replace("Z", "+00:00"))
        if deadline.tzinfo is None:
            deadline = deadline.replace(tzinfo=UTC)
        if datetime.now(UTC) > deadline:
            raise TimeoutError("Request deadline expired before dispatch")
        _dispatch_state()["authenticated_dispatch"] = True

        budget_module = _shared_module("native_call_budget")
        budget_kwargs = operation.get("kwargs", {})
        if budget_module.ARGUMENT in budget_kwargs:
            # This field is part of the authenticated exact operation. Activate
            # before admission readbacks, not just inside the workflow helper.
            allowance = budget_kwargs[budget_module.ARGUMENT]
            if type(allowance) is not int or allowance < 0:
                raise NativeInputError("NATIVE_CALL_BUDGET_INVALID")
            _dispatch_state()["native_call_budget"] = budget_module.NativeCallBudget(allowance)

        if request.get("risk") != "read_only" or request.get("authoring_context") is not None:
            observation = _authoring_observation()
            if observation["mutation_ownership_contract"] != "authoring_v1":
                raise NativeInputError("AUTHORING_OWNERSHIP_CONTRACT_UNAVAILABLE")
            _dispatch_state()["active_calibration_claim"] = _shared_module(
                "authoring_scope"
            ).admit_native(
                request,
                instance=_dispatch_state()["instance"],
                observation=observation,
                runtime_root=STATE_ROOT,
            )
            _dispatch_state()["active_authoring_context"] = request["authoring_context"]

        expected = request.get("expected_scene_fingerprint")
        if expected and expected != _scene_fingerprint():
            response["status"] = "precondition_failed"
            response["error"] = "Scene fingerprint changed before dispatch"
        else:
            kind = operation.get("kind")
            saving = (
                kind == "workflow" and operation.get("workflow") in {"checkpoint", "save_project"}
            ) or (
                kind == "api"
                and operation.get("module") == "export_api"
                and operation.get("function") in {"ExportZPrj", "ExportZPrjW", "ExportSnapshot3D"}
            )
            if saving:
                response["viewport_refresh"] = _refresh_view()
                if response["viewport_refresh"]["status"] != "call_returned":
                    response["warnings"].append(
                        "Viewport refresh unavailable or failed; output may use a stale view."
                    )
            response["changed"] = request.get("risk") != "read_only"
            response["effect_state"] = "unknown" if response["changed"] else "none"
            if kind == "probe":
                value = _probe_runtime()
            elif kind == "api":
                response["changed"] = False
                response["effect_state"] = "none"
                response["native_started"] = False

                direct_native_entered = False

                def entered():
                    nonlocal direct_native_entered
                    direct_native_entered = True
                    response["native_started"] = True
                    response["changed"] = request.get("risk") != "read_only"
                    response["effect_state"] = "unknown" if response["changed"] else "none"

                prepared_post = None
                if request.get("risk") != "read_only":
                    returns = _shared_module("api_returns")
                    native = getattr(
                        importlib.import_module(operation["module"]), operation["function"]
                    )
                    rule = returns.resolve_return_contract(
                        operation["module"], operation["function"], getattr(native, "__doc__", "")
                    )
                    if not returns.return_contract_available(
                        operation["module"], operation["function"], rule
                    ):
                        raise NativeInputError("RETURN_CONTRACT_UNAVAILABLE")
                    prev_entered = bool(_dispatch_state().get("authoring_native_entered"))
                    try:
                        prepared_post = returns.prepare_void_return(
                            operation, rule, _guarded_import
                        )
                    finally:
                        _dispatch_state()["authoring_native_entered"] = prev_entered
                pattern_fresh_path = _pattern_export_path(request, must_exist=False)
                value = _invoke_api(operation, before_native=entered)
                if request.get("risk") != "read_only":
                    returns = _shared_module("api_returns")
                    native = getattr(
                        importlib.import_module(operation["module"]), operation["function"]
                    )
                    rule = returns.resolve_return_contract(
                        operation["module"], operation["function"], getattr(native, "__doc__", "")
                    )
                    evaluation = returns.evaluate_api_return(value, rule)
                    if (
                        evaluation["api_outcome"] == "unknown"
                        and evaluation.get("reason_code") == "READBACK_REQUIRED"
                    ):
                        if prepared_post is not None:
                            post = prepared_post(value)
                        else:
                            post = returns.verify_void_return(
                                operation, value, rule, _guarded_import, _invoke_api
                            )
                        if post.get("state") == "passed":
                            evaluation = {"api_outcome": "success"}
                    response["api_outcome"] = evaluation["api_outcome"]
                    response["postcondition_state"] = (
                        "passed"
                        if evaluation["api_outcome"] == "success"
                        else "failed"
                        if evaluation["api_outcome"] == "failed"
                        else "not_checked"
                    )
                    pure_export_no_effect = (
                        operation["module"] == "export_api"
                        and evaluation["api_outcome"] == "failed"
                        and evaluation.get("reason_code")
                        in {"EMPTY_RETURN_PATH", "EMPTY_ARTIFACT_SET", "API_REPORTED_FAILURE"}
                    )
                    response["effect_state"] = (
                        "applied"
                        if evaluation["api_outcome"] == "success"
                        else "none"
                        if pure_export_no_effect
                        else "unknown"
                    )
                    if pure_export_no_effect:
                        response["changed"] = False
                    response["reason_code"] = evaluation.get("reason_code")
            elif kind == "workflow":
                value = _workflow(str(operation.get("workflow")), operation.get("kwargs", {}))
            else:
                raise ValueError(f"Unknown operation kind: {kind}")
            # Retain the actual native return even if artifact verification below
            # fails and the operation must remain unknown rather than replayable.
            response["result"] = _serialize(value)
            response["status"] = "ok"
            if response.get("api_outcome") in {"unknown", "failed"}:
                response["status"] = (
                    "unknown_outcome" if response["api_outcome"] == "unknown" else "error"
                )
            response["success_scope"] = "call_returned"
            if kind == "workflow" and operation.get("workflow") in {"checkpoint", "save_project"}:
                response["success_scope"] = "artifact_presence"
            if (
                kind == "api"
                and operation.get("module") == "export_api"
                and direct_native_entered
                and _running_in_md()
            ):
                try:
                    response["artifacts"] = _ordinary_export_artifacts(request, value)
                except Exception:
                    response.update(
                        status="unknown_outcome",
                        effect_state="unknown",
                        api_outcome="unknown",
                        postcondition_state="not_checked",
                    )
                    raise
                if response["artifacts"]:
                    response["evidence_origin"] = "md_native"
                    response["native_execution"] = {
                        "contract": "ordinary_direct_export_v1",
                        "operation_sha256": _shared_module("codec").digest(operation),
                        "direct_call_entered": True,
                        "returned": True,
                    }
            if (
                kind == "api"
                and pattern_fresh_path is not None
                and direct_native_entered
                and value is True
                and _running_in_md()
            ):
                try:
                    response["artifacts"] = _pattern_export_artifacts(
                        request, value, pattern_fresh_path
                    )
                except Exception:
                    response.update(
                        status="unknown_outcome",
                        effect_state="unknown",
                        api_outcome="unknown",
                        postcondition_state="not_checked",
                    )
                    raise
                response["evidence_origin"] = "md_native"
                if operation["function"] == "ExportPatternJSON":
                    response["native_execution"] = {
                        "contract": "ordinary_direct_pattern_json_v1",
                        "operation_sha256": _shared_module("codec").digest(operation),
                        "direct_call_entered": True,
                        "returned": True,
                    }
            if kind == "workflow":
                normalized = _shared_module("workflow_results").normalize_workflow_result(
                    str(operation.get("workflow")),
                    response["result"],
                    native_started=response.get(
                        "native_started", bool(_dispatch_state().get("dispatch_native_entered"))
                    ),
                )
                response.update(normalized)
                if (
                    operation.get("workflow")
                    in {
                        "calibration_rectangle_2d_v1",
                        "calibration_asymmetric_2d_v1",
                        "observe_export_options_readonly_v1",
                        "observe_calibration_targets_v1",
                    }
                    and type(value) is dict
                    and value.get("native_started") is True
                    and _running_in_md()
                ):
                    response["evidence_origin"] = "md_native"
                    response["native_execution"] = {
                        "contract": (
                            "ordinary_fixed_option_observation_v1"
                            if operation.get("workflow") == "observe_export_options_readonly_v1"
                            else "ordinary_fixed_reference_targets_v1"
                            if operation.get("workflow") == "observe_calibration_targets_v1"
                            else "ordinary_fixed_calibration_v1"
                        ),
                        "operation_sha256": _shared_module("codec").digest(operation),
                        "source_case_sha256": value.get("source_case_sha256"),
                        "lease_id": value.get("lease_id"),
                    }
                if request.get("risk") == "read_only":
                    response.update(changed=False, effect_state="none")
                    if operation.get("workflow") == "api_batch":
                        response["result"].update(changed=False, effect_state="none")
                if (
                    response["status"] == "ok"
                    and response.get("native_started")
                    and operation.get("workflow")
                    in {"import_obj_trim", "arrange_pattern", "place_graphic"}
                ):
                    response["viewport_refresh"] = _refresh_view()
                    if response["viewport_refresh"]["status"] != "call_returned":
                        response["warnings"].append(
                            "Native workflow returned; viewport refresh failed or is unavailable."
                        )
            if kind == "api" and operation.get("module") == "utility_api":
                function = operation.get("function")
                if function == "Simulate" and value is True:
                    response["effect_state"] = "applied"
                    response["success_scope"] = "native_solver_steps_returned"
                    response["viewport_refresh"] = _refresh_view()
                    if response["viewport_refresh"]["status"] != "call_returned":
                        response["warnings"].append(
                            "Solver call completed; viewport refresh failed or is unavailable. "
                            "Do not replay simulation to refresh the view."
                        )
                elif function == "SetGraphicStyleToGraphic":
                    response["warnings"].append(
                        "Native reassignment can reset graphic dimensions and position. "
                        "Item indices follow insertion order, not pattern order; "
                        "layout preservation is not asserted."
                    )
            if kind == "api" and operation.get("module") == "import_api" and value is False:
                response["status"] = "error"
                response["error"] = (
                    "Native import returned False; partial effects are unknown. "
                    "Inspect the scene before any retry."
                )
                response["reason_code"] = "NATIVE_IMPORT_RETURNED_FALSE"
    except NativeInputError as error:
        entered = bool(_dispatch_state().get("authoring_native_entered"))
        response["status"] = "unknown_outcome" if entered else "precondition_failed"
        response["error"] = str(error)
        response["changed"] = entered and request.get("risk") != "read_only"
        response["effect_state"] = "unknown" if response["changed"] else "none"
        response["native_started"] = entered
        response["reason_code"] = getattr(error.__cause__, "reason_code", "NATIVE_INPUT_INVALID")
    except Exception as error:
        response["error"] = f"{type(error).__name__}: {error}"
        if getattr(error, "reason_code", None):
            response["reason_code"] = error.reason_code
        response["warnings"].append(traceback.format_exc(limit=8)[-12000:])
    finally:
        _dispatch_state().pop("active_calibration_claim", None)
        _dispatch_state().pop("active_authoring_context", None)
        try:
            budget_requested = "_native_call_budget" in operation.get("kwargs", {})
            # Rejected/unauthenticated budget metadata cannot open an unlimited
            # native observation path during error reporting.
            response["scene_fingerprint"] = (
                _scene_fingerprint()
                if not budget_requested or _dispatch_state().get("native_call_budget") is not None
                else None
            )
        except Exception:
            response["scene_fingerprint"] = None
        budget = _dispatch_state().pop("native_call_budget", None)
        if budget is not None:
            response["native_call_budget"] = budget.to_dict()
            if type(response.get("result")) is dict:
                response["result"]["native_call_budget"] = budget.to_dict()
        # Include actual admission/final observation calls even when the helper
        # itself refused before entering its own native call boundary.
        response["native_started"] = response.get("native_started") is True or bool(
            _dispatch_state().get("dispatch_native_entered")
        )
        _dispatch_state().pop("authenticated_dispatch", None)
        response["duration_ms"] = int((perf_counter() - started) * 1000)
        secret = SECRET_PATH.read_bytes() if SECRET_PATH.exists() else b""
        if secret:
            response["signature"] = _sign(response, secret)
        _atomic_write_json(RESPONSES_DIR / f"{request_id}.json", response)
        request_path.unlink(missing_ok=True)
    return response


def _dispatch_state() -> dict[str, Any]:
    name = "_marvd_mcp_v2_dispatches"
    states = getattr(builtins, name, None)
    if states is None:
        states = {}
        setattr(builtins, name, states)
    return states.setdefault(str(STATE_ROOT.resolve()), {"busy": False})


def _dispatch_one(*, allow_legacy: bool = True) -> dict[str, Any] | None:
    state = _dispatch_state()
    if state["busy"]:
        return None
    state["busy"] = True
    try:
        return _execute_one(allow_legacy=allow_legacy)
    finally:
        state["busy"] = False


def _pending() -> bool:
    if _dispatch_state()["busy"]:
        return False
    for source in REQUESTS_DIR.glob("*.json"):
        try:
            if source.stat().st_size > MAX_REQUEST_BYTES:
                continue
            request = json.loads(source.read_text(encoding="utf-8"))
            if isinstance(request, dict) and _targets_process(request, allow_legacy=False):
                return True
        except (OSError, ValueError, UnicodeError):
            continue
    return False


def _running_in_md() -> bool:
    if os.name != "nt":
        return False
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetModuleFileNameW.argtypes = [wintypes.HMODULE, wintypes.LPWSTR, wintypes.DWORD]
    kernel32.GetModuleFileNameW.restype = wintypes.DWORD
    executable = ctypes.create_unicode_buffer(32768)
    kernel32.GetModuleFileNameW(None, executable, len(executable))
    return Path(executable.value).name.lower() in {
        "marvelousdesigner_personal.exe",
        "marvelousdesigner.exe",
    }


def _shared_root() -> Path:
    # Both the source checkout and wheel register this standalone script directly;
    # load only stdlib shared helpers, without requiring a host site-packages path.
    script_root = Path(__file__).resolve().parent
    for package_root in (
        script_root,
        script_root.parent,
        script_root.parent / "src" / "marvd_mcp",
    ):
        shared = package_root / "shared"
        if (shared / "ui_pump.py").is_file():
            return shared
    raise ImportError("MarvD shared UI pump is missing from the dispatcher installation")


def _source_stamp() -> tuple:
    """(name, mtime_ns, size) of this dispatcher and every shared helper: the code generation."""
    shared = _shared_root()
    files = [Path(__file__).resolve(), *sorted(shared.glob("*.py"))]
    files.extend(shared.glob("installed_physical_calibration.json"))
    stamp = tuple((path.name, path.stat().st_mtime_ns, path.stat().st_size) for path in files)
    declaration = STATE_ROOT / "ordinary-qt-binding.json"
    try:
        binding_stamp = hashlib.sha256(declaration.read_bytes()).hexdigest()
    except FileNotFoundError:
        binding_stamp = "missing"
    # A completed installation can supply bindings after this resident first
    # loaded. Use the existing two-observation stable reload, never another menu.
    return stamp + ((declaration.name, binding_stamp),)


_GENERATION: dict[str, Any] = {}


def _shared_generation() -> str:
    """Fixed for the life of this resident module: a reloaded module gets fresh helpers."""
    if "shared" not in _GENERATION:
        try:
            stamp = _source_stamp()
        except OSError:
            stamp = ()
        _GENERATION["shared"] = hashlib.sha256(repr(stamp[1:]).encode("utf-8")).hexdigest()[:12]
    return _GENERATION["shared"]


def _shared_module(module_name: str) -> Any:
    shared = _shared_root()
    name = (
        "_marvd_mcp_v2_shared_"
        + hashlib.sha256(f"{shared}|{_shared_generation()}".encode()).hexdigest()[:16]
    )
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(
            name, shared / "__init__.py", submodule_search_locations=[str(shared)]
        )
        if spec is None or spec.loader is None:
            raise ImportError("Unable to load MarvD shared UI pump")
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        try:
            spec.loader.exec_module(module)
        except BaseException:
            sys.modules.pop(name, None)
            raise
    return importlib.import_module(f"{name}.{module_name}")


def _pump_module() -> Any:
    return _shared_module("ui_pump")


RESIDENT_CHECK_SECONDS = 1.0
_RESIDENT: dict[str, Any] = {"stamp": None, "checked": 0.0, "pending": None}


def _resident_name() -> str:
    path = Path(__file__).resolve()
    try:
        shared = repr(_source_stamp()[1:])
    except OSError:
        shared = ""
    return (
        "_marvd_mcp_v2_dispatcher_"
        + hashlib.sha256(
            str(path).encode("utf-8") + path.read_bytes() + shared.encode("utf-8")
        ).hexdigest()
    )


def _load_resident() -> Any:
    """Load (or reuse) the resident module for the code currently on disk and run its main().

    Its main() re-registers the pump callbacks (ensure_pump updates the existing pump in
    place) and serves one request, so the swap needs no MD restart.
    """
    name = _resident_name()
    if name in sys.modules:
        sys.modules[name].main()
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, Path(__file__).resolve())
    if spec is None or spec.loader is None:
        raise ImportError("Unable to load resident MD dispatcher")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(name, None)
        raise
    return module


def _drain_latest() -> dict[str, Any] | None:
    """Pump callback: serve with the newest dispatcher code on disk.

    Updating the MCP checkout used to require restarting MD because the pump kept calling
    the module loaded at plug-in start. At most once per RESIDENT_CHECK_SECONDS this compares
    the dispatcher/shared files with the ones this module was loaded from; once a change has
    been stable for one more check it hands over to a module built from the new files. A new
    version that fails to load is reported in the pump error and the current code keeps
    serving.
    """
    now = perf_counter()
    if now - _RESIDENT["checked"] >= RESIDENT_CHECK_SECONDS:
        _RESIDENT["checked"] = now
        try:
            stamp = _source_stamp()
        except OSError:
            stamp = _RESIDENT["stamp"]
        if _RESIDENT["stamp"] is None:
            _RESIDENT["stamp"] = stamp
        elif stamp != _RESIDENT["stamp"] and stamp != _RESIDENT.get("pending"):
            # Wait for one more check: a checkout writing several files must not be loaded
            # as a mix of old and new modules.
            _RESIDENT["pending"] = stamp
        elif stamp != _RESIDENT["stamp"]:
            _RESIDENT["stamp"] = stamp  # one attempt per change, never a reload loop
            _RESIDENT["pending"] = None
            try:
                _load_resident()
                return None
            except Exception:
                _dispatch_state()["last_reload_error"] = traceback.format_exc(limit=6)[-4000:]
    return _dispatch_one(allow_legacy=False)


def main() -> None:
    if _running_in_md() and not __name__.startswith("_marvd_mcp_v2_dispatcher_"):
        # MD's script globals may be reused by another menu entry. Give the
        # resident handlers their own retained module before the script returns.
        _load_resident()
        return
    if _running_in_md() and SECRET_PATH.is_file():
        secret = SECRET_PATH.read_bytes()
        if len(secret) < 32:
            raise ValueError("Dispatcher secret is too short")
        pid = os.getpid()
        pump_module = _pump_module()
        from importlib import import_module

        protocol = import_module(pump_module.__package__ + ".pump_protocol")
        state = _dispatch_state()
        if "instance" not in state:
            state["instance"] = {
                "pid": pid,
                "process_start_time": protocol.process_start_time(pid),
                "plugin_session_nonce": str(uuid.uuid4()),
            }
        state.setdefault("document_id", str(uuid.uuid4()))
        _shared_module("authoring_scope").install_input_epoch(state, runtime_root=STATE_ROOT)
        with suppress(OSError):
            _RESIDENT["stamp"] = _source_stamp()
        pump_module.ensure_pump(
            f"v2:{STATE_ROOT.resolve()}:{pid}",
            state_path=PUMPS_DIR / f"{pid}.json",
            secret=secret,
            identity=state["instance"],
            bundle_id="v2",
            drain=_drain_latest,
            pending=_pending,
        )
    _dispatch_one()


main()
