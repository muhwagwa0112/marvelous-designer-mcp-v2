"""Fixed read-only target catalogue for the one-panel/one-avatar reference case."""

from . import native_call_budget as budget
from .build_qualification import documented_signatures
from .codec import digest

WORKFLOW = "observe_calibration_targets_v1"
CALL_LIMIT = 64
SIGNATURES = {
    ("pattern_api", "GetPatternCount"): {"GetPatternCount() -> int"},
    ("pattern_api", "GetPatternPieceName"): {"GetPatternPieceName(arg0: int) -> str"},
    ("export_api", "GetAvatarCount"): {"GetAvatarCount() -> int"},
    ("export_api", "GetAvatarNameList"): {"GetAvatarNameList() -> List[str]"},
}


def observe(kwargs, *, load_module, scope_observer):
    if kwargs != {budget.ARGUMENT: CALL_LIMIT}:
        raise ValueError("CALIBRATION_REFERENCE_READ_ARGUMENTS_INVALID")
    modules = {name: load_module(name) for name in ("pattern_api", "export_api")}
    for (module, name), expected in SIGNATURES.items():
        native = getattr(modules[module], name, None)
        if not callable(native) or documented_signatures(name, native.__doc__) != expected:
            raise ValueError("CALIBRATION_REFERENCE_SIGNATURE_UNSUPPORTED:" + name)
    # The dispatcher's active call counter wraps both the scope reads and APIs.
    before = scope_observer()
    patterns = modules["pattern_api"].GetPatternCount()
    avatars = modules["export_api"].GetAvatarCount()
    if type(patterns) is not int or patterns != 1 or type(avatars) is not int or avatars != 1:
        raise ValueError("CALIBRATION_ONE_PANEL_ONE_AVATAR_REFERENCE_REQUIRED")
    name = modules["pattern_api"].GetPatternPieceName(0)
    names = modules["export_api"].GetAvatarNameList()
    if (
        type(name) is not str
        or not name
        or type(names) is not list
        or len(names) != 1
        or type(names[0]) is not str
        or not names[0]
    ):
        raise ValueError("CALIBRATION_REFERENCE_TARGET_NAMES_UNOBSERVED")
    after = scope_observer()
    if before != after:
        raise ValueError("CALIBRATION_REFERENCE_SCOPE_CHANGED")
    catalogue = {
        "garment": [{"native_index": 0, "native_name": name}],
        "avatar": [{"native_index": 0, "native_name": names[0]}],
    }
    return {
        "contract": "raw_calibration_reference_targets_v1",
        "status": "ok",
        "changed": False,
        "effect_state": "none",
        "postcondition_state": "passed",
        "native_started": True,
        "document_scope": before,
        "targets": catalogue,
        "targets_sha256": digest(catalogue),
        "physical_calibration_verified": False,
        "success_scope": "raw_reference_target_catalogue",
    }
