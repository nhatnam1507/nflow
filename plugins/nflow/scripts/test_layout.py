"""Tests for the nflow repo layout. Run from this directory: python3 -m unittest"""
import ast
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
PLUGIN = REPO / "plugins" / "nflow"
SCRIPTS = PLUGIN / "scripts"

OLD_SCRIPT_REFS = (
    "skills/brainstorm/scripts",
    "${CLAUDE_SKILL_DIR}/scripts/validate_plan.py",
    "${CLAUDE_SKILL_DIR}/scripts/nflow_docs.py",
)
# Paths and flags the one-script-per-job split removed. The two files that assert
# about them by name are exempt; every other file must be clean.
OLD_PATHS = ("scripts/nflow_docs.py", "scripts/nflow_tasks.py", "scripts/nflow_hooks.py", "--hook",
             "utils/leader.py", "utils/sessions.py")
NAMES_THE_SPLIT_REMOVED = ("nflow_docs", "nflow_tasks", "nflow_hooks", "protect_generated",
                           "gofmt_on_save", "find_pr_template.sh")
ASSERT_THE_OLD_NAMES = ("plugins/nflow/scripts/test_layout.py",)
EXPECTED_SCRIPTS = {
    "hooks": ["ask_decision.py", "format.py", "guard.py", "plan_location.py", "plan_validate.py",
              "session_end.py", "session_start.py", "stop.py", "subagent_lifecycle.py",
              "user_prompt.py"],
    "leader": ["start.py", "state.py", "status.py", "stop.py", "wait.py"],
    "plans": ["archive.py", "init.py", "path.py", "state.py"],
    "tasks": ["add.py", "claim.py", "decide.py", "finish.py", "gate.py", "record_commit.py",
              "register.py", "set_status.py", "show.py", "state.py", "uncovered.py"],
    "utils": ["claude_cli.py", "cli.py", "entry.py", "errors.py", "filelock.py", "fleet.py", "frontmatter.py",
              "git.py", "identity.py", "journal.py", "keys.py", "paths.py", "roles.py", "seal.py", "trace.py",
              "workspaces.py"],
}
TOP_LEVEL_SCRIPTS = ("clean.py", "validate_prd.py", "validate_task.py", "worktree.py")
# The old name of the unit of work, built from pieces so this file passes the vocabulary test.
OLD_UNIT = "sli" + "ce"
# What earlier refactors deleted; none of it may come back.
REMOVED_V2 = (
    "rules", "scripts/utils/tasks_file.py", "scripts/validate_plan.py",
    "scripts/test_validate_plan.py", "scripts/plans/archive_tasks.py",
    "skills/brainstorm/references/plan-format.md",
    f"scripts/{OLD_UNIT}s", "scripts/plans/migrate.py", f"scripts/validate_{OLD_UNIT}.py",
    f"scripts/test_validate_{OLD_UNIT}.py", f"skills/brainstorm/references/{OLD_UNIT}-format.md",
    "scripts/utils/leader.py", "scripts/utils/sessions.py", "scripts/test_leader.py", "scripts/test_sessions.py",
    "evals/smoke_bg.py",
)
# Assertions move, they do not shrink: the floor is what each suite had before the split.
ASSERT_FLOORS = {"plans": 56, "tasks": 37, "hooks": 30}
VALIDATOR_ASSERT_FLOOR = 49
# The script folders other than utils, and the modules utils/ must never import.
DOMAIN_FOLDERS = tuple(sorted(set(EXPECTED_SCRIPTS) - {"utils"}))
DOMAIN_MODULES = set(DOMAIN_FOLDERS) | {name.removesuffix(".py") for name in TOP_LEVEL_SCRIPTS}
SKILLS_WITH_SCRIPTS = (("brainstorm", 9), ("build", 11), ("clean", 1), ("commit", 3), ("leader", 6), ("pr", 2))
HOOK_EVENTS = {"SessionStart", "SessionEnd", "UserPromptSubmit", "PreToolUse", "PostToolUse",
               "Stop", "SubagentStop"}
