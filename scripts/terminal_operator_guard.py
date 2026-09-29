"""Explicit operator guards for the independent terminal-read phase, not a restore attempt."""

if __package__:
    from .recovery_operator_guard import recovery_audit_guard
else:
    from recovery_operator_guard import recovery_audit_guard


def terminal_read_audit_guard(phase, *, executable=None):
    # Reuse the reviewed executable/list2cmdline/shell/unsigned-asset checks without
    # changing the old recovery guard or calling this phase a recovery attempt.
    worker_guard = recovery_audit_guard({'name': 'recover'}, executable=executable)

    def audit(event, args):
        if event == 'subprocess.Popen' and phase.get('name') != 'terminal_read':
            raise RuntimeError('TERMINAL_WORKER_OUTSIDE_READ_PHASE')
        worker_guard(event, args)

    return audit


def terminal_read_profile_guard(phase):
    from marvd_mcp.broker.terminal_inspection import _operations
    from marvd_mcp.native_runtime import NativeBridge, NativeSession

    expected = _operations()
    position = 0
    # Tuple membership preserves code equality (including equal code clones), without
    # hashing every incoming code object's nested constants on every profile call.
    forbidden = (
        NativeBridge.session.__code__,
        NativeSession.restore.__code__,
        NativeSession.checkpoint.__code__,
        NativeSession.save_copy.__code__,
    )
    call_code = NativeSession.call.__code__

    def profile(frame, event, arg):
        nonlocal position
        if event != 'call':
            return
        code = frame.f_code
        if code in forbidden:
            raise RuntimeError('TERMINAL_BOOTSTRAP_OR_MUTATION_FORBIDDEN')
        if code is call_code:
            if (
                phase.get('name') != 'terminal_read'
                or position >= len(expected)
                or frame.f_locals.get('operation') != expected[position]
            ):
                raise RuntimeError('TERMINAL_UNREVIEWED_OR_EXTRA_SDK_CALL')
            position += 1

    return profile
