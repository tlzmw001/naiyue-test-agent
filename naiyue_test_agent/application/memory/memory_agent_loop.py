"""Task-local LangChain loop for background extraction and review."""
import json
import time
from uuid import uuid4

from langchain.agents import create_agent
from langchain.agents.middleware import AgentMiddleware, hook_config
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import StructuredTool
from langchain_core.utils.function_calling import convert_to_openai_tool
from naiyue_test_agent.agent_runtime.async_utils import await_settled
from naiyue_test_agent.agent_runtime.context_calibration import KEY, complete_sample, measure_request
from naiyue_test_agent.agent_runtime.run_control import UserStop, native_async_model
from naiyue_test_agent.agent_runtime.stream_events import MEMORY_TAG
from naiyue_test_agent.contracts.memory import MemoryReadError
from naiyue_test_agent.model_access import MODEL_ID_METADATA_KEY, MODEL_LIMITS_METADATA_KEY, bind_model_output_limit
from naiyue_test_agent.model_access.stop_reason import normalize_stop_reason
from .memory_sources import sensitive


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'), allow_nan=False)


def limits(model, settings):
    limits = (model.metadata or {}).get(MODEL_LIMITS_METADATA_KEY, {})
    if not isinstance(limits, dict):
        raise MemoryReadError('memory_model_budget_invalid')
    window, output = (limits.get(k) for k in ('context_window_tokens', 'max_output_tokens'))
    if any(type(n) is not int or n <= 0 for n in (window, output)):
        raise MemoryReadError('memory_model_budget_invalid')
    explicit = settings.model_fields_set
    if 'max_output_tokens' in explicit:
        output = min(output, settings.max_output_tokens)
    cap = window - output
    if 'max_input_tokens' in explicit:
        cap = min(cap, settings.max_input_tokens)
    if cap <= 0:
        raise MemoryReadError('memory_model_budget_invalid')
    return cap, output


def stage_tool(name, description, properties, execute, *, required=()):
    schema = {'type': 'object', 'properties': properties, 'required': list(required),
              'additionalProperties': False}
    # The middleware passes the uncoerced argument object to the domain validator.
    async def invoke(**kwargs):
        raise RuntimeError('memory_stage_tool_requires_middleware')

    return StructuredTool(name=name, description=description, args_schema=schema, coroutine=invoke), execute