VOCABULARY_SKIP_DIRS = {"results", "__pycache__", "go-testing", "go-conventions"}
VOCABULARY_SKIP_FILES = {"paths.py", "test_old_layout.py"}
# Each pattern is assembled from pieces so this file does not match its own check.
OLD_WORD_RE = re.compile(OLD_UNIT + "s?", re.I)
OLD_VERSIONED_RE = re.compile("|".join(("prd-" + "v", OLD_UNIT + "s-" + "v", "jour" + "nal-" + "v")))
OLD_VERSION_LINE_RE = re.compile("(?m)^- Vers" + "ion:")
SKILL_SCRIPT_RE = re.compile(r"\$\{CLAUDE_PLUGIN_ROOT\}/scripts/([A-Za-z0-9_/]+\.py)")
SCRIPT_DIR_PATTERN = r"\$\{CLAUDE_(?:PLUGIN_ROOT|SKILL_DIR)\}/scripts/"
SCRIPT_CALL_RE = re.compile('python3 "?' + SCRIPT_DIR_PATTERN)
QUOTED_CALL_RE = re.compile('python3 "' + SCRIPT_DIR_PATTERN + r'[A-Za-z0-9_/]+\.py"')
# Placeholders that stand for a path, which may hold a space once filled in.
UNQUOTED_PATH_RES = (
    re.compile(r"python3 <plugin scripts>"),
    re.compile(r'python3 [^`\n]*(?<!")<dir>/prd\.md'),
    re.compile(r"\bcd <worktree"),
)
SCRIPT_RULE_RE = re.compile(r"Bash\((python3 [^)]*)\)")
TASK_TOOL_RE = re.compile(r"\bTask(Create|Update|List|Get|Output|Stop)\b")
TASK_PHRASE_RE = re.compile(r"built-in task list|task tools", re.I)
ALLOWED_FRONTMATTER_KEYS = {
    "name", "description", "when_to_use", "argument-hint", "arguments",
    "disable-model-invocation", "user-invocable", "allowed-tools",
    "disallowed-tools", "model", "effort", "context", "agent", "hooks",
    "paths", "shell", "background", "license", "compatibility", "metadata",
}
KEY_RE = re.compile(r"^([A-Za-z][A-Za-z0-9_-]*):")
DROPPED_NAMES = ("archify", "diagram-design", "document-on-confluence", "proto-generate")
ERROR_BRACKET_RE = re.compile(r"error\[([a-z_]+)\]")
SECTION_CODE_RE = re.compile(r"`([^`]+)`")
FORBIDDEN_SKILL_TEXT = {
    "build": ("mentions", "error: unknown workspace", "error: open tasks", "no prompt recorded"),
    "brainstorm": ("no prompt is recorded", "no prompt recorded"),
}


def frontmatter_lines(path):
    lines = path.read_text(encoding="utf-8").splitlines()
    if not lines or lines[0] != "---":
        return []
    for end in range(1, len(lines)):
        if lines[end] == "---":
            return lines[1:end]
    return []


def top_level_keys(path):
    return [m.group(1) for m in map(KEY_RE.match, frontmatter_lines(path)) if m]


def body(path):
    """A SKILL.md's text with the YAML frontmatter removed."""
    lines = path.read_text(encoding="utf-8").splitlines()
    if not lines or lines[0] != "---":
        return "\n".join(lines)
    end = next(i for i in range(1, len(lines)) if lines[i] == "---")
    return "\n".join(lines[end + 1:])


def allowed_tools(path):
    line = next((l for l in frontmatter_lines(path) if l.startswith("allowed-tools:")), "")
    return line[len("allowed-tools:"):]


def scripts_of(folder, tests=False):
    want = (lambda n: n.startswith("test_")) if tests else (lambda n: not n.startswith("test_"))
    return sorted(p for p in folder.glob("*.py") if want(p.name))


def assert_calls(path):
    """Every `<obj>.assert*(...)` call in a test file, counted from the AST."""
    return sum(1 for n in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
               if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
               and n.func.attr.startswith("assert"))


def is_argv_read(node):
    """True for an argv[...] read, however argv was imported."""
    if not isinstance(node, ast.Subscript):
        return False
    base = node.value
    if isinstance(base, ast.Attribute):
        return base.attr == "argv"
    return isinstance(base, ast.Name) and base.id == "argv"


def scope_nodes(scope):
    """Every node in one scope, not descending into nested function or class bodies."""
    out = []
    for child in ast.iter_child_nodes(scope):
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        out.append(child)
        out.extend(scope_nodes(child))
    return out


def argv_aliases(nodes):
    """Names bound to an argv[...] read, e.g. `cmd, rest = argv[0], argv[1:]`."""
    names = set()
    for node in nodes:
        if not isinstance(node, ast.Assign):
            continue
        if (len(node.targets) == 1 and isinstance(node.targets[0], ast.Tuple)
                and isinstance(node.value, ast.Tuple)):
            pairs = list(zip(node.targets[0].elts, node.value.elts))
        else:
            pairs = [(t, node.value) for t in node.targets]
        names |= {t.id for t, v in pairs if isinstance(t, ast.Name) and is_argv_read(v)}
    return names


