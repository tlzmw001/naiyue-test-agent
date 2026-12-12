"""Migration of the S7 review regressions onto the S8 task entry."""
import asyncio
import json
import time

import pytest
from langchain_core.exceptions import ContextOverflowError
from langchain_core.messages import AIMessage, HumanMessage

from naiyue_test_agent.application.memory.memory_job_runner import drive
from naiyue_test_agent.application.memory.memory_review_agent import Review
from naiyue_test_agent.contracts.memory import overview_coverage_notes
from test_async_application import call
from test_memory_background_agents import OVERVIEW, PROPOSAL
from test_memory_batches import archive, save
from test_memory_job_runner import fixture
from test_memory_jobs import MemoryToolModel, extraction_response
from test_memory_wiki_repair import directory, stage_worker, submit


def add(p, title):
    return dict(action='ADD', p=p, page={'new_title':title})


def test_personal_decision_missing_cited_human_gets_prewrite_correction(archive, tmp_path):
    async def run():
        now = time.time()
        archive.memory.prepare_wiki(now=now)
        save(archive, [HumanMessage(id='u', content='所有项目都用虚拟环境。',
              additional_kwargs={'naiyue_human_input':True}),
              AIMessage(id='ai',content='好的，用虚拟环境。')], occurred_at=now-1)
        proposal = dict(PROPOSAL, scope='personal', evidence_ids=['E1','E2'])
        proposal['body'] = '所有项目都用虚拟环境。'
        action = add('P1','个人偏好')
        model = MemoryToolModel(replies=[extraction_response(proposals=[proposal]), directory(),
            submit([dict(action, evidence_ids=['E2'])], 'missing-human'), submit([action])])
        service, job, _ = fixture(archive, tmp_path, model)
        job.upper = 2
        try:
            await drive(service, job)
            assert (job.result_status, job.saved, job.failed, len(model.seen)) == ('completed', 1, 0, 4)
            feedback = json.loads(model.seen[-1][-1].content)
            assert feedback['issues'][0]['code'] == 'memory_scope_evidence_required'
            assert model.seen[-1][-1].tool_call_id == 'missing-human'
        finally:
            service.memory.close()
    asyncio.run(run())


@pytest.mark.parametrize('orphan',['P2','P3'])
def test_omitted_proposals_leave_no_orphan_pages(archive, tmp_path, orphan):
    async def run():
        proposals = [dict(PROPOSAL, body=f'规则 {i}') for i in range(1,4)]
        selected = [f'P{i}' for i in range(1,4) if f'P{i}' != orphan]
        plan = [add(key,key) for key in selected]
        service, job, _ = stage_worker(archive, tmp_path, [
            extraction_response(proposals=proposals), directory(), submit(plan)])
        try:
            await drive(service, job)
            assert (job.result_status, job.saved, job.failed) == ('completed', 2, 0)
            db = archive.database.connection
            assert [r[0] for r in db.execute('SELECT title FROM naiyue_memory_pages ORDER BY title')] == selected
            assert db.execute('SELECT count(*) FROM naiyue_memory_page_links').fetchone()[0] == 0
        finally:
            service.memory.close()
    asyncio.run(run())


@pytest.mark.parametrize('invalid_field',['links','page_changes'])
def test_automatic_review_cannot_change_page_metadata_or_links(archive, tmp_path, invalid_field):
    from memory_wiki_helpers import record
    from naiyue_test_agent.storage.memory_sql.memory_wiki_writes import WikiWriter

    async def run():
        service, job, _ = stage_worker(archive, tmp_path, [])
        pages = [WikiWriter.new_page('working_agreements', title, '') for title in ('原页','已关联页')]
        origin, target = (page['page_id'] for page in pages)
        now = time.time()
        with archive.memory.wiki_edit('workspace', job.project_id, now=now, capacity=30) as writer:
            writer.apply(pages=pages, memories=[
                record(page['page_id'], workspace_id=job.project_id, expires_at=now+86400) for page in pages],
                links=[dict(page_id=origin, targets=[dict(scope='workspace', page_id=target, description='原有关联')])])
        changes = [add('P1','新约定')]
        job.model.replies.extend([extraction_response(proposals=[PROPOSAL]), directory(),
            call('submit_changes', {'changes':changes, invalid_field:[]}, 'invalid'), submit(changes)])
        try:
            await drive(service, job)
            assert (job.result_status, job.saved, job.failed) == ('completed', 1, 0)
            assert json.loads(job.model.seen[-1][-1].content)['code'] == 'memory_review_action_invalid'
            db = archive.database.connection
            assert dict(db.execute('SELECT page_id,title FROM naiyue_memory_pages'))[origin] == '原页'
            links = db.execute('SELECT from_page_id,to_page_id,description FROM naiyue_memory_page_links')
            assert list(map(tuple, links)) == [(origin,target,'原有关联')]
        finally:
            service.memory.close()
    asyncio.run(run())


