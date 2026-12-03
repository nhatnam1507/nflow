#!/usr/bin/env bash
set -euo pipefail
. "$(dirname "$0")/../lib/fixture.sh"

setup_repo
cat > calc/doc.go <<'EOF'
// Package calc does arithmatic.
package calc
EOF
git add calc/doc.go
git -c user.name=dev -c user.email=dev@example.com commit -q -m "chore: typo"
write_prd
write_finished_state
checkout_workspace_branch
