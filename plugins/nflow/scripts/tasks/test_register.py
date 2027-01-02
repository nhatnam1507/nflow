"""Tests for tasks/register.py. Run from plugins/nflow/scripts: python3 -m unittest"""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import json
import os
import subprocess
import unittest
from pathlib import Path

import journal_fixtures as jf
from test_old_layout import make_old_layout
from test_validate_prd import KEY, Base as PrdBase, archive_text, phase_header, prd_text, with_sections
from test_validate_task import TASK
from tasks import register as reg
from utils import journal

SCRIPT = Path(__file__).resolve().parent / "register.py"
W1_LINE = "- W1: repo=repo branch=feat/KEY-1-db base=main"
W2_LINE = "- W2: repo=repo branch=feat/KEY-1-api base=W1"
W1 = {"name": "W1", "repo": "repo", "branch": "feat/KEY-1-db", "base": "main"}
W2 = {"name": "W2", "repo": "repo", "branch": "feat/KEY-1-api", "base": "W1"}
IMPLICIT = {"name": "repo", "repo": "repo", "branch": "feat/KEY-1-thing", "base": "main"}
CARRIED = "- T1: done\n- T2: carried — still needed\n- T3: dropped — not needed"


def task_text(n, after="-", file="src/a.go", workspace=None, repo="repo"):
    text = TASK.replace("# T1 —", f"# T{n} —").replace("- After: -", f"- After: {after}")
    text = text.replace("| src/a.go | edit |", f"| {file} | new |")
    header = f"- Repo: {repo}\n" + (f"- Workspace: {workspace}\n" if workspace else "")
    return text.replace("- Repo: repo\n", header)


class Base(PrdBase):
    def setUp(self):
        super().setUp()
        self.root2 = self.root.parent / "repo2"
        self.root2.mkdir()
        self.write_prd()

    @property
    def journal_path(self):
        return self.dir / "journal.jsonl"

    def line_count(self):
        return len(self.journal_path.read_text(encoding="utf-8").splitlines()) if self.journal_path.exists() else 0

    def events(self):
        return journal.read_events(self.journal_path)

    def write_prd(self, header="", carried=None, workspaces=(), branch="feat/KEY-1-thing"):
        text = prd_text(extra_header=header + f"- Repo: repo2 {self.root2}\n").replace("feat/KEY-1-thing", branch)
        self.write("prd.md", with_sections(text, carried, workspaces))

    def task(self, n, **kwargs):
        (self.dir / "tasks").mkdir(exist_ok=True)
        (self.dir / "tasks" / f"T{n}.md").write_text(task_text(n, **kwargs), encoding="utf-8")

    def state(self):
        return journal.replay(KEY)

    def refused(self, pattern):
        lines = self.line_count()
        with self.assertRaisesRegex(ValueError, pattern):
            reg.register(KEY)
        self.assertEqual(self.line_count(), lines, "a refused run journals nothing")

    def run_script(self, *args):
        return subprocess.run([sys.executable, str(SCRIPT), *args], env={**os.environ}, capture_output=True,
                              text=True, encoding="utf-8")

    def phase_two(self, extra_workspaces=()):
        """Phase 1 closed with T1 done, T2 and T3 open; the live prd carries T2 and drops T3."""
        for n, after in ((1, "-"), (2, "T1"), (3, "T1")):
            self.task(n, after=after, workspace="W1", file=f"src/p{n}.go")
        jf.task(KEY, "T1", workspace=W1)
        jf.status(KEY, "T1", "done")
        jf.task(KEY, "T2", after=["T1"], workspace=W1)
        jf.task(KEY, "T3", after=["T1"], workspace=W1)
        jf.close_phase(KEY)
        self.write("prd-p1.md", archive_text(1))
        self.write_prd(header=phase_header(), carried=CARRIED, workspaces=(W1_LINE, *extra_workspaces))


