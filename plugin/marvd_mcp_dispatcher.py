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
STATE_ROOT = Path(
    os.environ.get(
        "MARVD_MCP_STATE",
        Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "MarvD" / "MCP" / "v2",
    )
)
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
        "pattern_count": ("pattern_api", ("GetPatternCount", "GetPatternSize")),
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
            if not isinstance(key, str) or key.startswith("_") or key not in dir(instance):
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
    return function(*args, **kwargs)


def _save_project(path: str, thumbnail: bool = False) -> Any:
    export_api = importlib.import_module("export_api")
    for name in ("ExportZPrjW", "ExportZPrj"):
        function = getattr(export_api, name, None)
        if not callable(function):
            continue
        try:
            return function(path, thumbnail)
        except TypeError:
            return function(path)
    raise AttributeError("No project export function is available")


def _workflow(name: str, kwargs: dict[str, Any]) -> Any:
    if name == "ping":
        return {"pong": True, "protocol_version": PROTOCOL_VERSION}
    if name == "scene_info":
        return _scene_snapshot()
    if name == "runtime_manifest":
        return _probe_runtime()
    if name == "checkpoint" or name == "save_project":
        path = str(kwargs["path"])
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        return {"path": _save_project(path, bool(kwargs.get("thumbnail", False)))}
    if name == "new_project":
        return _safe_call("utility_api", ("NewProject",))
    if name == "open_project":
        path = str(kwargs["path"])
        if Path(path).suffix.lower() == ".zprj":
            options = _decode(
                {
                    "$type": "ImportZPRJOption",
                    "fields": {
                        "bAppend": False,
                        "bLoadGarment": True,
                        "bLoadAvatar": True,
                        "bLoadSceneAndProps": True,
                        "bLoadRenderProperties": True,
                        "bLoadCustomView": True,
                    },
                }
            )
            loaded = _safe_call("import_api", ("ImportZprjW", "ImportZprj"), path, options)
            if not loaded:
                raise RuntimeError(f"Project import failed: {path}")
            return loaded
        return _safe_call("import_api", ("ImportFileW", "ImportFile"), path)
    if name == "list_patterns":
        pattern_api = importlib.import_module("pattern_api")
        count_function = getattr(pattern_api, "GetPatternCount", None)
        if count_function is None:
            count_function = pattern_api.GetPatternSize
        count = int(count_function())
        rows = []
        for index in range(count):
            row: dict[str, Any] = {"index": index}
            for key, (module_name, candidates) in {
                "name": (
                    "pattern_api",
                    ("GetPatternPieceName", "GetPatternNameW", "GetPatternName"),
                ),
                "fabric_index": ("fabric_api", ("GetFabricIndexForPattern",)),
            }.items():
                module = importlib.import_module(module_name)
                for candidate in candidates:
                    function = getattr(module, candidate, None)
                    if callable(function):
                        try:
                            row[key] = function(index)
                            break
                        except Exception:
                            continue
            rows.append(row)
        return rows
    if name == "list_fabrics":
        fabric_api = importlib.import_module("fabric_api")
        try:
            count = int(fabric_api.GetFabricCount(True))
        except TypeError:
            count = int(fabric_api.GetFabricCount())
        rows = []
        for index in range(count):
            row: dict[str, Any] = {"index": index}
            for candidate in ("GetFabricNameW", "GetFabricName"):
                function = getattr(fabric_api, candidate, None)
                if callable(function):
                    try:
                        row["name"] = function(index)
                        break
                    except Exception:
                        continue
            rows.append(row)
        return rows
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


def _request_deadline(request: dict[str, Any]) -> datetime:
    deadline = datetime.fromisoformat(str(request["deadline_at"]).replace("Z", "+00:00"))
    if deadline.tzinfo is None:
        deadline = deadline.replace(tzinfo=UTC)
    return deadline


def _claim_request() -> tuple[Path, dict[str, Any]] | None:
    for directory in (REQUESTS_DIR, PROCESSING_DIR, RESPONSES_DIR, FAILED_DIR):
        directory.mkdir(parents=True, exist_ok=True)
    candidates = sorted(REQUESTS_DIR.glob("*.json"), key=lambda item: item.stat().st_mtime_ns)
    # A request left behind by a dropped trigger has expired by the next call; claiming it
    # instead of the live request would leave every later call one request behind.
    for source in candidates:
        if source.stat().st_size > MAX_REQUEST_BYTES:
            os.replace(source, FAILED_DIR / source.name)
            continue
        claimed = PROCESSING_DIR / source.name
        os.replace(source, claimed)
        try:
            request = json.loads(claimed.read_text(encoding="utf-8"))
        except ValueError:
            os.replace(claimed, FAILED_DIR / claimed.name)
            continue
        try:
            expired = datetime.now(UTC) > _request_deadline(request)
        except (KeyError, TypeError, ValueError):
            expired = False  # main() reports the malformed request to its client
        if expired:
            os.replace(claimed, FAILED_DIR / claimed.name)
            continue
        return claimed, request
    return None


def main() -> None:
    started = perf_counter()
    claimed = _claim_request()
    if claimed is None:
        return
    request_path, request = claimed
    request_id = str(request.get("request_id", request_path.stem))
    operation = request.get("operation") if isinstance(request.get("operation"), dict) else {}
    capability_id = str(operation.get("capability_id", "unknown"))
    route = "python_api" if operation.get("kind") == "api" else "workflow"
    response: dict[str, Any] = {
        "status": "error",
        "request_id": request_id,
        "capability_id": capability_id,
        "route": route,
        "changed": request.get("risk") != "read_only",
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
        if int(request.get("protocol_version", 0)) != PROTOCOL_VERSION:
            raise ValueError("Unsupported protocol version")
        if datetime.now(UTC) > _request_deadline(request):
            raise TimeoutError("Request deadline expired before dispatch")

        expected = request.get("expected_scene_fingerprint")
        if expected and expected != _scene_fingerprint():
            response["status"] = "precondition_failed"
            response["error"] = "Scene fingerprint changed before dispatch"
        else:
            kind = operation.get("kind")
            if kind == "probe":
                value = _probe_runtime()
            elif kind == "api":
                value = _invoke_api(operation)
            elif kind == "workflow":
                value = _workflow(str(operation.get("workflow")), operation.get("kwargs", {}))
            else:
                raise ValueError(f"Unknown operation kind: {kind}")
            response["status"] = "ok"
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
