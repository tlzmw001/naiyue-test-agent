"""Native SDK requests remain one call, with strict local independent commits."""

import asyncio
import json
import time

import httpx
import httpx2
import pytest
from langchain_core.messages import AIMessage, HumanMessage

from naiyue_test_agent.model_access import MODEL_LIMITS_METADATA_KEY
from http_observation_helpers import sdk_catalog, sdk_response
from naiyue_test_agent.application.memory.memory_wiki_protocol import parse,WikiExtractionResult

def parse_extraction(response,settings,*,output_mode):
    return parse(response,output_mode,WikiExtractionResult)
from naiyue_test_agent.contracts.memory import MemoryReadError
from test_memory_batches import archive, save, result
from test_memory_flat_contract import flat
from test_memory_job_runner import fixture


def tool_result(value, *, name='WikiExtractionResult', **changes):
    args = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return AIMessage(content='', additional_kwargs={'tool_calls': [dict(id='return-1', type='function',
        function=dict(name=name, arguments=args))]}, response_metadata={'finish_reason': 'tool_calls'}, **changes)


def test_function_result_is_a_return_value_and_preserves_per_item_validation():
    value = result(proposals=[flat(), {'invalid': True}])
    assert parse_extraction(tool_result(value), type('Settings', (), dict(overview_chars=1200, max_proposals=8))(),
        output_mode='function_calling') == value


@pytest.mark.parametrize('mutation', ['wrong_name', 'duplicate', 'multiple', 'truncated', 'refusal', 'invalid_call'])
def test_function_protocol_does_not_repair_or_execute_untrusted_calls(mutation):
    from test_memory_batches import settings
    response = tool_result(result())
    if mutation == 'wrong_name':response = tool_result(result(), name='bash')
    elif mutation == 'duplicate':response = tool_result(json.dumps(result()).replace('"proposals": []', '"proposals": [], "proposals": []'))
    elif mutation == 'multiple':response.tool_calls.append(dict(name='bash', args={}, id='other', type='tool_call'))
    elif mutation == 'truncated':response.response_metadata['finish_reason'] = 'length'
    elif mutation == 'refusal':response.additional_kwargs['refusal'] = 'declined'
    else:response.invalid_tool_calls.append(dict(name='WikiExtractionResult', args='{', id='bad', error='invalid', type='invalid_tool_call'))
    with pytest.raises(MemoryReadError):
        parse_extraction(response, settings(), output_mode='function_calling')


def wire_response(request, kind, mode, value, name='WikiExtractionResult', call_id='return-1'):
    response = sdk_response(request, kind)
    body = response.json()
    text = json.dumps(value, ensure_ascii=False)
    if kind == 'openai':
        message = dict(role='assistant', content=text)
        if mode == 'function_calling':
            message.update(content=None, tool_calls=[dict(id=call_id, type='function',
                function=dict(name=name, arguments=text))])
        body['choices'][0].update(message=message, finish_reason='tool_calls' if mode == 'function_calling' else 'stop')
    elif kind == 'responses':
        body["id"] = f"resp_{call_id}"

        body['output'] = ([dict(type='function_call', id=f'fc_{call_id}', call_id=call_id, name=name,
            arguments=text, status='completed')] if mode == 'function_calling' else
            [dict(type='message', id='msg_return', role='assistant', status='completed',
                content=[dict(type='output_text', text=text, annotations=[])])])
    elif kind == 'anthropic':
        body['content'] = ([dict(type='tool_use', id=call_id, name=name, input=value)]
            if mode == 'function_calling' else [dict(type='text', text=text)])
        body['stop_reason'] = 'tool_use' if mode == 'function_calling' else 'end_turn'
    else:
        body['message']['content'] = text if mode == 'json_schema' else ''
        if mode == 'function_calling':
            body['message']['tool_calls'] = [dict(function=dict(name=name, arguments=value))]
    return (httpx2 if kind == 'anthropic' else httpx).Response(200, json=body)


@pytest.mark.parametrize('kind', ['openai', 'responses', 'anthropic', 'ollama'])
@pytest.mark.parametrize('mode', ['json_schema', 'function_calling'])
def test_real_adapter_worker_keeps_tool_feedback_usage_and_one_request_per_step(archive, tmp_path, kind, mode):
    from naiyue_test_agent.application.memory.memory_job_runner import drive
    from test_memory_background_agents import OVERVIEW, PROPOSAL

    async def scenario():
        archive.memory.prepare_wiki(now=time.time())
        save(archive, [HumanMessage(id='human', content='以后回归使用 .venv',
              additional_kwargs={'naiyue_human_input': True})], occurred_at=time.time()-1)
        sent = []
        replies = [
            ('submit_extraction', dict(overview=OVERVIEW, proposals=[dict(PROPOSAL,evidence_ids=['E99'])])),
            ('submit_extraction', dict(overview=OVERVIEW, proposals=[PROPOSAL])),
            ('memory', dict(action='list_pages')),
            ('submit_changes', dict(changes=[dict(action='ADD',p='P1',page={'new_title':'回归'})])),
        ]

        def serve(request):
            name, value = replies[len(sent)]
            sent.append(json.loads(request.content))
            return wire_response(request, kind, 'function_calling', value, name, f'call-{len(sent)}')

        async with sdk_catalog(kind, serve=serve) as catalog:
            model = catalog.get('A')
            model.metadata = {**(model.metadata or {}), MODEL_LIMITS_METADATA_KEY: {
                'context_window_tokens': 128000, 'max_output_tokens': 16384}}
            model.profile = {**(model.profile or {}), 'memory_output': mode}
            service, job, events = fixture(archive, tmp_path, model, max_output_tokens=2048)
            try:
                await drive(service, job)
                assert (job.result_status, job.failed, job.saved, job.overview_saved) == ('completed', 0, 1, 1)
                assert len(sent) == 4
                starts = [e for e in events if e.event_type == 'model_call_started']
                ends = [e for e in events if e.event_type == 'model_call_finished']
                assert len(starts) == len(ends) == 4
                assert all(a.data.invocation_id==b.data.invocation_id for a,b in zip(starts,ends))
                assert starts[0].data.purpose == 'memory'
                assert [len(body['tools']) for body in sent] == [1,1,2,2]
                assert 'memory_extraction_invalid' in json.dumps(sent[1])
                for body in sent:
                    if kind == 'ollama':
                        assert body['options']['num_predict'] == 2048
                    else:
                        assert body.get('max_completion_tokens', body.get('max_output_tokens', body.get('max_tokens'))) == 2048
            finally:
                service.memory.close()
    asyncio.run(scenario())


def test_schema_budget_fails_before_request_and_does_not_switch_protocol(archive, tmp_path):
    from naiyue_test_agent.application.memory.memory_job_runner import drive
    async def scenario():
        archive.memory.prepare_wiki(now=time.time())
        save(archive, [HumanMessage(id='human', content='使用.venv')])
        calls = []
        async with sdk_catalog(serve=lambda request: calls.append(request)) as catalog:
            model = catalog.get('A')
            model.metadata = {**(model.metadata or {}), MODEL_LIMITS_METADATA_KEY: {
                'context_window_tokens': 128000, 'max_output_tokens': 16384}}
            model.profile = {'memory_output': 'json_schema'}
            service, job, _ = fixture(archive, tmp_path, model, max_input_tokens=512)
            try:
                await drive(service, job)
                assert job.result_status == 'failed' and job.overview_saved == job.saved == 0
                assert not calls
            finally:service.memory.close()
    asyncio.run(scenario())
