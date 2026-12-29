"""Unit tests for utils/errors.py, utils/entry.py, utils/cli.py parse_opts and the key and session id raises."""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import journal_fixtures as jf
from utils import cli, paths, roles, trace
from utils.errors import CODES, NflowError, Block

SCRIPTS = Path(__file__).resolve().parent
EXPECTED_CODES = {
    "usage", "old_layout", "unknown_task", "unknown_workspace", "unknown_status", "unknown_commit",
    "invalid_argument",
    "no_tasks", "prd_missing", "not_approved", "invalid_prd", "invalid_task", "invalid_plan",
    "archive_exists", "task_live", "uncovered_commits", "no_prompt", "seal_mismatch",
    "worktree_conflict", "worktree_failed",
    "invalid_transition", "note_required", "evidence_required", "review_required", "check_failed",
    "attempt_cap", "open_tasks",
    "wrong_branch", "wrong_repo", "not_a_checkout", "no_workspace", "waiting_on_tasks",
    "waiting_on_base", "not_claimable",
    "generated_file", "frozen_archive", "journal_protected", "seal_protected", "live_prd",
    "registered_task", "other_workspace", "misplaced_plan",
    "user_only", "leader_held", "worker_held", "not_leader", "claude_failed", "launch_failed", "no_worker", "clean_incomplete",
    "git_failed", "journal_corrupt", "io_failed", "internal",
    "leader_routes", "workspace_removed", "use_bash",
}


