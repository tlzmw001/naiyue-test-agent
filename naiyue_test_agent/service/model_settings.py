"""Authenticated service-level model editing routes."""

import json
import logging
from typing import Literal

from fastapi import APIRouter, Request

from naiyue_test_agent.application.model_settings.editor import SettingsFailure
from naiyue_test_agent.application.service_application import ModelRefreshBusy
from naiyue_test_agent.contracts.model_settings import PATH, SaveInput, TestInput
from naiyue_test_agent.model_access import ModelConfigError
from naiyue_test_agent.web.errors import WebError
from .cache_cleanup import authorize_maintenance

logger = logging.getLogger(__name__)
router = APIRouter(prefix=PATH)


def access(request):
    authorize_maintenance(request, request.app)
    if request.url.query:
        raise WebError('invalid_request', 422)
    return request.app.state.application


@router.get('')
async def view(request: Request):
    app = access(request)
    try:
        return await app.model_config_view(request.app.state.receipts.options.max_frame_bytes)
    except SettingsFailure as error:
        raise WebError(str(error), error.status, reason=error.reason) from None


@router.post('/save')
async def save(body: SaveInput, request: Request):
    app = access(request)
    if body.request_id != request.headers.get('x-request-id'):
        raise WebError('invalid_request_id', 422)
    limit = request.app.state.receipts.options.max_frame_bytes
    try:
        result = await app.save_model_config(body, limit)
    except ModelRefreshBusy:
        request.state.receipt_policy = 'rejected'
        raise WebError('model_config_refresh_busy', 409) from None
    except SettingsFailure as error:
        request.state.receipt_policy = 'rejected'
        raise WebError(str(error), error.status, reason=error.reason) from None
    except ModelConfigError:
        request.state.receipt_policy = 'rejected'
        logger.warning('model_settings_candidate_rejected')
        raise WebError('model_config_invalid', 422, reason='model_construction_failed') from None
    request.state.receipt_policy = 'recoverable'
    return result


@router.post('/test')
async def test_connection(body: TestInput, request: Request):
    app = access(request)
    if body.request_id != request.headers.get('x-request-id'):
        raise WebError('invalid_request_id', 422)
    options = request.app.state.receipts.options
    try:
        result = await app.test_model_config(body, timeout=options.model_test_timeout_seconds,
                                             output_tokens=options.model_test_output_tokens)
    except SettingsFailure as error:
        request.state.receipt_policy = 'rejected'
        raise WebError(str(error), error.status, reason=error.reason) from None
    request.state.receipt_policy = 'recoverable'
    return dict(request_id=body.request_id, **result)


@router.get('/requests/{action}/{request_id}')
async def lookup(action: Literal['save', 'test'], request_id: str, request: Request):
    access(request)
    receipts = request.app.state.receipts
    receipts.expire()
    task = receipts.lookup(request_id, ('POST', PATH + '/' + action))
    if task is None:
        raise WebError('model_config_request_not_found', 404)
    if not task.done():
        return dict(state='running', request_id=request_id)
    status, _, body = task.result()
    value = json.loads(body)
    if status == 200:
        return dict(state='finished', request_id=request_id, http_status=status, result=value)
    return dict(state='finished', request_id=request_id, http_status=status, error=value['error'])
