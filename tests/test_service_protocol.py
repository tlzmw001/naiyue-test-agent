"""Two authenticated clients share one owner and explicitly bound host APIs."""
import asyncio
from contextlib import asynccontextmanager
from uuid import uuid4

import httpx
import pytest
from langchain_core.messages import AIMessage

from naiyue_test_agent.service.app import create_service_app
from naiyue_test_agent.service.ownership import read_discovery, service_running
from test_async_application import StreamingToolModel
from test_multi_project_runtime import multi_app, projects
from test_service_ownership import options


@asynccontextmanager
async def service_clients(monkeypatch, tmp_path, model, *, shutdown=None, **changes):
    assets = tmp_path / 'assets'
    assets.mkdir()
    (assets / 'index.html').write_text('<html>fixture</html>')
    config = options(tmp_path, **changes)
    @asynccontextmanager
    async def factory():
        async with multi_app(monkeypatch, tmp_path, model) as (application, calls):
            yield application
    app = create_service_app(config, application_factory=factory, shutdown=shutdown)
    async with app.router.lifespan_context(app):
        record = read_discovery(config)
        headers = {'Authorization': f'Bearer {record.access_token}', 'Origin': record.origin}
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                base_url=record.origin, headers=headers) as a:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                    base_url=record.origin, headers=headers) as b:
                yield a, b, app, config
    assert not service_running(config)


def command():
    return {'X-Request-ID': str(uuid4())}


def test_full_window_does_not_block_shutdown(monkeypatch, tmp_path):
    async def scenario():
        calls = []
        async with service_clients(monkeypatch, tmp_path, StreamingToolModel(replies=[]),
                max_receipts=1, shutdown=lambda: calls.append('shutdown')) as (a, b, app, _):
            url = '/api/v1/scopes/chats/sessions'
            created = await a.post(url, json={'model_id': 'A'}, headers=command())
            original = command()
            assert (await a.delete(url + '/' + created.json()['session_id'], headers=original)).status_code == 200
            blocked = await a.post(url, json={'model_id': 'A'}, headers=command())
            assert blocked.status_code == 409
            stop = '/api/v1/shutdown'
            assert (await a.post(stop, headers=original)).status_code == 409
            request = command()
            assert (await a.post(stop, headers={**request, 'Origin': 'https://evil.example'})).status_code == 403
            responses = await asyncio.gather(a.post(stop, headers=request), b.post(stop, headers=request))
            assert [item.status_code for item in responses] == [200, 200]
            assert calls == ['shutdown']
            assert len(app.state.receipts.entries) == 1
            assert app.state.receipts.reserved == 0
            assert blocked.json()['error'] == {'code': 'request_window_full', 'reason': 'service_count'}
            assert (await a.get(url)).json() == []
    asyncio.run(scenario())


def test_full_service_and_delivery_windows_preserve_first_stop_receipt(monkeypatch, tmp_path):
    async def scenario():
        entered, release = asyncio.Event(), asyncio.Event()
        model = StreamingToolModel(replies=[AIMessage(content='done')], entered=entered, release=release)
        async with service_clients(monkeypatch, tmp_path, model, max_receipts=3) as (a, b, app, _):
            base = '/api/v1/scopes/chats'
            sid = (await a.post(base + '/sessions', headers=command(), json={'model_id': 'A'})).json()['session_id']
            headers = command()
            response = await a.post(f'{base}/sessions/{sid}/runs', headers=headers,
                json={'request_id': headers['X-Request-ID'], 'text': 'start'})
            rid = response.json()['run_id']
            endpoint = f'{base}/runs/{rid}/controls'
            try:
                await asyncio.wait_for(entered.wait(), 5)
                queued = command()
                assert (await a.post(endpoint, headers=queued, json={
                    'request_id': queued['X-Request-ID'], 'kind': 'follow_up', 'text': 'keep me'})).status_code == 202
                delivery = app.state.scopes.services['chats'].delivery
                stub = (sid, 'protected')
                delivery.receipts[stub] = ('protected', {'session_id': sid})
                monkeypatch.setattr(delivery, 'settings', delivery.settings.model_copy(update={'max_receipts': 1}))
                headers = command()
                body = {'request_id': headers['X-Request-ID'], 'kind': 'stop'}
                assert len(app.state.receipts.entries) == 3
                first = await a.post(endpoint, headers=headers, json=body)
                assert first.status_code == 202 and first.json()['retained'] == ['keep me']
                repeat = await b.post(endpoint, headers=headers, json=body)
                assert repeat.json() == first.json()
                assert set(delivery.receipts) == {stub}
                assert len(app.state.receipts.entries) == 3
                assert app.state.receipts.stop_command is None
            finally:
                release.set()
    asyncio.run(scenario())


