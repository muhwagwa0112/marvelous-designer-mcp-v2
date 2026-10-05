"""Confirmed project replacement through fixed, checkpointed native operations."""

from __future__ import annotations

import time
import zipfile
from pathlib import Path

from .adapters.project import compile_open_project
from .atomic import sha256_file
from .results import OperationResult
from .scene.snapshots import snapshot_hash
from .shared.call_binding import normalize_call
from .shared.codec import NativeCodec, digest


class ProjectOpenAuthorization:
    """In-process, one-use authority supplied only after the Engine consumes confirmation."""

    def __init__(self, session, operation, *, source_sha256, approval_id, timeout):
        self.session = session
        self.operation_sha256 = digest(operation)
        self.document_id = session.document_id
        self.source_sha256 = source_sha256
        self.approval_id = approval_id
        self.deadline = time.monotonic() + timeout
        self.used = False

    def consume(self, session, operation):
        if (
            self.used
            or self.session is not session
            or self.document_id != session.document_id
            or time.monotonic() >= self.deadline
            or operation.get('capability_id') != 'api.import_api.ImportZprjW'
            or digest(operation) != self.operation_sha256
        ):
            raise ValueError('PROJECT_OPEN_APPROVAL_STALE')
        if sha256_file(Path(operation['args'][0])) != self.source_sha256:
            raise ValueError('PROJECT_SOURCE_CHANGED')
        self.used = True
        return True


class ProjectNewAuthorization:
    """One-use authority for the actual no-argument NewProject native call."""

    def __init__(self, session, operation, *, approval_id, timeout):
        self.session = session
        self.operation_sha256 = digest(operation)
        self.document_id = session.document_id
        self.document_generation = session.document_generation
        self.active_path = session._active_path
        self.approval_id = approval_id
        self.deadline = time.monotonic() + timeout
        self.used = False

    def consume(self, session, operation):
        if (
            self.used
            or self.session is not session
            or self.document_id != session.document_id
            or self.document_generation != session.document_generation
            or self.active_path != session._active_path
            or time.monotonic() >= self.deadline
            or operation.get('capability_id') != 'api.utility_api.NewProject'
            or digest(operation) != self.operation_sha256
        ):
            raise ValueError('PROJECT_NEW_APPROVAL_STALE')
        self.used = True
        return True


def prepare_new(session, arguments):
    if arguments:
        raise ValueError('PROJECT_NEW_ARGUMENTS_INVALID: NewProject takes no arguments')
    if session.bridge.transactions.owner(session.instance) is not None:
        raise ValueError('PROJECT_NEW_TRANSACTION_ACTIVE')
    operation = {
        'kind': 'api',
        'capability_id': 'api.utility_api.NewProject',
        'module': 'utility_api',
        'function': 'NewProject',
        'workflow': None,
        'args': [],
        'kwargs': {},
    }
    binding = session.binding(operation)
    if (
        binding.get('return_rule') != 'VoidReadback'
        or binding.get('postcondition_adapter') != 'new_project_observed'
        or binding.get('required_postconditions') != ['new_project_observed']
        or not {'destructive', 'scene_write'}.issubset(binding.get('effects', ()))
        or set(binding.get('effects', ())) - {'destructive', 'scene_read', 'scene_write'}
    ):
        raise ValueError('PROJECT_NEW_CONTRACT_UNQUALIFIED')
    normalized = normalize_call(operation, binding)
    snapshot = session.inspect().value
    scope = {
        'operation_sha256': digest(normalized),
        'session_id': session.bridge.session_id,
        'instance': session.instance.to_dict(),
        'document_id': session.document_id,
        'document_generation': session.document_generation,
        'active_path': snapshot['document_observation']['active_path'],
        'snapshot_sha256': snapshot_hash(snapshot),
        'config_sha256': session.bridge.config_sha256,
        'contract_sha256': binding['contract_sha256'],
    }
    return scope, normalized


