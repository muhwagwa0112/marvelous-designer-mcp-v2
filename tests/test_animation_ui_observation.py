"""Offline UIA wrapper seams: never access a desktop or native SDK."""

import sys
from types import ModuleType, SimpleNamespace

import pytest

from marvd_mcp import advanced_observers as advanced
from marvd_mcp import animation_ui_observation as observer

PREFIX = 'MVSingleApplication.TitleFrame.CLO.Animation Editor'


class Control:
    def __init__(self, suffix, kind, raw):
        self.element_info = SimpleNamespace(
            automation_id=PREFIX + '.ControlPanel.' + suffix, control_type=kind, process_id=123
        )
        self.raw = raw
        self.visible = True
        self.enabled = True

    def is_visible(self):
        return self.visible

    def is_enabled(self):
        return self.enabled

    def get_toggle_state(self):
        return self.raw

    def get_selection(self):
        return [SimpleNamespace(name=self.raw)]

    @property
    def iface_value(self):
        return SimpleNamespace(CurrentValue=self.raw)


@pytest.fixture
def ui_case(monkeypatch):
    module = ModuleType('pywinauto.uia_defines')
    module.NoPatternInterfaceError = type('NoPatternInterfaceError', (Exception,), {})
    monkeypatch.setitem(sys.modules, 'pywinauto.uia_defines', module)
    controls = {'record': Control(observer.RECORD, 'CheckBox', 0)}
    controls.update(
        {
            name: Control(
                suffix,
                kind,
                {'fps': '29.97', 'start_frame': '0', 'end_frame': '100', 'current_frame': '0'}[
                    name
                ],
            )
            for name, (suffix, kind) in observer.FIELDS.items()
        }
    )
    root = Control('', 'Pane', None)
    root.element_info.automation_id = PREFIX
    children = list(controls.values())
    roots = [root]
    root.descendants = lambda control_type: [
        c for c in children if c.element_info.control_type == control_type
    ]
    ui = SimpleNamespace(pid=123, _process_controls=lambda kind: roots)
    monkeypatch.setattr(observer, '_ui', lambda pid: ui)
    identity = {'pid': 123, 'process_created_at': 'exact', 'executable_identity': 'a' * 64}
    session = SimpleNamespace(instance=SimpleNamespace(pid=123, to_dict=lambda: identity))
    monkeypatch.setattr(
        'marvd_mcp.shared.bootstrap.observe_process_identity', lambda pid: identity.copy()
    )
    return SimpleNamespace(
        controls=controls, children=children, roots=roots, session=session, identity=identity
    )


def test_actual_patterns_partial_observation_and_provenance(ui_case):
    s = ui_case
    result = observer.observe_animation_ui(s.session)
    assert result.source is s.session and result.recording_armed is False
    assert (result.fps_numerator, result.fps_denominator) == (2997, 100)
    assert (result.start_frame, result.end_frame, result.current_frame) == (0, 100, 0)
    assert set(result.unresolved) == set(observer.UNRESOLVED)
    assert result.controls['fps']['reader'] == 'UIA.Selection.CurrentSelection.Name'
    assert result.controls['current_frame']['reader'] == 'UIA.Value.CurrentValue'
    from marvd_mcp.adapters.animation import RecordingState

    assert not isinstance(result, RecordingState) and result.snapshot_sha256 is None


@pytest.mark.parametrize('raw', [None, False, True, 2, -1, '1', 1.0])
def test_unknown_toggle_cannot_be_recording_evidence(ui_case, raw):
    ui_case.controls['record'].raw = raw
    with pytest.raises(ValueError, match='TOGGLE_UNOBSERVED'):
        observer.read_record_toggle(123)


@pytest.mark.parametrize(
    'field,raw',
    [
        ('fps', 'NaN'),
        ('fps', '0'),
        ('fps', '24 fps'),
        ('fps', '1e2'),
        ('fps', 24),
        ('fps', '29,97'),
        ('start_frame', '1.5'),
        ('end_frame', '-1'),
        ('current_frame', '101'),
    ],
)
def test_strict_numbers_and_range(ui_case, field, raw):
    ui_case.controls[field].raw = raw
    with pytest.raises(ValueError):
        observer.observe_animation_ui(ui_case.session)


@pytest.mark.parametrize(
    'bad',
    [
        'duplicate',
        'hidden',
        'disabled',
        'pid',
        'missing_panel',
        'two_panels',
        'wrong_panel',
        'selection',
    ],
)
def test_scope_or_ambiguity_refuses(ui_case, bad):
    s = ui_case
    c = s.controls['fps']
    if bad == 'duplicate':
        s.children.append(c)
    elif bad == 'hidden':
        c.visible = False
    elif bad == 'disabled':
        c.enabled = False
    elif bad == 'pid':
        c.element_info.process_id = 456
    elif bad == 'missing_panel':
        s.roots.clear()
    elif bad == 'two_panels':
        s.roots.append(s.roots[0])
    elif bad == 'wrong_panel':
        c.element_info.automation_id = 'foreign.m_pFPSCombo'
    else:
        c.get_selection = lambda: [SimpleNamespace(name='24'), SimpleNamespace(name='30')]
    with pytest.raises(ValueError):
        observer.observe_animation_ui(s.session)


