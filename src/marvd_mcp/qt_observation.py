"""Trusted read-only Qt snapshots, registered only by the MD plugin bootstrap.

Only fixed getters are exported. There is no method name, Python expression,
property name, pointer, signal, event or mutation dispatch supplied by a request.
"""

from __future__ import annotations

import hashlib
import os
import re
from datetime import UTC, datetime
from fractions import Fraction
from types import ModuleType

from .qt_dependencies import QT_VERSION, load_qt_binding

MODULE_NAME = 'qt_observation'
MAX_OBJECTS = 50_000
MAX_TEXT_LENGTH = 4096
ANIMATION_FIELDS = {
    'fps': 'm_pFPSCombo',
    'start_frame': 'm_StartTimeBox',
    'end_frame': 'm_EndTimeBox',
    'current_frame': 'm_CurrentTimeBox',
}
RECORD_ACTION = 'action_RecordAnimation'
OBSERVATION_SIGNATURES = {
    'GetQtSnapshot': 'GetQtSnapshot(offset: int = 0, limit: int = 512, query: str = "") -> dict',
    'GetAnimationState': 'GetAnimationState() -> dict',
    'GetActionState': 'GetActionState(object_name: str) -> dict',
    'GetObjectMeta': 'GetObjectMeta(object_name: str) -> dict',
}


class QtObservationError(RuntimeError):
    def __init__(self, reason_code):
        self.reason_code = reason_code
        super().__init__(reason_code)


def _text(value):
    if type(value) is not str or len(value) > MAX_TEXT_LENGTH:
        raise QtObservationError('QT_OBJECT_TEXT_INVALID_OR_TOO_LARGE')
    return value


def _number(raw, *, fps=False, fractional=False):
    if type(raw) is not str or not re.fullmatch(r'[0-9]+(?:\.[0-9]+)?', raw.strip()):
        raise QtObservationError('QT_ANIMATION_NUMBER_INVALID')
    value = Fraction(raw.strip())
    if fps:
        valid = 0 < value <= 1000
    else:
        valid = 0 <= value <= 10_000_000 and (fractional or value.denominator == 1)
    if not valid:
        raise QtObservationError('QT_ANIMATION_NUMBER_OUT_OF_RANGE')
    return value


