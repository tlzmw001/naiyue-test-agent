"""Resolve exact saved visible sources; models cannot supply roles or time."""

from contextlib import contextmanager
import hashlib
import json
import math

from naiyue_test_agent.contracts.memory import MemoryReadError, SECRET



@contextmanager
def _at_source(index):
    try:
        yield
    except MemoryReadError as error:
        error.source_index = index
        raise


def sensitive(value):
    if isinstance(value,str):
        if SECRET.search(value):raise MemoryReadError('memory_sensitive_content')
    elif isinstance(value,dict):
        for key,item in value.items():
            sensitive(key)
            sensitive(item)
    elif isinstance(value,(list,tuple)):
        for item in value:sensitive(item)


def identity(row):
    # No quote/body or password hash is retained as a suppression marker.
    value = [row[k] for k in ('source_workspace_id','session_id','thread_id','message_id','revision','conversation_revision')]
    return hashlib.sha256(json.dumps(value,separators=(',',':')).encode()).hexdigest()


def span_identity(row):
    return identity(row),row['start_offset'],row['end_offset']


def resolve(archive, workspace_id, caller, references, now):
    result = []
    for ref in references:
        current_user = ref.get('current_user', False)
        sid = caller if current_user else ref['session_id']
        parent = archive.parent(sid)
        if parent is None:raise MemoryReadError('memory_source_unavailable')
        binding=archive.binding()
        expected = None if workspace_id == 'chats' else workspace_id
        if parent['project_id'] != expected or binding != expected:
            raise MemoryReadError('memory_source_scope_mismatch')
        thread = parent['thread_id'] if current_user else ref['thread_id']
        if thread!=parent['thread_id']:
            child=archive.child(sid,thread)
            if (child is None or thread!='subagent:'+child['agent_id']
                    or child['agent_path']!=f"root/{child['agent']}/{child['agent_id']}"):
                raise MemoryReadError('memory_source_thread_unavailable')
        saved = archive.saved(sid,thread,ref['message_id'],current_user=current_user)
        if (saved is None or not current_user and (saved['revision'] != ref['revision']
                or parent['conversation_revision'] != ref['conversation_revision'])):
            raise MemoryReadError('memory_source_changed')
        ranges = ref.get('visible_ranges')
        if ranges:
            visible = archive.visible(sid, thread, saved['sequence'], offset=0, chars=0)
            if visible is None or any(end > visible['text_chars'] for _, end in ranges):
                raise MemoryReadError('memory_source_not_supported')
            page = archive.metadata_page(sid, thread, start=saved['sequence'], upper=saved['sequence'], limit=1)
            if not page['rows'] or page['rows'][0]['sensitive']:
                raise MemoryReadError('memory_source_not_supported')
            quote, start_offset, end_offset = None, None, None
        else:
            start_offset, quote = ref['offset'], ref['quote']
            end_offset = start_offset + len(quote)
            visible = archive.visible(sid, thread, saved['sequence'], offset=start_offset, chars=len(quote))
            if visible is None or visible['content'] != quote:
                raise MemoryReadError('memory_source_not_supported')
        at = saved['occurred_at']
        if at is None or not math.isfinite(at) or at > now + 1:
            raise MemoryReadError('memory_source_not_supported')
        # Root human provenance is assigned only by application input admission.
        data = json.loads(saved['body_json'])['data']
        human = (saved['message_type']=='human' and thread==parent['thread_id']
            and data.get('additional_kwargs',{}).get('naiyue_human_input') is True)
        result.append(dict(source_workspace_id=workspace_id,session_id=sid,thread_id=thread,
            message_id=saved['message_id'],revision=saved['revision'],conversation_revision=parent['conversation_revision'],
            reply_id=visible['reply_id'],tool_call_id=visible['tool_call_id'],role=visible['message_type'],
            occurred_at=at,quote=quote,start_offset=start_offset,end_offset=end_offset,
            visible_ranges_json=json.dumps(ranges) if ranges else None,
            user_origin=human,tool_success=visible.get('tool_status')=='success',evidence_format=2 if ranges else 1,verified_at=now))
    sensitive([r['quote'] for r in result])
    return list({span_identity(row):row for row in result}.values())


