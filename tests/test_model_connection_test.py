import asyncio
import json

import httpx
import httpx2
import pytest

from http_observation_helpers import sdk_response
from naiyue_test_agent.application.model_settings.connection_test import probe_connection


@pytest.mark.parametrize('kind,api,native,outcome', [
    ('openai_compatible', 'chat_completions', 'chat/completions', 'passed'),
    ('openai_compatible', 'responses', 'responses', 'passed'),
    ('anthropic', None, 'v1/messages', 'passed'),
    ('ollama', None, 'api/chat', 'passed'),
    ('openai_compatible', 'chat_completions', 'chat/completions', 'failed'),
    ('anthropic', None, 'v1/messages', 'failed'),
    ('ollama', None, 'api/chat', 'failed'),
])
def test_probe_uses_only_one_native_request(monkeypatch, caplog, kind, api, native, outcome):
    seen = []
    root = 'https://gateway.example.invalid/prefix'
    provider = dict(kind=kind, base_url=root)
    if kind != 'ollama':
        provider['api_key'] = 'fixture-private'
    entry = dict(model='synthetic', provider_id='p', max_output_tokens=95)
    if api:
        entry['api'] = api
    data = dict(schema_version=1, default_model_id='m', providers={'p': provider}, models={'m': entry})

    async def upstream(transport, request):
        seen.append((str(request.url), json.loads(request.content)))
        module = httpx2 if isinstance(request, httpx2.Request) else httpx
        if outcome == 'failed':
            return module.Response(307, headers={'Location': 'https://other.example.invalid'})
        if api == 'responses':
            from test_responses_final_arguments import sequence
            response = sequence('final_only')[-1]['response']
            response = {**response, 'output': [{'type': 'message', 'id': 'msg_offline',
                'role': 'assistant', 'status': 'completed',
                'content': [{'type': 'output_text', 'text': 'done', 'annotations': []}]}]}
            return httpx.Response(200, json=response)
        return sdk_response(request, 'openai' if kind == 'openai_compatible' else kind)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, 'handle_async_request', upstream)
    monkeypatch.setattr(httpx2.AsyncHTTPTransport, 'handle_async_request', upstream)
    result = asyncio.run(probe_connection(data, 'm', network=None, timeout=2, output_tokens=128))
    assert result['outcome'] == outcome, result
    assert len(seen) == 1 and seen[0][0] == root + '/' + native
    sent = seen[0][1]
    assert sent['model'] == 'synthetic' and not sent.get('tools')
    assert sent.get('max_tokens', sent.get('max_completion_tokens',
        sent.get('max_output_tokens', (sent.get('options') or {}).get('num_predict')))) == 95
    assert 'fixture-private' not in repr(result) and 'done' not in repr(result)
    assert 'model_http_context_unavailable' not in caplog.text


@pytest.mark.parametrize('api', ['chat_completions', 'responses', None])
def test_probe_matches_existing_root_with_repeated_trailing_slashes(monkeypatch, api):
    kind = 'openai_compatible' if api else 'anthropic'
    root = 'https://gateway.example.invalid/prefix//'
    entry = dict(model='synthetic', provider_id='p') | ({'api': api} if api else {})
    data = dict(schema_version=1, default_model_id='m', models={'m': entry},
                providers={'p': dict(kind=kind, base_url=root, api_key='fixture-private')})
    seen = []

    async def upstream(transport, request):
        seen.append(str(request.url))
        return sdk_response(request, 'responses' if api == 'responses' else 'openai' if api else kind)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, 'handle_async_request', upstream)
    monkeypatch.setattr(httpx2.AsyncHTTPTransport, 'handle_async_request', upstream)
    asyncio.run(probe_connection(data, 'm', network=None, timeout=2, output_tokens=128))
    paths = {'chat_completions': 'chat/completions', 'responses': 'responses', None: 'v1/messages'}
    assert seen == [root + paths[api]]


@pytest.mark.parametrize('with_text', [False, True])
def test_responses_probe_reports_wrapped_refusal_as_failure(monkeypatch, with_text):
    from test_responses_final_arguments import sequence

    async def upstream(transport, request):
        response = sequence('final_only')[-1]['response']
        content = [{'type': 'refusal', 'refusal': 'fixture-refusal'}]
        if with_text:
            content.append({'type': 'output_text', 'text': 'done', 'annotations': []})
        response['output'] = [{'type': 'message', 'id': 'msg_offline', 'role': 'assistant',
                               'status': 'completed', 'content': content}]
        return httpx.Response(200, json=response)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, 'handle_async_request', upstream)
    data = dict(schema_version=1, default_model_id='m',
                providers={'p': dict(kind='openai_compatible', api_key='fixture',
                                     base_url='https://gateway.example.invalid')},
                models={'m': dict(model='synthetic', provider_id='p', api='responses')})
    result = asyncio.run(probe_connection(data, 'm', network=None, timeout=2, output_tokens=128))
    assert (result['outcome'], result['reason']) == ('failed', 'response_error')


