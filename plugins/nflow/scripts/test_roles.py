"""Tests for utils/roles.py: the role records under <key>/sessions/.
Run from this directory: python3 -m unittest"""
import inspect
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

import journal_fixtures as jf
from test_filelock import fail_then
from utils import errors, filelock, identity, journal, paths, roles, workspaces
from utils.errors import NflowError

KEY = "KEY-1"
OTHER = "KEY-2"
WS = {"name": "W1", "repo": "repo", "branch": "feat/KEY-1-x", "base": "main"}


def gone_pid():
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    return p.pid


def live_me(session="s1", job=None):
    """The identity of this test process, which is alive."""
    return jf.me(session, os.getpid(), identity.process_started(os.getpid()), job)


def live_fields(session="s2"):
    return {"session": session, "pid": os.getpid(), "pid_started": identity.process_started(os.getpid())}


def minutes_ago(n):
    return (datetime.now().astimezone() - timedelta(minutes=n)).isoformat(timespec="seconds")


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        patcher = mock.patch.dict(os.environ, {"NFLOW_HOME": str(Path(self._tmp.name) / "home")})
        patcher.start()
        self.addCleanup(patcher.stop)

    def names(self, key):
        d = paths.key_dir(key) / "sessions"
        return sorted(p.name for p in d.iterdir()) if d.is_dir() else []

    def planned(self, key=KEY):
        jf.task(key, "T1", workspace=WS)


class FilesTests(Base):
    def test_file_names(self):
        roles.take(KEY, "leader", "leader", None, jf.me("s1"), "/w")
        roles.take(KEY, "worker", "brainstorm", None, jf.me("s2"), "/w")
        roles.take(KEY, "worker", "build", "W1", jf.me("s3"), "/w")
        self.assertEqual(["leader.json", "worker-W1.json", "worker.json"], self.names(KEY))
        self.assertEqual(("leader", "leader", None), tuple(roles.load(KEY, "leader")[k] for k in ("role", "skill", "workspace")))
        self.assertEqual(("worker", "brainstorm", None), tuple(roles.load(KEY, "worker")[k] for k in ("role", "skill", "workspace")))
        self.assertEqual(("worker", "build", "W1"), tuple(roles.load(KEY, "worker", "W1")[k] for k in ("role", "skill", "workspace")))

    def test_foreign_files_are_ignored_and_kept(self):
        marker = paths.key_dir(KEY) / "sessions" / "abc.json"
        marker.parent.mkdir(parents=True)
        marker.write_text(json.dumps({"v": 1, "skill": "build", "cwd": "/w", "started": "2026-11-18T10:00:00+09:00"}),
                          encoding="utf-8")
        old_leader = paths.key_dir(KEY) / "leader.json"
        old_text = json.dumps({"v": 1, "session": "abc", "pid": None, "cwd": "/w",
                               "started": "2026-11-18T10:00:00+09:00", "stopped": []})
        old_leader.write_text(old_text, encoding="utf-8")
        self.assertEqual([], roles.list(KEY))
        self.assertEqual([], roles.scan())
        self.assertIsNone(roles.mode("abc"))
        self.assertEqual([], roles.led("abc"))
        self.assertIsNone(roles.load(KEY, "leader"))
        roles.take(KEY, "leader", "leader", None, jf.me("abc"), "/w")
        self.assertTrue(marker.is_file())
        self.assertEqual(old_text, old_leader.read_text(encoding="utf-8"))
        self.assertEqual(2, roles.drop_all(KEY))  # the marker and the new sessions/leader.json
        self.assertFalse(marker.exists())
        self.assertEqual(old_text, old_leader.read_text(encoding="utf-8"))

    def test_drop_all_removes_the_marker(self):
        marker = paths.key_dir(KEY) / "sessions" / "abc.json"
        marker.parent.mkdir(parents=True)
        marker.write_text("junk", encoding="utf-8")
        self.assertEqual(1, roles.drop_all(KEY))
        self.assertFalse(marker.exists())