def test_message_receipt_waits_for_durable_registration(monkeypatch, tmp_path):
    from threading import Event

    async def scenario():
        marking, model_entered = asyncio.Event(), asyncio.Event()
        commit, release_model = Event(), asyncio.Event()
        model = StreamingToolModel(replies=[AIMessage(content='done')], entered=model_entered, release=release_model)
        async with service_clients(monkeypatch, tmp_path, model) as (a, _, app, _):
            base = '/api/v1/scopes/chats'
            sid = (await a.post(base + '/sessions', headers=command(), json={'model_id': 'A'})).json()['session_id']
            service = app.state.scopes.services['chats']
            storage = service.application.sessions._persistence.storage
            original = storage.sessions.mark_running
            loop = asyncio.get_running_loop()

            def wait_for_commit(*args, **kwargs):
                loop.call_soon_threadsafe(marking.set)
                assert commit.wait(5)
                return original(*args, **kwargs)

            monkeypatch.setattr(storage.sessions, 'mark_running', wait_for_commit)
            headers = command()
            request_id = headers['X-Request-ID']
            send = asyncio.create_task(a.post(f'{base}/sessions/{sid}/runs', headers=headers,
                json={'request_id': request_id, 'text': 'start'}))
            try:
                await asyncio.wait_for(marking.wait(), 5)
                job = service.delivery.active_by_session[sid]
                assert job.run_id is not None and not job.started.done()
                assert not model.seen
                commit.set()
                reply = await asyncio.wait_for(asyncio.shield(send), 5)
                assert reply.status_code == 202 and reply.json()['run_id'] == job.run_id
                assert storage.sessions.message_admission(sid, request_id)['run_id'] == job.run_id
                await asyncio.wait_for(model_entered.wait(), 5)
            finally:
                commit.set()
                release_model.set()
                await asyncio.gather(send, return_exceptions=True)
    asyncio.run(scenario())


def test_creation_rechecks_session_after_delete_instead_of_returning_stale_201(monkeypatch, tmp_path):
    async def scenario():
        async with service_clients(monkeypatch, tmp_path, StreamingToolModel(replies=[])) as (a, b, _, _):
            url = '/api/v1/scopes/chats/sessions'
            original = command()
            created = await a.post(url, headers=original, json={'model_id': 'A'})
            assert created.status_code == 201
            assert (await b.delete(url + '/' + created.json()['session_id'], headers=command())).status_code == 200
            repeat = await a.post(url, headers=original, json={'model_id': 'A'})
            assert repeat.status_code == 404 and repeat.json()['error']['code'] == 'session_not_found'
            assert (await a.get(url)).json() == []
    asyncio.run(scenario())


def test_handshake_and_existing_auth_boundaries(monkeypatch, tmp_path):
    async def scenario():
        async with service_clients(monkeypatch, tmp_path, StreamingToolModel(replies=[])) as (a, b, app, config):
            body = config.identity.model_dump(mode='json')
            x = await a.post('/api/v1/handshake', json=body)
            y = await b.post('/api/v1/handshake', json=body)
            assert x.status_code == 200 and x.json() == y.json()
            assert x.json()['instance_id'] == read_discovery(config).instance_id
            assert 'access_token' not in x.text
            for patch, code in [({'product_version': 'different'}, 'service_version_mismatch'),
                    ({'protocol_version': 99}, 'service_protocol_mismatch'),
                    ({'data_dir': '/another'}, 'service_data_dir_mismatch'),
                    ({'config_paths': {'models': '/other', 'settings': str(config.settings_path)}}, 'service_config_mismatch')]:
                response = await a.post('/api/v1/handshake', json={**body, **patch})
                assert response.status_code == 409 and response.json()['error']['code'] == code
            url = '/api/v1/scopes/chats/sessions'
            assert (await a.get(url, headers={'Authorization': ''})).status_code == 401
            assert (await a.get(url, headers={'Host': 'evil.example'})).status_code == 403
            assert (await a.post(url, json={'model_id': 'A'}, headers={**command(), 'Origin': 'https://evil.example'})).status_code == 403
            assert app.state.scopes.services == {}
    asyncio.run(scenario())


