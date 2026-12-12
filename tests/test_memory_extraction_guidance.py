"""Current extraction and organization prompts preserve evidence boundaries."""
import asyncio
import json

from memory_wiki_helpers import proposed, extract, extraction_proposal, review_read, review_plan
from naiyue_test_agent.application.memory.memory_job_runner import drive
from test_memory_semantic_inputs import inputs


def actual_prompt(inputs):
    from test_memory_jobs import MemoryToolModel

    service, job, *_ = inputs
    job.model = MemoryToolModel(replies=[extract()])
    job.released = True
    asyncio.run(drive(service, job))
    return job.model.seen[0][0].content


def test_actual_extraction_request_preserves_concrete_topic_guidance(inputs):
    prompt = actual_prompt(inputs)
    assert 'Keep concrete object and environment names from the cited evidence' in prompt
    assert 'Working agreements' in prompt and 'Stable knowledge' in prompt


def test_actual_extraction_request_allows_partial_confirmation_without_invention(inputs):
    prompt = actual_prompt(inputs)
    assert 'can be proposed without the old agreement in this batch' in prompt
    assert 'Never invent the missing agreement' in prompt


def test_named_topic_and_partial_confirmation_reach_wiki_worker(inputs):
    from scripts.memory_evaluation_cases import seed_sources
    from test_memory_jobs import MemoryToolModel

    async def run():
        service, job, old, _, at = inputs
        text = '本地回归仍沿用原约定且CI不在本次确认范围内。'
        saved = seed_sources(service.storage, 'probe', [dict(id='confirm-local', role='user', text=text)], at=at+30)
        job.upper = saved['upper']
        job.released = True
        from naiyue_test_agent.application.memory.memory_job_runner import _prepare
        from naiyue_test_agent.application.memory.memory_extraction_agent import Extraction
        job.model = MemoryToolModel(replies=[])
        material, *_ = await _prepare(service, job, job.upper, Extraction(job, service.settings))
        eid = next(key for key, unit in material['evidence_map'].items() if unit['message_id'] == 'confirm-local')
        proposal = proposed(matter='本地回归环境', subject='本地回归环境',
            body='本地仍沿用原约定，CI不在此次确认范围。', sources=[dict(evidence_id=eid)], scope_evidence_ids=[eid])
        job.model.replies = [
            extract([extraction_proposal(proposal | {'title': '本地回归环境'})]),
            review_read(action='list_pages'),
            review_read(action='read_page', page_id=old['page_id']),
            review_plan(),
        ]
        await drive(service, job)
        assert job.saved == 0 and job.overview_saved == 1 and job.failed == 0
        assert job.result_status == 'completed' and len(job.model.seen) == 4
        material = json.loads(job.model.seen[1][-1].content)
        assert material['proposals'][0]['title'] == '本地回归环境'
        assert material['proposals'][0]['evidence_ids'] == [eid]
        connection = service.storage.database.connection
        row = connection.execute('SELECT * FROM naiyue_memories WHERE memory_id=?', (old['memory_id'],)).fetchone()
        assert row['version'] == old['version'] and row['expires_at'] == old['expires_at']
        assert row['body'] == inputs[3][4]['sources'][0]['text']
        sources = service.storage.memory.wiki_sources([(old['memory_id'], old['version'])])
        assert {(s['message_id'], s['quote']) for s in sources} == {
            ('probe-e11-prior-assistant', row['body'])}

    asyncio.run(run())


def test_organization_prompt_treats_unconfirmed_ci_as_supplement():
    from naiyue_test_agent.application.memory.memory_wiki_protocol import ORGANIZE_PROMPT

    assert 'CI is not yet confirmed' in ORGANIZE_PROMPT
    assert 'choose supplement' in ORGANIZE_PROMPT
    assert 'not a correction of the existing CI rule' in ORGANIZE_PROMPT


def test_extraction_scope_guidance_keeps_project_exceptions_local(inputs):
    prompt = actual_prompt(inputs)
    assert 'Scope workspace by default' in prompt
    assert 'From now on does not establish cross-project scope' in prompt
    assert 'keep the project exception out of the personal proposal' in prompt
