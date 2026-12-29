#!/usr/bin/env python3
"""PreToolUse Edit|Write|Bash|PowerShell: in the nflow mode, block writes to frozen nflow files and to generated files.

Hook JSON on stdin. Edit and Write are judged on tool_input.file_path, Bash and PowerShell on
tool_input.command; any other tool is ignored. Covers direct edits, in-place
sed/perl/awk, tee, and output redirections.
A generated file is decided by a DO NOT EDIT or @generated marker in the first 5 lines of an
existing file, by name for exported.graphql, and by the Go name rules for a file that does not
exist yet.
Frozen nflow files: <NFLOW_HOME>/<key>/journal.jsonl, the seal file and the prd-p<N>.md archives
are written only by the nflow scripts. A key dir in the old layout (paths.old_layout) is ignored
by every key-dir rule.
Three rules read nflow state:
- Task files <NFLOW_HOME>/<key>/tasks/T<n>.md are immutable once T<n> is registered in the
  journal (live or closed phase); a new task id may still be written.
- An approved prd.md is frozen while the live phase has a planned task (a build may run
  against it); archiving the phase with plans/archive.py frees it.
- A session whose payload cwd is inside a root of its own key (a worktree or a PRD repo of the
  key, when the key is unfinished) may not write inside a different root of that key. Other
  keys are never read.
The root rule falls open when nflow state cannot be read; the task and prd rules fall closed
(an unreadable journal is a reason to stop, not to edit).
The guard runs only in the nflow mode, a worker record (utils/roles.py, a file
<NFLOW_HOME>/<key>/sessions/worker*.json written by /nflow:brainstorm and /nflow:build). Without
one every rule is off and the session works as if the plugin were absent; only the four
always-on rules below still run.
A deliberate block is an exit 0 deny JSON whose reason is "[<code>] <message>". An unexpected
failure is a deny too ("[internal] ...") in a session with a record; without one the
failure exits 1 with one stderr line and a record in errors.jsonl.
A Bash call of worktree.py without --dry-run or --decline gets permissionDecision "ask" with the
dry-run plan as the reason, so the user confirms every worktree before it is created.
A Bash call that runs leader/state.py with python is denied (user_only), with or without a record,
like the worktree.py confirmation: only the user registers a leader, through /nflow:leader. The
other leader scripts refuse a session that is not the registered leader.
A write to <NFLOW_HOME>/<key>/sessions/<name>.json (Edit, Write or a Bash writer) is denied
(journal_protected), with or without a record: only utils/roles.py writes the role records, and
the leader session holds no worker record.
A write to <NFLOW_HOME>/<key>/trace.jsonl or trace.1.jsonl (Edit, Write or a Bash writer) is denied
(journal_protected), with or without a record: only utils/trace.py writes the trace.
A session that leads a key (the leader record, utils/roles.py) gets three more rules, whatever the
nflow mode; all deny with leader_routes. The leader does not change a worker's worktree: an Edit or
Write inside a workspace worktree of the key is denied, and so is a Bash command that touches one
(by payload cwd, a followed cd, a worktree path in the text, or a cd the guard cannot follow) unless
every part of it is read-only. The leader does not write the key's prd.md, tasks/<name>.md or
journal.jsonl, and does not run the plan scripts (tasks/decide.py, set_status.py, claim.py,
register.py and state.py; plans/archive.py and state.py). Each reason names the route: tasks/add.py then
leader/start.py, or /nflow:brainstorm. The worktree rule falls open when the journal cannot be
replayed. These rules are a regex guardrail, not a sandbox.
For Bash, a target is also judged against the directory set by earlier parts of the command
(split on &&, ||, ; and newlines): a part that is exactly `cd <one literal path>` is followed. Any
other cd (cd alone, cd -, a flag, a variable path, a cd inside { }, then, do or else) makes the
directory unknown, and a subshell ( ... ) and pushd are not followed; after an unknown cd the
sessions/<name>.json and trace rules still deny by name.
On Windows a path may be written C:\\, C:/, /c/ or, in Bash, with doubled backslashes: forward (one
path) and searchable (command text) give every form the same decision. Elsewhere both change nothing.
PowerShell (Claude Code's second shell tool on Windows) is not parsed like Bash. In a session with a
worker or leader record every PowerShell call is denied (use_bash). Without one the four always-on
rules are checked by name, on every platform, in a text where each run of \\ and / is one /, so
C:\\ and C:/ paths and a quoted interpreter (& "C:\\...\\python.exe" "<script>") read the same:
leader/state.py is denied, worktree.py asks, and a command in the nflow home (it names .nflow,
NFLOW_HOME or the home path, or its cwd is inside; <NFLOW_HOME>/worktrees does not count) that
holds a writer and names a session record or a trace is denied (journal_protected).
Known limits of the PowerShell check: a path built from variables, a wildcard or folder delete, and
a relative path from above a renamed nflow home are not seen, nor is a writer called by its full path
with a relative target in one quoted text ("/bin/rm x/trace.jsonl"); a command that reads a trace and
writes another file in one call is refused.
"""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import os
import re

from utils import entry, frontmatter, journal, keys, paths, roles, seal
from utils.errors import Block
import validate_task
import worktree

_WINDOWS = os.name == "nt"
SCRIPTS_DIR = pathlib.Path(__file__).resolve().parents[1].as_posix()
# python, or py: the launcher of Python on Windows, which takes a version option such as -3 or -V:3.13.
PYTHON = r"(?:python[0-9.]*|(?<![\w.-])py)(?:\.exe)?"
PYTHON_VERSION = r"(?:\s+-(?:V:)?[0-9][\w.-]*)?"

PROTECTED_SUFFIXES = (".pb.go", ".pb.gw.go", ".gen.go", "_mock.go")
PROTECTED_PREFIXES = ("mock_",)
PROTECTED_NAMES = ("wire_gen.go", "generated.go", "models_gen.go")
PROTECTED_ANY_NAME = ("exported.graphql",)   # any extension, any directory
MOCK_DIR = re.compile(r"/(mock|mocks)/[^/]+\.go$")
GENERATED_MARKER = re.compile(r"DO NOT EDIT|@generated", re.I)

