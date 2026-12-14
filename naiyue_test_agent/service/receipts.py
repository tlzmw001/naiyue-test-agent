"""Bounded command receipts; an accepted task outlives its HTTP caller."""
import asyncio
from collections import OrderedDict
from hashlib import sha256
import hmac
import secrets
import json
import logging
from time import monotonic
from uuid import UUID

from pydantic import ValidationError
from starlette.responses import JSONResponse

from naiyue_test_agent.contracts.cache_cleanup import PATH as CACHE_CLEANUP_PATH
from naiyue_test_agent.contracts.model_settings import COMMANDS as MODEL_SETTINGS_COMMANDS
from naiyue_test_agent.model_access.configuration import decode_model_configuration
from naiyue_test_agent.web.schemas import ApprovalStopInput, ControlInput

logger = logging.getLogger(__name__)


def _error(code, status=409, *, reason=None):
    return JSONResponse({'error': {'code': code, **({'reason': reason} if reason else {})}}, status_code=status)


def _control_command(method, parts, data):
    if method != 'POST':
        return None
    if parts == ['', 'api', 'v1', 'shutdown']:
        return 'shutdown'
    if parts[:4] != ['', 'api', 'v1', 'scopes']:
        return None
    try:
        if len(parts) == 8 and parts[5] == 'runs' and parts[7] == 'controls':
            if isinstance(data, dict) and data.get('kind') == 'stop':
                ControlInput.model_validate(data)
                return 'stop'
        elif len(parts) == 9 and parts[5] == 'sessions' and parts[7:] == ['approvals', 'stop']:
            ApprovalStopInput.model_validate(data)
            return 'stop'
    except ValidationError:
        pass  # Let the normal route return its validation error.
    return None


