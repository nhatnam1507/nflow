"""Thin git helpers shared by the hooks and the validator."""
import subprocess
from pathlib import Path


def git(cwd, *args):
    out = subprocess.run(["git", "-C", cwd, *args], capture_output=True, text=True, encoding="utf-8", timeout=10)
    return out.stdout.strip() if out.returncode == 0 else None


def run(cwd, *args, input=None):
    """The CompletedProcess of `git -C cwd args`; a non-zero exit does not raise and output is not stripped."""
    return subprocess.run(["git", "-C", str(cwd), *args], input=input, capture_output=True, text=True,
                          encoding="utf-8")


def toplevel(cwd):
    """The resolved root of the checkout that contains cwd, or None when cwd is empty or outside git."""
    if not cwd:
        return None
    out = git(cwd, "rev-parse", "--show-toplevel")
    return Path(out).resolve() if out else None


def dirty(cwd):
    """True when cwd's checkout has uncommitted or untracked files; False when clean or git fails."""
    if not cwd or not Path(cwd).is_dir():
        return False
    out = git(cwd, "status", "--porcelain")
    return bool(out)


def common_dir(cwd):
    """The resolved git dir shared by a checkout and all its worktrees, or None outside git."""
    out = git(cwd, "rev-parse", "--git-common-dir")
    if out is None:
        return None
    p = Path(out)
    return (p if p.is_absolute() else Path(cwd) / p).resolve()


def resolve_commit(cwd, value):
    """The full sha `value` (sha, short sha, branch) names in cwd's repo, or None."""
    if not value or value.startswith("-"):
        return None
    return git(cwd, "rev-parse", "--verify", f"{value}^{{commit}}")


def branch_exists(repo, branch):
    """True when `branch` is a local branch of repo."""
    return run(repo, "show-ref", "--verify", "--quiet", f"refs/heads/{branch}").returncode == 0


def default_branch(cwd):
    """The branch origin/HEAD points at, or 'main' when it is not set."""
    out = git(cwd, "symbolic-ref", "--short", "refs/remotes/origin/HEAD")
    return out.removeprefix("origin/") if out else "main"


def commit_files(cwd, sha):
    """Sorted repo-relative paths the commit touches; [] on failure."""
    out = git(cwd, "show", "--name-only", "--pretty=format:", "--no-renames", sha)
    return sorted(line for line in (out or "").splitlines() if line)


def rev_list(cwd, base_ref, branch):
    """Full shas of the non-merge commits in base_ref..branch, or None when git fails."""
    out = git(cwd, "rev-list", "--no-merges", f"{base_ref}..{branch}")
    return None if out is None else out.splitlines()
