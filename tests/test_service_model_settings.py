import asyncio
import json
from uuid import uuid4

import httpx

from naiyue_test_agent.service.app import create_service_app
from naiyue_test_agent.service.ownership import read_discovery
from test_model_settings import first
from test_service_ownership import options

URL = '/api/v1/models/config'


def test_first_save_is_live_and_can_be_reconciled(tmp_path):
    async def scenario():
        assets = tmp_path / 'assets'
        assets.mkdir()
        config = options(tmp_path, config_path=tmp_path / 'models.json')
        app = create_service_app(config)
        async with app.router.lifespan_context(app):
            record = read_discovery(config)
            auth = {'Authorization': 'Bearer ' + record.access_token, 'Origin': record.origin}
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                         base_url=record.origin, headers=auth) as client:
                assert (await client.get(URL)).status_code == 409
                client.headers['X-Service-Instance'] = record.instance_id
                view = (await client.get(URL)).json()
                assert view['state'] == 'missing'
                request_id = str(uuid4())
                change = first().model_dump(exclude_unset=True)
                change['provider']['api_key'] = 'fixture-private'
                body = dict(request_id=request_id, revision=view['revision'], change=change)
                headers = {'X-Request-ID': request_id}
                saved = await client.post(URL + '/save', json=body, headers=headers)
                assert saved.status_code == 200, saved.text
                assert saved.json()['applied']
                assert app.state.application.models.default_id == 'test.v1'
                assert (await client.get(URL + '/requests/save/' + request_id)).json()['result'] == saved.json()
                assert (await client.get(URL + '/requests/test/' + request_id)).status_code == 404
                assert (await client.post(URL + '/save', json=body, headers=headers)).json() == saved.json()
                new_id = str(uuid4())
                conflict = await client.post(URL + '/save', json={**body, 'request_id': new_id},
                                             headers={'X-Request-ID': new_id})
                assert conflict.status_code == 409
                assert 'fixture-private' not in (await client.get(URL)).text
    asyncio.run(scenario())


def test_unsaved_probe_replays_once_and_does_not_publish(tmp_path, monkeypatch):
    import httpx2
    from http_observation_helpers import sdk_response

    async def scenario():
        sent = []
        async def respond(transport, request):
            sent.append((request.url.path, request.headers['x-api-key']))
            return sdk_response(request, 'anthropic')

        monkeypatch.setattr(httpx2.AsyncHTTPTransport, 'handle_async_request', respond)
        (tmp_path / 'assets').mkdir()
        config = options(tmp_path)
        app = create_service_app(config)
        async with app.router.lifespan_context(app):
            record = read_discovery(config)
            auth = {'Authorization': 'Bearer ' + record.access_token, 'Origin': record.origin,
                    'X-Service-Instance': record.instance_id}
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                         base_url=record.origin, headers=auth) as client:
                revision = (await client.get(URL)).json()['revision']
                request_id = str(uuid4())
                change = first().model_dump(exclude_unset=True)
                change['provider']['api_key'] = 'fixture-private'
                body = dict(request_id=request_id, revision=revision, change=change, test_model_id='test.v1')
                headers = {'X-Request-ID': request_id}
                a, b = await asyncio.gather(*(
                    client.post(URL + '/test', json=body, headers=headers) for _ in range(2)))
                assert a.status_code == b.status_code == 200
                assert a.json() == b.json()
                assert a.json()['outcome'] == 'passed'
                assert sent == [('/anthropic/v1/messages', 'fixture-private')]
                assert (await client.get(URL + '/requests/test/' + request_id)).json()['result'] == a.json()
                assert not config.config_path.exists()
                assert (await client.get(URL)).json()['revision'] == revision
                assert 'fixture-private' not in a.text
                stale = await client.post(URL + '/test', json={**body, 'test_model_id': 'other'}, headers=headers)
                assert stale.status_code == 409
    asyncio.run(scenario())


