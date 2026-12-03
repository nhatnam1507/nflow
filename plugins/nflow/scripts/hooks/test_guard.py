"""Tests for hooks/guard.py. Run from plugins/nflow/scripts: python3 -m unittest"""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import ast
import io
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import journal_fixtures as jf
from hooks import guard
from test_old_layout import make_old_layout
from test_validate_prd import KEY, Base, prd_text
from utils import entry, journal, paths, roles, workspaces
from utils.errors import Block

GUARD = Path(__file__).resolve().parent / "guard.py"
WS = {"name": "repo", "repo": "repo", "branch": "feat/KEY-1-thing", "base": "main"}
OTHER_KEY = "KEY-2"


def add_key(key, repo):
    """Give the key an approved prd whose one repo is `repo`, and one planned task."""
    key_dir = paths.key_dir(key)
    key_dir.mkdir(parents=True, exist_ok=True)
    (key_dir / "prd.md").write_text(prd_text().replace("@ROOT@", str(repo)))
    jf.task(key, "T1")


def dotted(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return f"{dotted(node.value)}.{node.attr}"
    return ast.dump(node)


class GuardTest(unittest.TestCase):
    def test_is_protected(self):
        cases = [
            ("api/v1/api.pb.go", True),
            ("api/v1/api.pb.gw.go", True),
            ("cmd/wire_gen.go", True),
            ("graph/generated.go", True),
            ("graph/models_gen.go", True),
            ("db/query.gen.go", True),
            ("repo/mock_store.go", True),
            ("repo/store_mock.go", True),
            ("repo/mocks/store.go", True),
            ("repo/mock/store.go", True),
            ("graph/exported.graphql", True),
            ("exported.graphql", True),
            ("calc/add.go", False),
            ("calc/add_test.go", False),
            ("README.md", False),
            ("testdata/mock_response.json", False),
        ]
        for path, protected in cases:
            with self.subTest(path=path):
                self.assertEqual(guard.is_protected(path), protected)

    def test_bash_write_targets(self):
        cases = [
            ("echo x > api/v1/api.pb.go", True),
            ("echo x >> cmd/wire_gen.go", True),
            ("sed -i 's/a/b/' api/v1/api.pb.go", True),
            ("sed -i.bak -e 's/a/b/' repo/mocks/store.go", True),
            ("sed --in-place=.bak 's/a/b/' cmd/wire_gen.go", True),
            ("perl -pi -e 's/a/b/' cmd/wire_gen.go", True),
            ("echo x | tee graph/generated.go", True),
            ("npx -y get-graphql-schema http://localhost:5011/graphql > graph/exported.graphql", False),
            ("cd bff && get-graphql-schema http://x/graphql > graph/exported.graphql 2>&1", False),
            ("echo 'type Q' > graph/exported.graphql", True),
            ("cat schema.graphql >> exported.graphql", True),
            ("get-graphql-schema http://x/graphql | tee graph/exported.graphql", True),
            ("get-graphql-schema http://x/graphql > graph/exported.graphql && "
             "sed -i '' 's/a/b/' graph/exported.graphql", True),
            ("get-graphql-schema http://x/graphql > api/v1/api.pb.go", True),
            ("(cd bff; ./node_modules/.bin/get-graphql-schema http://x/graphql > graph/exported.graphql)", False),
            ("echo get-graphql-schema > graph/exported.graphql", True),
            ("get-graphql-schema http://x/graphql\necho x > graph/exported.graphql", True),
            ("diff graph/exported.graphql /tmp/new.graphql", False),
            ("grep Device graph/exported.graphql", False),
            ("cat api/v1/api.pb.go", False),
            ("grep Foo api/v1/api.pb.go > /tmp/out.txt", False),
            ("sed -n '1,5p' api/v1/api.pb.go", False),
            ("echo x > calc/add.go", False),
            ("go test ./...", False),
        ]
        for command, blocked in cases:
            with self.subTest(command=command):
                targets = guard.bash_write_targets(command)
                self.assertEqual(any(guard.is_protected(t) for t in targets), blocked, targets)

    def test_bash_write_targets_quoting_movers_and_token_ends(self):
        cases = [
            ("echo x >| ~/.nflow/K/journal.jsonl", ["~/.nflow/K/journal.jsonl"]),
            ('echo x > "journal.jsonl"', ["journal.jsonl"]),
            ("echo x > 'docs/prd-p1.md'", ["docs/prd-p1.md"]),
            ('echo x > "/Users/me/My Repo/api/v1/api.pb.go"', ["/Users/me/My Repo/api/v1/api.pb.go"]),
            ("mv new.go api/v1/api.pb.go", ["new.go", "api/v1/api.pb.go"]),
            ("cp x.md ~/.nflow/K/.archives.sha256", ["x.md", "~/.nflow/K/.archives.sha256"]),
            ("rm cmd/wire_gen.go", ["cmd/wire_gen.go"]),
            ('rsync -a src/ "graph/exported.graphql"', ["graph/exported.graphql"]),
            ("echo x > journal.jsonl.bak", []),
            ("echo x > prd-p1.md.tmp", []),
            ("echo x > notes.md; cat journal.jsonl", ["notes.md"]),
            ("rmdir journal.jsonl", []),
        ]
        for command, targets in cases:
            with self.subTest(command=command):
                self.assertEqual(guard.bash_write_targets(command), targets)

    def test_bash_write_targets_with_dirs(self):
        home = os.path.expanduser("~/z")
        cases = [
            ("echo x > a.go", "/w", [("a.go", "/w")]),
            ("cd /a && echo x > b.go; rm c.go", "/w", [("b.go", "/a"), ("c.go", "/a")]),
            ("cd /a \\\n&& echo x > b.go", "/w", [("b.go", "/a")]),
            ("cd /a\necho x > b.go", "/w", [("b.go", "/a")]),
            ("cd sub; echo x > b.go", "/w", [("b.go", "/w/sub")]),
            ("cd ../x; echo x > b.go", "/w/sub", [("b.go", "/w/x")]),
            ("cd ~/z; echo x > b.go", "/w", [("b.go", home)]),
            ('cd "/q r"; echo x > b.go', "/w", [("b.go", "/q r")]),
            ("cd 'q r'; echo x > b.go", "/w", [("b.go", "/w/q r")]),
            ("cd sub; echo x > b.go", None, [("b.go", None)]),
            ("cd /abs; echo x > b.go", None, [("b.go", "/abs")]),
            ("{ cd /a; echo x > b.go; }", "/w", [("b.go", None)]),
        ]
        for command, cwd, pairs in cases:
            with self.subTest(command=command, cwd=cwd):
                self.assertEqual(guard.bash_write_targets_with_dirs(command, cwd), pairs)

    def test_bash_write_targets_with_dirs_unknown_cd(self):
        for cd in ("cd", "cd -", "cd -P x", "cd a b", "cd $X", "cd `pwd`", 'cd "$X"', "cd a > f.txt",
                   "{ cd /a", "( cd /a", "then cd /a", "do cd /a", "else cd /a", "echo hi cd /a"):
            with self.subTest(cd=cd):
                self.assertEqual(guard.bash_write_targets_with_dirs(f"{cd}; echo x > b.go", "/w"),
                                 [("b.go", None)])
        # the part with the unknown cd still gets the base before it
        self.assertEqual(guard.bash_write_targets_with_dirs("cd /a; cd $X > c.go; rm d.go", "/w"),
                         [("c.go", "/a"), ("d.go", None)])

    def test_predicates_are_pure(self):
        forbidden = {"open", "subprocess", "socket", "urllib", "shutil", "os.system",
                     "read_text", "write_text"}
        tree = ast.parse(GUARD.read_text())
        funcs = {n.name: n for n in ast.walk(tree)
                 if isinstance(n, ast.FunctionDef)
                 and n.name in ("is_protected", "bash_write_targets", "bash_write_targets_with_dirs")}
        self.assertEqual(sorted(funcs), ["bash_write_targets", "bash_write_targets_with_dirs", "is_protected"])
        for name, func in funcs.items():
            with self.subTest(function=name):
                for call in (n for n in ast.walk(func) if isinstance(n, ast.Call)):
                    callee = dotted(call.func)
                    parts = set(callee.split(".")) | {callee}
                    self.assertFalse(parts & forbidden, f"{name} calls {callee}")


class GeneratedTest(unittest.TestCase):
    def test_any_name_rule_needs_no_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertTrue(guard.is_generated("exported.graphql", tmp))
            (Path(tmp) / "exported.graphql").write_text("type Query\n")
            self.assertTrue(guard.is_generated("exported.graphql", tmp))

    def test_existing_file_follows_its_header(self):
        cases = [
            ("wire_gen.go", "// Code generated by Wire. DO NOT EDIT.\n", True),
            ("schema.py", "# line one\n# @generated by datamodel-codegen\n", True),
            ("x.txt", "do not edit\n", True),
            ("builderpad_mock.go", "package builderpad\n", False),
            ("late.go", "package late\na\nb\nc\nd\n// DO NOT EDIT\n", False),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            for name, text, generated in cases:
                with self.subTest(name=name):
                    (Path(tmp) / name).write_text(text)
                    self.assertEqual(guard.is_generated(name, tmp), generated)

    def test_marker_line_5_vs_6(self):
        filler = "a\nb\nc\nd\n"
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "five.txt").write_text(filler + "DO NOT EDIT\n")
            (Path(tmp) / "six.txt").write_text(filler + "e\nDO NOT EDIT\n")
            self.assertTrue(guard.is_generated("five.txt", tmp))
            self.assertFalse(guard.is_generated("six.txt", tmp))

    def test_nonexistent_file_follows_its_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name, generated in (("wire_gen.go", True), ("foo.pb.go", True), ("calc/add.go", False)):
                with self.subTest(name=name):
                    self.assertEqual(guard.is_generated(name, tmp), generated)

    def test_handle_skips_root_replay_without_targets(self):
        with tempfile.TemporaryDirectory() as cwd:
            with mock.patch.object(guard, "registered_roots", side_effect=RuntimeError("replayed")), \
                    mock.patch.object(guard, "session_key", return_value=KEY):
                self.assertIsNone(guard._handle({"tool_name": "Bash", "tool_input": {"command": "git status"},
                                                 "cwd": cwd}))
                with self.assertRaises(RuntimeError):
                    guard._handle({"tool_name": "Bash", "tool_input": {"command": "echo x > a.go"}, "cwd": cwd})


class RuleTest(unittest.TestCase):
    def raised(self, rule, *args):
        with self.assertRaises(Block) as ctx:
            rule(*args)
        return ctx.exception.code

    def test_generated_file(self):
        with tempfile.TemporaryDirectory() as cwd:
            self.assertEqual("generated_file", self.raised(guard.generated_file, "Edit", "wire_gen.go", cwd))
            self.assertEqual("generated_file", self.raised(guard.generated_file, "Bash", "wire_gen.go", cwd))
            self.assertIsNone(guard.generated_file("Edit", "calc/add.go", cwd))

    def test_frozen_file(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict("os.environ", {"NFLOW_HOME": tmp}):
            key_dir = Path(tmp) / KEY
            key_dir.mkdir()
            for tool in ("Edit", "Bash"):
                with self.subTest(tool=tool):
                    self.assertEqual("frozen_archive", self.raised(guard.frozen_file, tool, str(key_dir / "prd-p1.md"), tmp))
                    self.assertEqual("journal_protected", self.raised(guard.frozen_file, tool, str(key_dir / "journal.jsonl"), tmp))
                    self.assertEqual("seal_protected", self.raised(guard.frozen_file, tool, str(key_dir / ".archives.sha256"), tmp))
                    self.assertIsNone(guard.frozen_file(tool, str(key_dir / "notes.md"), tmp))

    def test_workspace_boundary(self):
        with tempfile.TemporaryDirectory() as tmp:
            roots = [(Path(tmp, "a").resolve(), "repo a of K"), (Path(tmp, "b").resolve(), "repo b of K")]
            with mock.patch.object(guard, "registered_roots", return_value=roots):
                self.assertEqual("other_workspace",
                                 self.raised(guard.workspace_boundary, [f"{tmp}/b/x.go"], f"{tmp}/a", "K"))
                self.assertIsNone(guard.workspace_boundary([f"{tmp}/a/x.go"], f"{tmp}/a", "K"))
                self.assertIsNone(guard.workspace_boundary([f"{tmp}/b/x.go"], "", "K"))

    def test_workspace_boundary_reads_only_the_given_key(self):
        with mock.patch.object(guard, "registered_roots", return_value=[]) as roots:
            guard.workspace_boundary(["/x/a.go"], "/x", "K")
        roots.assert_called_once_with("K")


class GuardHookTest(Base):
    def guard(self, tool, tool_input, cwd=None, in_mode=True):
        """Run the hook; in_mode gives the session a worker record (the nflow mode) first."""
        data = {"tool_name": tool, "tool_input": tool_input, "session_id": "sid-guard"}
        if in_mode:
            jf.enter_mode(KEY, "sid-guard", "build", cwd=cwd or self.root)
        else:
            roles.release("sid-guard")
        if cwd is not None:
            data["cwd"] = str(cwd)
        return subprocess.run([sys.executable, str(GUARD)], input=json.dumps(data),
                              capture_output=True, text=True)

    def deny(self, r, code, any_code=False):
        """Assert r is the PreToolUse deny JSON with `[code] ` in front of the reason; return the reason."""
        self.assertEqual(r.returncode, 0, r.stderr)
        out = json.loads(r.stdout)
        self.assertEqual(["hookSpecificOutput"], list(out))
        decision = out["hookSpecificOutput"]
        self.assertEqual(["hookEventName", "permissionDecision", "permissionDecisionReason"], list(decision))
        self.assertEqual(("PreToolUse", "deny"), (decision["hookEventName"], decision["permissionDecision"]))
        self.assertRegex(decision["permissionDecisionReason"], r"\A\[\w+\] " if any_code else rf"\A\[{code}\] ")
        return decision["permissionDecisionReason"]

    def check(self, tool, tool_input, blocked, cwd=None, in_mode=True):
        """blocked: False (exit 0, no output), True (a deny JSON), or the code the deny must carry."""
        r = self.guard(tool, tool_input, cwd, in_mode)
        if blocked:
            return self.deny(r, "" if blocked is True else blocked, any_code=blocked is True)
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "", ""))

    def test_nothing_is_guarded_without_a_marker(self):
        other, worktree = self.setup_roots()
        self.check("Write", {"file_path": str(self.root / "api.pb.go")}, False, in_mode=False)
        self.check("Bash", {"command": "echo x > wire_gen.go"}, False, self.root, in_mode=False)
        self.check("Write", {"file_path": str(other / "x.go")}, False, self.root, in_mode=False)
        self.check("Write", {"file_path": str(self.dir / "journal.jsonl")}, False, in_mode=False)
        self.check("Edit", {"file_path": str(self.dir / "journal.jsonl")}, False, in_mode=False)
        self.check("Bash", {"command": "echo x >> journal.jsonl"}, False, self.dir, in_mode=False)
        self.check("Write", {"file_path": str(self.dir / "tasks" / "T1.md")}, False, in_mode=False)
        self.check("Edit", {"file_path": str(self.dir / "prd-p1.md")}, False, in_mode=False)
        self.check("Bash", {"command": "cp a.md docs/prd-p1.md"}, False, self.root, in_mode=False)
        self.check("Write", {"file_path": str(self.root / "api.pb.go")}, "generated_file")

    def internal_error(self, target, cwd, marker=True, crash="is_generated"):
        """Run the hook in-process with guard.<crash> raising; returns (stdout, stderr, exit code or None)."""
        data = {"tool_name": "Write", "tool_input": {"file_path": str(target)}, "cwd": str(cwd),
                "session_id": "sid-guard"}
        if marker:
            jf.enter_mode(KEY, "sid-guard", "build", cwd=self.root)
        out, err = io.StringIO(), io.StringIO()
        code = None
        with mock.patch.object(guard, crash, side_effect=RuntimeError("boom")), \
                mock.patch.object(sys, "stdin", io.StringIO(json.dumps(data))), \
                mock.patch.object(sys, "stdout", out), mock.patch.object(sys, "stderr", err):
            try:
                entry.hook(guard.handle, block="deny")
            except SystemExit as e:
                code = e.code
        return out.getvalue(), err.getvalue(), code

    def error_lines(self):
        log = self.home / "errors.jsonl"
        return log.read_text().splitlines() if log.exists() else []

    def test_a_crash_on_an_nflow_path_is_a_deny(self):
        out, err, code = self.internal_error(self.dir / "notes.md", self.root)
        reason = json.loads(out)["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertEqual((None, ""), (code, err))
        self.assertEqual(f"[internal] guard failed while checking {self.dir / 'notes.md'}: RuntimeError: boom", reason)
        self.assertEqual(1, len(self.error_lines()))
        self.assertEqual("internal", json.loads(self.error_lines()[0])["code"])

    def test_a_crash_elsewhere_is_a_visible_failure(self):
        out, err, code = self.internal_error(self.root / "x.go", self.root)
        reason = json.loads(out)["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertEqual((None, ""), (code, err))
        self.assertEqual("[internal] nflow guard.py: RuntimeError: boom", reason)
        self.assertEqual(1, len(self.error_lines()))
        self.assertEqual("internal", json.loads(self.error_lines()[0])["code"])

    def test_a_crash_without_a_marker_is_a_visible_failure(self):
        out, err, code = self.internal_error(self.root / "x.go", self.root, marker=False, crash="session_record")
        self.assertEqual((1, ""), (code, out))
        self.assertEqual(1, len(err.splitlines()))
        self.assertTrue(err.startswith("nflow "), err)
        self.assertTrue(err.rstrip().endswith("[internal] RuntimeError: boom"), err)
        self.assertEqual(1, len(self.error_lines()))

    def register(self, task_id="T1", **extra):
        jf.task(KEY, task_id, **extra)

    def corrupt_journal(self):
        with open(self.dir / "journal.jsonl", "a") as f:
            f.write("{not json\n")

    def setup_roots(self):
        """Two repos and one worktree of an unfinished key; returns (other repo root, worktree)."""
        other = Path(self._tmp.name) / "other"
        other.mkdir()
        self.write("prd.md", prd_text(extra_header=f"- Repo: other {other}\n"))
        self.register(workspace={"name": "W1", "repo": "repo", "branch": "feat/KEY-1-thing", "base": "main"})
        worktree = workspaces.worktree_path("repo", "feat/KEY-1-thing")
        worktree.mkdir(parents=True)
        return other, worktree

    def root_cases(self, other, worktree):
        """(tool, input, cwd, label expected in stderr) for writes that cross registered roots."""
        return [
            ("Write", {"file_path": str(other / "x.go")}, self.root, "repo other of KEY-1"),
            ("Write", {"file_path": str(self.root / "x.go")}, worktree, "repo repo of KEY-1"),
            ("Write", {"file_path": str(worktree / "x.go")}, self.root, "workspace W1 of KEY-1"),
            ("Bash", {"command": f"echo x > {worktree}/x.go"}, self.root, "workspace W1 of KEY-1"),
        ]

    def edits(self, target):
        """Edit, Write and Bash-redirect inputs that each write target."""
        return (("Edit", {"file_path": target}), ("Write", {"file_path": target}),
                ("Bash", {"command": f"echo x > {target}"}))

    def test_registered_task_blocked_new_allowed(self):
        self.register("T1")
        jf.add(KEY, "phase_closed", phase=1, stage="ship", outcome="done", note="n")
        self.register("T2", phase=2)
        for name in ("T1.md", "T2.md"):
            for tool, tool_input in self.edits(str(self.dir / "tasks" / name)):
                with self.subTest(name=name, tool=tool):
                    self.assertIn("is a registered task", self.check(tool, tool_input, "registered_task"))
        for tool, tool_input in self.edits(str(self.dir / "tasks" / "T9.md")):
            with self.subTest(name="T9.md", tool=tool):
                self.check(tool, tool_input, False)

    def test_allows_task_files_without_a_journal(self):
        for tool, tool_input in self.edits(str(self.dir / "tasks" / "T1.md")):
            with self.subTest(tool=tool):
                self.check(tool, tool_input, False)

    def test_unreadable_journal_falls_closed(self):
        self.write("prd.md", prd_text())
        self.register()
        self.corrupt_journal()
        for name in ("tasks/T1.md", "tasks/T9.md", "prd.md"):
            for tool, tool_input in self.edits(str(self.dir / name)):
                with self.subTest(name=name, tool=tool):
                    self.check(tool, tool_input, True)

    def test_old_layout_key_not_blocked(self):
        self.write("prd.md", prd_text())
        self.register()
        make_old_layout(self.dir)
        for name in ("prd.md", "tasks/T1.md", "journal.jsonl", ".archives.sha256", "prd-p1.md"):
            for tool, tool_input in self.edits(str(self.dir / name)):
                with self.subTest(name=name, tool=tool):
                    self.check(tool, tool_input, False)

    def test_registered_roots_skips_old_layout(self):
        self.setup_roots()
        self.assertTrue(guard.registered_roots(KEY))
        make_old_layout(self.dir)
        self.assertEqual([], guard.registered_roots(KEY))

    def test_blocks_write_into_other_registered_root(self):
        other, worktree = self.setup_roots()
        for tool, tool_input, cwd, label in self.root_cases(other, worktree):
            with self.subTest(tool=tool, label=label):
                self.assertIn(label, self.check(tool, tool_input, "other_workspace", cwd))

    def test_root_rule_allows(self):
        other, worktree = self.setup_roots()
        outside = Path(self._tmp.name) / "outside"
        outside.mkdir()
        cases = [
            ("same root", {"file_path": str(worktree / "x.go")}, worktree),
            ("outside every root", {"file_path": str(Path(tempfile.gettempdir()) / "nflow-x.go")}, self.root),
            ("cwd outside every root", {"file_path": str(other / "x.go")}, outside),
            ("no cwd", {"file_path": str(other / "x.go")}, None),
        ]
        for name, tool_input, cwd in cases:
            with self.subTest(case=name):
                self.check("Write", tool_input, False, cwd)
        jf.status(KEY, "T1", "done")
        for tool, tool_input, cwd, label in self.root_cases(other, worktree):
            with self.subTest(case="finished key", label=label):
                self.check(tool, tool_input, False, cwd)

    def test_root_rule_falls_open_on_bad_journal(self):
        other, _ = self.setup_roots()
        self.corrupt_journal()
        self.check("Write", {"file_path": str(other / "x.go")}, False, self.root)

    def test_blocks_file_and_command(self):
        self.assertIn("Cannot edit generated file: api/v1/api.pb.go",
                      self.check("Edit", {"file_path": "api/v1/api.pb.go"}, "generated_file"))
        self.check("Write", {"file_path": "api/v1/api.pb.go"}, "generated_file")
        self.assertIn("Cannot write to generated file via Bash: api/v1/api.pb.go",
                      self.check("Bash", {"command": "sed -i 's/a/b/' api/v1/api.pb.go"}, "generated_file"))
        self.check("Write", {"file_path": "graph/exported.graphql"}, "generated_file")
        self.check("Bash", {"command": "npx -y get-graphql-schema http://localhost:5011/graphql"
                                       " > graph/exported.graphql"}, False)
        self.check("Edit", {"file_path": "calc/add.go"}, False)
        self.check("Bash", {"command": "go test ./..."}, False)

    def test_existing_mock_without_marker_is_allowed(self):
        path = self.root / "builderpad_mock.go"
        path.write_text("package builderpad\n")
        self.check("Edit", {"file_path": str(path)}, False)
        self.check("Bash", {"command": "sed -i 's/a/b/' builderpad_mock.go"}, False, self.root)

    def test_existing_file_with_marker_is_blocked(self):
        path = self.root / "schema.py"
        path.write_text("# schema\n# @generated by datamodel-codegen\n")
        self.check("Edit", {"file_path": str(path)}, True)
        self.check("Write", {"file_path": str(path)}, True)
        self.check("Bash", {"command": "echo x | tee schema.py"}, True, self.root)
        self.assertIn("Cannot edit generated file", self.check("Edit", {"file_path": str(path)}, "generated_file"))

    def test_new_generated_name_and_headed_file_are_blocked(self):
        path = self.root / "wire_gen.go"
        self.check("Write", {"file_path": str(path)}, True)
        path.write_text("// Code generated by Wire. DO NOT EDIT.\n")
        self.check("Edit", {"file_path": str(path)}, True)
        graphql = self.root / "exported.graphql"
        graphql.write_text("type Query\n")
        self.check("Edit", {"file_path": str(graphql)}, True)

    def test_other_tools_and_empty_input_pass(self):
        self.check("Read", {"file_path": "api/v1/api.pb.go"}, False)
        self.check("Edit", {}, False)
        self.check("Bash", {}, False)

    def test_prd_p1_archive_blocked(self):
        for tool, tool_input in self.edits(str(self.dir / "prd-p1.md")) + (
                ("Bash", {"command": "echo x > prd-p1.md"}),):
            with self.subTest(tool=tool, input=tool_input):
                self.assertIn("is a frozen archive", self.check(tool, tool_input, "frozen_archive", self.dir))

    def test_blocks_seal_file(self):
        target = str(self.dir / ".archives.sha256")
        for tool, tool_input in (("Edit", {"file_path": target}), ("Write", {"file_path": target}),
                                 ("Bash", {"command": f"echo x > {target}"}), ("Bash", {"command": f"cp /tmp/x {target}"})):
            with self.subTest(tool=tool, input=tool_input):
                self.assertIn("only plans/archive.py writes it", self.check(tool, tool_input, "seal_protected"))

    def test_live_prd_blocked_until_archived(self):
        self.write("prd.md", prd_text())
        self.register()
        target = str(self.dir / "prd.md")
        for tool, tool_input in self.edits(target):
            with self.subTest(tool=tool):
                self.assertIn("plans/archive.py <key> --outcome done|superseded --note <text>",
                              self.check(tool, tool_input, "live_prd"))
        jf.add(KEY, "phase_closed", phase=1, stage="ship", outcome="done", note="n")
        for tool, tool_input in self.edits(target):
            with self.subTest(tool=tool, closed=True):
                self.check(tool, tool_input, False)

    def test_draft_prd_allowed(self):
        self.write("prd.md", prd_text(status="draft"))
        self.register()
        for tool, tool_input in self.edits(str(self.dir / "prd.md")):
            with self.subTest(tool=tool):
                self.check(tool, tool_input, False)

    def test_bash_redirect_to_prd(self):
        self.write("prd.md", prd_text())
        self.register()
        for command in ("echo x > prd.md", f"echo x >> {self.dir}/prd.md", "sed -i 's/a/b/' prd.md",
                        "echo x | tee prd.md"):
            with self.subTest(command=command):
                self.assertIn("plans/archive.py", self.check("Bash", {"command": command}, "live_prd", self.dir))

    def test_journal_and_seal_blocked(self):
        for name in ("journal.jsonl", ".archives.sha256"):
            for tool, tool_input in self.edits(str(self.dir / name)):
                with self.subTest(name=name, tool=tool):
                    reason = self.check(tool, tool_input, "journal_protected" if name == "journal.jsonl" else "seal_protected")
                    if name == "journal.jsonl":
                        for needle in ("tasks/", "register.py|claim.py|set_status.py|add.py|decide.py|record_commit.py",
                                       "worktree.py", "plans/archive.py"):
                            self.assertIn(needle, reason)

    def test_allows_validated_files(self):
        for name in ("prd.md", "tasks/T1.md"):
            with self.subTest(name=name):
                r = self.guard("Edit", {"file_path": str(self.dir / name)})
                self.assertEqual(r.returncode, 0, r.stderr)

    def test_archive_name_outside_home_allowed_for_edit_blocked_for_bash(self):
        target = str(self.root / "docs" / "x" / "prd-p1.md")
        self.check("Edit", {"file_path": target}, False)
        self.check("Bash", {"command": f"echo x > {target}"}, "frozen_archive")

    def test_bash_blocks_archive_redirects_anywhere(self):
        for command in ("echo x > prd-p1.md", "echo x > prd-p2.md", "echo x > docs/prd-p12.md",
                        f"echo x > {self.dir}/prd-p1.md", "echo x >> ../prd-p3.md"):
            with self.subTest(command=command):
                self.assertIn("is a frozen archive", self.check("Bash", {"command": command}, "frozen_archive"))

    def test_bash_allows_ordinary_md_redirects(self):
        for command in ("echo x > notes.md", "echo x > docs/prd.md", f"echo x > {self.dir}/tasks/T9.md",
                        "cat prd-p1.md", "echo x > journal.jsonl.bak", "echo x > backup/prd-p1.md.orig",
                        "echo x > prd-p.md", "git commit -m 'journal.jsonl > fixed'"):
            with self.subTest(command=command):
                r = self.guard("Bash", {"command": command})
                self.assertEqual(r.returncode, 0, r.stderr)

    def test_bad_stdin_is_a_visible_crash(self):
        log = self.home / "errors.jsonl"
        for n, raw in enumerate(("not json", "", "[]"), 1):
            with self.subTest(stdin=raw):
                r = subprocess.run([sys.executable, str(GUARD)], input=raw,
                                   capture_output=True, text=True)
                self.assertEqual((1, ""), (r.returncode, r.stdout))
                self.assertRegex(r.stderr, r"\Anflow guard\.py: \[internal\] [^\n]*\n\Z")
                self.assertEqual(n, len(log.read_text().splitlines()))

    def test_the_source_has_no_exit_and_runs_through_entry_hook(self):
        text = GUARD.read_text()
        self.assertNotIn("sys.exit(", text)
        self.assertNotIn("def block(", text)
        self.assertIn('entry.hook(handle, block="deny")', text)
        self.assertIn("nflow mode", guard.__doc__)
        self.assertIn("failure exits 1 with one stderr line", guard.__doc__)
        self.assertIn('is a deny too ("[internal] ...") in a session with a record', " ".join(guard.__doc__.split()))
        self.assertNotIn("exits 2", guard.__doc__)
        self.assertIn("pushd", guard.__doc__)

    def test_cd_joined_target_reaches_marker_rules(self):
        other, _ = self.setup_roots()
        self.assertIn("repo other of KEY-1",
                      self.check("Bash", {"command": f"cd {other} && echo x > a.go"}, "other_workspace", self.root))
        self.check("Bash", {"command": "cd mocks && echo x > store.go"}, "generated_file", self.root)
        self.check("Bash", {"command": "echo x > pkg/mocks/store.go"}, "generated_file", self.root)
        self.check("Bash", {"command": "cd pkg && echo x > store.go"}, False, self.root)

    def test_plus_target_gets_every_rule_against_the_known_base(self):
        other, _ = self.setup_roots()
        elsewhere = Path(self._tmp.name) / "elsewhere"
        elsewhere.mkdir()
        for command, code, cwd in (
                ("echo x > ~+/prd.md", "live_prd", self.dir),
                ("echo x > ~+/tasks/T1.md", "registered_task", self.dir),
                ("echo x > ~+/api.pb.go", "generated_file", self.root),
                ("echo x > ~+/wire_gen.go", "generated_file", self.root),
                (f"echo x > ~+/../{other.name}/x.go", "other_workspace", self.root),
                (f"cd {self.dir} && echo x > ~+/prd.md", "live_prd", elsewhere)):
            with self.subTest(command=command):
                self.check("Bash", {"command": command}, code, cwd)
        self.check("Bash", {"command": "echo x > ~+/notes.md"}, False, self.dir)

    def test_dash_target_is_a_session_record_by_name(self):
        key_dir = self.home / KEY
        (key_dir / "sessions").mkdir(parents=True, exist_ok=True)
        self.check("Bash", {"command": f"cd {key_dir}/sessions; cd /tmp; echo x > ~-/leader.json"},
                   "journal_protected", self.root)


class GuardRunner(Base):
    """Runs the guard as a subprocess, with or without a session marker and a payload cwd."""

    def guard(self, tool, tool_input, session_id=None, cwd=True):
        """cwd: True for the root dir, False for no payload cwd, or the directory to send."""
        data = {"tool_name": tool, "tool_input": tool_input, "session_id": session_id}
        if cwd:
            data["cwd"] = str(self.root if cwd is True else cwd)
        r = subprocess.run([sys.executable, str(GUARD)], capture_output=True, text=True, cwd=self.root,
                           input=json.dumps(data))
        self.assertEqual(0, r.returncode, r.stderr)
        return json.loads(r.stdout) if r.stdout else None

    def bash(self, command, session_id=None, cwd=True):
        return self.guard("Bash", {"command": command}, session_id, cwd)

    def denied(self, reason):
        return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                       "permissionDecisionReason": reason}}