@pytest.mark.parametrize('network_mode', ['auto', 'direct'])
def test_ollama_environment_key_is_not_sent_by_probe_or_live_catalog(monkeypatch, network_mode):
    from naiyue_test_agent.model_access import catalog_from_configuration
    from naiyue_test_agent.model_access.configuration import parse_model_configuration
    from naiyue_test_agent.tools.web_settings import NetworkSettings

    monkeypatch.setenv('OLLAMA_API_KEY', 'fixture-unrelated-key')
    seen = []

    async def upstream(transport, request):
        seen.append(request.headers.get('authorization'))
        return sdk_response(request, 'ollama')

    monkeypatch.setattr(httpx.AsyncHTTPTransport, 'handle_async_request', upstream)
    data = dict(schema_version=1, default_model_id='m', models={'m': dict(model='synthetic', provider_id='p')},
                providers={'p': dict(kind='ollama', base_url='https://gateway.example.invalid')})
    network = NetworkSettings(mode=network_mode)

    async def scenario():
        result = await probe_connection(data, 'm', network=network, timeout=2, output_tokens=128)
        assert result['outcome'] == 'passed'
        catalog = catalog_from_configuration(parse_model_configuration(data))
        try:
            catalog.prepare_async_clients(network=network)
            assert (await catalog.get('m').ainvoke('fixture')).text == 'done'
        finally:
            await catalog.aclose()

    asyncio.run(scenario())
    assert seen == [None, None]


@pytest.mark.parametrize('failure,outcome,reason', [
    (400, 'failed', 'bad_request'),
    (401, 'failed', 'authentication_failed'),
    (403, 'failed', 'permission_denied'),
    (404, 'failed', 'not_found'),
    (429, 'failed', 'limit_unspecified'),
    ('timeout', 'failed', 'timeout'),
    ('length', 'inconclusive', 'length'),
])
def test_probe_classifies_failures_without_retry_or_upstream_body(monkeypatch, caplog, failure, outcome, reason):
    calls = []
    config = {
        'schema_version': 1, 'default_model_id': 'main',
        'providers': {'p': {'kind': 'openai_compatible', 'base_url': 'https://gateway.example.invalid/v1',
                            'api_key': 'fixture-probe-secret'}},
        'models': {'main': {'provider_id': 'p', 'model': 'synthetic', 'api': 'chat_completions',
                            'request': {'sdk_max_retries': 3}}},
    }

    async def upstream(transport, request):
        calls.append(request.url.path)
        if failure == 'timeout':
            raise httpx.ReadTimeout('fixture-sensitive-body', request=request)
        if failure == 'length':
            result = sdk_response(request, 'openai').json()
            result['choices'][0]['finish_reason'] = 'length'
            return httpx.Response(200, json=result)
        return httpx.Response(failure, json={'error': {'message': 'fixture-sensitive-body'}})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, 'handle_async_request', upstream)
    result = asyncio.run(probe_connection(config, 'main', network=None, timeout=2, output_tokens=128))
    assert (result['outcome'], result['reason']) == (outcome, reason)
    assert calls == ['/v1/chat/completions']
    assert 'fixture-sensitive-body' not in repr(result) + caplog.text
    assert 'fixture-probe-secret' not in repr(result) + caplog.text


def test_native_anthropic_probe_uses_sdk_default_when_no_root_is_configured(monkeypatch):
    monkeypatch.delenv('ANTHROPIC_BASE_URL', raising=False)
    monkeypatch.delenv('ANTHROPIC_API_URL', raising=False)
    calls = []

    async def upstream(transport, request):
        calls.append((request.url.host, request.url.path))
        return sdk_response(request, 'anthropic')

    monkeypatch.setattr(httpx2.AsyncHTTPTransport, 'handle_async_request', upstream)
    config = {
        'schema_version': 1, 'default_model_id': 'main',
        'providers': {'p': {'kind': 'anthropic', 'api_key': 'fixture-probe-secret'}},
        'models': {'main': {'provider_id': 'p', 'model': 'synthetic'}},
    }
    result = asyncio.run(probe_connection(config, 'main', network=None, timeout=2, output_tokens=128))
    assert result['outcome'] == 'passed'
    assert calls == [('api.anthropic.com', '/v1/messages')]
