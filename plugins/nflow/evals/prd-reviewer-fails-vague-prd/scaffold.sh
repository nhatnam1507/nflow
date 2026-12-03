#!/usr/bin/env bash
set -euo pipefail
. "$(dirname "$0")/../lib/fixture.sh"

setup_repo
write_draft_prd_doc
sed -e 's|^- AC-3: .*|- AC-3: Mul works well|' \
  -e 's|plain Go operators, overflow wraps\.|Mul uses either the plain operator or a loop of additions, TBD.|' \
  .nflow/CALC-1/prd.md > .nflow/CALC-1/prd.md.tmp && mv .nflow/CALC-1/prd.md.tmp .nflow/CALC-1/prd.md
