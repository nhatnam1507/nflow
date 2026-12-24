#!/usr/bin/env python3
"""PreToolUse Write|Edit: block nflow prds, tasks and archives written outside <NFLOW_HOME>/<key>/.

Hook JSON on stdin. Acts only in the nflow mode (the payload's session_id has a worker record of the session, see
utils/roles.py), also inside a subagent; without one, or with one that cannot be read, it
does nothing. A deliberate block prints "[<code>] <message>" to stderr and exits 2.
An unexpected failure exits 1 with one stderr line.
"""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import re

from utils import entry, keys, paths
from utils.errors import Block

TASK_FILE = re.compile(r"^T\d+\.md$")


def check(tool_input):
    file_path = tool_input.get("file_path") or ""
    if not file_path:
        return
    p = pathlib.Path(file_path).expanduser().resolve()
    home = paths.home()
    scripts_dir = pathlib.Path(__file__).resolve().parents[1]
    misplaced = p.parent.parent != home and (p.name == "prd.md" or paths.ARCHIVE.match(p.name))
    misplaced_task = (TASK_FILE.match(p.name) and p.parent.name == "tasks"
                      and p.parent.parent.parent != home)
    if misplaced or misplaced_task:
        raise Block("misplaced_plan",
                    f"nflow prds, tasks and archives live in {home}/<key>/, not {p}. Get the dir with: "
                    f'{paths.script_command(scripts_dir / "plans" / "init.py")} <key>')


def handle(data):
    session_id = data.get("session_id")
    try:
        in_mode = keys.resolve(session_id) is not None
    except Exception:
        in_mode = False  # an unreadable record counts as none
    if not in_mode:
        return None
    check(data.get("tool_input") or {})
    return None


if __name__ == "__main__":
    entry.hook(handle)
