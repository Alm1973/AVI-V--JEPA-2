"""Phase 2.3 (2026-11-10): memories are chosen by what's being talked about."""
import sys
import unittest
from pathlib import Path

import importlib.util  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    "v_home_recall", Path(__file__).resolve().parents[1] / "avi_home" / "recall.py")
recall = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(recall)

NOW = 1_790_000_000.0


def beliefs():
    """Newest first, as memory.beliefs() gives them: 40 recent, unrelated ones on top
    of the old fact he is about to ask for."""
    rows = [{"key": f"note_{i}", "value": f"the desk lamp was {'on' if i % 2 else 'off'} at check {i}",
             "updated": NOW - i * 600} for i in range(40)]
    rows.append({"key": "physics_test", "value": "His physics test is on Friday the 13th at nine.",
                 "updated": NOW - 9 * 86400})
    rows.append({"key": "favourite_colour", "value": "Shaurya's favourite colour is green.",
                 "updated": NOW - 20 * 86400})
    return rows


def pick(query="", newest="", limit=6):
    got = recall.rank(beliefs(), lambda b: f"{b['key'].replace('_', ' ')} {b['value']}", query, newest,
                      limit=limit, keep_recent=2, updated_of=lambda b: b["updated"], now=NOW)
    return [b["key"] for b, _ in got]


class Relevance(unittest.TestCase):
    def test_an_old_fact_he_asks_about_is_shown(self):
        self.assertIn("physics_test", pick(newest="when is my physics test again?"))
        self.assertIn("favourite_colour", pick(newest="what's my favourite colour"))

    def test_recency_alone_would_have_lost_it(self):
        self.assertNotIn("physics_test", [b["key"] for b in beliefs()[:6]])

    def test_the_newest_are_always_kept(self):
        got = pick(newest="when is my physics test again?")
        self.assertEqual(got[:2], ["note_0", "note_1"])
        self.assertEqual(len(got), 6)

    def test_the_conversation_counts_and_his_newest_words_count_more(self):
        got = pick(query="we were talking about the colour of the walls", newest="and my test?")
        self.assertIn("physics_test", got)
        self.assertIn("favourite_colour", got)

    def test_nothing_to_match_on_gives_the_newest(self):
        self.assertEqual(pick(), [f"note_{i}" for i in range(6)])
        self.assertEqual(pick(newest="hmm okay"), [f"note_{i}" for i in range(6)])

    def test_few_memories_are_all_shown_in_their_order(self):
        rows = beliefs()[:4]
        got = recall.rank(rows, lambda b: b["value"], "anything", limit=6)
        self.assertEqual([b["key"] for b, _ in got], [b["key"] for b in rows])

    def test_plurals_and_endings_match(self):
        self.assertEqual(recall.tokens("Tests testing tested"), ["test", "test", "test"])

    def test_ages_read_plainly(self):
        self.assertEqual(recall.age(NOW, NOW - 3600), "today")
        self.assertEqual(recall.age(NOW, NOW - 3 * 86400), "3 days ago")
        self.assertEqual(recall.age(NOW, NOW - 30 * 86400), "4 weeks ago")


if __name__ == "__main__":
    unittest.main()
