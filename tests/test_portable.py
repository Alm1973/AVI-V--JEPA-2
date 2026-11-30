"""Phase 8 (2026-11-29): V restored on a replacement machine with its identity and
memory intact, from an encrypted bundle; one machine runs it at a time; two copies that
both lived are merged without losing anything or settling a conflict silently; and V
stays useful with the arm disconnected."""
import io
import json
import shutil
import sqlite3
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from avi_bot import portable
from tests.test_mind import BASE, Base, Memory, _calls, mind_mod, np, single_mod

CANARY = "canary-vault-7f3a9c"


def make_home(root):
    home = Path(root) / "home"
    (home / "skills" / "clock").mkdir(parents=True)
    (home / "connectors").mkdir()
    (home / "outputs").mkdir()
    (home / "learn").mkdir()
    (home / "prompt.md").write_text("You are V.\n")
    (home / "skills" / "clock" / "skill.py").write_text("def run(args):\n    return 'tick'\n")
    (home / "vault.json").write_text(json.dumps({"password": CANARY}))
    (home / "connectors" / "google.json").write_text(json.dumps({"refresh": CANARY}))
    (home / "outputs" / "mind.lock").write_text("")
    (home / "mind.log").write_text("lots of log\n")
    (home / "learn" / "head.pt").write_bytes(b"\x00" * 1000)
    (home / "python" / "Lib").mkdir(parents=True)
    (home / "python" / "Lib" / "secrets.py").write_text("# stdlib\n")
    (home / "learn" / "token_counts.py").write_text("def count(): return 1\n")
    m = Memory(str(home / "mind.db"), clock=lambda: BASE)
    m.put("identity", {"name": "V", "traits": ["curious", "dry"]})
    m.put("born", BASE - 86400 * 30)
    m.believe("his_tea", "green, no sugar", 0.8, "he said")
    m.lesson("Ask before reading his screen.")
    m.close()
    return home