class LoadTests(Base):
    def test_bad_shapes_load_none_and_stay(self):
        good = jf.role_record(KEY, "worker", "build", "W1")
        p = roles.path(KEY, "worker", "W1")
        self.assertEqual(good, roles.load(KEY, "worker", "W1"))
        bad = {
            "v 1": {"v": 1}, "role": {"role": "x"}, "skill": {"skill": "x"}, "pid True": {"pid": True},
            "pid str": {"pid": "1"}, "started": {"started": "no"}, "started int": {"started": 5},
            "stopped": {"stopped": "no"}, "name int": {"name": 5}, "session int": {"session": 5},
            "cwd": {"cwd": None}, "woken str": {"woken_for": "x"},
            "woken tasks": {"woken_for": {"tasks": {"T1": 1}, "uncommitted": False}},
            "woken uncommitted": {"woken_for": {"tasks": {}, "uncommitted": "no"}},
            "other workspace": {"workspace": "W2"}, "other role": {"role": "leader", "skill": "leader"},
        }
        for label, change in bad.items():
            with self.subTest(label):
                p.write_text(json.dumps({**good, **change}), encoding="utf-8")
                self.assertIsNone(roles.load(KEY, "worker", "W1"))
                self.assertTrue(p.is_file())
        for label, text in {"not json": "{", "list": "[]"}.items():
            with self.subTest(label):
                p.write_text(text, encoding="utf-8")
                self.assertIsNone(roles.load(KEY, "worker", "W1"))
                self.assertEqual(text, p.read_text(encoding="utf-8"))

    def test_missing_key_loads_none_and_stays(self):
        good = jf.role_record(KEY, "worker", "build", "W1")
        p = roles.path(KEY, "worker", "W1")
        for field in roles.FIELDS:
            with self.subTest(field):
                text = json.dumps({k: v for k, v in good.items() if k != field})
                p.write_text(text, encoding="utf-8")
                self.assertIsNone(roles.load(KEY, "worker", "W1"))
                self.assertEqual(text, p.read_text(encoding="utf-8"))

    def test_scan_and_mode_skip_a_record_with_a_missing_key(self):
        jf.role_record(KEY, "worker", "build", "W1", session="s1")
        good = jf.role_record(OTHER, "worker", "build", "W1", session="s1")
        for field in roles.FIELDS:
            with self.subTest(field):
                roles.path(OTHER, "worker", "W1").write_text(
                    json.dumps({k: v for k, v in good.items() if k != field}), encoding="utf-8")
                self.assertEqual([(KEY, "worker")], [(k, r["role"]) for k, r in roles.scan()])
                self.assertEqual(KEY, roles.mode("s1")[0])
                self.assertEqual([], roles.led("s1"))

    def test_good_woken_for_loads(self):
        woken = {"tasks": {"T1": "done"}, "uncommitted": True}
        jf.role_record(KEY, woken_for=woken)
        self.assertEqual(woken, roles.load(KEY, "worker", "W1")["woken_for"])


