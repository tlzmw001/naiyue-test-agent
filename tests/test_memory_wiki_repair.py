"""Native review correction and explicit maintenance plan validation."""
import asyncio
import json

import pytest
from langchain_core.messages import AIMessage
from naiyue_test_agent.application.memory.memory_job_runner import drive
from test_memory_batches import archive
from test_memory_proposal_comparison import _wiki_worker_case
from test_memory_background_agents import PROPOSAL
from test_async_application import call
from test_memory_jobs import extraction_response
from naiyue_test_agent.model_access import MODEL_LIMITS_METADATA_KEY


def stage_worker(archive, tmp_path, replies, max_calls=10):
    service, job, events = _wiki_worker_case(archive, tmp_path, replies)
    job.model.metadata = {MODEL_LIMITS_METADATA_KEY: {
        'context_window_tokens': 32000, 'max_output_tokens': 4096}}
    service.settings = service.settings.model_copy(update={'max_model_calls':max_calls})
    return service, job, events


ADD = dict(action='ADD', p='P1', page={'new_title':'测试规则'})


def directory():
    return call('memory', {'action':'list_pages'}, 'dir')


def submit(changes, identity='submit'):
    return call('submit_changes', {'changes':changes}, identity)


@pytest.mark.parametrize(('changes', 'code'), [
    ({'page': None}, 'memory_review_action_invalid'),
    ({'page': 'f'*32}, 'memory_read_incomplete'),
    ({'p': []}, 'memory_review_action_invalid'),
    ({'p': 'P9'}, 'memory_proposal_invalid'),
    ({'evidence_ids': ['E404']}, 'memory_evidence_id_invalid'),
    ({'action': 'UPDATE', 'old': 'O9', 'body': '有效正文', 'page': None}, 'memory_review_action_invalid'),
    ({'action': 'DELETE', 'old': 'O9', 'page': None}, 'memory_review_action_invalid'),
])
def test_finish_parameter_correction_commits_once(archive, tmp_path, changes, code):
    async def run():
        overview = dict(goal='验证本地环境', progress='已读取配置', blockers='', next_step='核对运行结果')
        service, job, _ = stage_worker(archive, tmp_path, [
            extraction_response(overview=overview, proposals=[PROPOSAL]), directory(),
            submit([dict(ADD, **changes)], 'wrong'), submit([ADD])])
        try:
            await drive(service, job)
            assert (job.result_status, job.overview_saved, job.saved, job.failed) == ('completed', 1, 1, 0)
            assert len(job.model.seen) == 4 and not job.model.replies
            initial, after_read, after_error = job.model.seen[1:]
            assert json.loads(initial[1].content)['overview'] == overview
            assert after_read[:len(initial)] == initial and after_error[:len(after_read)] == after_read
            assert after_read[-1].tool_call_id == 'dir' and json.loads(after_read[-1].content)['complete']
            assert after_error[-1].tool_call_id == 'wrong'
            assert json.loads(after_error[-1].content)['issues'][0]['code'] == code
            assert archive.database.connection.execute('SELECT count(*) FROM naiyue_memories').fetchone()[0] == 1
        finally:
            service.memory.close()
    asyncio.run(run())


@pytest.mark.parametrize(('invalid','code'), [
    (AIMessage(content='', invalid_tool_calls=[dict(type='invalid_tool_call', name='memory',
         id='bad',args='{broken PRIVATE_VALUE',error='invalid')]), 'memory_tool_arguments_invalid'),
    (call('memory', {'action':'read_page'}, 'bad'), 'memory_read_arguments_invalid'),
    (call('memory', {'action':'UNKNOWN_PRIVATE_VALUE'}, 'bad'), 'memory_read_arguments_invalid'),
])
def test_bad_syntax_or_step_can_be_resubmitted_before_reads(archive, tmp_path, invalid, code):
    async def run():
        service, job, _ = stage_worker(archive, tmp_path, [
            extraction_response(proposals=[PROPOSAL]), invalid, directory(), submit([ADD])])
        try:
            await drive(service, job)
            assert (job.saved, job.failed, job.overview_saved) == (1, 0, 1)
            feedback = job.model.seen[2][-1]
            assert feedback.tool_call_id == 'bad'
            assert json.loads(feedback.content)['code'] == code and 'PRIVATE_VALUE' not in feedback.content
        finally:
            service.memory.close()
    asyncio.run(run())


