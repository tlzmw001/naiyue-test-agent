import asyncio
import json
import time

import pytest

from naiyue_test_agent.application.memory.memory_jobs import MemoryJobs
from naiyue_test_agent.model_access import MODEL_LIMITS_METADATA_KEY, ModelCatalog
from test_async_application import StreamingToolModel, call
from test_memory_jobs import jobs
from test_memory_lifecycle import source


OVERVIEW = dict(goal='回归', progress='收到要求', blockers='', next_step='')
PROPOSAL = dict(topic='working_agreements', title='运行环境', body='回归使用 .venv',
                reason='用户指定长期方案', basis='user_declaration', evidence_ids=['E1'])


def test_background_agents_retry_and_commit_active(jobs):
    async def exercise():
        storage, access, _, root = jobs
        storage.memory.prepare_wiki(now=time.time())
        source(access, 's', text='以后回归使用 .venv', at=time.time()-1)
        replies = [
            call('submit_extraction', dict(overview=OVERVIEW, proposals=[dict(PROPOSAL, evidence_ids=['E99'])]), 'a1'),
            call('submit_extraction', dict(overview=OVERVIEW, proposals=[PROPOSAL]), 'a2'),
            call('memory', dict(action='read_page', page_id='f'*32), 'b1'),
            call('memory', dict(action='list_pages'), 'b2'),
            call('submit_changes', dict(changes=[dict(action='ADD', p='P1', page={'new_title':'回归'})]), 'b3'),
        ]
        model = StreamingToolModel(
            metadata={MODEL_LIMITS_METADATA_KEY: {'context_window_tokens': 32000, 'max_output_tokens': 4096}},
            replies=replies)
        queue = MemoryJobs(access, ModelCatalog('A', {'A': model}))
        try:
            receipt = await queue.request(source_session_id='s', target_session_id='s',
                                          workspace_root=root, origin_run_id='R', model_id='A')
            await queue.after_finish('s','R','completed', model_id='A')
            await queue.wait_idle()
            job = queue._entries[receipt['task_id']]
            assert (job.result_status, job.overview_saved, job.saved, job.failed) == ('completed', 1, 1, 0)
            assert model.replies == []
            assert job.diagnostics['model_calls'] == 5
            assert job.diagnostics['corrections'] == 2
            assert job.diagnostics['extraction_received'] == 1
            assert job.diagnostics['ADD'] == 1
            assert job.diagnostics['unreviewed'] == 0
            assert json.loads(model.seen[2][-1].content)['overview'] == OVERVIEW
            assert json.loads(model.seen[3][-1].content)['code'] == 'memory_page_not_discovered'
            rows = storage.database.connection.execute('SELECT body,status,version FROM naiyue_memories').fetchall()
            assert [tuple(row) for row in rows] == [('回归使用 .venv','active',1)]
        finally:
            await queue.aclose()

    asyncio.run(exercise())


