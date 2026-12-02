"""P03: the motion workflow refuses before any side effect without a real observer."""

from types import SimpleNamespace

import pytest

from marvd_mcp.alembic_import_profile import OPTION_TYPE, alembic_import_binding
from marvd_mcp.animation_motion import (
    ALEMBIC_CAPABILITY,
    MOTION_OBSERVER,
    SIGNATURE,
    _native_boolean,
    _route_settings,
    _same_option_schema,
    load_motion,
    motion_load_profile,
    motion_route,
    resolve_motion_observer,
)


def profile():
    return {
        "kind": "motion_load",
        "capability_id": "api.import_api.ImportFBXW",
        "options": {},
        "runtime_fingerprint": "a" * 64,
        "timeout": 120,
        "motion_observer": MOTION_OBSERVER,
        "export_profile": {
            "profile": {"options": {"bExportAvatar": True, "bExportGarment": False}},
            "binding": {"runtime_fingerprint": "a" * 64},
        },
    }


class Source:
    path = "D:/motion/sample.fbx"
    source_sha256 = "b" * 64
    rest_pose_sha256 = "c" * 64

    def validate_file(self):
        return None


def session(adapters, bindings):
    bridge = SimpleNamespace(
        observation_adapters=adapters, bindings=bindings, job_context={"policy_grant": {}}
    )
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
    garment_only = {
        **profile(),
        "export_profile": {
            "profile": {"options": {"bExportGarment": True, "bExportAvatar": False}},
            "binding": {"runtime_fingerprint": "a" * 64},
        },
    }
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
    assert (
        resolve_motion_observer(session({MOTION_OBSERVER: observer}, bindings), profile())
        is observer
    )


def test_the_option_abi_is_the_schema_not_the_live_default_values():
    sealed = {
        "$codec": "native",
        "type": "ImportExportOption",
        "fields": {"bExportAvatar": True, "scale": 1.0, "axisX": 0},
    }
    # Measured 2026-09-28: MD reported bSaveColorWaysSingleFile True before an export and
    # False after one, so a changed default is not an ABI change.
    changed_default = {
        "$codec": "native",
        "type": "ImportExportOption",
        "fields": {"bExportAvatar": False, "scale": 0.1, "axisX": 2},
    }
    assert _same_option_schema(sealed, changed_default) is True
    assert (
        _same_option_schema(sealed, {**sealed, "fields": {"bExportAvatar": True, "scale": 1.0}})
        is False
    )
    assert (
        _same_option_schema(sealed, {**sealed, "fields": {**sealed["fields"], "axisX": 0.0}})
        is False
    )
    assert (
        _same_option_schema(
            sealed, {"$codec": "native", "type": "Other", "fields": sealed["fields"]}
        )
        is False
    )
    assert _same_option_schema(sealed, None) is False


def test_the_native_boolean_is_read_without_the_effect_axes():
    from marvd_mcp.shared.codec import NativeCodec

    assert (
        _native_boolean(
            {
                'result': NativeCodec().encode(
                    {'native_return': True, 'postcondition': {'avatar_count': 1}}
                )
            }
        )
        is True
    )
    # A mutating receipt carries effect_state unknown by design; the boolean is still the
    # host's own return and is the only thing this profile treats as acceptance.
    unsettled = {
        "transport_state": "responded",
        "api_outcome": "success",
        "native_started": True,
        "effect_state": "unknown",
        "postcondition_state": "not_applicable",
        "result": True,
    }
    assert _native_boolean(unsettled) is True
    assert _native_boolean({**unsettled, "result": False}) is False
    assert (
        _native_boolean({key: value for key, value in unsettled.items() if key != "result"}) is None
    )
    assert _native_boolean({"result": {"$codec": "native", "type": "bool", "value": True}}) is None


def test_the_source_format_selects_the_reviewed_import_route():
    assert motion_route("D:/fixtures/walk.fbx") == ".fbx"
    assert motion_route("D:/fixtures/walk.ABC") == ".abc"
    with pytest.raises(ValueError, match="MOTION_LOAD_SOURCE_FORMAT_UNSUPPORTED:.obj"):
        motion_route("D:/fixtures/walk.obj")


