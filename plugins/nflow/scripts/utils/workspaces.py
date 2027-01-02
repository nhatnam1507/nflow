"""The PRD's '## Workspaces' section, a task's workspace, and the workspace base chain."""
import re

from utils import frontmatter, git, paths

WS_ID = re.compile(r"W\d+")
REPO_LINE = re.compile(r"^- Repo: ([A-Za-z0-9._-]+) ((?:/|[A-Za-z]:[\\/])\S(?:.*\S)?)\s*$")
WS_LINE = re.compile(r"^- (W\d+): repo=(\S+) branch=(\S+) base=(\S+)\s*$")
TASK_WORKSPACE =re.compile(r"^- Workspace: (W\d+)\s*$", re.M)
BRANCH_LINE = re.compile(r"^- Branch: (\S+)\s*$")
BRANCH_TYPES = ("feat", "fix", "refactor", "perf", "chore", "docs", "test", "build", "ci", "style", "revert")


def branch_error(key, branch):
    """None, or why `branch` is not '<type>/<key>[-<desc>]' with a Conventional Commits type."""
    if re.fullmatch(rf"(?:{'|'.join(BRANCH_TYPES)})/{re.escape(key)}(?:-\S+)?", branch):
        return None
    return f"branch '{branch}' must be '<type>/{key}-<desc>' with type one of {', '.join(BRANCH_TYPES)}"


def read_branch(prd_lines):
    """The '- Branch:' value of the PRD header, or None."""
    for line in prd_lines[:frontmatter.header_end(prd_lines)]:
        m = BRANCH_LINE.match(line)
        if m:
            return m.group(1)
    return None


def section_lines(prd_lines):
    """Lines of '## Workspaces' up to the next '## ' line, ignoring headings inside code fences."""
    lines, in_section, in_fence = [], False, False
    for line in prd_lines:
        if line.startswith(("```", "~~~")):
            in_fence = not in_fence
        if not in_fence and line.startswith("## "):
            in_section = line[3:].strip() == "Workspaces"
            continue
        if in_section:
            lines.append(line)
    return lines


def base_workspace(ws):
    """The workspace id this workspace is based on, or None when its base is a literal branch."""
    return ws["base"] if re.fullmatch(WS_ID, ws["base"]) else None


def base_chain(workspaces, name):
    """Ancestor workspace names, nearest first; stops at a literal base, unknown id, or revisited id."""
    chain, seen = [], {name}
    ws = workspaces.get(name)
    while ws:
        parent = base_workspace(ws)
        if parent is None or parent not in workspaces or parent in seen:
            break
        chain.append(parent)
        seen.add(parent)
        ws = workspaces[parent]
    return chain


def read(prd_lines, repos=None):
    """({name: workspace}, errors) from the PRD's '## Workspaces' section."""
    workspaces, errs, branches = {}, [], {}
    for line in section_lines(prd_lines):
        if not line.strip():
            continue
        m = WS_LINE.match(line)
        if not m:
            errs.append(
                f"malformed workspace line '{line}' "
                "(use '- W<n>: repo=<name> branch=<branch> base=<branch|W<m>>')"
            )
            continue
        name, repo, branch, base = m.groups()
        if name in workspaces:
            errs.append(f"duplicate workspace {name}")
            continue
        workspaces[name] = {"name": name, "repo": repo, "branch": branch, "base": base}
        if repos is not None and repo not in repos:
            errs.append(f"workspace {name}: unknown repo '{repo}'")
        if (repo, branch) in branches:
            errs.append(f"workspace {name}: branch '{branch}' already used by {branches[(repo, branch)]} in repo '{repo}'")
        else:
            branches[(repo, branch)] = name

    for name, ws in workspaces.items():
        parent = base_workspace(ws)
        if parent is None:
            continue
        if parent not in workspaces:
            errs.append(f"workspace {name}: base {parent} is not declared")
        elif workspaces[parent]["repo"] != ws["repo"]:
            errs.append(f"workspace {name}: base {parent} is in repo '{workspaces[parent]['repo']}', not '{ws['repo']}'")

    reported = set()
    for name in workspaces:
        path = [name]
        while True:
            parent = base_workspace(workspaces[path[-1]])
            if parent not in workspaces:
                break
            if parent in path:
                cycle = path[path.index(parent):]
                if not reported.intersection(cycle):
                    errs.append(f"workspace base cycle through {cycle[0]}")
                    reported.update(cycle)
                break
            path.append(parent)
    return workspaces, errs


