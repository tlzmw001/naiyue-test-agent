"""Real queue -> extraction -> bounded Wiki reads -> atomic commit, without network."""
import asyncio
import json
import time
import pytest
from langchain_core.messages import AIMessage
from naiyue_test_agent.application.memory.memory_jobs import MemoryJobs
from naiyue_test_agent.model_access import ModelCatalog
from test_memory_jobs import jobs,extraction_response,MemoryToolModel
from test_memory_lifecycle import source
from test_async_application import StreamingToolModel, call as tool_call


def msg(value):return AIMessage(content=json.dumps(value,ensure_ascii=False))


def read(request):
    return msg(dict(result=dict(step='read', requests=[{k:v for k,v in request.items() if k!='scope'}])))


def finish(**changes):return msg(dict(result=dict(step='finish',decisions=[],page_changes=[],links=[])|changes))


@pytest.mark.parametrize('failure',[None,'read','bad_proposal','repeat','secret','topic_override'])
def test_wiki_worker_real_lifecycle(jobs,failure):
    async def run():
        storage,access,_,root=jobs
        storage.memory.prepare_wiki(now=time.time())
        access.settings = access.settings.model_copy(update={'max_model_calls':2})
        proposal=dict(topic='working_agreements', title='测试环境', body='使用.venv',
                      basis='user_declaration', reason='长期约定', evidence_ids=['E1'])
        if failure=='secret':
            proposal['body']='Authorization: Bearer private-secret-value'
        if failure=='bad_proposal':
            proposal['evidence_ids']=['E999']
        extraction=extraction_response(proposals=[proposal])
        listing=tool_call('memory', {'action':'list_pages'}, 'dir')
        replies=[extraction]
        if failure=='bad_proposal':
            replies.append(extraction_response(proposals=[proposal]))
        elif failure!='secret':
            if failure=='read':
                replies.extend([tool_call('memory',{'action':'read_page','page_id':'a'*32},'unknown'),
                                tool_call('submit_changes', {'changes':[]}, 'complete')])
            elif failure=='repeat':
                replies.extend([listing, tool_call('memory', {'action':'list_pages'}, 'again')])
            elif failure=='topic_override':
                replies.extend([tool_call('memory', {'action':'list_pages','topic':'stable_knowledge'}, 'override'),
                                tool_call('submit_changes', {'changes':[]}, 'complete')])
            else:
                replies.extend([listing, tool_call('submit_changes', {'changes':[
                    dict(action='ADD', p='P1', page={'new_title':'执行环境'})]}, 'apply')])
        model=MemoryToolModel(replies=replies)
        service=MemoryJobs(access,ModelCatalog('A',{'A':model}))
        try:
            source(access,'s',text='以后测试始终使用.venv',at=time.time()-1)
            result=await service.request(source_session_id='s',target_session_id='s',workspace_root=root,
                origin_run_id='R',model_id='A')
            assert not model.seen
            await service.after_finish('s','R','completed',model_id='A')
            await service.wait_idle()
            job=service._entries[result['task_id']]
            assert job.cleanup_confirmed and job.overview_saved==int(failure!='secret')
            rows=storage.database.connection.execute('SELECT body,status FROM naiyue_memories').fetchall()
            if failure is None:
                assert job.result_status=='completed' and [tuple(r) for r in rows]==[('使用.venv','active')]
                assert len(model.seen)==3
                material = json.loads(model.seen[1][-1].content)
                assert [(item['evidence_id'], item['preview_parts'][0]['text']) for item in material['evidence']] == [
                    ('E1', '以后测试始终使用.venv')]
                assert material['proposals'][0]['reason'] == '长期约定'
                assert 'sources' not in material['proposals'][0]
                proof = storage.database.connection.execute(
                    'SELECT evidence_format, quote, visible_ranges_json FROM naiyue_memory_sources').fetchone()
                assert tuple(proof) == (2, None, json.dumps([[0, len('以后测试始终使用.venv')]]))
            else:
                expected = {'secret':'failed', 'read':'completed', 'topic_override':'completed'}
                assert job.result_status==expected.get(failure,'partial') and rows==[]
                if failure in ('read','topic_override'):
                    expected_code = 'memory_page_not_discovered' if failure=='read' else 'memory_read_arguments_invalid'
                    assert json.loads(model.seen[-1][-1].content)['code']==expected_code
            assert model.replies==[]
        finally:
            await service.aclose()
    asyncio.run(run())


