"""Exclusive file lock on POSIX and native Windows, and file replace, unlink and read that wait out a Windows sharing
violation."""
import contextlib
import errno
import os
import time

_WINDOWS = os.name == "nt"
if _WINDOWS:
    import msvcrt
else:
    import fcntl

_ATTEMPTS = 10
_DELAY = 0.05


def _lock(f):
    if not _WINDOWS:
        fcntl.flock(f, fcntl.LOCK_EX)
        return
    # msvcrt has no lock that waits forever, so poll while another holder has the byte.
    while True:
        f.seek(0)
        try:
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            return
        except OSError as e:
            if e.errno not in (errno.EACCES, errno.EDEADLK):
                raise
        time.sleep(_DELAY)


def _unlock(f):
    if not _WINDOWS:
        fcntl.flock(f, fcntl.LOCK_UN)
        return
    f.seek(0)
    msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)


@contextlib.contextmanager
def exclusive(path):
    """Hold an exclusive lock on the file at `path` for the `with` body; the file is created, never truncated."""
    with open(path, "a+", encoding="utf-8") as f:
        _lock(f)
        try:
            yield
        finally:
            _unlock(f)


def _retry(call):
    """Windows refuses to touch a file another process has open, for as long as it is open."""
    for _ in range(_ATTEMPTS - 1):
        try:
            return call()
        except PermissionError:
            if not _WINDOWS:
                raise
            time.sleep(_DELAY)
    return call()


def replace_with_retry(src, dst):
    _retry(lambda: os.replace(src, dst))


def unlink_with_retry(path):
    """Remove the file at the Path `path`; a missing file is no error."""
    _retry(lambda: path.unlink(missing_ok=True))


def read_with_retry(path):
    """The UTF-8 text of the file at the Path `path`."""
    return _retry(lambda: path.read_text(encoding="utf-8"))
