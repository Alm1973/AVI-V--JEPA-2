"""Milestone 6 (2026-11-10): V's memory is backed up, verified, and proven to restore."""
import json
import os
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from avi_bot import backup  # noqa: E402


def make_db(path, rows=5):
    con = sqlite3.connect(path)
    con.execute("pragma journal_mode=wal")
    con.execute("create table events (ts real, kind text)")
    con.execute("create table beliefs (key text primary key, value text)")
    con.executemany("insert into events values (?, ?)", [(i, "k") for i in range(rows)])
    con.execute("insert into beliefs values ('colour', 'green')")
    con.commit()
    return con          # left open: the WAL isn't checkpointed, like the live mind


class Backups(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.src = self.dir / "mind.db"
        self.out = self.dir / "backups"

    def test_a_live_wal_database_is_copied_whole_and_verified(self):
        con = make_db(self.src, rows=50)
        m = backup.snapshot(self.src, self.out)
        con.close()
        self.assertEqual(m["rows"], {"beliefs": 1, "events": 50})
        self.assertEqual(m["integrity"], "ok")
        self.assertEqual(backup.verify(self.out / m["file"])["sha256"], m["sha256"])
        self.assertFalse(list(self.out.glob("*.part")))

    def test_every_connection_it_opens_is_closed(self):
        # Windows can't rename an open file: an unclosed connection broke the first
        # real backup on the MSI (2026-11-10).
        make_db(self.src).close()
        real, opened = sqlite3.connect, []

        def tracking(*a, **k):
            con = real(*a, **k)
            opened.append(con)
            return con
        backup.sqlite3.connect = tracking
        try:
            m = backup.snapshot(self.src, self.out)
            backup.restore_test(self.out / m["file"])
        finally:
            backup.sqlite3.connect = real
        for con in opened:
            with self.assertRaises(sqlite3.ProgrammingError):   # closed
                con.execute("select 1")

    def test_a_restore_test_reopens_and_matches(self):
        make_db(self.src).close()
        m = backup.snapshot(self.src, self.out)
        r = backup.restore_test(self.out / m["file"])
        self.assertEqual(r, {"file": m["file"], "tables": 2, "rows": 6, "ok": True})

    def test_a_changed_backup_is_caught(self):
        make_db(self.src).close()
        m = backup.snapshot(self.src, self.out)
        with open(self.out / m["file"], "r+b") as f:
            f.seek(200); f.write(b"\x00garbage\x00")
        with self.assertRaises(backup.BackupError):
            backup.verify(self.out / m["file"])
        with self.assertRaises(backup.BackupError):
            backup.restore_test(self.out / m["file"])

    def test_a_missing_source_fails_loudly_and_leaves_nothing(self):
        with self.assertRaises(backup.BackupError):
            backup.snapshot(self.dir / "nope.db", self.out)
        self.assertFalse(self.out.exists() and list(self.out.iterdir()))

    def test_prune_keeps_recent_daily_weekly_and_labelled(self):
        make_db(self.src).close()
        now = time.time()
        made = []
        for hours in range(0, 24 * 40, 6):                # every 6 h for 40 days
            m = backup.snapshot(self.src, self.out, clock=lambda h=hours: now - h * 3600)
            made.append(m["file"])
        pre = backup.snapshot(self.src, self.out, label="before-migration",
                              clock=lambda: now - 39 * 86400)
        removed = backup.prune(self.out, "mind", now=now)
        left = {p.name for p in self.out.glob("mind-*.db")}
        self.assertIn(pre["file"], left)                  # labelled: never pruned
        self.assertIn(made[0], left)                      # newest
        self.assertLessEqual(len(left), 4 + 7 + 5 + 1)
        self.assertGreater(len(removed), 100)
        for f in left:                                    # nothing kept is broken
            backup.verify(self.out / f)


class WatchdogBackups(unittest.TestCase):
    def test_due_backup_then_restore_test_then_quiet(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "assistant"))
        os.environ.setdefault("USERPROFILE", tempfile.mkdtemp())   # it's a Windows script
        import watchdog
        d = Path(tempfile.mkdtemp())
        home, remote = d / "home", d / "remote"
        home.mkdir(); remote.mkdir()
        make_db(home / "mind.db").close()
        saved = (watchdog.home, watchdog.REMOTE, watchdog.log)
        logs = []
        watchdog.home, watchdog.REMOTE, watchdog.log = (lambda: home), remote, logs.append
        try:
            state = {}
            watchdog.back_up(state, now=1e9)
            st = json.loads((remote / "backups" / "status.json").read_text())
            self.assertEqual(st["rows"], 6)
            self.assertTrue(st["restore_test"]["ok"])
            n = len(list((remote / "backups").glob("mind-*.db")))
            watchdog.back_up(state, now=1e9 + 60)       # not due: nothing new
            self.assertEqual(len(list((remote / "backups").glob("mind-*.db"))), n)
        finally:
            watchdog.home, watchdog.REMOTE, watchdog.log = saved


if __name__ == "__main__":
    unittest.main()
