"""Mock nflow sessions, one per use case, for the demo GIFs in the README.

Usage:
  replay_demo.py play <scene>        play one scene in this terminal
  replay_demo.py render [<scene>...] write docs/demo-<scene>.gif for each scene (default: all); needs agg
Scenes: brainstorm, build, leader, resume, clean.

Every scene is a sped-up, made-up Claude Code session on the key PROJ-123; nothing runs.
render writes each scene as an asciicast (timed by a virtual clock, so no frame is dropped)
and turns it into a GIF with agg (https://github.com/asciinema/agg): 118x36 cells at 28 px,
about 2020x1190 pixels, at most 50 frames per second.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

DOCS = Path(__file__).resolve().parents[1]
COLS, ROWS = 118, 36
AGG = ["--font-family", "DejaVu Sans Mono", "--font-size", "28", "--line-height", "1.15",
       "--fps-cap", "50", "--idle-time-limit", "10", "--last-frame-duration", "4",
       "--theme", "1e1e2e,cdd6f4,45475a,f38ba8,a6e3a1,f9e2af,89b4fa,f5c2e7,94e2d5,bac2de"]

TYPE_DELAY = 0.035
SPIN_FRAMES = "✻✶✳✢·✢✳✶"
SPIN_STEP = 0.09

RESET = "\x1b[0m"
BOLD = "\x1b[1m"
DIM = "\x1b[2m"


def rgb(r: int, g: int, b: int) -> str:
    return f"\x1b[38;2;{r};{g};{b}m"


def on(r: int, g: int, b: int) -> str:
    return f"\x1b[48;2;{r};{g};{b}m"


ORANGE = rgb(217, 119, 87)
GREEN = rgb(78, 186, 101)
RED = rgb(235, 99, 99)
YELLOW = rgb(229, 192, 123)
GRAY = rgb(140, 140, 140)
WHITE = rgb(235, 235, 235)
BLUE = rgb(120, 170, 255)
BADGE = on(217, 119, 87) + rgb(20, 20, 20) + BOLD

CAST: list | None = None  # asciicast events while rendering
NOW = 0.0  # the virtual clock of the cast, in seconds


def write(text: str) -> None:
    if CAST is None:
        sys.stdout.write(text)
        sys.stdout.flush()
    else:
        CAST.append([round(NOW, 3), "o", text.replace("\n", "\r\n")])  # what a tty prints


def sleep(seconds: float) -> None:
    global NOW
    if CAST is None:
        time.sleep(seconds)
    else:
        NOW += seconds


def line(text: str = "", pause: float = 0.12) -> None:
    write(text + RESET + "\n")
    sleep(pause)


def banner(title: str, what: str, where: str) -> None:
    write("\x1b[2J\x1b[3J\x1b[H")
    line(f"{BADGE} nflow {RESET}  {BOLD}{WHITE}{title}{RESET}  {GRAY}{what}", 0.05)
    line(f"{DIM}{where}", 0.4)
    line()


def prompt(text: str, after: float = 0.5) -> None:
    write(f"{GRAY}> {WHITE}{BOLD}")
    for ch in text:
        write(ch)
        sleep(TYPE_DELAY)
    write(RESET + "\n")
    sleep(after)
    line()


def say(text: str, more: tuple[str, ...] = (), pause: float = 0.5) -> None:
    line(f"{WHITE}● {text}", 0.12)
    for extra in more:
        line(f"  {extra}", 0.12)
    sleep(pause)


def run(call: str, results: tuple[str, ...], wait: float = 0.8, dot: str = GREEN) -> None:
    """A tool or agent call: a spinner while it works, then the call and its result lines."""
    for i in range(max(1, round(wait / SPIN_STEP))):
        write(f"\r\x1b[2K{ORANGE}{SPIN_FRAMES[i % len(SPIN_FRAMES)]} {WHITE}{call}{RESET}")
        sleep(SPIN_STEP)
    write("\r\x1b[2K")
    line(f"{dot}● {WHITE}{call}", 0.08)
    for n, text in enumerate(results):
        lead = f"  {GRAY}└  {RESET}" if n == 0 else "     "
        line(lead + text, 0.1)


def agent(name: str, job: str) -> str:
    return f"{BOLD}{name}{RESET}{WHITE}({job})"


def ok(text: str) -> str:
    return f"{GREEN}{text}{RESET}"


def warn(text: str) -> str:
    return f"{YELLOW}{text}{RESET}"


def note(text: str, pause: float = 1.0) -> None:
    line(f"{DIM}{text}", pause)
    line()


W1_TREE = "~/.nflow/worktrees/shop-api/feat/PROJ-123-wishlist-api"
W2_TREE = "~/.nflow/worktrees/shop-web/feat/PROJ-123-wishlist-web"


def brainstorm() -> None:
    banner("Plan a ticket", "/nflow:brainstorm · no code until you approve the plan", "~/src/shop-api")
    prompt("/nflow:brainstorm PROJ-123 let customers save products to a wishlist")
    run(agent("Explore", "3 agents in parallel"),
        ("api: handlers, store, migrations · web: product page · tests: fixtures",), 1.2)
    run("AskUserQuestion",
        (f"Where is the wishlist kept?  {BLUE}→ On the server, per account{RESET}",
         f"How is the work split?       {BLUE}→ W1 shop-api + W2 shop-web, one PR each{RESET}"), 0.6)
    run("Write(~/.nflow/PROJ-123/prd.md)", (f"validate_prd: {ok('ok')}",), 0.5)
    run(agent("nflow:prd-reviewer", "review the draft prd"), (f"Verdict: {ok('PASS')}",), 1.2)
    line()
    say(f"{BOLD}Review:{RESET}{WHITE} PASS (attempt 1)",
        (f"{BOLD}Goal:{RESET} customers save products to a wishlist and see it on every device",
         f"{BOLD}Branches:{RESET} shop-api feat/PROJ-123-wishlist-api · shop-web feat/PROJ-123-wishlist-web",
         "Approve this plan? Reply approve, revise, or say what to change."), 0.8)
    line()
    prompt("approve")
    run(agent("nflow:planner", "cut the prd into tasks"), ("wrote T1, T2, T3 (shop-api) and T4, T5 (shop-web)",), 1.2)
    run("Bash(register.py PROJ-123)", ("5 tasks, 2 workspaces · waves: T1, T2, T4 → T3, T5",), 0.5)
    run("Bash(worktree.py PROJ-123)", (f"W1 {ok('created')} · W2 {ok('created')}",), 0.5)
    line()
    say("Plan approved and registered: ~/.nflow/PROJ-123/ (prd phase 1, 5 tasks, 2 workspaces)",
        ("Start one session per worktree with /nflow:build PROJ-123 <workspace>,",
         "or run /nflow:leader PROJ-123 to start and manage them all."), 2.0)


def build() -> None:
    banner("Build a workspace", "/nflow:build · engineers write, reviewers check, verify once", W1_TREE)
    prompt("/nflow:build PROJ-123 W1")
    run("Bash(claim.py PROJ-123 T1 T2)", ("T1, T2 in_progress (wave 1, in parallel)",), 0.4)
    run(agent("nflow:engineer", "T1 wishlist table and store"), ("4 files, tests added",), 1.0)
    run(agent("nflow:engineer", "T2 wishlist API spec"), ("2 files",), 0.5)
    run(agent("nflow:code-reviewer", "T1, T2 against their acceptance criteria"),
        (f"T1 {ok('PASS')} · T2 {ok('PASS')}",), 1.0)
    run("Bash(claim.py PROJ-123 T3)", ("T3 in_progress (wave 2)",), 0.4)
    run(agent("nflow:engineer", "T3 GET, POST, DELETE /wishlist handlers"), ("3 files, tests added",), 1.0)
    run(agent("nflow:code-reviewer", "T3"),
        (f"Verdict: {RED}FAIL{RESET} · AC-2: DELETE of a missing item must return 404",), 1.0, dot=RED)
    run(agent("nflow:engineer", "T3 redo 1 of 2"), ("1 file",), 0.7)
    run(agent("nflow:code-reviewer", "T3"), (f"Verdict: {ok('PASS')}",), 0.8)
    run("Bash(go test ./...)", (f"{ok('ok')}  shop-api/wishlist  0.41s · P1.verify.W1 done",), 0.8)
    line()
    prompt("/nflow:commit", 0.3)
    run("Bash(git commit)", ("feat(wishlist): add the wishlist API",), 0.5)
    line()
    prompt("/nflow:pr", 0.3)
    run("Bash(gh pr create)", (f"PR {BLUE}#42{RESET} opened: feat(wishlist): add the wishlist API",), 0.7)
    sleep(1.5)


def leader() -> None:
    banner("Run every workspace", "/nflow:leader · one background worker per workspace", "~/src/shop-api")
    prompt("/nflow:leader PROJ-123")
    run("Bash(start.py PROJ-123)",
        (f"W1 {ok('done')} (PR #42)",
         f"W2 {ok('started')} · claude attach 7f3c2a"), 0.7)
    run("Bash(wait.py PROJ-123)", ("W2: T4 done · T5 in_progress",), 1.4)
    line()
    prompt("also show the wishlist count on the header icon")
    say("That fits the prd: a follow-up task for W2.", pause=0.3)
    run('Bash(add.py PROJ-123 --workspace W2 --title "Wishlist count on the header icon")',
        ("T6 added (follow-up)",), 0.5)
    run("SendMessage(to: PROJ-123-W2)", ("delivered: run T6",), 0.5)
    run("Bash(wait.py PROJ-123)", ("W2: T5 done · T6 in_progress",), 1.2)
    line()
    prompt("make the wishlist shareable by link")
    say("That changes the prd's scope. Run /nflow:brainstorm PROJ-123 to plan it as a new phase.", pause=2.0)


def resume() -> None:
    banner("Pick up where you left off", "the key holds the state, not the chat",
           "~/src/shop-api · the next morning, a new session")
    note("(yesterday the laptop went to sleep: every session ended, the W2 worker was parked mid-task)")
    prompt("/nflow:leader PROJ-123")
    run(agent("Skill", "nflow:leader"),
        ("state from ~/.nflow/PROJ-123/",
         f"W1  done    T1 {ok('✓')} T2 {ok('✓')} T3 {ok('✓')}   PR #42",
         f"W2  parked  T4 {ok('✓')} T5 {ok('✓')} T6 in_progress"), 0.6)
    run("Bash(start.py PROJ-123)", (f"W2 {ok('respawned')} · claude attach 7f3c2a",), 0.7)
    run("SendMessage(to: PROJ-123-W2)", ("delivered: continue with T6",), 0.5)
    run("Bash(wait.py PROJ-123)", (f"W2: T6 done · P1.verify.W2 {ok('done')}",), 1.4)
    say("Every workspace is done. Run /nflow:commit and /nflow:pr in W2's worktree.", pause=1.0)
    line()
    line(f"{DIM}{W2_TREE}", 0.3)
    prompt("/nflow:commit", 0.3)
    run("Bash(git commit)", ("feat(wishlist): save products to a wishlist",), 0.5)
    line()
    prompt("/nflow:pr", 0.3)
    run("Bash(gh pr create)", (f"PR {BLUE}#43{RESET} opened: feat(wishlist): save products to a wishlist",), 0.7)
    sleep(1.5)


def clean() -> None:
    banner("Clean up", "/nflow:clean · removes only what holds no work", "~/src/shop-api")
    prompt("/nflow:clean PROJ-123")
    run("Bash(clean.py PROJ-123)",
        (f"W1  worker none     worktree {ok('removed')}  branch {ok('deleted')}",
         f"W2  worker {ok('stopped')}  worktree {warn('kept')}     branch {warn('kept')}"
         f"     {warn('uncommitted: 1 changed file')}"), 1.0, dot=YELLOW)
    say("W2 still holds uncommitted work, so its worktree and branch stay.",
        ("Commit and push it, then run /nflow:clean PROJ-123 again; a repeat run is safe.",), 1.2)
    line()
    line(f"{DIM}{W2_TREE}", 0.3)
    prompt("/nflow:commit", 0.3)
    run("Bash(git commit)", ("fix(wishlist): keep the count badge in sync",), 0.5)
    line()
    prompt("/nflow:pr", 0.3)
    run("Bash(git push)", (f"PR {BLUE}#43{RESET} updated",), 0.6)
    line()
    line(f"{DIM}~/src/shop-api", 0.3)
    prompt("/nflow:clean PROJ-123")
    run("Bash(clean.py PROJ-123)",
        ("W1  worktree missing (removed by the first run)",
         f"W2  worker none     worktree {ok('removed')}  branch {ok('deleted')}"), 1.0)
    say("Removed both worktrees, deleted both branches and the session records.",
        ("~/.nflow/PROJ-123/ keeps the prd, the tasks and the journal.",), 2.0)


SCENES = {"brainstorm": brainstorm, "build": build, "leader": leader, "resume": resume, "clean": clean}


def play(scene) -> None:
    write("\x1b[?25l")  # hide the cursor
    sleep(0.3)
    try:
        scene()
    finally:
        if CAST is None:
            write("\x1b[?25h")  # a real terminal gets its cursor back


def render(names: list[str]) -> int:
    global CAST, NOW
    if shutil.which("agg") is None:
        print("agg not found: install it from https://github.com/asciinema/agg", file=sys.stderr)
        return 1
    with tempfile.TemporaryDirectory() as tmp:
        for name in names:
            CAST, NOW = [], 0.0
            play(SCENES[name])
            cast = Path(tmp) / f"{name}.cast"
            with cast.open("w", encoding="utf-8") as out:
                out.write(json.dumps({"version": 2, "width": COLS, "height": ROWS}) + "\n")
                for event in CAST:
                    out.write(json.dumps(event, ensure_ascii=False) + "\n")
            gif = DOCS / f"demo-{name}.gif"
            subprocess.run(["agg", *AGG, "-q", str(cast), str(gif)], check=True)
            print(gif)
    return 0


def main(argv: list[str]) -> int:
    if len(argv) == 2 and argv[0] == "play" and argv[1] in SCENES:
        play(SCENES[argv[1]])
        return 0
    if argv[:1] == ["render"] and all(n in SCENES for n in argv[1:]):
        return render(argv[1:] or list(SCENES))
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