class CommandReceipts:
    def __init__(self, options, *, image_settings=None, ttl_seconds=None, clock=monotonic):
        from .image_requests import ImageRequests
        self.images = ImageRequests(image_settings)
        self.model_settings_fingerprint_key = secrets.token_bytes(32)
        self.options = options
        self.entries = {}
        self.closing = False
        self.bytes = 0
        self.reserved = 0
        self.scopes = {}
        self.targets = {}
        self.stop_command = None
        self.shutdown_command = None
        if ttl_seconds is None:
            from naiyue_test_agent.settings import AppSettings
            ttl_seconds = AppSettings.model_fields['web_receipt_ttl_seconds'].default
        self.ttl_seconds, self.clock = ttl_seconds, clock
        self.recoverable = OrderedDict()

    def _remove(self, key, owner, *, body_bytes=0):
        if self.entries.get(key, (None, None))[1] is owner:
            self.bytes -= body_bytes
            del self.entries[key], self.scopes[key]
            self.targets.pop(key, None)
            self.recoverable.pop(key, None)

    def _evict_oldest(self):
        key = next(iter(self.recoverable))
        task = self.entries[key][1]
        self._remove(key, task, body_bytes=len(task.result()[2]))

    def expire(self):
        now = self.clock()
        while self.recoverable and now - next(iter(self.recoverable.values())) >= self.ttl_seconds:
            self._evict_oldest()

    def _full(self):
        return (len(self.entries) >= self.options.max_receipts
                or self.bytes + self.reserved + self.options.max_frame_bytes > self.options.receipt_cache_bytes)

    async def forget_scope(self, identity):
        pending = [(key, self.entries[key][1]) for key, scope in self.scopes.items() if scope == identity]
        for key, task in pending:
            if self.entries.get(key, (None, None))[1] is not task:
                continue
            _, _, body = await asyncio.shield(task)
            self._remove(key, task, body_bytes=len(body))

    def lookup(self, key, target):
        if self.targets.get(key) == target:
            return self.entries[key][1]
        return None

    async def drain(self):
        tasks = [task for _, task in self.entries.values()]
        if self.stop_command is not None:
            tasks.append(self.stop_command[2])
        if tasks:
            await asyncio.gather(*tasks)

    def _capacity_response(self, reason, *, evicted=0):
        pending = self.reserved // self.options.max_frame_bytes
        completed = len(self.entries) - pending
        logger.warning('request_window_full', extra={'request_capacity': {
            'boundary': 'service', 'reason': reason, 'completed_count': completed,
            'pending_count': pending, 'response_bytes': self.bytes, 'reserved_bytes': self.reserved,
            'count_limit': self.options.max_receipts, 'byte_limit': self.options.receipt_cache_bytes,
            'evicted_count': evicted, 'protected_count': completed - len(self.recoverable),
        }})
        return 409, [], _error('request_window_full', reason=reason).body

    async def _produce_control(self, kind, operation):
        succeeded = False
        try:
            result = await operation()
            succeeded = result[0] == 200
            return result
        except Exception as error:
            logger.error('service_control_failed error_type=%s', type(error).__name__)
            return 500, [], _error('operation_failed', 500).body
        finally:
            if kind == 'stop':
                self.stop_command = None
            elif not succeeded:
                self.shutdown_command = None

    async def execute(self, key, fingerprint, operation, *, scope_id=None, image_lease=None, target=None,
                      control=None, receipt_policy=None):
        if self.closing:
            return 503, [], _error('service_closing', 503).body
        self.expire()
        previous = self.entries.get(key)
        for active in (self.stop_command, self.shutdown_command):
            if active is not None and active[0] == key:
                previous = active[1:]
                break
        if previous is not None:
            if previous[0] != fingerprint:
                return 409, [], _error('request_id_conflict').body
            return await asyncio.shield(previous[1])
        if control == 'shutdown':
            if self.shutdown_command is not None:
                return 503, [], _error('service_closing', 503).body
            task = asyncio.create_task(self._produce_control(control, operation))
            self.shutdown_command = key, fingerprint, task
            return await asyncio.shield(task)
        if control == 'stop':
            if self.stop_command is not None:
                return self._capacity_response('control_busy')
            task = asyncio.create_task(self._produce_control(control, operation))
            self.stop_command = key, fingerprint, task
            return await asyncio.shield(task)
        evicted = 0
        while self._full() and self.recoverable:
            self._evict_oldest()
            evicted += 1
        if self._full():
            completed = len(self.entries) - self.reserved // self.options.max_frame_bytes
            if (completed < self.options.max_receipts
                    and self.bytes + self.options.max_frame_bytes <= self.options.receipt_cache_bytes):
                reason = 'in_flight'
            elif len(self.entries) >= self.options.max_receipts:
                reason = 'service_count'
            else:
                reason = 'service_bytes'
            return self._capacity_response(reason, evicted=evicted)
        self.reserved += self.options.max_frame_bytes
        if image_lease is not None:
            image_lease.transferred = True
        task = asyncio.create_task(self._produce(key, operation, image_lease, receipt_policy))
        self.entries[key] = fingerprint, task
        self.scopes[key] = scope_id
        if target is not None:
            self.targets[key] = target
        return await asyncio.shield(task)

    async def _produce(self, key, operation, image_lease=None, receipt_policy=None):
        try:
            status, headers, body = await operation()
            # Only a confirmed pre-execution rejection releases its command ID.
            # Cleanup belongs to the producer even if its HTTP caller disconnects.
            try:
                code = json.loads(body).get('error', {}).get('code')
            except (ValueError, AttributeError):
                code = None
            policy = receipt_policy(status) if receipt_policy is not None else None
            if policy in ('replay', 'rejected') or code in ('invalid_request', 'stale_approval', 'stale_run', 'session_busy', 'run_capacity_exceeded', 'request_window_full', 'request_id_conflict',
                        'env_busy','env_running_capacity','env_retained_capacity', 'image_input_invalid',
                        'image_input_too_large', 'image_input_pixel_limit', 'image_input_format_unsupported', 'model_image_input_unsupported',
                        'image_input_busy', 'pending_image_limit', 'pending_image_invalid'):
                self._remove(key, asyncio.current_task())
            else:
                self.bytes += len(body)
                if policy == 'recoverable':
                    self.recoverable[key] = self.clock()
            return status, headers, body
        except Exception as error:
            logger.error('service_command_failed error_type=%s', type(error).__name__)
            body = _error('operation_failed', 500).body
            self.bytes += len(body)
            return 500, [], body
        finally:
            self.reserved -= self.options.max_frame_bytes
            if image_lease is not None:
                image_lease.release()