def resolve_wiki(archive,workspace_id,caller,references,indexes,now):
    """Bind index positions before deduplication; only actual user inputs support scope."""
    result = []
    for index,ref in enumerate(references):
        with _at_source(index):
            row=resolve(archive,workspace_id,caller,[ref],now)[0]
            saved=archive.saved(row['session_id'],row['thread_id'],row['message_id'],current_user=False)
            if saved['kind']!='message':raise MemoryReadError('memory_self_reference')
            if row['role']=='tool':
                data=json.loads(saved['body_json'])['data']
                linked=archive.tool_link(row['session_id'],row['thread_id'],parent_message_id=saved['parent_message_id'],
                    tool_call_id=data.get('tool_call_id'),before_sequence=saved['sequence'])
                if (not linked or linked['status'] != 'paired' or linked['name'] != data.get('name')
                        or linked['reply_id'] != row['reply_id']):
                    raise MemoryReadError('memory_tool_source_unpaired')
                if linked['name'] in ('memory','history'):raise MemoryReadError('memory_self_reference')
            elif not row['user_origin'] and not (row['role'] == 'ai' and row['evidence_format'] == 2):
                raise MemoryReadError('memory_direct_source_required')
            row['supports_scope']=index in indexes
            if row['supports_scope'] and not row['user_origin']:raise MemoryReadError('memory_scope_evidence_required')
            result.append(row)
    return merge_sources(result)


def merge_sources(sources):
    merged = {}
    for source in sources:
        key = span_identity(source)
        previous = merged.get(key)
        combined = dict(source, supports_scope=source['supports_scope'] or bool(previous and previous['supports_scope']))
        if previous and source['evidence_format'] == 2:
            ranges = sorted(json.loads(previous['visible_ranges_json']) + json.loads(source['visible_ranges_json']))
            consolidated = []
            for start, end in ranges:
                if consolidated and start <= consolidated[-1][1]:
                    consolidated[-1][1] = max(consolidated[-1][1], end)
                else:
                    consolidated.append([start, end])
            if len(consolidated) > 8:
                raise MemoryReadError('memory_source_limit')
            combined['visible_ranges_json'] = json.dumps(consolidated)
        merged[key] = combined
    return list(merged.values())


def resolve_tool_references(repo, session_id, workspace_id, request, pinned_user):
    """Resolve model-facing locators into the transaction's source contract."""
    from naiyue_test_agent.contracts.memory_source_refs import decode_source_ref

    normalized = dict(request)
    normalized.update(normalized.pop('target', {}))
    references = normalized.pop('source_refs')
    sources = []
    with repo.batch_reader(SECRET) as archive:
        for index, reference in enumerate(references):
            with _at_source(index):
                if reference == 'current_user':
                    parent = archive.parent(session_id)
                    if parent is None or not pinned_user:
                        raise MemoryReadError('memory_source_ref_invalid')
                    user_message_id = pinned_user['message_id']
                    thread = parent['thread_id']
                    row = archive.saved(session_id, thread, user_message_id, current_user=False)
                    if row is None or row['message_type'] != 'human':
                        raise MemoryReadError('memory_source_ref_invalid')
                    visible = archive.visible(session_id, thread, row['sequence'], offset=0, chars=0)
                    if not visible or not visible['text_chars']:
                        raise MemoryReadError('memory_source_ref_invalid')
                    snapshot = archive.visible(session_id, thread, row['sequence'], offset=0, chars=visible['text_chars'])
                    if snapshot is None or hashlib.sha256(snapshot['content'].encode()).hexdigest() != pinned_user['digest']:
                        raise MemoryReadError('memory_source_changed')
                    source = dict(session_id=session_id, thread_id=thread, message_id=user_message_id,
                                  revision=row['revision'], conversation_revision=parent['conversation_revision'],
                                  visible_ranges=[[0, visible['text_chars']]])
                else:
                    try:
                        source = decode_source_ref(reference, workspace_id)
                    except ValueError as error:
                        raise MemoryReadError('memory_source_ref_invalid') from error
                sources.append(source)
        indexes = []
        if request['scope'] == 'personal':
            for index, source in enumerate(sources):
                with _at_source(index):
                    row = resolve(archive, workspace_id or 'chats', session_id, [source], math.inf)[0]
                if row['user_origin']:
                    indexes.append(index)
    if request['scope'] == 'personal' and request['action'] == 'record' and not indexes:
        raise MemoryReadError('memory_scope_evidence_required')
    return dict(normalized, sources=sources, scope_source_indexes=indexes)
