"""Execute accepted memory work without retaining the completed root run."""

import asyncio
from naiyue_test_agent.contracts.run_context import RunIdentity
from naiyue_test_agent.execution_roots import ExecutionRoot
from datetime import datetime, timezone
import json
import logging
import time

from langchain_core.messages import HumanMessage
from langchain_core.messages.utils import count_tokens_approximately

from naiyue_test_agent.agent_runtime.async_utils import run_blocking, await_settled
from naiyue_test_agent.agent_runtime.run_control import UserStop
from naiyue_test_agent.contracts.failures import safe_error_type
from naiyue_test_agent.model_access import MODEL_LIMITS_METADATA_KEY
from .memory_batches import build_batch, model_batch
from naiyue_test_agent.contracts.memory import MemoryReadError, overview_coverage_notes, safe_memory_reason
from naiyue_test_agent.diagnostics import safe_log
from .memory_sources import sensitive
from .memory_agent_loop import encode
from .memory_extraction_agent import Extraction
from naiyue_test_agent.application.observability.run_events import RunObservation


logger = logging.getLogger(__name__)

def _check(job):
    if job.control.requested:
        raise UserStop()
    if time.monotonic() >= job.deadline:
        raise TimeoutError()


def _limits(model, settings):
    metadata = getattr(model, 'metadata', None) or {}
    limits = metadata.get(MODEL_LIMITS_METADATA_KEY, {}) if isinstance(metadata, dict) else None
    if not isinstance(limits, dict):
        raise MemoryReadError('memory_model_budget_invalid')
    for key in ('context_window_tokens', 'max_output_tokens'):
        if key in limits and (type(limits[key]) is not int or limits[key] <= 0):
            raise MemoryReadError('memory_model_budget_invalid')
    output = min(settings.max_output_tokens, limits.get('max_output_tokens', settings.max_output_tokens))
    cap = min(settings.max_input_tokens, limits['context_window_tokens'] - output) if 'context_window_tokens' in limits else settings.max_input_tokens
    if cap <= 0:
        raise MemoryReadError('memory_model_budget_invalid')
    if 'context_window_tokens' not in limits:
        logger.warning('memory_model_budget_unverified')
    return cap, output


def _bounded_notes(notes):
    if not isinstance(notes, list):
        return ['coverage_notes_truncated:unknown'] if notes else []
    kept, omitted, unknown = [], 0, False
    for note in notes:
        if isinstance(note, str) and note.startswith('coverage_notes_truncated:'):
            count = note.removeprefix('coverage_notes_truncated:')
            if count.isdecimal():omitted += int(count)
            else:unknown = True
        elif isinstance(note, str):
            if note not in kept:kept.append(note)
        else:unknown = True
    while True:
        marker = [f'coverage_notes_truncated:{"unknown" if unknown else omitted}'] if omitted or unknown else []
        result = kept + marker
        if len(json.dumps(result, ensure_ascii=False, separators=(',', ':')).encode()) <= 4096:
            return result
        kept.pop(0)
        omitted += 1


def _messages(previous, batch, coverage=None):
    visible_coverage = {key: coverage[key] for key in ('lower', 'upper', 'skipped', 'has_newer_messages')
                        if key in coverage} if coverage is not None else None
    return [HumanMessage(content=encode(dict(previous_overview=previous, previous_coverage=visible_coverage,
                         allowed_scopes=['workspace', 'personal'], batch=model_batch(batch))))]


