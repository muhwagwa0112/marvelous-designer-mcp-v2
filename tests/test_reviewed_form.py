"""Reviewed form: exact owned modal, exact controls, UIA value patterns with readback,
no confirm.
"""

from uuid import uuid4

import pytest

from marvd_mcp.ui_worker import (
    UIWorkerClient,
    _validate_worker_payload,
    apply_form_step,
    validate_reviewed_form,
)

DIALOG = {"title": "Export Alembic", "control_type": "Window"}


def form(*steps):
    return {"dialog": DIALOG, "steps": list(steps)}


def step(control_type, operation, value, automation_id="id"):
    return {
        "automation_id": automation_id,
        "control_type": control_type,
        "operation": operation,
        "value": value,
    }


def test_valid_form_covers_path_toggle_radio_and_combo():
    value = validate_reviewed_form(
        form(
            step("Edit", "set_text", "D:/out/cache.abc"),
            step("CheckBox", "set_toggle", 1),
            step("RadioButton", "select", True),
            step("ComboBox", "select", "Entire Region"),
        )
    )
    assert len(value["steps"]) == 4


@pytest.mark.parametrize(
    "bad",
    [
        form(step("Edit", "set_toggle", 1)),  # operation not valid for an Edit
        form(step("Button", "invoke", True)),  # confirm clicks are not form steps
        form(step("CheckBox", "set_toggle", 2)),
        form(step("CheckBox", "set_toggle", True)),  # a bool is not a toggle state
        form(step("RadioButton", "select", False)),
        form(step("Edit", "set_text", "line\nbreak")),
        form(*[step("CheckBox", "set_toggle", 1)] * 17),
        {
            "dialog": {**DIALOG, "control_type": "Pane"},
            "steps": [step("CheckBox", "set_toggle", 1)],
        },
    ],
)
def test_invalid_forms_are_refused(bad):
    with pytest.raises(ValueError):
        validate_reviewed_form(bad)


class Edit:
    def __init__(self, keeps=True):
        self.value, self.keeps = "", keeps

    def get_value(self):
        return self.value

    def set_edit_text(self, value):
        self.value = value if self.keeps else value[:-1]


class Check:
    def __init__(self, state):
        self.state = state

    def get_toggle_state(self):
        return self.state

    def toggle(self):
        self.state = 1 - self.state


def test_apply_reads_every_value_back():
    assert apply_form_step(Edit(), step("Edit", "set_text", "D:/x.abc"))["matched"] is True
    assert (
        apply_form_step(Edit(keeps=False), step("Edit", "set_text", "D:/x.abc"))["matched"] is False
    )
    checked = Check(0)
    assert apply_form_step(checked, step("CheckBox", "set_toggle", 1)) == {
        "before": 0,
        "after": 1,
        "matched": True,
    }
    already = Check(1)
    assert (
        apply_form_step(already, step("CheckBox", "set_toggle", 1))["matched"] is True
        and already.state == 1
    )


def test_client_refuses_a_path_outside_the_approved_roots(tmp_path):
    client = object.__new__(UIWorkerClient)
    sent = []
    client._run = lambda action, request_id, timeout, **kw: (
        sent.append((action, kw)) or {"ok": True}
    )
    inside = str(tmp_path / "exports" / "cache.abc")
    client.invoke_reviewed_form(
        str(uuid4()), form=form(step("Edit", "set_text", inside)), path_roots=(tmp_path,)
    )
    assert sent and sent[0][0] == "reviewed_form"
    with pytest.raises(ValueError, match="UI_FORM_PATH_OUTSIDE_APPROVED_ROOTS"):
        client.invoke_reviewed_form(
            str(uuid4()),
            form=form(step("Edit", "set_text", "C:/Users/Public/x.abc")),
            path_roots=(tmp_path,),
        )
    with pytest.raises(ValueError, match="UI_FORM_PATH_OUTSIDE_APPROVED_ROOTS"):
        client.invoke_reviewed_form(
            str(uuid4()),
            form=form(step("Edit", "set_text", "relative.abc")),
            path_roots=(tmp_path,),
        )


def test_form_envelope_only_travels_with_its_own_action():
    base = {
        "action": "reviewed_dialog",
        "request_id": str(uuid4()),
        "instance": {},
        "owner_hwnd": 1,
        "timeout": 5,
        "bootstrap": None,
        "reviewed_form": form(step("CheckBox", "set_toggle", 1)),
        "reviewed_dialog": DIALOG,
        "reviewed_confirm": {"automation_id": "ok", "control_type": "Button"},
    }
    with pytest.raises(ValueError):
        _validate_worker_payload(base)