# Redirect targets: the token right after >, >> or >| (clobber), bare or quoted, ending in a
# watched extension; "journal.jsonl.bak" is not "journal.jsonl".
EXT = r"\.(?:go|graphql|json|jsonl|md|py|sha256)"
END = r"(?=[\s|;&)]|$)"
REDIRECT = re.compile(r">{1,2}\|?\s*(?:\"[^\"\n]*" + EXT + r"\"|'[^'\n]*" + EXT + r"'|[^\s|;&\"'<>]*" + EXT + END + ")")
SEGMENT = re.compile(r"(?:>\||[^|;&\n])+")  # a clobber redirect ">|" stays inside its segment
# Generated files whose generator prints to stdout: a redirect into the file is allowed only
# from a command segment that starts with the generator. Other generators write files themselves.
def generator_redirects(folder):
    """{generated name: pattern of a segment that starts with its generator}; `folder` matches the path before it."""
    return {"exported.graphql": re.compile(
        r"\s*\(?\s*(?:(?:npx|bunx|pnpm\s+dlx|yarn\s+dlx)\s+(?:-\S+\s+)*)?" + folder + r"get-graphql-schema(?:@\S+)?\s")}


GENERATOR_REDIRECTS = generator_redirects(r"(?:\S*/)?")
# On Windows \ separates too, after a path character only: \name alone is an escaped command name.
WINDOWS_GENERATOR_REDIRECTS = generator_redirects(r"(?:\S*/|\S*[^\s\\(]\\+)?")
# Commands that write in place. Only these segments are scanned, so a read-only
# command that merely mentions a file passes.
WRITERS = (r"(?:sed|perl)\s+(?:-[A-Za-z0-9-]+\s+)*-(?:[A-Za-z]*i|-in-place)\S*"
           r"|g?awk\s+-i\s*inplace|tee|mv|cp|rsync|install|rm")
WRITER_SEGMENT = re.compile(r"(?:^|[|;&(])[ \t]*(?:" + WRITERS + r")(?:[ \t][^|;&]*)?")
WRITER_FILE = re.compile(r"\"[^\"\n]*" + EXT + r"\"|'[^'\n]*" + EXT + r"'|[^\s\"'|;&<>]+" + EXT + END)


def script_call(name):
    """A python call of the script `name`. A quoted path may hold spaces, so a leading quote runs to the name."""
    return PYTHON + PYTHON_VERSION + r"\s+(?:\"[^\"]*|'[^']*|\S*)" + re.escape(name)


# bash_write_targets_with_dirs: command parts, the word cd, and a cd of exactly one literal path.
COMMAND_PARTS = re.compile(r"&&|\|\||;|\n")
CD_WORD = re.compile(r"(?<![\w./-])cd(?![\w./-])")
# On Windows \ separates too: cd before a \ is a name, and so is cd after a \ unless the backslashes
# stand where a command word can start (\cd is an escaped cd).
WINDOWS_CD_WORD = re.compile(r"""(?:(?<![\w./\\-])|(?<![^\s;|&({`"'=<>$!])\\+)cd(?![\w./\\-])""")
PURE_CD = re.compile(r"cd\s+(\"[^\"$`]*\"|'[^'$`]*'|[^\s\"'$`<>|&;(){}-][^\s\"'$`<>|&;(){}]*)")
WORKTREE_CALL = re.compile(script_call("worktree.py") + r"[\"']?(?=\s|$)([^|;&]*)")
LEADER_STATE = re.compile(script_call("leader/state.py"))
JOURNAL_MSG = ("journal.jsonl is written only by the tasks/ scripts, worktree.py and plans/archive.py: "
               "python3 {scripts_dir}/tasks/register.py|claim.py|set_status.py|add.py|decide.py|record_commit.py ..., "
               "python3 \"{scripts_dir}/worktree.py\" <key>, python3 \"{scripts_dir}/plans/archive.py\" <key> ...")
SESSION_MSG = "{p} is a session record; only utils/roles.py writes it."
TRACE_NAMES = ("trace.jsonl", "trace.1.jsonl")
TRACE_MSG = "{p} is a trace file; only utils/trace.py writes it."
USER_ONLY_MSG = "leader/state.py runs only from /nflow:leader, typed by the user"

# The PowerShell rules: nflow keeps one command parser, the Bash one, so these go by name alone.
USE_BASH_MSG = ("nflow checks shell commands in the Bash tool only. Run this with the Bash tool "
                "(on Windows it comes with Git for Windows).")
POWERSHELL_RECORD_MSG = "nflow session records and traces are written only by nflow's scripts."
INTERPRETER_QUOTE = re.compile("(" + PYTHON + r")[\"']")
# A quoted text that is one path; group 2 is its last name. A second path or an option after a space makes it a command.
QUOTED_PATH = re.compile(
    r"""(["'])(?:[A-Za-z]:|~|\.{1,2}|\$[\w:{}]+)?/(?:(?!\s(?:[-/~$.]|[A-Za-z]:))[^"';|&<>\r\n])*/([^"'/;|&<>\r\n]*)\1""")
POWERSHELL_WRITER = re.compile(
    r"(?<![\w.-])"
    r"(?!(?<=/)[\w-]+/)"  # a name between two slashes is a folder of a path, not a call
    r"(?![\w-]+/(?!(?:[a-z]/)*[a-z]\s))"  # so is a name before a slash, unless a cmd switch follows (del/q file)
    r"(?:(?:set|add|clear)-content|out-file|tee-object|(?:new|set|clear|copy|move|rename|remove)-item"
    r"|sc|ac|clc|tee|ni|si|cli|cp|copy|cpi|mv|move|mi|ren|rni|rm|rmdir|rd|del|erase|ri)(?![\w.-])"
    r"|>(?!>?\s*\$null\b|&\d)"
    r"|\[(?:System\.)?IO\.File\]::(?:Write|Append|Create|Open|Copy|Move|Replace|Delete)", re.I)
