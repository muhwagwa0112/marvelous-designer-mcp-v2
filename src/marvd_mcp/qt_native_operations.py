"""Fixed MD Qt operations on the host GUI thread, without desktop input.

Dialog selectors are installation-owned captures. Requests cannot name a Qt
method, signal, property, action or arbitrary control. An unfamiliar dialog is
closed without applying it and its bounded control inventory is returned.
"""

from __future__ import annotations

import importlib
import json
import time
from copy import deepcopy

from .qt_observation import QtObservationError
from .shared.codec import digest

RETOPOLOGY_ACTION = 'actionAuto_Retopology'
# Installer binding metadata, never a request selector. Absence keeps the older
# topology-lines-only route; a present value must be this exact per-pattern action.
RETOPOLOGY_FINALIZE_ACTION = 'actionTopologyReplacePattern'
RETOPOLOGY_FINALIZE_ALL_ACTION = 'actionTopologyReplacePatternAll'
WHOLE_DOCUMENT_MAPPING_SOURCE = 'unique_unchanged_native_name_and_fabric_complete_catalog'
RETOPOLOGY_DIALOG = {
    'object_name': 'DialogInputPolygonCountForRetopology',
    'class_name': 'MVDialog',
}

_BIND_POSE_NOTICE = 'The bind pose data is missing. It will be generated automatically.'


def prepare_fbx_import_call(module, native_call, request_id):
    """Acknowledge one known informational notice during this exact import.

    No desktop input, general dialog confirmation, retry or caller selectors.
    Unknown messages remain untouched and cannot be turned into successful imports.
    """
    observer = module._observer
    app = observer._application()
    qt = observer._binding
    if app.activeModalWidget() is not None:
        raise QtObservationError('FBX_IMPORT_EXISTING_MODAL')

    def invoke():
        prior = {observer._id(w) for w in app.topLevelWidgets() if w.isVisible()}
        report = {
            'request_id': request_id,
            'acknowledged': [],
            'scope': 'known_information_notice_only',
        }
        observer.last_import_notice = report
        timer = qt.qt_core.QTimer(app)
        timer.setInterval(100)

        def inspect_notice():
            if report['acknowledged']:
                return
            try:
                for dialog in app.topLevelWidgets():
                    if not dialog.isVisible() or observer._id(dialog) in prior:
                        continue
                    try:
                        rows = _controls(observer, dialog)
                    except QtObservationError:
                        # A newly opened render/progress window is not the small
                        # information box. Do not let its inventory mask the box.
                        continue
                    messages = [
                        ' '.join(row.get('message', row.get('label', '')).split()) for row in rows
                    ]
                    if _BIND_POSE_NOTICE not in messages:
                        continue
                    buttons = [
                        w
                        for w in dialog.findChildren(qt.qt_widgets.QAbstractButton)
                        if w.isVisible() and w.isEnabled() and w.text().replace('&', '').strip()
                    ]
                    accepts = [
                        w for w in buttons if w.text().replace('&', '').strip() in {'OK', '확인'}
                    ]
                    if len(accepts) != 1 or any(
                        w not in accepts and w.text().strip() not in {'x', 'X', '×'}
                        for w in buttons
                    ):
                        report['refused'] = 'FBX_IMPORT_NOTICE_BUTTONS_UNEXPECTED'
                        timer.stop()
                        return
                    report['acknowledged'].append(
                        {'dialog': _selector(dialog), 'message': _BIND_POSE_NOTICE}
                    )
                    accepts[0].click()
                    return
            except (RuntimeError, QtObservationError) as error:
                report['observation_error'] = str(error)
                timer.stop()

        timer.timeout.connect(inspect_notice)
        timer.start()
        try:
            return native_call()
        finally:
            timer.stop()
            timer.deleteLater()

    return invoke


def _controls(observer, dialog):
    binding = observer._binding
    widgets = binding.qt_widgets
    rows = []
    for obj in [dialog, *dialog.findChildren(binding.qt_core.QObject)]:
        if not isinstance(obj, widgets.QWidget):
            continue
        row = observer._object_state(obj)
        if isinstance(obj, widgets.QAbstractButton):
            row['button'] = {
                'text': obj.text(),
                'checkable': obj.isCheckable(),
                'checked': obj.isChecked(),
            }
        if isinstance(obj, (widgets.QSpinBox, widgets.QDoubleSpinBox)):
            row['number'] = {
                'value': obj.value(),
                'minimum': obj.minimum(),
                'maximum': obj.maximum(),
            }
        if isinstance(obj, widgets.QLabel):
            row['label'] = obj.text()[:512]
        if isinstance(obj, widgets.QTextBrowser):
            # MD warnings put their message in an unnamed rich-text browser,
            # not a QLabel. Keep the actual message when refusing a dialog.
            row['message'] = obj.toPlainText()[:4096]
        rows.append(row)
        if len(rows) > 128:
            raise QtObservationError('QT_RETOPOLOGY_DIALOG_INVENTORY_LIMIT')
    return rows


def _selector(obj):
    return {'object_name': obj.objectName(), 'class_name': obj.metaObject().className()}


def retopology_indices(kwargs):
    keys = set(kwargs) & {'pattern_index', 'pattern_indices'}
    if len(keys) != 1:
        raise ValueError('QT_RETOPOLOGY_TARGET_SELECTOR_REQUIRED')
    values = [kwargs['pattern_index']] if 'pattern_index' in keys else kwargs['pattern_indices']
    if (
        type(values) is not list
        or not 1 <= len(values) <= 16384
        or any(type(value) is not int or not 0 <= value < 16384 for value in values)
        or len(set(values)) != len(values)
    ):
        raise ValueError('QT_RETOPOLOGY_TARGETS_INVALID')
    return values


def _select_pattern_set(pattern, target_indices, count):
    """Replace a nonempty set using keepPreviousSelection, never a selected flag."""
    if (
        type(target_indices) is not list
        or len(set(target_indices)) != len(target_indices)
        or any(type(index) is not int or not 0 <= index < count for index in target_indices)
    ):
        raise ValueError('QT_RETOPOLOGY_TARGETS_INVALID')

    def observe():
        if pattern.GetPatternCount() != count:
            raise ValueError('QT_RETOPOLOGY_TARGET_STALE')
        selected = [pattern.GetSelectedPatternViaIndex(index) for index in range(count)]
        if any(type(value) is not bool for value in selected):
            raise ValueError('QT_RETOPOLOGY_SELECTION_UNOBSERVED')
        if pattern.GetPatternCount() != count:
            raise ValueError('QT_RETOPOLOGY_TARGET_STALE')
        return selected

    expected = [index in target_indices for index in range(count)]
    current = observe()
    if current == expected:
        return current  # Preserve the already-correct topology-tool context after Apply.
    if not target_indices:
        # No observed, installation-owned clear-selection action exists yet.
        # SelectPatternViaIndex(index, False) selects index and is NOT a clear action.
        raise ValueError('QT_RETOPOLOGY_CLEAR_SELECTION_ACTION_REQUIRED')
    for offset, index in enumerate(target_indices):
        pattern.SelectPatternViaIndex(index, offset != 0)
    current = observe()
    if current != expected:
        raise ValueError('QT_RETOPOLOGY_SELECTION_READBACK_FAILED')
    return current


