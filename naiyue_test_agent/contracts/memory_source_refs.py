"""Versioned archive locators shared by history and the memory tool."""

import base64
import binascii
import json

from naiyue_test_agent.tools.memory_writes import MemoryMessageSource


PREFIX = 'msg1.'
MAX_REFERENCE_LENGTH = 4096


def encode_source_ref(workspace_id, session_id, thread_id, item):
    value = [workspace_id, session_id, thread_id, item['message_id'], item['revision'],
             item['conversation_revision'], item['offset'], item['next_offset']]
    return PREFIX + base64.urlsafe_b64encode(
        json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode()).decode()


def decode_source_ref(reference, workspace_id):
    try:
        if len(reference) > MAX_REFERENCE_LENGTH or not reference.startswith(PREFIX):
            raise ValueError
        value = json.loads(base64.b64decode(reference[len(PREFIX):], altchars=b'-_', validate=True))
        if not isinstance(value, list) or len(value) != 8 or value[0] != workspace_id:
            raise ValueError
        _, session, thread, message, revision, conversation, start, end = value
        if any(not isinstance(part, str) or not part or len(part) > 256 for part in (session, thread, message)):
            raise ValueError
        return MemoryMessageSource.model_validate(dict(session_id=session, thread_id=thread,
            message_id=message, revision=revision, conversation_revision=conversation,
            visible_ranges=[[start, end]])).model_dump()
    except (ValueError, TypeError, UnicodeError, binascii.Error) as error:
        raise ValueError('memory_source_ref_invalid') from error


def visible_input_text(content):
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ''
    return ''.join(part if isinstance(part, str) else part['text']
                   for part in content if isinstance(part, str) or
                   (isinstance(part, dict) and part.get('type') == 'text' and isinstance(part.get('text'), str)))
