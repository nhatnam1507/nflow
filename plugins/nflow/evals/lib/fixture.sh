[ -f /.dockerenv ] || { echo "error: run via run.sh (Docker)" >&2; exit 1; }

# Fixture helpers, sourced by each scaffold.sh. Run from the workspace dir.

# Ignores .nflow and .cache, links them into $HOME, and makes the "init" commit.
_init_repo() {
  printf '.nflow/\n.cache/\n' > .gitignore

  local d
  for d in .nflow .cache; do
    mkdir -p "$d"
    rm -rf "${HOME:?}/$d" && ln -sfn "$PWD/$d" "$HOME/$d"
  done

  git init -q
  git add -A
  git -c user.name=dev -c user.email=dev@example.com commit -q -m "init"
}

setup_repo() {
  mkdir -p calc
  cat > go.mod <<'EOF'
module example.com/calc

go 1.22
EOF
  cat > calc/doc.go <<'EOF'
// Package calc does arithmetic.
package calc
EOF
  _init_repo
}

# Three-package Go module (cart, pricing, store), one code file and one test file each.
setup_shop_repo() {
  mkdir -p cart pricing store
  cat > go.mod <<'EOF'
module example.com/shop

go 1.22
EOF
  cat > cart/cart.go <<'EOF'
// Package cart holds the items a shopper wants to buy.
package cart

// Item is one line of a cart. Price is in cents.
type Item struct {
	SKU   string
	Price int
	Qty   int
}

// Cart is a list of items.
type Cart struct {
	Items []Item
}

// Add appends an item to the cart.
func (c *Cart) Add(it Item) {
	c.Items = append(c.Items, it)
}

// Total returns the sum of price times quantity, in cents.
func (c *Cart) Total() int {
	sum := 0
	for _, it := range c.Items {
		sum += it.Price * it.Qty
	}
	return sum
}
EOF
  cat > cart/cart_test.go <<'EOF'
package cart

import "testing"

func TestTotal(t *testing.T) {
	c := &Cart{}
	c.Add(Item{SKU: "pen", Price: 150, Qty: 2})
	c.Add(Item{SKU: "ink", Price: 400, Qty: 1})
	if got := c.Total(); got != 700 {
		t.Fatalf("Total() = %d, want 700", got)
	}
}
EOF
  cat > pricing/pricing.go <<'EOF'
// Package pricing applies discount rules to a total.
package pricing

// Rule takes a percentage off totals of at least MinTotal. Amounts are in cents.
type Rule struct {
	MinTotal int
	Percent  int
}

// Discount returns the cents taken off total by the best matching rule.
func Discount(total int, rules []Rule) int {
	best := 0
	for _, r := range rules {
		if total < r.MinTotal {
			continue
		}
		if off := total * r.Percent / 100; off > best {
			best = off
		}
	}
	return best
}
EOF
  cat > pricing/pricing_test.go <<'EOF'
package pricing

import "testing"

func TestDiscount(t *testing.T) {
	rules := []Rule{{MinTotal: 1000, Percent: 10}, {MinTotal: 5000, Percent: 20}}
	if got := Discount(500, rules); got != 0 {
		t.Fatalf("Discount(500) = %d, want 0", got)
	}
	if got := Discount(2000, rules); got != 200 {
		t.Fatalf("Discount(2000) = %d, want 200", got)
	}
	if got := Discount(6000, rules); got != 1200 {
		t.Fatalf("Discount(6000) = %d, want 1200", got)
	}
}
EOF
  cat > store/store.go <<'EOF'
// Package store keeps orders behind an interface.
package store

// Store saves and loads order totals by order ID.
type Store interface {
	Save(orderID string, total int)
	Load(orderID string) (int, bool)
}

// Memory is an in-memory Store.
type Memory struct {
	totals map[string]int
}

// NewMemory returns an empty Memory store.
func NewMemory() *Memory {
	return &Memory{totals: map[string]int{}}
}

// Save records the total for an order.
func (m *Memory) Save(orderID string, total int) {
	m.totals[orderID] = total
}

// Load returns the total for an order and whether it exists.
func (m *Memory) Load(orderID string) (int, bool) {
	total, ok := m.totals[orderID]
	return total, ok
}
EOF
  cat > store/store_test.go <<'EOF'
package store

import "testing"

func TestMemory(t *testing.T) {
	var s Store = NewMemory()
	s.Save("o1", 700)
	if got, ok := s.Load("o1"); !ok || got != 700 {
		t.Fatalf("Load(o1) = %d, %v, want 700, true", got, ok)
	}
	if _, ok := s.Load("o2"); ok {
		t.Fatal("Load(o2) found an order that was never saved")
	}
}
EOF
  _init_repo
}