RECORD_NAME = re.compile(r"(?<![\w.-])(?:sessions/[\w.-]+\.json|trace(?:\.1)?\.jsonl)(?![\w.-])", re.I)
JSON_NAME = re.compile(r"[\w-]\.json(?![\w.-])", re.I)
SESSIONS_FOLDER = re.compile(r"(?<![\w.-])sessions(?![\w.-])", re.I)

# The leader rules. A command that touches a worktree passes only when every part is one of these.
READ_ONLY_COMMANDS = frozenset(("cd", "pwd", "ls", "cat", "head", "tail", "wc", "grep", "sort", "cut", "tr", "jq",
                                "echo", "test", "[", "diff", "stat", "file", "true"))
READ_ONLY_GIT = frozenset(("status", "log", "diff", "show", "fetch", "ls-files", "ls-remote", "rev-parse",
                           "merge-base", "blame"))
READ_ONLY_GH = frozenset((("pr", "view"), ("pr", "list"), ("pr", "checks"), ("pr", "diff"),
                          ("run", "view"), ("run", "list")))
LEADER_SCRIPTS = ("leader/start.py", "leader/status.py", "leader/wait.py", "leader/stop.py", "tasks/add.py")
PLAN_SCRIPTS = ("tasks/decide.py", "tasks/set_status.py", "tasks/claim.py", "tasks/register.py",
                "plans/archive.py", "tasks/state.py", "plans/state.py")
PLAN_SCRIPT_CALL = re.compile("|".join(script_call(name) for name in PLAN_SCRIPTS))
# A double-quoted leader script path, a whole word. A leading - would make python read it as an option
# (-c runs the text as code); leading white space is refused too, as a second barrier.
QUOTED_LEADER_SCRIPT = re.compile(
    r'"(?![-\s])([^"$`\r\n]*[/\\]+scripts[/\\]+('
    + "|".join(re.escape(name).replace("/", r"[/\\]+") for name in LEADER_SCRIPTS)
    + r'))"(?=[ \t\n;|&]|$)')
PLAN_FILES = ("prd.md", "journal.jsonl")
UNREADABLE_QUOTES = re.compile(r"""\\['"]|\$'""")  # a backslash before a quote, or $'...'
# A line continuation: a newline after an odd number of backslashes. \\ is a literal backslash.
CONTINUED_LINE = re.compile(r"(?<!\\)((?:\\\\)*)\\\n")
# The pieces of a Bash command that decide whether a line continues: a comment (group 1), a word, a quoted text.
SHELL_TEXT = re.compile(r"""((?<![^\s;&|()<>])\#[^\n]*)
    |(?:\\[^\n]|[^\s;&|()<>'"\\])(?:\\.|[^\s;&|()<>'"\\])*
    |'[^']*'|"(?:\\.|[^"\\])*"|\\\n""", re.S | re.X)
HERE_DOCUMENT = re.compile(r"(?<!<)<<(?!<)")
NAME_VALUES = re.compile(r"(?:[A-Za-z_]\w*=\S*(?:\s+|$))+")
# Options of sort and git that name a program to run. --exec is the other name of --upload-pack in git ls-remote.
PROGRAM_OPTIONS = ("--compress-program", "--upload-pack", "--exec")
HARMLESS_REDIRECT = re.compile(r"\d*>>?\s*/dev/null(?=\s|$)|\d*>&[12](?=\s|$)")
PLAN_ROUTES = ("A request that conflicts with the prd (changes its Goal, Scope, an AC or the Approach): "
               "the user runs /nflow:brainstorm {key}.")
ADD_ROUTE = "python3 \"{scripts_dir}/tasks/add.py\" {key} --workspace {ws} --title <t> --why <the user's request>"
WORKTREE_MSG = ("{target} is in {label}. The leader does not change a worker's worktree. "
                "A request that does not conflict with the prd: " + ADD_ROUTE + ", then python3 "
                "\"{scripts_dir}/leader/start.py\" {key} {ws} and send its message. " + PLAN_ROUTES)
UNKNOWN_WORKTREE_MSG = ("This command may change a worktree of {key}. The leader does not change a worker's "
                        "worktree. A request that does not conflict with the prd: " + ADD_ROUTE + ", then python3 "
                        "\"{scripts_dir}/leader/start.py\" {key} {ws} and send its message. " + PLAN_ROUTES)
PLAN_MSG = ("{target} changes the plan of {key}. The leader does not change the plan. " + PLAN_ROUTES
            + " A request that does not conflict with the prd: " + ADD_ROUTE + " ...")
SEAL_MSG = "{p} seals the frozen archives; only plans/archive.py writes it."
ARCHIVE_MSG = "{p} is a frozen archive; only plans/archive.py writes archives."
PRD_MSG = ("{p} is approved and the live phase has a planned task; a build may be running against it. "
           "To change the plan, run python3 \"{scripts_dir}/plans/archive.py\" <key> --outcome done|superseded "
           "--note <text> first, then write the new version.")


def forward(path):
    """One path with / as the separator and a leading /c/ read as C:/, on Windows; unchanged elsewhere."""
    if not _WINDOWS:
        return path
    return paths.windows_path(path)


def last_name(path):
    """The last part of a path in any form that forward reads."""
    return forward(path).rsplit("/", 1)[-1]


def continued(command):
    """command with each line continuation as a space. A backslash at the end of a comment does not continue it."""
    return SHELL_TEXT.sub(lambda m: m[0] if m[1] else CONTINUED_LINE.sub(r"\1 ", m[0]), command)


def slashed(command):
    """command with each run of / and \\ as one /."""
    return re.sub(r"[/\\]+", "/", continued(command))


def searchable(command):
    """Command text to search for paths and script names in, on Windows; unchanged elsewhere.
    Never for reading quotes: a backslash before a quote turns into /."""
    return slashed(command) if _WINDOWS else command


