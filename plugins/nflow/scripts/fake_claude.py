#!/usr/bin/env python3
"""Test helper: write a fake `claude` executable so no test or eval runs the real binary.

CLI:
  fake_claude.py <directory>
      write <directory>/claude (claude.cmd on Windows) and print its absolute path. Point NFLOW_CLAUDE at it.
Exit 0: the path on stdout. Exit 2: usage.

The fake keeps its state in its own directory: agents.json (what `agents --json --all` prints), calls.log (one
line per call, the arguments joined by spaces). `agents --json --all` prints every item; `agents --json` prints
only the items whose pid is not null (the active sessions). Switch files make a command fail: agents_fail
(agents), stop_fail (stop), respawn_fail (respawn), bg_fail (--bg, only when its stripped text is non-empty and
is a substring of the prompt).
`respawn <id>` gives the item with that id pid 6000 + the number of earlier respawn calls and status "idle"
(no turn starts); an unknown id exits 1.
A session that is still starting: an agents.json item with startingReads: n prints without pid, status and
startingReads for the next n `agents --json` calls (with or without --all). The file bg_starting (an integer)
makes --bg store its new item with that startingReads.
"""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import atexit
import json
import os
import shutil
import tempfile
from pathlib import Path

from utils import entry
from utils.errors import NflowError

# The name of the file to run in a fake's directory.
FILE_NAME = "claude.cmd" if os.name == "nt" else "claude"

FAKE_SOURCE = r'''
import json
import os
import sys
import time

if os.name == "nt":
    import msvcrt
else:
    import fcntl

# State lives beside the binary unless FAKE_CLAUDE_DIR names another directory.
D = os.environ.get("FAKE_CLAUDE_DIR") or os.path.dirname(os.path.abspath(__file__))
args = sys.argv[1:]


def path(name):
    return os.path.join(D, name)


# One call at a time: parallel `--bg` calls count calls.log and rewrite agents.json.
lock = open(path(".lock"), "a")
if os.name == "nt":
    lock.seek(0)
    while True:
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            break
        except OSError:
            time.sleep(0.05)
else:
    fcntl.flock(lock, fcntl.LOCK_EX)


def load():
    with open(path("agents.json")) as f:
        return json.load(f)


def save(items):
    with open(path("agents.json"), "w") as f:
        json.dump(items, f)


def remove(short_id):
    save([i for i in load() if i.get("id") != short_id])


with open(path("calls.log"), "a") as f:
    f.write(" ".join(args) + "\n")

if args in (["agents", "--json"], ["agents", "--json", "--all"]):
    every = "--all" in args
    if os.path.exists(path("agents_fail")):
        sys.stderr.write("fake: agents failed\n")
        sys.exit(1)
    with open(path("agents.json")) as f:
        text = f.read()
    try:
        items = json.loads(text)
    except ValueError:
        items = None
    if not isinstance(items, list):
        sys.stdout.write(text)
        sys.exit(0)
    # An item with startingReads: n is a session still starting: the next n calls print it without pid and status.
    starting = any(
        isinstance(i, dict) and isinstance(i.get("startingReads"), int) and i["startingReads"] > 0 for i in items)
    if not starting and every:
        sys.stdout.write(text)
        sys.exit(0)
    shown = []
    for i in items:
        if isinstance(i, dict) and "startingReads" in i:
            i = {k: v for k, v in i.items() if k != "startingReads"
                 and not (k in ("pid", "status") and i["startingReads"] > 0)}
        shown.append(i)
    if not every:
        shown = [i for i in shown if isinstance(i, dict) and i.get("pid") is not None]
    sys.stdout.write(json.dumps(shown))
    if not starting:
        sys.exit(0)
    for i in items:
        if isinstance(i, dict) and isinstance(i.get("startingReads"), int) and i["startingReads"] > 0:
            i["startingReads"] -= 1
            if i["startingReads"] == 0:
                del i["startingReads"]
    save(items)
    sys.exit(0)

if args[:1] == ["--bg"] and len(args) >= 4 and args[1] == "-n":
    name, prompt = args[2], args[3]
    needle = ""
    if os.path.exists(path("bg_fail")):
        with open(path("bg_fail")) as f:
            needle = f.read().strip()
    if needle and needle in prompt:
        sys.stderr.write("Workspace not trusted. Run claude in %s once and accept the trust prompt, then retry.\n" % os.getcwd())
        sys.exit(1)
    with open(path("calls.log")) as f:
        n = sum(1 for line in f if line.startswith("--bg "))
    short_id = "bg%d" % n
    items = load()
    item = {"pid": 5000 + n, "cwd": os.getcwd(), "kind": "background", "sessionId": "sess-" + short_id,
            "name": name, "status": "busy", "startedAt": 1700000000000 + n, "id": short_id}
    starting = 0
    if os.path.exists(path("bg_starting")):
        with open(path("bg_starting")) as f:
            starting = int(f.read().strip())
    if starting > 0:
        item["startingReads"] = starting
    items.append(item)
    save(items)
    sys.stdout.buffer.write(("backgrounded · %s · %s\n" % (short_id, name)).encode("utf-8"))
    sys.stdout.flush()
    sys.exit(0)

if args[:1] == ["respawn"]:
    if os.path.exists(path("respawn_fail")):
        sys.stderr.write("fake: respawn failed\n")
        sys.exit(1)
    with open(path("calls.log")) as f:
        earlier = sum(1 for line in f if line.startswith("respawn ")) - 1
    items = load()
    item = next((i for i in items if len(args) > 1 and i.get("id") == args[1]), None)
    if item is None:
        sys.stderr.write("fake: unknown session\n")
        sys.exit(1)
    item["pid"] = 6000 + earlier
    item["status"] = "idle"
    item["state"] = "idle"
    save(items)
    sys.exit(0)

if args[:1] == ["stop"]:
    if os.path.exists(path("stop_fail")):
        sys.stderr.write("fake: stop failed\n")
        sys.exit(1)
    remove(args[1] if len(args) > 1 else None)
    sys.exit(0)

if args[:1] == ["rm"]:
    remove(args[1] if len(args) > 1 else None)
    sys.exit(0)

sys.stderr.write("fake: unknown command\n")
sys.exit(2)
'''