class TakeTests(Base):
    def test_one_record_per_session(self):
        jf.enter_mode(KEY, "s1", "brainstorm")
        jf.enter_mode(KEY, "s2", "build")
        roles.take(OTHER, "worker", "build", "W1", jf.me("s1"), "/w")
        self.assertEqual(["worker-W1.json"], self.names(KEY))
        self.assertEqual("s2", roles.load(KEY, "worker", "W1")["session"])
        self.assertEqual(["worker-W1.json"], self.names(OTHER))
        self.assertIsNone(roles.load(KEY, "worker"))

    def test_take_returns_the_written_record(self):
        record = roles.take(KEY, "worker", "build", "W1", jf.me("s1", 5, "t", "job"), Path("/x"))
        self.assertEqual(record, roles.load(KEY, "worker", "W1"))
        self.assertEqual((2, "job", 5, "t", str(Path("/x")), False, None, None),
                         (record["v"], record["id"], record["pid"], record["pid_started"], record["cwd"],
                          record["stopped"], record["woken_for"], record["name"]))

    def test_invalid_pairs_raise(self):
        valid = {("leader", "leader", None), ("worker", "brainstorm", None), ("worker", "build", "W1")}
        for role in ("leader", "worker", "x"):
            for skill in ("leader", "brainstorm", "build", "x"):
                for ws in (None, "W1"):
                    if (role, skill, ws) in valid:
                        continue
                    with self.subTest(role=role, skill=skill, ws=ws):
                        with self.assertRaises(NflowError) as cm:
                            roles.take(KEY, role, skill, ws, jf.me("s1"), "/w")
                        self.assertEqual("invalid_argument", cm.exception.code)
        for session in (None, "", "../x", 5):
            with self.subTest(session=session):
                with self.assertRaises(NflowError) as cm:
                    roles.take(KEY, "worker", "brainstorm", None, jf.me(session), "/w")
                self.assertEqual("invalid_argument", cm.exception.code)
        self.assertEqual([], self.names(KEY))

    def test_refusal_keeps_old_record(self):
        jf.enter_mode(KEY, "s1", "brainstorm")
        jf.role_record(OTHER, "leader", "leader", **live_fields("s2"))
        with self.assertRaises(NflowError) as cm:
            roles.take(OTHER, "leader", "leader", None, jf.me("s1"), "/w")
        self.assertEqual("leader_held", cm.exception.code)
        self.assertEqual("s1", roles.load(KEY, "worker")["session"])
        self.assertEqual("s2", roles.load(OTHER, "leader")["session"])

    def test_brainstorm_build_leader_leave_one_file(self):
        roles.take(KEY, "worker", "brainstorm", None, jf.me("s1"), "/w")
        roles.take(OTHER, "worker", "build", "W1", jf.me("s1"), "/w")
        roles.take(KEY, "leader", "leader", None, jf.me("s1"), "/w")
        self.assertEqual(["leader.json"], self.names(KEY))
        self.assertEqual([], self.names(OTHER))
        self.assertEqual([(KEY, "s1")], [(k, r["session"]) for k, r in roles.scan()])

    def test_write_is_whole(self):
        roles.take(KEY, "worker", "build", "W1", jf.me("s1"), "/w")
        self.assertEqual(["worker-W1.json"], self.names(KEY))
        self.assertIn("filelock.replace_with_retry", inspect.getsource(roles))
        self.assertIn("os.replace", inspect.getsource(filelock))


class HolderTests(Base):
    def test_live_holder_refuses(self):
        jf.role_record(KEY, "leader", "leader", **live_fields("s2"))
        jf.role_record(KEY, "worker", "build", "W1", **live_fields("s2"))
        with self.assertRaises(NflowError) as cm:
            roles.take(KEY, "leader", "leader", None, jf.me("s1"), "/w")
        self.assertEqual("leader_held", cm.exception.code)
        self.assertEqual(f"key {KEY} is led by session s2 (pid {os.getpid()}, cwd /w)", cm.exception.message)
        with self.assertRaises(NflowError) as cm:
            roles.take(KEY, "worker", "build", "W1", jf.me("s1"), "/w")
        self.assertEqual("worker_held", cm.exception.code)
        self.assertEqual(f"workspace W1 of {KEY} is worked by session s2 (pid {os.getpid()}, cwd /w)",
                         cm.exception.message)

    def test_dead_holder_is_replaced_and_worker_keeps_stopped(self):
        jf.role_record(KEY, "worker", "build", "W1", session="s2", pid=gone_pid(), stopped=True, name="n")
        record = roles.take(KEY, "worker", "build", "W1", jf.me("s1"), "/w")
        self.assertEqual(("s1", True, None), (record["session"], record["stopped"], record["name"]))

    def test_leader_record_without_pid_is_replaceable(self):
        jf.role_record(KEY, "leader", "leader", session="s2")
        record = roles.take(KEY, "leader", "leader", None, jf.me("s1"), "/w")
        self.assertEqual(("s1", False), (record["session"], record["stopped"]))

    def test_brainstorm_replaces_a_live_holder_and_keeps_stopped(self):
        jf.role_record(KEY, "worker", "brainstorm", stopped=True, **live_fields("s2"))
        record = roles.take(KEY, "worker", "brainstorm", None, jf.me("s1"), "/w")
        self.assertEqual(("s1", True), (record["session"], record["stopped"]))

    def test_leader_replacement_has_stopped_false(self):
        jf.role_record(KEY, "leader", "leader", session="s2", stopped=True)
        self.assertFalse(roles.take(KEY, "leader", "leader", None, jf.me("s1"), "/w")["stopped"])


