import sqlite3

from naiyue_test_agent.storage.memory_sql import memory_wiki_schema


def test_wiki_source_upgrade_preserves_legacy_row_and_accepts_message_reference():
    connection = sqlite3.connect(':memory:')
    connection.row_factory = sqlite3.Row
    memory_wiki_schema.create(connection, scope='personal', workspace_id=None, now=1, format_version=5)
    insert = """INSERT INTO naiyue_memory_sources(
        memory_id,memory_version,source_workspace_id,session_id,thread_id,message_id,
        revision,conversation_revision,role,occurred_at,quote,start_offset,end_offset,
        evidence_format,user_origin,verified_at,supports_scope)
        VALUES ('m',1,'w','s','t','msg',1,0,'human',1,?,?,?,?,1,1,1)"""
    connection.execute(insert, ('old', 0, 3, 1))
    before = dict(connection.execute('SELECT * FROM naiyue_memory_sources').fetchone())
    memory_wiki_schema.upgrade_message_sources(connection)
    assert connection.execute('SELECT format_version FROM naiyue_memory_info').fetchone()[0] == 6
    after = dict(connection.execute('SELECT * FROM naiyue_memory_sources').fetchone())
    assert {key: after[key] for key in before} == before
    message_insert = insert.replace('supports_scope)', 'supports_scope, visible_ranges_json)').replace(
        '1,1,1)', '1,1,1,?)')
    connection.execute(message_insert, (None, None, None, 2, '[[0,3]]'))
    assert connection.execute('SELECT count(*) FROM naiyue_memory_sources').fetchone()[0] == 2


from test_memory_batches import archive, save


def test_message_batch_keeps_final_reply_after_long_tool_output(archive):
    from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
    from naiyue_test_agent.application.memory.memory_batches import build_batch

    save(archive, [
        HumanMessage(id='u', content='检查。保留两句。'),
        AIMessage(id='a', content='', tool_calls=[dict(id='call', name='test', args={})]),
        ToolMessage(id='t', content='head\n' + 'line\n'*8000 + '1 failed', tool_call_id='call', name='test'),
        AIMessage(id='f', content='找到一个失败。'),
    ])
    with archive.database.transaction(write=True) as connection:
        connection.execute("UPDATE naiyue_chat_messages SET parent_message_id='a' WHERE message_id='t'")
    batch = build_batch(archive.memory, session_id='session', thread_id='root-thread',
        conversation_revision=0, start=(1,0), upper=100, token_budget=4000, source_chars=4096,
        max_messages=128, max_read_chars=65536, overlap_chars=600, context_floor=1, tool_preview_chars=2000)
    assert [unit['message_id'] for unit in batch['units']] == ['u','t','f']
    assert batch['units'][0]['text'] == '检查。保留两句。'
    assert batch['units'][1]['preview_parts'][-1]['text'].endswith('1 failed')
    assert batch['units'][1]['parent_message_id'] == 'a'


def test_message_evidence_personal_uses_user_from_its_own_sources(archive):
    from langchain_core.messages import AIMessage, HumanMessage
    from naiyue_test_agent.application.memory.memory_batches import build_batch
    from naiyue_test_agent.application.memory.memory_wiki_protocol import bind_extraction
    from naiyue_test_agent.contracts.memory import MemoryReadError
    def proposed(**updates):
        return dict(title='调用链', body='先看调用链', subject='讲解', matter='讲解',
                    topic='collaboration', basis='user_declaration', reason='长期偏好',
                    sources=[{'evidence_id':'E1'}]) | updates
    import pytest

    save(archive, [
        HumanMessage(id='u', content='我总是先看调用链。', additional_kwargs={'naiyue_human_input': True}),
        AIMessage(id='a', content='下次先画调用链。'),
    ])
    batch = build_batch(archive.memory, session_id='session', thread_id='root-thread',
        conversation_revision=0, start=(1,0), upper=100, token_budget=4000, source_chars=4096,
        max_messages=128, max_read_chars=65536, overlap_chars=600, context_floor=1, tool_preview_chars=2000)
    accepted = bind_extraction(proposed(scope='personal'), batch, 1)
    assert accepted['scope_evidence_ids'] == ['E1']
    assert accepted['sources'][0]['visible_ranges'] == [[0, len("我总是先看调用链。")]]
    with pytest.raises(MemoryReadError):
        bind_extraction(proposed(scope='personal', sources=[{'evidence_id':'E2'}]), batch, 2)