def is_absolute(path):
    """os.path.isabs, plus on Windows a path that starts with / (Git Bash reads it as absolute)."""
    return os.path.isabs(path) or (_WINDOWS and path.startswith("/"))


def is_protected(path):
    """True for a generated file.

    Gate order matters: PROTECTED_ANY_NAME matches any extension and is checked
    first; every other rule applies only when the path ends '.go'. Without that
    gate, PROTECTED_PREFIXES would block testdata/mock_response.json.
    """
    path = forward(path)
    base = path.rsplit("/", 1)[-1]
    if base in PROTECTED_ANY_NAME:
        return True
    if not path.endswith(".go"):
        return False
    if (base.endswith(PROTECTED_SUFFIXES) or base.startswith(PROTECTED_PREFIXES)
            or base in PROTECTED_NAMES):
        return True
    return bool(MOCK_DIR.search(path))


def is_generated(path, cwd=""):
    """True when path is a generated file.

    exported.graphql is generated by name. An existing file is generated when one of its
    first 5 lines has a DO NOT EDIT or @generated marker, whatever its name or extension;
    an unreadable one is not (fail open). A file that does not exist yet falls back to the
    Go name rules in is_protected.
    """
    path = forward(path)
    if path.rsplit("/", 1)[-1] in PROTECTED_ANY_NAME:
        return True
    p = resolve_target(path, cwd)
    if not p.exists():
        return is_protected(path)
    try:
        with open(p, encoding="utf-8", errors="ignore") as f:
            head = "".join(next(f, "") for _ in range(5))  # the first 5 lines
    except OSError:
        return False
    return bool(GENERATED_MARKER.search(head))


def bash_write_targets(command):
    """Paths a command would write: redirect targets, then in-place writers' file args.
    A redirect from the generator that owns the target (GENERATOR_REDIRECTS) is not a write."""
    targets = []
    generators = WINDOWS_GENERATOR_REDIRECTS if _WINDOWS else GENERATOR_REDIRECTS
    for segment in SEGMENT.findall(command):
        for m in REDIRECT.finditer(segment):
            target = forward(m.group(0).lstrip(">|").strip().strip("\"'"))
            generator = generators.get(target.rsplit("/", 1)[-1])
            if not (generator and generator.match(segment)):
                targets.append(target)
    for segment in WRITER_SEGMENT.finditer(command):
        targets += [forward(f.strip("\"'")) for f in WRITER_FILE.findall(segment.group(0))]
    return targets


def command_dirs(command, cwd):
    """([(part, base)], end): each part of the command with the directory set by the earlier `cd` parts
    (base starts as cwd, None after a cd the guard cannot follow), and the directory after the last part.
    Pure; see the module docstring."""
    parts = []
    base = cwd
    cd_word = WINDOWS_CD_WORD if _WINDOWS else CD_WORD
    for part in COMMAND_PARTS.split(continued(command)):
        part = part.strip()
        parts.append((part, base))
        if not cd_word.search(part):
            continue
        m = PURE_CD.fullmatch(part)
        if not m:
            base = None
            continue
        path = m.group(1)
        if path[0] in "\"'":
            path = path[1:-1]
        path = forward(paths.expand_user(path))
        if is_absolute(path):
            base = path
        elif base is not None:
            base = os.path.normpath(os.path.join(base, path))
            if _WINDOWS:  # normpath writes \; no drive rewrite here, the target is joined to this first
                base = base.replace("\\", "/")
    return parts, base


def bash_write_targets_with_dirs(command, cwd):
    """[(target, base)] in command order: each write target of one part of the command, with the
    directory set by the earlier `cd` parts (base starts as cwd). Pure; see the module docstring."""
    return [(target, base) for part, base in command_dirs(command, cwd)[0] for target in bash_write_targets(part)]


def expand_plus(target, base):
    """target with a leading ~+ (bash: $PWD) replaced by base when known; ~-, ~user and others unchanged."""
    if base and (target == "~+" or target.startswith("~+/")):
        return base + target[2:]
    return target


def resolve_target(target, cwd):
    """The resolved Path of target; the one place a leading ~+ becomes the base. Raises OSError or
    RuntimeError for a target python cannot expand (~-, ~unknownuser, ~+ without a base)."""
    p = pathlib.Path(paths.expand_user(forward(expand_plus(target, cwd)), strict=True))
    if cwd and not p.is_absolute():
        p = pathlib.Path(forward(str(pathlib.Path(cwd) / p)))  # after `cd /c` only the joined path starts /c/
    return p.resolve()


def has_planned_task(key):
    """True when the key's live phase has a planned task; an unreadable journal counts as yes (fall closed)."""
    try:
        return journal.has_planned(journal.replay(key))
    except Exception:
        return True


def is_registered(key, task_id):
    """True when task_id is a task or a closed task of the key's journal; an unreadable journal counts as yes (fall closed)."""
    try:
        state = journal.replay(key)
        return task_id in state["tasks"] or task_id in state["closed"]
    except Exception:
        return True


def approved_with_planned_task(key_dir):
    """True when the key's prd.md is approved and its live phase has a planned task: the plan is live."""
    try:
        text = (key_dir / "prd.md").read_text(encoding="utf-8")
    except (OSError, ValueError):
        return False
    return frontmatter.is_approved(text) and has_planned_task(key_dir.name)


def in_old_layout(p, home):
    """True when p sits in, or one level below, a key dir of the old nflow layout."""
    return any(d.parent == home and paths.KEY.match(d.name) and paths.old_layout(d)
               for d in (p.parent, p.parent.parent))


def block_live_prd(p, home, scripts_dir):
    if p.name == "prd.md" and p.parent.parent == home and paths.KEY.match(p.parent.name) and approved_with_planned_task(p.parent):
        raise Block("live_prd", PRD_MSG.format(p=p, scripts_dir=scripts_dir))


