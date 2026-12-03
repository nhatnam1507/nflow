#!/usr/bin/env bash
# Two parallel workspaces with their worktrees, no leader record.
set -euo pipefail
. "$(dirname "$0")/../lib/fixture.sh"

setup_repo
write_stacked_prd main  # W2 is parallel to W1
add_workspace_worktrees