def _request_tokens(messages):
    encoded = sum(len(message.content.encode('utf-8')) for message in messages)
    return max(count_tokens_approximately(messages), (encoded + 2) // 3)


async def _prepare(service, job, upper, extraction):
    saved = await run_blocking(service.storage.memory.overview, job.target_session_id)
    previous = saved['overview'] if saved['overview_status'] == 'generated' else None
    coverage = dict(saved['coverage'], skipped=_bounded_notes(saved['coverage']['skipped'])) if previous is not None else None
    try:
        sensitive([previous, coverage])
    except MemoryReadError as error:
        logger.warning('memory_previous_overview_unavailable error_type=%s', safe_error_type(error))
        previous = None
        coverage = None
    async def assemble(cap):
        def fits(batch):
            return extraction.measure(_messages(previous, batch, coverage))[0] <= cap

        base = extraction.measure(_messages(previous, {}, coverage))[0]
        if cap <= base:
            raise MemoryReadError('memory_batch_budget')
        batch = await run_blocking(build_batch, service.storage.memory, session_id=job.target_session_id,
            thread_id=job.thread_id, conversation_revision=job.conversation_revision, start=job.start,
            upper=upper, token_budget=cap-base, source_chars=service.settings.read_chunk_chars,
            max_messages=service.settings.batch_max_messages, max_read_chars=service.settings.batch_read_chars,
            overlap_chars=service.settings.batch_overlap_chars, context_floor=max(1, job.requested_start or 1),
            tool_preview_chars=service.settings.tool_preview_chars, request_fits=fits)
        if coverage is not None and coverage['history_version'] != batch['history_version']:
            raise MemoryReadError('memory_overview_source_changed')
        if not fits(batch):
            raise MemoryReadError('memory_batch_budget')
        return batch, _messages(previous, batch, coverage)

    async def shrink(batch, messages):
        empty = extraction.measure(_messages(previous, {}, coverage))[0]
        full = extraction.measure(messages)[0]
        smaller, inputs = await assemble(empty + (full-empty)//2)
        if (smaller['history_version'] != batch['history_version']
                or not any(unit['origin'] == 'new' for unit in smaller['units'])
                or extraction.measure(inputs)[0] >= full
                or tuple(smaller['next_position']) <= job.start):
            raise MemoryReadError('memory_batch_budget')
        return smaller, inputs

    batch, messages = await assemble(extraction.cap)
    return batch, messages, coverage, shrink


async def _commit(job, counter, call, *args, on_commit=None, **kwargs):
    # Shield the actual operation so cancellation cannot hide a confirmed successful save.
    pending = asyncio.create_task(run_blocking(call, *args, **kwargs))
    try:
        return await await_settled(pending)
    finally:
        if pending.done() and not pending.cancelled() and pending.exception() is None:
            result=pending.result()
            increment=result if counter=='saved' and type(result) is int else 1
            setattr(job, counter, getattr(job, counter) + increment)
            if on_commit is not None:
                on_commit(result)


def _failure(job, diagnostic, error, *, stage='job', proposal_index=0):

    job.failed += 1
    job.error_type = safe_error_type(error)
    reason = safe_memory_reason(error) if isinstance(error, MemoryReadError) else None
    detail = getattr(error, '_diagnostic_reason', None) if reason == 'memory_proposal_invalid' else None
    safe_log(logger.error, '%s task_id=%s batch=%s stage=%s proposal_index=%s error_type=%s reason=%s detail=%s',
        diagnostic, job.task_id, job.batches, stage, proposal_index, job.error_type, reason, detail)


def _record_extraction(job, extraction, counts):
    job.diagnostics.update({f'extraction_{key}': value for key, value in counts.items()})
    job.diagnostics.update(dict(model_calls=extraction.calls, corrections=extraction.corrections))
    safe_log(logger.info, 'memory_extraction_outcome task_id=%s batch=%s calls=%s corrections=%s counts=%s',
             job.task_id, job.batches, extraction.calls, extraction.corrections, counts)


async def _batch(service, job):
    async with service._slots:
        _check(job)
        job.status = 'running'
        job.started_at = job.started_at or datetime.now(timezone.utc).isoformat()
        stage = 'prepare'
        try:
            lower, upper = job.start, job.upper
            extraction = Extraction(job, service.settings)
            batch, messages, previous_coverage, shrink = await _prepare(service, job, upper, extraction)
            _check(job)
            job.batches += 1
            tools = [unit for unit in batch['units'] if unit['role'] == 'tool' and unit['origin'] == 'new']
            if tools:
                safe_log(logger.info,
                    'memory_tool_projection task_id=%s batch=%s pairs=%s original_chars=%s omitted_chars=%s',
                    job.task_id, job.batches, len(tools), sum(unit['text_chars'] for unit in tools),
                    sum(unit.get('omitted_chars', 0) for unit in tools))
            if not any(u['origin'] == 'new' for u in batch['units']):
                job.skipped.extend(batch['skipped'])
                job.start = tuple(batch['next_position'])
                return
            stage = 'extract'
            counts = {}
            try:
                overview, proposals, incomplete = await extraction.extract(batch, messages, shrink)
                counts = extraction.proposal_counts
            finally:
                # A rejected retry still defines which slice was attempted.
                batch = extraction.batch
                job.skipped.extend(batch['skipped'])
                _record_extraction(job, extraction, counts)
            if incomplete:
                _failure(job, 'memory_extraction_incomplete', MemoryReadError('memory_extraction_incomplete'), stage=stage)
                job.skipped.append('memory_extraction_incomplete')
            next_sequence, next_offset = batch['next_position']
            consumed_upper = next_sequence if next_offset else next_sequence - 1
            coverage_lower = max(1, lower[0])
            skipped, previous_end = [], None
            current_start, current_end = (coverage_lower, lower[1]), (next_sequence, next_offset)
            if previous_coverage is not None:
                coverage_lower = min(coverage_lower, previous_coverage['lower'])
                previous_end = (previous_coverage['upper'] + 1, 0)
                partial = []
                for note in previous_coverage['skipped']:
                    fields = note.split(':') if isinstance(note, str) else []
                    if len(fields) == 3 and fields[0] == 'partial_source' and all(p.isdecimal() for p in fields[1:]):
                        point = (int(fields[1]), int(fields[2]))
                        if point[0] == previous_coverage['upper']:
                            partial.append(point)
                        elif not current_start <= point < current_end:
                            skipped.append(note.replace('partial_source:', 'inherited_partial_coverage:', 1))
                    else:
                        skipped.append(note)
                if partial:previous_end = max(partial)
                if current_start > previous_end:
                    skipped.append(f'unprocessed_until:{previous_end[0]}:{previous_end[1]}:{current_start[0]}:{current_start[1]}'
                        if current_start[1] else f'unprocessed:{previous_end[0]}:{previous_end[1]}:{current_start[0] - 1}')
                if partial and current_end <= previous_end:
                    skipped.append(f'partial_source:{previous_end[0]}:{previous_end[1]}')
            elif current_start[1]:
                skipped.append(f'unprocessed_until:{current_start[0]}:0:{current_start[0]}:{current_start[1]}')
            skipped.extend(overview_coverage_notes(job.skipped))
            if next_offset and (previous_end is None or current_end > previous_end):
                skipped.append(f'partial_source:{next_sequence}:{next_offset}')
            skipped = _bounded_notes(skipped)
            stage = 'overview_save'
            saved_overview = None
            try:
                if overview is not None:
                    await _commit(job, 'overview_saved', service.storage.memory.save_overview, session_id=job.target_session_id, thread_id=job.thread_id,
                    conversation_revision=job.conversation_revision, overview=overview,
                    lower=coverage_lower, upper=consumed_upper, task_id=job.task_id,
                    origin_run_id=job.origin_run_id, batch=job.batches, skipped=skipped,
                    expected_history_version=batch['history_version'])
                    saved_overview = overview
            except Exception as error:
                if isinstance(error, MemoryReadError) and error.args[0] in ('memory_overview_source_changed', 'memory_source_changed'):
                    raise
                _failure(job, 'memory_overview_save_failed', error, stage=stage)
            stage = 'comparison'
            from .memory_review_agent import review_groups
            await review_groups(service, job, proposals, saved_overview)
            job.start = tuple(batch['next_position'])
        except (Exception, asyncio.CancelledError) as error:
            if isinstance(error,(UserStop,asyncio.CancelledError)) or time.monotonic()>=job.deadline:
                raise
            if 'batch' not in locals():raise
            if stage == 'extract':
                from naiyue_test_agent.model_access.errors import input_context_overflow_reason

                if input_context_overflow_reason(error):
                    error = MemoryReadError('memory_batch_gateway_overflow')
            _failure(job,'memory_batch_failed',error,stage=stage)
            job.skipped.append(f'failed_batch:{lower[0]}:{lower[1]}:{batch["next_position"][0]}:{batch["next_position"][1]}')
            job.start=tuple(batch['next_position'])
        finally:
            if job.status == 'running':job.status = 'starting'


async def _wait_change(job):
    job.changed.clear()
    _check(job)
    await job.control.await_model(job.changed.wait)


async def drive(service, job):
    observation = RunObservation(service._publisher(job.session_id, job.task_id), mode='memory',
        origin_run_id=job.origin_run_id, stop_control=job.control)
    result, termination = 'completed', 'completed'
    observation.start()
    try:
        with observation.bind(identity=RunIdentity(job.session_id, job.task_id, project_id=job.project_id, execution_root=ExecutionRoot(job.root) if job.root is not None else None)):
            async with asyncio.timeout(max(0, job.deadline - time.monotonic())):
                while True:
                    _check(job)
                    if not job.released:
                        await _wait_change(job)
                        continue
                    if job.wiki_request and job.wiki_request['action']=='organize':
                        from .memory_organization import organize
                        async with service._slots:
                            job.batches=1
                            job.status='running'
                            job.started_at=job.started_at or datetime.now(timezone.utc).isoformat()
                            await organize(service, job)
                        break
                    if job.start[0] > job.upper:
                        if job.pending_runs:
                            if job.batches >= service.settings.max_batches:
                                termination = 'batch_limit'
                                break
                            await _wait_change(job)
                            continue
                        break
                    if job.batches >= service.settings.max_batches:
                        termination = 'batch_limit'
                        break
                    observation.stage = 'execute'
                    await job.control.await_model(lambda: _batch(service, job))
                if job.failed or termination != 'completed':
                    result = 'partial' if job.saved or job.overview_saved else 'failed'
                    observation.failed(MemoryReadError('memory_task_incomplete'))
                else:
                    observation.result({}, None)
    except UserStop:
        termination = job.termination or ('application_close' if job.control.reason == 'close' else
            'root_not_completed' if job.control.reason == 'failure' else 'user_stop')
        if job.control.reason == 'failure' and termination != 'root_not_completed':
            error = MemoryReadError('memory_admission_failed')
            _failure(job, 'memory_job_failed', error)
            result = 'partial' if job.saved or job.overview_saved else 'failed'
            observation.failed(error)
        else:
            result = 'stopped'
            observation.result({'run_stopped': True}, None)
    except (Exception, asyncio.CancelledError) as error:
        _failure(job, 'memory_job_failed', error)
        result = 'partial' if job.saved or job.overview_saved else 'failed'
        termination = 'timeout' if isinstance(error, TimeoutError) else 'cancelled' if isinstance(error, asyncio.CancelledError) else 'failed'
        observation.cancelled(error) if isinstance(error, asyncio.CancelledError) else observation.failed(error)
    finally:
        if termination not in ('completed', 'user_stop', 'application_close', 'root_not_completed'):
            job.skipped.append(f'unprocessed:{job.start[0]}:{job.start[1]}:{job.upper}')
        service._terminal(job, result, termination)
        safe_log(logger.info, 'memory_job_finished task_id=%s result_status=%s termination=%s batches=%s '
            'overview_saved=%s memory_saved=%s failed=%s skipped_count=%s diagnostics=%s', job.task_id, result,
            termination, job.batches, job.overview_saved, job.saved, job.failed, len(job.skipped), dict(job.diagnostics))
        observation.finish(False)