class QtObservation:
    """Code-owned observer; never construct from caller JSON or an external Qt app."""

    def __init__(self, binding):
        self._binding = binding
        self._pid = os.getpid()
        self._application()  # Require the existing host QApplication; never construct one.

    def _application(self):
        import threading

        if os.getpid() != self._pid:
            raise QtObservationError('QT_OBSERVATION_PROCESS_CHANGED')
        if threading.current_thread() is not threading.main_thread():
            raise QtObservationError('QT_OBSERVATION_MAIN_THREAD_REQUIRED')
        binding = self._binding
        app = binding.qt_widgets.QApplication.instance()
        if not isinstance(app, binding.qt_widgets.QApplication) or not binding.shiboken.isValid(
            app
        ):
            raise QtObservationError('QT_HOST_QAPPLICATION_REQUIRED')
        if binding.qt_core.QThread.currentThread() != app.thread():
            raise QtObservationError('QT_OBSERVATION_GUI_THREAD_REQUIRED')
        return app

    def _id(self, obj):
        if not self._binding.shiboken.isValid(obj):
            raise QtObservationError('QT_OBJECT_DESTROYED_DURING_READ')
        pointers = self._binding.shiboken.getCppPointer(obj)
        if not pointers or not pointers[0]:
            raise QtObservationError('QT_OBJECT_ID_UNAVAILABLE')
        # Output-only identity for this process lifetime. Never accepted as an input.
        return 'qobject-' + format(pointers[0], 'x')

    def _objects(self):
        app = self._application()
        widgets = list(self._binding.qt_widgets.QApplication.allWidgets())
        if len(widgets) > MAX_OBJECTS:
            raise QtObservationError('QT_OBJECT_INVENTORY_TOO_LARGE')
        pending = [app] + widgets
        objects = {}
        while pending:
            obj = pending.pop()
            key = self._id(obj)
            if key in objects:
                continue
            if obj.thread() != app.thread():
                raise QtObservationError('QT_OBJECT_THREAD_MISMATCH')
            objects[key] = obj
            if len(objects) > MAX_OBJECTS:
                raise QtObservationError('QT_OBJECT_INVENTORY_TOO_LARGE')
            children = list(obj.children())
            if isinstance(obj, self._binding.qt_widgets.QWidget):
                # Actions can be associated with a widget without having it as parent.
                children.extend(obj.actions())
            pending.extend(children)
        return app, objects

    def _object_state(self, obj):
        key = self._id(obj)
        parent = obj.parent()
        row = {
            'object_id': key,
            'object_name': _text(obj.objectName()),
            'class_name': _text(obj.metaObject().className()),
            'parent_object_id': self._id(parent) if parent is not None else None,
            'parent_object_name': _text(parent.objectName()) if parent is not None else None,
        }
        if isinstance(obj, self._binding.qt_widgets.QWidget):
            row['widget'] = {'visible': bool(obj.isVisible()), 'enabled': bool(obj.isEnabled())}
        if isinstance(obj, self._binding.qt_gui.QAction):
            row['action'] = {
                'checkable': bool(obj.isCheckable()),
                'checked': bool(obj.isChecked()),
                'enabled': bool(obj.isEnabled()),
                'visible': bool(obj.isVisible()),
                'text': _text(obj.text()),
            }
        return row

    def _named(self, objects, name, qt_type, *, required):
        named = [obj for obj in objects.values() if obj.objectName() == name]
        matches = [obj for obj in named if isinstance(obj, qt_type)]
        if len(matches) > 1:
            raise QtObservationError('QT_OBJECT_NAME_AMBIGUOUS:' + name)
        if not matches:
            if named:
                raise QtObservationError('QT_OBJECT_TYPE_MISMATCH:' + name)
            if required:
                raise QtObservationError('QT_OBJECT_NAME_MISSING:' + name)
            return None
        return matches[0]

    def _animation(self, objects, *, required):
        widgets = self._binding.qt_widgets
        controls = {}
        missing = []
        for field, name in ANIMATION_FIELDS.items():
            qt_type = widgets.QComboBox if field == 'fps' else widgets.QAbstractSpinBox
            obj = self._named(objects, name, qt_type, required=required)
            if obj is None:
                missing.append(name)
                continue
            row = self._object_state(obj)
            if field == 'fps':
                raw = _text(obj.currentText())
                row['reader'] = 'QComboBox.currentText'
                row['current_index'] = obj.currentIndex()
                if row['current_index'] < 0:
                    raise QtObservationError('QT_ANIMATION_FPS_SELECTION_MISSING')
            elif isinstance(obj, widgets.QSpinBox):
                raw = str(obj.value())
                row['reader'] = 'QSpinBox.value'
            elif isinstance(obj, widgets.QDoubleSpinBox):
                raw = str(obj.value())
                row['reader'] = 'QDoubleSpinBox.value'
            else:
                raw = _text(obj.text())
                row['reader'] = 'QAbstractSpinBox.text'
            row['raw'] = raw
            controls[field] = row
        record = self._named(
            objects, RECORD_ACTION, self._binding.qt_gui.QAction, required=required
        )
        if record is None:
            missing.append(RECORD_ACTION)
        else:
            controls['record'] = self._object_state(record)
            if not controls['record']['action']['checkable']:
                raise QtObservationError('QT_ANIMATION_RECORD_ACTION_NOT_CHECKABLE')
        if missing:
            return {'available': False, 'missing_object_names': missing, 'controls': controls}
        fps = _number(controls['fps']['raw'], fps=True)
        frames = {}
        for name in ('start_frame', 'end_frame', 'current_frame'):
            # The native QDoubleSpinBox can retain a subframe after recording.
            # Preserve it; neither truncate nor round it into a completed frame.
            value = _number(controls[name]['raw'], fractional=name == 'current_frame')
            frames[name] = int(value) if value.denominator == 1 else float(value)
        if not frames['start_frame'] <= frames['current_frame'] <= frames['end_frame']:
            raise QtObservationError('QT_ANIMATION_FRAME_RANGE_INVALID')
        return {
            'available': True,
            'recording_armed': controls['record']['action']['checked'],
            'fps_numerator': fps.numerator,
            'fps_denominator': fps.denominator,
            **frames,
            'controls': controls,
            'scope': 'Qt controls and recording armed action only; no motion or cache identity',
        }

    def _snapshot_value(self, offset=0, limit=512, query=''):
        app, objects = self._objects()
        ordered = sorted(objects.items(), key=lambda pair: (pair[1].objectName(), pair[0]))
        inventory = hashlib.sha256()
        for key, obj in ordered:
            inventory.update((key + '\0' + obj.objectName() + '\0').encode('utf-8'))
        matching = [
            pair
            for pair in ordered
            if not query
            or query.casefold()
            in (pair[1].objectName() + ' ' + pair[1].metaObject().className()).casefold()
        ]
        rows = [self._object_state(obj) for _, obj in matching[offset : offset + limit]]
        return {
            'schema_version': 1,
            'pid': self._pid,
            'qt_version': QT_VERSION,
            'application_object_id': self._id(app),
            'source': 'in_process_qt_read_only',
            'object_identity_scope': 'live QObject addresses in this process; not durable handles',
            'objects': rows,
            'object_count': len(ordered),
            'matching_object_count': len(matching),
            'query': query,
            'inventory_identity_sha256': inventory.hexdigest(),
            'offset': offset,
            'limit': limit,
            'next_offset': offset + limit if offset + limit < len(matching) else None,
            'animation': self._animation(objects, required=False),
        }

    def GetQtSnapshot(self, offset=0, limit=512, query=''):
        """GetQtSnapshot(offset: int = 0, limit: int = 512, query: str = "") -> dict"""
        if (
            type(offset) is not int
            or offset < 0
            or type(limit) is not int
            or not 1 <= limit <= 1024
        ):
            raise QtObservationError('QT_SNAPSHOT_PAGE_INVALID')
        if type(query) is not str or len(query) > 128:
            raise QtObservationError('QT_SNAPSHOT_QUERY_INVALID')
        first = self._snapshot_value(offset, limit, query)
        second = self._snapshot_value(offset, limit, query)
        if first != second:
            raise QtObservationError('QT_SNAPSHOT_CHANGED_DURING_READ')
        second['observed_at'] = datetime.now(UTC).isoformat()
        return second

    def GetAnimationState(self):
        """GetAnimationState() -> dict"""
        _, objects = self._objects()
        first = self._animation(objects, required=True)
        _, objects = self._objects()
        second = self._animation(objects, required=True)
        if first != second:
            raise QtObservationError('QT_ANIMATION_CHANGED_DURING_READ')
        return {
            **second,
            'pid': self._pid,
            'source': 'in_process_qt_read_only',
            'observed_at': datetime.now(UTC).isoformat(),
        }

    def GetActionState(self, object_name):
        """GetActionState(object_name: str) -> dict"""
        if type(object_name) is not str or not object_name or len(object_name) > MAX_TEXT_LENGTH:
            raise QtObservationError('QT_ACTION_OBJECT_NAME_REQUIRED')

        def read():
            _, objects = self._objects()
            action = self._named(objects, object_name, self._binding.qt_gui.QAction, required=True)
            return self._object_state(action)

        first = read()
        second = read()
        if first != second:
            raise QtObservationError('QT_ACTION_CHANGED_DURING_READ')
        return {
            **second,
            'pid': self._pid,
            'source': 'in_process_qt_read_only',
            'observed_at': datetime.now(UTC).isoformat(),
        }

    def GetObjectMeta(self, object_name):
        """GetObjectMeta(object_name: str) -> dict"""
        if type(object_name) is not str or not object_name or len(object_name) > 128:
            raise QtObservationError('QT_OBJECT_NAME_INVALID')
        _, objects = self._objects()
        matches = [obj for obj in objects.values() if obj.objectName() == object_name]
        if len(matches) != 1:
            raise QtObservationError('QT_OBJECT_NAME_MISSING_OR_AMBIGUOUS')
        obj = matches[0]
        meta = obj.metaObject()
        if meta.methodCount() > 2048 or meta.propertyCount() > 1024:
            raise QtObservationError('QT_META_INVENTORY_LIMIT')
        return {
            **self._object_state(obj),
            'pid': self._pid,
            'source': 'in_process_qt_metadata_read_only',
            'methods': [
                {
                    'signature': bytes(meta.method(i).methodSignature()).decode('utf-8'),
                    'return_type': meta.method(i).typeName(),
                    'kind': meta.method(i).methodType().name,
                }
                for i in range(meta.methodCount())
            ],
            'properties': [
                {
                    'name': meta.property(i).name(),
                    'type': meta.property(i).typeName(),
                    'readable': meta.property(i).isReadable(),
                    'writable': meta.property(i).isWritable(),
                }
                for i in range(meta.propertyCount())
            ],
            'observed_at': datetime.now(UTC).isoformat(),
        }


