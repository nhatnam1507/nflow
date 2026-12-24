"""<NFLOW_HOME>/<key>/trace.jsonl and trace.1.jsonl: the trace of a key. The only writer of those files.

One JSON line per script run (`run`) and per `claude` call (`claude`). When trace.jsonl reaches MAX_BYTES it
becomes trace.1.jsonl (an older trace.1.jsonl is replaced) and a new trace.jsonl starts. Rotation and append
run under an exclusive lock on `.trace.lock` taken through `utils/filelock.py`, which is not the journal lock.
Tracing is best effort: no function here fails, and a line is dropped when it cannot be written.
"""
import json
from datetime import datetime

from utils import filelock, paths, roles

MAX_BYTES = 1048576
ARG_CHARS = 200
STDERR_CHARS = 500

_key = None


def set_key(key):
    global _key
    _key = key


def current():
    return _key


def _now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def write(key, line):
    try:
        if key is None:
            return
        d = paths.key_dir(key)
        if not d.is_dir():
            return
        text = json.dumps(line) + "\n"
        with filelock.exclusive(d / ".trace.lock"):
            live = d / "trace.jsonl"
            if live.exists() and live.stat().st_size >= MAX_BYTES:
                filelock.replace_with_retry(live, d / "trace.1.jsonl")
            with open(live, "a", encoding="utf-8") as f:
                f.write(text)
    except Exception:
        pass


def _cut(args):
    return [str(item)[:ARG_CHARS] for item in args or []]


def run(key, session, script, family, exit, code, ms, cwd, args=None, event=None, tool=None, decision=None):
    try:
        line = {"v": 1, "ts": _now(), "kind": "run", "session": session, "script": script, "family": family,
                "exit": exit, "code": code, "ms": ms, "cwd": cwd}
        if family == "hook":
            line.update(event=event, tool=tool, decision=decision)
        else:
            line["args"] = _cut(args)
        write(key, line)
    except Exception:
        pass


def claude(session, args, exit, stderr, ms):
    try:
        line = {"v": 1, "ts": _now(), "kind": "claude", "session": session, "args": _cut(args),
                "exit": exit, "stderr": (stderr or "").strip()[:STDERR_CHARS], "ms": ms}
        write(current(), line)
    except Exception:
        pass


def _has_plan(key):
    d = paths.key_dir(key)
    return d.is_dir() and ((d / "journal.jsonl").is_file() or (d / "prd.md").is_file())


def find_key(args, session_id):
    try:
        for item in args or []:
            try:
                if isinstance(item, str) and _has_plan(item):
                    return item
            except Exception:
                continue
        held = roles.mode(session_id)
        if held is not None:
            return held[0]
        led = roles.led(session_id)
        if len(led) == 1:
            return led[0]
    except Exception:
        pass
    return None