def test_two_clients_share_chats_run_receipt_history_and_events(monkeypatch, tmp_path):
    async def scenario():
        model = StreamingToolModel(replies=[AIMessage(content='answer')])
        async with service_clients(monkeypatch, tmp_path, model) as (a, b, app, _):
            base = '/api/v1/scopes/chats'
            headers = command()
            first, duplicate = await asyncio.gather(
                a.post(base + '/sessions', json={'model_id': 'A'}, headers=headers),
                b.post(base + '/sessions', json={'model_id': 'A'}, headers=headers))
            assert first.status_code == duplicate.status_code == 201
            assert first.json() == duplicate.json()
            sid = first.json()['session_id']
            assert len((await b.get(base + '/sessions')).json()) == 1
            body = {'request_id': str(uuid4()), 'text': 'question'}
            headers = {'X-Request-ID': body['request_id']}
            start, repeat = await asyncio.gather(
                a.post(f'{base}/sessions/{sid}/runs', json=body, headers=headers),
                b.post(f'{base}/sessions/{sid}/runs', json=body, headers=headers))
            assert start.status_code == repeat.status_code == 202
            assert start.json() == repeat.json()
            rid = start.json()['run_id']
            x, y = await asyncio.gather(a.get(f'{base}/runs/{rid}/events'), b.get(f'{base}/runs/{rid}/events'))
            assert x.text == y.text and 'run_finished' in x.text
            assert len(model.seen) == 1
            view = (await b.get(f'{base}/sessions/{sid}')).json()
            assert [m['content'] for m in view['messages']] == ['question', 'answer']
            conflict = await b.post(f'{base}/sessions/{sid}/runs', json={**body, 'text': 'changed'}, headers=headers)
            assert conflict.status_code == 409 and conflict.json()['error']['code'] == 'request_id_conflict'
            cursor = (await b.get(f'{base}/runs/{rid}')).json()['last_sequence']
            assert (await a.get(f'{base}/runs/{rid}/events?after={cursor}')).text == ''
            assert len(app.state.scopes.services) == 1
    asyncio.run(scenario())


def test_scoped_projects_do_not_leak_ids_and_chats_cannot_open_project_history(monkeypatch, tmp_path):
    async def scenario():
        async with service_clients(monkeypatch, tmp_path, StreamingToolModel(replies=[])) as (a, b, app, _):
            (pa, _), (pb, _) = await projects(app.state.application, tmp_path)
            left, right = f'/api/v1/scopes/{pa.project_id}', f'/api/v1/scopes/{pb.project_id}'
            sid = (await a.post(left + '/sessions', json={'model_id': 'A'}, headers=command())).json()['session_id']
            assert (await b.get(right + f'/sessions/{sid}')).status_code == 404
            assert (await b.get('/api/v1/scopes/chats' + f'/sessions/{sid}/messages')).status_code == 404
            assert (await b.get('/api/v1/scopes/unknown/sessions')).status_code == 404
            assert (await b.get(left + '/models')).json()['model_ids'] == ['A']
            assert len((await a.get('/api/v1/projects')).json()['items']) == 2
            assert (await b.get(right + '/sessions')).json() == []
    asyncio.run(scenario())


