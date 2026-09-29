"""One-shot Marvelous Designer dispatcher for MarvD MCP v2.

Marvelous Designer executes this file from its Plug-in menu. The dispatcher
claims one signed request, performs one allow-listed API/workflow operation on
the UI thread, writes one signed response, and returns immediately.
"""

from __future__ import annotations

import hashlib
import hmac
import importlib
import json
import os
import traceback
import uuid
from contextlib import suppress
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
            if key == "fabric_count":
                try:
                    snapshot[key] = _safe_call(module, names, True)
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
    if depth > 8:
        return {"$type": type(value).__name__, "$repr": repr(value)[:1000]}
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, bytes):
        return {"$type": "bytes", "hex": value.hex()}
    if isinstance(value, (list, tuple, set)):
        return [_serialize(item, depth + 1) for item in value]
    if isinstance(value, dict):
        return {str(key): _serialize(item, depth + 1) for key, item in value.items()}
    return {"$type": type(value).__name__, "$repr": repr(value)[:4000]}


def _decode(value: Any) -> Any:
    if isinstance(value, list):
        return [_decode(item) for item in value]
    if not isinstance(value, dict):
        return value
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
            if not isinstance(key, str) or key.startswith("_") or not hasattr(instance, key):
                raise ValueError(f"Invalid {type_name} field: {key}")
            setattr(instance, key, _decode(item))
        return instance
    return {str(key): _decode(item) for key, item in value.items()}


def _public_functions(module_name: str) -> list[dict[str, Any]]:
    module = importlib.import_module(module_name)
    functions: list[dict[str, Any]] = []
    for name in sorted(dir(module)):
        if name.startswith("_") or not name.isidentifier():
            continue
        value = getattr(module, name, None)
        if not callable(value):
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
        for name in sorted(dir(api_types)):
            if name.startswith("_") or not name.isidentifier():
                continue
            value = getattr(api_types, name, None)
            if not callable(value):
                continue
            fields: list[str] = []
            try:
                instance = value()
                fields = [item for item in dir(instance) if not item.startswith("_")]
            except Exception:
                pass
            option_types.append({"name": name, "fields": fields})
    except Exception as error:
        option_types.append({"name": "$error", "fields": [], "error": str(error)})
    return {
        "protocol_version": PROTOCOL_VERSION,
        "state_root": str(STATE_ROOT.resolve()),
        "scene": _scene_snapshot(),
        "modules": modules,
        "option_types": option_types,
    }


def _invoke_api(operation: dict[str, Any]) -> Any:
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
    value = function(*args, **kwargs)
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


def _workflow(name: str, kwargs: dict[str, Any]) -> Any:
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
            return function(path, option)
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


def _claim_request() -> tuple[Path, dict[str, Any]] | None:
    for directory in (REQUESTS_DIR, PROCESSING_DIR, RESPONSES_DIR, FAILED_DIR):
        directory.mkdir(parents=True, exist_ok=True)
    candidates = sorted(REQUESTS_DIR.glob("*.json"), key=lambda item: item.stat().st_mtime_ns)
    if not candidates:
        return None
    source = candidates[0]
    if source.stat().st_size > MAX_REQUEST_BYTES:
        os.replace(source, FAILED_DIR / source.name)
        return None
    try:
        if str(uuid.UUID(source.stem)) != source.stem:
            raise ValueError("Request filename must be a canonical UUID")
        request = json.loads(source.read_text(encoding="utf-8"))
        if not isinstance(request, dict):
            raise ValueError("Request must be an object")
    except (ValueError, UnicodeError):
        os.replace(source, FAILED_DIR / source.name)
        return None
    claimed = PROCESSING_DIR / source.name
    os.replace(source, claimed)
    return claimed, request


def main() -> None:
    started = perf_counter()
    claimed = _claim_request()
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
    }
    try:
        secret = SECRET_PATH.read_bytes()
        if len(secret) < 32 or not _verify(request, secret):
            raise PermissionError("Request signature verification failed")
        if request.get("request_id") != request_id:
            raise ValueError("Request id does not match its filename")
        if int(request.get("protocol_version", 0)) != PROTOCOL_VERSION:
            raise ValueError("Unsupported protocol version")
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
            response["changed"] = request.get("risk") != "read_only"
            response["effect_state"] = "unknown" if response["changed"] else "none"
            if kind == "probe":
                value = _probe_runtime()
            elif kind == "api":
                value = _invoke_api(operation)
            elif kind == "workflow":
                value = _workflow(str(operation.get("workflow")), operation.get("kwargs", {}))
            else:
                raise ValueError(f"Unknown operation kind: {kind}")
            response["status"] = "ok"
            response["success_scope"] = "call_returned"
            if kind == "workflow" and operation.get("workflow") in {"checkpoint", "save_project"}:
                response["success_scope"] = "artifact_presence"
            response["result"] = _serialize(value)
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


main()