class Seal(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.key = portable.load_key(portable.new_key(self.dir / "k"))

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_round_trip_with_a_key_file_and_a_passphrase(self):
        data = b"hello " * 300_000                 # more than one chunk
        self.assertEqual(portable.open_sealed(portable.seal(data, self.key), self.key), data)
        pw = portable.load_key(passphrase="long enough passphrase")
        self.assertEqual(portable.open_sealed(portable.seal(b"x", pw), pw), b"x")

    def test_the_sealed_bytes_dont_show_what_is_inside(self):
        blob = portable.seal(CANARY.encode() * 10, self.key)
        self.assertNotIn(CANARY.encode(), blob)
        self.assertNotEqual(portable.seal(b"same", self.key), portable.seal(b"same", self.key))

    def test_a_changed_byte_or_a_wrong_key_is_refused(self):
        blob = bytearray(portable.seal(b"memory", self.key))
        blob[-1] ^= 1
        with self.assertRaisesRegex(portable.PortableError, "doesn't check out"):
            portable.open_sealed(bytes(blob), self.key)
        other = portable.load_key(portable.new_key(self.dir / "k2"))
        with self.assertRaises(portable.PortableError):
            portable.open_sealed(portable.seal(b"memory", self.key), other)
        with self.assertRaisesRegex(portable.PortableError, "passphrase"):
            portable.open_sealed(portable.seal(b"m", portable.load_key(passphrase="p")), self.key)

    def test_a_key_is_never_overwritten(self):
        with self.assertRaisesRegex(portable.PortableError, "never overwritten"):
            portable.new_key(self.dir / "k")


class Bundle(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.home = make_home(self.dir)
        self.key = portable.load_key(portable.new_key(self.dir / "k"))
        self.dev = portable.device(self.dir / "msi" / "device.json")
        self.out = self.dir / "v.vbundle"
        with mock.patch.object(portable, "MODEL_KEEP_MB", 0.0005):        # head.pt counts as big here
            self.manifest = portable.make_bundle(self.home, self.out, self.key, self.dev, commit="abc123")

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_credentials_logs_and_weights_stay_out_and_are_listed(self):
        raw = portable.open_sealed(self.out.read_bytes(), self.key)
        self.assertNotIn(CANARY.encode(), raw)
        names = tarfile.open(fileobj=io.BytesIO(raw)).getnames()
        self.assertIn("home/skills/clock/skill.py", names)
        self.assertIn("home/mind.db", names)
        for gone in ("home/vault.json", "home/connectors/google.json", "home/mind.log",
                     "home/learn/head.pt", "home/outputs/mind.lock"):
            self.assertNotIn(gone, names)
        self.assertEqual({l["path"] for l in self.manifest["left_out"]},
                         {"vault.json", "connectors/google.json"})
        self.assertEqual(self.manifest["models"][0]["path"], "learn/head.pt")
        self.assertEqual(self.manifest["commit"], "abc123")
        self.assertNotIn("home/python/Lib/secrets.py", names)               # an environment
        self.assertEqual(self.manifest["environments"], ["python"])
        self.assertIn("home/learn/token_counts.py", names)                 # code, not a credential

    def test_restored_on_a_replacement_machine_with_identity_and_memory_intact(self):
        new = self.dir / "replacement" / "home"
        report = portable.restore_bundle(self.out, self.key, new)
        self.assertTrue(report["standby"])
        self.assertEqual((new / "skills/clock/skill.py").read_text(), "def run(args):\n    return 'tick'\n")
        m = Memory(str(new / "mind.db"))
        try:
            self.assertEqual(m.get("identity"), {"name": "V", "traits": ["curious", "dry"]})
            self.assertEqual(m.get("born"), BASE - 86400 * 30)
            self.assertEqual(m.beliefs()[0]["value"] if hasattr(m, "beliefs") else None,
                             "green, no sugar")
        finally:
            m.close()
        self.assertFalse((new / "vault.json").exists())
        left = {l["path"] for l in json.loads((new / "RESTORED.json").read_text())["left_out"]}
        self.assertEqual(left, {"vault.json", "connectors/google.json"})

    def test_weights_it_learned_go_with_it(self):
        out = self.dir / "small.vbundle"
        m = portable.make_bundle(self.home, out, self.key, self.dev)        # default threshold
        self.assertIn("learn/head.pt", m["files"])
        self.assertEqual(m["models"], [])

    def test_a_copy_restored_from_a_machine_without_a_lease_is_a_standby(self):
        new = self.dir / "replacement" / "home"
        portable.restore_bundle(self.out, self.key, new)
        m = Memory(str(new / "mind.db"))
        try:
            self.assertEqual(m.get("lease")["device"], self.dev["id"])
            other = self.dir / "other-device.json"
            portable.device(other)
            self.assertFalse(single_mod.lease_ok(m, str(other))[0])        # not here: standby
            self.assertTrue(single_mod.lease_ok(m, str(self.dir / "msi" / "device.json"))[0])
        finally:
            m.close()
        self.assertTrue(self.home.joinpath("mind.db").exists())
        src = Memory(str(self.home / "mind.db"))
        try:
            self.assertIsNone(src.get("lease"))                             # the source is untouched
        finally:
            src.close()

    def test_a_restore_that_fails_halfway_leaves_nothing(self):
        target = self.dir / "half"
        with mock.patch.object(portable.backup_mod, "inspect", lambda p: ("broken", {})):
            with self.assertRaises(portable.PortableError):
                portable.restore_bundle(self.out, self.key, target)
        self.assertFalse(target.exists())
        self.assertFalse((self.dir / "half.restoring").exists())

    def test_a_restore_never_writes_over_anything(self):
        busy = self.dir / "busy"
        busy.mkdir()
        (busy / "his.txt").write_text("keep")
        with self.assertRaisesRegex(portable.PortableError, "isn't empty"):
            portable.restore_bundle(self.out, self.key, busy)
        self.assertEqual((busy / "his.txt").read_text(), "keep")

    def test_a_changed_bundle_restores_nothing(self):
        blob = bytearray(self.out.read_bytes())
        blob[len(blob) // 2] ^= 0xFF
        self.out.write_bytes(bytes(blob))
        with self.assertRaises(portable.PortableError):
            portable.restore_bundle(self.out, self.key, self.dir / "r")
        self.assertFalse((self.dir / "r").exists())


class Lease(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.home = make_home(self.dir)
        self.msi = portable.device(self.dir / "msi.json")
        self.new = portable.device(self.dir / "new.json")

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def ok(self, dev_file):
        m = Memory(str(self.home / "mind.db"))
        try:
            return single_mod.lease_ok(m, str(dev_file))
        finally:
            m.close()

    def test_a_device_keeps_its_identity(self):
        self.assertEqual(portable.device(self.dir / "msi.json")["id"], self.msi["id"])
        self.assertNotEqual(self.msi["id"], self.new["id"])

    def test_without_a_lease_or_a_device_file_it_runs_as_before(self):
        self.assertEqual(self.ok(self.dir / "msi.json"), (True, None))
        portable.take_over(self.home / "mind.db", self.msi)
        self.assertEqual(self.ok(self.dir / "nowhere.json"), (True, None))

    def test_only_the_lease_holder_runs_it_and_taking_over_moves_on_a_generation(self):
        first = portable.take_over(self.home / "mind.db", self.msi)
        self.assertEqual(first["generation"], 1)
        self.assertTrue(self.ok(self.dir / "msi.json")[0])
        ok, why = self.ok(self.dir / "new.json")
        self.assertFalse(ok)
        self.assertIn("standby", why)
        second = portable.take_over(self.home / "mind.db", self.new)
        self.assertEqual((second["generation"], second["from"]), (2, self.msi["id"]))
        self.assertTrue(self.ok(self.dir / "new.json")[0])
        self.assertFalse(self.ok(self.dir / "msi.json")[0])


class Merge(unittest.TestCase):
    """The MSI was offline; the replacement took over; then both had lived."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        home = make_home(self.dir)
        self.new = self.dir / "new.db"
        self.old = self.dir / "old.db"
        shutil.copy(home / "mind.db", self.new)
        shutil.copy(home / "mind.db", self.old)
        for path, who, when, tea in ((self.new, "new", BASE + 100, "green"),
                                     (self.old, "old", BASE + 200, "black, since Monday")):
            m = Memory(str(path), clock=lambda w=when: w)
            m.turn("him", f"hello from the {who} machine") if hasattr(m, "turn") else None
            m.lesson(f"Learned on the {who} machine.")
            m.believe("his_tea", tea, 0.9, "he said")
            m.goal(f"a goal from the {who} machine")
            m.close()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def rows(self, sql):
        con = sqlite3.connect(self.new)
        try:
            return [r for r in con.execute(sql)]
        finally:
            con.close()

    def test_logs_join_the_newer_belief_wins_and_the_rest_is_listed_not_lost(self):
        report = portable.merge(self.new, self.old)
        lessons = [r[0] for r in self.rows("SELECT text FROM lessons")]
        self.assertIn("Learned on the old machine.", lessons)
        self.assertIn("Learned on the new machine.", lessons)
        self.assertEqual(lessons.count("Ask before reading his screen."), 1)    # no duplicates
        self.assertEqual(self.rows("SELECT value FROM beliefs WHERE key='his_tea'"),
                         [("black, since Monday",)])
        self.assertEqual(report["newer"], {"beliefs": 1})
        goals = [c for c in report["conflicts"] if c["table"] == "goals"]
        self.assertEqual(goals[0]["theirs"]["text"], "a goal from the old machine")
        self.assertEqual([r[0] for r in self.rows("SELECT text FROM goals")], ["a goal from the new machine"])
        self.assertTrue(Path(report["report"]).exists())
        self.assertTrue(any(p.name.startswith("new-") for p in (self.dir / "backups").iterdir()))

    def test_merging_twice_adds_nothing_more(self):
        portable.merge(self.new, self.old)
        again = portable.merge(self.new, self.old)
        self.assertEqual((again["joined"], again["newer"]), ({}, {}))


@unittest.skipIf(np is None, "needs numpy")
class BodyDisconnected(Base):
    def test_with_the_arm_gone_it_still_answers_and_keeps_its_own_work_going(self):
        m = self.mind([_calls(("say", {"text": "I'm here; the arm isn't connected."}))])
        self.body.state_now.update(arm="not connected", moving=False)
        self.body.events_out.append({"seq": 1, "ts": BASE, "kind": "reply",
                                     "detail": {"text": "are you there?"}})
        m.tick()
        self.assertEqual(self.body.said, ["I'm here; the arm isn't connected."])
        st = m.runtime.assess(self.body.state_now, "present")
        self.assertTrue(mind_mod.runtime_mod.Runtime.may("task", dict(st, interaction="present"))[0])


if __name__ == "__main__":
    unittest.main()


class OnlyWhileOff(unittest.TestCase):
    def test_merge_and_take_over_refuse_while_v_is_switched_on(self):
        import os
        d = Path(tempfile.mkdtemp())
        try:
            with mock.patch.dict(os.environ, {"V_OFF_FLAG": str(d / "v-off.json"), "V_DEVICE": str(d / "dev.json")}):
                self.assertEqual(portable.main(["take-over", str(d)]), 1)        # no flag: V may be running
                self.assertEqual(portable.main(["merge", str(d), str(d / "x.db")]), 1)
                (d / "v-off.json").write_text("{}")
                make_home(d)
                self.assertEqual(portable.main(["take-over", str(d / "home")]), 0)
        finally:
            shutil.rmtree(d, ignore_errors=True)