def _pattern_catalog(pattern, fabric):
    """Fresh native identities and metadata, including strict selection bools."""
    count = pattern.GetPatternCount()
    if type(count) is not int or not 0 <= count <= 16384:
        raise ValueError('QT_RETOPOLOGY_PATTERN_COUNT_UNOBSERVED')
    rows = []
    for index in range(count):
        name = pattern.GetPatternPieceName(index)
        assigned = fabric.GetFabricIndexForPattern(index)
        information = pattern.GetPatternInformation(index)
        if type(information) is str:
            try:
                information = json.loads(information)
            except ValueError as error:
                raise ValueError('QT_RETOPOLOGY_PATTERN_INFORMATION_UNOBSERVED') from error
        selected = pattern.GetSelectedPatternViaIndex(index)
        if (
            type(name) is not str
            or not name.strip()
            or type(assigned) is not int
            or not 0 <= assigned < 16384
            or type(information) is not dict
            or type(selected) is not bool
        ):
            raise ValueError('QT_RETOPOLOGY_PATTERN_METADATA_UNOBSERVED')
        _uuid({'information': information})
        rows.append(
            {
                'index': index,
                'name': name,
                'fabric_index': assigned,
                'information': deepcopy(information),
                'information_sha256': digest(information),
                'selected': selected,
            }
        )
    if pattern.GetPatternCount() != count or len({_uuid(row) for row in rows}) != count:
        raise ValueError('QT_RETOPOLOGY_PATTERN_CATALOG_CHANGED_OR_AMBIGUOUS')
    return rows


def _uuid(row):
    # MD also emits short opaque identifiers (e.g. after garment serialization).
    # Preserve their exact bytes; this is a current-document identity comparison,
    # not a claim that the native field follows RFC UUID syntax.
    native_uuid = row['information'].get('uuid')
    if (
        type(native_uuid) is not str
        or not 1 <= len(native_uuid) <= 256
        or native_uuid.strip() != native_uuid
        or any(ord(char) < 32 for char in native_uuid)
        or native_uuid in ('0', '00000000-0000-0000-0000-000000000000')
    ):
        raise ValueError('QT_RETOPOLOGY_PATTERN_UUID_UNOBSERVED')
    return native_uuid


def _metadata(row):
    # Selection and enumeration index can change; native information is retained
    # verbatim. No native fields are dropped to manufacture preservation.
    return {key: row[key] for key in ('name', 'fabric_index', 'information')}


def _catalog_metadata(rows):
    return [(row['index'], _metadata(row)) for row in rows]


def _conversion_mapping(before, after, target):
    """Identify the sole residual row only after every other UUID is accounted for."""
    by_uuid = {_uuid(row): row for row in after}
    untouched = []
    used = set()
    stable = len(before) == len(after)
    for row in before:
        if _uuid(row) == _uuid(target):
            continue
        current = by_uuid.get(_uuid(row))
        unchanged = (
            current is not None
            and _metadata(row) == _metadata(current)
            and current['selected'] is False
        )
        untouched.append({'before': row, 'after': current, 'metadata_unchanged': unchanged})
        stable = stable and unchanged
        if current is not None:
            used.add(current['index'])
    residual = [row for row in after if row['index'] not in used]
    replacement = (
        residual[0]
        if (len(before) == len(after) and len(used) == len(before) - 1 and len(residual) == 1)
        else None
    )
    return replacement, untouched, stable


def _covers_document(indices, catalog):
    if (
        type(indices) is not list
        or type(catalog) is not list
        or not 1 <= len(indices) == len(catalog) <= 16384
        or any(type(index) is not int or not 0 <= index < 16384 for index in indices)
        or any(type(row) is not dict or type(row.get('index')) is not int for row in catalog)
    ):
        return False
    observed = [row['index'] for row in catalog]
    return (
        len(set(indices)) == len(indices)
        and len(set(observed)) == len(catalog)
        and set(indices) == set(observed) == set(range(len(catalog)))
    )


def _whole_document_mapping(before, after):
    """Complete native name/fabric correspondence; no UUID continuity claim."""
    if not _covers_document([row['index'] for row in before], after):
        raise ValueError('QT_RETOPOLOGY_WHOLE_DOCUMENT_SCOPE_CHANGED')
    catalogs = []
    for rows in (before, after):
        keyed = {}
        observed_uuids = set()
        for row in rows:
            name, fabric = row.get('name'), row.get('fabric_index')
            if (
                type(name) is not str
                or not name.strip()
                or type(fabric) is not int
                or not 0 <= fabric < 16384
                or type(row.get('information')) is not dict
                or type(row.get('selected')) is not bool
            ):
                raise ValueError('QT_RETOPOLOGY_WHOLE_DOCUMENT_MAPPING_UNRESOLVED')
            key = (name, fabric)
            if key in keyed:
                raise ValueError('QT_RETOPOLOGY_WHOLE_DOCUMENT_MAPPING_AMBIGUOUS')
            native_uuid = _uuid(row)  # Validate each side, never correlate across replacement.
            if native_uuid in observed_uuids:
                raise ValueError('QT_RETOPOLOGY_PATTERN_CATALOG_CHANGED_OR_AMBIGUOUS')
            observed_uuids.add(native_uuid)
            keyed[key] = row
        catalogs.append(keyed)
    if catalogs[0].keys() != catalogs[1].keys():
        raise ValueError('QT_RETOPOLOGY_WHOLE_DOCUMENT_MAPPING_UNRESOLVED')
    return [
        {
            'before_conversion': row,
            'after': catalogs[1][(row['name'], row['fabric_index'])],
            'mapping_source': WHOLE_DOCUMENT_MAPPING_SOURCE,
        }
        for row in before
    ]


