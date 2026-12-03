#!/usr/bin/env bash
# Two repos share the implicit branch feat/CALC-1-calc. T1 (calc) is done, so T2 (other) is ready,
# but the session sits in calc's checkout: the build must stop before claiming T2 for repo other.
set -euo pipefail
. "$(dirname "$0")/../lib/fixture.sh"

setup_repo
write_two_repo_prd
checkout_workspace_branch
cat >> .nflow/CALC-1/journal.jsonl <<'EOF'
{"ts": "2026-10-21T14:10:00+09:00", "event": "status", "task": "T1", "status": "in_progress", "stage": "build", "phase": 1, "by": {"session": null, "pid": null, "cwd": "/work", "via": "claim.py"}}
{"ts": "2026-10-21T14:20:00+09:00", "event": "status", "task": "T1", "status": "done", "stage": "build", "phase": 1, "by": {"session": null, "pid": null, "cwd": "/work", "via": "set_status.py"}}
EOF