class OwnTests(Base):
    def test_is_own(self):
        record = jf.role_record(KEY, session="s1", id="j1", pid=7, pid_started="t")
        for label, me, expected in (
                ("session", jf.me("s1"), True), ("id", jf.me("s2", job="j1"), True),
                ("pid", jf.me("s2", 7, "t"), True), ("pid only", jf.me("s2", 7, "u"), False),
                ("other", jf.me("s2", 8, "t", "j2"), False)):
            with self.subTest(label):
                self.assertEqual(expected, roles.is_own(record, me))

    def test_none_never_equals_none(self):
        record = jf.role_record(KEY, session=None, id=None, pid=None, pid_started=None)
        self.assertFalse(roles.is_own(record, jf.me(None)))
        self.assertFalse(roles.is_own({**record, "pid": 7}, jf.me("s2", 7, None)))

    def test_adopt_keeps_fields(self):
        woken = {"tasks": {"T1": "x"}, "uncommitted": False}
        for label, me in (("session", jf.me("s1", 9, "t9", "j9")), ("id", jf.me("s2", 9, "t9", "j1")),
                          ("pid", jf.me("s2", 7, "t", "j9"))):
            with self.subTest(label):
                jf.role_record(KEY, session="s1", id="j1", pid=7, pid_started="t", name="n", stopped=True,
                               woken_for=woken)
                record = roles.take(KEY, "worker", "build", "W1", me, "/new")
                self.assertEqual(("n", True, woken, "2026-11-18T10:00:00+09:00", "j1", me["session"], me["pid"],
                                  me["pid_started"], "/new"),
                                 (record["name"], record["stopped"], record["woken_for"], record["started"],
                                  record["id"], record["session"], record["pid"], record["pid_started"],
                                  record["cwd"]))

    def test_null_id_is_filled_from_job(self):
        jf.role_record(KEY, session="s1", id=None)
        self.assertEqual("j9", roles.take(KEY, "worker", "build", "W1", jf.me("s1", job="j9"), "/w")["id"])

    def test_null_id_is_not_matched_by_id(self):
        jf.role_record(KEY, id=None, **live_fields("s2"))
        with self.assertRaises(NflowError) as cm:
            roles.take(KEY, "worker", "build", "W1", jf.me("s1", job=None), "/w")
        self.assertEqual("worker_held", cm.exception.code)

    def test_new_record_defaults(self):
        record = roles.take(KEY, "worker", "build", "W1", jf.me("s1", job="j1"), "/w")
        self.assertEqual(("j1", None, None), (record["id"], record["name"], record["woken_for"]))
        datetime.fromisoformat(record["started"])


