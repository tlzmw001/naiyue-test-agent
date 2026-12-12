"""Validate a persisted memory source against its visible archive projection."""

import json

from naiyue_test_agent.storage.conversation_sql import history_projection


def stored_ranges(encoded):
    """Return valid persisted message intervals or None for an unreadable source."""
    try:
        ranges = json.loads(encoded)
    except (ValueError, TypeError, RecursionError):
        return None
    if not isinstance(ranges, list) or not 1 <= len(ranges) <= 8:
        return None
    previous_end = 0
    for pair in ranges:
        if (not isinstance(pair, list) or len(pair) != 2 or any(type(n) is not int for n in pair)
                or not previous_end <= pair[0] < pair[1] <= 2**63 - 1):
            return None
        previous_end = pair[1]
    return ranges


def source_reference(connection, workspace_id, row, *, detail):
    result = {key: row[key] for key in ('source_workspace_id', 'session_id', 'thread_id', 'message_id',
        'revision', 'conversation_revision', 'reply_id', 'tool_call_id', 'role', 'occurred_at')}
    result.update(available=False, reason='other_workspace')
    if row['source_workspace_id'] != workspace_id:
        return result
    message = connection.execute('''SELECT m.sequence,s.conversation_revision FROM naiyue_chat_messages m
        JOIN naiyue_sessions s ON s.session_id=m.session_id WHERE m.session_id=? AND m.thread_id=?
        AND m.checkpoint_ns='' AND m.message_id=?''',
        (row['session_id'], row['thread_id'], row['message_id'])).fetchone()
    if not message:
        result['reason'] = 'source_unavailable'
        return result
    if row['evidence_format'] == 2:
        visible = history_projection.message(connection, row['session_id'], row['thread_id'],
                                             message['sequence'], offset=0, chars=0)
        ranges = stored_ranges(row['visible_ranges_json'])
        if (ranges is None or visible is None or visible['revision'] != row['revision']
                or message['conversation_revision'] != row['conversation_revision']
                or visible['message_type'] != row['role'] or visible['reply_id'] != row['reply_id']
                or visible['tool_call_id'] != row['tool_call_id']
                or any(end > visible['text_chars'] for _, end in ranges)):
            result['reason'] = 'source_changed_or_not_visible'
            return result
        result.update(available=True, reason=None, evidence_format=2, visible_ranges=ranges)
        if detail:
            remaining = 2000
            result['parts'] = []
            for start, end in ranges:
                length = min(end - start, remaining)
                if not length:
                    break
                part = history_projection.message(connection, row['session_id'], row['thread_id'],
                                                  message['sequence'], offset=start, chars=length)
                result['parts'].append(dict(offset=start, content=part['content']))
                remaining -= length
        return result
    visible = history_projection.message(connection, row['session_id'], row['thread_id'],
        message['sequence'], offset=row['start_offset'], chars=min(len(row['quote']), 300))
    if (visible is None or visible['revision'] != row['revision']
            or message['conversation_revision'] != row['conversation_revision']
            or visible['tool_call_id'] != row['tool_call_id'] or visible['reply_id'] != row['reply_id']
            or visible['message_type'] != row['role'] or row['start_offset'] < 0
            or row['end_offset'] - row['start_offset'] != len(row['quote'])
            or len(row['quote']) > 300 or visible['content'] != row['quote']):
        result['reason'] = 'source_changed_or_not_visible'
        return result
    result.update(available=True, reason=None)
    if detail:
        result.update(quote=row['quote'], start_offset=row['start_offset'], end_offset=row['end_offset'])
    return result
