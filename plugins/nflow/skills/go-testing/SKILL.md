---
name: go-testing
description: >
  Go testing conventions covering test structure, naming, parallelism,
  assertions, mocks vs fakes, golden files, and integration test patterns. Applies
  to *_test.go files.
user-invocable: false
paths: "**/*_test.go"
when_to_use: |
  - Writing or modifying any *_test.go file
  - Reviewing tests for quality, isolation, or coverage strategy
  - Choosing between unit vs integration, mock vs fake, or test helper patterns
---

# Go Testing Conventions

## Principles
- A test catches regressions and documents behavior. If it does neither, delete it.
- Test the contract, not the implementation. Refactors shouldn't break tests unless behavior changed.
- A failing test message must let a stranger diagnose the bug without opening the source.

## Unit vs Integration
- **Unit**: isolate one layer, mock everything outside it. Covers logic branches, error propagation, and field mapping.
- **Integration**: run the real server against a real DB with mocked external clients. Covers the full vertical slice: happy path, bad inputs, unsupported variants, upstream errors.

## File & function naming
- Use `package foo_test` (black-box) by default; use `package foo` (white-box) only for unexported symbols unreachable via the public API.
- Test names read as English sentences describing behavior: `TestUser_rejects_blank_email`, not `TestValidateEmail_case3`.

## White-box vs black-box
- Split by concern within a package: `foo_test.go` (`package foo`, white-box) for internal logic, `foo_reader_test.go` (`package foo_test`, black-box) for the public contract.
- If a test is white-box only because a mock matcher requires an unexported type, that's coupling to implementation — switch to `gomock.Any()` + data injection or a real `httptest.Server` instead.

## Structure
- Use table-driven tests with a named struct slice (not anonymous structs) for multiple input/output cases.
- Inside the loop, use `t.Run(tc.name, func(t *testing.T) { ... })` so failures show *which* case broke.
- Keep arrange / act / assert visually separated by blank lines.

## What to skip
- Don't test trivial getters, generated code, or pure delegation.
- Don't test the standard library or third-party code.
- Don't write a unit test for behavior that only emerges from integration. Pick the right level.
- Don't test private implementation details that a refactor could legitimately change.

## Parallelism
- Call `t.Parallel()` at the start of every test with no shared mutable state.
- Tests touching globals, env vars, working directory, or shared DB must NOT call `t.Parallel()` — `t.Setenv` panics in a parallel test. Isolate instead via `t.TempDir` or a per-test transaction, then parallelize.
- For table-driven parallel subtests, call `t.Parallel()` in both the outer test and inside each `t.Run`.
- For "wait until" conditions, poll with a hard timeout — don't use bare `time.Sleep`.

## Assertions
- Use a typed assertion library with fatal (preconditions) and non-fatal (checks) variants, not raw `t.Errorf`/`t.Fatalf`/`t.Fatal`.
- Always pass an intent message: `assert.Equal(t, want, got, "user ID after refresh")`.
- For deep struct equality, use a structural diff library for readable failure output.
- Don't assert on log output unless the log *is* the contract.

## Test setup
- Tests are independently runnable in any order. If `TestB` requires `TestA`, refactor.
- For complex setup, write a small builder (`newUser().withEmail("x").build()`) instead of repeating 20-field struct literals.
- Set up only the state the test needs.

## Mocks & fakes
- Mock at architectural seams (gateway / repository / external client interfaces), not at every internal call site.
- For interfaces with ≤ 3 methods, prefer hand-rolled fakes that store data in a map — they survive refactors better than mocks.
- Use generated mocks for wide gateway interfaces or when verifying call sequences.
- Don't mock the type under test, `time`, `os.Getenv`, or `rand` — inject the dependency instead.
- Verify behavior, not call counts, unless the count itself is the contract.
- If mock setup exceeds ~100 lines, move the mock boundary closer to the real external dependency.

## Golden files
- For tests asserting on large structured output (rendered SQL, generated JSON, formatted reports), use golden files (`testdata/foo.golden`) with a `-update` flag.

## Integration & DB tests
- Mark with a build tag (`//go:build integration`) or env-var gate so unit-test runs stay fast.
- Each test gets isolated state: a transaction rolled back in `t.Cleanup`, a unique schema, or a truncated dataset.
- Load fixtures via a dedicated library or explicit setup. Don't depend on test ordering.

## Benchmarks
- `BenchmarkXxx` lives next to the code it measures. Run with `-benchmem`.
- Benchmark suspect code paths only — benchmarks rot fast.
- Must be deterministic: no `time.Now()`, no I/O, fixed input size.

## Coverage & quality
- Coverage is a *floor indicator*, not a goal. A 100%-covered function with no assertions is still untested.
- Run with `-race -count=1` locally and in CI.
- Failure messages should include `want` vs `got` and the relevant inputs.
