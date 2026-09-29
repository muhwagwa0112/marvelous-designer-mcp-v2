"""Explicit registered-recovery operator phase; raw-only guards remain untouched.

Asset paths come from authenticated registration/commands. Core prepare/recover repeats
content verification; this audit guard is an additional IO/child allowlist, not authority.
"""

import hashlib
import importlib.machinery
import os
import subprocess
import sys
from pathlib import Path


def _build_registered_guards(
    *,
    phase,
    session,
    client,
    ownership,
    registration_ref,
    expected_python,
    expected_package_root,
    verification_ref=None,
    prefix_request_id=None,
    prefix_control_ref=None,
    prefix_observation_ref=None,
):
    import marvd_mcp
    from marvd_mcp.atomic import canonical_json_bytes
    from marvd_mcp.broker.checkpoint_authority import authenticated_history, pin, require
    from marvd_mcp.broker.registered_recovery_evidence import READS, REPLACE, read_registered_ref
    from marvd_mcp.native_runtime import NativeBridge, NativeSession

    require(
        Path(sys.executable).resolve() == Path(expected_python).resolve(),
        'REGISTERED_ORIGINAL_PYTHON_REQUIRED',
    )
    package = Path(marvd_mcp.__file__).resolve().parent
    require(
        package == Path(expected_package_root).resolve(), 'REGISTERED_ORIGINAL_PACKAGE_REQUIRED'
    )
    value = read_registered_ref(
        registration_ref,
        client.secret,
        ownership.store.root / 'fixture-checkpoints',
        'fixture_checkpoint_registered_before_mutation',
    )['value']
    require(
        value['instance'] == session.instance.to_dict()
        and value['config_sha256'] == session.bridge.config_sha256,
        'REGISTERED_OPERATOR_CONTEXT_MISMATCH',
    )
    if prefix_request_id is not None:
        from marvd_mcp.broker.registered_prefix_recovery import _history, _proof

        _proof(
            session,
            client,
            ownership,
            registration_ref,
            prefix_request_id,
            prefix_control_ref,
            prefix_observation_ref,
        )
        history, _ = _history(client, prefix_request_id, control_ref=prefix_control_ref)
    else:
        history = authenticated_history(client)
    require(
        [pin(r) for r in history[: len(value['original_receipts'])]] == value['original_receipts'],
        'REGISTERED_OPERATOR_HISTORY_CHANGED',
    )
    terminal_mode = verification_ref is not None
    if terminal_mode:
        verified = read_registered_ref(
            verification_ref,
            client.secret,
            ownership.store.root / 'registered-recovery',
            'registered_restoration_verified',
        )['value']
        auth = read_registered_ref(
            verified['authority_ref'],
            client.secret,
            ownership.store.root / 'registered-recovery',
            'registered_restore_authority',
        )['value']
        require(
            auth['registration_ref'] == registration_ref,
            'REGISTERED_TERMINAL_REGISTRATION_MISMATCH',
        )
        stopped = [
            r for r in history if r['receipt']['request_id'] == auth['proof']['failed_request_id']
        ]
        require(len(stopped) == 1, 'REGISTERED_TERMINAL_ORIGINAL_STOP_MISSING')
        stop = stopped[0]
    else:
        stop = history[-1]
    catalog = value['checkpoint']['fabric_catalog']
    cp = value['checkpoint']
    expected_inputs = [
        {'path': cp['path'], 'sha256': cp['sha256'], 'basis': 'signed_checkpoint'},
        *[
            {'path': e['path'], 'sha256': e['sha256'], 'basis': 'signed_registration_and_export'}
            for e in catalog['entries']
        ],
        {
            'path': str(Path(catalog['directory']) / 'capture.json'),
            'sha256': hashlib.sha256(canonical_json_bytes(catalog)).hexdigest(),
            'basis': 'canonical_capture_bound_by_signed_registration',
        },
    ]
    if prefix_request_id is None:
        op = stop['command']['operation']
        require(
            op['capability_id'] == REPLACE
            and stop['receipt']['job_id'] == value['job_context']['job_id'],
            'REGISTERED_OPERATOR_STOP_SCOPE_REQUIRED',
        )
        guard = op['kwargs'].get('__marvd_guard_v3') or {}
        expectation = guard.get('fabric_source_expectation') or {}
        expected_inputs += [
            {
                'path': op['args'][1],
                'sha256': guard['fabric_source_sha256'],
                'basis': 'original_signed_replace_input',
            },
            {**expectation['capture_ref'], 'basis': 'original_signed_expected_input_ref'},
        ]
    allowed = {os.path.normcase(str(Path(r['path']).resolve())) for r in expected_inputs}
    catalog_paths = {os.path.normcase(str(Path(e['path']).resolve())) for e in catalog['entries']}
    names = {e['name'] for e in catalog['entries']}
    cwd = Path.cwd().resolve()
    expected_argv = [sys.executable, '-m', 'marvd_mcp.ui_worker', '--worker']
    expected_commandline = subprocess.list2cmdline(expected_argv)

    def child_resolution():
        require(Path.cwd().resolve() == cwd, 'REGISTERED_CHILD_CWD_CHANGED')
        require(
            all(
                not os.environ.get(name) for name in ('PYTHONPATH', 'PYTHONHOME', 'PYTHONUSERBASE')
            ),
            'REGISTERED_CHILD_IMPORT_ENV_UNRESOLVED',
        )
        for name in (
            'marvd_mcp',
            'marvd_mcp.py',
            'marvd_mcp.pyc',
            'marvd_mcp.pyd',
            'sitecustomize.py',
            'usercustomize.py',
        ):
            require(not (cwd / name).exists(), 'REGISTERED_CHILD_CWD_SHADOW')
        # The child has no -I. Predict with its cwd prepended, never call this an observed child.
        spec = importlib.machinery.PathFinder.find_spec('marvd_mcp', [str(cwd), *sys.path])
        require(
            spec is not None and Path(spec.origin).resolve() == Path(marvd_mcp.__file__).resolve(),
            'REGISTERED_CHILD_PACKAGE_RESOLUTION_MISMATCH',
        )
        worker = importlib.machinery.PathFinder.find_spec(
            'marvd_mcp.ui_worker', spec.submodule_search_locations
        )
        require(
            worker is not None and Path(worker.origin).resolve() == package / 'ui_worker.py',
            'REGISTERED_CHILD_WORKER_RESOLUTION_MISMATCH',
        )
        return {
            'predicted_package': spec.origin,
            'predicted_worker': worker.origin,
            'actual_child_observed': False,
        }

    provenance = {
        'parent_python': sys.executable,
        'parent_isolated': bool(sys.flags.isolated),
        'parent_package': str(package),
        'parent_worker_sha256': hashlib.sha256((package / 'ui_worker.py').read_bytes()).hexdigest(),
        'child_argv': expected_argv,
        'child_has_I': False,
        'child_cwd': str(cwd),
        'expected_inputs': expected_inputs,
        'input_hashes_verified_by_core_prepare': False,
        'actual_child_observed': False,
    }
    # Preparation is permitted even if child provenance has not yet been established;
    # subprocess admission repeats these checks before the sole reviewed worker route.
    try:
        provenance['child_resolution_prediction'] = child_resolution()
    except ValueError as error:
        provenance['child_resolution_blocker'] = str(error)
    prepare_phase = 'prepare_registered_terminal' if terminal_mode else 'prepare_registered'
    execution_phase = 'registered_terminal_read' if terminal_mode else 'recover_registered'
    if prefix_request_id is not None:
        prepare_phase = 'prepare_registered_prefix'
        execution_phase = 'recover_registered_prefix'
    read_phases = {prepare_phase, execution_phase} | (
        {'registered_close'} if terminal_mode else set()
    )
    if prefix_request_id is not None:
        read_phases.add('cancel_registered_prefix')

    def audit(event, args):
        if event == 'open' and args and isinstance(args[0], (str, bytes, os.PathLike)):
            path = Path(os.fsdecode(os.fspath(args[0])))
            key = os.path.normcase(str(path.resolve()))
            protected = (
                path.suffix.lower() == '.zfab'
                or path.name.lower().startswith('capture')
                and path.suffix.lower() == '.json'
                or key in allowed
            )
            if protected:
                require(
                    phase.get('name') in read_phases and key in allowed,
                    'UNREGISTERED_RECOVERY_INPUT_FORBIDDEN',
                )
                mode = args[1] if len(args) > 1 else None
                flags = args[2] if len(args) > 2 else 0
                require(
                    (mode is None or mode in {'r', 'rb'})
                    and not (flags or 0)
                    & (os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_TRUNC | os.O_CREAT),
                    'REGISTERED_INPUT_WRITE_FORBIDDEN',
                )
        if event in {'os.system', 'os.exec', 'os.posix_spawn'}:
            raise RuntimeError('REGISTERED_SHELL_FORBIDDEN')
        if event == 'subprocess.Popen':
            require(
                len(args) == 4 and phase.get('name') == execution_phase,
                'REGISTERED_CHILD_OUTSIDE_RECOVERY',
            )
            executable, argv, child_cwd, env = args
            require(
                executable in (None, sys.executable) and child_cwd is None and env is None,
                'REGISTERED_CHILD_CONTEXT_OVERRIDE',
            )
            require(
                argv == expected_commandline
                if type(argv) is str
                else type(argv) in (list, tuple) and list(argv) == expected_argv,
                'REGISTERED_UNREVIEWED_CHILD',
            )
            child_resolution()

    call_code = NativeSession.call.__code__
    restore_code = NativeSession.restore.__code__
    forbidden = (
        NativeBridge.session.__code__,
        NativeSession.checkpoint.__code__,
        NativeSession.save_copy.__code__,
    )
    restores = 0
    read_position = 0
    if terminal_mode:
        from marvd_mcp.broker.terminal_inspection import _operations

        terminal_operations = _operations()
        forbidden = (*forbidden, restore_code)

    def profile(frame, event, arg):
        nonlocal restores, read_position
        if event != 'call':
            return
        code = frame.f_code
        if code in forbidden:
            raise RuntimeError('REGISTERED_BOOTSTRAP_OR_UNPLANNED_WRITE_FORBIDDEN')
        if code is restore_code:
            require(
                phase.get('name') == execution_phase and restores == 0,
                'REGISTERED_RESTORE_REPLAY_FORBIDDEN',
            )
            checkpoint = frame.f_locals['checkpoint']
            require(
                checkpoint['path'] == cp['path']
                and checkpoint['sha256'] == cp['sha256']
                and checkpoint.get('fabric_catalog') == catalog,
                'REGISTERED_FULL_CHECKPOINT_REQUIRED',
            )
            restores += 1
        if code is call_code:
            require(phase.get('name') == execution_phase, 'REGISTERED_SDK_OUTSIDE_RECOVERY')
            operation = frame.f_locals['operation']
            cap = operation['capability_id']
            if terminal_mode:
                require(
                    read_position < len(terminal_operations)
                    and operation == terminal_operations[read_position],
                    'REGISTERED_TERMINAL_EXTRA_OR_UNREVIEWED_READ',
                )
                read_position += 1
            if cap in READS:
                require(
                    session.bridge.bindings[cap]['effects'] == ['scene_read'],
                    'REGISTERED_READ_CONTRACT_CHANGED',
                )
            elif cap == 'api.import_api.ImportZprjW':
                from marvd_mcp.adapters.project import compile_open_project

                require(
                    restores == 1 and operation == compile_open_project(cp['path']),
                    'REGISTERED_IMPORT_OUTSIDE_CHECKPOINT',
                )
            elif cap == 'api.fabric_api.AddFabric':
                require(
                    restores == 1
                    and len(operation['args']) == 1
                    and os.path.normcase(str(Path(operation['args'][0]).resolve()))
                    in catalog_paths,
                    'REGISTERED_ADD_OUTSIDE_CATALOG',
                )
            elif cap == 'api.fabric_api.SetFabricNameW':
                require(
                    restores == 1 and len(operation['args']) == 2 and operation['args'][1] in names,
                    'REGISTERED_NAME_OUTSIDE_CATALOG',
                )
            else:
                raise RuntimeError('REGISTERED_UNPLANNED_SDK_OPERATION')

    return audit, profile, provenance


