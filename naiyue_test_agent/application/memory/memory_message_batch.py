"""Build bounded extraction requests from message-level archive projections."""

import math

from naiyue_test_agent.contracts.memory import MemoryReadError
from .memory_sources import SECRET


def _preview(read, total, limit):
    if not limit or not total:
        return []
    if total <= limit:
        return [dict(offset=0, text=read(0, total))]
    head_size = limit // 4
    tail_start = total - (limit - head_size)
    # Spend one head character on checking whether the tail begins on a full line.
    lookbehind = min(1, head_size)
    head = read(0, head_size - lookbehind) if head_size > lookbehind else ''
    window = read(tail_start - lookbehind, total - tail_start + lookbehind)
    tail = window[lookbehind:]
    head_boundary = head.rfind('\n') + 1
    tail_boundary = tail.find('\n') + 1
    if head_boundary:
        head = head[:head_boundary]
    tail_starts_at_boundary = bool(lookbehind and window.startswith('\n'))
    if not tail_starts_at_boundary and 0 < tail_boundary < len(tail):
        tail_start += tail_boundary
        tail = tail[tail_boundary:]
        tail_starts_at_boundary = True
    parts = []
    if head:
        parts.append(dict(offset=0, text=head, partial_end=not bool(head_boundary)))
    if tail:
        parts.append(dict(offset=tail_start, text=tail, partial_start=not tail_starts_at_boundary))
    return parts


