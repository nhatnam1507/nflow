#!/usr/bin/env python3
"""Compare two `claude plugin eval` aggregate-result.json files.

  compare.py <baseline aggregate-result.json> <new aggregate-result.json>

Prints a per-case table and a last line `VERDICT: SHIP` (exit 0) or
`VERDICT: HOLD (<reasons>)` (exit 1).

SHIP when all hold:
  - complete: neither run is partial (cost cap hit)
  - no regression: every baseline case exists in new with new score >= base score
  - not worse: total score is higher, or equal with total cost (sum of per-case mean cost)
    at most COST_TOLERANCE above the baseline
"""
import json
import sys

# Total cost of the same plugin on the same cases moves about 5% between runs.
COST_TOLERANCE = 0.10

HEADER = "| Case | Base score | New score | Base cost | New cost | Base turns | New turns |"


def mean(values):
    return sum(values) / len(values) if values else 0


def stats(case):
    runs = case["arms"]["with"]
    return {
        "score": case["aggregates"]["score"],
        "cost": mean([r["costUsd"] for r in runs]),
        "turns": mean([r["turns"] for r in runs]),
    }


def compare(base, new):
    """Return (table and verdict lines, ship)."""
    base_cases = {c["name"]: stats(c) for c in base["cases"]}
    new_cases = {c["name"]: stats(c) for c in new["cases"]}

    lines = [HEADER, "|" + "---|" * 7]
    reasons = [f"{label} run is partial" for label, r in (("base", base), ("new", new)) if r.get("partial")]
    for name, b in base_cases.items():
        n = new_cases.get(name)
        if n is None:
            lines.append(f"| {name} | {b['score']:.2f} | - | ${b['cost']:.2f} | - | {b['turns']:.1f} | - |")
            reasons.append(f"{name} missing in new")
            continue
        lines.append(f"| {name} | {b['score']:.2f} | {n['score']:.2f} | ${b['cost']:.2f} | "
                     f"${n['cost']:.2f} | {b['turns']:.1f} | {n['turns']:.1f} |")
        if n["score"] < b["score"]:
            reasons.append(f"{name} score dropped {b['score']:.2f} -> {n['score']:.2f}")

    base_score, new_score = (sum(c["score"] for c in cs.values()) for cs in (base_cases, new_cases))
    base_cost, new_cost = (sum(c["cost"] for c in cs.values()) for cs in (base_cases, new_cases))
    lines.append(f"| total | {base_score:.2f} | {new_score:.2f} | ${base_cost:.2f} | ${new_cost:.2f} | | |")
    if new_score <= base_score and new_cost > base_cost * (1 + COST_TOLERANCE):
        reasons.append(f"cost up more than {COST_TOLERANCE:.0%} with no score gain")

    ship = not reasons
    lines.append("VERDICT: SHIP" if ship else f"VERDICT: HOLD ({'; '.join(reasons)})")
    return lines, ship


def main(argv):
    if len(argv) != 2:
        sys.exit(__doc__)
    with open(argv[0], encoding="utf-8") as f:
        base = json.load(f)
    with open(argv[1], encoding="utf-8") as f:
        new = json.load(f)
    lines, ship = compare(base, new)
    print("\n".join(lines))
    sys.exit(0 if ship else 1)


if __name__ == "__main__":
    main(sys.argv[1:])
