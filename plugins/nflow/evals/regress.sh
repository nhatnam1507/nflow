#!/usr/bin/env bash
# Regression check: runs the eval suite on a baseline nflow and on this one, then compares.
# Usage: regress.sh [baseline ref, default origin/main = the released version] [extra run.sh args, e.g. -j 4]
set -euo pipefail

evals=$(cd "$(dirname "$0")" && pwd)
repo=$(git -C "$evals" rev-parse --show-toplevel)
ref=${1:-origin/main}
[[ $# -gt 0 ]] && shift
base="$repo/.eval-baseline"

# The baseline plugin at $ref with today's eval cases, kept in the repo (git-ignored).
rm -rf "$base"; mkdir -p "$base"
git -C "$repo" archive "$ref" plugins/nflow | tar -x -C "$base" --strip-components 2
rm -rf "$base/evals"
rsync -a --exclude results --exclude __pycache__ "$evals" "$base/"

# Drop skills the new version no longer has, and plugin dependencies:
# a missing dependency disables the whole plugin in the eval sandbox.
for skill in "$base"/skills/*/; do
  [[ -d "$repo/plugins/nflow/skills/$(basename "$skill")" ]] || rm -rf "$skill"
done
jq 'del(.dependencies)' "$base/.claude-plugin/plugin.json" > "$base/plugin.json.tmp"
mv "$base/plugin.json.tmp" "$base/.claude-plugin/plugin.json"

latest() { ls -t "$1"/results/*/aggregate-result.json | head -1; }

# Three runs per case (the claude plugin eval default; one run is noisy), so a suite costs about 15 USD.
export NFLOW_EVAL_MAX_COST_USD=30
# The baseline may score below 1.0 on cases this branch adds, so only the new run must clear the threshold.
NFLOW_EVAL_LABEL=baseline "$evals/run.sh" "$base" --runs 3 --threshold 0 "$@"
rc=0
NFLOW_EVAL_LABEL=new "$evals/run.sh" "$repo/plugins/nflow" --runs 3 "$@" || rc=$?
python3 "$evals/compare.py" "$(latest "$base/evals")" "$(latest "$evals")" || rc=1
exit $rc
