"""Use the original scope's session row to answer a repeated create."""

import logging

from naiyue_test_agent.storage.errors import SessionPersistenceError

from .errors import WebError, public_error

logger = logging.getLogger(__name__)


async def _find(service, command_identity):
    request_id, fingerprint = command_identity
    try:
        old = await service.application.sessions._creation_receipt(request_id)
    except Exception as error:
        logger.warning('creation_receipt_read_failed error_type=%s', type(error).__name__)
        raise WebError('request_result_unconfirmed', 503) from None
    if old is None:
        return None
    sid = old['session_id']
    await service._session_status(sid)
    if old['create_fingerprint'] != bytes.fromhex(fingerprint):
        raise WebError('request_id_conflict')
    return {'session_id': sid}


async def create_with_receipt(service, model_id, command_identity, request_state):
    old = await _find(service, command_identity)
    if old is not None:
        request_state.receipt_policy = 'replay'
        return old
    try:
        sid = await service.application.sessions._create_with_receipt(
            model_id, service.settings.workspace_root, command_identity)
    except SessionPersistenceError as error:
        if error.args == ('request_id_conflict',):
            raise public_error(error) from None
        old = await _find(service, command_identity)
        if old is None:
            raise WebError('request_result_unconfirmed', 503) from None
        sid = old['session_id']
    await service._session_status(sid)
    request_state.receipt_policy = 'recoverable'
    return {'session_id': sid}