def executable(path: Path, source: str) -> Path:
    """Make the Python `source` runnable as `path` (no suffix); return the file to run."""
    if os.name == "nt":
        script = path.with_name(path.name + ".py")
        script.write_text(source, encoding="utf-8")
        command = path.with_name(path.name + ".cmd")
        command.write_text(f'@"{sys.executable}" "{script}" %*\n', encoding="utf-8")
        return command
    path.write_text("#!/usr/bin/env python3\n" + source, encoding="utf-8")
    path.chmod(0o755)
    return path


def write(directory):
    """Create the fake in <directory> (and agents.json, calls.log when missing); return the path of the file to run."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    fake = executable(directory / "claude", FAKE_SOURCE)
    if not (directory / "agents.json").exists():
        (directory / "agents.json").write_text("[]")
    if not (directory / "calls.log").exists():
        (directory / "calls.log").write_text("")
    return os.path.abspath(fake)


_shared = None


def _shared_binary():
    """One fake binary per process: the first run of a freshly written executable is slow on macOS.
    Its directory holds no state, so a test that forgets FAKE_CLAUDE_DIR fails instead of sharing state."""
    global _shared
    if _shared is None:
        directory = tempfile.mkdtemp()
        atexit.register(shutil.rmtree, directory, ignore_errors=True)
        _shared = os.path.abspath(executable(Path(directory) / "claude", FAKE_SOURCE))
    return _shared


def env(directory):
    """The environment that points the code under test at the shared fake with `directory` as its state."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    if not (directory / "agents.json").exists():
        (directory / "agents.json").write_text("[]")
    if not (directory / "calls.log").exists():
        (directory / "calls.log").write_text("")
    return {"NFLOW_CLAUDE": _shared_binary(), "FAKE_CLAUDE_DIR": str(directory)}


def set_agents(directory, items):
    with open(Path(directory) / "agents.json", "w") as f:
        json.dump(items, f)


def calls(directory):
    return (Path(directory) / "calls.log").read_text().splitlines()


def agent(session_id, cwd, kind="interactive", status="idle", pid=7000, name="s", started_at=1000, short_id=None,
          starting_reads=0):
    item = {"pid": pid, "cwd": str(cwd), "kind": kind, "sessionId": session_id, "name": name,
            "status": status if pid is not None else None, "startedAt": started_at}
    if starting_reads > 0:
        item["startingReads"] = starting_reads
    if kind == "background":
        item["id"] = short_id or "b-" + session_id
        item["state"] = "idle" if pid is not None else "stopped"
    return item


def main(argv):
    if len(argv) != 1:
        raise NflowError("usage", "usage: fake_claude.py <directory>")
    return write(argv[0])


if __name__ == "__main__":
    entry.cli(main)
