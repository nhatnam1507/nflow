"""Tests for utils/journal.py. Run from plugins/nflow/scripts: python3 -m unittest"""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import journal_fixtures as jf
from utils import identity, journal, paths, workspaces
from utils.errors import NflowError

UTILS = Path(__file__).resolve().parent / "utils"
KEY = "KEY-1"
SHA = "a" * 40
WS = {"name": "W1", "repo": "calc", "branch": "feat/x", "base": "main"}


def event(name, **fields):
    return {"event": name, "phase": 1, "stage": "build", "by": jf.by(), **fields}


VALID = {
    "task": event("task", task="T1", kind="planned", after=["T2", "P1.draft"], title="t", workspace=WS,
                  fixes=["T3"], evidence="e", thread="th"),
    "status": event("status", task="T1", status="done", note="n", evidence="e", decision="D1", cascade=False),
    "review": event("review", task="T1", verdict="PASS", note="n"),
    "worktree": event("worktree", stage="plan", workspace="W1", action="created", path="/p"),
    "decision": event("decision", id="D1", who="agent", question="q", chosen="c", why="w", evidence="e",
                      options=["a", "b"], tasks=["T1"], supersedes="D2", prompt="U1", thread="th"),
    "prompt": event("prompt", id="U1", prompt_id="abc", text="hi", truncated=False),
    "commit": event("commit", sha=SHA, tasks=["T1", "P1.verify.calc"]),
    "carried": event("carried", task="T1", workspace=WS),
    "phase_closed": event("phase_closed", outcome="done", note="n"),
    "workspace": event("workspace", stage="plan", action="kept", workspace=WS),
}


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        previous = os.environ.get("NFLOW_HOME")
        self.addCleanup(self.restore_home, previous)
        os.environ["NFLOW_HOME"] = str(Path(tmp.name) / "home")
        self.dir = paths.key_dir(KEY)
        self.dir.mkdir(parents=True)
        self.journal_path = self.dir / "journal.jsonl"

    @staticmethod
    def restore_home(previous):
        if previous is None:
            os.environ.pop("NFLOW_HOME", None)
        else:
            os.environ["NFLOW_HOME"] = previous


