import asyncio
import time
from types import SimpleNamespace

from langchain_core.messages import AIMessage, HumanMessage
from naiyue_test_agent.agent_runtime.run_control import RunControl
from naiyue_test_agent.memory_settings import MemorySettings
from naiyue_test_agent.model_access import MODEL_LIMITS_METADATA_KEY
from test_async_application import StreamingToolModel, call


def test_stage_corrects_inside_one_context_and_accepts_last_call():
    from naiyue_test_agent.application.memory.memory_agent_loop import Stage, stage_tool

    async def exercise():
        multi = call('finish', {'value': 1}, 't1')
        multi.tool_calls += call('finish', {'value': 2}, 't2').tool_calls
        model = StreamingToolModel(
            metadata={MODEL_LIMITS_METADATA_KEY: {'context_window_tokens': 8000, 'max_output_tokens': 1000}},
            replies=[AIMessage(content='working'), multi, call('finish', {}, 't3'), call('finish', {'value': 4}, 't4')],
        )
        job = SimpleNamespace(model=model, control=RunControl(), deadline=time.monotonic()+30,
                              model_id='test', task_id='test', batches=1)
        stage = Stage(job, MemorySettings(max_model_calls=4), 'extract', 'Submit a result.')

        async def finish(args, request):
            if 'value' not in args:
                return {'ok': False, 'field': 'value'}
            stage.accept(args['value'])
            return {'ok': True}

        tool = stage_tool('finish', 'Submit the value.', {'value': {'type': 'integer'}}, finish)
        assert await stage.run([HumanMessage(content='Input')], [tool]) == 4
        assert stage.calls == len(model.seen) == 4
        assert [m.tool_call_id for m in model.seen[-1] if m.type == 'tool'] == ['t1','t2','t3']
        assert model.seen[-1][:len(model.seen[-2])] == model.seen[-2]

    asyncio.run(exercise())
