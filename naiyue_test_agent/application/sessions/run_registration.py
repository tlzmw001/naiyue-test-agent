"""Register an admitted run before execution and preserve ownership on uncertain commit."""

import logging

from naiyue_test_agent.storage.errors import SessionPersistenceError

logger = logging.getLogger(__name__)


def register_running(owner, session_id, run_id, command_identity):
    sessions = owner.storage.sessions
    with owner._lock:
        if (owner.sessions.background_tasks.is_cleaning(owner.sessions.session_archive_root(session_id))
                or session_id in owner._active or session_id in owner._recovering or session_id in owner._blocked):
            raise SessionPersistenceError('session_recovery_blocked')
        owner._active[session_id] = run_id
    try:
        if command_identity is None:
            sessions.mark_running(session_id, run_id)
        else:
            sessions.mark_running(session_id, run_id, command_identity=command_identity)
    except BaseException:
        if command_identity is not None:
            try:
                entry = sessions.message_admission(session_id, command_identity[0])
            except Exception as error:
                logger.error('message_admission_recheck_failed error_type=%s', type(error).__name__)
                with owner._lock:
                    owner._blocked.add(session_id)
                raise SessionPersistenceError('request_result_unconfirmed') from None
            if entry is not None and entry['run_id'] == run_id:
                # The command reached storage. The failing producer still owns its cleanup.
                raise SessionPersistenceError('request_result_unconfirmed') from None
        with owner._lock:
            if owner._active.get(session_id) == run_id:
                owner._active.pop(session_id)
        raise