def prepare_retopology(module, kwargs, binding, *, load_module=importlib.import_module):
    """Resolve the fixed action and the real selected document before native entry."""
    observer = module._observer
    app, objects = observer._objects()
    qt = observer._binding
    widgets = qt.qt_widgets
    if app.activeModalWidget() is not None:
        raise QtObservationError('QT_EXISTING_MODAL_DIALOG')
    if set(kwargs) - {'pattern_index', 'pattern_indices', 'polygon_count', 'inspect_only'}:
        raise ValueError('QT_RETOPOLOGY_ARGUMENT_INVALID')
    indices = retopology_indices(kwargs)
    index = indices[0]
    count = kwargs['polygon_count']
    inspect_only = kwargs.get('inspect_only', False)
    if (
        type(index) is not int
        or index < 0
        or type(count) is not int
        or not 1 <= count <= 100000
        or type(inspect_only) is not bool
    ):
        raise ValueError('QT_RETOPOLOGY_ARGUMENT_INVALID')
    pattern = load_module('pattern_api')
    inventory = [(i, pattern.GetPatternPieceName(i)) for i in range(pattern.GetPatternCount())]
    if any(value >= len(inventory) for value in indices):
        raise ValueError('QT_RETOPOLOGY_TARGET_STALE')
    if not inspect_only:
        from .retopology_scope import require_conversion_scope

        require_conversion_scope(binding, indices, len(inventory))
    selected = [pattern.GetSelectedPatternViaIndex(i) for i, _ in inventory]
    if any(type(value) is not bool for value in selected):
        raise ValueError('QT_RETOPOLOGY_SELECTION_UNOBSERVED')
    if inspect_only and not any(selected):
        raise ValueError('QT_RETOPOLOGY_CAPTURE_SELECTION_REQUIRED')
    action = observer._named(objects, RETOPOLOGY_ACTION, qt.qt_gui.QAction, required=True)
    if inspect_only and not action.isEnabled():
        raise ValueError('QT_RETOPOLOGY_CAPTURE_ACTION_DISABLED')
    owner = action.parent()
    if (
        owner is None
        or owner.objectName() != 'CLO'
        or action.thread() != app.thread()
        or owner.thread() != app.thread()
        or not action.isEnabled()
        or not action.isVisible()
        or action.isCheckable()
    ):
        raise ValueError('QT_RETOPOLOGY_ACTION_CHANGED')
    owner_root = owner.window() if isinstance(owner, widgets.QWidget) else owner
    finalize = not inspect_only and 'finalize_action' in binding
    finalize_action = None
    fabric = None
    catalog_before = None
    conversion_action_name = RETOPOLOGY_FINALIZE_ACTION
    whole_document_finalize = False
    all_action = binding.get('single_pattern_document_finalize_action')
    if all_action is not None:
        if all_action != RETOPOLOGY_FINALIZE_ALL_ACTION:
            raise ValueError('QT_RETOPOLOGY_FINALIZE_BINDING_INVALID')
        # The document-wide native route has no context-menu target. Its scope
        # is equivalent only when this explicit selection is the sole pattern.
        # Never try it as a fallback after a per-pattern call has entered.
        if len(inventory) == 1 and indices == [0]:
            conversion_action_name = all_action
    if 'whole_document_finalize_action' in binding:
        whole_action = binding['whole_document_finalize_action']
        if type(whole_action) is not str or whole_action != RETOPOLOGY_FINALIZE_ALL_ACTION:
            raise ValueError('QT_RETOPOLOGY_FINALIZE_BINDING_INVALID')
        # Keep the existing single-pattern route and mapping. The broader route
        # is chosen before Apply, only for an explicit complete multi-pattern set.
        whole_document_finalize = (
            finalize
            and len(inventory) > 1
            and len(indices) == len(inventory)
            and set(indices) == {i for i, _ in inventory}
        )
        if whole_document_finalize:
            conversion_action_name = whole_action

    def resolve_finalize(*, require_enabled=True):
        current_app, current_objects = observer._objects()
        if current_app.activeModalWidget() is not None:
            raise QtObservationError('QT_EXISTING_MODAL_DIALOG')
        result = observer._named(
            current_objects, conversion_action_name, qt.qt_gui.QAction, required=True
        )
        current_owner = result.parent()
        if (
            current_owner is None
            or current_owner.objectName() != 'CLO'
            or observer._id(current_owner) != observer._id(owner)
            or result.thread() != current_app.thread()
            or current_owner.thread() != current_app.thread()
            or (require_enabled and not result.isEnabled())
            or not result.isVisible()
            or result.isCheckable()
        ):
            raise ValueError('QT_RETOPOLOGY_FINALIZE_ACTION_CHANGED')
        return result

    if finalize:
        if (
            type(binding['finalize_action']) is not str
            or binding['finalize_action'] != RETOPOLOGY_FINALIZE_ACTION
        ):
            raise ValueError('QT_RETOPOLOGY_FINALIZE_BINDING_INVALID')
        # Refuse before Apply if this installation cannot enter the fixed route.
        # Apply may enable Convert by generating the topology. Ownership is
        # resolved now; enabled state is required again immediately before entry.
        finalize_action = resolve_finalize(require_enabled=False)
    if finalize or inspect_only:
        fabric = load_module('fabric_api')
        catalog_before = _pattern_catalog(pattern, fabric)
        if inventory != [(row['index'], row['name']) for row in catalog_before] or selected != [
            row['selected'] for row in catalog_before
        ]:
            raise ValueError('QT_RETOPOLOGY_TARGET_STALE')
    contract = binding.get('qt_dialog_contract')
    if not inspect_only and (
        type(contract) is not dict
        or set(contract) != {'dialog', 'polygon_count', 'apply'}
        or any(
            type(row) is not dict
            or set(row) != {'object_name', 'class_name'}
            or any(type(value) is not str or not value for value in row.values())
            for row in contract.values()
        )
    ):
        raise ValueError('QT_RETOPOLOGY_DIALOG_CAPTURE_REQUIRED')
    prior_widgets = {observer._id(obj) for obj in app.topLevelWidgets() if obj.isVisible()}

    def execute():
        outcome = {
            'applied': False,
            'dialog_observed': False,
            'apply_started': False,
            'capture_completed': False,
            'dialog_closed': False,
            'selection_before': list(selected),
            'selection_after': None,
            'selection_attempted': False,
            'selection_unchanged': None,
            'selection_scope': 'existing_selection_unchanged'
            if inspect_only
            else 'requested_targets',
            'selected_only': False,
            'document_metadata_unchanged': None,
            'pattern_index': index,
            'pattern_name': inventory[index][1],
            'pattern_indices': indices,
            'pattern_names': [inventory[i][1] for i in indices],
            'polygon_count': count,
            'inspect_only': inspect_only,
            'action': RETOPOLOGY_ACTION,
            'source': 'in_process_md_qt',
            'finalization_requested': finalize,
            'whole_document_finalization': whole_document_finalize,
            'whole_document_finalize_action': (
                binding['whole_document_finalize_action'] if whole_document_finalize else None
            ),
            'finalize_action': binding.get('finalize_action') if finalize else None,
            'finalize_action_before': observer._object_state(finalize_action) if finalize else None,
            'conversion_action': None,
            'conversion_started': False,
            'conversion_completed': False,
            'conversions': [],
            'catalog_before': catalog_before,
            'catalog_after_apply': None,
            'catalog_after': None,
            'pattern_mapping': [],
            'nonselected_mapping': [],
            'nonselected_scope': 'not_applicable_whole_document'
            if whole_document_finalize
            else None,
            'nonselected_metadata_unchanged': None,
            'topology_lines_only': False,
            'exported_mesh_unproven': True,
            'controls': [],
            'reason_code': None,
            'timer_ticks': 0,
        }
        timer = qt.qt_core.QTimer(app)
        timer.setInterval(50)
        deadline = time.monotonic() + 10
        catalog_after_attempted = False

        def owns(dialog):
            modal = app.activeModalWidget()
            root_disabled = False
            if isinstance(owner_root, widgets.QWidget) and owner_root.windowHandle() is not None:
                import ctypes
                from ctypes import wintypes

                user = ctypes.WinDLL('user32', use_last_error=True)
                user.IsWindowEnabled.argtypes = [wintypes.HWND]
                user.IsWindowEnabled.restype = wintypes.BOOL
                user.GetWindowThreadProcessId.argtypes = [
                    wintypes.HWND,
                    ctypes.POINTER(wintypes.DWORD),
                ]
                user.GetWindowThreadProcessId.restype = wintypes.DWORD
                process = wintypes.DWORD()
                handle = int(owner_root.effectiveWinId())
                thread = user.GetWindowThreadProcessId(handle, ctypes.byref(process))
                root_disabled = bool(
                    thread and process.value == observer._pid and not user.IsWindowEnabled(handle)
                )
            if (
                _selector(dialog) == RETOPOLOGY_DIALOG
                and dialog.thread() == owner.thread()
                and modal is not None
                and observer._id(modal) == observer._id(dialog)
                and observer._id(dialog) not in prior_widgets
                and root_disabled
            ):
                # This observed MD dialog intentionally has no QObject parent
                # or HWND owner. Its exact retopology object identity, newly
                # active modality and disabled owned TitleFrame bind it to
                # the fixed action; generic MVDialog instances are refused.
                return True
            current = dialog
            while current is not None:
                if observer._id(current) in {observer._id(owner), observer._id(owner_root)}:
                    return True
                current = current.parent()
            window = dialog.windowHandle()
            owner_window = (
                owner_root.windowHandle() if isinstance(owner_root, widgets.QWidget) else None
            )
            if (
                window is not None
                and owner_window is not None
                and window.transientParent() is not None
                and observer._id(window.transientParent()) == observer._id(owner_window)
            ):
                return True
            # Some MD dialogs have native HWND ownership without QObject
            # parenting or Qt modal registration. Read that exact ownership
            # relationship; never search by title or foreground window.
            if window is not None and owner_window is not None:
                import ctypes
                from ctypes import wintypes

                user = ctypes.WinDLL('user32', use_last_error=True)
                user.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
                user.GetWindow.restype = wintypes.HWND
                user.GetWindowThreadProcessId.argtypes = [
                    wintypes.HWND,
                    ctypes.POINTER(wintypes.DWORD),
                ]
                user.GetWindowThreadProcessId.restype = wintypes.DWORD
                handle, expected = int(dialog.effectiveWinId()), int(owner_root.effectiveWinId())
                process = wintypes.DWORD()
                user.GetWindowThreadProcessId(handle, ctypes.byref(process))
                return process.value == observer._pid and user.GetWindow(handle, 4) == expected
            return False

        def select_only(catalog, target_indices):
            observer._application()
            if app.activeModalWidget() is not None:
                raise QtObservationError('QT_EXISTING_MODAL_DIALOG')
            outcome['catalog_after'] = None
            outcome['nonselected_metadata_unchanged'] = None
            # Keep an already-correct selection after Apply. Pattern selection
            # bools cannot observe topology-tool selection/context, so resetting
            # the target is unnecessary and cannot be justified by this getter.
            # If the set differs, the API must clear via its first selected
            # target, then extend it. Its bool means keepPreviousSelection.
            before_selection = _pattern_catalog(pattern, fabric)
            if _catalog_metadata(before_selection) != _catalog_metadata(catalog):
                outcome['selection_readback'] = before_selection
                record_catalog_after(before_selection)
                raise ValueError('QT_RETOPOLOGY_SELECTION_READBACK_FAILED')
            outcome['selection_attempted'] = True
            _select_pattern_set(pattern, list(target_indices), len(before_selection))
            fresh = _pattern_catalog(pattern, fabric)
            outcome['selection_readback'] = fresh
            record_catalog_after(fresh)
            if _catalog_metadata(fresh) != _catalog_metadata(catalog) or any(
                row['selected'] is not (row['index'] in target_indices) for row in fresh
            ):
                raise ValueError('QT_RETOPOLOGY_SELECTION_READBACK_FAILED')
            return fresh

        def record_catalog_after(catalog):
            outcome['catalog_after'] = catalog
            if whole_document_finalize:
                outcome['nonselected_mapping'] = []
                outcome['nonselected_metadata_unchanged'] = None
                return
            by_uuid = {_uuid(row): row for row in catalog}
            outcome['nonselected_mapping'] = [
                {'before': row, 'after': by_uuid.get(_uuid(row))}
                for row in catalog_before
                if row['index'] not in indices
            ]
            outcome['nonselected_metadata_unchanged'] = all(
                row['after'] is not None
                and _metadata(row['before']) == _metadata(row['after'])
                and row['after']['selected'] is False
                for row in outcome['nonselected_mapping']
            )

        def trigger_conversion(current_action, conversion):
            visible_before = {observer._id(obj) for obj in app.topLevelWidgets() if obj.isVisible()}
            conversion_timer = qt.qt_core.QTimer(app)
            conversion_timer.setInterval(50)
            conversion_deadline = time.monotonic() + 10

            def inspect_conversion_dialogs():
                modal = app.activeModalWidget()
                dialogs = [
                    obj
                    for obj in app.topLevelWidgets()
                    if obj.isVisible()
                    and observer._id(obj) not in visible_before
                    and obj is not owner_root
                    and owns(obj)
                ]
                if (
                    modal is not None
                    and observer._id(modal) not in visible_before
                    and all(observer._id(modal) != observer._id(obj) for obj in dialogs)
                ):
                    dialogs.append(modal)
                progress = []
                for dialog in dialogs:
                    parent = dialog.parent()
                    bars = dialog.findChildren(widgets.QProgressBar)
                    if (
                        _selector(dialog)
                        == {'object_name': 'ProgressWindow', 'class_name': 'QDialog'}
                        and parent is not None
                        and observer._id(parent) == observer._id(owner_root)
                        and dialog.thread() == app.thread()
                        and len(bars) == 1
                        and bars[0].objectName() == 'progressBar'
                        and not any(
                            button.isVisible()
                            for button in dialog.findChildren(widgets.QAbstractButton)
                        )
                    ):
                        progress.append(dialog)
                        conversion['progress_observation'] = {
                            'dialog': _selector(dialog),
                            'value': bars[0].value(),
                            'minimum': bars[0].minimum(),
                            'maximum': bars[0].maximum(),
                            'source': 'owned_native_progress_window',
                        }
                conversion['progress_visible'] = bool(progress)
                dialogs = [dialog for dialog in dialogs if dialog not in progress]
                if dialogs:
                    conversion['reason_code'] = (
                        conversion['reason_code'] or 'QT_RETOPOLOGY_CONVERSION_MODAL_REFUSED'
                    )
                    conversion['refused_dialogs'] = [_selector(obj) for obj in dialogs]
                    conversion['refused_dialog_controls'] = [
                        _controls(observer, obj) for obj in dialogs
                    ]
                    conversion_timer.stop()
                    # Reject only newly presented in-process dialogs during this
                    # owned action's call. Never accept a confirmation or retry.
                    for dialog in dialogs:
                        if isinstance(dialog, widgets.QDialog):
                            dialog.reject()
                        else:
                            dialog.close()
                elif time.monotonic() > conversion_deadline:
                    conversion['reason_code'] = (
                        conversion['reason_code'] or 'QT_RETOPOLOGY_CONVERSION_DEADLINE'
                    )
                    conversion_timer.stop()

            def refuse_modal():
                try:
                    inspect_conversion_dialogs()
                except Exception as error:
                    conversion['reason_code'] = (
                        conversion['reason_code'] or str(error) or type(error).__name__
                    )
                    conversion_timer.stop()

            conversion_timer.timeout.connect(refuse_modal)
            try:
                conversion_timer.start()
                conversion['conversion_started'] = True
                outcome['conversion_started'] = True
                outcome['catalog_after'] = None
                outcome['nonselected_metadata_unchanged'] = None
                current_action.trigger()
                conversion['native_returned'] = True
                refuse_modal()
                # Progress can finish via queued GUI events after the action
                # returns. Keep the pump's existing dispatch exclusion while
                # servicing only the host event loop; never close its progress
                # window or equate a displayed 100% with completion.
                while conversion.get('progress_visible') and conversion['reason_code'] is None:
                    loop = qt.qt_core.QEventLoop()
                    qt.qt_core.QTimer.singleShot(50, loop.quit)
                    loop.exec()
                    refuse_modal()
            finally:
                conversion_timer.stop()
                conversion_timer.deleteLater()

        def finalize_whole_document(current):
            if not _covers_document(indices, current) or outcome['conversions']:
                raise ValueError('QT_RETOPOLOGY_WHOLE_DOCUMENT_SCOPE_CHANGED')
            # An ambiguous native name/fabric catalog cannot authorize a whole
            # document replacement whose targets we could not subsequently map.
            _whole_document_mapping(current, current)
            before = select_only(current, indices)
            if not _covers_document(indices, before) or any(
                row['selected'] is not True for row in before
            ):
                raise ValueError('QT_RETOPOLOGY_WHOLE_DOCUMENT_SCOPE_CHANGED')
            current_action = resolve_finalize()
            outcome['conversion_action'] = current_action.objectName()
            conversion = {
                'scope': 'whole_document',
                'requested_pattern_indices': list(indices),
                'conversion_action': current_action.objectName(),
                'action_state': observer._object_state(current_action),
                'conversion_started': False,
                'conversion_completed': False,
                'native_returned': False,
                'selected_only': True,
                'before_targets': [before[i] for i in indices],
                'after_targets': [],
                'catalog_before': before,
                'catalog_after': None,
                'mapping_source': WHOLE_DOCUMENT_MAPPING_SOURCE,
                'nonselected_patterns': [],
                'nonselected_metadata_unchanged': None,
                'reason_code': None,
            }
            outcome['conversions'].append(conversion)
            try:
                trigger_conversion(current_action, conversion)  # One entry; no per-target replay.
            except Exception as error:
                conversion['reason_code'] = (
                    conversion['reason_code'] or str(error) or type(error).__name__
                )
            try:
                after = _pattern_catalog(pattern, fabric)
            except Exception as error:
                conversion['catalog_readback_error'] = str(error) or type(error).__name__
                raise ValueError(
                    conversion['reason_code'] or 'QT_RETOPOLOGY_CONVERSION_READBACK_UNAVAILABLE'
                ) from error
            conversion['catalog_after'] = after
            record_catalog_after(after)
            try:
                mapping = _whole_document_mapping(before, after)
                by_index = {row['before_conversion']['index']: row for row in mapping}
                outcome['pattern_mapping'] = [
                    {'before': catalog_before[i], **by_index[i]} for i in indices
                ]
                conversion['after_targets'] = [by_index[i]['after'] for i in indices]
            except ValueError as error:
                conversion['mapping_reason_code'] = str(error)
                conversion['reason_code'] = conversion['reason_code'] or str(error)
            if conversion['reason_code'] is not None:
                raise ValueError(conversion['reason_code'])
            if not conversion['native_returned'] or conversion.get('progress_visible') is not False:
                raise ValueError('QT_RETOPOLOGY_CONVERSION_COMPLETION_UNOBSERVED')
            conversion['conversion_completed'] = True
            outcome['conversion_completed'] = True

        def finalize_patterns():
            nonlocal catalog_after_attempted
            catalog_after_attempted = True
            current = _pattern_catalog(pattern, fabric)
            outcome['catalog_after_apply'] = current
            record_catalog_after(current)
            if len(current) != len(catalog_before) or any(
                _uuid(before) != _uuid(after)
                or before['index'] != after['index']
                or before['name'] != after['name']
                or before['fabric_index'] != after['fabric_index']
                for before, after in zip(catalog_before, current, strict=False)
            ):
                raise ValueError('QT_RETOPOLOGY_APPLY_TARGET_CHANGED')
            if any(
                _metadata(before) != _metadata(after) or after['selected'] is not False
                for before, after in zip(catalog_before, current, strict=False)
                if before['index'] not in indices
            ):
                outcome['nonselected_metadata_unchanged'] = False
                raise ValueError('QT_RETOPOLOGY_NONSELECTED_PATTERN_CHANGED')
            if whole_document_finalize:
                finalize_whole_document(current)
                return
            outcome['nonselected_metadata_unchanged'] = True
            for requested_index in indices:
                original = catalog_before[requested_index]
                matches = [row for row in current if _uuid(row) == _uuid(original)]
                if len(matches) != 1:
                    raise ValueError('QT_RETOPOLOGY_CONVERSION_TARGET_UNRESOLVED')
                target_index = matches[0]['index']
                before = select_only(current, [target_index])
                target = before[target_index]
                if conversion_action_name == RETOPOLOGY_FINALIZE_ALL_ACTION and (
                    len(before) != 1 or target_index != 0 or indices != [0]
                ):
                    raise ValueError('QT_RETOPOLOGY_WHOLE_DOCUMENT_SCOPE_CHANGED')
                current_action = resolve_finalize()
                outcome['conversion_action'] = current_action.objectName()
                conversion = {
                    'requested_pattern_index': requested_index,
                    'conversion_action': current_action.objectName(),
                    'action_state': observer._object_state(current_action),
                    'conversion_started': False,
                    'conversion_completed': False,
                    'native_returned': False,
                    'selected_only': True,
                    'before_target': target,
                    'after_target': None,
                    'catalog_before': before,
                    'catalog_after': None,
                    'nonselected_patterns': [],
                    'reason_code': None,
                }
                outcome['conversions'].append(conversion)
                try:
                    trigger_conversion(current_action, conversion)
                except Exception as error:
                    conversion['reason_code'] = (
                        conversion['reason_code'] or str(error) or type(error).__name__
                    )
                # Record actual getters even after a refused modal or failed slot;
                # a returned native call alone cannot prove conversion completed.
                try:
                    current = _pattern_catalog(pattern, fabric)
                except Exception as error:
                    conversion['catalog_readback_error'] = str(error) or type(error).__name__
                    raise ValueError(
                        conversion['reason_code'] or 'QT_RETOPOLOGY_CONVERSION_READBACK_UNAVAILABLE'
                    ) from error
                conversion['catalog_after'] = current
                record_catalog_after(current)
                replacement, untouched, stable = _conversion_mapping(before, current, target)
                conversion['after_target'] = replacement
                conversion['nonselected_patterns'] = untouched
                conversion['nonselected_metadata_unchanged'] = stable
                if replacement is not None:
                    outcome['pattern_mapping'].append(
                        {
                            'before': original,
                            'before_conversion': target,
                            'after': replacement,
                            'mapping_source': 'sole_native_catalog_residual_after_other_UUIDs_'
                            'accounted_for',
                        }
                    )
                if conversion['reason_code'] is not None:
                    raise ValueError(conversion['reason_code'])
                if not stable:
                    conversion['reason_code'] = (
                        'QT_RETOPOLOGY_CONVERSION_NONSELECTED_PATTERN_CHANGED'
                    )
                if replacement is None:
                    conversion['reason_code'] = (
                        conversion['reason_code'] or 'QT_RETOPOLOGY_CONVERSION_MAPPING_UNRESOLVED'
                    )
                if conversion['reason_code'] is not None:
                    raise ValueError(conversion['reason_code'])
                if (
                    not conversion['native_returned']
                    or conversion.get('progress_visible') is not False
                ):
                    raise ValueError('QT_RETOPOLOGY_CONVERSION_COMPLETION_UNOBSERVED')
                conversion['conversion_completed'] = True
            # Later replacements can renumber earlier converted patterns. Return
            # final indices only after correlating their actual native UUIDs.
            by_uuid = {_uuid(row): row for row in current}
            for mapping in outcome['pattern_mapping']:
                final_row = by_uuid.get(_uuid(mapping['after']))
                if final_row is None or _metadata(final_row) != _metadata(mapping['after']):
                    raise ValueError('QT_RETOPOLOGY_CONVERTED_PATTERN_CHANGED')
                mapping['after'] = final_row
            outcome['conversion_completed'] = outcome['nonselected_metadata_unchanged']

        def inspect_dialog():
            outcome['timer_ticks'] += 1
            dialog = app.activeModalWidget()
            if dialog is None:
                # MD's polygon-count window disables its owner explicitly and
                # does not register as QApplication.activeModalWidget(). It can
                # also reuse an existing hidden native dialog object.
                candidates = [
                    obj
                    for obj in app.topLevelWidgets()
                    if obj.isVisible()
                    and observer._id(obj) not in prior_widgets
                    and obj is not owner
                    and owns(obj)
                ]
                if len(candidates) == 1:
                    dialog = candidates[0]
            if time.monotonic() > deadline:
                timer.stop()
                outcome['reason_code'] = 'QT_RETOPOLOGY_DIALOG_DEADLINE'
                if (
                    dialog is not None
                    and owns(dialog)
                    and observer._id(dialog) not in prior_widgets
                ):
                    dialog.close()
                return
            if dialog is None:
                return
            if observer._id(dialog) in prior_widgets or not owns(dialog):
                outcome['reason_code'] = 'QT_RETOPOLOGY_DIALOG_OWNER_MISMATCH'
                outcome['dialog_ownership'] = {
                    'dialog': _selector(dialog),
                    'owner': _selector(owner),
                    'owner_root': _selector(owner_root),
                    'previously_visible': observer._id(dialog) in prior_widgets,
                    'native_owned': owns(dialog),
                }
                timer.stop()
                return
            timer.stop()
            outcome['dialog_observed'] = True
            outcome['dialog'] = _selector(dialog)
            try:
                outcome['controls'] = _controls(observer, dialog)
                if inspect_only:
                    if _selector(dialog) != RETOPOLOGY_DIALOG:
                        raise ValueError('QT_RETOPOLOGY_DIALOG_CHANGED')
                    outcome['capture_completed'] = True
                    outcome['reason_code'] = 'QT_RETOPOLOGY_DIALOG_CAPTURED'
                    return
                if _selector(dialog) != contract['dialog']:
                    raise ValueError('QT_RETOPOLOGY_DIALOG_CHANGED')
                children = [dialog, *dialog.findChildren(qt.qt_core.QObject)]

                def exact(selector, allowed):
                    matches = [
                        obj
                        for obj in children
                        if _selector(obj) == selector and isinstance(obj, allowed)
                    ]
                    if len(matches) != 1 or not matches[0].isEnabled():
                        raise ValueError('QT_RETOPOLOGY_CONTROL_CHANGED')
                    return matches[0]

                number = exact(
                    contract['polygon_count'], (widgets.QSpinBox, widgets.QDoubleSpinBox)
                )
                apply = exact(contract['apply'], widgets.QAbstractButton)
                if not number.minimum() <= count <= number.maximum() or apply.isCheckable():
                    raise ValueError('QT_RETOPOLOGY_PARAMETER_REJECTED')
                number.setValue(count)
                if number.value() != count:
                    raise ValueError('QT_RETOPOLOGY_PARAMETER_READBACK_FAILED')
                outcome['parameter_readback'] = number.value()
                observer._application()
                if finalize:
                    before_apply = _pattern_catalog(pattern, fabric)
                    if _catalog_metadata(before_apply) != _catalog_metadata(entry_catalog) or any(
                        row['selected'] is not (row['index'] in indices) for row in before_apply
                    ):
                        raise ValueError('QT_RETOPOLOGY_SELECTION_READBACK_FAILED')
                # This is the host's own native Apply slot, on the same GUI thread.
                # No mouse/keyboard input or foreground change is submitted.
                outcome['apply_started'] = True
                if finalize:
                    outcome['catalog_after'] = None
                    outcome['nonselected_metadata_unchanged'] = None
                apply.click()
                outcome['applied'] = True
                outcome['reason_code'] = None
            except Exception as error:
                outcome['reason_code'] = (
                    str(error) if isinstance(error, ValueError) else type(error).__name__
                )
            finally:
                try:
                    if qt.shiboken.isValid(dialog) and dialog.isVisible():
                        if isinstance(dialog, widgets.QDialog):
                            dialog.reject()
                        else:
                            dialog.close()
                    outcome['dialog_closed'] = (
                        not qt.shiboken.isValid(dialog) or not dialog.isVisible()
                    )
                except Exception as error:
                    outcome['dialog_close_error'] = str(error) or type(error).__name__
                if (
                    inspect_only
                    and not outcome['dialog_closed']
                    and outcome['reason_code'] in (None, 'QT_RETOPOLOGY_DIALOG_CAPTURED')
                ):
                    outcome['reason_code'] = 'QT_RETOPOLOGY_DIALOG_CLOSE_UNVERIFIED'

        timer.timeout.connect(inspect_dialog)
        entry_catalog = None
        try:
            # Selection is explicitly scoped to the already guarded snapshot target.
            observer._application()
            if app.activeModalWidget() is not None:
                raise QtObservationError('QT_EXISTING_MODAL_DIALOG')
            if finalize:
                fresh = _pattern_catalog(pattern, fabric)
                if _catalog_metadata(fresh) != _catalog_metadata(catalog_before):
                    raise ValueError('QT_RETOPOLOGY_TARGET_STALE')
                entry_catalog = select_only(fresh, indices)
                resolve_finalize(require_enabled=False)
            else:
                if inspect_only:
                    fresh = _pattern_catalog(pattern, fabric)
                    if (
                        _catalog_metadata(fresh) != _catalog_metadata(catalog_before)
                        or [row['selected'] for row in fresh] != selected
                    ):
                        raise ValueError('QT_RETOPOLOGY_TARGET_STALE')
                    # Capture never applies to a target. Use the host's current
                    # selection, including empty; do not select or restore it.
                else:
                    outcome['selection_attempted'] = True
                    _select_pattern_set(pattern, list(indices), len(inventory))
            outcome['selected_only'] = not inspect_only
            if (
                not qt.shiboken.isValid(action)
                or action.objectName() != RETOPOLOGY_ACTION
                or action.parent() is None
                or observer._id(action.parent()) != observer._id(owner)
                or action.thread() != app.thread()
                or not action.isEnabled()
                or not action.isVisible()
                or action.isCheckable()
            ):
                raise ValueError('QT_RETOPOLOGY_ACTION_CHANGED')
            timer.start()
            action.trigger()  # A modal native exec loop services the timer above.
            if not outcome['dialog_observed'] and outcome['reason_code'] is None:
                outcome['reason_code'] = 'QT_RETOPOLOGY_DIALOG_NOT_OBSERVED'
            if finalize and outcome['applied'] and outcome['reason_code'] is None:
                finalize_patterns()
        except Exception as error:
            outcome['reason_code'] = outcome['reason_code'] or str(error) or type(error).__name__
        finally:
            outcome['topology_lines_only'] = (
                outcome['applied'] and not outcome['conversion_started']
            )
            try:
                outcome['document_patterns_unchanged'] = inventory == [
                    (i, pattern.GetPatternPieceName(i)) for i in range(pattern.GetPatternCount())
                ]
            except Exception as error:
                outcome['document_patterns_unchanged'] = None
                outcome['catalog_readback_error'] = str(error) or type(error).__name__
                outcome['reason_code'] = (
                    outcome['reason_code'] or 'QT_RETOPOLOGY_DOCUMENT_READBACK_UNAVAILABLE'
                )
            if finalize and outcome.get('apply_started') and not catalog_after_attempted:
                try:
                    record_catalog_after(_pattern_catalog(pattern, fabric))
                except Exception as error:
                    outcome['catalog_readback_error'] = str(error) or type(error).__name__
                    outcome['reason_code'] = (
                        outcome['reason_code'] or 'QT_RETOPOLOGY_DOCUMENT_READBACK_UNAVAILABLE'
                    )
            timer.stop()
            timer.deleteLater()
            if inspect_only:
                try:
                    observer._application()
                    if app.activeModalWidget() is not None:
                        raise QtObservationError('QT_EXISTING_MODAL_DIALOG')
                    if any(
                        widget.isVisible() and _selector(widget) == RETOPOLOGY_DIALOG
                        for widget in app.topLevelWidgets()
                    ):
                        outcome['dialog_closed'] = False
                        raise ValueError('QT_RETOPOLOGY_DIALOG_CLOSE_UNVERIFIED')
                    fresh = _pattern_catalog(pattern, fabric)
                    outcome['catalog_after'] = fresh
                    outcome['selection_after'] = [row['selected'] for row in fresh]
                    outcome['selection_unchanged'] = outcome['selection_after'] == selected
                    outcome['document_metadata_unchanged'] = _catalog_metadata(
                        fresh
                    ) == _catalog_metadata(catalog_before)
                    if not outcome['document_metadata_unchanged']:
                        raise ValueError('QT_RETOPOLOGY_INSPECTION_DOCUMENT_CHANGED')
                    if not outcome['selection_unchanged']:
                        raise ValueError('QT_RETOPOLOGY_SELECTION_CHANGED_DURING_CAPTURE')
                except Exception as error:
                    outcome['inspection_readback_error'] = str(error) or type(error).__name__
                    if outcome['reason_code'] in (None, 'QT_RETOPOLOGY_DIALOG_CAPTURED'):
                        outcome['reason_code'] = outcome['inspection_readback_error']
        return outcome

    return execute


