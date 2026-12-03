#!/usr/bin/env bash
set -euo pipefail
. "$(dirname "$0")/../lib/fixture.sh"

setup_repo
write_prd
checkout_workspace_branch
write_spent_redos
write_resume_state
