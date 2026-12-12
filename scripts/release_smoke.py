"""Runs in the installed environment, outside the checkout, without credentials."""

import asyncio
from contextlib import redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from unittest.mock import patch
from uuid import uuid4


async def web_scenario(root):
    import httpx
    from langchain_core.language_models import BaseChatModel
    from langchain_core.messages import AIMessage, AIMessageChunk, ToolMessage
    from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
    from pydantic import Field
    from naiyue_test_agent import application
    from naiyue_test_agent.model_access import ModelCatalog
    from naiyue_test_agent.resources import frontend_directory
    from naiyue_test_agent.settings import load_settings
    from naiyue_test_agent.tools.web_network import selected_proxy
    from web_probe_app import create_probe_app, command_headers, async_command_headers
    from naiyue_test_agent.web.settings import WebSettings

    class OfflineModel(BaseChatModel):
        replies: list = Field(default_factory=list)
        seen: list = Field(default_factory=list)

        @property
        def _llm_type(self):
            return 'installed-offline-smoke'

        def bind_tools(self, tools, **kwargs):
            return self

        def _generate(self, *args, **kwargs):
            raise AssertionError('Unexpected synchronous model request')

        async def _agenerate(self, messages, **kwargs):
            self.seen.append(list(messages))
            return ChatResult(generations=[ChatGeneration(message=self.replies.pop(0))])

        async def _astream(self, messages, **kwargs):
            self.seen.append(list(messages))
            reply = self.replies.pop(0)
            yield ChatGenerationChunk(message=AIMessageChunk(content=reply.content,
                tool_calls=reply.tool_calls, id=uuid4().hex,
                response_metadata={'finish_reason': 'tool_calls' if reply.tool_calls else 'stop'},
                usage_metadata=reply.usage_metadata))

    workspace = root / 'workspace'
    workspace.mkdir()
    from naiyue_test_agent.workspaces import prepare_workspace
    location = prepare_workspace(workspace, data_dir=root / 'data', database_path=root / 'sessions.sqlite')
    (workspace / 'sample.py').write_bytes(b'needle installed\n')
    outside = root / 'outside.txt'
    outside.write_text('approved outside content', encoding='utf-8')
    model = OfflineModel(replies=[AIMessage(content='', tool_calls=[
        {'name': 'find', 'args': {'pattern': '*.py'}, 'id': 'find-installed'},
        {'name': 'grep', 'args': {'pattern': 'needle', 'glob': '*.py'}, 'id': 'grep-installed'},
        {'name': 'read', 'args': {'path': 'sample.py'}, 'id': 'read-edit-before'},
        {'name': 'edit', 'args': {'path': 'sample.py', 'edits': [
            {'oldText': 'needle installed', 'newText': 'needle edited'},
        ]}, 'id': 'edit-installed'},
        {'name': 'read', 'args': {'path': 'sample.py'}, 'id': 'read-edit-after'},
        {'name': 'read', 'args': {'path': str(outside)}, 'id': 'read-approved'},
    ], usage_metadata={'input_tokens': 4000, 'output_tokens': 1, 'total_tokens': 4001}),
        AIMessage(content='installed-ok', usage_metadata={
            'input_tokens': 6000, 'output_tokens': 1, 'total_tokens': 6001})],
        metadata={'naiyue_context_estimation': {'version': 1,
            'route_fingerprint': hashlib.sha256(b'installed-offline-fixture').hexdigest()}})
    application.load_model_catalog = lambda _: ModelCatalog('offline', {'offline': model})
    configuration = root / 'fixture-settings.toml'
    configuration.write_text('default_active_tools=["read","find","grep","edit"]\n'
        '[network]\nmode="proxy"\nproxy="http://proxy.invalid:8080"\n'
        'proxy_username="install-user"\nproxy_password="install@password#"\n'
        'no_proxy=[".corp.example","127.0.0.1"]\n', encoding='utf-8')
    runtime_settings = load_settings(configuration)
    assert selected_proxy('https://docs.corp.example', runtime_settings.network) is None
    assert selected_proxy('https://public.example', runtime_settings.network) == (
        'http://install-user:install%40password%23@proxy.invalid:8080')
    assert 'install@password#' not in repr(runtime_settings) + str(runtime_settings.model_dump())
    settings = WebSettings(config_path=root / 'unused.json', database_path=root / 'sessions.sqlite',
        frontend_dist=frontend_directory(), workspace_root=workspace, workspace_id=location.workspace_id,
        runtime_settings=runtime_settings, access_token='offline-install-smoke', port=8123)
    origin = settings.origin
    headers = {'Authorization': 'Bearer offline-install-smoke', 'Origin': origin}
    app = create_probe_app(settings)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(event_hooks={'request': [async_command_headers]}, transport=httpx.ASGITransport(app=app), base_url=origin,
                                    headers=headers) as client:
            assert (await client.get('/api/v1/scopes/chats/models', headers={'Authorization': ''})).status_code == 401
            page = await client.get('/')
            assert page.status_code == 200 and '<html' in page.text.lower()
            import re
            assets = re.findall(r'(?:src|href)="(/assets/[^"?]+)', page.text)
            assert assets
            for asset in assets:
                assert (await client.get(asset)).status_code == 200
            response = await client.post('/api/v1/scopes/chats/sessions', json={'model_id': 'offline'})
            assert response.status_code == 201, response.text
            session = response.json()['session_id']
            assert (await client.get(f'/api/v1/scopes/chats/sessions/{session}')).json()['active_tools'] == ['read', 'find', 'grep', 'edit']
            response = await client.post(f'/api/v1/scopes/chats/sessions/{session}/runs',
                json={'request_id': str(uuid4()), 'text': 'inspect installed tools'})
            assert response.status_code == 202, response.text
            first_run = response.json()['run_id']
            events = await client.get(f'/api/v1/scopes/chats/runs/{first_run}/events')
            assert events.status_code == 200 and 'run_finished' in events.text
            view = (await client.get(f'/api/v1/scopes/chats/sessions/{session}')).json()
            batch, = view['approval_batches']
            assert len(model.seen) == 1
            first_context = (await client.get(f'/api/v1/scopes/chats/sessions/{session}/context')).json()
            first_snapshot = first_context['latest_request']
            first_estimate = first_snapshot['estimate']
            assert first_snapshot['usage']['input_tokens'] == 4000
            assert first_estimate['calibration']['method'] == 'uncalibrated'
            assert first_estimate['calibration']['calibrated_input_tokens'] == first_estimate['estimated_input_tokens']
            response = await client.post(f'/api/v1/scopes/chats/sessions/{session}/approvals', json={
                'request_id': str(uuid4()), 'origin_run_id': batch['origin_run_id'],
                'approval_batch_id': batch['approval_batch_id'],
                'decisions': [{'approval_id': item['approval_id'], 'decision': 'approve'} for item in batch['items']],
            })
            assert response.status_code == 202, response.text
            resumed = response.json()['run_id']
            await client.get(f'/api/v1/scopes/chats/runs/{resumed}/events')
            assert (await client.get(f'/api/v1/scopes/chats/runs/{resumed}')).json()['status'] == 'completed'
            returned = {message.tool_call_id: message for message in model.seen[1] if isinstance(message, ToolMessage)}
            assert set(returned) == {'find-installed', 'grep-installed', 'read-approved',
                'read-edit-before', 'edit-installed', 'read-edit-after'}
            assert all(message.status == 'success' for message in returned.values())
            assert 'sample.py' in returned['find-installed'].content
            assert 'needle installed' in returned['grep-installed'].content
            assert returned['read-edit-before'].content == 'needle installed\n'
            assert 'firstChangedLine=1' in returned['edit-installed'].content
            assert returned['read-edit-after'].content == 'needle edited\n'
            assert (workspace / 'sample.py').read_bytes() == b'needle edited\n'
            assert returned['read-approved'].content == 'approved outside content'
            second_context = (await client.get(f'/api/v1/scopes/chats/sessions/{session}/context')).json()
            second_snapshot = second_context['latest_request']
            second_estimate = second_snapshot['estimate']
            assert second_snapshot['usage']['input_tokens'] == 6000
            assert second_estimate['calibration']['method'] == 'ratio_estimate'
            raw = first_estimate['estimated_input_tokens']
            expected = (second_estimate['estimated_input_tokens'] * 4000 + raw - 1) // raw
            assert second_estimate['calibration']['calibrated_input_tokens'] == expected
    reopened = create_probe_app(settings)
    async with reopened.router.lifespan_context(reopened):
        async with httpx.AsyncClient(event_hooks={'request': [async_command_headers]}, transport=httpx.ASGITransport(app=reopened), base_url=origin,
                                    headers=headers) as client:
            assert (await client.post(f'/api/v1/scopes/chats/sessions/{session}/prepare')).status_code == 200
            restored = (await client.get(f'/api/v1/scopes/chats/sessions/{session}')).json()
            assert restored['can_run'] and not restored['busy']
            assert any(message['content'] == 'installed-ok' for message in restored['messages'])
            assert len(model.seen) == 2, 'Reopen executed model/tool work'
            reopened_context = (await client.get(f'/api/v1/scopes/chats/sessions/{session}/context')).json()
            assert reopened_context == second_context, 'Reopen lost calibration or frozen measurement'
    from release_mcp_smoke import mcp_scenario
    mcp = await mcp_scenario(root, OfflineModel)
    return workspace, model, mcp


