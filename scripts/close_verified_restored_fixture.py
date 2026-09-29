"""Normal close of this run's verified restored disposable fixture; never global trust.

One WM_CLOSE, no SDK, no prompt response, no force. Generic teardown remains unchanged.
"""

import hashlib
import os
import re
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from marvd_mcp.broker.checkpoint_authority import persist_envelope, require
from marvd_mcp.broker.fixture_recovery import _final_history, _recorded_cancellation
from marvd_mcp.broker.raw_restore_verification import verify_recorded_raw_restoration
from marvd_mcp.shared.codec import digest, loads, verify
from marvd_mcp.shared.fence import InstanceGuard

if __package__:
    from . import native_driver_teardown as teardown
    from .native_driver_broker import ServiceAcquisition
    from .native_driver_installation import rollback_registration
else:
    import native_driver_teardown as teardown
    from native_driver_broker import ServiceAcquisition
    from native_driver_installation import rollback_registration

PURPOSE = 'close verified task-owned restored disposable fixture'


def _ref_value(ref):
    raw = Path(ref['path']).read_bytes()
    require(
        len(raw) == ref['size'] and hashlib.sha256(raw).hexdigest() == ref['sha256'],
        'CLOSE_INPUT_REFERENCE_CHANGED',
    )
    return loads(raw)


def _state_fingerprint(session, ownership):
    """Union guard plus exact row fingerprints, including preserved failed and revoked history."""
    result = {}
    for name, path, tables in (
        (
            'native',
            session.bridge.database.path,
            (
                'requests',
                'actions',
                'journal',
                'writers',
                'commands_v4',
                'permits_v4',
                'receipts_v4',
                'execution_events_v4',
            ),
        ),
        (
            'broker',
            ownership.store.path,
            (
                'jobs',
                'ownership',
                'ownership_events',
                'permits',
                'events',
                'resolutions',
                'document_sessions',
            ),
        ),
    ):
        with sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True) as db:
            db.row_factory = sqlite3.Row
            db.execute('BEGIN')
            records = {}
            for table in tables:
                rows = db.execute('SELECT * FROM ' + table + ' ORDER BY rowid').fetchall()
                records[table] = [
                    {
                        k: (
                            {'bytes_sha256': hashlib.sha256(v).hexdigest()}
                            if isinstance(v, bytes)
                            else v
                        )
                        for k, v in dict(row).items()
                    }
                    for row in rows
                ]
            if name == 'native':
                require(
                    all(not records[t] for t in ('requests', 'actions', 'journal', 'writers')),
                    'CLOSE_LEGACY_OR_WRITER_PENDING',
                )
            else:
                require(not records['permits'], 'CLOSE_LEGACY_PERMITS_PRESENT')
                require(
                    len(records['ownership']) == 1
                    and records['ownership'][0]['instance_key'] == session.instance.key
                    and records['ownership'][0]['native_state'] == 'idle'
                    and records['ownership'][0]['workflow_job_id'] is None,
                    'CLOSE_OWNERSHIP_NOT_IDLE_OR_FOREIGN',
                )
                require(
                    all(
                        r['state'] in {'completed', 'failed', 'unknown', 'cancelled'}
                        for r in records['jobs']
                    ),
                    'CLOSE_JOB_PENDING',
                )
            result[name] = digest(records)
    return result


