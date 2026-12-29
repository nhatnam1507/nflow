"""Test base for the fleet and the leader scripts: a temp NFLOW_HOME, the fake claude, a git repo and workspaces.

Scripts run as subprocesses; `script` is a path relative to scripts/, for example "leader/start.py".
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import fake_claude
import journal_fixtures as jf
from utils import paths, workspaces

SCRIPTS = Path(__file__).resolve().parent
KEY = "KEY-1"
W1 = {"name": "W1", "repo": "a", "branch": "feat/KEY-1-db", "base": "main"}
W2 = {"name": "W2", "repo": "a", "branch": "feat/KEY-1-api", "base": "main"}
W2_STACKED = {**W2, "base": "W1"}
PRD = "# KEY-1 — t\n\n- Repo: a @ROOT@\n\n## Goal\nx\n"


class LeaderBase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        self.fake_dir = self.tmp / "fake"
        self.env = {"NFLOW_HOME": str(self.tmp / "home"), **fake_claude.env(self.fake_dir),
                    "CLAUDE_CODE_SESSION_ID": "sess-lead", "NFLOW_POLL_SECONDS": "0.05"}
        patcher = mock.patch.dict(os.environ, self.env)
        patcher.start()
        self.addCleanup(patcher.stop)
        for name in ("CLAUDE_PID", "CLAUDE_JOB_DIR"):
            os.environ.pop(name, None)
        self.repo = self.tmp / "repo"  # only named in the prd until make_repo creates it

    def make_repo(self):
        self.repo.mkdir()
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.repo)], check=True)
        jf.git(self.repo, "commit", "-q", "--allow-empty", "-m", "init")

    def plan(self, *workspaces, prd=PRD):
        (paths.home() / KEY).mkdir(parents=True, exist_ok=True)
        (paths.home() / KEY / "prd.md").write_text(prd.replace("@ROOT@", str(self.repo)), encoding="utf-8")
        for n, ws in enumerate(workspaces, 1):
            jf.task(KEY, f"T{n}", workspace=ws)

    def worktree(self, ws):
        return workspaces.worktree_path(ws["repo"], ws["branch"])

    def make_worktrees(self, *workspaces):
        for ws in workspaces:
            self.worktree(ws).mkdir(parents=True)

    def git_worktree(self, ws):
        """A real worktree of self.repo (make_repo first) on the workspace's branch; return its path."""
        path = self.worktree(ws)
        jf.git(self.repo, "worktree", "add", "-q", "-b", ws["branch"], str(path), "main")
        return path

    def agents(self, *items):
        fake_claude.set_agents(self.fake_dir, list(items))

    def worker(self, ws, **fields):
        return jf.role_record(KEY, workspace=ws["name"], **fields)

    def leader(self, session="sess-lead", **fields):
        return jf.role_record(KEY, role="leader", skill="leader", session=session, **fields)

    def popen(self, script, *args, env=None):
        return subprocess.Popen([sys.executable, str(SCRIPTS / script), *args], env={**os.environ, **(env or {})},
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")

    def run_script(self, script, *args, session="sess-lead", env=None):
        """Run the script to the end; session None leaves CLAUDE_CODE_SESSION_ID unset."""
        full = {**os.environ, **(env or {})}
        if session is None:
            full.pop("CLAUDE_CODE_SESSION_ID", None)
        else:
            full["CLAUDE_CODE_SESSION_ID"] = session
        return subprocess.run([sys.executable, str(SCRIPTS / script), *args], env=full, capture_output=True, text=True,
                              encoding="utf-8")

    def lines(self, r):
        return [json.loads(line) for line in r.stdout.splitlines()]

    def bg_calls(self):
        return [c for c in fake_claude.calls(self.fake_dir) if c.startswith("--bg ")]
