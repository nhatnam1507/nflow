import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import fake_claude
from utils import claude_cli, trace
from utils.errors import NflowError

SCRIPTS = Path(__file__).resolve().parent


class ClaudeCliTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        self.dir = self.tmp / "fake"
        patch = mock.patch.dict(os.environ, fake_claude.env(self.dir))
        patch.start()
        self.addCleanup(patch.stop)

    def stored(self):
        return json.loads((self.dir / "agents.json").read_text(encoding="utf-8"))

    def tiny(self, body):
        path = fake_claude.executable(self.tmp / "tiny", body)
        os.environ["NFLOW_CLAUDE"] = str(path)
        return path

    def assertFails(self, call, *args, text=None):
        with self.assertRaises(NflowError) as cm:
            call(*args)
        self.assertEqual("claude_failed", cm.exception.code)
        if text:
            self.assertIn(text, cm.exception.message)


class AgentsTests(ClaudeCliTestCase):
    def test_binary_env_and_default(self):
        with mock.patch.dict(os.environ, {"NFLOW_CLAUDE": "/x/claude"}):
            self.assertEqual("/x/claude", claude_cli.binary())
        with mock.patch.dict(os.environ, {"NFLOW_CLAUDE": ""}):
            self.assertEqual("claude", claude_cli.binary())
        with mock.patch.dict(os.environ):
            os.environ.pop("NFLOW_CLAUDE")
            self.assertEqual("claude", claude_cli.binary())

    def test_constants(self):
        self.assertEqual(0.5, claude_cli.POLL_SECONDS)
        self.assertEqual(30, claude_cli.START_SECONDS)

    def test_one_all_call(self):
        items = [fake_claude.agent("s1", self.tmp), fake_claude.agent("s2", self.tmp, kind="background"),
                 fake_claude.agent("s3", self.tmp, kind="background", pid=None)]
        fake_claude.set_agents(self.dir, items)
        self.assertEqual(items, claude_cli.agents())
        self.assertEqual(["agents --json --all"], fake_claude.calls(self.dir))

    def test_non_dict_items_dropped(self):
        item = fake_claude.agent("s1", self.tmp)
        fake_claude.set_agents(self.dir, [item, 5, "x", None, [1]])
        self.assertEqual([item], claude_cli.agents())

    def test_odd_rows_pass_through(self):
        no_pid = fake_claude.agent("a", self.tmp, kind="background")
        del no_pid["pid"]
        bare = {"pid": 1}
        weird = fake_claude.agent("c", self.tmp, kind="weird")
        odd_cwd = fake_claude.agent("d", self.tmp)
        odd_cwd["cwd"] = 5
        stopped = fake_claude.agent("e", self.tmp, kind="background", pid=None)
        items = [no_pid, bare, weird, odd_cwd, stopped]
        fake_claude.set_agents(self.dir, items)
        self.assertEqual(items, claude_cli.agents())
        self.assertIsNone(stopped["pid"])
        self.assertEqual("stopped", stopped["state"])

    def test_binary_failure_and_bad_json(self):
        (self.dir / "agents_fail").write_text("", encoding="utf-8")
        self.assertFails(claude_cli.agents, text="fake: agents failed")
        (self.dir / "agents_fail").unlink()
        for text in ("{}", "not json"):
            (self.dir / "agents.json").write_text(text, encoding="utf-8")
            self.assertFails(claude_cli.agents)
        with mock.patch.dict(os.environ, {"NFLOW_CLAUDE": str(self.tmp / "nope")}):
            self.assertFails(claude_cli.agents)


