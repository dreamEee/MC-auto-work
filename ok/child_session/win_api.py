import ctypes
import os
import sys

IS_WINDOWS = sys.platform == 'win32'


def process_session_id(pid):
    if not IS_WINDOWS:
        return 0
    sid = ctypes.c_uint32(0)
    if ctypes.windll.kernel32.ProcessIdToSessionId(int(pid), ctypes.byref(sid)):
        return int(sid.value)
    return None


def current_session_id():
    return process_session_id(os.getpid())


def child_session_id():
    return None
