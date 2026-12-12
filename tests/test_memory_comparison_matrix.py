"""Frozen calibration decisions exercise the production worker, not model quality."""
import asyncio
import hashlib
import json
import time
from pathlib import Path
import pytest
from langchain_core.messages import HumanMessage
from test_memory_batches import archive, save, batch
from memory_wiki_helpers import proposed
from test_memory_job_runner import fixture
from test_memory_jobs import MemoryToolModel
from memory_wiki_helpers import extract, extraction_proposal, review_read, review_plan
from naiyue_test_agent.application.memory.memory_wiki_protocol import bind_extraction
from naiyue_test_agent.application.memory.memory_job_runner import drive

# Keep the frozen S6 inputs and assert the S8 write and expiry contract.
PATH=Path(__file__).parent/'data/memory_optimization/comparison_s6.json'
assert hashlib.sha256(PATH.read_bytes()).hexdigest()==json.loads(PATH.with_name('comparison_s6_protocol.json').read_text())['fixtures_sha256']
DATA=json.loads(PATH.read_text())


def extraction(body, evidence_id):
    return proposed(matter='本地回归环境', subject='本地回归环境', body=body,
                    sources=[dict(evidence_id=evidence_id)])


@pytest.mark.parametrize('case', DATA['cases'], ids=lambda c: c['id'])
def test_fixed_comparison_decisions(case, archive, tmp_path):
    async def run():
        now = time.time()
        archive.memory.prepare_wiki(now=now)
        service, job, _ = fixture(archive, tmp_path, MemoryToolModel(replies=[]), max_model_calls=3)
        try:
            first = None
            if case['old_body']:
                at = now - case['old_age']
                save(archive, [HumanMessage(id='old', content=case['old_body'],
                    additional_kwargs={'naiyue_human_input': True})], occurred_at=at)
                bound = bind_extraction(extraction(case['old_body'], 'E1'), batch(archive), 1)
                page = dict(topic='working_agreements', title='本地回归环境', description='')
                request = dict(action='record', scope='workspace', destination={'new_page': page},
                               proposal=bound['proposal'], sources=bound['sources'])
                first = service.memory.query_wiki('session', job.project_id, request, now=at)['item']
            text = case['claim_body'] or '今天暂时试试本地回归，尚未确定长期选择。'
            save(archive, [HumanMessage(id='new', content=text,
                additional_kwargs={'naiyue_human_input': True})], occurred_at=now-case['new_age'])
            eid = next(u['evidence_id'] for u in batch(archive)['units'] if u['message_id'] == 'new')
            proposal = extraction(text, eid)
            relation = case['relation']
            replies = [extract([extraction_proposal(proposal)])]
            expired = case['id'] == 'expired_partial'
            if first:
                replies.extend([
                    review_read(action='list_pages'),
                    review_read(action='read_page', page_id=first['page_id']),
                ])
            if not expired:
                if relation == 'correction':
                    replies.append(review_plan(dict(action='UPDATE', p='P1', old='O1', body=text)))
                else:
                    replies.append(review_plan())
            if expired:
                replies.append(review_plan(dict(action='UPDATE', p='P1', old='O1', body=text)))
            expected_calls = len(replies)
            job.model.replies = replies
            job.upper = 2 if first else 1
            await drive(service, job)
            assert job.saved == int(relation == 'correction' and not case['expected_failed'])
            assert job.failed == (1 if expired else case['expected_failed'])
            assert job.overview_saved == 1 and len(job.model.seen) == expected_calls
            assert not job.model.replies
            rows = archive.database.connection.execute('SELECT * FROM naiyue_memories').fetchall()
            assert len(rows) == case['expected_rows']
            if first:
                row, = rows
                assert row['memory_id'] == first['memory_id']
                assert row['version'] == 1 + job.saved
                assert row['expires_at'] == first['expires_at']
                if relation != 'correction' or case['expected_failed']:
                    assert row['body'] == case['old_body']
                else:
                    assert row['body'] == case['claim_body']
                if case['confirmation'] in ('partial', 'unknown'):
                    assert row['expires_at'] == first['expires_at']
                    assert row['evidence_at'] == row['last_confirmed_at'] == first['evidence_at']
                if expired:
                    assert row['expires_at'] < now
                    assert 'wiki_organization_failed' in job.skipped
                    assert json.loads(job.model.seen[-1][-1].content)['code'] == 'memory_page_not_discovered'
        finally:
            service.memory.close()
    asyncio.run(run())