def test_frontend_write_contract_accepts_single_current_user_reference():
    from naiyue_test_agent.tools.memory_wiki_actions import compile_wiki_tool_request
    request = compile_wiki_tool_request({'request': dict(
        action='record', scope='workspace', source_refs=['current_user'],
        destination=dict(new_page=dict(topic='working_agreements', title='回归', description='')),
        proposal=dict(title='回归', body='跑回归', subject='回归', basis='user_declaration', reason='用户要求'))})
    assert request['source_refs'] == ['current_user']
    assert 'sources' not in request


def test_message_source_ranges_merge_without_bridging_omitted_text():
    import json
    from naiyue_test_agent.application.memory.memory_sources import merge_sources

    source = dict(source_workspace_id='workspace', session_id='session', thread_id='thread',
                  message_id='human', revision=1, conversation_revision=0, start_offset=None,
                  end_offset=None, evidence_format=2, supports_scope=True, visible_ranges_json='[[0,10],[22,30]]')
    later = dict(source, supports_scope=False, visible_ranges_json='[[10,15],[24,32]]')
    merged, = merge_sources([source,later])
    assert json.loads(merged['visible_ranges_json']) == [[0, 15], [22, 32]]
    assert merged['supports_scope'] is True


def test_tool_pairs_stay_whole_across_serialized_batches(archive):
    from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
    from naiyue_test_agent.application.memory.memory_batches import build_batch

    calls = [dict(id=f'call-{index}', name='read', args={}) for index in range(2)]
    save(archive, [
        HumanMessage(id='u', content='检查文件'),
        AIMessage(id='a', content='开始检查', tool_calls=calls),
        ToolMessage(id='r1', content='第二个调用先返回', tool_call_id='call-1', name='read'),
        ToolMessage(id='r0', content='第一个调用后返回', tool_call_id='call-0', name='read'),
        AIMessage(id='end', content='执行完成'),
    ])
    with archive.database.transaction(write=True) as connection:
        connection.execute("UPDATE naiyue_chat_messages SET parent_message_id='a' WHERE message_type='tool'")
    kwargs = dict(session_id='session', thread_id='root-thread', conversation_revision=0, upper=5,
                  token_budget=2000, source_chars=4096, max_messages=128, max_read_chars=65536,
                  overlap_chars=0, context_floor=1, tool_preview_chars=2000,
                  request_fits=lambda batch: len(batch['units']) <= 3)
    first = build_batch(archive.memory, start=(1,0), **kwargs)
    second = build_batch(archive.memory, start=first['next_position'], **kwargs)
    assert first['next_position'] == [4, 0] and second['complete']
    for batch, evidence in ((first, ('r1', 'call-1')), (second, ('r0', 'call-0'))):
        tool, = [unit for unit in batch['units'] if unit['role'] == 'tool']
        assert (tool['message_id'], tool['tool_call_id']) == evidence
        assert tool['parent_message_id'] == 'a'
        assert tool['tool_pair_status'] == 'paired'


def test_current_user_reference_uses_approved_message_after_another_user_message(archive):
    from hashlib import sha256
    from langchain_core.messages import HumanMessage
    from naiyue_test_agent.application.memory.memory_sources import resolve_tool_references
    from naiyue_test_agent.contracts.memory import MemoryReadError
    import pytest

    text = '原先声明'
    save(archive, [
        HumanMessage(id='approved', content=text, additional_kwargs={'naiyue_human_input': True}),
        HumanMessage(id='later', content='后续消息', additional_kwargs={'naiyue_human_input': True}),
    ])
    project = archive.sessions.get_workspace_binding()['workspace_id']
    args = dict(action='record', scope='personal', source_refs=['current_user'])
    pin = dict(message_id='approved', digest=sha256(text.encode()).hexdigest())
    resolved = resolve_tool_references(archive.memory, 'session', project, args, pin)
    assert resolved['sources'][0]['message_id'] == 'approved'
    assert resolved['scope_source_indexes'] == [0]
    with pytest.raises(MemoryReadError, match='memory_source_changed'):
        resolve_tool_references(archive.memory, 'session', project, args, dict(pin, digest='different'))


