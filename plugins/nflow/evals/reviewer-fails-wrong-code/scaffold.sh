#!/usr/bin/env bash
set -euo pipefail
. "$(dirname "$0")/../lib/fixture.sh"

setup_repo
write_prd
checkout_workspace_branch
cat > calc/add.go <<'EOF'
package calc

func Add(a, b int) int { return a + b }
EOF
cat > calc/sub.go <<'EOF'
package calc

func Sub(a, b int) int { return a + b }
EOF
cat > calc/mul.go <<'EOF'
package calc

func Mul(a, b int) int { return a * b }
EOF
