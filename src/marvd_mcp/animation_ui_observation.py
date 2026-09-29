"""Read-only Animation Editor acquisition. UI arming is not motion/cache identity."""

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from fractions import Fraction
from uuid import uuid4

PANEL = 'Animation Editor'
RECORD = 'action_RecordAnimation'
FIELDS = {
    'fps': ('m_pFPSCombo', 'ComboBox'),
    'start_frame': ('m_StartTimeBox', 'Spinner'),
    'end_frame': ('m_EndTimeBox', 'Spinner'),
    'current_frame': ('m_CurrentTimeBox', 'Spinner'),
}
UNRESOLVED = (
    'sample_every_frames',
    'motion_sha256',
    'rest_pose_sha256',
    'native_owned_import_link',
    'recorded_cache_and_continuity',
)


def _require(value, reason):
    if not value:
        raise ValueError(reason)


def _number(raw, *, fps=False):
    # No units, locale commas, exponent/sentinel/NaN, bools or float coercion.
    _require(
        type(raw) is str and re.fullmatch(r'[0-9]+(?:\.[0-9]+)?', raw.strip()),
        'ANIMATION_UI_NUMBER_INVALID',
    )
    value = Fraction(raw.strip())
    _require(
        0 < value <= 1000 if fps else 0 <= value <= 10_000_000 and value.denominator == 1,
        'ANIMATION_UI_NUMBER_OUT_OF_RANGE',
    )
    return value


def _select(ui, suffix, kind):
    # Catalog deduplicates identities; use actual wrappers to detect ambiguity instead.
    roots = [
        c
        for c in ui._process_controls('Pane')
        if c.element_info.automation_id.split('.')[-1] == PANEL and c.is_visible()
    ]
    _require(len(roots) == 1, 'ANIMATION_UI_PANEL_MISSING_OR_AMBIGUOUS')
    root = roots[0]
    prefix = root.element_info.automation_id + '.'
    matches = [
        c
        for c in root.descendants(control_type=kind)
        if c.element_info.automation_id.startswith(prefix)
        and c.element_info.automation_id.split('.')[-1] == suffix
    ]
    _require(len(matches) == 1, 'ANIMATION_UI_CONTROL_MISSING_OR_AMBIGUOUS:' + suffix)
    c = matches[0]
    _require(
        root.element_info.process_id == ui.pid == c.element_info.process_id
        and c.is_visible()
        and c.is_enabled(),
        'ANIMATION_UI_CONTROL_SCOPE_INVALID',
    )
    return c


def _read(ui, suffix, kind):
    c = _select(ui, suffix, kind)
    if kind == 'CheckBox':
        raw = c.get_toggle_state()
        _require(type(raw) is int and raw in (0, 1), 'ANIMATION_UI_TOGGLE_UNOBSERVED')
        reader = 'UIA.Toggle.CurrentToggleState'
    elif kind == 'ComboBox':
        # Unlike selected_text(), do not silently choose the first of multiple selections.
        from pywinauto.uia_defines import NoPatternInterfaceError

        try:
            selected = c.get_selection()
        except NoPatternInterfaceError:
            raw = c.iface_value.CurrentValue
            reader = 'UIA.Value.CurrentValue'
        else:
            _require(len(selected) == 1, 'ANIMATION_UI_FPS_SELECTION_AMBIGUOUS')
            raw = selected[0].name
            reader = 'UIA.Selection.CurrentSelection.Name'
    else:
        raw = c.iface_value.CurrentValue
        reader = 'UIA.Value.CurrentValue'
    return {
        'automation_id': c.element_info.automation_id,
        'control_type': kind,
        'pid': ui.pid,
        'reader': reader,
        'raw': raw,
    }


def _ui(pid):
    from .ui import UIAutomation

    _require(type(pid) is int and pid > 0, 'ANIMATION_UI_PID_REQUIRED')
    return UIAutomation(pid)


def read_record_toggle(pid):
    ui = _ui(pid)
    first = _read(ui, RECORD, 'CheckBox')
    second = _read(ui, RECORD, 'CheckBox')
    _require(first == second, 'ANIMATION_UI_CHANGED_DURING_READ')
    return {
        'present': True,
        'toggle_state': second['raw'],
        'toggle_scope': second['reader'],
        'provenance': second,
        'observed_at': datetime.now(UTC).isoformat(),
        'scope': 'UI recording armed toggle only; not active motion or recorded cache',
    }


@dataclass(frozen=True)
class AnimationUIObservation:
    source: object
    evidence_id: str
    instance: dict
    snapshot_sha256: str | None
    observed_at: str
    recording_armed: bool
    fps_numerator: int
    fps_denominator: int
    start_frame: int
    end_frame: int
    current_frame: int
    controls: dict
    unresolved: tuple = UNRESOLVED
    scope: str = 'host UIA acquisition; not a complete RecordingState or native receipt'


def observe_animation_ui(session, snapshot=None):
    """Production acquisition component. Never creates RecordingState from configuration."""
    from .scene.snapshots import ObservedSnapshot, snapshot_hash
    from .shared.bootstrap import observe_process_identity

    expected = session.instance.to_dict()

    def snapshot_scope():
        if snapshot is None:
            return
        _require(
            isinstance(snapshot, ObservedSnapshot) and snapshot.source is session,
            'ANIMATION_UI_SNAPSHOT_SOURCE_MISMATCH',
        )
        value = snapshot.value
        _require(
            value.get('instance') == expected and value.get('document_id') == session.document_id,
            'ANIMATION_UI_SNAPSHOT_SCOPE_MISMATCH',
        )
        if 'document_observation' in value:
            document = value['document_observation']
            _require(
                isinstance(document, dict)
                and document.get('document_id') == session.document_id
                and type(document.get('document_generation')) is int
                and document['document_generation'] == session.document_generation,
                'ANIMATION_UI_SNAPSHOT_DOCUMENT_MISMATCH',
            )

    def identity():
        snapshot_scope()
        actual = observe_process_identity(session.instance.pid)
        _require(
            all(
                actual[k] == expected[k]
                for k in ('pid', 'process_created_at', 'executable_identity')
            ),
            'ANIMATION_UI_PROCESS_CHANGED',
        )

    identity()
    ui = _ui(session.instance.pid)

    def read():
        return {
            'record': _read(ui, RECORD, 'CheckBox'),
            **{name: _read(ui, suffix, kind) for name, (suffix, kind) in FIELDS.items()},
        }

    first = read()
    second = read()
    _require(first == second, 'ANIMATION_UI_CHANGED_DURING_READ')
    identity()
    fps = _number(second['fps']['raw'], fps=True)
    frames = {
        k: int(_number(second[k]['raw'])) for k in ('start_frame', 'end_frame', 'current_frame')
    }
    _require(
        frames['start_frame'] <= frames['current_frame'] <= frames['end_frame'],
        'ANIMATION_UI_FRAME_RANGE_INVALID',
    )
    return AnimationUIObservation(
        session,
        str(uuid4()),
        expected,
        snapshot_hash(snapshot.value) if snapshot is not None else None,
        datetime.now(UTC).isoformat(),
        second['record']['raw'] == 1,
        fps.numerator,
        fps.denominator,
        **frames,
        controls=second,
    )
