#!/usr/bin/env python3
"""Print the unresolved review threads of the current branch's PR that the key has not recorded.

A thread is recorded when a task or decision event of the key carries its id as `thread`. The PR
skill turns each printed thread into a follow-up task or a dismissal decision.

Usage: review_threads.py [--json <file>]
`--json` reads the GraphQL result from a file instead of running `gh` (used in tests).

Output: one JSON object per line, {"id", "path", "line", "body"}, in the order GitHub returned
the threads. `line` may be null. Prints nothing when every unresolved thread is recorded.
Exits 1 with `error: <msg>` on stderr when the threads cannot be read. Never writes to the journal.
"""
import argparse
import json
import pathlib
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[3] / "scripts"))

from utils import identity, journal, keys  # noqa: E402

QUERY = """query($owner: String!, $name: String!, $number: Int!) {
  repository(owner: $owner, name: $name) {
    pullRequest(number: $number) {
      reviewThreads(first: 100) {
        nodes { id isResolved path line comments(first: 1) { nodes { body } } }
      }
    }
  }
}"""


def _gh(args):
    """stdout of `gh <args>`; tests patch this so only gh calls are mocked."""
    done = subprocess.run(["gh", *args], capture_output=True, text=True, encoding="utf-8")
    if done.returncode != 0:
        raise RuntimeError(done.stderr.strip() or f"gh exited {done.returncode}")
    return done.stdout


def fetch():
    """The GraphQL result for the PR of the current branch, via `gh` in the cwd."""
    pr = json.loads(_gh(["pr", "view", "--json", "number,headRepository,headRepositoryOwner"]))
    return json.loads(_gh([
        "api", "graphql", "-f", f"query={QUERY}",
        "-F", f"owner={pr['headRepositoryOwner']['login']}",
        "-F", f"name={pr['headRepository']['name']}",
        "-F", f"number={pr['number']}"]))


def recorded_threads(key):
    """The `thread` ids of every task and decision event of the key, closed phases included."""
    log = journal.replay(key)["log"]
    return {e["thread"] for e in log["task"] + log["decision"] if e.get("thread")}


def pending(result, recorded):
    nodes = result["data"]["repository"]["pullRequest"]["reviewThreads"]["nodes"]
    return [{"id": n["id"], "path": n["path"], "line": n["line"], "body": n["comments"]["nodes"][0]["body"]}
            for n in nodes if not n["isResolved"] and n["id"] not in recorded]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--json", dest="json_file", help="read the GraphQL result from this file instead of gh")
    args = parser.parse_args(argv)
    try:
        if args.json_file:
            result = json.loads(pathlib.Path(args.json_file).read_text(encoding="utf-8"))
        else:
            result = fetch()
        key = keys.resolve(identity.me()["session"])
        threads = pending(result, recorded_threads(key) if key else set())
    except (OSError, ValueError, KeyError, TypeError, IndexError, RuntimeError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    for thread in threads:
        print(json.dumps(thread))
    return 0


if __name__ == "__main__":
    sys.exit(main())