def assemble_messages(archive, *, session_id, thread_id, conversation_revision, start, upper,
                      fits, max_messages, max_read_chars, overlap_chars, context_floor, tool_preview_chars):
    parent = archive.parent(session_id)
    if parent is None or (parent['thread_id'], parent['conversation_revision']) != (thread_id, conversation_revision):
        raise MemoryReadError('memory_source_changed')
    if parent['project_id'] is None or parent['project_id'] != archive.binding():
        raise MemoryReadError('memory_source_scope_mismatch')

    position = [max(1, start[0]), start[1]]
    history_version = archive.history_version(session_id, thread_id)
    batch = dict(units=[], evidence_map={}, next_position=position, complete=position[0] > upper,
                 history_version=history_version, skipped=[], context_char_limit=overlap_chars,
                 coverage=dict(read_ranges=[], omitted_ranges=[]), message_evidence=True)
    if not fits(batch):
        raise MemoryReadError('memory_batch_budget')

    def append(unit, end, omitted=()):
        evidence_map = dict(batch['evidence_map'])
        units = list(batch['units'])
        coverage = {key: list(values) for key, values in batch['coverage'].items()}
        if unit:
            unit['unit_id'] = f'U{len(units) + 1}'
            unit['evidence_id'] = None
            if not unit['context_only']:
                unit['evidence_id'] = f'E{len(evidence_map) + 1}'
                evidence_map[unit['evidence_id']] = unit
            units.append(unit)
            if unit['origin'] == 'new':
                coverage['read_ranges'].extend((unit['sequence'], part['offset'],
                    part['offset'] + len(part['text'])) for part in unit['preview_parts'])
        coverage['omitted_ranges'].extend(omitted)
        updated = dict(batch, units=units, evidence_map=evidence_map, coverage=coverage,
                       next_position=end, complete=end[0] > upper,
                       skipped=batch['skipped'] + [f'{reason}:{seq}' for seq, _, _, reason in omitted])
        if not fits(updated):
            return False
        batch.update(updated)
        return True

    def project(row, offset, limit, cache, *, overlap=False):
        seq, total = row['sequence'], row['text_chars']
        role = row['message_type']
        link = None
        if role == 'tool':
            link = archive.tool_link(session_id, thread_id, parent_message_id=row['parent_message_id'],
                                     tool_call_id=row['tool_call_id'], before_sequence=seq)
            if (not link or link['status'] != 'paired' or link['name'] != row['name']
                    or link['reply_id'] != row['reply_id']):
                return None, total, 'unpaired_tool'
        if row['sensitive'] or any(SECRET.search(str(row.get(key) or '')) for key in
                                    ('name', 'tool_call_id', 'parent_message_id', 'reply_id')):
            return None, total, 'sensitive'
        if row['occurred_at'] is None or not math.isfinite(row['occurred_at']):
            return None, total, 'time_unavailable'
        if total == offset and not link:
            return None, total, 'empty'
        def read(begin, length):
            for prior_start, text in cache.items():
                relative = begin - prior_start
                if 0 <= relative and relative + length <= len(text):
                    return text[relative:relative + length]
            value = archive.visible(session_id, thread_id, seq, offset=begin, chars=length)
            if value is None or len(value['content']) != length:
                raise MemoryReadError('memory_source_changed')
            cache[begin] = value['content']
            return value['content']

        if link:
            parts = _preview(read, total, limit)
            consumed = total
        else:
            body = read(offset, min(total - offset, limit))
            if len(body) < total - offset and '\n\n' in body:
                body = body[:body.rfind('\n\n') + 2]
            parts = [dict(offset=offset, text=body)] if body else []
            consumed = offset + len(body)
        bounds = archive.turn_bounds(session_id, thread_id, sequence=seq, upper=upper)
        unit = dict(sequence=seq, session_id=session_id, thread_id=thread_id,
                    conversation_revision=conversation_revision, revision=row['revision'],
                    message_id=row['message_id'], message_key=row['message_id'], turn_key=bounds['turn_key'],
                    role=role, reply_id=row['reply_id'], parent_message_id=row['parent_message_id'],
                    tool_call_id=row['tool_call_id'], name=row['name'], tool_status=row['tool_status'],
                    occurred_at=row['occurred_at'], user_origin=role == 'human' and bool(row['user_origin']),
                    text='' if link else ''.join(part['text'] for part in parts), preview_parts=parts,
                    start_offset=offset, end_offset=consumed, text_chars=total,
                    origin='overlap' if overlap else 'new', context_only=overlap or not parts or (bool(link) and row['name'] in ('memory', 'history')),
                    partial_before=offset > 0, partial_after=consumed < total,
                    tool_pair_status='paired' if link else 'not_tool',
                    omitted_chars=total - sum(len(part['text']) for part in parts))
        return unit, consumed, None

    overlap_used = 0
    if overlap_chars:
        lower = max(context_floor, position[0] - min(32, max_messages))
        page = archive.metadata_page(session_id, thread_id, start=lower, upper=position[0],
                                     limit=min(32, max_messages) + 1)
        bounds = archive.turn_bounds(session_id, thread_id, sequence=position[0], upper=upper)
        candidates = []
        for row in reversed(page['rows']):
            seq = row['sequence']
            if seq < bounds['start_sequence'] or row['message_type'] == 'tool':
                continue
            end = position[1] if seq == position[0] else row['text_chars']
            if not end or overlap_used >= overlap_chars:
                continue
            begin = max(0, end - (overlap_chars - overlap_used))
            cache = {}
            unit, _, _ = project(row, begin, end - begin, cache, overlap=True)
            if unit:
                candidates.append(unit)
                overlap_used += sum(map(len, cache.values()))
        for unit in reversed(candidates):
            append(unit, position)

    def finish():
        if archive.history_version(session_id, thread_id) != history_version:
            raise MemoryReadError('memory_source_changed')
        return batch

    read_chars = overlap_used
    scanned = 0
    lower = position[0]
    while not batch['complete'] and scanned < max_messages and read_chars < max_read_chars:
        page = archive.metadata_page(session_id, thread_id, start=lower, upper=upper,
                                     limit=min(32, max_messages - scanned))
        if not page['rows']:
            batch.update(next_position=[upper + 1, 0], complete=True)
            break
        for row in page['rows']:
            scanned += 1
            seq, total = row['sequence'], row['text_chars']
            offset = position[1] if seq == position[0] else 0
            if offset > total:
                raise MemoryReadError('memory_batch_position_invalid')
            remaining = max_read_chars - read_chars
            if remaining <= 0:
                return finish()
            if (row['message_type'] == 'tool' and min(total, tool_preview_chars) > remaining
                    and any(item['origin'] == 'new' for item in batch['units'])):
                return finish()
            if (row['message_type'] != 'tool' and total - offset > remaining
                    and any(item['origin'] == 'new' for item in batch['units'])):
                return finish()
            limit = min(remaining, tool_preview_chars if row['message_type'] == 'tool' else total - offset)
            attempted_shrink = False
            cache = {}
            while True:
                unit, consumed, reason = project(row, offset, limit, cache)
                end = [seq + 1, 0] if consumed == total else [seq, consumed]
                omitted = [(seq, offset, total, reason)] if reason else []
                if unit and unit['role'] == 'tool' and unit['omitted_chars']:
                    parts = unit['preview_parts']
                    edges = [(0, 0), *((part['offset'], part['offset'] + len(part['text'])) for part in parts), (total, total)]
                    omitted = [(seq, left[1], right[0], 'tool_preview') for left, right in zip(edges, edges[1:])
                               if right[0] > left[1]]
                if append(unit, end, omitted):
                    if unit:
                        read_chars += sum(map(len, cache.values()))
                    break
                # Skipped rows also consume space through their coverage notes.
                if batch['next_position'] != position:
                    return finish()
                if batch['units'] and not attempted_shrink:
                    batch.update(units=[], evidence_map={})
                    attempted_shrink = True
                    continue
                if reason or not limit or (limit == 1 and row['message_type'] != 'tool'):
                    if not append(None, [seq + 1, 0], [(seq, offset, total, 'envelope_too_large')]):
                        raise MemoryReadError('memory_batch_budget')
                    break
                limit //= 2
            if batch['next_position'][1]:
                return finish()
        lower = batch['next_position'][0]
        if not page['more']:
            batch.update(next_position=[upper + 1, 0], complete=True)
    return finish()