def test_read_and_finish_share_stage_call_limit(archive, tmp_path):
    async def run():
        service, job, _ = stage_worker(archive, tmp_path, [extraction_response(proposals=[PROPOSAL]),
            call('memory', {}, 'bad'), directory(), submit([dict(ADD, page=None)])], max_calls=3)
        try:
            await drive(service, job)
            assert len(job.model.seen) == 4 and not job.model.replies
            assert job.failed == 1 and job.saved == 0 and job.overview_saved == 1
        finally:
            service.memory.close()
    asyncio.run(run())


@pytest.mark.parametrize('invalid', [
    AIMessage(content='{}', response_metadata={'finish_reason':'length'}),
    AIMessage(content='{}', additional_kwargs={'refusal':'declined'}),
    call('submit_changes', {'changes':[]}, ''),
])
def test_refused_truncated_or_ambiguous_output_is_terminal(archive, tmp_path, invalid):
    async def run():
        service, job, _ = stage_worker(archive, tmp_path, [extraction_response(proposals=[PROPOSAL]),invalid])
        try:
            await drive(service, job)
            assert len(job.model.seen) == 2 and job.saved == 0 and job.failed == job.overview_saved == 1
        finally:
            service.memory.close()
    asyncio.run(run())


@pytest.mark.parametrize(('decision', 'expected'), [
    ({'relation': 'move', 'proposal_ids': ['P1'], 'old_refs': ['O1'], 'target_old_ref': 'O1', 'destination': 'page'}, 'proposal_ids'),
    ({'relation': 'supplement', 'old_refs': ['O1','O1'], 'target_old_ref': 'O1'}, 'old_refs'),
    ({'relation': 'merge', 'old_refs': ['O1'], 'target_old_ref': 'O1'}, 'participants'),
    ({'relation': 'add', 'old_refs': ['O1'], 'destination': 'page'}, 'old_refs'),
])
def test_relation_specific_parameter_combinations(decision, expected):
    from naiyue_test_agent.application.memory.memory_organization_feedback import finish_feedback
    from naiyue_test_agent.application.memory.memory_wiki_protocol import Finish
    selected = {'P1': {'evidence_ids':['E1']}} if decision.get('proposal_ids') else {}
    plan = Finish.model_validate(dict(step='finish', decisions=[decision]))
    assert expected in str(finish_feedback(plan, selected))


def test_new_page_refs_in_links_are_declared():
    from naiyue_test_agent.application.memory.memory_organization_feedback import finish_feedback
    from naiyue_test_agent.application.memory.memory_wiki_protocol import Finish
    plan = Finish.model_validate(dict(step='finish', decisions=[], links=[{'page':'page','targets':['N4']}]))
    assert 'links[0].targets' in str(finish_feedback(plan, {}))


def test_merge_requires_cited_evidence_for_each_new_proposal():
    from naiyue_test_agent.application.memory.memory_organization_feedback import finish_feedback
    from naiyue_test_agent.application.memory.memory_wiki_protocol import Finish
    from memory_wiki_helpers import proposed

    selected = {'P1': {'evidence_ids':['E1']}, 'P2': {'evidence_ids':['E2']}}
    proposal = {k:v for k,v in proposed().items() if k not in ('matter','scope','topic','sources','scope_evidence_ids')}
    plan = Finish.model_validate(dict(step='finish', decisions=[dict(relation='merge',
        target_old_ref='O1', old_refs=['O1'], proposal_ids=['P1','P2'], evidence_ids=['E1'], proposal=proposal)]))
    assert 'evidence_ids' in str(finish_feedback(plan, selected))
    plan.decisions[0].evidence_ids.append('E2')
    assert finish_feedback(plan, selected) == []


def test_duplicated_new_page_ref_gets_parameter_feedback():
    from naiyue_test_agent.application.memory.memory_organization_feedback import finish_feedback
    from naiyue_test_agent.application.memory.memory_wiki_protocol import Finish

    page = dict(ref='N1', topic='working_agreements', title='环境', description='')
    plan = Finish.model_validate(dict(step='finish', decisions=[], page_changes=[page,page]))
    assert 'page_changes' in str(finish_feedback(plan, {}))
