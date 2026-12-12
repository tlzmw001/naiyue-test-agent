"""Recheck a message in the original session before admitting another run."""

import logging

from .errors import WebError

logger = logging.getLogger(__name__)


async def find_message_receipt(service, session_id, command_identity, request_state):
    request_id, fingerprint = command_identity
    try:
        old = await service.application.sessions._message_admission(session_id, request_id)
    except Exception as error:
        logger.warning('message_admission_read_failed error_type=%s', type(error).__name__)
        raise WebError('request_result_unconfirmed', 503) from None
    if old is None:
        return None
    await service._session_status(session_id)
    if request_state is not None:
        request_state.receipt_policy = 'replay'
    if old['fingerprint'] != bytes.fromhex(fingerprint):
        raise WebError('request_id_conflict')
    run = service.delivery.runs.get(old['run_id'])
    if run is None or run.session_id != session_id:
        raise WebError('request_result_expired')
    return {'session_id': session_id, 'run_id': old['run_id']}