def block_registered_task(p, home, scripts_dir):
    key = p.parent.parent.name
    if (p.parent.name == "tasks" and p.parent.parent.parent == home and paths.KEY.match(key)
            and journal.TASK_ID.fullmatch(p.stem) and p.suffix == ".md" and is_registered(key, p.stem)):
        raise Block("registered_task",
                    f"{p} is a registered task; task files are immutable after registration. "
                    f'To re-plan, run python3 "{scripts_dir}/plans/archive.py" <key> --outcome done|superseded '
                    "--note <text> and register the new tasks.")


def workspace_roots(key, state):
    """[(worktree path resolved, "workspace <name> of <key>")] for every workspace of the key's state, finished or not."""
    return [(pathlib.Path(journal.worktree_of(state, ws)).resolve(), f"workspace {ws['name']} of {key}")
            for ws in journal.workspace_list(state)]


def registered_roots(key):
    """[(root Path, label)] of one key whose journal replays with a planned task and is not finished: one (worktree_path, "workspace <name> of <key>") per workspace and one (repo path resolved, "repo <name> of <key>") per prd repo. [] for a key in the old layout, or whose replay or prd read raises."""
    d = paths.key_dir(key)
    try:
        if paths.old_layout(d):
            return []
        state = journal.replay(key)
        if not journal.has_planned(state) or state["finished"]:
            return []
        roots = workspace_roots(key, state)
        prd_lines = (d / "prd.md").read_text(encoding="utf-8").splitlines()
        roots += [(path.expanduser().resolve(), f"repo {name} of {key}")
                  for name, path in validate_task.read_prd_repos(prd_lines).items()]
    except Exception:
        return []
    return roots


def owner(path, roots):
    """The (root, label) of the deepest root containing path (Path.is_relative_to), or None."""
    inside = [r for r in roots if path.is_relative_to(r[0])]
    return max(inside, key=lambda r: len(r[0].parts), default=None)


def workspace_boundary(targets, cwd, key):
    """Block a write whose target is in a root of the key other than the one holding cwd."""
    if not cwd:
        return
    roots = registered_roots(key)
    here = owner(resolve_target(cwd, ""), roots)
    if here is None:
        return
    for target in targets:
        there = owner(resolve_target(target, cwd), roots)
        if there is not None and there[0] != here[0]:
            raise Block("other_workspace",
                        f"{target} belongs to {there[1]}, but this session works in {here[1]}. "
                        "One session changes one workspace: start a session in that worktree instead.")


def generated_file(tool, target, cwd):
    """Block a write to a generated file."""
    if is_generated(target, cwd):
        where = "Cannot write to generated file via Bash" if tool == "Bash" else "Cannot edit generated file"
        raise Block("generated_file", f"{where}: {target}")


def frozen_name(target):
    """Block a bash write to an archive, journal or seal by name, in any dir: a bash write cannot be tied to NFLOW_HOME reliably."""
    name = last_name(target)
    if paths.ARCHIVE.match(name):
        raise Block("frozen_archive", ARCHIVE_MSG.format(p=target))
    if name == "journal.jsonl":
        raise Block("journal_protected", JOURNAL_MSG.format(scripts_dir=SCRIPTS_DIR))
    if name == seal.SEAL:
        raise Block("seal_protected", SEAL_MSG.format(p=target))


def named_file(tool, target):
    """The rules that go by name alone, for a target python cannot resolve (~-, ~unknownuser, ~+ without a cwd)."""
    if last_name(target) in PROTECTED_ANY_NAME:
        generated_file(tool, target, "")
    if tool == "Bash":
        frozen_name(target)


def frozen_file(tool, target, cwd):
    """Block a write to a frozen nflow file: archive, journal, seal, live prd, registered task."""
    scripts_dir = SCRIPTS_DIR
    home = paths.home()
    p = resolve_target(target, cwd)
    if in_old_layout(p, home):
        return
    if tool == "Bash":
        frozen_name(target)
        block_registered_task(p, home, scripts_dir)
        block_live_prd(p, home, scripts_dir)
        return
    in_key_dir = p.parent.parent == home
    if in_key_dir and paths.ARCHIVE.match(p.name):
        raise Block("frozen_archive", ARCHIVE_MSG.format(p=p))
    if in_key_dir and p.name == "journal.jsonl":
        raise Block("journal_protected", JOURNAL_MSG.format(scripts_dir=scripts_dir))
    if in_key_dir and p.name == seal.SEAL:
        raise Block("seal_protected", SEAL_MSG.format(p=p))
    block_live_prd(p, home, scripts_dir)
    block_registered_task(p, home, scripts_dir)


def session_name(target):
    """True when the last two parts of target read sessions/<name>.json."""
    tail = forward(target).rsplit("/", 2)[-2:]
    return len(tail) == 2 and tail[0] == "sessions" and tail[1].endswith(".json")


def session_record(pairs, cwd):
    """Block a write to <NFLOW_HOME>/<key>/sessions/<name>.json, matched by resolved path.
    pairs are (target, base) from handle; a target is resolved against its base (when known) and
    against cwd. After a cd the guard cannot follow (base None) a sessions/<name>.json name alone is enough."""
    home = paths.home().resolve()
    for target, base in pairs:
        for where in ([] if base is None else [base]) + [cwd]:
            try:
                p = resolve_target(target, where)
            except (OSError, RuntimeError):  # ~-, ~unknownuser/...: python cannot expand it, so go by name
                if session_name(target) or last_name(target) == "leader.json":
                    raise Block("journal_protected", SESSION_MSG.format(p=target))
                continue
            if (p.name.endswith(".json") and p.parent.name == "sessions" and p.parent.parent.parent == home
                    and paths.KEY.match(p.parent.parent.name)):
                raise Block("journal_protected", SESSION_MSG.format(p=p))
        if base is None and session_name(target):
            raise Block("journal_protected", SESSION_MSG.format(p=target))


def trace_name(target):
    """True when the last part of target is a trace file name."""
    return last_name(target) in TRACE_NAMES


