"""Shared memory query failure and exact condition fields."""

import re
from typing import Literal, NotRequired, TypedDict


SECRET = re.compile(r'(?i)(authorization\s*[:=]|bearer\s+\S+|(?:api[_-]?key|password|passwd|token|secret)\s*[:=]\s*\S+|https?://[^\s/@]+:[^\s/@]+@|-----BEGIN .*PRIVATE KEY-----|\bsk-[a-z0-9_-]{12,})')


class MemoryReadError(ValueError):
    source_index: int | None = None


def safe_memory_reason(error):
    """Return the error's own fixed reason code when it is safe to expose."""
    reason = error.args[0] if error.args else None
    return reason if isinstance(reason, str) and re.fullmatch(r'[a-z][a-z0-9_]{0,79}', reason) else None


def overview_coverage_notes(notes):
    """Exclude Wiki task outcomes from source coverage, preserving legacy counts."""
    if not isinstance(notes, list):
        return notes
    task_outcomes = ('memory_proposal_limit', 'memory_extraction_incomplete', 'wiki_organization_failed', 'wiki_commit_failed')
    return [note for note in notes if note not in task_outcomes
            and not (isinstance(note, str) and note.startswith('wiki_organization_budget:'))]


CONDITIONS = ('machine', 'module', 'target', 'subject')


class EvidenceUnit(TypedDict):
    unit_id: str
    evidence_id: str | None
    turn_key: str
    message_key: str
    sequence: int
    session_id: str
    thread_id: str
    message_id: str
    revision: int
    conversation_revision: int
    role: Literal["human", "ai", "tool"]
    reply_id: str | None
    parent_message_id: str | None
    tool_call_id: str | None
    name: str | None
    tool_status: str | None
    occurred_at: float
    user_origin: bool
    text: str
    start_offset: int
    end_offset: int
    text_chars: int
    origin: Literal["new", "overlap"]
    context_only: bool
    preview_parts: NotRequired[list[dict]]
    omitted_chars: NotRequired[int]
    partial_before: bool
    partial_after: bool
    tool_pair_status: Literal["not_tool", "paired", "missing", "invalid"]


class MemoryBatch(TypedDict):
    units: list[EvidenceUnit]
    evidence_map: dict[str, EvidenceUnit]
    next_position: list[int]
    complete: bool
    history_version: int
    skipped: list[str]
    context_char_limit: int
    coverage: dict
    message_evidence: NotRequired[bool]


class BoundProposal(TypedDict):
    proposal: dict
    evidence_ids: list[str]
    sources: list[dict]
    evidence: list[EvidenceUnit]
    context_units: list[EvidenceUnit]
    context_complete: bool
