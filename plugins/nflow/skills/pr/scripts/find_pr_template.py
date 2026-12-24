#!/usr/bin/env python3
"""Deterministically locate the repo's PR template, following GitHub's documented
lookup rules (docs.github.com "Creating a pull request template for your repository"):
  - a file named pull_request_template.md (any case) in .github/, the repo root, or docs/
  - or a PULL_REQUEST_TEMPLATE/ directory (any case) in those locations holding multiple templates
Prints the template path + full content, or NO_TEMPLATE_FOUND.
"""
import os
import subprocess
import sys

_WINDOWS = os.name == "nt"


def shown(path):
    """On Windows, print paths with '/': Bash drops the backslashes of a copied path."""
    return path.replace("\\", "/") if _WINDOWS else path


def repo_root():
    try:
        result = subprocess.run(["git", "rev-parse", "--show-toplevel"],
                                capture_output=True, text=True, encoding="utf-8", timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    if result.returncode != 0:
        return ""
    return result.stdout.rstrip("\n")


def search_dirs(root):
    # Search order mirrors GitHub's display precedence.
    dirs = [os.path.join(root, ".github"), root, os.path.join(root, "docs")]
    return [d for d in dirs if os.path.isdir(d)]


def find_child(directory, wanted, want_dir):
    for name in sorted(os.listdir(directory)):
        path = os.path.join(directory, name)
        is_match_type = os.path.isdir(path) if want_dir else os.path.isfile(path)
        if is_match_type and name.lower() == wanted.lower():
            return path
    return None


def write_file(path):
    # Raw bytes, like the cat this replaces: a template is copied, not re-encoded.
    sys.stdout.flush()
    with open(path, "rb") as f:
        sys.stdout.buffer.write(f.read())
    sys.stdout.buffer.flush()


def print_single(path):
    print("TEMPLATE_FOUND: " + shown(path))
    print("----- TEMPLATE CONTENT START -----")
    write_file(path)
    print("----- TEMPLATE CONTENT END -----")


def print_dir(template_dir):
    print("TEMPLATE_DIR_FOUND: " + shown(template_dir))
    for name in sorted(os.listdir(template_dir)):
        path = os.path.join(template_dir, name)
        if name.endswith(".md") and not name.startswith(".") and os.path.isfile(path):
            print("----- TEMPLATE: " + shown(path) + " -----")
            write_file(path)
    print("----- TEMPLATE DIR END -----")


def main():
    if _WINDOWS:
        # The ANSI code page of piped output cannot hold every character.
        for stream in (sys.stdout, sys.stderr):
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8", errors="backslashreplace", newline="\n")
    root = repo_root()
    if not root:
        print("NOT_A_GIT_REPO")
        return 0

    dirs = search_dirs(root)

    # Single-file template.
    for directory in dirs:
        found = find_child(directory, "pull_request_template.md", want_dir=False)
        if found:
            print_single(found)
            return 0

    # Multiple-template directory.
    for directory in dirs:
        found = find_child(directory, "PULL_REQUEST_TEMPLATE", want_dir=True)
        if found:
            print_dir(found)
            return 0

    print("NO_TEMPLATE_FOUND")
    return 0


if __name__ == "__main__":
    sys.exit(main())
