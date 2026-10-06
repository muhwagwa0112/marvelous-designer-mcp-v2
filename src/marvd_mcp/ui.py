from __future__ import annotations

import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PIL import Image, ImageChops
from pywinauto import Desktop, keyboard, mouse
from pywinauto.application import Application
from pywinauto.base_wrapper import BaseWrapper

from .atomic import sha256_file
from .config import EVIDENCE_DIR, PLUGIN_TITLE, ensure_state_dirs
from .foreground import activate_process_window, focus_window, process_windows
from .process import select_instance

PLUGIN_MENU_TITLES = {"플러그인", "Plugin", "Plugins"}


@dataclass
class ScreenshotEvidence:
    path: Path
    sha256: str
    width: int
    height: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "type": "screenshot",
            "path": str(self.path),
            "sha256": self.sha256,
            "width": self.width,
            "height": self.height,
        }


class UIAutomation:
    def __init__(self, pid: int | None = None) -> None:
        self.instance = select_instance(pid)
        self.pid = int(self.instance["pid"])
        self.app = Application(backend="uia").connect(process=self.pid, timeout=10)

    def _process_windows(self) -> list[BaseWrapper]:
        """UIA wrappers for this process's top-level windows, located by handle.

        Desktop-wide UIA enumeration stalls on any unresponsive provider; handles
        come from EnumWindows and only this process's provider is queried.
        """
        desktop = Desktop(backend="uia")
        return [desktop.window(handle=hwnd).wrapper_object() for hwnd in process_windows(self.pid)]

    def _main_window(self) -> BaseWrapper:
        # MD answers UIA only after its main window has been activated once.
        hwnd = activate_process_window(self.pid)
        return Desktop(backend="uia").window(handle=hwnd).wrapper_object()

    @staticmethod
    def _safe_text(control: BaseWrapper) -> str:
        try:
            return control.window_text().strip()
        except Exception:
            return ""

    @staticmethod
    def _safe_auto_id(control: BaseWrapper) -> str:
        try:
            return str(control.element_info.automation_id or "")
        except Exception:
            return ""

    @staticmethod
    def _safe_type(control: BaseWrapper) -> str:
        try:
            return str(control.element_info.control_type or "")
        except Exception:
            return ""

    def _process_controls(self, control_type: str | None = None) -> list[BaseWrapper]:
        selected: list[BaseWrapper] = []
        for window in self._process_windows():
            if control_type is None or self._safe_type(window) == control_type:
                selected.append(window)
            try:
                selected.extend(window.descendants(control_type=control_type))
            except Exception:
                continue
        return selected

    def _find(
        self,
        *,
        title: str | None = None,
        auto_id: str | None = None,
        control_type: str | None = None,
        index: int = 0,
    ) -> BaseWrapper:
        matches: list[BaseWrapper] = []
        for control in self._process_controls(control_type):
            if title is not None and self._safe_text(control) != title:
                continue
            if auto_id is not None:
                observed_id = self._safe_auto_id(control)
                if observed_id != auto_id and not observed_id.endswith(f".{auto_id}"):
                    continue
            matches.append(control)
        if index < 0 or index >= len(matches):
            raise LookupError(
                f"UI selector matched {len(matches)} controls: "
                f"title={title!r}, auto_id={auto_id!r}, type={control_type!r}, index={index}"
            )
        return matches[index]

    def _open_menu_path(self, menu_path: list[str]) -> None:
        for title in menu_path:
            control = self._find(title=title, control_type="MenuItem")
            control.click_input()
            time.sleep(0.15)

    def _wait_for_selector(self, selector: dict[str, Any], timeout: float = 10.0) -> BaseWrapper:
        deadline = time.monotonic() + timeout
        while True:
            try:
                return self._find(
                    title=selector.get("title"),
                    auto_id=selector.get("automation_id"),
                    control_type=selector.get("control_type"),
                    index=int(selector.get("index", 0)),
                )
            except LookupError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.1)

    def invoke_dispatcher(
        self,
        request_id: str,
        *,
        before_dispatch: Callable[[], None] | None = None,
        progress: Callable[[str], None] | None = None,
    ) -> None:
        stage = progress or (lambda name: None)
        stage("activate")
        activate_process_window(self.pid)  # before any UIA query (see foreground.py)
        stage("dialog_check")
        blocking = self._blocking_dialog_text()
        if blocking:
            raise LookupError(f"Marvelous Designer has a blocking dialog: {blocking}")
        stage("menu_lookup")
        dispatcher = self._locate_dispatcher()
        if dispatcher is None:
            keyboard.send_keys("{ESC}{ESC}")
            stage("plugin_registry_refresh")
            self._refresh_plugin_registry()
            dispatcher = self._locate_dispatcher()
        if dispatcher is None:
            keyboard.send_keys("{ESC}{ESC}")
            raise LookupError(
                f"{PLUGIN_TITLE!r} is not registered in Marvelous Designer; "
                f"request {request_id} was not run"
            )
        if before_dispatch is not None:
            before_dispatch()
        dispatcher.click_input()

    def _menu_items(self, window: BaseWrapper | None = None) -> list[BaseWrapper]:
        from .ui_worker import _bounded_controls, _menu_bars

        window = window or self._main_window()
        deadline = time.monotonic() + 5.0
        roots = _menu_bars(window, deadline=deadline)
        roots.extend(window.children(control_type="Menu"))
        # Qt publishes popup menus as separate visible windows in the same process.
        roots.extend(item for item in self._process_windows() if self._safe_type(item) == "Menu")
        items = []
        for root in roots:
            items.extend(
                item
                for item in _bounded_controls(root, deadline=deadline)
                if self._safe_type(item) == "MenuItem" and item.is_visible()
            )
        return items

    def _locate_dispatcher(self) -> BaseWrapper | None:
        window = self._main_window()
        focus_window(window)
        top_items = self._menu_items(window)
        top = next(
            (item for item in top_items if self._safe_text(item) in PLUGIN_MENU_TITLES),
            None,
        )
        if top is None:
            raise LookupError("Marvelous Designer Plugin menu was not found")
        top.click_input()
        time.sleep(0.15)

        # Open the nested registered plug-in submenu, if the title is not already visible.
        visible_items = self._menu_items(window)
        dispatcher = next(
            (item for item in visible_items if self._safe_text(item) == PLUGIN_TITLE),
            None,
        )
        if dispatcher is None:
            submenu_items = [
                item
                for item in visible_items
                if self._safe_text(item) in PLUGIN_MENU_TITLES and item != top
            ]
            if not submenu_items:
                keyboard.send_keys("{ESC}")
                return None
            submenu_items[-1].click_input()
            time.sleep(0.15)
            dispatcher = next(
                (
                    item
                    for item in self._menu_items(window)
                    if self._safe_text(item) == PLUGIN_TITLE
                ),
                None,
            )
        return dispatcher

    def _refresh_plugin_registry(self) -> None:
        window = self._main_window()
        focus_window(window)
        top = next(
            (
                item
                for item in self._menu_items(window)
                if self._safe_text(item) in PLUGIN_MENU_TITLES
            ),
            None,
        )
        if top is None:
            raise LookupError("Marvelous Designer Plugin menu was not found for refresh")
        top.click_input()
        time.sleep(0.15)
        manager = next(
            (
                item
                for item in self._menu_items(window)
                if self._safe_auto_id(item).split(".")[-1] == "actionPlug_in_Manager"
                or self._safe_text(item) in {"플러그인 매니저", "Plug-in Manager"}
            ),
            None,
        )
        if manager is None:
            raise LookupError("Marvelous Designer Plug-in Manager menu item was not found")
        manager.click_input()
        time.sleep(0.3)
        from .ui_worker import _bounded_controls

        # Only the manager dialog owns the refresh and confirmation buttons.
        refresh = None
        manager_controls = []
        manager_window = None
        deadline = time.monotonic() + 5.0
        for dialog in self._process_windows():
            if dialog == window or self._safe_type(dialog) != "Window":
                continue
            controls = _bounded_controls(dialog, deadline=deadline)
            refresh = next(
                (
                    item
                    for item in controls
                    if self._safe_type(item) == "Button"
                    and self._safe_auto_id(item).split(".")[-1] == "RefreshPlugin"
                ),
                None,
            )
            if refresh is not None:
                manager_controls = controls
                manager_window = dialog
                break
        if refresh is None:
            raise LookupError("Marvelous Designer Plug-in Manager refresh button was not found")
        refresh.click_input()
        time.sleep(0.3)
        manager_controls = _bounded_controls(manager_window, deadline=time.monotonic() + 5.0)
        confirm = next(
            (
                item
                for item in manager_controls
                if self._safe_type(item) == "Button"
                and self._safe_auto_id(item).split(".")[-1] == "pushButton"
            ),
            None,
        )
        if confirm is None:
            raise LookupError("Marvelous Designer Plug-in Manager close button was not found")
        confirm.click_input()
        time.sleep(0.3)

    def _blocking_dialog_text(self) -> str | None:
        for control in self._process_windows():
            auto_id = self._safe_auto_id(control)
            if "DialogMessageBox" not in auto_id:
                continue
            texts = [
                self._safe_text(item)
                for item in control.descendants(control_type="Text")
                if self._safe_text(item)
            ]
            return " | ".join(texts) or self._safe_text(control) or auto_id
        return None

    def capture(self, label: str) -> ScreenshotEvidence:
        ensure_state_dirs()
        safe_label = "".join(char if char.isalnum() or char in "-_" else "_" for char in label)
        path = EVIDENCE_DIR / f"{safe_label}-{int(time.time() * 1000)}.png"
        image = self._main_window().capture_as_image()
        image.save(path)
        return ScreenshotEvidence(
            path=path,
            sha256=sha256_file(path),
            width=image.width,
            height=image.height,
        )

    def catalog(self, include_menus: bool = False) -> list[dict[str, Any]]:
        controls: list[dict[str, Any]] = []
        seen: set[tuple[str, str, str]] = set()

        def collect() -> None:
            for control in self._process_controls():
                title = self._safe_text(control)
                auto_id = self._safe_auto_id(control)
                control_type = self._safe_type(control)
                if not title and not auto_id:
                    continue
                key = (title, auto_id, control_type)
                if key in seen:
                    continue
                seen.add(key)
                try:
                    rectangle = control.rectangle()
                    rect = {
                        "left": rectangle.left,
                        "top": rectangle.top,
                        "right": rectangle.right,
                        "bottom": rectangle.bottom,
                    }
                except Exception:
                    rect = None
                controls.append(
                    {
                        "title": title,
                        "automation_id": auto_id,
                        "control_type": control_type,
                        "enabled": bool(control.is_enabled()),
                        "visible": bool(control.is_visible()),
                        "rectangle": rect,
                    }
                )

        collect()
        if include_menus:
            window = self._main_window()
            top_items = []
            with suppress(Exception):
                top_items = [
                    item
                    for item in window.descendants(control_type="MenuItem")
                    if self._safe_type(item.parent()) == "MenuBar"
                ]
            for item in top_items:
                try:
                    item.click_input()
                    time.sleep(0.08)
                    collect()
                finally:
                    keyboard.send_keys("{ESC}")
                    time.sleep(0.03)
        return controls

    def invoke(
        self, action: str, selector: dict[str, Any], arguments: dict[str, Any]
    ) -> dict[str, Any]:
        window = self._main_window()
        focus_window(window)
        before = self.capture(f"ui-{action}-before")
        if action == "snapshot":
            return {"before": before.as_dict(), "after": before.as_dict(), "pixel_changed": False}
        dialog_before: ScreenshotEvidence | None = None
        dialog_confirmed = False
        if action == "hotkey":
            keys = str(arguments.get("keys", ""))
            if not keys:
                raise ValueError("hotkey requires arguments.keys")
            keyboard.send_keys(keys)
        elif action in {"click", "toggle", "set_value"}:
            menu_path = selector.get("menu_path", [])
            if menu_path:
                self._open_menu_path([str(item) for item in menu_path])
            control = self._find(
                title=selector.get("title"),
                auto_id=selector.get("automation_id"),
                control_type=selector.get("control_type"),
                index=int(selector.get("index", 0)),
            )
            if action == "set_value":
                value = str(arguments.get("value", ""))
                if self._safe_type(control) == "ComboBox":
                    option = arguments.get("option_index", value)
                    try:
                        control.select(int(option) if isinstance(option, int) else str(option))
                    except Exception:
                        control.click_input()
                        if isinstance(option, int):
                            keyboard.send_keys("{HOME}")
                            if option > 0:
                                keyboard.send_keys("{DOWN}" * option)
                        else:
                            keyboard.send_keys(str(option), with_spaces=True)
                        keyboard.send_keys("{ENTER}")
                else:
                    try:
                        control.set_edit_text(value)
                    except Exception:
                        control.click_input()
                        keyboard.send_keys("^a")
                        keyboard.send_keys(value, with_spaces=True)
            else:
                if bool(arguments.get("semantic_invoke", False)):
                    try:
                        control.invoke()
                    except (AttributeError, NotImplementedError):
                        control.click_input()
                else:
                    control.click_input()
            dialog_selector = selector.get("dialog_confirm")
            if dialog_selector:
                confirm = self._wait_for_selector(
                    dialog_selector,
                    timeout=float(arguments.get("dialog_timeout", 10.0)),
                )
                dialog_before = self.capture(f"ui-{action}-dialog")
                confirm.click_input()
                dialog_confirmed = True
        elif action in {"pointer_click", "pointer_drag"}:
            rectangle = window.rectangle()
            x = rectangle.left + int(float(arguments["x"]) * rectangle.width())
            y = rectangle.top + int(float(arguments["y"]) * rectangle.height())
            if action == "pointer_click":
                mouse.click(coords=(x, y), button=str(arguments.get("button", "left")))
            else:
                end_x = rectangle.left + int(float(arguments["to_x"]) * rectangle.width())
                end_y = rectangle.top + int(float(arguments["to_y"]) * rectangle.height())
                mouse.move(coords=(x, y))
                mouse.press(button=str(arguments.get("button", "left")), coords=(x, y))
                mouse.move(coords=(end_x, end_y), duration=float(arguments.get("duration", 0.25)))
                mouse.release(button=str(arguments.get("button", "left")), coords=(end_x, end_y))
        else:
            raise ValueError(f"Unsupported UI action: {action}")
        time.sleep(float(arguments.get("settle_seconds", 0.2)))
        after = self.capture(f"ui-{action}-after")
        with Image.open(before.path) as before_image, Image.open(after.path) as after_image:
            pixel_changed = ImageChops.difference(before_image, after_image).getbbox() is not None
        result = {
            "before": before.as_dict(),
            "after": after.as_dict(),
            "pixel_changed": pixel_changed,
            "dialog_confirmed": dialog_confirmed,
        }
        if dialog_before is not None:
            result["dialog_before"] = dialog_before.as_dict()
        return result