def create_qt_observation_module(dependency_root, *, host_executable=None):
    """Return the trusted module with three fixed getter functions, for plugin wiring."""
    observer = QtObservation(load_qt_binding(dependency_root, host_executable=host_executable))
    module = ModuleType(MODULE_NAME, 'Trusted MD in-process Qt read-only getters')
    module.__all__ = list(OBSERVATION_SIGNATURES)
    module.GetQtSnapshot = observer.GetQtSnapshot
    module.GetAnimationState = observer.GetAnimationState
    module.GetActionState = observer.GetActionState
    module.GetObjectMeta = observer.GetObjectMeta
    module._observer = observer
    return module


def register_qt_observation(dependency_root, *, host_executable=None):
    """Register only from trusted plugin bootstrap, before its fixed workflow dispatch."""
    import sys

    if MODULE_NAME in sys.modules:
        raise QtObservationError('QT_OBSERVATION_ALREADY_REGISTERED')
    module = create_qt_observation_module(dependency_root, host_executable=host_executable)
    sys.modules[MODULE_NAME] = module
    return module


def qt_snapshot_workflow(module):
    """Code-owned snapshot workflow; no payload-driven Python or Qt method resolution."""
    if not isinstance(module, ModuleType) or not isinstance(
        getattr(module, '_observer', None), QtObservation
    ):
        raise QtObservationError('QT_TRUSTED_OBSERVATION_MODULE_REQUIRED')
    return module._observer.GetQtSnapshot()
