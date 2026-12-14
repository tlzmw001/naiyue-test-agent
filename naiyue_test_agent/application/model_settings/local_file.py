"""Stage private model-file credentials before the short publication boundary."""

import logging
import os
from pathlib import Path
import stat
import sys
from tempfile import mkstemp

from naiyue_test_agent.storage.files import check_store_directory, check_store_file, sync_store_directory
from .editor import SettingsFailure

logger = logging.getLogger(__name__)


def remove_staged(path):
    try:
        path.unlink(missing_ok=True)
    except OSError as error:
        logger.warning('model_settings_temp_cleanup_failed error_type=%s', type(error).__name__)


def _restrict_windows_file(path):
    import ctypes
    from ctypes import wintypes
    from naiyue_test_agent.storage.files import windows_api_path

    security = ctypes.WinDLL('advapi32', use_last_error=True)
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    descriptor = ctypes.c_void_p()
    convert = security.ConvertStringSecurityDescriptorToSecurityDescriptorW
    convert.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]
    if not convert('D:P(A;;FA;;;OW)', 1, ctypes.byref(descriptor), None):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        set_file = security.SetFileSecurityW
        set_file.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_void_p]
        if not set_file(windows_api_path(path), 0x80000004, descriptor):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        kernel.LocalFree.argtypes = [ctypes.c_void_p]
        kernel.LocalFree.restype = ctypes.c_void_p
        kernel.LocalFree(descriptor)


def _restrict_posix_file(fd, mode):
    os.fchmod(fd, mode)
    if sys.platform != 'darwin':
        return  # Linux POSIX ACL entries are bounded by the group mode mask.
    import ctypes

    libc = ctypes.CDLL(None, use_errno=True)
    libc.acl_init.argtypes = [ctypes.c_int]
    libc.acl_init.restype = ctypes.c_void_p
    libc.acl_set_fd_np.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_int]
    libc.acl_free.argtypes = [ctypes.c_void_p]
    acl = libc.acl_init(0)
    if not acl:
        raise OSError(ctypes.get_errno(), 'config_acl_init_failed')
    try:
        # macOS extended ACL grants are separate from the POSIX mode bits.
        if libc.acl_set_fd_np(fd, acl, 0x100) != 0:
            raise OSError(ctypes.get_errno(), 'config_acl_update_failed')
    finally:
        libc.acl_free(acl)


def stage(path, raw):
    temporary = None
    try:
        check_store_directory(path.parent)
        mode = 0o600
        try:
            check_store_file(path)
            current = path.stat()
            if not current.st_mode & stat.S_IWUSR or not os.access(path, os.W_OK):
                raise PermissionError('readonly_config')
            if os.name != 'nt':
                if current.st_uid != os.geteuid():
                    raise PermissionError('config_owner_mismatch')
                mode &= stat.S_IMODE(current.st_mode)
        except FileNotFoundError:
            pass  # The first model creates the file.
        fd, name = mkstemp(dir=path.parent, prefix='.model-settings-', suffix='.tmp')
        temporary = Path(name)
        with os.fdopen(fd, 'wb') as stream:
            if os.name == 'nt':
                _restrict_windows_file(temporary)
            else:
                _restrict_posix_file(stream.fileno(), mode)
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        return temporary
    except OSError as error:
        if temporary is not None:
            remove_staged(temporary)
        logger.warning('model_settings_stage_failed error_type=%s', type(error).__name__)
        raise SettingsFailure('model_config_write_failed', 503) from None


def replace(temporary, path):
    try:
        os.replace(temporary, path)
    except OSError as error:
        logger.warning('model_settings_replace_failed error_type=%s', type(error).__name__)
        raise SettingsFailure('model_config_write_failed', 503) from None


def sync_after_publish(path):
    try:
        sync_store_directory(path.parent)
    except OSError as error:
        logger.warning('model_settings_directory_sync_failed error_type=%s', type(error).__name__)
        return 'durability_unconfirmed'
    return None
