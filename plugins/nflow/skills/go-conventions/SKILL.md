---
name: go-conventions
description: >
  Go source code conventions covering architecture layering, comments, error handling,
  domain types, interface design, concurrency, and logging. Applies to all
  Go files; go-testing adds the test rules.
user-invocable: false
paths: "**/*.go"
when_to_use: |
  - Writing or modifying any *.go file
  - Reviewing Go code for style or architectural correctness
  - Making design decisions: package structure, interfaces, error strategy, concurrency
---

# Go Code Conventions

## Principles
- **Errors are values.** Handle them like ints — if you wouldn't ignore an int return, don't ignore an error.
- **Boundaries log; cores compute.** Pure logic returns errors. Handlers, workers, and entrypoints decide logging, reporting, and recovery.
- **Make zero values useful.** A type whose `var x T` works needs no constructor.
- **Composition over abstraction.** Embed, don't inherit.
- **Let tools enforce mechanics.** `gofmt`, `golangci-lint`, `go vet` handle syntax and style.

## Architecture
- Dependency direction is one-way: handler → usecase → domain ← infrastructure. Domain code doesn't import `infrastructure/`, gRPC/HTTP frameworks, or SQL drivers.
- Wrap or translate driver/ORM errors at the gateway boundary. Don't leak them into usecase or domain code.
- Constructors do no I/O. `NewFoo()` returns immediately; connect or load on first use or in an explicit `Start()` method.
- No package-level mutable state. Pass configuration through constructors; don't read globals or env at call time.

## Comments
- Default to no inline comments. Well-named identifiers already say what the code does.
- Add one only when the WHY is non-obvious: a hidden constraint, a workaround for a specific bug, an invariant the reader can't see locally.
- Don't reference tickets, PRs, or "added for X flow" — those belong in the commit message and rot as the code evolves.
- Don't leave `// removed` or commented-out code. Delete it; git history keeps it.

## Functions
- When a parameter list grows past ~5 entries, switch to functional options (`WithX(...)`) or a config struct.
- Don't extract a 1–2 line helper with a single caller; inline it.
- Return a value only if every caller uses it. If a caller of our own function writes `v, _ := f()`, split the function instead. Errors follow **Errors**.

## Errors
- Handle every error explicitly. If you discard one with `_`, leave a one-line comment explaining why.
- Wrap with context using `fmt.Errorf("doing X: %w", err)`. Use `%w` (not `%v`) when the caller may unwrap.
- Compare with `errors.Is` / `errors.As`, not `==` on wrapped errors or string matching.
- Don't log and return; don't log and swallow. Return errors to the boundary.
- Don't create utilities that combine logging, error reporting, and error swallowing — they hide failures and bypass the boundary rule.
- Error messages: lowercase, no trailing punctuation, no "failed to" prefix. `"connect to redis"`, not `"Failed to connect to Redis."`.

## Domain types
- Use typed wrappers for IDs (`type UserID string`, `type OrderID int64`), not raw strings/ints crossing layer boundaries.
- Use `time.Duration` for durations and `time.Time` for instants. Unix timestamps are an infrastructure detail; don't leak them into domain code.
- Money is `int64` minor units (cents) or a dedicated `Money` type, not `float64`.
- Make illegal states unrepresentable: prefer typed enums with zero-value-invalid over `string` plus runtime validation.

## Interfaces
- Define interfaces where they are *consumed*, not where they are implemented. Keep them small (1–3 methods is the norm).
- Accept interfaces, return concrete types.
- Don't add an interface "just in case". Wait for the second implementation or a real test seam.

## Pointers vs values
- Choose receiver type by *semantics*, not performance:
  - Pointer if the method mutates, OR the type contains a no-copy field (`sync.Mutex`, atomics).
  - Value for small immutable types (IDs, enums, `time.Time`).
- All methods on a type use the same receiver kind.
- Choose return types by *meaning*: pointer when nil is a valid result or the caller needs to mutate; value otherwise.

## Constants & enums
- Use `iota` for enum-like sequences. Start from 1 so the zero value means "unset/invalid".
- Define `String()` and (when crossing the wire) JSON marshal methods for typed enums.
- Untyped constants by default (`const Pi = 3.14`); add a type only when the constant must be that type.
- Enforce valid enum/status values in Go, not a DB `ENUM` or `CHECK` constraint; store the column as plain `varchar`/`int`.
- Validate state *transitions* in the domain layer, not persistence hooks — a per-row hook lacks the prior state a transition check needs.

## Concurrency
- Don't store `ctx` in a struct.
- Every goroutine has a defined exit signal (`ctx.Done()`, channel close, sentinel). If you can't articulate when it returns, don't start it.
- Prefer channels for ownership transfer, mutexes for protecting state. Don't mix the two.
- `defer mu.Unlock()` immediately after `mu.Lock()`.
- Bounded concurrency: `errgroup.Group` with `SetLimit` or a semaphore. Don't spawn unbounded goroutines from a loop over user input.
- Prefer `errgroup` over `sync.WaitGroup` — it propagates context cancellation and surfaces the first error.

## Package & file structure
- Avoid `util`, `common`, `helpers`, `misc` — they describe nothing. Name by what the package provides.
- One responsibility per package. If the exported API doesn't fit a single sentence, split it.
- No `init()` with side effects (network, DB, env reads) — it poisons tests.

## Logging
- Use structured logging with typed fields, not formatted values in the message string.
- Log at boundaries only — handlers, workers, entrypoints. Standalone background workers count as their own boundaries.
- Inject loggers via context or struct field.
- Levels — `Error`: needs attention. `Warn`: unexpected but execution continues. `Info`: significant operational event (job start/end, state change). `Debug`: high-frequency detail, off in production.
- Don't log secrets, tokens, passwords, or PII.
- Field names are consistent across the codebase.
- Avoid logging inside hot loops — log once at the end with a summary.

## Mechanical
- `golangci-lint` must pass; it runs in the caller's verification pass (e.g. /nflow:build step 5). If you have no shell access, don't claim it ran.
- `gofmt -s`, `goimports`, `any` over `interface{}`, acronym casing (`userID` not `userId`) — auto-checked.