# Journal line writers: one JSON object per line. Fragment arguments are already JSON.
_by() { printf '{"session": null, "pid": null, "cwd": "/work", "via": "%s"}' "$1"; }

_ws() { printf '{"name": "%s", "repo": "%s", "branch": "%s", "base": "%s"}' "$1" "$2" "$3" "$4"; }

# _task_line <ts> <id> <kind> <after-json> <title> <stage> <workspace-json, or empty for none>
_task_line() {
  local ws=""
  if [ -n "$7" ]; then ws=", \"workspace\": $7"; fi
  printf '{"ts": "%s", "event": "task", "task": "%s", "kind": "%s", "after": %s, "title": "%s", "stage": "%s", "phase": 1%s, "by": %s}\n' \
    "$1" "$2" "$3" "$4" "$5" "$6" "$ws" "$(_by register.py)"
}

# _status_line <ts> <id> <status> <stage> <via>
_status_line() {
  printf '{"ts": "%s", "event": "status", "task": "%s", "status": "%s", "stage": "%s", "phase": 1, "by": %s}\n' \
    "$1" "$2" "$3" "$4" "$(_by "$5")"
}

# Starts the journal with the eight design and plan template tasks, each done.
_start_journal() {
  local ts=$1 prev="" after n=0 stage id title spec
  : > .nflow/CALC-1/journal.jsonl
  for spec in "gather|Gather context" "clarify|Clarify open decisions" "draft|Draft the prd" \
    "prd-review|Review the prd" "approve|Approve the prd" "decompose|Decompose into tasks" \
    "register|Register the tasks" "worktrees|Create the worktrees"; do
    n=$((n + 1))
    IFS='|' read -r id title <<< "$spec"
    stage=design
    if [ "$n" -gt 5 ]; then stage=plan; fi
    after='[]'
    if [ -n "$prev" ]; then after="[\"$prev\"]"; fi
    {
      _task_line "$ts" "P1.$id" template "$after" "$title" "$stage" ""
      _status_line "$ts" "P1.$id" done "$stage" set_status.py
    } >> .nflow/CALC-1/journal.jsonl
    prev="P1.$id"
  done
}