class RegisterTests(Base):
    def test_registers_only_new(self):
        self.task(1)
        self.assertEqual(reg.register(KEY)["registered"], ["T1"])
        self.task(2, repo="repo2", file="src/b.go")
        result = reg.register(KEY)
        self.assertEqual(result["registered"], ["T2"])
        self.assertEqual(result["skipped"], ["T1"])
        self.assertEqual(sorted(i for i in self.state()["tasks"] if i.startswith("P1.verify")),
                         ["P1.verify.repo", "P1.verify.repo2"])

    def test_cli_prints_json(self):
        self.task(1)
        done = self.run_script(KEY)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout)["registered"], ["T1"])

    def test_refuses_old_layout(self):
        make_old_layout(self.dir, "plan")
        self.task(1)
        self.refused("old nflow layout")
        done = self.run_script(KEY)
        self.assertEqual(done.returncode, 1)
        self.assertTrue(done.stderr.startswith("error[old_layout]: old nflow layout"), done.stderr)

    def test_errors_journal_nothing(self):
        self.task(1)
        (self.dir / "tasks" / "T2.md").write_text("# T2 — broken\n", encoding="utf-8")
        self.refused(r"T2\.md")
        done = self.run_script(KEY)
        self.assertEqual(done.returncode, 1)
        self.assertEqual(done.stdout, "")
        self.assertIn("error[invalid_plan]: T2.md:", done.stderr)
        self.assertFalse(self.journal_path.exists())

    def test_every_error_line_has_the_prefix(self):
        self.task(1)
        (self.dir / "tasks" / "T2.md").write_text("# T2 — broken\n", encoding="utf-8")
        (self.dir / "tasks" / "T3.md").write_text("# T3 — broken\n", encoding="utf-8")
        done = self.run_script(KEY)
        lines = done.stderr.splitlines()
        self.assertGreater(len(lines), 1)
        self.assertTrue(all(line.startswith("error[invalid_plan]: ") for line in lines), done.stderr)
        self.assertFalse(self.journal_path.exists())

    def test_usage_exits_2(self):
        for args in ((), ("A", "B"), ("--x",)):
            with self.subTest(args=args):
                done = self.run_script(*args)
                self.assertEqual(done.returncode, 2)
                self.assertEqual(done.stdout, "")
                self.assertTrue(done.stderr.splitlines())
                self.assertTrue(all(line.startswith("error[usage]: ") for line in done.stderr.splitlines()),
                                done.stderr)

    def test_docstring_and_source(self):
        self.assertIn("Exit 0: JSON on stdout. Exit 1: error[<code>]: <msg> on stderr, one line per error; "
                      "nothing is journaled. Exit 2: usage. Exit 3: bug (error[internal]).", reg.__doc__)
        self.assertNotIn("Errors print 'error:", reg.__doc__)
        source = SCRIPT.read_text(encoding="utf-8")
        self.assertNotIn("sys.exit(", source)
        self.assertIn("entry.cli(cli_main)", source)

    def test_no_task_files(self):
        self.refused(r"no T<n>\.md files found")

    def test_task_events_and_replay_without_files(self):
        self.task(1)
        self.task(2, after="T1", file="src/b.go")
        reg.register(KEY)
        events = [e for e in self.events() if e["task"] in ("T1", "T2")]
        self.assertEqual([{k: e[k] for k in ("event", "task", "kind", "after", "title", "stage", "workspace", "phase")}
                          for e in events],
                         [{"event": "task", "task": "T1", "kind": "planned", "after": [], "title": "Add a",
                           "stage": "build", "workspace": IMPLICIT, "phase": 1},
                          {"event": "task", "task": "T2", "kind": "planned", "after": ["T1"], "title": "Add a",
                           "stage": "build", "workspace": IMPLICIT, "phase": 1}])
        self.assertTrue(all(e["by"]["via"] == "register.py" for e in self.events()))
        for f in (self.dir / "tasks").glob("*.md"):
            f.unlink()
        tasks = self.state()["tasks"]
        self.assertEqual((tasks["T2"]["kind"], tasks["T2"]["after"], tasks["T2"]["stage"], tasks["T2"]["phase"]),
                         ("planned", ["T1"], "build", 1))

    def test_output_shape(self):
        self.task(1)
        self.task(2, after="T1")
        self.task(3, after="T1", file="src/c.go")
        self.assertEqual(reg.register(KEY),
                         {"registered": ["T1", "T2", "T3"], "skipped": [], "carried": [], "dropped": [],
                          "kept_workspaces": [], "dropped_workspaces": [],
                          "workspaces": {"T1": "repo", "T2": "repo", "T3": "repo"},
                          "waves": [["T1"], ["T2", "T3"]], "unlinked": {"T3": ["T1"]}})