class GuardWorktreeAskTests(GuardRunner):
    def setUp(self):
        super().setUp()
        self.git("init", "-q", "-b", "main")
        self.git("-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "--allow-empty", "-m", "init")

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.root), *args], check=True, capture_output=True)

    def test_asks_with_the_plan_and_writes_no_state(self):
        self.write("prd.md", prd_text())
        jf.task(KEY, "T1", workspace=WS)
        for command in (f"python3 /p/scripts/worktree.py {KEY}", f"cd x && python3 worktree.py {KEY} 2>&1",
                        f'python3 "/p with space/scripts/worktree.py" {KEY}', f"python3 '/p/worktree.py' {KEY}"):
            with self.subTest(command=command):
                out = self.bash(command)["hookSpecificOutput"]
                self.assertEqual("ask", out["permissionDecision"])
                self.assertIn(f"repo (feat/KEY-1-thing): create {self.home}/worktrees/repo/feat-KEY-1-thing",
                              out["permissionDecisionReason"])
        self.assertEqual({}, journal.replay(KEY)["worktrees"])

    def test_asks_with_and_without_a_marker(self):
        self.write("prd.md", prd_text())
        jf.task(KEY, "T1", workspace=WS)
        jf.enter_mode(KEY, "sid-ask", "build", cwd=self.root)
        for session_id in ("sid-ask", "sid-no-marker"):
            with self.subTest(session_id=session_id):
                out = self.bash(f"python3 /p/scripts/worktree.py {KEY}", session_id)["hookSpecificOutput"]
                self.assertEqual("ask", out["permissionDecision"])
                self.assertIsNone(self.bash(f"python3 /p/scripts/worktree.py {KEY} --dry-run", session_id))

    def test_dry_run_decline_and_other_commands_pass(self):
        for command in (f"python3 /p/worktree.py {KEY} --dry-run", f"python3 /p/worktree.py {KEY} --decline",
                        "cat worktree.py", "git status"):
            with self.subTest(command=command):
                self.assertIsNone(self.bash(command))

    def test_failed_dry_run_still_asks(self):
        out = self.bash(f"python3 worktree.py {KEY}")["hookSpecificOutput"]
        self.assertEqual("ask", out["permissionDecision"])
        self.assertIn("its dry run failed", out["permissionDecisionReason"])


