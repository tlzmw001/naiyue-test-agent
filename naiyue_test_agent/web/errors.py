"""Small public errors; SDK errors and validation inputs remain server-private."""

from naiyue_test_agent.application import (
    RunCapacityExceededError, SessionBusyError, SessionManualReviewRequiredError, SessionPendingApprovalError,
)
from naiyue_test_agent.storage.errors import SessionPersistenceError
from naiyue_test_agent.model_access import ModelConfigError
from naiyue_test_agent.execution_roots import ExecutionRootUnavailable
from naiyue_test_agent.application.errors import InputReceiptError, SessionApprovalExpiredError


class WebError(Exception):
    def __init__(self, code, status=409, *, reason=None):
        self.code, self.status, self.reason = code, status, reason
        super().__init__(code)


def public_error(error):
    from naiyue_test_agent.contracts.image_inputs import ImageInputError
    from naiyue_test_agent.contracts.cloud_tasks import CloudError
    if isinstance(error,CloudError) and error.code in {'cloud_material_not_found','cloud_material_unavailable','cloud_material_identity_mismatch','cloud_material_budget','cloud_materials_unavailable'}:
        return WebError(error.code,error.status)
    if isinstance(error, ImageInputError):
        return WebError(error.code, error.status)
    from naiyue_test_agent.contracts.projects import ProjectError
    if isinstance(error,ProjectError):return WebError(error.code,404 if error.code in ('project_not_found','project_not_open') else 409)
    from naiyue_test_agent.contracts.git_native import GitInputError
    if isinstance(error,GitInputError):
        return WebError(error.code)
    if isinstance(error, WebError):
        return error
    if isinstance(error, InputReceiptError):
        return WebError(error.code, reason=error.reason)
    if isinstance(error, ExecutionRootUnavailable):
        return WebError(error.code, reason=error.reason)
    if isinstance(error, SessionBusyError):
        return WebError('session_busy')
    if isinstance(error, RunCapacityExceededError):
        return WebError('run_capacity_exceeded')
    if isinstance(error, SessionManualReviewRequiredError):
        return WebError('manual_review_required')
    if isinstance(error, SessionApprovalExpiredError):
        return WebError('approval_expired')
    if isinstance(error, SessionPendingApprovalError):
        return WebError('approval_required')
    if isinstance(error, ModelConfigError):
        return WebError('model_unavailable', 422)
    if isinstance(error, KeyError):
        return WebError('session_not_found', 404)
    if isinstance(error, SessionPersistenceError):
        code = error.args[0] if error.args else ''
        if code in ('session_not_found', 'history_message_not_found'):
            return WebError(code, 404)
        if code == 'request_result_unconfirmed':
            return WebError(code, 503)
        if code == 'request_id_conflict':
            return WebError(code)
        return WebError(code if code in ('storage_in_use', 'session_recovery_blocked', 'session_background_tasks_active','unsupported_execution_binding','session_cloud_tasks_retained','session_cloud_delivery_active', 'workspace_mismatch',
            'checkpoint_mismatch', 'session_save_unconfirmed', 'approval_restore_unavailable','session_cloud_attachment_release_pending',
            'session_delete_unconfirmed', 'history_cursor_stale', 'history_invalid_offset') else
            'session_unavailable')
    return WebError('operation_failed', 500)