class LaunchedTests(Base):
    def test_creates_the_record(self):
        self.planned()
        self.assertTrue(roles.launched(KEY, "W1", "j1", "n1"))
        record = roles.load(KEY, "worker", "W1")
        self.assertEqual(
            {"v": 2, "role": "worker", "skill": "build", "workspace": "W1", "name": "n1", "id": "j1",
             "session": None, "pid": None, "pid_started": None,
             "cwd": str(workspaces.worktree_path("repo", "feat/KEY-1-x")), "started": record["started"],
             "stopped": False, "woken_for": None}, record)

    def test_unknown_workspace_raises(self):
        self.planned()
        with self.assertRaises(NflowError) as cm:
            roles.launched(KEY, "W9", "j1", "n1")
        self.assertEqual("unknown_workspace", cm.exception.code)
        self.assertIsNone(roles.load(KEY, "worker", "W9"))

    def test_same_id_fills_only_name(self):
        self.planned()
        jf.role_record(KEY, id="j1", session="s2", pid=7, pid_started="t")
        before = roles.load(KEY, "worker", "W1")
        self.assertTrue(roles.launched(KEY, "W1", "j1", "n1"))
        self.assertEqual({**before, "name": "n1"}, roles.load(KEY, "worker", "W1"))
        self.assertTrue(roles.launched(KEY, "W1", "j1", "n2"))
        self.assertEqual("n1", roles.load(KEY, "worker", "W1")["name"])

    def test_other_live_holder_changes_nothing(self):
        self.planned()
        jf.role_record(KEY, id="j0", name="n0", **live_fields("s2"))
        before = roles.load(KEY, "worker", "W1")
        self.assertFalse(roles.launched(KEY, "W1", "j1", "n1"))
        self.assertEqual(before, roles.load(KEY, "worker", "W1"))

    def test_dead_holder_is_replaced_keeping_stopped(self):
        self.planned()
        for old_id in ("j0", None):
            with self.subTest(old_id=old_id):
                jf.role_record(KEY, id=old_id, session="s2", pid=gone_pid(), stopped=True)
                self.assertTrue(roles.launched(KEY, "W1", "j1", "n1"))
                record = roles.load(KEY, "worker", "W1")
                self.assertEqual(("j1", "n1", None, True), (record["id"], record["name"], record["session"],
                                                           record["stopped"]))

    def test_worker_adopts_launched_record(self):
        self.planned()
        roles.launched(KEY, "W1", "j1", "n1")
        record = roles.take(KEY, "worker", "build", "W1", jf.me("s1", 5, "t", "j1"), "/w")
        self.assertEqual(("j1", "n1", "s1", 5), (record["id"], record["name"], record["session"], record["pid"]))

    def test_launched_after_take(self):
        self.planned()
        roles.take(KEY, "worker", "build", "W1", jf.me("s1", 5, "t", "j1"), "/w")
        self.assertTrue(roles.launched(KEY, "W1", "j1", "n1"))
        record = roles.load(KEY, "worker", "W1")
        self.assertEqual(("s1", 5, "t", "n1"), (record["session"], record["pid"], record["pid_started"], record["name"]))

    def test_starting_worker_counts_alive(self):
        jf.role_record(KEY, id="j1", session=None, started=roles._now())
        with self.assertRaises(NflowError) as cm:
            roles.take(KEY, "worker", "build", "W1", jf.me("s2", job="j2"), "/w")
        self.assertEqual("worker_held", cm.exception.code)
        jf.role_record(KEY, id="j1", session=None, started=minutes_ago(2))
        self.assertEqual("s2", roles.take(KEY, "worker", "build", "W1", jf.me("s2", job="j2"), "/w")["session"])


class ReadTests(Base):
    def test_list_is_sorted_by_file_name(self):
        jf.role_record(KEY, "worker", "brainstorm")
        jf.role_record(KEY, "worker", "build", "W2")
        jf.role_record(KEY, "leader", "leader")
        jf.role_record(KEY, "worker", "build", "W1")
        (paths.key_dir(KEY) / "sessions" / "worker-W3.json").write_text("junk", encoding="utf-8")
        self.assertEqual([("leader", None), ("worker", "W1"), ("worker", "W2"), ("worker", None)],
                         [(r["role"], r["workspace"]) for r in roles.list(KEY)])

    def test_scan_skips_reserved_and_invalid_dirs(self):
        jf.role_record(OTHER, "leader", "leader")
        jf.role_record(KEY, "worker", "build", "W1")
        jf.role_record(KEY, "leader", "leader")
        text = (paths.key_dir(KEY) / "sessions" / "leader.json").read_text(encoding="utf-8")
        for name in ("worktrees", "bad key"):
            d = paths.home() / name / "sessions"
            d.mkdir(parents=True)
            (d / "leader.json").write_text(text, encoding="utf-8")
        self.assertEqual([(KEY, "leader"), (KEY, "worker"), (OTHER, "leader")],
                         [(k, r["role"]) for k, r in roles.scan()])

    def test_scan_without_home(self):
        self.assertEqual([], roles.scan())

    def test_mode(self):
        jf.role_record(KEY, "worker", "build", "W1", session="s1")
        jf.role_record(OTHER, "leader", "leader", session="s2")
        key, record = roles.mode("s1")
        self.assertEqual((KEY, "W1"), (key, record["workspace"]))
        for session in ("s2", "s9", None, "", "../x"):
            with self.subTest(session=session):
                self.assertIsNone(roles.mode(session))

    def test_mode_picks_latest_started_then_smaller_key(self):
        jf.role_record("KEY-3", "worker", "build", "W1", session="s1", started="2026-11-18T10:00:00+09:00")
        jf.role_record(OTHER, "worker", "build", "W1", session="s1", started="2026-11-18T11:00:00+09:00")
        jf.role_record("KEY-0", "worker", "build", "W1", session="s1", started="2026-11-18T11:00:00+09:00")
        self.assertEqual("KEY-0", roles.mode("s1")[0])

    def test_led(self):
        jf.role_record(OTHER, "leader", "leader", session="s1")
        jf.role_record(KEY, "leader", "leader", session="s1")
        jf.role_record("KEY-3", "worker", "build", "W1", session="s1")
        self.assertEqual([KEY, OTHER], roles.led("s1"))
        self.assertEqual([], roles.led("../x"))
        self.assertEqual([], roles.led(None))