def _whole_document_readback(value):
    indices = value.get('pattern_indices')
    original = value.get('catalog_before')
    applied = value.get('catalog_after_apply')
    after = value.get('catalog_after')
    conversions = value.get('conversions')
    if (
        value.get('whole_document_finalize_action') != RETOPOLOGY_FINALIZE_ALL_ACTION
        or value.get('conversion_action') != RETOPOLOGY_FINALIZE_ALL_ACTION
        or value.get('apply_started') is not True
        or value.get('selected_only') is not True
        or value.get('source') != 'in_process_md_qt'
        or value.get('action') != RETOPOLOGY_ACTION
        or value.get('nonselected_scope') != 'not_applicable_whole_document'
        or value.get('nonselected_metadata_unchanged') is not None
        or value.get('nonselected_mapping') != []
        or not all(_covers_document(indices, rows) for rows in (original, applied, after))
        or len(indices) <= 1
        or type(conversions) is not list
        or len(conversions) != 1
        or type(conversions[0]) is not dict
    ):
        return False
    receipt = conversions[0]
    before = receipt.get('catalog_before')
    if (
        receipt.get('scope') != 'whole_document'
        or receipt.get('requested_pattern_indices') != indices
        or receipt.get('conversion_action') != RETOPOLOGY_FINALIZE_ALL_ACTION
        or any(
            receipt.get(key) is not True
            for key in (
                'conversion_started',
                'conversion_completed',
                'native_returned',
                'selected_only',
            )
        )
        or receipt.get('reason_code') is not None
        or receipt.get('progress_visible') is not False
        or receipt.get('nonselected_patterns') != []
        or receipt.get('nonselected_metadata_unchanged') is not None
        or receipt.get('mapping_source') != WHOLE_DOCUMENT_MAPPING_SOURCE
        or receipt.get('catalog_after') != after
        or not _covers_document(indices, before)
        or any(row.get('selected') is not True for row in before)
    ):
        return False
    try:
        if _catalog_metadata(before) != _catalog_metadata(applied):
            return False
        _whole_document_mapping(original, before)
        correspondence = _whole_document_mapping(before, after)
        by_index = {row['before_conversion']['index']: row for row in correspondence}
        originals = {row['index']: row for row in original}
        if any(
            (originals[i]['name'], originals[i]['fabric_index'])
            != (
                by_index[i]['before_conversion']['name'],
                by_index[i]['before_conversion']['fabric_index'],
            )
            for i in indices
        ):
            return False
        expected = [{'before': originals[i], **by_index[i]} for i in indices]
        return (
            value.get('pattern_mapping') == expected
            and receipt.get('before_targets') == [by_index[i]['before_conversion'] for i in indices]
            and receipt.get('after_targets') == [by_index[i]['after'] for i in indices]
        )
    except (ValueError, KeyError, TypeError, AttributeError):
        return False


