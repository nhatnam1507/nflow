#!/usr/bin/env bash
set -euo pipefail
. "$(dirname "$0")/../lib/fixture.sh"

setup_repo
write_draft_prd_doc
