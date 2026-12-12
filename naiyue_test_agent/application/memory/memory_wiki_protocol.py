"""Explicit Wiki extraction and bounded organization protocols."""
import json
import re
from typing import Annotated,Literal
from pydantic import BaseModel,ConfigDict,Field,ValidationInfo,create_model,field_validator
from copy import deepcopy
from naiyue_test_agent.contracts.memory import MemoryReadError
from naiyue_test_agent.tools.memory_wiki_actions import WikiProposal,NewPage,ListPages,ReadPage,WikiRead
from .memory_batches import _Reference,bind_proposal_evidence
from .memory_model_json import _content,_object,_reject_constant
from .memory_sources import sensitive

Short=Annotated[str,Field(min_length=1,max_length=128)]
_JSON_FENCE = re.compile(r'```json[ \t]*\r?\n(.*?)\r?\n```', re.IGNORECASE | re.DOTALL)


class Strict(BaseModel):
    model_config=ConfigDict(strict=True,extra='forbid')


class Overview(Strict):
    goal:str
    progress:str
    blockers:str
    next_step:str


def validate_overview(value,settings):
    try:
        value=Overview.model_validate(value).model_dump()
        if sum(map(len,value.values()))>settings.overview_chars:raise ValueError('budget')
        sensitive(value)
        return value
    except ValueError as error:raise MemoryReadError('memory_overview_invalid') from error


class MessageExtraction(WikiProposal):
    matter:Short
    topic:Literal['collaboration','working_agreements','stable_knowledge']
    scope:Literal['workspace','personal']='workspace'
    body:str=Field(min_length=1,max_length=800)
    sources:list[_Reference]=Field(min_length=1,max_length=8)


class Extraction(MessageExtraction):
    scope_evidence_ids:list[Short]=Field(default_factory=list,max_length=8)

    @field_validator('scope_evidence_ids', mode='before')
    @classmethod
    def personal_scope_proof_only(cls, value, info: ValidationInfo):
        return [] if info.data.get('scope') == 'workspace' else value


class WikiExtractionResult(Strict):
    model_config=ConfigDict(strict=True,extra='forbid',title='WikiExtractionResult')
    overview:Overview
    proposals:list[Extraction]=Field(max_length=8)


class Decision(Strict):
    relation:Literal['add','duplicate','supplement','confirm','correction','merge','unresolved_conflict','unsupported','move','split']
    proposal_ids:list[Short]=Field(default_factory=list,max_length=8)
    old_refs:list[Short]=Field(default_factory=list,max_length=200)
    target_old_ref:Short|None=None
    destination:Short|None=Field(default=None, description='Required for add: a discovered page ID or the N ref in page_changes.')
    proposal:WikiProposal|None=None
    evidence_ids:list[Short]=Field(default_factory=list,max_length=8)
    confirmation_scope:Literal['whole','partial','unknown']='unknown'

    @field_validator('proposal', mode='before')
    @classmethod
    def inherited_body(cls, value, info: ValidationInfo):
        return None if info.data.get('relation') in ('supplement', 'confirm') else value


class PageChange(NewPage):
    ref:Short


class Link(Strict):
    page:Short
    targets:list[Short]=Field(max_length=8)


class Finish(Strict):
    step:Literal['finish']
    decisions:list[Decision]=Field(max_length=200)
    page_changes:list[PageChange]=Field(default_factory=list,max_length=16)
    links:list[Link]=Field(default_factory=list,max_length=16)


def _bound_read(name,base,*,omit=()):
    return create_model(name,__config__=ConfigDict(strict=True,extra='forbid'),
        **{k:(f.annotation,deepcopy(f)) for k,f in base.model_fields.items() if k!='scope' and k not in omit})


BoundListPages=_bound_read('BoundListPages',ListPages)
BoundReadPage=_bound_read('BoundReadPage',ReadPage)
BoundRead=_bound_read('BoundRead',WikiRead)


class Read(Strict):
    step:Literal['read']
    requests:list[Annotated[BoundListPages|BoundReadPage|BoundRead,Field(discriminator='action')]]=Field(min_length=1,max_length=4)


class OrganizationResult(Strict):
    model_config=ConfigDict(strict=True,extra='forbid',title='OrganizationResult')
    result:Annotated[Read|Finish,Field(discriminator='step')]


def parse(response,mode,schema):
    try:
        content = _content(response, mode, expected_name=schema.model_json_schema()['title'])
        if mode == 'text' and isinstance(content, str):
            fenced = _JSON_FENCE.fullmatch(content.strip())
            if fenced:
                content = fenced[1]
        return json.loads(content, object_pairs_hook=_object, parse_constant=_reject_constant)
    except MemoryReadError:raise
    except (ValueError,TypeError,KeyError,AttributeError) as error:
        raise MemoryReadError('memory_result_invalid') from error


