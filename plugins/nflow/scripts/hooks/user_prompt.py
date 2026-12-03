#!/usr/bin/env python3
"""UserPromptSubmit: keep what the user typed as a `prompt` event of the key the session's record
names, so a typed intent (a correction, a revise, an approve) survives even when no question tool fired.
A message from an agent or another session reaches this hook as a prompt too; it is not typed, so it is skipped.
A session without a record is not in the nflow mode: nothing is written anywhere. Hook JSON on stdin.
An unexpected failure exits 1 with one stderr line. It never exits 2.
"""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from utils import entry, journal, keys

NOT_TYPED = ("<agent-message ", "<cross-session-message ", "Another Claude session sent a message:")


def prompt_fields(data):
    """{prompt_id, text[, truncated]} of the payload's prompt, cut to journal.PROMPT_MAX characters."""
    text = data["prompt"]
    fields = {"prompt_id": data["prompt_id"] if isinstance(data.get("prompt_id"), str) else "",
              "text": text[:journal.PROMPT_MAX]}
    if len(text) > journal.PROMPT_MAX:
        fields["truncated"] = True
    return fields


def user_prompt(data):
    session_id, cwd = data.get("session_id"), data.get("cwd")
    if not isinstance(session_id, str) or not session_id or not isinstance(data.get("prompt"), str):
        return
    if data["prompt"].lstrip().startswith(NOT_TYPED):
        return
    found = keys.marker(session_id)
    if found is None:
        return
    key, skill = found
    cwd = cwd if isinstance(cwd, str) else ""
    by = journal.actor("user_prompt.py", session=session_id, cwd=cwd, pid=None)
    fields = prompt_fields(data)
    with journal.locked(key) as d:
        state = journal.replay(key)
        journal.write(d, {"event": "prompt", "id": journal.next_prompt_id(state), **fields, "by": by,
                          **journal.stamp(state, skill)})


def handle(data):
    if data.get("hook_event_name") == "UserPromptSubmit":
        user_prompt(data)
    return None


if __name__ == "__main__":
    entry.hook(handle)