@pytest.mark.parametrize("overflow", [False, True])
def test_read_both_full_pages_then_add_sibling_and_isolate_other_topic(jobs, overflow):
    from memory_wiki_helpers import record
    from naiyue_test_agent.memory_settings import MemorySettings

    async def exercise():
        storage, access, _, root = jobs
        now = time.time()
        storage.memory.prepare_wiki(now=now)
        access.settings = MemorySettings(auto_enabled=False)
        workspace = storage.sessions.get_workspace_binding()['workspace_id']
        with storage.memory.wiki_edit_with_sources(storage.memory, 'workspace', workspace,
                now=now, capacity=30) as (writer, _):
            pages = [writer.new_page('working_agreements', title, '') for title in ['回归接口', '测试用例']]
            items = [record(page['page_id'], workspace_id=workspace, expires_at=now+500,
                            body=f'{index}：'+'示例历史内容'*30) for page in pages for index in range(30)]
            writer.apply(pages=pages, memories=items)
        source(access, 's', text='日报先列错误，接口统一使用 JSON', at=now-1)
        proposals = [PROPOSAL, dict(PROPOSAL, body='日报先列错误'), dict(PROPOSAL,
                     topic='stable_knowledge', body='接口统一使用 JSON')]
        replies = [call('submit_extraction', dict(overview=OVERVIEW, proposals=proposals), 'a'),
                   call('memory', dict(action='list_pages'), 'list'),
                   *[call('memory', dict(action='read_page', page_id=page['page_id']), f'page{i}')
                     for i,page in enumerate(pages)],
                   call('submit_changes', dict(changes=[dict(action='ADD',p='P2',page={'new_title':'日报'})]), 'finish'),
                   call('submit_changes', dict(changes=[]), 'empty')]
        if overflow:
            replies.pop(4)
        model = StreamingToolModel(
            metadata={MODEL_LIMITS_METADATA_KEY: {'context_window_tokens': 14000 if overflow else 64000, 'max_output_tokens': 4096}},
            replies=replies)
        queue = MemoryJobs(access, ModelCatalog('A', {'A': model}))
        try:
            receipt = await queue.request(source_session_id='s', target_session_id='s',
                                          workspace_root=root, origin_run_id='R', model_id='A')
            await queue.after_finish('s','R','completed', model_id='A')
            await queue.wait_idle()
            job = queue._entries[receipt['task_id']]
            assert [e['evidence_id'] for e in json.loads(model.seen[1][-1].content)['evidence']] == ['E1']
            assert len(model.seen[-1]) == 2
            assert json.loads(model.seen[-1][-1].content)['topic'] == 'stable_knowledge'
            rows = storage.database.connection.execute('SELECT COUNT(*) FROM naiyue_memories GROUP BY page_id').fetchall()
            if overflow:
                assert (job.result_status, job.saved, job.failed) == ('partial', 0, 1)
                assert len(model.seen) == 5
                assert sorted(row[0] for row in rows) == [30,30]
                assert job.skipped == ['wiki_organization_failed']
                assert job.diagnostics['unreviewed'] == 2
                assert job.diagnostics['omitted_proposals'] == 1
            else:
                assert (job.result_status, job.saved) == ('completed', 1)
                assert [len(json.loads(model.seen[i][-1].content)['entries']) for i in (3, 4)] == [30, 30]
                assert [json.loads(model.seen[i][-1].content)['entries'][0]['old'] for i in (3, 4)] == ['O1', 'O31']
                assert sorted(row[0] for row in rows) == [1,30,30]
        finally:
            await queue.aclose()

    asyncio.run(exercise())


