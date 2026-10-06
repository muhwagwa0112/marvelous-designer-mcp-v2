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
from time import perf_counter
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
    with temp.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(value, handle, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temp, path)


def _safe_call(module_name: str, names: tuple[str, ...], *args: Any) -> Any:
    module = importlib.import_module(module_name)
    last_error = None
    for name in names:
        function = getattr(module, name, None)
        if not callable(function):
            continue
        try:
            return function(*args)
        except TypeError as error:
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


def _decode(value: Any) -> Any:
    if isinstance(value, list):
        return [_decode(item) for item in value]
    if not isinstance(value, dict):
        return value
    if "$enum" in value:
        return _decode_enum(value)
    type_name = value.get("$type")
    if type_name:
        if not isinstance(type_name, str) or type_name.startswith("_"):
            raise ValueError("Invalid option type")
        module = importlib.import_module(OPTION_MODULE)
        option_type = getattr(module, type_name, None)
        if option_type is None or not callable(option_type):
            raise ValueError(f"Unknown ApiTypes class: {type_name}")
        instance = option_type()
        fields = value.get("fields", {})
        if not isinstance(fields, dict):
            raise ValueError("ApiTypes fields must be an object")
        for key, item in fields.items():
            if not isinstance(key, str) or key.startswith("_") or key not in dir(instance):
                raise ValueError(f"Invalid {type_name} field: {key}")
            setattr(instance, key, _decode(item))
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
    }


class NativeInputError(ValueError):
    pass


@contextmanager
def _native_json_input(path: str):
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
                "Pattern JSON cannot be opened for stable reading: "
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
    module = importlib.import_module(module_name)
    function = getattr(module, function_name, None)
    if not callable(function):
        raise AttributeError(f"{module_name}.{function_name} is not callable")
    args = _decode(operation.get("args", []))
    kwargs = _decode(operation.get("kwargs", {}))
    native_entered = False

    def call():
        nonlocal native_entered
        native_entered = True
        if before_native is not None:
            before_native()
        return function(*args, **kwargs)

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
        if module_name == "pattern_api" and function_name == "ImportPatternJSON":
            path = args[0] if args else kwargs.get("arg0", kwargs.get("_path"))
            if not isinstance(path, str) or not Path(path).is_absolute():
                raise NativeInputError("ImportPatternJSON requires an absolute file path")
            with _native_json_input(path):
                value = call()
        else:
            value = call()
    except (ValueError, TypeError, KeyError, OSError) as error:
        if not native_entered:
            raise NativeInputError(str(error)) from error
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
    export_api = importlib.import_module("export_api")
    for name in ("ExportZPrjW", "ExportZPrj"):
        function = getattr(export_api, name, None)
        if callable(function):
            # Both documented forms accept path and thumbnail. Never retry a
            # mutation after TypeError: the native call may already have effects.
            return _validate_saved_project(function(path, thumbnail), path)
    raise AttributeError("No project export function is available")


def _commit_pattern_draft(draft: dict[str, Any]) -> dict[str, Any]:
    pattern_api = importlib.import_module("pattern_api")
    panels = draft.get("panels", [])
    if not isinstance(panels, list) or not panels:
        raise ValueError("Pattern draft must contain panels")
    count_function = getattr(pattern_api, "GetPatternCount", None)
    if count_function is None:
        count_function = pattern_api.GetPatternSize
    before_count = int(count_function())
    created: list[int] = []
    panel_indices: dict[str, int] = {}
    try:
        for panel in panels:
            panel_id = str(panel["id"])
            if panel_id in panel_indices:
                raise ValueError(f"Duplicate panel id: {panel_id}")
            points = [tuple(point) for point in panel["points"]]
            pattern_index = int(pattern_api.CreatePatternWithPoints(points))
            created.append(pattern_index)
            panel_indices[panel_id] = pattern_index
            set_name = getattr(pattern_api, "SetPatternPieceName", None)
            if callable(set_name):
                set_name(pattern_index, str(panel["name"]))
            create_internal = getattr(pattern_api, "CreateInternalShapeWithPoints", None)
            if callable(create_internal):
                for line in panel.get("internal_lines", []):
                    internal_points = [tuple(point) for point in line["points"]]
                    create_internal(pattern_index, internal_points, bool(line.get("closed", False)))
        add_seam = getattr(pattern_api, "AddSeamlinePairGroup", None)
        if draft.get("seams") and not callable(add_seam):
            raise AttributeError("AddSeamlinePairGroup is unavailable")
        for seam in draft.get("seams", []):
            first = seam["first"]
            second = seam["second"]
            add_seam(
                panel_indices[str(first["panel_id"])],
                int(first["segment_index"]),
                panel_indices[str(second["panel_id"])],
                int(second["segment_index"]),
                bool(first.get("reversed", False)),
                bool(second.get("reversed", False)),
            )
        after_count = int(count_function())
        if after_count != before_count + len(created):
            raise RuntimeError(
                f"Pattern count mismatch: expected {before_count + len(created)}, got {after_count}"
            )
        names: list[str] = []
        get_name = getattr(pattern_api, "GetPatternPieceName", None)
        for pattern_index in created:
            names.append(str(get_name(pattern_index)) if callable(get_name) else str(pattern_index))
        return {
            "before_count": before_count,
            "after_count": after_count,
            "created_indices": created,
            "created_names": names,
            "panel_indices": panel_indices,
        }
    except Exception:
        delete_pattern = getattr(pattern_api, "DeletePatternPiece", None)
        if callable(delete_pattern):
            for pattern_index in reversed(created):
                with suppress(Exception):
                    delete_pattern(pattern_index)
        raise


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
        count = min(chunk, steps - done)
        calls += 1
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
        "native_calls": calls,
        "elapsed_ms": int((perf_counter() - started) * 1000),
        "viewport_refresh": refresh.get("status"),
    }


