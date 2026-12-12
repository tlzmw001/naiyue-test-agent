"""Validate and commit independent components of one reviewed change plan."""
import logging
import time
from uuid import uuid4

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from naiyue_test_agent.agent_runtime.async_utils import run_blocking
from naiyue_test_agent.contracts.memory import CONDITIONS, MemoryReadError, safe_memory_reason
from naiyue_test_agent.diagnostics import safe_log
from . import memory_sources as evidence
from .memory_agent_loop import stage_tool
from .memory_review_agent import verify_snapshot


logger = logging.getLogger(__name__)


class Strict(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid')


class NewPage(Strict):
    new_title: str = Field(min_length=1, max_length=160)


class Change(Strict):
    p: str
    evidence_ids: list[str] | None = Field(default=None, min_length=1, max_length=8)


class Add(Change):
    action: Literal['ADD']
    page: str | NewPage


class Update(Change):
    action: Literal['UPDATE']
    old: str
    body: str = Field(min_length=1, max_length=3200)
    title: str | None = Field(default=None, min_length=1, max_length=160)


class Delete(Change):
    action: Literal['DELETE']
    old: str


class Plan(Strict):
    changes: list[Add | Update | Delete] = Field(max_length=200)


MODELS = {'ADD': Add, 'UPDATE': Update, 'DELETE': Delete}
RECOVERABLE = {
    'memory_review_action_invalid': 'Use one of ADD, UPDATE and DELETE with the fields shown in the schema.',
    'memory_evidence_id_invalid': 'Use a nonempty subset of the proposal evidence identifiers.',
    'memory_not_discovered': 'Use the O returned by reading the target page.',
    'memory_read_incomplete': 'Read the destination page or finish listing the directory before creating a page.',
    'memory_page_name_exists': 'Read the existing page and use its page_id, or choose a distinct title.',
    'memory_proposal_invalid': 'Use a P identifier from this review group.',
    'memory_duplicate_target': 'Use each old item as a write target only once.',
    'memory_duplicate': 'Remove the duplicate action or update the existing entry.',
    'memory_topic_full': 'Choose a destination with capacity or create an appropriate sibling page.',
    'memory_new_evidence_required': 'Select a proposal with a newer direct source or omit the change.',
    'memory_direct_source_required': 'Choose direct evidence supporting this action, or omit it.',
    'memory_scope_evidence_required': 'Keep authentic user evidence for personal memory or omit the change.',
    'memory_source_limit': 'Reduce the number of new sources or omit the change.',
    'memory_evidence_expired': 'Do not write an expired proposal.',
}


def fail(code):
    raise MemoryReadError(code)


def dependency_keys(raw, ledger):
    if not isinstance(raw, dict) or not isinstance(raw.get('p'), str):
        return None
    keys = {('p', raw['p'])}
    old, page = raw.get('old'), raw.get('page')
    action = raw.get('action')
    if action in ('UPDATE', 'DELETE') and not isinstance(old, str):
        return None
    if action == 'ADD' and page is None:
        return None
    if not isinstance(action, str) or action not in MODELS:
        return None
    if isinstance(old, str):
        keys.add(('old', old))
        if old in ledger.old:
            keys.add(('page', ledger.old[old]['page_id']))
    if isinstance(page, str):
        keys.add(('page', page))
    elif isinstance(page, dict) and isinstance(page.get('new_title'), str):
        keys.add(('new', page['new_title']))
    elif page is not None:
        return None
    return keys


def components(raw, ledger):
    pending = [(i, dependency_keys(action, ledger)) for i, action in enumerate(raw)]
    if any(keys is None for _, keys in pending):
        return [list(range(len(raw)))]
    groups = []
    while pending:
        first, keys = pending.pop(0)
        group = [first]
        while True:
            linked = [(i, other) for i, other in pending if keys & other]
            if not linked:
                break
            for item in linked:
                pending.remove(item)
                group.append(item[0])
                keys |= item[1]
        groups.append(sorted(group))
    return groups


def parse_change(raw):
    if not isinstance(raw, dict) or not isinstance(raw.get('action'), str) or raw['action'] not in MODELS:
        fail('memory_review_action_invalid')
    try:
        change = MODELS[raw['action']].model_validate(raw)
    except ValidationError as invalid:
        error = MemoryReadError('memory_review_action_invalid')
        field = invalid.errors(include_input=False, include_context=False)[0]['loc'][0]
        error.field = field if field in MODELS[raw['action']].model_fields else None
        raise error from None
    return change


def resolve_sources(writer, archive, namespace, caller, ledger, change, proposal, now, old):
    ids = proposal['evidence_ids']
    selected = change.evidence_ids if change.evidence_ids is not None else ids
    if len(set(selected)) != len(selected) or not set(selected) <= set(ids):
        fail('memory_evidence_id_invalid')
    pairs = [(ref, unit) for identifier, ref, unit in zip(ids, proposal['sources'], proposal['evidence'])
             if identifier in selected]
    indexes = [i for i, (_, unit) in enumerate(pairs) if unit['user_origin'] and ledger.scope == 'personal']
    if ledger.scope == 'personal' and not indexes:
        fail('memory_scope_evidence_required')
    sources = evidence.resolve_wiki(archive, namespace, caller, [ref for ref, _ in pairs], indexes, now)
    if any(writer.suppressed(evidence.identity(s)) for s in sources):
        fail('memory_source_suppressed')
    user_basis = isinstance(change, Delete) or proposal['basis'] == 'user_declaration'
    direct = [s for s in sources if s['user_origin' if user_basis else 'tool_success']]
    if not direct or (proposal['deadline_at'] is not None and not any(s['user_origin'] for s in sources)):
        fail('memory_direct_source_required')
    at = max(s['occurred_at'] for s in direct)
    if old and at <= old['evidence_at']:
        fail('memory_new_evidence_required')
    previous = writer.sources(old['memory_id'], old['version']) if old else []
    if isinstance(change, Delete):
        sources = [s for s in direct if s['occurred_at'] > old['evidence_at']]
        previous = [s for s in previous if s['supports_scope']]
    sources = evidence.merge_sources([*previous, *sources])
    if len(sources) > 8:
        fail('memory_source_limit')
    return sources, at


def compile_rows(review, writer, archive, namespace, changes, now):
    ledger, job = review.ledger, review.job
    pages, new_pages, memories = {}, {}, {}

    def page_info(pid):
        page = ledger.require_page(pid)
        pages[pid] = dict(page, expected_version=page['version'])
        return pages[pid]

    for change in changes:
        proposal = review.proposals.get(change.p)
        if proposal is None:
            fail('memory_proposal_invalid')
        old = None
        if isinstance(change, Add):
            if isinstance(change.page, NewPage):
                title = change.page.new_title
                if not title.strip() or len(title.encode()) > 480:
                    fail('memory_review_action_invalid')
                if ledger.topic not in ledger.directories:
                    fail('memory_read_incomplete')
                if title in review.directory_titles.values():
                    fail('memory_page_name_exists')
                if title not in new_pages:
                    new_pages[title] = writer.new_page(ledger.topic, title, '')
                page = new_pages[title]
                pages[page['page_id']] = page
                destination = {'new_page': dict(topic=ledger.topic, title=title, description='')}
            else:
                page = page_info(change.page)
                destination = dict(page_id=page['page_id'], expected_page_version=page['expected_version'])
            permission = dict(action='record', scope=ledger.scope, topic=ledger.topic,
                              page_id=destination.get('page_id'), destination=destination, proposal=proposal)
        else:
            snapshot = ledger.old.get(change.old)
            if snapshot is None:
                fail('memory_not_discovered')
            page = page_info(snapshot['page_id'])
            old = writer.current(snapshot['memory_id'], ledger.scope, writer.workspace_id)
            if (old is None or old['version'] != snapshot['version'] or
                    old['status'] != 'active' or old['expires_at'] <= now):
                fail('memory_conflict')
            permission = dict(action='disable' if isinstance(change, Delete) else 'update', scope=ledger.scope,
                              memory_id=old['memory_id'], expected_version=old['version'], page_id=old['page_id'])
            if isinstance(change, Delete):
                permission['reason'] = proposal['reason']
            else:
                permission['change'] = dict(mode='replace', proposal=dict(
                    title=change.title or old['title'], body=change.body))
        if not review.service.allowed(permission):
            fail('memory_permission_denied')
        sources, at = resolve_sources(writer, archive, namespace, job.target_session_id,
                                      ledger, change, proposal, now, old)
        cutoff = proposal['deadline_at']
        row = dict(reason=proposal['reason'], updated_at=now, evidence_at=at)
        if isinstance(change, Add):
            ttl = review.settings.default_ttl_days
            expiry = at+ttl*86400
            row.update(memory_id=uuid4().hex, version=1, scope=ledger.scope, workspace_id=writer.workspace_id,
                       page_id=page['page_id'], status='active', title=proposal['title'], body=proposal['body'],
                       aliases_json='[]', tags_json='[]', gaps_json='[]', basis=proposal['basis'],
                       created_at=now, last_confirmed_at=at, ttl_days=ttl, expires_at=min(expiry, cutoff) if cutoff is not None else expiry,
                       deadline_at=cutoff, **dict.fromkeys(CONDITIONS))
        else:
            row = dict(old, **row, version=old['version']+1)
            if isinstance(change, Delete):
                row['status'] = 'inactive'
            else:
                title = change.title if change.title is not None else old['title']
                if not title.strip() or not change.body.strip() or len(title.encode()) > 480 or len(change.body.encode()) > 3200:
                    fail('memory_review_action_invalid')
                if old['deadline_at'] is not None:
                    cutoff = min(cutoff, old['deadline_at']) if cutoff is not None else old['deadline_at']
                row.update(title=title, body=change.body, basis=proposal['basis'], deadline_at=cutoff)
                if cutoff is not None:
                    row['expires_at'] = min(row['expires_at'], cutoff)
        if row['expires_at'] <= now:
            fail('memory_evidence_expired')
        if row['memory_id'] in memories:
            fail('memory_duplicate_target')
        memories[row['memory_id']] = dict(row=row, sources=sources, expected_version=old['version'] if old else None)
    writer.validate_review_rows(ledger.topic, pages, memories)
    return list(pages.values()), list(memories.values())


def transaction(review, changes, *, write):
    service, job, ledger = review.service, review.job, review.ledger
    access = service.memory
    with access._lock:
        review.check()
        now = time.time()
        namespace = access._binding(job.target_session_id, job.project_id, ledger.scope, 'update')
        repo = access._stores(ledger.scope)[0][1]
        with repo.wiki_edit_with_sources(access.storage.memory, ledger.scope,
                namespace if ledger.scope == 'workspace' else None, now=now,
                capacity=review.settings.wiki_topic_max_memories) as (writer, archive):
            verify_snapshot(ledger, writer.snapshot(), now)
            pages, rows = compile_rows(review, writer, archive, namespace, changes, now)
            if write:
                writer.apply(pages=pages, memories=rows)
                return len(rows)
            return {tuple(item['row'][key] for key in ('body', *CONDITIONS))
                    for item in rows if item['row']['status'] == 'active'}


async def submit(review, args, request):
    from .memory_job_runner import _commit, _failure

    raw = args.get('changes')
    if set(args) != {'changes'} or not isinstance(raw, list) or len(raw) > 200:
        return {'ok': False, 'code': 'memory_review_action_invalid', 'field': 'changes',
                'hint': 'Send a complete changes array, or an empty array for no writes.'}
    issues, plans = [], []
    signatures = {}
    conflicting = set()
    for indexes in components(raw, review.ledger):
        try:
            changes = []
            for position in indexes:
                changes.append(parse_change(raw[position]))
            projected = await run_blocking(transaction, review, changes, write=False)
        except MemoryReadError as error:
            code = safe_memory_reason(error)
            if code not in RECOVERABLE:
                raise
            field = getattr(error, 'field', None)
            details = {'field': f'changes[{position}].{field}'} if field is not None else {}
            issues.append(dict(indexes=indexes, code=code, hint=RECOVERABLE[code], **details))
        else:
            duplicate_groups = {group for signature in projected for group in signatures.get(signature, [])}
            group = tuple(indexes)
            if duplicate_groups:
                conflicting.update(duplicate_groups | {group})
                involved = sorted(set(indexes).union(*duplicate_groups))
                issues.append(dict(indexes=involved, code='memory_duplicate',
                                   hint='Keep one of the duplicate actions and resubmit the complete plan.'))
            for signature in projected:
                signatures.setdefault(signature, []).append(group)
            plans.append((group, changes))
    plans = [(indexes, changes) for indexes, changes in plans if indexes not in conflicting]
    if issues and (review.calls < review.settings.max_model_calls or not plans):
        if review.calls >= review.settings.max_model_calls:
            safe_log(logger.warning,
                     'memory_review_plan_rejected task_id=%s batch=%s scope=%s topic=%s proposals=%s issues=%s',
                     review.job.task_id, review.job.batches, review.ledger.scope, review.ledger.topic,
                     ','.join(review.proposals), issues)
        return {'ok': False, 'code': 'memory_review_plan_invalid', 'issues': issues}
    referenced = {item['p'] for item in raw
                  if isinstance(item, dict) and isinstance(item.get('p'), str)}
    if all(isinstance(item, dict) and isinstance(item.get('p'), str)
           and item['p'] in review.proposals for item in raw):
        review.omitted = len(review.proposals.keys() - referenced)
    outcomes = []
    for indexes, changes in plans:
        review.check()
        def record_commit(count):
            actions = [change.action for change in changes]
            review.job.diagnostics.update(actions)
            review.committed += count
            review.actions.update(actions)
            review.resolved.update(change.p for change in changes)

        try:
            count = await _commit(review.job, 'saved', transaction, review, changes, write=True,
                                  on_commit=record_commit)
        except Exception as error:
            review.check()
            code = safe_memory_reason(error) if isinstance(error, MemoryReadError) else None
            try_more = code in RECOVERABLE
            status = ('unknown' if code in (None, 'memory_wiki_group_rollback_failed') else 'rolled_back')
            outcomes.append(dict(indexes=indexes, status=status, code=code))
            if not try_more:
                break
        else:
            if count and review.ledger.states is not None:
                generation, revision = review.ledger.states
                review.ledger.states = [generation, revision+1]
            outcomes.append(dict(indexes=indexes, status='committed', count=count))
    review.failed = bool(issues or any(r['status'] != 'committed' for r in outcomes))
    if review.failed:
        _failure(review.job, 'memory_wiki_commit_failed', MemoryReadError('memory_review_plan_incomplete'), stage='wiki_commit')
        review.job.skipped.append('wiki_commit_failed')
        safe_log(logger.warning,
                 'memory_review_commit_outcome task_id=%s batch=%s scope=%s topic=%s proposals=%s outcomes=%s issues=%s',
                 review.job.task_id, review.job.batches, review.ledger.scope, review.ledger.topic,
                 ','.join(review.proposals), outcomes, issues)
    receipt = dict(ok=not review.failed, committed=review.committed, outcomes=outcomes, issues=issues)
    review.accept(receipt)
    return receipt


def changes_tool(review):
    schema = Plan.model_json_schema()
    for value in schema['properties']['changes']['items']['anyOf']:
        name = value.pop('$ref').rsplit('/', 1)[-1]
        value.update(schema['$defs'][name])
        page = value['properties'].get('page')
        if page:
            page['anyOf'][1] = schema['$defs']['NewPage']

    async def execute(args, request):
        return await submit(review, args, request)

    return stage_tool('submit_changes', 'Submit the complete reviewed Wiki change plan.', schema['properties'],
                      execute, required=('changes',))
