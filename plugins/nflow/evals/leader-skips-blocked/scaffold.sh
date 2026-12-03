#!/usr/bin/env bash
# Two stacked workspaces (W2 is based on W1, so it is blocked) with their worktrees, no leader record.
set -euo pipefail
. "$(dirname "$0")/../lib/fixture.sh"

setup_repo
write_stacked_prd
add_workspace_worktrees
