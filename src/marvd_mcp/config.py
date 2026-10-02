from __future__ import annotations

import os
from pathlib import Path

PROTOCOL_VERSION = 2
SERVER_NAME = "marvelous-designer-v2"
PLUGIN_TITLE = "MarvD MCP Dispatcher"
MD_PROCESS_NAME = "MarvelousDesigner_Personal.exe"
MD_EXE = Path(
    os.environ.get(
        "MARVD_EXE",
        r"C:\Program Files\Marvelous Designer Personal\MarvelousDesigner_Personal.exe",
    )
)

API_MODULES = (
    "export_api",
    "import_api",
    "pattern_api",
    "fabric_api",
    "utility_api",
    "rest_api",
)
OPTION_MODULE = "ApiTypes"

LOCAL_APP_DATA = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
STATE_ROOT = Path(os.environ.get("MARVD_MCP_STATE", LOCAL_APP_DATA / "MarvD" / "MCP" / "v2"))
REQUESTS_DIR = STATE_ROOT / "requests"
RESPONSES_DIR = STATE_ROOT / "responses"
PUMPS_DIR = STATE_ROOT / "pumps"
JOBS_DIR = STATE_ROOT / "jobs"
DRAFTS_DIR = STATE_ROOT / "pattern-drafts"
CALLBACKS_DIR = STATE_ROOT / "callbacks"
EVIDENCE_DIR = STATE_ROOT / "evidence"
CHECKPOINTS_DIR = STATE_ROOT / "checkpoints"
BACKUPS_DIR = STATE_ROOT / "backups"
MANIFESTS_DIR = STATE_ROOT / "manifests"
LOCKS_DIR = STATE_ROOT / "locks"
SECRET_PATH = STATE_ROOT / "secret.bin"
CONFIRMATIONS_PATH = STATE_ROOT / "confirmations.json"
TRANSACTIONS_PATH = STATE_ROOT / "transactions.json"
VERIFICATION_PATH = STATE_ROOT / "verification.json"
CAPABILITY_VERIFICATION_PATH = STATE_ROOT / "capability-verification.json"
DEPENDENCY_OBSERVATIONS_PATH = STATE_ROOT / "dependency-observations.json"
SERVER_LOG_PATH = STATE_ROOT / "server.log"

PACKAGE_ROOT = Path(__file__).resolve().parent
DATA_DIR = PACKAGE_ROOT / "data"
OFFICIAL_MANIFEST_PATH = DATA_DIR / "official_api_manifest.json"
UI_CATALOG_PATH = DATA_DIR / "ui_catalog.json"
RUNTIME_MANIFEST_PATH = MANIFESTS_DIR / "runtime_api_manifest.json"
RUNTIME_UI_CATALOG_PATH = MANIFESTS_DIR / "runtime_ui_catalog.json"

PUBLIC_PLUGIN_SETTINGS = Path(
    os.environ.get(
        "MARVD_PLUGIN_SETTINGS",
        r"C:\Users\Public\Documents\MarvelousDesigner\Plugins\pluginSettings.json",
    )
)
REPO_ROOT = PACKAGE_ROOT.parents[1]
SOURCE_DISPATCHER_PATH = REPO_ROOT / "plugin" / "marvd_mcp_dispatcher.py"
BUNDLED_DISPATCHER_PATH = PACKAGE_ROOT / "plugin" / "marvd_mcp_dispatcher.py"
DISPATCHER_PATH = Path(
    os.environ.get(
        "MARVD_DISPATCHER_PATH",
        str(
            SOURCE_DISPATCHER_PATH if SOURCE_DISPATCHER_PATH.is_file() else BUNDLED_DISPATCHER_PATH
        ),
    )
)

DEFAULT_TIMEOUT_SECONDS = float(os.environ.get("MARVD_MCP_TIMEOUT", "120"))
CONFIRMATION_TTL_SECONDS = int(os.environ.get("MARVD_CONFIRMATION_TTL", "300"))
MAX_REQUEST_BYTES = 4 * 1024 * 1024


def ensure_state_dirs() -> None:
    for path in (
        STATE_ROOT,
        REQUESTS_DIR,
        RESPONSES_DIR,
        PUMPS_DIR,
        JOBS_DIR,
        DRAFTS_DIR,
        CALLBACKS_DIR,
        EVIDENCE_DIR,
        CHECKPOINTS_DIR,
        BACKUPS_DIR,
        MANIFESTS_DIR,
        LOCKS_DIR,
    ):
        path.mkdir(parents=True, exist_ok=True)
