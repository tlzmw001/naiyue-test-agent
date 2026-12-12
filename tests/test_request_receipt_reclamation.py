"""Exercise receipt expiry through the actual service and its original business objects."""

import asyncio
import json

import pytest
from langchain_core.messages import AIMessage

from naiyue_test_agent.diagnostics import SafeDiagnosticFormatter
from naiyue_test_agent.service.receipts import CommandReceipts
from test_async_application import StreamingToolModel
from test_multi_project_runtime import projects
from test_service_ownership import options
from test_service_protocol import command, service_clients


def test_reclaim_http_results_and_replay_original_creation_and_message(monkeypatch, tmp_path):
    async def scenario():
        model = StreamingToolModel(replies=[AIMessage(content='done')])
        configured = tmp_path / 'settings.toml'
        configured.write_text('web_receipt_ttl_seconds = 7\n')
        async with service_clients(monkeypatch, tmp_path, model, settings_path=configured) as (a, b, app, _):
            now = 0
            receipts = app.state.receipts
            assert receipts.ttl_seconds == 7
            receipts.clock = lambda: now
            base = '/api/v1/scopes/chats/sessions'
            header = command()
            creation = await a.post(base, headers=header, json={'model_id': 'A'})
            assert creation.status_code == 201
            sid = creation.json()['session_id']
            message = command()
            url = f'{base}/{sid}/runs'
            body = {'request_id': message['X-Request-ID'], 'text': 'once'}
            first = await a.post(url, headers=message, json=body)
            rid = first.json()['run_id']
            delivery = app.state.scopes.services['chats'].delivery
            await delivery.wait(rid)
            assert not delivery.receipts
            now = 6.999
            assert (await b.post(base, headers=header, json={'model_id': 'A'})).json() == creation.json()
            assert len(receipts.recoverable) == 2
            now = 7
            assert (await b.post(base, headers=header, json={'model_id': 'A'})).json() == creation.json()
            assert (await b.post(url, headers=message, json=body)).json() == first.json()
            assert receipts.entries == receipts.scopes == receipts.targets == receipts.recoverable == {}
            assert receipts.bytes == receipts.reserved == 0
            assert (await b.post(url, headers=message, json={**body, 'text': 'changed'})).json()['error']['code'] == 'request_id_conflict'
            assert len(model.seen) == 1
            assert (await b.delete(f'{base}/{sid}', headers=command())).status_code == 200
            recreated = await a.post(base, headers=header, json={'model_id': 'A'})
            assert recreated.status_code == 201 and recreated.json()['session_id'] != sid
            assert len((await a.get(base)).json()) == 1
            assert len(model.seen) == 1
    asyncio.run(scenario())


def test_control_receipts_are_bounded_by_the_original_active_run(monkeypatch, tmp_path):
    async def scenario():
        entered, release = asyncio.Event(), asyncio.Event()
        model = StreamingToolModel(replies=[AIMessage(content='done')], entered=entered, release=release)
        async with service_clients(monkeypatch, tmp_path, model, max_receipts=2) as (a, b, app, _):
            base = '/api/v1/scopes/chats'
            sid = (await a.post(base + '/sessions', json={'model_id': 'A'}, headers=command())).json()['session_id']
            header = command()
            run = await a.post(f'{base}/sessions/{sid}/runs', headers=header,
                json={'request_id': header['X-Request-ID'], 'text': 'original'})
            rid = run.json()['run_id']
            url = f'{base}/runs/{rid}/controls'
            try:
                await asyncio.wait_for(entered.wait(), 5)
                original = command()
                body = {'request_id': original['X-Request-ID'], 'text': 'first'}
                assert (await a.post(url, headers=original, json={**body, 'kind': 'steering'})).status_code == 202
                second = command()
                assert (await a.post(url, headers=second, json={'request_id': second['X-Request-ID'],
                    'kind': 'follow_up', 'text': 'second'})).status_code == 202
                app.state.receipts.clock = lambda: float('inf')
                repeat = await b.post(url, headers=original, json={**body, 'kind': 'steering'})
                assert repeat.status_code == 409 and repeat.json()['error']['code'] == 'request_result_expired'
                conflict = await b.post(url, headers=original, json={**body, 'kind': 'follow_up'})
                assert conflict.status_code == 409 and conflict.json()['error']['code'] == 'request_id_conflict'
                new = command()
                rejected = await a.post(url, headers=new, json={'request_id': new['X-Request-ID'], 'kind': 'steering', 'text': 'third'})
                assert rejected.json()['error'] == {'code': 'request_window_full', 'reason': 'run_input_count'}
                stop = command()
                result = await a.post(url, headers=stop, json={'request_id': stop['X-Request-ID'], 'kind': 'stop'})
                assert result.status_code == 202
                assert result.json()['retained'] == ['first', 'second']
            finally:
                release.set()
    asyncio.run(scenario())