@pytest.mark.parametrize('relation',['supplement','confirm','correction','duplicate','unsupported'])
def test_worker_reads_old_page_before_update(jobs,relation):
    from test_memory_wiki_mutations import args
    async def run():
        storage,access,_,root=jobs
        now=time.time()
        workspace=storage.sessions.get_workspace_binding()['workspace_id']
        storage.memory.prepare_wiki(now=now)
        oldsource=source(access,'s',text='以后使用.venv',at=now-100)
        item=access.query_wiki('s',workspace,args(sources=[oldsource]),now=now)['item']
        correction=relation=='correction'
        source(access,'s',text='改用uv' if correction else '完整确认之前规则继续适用',at=now-1)
        proposal=dict(topic='working_agreements', title='测试环境',
                      body='使用uv' if correction else '使用.venv', basis='user_declaration',
                      reason='长期环境', evidence_ids=['E2'])
        plan=[dict(action='UPDATE', p='P1', old='O1', body='使用uv')] if correction else []
        model=MemoryToolModel(replies=[extraction_response(proposals=[proposal]),
            tool_call('memory', {'action':'list_pages'}, 'list'),
            tool_call('memory', {'action':'read_page','page_id':item['page_id']}, 'read'),
            tool_call('submit_changes', {'changes':plan}, 'submit')])
        service=MemoryJobs(access,ModelCatalog('A',{'A':model}))
        try:
            result=await service.request(source_session_id='s',target_session_id='s',workspace_root=root,
                origin_run_id='R',model_id='A')
            await service.after_finish('s','R','completed',model_id='A')
            await service.wait_idle()
            job=service._entries[result['task_id']]
            assert job.result_status=='completed' and job.overview_saved==1 and len(model.seen)==4
            row=storage.database.connection.execute('SELECT * FROM naiyue_memories').fetchone()
            assert row['memory_id']==item['memory_id']
            assert row['body']==('使用uv' if correction else '使用.venv')
            assert row['evidence_at']==(now-1 if correction else now-100)
            assert row['version']==(2 if correction else 1)
            assert row['expires_at']==item['expires_at']
        finally:
            await service.aclose()
    asyncio.run(run())


def test_stop_organization_waiting_on_model_never_writes(jobs):
    async def run():
        storage,access,_,root=jobs;storage.memory.prepare_wiki(now=time.time())
        from naiyue_test_agent.storage.memory_sql.memory_wiki_writes import WikiWriter
        from memory_wiki_helpers import record
        workspace=storage.sessions.get_workspace_binding()['workspace_id'];p=WikiWriter.new_page('collaboration','习惯','')
        with storage.memory.wiki_edit('workspace',workspace,now=time.time(),capacity=30) as writer:
            writer.apply(pages=[p],memories=[record(p['page_id'],workspace_id=workspace,expires_at=time.time()+86400)])
        entered=asyncio.Event();release=asyncio.Event()
        model=StreamingToolModel(replies=[finish()],entered=entered,release=release)
        service=MemoryJobs(access,ModelCatalog('A',{'A':model}))
        try:
            result=await service.request(source_session_id='s',target_session_id='s',workspace_root=root,origin_run_id='R',model_id='A',
                wiki_request=dict(action='organize',scope='workspace',page_ids=[p['page_id']]))
            await service.after_finish('s','R','completed',model_id='A');await asyncio.wait_for(entered.wait(),5)
            job=service._entries[result['task_id']];job.control.request('user')
            await service.wait_idle()
            assert job.result_status=='stopped' and job.saved==0 and len(model.seen)==1
            assert storage.database.connection.execute('SELECT version FROM naiyue_memories').fetchone()[0]==1
        finally:release.set();await service.aclose()
    asyncio.run(run())