class GuardLeaderStateTests(GuardRunner):
    REASON = "[user_only] leader/state.py runs only from /nflow:leader, typed by the user"

    def test_denies_python_leader_state(self):
        for command in ("python3 /p/scripts/leader/state.py sid KEY-1",
                        'cd x && python3 "/p with space/scripts/leader/state.py" sid KEY-1',
                        "python3.12 leader/state.py sid KEY-1"):
            with self.subTest(command=command):
                self.assertEqual(self.denied(self.REASON), self.bash(command))

    def test_denies_with_and_without_marker(self):
        jf.enter_mode(KEY, "sid-x", "build", cwd=self.root)
        command = "python3 /p/scripts/leader/state.py sid KEY-1"
        for session_id in ("sid-x", "sid-no-marker", None):
            for cwd in (True, False):
                with self.subTest(session_id=session_id, cwd=cwd):
                    self.assertEqual(self.denied(self.REASON), self.bash(command, session_id, cwd))

    def test_reads_are_not_denied(self):
        for command in ("cat /p/scripts/leader/state.py", "git diff plugins/nflow/scripts/leader/state.py",
                        "grep -n claim leader/state.py", "python3 /p/scripts/leader/status.py KEY-1"):
            with self.subTest(command=command):
                self.assertIsNone(self.bash(command))

    def test_write_tool_unaffected(self):
        self.assertIsNone(self.guard("Write", {"file_path": "/p/scripts/leader/state.py"}))