def _fresh_window(launch, checkpoint_path, terminal=None):
    import win32con
    import win32gui
    import win32process

    hwnd = launch['_abort_main_hwnd']
    pid = launch['pid']
    stem = Path(checkpoint_path).stem
    title = win32gui.GetWindowText(hwnd)
    pattern = (
        rf'(?:Marvelous Designer(?: Personal)? - )?{re.escape(stem)}(?:\.zprj)?'
        r'(?: - Marvelous Designer(?: Personal)?)?'
    )
    if terminal is None:
        require(re.fullmatch(pattern, title) is not None, 'CLOSE_MAIN_TITLE_NOT_EXACT_CHECKPOINT')
    else:
        from marvd_mcp.broker.terminal_inspection import _ValidatedTerminalAdmission

        require(
            type(terminal) is _ValidatedTerminalAdmission, 'CLOSE_TYPED_TERMINAL_ADMISSION_REQUIRED'
        )
        # Generic application caption proves only UI readiness. The independently
        # authenticated terminal read, not this caption, supplies document freshness.
        require(
            title == 'Marvelous Designer Personal' or re.fullmatch(pattern, title) is not None,
            'CLOSE_APPLICATION_WINDOW_TITLE_CHANGED',
        )
    require(
        win32gui.IsWindow(hwnd)
        and win32gui.IsWindowVisible(hwnd)
        and win32gui.IsWindowEnabled(hwnd)
        and not win32gui.GetWindow(hwnd, win32con.GW_OWNER)
        and win32gui.GetAncestor(hwnd, win32con.GA_ROOT) == hwnd
        and win32process.GetWindowThreadProcessId(hwnd)[1] == pid,
        'CLOSE_MAIN_WINDOW_NOT_OWNED_READY',
    )
    roots = []
    dialogs = []

    def visit(other, _):
        if (
            not win32gui.IsWindowVisible(other)
            or win32process.GetWindowThreadProcessId(other)[1] != pid
        ):
            return
        if win32gui.GetWindow(other, win32con.GW_OWNER) or win32gui.GetClassName(other) == '#32770':
            dialogs.append(other)
        elif win32gui.GetAncestor(other, win32con.GA_ROOT) == other:
            roots.append(other)

    win32gui.EnumWindows(visit, None)
    require(roots == [hwnd] and not dialogs, 'CLOSE_ADDITIONAL_ROOT_OR_MODAL')
    return {
        'hwnd': hwnd,
        'title': title,
        'checkpoint_stem': stem,
        'visible_enabled_unique_root': True,
        'modal_present': False,
    }


def _normal_close(launch):
    # The existing driver primitive repeats current PID/create/exe/root/modal checks and
    # posts exactly one WM_CLOSE. It does not save, discard, terminate or answer a dialog.
    if __package__:
        from .run_native_host_cases import _abort_close_owned_main_window
    else:
        from run_native_host_cases import _abort_close_owned_main_window
    if '_terminal_expires_at' in launch:
        require(time.time() <= launch['_terminal_expires_at'], 'TERMINAL_FRESHNESS_EXPIRED')
    return _abort_close_owned_main_window(launch)


class _CloseAdmission:
    """Internal result of fresh verification, never constructed from a JSON pass token."""

    def __init__(self, launch, install, anchors, restoration, state, service, terminal=None):
        self.launch, self.install, self.anchors = launch, install, anchors
        self.restoration, self.state, self.service = restoration, state, service
        self.terminal = terminal