def build_registered_phase_guards(
    *, phase, session, client, ownership, registration_ref, expected_python, expected_package_root
):
    return _build_registered_guards(
        phase=phase,
        session=session,
        client=client,
        ownership=ownership,
        registration_ref=registration_ref,
        expected_python=expected_python,
        expected_package_root=expected_package_root,
    )


def build_registered_terminal_guards(
    *,
    phase,
    session,
    client,
    ownership,
    registration_ref,
    registered_verification_ref,
    expected_python,
    expected_package_root,
):
    """Separate exact-five terminal phase: reads captured inputs but never allows restore again."""
    return _build_registered_guards(
        phase=phase,
        session=session,
        client=client,
        ownership=ownership,
        registration_ref=registration_ref,
        expected_python=expected_python,
        expected_package_root=expected_package_root,
        verification_ref=registered_verification_ref,
    )


def build_registered_prefix_guards(
    *,
    phase,
    session,
    client,
    ownership,
    registration_ref,
    request_id,
    expected_python,
    expected_package_root,
    host_control_ref=None,
):
    """Named six-write prefix phase; no fictional Replace call or legacy raw asset exception."""
    return _build_registered_guards(
        phase=phase,
        session=session,
        client=client,
        ownership=ownership,
        registration_ref=registration_ref,
        expected_python=expected_python,
        expected_package_root=expected_package_root,
        prefix_request_id=request_id,
        prefix_control_ref=host_control_ref,
    )


