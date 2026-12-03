"""Who this process is: the one reader of the Claude session environment (session id, pid, job dir)."""
import os
import re
import subprocess

SESSION_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
PS_TIMEOUT_SECONDS = 5


def valid_session_id(value):
    return isinstance(value, str) and SESSION_ID.match(value) is not None


def process_started(pid):
    """Start time of pid as ps prints it, or None. LC_ALL and TZ are pinned so the string does not
    depend on the caller's locale or time zone."""
    env = {**os.environ, "LC_ALL": "C", "TZ": "UTC"}
    try:
        r = subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)], env=env, capture_output=True,
                           text=True, timeout=PS_TIMEOUT_SECONDS)
    except (OSError, subprocess.SubprocessError):
        return None
    out = r.stdout.strip()
    return out if r.returncode == 0 and out else None


def alive(pid, pid_started):
    """True when pid is a live process and, if pid_started is known, still the one that started then."""
    if pid is None:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        pass  # PermissionError and the like: the pid exists
    if pid_started is None:
        return True
    now = process_started(pid)
    return now is None or now == pid_started


def me(fallback_session=None):
    """Identity of the running Claude session. The live env id wins over fallback_session."""
    pid_text = os.environ.get("CLAUDE_PID", "")
    pid = int(pid_text) if pid_text.isascii() and pid_text.isdigit() else None
    job_dir = os.environ.get("CLAUDE_JOB_DIR", "")
    return {
        "session": os.environ.get("CLAUDE_CODE_SESSION_ID") or fallback_session,
        "pid": pid,
        "pid_started": process_started(pid) if pid is not None else None,
        "job": os.path.basename(job_dir.rstrip("/")) or None,
    }