def trace_record(pairs, cwd):
    """Block a write to <NFLOW_HOME>/<key>/trace.jsonl or trace.1.jsonl, matched by resolved path.
    pairs are (target, base) from handle; a target is resolved against its base (when known) and
    against cwd. After a cd the guard cannot follow (base None) a trace file name alone is enough."""
    home = paths.home().resolve()
    for target, base in pairs:
        for where in ([] if base is None else [base]) + [cwd]:
            try:
                p = resolve_target(target, where)
            except (OSError, RuntimeError):  # ~-, ~unknownuser/...: python cannot expand it, so go by name
                if trace_name(target):
                    raise Block("journal_protected", TRACE_MSG.format(p=target))
                continue
            if (p.name in TRACE_NAMES and p.parent.parent == home and paths.KEY.match(p.parent.name)
                    and p.parent.name not in paths.RESERVED):
                raise Block("journal_protected", TRACE_MSG.format(p=p))
        if base is None and trace_name(target):
            raise Block("journal_protected", TRACE_MSG.format(p=target))


def worktree_ask(command):
    """The PreToolUse 'ask' output for a worktree.py call that would create worktrees, else None."""
    m = WORKTREE_CALL.search(searchable(command))
    if not m or {"--dry-run", "--decline"} & set(m.group(1).split()):
        return None
    args = m.group(1).split()
    try:
        plan = [f"  {r['workspace']} ({r['branch']}): {r['action']} {r['worktree']}"
                + (f" — {r['reason']}" if r.get("reason") else "")
                for r in worktree.run(args[0], dry_run=True)]
        reason = "worktree.py will set up these worktrees:\n" + "\n".join(plan)
    except Exception as e:
        reason = f"worktree.py creates git worktrees; its dry run failed: {e}"
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "ask",
                                   "permissionDecisionReason": reason}}


def session_key(data):
    """The key of the session's record (the nflow mode), else None; an unreadable record counts as None."""
    try:
        return keys.resolve(data.get("session_id"))
    except Exception:
        return None


def resolvable(target, cwd):
    try:
        resolve_target(target, cwd)
    except (OSError, RuntimeError):
        return False
    return True


def check_rules(tool, targets, cwd, session, key):
    """Run the three rules on the write targets. An unexpected failure while checking a path under
    paths.home() is logged and denied (nflow's own files fail closed); any other one is re-raised.
    A target python cannot expand (~-, ~unknownuser/..., ~+ without a base) gets the rules that go by name only."""
    resolved = [t for t in targets if resolvable(t, cwd)]
    try:
        for target in targets:
            if target in resolved:
                generated_file(tool, target, cwd)
                frozen_file(tool, target, cwd)
            else:
                named_file(tool, target)
        workspace_boundary(resolved, cwd, key)
    except Block:
        raise
    except Exception as e:
        bug = f"{type(e).__name__}: {e}"
        for target in resolved:
            if resolve_target(target, cwd).is_relative_to(paths.home()):
                entry.log_error("hook", "internal", bug, session=session)
                raise Block("internal", f"guard failed while checking {target}: {bug}")
        raise


def led_keys(data):
    """The keys whose leader record names the session; an unreadable record counts as none."""
    try:
        return roles.led(data.get("session_id"))
    except Exception:
        return []


def drop_expansions(text):
    """text (without quotes) without its escapes and its closed ${...}: a ${ that is left has no } yet."""
    kept, braces = [], []  # braces: where each brace of kept is
    for c in re.sub(r"\\.", "", text, flags=re.S):
        if c == "}" and braces and braces[-1] and "".join(kept[braces[-1] - 1:braces[-1] + 1]) == "${":
            del kept[braces.pop() - 1:]
            continue
        if c in "{}":
            braces.append(len(kept))
        kept.append(c)
    return "".join(kept)


def split_parts(command):
    """[(bare, live, plain)] for each part of a Bash command, or None when its quotes cannot be read safely.

    Parts split on &&, ||, ;, newline, | and a lone & (not part of &&, >& or &>), never inside quotes.
    bare has each quoted text replaced by Q (words outside quotes only); live also keeps double-quoted
    text, which bash still expands; plain has every text as the program gets it, with no quotes or escapes
    and with _ for quoted white space, so an option reads the same in any form. A double-quoted leader script path right after the interpreter is
    the word /scripts/<script> in all three (a path with \\ on Windows only). None for a backslash before a
    quote, $', a quote never closed, or a here-document (its text is not commands).
    As in bash, a backslash-newline outside single quotes is removed, any other backslash there keeps the
    next character literal, and a # that starts a word opens a comment up to the newline. None for a # right
    after ( ) < >, which may not be a comment, and for a quote, a comment or the end of a part inside a ${...}:
    bash reads quotes there by other rules."""
    if UNREADABLE_QUOTES.search(continued(command)):
        return None
    parts, bare, live, plain = [], [], [], []
    quote = None
    in_word = False  # a # inside a word is an ordinary character
    checked, tail = 0, ""  # how much of live in_expansion has read, and the $ it ended with

    def in_expansion():
        """True inside a ${...}. Reads only what is new in live, so a long command stays fast."""
        nonlocal checked, tail
        text = drop_expansions(tail + "".join(live[checked:]))
        checked, tail = len(live), text[len(text.rstrip("$")):]
        return "${" in text

    def flush():
        nonlocal checked, tail
        checked, tail = 0, ""
        if "".join(bare).strip():
            parts.append(("".join(bare), "".join(live), "".join(plain)))
        for texts in (bare, live, plain):
            texts.clear()

    i = 0
    while i < len(command):
        c = command[i]
        # Handled here, not replaced up front: QUOTED_LEADER_SCRIPT must see the text bash reads, since bash
        # removes a backslash-newline inside double quotes and the next line can then start the word with -.
        if c == "\\" and quote != "'":
            pair = command[i:i + 2]
            if pair == "\\\n":
                i += 2
                continue
            if not quote or pair == "\\\\":
                if not quote:
                    bare.append(pair)
                live.append(pair)
                plain.append("_" if pair[1:].isspace() else pair[1:])
                in_word = True
                i += 2
                continue
        comment = c == "#" and not quote and not in_word
        ends_part = c in ";\n|&" and not quote
        if (comment or ends_part or (c in "'\"" and quote != "'")) and in_expansion():
            return None
        if comment:
            if command[:i].endswith(("(", ")", "<", ">")):
                return None
            end = command.find("\n", i)
            i = len(command) if end < 0 else end
            continue
        if not quote:
            in_word = c not in " \t\n;|&()<>"
        if quote:
            if c == quote:
                quote = None
                bare.append("Q")
                if c == "'":
                    live.append("Q")
            else:
                plain.append("_" if c.isspace() else c)
                if quote == '"':
                    live.append(c)
        elif c in "'\"":
            # Only here is it known that this quote opens a string rather than closes one.
            m = QUOTED_LEADER_SCRIPT.match(command, i)
            if m and (_WINDOWS or "\\" not in m[1]) and re.fullmatch(r"\s*" + PYTHON + r"\s+", "".join(bare)):
                word = "/scripts/" + slashed(m[2])
                for text in (bare, live, plain):
                    text.append(word)
                i = m.end()
                continue
            quote = c
        elif c in ";\n|":
            flush()
        elif c == "&" and command[i + 1:i + 2] == "&":
            flush()
            i += 1
        elif c == "&" and ">" not in (command[i - 1:i], command[i + 1:i + 2]):
            flush()
        else:
            for texts in (bare, live, plain):
                texts.append(c)
        i += 1
    if in_expansion():
        return None
    flush()
    if quote or any(HERE_DOCUMENT.search(part) for part, *_ in parts):
        return None
    return parts