def test_the_alembic_route_reads_its_own_sealed_and_live_options():
    config = {
        "capability_id": "api.import_api.ImportFBXW",
        "options": {"$codec": "native"},
        "alembic": {
            "capability_id": ALEMBIC_CAPABILITY,
            "signature": "ImportAlembic(arg0: str, arg1: Marvelous::ImportAlembicOption) -> bool",
            "options": {"$codec": "native", "type": OPTION_TYPE, "fields": {}},
        },
    }
    expected = {
        "options": {"$codec": "native", "type": "ImportExportOption", "fields": {"a": 1}},
        "alembic": {
            "capability_id": ALEMBIC_CAPABILITY,
            "signature": "s",
            "options": {"$codec": "native", "type": OPTION_TYPE, "fields": {}},
        },
    }
    sealed, live = _route_settings(config, expected, ".abc")
    assert sealed["capability_id"] == ALEMBIC_CAPABILITY and sealed["options"]["fields"] == {}
    assert live["options"] == {"$codec": "native", "type": OPTION_TYPE, "fields": {}}
    sealed_fbx, live_fbx = _route_settings(config, expected, ".fbx")
    assert sealed_fbx["capability_id"] == "api.import_api.ImportFBXW"
    assert sealed_fbx["signature"] == SIGNATURE
    assert live_fbx["options"] == {
        "$codec": "native",
        "type": "ImportExportOption",
        "fields": {"a": 1},
    }


def test_the_alembic_binding_sends_the_native_defaults_and_refuses_an_unobserved_signature():
    runtime = {
        "md_build": "2026.1.149.58486",
        "python_abi": "cpython-311",
        "plugin_hash": "a" * 64,
        "option_types": [{"name": OPTION_TYPE, "fields": [], "error": None}],
        "modules": {
            "import_api": {
                "available": True,
                "functions": [
                    {
                        "name": "ImportAlembic",
                        "signatures": [
                            "ImportAlembic(arg0: str, arg1: Marvelous::ImportAlembicOption) -> bool"
                        ],
                    }
                ],
            },
            "export_api": {"available": True, "functions": []},
        },
    }
    binding, options = alembic_import_binding(runtime, profile_id="candidate")
    assert binding["option_fields"] == {OPTION_TYPE: {}}
    assert options == {"$codec": "native", "type": OPTION_TYPE, "fields": {}}
    assert binding["function"] == "ImportAlembic" and binding["return_rule"] == "BooleanSuccess"
    changed = {
        "md_build": "2026.1.149.58486",
        "python_abi": "cpython-311",
        "plugin_hash": "a" * 64,
        "option_types": [{"name": OPTION_TYPE, "fields": [], "error": None}],
        "modules": {
            "import_api": {
                "available": True,
                "functions": [
                    {"name": "ImportAlembic", "signatures": ["ImportAlembic(arg0: str) -> bool"]}
                ],
            }
        },
    }
    with pytest.raises(ValueError, match="ALEMBIC_IMPORT_SIGNATURE_UNOBSERVED"):
        alembic_import_binding(changed, profile_id="candidate")


def test_fbx_route_does_not_require_the_alembic_import(monkeypatch):
    """R02: a runtime without ImportAlembic keeps the FBX motion route; only .abc is refused."""
    import marvd_mcp.animation_motion as motion

    monkeypatch.setattr(
        "marvd_mcp.avatar_import_profile.avatar_import_binding",
        lambda runtime, profile_id, live_motion_schema=False: (
            {"option_fields": {}, "runtime_fingerprint": "a" * 64},
            {"$codec": "native", "type": "ImportExportOption", "fields": {}},
        ),
    )

    def no_alembic(runtime, profile_id):
        raise ValueError("ALEMBIC_IMPORT_SIGNATURE_UNOBSERVED")

    monkeypatch.setattr(motion, "alembic_import_binding", no_alembic)
    runtime = {
        "modules": {
            "import_api": {
                "available": True,
                "functions": [{"name": "ImportFBXW", "signatures": [SIGNATURE]}],
            }
        }
    }
    built = motion_load_profile(runtime, profile_id="candidate")
    assert set(built["bindings"]) == {"api.import_api.ImportFBXW"}
    assert built["profile"]["alembic"] == {"unavailable": "ALEMBIC_IMPORT_SIGNATURE_UNOBSERVED"}
    sealed, live = _route_settings(built["profile"], built["profile"], ".fbx")
    assert sealed["capability_id"] == "api.import_api.ImportFBXW"
    with pytest.raises(ValueError, match="MOTION_LOAD_ROUTE_UNAVAILABLE:.abc"):
        _route_settings(built["profile"], built["profile"], ".abc")
