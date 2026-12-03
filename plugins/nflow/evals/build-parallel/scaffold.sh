#!/usr/bin/env bash
set -euo pipefail
. "$(dirname "$0")/../lib/fixture.sh"

setup_repo
write_parallel_prd
checkout_workspace_branch
