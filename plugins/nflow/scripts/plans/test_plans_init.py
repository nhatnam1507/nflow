"""Tests for plans/init.py and plans/path.py. Run from plugins/nflow/scripts: python3 -m unittest"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PLANS = Path(__file__).resolve().parent
sys.path[:0] = [str(PLANS), str(PLANS.parent)]

import init  # noqa: E402
import journal_fixtures  # noqa: E402
from test_old_layout import make_old_layout  # noqa: E402


def prd_text(status="approved", extra_header=""):
    return (f"# K-1 — t\n\n- Status: {status}\n- Updated: 2026-10-08\n{extra_header}\n"
            "## Goal\nMake it work.\n")


class PlansInitBase(unittest.TestCase):
    SCRIPTS = {"path": "path.py", "init": "init.py"}

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name).resolve()
        self.home = self.root / "h"
        self.kdir = self.home / "K-1"
        env = mock.patch.dict(os.environ, {"NFLOW_HOME": str(self.home)})
        env.start()
        self.addCleanup(env.stop)

    def run_cli(self, *args, env=None, cwd=None):
        if env is None:
            env = {**os.environ, "NFLOW_HOME": str(self.home)}
        script = PLANS / self.SCRIPTS[args[0]]
        return subprocess.run([sys.executable, str(script), *args[1:]],
                              capture_output=True, text=True, encoding="utf-8", env=env, cwd=cwd or self.root)

    def write(self, name, text):
        (self.kdir / name).parent.mkdir(parents=True, exist_ok=True)
        (self.kdir / name).write_text(text, encoding="utf-8")

    def state(self, **kwargs):
        r = self.run_cli("init", "K-1", **kwargs)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)


class InitTests(PlansInitBase):
    def test_new_key(self):
        first = self.state()
        second = self.state()

        self.assertTrue((self.kdir / "tasks").is_dir())
        self.assertEqual(list((self.kdir / "tasks").iterdir()), [])
        self.assertEqual(first, second)
        self.assertEqual({**first, "dir": Path(first["dir"])},
                         {"dir": self.kdir, "prd": None, "tasks": [], "journal": False,
                          "archives": [], "branch": None, "next_task": "T1", "workspaces": []})

    def test_prd_status_and_phase(self):
        self.write("prd.md", prd_text(extra_header="- Phase: 2\n"))
        self.assertEqual(self.state()["prd"], {"status": "approved", "phase": 2})

        self.write("prd.md", prd_text(status="draft"))
        self.assertEqual(self.state()["prd"], {"status": "draft", "phase": 1})

    def test_task_ids_sorted(self):
        for name in ("T10.md", "T2.md", "notes.md", "Tx.md"):
            self.write(f"tasks/{name}", "x\n")
        self.write("journal.jsonl", "")
        self.write("prd-p1.md", "old\n")

        state = self.state()

        self.assertEqual(state["tasks"], ["T2", "T10"])
        self.assertTrue(state["journal"])
        self.assertEqual(state["archives"], ["prd-p1.md"])

    def test_next_task_after_registration(self):
        journal_fixtures.task("K-1", "T1")
        journal_fixtures.task("K-1", "T4")

        self.assertEqual(self.state()["next_task"], "T5")

    def test_branch(self):
        repo = self.make_repo()
        cases = [("main", None), ("feat/K-1", "feat/K-1"), ("fix/K-1-null-price", "fix/K-1-null-price"),
                 ("feat/K-2-other", None), ("feature/K-1-x", None), ("nflow/k-1", None)]
        for branch, want in cases:
            with self.subTest(branch=branch):
                subprocess.run(["git", "-C", str(repo), "checkout", "-q", "-B", branch], check=True)
                self.assertEqual(self.state(cwd=repo)["branch"], want)

    def test_importable_signature(self):
        result = init.init("K-1", cwd=str(self.root))

        self.assertEqual(Path(result["dir"]), self.kdir)
        self.assertEqual(result["next_task"], "T1")
        self.assertEqual(result["workspaces"], [])

    def make_repo(self):
        repo = self.root / "repo"
        subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
        journal_fixtures.git(repo, "commit", "-q", "--allow-empty", "-m", "init")
        return repo

    def register(self, task_id, name, branch, repo="a", phase=1):
        journal_fixtures.task("K-1", task_id, phase=phase,
                              workspace={"name": name, "repo": repo, "branch": branch, "base": "main"})

    def test_workspaces_empty_for_a_draft_phase_one(self):
        self.write("prd.md", prd_text(status="draft"))
        self.register("T1", "W1", "feat/K-1-x")

        self.assertEqual(self.state()["workspaces"], [])

    def test_workspaces_by_phase_and_approval(self):
        self.register("T1", "W1", "feat/K-1-x")
        journal_fixtures.close_phase("K-1")
        self.register("T2", "W2", "feat/K-1-y", phase=2)

        cases = [(None, ["W1"]), ("draft", ["W1"]), ("approved", ["W1", "W2"])]
        for status, want in cases:
            with self.subTest(status=status):
                if status:
                    self.write("prd.md", prd_text(status=status, extra_header="- Phase: 2\n"))

                self.assertEqual([ws["name"] for ws in self.state()["workspaces"]], want)

    def test_workspaces_branch_exists(self):
        repo = self.make_repo()
        journal_fixtures.git(repo, "branch", "feat/K-1-x")
        self.register("T1", "W1", "feat/K-1-x")
        self.register("T2", "W2", "feat/K-1-gone")
        self.register("T3", "W3", "feat/K-1-x", repo="b")
        self.write("prd.md", prd_text(extra_header=f"- Repo: a {repo}\n"))

        want = [{"name": name, "repo": repo_name, "branch": branch, "base": "main", "branch_exists": exists}
                for name, repo_name, branch, exists in (("W1", "a", "feat/K-1-x", True),
                                                        ("W2", "a", "feat/K-1-gone", False),
                                                        ("W3", "b", "feat/K-1-x", False))]
        self.assertEqual(self.state()["workspaces"], want)

        (self.kdir / "prd.md").unlink()
        journal_fixtures.close_phase("K-1")
        self.assertEqual([ws["branch_exists"] for ws in self.state()["workspaces"]], [False] * 3)

    def test_no_legacy_field(self):
        self.assertNotIn("legacy", self.state())

    def test_migrate_removed(self):
        self.assertFalse((PLANS / "migrate.py").exists())

    def test_rejects_bad_key(self):
        r = self.run_cli("init", "../x")

        self.assertEqual(r.returncode, 1)
        self.assertTrue(r.stderr.startswith("error[invalid_argument]: invalid key"), r.stderr)
        self.assertFalse((self.root / "x").exists())

    def test_usage_exits_2(self):
        for args in ((), ("K-1", "extra")):
            with self.subTest(args=args):
                r = self.run_cli("init", *args)

                self.assertEqual(r.returncode, 2)
                self.assertEqual(r.stdout, "")
                for line in r.stderr.splitlines():
                    self.assertTrue(line.startswith("error[usage]: "), line)


class PathTests(PlansInitBase):
    def test_uses_nflow_home(self):
        r = self.run_cli("path", "K-1")

        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(Path(r.stdout.strip()), self.kdir)

    def test_defaults_to_home_dot_nflow(self):
        env = {k: v for k, v in os.environ.items() if k != "NFLOW_HOME"}
        env["HOME"] = env["USERPROFILE"] = str(self.root)

        r = self.run_cli("path", "K-1", env=env)

        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(Path(r.stdout.strip()).resolve(), self.root / ".nflow" / "K-1")

    def test_selectors(self):
        for selector, inner in (("prd", "prd.md"), ("tasks", "tasks"), ("journal", "journal.jsonl")):
            with self.subTest(selector=selector):
                r = self.run_cli("path", "K-1", selector)

                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(Path(r.stdout.strip()), self.kdir / inner)
        self.assertFalse(self.kdir.exists())

    def test_rejects_bad_selector(self):
        r = self.run_cli("path", "K-1", "plan")

        self.assertEqual(r.returncode, 2)
        self.assertEqual(r.stdout, "")
        self.assertIn("path.py <key>", r.stderr)
        for line in r.stderr.splitlines():
            self.assertTrue(line.startswith("error[usage]: "), line)

    def test_no_arguments_is_usage(self):
        r = self.run_cli("path")

        self.assertEqual(r.returncode, 2)
        self.assertEqual(r.stdout, "")
        for line in r.stderr.splitlines():
            self.assertTrue(line.startswith("error[usage]: "), line)

    def test_prints_the_bare_path(self):
        r = self.run_cli("path", "K-1")

        self.assertEqual(Path(r.stdout).as_posix(), f"{self.kdir.as_posix()}\n")

    def test_rejects_invalid_key(self):
        r = self.run_cli("path", "../x")

        self.assertEqual(r.returncode, 1)
        self.assertTrue(r.stderr.startswith("error[invalid_argument]: invalid key"), r.stderr)


class OldLayoutTests(PlansInitBase):
    def key_files(self):
        return sorted(p.name for p in self.kdir.iterdir() if p.name not in ("trace.jsonl", ".trace.lock"))

    def test_both_scripts_refuse_an_old_layout(self):
        make_old_layout(self.kdir, "plan")
        before = self.key_files()

        for command in ("init", "path"):
            with self.subTest(command=command):
                r = self.run_cli(command, "K-1")

                self.assertEqual(r.returncode, 1)
                self.assertTrue(r.stderr.startswith("error[old_layout]: old nflow layout"), r.stderr)
        self.assertEqual(self.key_files(), before)


class ContractTests(unittest.TestCase):
    NAMES = ("archive.py", "init.py", "path.py")

    def test_sources_use_the_cli_entry(self):
        for name in self.NAMES:
            with self.subTest(name=name):
                text = (PLANS / name).read_text(encoding="utf-8")

                self.assertNotIn("sys.exit(", text)
                self.assertIn("entry.cli(cli_main)", text)

    def test_docstrings_state_the_exit_codes(self):
        for name in self.NAMES:
            with self.subTest(name=name):
                doc = (PLANS / name).read_text(encoding="utf-8").split('"""')[1]

                self.assertIn("Exit 1: error[<code>]: <msg> on stderr. Exit 2: usage. Exit 3: bug (error[internal]).", doc)


if __name__ == "__main__":
    unittest.main()