def test_commit_with_lost_confirmation_keeps_admission_without_starting_model(monkeypatch, tmp_path):
    async def scenario():
        model = StreamingToolModel(replies=[])
        async with service_clients(monkeypatch, tmp_path, model) as (a, b, app, _):
            base = '/api/v1/scopes/chats/sessions'
            sid = (await a.post(base, headers=command(), json={'model_id': 'A'})).json()['session_id']
            delivery = app.state.scopes.services['chats'].delivery
            sessions = delivery.application.sessions._persistence.storage.sessions
            mark = sessions.mark_running

            def commit_then_fail(*args, **kwargs):
                mark(*args, **kwargs)
                raise OSError('simulated commit return failure')

            monkeypatch.setattr(sessions, 'mark_running', commit_then_fail)
            headers = command()
            identity = headers['X-Request-ID']
            url = f'{base}/{sid}/runs'
            body = {'request_id': identity, 'text': 'once'}
            response = await a.post(url, headers=headers, json=body)
            assert response.status_code == 503 and response.json()['error']['code'] == 'request_result_unconfirmed'
            original = sessions.message_admission(sid, identity)
            assert original is not None and original['run_id']
            again = await b.post(url, headers=headers, json=body)
            assert again.content == response.content
            assert sessions.message_admission(sid, identity) == original
            assert model.seen == []
            assert identity not in app.state.receipts.recoverable
    asyncio.run(scenario())


def test_capacity_diagnostics_render_only_allowed_aggregate_fields(tmp_path, caplog):
    async def scenario():
        receipts = CommandReceipts(options(tmp_path, max_receipts=1))
        entered, release = asyncio.Event(), asyncio.Event()

        async def pending():
            entered.set()
            await release.wait()
            return 200, [], b'{}'

        first = asyncio.create_task(receipts.execute('private-id', 'private-hash', pending))
        try:
            await asyncio.wait_for(entered.wait(), 5)
            status, _, response = await receipts.execute('other-id', 'other-hash', pending)
            assert status == 409 and json.loads(response)['error']['reason'] == 'in_flight'
            entry, = [row for row in caplog.records if row.getMessage() == 'request_window_full']
            rendered = SafeDiagnosticFormatter().format(entry)
            assert '"pending_count":1' in rendered and '"protected_count":0' in rendered
            assert '"reason":"in_flight"' in rendered and 'private-id' not in rendered and 'private-hash' not in rendered
        finally:
            release.set()
            await first
    asyncio.run(scenario())


@pytest.mark.parametrize('by_pressure', [False, True])
def test_number_and_fingerprint_are_released_together(tmp_path, by_pressure):
    async def scenario():
        now = 0
        receipts = CommandReceipts(options(tmp_path, max_receipts=1 if by_pressure else 2), clock=lambda: now)

        async def accepted():
            return 201, [], b'{}'

        recoverable = lambda status: 'recoverable' if status == 201 else None
        await receipts.execute('original', 'fingerprint', accepted, scope_id='first', receipt_policy=recoverable)
        if not by_pressure:
            now = 300
        await receipts.execute('other', 'other', accepted, scope_id='second', receipt_policy=recoverable)
        assert set(receipts.entries) == set(receipts.scopes) == set(receipts.recoverable) == {'other'}
        assert receipts.bytes == 2 and receipts.reserved == 0
        now += 300
        receipts.expire()
        assert not (receipts.entries or receipts.scopes or receipts.targets or receipts.recoverable)
        assert receipts.bytes == 0
    asyncio.run(scenario())