@pytest.mark.parametrize("conflict", [False, True])
def test_update_and_delete_share_proposal_and_preserve_history(jobs, conflict):
    from test_memory_wiki_mutations import args

    async def exercise():
        storage, access, _, root = jobs
        now = time.time()
        storage.memory.prepare_wiki(now=now)
        workspace = storage.sessions.get_workspace_binding()['workspace_id']
        older = source(access, 's', text='本地和 CI 都用 3.11，备用任务继续用 3.10', at=now-200)
        first = args(sources=[older])
        first['proposal'].update(body='本地和 CI 都用 3.11', title='Python 版本')
        target = access.query_wiki('s', workspace, first, now=now)['item']
        second = args(sources=[older])
        second['proposal'].update(body='备用任务使用 3.10', title='备用 Python 版本', subject='备用版本')
        second['destination']['new_page']['title'] = '旧规则'
        retired = access.query_wiki('s', workspace, second, now=now)['item']
        source(access, 's', text='只改 CI 到 3.12，撤销备用 3.10 规则', at=now-1)
        proposal = dict(PROPOSAL, body='只改 CI 到 3.12，撤销备用 3.10 规则', evidence_ids=['E2'])
        replies = [
            call('submit_extraction', dict(overview=OVERVIEW, proposals=[proposal]), 'a'),
            call('memory', dict(action='list_pages'), 'list'),
            call('memory', dict(action='read_page', page_id=target['page_id']), 'page1'),
            call('memory', dict(action='read_page', page_id=retired['page_id']), 'page2'),
            call('submit_changes', dict(changes=[
                dict(action='UPDATE', p='P1', old='O1', body='本地用 3.11，CI 用 3.12'),
                dict(action='DELETE', p='P1', old='O2')]), 'finish')]
        class InterleavingModel(StreamingToolModel):
            async def _next(self, messages):
                response = await super()._next(messages)
                if conflict and response.tool_calls[0]['name'] == 'submit_changes':
                    with storage.database.transaction(write=True) as db:
                        db.execute('UPDATE naiyue_memory_pages SET version=version+1 WHERE page_id=?',
                                   (retired['page_id'],))
                        db.execute('UPDATE naiyue_memory_info SET catalog_revision=catalog_revision+1')
                return response

        model = InterleavingModel(metadata={MODEL_LIMITS_METADATA_KEY: {
            'context_window_tokens': 32000, 'max_output_tokens': 4096}}, replies=replies)
        queue = MemoryJobs(access, ModelCatalog('A', {'A': model}))
        try:
            receipt = await queue.request(source_session_id='s', target_session_id='s',
                                          workspace_root=root, origin_run_id='R', model_id='A')
            await queue.after_finish('s','R','completed', model_id='A')
            await queue.wait_idle()
            job = queue._entries[receipt['task_id']]
            db = storage.database.connection
            if conflict:
                assert (job.result_status, job.saved, job.failed) == ('partial', 0, 1)
                assert [tuple(r) for r in db.execute('SELECT version,status FROM naiyue_memories')] == [
                    (1, 'active'), (1, 'active')]
                return
            assert (job.result_status, job.saved, job.failed) == ('completed', 2, 0)
            assert (job.diagnostics['extraction_accepted'], job.diagnostics['UPDATE'],
                    job.diagnostics['DELETE'], job.diagnostics['omitted_proposals']) == (1, 1, 1, 0)
            rows = {r['memory_id']: r for r in db.execute('SELECT * FROM naiyue_memories')}
            updated, disabled = rows[target['memory_id']], rows[retired['memory_id']]
            assert (updated['body'], updated['version'], updated['expires_at']) == (
                '本地用 3.11，CI 用 3.12', 2, target['expires_at'])
            assert (disabled['status'], disabled['version']) == ('inactive', 2)
            assert db.execute('SELECT COUNT(*) FROM naiyue_memory_versions').fetchone()[0] == 4
        finally:
            await queue.aclose()

    asyncio.run(exercise())


def test_gateway_rejection_only_advances_across_the_retried_slice(jobs):
    from langchain_core.exceptions import ContextOverflowError

    async def exercise():
        storage, access, _, root = jobs
        storage.memory.prepare_wiki(now=time.time())
        source(access, 's', text='长中文原文'*450+'最后的边界', at=time.time()-1)
        model = StreamingToolModel(metadata={MODEL_LIMITS_METADATA_KEY: {
            'context_window_tokens':32000, 'max_output_tokens':4096}},
            replies=[ContextOverflowError('configured gateway rejects input'),
                     ContextOverflowError('gateway rejects the smaller request'),
                     call('submit_extraction', dict(overview=OVERVIEW, proposals=[]), 'remaining')])
        queue = MemoryJobs(access, ModelCatalog('A', {'A':model}))
        try:
            receipt = await queue.request(source_session_id='s', target_session_id='s',
                                          workspace_root=root, origin_run_id='R', model_id='A')
            await queue.after_finish('s','R','completed',model_id='A')
            await queue.wait_idle()
            job = queue._entries[receipt['task_id']]
            assert (job.result_status, job.batches, job.overview_saved, job.failed) == ('partial',2,1,1)
            projected = [json.loads(request[1].content)['batch']['units'] for request in model.seen]
            assert '最后的边界' in projected[0][0]['text']
            assert '最后的边界' not in projected[1][0]['text']
            assert any('最后的边界' in unit['text'] for unit in projected[2] if unit['origin']=='new')
        finally:
            await queue.aclose()

    asyncio.run(exercise())