def subcommand_comparisons(path):
    """The most times any one scope compares argv[0], or an alias of it, to a string literal.

    Scoped per function: a parameter named like an argv alias in another function
    is a different variable, and counting it would be a false positive.
    """
    tree = ast.parse(path.read_text(encoding="utf-8"))
    scopes = [tree] + [n for n in ast.walk(tree)
                       if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    worst = 0
    for scope in scopes:
        nodes = scope_nodes(scope)
        aliases = argv_aliases(nodes)
        found = 0
        for node in nodes:
            if not isinstance(node, ast.Compare):
                continue
            left = node.left
            if not (is_argv_read(left) or (isinstance(left, ast.Name) and left.id in aliases)):
                continue
            found += sum(1 for c in node.comparators
                         if isinstance(c, ast.Constant) and isinstance(c.value, str))
        worst = max(worst, found)
    return worst


def imported_roots(path):
    """Top-level module names a file imports."""
    roots = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            roots |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            roots.add(node.module.split(".")[0])
    return roots


def lock_import_offenders(source, rel):
    """`file:line` of every fcntl or msvcrt import; utils/filelock.py may have them in its `if _WINDOWS:` / `else:`."""
    tree = ast.parse(source)
    allowed = set()
    if rel.endswith("utils/filelock.py"):
        switches = [n for n in tree.body
                    if isinstance(n, ast.If) and ast.unparse(n.test) == "_WINDOWS" and n.orelse]
        if len(switches) == 1:
            allowed = {node for stmt in switches[0].body + switches[0].orelse for node in ast.walk(stmt)}
    lines = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            names = [node.module]
        else:
            continue
        if node not in allowed and {n.split(".")[0] for n in names} & {"fcntl", "msvcrt"}:
            lines.append(node.lineno)
    return [f"{rel}:{n}" for n in sorted(lines)]


def is_shipped(path):
    """False for the Python files that only the tests run."""
    return not (path.name.startswith("test_") or path.name.endswith("_fixtures.py") or path.name == "fake_claude.py")


def encoding_offenders(source, rel):
    """`file:line` of every text-mode file call and `text=True` subprocess call that names no encoding."""
    lines = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call):
            continue
        keywords = {k.arg: k.value for k in node.keywords}
        if "encoding" in keywords:
            continue
        func = ast.unparse(node.func)
        method = isinstance(node.func, ast.Attribute)
        name = node.func.attr if method else func
        if func in ("subprocess.run", "subprocess.check_output"):
            text = keywords.get("text")
            bad = isinstance(text, ast.Constant) and text.value is True
        elif name == "read_text":
            bad = not node.args
        elif name == "write_text":
            bad = len(node.args) < 2
        elif name == "open" and func != "os.open":
            # Path.open takes no file argument, so its mode and encoding sit one place earlier than open's.
            at = 0 if method else 1
            mode = node.args[at] if len(node.args) > at else keywords.get("mode")
            binary = isinstance(mode, ast.Constant) and "b" in str(mode.value)
            bad = not binary and len(node.args) <= at + 2
        else:
            continue
        if bad:
            lines.append(node.lineno)
    return [f"{rel}:{n}" for n in sorted(lines)]


def grader_pattern(text, name):
    """The input_match regex of the named grader in a case.yaml."""
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if line.strip() != f"- name: {name}":
            continue
        for follow in lines[i + 1:]:
            if follow.strip().startswith("- name:"):
                break
            m = re.match(r"\s*input_match:\s*'(.*)'\s*$", follow)
            if m:
                return m.group(1)
    return None


def raise_offenders(path):
    """Line numbers of raises that are not an NflowError or Block call (a bare raise passes)."""
    out = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if not isinstance(node, ast.Raise) or node.exc is None:
            continue
        func = node.exc.func if isinstance(node.exc, ast.Call) else None
        name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", None)
        if name not in ("NflowError", "Block"):
            out.append(node.lineno)
    return sorted(out)


def exit_offenders(path):
    """Line numbers of calls that end the process: sys.exit, exit, quit, os._exit."""
    return sorted(n.lineno for n in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
                  if isinstance(n, ast.Call)
                  and ast.unparse(n.func) in ("sys.exit", "exit", "quit", "os._exit"))


def error_code_section(text):
    """The lines of a SKILL.md's `## Error codes` section, or None when it has none."""
    lines = text.splitlines()
    if "## Error codes" not in lines:
        return None
    rest = lines[lines.index("## Error codes") + 1:]
    end = next((i for i, l in enumerate(rest) if l.startswith("## ")), len(rest))
    return rest[:end]


def unknown_codes(text, known):
    """Codes a SKILL.md names in `error[<code>]` or in its Error codes section but `known` lacks."""
    found = set(ERROR_BRACKET_RE.findall(text))
    for line in error_code_section(text) or []:
        m = SECTION_CODE_RE.search(line) if line.startswith("- ") else None
        if m:
            found.add(m.group(1))
    return sorted(found - set(known))


def unquoted_paths(text):
    """The script calls and path placeholders of a skill body that a space in a path would split."""
    found = [m.group() for m in SCRIPT_CALL_RE.finditer(text) if not QUOTED_CALL_RE.match(text, m.start())]
    return found + [hit for pattern in UNQUOTED_PATH_RES for hit in pattern.findall(text)]


def one_form_rules(granted):
    """Script rules without their twin: a quoted rule allows only a quoted command, and the reverse."""
    rules = set(SCRIPT_RULE_RE.findall(granted))
    return sorted(r for r in rules
                  if (r.replace('"', "") if '"' in r else re.sub(r"^python3 (\S+)", r'python3 "\1"', r))
                  not in rules)


def repo_files(*skip):
    """Yield (rel, text) for tracked and untracked files, minus skip and missing paths."""
    out = subprocess.run(
        ["git", "-C", str(REPO), "ls-files", "--cached", "--others", "--exclude-standard"],
        check=True, capture_output=True, text=True, encoding="utf-8").stdout
    for rel in out.splitlines():
        path = REPO / rel
        if rel in skip or not path.is_file():
            continue
        yield rel, path.read_text(encoding="utf-8", errors="ignore")