@pytest.mark.parametrize('overflow',['first_request','after_read','after_feedback','read_bytes','gateway'])
def test_organization_overflow_does_not_split_and_keeps_independent_group(archive, tmp_path, monkeypatch, overflow):
    async def run():
        now = time.time()
        archive.memory.prepare_wiki(now=now)
        texts = ['项目的报告要写结果', '并附上路径']
        save(archive, [HumanMessage(id=f'u{i}',content=text,additional_kwargs={'naiyue_human_input':True})
                       for i,text in enumerate(texts)], occurred_at=now-1)
        proposals = [dict(PROPOSAL,evidence_ids=['E1','E2']),
                     dict(PROPOSAL,title='路径',body='报告附上路径',evidence_ids=['E2']),
                     dict(PROPOSAL,topic='stable_knowledge',body='独立的稳定知识')]
        replies = [extraction_response(proposals=proposals, overview=OVERVIEW)]
        if overflow in ('after_read','read_bytes'):
            replies.append(directory())
        if overflow == 'after_feedback':
            replies.append(submit([dict(ADD_ACTION,p='unknown')], 'bad'))
        if overflow == 'gateway':
            replies.append(ContextOverflowError('test context overflow'))
        replies.extend([directory(),submit([add('P3','稳定知识')])])
        model = MemoryToolModel(replies=replies)
        service,job,_ = fixture(archive,tmp_path,model,comparison_material_bytes=4096)
        job.upper = 2
        original_measure = Review.measure

        def measure(review, messages, tools=None):
            count, measurement = original_measure(review,messages,tools)
            large_group = review.ledger.topic == 'working_agreements'
            if large_group and (overflow == 'first_request' or
                                overflow in ('after_read','after_feedback') and len(messages) > 1):
                return review.cap+1, measurement
            return count, measurement

        monkeypatch.setattr(Review,'measure',measure)
        if overflow == 'read_bytes':
            original_fetch = Review.fetch

            def fetch(review, request):
                payload, state, expiry, page = original_fetch(review,request)
                if review.ledger.topic == 'working_agreements':
                    payload['pages'] = [dict(page_id='a'*32,title='过'*2000,description='')]
                return payload,state,expiry,page

            monkeypatch.setattr(Review,'fetch',fetch)
        try:
            await drive(service,job)
            assert (job.result_status,job.overview_saved,job.saved,job.batches,job.start) == ('partial',1,1,1,(3,0))
            assert not model.replies
            groups = [json.loads(messages[1].content) for messages in model.seen[1:]]
            ids = [[p['proposal_id'] for p in group['proposals']] for group in groups]
            assert ids == ([] if overflow == 'first_request' else [['P1','P2']])+[['P3'],['P3']]
            if overflow != 'first_request':
                assert [u['preview_parts'][0]['text'] for u in groups[0]['evidence']] == texts
            assert all(group['overview'] == OVERVIEW for group in groups)
            assert len(model.seen[-2]) == 2
            assert overview_coverage_notes(job.skipped) == []
            assert [row[0] for row in archive.database.connection.execute('SELECT body FROM naiyue_memories')] == [
                proposals[2]['body']]
        finally:
            service.memory.close()
    asyncio.run(run())


ADD_ACTION = add('P1','工作约定')
