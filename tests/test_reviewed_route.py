"""Reviewed UI route: installed menu -> form -> confirm, with only broker-validated paths
from the caller.
"""

from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from marvd_mcp.reviewed_route import route_profiles, run_reviewed_route, validate_reviewed_route
from marvd_mcp.route_observers import cache_export_observed, cache_export_preconditions

MENU = {"menu_path": [["파일"], ["Export"], ["Alembic"]]}
FORM = {
    "form": {
        "dialog": {"title": "Export Alembic", "control_type": "Window"},
        "steps": [
            {
                "automation_id": "m_PathEdit",
                "control_type": "Edit",
                "operation": "set_text",
                "value": {"argument": "output"},
            },
            {
                "automation_id": "m_AnimationCheck",
                "control_type": "CheckBox",
                "operation": "set_toggle",
                "value": 1,
            },
        ],
    }
}
CONFIRM = {
    "dialog_confirm": {"title": "Export Alembic", "control_type": "Window"},
    "confirm": {"automation_id": "m_OkButton", "control_type": "Button"},
}
PATHS = ({"name": "output", "direction": "output", "kind": "file", "extensions": [".abc"]},)


def test_menu_form_confirm_route_is_valid():
    assert (
        len(
            validate_reviewed_route(
                {"route": [MENU, FORM, CONFIRM]},
                {"output": "str"},
                PATHS,
                {"scene_read", "file_write"},
            )
        )
        == 3
    )


@pytest.mark.parametrize(
    "route,arguments,effects,reason",
    [
        ([FORM, CONFIRM], {"output": "str"}, {"file_write"}, "ORDER"),  # must open with a menu
        ([MENU, FORM], {"output": "str"}, {"file_write"}, "ORDER"),  # must end with a confirm
        ([MENU, MENU, FORM, CONFIRM], {"output": "str"}, {"file_write"}, "ORDER"),
        (
            [MENU, FORM, CONFIRM],
            {"output": "str"},
            {"scene_read"},
            "FILE_WRITE",
        ),  # output needs file_write
        (
            [MENU, FORM, CONFIRM],
            {"output": "str", "extra": "str"},
            {"file_write"},
            "BOUND_PATHS",
        ),  # no path spec
        (
            [MENU, CONFIRM],
            {"output": "str"},
            {"file_write"},
            "ARGUMENT_BINDING",
        ),  # path never written
        ([MENU, FORM, CONFIRM], {"output": "str"}, {"file_write", "external"}, "EFFECTS"),
        (
            [MENU, {"control_click": {"automation_id": "x", "control_type": "Button"}}, CONFIRM],
            {"output": "str"},
            {"file_write"},
            "STEP",
        ),
    ],
)
def test_invalid_routes_are_refused(route, arguments, effects, reason):
    with pytest.raises(ValueError, match=reason):
        validate_reviewed_route({"route": route}, arguments, PATHS, effects)


def test_a_placeholder_outside_an_edit_is_refused():
    bad = {
        "form": {
            **FORM["form"],
            "steps": [
                {
                    "automation_id": "c",
                    "control_type": "ComboBox",
                    "operation": "select",
                    "value": {"argument": "output"},
                }
            ],
        }
    }
    with pytest.raises(ValueError, match="NOT_IN_EDIT"):
        validate_reviewed_route(
            {"route": [MENU, bad, CONFIRM]}, {"output": "str"}, PATHS, {"file_write"}
        )


class UI:
    def __init__(self, fail_at=None):
        self.calls, self.fail_at = [], fail_at

    def _reply(self, kind, **extra):
        self.calls.append((kind, extra))
        failed = len(self.calls) - 1 == self.fail_at
        return {
            "reason_code": "UI_CONTROL_UNRESOLVED" if failed else None,
            "transport_state": "uncertain",
        }

    def invoke_reviewed_menu(self, request_id, *, menu_path, timeout):
        return self._reply("menu", menu_path=menu_path)

    def invoke_reviewed_form(self, request_id, *, form, path_roots, timeout):
        reply = self._reply("form", form=form, path_roots=path_roots)
        return {**reply, "form_observation": {"steps": form["steps"]}}

    def invoke_reviewed_dialog(self, request_id, *, dialog, confirm, timeout):
        return self._reply("confirm", dialog=dialog, confirm=confirm)


def test_route_substitutes_only_the_validated_path_and_admits_only_that_path(tmp_path):
    ui, target = UI(), str(tmp_path / "cache.abc")
    reply = run_reviewed_route(
        ui, str(uuid4()), [MENU, FORM, CONFIRM], {"output": target}, timeout=10
    )
    assert reply["route_completed"] is True and [c[0] for c in ui.calls] == [
        "menu",
        "form",
        "confirm",
    ]
    form_call = ui.calls[1][1]
    assert form_call["form"]["steps"][0]["value"] == target
    assert form_call["path_roots"] == (Path(target),)