def build_registered_prefix_material_guards(
    *,
    phase,
    session,
    client,
    ownership,
    registration_ref,
    request_id,
    host_control_ref,
    expected_python,
    expected_package_root,
):
    """Independent acquisition phase: original signed inputs, exactly five reads, no restore."""
    from marvd_mcp.broker.prefix_material_observation import operations
    from marvd_mcp.native_runtime import NativeBridge, NativeSession

    class ReadPhase:
        def get(self, key, default=None):
            if key == 'name':
                return (
                    'recover_registered_prefix'
                    if phase.get('name') == 'observe_prefix_material'
                    else 'prepare_registered_prefix'
                )
            return default

    audit, _, provenance = build_registered_prefix_guards(
        phase=ReadPhase(),
        session=session,
        client=client,
        ownership=ownership,
        registration_ref=registration_ref,
        request_id=request_id,
        host_control_ref=host_control_ref,
        expected_python=expected_python,
        expected_package_root=expected_package_root,
    )
    expected = operations()
    position = 0
    call_code = NativeSession.call.__code__
    forbidden = (
        NativeBridge.session.__code__,
        NativeSession.restore.__code__,
        NativeSession.checkpoint.__code__,
        NativeSession.save_copy.__code__,
    )

    def profile(frame, event, arg):
        nonlocal position
        if event != 'call':
            return
        if frame.f_code in forbidden:
            raise RuntimeError('PREFIX_MATERIAL_BOOTSTRAP_OR_MUTATION_FORBIDDEN')
        if frame.f_code is call_code:
            if (
                phase.get('name') != 'observe_prefix_material'
                or position >= len(expected)
                or frame.f_locals.get('operation') != expected[position]
            ):
                raise RuntimeError('PREFIX_MATERIAL_UNREVIEWED_OR_EXTRA_SDK_CALL')
            position += 1

    return (
        audit,
        profile,
        {
            **provenance,
            'phase': 'independent_prefix_material_acquisition',
            'restore_allowed': False,
            'sdk_read_budget': 5,
        },
    )


