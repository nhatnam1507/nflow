#!/usr/bin/env python3
"""SessionEnd: release the session's role records (utils/roles.py), whichever key and role holds them.

A released record keeps its file with session, pid and pid_started cleared, so a later session can take
it again; this also ends the nflow mode of the session.
Hook JSON on stdin. An unexpected failure exits 1 with one stderr line.
"""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from utils import entry, roles


def handle(data):
    roles.release(data.get("session_id"))
    return None


if __name__ == "__main__":
    entry.hook(handle)
