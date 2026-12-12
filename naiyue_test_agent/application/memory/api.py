"""Run-bound memory operations using the application's existing resources."""
import logging

from langchain_core.tools import ToolException
from pydantic import ValidationError

from naiyue_test_agent.agent_runtime.async_utils import run_blocking
from naiyue_test_agent.contracts.run_context import RunScope
from naiyue_test_agent.tools.permissions import require_execution_directory
from naiyue_test_agent.tools.permission_rules import match_rules
from .memory_access import MemoryReadError


logger = logging.getLogger(__name__)


class MemoryAPI:
    def __init__(self, owner, sessions, persistence, agent, access, jobs):
        self._owner, self._sessions, self._persistence = owner, sessions, persistence
        self._agent, self._access, self._jobs = agent, access, jobs

    def available_for(self, project_id):
        return self._access is not None and (project_id is not None or self._access.personal_only)

    async def query(self, *, scope: RunScope, request: dict, tool_call_id: str | None = None,
                    argument_contract: str = 'memory_actions_v2', source_user: dict | None = None) -> dict:
        with self._owner.operation():
            if self._access is None:
                raise ToolException('memory_unavailable: persistent memory is unavailable.')
            if not isinstance(scope, RunScope):
                raise ToolException('memory_scope_mismatch: the calling session or role is unavailable.')
            try:
                session = self._sessions.require(scope.identity.session_id)
            except KeyError as error:
                raise ToolException('memory_scope_mismatch: the calling session or role is unavailable.') from error
            origin_run_id = session.validate_memory_scope(scope)
            identity = scope.identity
            require_execution_directory(identity.execution_root, identity.project_id)
            if argument_contract not in ('memory_actions_v2', 'memory_actions_v3'):
                raise ToolException('memory_argument_contract_invalid')
            try:
                from naiyue_test_agent.tools.memory_wiki_actions import compile_wiki_request, compile_wiki_tool_request
                compile_request = compile_wiki_tool_request if argument_contract == 'memory_actions_v3' else compile_wiki_request
                request=compile_request({'request':request})
            except ValidationError as error:
                raise ToolException('Invalid memory arguments. Use the action-specific schema.') from error
            try:
                if request['action']=='organize':
                    if self._jobs is None:raise MemoryReadError('memory_unavailable')
                    model_id,model=session.resolve_model()
                    return await self._jobs.request(source_session_id=identity.session_id,target_session_id=identity.session_id,
                        workspace_root=identity.execution_path,origin_run_id=origin_run_id,model_id=model_id,model=model,
                        tool_call_id=tool_call_id,wiki_request=request)
                if request['action'] == 'refresh_overview':
                    if self._jobs is None:
                        raise MemoryReadError('memory_unavailable')
                    model_id, model = session.resolve_model()
                    return await self._jobs.request(source_session_id=identity.session_id,
                        target_session_id=request['target_session_id'] or identity.session_id,
                        workspace_root=identity.execution_path, origin_run_id=origin_run_id,
                        model_id=model_id, model=model, tool_call_id=tool_call_id,
                        start_sequence=request['start_sequence'], end_sequence=request['end_sequence'],
                        wiki_request=request)
                if request['action'] in ('record', 'update', 'disable', 'forget'):
                    async with self._persistence.history_lock(identity.session_id):
                        await self._persistence.save_memory_sources(identity.session_id, self._agent)
                        if argument_contract == 'memory_actions_v3':
                            from .memory_sources import resolve_tool_references
                            request = await run_blocking(resolve_tool_references, self._access.storage.memory,
                                identity.session_id, identity.project_id, request, source_user)
                        return await run_blocking(self._access.query_wiki, identity.session_id, identity.project_id, request)
                def allows_read(target_request):
                    subject = {'tool_name': 'memory', 'args': target_request}
                    return match_rules(session._permission_settings.deny, subject, deny=True) is None

                return await run_blocking(self._access.query_wiki, identity.session_id,
                                          identity.project_id, request, allows_read=allows_read)
            except MemoryReadError as error:
                logger.warning('memory_query_failed error_type=%s', type(error).__name__)
                hint=''
                if str(error) in ('memory_source_ref_invalid', 'memory_source_changed', 'memory_source_not_supported'):
                    hint = ' Read the target message again with history and pass its source_ref.'
                elif str(error) == 'memory_tool_source_unpaired':
                    hint = ' Choose a tool result matched to its original call, or use other supporting evidence.'
                elif str(error) == 'memory_conflict':
                    hint = ' Read the latest memory or page version before submitting another change.'
                elif str(error) == 'memory_scope_evidence_required':
                    hint = ' Include a genuine user message supporting the personal scope in source_refs.'
                elif str(error)=='memory_topic_full':
                    page=request.get('destination',{}).get('page_id')
                    hint=f' Read memory page {page} and request organize for that page.' if page else ' Read this memory by ID to find its page, then request organize.'
                field = (f' at source_refs[{error.source_index}]'
                         if argument_contract == 'memory_actions_v3' and error.source_index is not None else '')
                raise ToolException(f'Memory query failed ({error}){field}.{hint}') from error