def _admit(
    *,
    run_root,
    run_id,
    session,
    client,
    ownership,
    verification_ref,
    verification_inputs,
    terminal_ref=None,
):
    baseline = _ref_value(verification_ref)
    launch, install, anchors = teardown._abort_anchors(run_root, run_id, client, ownership)
    terminal = None
    if terminal_ref is not None:
        from marvd_mcp.broker.terminal_inspection import verify_terminal_inspection

        terminal = verify_terminal_inspection(
            session=session, client=client, ownership=ownership, terminal_ref=terminal_ref
        )
        require(
            terminal.verification_inputs == verification_inputs,
            'CLOSE_TERMINAL_VERIFICATION_INPUTS_CHANGED',
        )
        current = terminal.restoration
    else:
        current = verify_recorded_raw_restoration(
            session=session, client=client, ownership=ownership, **verification_inputs
        )
    registered = current.get('restoration_kind') == 'registered_fixture_checkpoint'
    saved = current.get('baseline_kind') == 'owned_saved_artifact'
    preserved = current.get('baseline_kind') == 'preserved_prefix_recovery'
    if preserved:
        require(
            terminal is not None
            and current['status'] == 'verified_preserved_prefix_recovery'
            and verification_inputs == {'preserved_prefix_ref': verification_ref}
            and current['verification_ref'] == verification_ref
            and baseline.get('kind') == 'preserved_prefix_recovery_verified',
            'CLOSE_PRESERVED_PREFIX_BASELINE_REQUIRED',
        )
    elif saved:
        require(
            terminal is not None
            and current['status'] == 'verified_owned_saved_artifact'
            and verification_inputs == {'saved_artifact_ref': verification_ref}
            and current['saved_artifact_ref'] == verification_ref
            and baseline.get('kind') == 'owned_saved_artifact_baseline',
            'CLOSE_SAVED_BASELINE_REQUIRED',
        )
    elif registered:
        require(
            terminal is not None
            and current['status'] == 'verified_registered_restoration'
            and verification_inputs == {'registered_verification_ref': verification_ref}
            and current['verification_ref'] == verification_ref,
            'CLOSE_REGISTERED_VERIFICATION_REQUIRED',
        )
        require(
            baseline.get('kind') == 'registered_restoration_verified'
            and baseline['value']['new_receipts'] == current['new_receipts'],
            'CLOSE_REGISTERED_BASELINE_CHANGED',
        )
    else:
        require(
            current['status'] == 'verified_observed_restoration', 'CLOSE_RESTORATION_NOT_VERIFIED'
        )
    # The earlier report is only a pinned freshness boundary. All authority is recomputed above.
    for key in (
        ()
        if registered or saved or preserved
        else (
            'native_receipts',
            'host_revoked_controls',
            'readback_ref',
            'authority_ref',
            'current_instance',
        )
    ):
        observed = current[key]
        if terminal is not None and key == 'native_receipts':
            observed = observed[: -5 * len(terminal.history_context.job_ids)]
        require(observed == baseline[key], 'CLOSE_HISTORY_CHANGED_SINCE_VERIFICATION:' + key)
    service = ServiceAcquisition(run_root, run_id)
    require(service.recorded() is not None, 'CLOSE_ORIGINAL_SERVICE_ACQUISITION_REQUIRED')
    return _CloseAdmission(
        launch, install, anchors, current, _state_fingerprint(session, ownership), service, terminal
    )