def test_duplicate_body_with_null_conditions_is_caught_across_pages(jobs):
    from memory_wiki_helpers import record

    async def exercise():
        storage, access, _, root = jobs
        now = time.time()
        storage.memory.prepare_wiki(now=now)
        workspace = storage.sessions.get_workspace_binding()['workspace_id']
        with storage.memory.wiki_edit('workspace', workspace, now=now, capacity=30) as writer:
            page = writer.new_page('working_agreements','已有规则','')
            writer.apply(pages=[page], memories=[record(page['page_id'], workspace_id=workspace,
                body=PROPOSAL['body'], expires_at=now+3600)])
        source(access, 's', text='以后回归使用 .venv', at=now-1)
        model = StreamingToolModel(metadata={MODEL_LIMITS_METADATA_KEY: {
            'context_window_tokens':32000, 'max_output_tokens':4096}},
            replies=[call('submit_extraction', dict(overview=OVERVIEW, proposals=[PROPOSAL]), 'a'),
                     call('memory', dict(action='list_pages'), 'list'),
                     call('submit_changes', {'changes':[dict(action='ADD',p='P1',page={'new_title':'重复页'})]}, 'dup'),
                     call('submit_changes', {'changes':[]}, 'empty')])
        queue = MemoryJobs(access, ModelCatalog('A', {'A':model}))
        try:
            receipt = await queue.request(source_session_id='s', target_session_id='s',
                                          workspace_root=root, origin_run_id='R', model_id='A')
            await queue.after_finish('s','R','completed',model_id='A')
            await queue.wait_idle()
            job = queue._entries[receipt['task_id']]
            assert (job.result_status, job.saved, job.failed) == ('completed',0,0)
            assert json.loads(model.seen[-1][-1].content)['issues'][0]['code'] == 'memory_duplicate'
            assert storage.database.connection.execute('SELECT COUNT(*) FROM naiyue_memory_pages').fetchone()[0] == 1
            assert storage.database.connection.execute('SELECT COUNT(*) FROM naiyue_memories').fetchone()[0] == 1
        finally:
            await queue.aclose()

    asyncio.run(exercise())


