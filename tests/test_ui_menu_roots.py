"""Pure window graphs through production root collection/selector; no Windows or input."""

import time
from types import SimpleNamespace

import pytest

from marvd_mcp.ui_worker import (
    UIWorkerError,
    _menu_roots,
    _owned_menu_popup_matches,
    _owned_window_blocks_input,
    resolve_scoped_selector,
)


def test_only_a_background_qt_tooltip_is_exempt_from_the_owned_window_guard():
    assert not _owned_window_blocks_input("Qt6103QWindowToolTipSaveBits", foreground=False)
    assert _owned_window_blocks_input("Qt6103QWindowToolTipSaveBits", foreground=True)
    for native_class in ("Qt6103QWindowIcon", "#32770", "", "ToolTip"):
        assert _owned_window_blocks_input(native_class, foreground=False)


class Window:
    def __init__(
        self,
        kind,
        runtime,
        *,
        title="",
        automation_id="Owner.Menu",
        children=(),
        handle=0,
        visible=True,
        enabled=True,
    ):
        self.element_info = SimpleNamespace(
            control_type=kind, runtime_id=runtime, automation_id=automation_id, handle=handle
        )
        self.title, self.nodes = title, list(children)
        self.visible, self.enabled = visible, enabled

    def children(self, control_type=None):
        return [
            node
            for node in self.nodes
            if control_type is None or node.element_info.control_type == control_type
        ]

    def window_text(self):
        return self.title

    def is_visible(self):
        return self.visible

    def is_enabled(self):
        return self.enabled


def collect(popups, *, direct=(), bar=None, pids=None, owners=None):
    bar = bar or Window("MenuBar", (1,))
    window = Window("Window", (0,), automation_id="Owner", children=[bar, *direct])
    pids, owners = pids or {}, owners or {}
    wrapped = []

    def wrap(hwnd):
        wrapped.append(hwnd)
        return popups[hwnd]

    roots = _menu_roots(
        window,
        owner=10,
        pid=100,
        handles=list(popups),
        pid_of=lambda hwnd: pids.get(hwnd, 100),
        root_owner=lambda hwnd: owners.get(hwnd, hwnd),
        wrap_window=wrap,
        owned_menu_popup=lambda hwnd: _owned_menu_popup_matches(popups[hwnd], window),
        deadline=time.monotonic() + 8,
    )
    return roots, wrapped


def select(roots):
    return resolve_scoped_selector(
        roots, titles={"Plugin", "Plugins", "플러그인"}, deadline=time.monotonic() + 8
    )


def test_accepted_separated_menu_target_is_reachable():
    target = Window("MenuItem", (3,), title="플러그인")
    popup = Window("Menu", (2,), children=[target])
    roots, _ = collect({20: popup})
    assert popup in roots
    assert select(roots) is target


@pytest.mark.parametrize("prefix", ["Other.Menu", "OwnerLookalike.Menu", "Owner", ""])
def test_same_pid_wrong_prefix_is_not_a_root(prefix):
    popup = Window("Menu", (2,), automation_id=prefix)
    roots, wrapped = collect({20: popup})
    assert popup not in roots
    assert wrapped == []


def test_foreign_pid_is_rejected_even_when_rooted_and_prefix_matches():
    popup = Window("Menu", (2,))
    roots, wrapped = collect({20: popup}, pids={20: 999}, owners={20: 10})
    assert popup not in roots
    assert wrapped == []


@pytest.mark.parametrize("kind", ["ToolTip", "MenuItem", "Window", "Group"])
@pytest.mark.parametrize("rooted", [False, True])
def test_non_menu_never_becomes_popup_root(kind, rooted):
    popup = Window(kind, (2,))
    roots, _ = collect({20: popup}, owners={20: 10} if rooted else {})
    assert popup not in roots


def test_legacy_rooted_menu_does_not_require_uia_prefix():
    target = Window("MenuItem", (3,), title="Plugins")
    popup = Window("Menu", (2,), automation_id="Legacy", children=[target])
    roots, _ = collect({20: popup}, owners={20: 10})
    assert select(roots) is target


def test_duplicate_wrappers_use_runtime_identity_and_preserve_first_order():
    direct = Window("Menu", (2,))
    duplicate = Window("Menu", (2,))
    second = Window("Menu", (3,))
    roots, _ = collect({20: duplicate, 21: second}, direct=[direct])
    assert roots[1:] == [direct, second]


def test_missing_runtime_id_uses_stable_hwnd_not_python_object_identity():
    direct = Window("Menu", None, handle=20)
    duplicate = Window("Menu", None, handle=20)
    roots, _ = collect({20: duplicate}, direct=[direct])
    assert roots[1:] == [direct]


def test_root_without_stable_identity_is_refused():
    with pytest.raises(UIWorkerError, match="UI_MENU_ROOT_IDENTITY_REQUIRED"):
        collect({20: Window("Menu", None)})


def test_limit_applies_after_all_popup_additions_and_deduplication():
    menus = [Window("Menu", (n + 2,)) for n in range(15)]
    roots, _ = collect({20 + n: menu for n, menu in enumerate(menus)}, direct=menus)
    assert len(roots) == 16  # duplicates do not consume the budget twice
    with pytest.raises(UIWorkerError, match="UI_MENU_ROOT_LIMIT"):
        collect({20 + n: menu for n, menu in enumerate(menus + [Window("Menu", (99,))])})


def test_selector_still_refuses_distinct_ambiguous_targets():
    menus = {
        20 + n: Window("Menu", (n + 2,), children=[Window("MenuItem", (n + 10,), title="Plugin")])
        for n in range(2)
    }
    roots, _ = collect(menus)
    with pytest.raises(UIWorkerError, match="UI_TARGET_AMBIGUOUS"):
        select(roots)


@pytest.mark.parametrize("field", ["visible", "enabled"])
def test_selector_still_excludes_unavailable_target(field):
    target = Window("MenuItem", (3,), title="Plugin", **{field: False})
    roots, _ = collect({20: Window("Menu", (2,), children=[target])})
    with pytest.raises(UIWorkerError, match="UI_TARGET_NOT_FOUND"):
        select(roots)
