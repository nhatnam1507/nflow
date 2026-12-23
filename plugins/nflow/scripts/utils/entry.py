"""The only top-level catcher of the nflow scripts: cli, hook and inject run a script's main function, turn
what it raises into output and an exit code, and log bugs (code `internal`) to <NFLOW_HOME>/errors.jsonl."""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import json
import os
import re
import time
from datetime import datetime, timezone

from utils import errors, identity, paths, trace

_SCRIPTS_DIR = pathlib.Path(__file__).resolve().parents[1]
_WINDOWS = os.name == "nt"
_DRIVE_PATH = re.compile(r"[A-Za-z]:\\")


def _script():
    return os.path.basename(sys.argv[0])


def _bug(e):
    """'<ExceptionType>: <message>' on one line."""
    return f"{type(e).__name__}: {e}".replace("\n", "; ")


def _utf8_output():
    """Windows writes piped output with the ANSI code page, which cannot hold every character."""
    if not _WINDOWS:
        return
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace", newline="\n")


def _slashes(value):
    """On Windows, write drive paths with '/': Bash drops the backslashes of a copied path."""
    if not _WINDOWS:
        return value
    if isinstance(value, dict):
        return {k: _slashes(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_slashes(v) for v in value]
    if isinstance(value, str) and _DRIVE_PATH.match(value) and "\n" not in value and "\r" not in value:
        return value.replace("\\", "/")
    return value


def json_line(value):
    """One JSON line of output. A script that builds its own lines uses this, so their paths are converted."""
    return json.dumps(_slashes(value))


def _emit(value):
    """Print a dict or list as one JSON line, a str as is, nothing for None."""
    if isinstance(value, (dict, list)):
        print(json_line(value))
    elif value is not None:
        print(_slashes(value))


def log_error(family, code, message, session=None):
    """Append one line to <NFLOW_HOME>/errors.jsonl. Best effort: it never raises."""
    try:
        home = paths.home()
        home.mkdir(parents=True, exist_ok=True)
        line = {"ts": datetime.now(timezone.utc).isoformat(), "script": _script(), "family": family,
                "code": code, "message": message,
                "session": session or identity.me()["session"] or None,
                "cwd": os.getcwd()}
        with open(home / "errors.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(line) + "\n")
    except Exception:
        pass


def _script_path():
    """sys.argv[0] relative to the scripts/ directory, or its basename when it is not under it."""
    try:
        return pathlib.Path(sys.argv[0]).resolve().relative_to(_SCRIPTS_DIR).as_posix()
    except (ValueError, OSError):
        return os.path.basename(sys.argv[0])


def _cwd():
    try:
        return os.getcwd()
    except OSError:
        return None


def _session():
    try:
        return identity.me()["session"] or None
    except Exception:
        return None


def _begin(args, session):
    """Find the key of this run and make it the current trace key."""
    key = trace.find_key(args, session)
    trace.set_key(key)
    return key


def _decision(value):
    """The trace decision of what a hook handler returned."""
    if isinstance(value, dict):
        if value.get("decision") == "block":
            return "block"
        out = value.get("hookSpecificOutput")
        if isinstance(out, dict) and out.get("permissionDecision") in ("ask", "deny"):
            return out["permissionDecision"]
    return "allow"


def _trace(key, session, family, exit_code, code, start, args, **hook_fields):
    """Write the run line (searching for the key again when none was found) and clear the current key.
    Best effort: it never raises."""
    try:
        if key is None:
            key = trace.find_key(args, session)
        if key is not None:
            trace.run(key, session, _script_path(), family, exit_code, code,
                      int((time.monotonic() - start) * 1000), _cwd(), args=args, **hook_fields)
    except Exception:
        pass
    finally:
        trace.set_key(None)


def cli(run):
    """Run `run(argv)`: ok 0 with its result on stdout, a known refusal 1 (usage 2), a bug 3."""
    _utf8_output()
    start = time.monotonic()
    args = sys.argv[1:]
    session = _session()
    key = _begin(args, session)
    exit_code, code = 1, None  # what an exception the wrapper does not catch leaves
    try:
        try:
            _emit(run(args))
            exit_code = 0
        except errors.NflowError as e:
            _emit(e.result)
            for line in e.message.splitlines():
                print(f"error[{e.code}]: {line}", file=sys.stderr)
            if e.hint:
                print(f"hint: {e.hint}", file=sys.stderr)
            exit_code, code = (2 if e.code == "usage" else 1), e.code
        except Exception as e:
            print(f"error[internal]: {_bug(e)}", file=sys.stderr)
            log_error("cli", "internal", _bug(e))
            exit_code, code = 3, "internal"
    finally:
        _trace(key, session, "cli", exit_code, code, start, args)
    if exit_code:
        sys.exit(exit_code)


def hook(handler, block="stderr"):
    """Run `handler(payload)` on the JSON object read from stdin. A Block refuses the tool call: exit 2
    with the reason on stderr, or a deny decision on stdout. A bug exits 1 with one stderr line."""
    _utf8_output()
    start = time.monotonic()
    payload = None
    session = None
    key = None
    exit_code, code, decision = 1, None, "error"
    try:
        try:
            # Claude Code sends UTF-8; sys.stdin would decode it with the locale's code page.
            payload = json.loads(sys.stdin.buffer.read().decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("hook input is not a JSON object")
            session = payload.get("session_id")
            key = _begin([], session)
            result = handler(payload)
            _emit(result)
            exit_code, decision = 0, _decision(result)
        except errors.Block as e:
            reason = f"[{e.code}] {e.message}"
            if block == "deny":
                print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                                          "permissionDecision": "deny",
                                                          "permissionDecisionReason": reason}}))
                exit_code, code, decision = 0, e.code, "deny"
            else:
                print(reason, file=sys.stderr)
                exit_code, code, decision = 2, e.code, "block"
        except Exception as e:
            print(f"nflow {_script()}: [internal] {_bug(e)}", file=sys.stderr)
            session = payload.get("session_id") if isinstance(payload, dict) else None
            log_error("hook", "internal", _bug(e), session=session)
            exit_code, code, decision = 1, "internal", "error"
    finally:
        fields = payload if isinstance(payload, dict) else {}
        _trace(key, session, "hook", exit_code, code, start, [], event=fields.get("hook_event_name"),
               tool=fields.get("tool_name"), decision=decision)
    if exit_code:
        sys.exit(exit_code)


def inject(run):
    """Run `run(argv)` and print one JSON line, always exit 0: its dict, or {"error": {code, message, hint}}."""
    _utf8_output()
    start = time.monotonic()
    args = sys.argv[1:]
    session = _session()
    key = _begin(args, session)
    exit_code, code = 1, None  # what an exception the wrapper does not catch leaves
    try:
        try:
            print(json_line(run(args)))
            exit_code = 0
        except errors.NflowError as e:
            print(json_line({"error": {"code": e.code, "message": e.message, "hint": e.hint}}))
            exit_code, code = 0, e.code
        except Exception as e:
            print(json_line({"error": {"code": "internal", "message": _bug(e), "hint": None}}))
            log_error("inject", "internal", _bug(e))
            exit_code, code = 0, "internal"
    finally:
        _trace(key, session, "inject", exit_code, code, start, args)