class SessionRecordTests(GuardRunner):
    """Only utils/roles.py writes <NFLOW_HOME>/<key>/sessions/<name>.json, with or without a record."""

    NAMES = ("leader.json", "worker.json", "worker-W1.json", "sid-3-1-0.json")  # the last is a 3.1.0 <sid>.json

    def reason(self, record):
        return f"[journal_protected] {record} is a session record; only utils/roles.py writes it."

    def sessions(self):
        """Session ids to try: none, one without a record, one in the nflow mode."""
        jf.enter_mode(KEY, "sid-mode", "build", cwd=self.root)
        return (None, "sid-no-record", "sid-mode")

    def test_denies_edit_write_and_bash_writes(self):
        for session_id in self.sessions():
            for name in self.NAMES:
                record = self.home / KEY / "sessions" / name
                with self.subTest(session_id=session_id, name=name):
                    for tool in ("Edit", "Write"):
                        self.assertEqual(self.denied(self.reason(record.resolve())),
                                         self.guard(tool, {"file_path": str(record)}, session_id))
                    for command in (f"echo x > {record}", f"echo x | tee {record}", f"rm {record}",
                                    f"mv {self.root}/new.json {record}", f"sed -i s/a/b/ {record}"):
                        self.assertEqual(self.denied(self.reason(record.resolve())), self.bash(command, session_id))

    def test_cd_cannot_hide_a_session_record(self):
        key_dir = self.home / KEY
        record = (key_dir / "sessions" / "leader.json").resolve()
        elsewhere = Path(self._tmp.name) / "elsewhere"
        elsewhere.mkdir()
        in_key_dir = ["echo x > sessions/leader.json", f"cd {key_dir} && echo x > sessions/leader.json",
                      f"cd {key_dir}/sessions && echo x > leader.json",
                      f"cd {key_dir}; rm \\\nsessions/leader.json"]
        for session_id in self.sessions():
            for command in in_key_dir:
                with self.subTest(session_id=session_id, command=command):
                    self.assertEqual(self.denied(self.reason(record)), self.bash(command, session_id, key_dir))
            with self.subTest(session_id=session_id, case="payload cwd elsewhere"):
                self.assertEqual(self.denied(self.reason(record)),
                                 self.bash(f"cd {key_dir} && echo x > sessions/leader.json", session_id, elsewhere))
            with self.subTest(session_id=session_id, case="unknown cd"):
                self.assertEqual(self.denied(self.reason("sessions/leader.json")),
                                 self.bash('cd "$X" && echo x > sessions/leader.json', session_id, elsewhere))
            with self.subTest(session_id=session_id, case="cd somewhere"):
                self.assertEqual(self.denied(self.reason("sessions/leader.json")),
                                 self.bash("cd $(mktemp -d) && echo x > sessions/leader.json", session_id, elsewhere))

    def test_other_paths_and_reads_pass(self):
        key_dir = self.home / KEY
        record = key_dir / "sessions" / "leader.json"
        for session_id in self.sessions():
            with self.subTest(session_id=session_id):
                self.assertIsNone(self.guard("Write", {"file_path": str(key_dir / "leader.json")}, session_id))
                self.assertIsNone(self.guard("Write", {"file_path": str(self.root / "sessions" / "x.json")}, session_id))
                self.assertIsNone(self.guard("Write", {"file_path": str(key_dir / "sub" / "sessions" / "x.json")},
                                             session_id))
                self.assertIsNone(self.guard("Write", {"file_path": str(key_dir / "sessions" / "notes.txt")},
                                             session_id))
                self.assertIsNone(self.bash("echo x > sessions/x.json", session_id))
                self.assertIsNone(self.bash(f"cat {record}", session_id))
                self.assertIsNone(self.bash("echo x > ~nosuchuser42/x.json", session_id))  # cannot be resolved

    def test_unresolvable_path_goes_by_name(self):
        unresolvable = "~-/KEY-1/sessions/leader.json"  # python cannot expand ~-
        self.assertEqual(self.denied(self.reason(unresolvable)), self.bash(f"echo x > {unresolvable}"))
        bare = "~-/leader.json"
        self.assertEqual(self.denied(self.reason(bare)), self.bash(f"echo x > {bare}"))

    def test_plus_path_is_denied_by_the_resolved_match(self):
        sessions = self.home / KEY / "sessions"
        sessions.mkdir(parents=True, exist_ok=True)
        record = (sessions / "leader.json").resolve()
        self.assertEqual(self.denied(self.reason(record)), self.bash("echo x > ~+/leader.json", None, sessions))
        self.assertEqual(self.denied(self.reason(record)),
                         self.bash(f"cd {sessions} && echo x > ~+/leader.json", None, self.root))
        self.assertEqual(self.denied(self.reason(record)),
                         self.bash("echo x > ~+/KEY-1/sessions/leader.json", None, self.home))