def execute_new(session, operation, scope, *, approval_id, timeout):
    from .shared.protocol import positive_seconds

    deadline = time.monotonic() + positive_seconds(timeout)
    with session.writer():
        if session.bridge.transactions.owner(session.instance) is not None:
            raise ValueError('PROJECT_NEW_TRANSACTION_ACTIVE')
        observed = session.inspect().value
        if (
            scope['session_id'] != session.bridge.session_id
            or scope['instance'] != session.instance.to_dict()
            or scope['document_id'] != session.document_id
            or scope['document_generation'] != session.document_generation
            or scope['active_path'] != observed['document_observation']['active_path']
            or scope['config_sha256'] != session.bridge.config_sha256
            or scope['contract_sha256'] != session.binding(operation)['contract_sha256']
            or scope['operation_sha256'] != digest(operation)
            or snapshot_hash(observed) != scope['snapshot_sha256']
        ):
            raise ValueError('PROJECT_CHANGED_AFTER_APPROVAL')
        checkpoint = session.checkpoint(
            {'purpose': 'confirmed_project_new'},
            timeout=positive_seconds(deadline - time.monotonic()),
        )
        if not checkpoint['valid']:
            return {
                'status': 'error',
                'reason_code': 'CHECKPOINT_INVALID',
                'checkpoint': checkpoint,
                'changed': None,
                'requested_operation_state': 'not_submitted',
                'automatic_retry_allowed': False,
            }
        result = None
        try:
            if snapshot_hash(session.inspect().value) != scope['snapshot_sha256']:
                return {
                    'status': 'precondition_failed',
                    'reason_code': 'PROJECT_CHANGED_AFTER_CHECKPOINT',
                    'changed': True,
                    'checkpoint': checkpoint,
                    'requested_operation_state': 'not_submitted',
                    'automatic_retry_allowed': False,
                }
            authorization = ProjectNewAuthorization(
                session,
                operation,
                approval_id=approval_id,
                timeout=positive_seconds(deadline - time.monotonic()),
            )
            result = session.call(
                operation,
                timeout=positive_seconds(deadline - time.monotonic()),
                project_authorization=authorization,
                observed_preconditions=('project_new_semantics_explicit', 'checkpoint_valid'),
            )
            mapped = OperationResult(**result).to_v2()
            mapped.update(
                request_id=result['request_id'],
                capability_id='workflow.new_project',
                route='workflow',
                checkpoint=checkpoint,
                automatic_retry_allowed=False,
            )
            # Even if NewProject was refused, the successful preceding checkpoint
            # already wrote a file and may have changed the active save-as path.
            if mapped['changed'] is False:
                mapped['changed'] = True
            if (
                result['api_outcome'] == 'success'
                and result['postcondition_state'] == 'passed'
                and result['effect_state'] == 'applied'
            ):
                decoded = NativeCodec().decode(result['result'])
                post = decoded['postcondition']
                if (
                    post.get('adapter') != 'new_project_observed'
                    or post.get('pattern_count') != 0
                    or post.get('active_path') not in ('', 'NULL')
                ):
                    raise ValueError('PROJECT_NEW_READBACK_UNAVAILABLE')
                # Invalidate the previous generation even when the host reuses
                # its unsaved-path sentinel. No synthetic project is imported.
                session.record_unsaved_transition(
                    result['request_id'], active_path=post['active_path'], new_document=True
                )
                session.topology_epoch += 1
                mapped.update(
                    result=decoded.get('native_return'),
                    pattern_count=post['pattern_count'],
                    active_path=post['active_path'],
                    document_reinspection_required=True,
                )
            return mapped
        except (ValueError, RuntimeError, OSError, LookupError, TypeError) as error:
            # Native may have run. Keep the checkpoint and require reconciliation;
            # never infer no change from an exception or silently retry NewProject.
            failure = {
                'status': 'unknown_outcome',
                'changed': None,
                'error': str(error),
                'capability_id': 'workflow.new_project',
                'route': 'workflow',
                'checkpoint': checkpoint,
                'automatic_retry_allowed': False,
            }
            if result is not None:
                failure.update(operation_result=result, request_id=result['request_id'])
            return failure


