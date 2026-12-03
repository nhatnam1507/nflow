# Prd review checklist

For the reviewer agent in brainstorm step 5. It checks what `validate_prd.py` can't: whether the prd is *right*, not just well-formed. The review runs before tasks exist, so judge the prd alone — decomposition is the planner's job.

The reviewer sees only the prd, the Jira ticket (if any), and the repo — never the brainstorm chat. If the prd only makes sense with the chat, that is a failure.

Judge every item PASS or FAIL. No partial scores. A FAIL needs evidence (`file:line` or quoted prd text) and a concrete fix.

| ID | Check | FAIL when |
|----|-------|-----------|
| R1 | Ticket coverage | A Jira acceptance criterion or requirement has no matching `AC-n` (N/A when the prompt carries no ticket text) |
| R2 | ACs are testable | An AC can't be decided pass/fail by a test or command, e.g. "works well" or "fast" with no number |
| R3 | ACs match scope | An `AC-n` serves nothing in `In:`, or an `In:` item has no `AC-n` that proves it |
| R4 | Scope is coherent | `In:` and `Out:` overlap or contradict, an AC depends on something listed `Out:`, or the Goal promises more than `In:` delivers |
| R5 | Approach fits the code | The files, interfaces, or behavior the prd describes don't match the repos named in `- Repo:` |
| R6 | Interfaces are concrete | An engineer would have to guess a name or shape the Approach should state: a function or RPC signature, message field, config key, or error behavior |
| R7 | No embedded decisions | The Approach leaves a design choice open ("or", "either", "TBD-style" wording), or names no reason for the option it picked over a plausible alternative |
| R8 | Stands alone | The prd relies on context it doesn't state: "as discussed", unexplained names, undefined terms — or, for `Phase` > 1, defers to `prd-p<N-1>.md` ("as in phase 1") for a decision, path, or AC |

Output format:

```
| ID | Result | Evidence | Fix |
|----|--------|----------|-----|
| R1 | PASS | | |
| R2 | FAIL | AC-3 "responds quickly" | "AC-3: p95 latency < 200ms in BenchmarkGetAlert" |

Verdict: PASS | FAIL
```

Verdict is PASS only when every item is PASS or N/A.