class Stage(AgentMiddleware):
    def __init__(self, job, settings, name, prompt):
        self.job, self.settings, self.stage_name = job, settings, name
        self.prompt = SystemMessage(content=prompt)
        self.cap, self.output = limits(job.model, settings)
        self.calls = 0
        self.corrections = 0
        self.accepted = False
        self.result = None
        self.latest_estimate = None

    def check(self):
        if self.job.control.requested:
            raise UserStop()
        if time.monotonic() >= self.job.deadline:
            raise TimeoutError()

    def accept(self, result):
        self.result = result
        self.accepted = True

    def measure(self, messages, tools=None):
        tool_specs = self.tool_specs if tools is None else tools
        measurement = measure_request(self.job.model, self.prompt, messages, tool_specs)
        visible = []
        for message in [self.prompt, *messages]:
            calls = getattr(message, 'tool_calls', [])
            content = message.content
            if calls and isinstance(content, list):
                content = [b for b in content if not isinstance(b, dict) or
                           b.get('type') not in ('tool_use', 'function_call', 'tool_call')]
            visible.append([message.type, content, calls, getattr(message, 'tool_call_id', None)])
        byte_estimate = (len(encode([visible, tool_specs]).encode()) + 2) // 3
        return max(measurement.budget.calibrated_input_tokens or 0, byte_estimate), measurement

    def configure(self, tools):
        self.tool_specs = [convert_to_openai_tool(tool) for tool, _ in tools]

    async def run(self, messages, tools):
        self.configure(tools)
        self.executors = {tool.name: execute for tool, execute in tools}
        graph = create_agent(self.job.model, tools=[tool for tool, _ in tools],
                             system_prompt=self.prompt, middleware=[self])
        await graph.ainvoke({'messages': messages}, config={
            'recursion_limit': 8 * self.settings.max_model_calls + 8,
            'tags': [MEMORY_TAG],
            'metadata': {MODEL_ID_METADATA_KEY: self.job.model_id, 'memory_task_id': self.job.task_id,
                         'memory_batch': self.job.batches, 'memory_stage': self.stage_name},
        })
        if not self.accepted:
            raise MemoryReadError('memory_stage_submission_missing')
        return self.result

    @hook_config(can_jump_to=['end'])
    async def abefore_model(self, state, runtime):
        if self.accepted:
            return {'jump_to': 'end'}
        self.check()
        if self.calls >= self.settings.max_model_calls:
            raise MemoryReadError('memory_model_call_limit')
        return None

    async def awrap_model_call(self, request, handler):
        self.check()
        tools = [convert_to_openai_tool(tool) for tool in request.tools]
        estimate, measurement = self.measure(request.messages, tools)
        self.latest_estimate = estimate
        if estimate > self.cap:
            raise MemoryReadError('memory_organization_budget' if self.stage_name == 'organize' else 'memory_batch_budget')
        capped = bind_model_output_limit(request.model, self.output)
        bound = request.override(model=capped.bound, model_settings={**request.model_settings, **capped.kwargs})
        self.calls += 1
        if native_async_model(request.model):
            response = await self.job.control.await_model(lambda: handler(bound))
        else:
            # ainvoke on a synchronous adapter runs its I/O in a thread.
            response = await await_settled(handler(bound))
        self.check()
        for message in response.result:
            sample = complete_sample(measurement, message, sample_id=uuid4().hex)
            if sample is not None:
                message.response_metadata[KEY] = sample
        return response

    @hook_config(can_jump_to=['model'])
    async def aafter_model(self, state, runtime):
        self.check()
        message = state['messages'][-1]
        if not isinstance(message, AIMessage):
            raise MemoryReadError('memory_model_protocol_invalid')
        reason = normalize_stop_reason(message)
        refusal = message.additional_kwargs.get('refusal') or (
            isinstance(message.content, list) and any(
                isinstance(block, dict) and block.get('type') == 'refusal' for block in message.content))
        if refusal or reason in ('length', 'error'):
            raise MemoryReadError('memory_model_output_truncated' if reason == 'length' else 'memory_model_protocol_invalid')
        calls = [*message.tool_calls, *message.invalid_tool_calls]
        sensitive([message.content, calls])
        ids = [call.get('id') for call in calls]
        if any(not i for i in ids) or len(ids) != len(set(ids)):
            raise MemoryReadError('memory_model_protocol_invalid')
        if len(calls) == 1 and not message.invalid_tool_calls:
            return None
        if not calls:
            if reason == 'tool_use':
                raise MemoryReadError('memory_model_protocol_invalid')
            self.corrections += 1
            return {'messages': [HumanMessage(content='Call the stage tool to complete the task.')], 'jump_to': 'model'}
        self.corrections += 1
        code = 'memory_one_tool_per_turn' if len(calls) > 1 else 'memory_tool_arguments_invalid'
        return {'messages': [ToolMessage(content=encode({'ok': False, 'code': code,
                   'hint': 'Send one tool call with a valid argument object.'}), tool_call_id=i)
                   for i in ids], 'jump_to': 'model'}

    async def awrap_tool_call(self, request, handler):
        self.check()
        call = request.tool_call
        execute = self.executors.get(call['name'])
        if execute is None:
            result = {'ok': False, 'code': 'memory_tool_unknown', 'hint': 'Use the available stage tools.'}
        else:
            result = await execute(call['args'], request)
        self.corrections += int(result.get('ok') is False and not self.accepted)
        return ToolMessage(content=encode(result), tool_call_id=call['id'], name=call['name'],
                           status='error' if result.get('ok') is False else 'success')
