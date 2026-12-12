"""Foreground source references retain the identity of their originating call."""

import pytest
from langchain_core.messages import AIMessage, ToolMessage

from naiyue_test_agent.application.memory.memory_sources import resolve_wiki
from naiyue_test_agent.contracts.memory import MemoryReadError, SECRET
from test_memory_batches import archive, save


@pytest.mark.parametrize(('result_name', 'result_reply'), [
    ('write', 'reply'),
    ('read', 'other-reply'),
])
def test_foreground_source_checks_tool_name_and_reply(archive, result_name, result_reply):
    save(archive, [
        AIMessage(id='parent', content='', tool_calls=[dict(name='read', id='call', args={})]),
        ToolMessage(id='result', content='done', name=result_name, tool_call_id='call'),
    ])
    with archive.database.transaction(write=True) as connection:
        connection.execute('UPDATE naiyue_chat_messages SET parent_message_id=?, reply_id=? WHERE message_id=?',
                           ('parent', result_reply, 'result'))
    source = dict(session_id='session', thread_id='root-thread', message_id='result',
                  revision=1, conversation_revision=0, visible_ranges=[[0, 4]])
    with archive.memory.batch_reader(SECRET) as reader:
        with pytest.raises(MemoryReadError, match='memory_tool_source_unpaired'):
            resolve_wiki(reader, reader.binding(), 'session', [source], [], 2000)


@pytest.mark.parametrize('case', ['image_only', 'later_steering', 'no_turn'])
def test_current_user_binds_only_to_text_seen_by_invoking_turn(case):
    import asyncio
    from types import SimpleNamespace

    from langchain_core.messages import HumanMessage
    from naiyue_test_agent.agent_runtime.tool_execution.permissions import PermissionMiddleware
    from naiyue_test_agent.tools.memory import create_memory_tool
    from naiyue_test_agent.tools.permission_rules import PermissionSettings
    from naiyue_test_agent.tools.registry import ToolRegistry
    from runtime_context_helpers import RunIdentity, typed_context
    from test_memory_wiki_mutations import args

    registry = ToolRegistry()
    registry.register(create_memory_tool())
    settings = PermissionSettings()
    middleware = PermissionMiddleware(registry, settings, lambda *_: dict(mode='Default', session_allow=[]))
    kwargs = dict(naiyue_human_input=True, naiyue_reply_id='turn')
    messages = [HumanMessage(id='earlier', content='此前的约定', additional_kwargs=kwargs)]
    if case == 'image_only':
        messages.append(HumanMessage(id='current', content=[dict(type='image_url', image_url={'url': 'placeholder'})],
                                     additional_kwargs=kwargs))
    messages.append(AIMessage(id='assistant', content='', tool_calls=[dict(name='memory', id='write',
        args={'request': args(source_refs=['current_user'])})],
        additional_kwargs={} if case == 'no_turn' else {'naiyue_reply_id': 'turn'}))
    if case == 'later_steering':
        messages.append(HumanMessage(id='later', content='下一条指令', additional_kwargs=kwargs))
    state = dict(messages=messages, active_reply_id=None if case == 'no_turn' else 'turn',
                 tool_execution={'tool_names': ['memory']})
    runtime = SimpleNamespace(context=typed_context(identity=RunIdentity('session')))
    batch, _ = asyncio.run(middleware.prepare_local_batch(state, runtime))
    prepared, = batch['calls']
    if case == 'later_steering':
        assert prepared['subject']['source_user']['message_id'] == 'earlier'
    else:
        assert prepared['validation'] == 'target_error'
        assert 'history' in prepared['feedback']
        assert 'subject' not in prepared


@pytest.mark.parametrize('invalid_kind', ['invalid_locator', 'missing_message'])
def test_foreground_feedback_identifies_the_invalid_source_index(monkeypatch, tmp_path, invalid_kind):
    import asyncio
    from naiyue_test_agent.contracts.memory_source_refs import encode_source_ref
    from test_async_application import StreamingToolModel, call
    from test_memory_tool import opened, feedback
    from test_memory_wiki_mutations import args

    async def scenario():
        model = StreamingToolModel(replies=[])
        async with opened(monkeypatch, tmp_path, model) as app:
            sid = await app.host.sessions.create_workspace('A', tmp_path)
            store = app.host.sessions._persistence.storage
            info = store.sessions.get(sid)
            invalid = 'invalid-ref'
            if invalid_kind == 'missing_message':
                invalid = encode_source_ref(info['project_id'], sid, info['thread_id'],
                    dict(message_id='gone', revision=1, conversation_revision=0, offset=0, next_offset=5))
            model.replies.extend([call('memory', {'request': args(source_refs=['current_user', invalid])}, 'write'),
                                  AIMessage(content='改用历史记录中的引用')])
            result = await app.host.runs.start(sid, [('user', '以后按这个约定')])
            message, = feedback(result)
            assert message.status == 'error' and message.tool_call_id == 'write'
            assert 'source_refs[1]' in message.content and 'history' in message.content
            assert invalid not in message.content
            assert store.database.connection.execute('SELECT count(*) FROM naiyue_memories').fetchone()[0] == 0
    asyncio.run(scenario())


@pytest.mark.parametrize('consumer', ['permission', 'application'])
def test_v2_callers_reject_internal_message_sources(consumer):
    import asyncio
    from contextlib import nullcontext
    from types import SimpleNamespace

    from langchain_core.tools import ToolException
    from naiyue_test_agent.application.memory.api import MemoryAPI
    from naiyue_test_agent.tools.permission_rules import match_rules
    from naiyue_test_agent.tools.permissions import PermissionMechanismError
    from runtime_context_helpers import RunIdentity, typed_context
    from test_memory_wiki_mutations import args

    request = args(sources=[dict(session_id='session', thread_id='root-thread',
        message_id='source', revision=1, conversation_revision=0, visible_ranges=[[0, 7]])])
    if consumer == 'permission':
        with pytest.raises(PermissionMechanismError, match='Invalid memory argument contract'):
            match_rules([], dict(tool_name='memory', args={'request': request},
                                 argument_contract='memory_actions_v2'), deny=True)
    else:
        owner = SimpleNamespace(operation=nullcontext)
        session = SimpleNamespace(validate_memory_scope=lambda _: 'run')
        api = MemoryAPI(owner, SimpleNamespace(require=lambda _: session), None, None, object(), None)
        scope = typed_context(identity=RunIdentity('session')).scope
        with pytest.raises(ToolException, match='Invalid memory arguments'):
            asyncio.run(api.query(scope=scope, request=request, argument_contract='memory_actions_v2'))


def test_memory_run_port_accepts_bound_v3_source():
    from inspect import signature

    from naiyue_test_agent.contracts.run_ports import MemoryQuery

    signature(MemoryQuery.__call__).bind(None, scope=object(), request={}, argument_contract='memory_actions_v3',
                                         source_user={'message_id': 'current', 'digest': 'digest'})