def route_readback(value):
    completed = False
    if type(value) is dict and value.get('dialog_observed') is True:
        if value.get('inspect_only') is True:
            completed = (
                value.get('document_patterns_unchanged') is True
                and value.get('source') == 'in_process_md_qt'
                and value.get('action') == RETOPOLOGY_ACTION
                and value.get('dialog') == RETOPOLOGY_DIALOG
                and value.get('capture_completed') is True
                and bool(value.get('controls'))
                and value.get('dialog_closed') is True
                and value.get('document_metadata_unchanged') is True
                and value.get('selection_attempted') is False
                and value.get('selection_unchanged') is True
                and value.get('selection_scope') == 'existing_selection_unchanged'
                and type(value.get('selection_before')) is list
                and bool(value['selection_before'])
                and all(type(flag) is bool for flag in value['selection_before'])
                and value.get('selection_after') == value['selection_before']
                and value.get('applied') is False
                and value.get('apply_started') is False
                and value.get('conversion_started') is False
                and value.get('conversion_completed') is False
                and value.get('reason_code') == 'QT_RETOPOLOGY_DIALOG_CAPTURED'
            )
        elif value.get('applied') is True and value.get('reason_code') is None:
            if value.get('finalization_requested') is True:
                conversions = value.get('conversions', [])
                indices = value.get('pattern_indices', [])
                whole_document = value.get('whole_document_finalization') is True
                scope_matches = (
                    _whole_document_readback(value)
                    if whole_document
                    else (
                        value.get('conversion_action') == RETOPOLOGY_FINALIZE_ACTION
                        or (
                            value.get('conversion_action') == RETOPOLOGY_FINALIZE_ALL_ACTION
                            and indices == [0]
                            and len(value.get('catalog_before') or []) == 1
                            and len(value.get('catalog_after') or []) == 1
                        )
                    )
                )
                completed = (
                    scope_matches
                    and value.get('conversion_started') is True
                    and value.get('conversion_completed') is True
                    and (whole_document or value.get('nonselected_metadata_unchanged') is True)
                    and bool(indices)
                    and len(conversions) == (1 if whole_document else len(indices))
                    and len(value.get('pattern_mapping', [])) == len(indices)
                    and all(
                        row.get('conversion_completed') is True and row.get('reason_code') is None
                        for row in conversions
                    )
                )
            else:
                completed = value.get('document_patterns_unchanged') is True
    changed = type(value) is dict and (
        value.get('apply_started') or value.get('conversion_started')
    )
    return {
        'matched': completed,
        'changed': bool(changed),
        'inspection_completed': completed and value.get('inspect_only') is True,
        'observation': value,
        'artifacts': [],
    }