def test_route_stops_at_the_first_step_that_did_not_land(tmp_path):
    ui = UI(fail_at=1)
    reply = run_reviewed_route(
        ui, str(uuid4()), [MENU, FORM, CONFIRM], {"output": str(tmp_path / "c.abc")}, timeout=10
    )
    assert reply["route_completed"] is False and reply["failed_step"] == 1 and len(ui.calls) == 2


def capture(**overrides):
    return {
        "profile": "animation_cache_export_abc",
        "kind": "cache_export",
        "route": [MENU, FORM, CONFIRM],
        "output_extension": ".abc",
        "captured": {"host_version": "2026.1.149", "evidence": "capture.json"},
        **overrides,
    }


def test_captures_become_cache_export_profiles_and_document_only_routes_stay_blocked():
    profiles, blocked = route_profiles(
        "f" * 64,
        {
            "routes": [
                capture(),
                capture(
                    profile="joint_animation_import", kind="motion_import", output_extension=".fbx"
                ),
            ]
        },
    )
    contract = profiles["animation_cache_export_abc"]["contract"]
    assert contract["ui_action"] == "reviewed_route" and contract["argument_types"] == {
        "output": "str"
    }
    assert contract["binding"]["paths"][0]["extensions"] == [".abc"]
    assert blocked == {"joint_animation_import": "ROUTE_SEMANTIC_OBSERVER_UNAVAILABLE"}
    with pytest.raises(ValueError, match="PROVENANCE"):
        route_profiles("f" * 64, {"routes": [capture(captured={"host_version": "x"})]})
    with pytest.raises(ValueError, match="KIND"):
        route_profiles("f" * 64, {"routes": [capture(output_extension=".obj")]})


def contract_for(tmp_path):
    profile, _ = route_profiles("f" * 64, {"routes": [capture()]})
    return SimpleNamespace(**profile["animation_cache_export_abc"]["contract"])


def test_export_observer_requires_an_absent_target_and_a_moving_cache(tmp_path):
    contract = contract_for(tmp_path)
    target = tmp_path / "cache.abc"
    assert cache_export_preconditions(None, contract, {"output": str(target)}) == (
        "cache_export_target_absent",
    )
    measured = {
        "state": "passed",
        "reason_code": None,
        "measurements": {"moving_objects": ["Cloth"]},
    }
    bridge = SimpleNamespace(
        time_sample_readers={".abc": lambda path: measured}, output_roots=(tmp_path,)
    )
    session = SimpleNamespace(bridge=bridge)
    absent = cache_export_observed(
        session, contract, {"output": str(target)}, "r", {"route_completed": True}
    )
    assert absent.passed is False and absent.effect_state == "unknown"
    target.write_bytes(b"abc")
    assert cache_export_preconditions(None, contract, {"output": str(target)}) == ()
    observed = cache_export_observed(
        session, contract, {"output": str(target)}, "r", {"route_completed": True}
    )
    assert observed.passed is True and observed.measurements["time_samples"] == {
        "moving_objects": ["Cloth"]
    }
    bridge.time_sample_readers = {
        ".abc": lambda path: {"state": "failed", "reason_code": "ALEMBIC_CACHE_ANIMATION_STATIC"}
    }
    static = cache_export_observed(
        session, contract, {"output": str(target)}, "r", {"route_completed": True}
    )
    assert (
        static.passed is False
        and static.measurements["time_sample_reason_code"] == "ALEMBIC_CACHE_ANIMATION_STATIC"
    )


def handler_config(**overrides):
    profile, _ = route_profiles("d" * 64, {"routes": [capture()]})
    config = profile["animation_cache_export_abc"]
    config["contract"].update(overrides)
    config.update(semantic_observer="not-installed", precondition_observer="not-installed")
    return config


def test_handler_admits_a_captured_route_shape_and_refuses_widened_ones():
    from marvd_mcp.advanced_runtime import build_advanced_handler

    session = SimpleNamespace(bridge=SimpleNamespace(observation_adapters={}))
    # Shape accepted: the builder gets as far as the (absent) installed observer.
    with pytest.raises(ValueError, match="SEMANTIC_ADAPTER_UNAVAILABLE"):
        build_advanced_handler(session, "animation_cache_export_abc", handler_config())
    for widened in ({"dialog_classification": "none"}, {"ui_constants": {"button": "left"}}):
        with pytest.raises(ValueError, match="ADVANCED_UI_PROFILE_UNSUPPORTED"):
            build_advanced_handler(session, "animation_cache_export_abc", handler_config(**widened))
    config = handler_config()
    config["contract"]["binding"] = {
        **config["contract"]["binding"],
        "effects": ["scene_read", "external"],
    }
    with pytest.raises(ValueError, match="ADVANCED_UI_PROFILE_UNSUPPORTED"):
        build_advanced_handler(session, "animation_cache_export_abc", config)