def test_value_pattern_fallback_and_reader_failure(ui_case):
    from pywinauto.uia_defines import NoPatternInterfaceError

    c = ui_case.controls['fps']
    c.get_selection = lambda: (_ for _ in ()).throw(NoPatternInterfaceError())
    assert (
        observer.observe_animation_ui(ui_case.session).controls['fps']['reader']
        == 'UIA.Value.CurrentValue'
    )
    c.get_selection = lambda: (_ for _ in ()).throw(RuntimeError('provider disconnected'))
    with pytest.raises(RuntimeError, match='provider disconnected'):
        observer.observe_animation_ui(ui_case.session)


def test_changing_reads_and_process_reuse_refuse(ui_case, monkeypatch):
    s = ui_case
    values = iter([0, 1])
    s.controls['record'].get_toggle_state = lambda: next(values)
    with pytest.raises(ValueError, match='CHANGED_DURING_READ'):
        observer.read_record_toggle(123)
    monkeypatch.setattr(
        'marvd_mcp.shared.bootstrap.observe_process_identity',
        lambda pid: {**s.identity, 'process_created_at': 'other'},
    )
    with pytest.raises(ValueError, match='PROCESS_CHANGED'):
        observer.observe_animation_ui(s.session)


def test_reviewed_toggle_postcondition_uses_exact_actual_control(ui_case):
    s = ui_case
    contract = SimpleNamespace(
        ui_constants={'target_state': 1},
        route='ui',
        ui_action='control_click',
        selector={
            'automation_id': s.controls['record'].element_info.automation_id,
            'control_type': 'CheckBox',
        },
        postcondition='recording',
    )
    assert advanced.animation_record_preconditions(s.session, contract, {}) == (
        advanced.RECORD_PRECONDITION,
    )
    s.controls['record'].raw = 1
    result = advanced.animation_record_observed(s.session, contract, {}, 'request', {})
    assert result.passed and result.measurements['animation_record_provenance']['raw'] == 1
    contract.selector['automation_id'] = (
        'foreign.Animation Editor.ControlPanel.action_RecordAnimation'
    )
    with pytest.raises(ValueError, match='SELECTOR_OBSERVATION_MISMATCH'):
        advanced.animation_record_observed(s.session, contract, {}, 'request', {})
    contract.route = 'sdk'
    with pytest.raises(ValueError, match='REVIEWED_RECORD_SELECTOR'):
        advanced.animation_record_preconditions(s.session, contract, {})


def test_foreign_snapshot_refused_before_ui_read(ui_case, monkeypatch):
    from marvd_mcp.scene.snapshots import ObservedSnapshot

    s = ui_case
    s.session.document_id = 'owned-document'
    s.session.document_generation = 2
    value = {
        'instance': s.identity,
        'document_id': s.session.document_id,
        'document_observation': {'document_id': s.session.document_id, 'document_generation': 2},
    }
    monkeypatch.setattr(
        observer, '_ui', lambda pid: pytest.fail('invalid snapshot reached UI reader')
    )
    invalid = [
        ObservedSnapshot(value, object()),
        SimpleNamespace(value=value, source=s.session),
        ObservedSnapshot({**value, 'instance': {**s.identity, 'pid': 456}}, s.session),
        ObservedSnapshot({**value, 'document_id': 'foreign-document'}, s.session),
        ObservedSnapshot(
            {
                **value,
                'document_observation': {
                    'document_id': s.session.document_id,
                    'document_generation': 1,
                },
            },
            s.session,
        ),
    ]
    for snapshot in invalid:
        with pytest.raises(ValueError, match='ANIMATION_UI_SNAPSHOT_'):
            observer.observe_animation_ui(s.session, snapshot)


def test_own_observed_snapshot_accepted(ui_case):
    from marvd_mcp.scene.snapshots import collect_snapshot, snapshot_hash

    s = ui_case
    s.session.document_id = 'b936ebd4-cdb2-4534-a1bf-077dcbbd2eb7'
    s.session.document_generation = 2
    snapshot = collect_snapshot(
        document_id=s.session.document_id,
        instance=s.identity,
        runtime_fingerprint='a' * 64,
        read=lambda name: [],
        observed_at='original-observation',
        source=s.session,
    )
    snapshot.value['document_observation'] = {
        'document_id': s.session.document_id,
        'document_generation': 2,
    }
    result = observer.observe_animation_ui(s.session, snapshot)
    assert result.source is s.session and result.snapshot_sha256 == snapshot_hash(snapshot.value)
    assert observer.observe_animation_ui(s.session, None).snapshot_sha256 is None
