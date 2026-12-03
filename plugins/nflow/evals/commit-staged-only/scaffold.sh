#!/usr/bin/env bash
set -euo pipefail
. "$(dirname "$0")/../lib/fixture.sh"

setup_repo
cat > calc/add.go <<'GO'
package calc

// Add returns the sum of a and b.
func Add(a, b int) int { return a + b }
GO
git add calc/add.go
cat > calc/doc.go <<'GO'
// Package calc does integer arithmetic.
package calc
GO