def test_atomic_replace_failure_preserves_file_and_live_catalog(tmp_path, monkeypatch):
    from naiyue_test_agent.application.model_settings import local_file as model_settings_file

    async def scenario():
        (tmp_path / 'assets').mkdir()
        config = options(tmp_path)
        app = create_service_app(config)
        async with app.router.lifespan_context(app):
            record = read_discovery(config)
            headers = {'Authorization': 'Bearer ' + record.access_token, 'Origin': record.origin,
                       'X-Service-Instance': record.instance_id}
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                         base_url=record.origin, headers=headers) as client:
                async def save(change):
                    view = (await client.get(URL)).json()
                    key = str(uuid4())
                    return await client.post(URL + '/save', headers={'X-Request-ID': key},
                                             json=dict(revision=view['revision'], request_id=key, change=change))
                change = first().model_dump(exclude_unset=True)
                change['provider']['api_key'] = 'fixture-private'
                assert (await save(change)).status_code == 200
                before = config.config_path.read_bytes()
                current = app.state.application.models._catalog.get('test.v1')

                def fail_replace(*args):
                    raise OSError('fixture replace failure')

                monkeypatch.setattr(model_settings_file.os, 'replace', fail_replace)
                response = await save({'model': {'op': 'update', 'id': 'test.v1',
                                                 'entry': {'provider_id': '团队', 'model': 'changed'}}})
                assert response.status_code == 503
                assert config.config_path.read_bytes() == before
                assert app.state.application.models._catalog.get('test.v1') is current
                assert not list(tmp_path.glob('.model-settings-*.tmp'))
                monkeypatch.undo()
    asyncio.run(scenario())


def test_save_rechecks_admission_after_staging(tmp_path, monkeypatch):
    from naiyue_test_agent.application.service_application import DeferredModels, ModelRefreshBusy
    from naiyue_test_agent.application.sessions.run_admission import RunAdmission
    from naiyue_test_agent.contracts.model_settings import SaveInput
    from naiyue_test_agent.model_access import ModelCatalog
    from naiyue_test_agent.settings import AppSettings
    import pytest

    async def scenario():
        path = tmp_path / 'models.json'
        models = DeferredModels(path)
        admission = RunAdmission(1)
        pending = False
        entered, release = asyncio.Event(), asyncio.Event()
        prepare = models._prepare

        async def delayed(on_prepared=None, **kwargs):
            entered.set()
            await release.wait()
            return await prepare(on_prepared, **kwargs)

        monkeypatch.setattr(models, '_prepare', delayed)
        previous = ModelCatalog('old', {})
        models.value = previous
        command = SaveInput(request_id=str(uuid4()), revision=models.editor.revision(None), change=first())
        task = asyncio.create_task(models.refresh(AppSettings(), admission, save=command,
            frame_limit=8192, background_busy=lambda: pending))
        try:
            await entered.wait()
            pending = True
            release.set()
            with pytest.raises(ModelRefreshBusy):
                await task
            assert models.value is previous and not path.exists()
            assert not list(tmp_path.glob('.model-settings-*.tmp'))
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            await models.aclose()
    asyncio.run(scenario())


def test_invalid_address_and_prepare_rejection_do_not_consume_receipts(tmp_path, monkeypatch):
    from naiyue_test_agent.model_access import ModelCatalog

    async def scenario():
        (tmp_path / 'assets').mkdir()
        config = options(tmp_path).model_copy(update={'max_receipts': 1})
        app = create_service_app(config)
        async with app.router.lifespan_context(app):
            record = read_discovery(config)
            auth = {'Authorization': 'Bearer ' + record.access_token, 'Origin': record.origin,
                    'X-Service-Instance': record.instance_id}
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                         base_url=record.origin, headers=auth) as client:
                revision = (await client.get(URL)).json()['revision']

                async def save(address):
                    key = str(uuid4())
                    change = first().model_dump(exclude_unset=True)
                    change['provider'].update(api_key='fixture-private', base_url=address)
                    return await client.post(URL + '/save', headers={'X-Request-ID': key},
                                             json=dict(request_id=key, revision=revision, change=change))

                bad = await save('https://😄.invalid')
                assert bad.status_code == 422, bad.text
                assert bad.json()['error']['reason'] == 'provider_url_invalid'
                with monkeypatch.context() as patch:
                    def reject(*args, **kwargs):
                        raise httpx.InvalidURL('fixture')
                    patch.setattr(ModelCatalog, 'prepare_async_clients', reject)
                    refused = await save('https://gateway.example.invalid')
                    assert refused.status_code == 422, refused.text
                assert not config.config_path.exists()
                assert not app.state.receipts.entries
                assert (await save('https://gateway.example.invalid')).status_code == 200

    asyncio.run(scenario())


