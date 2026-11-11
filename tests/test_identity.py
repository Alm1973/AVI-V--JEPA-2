"""Phase 2.5 (2026-11-10): who V is persists, changes slowly, and every change is logged."""
import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path

HOME = Path(__file__).resolve().parents[1] / "avi_home"


def load(name):
    spec = importlib.util.spec_from_file_location(f"v_home_{name}", HOME / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


memory, identity = load("memory"), load("identity")
NOW = 1_790_000_000.0


class Who(unittest.TestCase):
    def setUp(self):
        self.path = os.path.join(tempfile.mkdtemp(), "mind.db")
        self.mem = memory.Memory(self.path)
        self.me = identity.Identity(self.mem, clock=lambda: NOW)

    def test_it_starts_from_the_seed_and_survives_a_restart(self):
        first = self.me.get()
        self.assertEqual(first["name"], "V")
        self.me.revise(note="I explain too much; shorter is kinder.")
        self.mem.close()
        again = identity.Identity(memory.Memory(self.path), clock=lambda: NOW + 86400)
        self.assertEqual(again.get()["self_notes"], ["I explain too much; shorter is kinder."])
        self.assertEqual(again.get()["traits"], first["traits"])

    def test_the_review_can_reword_one_trait_and_it_is_logged_with_why(self):
        old = self.me.get()["traits"][0]
        did = self.me.revise(trait={"old": old, "new": "playful, but reads the room first",
                                    "why": "a joke landed badly while he was stressed"})
        self.assertEqual(did, ["trait: playful, but reads the room first"])
        self.assertEqual(self.me.get()["traits"][0], "playful, but reads the room first")
        row = self.me.log(1)[0]
        self.assertEqual((row["field"], row["old"], row["by"]), ("trait", old, "review"))
        self.assertIn("landed badly", row["why"])

    def test_it_cannot_grow_without_end_or_rename_itself(self):
        for i in range(10):
            self.me.revise(trait={"old": "", "new": f"extra trait {i}"})
        self.assertEqual(len(self.me.get()["traits"]), identity.MAX_TRAITS)
        for i in range(20):
            self.me.revise(note=f"note {i}")
        self.assertEqual(len(self.me.get()["self_notes"]), identity.MAX_NOTES)
        self.assertEqual(self.me.get()["self_notes"][-1], "note 19")
        self.me.revise(trait={"old": "V", "new": ""})            # nothing to do
        self.assertEqual(self.me.get()["name"], "V")
        with self.assertRaises(ValueError):
            self.me.set_fixed("traits", "x")

    def test_he_can_change_the_fixed_facts(self):
        self.me.set_fixed("name", "Vee", "he renamed it")
        self.assertEqual(self.me.get()["name"], "Vee")
        self.assertEqual(self.me.log(1)[0]["by"], "him")

    def test_its_story_is_one_line_a_day(self):
        self.me.remember_day("First talk about his physics test.", NOW)
        self.me.remember_day("He asked about the physics test; I planned a reminder.", NOW + 60)
        self.me.remember_day("Quiet day. Read his calendar.", NOW + 86400)
        story = self.me.story()
        self.assertEqual(len(story), 2)
        self.assertIn("planned a reminder", story[0][1])         # the day's later line won

    def test_its_age_counts_from_its_first_memory(self):
        self.mem.event({"seq": 1, "ts": NOW - 5 * 86400, "kind": "arrived", "detail": {}})
        words = self.me.words(NOW)
        self.assertIn("5 days old", words)
        self.assertIn("built by Shaurya", words)

    def test_while_he_waits_only_the_traits_are_shown(self):
        self.me.revise(note="a note")
        short = self.me.words(NOW, short=True)
        self.assertTrue(short.startswith("How you are: playful"))
        self.assertNotIn("a note", short)
        self.assertNotIn("\n", short)

    def test_it_never_claims_feelings(self):
        self.assertIn("doesn't claim feelings or consciousness", self.me.words(NOW))


class ReviewWritesIt(unittest.TestCase):
    def test_the_reviews_words_about_itself_are_parsed_and_most_days_absent(self):
        sys.path.insert(0, str(HOME))
        try:
            spec = importlib.util.spec_from_file_location("v_home_reflect", HOME / "learn" / "reflect.py",
                                                          submodule_search_locations=None)
            src = (HOME / "learn" / "reflect.py").read_text(encoding="utf-8")
        finally:
            sys.path.remove(str(HOME))
        ns = {"json": __import__("json")}
        i = src.index("def parse_self(text):")
        exec(src[i:src.index("\ndef parse_lessons", i)], ns)
        f = ns["parse_self"]
        self.assertEqual(f('{"lessons": ["a"], "goals": []}'), {})
        got = f('```json\n{"lessons": [], "day": "Helped with the essay.", "self_note": " ",'
                ' "trait": {"old": "", "new": "patient", "why": "waited"}}\n```')
        self.assertEqual(got, {"day": "Helped with the essay.",
                               "trait": {"old": "", "new": "patient", "why": "waited"}})
        self.assertEqual(f("not json"), {})


if __name__ == "__main__":
    unittest.main()