def implicit(branch, repo):
    """The default workspace of a repo the PRD declares no workspaces for; `branch` is the PRD's '- Branch:'."""
    return {"name": repo, "repo": repo, "branch": branch, "base": "main"}


def place(ws):
    """What identifies a workspace across phases: its repo and branch, worded as the messages show it."""
    return f"repo {ws['repo']}, branch {ws['branch']}"


def resolve(branch, workspaces, repo, declared):
    """(workspace, error) for a task in `repo` that names workspace `declared` (or None)."""
    if declared is not None:
        ws = workspaces.get(declared)
        if ws is None:
            return None, f"workspace {declared} is not declared in the prd"
        if ws["repo"] != repo:
            return None, f"workspace {declared} is in repo '{ws['repo']}', but the task's repo is '{repo}'"
        return ws, None
    if any(ws["repo"] == repo for ws in workspaces.values()):
        return None, f"repo '{repo}' declares workspaces in the prd; the task must name one with '- Workspace: W<n>'"
    if branch is None:
        return None, f"repo '{repo}' declares no workspaces, so the prd header needs '- Branch: <type>/<key>-<desc>'"
    return implicit(branch, repo), None


def prd_workspaces(prd_lines):
    """{name: workspace} the PRD has: the declared ones, and the implicit one of each repo without any."""
    declared = read(prd_lines)[0]
    repos = parse_repos(prd_lines[:frontmatter.header_end(prd_lines)])[0]
    branch = read_branch(prd_lines)
    return {**declared, **{repo: ws for repo in repos if (ws := resolve(branch, declared, repo, None)[0])}}


def parse_repos(lines):
    """({name: path_str}, errors) from the '- Repo:' lines among `lines` (the caller passes only the header lines)."""
    repos, errs = {}, []
    for line in lines:
        if not line.startswith("- Repo:"):
            continue
        m = REPO_LINE.match(line)
        if not m:
            errs.append(f"malformed '- Repo:' line '{line}' (use '- Repo: <name> <absolute path>')")
        elif m.group(1) in repos:
            errs.append(f"duplicate repo name '{m.group(1)}'")
        else:
            repos[m.group(1)] = m.group(2)
    return repos, errs


def prd_repos(key):
    """{name: path} from the '- Repo:' header lines of the key's prd.md; {} without a readable prd."""
    try:
        lines = (paths.key_dir(key) / "prd.md").read_text(encoding="utf-8").splitlines()
    except (OSError, ValueError):
        return {}
    return parse_repos(lines[:frontmatter.header_end(lines)])[0]


def checkout_repo(key, cwd):
    """The prd repo whose checkout (main or any worktree) holds cwd, else None. Branch names repeat
    across repos, so branch + repo is what identifies a workspace."""
    here = git.common_dir(cwd)
    if here is None:
        return None
    return next((name for name, path in prd_repos(key).items() if git.common_dir(path) == here), None)


def worktree_path(repo, branch):
    """<NFLOW_HOME>/worktrees/<repo>/<branch with '/' replaced by '-'>, as a Path."""
    return paths.home() / "worktrees" / repo / branch.replace('/', '-')


def task_workspace_name(text):
    """The id from the task header line '- Workspace: W<n>', else None."""
    m = TASK_WORKSPACE.search(text)
    return m.group(1) if m else None
