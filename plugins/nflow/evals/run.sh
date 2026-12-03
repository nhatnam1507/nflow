#!/usr/bin/env bash
# Runs the nflow eval suite in Docker. Usage: run.sh <plugin dir> [extra claude plugin eval args]
set -euo pipefail

if [[ -z "${CLAUDE_CODE_OAUTH_TOKEN:-}" && -z "${ANTHROPIC_API_KEY:-}" ]]; then
  echo "error: set CLAUDE_CODE_OAUTH_TOKEN or ANTHROPIC_API_KEY" >&2
  exit 1
fi

plugin=$(cd "$1" && pwd); shift

docker build -t nflow-evals "$(dirname "$0")"

# Ubuntu 24.04 VMs (e.g. Colima) block the nested user namespace that the Bash sandbox
# needs: every Bash call fails, and build cases score 0 without an error.
if [[ $(docker run --rm nflow-evals cat /proc/sys/kernel/apparmor_restrict_unprivileged_userns 2>/dev/null) == 1 ]]; then
  echo "error: the Docker VM sets kernel.apparmor_restrict_unprivileged_userns=1, so Bash fails in eval runs." >&2
  echo "On Colima: colima ssh -- sudo sysctl -w kernel.apparmor_restrict_unprivileged_userns=0" >&2
  exit 1
fi

# Run sandboxes live in $TMPDIR. Under /tmp the Bash sandbox mounts the whole run read-only,
# so give them /eval-tmp. Kept sandboxes (failed runs, or --keep-temp) die with the container:
# copy each one's harness output (out/, with trace.jsonl) to evals/results/traces/<sandbox>/.
docker run --rm --privileged -e CLAUDE_CODE_OAUTH_TOKEN -e ANTHROPIC_API_KEY -e TMPDIR=/eval-tmp -v "$plugin":/plugin -w /plugin nflow-evals sh -c '
  mkdir -p "$TMPDIR"
  claude plugin eval /plugin "$@"; rc=$?
  for out in "$TMPDIR"/claude-eval-*/out; do
    [ -d "$out" ] || continue
    dest=/plugin/evals/results/traces/$(basename "$(dirname "$out")")
    mkdir -p "$dest" && cp -R "$out"/. "$dest"/
  done
  exit $rc' sh --trust-plugin --scaffold --ablation none --no-publish --model claude-sonnet-5-5 --allow-tools Write Edit Bash --max-cost-usd "${NFLOW_EVAL_MAX_COST_USD:-15}" "$@" 2>&1 | python3 "$(dirname "$0")/progress.py" "$plugin/evals" "$@"
