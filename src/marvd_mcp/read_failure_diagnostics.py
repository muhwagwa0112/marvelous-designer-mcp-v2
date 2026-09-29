"""Bounded non-authoritative read/wakeup diagnostics; never outcome evidence."""

import contextlib
import re
from uuid import UUID

from .ui_worker import (
    _stderr_diagnostic,
    sanitize_caught_exception,
    sanitize_selector_observation,
    sanitize_transport_trace,
)


def _code(value):
    return value if type(value) is str and re.fullmatch(r'[A-Z][A-Z0-9_]{0,95}', value) else None


def _count(value):
    return min(value, 16) if type(value) is int and value >= 0 else None


def _name(value):
    return value if type(value) is str and re.fullmatch(r'[A-Za-z0-9_. :-]{1,64}', value) else None


def focus_observation(value):
    """Who held the foreground when a reviewed step refused: pids, handles, image, class only."""
    if type(value) is not dict or value.get('kind') != 'unsigned_focus_observation':
        return None
    result = {'kind': 'unsigned_focus_observation', 'authoritative': False}
    for key in ('expected_owner', 'foreground_hwnd', 'foreground_pid', 'foreground_root_owner'):
        item = value.get(key)
        result[key] = item if type(item) is int and 0 <= item < 2**64 else None
    for key in ('foreground_null', 'foreground_same_process', 'allow_owned_popup'):
        item = value.get(key)
        result[key] = item if type(item) is bool else None
    result['foreground_image'] = _name(value.get('foreground_image'))
    result['foreground_class'] = _name(value.get('foreground_class'))
    return result


def worker_reply(reply, attempt=None):
    """Re-use the existing stage/frame sanitizer, never serialize raw worker fields."""
    if type(reply) is not dict:
        return {}
    value = {
        'attempt': _count(attempt),
        'reason_code': _code(reply.get('reason_code')),
        'trigger_attempted': reply.get('trigger_attempted')
        if type(reply.get('trigger_attempted')) is bool
        else None,
    }
    selector = sanitize_selector_observation(
        reply.get('selector_observation') or reply.get('observation')
    )
    if selector is not None:
        value['selector_observation'] = selector
    focus = focus_observation(reply.get('observation')) or focus_observation(
        reply.get('focus_observation')
    )
    if focus is not None:
        value['focus_observation'] = focus
    raw = reply.get('ui_worker_diagnostic')
    if type(raw) is dict:
        lines = ['Timeout (0:00:00)!']
        stages = raw.get('stages')
        for stage in stages[:32] if type(stages) is list else []:
            if type(stage) is str and len(stage) <= 64 and '\n' not in stage and '\r' not in stage:
                lines.append('MARVD_UI_STAGE ' + stage)
        frames = raw.get('frames')
        for frame in frames[:32] if type(frames) is list else []:
            if type(frame) is not dict:
                continue
            file, line, function = frame.get('file'), frame.get('line'), frame.get('function')
            if (
                type(file) is str
                and len(file) <= 1024
                and '\n' not in file
                and '\r' not in file
                and type(line) is int
                and 0 <= line <= 999999999
                and type(function) is str
                and len(function) <= 96
            ):
                lines.append(f'  File "{file}", line {line} in {function}')
        safe = _stderr_diagnostic('\n'.join(lines).encode('utf-8'))
        # The reconstructed sanitizer input is not new stderr or a native observation.
        value['ui_worker_diagnostic'] = {
            k: safe[k]
            for k in (
                'kind',
                'authoritative',
                'stages',
                'frames',
                'stack_observed',
                'input_delivery',
            )
        }
        trace = sanitize_transport_trace(raw.get("transport_trace"))
        if trace is not None:
            value["ui_worker_diagnostic"]["transport_trace"] = trace
        caught = sanitize_caught_exception(raw.get('caught_exception'))
        if caught is not None:
            value['ui_worker_diagnostic']['caught_exception'] = caught
    return value


def read_failure_diagnostic(result, wake=None):
    request_id = result.get('request_id')
    try:
        request_id = str(UUID(request_id)) if type(request_id) is str else None
    except ValueError:
        request_id = None
    value = {
        'kind': 'unsigned_native_read_failure_diagnostic',
        'authoritative': False,
        'request_id': request_id,
        'result_reason_code': _code(result.get('reason_code')),
        'sdk_entry': 'unknown',
        'input_delivery': 'unknown',
    }
    allowed = {
        'transport_state': {'responded', 'uncertain', 'not_submitted'},
        'api_outcome': {'success', 'failed', 'unknown', 'not_called'},
        'postcondition_state': {'passed', 'failed', 'unavailable', 'not_applicable'},
        'effect_state': {'none', 'applied', 'partial', 'unknown'},
    }
    value['reported_result_axes'] = {
        k: result.get(k) for k, states in allowed.items() if result.get(k) in states
    }
    meta = result.get('transport_meta')
    recorded = meta.get('wake') if type(meta) is dict else None
    if type(recorded) is dict and request_id and recorded.get('request_id') == request_id:
        wake = recorded
    if type(wake) is dict and request_id and wake.get('request_id') == request_id:
        value['wake'] = {**worker_reply(wake), 'attempts': _count(wake.get('attempts'))}
        replies = wake.get('worker_replies')
        if type(replies) is list:
            value['wake']['worker_replies'] = [
                worker_reply(r, r.get('attempt')) for r in replies[:16] if type(r) is dict
            ]
    return value


def attach_read_failure(error, result, wake):
    # Diagnostic failure must never mask the original exception.
    with contextlib.suppress(Exception):
        error.host_failure_diagnostic = read_failure_diagnostic(result, wake)


def failure_fields(error):
    """Normal plan/job error projection; empty for ordinary exceptions."""
    try:
        return record_failure_fields(
            {'host_failure_diagnostic': getattr(error, 'host_failure_diagnostic', None)}
        )
    except Exception:
        return {}


def record_failure_fields(record):
    try:
        value = record.get('host_failure_diagnostic')
        if (
            type(value) is not dict
            or value.get('kind') != 'unsigned_native_read_failure_diagnostic'
        ):
            return {}
        result = {
            **value.get('reported_result_axes', {}),
            'request_id': value.get('request_id'),
            'reason_code': value.get('result_reason_code'),
        }
        wake = value.get('wake')
        if type(wake) is dict:
            wake = {**wake, 'request_id': value.get('request_id')}
        return {'host_failure_diagnostic': read_failure_diagnostic(result, wake)}
    except Exception:
        return {}
