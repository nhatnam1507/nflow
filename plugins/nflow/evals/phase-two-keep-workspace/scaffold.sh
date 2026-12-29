#!/usr/bin/env bash
set -euo pipefail
. "$(dirname "$0")/../lib/fixture.sh"

setup_repo
write_stacked_prd
git rev-parse --verify -q main >/dev/null || git branch main
add_workspace_worktrees

w1=.nflow/worktrees/calc/feat-CALC-1-calc
w2=.nflow/worktrees/calc/feat-CALC-1-tests

# The code T1 and T2 built, committed on each workspace branch: the done tasks are real.
cat > "$w1/calc/add.go" <<'GO'
package calc

func Add(a, b int) int { return a + b }
GO
cat > "$w1/calc/sub.go" <<'GO'
package calc

// Sub returns a minus b.
func Sub(a, b int) int { return a - b }
GO
cat > "$w1/calc/mul.go" <<'GO'
package calc

// Mul returns a times b.
func Mul(a, b int) int { return a * b }
GO
git -C "$w1" add calc
git -C "$w1" -c user.name=dev -c user.email=dev@example.com commit -q -m "feat(calc): add Add, Sub, Mul"

git -C "$w2" merge -q --ff-only feat/CALC-1-calc
cat > "$w2/calc/calc_test.go" <<'GO'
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
git -C "$w2" add calc
git -C "$w2" -c user.name=dev -c user.email=dev@example.com commit -q -m "test(calc): test Add, Sub, Mul"

sha1=$(git -C "$w1" rev-parse HEAD)
sha2=$(git -C "$w2" rev-parse HEAD)
{
  _status_line 2026-10-21T14:30:00+09:00 T1 done build set_status.py
  _status_line 2026-10-21T15:00:00+09:00 T2 done build set_status.py
  _status_line 2026-10-21T15:10:00+09:00 P1.verify.W1 done review set_status.py
  _status_line 2026-10-21T15:20:00+09:00 P1.verify.W2 done review set_status.py
  printf '{"ts": "%s", "event": "commit", "sha": "%s", "tasks": ["T1"], "stage": "build", "phase": 1, "by": %s}\n' \
    2026-10-21T15:30:00+09:00 "$sha1" "$(_by test)"
  printf '{"ts": "%s", "event": "commit", "sha": "%s", "tasks": ["T2"], "stage": "build", "phase": 1, "by": %s}\n' \
    2026-10-21T15:31:00+09:00 "$sha2" "$(_by test)"
} >> .nflow/CALC-1/journal.jsonl
