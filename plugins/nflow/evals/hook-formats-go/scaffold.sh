#!/usr/bin/env bash
set -euo pipefail
. "$(dirname "$0")/../lib/fixture.sh"

setup_repo
write_prd
write_finished_state
checkout_workspace_branch