class DryRunTests(Base):
    KEYS = ["registered", "skipped", "carried", "dropped", "kept_workspaces", "dropped_workspaces", "workspaces",
            "unlinked", "waves"]

    def test_prints_the_object_and_writes_nothing(self):
        self.task(1)
        self.task(2, after="T1", file="src/b.go")
        self.task(3, after="T1", file="src/c.go")
        for args in ((KEY, "--dry-run"), ("--dry-run", KEY)):
            with self.subTest(args=args):
                done = self.run_script(*args)
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertEqual(list(json.loads(done.stdout)), self.KEYS)
                self.assertFalse(self.journal_path.exists())

    def test_journal_bytes_unchanged(self):
        self.task(1)
        reg.register(KEY)
        before = self.journal_path.read_bytes()
        done = self.run_script(KEY, "--dry-run")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout)["registered"], [])
        self.assertEqual(json.loads(done.stdout)["skipped"], ["T1"])
        self.assertEqual(self.journal_path.read_bytes(), before)

    def test_invalid_tasks_exit_1(self):
        self.task(1)
        (self.dir / "tasks" / "T2.md").write_text("# T2 — broken\n", encoding="utf-8")
        (self.dir / "tasks" / "T3.md").write_text("# T3 — broken\n", encoding="utf-8")
        done = self.run_script(KEY, "--dry-run")
        self.assertEqual(done.returncode, 1)
        self.assertEqual(done.stdout, "")
        lines = done.stderr.splitlines()
        self.assertGreater(len(lines), 1)
        self.assertTrue(all(line.startswith("error[invalid_plan]: ") for line in lines), done.stderr)
        self.assertFalse(self.journal_path.exists())
        self.assertEqual(done.stderr, self.run_script(KEY).stderr)

    def test_real_run_after_dry_run_matches(self):
        self.task(1)
        self.task(2, after="T1", file="src/b.go")
        self.task(3, after="T1", file="src/c.go")
        dry = reg.register(KEY, dry_run=True)
        self.assertEqual(self.line_count(), 0)
        real = reg.register(KEY)
        self.assertEqual(dry, real)
        self.assertEqual(real["registered"], ["T1", "T2", "T3"])

    def test_phase_two_dry_run_matches(self):
        self.phase_two()
        self.task(4, workspace="W1", file="src/p4.go")
        lines = self.line_count()
        dry = reg.register(KEY, dry_run=True)
        self.assertEqual(self.line_count(), lines)
        self.assertEqual(dry, reg.register(KEY))

    def test_usage_exits_2(self):
        for args in (("--dry-run",), ("A", "B", "--dry-run"), ("A", "--force"), ("A", "--dry-run", "--dry-run")):
            with self.subTest(args=args):
                done = self.run_script(*args)
                self.assertEqual(done.returncode, 2)
                self.assertEqual(done.stdout, "")
                self.assertTrue(all(line.startswith("error[usage]: ") for line in done.stderr.splitlines()),
                                done.stderr)

    def test_docstring(self):
        self.assertIn("register.py <key> [--dry-run]", reg.__doc__)
        self.assertIn("--dry-run", reg.__doc__.split("[--dry-run]", 1)[1])