# Approved PRD only: empty tasks/ dir, no journal.
write_prd_doc() {
  mkdir -p .nflow/CALC-1/tasks
  # Unquoted heredoc: $PWD expands, backticks are escaped.
  cat > .nflow/CALC-1/prd.md <<EOF
# CALC-1 — Calc package

- Source: user request
- Status: approved
- Updated: 2026-10-21
- Branch: feat/CALC-1-calc
- Repo: calc $PWD

## Goal
Add Add, Sub, Mul to package calc.

## Scope
- In: Add, Sub, Mul and their tests
- Out: other operations

## Acceptance criteria
- AC-1: \`Add(2,3)==5\`
- AC-2: \`Sub(5,3)==2\`
- AC-3: \`Mul(4,3)==12\`

## Approach
One file per function; table-free tests.

## Open questions
None
EOF
}

# Approved PRD, two tasks and a journal. Optional arg: T2's repo in the journal (default calc).
write_prd() {
  local s2_repo=${1:-calc}
  write_prd_doc

  cat > .nflow/CALC-1/tasks/T1.md <<'EOF'
# T1 — Arithmetic functions

- Repo: calc
- After: -

## Goal
Add Add, Sub and Mul to package calc, one file per function.

## Changes
| File | Action | Change |
|------|--------|--------|
| calc/add.go | new | func Add(a, b int) int |
| calc/sub.go | new | func Sub(a, b int) int |
| calc/mul.go | new | func Mul(a, b int) int |

## Acceptance criteria
- AC-1: `Add(2,3)==5` (PRD AC-1)
- AC-2: `Sub(5,3)==2` (PRD AC-2)
- AC-3: `Mul(4,3)==12` (PRD AC-3)

## Test plan
| AC | Test | Type |
|----|------|------|
| AC-1 | go build ./... | manual |
| AC-2 | go build ./... | manual |
| AC-3 | go build ./... | manual |

## Conventions
- Mirror: `calc/doc.go`
- Each file starts with `package calc`.
EOF

  cat > .nflow/CALC-1/tasks/T2.md <<'EOF'
# T2 — Arithmetic tests

- Repo: calc
- After: T1

## Goal
Test Add, Sub and Mul with table-free tests.

## Changes
| File | Action | Change |
|------|--------|--------|
| calc/calc_test.go | new | TestAdd, TestSub, TestMul |

## Acceptance criteria
- AC-1: `Add(2,3)==5` is asserted (PRD AC-1)
- AC-2: `Sub(5,3)==2` is asserted (PRD AC-2)
- AC-3: `Mul(4,3)==12` is asserted (PRD AC-3)

## Test plan
| AC | Test | Type |
|----|------|------|
| AC-1 | TestAdd | unit |
| AC-2 | TestSub | unit |
| AC-3 | TestMul | unit |

## Conventions
- Verify with: `go test ./...`
- Package is `calc`; import nothing beyond `testing`.
EOF

  local ts=2026-10-21T14:00:00+09:00 ws1 ws2
  ws1=$(_ws calc calc feat/CALC-1-calc main)
  ws2=$(_ws "$s2_repo" "$s2_repo" feat/CALC-1-calc main)
  _start_journal "$ts"
  {
    _task_line "$ts" T1 planned '[]' "Arithmetic functions" build "$ws1"
    _task_line "$ts" T2 planned '["T1"]' "Arithmetic tests" build "$ws2"
    if [ "$s2_repo" = calc ]; then
      _task_line "$ts" P1.verify.calc template '["T1", "T2"]' "Verify once and wrap up" review "$ws1"
    else
      _task_line "$ts" P1.verify.calc template '["T1"]' "Verify once and wrap up" review "$ws1"
      _task_line "$ts" "P1.verify.$s2_repo" template '["T2"]' "Verify once and wrap up" review "$ws2"
    fi
  } >> .nflow/CALC-1/journal.jsonl
}

# Two-repo variant of write_prd: T2 belongs to a second repo, its own git checkout at $PWD/other.
write_two_repo_prd() {
  write_prd other
  mkdir -p other
  git -C other init -q
  git -C other -c user.name=dev -c user.email=dev@example.com commit -q --allow-empty -m "init"
  awk -v repo="- Repo: other $PWD/other" '{print} /^- Repo: calc /{print repo}' \
    .nflow/CALC-1/prd.md > .nflow/CALC-1/prd.md.tmp && mv .nflow/CALC-1/prd.md.tmp .nflow/CALC-1/prd.md
  sed 's/^- Repo: calc$/- Repo: other/' .nflow/CALC-1/tasks/T2.md > .nflow/CALC-1/tasks/T2.md.tmp \
    && mv .nflow/CALC-1/tasks/T2.md.tmp .nflow/CALC-1/tasks/T2.md
}

# Two-workspace variant of write_prd: W1 (T1, feat/CALC-1-calc, base main) and W2 (T2, feat/CALC-1-tests).
# W2's base is $1: W1 by default (stacked), or main (parallel: T2 then waits for nothing).
write_stacked_prd() {
  local base=${1:-W1} after='["T1"]'
  write_prd
  awk -v base="$base" '/^## Open questions/{print "## Workspaces\n\n- W1: repo=calc branch=feat/CALC-1-calc base=main\n- W2: repo=calc branch=feat/CALC-1-tests base=" base "\n"} {print}' \
    .nflow/CALC-1/prd.md > .nflow/CALC-1/prd.md.tmp && mv .nflow/CALC-1/prd.md.tmp .nflow/CALC-1/prd.md
  local n
  for n in 1 2; do
    awk -v ws="- Workspace: W$n" '{print} /^- Repo: calc$/{print ws}' ".nflow/CALC-1/tasks/T$n.md" > ".nflow/CALC-1/tasks/T$n.md.tmp" \
      && mv ".nflow/CALC-1/tasks/T$n.md.tmp" ".nflow/CALC-1/tasks/T$n.md"
  done
  if [ "$base" = main ]; then
    after='[]'
    sed 's/^- After: T1$/- After: -/' .nflow/CALC-1/tasks/T2.md > .nflow/CALC-1/tasks/T2.md.tmp \
      && mv .nflow/CALC-1/tasks/T2.md.tmp .nflow/CALC-1/tasks/T2.md
  fi
  local ts=2026-10-21T14:00:00+09:00 ws1 ws2
  ws1=$(_ws W1 calc feat/CALC-1-calc main)
  ws2=$(_ws W2 calc feat/CALC-1-tests "$base")
  _start_journal "$ts"
  {
    _task_line "$ts" T1 planned '[]' "Arithmetic functions" build "$ws1"
    _task_line "$ts" T2 planned "$after" "Arithmetic tests" build "$ws2"
    _task_line "$ts" P1.verify.W1 template '["T1"]' "Verify once and wrap up" review "$ws1"
    _task_line "$ts" P1.verify.W2 template '["T2"]' "Verify once and wrap up" review "$ws2"
  } >> .nflow/CALC-1/journal.jsonl
}

# The default worktrees of write_stacked_prd's W1 and W2 (<NFLOW_HOME>/worktrees/<repo>/<branch, / as ->), cut from HEAD.
add_workspace_worktrees() {
  git worktree add -q -b feat/CALC-1-calc .nflow/worktrees/calc/feat-CALC-1-calc HEAD
  git worktree add -q -b feat/CALC-1-tests .nflow/worktrees/calc/feat-CALC-1-tests HEAD
}

# The implicit workspace branch of key CALC-1 (the prd's '- Branch:').
checkout_workspace_branch() {
  git checkout -q -b feat/CALC-1-calc
}

# Both tasks and the verify task done. Needs write_prd first.
write_finished_state() {
  {
    _status_line 2026-10-21T14:30:00+09:00 T1 done build set_status.py
    _status_line 2026-10-21T15:00:00+09:00 T2 done build set_status.py
    _status_line 2026-10-21T15:10:00+09:00 P1.verify.calc done review set_status.py
  } >> .nflow/CALC-1/journal.jsonl
}

# T1 returned mid-way (mul.go truncated), T2 still pending. Needs write_prd first.
write_resume_state() {
  cat > calc/add.go <<'EOF'
package calc

func Add(a, b int) int { return a + b }
EOF
  cat > calc/sub.go <<'EOF'
package calc

func Sub(a, b int) int { return a - b }
EOF
  cat > calc/mul.go <<'EOF'
package calc

func Mul(a, b int) int {
EOF
  cat >> .nflow/CALC-1/journal.jsonl <<'EOF'
{"ts": "2026-10-21T14:10:00+09:00", "event": "status", "task": "T1", "status": "in_progress", "stage": "build", "phase": 1, "by": {"session": null, "pid": null, "cwd": "/work", "via": "claim.py"}}
{"ts": "2026-10-21T14:30:00+09:00", "event": "status", "task": "T1", "status": "returned", "stage": "build", "phase": 1, "by": {"session": null, "pid": null, "cwd": "/work", "via": "subagent_lifecycle.py", "agent_id": null}, "note": "engineer returned"}
EOF
}

# T1 claimed by a live process of another session (pid 1 always exists). Needs write_prd first.
write_foreign_claim() {
  cat >> .nflow/CALC-1/journal.jsonl <<'EOF'
{"ts": "2026-10-21T14:10:00+09:00", "event": "status", "task": "T1", "status": "in_progress", "stage": "build", "phase": 1, "by": {"session": "sess-7f3a", "pid": 1, "cwd": "/home/dev/elsewhere", "via": "claim.py"}}
EOF
}

# T1 claimed, returned and reset twice: both redos are used. Needs write_prd first; write_resume_state follows.
write_spent_redos() {
  local n
  for n in 1 3; do
    {
      _status_line "2026-10-21T14:0$n:00+09:00" T1 in_progress build claim.py
      _status_line "2026-10-21T14:0$n:30+09:00" T1 returned build subagent_lifecycle.py
      _status_line "2026-10-21T14:0$((n + 1)):00+09:00" T1 pending build set_status.py
    } >> .nflow/CALC-1/journal.jsonl
  done
}

# Approved PRD only, three independent functions, each with its own file and test file.
write_parallel_prd_doc() {
  mkdir -p .nflow/CALC-1/tasks
  cat > .nflow/CALC-1/prd.md <<EOF
# CALC-1 — Calc package

- Source: user request
- Status: approved
- Updated: 2026-11-05
- Branch: feat/CALC-1-calc
- Repo: calc $PWD

## Goal
Add Add, Sub, Mul to package calc.

## Scope
- In: Add, Sub, Mul and their tests
- Out: other operations

## Acceptance criteria
- AC-1: \`Add(2,3)==5\`
- AC-2: \`Sub(5,3)==2\`
- AC-3: \`Mul(4,3)==12\`

## Approach
One file per function with its own test file (add.go + add_test.go, sub.go + sub_test.go, mul.go + mul_test.go); table-free tests. The three functions share no code and do not depend on each other.

## Open questions
None
EOF
}

# Approved PRD, three file-disjoint root tasks (After: -) and a journal.
write_parallel_prd() {
  write_parallel_prd_doc
  local n name op expr file
  n=0
  for spec in "Add|a + b|Add(2,3)==5" "Sub|a - b|Sub(5,3)==2" "Mul|a * b|Mul(4,3)==12"; do
    n=$((n + 1))
    IFS='|' read -r name op expr <<< "$spec"
    file=$(echo "$name" | tr 'A-Z' 'a-z')
    cat > ".nflow/CALC-1/tasks/T$n.md" <<EOF
# T$n — $name function

- Repo: calc
- After: -

## Goal
Add $name to package calc with its unit test.

## Changes
| File | Action | Change |
|------|--------|--------|
| calc/$file.go | new | func $name(a, b int) int { return $op } |
| calc/${file}_test.go | new | Test$name asserts \`$expr\` |

## Acceptance criteria
- AC-1: \`$expr\` is asserted (PRD AC-$n)

## Test plan
| AC | Test | Type |
|----|------|------|
| AC-1 | Test$name | unit |

## Conventions
- Mirror: \`calc/doc.go\`
- Each file starts with \`package calc\`; the test imports nothing beyond \`testing\`.
- Verify with: \`go test ./...\`
EOF
  done
  local ts=2026-11-05T14:00:00+09:00 ws
  ws=$(_ws calc calc feat/CALC-1-calc main)
  _start_journal "$ts"
  {
    _task_line "$ts" T1 planned '[]' "Add function" build "$ws"
    _task_line "$ts" T2 planned '[]' "Sub function" build "$ws"
    _task_line "$ts" T3 planned '[]' "Mul function" build "$ws"
    _task_line "$ts" P1.verify.calc template '["T1", "T2", "T3"]' "Verify once and wrap up" review "$ws"
  } >> .nflow/CALC-1/journal.jsonl
}

# Complete draft PRD only (Status: draft, signatures and files settled), ready for review and approval.
write_draft_prd_doc() {
  mkdir -p .nflow/CALC-1/tasks
  cat > .nflow/CALC-1/prd.md <<EOF
# CALC-1 — Calc package

- Source: user request
- Status: draft
- Updated: 2026-11-05
- Branch: feat/CALC-1-calc
- Repo: calc $PWD

## Goal
Add Add, Sub, Mul to package calc.

## Scope
- In: Add, Sub, Mul and their tests
- Out: other operations, overflow handling, non-integer types

## Acceptance criteria
- AC-1: \`Add(2,3)==5\` asserted by TestAdd in calc/add_test.go
- AC-2: \`Sub(5,3)==2\` asserted by TestSub in calc/sub_test.go
- AC-3: \`Mul(4,3)==12\` asserted by TestMul in calc/mul_test.go

## Approach
- \`func Add(a, b int) int\` in calc/add.go, \`func Sub(a, b int) int\` in calc/sub.go, \`func Mul(a, b int) int\` in calc/mul.go; plain Go operators, overflow wraps.
- One table-free test per function in calc/<name>_test.go, importing only \`testing\`; mirror calc/doc.go for the package header.
- Verify with \`go test ./...\`.

## Open questions
None
EOF
}