def test_save_reads_both_file_versions_off_event_loop(tmp_path, monkeypatch):
    import threading
    from naiyue_test_agent.application.service_application import DeferredModels
    from naiyue_test_agent.application.sessions.run_admission import RunAdmission
    from naiyue_test_agent.contracts.model_settings import SaveInput
    from naiyue_test_agent.settings import AppSettings

    async def scenario():
        models = DeferredModels(tmp_path / 'models.json')
        original = models.editor.raw
        loop_thread = threading.get_ident()
        reads = []

        def record():
            reads.append(threading.get_ident())
            return original()

        monkeypatch.setattr(models.editor, 'raw', record)
        command = SaveInput(request_id=str(uuid4()), revision=models.editor.revision(None), change=first())
        try:
            await models.refresh(AppSettings(), RunAdmission(1), save=command, frame_limit=8192)
            assert len(reads) == 2 and loop_thread not in reads
        finally:
            await models.aclose()

    asyncio.run(scenario())


def test_shared_key_rotation_and_split_route_each_probe_to_its_own_connection(tmp_path, monkeypatch):
    import httpx2
    from http_observation_helpers import sdk_response

    async def scenario():
        calls = []
        async def respond(transport, request):
            body = json.loads(await request.aread())
            calls.append((request.url.host, body['model'], request.headers.get('x-api-key')))
            return sdk_response(request, 'anthropic')

        monkeypatch.setattr(httpx2.AsyncHTTPTransport, 'handle_async_request', respond)
        (tmp_path / 'assets').mkdir()
        config = options(tmp_path)
        app = create_service_app(config)
        async with app.router.lifespan_context(app):
            record = read_discovery(config)
            auth = {'Authorization': 'Bearer ' + record.access_token, 'Origin': record.origin,
                    'X-Service-Instance': record.instance_id}
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                         base_url=record.origin, headers=auth) as client:
                async def send(action, change=None, **fields):
                    revision = (await client.get(URL)).json()['revision']
                    key = str(uuid4())
                    return await client.post(URL + '/' + action, headers={'X-Request-ID': key}, json={
                        'revision': revision, 'request_id': key, 'change': change or {}, **fields})

                initial = first().model_dump(exclude_unset=True)
                original = initial['provider']
                original['api_key'] = 'fixture-private'
                assert (await send('save', initial)).status_code == 200
                other = {'op': 'create', 'id': 'other', 'entry': {'provider_id': '团队', 'model': 'second'}}
                assert (await send('save', {'model': other})).status_code == 200
                assert (await send('save', {'provider': {**original, 'op': 'update', 'api_key': 'fixture-rotated'}})).status_code == 200
                assert calls == []
                async def test_both():
                    for model in ('test.v1', 'other'):
                        result = await send('test', test_model_id=model)
                        assert result.status_code == 200 and result.json()['outcome'] == 'passed'

                await test_both()
                split = {'provider': {**original, 'id': 'split', 'base_url': 'https://split.example.invalid',
                                      'api_key': 'fixture-split'},
                         'model': {**other, 'op': 'update', 'entry': {**other['entry'], 'provider_id': 'split'}}}
                assert (await send('save', split)).status_code == 200
                edit = {'provider': {'id': '团队', 'op': 'update', 'family': 'anthropic',
                                     'base_url': 'https://moved.example.invalid'}}
                before = config.config_path.read_bytes()
                for action, fields in [('save', {}), ('test', {'test_model_id': 'test.v1'})]:
                    response = await send(action, edit, **fields)
                    assert response.status_code == 422
                    assert response.json()['error']['reason'] == 'provider_key_required'
                assert len(calls) == 2 and config.config_path.read_bytes() == before
                edit['provider']['api_key'] = 'fixture-moved'
                assert (await send('save', edit)).status_code == 200
                assert len(calls) == 2
                await test_both()
                assert calls == [
                    ('gateway.example.invalid', 'remote', 'fixture-rotated'),
                    ('gateway.example.invalid', 'second', 'fixture-rotated'),
                    ('moved.example.invalid', 'remote', 'fixture-moved'),
                    ('split.example.invalid', 'second', 'fixture-split'),
                ]
                assert 'fixture-' not in (await client.get(URL)).text

    asyncio.run(scenario())


