"""P03: the motion workflow refuses before any side effect without a real observer."""
from types import SimpleNamespace

import pytest

from marvd_mcp.animation_motion import (
    MOTION_OBSERVER,
    _native_boolean,
    _same_option_schema,
    load_motion,
    motion_load_profile,
    resolve_motion_observer,
)


def profile():
    return {"kind": "motion_load", "capability_id": "api.import_api.ImportFBXW",
            "options": {}, "runtime_fingerprint": "a" * 64, "timeout": 120,
            "motion_observer": MOTION_OBSERVER,
            "export_profile": {"profile": {"options": {"bExportAvatar": True, "bExportGarment": False}},
                               "binding": {"runtime_fingerprint": "a" * 64}}}


class Source:
    path = "D:/motion/sample.fbx"
    source_sha256 = "b" * 64
    rest_pose_sha256 = "c" * 64

    def validate_file(self):
        return None


def session(adapters, bindings):
    bridge = SimpleNamespace(observation_adapters=adapters, bindings=bindings,
                             job_context={"policy_grant": {}})
    return SimpleNamespace(bridge=bridge, writer=lambda: pytest.fail("no side effect allowed"))


def test_profile_defaults_to_the_required_observer():
    import inspect

    default = inspect.signature(motion_load_profile).parameters["motion_observer"].default
    assert default == MOTION_OBSERVER


def test_unregistered_observer_is_a_configuration_error_before_any_side_effect():
    live = session({}, {})
    with pytest.raises(ValueError, match="MOTION_OBSERVER_UNAVAILABLE:" + MOTION_OBSERVER):
        resolve_motion_observer(live, profile())
    with pytest.raises(ValueError, match="MOTION_OBSERVER_UNAVAILABLE"):
        load_motion(live, profile(), Source())


def test_unconfigured_observer_is_refused():
    with pytest.raises(ValueError, match="MOTION_OBSERVER_NOT_CONFIGURED"):
        resolve_motion_observer(session({}, {}), {"kind": "motion_load", "motion_observer": None})


def test_avatar_export_profile_is_required_before_any_side_effect():
    def observer(session, snapshot, result):
        raise AssertionError("never called")

    live = session({MOTION_OBSERVER: observer}, {})
    without = {key: value for key, value in profile().items() if key != "export_profile"}
    with pytest.raises(ValueError, match="MOTION_OBSERVER_AVATAR_EXPORT_PROFILE_REQUIRED"):
        resolve_motion_observer(live, without)
    garment_only = {**profile(), "export_profile": {
        "profile": {"options": {"bExportGarment": True, "bExportAvatar": False}},
        "binding": {"runtime_fingerprint": "a" * 64}}}
    with pytest.raises(ValueError, match="MOTION_OBSERVER_AVATAR_EXPORT_PROFILE_REQUIRED"):
        resolve_motion_observer(live, garment_only)


def test_missing_required_bindings_are_refused_before_the_import():
    def observer(session, snapshot, result):
        raise AssertionError("never called")

    observer.required_bindings = ("api.utility_api.GetEndAnimationFrame",)
    live = session({MOTION_OBSERVER: observer}, {})
    with pytest.raises(ValueError, match="MOTION_OBSERVER_BINDINGS_MISSING"):
        resolve_motion_observer(live, profile())


def test_registered_observer_with_its_bindings_resolves():
    def observer(session, snapshot, result):
        raise AssertionError("never called")

    observer.required_bindings = ("api.utility_api.GetEndAnimationFrame",)
    bindings = {"api.utility_api.GetEndAnimationFrame": {}}
    assert resolve_motion_observer(session({MOTION_OBSERVER: observer}, bindings),
                                   profile()) is observer


def test_the_option_abi_is_the_schema_not_the_live_default_values():
    sealed = {"$codec": "native", "type": "ImportExportOption",
              "fields": {"bExportAvatar": True, "scale": 1.0, "axisX": 0}}
    # Measured 2026-09-28: MD reported bSaveColorWaysSingleFile True before an export and
    # False after one, so a changed default is not an ABI change.
    changed_default = {"$codec": "native", "type": "ImportExportOption",
                       "fields": {"bExportAvatar": False, "scale": 0.1, "axisX": 2}}
    assert _same_option_schema(sealed, changed_default) is True
    assert _same_option_schema(sealed, {**sealed, "fields": {"bExportAvatar": True, "scale": 1.0}}) is False
    assert _same_option_schema(sealed, {**sealed, "fields": {**sealed["fields"], "axisX": 0.0}}) is False
    assert _same_option_schema(sealed, {"$codec": "native", "type": "Other", "fields": sealed["fields"]}) is False
    assert _same_option_schema(sealed, None) is False


def test_the_native_boolean_is_read_without_the_effect_axes():
    # A mutating receipt carries effect_state unknown by design; the boolean is still the
    # host's own return and is the only thing this profile treats as acceptance.
    unsettled = {"transport_state": "responded", "api_outcome": "success", "native_started": True,
                 "effect_state": "unknown", "postcondition_state": "not_applicable", "result": True}
    assert _native_boolean(unsettled) is True
    assert _native_boolean({**unsettled, "result": False}) is False
    assert _native_boolean({key: value for key, value in unsettled.items() if key != "result"}) is None
    assert _native_boolean({"result": {"$codec": "native", "type": "bool", "value": True}}) is None
