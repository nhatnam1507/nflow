#!/usr/bin/env bash
# Two parallel workspaces pushed to a local remote; W2's worktree holds an uncommitted file.
set -euo pipefail
. "$(dirname "$0")/../lib/fixture.sh"

setup_repo
write_stacked_prd main  # W2 is parallel to W1
git init -q --bare .cache/remote.git
git remote add origin "$PWD/.cache/remote.git"
git push -q origin HEAD:refs/heads/main
add_workspace_worktrees
printf 'dirty\n' > .nflow/worktrees/calc/feat-CALC-1-tests/dirty.txt
