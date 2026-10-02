"""Reviewed UI route: an installer-owned sequence of menu, form and confirm steps.

Some host features (Joint Animation import, animation-range cache export, native retopology) have
no scriptable binding and are reached through a menu entry that opens a modal. A reviewed route
is the exact sequence the installer captured for one such feature: open the menu, set the exact
controls of the modal it opens, confirm it. Every step goes through the existing isolated UI
worker actions, so each keeps its own exact-identity and focus checks.

The caller supplies nothing but the declared path arguments. A path argument is written into
exactly one Edit control, and only after the broker validated it against the contract's path
spec (output inside the approved output roots, input observed on the host); the worker is then
given that exact path as its only admissible root. Everything else (menu titles, dialog titles,
control identities, toggle states, combo entries) is installed selector data.

Success is never taken from the worker: a completed route is only delivery evidence handed to the
contract's semantic observer.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .ui_worker import validate_reviewed_dialog, validate_reviewed_form, validate_reviewed_menu_path

MAX_ROUTE_STEPS = 8
ROUTE_STEP_KINDS = ("menu_path", "form", "dialog_confirm")
ROUTE_EFFECTS = frozenset({"scene_read", "scene_write", "file_write"})
PLACEHOLDER = "argument"


def _is_placeholder(value: Any) -> bool:
    return type(value) is dict and set(value) == {PLACEHOLDER}


def _substituted_form(form: dict[str, Any], arguments: dict[str, Any]) -> dict[str, Any]:
    steps = []
    for step in form["steps"]:
        value = step["value"]
        steps.append(
            {**step, "value": arguments[value[PLACEHOLDER]] if _is_placeholder(value) else value}
        )
    return {"dialog": dict(form["dialog"]), "steps": steps}


def validate_reviewed_route(
    selector: Any,
    argument_types: dict[str, str],
    path_specs: tuple[dict[str, Any], ...],
    effects: set[str],
) -> list[dict[str, Any]]:
    """Structural check of an installed route; this is not authorization.

    A route opens with a menu path, ends with a dialog confirm, and every declared argument is a
    string path bound by exactly one path spec and written by exactly one Edit step.
    """
    if type(selector) is not dict or set(selector) != {"route"}:
        raise ValueError("REVIEWED_ROUTE_SHAPE_INVALID")
    route = selector["route"]
    if type(route) is not list or not 2 <= len(route) <= MAX_ROUTE_STEPS:
        raise ValueError("REVIEWED_ROUTE_SHAPE_INVALID")
    kinds = []
    for step in route:
        if (
            type(step) is not dict
            or not step
            or not set(step) <= set(ROUTE_STEP_KINDS) | {"confirm"}
        ):
            raise ValueError("REVIEWED_ROUTE_STEP_INVALID")
        kind = next((name for name in ROUTE_STEP_KINDS if name in step), None)
        expected = {"dialog_confirm", "confirm"} if kind == "dialog_confirm" else {kind}
        if kind is None or set(step) != expected:
            raise ValueError("REVIEWED_ROUTE_STEP_INVALID")
        kinds.append(kind)
    if kinds[0] != "menu_path" or kinds[-1] != "dialog_confirm" or kinds.count("menu_path") != 1:
        raise ValueError("REVIEWED_ROUTE_ORDER_INVALID")
    specs = {spec["name"]: spec for spec in path_specs}
    if set(specs) != set(argument_types) or any(kind != "str" for kind in argument_types.values()):
        raise ValueError("REVIEWED_ROUTE_ARGUMENTS_MUST_BE_BOUND_PATHS")
    if (
        any(spec["direction"] == "output" for spec in specs.values())
        and "file_write" not in effects
    ):
        raise ValueError("REVIEWED_ROUTE_OUTPUT_REQUIRES_FILE_WRITE")
    if not effects or set(effects) - ROUTE_EFFECTS:
        raise ValueError("REVIEWED_ROUTE_EFFECTS_INVALID")
    referenced = []
    for step, kind in zip(route, kinds, strict=True):
        if kind == "menu_path":
            validate_reviewed_menu_path(step["menu_path"])
        elif kind == "dialog_confirm":
            validate_reviewed_dialog(step["dialog_confirm"], step["confirm"])
        else:
            form = step["form"]
            if type(form) is not dict or type(form.get("steps")) is not list:
                raise ValueError("REVIEWED_ROUTE_STEP_INVALID")
            for item in form["steps"]:
                if type(item) is dict and _is_placeholder(item.get("value")):
                    if item.get("control_type") != "Edit" or item.get("operation") != "set_text":
                        raise ValueError("REVIEWED_ROUTE_ARGUMENT_NOT_IN_EDIT")
                    referenced.append(item["value"][PLACEHOLDER])
            # Placeholders are validated against a representative absolute path.
            validate_reviewed_form(
                _substituted_form(form, {name: "C:/route/placeholder" for name in specs})
            )
    if sorted(referenced) != sorted(specs):
        raise ValueError("REVIEWED_ROUTE_ARGUMENT_BINDING_INVALID")
    return route


def run_reviewed_route(
    ui: Any,
    request_id: str,
    route: list[dict[str, Any]],
    arguments: dict[str, str],
    *,
    timeout: float,
) -> dict[str, Any]:
    """Run the steps in order under one journal request; stop at the first step that did not land.

    ``arguments`` are the broker-validated paths. Each Edit step may only receive its own path.
    """
    trace = []
    reply: dict[str, Any] = {}
    for index, step in enumerate(route):
        if "menu_path" in step:
            reply = ui.invoke_reviewed_menu(
                request_id, menu_path=step["menu_path"], timeout=timeout
            )
            kind = "menu_path"
        elif "form" in step:
            form = _substituted_form(step["form"], arguments)
            roots = tuple(
                Path(item["value"]) for item in form["steps"] if item["control_type"] == "Edit"
            )
            reply = ui.invoke_reviewed_form(
                request_id, form=form, path_roots=roots, timeout=timeout
            )
            kind = "form"
        else:
            reply = ui.invoke_reviewed_dialog(
                request_id, dialog=step["dialog_confirm"], confirm=step["confirm"], timeout=timeout
            )
            kind = "dialog_confirm"
        trace.append(
            {
                "index": index,
                "kind": kind,
                "reason_code": reply.get("reason_code"),
                **(
                    {"form_observation": reply["form_observation"]}
                    if "form_observation" in reply
                    else {}
                ),
            }
        )
        if reply.get("reason_code"):
            return {**reply, "route": trace, "route_completed": False, "failed_step": index}
    return {**reply, "route": trace, "route_completed": True, "failed_step": None}


# Route kinds with a host-side semantic observer. Joint Animation import and native retopology
# change only the document, so a captured route for them stays blocked until an observer exists.
ROUTE_KINDS = {
    "cache_export": {
        "observer": "routed_cache_export_v1",
        "precondition_observer": "routed_cache_export_v1_preconditions",
        "postcondition": "routed_cache_time_samples_observed",
        "preconditions": ["cache_export_target_absent"],
        "effects": ["scene_read", "file_write"],
        "extensions": (".abc", ".usd", ".usdc"),
    },
}
BLOCKED_ROUTE_KINDS = {
    "motion_import": "ROUTE_SEMANTIC_OBSERVER_UNAVAILABLE",
    "retopology": "ROUTE_SEMANTIC_OBSERVER_UNAVAILABLE",
}
CAPTURE_KEYS = {"profile", "kind", "route", "output_extension", "captured"}


def route_profiles(fingerprint: str, captures: Any) -> tuple[dict[str, Any], dict[str, str]]:
    """Advanced profiles for installer-captured routes.

    Also returns the reason each other capture is blocked.

    A capture names the exact menu titles, dialog titles and control identities observed on this
    host build ("captured" records where); it is installer data, reviewed before registration.
    """
    from .shared.codec import digest

    if (
        type(captures) is not dict
        or set(captures) != {"routes"}
        or type(captures["routes"]) is not list
    ):
        raise ValueError("REVIEWED_ROUTE_CAPTURES_INVALID")
    profiles, blocked = {}, {}
    for capture in captures["routes"]:
        if (
            type(capture) is not dict
            or not set(capture) >= CAPTURE_KEYS
            or not set(capture) <= CAPTURE_KEYS | {"cache_mesh_paths", "cache_range"}
        ):
            raise ValueError("REVIEWED_ROUTE_CAPTURE_INVALID")
        name = capture["profile"]
        if (
            type(name) is not str
            or not name.replace("_", "").isalnum()
            or name in profiles
            or name in blocked
        ):
            raise ValueError("REVIEWED_ROUTE_CAPTURE_PROFILE_INVALID")
        captured = capture["captured"]
        if (
            type(captured) is not dict
            or not captured.get("host_version")
            or not captured.get("evidence")
        ):
            raise ValueError("REVIEWED_ROUTE_CAPTURE_PROVENANCE_REQUIRED")
        if capture["kind"] in BLOCKED_ROUTE_KINDS:
            blocked[name] = BLOCKED_ROUTE_KINDS[capture["kind"]]
            continue
        kind = ROUTE_KINDS.get(capture["kind"])
        if kind is None or capture["output_extension"] not in kind["extensions"]:
            raise ValueError("REVIEWED_ROUTE_CAPTURE_KIND_INVALID")
        binding = {
            "kind": "workflow",
            "module": None,
            "function": None,
            "workflow": "reviewed_route." + name,
            "effects": list(kind["effects"]),
            "paths": [
                {
                    "name": "output",
                    "direction": "output",
                    "kind": "file",
                    "extensions": [capture["output_extension"]],
                }
            ],
            "preconditions": list(kind["preconditions"]),
            "runtime_fingerprint": fingerprint,
            "scope": "reviewed UI route captured on " + str(captured["host_version"]),
            "captured": dict(captured),
        }
        if capture.get("cache_mesh_paths"):
            binding["cache_mesh_paths"] = list(capture["cache_mesh_paths"])
        if capture.get("cache_range") is not None:
            from .adapters.animation import compile_animation_range

            range_fields = capture["cache_range"]
            if type(range_fields) is not dict:
                raise ValueError("REVIEWED_CACHE_RANGE_INVALID")
            compile_animation_range(**range_fields)
            binding["cache_range"] = dict(range_fields)
        binding["contract_sha256"] = digest(binding)
        validate_reviewed_route(
            {"route": capture["route"]},
            {"output": "str"},
            tuple(binding["paths"]),
            set(binding["effects"]),
        )
        profiles[name] = {
            "contract": {
                "name": "ui." + name,
                "profile": name,
                "route": "ui",
                "ui_action": "reviewed_route",
                "selector": {"route": capture["route"]},
                "argument_types": {"output": "str"},
                "ui_constants": None,
                "dialog_classification": "reviewed_noncredential",
                "postcondition": kind["postcondition"],
                "binding": binding,
            },
            "semantic_observer": kind["observer"],
            "precondition_observer": kind["precondition_observer"],
        }
    return profiles, blocked