def long_option(word, options):
    """True for a word that names one of the long options, also shortened: --outp=x for --output."""
    name = word.split("=")[0]
    return len(name) > 2 and any(option.startswith(name) for option in options)


def output_option(word):
    """True for a word that names an output file option: -o, -ofile, a flag bundle with o, --output, --output=,
    or a shortened --output (--outp)."""
    if word.startswith("--"):
        return long_option(word, ("--output",))
    return word.startswith("-o") or (re.fullmatch(r"-[A-Za-z]+", word) is not None and "o" in word)


def read_only_part(bare, live, plain):
    """True when one command part (see split_parts) cannot change a file or run another command."""
    if any(mark in live for mark in ("$(", "`", "<(", ">(")):
        return False
    words = bare.split()
    if any(output_option(w) for w in words) or ">" in HARMLESS_REDIRECT.sub(" ", bare):
        return False
    # A quoted or escaped option counts only for sort and git: grep "-o" and echo "--output" write nothing.
    if words[0] == "sort" and any(output_option(w) or long_option(w, PROGRAM_OPTIONS) for w in plain.split()):
        return False
    if words[0] == "git" and any(long_option(w, ("--output", *PROGRAM_OPTIONS)) for w in plain.split()):
        return False
    if NAME_VALUES.fullmatch(bare.strip()) or words[0] in READ_ONLY_COMMANDS:
        return True
    if words[0] == "git":
        sub = words[3:4] if words[1:2] == ["-C"] else words[1:2]
        return bool(sub) and sub[0] in READ_ONLY_GIT
    if words[0] == "gh":
        return tuple(words[1:3]) in READ_ONLY_GH
    if re.fullmatch(PYTHON, words[0]):
        return len(words) > 1 and any(forward(words[1]).endswith("/scripts/" + s) for s in LEADER_SCRIPTS)
    return False


def read_only_command(command):
    """True when every part of a Bash command is read-only."""
    parts = split_parts(command)
    return parts is not None and all(read_only_part(*part) for part in parts)


def mentioned(command, texts):
    """True when the command holds one of the path texts, ending at /, white space, a quote or the end.
    On Windows in any path form and letter case."""
    flags = 0
    if _WINDOWS:
        command = searchable(command)
        texts = [searchable(text) for text in texts]
        texts += [f"/{text[0]}{text[2:]}" for text in texts if re.match(r"[A-Za-z]:/", text)]
        flags = re.I
    return any(re.search(re.escape(text) + r"""(?=[/\s'"]|$)""", command, flags) for text in texts)


def worktrees_texts():
    """The <NFLOW_HOME>/worktrees path as written, resolved, and in its ~/ form."""
    root = paths.home() / "worktrees"
    texts = {str(root), str(root.resolve())}
    try:
        texts.add("~/" + str(root.relative_to(pathlib.Path.home().resolve())))
    except ValueError:
        pass
    return texts


def touched_workspace(command, dirs, roots, recorded):
    """The label of the first root a Bash command touches, by one of its directories or by a path in its text."""
    for d in dirs:
        try:
            there = owner(resolve_target(d, ""), roots)
        except (OSError, RuntimeError):
            continue
        if there:
            return there[1]
    for (path, label), text in zip(roots, recorded):
        if mentioned(command, (text, str(path))):
            return label
    return None


def block_workspace(target, key, label, scripts_dir):
    ws = label.split()[1]  # label reads "workspace <name> of <key>"
    raise Block("leader_routes", WORKTREE_MSG.format(target=target, label=label, key=key, ws=ws,
                                                     scripts_dir=scripts_dir))


def leader_worktree(tool, tool_input, cwd, led, scripts_dir):
    """Rule L1: the leader does not change a worktree of a key it leads. Falls open for a key whose journal cannot be replayed."""
    states = {}
    for key in led:
        try:
            states[key] = journal.replay(key)
        except Exception:
            pass
    if not states:
        return
    if tool != "Bash":
        target = tool_input.get("file_path") or ""
        try:
            p = resolve_target(target, cwd) if target else None
        except (OSError, RuntimeError):
            return
        for key, state in states.items():
            there = p and owner(p, workspace_roots(key, state))
            if there:
                block_workspace(target, key, there[1], scripts_dir)
        return
    command = tool_input.get("command") or ""
    parts, end = command_dirs(command, cwd)
    bases = [base for _, base in parts] + [end]
    for key, state in states.items():
        label = touched_workspace(command, [b for b in bases if b], workspace_roots(key, state),
                                  [journal.worktree_of(state, ws) for ws in journal.workspace_list(state)])
        if label and not read_only_command(command):
            block_workspace(command[:80], key, label, scripts_dir)
    if (None in bases or mentioned(command, worktrees_texts())) and not read_only_command(command):
        raise Block("leader_routes", UNKNOWN_WORKTREE_MSG.format(
            target=command[:80], key=", ".join(states), ws="<WS>", scripts_dir=scripts_dir))