class TraceRecordTests(GuardRunner):
    """Only utils/trace.py writes <NFLOW_HOME>/<key>/trace.jsonl and trace.1.jsonl, with or without a record."""

    NAMES = ("trace.jsonl", "trace.1.jsonl")

    def reason(self, p):
        return f"[journal_protected] {p} is a trace file; only utils/trace.py writes it."

    def sessions(self):
        """Session ids to try: none, one without a record, one in the nflow mode."""
        jf.enter_mode(KEY, "sid-mode", "build", cwd=self.root)
        return (None, "sid-no-record", "sid-mode")

    def test_denies_edit_and_write(self):
        for session_id in self.sessions():
            for name in self.NAMES:
                trace = self.home / KEY / name
                with self.subTest(session_id=session_id, name=name):
                    for tool in ("Edit", "Write"):
                        self.assertEqual(self.denied(self.reason(trace.resolve())),
                                         self.guard(tool, {"file_path": str(trace)}, session_id))

    def test_denies_bash_writes(self):
        for session_id in self.sessions():
            for name in self.NAMES:
                trace = self.home / KEY / name
                for command in (f"echo x > {trace}", f"echo x | tee {trace}", f"rm {trace}",
                                f"mv {self.root}/new.jsonl {trace}", f"sed -i s/a/b/ {trace}"):
                    with self.subTest(session_id=session_id, command=command):
                        self.assertEqual(self.denied(self.reason(trace.resolve())), self.bash(command, session_id))

    def test_cd_plus_and_cwd_cannot_hide_a_trace_file(self):
        key_dir = self.home / KEY
        key_dir.mkdir(parents=True, exist_ok=True)
        elsewhere = Path(self._tmp.name) / "elsewhere"
        elsewhere.mkdir()
        for session_id in self.sessions():
            for name in self.NAMES:
                trace = (key_dir / name).resolve()
                cases = ((f"echo x > {name}", key_dir),
                         (f"cd {key_dir} && echo x > {name}", elsewhere),
                         (f"cd {key_dir.parent} && echo x > {KEY}/{name}", elsewhere),
                         (f"echo x > ~+/{name}", key_dir))
                for command, cwd in cases:
                    with self.subTest(session_id=session_id, command=command):
                        self.assertEqual(self.denied(self.reason(trace)), self.bash(command, session_id, cwd))

    def test_unresolvable_and_unknown_cd_go_by_name(self):
        elsewhere = Path(self._tmp.name) / "elsewhere"
        elsewhere.mkdir()
        for session_id in self.sessions():
            for target in ("~-/KEY-1/trace.jsonl", "~-/trace.1.jsonl", "~nosuchuser42/trace.jsonl"):
                with self.subTest(session_id=session_id, target=target):
                    self.assertEqual(self.denied(self.reason(target)), self.bash(f"echo x > {target}", session_id))
            for command, target in (('cd "$X" && echo x > trace.jsonl', "trace.jsonl"),
                                    ("cd $(mktemp -d) && echo x > trace.1.jsonl", "trace.1.jsonl")):
                with self.subTest(session_id=session_id, command=command):
                    self.assertEqual(self.denied(self.reason(target)), self.bash(command, session_id, elsewhere))

    def test_other_paths_and_reads_pass(self):
        key_dir = self.home / KEY
        trace = key_dir / "trace.jsonl"
        for session_id in self.sessions():
            with self.subTest(session_id=session_id):
                for name in self.NAMES:
                    self.assertIsNone(self.guard("Write", {"file_path": str(self.root / name)}, session_id))
                    self.assertIsNone(self.guard("Write", {"file_path": str(key_dir / "sub" / name)}, session_id))
                    self.assertIsNone(self.guard("Write", {"file_path": str(self.home / name)}, session_id))
                self.assertIsNone(self.guard("Write", {"file_path": str(key_dir / "trace.txt")}, session_id))
                self.assertIsNone(self.bash("echo x > trace.jsonl", session_id))
                self.assertIsNone(self.bash(f"cat {trace}", session_id))
                self.assertIsNone(self.bash("echo x > ~nosuchuser42/other.jsonl", session_id))  # cannot be resolved

    def test_docstring_says_four_always_on_rules(self):
        text = " ".join(guard.__doc__.split())
        self.assertIn("four always-on rules", text)
        self.assertIn("trace.jsonl", text)


