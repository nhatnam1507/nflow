"""Cross-platform exclusive file locks for the trace and journal lock files."""
import contextlib

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None

try:
    import msvcrt
except ImportError:  # POSIX
    msvcrt = None


@contextlib.contextmanager
def exclusive(handle, blocking=True):
    """Hold an exclusive lock on an open file handle.

    Raises BlockingIOError when blocking is false and another holder has the lock.
    """
    if fcntl is not None:
        mode = fcntl.LOCK_EX if blocking else fcntl.LOCK_EX | fcntl.LOCK_NB
        fcntl.flock(handle, mode)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)
        return
    if msvcrt is None:
        raise RuntimeError("no file locking module is available on this platform")
    handle.seek(0)
    mode = msvcrt.LK_LOCK if blocking else msvcrt.LK_NBLCK
    try:
        msvcrt.locking(handle.fileno(), mode, 1)
    except OSError as exc:
        raise BlockingIOError("file is locked") from exc
    try:
        yield
    finally:
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
