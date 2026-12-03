#!/usr/bin/env bash
# Two parallel workspaces with their worktrees, a leader record held by another live session.
set -euo pipefail
. "$(dirname "$0")/../lib/fixture.sh"

setup_repo
write_stacked_prd main  # W2 is parallel to W1
add_workspace_worktrees
mkdir -p .nflow/CALC-1/sessions
# pid 1 always exists; a null pid_started makes the liveness check a pid check only.
cat > .nflow/CALC-1/sessions/leader.json <<'EOF'
{"v": 2, "role": "leader", "skill": "leader", "workspace": null, "name": null, "id": null, "session": "sess-9c2d", "pid": 1, "pid_started": null, "cwd": "/home/dev/elsewhere", "started": "2026-11-18T10:00:00+09:00", "stopped": false, "woken_for": null}
EOF