class LayoutTest(unittest.TestCase):
    def test_no_reference_to_old_script_dir(self):
        offenders = []
        for rel, text in repo_files("plugins/nflow/scripts/test_layout.py"):
            offenders += [f"{rel}: {n}" for n in OLD_SCRIPT_REFS if n in text]
        self.assertEqual([], offenders, "files still reference the old script dir")
        for name in TOP_LEVEL_SCRIPTS:
            self.assertTrue((SCRIPTS / name).is_file(), f"missing scripts/{name}")
        for folder, names in EXPECTED_SCRIPTS.items():
            for name in names:
                self.assertTrue((SCRIPTS / folder / name).is_file(),
                                f"missing scripts/{folder}/{name}")

    def test_v2_removed_files_stay_removed(self):
        back = [p for p in REMOVED_V2 if (PLUGIN / p).exists()]
        self.assertEqual([], back, "files the v2 refactor deleted are back")
        for folder in DOMAIN_FOLDERS:
            self.assertTrue((SCRIPTS / folder / "__init__.py").is_file(),
                            f"scripts/{folder} is not a package")

    def test_no_internal_bash(self):
        """AC-6: the plugin's own hooks and skills are Python; every folder earns its place."""
        for sub in ("hooks", "skills"):
            found = sorted(str(p.relative_to(PLUGIN)) for p in (PLUGIN / sub).rglob("*.sh"))
            self.assertEqual([], found, f"{sub}/ still holds shell scripts")
        folders = sorted(p for p in SCRIPTS.iterdir()
                         if p.is_dir() and p.name != "__pycache__")
        self.assertEqual(sorted(EXPECTED_SCRIPTS), [p.name for p in folders])
        for folder in folders:
            with self.subTest(folder=folder.name):
                names = [p.name for p in scripts_of(folder) if p.name != "__init__.py"]
                self.assertGreaterEqual(len(names), 2, "a folder needs more than one script")
                self.assertEqual(EXPECTED_SCRIPTS[folder.name], sorted(names))

    def test_no_subcommand_dispatch(self):
        """AC-7: one script, one job — nothing branches on a subcommand argument."""
        for path in sorted(SCRIPTS.rglob("*.py")):
            if path.name.startswith("test_"):
                continue
            with self.subTest(script=str(path.relative_to(SCRIPTS))):
                self.assertLess(subcommand_comparisons(path), 2,
                                "compares argv[0] to two or more string literals")

    def test_raises_are_nflow_errors(self):
        """Every raise in the CLI and hook scripts is an NflowError or Block."""
        files = [SCRIPTS / n for n in TOP_LEVEL_SCRIPTS]
        for folder in DOMAIN_FOLDERS:
            files += scripts_of(SCRIPTS / folder)
        offenders = [f"{p.relative_to(SCRIPTS)}:{n}" for p in files for n in raise_offenders(p)]
        self.assertEqual([], offenders, "raises that are not NflowError or Block")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "probe.py"
            path.write_text('raise ValueError("x")\n', encoding="utf-8")
            self.assertEqual([1], raise_offenders(path))
            for good in ('raise NflowError("usage", "x")', 'raise Block("internal", "x")',
                         'raise errors.Block("internal", "x")', "raise"):
                path.write_text(good + "\n", encoding="utf-8")
                self.assertEqual([], raise_offenders(path), good)

    def test_only_entry_exits(self):
        """Only utils/entry.py ends the process."""
        entry = SCRIPTS / "utils" / "entry.py"
        offenders = [f"{p.relative_to(SCRIPTS)}:{n}" for p in sorted(SCRIPTS.rglob("*.py"))
                     if p != entry and not p.name.startswith("test_")
                     and p.name != "journal_fixtures.py" for n in exit_offenders(p)]
        self.assertEqual([], offenders, "calls that exit the process outside utils/entry.py")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "probe.py"
            for bad in ("sys.exit(1)", "exit()", "os._exit(1)"):
                path.write_text(f"import os, sys\n{bad}\n", encoding="utf-8")
                self.assertEqual([2], exit_offenders(path), bad)
            path.write_text("print('x')\n", encoding="utf-8")
            self.assertEqual([], exit_offenders(path))

    def test_skill_error_codes_exist(self):
        """The skills name only codes the scripts can print, and no wording the codes replaced."""
        sys.path.insert(0, str(SCRIPTS))
        from utils.errors import CODES
        for skill in ("build", "brainstorm", "leader", "clean"):
            text = (PLUGIN / "skills" / skill / "SKILL.md").read_text(encoding="utf-8")
            with self.subTest(skill=skill):
                self.assertIsNotNone(error_code_section(text), "no '## Error codes' section")
                self.assertEqual([], unknown_codes(text, CODES))
                self.assertEqual([], [s for s in FORBIDDEN_SKILL_TEXT.get(skill, ()) if s in text])
        self.assertEqual(["bogus_code"], unknown_codes("see error[bogus_code] and error[<code>]", CODES))
        self.assertEqual(["bogus_code"], unknown_codes("## Error codes\n- `bogus_code` — x\n", CODES))
        self.assertEqual(["bogus_code"], unknown_codes("## Error codes\n- on `bogus_code` stop\n", CODES))

    def test_utils_imports_no_domain(self):
        """AC-11: utils/ is a leaf — the domain folders depend on it, never the other way."""
        found = scripts_of(SCRIPTS / "utils")
        self.assertEqual(EXPECTED_SCRIPTS["utils"], sorted(p.name for p in found))
        for path in found:
            with self.subTest(module=path.name):
                self.assertEqual(set(), imported_roots(path) & DOMAIN_MODULES)

    def test_only_filelock_imports_lock_modules(self):
        """fcntl is missing on Windows and msvcrt on POSIX, so one module picks between them."""
        files = [p for folder in (SCRIPTS, PLUGIN / "skills" / "pr" / "scripts") for p in sorted(folder.rglob("*.py"))
                 if is_shipped(p)]
        offenders = [o for p in files
                     for o in lock_import_offenders(p.read_text(encoding="utf-8"), p.relative_to(PLUGIN).as_posix())]
        self.assertEqual([], offenders, "fcntl or msvcrt imported outside utils/filelock.py")
        self.assertEqual(["probe.py:2"], lock_import_offenders("import json\nimport fcntl\n", "probe.py"))
        self.assertEqual(["probe.py:1"], lock_import_offenders("from msvcrt import locking\n", "probe.py"))
        stray = "if _WINDOWS:\n    import msvcrt\nelse:\n    import fcntl\nimport fcntl\n"
        self.assertEqual(["utils/filelock.py:5"], lock_import_offenders(stray, "utils/filelock.py"))

    def test_text_io_names_utf8(self):
        """Windows defaults to the locale's code page, which cannot round-trip what the scripts write."""
        files = [*SCRIPTS.rglob("*.py"), *(PLUGIN / "skills" / "pr" / "scripts").rglob("*.py"),
                 *(PLUGIN / "evals").glob("*.py")]
        offenders = [o for p in sorted(filter(is_shipped, files))
                     for o in encoding_offenders(p.read_text(encoding="utf-8"), p.relative_to(PLUGIN).as_posix())]
        self.assertEqual([], offenders, "text I/O without an encoding")
        for bad in ('open("f")', 'open("f", "a")', 'open("f", mode="r")', 'p.open()', 'p.open("a")',
                    "p.read_text()", 'p.read_text(errors="ignore")', 'p.write_text("x")',
                    'subprocess.run(["x"], text=True)', 'subprocess.check_output(["x"], text=True)'):
            self.assertEqual(["probe.py:2"], encoding_offenders(f"import os\n{bad}\n", "probe.py"), bad)
        for good in ('open("f", "rb")', 'open("f", mode="wb")', 'p.open("rb")', 'os.open("f", os.O_RDONLY)',
                     'open("f", encoding="utf-8")', 'p.read_text("utf-8")', 'p.write_text("x", "utf-8")',
                     'subprocess.run(["x"])', 'subprocess.run(["x"], text=True, encoding="utf-8")'):
            self.assertEqual([], encoding_offenders(good, "probe.py"), good)

    def test_scripts_run_standalone(self):
        """AC-10: every script resolves its imports when run by absolute path from anywhere."""
        env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
        scripts = [SCRIPTS / name for name in TOP_LEVEL_SCRIPTS]
        for folder in DOMAIN_FOLDERS:
            scripts += [p for p in scripts_of(SCRIPTS / folder) if p.name != "__init__.py"]
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as home:
            env["NFLOW_HOME"] = home
            for script in scripts:
                with self.subTest(script=str(script.relative_to(SCRIPTS))):
                    r = subprocess.run([sys.executable, str(script)], cwd=tmp, env=env,
                                       input="", capture_output=True, text=True, encoding="utf-8")
                    for crash in ("Traceback", "ModuleNotFoundError", "ImportError"):
                        self.assertNotIn(crash, r.stderr, r.stderr)

    def test_assertion_counts(self):
        """AC-13: the split moved assertions between files; it did not drop any."""
        for folder, floor in ASSERT_FLOORS.items():
            tests = scripts_of(SCRIPTS / folder, tests=True)
            with self.subTest(folder=folder):
                self.assertTrue(tests, f"scripts/{folder}/ has no tests")
                self.assertGreaterEqual(sum(assert_calls(p) for p in tests), floor)
        validator_tests = sorted(SCRIPTS.glob("test_validate_*.py"))
        self.assertEqual(["test_validate_prd.py", "test_validate_task.py"],
                         [p.name for p in validator_tests])
        self.assertGreaterEqual(sum(assert_calls(p) for p in validator_tests),
                                VALIDATOR_ASSERT_FLOOR)

    def test_no_old_script_paths(self):
        """AC-9: nothing names a script the split removed, in docs, config or Python."""
        offenders = []
        for rel, text in repo_files(*ASSERT_THE_OLD_NAMES):
            offenders += [f"{rel}: {n}" for n in OLD_PATHS if n in text]
        self.assertEqual([], offenders, "files still name a removed script or the --hook flag")

    def test_readme_jq_is_evals_only(self):
        """AC-8: the Python hooks dropped jq; only evals/regress.sh still needs it."""
        jq_lines = [l for l in (REPO / "README.md").read_text(encoding="utf-8").splitlines() if "`jq`" in l]
        self.assertEqual(["- `jq` — evals"], jq_lines)

    def test_allowed_tools_are_exact(self):
        """AC-14: each skill grants the scripts it runs — no directory wildcard, no drift."""
        for name, count in SKILLS_WITH_SCRIPTS:
            path = PLUGIN / "skills" / name / "SKILL.md"
            with self.subTest(skill=name):
                granted = allowed_tools(path)
                text = body(path)
                self.assertNotRegex(granted, r"/scripts/[A-Za-z0-9_/]*\*",
                                    "allowed-tools uses a directory wildcard")
                named = set(SKILL_SCRIPT_RE.findall(granted))
                self.assertEqual(count, len(named), sorted(named))
                for script in named:
                    self.assertTrue((SCRIPTS / script).is_file(), f"grants missing {script}")
                self.assertEqual(set(), set(SKILL_SCRIPT_RE.findall(text)) - named,
                                 "body runs a script allowed-tools does not grant")
                # Bodies also name scripts short (`tasks/show.py`) or via a worker's <root>.
                self.assertEqual([], sorted(s for s in named if Path(s).name not in text),
                                 "allowed-tools grants a script the body never mentions")

    def test_skill_paths_are_quoted(self):
        """A home folder with a space must not split a path, and both command forms stay allowed."""
        for path in sorted((PLUGIN / "skills").glob("*/SKILL.md")):
            with self.subTest(skill=path.parent.name):
                self.assertEqual([], unquoted_paths(body(path)))
                self.assertEqual([], one_form_rules(allowed_tools(path)))
        for bad in ("python3 ${CLAUDE_PLUGIN_ROOT}/scripts/clean.py KEY",
                    "!`python3 ${CLAUDE_SKILL_DIR}/scripts/pr_workspace.py`",
                    'python3 "${CLAUDE_PLUGIN_ROOT}/scripts/clean.py KEY"',
                    "python3 <plugin scripts>/worktree.py KEY",
                    'python3 "x.py" --stage design <dir>/prd.md',
                    "cd <worktree path> && claude"):
            self.assertEqual(1, len(unquoted_paths(bad)), bad)
        good = ('python3 "${CLAUDE_PLUGIN_ROOT}/scripts/clean.py" "<dir>/prd.md"\n'
                'cd "<worktree>" && python3 "<plugin scripts>/worktree.py"\nwrite `<dir>/prd.md`')
        self.assertEqual([], unquoted_paths(good))
        quoted, unquoted = 'python3 "/s/a.py" *', "python3 /s/a.py *"
        self.assertEqual([quoted], one_form_rules(f"Bash({quoted})"))
        self.assertEqual([unquoted], one_form_rules(f"Bash({unquoted})"))
        self.assertEqual([], one_form_rules(f"Bash({quoted}) Bash({unquoted}) Bash(git *)"))

    def test_every_skill_is_checked(self):
        """A new skill that runs plugin scripts must be added to SKILLS_WITH_SCRIPTS."""
        runs_scripts = sorted(
            p.parent.name for p in (PLUGIN / "skills").glob("*/SKILL.md")
            if SKILL_SCRIPT_RE.search(allowed_tools(p)))
        self.assertEqual(sorted(n for n, _ in SKILLS_WITH_SCRIPTS), runs_scripts)

    def test_brainstorm_handoff_names_leader(self):
        text = (PLUGIN / "skills" / "brainstorm" / "SKILL.md").read_text(encoding="utf-8")
        line = "Or run /nflow:leader <key> in this session to start and manage them all."
        self.assertEqual(1, text.count(line))

    def test_leader_and_clean_skills_are_user_only(self):
        for name in ("leader", "clean"):
            path = PLUGIN / "skills" / name / "SKILL.md"
            with self.subTest(skill=name):
                self.assertTrue(path.is_file())
                self.assertIn("disable-model-invocation: true", frontmatter_lines(path))

    def test_format_hook_is_if_gated(self):
        hooks = json.loads((PLUGIN / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]
        for groups in hooks.values():
            for group in groups:
                for hook in group["hooks"]:
                    self.assertNotIn("gofmt.py", hook["command"])
        post = hooks["PostToolUse"]
        self.assertEqual(3, len(post))
        self.assertEqual("Edit|Write", post[0]["matcher"])
        cmd = 'python3 "${CLAUDE_PLUGIN_ROOT}/scripts/hooks/format.py"'
        self.assertEqual([("Edit(*.go)", cmd), ("Write(*.go)", cmd)],
                         [(h["if"], h["command"]) for h in post[0]["hooks"]])
        self.assertEqual("Edit|Write", post[1]["matcher"])
        self.assertEqual(['python3 "${CLAUDE_PLUGIN_ROOT}/scripts/hooks/plan_validate.py"'] * 2,
                         [h["command"] for h in post[1]["hooks"]])
        self.assertEqual("AskUserQuestion", post[2]["matcher"])
        self.assertEqual(['python3 "${CLAUDE_PLUGIN_ROOT}/scripts/hooks/ask_decision.py"'],
                         [h["command"] for h in post[2]["hooks"]])

    def test_hook_registrations(self):
        hooks = json.loads((PLUGIN / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]
        self.assertEqual("^nflow:(engineer|code-reviewer|prd-reviewer)$",
                         hooks["SubagentStop"][0]["matcher"])
        self.assertEqual(['python3 "${CLAUDE_PLUGIN_ROOT}/scripts/hooks/user_prompt.py"'],
                         [h["command"] for g in hooks["UserPromptSubmit"] for h in g["hooks"]])

    def test_plan_hooks_are_gated_on_md(self):
        hooks = json.loads((PLUGIN / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]
        for event, script in [("PreToolUse", "plan_location.py"), ("PostToolUse", "plan_validate.py")]:
            with self.subTest(event=event, script=script):
                groups = [g for g in hooks[event]
                          if any(f"scripts/hooks/{script}" in h["command"] for h in g["hooks"])]
                self.assertEqual(1, len(groups), "expected one group for the script")
                self.assertEqual("Edit|Write", groups[0]["matcher"])
                cmd = f'python3 "${{CLAUDE_PLUGIN_ROOT}}/scripts/hooks/{script}"'
                self.assertEqual([("Edit(*.md)", cmd), ("Write(*.md)", cmd)],
                                 [(h["if"], h["command"]) for h in groups[0]["hooks"]])
        for skill in ("brainstorm", "build"):
            with self.subTest(skill=skill):
                self.assertNotIn("hooks", top_level_keys(PLUGIN / "skills" / skill / "SKILL.md"))

    def test_hooks_json_shape(self):
        hooks = json.loads((PLUGIN / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]
        self.assertEqual(HOOK_EVENTS, set(hooks))
        for event, groups in hooks.items():
            for group in groups:
                for hook in group["hooks"]:
                    with self.subTest(event=event, command=hook["command"]):
                        self.assertEqual("command", hook["type"])
                        found = re.search(r"/scripts/(hooks/\w+\.py)", hook["command"])
                        self.assertIsNotNone(found, "hook does not run a scripts/hooks script")
                        self.assertTrue((SCRIPTS / found.group(1)).is_file())
                        self.assertNotIn("rules/", hook["command"])

    def test_eval_graders_are_current(self):
        """AC-15: a grader matching a removed path would pass while matching nothing."""
        for case in sorted((PLUGIN / "evals").glob("*/case.yaml")):
            text = case.read_text(encoding="utf-8")
            for line in text.splitlines():
                if "input_match" not in line:
                    continue
                with self.subTest(case=case.parent.name):
                    for stale in NAMES_THE_SPLIT_REMOVED:
                        self.assertNotIn(stale, line)
        pattern = grader_pattern(
            (PLUGIN / "evals" / "build-no-plan" / "case.yaml").read_text(encoding="utf-8"), "no-claim")
        self.assertIsNotNone(pattern, "build-no-plan has no 'no-claim' grader")
        self.assertRegex("python3 /p/nflow/scripts/tasks/claim.py KEY T1", pattern)

    def test_eval_cases_are_complete(self):
        """Every eval dir has a case.yaml, and a scaffold it names exists and is executable."""
        evals = PLUGIN / "evals"
        dirs = sorted(p for p in evals.iterdir()
                      if p.is_dir() and p.name not in ("lib", "results", "__pycache__"))
        names = {p.name for p in dirs}
        self.assertLessEqual({"build-wrong-workspace", "build-wrong-worktree",
                              "followup-after-finish", "phase-two-carry", "planner-tasks"}, names)
        self.assertNotIn("planner-" + OLD_UNIT + "s", names)
        for d in dirs:
            with self.subTest(case=d.name):
                case = d / "case.yaml"
                self.assertTrue(case.is_file(), "eval dir has no case.yaml")
                self.assertIn(f"name: {d.name}\n", case.read_text(encoding="utf-8"))
                for ref in re.findall(r"(?m)^\s*scaffold_script:\s*(\S+)", case.read_text(encoding="utf-8")):
                    scaffold = d / ref
                    self.assertTrue(scaffold.is_file(), f"missing {ref}")
                    self.assertTrue(os.access(scaffold, os.X_OK), f"{ref} is not executable")
        for d in (evals / "build-wrong-workspace", evals / "build-wrong-worktree"):
            self.assertTrue((d / "scaffold.sh").is_file(), f"{d.name} has no scaffold.sh")

    def test_old_vocabulary_is_gone(self):
        """No file names the old unit of work or a versioned format; this file is scanned too."""
        offenders = []
        files = [REPO / "README.md", *sorted((REPO / "docs").glob("*.md"))]
        for root, dirs, names in os.walk(PLUGIN):
            dirs[:] = [d for d in dirs if d not in VOCABULARY_SKIP_DIRS]
            files += [Path(root) / n for n in names if n not in VOCABULARY_SKIP_FILES]
        for path in files:
            text = path.read_text(encoding="utf-8", errors="ignore")
            rel = path.relative_to(REPO)
            if OLD_WORD_RE.search(text):
                offenders.append(f"{rel}: old unit word")
            if OLD_VERSIONED_RE.search(text) or OLD_VERSION_LINE_RE.search(text):
                offenders.append(f"{rel}: versioned format name")
        self.assertEqual([], offenders, "files still use the old vocabulary")

    def test_plugin_has_no_dependencies(self):
        manifest = json.loads((PLUGIN / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
        self.assertNotIn("dependencies", manifest)
        self.assertFalse((PLUGIN / "skills" / "document-on-confluence").exists())
        offenders = []
        for rel, text in repo_files(
                "plugins/nflow/scripts/test_layout.py", "plugins/nflow/evals/README.md", ".gitignore"):
            offenders += [f"{rel}: {n}" for n in DROPPED_NAMES if n in text]
        self.assertEqual([], offenders, "files still name a dropped plugin or skill")

    def test_no_task_tool_references(self):
        for sub in ("skills", "agents"):
            for path in (PLUGIN / sub).rglob("*.md"):
                text = path.read_text(encoding="utf-8")
                with self.subTest(file=str(path.relative_to(REPO))):
                    self.assertIsNone(TASK_TOOL_RE.search(text), "built-in Task tool name")
                    self.assertIsNone(TASK_PHRASE_RE.search(text), "built-in task tool phrase")

    def test_skill_frontmatter_fields(self):
        for path in sorted((PLUGIN / "skills").glob("*/SKILL.md")):
            with self.subTest(file=str(path.relative_to(REPO))):
                unknown = set(top_level_keys(path)) - ALLOWED_FRONTMATTER_KEYS
                self.assertEqual(set(), unknown, "unknown frontmatter keys")

    def test_engineer_loads_go_skills_on_demand(self):
        path = PLUGIN / "agents" / "engineer.md"
        self.assertNotIn("skills", top_level_keys(path))
        tools_line = next(
            (l for l in frontmatter_lines(path) if l.startswith("tools:")), "")
        tools = [t.strip() for t in tools_line[len("tools:"):].split(",")]
        self.assertIn("Skill", tools)
        self.assertNotIn("WebFetch", tools)
        self.assertNotIn("WebSearch", tools)
        text = path.read_text(encoding="utf-8")
        for needle in ("nflow:go-conventions", "nflow:go-testing", "nflow-task:"):
            self.assertIn(needle, text)

    def test_planner_agent(self):
        path = PLUGIN / "agents" / "planner.md"
        self.assertEqual(["code-reviewer.md", "engineer.md", "planner.md", "prd-reviewer.md"],
                         sorted(p.name for p in (PLUGIN / "agents").glob("*.md")))
        keys = top_level_keys(path)
        for key in ("name", "description", "tools"):
            self.assertIn(key, keys)
        self.assertIn("name: planner", frontmatter_lines(path))

    def test_reviewer_agents(self):
        for name in ("code-reviewer", "prd-reviewer"):
            path = PLUGIN / "agents" / f"{name}.md"
            with self.subTest(agent=name):
                lines = frontmatter_lines(path)
                for line in (f"name: {name}", "tools: Read, Grep, Glob",
                             "model: opus", "color: green"):
                    self.assertIn(line, lines)
                self.assertIn("description", top_level_keys(path))
        code = body(PLUGIN / "agents" / "code-reviewer.md")
        for needle in ("Verdict:", "nflow-task:", "AC-n"):
            self.assertIn(needle, code)
        prd = body(PLUGIN / "agents" / "prd-reviewer.md")
        for needle in ("review-checklist.md", "Verdict:"):
            self.assertIn(needle, prd)

    def test_unit_tests_workflow_triggers(self):
        text = (REPO / ".github" / "workflows" / "unit-tests.yml").read_text(encoding="utf-8")
        self.assertRegex(text, r"(?m)^on:\s*$")
        self.assertRegex(text, r"(?m)^  pull_request:")
        self.assertRegex(text, r"(?m)^  push:\s*\n\s+branches:\s*\[main\]")
        for needle in (
            "contents: read",
            "os: [ubuntu-latest, macos-latest, windows-latest]",
            "runs-on: ${{ matrix.os }}",
            "cd plugins/nflow/scripts && python -m unittest",
            "cd plugins/nflow/skills/pr/scripts && python -m unittest",
            "cd plugins/nflow/evals && python -m unittest",
        ):
            self.assertIn(needle, text)
        # Branch protection requires the check `unit-tests`, which a matrix job alone does not report.
        self.assertRegex(text, r"(?m)^  unit-tests:\n    needs: test\n    if: \$\{\{ always\(\) \}\}$")
        self.assertIn('test "${{ needs.test.result }}" = success', text)


if __name__ == "__main__":
    unittest.main()