class IdempotentCommands:
    def __init__(self, app, *, owner):
        self.app, self.owner = app, owner

    async def __call__(self, scope, receive, send):
        path = scope.get('path', '')
        if (scope['type'] != 'http' or scope['method'] in ('GET', 'HEAD', 'OPTIONS')
                or not path.startswith('/api/v1/')):
            return await self.app(scope, receive, send)
        # Authentication precedes buffering or reserving untrusted command IDs.
        from starlette.requests import Request
        from naiyue_test_agent.web.auth import authorize
        from naiyue_test_agent.web.errors import WebError
        try:
            authorize(Request(scope), self.owner.state.web_settings)
        except WebError as error:
            return await _error(error.code, error.status)(scope, receive, send)
        lease = None
        try:
            lease = self.owner.state.receipts.images.reserve(scope)
            return await self._command(scope, receive, send, lease)
        except WebError as error:
            return await _error(error.code, error.status)(scope, receive, send)
        finally:
            if lease is not None and not lease.transferred:
                lease.release()

    async def _command(self, scope, receive, send, lease):
        from naiyue_test_agent.web.errors import WebError
        receipts = self.owner.state.receipts
        path = scope['path']
        limit = receipts.images.settings.max_request_bytes if lease else receipts.options.max_frame_bytes
        parts = path.split('/')
        scope_id = parts[4] if len(parts) > 4 and parts[3] == 'scopes' else None
        if scope_id is not None and scope_id.startswith('temp-'):
            try:
                self.owner.state.temporary.require(scope_id, active=True)
            except WebError as error:
                return await _error(error.code, error.status)(scope, receive, send)
        headers = dict(scope['headers'])
        handshake = path == '/api/v1/handshake'
        model_command = scope['method'] == 'POST' and path in MODEL_SETTINGS_COMMANDS
        try:
            if not handshake:
                value = headers.get(b'x-request-id', b'').decode('ascii')
                key = str(UUID(value))
                if key != value.lower() or ((path == CACHE_CLEANUP_PATH or model_command) and value != key):
                    raise ValueError('invalid_id')
            chunks, size = [], 0
            while True:
                message = await receive()
                if message['type'] == 'http.disconnect':
                    return
                part = message.get('body', b'')
                size += len(part)
                if size > limit:
                    return await _error('request_too_large', 413)(scope, receive, send)
                chunks.append(part)
                if not message.get('more_body', False):
                    break
            body = b''.join(chunks)
            if handshake:
                supplied = False
                async def handshake_receive():
                    nonlocal supplied
                    if not supplied:
                        supplied = True
                        return {'type': 'http.request', 'body': body, 'more_body': False}
                    return await receive()
                return await self.app(scope, handshake_receive, send)
            if model_command and (scope.get('query_string') or lease is not None):
                return await _error('invalid_request', 422)(scope, receive, send)
            data = (decode_model_configuration(body.decode('utf-8')) if model_command
                    else json.loads(body) if body else None)
            if isinstance(data, dict) and 'request_id' in data:
                if not isinstance(data['request_id'], str) or str(UUID(data['request_id'])) != key:
                    raise ValueError('inconsistent_id')
            if isinstance(data, dict) and data.get('images') and lease is None:
                return await _error('image_request_header_required',422)(scope,receive,send)
            if lease is not None and (not isinstance(data,dict) or not data.get('images')):
                return await _error('invalid_image_request',422)(scope,receive,send)
            fingerprint_input = json.dumps([scope['method'], path,
                scope.get('query_string', b'').decode('ascii'), data],
                sort_keys=True, ensure_ascii=False, allow_nan=False).encode()
            fingerprint = (hmac.new(receipts.model_settings_fingerprint_key, fingerprint_input, sha256)
                           if model_command else sha256(fingerprint_input)).hexdigest()
            del fingerprint_input
        except (ValueError, TypeError, UnicodeError, RecursionError):
            return await _error('invalid_request_id', 422)(scope, receive, send)

        request_state = scope.setdefault('state', {})
        request_state['command_identity'] = key, fingerprint
        recoverable_status = _recoverable_status(scope['method'], scope_id, parts, data)

        async def operation():
            response, response_headers, response_size = [], [], 0
            status, supplied, oversized = 500, False, False
            async def buffered_receive():
                nonlocal supplied
                if not supplied:
                    supplied = True
                    return {'type': 'http.request', 'body': body, 'more_body': False}
                await asyncio.Event().wait()
            async def capture(message):
                nonlocal status, response_size, oversized
                if message['type'] == 'http.response.start':
                    status = message['status']
                    response_headers.extend((k, v) for k, v in message['headers']
                        if k.lower() not in (b'content-length', b'content-type'))
                elif message['type'] == 'http.response.body':
                    part = message.get('body', b'')
                    response_size += len(part)
                    if response_size > receipts.options.max_frame_bytes:
                        oversized = True
                        response.clear()
                    elif not oversized:
                        response.append(part)
            await self.app(scope, buffered_receive, capture)
            if oversized:
                logger.warning('service_command_result_omitted reason=frame_limit')
                return 503, [], _error('command_result_unavailable', 503).body
            return status, response_headers, b''.join(response)

        receipts.expire()
        if key in receipts.entries and scope_id is not None and len(parts) > 6:
            service = self.owner.state.scopes.services.get(scope_id)
            if parts[5] == 'runs':
                if service is None or parts[6] not in service.delivery.runs:
                    return await _error('run_not_found', 404)(scope, receive, send)
            elif parts[5] == 'sessions' and scope['method'] != 'DELETE':
                if service is None:
                    return await _error('session_not_found', 404)(scope, receive, send)
                try:
                    await service.application.sessions.status(parts[6])
                except Exception as error:
                    from naiyue_test_agent.web.errors import public_error
                    logger.info('service_receipt_scope_unavailable error_type=%s', type(error).__name__)
                    failure = public_error(error)
                    return await _error(failure.code, failure.status)(scope, receive, send)
        def policy(status):
            if model_command:
                disposition = request_state.get('receipt_policy')
                if disposition == 'rejected' or status == 422:
                    return 'rejected'
                if disposition == 'recoverable' and status == 200:
                    return 'recoverable'
                return None
            if request_state.get('receipt_policy') == 'rejected':
                if (recoverable_status, status) in ((202, 404), (200, 409)):
                    return 'rejected'
                return None
            if status == recoverable_status or (recoverable_status in (202, 200, 201) and status == 409):
                return request_state.get('receipt_policy')
            return None

        status, result_headers, content = await receipts.execute(key, fingerprint, operation, scope_id=scope_id, image_lease=lease,
            target=(scope['method'], path) if path == CACHE_CLEANUP_PATH or model_command else None,
            control=_control_command(scope['method'], parts, data), receipt_policy=policy)
        if status == 201 and scope['method'] == 'POST' and scope_id is not None and parts[5:] == ['sessions']:
            service = self.owner.state.scopes.services.get(scope_id)
            if service is None:
                return await _error('request_result_unconfirmed', 503)(scope, receive, send)
            try:
                await service._session_status(json.loads(content)['session_id'])
            except Exception as error:
                from naiyue_test_agent.web.errors import public_error
                failure = public_error(error)
                return await _error(failure.code, failure.status)(scope, receive, send)
        await send({'type': 'http.response.start', 'status': status, 'headers': [
            *result_headers, (b'content-type', b'application/json'),
            (b'content-length', str(len(content)).encode())]})
        await send({'type': 'http.response.body', 'body': content})


def _recoverable_status(method, scope_id, parts, data):
    if method != 'POST' or scope_id is None:
        return None
    if parts[5:] == ['sessions']:
        return 201
    if len(parts) != 8:
        return None
    if parts[5] == 'sessions':
        return {'prepare': 200, 'runs': 202, 'regenerate': 200}.get(parts[7])
    if (parts[5] == 'runs' and parts[7] == 'controls'
            and isinstance(data, dict) and data.get('kind') in ('steering', 'follow_up')):
        return 202
    return None