class TildeBaseTests(GuardRunner):
    """~+ (bash: $PWD) and ~- (bash: $OLDPWD) are not expanded by python; the by-name rules still run."""

    def reason(self, session_id, command, cwd):
        out = self.bash(command, session_id, cwd)
        self.assertIsNotNone(out, command)
        return out["hookSpecificOutput"]["permissionDecisionReason"]

    def test_by_name_rules_run_for_unresolvable_targets(self):
        jf.enter_mode(KEY, "sid-mode", "build", cwd=self.root)
        key_dir = self.home / KEY
        (key_dir / "sessions").mkdir(parents=True, exist_ok=True)
        plain = self.reason("sid-mode", "echo x >> journal.jsonl", key_dir)
        self.assertTrue(plain.startswith("[journal_protected]"), plain)
        for command in ("echo x >> ~+/journal.jsonl", "echo x > ~-/journal.jsonl"):
            with self.subTest(command=command):
                self.assertEqual(plain, self.reason("sid-mode", command, key_dir))
        for command, code in (("echo x > ~+/.archives.sha256", "seal_protected"),
                              ("echo x > ~-/exported.graphql", "generated_file")):
            with self.subTest(command=command):
                self.assertTrue(self.reason("sid-mode", command, key_dir).startswith(f"[{code}]"))

    def test_plus_is_the_cwd_for_a_session_record(self):
        key_dir = self.home / KEY
        (key_dir / "sessions").mkdir(parents=True, exist_ok=True)
        for session_id in (None, "sid-no-record"):
            with self.subTest(session_id=session_id):
                self.assertTrue(self.reason(session_id, "echo x > ~+/leader.json", key_dir / "sessions")
                                .startswith("[journal_protected]"))
        self.assertIsNone(self.bash("echo x > ~+/leader.json", None, key_dir))

    def test_plus_is_the_cwd_for_a_trace_file(self):
        key_dir = self.home / KEY
        key_dir.mkdir(parents=True, exist_ok=True)
        for session_id in (None, "sid-no-record"):
            with self.subTest(session_id=session_id):
                self.assertTrue(self.reason(session_id, "echo x > ~+/trace.jsonl", key_dir)
                                .startswith("[journal_protected]"))
        self.assertIsNone(self.bash("echo x > ~+/trace.jsonl", None, key_dir / "sub"))

    def test_unknown_user_still_passes_in_the_nflow_mode(self):
        jf.enter_mode(KEY, "sid-mode", "build", cwd=self.root)
        self.assertIsNone(self.bash("echo x > ~nosuchuser42/x.json", "sid-mode"))


