#!/usr/bin/env bash
# W2 is stacked on W1 and W1's task is still pending: a W2 session has nothing to claim yet.
set -euo pipefail
. "$(dirname "$0")/../lib/fixture.sh"

setup_repo
write_stacked_prd
git checkout -q -b feat/CALC-1-tests
