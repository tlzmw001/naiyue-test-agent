"""HTTP scope and paused-root stops preserve admission, correlation and one producer."""

import json
import asyncio
import pytest
from uuid import uuid4
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from naiyue_test_agent.settings import AppSettings
from test_async_application import call
from test_subagent_execution import ChildModel, role
from test_web_api import web_client, request
from test_web_tools import start, approval_request


@pytest.mark.parametrize('max_receipts', [1, 4096])
def test_http_stop_only_a_while_b_waits_in_model_and_reject_stale_child_approval(monkeypatch, tmp_path, max_receipts):
    async def scenario():
        workspace = tmp_path / 'workspace'; workspace.mkdir()
        outside = tmp_path / 'outside'; outside.write_text('never read')
        entered, release, notified = asyncio.Event(), asyncio.Event(), asyncio.Event()
        model = ChildModel(replies=[AIMessage(content='', tool_calls=[
            {'name': 'subagent', 'args': {'agent': 'tester', 'task': task}, 'id': 'outer-' + task} for task in ('A', 'B')]),
            call('read', {'path': str(outside)}, 'inner'), AIMessage(content='B report'), AIMessage(content='root done')])
        async def hold_b(messages):
            if any(isinstance(m, HumanMessage) and m.content == 'B' for m in messages):
                entered.set(); await release.wait()
        model.on_request = hold_b
        runtime = AppSettings(subagents=(role(model_id=None, tool_names=('read',)),))
        async with web_client(monkeypatch, tmp_path, model, workspace_root=workspace,
                runtime_settings=runtime, max_receipts=max_receipts) as (client, web):
            app = web.state.service.application
            app.observability.subscribe(lambda event: notified.set() if event.source and event.event_type == 'approval_requested' else None)
            sid = (await client.post('/api/v1/scopes/chats/sessions', json={'model_id': 'A'})).json()['session_id']
            run = (await client.post(f'/api/v1/scopes/chats/sessions/{sid}/runs', json=request('two'))).json()['run_id']
            try:
                await asyncio.wait_for(notified.wait(), 5); await asyncio.wait_for(entered.wait(), 5)
                batch, = (await client.get(f'/api/v1/scopes/chats/sessions/{sid}')).json()['approval_batches']
                source = web.state.delivery.get(run).agents[batch['agent_path']]['source']
                body = {'request_id': str(uuid4()), 'kind': 'stop', 'agent_path': batch['agent_path'],
                        'agent_run_id': source['agent_run_id'], 'approval_batch_id': batch['approval_batch_id']}
                endpoint = f'/api/v1/scopes/chats/runs/{run}/controls'
                assert (await client.post(endpoint, json=body, headers={'Authorization': ''})).status_code == 401
                assert (await client.post(endpoint, json={**body, 'agent_path': 'root/tester/other'})).status_code == 409
                assert (await client.post(endpoint, json={**body, 'agent_run_id': 'stale'})).status_code == 409
                assert (await client.post(endpoint, json={**body, 'approval_batch_id': 'stale'})).status_code == 409
                assert (await client.post(endpoint, json={**body, 'kind': 'steering', 'text': 'x'})).status_code == 422
                receipt = await client.post(endpoint, json=body)
                assert receipt.status_code == 202 and receipt.json()['retained'] == []
                assert (await client.post(endpoint, json=body)).json() == receipt.json()
                rejected = await client.post(f'/api/v1/scopes/chats/sessions/{sid}/approvals', json=approval_request(batch, ['approve']))
                assert rejected.status_code == 409
                view = (await client.get(f'/api/v1/scopes/chats/runs/{run}')).json()
                assert view['status'] == 'running' and not view['done'] and not view['stop_requested']
                assert len(web.state.delivery.runs) == 1
                release.set()
                await asyncio.wait_for(web.state.delivery.wait(run), 5)
                final = (await client.get(f'/api/v1/scopes/chats/runs/{run}')).json()
                assert final['status'] == 'completed' and final['agents'][batch['agent_path']]['status'] == 'stopped'
                reports = {m['tool_call_id']: m for m in final['messages'] if m['type'] == 'tool'}
                assert reports['outer-A']['status'] == 'error' and json.loads(reports['outer-B']['content'])['report'] == 'B report'
                assert (await client.post(endpoint, json={**body, 'request_id': str(uuid4())})).status_code == 409
            finally:
                release.set()
    asyncio.run(scenario())