class ProgramTests(ClaudeCliTestCase):
    def started(self, windows, *folders, binary=""):
        """The program `_run` starts, with `folders` as PATH and a claude.cmd in the current folder."""
        repo = self.tmp / "repo"
        repo.mkdir(exist_ok=True)
        (repo / "claude.cmd").write_text("", encoding="utf-8")
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(repo)
        done = subprocess.CompletedProcess([], 0, "", "")
        env = {"NFLOW_CLAUDE": binary, "PATH": os.pathsep.join(map(str, folders)), "PATHEXT": ".EXE;.CMD"}
        with mock.patch.object(claude_cli, "_WINDOWS", windows), mock.patch.dict(os.environ, env), \
                mock.patch.object(subprocess, "run", return_value=done) as run:
            claude_cli.stop("x")
        return run.call_args.args[0][0]

    def test_windows_starts_the_file_on_path(self):
        npm = self.tmp / "npm"
        npm.mkdir()
        (npm / "claude.cmd").write_text("", encoding="utf-8")
        for folders in ((npm,), (".", "", self.tmp, npm), (f'"{npm}"',)):
            with self.subTest(folders=folders):
                self.assertEqual(str(npm / "claude.cmd"), self.started(True, *folders))

    def test_windows_never_starts_a_file_of_the_current_folder(self):
        with self.assertRaises(NflowError) as caught:
            self.started(True, ".", "")
        self.assertEqual("claude_failed", caught.exception.code)

    def test_windows_keeps_a_configured_path(self):
        path = str(self.tmp / "own" / "claude.cmd")
        self.assertEqual(path, self.started(True, binary=path))

    def test_posix_does_not_search(self):
        self.assertEqual("claude", self.started(False))

    def test_missing_binary_fails(self):
        for windows in (True, False):
            with self.subTest(windows=windows), mock.patch.object(claude_cli, "_WINDOWS", windows), \
                    mock.patch.dict(os.environ, {"NFLOW_CLAUDE": str(self.tmp / "nope")}):
                self.assertFails(claude_cli.agents)


class BackgroundTests(ClaudeCliTestCase):
    def fast(self, start=1):
        patch = mock.patch.multiple(claude_cli, START_SECONDS=start, POLL_SECONDS=0.05)
        patch.start()
        self.addCleanup(patch.stop)

    def test_returns_id_and_pid(self):
        cwd = self.tmp / "work"
        cwd.mkdir()
        self.assertEqual({"id": "bg1", "pid": 5001}, claude_cli.background(cwd, "nflow-K-1-W1", "/nflow:build K-1 W1"))
        self.assertEqual({"id": "bg2", "pid": 5002}, claude_cli.background(cwd, "other", "p"))
        self.assertEqual({"pid": 5001, "cwd": os.path.realpath(cwd), "kind": "background",
                          "sessionId": "sess-bg1", "name": "nflow-K-1-W1", "status": "busy",
                          "startedAt": 1700000000001, "id": "bg1"}, self.stored()[0])
        self.assertEqual(["--bg -n nflow-K-1-W1 /nflow:build K-1 W1", "agents --json --all",
                          "--bg -n other p", "agents --json --all"], fake_claude.calls(self.dir))

    def test_waits_for_its_own_pid(self):
        self.fast()
        (self.dir / "bg_starting").write_text("2", encoding="utf-8")
        self.assertEqual({"id": "bg1", "pid": 5001}, claude_cli.background(self.tmp, "n", "p"))
        self.assertEqual(["--bg -n n p"] + ["agents --json --all"] * 3, fake_claude.calls(self.dir))

    def test_on_id_before_listing(self):
        seen = []
        result = claude_cli.background(self.tmp, "n", "p", on_id=lambda id: seen.append((id, fake_claude.calls(self.dir))))
        self.assertEqual([("bg1", ["--bg -n n p"])], seen)
        self.assertEqual("bg1", result["id"])

    def test_pid_never_shows(self):
        self.fast()
        (self.dir / "bg_starting").write_text("1000", encoding="utf-8")
        self.assertEqual({"id": "bg1", "pid": None}, claude_cli.background(self.tmp, "n", "p"))
        calls = fake_claude.calls(self.dir)
        self.assertFalse([c for c in calls if c.startswith(("stop", "rm"))])
        self.assertEqual("bg1", self.stored()[0]["id"])

    def test_ignores_a_stuck_sibling(self):
        fake_claude.set_agents(self.dir, [fake_claude.agent("x", self.tmp, kind="background", starting_reads=1000)])
        self.assertEqual({"id": "bg1", "pid": 5001}, claude_cli.background(self.tmp, "n", "p"))

    def test_list_failure_returns_no_pid(self):
        self.tiny("import sys\n"
                  "if sys.argv[1] == '--bg':\n"
                  "    sys.stdout.buffer.write('backgrounded · zz · n\\n'.encode('utf-8'))\n"
                  "elif sys.argv[1] == 'agents':\n"
                  "    sys.stderr.write('read broke\\n')\n"
                  "    sys.exit(1)\n")
        self.assertEqual({"id": "zz", "pid": None}, claude_cli.background(self.tmp, "n", "p"))

    def test_bg_failure_no_callback(self):
        (self.dir / "bg_fail").write_text("W1\n", encoding="utf-8")
        seen = []
        self.assertFails(claude_cli.background, self.tmp, "n", "build W1", seen.append)
        self.assertEqual([], seen)

    def test_untrusted_hint(self):
        (self.dir / "bg_fail").write_text("W1\n", encoding="utf-8")
        with self.assertRaises(NflowError) as cm:
            claude_cli.background(self.tmp, "n", "build W1")
        self.assertEqual("claude_failed", cm.exception.code)
        self.assertIn(claude_cli.UNTRUSTED, cm.exception.message)
        self.assertIn("trust prompt", cm.exception.hint)
        self.assertEqual("bg2", claude_cli.background(self.tmp, "n", "build W2")["id"])

    def test_unparsable_output(self):
        self.tiny("print('hello')\n")
        self.assertFails(claude_cli.background, self.tmp, "n", "p")