def leader_plan_file(pairs, cwd, led, scripts_dir):
    """Rule L2: the leader does not write the prd, a task file or the journal of a key it leads."""
    for target, base in pairs:
        for where in ([] if base is None else [base]) + [cwd]:
            try:
                p = resolve_target(target, where)
            except (OSError, RuntimeError):
                continue
            for key in led:
                key_dir = paths.key_dir(key)
                if ((p.parent == key_dir and p.name in PLAN_FILES)
                        or (p.parent.name == "tasks" and p.parent.parent == key_dir and p.suffix == ".md")):
                    raise Block("leader_routes", PLAN_MSG.format(target=target, key=key, ws="<WS>",
                                                                 scripts_dir=scripts_dir))


def leader_plan_script(command, led, scripts_dir):
    """Rule L3: the leader does not run a plan script; the state scripts would also replace its record with a worker record."""
    m = PLAN_SCRIPT_CALL.search(searchable(command))
    if m:
        script = next(name for name in PLAN_SCRIPTS if m.group(0).endswith(name))
        raise Block("leader_routes", PLAN_MSG.format(target=script, key=", ".join(led), ws="<WS>",
                                                     scripts_dir=scripts_dir))


def leader_rules(tool, tool_input, pairs, cwd, led):
    """Run L3, L2 and L1 for a session that leads the keys `led`."""
    scripts_dir = SCRIPTS_DIR
    if tool == "Bash":
        leader_plan_script(tool_input.get("command") or "", led, scripts_dir)
    leader_plan_file(pairs, cwd, led, scripts_dir)
    leader_worktree(tool, tool_input, cwd, led, scripts_dir)


def names_record(text, cwd):
    """True when a PowerShell command (slashed text) is in the nflow home and names a session record
    or a trace there. <NFLOW_HOME>/worktrees holds project files and is not the home."""
    home = paths.home()
    named = re.search(r"(?<![\w.-])(?:\.nflow|NFLOW_HOME|" + re.escape(slashed(str(home)))
                      + r")(?![\w.-])(?!/worktrees(?![\w.-]))", text, re.I)
    folder = None
    if is_absolute(cwd):  # a relative or empty cwd would resolve against the hook's own directory
        try:
            folder = resolve_target(cwd, "")
        except (OSError, RuntimeError, ValueError):
            pass
    inside = folder is not None and folder.is_relative_to(home) and not folder.is_relative_to(home / "worktrees")
    if not (named or inside):
        return False
    if RECORD_NAME.search(text):
        return True
    in_sessions = SESSIONS_FOLDER.search(text) or (folder is not None and folder.name.lower() == "sessions")
    return bool(JSON_NAME.search(text) and in_sessions)


def powershell(data, command, cwd):
    """A PowerShell call: refused in a session with a record, else the four always-on rules by name."""
    if session_key(data) is not None or led_keys(data):
        raise Block("use_bash", USE_BASH_MSG)
    # PowerShell quotes the interpreter too: & "C:\...\python.exe" "<script>"
    text = INTERPRETER_QUOTE.sub(r"\1", slashed(command))
    if LEADER_STATE.search(text):
        raise Block("user_only", USER_ONLY_MSG)
    if POWERSHELL_WRITER.search(QUOTED_PATH.sub(r"\1\2\1", text)) and names_record(text, cwd):
        raise Block("journal_protected", POWERSHELL_RECORD_MSG)
    return worktree_ask(text)


def handle(data):
    """Run the rules; an unexpected failure in a session with a worker or leader record is a deny, otherwise it is re-raised."""
    try:
        return _handle(data)
    except Block:
        raise
    except Exception as e:
        if session_key(data) is None and not led_keys(data):
            raise
        bug = f"{type(e).__name__}: {e}"
        entry.log_error("hook", "internal", bug, session=data.get("session_id"))
        raise Block("internal", f"nflow guard.py: {bug}")


def _handle(data):
    tool = data.get("tool_name")
    tool_input = data.get("tool_input") or {}
    cwd = forward(data.get("cwd") or "")
    if tool == "PowerShell":
        return powershell(data, tool_input.get("command") or "", cwd)
    if tool in ("Edit", "Write"):
        file_path = forward(tool_input.get("file_path") or "")
        pairs = [(file_path, cwd)] if file_path else []
    elif tool == "Bash":
        command = tool_input.get("command") or ""
        if LEADER_STATE.search(searchable(command)):
            raise Block("user_only", USER_ONLY_MSG)
        pairs = [(t, cwd) for t in bash_write_targets(command)] + bash_write_targets_with_dirs(command, cwd)
    else:
        return None
    session_record(pairs, cwd)
    trace_record(pairs, cwd)
    led = led_keys(data)
    if led:
        leader_rules(tool, tool_input, pairs, cwd, led)
    # A target after a followed cd also counts joined to that directory; dict.fromkeys drops repeats.
    targets = list(dict.fromkeys(
        [t for t, _ in pairs]
        + [forward(expand_plus(t, base) if t.startswith("~") else os.path.join(base, t)) for t, base in pairs
           if base is not None and base != cwd and not is_absolute(t)]))
    key = session_key(data)
    if targets and key is not None:
        check_rules(tool, targets, cwd, data.get("session_id"), key)
    return worktree_ask(command) if tool == "Bash" else None


if __name__ == "__main__":
    entry.hook(handle, block="deny")