def _close_verified_restored_fixture(
    *,
    run_root,
    run_id,
    session,
    client,
    ownership,
    verification_ref,
    verification_inputs,
    _terminal_ref=None,
):
    """Close-only new admission; global document trust and historical jobs are never edited."""
    import psutil

    guard = InstanceGuard.for_instance(session.instance.to_dict(), timeout_ms=0)
    acquired = guard.acquire()
    require(acquired.acquired, 'CLOSE_INSTANCE_GUARD_BUSY')
    posted = False
    broker = None
    durations = {}
    total_started = time.perf_counter()
    purpose = PURPOSE
    try:
        require(not acquired.abandoned, 'CLOSE_ABANDONED_GUARD')
        with _timed(durations, 'first_admit'):
            admission = _admit(
                run_root=run_root,
                run_id=run_id,
                session=session,
                client=client,
                ownership=ownership,
                verification_ref=verification_ref,
                verification_inputs=verification_inputs,
                terminal_ref=_terminal_ref,
            )
        if admission.restoration.get('baseline_kind') == 'owned_saved_artifact':
            purpose = 'close verified task-owned saved artifact'
        elif admission.restoration.get('baseline_kind') == 'preserved_prefix_recovery':
            purpose = 'close task-owned original restored with interrupted artifacts retained'
        if _terminal_ref is not None:
            _consume_terminal_close_attempt(ownership, client, _terminal_ref, run_id)
        with _timed(durations, 'first_ui'):
            _fresh_window(
                admission.launch, _checkpoint_path(admission.restoration), admission.terminal
            )
        with _timed(durations, 'service_lineage'):
            owners = admission.service.cleanup_owners()
        with _timed(durations, 'broker_shutdown'):
            broker = teardown.shutdown_run_broker(admission.install['authority_root'], owners)
            teardown._require_broker_absent(admission.install['authority_root'])
        with _timed(durations, 'second_admit'):
            fresh = _admit(
                run_root=run_root,
                run_id=run_id,
                session=session,
                client=client,
                ownership=ownership,
                verification_ref=verification_ref,
                verification_inputs=verification_inputs,
                terminal_ref=_terminal_ref,
            )
        require(
            fresh.anchors == admission.anchors and fresh.state == admission.state,
            'CLOSE_STATE_CHANGED_DURING_SHUTDOWN',
        )
        with _timed(durations, 'second_ui'):
            window = _fresh_window(
                fresh.launch, _checkpoint_path(fresh.restoration), fresh.terminal
            )
        process = psutil.Process(fresh.launch['pid'])
        target = dict(fresh.launch)
        if fresh.terminal is not None:
            target['_terminal_expires_at'] = fresh.terminal.expires_at
        with _timed(durations, 'normal_close_post'):
            if fresh.terminal is not None:
                require(time.time() <= fresh.terminal.expires_at, 'TERMINAL_FRESHNESS_EXPIRED')
            _normal_close(target)
            posted = True
        try:
            with _timed(durations, 'normal_exit_wait'):
                process.wait(timeout=15)
        except psutil.TimeoutExpired:
            raise ValueError('CLOSE_PROMPT_OR_PROCESS_DID_NOT_EXIT') from None
        require(not psutil.pid_exists(fresh.launch['pid']), 'CLOSE_PID_STILL_PRESENT_OR_REUSED')
        teardown._require_broker_absent(fresh.install['authority_root'])
        require(
            _state_fingerprint(session, ownership) == fresh.state,
            'CLOSE_HISTORY_CHANGED_DURING_EXIT',
        )
        # Reauthenticate every native receipt and both controls once more after normal exit.
        with _timed(durations, 'post_exit_history'):
            _recheck_history(
                client, ownership, fresh.restoration, session=session, terminal_ref=_terminal_ref
            )
        value = {
            'purpose': purpose,
            'status': 'closed_normally',
            'run_root': str(Path(run_root).resolve()),
            'run_id': run_id,
            'instance': session.instance.to_dict(),
            'launch': fresh.launch,
            'installation': fresh.install,
            'anchors': fresh.anchors,
            'state_fingerprint': fresh.state,
            'restoration': fresh.restoration,
            'verification_ref': verification_ref,
            'verification_inputs': verification_inputs,
            'terminal_ref': _terminal_ref,
            'window_before_close': window,
            'broker': broker,
            'normal_close_posts': 1,
            'document_trust_unchanged': True,
            'historical_jobs_unchanged': True,
            'host_phase_seconds': dict(durations),
            'timing_is_native_evidence': False,
            'source_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        }
        ref = persist_envelope(
            ownership.store.root / 'fixture-recovery',
            'verified_disposable_fixture_closed',
            value,
            client.secret,
        )
        return {
            'status': 'closed_normally',
            'close_ref': ref,
            'registration_retained': True,
            'purpose': purpose,
            'host_phase_seconds': dict(durations),
            'host_total_seconds': time.perf_counter() - total_started,
        }
    except Exception as error:
        return {
            'status': 'residual',
            'reason_code': str(error),
            'normal_close_posted': posted,
            'broker': broker,
            'registration_retained': True,
            'document_trust_unchanged': True,
            'purpose': purpose,
            'host_phase_seconds': dict(durations),
            'host_total_seconds': time.perf_counter() - total_started,
            'timing_is_native_evidence': False,
        }
    finally:
        guard.release()


def _recheck_history(client, ownership, restoration, *, session=None, terminal_ref=None):
    if restoration.get('baseline_kind') == 'preserved_prefix_recovery':
        from marvd_mcp.broker.preserved_prefix_recovery import _verify_preserved_records
        from marvd_mcp.broker.terminal_inspection import terminal_history_context

        hc, _, _ = terminal_history_context(
            session=session,
            client=client,
            ownership=ownership,
            terminal_ref=terminal_ref,
            require_fresh=False,
        )
        current = _verify_preserved_records(
            session=session,
            client=client,
            ownership=ownership,
            verification_ref=restoration['verification_ref'],
            _terminal_context=hc,
        )
        require(current == restoration, 'CLOSE_PRESERVED_PREFIX_HISTORY_CHANGED')
        return
    if restoration.get('baseline_kind') == 'owned_saved_artifact':
        from marvd_mcp.broker.saved_artifact_close import verify_saved_artifact
        from marvd_mcp.broker.terminal_inspection import terminal_history_context

        hc, _, _ = terminal_history_context(
            session=session,
            client=client,
            ownership=ownership,
            terminal_ref=terminal_ref,
            require_fresh=False,
        )
        current = verify_saved_artifact(
            session=session,
            client=client,
            ownership=ownership,
            saved_artifact_ref=restoration['saved_artifact_ref'],
            _terminal_context=hc,
        )
        require(current == restoration, 'CLOSE_SAVED_HISTORY_CHANGED')
        return
    if restoration.get('restoration_kind') == 'registered_fixture_checkpoint':
        from marvd_mcp.broker.checkpoint_authority import authenticated_history, pin
        from marvd_mcp.broker.registered_recovery_evidence import read_registered_ref
        from marvd_mcp.broker.terminal_inspection import terminal_history_context
        from marvd_mcp.fabric_checkpoint import FabricCatalogCheckpoint

        require(
            session is not None and terminal_ref is not None, 'CLOSE_REGISTERED_TERMINAL_REQUIRED'
        )
        terminal_history_context(
            session=session,
            client=client,
            ownership=ownership,
            terminal_ref=terminal_ref,
            require_fresh=False,
        )
        require(
            [pin(r) for r in authenticated_history(client)] == restoration['native_receipts'],
            'CLOSE_REGISTERED_HISTORY_CHANGED',
        )
        value = read_registered_ref(
            restoration['verification_ref'],
            client.secret,
            ownership.store.root / 'registered-recovery',
            'registered_restoration_verified',
        )['value']
        registration = read_registered_ref(
            restoration['registration_ref'],
            client.secret,
            ownership.store.root / 'fixture-checkpoints',
            'fixture_checkpoint_registered_before_mutation',
        )['value']
        require(
            value['new_receipts'] == restoration['new_receipts']
            and registration['checkpoint'] == restoration['checkpoint'],
            'CLOSE_REGISTERED_BASELINE_CHANGED',
        )
        cp = registration['checkpoint']
        require(
            hashlib.sha256(Path(cp['path']).read_bytes()).hexdigest() == cp['sha256'],
            'CLOSE_CHECKPOINT_CHANGED',
        )
        FabricCatalogCheckpoint(session).validate(cp['fabric_catalog'])
        return
    refs = restoration['host_revoked_controls']
    require(len(refs) == 2, 'CLOSE_TWO_CONTROL_REFS_REQUIRED')
    first = _recorded_cancellation(client, ownership, refs[0])
    second = _recorded_cancellation(client, ownership, refs[1])
    authority = loads(Path(restoration['authority_ref']['path']).read_bytes())
    require(verify(authority, client.secret), 'CLOSE_AUTHORITY_SIGNATURE_CHANGED')
    hc = None
    if terminal_ref is not None:
        from marvd_mcp.broker.terminal_inspection import terminal_history_context

        hc, _, _ = terminal_history_context(
            session=session,
            client=client,
            ownership=ownership,
            terminal_ref=terminal_ref,
            require_fresh=False,
        )
    history, _ = _final_history(
        client, first, second, new_job_id=authority['value']['new_job_id'], _terminal_context=hc
    )
    from marvd_mcp.broker.checkpoint_authority import pin

    require(
        [pin(r) for r in history] == restoration['native_receipts'], 'CLOSE_NATIVE_HISTORY_CHANGED'
    )
    _ref_value(restoration['readback_ref'])
    _ref_value(restoration['authority_ref'])
    expected = restoration['saved_alias_expectation']
    require(
        hashlib.sha256(Path(expected['checkpoint_path']).read_bytes()).hexdigest()
        == expected['checkpoint_sha256'],
        'CLOSE_CHECKPOINT_CHANGED',
    )


def rollback_closed_verified_fixture(
    *, run_root, run_id, session, client, ownership, close_ref, private_root, settings_path
):
    """Only this run's existing hash-guarded plugin rollback, after authenticated normal exit."""
    import psutil

    guard = InstanceGuard.for_instance(session.instance.to_dict(), timeout_ms=0)
    acquired = guard.acquire()
    require(acquired.acquired, 'CLOSE_INSTANCE_GUARD_BUSY')
    try:
        require(not acquired.abandoned, 'CLOSE_ABANDONED_GUARD')
        envelope = _ref_value(close_ref)
        require(
            verify(envelope, client.secret)
            and envelope['kind'] == 'verified_disposable_fixture_closed',
            'CLOSE_SIGNED_EXIT_REQUIRED',
        )
        value = envelope['value']
        purpose = (
            'close verified task-owned saved artifact'
            if value['restoration'].get('baseline_kind') == 'owned_saved_artifact'
            else PURPOSE
        )
        if value['restoration'].get('baseline_kind') == 'preserved_prefix_recovery':
            purpose = 'close task-owned original restored with interrupted artifacts retained'
        require(
            value['purpose'] == purpose
            and value['status'] == 'closed_normally'
            and value['normal_close_posts'] == 1
            and value['run_root'] == str(Path(run_root).resolve())
            and value['run_id'] == run_id
            and value['instance'] == session.instance.to_dict(),
            'CLOSE_EXIT_SCOPE_MISMATCH',
        )
        require(not psutil.pid_exists(session.instance.pid), 'CLOSE_PID_STILL_PRESENT_OR_REUSED')
        launch, install, anchors = teardown._abort_anchors(run_root, run_id, client, ownership)
        require(
            launch == value['launch']
            and install == value['installation']
            and anchors == value['anchors'],
            'CLOSE_ORIGINAL_ANCHORS_CHANGED',
        )
        teardown._require_broker_absent(install['authority_root'])
        require(
            _state_fingerprint(session, ownership) == value['state_fingerprint'],
            'CLOSE_HISTORY_CHANGED_AFTER_EXIT',
        )
        _recheck_history(
            client,
            ownership,
            value['restoration'],
            session=session,
            terminal_ref=value.get('terminal_ref'),
        )
        return rollback_registration(
            install, run_id=run_id, private_root=private_root, settings_path=settings_path
        )
    except Exception as error:
        return {
            'status': 'residual',
            'reason_code': str(error),
            'registration_retained': True,
            'document_trust_unchanged': True,
        }
    finally:
        guard.release()


def close_verified_restored_fixture(
    *, run_root, run_id, session, client, ownership, verification_ref, verification_inputs
):
    return _close_verified_restored_fixture(
        run_root=run_root,
        run_id=run_id,
        session=session,
        client=client,
        ownership=ownership,
        verification_ref=verification_ref,
        verification_inputs=verification_inputs,
    )


def close_after_terminal_inspection(
    *,
    run_root,
    run_id,
    session,
    client,
    ownership,
    verification_ref,
    verification_inputs,
    terminal_ref,
):
    (
        """Separate typed admission using exactly five fresh signed reads, """
        """never a generic title flag."""
    )
    require(
        isinstance(terminal_ref, dict) and set(terminal_ref) == {'path', 'sha256', 'size'},
        'CLOSE_TERMINAL_REFERENCE_REQUIRED',
    )
    return _close_verified_restored_fixture(
        run_root=run_root,
        run_id=run_id,
        session=session,
        client=client,
        ownership=ownership,
        verification_ref=verification_ref,
        verification_inputs=verification_inputs,
        _terminal_ref=terminal_ref,
    )


@contextmanager
def _timed(durations, name):
    started = time.perf_counter()
    try:
        yield
    finally:
        durations[name] = time.perf_counter() - started


def _consume_terminal_close_attempt(ownership, client, terminal_ref, run_id):
    """One close attempt per fresh proof, including refusal after admission; never a retry token."""
    from marvd_mcp.shared.codec import canonical_bytes, sign

    key = terminal_ref['sha256']
    require(re.fullmatch('[0-9a-f]{64}', key) is not None, 'CLOSE_TERMINAL_REFERENCE_INVALID')
    root = ownership.store.root / 'fixture-recovery'
    root.mkdir(parents=True, exist_ok=True)
    path = root / ('terminal-close-attempt-' + key + '.json')
    value = {
        'kind': 'terminal_close_attempt_started',
        'terminal_ref': terminal_ref,
        'run_id': run_id,
        'recorded_at': time.time(),
        'not_native_evidence': True,
        'retry_allowed': False,
    }
    value['signature'] = sign(value, client.secret)
    try:
        with path.open('xb') as stream:
            stream.write(canonical_bytes(value))
            stream.flush()
            os.fsync(stream.fileno())
    except FileExistsError:
        raise ValueError('CLOSE_TERMINAL_ALREADY_ATTEMPTED') from None


def _checkpoint_path(restoration):
    if restoration.get('baseline_kind') == 'preserved_prefix_recovery':
        return restoration['original_checkpoint']['path']
    if restoration.get('baseline_kind') == 'owned_saved_artifact':
        return restoration['artifact']['path']
    if restoration.get('restoration_kind') == 'registered_fixture_checkpoint':
        return restoration['checkpoint']['path']
    return restoration['saved_alias_expectation']['checkpoint_path']


def close_after_registered_terminal_inspection(
    *, run_root, run_id, session, client, ownership, registered_verification_ref, terminal_ref
):
    """Registered success + fresh registered terminal proof, no synthetic raw legacy fields."""
    return close_after_terminal_inspection(
        run_root=run_root,
        run_id=run_id,
        session=session,
        client=client,
        ownership=ownership,
        verification_ref=registered_verification_ref,
        verification_inputs={'registered_verification_ref': registered_verification_ref},
        terminal_ref=terminal_ref,
    )


def close_after_saved_artifact_inspection(
    *, run_root, run_id, session, client, ownership, saved_artifact_ref, terminal_ref
):
    return close_after_terminal_inspection(
        run_root=run_root,
        run_id=run_id,
        session=session,
        client=client,
        ownership=ownership,
        verification_ref=saved_artifact_ref,
        verification_inputs={'saved_artifact_ref': saved_artifact_ref},
        terminal_ref=terminal_ref,
    )


def close_after_preserved_prefix_inspection(
    *, run_root, run_id, session, client, ownership, preserved_prefix_ref, terminal_ref
):
    return close_after_terminal_inspection(
        run_root=run_root,
        run_id=run_id,
        session=session,
        client=client,
        ownership=ownership,
        verification_ref=preserved_prefix_ref,
        verification_inputs={'preserved_prefix_ref': preserved_prefix_ref},
        terminal_ref=terminal_ref,
    )


def build_preserved_prefix_close_guards(
    *,
    phase,
    session,
    client,
    ownership,
    preserved_prefix_ref,
    expected_python,
    expected_package_root,
):
    """Named close-only runner: authenticated preserved inputs, existing exact-five read profile."""
    import importlib.machinery
    import sys

    import marvd_mcp
    from marvd_mcp.broker.preserved_prefix_recovery import (
        _verified_chain,
        verify_preserved_prefix_recovery,
    )

    from .recovery_operator_guard import recovery_audit_guard
    from .terminal_operator_guard import terminal_read_profile_guard

    require(
        Path(sys.executable).resolve() == Path(expected_python).resolve()
        and Path(marvd_mcp.__file__).resolve().parent == Path(expected_package_root).resolve(),
        'PRESERVED_OPERATOR_ORIGINAL_PACKAGE_REQUIRED',
    )
    verified = verify_preserved_prefix_recovery(
        session=session, client=client, ownership=ownership, verification_ref=preserved_prefix_ref
    )
    _, preserved, _, _ = _verified_chain(client, ownership, preserved_prefix_ref)
    refs = [*preserved['protected_refs'], *verified['preservation_artifact_refs']]
    allowed = {os.path.normcase(str(Path(r['path']).resolve())) for r in refs}
    worker = recovery_audit_guard({'name': 'recover'}, executable=sys.executable)
    cwd = Path.cwd().resolve()

    def audit(event, args):
        if event == 'open' and args and isinstance(args[0], (str, bytes, os.PathLike)):
            p = Path(os.fsdecode(os.fspath(args[0])))
            key = os.path.normcase(str(p.resolve()))
            if p.suffix.lower() == '.zfab' or p.name.lower() == 'capture.json' or key in allowed:
                require(key in allowed, 'PRESERVED_OPERATOR_UNBOUND_ASSET')
                mode = args[1] if len(args) > 1 else None
                flags = args[2] if len(args) > 2 else 0
                require(
                    (mode is None or mode in {'r', 'rb'})
                    and not (flags or 0)
                    & (os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_TRUNC | os.O_CREAT),
                    'PRESERVED_OPERATOR_INPUT_WRITE_FORBIDDEN',
                )
                return
        if event == 'subprocess.Popen':
            require(
                phase.get('name') == 'terminal_read'
                and len(args) == 4
                and args[2] is None
                and args[3] is None,
                'PRESERVED_OPERATOR_WORKER_PHASE_OR_CONTEXT',
            )
            require(
                Path.cwd().resolve() == cwd
                and all(
                    not os.environ.get(k) for k in ('PYTHONPATH', 'PYTHONHOME', 'PYTHONUSERBASE')
                ),
                'PRESERVED_OPERATOR_CHILD_IMPORT_CONTEXT',
            )
            require(
                not any(
                    (cwd / n).exists()
                    for n in (
                        'marvd_mcp',
                        'marvd_mcp.py',
                        'marvd_mcp.pyc',
                        'marvd_mcp.pyd',
                        'sitecustomize.py',
                        'usercustomize.py',
                    )
                ),
                'PRESERVED_OPERATOR_CHILD_SHADOW',
            )
            spec = importlib.machinery.PathFinder.find_spec('marvd_mcp', [str(cwd), *sys.path])
            require(
                spec is not None
                and Path(spec.origin).resolve() == Path(marvd_mcp.__file__).resolve(),
                'PRESERVED_OPERATOR_CHILD_PACKAGE',
            )
        worker(event, args)

    return (
        audit,
        terminal_read_profile_guard(phase),
        {
            'purpose': 'close_preserved_prefix_original_only',
            'verified_input_refs': refs,
            'worker_argv': [sys.executable, '-m', 'marvd_mcp.ui_worker', '--worker'],
            'actual_child_observed': False,
            'sdk_read_budget': 5,
            'hidden_properties_verified': False,
            'backup_reopen_verified': False,
        },
    )