def prepare_open(session, arguments):
    if set(arguments) - {'path', 'timeout'} or not isinstance(arguments.get('path'), str):
        raise ValueError('PROJECT_OPEN_ARGUMENTS_INVALID')
    raw = Path(arguments['path'])
    if not raw.is_absolute() or raw.suffix.lower() != '.zprj':
        raise ValueError('PROJECT_PATH_INVALID')
    source = raw.resolve(strict=True)
    if not source.is_file() or not zipfile.is_zipfile(source):
        raise ValueError('PROJECT_CONTAINER_INVALID')
    if session.bridge.transactions.owner(session.instance) is not None:
        raise ValueError('PROJECT_OPEN_TRANSACTION_ACTIVE')
    operation = compile_open_project(str(source))
    binding = session.binding(operation)
    normalized = normalize_call(operation, binding)
    snapshot = session.inspect().value
    scope = {
        'path': str(source),
        'source_sha256': sha256_file(source),
        'instance': session.instance.to_dict(),
        'document_id': session.document_id,
        'snapshot_sha256': snapshot_hash(snapshot),
        'config_sha256': session.bridge.config_sha256,
        'contract_sha256': binding['contract_sha256'],
    }
    return scope, normalized


def execute_open(session, operation, scope, *, approval_id, timeout):
    deadline = time.monotonic() + timeout
    with session.writer():
        if snapshot_hash(session.inspect().value) != scope['snapshot_sha256']:
            raise ValueError('PROJECT_CHANGED_AFTER_APPROVAL')
        if sha256_file(Path(scope['path'])) != scope['source_sha256']:
            raise ValueError('PROJECT_SOURCE_CHANGED')
        checkpoint = session.checkpoint(
            {'purpose': 'confirmed_project_open'}, timeout=deadline - time.monotonic()
        )
        if not checkpoint['valid']:
            return {
                'status': 'error',
                'reason_code': 'CHECKPOINT_INVALID',
                'checkpoint': checkpoint,
                'requested_operation_state': 'not_submitted',
            }
        if snapshot_hash(session.inspect().value) != scope['snapshot_sha256']:
            return {
                'status': 'precondition_failed',
                'reason_code': 'PROJECT_CHANGED_AFTER_CHECKPOINT',
                'changed': True,
                'checkpoint': checkpoint,
                'requested_operation_state': 'not_submitted',
            }
        authorization = ProjectOpenAuthorization(
            session,
            operation,
            source_sha256=scope['source_sha256'],
            approval_id=approval_id,
            timeout=deadline - time.monotonic(),
        )
        result = session.call(
            operation,
            timeout=deadline - time.monotonic(),
            project_authorization=authorization,
            observed_preconditions=(
                'project_load_semantics_explicit',
                'checkpoint_valid',
                'import_zprj_codec_registered',
            ),
        )
        mapped = OperationResult(**result).to_v2()
        if mapped.get('status') == 'unknown':
            mapped['status'] = 'unknown_outcome'
        mapped.update(
            request_id=result['request_id'],
            capability_id='workflow.open_project',
            route='workflow',
            checkpoint=checkpoint,
            automatic_retry_allowed=False,
        )
        if result['api_outcome'] == 'success' and result['postcondition_state'] == 'passed':
            path = session._accept_native_project_path(result)
            session.record_document_transition('import_confirmed', observed_path=path)
            snapshot = session.inspect().value
            decoded = NativeCodec().decode(result['result'])
            mapped['result'] = (
                decoded.get('native_return') if isinstance(decoded, dict) else decoded
            )
            mapped['opened_path'] = path
            mapped['document_id'] = snapshot['document_id']
            mapped['pattern_count'] = snapshot['patterns_count']
        return mapped