@pytest.mark.parametrize('scenario', ['ambiguous_delete', 'overflow', 'empty_retry', 'timeout', 'duplicate', 'last_duplicate'])
def test_background_failure_boundaries(jobs, scenario, caplog):
    from langchain_core.exceptions import ContextOverflowError
    from naiyue_test_agent.memory_settings import MemorySettings
    from test_memory_wiki_mutations import args

    async def exercise():
        storage, access, _, root = jobs
        now = time.time()
        storage.memory.prepare_wiki(now=now)
        access.settings = MemorySettings(auto_enabled=False,
            max_model_calls={'ambiguous_delete': 3, 'empty_retry': 2, 'last_duplicate': 2}.get(scenario, 5))
        if scenario == 'ambiguous_delete':
            old = source(access, 's', text='此前的回归约定', at=now-60)
            workspace = storage.sessions.get_workspace_binding()['workspace_id']
            item = access.query_wiki('s', workspace, args(sources=[old]), now=now)['item']
        source(access, 's', text='以后回归使用 .venv，并撤销此前约定', at=now-1)
        proposal = dict(PROPOSAL, evidence_ids=['E2' if scenario == 'ambiguous_delete' else 'E1'])

        def plan(*changes):
            return call('submit_changes', {'changes': list(changes)})

        first = dict(action='ADD', p='P1', page={'new_title': '回归'})
        second = dict(action='ADD', p='P2', page={'new_title': '运行环境'})
        directory = call('memory', {'action': 'list_pages'})
        if scenario == 'ambiguous_delete':
            proposals = [proposal, proposal]
            follow = [directory, call('memory', dict(action='read_page', page_id=item['page_id'])),
                      plan(dict(action='DELETE', p='P1', old='O1'),
                           dict(action='UPDATE', p='P2', old=['O1'], body='修正约定'))]
            expected = ('partial', 1, 0)
        elif scenario == 'timeout':
            proposals = [proposal, dict(proposal, topic='collaboration')]
            follow = [TimeoutError(), directory, plan(second)]
            expected = ('partial', 1, 1)
        elif scenario == 'duplicate':
            proposals = [proposal, proposal]
            follow = [directory, plan(first, second), plan(first)]
            expected = ('completed', 1, 1)
        elif scenario == 'last_duplicate':
            proposals = [proposal, proposal, dict(proposal, body='撤销此前约定')]
            follow = [directory, plan(first, second, dict(action='ADD', p='P3', page={'new_title': '撤销'}))]
            expected = ('partial', 1, 1)
        else:
            proposals = [proposal, dict(proposal, evidence_ids=['E99'])]
            retry = ContextOverflowError('input too long') if scenario == 'overflow' else call('submit_extraction', {})
            follow = [retry, directory, plan(first)]
            expected = ('partial', 1, 1)
        from test_memory_jobs import MemoryToolModel
        model = MemoryToolModel(replies=[
            call('submit_extraction', dict(overview=OVERVIEW, proposals=proposals)), *follow])
        queue = MemoryJobs(access, ModelCatalog('A', {'A': model}))
        try:
            receipt = await queue.request(source_session_id='s', target_session_id='s',
                                          workspace_root=root, origin_run_id='R', model_id='A')
            await queue.after_finish('s', 'R', 'completed', model_id='A')
            await queue.wait_idle()
            job = queue._entries[receipt['task_id']]
            assert (job.result_status, job.overview_saved, job.saved) == expected
            assert not model.replies
            rows = storage.database.connection.execute('SELECT status FROM naiyue_memories').fetchall()
            assert [r[0] for r in rows] == ['active']
            if scenario == 'duplicate':
                assert json.loads(model.seen[-1][-1].content)['issues'][0]['code'] == 'memory_duplicate'
            if scenario == 'ambiguous_delete':
                assert 'memory_review_plan_rejected' in caplog.text and 'memory_review_action_invalid' in caplog.text
            if scenario == 'last_duplicate':
                assert storage.database.connection.execute('SELECT body FROM naiyue_memories').fetchone()[0] == '撤销此前约定'
                assert 'memory_review_commit_outcome' in caplog.text and 'memory_duplicate' in caplog.text
            if scenario in ('overflow', 'empty_retry'):
                assert job.skipped == ['memory_extraction_incomplete']
            if scenario == 'timeout':
                assert 'reason=memory_model_timeout' in caplog.text
        finally:
            await queue.aclose()

    asyncio.run(exercise())


def test_review_reads_accept_neutral_optional_parameters_from_responses():
    from naiyue_test_agent.application.memory.memory_organization_reads import Ledger
    from naiyue_test_agent.application.memory.memory_review_agent import read_request
    from naiyue_test_agent.contracts.memory import MemoryReadError

    ledger = Ledger('workspace', 'working_agreements')
    page_id = 'a' * 32
    ledger.discovered.add(page_id)
    padded = dict(page_id='', old='', cursor='', include_history=False)
    assert read_request(dict(padded, action='list_pages'), ledger)['cursor'] is None
    assert read_request(dict(padded, action='read_page', page_id=page_id), ledger)['page_id'] == page_id
    with pytest.raises(MemoryReadError, match='memory_read_arguments_invalid'):
        read_request(dict(padded, action='list_pages', page_id=page_id), ledger)
    with pytest.raises(MemoryReadError, match='memory_read_arguments_invalid'):
        read_request(dict(padded, action='list_pages', include_history=True), ledger)