def test_cross_project_conflict_ends_after_original_receipt_is_evicted(monkeypatch, tmp_path):
    async def scenario():
        async with service_clients(monkeypatch, tmp_path, StreamingToolModel(replies=[]),
                max_receipts=1) as (a, b, app, _):
            (left, _), (right, _) = await projects(app.state.application, tmp_path)
            left_url = f'/api/v1/scopes/{left.project_id}/sessions'
            right_url = f'/api/v1/scopes/{right.project_id}/sessions'
            headers = command()
            body = {'model_id': 'A'}
            first = await a.post(left_url, headers=headers, json=body)
            assert first.status_code == 201
            conflict = await b.post(right_url, headers=headers, json=body)
            assert conflict.json()['error']['code'] == 'request_id_conflict'
            assert right.project_id not in app.state.scopes.services
            pressure = await a.post(left_url, headers=command(), json=body)
            assert pressure.status_code == 201
            assert headers['X-Request-ID'] not in app.state.receipts.entries
            second = await b.post(right_url, headers=headers, json=body)
            assert second.status_code == 201 and second.json()['session_id'] != first.json()['session_id']
            assert (await b.get(right_url + '/' + first.json()['session_id'])).status_code == 404
    asyncio.run(scenario())


def test_sustained_reclamation_has_no_residual_number_index(tmp_path):
    async def scenario():
        now = 0
        receipts = CommandReceipts(options(tmp_path, max_receipts=32), clock=lambda: now)

        async def accepted():
            return 201, [], b'{}'

        await receipts.execute('protected', 'protected', accepted, scope_id='protected')
        for index in range(100_000):
            if index % 29 == 0:
                now += 100
            await receipts.execute(str(index), str(index), accepted, scope_id='scope',
                                   receipt_policy=lambda _: 'recoverable')
            if index % 1000 == 0:
                assert len(receipts.entries) <= 32 and receipts.reserved == 0
                assert set(receipts.entries) == set(receipts.scopes) == {'protected', *receipts.recoverable}
                assert receipts.bytes == 2 * len(receipts.entries)
        now += 300
        receipts.expire()
        assert set(receipts.entries) == set(receipts.scopes) == {'protected'}
        assert receipts.bytes == 2 and receipts.reserved == 0
        assert not receipts.targets and not receipts.recoverable
    asyncio.run(scenario())


def test_rejected_controls_and_stale_regeneration_release_their_slots(monkeypatch, tmp_path):
    async def scenario():
        model = StreamingToolModel(replies=[])
        async with service_clients(monkeypatch, tmp_path, model, max_receipts=2) as (client, _, app, _):
            base = '/api/v1/scopes/chats'
            creation = command()
            sid = (await client.post(base + '/sessions', headers=creation, json={'model_id': 'A'})).json()['session_id']
            receipts = app.state.receipts
            initial_bytes = receipts.bytes
            for _ in range(20):
                for kind in ('steering', 'follow_up'):
                    headers = command()
                    response = await client.post(f'{base}/runs/gone/controls', headers=headers,
                        json={'request_id': headers['X-Request-ID'], 'kind': kind, 'text': 'late'})
                    assert response.status_code == 404 and response.json()['error']['code'] == 'run_not_found'
                headers = command()
                stale = await client.post(f'{base}/sessions/{sid}/regenerate', headers=headers,
                    json={'request_id': headers['X-Request-ID'], 'expected_reply_id': 'old',
                          'expected_conversation_revision': 1})
                assert stale.status_code == 409 and stale.json()['error']['code'] == 'regeneration_stale'
                assert set(receipts.entries) == set(receipts.scopes) == {creation['X-Request-ID']}
                assert receipts.bytes == initial_bytes and receipts.reserved == 0
            assert (await client.post(f'{base}/sessions/{sid}/prepare', headers=command())).status_code == 200
            assert not model.seen
    asyncio.run(scenario())