def _workflow(name: str, kwargs: dict[str, Any]) -> Any:
    if name in {"list_graphic_styles", "place_graphic"}:
        return _shared_module("authoring_graphics").execute(name, kwargs, importlib.import_module)
    if name in {"import_obj_trim", "arrangement_context", "arrange_pattern"}:
        return _shared_module("authoring_operations").execute(name, kwargs, importlib.import_module)
    if name in {"morph_patterns", "delete_patterns", "pattern_bounds_3d"}:
        return _shared_module("authoring_edits").execute(name, kwargs, importlib.import_module)
    if name == "api_batch":
        # Every call goes through the same allow-list, decoding and native preflights as a
        # single md_api_invoke; only the request/response round trip is shared.
        return _shared_module("authoring_batch").execute(kwargs, _invoke_api, _serialize)
    if name == "simulate_for":
        return _simulate_for(kwargs)
    if name == "ping":
        return {"pong": True, "protocol_version": PROTOCOL_VERSION}
    if name == "scene_info":
        return _scene_snapshot()
    if name == "runtime_manifest":
        return _probe_runtime()
    if name == "checkpoint" or name == "save_project":
        path = str(kwargs["path"])
        if not Path(path).is_absolute():
            raise ValueError("Project output path must be absolute")
        if name == "checkpoint" and Path(path).exists():
            raise ValueError("Checkpoint path must be new; refusing a stale checkpoint")
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        return {
            "path": _save_project(path, bool(kwargs.get("thumbnail", False))),
            "validation": "artifact_presence",
            "reopen_verified": False,
        }
    if name == "new_project":
        return _safe_call("utility_api", ("NewProject",))
    if name == "open_project":
        path = str(kwargs["path"])
        if Path(path).suffix.lower() == ".zprj":
            import_api = importlib.import_module("import_api")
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
            return loaded
        return _safe_call("import_api", ("ImportFileW", "ImportFile"), path)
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

        rest_api = importlib.import_module("rest_api")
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
    try:
        utility = importlib.import_module("utility_api")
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


def _execute_one(*, allow_legacy: bool) -> dict[str, Any] | None:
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
    try:
        secret = SECRET_PATH.read_bytes()
        if len(secret) < 32 or not _verify(request, secret):
            raise PermissionError("Request signature verification failed")
        if request.get("request_id") != request_id:
            raise ValueError("Request id does not match its filename")
        if int(request.get("protocol_version", 0)) != PROTOCOL_VERSION:
            raise ValueError("Unsupported protocol version")
        if not _targets_process(request, allow_legacy=allow_legacy):
            raise ValueError("Request target PID does not match this process")
        deadline = datetime.fromisoformat(str(request["deadline_at"]).replace("Z", "+00:00"))
        if deadline.tzinfo is None:
            deadline = deadline.replace(tzinfo=UTC)
        if datetime.now(UTC) > deadline:
            raise TimeoutError("Request deadline expired before dispatch")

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

                def entered():
                    response["native_started"] = True
                    response["changed"] = request.get("risk") != "read_only"
                    response["effect_state"] = "unknown" if response["changed"] else "none"

                value = _invoke_api(operation, before_native=entered)
            elif kind == "workflow":
                value = _workflow(str(operation.get("workflow")), operation.get("kwargs", {}))
            else:
                raise ValueError(f"Unknown operation kind: {kind}")
            response["status"] = "ok"
            response["success_scope"] = "call_returned"
            if kind == "workflow" and operation.get("workflow") in {"checkpoint", "save_project"}:
                response["success_scope"] = "artifact_presence"
            response["result"] = _serialize(value)
            if (
                kind == "workflow"
                and operation.get("workflow")
                in {
                    "import_obj_trim",
                    "arrangement_context",
                    "arrange_pattern",
                    "list_graphic_styles",
                    "place_graphic",
                }
                and isinstance(value, dict)
            ):
                for field in (
                    "status",
                    "changed",
                    "effect_state",
                    "native_started",
                    "reason_code",
                    "error",
                    "success_scope",
                ):
                    if field in value:
                        response[field] = value[field]
                if (
                    response["status"] == "ok"
                    and value.get("native_started")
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
        response["status"] = "precondition_failed"
        response["error"] = str(error)
        response["changed"] = False
        response["effect_state"] = "none"
        response["native_started"] = False
        response["reason_code"] = getattr(error.__cause__, "reason_code", "NATIVE_INPUT_INVALID")
    except Exception as error:
        response["error"] = f"{type(error).__name__}: {error}"
        response["warnings"].append(traceback.format_exc(limit=8)[-12000:])
    finally:
        try:
            response["scene_fingerprint"] = _scene_fingerprint()
        except Exception:
            response["scene_fingerprint"] = None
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
    files = [Path(__file__).resolve(), *sorted(_shared_root().glob("*.py"))]
    return tuple((path.name, path.stat().st_mtime_ns, path.stat().st_size) for path in files)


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
