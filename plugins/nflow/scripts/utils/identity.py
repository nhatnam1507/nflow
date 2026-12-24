"""Who this process is: the one reader of the Claude session environment (session id, pid, job dir)."""
import contextlib
import functools
import ntpath
import os
import re
import subprocess
import time
from datetime import datetime, timezone

SESSION_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
PS_TIMEOUT_SECONDS = 5
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
STILL_ACTIVE = 259
ERROR_ACCESS_DENIED = 5
PROC = "/proc"
TICKS = re.compile(r"^ticks:[^:]+:(\d+)$")
LSTART = "%a %b %d %H:%M:%S %Y"
# ps works the start time out from the current clock, so on WSL2 its text for one live process moves:
# by 15 minutes in recorded journals. Only records written before the ticks form need this.
LSTART_DRIFT_SECONDS = 3600
_WINDOWS = os.name == "nt"


def valid_session_id(value):
    return isinstance(value, str) and SESSION_ID.match(value) is not None


@functools.lru_cache(maxsize=None)
def _kernel32():
    import ctypes  # only Windows needs it, and every hook imports this module
    from ctypes import wintypes
    # use_last_error keeps the error code of a failed call; ctypes.windll does not.
    dll = ctypes.WinDLL("kernel32", use_last_error=True)
    filetime = ctypes.POINTER(wintypes.FILETIME)
    dll.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    dll.OpenProcess.restype = wintypes.HANDLE
    dll.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    dll.CloseHandle.argtypes = [wintypes.HANDLE]
    dll.GetProcessTimes.argtypes = [wintypes.HANDLE, filetime, filetime, filetime, filetime]
    return dll


@contextlib.contextmanager
def _opened(pid):
    """(kernel32, handle) to query pid with; the handle is empty when the process cannot be opened."""
    kernel32 = _kernel32()
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    try:
        yield kernel32, handle
    finally:
        if handle:
            kernel32.CloseHandle(handle)


def _alive_windows(pid):
    import ctypes
    from ctypes import wintypes
    with _opened(pid) as (kernel32, handle):
        if not handle:
            return ctypes.get_last_error() == ERROR_ACCESS_DENIED  # the pid exists but is not ours
        code = wintypes.DWORD()
        return not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)) or code.value == STILL_ACTIVE


def _started_windows(pid):
    import ctypes
    from ctypes import wintypes
    with _opened(pid) as (kernel32, handle):
        if not handle:
            return None
        creation, exited, kernel, user = (wintypes.FILETIME() for _ in range(4))
        if not kernel32.GetProcessTimes(handle, ctypes.byref(creation), ctypes.byref(exited),
                                        ctypes.byref(kernel), ctypes.byref(user)):
            return None
        return str((creation.dwHighDateTime << 32) | creation.dwLowDateTime)


def _started_proc(pid):
    """ticks:<boot id>:<start ticks since boot>, or None without a readable /proc. A clock change moves
    neither part; the boot id keeps equal ticks of two boots apart."""
    try:
        with open(f"{PROC}/{pid}/stat", encoding="utf-8", errors="replace") as f:
            stat = f.read()
        with open(f"{PROC}/sys/kernel/random/boot_id", encoding="utf-8") as f:
            boot = f.read().strip()
    except OSError:
        return None
    # The process name (field 2) can hold spaces and parentheses; the start ticks are field 22.
    return f"ticks:{boot}:{stat.rpartition(')')[2].split()[19]}"


def _wall_clock(ticks):
    """Seconds since the epoch of a moment given in clock ticks since boot (Linux only)."""
    return time.time() - time.clock_gettime(time.CLOCK_BOOTTIME) + ticks / os.sysconf("SC_CLK_TCK")


def process_started(pid):
    """Start time of pid, or None: the creation FILETIME on Windows, the start ticks where /proc exists,
    else as ps prints it. LC_ALL and TZ are pinned so the ps string does not depend on the caller's
    locale or time zone."""
    if _WINDOWS:
        return _started_windows(pid)
    started = _started_proc(pid)
    if started is not None:
        return started
    env = {**os.environ, "LC_ALL": "C", "TZ": "UTC"}
    try:
        r = subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)], env=env, capture_output=True,
                           text=True, encoding="utf-8", timeout=PS_TIMEOUT_SECONDS)
    except (OSError, subprocess.SubprocessError):
        return None
    out = r.stdout.strip()
    return out if r.returncode == 0 and out else None


def same_start(recorded, now):
    """True when a recorded start time of a pid and its process_started of now are of one process.
    A record that still holds the ps text matches start ticks within LSTART_DRIFT_SECONDS."""
    if recorded is None or now is None:
        return False
    if recorded == now:
        return True
    ticks = TICKS.match(now)
    if not ticks:
        return False
    try:
        then = datetime.strptime(recorded, LSTART).replace(tzinfo=timezone.utc).timestamp()
    except ValueError:
        return False
    return abs(_wall_clock(int(ticks[1])) - then) <= LSTART_DRIFT_SECONDS


def same_process(record, me):
    """True when a record or claim names the process of `me`: the same pid with the same start time."""
    return (record["pid"] is not None and record["pid"] == me["pid"]
            and same_start(record["pid_started"], me["pid_started"]))


def alive(pid, pid_started):
    """True when pid is a live process and, if pid_started is known, still the one that started then."""
    if pid is None:
        return False
    if _WINDOWS:
        # os.kill does not probe on Windows: it can terminate the process.
        if not _alive_windows(pid):
            return False
    else:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except OSError:
            pass  # PermissionError and the like: the pid exists
    if pid_started is None:
        return True
    now = process_started(pid)
    return now is None or same_start(pid_started, now)


def me(fallback_session=None):
    """Identity of the running Claude session. The live env id wins over fallback_session."""
    pid_text = os.environ.get("CLAUDE_PID", "")
    pid = int(pid_text) if pid_text.isascii() and pid_text.isdigit() else None
    job_dir = os.environ.get("CLAUDE_JOB_DIR", "")
    separators, path = ("/\\", ntpath) if _WINDOWS else ("/", os.path)
    return {
        "session": os.environ.get("CLAUDE_CODE_SESSION_ID") or fallback_session,
        "pid": pid,
        "pid_started": process_started(pid) if pid is not None else None,
        "job": path.basename(job_dir.rstrip(separators)) or None,
    }