class ScriptBase(unittest.TestCase):
    """Runs a script written by the test, with NFLOW_HOME in a temp dir."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.home = self.tmp / "home"
        self.log = self.home / "errors.jsonl"

    def run_script(self, body, stdin="", home=None, env_extra=None, args=(), text=True):
        script = self.tmp / "tool.py"
        script.write_text(f"import sys\nsys.path.insert(0, {str(SCRIPTS)!r})\n"
                          "from utils import entry\nfrom utils.errors import NflowError, Block\n" + body, encoding="utf-8")
        env = {k: v for k, v in os.environ.items()
               if k not in ("CLAUDE_CODE_SESSION_ID", "CLAUDE_PID", "CLAUDE_JOB_DIR")}
        env["NFLOW_HOME"] = str(home or self.home)
        env.update(env_extra or {})
        return subprocess.run([sys.executable, str(script), *args], input=stdin, env=env,
                              capture_output=True, text=text, encoding="utf-8" if text else None)

    def log_lines(self):
        return self.log.read_text(encoding="utf-8").splitlines() if self.log.exists() else []


class ErrorsTests(unittest.TestCase):
    def test_attributes(self):
        e = NflowError("note_required", "needs a note", hint="pass --note", result={"a": 1})
        self.assertEqual(("note_required", "needs a note", "pass --note", {"a": 1}),
                         (e.code, e.message, e.hint, e.result))
        self.assertEqual("needs a note", str(e))
        plain = NflowError("usage", "u")
        self.assertIsNone(plain.hint)
        self.assertIsNone(plain.result)

    def test_hierarchy(self):
        self.assertTrue(issubclass(NflowError, ValueError))
        self.assertTrue(issubclass(Block, NflowError))
        self.assertEqual("generated_file", Block("generated_file", "x").code)

    def test_unknown_code_raises_key_error(self):
        with self.assertRaises(KeyError):
            NflowError("nope", "x")

    def test_codes_are_the_catalog(self):
        self.assertIsInstance(CODES, frozenset)
        self.assertEqual(EXPECTED_CODES, CODES)
        self.assertEqual(57, len(CODES))


class CliTests(ScriptBase):
    def test_return_values(self):
        for body, out in (("{'a': 1}", '{"a": 1}\n'), ("[]", "[]\n"), ("'text'", "text\n"), ("None", "")):
            with self.subTest(body=body):
                r = self.run_script(f"entry.cli(lambda argv: {body})")
                self.assertEqual((0, out, ""), (r.returncode, r.stdout, r.stderr))
                self.assertFalse(self.log.exists())

    def test_argv_is_passed(self):
        r = self.run_script("entry.cli(lambda argv: argv)")
        self.assertEqual("[]\n", r.stdout)

    def test_refusal_with_message_and_hint(self):
        r = self.run_script("def run(argv):\n    raise NflowError('not_approved', 'one\\ntwo', hint='fix it')\n"
                            "entry.cli(run)")
        self.assertEqual(1, r.returncode)
        self.assertEqual("", r.stdout)
        self.assertEqual("error[not_approved]: one\nerror[not_approved]: two\nhint: fix it\n", r.stderr)
        self.assertFalse(self.log.exists())

    def test_usage_exits_2(self):
        r = self.run_script("def run(argv):\n    raise NflowError('usage', 'a\\nb')\nentry.cli(run)")
        self.assertEqual(2, r.returncode)
        self.assertEqual("error[usage]: a\nerror[usage]: b\n", r.stderr)

    def test_result_is_printed_before_the_error(self):
        r = self.run_script("def run(argv):\n    raise NflowError('open_tasks', 'x', result={'open': ['T1']})\n"
                            "entry.cli(run)")
        self.assertEqual(1, r.returncode)
        self.assertEqual('{"open": ["T1"]}\n', r.stdout)
        self.assertEqual("error[open_tasks]: x\n", r.stderr)

    def test_bug_exits_3_and_is_logged(self):
        for exc in ("RuntimeError('a\\nb')", "ValueError('a\\nb')"):
            with self.subTest(exc=exc):
                r = self.run_script(f"def run(argv):\n    raise {exc}\nentry.cli(run)")
                kind = exc.split("(")[0]
                self.assertEqual(3, r.returncode)
                self.assertEqual("", r.stdout)
                self.assertEqual(f"error[internal]: {kind}: a; b\n", r.stderr)
                last = json.loads(self.log_lines()[-1])
                self.assertEqual(("cli", "internal", f"{kind}: a; b"),
                                 (last["family"], last["code"], last["message"]))


class HookTests(ScriptBase):
    def test_unusable_stdin_is_a_bug(self):
        for stdin in ("not json", "", "[]"):
            with self.subTest(stdin=stdin):
                before = len(self.log_lines())
                r = self.run_script("entry.hook(lambda data: None)", stdin=stdin)
                self.assertEqual(1, r.returncode)
                self.assertEqual("", r.stdout)
                self.assertEqual(1, len(r.stderr.splitlines()))
                self.assertTrue(r.stderr.startswith("nflow tool.py: [internal] "), r.stderr)
                self.assertEqual(before + 1, len(self.log_lines()))

    def test_dict_is_printed(self):
        r = self.run_script("entry.hook(lambda data: {'got': data['x']})", stdin='{"x": 1}')
        self.assertEqual((0, '{"got": 1}\n', ""), (r.returncode, r.stdout, r.stderr))

    def test_none_prints_nothing(self):
        r = self.run_script("entry.hook(lambda data: None)", stdin="{}")
        self.assertEqual((0, "", ""), (r.returncode, r.stdout, r.stderr))

    def test_block_in_stderr_mode(self):
        r = self.run_script("def h(data):\n    raise Block('generated_file', 'do not edit')\nentry.hook(h)",
                            stdin="{}")
        self.assertEqual((2, "", "[generated_file] do not edit\n"), (r.returncode, r.stdout, r.stderr))

    def test_block_in_deny_mode(self):
        r = self.run_script("def h(data):\n    raise Block('generated_file', 'do not edit')\n"
                            "entry.hook(h, block='deny')", stdin="{}")
        self.assertEqual(0, r.returncode)
        self.assertEqual("", r.stderr)
        self.assertEqual({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                                 "permissionDecisionReason": "[generated_file] do not edit"}},
                         json.loads(r.stdout))

    def test_non_block_nflow_error_is_a_bug(self):
        for mode in ("stderr", "deny"):
            with self.subTest(mode=mode):
                r = self.run_script("def h(data):\n    raise NflowError('usage', 'x\\ny')\n"
                                    f"entry.hook(h, block={mode!r})", stdin='{"session_id": "s-1"}')
                self.assertEqual((1, ""), (r.returncode, r.stdout))
                self.assertEqual("nflow tool.py: [internal] NflowError: x; y\n", r.stderr)
                self.assertEqual("s-1", json.loads(self.log_lines()[-1])["session"])
                self.assertEqual("hook", json.loads(self.log_lines()[-1])["family"])


class InjectTests(ScriptBase):
    def test_dict_is_printed(self):
        r = self.run_script("entry.inject(lambda argv: {'a': 1})")
        self.assertEqual((0, '{"a": 1}\n', ""), (r.returncode, r.stdout, r.stderr))

    def test_nflow_error_is_reported_in_json(self):
        r = self.run_script("def run(argv):\n    raise NflowError('usage', 'x')\nentry.inject(run)")
        self.assertEqual(0, r.returncode)
        self.assertEqual({"error": {"code": "usage", "message": "x", "hint": None}}, json.loads(r.stdout))
        self.assertFalse(self.log.exists())

    def test_bug_is_reported_and_logged(self):
        r = self.run_script("def run(argv):\n    raise RuntimeError('boom')\nentry.inject(run)")
        self.assertEqual(0, r.returncode)
        self.assertEqual({"error": {"code": "internal", "message": "RuntimeError: boom", "hint": None}},
                         json.loads(r.stdout))
        last = json.loads(self.log_lines()[-1])
        self.assertEqual(("inject", "internal", "RuntimeError: boom"),
                         (last["family"], last["code"], last["message"]))


class EncodingTests(ScriptBase):
    CP1252 = {"PYTHONIOENCODING": "cp1252"}

    def test_hook_stdin_is_utf8_whatever_the_locale(self):
        r = self.run_script("entry.hook(lambda data: {'got': data['x']})", stdin='{"x": "\u1edd"}'.encode("utf-8"),
                            env_extra=self.CP1252, text=False)
        self.assertEqual(0, r.returncode, r.stderr)
        self.assertEqual({"got": "\u1edd"}, json.loads(r.stdout))

    def test_windows_output_is_utf8_whatever_the_locale(self):
        r = self.run_script("entry._WINDOWS = True\nentry.cli(lambda argv: '\\u1edd')", stdin=b"",
                            env_extra=self.CP1252, text=False)
        self.assertEqual((0, "\u1edd\n".encode("utf-8")), (r.returncode, r.stdout), r.stderr)


class JsonLineTests(unittest.TestCase):
    VALUE = {"worktree": "C:\\a b\\c", "n": ["D:\\x"], "text": "see C:\\a"}

    def test_drive_paths_get_slashes_on_windows(self):
        from utils import entry
        with mock.patch.object(entry, "_WINDOWS", True):
            self.assertEqual({"worktree": "C:/a b/c", "n": ["D:/x"], "text": "see C:\\a"},
                             json.loads(entry.json_line(self.VALUE)))

    def test_values_are_untouched_elsewhere(self):
        from utils import entry
        with mock.patch.object(entry, "_WINDOWS", False):
            self.assertEqual(json.dumps(self.VALUE), entry.json_line(self.VALUE))

    def test_scripts_build_no_json_lines_of_their_own(self):
        for name in ("worktree.py", "leader/start.py", "clean.py"):
            with self.subTest(name=name):
                self.assertNotIn("json.dumps", (SCRIPTS / name).read_text(encoding="utf-8"))


class LogTests(ScriptBase):
    def test_line_keys(self):
        r = self.run_script("entry.log_error('cli', 'internal', 'm')")
        self.assertEqual(0, r.returncode, r.stderr)
        line = json.loads(self.log_lines()[0])
        self.assertEqual({"ts", "script", "family", "code", "message", "session", "cwd"}, set(line))
        self.assertEqual(("tool.py", "cli", "internal", "m", None),
                         (line["script"], line["family"], line["code"], line["message"], line["session"]))

    def test_session_from_argument_then_env(self):
        self.run_script("entry.log_error('hook', 'internal', 'm', session='from-arg')")
        self.assertEqual("from-arg", json.loads(self.log_lines()[0])["session"])
        self.run_script("entry.log_error('hook', 'internal', 'm')",
                        env_extra={"CLAUDE_CODE_SESSION_ID": "from-env"})
        self.assertEqual("from-env", json.loads(self.log_lines()[1])["session"])

    def test_failed_write_changes_nothing(self):
        not_a_dir = self.tmp / "file"
        not_a_dir.write_text("", encoding="utf-8")
        r = self.run_script("entry.log_error('cli', 'internal', 'm')", home=not_a_dir)
        self.assertEqual((0, "", ""), (r.returncode, r.stdout, r.stderr))
        r = self.run_script("def run(argv):\n    raise RuntimeError('x')\nentry.cli(run)", home=not_a_dir)
        self.assertEqual((3, "", "error[internal]: RuntimeError: x\n"), (r.returncode, r.stdout, r.stderr))
        r = self.run_script("entry.cli(lambda argv: {'ok': 1})", home=not_a_dir)
        self.assertEqual((0, '{"ok": 1}\n'), (r.returncode, r.stdout))


class TraceTests(ScriptBase):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.dict(os.environ, {"NFLOW_HOME": str(self.home)})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(trace.set_key, None)
        self.key_dir = self.home / "KEY-1"
        self.key_dir.mkdir(parents=True)
        (self.key_dir / "journal.jsonl").write_text("", encoding="utf-8")

    def lines(self, key="KEY-1"):
        path = self.home / key / "trace.jsonl"
        return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []

    def hook_payload(self):
        return json.dumps({"session_id": "sid-t", "hook_event_name": "PreToolUse", "tool_name": "Bash"})

    def test_cli_ok_line(self):
        r = self.run_script("entry.cli(lambda argv: {'a': 1})", args=("KEY-1",))
        self.assertEqual((0, '{"a": 1}\n', ""), (r.returncode, r.stdout, r.stderr))
        (line,) = self.lines()
        self.assertEqual("run", line["kind"])
        self.assertEqual(("tool.py", "cli", 0, None, ["KEY-1"]),
                         (line["script"], line["family"], line["exit"], line["code"], line["args"]))

    def test_no_key_writes_nothing(self):
        for body, stdin in (("entry.cli(lambda argv: None)", ""), ("entry.inject(lambda argv: {})", ""),
                            ("entry.hook(lambda p: None)", "{}")):
            with self.subTest(body=body):
                self.run_script(body, stdin=stdin)
                self.assertEqual([], self.lines())
                self.assertFalse((self.key_dir / ".trace.lock").exists())

    def test_one_line_per_run(self):
        self.run_script("entry.cli(lambda argv: None)", args=("KEY-1",))
        self.run_script("entry.inject(lambda argv: {})", args=("KEY-1",))
        jf.role_record("KEY-1", session="sid-t")
        self.run_script("entry.hook(lambda p: None)", stdin=self.hook_payload())
        self.assertEqual(["cli", "inject", "hook"], [l["family"] for l in self.lines()])

    def test_key_from_argument(self):
        self.run_script("entry.inject(lambda argv: {})", args=("other", "KEY-1"))
        self.assertEqual(1, len(self.lines()))

    def test_key_from_worker_record_for_hook(self):
        jf.role_record("KEY-1", session="sid-t")
        self.run_script("entry.hook(lambda p: None)", stdin=self.hook_payload())
        (line,) = self.lines()
        self.assertEqual(("hook", "sid-t", "PreToolUse", "Bash", "allow"),
                         (line["family"], line["session"], line["event"], line["tool"], line["decision"]))

    def test_key_from_one_led_key(self):
        jf.role_record("KEY-1", role="leader", skill="leader", workspace=None, session="sid-l")
        self.run_script("entry.cli(lambda argv: None)", env_extra={"CLAUDE_CODE_SESSION_ID": "sid-l"})
        (line,) = self.lines()
        self.assertEqual("sid-l", line["session"])

    def test_key_created_by_the_script_is_traced(self):
        body = ("def run(argv):\n    import os\n"
                "    d = os.path.join(os.environ['NFLOW_HOME'], 'NEW-1')\n"
                "    os.makedirs(d)\n    open(os.path.join(d, 'journal.jsonl'), 'w').close()\n"
                "entry.cli(run)")
        self.run_script(body, args=("NEW-1",))
        self.assertEqual(1, len(self.lines("NEW-1")))

    def test_plans_state_traces_new_key(self):
        repo = self.tmp / "repo"
        repo.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
        env = {k: v for k, v in os.environ.items()
               if k not in ("CLAUDE_CODE_SESSION_ID", "CLAUDE_PID", "CLAUDE_JOB_DIR")}
        env["NFLOW_HOME"] = str(self.home)
        subprocess.run([sys.executable, str(SCRIPTS / "plans" / "state.py"), "sid-new", "NEW-1"],
                       cwd=repo, env=env, capture_output=True, text=True, encoding="utf-8")
        (line,) = self.lines("NEW-1")
        self.assertEqual(("plans/state.py", "inject"), (line["script"], line["family"]))

    def test_cli_exit_and_code(self):
        cases = (("None", 0, None),
                 ("raise NflowError('not_approved', 'x')", 1, "not_approved"),
                 ("raise NflowError('usage', 'x')", 2, "usage"),
                 ("raise RuntimeError('x')", 3, "internal"))
        for raised, exit_code, code in cases:
            with self.subTest(raised=raised):
                self.run_script(f"def run(argv):\n    {raised}\nentry.cli(run)", args=("KEY-1",))
                line = self.lines()[-1]
                self.assertEqual((exit_code, code), (line["exit"], line["code"]))

    def test_inject_exit_and_code(self):
        cases = (("None", None), ("raise NflowError('usage', 'x')", "usage"),
                 ("raise RuntimeError('x')", "internal"))
        for raised, code in cases:
            with self.subTest(raised=raised):
                self.run_script(f"def run(argv):\n    {raised}\nentry.inject(run)", args=("KEY-1",))
                line = self.lines()[-1]
                self.assertEqual((0, code), (line["exit"], line["code"]))

    def test_script_is_relative_to_scripts_dir(self):
        from utils import entry
        with mock.patch.object(sys, "argv", [str(SCRIPTS / "leader" / "start.py")]):
            self.assertEqual("leader/start.py", entry._script_path())
        with mock.patch.object(sys, "argv", ["/elsewhere/tool.py"]):
            self.assertEqual("tool.py", entry._script_path())

    def test_ms_cwd_args(self):
        self.run_script("entry.cli(lambda argv: None)", args=("KEY-1", "x" * 300))
        (line,) = self.lines()
        self.assertIsInstance(line["ms"], int)
        self.assertEqual(os.getcwd(), line["cwd"])
        self.assertEqual(["KEY-1", "x" * 200], line["args"])

    def test_hook_decisions(self):
        jf.role_record("KEY-1", session="sid-t")
        raise_block = "def h(p):\n    raise Block('journal_protected', 'x')\n"
        cases = (
            ("entry.hook(lambda p: None)", 0, None, "allow"),
            ("entry.hook(lambda p: {'decision': 'block', 'reason': 'r'})", 0, None, "block"),
            ("entry.hook(lambda p: {'hookSpecificOutput': {'permissionDecision': 'ask'}})", 0, None, "ask"),
            ("entry.hook(lambda p: {'hookSpecificOutput': {'permissionDecision': 'deny'}})", 0, None, "deny"),
            (raise_block + "entry.hook(h, block='deny')", 0, "journal_protected", "deny"),
            (raise_block + "entry.hook(h)", 2, "journal_protected", "block"),
            ("def h(p):\n    raise RuntimeError('x')\nentry.hook(h)", 1, "internal", "error"),
        )
        for body, exit_code, code, decision in cases:
            with self.subTest(body=body):
                self.run_script(body, stdin=self.hook_payload())
                line = self.lines()[-1]
                self.assertEqual((exit_code, code, decision), (line["exit"], line["code"], line["decision"]))

    def test_tracing_failure_changes_nothing(self):
        self.key_dir.chmod(0o500)
        self.addCleanup(self.key_dir.chmod, 0o700)
        r = self.run_script("entry.cli(lambda argv: {'ok': 1})", args=("KEY-1",))
        self.assertEqual((0, '{"ok": 1}\n', ""), (r.returncode, r.stdout, r.stderr))
        r = self.run_script("def run(argv):\n    raise NflowError('usage', 'x')\nentry.cli(run)", args=("KEY-1",))
        self.assertEqual((2, "", "error[usage]: x\n"), (r.returncode, r.stdout, r.stderr))

    def test_current_key_cleared(self):
        from utils import entry
        seen = []

        def run(argv):
            seen.append(trace.current())
            return {}

        with mock.patch.object(sys, "argv", ["tool.py", "KEY-1"]), contextlib.redirect_stdout(io.StringIO()):
            entry.inject(run)
        self.assertEqual(["KEY-1"], seen)
        self.assertIsNone(trace.current())
        self.assertEqual(1, len(self.lines()))

        def refuse(argv):
            raise NflowError("usage", "x")

        with mock.patch.object(sys, "argv", ["tool.py", "KEY-1"]), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                entry.cli(refuse)
        self.assertIsNone(trace.current())
        self.assertEqual(2, len(self.lines()))


class ParseOptsTest(unittest.TestCase):
    def test_valid_pairs(self):
        self.assertEqual({"--x": "1", "--y": "2"}, cli.parse_opts(["--x", "1", "--y", "2"], {"--x", "--y"}, "u"))
        self.assertEqual({}, cli.parse_opts([], {"--x"}, "u"))

    def test_bad_args_raise_usage(self):
        for rest in (["--x"], ["--z", "1"]):
            with self.subTest(rest=rest):
                with self.assertRaises(NflowError) as raised:
                    cli.parse_opts(rest, {"--x"}, "u")
                self.assertEqual(("usage", "u"), (raised.exception.code, raised.exception.message))

    def test_source_does_not_exit(self):
        self.assertNotIn("sys.exit", (SCRIPTS / "utils" / "cli.py").read_text(encoding="utf-8"))


class RaiseSiteTests(unittest.TestCase):
    def test_bad_key(self):
        with self.assertRaises(NflowError) as raised:
            paths.key_dir("bad key")
        self.assertEqual("invalid_argument", raised.exception.code)
        self.assertRegex(str(raised.exception), r"^invalid key 'bad key': must match ")

    def test_bad_session_id(self):
        with self.assertRaises(NflowError) as raised:
            roles.take("k", "worker", "build", "W1", jf.me("../x"), "/w")
        self.assertEqual("invalid_argument", raised.exception.code)
        self.assertEqual("invalid session id '../x'", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