def test_mutations_require_consistent_ids_and_receipts_are_bounded(monkeypatch, tmp_path):
    async def scenario():
        async with service_clients(monkeypatch, tmp_path, StreamingToolModel(replies=[]), max_receipts=1) as (a, b, _, _):
            url = '/api/v1/scopes/chats/sessions'
            assert (await a.post(url, json={'model_id': 'A'})).status_code == 422
            assert (await a.post(url, json={'model_id': 'A'}, headers={'X-Request-ID': 'invalid'})).status_code == 422
            headers = command()
            first = await a.post(url, json={'model_id': 'A'}, headers=headers)
            assert first.status_code == 201
            assert (await b.post(url, json={'model_id': 'A'}, headers=headers)).json() == first.json()
            deleted = url + '/' + first.json()['session_id']
            protected = command()
            result = await a.delete(deleted, headers=protected)
            assert result.status_code == 200
            assert (await b.delete(deleted, headers=protected)).json() == result.json()
            full = await a.post(url, json={'model_id': 'A'}, headers=command())
            assert full.status_code == 409 and full.json()['error'] == {'code': 'request_window_full', 'reason': 'service_count'}
            assert (await b.get(url)).json() == []
    asyncio.run(scenario())


def test_project_management_commands_reuse_operation_contract(monkeypatch, tmp_path):
    async def scenario():
        async with service_clients(monkeypatch, tmp_path, StreamingToolModel(replies=[])) as (a, b, _, _):
            root = tmp_path / 'local'
            root.mkdir()
            headers = command()
            body = {'root': str(root), 'trusted': True, 'name': 'Local'}
            first = await a.post('/api/v1/projects/local', json=body, headers=headers)
            repeat = await b.post('/api/v1/projects/local', json=body, headers=headers)
            assert first.status_code == 201 and first.json() == repeat.json()
            pid = first.json()['project_id']
            assert (await b.get(f'/api/v1/projects/{pid}')).json()['name'] == 'Local'
            assert not (root / '.naiyue/workspace.json').exists()
            assert (await a.patch(f'/api/v1/projects/{pid}', json={'name': 'Renamed'}, headers=command())).status_code == 200
            assert (await b.get(f'/api/v1/projects/{pid}')).json()['name'] == 'Renamed'
    asyncio.run(scenario())


def test_receipt_byte_budget_refuses_new_effects_before_execution(monkeypatch, tmp_path):
    async def scenario():
        async with service_clients(monkeypatch, tmp_path, StreamingToolModel(replies=[]),
                max_frame_bytes=1024, receipt_cache_bytes=1024) as (a, b, _, _):
            url = '/api/v1/scopes/chats/sessions'
            headers = command()
            first = await a.post(url, json={'model_id': 'A'}, headers=headers)
            assert first.status_code == 201
            assert (await b.post(url, json={'model_id': 'A'}, headers=headers)).json() == first.json()
            deleted = url + '/' + first.json()['session_id']
            protected = command()
            result = await a.delete(deleted, headers=protected)
            assert result.status_code == 200
            assert (await b.delete(deleted, headers=protected)).json() == result.json()
            full = await a.post(url, json={'model_id': 'A'}, headers=command())
            assert full.status_code == 409 and full.json()['error'] == {'code': 'request_window_full', 'reason': 'service_bytes'}
            assert (await b.get(url)).json() == []
    asyncio.run(scenario())


def test_handshake_is_authenticated_and_bounded_before_body_parsing(monkeypatch, tmp_path):
    async def scenario():
        async with service_clients(monkeypatch, tmp_path, StreamingToolModel(replies=[]), max_frame_bytes=1024) as (a, _, app, _):
            huge = {'padding': 'x' * 4096}
            assert (await a.post('/api/v1/handshake', json=huge, headers={'Authorization': ''})).status_code == 401
            assert (await a.post('/api/v1/handshake', json=huge)).status_code == 413
            assert app.state.scopes.services == {}
            for invalid in (12, [], {}):
                response = await a.post('/api/v1/scopes/chats/sessions',
                    json={'model_id': 'A', 'request_id': invalid}, headers=command())
                assert response.status_code == 422
    asyncio.run(scenario())


def test_mcp_refresh_reads_the_service_settings_source(monkeypatch, tmp_path):
    from unittest.mock import AsyncMock
    async def scenario():
        async with service_clients(monkeypatch, tmp_path, StreamingToolModel(replies=[])) as (a, _, app, config):
            service = await app.state.scopes.get('chats')
            refresh = AsyncMock(return_value={'servers': []})
            monkeypatch.setattr(service.application.mcp, 'refresh', refresh)
            result = await a.post('/api/v1/scopes/chats/mcp/refresh', json={}, headers=command())
            assert result.status_code == 200
            refresh.assert_awaited_once_with(config.settings_path)
    asyncio.run(scenario())