def test_independent_topics_commit_without_invalidating_each_other(jobs):
    async def run():
        storage,access,_,root=jobs;storage.memory.prepare_wiki(now=time.time())
        proposals=[];replies=[]
        for i,topic in enumerate(('working_agreements','stable_knowledge'),1):
            proposals.append(dict(topic=topic, scope='workspace', title=f'事项{i}', body=f'规则{i}',
                                  basis='user_declaration', reason='长期', evidence_ids=['E1']))
            replies.extend([tool_call('memory', {'action':'list_pages'}, f'list{i}'),
                tool_call('submit_changes', {'changes':[{'action':'ADD','p':f'P{i}',
                          'page':{'new_title':f'主题{i}'}}]}, f'submit{i}')])
        model=MemoryToolModel(replies=[extraction_response(proposals=proposals),*replies])
        service=MemoryJobs(access,ModelCatalog('A',{'A':model}))
        try:
            source(access,'s',text='两条长期规则',at=time.time()-1)
            result=await service.request(source_session_id='s',target_session_id='s',workspace_root=root,origin_run_id='R',model_id='A')
            await service.after_finish('s','R','completed',model_id='A');await service.wait_idle()
            job=service._entries[result['task_id']]
            assert job.result_status=='completed' and job.saved==2 and len(model.seen)==5
            assert storage.database.connection.execute('SELECT COUNT(*) FROM naiyue_memories').fetchone()[0]==2
            assert [row['topic'] for row in storage.database.read_rows('SELECT topic FROM naiyue_memory_pages ORDER BY title', ())] == [
                'working_agreements', 'stable_knowledge']
            for call_index, topic in ((1, 'working_agreements'), (3, 'stable_knowledge')):
                system, material = model.seen[call_index]
                initial = json.loads(material.content)
                assert initial['topic'] == topic
                assert initial['overview'] == extraction_response().tool_calls[0]['args']['overview']
                assert model.seen[call_index + 1][:2] == [system, material]
                assert model.seen[call_index + 1][-1].tool_call_id == f'list{1 if call_index == 1 else 2}'
        finally:await service.aclose()
    asyncio.run(run())


def test_explicit_organize_can_request_directories_in_two_topics(jobs):
    from memory_wiki_helpers import record
    from naiyue_test_agent.storage.memory_sql.memory_wiki_writes import WikiWriter

    async def run():
        storage, access, _, root = jobs
        now = time.time()
        storage.memory.prepare_wiki(now=now)
        workspace = storage.sessions.get_workspace_binding()['workspace_id']
        pages = [WikiWriter.new_page(topic, topic, '') for topic in ('working_agreements', 'stable_knowledge')]
        with storage.memory.wiki_edit('workspace', workspace, now=now, capacity=30) as writer:
            writer.apply(pages=pages, memories=[record(page['page_id'], workspace_id=workspace, expires_at=now+86400)
                                                for page in pages])
        requests = [dict(action='list_pages', topic=page['topic']) for page in pages]
        model = StreamingToolModel(replies=[msg(dict(result=dict(step='read', requests=requests))), finish()])
        service = MemoryJobs(access, ModelCatalog('A', {'A': model}))
        try:
            result = await service.request(source_session_id='s', target_session_id='s', workspace_root=root,
                origin_run_id='R', model_id='A', wiki_request=dict(action='organize', scope='workspace',
                    page_ids=[page['page_id'] for page in pages]))
            await service.after_finish('s', 'R', 'completed', model_id='A')
            await service.wait_idle()
            job = service._entries[result['task_id']]
            assert (job.result_status, job.failed, job.saved, job.overview_saved) == ('completed', 0, 0, 0)
            feedback = json.loads(model.seen[1][-1].content)
            assert feedback['previous_step']['result']['requests'] == requests
            directories = [json.loads(reply['content'][8:-4])['pages'] for reply in feedback['read_results']]
            assert [[page['page_id'] for page in directory] for directory in directories] == [
                [page['page_id']] for page in pages]
        finally:
            await service.aclose()

    asyncio.run(run())