class RespawnTests(ClaudeCliTestCase):
    def test_respawn(self):
        fake_claude.set_agents(self.dir, [fake_claude.agent("a", self.tmp, kind="background", pid=None)])
        claude_cli.respawn("b-a")
        row = self.stored()[0]
        self.assertEqual((6000, "idle"), (row["pid"], row["status"]))
        self.assertEqual(["respawn b-a"], fake_claude.calls(self.dir))

    def test_failure(self):
        fake_claude.set_agents(self.dir, [fake_claude.agent("a", self.tmp, kind="background")])
        self.assertFails(claude_cli.respawn, "unknown")
        (self.dir / "respawn_fail").write_text("", encoding="utf-8")
        self.assertFails(claude_cli.respawn, "b-a", text="fake: respawn failed")

    def test_stop_and_rm(self):
        fake_claude.set_agents(self.dir, [fake_claude.agent("a", self.tmp, kind="background"),
                                          fake_claude.agent("b", self.tmp, kind="background")])
        claude_cli.stop("b-a")
        self.assertEqual(["b-b"], [i["id"] for i in self.stored()])
        claude_cli.rm("b-b")
        claude_cli.rm("unknown")
        claude_cli.stop("unknown")
        self.assertEqual([], self.stored())

    def test_stop_failure(self):
        (self.dir / "stop_fail").write_text("", encoding="utf-8")
        self.assertFails(claude_cli.stop, "x", text="fake: stop failed")