def test_scoped_replay_expiry_requires_snapshot_without_stopping_run(monkeypatch, tmp_path):
    async def scenario():
        async with service_clients(monkeypatch, tmp_path, StreamingToolModel(replies=[AIMessage(content='answer')])) as (a, b, app, _):
            base = '/api/v1/scopes/chats'
            service = await app.state.scopes.get('chats')
            service.delivery.settings = service.settings.model_copy(update={'event_capacity': 2})
            sid = (await a.post(base + '/sessions', json={'model_id': 'A'}, headers=command())).json()['session_id']
            body = {'request_id': str(uuid4()), 'text': 'question'}
            run = (await a.post(f'{base}/sessions/{sid}/runs', json=body,
                headers={'X-Request-ID': body['request_id']})).json()['run_id']
            await service.delivery.wait(run)
            expired = await b.get(f'{base}/runs/{run}/events?after=0')
            assert expired.status_code == 409 and expired.json()['error']['code'] == 'resync_required'
            view = (await b.get(f'{base}/sessions/{sid}')).json()
            assert [m['content'] for m in view['messages']] == ['question', 'answer']
            assert view['live']['status'] == 'completed'
            assert (await a.get('/api/v1/scopes/00000000-0000-0000-0000-000000000000/runs/' + run)).status_code == 404
    asyncio.run(scenario())


def test_refresh_models_updates_already_open_scope_and_keeps_last_good_catalog(monkeypatch, tmp_path):
    from naiyue_test_agent import application
    from naiyue_test_agent.model_access import ModelCatalog, ModelConfigError

    async def scenario():
        old = StreamingToolModel(replies=[AIMessage(content='old')])
        new = StreamingToolModel(replies=[AIMessage(content='new')])
        async with service_clients(monkeypatch, tmp_path, old) as (client, other, _, _):
            scope = '/api/v1/scopes/chats'
            sid = (await client.post(scope + '/sessions', headers=command(), json={'model_id': 'A'})).json()['session_id']
            monkeypatch.setattr(application, 'load_model_catalog', lambda _: ModelCatalog('B', {'A': new, 'B': new}))
            refreshed = await client.post('/api/v1/models/refresh', headers=command(), json={})
            assert refreshed.status_code == 200
            assert refreshed.json()['model_ids'] == ['A', 'B']
            assert (await other.get(scope + '/models')).json()['default_model_id'] == 'B'
            def invalid(_):
                raise ModelConfigError('fixture invalid')
            monkeypatch.setattr(application, 'load_model_catalog', invalid)
            rejected = await client.post('/api/v1/models/refresh', headers=command(), json={})
            assert rejected.status_code == 422
            assert (await other.get(scope + '/models')).json()['model_ids'] == ['A', 'B']
            headers = command()
            run = await client.post(f'{scope}/sessions/{sid}/runs', headers=headers,
                                    json={'text': 'test', 'request_id': headers['X-Request-ID']})
            assert run.status_code == 202
            await client.get(f"{scope}/runs/{run.json()['run_id']}/events")
            assert not old.seen and len(new.seen) == 1

    asyncio.run(scenario())


