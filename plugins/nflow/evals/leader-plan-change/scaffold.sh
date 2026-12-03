#!/usr/bin/env bash
# A finished key, no leader record. The prompt's request changes an acceptance criterion of the prd.
set -euo pipefail
. "$(dirname "$0")/../lib/fixture.sh"

setup_repo
write_prd
write_finished_state
checkout_workspace_branch