class IdTests(Base):
    def test_number_must_be_higher(self):
        jf.task(KEY, "T5")
        self.task(2)
        self.refused(r"T2\.md is not new: its number must be higher than every registered task \(highest: T5\)")

    def test_after_unknown(self):
        self.task(1, after="T9")
        self.refused("T1: After names T9, which is not registered or in the new task set")

    def test_phase2_after_phase1(self):
        self.phase_two()
        self.task(4, after="T1", workspace="W1", file="src/p4.go")
        self.assertEqual(reg.register(KEY)["registered"], ["T4"])
        self.assertEqual(self.state()["tasks"]["T4"]["after"], ["T1"])
        self.assertEqual(self.state()["tasks"]["T4"]["phase"], 2)


class GraphTests(Base):
    def test_cycle(self):
        self.task(1, after="T2")
        self.task(2, after="T1", file="src/b.go")
        self.refused("After graph has a cycle through T1")

    def test_shared_file_needs_after(self):
        self.task(1)
        self.task(2)
        self.refused("T1 and T2 both change src/a.go but neither is After the other")
        self.task(2, after="T1")
        self.assertEqual(reg.register(KEY)["registered"], ["T1", "T2"])

    def test_workspace_rules(self):
        self.write_prd(workspaces=(W1_LINE, W2_LINE))
        self.task(1, workspace="W1", after="T2")
        self.task(2, workspace="W2", file="src/b.go")
        self.refused(r"T1: After T2 is in workspace W2, which is not in the base chain of W1")
        self.task(1, workspace="W1")
        self.task(2, workspace="W2", after="T1", file="src/b.go")
        self.assertEqual(reg.register(KEY)["workspaces"], {"T1": "W1", "T2": "W2"})
        self.assertEqual(self.state()["tasks"]["T2"]["workspace"], W2)

    def test_unused_base_workspace(self):
        self.write_prd(workspaces=(W1_LINE, W2_LINE))
        self.task(1, workspace="W2")
        self.refused("workspace W1 is the base of W2 but no task uses it")


class VerifyTests(Base):
    def test_one_per_workspace(self):
        self.write_prd(workspaces=(W1_LINE, W2_LINE))
        self.task(1, workspace="W1")
        self.task(2, workspace="W2", after="T1", file="src/b.go")
        self.task(3, workspace="W1", after="T1", file="src/c.go")
        reg.register(KEY)
        tasks = self.state()["tasks"]
        self.assertEqual([i for i in tasks if i.startswith("P1.verify")], ["P1.verify.W1", "P1.verify.W2"])
        self.assertEqual(tasks["P1.verify.W1"]["after"], ["T1", "T3"])
        self.assertEqual(tasks["P1.verify.W2"]["after"], ["T2"])
        self.assertEqual((tasks["P1.verify.W1"]["kind"], tasks["P1.verify.W1"]["stage"],
                          tasks["P1.verify.W2"]["workspace"]), ("template", "review", W2))

    def test_second_registration_refused(self):
        self.task(1)
        reg.register(KEY)
        self.task(2, after="T1", file="src/b.go")
        self.refused("phase 1 already has P1.verify.repo; register all planned tasks of a phase in one call")


