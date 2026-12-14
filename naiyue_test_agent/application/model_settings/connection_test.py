"""One bounded native SDK request for a local configuration draft."""

import asyncio
import logging
from time import monotonic

import httpx
from langchain_core.messages import AIMessage, HumanMessage
from langsmith import tracing_context

from naiyue_test_agent.agent_runtime.async_utils import acquire_blocking, await_settled, run_blocking
from naiyue_test_agent.model_access import bind_model_output_limit, catalog_from_configuration
from naiyue_test_agent.model_access.catalog_lifecycle import prepare_owned_clients
from naiyue_test_agent.model_access.configuration import DEFAULT_REQUEST_TIMEOUT_SECONDS, parse_model_configuration
from naiyue_test_agent.model_access.errors import classify_model_failure
from naiyue_test_agent.model_access.stop_reason import normalize_stop_reason

logger = logging.getLogger(__name__)


def _is_refusal(block):
    if block.get('type') == 'non_standard':
        block = block.get('value')
    return isinstance(block, dict) and block.get('type') == 'refusal'


def _outcome(message):
    if not isinstance(message, AIMessage):
        return 'failed', 'response_error'
    stop = normalize_stop_reason(message)
    if stop == 'error' or message.additional_kwargs.get('refusal') or any(
        _is_refusal(block) for block in message.content_blocks
    ):
        return 'failed', 'response_error'
    if message.tool_calls or message.invalid_tool_calls or stop == 'tool_use':
        return 'inconclusive', 'unexpected_tool'
    if stop == 'length':
        return 'inconclusive', 'length'
    if not message.text.strip():
        return 'inconclusive', 'no_text'
    if stop != 'stop':
        return 'inconclusive', 'unknown_stop'
    return 'passed', 'text_received'


def _failure(error):
    status = getattr(error, 'status_code', None)
    if isinstance(status, int) and 300 <= status < 400:
        return 'redirect_rejected'
    if reason := {400: 'bad_request', 401: 'authentication_failed', 403: 'permission_denied',
                  404: 'not_found', 422: 'bad_request', 429: 'limit_unspecified'}.get(status):
        return reason
    return classify_model_failure(error)[1]


async def probe_connection(data, model_id, *, network, timeout, output_tokens):
    start = monotonic()
    entry = data['models'][model_id]
    provider = data['providers'][entry['provider_id']]
    kind, api = provider['kind'], entry.get('api')
    settings = dict(entry.get('request', {}))
    budget = min(timeout, settings.get('timeout_seconds', DEFAULT_REQUEST_TIMEOUT_SECONDS))
    settings['timeout_seconds'] = budget
    if kind != 'ollama':
        settings['sdk_max_retries'] = 0
    config = dict(schema_version=1, default_model_id=model_id,
                  providers={entry['provider_id']: provider},
                  models={model_id: {**entry, 'request': settings}})
    catalog = None
    sent = False
    try:
        parsed = parse_model_configuration(config)
        catalog = await acquire_blocking(catalog_from_configuration, lambda item: item.aclose(), parsed)
        model = catalog.get(model_id)
        await run_blocking(prepare_owned_clients, (model,), catalog._owned_http_clients,
                           network=network, observe_http=False)
        model.cache = False
        if kind in ('openai', 'openai_compatible'):
            sdk = model.root_async_client
            native = 'responses' if api == 'responses' else 'chat/completions'
        else:
            sdk = model._async_client
            native = 'v1/messages' if kind == 'anthropic' else 'api/chat'
        root = sdk._client.base_url if kind == 'ollama' else sdk.base_url
        # Append a slash only when the SDK base URL does not already have one.
        root = str(root)
        expected = httpx.URL((root if root.endswith('/') else root + '/') + native)
        for client, _ in catalog._owned_http_clients:
            client.follow_redirects = False

        async def one_send(request):
            nonlocal sent
            if sent or request.method != 'POST' or httpx.URL(str(request.url)) != expected:
                raise ValueError('probe_request_rejected')
            sent = True

        sdk._client.event_hooks['request'].insert(0, one_send)
        cap = min(parsed.models[model_id]['limit_metadata']['max_output_tokens'], output_tokens)
        with tracing_context(enabled=False):
            async with asyncio.timeout(budget):
                message = await bind_model_output_limit(model, cap).ainvoke(
                    [HumanMessage(content='Reply briefly with OK.')])
        outcome, reason = _outcome(message) if sent else ('failed', 'response_error')
    except Exception as error:
        outcome, reason = 'failed', _failure(error)
        logger.warning('model_connection_test_failed reason=%s error_type=%s', reason, type(error).__name__)
    finally:
        if catalog is not None:
            try:
                await await_settled(catalog.aclose())
            except Exception as error:
                logger.warning('model_connection_test_cleanup_failed error_type=%s', type(error).__name__)
    return dict(outcome=outcome, reason=reason, elapsed_ms=int((monotonic() - start) * 1000))