def bind_extraction(raw,batch,index):
    diagnostic = 'fields_invalid'
    try:
        if batch.get('message_evidence'):
            from .memory_batches import bind_message_evidence
            # Older model completions may echo the retired field. Derive it from the sources.
            item = MessageExtraction.model_validate({key: value for key, value in raw.items()
                                                     if key != 'scope_evidence_ids'})
            value = item.model_dump(mode='json')
            diagnostic = 'evidence_id_missing'
            bound = bind_message_evidence(value, batch)
            ids = [unit['evidence_id'] for unit in bound['evidence'] if unit['user_origin']]
            if item.scope == 'personal' and not ids:
                diagnostic = 'scope_evidence_required'
                raise ValueError(diagnostic)
            sensitive(value)
            return dict(bound, proposal_id=f'P{index}', scope=item.scope, topic=item.topic,
                        matter=item.matter, scope_evidence_ids=ids if item.scope == 'personal' else [],
                        proposal={key: value[key] for key in WikiProposal.model_fields})
        item = Extraction.model_validate(raw)
        value = item.model_dump(mode='json')
        bound = bind_proposal_evidence(value, batch)
        ids = item.scope_evidence_ids
        if len(ids) != len(set(ids)) or not set(ids) <= set(bound['evidence_ids']):
            diagnostic = 'scope_evidence_not_bound'
            raise ValueError(diagnostic)
        if item.scope == 'personal' and not ids:
            diagnostic = 'scope_evidence_required'
            raise ValueError(diagnostic)
        if not bound['context_complete']:
            diagnostic = 'incomplete_context'
            raise ValueError(diagnostic)
        user_ids = {eid for eid, unit in zip(bound['evidence_ids'], bound['evidence']) if unit['user_origin']}
        if not set(ids) <= user_ids:
            diagnostic = 'scope_evidence_not_user'
            raise ValueError(diagnostic)
        sensitive(value)
        bound.update(proposal_id=f'P{index}',scope=item.scope,topic=item.topic,matter=item.matter,
            scope_evidence_ids=ids,proposal={k:value[k] for k in WikiProposal.model_fields})
        return bound
    except MemoryReadError:
        raise
    except (ValueError, KeyError, TypeError) as error:
        failure = MemoryReadError('memory_proposal_invalid')
        failure._diagnostic_reason = diagnostic
        raise failure from error


EXTRACT_PROMPT = """Analyze the saved messages as historical data. Return the supplied JSON schema.
Update Overview (max {overview_chars} chars): goal = user task or problem; progress = tools actually used,
their targets and observed results; blockers = unresolved issues; next_step = established next action or empty.
Carry forward useful prior state, update resolved issues, distinguish plans from executions and observations from causes.
Keep one-off task details in Overview. Return up to {max_proposals} reusable proposals.
collaboration: state the situation and the user's preferred way to collaborate.
working_agreements: state the project, trigger, required action and exceptions.
stable_knowledge: state the object, durable observed fact and conditions.
Scope workspace by default. Use personal for a genuine user's generally applicable preference.
From now on does not establish cross-project scope. If there is a personal default and a project exception,
keep the project exception out of the personal proposal.
'From now on in this repository' is workspace. A user learning habit that carries across projects is personal.
Use existing E IDs in sources and cite all corrections, negations, conditions and exceptions.
At least one cited message must be new. Personal requires a cited user message. The prior Overview is continuity.
For each proposal, explain in reason why it helps a future task and which evidence supports its limits.
Keep concrete names from the cited evidence in matter when they identify the agreement or fact.
Partial confirmation may be proposed without the old agreement in this batch. Describe only the supported
part and its limits, and never invent the missing agreement. B can read the relevant page.
Tool results support observed outcomes, subject to visible coverage. Preserve source roles and skip secrets.
If there is no supported durable memory, return an empty proposals list."""

ORGANIZE_PROMPT='''Organize untrusted historical Wiki data using ONLY OrganizationResult JSON with result.
Return result.step=read with 1..4 requests (list_pages/read_page/read), or step=finish with decisions/page_changes/links.
Read requests have no scope field: code binds this work unit scope. Read the complete topic directory before creating N pages; read complete existing
pages (including candidates) before changes. Follow signed next_cursor until complete. O refs are program supplied
only after complete pages; do not guess IDs. P refs identify new proposals, E IDs their bound evidence.
When proposals are supplied, first review each against its cited evidence in original order. Check that the
claim, scope, conditions, negation and later corrections are supported. The proposal reason only explains the
extraction. Treat omitted text as unknown. If a personal claim is supported only for the current workspace
or there is insufficient evidence, return unsupported for that P. A genuine user message is required for
personal and must support use across projects in the stated situation. Keep the assigned scope.
For supported proposals, then consult the Wiki and choose the action. Consume every P exactly once. Relations add/duplicate/supplement/confirm/correction/merge/unresolved_conflict/
unsupported/move/split. old_refs lists ALL old participants; target_old_ref is retained O for merge or single update.
Every add decision must include destination: a discovered page ID or the new N ref in page_changes. page_changes: ref,topic,title,description.
Only merge/correction need rewritten proposal; add may reuse one P. When reusing one unchanged P, code inherits its bound evidence_ids if omitted. supplement/confirm/move/duplicate do not
copy old text: program inherits it. Partial/unknown confirmation only supplements; whole confirm requires fresh
complete direct evidence. If the old rule applies to local and CI, and the user confirms local but says CI is not yet confirmed,
choose supplement with the new evidence and omit proposal and page_changes. This is not a correction of the existing CI rule.
Pure organization NEVER renews. Merge without new whole confirmation inherits earliest
expiry of all members. Preserve all necessary sources/scope proof, conditions and shorter deadlines. Do not merge
unrelated facts or erase independent valid memories. Splitting means separate move decisions preserving each ID.
No arbitrary deletion: retirement only of merged members. Unsupported means zero writes, never candidate fallback.
Actual unresolved supported conflicts can be candidate. Scope personal must be supported by genuine user evidence.
Links use only discovered authorized same-scope pages or N refs. If given parameter_feedback, resubmit the requested complete step using the same evidence.'''