@pytest.mark.parametrize('max_receipts', [1, 4096])
def test_http_paused_root_stop_new_run_idempotence_and_zero_tool_execution(monkeypatch, tmp_path, max_receipts):
    async def scenario():
        workspace = tmp_path / 'workspace'; workspace.mkdir()
        outside = tmp_path / 'outside'; outside.write_text('not approved')
        model = ChildModel(replies=[call('read', {'path': str(outside)}, 'inner')])
        async with web_client(monkeypatch, tmp_path, model, workspace_root=workspace,
                max_receipts=max_receipts) as (client, web):
            sid, origin = await start(client)
            batch, = (await client.get(f'/api/v1/scopes/chats/sessions/{sid}')).json()['approval_batches']
            body = {'request_id': str(uuid4()), 'origin_run_id': origin, 'approval_batch_id': batch['approval_batch_id']}
            endpoint = f'/api/v1/scopes/chats/sessions/{sid}/approvals/stop'
            assert (await client.post(endpoint, json=body, headers={'Authorization': ''})).status_code == 401
            assert (await client.post(endpoint, json={**body, 'approval_batch_id': 'stale'})).status_code == 409
            receipt = await client.post(endpoint, json=body)
            assert receipt.status_code == 202 and receipt.json()['run_id'] != origin
            await client.get(f'/api/v1/scopes/chats/runs/{receipt.json()["run_id"]}/events')
            assert (await client.post(endpoint, json=body)).json() == receipt.json()
            assert (await client.post(endpoint, json={**body, 'request_id': str(uuid4())})).status_code == 409
            final = (await client.get(f'/api/v1/scopes/chats/sessions/{sid}')).json()
            assert final['live']['status'] == 'stopped' and final['approval_batches'] == [] and final['can_run']
            message, = [row for row in final['messages'] if row['type'] == 'tool']
            assert 'stopped' in message['content'] and 'not approved' not in message['content']
            assert len(model.seen) == 1
    asyncio.run(scenario())


def test_late_path_only_stop_cannot_target_a_reused_child_path(monkeypatch, tmp_path):
    async def scenario():
        entered, release = asyncio.Event(), asyncio.Event()
        model = ChildModel(replies=[
            call('subagent', {'agent': 'tester', 'task': 'one'}, 'first'),
            AIMessage(content='first report'), AIMessage(content='replace'),
            AIMessage(content='second report'), AIMessage(content='root done')])
        identity = None

        async def continue_child(messages):
            nonlocal identity
            if isinstance(messages[-1], ToolMessage) and identity is None:
                identity = json.loads(messages[-1].content)['agent_id']
                model.replies[0] = call('subagent', {'agent': 'tester', 'task': 'two', 'agent_id': identity}, 'next')
            elif isinstance(messages[-1], HumanMessage) and messages[-1].content == 'two':
                entered.set()
                await release.wait()

        model.on_request = continue_child
        runtime = AppSettings(subagents=(role(model_id=None, tool_names=('read',)),))
        workspace = tmp_path / 'workspace'
        workspace.mkdir()
        async with web_client(monkeypatch, tmp_path, model, workspace_root=workspace, runtime_settings=runtime) as (client, web):
            sid = (await client.post('/api/v1/scopes/chats/sessions', json={'model_id': 'A'})).json()['session_id']
            rid = (await client.post(f'/api/v1/scopes/chats/sessions/{sid}/runs', json=request('inspect'))).json()['run_id']
            try:
                await asyncio.wait_for(entered.wait(), 5)
                job = web.state.delivery.get(rid)
                path = f'root/tester/{identity}'
                current = job.agents[path]['source']['agent_run_id']
                endpoint = f'/api/v1/scopes/chats/runs/{rid}/controls'
                late = {'kind': 'stop', 'agent_path': path, 'request_id': str(uuid4())}
                response = await client.post(endpoint, json=late)
                assert response.status_code == 409 and response.json()['error']['code'] == 'stale_run'
                assert job.agents[path]['status'] == 'running' and path not in job.stop_receipts
                exact = {**late, 'request_id': str(uuid4()), 'agent_run_id': current}
                assert (await client.post(endpoint, json=exact)).status_code == 202
                assert job.stop_receipts[path][0] == current
            finally:
                release.set()
    asyncio.run(scenario())
