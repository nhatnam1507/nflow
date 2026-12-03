#!/usr/bin/env python3
"""PostToolUse Write|Edit: validate a prd.md or tasks/T<n>.md that was just written.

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
import validate_prd
import validate_task

TASK_FILE = re.compile(r"^T\d+\.md$")


def check(tool_input):
    file_path = tool_input.get("file_path") or ""
    if not file_path:
        return
    p = pathlib.Path(file_path).expanduser().resolve()
    if validate_prd.is_prd_path(p):
        errs = validate_prd.validate(p, "design")
        if errs:
            raise Block("invalid_prd", f"prd.md validation failed ({file_path}). Fix before continuing:\n- "
                        + "\n- ".join(errs))
    elif (TASK_FILE.match(p.name) and p.parent.name == "tasks"
          and p.parent.parent.parent == paths.home()):
        prd = p.parent.parent / "prd.md"
        if not prd.is_file():
            raise Block("prd_missing", f"write prd.md before tasks ({prd} is missing)")
        errs = validate_task.validate(prd, p)
        if errs:
            raise Block("invalid_task", f"task validation failed ({file_path}). Fix before continuing:\n- "
                        + "\n- ".join(errs))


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