class RegisteredRootsTests(Base):
    def test_own_key_roots_only(self):
        two = Path(self._tmp.name) / "two"
        add_key(KEY, self.root)
        add_key(OTHER_KEY, two)
        jf.task(KEY, "T2", workspace=WS)
        worktree = Path(workspaces.worktree_path("repo", WS["branch"])).resolve()
        self.assertEqual([(worktree, f"workspace repo of {KEY}"), (self.root.resolve(), f"repo repo of {KEY}")],
                         guard.registered_roots(KEY))
        self.assertEqual([(two.resolve(), f"repo repo of {OTHER_KEY}")], guard.registered_roots(OTHER_KEY))

    def test_old_layout_corrupt_journal_and_unreadable_prd_give_nothing(self):
        add_key(KEY, self.root)
        make_old_layout(self.dir)
        self.assertEqual([], guard.registered_roots(KEY))
        add_key("KEY-3", self.root)
        with open(paths.key_dir("KEY-3") / "journal.jsonl", "a") as f:
            f.write("{not json\n")
        self.assertEqual([], guard.registered_roots("KEY-3"))
        add_key("KEY-4", self.root)
        (paths.key_dir("KEY-4") / "prd.md").unlink()
        self.assertEqual([], guard.registered_roots("KEY-4"))

    def test_unfinished_only(self):
        add_key(KEY, self.root)
        self.assertTrue(guard.registered_roots(KEY))
        jf.status(KEY, "T1", "done")
        self.assertEqual([], guard.registered_roots(KEY))


class BoundaryTests(GuardRunner):
    def setUp(self):
        super().setUp()
        self.two = Path(self._tmp.name) / "two"
        self.two.mkdir()
        add_key(KEY, self.root)
        add_key(OTHER_KEY, self.two)
        jf.enter_mode(KEY, "sid-b", "build", cwd=self.root)

    def test_other_key_repo_is_not_a_boundary(self):
        self.assertIsNone(self.guard("Write", {"file_path": str(self.two / "x.go")}, "sid-b"))
        self.assertIsNone(self.bash(f"echo x > {self.two}/x.go", "sid-b"))
        self.assertIsNone(self.guard("Write", {"file_path": str(self.root / "x.go")}, "sid-b", self.two))

    def test_corrupt_other_key_never_denies(self):
        with open(paths.key_dir(OTHER_KEY) / "journal.jsonl", "a") as f:
            f.write("{not json\n")
        (paths.key_dir(OTHER_KEY) / "prd.md").unlink()
        (paths.key_dir(OTHER_KEY) / "prd.md").mkdir()
        self.assertIsNone(self.guard("Write", {"file_path": str(self.two / "x.go")}, "sid-b"))
        self.assertIsNone(self.guard("Write", {"file_path": str(self.root / "x.go")}, "sid-b"))

    def test_same_key_other_workspace_is_denied(self):
        jf.task(KEY, "T2", workspace={**WS, "name": "W1"})
        worktree = workspaces.worktree_path("repo", WS["branch"])
        worktree.mkdir(parents=True)
        out = self.guard("Write", {"file_path": str(self.root / "x.go")}, "sid-b", worktree)["hookSpecificOutput"]
        self.assertEqual("deny", out["permissionDecision"])
        self.assertRegex(out["permissionDecisionReason"], rf"\A\[other_workspace\] .*repo repo of {KEY}.*workspace W1 of {KEY}")


class LeaderRoutesBase(GuardRunner):
    """A leader session (sid-lead) of KEY, whose five workspaces W1..W5 each have a worktree path under NFLOW_HOME."""

    SID = "sid-lead"

    def setUp(self):
        super().setUp()
        for n in range(1, 6):
            jf.task(KEY, f"T{n}", workspace={**WS, "name": f"W{n}", "branch": f"feat/KEY-1-w{n}"})
        jf.role_record(KEY, role="leader", skill="leader", session=self.SID)
        self.scripts = Path(guard.__file__).resolve().parents[1]
        self.wt = {f"W{n}": str(workspaces.worktree_path("repo", f"feat/KEY-1-w{n}")) for n in range(1, 6)}

    def reason(self, out):
        return None if out is None else out["hookSpecificOutput"]["permissionDecisionReason"]

    def leader_bash(self, command, cwd=True, session_id=None):
        return self.reason(self.bash(command, session_id or self.SID, cwd))

    def leader_file(self, tool, path, cwd=True, session_id=None):
        return self.reason(self.guard(tool, {"file_path": str(path)}, session_id or self.SID, cwd))


class LeaderWorktreeTests(LeaderRoutesBase):
    """Rule L1: the leader does not change a worktree of a key it leads."""

    def test_edit_and_write_in_a_workspace_are_denied(self):
        for tool in ("Edit", "Write"):
            path = f"{self.wt['W2']}/go.mod"
            with self.subTest(tool=tool):
                reason = self.leader_file(tool, path)
                self.assertTrue(reason.startswith("[leader_routes] "), reason)
                self.assertIn(f"{path} is in workspace W2 of {KEY}.", reason)
                self.assertIn(f"tasks/add.py {KEY} --workspace W2", reason)
                self.assertIn(f"leader/start.py {KEY} W2", reason)
                self.assertIn(f"/nflow:brainstorm {KEY}", reason)

    def test_a_finished_key_is_still_denied(self):
        for n in range(1, 6):
            jf.status(KEY, f"T{n}", "done")
        self.assertTrue(journal.replay(KEY)["finished"])
        self.assertTrue(self.leader_file("Write", f"{self.wt['W5']}/x.go").startswith("[leader_routes] "))

    def test_files_outside_every_worktree_pass(self):
        self.assertIsNone(self.leader_file("Write", self.root / "x.go"))
        self.assertIsNone(self.leader_file("Edit", self.home / "worktrees" / "other" / "x.go"))
        self.assertIsNone(self.leader_file("Write", self.home / KEY / "notes.txt"))

    def test_denied_bash_commands(self):
        w2, w3, w4, w5 = (self.wt[n] for n in ("W2", "W3", "W4", "W5"))
        scripts = self.scripts
        commands = [
            f"cd {w2}/go && export GOWORK=off && go get example.com/x@v1 && go mod tidy",
            f"mkdir -p {w5}/certs && cp /tmp/a.pem {w5}/certs/",
            f"cd {w4} && gh stack link 1 2 3",
            f"cd {w3} && echo $(go mod tidy)",
            f"cd {w3} && sort -o go.mod go.mod",
            f"cd {w3} && awk 'BEGIN{{system(\"go mod tidy\")}}'",
            f"cd {w3} && true & go mod tidy",
            f"cd {w3} && echo \\\" ; go mod tidy ; echo \\\"",
            f"cd {w3} && uniq a.txt go.mod",
            f"cd {w3} && rm go.mod python3 {scripts}/leader/wait.py",
            f"cd {w3} && GOWORK=off go mod tidy",
            f"cd {w3} && echo x >&1.txt",
        ]
        for command in commands:
            with self.subTest(command=command):
                reason = self.leader_bash(command)
                self.assertTrue(reason.startswith("[leader_routes] "), reason)
                self.assertIn(" is in workspace W", reason)

    def test_allowed_bash_commands(self):
        w1, w2, w3, scripts = self.wt["W1"], self.wt["W2"], self.wt["W3"], self.scripts
        add = f"python3 {scripts}/tasks/add.py {KEY} --workspace W1 --title t --why "
        commands = [
            f"cd {w1} && {add}'a; b > c | d, use -o and `x`'",
            f"cd {w1} && {add}'don’t ask'",
            f"git -C {w2} log --oneline -3; git -C {w2} status --short",
            f"cd {w3} && git status --short && git diff --stat origin/main...HEAD",
            f"cd {w3} && ls -l 2>&1 | grep go.mod > /dev/null",
            f"cd {w3} && git status --short 2>&1",
        ]
        for command in commands:
            with self.subTest(command=command):
                self.assertIsNone(self.leader_bash(command))

    def test_payload_cwd_inside_a_worktree_counts(self):
        reason = self.leader_bash("go test ./...", self.wt["W1"])
        self.assertIn(f"is in workspace W1 of {KEY}.", reason)
        self.assertIsNone(self.leader_bash("git status --short", self.wt["W1"]))

    def test_commands_with_no_worktree_are_not_judged(self):
        for command in ("gh pr view 12 --json state", "gh workflow run x.yml", "go test ./..."):
            with self.subTest(command=command):
                self.assertIsNone(self.leader_bash(command))

    def test_an_unfollowed_cd_or_the_worktrees_dir_is_denied_unless_read_only(self):
        for command in ('cd "$X" && go mod tidy', "cd $(mktemp -d) && go mod tidy",
                        f"rm -rf {self.home}/worktrees/other/x"):
            with self.subTest(command=command):
                reason = self.leader_bash(command)
                self.assertTrue(reason.startswith(f"[leader_routes] This command may change a worktree of {KEY}."), reason)
                self.assertIn("--workspace <WS>", reason)
                self.assertIn(f"start.py {KEY} <WS>", reason)
        self.assertIsNone(self.leader_bash('cd "$X" && gh pr view 12'))
        self.assertIsNone(self.leader_bash(f"ls {self.home}/worktrees"))

    def test_path_text_ends_at_a_separator(self):
        self.assertTrue(guard.mentioned("cat /a/wt/x", ["/a/wt"]))
        self.assertTrue(guard.mentioned("cd /a/wt", ["/a/wt"]))
        self.assertTrue(guard.mentioned("cat '/a/wt'", ["/a/wt"]))
        self.assertFalse(guard.mentioned("cat /a/wt-2/x", ["/a/wt"]))

    def test_split_parts(self):
        parts = guard.split_parts("a && b || c; d | e & f\ng")
        self.assertEqual(list("abcdefg"), [bare.strip() for bare, _ in parts])
        self.assertEqual(["go test 2>&1 ", " tail"], [bare for bare, _ in guard.split_parts("go test 2>&1 | tail")])
        self.assertEqual(1, len(guard.split_parts("echo x &> /dev/null")))
        quoted = guard.split_parts("echo 'a; b | c' \"d && e\" f")
        self.assertEqual(["echo Q Q f"], [bare for bare, _ in quoted])
        for command in ('echo \\"', "echo $'a'", 'echo "abc', "echo 'abc", "echo a\\'b"):
            with self.subTest(command=command):
                self.assertIsNone(guard.split_parts(command))

    def test_output_option(self):
        for word in ("-o", "-ofile", "-uo", "--output", "--output=x"):
            with self.subTest(word=word):
                self.assertTrue(guard.output_option(word))
        for word in ("--oneline", "-3", "-C", "--stat", "-name", "-rn", "file-o", "--outputs"):
            with self.subTest(word=word):
                self.assertFalse(guard.output_option(word))

    def test_a_rule_that_raises_is_denied_as_internal(self):
        data = {"tool_name": "Write", "tool_input": {"file_path": f"{self.wt['W1']}/x.go"}, "cwd": str(self.root),
                "session_id": self.SID}
        with mock.patch.object(guard, "workspace_roots", side_effect=RuntimeError("boom")):
            with self.assertRaises(Block) as ctx:
                guard.handle(data)
        self.assertEqual("internal", ctx.exception.code)
        self.assertEqual("internal", json.loads((self.home / "errors.jsonl").read_text().splitlines()[0])["code"])

    def test_an_unreadable_journal_falls_open(self):
        with open(paths.key_dir(KEY) / "journal.jsonl", "a") as f:
            f.write("{not json\n")
        self.assertIsNone(self.leader_file("Write", f"{self.wt['W1']}/x.go"))
        self.assertIsNone(self.leader_bash(f"cd {self.wt['W1']} && go mod tidy"))
        self.assertTrue(self.leader_file("Write", self.home / KEY / "journal.jsonl").startswith("[leader_routes] "))


