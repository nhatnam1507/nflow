"""Where nflow plans live: <NFLOW_HOME>/<key>/ (NFLOW_HOME defaults to ~/.nflow)."""
import json
import os
import re
from pathlib import Path

from utils.errors import NflowError

_WINDOWS = os.name == "nt"
KEY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
RESERVED = ("worktrees",)  # <NFLOW_HOME>/worktrees is the shared worktree root
ARCHIVE = re.compile(r"^prd-p(\d+)\.md$")
OLD_FILE = re.compile(r"^(?:prd-v\d+\.md|journal-v\d+\.jsonl)$")
OLD_DIR = re.compile(r"^slices(?:-v\d+)?$")


def expand_user(path, strict=False):
    """path with a leading ~ or ~name expanded; a ~name without a home folder (~- too) stays unchanged,
    or raises RuntimeError when strict. Python on Windows guesses a folder next to the user's own for it."""
    user = re.match(r"~[^/\\]+", path) if _WINDOWS else None
    unknown = user and not os.path.isdir(os.path.expanduser(user[0]))
    expanded = path if unknown else os.path.expanduser(path)
    if strict and expanded.startswith("~"):
        raise RuntimeError(f"no home folder for {path}")
    return expanded


def windows_path(path):
    """path with / as the separator and a leading /c/ (Git Bash) read as C:/."""
    network = "/" if path.startswith("\\\\") else ""  # \\server\share keeps both separators
    path = network + re.sub(r"\\+", "/", path)
    return re.sub(r"^/([A-Za-z])/", lambda m: m.group(1).upper() + ":/", path)


def tool_path(file_path):
    """The resolved Path of a tool call's file_path."""
    return Path(windows_path(file_path) if _WINDOWS else file_path).expanduser().resolve()


def home():
    env = os.environ.get("NFLOW_HOME")
    return (Path(env).expanduser() if env else Path.home() / ".nflow").resolve()


def script_command(script):
    """The Bash command that runs the script at the Path `script`: quoted, and with / on every platform."""
    return f'python3 "{script.as_posix()}"'


def key_dir(key):
    if key in RESERVED:
        raise NflowError("invalid_argument", f"invalid key {key!r}: {key!r} is reserved for the worktree root")
    if not KEY.match(key):
        raise NflowError("invalid_argument", f"invalid key {key!r}: must match {KEY.pattern}")
    return home() / key


def archive_names(d):
    """Names of the prd-p<N>.md archives in d."""
    return sorted(f.name for f in d.iterdir() if f.is_file() and ARCHIVE.match(f.name))


def _journal_without_phase(path):
    """True when the first complete JSON-object line of journal.jsonl has no phase key. A 1.x journal has
    none on any line and every 2.0.0 writer stamps one, so the first object decides; the hooks call this
    on every tool call, so the rest of the file is not read."""
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if isinstance(event, dict):
                    return "phase" not in event
    except (OSError, UnicodeDecodeError):
        return False
    return False


def old_layout(key_dir):
    """Reason string when key_dir holds the old nflow layout, else None."""
    if not key_dir.is_dir():
        return None
    for f in sorted(key_dir.iterdir()):
        if f.is_dir() and OLD_DIR.match(f.name):
            return f"has a {f.name} dir"
        if f.is_file() and (f.name in ("plan.md", "tasks.md") or OLD_FILE.match(f.name)):
            return f"has {f.name}"
    if _journal_without_phase(key_dir / "journal.jsonl"):
        return "has journal.jsonl events without a phase"
    return None


def require_new_layout(key):
    d = key_dir(key)
    reason = old_layout(d)
    if reason:
        raise NflowError("old_layout", f"old nflow layout in {d}: {reason}",
                        hint="finish this key with the plugin 1.x it was made with")