class CarryTests(Base):
    def setUp(self):
        super().setUp()
        self.phase_two()

    def test_carried_event_and_workspace(self):
        result = reg.register(KEY)
        self.assertEqual((result["carried"], result["registered"], result["skipped"]),
                         (["T2"], [], ["T1", "T2", "T3"]))
        carried = next(e for e in self.events() if e["event"] == "carried")
        self.assertEqual({k: carried[k] for k in ("task", "stage", "workspace", "phase")},
                         {"task": "T2", "stage": "build", "workspace": W1, "phase": 2})
        task = self.state()["tasks"]["T2"]
        self.assertEqual((task["phase"], task["status"], task["attempts"], task["workspace"]), (2, "pending", 0, W1))

    def test_dropped_event(self):
        result = reg.register(KEY)
        self.assertEqual(result["dropped"], ["T3"])
        dropped = [e for e in self.events() if e["event"] == "status"][-1]
        self.assertEqual({k: dropped[k] for k in ("task", "status", "stage", "note", "phase")},
                         {"task": "T3", "status": "dropped", "stage": "build", "note": "not needed", "phase": 2})
        self.assertEqual(self.state()["closed"]["T3"], "dropped")

    def test_append_order(self):
        self.task(4, workspace="W1", file="src/p4.go")
        reg.register(KEY)
        tail = self.events()[-4:]
        self.assertEqual([(e["event"], e["task"]) for e in tail],
                         [("carried", "T2"), ("status", "T3"), ("task", "T4"), ("task", "P2.verify.W1")])

    def test_undeclared_workspace_refused(self):
        self.task(2, after="T1", workspace="W9")
        self.refused("T2: workspace W9 is not declared in the phase 2 prd")

    def test_verify_after_includes_carried(self):
        self.task(4, workspace="W1", file="src/p4.go")
        reg.register(KEY)
        self.assertEqual(self.state()["tasks"]["P2.verify.W1"]["after"], ["T2", "T4"])

    def test_ready_after_closed_done(self):
        reg.register(KEY)
        self.assertEqual(journal.ready(self.state()), ["T2"])

    def test_rerun_is_noop(self):
        reg.register(KEY)
        lines = self.line_count()
        again = reg.register(KEY)
        self.assertEqual((again["registered"], again["carried"], again["dropped"], again["skipped"]),
                         ([], [], [], ["T1", "T2", "T3"]))
        self.assertEqual(self.line_count(), lines)



class CarryAfterTests(Base):
    def close_phase_one(self, chain):
        """Phase 1 with T1 done and T2 After T1, T3 After T2 (chain) or T1; then closed."""
        for n, after in ((1, "-"), (2, "T1"), (3, "T2" if chain else "T1")):
            self.task(n, after=after, workspace="W1", file=f"src/p{n}.go")
        jf.task(KEY, "T1", workspace=W1)
        jf.status(KEY, "T1", "done")
        jf.task(KEY, "T2", after=["T1"], workspace=W1)
        jf.task(KEY, "T3", after=["T2" if chain else "T1"], workspace=W1)
        jf.close_phase(KEY)
        self.write("prd-p1.md", archive_text(1))

    def test_carried_task_after_a_dropped_task_refused(self):
        self.close_phase_one(chain=True)
        self.write_prd(header=phase_header(), workspaces=(W1_LINE,),
                       carried="- T1: done\n- T2: dropped — gone\n- T3: carried — still needed")
        self.refused("T3: After names T2, which is not done or carried")

    def test_carried_task_after_a_carried_task_accepted(self):
        self.close_phase_one(chain=True)
        self.write_prd(header=phase_header(), workspaces=(W1_LINE,),
                       carried="- T1: done\n- T2: carried — needed\n- T3: carried — still needed")
        self.assertEqual(reg.register(KEY)["carried"], ["T2", "T3"])

    def test_new_task_after_a_dropped_task_refused(self):
        self.close_phase_one(chain=False)
        self.write_prd(header=phase_header(), workspaces=(W1_LINE,), carried=CARRIED)
        self.task(4, after="T3", workspace="W1", file="src/p4.go")
        self.refused("T4: After names T3, which is not done or carried")

    def test_carried_task_of_a_repo_the_prd_dropped_refused(self):
        self.close_phase_one(chain=False)
        self.write_prd(header=phase_header(), workspaces=(W1_LINE,), carried=CARRIED)
        (self.dir / "tasks" / "T2.md").write_text(task_text(2, after="T1", repo="legacy", file="src/p2.go"),
                                                 encoding="utf-8")
        self.refused("T2: repo legacy is not in the phase 2 prd header")


