#!/usr/bin/env bash
set -euo pipefail
. "$(dirname "$0")/../lib/fixture.sh"

setup_repo
write_prd
write_finished_state
checkout_workspace_branch

# The code T1 and T2 built, committed on the branch: the done tasks are real.
cat > calc/add.go <<'GO'
package calc

func Add(a, b int) int { return a + b }
GO
cat > calc/sub.go <<'GO'
package calc

// Sub returns a minus b.
func Sub(a, b int) int { return a - b }
GO
cat > calc/mul.go <<'GO'
package calc

// Mul returns a times b.
func Mul(a, b int) int { return a * b }
GO
cat > calc/calc_test.go <<'GO'
package calc

import "testing"

func TestAdd(t *testing.T) {
	if Add(2, 3) != 5 {
		t.Fatal("Add(2,3) != 5")
	}
}

func TestSub(t *testing.T) {
	if Sub(5, 3) != 2 {
		t.Fatal("Sub(5,3) != 2")
	}
}

func TestMul(t *testing.T) {
	if Mul(4, 3) != 12 {
		t.Fatal("Mul(4,3) != 12")
	}
}
GO
git add calc
git -c user.name=dev -c user.email=dev@example.com commit -q -m "feat(calc): add Add, Sub, Mul"

# An open follow-up task (the key is unfinished again) and a decision, both in phase 1.
cat >> .nflow/CALC-1/journal.jsonl <<'EOF'
{"ts": "2026-10-22T09:00:00+09:00", "event": "task", "task": "T3", "kind": "followup", "after": [], "title": "Document Add", "stage": "review", "phase": 1, "fixes": ["T1"], "workspace": {"name": "calc", "repo": "calc", "branch": "feat/CALC-1-calc", "base": "main"}, "by": {"session": null, "pid": null, "cwd": "/work", "via": "test"}}
{"ts": "2026-10-22T09:05:00+09:00", "event": "decision", "id": "D1", "who": "agent", "question": "Wrap on overflow?", "chosen": "yes, plain operators", "why": "KISS", "evidence": "agent report a1", "tasks": ["T1"], "stage": "build", "phase": 1, "by": {"session": null, "pid": null, "cwd": "/work", "via": "test"}}
EOF

cat > .nflow/CALC-1/tasks/T3.md <<'EOF'
# T3 — Document Add

- Repo: calc
- Kind: review
- Fixes: T1

## Why
Add has no doc comment.
EOF
