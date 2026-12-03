#!/usr/bin/env python3
"""PostToolUse of AskUserQuestion. Journals every answered question as a user `decision` event
(question, option labels, the answer exactly as given) on the key of the session's worker record (utils/roles.py). Hook JSON on
stdin. A session without one is not in the nflow mode: nothing is written.
An unexpected failure exits 1 with one stderr line. It never exits 2.
"""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from utils import entry, journal, keys


def option_labels(question):
    options = question.get("options")
    if not isinstance(options, list):
        return []
    return [o["label"] for o in options if isinstance(o, dict) and isinstance(o.get("label"), str)]


def answered(data):
    """[(question text, option labels, answer)] of the payload's questions that have a non-empty answer."""
    answers = (data.get("tool_response") or {}).get("answers")
    questions = (data.get("tool_input") or {}).get("questions")
    if not isinstance(answers, dict) or not isinstance(questions, list):
        return []
    found = []
    for q in questions:
        text = q.get("question") if isinstance(q, dict) else None
        answer = answers.get(text) if isinstance(text, str) else None
        if text and isinstance(answer, str) and answer:
            found.append((text, option_labels(q), answer))
    return found


def ask_decision(data):
    session_id, cwd = data.get("session_id"), data.get("cwd")
    questions = answered(data)
    if not questions:
        return
    found = keys.marker(session_id)
    if found is None:
        return
    key, skill = found
    by = journal.actor("ask_decision.py", session=session_id, cwd=cwd, pid=None)
    prompt_id = data.get("prompt_id")
    with journal.locked(key) as d:
        state = journal.replay(key)
        prompt = next((p["id"] for p in state["log"]["prompt"] if prompt_id and p.get("prompt_id") == prompt_id), None)
        for question, options, chosen in questions:
            event = {"event": "decision", "id": journal.next_decision_id(state), "who": "user",
                     "question": question, "options": options, "chosen": chosen, "by": by,
                     **journal.stamp(state, skill)}
            if prompt:
                event["prompt"] = prompt
            try:
                journal.write(d, event)
            except ValueError:
                continue
            state["log"]["decision"].append(event)


def handle(data):
    if data.get("tool_name") == "AskUserQuestion":
        ask_decision(data)
    return None


if __name__ == "__main__":
    entry.hook(handle)
