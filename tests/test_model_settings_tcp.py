"""Model settings acceptance over authenticated TCP with a real Ollama adapter."""

import asyncio
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from threading import Event, Thread
import time
from uuid import uuid4

import httpx
import pytest

from naiyue_test_agent.service.ownership import read_discovery
from naiyue_test_agent.service.settings import ServiceError, ServiceOptions
from terminal_service_helpers import TerminalService

CONFIG = '/api/v1/models/config'


def until(read, ready):
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        value = read()
        if ready(value):
            return value
        time.sleep(0.025)
    pytest.fail('Timed out waiting for the model settings scenario')


def test_model_settings_over_tcp_switches_project_and_terminal_requests(tmp_path):
    calls = []
    entered, release = Event(), Event()

    class OllamaStub(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            calls.append((self.path, body['model'], self.headers.get('Authorization')))
            if body['model'] in {'probe-only', 'blocked'}:
                entered.set()
                if not release.wait(15):
                    self.send_error(503)
                    return
            data = (json.dumps({
                'model': body['model'], 'message': {'role': 'assistant', 'content': 'fixture reply'},
                'done': True, 'done_reason': 'stop', 'eval_count': 3, 'prompt_eval_count': 4,
            }) + '\n').encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/x-ndjson' if body.get('stream') else 'application/json')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_):
            pass

    assets = tmp_path / 'assets'
    assets.mkdir()
    (assets / 'index.html').write_text('<title>Fixture</title>', encoding='utf-8')
    options = ServiceOptions(data_dir=tmp_path / 'state', config_path=tmp_path / 'custom-models.json',
                             settings_path=tmp_path / 'settings.toml', frontend_dist=assets)
    with ThreadingHTTPServer(('127.0.0.1', 0), OllamaStub) as upstream:
        serving = Thread(target=upstream.serve_forever)
        serving.start()
        try:
            with TerminalService(options) as service, closing(service.client()) as cli, closing(service.client()) as web:
                cli.bind('chats')

                def save(view, change):
                    return web.request('POST', CONFIG + '/save', json={
                        'request_id': str(uuid4()), 'revision': view['revision'], 'change': change,
                    })

                def change_model(model, op='update'):
                    return {'model': {'op': op, 'id': 'main', 'entry': {'provider_id': 'ollama', 'model': model}}}

                missing = web.request('GET', CONFIG)
                assert missing['state'] == 'missing'
                initial = change_model('before', 'create')
                initial['provider'] = {'op': 'create', 'id': 'ollama', 'family': 'ollama',
                                       'base_url': f'http://127.0.0.1:{upstream.server_port}'}
                assert save(missing, initial)['applied']
                assert calls == []
                before = options.config_path.read_bytes()
                if os.name != 'nt':
                    assert options.config_path.stat().st_mode & 0o077 == 0
                assert list(tmp_path.glob('*.json')) == [options.config_path]
                with pytest.raises(ServiceError, match='model_config_conflict'):
                    save(missing, initial)
                assert options.config_path.read_bytes() == before

                view = web.request('GET', CONFIG)
                record = read_discovery(service.options)
                key = str(uuid4())

                async def disconnect_probe():
                    headers = {'Authorization': 'Bearer ' + record.access_token, 'Origin': record.origin,
                               'X-Service-Instance': record.instance_id, 'X-Request-ID': key}
                    async with httpx.AsyncClient(base_url=record.origin, headers=headers, trust_env=False) as browser:
                        post = asyncio.create_task(browser.post(CONFIG + '/test', json={
                            'request_id': key, 'revision': view['revision'], 'test_model_id': 'main',
                            'change': change_model('probe-only'),
                        }))
                        try:
                            assert await asyncio.to_thread(entered.wait, 10)
                        finally:
                            post.cancel()
                            await asyncio.gather(post, return_exceptions=True)

                asyncio.run(disconnect_probe())
                receipt = CONFIG + '/requests/test/' + key
                try:
                    assert web.request('GET', receipt)['state'] == 'running'
                    assert options.config_path.read_bytes() == before
                    assert cli.request('GET', '/sessions') == []
                finally:
                    release.set()
                result = until(lambda: web.request('GET', receipt), lambda value: value['state'] == 'finished')
                assert result['result']['outcome'] == 'passed'
                assert calls == [('/api/chat', 'probe-only', None)]

                # Both project hosts and the existing terminal connection are open before publishing.
                project_sessions = []
                for name in ('first', 'second'):
                    root = tmp_path / name
                    root.mkdir()
                    project = web.request('POST', '/api/v1/projects/local', json={'root': str(root), 'trusted': True})
                    web.bind(project['project_id'])
                    session = web.request('POST', '/sessions', json={'model_id': 'main'})
                    project_sessions.append((project['project_id'], session['session_id']))
                sid = cli.request('POST', '/sessions', json={'model_id': 'main'})['session_id']
                assert cli.run(sid, 'terminal before')['run']['status'] == 'completed'
                assert all(model == 'before' for _, model, _ in calls[1:])
                assert len(calls) > 1

                assert save(view, change_model('blocked'))['applied']
                entered.clear()
                release.clear()
                web.bind(project_sessions[0][0])
                run = web.request('POST', f'/sessions/{project_sessions[0][1]}/runs',
                                  json={'request_id': str(uuid4()), 'text': 'hold this run'})
                try:
                    assert entered.wait(10)
                    current = web.request('GET', CONFIG)
                    file_during_run = options.config_path.read_bytes()
                    with pytest.raises(ServiceError, match='model_config_refresh_busy'):
                        save(current, change_model('after'))
                    assert options.config_path.read_bytes() == file_during_run
                finally:
                    release.set()
                assert web.wait(project_sessions[0][1], run['run_id'])['run']['status'] == 'completed'
                def publish_when_idle():
                    try:
                        return save(current, change_model('after'))
                    except ServiceError as error:
                        if error.code != 'model_config_refresh_busy':
                            raise
                        return None

                count = len(calls)
                saved = until(publish_when_idle, lambda value: value is not None)
                assert len(calls) == count
                assert web.request('GET', CONFIG + '/requests/save/' + saved['request_id'])['result'] == saved

                for scope, session_id in project_sessions:
                    web.bind(scope)
                    count = len(calls)
                    assert web.run(session_id, 'project after')['run']['status'] == 'completed'
                    assert calls[count:] and all(call == ('/api/chat', 'after', None) for call in calls[count:])
                    history = web.history(session_id)['messages']
                    assert any('project after' in str(message.get('content')) for message in history)
                    if scope == project_sessions[0][0]:
                        assert any('hold this run' in str(message.get('content')) for message in history)
                count = len(calls)
                assert cli.run(sid, 'terminal after')['run']['status'] == 'completed'
                assert calls[count:] and all(call == ('/api/chat', 'after', None) for call in calls[count:])
                assert not list(tmp_path.glob('.model-settings-*.tmp'))

            with TerminalService(options) as restarted, closing(restarted.client()) as client:
                snapshot = client.request('GET', CONFIG)
                assert snapshot['models'][0]['entry']['model'] == 'after'
                with pytest.raises(ServiceError, match='model_config_request_not_found'):
                    client.request('GET', receipt)
        finally:
            release.set()
            upstream.shutdown()
            serving.join(10)
