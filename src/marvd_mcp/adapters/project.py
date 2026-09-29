"""Explicit project load semantics; no modal generic ImportFile fallback."""

from pathlib import Path

ZPRJ_FIELDS = {
    "bAppend": "bool",
    "bLoadGarment": "bool",
    "bLoadAvatar": "bool",
    "translationValueX": "float",
    "translationValueY": "float",
    "translationValueZ": "float",
    "bLoadSceneAndProps": "bool",
    "bLoadRenderProperties": "bool",
    "bLoadCustomView": "bool",
}


def compile_open_project(path: str) -> dict:
    file = Path(path)
    if not file.is_absolute() or file.suffix.lower() != ".zprj":
        raise ValueError("PROJECT_PATH_INVALID")
    options = {
        "bAppend": False,
        "bLoadGarment": True,
        "bLoadAvatar": True,
        "translationValueX": 0.0,
        "translationValueY": 0.0,
        "translationValueZ": 0.0,
        "bLoadSceneAndProps": True,
        "bLoadRenderProperties": True,
        "bLoadCustomView": True,
    }
    return {
        "kind": "api",
        "capability_id": "api.import_api.ImportZprjW",
        "module": "import_api",
        "function": "ImportZprjW",
        "workflow": None,
        "args": [str(file), {"$codec": "native", "type": "ImportZPRJOption", "fields": options}],
        "kwargs": {},
    }
