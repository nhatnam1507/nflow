"""The only place that runs the `claude` binary: list sessions, start a background session, respawn, stop and remove one.

NFLOW_CLAUDE names the binary to run (tests point it at fake_claude.py's fake); it defaults to `claude`.
A failed binary, a missing binary or a listing that is not a JSON list is NflowError("claude_failed").
"""
import json
import ntpath
import os
import re
import shutil
import subprocess
import time

from utils import identity, trace
from utils.errors import NflowError

# claude --bg refuses a directory the user never trusted with this text; the only place nflow reads it.
UNTRUSTED = "Workspace not trusted"
# A background session is listed without a pid for about 0.5 seconds after `claude --bg`.
POLL_SECONDS = 0.5
START_SECONDS = 30
BACKGROUNDED = re.compile(r"backgrounded\s*·\s*(\S+)\s*·")
_WINDOWS = os.name == "nt"


def binary():
    return os.environ.get("NFLOW_CLAUDE") or "claude"


def _on_path(name):
    """The file that the bare command `name` starts on Windows, from PATH alone. Windows and shutil.which look in
    the current folder first, where a repository could hold its own claude.cmd; which does so
    even with a path argument."""
    suffixes = [s.lower() for s in os.environ.get("PATHEXT", ".COM;.EXE;.BAT;.CMD").split(";") if s]
    names = [name] if os.path.splitext(name)[1].lower() in suffixes else [name + s for s in suffixes]
    folders = [folder.strip('"') for folder in os.environ.get("PATH", "").split(os.pathsep)]
    for file in (os.path.join(folder, n) for folder in folders if os.path.isabs(folder) for n in names):
        if os.path.isfile(file):
            return file
    raise NflowError("claude_failed", f"{name} is not on PATH")


def _trace(args, exit, stderr, start):
    if trace.current() is None:
        return
    try:
        ms = int(round((time.monotonic() - start) * 1000))
        trace.claude(identity.me()["session"], args, exit, stderr, ms)
    except Exception:
        pass


def _run(args, cwd=None):
    start = time.monotonic()
    program = binary()
    if _WINDOWS:
        # Windows process creation does not find a `claude.cmd` shim by its bare name.
        program = (shutil.which(program) or program) if ntpath.dirname(program) else _on_path(program)
    try:
        done = subprocess.run([program, *args], capture_output=True, text=True, encoding="utf-8", cwd=cwd)
    except OSError as e:
        _trace(args, None, str(e), start)
        raise NflowError("claude_failed", str(e))
    _trace(args, done.returncode, done.stderr, start)
    if done.returncode != 0:
        raise NflowError("claude_failed", done.stderr.strip() or done.stdout.strip() or f"claude exited {done.returncode}")
    return done.stdout


def agents():
    """The object rows of one `claude agents --json --all`, untouched. Callers read the keys they need with .get."""
    out = _run(["agents", "--json", "--all"])
    try:
        items = json.loads(out)
    except ValueError:
        raise NflowError("claude_failed", "claude agents --json --all: output is not JSON")
    if not isinstance(items, list):
        raise NflowError("claude_failed", "claude agents --json --all: output is not a list")
    return [i for i in items if isinstance(i, dict)]


def background(cwd, name, prompt, on_id=None):
    """Start `prompt` as a background session in `cwd`.

    Calls on_id(id) as soon as the id is known. Returns {"id", "pid"}; pid is None when the session shows no pid
    within START_SECONDS or the listing fails. The session is left running in that case."""
    try:
        out = _run(["--bg", "-n", name, prompt], cwd=cwd)
    except NflowError as e:
        if UNTRUSTED in e.message:
            raise NflowError("claude_failed", e.message,
                             hint=f"run claude once in {cwd} and accept the trust prompt, then start the workspace again")
        raise
    found = BACKGROUNDED.search(out)
    if not found:
        raise NflowError("claude_failed", f"claude --bg: no 'backgrounded' line in output: {out.strip()!r}")
    id = found.group(1)
    if on_id:
        on_id(id)
    deadline = time.monotonic() + START_SECONDS
    while True:
        try:
            items = agents()
        except NflowError:
            return {"id": id, "pid": None}
        own = next((i for i in items if i.get("kind") == "background" and i.get("id") == id), None)
        if own is not None and own.get("pid") is not None:
            return {"id": id, "pid": own["pid"]}
        if time.monotonic() >= deadline:
            return {"id": id, "pid": None}
        time.sleep(POLL_SECONDS)


def respawn(id):
    _run(["respawn", id])


def stop(id):
    _run(["stop", id])


def rm(id):
    _run(["rm", id])