def test_model_config_boundary_rejects_bad_commands_before_side_effects(tmp_path):
    async def scenario():
        (tmp_path / 'assets').mkdir()
        config = options(tmp_path).model_copy(update={'max_frame_bytes': 2048})
        app = create_service_app(config)
        async with app.router.lifespan_context(app):
            record = read_discovery(config)
            auth = {'Authorization': 'Bearer ' + record.access_token, 'Origin': record.origin,
                    'X-Service-Instance': record.instance_id}
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                         base_url=record.origin, headers=auth) as client:
                key = str(uuid4())
                change = first().model_dump(exclude_unset=True)
                change['provider']['api_key'] = 'fixture-sentinel'
                view = (await client.get(URL)).json()
                body = dict(request_id=key, revision=view['revision'], change=change)
                headers = {'X-Request-ID': key, 'Content-Type': 'application/json'}
                endpoint = URL + '/save'
                attempted = [
                    (403, await client.post(endpoint, json=body, headers={**headers, 'Host': 'external.invalid'})),
                    (403, await client.post(endpoint, json=body, headers={**headers, 'Origin': 'https://external.invalid'})),
                    (409, await client.post(endpoint, json=body, headers={**headers, 'X-Service-Instance': '0' * 32})),
                    (422, await client.post(endpoint, json={**body, 'path': '../other.json'}, headers=headers)),
                    (422, await client.post(endpoint, content=json.dumps(body)[:-1] + ',"change":{}}', headers=headers)),
                    (413, await client.post(endpoint, content=b' ' * 2049, headers=headers)),
                ]
                for status, response in attempted:
                    assert response.status_code == status
                    assert 'fixture-sentinel' not in response.text
                assert app.state.receipts.lookup(key, ('POST', endpoint)) is None
                assert not config.config_path.exists()
                assert not (tmp_path.parent / 'other.json').exists()
                assert (await client.get(URL)).json() == view

    asyncio.run(scenario())


def test_cancel_before_publish_removes_staged_file(tmp_path, monkeypatch):
    from naiyue_test_agent.application.service_application import DeferredModels
    from naiyue_test_agent.application.sessions.run_admission import RunAdmission
    from naiyue_test_agent.contracts.model_settings import SaveInput
    from naiyue_test_agent.settings import AppSettings
    import pytest

    async def scenario():
        path = tmp_path / 'models.json'
        loader = DeferredModels(path)
        settings, admission = AppSettings(), RunAdmission(1)
        command = SaveInput(request_id=str(uuid4()), revision=loader.editor.revision(None), change=first())
        reached = asyncio.Event()
        async def pause_before_publish(*args, **kwargs):
            reached.set()
            await asyncio.Future()

        monkeypatch.setattr(loader, '_prepare', pause_before_publish)
        saving = asyncio.create_task(loader.refresh(settings, admission, save=command, frame_limit=8192))
        try:
            await asyncio.wait_for(reached.wait(), 5)
            assert len(list(tmp_path.glob('.model-settings-*.tmp'))) == 1
        finally:
            saving.cancel()
            with pytest.raises(asyncio.CancelledError):
                await saving
            await loader.aclose()
        assert not path.exists()
        assert not list(tmp_path.glob('.model-settings-*.tmp'))

    asyncio.run(scenario())