@pytest.mark.parametrize('bad_destination', ['N2', None])
def test_last_review_call_writes_only_with_a_known_independent_destination(jobs, bad_destination, caplog):
    async def run():
        storage,access,_,root=jobs;storage.memory.prepare_wiki(now=time.time())
        access.settings = access.settings.model_copy(update={'max_model_calls':3})
        p=dict(topic='working_agreements', title='测试环境', body='使用.venv',
               basis='user_declaration', reason='长期约定', evidence_ids=['E1'])
        invalid = dict(action='ADD', p='P2', page=bad_destination)
        finish_plan = tool_call('submit_changes', {'changes':[
            dict(action='ADD', p='P1', page={'new_title':'环境'}), invalid]}, 'write')
        model=MemoryToolModel(replies=[extraction_response(proposals=[p,dict(p,title='报告',body='保存报告')]),
            tool_call('memory', {'action':'list_pages'}, 'directory'), finish_plan,
            tool_call('submit_changes', {'changes':[
                dict(action='ADD', p='P1', page={'new_title':'环境'}), invalid]}, 'retry')])
        service=MemoryJobs(access,ModelCatalog('A',{'A':model}))
        try:
            source(access,'s',text='以后使用.venv并保存报告',at=time.time()-1)
            result=await service.request(source_session_id='s',target_session_id='s',workspace_root=root,origin_run_id='R',model_id='A')
            await service.after_finish('s','R','completed',model_id='A');await service.wait_idle()
            job=service._entries[result['task_id']]
            assert job.result_status == 'partial'
            assert job.failed == 1 and len(model.seen) == 4 and not model.replies
            assert json.loads(model.seen[-1][-1].content)['issues'][0]['code'] in (
                'memory_review_action_invalid', 'memory_read_incomplete')
            rows = [r['body'] for r in storage.database.connection.execute('SELECT body FROM naiyue_memories')]
            if bad_destination is None:
                assert job.saved == 0 and rows == []
                assert 'memory_review_plan_rejected' in caplog.text
            else:
                assert job.saved == 1 and rows == ['使用.venv']
                assert 'reason=memory_review_plan_incomplete' in caplog.text
        finally:await service.aclose()
    asyncio.run(run())


def test_personal_scope_review_discards_only_unsupported_proposal(jobs):
    async def run():
        storage, access, _, root = jobs
        storage.memory.prepare_wiki(now=time.time())
        source(access, 's', text='这个项目以后只跑退款回归。', at=time.time() - 1)
        project = dict(topic='working_agreements', scope='workspace', title='项目回归',
                       body='在当前项目只跑退款回归。', basis='user_declaration',
                       reason='用户明确限定项目', evidence_ids=['E1'])
        personal = dict(project, scope='personal', body='用户在所有项目都只跑退款回归。')
        model = MemoryToolModel(replies=[
            extraction_response(proposals=[personal, project]),
            tool_call('submit_changes', {'changes':[]}, 'skip'),
            tool_call('memory', {'action':'list_pages'}, 'list'),
            tool_call('submit_changes', {'changes':[dict(action='ADD',p='P2',page={'new_title':'回归'})]}, 'save'),
        ])
        service = MemoryJobs(access, ModelCatalog('A', {'A': model}))
        try:
            receipt = await service.request(source_session_id='s', target_session_id='s', workspace_root=root,
                                            origin_run_id='R', model_id='A')
            await service.after_finish('s', 'R', 'completed', model_id='A')
            await service.wait_idle()
            job = service._entries[receipt['task_id']]
            assert (job.overview_saved, job.saved, job.failed) == (1, 1, 0)
            assert not model.replies and len(model.seen) == 4
            assert json.loads(model.seen[1][-1].content)['scope'] == 'personal'
            rows = storage.database.connection.execute('SELECT scope,body FROM naiyue_memories').fetchall()
            assert [tuple(row) for row in rows] == [('workspace', project['body'])]
        finally:
            await service.aclose()

    asyncio.run(run())