async def cli_scenario(root, model_type):
    from langchain_core.messages import AIMessage
    from naiyue_test_agent import application
    from naiyue_test_agent.model_access import ModelCatalog
    from naiyue_test_agent.cli import chat as cli, chat_startup
    from naiyue_test_agent.cli import main as command, projects
    from naiyue_test_agent.cli.terminal_client import TerminalClient
    from service_probe import terminal_probe
    model = model_type(replies=[AIMessage(content='installed-cli-answer')])
    output = io.StringIO()
    with patch.object(application, 'load_model_catalog', lambda _: ModelCatalog('offline', {'offline': model})):
        async with terminal_probe(root / 'unused.json', lease=False,
                tools=(), system_prompt='', response_format=None) as client:
            lines = iter(['installed-cli-question', ':quit'])
            def terminal():
                with patch.object(chat_startup, 'TerminalClient', return_value=client), \
                        patch('builtins.input', side_effect=lambda _: next(lines)), redirect_stdout(output):
                    assert cli.main(['--workspace', str(root / 'workspace'), '--no-session', '--config', 'unused']) == 0
                with patch.object(projects, 'TerminalClient', side_effect=lambda _: TerminalClient(client.options)), \
                        redirect_stdout(output):
                    assert command(['projects']) == 0
            await asyncio.to_thread(terminal)
    assert '当前模型' in output.getvalue() and 'installed-cli-answer' in output.getvalue()
    assert '暂无项目' in output.getvalue()
    assert len(model.seen) == 1
    return {'http_sse': 'passed', 'temporary_chat': 'passed'}