def test_published_save_reports_durability_and_logs_old_client_cleanup_failure(tmp_path, monkeypatch, caplog):
    from naiyue_test_agent.application.model_settings import local_file
    from naiyue_test_agent.application.service_application import DeferredModels
    from naiyue_test_agent.application.sessions.run_admission import RunAdmission
    from naiyue_test_agent.contracts.model_settings import SaveInput
    from naiyue_test_agent.settings import AppSettings

    async def scenario():
        path = tmp_path / 'models.json'
        loader = DeferredModels(path)
        settings, admission = AppSettings(), RunAdmission(1)
        try:
            command = SaveInput(request_id=str(uuid4()), revision=loader.editor.revision(None), change=first())
            first_save = await loader.refresh(settings, admission, save=command, frame_limit=8192)
            previous = loader.value
            close = previous.aclose
            async def fail_close():
                await close()
                raise OSError('fixture close')

            def fail_directory_sync(_):
                raise OSError('fixture fsync')

            monkeypatch.setattr(previous, 'aclose', fail_close)
            monkeypatch.setattr(local_file, 'sync_store_directory', fail_directory_sync)
            change = {'model': {'op': 'update', 'id': 'test.v1', 'entry': {'provider_id': '团队', 'model': 'next'}}}
            command = SaveInput(request_id=str(uuid4()), revision=first_save['revision'], change=change)
            saved = await loader.refresh(settings, admission, save=command, frame_limit=8192)
            assert saved['applied'] and saved['warning'] == 'durability_unconfirmed'
            assert loader.value is not previous and loader.value.get('test.v1').model == 'next'
            assert loader.editor.view(8192)['models'][0]['entry']['model'] == 'next'
            assert not list(tmp_path.glob('.model-settings-*.tmp'))
        finally:
            await loader.aclose()

    asyncio.run(scenario())
    assert 'model_settings_directory_sync_failed' in caplog.text
    assert 'retired_model_cleanup_failed' in caplog.text


def test_two_clients_and_external_writer_cannot_overwrite_a_newer_config(tmp_path):
    async def scenario():
        (tmp_path / 'assets').mkdir()
        config = options(tmp_path)
        app = create_service_app(config)
        async with app.router.lifespan_context(app):
            record = read_discovery(config)
            auth = {'Authorization': 'Bearer ' + record.access_token, 'Origin': record.origin,
                    'X-Service-Instance': record.instance_id}
            transport = httpx.ASGITransport(app=app)
            async with (httpx.AsyncClient(transport=transport, base_url=record.origin, headers=auth) as first_tab,
                        httpx.AsyncClient(transport=transport, base_url=record.origin, headers=auth) as second_tab):
                initial = first().model_dump(exclude_unset=True)
                initial['provider']['api_key'] = 'fixture-private'
                async def save(browser, revision, change):
                    key = str(uuid4())
                    return await browser.post(URL + '/save', headers={'X-Request-ID': key},
                                              json=dict(request_id=key, revision=revision, change=change))

                def update(name):
                    return {'model': {'op': 'update', 'id': 'test.v1', 'entry': {'provider_id': '团队', 'model': name}}}

                empty = (await first_tab.get(URL)).json()
                assert (await save(first_tab, empty['revision'], initial)).status_code == 200
                revision = (await first_tab.get(URL)).json()['revision']
                replies = await asyncio.gather(save(first_tab, revision, update('first')),
                                               save(second_tab, revision, update('second')))
                assert sorted(reply.status_code for reply in replies) == [200, 409]
                chosen = ('first', 'second')[[reply.status_code for reply in replies].index(200)]
                assert app.state.application.models._catalog.get('test.v1').model == chosen
                view = (await second_tab.get(URL)).json()
                data = json.loads(config.config_path.read_bytes())
                data['models']['test.v1']['model'] = 'external'
                external = tmp_path / 'external.tmp'
                external.write_text(json.dumps(data), encoding='utf-8')
                external.replace(config.config_path)
                stale = await save(second_tab, view['revision'], update('discarded'))
                assert stale.status_code == 409 and stale.json()['error']['code'] == 'model_config_conflict'
                assert json.loads(config.config_path.read_bytes()) == data
                assert app.state.application.models._catalog.get('test.v1').model == chosen

    asyncio.run(scenario())
