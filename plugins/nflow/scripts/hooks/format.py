#!/usr/bin/env python3
"""PostToolUse Write|Edit: format a file with the command FORMATTERS lists for its suffix.

Hook JSON on stdin. Does nothing unless the session is in the nflow mode (it has a worker record,
utils/roles.py), the suffix is in FORMATTERS and its tool is installed. An unexpected failure exits 1 with one stderr line.
"""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import shutil
import subprocess

from utils import entry, keys

FORMATTERS = {".go": ["gofmt", "-w"]}


def handle(data):
    if keys.resolve(data.get("session_id")) is None:
        return None
    file_path = (data.get("tool_input") or {}).get("file_path") or ""
    command = FORMATTERS.get(pathlib.Path(file_path).suffix)
    if not command or not shutil.which(command[0]):
        return None
    subprocess.run([*command, file_path], capture_output=True, timeout=10)
    return None


if __name__ == "__main__":
    entry.hook(handle)