def main():
    if sys.flags.optimize:
        raise RuntimeError('Smoke assertions must remain enabled')
    import naiyue_test_agent
    from naiyue_test_agent.resources import ASSETS, resolve_tool_binary

    root = Path.cwd()
    installed = Path(naiyue_test_agent.__file__).resolve()
    assert installed.is_relative_to(Path(sys.prefix).resolve()), 'Package came from checkout'
    assert not shutil.which('rg') and not shutil.which('fd'), 'Smoke PATH contains system tools'
    native = json.loads((ASSETS / 'native.json').read_text(encoding='utf-8'))
    for name, tool in native['tools'].items():
        binary = Path(resolve_tool_binary(name))
        assert hashlib.sha256(binary.read_bytes()).hexdigest() == tool['sha256']
        version = subprocess.run([str(binary), '--version'], capture_output=True, text=True, check=True, timeout=10)
        assert tool['version'] in version.stdout
    workspace, model, mcp = asyncio.run(web_scenario(root))
    from release_storage_smoke import storage_scenario
    nyt = Path(sys.executable).with_name('nyt.exe' if os.name == 'nt' else 'nyt')
    storage = asyncio.run(storage_scenario(root, type(model), [str(nyt)]))
    from release_background_smoke import background_scenario
    background = asyncio.run(background_scenario(root, type(model), executable=os.environ.get('NYT_SMOKE_SHELL')))
    from release_subagent_smoke import subagent_scenario
    subagents = asyncio.run(subagent_scenario(root, type(model)))
    from release_memory_smoke import memory_scenario
    memory = asyncio.run(memory_scenario(root, type(model)))
    from release_image_smoke import image_scenario
    images = asyncio.run(image_scenario(root, type(model)))
    cli = asyncio.run(cli_scenario(root, type(model)))
    from release_network_smoke import network_scenario
    network = network_scenario(root, git_executable=os.environ.get('NYT_SMOKE_GIT'))
    print(json.dumps({'target': native['target'], 'version': naiyue_test_agent.__version__,
        'installed_package': str(installed), 'native_tools': 'passed', 'frontend_api': 'passed',
        'find_grep': 'passed', 'read_edit_read': 'passed',
        'approval_resume': 'passed', 'sqlite_reopen': 'passed', 'context_calibration': 'passed',
        'cli': 'passed', 'cli_protocol': cli,
        'configuration': 'passed', **storage, 'mcp': mcp, 'background_tasks': background,
        'subagent_continuation': subagents, 'memory': memory, 'user_images': images, 'service_network': network}))


if __name__ == '__main__':
    main()