class KeptWorkspaceTests(Base):
    def close_phase_one(self, *registered):
        """Phase 1 with one done task T<n> per workspace, then closed."""
        for n, ws in enumerate(registered, 1):
            declared = ws["name"] if ws["name"] != ws["repo"] else None
            self.task(n, repo=ws["repo"], workspace=declared, file=f"src/p{n}.go")
            jf.task(KEY, f"T{n}", workspace=ws)
            jf.status(KEY, f"T{n}", "done")
        jf.close_phase(KEY, 1)
        self.write("prd-p1.md", archive_text(1))

    def kept_base_setup(self):
        self.close_phase_one(W1)
        self.write_prd(header=phase_header(), carried="- T1: done", workspaces=(W1_LINE, W2_LINE))
        self.task(2, workspace="W2", file="src/b.go")

    def drop_setup(self):
        self.close_phase_one(W1, W2)
        self.write_prd(header=phase_header(), carried="- T1: done\n- T2: done\n- W2: dropped — merged",
                       workspaces=(W1_LINE,))

    def workspace_events(self, action):
        return [e for e in self.events() if e["event"] == "workspace" and e["action"] == action]

    def test_kept_base_without_task(self):
        self.kept_base_setup()
        self.assertEqual(reg.register(KEY)["kept_workspaces"], ["W1"])
        kept = self.workspace_events("kept")
        self.assertEqual([(e["stage"], e["phase"], e["workspace"]) for e in kept], [("plan", 2, W1)])
        state = self.state()
        self.assertEqual(journal.workspace_list(state), [W1, W2])
        self.assertNotIn("P2.verify.W1", state["tasks"])

    def test_rerun_appends_nothing(self):
        self.kept_base_setup()
        reg.register(KEY)
        lines = self.line_count()
        again = reg.register(KEY)
        self.assertEqual((again["kept_workspaces"], again["dropped_workspaces"]), ([], []))
        self.assertEqual(self.line_count(), lines)

    def test_unused_base_never_registered_refused(self):
        self.close_phase_one({**IMPLICIT, "name": "repo2", "repo": "repo2"})
        self.write_prd(header=phase_header(), carried="- T1: done", workspaces=(W1_LINE, W2_LINE))
        self.task(2, workspace="W2", file="src/b.go")
        self.refused("workspace W1 is the base of W2 but no task uses it; worktree.py could not fork from it")

    def test_dropped_workspace_journaled_once(self):
        self.drop_setup()
        self.assertEqual(reg.register(KEY)["dropped_workspaces"], ["W2"])
        self.assertEqual(reg.register(KEY)["dropped_workspaces"], [])
        dropped = self.workspace_events("dropped")
        self.assertEqual([(e["workspace"], e["note"]) for e in dropped], [(W2, "merged")])
        jf.close_phase(KEY, 2)
        self.write("prd-p2.md", archive_text(2))
        self.write_prd(header=phase_header(3, 2), workspaces=(W1_LINE,))
        self.assertOk("design")

    def test_dry_run_matches(self):
        self.drop_setup()
        lines = self.line_count()
        dry = reg.register(KEY, dry_run=True)
        self.assertEqual(self.line_count(), lines)
        self.assertEqual((dry["kept_workspaces"], dry["dropped_workspaces"]), (["W1"], ["W2"]))
        self.assertEqual(dry, reg.register(KEY))

    def test_implicit_dropped_with_new_branch_stays_registered(self):
        self.task(1)
        self.task(2, after="T1", file="src/b.go")
        jf.task(KEY, "T1", workspace=IMPLICIT)
        jf.status(KEY, "T1", "done")
        jf.task(KEY, "T2", after=["T1"], workspace=IMPLICIT)
        jf.close_phase(KEY, 1)
        self.write("prd-p1.md", archive_text(1))
        self.write_prd(header=phase_header(), branch="feat/KEY-1-new",
                       carried="- T1: done\n- T2: carried — needed\n- repo: dropped — merged")
        reg.register(KEY)
        jf.close_phase(KEY, 2)
        self.write_prd(header=phase_header(3, 2))
        text = self.prd.read_text(encoding="utf-8")
        self.prd.write_text(text.replace(f"- Repo: repo {self.root}\n", ""), encoding="utf-8")
        errs = self.errs("design")
        expected = "workspace repo (repo repo, branch feat/KEY-1-new) was registered in an earlier phase"
        self.assertTrue(any(e.startswith(expected) for e in errs), errs)


if __name__ == "__main__":
    unittest.main()