class RetakeTests(Base):
    def test_drifted_ps_text_of_the_same_process(self):
        record = jf.role_record(KEY, session="s1", pid=7, pid_started="Wed Dec 23 14:32:34 2026")
        me = jf.me("s2", 7, "ticks:boot-a:500")
        with mock.patch.object(identity, "_wall_clock", return_value=1798036357):  # 14:32:37
            self.assertTrue(roles.is_own(record, me))
            key, taken = roles.retake(me)
        self.assertEqual((KEY, "s2", "ticks:boot-a:500"), (key, taken["session"], taken["pid_started"]))

    def test_by_job_id_keeps_other_fields(self):
        before = jf.role_record(KEY, id="j1", session="old", name="n", stopped=True, pid=3, pid_started="x")
        result = roles.retake(jf.me("s1", 9, "t9", "j1"))
        self.assertEqual({**before, "session": "s1", "pid": 9, "pid_started": "t9"}, result[1])
        self.assertEqual(KEY, result[0])
        self.assertEqual(result[1], roles.load(KEY, "worker", "W1"))

    def test_by_pid_and_start(self):
        jf.role_record(KEY, "leader", "leader", session="old", pid=3, pid_started="x")
        key, record = roles.retake(jf.me("s1", 3, "x"))
        self.assertEqual((KEY, "s1"), (key, record["session"]))

    def test_pid_without_start_does_not_match(self):
        jf.role_record(KEY, session="old", pid=3, pid_started=None)
        self.assertIsNone(roles.retake(jf.me("s1", 3, None)))

    def test_zero_or_two_matches_change_nothing(self):
        jf.role_record(KEY, "worker", "build", "W1", id="j1", session="old")
        self.assertIsNone(roles.retake(jf.me("s1", job="other")))
        jf.role_record(OTHER, "worker", "build", "W1", id="j1", session="old")
        self.assertIsNone(roles.retake(jf.me("s1", job="j1")))
        self.assertEqual("old", roles.load(KEY, "worker", "W1")["session"])
        self.assertEqual("old", roles.load(OTHER, "worker", "W1")["session"])


class LeaderTests(Base):
    def test_require_leader_own(self):
        jf.role_record(KEY, "leader", "leader", session="s1")
        self.assertEqual("s1", roles.require_leader(KEY, jf.me("s1"))["session"])

    def test_require_leader_own_session_writes_nothing(self):
        jf.role_record(KEY, "leader", "leader", session="s1")
        p = roles.path(KEY, "leader")
        before = (p.read_text(encoding="utf-8"), p.stat().st_mtime_ns)
        roles.require_leader(KEY, jf.me("s1"))
        self.assertEqual(before, (p.read_text(encoding="utf-8"), p.stat().st_mtime_ns))

    def test_require_leader_updates_session_of_own_record(self):
        before = jf.role_record(KEY, "leader", "leader", session="old", id="bgL", pid=3, pid_started="x")
        result = roles.require_leader(KEY, jf.me("new", 9, "t9", "bgL"))
        expected = {**before, "session": "new", "pid": 9, "pid_started": "t9"}
        self.assertEqual(expected, result)
        self.assertEqual(expected, roles.load(KEY, "leader"))

    def test_require_leader_updates_session_of_own_record_by_pid(self):
        before = jf.role_record(KEY, "leader", "leader", session="old", id=None, pid=3, pid_started="x")
        result = roles.require_leader(KEY, jf.me("new", 3, "x"))
        self.assertEqual({**before, "session": "new"}, result)
        self.assertEqual(result, roles.load(KEY, "leader"))

    def test_require_leader_refuses_with_hint(self):
        jf.role_record(KEY, "leader", "leader", session="s2")
        with self.assertRaises(NflowError) as cm:
            roles.require_leader(KEY, jf.me("s1"))
        self.assertEqual("not_leader", cm.exception.code)
        self.assertEqual("session s1 does not lead key KEY-1", cm.exception.message)
        self.assertEqual("run /nflow:leader KEY-1", cm.exception.hint)
        with self.assertRaises(NflowError):
            roles.require_leader(OTHER, jf.me("s1"))

    def test_is_leader_writes_nothing(self):
        self.assertFalse(roles.is_leader(KEY, jf.me("s1")))
        self.assertFalse((paths.home() / KEY).exists())
        jf.role_record(KEY, "leader", "leader", session="old", id="j1")
        self.assertTrue(roles.is_leader(KEY, jf.me("s1", job="j1")))
        self.assertFalse(roles.is_leader(KEY, jf.me("s1")))
        self.assertEqual("old", roles.load(KEY, "leader")["session"])