class FakeTests(ClaudeCliTestCase):
    def run_fake(self, *args):
        return subprocess.run([self.fake, *args], capture_output=True, text=True, encoding="utf-8")

    def test_write_creates_and_keeps(self):
        self.fake = fake_claude.write(self.dir)
        self.assertIsInstance(self.fake, str)
        self.assertEqual(str(self.dir / fake_claude.FILE_NAME), self.fake)
        if os.name != "nt":
            self.assertEqual(0o755, (self.dir / "claude").stat().st_mode & 0o777)
            self.assertEqual("#!/usr/bin/env python3",
                             (self.dir / "claude").read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual([], self.stored())
        self.assertEqual([], fake_claude.calls(self.dir))
        fake_claude.set_agents(self.dir, [fake_claude.agent("a", self.tmp)])
        (self.dir / "calls.log").write_text("x\n", encoding="utf-8")
        self.assertEqual(self.fake, fake_claude.write(self.dir))
        self.assertEqual(1, len(self.stored()))
        self.assertEqual(["x"], fake_claude.calls(self.dir))

    @unittest.skipIf(os.name == "nt", "the POSIX form of the helper")
    def test_executable_writes_a_python_script(self):
        path = fake_claude.executable(self.tmp / "hello", "print('hi')\n")
        self.assertEqual(self.tmp / "hello", path)
        self.assertEqual("#!/usr/bin/env python3\nprint('hi')\n", path.read_text(encoding="utf-8"))
        self.assertEqual(0o755, path.stat().st_mode & 0o777)

    def test_fake_behaviour(self):
        self.fake = fake_claude.write(self.dir)
        self.assertEqual([], claude_cli.agents())
        self.assertEqual("bg1", claude_cli.background(self.tmp, "n", "p")["id"])
        self.assertEqual(["agents --json --all", "--bg -n n p", "agents --json --all"], fake_claude.calls(self.dir))
        unknown = self.run_fake("bogus")
        self.assertEqual(2, unknown.returncode)
        self.assertIn("fake: unknown command", unknown.stderr)
        for command in ("stop", "rm"):
            self.assertEqual(0, self.run_fake(command, "zzz").returncode)

    def test_all_flag_and_respawn(self):
        self.fake = fake_claude.write(self.dir)
        live = fake_claude.agent("a", self.tmp)
        stopped = fake_claude.agent("b", self.tmp, kind="background", pid=None)
        other = fake_claude.agent("c", self.tmp, kind="background", pid=None)
        fake_claude.set_agents(self.dir, [live, stopped, other])
        self.assertEqual([live, stopped, other], json.loads(self.run_fake("agents", "--json", "--all").stdout))
        self.assertEqual([live], json.loads(self.run_fake("agents", "--json").stdout))
        self.assertEqual(0, self.run_fake("respawn", "b-b").returncode)
        self.assertEqual(0, self.run_fake("respawn", "b-c").returncode)
        self.assertEqual([6000, 6001], [i["pid"] for i in self.stored()[1:]])
        self.assertEqual(["idle", "idle"], [i["status"] for i in self.stored()[1:]])
        self.assertEqual(3, len(json.loads(self.run_fake("agents", "--json").stdout)))
        self.assertEqual(1, self.run_fake("respawn", "nope").returncode)
        (self.dir / "respawn_fail").write_text("", encoding="utf-8")
        self.assertEqual(1, self.run_fake("respawn", "b-b").returncode)
        (self.dir / "agents_fail").write_text("", encoding="utf-8")
        for extra in ([], ["--all"]):
            self.assertEqual(1, self.run_fake("agents", "--json", *extra).returncode)

    def test_agent_helper_stopped_row(self):
        stopped = fake_claude.agent("a", self.tmp, kind="background", pid=None)
        self.assertEqual((None, None, "stopped"), (stopped["pid"], stopped["status"], stopped["state"]))
        live = fake_claude.agent("b", self.tmp, kind="background")
        self.assertEqual((7000, "idle", "idle"), (live["pid"], live["status"], live["state"]))
        plain = fake_claude.agent("c", self.tmp, pid=None)
        self.assertEqual((None, None), (plain["pid"], plain["status"]))
        self.assertNotIn("state", plain)

    def test_fake_passes_non_list_and_plain_lists_through(self):
        self.fake = fake_claude.write(self.dir)
        plain = json.dumps([fake_claude.agent("a", self.tmp), {"x": 1}], indent=2)
        for text in ("{}", "not json", plain):
            (self.dir / "agents.json").write_text(text, encoding="utf-8")
            self.assertEqual(text, self.run_fake("agents", "--json", "--all").stdout)
            self.assertEqual(text, (self.dir / "agents.json").read_text(encoding="utf-8"))

    def test_fake_starting_reads_count_down(self):
        self.fake = fake_claude.write(self.dir)
        starting = fake_claude.agent("a", self.tmp, kind="background", starting_reads=2)
        plain = fake_claude.agent("b", self.tmp)
        fake_claude.set_agents(self.dir, [starting, plain])
        hidden = {k: v for k, v in starting.items() if k not in ("pid", "status", "startingReads")}
        shown = {k: v for k, v in starting.items() if k != "startingReads"}
        read = lambda: json.loads(self.run_fake("agents", "--json", "--all").stdout)
        self.assertEqual([hidden, plain], read())
        self.assertEqual(1, self.stored()[0]["startingReads"])
        self.assertEqual([hidden, plain], read())
        self.assertNotIn("startingReads", self.stored()[0])
        self.assertEqual([shown, plain], read())

    def test_fake_bg_starting(self):
        self.fake = fake_claude.write(self.dir)
        (self.dir / "bg_starting").write_text("3\n", encoding="utf-8")
        self.assertEqual(0, self.run_fake("--bg", "-n", "n", "p").returncode)
        item = self.stored()[0]
        self.assertEqual(3, item["startingReads"])
        self.assertEqual(5001, item["pid"])
        fake_claude.set_agents(self.dir, [])
        (self.dir / "bg_starting").write_text("0", encoding="utf-8")
        self.run_fake("--bg", "-n", "n", "p")
        self.assertNotIn("startingReads", self.stored()[0])
        fake_claude.set_agents(self.dir, [])
        (self.dir / "bg_starting").unlink()
        self.run_fake("--bg", "-n", "n", "p")
        self.assertNotIn("startingReads", self.stored()[0])

    def test_agent_starting_reads(self):
        self.assertEqual(2, fake_claude.agent("a", self.tmp, starting_reads=2)["startingReads"])
        self.assertNotIn("startingReads", fake_claude.agent("a", self.tmp))
        self.assertNotIn("startingReads", fake_claude.agent("a", self.tmp, starting_reads=0))

    def test_fake_docstring(self):
        for word in ("bg_starting", "startingReads", "respawn_fail", "--all"):
            self.assertIn(word, fake_claude.__doc__)

    def test_fake_cli(self):
        script = str(SCRIPTS / "fake_claude.py")
        out = subprocess.run([sys.executable, script, str(self.tmp / "cli")], capture_output=True, text=True,
                             encoding="utf-8")
        self.assertEqual(0, out.returncode)
        self.assertEqual((self.tmp / "cli" / fake_claude.FILE_NAME).as_posix(), out.stdout.strip())
        self.assertTrue(os.access(out.stdout.strip(), os.X_OK))
        for extra in ([], ["a", "b"]):
            out = subprocess.run([sys.executable, script, *extra], capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(2, out.returncode)
            self.assertIn("usage", out.stderr)


class TraceTests(ClaudeCliTestCase):
    def setUp(self):
        super().setUp()
        patch = mock.patch.dict(os.environ, {"NFLOW_HOME": str(self.tmp / "home")})
        patch.start()
        self.addCleanup(patch.stop)
        for name in ("CLAUDE_CODE_SESSION_ID", "CLAUDE_PID", "CLAUDE_JOB_DIR"):
            os.environ.pop(name, None)
        self.key_dir = self.tmp / "home" / "KEY-1"
        self.key_dir.mkdir(parents=True)
        trace.set_key("KEY-1")
        self.addCleanup(trace.set_key, None)

    def lines(self):
        path = self.key_dir / "trace.jsonl"
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []

    def test_each_call_leaves_a_line(self):
        fake_claude.set_agents(self.dir, [fake_claude.agent("a", self.tmp, kind="background", pid=None)])
        calls = [(claude_cli.agents, (), ["agents", "--json", "--all"]),
                 (claude_cli.respawn, ("b-a",), ["respawn", "b-a"]),
                 (claude_cli.stop, ("b-a",), ["stop", "b-a"]),
                 (claude_cli.rm, ("b-a",), ["rm", "b-a"])]
        for call, args, expected in calls:
            before = len(self.lines())
            call(*args)
            new = self.lines()[before:]
            self.assertEqual(1, len(new))
            self.assertEqual(("claude", expected, 0, ""), (new[0]["kind"], new[0]["args"], new[0]["exit"], new[0]["stderr"]))
            self.assertIsInstance(new[0]["ms"], int)
        before = len(self.lines())
        claude_cli.background(self.tmp, "n", "p")
        new = self.lines()[before:]
        self.assertEqual(["--bg", "-n", "n"], new[0]["args"][:3])
        self.assertEqual([["agents", "--json", "--all"]], [line["args"] for line in new[1:]])

    def test_failed_call_line(self):
        self.tiny("import sys\nsys.stderr.write('boom\\n')\nsys.exit(3)\n")
        self.assertFails(claude_cli.stop, "x", text="boom")
        [line] = self.lines()
        self.assertEqual(("claude", ["stop", "x"], 3, "boom"), (line["kind"], line["args"], line["exit"], line["stderr"]))

    def test_missing_binary_line(self):
        with mock.patch.dict(os.environ, {"NFLOW_CLAUDE": str(self.tmp / "nope")}):
            self.assertFails(claude_cli.agents)
        [line] = self.lines()
        self.assertIsNone(line["exit"])
        self.assertTrue(line["stderr"])
        self.assertLessEqual(len(line["stderr"]), 500)

    def test_stderr_cut_to_500(self):
        self.tiny("import sys\nsys.stderr.write('x' * 600)\nsys.exit(1)\n")
        self.assertFails(claude_cli.agents)
        [line] = self.lines()
        self.assertEqual("x" * 500, line["stderr"])

    def test_no_key_writes_nothing(self):
        trace.set_key(None)
        claude_cli.agents()
        self.assertFalse((self.key_dir / "trace.jsonl").exists())
        self.assertEqual([], list(self.key_dir.iterdir()))

    def test_session_from_env(self):
        claude_cli.agents()
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": "sess-t"}):
            claude_cli.agents()
        self.assertEqual([None, "sess-t"], [line["session"] for line in self.lines()])


if __name__ == "__main__":
    unittest.main()