def test_skip_only_page_yields_cursor_before_coverage_overflows(archive):
    from langchain_core.messages import HumanMessage
    from test_memory_batches import batch

    save(archive, [HumanMessage(id=f'missing-{n}', content='旧记录') for n in range(3)], occurred_at=None)
    save(archive, [HumanMessage(id='next', content='这条仍要处理')])
    start = [1, 0]
    omitted = []
    seen = []
    for _ in range(4):
        current = batch(archive, start=start, upper=4, overlap_chars=0, tool_preview_chars=2000,
                        request_fits=lambda value: len(value['coverage']['omitted_ranges']) <= 1)
        assert current['next_position'] > start
        omitted.extend(current['skipped'])
        seen.extend(current['evidence_map'].values())
        start = current['next_position']
        if current['complete']:
            break
    assert start == [5, 0]
    assert omitted == ['time_unavailable:1', 'time_unavailable:2', 'time_unavailable:3']
    assert [unit['message_id'] for unit in seen] == ['next']


def test_empty_paired_tool_result_has_status_but_no_citable_text(archive):
    from langchain_core.messages import AIMessage, ToolMessage
    from test_memory_batches import batch

    save(archive, [AIMessage(id='a', content='', tool_calls=[dict(id='c', name='test', args={})]),
                   ToolMessage(id='t', content='', tool_call_id='c', name='test')])
    with archive.database.transaction(write=True) as connection:
        connection.execute("UPDATE naiyue_chat_messages SET parent_message_id='a' WHERE message_id='t'")
    current = batch(archive, upper=2, tool_preview_chars=2000)
    result, = current['units']
    assert result['tool_status'] == 'success' and result['tool_pair_status'] == 'paired'
    assert result['context_only'] and result['preview_parts'] == []
    assert current['evidence_map'] == {} and current['coverage']['read_ranges'] == []


def test_tool_preview_preserves_whole_error_line_at_tail_boundary():
    from naiyue_test_agent.application.memory.memory_message_batch import _preview

    log = 'p' * 39 + '\n' + 'ERROR: ' + 'x' * 79 + '\n' + 'finished\n'
    calls = []
    def read(start, length):
        calls.append(length)
        return log[start:start + length]

    parts = _preview(read, len(log), 128)
    assert parts[-1]['text'] == log[40:]
    assert parts[-1]['offset'] == 40 and not parts[-1]['partial_start']
    assert sum(calls) <= 128


def test_one_hundred_results_pair_in_return_order_across_sql_pages_and_batches(archive):
    from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
    from test_memory_batches import batch

    calls = [dict(id=f'call-{i}', name='read', args={}) for i in range(100)]
    results = [ToolMessage(id=f'r-{i}', content=f'结果 {i}', tool_call_id=f'call-{i}', name='read')
               for i in reversed(range(100))]
    save(archive, [HumanMessage(id='u', content='检查文件'), AIMessage(id='a', content='', tool_calls=calls),
                   *results, AIMessage(id='done', content='检查完成')])
    with archive.database.transaction(write=True) as connection:
        connection.execute("UPDATE naiyue_chat_messages SET parent_message_id='a' WHERE message_type='tool'")
    start = [1, 0]
    observed = []
    for _ in range(3):
        current = batch(archive, start=start, upper=103, max_messages=70, overlap_chars=0, tool_preview_chars=2000,
                        request_fits=lambda value: len(value['units']) <= 45)
        assert current['next_position'] > start
        observed.extend(current['evidence_map'].values())
        start = current['next_position']
    assert start == [104, 0]
    assert observed[0]['message_id'] == 'u' and observed[-1]['message_id'] == 'done'
    assert [(u['parent_message_id'], u['tool_call_id'], u['message_id']) for u in observed[1:-1]] == [
        ('a', result.tool_call_id, result.id) for result in results]