def build_preserved_prefix_guards(
    *,
    phase,
    session,
    client,
    ownership,
    registration_ref,
    request_id,
    host_control_ref,
    observation_ref,
    expected_python,
    expected_package_root,
):
    """One explicit preservation checkpoint, then one original restore. No old guard disabled."""
    from uuid import UUID

    from marvd_mcp.adapters.project import compile_open_project
    from marvd_mcp.broker.checkpoint_authority import require
    from marvd_mcp.broker.preserved_prefix_recovery import prepare_preserving_prefix_recovery
    from marvd_mcp.broker.registered_recovery_evidence import READS
    from marvd_mcp.native_runtime import NativeBridge, NativeSession

    prepared = prepare_preserving_prefix_recovery(
        session=session,
        client=client,
        ownership=ownership,
        registration_ref=registration_ref,
        host_control_ref=host_control_ref,
        observation_ref=observation_ref,
    )
    cp = prepared['proof']['checkpoint']

    class PreservationPhase:
        def get(self, key, default=None):
            if key == 'name':
                return (
                    'recover_registered_prefix'
                    if phase.get('name') == 'preserve_restore_prefix'
                    else 'prepare_registered_prefix'
                )
            return default

    base_audit, _, provenance = _build_registered_guards(
        phase=PreservationPhase(),
        session=session,
        client=client,
        ownership=ownership,
        registration_ref=registration_ref,
        expected_python=expected_python,
        expected_package_root=expected_package_root,
        prefix_request_id=request_id,
        prefix_control_ref=host_control_ref,
        prefix_observation_ref=observation_ref,
    )
    catalog_root = (session.bridge.output_roots[0] / 'checkpoint-fabrics').resolve()
    project_root = (session.bridge.root / 'checkpoints').resolve()
    existing_dirs = (
        {p.resolve() for p in catalog_root.iterdir()} if catalog_root.exists() else set()
    )
    existing_projects = {p.resolve() for p in project_root.glob('*.zprj')}
    backup_id = None
    checkpoints = 0
    restores = 0

    def new_backup_path(path):
        nonlocal backup_id
        p = Path(path).resolve()
        if p.parent.parent == catalog_root:
            directory = p.parent
            if directory in existing_dirs:
                return False
            key = directory.name
        elif p.parent == project_root and p.suffix.lower() == '.zprj':
            if p in existing_projects:
                return False
            key = p.stem
        else:
            return False
        try:
            UUID(key)
        except ValueError:
            return False
        if backup_id is None:
            backup_id = key
        return key == backup_id

    def audit(event, args):
        if event == 'open' and args and isinstance(args[0], (str, bytes, os.PathLike)):
            p = Path(os.fsdecode(os.fspath(args[0])))
            if (
                phase.get('name') == 'preserve_restore_prefix'
                and checkpoints == 1
                and new_backup_path(p)
            ):
                return
        base_audit(event, args)

    call_code = NativeSession.call.__code__

    def profile(frame, event, arg):
        nonlocal checkpoints, restores
        if event != 'call':
            return
        code = frame.f_code
        if code in (NativeBridge.session.__code__, NativeSession.save_copy.__code__):
            raise RuntimeError('PRESERVATION_BOOTSTRAP_OR_EXTRA_SAVE_FORBIDDEN')
        if code is NativeSession.checkpoint.__code__:
            require(
                phase.get('name') == 'preserve_restore_prefix'
                and checkpoints == 0
                and restores == 0,
                'PRESERVATION_CHECKPOINT_REPLAY',
            )
            checkpoints += 1
        if code is NativeSession.restore.__code__:
            value = frame.f_locals['checkpoint']
            require(
                phase.get('name') == 'preserve_restore_prefix'
                and checkpoints == 1
                and restores == 0
                and value['path'] == cp['path']
                and value['sha256'] == cp['sha256']
                and value.get('fabric_catalog') == cp['fabric_catalog'],
                'PRESERVATION_ONLY_ORIGINAL_RESTORE',
            )
            restores += 1
        if code is call_code:
            require(
                phase.get('name') == 'preserve_restore_prefix', 'PRESERVATION_SDK_OUTSIDE_PHASE'
            )
            op = frame.f_locals['operation']
            cap = op['capability_id']
            if cap in READS:
                require(
                    session.bridge.bindings[cap]['effects'] == ['scene_read'],
                    'PRESERVATION_READ_CONTRACT',
                )
            elif cap == 'api.fabric_api.ExportZFabW':
                require(
                    checkpoints == 1
                    and restores == 0
                    and op['args'][1] == 0
                    and new_backup_path(op['args'][0])
                    and Path(op['args'][0]).name == '0.zfab'
                    and not Path(op['args'][0]).exists(),
                    'PRESERVATION_EXPORT_SCOPE',
                )
            elif cap == 'workflow.checkpoint':
                require(
                    checkpoints == 1
                    and restores == 0
                    and frame.f_locals.get('internal_checkpoint') is True
                    and new_backup_path(op['kwargs']['path'])
                    and not Path(op['kwargs']['path']).exists(),
                    'PRESERVATION_SAVE_SCOPE',
                )
            elif cap == 'api.import_api.ImportZprjW':
                require(
                    restores == 1 and op == compile_open_project(cp['path']),
                    'PRESERVATION_IMPORT_SCOPE',
                )
            elif cap == 'api.fabric_api.AddFabric':
                require(
                    restores == 1
                    and op['args'] in [[e['path']] for e in cp['fabric_catalog']['entries']],
                    'PRESERVATION_SUPPLEMENT_SCOPE',
                )
            elif cap == 'api.fabric_api.SetFabricNameW':
                require(
                    restores == 1
                    and len(op['args']) == 2
                    and op['args'][1] in {e['name'] for e in cp['fabric_catalog']['entries']},
                    'PRESERVATION_NAME_SCOPE',
                )
            else:
                raise RuntimeError('PRESERVATION_UNPLANNED_SDK_OPERATION')

    return (
        audit,
        profile,
        {
            **provenance,
            'purpose': prepared['purpose'],
            'backup_reopen_allowed': False,
            'preserved_catalog_root': str(catalog_root),
            'preserved_project_root': str(project_root),
        },
    )