class LeaderPlanTests(LeaderRoutesBase):
    """Rules L2 and L3: the leader does not write the plan files or run the plan scripts."""

    def test_plan_files_are_denied_for_edit_write_and_bash(self):
        targets = [self.home / KEY / "prd.md", self.home / KEY / "tasks" / "T1.md", self.home / KEY / "journal.jsonl"]
        for target in targets:
            for tool in ("Edit", "Write"):
                with self.subTest(tool=tool, target=target.name):
                    reason = self.leader_file(tool, target)
                    self.assertTrue(reason.startswith("[leader_routes] "), reason)
                    self.assertIn(f"{target} changes the plan of {KEY}.", reason)
                    self.assertIn(f"/nflow:brainstorm {KEY}", reason)
            for command in (f"echo '{{}}' >> {target}", f"cd {self.home / KEY} && echo x > {target.relative_to(self.home / KEY)}"):
                with self.subTest(command=command):
                    reason = self.leader_bash(command)
                    self.assertTrue(reason.startswith("[leader_routes] "), reason)
                    self.assertIn(f"/nflow:brainstorm {KEY}", reason)

    def test_other_files_pass(self):
        key_dir = self.home / KEY
        for path in (key_dir / "notes.md", key_dir / "tasks" / "x.txt", key_dir / "sub" / "prd.md",
                     self.home / OTHER_KEY / "prd.md", self.home / OTHER_KEY / "tasks" / "T1.md"):
            with self.subTest(path=str(path)):
                self.assertIsNone(self.leader_file("Write", path))
        self.assertIsNone(self.leader_bash(f"cat {key_dir}/prd.md {key_dir}/journal.jsonl"))

    def test_plan_scripts_are_denied(self):
        names = ("tasks/decide.py", "tasks/set_status.py", "tasks/claim.py", "tasks/register.py", "plans/archive.py",
                 "tasks/state.py", "plans/state.py")
        for name in names:
            with self.subTest(name=name):
                reason = self.leader_bash(f"python3 {self.scripts}/{name} {KEY}")
                self.assertTrue(reason.startswith("[leader_routes] "), reason)
                self.assertIn(f"{name} changes the plan of {KEY}.", reason)

    def test_leader_scripts_pass(self):
        names = ("leader/start.py", "leader/status.py", "leader/wait.py", "leader/stop.py", "tasks/add.py")
        for name in names:
            with self.subTest(name=name):
                self.assertIsNone(self.leader_bash(f"python3 {self.scripts}/{name} {KEY}"))


class NoLeaderTests(LeaderRoutesBase):
    """A session that leads no key gets today's behavior."""

    def test_a_session_with_no_record_is_not_denied_by_the_leader_rules(self):
        self.assertIsNone(self.leader_file("Write", f"{self.wt['W1']}/x.go", session_id="sid-none"))
        self.assertIsNone(self.leader_bash(f"python3 {self.scripts}/tasks/set_status.py {KEY} T1 done",
                                           session_id="sid-none"))
        self.assertIsNone(self.leader_bash(f"cd {self.wt['W1']} && go mod tidy", session_id="sid-none"))

    def test_a_worker_session_is_not_denied_by_the_leader_rules(self):
        jf.enter_mode(KEY, "sid-worker", "build", cwd=self.root)
        self.assertIsNone(self.leader_file("Write", f"{self.wt['W2']}/x.go", session_id="sid-worker"))
        self.assertIsNone(self.leader_bash(f"python3 {self.scripts}/tasks/set_status.py {KEY} T1 done",
                                           session_id="sid-worker"))

    def test_a_crash_without_a_record_is_still_a_visible_failure(self):
        data = {"tool_name": "Write", "tool_input": {"file_path": f"{self.wt['W1']}/x.go"}, "cwd": str(self.root),
                "session_id": "sid-none"}
        with mock.patch.object(guard, "session_record", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                guard.handle(data)


class DocstringTests(unittest.TestCase):
    def test_docstring_names_the_leader_rules(self):
        text = " ".join(guard.__doc__.split())
        self.assertIn("leader_routes", text)
        self.assertIn("four always-on rules", text)
        self.assertNotIn("leader.json", text)
        self.assertNotIn("Three guard rules", text)
        self.assertFalse(hasattr(guard, "LEADER_MSG"))

    def test_docstring_names_roles(self):
        self.assertIn("utils/roles.py", guard.__doc__)
        self.assertIn("sessions/<name>.json", guard.__doc__)
        self.assertNotIn("utils/" + "sessions.py", guard.__doc__)
        self.assertNotIn("utils/" + "leader.py", guard.__doc__)
        self.assertNotIn("leader.json", guard.__doc__)
        self.assertFalse(hasattr(guard, "LEADER_MSG"))
        self.assertEqual("{p} is a session record; only utils/roles.py writes it.", guard.SESSION_MSG)


if __name__ == "__main__":
    unittest.main()