class ReleaseTests(Base):
    def test_clears_the_session_and_keeps_files(self):
        jf.role_record(KEY, "leader", "leader", session="s1", pid=3, pid_started="x", id="j1", name="n")
        jf.role_record(OTHER, "worker", "build", "W1", session="s1", stopped=True)
        jf.role_record("KEY-3", "worker", "build", "W1", session="s2")
        self.assertEqual([KEY, OTHER], roles.release("s1"))
        leader = roles.load(KEY, "leader")
        self.assertEqual((None, None, None, "j1", "n"),
                         (leader["session"], leader["pid"], leader["pid_started"], leader["id"], leader["name"]))
        self.assertEqual((None, True), (roles.load(OTHER, "worker", "W1")["session"],
                                        roles.load(OTHER, "worker", "W1")["stopped"]))
        self.assertEqual("s2", roles.load("KEY-3", "worker", "W1")["session"])
        self.assertIsNone(roles.mode("s1"))
        self.assertEqual([], roles.release("s1"))

    def test_invalid_id(self):
        jf.role_record(KEY, session="s1")
        for session in (None, "", "../x"):
            self.assertEqual([], roles.release(session))
        self.assertEqual("s1", roles.load(KEY, "worker", "W1")["session"])


class UpdateDropTests(Base):
    def test_update(self):
        jf.role_record(KEY, name="n")
        woken = {"tasks": {"T1": "x"}, "uncommitted": True}
        record = roles.update(KEY, "W1", stopped=True, woken_for=woken, started="2026-11-19T10:00:00+09:00")
        self.assertEqual((True, woken, "2026-11-19T10:00:00+09:00", "n"),
                         (record["stopped"], record["woken_for"], record["started"], record["name"]))
        self.assertEqual(record, roles.load(KEY, "worker", "W1"))

    def test_update_refuses_other_fields_and_bad_values(self):
        jf.role_record(KEY)
        for fields in ({"name": "x"}, {"session": "s2"}, {"stopped": "no"}, {"started": "no"}):
            with self.subTest(fields=fields), self.assertRaises(NflowError) as cm:
                roles.update(KEY, "W1", **fields)
            self.assertEqual("invalid_argument", cm.exception.code)
        self.assertFalse(roles.load(KEY, "worker", "W1")["stopped"])

    def test_update_without_record(self):
        self.assertIsNone(roles.update(KEY, "W1", stopped=True))
        self.assertFalse((paths.home() / KEY / "sessions").exists())

    def test_drop(self):
        jf.role_record(KEY, "worker", "build", "W1")
        jf.role_record(KEY, "leader", "leader")
        self.assertEqual(1, roles.drop(KEY, "worker", "W1"))
        self.assertEqual(0, roles.drop(KEY, "worker", "W1"))
        self.assertEqual(["leader.json"], self.names(KEY))

    def test_drop_all(self):
        jf.role_record(KEY, "worker", "build", "W1")
        jf.role_record(KEY, "leader", "leader")
        (paths.key_dir(KEY) / "sessions" / "junk.json").write_text("{", encoding="utf-8")
        self.assertEqual(3, roles.drop_all(KEY))
        self.assertEqual([], self.names(KEY))
        self.assertEqual(0, roles.drop_all(OTHER))


