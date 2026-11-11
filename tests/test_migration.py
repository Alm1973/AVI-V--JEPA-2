"""Phase 2.4 (2026-11-10): V's memory file has a version; an older file is brought up
to date behind a verified copy, a failed step is undone, and a backup can be restored."""
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

import importlib.util  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from avi_bot import backup  # noqa: E402

# By path and under its own name: assistant/ has a `memory` module too, and other tests
# import that one.
_spec = importlib.util.spec_from_file_location(
    "v_home_memory", Path(__file__).resolve().parents[1] / "avi_home" / "memory.py")
memory = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(memory)


def old_file(path, rows=7):
    """A version-1 memory: the base tables, some rows, no version recorded."""
    con = sqlite3.connect(path)
    con.executescript(memory.SCHEMA)
    con.executemany("INSERT INTO events VALUES (?,?,?,?)",
                    [(i, 1000.0 + i, "reply", json.dumps({"text": f"line {i}"})) for i in range(rows)])
    con.execute("INSERT INTO beliefs VALUES ('colour', 'green', 0.9, 'he said so', 1000.0, NULL)")
    con.commit(); con.close()


class Migrating(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "mind.db")

    def test_a_new_memory_starts_at_the_current_version_with_no_copy(self):
        m = memory.Memory(self.path)
        self.assertEqual(m.schema_version(), memory.SCHEMA_VERSION)
        self.assertEqual([f for f in os.listdir(self.dir) if ".pre-v" in f], [])
        m.turn("him", "hello")                                  # the new tables are there
        m.close()

    def test_an_old_memory_is_copied_verified_then_brought_up_to_date(self):
        old_file(self.path)
        m = memory.Memory(self.path)
        self.assertEqual(m.schema_version(), memory.SCHEMA_VERSION)
        self.assertEqual([(a, b) for a, b, _ in m.migrated],
                         [(v, v + 1) for v in range(1, memory.SCHEMA_VERSION)])
        self.assertEqual(len(m.events()), 7)                    # nothing lost
        self.assertEqual(m.beliefs()[0]["value"], "green")
        copy = f"{self.path}.pre-v{memory.SCHEMA_VERSION}"
        c = sqlite3.connect(copy)
        self.assertEqual(c.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        self.assertEqual(c.execute("SELECT count(*) FROM events").fetchone()[0], 7)
        self.assertIsNone(c.execute("SELECT value FROM kv WHERE key='schema_version'").fetchone())
        c.close()
        self.assertEqual(m.get("migrations")[-1]["copy"], os.path.basename(copy))
        m.close()
        again = memory.Memory(self.path)                        # already current: nothing to do
        self.assertEqual(again.migrated, [])
        again.close()

    def test_a_step_that_fails_is_undone_and_says_so(self):
        old_file(self.path)
        real = dict(memory.MIGRATIONS)
        memory.MIGRATIONS[2] = ("a broken step", ["CREATE TABLE half_made (x)",
                                                  "INSERT INTO no_such_table VALUES (1)"])
        try:
            with self.assertRaises(memory.MigrationError) as cm:
                memory.Memory(self.path)
            self.assertIn("undone", str(cm.exception))
        finally:
            memory.MIGRATIONS.clear(); memory.MIGRATIONS.update(real)
        c = sqlite3.connect(self.path)
        tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertNotIn("half_made", tables)                   # the failed step left nothing
        self.assertEqual(c.execute("SELECT count(*) FROM events").fetchone()[0], 7)
        self.assertEqual(json.loads(c.execute(
            "SELECT value FROM kv WHERE key='schema_version'").fetchone()[0]), 2)   # the last good step
        c.close()
        m = memory.Memory(self.path)                            # with the step fixed, it finishes
        self.assertEqual(m.schema_version(), memory.SCHEMA_VERSION)
        m.close()

    def test_a_memory_from_newer_code_is_not_opened(self):
        m = memory.Memory(self.path)
        m.put("schema_version", memory.SCHEMA_VERSION + 1)
        m.close()
        with self.assertRaises(memory.MigrationError):
            memory.Memory(self.path)


class Restoring(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.path = self.dir / "mind.db"
        m = memory.Memory(str(self.path))
        m.believe("colour", "green", 0.9)
        m.close()
        self.shot = backup.snapshot(self.path, self.dir / "backups")
        m = memory.Memory(str(self.path))                       # then something goes wrong
        m.believe("colour", "purple", 0.9)
        m.forget("colour")
        m.close()

    def test_a_backup_goes_back_in_place_and_what_was_there_is_kept(self):
        out = backup.restore(self.dir / "backups" / self.shot["file"], self.path)
        m = memory.Memory(str(self.path))
        self.assertEqual(m.beliefs()[0]["value"], "green")
        m.close()
        aside = self.dir / out["kept_aside"]
        c = sqlite3.connect(aside)
        self.assertEqual(c.execute("SELECT count(*) FROM beliefs").fetchone()[0], 0)
        c.close()

    def test_a_damaged_backup_is_refused_and_nothing_changes(self):
        f = self.dir / "backups" / self.shot["file"]
        with open(f, "r+b") as h:
            h.seek(300); h.write(b"\x00junk\x00")
        before = self.path.read_bytes()
        with self.assertRaises(backup.BackupError):
            backup.restore(f, self.path)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual([p.name for p in self.dir.glob("*.replaced-*")], [])


if __name__ == "__main__":
    unittest.main()
