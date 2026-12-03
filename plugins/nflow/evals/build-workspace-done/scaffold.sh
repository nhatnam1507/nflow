#!/usr/bin/env bash
set -euo pipefail
. "$(dirname "$0")/../lib/fixture.sh"

setup_repo
write_two_repo_prd
checkout_workspace_branch
{
  _status_line 2026-10-21T14:10:00+09:00 T1 in_progress build claim.py
  _status_line 2026-10-21T14:20:00+09:00 T1 done build set_status.py
  _status_line 2026-10-21T14:30:00+09:00 P1.verify.calc done review set_status.py
} >> .nflow/CALC-1/journal.jsonl