class LockTests(Base):
    def test_old_key_removal_waits_for_its_lock(self):
        jf.enter_mode(KEY, "s1", "brainstorm")
        held, release, done = threading.Event(), threading.Event(), threading.Event()

        def hold():
            with journal.locked(KEY):
                held.set()
                release.wait(10)

        def move():
            roles.take(OTHER, "worker", "brainstorm", None, jf.me("s1"), "/w")
            done.set()

        holder = threading.Thread(target=hold)
        holder.start()
        self.assertTrue(held.wait(5))
        mover = threading.Thread(target=move)
        mover.start()
        new = roles.path(OTHER, "worker")
        deadline = time.time() + 5
        while not new.is_file() and time.time() < deadline:
            time.sleep(0.01)
        self.assertTrue(new.is_file())
        time.sleep(0.1)
        self.assertFalse(done.is_set())
        self.assertTrue(roles.path(KEY, "worker").is_file())
        release.set()
        holder.join(5)
        mover.join(5)
        self.assertTrue(done.is_set())
        self.assertFalse(roles.path(KEY, "worker").exists())


class RetryTests(Base):
    """A record file another process holds open on Windows."""

    def setUp(self):
        super().setUp()
        self.record = jf.role_record(KEY)
        self.path = roles.path(KEY, "worker", "W1")
        self.patch(filelock.time, "sleep")

    def patch(self, target, name, *args, **kwargs):
        patcher = mock.patch.object(target, name, *args, **kwargs)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def windows(self, value=True):
        self.patch(filelock, "_WINDOWS", value)

    def test_write_succeeds_after_two_failures(self):
        self.windows()
        self.patch(filelock.os, "replace", side_effect=fail_then(os.replace, 2))
        roles._write(self.path, {**self.record, "name": "n"})
        self.assertEqual("n", roles._read(self.path)["name"])

    def test_write_gives_up_after_ten_attempts(self):
        self.windows()
        replace = self.patch(filelock.os, "replace", side_effect=PermissionError)
        with self.assertRaises(PermissionError):
            roles._write(self.path, self.record)
        self.assertEqual(10, replace.call_count)

    def test_read_succeeds_after_two_failures(self):
        self.windows()
        self.patch(Path, "read_text", autospec=True, side_effect=fail_then(Path.read_text, 2))
        self.assertEqual(self.record, roles._read(self.path))

    def test_read_gives_no_record_after_ten_attempts(self):
        self.windows()
        read = self.patch(Path, "read_text", autospec=True, side_effect=PermissionError)
        self.assertIsNone(roles._read(self.path))
        self.assertEqual(10, read.call_count)

    def test_posix_read_is_one_attempt(self):
        self.windows(False)
        read = self.patch(Path, "read_text", autospec=True, side_effect=PermissionError)
        self.assertIsNone(roles._read(self.path))
        self.assertEqual(1, read.call_count)


class FixtureTests(Base):
    def test_codes_and_fixtures(self):
        self.assertIn("worker_held", errors.CODES)
        self.assertEqual({"session": "s1", "pid": None, "pid_started": None, "job": None}, jf.me())
        record = jf.role_record(KEY, "leader", "leader", workspace="W1", name="n")
        self.assertEqual((None, "n", "s1", "/w", False), (record["workspace"], record["name"], record["session"],
                                                         record["cwd"], record["stopped"]))
        self.assertEqual(record, roles.load(KEY, "leader"))
        self.assertIsNone(jf.role_record(KEY, "worker", "brainstorm")["workspace"])
        self.assertTrue(roles.path(KEY, "worker").is_file())
        self.assertEqual("W1", jf.role_record(KEY)["workspace"])
        self.assertEqual("W1", jf.enter_mode(OTHER, "s5")["workspace"])
        self.assertIsNone(jf.enter_mode(OTHER, "s6", "brainstorm")["workspace"])
        self.assertEqual("W2", jf.enter_mode(OTHER, "s7", workspace="W2")["workspace"])


if __name__ == "__main__":
    unittest.main()
