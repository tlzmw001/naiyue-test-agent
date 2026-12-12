import asyncio
from types import SimpleNamespace

import pytest

from naiyue_test_agent.application.memory.memory_extraction_agent import Extraction
from naiyue_test_agent.application.memory.memory_review_changes import parse_change
from naiyue_test_agent.contracts.memory import MemoryReadError
from naiyue_test_agent.memory_settings import MemorySettings
from naiyue_test_agent.model_access import MODEL_LIMITS_METADATA_KEY


@pytest.mark.parametrize('action,fields', [
    ('ADD', {'page': {'new_title': 'Reports'}}),
    ('UPDATE', {'old': 'O1', 'body': 'New body'}),
    ('DELETE', {'old': 'O1'}),
])
def test_neutral_write_evidence_matches_omission(action, fields):
    args = dict(action=action, p='P1', **fields)
    assert parse_change(dict(args, evidence_ids=None)) == parse_change(args)
    with pytest.raises(MemoryReadError):
        parse_change(dict(args, evidence_ids=[]))


def test_extraction_feedback_names_limits_and_evidence_error():
    job = SimpleNamespace(model=SimpleNamespace(metadata={MODEL_LIMITS_METADATA_KEY: {
        'context_window_tokens': 32000, 'max_output_tokens': 4096}}))
    stage = Extraction(job, MemorySettings(overview_chars=70))
    stage.batch = {'evidence_map': {'E1': {}}}
    common = dict(topic='stable_knowledge', title='Config', body='Python 3.12',
                  reason='Future use', basis='tool_observation', evidence_ids=['E1'])
    result = asyncio.run(stage.submit(dict(
        overview=dict(goal='x' * 100, blockers='', progress='', next_step=''),
        proposals=[dict(common, reason='x' * 301), dict(common, evidence_ids=['E99'])]), None))
    assert result['fields'] == ['overview', 'proposals[0].reason', 'proposals[1].evidence_ids']
    assert [(i['code'], i['field']) for i in result['issues']] == [
        ('overview_too_long', 'overview'),
        ('string_too_long', 'proposals[0].reason'),
        ('unknown_evidence', 'proposals[1].evidence_ids'),
    ]
    assert '70' in result['issues'][0]['hint']
    assert '300' in result['issues'][1]['hint']


def extraction_for(replies=()):
    import time
    from naiyue_test_agent.agent_runtime.run_control import RunControl
    from test_async_application import StreamingToolModel

    model = StreamingToolModel(metadata={MODEL_LIMITS_METADATA_KEY: {
        'context_window_tokens': 8192, 'max_output_tokens': 4096}}, replies=list(replies))
    job = SimpleNamespace(model=model, control=RunControl(), deadline=time.monotonic() + 30,
                          model_id='test', task_id='test', batches=1)
    return Extraction(job, MemorySettings())


def test_extraction_reports_independent_errors_on_same_proposal():
    stage = extraction_for()
    stage.batch = {'evidence_map': {}}
    result = asyncio.run(stage.submit(dict(overview=dict(goal='', progress='', blockers='', next_step=''),
        proposals=[dict(topic='invalid', title='Config', body='Python 3.12', reason='x' * 301,
                        basis='tool_observation', evidence_ids=['E99'])]), None))
    assert {i['code'] for i in result['issues']} == {'literal_error', 'string_too_long', 'unknown_evidence'}


def test_repeated_feedback_leaves_room_for_extraction_retry():
    from langchain_core.messages import HumanMessage
    from test_async_application import call

    overview = dict(goal='goal', progress='checking', blockers='', next_step='')
    proposal = dict(topic='working_agreements', title='configuration', body='Follow rules',
                    reason='changes', basis='user_declaration', evidence_ids=['E1'],
                    intent='record', matter='agreement', target='CI', scope_evidence_ids=[])
    stage = extraction_for([
        call('submit_extraction', dict(overview=overview, proposals=[proposal] * 8), 't1'),
        call('submit_extraction', dict(overview=overview, proposals=[]), 't2'),
    ])
    result = asyncio.run(stage.extract({'evidence_map': {'E1': {'user_origin': True}}},
                                       [HumanMessage(content='这是一条较长的命令执行记录。' * 80)], None))
    assert result == (overview, {}, False)
    assert stage.calls == 2


def test_extraction_reports_truncation_within_feedback_byte_limit():
    from naiyue_test_agent.application.memory.memory_agent_loop import encode
    from naiyue_test_agent.application.memory.memory_extraction_agent import MAX_FEEDBACK_BYTES

    stage = extraction_for()
    stage.batch = {'evidence_map': {}}
    result = asyncio.run(stage.submit(dict(overview={}, proposals=[{
        'topic': 'wrong', 'scope': 'wrong', 'intent': 'unused', 'reason': 'x' * 301,
        'basis': 'wrong', 'evidence_ids': ['E99'],
    }] * 8), None))
    assert result['truncated'] is True
    assert result['issues'] and result['fields']
    assert 'overview.goal' in result['fields']
    assert len(encode(result).encode('utf-8')) <= MAX_FEEDBACK_BYTES


@pytest.mark.parametrize('scenario,expected', [('cancel', (0, 0)), ('rollback', (1, 1))])
def test_review_diagnostics_follow_confirmed_transactions(monkeypatch, scenario, expected):
    import threading
    from collections import Counter
    from naiyue_test_agent.application.memory import memory_review_changes, memory_review_agent
    from test_async_application import call

    async def exercise():
        entered, release = asyncio.Event(), threading.Event()
        loop = asyncio.get_running_loop()
        committed = []

        def transaction(review, changes, *, write):
            if not write:
                return set()
            proposal = changes[0].p
            if scenario == 'cancel':
                loop.call_soon_threadsafe(entered.set)
                assert release.wait(5)
            elif proposal == 'P2':
                raise MemoryReadError('memory_conflict')
            committed.append(proposal)
            return 1

        monkeypatch.setattr(memory_review_changes, 'transaction', transaction)
        selected = ['P1'] if scenario == 'cancel' else ['P1', 'P2']
        changes = [dict(action='ADD', p=p, page={'new_title': p}) for p in selected]
        stage = extraction_for([call('submit_changes', dict(changes=changes), 't1')])
        job = stage.job
        job.saved, job.failed, job.skipped, job.diagnostics = 0, 0, [], Counter()
        proposals = {p: dict(scope='workspace', topic='working_agreements', title=p, body=p,
                            reason='test', evidence=[], basis='user_declaration',
                            evidence_ids=['E1'], valid_until=None)
                     for p in (selected if scenario == 'cancel' else [*selected, 'P3'])}
        task = asyncio.create_task(memory_review_agent.review_groups(
            SimpleNamespace(settings=stage.settings), job, proposals, None))
        if scenario == 'cancel':
            try:
                await asyncio.wait_for(entered.wait(), 5)
                task.cancel()
            finally:
                release.set()
            with pytest.raises(asyncio.CancelledError):
                await task
        else:
            await task
        assert committed == ['P1']
        assert job.saved == job.diagnostics['ADD'] == 1
        assert (job.diagnostics['omitted_proposals'], job.diagnostics['unreviewed']) == expected

    asyncio.run(exercise())