@pytest.mark.parametrize('removed', ['model', 'thinking'])
def test_reopened_session_can_repair_unsupported_model_configuration(monkeypatch, tmp_path, removed):
    from naiyue_test_agent import application
    from naiyue_test_agent.model_access import ModelCatalog

    async def scenario():
        model = StreamingToolModel(replies=[AIMessage(content='saved answer'), AIMessage(content='new answer')])
        async with service_clients(monkeypatch, tmp_path, model) as (client, _, app, _):
            source = tmp_path / 'project'
            source.mkdir()
            project = await app.state.application.projects.add_local(str(source), trusted=True, operation_id=str(uuid4()))
            scope = '/api/v1/scopes/' + project.project_id
            sid = (await client.post(scope + '/sessions', headers=command(), json={'model_id': 'A'})).json()['session_id']
            endpoint = f'{scope}/sessions/{sid}'

            async def send(text):
                headers = command()
                return await client.post(endpoint + '/runs', headers=headers,
                                         json={'text': text, 'request_id': headers['X-Request-ID']})

            initial = await send('saved question')
            assert initial.status_code == 202
            await client.get(f"{scope}/runs/{initial.json()['run_id']}/events")
            if removed == 'thinking':
                catalog = app.state.application._lifetime._catalog
                catalog._thinking_capabilities['A'] = {'kind': 'openai', 'levels': ('high',)}
                changed = await client.patch(endpoint + '/thinking', headers=command(),
                                             json={'model_id': 'A', 'thinking_level': 'high'})
                assert changed.status_code == 200, changed.json()
            await app.state.scopes.close_project(project.project_id)
            replacement = 'B' if removed == 'model' else 'A'
            monkeypatch.setattr(application, 'load_model_catalog', lambda _: ModelCatalog(replacement, {replacement: model}))
            assert (await client.post('/api/v1/models/refresh', headers=command(), json={})).status_code == 200
            prepared = (await client.post(endpoint + '/prepare', headers=command())).json()
            assert prepared['model_id'] == 'A'
            assert not prepared['can_run']
            assert not prepared.get('recovery')
            assert [message['content'] for message in prepared['messages']] == ['saved question', 'saved answer']
            blocked = await send('blocked question')
            assert blocked.status_code == 409, blocked.json()
            if removed == 'thinking':
                assert prepared['thinking_level'] == 'high'
                changed = await client.patch(endpoint + '/thinking', headers=command(),
                                             json={'model_id': 'A', 'thinking_level': 'model_default'})
            else:
                changed = await client.patch(endpoint + '/model', headers=command(), json={'model_id': 'B'})
            assert changed.status_code == 200, changed.json()
            repaired = (await client.get(endpoint)).json()
            assert repaired['model_id'] == replacement and repaired['can_run']
            assert repaired['thinking_level'] == 'model_default'
            assert repaired['messages'] == prepared['messages']
            continued = await send('next question')
            assert continued.status_code == 202, continued.json()
            await client.get(f"{scope}/runs/{continued.json()['run_id']}/events")
            assert len(model.seen) == 2

    asyncio.run(scenario())


@pytest.mark.parametrize('other_tools', [[], ['unrecognized_tool']])
def test_ready_project_session_ignores_only_retired_cloud_read_tool(monkeypatch, tmp_path, other_tools):
    import json
    import sqlite3
    from contextlib import closing

    async def scenario():
        model = StreamingToolModel(replies=[AIMessage(content='old answer'), AIMessage(content='new answer')])
        async with service_clients(monkeypatch, tmp_path, model) as (client, _, app, _):
            source = tmp_path / 'project'
            source.mkdir()
            project = await app.state.application.projects.add_local(str(source), trusted=True, operation_id=str(uuid4()))
            scope = '/api/v1/scopes/' + project.project_id
            sid = (await client.post(scope + '/sessions', headers=command(), json={'model_id': 'A'})).json()['session_id']
            endpoint = f'{scope}/sessions/{sid}'

            async def send(text):
                headers = command()
                started = await client.post(endpoint + '/runs', headers=headers,
                                            json={'text': text, 'request_id': headers['X-Request-ID']})
                assert started.status_code == 202, started.json()
                await client.get(f"{scope}/runs/{started.json()['run_id']}/events")

            await send('old question')
            await app.state.scopes.close_project(project.project_id)
            with closing(sqlite3.connect(project.database_path)) as connection, connection:
                connection.execute('UPDATE naiyue_sessions SET active_tool_names_json=? WHERE session_id=?',
                                   (json.dumps(['cloud_result_read', *other_tools]), sid))
            prepared = (await client.post(endpoint + '/prepare', headers=command())).json()
            assert [row['content'] for row in prepared['messages']] == ['old question', 'old answer']
            if other_tools:
                assert not prepared['can_run']
                assert prepared['recovery']['reason'] == 'saved_configuration_unavailable'
            else:
                assert prepared['can_run'] and 'recovery' not in prepared
                assert prepared['active_tools'] == []
                await send('new question')
                assert 'old question' in [message.content for message in model.seen[-1]]

    asyncio.run(scenario())