class ValidateTests(unittest.TestCase):
    def test_valid_events(self):
        for kind, ev in VALID.items():
            with self.subTest(kind=kind):
                journal.validate(ev)
        journal.validate({**VALID["workspace"], "action": "dropped", "note": "n"})

    def test_bad_events(self):
        bad = [
            ("no phase", "task", {"phase": None}),
            ("bool phase", "task", {"phase": True}),
            ("string phase", "task", {"phase": "1"}),
            ("bad stage", "task", {"stage": "deploy"}),
            ("no stage", "task", {"stage": None}),
            ("unknown event", "task", {"event": "registered"}),
            ("by not dict", "task", {"by": "me"}),
            ("by empty via", "task", {"by": {"via": ""}}),
            ("by session int", "task", {"by": {"via": "x", "session": 1}}),
            ("by pid bool", "task", {"by": {"via": "x", "pid": True}}),
            ("by pid_started int", "task", {"by": {"via": "x", "pid_started": 5}}),
            ("task bad id", "task", {"task": "S1"}),
            ("task bad kind", "task", {"kind": "other"}),
            ("task after not list", "task", {"after": "T1"}),
            ("task bad after id", "task", {"after": ["x"]}),
            ("task empty title", "task", {"title": ""}),
            ("task workspace missing repo", "task", {"workspace": {"name": "W1", "branch": "b", "base": "m"}}),
            ("task fixes template id", "task", {"fixes": ["P1.draft"]}),
            ("task evidence int", "task", {"evidence": 1}),
            ("task thread int", "task", {"thread": 1}),
            ("status bad status", "status", {"status": "wip"}),
            ("status bad task", "status", {"task": "x"}),
            ("status note int", "status", {"note": 1}),
            ("status bad decision", "status", {"decision": "X1"}),
            ("status cascade str", "status", {"cascade": "yes"}),
            ("review bad verdict", "review", {"verdict": "OK"}),
            ("review note int", "review", {"note": 1}),
            ("worktree wrong stage", "worktree", {"stage": "build"}),
            ("worktree bad action", "worktree", {"action": "moved"}),
            ("worktree no path", "worktree", {"path": ""}),
            ("worktree no workspace", "worktree", {"workspace": ""}),
            ("decision bad id", "decision", {"id": "U1"}),
            ("decision bad who", "decision", {"who": "bot"}),
            ("decision no question", "decision", {"question": ""}),
            ("decision agent no why", "decision", {"why": ""}),
            ("decision agent no evidence", "decision", {"evidence": ""}),
            ("decision options not strings", "decision", {"options": [1]}),
            ("decision bad tasks", "decision", {"tasks": ["x"]}),
            ("decision bad supersedes", "decision", {"supersedes": "U1"}),
            ("decision bad prompt", "decision", {"prompt": "D1"}),
            ("decision thread int", "decision", {"thread": 1}),
            ("prompt bad id", "prompt", {"id": "D1"}),
            ("prompt prompt_id int", "prompt", {"prompt_id": 1}),
            ("prompt too long", "prompt", {"text": "x" * 2001}),
            ("prompt truncated str", "prompt", {"truncated": "no"}),
            ("commit short sha", "commit", {"sha": "abc"}),
            ("commit upper sha", "commit", {"sha": "A" * 40}),
            ("commit bad tasks", "commit", {"tasks": "T1"}),
            ("carried no workspace", "carried", {"workspace": None}),
            ("carried bad task", "carried", {"task": "x"}),
            ("phase_closed bad outcome", "phase_closed", {"outcome": "failed"}),
            ("phase_closed no note", "phase_closed", {"note": None}),
            ("workspace bad action", "workspace", {"action": "removed"}),
            ("workspace dropped no note", "workspace", {"action": "dropped"}),
            ("workspace dropped empty note", "workspace", {"action": "dropped", "note": ""}),
            ("workspace dropped note int", "workspace", {"action": "dropped", "note": 1}),
            ("workspace wrong stage", "workspace", {"stage": "build"}),
            ("workspace none", "workspace", {"workspace": None}),
            *((f"workspace missing {field}", "workspace",
               {"workspace": {k: v for k, v in WS.items() if k != field}}) for field in WS),
        ]
        for name, kind, change in bad:
            with self.subTest(name):
                ev = {**VALID[kind], **change}
                ev = {k: v for k, v in ev.items() if v is not None}
                with self.assertRaises(ValueError):
                    journal.validate(ev)

    def test_pid_started_is_a_string_or_null(self):
        for started in ("Mon Jan  1 00:00:00 2001", None):
            with self.subTest(started=started):
                journal.validate({**VALID["task"], "by": {"via": "x", "pid_started": started}})

    def test_user_decision_needs_no_why(self):
        ev = {k: v for k, v in VALID["decision"].items() if k not in ("why", "evidence")}
        journal.validate({**ev, "who": "user"})

    def test_prompt_text_limit_is_inclusive(self):
        journal.validate({**VALID["prompt"], "text": "x" * 2000})

    def test_malformed_event_is_a_plain_value_error(self):
        with self.assertRaises(ValueError) as raised:
            journal.validate({**VALID["task"], "stage": "deploy"})
        self.assertNotIsInstance(raised.exception, NflowError)


class ActorTests(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        os.environ.pop("CLAUDE_PID", None)
        os.environ["CLAUDE_CODE_SESSION_ID"] = "sess-a"

    def test_actor_from_identity(self):
        os.environ["CLAUDE_PID"] = str(os.getpid())
        self.assertEqual(journal.actor("claim"),
                         {"session": "sess-a", "pid": os.getpid(), "cwd": os.getcwd(), "via": "claim",
                          "pid_started": identity.process_started(os.getpid())})

    def test_actor_without_pid(self):
        by = journal.actor("claim")
        self.assertEqual((by["pid"], by["pid_started"]), (None, None))

    def test_fields_override(self):
        os.environ["CLAUDE_PID"] = str(os.getpid())
        by = journal.actor("hook", session="other", cwd="/c")
        self.assertEqual((by["session"], by["cwd"], by["via"]), ("other", "/c", "hook"))
        self.assertEqual(by["pid_started"], identity.process_started(os.getpid()))

    def test_pid_override_drops_pid_started(self):
        os.environ["CLAUDE_PID"] = str(os.getpid())
        by = journal.actor("hook", pid=None)
        self.assertEqual((by["pid"], by["pid_started"]), (None, None))
        by = journal.actor("hook", pid=7, pid_started="x")
        self.assertEqual((by["pid"], by["pid_started"]), (7, "x"))

    def test_session_pid_is_gone(self):
        self.assertFalse(hasattr(journal, "session_pid"))

    def test_claim_of_pid_started(self):
        for by, expected in (({"pid_started": "t"}, "t"), ({}, None), ({"pid_started": 5}, None),
                             ({"pid_started": None}, None)):
            with self.subTest(by=by):
                claim = journal.claim_of({"by": {"via": "x", **by}, "ts": "now"})
                self.assertEqual(claim["pid_started"], expected)
        self.assertEqual(set(journal.claim_of({})), {"session", "pid", "pid_started", "cwd", "ts"})

    def test_entry_reads_identity(self):
        self.assertNotIn("CLAUDE_CODE_SESSION_ID", (UTILS / "entry.py").read_text(encoding="utf-8"))

    def test_no_claude_pid_in_journal(self):
        self.assertNotIn("CLAUDE_PID", (UTILS / "journal.py").read_text(encoding="utf-8"))


class ReadEventsTests(Base):
    def test_invalid_json_line_is_journal_corrupt(self):
        self.journal_path.write_text("{bad\n" + json.dumps(VALID["task"]) + "\n", encoding="utf-8")
        with self.assertRaises(NflowError) as raised:
            journal.read_events(self.journal_path)
        self.assertEqual("journal_corrupt", raised.exception.code)
        self.assertRegex(str(raised.exception), r"line 1: invalid JSON")

    def test_non_object_line_is_journal_corrupt(self):
        self.journal_path.write_text("[1, 2]\n", encoding="utf-8")
        with self.assertRaises(NflowError) as raised:
            journal.read_events(self.journal_path)
        self.assertEqual("journal_corrupt", raised.exception.code)
        self.assertRegex(str(raised.exception), r"line 1: not a JSON object")


class WriteTests(Base):
    def test_write_after_a_whole_last_line_without_newline_keeps_it(self):
        jf.task(KEY, "T1")
        path = paths.key_dir(KEY) / "journal.jsonl"
        path.write_text(path.read_text(encoding="utf-8").rstrip("\n"), encoding="utf-8")
        jf.task(KEY, "T2")
        self.assertEqual(list(journal.replay(KEY)["tasks"]), ["T1", "T2"])

    def test_write_after_a_partial_last_line_keeps_the_journal_readable(self):
        jf.task(KEY, "T1")
        path = paths.key_dir(KEY) / "journal.jsonl"
        with open(path, "a", encoding="utf-8") as f:
            f.write('{"event": "status", "ta')  # a crash mid-append
        self.assertIn("T1", journal.replay(KEY)["tasks"])
        jf.status(KEY, "T1", "in_progress")
        self.assertEqual(journal.replay(KEY)["tasks"]["T1"]["status"], "in_progress")
        self.assertTrue(path.read_text(encoding="utf-8").endswith("\n"))

    def lines(self):
        return [json.loads(line) for line in self.journal_path.read_text(encoding="utf-8").splitlines()]

    def test_stamps_phase(self):
        jf.add(KEY, "prompt", stage="design", id="U1", prompt_id="p", text="a")
        jf.close_phase(KEY, 1)
        jf.add(KEY, "prompt", stage="design", id="U2", prompt_id="p", text="b")
        first, closed, last = self.lines()
        self.assertEqual((first["phase"], closed["phase"], last["phase"]), (1, 1, 2))
        self.assertIn("ts", first)

    def test_keeps_given_phase_and_ts(self):
        jf.add(KEY, "prompt", stage="design", id="U1", prompt_id="p", text="a", phase=3, ts="t0")
        self.assertEqual(self.lines()[0]["phase"], 3)
        self.assertEqual(self.lines()[0]["ts"], "t0")

    def test_requires_stage(self):
        with self.assertRaises(ValueError):
            journal.append(KEY, {"event": "prompt", "by": jf.by(), "id": "U1", "prompt_id": "p", "text": "a"})
        self.assertFalse(self.journal_path.exists())

    def test_invalid_event_not_written(self):
        with self.assertRaises(ValueError):
            jf.add(KEY, "status", stage="build", task="T1", status="wip")
        self.assertFalse(self.journal_path.exists())

    def test_two_phases_one_file(self):
        jf.task(KEY, "T1")
        jf.close_phase(KEY, 1)
        jf.task(KEY, "T2", phase=2)
        jf.close_phase(KEY, 2)
        files = sorted(p.name for p in self.dir.iterdir() if p.name != ".journal.lock")
        self.assertEqual(files, ["journal.jsonl"])
        lines = self.lines()
        self.assertEqual([e["phase"] for e in lines], [1, 1, 2, 2])
        for e in lines:
            self.assertIn(e["stage"], journal.STAGES)


class ReplayTests(Base):
    def test_empty(self):
        self.assertEqual(journal.replay(KEY), {"phase": 1, "tasks": {}, "worktrees": {}, "decisions": [],
                                               "commits": [], "closed": {}, "finished": False,
                                               "log": {"task": [], "decision": [], "prompt": []},
                                               "used_decisions": [], "workspaces": {}})

    def test_kept_workspaces_of_the_folded_phase(self):
        second = {**WS, "name": "W2", "branch": "feat/y"}
        third = {**WS, "name": "W3", "branch": "feat/z"}
        jf.workspace_event(KEY, "kept", WS, phase=1)
        jf.close_phase(KEY)
        jf.workspace_event(KEY, "kept", {**second, "extra": "x"})
        jf.workspace_event(KEY, "dropped", third, note="n")
        self.assertEqual(journal.replay(KEY)["workspaces"], {"W2": second})
        self.assertEqual(journal.replay(KEY, phase=1)["workspaces"], {"W1": WS})

    def test_registered_workspaces(self):
        def registered(phase):
            return journal.registered_workspaces(journal.events_of(KEY), phase)

        second = {"name": "W2", "repo": "calc", "branch": "feat/y", "base": "W1"}
        third = {"name": "W3", "repo": "other", "branch": "feat/z", "base": "main"}
        jf.task(KEY, "T1", workspace={**WS, "extra": "x"})
        jf.task(KEY, "T2", kind="followup", workspace=second)
        jf.task(KEY, "T3")
        jf.task(KEY, "P1.verify.W9", kind="template", stage="review",
                workspace={**WS, "name": "W9", "branch": "feat/v"})
        jf.add(KEY, "carried", task="T1", phase=2, stage="plan", workspace=third)
        self.assertEqual(registered(1), {})
        self.assertEqual(registered(2), {"W1": WS, "W2": second})
        self.assertEqual(registered(3), {"W1": WS, "W2": second, "W3": third})
        renamed = {**WS, "name": "calc"}
        jf.workspace_event(KEY, "kept", renamed)
        self.assertEqual(registered(3), {"calc": renamed, "W2": second, "W3": third})
        jf.workspace_event(KEY, "dropped", {**second, "branch": "feat/other"}, note="n")
        self.assertIn("W2", registered(3))
        jf.workspace_event(KEY, "dropped", second, note="n")
        self.assertEqual(registered(3), {"calc": renamed, "W3": third})

    def test_phase_filter(self):
        jf.task(KEY, "T1")
        jf.close_phase(KEY, 1)
        jf.task(KEY, "T2", phase=2)
        self.assertEqual(journal.replay(KEY)["phase"], 2)
        self.assertEqual(list(journal.replay(KEY)["tasks"]), ["T2"])
        old = journal.replay(KEY, phase=1)
        self.assertEqual(old["phase"], 1)
        self.assertEqual(list(old["tasks"]), ["T1"])
        self.assertEqual(old["closed"], {})

    def test_task_fields(self):
        jf.task(KEY, "T1", after=["T2"], workspace=WS, fixes=["T3"], evidence="e", thread="th", title="Title")
        jf.status(KEY, "T1", "blocked", note="why")
        t = journal.replay(KEY)["tasks"]["T1"]
        self.assertEqual({k: t[k] for k in ("id", "kind", "stage", "phase", "title", "after", "workspace", "fixes",
                                            "evidence", "thread", "status", "claim", "review", "review_seq",
                                            "done_seq", "attempts")},
                         {"id": "T1", "kind": "planned", "stage": "build", "phase": 1, "title": "Title",
                          "after": ["T2"], "workspace": WS, "fixes": ["T3"], "evidence": "e", "thread": "th",
                          "status": "blocked", "claim": None, "review": None, "review_seq": None,
                          "done_seq": None, "attempts": 0})
        self.assertEqual([(h["status"], h["note"]) for h in t["history"]], [("blocked", "why")])
        self.assertIn("ts", t["history"][0])

    def test_defaults_and_order(self):
        jf.task(KEY, "T2")
        jf.task(KEY, "T1")
        jf.status(KEY, "T1", "done")
        t = journal.replay(KEY)["tasks"]
        self.assertEqual(list(t), ["T2", "T1"])
        self.assertEqual((t["T2"]["workspace"], t["T2"]["fixes"], t["T2"]["evidence"], t["T2"]["thread"]),
                         (None, [], None, None))
        self.assertIsNone(t["T1"]["history"][0]["note"])

    def test_claim_and_seq(self):
        jf.task(KEY, "T1")
        jf.status(KEY, "T1", "in_progress", by={"session": "x", "pid": 7, "cwd": "/c", "via": "claim"})
        state = journal.replay(KEY)["tasks"]["T1"]
        self.assertEqual((state["claim"]["session"], state["claim"]["pid"], state["claim"]["cwd"]), ("x", 7, "/c"))
        jf.add(KEY, "review", task="T1", verdict="PASS", stage="review")
        jf.status(KEY, "T1", "done")
        state = journal.replay(KEY)["tasks"]["T1"]
        self.assertIsNone(state["claim"])
        self.assertEqual((state["review"], state["review_seq"], state["done_seq"]), ("PASS", 2, 3))

    def test_graph_survives_deleted_tasks_dir(self):
        (self.dir / "tasks").mkdir()
        (self.dir / "tasks" / "T1.md").write_text("# T1 — other\n", encoding="utf-8")
        jf.task(KEY, "T1", title="from journal")
        before = journal.replay(KEY)
        for f in (self.dir / "tasks").iterdir():
            f.unlink()
        (self.dir / "tasks").rmdir()
        self.assertEqual(journal.replay(KEY), before)
        self.assertEqual(before["tasks"]["T1"]["title"], "from journal")

    def test_review_resets_on_in_progress(self):
        for kind, resets in (("planned", True), ("followup", False)):
            with self.subTest(kind):
                tid = "T1" if kind == "planned" else "T2"
                jf.task(KEY, tid, kind=kind)
                jf.add(KEY, "review", task=tid, verdict="FAIL", stage="review")
                jf.status(KEY, tid, "in_progress")
                review = journal.replay(KEY)["tasks"][tid]["review"]
                self.assertEqual(review, None if resets else "FAIL")

    def test_unknown_task_ignored(self):
        jf.add(KEY, "status", task="T9", status="done", stage="build")
        jf.add(KEY, "review", task="T9", verdict="PASS", stage="review")
        self.assertEqual(journal.replay(KEY)["tasks"], {})

    def test_closed(self):
        jf.task(KEY, "T1")
        jf.task(KEY, "T2")
        jf.status(KEY, "T1", "done")
        jf.status(KEY, "T2", "dropped")
        jf.close_phase(KEY, 1)
        jf.task(KEY, "T3", phase=2)
        state = journal.replay(KEY)
        self.assertEqual(state["closed"], {"T1": "done", "T2": "dropped"})
        self.assertEqual(list(state["tasks"]), ["T3"])

    def test_carried_moves_task_to_new_phase(self):
        jf.task(KEY, "T1", workspace=WS)
        jf.status(KEY, "T1", "blocked")
        jf.close_phase(KEY, 1)
        jf.add(KEY, "carried", task="T1", phase=2, stage="plan", workspace={**WS, "branch": "feat/y"})
        state = journal.replay(KEY)
        self.assertEqual(state["closed"], {})
        self.assertEqual((state["tasks"]["T1"]["phase"], state["tasks"]["T1"]["status"],
                          state["tasks"]["T1"]["workspace"]["branch"]), (2, "pending", "feat/y"))
        self.assertEqual(journal.replay(KEY, phase=1)["tasks"]["T1"]["status"], "blocked")

    def test_collections_and_worktrees(self):
        jf.add(KEY, "decision", stage="design", id="D1", who="user", question="q", chosen="c")
        jf.add(KEY, "prompt", stage="design", id="U1", prompt_id="p", text="hi")
        jf.add(KEY, "commit", stage="build", sha=SHA, tasks=["T1"])
        jf.add(KEY, "worktree", stage="plan", workspace="W1", action="created", path="/a")
        jf.add(KEY, "worktree", stage="plan", workspace="W1", action="reused", path="/b")
        jf.close_phase(KEY, 1)
        jf.add(KEY, "decision", stage="design", id="D2", who="user", question="q", chosen="c")
        state = journal.replay(KEY)
        self.assertEqual([d["id"] for d in state["decisions"]], ["D1", "D2"])
        self.assertEqual(state["log"]["prompt"][0]["text"], "hi")
        self.assertEqual(state["log"]["prompt"][0]["phase"], 1)
        self.assertEqual(state["commits"][0]["sha"], SHA)
        self.assertEqual(state["worktrees"], {})  # each phase sets up its own worktrees
        first = journal.replay(KEY, phase=1)
        self.assertEqual(first["worktrees"], {"W1": {"path": "/b", "action": "reused"}})
        self.assertEqual([d["id"] for d in first["decisions"]], ["D1"])

    def test_removed_worktree_action_is_valid(self):
        jf.add(KEY, "worktree", workspace="W1", path="/p", action="removed", stage="plan")
        with self.assertRaises(ValueError):
            jf.add(KEY, "worktree", workspace="W1", path="/p", action="bogus", stage="plan")

    def test_removed_drops_the_worktree_entry(self):
        ws = {"name": "W1", "repo": "a", "branch": "feat/KEY-1-db", "base": "main"}
        jf.add(KEY, "worktree", workspace="W1", path="/b", action="created", stage="plan")
        self.assertEqual(journal.worktree_of(journal.replay(KEY), ws), "/b")
        jf.add(KEY, "worktree", workspace="W1", path="/b", action="removed", stage="plan")
        state = journal.replay(KEY)
        self.assertNotIn("W1", state["worktrees"])
        self.assertEqual(journal.worktree_of(state, ws), str(workspaces.worktree_path(ws["repo"], ws["branch"])))

    def test_removed_keeps_other_workspaces(self):
        jf.add(KEY, "worktree", workspace="W1", path="/b", action="created", stage="plan")
        jf.add(KEY, "worktree", workspace="W2", path="/c", action="created", stage="plan")
        jf.add(KEY, "worktree", workspace="W1", path="/b", action="removed", stage="plan")
        self.assertEqual(journal.replay(KEY)["worktrees"], {"W2": {"path": "/c", "action": "created"}})

    def test_created_after_removed_restores_entry(self):
        jf.add(KEY, "worktree", workspace="W1", path="/b", action="created", stage="plan")
        jf.add(KEY, "worktree", workspace="W1", path="/b", action="removed", stage="plan")
        jf.add(KEY, "worktree", workspace="W1", path="/b", action="created", stage="plan")
        self.assertEqual(journal.replay(KEY)["worktrees"], {"W1": {"path": "/b", "action": "created"}})

    def test_finished(self):
        def finished():
            return journal.replay(KEY)["finished"]

        jf.task(KEY, "P1.design", kind="template", stage="design")
        self.assertFalse(finished(), "no planned task")
        jf.task(KEY, "T1")
        jf.task(KEY, "T2", kind="followup")
        jf.task(KEY, "P1.verify.calc", kind="template", stage="review")
        jf.task(KEY, "P1.verify.W1", kind="template", stage="review")
        jf.status(KEY, "T1", "done")
        self.assertFalse(finished(), "open followup")
        jf.status(KEY, "T2", "dropped")
        self.assertFalse(finished(), "verify not done")
        jf.status(KEY, "P1.verify.calc", "done")
        self.assertFalse(finished(), "one verify not done")
        jf.status(KEY, "P1.verify.W1", "done")
        self.assertTrue(finished(), "design template does not count")

    def test_dropped_verify_does_not_finish(self):
        jf.task(KEY, "T1")
        jf.task(KEY, "P1.verify.W1", kind="template", stage="review")
        jf.status(KEY, "T1", "done")
        jf.status(KEY, "P1.verify.W1", "dropped")
        self.assertFalse(journal.replay(KEY)["finished"])


class AttemptTests(Base):
    def attempts(self, tid):
        return journal.replay(KEY)["tasks"][tid]["attempts"]

    def run_path(self, kind, tid, path):
        jf.task(KEY, tid, kind=kind, stage="plan" if kind == "template" else None)
        for status in path:
            jf.status(KEY, tid, status)

    def test_planned(self):
        self.run_path("planned", "T1", ["in_progress", "pending", "in_progress", "returned", "pending", "done",
                                        "pending"])
        self.assertEqual(self.attempts("T1"), 3)
        jf.status(KEY, "T1", "blocked")
        jf.status(KEY, "T1", "pending")
        self.assertEqual(self.attempts("T1"), 3)

    def test_followup(self):
        self.run_path("followup", "T1", ["blocked", "pending", "done", "pending"])
        self.assertEqual(self.attempts("T1"), 1)

    def test_template(self):
        self.run_path("template", "P1.draft", ["blocked", "pending", "done", "pending", "dropped", "pending"])
        self.assertEqual(self.attempts("P1.draft"), 2)

    def test_decision_and_cascade_skipped(self):
        jf.task(KEY, "T1")
        jf.task(KEY, "T2")
        jf.status(KEY, "T1", "done")
        jf.status(KEY, "T1", "pending", decision="D1")
        jf.status(KEY, "T2", "done")
        jf.status(KEY, "T2", "pending", cascade=True)
        self.assertEqual((self.attempts("T1"), self.attempts("T2")), (0, 0))

    def test_carried_resets(self):
        jf.task(KEY, "T1", workspace=WS)
        jf.status(KEY, "T1", "in_progress")
        jf.status(KEY, "T1", "pending")
        jf.add(KEY, "review", task="T1", verdict="FAIL", stage="review")
        jf.close_phase(KEY, 1)
        jf.status(KEY, "T1", "done", phase=2)
        jf.add(KEY, "carried", task="T1", phase=2, stage="plan", workspace=WS)
        t = journal.replay(KEY)["tasks"]["T1"]
        self.assertEqual((t["status"], t["attempts"], t["claim"], t["review"]), ("pending", 0, None, None))

    def test_constants(self):
        self.assertEqual(journal.ATTEMPT_CAPS, {"planned": 2, "followup": 2, "template": 5})


class KeyWideIdTests(Base):
    def test_live_fold_counts_ids_written_for_the_next_phase(self):
        jf.task(KEY, "T1")
        jf.add(KEY, "decision", id="D1", who="user", question="q", chosen="c", phase=1, stage="build")
        jf.add(KEY, "decision", id="D2", who="user", question="q", chosen="c", phase=2, stage="design")
        jf.add(KEY, "prompt", id="U3", prompt_id="p", text="t", phase=2, stage="design")
        jf.task(KEY, "T5", phase=2)
        state = journal.replay(KEY)
        self.assertEqual([d["id"] for d in state["decisions"]], ["D1"])
        self.assertEqual(journal.next_decision_id(state), "D3")
        self.assertEqual(journal.next_prompt_id(state), "U4")
        self.assertEqual(journal.next_task_id(state), "T6")


class IdTests(unittest.TestCase):
    def log(self, tasks=(), decisions=(), prompts=()):
        return {"log": {"task": [{"task": i} for i in tasks], "decision": [{"id": i} for i in decisions],
                        "prompt": [{"id": i} for i in prompts]}}

    def test_next_task_id(self):
        self.assertEqual(journal.next_task_id(self.log()), "T1")
        self.assertEqual(journal.next_task_id(self.log(tasks=["T2", "P1.draft", "T7"])), "T8")

    def test_next_decision_id(self):
        self.assertEqual(journal.next_decision_id(self.log()), "D1")
        self.assertEqual(journal.next_decision_id(self.log(decisions=["D1", "D9", "D3"])), "D10")

    def test_next_prompt_id(self):
        self.assertEqual(journal.next_prompt_id(self.log()), "U1")
        self.assertEqual(journal.next_prompt_id(self.log(prompts=["U4"])), "U5")

    def test_template_id_groups(self):
        for task_id, groups in (("P1.draft", ("1", "draft", None)), ("P2.prd-review", ("2", "prd-review", None)),
                                ("P1.verify.W1", ("1", "verify", "W1")),
                                ("P1.verify.my-repo.x", ("1", "verify", "my-repo.x")),
                                ("P1.verify._infra", ("1", "verify", "_infra")),
                                ("P1.verify..config", ("1", "verify", ".config"))):
            with self.subTest(task_id):
                self.assertEqual(journal.TEMPLATE_ID.fullmatch(task_id).groups(), groups)


class TransitionTests(unittest.TestCase):
    ALLOWED = {
        "planned": {"pending": "blocked dropped", "in_progress": "returned done pending blocked dropped",
                    "returned": "done pending blocked dropped", "blocked": "pending dropped",
                    "done": "pending blocked", "dropped": "pending"},
        "template": {"pending": "done blocked dropped", "done": "pending blocked", "blocked": "pending dropped",
                     "dropped": "pending"},
        "followup": {"pending": "done blocked dropped", "done": "pending", "blocked": "pending dropped",
                     "dropped": "pending"},
    }

    def test_tables(self):
        for kind, table in self.ALLOWED.items():
            for current, allowed in table.items():
                for status in journal.STATUSES:
                    with self.subTest(kind=kind, current=current, status=status):
                        error = journal.transition_error({"kind": kind, "status": current}, status)
                        if status in allowed.split():
                            self.assertIsNone(error)
                        else:
                            self.assertIsNotNone(error)

    def test_in_progress_refused(self):
        error = journal.transition_error({"kind": "planned", "status": "pending"}, "in_progress")
        self.assertEqual(error, "only claim.py sets in_progress")

    def test_state_without_row(self):
        self.assertIn("cannot go", journal.transition_error({"kind": "template", "status": "in_progress"}, "done"))


class FollowupTests(Base):
    W2 = {"name": "W2", "repo": "calc", "branch": "feat/y", "base": "W1"}

    def setUp(self):
        super().setUp()
        jf.task(KEY, "T1", workspace=WS)
        jf.task(KEY, "T2", workspace=WS)
        jf.task(KEY, "P1.verify.W1", kind="template", stage="review", workspace=WS, after=["T1", "T2"])
        jf.task(KEY, "T9", kind="followup", workspace=WS)
        jf.task(KEY, "T4", kind="followup", workspace=WS)
        jf.task(KEY, "T10", kind="followup", workspace=self.W2)
        jf.task(KEY, "T11", workspace=self.W2)

    def finish_planned(self):
        jf.status(KEY, "T1", "done")
        jf.status(KEY, "T2", "done")
        jf.status(KEY, "P1.verify.W1", "done")

    def ids(self, tasks):
        return [t["id"] for t in tasks]

    def test_followups_of_is_the_workspace_followups_by_number_in_every_status(self):
        jf.status(KEY, "T9", "blocked")
        jf.status(KEY, "T4", "done")
        state = journal.replay(KEY)
        self.assertEqual(self.ids(journal.followups_of(state, "W1")), ["T4", "T9"])
        self.assertEqual(self.ids(journal.followups_of(state, "W2")), ["T10"])
        self.assertEqual(journal.followups_of(state, "W3"), [])

    def test_followups_due_empty_while_a_planned_task_is_ready(self):
        self.assertEqual(journal.followups_due(journal.replay(KEY), "W1"), [])

    def test_followups_due_empty_while_a_task_is_returned_or_in_progress(self):
        self.finish_planned()
        for status in ("returned", "in_progress"):
            with self.subTest(status=status):
                state = journal.replay(KEY)
                state["tasks"]["T2"]["status"] = status
                self.assertEqual(journal.followups_due(state, "W1"), [])

    def test_followups_due_empty_while_the_verify_template_is_ready(self):
        jf.status(KEY, "T1", "done")
        jf.status(KEY, "T2", "done")
        state = journal.replay(KEY)
        self.assertIn("P1.verify.W1", journal.ready(state))
        self.assertEqual(journal.followups_due(state, "W1"), [])

    def test_followups_due_empty_while_the_workspace_waits_on_its_base(self):
        jf.status(KEY, "T11", "done")
        state = journal.replay(KEY)
        self.assertTrue(journal.workspace_blocked(state, self.W2))
        self.assertEqual(journal.followups_due(state, "W2"), [])

    def test_followups_due_returns_pending_ones_when_planned_work_is_done(self):
        self.finish_planned()
        jf.status(KEY, "T4", "done")
        self.assertEqual(self.ids(journal.followups_due(journal.replay(KEY), "W1")), ["T9"])

    def test_followups_due_omits_blocked_done_and_dropped(self):
        self.finish_planned()
        jf.task(KEY, "T12", kind="followup", workspace=WS)
        jf.status(KEY, "T4", "blocked")
        jf.status(KEY, "T9", "done")
        jf.status(KEY, "T12", "dropped")
        self.assertEqual(journal.followups_due(journal.replay(KEY), "W1"), [])


class FixtureTests(Base):
    def test_by(self):
        self.assertEqual(jf.by(), {"session": "s", "pid": None, "cwd": None, "via": "test"})

    def test_helpers_write_valid_events(self):
        jf.task(KEY, "T1", workspace=WS)
        jf.task(KEY, "T2", kind="followup", after=["T1"])
        jf.task(KEY, "P1.draft", kind="template", stage="plan", title="Draft")
        jf.status(KEY, "T1", "done")
        jf.status(KEY, "P1.draft", "done")
        jf.add(KEY, "decision", stage="design", id="D1", who="user", question="q", chosen="c")
        events = journal.read_events(self.journal_path)
        for e in events:
            journal.validate(e)
            self.assertEqual(e["by"], jf.by())
        self.assertEqual([e["stage"] for e in events], ["build", "review", "plan", "build", "plan", "design"])
        state = journal.replay(KEY)
        self.assertEqual(state["tasks"]["T2"]["title"], "title of T2")
        self.assertEqual(state["tasks"]["T2"]["after"], ["T1"])
        self.assertEqual(state["tasks"]["T1"]["workspace"], WS)

    def test_template_needs_stage(self):
        with self.assertRaises(ValueError):
            jf.task(KEY, "P1.draft", kind="template")

    def test_status_without_task_needs_stage(self):
        with self.assertRaises(ValueError):
            jf.status(KEY, "T1", "done")
        jf.status(KEY, "T1", "done", stage="build")


if __name__ == "__main__":
    unittest.main()
